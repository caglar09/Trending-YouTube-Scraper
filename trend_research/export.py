"""Bounded retained-data queries and spreadsheet-safe CSV exports."""
import csv
import io
import json
from datetime import datetime, timezone
from typing import Literal
from pydantic import BaseModel, Field, field_validator, model_validator
from sqlalchemy import select
import unicodedata
from .storage import batches, observations

class Filters(BaseModel):
    source: Literal["youtube","google_trends"] | None = None
    region: str | None = Field(None,pattern="^[A-Za-z]{2}$")
    kind: Literal["chart","keyword","trending","research"] | None = None
    category: str | None = Field(None,pattern="^[0-9]{1,4}$")
    query: str | None = Field(None,max_length=500)
    text: str | None = Field(None,max_length=200)
    channel_id: str | None = Field(None,max_length=100)
    from_ts: int | None = Field(None,ge=0)
    to_ts: int | None = Field(None,ge=0)
    snapshot_id: str | None = Field(None,pattern="^[0-9a-fA-F-]{36}$")

    @field_validator("region")
    @classmethod
    def uppercase(cls,v):
        return v.upper() if v else v

    @model_validator(mode="after")
    def range_valid(self):
        if self.from_ts is not None and self.to_ts is not None and self.from_ts>self.to_ts:
            raise ValueError("from_ts must not exceed to_ts")
        return self

def query_records(store, filters, limit=100, offset=0):
    if not 1<=limit<=10000 or not 0<=offset<=1000000:
        raise ValueError("Invalid pagination")
    stmt=select(batches.c.id.label("snapshot_id"),batches.c.source,batches.c.region,batches.c.kind,
        batches.c.category,batches.c.query,batches.c.collected_at,observations.c.position,
        observations.c.payload).join(observations,observations.c.batch_id==batches.c.id).where(
        batches.c.collected_at>store.cutoff())
    for key in ("source","region","kind","category","query"):
        value=getattr(filters,key)
        if value is not None: stmt=stmt.where(batches.c[key]==value)
    if filters.channel_id: stmt=stmt.where(batches.c.source=="youtube", observations.c.payload["channel_id"].as_string()==filters.channel_id)
    if filters.snapshot_id: stmt=stmt.where(batches.c.id==filters.snapshot_id)
    if filters.from_ts is not None: stmt=stmt.where(batches.c.collected_at>=filters.from_ts)
    if filters.to_ts is not None: stmt=stmt.where(batches.c.collected_at<=filters.to_ts)
    stmt=stmt.order_by(batches.c.collected_at.desc(),batches.c.id.desc(),observations.c.position)
    with store.engine.connect() as c:
        if filters.text:
            # Decode JSON before searching: SQLite may store legacy non-ASCII
            # values as \\uXXXX. SQL LOWER also varies across databases/locales.
            # Stream only the SQL-filtered candidates; paginate actual matches.
            needle=search_key(filters.text)
            rows=[]
            skipped=0
            result=c.execution_options(yield_per=256).execute(stmt).mappings()
            try:
                for row in result:
                    if needle not in search_key(json.dumps(row["payload"],ensure_ascii=False)):
                        continue
                    if skipped<offset:
                        skipped+=1
                        continue
                    rows.append(dict(row))
                    if len(rows)>limit:
                        break
            finally:
                result.close()
        else:
            rows=[dict(row) for row in c.execute(stmt.offset(offset).limit(limit+1)).mappings()]
    return {"items":rows[:limit],"next_offset":offset+limit if len(rows)>limit else None}


def search_key(value):
    # Canonically equivalent Unicode forms, including dotted Turkish I.
    return unicodedata.normalize("NFC",value).casefold().replace("i\u0307","i")

COLUMNS=("snapshot_id","source","region","kind","category","query","collected_at_utc","provider_position",
         "video_id","title","keyword","url","channel_id","channel_title","category_id","published_at",
         "duration","view_count","like_count","comment_count","subscriber_count","approx_traffic","tags","description","payload_json")

def safe_cell(value):
    if value is None: return ""
    if isinstance(value,(dict,list)): value=json.dumps(value,ensure_ascii=False,separators=(",",":"))
    if isinstance(value,str) and (value.lstrip().startswith(("=","+","-","@")) or value.startswith(("\t","\r","\n"))):
        return "'"+value
    return value

def csv_data(store,filters,limit=10000,offset=0):
    result=query_records(store,filters,limit,offset)
    out=io.StringIO(newline="")
    writer=csv.DictWriter(out,fieldnames=COLUMNS,extrasaction="ignore")
    writer.writeheader()
    for row in result["items"]:
        p=row["payload"]
        values={**p,**{k:row[k] for k in ("snapshot_id","source","region","kind","category","query")},
            "collected_at_utc":datetime.fromtimestamp(row["collected_at"],timezone.utc).isoformat(),
            "provider_position":row["position"],"subscriber_count":(p.get("channel") or {}).get("subscriber_count"),
            "payload_json":p}
        writer.writerow({k:safe_cell(v) for k,v in values.items()})
    return {"csv":out.getvalue(),"row_count":len(result["items"]),"next_offset":result["next_offset"]}
