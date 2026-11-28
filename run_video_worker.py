#!/usr/bin/env python3
"""Worker de vídeo independente do Streamlit."""
import logging
import sys
from modules.db import init_db
from modules.video_worker import dry_run, process_cycle, run_forever

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[logging.StreamHandler(sys.stdout)],
)

if __name__ == "__main__":
    init_db()
    if "--dry-run" in sys.argv:
        dry_run()
    elif "--once" in sys.argv:
        print(process_cycle())
    else:
        run_forever(interval=60)
