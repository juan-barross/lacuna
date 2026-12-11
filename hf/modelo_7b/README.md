---
base_model: Qwen/Qwen2.5-7B-Instruct
library_name: peft
license: apache-2.0
language:
- pt
pipeline_tag: text-generation
tags:
- lora
- information-extraction
- structured-output
- public-procurement
---

# Lacuna: extrator de extratos de contrato (Qwen2.5-7B + LoRA)

Adaptador LoRA que faz o Qwen2.5-7B-Instruct ler um extrato de contrato publicado em diário oficial municipal e devolver um JSON com tipo, número do contrato, processo, contratada, CNPJ, objeto, valor e data de assinatura.

Ele é o extrator do [Lacuna](https://github.com/juan-barross/lacuna), que procura cada extrato de contrato dos diários de municípios do RJ entre os contratos registrados no PNCP. Substitui a primeira versão, [juan1211/lacuna-extrator-qwen2.5-1.5b-lora](https://huggingface.co/juan1211/lacuna-extrator-qwen2.5-1.5b-lora).

## Uso

O código usa o prompt e o esquema do Lacuna (`pip install git+https://github.com/juan-barross/lacuna`).

```python
import torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer

from dxp.llm import local_messages, parse_answer

base = "Qwen/Qwen2.5-7B-Instruct"
adapter = "juan1211/lacuna-extrator-qwen2.5-7b-lora"
tok = AutoTokenizer.from_pretrained(adapter)
model = AutoModelForCausalLM.from_pretrained(base, dtype=torch.bfloat16, device_map="auto")
model = PeftModel.from_pretrained(model, adapter).merge_and_unload()

texto = "EXTRATO DO CONTRATO Nº 009/2026 ..."
inputs = tok.apply_chat_template(
    local_messages(texto), add_generation_prompt=True, return_tensors="pt", return_dict=True
).to(model.device)
out = model.generate(**inputs, max_new_tokens=1024, do_sample=False)
answer = tok.decode(out[0, inputs["input_ids"].shape[1] :], skip_special_tokens=True)
ato = parse_answer(answer)
```

Use `max_new_tokens=1024`. Com 512, a resposta é cortada quando o objeto do contrato é longo e o JSON fica inválido.

## Dados de treino

São 438 trechos de extratos de 13 municípios do RJ, dos diários indexados pelo [Querido Diário](https://queridodiario.ok.org.br/) entre 2025 e 2026:

- 289 da primeira rodada, rotulados pelo Claude seguindo o [guia de anotação](https://github.com/juan-barross/lacuna/blob/main/docs/guia_anotacao.md);
- 149 da segunda rodada, sorteados entre os trechos em que regex e Qwen discordavam, rascunhados pelo Qwen 1,5B e revisados à mão.

Termo de colaboração ou de fomento com organização da sociedade civil (Lei 13.019) é rotulado como `outro`, mesmo quando o título diz "extrato do contrato". Nenhum trecho do conjunto ouro entra no treino, nem pelo texto nem pelo identificador.

## Treino

LoRA em bf16, sem quantização, numa H100 da [Modal](https://modal.com): r=32, alpha=64 e dropout 0,05 nas sete projeções de atenção e MLP. Foram 2 épocas com taxa de aprendizado 2e-4 e cosseno, 5 passos de aquecimento, batch 1 com acumulação de 16 e perda só na resposta. O treino levou 6,7 min. Com batch 4, as sequências com preenchimento davam perda NaN no segundo passo; batch 1 resolveu.

Versões: torch 2.14.1, transformers 5.22.1, peft 0.21.2, trl 1.17.1. O script está em [`scripts/modal_treino.py`](https://github.com/juan-barross/lacuna/blob/main/scripts/modal_treino.py).

## Avaliação

Acertos por campo no conjunto de teste do Lacuna: 60 trechos revisados à mão, medidos uma vez, depois de todas as escolhas feitas no dev de 40 trechos.

| Campo | Regex | Qwen2.5-1.5B + QLoRA | Este modelo | de |
|---|---:|---:|---:|---:|
| tipo | 56 | 59 | 59 | 60 |
| número do contrato | 42 | 53 | 55 | 57 |
| processo | 42 | 53 | 53 | 55 |
| nome da contratada | 45 | 53 | 57 | 57 |
| CNPJ | 12 | 14 | 14 | 14 |
| objeto | 55 | 56 | 57 | 58 |
| valor | 52 | 56 | 55 | 56 |
| data de assinatura | 33 | 48 | 50 | 52 |
| **total** | **337** | **392** | **400** | **409** |

Nenhuma resposta saiu fora do JSON no dev nem no teste. Gerando em lotes de 32 com o adaptador fundido ao modelo, os 3.877 extratos do Lacuna levaram 24 minutos numa H100, 0,38 s por trecho, e as respostas foram idênticas às geradas um por vez num piloto de 64 trechos.

## Limitações

- O rascunho dos rótulos veio do Claude e do próprio Qwen. A comparação pode favorecer modelos que escrevem parecido.
- Os 13 municípios do treino são os mesmos da avaliação. Em diários com outro formato, o desempenho deve cair.
- Treino e avaliação usam os dados anonimizados: nas contratações temporárias o nome virou `Pessoa XXXXXX`.
- O teste é pequeno. Treinar de novo com a mesma configuração mudou o resultado no dev em 1 campo, então diferenças desse tamanho são ruído.
- Extrato sem par no PNCP indica que a informação não chegou ao portal federal. Não diz nada sobre a legalidade do contrato.
