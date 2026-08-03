"""Bounded, content-addressed PDF upload handling."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path

from fastapi import HTTPException, UploadFile, status

from chemextract.core import ProjectPaths
from chemextract.database import PaperUpload

_ALLOWED_CONTENT_TYPES = {None, "", "application/pdf", "application/octet-stream"}
_PDF_MAGIC = b"%PDF-"
_READ_SIZE = 1024 * 1024


@dataclass(frozen=True, slots=True)
class StoredUpload:
    upload: PaperUpload
    already_on_disk: bool


async def store_pdf_upload(
    file: UploadFile,
    *,
    paths: ProjectPaths,
    max_bytes: int,
) -> StoredUpload:
    """Validate and place one PDF under a content-addressed server name."""

    file_name = Path(file.filename or "").name
    if not file_name or Path(file_name).suffix.lower() != ".pdf":
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Only .pdf files are accepted")
    if file.content_type not in _ALLOWED_CONTENT_TYPES:
        raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "Invalid PDF content type")

    paths.ensure_runtime_dirs()
    digest = sha256()
    total = 0
    prefix = b""
    try:
        while chunk := await file.read(_READ_SIZE):
            total += len(chunk)
            if total > max_bytes:
                raise HTTPException(
                    status.HTTP_413_CONTENT_TOO_LARGE,
                    f"PDF exceeds the {max_bytes}-byte upload limit",
                )
            if len(prefix) < len(_PDF_MAGIC):
                prefix = (prefix + chunk)[: len(_PDF_MAGIC)]
            digest.update(chunk)
        if total == 0 or prefix != _PDF_MAGIC:
            raise HTTPException(status.HTTP_415_UNSUPPORTED_MEDIA_TYPE, "File is not a PDF")

        file_sha256 = digest.hexdigest()
        paper_id = f"paper-{file_sha256}"
        final_path = paths.uploads / f"{paper_id}.pdf"
        already_on_disk = final_path.exists()
        valid_existing_file = already_on_disk and _sha256_file(final_path) == file_sha256
        if not valid_existing_file:
            await file.seek(0)
            try:
                mode = "wb" if already_on_disk else "xb"
                with final_path.open(mode) as destination:
                    while chunk := await file.read(_READ_SIZE):
                        destination.write(chunk)
            except FileExistsError:
                # A concurrent request with the same full SHA-256 created the
                # target. Writing identical bytes is safe and repairs a file
                # left incomplete before its MySQL registration.
                await file.seek(0)
                with final_path.open("wb") as destination:
                    while chunk := await file.read(_READ_SIZE):
                        destination.write(chunk)
            if _sha256_file(final_path) != file_sha256:
                raise HTTPException(
                    status.HTTP_503_SERVICE_UNAVAILABLE,
                    "PDF storage verification failed; retry the upload",
                )
            already_on_disk = False
        return StoredUpload(
            upload=PaperUpload(
                paper_id=paper_id,
                file_name=file_name,
                source_path=str(final_path),
                file_sha256=file_sha256,
            ),
            already_on_disk=already_on_disk,
        )
    finally:
        await file.close()


def _sha256_file(path: Path) -> str:
    digest = sha256()
    with path.open("rb") as source:
        while chunk := source.read(_READ_SIZE):
            digest.update(chunk)
    return digest.hexdigest()
