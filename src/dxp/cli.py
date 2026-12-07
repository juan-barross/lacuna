import argparse
import json
import logging
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date
from functools import partial
from itertools import batched
from pathlib import Path

import pyarrow.parquet as pq

from dxp import coverage, pncp, qd
from dxp.anonymize import anonymize_files, target_files
from dxp.compare import CITY_COLUMNS, by_city, reconcile_with, status_changes, totals
from dxp.evaluation import (
    QUEUE_FIELDS,
    agreement,
    review_precision,
    score,
    training_queue,
    write_queue,
    write_review,
)
from dxp.explorer import explorer_data
from dxp.files import (
    append_jsonl,
    load_env,
    read_csv,
    read_jsonl,
    read_jsonl_or_empty,
    write_csv,
    write_jsonl,
)
from dxp.grounding import GroundedExtractor
from dxp.llm import FREE_MODEL, LLMExtractor
from dxp.local_model import LocalExtractor, load_qlora
from dxp.period import Period
from dxp.pipeline import ExtractionFailed, Extractor, publish_reconciliation
from dxp.predictions import PredictionsExtractor, prediction_row, read_predictions, reparse_rows
from dxp.privacy import anonymize_row
from dxp.regex_baseline import RegexExtractor, extract
from dxp.segment import build_atos

ROOT = Path(__file__).resolve().parents[2]
SCOPE_CSV = ROOT / "data" / "recorte_rj.csv"
APP_DATA = ROOT / "app" / "data"
REPORTS = ROOT / "reports"
SPACE = ROOT / "hf" / "space"
QD_PERIOD = Period(date(2025, 10, 1), date(2026, 9, 30))
PNCP_PERIOD = Period(date(2025, 8, 1), date(2026, 10, 14))
MIN_GAZETTES = 100
EXTRACTORS: dict[str, Callable[[], Extractor]] = {
    "regex": RegexExtractor,
    "llm": LLMExtractor,
    "llm-gratis": partial(LLMExtractor, model=FREE_MODEL),
}
LLM_EXTRACTORS = [name for name in EXTRACTORS if name != "regex"]
QWEN = "qwen"
QWEN_CHECKED = "qwen-verificado"
GOLD_SPLITS = ("dev", "test")
RATE_COLUMNS = [
    "municipio",
    "elegiveis",
    "casados",
    "provaveis",
    "sem_par",
    "taxa",
    "ic_inferior",
    "ic_superior",
]


@dataclass(frozen=True)
class Option:
    flag: str
    dest: str
    choices: Sequence[str] | None
    default: object
    kind: Callable[[str], object] = str


@dataclass(frozen=True)
class Command:
    handler: Callable[[argparse.Namespace], None]
    help: str
    options: tuple[Option, ...] = ()


EXTRACTOR_OPTION = Option("--extrator", "extractor", [*EXTRACTORS, QWEN, QWEN_CHECKED], "regex")
LLM_EXTRACTOR_OPTION = Option("--extrator", "extractor", LLM_EXTRACTORS, "llm")
SPLIT_OPTION = Option("--split", "split", list(GOLD_SPLITS), "dev")
PART_OPTION = Option("--parte", "part", None, 0, int)
PARTS_OPTION = Option("--partes", "parts", None, 1, int)
BATCH_OPTION = Option("--lote", "batch", None, 32, int)
OUTPUT_OPTION = Option("--saida", "output", None, None, Path)
SIZE_OPTION = Option("--tamanho", "size", None, 150, int)


def qwen_predictions() -> Path:
    return REPORTS / QWEN / "atos.jsonl"


def text_rows(*paths: Path) -> list[dict]:
    return [
        row
        for path in paths
        if path.exists()
        for row in pq.read_table(path, columns=["ato_id", "text"]).to_pylist()
    ]


def qwen_extractor(data_dir: Path) -> PredictionsExtractor:
    path = qwen_predictions()
    if not path.exists():
        raise SystemExit(f"nenhuma previsão do Qwen em {path}: rode dxp prever numa GPU")
    rows = text_rows(APP_DATA / "atos.parquet", data_dir / "processed" / "atos.parquet")
    return PredictionsExtractor.from_rows(read_predictions(path), rows)


def build_extractor(name: str, data_dir: Path) -> Extractor:
    if name == QWEN:
        return qwen_extractor(data_dir)
    if name == QWEN_CHECKED:
        return GroundedExtractor(qwen_extractor(data_dir), extract)
    return EXTRACTORS[name]()


def load_scope() -> list[str]:
    return [r["territory_id"] for r in read_csv(SCOPE_CSV) if r["included"] == "True"]


def show(value) -> str:
    if isinstance(value, float):
        return f"{value:.2f}"
    return "-" if value is None else str(value)


def print_table(rows: list[dict], columns: list[str]) -> None:
    if not rows:
        print("nenhuma linha")
        return
    widths = [max(len(c), *(len(show(r[c])) for r in rows)) for c in columns]
    print("  ".join(c.ljust(w) for c, w in zip(columns, widths, strict=True)))
    for r in rows:
        print("  ".join(show(r[c]).ljust(w) for c, w in zip(columns, widths, strict=True)))


def print_fields(result: dict, columns: list[str]) -> None:
    print_table([{"campo": f, **m} for f, m in result.items()], ["campo", *columns])


def print_json(payload: dict) -> None:
    print(json.dumps(payload, indent=2))


def write_report(name: str, payload: dict) -> None:
    REPORTS.mkdir(exist_ok=True)
    (REPORTS / f"{date.today()}_{name}.json").write_text(json.dumps(payload, indent=2), encoding="utf-8")


def queue_texts(args: argparse.Namespace) -> list[str]:
    queue = read_jsonl(args.data_dir / "gold" / "fila.jsonl")
    return [r["text"] for r in queue if r["split"] == args.split]


def count_rj_gazettes(client: qd.QDClient) -> list[dict]:
    rows = []
    for city in sorted(client.cities(), key=lambda c: c["territory_id"]):
        if city["state_code"] == "RJ":
            total, _ = client.search([city["territory_id"]], QD_PERIOD, size=0)
            rows.append(
                {
                    "territory_id": city["territory_id"],
                    "territory_name": city["territory_name"],
                    "gazettes_in_period": total,
                }
            )
    return rows


def cmd_scope() -> None:
    with qd.QDClient() as client:
        rows = count_rj_gazettes(client)
    write_csv([{**r, "included": r["gazettes_in_period"] >= MIN_GAZETTES} for r in rows], SCOPE_CSV)
    print_table(rows, ["territory_name", "gazettes_in_period"])


def cmd_qd_download(args: argparse.Namespace) -> None:
    with qd.QDClient() as client:
        print(qd.download(client, load_scope(), QD_PERIOD, args.data_dir))


def cmd_pncp_download(args: argparse.Namespace) -> None:
    with pncp.PNCPClient() as client:
        print(pncp.download(client, load_scope(), PNCP_PERIOD, args.data_dir), "contratos")


def cmd_segment(args: argparse.Namespace) -> None:
    processed = args.data_dir / "processed"
    print(build_atos(processed / "qd_gazettes.parquet", processed / "atos.parquet"))


def cmd_sample(args: argparse.Namespace) -> None:
    atos = pq.read_table(args.data_dir / "processed" / "atos.parquet").to_pylist()
    rows = [anonymize_row({**ato, **extract(ato["text"]).model_dump()}) for ato in atos]
    print(write_queue(rows, args.data_dir / "gold" / "fila.jsonl"), "trechos")


def cmd_evaluate(args: argparse.Namespace) -> None:
    extractor = build_extractor(args.extractor, args.data_dir)
    result = score(read_jsonl(args.data_dir / "gold" / f"{args.split}.jsonl"), extractor)
    print_fields(result, ["precision", "recall", "f1", "support"])
    usage = extractor.usage()
    print_json(usage)
    write_report(f"{args.extractor}_{args.split}", {"campos": result, "uso": usage})


def cmd_llm_queue(args: argparse.Namespace) -> None:
    extractor = build_extractor(args.extractor, args.data_dir)
    with ThreadPoolExecutor(2) as pool:
        list(pool.map(extractor, queue_texts(args)))
    print_json(extractor.usage())


def cmd_agreement(args: argparse.Namespace) -> None:
    llm = LLMExtractor()
    texts = [text for text in queue_texts(args) if llm.cache_path(text).exists()]
    result = agreement(texts, build_extractor("regex", args.data_dir), llm)
    print(f"regex x {llm.model} em {len(texts)} trechos do {args.split}")
    print_fields(result, ["concordancia", "n"])
    write_report(f"concordancia_{args.split}", {"trechos": len(texts), "campos": result})


def cmd_reconcile(args: argparse.Namespace) -> None:
    processed = args.data_dir / "processed"
    extractor = build_extractor(args.extractor, args.data_dir)
    try:
        rows, rates = publish_reconciliation(
            processed / "atos.parquet", processed / "pncp_contratos.parquet", extractor, QD_PERIOD, APP_DATA
        )
    except ExtractionFailed as error:
        print_json(extractor.usage())
        raise SystemExit(f"conciliar interrompido, nada foi gravado: {error}") from error
    write_review(rows, args.data_dir / "gold" / "casamentos.csv")
    print_table(rates, RATE_COLUMNS)
    print_json(extractor.usage())


def cmd_precision(args: argparse.Namespace) -> None:
    name = "casamentos.csv" if args.extractor == "regex" else "casamentos_qwen.csv"
    print_json(review_precision(args.data_dir / "gold" / name))


def prediction_queue(data_dir: Path) -> list[dict]:
    gold = {
        row["ato_id"]
        for split in GOLD_SPLITS
        for row in read_jsonl_or_empty(data_dir / "gold" / f"{split}.jsonl")
    }
    rows = text_rows(APP_DATA / "atos.parquet")
    if not rows:
        raise SystemExit(f"sem trechos para prever em {APP_DATA / 'atos.parquet'}")
    return sorted(rows, key=lambda r: (r["ato_id"] not in gold, -len(r["text"]), r["ato_id"]))


def cmd_predict(args: argparse.Namespace) -> None:
    output = args.output or qwen_predictions()
    done = {row["ato_id"] for row in read_jsonl_or_empty(output)}
    pending = [r for r in prediction_queue(args.data_dir)[args.part :: args.parts] if r["ato_id"] not in done]
    print(f"{len(pending)} trechos a prever, {len(done)} já em {output}", flush=True)
    if not pending:
        return
    extractor = LocalExtractor(*load_qlora())
    finished = 0
    for batch in batched(pending, args.batch):
        answers = extractor.extract_batch([row["text"] for row in batch])
        rows = [prediction_row(row["ato_id"], answer) for row, answer in zip(batch, answers, strict=True)]
        append_jsonl(rows, output)
        finished += len(batch)
        print(f"{finished}/{len(pending)}", flush=True)


def cmd_reparse(args: argparse.Namespace) -> None:
    path = qwen_predictions()
    if not path.exists():
        raise SystemExit(f"nenhuma previsão do Qwen em {path}: rode dxp prever numa GPU")
    rows = read_jsonl(path)
    fixed = reparse_rows(rows)
    write_jsonl(fixed, path)
    before, after = (sum(row["ato"] is None for row in table) for table in (rows, fixed))
    print(f"respostas inválidas: {before} antes, {after} depois, em {len(rows)}")


def cmd_training_queue(args: argparse.Namespace) -> None:
    output = args.data_dir / "treino" / "fila_rodada2.jsonl"
    if output.exists():
        raise SystemExit(f"{output} já existe; apague para sortear de novo")
    labeled = [
        row
        for path in (
            args.data_dir / "treino" / "rotulos_claude.jsonl",
            *(args.data_dir / "gold" / f"{split}.jsonl" for split in GOLD_SPLITS),
        )
        for row in read_jsonl_or_empty(path)
    ]
    known = {row["ato_id"] for row in labeled} | {row["text"] for row in labeled}
    rows = [
        row
        for row in pq.read_table(APP_DATA / "atos.parquet", columns=list(QUEUE_FIELDS)).to_pylist()
        if row["ato_id"] not in known and row["text"] not in known
    ]
    queue = training_queue(rows, extract, build_extractor(QWEN_CHECKED, args.data_dir), args.size)
    write_jsonl(queue, output)
    counts = Counter(field for row in queue for field in row["divergencias"])
    print(f"{len(queue)} trechos em {output}")
    print_table([{"campo": f, "trechos": n} for f, n in counts.most_common()], ["campo", "trechos"])


def cmd_compare(args: argparse.Namespace) -> None:
    processed = args.data_dir / "processed"
    atos = pq.read_table(processed / "atos.parquet").to_pylist()
    contracts = pq.read_table(processed / "pncp_contratos.parquet").to_pylist()
    extractors = {name: build_extractor(name, args.data_dir) for name in ("regex", QWEN, QWEN_CHECKED)}
    rows = reconcile_with(atos, contracts, extractors)
    trained = {
        row["ato_id"] for row in read_jsonl_or_empty(args.data_dir / "treino" / "rotulos_claude.jsonl")
    }
    unseen = {
        name: [row for row in reconciled if row["ato_id"] not in trained] for name, reconciled in rows.items()
    }
    cities = by_city(rows)
    summary = {
        "totais": {name: totals(reconciled) for name, reconciled in rows.items()},
        "totais_fora_do_treino": {name: totals(reconciled) for name, reconciled in unseen.items()},
        "mudancas": status_changes(rows["regex"], rows[QWEN]),
        "mudancas_verificado": status_changes(rows[QWEN], rows[QWEN_CHECKED]),
        "uso": extractors[QWEN].usage(),
        "uso_verificado": extractors[QWEN_CHECKED].usage(),
    }
    write_report("comparacao_regex_qwen", {**summary, "municipios": cities})
    added = write_review(unseen[QWEN], args.data_dir / "gold" / "casamentos_qwen.csv")
    print_table(
        cities, ["municipio", *(f"{column}_{name}" for name in extractors for column in CITY_COLUMNS)]
    )
    print_json({**summary, "conferencia_qwen": added})


def cmd_coverage(args: argparse.Namespace) -> None:
    rows = coverage.coverage_by_city(args.data_dir / "processed" / "qd_gazettes.parquet")
    write_csv(rows, APP_DATA / "cobertura.csv")
    print_table(rows, ["municipio", "diarios", *coverage.STATUSES, "pct_texto"])


def cmd_anonymize(args: argparse.Namespace) -> None:
    totals = anonymize_files(target_files(args.data_dir, APP_DATA))
    print_table(
        [{"marca": mark, "substituicoes": count} for mark, count in sorted(totals.items())],
        ["marca", "substituicoes"],
    )


def cmd_explorer(args: argparse.Namespace) -> None:
    predictions = max(REPORTS.glob("*_previsoes_test.jsonl"), default=None)
    if predictions is None:
        raise SystemExit(f"nenhum arquivo de previsões do teste em {REPORTS}")
    data = explorer_data(read_jsonl(args.data_dir / "gold" / "test.jsonl"), read_jsonl(predictions))
    (SPACE / "dados.json").write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    print_table(
        [{"extrator": name, **f1} for name, f1 in data["f1"].items()],
        ["extrator", *data["campos"]],
    )


COMMANDS = {
    "recorte": Command(lambda _: cmd_scope(), "lista os municípios do RJ e marca os que entram no recorte"),
    "qd-download": Command(cmd_qd_download, "baixa os diários do recorte"),
    "pncp-download": Command(cmd_pncp_download, "baixa os contratos municipais do PNCP"),
    "atos": Command(cmd_segment, "separa os extratos de contrato dos diários"),
    "amostra": Command(cmd_sample, "sorteia os trechos do conjunto ouro"),
    "llm-fila": Command(
        cmd_llm_queue,
        "extrai com o LLM os trechos do conjunto ouro, em paralelo",
        (LLM_EXTRACTOR_OPTION, SPLIT_OPTION),
    ),
    "avaliar": Command(cmd_evaluate, "F1 por campo contra o conjunto ouro", (EXTRACTOR_OPTION, SPLIT_OPTION)),
    "concordancia": Command(cmd_agreement, "campos em que regex e LLM dão a mesma resposta", (SPLIT_OPTION,)),
    "conciliar": Command(
        cmd_reconcile, "concilia os atos com o PNCP e grava os dados do painel", (EXTRACTOR_OPTION,)
    ),
    "precisao": Command(
        cmd_precision,
        "precisão do casamento na amostra conferida à mão",
        (Option("--extrator", "extractor", ["regex", QWEN], "regex"),),
    ),
    "prever": Command(
        cmd_predict,
        "prevê com o Qwen ajustado, numa GPU, os trechos de app/data em lotes e retomando de onde parou",
        (PART_OPTION, PARTS_OPTION, BATCH_OPTION, OUTPUT_OPTION),
    ),
    "comparar": Command(
        cmd_compare, "concilia com o regex e com as previsões do Qwen e compara, sem gravar o painel"
    ),
    "fila-treino": Command(
        cmd_training_queue,
        "sorteia, fora do treino e do ouro, trechos em que regex e Qwen verificado discordam",
        (SIZE_OPTION,),
    ),
    "reler": Command(cmd_reparse, "relê as respostas gravadas do Qwen com o leitor de JSON atual, sem GPU"),
    "cobertura": Command(cmd_coverage, "texto disponível por município"),
    "anonimizar": Command(cmd_anonymize, "mascara dados pessoais nos arquivos versionados, no lugar"),
    "explorador": Command(cmd_explorer, "grava os dados do explorador da demo com as previsões do teste"),
}


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="dxp")
    parser.add_argument("--data-dir", type=Path, default=ROOT / "data")
    parser.add_argument("-v", "--verbose", action="store_true")
    subcommands = parser.add_subparsers(required=True)
    for name, command in COMMANDS.items():
        subparser = subcommands.add_parser(name, help=command.help)
        subparser.set_defaults(handler=command.handler)
        for option in command.options:
            subparser.add_argument(
                option.flag,
                dest=option.dest,
                choices=option.choices,
                default=option.default,
                type=option.kind,
            )
    return parser


def main(argv: list[str] | None = None) -> None:
    load_env(ROOT / ".env")
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING)
    args.handler(args)


if __name__ == "__main__":
    main()
