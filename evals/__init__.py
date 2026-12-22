"""Evaluation: scenario selection, the harness, the scorer, baselines, floors and reports (SPEC section 13).

Run it as `python -m evals.run`. Two rules shape the package. The scenario's truth stays on the scoring
side: the harness hands the agent an `AlertContext` and MCP tools, never a `Scenario` (C-21). And every
published number is computed by code from recorded rows, with the sample size next to it (T-55).
"""
