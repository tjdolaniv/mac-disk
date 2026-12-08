from macdisk.disk import parse_apfs, parse_snapshots

APFS = {
    "Containers": [
        {"ContainerReference": "disk3", "CapacityCeiling": 245_107_195_904,
         "CapacityFree": 19_654_959_104,
         "Volumes": [
             {"DeviceIdentifier": "disk3s1", "Name": "Macintosh HD", "Roles": ["System"], "CapacityInUse": 13_762_945_024},
             {"DeviceIdentifier": "disk3s2", "Name": "Preboot", "Roles": ["Preboot"], "CapacityInUse": 9_692_340_224},
             {"DeviceIdentifier": "disk3s5", "Name": "Data", "Roles": ["Data"], "CapacityInUse": 198_107_242_496},
             {"DeviceIdentifier": "disk3s6", "Name": "VM", "Roles": ["VM"], "CapacityInUse": 2_147_794_944},
         ]},
        {"ContainerReference": "disk5", "CapacityCeiling": 16_000_000_000_000,
         "CapacityFree": 1,
         "Volumes": [{"DeviceIdentifier": "disk5s1", "Name": "Backups of Testy’s MacBook Air",
                      "Roles": ["Backup"], "CapacityInUse": 9}]},
    ]
}


def test_parse_apfs_selects_only_the_boot_container():
    d = parse_apfs(APFS, container="disk3", important_available=59_286_801_688)
    assert d["container_size"] == 245_107_195_904
    assert d["free"] == 19_654_959_104
    assert d["available"] == 59_286_801_688
    assert d["purgeable"] == 59_286_801_688 - 19_654_959_104
    assert d["used_as_shown"] == 245_107_195_904 - 59_286_801_688
    roles = {v["role"]: v["bytes"] for v in d["volumes"]}
    assert roles == {"System": 13_762_945_024, "Preboot": 9_692_340_224,
                     "Data": 198_107_242_496, "VM": 2_147_794_944}
    assert "Backups" not in str(d)


def test_parse_snapshots_counts_and_dates():
    out = ("Snapshots for disk /:\n"
           "com.apple.TimeMachine.2026-12-01-020144.local\n"
           "com.apple.TimeMachine.2026-12-07-204505.local\n")
    s = parse_snapshots(out)
    assert s == {"count": 2, "oldest": "2026-12-01", "newest": "2026-12-07"}


def test_parse_snapshots_empty():
    assert parse_snapshots("Snapshots for disk /:\n")["count"] == 0
