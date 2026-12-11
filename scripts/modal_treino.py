import json
import math
import os
import sys
import time
from datetime import date
from pathlib import Path

import modal

PROJETO = Path(__file__).resolve().parent.parent
RAIZ = "/root/lacuna"
SAIDA = "/saida"
CACHE = "/cache"
TIMEOUT = 3 * 60 * 60

app = modal.App("lacuna-treino")
volume = modal.Volume.from_name("lacuna-treino", create_if_missing=True)
cache = modal.Volume.from_name("lacuna-hf-cache", create_if_missing=True)
image = (
    modal.Image.debian_slim(python_version="3.12")
    .pip_install(
        "torch==2.14.1",
        "transformers==5.22.1",
        "peft==0.21.2",
        "trl==1.17.1",
        "accelerate==1.15.0",
        "datasets==5.1.0",
        "pydantic>=2.7",
        "httpx>=0.27",
        "pyarrow>=16",
        "duckdb>=1.1",
    )
    .env({"HF_HOME": CACHE})
    .add_local_dir(PROJETO / "src", f"{RAIZ}/src")
    .add_local_dir(PROJETO / "data" / "treino", f"{RAIZ}/data/treino")
    .add_local_dir(PROJETO / "data" / "gold", f"{RAIZ}/data/gold")
    .add_local_file(PROJETO / "app" / "data" / "atos.parquet", f"{RAIZ}/app/data/atos.parquet")
)

LORA_ALVOS = ["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"]


@app.function(image=image, volumes={CACHE: cache}, timeout=TIMEOUT)
def baixar(base: str) -> None:
    from huggingface_hub import snapshot_download

    snapshot_download(base)
    cache.commit()


@app.function(gpu="H100", image=image, volumes={SAIDA: volume, CACHE: cache}, timeout=TIMEOUT)
def treinar(config: dict) -> dict:
    import torch
    from datasets import Dataset
    from peft import LoraConfig
    from transformers import AutoModelForCausalLM, AutoTokenizer
    from trl import SFTConfig, SFTTrainer

    os.chdir(RAIZ)
    sys.path.insert(0, f"{RAIZ}/src")

    from dxp.evaluation import score
    from dxp.files import read_jsonl
    from dxp.llm import PROMPT_VERSION, local_messages
    from dxp.local_model import LocalExtractor
    from dxp.schema import Ato

    run = config["run"]
    smoke = config["smoke"]
    dados = Path(RAIZ) / "data"

    def exemplo(row):
        alvo = json.dumps(Ato.model_validate(row).model_dump(mode="json"), ensure_ascii=False)
        return {"prompt": local_messages(row["text"]), "completion": [{"role": "assistant", "content": alvo}]}

    treino = read_jsonl(dados / "treino/rotulos_claude.jsonl")
    rodada2 = dados / "treino/rotulos_rodada2.jsonl"
    if rodada2.exists():
        treino += read_jsonl(rodada2)
    ouro = {split: read_jsonl(dados / f"gold/{split}.jsonl") for split in ("dev", "test")}
    assert len({r["ato_id"] for r in treino}) == len(treino), "trecho repetido no treino"
    assert not {r["text"] for r in treino} & {r["text"] for g in ouro.values() for r in g}, (
        "trecho do ouro no treino"
    )
    if smoke:
        treino = treino[:16]
        ouro = {split: rows[:6] for split, rows in ouro.items()}
    splits = ("dev", "test") if config["final"] else ("dev",)
    ds = Dataset.from_list([exemplo(r) for r in treino])
    dev_ds = Dataset.from_list([exemplo(r) for r in ouro["dev"]])

    torch.manual_seed(config["seed"])
    tok = AutoTokenizer.from_pretrained(config["base"])
    tamanhos = [
        len(tok.apply_chat_template(e["prompt"] + e["completion"], return_dict=True)["input_ids"]) for e in ds
    ]
    assert max(tamanhos) <= config["max_length"], f"exemplo com {max(tamanhos)} tokens passa do limite"
    model = AutoModelForCausalLM.from_pretrained(
        config["base"], dtype=torch.bfloat16, device_map={"": 0}, attn_implementation="sdpa"
    )
    gpu = torch.cuda.get_device_name()
    print(gpu, f"{len(ds)} exemplos, máximo {max(tamanhos)} tokens", flush=True)

    trainer = SFTTrainer(
        model=model,
        args=SFTConfig(
            output_dir=f"{SAIDA}/runs/{run}",
            seed=config["seed"],
            max_length=config["max_length"],
            bf16=True,
            gradient_checkpointing=True,
            gradient_checkpointing_kwargs={"use_reentrant": False},
            lr_scheduler_type="cosine",
            warmup_steps=5,
            logging_steps=1,
            report_to="none",
            eval_strategy="no" if smoke else "epoch",
            save_strategy="no",
            per_device_eval_batch_size=4,
            num_train_epochs=config["epocas"],
            learning_rate=config["lr"],
            per_device_train_batch_size=config["lote"],
            gradient_accumulation_steps=config["acumulacao"],
        ),
        train_dataset=ds,
        eval_dataset=dev_ds,
        processing_class=tok,
        peft_config=LoraConfig(
            task_type="CAUSAL_LM",
            r=config["r"],
            lora_alpha=2 * config["r"],
            lora_dropout=0.05,
            target_modules=LORA_ALVOS,
        ),
    )
    inicio = time.perf_counter()
    trainer.train()
    minutos_treino = round((time.perf_counter() - inicio) / 60, 1)
    trainer.model.save_pretrained(f"{SAIDA}/adapters/{run}")
    tok.save_pretrained(f"{SAIDA}/adapters/{run}")
    log = trainer.state.log_history
    normas = [r["grad_norm"] for r in log if "grad_norm" in r]
    assert not any(math.isnan(n) for n in normas), f"gradiente virou NaN: {normas}"
    perda_final = [r["loss"] for r in log if "loss" in r][-1]
    perda_dev = [round(r["eval_loss"], 4) for r in log if "eval_loss" in r]

    def avaliar(split):
        linhas = ouro[split]
        extrator = LocalExtractor(tok, trainer.model)
        campos = score(linhas, extrator)
        return {
            "f1": {campo: round(m["f1"], 3) for campo, m in campos.items()},
            "campos": campos,
            "uso": extrator.usage(f"{config['base']} + LoRA ({run})"),
            "respostas": [
                {"ato_id": r["ato_id"], "resposta": a.raw_output}
                for r, a in zip(linhas, extrator.answers, strict=True)
            ],
        }

    trainer.model.eval()
    resultados = {split: avaliar(split) for split in splits}

    relatorio = {
        "run": run,
        "data": str(date.today()),
        "prompt": PROMPT_VERSION,
        "config": config,
        "gpu": gpu,
        "exemplos_treino": len(ds),
        "minutos_treino": minutos_treino,
        "perda_final": perda_final,
        "perda_dev_por_epoca": perda_dev,
        "f1": {split: r["f1"] for split, r in resultados.items()},
        "erros_json": {split: r["uso"]["erros"] for split, r in resultados.items()},
    }
    pasta = Path(SAIDA) / "relatorios" / run
    pasta.mkdir(parents=True, exist_ok=True)
    (pasta / "relatorio.json").write_text(
        json.dumps(relatorio, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    for split, r in resultados.items():
        (pasta / f"{split}_campos.json").write_text(
            json.dumps(r["campos"], indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (pasta / f"{split}_respostas.jsonl").write_text(
            "".join(json.dumps(x, ensure_ascii=False) + "\n" for x in r["respostas"]), encoding="utf-8"
        )
    volume.commit()
    return relatorio


@app.function(gpu="H100", image=image, volumes={SAIDA: volume, CACHE: cache}, timeout=TIMEOUT)
def prever(base: str, adapter: str, limite: int, lote: int, nome: str) -> dict:
    from itertools import batched

    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer

    os.chdir(RAIZ)
    sys.path.insert(0, f"{RAIZ}/src")

    from dxp.cli import prediction_queue
    from dxp.files import append_jsonl, read_jsonl_or_empty
    from dxp.local_model import LocalExtractor
    from dxp.predictions import prediction_row

    saida = Path(SAIDA) / "previsoes" / f"{nome}.jsonl"
    feitos = {row["ato_id"] for row in read_jsonl_or_empty(saida)}
    fila = prediction_queue(Path(RAIZ) / "data")
    fila = [r for r in (fila[:limite] if limite else fila) if r["ato_id"] not in feitos]
    print(f"{len(fila)} trechos a prever, {len(feitos)} já feitos", flush=True)
    tok = AutoTokenizer.from_pretrained(base)
    model = AutoModelForCausalLM.from_pretrained(
        base, dtype=torch.bfloat16, device_map={"": 0}, attn_implementation="sdpa"
    )
    model = PeftModel.from_pretrained(model, f"{SAIDA}/adapters/{adapter}").merge_and_unload()
    model.eval()
    extrator = LocalExtractor(tok, model)
    inicio = time.perf_counter()
    feitos_agora = 0
    for grupo in batched(fila, lote):
        respostas = extrator.extract_batch([r["text"] for r in grupo])
        linhas = [prediction_row(r["ato_id"], a) for r, a in zip(grupo, respostas, strict=True)]
        append_jsonl(linhas, saida)
        volume.commit()
        feitos_agora += len(grupo)
        minutos = (time.perf_counter() - inicio) / 60
        print(f"{feitos_agora}/{len(fila)} em {minutos:.1f} min", flush=True)
    minutos = (time.perf_counter() - inicio) / 60
    return {
        "previsoes": feitos_agora,
        "minutos_geracao": round(minutos, 2),
        "segundos_por_trecho": round(60 * minutos / max(feitos_agora, 1), 2),
        "gpu": torch.cuda.get_device_name(),
    }


@app.local_entrypoint()
def prever_atos(
    adapter: str = "qwen2.5-7b-r32-e2-final",
    base: str = "Qwen/Qwen2.5-7B-Instruct",
    limite: int = 0,
    lote: int = 32,
    nome: str = "atos_7b",
    gpu: str = "H100",
):
    baixar.remote(base)
    resultado = prever.with_options(gpu=gpu).remote(base, adapter, limite, lote, nome)
    print(json.dumps(resultado, indent=2, ensure_ascii=False))


@app.local_entrypoint()
def main(
    run: str = "qwen2.5-7b-r32-e3-modal",
    base: str = "Qwen/Qwen2.5-7B-Instruct",
    r: int = 32,
    epocas: int = 3,
    lr: float = 2e-4,
    lote: int = 1,
    acumulacao: int = 16,
    seed: int = 2027,
    max_length: int = 2560,
    smoke: bool = False,
    final: bool = False,
    gpu: str = "H100",
):
    config = dict(
        run=run,
        base=base,
        r=r,
        epocas=epocas,
        lr=lr,
        lote=lote,
        acumulacao=acumulacao,
        seed=seed,
        max_length=max_length,
        smoke=smoke,
        final=final,
    )
    baixar.remote(base)
    relatorio = treinar.with_options(gpu=gpu).remote(config)
    print(json.dumps(relatorio, indent=2, ensure_ascii=False))
