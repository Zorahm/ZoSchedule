"""Точка входа Telegram-воркера: `python -m app.relay`."""

from __future__ import annotations

import asyncio
import logging
import sys

from app.relay.worker import RelayWorker, load_worker_config


def main() -> None:
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[union-attr]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    config = load_worker_config()
    asyncio.run(RelayWorker(config).run())


if __name__ == "__main__":
    main()
