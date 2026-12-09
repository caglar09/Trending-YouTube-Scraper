from dataclasses import replace
import time
from unittest.mock import Mock

from fastapi.testclient import TestClient
from sqlalchemy import update

from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.providers import ProviderError
from trend_research.storage import Store, batches

TOKEN = "test-dashboard-token"
SCOPE = {"source": "youtube", "region": "TR", "kind": "chart", "category": "0", "query": ""}
HEADERS = {"X-Refresh-Token": TOKEN}


def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path / 'dashboard.db'}",
                    countries=("TR",), api_key="fake", dashboard_refresh_token=TOKEN)


def seed(store, age, rows):
    run = store.start()
    store.save(run, **SCOPE, rows=rows)
    store.finish(run, "success", [], {})
    with store.engine.begin() as c:
        c.execute(update(batches).where(batches.c.run_id == run).values(collected_at=int(time.time()) - age))


def test_archive_pagination_empty_and_retention(tmp_path):
    s = settings(tmp_path)
    store = Store(s)
    seed(store, 30 * 86400, [{"video_id": "expired"}])
    seed(store, 60, [{"video_id": "older"}])
    seed(store, 0, [])
    store.close()
    with TestClient(create_app(s)) as c:
        a = c.get("/v1/dashboard/snapshots", params={**SCOPE, "limit": 1}).json()
        assert a["next_offset"] == 1 and a["items"][0]["item_count"] == 0
        assert c.get("/v1/dashboard/snapshots/" + a["items"][0]["id"]).json()["items"] == []
        b = c.get("/v1/dashboard/snapshots", params={**SCOPE, "limit": 1, "offset": 1}).json()
        assert b["next_offset"] is None and b["items"][0]["item_count"] == 1
        assert c.get("/v1/dashboard/snapshots/" + b["items"][0]["id"]).json()["items"][0]["video_id"] == "older"
        assert c.get("/v1/dashboard/snapshots/00000000-0000-0000-0000-000000000000").status_code == 404


def test_refresh_shares_store_and_hides_secrets(tmp_path, monkeypatch):
    s = settings(tmp_path)
    fake = Mock()
    fake.calls = {"list": 1, "search": 0}
    fake.chart.return_value = [{"video_id": "test", "view_count": 42}]
    factory = Mock(return_value=fake)
    monkeypatch.setattr("trend_research.dashboard.YouTube", factory)
    with TestClient(create_app(s)) as c:
        config = c.get("/v1/dashboard/config").json()
        assert config["refresh_enabled"] and TOKEN not in str(config) and "fake" not in str(config)
        assert c.post("/v1/dashboard/refresh", json=SCOPE).status_code == 401
        assert c.post("/v1/dashboard/refresh", json={**SCOPE, "region": "DE"}, headers=HEADERS).status_code == 422
        assert not factory.called
        result = c.post("/v1/dashboard/refresh", json=SCOPE, headers=HEADERS)
        assert result.status_code == 200
        snap = result.json()
        assert snap["items"][0]["view_count"] == 42
        assert c.get("/v1/youtube/videos?region=TR").json()["items"][0]["view_count"] == 42
        assert c.get("/v1/dashboard/snapshots/" + snap["id"]).json() == snap
        assert c.get("/v1/runs").json()[0]["status"] == "success"
        assert factory.call_args.args[0].max_pages == 1
        fake.close.assert_called_once()


def test_live_error_and_disabled(tmp_path, monkeypatch):
    s = settings(tmp_path)
    fake = Mock()
    fake.calls = {"list": 1, "search": 0}
    fake.chart.side_effect = ProviderError("Provider failed")
    monkeypatch.setattr("trend_research.dashboard.YouTube", lambda *a, **kw: fake)
    with TestClient(create_app(s)) as c:
        assert c.post("/v1/dashboard/refresh", json=SCOPE, headers=HEADERS).status_code == 502
        assert c.get("/v1/runs").json()[0]["status"] == "failed"
        assert c.get("/v1/dashboard/snapshots", params=SCOPE).json()["items"] == []
    with TestClient(create_app(replace(s, dashboard_refresh_token=""))) as c:
        assert c.post("/v1/dashboard/refresh", json=SCOPE, headers=HEADERS).status_code == 503


def test_google_and_scope_validation(tmp_path, monkeypatch):
    s = replace(settings(tmp_path), api_key="")
    fake = Mock()
    fake.trending.return_value = [{"keyword": "Example", "approx_traffic": "20K+"}]
    monkeypatch.setattr("trend_research.dashboard.GoogleTrends", lambda *a, **kw: fake)
    with TestClient(create_app(s)) as c:
        google = {"source":"google_trends","region":"tr","kind":"trending","category":"0","query":""}
        assert c.post("/v1/dashboard/refresh", json=google, headers=HEADERS).json()["items"][0]["keyword"] == "Example"
        assert c.get("/v1/google/trends?region=TR").json()["items"][0]["keyword"] == "Example"
        assert c.get("/v1/dashboard/snapshots", params={**google,"kind":"chart"}).status_code == 422
        assert c.post("/v1/dashboard/refresh", json={**SCOPE,"kind":"keyword"}, headers=HEADERS).status_code == 422
