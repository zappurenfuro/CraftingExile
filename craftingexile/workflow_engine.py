"""One input owner, durable item jobs, and explicit resume after every pause."""
import copy
import json
import time
import uuid
from decimal import Decimal
from .inventory import tab_role

from .workflow import (initialize, log, log_detail, settings_issues, reconcile, listing_candidates, record_listing,
                       direct_listing_cell)
from .workflow_schedule import due_listings, next_wake, checked, deadline, defer_locked
from .workflow_market import (merchant_price_action as price_action, money, MarketUnavailable, HumanVerification,
                              RateLimited, NoCompetingOffers, PriceCheckDeferred, ExchangeRateUnavailable,
                              AwakenedUnavailable)
from .inventory_refill import validate_refill
from .inventory_plan import make_plan
from .inventory_transfer import new_session
from .inventory_craft import pin_assignment
from .merchant_listing import (new_listing, listing_from_inventory, merchant_price_spec as price_spec, item_fingerprint,
                               PriceVerificationError)
from .workflow_vision import ObservationError, ListingGone, ListingLocked
from .workflow_perf import perf_of, publish
from .windows import BackendError, CraftCancelled


class WorkflowEngine:
    PUBLISH_SECONDS=5

    NO_OFFER_RETRY=900  # A product without competing offers is offered for listing again later.
    # A finished craft that will be listed anyway goes straight from the
    # inventory to the merchant (no store in tab 4 and take it back out).
    LIST_FROM_INVENTORY=True

    def __init__(self,state,stop,persist,live,market,emit=lambda message:None,clock=time.time,background=None):
        self.state,self.stop,self.live,self.market,self.emit,self.clock=state,stop,live,market,emit,clock
        self.flow=initialize(state)
        self._merchant_checked=None
        self._market_quotes={}
        # Due listings are priced over the network while crafting continues;
        # only a needed price change interrupts the craft. Off for test doubles.
        if background is None:
            from .workflow_market import MarketClient
            if isinstance(market,MarketClient):
                from .workflow_quotes import QuoteService
                background=QuoteService(market,stop,clock)
        self.quotes_bg=background or None
        self._price_backoff_until=0
        self._listing_deferred={}
        # Timings stay in memory and ride along with ordinary journal saves.
        self.perf=perf_of(live)
        if self.perf.enabled and market is not None:
            market.perf=self.perf
        self._save,self._published,self._rotated,self._interrupted=persist,None,False,None
        self.persist=self._timed_save if self.perf.enabled else persist

    def _timed_save(self,state):
        stamp=self.perf.now()
        if self._published is None or stamp-self._published>=self.PUBLISH_SECONDS:
            self.publish_timings(state)
            self._published=stamp
        from .storage import last_save_retries
        try:
            with self.perf.time('journal.save'):
                self._save(state)
        finally:
            retries=last_save_retries()
            if retries:
                self.perf.count('journal.save_retries',retries)
                self.perf.count('journal.saves_retried')

    def publish_timings(self,state=None):
        if not self.perf.enabled: return
        if publish(state if state is not None else self.state,self.perf,rotate=not self._rotated):
            self._rotated=True

    def _record_scan(self,tab,snapshot):
        if not self.perf.enabled: return
        try:
            records=snapshot.get('records',[])
            self.perf.count(f'scan.{tab}.scans')
            self.perf.count(f'scan.{tab}.read',sum(r.get('status')=='Read' and not r.get('copy_reused') for r in records))
            self.perf.count(f'scan.{tab}.reused',sum(bool(r.get('copy_reused')) for r in records))
            self.perf.count(f'scan.{tab}.empty',sum(r.get('status')=='Empty' for r in records))
            self.perf.count(f'scan.{tab}.empty_reused',sum(bool(r.get('empty_reused')) for r in records))
        except Exception:
            pass

    def _interruption_finished(self):
        if self._interrupted is not None:
            self.perf.since('phase.price_interruption',self._interrupted)
            self._interrupted=None

    def step(self,message):
        if self.stop.is_set(): raise RuntimeError('Workflow paused')
        self.flow.update(status='running',reason=message)
        log(self.state,message); self.persist(self.state); self.emit(message)

    def quote(self,product,raw):
        config=self.state['workflow_config']; policy=config['policies'][product['id']]
        self.step('Checking price: '+product['name'])
        cache_key=self._cache_key(product,policy,raw)
        cached=self._market_quotes.get(cache_key)
        if cached and 0<=self.clock()-cached['checked']<90:
            result=copy.deepcopy(cached)
            result['item_fingerprint']=item_fingerprint(raw)
            self.flow.setdefault('quotes',{})[product['id']]=result
            log(self.state,'Reused price checked '+str(int(self.clock()-result['checked']))+' seconds ago for '+product['name'])
            self.perf.count('price.reused')
            self.persist(self.state)
            return result
        try:
            with self.perf.time('price.lookup'):
                result=self.market.search(product,policy,config['league'],config['account'],raw)
        except NoCompetingOffers:
            # A completed search, not an outage: no reconnect or Ctrl+Alt+D.
            self.perf.count('price.no_offers'); raise
        except (HumanVerification,RateLimited): raise
        except ExchangeRateUnavailable as exc:
            # The offers were found; only the conversion is missing. Reconnecting
            # or the in-game check (which needs the same rate) cannot help.
            self.perf.count('price.rate_unavailable')
            raise PriceCheckDeferred(str(exc)) from exc
        except MarketUnavailable as first:
            if self.stop.is_set(): raise CraftCancelled('Price check paused')
            self.perf.count('price.retry')
            self.step('Price lookup failed: '+str(first)+'. Reconnecting to the price checker once')
            self.market.port=None
            try:
                with self.perf.time('price.lookup_retry'):
                    self.market.connect()
                    result=self.market.search(product,policy,config['league'],config['account'],raw)
            except (HumanVerification,RateLimited,NoCompetingOffers): raise
            except (AwakenedUnavailable,ExchangeRateUnavailable) as second:
                # Ctrl+Alt+D is Awakened's own shortcut and needs the same rate:
                # it cannot help. Prices wait; crafting continues.
                self.perf.count('price.awakened_unavailable')
                hint='. Open Awakened PoE Trade' if isinstance(second,AwakenedUnavailable) else ''
                raise PriceCheckDeferred(str(second)+hint) from second
            except MarketUnavailable as second:
                if self.stop.is_set(): raise CraftCancelled('Price check paused')
                self.step('Price lookup still unavailable: '+str(second)+'. Locating the item for Ctrl+Alt+D')
                with self.perf.time('price.fallback'):
                    try: point=self.live.price_point(raw,self.persist)
                    except ObservationError as exc:
                        # A read-only search found no copy of the item to check
                        # (for example the shop panel is not open). Nothing was
                        # moved; a possibly held item still raises BackendError.
                        self.perf.count('price.fallback_unlocated')
                        raise PriceCheckDeferred('Trade lookup ('+str(second)+') failed and the item for Ctrl+Alt+D '
                                                 'was not found ('+str(exc)+')') from exc
                    from .workflow_price_fallback import overlay_quote
                    try:
                        result=overlay_quote(self.live,product,policy,config['league'],config['account'],raw,self.market,point)
                    except (CraftCancelled,HumanVerification,RateLimited,NoCompetingOffers): raise
                    except Exception as exc:
                        # The overlay check only reads and ticks filters; it never
                        # moves an item. Its failure is a price outage, not a stop.
                        if self.stop.is_set(): raise CraftCancelled('Price check paused')
                        self.perf.count('price.fallback_failed')
                        raise PriceCheckDeferred('Trade lookup ('+str(second)+') and the in-game check ('+
                                                 (str(exc) or type(exc).__name__)+') both failed') from exc
        return self._accept(product,policy,raw,result,cache_key)

    def _cache_key(self,product,policy,raw):
        config=self.state['workflow_config']
        from .inventory import identify
        from .workflow_market import passive_price_range
        try: price_range=passive_price_range(product,identify(raw,'4') if raw else None)
        except (ValueError,KeyError): price_range=raw
        return json.dumps([product,policy,config['league'],config['account'],price_range],sort_keys=True)

    def _accept(self,product,policy,raw,result,cache_key,note=''):
        if result.get('currency')!=policy['currency'] or result.get('product_id')!=product['id']:
            raise MarketUnavailable('Price result does not match the requested product and currency')
        money(result['amount'])
        if not 0<=self.clock()-result.get('checked',0)<=180:
            raise MarketUnavailable('Price result is stale; no listing price changed')
        result['item_fingerprint']=item_fingerprint(raw)
        self._market_quotes[cache_key]=copy.deepcopy(result)
        self.flow.setdefault('quotes',{})[product['id']]=result
        log(self.state,'Price found'+note+': '+str(result['amount'])+' '+result['currency']+' for '+product['name'],
            source=result.get('source','trade lookup'))
        offer=result.get('market_offer')
        if offer and offer['currency']!=result['currency']:
            rate=result.get('exchange_rate',{})
            note=''
            if rate.get('stale'):
                note=' (latest readable rate, from '+time.strftime('%H:%M',time.localtime(rate.get('checked',0)))+')'
            log(self.state,'Compared Chaos and Divine offers. Lowest: '+offer['amount']+' '+offer['currency']+
                '; converted at '+str(result['chaos_per_divine'])+' Chaos per Divine'+note,
                exchange_rate=rate)
        self.persist(self.state)
        return result

    # ---- Price checks that do not need the game --------------------------------

    def price_gate(self):
        """Craft yield check: True only when a due listing needs game input.

        Without the background service, any due listing yields (the former
        behaviour). With it, due listings are quoted over the network while
        crafting continues. A kept price is recorded without touching the game;
        only a needed price change, or a quote the background could not get,
        parks the craft for the full in-game check.
        """
        if self.listing_waiting():
            self._yield_reason='listing'; return True
        self._yield_reason='price'
        now=self.clock()
        due=due_listings(self.state,now)
        if not due: return False
        if self.quotes_bg is None: return True
        if now<self._price_backoff_until: return False
        return 'game' in self._background_round(now).values()

    def _background_round(self,now):
        """Background outcome per due listing id: kept, pending or game."""
        outcomes={}
        for listing in due_listings(self.state,now):
            try: outcome=self._background_check(listing,now)
            except Exception as exc:
                log(self.state,'Background price check failed: '+str(exc)+'. Using the in-game check'); outcome='game'
            outcomes[listing['id']]=outcome
        return outcomes

    def _background_check(self,listing,now):
        product=next((p for p in self.state['catalog']['products'] if p['id']==listing['product_id']),None)
        if product is None: return 'game'
        config=self.state['workflow_config']; policy=config['policies'][product['id']]
        if policy['currency']!=listing['price']['currency']: return 'game'
        key=(listing['id'],deadline(listing))
        job=self.quotes_bg.get(key)
        if job is None:
            self.quotes_bg.request(key,(product,policy,config['league'],config['account'],listing['raw']))
            self.perf.count('price.background_requests')
            job=self.quotes_bg.get(key)
        if job is None or job['state']=='pending': return 'pending'
        self.quotes_bg.forget(key)
        if job['state']=='error':
            exc=job['error']
            if isinstance(exc,NoCompetingOffers):
                self._keep(listing,now,'No competing offers found; kept price '+self._price_text(listing))
                return 'kept'
            if isinstance(exc,(RateLimited,HumanVerification)):
                self._defer_prices(exc,now); return 'pending'
            if isinstance(exc,(ExchangeRateUnavailable,AwakenedUnavailable)):
                self._defer_prices(PriceCheckDeferred(str(exc)),now); return 'pending'
            log(self.state,'Background price lookup failed: '+str(exc)+'. Using the in-game check')
            return 'game'
        try:
            result=self._accept(product,policy,listing['raw'],job['result'],self._cache_key(product,policy,listing['raw']),
                                ' while crafting')
        except MarketUnavailable as exc:
            log(self.state,'Background price not usable: '+str(exc)+'. Using the in-game check'); return 'game'
        amount=price_action(self._current_price(listing),result['amount'],policy['minimum'],now-listing['changed'])
        if amount:
            self.perf.count('price.background_changes')
            return 'game'  # The fresh quote stays cached for the in-game edit.
        self._keep(listing,now,'Kept price: '+self._price_text(listing)+' (checked while crafting)')
        return 'kept'

    @staticmethod
    def _current_price(listing):
        old=listing['price']
        return str(Decimal(old['numerator'])/Decimal(old['denominator'])) if old.get('denominator') else old['amount']

    @staticmethod
    def _price_text(listing):
        return listing['price']['amount']+' '+listing['price']['currency']

    def _keep(self,listing,now,text):
        checked(listing,now,text)
        self.perf.count('price.kept_without_game')
        log(self.state,text+' for '+listing['name'])

    def _defer_prices(self,exc,now):
        wait=getattr(exc,'retry_after',None) if isinstance(exc,(RateLimited,PriceCheckDeferred)) else None
        wait=wait or (60 if isinstance(exc,RateLimited) else 900)
        self._price_backoff_until=max(self._price_backoff_until,now+wait)
        self.perf.count('price.deferred')
        log(self.state,'Price checks wait '+str(int(wait))+' s: '+str(exc)+'. Crafting continues; listings keep their prices')

    def _prices_due(self,now):
        return bool(due_listings(self.state,now)) and now>=self._price_backoff_until

    def remaining(self):
        config=copy.deepcopy(self.state['craft_config'])
        used=self.flow['attempts']
        from .workflow_limits import total_ceiling
        ceiling=total_ceiling(config['total_limit'],self.state['workflow_config']['max_currency'])
        config['total_limit']=ceiling-sum(used.values()) if ceiling else 0
        if ceiling and config['total_limit']<=0: raise RuntimeError('Workflow currency limit reached. Review usage before starting a new session')
        for key,entry in config['currencies'].items():
            entry['session_limit']=entry['limit']
            entry['prior_attempts']=used.get(key,0)
            entry['unlimited']=entry['limit']==0 and bool(entry.get('positions')) and ceiling==0
            # Saved zero means no per-currency ceiling in the workflow. Resolve
            # it to the remaining total budget before entering the craft worker;
            # an exhausted finite budget must still resolve to zero and stop.
            if entry['limit']==0 and entry.get('positions'):
                entry['limit']=config['total_limit']
            else:
                entry['limit']=max(0,entry['limit']-used.get(key,0))
        return config

    def finish_job(self):
        self.flow['job']=None
        self.persist(self.state)

    def scan(self,tab):
        """Retry a read-only scan once, never make decisions from partial stock."""
        for attempt in range(2):
            if self.stop.is_set(): raise CraftCancelled('Scan paused')
            try:
                snapshot=self.live.scan_merchant() if tab=='merchant' else self.live.scan(tab)
                records=snapshot.get('records',[])
                if (snapshot.get('state')!='Scan finished' or len(records)!=144
                        or any(r['status'] not in ('Read','Empty') for r in records)):
                    raise ObservationError('Incomplete '+tab_role(tab)+' scan; no stock decision made')
                return snapshot
            except (BackendError,ObservationError) as exc:
                if isinstance(exc,CraftCancelled) or self.stop.is_set() or attempt: raise
                self.live.guard()
                self.step(str(exc)+'. Rechecking the panel and reading it once more')

    def prepare_restart(self):
        """Reconcile the current item before restarting scheduling. Keep spend limits."""
        issues=settings_issues(self.state)
        if issues: raise ValueError('; '.join(issues))
        self.step('Restarting workflow: checking the current item')
        self.normalize_pending_price()
        job=self.flow.get('job')
        if job:
            if job['kind'] not in ('list','reprice','craft'):
                raise RuntimeError('Unknown unfinished operation. Export the workflow log for review')
            key='transfer_session' if job['kind']=='craft' else 'merchant_listing'
            phase=self.state.get(key,{}).get('phase')
            if phase not in ('ready','complete','price_pause','parked'):
                message=self.live.recover(self.persist,allow_dialog=True)
                log(self.state,message)
        if self.stop.is_set(): raise RuntimeError('Restart cancelled')
        # Never drop an item job. run() finishes the verified job before scanning
        # storage again, and refuses any phase recovery could not establish.
        self.flow.update(next_check=0,next_cycle=0,quotes={},epoch=self.flow['epoch']+1)
        log(self.state,'Workflow restarted. Current item, listings and currency limits kept')
        self.persist(self.state)

    def normalize_pending_price(self):
        job = self.flow.get('job') or {}
        session = self.state.get('merchant_listing', {})
        if job.get('kind') not in ('list', 'reprice') or session.get('phase') == 'complete':
            return
        old = session['price']
        whole = price_spec(old['amount'], old['currency'])
        if whole != old:
            session['price'] = whole
            log(self.state, f"Merchant price rounded up from {old['amount']} to {whole['amount']} {whole['currency']} (whole units required)")
            self.persist(self.state)

    def run_job(self):
        # Recover from the current screen on every Resume, not just Restart.
        self.normalize_pending_price()
        job=self.flow.get('job')
        if not job: return
        key='transfer_session' if job['kind']=='craft' else 'merchant_listing'
        phase=self.state.get(key,{}).get('phase')
        try:
            if phase not in ('ready','complete','price_pause','parked'):
                self.step('Checking the current screen and item')
                message=self.live.recover(self.persist,allow_dialog=True)
                log(self.state,message); self.persist(self.state)
        except ListingGone as gone:
            return self._listing_gone(gone)
        if not self.flow.get('job'): return
        for attempt in range(2):
            try: return self._run_job()
            except ListingGone as gone:
                return self._listing_gone(gone)
            except ListingLocked as locked:
                return self._listing_locked(locked)
            except (BackendError,ObservationError) as exc:
                if isinstance(exc,(CraftCancelled,PriceVerificationError)) or self.stop.is_set() or attempt: raise
                # Transfer intent is durable. A failed pickup/placement may
                # leave an item on the cursor, where Ctrl+C cannot inspect it.
                current=self.flow.get('job') or {}
                key='transfer_session' if current.get('kind')=='craft' else 'merchant_listing'
                if self.state.get(key,{}).get('phase') in ('pickup_pending','placement_pending','attention'):
                    raise BackendError(str(exc)+'. Transfer stopped; the item may still be held. '
                        'Place it in the recorded source cell or inventory staging slot, then use Check recovery') from exc
                self.step('Step did not finish: '+str(exc)+'. Checking the current item before choosing another action')
                # Recovery itself checks foreground, bounds, physical input and
                # item identity. If those fail, no second action is authorized.
                try: message=self.live.recover(self.persist,allow_dialog=True)
                except ListingGone as gone: return self._listing_gone(gone)
                log(self.state,message); self.persist(self.state)
                if not self.flow.get('job'): return

    def _listing_gone(self,gone):
        """Fallback: a listing to update has left its cell. Scan the shop to
        record what happened, then end the update without game input."""
        job=self.flow.get('job') or {}
        if job.get('kind')!='reprice': raise gone
        session=self.state['merchant_listing']
        self.step(str(gone)+'. Checking Merchant for a sale')
        snapshot=self.scan('merchant'); self.state['merchant']['snapshot']=snapshot
        reconcile(self.state,snapshot,self.clock())  # A listing absent from a full scan is recorded as sold.
        self._merchant_checked=self.clock()
        still=[x for x in self.flow['listings'] if x['status']=='listed' and x['fingerprint']==session['fingerprint']]
        if still:
            session['phase']='skipped'
            log(self.state,session['product_name']+' moved within Merchant; its price is checked again from its new cell')
        else:
            session['phase']='sold'
            log(self.state,session['product_name']+' sold before its price update; no price change needed')
        self.perf.count('workflow.fallback.listing_gone')
        self.finish_job()

    def _listing_locked(self,locked):
        """Fallback: the game refused to open a listing's price dialog while the
        listing is still in its cell (locked, for example in an active trade).
        Nothing was moved. Defer this one price edit on its journal row and
        retry it LOCKED_RETRY later (again after each further failure); all
        other work carries on. A new listing that fails this way still stops."""
        job=self.flow.get('job') or {}
        if job.get('kind')!='reprice': raise locked
        session=self.state['merchant_listing']
        dest=session.get('destination') or {}
        rows=[x for x in self.flow['listings'] if x['status'] in ('listed','missing')
              and x['fingerprint']==session['fingerprint']]
        listing=next((x for x in rows if x['cell']==[dest.get('row'),dest.get('column')]),rows[0] if rows else None)
        session['phase']='deferred'
        self.perf.count('workflow.fallback.listing_locked')
        if listing is None:
            log(self.state,str(locked)+'. The listing is no longer recorded; its price is checked again after the next Merchant scan')
            self._merchant_checked=None
        else:
            retry=defer_locked(listing,self.clock(),session.get('price'),str(locked))
            minutes=int(retry['next']-retry['failed'])//60
            log(self.state,f"{locked}. Price update deferred; retrying in {minutes} min (attempt {retry['attempts']}). Other work continues",
                listing=listing['id'],retry_at=retry['next'],attempts=retry['attempts'])
        self.finish_job()

    def _run_job(self):
        job=self.flow['job']
        if job['kind'] in ('list','reprice'):
            session=self.state['merchant_listing']
            phase=session['phase']
            if phase=='complete':
                record_listing(self.state,session,self.clock()); self.finish_job(); return
            if job['kind']=='list' and phase in ('ready','staged','dialog_pending','price_editing','price_submit_pending'):
                product=next(p for p in self.state['catalog']['products'] if p['id']==session['product_id'])
                policy=self.state['workflow_config']['policies'][product['id']]
                quote=self.flow.get('quotes',{}).get(product['id'],{})
                if (not 0<=self.clock()-quote.get('checked',0)<=180 or quote.get('currency')!=policy['currency']
                        or quote.get('item_fingerprint')!=session['fingerprint']):
                    try: quote=self.quote(product,session['raw'])
                    except (RateLimited,HumanVerification,PriceCheckDeferred) as exc:
                        if phase!='ready': raise
                        # Nothing was moved yet: drop this listing attempt; the
                        # product stays in storage and is offered again later.
                        self._defer_prices(exc,self.clock())
                        session['phase']='skipped'; self.finish_job(); return
                amount=price_action(None,quote['amount'],policy['minimum'],0)
                session['price']=price_spec(amount,policy['currency']); self.persist(self.state)
                phase=session['phase']
            if phase in ('dialog_pending','price_editing','price_submit_pending'):
                self.step('Current product is in the price dialog; verifying amount and currency')
                self.live.price_dialog(self.persist,editing=job['kind']=='reprice')
            elif job['kind']=='reprice':
                if phase!='ready': raise RuntimeError('Price edit could not be reconciled with the current screen')
                if session.get('observed_price'):
                    # Explicit Resume may retry the pinned intended price after
                    # recovery verifies the same item. Never adopt a mismatch as
                    # the target, or defer its correction to the 15-minute timer.
                    product=next(p for p in self.state['catalog']['products'] if p['id']==session['product_id'])
                    policy=self.state['workflow_config']['policies'][product['id']]
                    observed=session['observed_price']
                    if observed['currency']!=policy['currency'] or session['price']['currency']!=policy['currency']:
                        raise RuntimeError('Observed listing uses a different currency than its product policy')
                    if money(session['price']['amount']) < money(policy['minimum']):
                        raise RuntimeError('Pending price is below the current minimum; review it before resuming')
                self.step('Updating '+session['product_name'])
                with self.perf.time('phase.reprice'):
                    self.live.reprice(session,self.persist)
            else:
                if phase=='ready':
                    self.step('Taking '+session['product_name']+' from storage')
                    with self.perf.time('phase.listing.stage'):
                        self.live.stash(); self.live.select('4'); self.live.listing_transfer('stage',self.persist)
                if session['phase']=='staged':
                    self.step('Listing '+session['product_name']+' in Merchant')
                    with self.perf.time('phase.listing.merchant_scan'):
                        snapshot=self.scan('merchant')
                    self._record_scan('merchant',snapshot)
                    count=sum((r.get('item') or {}).get('product_id')==session['product_id'] for r in snapshot['records'])
                    self.state['merchant']['snapshot']=snapshot
                    self._adopt_listing_scan(snapshot)
                    if count>=product['listing_target']:
                        # Fallback: nothing to list after all. Put the product back
                        # in its storage cell so crafting can use the staging slot.
                        self.step('Merchant target for '+session['product_name']+' is already met. Returning it to Results')
                        self.perf.count('workflow.fallback.listing_returned')
                        self.live.stash(); self.live.select('4'); self.live.listing_transfer('return',self.persist)
                        if session['phase']!='returned': raise RuntimeError('Product could not be verified back in storage')
                        self.finish_job(); return
                    self._ensure_free_destination(session,snapshot)
                    self.persist(self.state)
                    with self.perf.time('phase.listing.place'):
                        self.live.listing_transfer('place',self.persist)
                    with self.perf.time('phase.listing.price_dialog'):
                        self.live.price_dialog(self.persist)
                elif session['phase']!='complete':
                    raise RuntimeError('Listing was interrupted. Resolve the held item or price dialog, then use Check recovery')
            if session['phase']!='complete': raise RuntimeError('Listing needs verification')
            record_listing(self.state,session,self.clock()); self.finish_job(); return
        session=self.state['transfer_session']
        if session['phase']=='ready' and self.price_gate():
            if self._interrupted is None: self._interrupted=self.perf.now()
            self.flow['suspended_craft']=copy.deepcopy(job); self.flow['job']=None
            self.persist(self.state); return
        if session['phase']=='parked':
            if self.price_gate():
                if self._interrupted is None: self._interrupted=self.perf.now()
                self.flow['suspended_craft']=copy.deepcopy(job); self.flow['job']=None
                self.persist(self.state); return
            self.step('Returning to the unfinished craft')
            with self.perf.time('phase.unpark'):
                self.live.stash(); self.live.select('3'); self.live.transfer('unpark',self.persist)
            session['price_pause']=False; self.persist(self.state)
            self._interruption_finished()
        if session['phase']=='price_pause':
            self.park_craft(job); return
        if session['phase']=='ready':
            self._interruption_finished()
            self.step('Taking one base from Bases')
            with self.perf.time('phase.take_base'):
                self.live.stash(); self.live.select('3'); self.live.transfer(1,self.persist)
        if session['phase']=='staged':
            self.step('Crafting '+session['recipe'])
            crafting_started=self.perf.now()
            slice_clock_start=self.clock()
            self.live.stash(); self.live.select('currency')
            previous={name:copy.deepcopy(self.flow[name]) for name in ('attempts','counts')}
            prev_job={name:copy.deepcopy(job.get('craft_'+name,{})) for name in ('attempts','counts')}
            def save(current):
                craft=current['transfer_session'].get('craft',{})
                for name in previous:
                    self.flow[name]={k:previous[name].get(k,0)+craft.get(name,{}).get(k,0)
                                     for k in set(previous[name])|set(craft.get(name,{}))}
                    job['craft_'+name]={k:prev_job[name].get(k,0)+craft.get(name,{}).get(k,0)
                                        for k in set(prev_job[name])|set(craft.get(name,{}))}
                self.persist(current)
            def craft_event(event):
                if event['type']=='log':
                    # Per-roll lines go to a bounded stream so they cannot push
                    # listing, sale and price events out of the durable log.
                    (log_detail if event.get('detail') else log)(self.state,event['message'])
                    self.emit(event['message'])
            try:
                result=self.live.craft(self.remaining(),save,craft_event,
                                       yield_check=self.price_gate)
            finally:
                elapsed=max(0.0,float(self.clock()-slice_clock_start))
                job['craft_seconds']=round(float(job.get('craft_seconds',0.0))+elapsed,3)
            save(self.state)
            self.perf.since('phase.craft.'+str(result.get('status')),crafting_started)
            if result['status']=='yielded':
                self.park_craft(job); return
            if result['status']!='success': raise RuntimeError(result['message'])
        if session['phase']=='product_ready' and self._list_from_inventory(job,session): return
        if session['phase']=='product_ready':
            self.step('Storing '+session['craft']['product']['name'])
            with self.perf.time('phase.store'):
                self.live.stash(); self.live.select('4')
                self._transfer_to_free_cell(2,'4','destination','product_ready')
        if session['phase']!='complete': raise RuntimeError('Craft or transfer was interrupted. Use Check recovery before resuming')
        # Mark completion before clearing the job so restart cannot count it twice.
        if not job.get('counted'):
            self._count_craft(job,session)
            self.persist(self.state)
        self.finish_job()

    def _count_craft(self,job,session):
        self.flow['crafts']+=1; job['counted']=True
        recipe_id=session.get('assignment',{}).get('id')
        recipe_name=session.get('recipe') or session.get('assignment',{}).get('name') or str(recipe_id or 'Unknown')
        stats_key=str(recipe_id or recipe_name)
        stats=self.flow.setdefault('recipe_stats',{}).setdefault(
            stats_key,
            dict(id=recipe_id or stats_key,name=recipe_name,crafts=0,seconds=0.0,counts={},attempts={},products={}),
        )
        stats['name']=recipe_name
        stats['crafts']=int(stats.get('crafts',0))+1
        stats['seconds']=round(float(stats.get('seconds',0.0))+max(0.0,float(job.get('craft_seconds',0.0))),2)
        for field in ('counts','attempts'):
            target=stats.setdefault(field,{})
            for currency,used in (job.get('craft_'+field) or {}).items():
                if used:
                    target[currency]=int(target.get(currency,0))+int(used)
        product_name=((session.get('craft') or {}).get('product') or {}).get('name')
        if not product_name:
            raw=session.get('raw') or ''
            if raw:
                from .merchant import classify
                hit=classify(raw,self.state['catalog'])
                if hit.get('kind')=='Product':
                    product_name=hit.get('product_name')
        if product_name:
            prods=stats.setdefault('products',{})
            prods[product_name]=int(prods.get(product_name,0))+1
        if recipe_id:
            self.flow['refill_turn']=self.flow.get('refill_turn',0)+1
            self.flow.setdefault('refill_served',{})[recipe_id]=self.flow['refill_turn']

    def _list_from_inventory(self,job,session):
        """Hand a finished craft in inventory staging straight to a listing.

        Only when it would be listed next anyway: selling is on, its listing
        target is not met, tab 5 has a free cell and a price is available now.
        Otherwise (or on any price problem) it is stored in tab 4 as before.
        The handover is one journal write: the craft is complete and counted,
        and the listing owns the item in staging. Placing it still verifies the
        item's identity in staging first; a met target returns it to the craft's
        reserved tab 4 cell.
        """
        config=self.state['workflow_config']
        if not self.LIST_FROM_INVENTORY or not config['sell'] or job.get('counted'): return False
        now=self.clock()
        if now<self._price_backoff_until: return False
        from .merchant import classify
        raw=session.get('raw') or ''
        item=classify(raw,self.state['catalog']) if raw else {}
        if item.get('kind')!='Product': return False
        product=next((p for p in self.state['catalog']['products'] if p['id']==item['product_id']),None)
        if product is None or self._listing_deferred.get(product['id'],0)>now: return False
        cell=direct_listing_cell(self.state,product)
        destination=session.get('destination') or {}
        if cell is None or destination.get('tab')!='4': return False
        policy=config['policies'][product['id']]
        try: quote=self.quote(product,raw)
        except NoCompetingOffers:
            self._listing_deferred[product['id']]=now+self.NO_OFFER_RETRY
            log(self.state,'No competing offers for '+product['name']+'; it is stored and offered again in '
                +str(self.NO_OFFER_RETRY//60)+' minutes')
            return False
        except (RateLimited,HumanVerification,PriceCheckDeferred) as exc:
            self._defer_prices(exc,now); return False
        amount=price_action(None,quote['amount'],policy['minimum'],0)
        listing=listing_from_inventory(self.state,raw,destination,price_spec(amount,policy['currency']),cell)
        self._count_craft(job,session)
        session['phase']='complete'
        from .inventory import now as stamp
        session.setdefault('events',[]).append(dict(time=stamp(),phase='complete',
                                      message='Handed to a merchant listing in inventory staging'))
        self.state['merchant_listing']=listing
        self.flow['job']=dict(kind='list')
        self.persist(self.state)
        self.perf.count('workflow.listed_from_inventory')
        log(self.state,'Listing '+product['name']+' straight from the inventory (no store and re-take from Results)')
        return True

    def _adopt_listing_scan(self,snapshot):
        """A listing's full merchant scan also serves as the periodic sales
        check. If it cannot be reconciled, nothing changes and the regular
        check runs (and reports) at the next cycle as before."""
        try: reconcile(copy.deepcopy(self.state),snapshot,self.clock())
        except Exception: return
        reconcile(self.state,snapshot,self.clock())
        self._merchant_checked=self.clock()
        self.persist(self.state)

    # ---- Fallbacks that only run after an error --------------------------------

    TRANSIENT_RETRY_DELAYS=(3,10,30)
    _HELD=('pickup_pending','placement_pending','attention','dialog_close_pending')

    def _item_may_be_held(self):
        """Only the player can safely resolve an item that may be on the cursor."""
        job=self.flow.get('job') or {}
        if job.get('kind')=='craft': phase=self.state.get('transfer_session',{}).get('phase')
        elif job.get('kind') in ('list','reprice'): phase=self.state.get('merchant_listing',{}).get('phase')
        else: return False
        return phase in self._HELD

    def _retryable(self,exc):
        if self.stop.is_set() or isinstance(exc,(CraftCancelled,PriceVerificationError)): return False
        return (isinstance(exc,(BackendError,ObservationError,TypeError,AttributeError,KeyError,IndexError))
                and not self._item_may_be_held())

    @staticmethod
    def _destination_taken(exc):
        text=str(exc)
        return 'The destination contains an item' in text or 'Could not verify an empty cell' in text

    FREE_CELL_TRIES=8

    def _mark_taken(self,tab,cell,reason):
        """A cell the last scan showed empty holds an item now (for example
        bases added by hand since the scan). Keep this and later fallback
        picks, and the storage planner, away from it until the next scan."""
        for record in self.state.get('snapshots',{}).get(tab,{}).get('records',[]):
            if (record.get('row'),record.get('column'))==cell:
                record['visual']=dict(record.get('visual') or {},empty_candidate=False)
                record['taken']=reason[:160]
        cache=getattr(self.live,'scan_cache',None)
        if cache is not None: cache.invalidate(tab,cell[0],cell[1])  # The next scan reads it again.

    def _free_stash_cell(self,tab,exclude):
        """An empty cell from the latest scan of ``tab``; verified again before use.

        Searched from the bottom-right: Ctrl+click fills a stash tab from the
        top-left, so items added by hand since the scan land there first."""
        session=self.state.get('transfer_session',{})
        used={(c.get('row'),c.get('column')) for c in (session.get('source',{}),session.get('destination',{}))
              if c.get('tab')==tab}
        for record in reversed(self.state.get('snapshots',{}).get(tab,{}).get('records',[])):
            cell=(record['row'],record['column'])
            if (record.get('status')=='Empty' and (record.get('visual') or {}).get('empty_candidate',True)
                    and cell not in exclude and cell not in used):
                return record
        return None

    def _transfer_to_free_cell(self,leg,tab,key,expected):
        """Transfer; if the stash cell is unexpectedly taken, use another verified-empty cell.

        A taken destination is found before any click (the leg's phase is
        unchanged), so choosing another cell cannot move anything twice.
        """
        tried=set()
        for attempt in range(self.FREE_CELL_TRIES):
            try:
                self.live.transfer(leg,self.persist); return
            except BackendError as exc:
                session=self.state['transfer_session']
                if (isinstance(exc,CraftCancelled) or self.stop.is_set()
                        or session.get('phase')!=expected or not self._destination_taken(exc)):
                    raise
                cell=session[key]; old=(cell['row'],cell['column']); tried.add(old)
                self._mark_taken(tab,old,str(exc))
                free=None if attempt==self.FREE_CELL_TRIES-1 else self._free_stash_cell(tab,tried)
                if free is None:
                    self.persist(self.state)  # Keep the taken marks for the next try.
                    raise
                cell.update(row=free['row'],column=free['column'],x=free['x'],y=free['y'])
                self.perf.count('workflow.fallback.free_cell')
                log(self.state,f"{tab_role(tab)} R{old[0]} C{old[1]} is taken ({exc}). Using the empty cell R{free['row']} C{free['column']} instead")
                self.persist(self.state)

    def _ensure_free_destination(self,session,snapshot):
        """Choose another empty merchant cell when the recorded one is taken."""
        dest=session['destination']; cell=(dest['row'],dest['column'])
        occupied={tuple(x['cell']) for x in self.flow['listings'] if x['status'] in ('listed','missing')}
        records={(r['row'],r['column']):r for r in snapshot['records']}
        if records.get(cell,{}).get('status')=='Empty' and cell not in occupied: return
        free=[c for c,r in sorted(records.items()) if r['status']=='Empty' and c not in occupied]
        if not free: raise RuntimeError('Merchant has no empty cell. Product kept in inventory')
        from .merchant import merchant_grid
        row,col=free[0]
        session['destination']=dict(tab='5',row=row,column=col,point=list(merchant_grid(self.state['merchant']).point(row,col)))
        self.perf.count('workflow.fallback.merchant_cell')
        log(self.state,f'Merchant cell R{cell[0]} C{cell[1]} is taken; listing in R{row} C{col} instead')

    def park_craft(self,job):
        self.step(('Products are waiting to be listed' if getattr(self,'_yield_reason','price')=='listing' else 'Price check due')
                  +'. Parking the unfinished item in its source cell')
        if self._interrupted is None: self._interrupted=self.perf.now()
        with self.perf.time('phase.park'):
            self.live.stash(); self.live.select('3')
            self._transfer_to_free_cell('park','3','source','price_pause')
        if self.state['transfer_session']['phase']!='parked':
            raise RuntimeError('Unfinished item was not verified in storage; price check deferred')
        self.flow['suspended_craft']=copy.deepcopy(job)
        self.flow['job']=None; self.persist(self.state)

    def monitor_prices(self,background=False,scan=True):
        """Sales check and due prices. With ``background`` (and the service),
        due prices are looked up over the network while the workflow goes on;
        only listings whose price must change are edited now."""
        if not self.state['workflow_config']['sell']: return
        if scan:
            self.step('Checking Merchant')
            with self.perf.time('phase.merchant_scan'):
                snapshot=self.scan('merchant')
            self._record_scan('merchant',snapshot)
            self.state['merchant']['snapshot']=snapshot
            reconcile(self.state,snapshot,self.clock()); self.persist(self.state)
        with self.perf.time('phase.price_checks'):
            if background and self.quotes_bg is not None:
                if self.clock()>=self._price_backoff_until:
                    game={lid for lid,outcome in self._background_round(self.clock()).items() if outcome=='game'}
                    if game: self.check_prices(only=game)
            else:
                self.check_prices()
        if scan: self._merchant_checked=self.clock()

    def _waiting_candidates(self,now):
        if not self.state['workflow_config']['sell'] or now<self._price_backoff_until: return []
        if not (self.state.get('merchant') or {}).get('snapshot'): return []  # No shop scan yet
        return [c for c in listing_candidates(self.state) if self._listing_deferred.get(c['product']['id'],0)<=now]

    def _try_listing(self,now):
        """List one stored product when one is waiting and can be priced now."""
        config=self.state['workflow_config']
        candidates=self._waiting_candidates(now)
        if not candidates: return False
        candidate=candidates[0]; product=candidate['product']; policy=config['policies'][product['id']]
        self._listing_gate=None
        try:
            quote=self.quote(product,candidate['source']['raw'])
        except NoCompetingOffers:
            # Never guess a price: keep the product in storage, retry later, keep crafting.
            self._listing_deferred[product['id']]=now+self.NO_OFFER_RETRY
            log(self.state,'No competing offers for '+product['name']+'; it stays in storage and is offered again in '
                +str(self.NO_OFFER_RETRY//60)+' minutes. Crafting continues')
            return False
        except (RateLimited,HumanVerification,PriceCheckDeferred) as exc:
            self._defer_prices(exc,now); return False
        amount=price_action(None,quote['amount'],policy['minimum'],0)
        src,dest=candidate['source'],candidate['destination']
        self.state['merchant_listing']=new_listing(self.state,src['row'],src['column'],amount,policy['currency'],(dest['row'],dest['column']))
        self.flow['job']=dict(kind='list'); self.persist(self.state); self.run_job(); return True

    LISTING_GATE_SECONDS=60

    def listing_waiting(self):
        """Craft yield check: a stored product can be listed now. Recomputed at
        most once a minute; a failed price sets the backoff, so a closed
        Awakened PoE Trade never makes the craft park over and over."""
        now=self.clock()
        gate=getattr(self,'_listing_gate',None)
        if gate and 0<=now-gate[0]<self.LISTING_GATE_SECONDS: return gate[1] and now>=self._price_backoff_until
        try: waiting=bool(self._waiting_candidates(now))
        except Exception: waiting=False  # A display-only estimate never stops a craft.
        self._listing_gate=(now,waiting)
        return waiting

    def resume_suspended(self):
        # Keep this journal until all outstanding price actions are verified.
        # Between listings the shop was just scanned by the listing itself.
        stale=self._merchant_checked is None or self.clock()-self._merchant_checked>=60
        if stale or self._prices_due(self.clock()): self.monitor_prices()
        if self.stop.is_set(): raise CraftCancelled('Workflow paused')
        if self.flow.get('job'): raise RuntimeError('Price action still needs recovery')
        # Products waiting in storage are listed while the craft stays parked,
        # one per pass; the run loop returns here until none can be listed.
        if self._waiting_candidates(self.clock()):
            self.step('Listing stored products before returning to the craft')
            with self.perf.time('phase.storage.scan_4'):
                self.live.stash(); self.live.select('4')
                snapshot=self.scan('4')
            self._record_scan('4',snapshot)
            self.state['snapshots']['4']=snapshot; self.persist(self.state)
            if self._try_listing(self.clock()):
                self.perf.count('workflow.listed_during_craft'); return
        self._listing_gate=None
        self.perf.count('phase.price_interruptions')
        self.flow['job']=self.flow.pop('suspended_craft')
        log(self.state,'Price checks complete. Returning to the unfinished craft')
        self.persist(self.state)

    def check_prices(self,only=None):
        config=self.state['workflow_config']
        if self.clock()<self._price_backoff_until: return
        for listing in due_listings(self.state,self.clock()):
            if only is not None and listing['id'] not in only: continue
            product=next(p for p in self.state['catalog']['products'] if p['id']==listing['product_id'])
            policy=config['policies'][product['id']]
            if policy['currency']!=listing['price']['currency']:
                raise RuntimeError('Existing listing currency differs from the policy for '+product['name'])
            listing['check_state']='checking'; self.persist(self.state)
            try:
                quote=self.quote(product,listing['raw'])
            except NoCompetingOffers:
                self._keep(listing,self.clock(),'No competing offers found; kept price '+self._price_text(listing))
                self.persist(self.state); continue
            except (RateLimited,HumanVerification,PriceCheckDeferred) as exc:
                listing.update(check_state='failed',check_result='Check deferred: '+str(exc))
                self._defer_prices(exc,self.clock()); self.persist(self.state); return
            except Exception as exc:
                listing.update(check_state='failed',check_result='Check incomplete: '+str(exc))
                self.persist(self.state); raise
            old=listing['price']
            current=str(Decimal(old['numerator'])/Decimal(old['denominator'])) if old.get('denominator') else old['amount']
            amount=price_action(current,quote['amount'],policy['minimum'],self.clock()-listing['changed'])
            if amount:
                dest=listing['cell']; point=self.state['merchant']['grid']
                from .merchant import merchant_grid
                session=dict(version=1,phase='ready',raw=listing['raw'],fingerprint=listing['fingerprint'],
                    product_id=product['id'],product_name=product['name'],name=listing['name'],price=price_spec(amount,policy['currency']),
                    source={},
                    staging=dict(tab='inventory',point=self.state['transfer_setup']['point']),
                    destination=dict(tab='5',row=dest[0],column=dest[1],point=list(merchant_grid(self.state['merchant']).point(*dest))),
                    calibration=copy.deepcopy(dict(grid=self.state['grid'],setup=self.state['transfer_setup'],merchant_grid=point,bounds=self.state['merchant']['window_rect'])),events=[])
                from .inventory import Grid
                grid=Grid(tuple(self.state['grid']['first']),tuple(self.state['grid']['last']))
                session['source']=dict(tab='4',row=1,column=1,point=list(grid.point(1,1)))
                self.state['merchant_listing']=session; self.flow['job']=dict(kind='reprice')
                self.persist(self.state); self.run_job()
                outcome=self.state['merchant_listing'].get('phase')
                if outcome=='skipped': continue  # Moved: checked again from its new cell.
                if outcome=='deferred': continue  # Locked: retried on its own timer.
                if outcome=='sold':
                    checked(listing,self.clock(),'Sold before its price update'); self.persist(self.state); continue
            checked(listing,self.clock(),('Updated: '+str(amount)+' '+policy['currency']) if amount else 'Kept price: '+old['amount']+' '+old['currency'])
            self.persist(self.state)

    def cycle(self):
        busy=self._cycle()
        if (not busy and self.quotes_bg is not None and self.state['workflow_config']['sell']
                and self._prices_due(self.clock())):
            # Nothing to craft or list: no work to overlap with, so due prices
            # are finished in the foreground as before 1.0.29.
            self.monitor_prices(scan=False)
        return busy

    def _cycle(self):
        config=self.state['workflow_config']
        stale=self._merchant_checked is None or self.clock()-self._merchant_checked>=60
        if config['sell'] and self.quotes_bg is None and (stale or self._prices_due(self.clock())):
            self.monitor_prices()
        elif config['sell'] and self.quotes_bg is not None and (stale or self._prices_due(self.clock())):
            self.monitor_prices(background=True,scan=stale)
        self.step('Checking storage')
        storage_started=self.perf.now()
        with self.perf.time('phase.storage.open_and_empty_check'):
            self.live.stash(); self.live.empty_inventory()
        for tab in ('3','4'):
            with self.perf.time('phase.storage.scan_'+tab):
                self.live.select(tab)
                snapshot=self.scan(tab)
            self._record_scan(tab,snapshot)
            self.state['snapshots'][tab]=snapshot; self.persist(self.state)
            if snapshot['state']!='Scan finished' or len(snapshot['records'])!=144 or any(r['status']=='Unread' for r in snapshot['records']):
                cells=', '.join(f"row {r['row']}, column {r['column']}" for r in snapshot['records'] if r['status']=='Unread')
                raise RuntimeError(f"{tab_role(tab)} scan incomplete ({len(snapshot['records'])}/144 cells)"+
                                   (': unread '+cells if cells else '')+'; no stock decision made')
        self.perf.since('phase.storage_check',storage_started)
        if config['sell']:
            if self._prices_due(self.clock()):
                if self.quotes_bg is None: self.monitor_prices()
                else: self.monitor_prices(background=True,scan=False)
            if self._try_listing(self.clock()): return True
        if config['refill']:
            plan=make_plan(self.state); self.flow['plan']=plan; self.persist(self.state)
            if any(p['shortfall']>0 for p in plan['stock']):
                jobs=[j for j in plan['jobs'] if j['status']=='Preview available']
                if not jobs:
                    issues=list(dict.fromkeys(i for j in plan['jobs'] for i in j['issues']))
                    # Calibration and assignment problems need the player; stock
                    # conditions (no base, no free cell, a stale scan) do not.
                    setup=[i for i in issues if any(w in i.casefold() for w in ('grid','calibration','audited','reference'))]
                    if setup or plan.get('unassigned') or not plan['jobs']:
                        raise RuntimeError('Storage needs items but no craft is available: '+'; '.join(issues or ['Check bases, assignments, and free storage cells']))
                    if set(issues)=={'No eligible observed base for these products'}:
                        notice='No eligible bases in Bases. Add bases to resume crafting; price monitoring continues.'
                    else:
                        # Fallback: nothing can be crafted right now. Keep selling
                        # and check stock again next cycle instead of pausing.
                        notice=('No craft is possible right now: '+'; '.join(issues or ['check bases, assignments and free storage cells'])
                                +'. Selling and price checks continue; stock is checked again next cycle.')
                    if self.flow.get('stock_notice')!=notice:
                        self.flow['stock_notice']=notice; log(self.state,notice)
                    self.persist(self.state); return False
                self.flow['stock_notice']=''
                # A craft limit of 0 means unlimited crafts; the currency limits still apply.
                if config['max_crafts'] and self.flow['crafts']>=config['max_crafts']: raise RuntimeError('Craft limit reached. Review the session before starting another')
                self.remaining()
                job=jobs[0]
                if job.get('priority_product'):
                    product=next(p for p in plan['stock'] if p['id']==job['priority_product'])
                    log(self.state,'Next craft: '+product['name']+' has '+str(job['priority_stock'])+
                        ' finished items in storage and active listings',recipe=job['recipe'])
                self.state['transfer_session']=new_session(self.state,job)
                pin_assignment(self.state,self.state['transfer_session'],job['recipe_id'])
                self.flow['job']=dict(kind='craft'); self.persist(self.state); self.run_job(); return True
        self.flow['stock_notice']=''
        return False

    def run(self):
        try:
            issues=settings_issues(self.state)
            if issues: raise ValueError('; '.join(issues))
            if not self.flow['session_id']: self.flow['session_id']=uuid.uuid4().hex
            failures=0
            while not self.stop.is_set():
                try:
                    # A guided first craft ends only after its item has reached
                    # storage or a verified listing. A listing handoff still has
                    # a job, so it cannot be mistaken for completed placement.
                    trial=(self.state.get('cluster_setup') or {}).get('first_run') or {}
                    if (trial.get('active') and not self.flow.get('job')
                            and not self.flow.get('suspended_craft')
                            and self.flow['crafts'] >= trial.get('crafts_before', self.flow['crafts']) + 1
                            and self.state.get('transfer_session',{}).get('phase') == 'complete'):
                        from .inventory import now
                        trial.update(active=False, finished=now())
                        self.flow['reason']='First craft finished. Review the result before continuing.'
                        log(self.state,self.flow['reason'])
                        self.persist(self.state)
                        break
                    # An interrupted price edit takes precedence over the parked
                    # craft. Neither journal is dropped on failure or restart.
                    if self.flow['job']:
                        self.run_job(); failures=0; continue
                    if self.flow.get('suspended_craft'):
                        self.resume_suspended(); failures=0; continue
                    validate_refill(self.state)
                    if self.cycle(): failures=0; continue
                    failures=0
                except Exception as exc:
                    # Fallback: a screen or read error with no item in doubt is
                    # retried after a short wait. Recovery observes the screen
                    # again before any input. Input stops and a possibly held
                    # item still pause at once.
                    if not self._retryable(exc) or failures>=len(self.TRANSIENT_RETRY_DELAYS): raise
                    delay=self.TRANSIENT_RETRY_DELAYS[failures]; failures+=1
                    self.perf.count('workflow.fallback.retries')
                    log(self.state,f'{exc}. Trying again in {delay} s ({failures}/{len(self.TRANSIENT_RETRY_DELAYS)}); nothing was moved')
                    try: self.live.diagnostic(str(exc))
                    except Exception: pass
                    self.flow.update(status='waiting',reason=f'Recovering: {exc}')
                    self.persist(self.state); self.emit(self.flow['reason'])
                    if self.stop.wait(delay): break
                    continue
                wake=next_wake(self.state,self.clock())
                if self.clock()<self._price_backoff_until and due_listings(self.state,self.clock()):
                    wake=max(wake,self._price_backoff_until)
                reason=self.flow.get('stock_notice') or 'Monitoring listings and stock'
                self.flow.update(status='waiting',reason=reason,next_cycle=wake)
                self.persist(self.state); self.emit(self.flow['reason'])
                if self.stop.wait(max(0,wake-self.clock())): break
        except Exception as exc:
            self.flow['reason']=str(exc); log(self.state,str(exc))
            for listing in self.flow['listings']:
                if listing.get('check_state')=='checking':
                    listing.update(check_state='failed',check_result='Check incomplete: '+str(exc))
            try: self.live.diagnostic(str(exc))
            except Exception: pass  # A diagnostic must never trigger recovery input.
        finally:
            if self.quotes_bg is not None: self.quotes_bg.close()
            self.flow['status']='paused'
            self.publish_timings()
            self.persist(self.state); self.emit(self.flow['reason'])
