"""Persistent job definitions, queue, singleton runner lease and execution history."""
from datetime import datetime, timezone
import logging
import signal
from threading import Event, Thread
import time
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from apscheduler.triggers.cron import CronTrigger
from fastapi import HTTPException
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import and_, case, func, insert, or_, select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .dashboard import Scope, collect_scope
from .activity import worker_activity,record,activity_scope
from .presets import available_regions, seed, sync_regions
from .storage import runs, worker_jobs as jobs, worker_executions as executions, worker_runtime as runtime

log = logging.getLogger(__name__)
LEASE_SECONDS = 120
POLL_SECONDS = 5
HEARTBEAT_SECONDS = 10


class Schedule(BaseModel):
    mode: Literal["interval", "daily"] = "interval"
    interval_minutes: int = Field(60, ge=15, le=10080)
    daily_time: str = Field("09:00", pattern=r"^(?:[01][0-9]|2[0-3]):[0-5][0-9]$")
    timezone: str = Field("Europe/Istanbul", max_length=100)

    @field_validator("timezone")
    @classmethod
    def valid_timezone(cls, value):
        try:
            ZoneInfo(value)
        except (ZoneInfoNotFoundError, ValueError):
            raise ValueError("Use a valid IANA timezone, e.g. Europe/Istanbul") from None
        return value

    def next_after(self, stamp):
        if self.mode == "interval":
            return stamp + self.interval_minutes * 60
        hour, minute = map(int, self.daily_time.split(":"))
        trigger = CronTrigger(hour=hour, minute=minute, timezone=ZoneInfo(self.timezone))
        # Strictly after the supplied second, including exact scheduled boundaries.
        result = trigger.get_next_fire_time(None, datetime.fromtimestamp(stamp + 1, timezone.utc))
        return int(result.timestamp())


class JobSpec(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    scope: Scope
    schedule: Schedule

    @field_validator("name")
    @classmethod
    def trim_name(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Worker name cannot be blank")
        return value


class Conflict(RuntimeError):
    pass


class Missing(RuntimeError):
    pass


class JobStore:
    def __init__(self, store, clock=time.time):
        self.store, self.engine, self.clock = store, store.engine, clock

    def now(self):
        return int(self.clock())

    def list(self):
        with self.engine.connect() as c:
            return [dict(row) for row in c.execute(select(jobs).where(
                jobs.c.archived.is_(False)).order_by(jobs.c.created_at, jobs.c.id)).mappings()]

    def get(self, job_id):
        with self.engine.connect() as c:
            row = c.execute(select(jobs).where(jobs.c.id == job_id,
                jobs.c.archived.is_(False))).mappings().first()
        if row is None:
            raise Missing("Worker not found")
        return dict(row)

    def create(self, spec):
        stamp = self.now()
        row = dict(id=str(uuid4()), **spec.model_dump(), enabled=False, archived=False,
                   queued=False, next_run_at=None, active_run_id=None, version=1,
                   created_at=stamp, updated_at=stamp)
        with self.engine.begin() as c:
            c.execute(insert(jobs).values(**row))
        return row

    def change(self, job_id, action, spec=None):
        old = self.get(job_id)
        now = self.now()
        values = {}
        if action == "edit":
            if old["active_run_id"] or old["queued"]:
                raise Conflict("Pause or finish the queued/running execution before editing")
            values = spec.model_dump()
            values["next_run_at"] = spec.schedule.next_after(now) if old["enabled"] else None
        elif action == "enable":
            if old["enabled"]:
                return old
            values = {"enabled": True, "next_run_at": Schedule(**old["schedule"]).next_after(now)}
        elif action == "pause":
            values = {"enabled": False, "queued": False, "next_run_at": None}
        elif action == "run":
            if old["active_run_id"] or old["queued"]:
                raise Conflict("Worker already queued or running")
            values = {"queued": True}
        elif action == "archive":
            if old["active_run_id"]:
                raise Conflict("Wait for the active execution before deleting")
            values = {"archived": True, "enabled": False, "queued": False, "next_run_at": None}
        else:
            raise ValueError("Unknown action")
        with self.engine.begin() as c:
            result = c.execute(update(jobs).where(jobs.c.id == job_id,
                jobs.c.version == old["version"], jobs.c.archived.is_(False)).values(
                    **values, version=old["version"] + 1, updated_at=now))
            if result.rowcount != 1:
                raise Conflict("Worker changed concurrently; reload and retry")
        return {**old, **values, "version": old["version"] + 1, "updated_at": now}

    def history(self, job_id, limit=30):
        # Archived jobs keep their execution records until retention expires.
        with self.engine.connect() as c:
            exists = c.execute(select(jobs.c.id).where(jobs.c.id == job_id)).scalar_one_or_none()
            if exists is None:
                raise Missing("Worker not found")
            return [dict(row) for row in c.execute(select(executions).where(
                executions.c.worker_id == job_id,
                or_(executions.c.started_at > self.store.cutoff(), executions.c.status == "running")
            ).order_by(executions.c.started_at.desc(), executions.c.id.desc()).limit(limit)).mappings()]

    def acquire(self, owner):
        stamp = self.now()
        dialect_insert = sqlite_insert if self.engine.dialect.name == "sqlite" else pg_insert
        with self.engine.begin() as c:
            c.execute(dialect_insert(runtime).values(id=1, owner=owner, lease_until=0, last_seen=0)
                      .on_conflict_do_nothing(index_elements=["id"]))
            changed = c.execute(update(runtime).where(runtime.c.id == 1,
                or_(runtime.c.owner == owner, runtime.c.lease_until <= stamp)
            ).values(owner=owner, lease_until=stamp + LEASE_SECONDS, last_seen=stamp))
            return changed.rowcount == 1

    def renew(self, owner):
        stamp = self.now()
        with self.engine.begin() as c:
            return c.execute(update(runtime).where(runtime.c.id == 1, runtime.c.owner == owner,
                runtime.c.lease_until > stamp).values(
                lease_until=stamp + LEASE_SECONDS, last_seen=stamp)).rowcount == 1

    def release(self, owner):
        with self.engine.begin() as c:
            c.execute(update(runtime).where(runtime.c.id == 1, runtime.c.owner == owner).values(lease_until=0))

    def status(self):
        with self.engine.connect() as c:
            row = c.execute(select(runtime).where(runtime.c.id == 1)).mappings().first()
            return {"online": bool(row and row["lease_until"] > self.now()),
                    "last_seen": row["last_seen"] if row else None,
                    "poll_seconds": POLL_SECONDS}

    def _owns(self, c, owner):
        # Lock the singleton runtime row on PostgreSQL; SQLite write transactions serialize.
        stmt = select(runtime.c.owner).where(runtime.c.id == 1,
            runtime.c.owner == owner, runtime.c.lease_until > self.now())
        return c.execute(stmt.with_for_update()).scalar_one_or_none() == owner

    def recover(self, owner):
        """Once a new lease is acquired, settle abandoned executions, never replay blindly."""
        now = self.now()
        with self.engine.begin() as c:
            # No-op write obtains SQLite's writer lock before reading.
            c.execute(update(runtime).where(runtime.c.id == 1, runtime.c.owner == owner)
                      .values(last_seen=runtime.c.last_seen))
            if not self._owns(c, owner):
                return
            stale = c.execute(select(jobs.c.id, jobs.c.active_run_id).where(
                jobs.c.active_run_id.is_not(None))).all()
            for job_id, run_id in stale:
                prior = c.execute(select(runs.c.status).where(runs.c.id == run_id)).scalar_one_or_none()
                status = prior if prior in ("success", "failed", "partial") else "interrupted"
                error = "Runner stopped before finalizing execution"
                c.execute(update(executions).where(executions.c.id == run_id).values(
                    status=status, finished_at=now, error=error))
                c.execute(update(runs).where(runs.c.id == run_id, runs.c.status == "running").values(
                    status="interrupted", finished_at=now, errors=[{"error": error}]))
                c.execute(update(jobs).where(jobs.c.id == job_id, jobs.c.active_run_id == run_id).values(
                    active_run_id=None, version=jobs.c.version + 1, updated_at=now))

    def claim(self, owner):
        now = self.now()
        due = and_(jobs.c.enabled.is_(True), jobs.c.next_run_at <= now)
        with self.engine.begin() as c:
            c.execute(update(runtime).where(runtime.c.id == 1, runtime.c.owner == owner)
                      .values(last_seen=runtime.c.last_seen))
            if not self._owns(c, owner):
                return None
            job = c.execute(select(jobs).where(jobs.c.archived.is_(False),
                jobs.c.active_run_id.is_(None), or_(jobs.c.queued.is_(True), due)
            ).order_by(case((jobs.c.queued.is_(True), 0), else_=1),
                       jobs.c.next_run_at, jobs.c.created_at, jobs.c.id).limit(1)).mappings().first()
            if job is None:
                return None
            job = dict(job)
            run_id = str(uuid4())
            manual = job["queued"]
            next_run = job["next_run_at"]
            if job["enabled"] and next_run is not None and next_run <= now:
                next_run = Schedule(**job["schedule"]).next_after(now)
            changed = c.execute(update(jobs).where(jobs.c.id == job["id"],
                jobs.c.version == job["version"], jobs.c.active_run_id.is_(None)).values(
                    active_run_id=run_id, queued=False, next_run_at=next_run,
                    version=job["version"] + 1, updated_at=now))
            if changed.rowcount != 1:
                return None
            c.execute(insert(runs).values(id=run_id, started_at=now, status="running",
                                           errors=[], request_counts={}))
            c.execute(insert(executions).values(id=run_id, worker_id=job["id"],
                trigger="manual" if manual else "scheduled", scope=job["scope"],
                started_at=now, status="running"))
            return {**job, "run_id": run_id}

    def complete(self, owner, job, status, error=None, snapshot=None):
        now = self.now()
        run_id = job["run_id"]
        with self.engine.begin() as c:
            c.execute(update(runtime).where(runtime.c.id == 1, runtime.c.owner == owner)
                      .values(last_seen=runtime.c.last_seen))
            if not self._owns(c, owner):
                return False
            # A provider failure may have already finalized the shared collection run.
            c.execute(update(runs).where(runs.c.id == run_id, runs.c.status == "running").values(
                status=status, finished_at=now, errors=[{"error": error}] if error else []))
            c.execute(update(executions).where(executions.c.id == run_id,
                executions.c.status == "running").values(
                status=status, error=error, finished_at=now,
                snapshot_id=snapshot["id"] if snapshot else None,
                item_count=len(snapshot["items"]) if snapshot else None))
            c.execute(update(jobs).where(jobs.c.id == job["id"], jobs.c.active_run_id == run_id).values(
                active_run_id=None, version=jobs.c.version + 1, updated_at=now))
            return True


def validate_scope(settings, scope, store=None):
    if scope.region not in (available_regions(store,scope.source) if store else settings.countries):
        raise HTTPException(422, "Choose a country in configured COUNTRIES")
    if scope.source == "youtube" and not settings.api_key:
        raise HTTPException(503, "YouTube API key is not configured")
    if scope.source == "google_trends" and not settings.google_enabled:
        raise HTTPException(503, "Google Trends is disabled")


def execute_job(manager, owner, job, collect_fn=collect_scope):
    with worker_activity(manager.store,job.get('name','Collection worker'),job['id'],job['run_id'],{'scope':job['scope'],'trigger':'manual' if job.get('queued') else 'scheduled'}) as start:
        return _execute_job(manager,owner,job,collect_fn,start)


def _execute_job(manager, owner, job, collect_fn, start):
    snapshot = None
    error = None
    status = "failed"
    try:
        scope = Scope(**job["scope"])
        validate_scope(manager.store.settings, scope, manager.store)
        snapshot = collect_fn(manager.store, scope, run_id=job["run_id"],
                              max_pages=manager.store.settings.max_pages)
        if snapshot is None:
            raise RuntimeError("Snapshot not saved")
        status = "success"
    except HTTPException as exc:
        error = str(exc.detail)[:500]
    except Exception as exc:
        error = type(exc).__name__
    committed=manager.complete(owner, job, status, error, snapshot)
    record('worker','collection','success' if status=='success' and committed else 'blocked' if committed and any(word in (error or '').lower() for word in ('quota','budget','cooldown','rate limit')) else 'error',start=start,details={'phase':'finished','scope':job['scope'],'worker_id':job['id'],'run_id':job['run_id'],'trigger':'manual' if job.get('queued') else 'scheduled',**({'snapshot_id':snapshot['id'],'item_count':len(snapshot['items'])} if snapshot else {}),**({'reason':'lease_lost'} if not committed else {'reason':'quota' if 'quota' in (error or '').lower() or 'budget' in (error or '').lower() else 'provider'} if error else {})})
    log.info("Worker %s execution %s: %s", job["id"], job["run_id"], status)


def serve(store):
    """Run separately from the API. Schedules are read from the database each poll."""
    manager = JobStore(store)
    owner = str(uuid4())
    stop, lost, heartbeat_stop = Event(), Event(), Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())

    def heartbeat():
        while not heartbeat_stop.wait(HEARTBEAT_SECONDS):
            try:
                if not manager.renew(owner):
                    lost.set()
                    return
            except Exception:
                log.exception("Worker heartbeat failed")
                # Do not start more work if the database lease cannot be confirmed.
                lost.set()
                return

    while not stop.is_set() and not manager.acquire(owner):
        log.info("Another runner holds the database lease")
        stop.wait(POLL_SECONDS)
    if stop.is_set():
        manager.release(owner)
        return
    thread = Thread(target=heartbeat, daemon=True, name="worker-heartbeat")
    thread.start()
    try:
        with activity_scope(store,"worker-runner","Managed runner",owner):
            record("worker","runner","info",details={"phase":"started"})
            manager.recover(owner)
            from .research import recover_research,run_next
            recover_research(store)
            record("worker","runner","info",details={"phase":"recovered"})
            record("worker","runner","success",details={"phase":"online"})
        log.info("Managed worker online")
        seed(store)
        last_prune = 0
        last_region_sync = 0
        last_channel_tracking = 0
        while not stop.is_set() and not lost.is_set():
            if manager.now() - last_prune >= 900:
                store.prune()
                last_prune = manager.now()
            if store.settings.country_presets and store.settings.api_key and manager.now() - last_region_sync >= 86400:
                last_region_sync = manager.now()
                try:
                    with worker_activity(store,'region_sync') as start:
                        sync_regions(store)
                        record('worker','region_sync','success',start=start,details={'phase':'finished'})
                except Exception as exc:
                    log.warning("Region catalog refresh failed: %s", type(exc).__name__)
            job = manager.claim(owner)
            if job:
                execute_job(manager, owner, job)
            elif not run_next(store):
                if store.settings.channel_tracking_enabled and manager.now()-last_channel_tracking>=store.settings.channel_tracking_hours*3600:
                    last_channel_tracking=manager.now()
                    try:
                        from .research_evidence import track_channels
                        with worker_activity(store,'channel_tracking') as start:
                            track_channels(store)
                            record('worker','channel_tracking','success',start=start,details={'phase':'finished'})
                    except Exception as exc:
                        log.warning("Channel tracking failed: %s",type(exc).__name__)
                else:
                    stop.wait(POLL_SECONDS)
        if lost.is_set():
            with activity_scope(store,"worker-runner","Managed runner",owner):
                record("worker","runner","error",details={"reason":"lease_lost"})
            raise RuntimeError("Runner lost database lease; restarting is required")
    finally:
        heartbeat_stop.set()
        thread.join()
        manager.release(owner)
        with activity_scope(store,'worker-runner','Managed runner',owner):
            record('worker','runner','info',details={'phase':'offline'})
