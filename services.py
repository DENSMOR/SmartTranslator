"""Сетевые сервисы: перевод, проверка грамматики (LanguageTool), Claude API."""
import json
import logging
import re

import requests

from models import Mistake
from textutil import chunk_text

log = logging.getLogger(__name__)

UA = {"User-Agent": "Mozilla/5.0 SmartTranslator/1.0"}

LT_CATEGORY_RU = {
    "TYPOS": "Орфография",
    "GRAMMAR": "Грамматика",
    "PUNCTUATION": "Пунктуация",
    "CASING": "Заглавные буквы",
    "CONFUSED_WORDS": "Выбор слова",
    "COLLOCATIONS": "Сочетаемость слов",
    "NONSTANDARD_PHRASES": "Выбор слова",
    "FALSE_FRIENDS": "Ложные друзья переводчика",
    "STYLE": "Стиль",
    "REDUNDANCY": "Избыточность",
    "REPETITIONS": "Повторы",
    "REPETITIONS_STYLE": "Повторы",
    "SEMANTICS": "Смысл",
    "COMPOUNDING": "Слитно/раздельно",
    "TYPOGRAPHY": "Типографика",
    "MISC": "Прочее",
    "PLAIN_ENGLISH": "Стиль",
    "GENDER_NEUTRALITY": "Стиль",
}


def friendly_error(e: Exception) -> str:
    if isinstance(e, (requests.ConnectionError, requests.Timeout)):
        return "нет соединения с интернетом (или сервис не отвечает)"
    if isinstance(e, requests.HTTPError) and e.response is not None:
        if e.response.status_code == 429:
            return "слишком много запросов, подожди минуту"
        return f"сервер ответил {e.response.status_code}"
    return str(e)[:200]


# ---------------------------------------------------------------- перевод (Google, без ключа)
def google_translate(text: str, src: str, dst: str, timeout: float = 15) -> str:
    out = []
    for chunk in chunk_text(text, 1500):
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": src, "tl": dst, "dt": "t", "q": chunk},
            headers=UA, timeout=timeout,
        )
        r.raise_for_status()
        data = r.json()
        out.append("".join(seg[0] for seg in (data[0] or []) if seg and seg[0]))
    return "\n".join(out)


# ---------------------------------------------------------------- словарь (одно слово)
_WORD_CACHE = {}


def _brief(text: str, limit: int = 110) -> str:
    """Одна короткая фраза: без переносов, с обрезкой по границе слова."""
    text = re.sub(r"\s+", " ", (text or "")).strip().rstrip(".")
    if len(text) > limit:
        cut = text[:limit].rsplit(" ", 1)[0].rstrip(",;:—-")
        text = cut + "…"
    return text


def _dict_terms(data):
    """Google-словарь: [[часть речи, [переводы...], ...], ...] -> переводы по частоте."""
    for block in data:
        if not isinstance(block, list):
            continue
        groups = [g for g in block if isinstance(g, list) and len(g) > 1
                  and isinstance(g[1], list) and g[1] and isinstance(g[1][0], str)]
        if groups:
            return groups
    return []


def _definition(data):
    """Первое толкование из блока `md`: [[часть речи, [[текст, id], ...]], ...]."""
    for block in data:
        if not isinstance(block, list):
            continue
        for g in block:
            if (isinstance(g, list) and len(g) >= 2 and isinstance(g[0], str)
                    and isinstance(g[1], list) and g[1] and isinstance(g[1][0], list)
                    and g[1][0] and isinstance(g[1][0][0], str)):
                return g[1][0][0]
    return ""


def word_details(word: str, src: str, dst: str, timeout: float = 15) -> dict:
    """Синонимы (другие значения) и очень краткое толкование для одного слова.

    Всё лучшее из словарного ответа Google; при любой проблеме — пустой результат,
    чтобы не мешать основному переводу.
    """
    key = (word.strip().casefold(), src, dst)
    if key in _WORD_CACHE:
        return _WORD_CACHE[key]
    timeout = min(timeout, 8)  # словарь не должен задерживать панель
    out = {"synonyms": [], "meaning": ""}
    try:
        r = requests.get(
            "https://translate.googleapis.com/translate_a/single",
            params={"client": "gtx", "sl": src, "tl": dst, "dt": ["t", "bd", "md"], "q": word},
            headers=UA, timeout=timeout,
        )
        r.raise_for_status()
        data = r.json()
        try:
            main = (data[0] or [])[0][0] or ""
        except (IndexError, TypeError):
            main = ""

        seen = {main.strip().casefold()}
        for g in _dict_terms(data):
            for term in g[1]:
                t = re.sub(r"\s+", " ", str(term)).strip()
                low = t.casefold()
                if (not t or low in seen or len(t) > 28
                        or not re.search(r"[A-Za-zА-Яа-яЁё]", t)):
                    continue
                seen.add(low)
                out["synonyms"].append(t)
                if len(out["synonyms"]) >= 5:
                    break
            if len(out["synonyms"]) >= 5:
                break

        meaning = _brief(_definition(data))
        if meaning and src == "en" and dst == "ru":
            try:
                tr = _brief(google_translate(meaning, "en", "ru", timeout))
                meaning = tr or meaning
            except Exception as e:
                log.info("definition translate failed: %r", e)
        out["meaning"] = meaning
    except Exception as e:
        log.info("word details failed for %r: %r", word, e)
    _WORD_CACHE[key] = out
    return out


# ---------------------------------------------------------------- грамматика (LanguageTool)
def lt_check(text: str, lang: str, cfg: dict):
    language = cfg.get("en_variant", "en-US") if lang == "en" else "ru-RU"
    payload = {"text": text, "language": language}
    if lang == "en":
        payload["motherTongue"] = "ru"  # включает проверки "ложных друзей" для русскоязычных
    r = requests.post(cfg["languagetool_url"], data=payload, headers=UA,
                      timeout=cfg.get("request_timeout", 15))
    r.raise_for_status()
    ignore_rules = set(cfg.get("ignore_rules", []))
    ignore_cats = set(cfg.get("ignore_categories", []))
    out = []
    for m in r.json().get("matches", []):
        rule = m.get("rule", {}) or {}
        cat = rule.get("category", {}) or {}
        rid, cid = rule.get("id", ""), cat.get("id", "")
        if rid in ignore_rules or cid in ignore_cats:
            continue
        off, ln = int(m.get("offset", 0)), int(m.get("length", 0))
        reps = [x.get("value", "") for x in (m.get("replacements") or [])][:4]
        out.append(Mistake(
            wrong=text[off:off + ln],
            correct=reps[0] if reps else "",
            alternatives=reps[1:],
            explanation=m.get("message", "") or rule.get("description", ""),
            category=LT_CATEGORY_RU.get(cid, cat.get("name", "")),
            rule_id=rid,
            offset=off,
            length=ln,
        ))
    return out


def translate_explanations(mistakes, timeout: float = 15):
    """Переводит объяснения LanguageTool (англ.) на русский одним запросом."""
    msgs = [m.explanation.replace("\n", " ") for m in mistakes]
    if not msgs:
        return
    tr = google_translate("\n".join(msgs), "en", "ru", timeout).split("\n")
    if len(tr) != len(msgs):
        return
    for m, ru in zip(mistakes, tr):
        if ru.strip():
            m.explanation_orig = m.explanation
            m.explanation = ru.strip()


# ---------------------------------------------------------------- Claude API (опционально)
CLAUDE_SYSTEM = """Ты — переводчик и преподаватель английского и русского языков, помогаешь ученику \
(родной язык — русский) готовиться к IELTS Academic.
Тебе дают текст, распознанный OCR с экрана. В нём бывают артефакты распознавания \
(лишние символы, склеенные или разорванные строки) — не считай их ошибками автора.

Задачи:
1. Переведи текст на {target_name} язык — естественно, без пояснений.
2. Найди реальные ошибки в ИСХОДНОМ тексте: орфография, грамматика, построение предложения, \
порядок слов, артикли, времена, согласование, выбор слова, пунктуация. Не придирайся к стилю, если он корректен.

Для каждой ошибки:
- "wrong": точный фрагмент из исходного текста, дословно;
- "correct": исправленный фрагмент;
- "explanation": по-русски, 1–3 предложения — какое правило нарушено и почему правильно именно так;
- "category": одна из: Орфография, Грамматика, Порядок слов, Артикли, Времена, Согласование, \
Выбор слова, Пунктуация, Построение предложения;
- "rule": короткий английский идентификатор правила в snake_case (например subject_verb_agreement).

Ответь ТОЛЬКО JSON-объектом без markdown:
{{"translation": "...", "mistakes": [{{"wrong": "...", "correct": "...", "explanation": "...", \
"category": "...", "rule": "..."}}]}}"""


def _parse_json(text: str) -> dict:
    text = text.strip()
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text)
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        a, b = text.find("{"), text.rfind("}")
        if a >= 0 and b > a:
            return json.loads(text[a:b + 1])
        raise


def claude_process(text: str, lang: str, target: str, cfg: dict):
    target_name = "английский" if target == "en" else "русский"
    src_name = "русский" if lang == "ru" else "английский"
    body = {
        "model": cfg.get("claude_model", "claude-haiku-5-5"),
        "max_tokens": 4000,
        "system": CLAUDE_SYSTEM.format(target_name=target_name),
        "messages": [{"role": "user", "content": f"Исходный язык: {src_name}.\nТекст:\n<<<\n{text}\n>>>"}],
    }
    r = requests.post(
        "https://api.anthropic.com/v1/messages",
        headers={"x-api-key": cfg["anthropic_api_key"], "anthropic-version": "2023-06-01",
                 "content-type": "application/json"},
        json=body, timeout=max(60, cfg.get("request_timeout", 15)),
    )
    if r.status_code != 200:
        raise RuntimeError(f"Claude API {r.status_code}: {r.text[:200]}")
    content = "".join(b.get("text", "") for b in r.json().get("content", []) if b.get("type") == "text")
    data = _parse_json(content)

    mistakes, pos = [], 0
    for item in data.get("mistakes", []) or []:
        wrong = str(item.get("wrong", "")).strip()
        off = text.find(wrong, pos) if wrong else -1
        if off < 0 and wrong:
            off = text.find(wrong)
        if off >= 0:
            pos = off + len(wrong)
        mistakes.append(Mistake(
            wrong=wrong,
            correct=str(item.get("correct", "")).strip(),
            explanation=str(item.get("explanation", "")).strip(),
            category=str(item.get("category", "")).strip(),
            rule_id=str(item.get("rule", "")).strip() or "claude",
            offset=off if off >= 0 else None,
            length=len(wrong),
        ))
    return str(data.get("translation", "")).strip(), mistakes
