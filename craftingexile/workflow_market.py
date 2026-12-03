"""Read-only trade searches through the running Awakened PoE Trade session."""
import copy
import json
import re
import subprocess
import threading
import time
import base64
import zlib
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from urllib.request import Request, urlopen
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlparse, unquote

from .inventory import identify
from .storage import atomic_json
from .workflow_price_input import whole_price_amount


class MarketUnavailable(RuntimeError): pass
class HumanVerification(MarketUnavailable): pass
class RateLimited(MarketUnavailable):
    def __init__(self, message, retry_after=60):
        super().__init__(message)
        try: self.retry_after = max(1, int(float(retry_after)))
        except (TypeError, ValueError): self.retry_after = 60
class AwakenedUnavailable(MarketUnavailable):
    """No Awakened PoE Trade answered on this PC. Its Ctrl+Alt+D check cannot
    work either, so prices wait instead of trying it."""
class ExchangeRateUnavailable(MarketUnavailable):
    """No Divine rate from any Awakened PoE Trade proxy and no recent one."""
class PriceCheckDeferred(MarketUnavailable):
    """Both the trade lookup and the in-game check failed. No item was moved;
    price work waits ``retry_after`` seconds while crafting continues."""
    def __init__(self, message, retry_after=600):
        super().__init__(message)
        self.retry_after = retry_after
class NoCompetingOffers(MarketUnavailable):
    """The search worked and found no competing offer. A result, not an outage."""


def _locked(method):
    # Background and foreground lookups share one client, so the 3 s request
    # spacing and the caches stay consistent across both threads.
    def wrapper(self, *args, **kwargs):
        with self.lock:
            return method(self, *args, **kwargs)
    wrapper.__name__, wrapper.__doc__ = method.__name__, method.__doc__
    return wrapper


def money(value):
    try:
        amount = Decimal(str(value))
        if not amount.is_finite() or amount <= 0 or amount > 9999999:
            raise ValueError()
        return amount
    except (InvalidOperation, ValueError, TypeError):
        raise ValueError("Enter a positive price below 10,000,000")


def amount_text(value):
    return format(money(value).normalize(), "f")


def price_action(current, competitor, floor, age, interval=900):
    """One currency per policy. Never silently convert a minimum price."""
    floor, market = money(floor), money(competitor)
    if current is None:
        return amount_text(max(floor, market))
    current = money(current)
    if age < interval:
        return None
    if current < floor:
        return amount_text(floor)
    if current < market:
        return None
    candidate = max(floor, market - 1)
    return amount_text(candidate) if candidate != current else None


def merchant_price_action(current, competitor, floor, age, interval=900):
    amount = price_action(current, competitor, floor, age, interval)
    if amount is None:
        return None
    whole = whole_price_amount(amount)
    return None if current is not None and money(whole) == money(current) else whole


def trade_url(value):
    url = urlparse(value)
    parts = [unquote(p) for p in url.path.split("/") if p]
    if (url.scheme != "https" or url.hostname not in ("www.pathofexile.com", "pathofexile.com")
            or url.username or url.password or url.port not in (None,443)
            or len(parts) != 4 or parts[:2] != ["trade", "search"]
            or not re.fullmatch(r"[a-zA-Z0-9_-]{1,16000}", parts[3])):
        raise ValueError("Use a Path of Exile 1 trade search URL")
    return parts[2], parts[3]


def decode_search(search_id):
    if not search_id.startswith('H4sI'): return None
    try:
        packed = base64.urlsafe_b64decode(search_id+'='*(-len(search_id)%4))
        decoder = zlib.decompressobj(16+zlib.MAX_WBITS)
        raw = decoder.decompress(packed, 100001)
        if len(raw)>100000 or not decoder.eof: raise ValueError()
        value = json.loads(raw)
        if not isinstance(value,dict): raise ValueError()
        return value if 'query' in value else dict(query=value)
    except (ValueError,zlib.error):
        raise ValueError('The trade URL contains an invalid search')


def stat_id(entries, text, kind):
    matches = [e["id"] for e in entries if e.get("type") == kind
               and " ".join(e["text"].split()).casefold() == " ".join(text.split()).casefold()]
    if len(matches) != 1:
        raise MarketUnavailable("Trade stat could not be identified: " + text)
    result = dict(id=matches[0], disabled=False)
    if "|" in result["id"]:
        result["id"], option = result["id"].split("|", 1)
        result["value"] = dict(option=int(option))
    return result


def passive_price_range(product, sample=None):
    limits=product['filters']; count=(sample or {}).get('passives')
    if (sample or {}).get('base',limits.get('base'))=='Medium Cluster Jewel' and (count in (4,5) or not count):
        return 4,5
    return (count,count) if count else (limits.get('passives_min',0),limits.get('passives_max',0))


def product_query(product, policy, entries, raw="", saved=None, search_currency='chaos_divine'):
    if policy.get("currency") not in ("chaos", "divine"):
        raise ValueError("Choose Chaos or Divine for this product")
    filters = [stat_id(entries, "1 Added Passive Skill is " + name, "explicit") for name in product["notables"]]
    family = product["filters"].get("family", "").strip()
    if not family: raise ValueError("The product needs an exact base enchantment")
    filters.append(stat_id(entries, "Added Small Passive Skills grant: " + family, "enchant"))
    sample = identify(raw, "4") if raw else None
    limits = product["filters"]
    low, high = passive_price_range(product,sample)
    passive_ids = set()
    if low or high:
        entry = stat_id(entries, "Adds # Passive Skills", "enchant")
        entry["value"] = {k:v for k,v in (("min",low),("max",high)) if v}
        passive_ids.add(entry['id'])
        filters.append(entry)
    # Keep extra user search filters, but always enforce this product's identity,
    # merchant-only offers, currency, and ascending price order.
    query = copy.deepcopy(saved) if saved else dict(query=dict(stats=[], filters={}))
    if not isinstance(query.get("query"), dict): raise ValueError("Trade search did not return a query")
    q = query["query"]
    q.update(type=limits.get("base") or "Medium Cluster Jewel", status=dict(option="securable"))
    # A saved URL must not silently restore a narrower passive-count filter.
    for group in q.get('stats',[]):
        group['filters']=[f for f in group.get('filters',[]) if f.get('id') not in passive_ids]
    q['stats']=[group for group in q.get('stats',[]) if group.get('filters')]
    q.setdefault("stats", []).append(dict(type="and", filters=filters))
    if search_currency not in ('chaos','divine','chaos_divine'):
        raise ValueError('Unsupported search currency')
    q.setdefault("filters", {}).setdefault("trade_filters", {}).setdefault("filters", {})["price"] = dict(option=search_currency)
    q["filters"]["trade_filters"]["filters"].pop("collapse", None)
    if product.get('generated_from') and product.get('rarity') in ('Magic', 'Rare'):
        # Recipe-derived products have an explicit final rarity. In particular,
        # a one-notable Magic result must not be priced against Rare offers.
        # Filter IDs/options follow /api/trade/data/filters.
        types = q['filters'].setdefault('type_filters', {})
        types['disabled'] = False
        types.setdefault('filters', {})['rarity'] = dict(option=product['rarity'].lower())
    misc = q["filters"].setdefault("misc_filters", {}).setdefault("filters", {})
    misc['ilvl'] = dict(min=1)
    misc["corrupted"] = dict(option="false")
    query["sort"] = dict(price="asc")
    return query


def offers_from_response(data, account, currency):
    if not account.strip():
        raise MarketUnavailable("Enter your trade account name so your own listings can be excluded")
    offers = []
    for value in data.get("result", []):
        if not value: continue
        listing = value.get("listing", {})
        seller = listing.get("account", {}).get("name", "")
        price = listing.get("price") or {}
        if not seller or seller.casefold() == account.casefold() or price.get("currency") != currency:
            continue
        try: amount = money(price["amount"])
        except (ValueError, KeyError): continue
        # The search uses securable; a fee is additional evidence of a merchant offer.
        if listing.get("fee") is None: continue
        offers.append(dict(id=value["id"], amount=amount_text(amount), currency=currency))
    return sorted(offers, key=lambda x: money(x["amount"]))


def divine_rate_from_response(data):
    values=[line.get('chaos') for group in data.get('currencyOverviews',[]) if group.get('type')=='Currency'
            for line in group.get('lines',[]) if line.get('name')=='Divine Orb']
    if len(values)!=1: raise MarketUnavailable('Divine exchange rate is missing or ambiguous')
    try: return amount_text(values[0])
    except ValueError as exc: raise MarketUnavailable('Divine exchange rate is invalid') from exc


def compare_offers(offers,currency,rate=None):
    """Compare exact values; round only the chosen listing price, upwards."""
    if not offers: raise NoCompetingOffers('No competing Chaos or Divine merchant offers found')
    if currency not in ('chaos','divine'): raise ValueError('Unsupported listing currency')
    converted=[]
    for offer in offers:
        if offer['currency'] not in ('chaos','divine'): continue
        amount=money(offer['amount'])
        if offer['currency']!=currency:
            if rate is None: raise MarketUnavailable('A current Divine exchange rate is needed to compare both currencies')
            amount=amount*money(rate) if currency=='chaos' else amount/money(rate)
        converted.append((amount,offer))
    if not converted: raise NoCompetingOffers('No competing Chaos or Divine merchant offers found')
    amount,offer=min(converted,key=lambda pair:pair[0])
    rounded=amount.quantize(Decimal('.001'),rounding=ROUND_CEILING)
    return dict(amount=amount_text(rounded),currency=currency,market_offer=copy.deepcopy(offer),
                chaos_per_divine=rate)


def find_awakened_port():
    command = "$p=(Get-Process 'Awakened PoE Trade' -ErrorAction SilentlyContinue).Id; Get-NetTCPConnection -State Listen -ErrorAction SilentlyContinue | Where-Object { $_.OwningProcess -in $p -and $_.LocalAddress -eq '127.0.0.1' } | Select-Object -ExpandProperty LocalPort"
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", command],
        capture_output=True, text=True, timeout=12, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    for line in result.stdout.splitlines():
        if line.strip().isdigit():
            yield int(line.strip())


class MarketClient:
    def __init__(self, stop, cache_path=None, port=None):
        self.stop, self.cache_path, self.port = stop, cache_path, port
        self.next_request = 0
        self.entries = None
        self.info = None
        self.rate_cache = {}
        self.perf = None  # The workflow engine attaches its timing recorder.
        self.lock = threading.RLock()

    RATE_STALE_LIMIT=7200  # A rate this old may still convert offers when no fresh one is readable.
    RATE_RETRY=300         # After every source failed, try again only after this long.

    @_locked
    def exchange_rate(self,league):
        """The league's Chaos per Divine rate from poe.ninja (public data).

        Fallbacks, in order: every other local Awakened PoE Trade proxy (Duo
        and the main desktop each run one, and one can stall while the other
        works); then the last rate read in this run, if at most two hours old.
        Otherwise ExchangeRateUnavailable: no conversion is guessed.
        """
        if self.stop.is_set(): raise MarketUnavailable('Price check paused')
        now=time.time()
        cached=self.rate_cache.get(league)
        if cached and 0<=now-cached['checked']<900: return cached
        failed_at=getattr(self,'rate_failed',{}).get(league)
        if failed_at is None or not 0<=now-failed_at<self.RATE_RETRY:
            if not self.port: self.connect()
            errors=[]
            ports=[self.port]
            for attempt in range(2):
                for port in ports:
                    try: amount=self._read_rate(port,league)
                    except ExchangeRateUnavailable as exc:
                        errors.append(exc); continue
                    if self.stop.is_set(): raise MarketUnavailable('Price check paused')
                    result=dict(amount=amount,checked=time.time(),league=league,source='poe.ninja via Awakened PoE Trade')
                    self.rate_cache[league]=result
                    getattr(self,'rate_failed',{}).pop(league,None)
                    return result
                if attempt: break
                try: ports=[p for p in find_awakened_port() if p!=self.port]
                except (OSError,ValueError,subprocess.SubprocessError): ports=[]
                if not ports: break
            if not hasattr(self,'rate_failed'): self.rate_failed={}
            self.rate_failed[league]=time.time()
            reason=str(errors[0]) if errors else 'Could not read the Divine exchange rate'
        else:
            reason='Could not read the Divine exchange rate recently; next attempt in '+str(int(self.RATE_RETRY-(now-failed_at)))+' s'
        if cached and 0<=now-cached['checked']<=self.RATE_STALE_LIMIT:
            return dict(cached,stale=True)
        raise ExchangeRateUnavailable(reason+'; no currency conversion guessed')

    def _read_rate(self,port,league):
        url=(f'http://127.0.0.1:{port}/proxy/poe.ninja/poe1/api/economy/current/dense/overviews'
             '?league='+quote(league,safe='')+'&language=en')
        try:
            with urlopen(url,timeout=15) as response:
                raw=response.read(12_000_001)
                if len(raw)>12_000_000: raise ValueError('Exchange-rate response is too large')
                data=json.loads(raw)
            if not isinstance(data,dict): raise ValueError('Unexpected exchange-rate response')
            amount=divine_rate_from_response(data)
        except HTTPError as exc:
            if exc.code==429: raise RateLimited('Exchange-rate source is rate limited; wait before resuming') from exc
            if exc.code in (401,403): raise HumanVerification('Exchange-rate source needs human verification') from exc
            raise ExchangeRateUnavailable('Could not read the Divine exchange rate: HTTP '+str(exc.code)) from exc
        except MarketUnavailable as exc:
            raise ExchangeRateUnavailable(str(exc)) from exc
        except (OSError,ValueError,TypeError,AttributeError) as exc:
            raise ExchangeRateUnavailable('Could not read the Divine exchange rate') from exc
        return amount

    def compare(self,offers,currency,league):
        rate=self.exchange_rate(league) if any(x['currency']!=currency for x in offers) else None
        result=compare_offers(offers,currency,rate['amount'] if rate else None)
        if rate: result['exchange_rate']=copy.deepcopy(rate)
        return result

    @_locked
    def connect(self):
        for port in ([self.port] if self.port else find_awakened_port()):
            try:
                with urlopen(f"http://127.0.0.1:{port}/config", timeout=3) as response:
                    info = json.load(response)
                config = json.loads(info["contents"])
                if "widgets" not in config or "configVersion" not in config: continue
                self.port = port
                self.info = dict(version=info["version"], league=config.get("leagueId", ""),
                                 account=config.get("accountName", ""))
                return self.info
            except (OSError, ValueError, KeyError, TypeError): continue
        raise AwakenedUnavailable("Awakened PoE Trade is not running or not answering")

    @_locked
    def request(self, path, body=None):
        if not path.startswith("/api/trade/") or ".." in path:
            raise ValueError("Only trade read/search requests are allowed")
        if not self.port: self.connect()
        from .workflow_perf import perf_of
        perf = perf_of(self)
        delay = max(0, self.next_request-time.monotonic())
        if self.stop.wait(delay): raise MarketUnavailable("Price check paused")
        perf.add("trade.spacing_wait", delay)
        self.next_request = time.monotonic() + 3
        url = f"http://127.0.0.1:{self.port}/proxy/www.pathofexile.com{path}"
        request = Request(url, data=json.dumps(body).encode() if body is not None else None,
                          headers={"Accept":"application/json", "Content-Type":"application/json"})
        kind = "fetch" if path.startswith("/api/trade/fetch/") else "search" if path.startswith("/api/trade/search/") else "other"
        try:
            with perf.time("trade.request." + kind), urlopen(request, timeout=15) as response:
                payload = response.read(12_000_000)
                content_type = response.headers.get("Content-Type", "")
                if "json" not in content_type:
                    raise HumanVerification("Trade needs human verification. Open the price checker, complete it, then resume")
                result = json.loads(payload)
        except HTTPError as exc:
            if exc.code == 429:
                retry = exc.headers.get("Retry-After", "60")
                raise RateLimited("Trade rate limit reached. Wait " + str(retry) + " seconds before resuming", retry) from exc
            if exc.code in (401,403):
                raise HumanVerification("Trade needs human verification. Complete it in Awakened PoE Trade, then resume") from exc
            raise MarketUnavailable(f"Trade returned HTTP {exc.code}; no prices changed") from exc
        except (URLError, TimeoutError, OSError, ValueError) as exc:
            raise MarketUnavailable("Trade request failed; no prices changed: " + str(exc)) from exc
        if self.stop.is_set(): raise MarketUnavailable("Price check paused")
        if result.get("error"): raise MarketUnavailable(str(result["error"]))
        return result

    @_locked
    def stats(self):
        if self.entries is not None: return self.entries
        cache = None
        if self.cache_path and self.cache_path.exists():
            try: cache = json.loads(self.cache_path.read_text(encoding="utf-8"))
            except (ValueError,OSError): pass
        if not cache or time.time()-cache.get("time",0)>86400:
            result = self.request("/api/trade/data/stats")
            cache = dict(time=time.time(), entries=[e for g in result["result"] for e in g["entries"]])
            if self.cache_path: atomic_json(self.cache_path, cache)
        self.entries = cache["entries"]
        return self.entries

    @_locked
    def search(self, product, policy, league, account, raw=""):
        if not account.strip(): raise MarketUnavailable("Set your trade account name in Workflow settings")
        saved = None
        if policy.get("trade_url", "").strip():
            url_league, search_id = trade_url(policy["trade_url"])
            if url_league != league: raise ValueError("The product trade URL belongs to a different league")
            saved = decode_search(search_id)
            if saved is None:
                saved = self.request(f"/api/trade/search/{quote(league, safe='')}/{search_id}").get("query")
            if saved is None: raise MarketUnavailable("Saved trade search could not be loaded")
            if "query" not in saved: saved = dict(query=saved)
        offers=[];searches=[]
        # Read the cheapest valid offer in each denomination. A large number of
        # Chaos listings must not hide a cheaper Divine offer on a later page.
        for currency in ('chaos','divine'):
            query = product_query(product, policy, self.stats(), raw, saved, currency)
            data = self.request("/api/trade/search/" + quote(league, safe=""), query)
            ids = data.get("result", [])
            searches.append(dict(currency=currency,query=query,
                url=f"https://www.pathofexile.com/trade/search/{quote(league, safe='')}/{data['id']}"))
            for offset in range(0, min(len(ids), 100), 10):
                result = self.request("/api/trade/fetch/" + ",".join(ids[offset:offset+10]) + "?query=" + data["id"])
                found = offers_from_response(result, account, currency)
                if found:
                    offers.append(found[0]);break
            else:
                if len(ids)>100:
                    raise MarketUnavailable('First 100 '+currency+' offers could not establish a competing price')
        if not offers:
            raise NoCompetingOffers("No competing Chaos or Divine merchant price found for " + product["name"] + "; no price guessed")
        result=self.compare(offers,policy['currency'],league)
        selected=next(s for s in searches if s['currency']==result['market_offer']['currency'])
        return dict(**result,checked=time.time(),url=selected['url'],query=selected['query'],
                    offers=offers,searches=searches,product_id=product['id'])
