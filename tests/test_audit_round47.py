"""Audit round 47 (3.4.0-dev13): what the rewrite writes (the audit of 2026-12-10: C-2, C-3, C-4;
owner's answers Q5 first half, Q6, Q7), and round 46's checker m1 (a doc line).

- C-2(a): a TIFF whose IPTC lives only in its Photoshop block (34377, resource 0x0404 -- Sony's
  Edit / Exposure X exports; exiftool's IPTC2) got the IPTC written AGAIN: exiftool copied it as
  a new 33723 block with the two record versions, and edited the Photoshop block to add them too.
  compress said OK; Delete OLD_TIFFs then kept the backup for ever, "edited after it was
  written?". Now that IPTC counts as carried when the Photoshop block came through byte for byte,
  and the 33723 ImageMagick writes of its own from it is deleted in the copy's command.
- C-2(b), measured and NOT shipped: the record versions exiftool adds to a big-endian SilverFast
  scan (IPTC typed LONG, byte-swapped by magick) cannot be deleted in the same command --
  exiftool 13.59 writes ApplicationRecordVersion back. Round 41's tolerance stays the answer.
- The purge: a copy an earlier version wrote of such a file holds the IPTC twice; an IPTC dataset
  the backup holds with the same value in its Photoshop block is no addition.
- C-3: XPosition / YPosition were in REWRITE_MAY_CHANGE and magick rounds them to whole pixels
  (1.2345 in at 300 dpi -> 1.2333): now compared, and the source's bytes put back. PageNumber
  stays on the list (Q6, measured: --generate-thumbnail turns (0, 1) into (0, 2)).
- C-4: exiftool adds ExifVersion 0232 to an EXIF directory that had none: deleted now
  (WRITER_INVENTED_TAGS).

The IPTC is read DIRECTLY here (exiftool -IPTC:all, and the Photoshop block's raw bytes with
tiffraw), never through the metadata gate: until round 48 the gate does not read IPTC2, so a
wrong "carried" verdict would LOSE the IPTC without it seeing. Real ImageMagick and exiftool;
every fixture in a hostile folder (Japanese, [ ], a space, '%', parentheses), built under a plain
name and renamed.
"""

import hashlib
import os
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round34 import exif  # noqa: E402
from test_audit_round39 import ROUTES  # noqa: E402
from test_audit_round40 import v330, v330_compress  # noqa: E402,F401  (v330: a fixture)
from test_audit_round45 import compress, need_tools  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

NAME = "0014_14 (2).tif"


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def ds(rec, num, data: bytes) -> bytes:
    return bytes([0x1C, rec, num]) + struct.pack(">H", len(data)) + data


#: The IPTC of a Sony Edit / Exposure X export, as it holds it in its Photoshop block: UTF-8, no
#: record version, a time WITHOUT a zone (round 32), a Japanese caption, two keywords.
IPTC = (ds(1, 90, b"\x1b%G") + ds(2, 55, b"20210723") + ds(2, 60, b"150212")
        + ds(2, 120, "Legenda ç 伊豆沼".encode()) + ds(2, 25, b"kw one") + ds(2, 25, "伊豆沼".encode()))


def resource(rid: int, data: bytes, name: bytes = b"") -> bytes:
    pascal = bytes([len(name)]) + name
    pascal += b"\0" * (len(pascal) & 1)
    return b"8BIM" + struct.pack(">H", rid) + pascal + struct.pack(">I", len(data)) + data + \
        b"\0" * (len(data) & 1)


#: A Photoshop block as such an export writes it: a resolution resource, then the IPTC (0x0404).
IRB = resource(0x03ED, struct.pack(">IHHIHH", 300 << 16, 1, 2, 300 << 16, 1, 2)) + resource(0x0404, IPTC)


def add_exif_ifd(path: Path, entries):
    """Append an EXIF directory holding `entries` [(code, type, count, bytes)] to a little-endian
    TIFF, and a new IFD0 that points to it (tag 34665): tifffile cannot write one, and exiftool
    would add its own ExifVersion while writing it."""
    data = bytearray(path.read_bytes())
    assert data[:2] == b"II"
    ifd0 = struct.unpack_from("<I", data, 4)[0]
    n = struct.unpack_from("<H", data, ifd0)[0]
    old = [bytes(data[ifd0 + 2 + 12 * i: ifd0 + 14 + 12 * i]) for i in range(n)]
    nxt = struct.unpack_from("<I", data, ifd0 + 2 + 12 * n)[0]
    data += b"\0" * (len(data) & 1)
    exif_at = len(data)
    entries = sorted(entries)
    vals_at = exif_at + 2 + 12 * len(entries) + 4
    body, tail = b"", b""
    for code, typ, count, value in entries:
        if len(value) <= 4:
            body += struct.pack("<HHI", code, typ, count) + value + b"\0" * (4 - len(value))
        else:
            body += struct.pack("<HHII", code, typ, count, vals_at + len(tail))
            tail += value + b"\0" * (len(value) & 1)
    data += struct.pack("<H", len(entries)) + body + struct.pack("<I", 0) + tail
    data += b"\0" * (len(data) & 1)
    new0 = len(data)
    old.append(struct.pack("<HHII", 34665, 4, 1, exif_at))
    old.sort(key=lambda e: struct.unpack("<H", e[:2])[0])
    data += struct.pack("<H", len(old)) + b"".join(old) + struct.pack("<I", nxt)
    struct.pack_into("<I", data, 4, new0)
    path.write_bytes(bytes(data))


DATE = (36867, 2, 20, b"2020:01:02 03:04:05\0")
VERSION_0221 = (36864, 7, 4, b"0221")


def make_tif(folder: Path, name=NAME, *, tags0=(), tags1=None, padded=False, exif_entries=None,
             byteorder="<") -> Path:
    """An RGB TIFF in `folder` (built under a plain name, renamed): page 0 48x64, 8-bit (16-bit
    padded, every value an 8-bit one times 257, with `padded`), `tags0` as tifffile extratags;
    with `tags1` a second page of the same size holding them; with `exif_entries` an EXIF
    directory (add_exif_ifd)."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain47_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    tmp = plain / "src.tif"
    rng = np.random.default_rng(47)
    img = rng.integers(0, 256, size=(48, 64, 3)).astype(np.uint8)
    if padded:
        img = img.astype(np.uint16) * 257
    with tifffile.TiffWriter(str(tmp), byteorder=byteorder) as w:
        w.write(img, photometric="rgb", resolution=(300, 300), resolutionunit=2, metadata=None,
                software="SynthWriter 1.0", extratags=list(tags0))
        if tags1 is not None:
            w.write(img, photometric="rgb", resolution=(300, 300), resolutionunit=2,
                    metadata=None, extratags=list(tags1))
    if exif_entries is not None:
        add_exif_ifd(tmp, exif_entries)
    dst = folder / name
    os.replace(tmp, dst)
    return dst


def page_tags(path, page=0):
    return tiffraw.read_structure(str(path)).pages[page].tags


def iptc_read(path) -> str:
    """Every IPTC dataset of `path`, read by exiftool directly: one line each, its group first."""
    return exif(path, "-a", "-G1", "-s", "-IPTC:all")


def photoshop_iptc(path) -> list:
    """The datasets of the IPTC resource of `path`'s Photoshop block, read with tiffraw."""
    blocks = [v for rid, v in tiffraw.photoshop_resources(page_tags(path)[34377].value)
              if rid == 0x0404]
    assert len(blocks) == 1
    return tiffraw.iptc_datasets(blocks[0])


IRB_TAG = (34377, 7, len(IRB), IRB, True)


def no_iptc_tag_anywhere(path) -> bool:
    return not any(33723 in p.tags for p in tiffraw.read_structure(str(path)).pages)


# --- C-2(a): IPTC that lives only in the Photoshop block ------------------------------------------

@need_tools
@pytest.mark.parametrize("mode", ["8", "9"])
def test_iptc_only_in_the_photoshop_block_is_left_as_it_is(tmp_path, monkeypatch, capsys, mode):
    """dev12: `OK`, and the copy held a new 33723 with the IPTC and two record versions, and the
    Photoshop block had them too; Delete OLD_TIFFs: `METADATA_MISMATCH (IPTC:CodedCharacterSet
    added; +4 more)`, kept."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, tags0=[IRB_TAG])
    ref = make_tif(tmp_path / "ref 伊豆沼 [x]", tags0=[IRB_TAG])
    assert md5(src) == md5(ref)
    before = iptc_read(ref)
    assert "[IPTC2]" in before and "15:02:12" in before and "Legenda ç 伊豆沼" in before
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out
    assert tw.ifd0_compression(str(src)) == "Adobe Deflate"
    assert iptc_read(src) == before, "the IPTC, read directly, is the source's"
    assert no_iptc_tag_anywhere(src), "no IPTC tag the source did not have"
    assert page_tags(src)[34377].value == IRB, "the Photoshop block byte for byte"
    assert photoshop_iptc(src) == tiffraw.iptc_datasets(IPTC)
    if mode == "9":
        ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, src)
        assert ok and detail.startswith("IDENTICAL"), detail


@need_tools
def test_the_padded_conversion_writes_nothing_the_source_lacked(tmp_path):
    """The wizard's padded conversion uses the same copy: an IRB-only IPTC, an XPosition magick
    rounds and an EXIF without ExifVersion. dev12: a 33723 added, XPosition 1.2333, ExifVersion
    0232 added."""
    pos = [(286, "2I", 1, (12345, 10000), True), (287, "2I", 1, (1, 2), True)]
    src = make_tif(tmp_path / ROUTES["pct"], tags0=[IRB_TAG, *pos], padded=True,
                   exif_entries=[DATE])
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == "ok", r
    out = r.tmp8
    assert tifffile.imread(str(out)).dtype == np.uint8
    assert no_iptc_tag_anywhere(out)
    assert page_tags(out)[34377].value == IRB
    assert iptc_read(out) == iptc_read(src)
    for code in (286, 287):
        assert page_tags(out)[code].value == page_tags(src)[code].value, code
    assert exif(out, "-s3", "-ExifIFD:ExifVersion") == ""
    assert exif(out, "-s3", "-ExifIFD:DateTimeOriginal") == "2020:01:02 03:04:05"


def test_carried_groups_counts_the_iptc_of_a_carried_photoshop_block(tmp_path):
    """No 33723 in the source, its Photoshop block in the written file byte for byte: the IPTC
    is carried -- also when the written file holds magick's 33723 made of exactly that block's
    datasets; not when that 33723 differs, nor when the block differs, nor when a page of the
    source has a 33723 of its own."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, "src (1).tif", tags0=[IRB_TAG])
    copy_of = (33723, 7, len(IPTC) + 1, IPTC + b"\0", True)
    assert tw.carried_groups(str(src), str(make_tif(folder, "a (1).tif", tags0=[IRB_TAG]))) == \
        frozenset({"Photoshop", "IPTC"})
    assert tw.carried_groups(str(src), str(make_tif(folder, "b (1).tif",
                                                    tags0=[IRB_TAG, copy_of]))) == \
        frozenset({"Photoshop", "IPTC"})
    other = ds(2, 120, b"another caption")
    assert tw.carried_groups(str(src), str(make_tif(
        folder, "c (1).tif", tags0=[IRB_TAG, (33723, 7, len(other), other, True)]))) == \
        frozenset({"Photoshop"})
    changed = IRB[:-2] + b"x\0"
    assert tw.carried_groups(str(src), str(make_tif(
        folder, "d (1).tif", tags0=[(34377, 7, len(changed), changed, True)]))) == frozenset()
    page1 = make_tif(folder, "e (1).tif", tags0=[IRB_TAG], tags1=[copy_of])
    assert tw.carried_groups(str(page1), str(make_tif(folder, "f (1).tif", tags0=[IRB_TAG],
                                                      tags1=[copy_of]))) == frozenset({"Photoshop"})


def test_the_iptc_tag_magick_wrote_is_deleted_by_its_tag_only(tmp_path):
    """photoshop_iptc_copy_deletion names the tag (`-IFD0:IPTC-NAA=`), never `-IPTC:all=`, which
    deletes the IPTC inside the Photoshop block too; only where carried_groups counted the IPTC,
    the source has no 33723 and the written file has one."""
    folder = tmp_path / ROUTES["pct"]
    src = tiffraw.read_structure(str(make_tif(folder, "s (1).tif", tags0=[IRB_TAG])))
    copy_of = (33723, 7, len(IPTC) + 1, IPTC + b"\0", True)
    with_tag = tiffraw.read_structure(str(make_tif(folder, "w (1).tif", tags0=[IRB_TAG, copy_of])))
    without = tiffraw.read_structure(str(make_tif(folder, "n (1).tif", tags0=[IRB_TAG])))
    d = tw.photoshop_iptc_copy_deletion
    assert d(src, with_tag, frozenset({"Photoshop", "IPTC"})) == ["-IFD0:IPTC-NAA="]
    assert d(src, with_tag, frozenset({"Photoshop"})) == []
    assert d(src, without, frozenset({"Photoshop", "IPTC"})) == []
    assert d(with_tag, with_tag, frozenset({"Photoshop", "IPTC"})) == []


def test_photoshop_resources_reads_the_8bim_blocks():
    name = resource(0x0BB7, b"abc", name=b"odd")             # a Pascal name and odd data
    assert tiffraw.photoshop_resources(IRB + name + b"\0\0") == [
        (0x03ED, IRB[12:28]), (0x0404, IPTC), (0x0BB7, b"abc")]
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.photoshop_resources(b"8BIX" + IRB[4:])
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.photoshop_resources(IRB[:-4])


# --- the purge: copies an earlier version wrote ------------------------------------------------------

def _carried_before_dev13(real):
    """carried_groups as every version before 3.4.0-dev13 answered: the IPTC only through a 33723
    of the source."""
    def old(src, dst):
        out = real(src, dst)
        if 33723 not in tiffraw.read_structure(src).pages[0].tags:
            out = out - {"IPTC"}
        return out
    return old


@need_tools
def test_delete_old_tiffs_releases_a_copy_that_holds_the_iptc_twice(tmp_path, monkeypatch, capsys):
    """The copy dev2-dev12 wrote of an IRB-only file (the same command, carried_groups as it was):
    its 33723 duplicates the backup's IPTC2. dev12: `METADATA_MISMATCH (IPTC:CodedCharacterSet
    added; +4 more)`, kept."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, tags0=[IRB_TAG])
    with monkeypatch.context() as m:
        m.setattr(tw, "carried_groups", _carried_before_dev13(tw.carried_groups))
        rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0, out
    assert not no_iptc_tag_anywhere(src), "the copy as the earlier versions wrote it"
    assert "EnvelopeRecordVersion: 4" in exif(src, "-a", "-G0", "-s", "-s", "-IPTC:all")
    ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, src)
    assert ok and detail.startswith("IDENTICAL"), detail


@need_tools
def test_delete_old_tiffs_releases_the_copy_v330_wrote(tmp_path, v330):  # noqa: F811
    """v3.3.0 itself, mode 9, on the IRB-only file. dev12: kept, "edited after it was written?"."""
    folder = tmp_path / ROUTES["plain"]
    src = make_tif(folder, tags0=[IRB_TAG])
    v330_compress(v330, folder)
    assert not no_iptc_tag_anywhere(src)
    ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, src)
    assert ok and detail.startswith("IDENTICAL"), detail


def test_a_duplicate_is_only_the_same_value_in_the_photoshop_block():
    """_iptc_from_photoshop_block: the backup's IPTC2 with the SAME value; another value, another
    group or a key the backup does not hold is an addition."""
    old = {"IPTC2:Caption-Abstract": "Legenda ç 伊豆沼", "IPTC2:Keywords": ["kw one", "伊豆沼"]}
    f = ct._iptc_from_photoshop_block
    assert f("IPTC:Caption-Abstract", "Legenda ç 伊豆沼", old)
    assert f("IPTC:Keywords", ["kw one", "伊豆沼"], old)
    assert not f("IPTC:Caption-Abstract", "edited", old)
    assert not f("IPTC:Keywords", ["kw one"], old)
    assert not f("IPTC:Headline", "x", old)
    assert not f("XMP-dc:Caption-Abstract", "Legenda ç 伊豆沼", old)


@need_tools
def test_an_iptc_added_to_a_file_without_any_is_still_an_addition(tmp_path, monkeypatch, capsys):
    """A guard: the backup has no IPTC at all, its copy has a caption -> kept, as before."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder)
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0, out
    exif(src, "-q", "-overwrite_original", "-IPTC:Caption-Abstract=added later")
    ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, src)
    assert not ok and "IPTC:Caption-Abstract added" in str(detail), detail


# --- C-2(b): measured, not shipped ----------------------------------------------------------------

def _silverfast_like(folder: Path) -> Path:
    """Big-endian, the IPTC typed LONG (SilverFast r9's provia_slide.tif), only DateCreated."""
    iptc = ds(2, 55, b"20190508")
    iptc += b"\0" * (-len(iptc) % 4)
    longs = struct.unpack(f">{len(iptc) // 4}I", iptc)
    return make_tif(folder, tags0=[(33723, 4, len(longs), longs, True)], byteorder=">")


@need_tools
def test_exiftool_writes_the_record_version_back_so_the_purge_tolerates_it(tmp_path, monkeypatch,
                                                                         capsys):
    """A guard, and the measurement behind not shipping C-2(b): a delete of
    ApplicationRecordVersion in the same command as the copy does not hold (exiftool writes it
    back), so the copy of such a scan gains it, and Delete OLD_TIFFs tolerates it (round 41)."""
    folder = tmp_path / ROUTES["pct"]
    src = _silverfast_like(folder)
    rc, out = compress(folder, monkeypatch, capsys, "9", "--no-safe-mode")
    assert rc == 0 and "OK (Uncompressed -> ZIP)" in out, out
    got = exif(src, "-a", "-G1", "-s", "-s", "-IPTC:all")
    assert "DateCreated: 2019:05:08" in got and "ApplicationRecordVersion: 4" in got, got
    ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, src)
    assert ok and detail.startswith("IDENTICAL"), detail
    # the same-command delete, measured directly on what magick writes
    plain = tmp_path / "plain"
    plain.mkdir()
    a, b = plain / "a.tif", plain / "b.tif"
    a.write_bytes((folder / "OLD_TIFFs" / NAME).read_bytes())
    subprocess.run(["magick", str(a), "-compress", "zip", str(b)], check=True, timeout=120)
    exif(b, "-q", "-overwrite_original", "-tagsfromfile", str(a), "-all:all#",
         "-IPTC:ApplicationRecordVersion=", "-IPTC:EnvelopeRecordVersion=")
    assert "ApplicationRecordVersion: 4" in exif(b, "-a", "-G1", "-s", "-s", "-IPTC:all")


# --- C-3: XPosition / YPosition ---------------------------------------------------------------------

POSITIONS = [(286, "2I", 1, (12345, 10000), True), (287, "2I", 1, (1, 2), True)]


@need_tools
@pytest.mark.parametrize("mode", ["8", "9"])
def test_a_page_position_comes_back_as_the_source_wrote_it(tmp_path, monkeypatch, capsys, mode):
    """dev12: XPosition 1.2345 in came back 1.233333349 (370/300), `OK`, and the purge said
    IDENTICAL."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, tags0=POSITIONS)
    want = {c: page_tags(src)[c].value for c in (286, 287)}
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out
    assert {c: page_tags(src)[c].value for c in (286, 287)} == want
    assert exif(src, "-s3", "-n", "-IFD0:XPosition") == "1.2345"
    if mode == "9":
        ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, src)
        assert ok, detail


@need_tools
def test_every_page_keeps_its_position(tmp_path, monkeypatch, capsys):
    """Two pages, each with its own positions (mode 9, Safe Mode off)."""
    folder = tmp_path / ROUTES["pct"]
    second = [(286, "2I", 1, (777, 1000), True), (287, "2I", 1, (3, 10), True)]
    src = make_tif(folder, tags0=POSITIONS, tags1=second)
    want = [{c: page_tags(src, i)[c].value for c in (286, 287)} for i in (0, 1)]
    rc, out = compress(folder, monkeypatch, capsys, "9", "--no-safe-mode")
    assert rc == 0 and "OK (Uncompressed -> ZIP)" in out, out
    assert [{c: page_tags(src, i)[c].value for c in (286, 287)} for i in (0, 1)] == want


def test_the_gate_compares_a_page_position(tmp_path):
    """286/287 are off REWRITE_MAY_CHANGE: a rounded position is a difference (the purge keeps a
    pair an earlier version wrote that way); 297 stays on it (Q6)."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, "s (1).tif", tags0=POSITIONS)
    rounded = make_tif(folder, "r (1).tif", tags0=[(286, "2I", 1, (370, 300), True), POSITIONS[1]])
    assert tw.tiff_metadata_diff(str(src), str(rounded)) == [
        "page 0: tag 286 [1.2345] -> [1.2333333333333334]"]
    assert not {286, 287} & tw.REWRITE_MAY_CHANGE and 297 in tw.REWRITE_MAY_CHANGE


@need_tools
def test_a_source_without_positions_is_written_as_before(tmp_path, monkeypatch, capsys):
    """A guard: magick's 0 where the source had none is not compared, as before."""
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder)
    rc, out = compress(folder, monkeypatch, capsys, "8")
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out


# --- C-4: ExifVersion -----------------------------------------------------------------------------

@need_tools
def test_no_exif_version_is_added(tmp_path, monkeypatch, capsys):
    """An EXIF directory without ExifVersion (Photoshop CS6, Windows Photos). dev12: 0232 added."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, exif_entries=[DATE])
    assert "ExifIFD:ExifVersion" not in tw.tiff_facts(str(src)).present
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out
    assert exif(src, "-s3", "-ExifIFD:ExifVersion") == ""
    assert exif(src, "-s3", "-ExifIFD:DateTimeOriginal") == "2020:01:02 03:04:05"


@need_tools
def test_an_exif_version_the_source_has_is_kept(tmp_path, monkeypatch, capsys):
    """A guard: VueScan's 0221 stays 0221."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, exif_entries=[DATE, VERSION_0221])
    rc, out = compress(folder, monkeypatch, capsys, "8")
    assert rc == 0, out
    assert exif(src, "-s3", "-ExifIFD:ExifVersion") == "0221"


def test_the_lists():
    """ExifVersion is one of WRITER_INVENTED_TAGS (and so read by tiff_facts); the IPTC record
    versions are not (C-2(b)); X/YPosition are not on REWRITE_MAY_CHANGE (C-3)."""
    assert "ExifIFD:ExifVersion" in tw.WRITER_INVENTED_TAGS
    assert "-ExifVersion#" in tw._FACT_TAGS     # tiff_facts reads it: `present` says what to keep
    assert not set(tw.IPTC_RECORD_VERSION_TAGS) & set(tw.WRITER_INVENTED_TAGS)
    assert tw.invented_tag_deletions(frozenset(), 1)[-1] == "-ExifIFD:ExifVersion="
    assert tw.invented_tag_deletions(frozenset({"ExifIFD:ExifVersion"}), 1)[-1] != \
        "-ExifIFD:ExifVersion="
