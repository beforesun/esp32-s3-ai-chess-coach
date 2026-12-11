"""Run the coach on this laptop or on a Raspberry Pi 5."""

from __future__ import annotations

import logging

import uvicorn

from chess_coach.config import load_config


def main() -> None:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s %(message)s")
    config = load_config()
    uvicorn.run(
        "chess_coach.app:app",
        host=config.server_host,
        port=config.server_port,
        reload=False,
    )


if __name__ == "__main__":
    main()
