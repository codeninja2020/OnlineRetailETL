#Scheduled cron
#
from __future__ import annotations

import os
import shutil
import sqlite3
import time
from datetime import datetime, timezone
from pathlib import Path
import traceback

from datamodels import (
    build_clean_df,
    build_models,
    load_existing_invoices,
    persist_models_append,
    DB_PATH,
)
from update_transactions import apply_cancellations

# checks within the final
BASE_DIR = Path(__file__).resolve().parent
PROCESSED_DIR = BASE_DIR / "processed"
LOG_PATH = Path(__file__).with_name("scheduled_processing.log")


def log_message(message: str) -> None:
    timestamp = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
    line = f"[{timestamp}] {message}"
    print(line, flush=True)
    with LOG_PATH.open("a", encoding="utf-8") as log_file:
        log_file.write(line + "\n")


def discover_new_files() -> list[Path]:
    candidates = []
    for path in BASE_DIR.glob("*.xlsx"):
        # Skip temp/lock files
        if path.name.startswith("~$"):
            continue
        # Skip the baseline source file
        if path.name == "onlineretail.xlsx":
            continue
        # Skip already processed
        if (PROCESSED_DIR / path.name).exists():
            continue
        candidates.append(path)
    return sorted(candidates)


def process_file(path: Path) -> None:
    log_message(f"Processing new Excel file: {path.name}")
    clean_df = build_clean_df(path)
    models = build_models(clean_df)

    with sqlite3.connect(DB_PATH) as conn:
        existing_invoices = load_existing_invoices(conn)
        persist_models_append(models, conn, existing_invoices)
        apply_cancellations(DB_PATH)

    PROCESSED_DIR.mkdir(exist_ok=True)
    ts_suffix = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    dest = PROCESSED_DIR / f"{path.stem}_{ts_suffix}{path.suffix}"
    shutil.move(str(path), dest)
    log_message(f"Moved processed file to {dest}")


def main() -> None:
    interval_minutes_int = 1 #set to 1 minute for testing
    interval_minutes = os.getenv("SCHEDULE_INTERVAL_MINUTES", f"{interval_minutes_int}")
    try:
        interval_minutes_int = int(interval_minutes)
    except ValueError:
        interval_minutes_int = 1
    interval_seconds = max(interval_minutes_int, 1) * 60  #make 3600 for hours

    log_message(f"Starting scheduler | interval {interval_minutes_int} minute(s)")
    try:
        while True:
            try:
                new_files = discover_new_files()
                if not new_files:
                    log_message("No new files found.")
                for path in new_files:
                    try:
                        process_file(path)
                    except Exception as exc:
                        log_message(f"Error processing {path.name}: {exc}")
                        log_message(traceback.format_exc())
                        continue
            except Exception as exc:
                log_message(f"Loop error: {exc}")
                log_message(traceback.format_exc())

            log_message(f"Sleeping for {interval_minutes_int} minute(s)...")
            time.sleep(interval_seconds)
    except KeyboardInterrupt:
        log_message("Scheduled watcher stopped.")


if __name__ == "__main__":
    main()
