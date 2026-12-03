"""On-demand DXGI desktop capture. No GDI or window activation fallback."""
import time
from PySide6.QtGui import QImage
from .windows import BackendError


class DesktopCapture:
    def __init__(self,viewport,stop):
        self.viewport,self.stop=viewport,stop
        self.camera=None; self.output=None; self.com=None

    def open(self):
        import comtypes
        comtypes.CoInitialize()
        self.com=comtypes
        try:
            import dxcam
            # The pinned DXcam factory exposes exact desktop coordinates.
            # Match coordinates, never assume the primary monitor or output order.
            factory=getattr(dxcam,'__factory')
            origin=self.viewport['origin']; size=self.viewport['size']
            expected=(origin[0],origin[1],origin[0]+size[0],origin[1]+size[1])
            matches=[]
            for device,outputs in enumerate(factory.outputs):
                for index,output in enumerate(outputs):
                    output.update_desc(); r=output.desc.DesktopCoordinates
                    if (r.left,r.top,r.right,r.bottom)==expected: matches.append((device,index,output))
            if len(matches)!=1: raise BackendError('Could not identify the calibrated game monitor for DXGI capture')
            device,index,self.output=matches[0]
            self.camera=dxcam.create(device_idx=device,output_idx=index,output_color='BGRA',backend='dxgi',processor_backend='numpy')
        except Exception:
            self.close(); raise

    def __call__(self,rect):
        if self.camera is None: self.open()
        self.output.update_desc(); r=self.output.desc.DesktopCoordinates
        ox,oy=self.viewport['origin']; width,height=self.viewport['size']
        if (r.left,r.top,r.right,r.bottom)!=(ox,oy,ox+width,oy+height):
            raise BackendError('Game monitor layout changed; capture stopped')
        x,y,w,h=rect
        region=(x-ox,y-oy,x-ox+w,y-oy+h)
        if not (0<=region[0]<region[2]<=width and 0<=region[1]<region[3]<=height):
            raise BackendError('Capture is outside the calibrated game monitor')
        deadline=time.monotonic()+1.5
        while not self.stop.is_set():
            try: frame=self.camera.grab(region=region,new_frame_only=False)
            except Exception as exc:
                raise BackendError('DXGI screen capture failed; no GDI fallback was attempted: '+str(exc)) from exc
            if frame is not None:
                if frame.shape!=(h,w,4): raise BackendError('DXGI returned unexpected capture dimensions')
                return QImage(frame.data,w,h,frame.strides[0],QImage.Format.Format_ARGB32).copy()
            if time.monotonic()>=deadline: raise BackendError('DXGI did not return a screen frame; workflow paused')
            self.stop.wait(.04)
        raise BackendError('Screen capture paused')

    def close(self):
        try:
            if self.camera: self.camera.release()
        finally:
            self.camera=None; self.output=None
            if self.com: self.com.CoUninitialize(); self.com=None
