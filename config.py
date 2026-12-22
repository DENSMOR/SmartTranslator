"""Загрузка настроек из config.json (создаётся автоматически рядом с программой)."""
import json
import logging
import os

APP_DIR = os.path.dirname(os.path.abspath(__file__))
CONFIG_PATH = os.path.join(APP_DIR, "config.json")

log = logging.getLogger(__name__)

DEFAULTS = {
    # "free"  — Google Translate + LanguageTool (бесплатно, без ключей)
    # "claude" — Claude API: лучше перевод и подробные объяснения "почему" (нужен API-ключ)
    "engine": "free",
    "anthropic_api_key": "",
    "claude_model": "claude-haiku-5-5",
    # 1 = Mouse 4 (XButton1, "назад"), 2 = Mouse 5 (XButton2, "вперёд")
    "trigger_xbutton": 2,
    # en-US или en-GB (для IELTS подойдут оба, главное — единообразие)
    "en_variant": "en-US",
    # переводить объяснения LanguageTool для английского текста на русский
    "explain_in_russian": True,
    # для одного слова показывать синонимы и очень краткое значение (Google-словарь)
    "word_details": True,
    # сохранять найденные ошибки в базу
    "record_mistakes": True,
    "languagetool_url": "https://api.languagetool.org/v2/check",
    "ignore_categories": ["TYPOGRAPHY"],
    "ignore_rules": [
        "WHITESPACE_RULE",
        "COMMA_PARENTHESIS_WHITESPACE",
        "DOUBLE_PUNCTUATION",
        "EN_QUOTES",
        "DASH_RULE",
        "UPPERCASE_SENTENCE_START",
        "PUNCTUATION_PARAGRAPH_END",
    ],
    "ocr_upscale": 2.0,
    # панель перевода: ширина и минимальная высота (px при масштабе 100%)
    "popup_width": 440,
    "popup_min_height": 130,
    # позиция панели [x, y]; null = справа сверху. Запоминается, когда перетаскиваешь панель.
    "popup_pos": None,
    "font_family": "Segoe UI",
    "font_size": 11,
    "db_file": "mistakes.db",
    "request_timeout": 15,
}


def load_config() -> dict:
    cfg = dict(DEFAULTS)
    if os.path.exists(CONFIG_PATH):
        try:
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                cfg.update(json.load(f))
        except Exception:
            log.exception("config.json повреждён — использую настройки по умолчанию")
    # дописываем новые ключи, чтобы файл всегда был полным
    try:
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    except Exception:
        log.exception("Не удалось записать config.json")
    if not cfg.get("anthropic_api_key"):
        cfg["anthropic_api_key"] = os.environ.get("ANTHROPIC_API_KEY", "")
    return cfg


def save_setting(key, value):
    """Меняет один ключ в config.json, не трогая остальное."""
    try:
        data = {}
        if os.path.exists(CONFIG_PATH):
            with open(CONFIG_PATH, "r", encoding="utf-8") as f:
                data = json.load(f)
        data[key] = value
        with open(CONFIG_PATH, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    except Exception:
        log.exception("Не удалось сохранить %s в config.json", key)
