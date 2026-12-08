"""Local stdio MCP server. Never write protocol diagnostics to stdout."""
from mcp.server.fastmcp import FastMCP

from .analysis import derived, latest
from .config import load_settings
from .storage import Store


def build_server(store):
    mcp = FastMCP("youtube-trend-research")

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

    return mcp


def main():
    store = Store(load_settings())
    try:
        build_server(store).run(transport="stdio")
    finally:
        store.close()


if __name__ == "__main__":
    main()
