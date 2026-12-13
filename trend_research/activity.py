"""Bounded, structured audit events. Never store raw HTTP bodies, headers, or responses."""
from contextlib import contextmanager
from contextvars import ContextVar
from functools import wraps
import inspect
import logging
import re
import time
from uuid import uuid4
from sqlalchemy import insert, delete, select, or_, and_
from .storage import activity_logs

RETENTION_MS=7*86400000
context=ContextVar("activity_context",default=None)
log=logging.getLogger(__name__)
def now_ms(): return int(time.time()*1000)
def elapsed(start): return min(2147483647,max(0,int((time.monotonic()-start)*1000)))
def label(value):
    # Labels are user-assigned identifiers, not credentials. Redact common secret forms.
    text=str(value or "")[:100]
    if re.search(r"(?i)bearer\s|trm_[\w-]{10,}|AIza[\w-]{10,}|sk-[\w-]{10,}|https?://|[\w.+-]+@[\w.-]+\.[a-z]{2,}",text):
        return "[redacted]"
    return text

# Strict metadata allowlist: free-text queries, notes, credentials and arbitrary
# nested content are never stored. Query lengths show whether text was supplied.
ENUMS={
 "source":{"youtube","google_trends","google_bigquery"},"kind":{"chart","keyword","trending","research","comments","uploads","top","rising"},
 "order":{"viewCount","date","relevance"},"duration":{"any","short","medium","long"},
 "sort":{"velocity","engagement"},"trigger":{"manual","scheduled"},"status":{"queued","running","success","failed","active","revoked","all"},
 "reason":{"quota","provider","validation","error","lease_lost","network","denied"},
 "method":{"GET","POST","DELETE","PUT","PATCH","HEAD","OPTIONS"},
 "disposition":{"cache","queued","queued_or_running"},
 "phase":{"started","finished","recovered","online","offline"},
 "rpc_method":{"initialize","notifications/initialized","notifications/cancelled","ping","tools/list","tools/call","resources/list","resources/templates/list","resources/read","prompts/list","prompts/get","completion/complete","logging/setLevel"},
 "provider":{"youtube","google_trends","google_bigquery"},
 "endpoint":{"search","videos","channels","i18nRegions","commentThreads","playlistItems","rss","bigquery"},
 "region":None,"geo":None,"regionCode":None,"language":None,"relevanceLanguage":None,
 "category":None,"videoCategoryId":None,"videoDuration":{"any","short","medium","long"},
}
IDS={"id","job_id","run_id","snapshot_id","worker_id","token_id","batch_id","channel_id","video_id","target","channelId","videoId"}
NUMBERS={"limit","offset","days","max_age_hours","cache_minutes","from_ts","to_ts","item_count","attempt","search","list","google","count","maxResults","bytes","status_code"}
BOOLS={"live","new_only","enabled","manual","isError","has_page_token","has_query","has_text"}
NESTED={"scope","spec","filters","request_counts"}
TEXT_FIELDS={"query","keyword","text","q","hypothesis","title"}
def safe_details(value,depth=0):
    if hasattr(value,"model_dump"): value=value.model_dump()
    if not isinstance(value,dict) or depth>2:return {}
    out={}
    for k,v in value.items():
        if k in TEXT_FIELDS and isinstance(v,str):
            out[k+"_length"]=len(v)
        elif k=="rpc_tool" and isinstance(v,str) and re.fullmatch(r"[a-z_]{1,80}",v):out[k]=v
        elif k in NESTED:
            out[k]=safe_details(v,depth+1)
        elif k in BOOLS and isinstance(v,bool):out[k]=v
        elif k in NUMBERS and type(v) is int and 0<=v<=10**15:out[k]=v
        elif k in IDS and isinstance(v,str) and re.fullmatch(r"(?:[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}|UC[A-Za-z0-9_-]{22}|[A-Za-z0-9_-]{11})",v):out[k]=v
        elif k in ENUMS and isinstance(v,str):
            allowed=ENUMS[k]
            if allowed is not None and v in allowed:out[k]=v
            elif allowed is None and re.fullmatch(r"[A-Za-z]{2,3}(?:-[A-Za-z]{2})?" if k in {"language","relevanceLanguage"} else r"[0-9]{1,4}" if k in {"category","videoCategoryId"} else r"[A-Za-z]{2}",v):out[k]=v
    return out

def prune_activity(store):
    with store.engine.begin() as c:
        c.execute(delete(activity_logs).where(activity_logs.c.created_at<=now_ms()-RETENTION_MS))

@contextmanager
def activity_scope(store,actor_id,actor_name,correlation_id=None):
    current={"store":store,"actor_id":label(actor_id),"actor_name":label(actor_name),"correlation_id":correlation_id or str(uuid4())}
    token=context.set(current)
    try:yield current
    finally:context.reset(token)

def record(source,operation,outcome,*,details=None,start=None,http_status=None):
    ctx=context.get()
    if ctx is None:return
    try:
        with ctx["store"].engine.begin() as c:
            c.execute(insert(activity_logs).values(id=str(uuid4()),created_at=now_ms(),
                source=source,operation=operation[:160],actor_id=ctx["actor_id"],actor_name=ctx["actor_name"],
                correlation_id=ctx["correlation_id"],outcome=outcome,duration_ms=elapsed(start) if start is not None else None,
                http_status=http_status,details=safe_details(details or {})))
    except Exception:
        # Observability must not change a provider result or leak request details.
        log.warning("Activity log persistence failed")

def classify(exc):
    from .providers import BudgetExhausted,ProviderError
    if isinstance(exc,BudgetExhausted):return "blocked","quota"
    status=getattr(exc,"status_code",None)
    if status in (401,403,429):return "blocked","denied" if status!=429 else "quota"
    if isinstance(exc,ProviderError):return "error","provider"
    if isinstance(exc,ValueError):return "error","validation"
    return "error","error"

@contextmanager
def worker_activity(store,name,worker_id=None,run_id=None,details=None):
    with activity_scope(store,worker_id or "worker",name,run_id):
        start=time.monotonic()
        record("worker",name if name in {"region_sync","channel_tracking","research","runner"} else "collection","info",details={**(details or {}),"phase":"started","worker_id":worker_id,"run_id":run_id})
        try:yield start
        except Exception as exc:
            outcome,reason=classify(exc)
            record("worker",name if name in {"region_sync","channel_tracking","research","runner"} else "collection",outcome,start=start,details={**(details or {}),"phase":"finished","reason":reason,"worker_id":worker_id,"run_id":run_id})
            raise

def audited_tool(store,remote,fn):
    @wraps(fn)
    def invoke(*args,**kwargs):
        def run():
            start=time.monotonic()
            bound=inspect.signature(fn).bind(*args,**kwargs)
            bound.apply_defaults()
            details=dict(bound.arguments)
            context.get()["tool_name"]=fn.__name__
            try:
                result=fn(*args,**kwargs)
                if isinstance(result,dict):
                    if isinstance(result.get("items"),list):details["item_count"]=len(result["items"])
                    if isinstance(result.get("job"),dict):details["job_id"]=result["job"].get("id")
                    if "disposition" in result:details["disposition"]=result["disposition"]
                    if isinstance(result.get("id"),str):details["id"]=result["id"]
                elif isinstance(result,list):details["item_count"]=len(result)
                context.get()["tool_outcome"]="success"
                record("mcp",fn.__name__,"success",start=start,details=details)
                return result
            except Exception as exc:
                outcome,reason=classify(exc)
                # Existing live tools convert provider HTTP errors to safe ValueErrors.
                if isinstance(exc,ValueError) and any(word in str(exc).lower() for word in ("budget exhausted","quota exhausted","cooldown","rate limit","live collection disabled")):
                    outcome,reason="blocked","quota" if "disabled" not in str(exc).lower() else "denied"
                context.get()["tool_outcome"]=outcome
                record("mcp",fn.__name__,outcome,start=start,details={**details,"reason":reason})
                raise
        if context.get() is not None:return run()
        with activity_scope(store,"remote-unattributed" if remote else "local-stdio","Remote MCP" if remote else "Local MCP"):
            return run()
    return invoke

def list_activity(store,*,days=7,source=None,outcome=None,actor_id=None,correlation_id=None,text=None,limit=50,before=None):
    conditions=[activity_logs.c.created_at>now_ms()-days*86400000]
    for field,value in (("source",source),("outcome",outcome),("actor_id",actor_id),("correlation_id",correlation_id)):
        if value:conditions.append(activity_logs.c[field]==value)
    if text:
        conditions.append(or_(activity_logs.c.operation.icontains(text,autoescape=True),activity_logs.c.actor_name.icontains(text,autoescape=True)))
    if before:
        stamp,ident=before.split(":",1)
        conditions.append(or_(activity_logs.c.created_at<int(stamp),and_(activity_logs.c.created_at==int(stamp),activity_logs.c.id<ident)))
    with store.engine.connect() as c:
        rows=[dict(x) for x in c.execute(select(activity_logs).where(*conditions).order_by(activity_logs.c.created_at.desc(),activity_logs.c.id.desc()).limit(limit+1)).mappings()]
    items=rows[:limit]
    return {"items":items,"next_cursor":str(items[-1]["created_at"])+":"+items[-1]["id"] if len(rows)>limit else None,"retention_days":7}
