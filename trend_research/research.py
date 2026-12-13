"""Persistent advanced search queue. All provider HTTP calls use the existing shared quota."""
from dataclasses import replace
from hashlib import sha256
import json
import time
from typing import Literal
from uuid import uuid4
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import select, update, insert, func
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException
from .storage import research_jobs, batches
from .activity import worker_activity,record
from .providers import YouTube, ProviderError, BudgetExhausted
from .presets import available_regions

class ResearchSpec(BaseModel):
    region: str=Field("TR",pattern="^[A-Za-z]{2}$")
    query: str=Field(min_length=1,max_length=200)
    category: str=Field("0",pattern="^[0-9]{1,4}$")
    language: str|None=Field(None,pattern="^[A-Za-z]{2,3}(-[A-Za-z]{2})?$")
    days: int=Field(7,ge=1,le=30)
    order: Literal["viewCount","date","relevance"]="relevance"
    duration: Literal["any","short","medium","long"]="any"

    @field_validator("region")
    @classmethod
    def upper(cls,v): return v.upper()

    @field_validator("query")
    @classmethod
    def trim(cls,v):
        v=v.strip()
        if not v: raise ValueError("Query must not be blank")
        return v

    def fingerprint(self):
        return sha256(json.dumps(self.model_dump(),sort_keys=True,ensure_ascii=False,separators=(",",":")).encode()).hexdigest()

def get_job(store,job_id):
    with store.engine.connect() as c:
        row=c.execute(select(research_jobs).where(research_jobs.c.id==job_id,research_jobs.c.created_at>store.cutoff())).mappings().first()
    if not row: raise HTTPException(404,"Research job not found or expired")
    out=dict(row)
    out.pop("active_key",None)
    out["snapshot"]=store.snapshot_detail(out["snapshot_id"]) if out["snapshot_id"] else None
    return out

def list_jobs(store,limit=30):
    with store.engine.connect() as c:
        rows=c.execute(select(research_jobs).where(research_jobs.c.created_at>store.cutoff()).order_by(research_jobs.c.created_at.desc(),research_jobs.c.id).limit(limit)).mappings()
        return [{k:v for k,v in dict(row).items() if k!="active_key"} for row in rows]

def enqueue(store,spec,cache_minutes=60):
    if spec.region not in available_regions(store,"youtube"):
        raise HTTPException(422,"Unsupported YouTube region")
    fp=spec.fingerprint()
    now=int(time.time())
    def find_existing(c):
        active=c.execute(select(research_jobs.c.id).where(research_jobs.c.active_key==fp)).scalar()
        if active: return active,"queued_or_running"
        if cache_minutes:
            cached=c.execute(select(research_jobs.c.id).join(batches,batches.c.id==research_jobs.c.snapshot_id)
                .where(research_jobs.c.fingerprint==fp,research_jobs.c.status=="success",
                    batches.c.collected_at>=max(now-cache_minutes*60,store.cutoff()+1),
                    research_jobs.c.created_at>store.cutoff()).order_by(batches.c.collected_at.desc()).limit(1)).scalar()
            if cached: return cached,"cache"
        return None,None
    with store.engine.connect() as c: existing,reason=find_existing(c)
    if existing: return {"job":get_job(store,existing),"disposition":reason}
    if not store.settings.api_key: raise HTTPException(503,"YouTube API key not configured")
    new_id=str(uuid4())
    try:
        with store.engine.begin() as c:
            # Limit outstanding work; provider reservations still enforce actual outbound quota.
            pending=c.execute(select(func.count()).select_from(research_jobs).where(research_jobs.c.active_key.is_not(None))).scalar()
            if pending>=100: raise HTTPException(429,"Research queue is full")
            c.execute(insert(research_jobs).values(id=new_id,fingerprint=fp,active_key=fp,spec=spec.model_dump(),status="queued",created_at=now))
    except IntegrityError:
        with store.engine.connect() as c: existing,reason=find_existing(c)
        if existing: return {"job":get_job(store,existing),"disposition":reason}
        raise
    return {"job":get_job(store,new_id),"disposition":"queued"}

def recover_research(store):
    with store.engine.begin() as c:
        c.execute(update(research_jobs).where(research_jobs.c.status=="running").values(status="failed",active_key=None,finished_at=int(time.time()),error="Runner interrupted; submit again if needed"))

def run_next(store):
    """Called only from the existing singleton managed runner; one bounded search page."""
    with store.engine.begin() as c:
        row=c.execute(select(research_jobs).where(research_jobs.c.status=="queued",research_jobs.c.created_at>store.cutoff())
            .order_by(research_jobs.c.created_at,research_jobs.c.id).limit(1)).mappings().first()
        if row is None: return False
        job=dict(row)
        if c.execute(update(research_jobs).where(research_jobs.c.id==job["id"],research_jobs.c.status=="queued").values(status="running")).rowcount!=1:
            return False
    with worker_activity(store,'research',job['id'],details={'spec':job['spec'],'job_id':job['id']}) as start:
        return _run_claimed(store,job,start)


def _run_claimed(store,job,start):
    spec=ResearchSpec.model_validate(job["spec"])
    client=None
    run_id=store.start()
    snapshot_id=None
    status,error="failed",None
    try:
        client=YouTube(replace(store.settings,max_pages=1),reserve=store.reserve,block=store.block_provider)
        rows=client.search(spec.region,spec.query,spec.category,days=spec.days,order=spec.order,language=spec.language,duration=spec.duration)
        snapshot_id=str(uuid4())
        store.save(run_id,"youtube",spec.region,"research",spec.category,spec.query,rows,batch_id=snapshot_id)
        status="success"
    except Exception as exc:
        error=(str(exc) if isinstance(exc,ProviderError) else type(exc).__name__)[:500]
        snapshot_id=None
    finally:
        try:
            store.finish(run_id,status,[{"error":error}] if error else [],dict(client.calls) if client else {})
        finally:
            if client: client.close()
            with store.engine.begin() as c:
                c.execute(update(research_jobs).where(research_jobs.c.id==job["id"]).values(
                    status=status,finished_at=int(time.time()),snapshot_id=snapshot_id,error=error,active_key=None))
    record('worker','research','success' if status=='success' else 'blocked' if any(word in (error or '').lower() for word in ('quota','budget','cooldown','rate limit')) else 'error',start=start,details={'phase':'finished','spec':job['spec'],'job_id':job['id'],'run_id':run_id,'snapshot_id':snapshot_id,'request_counts':dict(client.calls) if client else {},**({'reason':'quota' if 'budget' in (error or '').lower() or 'quota' in (error or '').lower() else 'provider'} if error else {})})
    return True
