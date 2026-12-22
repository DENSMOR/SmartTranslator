"""Иконка в трее: частые ошибки, вкл/выкл, папка, выход."""
import logging

from PIL import Image, ImageDraw, ImageFont

log = logging.getLogger(__name__)


def make_icon() -> Image.Image:
    img = Image.new("RGBA", (64, 64), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rounded_rectangle((2, 2, 62, 62), radius=14, fill=(122, 162, 247, 255))
    try:
        f = ImageFont.truetype("segoeuib.ttf", 30)
    except Exception:
        try:
            f = ImageFont.truetype("arialbd.ttf", 30)
        except Exception:
            f = ImageFont.load_default()
    d.text((32, 33), "Aя", font=f, fill=(27, 29, 35, 255), anchor="mm")
    return img


def start_tray(app):
    try:
        import pystray
    except ImportError:
        log.warning("pystray не установлен — без иконки в трее")
        return None

    def cb(action):
        return lambda icon, item: app.q.put(("tray", action))

    menu = pystray.Menu(
        pystray.MenuItem("Частые ошибки", cb("mistakes"), default=True),
        pystray.MenuItem("Включено (Mouse5 + ПКМ)", cb("toggle"), checked=lambda item: app.enabled),
        pystray.MenuItem("Панель перевода — снова справа", cb("reset_pos")),
        pystray.MenuItem("Открыть папку", cb("folder")),
        pystray.MenuItem("Выход", cb("quit")),
    )
    icon = pystray.Icon("SmartTranslator", make_icon(), "SmartTranslator — Mouse5 + ПКМ", menu)
    icon.run_detached()
    return icon
