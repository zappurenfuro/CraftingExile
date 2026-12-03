"""Bounded, visible Awakened PoE Trade fallback for a freshly verified item.

This module never moves an item or submits a merchant listing. The caller owns
the physical-input monitor and must permit ``live.overlay_hwnd`` in its focus
guard only while this operation is running. All screen captures use live.desktop.
"""
import json
import copy
import re
import time
from urllib.request import urlopen

from .inventory import identify
from .inventory_setup import WindowFocus
from .merchant_listing import item_fingerprint
from .windows import (WindowsBackend, BackendError, CraftCancelled, _api,
                      _process_name, cursor_position, window_under_point, key_pressed)
from .workflow_market import MarketUnavailable, HumanVerification, RateLimited, money, passive_price_range
from .workflow_vision import normalized, scaled_words, text_point, text_box
from .workflow_actions import input_settings,click_point,wait_action


def foreground_window():
    """Foreground handle, or 0 while Windows reports none (a focus handoff)."""
    return int(_api().user32.GetForegroundWindow() or 0)


def read_config(port):
    with urlopen(f'http://127.0.0.1:{port}/config',timeout=3) as response:
        return json.loads(json.load(response)['contents'])


def bind_blank_account(port,account,stop,emit=lambda message:None):
    """Fill only a blank local account field through Awakened's own event API."""
    from PySide6.QtCore import QEventLoop,QTimer,QUrl
    from PySide6.QtWebSockets import QWebSocket
    original=read_config(port)
    current=original.get('accountName','')
    if current:
        if current.casefold()!=account.casefold():
            raise MarketUnavailable('Awakened and workflow trade account names differ')
        return original
    if not account.strip(): raise MarketUnavailable('The workflow trade account is empty')
    updated=copy.deepcopy(original);updated['accountName']=account
    contents=json.dumps(updated,ensure_ascii=False,separators=(',',':'))
    loop=QEventLoop();socket=QWebSocket();timer=QTimer();timer.setInterval(50)
    outcome={};deadline=time.monotonic()+4
    def poll():
        if stop.is_set() or time.monotonic()>=deadline: loop.quit()
    def connected():
        try:
            if stop.is_set(): return loop.quit()
            if read_config(port)!=original:
                raise MarketUnavailable('Price checker settings changed before account binding; retry with settings closed')
            socket.sendTextMessage(json.dumps(dict(name='CLIENT->MAIN::save-config',
                payload=dict(contents=contents,isTemporary=False))))
        except Exception as exc:
            outcome['error']=exc;loop.quit()
    def received(text):
        try: event=json.loads(text)
        except ValueError: return
        if event.get('name')=='MAIN->CLIENT::config-changed' and event.get('payload',{}).get('contents')==contents:
            outcome['ack']=True;loop.quit()
    socket.connected.connect(connected);socket.textMessageReceived.connect(received)
    socket.errorOccurred.connect(lambda error:loop.quit());timer.timeout.connect(poll)
    try:
        timer.start();socket.open(QUrl(f'ws://127.0.0.1:{port}/events'));loop.exec()
    finally:
        timer.stop();socket.close();socket.abort()
    if stop.is_set(): raise CraftCancelled('Price checker setup stopped by user')
    if 'error' in outcome: raise outcome['error']
    if not outcome.get('ack'): raise MarketUnavailable('Price checker did not acknowledge its account setting')
    for attempt in range(10):
        observed=read_config(port)
        if observed==updated:
            emit('Set price checker account from saved workflow account for own-listing exclusion')
            return observed
        if observed!=original: raise MarketUnavailable('Price checker settings changed while binding the account')
        if stop.wait(.1): raise CraftCancelled('Price checker setup stopped by user')
    raise MarketUnavailable('Price checker account setting was not saved')


def validate_config(config, league):
    if config.get('leagueId') != league:
        raise MarketUnavailable('Awakened PoE Trade is checking a different league')
    if config.get('language','en') != 'en':
        raise MarketUnavailable('The visible price-check fallback currently reads English labels')
    widgets=[w for w in config.get('widgets',[]) if w.get('wmType')=='price-check']
    if len(widgets)!=1:
        raise MarketUnavailable('Could not identify one Awakened price-check widget')
    widget=widgets[0]
    if normalized(widget.get('hotkeyLocked','')) != 'ctrl alt d':
        raise MarketUnavailable('Set Awakened locked price-check shortcut to Ctrl + Alt + D')
    if widget.get('defaultCurrency') not in (None,'','chaos_divine') or widget.get('rememberCurrency',False):
        raise MarketUnavailable('For the visible fallback, use both Chaos and Divine in Awakened and turn off Remember currency')
    return widget


def checkbox_state(image, point):
    """Require the visible 12px checkbox border, then classify its interior."""
    x,y=map(round,point)
    if not (7<=x<image.width()-7 and 7<=y<image.height()-7):
        raise MarketUnavailable('Price filter checkbox is outside the observed panel')
    def light(dx,dy):
        r,g,b,_=image.pixelColor(x+dx,y+dy).getRgb()
        return min(r,g,b)>=120
    border=max(sum(light(i,dy) for i in range(-4,5)) for dy in (-6,-5))
    border+=max(sum(light(i,dy) for i in range(-4,5)) for dy in (5,6))
    if border<12: raise MarketUnavailable('Price filter checkbox border is unreadable')
    inside=sum(light(dx,dy) for dx in range(-3,4) for dy in range(-3,4))/49
    if inside>=.50: return True
    if inside<=.12: return False
    raise MarketUnavailable('Price filter checkbox state is ambiguous')


def notable_controls(lines, image, product):
    result=[]
    for name in product['notables']:
        wanted=normalized('1 Added Passive Skill is '+name)
        x,y,w,h=label_box(lines,image,wanted)
        point=(round(x-15),round(y+h/2))
        result.append((point,checkbox_state(image,point)))
    if len({point for point,checked in result})!=len(result):
        raise MarketUnavailable('Price filter positions overlap')
    return result


def label_box(lines,image,text):
    try: return text_box(lines,text)
    except RuntimeError:
        try: return text_box(scaled_words(image,1),text)
        except RuntimeError as exc: raise MarketUnavailable('Price checker cannot verify '+text) from exc


def verify_filters(lines,image,product,sample):
    """All four desired filters must be selected and no extra filter active."""
    controls=notable_controls(lines,image,product)
    for text in ('Adds '+str(sample['passives'])+' Passive Skills','Added Small Passive Skills grant'):
        x,y,w,h=label_box(lines,image,text)
        controls.append(((round(x-15),round(y+h/2)),checkbox_state(image,(round(x-15),round(y+h/2)))))
    if not all(checked for point,checked in controls):
        raise MarketUnavailable('The base and requested notable filters are not all selected')
    counts=re.findall(r'\b(\d+)\s+of\s+\d+\s+stats\b',normalized(' '.join(l['text'] for l in lines)))
    if counts!=[str(len(controls))]:
        raise MarketUnavailable('Price checker has additional or unreadable selected filters')


def verify_base(lines,image,product,policy,sample):
    label_box(lines,image,sample['base'])
    label_box(lines,image,'Adds '+str(sample['passives'])+' Passive Skills')
    text=normalized(' '.join(l['text'] for l in lines))
    if 'not corrupted' not in text:
        raise MarketUnavailable('Price checker corruption filter is not verified')
    level=re.search(r'item level (\d+) (\d+)',text)
    if not level or int(level[1])!=1 or int(level[2])<100:
        raise MarketUnavailable('Price checker item-level range differs from the product price policy')
    family=normalized(product['filters']['family'])
    prefix=normalized('Added Small Passive Skills grant')+' '
    rows=[l['text'] for l in lines if prefix in normalized(l['text'])]
    if len(rows)!=1: raise MarketUnavailable('Price checker base enchantment is unreadable')
    visible=normalized(rows[0]).split(prefix,1)[1]
    if len(visible)<15 or (not family.startswith(visible) if '...' in rows[0] else family!=visible):
        raise MarketUnavailable('Price checker base enchantment differs from the product')


def passive_inputs(lines,image,sample):
    """Locate the two visible numeric boxes beside the passive-count label."""
    x,y,w,h=label_box(lines,image,'Adds '+str(sample['passives'])+' Passive Skills')
    probe=round(y-3); runs=[]; start=None
    for px in range(round(x+w+8),image.width()):
        color=image.pixelColor(px,probe)
        dark=all(abs(a-b)<=3 for a,b in zip((color.red(),color.green(),color.blue()),(26,32,44)))
        if dark and start is None: start=px
        if not dark and start is not None:
            if 24<=px-start<=100: runs.append((start,px-start))
            start=None
    pairs=[(a,b) for a,b in zip(runs,runs[1:]) if 1<=b[0]-a[0]-a[1]<=8 and abs(a[1]-b[1])<=4]
    if len(pairs)!=1: raise MarketUnavailable('Could not identify both passive-count inputs')
    return [(a,round(y-5),width,round(h+10)) for a,width in pairs[0]]


def verify_passive_range(lines,image,product,sample):
    expected=passive_price_range(product,sample)
    for rect,value in zip(passive_inputs(lines,image,sample),expected):
        x,y,w,h=rect
        words=[word for line in lines for word in line.get('words',[]) if
               x<=word['rect'][0]+word['rect'][2]/2<x+w and y<=word['rect'][1]+word['rect'][3]/2<y+h]
        if [normalized(word['text']) for word in words]!=[str(value)]:
            raise MarketUnavailable('Passive price range was not verified as '+str(expected[0])+' to '+str(expected[1]))


def configure_price_range(backend,observe,absolute,product,sample):
    def set_number(point,value):
        if type(value) is not int or not 1<=value<=100:
            raise MarketUnavailable('Invalid numeric price filter')
        backend.click(absolute(point)); backend.chord((0x11,ord('A')))
        for char in str(value): backend.chord((ord(char),))
        backend.chord((0x09,)); wait_action(backend,.2)
    image,lines=observe()
    for index,value in enumerate(passive_price_range(product,sample)):
        x,y,w,h=passive_inputs(lines,image,sample)[index]
        set_number((round(x+w/2),round(y+h/2)),value)
        image,lines=observe()
    level_words=[]
    for line in lines:
        words=line.get('words',[])
        for index in range(len(words)-1):
            if [normalized(w['text']) for w in words[index:index+2]]==['item','level']:
                numbers=[w for w in words[index+2:] if normalized(w['text']).isdigit()]
                if len(numbers)>=2: level_words.append(numbers[:2])
    if len(level_words)!=1: raise MarketUnavailable('Could not identify the item-level inputs')
    # Set max first so changing the min's width cannot shift our second click.
    for word,value in ((level_words[0][1],100),(level_words[0][0],1)):
        x,y,w,h=word['rect'];set_number((round(x+w/2),round(y+h/2)),value)
    image,lines=observe()
    verify_base(lines,image,product,{},sample)
    verify_passive_range(lines,image,product,sample)
    return image,lines


def observed_offers(lines, currency, exclude_self, allow_empty=False):
    """Read whole table rows, not detached numbers elsewhere on the screen."""
    headers=[l for l in lines if normalized(l['text']) in ('price','price ilvl listed','price ilvl listed seller')]
    if len(headers)!=1: raise MarketUnavailable('Price result table is not readable yet')
    bottom=headers[0]['rect'][1]+headers[0]['rect'][3]
    candidates=[]
    for line in lines:
        match=re.match(r'^\s*(\d+(?:\.\d+)?)\s+(chaos|divine)\b',line['text'],re.I)
        if not match or line['rect'][1]<=bottom: continue
        y=line['rect'][1]+line['rect'][3]/2
        row=' '.join(l['text'] for l in lines if abs(l['rect'][1]+l['rect'][3]/2-y)<=6)
        if exclude_self and re.search(r'\byou\b',row,re.I): continue
        if match[2].lower()==currency:
            candidates.append((y,str(money(match[1]))))
    candidates.sort()
    if not candidates and not allow_empty: raise MarketUnavailable('No readable competing price in the selected currency')
    amounts=[money(a) for y,a in candidates]
    if amounts!=sorted(amounts): raise MarketUnavailable('Price results are not ordered from low to high')
    return [a for y,a in candidates]


def observed_currency_offers(lines,exclude_self):
    offers=[dict(amount=amount,currency=currency) for currency in ('chaos','divine')
            for amount in observed_offers(lines,currency,exclude_self,allow_empty=True)]
    if not offers: raise MarketUnavailable('No readable competing Chaos or Divine price')
    return offers


def check_screen_errors(lines):
    text=normalized(' '.join(l['text'] for l in lines))
    if any(word in text for word in ('verify you are human','verify human','checking your browser','cloudflare')):
        raise HumanVerification('Awakened PoE Trade needs human verification')
    if any(word in text for word in ('too many requests','rate limit exceeded','rate limited')):
        raise RateLimited('Awakened PoE Trade reports a rate limit; wait before retrying')


class OverlayInput(WindowsBackend):
    """Own only the game and one verified Awakened overlay, without changing geometry."""
    def __init__(self,live,game_hwnd):
        super().__init__({'stop_hotkey':'F8','move_delay':.15}, {}, (0,0),live.stop)
        self.settings.update(input_settings(getattr(live,'input_settings',{})))
        self.live,self.game_hwnd=live,game_hwnd
        self.geometry=WindowFocus().geometry(game_hwnd)
        self._expected_cursor=live.expected
        self.allowed_keys=set();self.click_allowed=False;self.opening=False

    NULL_FOREGROUND_GRACE=1.5

    def foreground(self):
        """Foreground handle; a NULL reported during a focus handoff is waited
        out briefly. A real other window is returned at once and still fails
        the focus check."""
        hwnd=foreground_window()
        deadline=time.monotonic()+self.NULL_FOREGROUND_GRACE
        while not hwnd and time.monotonic()<deadline:
            if self.stop_event.wait(.05): break
            hwnd=foreground_window()
        return hwnd

    def _check(self,position=None):
        if self.stop_event.is_set() or key_pressed('F8') or (key_pressed('ESCAPE') and 0x1B not in self._held_keys):
            self.stop_event.set(); raise CraftCancelled('Price check stopped by user')
        if WindowFocus().geometry(self.game_hwnd)!=self.geometry:
            raise BackendError('PoE geometry changed during the price check')
        hwnd=self.foreground()
        if hwnd!=self.game_hwnd and hwnd!=getattr(self.live,'overlay_hwnd',None):
            if self.opening and hwnd and _process_name(hwnd).casefold()=='awakened poe trade.exe':
                self.live.overlay_hwnd=hwnd
            else: raise BackendError('Price check lost game or Awakened overlay focus')
        if hwnd==getattr(self.live,'overlay_hwnd',None) and _process_name(hwnd).casefold()!='awakened poe trade.exe':
            raise BackendError('The price-check window changed')
        if position is not None and window_under_point(position) not in (self.game_hwnd,getattr(self.live,'overlay_hwnd',None)):
            raise BackendError('The price-check position is covered by another window')

    def _send(self,entry):
        if entry.type==1 and entry.ki.wVk in self.allowed_keys:
            return super()._send(entry)
        if entry.type==0 and self.click_allowed and entry.mi.dwFlags in (2,4):
            return super()._send(entry)
        raise BackendError('Unexpected price-check input')

    def chord(self,codes):
        self._check();self._check_modifiers();self.allowed_keys=set(codes)
        try:
            for code in codes: self._key(code,True)
            wait_action(self,.025)
            for code in reversed(codes): self._key(code,False)
        finally:
            self._release_keys(tuple(self._held_keys));self.allowed_keys.clear()

    def click(self,point):
        point=click_point(self,point,max_radius=2)
        self._move(point);self._check(point);self._check_modifiers()
        if not getattr(self.live,'overlay_hwnd',None): raise BackendError('Price overlay has not been verified')
        if window_under_point(point)!=self.live.overlay_hwnd: raise BackendError('Filter is not on the Awakened overlay')
        if key_pressed(1) or key_pressed(2): raise BackendError('Release the mouse buttons')
        self.click_allowed=True
        try:
            self._mouse('left',True)
            try: wait_action(self,.025)
            finally: self._mouse('left',False)
        finally: self.click_allowed=False
        wait_action(self,.35)

    def close(self):
        self.allowed_keys.update(self._held_keys)
        self._release_keys(tuple(self._held_keys));self.allowed_keys.clear()

    def focus_owned(self,hwnd):
        self._check()
        if hwnd not in (self.game_hwnd,getattr(self.live,'overlay_hwnd',None)):
            raise BackendError('Unexpected price-check focus target')
        _api().user32.SetForegroundWindow(hwnd)
        wait_action(self,.2)
        if self.foreground()!=hwnd:
            raise BackendError('Windows refused the price-check focus handoff')


def return_game_focus(backend,live,timeout=1.5,clock=time.monotonic):
    """After the overlay closes, Windows may give focus to another window
    first. Put the game back in front and verify it. Never after user input."""
    deadline=clock()+timeout; next_ask=clock()+.25  # Escape usually returns focus itself
    while True:
        if live.stop.is_set() or key_pressed('F8'):
            live.stop.set(); raise CraftCancelled('Price check stopped by user')
        if foreground_window()==backend.game_hwnd: return
        if clock()>=deadline:
            raise BackendError('The game did not regain focus after the price check')
        if clock()>=next_ask:
            _api().user32.SetForegroundWindow(backend.game_hwnd); next_ask=clock()+.5
        if live.stop.wait(.05):
            raise CraftCancelled('Price check stopped by user')


def open_checker(backend,live,point,ready,timeout=6,clock=time.monotonic):
    """Send the shortcut once, then wait for focus and a readable item panel."""
    backend.opening=True;live.overlay_opening=True
    try:
        backend._move(point)
        backend.chord((0x11,0x12,ord('D')))
        deadline=clock()+timeout
        # The renderer may appear after the shortcut has already returned.
        wait_action(backend,1.25)
        last_error='the checker has not taken focus'
        while True:
            backend._check()
            foreground=foreground_window()
            if foreground==backend.game_hwnd:
                # A visible Electron overlay can appear before it takes focus.
                # Adopt only the owning process under the observed panel area;
                # no click is sent and readiness still verifies the item labels.
                candidate=window_under_point(live.point(900,100))
                if candidate and _process_name(candidate).casefold()=='awakened poe trade.exe':
                    live.overlay_hwnd=candidate
                    backend.focus_owned(candidate)
                    foreground=foreground_window()
            if live.overlay_hwnd and foreground==live.overlay_hwnd:
                try:
                    return ready()
                except (HumanVerification,RateLimited): raise
                except MarketUnavailable as exc:
                    last_error=str(exc)
            if clock()>=deadline:
                raise MarketUnavailable('Price checker was not ready within '+str(timeout)+' seconds: '+last_error)
            wait_action(backend,.15)
    finally:
        backend.opening=False;live.overlay_opening=False


def overlay_quote(live,product,policy,league,account,raw,market,point):
    """Open Ctrl+Alt+D for one verified item and return a fresh, bounded quote.

    Do not call for RateLimited/HumanVerification or after cancellation. A blank
    checker account is bound to the saved workflow account, with readback. A
    different account is never overwritten. Extra saved trade-URL restrictions
    still require a seller-aware API cross-check.
    """
    if live.stop.is_set(): raise CraftCancelled('Price check stopped')
    market.connect()
    config=read_config(market.port)
    validate_config(config,league)
    if config.get('accountName','') and config['accountName'].casefold()!=account.casefold():
        raise MarketUnavailable('Awakened and workflow trade account names differ')
    excludes_self=bool(account.strip()) and config.get('accountName','').casefold()==account.casefold()
    with live.reader() as reader:
        if item_fingerprint(reader.read(point))!=item_fingerprint(raw):
            raise BackendError('The item changed before opening its price checker')
        game_hwnd=reader._game_hwnd
    sample=identify(raw,'4')
    backend=OverlayInput(live,game_hwnd)
    live.overlay_hwnd=None
    # The window-level guard may permit verified Awakened focus during this
    # bounded handoff. It must still stop on unrelated foreground processes.
    live.overlay_opening=True
    region=(550,25,680,1000)
    def observe():
        backend._check()
        if backend.foreground()!=live.overlay_hwnd:
            raise BackendError('The locked price checker is not in the foreground')
        backend._move(live.point(1250,870));wait_action(backend,.25)
        x,y,w,h=region
        image=live.desktop((*live.point(x,y),w,h))
        backend._check()
        lines=scaled_words(image,2)
        check_screen_errors(lines)
        for line in lines:
            text=normalized(line['text'])
            if ('passive skill' in text or 'merchant only' in text
                    or re.match(r'^\d+(?: \d+)? (chaos|divine)\b',text)):
                lx,ly,lw,lh=line['rect']
                centre=live.point(x+round(lx+lw/2),y+round(ly+lh/2))
                if window_under_point(centre)!=live.overlay_hwnd:
                    raise BackendError('Price filters or results are covered by another window')
        return image,lines
    def absolute(point): return live.point(region[0]+point[0],region[1]+point[1])
    def ready():
        image,lines=observe()
        label_box(lines,image,sample['base'])
        label_box(lines,image,'Adds '+str(sample['passives'])+' Passive Skills')
        notable_controls(lines,image,product)
        return image,lines
    try:
        open_checker(backend,live,point,ready)
        if not excludes_self:
            from .workflow import log
            bind_blank_account(market.port,account,live.stop,lambda message:log(live.state,message))
            excludes_self=True
            # The config broadcast can reset widget state. Restore the actual
            # overlay WebSocket as last-active via its documented focus handler,
            # then reopen the same verified item's checker. No geometry changes.
            overlay=live.overlay_hwnd
            backend.focus_owned(game_hwnd);backend.focus_owned(overlay);backend.focus_owned(game_hwnd)
            open_checker(backend,live,point,ready)
        image,lines=configure_price_range(backend,observe,absolute,product,sample)
        # Derive positions from exact notable labels; never tick "the first two".
        for index in range(len(product['notables'])):
            image,lines=observe(); controls=notable_controls(lines,image,product)
            if not controls[index][1]: backend.click(absolute(controls[index][0]))
        image,lines=observe()
        # Explicit extra filters can narrow the market to the wrong product.
        desired={normalized('1 Added Passive Skill is '+n) for n in product['notables']}
        for line in lines:
            text=normalized(line['text'])
            if (text.startswith('1 added passive skill is ') and text not in desired
                    or text.startswith('added small passive skills also grant')):
                x,y,w,h=line['rect'];p=(round(x-15),round(y+h/2))
                if checkbox_state(image,p): backend.click(absolute(p))
        image,lines=observe()
        verify_filters(lines,image,product,sample)
        verify_base(lines,image,product,policy,sample)
        verify_passive_range(lines,image,product,sample)
        searches=[l for l in lines if normalized(l['text'])=='search']
        if len(searches)==1: backend._move(absolute(text_point(searches,'Search')))
        else:
            # Existing results may have been generated on hover automatically.
            if not any('matched' in normalized(l['text']) for l in lines):
                raise MarketUnavailable('The price-check Search control was not found')
        wait_action(backend,.8)
        accepted=None
        for attempt in range(10):
            image,lines=observe()
            if not any('merchant only' in normalized(l['text']) for l in lines):
                raise MarketUnavailable('Price checker is not restricted to merchant offers')
            # Small self-listing labels receive a second OCR scale independently
            # of the price columns. Never infer that a "You" row is a competitor.
            own_labels=[l for l in scaled_words(image,1) if normalized(l['text'])=='you']
            try: amounts=observed_currency_offers(lines+own_labels,excludes_self)
            except MarketUnavailable:
                if attempt==9: raise
                wait_action(backend,.5);continue
            if accepted==amounts: break
            accepted=amounts;wait_action(backend,.4)
        else: raise MarketUnavailable('Price results did not settle')
        comparison=market.compare(accepted,policy['currency'],league)
        result=dict(**comparison,checked=time.time(),
                    product_id=product['id'],source='Awakened Ctrl+Alt+D',
                      fingerprint=item_fingerprint(raw),offers=accepted)
        if policy.get('trade_url','').strip():
            verified=market.search(product,policy,league,account,raw)
            if money(verified['amount'])<money(result['amount']):
                raise MarketUnavailable('Overlay and verified trade prices disagree')
            result=verified;result['source']='Awakened overlay with verified seller lookup'
        return result
    finally:
        live.overlay_opening=False
        # A user interruption owns the desktop immediately. Do not send Escape
        # after it, or attempt to recover focus by attaching input queues.
        try:
            if not live.stop.is_set() and getattr(live,'overlay_hwnd',None):
                # The window guard tolerates the handoff while closing; focus
                # is then verified on the game before the overlay is forgotten.
                live.overlay_closing=True
                backend._check()
                if foreground_window()==live.overlay_hwnd:
                    backend.chord((0x1B,))
                return_game_focus(backend,live)
        finally:
            backend.close()
            live.expected=backend._expected_cursor
            live.overlay_hwnd=None;live.overlay_closing=False
