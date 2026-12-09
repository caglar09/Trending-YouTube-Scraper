# Implementation plan
1. Add provider-separated read models and persistent watchlist table; regression tests for previous/absent snapshots, Unicode overlap, expired data, exact channel ID, quota and auth.
2. Expose authenticated API and MCP tools; preserve previous tools and live collection.
3. New responsive navigation/landing, country/Google/YouTube/channel/research/watchlist/quota pages. Wire retained data only; explicit live requests through existing authenticated endpoint. Keep existing snapshot export and advanced tools.
4. Browser smoke and backend tests; CI on isolated feature branch; review and open PR. External provider/real client verification remains separate.
