"""Console entry point for the loopback FastAPI service."""

from __future__ import annotations

import logging

import uvicorn

from ..services.runtime import RuntimeConfig
from .app import create_app


def main() -> None:
    runtime = RuntimeConfig.from_env()
    logging.basicConfig(
        level=getattr(logging, runtime.log_level, logging.INFO),
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
    )
    app = create_app(runtime)
    uvicorn.run(
        app,
        host=runtime.api_host,
        port=runtime.api_port,
        log_level=runtime.log_level.lower(),
        access_log=False,
    )


if __name__ == "__main__":
    main()
