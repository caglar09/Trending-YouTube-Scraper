from dataclasses import replace
from unittest.mock import Mock
import time
from uuid import uuid4
from fastapi.testclient import TestClient
from sqlalchemy import insert,select
from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.storage import Store,activity_logs
from trend_research.activity import activity_scope,record,list_activity,prune_activity,RETENTION_MS,now_ms
from trend_research.managed_worker import JobStore,JobSpec,execute_job

CSRF={"X-Requested-With":"TrendObservatory"}
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path/'activity.db'}",auth_password="integration-password",api_key="fake",countries=("TR",),mcp_live_enabled=True)
def login(c):
    assert c.post("/v1/auth/login",headers=CSRF,json={"username":"admin","password":"integration-password"}).status_code==200
def mcp(c,secret,name,args):
    return c.post("/mcp/",headers={"Authorization":"Bearer "+secret,"Accept":"application/json, text/event-stream"},json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":name,"arguments":args}})
def test_mcp_actor_provider_correlation_and_revocation(tmp_path,monkeypatch):
    http=Mock()
    http.get.return_value=Mock(status_code=200,content=b'<rss><channel><item><title>Fixture</title></item></channel></rss>')
    monkeypatch.setattr("trend_research.providers.requests.Session",lambda:http)
    with TestClient(create_app(settings(tmp_path))) as c:
        assert c.get("/v1/logs").status_code==401
        login(c)
        token=c.post("/v1/mcp/tokens",headers=CSRF,json={"name":"Codex research"}).json()
        secret=token["token"]
        res=mcp(c,secret,"fetch_live_trends",{"scope":{"source":"google_trends","region":"TR","kind":"trending"}})
        assert res.status_code==200 and not res.json()["result"].get("isError"),res.text
        res=mcp(c,secret,"get_snapshot",{"snapshot_id":str(uuid4())})
        assert res.json()["result"]["isError"]
        result=c.get("/v1/logs",params={"actor_id":token["id"]}).json()["items"]
        tool=next(x for x in result if x["operation"]=="fetch_live_trends")
        assert tool["actor_name"]=="Codex research" and tool["outcome"]=="success"
        assert tool["details"]["scope"]["region"]=="TR"
        provider=next(x for x in result if x["source"]=="provider")
        assert provider["correlation_id"]==tool["correlation_id"] and provider["http_status"]==200
        assert any(x["operation"]=="get_snapshot" and x["outcome"]=="error" for x in result)
        assert any(x["operation"]=="POST /mcp" and x["http_status"]==200 and x["details"]["rpc_method"]=="tools/call" for x in result)
        assert any(x["operation"]=="POST /mcp" and x["outcome"]=="error" and x["details"]["rpc_tool"]=="get_snapshot" for x in result)
        assert secret not in str(result)
        assert c.post("/v1/mcp/tokens/"+token["id"]+"/revoke",headers=CSRF).status_code==200
        assert c.delete("/v1/mcp/tokens/"+token["id"],headers=CSRF).status_code==200
        assert mcp(c,secret,"list_scopes",{}).status_code==401
        assert c.get("/v1/logs",params={"actor_id":token["id"]}).json()["items"]
        assert any(x["http_status"]==401 and x["actor_id"]=="anonymous" for x in c.get("/v1/logs",params={"source":"mcp","outcome":"blocked"}).json()["items"])
        assert c.get("/v1/logs?days=8").status_code==422

def test_worker_and_provider_events(tmp_path,monkeypatch):
    store=Store(settings(tmp_path))
    try:
        manager=JobStore(store)
        job=manager.create(JobSpec(name="Daily TR",scope={"source":"google_trends","region":"TR","kind":"trending"},schedule={"mode":"interval","interval_minutes":30}))
        manager.change(job["id"],"run")
        assert manager.acquire("test")
        claimed=manager.claim("test")
        http=Mock()
        http.get.return_value=Mock(status_code=200,content=b'<rss><channel><item><title>Fixture</title></item></channel></rss>')
        monkeypatch.setattr("trend_research.providers.requests.Session",lambda:http)
        execute_job(manager,"test",claimed)
        rows=list_activity(store,actor_id=job["id"])["items"]
        assert any(x["source"]=="worker" and x["outcome"]=="success" and x["details"]["trigger"]=="manual" for x in rows)
        assert any(x["source"]=="provider" and x["correlation_id"]==claimed["run_id"] for x in rows)
    finally:store.close()

def test_retention_filters_pagination_and_redaction(tmp_path):
    store=Store(settings(tmp_path))
    try:
        with activity_scope(store,"local","Local"):
            for n in range(3):
                record("mcp","search_trends","success",details={"filters":{"region":"TR","text":"PRIVATE QUERY"},"Authorization":"SECRET","password":"SECRET","key":"SECRET","query":"PRIVATE QUERY"})
        with store.engine.begin() as c:
            c.execute(insert(activity_logs).values(id=str(uuid4()),created_at=now_ms()-RETENTION_MS-1,source="api",operation="old",actor_id="old",actor_name="old",correlation_id=str(uuid4()),outcome="success",details={}))
        a=list_activity(store,source="mcp",limit=2)
        assert len(a["items"])==2 and a["next_cursor"]
        b=list_activity(store,source="mcp",limit=2,before=a["next_cursor"])
        assert len(b["items"])==1 and not b["next_cursor"]
        assert not {x["id"] for x in a["items"]}&{x["id"] for x in b["items"]}
        assert "PRIVATE QUERY" not in str(a) and "SECRET" not in str(a)
        assert a["items"][0]["details"]["filters"]["text_length"]==13
        assert not list_activity(store,actor_id="old")["items"]
        prune_activity(store)
        with store.engine.connect() as c:assert len(c.execute(select(activity_logs)).all())==3
    finally:store.close()
