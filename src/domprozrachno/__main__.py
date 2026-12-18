import asyncio
import sys
from socket import socket

import structlog
import uvicorn
from fastapi import FastAPI
from pydantic import ValidationError

from .app import create_app
from .config import Settings, get_settings
from .logging import configure_logging


class DrainableServer(uvicorn.Server):
    def __init__(self, app: FastAPI, config: uvicorn.Config):
        super().__init__(config)
        self.app = app

    async def shutdown(self, servers: list[socket] | None = None) -> None:
        self.app.state.draining = True
        await asyncio.sleep(0.5)
        await super().shutdown(servers)


def main() -> int:
    try:
        settings = get_settings()
    except ValidationError as error:
        configure_logging("error")
        issues = [
            {
                "field": str(item["loc"][0]).upper()
                if item["loc"] and item["loc"][0] in Settings.model_fields
                else "unknown",
                "reason": item["type"],
            }
            for item in error.errors(include_input=False, include_url=False)
        ]
        structlog.get_logger("domprozrachno").error("configuration_invalid", issues=issues)
        return 2

    try:
        app = create_app(settings)
    except ValueError as error:
        configure_logging("error")
        structlog.get_logger("domprozrachno").error("configuration_invalid", detail=str(error))
        return 2
    structlog.get_logger("domprozrachno").info(
        "service_starting", port=settings.port, version=settings.app_version
    )
    server = DrainableServer(
        app,
        uvicorn.Config(
            app,
            host=str(settings.host),
            port=settings.port,
            access_log=False,
            log_config=None,
            timeout_graceful_shutdown=8,
        ),
    )
    server.run()
    return 0


if __name__ == "__main__":
    sys.exit(main())
