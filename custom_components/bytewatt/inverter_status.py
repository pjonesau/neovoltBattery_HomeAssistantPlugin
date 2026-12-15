"""Per-inverter cloud status and firmware, parsed from the portal's system pages.

Two paged endpoints list every inverter on the account (verified 2026-12 on
a customer account, Bearer token only):

- ``api/stable/essSystemData/getSystemPage`` rows carry ``emsStatus``
  (only "Normal" has been seen), ``lastUploadtime`` (UTC,
  ``YYYY-MM-DD HH:MM:SS``; ``lastUploadtimeLocal`` is the site's local time),
  ``parallelGridMode``, ``minv`` (model), ``emsVersion`` and ``invVersion``.
- ``api/stable/home/getSystemPage`` rows carry ``bmsVersion``.

Rows also hold the account username, installer and licence number; nothing
here keeps or logs those. No Home Assistant imports, so the tests can run
these helpers without a running instance.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Iterable, List, Optional

from .stacks import detect_roles

STATUS_NORMAL = "normal"

# A healthy inverter uploaded 3-5 minutes before the check in the one sample
# taken; three times that before calling it silent.
UPLOAD_STALE_AFTER = timedelta(minutes=15)

UPLOAD_TIME_FORMAT = "%Y-%m-%d %H:%M:%S"

# (display label, key) in the order shown in the device's firmware string.
FIRMWARE_PARTS = (
    ("EMS", "ems_version"),
    ("BMS", "bms_version"),
    ("Inverter", "inverter_version"),
)


def _clean_str(value: Any) -> Optional[str]:
    """Return a stripped non-empty string, or None."""
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def parse_upload_time(raw: Any) -> Optional[datetime]:
    """Parse ``lastUploadtime`` (UTC, no zone marker) into an aware datetime."""
    text = _clean_str(raw)
    if text is None:
        return None
    try:
        return datetime.strptime(text, UPLOAD_TIME_FORMAT).replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _rows(rows: Iterable[Any]) -> List[Dict[str, Any]]:
    return [row for row in rows or [] if isinstance(row, dict) and row.get("sysSn")]


def parse_status_rows(rows: Iterable[Any]) -> Dict[str, Dict[str, Any]]:
    """Map sysSn -> status, role, last upload, model and EMS/inverter firmware."""
    valid = _rows(rows)
    roles = detect_roles(valid)
    inverters: Dict[str, Dict[str, Any]] = {}
    for row in valid:
        sys_sn = str(row["sysSn"])
        inverters[sys_sn] = {
            "status": _clean_str(row.get("emsStatus")),
            "role": roles.get(row["sysSn"]),
            "last_upload": parse_upload_time(row.get("lastUploadtime")),
            "model": _clean_str(row.get("minv")),
            "ems_version": _clean_str(row.get("emsVersion")),
            "inverter_version": _clean_str(row.get("invVersion")),
        }
    return inverters


def parse_bms_versions(rows: Iterable[Any]) -> Dict[str, str]:
    """Map sysSn -> bmsVersion, leaving out rows without one."""
    versions: Dict[str, str] = {}
    for row in _rows(rows):
        version = _clean_str(row.get("bmsVersion"))
        if version is not None:
            versions[str(row["sysSn"])] = version
    return versions


def problem_reasons(
    status: Optional[str],
    last_upload: Optional[datetime],
    now: datetime,
    stale_after: timedelta = UPLOAD_STALE_AFTER,
) -> Optional[List[str]]:
    """List what is wrong with one inverter: empty means fine, None means unknown.

    Any status other than "Normal" counts, not just a known list of bad
    values: the portal's other status strings have never been seen, and an
    unrecognised one must not hide a fault.
    """
    if status is None and last_upload is None:
        return None
    reasons: List[str] = []
    if status is not None and status.lower() != STATUS_NORMAL:
        reasons.append(f"status {status}")
    if last_upload is not None:
        silent = now - last_upload
        if silent > stale_after:
            reasons.append(f"no upload for {int(silent.total_seconds() // 60)} min")
    return reasons


def firmware_string(inverter: Dict[str, Any]) -> Optional[str]:
    """Join the known firmware versions for the device page, e.g. "EMS V9 · BMS V1"."""
    parts = [
        f"{label} {inverter[key]}" for label, key in FIRMWARE_PARTS if inverter.get(key)
    ]
    return " · ".join(parts) or None
