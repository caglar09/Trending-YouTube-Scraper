from dataclasses import replace
from fastapi.testclient import TestClient
from sqlalchemy import select, update
from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.storage import mcp_tokens, revoked_mcp_tokens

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
        assert c.post(PATH+"/"+a["id"]+"/revoke").status_code==403
        assert c.delete(PATH+"/"+a["id"],headers=CSRF).status_code==409
        assert c.post(PATH+"/"+a["id"]+"/revoke",headers=CSRF).status_code==200
        assert c.post(PATH+"/"+a["id"]+"/revoke",headers=CSRF).status_code==200
        history=c.get(PATH+"?status=revoked").json()
        assert history["active_count"]==1 and history["revoked_count"]==1
        assert history["tokens"][0]["id"]==a["id"]
        assert history["tokens"][0]["revoked_at"]>=a["created_at"]
        assert mcp(c,a["token"]).status_code==401
        assert mcp(c,b["token"]).status_code==200
        assert c.post(PATH+"/"+b["id"]+"/revoke",headers=CSRF).status_code==200
        assert not c.get("/v1/dashboard/config").json()["mcp"]["enabled"]
        assert mcp(c,b["token"]).status_code==401
        assert c.get(PATH+"?status=active").json()["tokens"]==[]
        assert len(c.get(PATH+"?status=revoked").json()["tokens"])==2
        assert c.delete(PATH+"/"+a["id"]).status_code==403
        assert c.delete(PATH+"/"+a["id"],headers=CSRF).status_code==200
        assert c.delete(PATH+"/"+a["id"],headers=CSRF).status_code==404
        assert mcp(c,a["token"]).status_code==401

def test_legacy_and_global_live_policy(tmp_path):
    with TestClient(create_app(settings(tmp_path,mcp_token=LEGACY,mcp_live_enabled=False))) as c:
        login(c)
        a=issue(c,"New client")
        assert mcp(c,LEGACY).status_code==200 and mcp(c,a["token"]).status_code==200
        assert c.get(PATH).json()["legacy_configured"]
        assert LEGACY not in c.get(PATH).text
        result=c.post("/mcp/",headers={"Authorization":"Bearer "+a["token"],"Accept":"application/json, text/event-stream"},json={"jsonrpc":"2.0","id":1,"method":"tools/call","params":{"name":"fetch_live_trends","arguments":{"scope":{"source":"google_trends","region":"TR","kind":"trending"}}}})
        assert result.json()["result"]["isError"]
        assert c.post(PATH+"/"+a["id"]+"/revoke",headers=CSRF).status_code==200
        assert mcp(c,LEGACY).status_code==200
        assert c.get("/v1/dashboard/config").json()["mcp"]["enabled"]

def test_management_fails_closed_without_dashboard_auth(tmp_path):
    with TestClient(create_app(settings(tmp_path,auth_password=""))) as c:
        assert c.get(PATH).status_code==401
        assert c.post(PATH,headers=CSRF,json={"name":"test"}).status_code==401

def test_status_order_and_revocation_persist(tmp_path):
    s=settings(tmp_path)
    with TestClient(create_app(s)) as c:
        login(c)
        a,b,d,e=[issue(c,name) for name in ("Old active","New active","Old revoked","New revoked")]
        with c.app.state.store.engine.begin() as conn:
            for n,t in enumerate((a,b,d,e)):
                conn.execute(update(mcp_tokens).where(mcp_tokens.c.id==t["id"]).values(created_at=100+n))
        # Revoke in reverse creation order to ensure sorting is by creation,
        # not revocation time.
        for token in (e,d):
            assert c.post(PATH+"/"+token["id"]+"/revoke",headers=CSRF).status_code==200
        data=c.get(PATH).json()
        assert [x["id"] for x in data["tokens"]]==[b["id"],a["id"],e["id"],d["id"]]
        assert [x["status"] for x in data["tokens"]]==["active","active","revoked","revoked"]
        assert [x["id"] for x in c.get(PATH+"?status=active").json()["tokens"]]==[b["id"],a["id"]]
        assert [x["id"] for x in c.get(PATH+"?status=revoked").json()["tokens"]]==[e["id"],d["id"]]
        assert c.get(PATH+"?status=unknown").status_code==422
        with c.app.state.store.engine.connect() as conn:
            archived=conn.execute(select(revoked_mcp_tokens)).mappings().all()
            assert len(archived)==2 and all("digest" not in row for row in archived)
            assert len(conn.execute(select(mcp_tokens)).all())==2
    with TestClient(create_app(s)) as c:
        login(c)
        assert c.get(PATH).json()["revoked_count"]==2
        assert mcp(c,d["token"]).status_code==401
        assert c.delete(PATH+"/"+d["id"],headers=CSRF).status_code==200
        assert mcp(c,d["token"]).status_code==401
        assert c.get(PATH).json()["revoked_count"]==1
        assert mcp(c,b["token"]).status_code==200
