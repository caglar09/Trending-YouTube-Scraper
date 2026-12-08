"""One user-facing global worker, with durable per-country queue entries."""
import time
from pydantic import BaseModel, Field
from fastapi import HTTPException
from sqlalchemy import select, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .storage import global_worker as group, region_catalog, worker_jobs as jobs, worker_executions as executions
from .presets import country_job_id
from .managed_worker import Schedule

class GlobalSpec(BaseModel):
    regions: list[str] = Field(default_factory=list,max_length=300)
    schedule: Schedule
    enabled: bool
    version: int = Field(ge=1)

def catalog(c):
    return [dict(x) for x in c.execute(select(region_catalog).order_by(region_catalog.c.code)).mappings()]

def child_ids(c):
    return {country_job_id(x) for x in c.execute(select(region_catalog.c.code)).scalars()}

def get_group(store):
    with store.engine.connect() as c:
        row=c.execute(select(group).where(group.c.id==1)).mappings().first()
        if row is None:
            return None
        regions=catalog(c)
        ids=[country_job_id(x["code"]) for x in regions]
        children={x["id"]:dict(x) for x in c.execute(select(jobs).where(jobs.c.id.in_(ids))).mappings()}
        # Latest execution per region, including errors, without loading full history.
        from sqlalchemy import func
        ranked=select(executions,func.row_number().over(partition_by=executions.c.worker_id,
            order_by=(executions.c.started_at.desc(),executions.c.id.desc())).label("rn")).where(
                executions.c.worker_id.in_(ids),executions.c.started_at>store.cutoff()).subquery()
        last={x["worker_id"]:dict(x) for x in c.execute(select(ranked).where(ranked.c.rn==1)).mappings()}
        selected=set(row["regions"])
        return {**dict(row),"countries":[{**x,"selected":x["code"] in selected,
            "worker_id":country_job_id(x["code"]),
            "enabled":bool(children.get(country_job_id(x["code"]),{}).get("enabled")),
            "queued":bool(children.get(country_job_id(x["code"]),{}).get("queued")),
            "running":bool(children.get(country_job_id(x["code"]),{}).get("active_run_id")),
            "next_run_at":children.get(country_job_id(x["code"]),{}).get("next_run_at"),
            "last_run":last.get(country_job_id(x["code"]))} for x in regions]}

def save_group(store,spec):
    now=int(time.time())
    ins=sqlite_insert if store.engine.dialect.name=="sqlite" else pg_insert
    wanted=set(spec.regions)
    if spec.enabled and not wanted:
        raise HTTPException(422,"Select at least one country")
    if spec.enabled and not store.settings.api_key:
        raise HTTPException(503,"YouTube API key is not configured")
    with store.engine.begin() as c:
        codes={x["code"] for x in catalog(c)}
        if not wanted<=codes:
            raise HTTPException(422,"Unknown country")
        # Optimistic version check also serializes edits and Run now.
        old=c.execute(select(group).where(group.c.id==1)).mappings().first()
        if old is None: raise HTTPException(404,"Global worker unavailable")
        if c.execute(update(group).where(group.c.id==1,group.c.version==spec.version).values(
            regions=sorted(wanted),schedule=spec.schedule.model_dump(),enabled=spec.enabled,
            version=spec.version+1)).rowcount!=1:
            raise HTTPException(409,"Configuration changed; reload before saving")
        schedule=spec.schedule.model_dump()
        next_run=spec.schedule.next_after(now)
        for code in sorted(codes):
            jid=country_job_id(code)
            enabled=spec.enabled and code in wanted
            row=c.execute(select(jobs).where(jobs.c.id==jid)).mappings().first()
            if row is None and code not in wanted:
                continue
            if row is None:
                c.execute(ins(jobs).values(id=jid,name="YouTube · "+code,
                    scope={"source":"youtube","region":code,"kind":"chart","category":"0","query":""},
                    schedule=schedule,enabled=enabled,archived=False,queued=False,
                    next_run_at=next_run if enabled else None,active_run_id=None,version=1,
                    created_at=now,updated_at=now).on_conflict_do_nothing(index_elements=["id"]))
            else:
                # Never cancel an active execution; disabling cancels pending work only.
                values={"enabled":enabled,"archived":False,"schedule":schedule,
                    "queued":row["queued"] if enabled else False,
                    "next_run_at":(row["next_run_at"] if row["enabled"] and row["schedule"]==schedule else next_run) if enabled else None,
                    "version":jobs.c.version+1,"updated_at":now}
                c.execute(update(jobs).where(jobs.c.id==jid).values(**values))
    return get_group(store)

def run_group(store,version):
    if not store.settings.api_key: raise HTTPException(503,"YouTube API key is not configured")
    with store.engine.begin() as c:
        # Serialize queue operations with configuration edits.
        if c.execute(update(group).where(group.c.id==1,group.c.version==version).values(
            version=group.c.version+1)).rowcount!=1:
            raise HTTPException(409,"Configuration changed; reload")
        row=c.execute(select(group).where(group.c.id==1)).mappings().one()
        if not row["regions"]: raise HTTPException(422,"Select countries first")
        ids=[country_job_id(x) for x in row["regions"]]
        count=c.execute(update(jobs).where(jobs.c.id.in_(ids),jobs.c.archived.is_(False),
            jobs.c.active_run_id.is_(None),jobs.c.queued.is_(False)).values(
                queued=True,version=jobs.c.version+1,updated_at=int(time.time()))).rowcount
    return {"queued":count}
