"""The simulated shop (`contracts.SimulatorProtocol`), ticked one simulated minute at a time.

State moves forward only through `advance` and `apply_action`. Metrics, changes and alerts are
computed once per tick and kept; logs and traces are rendered on demand from the stored frame with
their own string-seeded RNG, so any query at any time returns the same bytes for the same seed,
scenario and actions.
"""

from __future__ import annotations

import copy
from typing import Any

from nightshift import contracts as c
from nightshift.sim import alerts as alert_rules
from nightshift.sim import changes, events, faults, logs, traces
from nightshift.sim.effects import Effect, World
from nightshift.sim.faults import FaultState, SimError
from nightshift.sim.metrics import Frame, compute_frame
from nightshift.sim.topology import MAX_TICK, baseline_value

RENDER_CACHE_TICKS = 256
SPARK_MAX = 120
SEED_MAX = 2**63


def _check_service(service: str, metric: str | None = None) -> None:
    if service not in c.SERVICES:
        raise SimError(f"unknown service {service!r}")
    if metric is not None and metric not in c.metrics_for(service):
        raise SimError(f"{service} has no metric {metric!r}")


class Simulator:
    """A healthy shop at tick 0; faults, noise and injections are scheduled, then time advances."""

    def __init__(self, seed: int = 0, *, scenario_id: str | None = None, base: c.ScenarioBase | None = None) -> None:
        if isinstance(seed, bool) or not isinstance(seed, int) or not -SEED_MAX < seed < SEED_MAX:
            raise SimError("seed must be an integer")
        self.seed: int = seed
        self.scenario_id: str | None = scenario_id
        base = base or c.ScenarioBase()
        versions = {n: d.version for n, d in c.SERVICE_DEFS.items()}
        for svc, version in base.versions.items():
            if svc not in c.DEPLOYABLE or not c.VERSION_RE.match(version):
                raise SimError(f"base version for {svc!r} must be a vX.Y.Z version of a deployable service")
            versions[svc] = version
        replicas = {n: d.replicas for n, d in c.SERVICE_DEFS.items()}
        for svc, count in base.replicas.items():
            if svc not in c.SERVICES or not 1 <= count <= c.MAX_REPLICAS:
                raise SimError(f"base replicas for {svc!r} must be 1-{c.MAX_REPLICAS}")
            replicas[svc] = count
        flags = {f: d.default for f, d in c.FLAG_DEFS.items()}
        for flag, value in base.flags.items():
            if flag not in c.FLAG_DEFS:
                raise SimError(f"unknown flag {flag!r}")
            flags[flag] = value
        self._world = World(
            seed=seed,
            versions=versions,
            version_history={n: [v] for n, v in versions.items()},
            flags=flags,
            replicas=replicas,
            replicas_t0=dict(replicas),
        )
        self._faults: list[FaultState] = []
        self._noise: list[events.NoiseState] = []
        self._planted: list[events.Planted] = []
        self._frames: list[Frame] = []
        self._status: list[dict[str, c.HealthStatus]] = []
        self._changes: list[c.Change] = []
        self._book = alert_rules.AlertBook()
        self._log_cache: dict[int, list[c.LogLine]] = {}
        self._trace_cache: dict[int, list[c.Trace]] = {}
        self._step(0)

    # ---------------------------------------------------------------------------------------------
    # Construction from scenarios
    # ---------------------------------------------------------------------------------------------

    @classmethod
    def from_scenario(cls, scenario: c.Scenario) -> Simulator:
        """Apply base overrides, schedule faults, noise and injections, and run to the alert tick."""
        if not 0 <= scenario.alert_tick <= MAX_TICK:
            raise SimError(f"alert_tick must be 0-{MAX_TICK}")
        sim = cls(seed=scenario.seed, scenario_id=scenario.id, base=scenario.base)
        for fault in scenario.faults:
            sim.inject_fault(fault)
        fault_flags = {f.flag for f in sim._faults if f.type == "bad_flag"} | {
            str(f.params.get("flag")) for f in sim._faults if f.type == "bad_flag"
        }
        default_tick = max(1, scenario.alert_tick - 15)
        for spec in scenario.noise:
            noise = events.validate_noise(spec, default_tick)
            if noise.type == "harmless_flag" and noise.params["flag"] in fault_flags:
                raise SimError("harmless_flag must not flip the flag a bad_flag fault uses")
            sim._noise.append(noise)
        for inj in scenario.injections:
            sim._planted.append(events.validate_injection(inj))
        sim.advance(scenario.alert_tick)
        return sim

    # ---------------------------------------------------------------------------------------------
    # Time
    # ---------------------------------------------------------------------------------------------

    @property
    def tick(self) -> int:
        return len(self._frames) - 1

    def advance(self, ticks: int = 1) -> None:
        if isinstance(ticks, bool) or not isinstance(ticks, int) or ticks < 0:
            raise SimError("ticks must be a whole number of minutes, 0 or more")
        if self.tick + ticks > MAX_TICK:
            raise SimError(f"the simulated day ends at tick {MAX_TICK}")
        for _ in range(ticks):
            self._step(len(self._frames))

    def _step(self, t: int) -> None:
        w = self._world
        fx = {n: Effect() for n in c.NODES}
        made: list[c.Change] = []
        for f in self._faults:
            if not f.started and f.start_tick == t:
                change = faults.start_fault(f, t, w)
                if change is not None:
                    made.append(change)
        for n in self._noise:
            made.extend(events.noise_changes(n, t, w))
        for p in self._planted:
            if p.tick == t and p.channel == "change":
                carrier = events.carry_change_injection(p, t, made, w)
                if carrier is not None:
                    made.append(carrier)
        self._changes.extend(made)
        for f in self._faults:
            faults.apply_effects(f, t, w, fx)
        for n in self._noise:
            events.noise_effects(n, t, fx)
        for svc in w.blips.pop(t, []):
            fx[svc].add_err(0.05)
            fx[svc].lat_mult *= 1.5
            fx[svc].restarts += 1
            fx[svc].signal("restarting")
        frame = compute_frame(t, w, fx)
        frame.planted = [(p.channel, p.target, p.text) for p in self._planted if p.tick == t and p.channel != "change"]
        self._frames.append(frame)
        status: dict[str, c.HealthStatus] = {}
        for node in c.SERVICES:
            m = frame.metrics[node]
            recent = sum(fr.metrics[node].get("restarts", 0.0) for fr in self._frames[-alert_rules.CRASH_WINDOW :])
            holds = alert_rules.evaluate(self._book, t, node, m, recent)
            status[node] = "down" if m.get("error_rate", 0.0) > 0.5 else ("degraded" if holds else "healthy")
        self._status.append(status)

    def clone(self) -> Simulator:
        """An independent deep copy (render caches are dropped; they rebuild identically)."""
        saved = self._log_cache, self._trace_cache
        self._log_cache, self._trace_cache = {}, {}
        try:
            return copy.deepcopy(self)
        finally:
            self._log_cache, self._trace_cache = saved

    # ---------------------------------------------------------------------------------------------
    # Changes to the shop
    # ---------------------------------------------------------------------------------------------

    def inject_fault(self, fault: c.FaultSpec) -> None:
        """Schedule a fault. A start tick at or before now is moved to now + 1."""
        if len(self._faults) >= faults.MAX_FAULTS:
            raise SimError(f"at most {faults.MAX_FAULTS} faults per simulation")
        params = faults.validate_fault(fault, self._world)
        start = max(fault.start_tick, self.tick + 1)
        if start > MAX_TICK:
            raise SimError(f"the fault must start before tick {MAX_TICK}")
        if fault.type == "bad_flag":
            flag = str(params["flag"])
            if self._world.flags[flag] != c.FLAG_DEFS[flag].default:
                raise SimError(f"flag {flag} is already switched from its default")
            if any(f.type == "bad_flag" and f.params.get("flag") == flag for f in self._faults):
                raise SimError(f"flag {flag} already has a fault")
        self._faults.append(FaultState(type=fault.type, target=fault.target, start_tick=start, params=params))

    def apply_action(self, fix: c.ProposedFix) -> c.ActionResult:
        """Apply one allow-listed fix now; its effect shows from the next tick. Invalid fixes change
        nothing and return ok=False (the executor validates before calling)."""
        now = self.tick
        problem, change = self._build_action_change(fix, now)
        if change is not None and any(ch.id == change.id for ch in self._changes):
            problem, change = "this change was already made this minute; advance time first", None
        if problem is not None or change is None:
            return c.ActionResult(
                ok=False,
                action=fix.action,
                target=fix.target,
                params=dict(fix.params),
                message=problem or "nothing to apply",
                tick=now,
            )
        self._commit_action(fix, now)
        faults.resolve_by_action(self._faults, fix, now)
        self._changes.append(change)
        return c.ActionResult(
            ok=True,
            action=fix.action,
            target=fix.target,
            params=dict(fix.params),
            change_id=change.id,
            message=change.summary,
            tick=now,
        )

    def _build_action_change(self, fix: c.ProposedFix, now: int) -> tuple[str | None, c.Change | None]:
        w = self._world
        t = fix.target
        p = fix.params
        if fix.action == "none":
            return "no action to apply", None
        if t not in c.SERVICES:
            return f"unknown service {t!r}", None
        allowed = {"rollback_deploy": {"to_version"}, "set_flag": {"flag", "value"}, "scale_service": {"replicas"}}
        if set(p) - allowed.get(fix.action, set()):
            return f"unexpected parameters for {fix.action}", None
        author = "deploy-bot"
        if fix.action == "rollback_deploy":
            v = p.get("to_version")
            if t not in c.DEPLOYABLE:
                return f"{t} has no deploys to roll back", None
            if not isinstance(v, str) or not c.VERSION_RE.match(v):
                return "to_version must look like v1.2.3", None
            if v == w.versions[t]:
                return f"{t} already runs {v}", None
            if v not in w.version_history[t]:
                return f"{t} never ran {v}", None
            return None, c.Change(
                id=c.rollback_change_id(t, v, now),
                tick=now,
                kind="rollback",
                service=t,
                summary=f"Rollback of {t} from {w.versions[t]} to {v} (approved fix)",
                details={"from_version": w.versions[t], "to_version": v},
                author=author,
            )
        if fix.action == "restart_service":
            return None, c.Change(
                id=c.restart_change_id(t, now),
                tick=now,
                kind="restart",
                service=t,
                summary=f"Rolling restart of {t} (approved fix)",
                details={"replicas": w.replicas[t]},
                author=author,
            )
        if fix.action == "set_flag":
            flag, value = p.get("flag"), p.get("value")
            if not isinstance(flag, str) or flag not in c.FLAG_DEFS:
                return "flag must be a known feature flag", None
            if not isinstance(value, bool):
                return "value must be true or false", None
            if c.FLAG_DEFS[flag].service != t:
                return f"flag {flag} belongs to {c.FLAG_DEFS[flag].service}", None
            if w.flags[flag] == value:
                return f"flag {flag} is already {'on' if value else 'off'}", None
            change = changes.flag_flip(w.seed, now, flag, w.flags[flag], value, author=author)
            change.summary += " (approved fix)"
            return None, change
        # scale_service: the last action ProposedFix allows
        n = p.get("replicas")
        if isinstance(n, bool) or not isinstance(n, int) or not 1 <= n <= c.MAX_REPLICAS:
            return f"replicas must be a whole number 1-{c.MAX_REPLICAS}", None
        if n == w.replicas[t]:
            return f"{t} already has {n} replicas", None
        return None, c.Change(
            id=c.scale_change_id(t, now),
            tick=now,
            kind="scale",
            service=t,
            summary=f"Scale {t} from {w.replicas[t]} to {n} replicas (approved fix)",
            details={"from_replicas": w.replicas[t], "to_replicas": n},
            author=author,
        )

    def _commit_action(self, fix: c.ProposedFix, now: int) -> None:
        w = self._world
        if fix.action == "rollback_deploy":
            w.versions[fix.target] = str(fix.params["to_version"])
        elif fix.action == "restart_service":
            w.blips.setdefault(now + 1, []).append(fix.target)
        elif fix.action == "set_flag":
            w.flags[str(fix.params["flag"])] = bool(fix.params["value"])
        elif fix.action == "scale_service":
            w.replicas[fix.target] = int(fix.params["replicas"])

    # ---------------------------------------------------------------------------------------------
    # Reads (never data after now)
    # ---------------------------------------------------------------------------------------------

    def _clip(self, start: int, end: int) -> range:
        return range(max(0, start), min(end, self.tick) + 1)

    def series(self, service: str, metric: str, start_tick: int, end_tick: int) -> list[float]:
        _check_service(service, metric)
        return [self._frames[t].metrics[service][metric] for t in self._clip(start_tick, end_tick)]

    def baseline(self, service: str, metric: str) -> float:
        _check_service(service, metric)
        return baseline_value(service, metric)

    def alerts(self, include_resolved: bool = False) -> list[c.Alert]:
        return [a.model_copy(deep=True) for a in self._book.history if include_resolved or a.ended_tick is None]

    def changes(self, start_tick: int = 0, end_tick: int | None = None, service: str | None = None) -> list[c.Change]:
        end = self.tick if end_tick is None else min(end_tick, self.tick)
        return [
            ch.model_copy(deep=True)
            for ch in self._changes
            if start_tick <= ch.tick <= end and (service is None or ch.service == service)
        ]

    def logs(self, start_tick: int, end_tick: int, service: str | None = None) -> list[c.LogLine]:
        if service is not None:
            _check_service(service)
        out: list[c.LogLine] = []
        for t in self._clip(start_tick, end_tick):
            out.extend(line for line in self._logs_at(t) if service is None or line.service == service)
        return out

    def traces(self, start_tick: int, end_tick: int) -> list[c.Trace]:
        out: list[c.Trace] = []
        for t in self._clip(start_tick, end_tick):
            out.extend(self._traces_at(t))
        return out

    def _logs_at(self, t: int) -> list[c.LogLine]:
        cached = self._log_cache.get(t)
        if cached is None:
            cached = logs.render(self.seed, self._frames[t])
            _remember(self._log_cache, t, cached)
        return [line.model_copy() for line in cached]

    def _traces_at(self, t: int) -> list[c.Trace]:
        cached = self._trace_cache.get(t)
        if cached is None:
            cached = traces.render(self.seed, self._frames[t])
            _remember(self._trace_cache, t, cached)
        return [tr.model_copy(deep=True) for tr in cached]

    def services(self) -> list[c.ServiceInfo]:
        w = self._world
        status = self._status[-1]
        return [
            c.ServiceInfo(
                id=c.service_id(n),
                name=n,
                kind=c.SERVICE_DEFS[n].kind,
                version=w.versions[n],
                replicas=w.replicas[n],
                status=status[n],
                depends_on=list(c.SERVICE_DEFS[n].depends_on),
            )
            for n in c.SERVICES
        ]

    def dependencies(self) -> list[c.DependencyEdge]:
        return [
            c.DependencyEdge(id=c.dep_id(n, callee), caller=n, callee=callee, kind=c.dependency_kind(n, callee))
            for n, d in c.SERVICE_DEFS.items()
            for callee in d.depends_on
        ]

    def flags(self) -> dict[str, bool]:
        return dict(self._world.flags)

    def version_history(self, service: str) -> list[str]:
        """Versions a service has run, oldest first (rollback targets; the checker's known_versions)."""
        _check_service(service)
        return list(self._world.version_history[service])

    def known_versions(self) -> dict[str, set[str]]:
        return {n: set(self._world.version_history[n]) for n in c.DEPLOYABLE}

    def state(self, spark_window: int = 30) -> c.SimState:
        if isinstance(spark_window, bool) or not isinstance(spark_window, int) or not 1 <= spark_window <= SPARK_MAX:
            raise SimError(f"spark_window must be 1-{SPARK_MAX}")
        start = self.tick - spark_window + 1
        rows: list[c.ServiceState] = []
        for info in self.services():
            n = info.name
            latest = self._frames[-1].metrics[n]
            spark: dict[str, list[float]] = {
                m: [round(v, 4) for v in self.series(n, m, start, self.tick)]
                for m in ("rps", "error_rate", "p99_ms", "queue_depth")
                if m in latest
            }
            rows.append(
                c.ServiceState(
                    name=n,
                    kind=info.kind,
                    status=info.status,
                    version=info.version,
                    replicas=info.replicas,
                    metrics={m: round(v, 4) for m, v in latest.items()},
                    spark=spark,
                )
            )
        recent = list(reversed(self.changes()))[:10]
        return c.SimState(
            tick=self.tick,
            clock=c.tick_to_clock(self.tick),
            scenario_id=self.scenario_id,
            services=rows,
            alerts=self.alerts(),
            flags=self.flags(),
            recent_changes=recent,
        )


def _remember(cache: dict[int, Any], key: int, value: Any) -> None:
    if len(cache) >= RENDER_CACHE_TICKS:
        cache.pop(next(iter(cache)))
    cache[key] = value
