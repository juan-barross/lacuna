import sys
from pathlib import Path

import altair as alt
import pandas as pd
import pyarrow.parquet as pq
import streamlit as st

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from dxp.bm25 import BM25
from dxp.match import ELIGIBLE, MATCHED, UNMATCHED
from dxp.text import sort_key

DATA = ROOT / "app" / "data"
REPO = "https://github.com/juan-barross/lacuna"
PALETTE = {
    "light": {
        "blue": "#0071e3",
        "orange": "#f56300",
        "card": "#ffffff",
        "muted": "#6e6e73",
        "line": "#e8e8ed",
    },
    "dark": {
        "blue": "#2997ff",
        "orange": "#ff9f0a",
        "card": "#1c1c1e",
        "muted": "#98989d",
        "line": "#2c2c2e",
    },
}
FONT = "-apple-system, BlinkMacSystemFont, 'SF Pro Text', 'Inter', 'Segoe UI', Roboto, sans-serif"
MAX_QUERY_CHARS = 200
MAX_SEARCH_HITS = 500
MISSING = "—"
COUNT_COLUMNS = ["elegiveis", "casados", "provaveis", "sem_par", "pncp_contratos"]
RATE_TABLE_COLUMNS = [
    "municipio",
    "situacao",
    "elegiveis",
    "casados",
    "provaveis",
    "sem_par",
    "taxa",
    "pncp_contratos",
]
ATO_TABLE_COLUMNS = ["territory_name", "date", "contratada_nome", "valor", "status", "pncp_fornecedor"]
LABELS = {
    "municipio": "Município",
    "situacao": "Situação",
    "elegiveis": "Elegíveis",
    "casados": "Com par",
    "provaveis": "Prováveis",
    "sem_par": "Sem par",
    "pncp_contratos": "Contratos no PNCP",
    "territory_name": "Município",
    "date": "Data",
    "contratada_nome": "Contratada",
    "status": "Situação",
    "pncp_fornecedor": "Fornecedor no PNCP",
}

st.set_page_config(page_title="Lacuna", layout="wide")
COLORS = PALETTE.get(st.context.theme.type or "light", PALETTE["light"])
blue, orange, surface = COLORS["blue"], COLORS["orange"], COLORS["card"]
STYLE = f"""
<style>
.block-container {{ max-width: 1120px; padding-top: 3.5rem; padding-bottom: 5rem; }}
header[data-testid="stHeader"] {{ background: transparent; }}
.lc-eyebrow {{ font-size: 0.95rem; font-weight: 600; color: {COLORS["blue"]}; margin: 0 0 0.6rem; }}
.lc-hero {{ font-size: clamp(2.4rem, 5.2vw, 4.1rem); line-height: 1.04; font-weight: 700;
  letter-spacing: -0.035em; margin: 0 0 1.1rem; max-width: 17ch; }}
.lc-hero em {{ font-style: normal; color: {COLORS["blue"]}; }}
.lc-lead {{ font-size: 1.3rem; line-height: 1.45; color: {COLORS["muted"]}; max-width: 46ch;
  margin: 0 0 2.6rem;
  letter-spacing: -0.01em; }}
.lc-lead a {{ color: {COLORS["blue"]}; text-decoration: none; }}
.lc-lead a:hover {{ text-decoration: underline; }}
.lc-grid {{ display: grid; grid-template-columns: repeat(4, minmax(0, 1fr)); gap: 14px;
  margin-bottom: 1.4rem; }}
.lc-card {{ background: {COLORS["card"]}; border-radius: 20px; padding: 1.4rem 1.5rem 1.3rem;
  box-shadow: 0 1px 2px rgba(0,0,0,0.04), 0 8px 28px rgba(0,0,0,0.05); }}
.lc-value {{ font-size: 2.6rem; font-weight: 700; letter-spacing: -0.03em; line-height: 1.05;
  font-variant-numeric: tabular-nums; }}
.lc-label {{ font-size: 0.95rem; color: {COLORS["muted"]}; margin-top: 0.45rem; line-height: 1.35; }}
.lc-note {{ font-size: 0.86rem; line-height: 1.55; color: {COLORS["muted"]}; max-width: 82ch;
  margin: 0 0 2.8rem; }}
.lc-section {{ font-size: 1.75rem; font-weight: 700; letter-spacing: -0.025em; margin: 1.6rem 0 0.3rem; }}
.lc-sub {{ font-size: 1.02rem; color: {COLORS["muted"]}; margin: 0 0 1.2rem; }}
div[role="tablist"] {{ background: {COLORS["line"]}; border-radius: 11px; padding: 3px; gap: 2px;
  width: fit-content; border: none; box-shadow: none; margin-bottom: 0.6rem; }}
div[data-testid="stTab"] {{ border-radius: 8px; padding: 0.4rem 1.15rem; margin: 0; height: auto; }}
div[data-testid="stTab"] p {{ font-size: 0.95rem; font-weight: 500; }}
div[data-testid="stTab"][aria-selected="true"] {{ background: {COLORS["card"]};
  box-shadow: 0 1px 3px rgba(0,0,0,0.12); }}
div[data-testid="stTab"][aria-selected="true"] p {{ color: inherit; }}
.react-aria-SelectionIndicator {{ display: none; }}
@media (max-width: 760px) {{ .lc-grid {{ grid-template-columns: repeat(2, minmax(0, 1fr)); }} }}
@media (prefers-reduced-motion: no-preference) {{
  .lc-card {{ transition: transform 200ms ease, box-shadow 200ms ease; }}
  .lc-card:hover {{ transform: translateY(-2px);
    box-shadow: 0 2px 4px rgba(0,0,0,0.05), 0 14px 36px rgba(0,0,0,0.08); }}
}}
</style>
"""


def read(name: str) -> pd.DataFrame:
    return pd.read_csv(DATA / name, dtype={"territory_id": str})


def city_status(cities: pd.DataFrame) -> pd.Series:
    no_text = cities["pct_texto"] == 0
    no_eligible = cities["elegiveis"].fillna(0) == 0
    status = pd.Series("conciliado", index=cities.index)
    return status.mask(no_eligible, "sem elegíveis").mask(no_text, "sem texto")


@st.cache_resource
def load() -> tuple[pd.DataFrame, pd.DataFrame, pd.DataFrame]:
    coverage = read("cobertura.csv")
    cities = (
        coverage[["territory_id", "municipio", "pct_texto"]]
        .merge(read("conciliacao.csv").drop(columns="municipio"), on="territory_id", how="left")
        .merge(read("pncp_contratos.csv"), on="territory_id", how="left")
        .sort_values("municipio", key=lambda s: s.map(sort_key))
    )
    cities["situacao"] = city_status(cities)
    return coverage, cities, pq.read_table(DATA / "atos.parquet").to_pandas()


@st.cache_resource
def index() -> BM25:
    return BM25(pq.read_table(DATA / "atos.parquet", columns=["ato_id", "text"]))


def city_axis(order: list[str]) -> alt.Y:
    return alt.Y("municipio:N", sort=order, title=None, axis=alt.Axis(labelLimit=220, labelPadding=10))


def styled(chart: alt.TopLevelMixin) -> alt.TopLevelMixin:
    text = {
        "labelColor": COLORS["muted"],
        "titleColor": COLORS["muted"],
        "labelFont": FONT,
        "titleFont": FONT,
    }
    return (
        chart.configure(font=FONT, background="transparent")
        .configure_axis(
            domain=False, ticks=False, labelFontSize=13, titleFontSize=12, titleFontWeight=500, **text
        )
        .configure_axisX(grid=True, gridColor=COLORS["line"], tickCount=5)
        .configure_view(strokeWidth=0)
        .configure_legend(labelFontSize=13, symbolType="circle", labelFont=FONT, labelColor=COLORS["muted"])
    )


def count_or_missing(value: float) -> str:
    return MISSING if pd.isna(value) else f"{int(value)}"


def rates_table(cities: pd.DataFrame) -> pd.DataFrame:
    table = cities[RATE_TABLE_COLUMNS].copy()
    for column in COUNT_COLUMNS:
        table[column] = table[column].map(count_or_missing)
    return table


def rates_chart(cities: pd.DataFrame) -> alt.LayerChart:
    reconciled = cities.dropna(subset=["taxa"])
    base = alt.Chart(reconciled).encode(y=city_axis(reconciled.sort_values("taxa")["municipio"].tolist()))
    axis = alt.Axis(format="%")
    interval = base.mark_rule(strokeWidth=9, strokeCap="round", color=blue, opacity=0.16).encode(
        x=alt.X("ic_inferior:Q", title="Com par no PNCP", axis=axis, scale=alt.Scale(domain=[0, 1])),
        x2="ic_superior:Q",
    )
    tooltip = ["municipio", alt.Tooltip("taxa:Q", format=".0%"), "elegiveis", "casados", "pncp_contratos"]
    rate = base.mark_circle(size=120, color=blue, opacity=1, stroke=surface, strokeWidth=2).encode(
        x="taxa:Q", tooltip=tooltip
    )
    return styled((interval + rate).properties(height=alt.Step(34)))


def coverage_chart(coverage: pd.DataFrame) -> alt.Chart:
    labels = ["com texto", "sem texto"]
    data = coverage.assign(**{"com texto": coverage["ok"], "sem texto": coverage["diarios"] - coverage["ok"]})
    order = data.sort_values(["pct_texto", "municipio"])["municipio"].tolist()
    stacked = data.melt(["municipio", "pct_texto"], labels, var_name="texto", value_name="quantidade")
    scale = alt.Scale(domain=labels, range=[blue, orange])
    return styled(
        alt.Chart(stacked)
        .mark_bar(stroke=surface, strokeWidth=2, cornerRadius=5)
        .encode(
            y=city_axis(order),
            x=alt.X("quantidade:Q", title="Diários", stack="zero"),
            color=alt.Color("texto:N", title=None, legend=alt.Legend(orient="top"), scale=scale),
            tooltip=["municipio", "texto", "quantidade", "pct_texto"],
        )
        .properties(height=alt.Step(30))
    )


def thousands(value: int) -> str:
    return f"{value:,}".replace(",", ".")


def card(value: str, label: str) -> str:
    return (
        f'<div class="lc-card"><div class="lc-value">{value}</div><div class="lc-label">{label}</div></div>'
    )


def render_hero(atos: pd.DataFrame, eligible: pd.DataFrame, coverage: pd.DataFrame) -> None:
    matched = (eligible["status"] == MATCHED).mean()
    st.html(
        f'''<p class="lc-eyebrow">Lacuna</p>
<h1 class="lc-hero"><em>{matched:.0%}</em> dos contratos dos diários oficiais aparecem no PNCP.</h1>
<p class="lc-lead">Lemos os extratos de contrato publicados por {len(coverage)} municípios do Rio de Janeiro
e procuramos cada um no Portal Nacional de Contratações Públicas.
<a href="{REPO}">Código e metodologia</a></p>'''
    )
    cards = [
        card(thousands(len(atos)), "extratos lidos nos diários"),
        card(f"{matched:.0%}", "dos elegíveis com par no PNCP"),
        card(f"{(eligible['status'] == UNMATCHED).mean():.0%}", "dos elegíveis sem par no PNCP"),
        card(str(int((coverage["pct_texto"] == 0).sum())), "municípios sem texto no diário"),
    ]
    st.html(f'<div class="lc-grid">{"".join(cards)}</div>')
    st.html(
        '<p class="lc-note">Outubro de 2025 a setembro de 2026. '
        "Elegível é o extrato de contrato com fornecedor e "
        "valor identificados; contratação temporária de pessoal fica de fora, porque não vai para o PNCP. "
        "Um ato sem par é uma lacuna de dados, não uma irregularidade. Os campos de cada extrato foram lidos "
        "por um Qwen2.5-7B ajustado, que acertou 400 de 409 campos num teste de 60 trechos conferidos à mão; "
        "o par no PNCP é buscado por regras de cidade, valor, data e nome.</p>"
    )


def section(title: str, subtitle: str) -> None:
    st.html(f'<h2 class="lc-section">{title}</h2><p class="lc-sub">{subtitle}</p>')


def render_rates_tab(cities: pd.DataFrame) -> None:
    section(
        "Por município",
        "O ponto é a parcela de extratos com par no PNCP; a faixa, o intervalo de confiança de 95% (Wilson).",
    )
    st.altair_chart(rates_chart(cities), width="stretch")
    progress = st.column_config.ProgressColumn("% com par", format="percent", min_value=0, max_value=1)
    st.dataframe(
        rates_table(cities),
        column_config={**LABELS, "taxa": progress},
        hide_index=True,
        width="stretch",
    )


def search_atos(atos: pd.DataFrame, query: str) -> pd.DataFrame:
    scores = dict(index().search(query, k=MAX_SEARCH_HITS))
    return atos[atos["ato_id"].isin(scores)].sort_values("ato_id", key=lambda s: -s.map(scores))


def render_ato_details(ato: pd.Series) -> None:
    text_col, data_col = st.columns([3, 2])
    text_col.text(ato["text"])
    data_col.markdown(f"**Situação:** {ato['status']}  \n**Diário:** [{ato['date']}]({ato['url']})")
    if pd.notna(ato["pncp_numero_controle"]):
        data_col.markdown(
            f"**PNCP:** `{ato['pncp_numero_controle']}`  \n**Fornecedor:** {ato['pncp_fornecedor']}  \n"
            f"**Valor no PNCP:** R$ {ato['pncp_valor']:,.2f}"
        )


def render_atos_tab(atos: pd.DataFrame, cities: pd.DataFrame) -> None:
    query_col, city_col, status_col = st.columns([3, 2, 2])
    query = query_col.text_input(
        "Buscar nos extratos",
        placeholder="merenda escolar, locação de veículos",
        max_chars=MAX_QUERY_CHARS,
    )
    city = city_col.selectbox("Município", ["Todos", *cities["municipio"]])
    statuses = status_col.multiselect("Situação", list(ELIGIBLE), default=list(ELIGIBLE))

    shown = atos[atos["status"].isin(statuses) & ((atos["territory_name"] == city) | (city == "Todos"))]
    if query.strip():
        shown = search_atos(shown, query)
    st.caption(f"{thousands(len(shown))} extratos")
    picked = st.dataframe(
        shown[ATO_TABLE_COLUMNS],
        column_config={**LABELS, "valor": st.column_config.NumberColumn("Valor", format="R$ %.2f")},
        hide_index=True,
        width="stretch",
        on_select="rerun",
        selection_mode="single-row",
    )
    if picked.selection.rows:
        render_ato_details(shown.iloc[picked.selection.rows[0]])


def render_coverage_tab(coverage: pd.DataFrame) -> None:
    section(
        "Texto disponível no Querido Diário",
        "Em alguns municípios o arquivo de texto traz só o link para o PDF da prefeitura.",
    )
    st.altair_chart(coverage_chart(coverage), width="stretch")


def render_page() -> None:
    coverage, cities, atos = load()
    eligible = atos[atos["status"].isin(list(ELIGIBLE))]

    st.html(STYLE)
    render_hero(atos, eligible, coverage)
    tab_rates, tab_atos, tab_coverage = st.tabs(["Conciliação", "Atos", "Cobertura do diário"])
    with tab_rates:
        render_rates_tab(cities)
    with tab_atos:
        render_atos_tab(atos, cities)
    with tab_coverage:
        render_coverage_tab(coverage)


render_page()
