"""Audit round 48 (3.4.0-dev14): what the metadata gate reads (the audit of 2026-12-10: C-1, C-5;
owner's answers Q3, Q4), round 47's checker m3 (copy-exif) and m4, and its docs m1/m2.

- C-1: a tag exiftool does not know, in the EXIF or GPS directory, was invisible to the gate's
  reading (no `-u`) and to the copy (-all:all# copies known tags only): a rewrite dropped it with
  OK, and Delete OLD_TIFFs let the backup -- its last copy -- go. The reading has `-u` now
  (tw.METADATA_READING): the tag lost is an ERROR, and the purge keeps the backup.
- C-5: the gate compared a white list of groups and never saw the IPTC inside a Photoshop block
  (exiftool's IPTC2) nor PrintIM. Every group is compared now but a named list
  (tw._DIFF_NOT_COMPARED); round 41's record versions and round 47's duplicates are matched in
  the IPTC of any block, so the copies older versions wrote of such files are not kept again.
- m4: a source with an IPTC tag AND another IPTC in its Photoshop block: ImageMagick writes the
  tag's IPTC into the block, the block's own datasets were lost with OK -- an ERROR now.
- m3: copy-exif copied a TIFF's IPTC onto itself (the charset, round 28) also when its IPTC lives
  only in the Photoshop block: a new IPTC tag without the charset ('???') and without the times,
  and with --compress-zip magick wrote that tag over the block. No self-copy without a tag now.

The IPTC is read DIRECTLY (exiftool -IPTC:all, the Photoshop block's datasets with tiffraw).
Real ImageMagick and exiftool; every fixture in a hostile folder (Japanese, [ ], a space, '%',
parentheses), built under a plain name and renamed.
"""

import ast
import os
import struct
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round34 import exif  # noqa: E402
from test_audit_round39 import ROUTES  # noqa: E402
from test_audit_round40 import purge  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round47 import (DATE, IPTC, IRB, IRB_TAG, NAME, ds, iptc_read, make_tif,  # noqa: E402
                                md5, no_iptc_tag_anywhere, page_tags, photoshop_iptc, resource)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

#: An EXIF tag no exiftool knows (auditor C's repro): ASCII in the EXIF directory.
BEEF = (0xBEEF, 2, 17, b"private-exif-tag\0")
#: PrintIM (0xC4A5, UNDEFINED) as Epson / Fuji write it in the EXIF directory: version 0300,
#: two entries.
PRINTIM_DATA = (b"PrintIM\0" + b"0300" + b"\0\0" + struct.pack("<H", 2)
                + struct.pack("<HI", 0x0001, 0x00160016) + struct.pack("<HI", 0x0002, 0x00000001))
PRINTIM = (0xC4A5, 7, len(PRINTIM_DATA), PRINTIM_DATA)


def add_gps(path: Path, entries):
    """Append a GPS directory holding `entries` [(code, type, count, 4 bytes)] to a little-endian
    TIFF and a new IFD0 that points to it (34853), as test_audit_round47.add_exif_ifd does for
    the EXIF directory."""
    data = bytearray(path.read_bytes())
    ifd0 = struct.unpack_from("<I", data, 4)[0]
    n = struct.unpack_from("<H", data, ifd0)[0]
    old = [bytes(data[ifd0 + 2 + 12 * i: ifd0 + 14 + 12 * i]) for i in range(n)]
    nxt = struct.unpack_from("<I", data, ifd0 + 2 + 12 * n)[0]
    data += b"\0" * (len(data) & 1)
    gps_at = len(data)
    body = b"".join(struct.pack("<HHI", c, t, k) + v + b"\0" * (4 - len(v))
                    for c, t, k, v in sorted(entries))
    data += struct.pack("<H", len(entries)) + body + struct.pack("<I", 0)
    new0 = len(data)
    old.append(struct.pack("<HHII", 34853, 4, 1, gps_at))
    old.sort(key=lambda e: struct.unpack("<H", e[:2])[0])
    data += struct.pack("<H", len(old)) + b"".join(old) + struct.pack("<I", nxt)
    struct.pack_into("<I", data, 4, new0)
    path.write_bytes(bytes(data))


GPS_VERSION = (0, 1, 4, bytes([2, 3, 0, 0]))
GPS_PRIVATE = (0x0050, 2, 4, b"abc\0")


def unknown_exif_file(folder: Path, name=NAME, gps=True, **kw) -> Path:
    src = make_tif(folder, name, exif_entries=[DATE, BEEF], **kw)
    if gps:
        add_gps(src, [GPS_VERSION, GPS_PRIVATE])
    return src


def unknown_tags(path) -> str:
    return exif(path, "-u", "-G1", "-s", "-ExifIFD:all", "-GPS:all")


# --- C-1: an unknown EXIF / GPS tag ------------------------------------------------------------

def test_the_reading_is_one_and_reads_the_unknown_tags():
    """One reading (tw.METADATA_READING, through tw.metadata_readings) for the comparator and the
    purge's additions; `-u` in it, `-U` not (measured, not adopted)."""
    assert "-u" in tw.METADATA_READING and "-U" not in tw.METADATA_READING
    for path in (ROOT / "tiff_workflow" / "common.py", ROOT / "tiff_workflow" / "wizard.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        literal = [n for n in ast.walk(tree) if isinstance(n, ast.Constant) and n.value == "-G0:1"]
        assert len(literal) == (1 if path.name == "common.py" else 0), path


@need_tools
@pytest.mark.parametrize("mode", ["8", "0"])
def test_an_unknown_exif_or_gps_tag_lost_is_an_error(tmp_path, monkeypatch, capsys, mode):
    """dev13: `OK`, the two tags gone from the file that took the original's place (mode 8), or
    from the copy whose backup the purge then deleted (mode 0)."""
    folder = tmp_path / ROUTES["pct"]
    src = unknown_exif_file(folder)
    before = md5(src)
    assert "Exif_0xbeef" in unknown_tags(src) and "GPS_0x0050" in unknown_tags(src)
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 1 and f"OK (Uncompressed -> ZIP) | {NAME}" not in out, out
    assert "ExifIFD:Exif_0xbeef lost" in out, out
    assert md5(src) == before, "the original untouched"
    assert not (folder / "OLD_TIFFs").exists() or not any((folder / "OLD_TIFFs").iterdir())


@need_tools
def test_delete_old_tiffs_keeps_a_backup_whose_copy_lost_an_unknown_tag(tmp_path, monkeypatch):
    """The pair every version before dev14 wrote: the copy without the two tags. dev13:
    `IDENTICAL`, the backup deleted."""
    folder = tmp_path / ROUTES["pct"]
    backup = unknown_exif_file(folder / "OLD_TIFFs")
    copy = make_tif(folder, exif_entries=[DATE])
    add_gps(copy, [GPS_VERSION])
    ok, detail = ct._compare_tiff_metadata(backup, copy)
    assert not ok and ct._lost_something(detail), detail
    assert "ExifIFD:Exif_0xbeef lost" in detail.differences
    assert "GPS:GPS_0x0050 lost" in detail.differences
    assert purge(monkeypatch, folder) is False, "False: a backup was kept"
    assert backup.exists(), "the backup -- the tags' last copy -- is kept"


@need_tools
def test_the_padded_conversion_refuses_to_lose_an_unknown_tag(tmp_path):
    """auditor C's padded_exifunk.tif. dev13: `status=ok`, 0xBEEF gone from the 8-bit file."""
    src = unknown_exif_file(tmp_path / ROUTES["pct"], padded=True, gps=False)
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status != "ok", r
    assert "Exif_0xbeef" in str(r), r


@need_tools
def test_a_file_whose_unknown_tags_come_through_is_written(tmp_path, monkeypatch, capsys):
    """A guard: an unknown tag in IFD0 (a page tag: tiffraw carries it, as SilverFast's 35244)
    and the gate with `-u` passes a healthy rewrite; the purge lets the backup go."""
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, tags0=[(35244, "s", 0, "Kodak Gold 200", True)], exif_entries=[DATE])
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out
    ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / NAME, folder / NAME)
    assert ok and detail.startswith("IDENTICAL"), detail


# --- C-5: every group but a named list ---------------------------------------------------------

def test_the_groups_compared():
    c = tw.diff_compared
    for key in ("IPTC:Caption-Abstract", "IPTC2:Caption-Abstract", "IPTC3:Keywords",
                "PrintIM:PrintIMVersion", "PrintIM:PrintIM_0x0001", "ExifIFD:Exif_0xbeef",
                "GPS:GPS_0x0050", "InteropIFD:InteropIndex", "Photoshop:Photoshop_0x0fa0",
                "MakerNotes:Nikon:Nikon_0x0e23", "XMP-dc:Title", "PhotoMechanic:ColorClass",
                "SomeGroupNobodyListed:Tag"):
        assert c(key), key
    for key in ("IFD0:Make", "IFD1:ImageWidth", "IFD12:XPosition", "SubIFD:ImageWidth",
                "SubIFD1:BitsPerSample", "ICC_Profile:ProfileDescription",
                "ICC-header:ProfileVersion", "File:FileType", "System:FileSize",
                "Composite:ImageSize", "ExifTool:Warning", "XMP-xmpMM:History",
                "XMP-x:XMPToolkit", "SourceFile"):
        assert not c(key), key


def test_an_iptc_record_version_in_any_block():
    v = tw.is_iptc_record_version
    assert v("IPTC:EnvelopeRecordVersion") and v("IPTC2:ApplicationRecordVersion")
    assert v("IPTC3:EnvelopeRecordVersion")
    assert not v("IPTC2:Caption-Abstract") and not v("XMP-x:EnvelopeRecordVersion")
    assert not v("IPTCX:EnvelopeRecordVersion") and not v("Photoshop:ApplicationRecordVersion")


@need_tools
def test_the_gate_sees_the_iptc_of_the_photoshop_block(tmp_path):
    """repro_C5_blind_groups.py: a copy whose Photoshop block lost the caption and the time.
    dev13: no difference."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, tags0=[IRB_TAG])
    poorer = (ds(1, 90, b"\x1b%G") + ds(2, 55, b"20210723") + ds(2, 25, b"kw one")
              + ds(2, 25, "伊豆沼".encode()))
    irb = IRB[:IRB.index(b"8BIM\x04\x04")] + resource(0x0404, poorer)
    copy = make_tif(folder, "copy (1).tif", tags0=[(34377, 7, len(irb), irb, True)])
    diff = tw.tiff_metadata_diff(str(src), str(copy))
    assert "IPTC2:Caption-Abstract lost" in diff and "IPTC2:TimeCreated lost" in diff, diff
    assert all(isinstance(x, tw.Lost) for x in diff if "IPTC2" in x)


@need_tools
def test_the_gate_sees_printim(tmp_path):
    """PrintIM inside the EXIF directory (the Fuji Hyper Utility TIFF): a copy without it.
    dev13: no difference."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, exif_entries=[DATE, PRINTIM])
    assert "PrintIMVersion" in exif(src, "-G1", "-s", "-PrintIM:all")
    copy = make_tif(folder, "copy (1).tif", exif_entries=[DATE])
    assert "PrintIM:PrintIMVersion lost" in tw.tiff_metadata_diff(str(src), str(copy))


@need_tools
def test_a_copy_that_only_gained_record_versions_in_its_photoshop_block_lets_the_backup_go(
        tmp_path, monkeypatch):
    """A guard (dev13 did not read IPTC2 at all): the copies dev2-dev12 wrote of an IRB-only file
    hold the two record versions inside the Photoshop block too (round 47's checker). Read now,
    they are tolerated there as in the IPTC tag; the copy is released."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_tif(folder / "OLD_TIFFs", tags0=[IRB_TAG])
    charset = ds(1, 90, b"\x1b%G")
    assert IPTC.startswith(charset)
    iptc = (ds(1, 0, b"\x00\x04") + charset + ds(2, 0, b"\x00\x04") + IPTC[len(charset):])
    irb = IRB[:IRB.index(b"8BIM\x04\x04")] + resource(0x0404, iptc)
    copy = make_tif(folder, tags0=[(34377, 7, len(irb), irb, True),
                                   (33723, 7, len(iptc), iptc, True)])
    read = exif(copy, "-a", "-G1", "-s", "-IPTC:all")
    assert "[IPTC2]" in read and "EnvelopeRecordVersion" in read and "[IPTC]" in read, read
    ok, detail = ct._compare_tiff_metadata(backup, copy)
    assert ok and detail.startswith("IDENTICAL"), detail


@need_tools
def test_a_copy_that_edited_the_photoshop_blocks_iptc_keeps_the_backup(tmp_path):
    """A copy whose block's caption was EDITED (not only a record version) keeps the backup.
    dev13: IDENTICAL (blind)."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_tif(folder / "OLD_TIFFs", tags0=[IRB_TAG])
    caption = ds(2, 120, "Legenda ç 伊豆沼".encode())
    assert IPTC.count(caption) == 1
    edited = IPTC.replace(caption, ds(2, 120, "Outra legenda".encode()))
    irb = IRB[:IRB.index(b"8BIM\x04\x04")] + resource(0x0404, edited)
    copy = make_tif(folder, tags0=[(34377, 7, len(irb), irb, True)])
    ok, detail = ct._compare_tiff_metadata(backup, copy)
    assert not ok and "IPTC2:Caption-Abstract" in detail.differences[0], detail


# --- m4: an IPTC tag and another IPTC in the Photoshop block -----------------------------------

TAG_IPTC = ds(1, 90, b"\x1b%G") + ds(2, 120, "Legenda da tag 伊豆沼".encode())
BLOCK_IPTC = (ds(1, 90, b"\x1b%G") + ds(2, 120, "Legenda do bloco".encode())
              + ds(2, 105, "Manchete do bloco".encode()))
BOTH = [(33723, 7, len(TAG_IPTC), TAG_IPTC, True),
        (34377, 7, len(resource(0x0404, BLOCK_IPTC)), resource(0x0404, BLOCK_IPTC), True)]


@need_tools
@pytest.mark.parametrize("mode", ["8", "9"])
def test_a_photoshop_blocks_own_iptc_overwritten_is_an_error(tmp_path, monkeypatch, capsys, mode):
    """dev13: `OK`, the block's headline and caption replaced by the tag's (magick writes the tag's
    IPTC into the block); the purge said IDENTICAL."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, tags0=BOTH)
    before = md5(src)
    assert "Manchete do bloco" in iptc_read(src)
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 1 and "IPTC2:" in out, out
    assert md5(src) == before, "the original untouched"
    assert tiffraw.iptc_datasets(BLOCK_IPTC) == photoshop_iptc(src)


@need_tools
def test_delete_old_tiffs_keeps_a_backup_whose_blocks_iptc_was_overwritten(tmp_path, monkeypatch):
    """The pair dev13 wrote: the copy's block holds the tag's IPTC. dev13: IDENTICAL, deleted."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_tif(folder / "OLD_TIFFs", tags0=BOTH)
    overwritten = resource(0x0404, TAG_IPTC)
    copy = make_tif(folder, tags0=[BOTH[0], (34377, 7, len(overwritten), overwritten, True)])
    ok, detail = ct._compare_tiff_metadata(backup, copy)
    assert not ok and ct._lost_something(detail), detail
    assert "IPTC2:Headline lost" in detail.differences
    assert purge(monkeypatch, folder) is False, "False: a backup was kept"
    assert backup.exists()


# --- fail closed, and the maker-note offsets ---------------------------------------------------

#: The EXIF tags the writers invent (tw.WRITER_INVENTED_TAGS) as v3.3.0 added them to a master
#: that had none: ColorSpace 65535, ComponentsConfiguration, ExifVersion.
INVENTED = [(0xA001, 3, 1, struct.pack("<H", 65535)), (0x9101, 7, 4, bytes([1, 2, 3, 0])),
            (36864, 7, 4, b"0232")]          # exiftool's value (round 53: any other is an edit)
#: An EXIF tag of the photo's own: BodySerialNumber.
SERIAL = (0xA431, 2, 9, b"SN-12345\0")


@need_tools
def test_a_copy_that_gained_an_exif_tag_keeps_the_backup(tmp_path, monkeypatch):
    """C-5's other side: the purge reads what the copy ADDS in every compared group, EXIF too
    (dev13 read XMP and the IPTC tag only: `IDENTICAL`, the backup deleted)."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_tif(folder / "OLD_TIFFs", exif_entries=[DATE])
    copy = make_tif(folder, exif_entries=[DATE, SERIAL])
    ok, detail = ct._compare_tiff_metadata(backup, copy)
    assert not ok and "ExifIFD:SerialNumber added" in str(detail), detail
    assert purge(monkeypatch, folder) is False, "False: a backup was kept"
    assert backup.exists()


@need_tools
def test_a_copy_that_only_gained_the_invented_exif_tags_lets_the_backup_go(tmp_path, monkeypatch):
    """A guard (measured: 59 of the 125 pairs v3.3.0 wrote of the test set): the ColorSpace /
    ComponentsConfiguration / ExifVersion every version before 3.4.0-dev2 (dev13) added, which
    known_issues.md lists and every earlier purge released, do not keep a backup now."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_tif(folder / "OLD_TIFFs", exif_entries=[DATE])
    copy = make_tif(folder, exif_entries=[DATE, *INVENTED])
    added = exif(copy, "-G1", "-s", "-ExifIFD:ColorSpace", "-ExifIFD:ExifVersion")
    assert "ColorSpace" in added and "ExifVersion" in added, added
    ok, detail = ct._compare_tiff_metadata(backup, copy)
    assert ok, detail
    assert purge(monkeypatch, folder) is True
    assert not backup.exists()


@need_tools
def test_a_reading_that_fails_is_never_a_pass(tmp_path, monkeypatch):
    """A guard: exiftool failing, or answering something that is not one JSON object per file."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, exif_entries=[DATE])
    copy = make_tif(folder, "copy (1).tif", exif_entries=[DATE])
    assert tw.tiff_metadata_diff(str(src), str(copy)) == []

    def failing(args, **kw):
        raise tw.ToolError("exiftool failed", "Error: boom", 1)
    monkeypatch.setattr(tw, "exiftool", failing)
    assert tw.tiff_metadata_diff(str(src), str(copy))[-1].startswith("the metadata cannot be read")
    monkeypatch.setattr(tw, "exiftool", lambda args, **kw: "[{}, {}]")
    assert tw.tiff_metadata_diff(str(src), str(copy))[-1].startswith("the metadata cannot be read")
    with pytest.raises(ValueError):
        tw.metadata_readings([src, copy])


def test_an_unknown_maker_note_tag_is_compared_by_value():
    """A guard: MAKER_NOTE_OFFSET_TAGS stays a list of NAMES; an unknown maker-note tag (`-u`
    reads Nikon's 0x0e23 on every NX Studio TIFF) is held to its value, never excused as an
    offset."""
    assert tw._is_maker_note_offset("MakerNotes:Nikon:PreviewImageStart")
    assert not tw._is_maker_note_offset("MakerNotes:Nikon:Nikon_0x0e23")


# --- m3: copy-exif on a TIFF whose IPTC lives only in its Photoshop block ----------------------

def copy_exif(folder: Path, *extra) -> str:
    env = dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="")
    r = subprocess.run([sys.executable, str(ROOT / "convert_tiff.py"), "copy-exif",
                        "--input-dir", str(folder), "--workers", "1", *extra],
                       env=env, capture_output=True, timeout=300, cwd=str(folder.parent))
    out = r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")
    assert r.returncode == 0, out[-3000:]
    return out


RECORD_VERSIONS = {(1, 0), (2, 0)}


@need_tools
@pytest.mark.parametrize("zip_", [False, True])
def test_copy_exif_leaves_the_photoshop_blocks_iptc_alone(tmp_path, zip_):
    """dev13: a NEW IPTC tag made from the block, without the charset ('Legenda ç ???') nor the
    time; with --compress-zip magick then wrote it over the block: the original text gone.
    With --compress-zip the block is still not carried byte for byte here -- the camera JPEG's
    XResolution lands on the TIFF and magick rewrites the block's resolution resource (round
    47's checker, m5) -- so the IPTC is copied back, the record versions added and the tag
    written a second time, as before round 47 (no loss; round 53). Without it, nothing changes."""
    folder = tmp_path / ROUTES["pct"]
    tiff = make_tif(folder, tags0=[IRB_TAG])
    before = iptc_read(tiff)
    jpeg = folder.parent / "cam.jpg"
    tw.magick_run(["-size", "64x48", "gradient:", str(jpeg)])
    # 72 dpi, where the block says 300: no loss (audit round 55's fix pass). In inches: with no unit
    # (1) ImageMagick writes 2 in the TIFF, and the metadata check refuses it, as compress always did
    tw.exiftool(["-overwrite_original", "-EXIF:Make=FUJIFILM", "-EXIF:Model=FinePix S5Pro",
                 "-IFD0:XResolution=72", "-IFD0:YResolution=72", "-IFD0:ResolutionUnit=inches",
                 str(jpeg)])
    os.replace(jpeg, folder / (Path(NAME).stem + ".jpg"))
    out = copy_exif(folder, *(["--compress-zip"] if zip_ else []))
    assert ("OK+ZIP" if zip_ else "OK |") in out, out
    assert exif(tiff, "-s3", "-IFD0:Make") == "FUJIFILM", "the camera's tags are copied"
    if not zip_:
        assert iptc_read(tiff) == before, "the IPTC, read directly, is the source's"
        assert no_iptc_tag_anywhere(tiff)
        assert page_tags(tiff)[34377].value == IRB
        return
    assert tw.ifd0_compression(str(tiff)) == "Adobe Deflate"
    source = tiffraw.iptc_datasets(IPTC)
    block = photoshop_iptc(tiff)
    assert [d for d in block if (d[0], d[1]) not in RECORD_VERSIONS] == source, \
        "the block's IPTC: the source's datasets, nothing lost or changed"
    tag = page_tags(tiff).get(33723)
    if tag is not None:
        assert tiffraw.iptc_datasets(tag.value) == block, "a second copy of the block, no more"
    read = iptc_read(tiff)
    for line in before.splitlines():
        assert line in read, line


@need_tools
def test_copy_exif_still_relabels_an_iptc_tag_of_its_own(tmp_path):
    """A guard (round 28): a TIFF with its own IPTC tag still gets the self-copy -- the argument
    list as before."""
    folder = tmp_path / ROUTES["pct"]
    own = ds(2, 120, b"Latin caption")
    tiff = make_tif(folder, tags0=[(33723, 7, len(own), own, True)])
    from tiff_workflow import copy_exif_to_tiff as cx
    assert cx._tiff_has_iptc_tag(str(tiff)) is True
    assert cx._tiff_has_iptc_tag(str(make_tif(folder, "irb (1).tif", tags0=[IRB_TAG]))) is False
    bad = folder / "not a tiff (1).tif"
    bad.write_bytes(b"JUNK" * 10)
    assert cx._tiff_has_iptc_tag(str(bad)) is None
    assert cx._jpeg_copy_args("JPEG", "j.jpg", "", "t.tif", self_copy=True)[:3] == [
        "-tagsfromfile", "@", "-IPTC:All"]
    assert cx._jpeg_copy_args("JPEG", "j.jpg", "", "t.tif", self_copy=False)[:2] == [
        "-tagsfromfile", "j.jpg"]
