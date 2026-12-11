from datetime import date,timedelta
from typing import Literal
from uuid import UUID
from fastapi import APIRouter,Request,Query,HTTPException
from pydantic import BaseModel,Field
from .research import ResearchSpec,enqueue,get_job,list_jobs
from .research_evidence import discovery,channel_catalog,channel_samples,fetch_youtube_evidence,NoteSpec,save_note,notes
from .bigquery_trends import bigquery_topics

router=APIRouter(prefix="/v1/research",tags=["research"])
class Submit(BaseModel):
    spec:ResearchSpec
    cache_minutes:int=Field(60,ge=0,le=1440)
class EvidenceRequest(BaseModel):
    kind:Literal["comments","uploads"]
    target:str=Field(max_length=24)

def validate_target(kind,target):
    import re
    pattern=r"[A-Za-z0-9_-]{11}" if kind=="comments" else r"UC[A-Za-z0-9_-]{22}"
    if not re.fullmatch(pattern,target):raise HTTPException(422,"Invalid YouTube ID")

class BigQueryRequest(BaseModel):
    region:str=Field("TR",pattern="^[A-Za-z]{2}$")
    kind:Literal["top","rising"]="rising"
    refresh_date:date=Field(default_factory=lambda:date.today()-timedelta(days=1))

@router.get("/daily")
def daily(request:Request,region:str=Query("TR",pattern="^[A-Za-z]{2}$")):
    store=request.app.state.store
    return {**discovery(store,region.upper()),"bigquery_enabled":bool(store.settings.bigquery_project),"channel_tracking_enabled":store.settings.channel_tracking_enabled}
@router.get("/jobs")
def jobs(request:Request,limit:int=Query(30,ge=1,le=100)):
    return list_jobs(request.app.state.store,limit)
@router.post("/jobs")
def submit(request:Request,body:Submit):
    return enqueue(request.app.state.store,body.spec,body.cache_minutes)
@router.get("/jobs/{job_id}")
def job(request:Request,job_id:UUID):
    return get_job(request.app.state.store,str(job_id))
@router.get("/channels")
def channels(request:Request,region:str|None=Query(None,pattern="^[A-Za-z]{2}$"),limit:int=Query(100,ge=1,le=500)):
    return channel_catalog(request.app.state.store,region.upper() if region else None,limit)
@router.get("/channels/{channel_id}/samples")
def samples(request:Request,channel_id:str):
    validate_target("uploads",channel_id)
    return channel_samples(request.app.state.store,channel_id)
@router.get("/evidence")
def stored(request:Request,kind:Literal["comments","uploads"],target:str):
    validate_target(kind,target)
    return fetch_youtube_evidence(request.app.state.store,kind,target)
@router.post("/evidence")
def live(request:Request,body:EvidenceRequest):
    validate_target(body.kind,body.target)
    return fetch_youtube_evidence(request.app.state.store,body.kind,body.target,True)
@router.get("/bigquery")
def bq_saved(request:Request,region:str=Query("TR",pattern="^[A-Za-z]{2}$"),kind:Literal["top","rising"]="rising",refresh_date:date=Query()):
    return bigquery_topics(request.app.state.store,region.upper(),kind,refresh_date)
@router.post("/bigquery")
def bq_live(request:Request,body:BigQueryRequest):
    return bigquery_topics(request.app.state.store,body.region.upper(),body.kind,body.refresh_date,True)
@router.get("/reports")
def reports(request:Request):
    return notes(request.app.state.store)
@router.post("/reports",status_code=201)
def report(request:Request,body:NoteSpec):
    return save_note(request.app.state.store,body)
