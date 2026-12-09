from dataclasses import replace
from unittest.mock import Mock
import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select
from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.storage import Store, worker_jobs, auth_sessions
from trend_research.presets import seed, sync_regions, BOOTSTRAP, country_job_id
from trend_research.managed_worker import JobStore
from trend_research.auth import COOKIE

HEADERS={"X-Requested-With":"TrendObservatory"}
PASSWORD="integration-test-password"

@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path / 'auth.db'}",api_key="fake",
                    country_presets=True,auth_password=PASSWORD)

def login(c):
    result=c.post("/v1/auth/login",json={"username":"admin","password":PASSWORD},headers=HEADERS)
    assert result.status_code==200
    assert "httponly" in result.headers["set-cookie"].lower()
    assert "samesite=strict" in result.headers["set-cookie"].lower()
    return result

def test_login_protects_reads_writes_and_revokes(settings):
    with TestClient(create_app(settings)) as c:
        assert c.get("/v1/workers").status_code==401
        assert c.get("/v1/dashboard/config").status_code==401
        assert c.get("/v1/youtube/videos").status_code==401
        assert c.post("/v1/auth/login",json={"username":"admin","password":PASSWORD}).status_code==403
        assert c.post("/v1/auth/login",json={"username":"admin","password":"wrong"},headers=HEADERS).status_code==401
        login(c)
        raw=c.cookies.get(COOKIE)
        assert c.get("/v1/auth/session").json()=={"username":"admin"}
        assert c.post("/v1/workers/global/run?version=1").status_code==403
        assert c.post("/v1/workers/global/run?version=1",headers={**HEADERS,"sec-fetch-site":"cross-site"}).status_code==403
        assert c.post("/v1/auth/logout",headers=HEADERS).status_code==200
        c.cookies.set(COOKIE,raw)
        assert c.get("/v1/workers").status_code==401

def test_session_persists_restart_and_password_rotation(settings):
    with TestClient(create_app(settings)) as c:
        login(c)
        raw=c.cookies.get(COOKIE)
    with TestClient(create_app(settings)) as c:
        c.cookies.set(COOKIE,raw)
        assert c.get("/v1/auth/session").status_code==200
    with TestClient(create_app(replace(settings,auth_password="another-long-password"))) as c:
        c.cookies.set(COOKIE,raw)
        assert c.get("/v1/auth/session").status_code==401

def test_global_defaults_and_atomic_country_selection(settings):
    with TestClient(create_app(settings)) as c:
        login(c)
        response=c.get("/v1/workers").json()
        g=response["global_worker"]
        assert len(g["countries"])>=107 and not g["enabled"] and g["regions"]==[]
        assert g["schedule"]["mode"]=="daily"
        assert response["workers"]==[]
        spec={"regions":["TR","US"],"enabled":True,"schedule":g["schedule"],"version":g["version"]}
        saved=c.put("/v1/workers/global",json=spec,headers=HEADERS)
        assert saved.status_code==200
        g=saved.json()
        assert {x["code"] for x in g["countries"] if x["enabled"]}=={"TR","US"}
        assert c.get("/v1/workers").json()["workers"]==[]
        assert c.put("/v1/workers/global",json=spec,headers=HEADERS).status_code==409
        assert c.post("/v1/workers/"+country_job_id("TR")+"/actions/pause",headers=HEADERS).status_code==409
        result=c.post("/v1/workers/global/run",params={"version":g["version"]},headers=HEADERS)
        assert result.json()=={"queued":2}
        g=c.get("/v1/workers").json()["global_worker"]
        assert c.post("/v1/workers/global/run",params={"version":g["version"]},headers=HEADERS).json()=={"queued":0}
        g=c.get("/v1/workers").json()["global_worker"]
        saved=c.put("/v1/workers/global",json={**spec,"regions":["TR"],"version":g["version"]},headers=HEADERS).json()
        assert {x["code"] for x in saved["countries"] if x["queued"]}=={"TR"}
        assert {x["code"] for x in saved["countries"] if x["enabled"]}=={"TR"}
    with TestClient(create_app(settings)) as c:
        login(c)
        assert c.get("/v1/workers").json()["global_worker"]["regions"]==["TR"]

def test_global_no_key_can_save_disabled(settings):
    with TestClient(create_app(replace(settings,api_key=""))) as c:
        login(c)
        g=c.get("/v1/workers").json()["global_worker"]
        spec={"regions":["TR"],"schedule":g["schedule"],"version":g["version"],"enabled":True}
        assert c.put("/v1/workers/global",json=spec,headers=HEADERS).status_code==503
        assert c.put("/v1/workers/global",json={**spec,"enabled":False},headers=HEADERS).status_code==200

def test_catalog_sync_adds_new_region_without_enabling(settings,monkeypatch):
    store=Store(settings)
    try:
        assert seed(store)>=107
        assert seed(store)==0
        fake=Mock()
        fake.get.return_value={"items":[{"snippet":{"gl":"TR","name":"Türkiye"}},{"snippet":{"gl":"AQ","name":"Test region"}}]}
        monkeypatch.setattr("trend_research.presets.YouTube",lambda *a,**kw:fake)
        assert sync_regions(store)==1
        assert sync_regions(store)==0
        from trend_research.global_jobs import get_group
        g=get_group(store)
        assert not g["enabled"] and not g["regions"]
        assert any(x["code"]=="AQ" and not x["selected"] for x in g["countries"])
        with store.engine.connect() as c:
            assert c.execute(select(worker_jobs)).all()==[]
    finally:
        store.close()

def test_global_runner_claim_and_country_history(settings):
    from trend_research.global_jobs import get_group,save_group,GlobalSpec,run_group
    from trend_research.managed_worker import execute_job
    store=Store(settings)
    try:
        seed(store)
        g=get_group(store)
        g=save_group(store,GlobalSpec(regions=["TR","US"],enabled=True,schedule=g["schedule"],version=g["version"]))
        assert run_group(store,g["version"])["queued"]==2
        manager=JobStore(store)
        assert manager.acquire("test-runner")
        claimed=manager.claim("test-runner")
        assert claimed["scope"]["region"] in ("TR","US")
        manager.complete("test-runner",claimed,"failed","fixture error")
        g=get_group(store)
        assert sum(1 for x in g["countries"] if x["last_run"])==1
        assert sum(1 for x in g["countries"] if x["queued"])==1
        other=manager.claim("test-runner")
        assert other["scope"]["region"]!=claimed["scope"]["region"]
    finally:
        store.close()


def test_provider_groups_independent_and_google_no_api_key(settings):
    with TestClient(create_app(replace(settings,api_key=""))) as c:
        login(c)
        groups={g["source"]:g for g in c.get("/v1/workers").json()["global_workers"]}
        yt,google=groups["youtube"],groups["google_trends"]
        assert len(google["countries"])==125
        assert not google["enabled"] and google["regions"]==[]
        assert google["schedule"]["mode"]=="daily"
        assert google["provider_enabled"] and not yt["provider_enabled"]
        cfg=c.get("/v1/dashboard/config").json()["countries_by_source"]
        assert "AL" in cfg["google_trends"] and "AL" not in cfg["youtube"]
        spec={"regions":["AL","TR"],"enabled":True,"schedule":google["schedule"],"version":google["version"]}
        response=c.put("/v1/workers/global?source=google_trends",json=spec,headers=HEADERS)
        assert response.status_code==200
        g=response.json()
        assert g["source"]=="google_trends"
        assert {x["code"] for x in g["countries"] if x["enabled"]}=={"AL","TR"}
        assert c.get("/v1/workers").json()["global_worker"]["regions"]==[]
        assert c.get("/v1/workers").json()["workers"]==[]
        assert c.post("/v1/workers/global/run",params={"source":"google_trends","version":g["version"]},headers=HEADERS).json()=={"queued":2}
        assert c.post("/v1/workers/"+country_job_id("TR","google_trends")+"/actions/pause",headers=HEADERS).status_code==409
        assert c.put("/v1/workers/"+country_job_id("TR","google_trends"),json={"name":"no","scope":{"source":"google_trends","region":"TR","kind":"trending"},"schedule":g["schedule"]},headers=HEADERS).status_code==409
        assert c.get("/v1/workers").json()["global_worker"]["version"]==yt["version"]
    with TestClient(create_app(replace(settings,api_key=""))) as c:
        login(c)
        groups={g["source"]:g for g in c.get("/v1/workers").json()["global_workers"]}
        assert groups["google_trends"]["regions"]==["AL","TR"]
        assert groups["youtube"]["regions"]==[]

def test_google_global_runner_saves_country_snapshot(settings,monkeypatch):
    from trend_research.global_jobs import get_group,save_group,GlobalSpec,run_group
    from trend_research.managed_worker import execute_job
    store=Store(replace(settings,api_key=""))
    try:
        seed(store)
        g=get_group(store,"google_trends")
        g=save_group(store,GlobalSpec(regions=["AL"],enabled=False,schedule=g["schedule"],version=g["version"]),"google_trends")
        assert run_group(store,g["version"],"google_trends")=={"queued":1}
        manager=JobStore(store)
        assert manager.acquire("test-runner")
        job=manager.claim("test-runner")
        assert job["scope"]=={"source":"google_trends","region":"AL","kind":"trending","category":"0","query":""}
        # Mock only the HTTP boundary: the real provider must reserve quota.
        session=Mock()
        session.get.return_value=Mock(status_code=200,content=b'<rss><channel><item><title>Google fixture</title></item></channel></rss>')
        monkeypatch.setattr("trend_research.providers.requests.Session",lambda:session)
        execute_job(manager,"test-runner",job)
        from trend_research.providers import GoogleTrends
        from trend_research.intelligence import api_usage
        session.get.assert_called_once_with(GoogleTrends.URL,params={"geo":"AL"},timeout=(5,20))
        assert next(x for x in api_usage(store)["buckets"] if x["name"]=="google")["used"]==1
        session.close.assert_called_once()
        result=next(x for x in get_group(store,"google_trends")["countries"] if x["code"]=="AL")["last_run"]
        assert result["status"]=="success"
        assert store.snapshot_detail(result["snapshot_id"])["items"][0]["keyword"]=="Google fixture"
        assert not any(x["last_run"] for x in get_group(store)["countries"])
    finally:
        store.close()

def test_google_disabled_rejects_enable_and_run(settings):
    with TestClient(create_app(replace(settings,google_enabled=False))) as c:
        login(c)
        g=next(g for g in c.get("/v1/workers").json()["global_workers"] if g["source"]=="google_trends")
        assert not g["provider_enabled"]
        spec={"regions":["TR"],"schedule":g["schedule"],"version":g["version"],"enabled":True}
        assert c.put("/v1/workers/global?source=google_trends",json=spec,headers=HEADERS).status_code==503
        g=c.put("/v1/workers/global?source=google_trends",json={**spec,"enabled":False},headers=HEADERS).json()
        assert c.post("/v1/workers/global/run",params={"source":"google_trends","version":g["version"]},headers=HEADERS).status_code==503
