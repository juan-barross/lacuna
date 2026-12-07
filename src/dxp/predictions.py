from collections.abc import Iterable
from pathlib import Path

from dxp.files import read_jsonl
from dxp.llm import parse_answer
from dxp.local_model import ADAPTER, BASE_MODEL, LocalAnswer
from dxp.schema import Ato

QWEN_MODEL = f"{BASE_MODEL} + {ADAPTER}"


class MissingPrediction(LookupError):
    pass


def prediction_row(ato_id: str, answer: LocalAnswer) -> dict:
    return {
        "ato_id": ato_id,
        "ato": answer.ato.model_dump(mode="json") if answer.ato else None,
        "resposta": answer.raw_output,
        "segundos": round(answer.seconds, 3),
    }


def reparse_rows(rows: list[dict]) -> list[dict]:
    return [
        {**row, "ato": ato.model_dump(mode="json") if (ato := parse_answer(row["resposta"])) else None}
        for row in rows
    ]


def read_predictions(path: Path) -> dict[str, Ato | None]:
    return {row["ato_id"]: Ato.model_validate(row["ato"]) if row["ato"] else None for row in read_jsonl(path)}


class PredictionsExtractor:
    def __init__(self, by_text: dict[str, Ato | None], model: str = QWEN_MODEL) -> None:
        self.by_text = by_text
        self.model = model
        self.answers: list[Ato | None] = []

    @classmethod
    def from_rows(cls, predictions: dict[str, Ato | None], rows: Iterable[dict]) -> "PredictionsExtractor":
        return cls({row["text"]: predictions[row["ato_id"]] for row in rows if row["ato_id"] in predictions})

    def __call__(self, text: str) -> Ato:
        if text not in self.by_text:
            raise MissingPrediction("trecho sem previsão do Qwen; rode dxp prever numa GPU")
        ato = self.by_text[text]
        self.answers.append(ato)
        return ato or Ato(tipo="outro")

    def usage(self) -> dict:
        if not self.answers:
            return {}
        return {
            "modelo": self.model,
            "chamadas": len(self.answers),
            "erros": sum(ato is None for ato in self.answers),
            "custo_total_usd": 0.0,
        }
