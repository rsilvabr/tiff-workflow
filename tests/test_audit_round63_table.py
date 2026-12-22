"""Audit round 63a, step 2: what copy-exif carries (tw.EXIF_COPY_TABLE). Each test is a row of the plan's
table or of its decisions, run through the real backend and exiftool: the TIFF before, the source and the
TIFF after are compared with tiffraw.exif_directories, tag by tag."""

import os
import re
import shutil
from pathlib import Path

import pytest

import exifgen as g
from backends import COPY_EXIF, LANES, run_backend
from tiff_workflow import common as tw
from tiff_workflow import copy_exif_to_tiff as cx
from tiff_workflow import tiffraw as tr

pytestmark = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")

#: another installation's copy_exif_to_tiff.py runs instead (the proof that a test fails on an older version)
SCRIPT = os.environ.get("TW_COPY_EXIF_SCRIPT", COPY_EXIF)
SHOT = "2025:03:09 10:12:07"
#: a Fuji S5 Pro's JPEG in small: the empty Copyright and comment, the colour tags, hundredths in the APEX values
FUJI = dict(
    ifd0=[(271, "A", "FUJIFILM"), (272, "A", "FinePix S5Pro  "), (274, "S", 1), (282, "R", (72, 1)),
          (283, "R", (72, 1)), (296, "S", 2), (305, "A", "Digital Camera FinePix S5Pro"), (306, "A", SHOT),
          (318, "R", [(313, 1000), (329, 1000)]), (33432, "A", " " * 511),
          (319, "R", [(64, 100), (33, 100), (21, 100), (71, 100), (15, 100), (6, 100)]),
          (529, "R", [(299, 1000), (587, 1000), (114, 1000)]), (531, "S", 2)],
    exif=[(33434, "R", (10, 2200)), (33437, "R", (280, 100)), (34850, "S", 3), (34855, "S", 100),
          (36864, "U", b"0221"), (36867, "A", SHOT), (36868, "A", SHOT), (37121, "U", b"\1\2\3\0"),
          (37377, "r", (778, 100)), (37378, "R", (297, 100)), (37381, "R", (300, 100)), (37386, "R", (3500, 100)),
          (37510, "U", b"ASCII\0\0\0" + b"\0" * 40), (40960, "U", b"0100"), (40961, "S", 0xFFFF),
          (40962, "L", 4256), (40963, "L", 2848), (41486, "R", (1861, 1)), (41487, "R", (1861, 1)),
          (41488, "S", 3), (42240, "R", (22, 10))],
    interop=[(1, "A", "R03"), (2, "U", b"0100")])
#: a Hyper Utility TIFF: Make, Model, its own program and date, no EXIF directory
HYPER = [(271, "A", "FUJIFILM"), (272, "A", "FinePix S5Pro"), (305, "A", "FUJIFILM RAW FILE CONVERTER Plug-In"),
         (306, "A", "2025:03:11 23:16:33"), (33432, "A", " " * 40)]


def also(base, **more):
    """`base` with entries added or replaced (a code given as a bare number goes)."""
    out = {k: list(v) for k, v in base.items()}
    for d, entries in more.items():
        if entries is None:
            out.pop(d, None)
            continue
        gone = {e if isinstance(e, int) else e[0] for e in entries}
        out[d] = [e for e in out.get(d, []) if e[0] not in gone] + [e for e in entries if not isinstance(e, int)]
    return out


class Pair:
    """A TIFF and its JPEG (or RAF) in a hostile folder, and what one run did."""

    def __init__(self, tmp_path, source=FUJI, ifd0=HYPER, raf=False, bo="<", folder="伊豆沼 [x] é", **dirs):
        self.dir = tmp_path / folder
        self.dir.mkdir(exist_ok=True)
        self.cwd = tmp_path
        self.tiff = g.tiff(self.dir / "_DSF1.tif", ifd0=ifd0, bo=bo, **dirs)
        self.source = (g.raf(self.dir / "_DSF1.RAF", **source) if raf else g.jpeg(self.dir / "_DSF1.jpg", **source))
        self.before = tr.exif_directories(self.tiff)
        self.bytes_before = self.tiff.read_bytes()

    def run(self, *args, exit_code=0):
        r = run_backend(LANES[1], SCRIPT, ["--input-dir", self.dir, "--no-safe-mode", *args], self.cwd)
        rc, out = r.returncode, r.stdout
        lines = [ln.split("] ", 1)[1] for ln in out.splitlines() if re.search(r"\| \[\d+/\d+\] ", ln)]
        assert len(lines) == 1, out
        self.line = lines[0]
        assert rc == exit_code, out
        self.after = tr.exif_directories(self.tiff)
        return self.line

    def value(self, d, code, which="after"):
        e = getattr(self, which).entries.get((d, code))
        if e is None:
            return None
        numbers = tw._exif_numbers(e, getattr(self, which).byteorder)
        return tw._exif_text(e) if numbers is None else numbers[0] if len(numbers) == 1 else numbers


def test_an_ordinary_fuji_pair(tmp_path):
    """The rows an S3/S5 pair meets, in one go: exact values (A1), the TIFF's colour (A2) and resolution, its
    program and date, no empty text over nothing, nothing invented; OK without a note, and a second run writes
    the same values. v3.4.0: 2.8 for 2.83, 72 dpi, white point, Software and ModifyDate of the JPEG."""
    p = Pair(tmp_path)
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    src = tr.exif_directories(p.source)
    for code in (33434, 33437, 34850, 34855, 36864, 36867, 36868, 37377, 37378, 37381, 37386, 40960, 41486, 41488):
        key = ("ExifIFD", code)
        assert tw.same_exif_value(key, src.entries[key], "<", p.after.entries[key], "<"), code
    assert abs(p.value("ExifIFD", 37381) - 3) < 1e-7 and abs(p.value("ExifIFD", 37377) - 7.78) < 1e-6
    assert (p.value("IFD0", 282), p.value("IFD0", 283), p.value("IFD0", 296)) == (300, 300, 2)
    for key in (("IFD0", 318), ("IFD0", 319), ("IFD0", 529), ("IFD0", 531), ("ExifIFD", 40961),
                ("ExifIFD", 42240), ("ExifIFD", 37121), ("ExifIFD", 40962), ("ExifIFD", 37510)):
        assert key not in p.after.entries, key
    assert not [k for k in p.after.entries if k[0] == "GPS"]
    for key in (("IFD0", 305), ("IFD0", 306), ("IFD0", 33432), ("IFD0", 271), ("IFD0", 272)):
        assert p.after.entries[key] == p.before.entries[key], key
    first = p.after
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    moved = {("IFD0", 273), ("IFD0", 34665)}
    assert {k: e for k, e in p.after.entries.items() if k not in moved} == {
        k: e for k, e in first.entries.items() if k not in moved}


@pytest.mark.parametrize("bo", ["<", ">"])
def test_the_tiffs_own_colour_and_resolution_stay(tmp_path, bo):
    own = HYPER + [(282, "R", (240, 1)), (283, "R", (240, 1)), (296, "S", 2), (318, "R", [(3457, 10000), (3585, 10000)]),
                   (285, "A", "page one"), (286, "R", (5, 4))]
    p = Pair(tmp_path, source=also(FUJI, ifd0=[(285, "A", "jpeg page"), (286, "R", (9, 1)), (532, "R", [(0, 1)] * 6)]),
             ifd0=own, bo=bo, exif=[(40961, "S", 1), (42240, "R", (18, 10))])
    assert p.run().startswith("OK |")
    for key in (("IFD0", 282), ("IFD0", 283), ("IFD0", 296), ("IFD0", 318), ("IFD0", 285), ("IFD0", 286),
                ("ExifIFD", 40961), ("ExifIFD", 42240)):
        assert p.after.entries[key].value == p.before.entries[key].value, key
    assert ("IFD0", 532) not in p.after.entries and ("IFD0", 319) not in p.after.entries


def test_a_tiff_without_a_resolution_gets_none(tmp_path):
    p = Pair(tmp_path, ifd0=HYPER + [(None, "S", 0)])
    assert p.run().startswith("OK |")
    assert not {("IFD0", 282), ("IFD0", 283), ("IFD0", 296)} & set(p.after.entries)


def test_a_raf_leaves_its_previews_focal_plane(tmp_path):
    p = Pair(tmp_path, raf=True)
    assert p.run() == "OK | _DSF1.tif <= _DSF1.RAF [EXIF from RAW]"
    assert ("ExifIFD", 41486) not in p.after.entries and p.value("ExifIFD", 37386) == 35


TEXTS = [("IFD0", 270, "ImageDescription", 37510), ("IFD0", 315, "Artist", 0), ("IFD0", 33432, "Copyright", 0),
         ("ExifIFD", 37510, "UserComment", 0), ("IFD0", 40091, "XPTitle", 0), ("IFD0", 40092, "XPComment", 0),
         ("IFD0", 40094, "XPKeywords", 0)]


def text(code, value):
    if code in (40091, 40092, 40094):       # Explorer's, UTF-16
        raw = (value + "\0").encode("utf-16-le")
        return code, "RAW", (1, len(raw), raw)
    return (code, "U", b"ASCII\0\0\0" + value.encode()) if code == 37510 else (code, "A", value)


@pytest.mark.parametrize("d,code,name,_", TEXTS)
@pytest.mark.parametrize("mine,its,wanted,warn", [
    ("The Owner", "", "The Owner", False), ("The Owner", "   ", "The Owner", False),
    ("The Owner", "The Owner", "The Owner", False), ("The Owner", "Another", "The Owner", True),
    ("", "Another", "Another", False), (None, "Another", "Another", False), (None, "  ", None, False),
    ("  ", "", "  ", False)])
def test_the_four_texts(tmp_path, d, code, name, _, mine, its, wanted, warn):
    """The TIFF's when it has text, else the source's when that has text; both and different: a WARN that names
    it, in every run -- the JPEG's may have been changed since. Explorer's texts too (63b). Every Fuji S3/S5 file has a Copyright of 511
    spaces and an empty comment: v3.4.0 emptied the TIFF's with them, `OK`."""
    where = "ifd0" if d == "IFD0" else "exif"
    source = also(FUJI, **{where: [text(code, its)]})
    own = also(dict(ifd0=HYPER, exif=[(34855, "S", 100)]), **{where: [code if mine is None else text(code, mine)]})
    p = Pair(tmp_path, source=source, **own)
    line = p.run()
    e = p.after.entries.get((d, code))
    if wanted is None:
        assert e is None
    elif code > 40000:
        assert e.value.rstrip(b"\0 ") == wanted.encode("utf-16-le").rstrip(b"\0 ")
    else:
        assert e.value.rstrip(b"\0 ") == text(code, wanted)[2][:99].encode().rstrip() if code != 37510 else \
            e.value.rstrip(b"\0 ") == text(code, wanted)[2].rstrip(b"\0 ")
    if mine is not None and wanted == mine:
        assert e == p.before.entries[d, code], "the TIFF's own bytes"
    kept = f"[kept the TIFF's own {name}]"
    assert (kept in line, line.startswith("WARN (EXIF copied) |")) == (warn, warn), line
    assert (kept in p.run()) == warn


@pytest.mark.parametrize("mine,its,wanted", [("X", "Y", "X"), ("  ", "Y", "Y"), (None, "Y", "Y"), ("X", " ", "X")])
@pytest.mark.parametrize("code", [305, 316, 11, 269])
def test_the_program_that_wrote_the_file(tmp_path, code, mine, its, wanted):
    """Software (the owner's decision 1) and its like: the TIFF's stays, without a word."""
    own = [e for e in HYPER if e[0] != code] + ([] if mine is None else [(code, "A", mine)])
    p = Pair(tmp_path, source=also(FUJI, ifd0=[(code, "A", its)]), ifd0=own)
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert p.value("IFD0", code) == wanted


# --- the dates: a date, its fraction and its zone are one moment --------------------------------------

def test_the_modify_date_stays_with_its_own_fraction_and_zone(tmp_path):
    """e1 part A of the second opinion: the kept date of the export got the JPEG's `.20+09:00`."""
    source = also(FUJI, exif=[(37520, "A", "20"), (36880, "A", "+09:00")])
    p = Pair(tmp_path, source=source)
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert p.value("IFD0", 306) == "2025:03:11 23:16:33"
    assert ("ExifIFD", 37520) not in p.after.entries and ("ExifIFD", 36880) not in p.after.entries


def test_a_tiff_without_a_modify_date_gets_the_whole_moment(tmp_path):
    source = also(FUJI, exif=[(37520, "A", "20")])
    p = Pair(tmp_path, source=source, ifd0=[e for e in HYPER if e[0] != 306], exif=[(36880, "A", "+01:00")])
    p.run()
    assert (p.value("IFD0", 306), p.value("ExifIFD", 37520)) == (SHOT, "20")
    assert ("ExifIFD", 36880) not in p.after.entries, "a zone without its date was another moment's"


@pytest.mark.parametrize("date,frac,zone,what", [(36867, 37521, 36881, "date replaced"),
                                                 (36868, 37522, 36882, "CreateDate replaced")])
def test_a_replaced_date_takes_its_fraction_and_zone_along(tmp_path, date, frac, zone, what):
    """e1 part B: the new date kept the old `.13+09:00`. A member the source lacks goes in the same command,
    and the line says the date was replaced -- once: the second run is silent."""
    own = [(date, "A", "2025:03:09 11:12:07"), (frac, "A", "13"), (zone, "A", "+09:00")]
    p = Pair(tmp_path, exif=own)
    dry = p.run("--dry-run")
    assert p.tiff.read_bytes() == p.bytes_before
    note = f"[{what}: 2025:03:09 11:12:07.13+09:00 -> {SHOT}]"
    assert dry.startswith("WARN (dry run: EXIF) |") and note in dry
    line = p.run()
    assert line.startswith("WARN (EXIF copied) |") and note in line
    assert p.value("ExifIFD", date) == SHOT
    assert ("ExifIFD", frac) not in p.after.entries and ("ExifIFD", zone) not in p.after.entries
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"


def test_an_equal_date_keeps_the_fraction_only_the_tiff_has(tmp_path):
    p = Pair(tmp_path, exif=[(36867, "A", SHOT), (37521, "A", "13"), (36881, "A", "+09:00")])
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert (p.value("ExifIFD", 37521), p.value("ExifIFD", 36881)) == ("13", "+09:00")


def test_another_zone_is_another_moment(tmp_path):
    p = Pair(tmp_path, source=also(FUJI, exif=[(36881, "A", "+09:00")]),
             exif=[(36867, "A", SHOT), (36881, "A", "-03:00")])
    assert f"[date replaced: {SHOT}-03:00 -> {SHOT}+09:00]" in p.run()
    assert p.value("ExifIFD", 36881) == "+09:00"


@pytest.mark.parametrize("blank", ["", "    :  :     :  :  ", "0000:00:00 00:00:00", " " * 19])
def test_a_blank_date_is_never_brought(tmp_path, blank):
    source = also(FUJI, exif=[(36867, "A", blank), (37521, "A", "77"), (36868, "A", blank)])
    p = Pair(tmp_path, source=source, exif=[(36867, "A", "2025:03:09 11:12:07"), (37521, "A", "13")])
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert (p.value("ExifIFD", 36867), p.value("ExifIFD", 37521)) == ("2025:03:09 11:12:07", "13")
    assert ("ExifIFD", 36868) not in p.after.entries


@pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")
def test_a_stale_xmp_date_is_named_and_not_changed(tmp_path):
    """Programs that prefer the XMP go on showing the old date: named once, with the replaced one."""
    p = Pair(tmp_path, exif=[(36867, "A", "2025:03:09 11:12:07")])
    tw.exiftool(["-q", "-overwrite_original", "-XMP-photoshop:DateCreated=2025:03:09 11:12:07",
                 f"-XMP-xmp:CreateDate={SHOT}", "-IPTC:DateCreated=2025:03:08", str(p.tiff)])
    xmp = tr.read_structure(str(p.tiff)).pages[0].tags[700].value
    for args in (["--dry-run"], []):
        line = p.run(*args)
        assert "[XMP-photoshop:DateCreated is still 2025:03:09 11:12:07]" in line, line
        assert "[IPTC:DateCreated is still 2025:03:08]" in line and "XMP-xmp:CreateDate" not in line, line
    assert tr.read_structure(str(p.tiff)).pages[0].tags[700].value == xmp
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"


# --- empty texts and numbers that say "unknown" (decision 2) -----------------------------------------

def test_an_empty_text_never_replaces_one_whatever_the_tag(tmp_path):
    """e6 of the second opinion: a lens without contacts, over a lens written by hand."""
    lens = [(42034, "R", [(50, 1), (50, 1), (12, 10), (12, 10)]), (42035, "A", "Nikon"),
            (42036, "A", "Nikkor 50mm f/1.2 AI-S"), (42037, "A", "123456"), (42032, "A", "Me"),
            (37386, "R", (50, 1)), (33437, "R", (2, 1)), (37381, "R", (53, 100)), (41989, "S", 50)]
    none = [(42034, "R", [(0, 1)] * 4), (42035, "A", ""), (42036, "A", "  "), (42037, "A", ""), (42032, "A", ""),
            (37386, "R", (0, 1)), (33437, "R", (0, 10)), (37381, "R", (0, 0)), (41989, "S", 0), (34855, "S", 800)]
    p = Pair(tmp_path, source=also(FUJI, exif=none), exif=lens)
    line = p.run()
    for code, _k, _v in lens:
        assert p.after.entries["ExifIFD", code] == p.before.entries["ExifIFD", code], code
    assert p.value("ExifIFD", 34855) == 800
    assert line.startswith("OK |") and "[no value in the JPEG, kept the TIFF's own: " in line
    said = line.split("own: ")[1]
    assert sorted(said.rstrip("]").split(", ")) == ["FNumber", "FocalLength", "FocalLengthIn35mmFormat", "LensInfo",
                                                    "MaxApertureValue"]
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg", "told once"


def test_an_empty_text_is_not_written_where_there_is_none(tmp_path):
    p = Pair(tmp_path, source=also(FUJI, exif=[(42036, "A", ""), (42033, "A", "   ")]))
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert ("ExifIFD", 42036) not in p.after.entries and ("ExifIFD", 42033) not in p.after.entries


def test_an_unknown_number_comes_where_the_tiff_has_none(tmp_path):
    p = Pair(tmp_path, source=also(FUJI, exif=[(37386, "R", (0, 1)), (42034, "R", [(24, 1), (70, 1), (0, 0), (0, 0)])]))
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert p.value("ExifIFD", 37386) == 0 and p.value("ExifIFD", 42034) == [24, 70, (0, 0), (0, 0)]


def test_a_0_0_is_not_written_as_a_0(tmp_path):
    """Two real phones write MaxApertureValue 0/0: exiftool made 0 of it, which reads as f/1.0 (found by this
    round's own run over E:\\TESTE)."""
    none = [(37381, "R", (0, 0)), (37377, "r", (0, 0)), (42034, "R", [(0, 0)] * 4)]
    p = Pair(tmp_path, source=also(FUJI, exif=none))
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert not {("ExifIFD", c) for c, _k, _v in none} & set(p.after.entries)


def test_a_rating_of_0_replaces_no_rating(tmp_path):
    """Explorer's stars (IFD0): 0 is "not rated"."""
    p = Pair(tmp_path, source=also(FUJI, ifd0=[(18246, "S", 0), (18249, "S", 0)]),
             ifd0=HYPER + [(18246, "S", 5), (18249, "S", 99)])
    assert "kept the TIFF's own: Rating, RatingPercent]" in p.run()
    assert (p.value("IFD0", 18246), p.value("IFD0", 18249)) == (5, 99)


STARS = (18246, 18249)


@pytest.mark.parametrize("mine,its,wanted,said", [
    ((4, 75), (5, 99), (4, 75), "[kept the TIFF's own Rating]"), ((4, None), (5, 99), (4, None), "[kept the TIFF's own Rating]"),
    ((None, None), (5, 99), (5, 99), ""), ((4, None), (4, 75), (4, 75), ""), ((0, 0), (5, 99), (5, 99), ""),
    ((4, 75), (4, 75), (4, 75), ""), ((None, None), (0, 0), (None, None), ""), ((None, 75), (5, None), (None, 75),
                                                                              "[kept the TIFF's own Rating]"),
    ((4, None), (0, 0), (4, None), "[no value in the JPEG, kept the TIFF's own: Rating]")])
def test_the_stars_are_one_rating(tmp_path, mine, its, wanted, said):
    """The owner's third answer for 63b: a rating above 0 stays, named; 5 stars never stand beside 75 %."""
    def tags(values):
        return [(c, "S", v) for c, v in zip(STARS, values) if v is not None]
    p = Pair(tmp_path, source=also(FUJI, ifd0=tags(its)), ifd0=HYPER + tags(mine))
    line = p.run()
    assert (p.value("IFD0", 18246), p.value("IFD0", 18249)) == wanted, line
    assert line == ("WARN (EXIF copied)" if "Rating]" in said and "kept the TIFF's own R" in said else "OK") \
        + " | _DSF1.tif <= _DSF1.jpg" + (f" {said}" if said else "")
    again = p.run()
    assert (said in again) if line.startswith("WARN") else again == "OK | _DSF1.tif <= _DSF1.jpg"


@pytest.mark.parametrize("code,none,real", [
    (42036, "----", "by hand"), (42036, "-- mm f/--", "by hand"), (42037, "0000000000", "123"), (42033, "0000", "77"),
    (42036, "---- 50", None), (42037, "0001", None), (42036, "mm", None)])
def test_what_a_camera_writes_for_none_is_an_empty_text(tmp_path, code, none, real):
    """The check of 63a, minor 6: Sony's `----` and a serial number of zeros replaced what was written by hand;
    NX Studio's `-- mm f/--` stands in 5 real files."""
    p = Pair(tmp_path, source=also(FUJI, exif=[(code, "A", none)]), exif=[(code, "A", real or "by hand")])
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert p.value("ExifIFD", code) == (real or none)
    q = Pair(tmp_path, source=also(FUJI, exif=[(code, "A", "its")]), exif=[(code, "A", none)], folder="other")
    q.run()
    assert q.value("ExifIFD", code) == "its"


@pytest.mark.parametrize("text", [b"GPS", b"network", b"a longer text than eight", b"ASCII\0\0\0network",
                                  b"\0" * 8 + b"network", b"ASCII   network"])
def test_a_text_without_its_alphabet_is_a_text(tmp_path, text):
    """Minor 3: `GPS` (Panasonic TZ10) and `network` (Xiaomi 17T Pro) were left out without a word."""
    p = Pair(tmp_path, source=dict(also(FUJI, exif=[(37510, "U", text)]), gps=[*PLACE, (27, "U", text)]))
    assert p.run() == p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    for key in (("GPS", 27), ("ExifIFD", 37510)):
        said = tw._exif_coded_text(p.after.entries[key], "<")
        assert said == text.decode().replace("ASCII", "").strip("\0 ")
    q = Pair(tmp_path, exif=[(37510, "U", text)], source=also(FUJI, exif=[(37510, "U", b"ASCII\0\0\0other")]), folder="q")
    assert "[kept the TIFF's own UserComment]" in q.run()


def test_both_filled_and_different_the_source_wins(tmp_path):
    p = Pair(tmp_path, exif=[(33437, "R", (56, 10)), (34855, "S", 3200), (42036, "A", "by hand")],
             source=also(FUJI, exif=[(42036, "A", "the camera's")]))
    p.run()
    assert (p.value("ExifIFD", 33437), p.value("ExifIFD", 34855)) == (tw.Fraction(14, 5), 100)
    assert p.value("ExifIFD", 42036) == "the camera's"


# --- the thumbnail directory, tags given twice, what exiftool adds -----------------------------------

@pytest.mark.parametrize("raf", [False, True])
@pytest.mark.parametrize("folder", ["plain", "50%off 伊豆沼"])
def test_the_sources_thumbnail_directory_stays_behind(tmp_path, raf, folder):
    """e2 of the second opinion: `-EXIF:All` writes the JPEG's IFD1 into page 0, ModifyDate over the TIFF's."""
    thumb = [(259, "S", 6), (271, "A", "THUMB"), (306, "A", "2001:01:01 01:01:01"), (315, "A", "THUMB ARTIST"),
             (270, "A", "thumb text"), (282, "R", (72, 1))]
    p = Pair(tmp_path, source=dict(FUJI, ifd1=thumb), raf=raf, folder=folder)
    assert p.run().startswith("OK |")
    assert ("IFD0", 315) not in p.after.entries and ("IFD0", 270) not in p.after.entries
    assert (p.value("IFD0", 306), p.value("IFD0", 271)) == ("2025:03:11 23:16:33", "FUJIFILM")


@pytest.mark.parametrize("folder", ["plain", "50%off 伊豆沼"])
def test_nothing_is_invented(tmp_path, folder):
    """The version and colour tags exiftool adds to a directory it makes -- in the container of a `%` name
    too, from where the copy brought them (found by this round's own run)."""
    bare = dict(ifd0=[(271, "A", "FUJIFILM")], exif=[(34855, "S", 100)], gps=[(1, "A", "N"), (2, "R", [(35, 1)] * 3)])
    p = Pair(tmp_path, source=bare, folder=folder)
    assert p.run().startswith("OK |")
    assert {k for k in p.after.entries if k[0] != "IFD0"} == {("ExifIFD", 34855), ("GPS", 1), ("GPS", 2)}
    old = Pair(tmp_path, source=bare, folder=folder, exif=[(36864, "U", b"0220")])
    assert old.run().startswith("OK |")
    assert old.after.entries["ExifIFD", 36864].value == b"0220"


def test_a_tag_twice_in_the_source_is_not_brought(tmp_path):
    source = also(FUJI)
    source["exif"] += [(34855, "S", 1600)]
    p = Pair(tmp_path, source=source, exif=[(34855, "S", 200)])
    assert "[twice in the JPEG, not copied: ISO]" in p.run()
    assert p.value("ExifIFD", 34855) == 200


def test_gps_comes_whole_and_a_coordinate_is_its_sum(tmp_path):
    where = [(0, "B", [2, 3, 0, 0]), (1, "A", "N"), (2, "R", [(35, 1), (404567, 10000), (0, 1)]), (3, "A", "E"),
             (4, "R", [(139, 1), (45, 1), (5903, 100)]), (6, "R", (705999, 10000)), (29, "A", "2025:03:09")]
    p = Pair(tmp_path, source=dict(FUJI, gps=where))
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    lat = p.value("GPS", 2)
    assert abs(sum(n / 60 ** i for i, n in enumerate(lat)) - (35 + 404567 / 600000)) < 1e-9


def place(lat=(35, 40), ref1="N", lon=(139, 45), ref2="E", more=()):
    out = [(2, "R", [(lat[0], 1), (lat[1], 1), (0, 1)]) if lat else None, (1, "A", ref1) if ref1 is not None else None,
           (4, "R", [(lon[0], 1), (lon[1], 1), (0, 1)]) if lon else None, (3, "A", ref2) if ref2 is not None else None]
    return [e for e in out if e] + list(more)


PLACE = place()
AWAY = place((23, 32), "S", (46, 38), "W")


@pytest.mark.parametrize("its,mine,wanted,said", [
    (PLACE, AWAY, PLACE, ""), (PLACE, None, PLACE, ""),
    (place(ref1=None), AWAY, AWAY, "GPSLatitude, GPSLongitude"),        # half: the number would stand beside S
    (place(ref1=" "), AWAY, AWAY, "GPSLatitude, GPSLongitude"), (place(ref2="se"), AWAY, AWAY, "GPSLatitude, GPSLongitudeRef, GPSLongitude"),
    (place(lon=None, ref2=None), AWAY, AWAY, "GPSLatitude"), (place(lon=None, ref2=None), None, place(lon=None, ref2=None), ""),
    (place(ref1=None), None, place(lat=None, ref1=None), "GPSLatitude"),
    (place(None, "N", None, "E"), AWAY, AWAY, ""),                      # letters alone say nothing
    (place((0, 0), "N", (0, 0), "E"), None, None, ""), (place((0, 0), None, (0, 0), None), None, None, "")])
def test_a_position_comes_with_its_sides_or_not_at_all(tmp_path, its, mine, wanted, said):
    p = Pair(tmp_path, source=dict(FUJI, gps=its), **({} if mine is None else {"gps": mine}))
    line = p.run()
    got = {k[1]: e.value for k, e in p.after.entries.items() if k[0] == "GPS"}
    assert set(got) == {e[0] for e in wanted or ()}, line
    for code, kind, v in wanted or ():
        assert got[code].startswith(v.encode()) if kind == "A" else True
        assert kind == "A" or tw.same_exif_value(("GPS", code), tr.ExifEntry(*g.value("<", kind, v)), "<",
                                                 p.after.entries["GPS", code], "<")
    assert line == (f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [not copied as it is in the JPEG: {said}]" if said
                    else "OK | _DSF1.tif <= _DSF1.jpg")


def test_a_position_of_0_0_is_none_and_named(tmp_path):
    """Minor 7, with the height of that place; a real 0 on the equator is one."""
    nowhere = place((0, 0), "N", (0, 0), "E", [(5, "B", 0), (6, "R", (0, 1))])
    p = Pair(tmp_path, source=dict(FUJI, gps=nowhere), gps=AWAY + [(5, "B", 0), (6, "R", (760, 1))])
    assert p.run() == ("OK | _DSF1.tif <= _DSF1.jpg "
                       "[no value in the JPEG, kept the TIFF's own: GPSLatitude, GPSLongitude, GPSAltitude]")
    assert all(p.after.entries[k] == e for k, e in p.before.entries.items() if k[0] == "GPS")
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    q = Pair(tmp_path, source=dict(FUJI, gps=place((0, 0), "N", (9, 0), "E")), gps=AWAY, folder="equator")
    assert q.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert (q.value("GPS", 1), q.value("GPS", 2), q.value("GPS", 3)) == ("N", [0, 0, 0], "E")


@pytest.mark.parametrize("its,mine,wanted,said", [
    ([(6, "R", (50, 1)), (5, "B", 0)], [(6, "R", (9, 1)), (5, "B", 1)], (50, 0), ""),
    ([(6, "R", (50, 1))], [(6, "R", (9, 1)), (5, "B", 1)], (50, None), ""),     # 9 m below: not the new number's
    ([(6, "R", (50, 1))], [(6, "R", (50, 1)), (5, "B", 1)], (50, 1), ""),
    ([(6, "R", (50, 1)), (5, "B", 9)], None, (50, None), "GPSAltitudeRef"),
    ([(5, "B", 0)], [(6, "R", (9, 1)), (5, "B", 1)], (9, 1), ""),
    ([(6, "R", (0, 0)), (5, "B", 0)], [(6, "R", (9, 1)), (5, "B", 1)], (9, 1), "")])
def test_a_height_and_its_reference(tmp_path, its, mine, wanted, said):
    p = Pair(tmp_path, source=dict(FUJI, gps=its), **({} if mine is None else {"gps": mine}))
    line = p.run()
    assert (p.value("GPS", 6), p.value("GPS", 5)) == wanted, line
    assert ("WARN" in line, said in line) == (bool(said), True), line


def test_what_is_left_unread_beside_a_whole_exif_is_named(tmp_path):
    """Minor 4: the first EXIF is copied and only it (exiftool alone brings the second one's values over the
    first's), in a folder with a `%` too; a GPS directory that is nowhere does not cost the rest."""
    other = also(FUJI, ifd0=[(271, "A", "OTHER")], exif=[(34855, "S", 6400), (42036, "A", "another lens")])
    for folder in ("two", "50%off two"):
        p = Pair(tmp_path, folder=folder)
        p.source.write_bytes(g.jpeg_bytes(g.block(**FUJI), after=g.segment(0xE1, b"Exif\0\0" + g.block(**other))))
        wanted = "[not read in the JPEG, not copied: a second EXIF block that differs]"
        assert p.run("--dry-run") == f"WARN (dry run: EXIF) | _DSF1.tif <= _DSF1.jpg {wanted}"
        for _turn in range(2):
            assert p.run() == f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg {wanted}"
        assert (p.value("IFD0", 271), p.value("ExifIFD", 34855)) == ("FUJIFILM", 100)
        assert ("ExifIFD", 42036) not in p.after.entries
        assert sorted(x.name for x in p.dir.iterdir()) == ["_DSF1.jpg", "_DSF1.tif"]
    block = bytearray(g.block(**dict(FUJI, gps=PLACE)))
    at = block.find(b"\x25\x88\x04\0\x01\0\0\0")
    block[at + 8:at + 12] = b"\0\0\1\0"
    p = Pair(tmp_path, folder="nowhere")
    p.source.write_bytes(g.jpeg_bytes(bytes(block)))
    line = p.run()
    assert line.startswith("WARN (EXIF copied) |") and "[not read in the JPEG, not copied: its GPS directory (" in line
    assert p.value("ExifIFD", 34855) == 100


def test_an_equal_second_run_says_nothing_though_a_tag_can_never_come(tmp_path):
    """Minor 9: the note came again as long as some other tag was missing, and that one is always."""
    source = also(FUJI, exif=[(37389, "S", 11), (34970, "S", 7), (37386, "R", (0, 1))])
    p = Pair(tmp_path, source=source, exif=[(37386, "R", (50, 1))])
    never = "[not copied as it is in the JPEG: tag 34970, Noise]"
    note = "[no value in the JPEG, kept the TIFF's own: FocalLength]"
    assert p.run("--dry-run") == f"WARN (dry run: EXIF) | _DSF1.tif <= _DSF1.jpg {never} {note}"
    assert p.run() == f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg {never} {note}"
    assert p.run() == f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg {never}"


def test_a_rebuilt_maker_note_is_no_change_to_talk_about():
    """Every Canon and Nikon: their note in the TIFF is never the JPEG's bytes, and the notes came in every run."""
    note, iso, none = (37500, "U", b"Nikon\0 the camera's"), (34855, "S", 100), (37386, "R", (0, 1))
    src = entries(ExifIFD=[note, iso, none])
    for own, said in (([(37500, "U", b"Nikon\0 as exiftool writes it"), iso, (37386, "R", (50, 1))], False),
                      ([iso, (37386, "R", (50, 1))], True), ([note, (34855, "S", 200), (37386, "R", (50, 1))], True)):
        plan = tw.exif_copy_plan(src, entries(ExifIFD=own), "JPEG")
        assert (plan.changes, bool(plan.notes)) == (said, said)


def test_exiftool_writes_every_tag_but_those_the_table_names(tmp_path):
    can = set(tw.exiftool(["-listw", "-EXIF:All"]).split()) | set(tw.exiftool(["-listw", "-GPS:All"]).split())
    xiaomi = {("ExifIFD", 39321), ("ExifIFD", 39424)}       # exiftool lists them and does not copy them
    leave = {(d, c) for rule, d, tags in tw.EXIF_COPY_TABLE for c in tags if rule == tw.LEAVE}
    assert {k for k, n in tw._EXIF_NAMES.items() if n not in can} - leave - {tw._MAKER_NOTE} | xiaomi == \
        tw._EXIF_NOT_WRITTEN


def test_a_tag_that_cannot_arrive_is_named(tmp_path):
    """Never OK for something that did not come: a tag exiftool does not copy, a position without a side."""
    p = Pair(tmp_path, source=dict(also(FUJI, exif=[(37389, "S", 11), (34970, "S", 7)]), gps=[(3, "A", "se")]))
    line = p.run()
    assert line.startswith("WARN (EXIF copied) |") and "[not copied as it is in the JPEG: " in line
    assert set(line.split("in the JPEG: ")[1].rstrip("]").split(", ")) == {"Noise", "tag 34970", "GPSLongitudeRef"}
    assert p.run("--dry-run").endswith(line.split("[")[1]), "the dry run says it too (63b)"


# --- read back after the write -----------------------------------------------------------------------

def entries(**dirs):
    """An ExifDirectories of the tags given as IFD0=, ExifIFD=, GPS= lists of (code, kind, value)."""
    out = {(d, e[0]): tr.ExifEntry(*g.value("<", *e[1:])) for d, es in dirs.items() for e in es}
    return tr.ExifDirectories("<", out, frozenset())


def result(source, before, after):
    plan = tw.exif_copy_plan(source, before, "JPEG")
    return tw.exif_copy_result(plan, source, before, after)


def test_what_the_reading_after_the_write_can_see():
    """One planted change per answer: a tag that did not arrive, one that arrived with another value, one of
    the TIFF's own changed or gone, one nobody asked for, a deletion that did not hold, another maker note."""
    iso, note = (34855, "S", 100), (37500, "U", b"FUJIFILM the note")
    src = entries(IFD0=[(271, "A", "FUJIFILM")], ExifIFD=[iso, note, (36867, "A", SHOT)])
    own = entries(IFD0=[(305, "A", "HU")], ExifIFD=[(42036, "A", "by hand"), (36867, "A", "2024:01:01 00:00:00"),
                                                    (37521, "A", "13")])
    good = dict(IFD0=[(305, "A", "HU"), (271, "A", "FUJIFILM")],
                ExifIFD=[(42036, "A", "by hand"), iso, note, (36867, "A", SHOT)])

    def after(drop=(), **more):
        return entries(**{d: [e for e in es if e[0] not in drop] + more.get(d, []) for d, es in good.items()})
    assert result(src, own, after()) == ([], [], [], False)
    assert result(src, own, after(drop=[34855])) == (["ISO"], [], [], False)
    assert result(src, own, after(drop=[34855], ExifIFD=[(34855, "S", 200)])) == (["ISO"], [], [], False)
    assert result(src, own, after(drop=[42036])) == ([], ["LensModel"], [], False)
    assert result(src, own, after(drop=[305], IFD0=[(305, "A", "other")])) == ([], ["Software"], [], False)
    assert result(src, own, after(ExifIFD=[(40961, "S", 65535)])) == ([], [], ["ColorSpace"], False)
    assert result(src, own, after(ExifIFD=[(37521, "A", "13")])) == ([], ["SubSecTimeOriginal"], [], False)
    assert result(src, own, after(drop=[37500])) == (["MakerNotes"], [], [], False)
    rebuilt = after(drop=[37500], ExifIFD=[(37500, "U", b"FUJIFILM another one")])
    assert result(src, own, rebuilt) == ([], [], [], True)
    assert result(src, rebuilt, rebuilt)[3] is False, "the second run wrote the same again"


@pytest.mark.skipif(not os.environ.get("TW_FIXTURES"), reason="TW_FIXTURES is not set")
def test_a_maker_note_exiftool_rebuilds_is_said_once(tmp_path):
    """22 of 28 cameras' notes come out other bytes (MV-13); the Fuji's is carried byte for byte."""
    root = Path(os.environ["TW_FIXTURES"])
    p = Pair(tmp_path)
    shutil.copy2(root / "JPEG_varied" / "nikonz8_mpo3_422_o6___DSC_1606.JPG", p.source)
    line = p.run()
    assert line.startswith("WARN (EXIF copied) |") and "[maker note rewritten by exiftool]" in line
    assert "not copied" not in line, line
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    shutil.copy2(root / "fuji_s3s5" / "250309_東京駅_S5Pro" / "_DSF4796.JPG", p.source)
    q = Pair(tmp_path, folder="fuji")
    shutil.copy2(p.source, q.source)
    assert q.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    note = ("ExifIFD", 37500)
    assert q.after.entries[note].value == tr.exif_directories(q.source).entries[note].value


# --- another photo (decision 5) ----------------------------------------------------------------------

@pytest.mark.parametrize("own,why", [
    (dict(ifd0=[(271, "A", "NIKON CORPORATION"), (272, "A", "NIKON Z 8")]),
     "Make NIKON CORPORATION / FUJIFILM; Model NIKON Z 8 / FinePix S5Pro"),
    (dict(ifd0=HYPER, exif=[(42033, "A", "111")]), "SerialNumber 111 / 222"),
    (dict(ifd0=HYPER, exif=[(36867, "A", "2025:03:08 10:00:00")]), "another DateTimeOriginal"),
    (dict(ifd0=[e for e in HYPER if e[0] != 306] + [(306, "A", "2025:03:07 09:00:00")]),
     f"the TIFF is of 2025:03:07 09:00:00, before the photo was taken: {SHOT}")])
def test_a_pair_that_may_be_two_photos(tmp_path, own, why):
    """A hint in the dry run and in the run, never a refusal; the second run, the TIFF now being of that
    photo, has nothing to say. The last case is the only one a Hyper Utility TIFF can show."""
    p = Pair(tmp_path, source=also(FUJI, exif=[(42033, "A", "222")]), **own)
    dry = p.run("--dry-run")
    assert p.tiff.read_bytes() == p.bytes_before
    line = p.run()
    for said in (dry, line):
        assert f"[may be another photo: {why}]" in said and said.startswith("WARN (")
    assert p.value("ExifIFD", 33437) == tw.Fraction(14, 5), "it is copied all the same"
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"


@pytest.mark.parametrize("taken,saved", [
    ("2004:01:01 00:01:00", "2025:03:11 23:16:33"),       # the camera's clock was reset
    ("2099:01:01 00:00:00", "2025:03:11 23:16:33"),       # nor is that a date
    (SHOT, "2002:01:01 00:00:00"),                        # a computer without its battery
    (SHOT, "2025:03:08 12:00:00"),                        # less than a day: another zone
    (SHOT, "0000:00:00 00:00:00")])
def test_a_clock_that_is_wrong_does_not_warn_on_every_photo(tmp_path, taken, saved):
    source = also(FUJI, exif=[(36867, "A", taken), (36868, "A", taken)])
    p = Pair(tmp_path, source=source, ifd0=[e for e in HYPER if e[0] != 306] + [(306, "A", saved)])
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"


# --- the source and the TIFF as they can be (section 3, step 3; section 9) ---------------------------

def test_nothing_to_copy_is_said_and_nothing_written(tmp_path):
    for source, words in (({}, "nothing to copy: _DSF1.jpg has no EXIF"),
                          (dict(ifd0=[(274, "S", 6), (282, "R", (72, 1))]),
                           "nothing to copy: _DSF1.jpg has no EXIF of a camera")):
        p = Pair(tmp_path, source=source)
        assert p.run("--dry-run") == p.run() == f"WARN ({words}) | _DSF1.tif"
        assert p.tiff.read_bytes() == p.bytes_before


def test_nothing_to_copy_still_says_what_was_kept(tmp_path):
    """The JPEG holds a Copyright and nothing else, the TIFF another one."""
    p = Pair(tmp_path, source=dict(ifd0=[(33432, "A", "Another")]), ifd0=[(33432, "A", "The Owner")])
    wanted = ("WARN (nothing to copy: _DSF1.jpg has no EXIF of a camera) | _DSF1.tif "
              "[kept the TIFF's own Copyright]")
    assert p.run("--dry-run") == p.run() == wanted
    assert p.tiff.read_bytes() == p.bytes_before


def test_a_jpeg_with_only_xmp_still_gives_it(tmp_path):
    p = Pair(tmp_path, source={})
    tw.exiftool(["-q", "-overwrite_original", "-XMP-dc:Title=伊豆沼", str(p.source)])
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert tw.exiftool(["-s3", "-XMP-dc:Title", str(p.tiff)]).strip() == "伊豆沼"


@pytest.mark.parametrize("damage", ["png", "cut", "empty"])
def test_a_source_that_cannot_be_read_is_an_error(tmp_path, damage):
    p = Pair(tmp_path)
    whole = p.source.read_bytes()
    p.source.write_bytes({"png": b"\x89PNG\r\n\x1a\n" + bytes(50), "cut": whole[:400], "empty": b""}[damage])
    for args in (["--dry-run"], []):
        line = p.run(*args, exit_code=1)
        assert line.startswith("ERROR (the EXIF of _DSF1.jpg cannot be read: ") and line.endswith("| _DSF1.tif")
    assert p.tiff.read_bytes() == p.bytes_before


@pytest.mark.parametrize("odd,words", [
    (dict(ifd0=[(315, "RAW", (129, 4, b"abc\0"))]), "unknown type 129"),
    (dict(ifd0=[(65001, "S", 5), (65001, "S", 6)]), "tag 65001 twice"),
    (dict(exif=[(34855, "S", 5), (34855, "S", 6)]), "ExifIFD tag 34855 is there twice"),
    (dict(exif=[(34855, "RAW", (77, 4, b"abcd"))]), "ExifIFD tag 34855: an unknown type 77")])
def test_a_tiff_whose_tags_cannot_be_read_is_left_alone(tmp_path, odd, words):
    p = Pair(tmp_path, ifd0=HYPER + odd.get("ifd0", []), exif=odd.get("exif", [(33437, "R", (28, 10))]))
    for args in (["--dry-run"], [], ["--compress-zip"]):
        line = p.run(*args, exit_code=1)
        assert line.startswith("ERROR (the tags of the TIFF cannot be read - nothing written) | _DSF1.tif | "), line
        assert words in line, line
    assert p.tiff.read_bytes() == p.bytes_before


def test_exiftools_own_sentence_goes_into_the_line(tmp_path):
    """Decision 9: a TIFF with SilverFast's maker note, which exiftool cannot parse under a Nikon's name (MV-12),
    said only `ERROR (exiftool EXIF)`."""
    note = b"LSI1\0" + bytes(125)
    p = Pair(tmp_path, source=also(FUJI, ifd0=[(271, "A", "NIKON CORPORATION")]),
             ifd0=[(271, "A", "HDR")], exif=[(37500, "U", note)])
    line = p.run(exit_code=1)
    assert line == "ERROR (exiftool EXIF) | _DSF1.tif | exiftool: [minor] Maker notes could not be parsed"
    assert p.tiff.read_bytes() == p.bytes_before


# --- the words of the line, with the ZIP -------------------------------------------------------------

@pytest.mark.skipif(shutil.which("magick") is None, reason="magick missing")
def test_the_lines_with_the_zip_step(tmp_path):
    p = Pair(tmp_path, exif=[(36867, "A", "2025:03:09 11:12:07")])
    assert p.run("--compress-zip", "--dry-run").startswith("WARN (dry run: EXIF + ZIP) | _DSF1.tif <= _DSF1.jpg [date")
    line = p.run("--compress-zip")
    assert line.startswith("WARN (EXIF copied, ZIP ok) | _DSF1.tif <= _DSF1.jpg [date replaced: "), line
    assert p.value("IFD0", 259) == 8 and p.value("ExifIFD", 36867) == SHOT
    assert re.fullmatch(r"OK\+SKIP-ZIP \([^)]+\) \| _DSF1\.tif", p.run("--compress-zip")), p.line
    q = Pair(tmp_path, source={}, folder="bare")
    line = q.run("--compress-zip")
    assert line.startswith("WARN (nothing to copy: _DSF1.jpg has no EXIF, ZIP ok) | _DSF1.tif"), line
    assert q.value("IFD0", 259) == 8


def test_a_warning_counts_with_fail_on_warn(tmp_path):
    p = Pair(tmp_path, exif=[(36867, "A", "2025:03:09 11:12:07")])
    p.run("--fail-on-warn", "--dry-run", exit_code=1)
    p.run("--fail-on-warn", exit_code=1)
    p.run("--fail-on-warn")


# --- one list ------------------------------------------------------------------------------------------

def test_the_table_is_one_list():
    """Every tag stands in one row, and the arguments name exactly what the rows leave out: a tag cannot be
    judged by one list and copied by another (285 was, in the prototype)."""
    seen = [(d, code) for _rule, d, tags in tw.EXIF_COPY_TABLE for code in tags]
    assert len(seen) == len(set(seen))
    leave = {n for rule, _d, tags in tw.EXIF_COPY_TABLE for n in tags.values() if rule == tw.LEAVE}
    raf = {n for rule, _d, tags in tw.EXIF_COPY_TABLE for n in tags.values() if rule == tw.LEAVE_RAF}
    named = {a[7:] for a in tw.exif_copy_args("JPEG") if a.startswith("--EXIF:")}
    assert named == leave and {a[7:] for a in tw.exif_copy_args("RAF") if a.startswith("--EXIF:")} == leave | raf
    assert tw.exif_copy_args("JPEG")[:2] == ["-EXIF:All#", "--IFD1:all"]


def test_exiftool_knows_every_name_of_the_table():
    """A name exiftool does not know would leave nothing out, without a word."""
    names = {n for _r, _d, tags in tw.EXIF_COPY_TABLE for n in tags.values()} - {"MakerNotes"}
    listed = set(tw.exiftool(["-list", "-EXIF:All"]).split()) | set(tw.exiftool(["-list", "-GPS:All"]).split())
    assert names <= listed, names - listed


def test_every_tag_exiftool_copies_has_a_row(tmp_path):
    """What exiftool brings of a JPEG that holds every tag of the table stands in it: one that came without a
    row would come by the name of nobody."""
    kinds = {"R": (7, 3), "A": "abc", "S": 1}
    source = {"ifd0": [], "exif": [], "gps": []}
    for _rule, d, tags in tw.EXIF_COPY_TABLE:
        for code in tags:
            if code in (37500, 50341, 273, 279, 324, 325, 513, 514, 519, 520, 521):
                continue
            kind = "R" if code in (282, 283, 286, 287, 33434, 33437, 42240, 37386) else "S"
            source[{"IFD0": "ifd0", "ExifIFD": "exif", "GPS": "gps"}[d]].append((code, kind, kinds[kind]))
    p = Pair(tmp_path, source=source, ifd0=[(None, "S", 0)])
    p.run()
    fixed = {(d, c) for rule, d, tags in tw.EXIF_COPY_TABLE for c in tags if rule == tw.LEAVE}
    came = set(p.after.entries) - set(p.before.entries)
    assert not came & fixed and came - {("IFD0", 34665), ("IFD0", 34853)} <= set(tw._EXIF_NAMES)


def test_stale_dates_that_cannot_be_read_are_said(monkeypatch):
    def fails(args, **k):
        raise tw.ToolError("fake", "boom", 1)
    monkeypatch.setattr(tw, "exiftool", fails)
    with_xmp = tr.ExifDirectories("<", {("IFD0", 700): tr.ExifEntry(1, 9, None, "not loaded")}, frozenset())
    assert cx._stale_dates("a.tif", with_xmp, {"CreateDate": SHOT}) == [
        "the TIFF's XMP and IPTC dates could not be read"]
    assert cx._stale_dates("a.tif", tr.NO_EXIF, {"CreateDate": SHOT}) == []


@pytest.mark.skipif(not os.environ.get("TW_FUJI_FIXTURES"), reason="TW_FUJI_FIXTURES is not set")
def test_every_real_pair_ends_ok_without_a_warn(tmp_path):
    root = Path(os.environ["TW_FUJI_FIXTURES"])
    for folder in ("250309_東京駅_S5Pro", "250309_S5Pro_rafonly", "250428_S3Pro"):
        shutil.copytree(root / folder, tmp_path / folder)
        for turn in range(2):
            r = run_backend(LANES[0], SCRIPT, ["--input-dir", tmp_path / folder, "--fail-on-warn"], tmp_path)
            rc, out = r.returncode, r.stdout
            assert rc == 0 and "WARN" not in out, out
            for ln in out.splitlines():
                if re.search(r"\[\d+/\d+\]", ln):
                    assert re.search(r"\] OK \| [^\[]*( \[EXIF from RAW\])?$", ln), ln
        shutil.rmtree(tmp_path / folder)


@pytest.mark.parametrize("to_folder", [False, True])
def test_a_change_of_the_tiffs_own_tags_is_an_error(tmp_path, monkeypatch, capsys, to_folder):
    """Not seen from exiftool 13.59 on any real file: planted here, after its write."""
    p = Pair(tmp_path, exif=[(42036, "A", "by hand")])
    real = tw.exiftool

    def meddling(args, *a, **k):
        out = real(args, *a, **k)
        if "-EXIF:All#" in args:
            real(["-q", "-overwrite_original", "-ExifIFD:LensModel=other", args[args.index("-o") + 1]])
        return out
    monkeypatch.setattr(tw, "exiftool", meddling)
    monkeypatch.chdir(tmp_path)
    out_dir = tmp_path / "out"
    args = ["--output-dir", str(out_dir)] if to_folder else []
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode", *args]) == 1
    out = capsys.readouterr().out
    assert ("ERROR (exiftool changed what is the TIFF's own: LensModel - the photo is as it was) | _DSF1.tif"
            in out), out
    assert p.tiff.read_bytes() == p.bytes_before, "until 3.4.1-dev1 it was in the photo by then"
    assert sorted(x.name for x in p.dir.iterdir()) == ["_DSF1.jpg", "_DSF1.tif"]
    if to_folder:
        assert list(out_dir.iterdir()) == []
