"""A trained adapter (or the bare base) as the app's LanguageModel, run by transformers on
the GPU -- to evaluate a training round when it is not in Ollama yet.

    from hf_model import HFModel
    model = HFModel("train/base/Qwen3-8B-from-ollama", adapter="train/runs/ft1/adapter")

Same chat format as Ollama's qwen3 (thinking off when asked), sampled at the
temperature the app asks. There is no grammar holding the reply to the JSON schema, as
Ollama has: what the model writes is what it learned (the app repairs and asks again
as it does with Ollama). The base in 4 bits (nf4), as it was trained.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any


class HFModel:
    name = "hf"

    def __init__(self, base: str | Path, adapter: str | Path | None = None) -> None:
        import torch
        from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

        quantized = BitsAndBytesConfig(
            load_in_4bit=True,
            bnb_4bit_quant_type="nf4",
            bnb_4bit_compute_dtype=torch.bfloat16,
            bnb_4bit_use_double_quant=True,
        )
        self._tokenizer = AutoTokenizer.from_pretrained(str(base))
        try:
            model = AutoModelForCausalLM.from_pretrained(
                str(base), quantization_config=quantized, dtype=torch.bfloat16, device_map={"": 0}
            )
        except TypeError:
            model = AutoModelForCausalLM.from_pretrained(
                str(base), quantization_config=quantized, torch_dtype=torch.bfloat16,
                device_map={"": 0},
            )  # fmt: skip
        if adapter is not None:
            from peft import PeftModel

            model = PeftModel.from_pretrained(model, str(adapter))
            self.name = f"hf:{Path(adapter).parent.name}"
        else:
            self.name = "hf:base"
        model.eval()
        self._model = model
        self._torch = torch

    def chat(
        self,
        messages: Any,
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_schema: dict[str, Any] | None = None,
        on_token: Any = None,
        think: bool | None = None,
    ) -> str:
        torch = self._torch
        try:
            text = self._tokenizer.apply_chat_template(
                list(messages), tokenize=False, add_generation_prompt=True,
                enable_thinking=bool(think),
            )  # fmt: skip
        except TypeError:
            text = self._tokenizer.apply_chat_template(
                list(messages), tokenize=False, add_generation_prompt=True
            )
        inputs = self._tokenizer(text, return_tensors="pt", add_special_tokens=False).to("cuda")
        sampled = (temperature or 0.0) > 0
        with torch.no_grad():
            out = self._model.generate(
                **inputs,
                max_new_tokens=max_tokens or 4096,
                do_sample=sampled,
                temperature=temperature if sampled else None,
                top_p=0.95 if sampled else None,
                top_k=20 if sampled else None,
                pad_token_id=self._tokenizer.eos_token_id,
            )
        reply = self._tokenizer.decode(
            out[0][inputs["input_ids"].shape[1] :], skip_special_tokens=True
        )
        if "</think>" in reply:
            reply = reply.split("</think>", 1)[1]
        return reply.strip()

    def count_tokens(self, text: str) -> int:
        return len(self._tokenizer(text, add_special_tokens=False)["input_ids"])
