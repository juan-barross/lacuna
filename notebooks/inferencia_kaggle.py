import json
import os
import subprocess
import sys
import time
from pathlib import Path

REPO = "https://github.com/juan-barross/lacuna.git"
LIBS = ["transformers==5.22.1", "peft==0.21.2", "bitsandbytes==0.50.2", "accelerate==1.15.0"]
MODELS = ["Qwen/Qwen2.5-1.5B-Instruct", "juan1211/lacuna-extrator-qwen2.5-1.5b-lora"]
CODE = Path("/tmp/lacuna")
OUT = Path("/kaggle/working")
BATCH = 32
VERSIONS = (
    "import json, torch, transformers, peft, bitsandbytes;"
    "print(json.dumps({m.__name__: m.__version__ for m in (torch, transformers, peft, bitsandbytes)}))"
)


def run(*command: str) -> None:
    print("$", " ".join(command), flush=True)
    subprocess.run(command, check=True)


def output(*command: str) -> str:
    return subprocess.check_output(command, text=True).strip()


start = time.time()
run("git", "clone", "-q", "--depth", "1", REPO, str(CODE))
run(sys.executable, "-m", "pip", "install", "-q", "-e", str(CODE), *LIBS)
run(sys.executable, "-c", f"from huggingface_hub import snapshot_download as d; [d(m) for m in {MODELS}]")
gpus = output("nvidia-smi", "-L").count("GPU ")
parts = [OUT / f"atos_parte{i}.jsonl" for i in range(gpus)]
environment = {**os.environ, "PYTORCH_CUDA_ALLOC_CONF": "expandable_segments:True"}
workers = [
    subprocess.Popen(
        [sys.executable, "-m", "dxp.cli", "prever", "--parte", str(i), "--partes", str(gpus)]
        + ["--lote", str(BATCH), "--saida", str(part)],
        cwd=CODE,
        env={**environment, "CUDA_VISIBLE_DEVICES": str(i)},
    )
    for i, part in enumerate(parts)
]
codes = [worker.wait() for worker in workers]
lines = [
    line for part in parts if part.exists() for line in part.read_text(encoding="utf-8").splitlines() if line
]
(OUT / "atos.jsonl").write_text("".join(f"{line}\n" for line in lines), encoding="utf-8")
execution = {
    "commit": output("git", "-C", str(CODE), "rev-parse", "HEAD"),
    "versoes": json.loads(output(sys.executable, "-c", VERSIONS)),
    "gpu": output("nvidia-smi", "--query-gpu=name", "--format=csv,noheader").splitlines(),
    "lote": BATCH,
    "previsoes": len(lines),
    "codigos_de_saida": codes,
    "minutos": round((time.time() - start) / 60, 1),
}
(OUT / "execucao.json").write_text(json.dumps(execution, indent=2), encoding="utf-8")
print(json.dumps(execution, indent=2), flush=True)
sys.exit(1 if any(codes) else 0)
