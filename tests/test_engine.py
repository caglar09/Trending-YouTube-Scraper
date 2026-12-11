from dataclasses import replace
import time
from unittest.mock import Mock

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

from trend_research.analysis import ApprovalRequired, derived, latest
from trend_research.api import create_app
from trend_research.collector import collect
from trend_research.config import Settings
from trend_research.providers import GoogleTrends, YouTube, ProviderError, video_record
from trend_research.storage import Store, batches


@pytest.fixture
def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path / 'db.sqlite'}", countries=("TR",), api_key="fake")


@pytest.fixture
def store(settings):
    value = Store(settings)
    yield value
    value.close()


def video(views, likes=100, comments=10):
    return {"video_id": "a", "view_count": views, "like_count": likes, "comment_count": comments,
            "channel": {"subscriber_count": 1000}, "source": "YouTube Data API"}


def save(store, rows, at=None):
    run = store.start()
    store.save(run, "youtube", "TR", "chart", "0", "", rows)
    store.finish(run, "success", [], {})
    if at is not None:
        with store.engine.begin() as c:
            c.execute(update(batches).where(batches.c.run_id == run).values(collected_at=at))


def test_likes_not_dependent_on_dislikes():
    value = video_record({"id": "abc", "snippet": {}, "statistics": {"likeCount": "12"}})
    assert value["like_count"] == 12
    assert value["view_count"] is None


def test_empty_latest_does_not_return_old_rows(store):
    save(store, [video(100)], int(time.time()) - 10)
    save(store, [])
    assert latest(store, "youtube", "TR", "chart")["items"] == []


def test_retention_filter_and_prune(store):
    save(store, [video(100)], int(time.time()) - 30 * 86400)
    assert latest(store, "youtube", "TR", "chart")["items"] == []
    assert store.prune() == 1


def test_derived_requires_approval_and_two_samples(store):
    now = int(time.time())
    save(store, [video(1000)], now - 3600)
    save(store, [video(1600)], now)
    with pytest.raises(ApprovalRequired):
        derived(store, "TR")
    store.settings = replace(store.settings, derived_approved=True)
    value = derived(store, "TR", min_velocity=500, max_subscribers=2000)
    assert value["items"][0]["custom_metrics"]["views_per_hour"] == 600
    assert value["items"][0]["custom_metrics"]["engagement_percent"] == 6.875
    assert derived(store, "TR", min_velocity=700)["items"] == []


def test_partial_failure_is_visible(settings, store):
    yt, gt = Mock(), Mock()
    yt.calls = {"list": 1, "search": 0}
    yt.chart.side_effect = ProviderError("HTTP 403")
    gt.trending.return_value = [{"keyword": "test", "source": "Google Trends"}]
    result = collect(settings, store, yt, gt)
    assert result["status"] == "partial"
    assert result["completed_scopes"] == 1
    assert store.latest_runs()[0]["errors"][0]["error"] == "HTTP 403"
    assert latest(store, "google_trends", "TR", "trending")["items"][0]["keyword"] == "test"


def test_rss_parser():
    session = Mock()
    session.get.return_value.status_code = 200
    session.get.return_value.content = b'<rss xmlns:ht="https://trends.google.com"><channel><item><title>Example</title><ht:approx_traffic>20K+</ht:approx_traffic></item></channel></rss>'
    assert GoogleTrends(session).trending("TR")[0]["approx_traffic"] == "20K+"


def test_youtube_pagination_and_hydration(settings):
    session = Mock()
    response = lambda items, **kw: Mock(status_code=200, json=lambda: {"items": items, **kw})
    session.get.side_effect = [
        response([{"id": {"videoId": "abc"}}], nextPageToken="p2"),
        response([{"id": {"videoId": "def"}}]),
        response([{"id": "def", "snippet": {"channelId": "ch"}}, {"id": "abc", "snippet": {"channelId": "ch"}}]),
        response([{"id": "ch", "statistics": {"hiddenSubscriberCount": True, "subscriberCount": "10"}}]),
    ]
    client = YouTube(replace(settings, max_pages=2), session)
    rows = client.search("TR", "cats", "0")
    assert [row["video_id"] for row in rows] == ["abc", "def"]
    assert rows[0]["channel"]["subscriber_count"] is None
    assert client.calls == {"list": 2, "search": 2}
    assert session.get.call_args_list[1].kwargs["params"]["pageToken"] == "p2"


def test_api(settings, store):
    save(store, [video(123)])
    with TestClient(create_app(settings)) as client:
        assert client.get("/health").status_code == 200
        assert client.get("/v1/youtube/videos?region=TR").json()["items"][0]["view_count"] == 123
        assert client.get("/v1/youtube/analytics?region=TR").status_code == 403
        assert client.get("/v1/youtube/videos?limit=251").status_code == 422


def test_daily_budget(store):
    from trend_research.providers import BudgetExhausted
    for _ in range(100):
        store.reserve("search")
    with pytest.raises(BudgetExhausted):
        store.reserve("search")


def test_mcp_tools(store):
    import asyncio
    from trend_research.mcp_server import build_server
    server = build_server(store)
    names = {tool.name for tool in asyncio.run(server.list_tools())}
    assert names == {"list_scopes", "youtube_videos", "google_trends", "youtube_analytics", "collection_status", "list_sources", "list_countries", "search_trends", "get_latest_trends", "get_trend_history", "get_snapshot", "fetch_live_trends", "get_worker_status", "export_csv", "global_overview", "explore_country", "rising_google_topics", "youtube_channel_history", "api_quota_usage", "get_watchlist", "get_daily_intelligence", "research_keyword", "get_research_job", "list_research_jobs", "discover_channels", "get_channel_samples", "get_video_comments", "explore_channel_uploads", "get_bigquery_trends", "save_research_report", "list_research_reports"}
