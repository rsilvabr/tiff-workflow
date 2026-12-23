"""Audit round 63b, step 1: the gate of copy-exif (tw.exif_copy_diff) and one planted change for each thing it
claims to see. The written file is made here, byte by byte, from the TIFF and the plan; nothing of exiftool is
between the change and the gate but in the two tests of a maker note."""

import shutil
import struct

import pytest

import exifgen as g
from tiff_workflow import common as tw
from tiff_workflow import tiffraw as tr

SHOT = "2025:03:09 10:12:07"
SOURCE = dict(ifd0=[(271, "A", "FUJIFILM"), (305, "A", "camera")],
              exif=[(34855, "S", 100), (33437, "R", (28, 10)), (36867, "A", SHOT)], gps=[(6, "R", (50, 1)), (5, "B", 0)])


class File:
    """A TIFF of two pages with everything the gate names, as lists that a test changes before write()."""

    def __init__(self, bo="<"):
        self.bo = bo
        big = bytes(range(256)) * 20
        short = lambda code, *v: (code, 3, len(v), struct.pack(f"{bo}{len(v)}H", *v))       # noqa: E731
        size = [short(256, 8), short(257, 8), short(258, 8), short(259, 1), short(262, 1), short(277, 1), short(278, 4)]
        self.pages = [
            [*size, self.t(305, "A", "Hyper"), self.t(315, "A", "me"), self.t(700, "RAW", (1, 6, b"<xmp/>")),
             self.t(33723, "RAW", (7, 5, b"\x1c\x02\x05\x00\x00")), self.t(34377, "RAW", (1, 4, b"8BIM")),
             self.t(34675, "U", b"profile"), self.t(50000, "U", big), self.t(65001, "S", 9), self.t(282, "R", (300, 1))],
            [self.t(254, "L", 1), *size, self.t(305, "A", "Page two"), self.t(50001, "U", big[1:])]]
        self.strips = [[b"\1" * 32, b"\2" * 32], [b"\3" * 32, b"\4" * 32]]
        self.exif = [self.t(42036, "A", "by hand"), self.t(37380, "r", (-1, 3)), self.t(37500, "U", b"the TIFF's note")]
        self.gps = [self.t(18, "A", "WGS-84"), self.t(5, "B", 1)]
        self.interop = [self.t(1, "A", "R98")]

    def t(self, code, kind, v):
        return (code, *g.value(self.bo, kind, v))

    def set(self, where, code, kind=None, v=None):
        """Replace (or, without a value, remove) a tag of `where`: a list of entries."""
        where[:] = [e for e in where if e[0] != code] + ([self.t(code, kind, v)] if kind else [])

    def write(self, path, first=0):
        """`first`: that many unused bytes before the strips, so that two files have them in other places."""
        bo, out = self.bo, bytearray((b"II" if self.bo == "<" else b"MM") + struct.pack(self.bo + "HI", 42, 0))
        out += bytes(first)

        def directory(entries):
            """Its values, then the directory: (offset, where its next pointer is)."""
            rows = []
            for code, typ, n, raw in sorted(entries):
                if len(raw) > 4:
                    out.extend(bytes(len(out) % 2))
                    rows.append((code, typ, n, struct.pack(bo + "I", len(out))))
                    out.extend(raw)
                else:
                    rows.append((code, typ, n, raw.ljust(4, b"\0")))
            out.extend(bytes(len(out) % 2))
            at = len(out)
            out.extend(struct.pack(bo + "H", len(rows)) + b"".join(struct.pack(bo + "HHI", *r[:3]) + r[3] for r in rows))
            out.extend(bytes(4))
            return at, len(out) - 4
        link = 4
        long = lambda code, *v: (code, 4, len(v), struct.pack(f"{bo}{len(v)}I", *v))        # noqa: E731
        for i, (tags, strips) in enumerate(zip(self.pages, self.strips)):
            offsets = []
            for s in strips:
                offsets.append(len(out))
                out += s
            tags = [*tags, long(273, *offsets), long(279, *map(len, strips))]
            if i == 0:
                exif = [*self.exif, *([long(40965, directory(self.interop)[0])] if self.interop else [])]
                tags += [long(34665, directory(exif)[0])] if exif else []
                tags += [long(34853, directory(self.gps)[0])] if self.gps else []
            at, nxt = directory(tags)
            out[link:link + 4] = struct.pack(bo + "I", at)
            link = nxt
        path.write_bytes(bytes(out))
        return str(path)


def bring(f):
    """What the plan of SOURCE over a File does, done right."""
    f.set(f.pages[0], 271, "A", "FUJIFILM")
    for code, kind, v in SOURCE["exif"]:
        f.set(f.exif, code, kind, v)
    f.set(f.gps, 6, "R", (50, 1))
    f.set(f.gps, 5, "B", 0)


def gate(tmp_path, change=lambda f: None, bo="<", source=SOURCE, first=64, blocks=()):
    """The gate's answer for a written file with `change` made to it."""
    tiff = File(bo).write(tmp_path / "a.tif")
    after = File(bo)
    bring(after)
    change(after)
    side = after.write(tmp_path / "side.tif", first)
    src = tr.exif_directories(g.jpeg(tmp_path / "a.jpg", **source))
    before = tr.exif_directories(tiff)
    return tw.exif_copy_diff(tiff, side, tw.exif_copy_plan(src, before, "JPEG"), src, before, blocks)


@pytest.mark.parametrize("bo", ["<", ">"])
def test_what_was_planned_passes(tmp_path, bo):
    assert gate(tmp_path, bo=bo) == ([], [], [], False)


def strip(f):
    f.strips[1][1] = b"\4" * 31 + b"\5"


def two_strips(f):
    f.strips[0].reverse()


def page_gone(f):
    del f.pages[1], f.strips[1]


def shorter(f):
    f.strips[0][1] = f.strips[0][1][:-1]


def retyped(f):
    f.pages[0] = [(c, 4, n, struct.pack("<I", 9)) if c == 65001 else (c, t, n, v) for c, t, n, v in f.pages[0]]


def tag(page, code, kind=None, v=None):
    return lambda f: f.set(f.pages[page], code, kind, v)


def of(name, code, kind=None, v=None):
    return lambda f: f.set(getattr(f, name), code, kind, v)


BIG = bytes(range(256)) * 20


@pytest.mark.parametrize("change,said", [
    (strip, ["the picture of page 1"]), (two_strips, ["the picture of page 0"]),
    (shorter, ["the picture of page 0", "StripByteCounts"]), (page_gone, ["2 page(s) are 1"]),
    (tag(0, 305, "A", "camera"), ["Software"]), (tag(0, 305), ["Software"]), (retyped, ["SerialNumber"]),
    (tag(0, 65001, "S", 8), ["SerialNumber"]), (tag(0, 282, "R", (72, 1)), ["XResolution"]),
    (tag(0, 282, "R", (600, 2)), ["XResolution"]), (tag(0, 257, "S", 9), ["ImageHeight"]),
    (tag(0, 700, "RAW", (1, 6, b"<xmq/>")), ["XMP"]), (tag(0, 33723), ["IPTC"]), (tag(0, 34377, "RAW", (1, 4, b"8BIN")), ["Photoshop block"]),
    (tag(0, 34675, "U", b"profilf"), ["colour profile"]), (tag(1, 305, "A", "Page 2"), ["page 1 Software"]),
    (tag(1, 254), ["page 1 SubfileType"]), (tag(1, 270, "A", "new"), ["page 1 ImageDescription"]),
    (tag(0, 50000, "U", BIG[:-1] + b"x"), ["tag 50000"]), (tag(1, 50001), ["page 1 tag 50001"]),
    (of("exif", 42036, "A", "by hanD"), ["LensModel"]), (of("exif", 42036), ["LensModel"]),
    (of("exif", 37380, "r", (-2, 6)), ["ExposureCompensation"]), (of("gps", 18, "A", "TOKYO"), ["GPSMapDatum"]),
    (of("interop", 1, "A", "R03"), ["tag 1"]), (of("exif", 37500), ["MakerNotes"])])
def test_one_change_of_the_tiffs_own_is_seen(tmp_path, change, said):
    got = gate(tmp_path, change)
    assert got.changed == said and (got.missing, got.added) == ([], []), got


@pytest.mark.parametrize("change,missing,added", [
    (of("exif", 34855), ["ISO"], []), (of("exif", 34855, "S", 101), ["ISO"], []), (of("exif", 33437, "R", (29, 10)), ["FNumber"], []),
    (of("exif", 33437, "R", (14, 5)), [], []), (tag(0, 271), ["Make"], []), (of("gps", 6, "R", (51, 1)), ["GPSAltitude"], []),
    (of("exif", 40961, "S", 65535), [], ["ColorSpace"]), (tag(0, 270, "A", "x"), [], ["ImageDescription"]),
    (of("gps", 0, "B", [2, 3, 0, 0]), [], ["GPSVersionID"])])
def test_what_of_the_source_did_not_come_and_what_nobody_asked_for(tmp_path, change, missing, added):
    assert gate(tmp_path, change) == (missing, [], added, False)


@pytest.mark.parametrize("change,said", [
    (lambda f: None, []), (tag(0, 50000, "U", BIG[:-1] + b"x"), ["tag 50000"]), (tag(1, 50001, "U", BIG[:-1]), ["page 1 tag 50001"]),
    (tag(0, 50000, "U", BIG + b"x"), ["tag 50000"])])
def test_a_tag_too_large_to_load_is_compared_from_the_files(tmp_path, monkeypatch, change, said):
    """tiffraw answers None for a value over 64 MB (Photoshop's layers), and None is None: the prototype's hole."""
    monkeypatch.setattr(tr, "MAX_LOADED_VALUE", 1000)
    s = tr.read_structure(File().write(tmp_path / "x.tif"))
    assert s.pages[0].tags[50000].value is None and s.pages[1].tags[50001].value is None
    assert gate(tmp_path, change).changed == said


def test_a_value_over_64_mb_for_real(tmp_path):
    big = bytearray(65 << 20)

    def layers(f):
        f.set(f.pages[0], 37724, "U", big)
    real = File.__init__

    def both(self, bo="<"):
        real(self, bo)
        layers(self)
    File.__init__ = both
    try:
        assert gate(tmp_path) == ([], [], [], False)
        assert gate(tmp_path, tag(0, 37724, "U", big[:-1] + b"x")).changed == ["Photoshop layers"]
    finally:
        File.__init__ = real


def test_the_caller_judges_the_blocks_it_names_and_no_other(tmp_path):
    def change(f):
        f.set(f.pages[0], 700, "RAW", (1, 6, b"<xmq/>"))
        f.set(f.pages[0], 33723, "RAW", (7, 5, b"\x1c\x02\x06\x00\x00"))
    assert gate(tmp_path, change, blocks=(700,)).changed == ["IPTC"]
    assert gate(tmp_path, change, blocks=(700, 33723)).changed == []


def test_another_byte_order_is_another_file(tmp_path):
    tiff = File("<").write(tmp_path / "a.tif")
    side = File(">").write(tmp_path / "b.tif")
    d = tr.exif_directories(tiff)
    got = tw.exif_copy_diff(tiff, side, tw.exif_copy_plan(tr.NO_EXIF, d, "JPEG"), tr.NO_EXIF, d)
    assert got.changed[0] == "the byte order"


@pytest.mark.parametrize("code,typ", [(330, 4), (330, 13), (519, 4), (50002, 13)])
def test_a_pointer_nobody_follows_is_never_the_same(tmp_path, code, typ):
    """SubIFDs above all: neither their tags nor their pictures are looked at (0 of the 118 real TIFFs)."""
    f = File()
    f.pages[1].append((code, typ, 1, struct.pack("<I", 8)))
    path = f.write(tmp_path / "a.tif")
    d = tr.exif_directories(path)
    assert tr.unfollowed(tr.read_structure(path)) == [(1, code)]
    with pytest.raises(tr.TiffRawError, match="points at something"):
        tw.exif_copy_diff(path, path, tw.exif_copy_plan(tr.NO_EXIF, d, "JPEG"), tr.NO_EXIF, d)


@pytest.mark.parametrize("damage", ["cut", "gone", "strip outside", "counts"])
def test_a_file_that_cannot_be_read_is_never_the_same(tmp_path, damage):
    tiff = File().write(tmp_path / "a.tif")
    d = tr.exif_directories(tiff)
    plan = tw.exif_copy_plan(tr.NO_EXIF, d, "JPEG")
    side = tmp_path / "side.tif"
    data = bytearray((tmp_path / "a.tif").read_bytes())
    if damage == "cut":
        data = data[:len(data) // 2]
    page = tr.read_structure(tiff).pages[1]
    if damage == "strip outside":
        data[page.tags[273].offset:][:4] = b""
        data[page.tags[273].offset:page.tags[273].offset + 4] = struct.pack("<I", len(data) - 5)
    if damage == "counts":
        at = page.offset + 2 + 12 * sorted(page.tags).index(279)
        data[at + 4:at + 12] = struct.pack("<II", 1, 32)
    if damage != "gone":
        side.write_bytes(bytes(data))
    with pytest.raises(tr.TiffRawError):
        tw.exif_copy_diff(tiff, str(side), plan, tr.NO_EXIF, d)


@pytest.mark.parametrize("reading,said", [("same", []), ("other", ["MakerNotes"]), ("none", ["MakerNotes"]), ("fails", ["MakerNotes"])])
def test_the_tiffs_own_note_written_anew(tmp_path, monkeypatch, reading, said):
    """Decision 9: exiftool wrote the TIFF's own maker note in other bytes. It stays a WARN while it reads the same."""
    def readings(paths, timeout=None):
        if reading == "fails":
            raise tw.ToolError("fake")
        a = {"MakerNotes:FujiFilm:Quality": "FINE", "MakerNotes:FujiFilm:PreviewImageStart": 1, "ExifIFD:ISO": 1}
        b = dict(a, **{"MakerNotes:FujiFilm:PreviewImageStart": 2, "ExifIFD:ISO": 2})
        if reading == "other":
            b["MakerNotes:FujiFilm:Quality"] = "NORMAL"
        return [{}, {}] if reading == "none" else [a, b]
    monkeypatch.setattr(tw, "metadata_readings", readings)
    got = gate(tmp_path, of("exif", 37500, "U", b"the TIFF's notE"))
    assert (got.changed, got.note_rewritten) == (said, True)


def test_two_blocks_of_a_jpeg_beside_its_exif(tmp_path):
    """tiffraw.jpeg_blocks: what the plan asks before it starts exiftool for the XMP and the IPTC."""
    xmp = g.segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0<x/>")
    irb = g.segment(0xED, b"Photoshop 3.0\0" + b"8B") + g.segment(0xED, b"Photoshop 3.0\0" + b"IM")
    icc = g.segment(0xE2, b"ICC_PROFILE\0\2\2two") + g.segment(0xE2, b"ICC_PROFILE\0\1\2one ")
    for after, want in ((b"", (False, b"", b"")), (xmp, (True, b"", b"")), (irb + icc, (False, b"8BIM", b"one two")),
                        (icc + b"\0\0" + xmp, (True, b"", b"one two"))):
        assert tr.jpeg_blocks(g.jpeg(tmp_path / "a.jpg", after=after, **SOURCE)) == want
    assert tr.jpeg_blocks(g.raf(tmp_path / "a.raf", **SOURCE)) == (False, b"", b"")
    for bad in (b"", b"\x89PNG"):
        (tmp_path / "b.jpg").write_bytes(bad)
        with pytest.raises(tr.TiffRawError):
            tr.jpeg_blocks(tmp_path / "b.jpg")


@pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")
def test_what_exiftool_really_writes_passes(tmp_path):
    f = File()
    f.set(f.exif, 37500)
    f.set(f.pages[0], 700)
    f.set(f.pages[0], 34377)
    tiff = f.write(tmp_path / "a.tif")
    src = tr.exif_directories(g.jpeg(tmp_path / "a.jpg", **SOURCE))
    before = tr.exif_directories(tiff)
    plan = tw.exif_copy_plan(src, before, "JPEG")
    side = str(tmp_path / "side.tif")
    tw.exiftool(["-q", "-o", side, "-tagsfromfile", str(tmp_path / "a.jpg"), *tw.exif_copy_args("JPEG", plan),
                 *tw.exif_copy_deletions(plan), tiff])
    assert tw.exif_copy_diff(tiff, side, plan, src, before) == ([], [], [], False)
