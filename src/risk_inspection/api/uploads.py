"""上传 Excel 固定槽位管理：仅保存临时文件并在下次上传同类文件时原子替换。"""

from __future__ import annotations

import json
import os
import threading
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Literal

from .schemas import ApiError

UploadSlot = Literal["project_ledger", "small_purchase"]

_SLOT_FILENAMES: dict[UploadSlot, str] = {
    "project_ledger": "project_ledger.xlsx",
    "small_purchase": "small_purchase.xlsx",
}


@dataclass
class UploadedFileInfo:
    slot: UploadSlot
    original_filename: str
    stored_path: str
    size_bytes: int
    updated_at: str


class UploadSlotStore:
    """管理两份上传台账的固定临时文件，仅在用户上传时覆盖替换。"""

    def __init__(self, upload_dir: str | Path) -> None:
        self.upload_dir = Path(upload_dir)
        self._slot_locks: dict[UploadSlot, threading.Lock] = {
            "project_ledger": threading.Lock(),
            "small_purchase": threading.Lock(),
        }
        self._meta_lock = threading.Lock()

    @staticmethod
    def validate_xlsx(filename: str | None, content: bytes, label: str) -> str:
        clean_name = Path(filename or "").name.strip()
        if not clean_name.lower().endswith(".xlsx"):
            raise ApiError(
                400,
                40002,
                f"{label}仅支持 .xlsx 格式文件（收到：{filename or '未命名'}）",
            )
        if not content:
            raise ApiError(400, 40002, f"{label}上传文件内容为空")
        return clean_name

    def save(
        self, slot: UploadSlot, original_filename: str | None, content: bytes
    ) -> UploadedFileInfo:
        label = "项目台账" if slot == "project_ledger" else "零星采购明细"
        clean_name = self.validate_xlsx(original_filename, content, label)
        target_name = _SLOT_FILENAMES[slot]
        self.upload_dir.mkdir(parents=True, exist_ok=True)
        target_path = self.upload_dir / target_name
        part_path = self.upload_dir / f".{target_name}.part.{threading.get_ident()}"

        with self._slot_locks[slot]:
            try:
                part_path.write_bytes(content)
                os.replace(part_path, target_path)
            finally:
                if part_path.exists():
                    part_path.unlink(missing_ok=True)

        info = UploadedFileInfo(
            slot=slot,
            original_filename=clean_name,
            stored_path=str(target_path),
            size_bytes=len(content),
            updated_at=datetime.now().isoformat(timespec="seconds"),
        )
        self._update_metadata(slot, info)
        return info

    def read_bytes(self, slot: UploadSlot) -> tuple[bytes, UploadedFileInfo] | None:
        target_path = self.upload_dir / _SLOT_FILENAMES[slot]
        with self._slot_locks[slot]:
            if not target_path.exists():
                return None
            data = target_path.read_bytes()
        meta = self._read_metadata().get(slot)
        info = UploadedFileInfo(
            slot=slot,
            original_filename=(
                str(meta.get("original_filename", target_path.name))
                if meta
                else target_path.name
            ),
            stored_path=str(target_path),
            size_bytes=len(data),
            updated_at=(
                str(meta.get("updated_at", ""))
                if meta
                else datetime.fromtimestamp(target_path.stat().st_mtime).isoformat(
                    timespec="seconds"
                )
            ),
        )
        return data, info

    def list_slots(self) -> dict[str, dict[str, Any]]:
        meta = self._read_metadata()
        out: dict[str, dict[str, Any]] = {}
        for slot, filename in _SLOT_FILENAMES.items():
            target_path = self.upload_dir / filename
            with self._slot_locks[slot]:
                exists = target_path.exists()
                size = target_path.stat().st_size if exists else 0
                mtime = (
                    datetime.fromtimestamp(target_path.stat().st_mtime).isoformat(
                        timespec="seconds"
                    )
                    if exists
                    else None
                )
            slot_meta = meta.get(slot, {})
            out[slot] = {
                "exists": exists,
                "stored_path": str(target_path),
                "original_filename": slot_meta.get("original_filename", filename if exists else None),
                "size_bytes": size if exists else 0,
                "updated_at": slot_meta.get("updated_at", mtime) if exists else None,
            }
        return out

    def _metadata_path(self) -> Path:
        return self.upload_dir / "metadata.json"

    def _read_metadata(self) -> dict[str, dict[str, Any]]:
        path = self._metadata_path()
        with self._meta_lock:
            if not path.exists():
                return {}
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                return data if isinstance(data, dict) else {}
            except (OSError, json.JSONDecodeError):
                return {}

    def _update_metadata(self, slot: UploadSlot, info: UploadedFileInfo) -> None:
        path = self._metadata_path()
        part = self.upload_dir / f".metadata.json.part.{threading.get_ident()}"
        with self._meta_lock:
            current: dict[str, Any] = {}
            if path.exists():
                try:
                    loaded = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(loaded, dict):
                        current = loaded
                except (OSError, json.JSONDecodeError):
                    current = {}
            current[slot] = asdict(info)
            try:
                part.write_text(
                    json.dumps(current, ensure_ascii=False, indent=2),
                    encoding="utf-8",
                )
                os.replace(part, path)
            finally:
                if part.exists():
                    part.unlink(missing_ok=True)
