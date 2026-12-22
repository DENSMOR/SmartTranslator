import re

_CYR = re.compile(r"[А-Яа-яЁё]")
_LAT = re.compile(r"[A-Za-z]")
_WORD = re.compile(r"\w+", re.UNICODE)


def detect_lang(text: str) -> str:
    """'ru' если кириллицы не меньше, чем латиницы, иначе 'en'."""
    cyr = len(_CYR.findall(text))
    lat = len(_LAT.findall(text))
    return "ru" if cyr > 0 and cyr >= lat else "en"


def pure_cyrillic_ratio(text: str) -> float:
    """Доля слов, целиком написанных кириллицей (среди слов с буквами)."""
    words = [w for w in _WORD.findall(text) if _CYR.search(w) or _LAT.search(w)]
    if not words:
        return 0.0
    pure = sum(1 for w in words if _CYR.search(w) and not _LAT.search(w))
    return pure / len(words)


def join_line(cur: str, nxt: str) -> str:
    if not cur:
        return nxt
    if cur.endswith("-") and nxt[:1].islower():
        return cur[:-1] + nxt
    return cur + " " + nxt


_ONE_WORD = re.compile(r"^[A-Za-zА-Яа-яЁё][A-Za-zА-Яа-яЁё'’\-]{0,29}$")


def is_single_word(text: str) -> bool:
    """Одно слово (можно с дефисом или апострофом), без пробелов и знаков по краям."""
    word = (text or "").strip().strip(".,;:!?()[]{}«»\"'“”„")
    return bool(_ONE_WORD.match(word))


def clean_text(text: str) -> str:
    lines = [re.sub(r"[ \t]+", " ", ln).strip() for ln in text.splitlines()]
    return "\n".join(ln for ln in lines if ln).strip()


def chunk_text(text: str, limit: int):
    """Режет текст на куски <= limit символов по абзацам, затем по предложениям."""
    chunks, cur = [], ""
    for para in text.split("\n"):
        pieces = [para] if len(para) <= limit else re.split(r"(?<=[.!?…])\s+", para)
        for piece in pieces:
            while len(piece) > limit:  # очень длинное "предложение"
                chunks.append(piece[:limit])
                piece = piece[limit:]
            sep = "\n" if piece is pieces[0] and cur else " "
            if cur and len(cur) + len(sep) + len(piece) > limit:
                chunks.append(cur)
                cur = piece
            else:
                cur = cur + sep + piece if cur else piece
    if cur:
        chunks.append(cur)
    return chunks


def context_snippet(text: str, offset, length: int, radius: int = 40) -> str:
    if offset is None or offset < 0:
        return ""
    a = max(0, offset - radius)
    b = min(len(text), offset + length + radius)
    s = text[a:b].replace("\n", " ")
    return ("…" if a > 0 else "") + s + ("…" if b < len(text) else "")
