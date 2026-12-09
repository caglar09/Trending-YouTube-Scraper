"""Idempotent country templates; refresh the bootstrap catalog from YouTube's i18nRegions.list."""
import logging
import re
import time
from uuid import NAMESPACE_URL, uuid5

from sqlalchemy import select
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert

from .storage import region_catalog, google_region_catalog, global_worker
from .providers import YouTube

log = logging.getLogger(__name__)
# Offline bootstrap from historical YouTube content regions; not a live availability guarantee.
# https://git.jordan.im/invidious/commit/d9c58c48370debbbfecf76370b5ea0526277bb5a.html
BOOTSTRAP = tuple("AE AR AT AU AZ BA BD BE BG BH BO BR BY CA CH CL CO CR CY CZ DE DK DO DZ EC EE EG ES FI FR GB GE GH GR GT HK HN HR HU ID IE IL IN IQ IS IT JM JO JP KE KR KW KZ LB LI LK LT LU LV LY MA ME MK MT MX MY NG NI NL NO NP NZ OM PA PE PG PH PK PL PR PT PY QA RO RS RU SA SE SG SI SK SN SV TH TN TR TW TZ UA UG US UY VE VN YE ZA ZW".split())


# National Trending Now catalog, cross-checked against the 125-country list in
# https://github.com/flack0x/trendspyg/blob/main/trendspyg/config.py
# RSS availability may vary; no unsupported sub-national codes are included.
GOOGLE_BOOTSTRAP = tuple("AE AL AM AO AR AT AU AZ BA BD BE BF BG BH BJ BO BR BY CA CD CH CI CL CM CO CR CU CY CZ DE DK DO DZ EC EE EG ES ET FI FR GB GE GH GR GT HK HN HR HT HU ID IE IL IN IQ IR IT JM JO JP KE KG KH KR KW KZ LB LK LT LV LY MA MD MK ML MM MX MY MZ NG NI NL NO NP NZ OM PA PE PH PK PL PR PS PT PY QA RO RS RU SA SE SG SI SK SN SV SY TH TM TN TR TT TW TZ UA UG US UY UZ VE VN YE ZA ZM ZW".split())
SOURCES = ("youtube", "google_trends")


def group_id(source):
    return {"youtube": 1, "google_trends": 2}[source]


def catalog_table(source):
    return {"youtube": region_catalog, "google_trends": google_region_catalog}[source]


def available_regions(store, source="youtube"):
    if not store.settings.country_presets:
        return tuple(store.settings.countries)
    table = catalog_table(source)
    with store.engine.connect() as c:
        codes = c.execute(select(table.c.code).order_by(table.c.code)).scalars().all()
    return tuple(dict.fromkeys((*store.settings.countries, *codes)))


def country_job_id(code, source="youtube"):
    # Keep existing YouTube IDs stable for deployed histories and schedules.
    prefix = "country-chart:" if source == "youtube" else "google-trending:"
    return str(uuid5(NAMESPACE_URL, "trend-observatory:"+prefix+code))


def seed(store, regions=None, verified=False, source="youtube"):
    if regions is None and source == "youtube":
        seed(store, source="google_trends")
    if not store.settings.country_presets:
        return 0
    stamp = int(time.time())
    regions = regions if regions is not None else {code: code for code in (*(BOOTSTRAP if source == "youtube" else GOOGLE_BOOTSTRAP), *store.settings.countries)}
    table = catalog_table(source)
    ins = sqlite_insert if store.engine.dialect.name == "sqlite" else pg_insert
    added = 0
    with store.engine.begin() as c:
        c.execute(ins(global_worker).values(id=group_id(source), schedule={"mode":"daily","daily_time":"09:00",
            "timezone":"Europe/Istanbul","interval_minutes":1440}, regions=[], enabled=False, version=1)
            .on_conflict_do_nothing(index_elements=["id"]))
        for code, name in sorted(regions.items()):
            if not re.fullmatch("[A-Z]{2}", code):
                continue
            statement = ins(table).values(code=code,name=str(name)[:150],verified_at=stamp if verified else None)
            result = c.execute(statement.on_conflict_do_nothing(index_elements=["code"]))
            added += result.rowcount
            if verified:
                from sqlalchemy import update
                c.execute(update(table).where(table.c.code==code).values(name=str(name)[:150],verified_at=stamp))
    return added


def sync_regions(store):
    if not store.settings.country_presets or not store.settings.api_key:
        return 0
    client = YouTube(store.settings,reserve=store.reserve,block=store.block_provider)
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
