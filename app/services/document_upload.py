"""Hardened multipart document upload validation and temporary-file cleanup (Phase 8)."""

from __future__ import annotations

import base64
import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import PurePosixPath
from uuid import uuid4

from fastapi import UploadFile

from app.schemas.document import ALLOWED_FILE_EXTENSIONS

_SAFE_DOC_ID_RE = re.compile(r"^[A-Za-z0-9_.-]{1,64}$")
_CHUNK_SIZE = 65_536

_EXPECTED_MIME_BY_EXT: dict[str, set[str]] = {
    ".pdf": {"application/pdf"},
    ".png": {"image/png"},
    ".jpg": {"image/jpeg", "image/jpg"},
    ".jpeg": {"image/jpeg", "image/jpg"},
    ".txt": {"text/plain"},
    ".json": {"application/json", "text/json", "text/plain"},
}

_CANONICAL_MIME_BY_EXT: dict[str, str] = {
    ".pdf": "application/pdf",
    ".png": "image/png",
    ".jpg": "image/jpeg",
    ".jpeg": "image/jpeg",
    ".txt": "text/plain",
    ".json": "application/json",
}


class DocumentUploadError(Exception):
    """Standardized validation/size error for multipart document uploads."""

    def __init__(
        self,
        *,
        code: str,
        message: str,
        http_status: int = 422,
        field: str | None = "file",
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.field = field


@dataclass(frozen=True)
class PreparedUploadedDocument:
    """Validated upload payload ready for downstream Document AI adapter dispatch."""

    document_id: str
    filename: str
    content_type: str
    byte_size: int
    content_payload: str


def _validate_filename(raw_filename: str | None) -> tuple[str, str]:
    if not raw_filename or not raw_filename.strip():
        raise DocumentUploadError(
            code="INVALID_FILENAME",
            message="Uploaded file must include a non-empty filename.",
        )
    cleaned = raw_filename.strip()
    if "\x00" in cleaned or "/" in cleaned or "\\" in cleaned or ".." in cleaned:
        raise DocumentUploadError(
            code="INVALID_FILENAME",
            message="Filename must not contain path separators, null bytes, or traversal segments.",
        )
    if len(cleaned) > 128:
        raise DocumentUploadError(
            code="INVALID_FILENAME",
            message="Filename exceeds maximum length of 128 characters.",
        )
    suffix = PurePosixPath(cleaned).suffix.lower()
    if suffix not in ALLOWED_FILE_EXTENSIONS:
        raise DocumentUploadError(
            code="UNSUPPORTED_FILE_TYPE",
            message=(
                f"Unsupported file extension '{suffix or '(none)'}'. "
                f"Allowed extensions: {sorted(ALLOWED_FILE_EXTENSIONS)}."
            ),
        )
    return cleaned, suffix


def _validate_magic_and_decode(
    *,
    suffix: str,
    declared_mime: str | None,
    raw_bytes: bytes,
) -> tuple[str, str]:
    normalized_mime = (declared_mime or "").split(";", 1)[0].strip().lower()
    allowed_mimes = _EXPECTED_MIME_BY_EXT[suffix]
    if normalized_mime and normalized_mime != "application/octet-stream":
        if normalized_mime not in allowed_mimes:
            raise DocumentUploadError(
                code="UNSUPPORTED_FILE_TYPE",
                message=(
                    f"Declared MIME type '{normalized_mime}' does not match '{suffix}'."
                ),
            )

    canonical_mime = _CANONICAL_MIME_BY_EXT[suffix]

    if suffix == ".pdf":
        header_window = raw_bytes[:1024].lstrip()
        if not header_window.startswith(b"%PDF-"):
            raise DocumentUploadError(
                code="INVALID_DOCUMENT_CONTENT",
                message="Uploaded '.pdf' file does not contain a valid '%PDF-' header signature.",
            )
        return canonical_mime, "base64:" + base64.b64encode(raw_bytes).decode("ascii")

    if suffix == ".png":
        if not raw_bytes.startswith(b"\x89PNG\r\n\x1a\n"):
            raise DocumentUploadError(
                code="INVALID_DOCUMENT_CONTENT",
                message="Uploaded '.png' file does not contain a valid PNG signature.",
            )
        return canonical_mime, "base64:" + base64.b64encode(raw_bytes).decode("ascii")

    if suffix in {".jpg", ".jpeg"}:
        if not raw_bytes.startswith(b"\xff\xd8\xff"):
            raise DocumentUploadError(
                code="INVALID_DOCUMENT_CONTENT",
                message="Uploaded JPEG file does not contain a valid JPEG signature.",
            )
        return canonical_mime, "base64:" + base64.b64encode(raw_bytes).decode("ascii")

    # Text / JSON validation (no NUL bytes, valid UTF-8, non-blank)
    if b"\x00" in raw_bytes:
        raise DocumentUploadError(
            code="INVALID_DOCUMENT_CONTENT",
            message=f"Uploaded '{suffix}' file contains binary null bytes.",
        )
    try:
        text_content = raw_bytes.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise DocumentUploadError(
            code="INVALID_DOCUMENT_CONTENT",
            message=f"Uploaded '{suffix}' file must be valid UTF-8 text.",
        ) from exc

    if not text_content.strip():
        raise DocumentUploadError(
            code="EMPTY_UPLOAD",
            message="Uploaded text document must not be blank.",
        )

    if suffix == ".json":
        try:
            json.loads(text_content)
        except ValueError as exc:
            raise DocumentUploadError(
                code="INVALID_DOCUMENT_CONTENT",
                message="Uploaded '.json' file is not valid JSON.",
            ) from exc

    return canonical_mime, text_content


async def prepare_uploaded_document(
    *,
    upload: UploadFile,
    document_id: str | None,
    max_bytes: int,
) -> PreparedUploadedDocument:
    """Stream, size-cap, validate content/signature, and clean up temporary storage."""
    resolved_doc_id = (document_id or "").strip() or f"syn_up_{uuid4().hex[:10]}"
    if not _SAFE_DOC_ID_RE.match(resolved_doc_id):
        raise DocumentUploadError(
            code="VALIDATION_ERROR",
            message="document_id may only contain alphanumeric, '.', '_', or '-' characters (max 64).",
            field="document_id",
        )

    filename, suffix = _validate_filename(upload.filename)

    tmp_path: str | None = None
    total_bytes = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="wb",
            prefix="finai_upload_",
            suffix=suffix,
            delete=False,
        ) as tmp_file:
            tmp_path = tmp_file.name
            while True:
                chunk = await upload.read(_CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise DocumentUploadError(
                        code="UPLOAD_TOO_LARGE",
                        message=(
                            f"Uploaded file exceeds maximum allowed size of "
                            f"{max_bytes} bytes ({max_bytes // (1024 * 1024)} MiB)."
                        ),
                        http_status=413,
                    )
                tmp_file.write(chunk)

        if total_bytes == 0:
            raise DocumentUploadError(
                code="EMPTY_UPLOAD",
                message="Uploaded file is empty (0 bytes).",
            )

        with open(tmp_path, "rb") as handle:
            raw_bytes = handle.read()

        canonical_mime, content_payload = _validate_magic_and_decode(
            suffix=suffix,
            declared_mime=upload.content_type,
            raw_bytes=raw_bytes,
        )
        return PreparedUploadedDocument(
            document_id=resolved_doc_id,
            filename=filename,
            content_type=canonical_mime,
            byte_size=total_bytes,
            content_payload=content_payload,
        )
    finally:
        await upload.close()
        if tmp_path and os.path.exists(tmp_path):
            try:
                os.unlink(tmp_path)
            except OSError:
                pass
