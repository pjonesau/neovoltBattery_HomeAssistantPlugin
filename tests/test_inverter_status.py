"""Tests for per-inverter cloud status and firmware.

Row shapes follow the portal's essSystemData/getSystemPage and
home/getSystemPage responses as read on 2026-12-16, with made-up serials.
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Optional

import pytest

pytest.importorskip("Crypto.Cipher")
pytest.importorskip("aiohttp")

try:
    from custom_components.bytewatt.api import neovolt_client
except ModuleNotFoundError as exc:
    pytest.skip(f"Module not installed in this environment: {exc.name}", allow_module_level=True)

from custom_components.bytewatt.inverter_status import (
    firmware_string,
    parse_bms_versions,
    parse_status_rows,
    parse_upload_time,
    problem_reasons,
)
from custom_components.bytewatt.stacks import ROLE_FOLLOWER, ROLE_HOST

HOST_SN = "HOSTSN0001"
FOLLOWER_SN = "FOLLOWERSN0001"
NOW = datetime(2026, 12, 15, 22, 31, 24, tzinfo=timezone.utc)

STATUS_ROWS = [
    {
        "sysSn": FOLLOWER_SN, "emsStatus": "Normal", "parallelGridMode": 2,
        "lastUploadtime": "2026-12-15 22:26:41", "lastUploadtimeLocal": "2026-12-16 08:26:38",
        "minv": "BW-INV-SPH5K", "emsVersion": "V9.00.70AD", "invVersion": "01000.270",
        "firmwareVersion": "V1.03", "username": "someone", "cobat": 9.6,
    },
    {
        "sysSn": HOST_SN, "emsStatus": "Normal", "parallelGridMode": 1,
        "lastUploadtime": "2026-12-15 22:28:25", "lastUploadtimeLocal": "2026-12-16 08:28:21",
        "minv": "BW-INV-SPH5K", "emsVersion": "V9.00.70AD", "invVersion": "01000.270",
        "firmwareVersion": "V1.03", "username": "someone", "cobat": 28.8,
    },
]
BMS_ROWS = [
    {"sysSn": FOLLOWER_SN, "bmsVersion": "V1.75", "installCompanyName": "x", "licNo": "y"},
    {"sysSn": HOST_SN, "bmsVersion": "V1.75", "installCompanyName": "x", "licNo": "y"},
]


# ---------------------------------------------------------------------------
# Pure helpers


def test_parse_upload_time_is_utc() -> None:
    assert parse_upload_time("2026-12-15 22:26:41") == datetime(
        2026, 12, 15, 22, 26, 41, tzinfo=timezone.utc
    )


@pytest.mark.parametrize("raw", [None, "", "  ", "yesterday", 1734300000, "2026-12-15T22:26:41Z"])
def test_parse_upload_time_rejects_other_shapes(raw: Any) -> None:
    assert parse_upload_time(raw) is None


def test_parse_status_rows_keeps_only_status_role_upload_and_firmware() -> None:
    inverters = parse_status_rows(STATUS_ROWS)
    assert set(inverters) == {HOST_SN, FOLLOWER_SN}
    assert inverters[HOST_SN] == {
        "status": "Normal",
        "role": ROLE_HOST,
        "last_upload": datetime(2026, 12, 15, 22, 28, 25, tzinfo=timezone.utc),
        "model": "BW-INV-SPH5K",
        "ems_version": "V9.00.70AD",
        "inverter_version": "01000.270",
    }
    assert inverters[FOLLOWER_SN]["role"] == ROLE_FOLLOWER


def test_parse_status_rows_skips_junk_and_tolerates_missing_fields() -> None:
    inverters = parse_status_rows([None, "row", {"emsStatus": "Normal"}, {"sysSn": "SOLO1"}])
    assert inverters == {
        "SOLO1": {
            "status": None, "role": None, "last_upload": None, "model": None,
            "ems_version": None, "inverter_version": None,
        }
    }


def test_parse_bms_versions_leaves_out_blank_versions() -> None:
    rows = BMS_ROWS + [{"sysSn": "OTHER", "bmsVersion": " "}, {"bmsVersion": "V9"}]
    assert parse_bms_versions(rows) == {FOLLOWER_SN: "V1.75", HOST_SN: "V1.75"}


def test_problem_reasons_normal_and_recent_is_no_problem() -> None:
    assert problem_reasons("Normal", NOW - timedelta(minutes=5), NOW) == []
    assert problem_reasons("NORMAL", None, NOW) == []


@pytest.mark.parametrize("status", ["Fault", "Offline", "Protection", "Abnormal", "something new"])
def test_problem_reasons_any_other_status_is_a_problem(status: str) -> None:
    assert problem_reasons(status, NOW, NOW) == [f"status {status}"]


def test_problem_reasons_silent_inverter_is_a_problem_even_if_normal() -> None:
    assert problem_reasons("Normal", NOW - timedelta(minutes=16), NOW) == ["no upload for 16 min"]
    assert problem_reasons("Normal", NOW - timedelta(minutes=15), NOW) == []


def test_problem_reasons_unknown_without_any_data() -> None:
    assert problem_reasons(None, None, NOW) is None


def test_firmware_string_joins_known_parts_in_order() -> None:
    inverter = {
        "ems_version": "V9.00.70AD", "bms_version": "V1.75", "inverter_version": "01000.270",
    }
    assert firmware_string(inverter) == "EMS V9.00.70AD · BMS V1.75 · Inverter 01000.270"
    assert firmware_string({"bms_version": "V1.75"}) == "BMS V1.75"
    assert firmware_string({}) is None


# ---------------------------------------------------------------------------
# Client: polling cadence and failure handling


class _Portal:
    """Stands in for NeovoltClient._async_get, answering the two system pages."""

    def __init__(self) -> None:
        self.status: Optional[dict] = {"code": 200, "data": {"rows": STATUS_ROWS}}
        self.bms: Optional[dict] = {"code": 200, "data": {"rows": BMS_ROWS}}
        self.calls: list[str] = []

    async def get(self, endpoint: str) -> Optional[dict]:
        self.calls.append(endpoint)
        if "essSystemData/getSystemPage" in endpoint:
            return self.status
        if "home/getSystemPage" in endpoint:
            return self.bms
        raise AssertionError(f"unexpected endpoint {endpoint}")

    def count(self, fragment: str) -> int:
        return sum(fragment in call for call in self.calls)


@pytest.fixture
def clock(monkeypatch: pytest.MonkeyPatch) -> dict:
    state = {"now": NOW}
    monkeypatch.setattr(neovolt_client.dt_util, "utcnow", lambda: state["now"])
    return state


def _client(portal: _Portal) -> neovolt_client.NeovoltClient:
    client = object.__new__(neovolt_client.NeovoltClient)
    client._inverter_status_cache = None
    client._bms_versions_cache = None
    client._async_get = portal.get
    client.logins = 0

    async def _login() -> bool:
        client.logins += 1
        return True

    client.async_login = _login
    return client


async def test_status_merges_bms_version_and_marks_checked(clock: dict) -> None:
    portal = _Portal()
    inverters = await _client(portal).async_get_inverter_status()
    assert inverters[HOST_SN]["bms_version"] == "V1.75"
    assert inverters[HOST_SN]["checked"] == NOW
    assert inverters[FOLLOWER_SN]["status"] == "Normal"
    assert "pageIndex=1&pageSize=50" in portal.calls[0]


async def test_status_polls_every_five_minutes_and_bms_daily(clock: dict) -> None:
    portal = _Portal()
    client = _client(portal)
    await client.async_get_inverter_status()
    clock["now"] = NOW + timedelta(minutes=4)
    await client.async_get_inverter_status()
    assert portal.count("essSystemData") == 1

    clock["now"] = NOW + timedelta(minutes=5)
    inverters = await client.async_get_inverter_status()
    assert portal.count("essSystemData") == 2
    assert portal.count("home/getSystemPage") == 1, "BMS firmware is read once a day"
    assert inverters[HOST_SN]["bms_version"] == "V1.75"

    clock["now"] = NOW + timedelta(hours=24)
    await client.async_get_inverter_status()
    assert portal.count("home/getSystemPage") == 2


async def test_failed_status_read_keeps_last_copy_and_retries(clock: dict) -> None:
    portal = _Portal()
    client = _client(portal)
    await client.async_get_inverter_status()

    portal.status = None
    clock["now"] = NOW + timedelta(minutes=6)
    inverters = await client.async_get_inverter_status()
    assert inverters[HOST_SN]["checked"] == NOW, "the old copy keeps its own read time"

    clock["now"] = NOW + timedelta(minutes=7)
    await client.async_get_inverter_status()
    assert portal.count("essSystemData") == 3, "a failed read is retried on the next poll"


async def test_no_status_before_first_good_read(clock: dict) -> None:
    portal = _Portal()
    portal.status = {"code": 200, "data": None}
    assert await _client(portal).async_get_inverter_status() is None


async def test_failed_bms_read_still_reports_status(clock: dict) -> None:
    portal = _Portal()
    portal.bms = {"code": 500, "msg": "error"}
    inverters = await _client(portal).async_get_inverter_status()
    assert inverters[HOST_SN]["status"] == "Normal"
    assert inverters[HOST_SN]["bms_version"] is None


async def test_session_expiry_relogs_once(clock: dict) -> None:
    portal = _Portal()
    answers = [{"code": 6069, "msg": "expired"}, portal.status]

    async def _get(endpoint: str) -> Optional[dict]:
        portal.calls.append(endpoint)
        if "essSystemData" in endpoint:
            return answers.pop(0)
        return portal.bms

    client = _client(portal)
    client._async_get = _get
    inverters = await client.async_get_inverter_status()
    assert client.logins == 1
    assert inverters[HOST_SN]["status"] == "Normal"
