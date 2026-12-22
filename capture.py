"""Снимок экрана, DPI и геометрия мониторов (Windows)."""
import ctypes
from ctypes import wintypes

from PIL import Image


def set_dpi_aware():
    """Без этого координаты хука, окон Tk и скриншота разъедутся при масштабе 125%/150%."""
    try:
        ctypes.windll.shcore.SetProcessDpiAwareness(2)  # per-monitor
    except Exception:
        try:
            ctypes.windll.user32.SetProcessDPIAware()
        except Exception:
            pass


def crop_shot(shot, rect) -> Image.Image:
    """shot — mss.ScreenShot всего виртуального экрана, rect — (l, t, r, b) в экранных пикселях."""
    img = Image.frombytes("RGB", shot.size, shot.bgra, "raw", "BGRX")
    l, t, r, b = rect
    return img.crop((l - shot.left, t - shot.top, r - shot.left, b - shot.top))


class _RECT(ctypes.Structure):
    _fields_ = [("left", wintypes.LONG), ("top", wintypes.LONG),
                ("right", wintypes.LONG), ("bottom", wintypes.LONG)]


class _MONITORINFO(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", _RECT),
                ("rcWork", _RECT), ("dwFlags", wintypes.DWORD)]


def work_area_at(x: int, y: int):
    """Рабочая область (без панели задач) монитора, на котором точка (x, y)."""
    try:
        u = ctypes.windll.user32
        u.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
        u.MonitorFromPoint.restype = ctypes.c_void_p
        u.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(_MONITORINFO)]
        hmon = u.MonitorFromPoint(wintypes.POINT(int(x), int(y)), 2)  # NEAREST
        mi = _MONITORINFO()
        mi.cbSize = ctypes.sizeof(_MONITORINFO)
        if u.GetMonitorInfoW(hmon, ctypes.byref(mi)):
            w = mi.rcWork
            return w.left, w.top, w.right, w.bottom
    except Exception:
        pass
    return 0, 0, 1920, 1040
