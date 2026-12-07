from datetime import date

import pytest

from dxp.evaluation import agreement, divergences, precision_recall_f1, same, score, training_queue
from dxp.schema import Ato

GOLD = [
    {
        "text": "A",
        "tipo": "contrato",
        "contratada_nome": "JMP Distribuidora em Geral Ltda",
        "contratada_cnpj": "34.075.739/0001-84",
        "objeto": "Aquisição de gêneros alimentícios para o CAPS",
        "valor": 3306.88,
        "data_assinatura": "2026-07-01",
    },
    {"text": "B", "tipo": "pessoal", "valor": 1591.32},
]


def fake_extractor(text: str) -> Ato:
    if text == "A":
        return Ato(
            tipo="contrato",
            contratada_nome="JMP DISTRIBUIDORA EM GERAL LTDA.",
            contratada_cnpj="34075739000184",
            objeto="aquisição de gêneros alimentícios",
            valor=3306.88,
            numero_contrato="305/2026",
        )
    return Ato(tipo="contrato", valor=1591.30)


@pytest.mark.parametrize(
    ("field", "gold", "pred", "expected"),
    [
        ("valor", 10.0, 10.004, True),
        ("valor", 10.0, 10.01, False),
        ("numero_contrato", "195/2025", "195/2025.", True),
        ("contratada_nome", "Italia Empreendimentos Ltda", "ITALIA EMPREENDIMENTOS", True),
        ("contratada_nome", "Italia Empreendimentos Ltda", "ITALIA", False),
        ("data_assinatura", date(2025, 9, 11), date(2025, 9, 11), True),
        ("data_assinatura", date(2025, 9, 11), date(2025, 9, 12), False),
    ],
)
def test_same(field, gold, pred, expected):
    assert same(field, gold, pred) is expected


def test_precision_recall_f1_sem_nada_e_zero():
    assert precision_recall_f1({"tp": 0, "fp": 0, "fn": 0}) == {
        "precision": 0.0,
        "recall": 0.0,
        "f1": 0.0,
        "support": 0,
    }


def test_score_por_campo():
    result = score(GOLD, fake_extractor)

    assert result["contratada_cnpj"] == {"precision": 1.0, "recall": 1.0, "f1": 1.0, "support": 1}
    assert result["contratada_nome"]["f1"] == 1.0
    assert result["objeto"]["f1"] == 1.0
    assert result["valor"]["precision"] == 0.5
    assert result["valor"]["recall"] == 0.5
    assert result["tipo"]["f1"] == 0.5
    assert result["numero_contrato"]["precision"] == 0.0
    assert result["data_assinatura"]["recall"] == 0.0


def test_concordancia_ignora_campo_vazio_nos_dois():
    first = {"A": Ato(tipo="contrato", valor=10.0, objeto="obra"), "B": Ato(tipo="pessoal")}
    second = {"A": Ato(tipo="contrato", valor=10.0), "B": Ato(tipo="contrato")}

    result = agreement(["A", "B"], first.get, second.get)

    assert result["tipo"] == {"concordancia": 0.5, "n": 2}
    assert result["valor"] == {"concordancia": 1.0, "n": 1}
    assert result["objeto"] == {"concordancia": 0.0, "n": 1}
    assert result["processo"] == {"concordancia": None, "n": 0}


def test_divergencias_so_nos_campos_que_mudam_o_casamento():
    regex = Ato(tipo="contrato", contratada_nome="ITALIA LTDA", valor=10.0, processo="1/2026")
    qwen = Ato(tipo="contrato", contratada_nome="Italia Ltda", valor=12.0, data_assinatura=date(2026, 1, 2))

    assert divergences(regex, qwen) == ["valor", "data_assinatura"]


def test_fila_de_treino_pega_so_onde_os_extratores_discordam():
    rows = [
        {"ato_id": f"{city}#{i}", "territory_name": city, "date": "2026-01-01", "text": f"{city} {i}"}
        for city in ("Macaé", "Niterói")
        for i in range(3)
    ]
    same_answer = Ato(tipo="contrato", valor=1.0)

    def regex(text):
        return same_answer

    def qwen(text):
        return same_answer if text.endswith("0") else Ato(tipo="outro")

    queue = training_queue(rows, regex, qwen, size=3)

    assert len(queue) == 3
    assert {row["territory_name"] for row in queue} == {"Macaé", "Niterói"}
    assert all(not row["ato_id"].endswith("#0") for row in queue)
    assert queue[0]["divergencias"] == ["tipo", "valor"]
    assert queue[0]["rascunho"] == Ato(tipo="outro").model_dump(mode="json")
    assert set(queue[0]) == {"ato_id", "territory_name", "date", "text", "divergencias", "rascunho"}
