# Lacuna

[![ci](https://github.com/juan-barross/lacuna/actions/workflows/ci.yml/badge.svg)](https://github.com/juan-barross/lacuna/actions/workflows/ci.yml)

Um em cada quatro extratos de contrato publicados nos diários oficiais de 13 municípios do RJ não tem registro correspondente no Portal Nacional de Contratações Públicas (PNCP).

O Lacuna lê os diários pelo [Querido Diário](https://queridodiario.ok.org.br/), separa os extratos de contrato, extrai empresa, CNPJ, valor e data com um Qwen2.5-7B ajustado, e procura cada extrato entre os contratos que as prefeituras registraram no [PNCP](https://pncp.gov.br/). Um extrato sem par é tratado como lacuna de dados: ele mostra que a informação não chegou ao portal federal e não diz nada sobre a legalidade do contrato.

- [Ajuste fino](#ajuste-fino): o Qwen2.5-7B com LoRA acerta 400 de 409 campos no teste, contra 337 do regex e 397 do Claude Opus 5.5. O treino leva menos de 7 minutos numa H100 da Modal.
- [Rodar o painel](#como-rodar): a taxa por município, com `streamlit run app/streamlit_app.py` e os dados já incluídos no repositório.
- [Explorar os extratores](https://huggingface.co/spaces/juan1211/lacuna-extrator): os 60 trechos de teste, com o que o regex e o Qwen2.5-1.5B da primeira rodada leram em cada campo.

![Painel do Lacuna](docs/painel.jpg)

## Resultado

O período vai de outubro de 2025 a setembro de 2026. Foram lidos 3.877 extratos de contrato, dos quais 2.524 são elegíveis (contrato com fornecedor e valor identificados), e baixados 8.373 contratos municipais do PNCP.

| | Extratos | % |
|---|---:|---:|
| Com par no PNCP | 1.780 | 71% |
| Provável (valor e data batem, o nome não confirma) | 83 | 3% |
| Sem par no PNCP | 661 | 26% |

A parcela com par é 70,5%, com intervalo de confiança de 95% de 68,7% a 72,3% (Wilson).

Por município:

| Município | Elegíveis | Com par | IC 95% |
|---|---:|---:|---|
| São José do Vale do Rio Preto | 435 | 95% | 93% a 97% |
| Quissamã | 125 | 92% | 86% a 96% |
| Angra dos Reis | 19 | 84% | 62% a 94% |
| Saquarema | 473 | 79% | 75% a 82% |
| Macaé | 563 | 78% | 74% a 81% |
| Casimiro de Abreu | 22 | 68% | 47% a 84% |
| Cordeiro | 142 | 63% | 55% a 71% |
| Armação dos Búzios | 31 | 58% | 41% a 74% |
| Niterói | 190 | 50% | 44% a 58% |
| Rio de Janeiro | 349 | 44% | 39% a 49% |
| Nova Iguaçu | 121 | 41% | 33% a 50% |
| Belford Roxo | 53 | 6% | 2% a 15% |
| Sumidouro | 1 | 0% | 0% a 79% |

Belford Roxo publicou 53 extratos elegíveis no diário e registrou 52 contratos no PNCP no mesmo período, mas só 3 extratos têm par no portal.

Outros 6 municípios (Mesquita, Miguel Pereira, Quatis, Queimados, São João de Meriti e São Pedro da Aldeia) ficam fora da taxa porque o Querido Diário não tem o texto de nenhum diário deles, só o link para o PDF no site da prefeitura.

## Como funciona

```text
Querido Diário ──> diários (texto) ──> extratos de contrato ──> campos (Qwen 7B)    ──┐
                                                                                        ├──> conciliação ──> painel
PNCP ──> órgãos municipais de cada cidade ──> contratos de cada órgão ──────────────────┘
```

1. Ingestão (`qd.py`, `pncp.py`): download com cache em disco, retentativa e espera quando a API limita o ritmo.
2. Segmentação (`segment.py`): cada extrato começa em "EXTRATO DO/DE CONTRATO" e vai até o próximo "EXTRATO".
3. Extração (`local_model.py`, `regex_baseline.py`, `llm.py`): o Qwen2.5-7B ajustado lê cada extrato e devolve JSON no esquema de `schema.py`. O regex, o Claude Opus 5.5 e um modelo gratuito do OpenRouter servem de comparação.
4. Conciliação (`match.py`): mesmo município, valor a 1% e data a 60 dias; o nome da contratada (ou o CNPJ) decide entre casado e provável. As regras estão na [ADR 0005](docs/adr/0005-regras-de-conciliacao.md).
5. Avaliação (`evaluation.py`): acertos e F1 por campo contra um conjunto ouro de 100 trechos revisados à mão (seção [Ajuste fino](#ajuste-fino)).

## O que deu errado no caminho

Cada caso abaixo virou um teste.

A taxa depende muito da extração do nome. Em Cordeiro, o nome da contratada engolia o "CONTRATO N.º 233/2025" da linha seguinte, e a taxa passou de 8% para 52% depois da correção. Em Quissamã as partes vêm em "Celebrado entre o Município e a empresa X", sem rótulo (de 6% para 89%). Em Macaé o nome vinha grudado em "Macaé, 07 de Outubro de 2025" (de 56% para 69%).

Valores redondos casavam por coincidência: R$ 24.000,00 batia com contratos de outras empresas. Quando os dois nomes existem e são diferentes, o par agora é descartado.

O D.O.Rio repete no meio do texto a assinatura digital da gráfica municipal, com o CNPJ dela, e o regex pegava esse CNPJ como se fosse o da contratada. A segmentação tira esse cabeçalho de página.

As duas APIs têm armadilhas. O Querido Diário satura o total em 10.000 resultados e, desde dezembro de 2025, devolve parte dos links como `s3://` interno. O PNCP não filtra contratos por município, recusa períodos acima de 365 dias, devolve 204 sem corpo quando não há resultado e bloqueia por uns 27 s depois de 30 a 60 pedidos.

A máquina de desenvolvimento tem 4 GB de RAM. O Elasticsearch previsto no começo não coube, e a busca passou a usar o BM25 do DuckDB ([ADR 0004](docs/adr/0004-duckdb-no-lugar-do-elasticsearch.md)).

## Ajuste fino

O conjunto ouro tem 100 trechos sorteados entre os municípios e revisados à mão: 40 no dev, usados para escolher o treino, e 60 no teste, medidos uma vez só no fim. Cada trecho tem 8 campos, e o teste soma 409 decisões de campo.

| Campo | Regex | Qwen2.5-1.5B | Qwen2.5-7B | Opus 5.5 | de |
|---|---:|---:|---:|---:|---:|
| tipo | 56 | 59 | 59 | 59 | 60 |
| número do contrato | 42 | 53 | 55 | 52 | 57 |
| processo | 42 | 53 | 53 | 51 | 55 |
| nome da contratada | 45 | 53 | 57 | 57 | 57 |
| CNPJ | 12 | 14 | 14 | 14 | 14 |
| objeto | 55 | 56 | 57 | 58 | 58 |
| valor | 52 | 56 | 55 | 54 | 56 |
| data de assinatura | 33 | 48 | 50 | 52 | 52 |
| **total** | **337** | **392** | **400** | **397** | **409** |

![F1 por campo: regex, Qwen sem ajuste e Qwen com QLoRA](docs/extratores_f1.png)

Como cheguei ao 7B:

- **Primeira rodada.** Um Qwen2.5-1.5B com QLoRA, treinado em 289 trechos numa T4 gratuita do Colab em 18 minutos, passou o regex em todos os campos. O mesmo modelo sem ajuste devolveu JSON fora do esquema em 58 dos 60 trechos.
- **Segunda rodada.** Mais 149 trechos onde regex e Qwen discordavam, rascunhados pelo próprio Qwen e revisados à mão. São 438 trechos de treino no total.
- **Modal.** O treino passou para uma H100 na Modal, com LoRA r32 em bf16, sem quantização ([`scripts/modal_treino.py`](scripts/modal_treino.py)). O 7B com 2 épocas ganhou 5 campos do 1,5B no dev e nenhum campo piorou, que era a regra para trocar de modelo.
- **Dois problemas que o dev mostrou.** Três rótulos de treino marcavam termo de colaboração com OSC (Lei 13.019) como contrato, e o modelo errava 7 campos num trecho assim. Viraram `outro`, como diz o [guia de anotação](docs/guia_anotacao.md). E o limite de 512 tokens de saída cortava a resposta quando o objeto era longo; subiu para 1.024.
- **Previsão em massa.** Os 3.877 extratos levaram 24 minutos numa H100, em lotes de 32, por cerca de US$ 2. Num piloto com os 64 trechos mais longos, as respostas em lote foram idênticas às geradas um por vez.

O adaptador está em [juan1211/lacuna-extrator-qwen2.5-7b-lora](https://huggingface.co/juan1211/lacuna-extrator-qwen2.5-7b-lora). A primeira versão, de 1,5B, continua em [juan1211/lacuna-extrator-qwen2.5-1.5b-lora](https://huggingface.co/juan1211/lacuna-extrator-qwen2.5-1.5b-lora), com o treino em [`notebooks/treino_qlora.ipynb`](notebooks/treino_qlora.ipynb).

Os 9 erros que sobram no teste são casos difíceis: texto embaralhado na conversão do PDF, contrato com dois locadores e prefixo no número do contrato. Em Cordeiro, um extrato diz "R$ 660,00 (seiscentos e sessenta mil reais)", e todos os extratores leram 660,00; o valor certo era o do extenso.

**O 7B contra um modelo de fronteira.** Depois do ajuste, medi o Claude Opus 5.5 nos mesmos 60 trechos, só com as regras do prompt de `llm.py` e sem ver o gabarito. Ele rodou numa sessão do Claude Code, não pela API, e as respostas estão em [`reports/opus55/atos.jsonl`](reports/opus55/atos.jsonl). O Opus acertou 397 campos e o 7B, 400. O F1 médio foi 0,966 contra 0,979, porque o Opus também preenche campos que o gabarito deixa vazios.

O Opus acertou mais datas (52 contra 50) e objetos (58 contra 57). Ele perde nas convenções do gabarito, que o 7B aprendeu no treino, mesmo com o rascunho do gabarito tendo sido escrito por um Claude. O gabarito tira o "CTO" do número ("073/2026") e mantém o "SEI" no processo ("SEI 018046/2026"); o Opus fez o contrário nos dois casos. Num termo aditivo, ele marcou `outro` corretamente, mas preencheu os campos, que o gabarito deixa vazios. Com 60 trechos, uma diferença de 3 campos não diz qual modelo é melhor. O que ela mostra é que um 7B ajustado em 438 exemplos chega ao nível de um modelo de fronteira nessa tarefa, por uma fração do custo.

**Como o conjunto ouro foi rotulado.** Um LLM (Claude) escreveu um rascunho de cada trecho seguindo o guia de anotação, sem ver a saída dos extratores, e eu revisei cada um à mão contra o texto, decidindo os casos ambíguos.

**Leitura e taxa.** A taxa depende da extração:

| Extração | Elegíveis | Com par | Sem par | Taxa (IC 95%) |
|---|---:|---:|---:|---|
| regex | 2.649 | 1.676 | 832 | 63,3% (61,4 a 65,1) |
| Qwen2.5-1.5B | 2.536 | 1.747 | 693 | 68,9% (67,1 a 70,7) |
| Qwen2.5-7B | 2.524 | 1.780 | 661 | 70,5% (68,7 a 72,3) |

Com o regex, parte dos extratos ficava sem par por erro de leitura do nome ou do valor. A precisão do casamento com a leitura do 7B ainda precisa ser conferida à mão numa amostra de pares.

### Comparação com LLMs de API

Antes do ajuste fino, comparei o regex com o Claude Opus 5.5 e com um modelo gratuito do OpenRouter (Nemotron 3.5). F1 por campo no teste:

| Campo | Regex (60) | Nemotron grátis (60) | Regex (45) | Opus 5.5 (45) |
|---|---:|---:|---:|---:|
| tipo | 0,93 | 0,98 | 0,93 | 1,00 |
| número do contrato | 0,78 | 0,84 | 0,77 | 0,94 |
| processo | 0,82 | 0,82 | 0,80 | 0,90 |
| nome da contratada | 0,80 | 0,94 | 0,76 | 0,99 |
| CNPJ da contratada | 0,86 | 0,93 | 0,86 | 1,00 |
| objeto | 0,95 | 0,97 | 0,93 | 0,98 |
| valor | 0,91 | 0,96 | 0,88 | 0,96 |
| data de assinatura | 0,70 | 0,23 | 0,70 | 0,97 |

O Opus só processou 45 dos 60 trechos do teste, então a comparação com ele usa esses 45 nos dois lados. O Nemotron lê a data certa e erra a conversão: "04/11/2025" vira "0404-11-20". O regex pega a primeira data do texto, que muitas vezes é o início da vigência.

| Extrator | Custo por documento | Latência p50 |
|---|---:|---:|
| Regex | zero | instantâneo |
| Opus 5.5 | US$ 0,014 | 4,9 s |
| Nemotron grátis | zero | 2,2 s |
| Qwen2.5-7B + LoRA, em lote na H100 | cerca de US$ 0,0005 | 0,38 s |

Para reproduzir:

```bash
dxp avaliar --extrator regex --split test
modal run scripts/modal_treino.py::main --smoke              # teste rápido do treino
modal run --detach scripts/modal_treino.py::main --epocas 2 --final
modal run --detach scripts/modal_treino.py::prever_atos      # os 3.877 extratos
dxp conciliar --extrator qwen
```

## Limitações

Só entram extratos com o cabeçalho padrão; Sumidouro, por exemplo, quase não o usa. A contratação temporária de pessoal (1.199 extratos, quase todos de Saquarema) fica fora, porque não vai para o PNCP.

A precisão do casamento com o PNCP ainda não foi medida com a leitura do 7B. Um par errado conta como casado, então a parcela real sem par pode ser maior que a medida.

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

São 502 testes, e nenhum acessa a internet: as APIs são simuladas com respostas gravadas. Um deles roda a CLI de ponta a ponta num diretório temporário, e três abrem os apps Streamlit sem navegador.

## Decisões

- [0001: recorte no RJ, out/2025 a set/2026, e municípios sem texto](docs/adr/0001-recorte-estado-periodo.md)
- [0002: Claude Opus 5.5 pelo OpenRouter na extração](docs/adr/0002-escolha-do-llm.md)
- [0003: índice próprio no Elasticsearch, substituída pela 0004](docs/adr/0003-elasticsearch-alem-da-busca-do-qd.md)
- [0004: BM25 no DuckDB no lugar do Elasticsearch](docs/adr/0004-duckdb-no-lugar-do-elasticsearch.md)
- [0005: regras de conciliação](docs/adr/0005-regras-de-conciliacao.md)

## Fontes

Querido Diário (Open Knowledge Brasil) e API de consultas do PNCP. Nenhuma das duas declara licença para os dados. O repositório não redistribui o dado bruto; guarda só contagens e os trechos de extratos usados no painel.
