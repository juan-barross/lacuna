from datetime import date

import pytest

from dxp.grounding import GroundedExtractor, anchor, date_in_text, money_readings, value_in_text
from dxp.schema import Ato

TEXT = """EXTRATO DO CONTRATO Nº 012/2026
PARTES: MUNICÍPIO DE ANGRA DOS REIS e DOCE ANGRA TURIS-
MO LTDA. OBJETO: passeio escolar.
VALOR: R$ 92.234,52. DATA DE ASSINATURA: 29 de outubro 2025.
Angra dos Reis, 30/10/2025."""


class Fixed:
    def __init__(self, ato: Ato, usage: dict | None = None) -> None:
        self.ato = ato
        self.calls = 0
        self._usage = usage or {}

    def __call__(self, text: str) -> Ato:
        self.calls += 1
        return self.ato

    def usage(self) -> dict:
        return self._usage


@pytest.mark.parametrize("day", [date(2025, 10, 29), date(2025, 10, 30)])
def test_data_escrita_no_texto_de_varios_jeitos(day):
    assert date_in_text(day, TEXT)


@pytest.mark.parametrize(
    ("day", "text"),
    [
        (date(2025, 9, 15), "DATA DE ASSINATURA: 15 setembro de 2025."),
        (date(2026, 5, 1), "assinado em 1º de maio de 2026"),
        (date(2026, 3, 4), "Rio, 04.03.26"),
        (date(2026, 3, 4), "Rio, 4/3/2026"),
    ],
)
def test_data_com_variacoes_de_escrita(day, text):
    assert date_in_text(day, text)


@pytest.mark.parametrize("day", [date(2025, 12, 24), date(2025, 10, 9), date(2024, 10, 29)])
def test_data_que_nao_esta_no_texto(day):
    assert not date_in_text(day, TEXT)


@pytest.mark.parametrize(
    ("token", "expected"),
    [
        ("92.234,52", {9223452.0, 92234.52}),
        ("49.421.29", {4942129.0, 49421.29}),
        ("2591,9", {25919.0, 2591.9}),
        ("95.400", {95400.0}),
    ],
)
def test_leituras_de_um_numero_em_reais(token, expected):
    assert money_readings(token) == expected


@pytest.mark.parametrize(("value", "found"), [(92234.52, True), (92234.0, False), (922345.2, False)])
def test_valor_escrito_no_texto(value, found):
    assert value_in_text(value, TEXT) is found


def test_valor_com_ponto_no_lugar_da_virgula_conta_como_escrito():
    assert value_in_text(49421.29, "Valor: R$ 49.421.29 (quarenta e nove mil)")


def test_nome_reescrito_volta_para_o_texto_original():
    assert anchor("DOCE ANGRA TOURISM OLTDA.", TEXT) == "DOCE ANGRA TURISMO LTDA"


def test_nome_que_ja_esta_no_texto_fica_igual():
    assert anchor("MUNICÍPIO DE ANGRA DOS REIS", TEXT) == "MUNICÍPIO DE ANGRA DOS REIS"
    assert anchor("município de angra dos reis", TEXT) == "município de angra dos reis"


def test_nome_sem_nada_parecido_no_texto_fica_igual():
    assert anchor("CONSTRUTORA XPTO LTDA", TEXT) == "CONSTRUTORA XPTO LTDA"


def test_extrator_verificado_ancora_o_nome_e_mantem_o_que_esta_no_texto():
    qwen = Ato(
        tipo="contrato",
        contratada_nome="DOCE ANGRA TOURISM OLTDA.",
        valor=92234.52,
        data_assinatura=date(2025, 10, 29),
    )
    fallback = Fixed(Ato(tipo="contrato"))
    extractor = GroundedExtractor(Fixed(qwen, {"modelo": "qwen"}), fallback)

    ato = extractor(TEXT)

    assert ato == qwen.model_copy(update={"contratada_nome": "DOCE ANGRA TURISMO LTDA"})
    assert fallback.calls == 0
    assert extractor.usage() == {"modelo": "qwen", "ajustes": {"nome ancorado no texto": 1}}


def test_data_e_valor_fora_do_texto_vem_das_regras_quando_elas_acham_no_texto():
    qwen = Ato(tipo="contrato", valor=922345.2, data_assinatura=date(2025, 12, 24))
    regex = Ato(tipo="contrato", valor=92234.52, data_assinatura=date(2025, 10, 29))
    extractor = GroundedExtractor(Fixed(qwen), Fixed(regex))

    ato = extractor(TEXT)

    assert (ato.valor, ato.data_assinatura) == (92234.52, date(2025, 10, 29))
    assert extractor.usage()["ajustes"] == {"valor fora do texto": 1, "data fora do texto": 1}


def test_data_fora_do_texto_vira_nula_quando_as_regras_tambem_nao_acham():
    qwen = Ato(tipo="contrato", data_assinatura=date(2025, 12, 24))
    extractor = GroundedExtractor(Fixed(qwen), Fixed(Ato(tipo="contrato", data_assinatura=date(2024, 1, 1))))

    assert extractor(TEXT).data_assinatura is None


def test_uso_sem_ajustes_nao_mostra_a_chave():
    extractor = GroundedExtractor(Fixed(Ato(tipo="outro"), {"modelo": "qwen"}), Fixed(Ato(tipo="outro")))
    extractor(TEXT)

    assert extractor.usage() == {"modelo": "qwen"}
