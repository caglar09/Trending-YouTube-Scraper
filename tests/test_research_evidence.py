from dataclasses import replace
from datetime import date
import pytest
from fastapi import HTTPException
from trend_research.config import Settings
from trend_research.storage import Store
from trend_research.research_evidence import discovery,channel_catalog,save_note,NoteSpec,save_evidence,notes
from trend_research.bigquery_trends import reserve_bytes,bigquery_topics

@pytest.fixture
def store(tmp_path):
    s=Store(Settings(database_url=f"sqlite:///{tmp_path/'evidence.db'}",countries=("TR",)))
    yield s
    s.close()

def test_discovery_and_report(store):
    data=discovery(store,"TR")
    assert data["seed_keywords"] and data["youtube_chart"] is None
    assert channel_catalog(store)==[]
    with pytest.raises(HTTPException): save_note(store,NoteSpec(title="idea",hypothesis="test",evidence=["missing"]))
    row=save_evidence(store,"google_bigquery","TR:top:2026-12-10",[{"term":"fixture"}])
    report=save_note(store,NoteSpec(title="idea",hypothesis="test",evidence=[row["id"]]))
    assert notes(store)[0]["id"]==report["id"]

def test_bigquery_budget_and_disabled(store):
    assert bigquery_topics(store,"TR","top",date(2026,12,10)) is None
    with pytest.raises(HTTPException) as e:bigquery_topics(store,"TR","top",date(2026,12,10),True)
    assert e.value.status_code==503
    store.settings=replace(store.settings,bigquery_max_bytes=10,bigquery_monthly_bytes=20)
    assert reserve_bytes(store)==10
    assert reserve_bytes(store)==10
    with pytest.raises(HTTPException) as e:reserve_bytes(store)
    assert e.value.status_code==429
