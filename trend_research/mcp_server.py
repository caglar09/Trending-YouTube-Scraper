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
from typing import Literal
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
        """Explicitly request fresh provider data, consume provider quota and persist a new snapshot. One page. Requires operator opt-in for remote MCP."""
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
