from dataclasses import replace
from fastapi.testclient import TestClient
from sqlalchemy import select
from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.storage import mcp_tokens

PATH="/v1/mcp/tokens"
CSRF={"X-Requested-With":"TrendObservatory"}
LEGACY="legacy-token-abcdefghijklmnopqrstuvwxyz"
def settings(tmp_path,**kwargs):
    return replace(Settings(database_url=f"sqlite:///{tmp_path/'tokens.db'}",auth_password="integration-password"),**kwargs)

def login(c):
    assert c.post("/v1/auth/login",headers=CSRF,json={"username":"admin","password":"integration-password"}).status_code==200

def issue(c,name):
    res=c.post(PATH,headers=CSRF,json={"name":name})
    assert res.status_code==201,res.text
    assert res.headers["cache-control"]=="no-store"
    return res.json()

def mcp(c,token,method="tools/list",**extra):
    return c.post("/mcp/",headers={"Authorization":"Bearer "+token,
        "Accept":"application/json, text/event-stream","Content-Type":"application/json",**extra},
        json={"jsonrpc":"2.0","id":1,"method":method})

def test_managed_tokens_create_restart_revoke(tmp_path):
    s=settings(tmp_path)
    with TestClient(create_app(s)) as c:
        assert c.post("/mcp/",json={}).status_code==503
        assert c.get(PATH).status_code==401
        assert c.post(PATH,headers=CSRF,json={"name":"unauthorized"}).status_code==401
        login(c)
        assert c.post(PATH,json={"name":"bad"}).status_code==403
        assert c.post(PATH,headers=CSRF,json={"name":"   "}).status_code==422
        a=issue(c,"Codex")
        b=issue(c,"Claude")
        assert a["token"]!=b["token"]
        assert len(a["token"])==47 and a["token"].startswith("trm_")
        listed=c.get(PATH)
        assert listed.json()["enabled"] and not listed.json()["legacy_configured"]
        assert a["token"] not in listed.text and b["token"] not in listed.text and "digest" not in listed.text
        assert c.get("/v1/dashboard/config").json()["mcp"]["enabled"]
        with c.app.state.store.engine.connect() as conn:
            rows=conn.execute(select(mcp_tokens)).mappings().all()
            assert len(rows)==2
            assert all(len(x["digest"])==64 and a["token"] not in str(dict(x)) and b["token"] not in str(dict(x)) for x in rows)
        assert mcp(c,a["token"]).status_code==200
        assert mcp(c,a["token"],Origin="https://other.test").status_code==403
    with TestClient(create_app(s)) as c:
        assert mcp(c,a["token"]).status_code==200
        assert c.get(PATH,headers={"Authorization":"Bearer "+a["token"]}).status_code==401
        login(c)
        assert c.delete(PATH+"/"+a["id"]).status_code==403
        assert c.delete(PATH+"/"+a["id"],headers=CSRF).status_code==200
        assert mcp(c,a["token"]).status_code==401
        assert mcp(c,b["token"]).status_code==200
        assert c.delete(PATH+"/"+b["id"],headers=CSRF).status_code==200
        assert not c.get("/v1/dashboard/config").json()["mcp"]["enabled"]
        assert mcp(c,b["token"]).status_code==401

def test_legacy_and_global_live_policy(tmp_path):
    with TestClient(create_app(settings(tmp_path,mcp_token=LEGACY,mcp_live_enabled=False))) as c:
        login(c)
        a=issue(c,"New client")
        assert mcp(c,LEGACY).status_code==200 and mcp(c,a["token"]).status_code==200
        assert c.get(PATH).json()["legacy_configured"]
        assert LEGACY not in c.get(PATH).text
        result=c.post("/mcp/",headers={"Authorization":"Bearer "+a["token"],"Accept":"application/json, text/event-stream"},json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"fetch_live_trends","arguments":{"scope":{"source":"google_trends","region":"TR","kind":"trending"}}}})
        assert result.json()["result"]["isError"]
        assert c.delete(PATH+"/"+a["id"],headers=CSRF).status_code==200
        assert mcp(c,LEGACY).status_code==200
        assert c.get("/v1/dashboard/config").json()["mcp"]["enabled"]

def test_management_fails_closed_without_dashboard_auth(tmp_path):
    with TestClient(create_app(settings(tmp_path,auth_password=""))) as c:
        assert c.get(PATH).status_code==401
        assert c.post(PATH,headers=CSRF,json={"name":"test"}).status_code==401
