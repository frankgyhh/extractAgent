"""Central logging configuration for services and command-line entry points."""

from __future__ import annotations

import logging
import os

DEFAULT_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s [%(processName)s] %(message)s"


def configure_logging(level: str | None = None) -> None:
    """Configure application logging once.

    Libraries import this module without changing global logging. Executable
    entry points call this function explicitly so tests and embedding hosts keep
    control of their own logging setup.
    """

    environment_level = os.getenv("CHEMEXTRACT_LOG_LEVEL") or "INFO"
    selected_level = (level or environment_level).upper()
    numeric_level = getattr(logging, selected_level, logging.INFO)
    logging.basicConfig(level=numeric_level, format=DEFAULT_LOG_FORMAT, force=True)
