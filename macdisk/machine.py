"""The Mac's model, chip and memory, for the report header.

Only allowlisted fields are kept. The serial number, hardware UUID,
provisioning UDID and part number identify the individual machine (or where
it was sold) and are never read into the result.
"""
from __future__ import annotations

import json
import plistlib
import re
import subprocess

_CORES_RE = re.compile(r"^(?:proc\s+)?(\d+(?::\d+)*)$")


def format_cores(raw: str | None) -> str | None:
    """'proc 10:0:4:6' -> '10 cores (4 performance, 6 efficiency)'.
    The last two fields are performance and efficiency cores when present."""
    m = _CORES_RE.match((raw or "").strip())
    if not m:
        return None
    parts = [int(x) for x in m.group(1).split(":")]
    text = f"{parts[0]} cores"
    if len(parts) >= 3:
        text += f" ({parts[-2]} performance, {parts[-1]} efficiency)"
    return text


def parse_hardware(sp: dict, product_name: str | None) -> dict:
    """Allowlisted fields from `system_profiler -json SPHardwareDataType`."""
    hw = {
        "model": product_name or sp.get("machine_name"),
        "model_id": sp.get("machine_model"),
        "chip": sp.get("chip_type") or sp.get("cpu_type"),
        "cores": format_cores(sp.get("number_processors")),
        "memory": sp.get("physical_memory"),
    }
    return {k: v for k, v in hw.items() if v}


def parse_product_name(ioreg_plist: bytes) -> str | None:
    """Marketing name, e.g. 'Mac mini (2024)', from `ioreg -ar -d1 -k product-name`."""
    try:
        entries = plistlib.loads(ioreg_plist)
        raw = entries[0]["product-name"]
    except Exception:
        return None
    if isinstance(raw, bytes):
        raw = raw.split(b"\x00", 1)[0].decode("utf-8", "replace")
    return raw.strip() or None


def gather() -> dict:  # pragma: no cover - touches the real machine
    """Best effort: an empty dict if the tools are missing or fail."""
    try:
        sp = json.loads(subprocess.run(
            ["system_profiler", "-json", "SPHardwareDataType"],
            capture_output=True, text=True, timeout=60).stdout)["SPHardwareDataType"][0]
    except Exception:
        return {}
    try:
        name = parse_product_name(subprocess.run(
            ["ioreg", "-ar", "-d1", "-k", "product-name"],
            capture_output=True, timeout=30).stdout)
    except Exception:
        name = None
    return parse_hardware(sp, product_name=name)
