"""Detect physical input independently of the workflow's injected input."""
import ctypes
from ctypes import wintypes as W
from PySide6.QtCore import QAbstractNativeEventFilter


class RAWINPUTDEVICE(ctypes.Structure):
    _fields_ = [("usUsagePage",W.USHORT),("usUsage",W.USHORT),("dwFlags",W.DWORD),("hwndTarget",W.HWND)]
class RAWINPUTHEADER(ctypes.Structure):
    _fields_ = [("dwType",W.DWORD),("dwSize",W.DWORD),("hDevice",W.HANDLE),("wParam",ctypes.c_size_t)]
class BUTTONS(ctypes.Union):
    _fields_ = [("ulButtons",W.ULONG)]
class RAWMOUSE(ctypes.Structure):
    _fields_ = [("usFlags",W.USHORT),("buttons",BUTTONS),("ulRawButtons",W.ULONG),
                ("lLastX",W.LONG),("lLastY",W.LONG),("ulExtraInformation",W.ULONG)]
class RAWKEYBOARD(ctypes.Structure):
    _fields_ = [("MakeCode",W.USHORT),("Flags",W.USHORT),("Reserved",W.USHORT),
                ("VKey",W.USHORT),("Message",W.UINT),("ExtraInformation",W.ULONG)]


def physical_reason(header, payload):
    if not header.hDevice: return None
    if header.dwType == 0:
        mouse = RAWMOUSE.from_buffer_copy(payload)
        if mouse.lLastX or mouse.lLastY: return "Mouse moved"
        if mouse.buttons.ulButtons: return "Mouse button or wheel used"
    elif header.dwType == 1:
        keyboard = RAWKEYBOARD.from_buffer_copy(payload)
        if not keyboard.Flags & 1 and keyboard.VKey not in (0,255):
            code=keyboard.VKey
            names={0x1B:'Escape',0x10:'Shift',0x11:'Ctrl',0x12:'Alt',0x20:'Space',0x0D:'Enter',0x09:'Tab',
                   0xA0:'Left Shift',0xA1:'Right Shift',0xA2:'Left Ctrl',0xA3:'Right Ctrl',0xA4:'Left Alt',0xA5:'Right Alt'}
            name=names.get(code)
            if name is None:
                name='F'+str(code-0x6F) if 0x70<=code<=0x87 else ('key '+hex(code))
            return 'Keyboard device: '+name
    return None


class PhysicalInputMonitor(QAbstractNativeEventFilter):
    def __init__(self, application, hwnd, callback):
        super().__init__()
        self.application, self.callback = application, callback
        self.user = ctypes.WinDLL("user32", use_last_error=True)
        self.user.RegisterRawInputDevices.argtypes = [ctypes.POINTER(RAWINPUTDEVICE),W.UINT,W.UINT]
        self.user.RegisterRawInputDevices.restype = W.BOOL
        self.user.GetRawInputData.argtypes = [W.HANDLE,W.UINT,W.LPVOID,ctypes.POINTER(W.UINT),W.UINT]
        self.user.GetRawInputData.restype = W.UINT
        devices = (RAWINPUTDEVICE*2)(RAWINPUTDEVICE(1,2,0x100,hwnd),RAWINPUTDEVICE(1,6,0x100,hwnd))
        if not self.user.RegisterRawInputDevices(devices,2,ctypes.sizeof(RAWINPUTDEVICE)):
            raise RuntimeError("Windows refused physical input monitoring; workflow cannot start")
        application.installNativeEventFilter(self)

    def nativeEventFilter(self, event_type, message):
        try:
            msg = W.MSG.from_address(int(message))
            if msg.message != 0xFF: return False, 0
            size = W.UINT()
            header_size = ctypes.sizeof(RAWINPUTHEADER)
            if self.user.GetRawInputData(msg.lParam,0x10000003,None,ctypes.byref(size),header_size) == 0xFFFFFFFF:
                self.callback("Input monitor failed"); return False,0
            if not header_size <= size.value <= 1024:
                self.callback("Unexpected physical input data"); return False,0
            buffer = ctypes.create_string_buffer(size.value)
            if self.user.GetRawInputData(msg.lParam,0x10000003,buffer,ctypes.byref(size),header_size) == 0xFFFFFFFF:
                self.callback("Input monitor failed"); return False,0
            header = RAWINPUTHEADER.from_buffer_copy(buffer.raw)
            reason = physical_reason(header, buffer.raw[header_size:])
            if reason: self.callback(reason)
        except Exception:
            self.callback("Input monitor failed")
        return False,0

    def close(self):
        self.application.removeNativeEventFilter(self)
        devices = (RAWINPUTDEVICE*2)(RAWINPUTDEVICE(1,2,1,None),RAWINPUTDEVICE(1,6,1,None))
        self.user.RegisterRawInputDevices(devices,2,ctypes.sizeof(RAWINPUTDEVICE))
