"""Filesystem locations used by local development and Docker deployments."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class ProjectPaths:
    """Resolved project and runtime data directories.

    Constructing this object does not create directories. Services call
    :meth:`ensure_runtime_dirs` during startup, keeping imports side-effect free.
    """

    root: Path
    data: Path
    uploads: Path
    parsed: Path
    exports: Path
    indexes: Path

    @classmethod
    def from_root(cls, root: Path, data_dir: str | Path = "data") -> ProjectPaths:
        resolved_root = root.resolve()
        requested_data = Path(data_dir)
        resolved_data = (
            requested_data.resolve()
            if requested_data.is_absolute()
            else (resolved_root / requested_data).resolve()
        )
        return cls(
            root=resolved_root,
            data=resolved_data,
            uploads=resolved_data / "uploads",
            parsed=resolved_data / "parsed",
            exports=resolved_data / "exports",
            indexes=resolved_data / "indexes",
        )

    def ensure_runtime_dirs(self) -> None:
        """Create only the known runtime directories."""

        for path in (
            self.data,
            self.uploads,
            self.parsed,
            self.exports,
            self.indexes,
        ):
            path.mkdir(parents=True, exist_ok=True)
