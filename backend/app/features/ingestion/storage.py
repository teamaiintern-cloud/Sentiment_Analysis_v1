"""Local disk storage for raw uploaded CSV & JSON files.

Hybrid Storage Rule (Supabase Free Tier safe):
- Raw uploaded CSV and JSON files are persisted strictly on local disk under
  `backend/storage/uploads/<timestamp>_<uuid8>_<sanitized_filename>`.
- Only file metadata (file_name, file_size, file_path, row_counts) and the
  extracted/redacted feedback text are stored in Supabase PostgreSQL.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from app.core.config import BACKEND_ROOT, get_settings

SAFE_FILENAME_RE = re.compile(r"[^A-Za-z0-9._\-]+")


@dataclass
class LocalFileMeta:
    file_name: str
    file_size: int
    file_path: str
    absolute_path: str


def _sanitize_filename(filename: str | None, fallback_ext: str) -> str:
    raw = Path(filename or f"upload.{fallback_ext}").name
    cleaned = SAFE_FILENAME_RE.sub("_", raw).strip("._")
    if not cleaned:
        cleaned = f"upload.{fallback_ext}"
    if "." not in cleaned:
        cleaned = f"{cleaned}.{fallback_ext}"
    return cleaned[:120]


def save_upload_file(filename: str | None, payload: bytes, fallback_ext: str = "csv") -> LocalFileMeta:
    uploads_dir = get_settings().uploads_path()
    safe_name = _sanitize_filename(filename, fallback_ext)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    stored_name = f"{stamp}_{uuid4().hex[:8]}_{safe_name}"
    target = uploads_dir / stored_name
    target.write_bytes(payload)
    try:
        rel_path = str(target.relative_to(BACKEND_ROOT)).replace("\\", "/")
    except ValueError:
        rel_path = str(target).replace("\\", "/")
    return LocalFileMeta(
        file_name=safe_name,
        file_size=len(payload),
        file_path=rel_path,
        absolute_path=str(target),
    )


def delete_local_file(file_path: str | None) -> bool:
    if not file_path:
        return False
    candidate = Path(file_path)
    if not candidate.is_absolute():
        candidate = BACKEND_ROOT / candidate
    try:
        if candidate.is_file():
            candidate.unlink()
            return True
    except OSError:
        return False
    return False
