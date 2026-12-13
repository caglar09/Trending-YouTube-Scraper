# YouTube Trend Research Engine

A modular, self-hosted successor to the original Trending-YouTube-Scraper. The original BSD-licensed scraper and sample output remain available for reference; the new package is independent.

## Architecture

```mermaid
flowchart TD
  Y[YouTube Data API v3] --> C[Collection worker]
  G[Google Trends Trending Now RSS] --> C
  S[APScheduler / manual CLI] --> C
  C --> D[(SQLite or PostgreSQL)]
  D --> A[Read and analytics engine]
  A --> R[FastAPI REST]
  R --> W[Separate dashboard / Nginx]
  A --> M[Local stdio MCP]
```

- YouTube: regional mostPopular charts, optional video categories, keyword search (recent videos sorted by provider view count), batched video and channel enrichment, pagination, bounded requests and timeouts.
- Google Trends: official Trending Now RSS per country. This measures Google web search trends, not YouTube search volume; source attribution is preserved.
- Storage: collection runs, successful scope batches (including empty responses), raw observations, daily local quota ledger. Latest reads never expose expired batches. SQLite is default; PostgreSQL is optional.
- Custom analytics: observed view growth per hour, likes-plus-comments / views, candidate filters by velocity and channel subscriber count. Custom metrics are not YouTube metrics or predictions; disabled by default pending explicit approval.
- Interfaces: REST, local MCP and a separate web dashboard. The dashboard reads existing snapshots and can request a session-authenticated, single-scope live collection. No video downloading, transcript scraping or LLM integration.

## Local setup (Python 3.11+)

```bash
git clone https://github.com/caglar09/Trending-YouTube-Scraper.git
cd Trending-YouTube-Scraper
python3 -m venv .venv
source .venv/bin/activate
pip install -e '.[dev]'
cp .env.example .env
```

Enable [YouTube Data API v3](https://console.cloud.google.com/apis/library/youtube.googleapis.com) and create a restricted API key. Put it into YOUTUBE_API_KEY in .env. Without a key, the worker only collects Google Trends if enabled and reports a partial run.

```bash
trend-research init
trend-research collect
# Terminal 1: persistent runner; create and enable jobs from the web UI
trend-research worker
# Terminal 2: local API
uvicorn trend_research.api:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs for Swagger. Configure COUNTRIES, YOUTUBE_CATEGORIES, YOUTUBE_KEYWORDS, collection interval and per-run budgets in .env. A category of 0 means no category constraint. Search category is independently configured. Search returns recent results, not a list of all trending videos in a country; regionCode is a relevance/availability selector, not viewer location or geographically segmented views. Channel subscriber counts may be rounded or hidden.

### REST examples

```bash
curl 'http://127.0.0.1:8000/health'
curl 'http://127.0.0.1:8000/v1/scopes'
curl 'http://127.0.0.1:8000/v1/youtube/videos?region=TR&category=0'
curl 'http://127.0.0.1:8000/v1/youtube/videos?region=US&kind=keyword&keyword=technology'
curl 'http://127.0.0.1:8000/v1/google/trends?region=TR'
curl 'http://127.0.0.1:8000/v1/runs'
# Requires explicit analytics approval before enabling:
curl 'http://127.0.0.1:8000/v1/youtube/analytics?region=TR&min_velocity=500&max_subscribers=10000'
```

Results include collected_at (UTC Unix seconds). Check /v1/runs for failed or partial jobs; an older successful batch may be shown after a collection failure. Null counts are unavailable, not zero. provider_position preserves provider response order; it is not a global rank. Analytics compares the two latest successful batches of the same scope; missing prior videos, identical timestamps and counter corrections produce null velocity. Engagement is a custom ratio, not unique engaged viewers.

### MCP (local, stdio)

Configure your MCP client with an absolute executable and database URL (replace example paths). Use the same database as the worker. Existing read tools remain available, and the shared MCP tools below add filtered queries, export and explicit live collection. Live YouTube requires a configured key.

```json
{
  "mcpServers": {
    "youtube-trend-research": {
      "command": "/absolute/path/Trending-YouTube-Scraper/.venv/bin/trend-mcp",
      "env": {
        "DATABASE_URL": "sqlite:////absolute/path/Trending-YouTube-Scraper/data/trends.db",
        "RETENTION_DAYS": "29",
        "YOUTUBE_DERIVED_METRICS_APPROVED": "false"
      }
    }
  }
}
```

Start the worker before querying. For authenticated remote access use the HTTPS endpoint below.

### PostgreSQL

Provision PostgreSQL yourself, then set DATABASE_URL=postgresql+psycopg://user:password@host:5432/trends in both worker and API environments.

```bash
pip install -e '.[postgres]'
trend-research init
```

Schema is initialized automatically; future schema changes will need migrations. Use one scheduler instance per database. Avoid concurrent manual collectors. For SQLite, use a local filesystem (WAL), not NFS.

### Docker

```bash
cp .env.example .env
# Edit .env first, then:
docker compose up --build -d
docker compose logs -f worker
```

Default Compose binds REST to localhost and shares a persistent SQLite volume. It starts one worker and a separate Nginx dashboard; MCP is a separate local stdio process. For containerized MCP, configure a client to run the service executable inside a container with the same database.

## Web dashboard

The independent frontend is in `web/` (React 19, Vite and Material UI; no browser-side provider API key). Its Nginx reverse proxy calls the existing FastAPI service, which uses the same database as the collector and MCP. No database migration is needed.

```bash
git switch feat/remote-mcp-csv-export
cp .env.example .env  # only if you do not already have .env
# Set YOUTUBE_API_KEY, WEB_AUTH_USER and WEB_AUTH_PASSWORD in .env.
# Generate a strong password:
python3 -c 'import secrets; print(secrets.token_urlsafe(32))'
docker compose up --build -d api web
# Start the database-backed managed runner
docker compose up -d worker
```

Open http://127.0.0.1:8080. Without a worker the database may be empty until a manual/live collection. Configure workers in the React Workers page. The legacy CLI scheduler should not run alongside the managed runner.

- **Overview:** latest successful snapshot by source, country, category and optional keyword. Reload only reads the DB.
- **Live discovery:** click Fetch live & save after signing in; requests the actual provider and persists the result. One page per request. Uses the same request ledger as the worker. Provider failures are recorded; no stale fallback is called live.
- **Snapshot archive:** paginated retained snapshots, including successful empty results; choose a timestamp to view original metadata.
- **Collection runs:** recent scheduled/manual/on-demand run outcomes, timestamps, request counts and errors.
- YouTube and Google Trends remain separate. No inferred viral ranking or derived engagement metrics are displayed. Provider update frequency determines freshness; this is not a streaming feed.

Dashboard endpoints: GET /v1/dashboard/config, GET /v1/dashboard/snapshots (scope query, limit/offset), GET /v1/dashboard/snapshots/{batch_id}, POST /v1/dashboard/refresh (scope JSON and X-Requested-With: TrendObservatory header). Example refresh body: {"source":"youtube","region":"TR","kind":"chart","category":"0","query":""}. Only configured countries are available for live refresh. Existing snapshots can be inspected without a provider key. The session cookie is HttpOnly; provider credentials stay on the server.

Local-only deployment: both published ports bind to loopback. The API requires an authenticated session for reads and mutations. Do not expose either service publicly without TLS, authentication, rate limiting and a production review. Use a single API process for the live refresh lock; cross-process quota limits are shared in the DB. The frontend and API can be independently built and restarted. For local frontend development, run the API on port 8000, then `cd web && npm ci && npm run dev`; Vite proxies /api to the local backend. The production Docker build bundles the React app and serves it through Nginx. WEB_AUTH_USER and WEB_AUTH_PASSWORD configure the backend login; Nginx serves the React login page and proxies API requests (use HTTPS outside localhost).

## Managed workers

The React Workers screen includes summary metrics, job cards, configuration dialogs, execution history and snapshot links. The UI polls runner/job state every five seconds. Dependency versions are locked with package-lock.json; frontend builds use npm ci.

Start all three services with `docker compose up --build -d`. Open the Workers screen at http://127.0.0.1:8080. For non-Docker use `trend-research worker` in a separate terminal with the same DATABASE_URL as the API. The runner stays online even when all jobs are paused. It uses the existing session for UI mutations; no Docker socket access or browser-side provider credentials.

Each worker is a persistent job with a name and one collection scope (YouTube chart, YouTube keyword, or Google Trends country). Create separate jobs for multiple scopes. Select an interval of 15 minutes to 7 days, or a daily HH:MM in an IANA timezone. New jobs start paused; Enable schedules the first future occurrence. Run now queues a one-off even if paused. Pause disables future scheduled runs and clears queued manual work; already-running work finishes normally. Edit requires no queued or running work; Delete archives the job, preserving its history until retention expires.

The separate runner polls every 5 seconds, runs one job at a time, uses a database singleton lease with a heartbeat, and coalesces missed interval/daily occurrences (no catch-up flood). A manual run before the next scheduled time does not reset it; a manual run when overdue satisfies that occurrence. Schedules are calculated from claim time, not completion. Daily times follow the chosen timezone and APScheduler DST behavior. If the runner is unavailable, queued work and schedule definitions remain in the DB. After lease expiry a replacement runner marks abandoned executions interrupted and does not blindly retry the same run. Lease recovery is best-effort under prolonged database/network partitions, not exactly-once execution. Restart the runner if its lease is lost. Graceful shutdown lets active work finish (Compose allows five minutes before forced termination).

Worker executions write the same collection_runs, batches and observations used by Overview, Archive, REST and MCP, with the same persistent YouTube quota limits and configured page caps. Job execution history is retained within the configured retention window. The old `trend-research schedule` and `COLLECTION_INTERVAL_MINUTES` remain for legacy CLI use only; Compose now uses `trend-research worker`. No automatic migration of old interval configuration to jobs (create jobs in UI). New tables are created automatically; existing trend records remain unchanged.

API: GET/POST /v1/workers, PUT/DELETE /v1/workers/{id}, POST /v1/workers/{id}/actions/{enable|pause|run}, GET /v1/workers/{id}/runs. Mutations require an authenticated session and X-Requested-With: TrendObservatory. Read access remains local-only. A successful Run now response means queued, not completed. Runner heartbeat and execution status are independent of the browser. Do not expose publicly without authentication and deployment hardening.

## Coolify deployment (production)

1. Create a Git-based **Docker Compose** application in Coolify, repository `caglar09/Trending-YouTube-Scraper`.
2. Select branch `feat/remote-mcp-csv-export` for the integrated preview (switch to `master` after the stacked PRs are merged). Base Directory `/`, Docker Compose Location `/compose.coolify.yaml`.
3. Set runtime environment variables: `YOUTUBE_API_KEY` (optional if only Google Trends is used), `WEB_AUTH_USER` (default admin), `WEB_AUTH_PASSWORD` (strong password, minimum 12 characters). Optionally override COUNTRIES and database settings. No committed .env file is needed.
4. Assign a single HTTPS domain to the **web** service, with internal port 8080 (e.g. `https://trends.example.com:8080` in Coolify). Do not assign domains to api or worker. Nginx reverse proxies /api using service DNS; API keys are never embedded in the Vite bundle. The production stack publishes no host ports.
5. Confirm the named `research-data` volume persists across deploys. SQLite is the default; for an external PostgreSQL instance, set the same DATABASE_URL for both backend services. Back up storage before changing volume names or migration strategy.
6. Deploy. Verify web login, database connectivity, and runner heartbeat in Workers. Create jobs, configure schedules, enable them or click Run now. The backend requires a valid session for all /v1 data and mutations. The public frontend only displays the login form until authenticated. /healthz is an unauthenticated process health check. Use HTTPS with SESSION_COOKIE_SECURE=true.

Generate a strong password locally with `python3 -c 'import secrets; print(secrets.token_urlsafe(32))'`. Coolify's public domain routes to the internal port, not an exposed host port. See [Coolify Docker Compose documentation](https://coolify.io/docs/applications/builds/docker-compose). The worker runs one job at a time; scale-out is not supported.

## Quota and compliance

- YouTube changed mostPopular on July 21, 2025. It no longer represents the old general Trending page: see [revision history](https://developers.google.com/youtube/data/revision_history).
- Local persistent quota ceilings are 100 search requests and 10,000 other requests per Pacific calendar day; per-run caps also apply and include retry attempts. These are protective local counters, not the Google Cloud project's authoritative quota. Other clients, different projects, endpoint-specific limits or provider changes can affect real usage. With 4 countries and 1 keyword, 1 page per region, hourly search can use 96 calls/day. Larger configurations may skip scopes when a cap is reached; tune interval, countries and keywords accordingly.
- Google Trends official interest-over-time API is [alpha / application-based](https://developers.google.com/search/apis/trends). This project uses [Trending Now RSS](https://support.google.com/trends/answer/3076011) instead, without pretending to provide historical keyword interest or YouTube search volume.
- YouTube API data is expired after at most 29 days by default. Worker prunes on collection and every 15 minutes; reads filter expired records even when the worker is offline. Run trend-research prune regularly if not running the scheduler. Ensure database backups, logs, exports, downstream clients and the legacy scraper comply with the applicable retention and deletion policies as well.
- YouTube [developer policies](https://developers.google.com/youtube/terms/developer-policies) and [additional derived metrics rules](https://developers.google.com/youtube/terms/derived-metrics-policy) restrict custom analytics. Only set YOUTUBE_DERIVED_METRICS_APPROVED=true after obtaining explicit approval for the specific use case and confirming that the metrics and storage are permitted. The environment variable is a local operator assertion, not a mechanism that grants approval. Do not infer derived metrics downstream without the required permission either.
- Keep source labels separate and follow YouTube attribution/branding, privacy, deletion and other obligations before external deployment. For Google Trends, attribute data to Google Trends. This is a local research MVP, not a certified compliant production deployment.

## Tests

```bash
pip install -e '.[dev]'
python -m pytest -q
```

Tests use mocked provider responses and temporary SQLite databases; no live key needed. Live YouTube/Google RSS, PostgreSQL and MCP client interoperability require separate smoke testing.

## Legacy scraper

The original scraper.py and country_codes.txt are preserved for reference. The tracked API-key placeholder was removed so new credentials are not accidentally tracked. If you use the old script, manually create api_key.txt (ignored by git); it has known outdated like/dislike logic and retention limitations. Prefer the new CLI.

License: BSD-2-Clause; see LICENSE.

## Login and YouTube Global Trends

Set WEB_AUTH_USER (default admin) and WEB_AUTH_PASSWORD (at least 12 characters) before starting the API. Coolify uses HTTPS and SESSION_COOKIE_SECURE=true by default; local HTTP uses false. SESSION_HOURS defaults to 24. Sign in through the React form; the opaque session cookie is HttpOnly, SameSite=Strict, and stored server-side as a keyed digest. Logout revokes the session. Password rotation invalidates earlier sessions. All /v1 data and mutations require a valid session in deployed mode; browser mutations additionally require X-Requested-With: TrendObservatory. No browser token entry is needed. Remove the old DASHBOARD_REFRESH_TOKEN from deployed environment variables. The API must be reachable only through the web service. Single-admin, single API-process rate limiting; no public registration or multi-user RBAC.

COUNTRY_PRESETS_ENABLED=true creates one global configuration with a historical 107-region bootstrap catalog. Every region starts unselected, global worker paused, daily at 09:00 Europe/Istanbul. A runner with a valid YouTube key refreshes the catalog once per day via i18nRegions.list; Sync regions can also request refresh manually. Bootstrap regions may not all have charts. New regions are unselected. Existing custom workers are preserved. Configure countries, choose one shared schedule, enable the global worker, or run selected regions once. A single runner executes durable per-country queue entries serially, preserving their independent errors, histories and snapshots. Country deselection/pause clears pending work, not active requests. Only selected countries get queue entries; no separate container is created. A manual run may be queued even when scheduled collection is paused. The daily time is when collection becomes due; completion is staggered by serial processing. The catalog is additive to avoid silently removing saved country selections; historical codes may remain visible and provider errors are recorded.

### Cloudflare Web Analytics and CSP

The default CSP allows only same-origin scripts and connections. If Cloudflare automatically injects its Web Analytics beacon (static.cloudflareinsights.com), the browser may report a blocked script; this is expected and does not affect the dashboard. Disable Cloudflare Web Analytics / automatic beacon injection for this hostname if you do not need analytics. The application deliberately does not broaden the script policy to allow third-party analytics by default.

## Provider global workers

The Workers page now uses the same global worker component for YouTube and Google Trends. Each has an independent country selection, enable switch, daily/interval schedule, manual queue and country execution history. Existing YouTube global worker ID, child IDs, schedules and results are retained. Google starts paused with no countries selected, daily 09:00 Europe/Istanbul. Its bundled national Trending Now catalog includes 125 country/territory codes (source: https://github.com/flack0x/trendspyg/blob/main/trendspyg/config.py; Google describes 125 countries at https://blog.google/products-and-platforms/products/search/google-trends-trending-now-update/). RSS feeds can vary by country; the list is not a live availability check. Google catalog refresh restores bundled codes, not a live discovery endpoint. YouTube still syncs i18nRegions.list. Both use the existing single runner and shared database. Google does not require YOUTUBE_API_KEY; GOOGLE_TRENDS_ENABLED must be true. New tables auto-create on startup, existing custom workers remain unchanged. Global API: GET /v1/workers returns global_workers; PUT /v1/workers/global?source=google_trends and POST /v1/workers/global/run?source=google_trends&version=N; omit source for backward-compatible YouTube behavior. Both use existing session auth. Country codes configured in COUNTRIES are included for compatibility. No new deployment variables required.

## Remote MCP and CSV export

Set MCP_API_TOKEN to an independent random secret of at least 32 characters. Generate with python3 -c 'import secrets; print(secrets.token_urlsafe(32))'. Set MCP_LIVE_ENABLED=true to allow remote AI clients to fetch fresh results; by default remote MCP is read-only. Coolify passes both settings to the API. No extra container is needed. Endpoint: https://YOUR_DOMAIN/mcp (Streamable HTTP, stateless JSON). Send Authorization: Bearer YOUR_MCP_API_TOKEN. TLS required; no OAuth discovery flow is implemented, so use clients supporting custom authorization headers. Never send this token in a URL or commit it. The web login remains independent. Example client configuration (syntax varies):

```json
{"mcpServers":{"trend-observatory":{"type":"http","url":"https://YOUR_DOMAIN/mcp","headers":{"Authorization":"Bearer YOUR_MCP_API_TOKEN"}}}}
```

Tools: list_sources, list_countries, list_scopes, search_trends, get_latest_trends, get_trend_history, get_snapshot, fetch_live_trends, get_worker_status, export_csv plus existing compatibility tools. Both providers share the same scope model. Example fetch_live_trends arguments: {"scope":{"source":"google_trends","region":"TR","kind":"trending"}}. YouTube chart kind=chart or keyword kind=keyword with query. Google RSS has no arbitrary keyword search; search_trends searches stored metadata. Fresh collection persists a snapshot and uses the existing shared quota and live refresh lock. Export CSV in the dashboard downloads selected snapshot or retained scope history with date/text filters. API GET /v1/export/csv supports source,region,kind,category,query,text,from_ts,to_ts,snapshot_id,limit,offset. UTC Unix seconds, 10,000 rows/page; X-Next-Offset and X-Row-Count indicate pagination. MCP export returns CSV text (up to 500 rows/call), not a downloadable file URL. Data is retained according to provider policy and existing retention; exports of YouTube data remain subject to YouTube API terms, including applicable refresh/deletion obligations. CSV text cells are formula-escaped; unknown fields are empty. No custom derived metrics are added.

### MCP integration panel

Open MCP Integration in the authenticated sidebar for the current origin's endpoint, configuration status, separate Codex / Claude Code / Antigravity / OpenCode instructions, copyable snippets, token generation and supported capabilities. The dashboard returns only status metadata, never the configured token. Client commands are examples; versions differ. Use the official documentation linked in each tab. A configured endpoint is not a connectivity test.

## Trend Intelligence workspace

The new landing page separates Google search topics from YouTube chart observations, highlights freshness and country coverage, and links into country, topic, video and channel exploration. Rising topics compare the latest two differently timed country RSS snapshots; a new appearance is not measured growth. Cross-country overlap is exact normalized keyword matching, not translation or global search volume. Channel discovery shows original API fields and historical observations for one channel, without deriving a growth score. Keyword research searches retained data and links to explicit live collection; Google RSS does not support arbitrary keyword queries. The shared watchlist stores research bookmarks, not additional scheduled requests. API usage shows local reservation counters (100 search, 10,000 other), not external Google Cloud usage; the existing worker limits remain intact. All existing views, CSV exports and session authentication remain. New MCP read tools: global_overview, explore_country, rising_google_topics, youtube_channel_history, api_quota_usage, get_watchlist. No new environment variables, dependencies, or paid services. Google's official Trends API remains alpha/approval-only; the app uses RSS. YouTube-derived metrics still require explicit approved use case; no new derived metrics are enabled. See docs/superpowers/specs/2026-12-09-trend-intelligence-design.md.

## Shared provider quota guard

Every production provider call (MCP, web refresh, managed worker, legacy collection and region sync) reserves its budget in the shared database before sending HTTP, including retries. YouTube search.list defaults to 100 calls/day and the other supported read endpoints to 10,000 units/day; each currently supported read call costs one unit in its own bucket. YOUTUBE_DAILY_SEARCH_LIMIT and YOUTUBE_DAILY_LIST_LIMIT may lower or disable these limits (0 disables the bucket; cannot exceed defaults). Google Trends uses RSS, not the official alpha API, so GOOGLE_TRENDS_DAILY_LIMIT=500 and GOOGLE_TRENDS_MINUTE_LIMIT=30 are local protective defaults, not Google-published limits. The minute window is a fixed UTC minute; the daily window resets at midnight America/Los_Angeles. All containers must share the same database and quota settings. Explicit HTTP 429 stops retries and persists a provider-wide cooldown (Google RSS minimum 15 minutes, YouTube minimum 60 seconds); YouTube daily quota errors block the affected bucket until Pacific midnight. HTTP 5xx and network retries still reserve a request each time. Provider limits or external use of the same Google Cloud project may be stricter; the local counters cannot guarantee project-wide usage by other applications. No alternate-key or proxy rotation. Stored data, CSV and other read tools remain available even when live collection is blocked. API Usage and api_quota_usage show both provider budgets and active cooldowns. This change does not silently turn explicit live requests into cache hits or schedule missed jobs immediately; a blocked worker execution is recorded as a failure and its next regular schedule remains. No schema migration or new container is required (new tables auto-created). References: https://developers.google.com/youtube/data/determine_quota_cost and https://developers.google.com/search/apis/trends.

## Browser navigation

The dashboard uses real browser paths: `/`, `/country`, `/topics`, `/videos`, `/channels`, `/research`, `/watchlist`, `/usage`, `/overview`, `/live`, `/history`, `/workers`, `/runs` and `/mcp-integration`. The MCP protocol endpoint stays `/mcp`. Navigation uses pushState and popstate; editable filters replace the current history entry, explicit page and snapshot selection create entries. Supported query parameters preserve scope, snapshot and research context on reload or deep links; legacy root hash links migrate via replaceState. Sidebar links support opening in a new tab. Nginx's existing SPA fallback serves deep links without changing the API or MCP proxy routes. Auth leaves the requested URL intact until login.

## Niche research laboratory

Open `/niche-research` for daily saved sources, editorial seed terms, advanced searches, persistent queue, observed channels, comment/upload evidence, optional BigQuery and saved hypotheses. Research searches use a separate `research` snapshot kind, exact filter fingerprint, 60-minute default cache and existing shared quota; the managed worker must be online. Results also appear in broad retained CSV/MCP searches (`kind=research`). One result page per search. No inferred search volume or competition score. Comments are a bounded sample without author identities, and external LLM transfer is not automatic. Optional channel tracking polls up to 500 recently observed channels every six hours; it is disabled by default and has no growth ranking. BigQuery public datasets are disabled unless BIGQUERY_PROJECT and ADC credentials are configured; mount credentials securely, never commit them, use a dedicated project, and verify external billing/quotas. Local monthly reservation defaults to 100 GiB with max 1 GiB per query; reserved upper bounds count even on failed jobs. BigQuery external usage isn't covered. Alpha API requires approval. See docs/superpowers/plans/2026-12-11-niche-research-engine.md.

## Managed MCP tokens

Sign into the dashboard and open `/mcp-integration`. Create a named token, copy it once and use it as a Bearer credential in any supported client. Tokens are cryptographically random, stored as SHA-256 digests with a non-secret prefix, and do not expire; revoke one to stop subsequent requests immediately without restarting the server. Revocation atomically removes the credential digest and archives only its non-secret name, prefix, creation date and revocation date. The panel lists active tokens first and revoked tokens last, each newest-created first, with All/Active/Revoked filters. POST /v1/mcp/tokens/{id}/revoke revokes a token; DELETE /v1/mcp/tokens/{id} permanently deletes only revoked metadata (409 for an active token). GET /v1/mcp/tokens?status=active or status=revoked filters the list; counts remain global. Revoked metadata persists until deleted, independently of trend retention. The additive archive table is created automatically; records deleted by older versions cannot be recovered. Other tokens are unaffected. The management API requires an authenticated browser session and CSRF protection for writes; bearer tokens cannot administer tokens. Existing MCP_API_TOKEN environment credentials remain compatible, but are managed in the deployment environment: remove or rotate that optional variable and redeploy to revoke the legacy credential. MCP_LIVE_ENABLED remains a global policy. Do not share full tokens or send them over insecure HTTP. Already-running requests are not cancelled by revocation.

## Activity logs

Open `/logs` as the signed-in dashboard admin. The shared database retains structured events for 7 rolling days (API cleanup every minute, worker cleanup during normal pruning, and startup cleanup; expired entries are never returned). Sources: managed worker collection/research/region sync/channel tracking, MCP tool execution and HTTP transport, dashboard `/v1` API requests, and YouTube/Google RSS HTTP attempts including retry and quota blocks. Each event has a timestamp, outcome, elapsed time where available, HTTP status where applicable, actor ID/name and correlation ID. Managed MCP actor identity is the authenticated token ID and its name at call time, including after revoke/delete; legacy env token is labeled separately, and stdio is local. The dashboard uses its single configured admin identity. Filter source/outcome/time/actor/operation/correlation, inspect allowlisted details and page through events. No raw credentials, raw headers, IP addresses, arbitrary text searches/notes, request/response bodies or provider URLs are persisted; text lengths and structured filters are recorded instead. Worker events correlate provider attempts via the execution context; queued research is a separate execution with a shared job ID. HTTP success is not tool success: inspect the corresponding tool event. Logs themselves and auth-session polling are excluded. Audit writes are best effort and never block application operations on logging failure; database or process failure may lose events. This is application audit logging, not Docker stdout/stderr capture. Existing trend data and operational run history keep their original retention policy; this separate log table is capped at 7 days. Backups and Docker logs require their own retention policy.

MCP transport events distinguish JSON-RPC tool/protocol failures from HTTP transport status when detectable. Protocol parsing uses bounded temporary in-memory buffers; no body is stored. Optional BigQuery emits a logical query outcome (not individual SDK-internal HTTP requests). Runner lifecycle and token management target IDs are also recorded.
