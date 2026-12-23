"""Phishing simulations and training: Microsoft Defender's Attack simulation training, with who fell for each
simulated phish, who reported it, who keeps falling for them and who finished the training they were given.

Needs Defender for Office 365 Plan 2 and AttackSimulation.Read.All, added in Office Sentry 2.8
(``permission_batch``): until the client approves it, nothing is read and the status says waiting, so the run
doesn't fail. Microsoft offers it in the commercial cloud only (``clouds.CLOUDS``' ``missing``). Results are read
for the newest ``phishing.NEWEST`` simulations of the last year; the repeat offenders and training lists cover
everyone at once and are read on their own, so one that fails doesn't lose the rest. Addresses and devices Microsoft
gives with each click aren't kept.
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from ..devices import parse_ts
from ..graph import GraphError, LicenseRequired, PermissionMissing
from ..phishing import DAYS, NEWEST, PERMISSION, REPEAT, RESULTS, TRAINING, share
from ..text import plural
from .base import Collector, RunContext, register
from .connection import awaiting, granted

SIMULATIONS = "/security/attackSimulation/simulations"
FIELDS = "id,displayName,attackTechnique,status,launchDateTime,completionDateTime,isAutomated,payloadDeliveryPlatform"
REPEAT_PATH = "/reports/security/getAttackSimulationRepeatOffenders"
TRAINING_PATH = "/reports/security/getAttackSimulationTrainingUserCoverage"
RAN = ("running", "succeeded")  # drafts, scheduled, cancelled and failed ones never reached anyone
MAX_PAGES = 100
GONE = (400, 404)  # Microsoft answers these where Attack simulation training was never opened


def _text(value) -> str | None:
    return value.strip() or None if isinstance(value, str) else None


def _count(value) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _who(user) -> dict:
    user = user if isinstance(user, dict) else {}
    return {k: _text(user.get(f)) for k, f in (("userId", "userId"), ("name", "displayName"), ("email", "email"))}


def _person_id(who: dict) -> str | None:
    return who["userId"] or (who["email"] or "").lower() or None


def result(r: dict) -> dict:
    """One person's result in one simulation. Someone Microsoft counts as compromised clicked too."""
    events = r.get("simulationEvents") if isinstance(r.get("simulationEvents"), list) else []
    compromised = r.get("isCompromised") is True
    clicked = any("click" in str(e.get("eventName") or "").lower() for e in events if isinstance(e, dict))
    return {
        **_who(r.get("simulationUser")),
        "clicked": clicked or compromised,
        "compromised": compromised,
        "compromisedAt": _text(r.get("compromisedDateTime")) if compromised else None,
        "reported": parse_ts(r.get("reportedPhishDateTime")) is not None,
        "assigned": _count(r.get("assignedTrainingsCount")),
        "completed": _count(r.get("completedTrainingsCount")),
    }


def _training(t: dict) -> dict:
    return {
        "name": _text(t.get("displayName")),
        "status": _text(t.get("trainingStatus")),
        "assigned": _text(t.get("assignedDateTime")),
        "completed": _text(t.get("completionDateTime")),
    }


@register
class PhishingTraining(Collector):
    key = "phishing_training"
    title = "Phishing simulations and training"
    description = (
        "Microsoft Defender's phishing simulations of the last year, who fell for or reported each, and the training "
        "people were given."
    )
    permissions = (PERMISSION,)
    needs = ("defender_o365_p2",)

    def collect(self, ctx: RunContext) -> None:
        if ctx.capabilities.get("defender_o365_p2") is False:
            ctx.log("Tenant has no Defender for Office 365 Plan 2; no phishing simulations to read")
            self._status(ctx, "unlicensed")
            return
        if awaiting(ctx, PERMISSION):
            ctx.log(f"Waiting for the client to approve {PERMISSION}; phishing simulations are skipped")
            self._status(ctx, "waiting")
            return
        try:
            found = ctx.paged(ctx.graph.get_all(SIMULATIONS, params={"$select": FIELDS}, max_pages=MAX_PAGES))
        except LicenseRequired as exc:
            ctx.log(f"Phishing simulations aren't available: {exc.message}")
            self._status(ctx, "unlicensed")
            return
        except PermissionMissing as exc:
            if granted(ctx, PERMISSION):  # approved, so the refusal is the licence's
                ctx.log(f"Phishing simulations aren't available: {exc.message}")
                self._status(ctx, "unlicensed")
            else:
                ctx.log(f"Phishing simulations skipped: {PERMISSION} isn't approved yet ({exc.message})")
                self._status(ctx, "waiting")
            return
        except GraphError as exc:
            if exc.status in GONE:
                ctx.log(f"Phishing simulations aren't available: {exc.message}")
                self._status(ctx, "unlicensed")
            else:
                ctx.warn(f"Phishing simulations weren't readable: {exc.message}")
                self._status(ctx, "failed")
            return

        since = datetime.now(UTC) - timedelta(days=DAYS)
        ran = [
            s
            for s in found
            if isinstance(s, dict)
            and isinstance(s.get("id"), str)
            and s.get("status") in RAN
            and (when := parse_ts(s.get("launchDateTime"))) is not None
            and when >= since
        ]
        ran.sort(key=lambda s: parse_ts(s["launchDateTime"]), reverse=True)
        unread = self._simulations(ctx, ran[:NEWEST])
        states = {
            RESULTS: "failed" if unread and unread == len(ran[:NEWEST]) else "read",
            REPEAT: self._part(ctx, "Who keeps falling for simulations", lambda: self._repeat(ctx)),
            TRAINING: self._part(ctx, "Training people were given", lambda: self._trainings(ctx)),
        }
        self._status(ctx, "read", **states, total=len(ran), unread=unread)

    @staticmethod
    def _part(ctx: RunContext, what: str, read) -> str:
        try:
            read()
        except GraphError as exc:
            ctx.warn(f"{what} couldn't be read: {exc.message}")
            return "failed"
        return "read"

    @staticmethod
    def _simulations(ctx: RunContext, chosen: list[dict]) -> int:
        """Store each simulation and everyone's result in it; how many results couldn't be read."""
        simulations, results, unread = [], {}, 0
        for s in chosen:
            row = {
                "name": _text(s.get("displayName")),
                "technique": _text(s.get("attackTechnique")),
                "status": _text(s.get("status")),
                "launched": _text(s.get("launchDateTime")),
                "completed": _text(s.get("completionDateTime")),
                "automated": s.get("isAutomated") is True,
                "platform": _text(s.get("payloadDeliveryPlatform")),
            }
            try:
                path = f"{SIMULATIONS}/{s['id']}/report/simulationUsers"
                answered = ctx.paged(ctx.graph.get_all(path, max_pages=MAX_PAGES))
            except GraphError as exc:
                unread += 1
                ctx.warn(f"Results of {row['name'] or 'a simulation'} couldn't be read: {exc.message}")
                simulations.append((s["id"], {**row, "people": None}))
                continue
            mine = {}
            for r in answered:
                if isinstance(r, dict) and (who := _person_id(kept := result(r))):
                    mine[f"{s['id']}:{who}"] = {**kept, "simulation": s["id"]}
            results.update(mine)
            counts = {k: sum(r[k] for r in mine.values()) for k in ("clicked", "compromised", "reported")}
            simulations.append((s["id"], {**row, "people": len(mine), **counts}))
        ctx.objects("phishing_simulation", simulations)
        ctx.objects("phishing_result", list(results.items()))
        ctx.metric("phishing.simulations", len(simulations))
        read = [s for _, s in simulations if s["people"]]
        sent = sum(s["people"] for s in read)
        if sent:
            ctx.metric("phishing.compromised_pct", share(sum(s["compromised"] for s in read), sent))
            ctx.metric("phishing.reported_pct", share(sum(s["reported"] for s in read), sent))
        ctx.log(f"{plural(len(simulations), 'phishing simulation')} in the last {DAYS} days")
        return unread

    @staticmethod
    def _repeat(ctx: RunContext) -> None:
        rows = {}
        for r in ctx.paged(ctx.graph.get_all(REPEAT_PATH, max_pages=MAX_PAGES)):
            who = _who(r.get("attackSimulationUser") if isinstance(r, dict) else None)
            if key := _person_id(who):
                rows[key] = {**who, "times": _count(r.get("repeatOffenceCount"))}
        ctx.objects("phishing_repeat", list(rows.items()))

    @staticmethod
    def _trainings(ctx: RunContext) -> None:
        rows = {}
        for r in ctx.paged(ctx.graph.get_all(TRAINING_PATH, max_pages=MAX_PAGES)):
            who = _who(r.get("attackSimulationUser") if isinstance(r, dict) else None)
            given = r.get("userTrainings") if isinstance(r, dict) else None
            trainings = [_training(t) for t in given or [] if isinstance(t, dict)] if isinstance(given, list) else []
            if (key := _person_id(who)) and trainings:
                rows[key] = {**who, "trainings": trainings}
        ctx.objects("phishing_training", list(rows.items()))
        every = [t for r in rows.values() for t in r["trainings"]]
        if every:
            ctx.metric("phishing.training_pct", share(sum(t["status"] == "completed" for t in every), len(every)))

    @staticmethod
    def _status(ctx: RunContext, state: str, **extra) -> None:
        ctx.objects("phishing_status", [("status", {"state": state, **extra})])
