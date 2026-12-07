import pytest

from dxp.files import append_jsonl, read_jsonl
from dxp.local_model import LocalAnswer
from dxp.predictions import (
    MissingPrediction,
    PredictionsExtractor,
    prediction_row,
    read_predictions,
    reparse_rows,
)
from dxp.schema import Ato

ATO = Ato(tipo="contrato", contratada_nome="ITALIA EMPREENDIMENTOS LTDA", valor=95400.0)


def test_linha_de_previsao_guarda_ato_resposta_bruta_e_tempo():
    row = prediction_row("g#0", LocalAnswer(ATO, '{"tipo": "contrato"}', 0.12345))

    assert row == {
        "ato_id": "g#0",
        "ato": ATO.model_dump(mode="json"),
        "resposta": '{"tipo": "contrato"}',
        "segundos": 0.123,
    }


def test_resposta_invalida_vira_ato_nulo():
    assert prediction_row("g#0", LocalAnswer(None, "não sei", 1.0))["ato"] is None


def test_rele_a_resposta_bruta_e_mantem_o_resto_da_linha():
    repeated = ATO.model_dump_json() * 2
    rows = [
        {"ato_id": "a", "ato": None, "resposta": repeated, "segundos": 2.0},
        {"ato_id": "b", "ato": {"tipo": "contrato"}, "resposta": "não sei", "segundos": 1.0},
    ]

    assert reparse_rows(rows) == [
        {"ato_id": "a", "ato": ATO.model_dump(mode="json"), "resposta": rows[0]["resposta"], "segundos": 2.0},
        {"ato_id": "b", "ato": None, "resposta": "não sei", "segundos": 1.0},
    ]


def test_le_as_previsoes_gravadas_em_lotes(tmp_path):
    path = tmp_path / "qwen" / "atos.jsonl"
    append_jsonl([prediction_row("a", LocalAnswer(ATO, "x", 1.0))], path)
    append_jsonl([prediction_row("b", LocalAnswer(None, "y", 1.0))], path)

    assert len(read_jsonl(path)) == 2
    assert read_predictions(path) == {"a": ATO, "b": None}


def test_extrator_acha_a_previsao_pelo_texto_de_qualquer_versao_do_trecho():
    rows = [
        {"ato_id": "a", "text": "texto anonimizado"},
        {"ato_id": "a", "text": "texto bruto"},
        {"ato_id": "c", "text": "sem previsão"},
    ]
    extractor = PredictionsExtractor.from_rows({"a": ATO}, rows)

    assert extractor("texto anonimizado") == extractor("texto bruto") == ATO
    with pytest.raises(MissingPrediction, match="rode dxp prever"):
        extractor("sem previsão")


def test_previsao_nula_vira_outro_e_conta_como_erro():
    extractor = PredictionsExtractor({"a": ATO, "b": None})

    assert extractor("b") == Ato(tipo="outro")
    extractor("a")

    usage = extractor.usage()
    assert (usage["chamadas"], usage["erros"], usage["custo_total_usd"]) == (2, 1, 0.0)
    assert usage["modelo"].endswith("lacuna-extrator-qwen2.5-1.5b-lora")


def test_uso_sem_chamadas_e_vazio():
    assert PredictionsExtractor({}).usage() == {}
