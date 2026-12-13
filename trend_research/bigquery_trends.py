"""Optional public BigQuery Trends dataset; conservative prepaid local byte reservations."""
from datetime import datetime,timezone,date
import time
from .activity import record
from sqlalchemy import select,update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.dialects.postgresql import insert as pg_insert
from fastapi import HTTPException
from .storage import bq_budget
from .research_evidence import evidence,save_evidence

TABLES={"top":"international_top_terms","rising":"international_top_rising_terms"}
def reserve_bytes(store):
    month=datetime.now(timezone.utc).strftime("%Y-%m")
    cap=store.settings.bigquery_max_bytes
    insert=sqlite_insert if store.engine.dialect.name=="sqlite" else pg_insert
    with store.engine.begin() as c:
        c.execute(insert(bq_budget).values(month=month,reserved_bytes=0).on_conflict_do_nothing(index_elements=["month"]))
        if c.execute(update(bq_budget).where(bq_budget.c.month==month,bq_budget.c.reserved_bytes<=store.settings.bigquery_monthly_bytes-cap).values(reserved_bytes=bq_budget.c.reserved_bytes+cap)).rowcount!=1:
            raise HTTPException(429,"Local BigQuery monthly byte budget exhausted")
    return cap

def bigquery_topics(store,region,kind,refresh_date,live=False):
    if kind not in TABLES:raise HTTPException(422,"Invalid dataset")
    scope=f"{region}:{kind}:{refresh_date.isoformat()}"
    cached=evidence(store,"google_bigquery",scope,86400 if live else None)
    if cached or not live:return cached
    if not store.settings.bigquery_project:raise HTTPException(503,"BigQuery disabled; configure project and ADC")
    from google.cloud import bigquery
    client=None
    start=time.monotonic()
    details={'provider':'google_bigquery','endpoint':'bigquery','region':region,'kind':kind}
    try:
        client=bigquery.Client(project=store.settings.bigquery_project,location="US")
        cap=reserve_bytes(store)
        details['bytes']=cap
        config=bigquery.QueryJobConfig(maximum_bytes_billed=cap,use_query_cache=True,
            query_parameters=[bigquery.ScalarQueryParameter("region","STRING",region),
                bigquery.ScalarQueryParameter("day","DATE",refresh_date)])
        # Table identifier comes only from the static allowlist; no arbitrary SQL.
        sql=f"""SELECT DISTINCT term, country_code, region_name, refresh_date, week, rank, score
        FROM `bigquery-public-data.google_trends.{TABLES[kind]}`
        WHERE country_code=@region AND refresh_date=@day
        ORDER BY rank,term,region_name,week LIMIT 500"""
        job=client.query(sql,job_config=config,retry=None,job_retry=None)
        rows=[{k:(v.isoformat() if isinstance(v,date) else v) for k,v in dict(x).items()} for x in job.result(timeout=90,retry=None,job_retry=None)]
        saved=save_evidence(store,"google_bigquery",scope,rows)
        record("provider","bigquery","success",start=start,details={**details,"item_count":len(rows)})
        return saved
    except HTTPException as exc:
        record("provider","bigquery","blocked" if exc.status_code==429 else "error",start=start,details={**details,"reason":"quota" if exc.status_code==429 else "provider"})
        raise
    except Exception:
        record("provider","bigquery","error",start=start,details={**details,"reason":"provider"})
        raise HTTPException(502,"BigQuery request failed; check ADC, dataset availability and byte limit") from None
    finally:
        if client:client.close()
