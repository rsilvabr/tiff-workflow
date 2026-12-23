"""Audit round 63, first half (63a), step 1: tiffraw.exif_directories, the reader copy-exif decides with. It
is held to exiftool's own reading (`-n -D`), on made blocks and, with TW_FUJI_FIXTURES, on the real pairs."""

import json
import os
import shutil
import struct
import subprocess
from pathlib import Path

import pytest

import exifgen as g
from tiff_workflow import tiffraw as tr

needs_exiftool = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")
FUJI = os.environ.get("TW_FUJI_FIXTURES")

CAMERA = dict(
    ifd0=[(271, "A", "FUJIFILM"), (272, "A", "FinePix S5Pro  "), (274, "S", 1), (282, "R", (300, 1)),
          (33432, "A", " " * 511)],
    exif=[(33434, "R", (10, 2500)), (33437, "R", (283, 100)), (34855, "S", 400), (36864, "U", b"0221"),
          (36867, "A", "2025:03:09 10:12:07"), (37380, "r", (-1, 3)), (37381, "R", (2828427, 1000000)),
          (37510, "U", b"ASCII\0\0\0hello"), (42034, "R", [(24, 1), (70, 1), (0, 0), (0, 0)])],
    gps=[(0, "B", [2, 3, 0, 0]), (1, "A", "N"), (2, "R", [(35, 1), (40, 1), (5188, 100)])],
    interop=[(1, "A", "R98"), (2, "U", b"0100")])
READING = ["-j", "-n", "-D", "-G1", "-a", "-u", "-IFD0:all", "-ExifIFD:all", "-GPS:all", "-InteropIFD:all"]


def exiftool_reading(path):
    """{(directory, code): [numbers] or text} by exiftool; its file operand goes on stdin, in UTF-8."""
    r = subprocess.run(["exiftool", "-@", "-"], capture_output=True,
                       input="\n".join(["-charset", "filename=utf8", *READING, str(path)]).encode() + b"\n")
    out = {}
    for key, v in json.loads(r.stdout)[0].items():
        if isinstance(v, dict):
            out[key.split(":")[0], int(v["id"])] = v["val"]
    return out


def held_to_exiftool(path):
    """Compare every tag exiftool lists with exif_directories' bytes; returns how many were compared."""
    mine = tr.exif_directories(path)
    theirs = exiftool_reading(path)
    assert theirs, "exiftool read nothing: the test would prove nothing"
    skip = set(tr.EXIF_POINTERS) | {37500, 50341, 700, 33723, 34377, 34675}   # directories and blocks
    assert {k for k in mine.entries if k[1] not in skip} == {k for k in theirs if k[1] not in skip}
    compared = 0
    for key, want in theirs.items():
        e = mine.entries.get(key)
        if key[1] in skip or e is None or e.value is None or "Binary data" in str(want):
            continue
        numbers = tr.numbers(tr.Tag(e.type, e.count, e.value, 0, len(e.value)), mine.byteorder)
        if e.type == 2:
            assert e.value.split(b"\0")[0].decode("utf-8").rstrip() == str(want).rstrip(), key
            compared += 1
        elif e.type in (3, 4, 5, 10) and key[0] != "GPS":
            if key[1] in (37378, 37381):                # exiftool turns the APEX values around
                numbers = [2 ** (n / 2) for n in numbers]
            elif key[1] == 37377:
                numbers = [2 ** -n for n in numbers]
            got = [float(x) for x in str(want).replace("undef", "nan").replace("inf", "nan").split()]
            for a, b in zip(numbers, got):
                assert a != a or b != b or a == pytest.approx(b, rel=1e-9) or (a == 0 and b != b), key
            assert len(numbers) == len(got), key
            compared += 1
    return compared


@needs_exiftool
@pytest.mark.parametrize("bo", ["<", ">"])
@pytest.mark.parametrize("kind", ["jpeg", "raf", "tiff"])
def test_the_reader_against_exiftool(tmp_path, kind, bo):
    d = tmp_path / "伊豆沼 [x] 50%off"
    d.mkdir()
    path = getattr(g, kind)(d / {"jpeg": "a.jpg", "raf": "a.RAF", "tiff": "a.tif"}[kind], bo=bo, **CAMERA)
    assert held_to_exiftool(path) >= 12
    got = tr.exif_directories(path)
    assert got.byteorder == bo and not got.twice
    assert got.entries["ExifIFD", 37510].value == b"ASCII\0\0\0hello"
    assert got.entries["IFD0", 33432].value == b" " * 511 + b"\0"


@needs_exiftool
@pytest.mark.skipif(not FUJI, reason="TW_FUJI_FIXTURES is not set")
def test_the_reader_against_exiftool_on_the_real_pairs():
    files = [p for p in Path(FUJI).rglob("*") if p.suffix.lower() in (".jpg", ".raf", ".tif")]
    assert len(files) >= 10
    for p in files:
        assert held_to_exiftool(p) >= (15 if p.suffix.lower() != ".tif" else 10), p


def test_no_exif_is_not_cannot_be_read(tmp_path):
    assert tr.exif_directories(g.jpeg(tmp_path / "bare.jpg")) == tr.NO_EXIF
    png = tmp_path / "a.jpg"
    png.write_bytes(b"\x89PNG\r\n\x1a\n" + bytes(40))
    whole = g.jpeg_bytes(g.block(**CAMERA))
    (tmp_path / "cut.jpg").write_bytes(whole[:300])
    (tmp_path / "empty.jpg").write_bytes(b"")
    raf = g.raf(tmp_path / "cut.raf", **CAMERA).read_bytes()
    (tmp_path / "cut.raf").write_bytes(raf[:-20])
    for name in ("a.jpg", "cut.jpg", "empty.jpg", "cut.raf", "gone.jpg"):
        with pytest.raises(tr.TiffRawError):
            tr.exif_directories(tmp_path / name)


def test_an_exif_block_of_two_segments_is_joined(tmp_path):
    """exiftool writes an EXIF over 64 KB so, and reads it so."""
    block = g.block(ifd0=[(271, "A", "FUJIFILM")], exif=[(37500, "U", bytes(range(256)) * 400), (34855, "S", 200)])
    first, rest = block[:65527], block[65527:]
    p = tmp_path / "long.jpg"
    p.write_bytes(g.jpeg_bytes(first, after=g.segment(0xE1, b"Exif\0\0" + rest)))
    got = tr.exif_directories(p)
    assert got.entries["ExifIFD", 37500].value == bytes(range(256)) * 400
    assert got.entries["ExifIFD", 34855].count == 1


def _patched(path, old, new):
    data = path.read_bytes()
    assert data.count(old) == 1
    path.write_bytes(data.replace(old, new))
    return path


def test_loops_counts_and_values_outside(tmp_path):
    """A damaged block ends in an error or in an entry that says why, never in an endless walk."""
    p = g.jpeg(tmp_path / "loop.jpg", ifd0=[(271, "A", "FUJIFILM")], exif=[(34855, "S", 200)])
    data = bytearray(p.read_bytes())
    at = data.index(struct.pack("<HHI", 34665, 4, 1))
    good = bytes(data)
    data[at + 8:at + 12] = struct.pack("<I", 8)                 # the EXIF directory is page 0 itself
    p.write_bytes(bytes(data))
    with pytest.raises(tr.TiffRawError, match="ExifIFD directory"):
        tr.exif_directories(p)
    data[at + 8:at + 12] = struct.pack("<I", 0x7FFFFFF0)        # outside
    p.write_bytes(bytes(data))
    with pytest.raises(tr.TiffRawError, match="outside"):
        tr.exif_directories(p)
    data = bytearray(good)
    at = data.index(struct.pack("<HHI", 271, 2, 9))
    data[at + 4:at + 8] = struct.pack("<I", 0x7FFFFFF0)         # a text of 2 GB
    p.write_bytes(bytes(data))
    got = tr.exif_directories(p).entries
    assert got["IFD0", 271].value is None and "outside" in got["IFD0", 271].why
    assert got["ExifIFD", 34855].value
    data = bytearray(good)
    data[at + 2:at + 4] = struct.pack("<H", 77)                 # a type nobody knows
    p.write_bytes(bytes(data))
    assert "unknown type 77" in tr.exif_directories(p).entries["IFD0", 271].why
    # a directory that claims more entries than the block holds
    n = data.index(struct.pack("<I", 8), 0) + 4
    data = bytearray(good)
    data[n:n + 2] = struct.pack("<H", 4000)
    p.write_bytes(bytes(data))
    with pytest.raises(tr.TiffRawError):
        tr.exif_directories(p)


def test_a_tag_given_twice(tmp_path):
    """A real phone JPEG has Orientation twice (MV-30): the same contents are one tag, others are named."""
    same = g.jpeg(tmp_path / "a.jpg", ifd0=[(274, "S", 6), (274, "S", 6)])
    assert not tr.exif_directories(same).twice
    other = g.jpeg(tmp_path / "b.jpg", ifd0=[(274, "S", 6), (274, "S", 1)])
    assert tr.exif_directories(other).twice == {("IFD0", 274)}


def second(**dirs):
    return g.segment(0xE1, b"Exif\0\0" + g.block(**dirs))


@pytest.mark.parametrize("raf", [False, True])
@pytest.mark.parametrize("what,before,after,cut", [
    ("an equal second EXIF", b"", second(**CAMERA), 0), ("an empty one", b"", b"\xff\xe1\0\x08Exif\0\0", 0),
    ("an empty one first", b"\xff\xe1\0\x08Exif\0\0", b"", 0), ("stray bytes after it", b"", b"\0\0", 0),
    ("stray bytes before it", b"\0\xff\0\x12", b"", 0), ("a cut after it", b"", b"", 60),
    ("a cut inside the next segment", b"", b"\xff\xe2\x70\0", 0)])
def test_rubbish_around_a_whole_exif(tmp_path, raf, what, before, after, cut):
    """The check of 63a, minor 4: v3.4.0 copied these, the first half of the round refused them."""
    whole = tr.exif_directories(g.jpeg(tmp_path / "a.jpg", **CAMERA))
    data = g.jpeg_bytes(g.block(**CAMERA), before, after)
    data = data[:len(data) - cut]
    if raf:
        data = b"FUJIFILMCCD-RAW ".ljust(84, b"\0") + struct.pack(">II", 160, len(data)) + bytes(68) + data
    (tmp_path / "b.jpg").write_bytes(data)
    assert tr.exif_directories(tmp_path / "b.jpg") == whole, what


def test_a_second_exif_that_differs_and_a_gps_directory_nowhere_are_named(tmp_path):
    p = tmp_path / "a.jpg"
    p.write_bytes(g.jpeg_bytes(g.block(**CAMERA), after=second(ifd0=[(271, "A", "x")])))
    got = tr.exif_directories(p)
    assert got.lost == ("a second EXIF block that differs",) and got.first == g.block(**CAMERA)
    assert got.entries == tr.exif_directories(g.jpeg(tmp_path / "b.jpg", **CAMERA)).entries
    for code, name in ((34853, "GPS"), (40965, "InteropIFD")):
        for to in (0, 8, 60000):                # nowhere, page 0 again, outside
            block = bytearray(g.block(**CAMERA))
            at = block.find(struct.pack("<HHI", code, 4, 1))
            block[at + 8:at + 12] = struct.pack("<I", to)
            p.write_bytes(g.jpeg_bytes(bytes(block)))
            got = tr.exif_directories(p)
            assert len(got.lost) == 1 and got.lost[0].startswith(f"its {name} directory ("), got.lost
            assert got.entries["ExifIFD", 34855] and not [k for k in got.entries if k[0] == name]


def test_rubbish_that_hides_whether_there_was_an_exif_is_no_answer(tmp_path):
    p = tmp_path / "a.jpg"
    for data in (g.jpeg_bytes(None)[:20], g.jpeg_bytes(None)[:2] + bytes(70000) + g.jpeg_bytes(None)[2:]):
        p.write_bytes(data)
        with pytest.raises(tr.TiffRawError):
            tr.exif_directories(p)


@pytest.mark.parametrize("read", [tr.exif_directories, tr.read_structure])
def test_the_values_of_one_file_have_a_limit_together(tmp_path, monkeypatch, read):
    """The check of 63a, minor 8: 600 entries pointing at the same 60 MB made 36 GB of a small file."""
    monkeypatch.setattr(tr, "SHARED_VALUES", 5000)
    n, at = 60, 2000
    raw = b"II" + struct.pack("<HIH", 42, 8, n) + b"".join(
        struct.pack("<HHII", 60000 + i, 1, 1000, at) for i in range(n)) + bytes(4)
    (tmp_path / "a.tif").write_bytes(raw.ljust(at + 1000, b"x"))
    with pytest.raises(tr.TiffRawError, match="more bytes than the file"):
        read(str(tmp_path / "a.tif"))
    monkeypatch.setattr(tr, "SHARED_VALUES", 60000)
    read(str(tmp_path / "a.tif"))


def test_an_interop_directory_outside_does_not_cost_the_rest(tmp_path):
    p = g.jpeg(tmp_path / "a.jpg", ifd0=[(271, "A", "x")], exif=[(34855, "S", 200)], interop=[(1, "A", "R98")])
    data = bytearray(p.read_bytes())
    at = data.index(struct.pack("<HHI", 40965, 4, 1))
    data[at + 8:at + 12] = struct.pack("<I", 0x00FFFFF0)
    p.write_bytes(bytes(data))
    got = tr.exif_directories(p).entries
    assert got["ExifIFD", 34855].count == 1 and got["ExifIFD", 40965].value is None


def test_a_page_block_is_not_loaded(tmp_path):
    """The ICC profile, the XMP, IPTC and Photoshop blocks of a TIFF are others' business."""
    p = g.tiff(tmp_path / "a.tif", ifd0=[(700, "B", list(b"<x/>" * 10)), (305, "A", "hello")])
    got = tr.exif_directories(p).entries
    assert got["IFD0", 700].value is None and got["IFD0", 700].why == "not loaded"
    assert got["IFD0", 305].value == b"hello\0"
