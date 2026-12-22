"""A small language model fine-tuned with LoRA to name an alert's type and severity.

The base is the embedding model that search already uses (33 million weights, MIT licence, pinned and read
from disk). LoRA leaves it as it is and trains small extra matrices, plus one linear layer per label, so
training takes minutes on a processor and the saved part is under one megabyte.
"""

from __future__ import annotations

import copy
import json
import math
import random
from collections.abc import Sequence
from pathlib import Path
from typing import Any

import torch
from peft import LoraConfig, get_peft_model, get_peft_model_state_dict, set_peft_model_state_dict
from safetensors.torch import load_file, save_file
from torch import nn
from transformers import AutoModel, AutoTokenizer

from evals.triage.data import Example
from nightshift.contracts import CATEGORIES
from nightshift.tools.semantic import EMBEDDER, check_weights

SEVERITIES = ("warning", "critical")
MAX_TOKENS = 224
BATCH = 16
LORA_RANK = 8
LORA_RATE = 1e-3
HEAD_RATE = 5e-3


class TriageModel(nn.Module):
    def __init__(self) -> None:
        super().__init__()
        folder = check_weights(EMBEDDER)  # a local folder with the pinned files, so nothing is downloaded
        self.tokenizer: Any = AutoTokenizer.from_pretrained(folder, local_files_only=True)  # nosec B615
        base: Any = AutoModel.from_pretrained(folder, local_files_only=True, use_safetensors=True)  # nosec B615
        lora = LoraConfig(r=LORA_RANK, lora_alpha=2 * LORA_RANK, lora_dropout=0.1, target_modules=["query", "value"])
        self.encoder: Any = get_peft_model(base, lora)
        self.type_head = nn.Linear(base.config.hidden_size, len(CATEGORIES))
        self.severity_head = nn.Linear(base.config.hidden_size, len(SEVERITIES))

    def forward(self, texts: Sequence[str]) -> tuple[torch.Tensor, torch.Tensor]:
        batch = self.tokenizer(list(texts), padding=True, truncation=True, max_length=MAX_TOKENS, return_tensors="pt")
        first = self.encoder(**batch).last_hidden_state[:, 0]
        return self.type_head(first), self.severity_head(first)

    @torch.no_grad()
    def predict(self, texts: Sequence[str]) -> list[tuple[str, str]]:
        self.eval()
        out: list[tuple[str, str]] = []
        for i in range(0, len(texts), 4 * BATCH):
            types, severities = self(texts[i : i + 4 * BATCH])
            pairs = zip(types.argmax(1).tolist(), severities.argmax(1).tolist(), strict=True)
            out += [(CATEGORIES[t], SEVERITIES[s]) for t, s in pairs]
        return out

    def small_state(self) -> dict[str, torch.Tensor]:
        """The trained part only."""
        state = {f"lora.{k}": v for k, v in get_peft_model_state_dict(self.encoder).items()}
        for name in ("type_head", "severity_head"):
            state |= {f"{name}.{k}": v for k, v in getattr(self, name).state_dict().items()}
        return {k: v.detach().clone().contiguous() for k, v in state.items()}

    def load_small_state(self, state: dict[str, torch.Tensor]) -> None:
        def part(name: str) -> dict[str, torch.Tensor]:
            return {k.removeprefix(f"{name}."): v for k, v in state.items() if k.startswith(f"{name}.")}

        set_peft_model_state_dict(self.encoder, part("lora"))
        self.type_head.load_state_dict(part("type_head"))
        self.severity_head.load_state_dict(part("severity_head"))

    def save(self, folder: Path) -> None:
        folder.mkdir(parents=True, exist_ok=True)
        save_file(self.small_state(), folder / "triage.safetensors")
        about = {"base": EMBEDDER.repo, "revision": EMBEDDER.revision, "types": CATEGORIES, "severities": SEVERITIES}
        (folder / "triage.json").write_text(json.dumps(about, indent=2) + "\n", encoding="utf-8")

    @classmethod
    def load(cls, folder: Path) -> TriageModel:
        model = cls()
        model.load_small_state(load_file(folder / "triage.safetensors"))
        return model


def _score(model: TriageModel, rows: Sequence[Example]) -> float:
    """Mean of the two accuracies."""
    found = model.predict([e.text for e in rows])
    return sum((t == e.type) + (s == e.severity) for (t, s), e in zip(found, rows, strict=True)) / (2 * len(rows))


def train(rows: Sequence[Example], dev: Sequence[Example], *, epochs: int, seed: int = 0) -> tuple[TriageModel, Any]:
    """Train on `rows`, keep the epoch that does best on `dev`. The test sets are not seen here."""
    torch.manual_seed(seed)
    order = random.Random(seed)  # noqa: S311  # nosec B311 - the order of training examples
    model = TriageModel()
    heads = [*model.type_head.parameters(), *model.severity_head.parameters()]
    lora = [p for p in model.encoder.parameters() if p.requires_grad]
    optimiser = torch.optim.AdamW([{"params": lora, "lr": LORA_RATE}, {"params": heads, "lr": HEAD_RATE}])
    steps = epochs * math.ceil(len(rows) / BATCH)
    schedule = torch.optim.lr_scheduler.LambdaLR(optimiser, lambda n: max(0.0, 1.0 - n / steps))
    loss_of = nn.CrossEntropyLoss()
    best, best_state, history = -1.0, model.small_state(), []
    for epoch in range(epochs):
        model.train()
        shuffled = list(rows)
        order.shuffle(shuffled)
        total = 0.0
        for i in range(0, len(shuffled), BATCH):
            batch = shuffled[i : i + BATCH]
            types, severities = model([e.text for e in batch])
            loss = loss_of(types, torch.tensor([CATEGORIES.index(e.type) for e in batch])) + loss_of(
                severities, torch.tensor([SEVERITIES.index(e.severity) for e in batch])
            )
            optimiser.zero_grad()
            loss.backward()
            nn.utils.clip_grad_norm_([*lora, *heads], 1.0)
            optimiser.step()
            schedule.step()
            total += loss.item() * len(batch)
        score = _score(model, dev)
        history.append({"epoch": epoch + 1, "loss": round(total / len(rows), 4), "dev": round(score, 4)})
        print(history[-1], flush=True)
        if score > best:
            best, best_state = score, copy.deepcopy(model.small_state())
    model.load_small_state(best_state)
    return model, history
