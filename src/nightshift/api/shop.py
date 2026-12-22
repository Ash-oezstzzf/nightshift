"""The one simulated shop an API process serves, and the lock that keeps it consistent.

Why a holder: the simulator is not thread-safe, and it is touched from three places: sync routes
(threadpool), the investigation's MCP tools (the SDK runs sync tools in worker threads) and the fix
flow. Every access goes through one re-entrant lock: routes and the fix flow use `Shop.run`, and the
tool registry handed to the MCP server takes the same lock on every call (`_LockedRegistry`). Async
code never holds the lock on the event loop; it awaits `Shop.run`, which runs the work in a thread.

`generation` changes whenever the shop is replaced (reset), so a fix proposed for an earlier shop can
be refused as stale instead of being applied to a different one.
"""

from __future__ import annotations

import threading
from collections.abc import Callable, Sequence
from typing import Any, TypeVar

import anyio.to_thread

from nightshift.config import Settings
from nightshift.sim import Simulator
from nightshift.tools import PastIncident, RunbookSection, ToolRegistry, load_past_incidents, load_runbooks

T = TypeVar("T")

DEFAULT_START_TICK = 60  # "none: healthy shop at tick 60" (SPEC section 10)


class _LockedRegistry(ToolRegistry):
    """The read-only tool registry, serialised with every other access to the same simulator."""

    def __init__(self, sim: Simulator, lock: threading.RLock, **kwargs: Any) -> None:
        super().__init__(sim, **kwargs)
        self._shop_lock = lock

    def call(self, name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
        with self._shop_lock:
            return super().call(name, arguments)


def healthy_shop(seed: int) -> Simulator:
    sim = Simulator(seed=seed)
    sim.advance(DEFAULT_START_TICK)
    return sim


class Shop:
    def __init__(
        self,
        settings: Settings,
        sim: Simulator | None = None,
        *,
        runbooks: Sequence[RunbookSection] | None = None,
        incidents: Sequence[PastIncident] | None = None,
    ) -> None:
        self.settings = settings
        self.lock = threading.RLock()
        self.runbooks: tuple[RunbookSection, ...] = tuple(load_runbooks() if runbooks is None else runbooks)
        self.past_incidents: tuple[PastIncident, ...] = tuple(load_past_incidents() if incidents is None else incidents)
        self.generation = 0
        self._sim = sim if sim is not None else healthy_shop(settings.seed)
        self._registry = self._make_registry(self._sim)

    def _make_registry(self, sim: Simulator) -> ToolRegistry:
        return _LockedRegistry(
            sim, self.lock, runbooks=self.runbooks, incidents=self.past_incidents, settings=self.settings
        )

    @property
    def sim(self) -> Simulator:
        return self._sim

    def registry(self) -> ToolRegistry:
        """The registry for the current simulator (the MCP server looks it up on every call)."""
        return self._registry

    def replace(self, sim: Simulator) -> None:
        """Swap in a new simulator (reset). Callers hold `lock` or call this through `run`."""
        with self.lock:
            self._sim = sim
            self._registry = self._make_registry(sim)
            self.generation += 1

    def locked(self, fn: Callable[[Simulator], T]) -> T:
        """Run `fn(sim)` under the lock, in the calling thread."""
        with self.lock:
            return fn(self._sim)

    async def run(self, fn: Callable[[Simulator], T]) -> T:
        """Run `fn(sim)` under the lock in a worker thread, so the event loop never blocks on it."""
        return await anyio.to_thread.run_sync(self.locked, fn)


__all__ = ["DEFAULT_START_TICK", "Shop", "healthy_shop"]
