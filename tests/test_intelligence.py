from dataclasses import replace
import time
from fastapi.testclient import TestClient
from sqlalchemy import update
from trend_research.api import create_app
from trend_research.config import Settings
from trend_research.storage import Store,batches
from trend_research.intelligence import overview,google_topics,channel_history,api_usage,WatchSpec,add_watch,list_watchlist
from trend_research.export import Filters,csv_data

CHANNEL="UCabcdefghijklmnopqrstuv"
OTHER="UCzyxwvutsrqponmlkjihgfe"
PASSWORD="integration-password"
HEADERS={"X-Requested-With":"TrendObservatory"}

def settings(tmp_path):
    return Settings(database_url=f"sqlite:///{tmp_path/'intel.db'}",auth_password=PASSWORD)

def save(store,source,region,items,age=0,category="0",kind=None,query=""):
    run=store.start()
    store.save(run,source,region,kind or ("chart" if source=="youtube" else "trending"),category,query,items)
    store.finish(run,"success",[],{})
    with store.engine.begin() as c:
        c.execute(update(batches).where(batches.c.run_id==run).values(collected_at=int(time.time())-age))

def test_empty_overview_and_local_quota(tmp_path):
    store=Store(settings(tmp_path))
    try:
        data=overview(store)
        assert data["country"]["youtube"] is None
        assert data["country"]["google_trends"] is None
        assert data["google_topics"]["items"]==[]
        assert not any(x["fresh"] for x in data["coverage"]["google_trends"])
        store.reserve("search")
        store.reserve("list")
        result=api_usage(store)
        assert {x["name"]:x["used"] for x in result["buckets"]}=={"search":1,"list":1,"google":0}
    finally: store.close()

def test_google_overlap_new_baseline_and_staleness(tmp_path):
    store=Store(settings(tmp_path))
    try:
        save(store,"google_trends","TR",[{"keyword":"Old"}],3600)
        save(store,"google_trends","TR",[{"keyword":"Old"},{"keyword":"TÜRKİYE"},{"keyword":"Türkiye"},{"keyword":"New"}])
        save(store,"google_trends","US",[{"keyword":"Türkiye","approx_traffic":"100+"}])
        save(store,"google_trends","DE",[{"keyword":"Stale"}],72*3600)
        save(store,"google_trends","GB",[{"keyword":"Baseline"}],72*3600)
        save(store,"google_trends","GB",[{"keyword":"No recent baseline"}])
        data=google_topics(store)
        rows={x["keyword"].casefold():x for x in data["items"]}
        overlap=next(x for x in data["items"] if len(x["countries"])==2)
        assert {c["region"]:c["new"] for c in overlap["countries"]}=={"TR":True,"US":None}
        assert rows["old"]["countries"][0]["new"] is False
        assert rows["new"]["countries"][0]["new"] is True
        assert rows["no recent baseline"]["countries"][0]["new"] is None
        assert "stale" not in rows
        assert all(any(c["new"] is True for c in x["countries"]) for x in google_topics(store,new_only=True)["items"])
        assert overview(store,"TR")["country"]["google_trends"]["items"][0]["keyword"]=="Old"
    finally: store.close()

def test_channel_history_is_exact_and_provider_separated(tmp_path):
    store=Store(settings(tmp_path))
    try:
        save(store,"youtube","TR",[{"video_id":"abcdefghijk","channel_id":CHANNEL,"view_count":1},{"video_id":"bcdefghijkl","channel_id":OTHER,"description":CHANNEL}],3600)
        save(store,"youtube","TR",[{"video_id":"abcdefghijk","channel_id":CHANNEL,"view_count":9}])
        save(store,"youtube","US",[{"video_id":"abcdefghijk","channel_id":CHANNEL,"view_count":10}])
        save(store,"google_trends","TR",[{"keyword":CHANNEL}])
        result=channel_history(store,"TR",CHANNEL)
        assert [x["payload"]["view_count"] for x in result["items"]]==[9,1]
        assert all("custom_metrics" not in x["payload"] for x in result["items"])
        assert csv_data(store,Filters(source="youtube",region="TR",channel_id=CHANNEL))["row_count"]==2
    finally: store.close()

def test_watchlist_auth_persistence_and_duplicate(tmp_path):
    s=settings(tmp_path)
    with TestClient(create_app(s)) as c:
        assert c.get("/v1/intelligence/overview").status_code==401
        assert c.get("/v1/intelligence/watchlist").status_code==401
        assert c.post("/v1/auth/login",json={"username":"admin","password":PASSWORD},headers=HEADERS).status_code==200
        spec={"source":"google_trends","region":"TR","target":"TÜRKİYE","label":"Türkiye"}
        assert c.post("/v1/intelligence/watchlist",json=spec).status_code==403
        res=c.post("/v1/intelligence/watchlist",json=spec,headers=HEADERS)
        assert res.status_code==201,res.text
        item_id=res.json()["id"]
        assert c.post("/v1/intelligence/watchlist",json={**spec,"target":"Türkiye"},headers=HEADERS).status_code==409
        assert c.post("/v1/intelligence/watchlist",json={"source":"youtube","region":"TR","target":"bad","label":"bad"},headers=HEADERS).status_code==422
        assert c.get("/v1/intelligence/overview").status_code==200
    with TestClient(create_app(s)) as c:
        assert c.post("/v1/auth/login",json={"username":"admin","password":PASSWORD},headers=HEADERS).status_code==200
        assert c.get("/v1/intelligence/watchlist").json()[0]["id"]==item_id
        assert c.delete("/v1/intelligence/watchlist/"+item_id,headers=HEADERS).status_code==200
        assert c.get("/v1/intelligence/watchlist").json()==[]
