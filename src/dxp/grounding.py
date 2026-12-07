import re
from collections import Counter
from collections.abc import Callable
from datetime import date
from difflib import SequenceMatcher

from dxp.pipeline import Extractor
from dxp.schema import Ato
from dxp.text import fold

MONTHS = (
    "janeiro",
    "fevereiro",
    "marco",
    "abril",
    "maio",
    "junho",
    "julho",
    "agosto",
    "setembro",
    "outubro",
    "novembro",
    "dezembro",
)
MONEY = re.compile(r"\d[\d.,]*\d|\d")
DECIMALS = re.compile(r"[.,](\d{1,2})$")
LINE_BREAK_HYPHEN = re.compile(r"(?<=\w)-\s+(?=\w)")
EDGES = " .,;:-–"
NAME_SIMILARITY = 0.85
CENT = 0.005
ANCHORED = "nome ancorado no texto"


def date_in_text(day: date, text: str) -> bool:
    d, m, y = day.day, day.month, day.year
    patterns = (
        rf"\b0?{d}\s*[/ ]\s*0?{m}\s*[/ ]\s*(?:{y}|{y % 100:02d})\b",
        rf"\b0?{d}\s*o?\s+(?:de\s+)?{MONTHS[m - 1]}\s+(?:de\s+)?{y}\b",
    )
    folded = fold(text)
    return any(re.search(pattern, folded) for pattern in patterns)


def money_readings(token: str) -> set[float]:
    digits = re.sub(r"\D", "", token)
    readings = {float(digits)}
    decimals = DECIMALS.search(token)
    if decimals:
        cents = len(decimals[1])
        readings.add(float(f"{digits[:-cents]}.{digits[-cents:]}"))
    return readings


def value_in_text(value: float, text: str) -> bool:
    return any(
        abs(reading - value) < CENT for token in MONEY.findall(text) for reading in money_readings(token)
    )


def anchor(value: str, text: str, similarity: float = NAME_SIMILARITY) -> str:
    target = fold(value)
    if target in fold(text):
        return value
    words = LINE_BREAK_HYPHEN.sub("", text).split()
    size = len(value.split())
    best, best_ratio = value, similarity
    for length in range(max(1, size - 1), size + 2):
        for start in range(len(words) - length + 1):
            candidate = " ".join(words[start : start + length])
            matcher = SequenceMatcher(None, fold(candidate), target)
            if matcher.real_quick_ratio() < best_ratio or matcher.quick_ratio() < best_ratio:
                continue
            ratio = matcher.ratio()
            if ratio >= best_ratio:
                best, best_ratio = candidate.strip(EDGES), ratio
    return best


CHECKS: dict[str, tuple[str, Callable[[object, str], bool]]] = {
    "valor": ("valor fora do texto", value_in_text),
    "data_assinatura": ("data fora do texto", date_in_text),
}


class GroundedExtractor:
    def __init__(self, primary: Extractor, fallback: Callable[[str], Ato]) -> None:
        self.primary = primary
        self.fallback = fallback
        self.changes: Counter = Counter()

    def __call__(self, text: str) -> Ato:
        ato = self.primary(text)
        updates = {}
        if ato.contratada_nome:
            anchored = anchor(ato.contratada_nome, text)
            if anchored != ato.contratada_nome:
                updates["contratada_nome"] = anchored
                self.changes[ANCHORED] += 1
        backup = None
        for field, (label, check) in CHECKS.items():
            value = getattr(ato, field)
            if value is None or check(value, text):
                continue
            backup = backup or self.fallback(text)
            alternative = getattr(backup, field)
            updates[field] = alternative if alternative is not None and check(alternative, text) else None
            self.changes[label] += 1
        return ato.model_copy(update=updates)

    def usage(self) -> dict:
        usage = self.primary.usage()
        return {**usage, "ajustes": dict(self.changes)} if self.changes else usage
