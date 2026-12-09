from datetime import datetime, timezone
from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy import select

from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.managed_worker import JobSpec, JobStore, Schedule, execute_job, LEASE_SECONDS
from trend_research.storage import Store, runs

TOKEN = "test-worker-token"
SPEC = {"name":"Türkiye searches","scope":{"source":"google_trends","region":"TR","kind":"trending","category":"0","query":""},
        "schedule":{"mode":"interval","interval_minutes":30}}
HEADERS = {"X-Refresh-Token":TOKEN}


def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path / 'workers.db'}",
                    countries=("TR",), dashboard_refresh_token=TOKEN)


def test_worker_api_and_persistence(tmp_path):
    s = settings(tmp_path)
    with TestClient(create_app(s)) as c:
        assert c.post("/v1/workers", json=SPEC).status_code == 401
        assert c.post("/v1/workers", json={**SPEC,"schedule":{"interval_minutes":1}}, headers=HEADERS).status_code == 422
        job = c.post("/v1/workers", json=SPEC, headers=HEADERS).json()
        path = "/v1/workers/" + job["id"]
        assert not job["enabled"]
        enabled = c.post(path+"/actions/enable", headers=HEADERS).json()
        assert enabled["enabled"] and enabled["next_run_at"] > enabled["created_at"]
        assert c.post(path+"/actions/run", headers=HEADERS).json()["queued"]
        assert c.post(path+"/actions/run", headers=HEADERS).status_code == 409
        paused = c.post(path+"/actions/pause", headers=HEADERS).json()
        assert not paused["queued"] and paused["next_run_at"] is None
        edited = c.put(path, json={**SPEC,"name":"Edited"}, headers=HEADERS).json()
        assert edited["name"] == "Edited"
    with TestClient(create_app(s)) as c:
        assert c.get("/v1/workers").json()["workers"][0]["name"] == "Edited"
        assert c.delete(path, headers=HEADERS).status_code == 200
        assert c.get("/v1/workers").json()["workers"] == []
        assert c.get(path+"/runs").json() == []


def test_scheduler_and_shared_snapshot(tmp_path, monkeypatch):
    store = Store(settings(tmp_path))
    stamp = [int(datetime.now(timezone.utc).timestamp())]
    manager = JobStore(store, clock=lambda:stamp[0])
    try:
        job = manager.create(JobSpec(**SPEC))
        manager.change(job["id"],"enable")
        assert manager.acquire("runner")
        assert not manager.acquire("other")
        assert manager.claim("runner") is None
        stamp[0] += 1800
        assert manager.acquire("runner")
        claimed = manager.claim("runner")
        assert manager.claim("runner") is None
        assert claimed["id"] == job["id"]
        fake = Mock()
        fake.trending.return_value = [{"keyword":"Test trend","approx_traffic":"100+"}]
        monkeypatch.setattr("trend_research.dashboard.GoogleTrends", lambda *a, **kw: fake)
        execute_job(manager,"runner",claimed)
        history = manager.history(job["id"])
        assert history[0]["status"] == "success" and history[0]["trigger"] == "scheduled"
        assert history[0]["item_count"] == 1
        assert store.snapshot_detail(history[0]["snapshot_id"])["items"][0]["keyword"] == "Test trend"
        assert store.latest_runs()[0]["id"] == claimed["run_id"]
        assert manager.get(job["id"])["next_run_at"] == stamp[0]+1800
        assert manager.get(job["id"])["active_run_id"] is None
        manager.change(job["id"],"pause")
        manager.change(job["id"],"run")
        manual = manager.claim("runner")
        assert manual["id"] == job["id"]
        execute_job(manager,"runner",manual)
        assert any(row["trigger"]=="manual" for row in manager.history(job["id"]))
        assert manager.claim("runner") is None
    finally:
        store.close()


def test_expired_lease_recovery(tmp_path):
    store = Store(settings(tmp_path))
    stamp = [int(datetime.now(timezone.utc).timestamp())]
    manager = JobStore(store, clock=lambda:stamp[0])
    try:
        job = manager.create(JobSpec(**SPEC))
        manager.change(job["id"],"run")
        assert manager.acquire("old")
        claimed = manager.claim("old")
        stamp[0] += LEASE_SECONDS + 1
        assert not manager.renew("old")
        assert manager.acquire("new")
        manager.recover("new")
        assert manager.history(job["id"])[0]["status"] == "interrupted"
        assert manager.get(job["id"])["active_run_id"] is None
        assert manager.claim("new") is None
        assert not manager.complete("old",claimed,"success")
        assert store.latest_runs()[0]["status"] == "interrupted"
    finally:
        store.close()


def test_daily_schedule():
    schedule = Schedule(mode="daily",daily_time="09:00",timezone="Europe/Istanbul")
    now = datetime(2026,12,8,5,59,tzinfo=timezone.utc)
    first = schedule.next_after(int(now.timestamp()))
    assert datetime.fromtimestamp(first,timezone.utc).hour == 6
    assert schedule.next_after(first)-first == 86400


def test_pause_during_execution_preserves_pause(tmp_path):
    store = Store(settings(tmp_path))
    manager = JobStore(store)
    try:
        job = manager.create(JobSpec(**SPEC))
        manager.change(job["id"],"enable")
        manager.change(job["id"],"run")
        assert manager.acquire("runner")
        claimed = manager.claim("runner")
        manager.change(job["id"],"pause")
        manager.complete("runner",claimed,"failed","test error")
        result = manager.get(job["id"])
        assert not result["enabled"] and result["next_run_at"] is None and result["active_run_id"] is None
    finally:
        store.close()
