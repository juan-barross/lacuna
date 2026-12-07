import json
import subprocess
import sys
import time
from pathlib import Path

REPO = "https://github.com/juan-barross/lacuna.git"
LIBS = [
    "accelerate==1.15.0",
    "datasets==5.1.0",
    "transformers==5.22.1",
    "peft==0.21.2",
    "trl==1.17.1",
    "bitsandbytes==0.50.2",
]
CODE = Path("/tmp/lacuna")
OUT = Path("/kaggle/working")
BASE = "Qwen/Qwen2.5-1.5B-Instruct"
CURRENT = "juan1211/lacuna-extrator-qwen2.5-1.5b-lora"
RUN = "qwen2.5-1.5b-r16-e3-rodada2"
SEED = 2027
MAX_LENGTH = 2048
TRAIN_FILES = ("data/treino/rotulos_claude.jsonl", "data/treino/rotulos_rodada2.jsonl")
LORA = dict(
    r=16,
    lora_alpha=32,
    lora_dropout=0.05,
    target_modules=["q_proj", "k_proj", "v_proj", "o_proj", "gate_proj", "up_proj", "down_proj"],
)
TRAINING = dict(
    num_train_epochs=3,
    learning_rate=2e-4,
    per_device_train_batch_size=2,
    gradient_accumulation_steps=8,
)


def run(*command: str) -> None:
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True)


start = time.time()
run("git", "clone", "-q", "--depth", "1", REPO, str(CODE))
run(sys.executable, "-m", "pip", "install", "-q", "-e", str(CODE), *LIBS)
sys.path.insert(0, str(CODE / "src"))

import bitsandbytes  # noqa: E402
import peft  # noqa: E402
import torch  # noqa: E402
import transformers  # noqa: E402
import trl  # noqa: E402
from datasets import Dataset  # noqa: E402
from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig  # noqa: E402

from dxp.evaluation import score  # noqa: E402
from dxp.files import read_jsonl  # noqa: E402
from dxp.grounding import GroundedExtractor  # noqa: E402
from dxp.llm import PROMPT_VERSION, local_messages  # noqa: E402
from dxp.local_model import LocalExtractor, load_qlora  # noqa: E402
from dxp.regex_baseline import extract  # noqa: E402
from dxp.schema import Ato  # noqa: E402


def target(row: dict) -> str:
    return json.dumps(Ato.model_validate(row).model_dump(mode="json"), ensure_ascii=False)


train = [row for name in TRAIN_FILES for row in read_jsonl(CODE / name)]
dev = read_jsonl(CODE / "data/gold/dev.jsonl")
test = read_jsonl(CODE / "data/gold/test.jsonl")
assert len({row["ato_id"] for row in train}) == len(train), "trecho repetido no treino"
assert not {row["text"] for row in train} & {row["text"] for row in dev + test}, "trecho do ouro no treino"
examples = [
    {"prompt": local_messages(row["text"]), "completion": [{"role": "assistant", "content": target(row)}]}
    for row in train
]

torch.manual_seed(SEED)
tok = AutoTokenizer.from_pretrained(BASE)
quant = BitsAndBytesConfig(
    load_in_4bit=True,
    bnb_4bit_quant_type="nf4",
    bnb_4bit_compute_dtype=torch.float16,
    bnb_4bit_use_double_quant=True,
)
model = AutoModelForCausalLM.from_pretrained(
    BASE, quantization_config=quant, device_map={"": 0}, dtype=torch.float16
)
sizes = sorted(
    len(tok.apply_chat_template(e["prompt"] + e["completion"], return_dict=True)["input_ids"])
    for e in examples
)
assert sizes[-1] <= MAX_LENGTH, f"exemplo com {sizes[-1]} tokens"

trainer = trl.SFTTrainer(
    model=model,
    args=trl.SFTConfig(
        output_dir=str(OUT / "runs" / RUN),
        seed=SEED,
        max_length=MAX_LENGTH,
        fp16=True,
        gradient_checkpointing=True,
        lr_scheduler_type="cosine",
        warmup_steps=5,
        logging_steps=5,
        save_strategy="no",
        report_to="none",
        **TRAINING,
    ),
    train_dataset=Dataset.from_list(examples),
    processing_class=tok,
    peft_config=peft.LoraConfig(task_type="CAUSAL_LM", **LORA),
)
for param in trainer.model.parameters():
    if param.requires_grad:
        param.data = param.data.float()
training_start = time.perf_counter()
trainer.train()
training_minutes = round((time.perf_counter() - training_start) / 60, 1)
adapter = OUT / "adapter"
trainer.model.save_pretrained(adapter)
tok.save_pretrained(adapter)
final_loss = [entry["loss"] for entry in trainer.state.log_history if "loss" in entry][-1]
del trainer, model
torch.cuda.empty_cache()


def summary(fields: dict) -> dict:
    return {field: round(m["f1"], 3) for field, m in fields.items()}


def evaluate(name: str) -> dict:
    tokenizer, loaded = load_qlora(BASE, name)
    texts = [row["text"] for row in dev]
    answers = dict(zip(texts, LocalExtractor(tokenizer, loaded).extract_batch(texts), strict=True))

    def qwen(text: str) -> Ato:
        return answers[text].ato or Ato(tipo="outro")

    grounded = GroundedExtractor(qwen, extract)
    result = {
        "qwen": summary(score(dev, qwen)),
        "verificado": summary(score(dev, grounded)),
        "erros_json": sum(answer.ato is None for answer in answers.values()),
        "ajustes": dict(grounded.changes),
    }
    del loaded
    torch.cuda.empty_cache()
    print(name, json.dumps(result, ensure_ascii=False), flush=True)
    return result


report = {
    "run": RUN,
    "commit": subprocess.check_output(["git", "-C", str(CODE), "rev-parse", "HEAD"], text=True).strip(),
    "prompt": PROMPT_VERSION,
    "base": BASE,
    "seed": SEED,
    "lora": LORA,
    "treino": TRAINING,
    "exemplos_treino": len(examples),
    "tokens_maximo": sizes[-1],
    "minutos_treino": training_minutes,
    "perda_final": final_loss,
    "dev_atual": evaluate(CURRENT),
    "dev_rodada2": evaluate(str(adapter)),
    "gpu": torch.cuda.get_device_name(),
    "versoes": {lib.__name__: lib.__version__ for lib in (torch, transformers, peft, trl, bitsandbytes)},
    "minutos_total": round((time.time() - start) / 60, 1),
}
(OUT / "resultado_rodada2.json").write_text(
    json.dumps(report, indent=2, ensure_ascii=False), encoding="utf-8"
)
print(json.dumps(report, indent=2, ensure_ascii=False), flush=True)
