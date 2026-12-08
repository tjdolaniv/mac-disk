"""Mac model, chip and memory for the report header, with nothing that
identifies the individual machine."""
import json
import plistlib

import pytest

from macdisk.machine import format_cores, parse_hardware, parse_product_name
from macdisk.report import render

SP = {
    "_name": "hardware_overview",
    "activation_lock_status": "activation_lock_disabled",
    "boot_rom_version": "13822.41.1",
    "chip_type": "Apple M4",
    "machine_model": "Mac16,10",
    "machine_name": "Mac mini",
    "model_number": "MU9D3LL/A",
    "number_processors": "proc 10:0:4:6",
    "os_loader_version": "13822.41.1",
    "physical_memory": "16 GB",
    "platform_UUID": "1A2B3C4D-0000-1111-2222-333344445555",
    "provisioning_UDID": "00008132-000A11B22C33D44E",
    "serial_number": "C02ZZ9XXYYQ1",
}


def test_keeps_only_model_chip_cores_and_memory():
    hw = parse_hardware(SP, product_name="Mac mini (2024)")
    assert hw == {"model": "Mac mini (2024)", "model_id": "Mac16,10", "chip": "Apple M4",
                  "cores": "10 cores (4 performance, 6 efficiency)", "memory": "16 GB"}


def test_never_keeps_identifying_fields():
    blob = json.dumps(parse_hardware(SP, product_name=None))
    for k in ("serial_number", "platform_UUID", "provisioning_UDID", "model_number"):
        assert SP[k] not in blob


def test_falls_back_to_machine_name_without_product_name():
    assert parse_hardware(SP, product_name=None)["model"] == "Mac mini"


def test_missing_fields_are_left_out():
    assert parse_hardware({"chip_type": "Apple M1"}, product_name=None) == {"chip": "Apple M1"}


@pytest.mark.parametrize("raw,expected", [
    ("proc 10:0:4:6", "10 cores (4 performance, 6 efficiency)"),
    ("proc 8:4:4", "8 cores (4 performance, 4 efficiency)"),
    ("proc 8", "8 cores"),
    ("12", "12 cores"),
    ("weird", None),
    (None, None),
])
def test_format_cores(raw, expected):
    assert format_cores(raw) == expected


def test_parse_product_name_from_ioreg_plist():
    out = plistlib.dumps([{"product-name": b"Mac mini (2024)\x00"}], fmt=plistlib.FMT_XML)
    assert parse_product_name(out) == "Mac mini (2024)"


@pytest.mark.parametrize("out", [b"", b"not a plist", plistlib.dumps([]), plistlib.dumps([{}])])
def test_parse_product_name_tolerates_bad_output(out):
    assert parse_product_name(out) is None


def _result(meta):
    return {"items": [], "categories": [], "meta": meta}


def test_report_header_shows_hardware():
    hw = parse_hardware(SP, product_name="Mac mini (2024)")
    md = render(_result({"generated": "2026-12-08 05:00", "macos": "27.2.1",
                         "full_disk_access": "yes", "hardware": hw}))
    assert ("Mac mini (2024) (Mac16,10) · Apple M4, 10 cores (4 performance, 6 efficiency) "
            "· 16 GB memory") in md


def test_report_header_without_hardware_still_renders():
    md = render(_result({"generated": "2026-12-08 05:00", "macos": "27.2.1",
                         "full_disk_access": "yes"}))
    assert "memory" not in md.split("## ", 1)[0]
