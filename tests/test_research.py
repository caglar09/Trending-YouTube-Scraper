from unittest.mock import Mock
from dataclasses import replace
import pytest
from trend_research.config import Settings
from trend_research.storage import Store
from trend_research.research import ResearchSpec,enqueue,run_next,get_job
from trend_research.export import Filters,query_records

@pytest.fixture
def store(tmp_path):
    s=Store(Settings(database_url=f"sqlite:///{tmp_path/'research.db'}",api_key="test",countries=("TR",)))
    yield s
    s.close()

def test_queue_cache_and_distinct_filters(store,monkeypatch):
    http=Mock()
    http.get.side_effect=[Mock(status_code=200,json=lambda:{"items":[{"id":{"videoId":"abcdefghijk"}}]}),
        Mock(status_code=200,json=lambda:{"items":[{"id":"abcdefghijk","snippet":{"title":"Fixture"}}]})]
    monkeypatch.setattr("trend_research.providers.requests.Session",lambda:http)
    spec=ResearchSpec(query="local AI",region="TR",language="tr",days=1,duration="short",order="date")
    a=enqueue(store,spec)
    assert a["disposition"]=="queued" and http.get.call_count==0
    assert enqueue(store,spec)["job"]["id"]==a["job"]["id"]
    assert run_next(store)
    job=get_job(store,a["job"]["id"])
    assert job["status"]=="success" and job["snapshot"]["items"][0]["title"]=="Fixture"
    params=http.get.call_args_list[0].kwargs["params"]
    assert params["order"]=="date" and params["relevanceLanguage"]=="tr" and params["videoDuration"]=="short"
    assert enqueue(store,spec)["disposition"]=="cache" and http.get.call_count==2
    assert enqueue(store,spec.model_copy(update={"days":7}))["disposition"]=="queued"
    assert query_records(store,Filters(kind="research"))["items"]
    assert store.snapshots("youtube","TR","keyword","0","local AI")==[]

def test_quota_failure_never_calls_provider(store,monkeypatch):
    store.settings=replace(store.settings,youtube_daily_search=0)
    http=Mock()
    monkeypatch.setattr("trend_research.providers.requests.Session",lambda:http)
    job=enqueue(store,ResearchSpec(query="AI"))["job"]
    assert run_next(store)
    result=get_job(store,job["id"])
    assert result["status"]=="failed" and "budget exhausted" in result["error"]
    assert result["snapshot"] is None and http.get.call_count==0
