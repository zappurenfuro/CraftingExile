"""Local Windows OCR for visible navigation and price-dialog verification."""
import re
import base64
import threading
from PySide6.QtGui import QImage
from PySide6.QtCore import Qt

class ObservationError(RuntimeError):
    """A readable screen state was not established; input is not authorized."""


class ListingGone(ObservationError):
    """A listing to update is no longer in its merchant cell, and not in inventory.

    Usually it sold after the last merchant scan. No input was sent.
    """


class ListingLocked(ObservationError):
    """A listing to update is still in its merchant cell, but right-clicking it
    opened no price dialog. PoE ignores the click while the item is locked, for
    example while it is offered in an active trade. Nothing was moved; the
    price edit is deferred and retried later instead of retried at once.
    """


def scaled_words(image, scale=1):
    """Enlarge small game fonts, then restore original pixel coordinates."""
    if scale not in (1,2,3): raise ValueError('Unsupported OCR scale')
    source=image if scale==1 else image.scaled(image.width()*scale,image.height()*scale,
        Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
    lines=read_image(source)
    if scale!=1:
        for line in lines:
            line['rect']=[v/scale for v in line['rect']]
            for word in line.get('words',[]): word['rect']=[v/scale for v in word['rect']]
    return lines

_ocr_local=threading.local()


def normalized(text):
    return " ".join(re.findall(r"[a-z0-9]+", text.casefold()))


def read_image(image):
    from winrt.windows.media.ocr import OcrEngine
    from winrt.windows.globalization import Language
    from winrt.windows.graphics.imaging import SoftwareBitmap, BitmapPixelFormat, BitmapAlphaMode
    image = image.convertToFormat(QImage.Format.Format_ARGB32)
    bitmap = SoftwareBitmap.create_copy_from_buffer(bytes(image.constBits()), BitmapPixelFormat.BGRA8,
                                                    image.width(), image.height(), BitmapAlphaMode.IGNORE)
    engine = getattr(_ocr_local,'engine',None)
    if engine is None:
        engine = OcrEngine.try_create_from_language(Language("en-US"))
        _ocr_local.engine=engine
    if engine is None: raise RuntimeError("Install Windows English text recognition before using the workflow")
    try:
        op = engine.recognize_async(bitmap)
        done = threading.Event()
        op.completed = lambda info, status: done.set()
        if not done.wait(15.0):
            raise RuntimeError("Windows text recognition timed out")
        result = op.get_results()
        lines = []
        for line in result.lines:
            words = []
            for word in line.words:
                r = word.bounding_rect
                words.append(dict(text=word.text, rect=[r.x,r.y,r.width,r.height]))
            if not words: continue
            x = min(w["rect"][0] for w in words); y = min(w["rect"][1] for w in words)
            right = max(w["rect"][0]+w["rect"][2] for w in words)
            bottom = max(w["rect"][1]+w["rect"][3] for w in words)
            lines.append(dict(text=line.text, rect=[x,y,right-x,bottom-y], words=words))
        return lines
    finally:
        bitmap.close()


def text_box(lines, text, exact=True):
    target = normalized(text)
    matches = [l for l in lines if normalized(l["text"]) == target or
               (not exact and ' '+target+' ' in ' '+normalized(l["text"])+' ')]
    if not matches and exact:
        # OCR can join adjacent labels into one line. Match whole words only.
        wanted=target.split()
        for line in lines:
            words=line.get('words',[])
            for i in range(len(words)-len(wanted)+1):
                group=words[i:i+len(wanted)]
                if [normalized(w['text']) for w in group]!=wanted: continue
                x=min(w['rect'][0] for w in group); y=min(w['rect'][1] for w in group)
                right=max(w['rect'][0]+w['rect'][2] for w in group)
                bottom=max(w['rect'][1]+w['rect'][3] for w in group)
                matches.append(dict(rect=[x,y,right-x,bottom-y]))
    if len(matches) != 1:
        raise RuntimeError("Could not identify exactly one visible " + text)
    return matches[0]['rect']


def text_point(lines, text, origin=(0,0), exact=True):
    x,y,w,h = text_box(lines,text,exact)
    return (round(origin[0]+x+w/2),round(origin[1]+y+h/2))


def label_matches(encoded, image):
    from .inventory_vision import rgb_values
    reference=QImage.fromData(base64.b64decode(encoded,validate=True),'PNG')
    if reference.isNull() or reference.size()!=image.size(): return False
    def mask(value):
        rgb=rgb_values(value)
        try:
            import numpy as np
            if isinstance(rgb,np.ndarray):
                return rgb.reshape(-1,3).max(axis=1)>=145
        except ImportError: pass
        return [max(rgb[i],rgb[i+1],rgb[i+2])>=145 for i in range(0,len(rgb),3)]
    a,b=mask(reference),mask(image)
    # Compare the lettering, not the animated hideout behind the label.
    if int(a.sum() if hasattr(a,'sum') else sum(a))<20 or int(b.sum() if hasattr(b,'sum') else sum(b))<20: return False
    if hasattr(a,'__ne__') and hasattr(a,'mean'):
        return float((a!=b).mean())<=.02
    return sum(x!=y for x,y in zip(a,b))/len(a)<=.02


def empty_interior(profile, first, second, grid, bounds, row, column):
    """Resolve only small cell-border differences after failed clipboard reads.

    Rounded grid centres can include an adjacent item's tinted cell background.
    The whole-cell comparison must still be very close, and the dense interior
    must match the audited empty image in two stable captures. This is not used
    to skip the initial clipboard read or to accept visibly occupied cells.
    """
    from PySide6.QtCore import Qt
    from .inventory_vision import compare_cell, decode_image, difference, rgb_values
    visual=compare_cell(profile,first,second,grid,bounds,row,column)
    if not visual['stable'] or visual['difference']>1.5: return False
    reference=decode_image(profile['image'])
    def interior(image):
        x0,x1=round((column-1)*image.width()/12),round(column*image.width()/12)
        y0,y1=round((row-1)*image.height()/12),round(row*image.height()/12)
        inset=max(8,round(min(x1-x0,y1-y0)*.16))
        patch=image.copy(x0+inset,y0+inset,x1-x0-2*inset,y1-y0-2*inset)
        patch=patch.scaled(24,24,Qt.AspectRatioMode.IgnoreAspectRatio,Qt.TransformationMode.SmoothTransformation)
        return rgb_values(patch)
    baseline,a,b=[interior(image) for image in (reference,first,second)]
    return all(mean<=1.5 and fraction<=.003 for mean,fraction in
               (difference(baseline,a),difference(baseline,b),difference(a,b)))
