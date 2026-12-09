import logging

from .providers import GoogleTrends, YouTube

log = logging.getLogger(__name__)


def collect(settings, store, youtube=None, google=None):
    # A successful empty feed is saved as empty, never silently replaced by stale data.
    store.prune()
    run_id = store.start()
    errors, completed = [], 0
    yt = youtube or YouTube(settings, reserve=store.reserve, block=store.block_provider)
    gt = google or GoogleTrends(reserve=store.reserve,block=store.block_provider)

    def task(source, region, kind, category, query, fetch):
        nonlocal completed
        try:
            rows = fetch()
            count = store.save(run_id, source, region, kind, category, query, rows)
            completed += 1
            log.info("Saved %s %s %s (%s items)", source, region, kind, count)
        except Exception as exc:
            # Only provider-owned messages are safe; unknown errors can include secrets.
            from .providers import ProviderError
            message = str(exc) if isinstance(exc, ProviderError) else type(exc).__name__
            errors.append(dict(source=source, region=region, kind=kind, category=category,
                               query=query, error=message))
            log.warning("%s %s %s failed: %s", source, region, kind, message)

    try:
        for region in settings.countries:
            if settings.api_key:
                for category in settings.categories:
                    task("youtube", region, "chart", category, "", lambda: yt.chart(region, category))
                for keyword in settings.keywords:
                    task("youtube", region, "keyword", settings.search_category, keyword,
                         lambda: yt.search(region, keyword, settings.search_category))
            if settings.google_enabled:
                task("google_trends", region, "trending", "0", "", lambda: gt.trending(region))
        if not settings.api_key:
            errors.append({"source": "youtube", "error": "YOUTUBE_API_KEY not configured; skipped"})
    finally:
        status = "partial" if errors and completed else "failed" if errors or not completed else "success"
        counts = dict(yt.calls)
        if isinstance(getattr(gt,"calls",None),int): counts["google"]=gt.calls
        store.finish(run_id, status, errors, counts)
        if youtube is None:
            yt.close()
        if google is None:
            gt.close()
        store.prune()
    return {"run_id": run_id, "status": status, "completed_scopes": completed,
            "errors": errors, "request_counts": counts}
