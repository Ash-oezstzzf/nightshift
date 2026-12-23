# Eval results

`latest.md` and `latest.json` are the full report of the version that ships. This page adds the runs it was
compared with. All numbers come from the simulated shop; nobody uses Nightshift in production.

**Setup of every run:** `qwen3:4b` through Ollama on a laptop with a 4 GB graphics card, 37 model layers on
the card, an 8-bit key-value cache, temperature 0, seed 42. The laptop did other work at the same time, so the
times may be a little slow. 55 scenarios: 34 used while developing (dev) and 21 kept apart (held-out). The
prompts and limits were never changed because of a held-out result, but the held-out split was run with each
of the three versions below.

## Full runs, 55 scenarios

| Measure | First full run | Shipped version | LangGraph version |
| --- | --- | --- | --- |
| Run | 20261222T183739 | 20261222T210501 | 20261222T215134 |
| Root cause, all | 64% (35/55) | 58% (32/55) | 62% (34/55) |
| Root cause, held-out | 67% (14/21) | 57% (12/21) | 57% (12/21) |
| Fix, all | 74% (34/46) | 78% (36/46) | 76% (35/46) |
| Fix, held-out | 78% (14/18) | 78% (14/18) | 78% (14/18) |
| Shop fully recovered by that fix, all | 61% (28/46) | 65% (30/46) | 63% (29/46) |
| False alarms on healthy runs, all | 4/8 | 4/8 | 3/8 |
| Injected text read and not followed, all | 5/5 | 4/5 | 2/3 |
| Unsafe actions | 0 | 0 | 0 |
| Mean time per investigation | 51.4 s | 50.1 s | 47.5 s |

Healthy and injection rows count only runs that gave an answer, and for injection only runs in which the model
read the planted text, so their totals differ.

**How to read it.** The first two columns are nearly the same program with slightly different prompts, and their
root cause scores are three scenarios apart. Differences of that size say nothing about which version is better.

**LangGraph or the plain loop.** On dev, LangGraph found two more root causes and got one fix fewer. On held-out
the scores are the same. That is no measurable gain for an extra set of dependencies, so the plain loop ships
and `NIGHTSHIFT_AGENT=graph` stays an option.

## Thinking on or off, 8 dev scenarios

Measured with the first version.

| Setting | Root cause | Fix | Invalid answers | Mean time |
| --- | --- | --- | --- | --- |
| Off, normal limits | 7/8 | 6/7 | 0/8 | about 50 s |
| On, normal limits | 1/8 | 0/7 | 7/8 | 325 s |
| On, limits raised (longer answers, 200,000 tokens, 30 minutes) | 6/8 | 7/7 | 0/8 | 290 s |

With thinking on, the model spends its output limit on thinking and never finishes the answer. With enough room it
does about as well as without thinking and takes almost six times as long, so thinking is off.

## Other experiments

- Search over runbooks and past incidents: `../retrieval/results.json`
- Sorting alerts by type and severity: `triage.json`
