"""APFS container / volume facts from diskutil, tmutil and Foundation."""
from __future__ import annotations

import json
import os
import re
import subprocess

_SNAP_RE = re.compile(r"com\.apple\.TimeMachine\.(\d{4}-\d{2}-\d{2})-\d+\.local")


def _on_volume(device: str | None, volume_id: str) -> bool:
    """True if `device` is the volume or a snapshot of it (disk3s1s1 -> disk3s1)."""
    return bool(device) and (device == volume_id or device.startswith(volume_id + "s"))


def parse_df_mount(df_output: str) -> str:
    """Mount point from `df -P` output (the 6th field may contain spaces)."""
    line = df_output.strip().splitlines()[-1]
    return line.split(None, 5)[5]


def mount_point(path: str) -> str:
    """The mount root of the volume holding `path` (diskutil needs one).
    os.path.ismount can't be used: on macOS the System and Data volumes of a
    volume group report the same st_dev."""
    out = subprocess.run(["df", "-P", os.path.realpath(path)], capture_output=True,
                         text=True, check=True).stdout
    return parse_df_mount(out)


def scanned_device_for(root: str, info: dict) -> str | None:
    """The device identifier of the volume `root` is on, but only when `root`
    is that volume's mount root; a subfolder scan covers just part of it."""
    mount = info.get("MountPoint")
    if not mount or os.path.realpath(root) != os.path.realpath(mount):
        return None
    return info.get("DeviceIdentifier")


def parse_apfs(apfs: dict, container: str, important_available: int,
               scanned_device: str | None = None) -> dict:
    """`scanned` marks the Data volume whose mount root was walked, if any."""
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
                     "scanned": "Data" in (v.get("Roles") or [])
                                and _on_volume(scanned_device, v.get("DeviceIdentifier", ""))}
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


# Fixed script: the path arrives as argv[0] and is never part of the source.
_CAPACITY_JS = (
    'function run(argv){ObjC.import("Foundation");'
    'var u=$.NSURL.fileURLWithPath(argv[0]);var r=Ref();'
    'u.getResourceValueForKeyError(r,$.NSURLVolumeAvailableCapacityForImportantUsageKey,null);'
    'return String(r[0].js)}'
)


def capacity_cmd(path: str) -> list[str]:
    """osascript command for the "important usage" capacity of `path`.
    The path is made absolute so it can never be parsed as an option."""
    return ["osascript", "-l", "JavaScript", "-e", _CAPACITY_JS, os.path.abspath(path)]


def important_available(path: str = "/") -> int:
    out = subprocess.run(capacity_cmd(path), capture_output=True, text=True,
                         check=True).stdout
    return int(out.strip())


def gather(root: str = "/") -> dict:  # pragma: no cover - touches the real machine
    """Facts for the APFS container holding `root`; marks the volume it is on."""
    info = _plist_json("diskutil", "info", "-plist", mount_point(str(root)))
    apfs = _plist_json("diskutil", "apfs", "list", "-plist")
    d = parse_apfs(apfs, info["APFSContainerReference"], important_available(str(root)),
                   scanned_device=scanned_device_for(str(root), info))
    snaps = subprocess.run(["tmutil", "listlocalsnapshots", "/"],
                           capture_output=True, text=True).stdout
    d["snapshots"] = parse_snapshots(snaps)
    return d
