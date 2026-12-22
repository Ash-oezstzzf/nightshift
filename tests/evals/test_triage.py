"""The alert classifier's data, wording and measures. Training needs optional packages and is not run here."""

from __future__ import annotations

import inspect
import re

import pytest

from evals.triage.data import Example, make, pairs
from evals.triage.run import interval, macro_f1, most_common, score
from evals.triage.wording import ALERT_LINES, LOG_LINES, reworded
from nightshift.contracts import ALERT_RULES, CATEGORIES, FAULT_TARGETS
from nightshift.sim import logs


def test_every_trouble_line_has_other_words() -> None:
    source = inspect.getsource(logs)
    named = {m[2] for m in re.finditer(r'"(?:ERROR|WARN)", (["\'])(.+?)\1,', source)} | {
        m[2] for m in re.finditer(r'tpl = (["\'])(.+)\1', source)
    }
    assert named == set(LOG_LINES)
    assert set(ALERT_LINES) == set(ALERT_RULES)


@pytest.mark.parametrize("template", LOG_LINES)
def test_rewording_keeps_the_values_and_drops_the_words(template: str) -> None:
    names = re.findall(r"\{(\w+)\}", template)
    message = template.format(**{n: f"V{i}" for i, n in enumerate(names)})
    other = reworded(template, message)
    assert other != message
    assert any(f"V{i}" in other for i in range(len(names))) or not names


def test_a_cut_line_stays_as_it_is() -> None:
    template = "call to {callee} failed: {status} after {ms}ms"
    assert reworded(template, "call to cart fai") == "call to cart fai"


def test_test_services_are_new_for_their_type() -> None:
    train, test = set(pairs("train")), set(pairs("test"))
    assert pairs("dev") == pairs("train")
    assert train | test == {(f, t) for f, targets in FAULT_TARGETS.items() for t in targets}
    assert {f for f, _ in train & test} == {f for f, targets in FAULT_TARGETS.items() if len(targets) == 1}
    assert {f for f, _ in test} == set(FAULT_TARGETS)


def test_examples_are_repeatable_and_hide_the_label() -> None:
    example = make("train", "pool_exhaustion", "cart", 1)
    assert example is not None and example == make("train", "pool_exhaustion", "cart", 1)
    assert example.type == "pool_exhaustion" and example.type not in example.text
    assert example.text.startswith("alerts: ") and "\nlogs: " in example.text
    assert example.reworded != example.text
    assert make("test", "pool_exhaustion", "cart", 1) != example


def test_measures() -> None:
    assert macro_f1(["a", "a"], ["a", "b"]) == pytest.approx(1 / 3)
    low, high = interval(45, 50)
    assert 0.78 < low < 0.9 < high < 0.97
    row = Example("dev", "bad_deploy", "web", "t", "r", "bad_deploy", "critical", "warning")
    found = most_common([row])([row], False)
    assert found == [("bad_deploy", "warning")]
    assert score(found, [row])["type"]["accuracy"] == 1.0
    assert score(found, [row])["severity"]["accuracy"] == 0.0
    assert row.type in CATEGORIES
