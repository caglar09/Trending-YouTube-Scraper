"""Read model and explicitly gated YouTube-derived analytics."""
from .storage import Store


class ApprovalRequired(PermissionError):
    pass


def limit_value(limit):
    if not isinstance(limit, int) or not 1 <= limit <= 250:
        raise ValueError("limit must be between 1 and 250")
    return limit


def latest(store: Store, source, region, kind, category="0", query="", limit=50):
    limit_value(limit)
    snapshots = store.snapshots(source, region, kind, category, query)
    if not snapshots:
        return {"scope": dict(source=source, region=region.upper(), kind=kind,
                              category=category, query=query), "collected_at": None, "items": []}
    result = snapshots[0]
    result["items"] = result["items"][:limit]
    return result


def derived(store: Store, region, kind="chart", category="0", query="", limit=50,
            sort="velocity", min_velocity=None, max_subscribers=None):
    if not store.settings.derived_approved:
        raise ApprovalRequired("Derived metrics require explicit YouTube approval for your analytics use case.")
    limit_value(limit)
    if sort not in ("velocity", "engagement"):
        raise ValueError("sort must be velocity or engagement")
    if kind not in ("chart", "keyword"):
        raise ValueError("kind must be chart or keyword")
    if (min_velocity is not None and min_velocity < 0) or (max_subscribers is not None and max_subscribers < 0):
        raise ValueError("Thresholds must be non-negative")
    snapshots = store.snapshots("youtube", region, kind, category, query, number=2)
    disclaimer = "Custom calculations by this service; not official YouTube metrics or viral predictions."
    if not snapshots:
        return {"collected_at": None, "items": [], "disclaimer": disclaimer}
    current = snapshots[0]
    previous = snapshots[1] if len(snapshots) > 1 else None
    old = {row["video_id"]: row for row in previous["items"]} if previous else {}
    hours = (current["collected_at"] - previous["collected_at"]) / 3600 if previous else 0
    items = []
    for row in current["items"]:
        views = row.get("view_count")
        prior = old.get(row["video_id"], {}).get("view_count")
        likes, comments = row.get("like_count"), row.get("comment_count")
        velocity = (views - prior) / hours if hours > 0 and views is not None and prior is not None and views >= prior else None
        engagement = (likes + comments) / views * 100 if views and likes is not None and comments is not None else None
        subscribers = (row.get("channel") or {}).get("subscriber_count")
        if min_velocity is not None and (velocity is None or velocity < min_velocity):
            continue
        if max_subscribers is not None and (subscribers is None or subscribers > max_subscribers):
            continue
        items.append({**row, "custom_metrics": {
            "views_per_hour": round(velocity, 2) if velocity is not None else None,
            "engagement_percent": round(engagement, 4) if engagement is not None else None,
            "sample_interval_hours": round(hours, 4) if velocity is not None else None,
        }})
    field = "views_per_hour" if sort == "velocity" else "engagement_percent"
    items.sort(key=lambda row: (row["custom_metrics"][field] is not None,
                               row["custom_metrics"][field] or 0), reverse=True)
    return {"scope": current["scope"], "collected_at": current["collected_at"],
            "previous_collected_at": previous["collected_at"] if previous else None,
            "items": items[:limit], "disclaimer": disclaimer}
