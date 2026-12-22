"""Конвейер: картинка -> OCR -> язык -> перевод + проверка ошибок."""
import logging
from concurrent.futures import ThreadPoolExecutor

from models import Result
from ocr import OcrUnavailable, WindowsOcr
from services import (claude_process, friendly_error, google_translate, lt_check,
                      translate_explanations, word_details)
from textutil import clean_text, context_snippet, detect_lang, is_single_word

log = logging.getLogger(__name__)

MAX_CHECK = 15000  # лимит публичного LanguageTool ~20 КБ


class Processor:
    def __init__(self, cfg: dict, ocr=None):
        self.cfg = cfg
        self.ocr = ocr or WindowsOcr(cfg.get("ocr_upscale", 2.0))

    def warmup(self):
        try:
            self.ocr.init()
        except Exception:
            log.exception("OCR warmup failed")

    def run(self, img) -> Result:
        res = Result()
        try:
            text, warns = self.ocr.recognize(img)
        except OcrUnavailable as e:
            res.warnings.append(str(e))
            return res
        res.warnings += warns
        res.source = clean_text(text)
        if not res.source:
            return res
        return self.process_text(res.source, res)

    def process_text(self, text: str, res: Result = None) -> Result:
        res = res or Result(source=text)
        res.lang = detect_lang(text)
        res.target = "en" if res.lang == "ru" else "ru"
        check_text = text[:MAX_CHECK]
        if len(text) > MAX_CHECK:
            res.warnings.append("Текст очень длинный — ошибки проверены только в начале.")

        if self.cfg.get("engine") == "claude":
            if not self.cfg.get("anthropic_api_key"):
                res.warnings.append("engine = claude, но нет anthropic_api_key в config.json — бесплатный режим.")
            else:
                try:
                    res.translation, res.mistakes = claude_process(text, res.lang, res.target, self.cfg)
                    res.translated = res.checked = True
                    res.engine = "claude"
                    self._add_word_details(res)
                    self._add_context(res)
                    return res
                except Exception as e:
                    log.exception("claude failed")
                    res.warnings.append(f"Claude недоступен ({friendly_error(e)}) — бесплатный режим.")

        self._free(res, check_text)
        self._add_context(res)
        return res

    def _free(self, res: Result, check_text: str):
        timeout = self.cfg.get("request_timeout", 15)
        word = self._details_word(res)
        with ThreadPoolExecutor(max_workers=3) as ex:
            ft = ex.submit(google_translate, res.source, res.lang, res.target, timeout)
            fc = ex.submit(lt_check, check_text, res.lang, self.cfg)
            fd = ex.submit(word_details, word, res.lang, res.target, timeout) if word else None
            try:
                res.translation = ft.result()
                res.translated = True
            except Exception as e:
                log.warning("translate failed: %r", e)
                res.warnings.append(f"Перевод не удался: {friendly_error(e)}.")
            try:
                res.mistakes = fc.result()
                res.checked = True
            except Exception as e:
                log.warning("check failed: %r", e)
                res.warnings.append(f"Проверка ошибок не удалась: {friendly_error(e)}.")
            if fd is not None and res.translated:
                self._apply_word_details(res, fd)
        if res.mistakes and res.lang == "en" and self.cfg.get("explain_in_russian", True):
            try:
                translate_explanations(res.mistakes, timeout)
            except Exception as e:
                log.warning("explanations translate failed: %r", e)

    def _details_word(self, res: Result) -> str:
        """Одно слово — и разбор слова включён в настройках? Тогда вернуть это слово."""
        if not self.cfg.get("word_details", True):
            return ""
        word = res.source.strip()
        return word if is_single_word(word) else ""

    def _apply_word_details(self, res: Result, fut):
        try:
            info = fut.result()
            res.synonyms = info["synonyms"]
            res.meaning = info["meaning"]
        except Exception as e:  # разбор слова — необязательная добавка
            log.info("word details failed: %r", e)

    def _add_word_details(self, res: Result):
        word = self._details_word(res)
        if not word or not res.translation:
            return
        try:
            info = word_details(word, res.lang, res.target, self.cfg.get("request_timeout", 15))
            res.synonyms = info["synonyms"]
            res.meaning = info["meaning"]
        except Exception as e:
            log.info("word details failed: %r", e)

    @staticmethod
    def _add_context(res: Result):
        for m in res.mistakes:
            m.context = context_snippet(res.source, m.offset, m.length)
