from dataclasses import dataclass
import os
import re

from dotenv import load_dotenv


def csv(name, default=""):
    return tuple(dict.fromkeys(v.strip() for v in os.getenv(name, default).split(",") if v.strip()))


def flag(name, default=False):
    value = os.getenv(name, str(default)).strip().lower()
    if value not in ("true", "false", "1", "0"):
        raise ValueError(f"{name} must be true or false")
    return value in ("true", "1")


def integer(name, default, minimum, maximum):
    value = int(os.getenv(name, str(default)))
    if not minimum <= value <= maximum:
        raise ValueError(f"{name} must be between {minimum} and {maximum}")
    return value


@dataclass(frozen=True)
class Settings:
    api_key: str = ""
    database_url: str = "sqlite:///data/trends.db"
    countries: tuple[str, ...] = ("TR", "US", "GB", "DE")
    categories: tuple[str, ...] = ("0",)
    keywords: tuple[str, ...] = ()
    search_category: str = "0"
    search_days: int = 7
    max_pages: int = 1
    max_list_requests: int = 100
    max_search_requests: int = 4
    google_enabled: bool = True
    interval_minutes: int = 60
    retention_days: int = 29
    derived_approved: bool = False
    dashboard_refresh_token: str = ""  # legacy in-process integrations only
    auth_user: str = "admin"
    auth_password: str = ""
    cookie_secure: bool = False
    session_hours: int = 24
    country_presets: bool = False
    mcp_token: str = ""
    mcp_live_enabled: bool = False
    youtube_daily_search: int = 100
    youtube_daily_list: int = 10000
    google_daily_requests: int = 500
    google_minute_requests: int = 30
    bigquery_project: str = ''
    bigquery_max_bytes: int = 1073741824
    bigquery_monthly_bytes: int = 107374182400
    channel_tracking_enabled: bool = False
    channel_tracking_limit: int = 500
    channel_tracking_hours: int = 6


def load_settings():
    load_dotenv()
    countries = tuple(dict.fromkeys(v.upper() for v in csv("COUNTRIES", "TR,US,GB,DE")))
    categories = csv("YOUTUBE_CATEGORIES", "0")
    search_category = os.getenv("YOUTUBE_SEARCH_CATEGORY", "0").strip()
    if not countries or any(not re.fullmatch(r"[A-Z]{2}", v) for v in countries):
        raise ValueError("COUNTRIES must contain two-letter country codes")
    if not categories or any(not re.fullmatch(r"[0-9]{1,4}", v) for v in (*categories, search_category)):
        raise ValueError("YouTube category IDs must be numeric")
    url = os.getenv("DATABASE_URL", "sqlite:///data/trends.db")
    if url.startswith("postgresql://"):
        url = url.replace("postgresql://", "postgresql+psycopg://", 1)
    return Settings(
        api_key=os.getenv("YOUTUBE_API_KEY", "").strip(),
        database_url=url, countries=countries, categories=categories,
        keywords=csv("YOUTUBE_KEYWORDS"), search_category=search_category,
        search_days=integer("YOUTUBE_SEARCH_DAYS", 7, 1, 30),
        max_pages=integer("YOUTUBE_MAX_PAGES", 1, 1, 5),
        max_list_requests=integer("YOUTUBE_MAX_LIST_REQUESTS", 100, 1, 10000),
        max_search_requests=integer("YOUTUBE_MAX_SEARCH_REQUESTS", 4, 0, 100),
        google_enabled=flag("GOOGLE_TRENDS_ENABLED", True),
        interval_minutes=integer("COLLECTION_INTERVAL_MINUTES", 60, 15, 1440),
        retention_days=integer("RETENTION_DAYS", 29, 1, 29),
        derived_approved=flag("YOUTUBE_DERIVED_METRICS_APPROVED"),
        dashboard_refresh_token=os.getenv("DASHBOARD_REFRESH_TOKEN", "").strip(),
        auth_user=os.getenv("WEB_AUTH_USER", "admin").strip(),
        auth_password=os.getenv("WEB_AUTH_PASSWORD", ""),
        cookie_secure=flag("SESSION_COOKIE_SECURE", False),
        session_hours=integer("SESSION_HOURS", 24, 1, 168),
        country_presets=flag("COUNTRY_PRESETS_ENABLED", True),
        mcp_token=os.getenv("MCP_API_TOKEN", "").strip(),
        mcp_live_enabled=flag("MCP_LIVE_ENABLED", False),
        youtube_daily_search=integer("YOUTUBE_DAILY_SEARCH_LIMIT",100,0,100),
        youtube_daily_list=integer("YOUTUBE_DAILY_LIST_LIMIT",10000,0,10000),
        google_daily_requests=integer("GOOGLE_TRENDS_DAILY_LIMIT",500,0,5000),
        google_minute_requests=integer("GOOGLE_TRENDS_MINUTE_LIMIT",30,1,60),
        bigquery_project=os.getenv("BIGQUERY_PROJECT","").strip(),
        bigquery_max_bytes=integer("BIGQUERY_MAX_BYTES",1073741824,10485760,10737418240),
        bigquery_monthly_bytes=integer("BIGQUERY_MONTHLY_BYTES",107374182400,0,1099511627776),
        channel_tracking_enabled=flag("CHANNEL_TRACKING_ENABLED"),
        channel_tracking_limit=integer("CHANNEL_TRACKING_LIMIT",500,1,5000),
        channel_tracking_hours=integer("CHANNEL_TRACKING_HOURS",6,1,24),
    )
