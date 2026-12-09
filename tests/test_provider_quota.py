from dataclasses import replace
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import Mock
import pytest
from fastapi import HTTPException
from trend_research.config import Settings
from trend_research.storage import Store
from trend_research.providers import GoogleTrends,YouTube,BudgetExhausted,ProviderError
from trend_research.dashboard import Scope,live_collect
from trend_research.intelligence import api_usage

RSS=b'<rss><channel><item><title>Example</title></item></channel></rss>'
def settings(tmp_path,**kwargs):
    return replace(Settings(database_url=f"sqlite:///{tmp_path/'quota.db'}",api_key="fake"),**kwargs)

def clients(s,store):
    yt=Mock()
    yt.get.return_value=Mock(status_code=200,json=lambda:{"items":[]})
    gt=Mock()
    gt.get.return_value=Mock(status_code=200,content=RSS)
    return YouTube(s,yt,reserve=store.reserve,block=store.block_provider),GoogleTrends(gt,reserve=store.reserve,block=store.block_provider),yt,gt

def test_shared_daily_limits_across_clients_and_restarts(tmp_path):
    s=settings(tmp_path,youtube_daily_search=1,youtube_daily_list=1,google_daily_requests=1)
    first,second=Store(s),Store(s)
    try:
        a,g,yt,gt=clients(s,first)
        b,h,yt2,gt2=clients(s,second)
        a.search("TR","cats","0")
        a.chart("TR","0")
        g.trending("TR")
        with pytest.raises(BudgetExhausted): b.search("US","dogs","0")
        with pytest.raises(BudgetExhausted): b.chart("US","0")
        with pytest.raises(BudgetExhausted): h.trending("US")
        assert yt2.get.call_count==gt2.get.call_count==0
        assert {x["name"]:x["used"] for x in api_usage(second)["buckets"]}=={"search":1,"list":1,"google":1}
    finally: first.close();second.close()

def test_concurrent_google_reservation_and_minute_rollback(tmp_path,monkeypatch):
    import trend_research.storage as storage
    now=int(storage.time.time())//60*60
    monkeypatch.setattr(storage.time,"time",lambda:now)
    s=settings(tmp_path,google_daily_requests=8,google_minute_requests=3)
    stores=[Store(s),Store(s)]
    def attempt(i):
        try: stores[i%2].reserve("google");return True
        except BudgetExhausted:return False
    try:
        with ThreadPoolExecutor(max_workers=8) as ex:
            assert sum(ex.map(attempt,range(12)))==3
        usage=api_usage(stores[0])
        assert next(x for x in usage["buckets"] if x["name"]=="google")["used"]==3
        monkeypatch.setattr(storage.time,"time",lambda:now+61)
        assert attempt(0)
    finally:
        for store in stores:store.close()

def test_upstream_429_stops_retry_and_blocks_other_process(tmp_path):
    s=settings(tmp_path)
    first,second=Store(s),Store(s)
    try:
        a,g,yt,gt=clients(s,first)
        b,h,yt2,gt2=clients(s,second)
        gt.get.return_value=Mock(status_code=429,headers={"Retry-After":"1200"})
        with pytest.raises(BudgetExhausted): g.trending("TR")
        with pytest.raises(BudgetExhausted): h.trending("US")
        assert gt.get.call_count==1 and gt2.get.call_count==0
        yt.get.return_value=Mock(status_code=403,headers={},json=lambda:{"error":{"errors":[{"reason":"quotaExceeded"}]}})
        with pytest.raises(BudgetExhausted): a.search("TR","cats","0")
        with pytest.raises(BudgetExhausted): b.search("US","dogs","0")
        assert yt.get.call_count==1 and yt2.get.call_count==0
        b.chart("TR","0")
        assert yt2.get.call_count==1
        rows={x["name"]:x for x in api_usage(second)["buckets"]}
        assert rows["google"]["blocked_until"] and rows["search"]["blocked_until"] and rows["list"]["blocked_until"] is None
    finally:first.close();second.close()

def test_retries_reserved_and_unknown_endpoint_blocked(tmp_path,monkeypatch):
    monkeypatch.setattr("trend_research.providers.time.sleep",lambda x:None)
    s=settings(tmp_path,google_daily_requests=2)
    store=Store(s)
    try:
        yt,g,session,gt=clients(s,store)
        gt.get.return_value=Mock(status_code=503)
        with pytest.raises(BudgetExhausted):g.trending("TR")
        assert gt.get.call_count==2
        with pytest.raises(ProviderError):yt.get("videos.insert")
        assert session.get.call_count==0
    finally:store.close()

def test_live_collection_refuses_exhausted_budget_without_http(tmp_path,monkeypatch):
    s=settings(tmp_path,google_daily_requests=0)
    store=Store(s)
    session=Mock()
    monkeypatch.setattr("trend_research.providers.requests.Session",lambda:session)
    try:
        with pytest.raises(HTTPException) as e:
            live_collect(store,Scope(source="google_trends",region="TR",kind="trending"))
        assert e.value.status_code==429
        assert session.get.call_count==0
        assert store.scopes()==[]
    finally:store.close()
