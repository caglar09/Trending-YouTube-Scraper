"""Deterministic browser-test fixture, never use with a production database."""
import time
from sqlalchemy import update
from trend_research.config import load_settings
from trend_research.storage import Store, batches

store = Store(load_settings())
try:
    for age, title in [(3600, "Older fixture"), (0, "Latest fixture")]:
        run = store.start()
        store.save(run, "youtube", "TR", "chart", "0", "", [
            {"video_id": "abcdefghijk", "title": title, "channel_title": "Fixture channel", "channel_id":"UCabcdefghijklmnopqrstuv", "channel":{"subscriber_count":123,"view_count":4567},
             "view_count": 1234, "like_count": None, "comment_count": 7, "category_id": "20"}
        ])
        store.finish(run, "success", [], {"list": 2, "search": 0})
        with store.engine.begin() as c:
            c.execute(update(batches).where(batches.c.run_id == run).values(
                collected_at=int(time.time()) - age))
    run = store.start()
    store.save(run, "google_trends", "TR", "trending", "0", "", [
        {"keyword": "Fixture search", "approx_traffic": "20K+"}
    ])
    store.finish(run, "success", [], {"list": 0, "search": 0})
finally:
    store.close()
