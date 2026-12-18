"""String-seeded randomness: the only source of chance in the simulator.

`random.Random(str)` hashes the string with SHA-512, so the same parts give the same numbers in any
process (unlike `hash()`, which is salted per process). Every draw is keyed by what it is for, such
as `seed|tick|service|stream`, so the data at a tick never depends on which queries ran before it.
"""

from __future__ import annotations

import random


def rng(*parts: object) -> random.Random:
    return random.Random("|".join(str(p) for p in parts))  # nosec B311 - repeatable simulation noise, not security
