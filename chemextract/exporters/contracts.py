"""Stable result-artifact identities shared by Worker and API."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from hashlib import sha256
from pathlib import Path

from chemextract.core import ProjectPaths


class ExportFormat(StrEnum):
    JSON = "json"
    XLSX = "xlsx"


@dataclass(frozen=True, slots=True)
class ExportPaths:
    directory: Path
    json: Path
    xlsx: Path

    def for_format(self, export_format: ExportFormat) -> Path:
        return self.json if export_format == ExportFormat.JSON else self.xlsx


@dataclass(frozen=True, slots=True)
class ExportArtifacts:
    task_id: str
    source_fingerprint: str
    paths: ExportPaths


def export_paths(paths: ProjectPaths, task_id: str) -> ExportPaths:
    """Map an untrusted task ID to a server-controlled artifact directory."""

    fingerprint = sha256(task_id.encode("utf-8")).hexdigest()
    directory = paths.exports / fingerprint
    return ExportPaths(
        directory=directory,
        json=directory / "results.json",
        xlsx=directory / "results.xlsx",
    )
