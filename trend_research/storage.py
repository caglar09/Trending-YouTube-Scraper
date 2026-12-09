"""Shared SQLite/PostgreSQL storage. Timestamps are UTC Unix seconds."""
from datetime import datetime
from pathlib import Path
import time
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import (Boolean, Column, ForeignKey, Index, Integer, JSON, MetaData, String, Table,
                        UniqueConstraint, create_engine, delete, event, func, insert, select, update)
from sqlalchemy.engine import make_url
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .providers import BudgetExhausted

metadata = MetaData()
runs = Table("collection_runs", metadata,
    Column("id", String(36), primary_key=True),
    Column("started_at", Integer, nullable=False), Column("finished_at", Integer),
    Column("status", String(20), nullable=False), Column("errors", JSON, nullable=False),
    Column("request_counts", JSON, nullable=False))
batches = Table("batches", metadata,
    Column("id", String(36), primary_key=True),
    Column("run_id", ForeignKey("collection_runs.id"), nullable=False),
    Column("source", String(20), nullable=False), Column("region", String(2), nullable=False),
    Column("kind", String(20), nullable=False), Column("category", String(8), nullable=False),
    Column("query", String(500), nullable=False), Column("collected_at", Integer, nullable=False),
    UniqueConstraint("run_id", "source", "region", "kind", "category", "query"))
Index("ix_batches_scope", batches.c.source, batches.c.region, batches.c.kind,
      batches.c.category, batches.c.query, batches.c.collected_at)
Index("ix_batches_time", batches.c.collected_at)
observations = Table("observations", metadata,
    Column("batch_id", ForeignKey("batches.id"), primary_key=True),
    Column("item_id", String(500), primary_key=True),
    Column("position", Integer, nullable=False), Column("payload", JSON, nullable=False))
quota = Table("youtube_request_budget", metadata,
    Column("day", String(10), primary_key=True), Column("group", String(10), primary_key=True),
    Column("used", Integer, nullable=False))

worker_jobs = Table("worker_jobs", metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(100), nullable=False),
    Column("scope", JSON, nullable=False),
    Column("schedule", JSON, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("archived", Boolean, nullable=False),
    Column("queued", Boolean, nullable=False),
    Column("next_run_at", Integer),
    Column("active_run_id", String(36)),
    Column("version", Integer, nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("updated_at", Integer, nullable=False))
Index("ix_worker_due", worker_jobs.c.archived, worker_jobs.c.enabled, worker_jobs.c.next_run_at)
worker_executions = Table("worker_executions", metadata,
    Column("id", String(36), primary_key=True),
    Column("worker_id", ForeignKey("worker_jobs.id"), nullable=False),
    Column("trigger", String(12), nullable=False),
    Column("scope", JSON, nullable=False),
    Column("started_at", Integer, nullable=False),
    Column("finished_at", Integer),
    Column("status", String(20), nullable=False),
    Column("error", String(500)),
    Column("snapshot_id", String(36)),
    Column("item_count", Integer))
Index("ix_worker_history", worker_executions.c.worker_id, worker_executions.c.started_at)
worker_runtime = Table("worker_runtime", metadata,
    Column("id", Integer, primary_key=True),
    Column("owner", String(36), nullable=False),
    Column("lease_until", Integer, nullable=False),
    Column("last_seen", Integer, nullable=False))

auth_sessions = Table("auth_sessions", metadata,
    Column("digest", String(64), primary_key=True),
    Column("expires_at", Integer, nullable=False))
Index("ix_auth_session_expiry", auth_sessions.c.expires_at)
region_catalog = Table("region_catalog", metadata,
    Column("code", String(2), primary_key=True),
    Column("name", String(150), nullable=False),
    Column("verified_at", Integer))

google_region_catalog = Table("google_region_catalog", metadata,
    Column("code", String(2), primary_key=True),
    Column("name", String(150), nullable=False),
    Column("verified_at", Integer))

global_worker = Table("global_worker", metadata,
    Column("id", Integer, primary_key=True),
    Column("schedule", JSON, nullable=False),
    Column("regions", JSON, nullable=False),
    Column("enabled", Boolean, nullable=False),
    Column("version", Integer, nullable=False))

watchlist = Table("watchlist", metadata,
    Column("id", String(36), primary_key=True),
    Column("source", String(20), nullable=False),
    Column("region", String(2), nullable=False),
    Column("target", String(500), nullable=False),
    Column("label", String(150), nullable=False),
    Column("created_at", Integer, nullable=False),
    UniqueConstraint("source","region","target"))


class Store:
    def __init__(self, settings):
        self.settings = settings
        url = make_url(settings.database_url)
        if url.get_backend_name() not in ("sqlite", "postgresql"):
            raise ValueError("Only SQLite and PostgreSQL are supported")
        if url.get_backend_name() == "sqlite" and url.database not in (None, "", ":memory:"):
            Path(url.database).parent.mkdir(parents=True, exist_ok=True)
        self.engine = create_engine(url, pool_pre_ping=True)
        if url.get_backend_name() == "sqlite":
            @event.listens_for(self.engine, "connect")
            def configure(dbapi, _):
                cursor = dbapi.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=10000")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()
        metadata.create_all(self.engine)

    def close(self):
        self.engine.dispose()

    def cutoff(self):
        return int(time.time()) - self.settings.retention_days * 86400

    def reserve(self, group):
        # Persistent project-local safety ceiling. Retries consume budget too.
        day = datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
        cap = 100 if group == "search" else 10000
        dialect_insert = sqlite_insert if self.engine.dialect.name == "sqlite" else pg_insert
        with self.engine.begin() as c:
            c.execute(dialect_insert(quota).values(day=day, group=group, used=0)
                      .on_conflict_do_nothing(index_elements=["day", "group"]))
            result = c.execute(update(quota).where(quota.c.day == day, quota.c.group == group,
                                                    quota.c.used < cap).values(used=quota.c.used + 1))
            if result.rowcount != 1:
                raise BudgetExhausted(f"Local daily YouTube {group} budget exhausted")

    def start(self):
        run_id = str(uuid.uuid4())
        with self.engine.begin() as c:
            c.execute(insert(runs).values(id=run_id, started_at=int(time.time()),
                status="running", errors=[], request_counts={}))
        return run_id

    def finish(self, run_id, status, errors, counts):
        with self.engine.begin() as c:
            c.execute(update(runs).where(runs.c.id == run_id).values(
                finished_at=int(time.time()), status=status, errors=errors, request_counts=counts))

    def save(self, run_id, source, region, kind, category, query, rows, *, batch_id=None):
        batch_id = batch_id or str(uuid.uuid4())
        stamp = int(time.time())
        key = "video_id" if source == "youtube" else "keyword"
        unique = {}
        for position, row in enumerate(rows, 1):
            unique.setdefault(row[key], dict(batch_id=batch_id, item_id=row[key], position=position, payload=row))
        with self.engine.begin() as c:
            c.execute(insert(batches).values(id=batch_id, run_id=run_id, source=source,
                region=region, kind=kind, category=category, query=query, collected_at=stamp))
            if unique:
                c.execute(insert(observations), list(unique.values()))
        return len(unique)

    def prune(self):
        cutoff = self.cutoff()
        with self.engine.begin() as c:
            c.execute(delete(auth_sessions).where(auth_sessions.c.expires_at <= int(time.time())))
            c.execute(delete(worker_executions).where(
                worker_executions.c.started_at <= cutoff, worker_executions.c.status != "running"))
            expired = select(batches.c.id).where(batches.c.collected_at <= cutoff)
            c.execute(delete(observations).where(observations.c.batch_id.in_(expired)))
            result = c.execute(delete(batches).where(batches.c.collected_at <= cutoff))
            c.execute(delete(runs).where(runs.c.started_at <= cutoff,
                                        ~runs.c.id.in_(select(batches.c.run_id))))
            c.execute(delete(quota).where(quota.c.day < datetime.fromtimestamp(cutoff, ZoneInfo("America/Los_Angeles")).date().isoformat()))
        return result.rowcount

    def scopes(self):
        fields = [batches.c.source, batches.c.region, batches.c.kind, batches.c.category, batches.c.query]
        with self.engine.connect() as c:
            return [dict(row) for row in c.execute(select(*fields).distinct().where(
                batches.c.collected_at > self.cutoff()).order_by(*fields)).mappings()]

    def snapshots(self, source, region, kind, category="0", query="", number=1):
        with self.engine.connect() as c:
            stmt = select(batches).where(batches.c.source == source, batches.c.region == region.upper(),
                batches.c.kind == kind, batches.c.category == category, batches.c.query == query,
                batches.c.collected_at > self.cutoff()).order_by(
                    batches.c.collected_at.desc(), batches.c.id.desc()).limit(number)
            result = []
            for batch in c.execute(stmt).mappings():
                rows = c.execute(select(observations.c.payload, observations.c.position).where(
                    observations.c.batch_id == batch["id"]).order_by(observations.c.position)).mappings()
                result.append({"scope": {k: batch[k] for k in ("source", "region", "kind", "category", "query")},
                               "collected_at": batch["collected_at"],
                               "items": [{**row["payload"], "provider_position": row["position"]} for row in rows]})
            return result

    def latest_runs(self, limit=20):
        with self.engine.connect() as c:
            stmt = select(runs).where(runs.c.started_at > self.cutoff()).order_by(
                runs.c.started_at.desc()).limit(limit)
            return [dict(row) for row in c.execute(stmt).mappings()]

    def history(self, source, region, kind, category="0", query="", limit=30, offset=0):
        count = select(func.count()).select_from(observations).where(
            observations.c.batch_id == batches.c.id).correlate(batches).scalar_subquery()
        stmt = select(batches, count.label("item_count")).where(
            batches.c.source == source, batches.c.region == region.upper(),
            batches.c.kind == kind, batches.c.category == category,
            batches.c.query == query, batches.c.collected_at > self.cutoff()
        ).order_by(batches.c.collected_at.desc(), batches.c.id.desc()).offset(offset).limit(limit + 1)
        with self.engine.connect() as c:
            rows = [dict(row) for row in c.execute(stmt).mappings()]
        return {"items": rows[:limit], "next_offset": offset + limit if len(rows) > limit else None}

    def snapshot_detail(self, batch_id):
        with self.engine.connect() as c:
            batch = c.execute(select(batches).where(
                batches.c.id == batch_id, batches.c.collected_at > self.cutoff()
            )).mappings().first()
            if batch is None:
                return None
            rows = c.execute(select(observations.c.payload, observations.c.position).where(
                observations.c.batch_id == batch_id
            ).order_by(observations.c.position)).mappings()
            return {"id": batch["id"], "run_id": batch["run_id"],
                    "scope": {k: batch[k] for k in ("source", "region", "kind", "category", "query")},
                    "collected_at": batch["collected_at"],
                    "items": [{**row["payload"], "provider_position": row["position"]} for row in rows]}
