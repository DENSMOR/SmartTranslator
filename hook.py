"""Глобальный хук мыши: Mouse5 (зажата) + ПКМ (зажата и тянешь) = выделение области.

Боковая кнопка подавляется, пока зажата. Если за это время не было ПКМ — при отпускании
её клик отправляется системе заново, так что "Вперёд" в браузере работает.

Хук событийный (WH_MOUSE_LL): Windows вызывает его только когда мышь что-то делает,
никакого опроса кнопок нет. Всё лишнее отбрасывается за пару проверок.
"""
import ctypes
import logging
import threading
from ctypes import wintypes

from pynput import mouse

log = logging.getLogger(__name__)

WM_MOUSEMOVE = 0x0200
WM_LBUTTONDOWN = 0x0201
WM_MBUTTONDOWN = 0x0207
WM_RBUTTONDOWN = 0x0204
WM_RBUTTONUP = 0x0205
WM_XBUTTONDOWN = 0x020B
WM_XBUTTONUP = 0x020C

MAGIC = 0x5354524E  # метка наших собственных SendInput-событий

MOUSEEVENTF_XDOWN = 0x0080
MOUSEEVENTF_XUP = 0x0100


class _MOUSEINPUT(ctypes.Structure):
    _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ctypes.c_size_t)]


class _INPUTUNION(ctypes.Union):
    _fields_ = [("mi", _MOUSEINPUT), ("_pad", ctypes.c_byte * 32)]


class _INPUT(ctypes.Structure):
    _anonymous_ = ("u",)
    _fields_ = [("type", wintypes.DWORD), ("u", _INPUTUNION)]


def send_xclick(xbutton: int):
    arr = (_INPUT * 2)()
    for i, flag in enumerate((MOUSEEVENTF_XDOWN, MOUSEEVENTF_XUP)):
        arr[i].type = 0  # INPUT_MOUSE
        arr[i].mi.mouseData = xbutton
        arr[i].mi.dwFlags = flag
        arr[i].mi.dwExtraInfo = MAGIC
    ctypes.windll.user32.SendInput(2, ctypes.byref(arr), ctypes.sizeof(_INPUT))


class ComboHook:
    def __init__(self, emit, xbutton: int = 2, is_enabled=lambda: True, watch_clicks=lambda: False):
        self.emit = emit              # emit(("start"|"move"|"end"|"click", x, y))
        self.xbutton = xbutton
        self.is_enabled = is_enabled
        self.watch_clicks = watch_clicks  # True, пока открыто окно перевода
        self.x_held = False
        self.combo = False
        self.selecting = False
        self.listener = None

    def start(self):
        self.listener = mouse.Listener(win32_event_filter=self._filter)
        self.listener.daemon = True
        self.listener.start()

    def stop(self):
        if self.listener:
            self.listener.stop()

    # вызывается в потоке хука на КАЖДОЕ событие мыши — должно быть очень быстрым
    def _filter(self, msg, data):
        suppress = False
        try:
            suppress = self._decide(msg, data)
        except Exception:
            log.exception("hook error")
        if suppress:
            self.listener.suppress_event()  # бросает исключение — событие не дойдёт до окон
        return False  # колбэки pynput не нужны — не тратим на них время

    def _decide(self, msg, data) -> bool:
        if msg == WM_MOUSEMOVE:
            if self.selecting:
                self.emit(("move", data.pt.x, data.pt.y))
            return False

        if msg in (WM_LBUTTONDOWN, WM_MBUTTONDOWN):
            if self.watch_clicks():
                self.emit(("click", data.pt.x, data.pt.y))
            return False

        if msg in (WM_XBUTTONDOWN, WM_XBUTTONUP):
            if ((data.mouseData >> 16) & 0xFFFF) != self.xbutton:
                return False
            if (getattr(data, "dwExtraInfo", 0) or 0) == MAGIC:
                return False  # наш собственный повтор клика
            if msg == WM_XBUTTONDOWN:
                if not self.is_enabled():
                    return False
                self.x_held = True
                self.combo = False
                return True
            was_held, self.x_held = self.x_held, False
            if not was_held:
                return False
            if not self.combo:
                threading.Thread(target=send_xclick, args=(self.xbutton,), daemon=True).start()
            return True

        if msg == WM_RBUTTONDOWN:
            if self.x_held and not self.selecting:
                self.combo = True
                self.selecting = True
                self.emit(("start", data.pt.x, data.pt.y))
                return True
            if self.watch_clicks():
                self.emit(("click", data.pt.x, data.pt.y))
            return False

        if msg == WM_RBUTTONUP:
            if self.selecting:
                self.selecting = False
                self.emit(("end", data.pt.x, data.pt.y))
                return True
            return False

        return False
