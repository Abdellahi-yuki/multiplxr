import logging
import sys
from datetime import datetime, timezone


class Formatter(logging.Formatter):
    def format(self, record):
        ts = datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
        level = record.levelname.ljust(5)
        return f"{ts} [{level}] {record.getMessage()}"


def setup(level: str = "INFO") -> logging.Logger:
    root = logging.getLogger("multiplxr")
    root.setLevel(getattr(logging, level.upper(), logging.INFO))

    if not root.handlers:
        handler = logging.StreamHandler(sys.stderr)
        handler.setFormatter(Formatter())
        root.addHandler(handler)

    return root
