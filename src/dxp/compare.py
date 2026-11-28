from collections import Counter
from collections.abc import Callable

from dxp.match import ELIGIBLE, MATCHED, NO_VALUE, OUT_OF_SCOPE, PROBABLE, UNMATCHED, rates_by_city
from dxp.pipeline import reconcile_atos
from dxp.privacy import anonymize_row
from dxp.schema import Ato
from dxp.stats import wilson

CITY_COLUMNS = ("elegiveis", "taxa", "sem_par")


def reconcile_with(
    atos: list[dict], contracts: list[dict], extractors: dict[str, Callable[[str], Ato]]
) -> dict[str, list[dict]]:
    return {
        name: [anonymize_row(row) for row in reconcile_atos(atos, contracts, extract)]
        for name, extract in extractors.items()
    }


def totals(rows: list[dict]) -> dict:
    statuses = Counter(row["status"] for row in rows)
    eligible = sum(statuses[status] for status in ELIGIBLE)
    low, high = wilson(statuses[MATCHED], eligible)
    return {
        "atos": len(rows),
        "elegiveis": eligible,
        "casados": statuses[MATCHED],
        "provaveis": statuses[PROBABLE],
        "sem_par": statuses[UNMATCHED],
        "fora_do_escopo": statuses[OUT_OF_SCOPE],
        "sem_valor": statuses[NO_VALUE],
        "taxa": round(statuses[MATCHED] / eligible, 3) if eligible else None,
        "ic_inferior": round(low, 3),
        "ic_superior": round(high, 3),
    }


def by_city(rows_by_extractor: dict[str, list[dict]]) -> list[dict]:
    rates = {
        name: {r["territory_id"]: r for r in rates_by_city(rows)} for name, rows in rows_by_extractor.items()
    }
    first = rates_by_city(next(iter(rows_by_extractor.values())))
    return [
        {
            "municipio": city["municipio"],
            **{
                f"{column}_{name}": rates[name][city["territory_id"]][column]
                for name in rates
                for column in CITY_COLUMNS
            },
        }
        for city in first
    ]


def status_changes(first: list[dict], second: list[dict]) -> dict[str, int]:
    pairs = Counter(
        (a["status"], b["status"]) for a, b in zip(first, second, strict=True) if a["status"] != b["status"]
    )
    return {f"{before} -> {after}": count for (before, after), count in pairs.most_common()}
