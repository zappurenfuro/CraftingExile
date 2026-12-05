"""Verified desktop operations for the storage and merchant workflow."""
import copy
import ctypes
import time
from contextlib import contextmanager
from ctypes import wintypes as W

from .inventory import now, identify, tab_role
from .inventory_refill import LiveRefill
from .inventory_reader import ReadOnlyReader
from .inventory_transfer import TransferBackend, LiveChecks, fingerprint
from .inventory_capture import capture_rect, game_rect
from .inventory_vision import grid_rect, compare_grid, encode_image
from .inventory_setup import WindowFocus, focus_preserving_geometry
from .inventory_catalog import match_item
from .merchant import merchant_grid, verify_identity, pair, new_snapshot, classify
from .merchant_listing import (ListingChecks, transfer_one, record_event, verify_price,
                               item_fingerprint, merchant_price_spec)
from .workflow_vision import read_image, scaled_words, text_point, text_box, normalized, empty_interior, label_matches, ObservationError, ListingGone, ListingLocked
from .windows import WindowsBackend, BackendError, ClipboardReadTimeout, key_pressed, _api
from .workflow_actions import input_settings,click_point,wait_action,craft_timing_override
from .workflow_price_input import price_field_text
from .workflow_perf import perf_of


def recovered_item(session, raw):
    """Check an explicitly requested fresh observation against the pinned base."""
    original,current=identify(session['raw'],'3'),identify(raw,'3')
    keys=('base','family','item_level','passives')
    if any(original[k]!=current[k] for k in keys) or current['rarity'] not in ('Normal','Magic','Rare'):
        raise BackendError('The staged item does not match the pinned base type, enchantment, level, and passive count')
    match=match_item(raw,session['catalog'])
    if match['excluded'] or match['ambiguous']:
        raise BackendError('The recovered item is excluded or matches multiple products')
    product=None
    if match.get('product_id'):
        if match['product_id'] not in session['assignment']['products']:
            raise BackendError('A different product is in the staging cell. Keep it for manual review')
        product=next(p for p in match['products'] if p['id']==match['product_id'])
    return product


def focus_game(bounds):
    api = WindowFocus()
    try:
        return focus_preserving_geometry(bounds, api)
    except BackendError as exc:
        if "did not allow game focus" not in str(exc): raise
    # Foreground activation across input queues can finish asynchronously.
    # Never attach to the game's input queue to force focus: that can hang both apps.
    candidates=api.candidates()
    if len(candidates)!=1: raise BackendError('Exactly one visible PoE window is required')
    hwnd=candidates[0]
    for _ in range(10):
        time.sleep(.025)
        geometry=api.geometry(hwnd)
        if geometry[0]!=bounds or geometry[2]: raise BackendError('PoE geometry changed while focusing')
        if api.foreground()==hwnd: return hwnd
    raise BackendError('Windows could not switch to PoE automatically. Close any open game menu or dialog, then resume')


class PriceInput(ReadOnlyReader):
    def __init__(self, stop):
        super().__init__(stop)
        self.allowed_keys, self.allowed_mouse = set(), None

    def _send(self, entry):
        if entry.type == 0 and self.allowed_mouse:
            if entry.mi.dwFlags in {"left":(2,4), "right":(8,16)}[self.allowed_mouse]:
                return WindowsBackend._send(self, entry)
        if entry.type == 1 and entry.ki.wVk in self.allowed_keys:
            return WindowsBackend._send(self, entry)
        return super()._send(entry)

    def _key(self, code, down):
        if code in self.allowed_keys: return WindowsBackend._key(self, code, down)
        return super()._key(code, down)

    def _mouse(self, button, down):
        if button != self.allowed_mouse: raise BackendError("Unexpected workflow mouse input")
        return WindowsBackend._mouse(self, button, down)

    def click_once(self, point, button="left"):
        actual=click_point(self,point,max_radius=3)
        self._move(actual); self._check(actual); self._check_cursor(actual); self._check_modifiers()
        if key_pressed(1) or key_pressed(2): raise BackendError("Release the mouse buttons")
        self.allowed_mouse = button
        try:
            self._mouse(button, True)
            try: wait_action(self,.025)
            finally: self._mouse(button, False)
        finally: self.allowed_mouse = None
        wait_action(self,.4)

    def select_all(self):
        self.allowed_keys = {0x11, ord('A')}
        try:
            for code in (0x11, ord('A')): self._key(code, True)
            wait_action(self,.025)
            for code in (ord('A'), 0x11): self._key(code, False)
        finally:
            self._release_keys(tuple(self._held_keys)); self.allowed_keys.clear()

    def amount(self, text):
        text = price_field_text(text)
        self._check(); self._check_modifiers(); self.select_all()
        self.allowed_keys = {ord(c) for c in '0123456789'}
        try:
            for char in text:
                self._check()
                code = ord(char)
                self._key(code, True); self._key(code, False); wait_action(self,.04)
        finally:
            self._release_keys(tuple(self._held_keys)); self.allowed_keys.clear()
        return text


class LiveWorkflow(LiveRefill):
    def __init__(self, state, stop):
        super().__init__(state, stop)
        self.input_settings=input_settings(state.get('workflow_config',{}).get('input_settings',{}))
        # None keeps CraftBackend's fixed delays; otherwise the main Settings copy taken at Resume.
        self.craft_timings=craft_timing_override(state.get('workflow_config',{}))
        self.bounds = state['empty_reference']['window_rect']
        self.viewport = state['workflow_config']['viewport']
        self.last_capture=0
        self._merchant_expected=False
        from .workflow_perf import Perf
        self.perf=Perf()  # One recorder per Resume; read only by the worker.
        from .workflow_stock_cache import StockReadCache
        self.scan_cache=StockReadCache()
        from .workflow_capture import DesktopCapture
        self.desktop=DesktopCapture(self.viewport,stop)
        if self.viewport['bounds'] != self.bounds:
            raise BackendError("Workflow screen reference changed. No input sent")

    def adopt(self, reader):
        from .inventory_craft import CraftBackend
        reader.settings.update(self.input_settings)
        timings=getattr(self,'craft_timings',None)  # Absent means stable.
        if timings and isinstance(reader,CraftBackend):
            reader.settings.update(timings)  # Craft input only; stash and listing input keep their delays.
        reader.perf=perf_of(self)
        reader.perf_scope='craft' if isinstance(reader,CraftBackend) else 'stash'
        reader = super().adopt(reader)
        original = reader._check
        def check(point=None):
            original(point)
            if game_rect() != self.bounds: raise BackendError("PoE moved or changed size. Workflow paused")
        reader._check = check
        def throttle():
            delay=max(0,.20-(time.monotonic()-self.last_capture))
            if delay: perf_of(self).add('capture.throttle_wait',delay)
            reader._wait(delay)
        reader.before_capture=throttle
        reader.after_capture=self.capture_finished
        reader.capture_provider=self.desktop
        reader.merchant_wait_seconds=10
        reader.panel_notice=self.note
        reader._check()
        return reader

    def close(self):
        self.desktop.close()

    def guard(self):
        with self.reader() as reader: reader._check()

    def require_occupied(self,reader,location):
        """A copied held item must not be mistaken for an item in an empty cell."""
        from .inventory_transfer import same_image,pixels
        from .inventory_vision import difference
        if location['tab']=='inventory':
            checks=LiveChecks(self.state,reader)
            a,b,_=checks.images(checks.rect)
            import base64
            from PySide6.QtGui import QImage
            reference=QImage.fromData(base64.b64decode(self.state['transfer_setup']['reference']['image'],validate=True),'PNG')
            if reference.isNull() or reference.size()!=a.size(): raise BackendError('Inventory cell reference is invalid')
            if not same_image(a,b): raise ObservationError('Inventory cell changed during inspection')
            changes=[difference(pixels(reference),pixels(im)) for im in (a,b)]
            occupied=all(mean>3 and fraction>.01 for mean,fraction in changes)
        else:
            config=self.state['merchant']; grid=merchant_grid(config)
            a,b=pair(reader,config,grid_rect(grid))
            cell=compare_grid(config['empty_reference'],a,b,grid,config['window_rect'])[(location['row'],location['column'])]
            occupied=cell['stable'] and not cell['empty_candidate'] and cell['difference']>3
        if not occupied: raise ObservationError('Copied item is not visibly in its recorded cell; it may still be held')

    def diagnostic(self,reason):
        """Keep the actual failed screen without moving or clicking anything."""
        from pathlib import Path
        from .storage import atomic_json
        directory=getattr(self,'diagnostic_path',None)
        if not directory or self.stop.is_set(): return
        with self.reader() as reader:
            reader._check()
            stem=Path(directory)/('failure-'+str(time.time_ns()))
            stem.parent.mkdir(parents=True,exist_ok=True)
            ox,oy=self.viewport['origin']; w,h=self.viewport['size']
            self.desktop((ox,oy,w,h)).save(str(stem.with_suffix('.png')))
            atomic_json(stem.with_suffix('.json'),dict(time=now(),reason=reason,
                job=self.state['workflow'].get('job'),listing_phase=self.state.get('merchant_listing',{}).get('phase'),
                craft_phase=self.state.get('transfer_session',{}).get('phase')))
            self.note('Saved the failed screen for inspection',screenshot=str(stem.with_suffix('.png')))

    def capture_finished(self,elapsed,rectangle):
        self.last_capture=time.monotonic()
        stats=self.state.setdefault('workflow',{}).setdefault('performance',{}).setdefault('capture',dict(count=0,total_ms=0,max_ms=0))
        ms=round(elapsed*1000,2)
        perf_of(self).add('capture.grab',elapsed)
        stats.update(count=stats['count']+1,total_ms=round(stats['total_ms']+ms,2),max_ms=max(stats['max_ms'],ms),last_ms=ms)
        if elapsed>.5:
            from .workflow import log
            log(self.state,f'Screen capture took {ms:.0f} ms',region=list(rectangle))

    @contextmanager
    def reader(self, factory=ReadOnlyReader):
        reader = self.adopt(factory(self.stop))
        try: yield reader
        finally:
            self.remember(reader); reader.close()

    def point(self, x, y):
        origin = self.viewport['origin']
        return origin[0]+x, origin[1]+y

    def words(self, reader, region):
        x,y,w,h = region
        reader._move(self.point(1250,870)); wait_action(reader,.25)
        rect = (*self.point(x,y), w,h)
        image, _ = capture_rect(reader, rect)
        self.last_ocr_image=image
        with perf_of(self).time('ocr.recognize'):
            lines = read_image(image)
        reader._check()
        return lines, rect[:2]

    def target(self, reader, label, region, exact=True):
        anchored=label in ('Faustus','Stash','Manage Shop','Shop')
        anchors=self.state['workflow_config'].setdefault('navigation_anchors',{})
        anchor=anchors.get(label) if anchored else None
        if anchor and anchor.get('bounds')==self.bounds:
            reader._move(self.point(1250,870)); wait_action(reader,.25)
            a,_=capture_rect(reader,anchor['rect']); b,_=capture_rect(reader,anchor['rect'])
            if label_matches(anchor['image'],a) and label_matches(anchor['image'],b):
                return tuple(anchor['point'])
        last_error=None
        for attempt in range(3):
            try:
                first,origin=self.words(reader,region)
                try: a=text_point(first,label,origin,exact)
                except RuntimeError:
                    first=self.alternate_words(reader,label,exact)
                    a=text_point(first,label,origin,exact)
                second,origin=self.words(reader,region)
                try: b=text_point(second,label,origin,exact)
                except RuntimeError:
                    second=self.alternate_words(reader,label,exact)
                    b=text_point(second,label,origin,exact)
                if abs(a[0]-b[0])+abs(a[1]-b[1])>6: raise RuntimeError(label+' moved')
                if anchored:
                    x,y,w,h=text_box(second,label,exact)
                    x0,y0=max(0,int(x)-3),max(0,int(y)-3)
                    patch=self.last_ocr_image.copy(x0,y0,round(w)+6,round(h)+6)
                    anchors[label]=dict(rect=[origin[0]+x0,origin[1]+y0,patch.width(),patch.height()],
                        image=encode_image(patch),point=list(b),bounds=self.bounds)
                return b
            except RuntimeError as exc:
                # Cancellation and focus errors must never be retried as OCR failures.
                if isinstance(exc,BackendError): raise
                last_error=exc; wait_action(reader,.3)
        raise ObservationError(f'Could not verify {label} using normal and enlarged text in three observations') from last_error

    def alternate_words(self,reader,label,exact=True):
        for scale in (2,3):
            reader._check()
            lines=scaled_words(self.last_ocr_image,scale)
            try: text_point(lines,label,exact=exact)
            except RuntimeError: continue
            return lines
        raise ObservationError('Text not found: '+label)

    def visible_target(self,reader,label,region,exact=True):
        """No clicks. Normal and enlarged recognition of one fresh observation."""
        lines,origin=self.words(reader,region)
        try: return text_point(lines,label,origin,exact)
        except RuntimeError:
            try: return text_point(self.alternate_words(reader,label,exact),label,origin,exact)
            except ObservationError: return None

    def note(self,message,**details):
        from .workflow import log
        log(self.state,message,**details)

    def modal_layout(self,reader,session):
        # The broad fallback finds the actual modal, not just its old location.
        region=(600,290,670,430)
        heading=self.visible_target(reader,'Set Item Price',region)
        if heading is None: return None
        verified=self.target(reader,'Set Item Price',region)
        dx,dy=verified[0]-self.point(959,422)[0],verified[1]-self.point(959,422)[1]
        shift=lambda rect:(rect[0]+dx,rect[1]+dy,rect[2],rect[3])
        self.target(reader,session['name'],shift((710,480,500,140)),exact=False)
        return dict(dx=dx,dy=dy,footer=shift((730,635,465,50)),
                    amount=self.point(760+dx,655+dy),outside=self.point(1220+dx,700+dy))

    def select(self,key):
        from .inventory_refill import selected_tab
        ref=self.state['refill_tabs'][key]
        with self.reader() as reader:
            a,b,_=LiveChecks(self.state,reader).images(ref['rect'])
            try: current=selected_tab((a,b),self.state['refill_tabs'])
            except BackendError: current=None
            if current==key:
                self.note('Already on '+tab_role(key)); return
        super().select(key)

    def navigate(self, label, region):
        with self.reader(PriceInput) as reader:
            reader.click_once(self.target(reader,label,region))

    def verify_merchant(self,reader,wait=True):
        verify_identity(reader,self.state['merchant'],wait_seconds=10 if wait else 0)
        self._merchant_expected=True

    def stash(self):
        from .inventory_refill import selected_tab
        self._merchant_expected=False
        with self.reader() as reader:
            try:
                ref=self.state['refill_tabs']['4']
                a,b,_=LiveChecks(self.state,reader).images(ref['rect'])
                selected_tab((a,b),self.state['refill_tabs']); return
            except BackendError: reader._check()
        self.navigate('Stash',(650,280,620,170))

    def shop(self):
        # If already in the correct Shop, avoid toggling it through the NPC.
        with self.reader() as reader:
            try:
                self.verify_merchant(reader,wait=getattr(self,'_merchant_expected',False)); return
            except BackendError:
                reader._check()
                if getattr(self,'_merchant_expected',False): raise
        with self.reader() as reader:
            manage=self.visible_target(reader,'Manage Shop',(650,160,620,500))
        if manage is None: self.navigate('Faustus',(650,280,620,170))
        else: self.note('Faustus menu already open')
        self.navigate('Manage Shop',(650,160,620,500))
        with self.reader() as reader:
            try:
                self.verify_merchant(reader); return
            except BackendError: reader._check()
        self.navigate('Shop',(10,110,620,45))
        # The game remembers tab 5. If it changed, require the saved identity
        # rather than guessing at a tiny tab-number glyph or clicking tab 6.
        with self.reader() as reader: self.verify_merchant(reader)

    def scan_merchant(self):
        self.shop()
        config = self.state['merchant']
        profile = config['empty_reference']
        if not profile.get('accepted') or profile.get('scope') != 'merchant:5':
            raise BackendError("Merchant empty reference is not accepted")
        snapshot = new_snapshot(config)
        with self.reader() as reader:
            self.verify_merchant(reader)
            grid = merchant_grid(config)
            a,b = pair(reader,config,grid_rect(grid))
            visual = compare_grid(profile,a,b,grid,config['window_rect'])
            for row in range(1,13):
                # Scanning is read-only. Verify the panel at both ends, while
                # focus, physical input, and bounds remain checked at every cell.
                reader._check()
                for col in range(1,13):
                    reader._check()
                    point = grid.point(row,col)
                    record = dict(row=row,column=col,x=point[0],y=point[1],checked=now(),raw='',item=None)
                    if visual[(row,col)]['empty_candidate']:
                        record.update(status='Empty',reason='Two images match the audited empty cell')
                    else:
                        try: raw = reader.read(point)
                        except ClipboardReadTimeout:
                            try: raw = reader.read(point)
                            except ClipboardReadTimeout:
                                a,b=pair(reader,config,grid_rect(grid))
                                if not empty_interior(profile,a,b,grid,config['window_rect'],row,col):
                                    raise BackendError(f'Merchant row {row}, column {col} could not be read or verified empty')
                                raw=None
                        if raw is None:
                            record.update(status='Empty',reason='Two failed copies; stable empty interior; only a small border difference')
                        else: record.update(raw=raw,item=classify(raw,self.state['catalog']),status='Read')
                    snapshot['records'].append(record)
            self.verify_merchant(reader)
        snapshot.update(state='Scan finished',finished=now(),scan_mode='audited images and clipboard')
        return snapshot

    def scan(self,tab):
        snapshot=super().scan(tab)
        # The grid PNG is only for the inventory tool's preview; the workflow
        # never reads it, and it would be rewritten on every journal save.
        snapshot.pop('visual_image',None)
        with self.reader() as reader:
            if not self.tab_still_selected(reader,tab):
                self.scan_cache.tabs.pop(tab,None)
                raise BackendError('The stash tab changed during the stock scan')
        reused=sum(bool(r.get('copy_reused')) for r in snapshot['records'])
        if reused: self.note(tab_role(tab)+': reused '+str(reused)+' unchanged item reads')
        unread=[r for r in snapshot['records'] if r['status']=='Unread' and not r.get('raw')]
        if not unread: return snapshot
        from .inventory import Grid
        from .inventory_refill import selected_tab
        grid=Grid(tuple(self.state['grid']['first']),tuple(self.state['grid']['last']))
        with self.reader() as reader:
            checks=LiveChecks(self.state,reader)
            if not self.tab_still_selected(reader,tab):
                raise BackendError('The stash tab changed before the copy retry')
            for record in unread:
                point=grid.point(record['row'],record['column'])
                try:
                    raw=reader.read(point)
                except ClipboardReadTimeout:
                    a,b,bounds=checks.images(grid_rect(grid))
                    if empty_interior(self.state['empty_reference'],a,b,grid,bounds,record['row'],record['column']):
                        record.update(status='Empty',reason='Two failed copies; stable empty interior; only a small border difference')
                else:
                    record['raw']=raw
                    try: record.update(item=identify(raw,tab),status='Read',reason='Copied on the second attempt')
                    except ValueError as exc: record['reason']=str(exc)
            if not self.tab_still_selected(reader,tab):
                raise BackendError('The stash tab changed during the copy retry')
        # Every cell is now resolved: cache this tab too. Before 1.0.29 a tab
        # with any retried cell (tab 4, below its items) was never cached, so
        # each scan re-read it and re-proved the same empty cells.
        capture=getattr(self,'_scan_capture',None)
        if capture and capture[0]==tab and not any(r['status']=='Unread' for r in snapshot['records']):
            self.scan_cache.remember(tab,snapshot,capture[1],capture[2])
        return snapshot

    TAB_RECHECK_SECONDS=3

    def tab_still_selected(self,reader,tab):
        """Observe the tab header until it is readable. Read-only, no clicks.

        A notification or animation can briefly cover the header, which made
        the whole scan fail ("Could not identify one selected tab"). Unclear
        observations are repeated for a few seconds; a clearly different tab
        fails at once, exactly as before.
        """
        from .inventory_refill import selected_tab
        deadline=time.monotonic()+self.TAB_RECHECK_SECONDS
        while True:
            a,b,_=LiveChecks(self.state,reader).images(self.state['refill_tabs'][tab]['rect'])
            try: current=selected_tab((a,b),self.state['refill_tabs'])
            except BackendError: current=None
            if current is not None: return current==tab
            if time.monotonic()>=deadline: return False
            perf_of(self).count('stash.tab_rechecks')
            wait_action(reader,.3)

    def listing_transfer(self, leg, persist):
        session = self.state['merchant_listing']
        if leg in ('stage','return'):
            cell=session['source']
            self.scan_cache.invalidate('4',cell['row'],cell['column'])
        source,dest = ((session['source'],session['staging']) if leg=='stage'
                       else (session['staging'],session['source']) if leg=='return'
                       else (session['staging'],session['destination']))
        with self.reader(lambda stop: TransferBackend(stop,[source['point'],dest['point']])) as reader:
            transfer_one(self.state,leg,reader,ListingChecks(self.state,reader),persist)

    def price_point(self,raw,persist):
        """Find a fresh matching item before invoking a price-check shortcut."""
        wanted=item_fingerprint(raw)
        session=self.state.get('merchant_listing',{})
        if session.get('fingerprint')==wanted:
            with self.reader() as reader:
                layout=self.modal_layout(reader,session)
            if layout is not None:
                return self.close_price_for_lookup(session,layout,persist)
        with self.reader() as reader:
            staging=self.state['transfer_setup']['point']
            try: staged=reader.read(staging)
            except ClipboardReadTimeout: staged=''
            if staged:
                if item_fingerprint(staged)!=wanted: raise BackendError('Another item occupies inventory staging during the price check')
                if item_fingerprint(reader.read(staging))!=wanted: raise BackendError('Price-check item changed')
                self.require_occupied(reader,dict(tab='inventory'))
                self.note('Price-check item found in inventory')
                return staging
            LiveChecks(self.state,reader).empty(dict(tab='inventory'))
            try: self.verify_merchant(reader,wait=getattr(self,'_merchant_expected',False))
            except BackendError: reader._check()
            else:
                points=[]
                if session.get('fingerprint')==wanted: points.append(session['destination']['point'])
                grid=merchant_grid(self.state['merchant'])
                for record in self.state['merchant'].get('snapshot',{}).get('records',[]):
                    if record.get('raw') and item_fingerprint(record['raw'])==wanted:
                        point=list(grid.point(record['row'],record['column']))
                        if point not in points: points.append(point)
                for point in points:
                    try: listed=reader.read(point)
                    except ClipboardReadTimeout: listed=''
                    if listed and item_fingerprint(listed)==wanted:
                        if item_fingerprint(reader.read(point))!=wanted: raise BackendError('Merchant item changed')
                        row,col=next((r,c) for r in range(1,13) for c in range(1,13) if list(grid.point(r,c))==list(point))
                        self.require_occupied(reader,dict(tab='5',row=row,column=col))
                        self.note('Price-check item found in Merchant')
                        return point
            if session.get('phase') in ('pickup_pending','placement_pending','dialog_pending','dialog_close_pending','attention'):
                raise BackendError('Price-check item may be held; no navigation or shortcut sent')
        candidates=[r for r in self.state.get('snapshots',{}).get('4',{}).get('records',[])
                    if r.get('raw') and item_fingerprint(r['raw'])==wanted]
        if not candidates: raise ObservationError('No recorded storage cell matches the price-check item')
        self.stash(); self.select('4')
        from .inventory import Grid
        cell=candidates[0]; grid=Grid(tuple(self.state['grid']['first']),tuple(self.state['grid']['last']))
        point=grid.point(cell['row'],cell['column'])
        with self.reader() as reader:
            ListingChecks(self.state,reader).panel('stage')
            for _ in range(2):
                if item_fingerprint(reader.read(point))!=wanted: raise BackendError('Storage item changed before the price check')
        self.note('Price-check item found in Results')
        return point

    def close_price_for_lookup(self,session,layout,persist):
        """Close only this item's verified modal and observe where it went."""
        with self.reader(PriceInput) as reader:
            layout=self.modal_layout(reader,session)
            if layout is None: raise ObservationError('The price dialog changed before closing it')
            record_event(self.state,persist,'dialog_close_pending','Closing the verified price dialog so the same item can be price checked')
            reader.click_once(self.point(1188+layout['dx'],425+layout['dy']))
            self.verify_merchant(reader)
            checks=ListingChecks(self.state,reader)
            # Cancellation can return the item to inventory or leave it on the
            # cursor. Repricing cancellation leaves the existing listing in place.
            for location in (session['staging'],session['destination']):
                try: raw=reader.read(location['point'])
                except ClipboardReadTimeout: raw=''
                if not raw: continue
                if item_fingerprint(raw)!=session['fingerprint']:
                    raise BackendError('A different item appeared after closing the price dialog')
                if item_fingerprint(reader.read(location['point']))!=session['fingerprint']:
                    raise BackendError('Price-check item changed after closing the dialog')
                try: self.require_occupied(reader,location)
                except ObservationError:
                    # Some game states copy the held item. Accept no cell
                    # placement claim unless the cell image is occupied.
                    checks.empty(location)
                    continue
                if location['tab']=='5':
                    checks.empty(session['staging'])
                    from .merchant import copied_price
                    session['observed_price']=copied_price(raw)
                    if session['observed_price'].get('status')!='Copied price':
                        raise BackendError('Existing listing price is unreadable after closing the dialog')
                    self.state['workflow']['job']['kind']='reprice'
                    phase='ready'
                else:
                    checks.empty(session['destination']); phase='staged'
                record_event(self.state,persist,phase,'Located the same product after closing its price dialog')
                return location['point']
            # The verified modal held this product. Both recorded cells are
            # empty, so return it once to its empty inventory slot, never to
            # the merchant or the world. Any uncertainty after this click stops.
            checks.empty(session['staging']); checks.empty(session['destination'])
            record_event(self.state,persist,'placement_pending','Returning the dialog item to its verified empty inventory cell for price checking')
            reader.click_once(session['staging']['point'])
            for _ in range(2):
                if item_fingerprint(reader.read(session['staging']['point']))!=session['fingerprint']:
                    raise BackendError('Returned price-check item could not be verified')
            self.require_occupied(reader,session['staging'])
            record_event(self.state,persist,'staged','Same product verified in inventory after closing the price dialog')
            return session['staging']['point']

    def price_dialog(self, persist, editing=False):
        session = self.state['merchant_listing']
        whole = merchant_price_spec(session['price']['amount'], session['price']['currency'])
        if whole != session['price']:
            session['price'] = whole
            persist(self.state)
        with self.reader(PriceInput) as reader:
            # Refuse all price input until both the modal heading and pinned item name are visible.
            layout=self.modal_layout(reader,session)
            if layout is None: raise ObservationError('Price dialog is not visible; checking the item location is required')
            record_event(self.state,persist,'price_editing','Verified the price dialog and item name')
            currency = 'Chaos Orb' if session['price']['currency']=='chaos' else 'Divine Orb'
            footer = layout['footer']
            try: self.target(reader,currency,footer)
            except ObservationError:
                # The dropdown itself is located from the visible current currency.
                lines,origin = self.words(reader,footer)
                options = [line for line in lines if normalized(line['text']) in ('chaos orb','divine orb')]
                if len(options)!=1: raise BackendError('Price currency is unreadable. Choose it manually, then check recovery')
                reader.click_once(text_point(options,options[0]['text'],origin))
                reader.click_once(self.target(reader,currency,(730+layout['dx'],350+layout['dy'],465,490)))
                self.target(reader,currency,footer)
            # Field geometry is part of this saved, unchanged 1920 by 1080 viewport.
            reader.click_once(layout['amount']); entered = reader.amount(session['price']['amount']); reader.select_all()
            copied = reader.read(layout['outside']).strip()
            if copied != entered: raise BackendError('Price field did not copy the requested whole-number amount')
            self.target(reader,currency,footer)
            label = 'List Item'
            if editing:
                lines,_ = self.words(reader,footer)
                labels = [name for name in ('Set Price','Update Price','List Item')
                          if any(normalized(line['text'])==normalized(name) for line in lines)]
                if len(labels)!=1: raise BackendError('Could not identify one price confirmation button')
                label=labels[0]
            target = self.target(reader,label,footer)
            record_event(self.state,persist,'price_submit_pending','Amount and currency verified; submitting once')
            reader.click_once(target)
            self.verify_merchant(reader)
            raw = reader.read(session['destination']['point'])
            verify_price(self.state,raw,persist)
            ListingChecks(self.state,reader).empty(session['staging'])

    def reprice(self, session, persist):
        self.shop()
        with self.reader(PriceInput) as reader:
            self.verify_merchant(reader)
            try: raw = reader.read(session['destination']['point'])
            except ClipboardReadTimeout:
                # No text: confirm the cell is visibly empty before concluding
                # the listing left (normally it sold). Nothing was clicked.
                ListingChecks(self.state,reader).empty(session['destination'])
                raise ListingGone('The listing is no longer in Merchant row '+str(session['destination']['row'])+
                                  ', column '+str(session['destination']['column']))
            if item_fingerprint(raw)!=session['fingerprint']: raise BackendError('Listing changed before repricing')
            record_event(self.state,persist,'dialog_pending','Opening the verified listing price')
            reader.click_once(session['destination']['point'],'right')
            if self.modal_layout(reader,session) is None:
                self.locked_listing_check(reader,session,persist)
        self.price_dialog(persist,editing=True)

    LOCK_SETTLE=.6

    def locked_listing_check(self,reader,session,persist):
        """The right-click opened no price dialog. PoE ignores it while a
        listing is locked (for example offered in an active trade). Raise
        ListingLocked only after proving the same item is still in its merchant
        cell and no dialog opened late. Return to let price_dialog observe the
        dialog (or report it missing) as before when that cannot be proven."""
        wait_action(reader,self.LOCK_SETTLE)
        if self.modal_layout(reader,session) is not None: return
        for _ in range(2):
            try: raw=reader.read(session['destination']['point'])
            except ClipboardReadTimeout: return
            if item_fingerprint(raw)!=session['fingerprint']: return
        try: self.require_occupied(reader,session['destination'])
        except (BackendError,ObservationError): return
        if self.modal_layout(reader,session) is not None: return
        record_event(self.state,persist,'ready','Price dialog did not open; the listing is still in its Merchant cell (locked, for example in a trade). Nothing was moved')
        raise ListingLocked('The price dialog for '+session['product_name']+' did not open; it is locked in Merchant row '
                            +str(session['destination']['row'])+', column '+str(session['destination']['column'])
                            +' (for example in an active trade)')

    def inspect_listing(self,persist,allow_dialog=False):
        """Reconcile recorded cells with fresh clipboard and panel evidence."""
        session=self.state['merchant_listing']
        with self.reader() as reader:
            if allow_dialog and self.modal_layout(reader,session) is not None:
                record_event(self.state,persist,'dialog_pending','Observed the price dialog for the current product')
                return 'Current product is in the price dialog'
            # Observe inventory first: navigation is permitted only after two
            # matching copies prove that the item is parked, not held.
            try: staged=reader.read(session['staging']['point'])
            except ClipboardReadTimeout: staged=''
            if staged and item_fingerprint(staged)!=session['fingerprint']:
                raise BackendError('A different item occupies the staging cell')
            if staged and item_fingerprint(reader.read(session['staging']['point']))!=session['fingerprint']:
                raise BackendError('Staged item changed during observation')
            if staged: self.require_occupied(reader,session['staging'])
            try:
                self.verify_merchant(reader,wait=(getattr(self,'_merchant_expected',False)
                    or (self.state['workflow'].get('job') or {}).get('kind')=='reprice'
                    or session['phase'] in ('price_submit_pending','price_editing','price_unverified')))
                shop=True
            except BackendError:
                reader._check(); shop=False
            if not shop and not staged:
                if (self.state['workflow'].get('job') or {}).get('kind')=='reprice':
                    raise ObservationError('Merchant is still covered or changed after waiting; the price edit is saved for Resume')
                # The item can also be back in its original product stash cell.
                checks=ListingChecks(self.state,reader); checks.panel('stage')
                checks.empty(session['staging'])
                for _ in range(2):
                    if item_fingerprint(reader.read(session['source']['point']))!=session['fingerprint']:
                        raise BackendError('Current product is not in its recorded source cell')
                record_event(self.state,persist,'ready','Observed the product back in Results')
                return 'Product is back in storage'
        if not shop:
            if not allow_dialog:
                record_event(self.state,persist,'staged','Product verified in inventory; merchant destination will be checked on Resume')
                return 'Product verified in inventory'
            self.note('Product verified in inventory; opening Merchant')
            self.shop()
        with self.reader() as reader:
            self.verify_merchant(reader)
            checks=ListingChecks(self.state,reader)
            try: raw=reader.read(session['destination']['point'])
            except ClipboardReadTimeout: raw=''
            if raw:
                if item_fingerprint(raw)!=session['fingerprint']:
                    # A new listing's cell can be taken by another listing
                    # (for example from an older merchant scan). If the product
                    # is verified in inventory, nothing is in doubt: list it in
                    # another cell. Repricing an existing listing still stops.
                    if (self.state['workflow'].get('job') or {}).get('kind')!='list':
                        raise BackendError('Another item occupies the recorded merchant cell')
                    for _ in range(2):
                        if item_fingerprint(reader.read(session['staging']['point']))!=session['fingerprint']:
                            raise BackendError('Another item occupies the recorded merchant cell and the product is not verified in inventory')
                    self.require_occupied(reader,session['staging'])
                    record_event(self.state,persist,'staged','The recorded merchant cell holds another item; the product is in inventory and another cell will be used')
                    return 'Product verified in inventory; another merchant cell will be used'
                if item_fingerprint(reader.read(session['destination']['point']))!=session['fingerprint']:
                    raise BackendError('Merchant item changed during observation')
                self.require_occupied(reader,session['destination'])
                checks.empty(session['staging'])
                from .merchant import copied_price
                observed=copied_price(raw)
                if allow_dialog and observed.get('status')=='Copied price' and any(
                        observed.get(k)!=session['price'].get(k) for k in ('currency','numerator','denominator')):
                    session['observed_price']=observed
                    self.state['workflow']['job']['kind']='reprice'
                    record_event(self.state,persist,'ready','Product is already in Merchant; checking its price instead of moving it again')
                    return 'Existing listing found; price needs checking'
                session['phase']='price_unverified'
                verify_price(self.state,raw,persist)
                return 'Product already listed at the requested price'
            checks.empty(session['destination'])
            if (self.state['workflow'].get('job') or {}).get('kind')=='reprice':
                # A price update never moves its listing out of the shop unless
                # the dialog was closed onto the inventory. Check that slot.
                try: staged_raw=reader.read(session['staging']['point'])
                except ClipboardReadTimeout: staged_raw=''
                if not staged_raw:
                    checks.empty(session['staging'])
                    raise ListingGone('The listing to update is neither in Merchant nor in inventory')
            for _ in range(2):
                if item_fingerprint(reader.read(session['staging']['point']))!=session['fingerprint']:
                    raise BackendError('Current product could not be verified in inventory')
            self.require_occupied(reader,session['staging'])
            record_event(self.state,persist,'staged','Observed Merchant, empty destination, and the product in inventory')
            return 'Product verified in inventory; ready to list'

    def recover(self, persist, allow_dialog=False):
        """Observe only. Never click an uncertain item, submit a dialog, or apply currency."""
        job = self.state['workflow'].get('job') or {}
        if not job and self.state['workflow'].get('suspended_craft'):
            return 'Craft is saved while price checks are pending. Resume finishes those checks before returning to the item'
        if job.get('kind') in ('list','reprice'):
            return self.inspect_listing(persist,allow_dialog)
        session = self.state.get('transfer_session',{})
        if job.get('kind')=='craft':
            # No NPC navigation here: even a world click can place a held item.
            with self.reader() as reader:
                try: raw = reader.read(self.state['transfer_setup']['point'])
                except ClipboardReadTimeout: raw = ''
                if not raw:
                    from .inventory_refill import selected_tab
                    checks=LiveChecks(self.state,reader)
                    checks.empty(dict(tab='inventory'))
                    ref=self.state['refill_tabs']['4']; a,b,bounds=checks.images(ref['rect'])
                    tab=selected_tab((a,b),self.state['refill_tabs'])
                    if tab not in ('3','4'):
                        raise BackendError('Open the stash tab containing the recovered item')
                    dest=session['destination'] if tab=='4' else session['source']
                    point=(dest['x'],dest['y'])
                    try: stored=reader.read(point)
                    except ClipboardReadTimeout as exc:
                        raise BackendError('The item could not be read in inventory or its recorded stash cell. '
                            'If it is on the cursor, place it in the source cell or inventory staging slot, then use Check recovery') from exc
                    if fingerprint(reader.read(point))!=fingerprint(stored): raise BackendError('Recovered item text changed')
                    product=recovered_item(session,stored)
                    if tab=='4':
                        if not product: raise BackendError('The storage destination does not contain an assigned finished product')
                        session.setdefault('craft',{}).update(product=product,final_raw=stored,pending=None)
                        session.update(phase='complete',raw=stored,fingerprint=fingerprint(stored))
                        persist(self.state); return 'Product verified in storage. Resume to continue'
                    if session.get('price_pause'):
                        session.update(phase='parked',raw=stored,fingerprint=fingerprint(stored))
                        persist(self.state); return 'Unfinished craft verified in its source cell'
                    session.update(phase='recovered',raw=stored,fingerprint=fingerprint(stored))
                    self.state['workflow']['job']=None; persist(self.state)
                    return 'Item verified back in its source cell. Previous craft ended'
                if fingerprint(reader.read(self.state['transfer_setup']['point']))!=fingerprint(raw):
                    raise BackendError('Staged item text changed during recovery')
                self.require_occupied(reader,dict(tab='inventory'))
                product=recovered_item(session,raw)
                if product:
                    session.setdefault('craft',{}).update(product=product,final_raw=raw)
                    session.update(phase='product_ready',raw=raw,fingerprint=fingerprint(raw))
                else: session.update(phase='price_pause' if session.get('price_pause') else 'staged',raw=raw,fingerprint=fingerprint(raw))
                session.setdefault('craft',{})['pending']=None
                persist(self.state)
                return 'Staged item verified. Resume when ready'
        return 'No unfinished item operation'
