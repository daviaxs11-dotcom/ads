import logging
from logging.handlers import RotatingFileHandler

from modules.catalog_sync import LOGS, run_forever

LOGS.mkdir(parents=True, exist_ok=True)

handler = RotatingFileHandler(
    LOGS / "catalog_sync.log",
    maxBytes=2_000_000,
    backupCount=3,
    encoding="utf-8",
)

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    handlers=[handler, logging.StreamHandler()],
)

if __name__ == "__main__":
    run_forever()
