"""APFS container / volume facts from diskutil, tmutil and Foundation."""
from __future__ import annotations

import json
import re
import subprocess

_SNAP_RE = re.compile(r"com\.apple\.TimeMachine\.(\d{4}-\d{2}-\d{2})-\d+\.local")


def _on_volume(device: str | None, volume_id: str) -> bool:
    """True if `device` is the volume or a snapshot of it (disk3s1s1 -> disk3s1)."""
    return bool(device) and (device == volume_id or device.startswith(volume_id + "s"))


def parse_apfs(apfs: dict, container: str, important_available: int,
               scanned_device: str | None = None) -> dict:
    c = next(c for c in apfs["Containers"] if c["ContainerReference"] == container)
    size, free = c["CapacityCeiling"], c["CapacityFree"]
    return {
        "container_size": size,
        "free": free,
        "available": important_available,
        "purgeable": max(0, important_available - free),
        "used_as_shown": size - important_available,
        "volumes": [{"role": (v.get("Roles") or ["None"])[0], "name": v.get("Name", ""),
                     "bytes": v.get("CapacityInUse", 0),
                     "scanned": _on_volume(scanned_device, v.get("DeviceIdentifier", ""))}
                    for v in c["Volumes"]],
    }


def parse_snapshots(text: str) -> dict:
    dates = sorted(_SNAP_RE.findall(text))
    return {"count": len(dates),
            "oldest": dates[0] if dates else None,
            "newest": dates[-1] if dates else None}


def _plist_json(*cmd: str) -> dict:
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    conv = subprocess.run(["plutil", "-convert", "json", "-o", "-", "-"],
                          input=raw, capture_output=True, check=True).stdout
    return json.loads(conv)


def important_available(path: str = "/") -> int:
    js = ('ObjC.import("Foundation");var u=$.NSURL.fileURLWithPath("%s");var r=Ref();'
          'u.getResourceValueForKeyError(r,$.NSURLVolumeAvailableCapacityForImportantUsageKey,null);'
          'String(r[0].js)' % path)
    out = subprocess.run(["osascript", "-l", "JavaScript", "-e", js],
                         capture_output=True, text=True, check=True).stdout
    return int(out.strip())


def gather(root: str = "/") -> dict:  # pragma: no cover - touches the real machine
    """Facts for the APFS container holding `root`; marks the volume it is on."""
    info = _plist_json("diskutil", "info", "-plist", str(root))
    apfs = _plist_json("diskutil", "apfs", "list", "-plist")
    d = parse_apfs(apfs, info["APFSContainerReference"], important_available(str(root)),
                   scanned_device=info.get("DeviceIdentifier"))
    snaps = subprocess.run(["tmutil", "listlocalsnapshots", "/"],
                           capture_output=True, text=True).stdout
    d["snapshots"] = parse_snapshots(snaps)
    return d
