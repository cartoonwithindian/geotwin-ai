"""Safe file storage for authorized documents and generated models.

Uploads are size-capped while streaming, hashed, stored under a random
per-document directory and served only through authenticated routes. Filenames
never participate in filesystem paths.
"""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass
from pathlib import Path
from uuid import uuid4

from fastapi import UploadFile

from core.config import Settings
from core.domain import new_id
from core.errors import (
    InvalidInputError,
    PayloadTooLargeError,
    StorageError,
    UnsupportedMediaTypeError,
)
from core.security import ensure_within, sanitize_filename

_CHUNK = 1024 * 1024
_PDF_MAGIC = b"%PDF-"


@dataclass
class StoredUpload:
    document_id: str
    filename: str
    stored_filename: str
    content_type: str
    size_bytes: int
    sha256: str
    storage_path: str


async def store_document(
    settings: Settings,
    project_id: str,
    upload: UploadFile,
    *,
    document_id: str | None = None,
) -> StoredUpload:
    """Persist an authorized PDF. Only real PDF content (magic bytes) is accepted."""
    settings.ensure_directories()
    filename = sanitize_filename(upload.filename or "document.pdf")
    limit = settings.max_upload_mb * 1024 * 1024
    content = await _read_limited(upload, limit)
    if not content:
        raise InvalidInputError("The uploaded document is empty.")
    if not content.startswith(_PDF_MAGIC):
        raise UnsupportedMediaTypeError(
            "Only PDF architectural documents are accepted (missing %PDF- header)."
        )
    identifier = document_id or new_id()
    sha256 = hashlib.sha256(content).hexdigest()
    directory = settings.uploads_dir / project_id / identifier
    directory.mkdir(parents=True, exist_ok=True)
    target = ensure_within(settings.uploads_dir, directory / "original.pdf")
    temporary = target.with_suffix(".pdf.part")

    def _write() -> None:
        try:
            temporary.write_bytes(content)
            temporary.replace(target)
        except OSError as exc:
            temporary.unlink(missing_ok=True)
            raise StorageError("The uploaded document could not be stored.") from exc

    await asyncio.to_thread(_write)
    return StoredUpload(
        document_id=identifier,
        filename=filename,
        stored_filename="original.pdf",
        content_type="application/pdf",
        size_bytes=len(content),
        sha256=sha256,
        storage_path=str(target),
    )


async def store_model_artifact(
    settings: Settings, upload: UploadFile, *, max_bytes: int | None = None
) -> bytes:
    """Read a GLB upload with a hard byte cap. Structure validation follows."""
    limit = max_bytes or settings.max_model_upload_mb * 1024 * 1024
    content = await _read_limited(upload, limit, label="model")
    if not content:
        raise InvalidInputError("The uploaded model file is empty.")
    return content


async def _read_limited(upload: UploadFile, limit: int, *, label: str = "upload") -> bytes:
    chunks: list[bytes] = []
    size = 0
    while True:
        chunk = await upload.read(_CHUNK)
        if not chunk:
            break
        size += len(chunk)
        if size > limit:
            raise PayloadTooLargeError(
                f"The {label} exceeds the allowed size of {limit // (1024 * 1024)} MiB."
            )
        chunks.append(chunk)
    return b"".join(chunks)


def resolve_document_path(settings: Settings, storage_path: str) -> Path:
    """Resolve a stored document path and ensure it stays inside the upload root."""
    if not storage_path:
        raise StorageError("The document has no stored path.")
    path = ensure_within(settings.uploads_dir, Path(storage_path))
    if not path.is_file():
        raise StorageError("The stored document file is missing.")
    return path


def scratch_path(settings: Settings, suffix: str = ".glb") -> Path:
    """Temporary path inside the managed data directory (never /tmp)."""
    directory = settings.data_dir / "scratch" / uuid4().hex
    directory.mkdir(parents=True, exist_ok=True)
    return directory / f"upload{suffix}"
