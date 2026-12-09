"""Provider-separated read models over retained snapshots. No paid services."""
from datetime import datetime
from collections import defaultdict
from typing import Literal
from uuid import uuid4
from zoneinfo import ZoneInfo
import time
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select, func, delete, insert
from sqlalchemy.exc import IntegrityError
from fastapi import HTTPException
from .storage import batches, observations, quota, watchlist, runs, provider_cooldown, google_minute_budget
from .presets import available_regions
from .export import Filters, query_records, search_key

Source = Literal["youtube","google_trends"]

def latest_by_region(store, source, region=None, count=1, category="0"):
    kind="chart" if source=="youtube" else "trending"
    stmt=select(batches,func.row_number().over(partition_by=batches.c.region,
        order_by=(batches.c.collected_at.desc(),batches.c.id.desc())).label("rn")).where(
        batches.c.source==source,batches.c.kind==kind,batches.c.category==category,
        batches.c.query=="",batches.c.collected_at>store.cutoff())
    if region: stmt=stmt.where(batches.c.region==region.upper())
    ranked=stmt.subquery()
    with store.engine.connect() as c:
        snapshots=[dict(x) for x in c.execute(select(ranked).where(ranked.c.rn<=count)
            .order_by(ranked.c.region,ranked.c.rn)).mappings()]
        ids=[x["id"] for x in snapshots]
        items=defaultdict(list)
        if ids:
            for row in c.execute(select(observations).where(observations.c.batch_id.in_(ids))
                .order_by(observations.c.batch_id,observations.c.position)).mappings():
                items[row["batch_id"]].append({**row["payload"],"provider_position":row["position"]})
    result=defaultdict(list)
    for snap in snapshots:
        result[snap["region"]].append({"id":snap["id"],"collected_at":snap["collected_at"],
            "scope":{k:snap[k] for k in ("source","region","kind","category","query")},
            "items":items[snap["id"]]})
    return dict(result)

def coverage(store, source):
    kind="chart" if source=="youtube" else "trending"
    with store.engine.connect() as c:
        rows=c.execute(select(batches.c.region,func.max(batches.c.collected_at).label("latest_at"))
            .where(batches.c.source==source,batches.c.kind==kind,batches.c.category=="0",
                batches.c.query=="",batches.c.collected_at>store.cutoff()).group_by(batches.c.region)).mappings()
        saved={r["region"]:r["latest_at"] for r in rows}
    now=int(time.time())
    return [{"region":code,"latest_at":saved.get(code),"fresh":bool(saved.get(code) and now-saved[code]<=86400)}
            for code in sorted(set(available_regions(store,source))|set(saved))]

def google_topics(store, region=None, limit=30, max_age_hours=48, new_only=False):
    """New in latest comparable RSS snapshot, not measured search growth."""
    groups=latest_by_region(store,"google_trends",region,count=2)
    cutoff=int(time.time())-max_age_hours*3600
    topics={}
    for code, snaps in groups.items():
        current=snaps[0]
        if current["collected_at"]<cutoff: continue
        prior=snaps[1] if len(snaps)>1 and snaps[1]["collected_at"]<current["collected_at"] and current["collected_at"]-snaps[1]["collected_at"]<=max_age_hours*3600 else None
        old={search_key(x["keyword"].strip()) for x in prior["items"]} if prior else set()
        seen=set()
        for item in current["items"]:
            key=search_key(item["keyword"].strip())
            if not key or key in seen: continue
            seen.add(key)
            topic=topics.setdefault(key,{"keyword":item["keyword"],"countries":[]})
            topic["countries"].append({"region":code,"approx_traffic":item.get("approx_traffic"),
                "published_at":item.get("published_at"),"collected_at":current["collected_at"],
                "snapshot_id":current["id"],"new":key not in old if prior else None,
                "previous_collected_at":prior["collected_at"] if prior else None})
    rows=sorted((x for x in topics.values() if not new_only or any(c['new'] is True for c in x['countries'])),key=lambda x:(-len(x["countries"]),x["keyword"].casefold()))
    return {"items":rows[:limit],"max_age_hours":max_age_hours,
        "countries_with_recent_data":sum(1 for snaps in groups.values() if snaps[0]["collected_at"]>=cutoff),
        "definition":"Exact normalized RSS keyword matches across recent country snapshots. New means absent from the immediately preceding snapshot, not a measured growth rate. Null means no comparable baseline."}

def country_detail(store, region, limit=30, category="0"):
    out={}
    for source in ("google_trends","youtube"):
        group=latest_by_region(store,source,region,category=category if source=="youtube" else "0")
        snap=next(iter(group.values()),[None])[0]
        out[source]={**snap,"items":snap["items"][:limit]} if snap else None
    return {"region":region.upper(),**out,"derived_approved":store.settings.derived_approved}

def channel_history(store, region, channel_id, limit=50, offset=0):
    # Original observations only, not a derived cross-channel ranking or growth score.
    return query_records(store,Filters(source="youtube",region=region,channel_id=channel_id),limit,offset)

def api_usage(store):
    day=datetime.now(ZoneInfo("America/Los_Angeles")).date().isoformat()
    now=int(time.time())
    limits=store.quota_limits()
    with store.engine.connect() as c:
        used={x["group"]:x["used"] for x in c.execute(select(quota).where(quota.c.day==day)).mappings()}
        cooldowns={x["provider"]:x["until"] for x in c.execute(select(provider_cooldown).where(provider_cooldown.c.until>now)).mappings()}
        minute_used=c.execute(select(google_minute_budget.c.used).where(google_minute_budget.c.minute==now//60)).scalar() or 0
        recent=[dict(x) for x in c.execute(select(runs).where(runs.c.started_at>store.cutoff())
            .order_by(runs.c.started_at.desc()).limit(10)).mappings()]
    return {"day":day,"timezone":"America/Los_Angeles",
        "buckets":[{"name":group,"used":used.get(group,0),"limit":cap,
                    "blocked_until":max(cooldowns.get(group,0),cooldowns.get("youtube" if group!="google" else "google",0)) or None}
                   for group,cap in limits.items()],
        "google_minute":{"used":minute_used,"limit":max(1,min(60,store.settings.google_minute_requests))},
        "per_collection":{"search":store.settings.max_search_requests,"list":store.settings.max_list_requests,"pages":store.settings.max_pages},
        "recent_runs":recent,
        "note":"Local reservations include retries; not Google Cloud project-wide quota. Google RSS limits are protective local ceilings, not official provider quotas."}

class WatchSpec(BaseModel):
    source: Source
    region: str=Field(pattern="^[A-Za-z]{2}$")
    target: str=Field(min_length=1,max_length=200)
    label: str=Field(min_length=1,max_length=150)

    @field_validator("region")
    @classmethod
    def upper(cls,v): return v.upper()

    @field_validator("target","label")
    @classmethod
    def trim(cls,v):
        v=v.strip()
        if not v: raise ValueError("Cannot be empty")
        return v

    @model_validator(mode="after")
    def valid_channel(self):
        if self.source=="youtube" and not (self.target.startswith("UC") and len(self.target)==24 and all(c.isascii() and (c.isalnum() or c in "_-") for c in self.target)):
            raise ValueError("Use a YouTube channel ID (UC...)")
        return self

def list_watchlist(store):
    with store.engine.connect() as c:
        return [dict(x) for x in c.execute(select(watchlist).order_by(watchlist.c.created_at.desc(),watchlist.c.id)).mappings()]

def add_watch(store,spec):
    data={"id":str(uuid4()),**spec.model_dump(),"created_at":int(time.time())}
    if spec.region not in available_regions(store,spec.source):
        raise HTTPException(422,"Choose a supported region")
    if spec.source=="google_trends": data["target"]=search_key(spec.target)
    try:
        with store.engine.begin() as c:
            c.execute(insert(watchlist).values(**data))
    except IntegrityError:
        raise HTTPException(409,"Already on watchlist") from None
    return data

def remove_watch(store,item_id):
    with store.engine.begin() as c:
        if not c.execute(delete(watchlist).where(watchlist.c.id==item_id)).rowcount:
            raise HTTPException(404,"Watchlist item not found")
    return {"deleted":True}

def overview(store,region="TR"):
    return {"country":country_detail(store,region,limit=8),
            "coverage":{"google_trends":coverage(store,"google_trends"),"youtube":coverage(store,"youtube")},
            "google_topics":google_topics(store,limit=12)}
