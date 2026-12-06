"""Fine-tune Qwen3 on the checked examples: QLoRA (the base in 4 bits, small trainable
adapters), fitted to a 12 GB card. Run with the training environment's Python:

    train\\.venv\\Scripts\\python scripts/train/train_qlora.py --base train/base/Qwen3-8B \\
        --data train/data --out train/runs/ft1 [--epochs 3] [--lr 1e-4] [--rank 16]

Each example is the app's prompt as the user turn and the ideal JSON as the answer, in
Qwen3's chat format with thinking off -- as the app asks it (think=False). The loss is
on the answer only. A plain loop (no Trainer): fewer moving parts across library
versions. Writes the adapter to <out>/adapter, the loss per step to <out>/log.jsonl.
"""

from __future__ import annotations

import argparse
import json
import math
import random
import time
from pathlib import Path


def main() -> None:
    import torch
    from peft import LoraConfig, get_peft_model
    from transformers import AutoModelForCausalLM, AutoTokenizer, BitsAndBytesConfig

    parser = argparse.ArgumentParser()
    parser.add_argument("--base", type=Path, required=True)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--epochs", type=float, default=3)
    parser.add_argument("--lr", type=float, default=1e-4)
    parser.add_argument("--rank", type=int, default=16)
    parser.add_argument("--accumulate", type=int, default=4)
    parser.add_argument("--max-tokens", type=int, default=6144)
    args = parser.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    log = (args.out / "log.jsonl").open("a", encoding="utf-8")

    def say(**fields: object) -> None:
        fields["at"] = time.strftime("%H:%M:%S")
        log.write(json.dumps(fields, ensure_ascii=False) + "\n")
        log.flush()
        print(fields, flush=True)

    tokenizer = AutoTokenizer.from_pretrained(args.base)

    def encode(example: dict) -> tuple[list[int], list[int]] | None:
        user, answer = example["messages"][0], example["messages"][1]["content"]
        try:
            prompt = tokenizer.apply_chat_template(
                [user], tokenize=False, add_generation_prompt=True, enable_thinking=False
            )
        except TypeError:
            prompt = tokenizer.apply_chat_template(
                [user], tokenize=False, add_generation_prompt=True
            )
        head = tokenizer(prompt, add_special_tokens=False)["input_ids"]
        tail = tokenizer(answer + "<|im_end|>\n", add_special_tokens=False)["input_ids"]
        if len(head) + len(tail) > args.max_tokens:
            return None
        return head + tail, [-100] * len(head) + tail

    def load(name: str) -> list[tuple[list[int], list[int]]]:
        rows = [json.loads(line) for line in (args.data / name).open(encoding="utf-8")]
        encoded = [encode(r) for r in rows]
        dropped = sum(e is None for e in encoded)
        if dropped:
            say(note=f"{dropped} of {name} longer than {args.max_tokens} tokens, left out")
        return [e for e in encoded if e is not None]

    train, val = load("train.jsonl"), load("val.jsonl")
    lengths = sorted(len(ids) for ids, _ in train)
    say(train=len(train), val=len(val), longest=lengths[-1], median=lengths[len(lengths) // 2])

    quantized = BitsAndBytesConfig(
        load_in_4bit=True,
        bnb_4bit_quant_type="nf4",
        bnb_4bit_compute_dtype=torch.bfloat16,
        bnb_4bit_use_double_quant=True,
    )
    try:
        model = AutoModelForCausalLM.from_pretrained(
            args.base, quantization_config=quantized, dtype=torch.bfloat16, device_map={"": 0}
        )
    except TypeError:
        model = AutoModelForCausalLM.from_pretrained(
            args.base, quantization_config=quantized, torch_dtype=torch.bfloat16, device_map={"": 0}
        )
    # Not prepare_model_for_kbit_training: it turns the input and output vocabulary
    # tables (151,936 x 4096 each) to 32-bit -- 2.5 GB more than a 12 GB card has.
    model.gradient_checkpointing_enable(gradient_checkpointing_kwargs={"use_reentrant": False})
    model.enable_input_require_grads()
    model.config.use_cache = False
    adapters = LoraConfig(
        r=args.rank,
        lora_alpha=args.rank * 2,
        lora_dropout=0.05,
        target_modules=[
            "q_proj",
            "k_proj",
            "v_proj",
            "o_proj",
            "gate_proj",
            "up_proj",
            "down_proj",
        ],
        task_type="CAUSAL_LM",
    )
    model = get_peft_model(model, adapters)
    trainable = sum(p.numel() for p in model.parameters() if p.requires_grad)
    say(trainable_parameters=trainable)

    import bitsandbytes as bnb

    optimizer = bnb.optim.PagedAdamW8bit(
        [p for p in model.parameters() if p.requires_grad], lr=args.lr, weight_decay=0.0
    )
    steps = math.ceil(len(train) * args.epochs / args.accumulate)
    warmup = max(1, steps // 20)

    def rate(step: int) -> float:
        if step < warmup:
            return (step + 1) / warmup
        done = (step - warmup) / max(1, steps - warmup)
        return 0.5 * (1 + math.cos(math.pi * done))

    scheduler = torch.optim.lr_scheduler.LambdaLR(optimizer, rate)

    base_model = model.get_base_model()
    decoder, lm_head = base_model.model, base_model.lm_head
    chunk = 384

    def chunk_loss(hidden: torch.Tensor, targets: torch.Tensor) -> torch.Tensor:
        return torch.nn.functional.cross_entropy(lm_head(hidden).float(), targets, reduction="sum")

    def loss_of(ids: list[int], labels: list[int]) -> torch.Tensor:
        """The loss on the answer only, its vocabulary scores made a few hundred tokens
        at a time and made again for the backward pass: all 152k scores for every
        position at once (2.5 GB at 4k tokens) pushed a 12 GB card into the system's
        memory -- 70 s an example."""
        inputs = torch.tensor([ids], device="cuda")
        hidden = decoder(input_ids=inputs).last_hidden_state[0]
        start = next(n for n, label in enumerate(labels) if label != -100)
        states = hidden[start - 1 : -1]  # each predicts the token after it
        targets = torch.tensor(labels[start:], device="cuda")
        total = hidden.new_zeros((), dtype=torch.float32)
        for at in range(0, targets.numel(), chunk):
            total = total + torch.utils.checkpoint.checkpoint(
                chunk_loss, states[at : at + chunk], targets[at : at + chunk], use_reentrant=False
            )
        return total / targets.numel()

    def check_loss() -> float:
        model.eval()
        with torch.no_grad():
            total = sum(loss_of(ids, labels).item() for ids, labels in val) / max(1, len(val))
        model.train()
        return total

    say(step=0, val_loss=round(check_loss(), 4))
    model.train()
    order = random.Random(1)
    seen, step, started = 0, 0, time.time()
    total_examples = int(len(train) * args.epochs)
    while seen < total_examples:
        batch = order.sample(train, k=len(train))
        for ids, labels in batch:
            if seen >= total_examples:
                break
            loss = loss_of(ids, labels) / args.accumulate
            loss.backward()
            seen += 1
            if seen % args.accumulate == 0 or seen == total_examples:
                torch.nn.utils.clip_grad_norm_(model.parameters(), 1.0)
                optimizer.step()
                scheduler.step()
                optimizer.zero_grad(set_to_none=True)
                step += 1
                say(
                    step=step,
                    of=steps,
                    loss=round(loss.item() * args.accumulate, 4),
                    lr=scheduler.get_last_lr()[0],
                    minutes=round((time.time() - started) / 60, 1),
                    gpu_gb=round(torch.cuda.max_memory_allocated() / 2**30, 2),
                )
                if step % max(1, steps // 4) == 0 or seen == total_examples:
                    say(step=step, val_loss=round(check_loss(), 4))
    model.save_pretrained(args.out / "adapter")
    tokenizer.save_pretrained(args.out / "adapter")
    say(
        done=True, adapter=str(args.out / "adapter"), minutes=round((time.time() - started) / 60, 1)
    )


if __name__ == "__main__":
    main()
