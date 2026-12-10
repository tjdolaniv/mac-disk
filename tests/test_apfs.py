import ctypes
import os
import struct
import sys

import pytest

from macdisk import apfs
from macdisk.walk import Walker


def response(value=4096, mask=8):
    return struct.pack('=6Iq', 32, 0x80000000, 0, 0, 0, mask, value)


@pytest.mark.parametrize('raw,expected', [(response(),4096),(response(0),0),
    (response(-1),None),(response(mask=0),None),(b'bad',None)])
def test_decode_checks_validity(raw, expected):
    assert apfs.decode_private(raw) == expected


def test_probe_failure_and_unsupported(monkeypatch, tmp_path):
    monkeypatch.setattr(apfs, '_getattrlist', None)
    assert apfs.private_size(tmp_path) is None
    monkeypatch.setattr(apfs, '_getattrlist', lambda *args: -1)
    assert apfs.private_size(tmp_path) is None


def test_probe_requests_no_symlinks_and_validates_return(monkeypatch, tmp_path):
    def fake(path, attrs, buf, length, options):
        assert options == 0x820
        assert attrs._obj.fork == 8
        ctypes.memmove(buf, response(12), 32)
        return 0
    monkeypatch.setattr(apfs, '_getattrlist', fake)
    assert apfs.private_size(tmp_path) == 12


@pytest.mark.parametrize('private', [0,4096,None,10**12])
def test_measure_shared_private_unknown_and_hardlinks(tmp_path, monkeypatch, private):
    from macdisk import walk
    p=tmp_path/'a'; p.write_bytes(b'x'*65536)
    q=tmp_path/'b'; os.link(p,q)
    monkeypatch.setattr(walk,'private_size',lambda path:private)
    w=Walker(); a=w.measure(p); b=w.measure(q)
    assert b.bytes == 0 and b.sharing()['known_allocated_bytes'] == 0
    sh=a.sharing()
    if private is None or private>a.bytes:
        assert sh['unknown_allocated_bytes']==a.bytes
        assert sh['checked_files']==0
    else:
        assert sh['private_bytes']==private
        assert sh['shared_reference_bytes']==a.bytes-private
    assert sh['known_allocated_bytes']+sh['unknown_allocated_bytes']==a.bytes


def test_symlinks_do_not_probe_target(tmp_path,monkeypatch):
    from macdisk import walk
    p=tmp_path/'link'; p.symlink_to('/etc/passwd')
    def fail(path): raise AssertionError('symlink probed')
    monkeypatch.setattr(walk,'private_size',fail)
    assert Walker().measure(p).private_bytes==0


def test_sharing_preserved_in_collection_and_reports(fake_root,fake_home,monkeypatch):
    from macdisk import walk
    from macdisk.collect import collect
    from macdisk.redact import Redactor
    from macdisk.report import render,category_totals
    from macdisk.origin import render_html
    monkeypatch.setattr(walk,'private_size',lambda p:0)
    result=collect(fake_root,fake_home,Redactor(home=str(fake_home),user='test',hostnames=[]))
    assert result['home_total']['sharing']['shared_reference_bytes']>0
    before=category_totals(result)
    assert 'Shared references' in render(result)
    html = render_html(result)
    assert 'Shared references' in html
    assert html.index('APFS private and shared allocations') < html.index('</main>')
    assert before==category_totals(result)
    for item in result['items']:
        sh=item['sharing']
        assert sh['known_allocated_bytes']+sh['unknown_allocated_bytes']==item['bytes']
    for app in result['apps']:
        assert 'sharing' in app and 'data_sharing' in app


@pytest.mark.skipif(sys.platform!='darwin',reason='requires live APFS')
def test_live_clone_modified_clone_and_unlink(tmp_path):
    a=tmp_path/'a'; b=tmp_path/'b'
    a.write_bytes(os.urandom(1024*1024))
    clone=ctypes.CDLL(None,use_errno=True).clonefile
    clone.argtypes=[ctypes.c_char_p,ctypes.c_char_p,ctypes.c_int]
    if clone(os.fsencode(a),os.fsencode(b),0): pytest.skip('volume does not support cloning')
    original=apfs.private_size(a); cloned=apfs.private_size(b)
    if original is None or cloned is None: pytest.skip('private metadata unavailable')
    assert original < a.stat().st_blocks*512
    with b.open('r+b') as f:
        f.write(os.urandom(65536)); f.flush(); os.fsync(f.fileno())
    modified=apfs.private_size(b)
    assert modified is not None and modified>cloned
    b.unlink()
    # APFS can defer reclamation; do not assert immediate private-byte growth.
    assert apfs.private_size(a) is not None


def test_cross_folder_shared_references_are_not_deduplicated(tmp_path, monkeypatch):
    from macdisk import walk
    for name in ('one', 'two'):
        (tmp_path/name).mkdir()
        (tmp_path/name/'file').write_bytes(b'x'*65536)
    monkeypatch.setattr(walk, 'private_size', lambda p: 4096)
    w=Walker()
    a=w.measure(tmp_path/'one'); b=w.measure(tmp_path/'two')
    assert a.private_bytes == b.private_bytes == 4096
    assert a.sharing()['shared_reference_bytes'] > 0
    assert b.sharing()['shared_reference_bytes'] > 0
    a.add(b)
    assert a.private_bytes == 8192
    assert a.sharing_known_bytes+a.sharing_unknown_bytes == a.bytes


def test_snapshot_held_file_can_have_zero_private_bytes(tmp_path, monkeypatch):
    from macdisk import walk
    p=tmp_path/'snapshot-held'; p.write_bytes(b'x'*65536)
    monkeypatch.setattr(walk, 'private_size', lambda p: 0)
    sh=Walker().measure(p).sharing()
    assert sh['private_bytes']==0
    assert sh['shared_reference_bytes']==sh['known_allocated_bytes']>0
    assert sh['unknown_files']==0


def test_report_preserves_sharing_keys_when_username_matches(tmp_path, monkeypatch):
    import json

    from macdisk import cli, walk

    root = tmp_path / "Data"
    home = root / "Users" / "private"
    docs = home / "Documents"
    docs.mkdir(parents=True)
    (docs / "sample.txt").write_bytes(b"x" * 65536)
    monkeypatch.setattr(walk, "private_size", lambda path: 4096)

    report = cli.main(["--root", str(root), "--home", str(home), "--no-disk",
                       "--out", str(tmp_path / "reports"), "--by-origin"])
    data = json.loads(report.with_name("data.json").read_text())
    assert data["home_total"]["sharing"]["private_bytes"] == 4096
    assert "APFS private and shared allocations" in report.read_text()


def test_sharing_markdown_escapes_pipes_and_line_breaks(fake_root, fake_home):
    from macdisk.collect import collect
    from macdisk.redact import Redactor
    from macdisk.report import render

    apps = fake_root / "Applications"
    (apps / "One|Two\nThree.app").mkdir()
    result = collect(fake_root, fake_home, Redactor(str(fake_home), fake_home.name))
    # Isolate this app so it always appears in the limited sharing table.
    result["items"] = [item for item in result["items"] if "One|Two" in item["label"]]
    section = render(result).split("## APFS private and shared allocations", 1)[1]
    table = section.split("## Installed applications", 1)[0]
    rows = [line for line in table.splitlines() if line.startswith("|")]
    assert len(rows) == 3
    assert rows[-1].startswith(r"| /Applications/One\|Two Three&#46;app | ")


def test_sharing_location_markup_is_literal_in_markdown_and_html(fake_root, fake_home):
    from macdisk.collect import collect
    from macdisk.origin import render_html
    from macdisk.redact import Redactor
    from macdisk.report import render

    label = "/Applications/One**Two**`Three`&<Four>.app"
    (fake_root / label.lstrip("/")).mkdir()
    result = collect(fake_root, fake_home, Redactor(str(fake_home), fake_home.name))
    result["items"] = [item for item in result["items"] if item["label"] == label]

    markdown = render(result).split("## APFS private and shared allocations", 1)[1]
    assert ("| /Applications/One&#42;&#42;Two&#42;&#42;&#96;Three&#96;"
            "&#38;&#60;Four&#62;&#46;app | ") in markdown
    html = render_html(result).split("APFS private and shared allocations", 1)[1]
    assert "<td>/Applications/One**Two**`Three`&amp;&lt;Four&gt;.app</td>" in html
