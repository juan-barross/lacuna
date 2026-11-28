import time
from dataclasses import dataclass

from dxp.llm import local_messages, parse_answer
from dxp.schema import Ato
from dxp.stats import latency_summary

MAX_NEW_TOKENS = 512
BASE_MODEL = "Qwen/Qwen2.5-1.5B-Instruct"
ADAPTER = "juan1211/lacuna-extrator-qwen2.5-1.5b-lora"
OUT_OF_MEMORY = "out of memory"


@dataclass(frozen=True)
class LocalAnswer:
    ato: Ato | None
    raw_output: str
    seconds: float


class LocalExtractor:
    def __init__(self, tokenizer, model, max_new_tokens: int = MAX_NEW_TOKENS) -> None:
        self.tokenizer = tokenizer
        self.model = model
        self.max_new_tokens = max_new_tokens
        self.answers: list[LocalAnswer] = []

    def __call__(self, text: str) -> Ato:
        answer = self.extract(text)
        self.answers.append(answer)
        return answer.ato or Ato(tipo="outro")

    def extract(self, text: str) -> LocalAnswer:
        inputs = self.tokenizer.apply_chat_template(
            local_messages(text), add_generation_prompt=True, return_tensors="pt", return_dict=True
        ).to(self.model.device)
        start = time.perf_counter()
        generated = self._generate(inputs)
        seconds = time.perf_counter() - start
        prompt_length = inputs["input_ids"].shape[1]
        raw_output = self.tokenizer.decode(generated[0, prompt_length:], skip_special_tokens=True)
        return LocalAnswer(parse_answer(raw_output), raw_output, seconds)

    def extract_batch(self, texts: list[str]) -> list[LocalAnswer]:
        try:
            return self._extract_batch(texts)
        except RuntimeError as error:
            if OUT_OF_MEMORY not in str(error) or len(texts) == 1:
                raise
        half = len(texts) // 2
        return self.extract_batch(texts[:half]) + self.extract_batch(texts[half:])

    def _extract_batch(self, texts: list[str]) -> list[LocalAnswer]:
        prompts = [
            self.tokenizer.apply_chat_template(
                local_messages(text), add_generation_prompt=True, return_dict=True
            )["input_ids"]
            for text in texts
        ]
        inputs = self.tokenizer.pad(
            {"input_ids": prompts}, padding=True, padding_side="left", return_tensors="pt"
        ).to(self.model.device)
        start = time.perf_counter()
        generated = self._generate(inputs)
        seconds = (time.perf_counter() - start) / len(texts)
        prompt_length = inputs["input_ids"].shape[1]
        outputs = self.tokenizer.batch_decode(generated[:, prompt_length:], skip_special_tokens=True)
        return [LocalAnswer(parse_answer(output), output, seconds) for output in outputs]

    def _generate(self, inputs):
        return self.model.generate(
            **inputs,
            max_new_tokens=self.max_new_tokens,
            do_sample=False,
            use_cache=True,
            pad_token_id=self.tokenizer.eos_token_id,
        )

    def usage(self, model_name: str) -> dict:
        if not self.answers:
            return {}
        return {
            "modelo": model_name,
            "chamadas": len(self.answers),
            "erros": sum(answer.ato is None for answer in self.answers),
            "custo_total_usd": 0.0,
            **latency_summary([answer.seconds for answer in self.answers]),
        }


def load_qlora(base: str = BASE_MODEL, adapter: str = ADAPTER):
    import torch
    from peft import PeftModel
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    quant = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.float16,
        bnb_4bit_use_double_quant=True,
    )
    model = AutoModelForCausalLM.from_pretrained(
        base, quantization_config=quant, device_map={"": 0}, dtype=torch.float16
    )
    model = PeftModel.from_pretrained(model, adapter)
    model.eval()
    return AutoTokenizer.from_pretrained(base), model
