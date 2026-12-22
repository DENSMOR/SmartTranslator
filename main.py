"""SmartTranslator — оверлейный переводчик.

Зажми Mouse5 + ПКМ и растяни рамку: текст в ней распознаётся, переводится
(RU -> EN / EN -> RU), а ошибки показываются с исправлением и объяснением.
Ошибки копятся в mistakes.db рядом с программой.

Запуск: run.bat   ·   проверка всех слоёв: diag.bat
"""
import ctypes
import logging
import os
import queue
import sys
from concurrent.futures import ThreadPoolExecutor

from config import APP_DIR, load_config

LOG_PATH = os.path.join(APP_DIR, "smarttranslator.log")
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.FileHandler(LOG_PATH, encoding="utf-8")]
    + ([logging.StreamHandler()] if sys.stdout else []),
)
log = logging.getLogger("main")


def _com_init():
    try:
        ctypes.windll.ole32.CoInitializeEx(None, 0)  # MTA для WinRT OCR
    except Exception:
        pass


class App:
    def __init__(self, cfg):
        import tkinter as tk

        import mss

        from db import MistakeDB
        from hook import ComboHook
        from processor import Processor
        from tray import start_tray
        from ui import SelectionOverlay, apply_theme

        self.cfg = cfg
        self.app_dir = APP_DIR
        self.root = tk.Tk()
        self.root.withdraw()
        self.root.title("SmartTranslator")
        self.root.report_callback_exception = lambda *a: log.error("Tk error", exc_info=a)
        self.scale = self.root.winfo_fpixels("1i") / 96.0
        apply_theme(self.root, cfg, self.scale)

        self.db = MistakeDB(os.path.join(APP_DIR, cfg["db_file"]))
        self.processor = Processor(cfg)
        self.pool = ThreadPoolExecutor(max_workers=1, initializer=_com_init)
        self.q = queue.Queue()
        self.sct = mss.mss()
        self.shot = None
        self.sel_start = (0, 0)
        self.enabled = True
        self.popup = None
        self.mistakes_win = None
        pos = cfg.get("popup_pos")
        self.popup_pos = tuple(pos) if isinstance(pos, (list, tuple)) and len(pos) == 2 else None

        self.overlay = SelectionOverlay(self.root)
        self.hook = ComboHook(self.q.put, xbutton=int(cfg["trigger_xbutton"]),
                              is_enabled=lambda: self.enabled,
                              watch_clicks=lambda: self.popup is not None and self.popup.alive)
        self.hook.start()
        self.tray = start_tray(self)
        self.pool.submit(self.processor.warmup)
        self.root.after(10, self._poll)
        log.info("SmartTranslator started (engine=%s)", cfg["engine"])

    def run(self):
        self.root.mainloop()

    # ------------------------------------------------------------ очередь событий
    # Очередь проверяется 25 раз/с в простое (это микросекунды работы) и 125 раз/с
    # только пока тянешь рамку — чтобы она рисовалась плавно.
    IDLE_MS, ACTIVE_MS = 40, 8

    def _poll(self):
        pending_move = None
        try:
            while True:
                ev = self.q.get_nowait()
                if ev[0] == "move":
                    pending_move = ev  # сливаем движения — рисуем только последнее
                    continue
                if pending_move:
                    self._safe(self._on_move, *pending_move[1:])
                    pending_move = None
                handler = getattr(self, "_on_" + ev[0], None)
                if handler:
                    self._safe(handler, *ev[1:])
        except queue.Empty:
            pass
        if pending_move:
            self._safe(self._on_move, *pending_move[1:])
        self.root.after(self.ACTIVE_MS if self.hook.selecting else self.IDLE_MS, self._poll)

    @staticmethod
    def _safe(fn, *args):
        try:
            fn(*args)
        except Exception:
            log.exception("handler %s failed", getattr(fn, "__name__", fn))

    # ------------------------------------------------------------ выделение
    def _on_start(self, x, y):
        mon = self.sct.monitors[0]  # весь виртуальный экран (все мониторы)
        try:
            self.shot = self.sct.grab(mon)  # снимаем ДО показа затемнения
        except Exception:
            log.exception("screen grab failed")
            self.shot = None
        self.sel_start = (x, y)
        self.overlay.show(mon["left"], mon["top"], mon["width"], mon["height"], x, y)

    def _on_move(self, x, y):
        self.overlay.update(x, y)

    def _on_end(self, x, y):
        from capture import crop_shot
        from ui import ResultPopup

        self.overlay.hide()
        x0, y0 = self.sel_start
        l, r = sorted((x0, x))
        t, b = sorted((y0, y))
        shot, self.shot = self.shot, None
        if shot is None or r - l < 8 or b - t < 8:
            return  # слишком маленькая рамка = отмена
        if self.popup and self.popup.alive:
            self.popup.close()
        popup = self.popup = ResultPopup(self, (l, t, r, b))
        self._submit(popup, lambda: crop_shot(shot, (l, t, r, b)))

    def save_popup_pos(self, x, y):
        from config import save_setting
        self.popup_pos = (x, y)
        save_setting("popup_pos", [x, y])

    def _on_click(self, x, y):
        p = self.popup
        if p is not None and p.alive and not p.contains(x, y):
            p.close()

    def _submit(self, popup, get_image):
        from models import Result

        def job():
            try:
                if not popup.alive:
                    return
                res = self.processor.run(get_image())
                if (self.cfg.get("record_mistakes", True) and res.checked and res.source
                        and not popup.recorded):
                    self.db.record(res)
                    popup.recorded = True
            except Exception as e:
                log.exception("processing failed")
                res = Result(warnings=[f"Ошибка: {e}"])
            self.q.put(("result", popup, res))

        self.pool.submit(job)

    def _on_result(self, popup, res):
        if popup.alive:
            popup.show_result(res)
        if self.mistakes_win and self.mistakes_win.alive:
            self.mistakes_win.refresh()

    # ------------------------------------------------------------ трей
    def _on_tray(self, action):
        if action == "mistakes":
            from ui import MistakesWindow
            if self.mistakes_win and self.mistakes_win.alive:
                self.mistakes_win.show()
            else:
                self.mistakes_win = MistakesWindow(self)
        elif action == "toggle":
            self.enabled = not self.enabled
            if self.tray:
                self.tray.update_menu()
        elif action == "reset_pos":
            from config import save_setting
            self.popup_pos = None
            save_setting("popup_pos", None)
        elif action == "folder":
            os.startfile(APP_DIR)
        elif action == "quit":
            self.quit()

    def quit(self):
        log.info("quit")
        try:
            self.hook.stop()
        except Exception:
            pass
        if self.tray:
            try:
                self.tray.stop()
            except Exception:
                pass
        self.pool.shutdown(wait=False, cancel_futures=True)
        self.db.close()
        self.root.destroy()


# ---------------------------------------------------------------- diag
def _sample_image(text):
    from PIL import Image, ImageDraw, ImageFont
    try:
        f = ImageFont.truetype("arial.ttf", 30)
    except Exception:
        f = ImageFont.load_default()
    img = Image.new("RGB", (1100, 70 * (text.count("\n") + 1) + 20), "white")
    ImageDraw.Draw(img).multiline_text((20, 20), text, font=f, fill="black", spacing=20)
    return img


def diag(cfg):
    from ocr import WindowsOcr
    from processor import Processor

    print("=== SmartTranslator: диагностика ===")
    print("Папка:", APP_DIR)
    print("Движок:", cfg["engine"])
    o = WindowsOcr(cfg["ocr_upscale"])
    try:
        o.init()
        print("OCR-языки Windows:", ", ".join(o.langs))
        print("Используемые OCR-движки:", ", ".join(o.engines))
        if "ru" not in o.engines:
            print("!! Нет русского OCR — запусти install_ocr_languages.bat")
    except Exception as e:
        print("!! OCR недоступен:", e)

    p = Processor(cfg, ocr=o)
    for sample in ("I has a apple and she go to school yesterday.",
                   "Я хочу пить, потомучто на улице очень жарко."):
        print("\n--- образец:", sample)
        res = p.run(_sample_image(sample)) if o.ready else p.process_text(sample)
        print("Распознано:", res.source)
        print(f"Язык: {res.lang} -> {res.target}")
        print("Перевод:", res.translation)
        for m in res.mistakes:
            print(f"  ✗ {m.wrong!r} -> {m.correct!r} [{m.category}] {m.explanation}")
        for w in res.warnings:
            print("  ⚠", w)

    print("\n--- словарь (одно слово): meticulous")
    from services import word_details
    info = word_details("meticulous", "en", "ru")
    print("Синонимы:", ", ".join(info["synonyms"]) or "—")
    print("Значение:", info["meaning"] or "—")
    print("\nБаза ошибок:", os.path.join(APP_DIR, cfg["db_file"]))
    print("Готово.")


def main():
    from capture import set_dpi_aware

    set_dpi_aware()  # строго до создания окон
    cfg = load_config()
    if "--diag" in sys.argv:
        diag(cfg)
        return

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateMutexW.restype = ctypes.c_void_p
    _mutex = k32.CreateMutexW(None, False, "Local\\SmartTranslator_single_instance")  # noqa: F841
    if ctypes.get_last_error() == 183:  # ERROR_ALREADY_EXISTS
        ctypes.windll.user32.MessageBoxW(None, "SmartTranslator уже запущен (иконка в трее).",
                                         "SmartTranslator", 0x40)
        return
    try:
        App(cfg).run()
    except Exception:
        log.exception("fatal")
        ctypes.windll.user32.MessageBoxW(None, f"Ошибка запуска. Подробности в\n{LOG_PATH}",
                                         "SmartTranslator", 0x10)


if __name__ == "__main__":
    main()
