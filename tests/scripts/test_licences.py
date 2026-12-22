"""The licence check: SPDX expressions, npm and Python metadata, exceptions, and the real lockfiles."""

from __future__ import annotations

import email.message
from importlib import metadata
from typing import cast

import pytest

from scripts.security import licences
from scripts.security.licences import ALLOWED, EXCEPTIONS, Package, check, refused


@pytest.mark.parametrize(
    ("expression", "bad"),
    [
        ("MIT", set()),
        ("MIT OR GPL-3.0-only", set()),
        ("GPL-3.0-only OR AGPL-3.0-only", {"GPL-3.0-only", "AGPL-3.0-only"}),
        ("MIT AND GPL-3.0-only", {"GPL-3.0-only"}),
        ("(MIT OR GPL-2.0-only) AND Apache-2.0", set()),
        ("MIT OR (Apache-2.0 AND SSPL-1.0)", set()),
        ("mit", {"mit"}),
        ("", {"(none)"}),
        ("UNLICENSED", {"UNLICENSED"}),
    ],
)
def test_expressions(expression: str, bad: set[str]) -> None:
    assert refused(expression, ALLOWED) == bad


@pytest.mark.parametrize("expression", ["MIT OR", "(MIT", "MIT)", "MIT Apache-2.0", "AND MIT", "Apache-2.0 WITH LLVM"])
def test_malformed_and_unsupported_expressions_are_refused(expression: str) -> None:
    assert refused(expression, ALLOWED)


def test_exceptions_cover_one_package_and_one_licence() -> None:
    fine = Package("npm", "caniuse-lite", "1.0.0", "CC-BY-4.0")
    changed = Package("npm", "caniuse-lite", "2.0.0", "GPL-3.0-only")
    other = Package("npm", "something-else", "1.0.0", "CC-BY-4.0")
    assert [p.package for p in check([fine, changed, other])] == [changed, other]
    assert all(reason for _, reason in EXCEPTIONS.values())


def test_npm_names_versions_and_missing_licences() -> None:
    lock = {
        "packages": {
            "": {"name": "root", "license": "GPL-3.0-only"},
            "node_modules/a": {"version": "1.0.0", "license": "MIT"},
            "node_modules/b/node_modules/@scope/c": {"version": "2.0.0"},
            "node_modules/linked": {"link": True},
        }
    }
    assert licences.npm_packages(lock) == [
        Package("npm", "@scope/c", "2.0.0", ""),
        Package("npm", "a", "1.0.0", "MIT"),
    ]


def _meta(**fields: list[str]) -> metadata.PackageMetadata:
    message = email.message.Message()
    for name, values in fields.items():
        for value in values:
            message[name.replace("_", "-")] = value
    return cast(metadata.PackageMetadata, message)


def test_python_metadata_from_expression_text_or_classifier() -> None:
    apache = "License :: OSI Approved :: Apache Software License"
    gpl = "License :: OSI Approved :: GNU General Public License v3 (GPLv3)"
    assert licences.python_licence(_meta(License_Expression=["MIT"], Classifier=[gpl])) == "MIT"
    assert licences.python_licence(_meta(License=["Apache 2.0"])) == "Apache-2.0"
    assert licences.python_licence(_meta(License=["see the file"], Classifier=[apache])) == "Apache-2.0"
    assert refused(licences.python_licence(_meta(Classifier=[gpl])), ALLOWED)
    assert refused(licences.python_licence(_meta()), ALLOWED)


def test_a_locked_package_that_is_not_installed_is_reported() -> None:
    names = licences.locked_python_names(["No_Such.Package==1.0 \\\n    --hash=sha256:aa\npytest==9 \\\n"])
    packages, missing = licences.python_packages(names)
    assert [p.name for p in packages] == ["pytest"]
    assert missing == ["no-such-package"]


def test_the_committed_lockfiles_pass(capsys: pytest.CaptureFixture[str]) -> None:
    assert licences.main([]) == 0, capsys.readouterr().err
