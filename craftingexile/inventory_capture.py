"""Capture only the calibrated stash rectangle using Windows GDI.

API reference: https://learn.microsoft.com/en-us/windows/win32/gdi/capturing-an-image
GetDIBits uses a top-down 32-bit DIB; the bitmap is deselected before reading.
"""
import ctypes
import time
from ctypes import wintypes as W

from PySide6.QtGui import QImage

from .windows import BackendError, cursor_position, window_under_point, _api
from .inventory_vision import grid_rect


class Header(ctypes.Structure):
    _fields_ = [("size", W.DWORD), ("width", W.LONG), ("height", W.LONG),
                ("planes", W.WORD), ("bits", W.WORD), ("compression", W.DWORD),
                ("image_size", W.DWORD), ("xppm", W.LONG), ("yppm", W.LONG),
                ("used", W.DWORD), ("important", W.DWORD)]


def game_rect():
    user = _api().user32
    fn = user.GetWindowRect
    fn.argtypes, fn.restype = [W.HWND, ctypes.POINTER(W.RECT)], W.BOOL
    rect = W.RECT()
    if not fn(user.GetForegroundWindow(), ctypes.byref(rect)):
        raise BackendError("Could not read the game window bounds")
    return [rect.left, rect.top, rect.right, rect.bottom]


def capture_grid(reader, grid):
    return capture_rect(reader, grid_rect(grid))


def capture_rect(reader, rectangle):
    before=vars(reader).get('before_capture')
    after=vars(reader).get('after_capture')
    if before: before()
    started=time.perf_counter()
    try: return _capture_rect(reader,rectangle)
    finally:
        if after: after(time.perf_counter()-started,rectangle)


def _capture_rect(reader, rectangle):
    """Capture a visible rectangle, never the whole desktop."""
    reader._check()
    x, y, width, height = map(int, rectangle)
    if not (8 <= width <= 2500 and 8 <= height <= 2500):
        raise BackendError("Invalid capture dimensions")
    px, py = cursor_position()
    if x <= px < x + width and y <= py < y + height:
        raise BackendError("Move the mouse outside the stash grid before the capture countdown ends")
    hwnd = int(_api().user32.GetForegroundWindow() or 0)
    # Include cell edges so an overlapping window is rejected before capture.
    rows,cols=min(12,max(1,height//40)),min(12,max(1,width//40))
    for row in range(rows):
        for col in range(cols):
            point = (round(x + (col + .5) * width / cols), round(y + (row + .5) * height / rows))
            if window_under_point(point) != hwnd:
                raise BackendError("The stash grid is covered by another window or outside the game")
    bounds = game_rect()
    provider=vars(reader).get('capture_provider')
    if provider:
        image=provider((x,y,width,height))
        reader._check()
        if bounds!=game_rect(): raise BackendError('The game window changed during capture')
        return image,bounds
    user = ctypes.WinDLL("user32", use_last_error=True)
    gdi = ctypes.WinDLL("gdi32", use_last_error=True)
    for dll, name, args, result in [
        (user, "GetDC", [W.HWND], W.HDC), (user, "ReleaseDC", [W.HWND, W.HDC], ctypes.c_int),
        (gdi, "CreateCompatibleDC", [W.HDC], W.HDC),
        (gdi, "CreateCompatibleBitmap", [W.HDC, ctypes.c_int, ctypes.c_int], W.HBITMAP),
        (gdi, "SelectObject", [W.HDC, W.HANDLE], W.HANDLE),
        (gdi, "DeleteObject", [W.HANDLE], W.BOOL), (gdi, "DeleteDC", [W.HDC], W.BOOL),
        (gdi, "BitBlt", [W.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, W.HDC, ctypes.c_int, ctypes.c_int, W.DWORD], W.BOOL),
        (gdi, "GetDIBits", [W.HDC, W.HBITMAP, W.UINT, W.UINT, ctypes.c_void_p, ctypes.c_void_p, W.UINT], ctypes.c_int),
    ]:
        fn = getattr(dll, name)
        fn.argtypes, fn.restype = args, result
    screen = memory = bitmap = previous = None
    try:
        screen = user.GetDC(None)
        memory = gdi.CreateCompatibleDC(screen) if screen else None
        bitmap = gdi.CreateCompatibleBitmap(screen, width, height) if memory else None
        if not bitmap:
            raise BackendError("Windows could not allocate a stash capture")
        previous = gdi.SelectObject(memory, bitmap)
        if not previous or previous == ctypes.c_void_p(-1).value:
            previous = None
            raise BackendError("Windows could not select the capture bitmap")
        if not gdi.BitBlt(memory, 0, 0, width, height, screen, x, y, 0x40CC0020):
            raise BackendError("Windows could not capture the stash. Try windowed or borderless mode")
        gdi.SelectObject(memory, previous)
        previous = None
        info = Header(ctypes.sizeof(Header), width, -height, 1, 32, 0, width * height * 4, 0, 0, 0, 0)
        pixels = ctypes.create_string_buffer(width * height * 4)
        if gdi.GetDIBits(screen, bitmap, 0, height, pixels, ctypes.byref(info), 0) != height:
            raise BackendError("Windows returned an incomplete stash capture")
        reader._check()
        if bounds != game_rect():
            raise BackendError("The game window changed during capture")
        image = QImage(bytes(pixels), width, height, width * 4, QImage.Format.Format_RGB32).copy()
        return image, bounds
    finally:
        if previous and memory:
            gdi.SelectObject(memory, previous)
        if bitmap:
            gdi.DeleteObject(bitmap)
        if memory:
            gdi.DeleteDC(memory)
        if screen:
            user.ReleaseDC(None, screen)
