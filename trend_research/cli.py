import argparse
import json
import logging
from datetime import datetime, timezone

from .collector import collect
from .config import load_settings
from .storage import Store


def main():
    parser = argparse.ArgumentParser(prog="trend-research")
    parser.add_argument("command", choices=("init", "collect", "schedule", "prune", "worker"))
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    settings = load_settings()
    store = Store(settings)
    try:
        if args.command == "init":
            print("Database initialized")
        elif args.command == "prune":
            print(json.dumps({"deleted_batches": store.prune()}))
        elif args.command == "collect":
            result = collect(settings, store)
            print(json.dumps(result, ensure_ascii=False))
            if result["status"] != "success":
                raise SystemExit(1)
        elif args.command == "worker":
            from .managed_worker import serve
            serve(store)
        else:
            from apscheduler.schedulers.blocking import BlockingScheduler
            scheduler = BlockingScheduler(timezone="UTC")
            scheduler.add_job(collect, "interval", minutes=settings.interval_minutes,
                              args=[settings, store], max_instances=1, coalesce=True,
                              next_run_time=datetime.now(timezone.utc), misfire_grace_time=60)
            scheduler.add_job(store.prune, "interval", minutes=15, max_instances=1, coalesce=True)
            try:
                scheduler.start()
            except (KeyboardInterrupt, SystemExit):
                if scheduler.running:
                    scheduler.shutdown(wait=True)
    finally:
        store.close()


if __name__ == "__main__":
    main()
