"""Fail when a dependency's licence is not on the allow-list (SPEC sections 1 and 17).

    python scripts/security/licences.py            # prints a summary, exits 1 on a violation
    python scripts/security/licences.py --json     # the same as JSON (scan.py reads it)

npm licences come from web/package-lock.json, so nothing needs to be installed. Python licences come from
the metadata of the installed packages that requirements/*.txt names, so run it in an environment made
from requirements/dev.txt. Allowed: permissive licences the OSI has approved, plus MPL-2.0, whose
copyleft stops at its own files. Everything else needs a named exception with a reason below, so a new
package with an unusual licence stops CI until a person has looked at it.
"""

from __future__ import annotations

import argparse
import json
import re
import sys
from collections import Counter
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass
from importlib import metadata
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[2]

ALLOWED = frozenset(
    {
        "0BSD",
        "Apache-2.0",
        "BlueOak-1.0.0",
        "BSD-2-Clause",
        "BSD-3-Clause",
        "ISC",
        "MIT",
        "MIT-0",
        "MPL-2.0",
        "Python-2.0",
        "Zlib",
    }
)

# (ecosystem, package) -> (the one licence accepted for it, why). Matched on the exact licence, so a
# package that changes its licence is looked at again.
EXCEPTIONS: dict[tuple[str, str], tuple[str, str]] = {
    ("npm", "@fontsource-variable/atkinson-hyperlegible-mono"): ("OFL-1.1", "font; OFL is allowed for fonts"),
    ("npm", "@fontsource-variable/atkinson-hyperlegible-next"): ("OFL-1.1", "font; OFL is allowed for fonts"),
    ("npm", "caniuse-lite"): ("CC-BY-4.0", "browser data used by the build only, not shipped"),
    ("npm", "spdx-exceptions"): ("CC-BY-3.0", "licence names used by the SBOM tool only, not shipped"),
    ("npm", "spdx-license-ids"): ("CC0-1.0", "licence names used by the SBOM tool only, not shipped"),
    ("python", "defusedxml"): ("PSF-2.0", "permissive; the first part of the OSI-approved Python-2.0 licence"),
    ("python", "pywin32"): ("PSF-2.0", "permissive; Windows only, so never in the container"),
    ("python", "typing-extensions"): ("PSF-2.0", "permissive; the first part of the OSI-approved Python-2.0 licence"),
    ("python", "numpy"): ("CC0-1.0", "public-domain terms for one bundled part; the rest is BSD, MIT and Zlib"),
}

# Older packages write the licence as free text or only as a classifier.
ALIASES = {
    "apache 2.0": "Apache-2.0",
    "apache2.0": "Apache-2.0",
    "apache software license": "Apache-2.0",
    "bsd license": "BSD-3-Clause",
    "isc license (iscl)": "ISC",
    "mit license": "MIT",
    "mozilla public license 2.0 (mpl 2.0)": "MPL-2.0",
    "psf": "PSF-2.0",
    "psfl": "PSF-2.0",
    "python software foundation license": "PSF-2.0",
}

_TOKEN = re.compile(r"\(|\)|[^\s()]+")


@dataclass(frozen=True)
class Package:
    ecosystem: str
    name: str
    version: str
    licence: str


@dataclass(frozen=True)
class Problem:
    package: Package
    reason: str


def normalise(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def refused(expression: str, allowed: Iterable[str]) -> set[str]:
    """The licences in an SPDX expression that stand in the way: empty means the expression is fine.

    `A OR B` is fine when either side is; `A AND B` needs both. A `WITH` exception, an unknown word or a
    malformed expression is refused, never guessed at.
    """
    allowed = frozenset(allowed)
    words = _TOKEN.findall(expression)
    position = 0

    def peek() -> str:
        return words[position] if position < len(words) else ""

    def take() -> str:
        nonlocal position
        word = peek()
        position += 1
        return word

    def either() -> set[str]:
        best = both()
        while peek().upper() == "OR":
            take()
            other = both()
            best = set() if not best or not other else best | other
        return best

    def both() -> set[str]:
        bad = one()
        while peek().upper() == "AND":
            take()
            bad = bad | one()
        return bad

    def one() -> set[str]:
        word = take()
        if word == "(":
            inner = either()
            if take() != ")":
                raise ValueError("unbalanced brackets")
            return inner
        if not word or word == ")" or word.upper() in ("AND", "OR"):
            raise ValueError("a licence name is missing")
        return set() if word in allowed else {word}

    try:
        result = either()
    except ValueError:
        return {expression or "(none)"}
    return result if position >= len(words) else {expression}


def check(packages: Iterable[Package]) -> list[Problem]:
    problems: list[Problem] = []
    for package in packages:
        bad = refused(package.licence, ALLOWED)
        exception = EXCEPTIONS.get((package.ecosystem, package.name))
        if exception is not None:
            bad -= {exception[0]}
        if bad:
            problems.append(Problem(package, f"not allowed: {', '.join(sorted(bad))}"))
    return problems


def npm_packages(lock: dict[str, Any]) -> list[Package]:
    found: dict[tuple[str, str], Package] = {}
    for path, entry in lock.get("packages", {}).items():
        if not path or entry.get("link"):
            continue
        name = entry.get("name") or path.rsplit("node_modules/", 1)[-1]
        version = str(entry.get("version", "?"))
        licence = entry.get("license")
        found[(name, version)] = Package("npm", name, version, licence if isinstance(licence, str) else "")
    return [found[key] for key in sorted(found)]


def python_licence(meta: metadata.PackageMetadata) -> str:
    """An SPDX expression from License-Expression, a short License field or a single classifier."""
    values = {key: meta.get_all(key) or [] for key in ("License-Expression", "License", "Classifier")}
    if values["License-Expression"]:
        return str(values["License-Expression"][0])
    if values["License"]:
        text = str(values["License"][0]).strip()
        known = ALIASES.get(text.lower(), text)
        if known in ALLOWED or known == "PSF-2.0":
            return known
    classifiers = [str(c).rsplit(" :: ", 1)[-1] for c in values["Classifier"] if str(c).startswith("License :: ")]
    mapped = [ALIASES.get(c.lower(), c) for c in classifiers if c != "OSI Approved"]
    return " AND ".join(m if " " not in m else m.replace(" ", "-") for m in mapped)


def locked_python_names(texts: Iterable[str]) -> dict[str, bool]:
    """Normalised package names in the lockfiles -> whether the pin is for Windows only."""
    names: dict[str, bool] = {}
    for text in texts:
        for name, rest in re.findall(r"(?m)^([A-Za-z0-9_.\-]+)==(.*)$", text):
            names[normalise(name)] = 'sys_platform == "win32"' in rest
    return names


def python_packages(names: dict[str, bool]) -> tuple[list[Package], list[str]]:
    """The locked packages with their licences, and the locked names that are not installed here."""
    packages: list[Package] = []
    missing: list[str] = []
    for name, windows_only in sorted(names.items()):
        try:
            dist = metadata.distribution(name)
        except metadata.PackageNotFoundError:
            if not windows_only or sys.platform == "win32":
                missing.append(name)
            continue
        packages.append(Package("python", name, dist.version, python_licence(dist.metadata)))
    return packages, missing


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Check dependency licences against the allow-list.")
    parser.add_argument("--json", action="store_true", help="print JSON")
    args = parser.parse_args(argv)
    lock = json.loads((ROOT / "web" / "package-lock.json").read_text(encoding="utf-8"))
    locks = [path.read_text(encoding="utf-8") for path in sorted((ROOT / "requirements").glob("*.txt"))]
    python, missing = python_packages(locked_python_names(locks))
    packages = npm_packages(lock) + python
    problems = check(packages)
    counts = Counter(p.licence for p in packages)
    if args.json:
        report = {
            "packages": len(packages),
            "licences": dict(counts.most_common()),
            "missing": missing,
            "problems": [{**asdict(p.package), "reason": p.reason} for p in problems],
        }
        print(json.dumps(report, indent=2))
    else:
        for licence, count in counts.most_common():
            print(f"{count:5}  {licence or '(none)'}")
        for problem in problems:
            package = problem.package
            print(f"REFUSED {package.ecosystem} {package.name} {package.version}: {problem.reason}", file=sys.stderr)
        for name in missing:
            print(f"NOT INSTALLED python {name}: its licence was not checked", file=sys.stderr)
        print(f"{len(packages)} packages, {len(problems)} refused, {len(missing)} not checked")
    return 1 if problems or missing else 0


if __name__ == "__main__":
    raise SystemExit(main())
