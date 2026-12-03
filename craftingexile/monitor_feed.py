"""Read-only journal projection. This module never writes a workflow data file."""
import ctypes
import json
import math
import os
import sys
import time
from decimal import Decimal, InvalidOperation
from pathlib import Path

from .workflow_activity import merged_activity
from .workflow_schedule import listing_view


def open_shared_text(path):
    """Permit ReplaceFileW on the display feed while a viewer is reading it."""
    if os.name!='nt': return Path(path).open('r',encoding='utf-8-sig')
    import msvcrt
    from ctypes import wintypes as w
    k=ctypes.WinDLL('kernel32',use_last_error=True)
    k.CreateFileW.argtypes=[w.LPCWSTR,w.DWORD,w.DWORD,w.LPVOID,w.DWORD,w.DWORD,w.HANDLE]
    k.CreateFileW.restype=w.HANDLE; k.CloseHandle.argtypes=[w.HANDLE]
    handle=k.CreateFileW(str(path),0x80000000,0x7,None,3,0x80,None)
    if handle==ctypes.c_void_p(-1).value: raise ctypes.WinError(ctypes.get_last_error())
    try: fd=msvcrt.open_osfhandle(handle,os.O_RDONLY|os.O_BINARY)
    except Exception:
        k.CloseHandle(handle); raise
    try: return os.fdopen(fd,'r',encoding='utf-8-sig')
    except Exception:
        os.close(fd); raise


def default_feed():
    return Path(os.environ.get('PUBLIC', r'C:\Users\Public')) / 'Documents' / 'CraftingExileMonitor' / 'status.json'


def resolve_feed(root=None, *, dev=False, frozen=None, platform=None, env=None):
    """Choose the shared Monitor feed for live packaged builds, isolated path for tests/source dev."""
    env = os.environ if env is None else env
    override = str(env.get('CRAFTINGEXILE_MONITOR_FEED') or '').strip()
    if override:
        return Path(override)
    if frozen is None:
        frozen = bool(getattr(sys, 'frozen', False))
    if platform is None:
        try:
            from PySide6.QtWidgets import QApplication
            app = QApplication.instance()
            platform = app.platformName() if app is not None else ''
        except Exception:
            platform = ''
    headless = str(platform).lower() in ('offscreen', 'minimal')
    if frozen and not headless:
        return default_feed()
    if (dev or headless) and root is not None:
        return Path(root) / 'monitor' / 'status.json'
    return default_feed()


_STORAGE = {}


def storage_view(state):
    """Counts only: what stash tabs 3 and 4 held at their last scan.

    No item text leaves the journal. Classification runs only when a scan or
    the catalog changed, not on every journal save.
    """
    snapshots = state.get('snapshots') or {}
    catalog = state.get('catalog') or {}
    try:
        key = json.dumps([[(snapshots.get(tab) or {}).get(field) for field in ('started', 'finished', 'state')]
                          + [len((snapshots.get(tab) or {}).get('records', []))] for tab in ('3', '4')]
                         + [catalog], sort_keys=True, default=str)
    except (TypeError, ValueError):
        return None
    if _STORAGE.get('key') == key:
        return json.loads(_STORAGE['value'])
    try:
        from .inventory_catalog import stock_report
        stock, positions = stock_report(snapshots, catalog)
        tab4 = (snapshots.get('4') or {}).get('records', [])
        tab3 = (snapshots.get('3') or {}).get('records', [])
        stored = sum(p['observed'] for p in stock)
        value = dict(
            checked=(snapshots.get('4') or {}).get('finished') or '',
            products=[dict(name=p['name'], stored=p['observed'], target=p['target'], listing_target=p['listing_target'])
                      for p in stock],
            other=max(0, sum(1 for r in tab4 if r.get('raw')) - stored),
            free=sum(1 for r in tab4 if r.get('status') == 'Empty'),
            bases=sum(1 for r in tab3 if r.get('raw')),
            base_free=sum(1 for r in tab3 if r.get('status') == 'Empty'),
            recipes=[dict(name=r['name'], bases=len(positions.get(r['id'], [])), enabled=bool(r.get('enabled')))
                     for r in catalog.get('recipes', [])])
    except Exception:  # The feed must never fail because of a display summary.
        return None
    _STORAGE.update(key=key, value=json.dumps(value))
    return value


_LEDGER = {}


def sale_product(sale, names):
    """The product's name. Sales recorded before 1.0.15 kept only the item's
    own name ("Armageddon Glimmer"); their product id still names the product."""
    return sale.get('product_name') or names.get(sale.get('product_id')) or sale.get('name') or 'Item'


def sales_ledger(state):
    """Every recorded sale, compact: [unix time, product index, amount, currency].

    Rebuilt only when a sale is added or a product is renamed, not on every
    journal save. Prices and times are exactly as recorded."""
    flow = state.get('workflow') or {}
    sales = flow.get('sales', [])
    names = {p.get('id'): p.get('name') for p in (state.get('catalog') or {}).get('products', [])}
    key = (len(sales), sales[-1].get('id') if sales else None, sales[-1].get('time') if sales else None,
           tuple(sorted((str(k), str(v)) for k, v in names.items())))
    if _LEDGER.get('key') == key:
        return _LEDGER['value']
    from datetime import datetime
    products, index, rows = [], {}, []
    for sale in sales:
        price = sale.get('price') or {}
        try:
            when = datetime.fromisoformat(str(sale.get('time', '')).replace('Z', '+00:00')).timestamp()
            amount = Decimal(str(price.get('amount', '')))
            if not amount.is_finite() or amount < 0: continue
        except (ValueError, InvalidOperation):
            continue
        name = sale_product(sale, names)
        if name not in index:
            index[name] = len(products); products.append(name)
        rows.append([int(when), index[name], format(amount, 'f'), str(price.get('currency', 'unknown'))])
    value = dict(products=products, rows=rows)
    _LEDGER.update(key=key, value=value)
    return value


def recipe_stats_view(state):
    """Per-recipe completed craft counts, crafting seconds, and currency totals."""
    flow = state.get('workflow') or {}
    raw_stats = flow.get('recipe_stats') or {}
    recipe_names = {r.get('id'): r.get('name') for r in (state.get('catalog') or {}).get('recipes', [])}
    rows = []
    for key, entry in raw_stats.items():
        if not isinstance(entry, dict):
            continue
        crafts = int(entry.get('crafts') or 0)
        if crafts <= 0:
            continue
        rid = str(entry.get('id') or key)
        rows.append(dict(
            id=rid,
            name=str(recipe_names.get(rid) or entry.get('name') or rid),
            crafts=crafts,
            seconds=round(max(0.0, float(entry.get('seconds') or 0.0)), 1),
            counts={str(k): int(v) for k, v in (entry.get('counts') or {}).items() if int(v or 0) > 0},
            attempts={str(k): int(v) for k, v in (entry.get('attempts') or {}).items() if int(v or 0) > 0},
            products={str(k): int(v) for k, v in (entry.get('products') or {}).items() if int(v or 0) > 0},
        ))
    rows.sort(key=lambda r: (-r['crafts'], r['name'].lower()))
    return rows


def project(state):
    """Explicit display fields only; exclude raw items, images, accounts and config."""
    flow = state['workflow']
    listings = listing_view(state)
    names = {p.get('id'): p.get('name') for p in (state.get('catalog') or {}).get('products', [])}
    sales = []
    totals = {}
    for sale in flow.get('sales', []):
        price = sale.get('price', {})
        currency = str(price.get('currency', 'unknown'))
        amount = str(price.get('amount', '0'))
        try:
            value = Decimal(amount)
            if value.is_finite() and value >= 0:
                totals[currency] = totals.get(currency, Decimal(0)) + value
        except InvalidOperation:
            pass
        sales.append(dict(product=sale_product(sale, names),
                          time=sale.get('time', ''), price=amount+' '+currency,
                          evidence=sale.get('evidence', 'Recorded by workflow')))
    job = flow.get('job') or flow.get('suspended_craft') or {}
    return dict(status=flow.get('status', 'unknown'), reason=flow.get('reason', ''),
                step=job.get('kind', flow.get('phase', 'idle')),
                recipe=state.get('transfer_session', {}).get('recipe', ''),
                crafts=flow.get('crafts', 0), counts=dict(flow.get('counts', {})),
                attempts=dict(flow.get('attempts', {})), stock_notice=flow.get('stock_notice', ''),
                recipe_stats=recipe_stats_view(state),
                listings=listings, storage=storage_view(state), sales=sales[-200:], sold_count=len(sales),
                sales_ledger=sales_ledger(state),
                recorded_sales={k:format(v, 'f') for k,v in totals.items()},
                events=[dict(time=e.get('time', ''), message=e.get('message', ''))
                        for e in merged_activity(flow, 200)])


class Publisher:
    """Publishes an already-projected in-memory snapshot; never opens the journal."""
    def __init__(self, output=None):
        self.output=Path(output) if output else default_feed()

    def publish(self, payload):
        self.output.parent.mkdir(parents=True,exist_ok=True)
        temporary=self.output.with_name(self.output.name+'.'+str(os.getpid())+'.tmp')
        try:
            temporary.write_text(json.dumps(payload,ensure_ascii=False,allow_nan=False),encoding='utf-8')
            if os.name=='nt' and self.output.exists():
                from ctypes import wintypes as w
                k=ctypes.WinDLL('kernel32',use_last_error=True)
                k.ReplaceFileW.argtypes=[w.LPCWSTR,w.LPCWSTR,w.LPCWSTR,w.DWORD,w.LPVOID,w.LPVOID]
                if not k.ReplaceFileW(str(self.output),str(temporary),None,0,None,None):
                    raise ctypes.WinError(ctypes.get_last_error())
            else:
                os.replace(temporary,self.output)
        finally:
            temporary.unlink(missing_ok=True)


def connection(payload, now=None):
    if not payload: return 'Waiting for Duo', False
    stamp=payload.get('published_at',0)
    now=time.time() if now is None else now
    if not isinstance(stamp,(int,float)) or not math.isfinite(stamp) or now-stamp>8 or stamp-now>5:
        return 'Duo feed offline · showing last snapshot', False
    if payload.get('error'): return 'Saved workflow unavailable · retrying', False
    if payload.get('workflow_running') is False: return 'Workflow app closed · showing last snapshot', False
    if payload.get('workflow_running') is not True: return 'Workflow process not verified', False
    return 'Connected to Duo', True


def publish_status(publisher, snapshot, saved_at, build, running=True, profile=''):
    """Feed failure must never interrupt crafting or journal persistence."""
    try:
        payload = dict(schema=1, published_at=time.time(), source_saved_at=saved_at,
                       source_build=build, workflow_running=running, error='', workflow=snapshot)
        if profile:
            payload['profile'] = str(profile)
        publisher.publish(payload)
        return True
    except (OSError, ValueError, TypeError):
        return False
