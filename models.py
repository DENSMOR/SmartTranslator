from dataclasses import dataclass, field
from typing import List, Optional


@dataclass
class Mistake:
    wrong: str                      # как было
    correct: str                    # как правильно
    explanation: str                # почему (на русском, если возможно)
    explanation_orig: str = ""      # исходное объяснение (англ.), если переводили
    category: str = ""              # Орфография / Грамматика / ...
    rule_id: str = ""
    offset: Optional[int] = None    # позиция в исходном тексте
    length: int = 0
    alternatives: List[str] = field(default_factory=list)
    context: str = ""


@dataclass
class Result:
    source: str = ""
    lang: str = "en"        # язык исходного текста
    target: str = "ru"      # язык перевода
    translation: str = ""
    synonyms: List[str] = field(default_factory=list)  # для одного слова: другие значения
    meaning: str = ""                                  # для одного слова: краткое значение
    mistakes: List[Mistake] = field(default_factory=list)
    translated: bool = False
    checked: bool = False
    engine: str = "free"
    warnings: List[str] = field(default_factory=list)
