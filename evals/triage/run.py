"""Train the alert classifier and compare it with simpler ways.

    python -m evals.triage.run             # make the data, train, score on the development set only
    python -m evals.triage.run --write     # also open the two test sets, and save evals/results/triage.json
                                           # and the trained part in .models/triage

Needs the optional packages (`pip install .[triage]`) and the embedding model (`scripts/fetch_models.py`).
Two tests, both on services a type was never seen on in training: the same wording as in training, and the
same alerts in other words (`wording.py`).
"""

from __future__ import annotations

import argparse
import json
import math
import platform
import time
from collections import Counter
from collections.abc import Callable, Sequence
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path
from typing import Any

from evals.triage.data import Example, Split, examples
from nightshift import config

PER_FAULT: dict[Split, int] = {"train": 100, "dev": 25, "test": 50}
RESULTS = Path(__file__).resolve().parents[1] / "results" / "triage.json"
Predict = Callable[[Sequence[Example], bool], list[tuple[str, str]]]


def texts(rows: Sequence[Example], other_words: bool) -> list[str]:
    return [e.reworded if other_words else e.text for e in rows]


def _make(job: tuple[Split, int]) -> list[Example]:
    return list(examples(*job))


def interval(right: int, n: int) -> tuple[float, float]:
    """95% Wilson interval of a share."""
    z, p = 1.96, right / n
    middle, half = p + z * z / (2 * n), z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n))
    return round((middle - half) / (1 + z * z / n), 3), round((middle + half) / (1 + z * z / n), 3)


def macro_f1(found: Sequence[str], truth: Sequence[str]) -> float:
    scores = []
    for label in sorted(set(truth)):
        hit = sum(f == t == label for f, t in zip(found, truth, strict=True))
        scores.append(2 * hit / (sum(f == label for f in found) + sum(t == label for t in truth)))
    return sum(scores) / len(scores)


def score(found: Sequence[tuple[str, str]], rows: Sequence[Example]) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows)}
    for i, name in enumerate(("type", "severity")):
        guess, truth = [f[i] for f in found], [str(getattr(e, name)) for e in rows]
        right = sum(g == t for g, t in zip(guess, truth, strict=True))
        out[name] = {
            "accuracy": round(right / len(rows), 3),
            "interval_95": interval(right, len(rows)),
            "macro_f1": round(macro_f1(guess, truth), 3),
        }
    return out


def most_common(train: Sequence[Example]) -> Predict:
    """The most common type, and the severity the alert rules give."""
    top = Counter(e.type for e in train).most_common(1)[0][0]
    return lambda rows, _other: [(top, e.alert_severity) for e in rows]


def word_counts(train: Sequence[Example]) -> Predict:
    from sklearn.feature_extraction.text import TfidfVectorizer
    from sklearn.linear_model import LogisticRegression
    from sklearn.pipeline import make_pipeline

    models = [
        make_pipeline(TfidfVectorizer(ngram_range=(1, 2), sublinear_tf=True), LogisticRegression(C=10, max_iter=2000))
        for _ in range(2)
    ]
    for name, model in zip(("type", "severity"), models, strict=True):
        model.fit([e.text for e in train], [getattr(e, name) for e in train])
    return lambda rows, other: list(zip(*(m.predict(texts(rows, other)) for m in models), strict=True))


def untuned(train: Sequence[Example]) -> Predict:
    """The same base model without fine-tuning: its vectors and a linear classifier."""
    from sklearn.linear_model import LogisticRegression

    from nightshift.tools.semantic import hub_encoder

    encoder = hub_encoder()
    vectors = encoder.embed([e.text for e in train], query=False)
    models = [LogisticRegression(C=10, max_iter=2000).fit(vectors, [getattr(e, n) for e in train]) for n in LABELS]

    def predict(rows: Sequence[Example], other: bool) -> list[tuple[str, str]]:
        found = encoder.embed(texts(rows, other), query=False)
        return list(zip(*(m.predict(found) for m in models), strict=True))

    return predict


LABELS = ("type", "severity")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--write", action="store_true")
    parser.add_argument("--epochs", type=int, default=4)
    parser.add_argument("--share", type=float, default=1.0, help="use less data for a quick try")
    args = parser.parse_args()

    from evals.triage.model import TriageModel, train

    started = time.monotonic()
    with ProcessPoolExecutor(max_workers=3) as pool:
        rows, dev, test = pool.map(_make, [(s, max(2, round(n * args.share))) for s, n in PER_FAULT.items()])
    print(f"data: {len(rows)} train, {len(dev)} dev, {len(test)} test, {time.monotonic() - started:.0f} s", flush=True)
    started = time.monotonic()
    model, history = train(rows, dev, epochs=args.epochs)
    minutes = (time.monotonic() - started) / 60
    methods: dict[str, Predict] = {
        "most common type, rule severity": most_common(rows),
        "word counts, logistic regression": word_counts(rows),
        "base model without tuning": untuned(rows),
        "base model fine-tuned with LoRA": lambda r, other: model.predict(texts(r, other)),
    }
    report: dict[str, Any] = {
        "data": {"train": len(rows), "dev": len(dev), "test": len(test)},
        "critical": {
            "train": sum(e.severity == "critical" for e in rows),
            "test": sum(e.severity == "critical" for e in test),
        },
        "training": {
            "minutes": round(minutes, 1),
            "epochs": history,
            "device": "cpu",
            "python": platform.python_version(),
        },
        "results": {},
    }
    for name, predict in methods.items():
        sets = {"dev": score(predict(dev, False), dev)}
        if args.write:
            sets["test, same wording"] = score(predict(test, False), test)
            sets["test, other wording"] = score(predict(test, True), test)
        report["results"][name] = sets
        for test_name, r in report["results"][name].items():
            shares = f"type {r['type']['accuracy']:.3f}  severity {r['severity']['accuracy']:.3f}"
            print(f"{name:34} {test_name:20} {shares}")
    start = time.monotonic()
    model.predict([test[0].text])
    report["training"]["ms_per_alert"] = round((time.monotonic() - start) * 1000, 1)
    if args.write:
        RESULTS.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8", newline="\n")
        folder = config.MODELS_DIR / "triage"
        model.save(folder)
        check = TriageModel.load(folder).predict(texts(test, True)) == model.predict(texts(test, True))
        print(f"saved to {folder}, loads back the same: {check}")


if __name__ == "__main__":
    main()
