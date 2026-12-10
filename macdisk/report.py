"""Render collected data as Markdown, grouped like System Settings > Storage."""
from __future__ import annotations

import re
import string
from collections import defaultdict

TOP_N = 15


def fmt_bytes(n: float) -> str:
    n = float(n)
    sign = "-" if n < 0 else ""
    n = abs(n)
    for unit, size in (("TB", 1e12), ("GB", 1e9), ("MB", 1e6), ("KB", 1e3)):
        if n >= size:
            return f"{sign}{f'{n / size:.2f}'.rstrip('0').rstrip('.')} {unit}"
    return f"{sign}{int(n)} bytes"


def parse_size(s) -> int:
    if isinstance(s, (int, float)):
        return int(s)
    m = re.match(r"\s*([\d.]+)\s*(TB|GB|MB|KB|bytes?)\s*$", s, re.I)
    if not m:
        raise ValueError(f"unrecognised size: {s!r}")
    mult = {"tb": 1e12, "gb": 1e9, "mb": 1e6, "kb": 1e3}.get(m.group(2).lower(), 1)
    return round(float(m.group(1)) * mult)


def _table_cell(value) -> str:
    line = " ".join(str(value).splitlines())
    return re.sub(r"(\\*)\|", lambda match: match[1] * 2 + r"\|", line)


# Entities display as literal punctuation. The table formatter handles pipes.
_LOCATION_ENTITIES = str.maketrans({c: f"&#{ord(c)};" for c in string.punctuation if c not in "/|-"})


def _table(headers, rows) -> list[str]:
    out = ["| " + " | ".join(headers) + " |",
           "|" + "|".join("---:" if h.endswith(("Size", "size", "Files", "data", "Total",
                                                     "here", "shows", "Difference", "Share"))
                          else "---" for h in headers) + "|"]
    out += ["| " + " | ".join(_table_cell(c) for c in r) + " |" for r in rows]
    return out


def category_totals(result: dict) -> dict:
    """Measured bytes per category, plus macOS/System Data from volume figures."""
    tot = defaultdict(int)
    for i in result["items"]:
        tot[i["category"]] += i["bytes"]
    disk = result.get("disk") or {}
    volumes = disk.get("volumes", [])
    # Volume figures are added only when the scan walked a Data volume from its
    # mount root. For any other root (a subfolder, the System volume) adding
    # them would double-count or attribute the rest of the volume to the scan.
    scanned = [v for v in volumes if v.get("scanned") and v["role"] == "Data"]
    if len(scanned) != 1:
        return dict(tot), {}
    vols = defaultdict(int)
    for v in volumes:
        vols[v["role"]] += v["bytes"]
    measured = sum(i["bytes"] for i in result["items"])
    tot["macOS"] += vols["System"] + vols["Preboot"]
    extra = {
        "System Data (measured files)": tot["System Data"],
        "VM volume (swap)": vols["VM"],
        "Recovery/Update volumes": vols["Recovery"] + vols["Update"],
        "Unattributed on scanned volume": scanned[0]["bytes"] - measured,
        "Purgeable (Storage Settings leaves this out)": -disk.get("purgeable", 0),
    }
    tot["System Data"] = sum(extra.values())
    return dict(tot), extra


def sharing_rows(result: dict) -> list[list[str]]:
    rows = []
    for item in sorted(result["items"], key=lambda i: -i["bytes"])[:25]:
        sh = item.get("sharing")
        if not sh:
            rows.append([item["label"], fmt_bytes(item["bytes"]), "unknown", "unknown", "unavailable"])
            continue
        known, unknown = sh["known_allocated_bytes"], sh["unknown_allocated_bytes"]
        suffix = " (partial)" if unknown else ""
        private = fmt_bytes(sh["private_bytes"]) + suffix if known else "unknown"
        shared = fmt_bytes(sh["shared_reference_bytes"]) + suffix if known else "unknown"
        coverage = f"{fmt_bytes(known)} measured; {fmt_bytes(unknown)} unknown"
        rows.append([item["label"], fmt_bytes(item["bytes"]), private, shared, coverage])
    return rows


def sudo_word(meta: dict) -> str:
    """'yes' if the scan ran as root (sudo), 'no' if not, 'unknown' for scans
    made before this was recorded."""
    root = (meta or {}).get("root")
    return "unknown" if root is None else ("yes" if root else "no")


def render(result: dict, apple: dict | None = None) -> str:
    apple = {k: parse_size(v) for k, v in (apple or {}).items() if v is not None}
    disk = result.get("disk") or {}
    meta = result.get("meta") or {}
    tot, sysdata = category_totals(result)
    L: list[str] = ["# Mac storage report", ""]
    if meta:
        L += [f"Generated {meta.get('generated', '')} · macOS {meta.get('macos', '')} · "
              f"Full Disk Access: {meta.get('full_disk_access', 'unknown')} · "
              f"Run with sudo: {sudo_word(meta)}", ""]
        hw_line = _hardware_line(meta.get("hardware") or {})
        if hw_line:
            L += [hw_line, ""]
    L += ["Sizes are decimal (1 GB = 1,000,000,000 bytes), like Finder and System Settings. "
          "Personal folders are reported as totals only; no document names are included.", ""]

    # ---- disk overview ----
    if disk:
        snaps = disk.get("snapshots") or {}
        L += ["## Disk overview", ""]
        L += _table(["Measure", "Size"], [
            ["Disk capacity (APFS container)", fmt_bytes(disk["container_size"])],
            ["Used, as Storage Settings shows it", fmt_bytes(disk["used_as_shown"])],
            ["Available (free + purgeable)", fmt_bytes(disk["available"])],
            ["Purgeable (snapshots and caches macOS can drop)", fmt_bytes(disk["purgeable"])],
            ["Actually free right now", fmt_bytes(disk["free"])],
        ])
        if snaps.get("count"):
            L += ["", f"There are {snaps['count']} local Time Machine snapshots "
                      f"({snaps['oldest']} to {snaps['newest']}). They usually account for much of "
                      "the purgeable space; macOS deletes them automatically when space is needed."]
        L += ["", "### APFS volumes", ""]
        L += _table(["Volume", "Role", "Size"],
                    [[v["name"], v["role"], fmt_bytes(v["bytes"])]
                     for v in sorted(disk.get("volumes", []), key=lambda v: -v["bytes"])])
        L.append("")

    # ---- category summary ----
    L += ["## Storage Settings categories", ""]
    rows = []
    for c in result["categories"]:
        if not tot.get(c) and c not in apple:
            continue
        a = apple.get(c)
        rows.append([c, fmt_bytes(tot.get(c, 0)), fmt_bytes(a) if a is not None else "–",
                     fmt_bytes(tot.get(c, 0) - a) if a is not None else "–"])
    L += _table(["Category", "Measured here", "Storage Settings shows", "Difference"], rows)
    L += ["", "Storage Settings uses its own (undocumented) attribution rules, so expect "
              "differences; the biggest is usually how much of System Data is purgeable.", ""]
    if sysdata:
        L += ["**What makes up System Data here:**", ""]
        L += _table(["Component", "Size"], [[k, fmt_bytes(v)] for k, v in sysdata.items()])
        L += ["", "*Unattributed* is space in use on the scanned volume that this scan could "
                  "not assign to a folder: local snapshots, purgeable space, APFS metadata, and "
                  "folders that could not be read. It can be negative when cloned files are "
                  "counted twice. Purgeable space is then taken off, because Storage Settings "
                  "leaves it out of its \"used\" figure.", ""]
    elif disk:
        L += ["The scan did not start at a Data volume's root, so volume figures (macOS, "
              "swap, and space no folder accounts for) are not included in these totals.", ""]

    # ---- per-category detail ----
    L += ["## Details by category", ""]
    by_cat = defaultdict(list)
    for i in result["items"]:
        by_cat[i["category"]].append(i)
    for c in result["categories"]:
        items = sorted(by_cat.get(c, []), key=lambda i: -i["bytes"])
        if not items:
            continue
        L += [f"### {c} — {fmt_bytes(sum(i['bytes'] for i in items))}", ""]
        shown, rest = items[:TOP_N], items[TOP_N:]
        L += _table(["Location", "Size", "Files", "Notes"],
                    [[f"`{i['label']}`", fmt_bytes(i["bytes"]), f"{i['files']:,}",
                      _notes(i)] for i in shown])
        if rest:
            L += [f"| *{len(rest)} smaller items* | {fmt_bytes(sum(i['bytes'] for i in rest))} | | |"]
        unread = sum(i["unreadable"] for i in items)
        if unread:
            L += ["", f"⚠️ {unread:,} folders in this category could not be read."]
        L.append("")

    L += ["## APFS private and shared allocations", "",
          "Allocated sizes can overlap. Private bytes exclude blocks held by clones or snapshots. "
          "Shared references are allocated minus private bytes where metadata was available; "
          "do not sum them as unique space. Partial values exclude unknown allocations, "
          "including directory metadata. Private bytes are not guaranteed folder-deletion savings. "
          "Category totals and APFS used/free figures are unchanged.", ""]
    L += _table(["Location", "Allocated", "Private", "Shared references", "Coverage"],
                [[label.translate(_LOCATION_ENTITIES), *values] for label, *values in sharing_rows(result)])
    L.append("")

    # ---- apps ----
    if result.get("apps"):
        L += ["## Installed applications", "",
              "App data joins each app with its folders in `~/Library` (Containers, Caches, "
              "Application Support) by bundle ID or app name; matches are best-effort.", ""]
        L += _table(["App", "Version", "Source", "Location", "App size", "App data", "Total"],
                    [[a["name"], a["version"], a["source"], a["location"], fmt_bytes(a["bytes"]),
                      fmt_bytes(a["data_bytes"]), fmt_bytes(a["bytes"] + a["data_bytes"])]
                     for a in result["apps"]])
        L.append("")

    # ---- developer footprint ----
    dev = sorted([i for i in result["items"] if "dev" in i["tags"] or i["category"] == "Developer"],
                 key=lambda i: -i["bytes"])
    if dev:
        L += [f"## Developer footprint — {fmt_bytes(sum(i['bytes'] for i in dev))}", "",
              "Developer tools and caches, wherever Storage Settings files them.", ""]
        L += _table(["Location", "Category", "Size"],
                    [[f"`{i['label']}`", i["category"], fmt_bytes(i["bytes"])] for i in dev[:25]])
        L.append("")

    # ---- apple intelligence ----
    ai = sorted([i for i in result["items"] if "ai" in i["tags"]], key=lambda i: -i["bytes"])
    if ai:
        L += [f"## Apple Intelligence — {fmt_bytes(sum(i['bytes'] for i in ai))}", "",
              "On-device models and their state, wherever Storage Settings files them. "
              "Folders macOS blocks from reading count as zero.", ""]
        L += _table(["Location", "Category", "Size", "Notes"],
                    [[f"`{i['label']}`", i["category"], fmt_bytes(i["bytes"]), _notes(i)]
                     for i in ai])
        L.append("")

    # ---- documents by type ----
    if result.get("doc_types"):
        L += ["## Personal files by type", "",
              "Covers Documents, Desktop, Downloads, other home folders and media outside "
              "the Photos/Music/TV libraries. Extensions only, no names.", ""]
        L += _table(["Type", "Size"], [[k, fmt_bytes(v["bytes"])]
                                       for k, v in list(result["doc_types"].items())[:TOP_N]])
        L.append("")

    # ---- reclaimable ----
    rec = sorted([i for i in result["items"] if i.get("reclaim")], key=lambda i: -i["bytes"])
    L += ["## Reclaimable candidates", "",
          "Nothing has been deleted. These are the largest items that are generally safe to clear.", ""]
    L += _table(["Location", "Size", "How"],
                [[f"`{i['label']}`", fmt_bytes(i["bytes"]), i["reclaim"]] for i in rec[:20]])
    L.append("")

    # ---- coverage ----
    home = result.get("home_total") or {}
    unread = sum(i["unreadable"] for i in result["items"])
    L += ["## Coverage and caveats", "",
          f"- Home folder total: **{fmt_bytes(home.get('bytes', 0))}**.",
          f"- Folders that could not be read: {unread:,}. Without Full Disk Access (or root), "
          "protected folders such as Mail, Messages, Safari and some system areas are undercounted.",
          "- Sizes are allocated space. Hard links are counted once. APFS shared blocks may be "
          "counted in multiple allocations; see the supplementary measurements.",
          "- iCloud files set to *Optimize Mac Storage* use little or no local space and show small.",
          "- The macOS row is the sealed System volume plus Preboot (Cryptexes). It can't be reduced.",
          ""]
    return "\n".join(L)


def _hardware_line(hw: dict) -> str:
    model = hw.get("model", "")
    if hw.get("model_id"):
        model = f"{model} ({hw['model_id']})" if model else hw["model_id"]
    chip = ", ".join(x for x in (hw.get("chip"), hw.get("cores")) if x)
    memory = f"{hw['memory']} memory" if hw.get("memory") else ""
    return " · ".join(x for x in (model, chip, memory) if x)


def _notes(i: dict) -> str:
    parts = []
    if i.get("note"):
        parts.append(i["note"].rstrip("."))
    if i.get("unreadable"):
        parts.append(f"{i['unreadable']:,} unreadable")
    if i.get("reclaim"):
        parts.append("reclaimable")
    return "; ".join(parts)
