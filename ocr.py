"""Распознавание текста встроенным в Windows 10/11 OCR (Windows.Media.Ocr).

Работает офлайн и быстро. Для кириллицы нужен языковой пакет OCR ru-RU
(ставится через install_ocr_languages.bat).

Что делается для качества:
  1. оттенки серого + автоконтраст;
  2. светлый текст на тёмном фоне инвертируется (Windows OCR заметно хуже читает тёмные темы);
  3. поля вокруг картинки (текст у самого края часто теряется);
  4. масштаб подбирается так, чтобы высота строки была ~TARGET_LINE_H px;
  5. распознаётся не один вариант картинки, а несколько — обычный, чётко
     бинаризованный и с компенсацией наклона курсива. Из них выбирается самый
     полный и согласованный результат (курсив и тонкие штрихи перестают
     рассыпаться);
  6. язык выбирается по письменности и согласованности вариантов. Раньше
     английский текст мог «уехать» в русский движок и вернуться смесью
     кириллицы и латиницы — теперь это отлавливается.
"""
import asyncio
import logging
import math
import re
from difflib import SequenceMatcher

from PIL import Image, ImageFilter, ImageOps, ImageStat

from textutil import join_line

log = logging.getLogger(__name__)

RU_OCR_HINT = ("Русский OCR не установлен в Windows — кириллица не распознаётся. "
               "Запусти install_ocr_languages.bat (нужны права администратора).")

TARGET_LINE_H = 38      # оптимальная высота строки для Windows OCR, px
GOOD_LINE_H = (24, 64)  # в этом диапазоне второй проход не нужен
SHEAR_DEG = 10.0        # наклон курсива, который компенсируем
FULL_VARIANTS_PX = 1_200_000   # до стольких пикселей — три варианта картинки
TWO_VARIANTS_PX = 4_000_000    # до стольких — два, дальше только базовый

_ALNUM = re.compile(r"\w", re.UNICODE)
_CYR = re.compile(r"[А-Яа-яЁё]")
_LAT = re.compile(r"[A-Za-z]")
_WORD = re.compile(r"\w+", re.UNICODE)
_CLEAN = re.compile(r"[^\w]+", re.UNICODE)


class OcrUnavailable(Exception):
    pass


class WindowsOcr:
    def __init__(self, upscale: float = 2.0):
        self.upscale = upscale
        self.ready = False
        self.engines = {}
        self.langs = []
        self.max_dim = 10000

    def init(self):
        if self.ready:
            return
        try:
            from winrt.windows.globalization import Language
            from winrt.windows.media.ocr import OcrEngine
        except Exception as e:
            raise OcrUnavailable(f"Не удалось загрузить Windows OCR (пакеты winrt): {e}. "
                                 f"Запусти install.bat ещё раз.")
        self.langs = [lang.language_tag for lang in OcrEngine.available_recognizer_languages]
        for prefix in ("ru", "en"):
            tag = next((t for t in self.langs if t.lower().split("-")[0] == prefix), None)
            if tag:
                eng = OcrEngine.try_create_from_language(Language(tag))
                if eng is not None:
                    self.engines[prefix] = eng
        if not self.engines:
            eng = OcrEngine.try_create_from_user_profile_languages()
            if eng is None:
                raise OcrUnavailable("В Windows не установлен ни один язык OCR. "
                                     "Запусти install_ocr_languages.bat.")
            self.engines["profile"] = eng
        try:
            self.max_dim = int(OcrEngine.max_image_dimension)
        except Exception:
            pass
        self.ready = True
        log.info("OCR languages: %s, engines: %s", self.langs, list(self.engines))

    # ------------------------------------------------------------------ публичное
    def recognize(self, img: Image.Image):
        """-> (text, warnings)"""
        self.init()
        warnings = [] if "ru" in self.engines else [RU_OCR_HINT]
        base = preprocess(img)
        scale, probe_tag, probe_text = self._choose_scale(base)
        names = self._variant_names(base, scale)
        variants = self._make_variants(base, names)

        cache = {}
        if "gray" in variants:
            cache[(probe_tag, "gray")] = probe_text

        def get(tag, name):
            key = (tag, name)
            if key not in cache:
                cache[key] = self._pass(self.engines[tag], variants[name], scale,
                                        sharpen=(name != "bin"))[0]
            return cache[key]

        ru = "ru" if "ru" in self.engines else None
        en = "en" if "en" in self.engines else None
        if ru and en:
            cyr, _ = _script_ratios(get(ru, "gray"))
            if cyr >= 0.70:
                chosen = ru
            elif cyr <= 0.35:
                chosen = en
            elif len(names) >= 2:
                ru_c = _consistency([get(ru, n) for n in names])
                en_c = _consistency([get(en, n) for n in names])
                chosen = ru if ru_c >= en_c else en
                log.debug("OCR language: cyr=%.2f consistency ru=%.2f en=%.2f -> %s",
                          cyr, ru_c, en_c, chosen)
            else:
                chosen = ru if cyr >= 0.5 else en
        else:
            chosen = ru or en or "profile"

        texts = [get(chosen, n) for n in names]
        if not any(t.strip() for t in texts):
            bigger = self._clamp_scale(base, scale * 1.8)
            if bigger > scale * 1.2:
                extra = self._pass(self.engines[chosen], base, bigger)[0]
                if extra.strip():
                    texts.append(extra)
        text = _pick_best(texts)
        log.debug("OCR: scale=%.2f variants=%s engine=%s chars=%d",
                  scale, ",".join(names), chosen, len(text))
        return text, warnings

    # ------------------------------------------------------------------ внутреннее
    def _choose_scale(self, base: Image.Image):
        """Подбирает масштаб под высоту строки. -> (scale, tag движка, пробный текст)"""
        tag = "ru" if "ru" in self.engines else ("en" if "en" in self.engines else "profile")
        engine = self.engines[tag]
        s = self._clamp_scale(base, self.upscale)
        text, line_h = self._pass(engine, base, s)
        scale, best = s, text

        if not text.strip():
            s2 = self._clamp_scale(base, s * 1.8)
            if s2 > s * 1.2:
                text2, _ = self._pass(engine, base, s2)
                if text2.strip():
                    scale, best = s2, text2
            return scale, tag, best

        if line_h and not (GOOD_LINE_H[0] <= line_h * s <= GOOD_LINE_H[1]):
            s2 = self._clamp_scale(base, TARGET_LINE_H / line_h)
            if abs(s2 - s) / s > 0.25:
                text2, _ = self._pass(engine, base, s2)
                if _score(text2) >= 0.85 * _score(text):
                    log.debug("OCR rescale %.2f -> %.2f", s, s2)
                    scale, best = s2, text2
        return scale, tag, best

    def _variant_names(self, base: Image.Image, scale: float):
        px = base.size[0] * base.size[1] * scale * scale
        if px <= FULL_VARIANTS_PX:
            return ("gray", "bin", "shear")
        if px <= TWO_VARIANTS_PX:
            return ("gray", "bin")
        return ("gray",)

    @staticmethod
    def _make_variants(base: Image.Image, names):
        variants = {"gray": base}
        if "bin" in names:
            variants["bin"] = _binarize(base)
        if "shear" in names:
            variants["shear"] = _shear(base, SHEAR_DEG)
        return variants

    def _clamp_scale(self, img, s):
        return max(0.6, min(s, 6.0, (self.max_dim - 1) / max(img.size)))

    def _pass(self, engine, base: Image.Image, scale: float, sharpen: bool = True):
        """-> (text, медианная высота строки в пикселях ИСХОДНОЙ картинки)"""
        img = base
        if abs(scale - 1.0) > 0.01:
            w, h = base.size
            img = base.resize((max(1, round(w * scale)), max(1, round(h * scale))), Image.LANCZOS)
            if sharpen and scale > 1.5:
                img = img.filter(ImageFilter.UnsharpMask(radius=1, percent=60, threshold=2))
        result = self._recognize(engine, img)
        text, med_h = lines_to_text(result)
        return text, (med_h / scale if med_h else 0)

    @staticmethod
    def _recognize(engine, img: Image.Image):
        from winrt.windows.graphics.imaging import BitmapPixelFormat, SoftwareBitmap
        from winrt.windows.storage.streams import DataWriter

        data = img.convert("RGBA").tobytes("raw", "BGRA")
        writer = DataWriter()
        try:
            writer.write_bytes(data)
        except TypeError:
            writer.write_bytes(list(data))
        bitmap = SoftwareBitmap.create_copy_from_buffer(
            writer.detach_buffer(), BitmapPixelFormat.BGRA8, img.width, img.height)

        async def _go():
            return await engine.recognize_async(bitmap)

        return asyncio.run(_go())


# ---------------------------------------------------------------------- утилиты
def _score(text: str) -> int:
    return len(_ALNUM.findall(text))


def _script_ratios(text: str):
    letters = sum(1 for c in text if c.isalpha())
    if not letters:
        return 0.0, 0.0
    return len(_CYR.findall(text)) / letters, len(_LAT.findall(text)) / letters


def _clean(text: str, limit: int = 6000) -> str:
    return _CLEAN.sub(" ", text.lower()).strip()[:limit]


def _similarity(a: str, b: str) -> float:
    a, b = _clean(a), _clean(b)
    if not a or not b:
        return 0.0
    return SequenceMatcher(None, a, b).ratio()


def _consistency(texts) -> float:
    pairs = [_similarity(texts[i], texts[j])
             for i in range(len(texts)) for j in range(i + 1, len(texts))]
    return sum(pairs) / len(pairs) if pairs else 0.0


def _pick_best(texts):
    """Самый полный вариант из согласованных между собой.

    Курсив/тонкие штрихи по-разному теряют слова на разных вариантах картинки.
    Берём вариант, самый похожий на остальные (медоид), но если другой почти так
    же согласован, а слов в нём больше и символов не меньше — предпочитаем его.
    """
    texts = [t for t in texts if t and t.strip()]
    if not texts:
        return ""
    if len(texts) == 1:
        return texts[0]
    mean = [sum(_similarity(t, o) for j, o in enumerate(texts) if j != i) / (len(texts) - 1)
            for i, t in enumerate(texts)]
    best = max(range(len(texts)), key=lambda i: mean[i])
    for i in range(len(texts)):
        if (mean[i] >= mean[best] - 0.05
                and len(_WORD.findall(texts[i])) > len(_WORD.findall(texts[best]))
                and _score(texts[i]) >= _score(texts[best])):
            best = i
    return texts[best]


def _otsu(hist) -> int:
    total = sum(hist)
    sum_all = sum(i * h for i, h in enumerate(hist))
    sum_b = w_b = 0
    best, threshold = -1, 128
    for i, h in enumerate(hist):
        w_b += h
        if not w_b:
            continue
        w_f = total - w_b
        if not w_f:
            break
        sum_b += i * h
        between = w_b * w_f * (sum_b / w_b - (sum_all - sum_b) / w_f) ** 2
        if between > best:
            best, threshold = between, i
    return threshold


def _binarize(g: Image.Image) -> Image.Image:
    """Чёткое ч/б: убирает слабый контраст и цветные края антиалиасинга."""
    hist = g.histogram()
    lo = next((i for i, h in enumerate(hist) if h), 0)
    hi = next((i for i in range(255, -1, -1) if hist[i]), 255)
    if hi - lo < 24:            # пустая/почти однотонная картинка
        return g
    threshold = _otsu(hist)
    return g.point(lambda p: 255 if p > threshold else 0)


def _shear(img: Image.Image, deg: float) -> Image.Image:
    """Компенсирует наклон курсива (верх букв сдвинут вправо)."""
    w, h = img.size
    if not deg or h < 4:
        return img
    k = math.tan(math.radians(deg))
    bg = max(range(256), key=img.histogram().__getitem__)
    return img.transform((w, h), Image.AFFINE,
                         (1, -k, k * h / 2, 0, 1, 0),
                         resample=Image.BICUBIC, fillcolor=bg)


def preprocess(img: Image.Image) -> Image.Image:
    g = img.convert("L")
    if ImageStat.Stat(g).mean[0] < 110:      # тёмная тема -> тёмный текст на светлом
        g = ImageOps.invert(g)
    g = ImageOps.autocontrast(g, cutoff=1)
    hist = g.histogram()
    bg = max(range(256), key=hist.__getitem__)  # самый частый тон = фон
    pad = max(16, min(g.size) // 6)
    return ImageOps.expand(g, border=pad, fill=bg)


def lines_to_text(result):
    """Склеивает строки OCR в абзацы. -> (text, медианная высота строки)"""
    items = []
    for line in result.lines:
        words = list(line.words)
        if words:
            top = min(w.bounding_rect.y for w in words)
            bottom = max(w.bounding_rect.y + w.bounding_rect.height for w in words)
        else:
            top = bottom = None
        items.append((line.text.strip(), top, bottom))

    heights = sorted(b - t for _, t, b in items if t is not None)
    med = heights[len(heights) // 2] if heights else 0

    paragraphs, cur, prev_bottom = [], "", None
    for text, top, bottom in items:
        if not text:
            continue
        new_par = (prev_bottom is not None and top is not None and med > 0
                   and (top - prev_bottom) > 0.8 * med)
        if cur and new_par:
            paragraphs.append(cur)
            cur = text
        else:
            cur = join_line(cur, text)
        if bottom is not None:
            prev_bottom = bottom
    if cur:
        paragraphs.append(cur)
    return "\n".join(paragraphs), med
