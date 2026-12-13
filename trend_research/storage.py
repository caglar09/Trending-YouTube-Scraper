"""Shared SQLite/PostgreSQL storage. Timestamps are UTC Unix seconds."""
from datetime import datetime, timedelta
from pathlib import Path
import time
import uuid
from zoneinfo import ZoneInfo

from sqlalchemy import (BigInteger, Boolean, Column, ForeignKey, Index, Integer, JSON, MetaData, String, Table,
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

provider_cooldown = Table("provider_cooldown", metadata,
    Column("provider", String(20), primary_key=True),
    Column("until", Integer, nullable=False))
google_minute_budget = Table("google_minute_budget", metadata,
    Column("minute", Integer, primary_key=True),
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


research_jobs = Table("research_jobs", metadata,
    Column("id", String(36), primary_key=True),
    Column("fingerprint", String(64), nullable=False),
    Column("active_key", String(64), unique=True),
    Column("spec", JSON, nullable=False),
    Column("status", String(20), nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("finished_at", Integer),
    Column("snapshot_id", String(36)),
    Column("error", String(500)))
Index("ix_research_queue",research_jobs.c.status,research_jobs.c.created_at)
Index("ix_research_cache",research_jobs.c.fingerprint,research_jobs.c.finished_at)


research_notes = Table("research_notes",metadata,
    Column("id",String(36),primary_key=True),Column("title",String(200),nullable=False),
    Column("hypothesis",String(2000),nullable=False),Column("evidence",JSON,nullable=False),
    Column("created_at",Integer,nullable=False))
external_evidence = Table("external_evidence",metadata,
    Column("id",String(36),primary_key=True),Column("source",String(30),nullable=False),
    Column("scope",String(200),nullable=False),Column("collected_at",Integer,nullable=False),
    Column("items",JSON,nullable=False))
Index("ix_external_scope",external_evidence.c.source,external_evidence.c.scope,external_evidence.c.collected_at)
bq_budget = Table("bigquery_budget",metadata,Column("month",String(7),primary_key=True),
    Column("reserved_bytes",BigInteger,nullable=False))


mcp_tokens = Table("mcp_tokens", metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(100), nullable=False),
    Column("prefix", String(16), nullable=False),
    Column("digest", String(64), nullable=False, unique=True),
    Column("created_at", Integer, nullable=False))


# Revocation archives metadata only; no revoked credential digest is retained.
# A separate table is additive for existing SQLite/PostgreSQL deployments.
revoked_mcp_tokens = Table("revoked_mcp_tokens", metadata,
    Column("id", String(36), primary_key=True),
    Column("name", String(100), nullable=False),
    Column("prefix", String(16), nullable=False),
    Column("created_at", Integer, nullable=False),
    Column("revoked_at", Integer, nullable=False))


activity_logs = Table("activity_logs", metadata,
    Column("id", String(36), primary_key=True),
    Column("created_at", BigInteger, nullable=False),
    Column("source", String(16), nullable=False),
    Column("operation", String(160), nullable=False),
    Column("actor_id", String(100), nullable=False),
    Column("actor_name", String(100), nullable=False),
    Column("correlation_id", String(36), nullable=False),
    Column("outcome", String(12), nullable=False),
    Column("duration_ms", Integer),
    Column("http_status", Integer),
    Column("details", JSON, nullable=False))
Index("ix_activity_time", activity_logs.c.created_at, activity_logs.c.id)
Index("ix_activity_source_time", activity_logs.c.source, activity_logs.c.created_at)
Index("ix_activity_actor_time", activity_logs.c.actor_id, activity_logs.c.created_at)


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

    def quota_limits(self):
        return {"search":max(0,min(100,self.settings.youtube_daily_search)),
                "list":max(0,min(10000,self.settings.youtube_daily_list)),
                "google":max(0,min(5000,self.settings.google_daily_requests))}

    def reserve(self, group):
        """Atomic shared reservation, before every outbound attempt (including retries)."""
        caps=self.quota_limits()
        if group not in caps:
            raise ValueError("Unknown provider quota group")
        now=int(time.time())
        day=datetime.fromtimestamp(now,ZoneInfo("America/Los_Angeles")).date().isoformat()
        cap=caps[group]
        provider="google" if group=="google" else "youtube"
        dialect_insert=sqlite_insert if self.engine.dialect.name=="sqlite" else pg_insert
        with self.engine.begin() as c:
            blocked=c.execute(select(provider_cooldown.c.until).where(
                provider_cooldown.c.provider.in_([provider,group]),
                provider_cooldown.c.until>now)).scalars().first()
            if blocked is not None:
                raise BudgetExhausted(f"{provider} upstream cooldown active until {datetime.fromtimestamp(blocked,ZoneInfo('UTC')).isoformat()}")
            c.execute(dialect_insert(quota).values(day=day,group=group,used=0)
                .on_conflict_do_nothing(index_elements=["day","group"]))
            if c.execute(update(quota).where(quota.c.day==day,quota.c.group==group,
                    quota.c.used<cap).values(used=quota.c.used+1)).rowcount!=1:
                raise BudgetExhausted(f"Local daily {group} budget exhausted (limit {cap})")
            if group=="google":
                minute=now//60
                minute_cap=max(1,min(60,self.settings.google_minute_requests))
                c.execute(dialect_insert(google_minute_budget).values(minute=minute,used=0)
                    .on_conflict_do_nothing(index_elements=["minute"]))
                if c.execute(update(google_minute_budget).where(google_minute_budget.c.minute==minute,
                        google_minute_budget.c.used<minute_cap).values(used=google_minute_budget.c.used+1)).rowcount!=1:
                    # The transaction also rolls back the daily reservation.
                    raise BudgetExhausted(f"Google Trends RSS local minute limit reached ({minute_cap}); retry next minute")

    def block_provider(self, group, seconds=None):
        """Persist upstream throttling across API, worker and local MCP processes."""
        now=int(time.time())
        if seconds is None:
            pacific=datetime.fromtimestamp(now,ZoneInfo("America/Los_Angeles"))
            reset=(pacific+timedelta(days=1)).replace(hour=0,minute=0,second=0,microsecond=0)
            until=int(reset.timestamp())
        else:
            until=now+max(1,min(86400,int(seconds)))
        dialect_insert=sqlite_insert if self.engine.dialect.name=="sqlite" else pg_insert
        with self.engine.begin() as c:
            c.execute(dialect_insert(provider_cooldown).values(provider=group,until=until)
                .on_conflict_do_nothing(index_elements=["provider"]))
            c.execute(update(provider_cooldown).where(provider_cooldown.c.provider==group,
                provider_cooldown.c.until<until).values(until=until))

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
            c.execute(delete(activity_logs).where(activity_logs.c.created_at<=int(time.time()*1000)-7*86400000))
            c.execute(delete(google_minute_budget).where(google_minute_budget.c.minute<int(time.time())//60-2))
            c.execute(delete(provider_cooldown).where(provider_cooldown.c.until<=int(time.time())))
            c.execute(delete(auth_sessions).where(auth_sessions.c.expires_at <= int(time.time())))
            c.execute(delete(worker_executions).where(
                worker_executions.c.started_at <= cutoff, worker_executions.c.status != "running"))
            c.execute(delete(research_jobs).where(research_jobs.c.created_at<=cutoff,research_jobs.c.status!="running"))
            c.execute(delete(external_evidence).where(external_evidence.c.collected_at<=cutoff))
            c.execute(delete(research_notes).where(research_notes.c.created_at<=cutoff))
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
                batches.c.collected_at > self.cutoff(),batches.c.kind!='research').order_by(*fields)).mappings()]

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
