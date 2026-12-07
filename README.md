# Lacuna

[![ci](https://github.com/juan-barross/lacuna/actions/workflows/ci.yml/badge.svg)](https://github.com/juan-barross/lacuna/actions/workflows/ci.yml)

Um em cada três extratos de contrato publicados nos diários oficiais de 13 municípios do RJ não tem registro correspondente no Portal Nacional de Contratações Públicas (PNCP).

O Lacuna lê os diários pelo [Querido Diário](https://queridodiario.ok.org.br/), separa os extratos de contrato, extrai empresa, CNPJ, valor e data, e procura cada extrato entre os contratos que as prefeituras registraram no [PNCP](https://pncp.gov.br/). Um extrato sem par é tratado como lacuna de dados: ele mostra que a informação não chegou ao portal federal e não diz nada sobre a legalidade do contrato.

- [Explorar os extratores](https://huggingface.co/spaces/juan1211/lacuna-extrator): os 60 trechos de teste do conjunto ouro, com o que o regex, o Qwen2.5-1.5B sem ajuste e o Qwen2.5-1.5B com QLoRA leram em cada campo. É uma página estática, sempre no ar.
- [Ajuste fino](#avaliação): um Qwen2.5-1.5B ajustado com QLoRA em 18 minutos, numa T4 gratuita, passa o regex em todos os campos do teste.
- [Rodar o painel](#como-rodar): a taxa por município, com `streamlit run app/streamlit_app.py` e os dados já incluídos no repositório.

![Painel do Lacuna](docs/painel.jpg)

## Resultado

O período vai de outubro de 2025 a setembro de 2026. Foram lidos 3.877 extratos de contrato, dos quais 2.649 são elegíveis (contrato com fornecedor e valor identificado), e baixados 8.373 contratos municipais do PNCP.

| | Extratos | % |
|---|---:|---:|
| Com par no PNCP | 1.676 | 63% |
| Provável (valor e data batem, o nome não confirma) | 141 | 5% |
| Sem par no PNCP | 832 | 31% |

Por município, com intervalo de confiança de 95% (Wilson):

| Município | Elegíveis | Com par | IC 95% |
|---|---:|---:|---|
| Quissamã | 122 | 89% | 83% a 94% |
| São José do Vale do Rio Preto | 446 | 85% | 82% a 88% |
| Saquarema | 473 | 78% | 74% a 81% |
| Macaé | 600 | 69% | 65% a 72% |
| Casimiro de Abreu | 22 | 59% | 39% a 77% |
| Armação dos Búzios | 30 | 53% | 36% a 70% |
| Cordeiro | 153 | 52% | 44% a 60% |
| Angra dos Reis | 23 | 48% | 29% a 67% |
| Niterói | 186 | 48% | 41% a 55% |
| Rio de Janeiro | 397 | 37% | 32% a 42% |
| Nova Iguaçu | 126 | 37% | 29% a 46% |
| Belford Roxo | 71 | 4% | 1% a 12% |

Belford Roxo publicou 71 extratos elegíveis no diário e registrou 52 contratos no PNCP no mesmo período.

Outros 6 municípios (Mesquita, Miguel Pereira, Quatis, Queimados, São João de Meriti e São Pedro da Aldeia) ficam fora da taxa porque o Querido Diário não tem o texto de nenhum diário deles, só o link para o PDF no site da prefeitura.

## Como funciona

```text
Querido Diário ──> diários (texto) ──> extratos de contrato ──> campos (regex ou LLM) ──┐
                                                                                        ├──> conciliação ──> painel
PNCP ──> órgãos municipais de cada cidade ──> contratos de cada órgão ──────────────────┘
```

1. Ingestão (`qd.py`, `pncp.py`): download com cache em disco, retentativa e espera quando a API limita o ritmo.
2. Segmentação (`segment.py`): cada extrato começa em "EXTRATO DO/DE CONTRATO" e vai até o próximo "EXTRATO".
3. Extração (`regex_baseline.py`, `llm.py`): um baseline de regex, o Claude Opus 5.5 e um modelo gratuito (Nemotron 3.5) pelo OpenRouter, com saída estruturada no mesmo esquema (`schema.py`). As respostas dos LLMs ficam em cache, com custo e latência de cada chamada.
4. Conciliação (`match.py`): mesmo município, valor a 1% e data a 60 dias; o nome da contratada (ou o CNPJ) decide entre casado e provável. As regras estão na [ADR 0005](docs/adr/0005-regras-de-conciliacao.md).
5. Avaliação (`evaluation.py`): F1 por campo contra um conjunto ouro de 100 trechos e precisão do casamento numa amostra de 100 pares conferida à mão (seção [Avaliação](#avaliação)).

## O que deu errado no caminho

Cada caso abaixo virou um teste.

A taxa depende muito da extração do nome. Em Cordeiro, o nome da contratada engolia o "CONTRATO N.º 233/2025" da linha seguinte, e a taxa passou de 8% para 52% depois da correção. Em Quissamã as partes vêm em "Celebrado entre o Município e a empresa X", sem rótulo (de 6% para 89%). Em Macaé o nome vinha grudado em "Macaé, 07 de Outubro de 2025" (de 56% para 69%).

Valores redondos casavam por coincidência: R$ 24.000,00 batia com contratos de outras empresas. Quando os dois nomes existem e são diferentes, o par agora é descartado.

O D.O.Rio repete no meio do texto a assinatura digital da gráfica municipal, com o CNPJ dela, e o regex pegava esse CNPJ como se fosse o da contratada. A segmentação tira esse cabeçalho de página.

As duas APIs têm armadilhas. O Querido Diário satura o total em 10.000 resultados e, desde dezembro de 2025, devolve parte dos links como `s3://` interno. O PNCP não filtra contratos por município, recusa períodos acima de 365 dias, devolve 204 sem corpo quando não há resultado e bloqueia por uns 27 s depois de 30 a 60 pedidos.

A máquina de desenvolvimento tem 4 GB de RAM. O Elasticsearch previsto no começo não coube, e a busca passou a usar o BM25 do DuckDB ([ADR 0004](docs/adr/0004-duckdb-no-lugar-do-elasticsearch.md)).

## Avaliação

A taxa de 31% saiu da extração por **regex**. Para saber o quanto confiar nela, montei um conjunto ouro de 100 trechos sorteados entre os municípios (40 no dev, 60 no teste) e comparei três extratores: o regex, o Claude Opus 5.5 e um modelo gratuito do OpenRouter (Nemotron 3.5).

F1 por campo:

| Campo | Regex (teste, 60) | Nemotron grátis (teste, 60) | Regex (teste, 45) | Opus 5.5 (teste, 45) | Regex (dev, 40) | Opus 5.5 (dev, 40) | Nemotron grátis (dev, 40) |
|---|---:|---:|---:|---:|---:|---:|---:|
| tipo | 0,93 | 0,98 | 0,93 | 1,00 | 0,95 | 0,97 | 0,90 |
| número do contrato | 0,78 | 0,84 | 0,77 | 0,94 | 0,80 | 0,89 | 0,82 |
| processo | 0,82 | 0,82 | 0,80 | 0,90 | 0,73 | 0,84 | 0,80 |
| nome da contratada | 0,80 | 0,94 | 0,76 | 0,99 | 0,74 | 0,91 | 0,89 |
| CNPJ da contratada | 0,86 | 0,93 | 0,86 | 1,00 | 0,60 | 0,91 | 0,71 |
| objeto | 0,95 | 0,97 | 0,93 | 0,98 | 0,89 | 0,99 | 0,99 |
| valor | 0,91 | 0,96 | 0,88 | 0,96 | 0,83 | 0,93 | 0,95 |
| data de assinatura | 0,70 | 0,23 | 0,70 | 0,97 | 0,66 | 0,96 | 0,23 |

Os LLMs foram avaliados antes da anonimização dos dados pessoais. Refiz o regex depois: no teste nada mudou; no dev o tipo foi de 0,88 para 0,95 e o objeto de 0,91 para 0,89. O tipo subiu porque o regex tomava qualquer CPF no texto como sinal de contratação temporária.

O Opus só processou 45 dos 60 trechos do teste, então a comparação com ele usa esses 45 nos dois lados. O CNPJ aparece em poucos trechos (5 no dev, 10 a 14 no teste), e o F1 dele varia muito com um acerto a mais ou a menos.

| Extrator | Custo por documento | Latência p50 | Latência p95 |
|---|---:|---:|---:|
| Regex | zero | instantâneo | instantâneo |
| Opus 5.5 | US$ 0,014 | 4,9 s | 14,9 s |
| Nemotron grátis | zero | 2,2 s | 148 s |
| Qwen2.5-1.5B + LoRA (T4) | zero | 18 s | 28 s |

![F1 por campo: regex, Qwen sem ajuste e Qwen com QLoRA](docs/extratores_f1.png)

O que os números dizem:

- O Opus ganha do regex em todos os campos. A maior diferença é a data de assinatura (0,97 contra 0,70): o regex pega a primeira data que aparece, que muitas vezes é o início da vigência.
- Os campos que decidem o casamento com o PNCP são o nome e o valor. No teste, o regex acerta 0,80 do nome e 0,91 do valor. É uma base razoável para a taxa, mas parte dos 31% pode vir de extração errada e não de contrato que falta no portal.
- O Nemotron grátis acerta o valor e o objeto tão bem quanto o Opus e, no teste, passa o regex em nome (0,94 contra 0,80) e valor (0,96 contra 0,91), mas quase sempre erra a data (0,23 no dev e no teste). Ele lê a data certa e erra a conversão: "04/11/2025" vira "0404-11-20" e "24/06/2026" vira "2462-06-24". O esquema aceita qualquer data válida, então esse erro passa. Uma checagem de faixa de ano resolveria.
- Um Qwen2.5-1.5B ajustado com QLoRA nos 289 trechos de treino, em 18 minutos numa T4 gratuita do Colab, passou o regex em todos os campos do teste: data 0,92, nome 0,93, valor 0,99 e CNPJ 1,00, sem nenhuma resposta fora do JSON. O mesmo Qwen sem ajuste ficou entre 0,03 e 0,12 em todos os campos, porque devolveu JSON fora do esquema em 58 dos 60 trechos ([`notebooks/previsoes_test.ipynb`](notebooks/previsoes_test.ipynb), que também confirmou o F1 do adaptador campo a campo). No dev ficou abaixo do Opus na data (0,88 contra 0,96) e no nome (0,86 contra 0,91), sem custo por documento, mas leva 18 s por trecho. O adaptador está em [juan1211/lacuna-extrator-qwen2.5-1.5b-lora](https://huggingface.co/juan1211/lacuna-extrator-qwen2.5-1.5b-lora) e o treino em [`notebooks/treino_qlora.ipynb`](notebooks/treino_qlora.ipynb).
- Em Cordeiro, um extrato diz "R$ 660,00 (seiscentos e sessenta mil reais)". Os três extratores leram 660,00. O valor certo era o do extenso.

**Precisão do casamento.** Dos 100 pares casados conferidos à mão em `data/gold/casamentos.csv`, 83 estão certos (precisão de 83%, IC 95% de 74% a 89%). Quando o Lacuna diz que achou o contrato no PNCP, acerta em cerca de 4 de cada 5 casos. Um par errado conta como casado, então a parcela real sem par pode ser maior que a medida. Fica ainda o erro do outro lado: extratos que deveriam casar e não casaram, que a precisão não mede.

**Como o conjunto ouro foi rotulado.** Um LLM (Claude) escreveu um rascunho de cada trecho seguindo o [guia de anotação](docs/guia_anotacao.md), sem ver a saída dos extratores, e eu revisei cada um à mão contra o texto, decidindo os casos ambíguos. O rascunho vem da mesma família do Opus, o que pode favorecer o Opus na comparação; os números dele devem ser lidos com essa ressalva.

Para reproduzir:

```bash
dxp avaliar --extrator regex --split test
dxp avaliar --extrator llm --split dev
dxp llm-fila --extrator llm-gratis --split dev   # modelo gratuito, sem custo
dxp avaliar --extrator llm-gratis --split dev
dxp llm-fila --extrator llm-gratis --split test
dxp avaliar --extrator llm-gratis --split test
dxp precisao
```

## Qwen nos 3.877 extratos

O Qwen ajustado leu todos os extratos em 55 minutos, em lote, numa sessão gratuita do Kaggle com duas T4 ([`notebooks/inferencia_qwen.ipynb`](notebooks/inferencia_qwen.ipynb)). Sete respostas vieram com JSON quebrado: valor no formato brasileiro (`820.068.00`), aspas dentro do nome, aspas curvas e barra solta. O leitor de JSON passou a consertar esses casos, e `dxp reler` refaz a leitura das respostas gravadas sem rodar o modelo de novo. Ficaram zero respostas inválidas.

Olhando os erros do Qwen no conjunto ouro, o principal é o nome: o modelo reescreve em vez de copiar, às vezes puxando para o inglês ("TOURISM", "TECHNOLOGIA"). Daí saiu o extrator `qwen-verificado`, que confere a saída contra o próprio texto:

- o nome é trocado pelo trecho mais parecido do texto (similaridade de pelo menos 0,85, juntando palavras quebradas por hífen no fim da linha);
- valor e data só ficam se aparecem no texto; se não aparecem, entra o do regex quando ele aparece, e senão o campo fica vazio.

No conjunto ouro, o F1 do nome subiu de 0,86 para 0,88 no dev e de 0,93 para 0,96 no teste, e nenhum outro campo mudou. A regra foi escolhida no dev e só depois medida no teste. Duas outras checagens, do processo e do número do contrato, pioraram ou não mudaram nada no dev e ficaram de fora. Nos 3.877 extratos, a verificação ancorou 211 nomes e tirou 16 datas e 15 valores que não estavam no texto.

| Extração | Elegíveis | Casados | Sem par | Taxa de casamento (IC 95%) |
|---|---|---|---|---|
| regex | 2.649 | 1.676 | 832 | 63,3% (61,4 a 65,1) |
| Qwen ajustado | 2.536 | 1.747 | 693 | 68,9% (67,1 a 70,7) |
| Qwen verificado | 2.533 | 1.758 | 688 | 69,4% (67,6 a 71,2) |

Com a leitura do Qwen, a parcela sem par cai de 31% para 27%. Esse número ainda não substitui o oficial: falta conferir à mão 100 pares casados com o Qwen (`data/gold/casamentos_qwen.csv`), como foi feito com o regex.

Os trechos em que regex e Qwen discordam são os que mais ensinam ao modelo. `dxp fila-treino` sorteia 150 deles, fora do treino e do conjunto ouro, já com o rascunho do Qwen, para a segunda rodada de rótulos.

```bash
dxp reler                                      # relê as respostas gravadas do Qwen
dxp avaliar --extrator qwen-verificado --split test
dxp comparar                                   # regex, Qwen e Qwen verificado nos 3.877
dxp fila-treino                                # data/treino/fila_rodada2.jsonl
```

## Limitações

A taxa oficial usa a extração por regex. Pelo conjunto ouro, o regex erra cerca de um em cada cinco nomes, então parte dos 31% pode ser erro de extração.

Só entram extratos com o cabeçalho padrão; Sumidouro, por exemplo, quase não o usa. A contratação temporária de pessoal (1.216 extratos, quase todos de Saquarema) fica fora, porque não vai para o PNCP.

## Como rodar

Python 3.12.

```bash
python -m venv .venv
source .venv/bin/activate        # no Windows: .venv\Scripts\activate
pip install -e ".[dev,app]"
streamlit run app/streamlit_app.py
```

O painel usa os dados já incluídos em `app/data/`. Para refazer tudo a partir das APIs (algumas horas, por causa do limite do PNCP):

```bash
dxp qd-download && dxp pncp-download
dxp atos && dxp cobertura && dxp conciliar
dxp anonimizar
```

Avaliação:

```bash
dxp amostra                      # sorteia os 100 trechos do conjunto ouro
python app/anotar_gradio.py      # revisa os rótulos, seguindo docs/guia_anotacao.md
dxp llm-fila --split dev         # extrai o dev com o LLM (OPENROUTER_API_KEY no .env)
dxp avaliar --extrator regex     # F1 por campo no dev
dxp avaliar --extrator llm
dxp concordancia               # regex x LLM nos trechos com resposta em cache
dxp precisao                     # depois de preencher data/gold/casamentos.csv
```

## Testes

```bash
pytest
```

São 497 testes, e nenhum acessa a internet: as APIs são simuladas com respostas gravadas. Um deles roda a CLI de ponta a ponta num diretório temporário, e três abrem os apps Streamlit sem navegador.

## Decisões

- [0001: recorte no RJ, out/2025 a set/2026, e municípios sem texto](docs/adr/0001-recorte-estado-periodo.md)
- [0002: Claude Opus 5.5 pelo OpenRouter na extração](docs/adr/0002-escolha-do-llm.md)
- [0003: índice próprio no Elasticsearch, substituída pela 0004](docs/adr/0003-elasticsearch-alem-da-busca-do-qd.md)
- [0004: BM25 no DuckDB no lugar do Elasticsearch](docs/adr/0004-duckdb-no-lugar-do-elasticsearch.md)
- [0005: regras de conciliação](docs/adr/0005-regras-de-conciliacao.md)

## Fontes

Querido Diário (Open Knowledge Brasil) e API de consultas do PNCP. Nenhuma das duas declara licença para os dados. O repositório não redistribui o dado bruto; guarda só contagens e os trechos de extratos usados no painel.
