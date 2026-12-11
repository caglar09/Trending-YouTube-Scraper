"""Local stdio MCP server. Never write protocol diagnostics to stdout."""
from mcp.server.fastmcp import FastMCP

from .analysis import derived, latest
from .config import load_settings
from .storage import Store
from .presets import available_regions, seed
from .dashboard import Scope, live_collect
from .export import Filters, query_records, csv_data
from .global_jobs import get_groups
from .managed_worker import JobStore
from .intelligence import overview, country_detail, google_topics, channel_history, api_usage, list_watchlist
from typing import Literal
from datetime import date
from .research import ResearchSpec,enqueue,get_job,list_jobs
from .research_evidence import discovery,channel_catalog,channel_samples,fetch_youtube_evidence,NoteSpec,save_note,notes
from .research_api import validate_target,BigQueryRequest
from .bigquery_trends import bigquery_topics
from fastapi import HTTPException
from mcp.server.transport_security import TransportSecuritySettings


def build_server(store, remote=False):
    mcp = FastMCP("trend-observatory", stateless_http=True, json_response=True,
        streamable_http_path="/", transport_security=TransportSecuritySettings(enable_dns_rebinding_protection=not remote))

    @mcp.tool()
    def list_scopes() -> list[dict]:
        """List collected sources, regions, categories and keyword scopes."""
        return store.scopes()

    @mcp.tool()
    def youtube_videos(region: str = "US", kind: str = "chart", category: str = "0",
                       keyword: str = "", limit: int = 50) -> dict:
        """Read latest YouTube API chart or keyword results. Region is not viewer geography."""
        if kind not in ("chart", "keyword"):
            raise ValueError("kind must be chart or keyword")
        return latest(store, "youtube", region, kind, category, keyword, limit)

    @mcp.tool()
    def google_trends(region: str = "US", limit: int = 50) -> dict:
        """Read Google web search Trending Now RSS, not YouTube search volume."""
        return latest(store, "google_trends", region, "trending", limit=limit)

    @mcp.tool()
    def youtube_analytics(region: str = "US", kind: str = "chart", category: str = "0",
                          keyword: str = "", limit: int = 50, sort: str = "velocity",
                          min_velocity: float | None = None, max_subscribers: int | None = None) -> dict:
        """Read custom metrics only when the operator has explicit YouTube approval."""
        return derived(store, region, kind, category, keyword, limit, sort, min_velocity, max_subscribers)

    @mcp.tool()
    def collection_status(limit: int = 10) -> list[dict]:
        """Inspect recent collection runs and provider errors."""
        if not 1 <= limit <= 100:
            raise ValueError("limit must be between 1 and 100")
        return store.latest_runs(limit)

    @mcp.tool()
    def list_sources() -> list[dict]:
        """Available trend providers and whether live collection is configured."""
        return [{"source":"youtube","live_available":bool(store.settings.api_key)},
                {"source":"google_trends","live_available":store.settings.google_enabled}]

    @mcp.tool()
    def list_countries(source: Literal["youtube","google_trends"]) -> list[str]:
        """List configured country codes for one provider."""
        return list(available_regions(store,source))

    @mcp.tool()
    def search_trends(filters: Filters, limit: int=50, offset: int=0) -> dict:
        """Search retained observations, not live provider data. text searches raw metadata; timestamps are UTC Unix seconds. Page through next_offset."""
        if not 1<=limit<=200: raise ValueError("limit must be 1–200")
        return query_records(store,filters,limit,offset)

    @mcp.tool()
    def get_latest_trends(scope: Scope, limit: int=50) -> dict:
        """Latest saved snapshot for an exact provider/country scope. Google kind=trending; YouTube kind=chart or keyword."""
        return latest(store,scope.source,scope.region,scope.kind,scope.category,scope.query,limit)

    @mcp.tool()
    def get_trend_history(scope: Scope, limit: int=30, offset: int=0) -> dict:
        """List saved snapshot IDs, collection times and record counts."""
        if not 1<=limit<=100 or not 0<=offset<=10000: raise ValueError("Invalid pagination")
        return store.history(**scope.model_dump(),limit=limit,offset=offset)

    @mcp.tool()
    def get_snapshot(snapshot_id: str) -> dict:
        """Read one retained snapshot by ID."""
        result=store.snapshot_detail(snapshot_id)
        if result is None: raise ValueError("Snapshot not found or expired")
        return result

    @mcp.tool()
    def fetch_live_trends(scope: Scope) -> dict:
        """Explicitly request fresh provider data, consume the shared provider quota and persist a new snapshot. One page. If budget is exhausted, use stored data instead. Requires operator opt-in for remote MCP."""
        if remote and not store.settings.mcp_live_enabled:
            raise ValueError("Remote live collection disabled; set MCP_LIVE_ENABLED=true")
        try:
            return live_collect(store,scope)
        except HTTPException as exc:
            raise ValueError(str(exc.detail)) from None

    @mcp.tool()
    def get_worker_status() -> dict:
        """Read scheduler and provider global worker configurations and country status."""
        manager=JobStore(store)
        return {"runner":manager.status(),"global_workers":get_groups(store)}

    @mcp.tool()
    def export_csv(filters: Filters, limit: int=100, offset: int=0) -> dict:
        """Return CSV text from retained observations, with formula escaping and next_offset for pagination. Maximum 500 rows per MCP call."""
        if not 1<=limit<=500: raise ValueError("limit must be 1–500")
        return csv_data(store,filters,limit,offset)

    @mcp.tool()
    def global_overview(region: str="TR") -> dict:
        """Recent country coverage, Google topic overlap, and original provider results for a selected country."""
        return overview(store,region.upper())

    @mcp.tool()
    def explore_country(region: str="TR",limit: int=30,category: str="0") -> dict:
        """Latest Google Trending Now and YouTube chart snapshots, separate sources."""
        if not 1<=limit<=100: raise ValueError("limit must be 1–100")
        return country_detail(store,region,limit,category)

    @mcp.tool()
    def rising_google_topics(region: str|None=None,limit: int=30,max_age_hours: int=48,new_only: bool=False) -> dict:
        """Google RSS keyword overlap and new appearances vs prior snapshots, not measured growth."""
        if not 1<=limit<=200 or not 1<=max_age_hours<=168: raise ValueError("Invalid bounds")
        return google_topics(store,region,limit,max_age_hours,new_only)

    @mcp.tool()
    def youtube_channel_history(region: str,channel_id: str,limit: int=50,offset: int=0) -> dict:
        """Original video/channel observations for an exact channel and country scope, no derived scores."""
        if not 1<=limit<=100: raise ValueError("limit must be 1–100")
        return channel_history(store,region,channel_id,limit,offset)

    @mcp.tool()
    def api_quota_usage() -> dict:
        """Shared local YouTube and Google RSS limits, reservations, cooldowns and per-collection limits. Google RSS caps are local policy, not official quotas."""
        return api_usage(store)

    @mcp.tool()
    def get_watchlist() -> list[dict]:
        """Read saved research targets. Does not trigger collection."""
        return list_watchlist(store)

    def allow_live():
        if remote and not store.settings.mcp_live_enabled:
            raise ValueError("Remote live collection disabled; set MCP_LIVE_ENABLED=true")

    @mcp.tool()
    def get_daily_intelligence(region:str="TR")->dict:
        """Read saved Google RSS topics and YouTube charts separately; seed ideas are not demand measurements."""
        return discovery(store,region.upper())

    @mcp.tool()
    def research_keyword(spec:ResearchSpec,cache_minutes:int=60)->dict:
        """Queue advanced search, coalesce active duplicates and reuse exact fresh cache. Poll get_research_job. Results saved with all filter parameters."""
        allow_live()
        if not 0<=cache_minutes<=1440:raise ValueError("cache_minutes must be 0–1440")
        return enqueue(store,spec,cache_minutes)

    @mcp.tool()
    def get_research_job(job_id:str)->dict:
        """Read queued/running/completed research and its retained original snapshot."""
        return get_job(store,job_id)

    @mcp.tool()
    def list_research_jobs()->list[dict]:
        """List recent advanced research jobs."""
        return list_jobs(store)

    @mcp.tool()
    def discover_channels(region:str|None=None,limit:int=100)->list[dict]:
        """Original observed channel records, not a competitive ranking."""
        if not 1<=limit<=500:raise ValueError("limit must be 1–500")
        return channel_catalog(store,region.upper() if region else None,limit)

    @mcp.tool()
    def get_channel_samples(channel_id:str)->list[dict]:
        """Read original independent channel observations when tracking is enabled."""
        validate_target("uploads",channel_id)
        return channel_samples(store,channel_id)

    @mcp.tool()
    def get_video_comments(video_id:str,live:bool=False)->dict|None:
        """Read retained top-level public comments; explicit live opt-in consumes shared quota. Do not infer population demand."""
        validate_target("comments",video_id)
        if live:allow_live()
        return fetch_youtube_evidence(store,"comments",video_id,live)

    @mcp.tool()
    def explore_channel_uploads(channel_id:str,live:bool=False)->dict|None:
        """Read first page of channel uploads. Explicit live opt-in consumes shared quota."""
        validate_target("uploads",channel_id)
        if live:allow_live()
        return fetch_youtube_evidence(store,"uploads",channel_id,live)

    @mcp.tool()
    def get_bigquery_trends(spec:BigQueryRequest,live:bool=False)->dict|None:
        """Read saved public Google Trends dataset or explicitly run capped optional BigQuery query."""
        if live:allow_live()
        return bigquery_topics(store,spec.region.upper(),spec.kind,spec.refresh_date,live)

    @mcp.tool()
    def save_research_report(spec:NoteSpec)->dict:
        """Save a human-authored research hypothesis with existing evidence IDs, not a validated demand or ranking score."""
        return save_note(store,spec)

    @mcp.tool()
    def list_research_reports()->list[dict]:
        """Read retained research hypotheses and evidence references."""
        return notes(store)

    return mcp


def main():
    store = Store(load_settings())
    try:
        seed(store)
        build_server(store).run(transport="stdio")
    finally:
        store.close()


if __name__ == "__main__":
    main()
