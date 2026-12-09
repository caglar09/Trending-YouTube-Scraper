import csv
import io
import time
from dataclasses import replace
from unittest.mock import Mock
from fastapi.testclient import TestClient
from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.export import Filters,query_records,csv_data
from trend_research.storage import Store

TOKEN="test-token-abcdefghijklmnopqrstuvwxyz"
HEADERS={"Authorization":"Bearer "+TOKEN,"Accept":"application/json, text/event-stream","Content-Type":"application/json"}

def settings(tmp_path,**kw):
    return replace(Settings(database_url=f"sqlite:///{tmp_path/'data.db'}",auth_password="integration-password",mcp_token=TOKEN),**kw)

def populate(store):
    for source,kind,payload in [
        ("youtube","chart",{"video_id":"abcdefghijk","title":"=HYPERLINK(1)","view_count":10}),
        ("google_trends","trending",{"keyword":"Türkiye","approx_traffic":"100+"})]:
        run=store.start()
        store.save(run,source,"TR",kind,"0","",[payload])
        store.finish(run,"success",[],{})

def call(c,method,params=None):
    body={"jsonrpc":"2.0","id":1,"method":method}
    if params is not None: body["params"]=params
    response=c.post("/mcp/",headers=HEADERS,json=body)
    assert response.status_code==200,response.text
    return response.json()["result"]

def test_export_filters_formula_protection_and_auth(tmp_path):
    with TestClient(create_app(settings(tmp_path))) as c:
        store=c.app.state.store
        populate(store)
        assert c.get("/v1/export/csv").status_code==401
        assert c.post("/v1/auth/login",headers={"X-Requested-With":"TrendObservatory"},json={"username":"admin","password":"integration-password"}).status_code==200
        result=c.get("/v1/export/csv",params={"source":"youtube","region":"tr","limit":1})
        assert result.status_code==200,result.text
        rows=list(csv.DictReader(io.StringIO(result.text.lstrip("\ufeff"))))
        assert len(rows)==1 and rows[0]["title"].startswith("'=")
        assert rows[0]["view_count"]=="10"
        assert result.headers["X-Row-Count"]=="1"
        assert c.get("/v1/export/csv",params={"from_ts":2,"to_ts":1}).status_code==422
        assert query_records(store,Filters(text="Türkiye"))["items"][0]["source"]=="google_trends"
        assert csv_data(store,Filters(),1)["next_offset"]==1

def test_remote_mcp_protocol_and_live_opt_in(tmp_path,monkeypatch):
    with TestClient(create_app(settings(tmp_path))) as c:
        populate(c.app.state.store)
        assert c.post("/mcp/",json={}).status_code==401
        assert c.post("/mcp/",headers={**HEADERS,"Origin":"https://untrusted.test"},json={}).status_code==403
        init=call(c,"initialize",{"protocolVersion":"2025-03-26","capabilities":{},"clientInfo":{"name":"test","version":"1"}})
        assert init["serverInfo"]["name"]=="trend-observatory"
        tools=call(c,"tools/list")["tools"]
        assert {"search_trends","export_csv","fetch_live_trends"}<={t["name"] for t in tools}
        result=call(c,"tools/call",{"name":"export_csv","arguments":{"filters":{"source":"google_trends"}}})
        assert not result.get("isError",False),result
        assert "Türkiye" in str(result)
        result=call(c,"tools/call",{"name":"fetch_live_trends","arguments":{"scope":{"source":"google_trends","region":"TR","kind":"trending"}}})
        assert result["isError"]
    with TestClient(create_app(settings(tmp_path,mcp_live_enabled=True,google_daily_requests=1))) as c:
        # Exercise the real provider and shared quota guard, not a constructor fake.
        session=Mock()
        session.get.return_value=Mock(status_code=200,content=b'<rss><channel><item><title>Live fixture</title></item></channel></rss>')
        monkeypatch.setattr("trend_research.providers.requests.Session",lambda:session)
        args={"name":"fetch_live_trends","arguments":{"scope":{"source":"google_trends","region":"TR","kind":"trending"}}}
        result=call(c,"tools/call",args)
        assert not result.get("isError",False),result
        assert query_records(c.app.state.store,Filters(text="Live fixture"))["items"]
        result=call(c,"tools/call",args)
        assert result["isError"] and "budget exhausted" in str(result),result
        # Web refresh shares the same budget consumed by MCP.
        assert c.post("/v1/auth/login",headers={"X-Requested-With":"TrendObservatory"},json={"username":"admin","password":"integration-password"}).status_code==200
        blocked=c.post("/v1/dashboard/refresh",headers={"X-Requested-With":"TrendObservatory"},json=args["arguments"]["scope"])
        assert blocked.status_code==429,blocked.text
        assert session.get.call_count==1
        assert len(query_records(c.app.state.store,Filters(text="Live fixture"))["items"])==1
        result=call(c,"tools/call",{"name":"export_csv","arguments":{"filters":{"text":"Live fixture"}}})
        assert not result.get("isError",False) and "Live fixture" in str(result)


def test_unicode_text_search_existing_rows_and_pagination(tmp_path):
    store=Store(settings(tmp_path))
    try:
        for keyword in ("TÜRKİYE %_","Tu\u0308rkiye %_","東京","Türkiye other"):
            run=store.start()
            store.save(run,"google_trends","TR","trending","0","",[{"keyword":keyword}])
            store.finish(run,"success",[],{})
        filters=Filters(source="google_trends",text="türkiye %_")
        first=query_records(store,filters,1)
        assert len(first["items"])==1 and first["next_offset"]==1
        second=query_records(store,filters,1,first["next_offset"])
        assert len(second["items"])==1 and second["next_offset"] is None
        assert first["items"][0]["snapshot_id"]!=second["items"][0]["snapshot_id"]
        assert len(query_records(store,Filters(text="東京"))["items"])==1
        assert query_records(store,Filters(source="youtube",text="Türkiye"))["items"]==[]
        assert len(list(csv.DictReader(io.StringIO(csv_data(store,filters)["csv"]))))==2
    finally:
        store.close()


def test_mcp_dashboard_config_never_discloses_secret(tmp_path):
    with TestClient(create_app(settings(tmp_path,mcp_live_enabled=True))) as c:
        assert c.get("/v1/dashboard/config").status_code==401
        assert c.post("/v1/auth/login",headers={"X-Requested-With":"TrendObservatory"},json={"username":"admin","password":"integration-password"}).status_code==200
        result=c.get("/v1/dashboard/config")
        assert result.status_code==200
        assert TOKEN not in result.text
        assert result.json()["mcp"]=={"enabled":True,"live_enabled":True,"endpoint_path":"/mcp","transport":"Streamable HTTP","auth":"Bearer"}
