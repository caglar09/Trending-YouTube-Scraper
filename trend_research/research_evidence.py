"""Original provider evidence, user-authored hypotheses and optional channel polling."""
import time
from uuid import uuid4
from typing import Literal
from pydantic import BaseModel,Field
from sqlalchemy import select,insert,delete,func
from fastapi import HTTPException
from .storage import external_evidence,research_notes,batches,observations
from .providers import YouTube,ProviderError,BudgetExhausted,channel_record
from .intelligence import google_topics,country_detail
from .export import search_key

SEEDS={"technology":["local AI","automation tools","open source software"],"education":["language learning","study methods","learning tools"],"home":["small space organization","home maintenance","energy saving"],"creators":["video editing","content workflow","audio recording"]}
def discovery(store,region):
    return {"region":region,"google_topics":google_topics(store,region,limit=25),
        "youtube_chart":country_detail(store,region,limit=15)["youtube"],
        "seed_keywords":SEEDS,"note":"Seed keywords are editorial hypotheses, not measured demand. Provider data is separate."}

def evidence(store,source,scope,max_age=None):
    with store.engine.connect() as c:
        stmt=select(external_evidence).where(external_evidence.c.source==source,
            external_evidence.c.scope==scope,external_evidence.c.collected_at>store.cutoff())
        if max_age is not None:stmt=stmt.where(external_evidence.c.collected_at>=int(time.time())-max_age)
        row=c.execute(stmt.order_by(external_evidence.c.collected_at.desc(),external_evidence.c.id.desc()).limit(1)).mappings().first()
        return dict(row) if row else None

def save_evidence(store,source,scope,items):
    row={"id":str(uuid4()),"source":source,"scope":scope,"collected_at":int(time.time()),"items":items}
    with store.engine.begin() as c:c.execute(insert(external_evidence).values(**row))
    return row

def fetch_youtube_evidence(store,kind,target,live=False):
    source={"comments":"youtube_comments","uploads":"youtube_uploads"}[kind]
    cached=evidence(store,source,target,3600 if live else None)
    if cached or not live:return cached
    client=YouTube(store.settings,reserve=store.reserve,block=store.block_provider)
    try:
        rows=client.comments(target) if kind=="comments" else client.uploads(target)
        return save_evidence(store,source,target,rows)
    except ProviderError as exc:
        raise HTTPException(429 if isinstance(exc,BudgetExhausted) else 502,str(exc)) from None
    finally:client.close()

def channel_catalog(store,region=None,limit=100):
    # Latest original channel record per channel ID in retained video snapshots.
    cid=observations.c.payload["channel_id"].as_string()
    stmt=select(cid.label("channel_id"),observations.c.payload,batches.c.collected_at,
        func.row_number().over(partition_by=cid,order_by=(batches.c.collected_at.desc(),batches.c.id.desc(),observations.c.position)).label("rn")
        ).join(batches,observations.c.batch_id==batches.c.id).where(batches.c.source=="youtube",
            batches.c.collected_at>store.cutoff(),cid.is_not(None))
    if region:stmt=stmt.where(batches.c.region==region)
    q=stmt.subquery()
    with store.engine.connect() as c:
        rows=c.execute(select(q).where(q.c.rn==1).order_by(q.c.collected_at.desc(),q.c.channel_id).limit(limit)).mappings()
        return [{"channel_id":x["channel_id"],"channel":x["payload"].get("channel"),"title":x["payload"].get("channel_title"),"collected_at":x["collected_at"]} for x in rows]

def track_channels(store):
    ids=[x["channel_id"] for x in channel_catalog(store,limit=store.settings.channel_tracking_limit)]
    client=YouTube(store.settings,reserve=store.reserve,block=store.block_provider)
    try:
        for chunk in client.chunks(ids):
            for item in client.get("channels",part="snippet,statistics",id=",".join(chunk))["items"]:
                save_evidence(store,"youtube_channel",item["id"],[channel_record(item)])
    finally:client.close()

def channel_samples(store,channel_id,limit=100):
    with store.engine.connect() as c:
        return [dict(x) for x in c.execute(select(external_evidence).where(external_evidence.c.source=="youtube_channel",
            external_evidence.c.scope==channel_id,external_evidence.c.collected_at>store.cutoff())
            .order_by(external_evidence.c.collected_at.desc()).limit(limit)).mappings()]

class NoteSpec(BaseModel):
    title:str=Field(min_length=1,max_length=200)
    hypothesis:str=Field(min_length=1,max_length=2000)
    evidence:list[str]=Field(default_factory=list,max_length=10)

def save_note(store,spec):
    for ref in spec.evidence:
        if not store.snapshot_detail(ref):
            with store.engine.connect() as c:
                if not c.execute(select(external_evidence.c.id).where(external_evidence.c.id==ref,
                    external_evidence.c.collected_at>store.cutoff())).scalar():
                    raise HTTPException(422,"Evidence missing or expired")
    row={"id":str(uuid4()),**spec.model_dump(),"created_at":int(time.time())}
    with store.engine.begin() as c:c.execute(insert(research_notes).values(**row))
    return row

def notes(store,limit=50):
    with store.engine.connect() as c:return [dict(x) for x in c.execute(select(research_notes).where(research_notes.c.created_at>store.cutoff()).order_by(research_notes.c.created_at.desc()).limit(limit)).mappings()]
