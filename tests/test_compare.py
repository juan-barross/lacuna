from datetime import date

from dxp.compare import by_city, reconcile_with, status_changes, totals
from dxp.regex_baseline import RegexExtractor
from dxp.schema import Ato

RIO, MACAE = "3304557", "3302403"
TEXT = """EXTRATO DO CONTRATO
Contrato nº 198/2025
Data da assinatura: 11/09/2025.
Partes: PCRJ/SME e ITALIA EMPREENDIMENTOS LTDA.
Valor: R$ 95.400,00."""
CONTRACT = {
    "numero_controle": "pncp-1",
    "territory_id": RIO,
    "fornecedor_ni": "1",
    "fornecedor_nome": "ITALIA EMPREENDIMENTOS LTDA",
    "valor_global": 95400.0,
    "data_assinatura": date(2025, 9, 11),
    "data_publicacao": date(2025, 9, 12),
}


def ato(ato_id: str, territory_id: str, name: str, text: str = TEXT) -> dict:
    return {
        "ato_id": ato_id,
        "gazette_id": ato_id,
        "territory_id": territory_id,
        "territory_name": name,
        "date": date(2025, 10, 1),
        "url": "u",
        "text": text,
    }


def nothing(text: str) -> Ato:
    return Ato(tipo="contrato", valor=1.0, data_assinatura=date(2025, 9, 11))


def status_row(ato_id: str, status: str) -> dict:
    return {"ato_id": ato_id, "territory_id": RIO, "territory_name": "Rio de Janeiro", "status": status}


def test_concilia_os_mesmos_atos_com_cada_extrator():
    rows = reconcile_with(
        [ato("a", RIO, "Rio de Janeiro")], [CONTRACT], {"regex": RegexExtractor(), "x": nothing}
    )

    assert [r["status"] for r in rows["regex"]] == ["casado"]
    assert [r["status"] for r in rows["x"]] == ["sem par"]


def test_conciliacao_comparada_sai_anonimizada(cpf):
    atos = [ato("a", RIO, "Rio de Janeiro", f"{TEXT}\nCPF {cpf}")]

    rows = reconcile_with(atos, [CONTRACT], {"regex": RegexExtractor()})

    assert rows["regex"][0]["text"].endswith("CPF [CPF]")


def test_totais_contam_cada_situacao_e_a_taxa_dos_elegiveis():
    rows = [
        status_row("a", "casado"),
        status_row("b", "provável"),
        status_row("c", "sem par"),
        status_row("d", "fora do escopo"),
        status_row("e", "sem valor"),
    ]

    result = totals(rows)

    assert (result["atos"], result["elegiveis"], result["casados"], result["sem_par"]) == (5, 3, 1, 1)
    assert (result["provaveis"], result["fora_do_escopo"], result["sem_valor"]) == (1, 1, 1)
    assert result["taxa"] == 0.333
    assert 0 < result["ic_inferior"] < result["taxa"] < result["ic_superior"] < 1


def test_totais_sem_elegiveis_nao_tem_taxa():
    assert totals([status_row("a", "fora do escopo")])["taxa"] is None


def test_tabela_por_municipio_poe_os_extratores_lado_a_lado():
    rows = reconcile_with(
        [ato("a", RIO, "Rio de Janeiro"), ato("b", MACAE, "Macaé")],
        [CONTRACT],
        {"regex": RegexExtractor(), "qwen": nothing},
    )

    table = by_city(rows)

    assert [city["municipio"] for city in table] == ["Macaé", "Rio de Janeiro"]
    rio = table[1]
    assert (rio["elegiveis_regex"], rio["taxa_regex"], rio["sem_par_regex"]) == (1, 1.0, 0)
    assert (rio["elegiveis_qwen"], rio["taxa_qwen"], rio["sem_par_qwen"]) == (1, 0.0, 1)


def test_mudancas_contam_so_os_atos_que_trocaram_de_situacao():
    first = [status_row("a", "sem par"), status_row("b", "sem par"), status_row("c", "casado")]
    second = [status_row("a", "casado"), status_row("b", "casado"), status_row("c", "casado")]

    assert status_changes(first, second) == {"sem par -> casado": 2}
