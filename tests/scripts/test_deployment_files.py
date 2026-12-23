"""Dockerfile, compose.yaml, .env.example and the workflows keep the promises the documents make.

These read the files; they do not run a container. The container job in security.yml does that.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
import yaml  # type: ignore[import-untyped]

from nightshift.config import Settings

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.yml"))
DIGEST = re.compile(r"@sha256:[0-9a-f]{64}$")
VARIABLE = re.compile(r"\"((?:NIGHTSHIFT|OLLAMA)_[A-Z0-9_]+)\"")


def _yaml(path: Path) -> Any:
    return yaml.safe_load(path.read_text(encoding="utf-8"))


def _dockerfile() -> list[str]:
    text = (ROOT / "Dockerfile").read_text(encoding="utf-8")
    text = re.sub(r"(?m)^#.*\n", "", text).replace("\\\n", " ")
    return [" ".join(line.split()) for line in text.splitlines() if line.strip()]


def _env_example() -> tuple[dict[str, str], set[str]]:
    """The values set in .env.example, and every variable it names (also in commented-out lines)."""
    text = (ROOT / ".env.example").read_text(encoding="utf-8")
    named = re.findall(r"(?m)^(# )?((?:NIGHTSHIFT|OLLAMA)_[A-Z0-9_]+)=(.*)$", text)
    return {name: value for comment, name, value in named if not comment}, {name for _, name, _ in named}


def test_env_example_names_every_variable_the_code_reads() -> None:
    source = (ROOT / "src" / "nightshift" / "config.py").read_text(encoding="utf-8")
    _, named = _env_example()
    assert named == set(VARIABLE.findall(source))


def test_env_example_is_the_default_configuration(monkeypatch: pytest.MonkeyPatch) -> None:
    values, named = _env_example()
    for name in named:
        monkeypatch.delenv(name, raising=False)
    for name, value in values.items():
        monkeypatch.setenv(name, value)
    assert Settings.from_env() == Settings()


def test_images_are_pinned_by_digest() -> None:
    images = [line.split()[1] for line in _dockerfile() if line.startswith("FROM ")]
    images += [s["image"] for s in _yaml(ROOT / "compose.yaml")["services"].values() if "build" not in s]
    assert len(images) == 5
    assert all(DIGEST.search(image) for image in images), images


def test_the_image_runs_without_root_and_checks_hashes() -> None:
    lines = _dockerfile()
    last_stage = lines[max(i for i, line in enumerate(lines) if line.startswith("FROM ")) :]
    assert [line for line in last_stage if line.startswith("USER ")] == ["USER 10001:10001"]
    assert any(line.startswith("HEALTHCHECK ") for line in last_stage)
    assert not any("--chown" in line for line in last_stage), "application files must stay owned by root"
    assert any("--require-hashes" in line for line in lines)
    assert "RUN npm ci --ignore-scripts --no-audit --no-fund" in lines


def test_everything_the_image_copies_is_in_the_build_context() -> None:
    sources = [
        source
        for line in _dockerfile()
        if line.startswith("COPY ") and "--from=" not in line
        for source in line.split()[1:-1]
    ]
    rules = (ROOT / ".dockerignore").read_text(encoding="utf-8").splitlines()
    allowed = [rule[1:] for rule in rules if rule.startswith("!")]
    for source in sources:
        assert (ROOT / source).exists(), source
        assert any(source.rstrip("/") == a or source.startswith(a + "/") for a in allowed), source
    assert rules.index("*") < min(i for i, rule in enumerate(rules) if rule.startswith("!"))


def test_compose_hardens_every_container_and_publishes_on_loopback_only() -> None:
    services = _yaml(ROOT / "compose.yaml")["services"]
    for name, service in services.items():
        assert service["read_only"] is True, name
        assert service["cap_drop"] == ["ALL"], name
        assert service["security_opt"] == ["no-new-privileges:true"], name
        assert not service.get("privileged"), name
        assert all(port.startswith("127.0.0.1:") for port in service.get("ports", [])), name
    assert services["nightshift"]["user"] == "10001:10001"


def test_only_nightshift_reaches_the_model_server() -> None:
    compose = _yaml(ROOT / "compose.yaml")
    ollama = compose["services"]["ollama"]
    assert "ports" not in ollama
    assert ollama["networks"] == ["model"]
    assert compose["networks"]["model"] == {"internal": True}
    on_model_network = {name for name, s in compose["services"].items() if "model" in s["networks"]}
    assert on_model_network == {"nightshift", "ollama"}


PAGES_DEPLOY = ("pages.yml", "deploy")


@pytest.mark.parametrize("path", WORKFLOWS, ids=lambda p: p.name)
def test_workflows_pin_actions_and_only_read(path: Path) -> None:
    workflow = _yaml(path)
    assert workflow["permissions"] == {"contents": "read"}
    for name, job in workflow["jobs"].items():
        # Only the job that publishes the demo gets more, and only what GitHub Pages needs.
        extra = {"pages": "write", "id-token": "write"} if (path.name, name) == PAGES_DEPLOY else None
        assert job.get("permissions") == extra, name
        for step in job["steps"]:
            if "uses" in step:
                assert re.search(r"@[0-9a-f]{40}$", step["uses"]), step["uses"]
            if step.get("uses", "").startswith("actions/checkout@"):
                assert step["with"]["persist-credentials"] is False


def test_dependabot_covers_every_kind_of_dependency() -> None:
    config = _yaml(ROOT / ".github" / "dependabot.yml")
    found = {(u["package-ecosystem"], u["directory"]) for u in config["updates"]}
    assert found == {
        ("pip", "/"),
        ("npm", "/web"),
        ("docker", "/"),
        ("docker-compose", "/"),
        ("github-actions", "/"),
    }
