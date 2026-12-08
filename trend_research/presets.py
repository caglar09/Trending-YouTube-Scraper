"""Idempotent country templates; refresh the bootstrap catalog from YouTube's i18nRegions.list."""
import logging
import re
import time
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .storage import region_catalog, worker_jobs
from .providers import YouTube

log = logging.getLogger(__name__)
# Offline bootstrap from historical YouTube content regions; not a live availability guarantee.
# https://git.jordan.im/invidious/commit/d9c58c48370debbbfecf76370b5ea0526277bb5a.html
BOOTSTRAP = tuple("AE AR AT AU AZ BA BD BE BG BH BO BR BY CA CH CL CO CR CY CZ DE DK DO DZ EC EE EG ES FI FR GB GE GH GR GT HK HN HR HU ID IE IL IN IQ IS IT JM JO JP KE KR KW KZ LB LI LK LT LU LV LY MA ME MK MT MX MY NG NI NL NO NP NZ OM PA PE PG PH PK PL PR PT PY QA RO RS RU SA SE SG SI SK SN SV TH TN TR TW TZ UA UG US UY VE VN YE ZA ZW".split())


def available_regions(store):
    if not store.settings.country_presets:
        return tuple(store.settings.countries)
    with store.engine.connect() as c:
        codes = c.execute(select(region_catalog.c.code).order_by(region_catalog.c.code)).scalars().all()
    return tuple(dict.fromkeys((*store.settings.countries, *codes)))


def seed(store, regions=None, verified=False):
    if not store.settings.country_presets:
        return 0
    stamp = int(time.time())
    regions = regions if regions is not None else {code: code for code in (*BOOTSTRAP, *store.settings.countries)}
    ins = sqlite_insert if store.engine.dialect.name == "sqlite" else pg_insert
    added = 0
    with store.engine.begin() as c:
        # Do not create a duplicate for an existing active or archived custom scope.
        existing = {row["scope"]["region"] for row in c.execute(select(worker_jobs.c.scope)).mappings()
                    if row["scope"].get("source") == "youtube" and row["scope"].get("kind") == "chart"
                    and row["scope"].get("category") == "0"}
        for code, name in sorted(regions.items()):
            if not re.fullmatch("[A-Z]{2}", code):
                continue
            statement = ins(region_catalog).values(code=code,name=str(name)[:150],verified_at=stamp if verified else None)
            if verified:
                statement = statement.on_conflict_do_update(index_elements=["code"],
                    set_={"name":str(name)[:150],"verified_at":stamp})
            else:
                statement = statement.on_conflict_do_nothing(index_elements=["code"])
            c.execute(statement)
            if code in existing:
                continue
            # Stable ID prevents re-creation after deletion and races across restarts.
            job_id = str(uuid5(NAMESPACE_URL, "trend-observatory:country-chart:"+code))
            minute = int(uuid5(NAMESPACE_URL, "trend-observatory:schedule:"+code).hex[:8],16) % 1440
            schedule = {"mode":"daily","daily_time":f"{minute//60:02}:{minute%60:02}",
                        "timezone":"Europe/Istanbul","interval_minutes":1440}
            result = c.execute(ins(worker_jobs).values(id=job_id,name="YouTube · "+code,
                scope={"source":"youtube","region":code,"kind":"chart","category":"0","query":""},
                schedule=schedule,enabled=False,archived=False,queued=False,next_run_at=None,
                active_run_id=None,version=1,created_at=stamp,updated_at=stamp)
                .on_conflict_do_nothing(index_elements=["id"]))
            added += result.rowcount
    return added


def sync_regions(store):
    if not store.settings.country_presets or not store.settings.api_key:
        return 0
    client = YouTube(store.settings,reserve=store.reserve)
    try:
        data = client.get("i18nRegions",part="snippet",hl="en")
        regions = {item["snippet"]["gl"].upper():item["snippet"].get("name",item["snippet"]["gl"])
                   for item in data["items"] if item.get("snippet",{}).get("gl")}
        if not regions:
            raise ValueError("Empty YouTube region catalog")
        added = seed(store,regions,verified=True)
        log.info("YouTube region catalog refreshed: %s regions, %s new templates",len(regions),added)
        return added
    finally:
        client.close()
