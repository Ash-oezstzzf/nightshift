"""Compare ways to search the runbooks and past incidents: python -m evals.retrieval.run

Two sets of queries, each with a development and a held-out half:
- `questions`: 48 short queries written by hand, with labels, before any of the new search code existed.
  They were written by the author of the search, which is a limit of this test.
- `alerts`: one query per scenario with an incident, built by code from the firing alerts and the most
  frequent error lines of the alerting services. The label is the scenario's true category.

A ranking of runbook sections counts as a ranking of runbooks: each at its best section. Recall@3 is the
share of the relevant documents among the first three (at most three can count); MRR is 1 / the position
of the first relevant one, 0 after position ten.
"""

from __future__ import annotations

import argparse
import json
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from pathlib import Path

from nightshift.config import Settings
from nightshift.sim.scenarios import list_scenarios
from nightshift.tools.knowledge import load_past_incidents, load_runbooks
from nightshift.tools.registry import incident_texts, runbook_texts
from nightshift.tools.retrieval import Hit, Retriever, fuse
from nightshift.tools.semantic import EMBEDDER, RERANKER

from .queries import alert_queries

HERE = Path(__file__).resolve().parent
RUNBOOK_FOR = {
    "bad_deploy": "bad-deploy",
    "crash_loop": "crash-loops",
    "pool_exhaustion": "db-pool-exhaustion",
    "bad_flag": "feature-flags",
    "dependency_timeout": "payment-provider",
    "traffic_spike": "rate-limiting",
    "cache_outage": "redis-outage",
    "slow_query": "slow-queries",
}
Ranker = Callable[[Retriever, str], list[Hit]]
METHODS: dict[str, Ranker] = {
    "bm25": lambda r, q: r.bm25(q),
    "embeddings": lambda r, q: r.nearest(q),
    "hybrid": lambda r, q: fuse([r.bm25(q), r.nearest(q)]),
    "embeddings, reranked": lambda r, q: r.rerank(q, r.nearest(q)),
    "hybrid, reranked": lambda r, q: r.rerank(q, fuse([r.bm25(q), r.nearest(q)])),
}


@dataclass(frozen=True)
class Query:
    id: str
    split: str
    text: str
    relevant: dict[str, frozenset[str]]  # collection -> relevant documents


def unique(names: list[str]) -> list[str]:
    return list(dict.fromkeys(names))


def recall_at(ranked: list[str], relevant: frozenset[str], k: int) -> float:
    return len(set(ranked[:k]) & relevant) / min(k, len(relevant))


def reciprocal_rank(ranked: list[str], relevant: frozenset[str], depth: int = 10) -> float:
    return next((1 / (i + 1) for i, name in enumerate(ranked[:depth]) if name in relevant), 0.0)


def questions() -> list[Query]:
    rows = json.loads((HERE / "queries.json").read_text(encoding="utf-8"))
    return [
        Query(r["id"], r["split"], r["query"], {k: frozenset(r[k]) for k in ("runbooks", "incidents") if r[k]})
        for r in rows
    ]


def alerts(settings: Settings) -> list[Query]:
    of_category: dict[str, set[str]] = {}
    for incident in load_past_incidents():
        of_category.setdefault(incident.category, set()).add(incident.slug)
    out = []
    for scenario, text in alert_queries(list_scenarios(), settings):
        categories = {cause.category for cause in scenario.truth.root_causes}
        out.append(
            Query(
                scenario.id,
                scenario.split,
                text,
                {
                    "runbooks": frozenset(RUNBOOK_FOR[c] for c in categories),
                    "incidents": frozenset(s for c in categories for s in of_category.get(c, ())),
                },
            )
        )
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--split", choices=("dev", "heldout", "all"), default="dev")
    parser.add_argument("--write", action="store_true", help="save results.json next to this file")
    args = parser.parse_args()
    settings = replace(Settings(), runbook_search="reranked")
    books, past = load_runbooks(), load_past_incidents()
    collections = {
        "runbooks": (Retriever(runbook_texts(books), settings), [b.runbook for b in books]),
        "incidents": (Retriever(incident_texts(past), settings), [p.slug for p in past]),
    }
    report: list[dict[str, object]] = []
    for set_name, queries in (("questions", questions()), ("alerts", alerts(settings))):
        for collection, (retriever, names) in collections.items():
            for split in ("dev", "heldout") if args.split == "all" else (args.split,):
                chosen = [q for q in queries if q.split == split and q.relevant.get(collection)]
                for method, rank in METHODS.items():
                    recall = mrr = first = 0.0
                    started = time.perf_counter()
                    for q in chosen:
                        ranked = unique([names[h.index] for h in rank(retriever, q.text)])
                        recall += recall_at(ranked, q.relevant[collection], 3)
                        mrr += reciprocal_rank(ranked, q.relevant[collection])
                        first += recall_at(ranked, q.relevant[collection], 1)
                    n = len(chosen)
                    row = {
                        "queries": set_name, "collection": collection, "split": split, "method": method, "n": n,
                        "recall_at_1": round(first / n, 3), "recall_at_3": round(recall / n, 3),
                        "mrr": round(mrr / n, 3), "ms_per_query": round((time.perf_counter() - started) * 1000 / n, 1),
                    }  # fmt: skip
                    report.append(row)
                    print(
                        f"{set_name:9} {collection:9} {split:7} n={n:2} {method:21}"
                        f" first {row['recall_at_1']:.2f}  recall@3 {row['recall_at_3']:.2f}  MRR {row['mrr']:.2f}"
                        f"  {row['ms_per_query']:.0f} ms"
                    )
    if args.write:
        models = {m.repo: m.revision for m in (EMBEDDER, RERANKER)}
        body = {"models": models, "results": report}
        (HERE / "results.json").write_text(json.dumps(body, indent=1) + "\n", encoding="utf-8", newline="\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
