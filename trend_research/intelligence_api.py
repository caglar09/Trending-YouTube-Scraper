from typing import Literal
from uuid import UUID
from fastapi import APIRouter, Query, Request
from .intelligence import overview, country_detail, google_topics, channel_history, api_usage, list_watchlist, add_watch, remove_watch, WatchSpec
from .export import Filters, query_records

router=APIRouter(prefix="/v1/intelligence",tags=["intelligence"])

@router.get("/overview")
def global_overview(request: Request, region: str=Query("TR",pattern="^[A-Za-z]{2}$")):
    return overview(request.app.state.store,region)

@router.get("/country")
def country(request: Request, region: str=Query("TR",pattern="^[A-Za-z]{2}$"),category: str=Query("0",pattern="^[0-9]{1,4}$"),limit: int=Query(50,ge=1,le=100)):
    return country_detail(request.app.state.store,region,limit,category)

@router.get("/topics")
def topics(request: Request,region: str|None=Query(None,pattern="^[A-Za-z]{2}$"),limit: int=Query(50,ge=1,le=200),max_age_hours: int=Query(48,ge=1,le=168),new_only: bool=False):
    return google_topics(request.app.state.store,region,limit,max_age_hours,new_only)

@router.get("/channel")
def channel(request: Request,region: str=Query("TR",pattern="^[A-Za-z]{2}$"),channel_id: str=Query(min_length=1,max_length=100),limit: int=Query(50,ge=1,le=100),offset: int=Query(0,ge=0,le=1000000)):
    return channel_history(request.app.state.store,region,channel_id,limit,offset)

@router.get("/research")
def research(request: Request,source: Literal["youtube","google_trends"],region: str=Query(pattern="^[A-Za-z]{2}$"),text: str=Query(min_length=1,max_length=200),days: int=Query(7,ge=1,le=29),offset: int=Query(0,ge=0,le=1000000)):
    import time
    return query_records(request.app.state.store,Filters(source=source,region=region,text=text,from_ts=int(time.time())-days*86400),50,offset)

@router.get("/usage")
def usage(request: Request):
    return api_usage(request.app.state.store)

@router.get("/watchlist")
def watches(request: Request):
    return list_watchlist(request.app.state.store)

@router.post("/watchlist",status_code=201)
def watch(request: Request,spec:WatchSpec):
    return add_watch(request.app.state.store,spec)

@router.delete("/watchlist/{item_id}")
def unwatch(request:Request,item_id:UUID):
    return remove_watch(request.app.state.store,str(item_id))
