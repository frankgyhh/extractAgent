"""Executable ASGI server entry point."""

from __future__ import annotations

import uvicorn

from chemextract.core import Settings, configure_logging


def main() -> None:
    settings = Settings()
    configure_logging(settings.log_level)
    uvicorn.run(
        "chemextract.api.app:app",
        host=settings.api_host,
        port=settings.api_port,
        reload=settings.environment == "development",
    )


if __name__ == "__main__":
    main()
