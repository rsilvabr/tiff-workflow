"""Audit round 63, the minors of its last check: whatever is wrong with an XMP or an IPTC never costs the EXIF, the closed
list, the names of a place, a photo that goes while its new file is being checked, and who holds a photo."""

import ctypes
import os
import re
import shutil
from pathlib import Path

import pytest

import exifgen as g
from test_audit_round63_blocks import (BYLINE, CAPTION, CITY, HEADLINE, KEYWORD, LIGHTROOM, NS, OK, OWN, alt, bag, block, iptc,
                                       irb, pair, says, xmp)
from test_audit_round63_landing import MOMENTS, OLD_DATE, at, dated, gone, main, names, shared, windows
from test_audit_round63_table import FUJI, HYPER, Pair, also
from tiff_workflow import common as tw
from tiff_workflow import copy_exif_to_tiff as cx
from tiff_workflow import tiffraw as tr

pytestmark = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")
WARN = "WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg"
FOLDERS = ["plain", "50%off 伊豆沼 [x]"]
STATE, COUNTRY = 95, 101
NS.update(acdsee="http://ns.acdsee.com/iptc/1.0/", digiKam="http://www.digikam.org/ns/1.0/")


def whole(p, line, **own):
    """The line, twice; the EXIF is in, the TIFF's own blocks are the same bytes, so is the date, nothing is left behind."""
    dated(p)
    for _turn in range(2):
        said = p.run()
        assert re.sub(r" \[XMP left out: [^]]*\]", "", said) == line, said
        assert p.value("ExifIFD", 34855) == 100 and os.stat(p.tiff).st_mtime_ns == OLD_DATE
        for code, value in own.items():
            assert block(p, int(code[1:])) == value, code
        assert names(p) == ["_DSF1.jpg", "_DSF1.tif"]


# --- 1: the blocks never cost the EXIF ----------------------------------------------------------------------------

@pytest.mark.parametrize("folder", FOLDERS)
@pytest.mark.parametrize("its", ["camera", "edited"])
@pytest.mark.parametrize("cut", [70, 300])
def test_a_tiff_whose_xmp_is_cut(tmp_path, folder, its, cut):
    """exiftool refuses every write to such a TIFF (v3.4.0 too): its packet is put back as it was."""
    own = OWN[:-cut]
    p = pair(tmp_path, LIGHTROOM if its == "edited" else None, own_xmp=own, folder=folder)
    why = "XMP format error (no closing tag for x:xmpmeta)"
    whole(p, WARN + (f" [XMP not copied, the TIFF's is not sound: {why}]" if its == "edited" else "")
          + f" [the TIFF's own XMP is not sound, left as it is: exiftool: {why}]", _700=own)


@pytest.mark.parametrize("own,why", [
    (irb((0x03ED, b"12345678"))[:-3], "exiftool: Bad APP13 resource data size 8"),
    (b"no Photoshop block", "exiftool: Bad Photoshop IRB resource"),
    (b"junk", "exiftool would change the TIFF's own Photoshop block")])
def test_a_tiff_whose_photoshop_block_is_damaged(tmp_path, own, why):
    p = pair(tmp_path, None, None, own_irb=own)
    whole(p, f"{WARN} [the TIFF's own Photoshop block is not sound, left as it is: {why}]", _34377=own)
    q = pair(tmp_path, LIGHTROOM, iptc((CITY, "Tokyo")), own_irb=own, own_xmp=OWN[:-70], folder="both")
    q.run()
    assert (block(q, 34377), block(q, 700)) == (own, OWN[:-70]) and q.value("ExifIFD", 34855) == 100


def test_the_pages_and_the_picture_stay_beside_a_block_put_back(tmp_path):
    p = pair(tmp_path, None, own_xmp=OWN[:-70], bo=">")
    p.run()
    old, new = tmp_path / "old.tif", p.tiff
    old.write_bytes(p.bytes_before)
    s, d = tr.read_structure(str(old)), tr.read_structure(str(new))
    assert d.byteorder == ">" and len(s.pages) == len(d.pages)
    assert tr.same_stored(str(old), str(new), zip(tr.stored_picture(s.pages[0], ">"), tr.stored_picture(d.pages[0], ">")))


@pytest.mark.parametrize("folder", FOLDERS)
def test_an_iptc_that_stands_only_in_the_photoshop_block(tmp_path, folder):
    """The checker's minor 1: exiftool writes a second IPTC beside it (MT-12); it was an ERROR, or `added by exiftool`."""
    own = irb((0x0404, iptc((KEYWORD, "own"))), (0x03ED, b"1234"))
    p = pair(tmp_path, xmp('xmp:Label="Red"'), iptc((KEYWORD, "its")), own_irb=own, folder=folder)
    whole(p, f"{WARN} [IPTC not copied, the TIFF's is not sound: it stands only in the Photoshop block]", _34377=own, _33723=None)
    assert says(p)["XMP-xmp:Label"] == "Red"


@pytest.mark.parametrize("folder", FOLDERS)
@pytest.mark.parametrize("its_xmp,its_iptc,said", [
    (LIGHTROOM[:-90], None, "XMP not copied, the source's is not sound: XMP format error (no closing tag for x:xmpmeta)"),
    (None, iptc((CITY, "Tokyo"))[:-1], "IPTC not copied, the source's is not sound: IPTC block: a dataset runs past the end")])
def test_a_damaged_block_of_the_source(tmp_path, folder, its_xmp, its_iptc, said):
    """In a folder with a `%` the container of the JPEG's tags failed, and with it the EXIF."""
    whole(pair(tmp_path, its_xmp, its_iptc, folder=folder), f"{WARN} [{said}]", _700=None, _33723=None)


def test_a_cut_dataset_of_the_tiffs_own_iptc_is_not_dropped(tmp_path):
    """exiftool reads the rest without a word and writes the block without it: OK."""
    own = iptc((HEADLINE, "x"), (KEYWORD, "own"))[:-1]
    p = pair(tmp_path, None, iptc((CITY, "Tokyo")), own_iptc=own)
    whole(p, f"{WARN} [IPTC not copied, the TIFF's is not sound: IPTC block: a dataset runs past the end]", _33723=own)


def test_only_a_failure_of_the_blocks_is_tried_again(tmp_path, monkeypatch, capsys):
    """The gate still sees every change of the TIFF's own: one of another kind is the ERROR it was, at the first try."""
    p = pair(tmp_path, LIGHTROOM)
    real, asked = tw.exif_copy_diff, []

    def differs(*a, **k):
        asked.append(True)
        return real(*a, **k)._replace(changed=["the picture of page 0"])
    monkeypatch.setattr(tw, "exif_copy_diff", differs)
    rc, line = main(monkeypatch, capsys, p)
    assert (rc, len(asked)) == (1, 1) and line.startswith("ERROR (exiftool changed what is the TIFF's own: the picture of page 0")
    assert p.tiff.read_bytes() == p.bytes_before and names(p) == ["_DSF1.jpg", "_DSF1.tif"]


@pytest.mark.parametrize("said", ["", "Error: Error writing output file - out.tif"], ids=["ended", "disk full"])
@pytest.mark.parametrize("source", ["EXIF", None])
def test_a_failure_that_names_no_block_is_none_of_theirs(tmp_path, monkeypatch, capsys, said, source):
    """An exiftool that was ended (Ctrl+C ends it too) or a full disk: an ERROR at the first try, never the EXIF without its
    captions, and never "nothing to copy"."""
    p = pair(tmp_path, LIGHTROOM, **({} if source else {"source": None}))
    real, tried = tw.exiftool, []

    def ended(args, *a, **k):
        if "-o" in args:
            tried.append(True)
            raise tw.ToolError("exiftool exit 1", said, 1)
        return real(args, *a, **k)
    monkeypatch.setattr(tw, "exiftool", ended)
    rc, line = main(monkeypatch, capsys, p)
    why = "Error writing output file" if said else "exiftool ended without a word"
    assert (rc, len(tried)) == (1, 1) and line.startswith("ERROR (exiftool EXIF)") and why in line, line
    assert p.tiff.read_bytes() == p.bytes_before and names(p) == ["_DSF1.jpg", "_DSF1.tif"]


@pytest.mark.parametrize("whose", ["_DSF1.jpg", "_DSF1.tif"])
def test_blocks_whose_reading_was_cut_off_are_not_left_out(tmp_path, monkeypatch, capsys, whose):
    """No answer at all is not "cannot be read": the captions would stay out for good."""
    p = pair(tmp_path, LIGHTROOM, own_xmp=OWN)
    real = tw.block_reading

    def cut(path, packet=b""):
        if os.path.basename(path) == whose:
            raise tw.ToolError("exiftool exit -1073741510", "", -1073741510)
        return real(path, packet)
    monkeypatch.setattr(tw, "block_reading", cut)
    rc, line = main(monkeypatch, capsys, p)
    assert rc == 1 and line.startswith("ERROR (the XMP and IPTC could not be read - nothing written)"), line
    assert p.tiff.read_bytes() == p.bytes_before and names(p) == ["_DSF1.jpg", "_DSF1.tif"]


def test_nothing_is_tried_again_after_ctrl_c(tmp_path, monkeypatch, capsys):
    """The gate finds fault with the XMP, and the run is being left: no second file without it."""
    p = pair(tmp_path, LIGHTROOM, own_xmp=OWN)
    real, asked = tw.exif_copy_diff, []

    def differs(*a, **k):
        asked.append(True)
        monkeypatch.setattr(tw, "tasks_stopping", lambda: True)
        return real(*a, **k)._replace(changed=["XMP"])
    monkeypatch.setattr(tw, "exif_copy_diff", differs)
    rc, line = main(monkeypatch, capsys, p)
    assert rc == 1 and line.startswith("ERROR (exiftool changed") and len(asked) == 1, line
    assert p.tiff.read_bytes() == p.bytes_before


def test_another_app13_beside_photoshops(tmp_path):
    """Adobe_CM stands in the same kind of segment: taken for the Photoshop block, it hid that the IPTC names no alphabet."""
    p = pair(tmp_path, None, iptc((CITY, "\u6771\u4eac".encode("cp932").decode("latin-1"))))
    plain = p.run()
    assert "IPTC not copied" in plain, plain
    jpg = p.source.read_bytes()
    p.source.write_bytes(jpg[:2] + g.segment(0xED, b"Adobe_CM\x00\x01") + jpg[2:])
    p.tiff.write_bytes(p.bytes_before)
    assert p.run() == plain


def test_a_change_of_a_block_in_every_try_is_an_error(tmp_path, monkeypatch, capsys):
    p = pair(tmp_path, LIGHTROOM, own_xmp=OWN)
    real, asked = tw.exif_copy_diff, []

    def differs(*a, **k):
        asked.append(True)
        return real(*a, **k)._replace(changed=["XMP"])
    monkeypatch.setattr(tw, "exif_copy_diff", differs)
    rc, line = main(monkeypatch, capsys, p)
    assert rc == 1 and line.startswith("ERROR (exiftool changed what is the TIFF's own: XMP - ") and len(asked) == 3
    assert p.tiff.read_bytes() == p.bytes_before and names(p) == ["_DSF1.jpg", "_DSF1.tif"]


def test_a_jpeg_of_nothing_but_the_block_that_does_not_come(tmp_path):
    """No EXIF and no IPTC that may come: nothing is written, by the other routes neither."""
    own = iptc((KEYWORD, "k" * 80))
    p = pair(tmp_path, None, iptc((CITY, "Tokyo")), own_iptc=own, source=None)
    line = p.run()
    assert line == ("WARN (nothing to copy: _DSF1.jpg has no EXIF) | _DSF1.tif [IPTC not copied: exiftool would change the "
                    "TIFF's own IPTC:Keywords]")
    assert p.tiff.read_bytes() == p.bytes_before
    if shutil.which("magick"):
        out = tmp_path / "out"
        p.run("--output-dir", out, "--compress-zip")
        assert p.tiff.read_bytes() == p.bytes_before
        assert tr.read_structure(str(out / "_DSF1.tif")).pages[0].tags[33723].value.rstrip(b"\0") == own


# --- 2: a rating that is no number ----------------------------------------------------------------------------------

@pytest.mark.parametrize("rating", ["4,0", "high", "****"])
def test_a_rating_that_is_no_number(tmp_path, rating):
    p = pair(tmp_path, xmp(f'xmp:Rating="{rating}" xmp:Label="Red"'))
    said = "[not copied as it is in the JPEG: XMP-xmp:Rating]"
    assert p.run("--dry-run") == f"WARN (dry run: EXIF) | _DSF1.tif <= _DSF1.jpg {said}"
    whole(p, f"{WARN} {said}")
    assert says(p) == {"XMP-xmp:Label": "Red"}
    q = pair(tmp_path, xmp('xmp:Rating="4"'), own_xmp=xmp(f'xmp:Rating="{rating}"'), folder="the TIFF's",
             source=also(FUJI, ifd0=[(18246, "S", 3)]))
    whole(q, f"{WARN} [kept the TIFF's own Rating]")
    assert says(q) == {"XMP-xmp:Rating": rating} and q.value("IFD0", 18246) is None


def test_a_rating_that_is_a_list(tmp_path):
    p = pair(tmp_path, xmp("", bag("xmp:Rating", "3", "4")))
    whole(p, f"{WARN} [not copied as it is in the JPEG: XMP-xmp:Rating]")


# --- 3: the photo goes while its new file is being checked --------------------------------------------------------------

@pytest.mark.parametrize("to_folder", [False, True])
@pytest.mark.parametrize("moment", ["during the write", "before the check"])
def test_a_photo_that_goes_before_the_check_is_through(tmp_path, monkeypatch, capsys, moment, to_folder):
    """README and the owner's decision 42: the finished file is kept. It was dropped, `the photo is as it was`."""
    p = dated(Pair(tmp_path))
    done = at(monkeypatch, moment, p, gone)
    out = tmp_path / "out"
    rc, line = main(monkeypatch, capsys, p, *(["--output-dir", out] if to_folder else []))
    assert done and rc == 1 and MOMENTS[moment]
    assert line.startswith("ERROR (the TIFF is gone - the copy with its EXIF was kept, not checked) | _DSF1.tif | "), line
    side = Path(line.rsplit(" | ", 1)[1])
    assert side.parent == (out if to_folder else p.dir) and tw.LEFTOVER_NAME_RE.search(side.name)
    assert tr.exif_directories(side).entries["ExifIFD", 34855].value == b"\x64\x00" and os.stat(side).st_mtime_ns == OLD_DATE


# --- 4: letters nobody can tell -----------------------------------------------------------------------------------------

@pytest.mark.parametrize("text,unclear", [
    (b"Tokyo", False), ("São Paulo".encode("latin-1"), False), ("Été à Zürich, Škoda".encode("cp1252"), False),
    ("it\u2019s \u201cIzu\u201d \u2013 \u20ac".encode("cp1252"), False), ("«\xa0été\xa0»".encode("latin-1"), False),
    ("José".encode("latin-1"), False), ("Ñandú, señor".encode("latin-1"), False),
    ("São Paulo".encode(), True), ("東京".encode(), True), ("東京駅".encode("cp932"), True), ("見出し".encode("cp932"), True),
    ("駅".encode("cp932"), True), ("山".encode("cp932"), True), ("島".encode("cp932"), True), ("ソニー".encode("cp932"), True),
    ("Izu 伊豆沼".encode("cp932"), True), ("Москва".encode("cp1251"), True), ("東京駅".encode("euc-jp"), True)])
def test_which_letters_can_be_told(text, unclear):
    raw = b"\x1c\x02\x00\x00\x02\x00\x04" + b"\x1c\x02\x19" + len(text).to_bytes(2, "big") + text
    assert bool(tw.iptc_unsound(raw, None)) == unclear
    assert not tw.iptc_unsound(iptc(utf8=True) + raw, None), "it says that it is UTF-8"
    assert bool(tw.iptc_unsound(None, irb((0x0404, raw)))) == unclear


@pytest.mark.parametrize("letters", ["cp932", "utf-8"])
@pytest.mark.parametrize("whose", ["TIFF", "source"])
def test_an_iptc_whose_letters_cannot_be_told(tmp_path, letters, whose):
    """It was written anew as `Œ©o‚µ`, OK: ExifTool reads both alike, so no gate can see it."""
    raw = "見出し".encode(letters)
    odd = iptc((CITY, "x")) + b"\x1c\x02\x69" + len(raw).to_bytes(2, "big") + raw
    good = iptc((KEYWORD, "駅"), utf8=True)
    p = pair(tmp_path, None, good if whose == "TIFF" else odd, own_iptc=odd if whose == "TIFF" else good)
    whole(p, f"{WARN} [IPTC not copied, the {whose}'s is not sound: it does not say which alphabet its letters are of]",
          _33723=odd if whose == "TIFF" else good)


# --- 7, 8: the closed list -------------------------------------------------------------------------------------------------

def test_faces_histories_and_the_camera_stay_out(tmp_path):
    p = pair(tmp_path, xmp(
        'xmp:Label="Red" MicrosoftPhoto:DateAcquired="2020-01-01T00:00:00" MicrosoftPhoto:CameraSerialNumber="123" '
        'digiKam:ImageHistory="h" digiKam:LensCorrectionSettings="l" digiKam:PickLabel="2" Iptc4xmpExt:MaxAvailWidth="100"',
        '<Iptc4xmpExt:ImageRegion><rdf:Bag><rdf:li rdf:parseType="Resource"><Iptc4xmpExt:rId>face</Iptc4xmpExt:rId></rdf:li>'
        "</rdf:Bag></Iptc4xmpExt:ImageRegion>"))
    assert p.run() == (f"{OK} [XMP left out: digiKam:ImageHistory, digiKam:LensCorrectionSettings, iptcExt:ImageRegion, "
                       "iptcExt:MaxAvailWidth, microsoft:CameraSerialNumber, microsoft:DateAcquired]")
    assert says(p) == {"XMP-xmp:Label": "Red", "XMP-digiKam:PickLabel": 2}
    assert p.run() == OK


@pytest.mark.parametrize("its,own,kept", [
    ('acdsee:Rating="5"', 'xmp:Rating="2"', "Rating"), ('xmp:Rating="5"', 'acdsee:Rating="2"', "Rating"),
    ('acdsee:Rating="5" xmp:Rating="2"', 'xmp:Rating="2"', "Rating"),
    ('acdsee:Author="B"', bag("dc:creator", "A", kind="Seq"), "Artist"), (bag("dc:creator", "B", kind="Seq"), 'acdsee:Author="A"', "Artist"),
    ('acdsee:Caption="B"', alt("dc:description", en="A"), "ImageDescription"),
    (alt("dc:description", en="B"), 'acdsee:Caption="A"', "ImageDescription"),
    ('acdsee:Rating="0"', 'xmp:Rating="2"', None), ('acdsee:Rating="2"', "", None)])
def test_acdsees_rating_author_and_caption_are_decided_once(tmp_path, its, own, kept):
    packet = [xmp("", t) if t.startswith("<") else xmp(t) for t in (its, own)]
    p = pair(tmp_path, packet[0], own_xmp=packet[1])
    before = says(p)
    whole(p, f"{WARN} [kept the TIFF's own {kept}]" if kept else OK)
    assert says(p) == (before if own else {"XMP-acdsee:Rating": 2})


# --- 9: the names of a place ------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("own", ["XMP", "IPTC"])
@pytest.mark.parametrize("its", ["XMP", "IPTC", "both"])
def test_place_names_come_together_or_not_at_all(tmp_path, own, its):
    """A TIFF with City Kyoto got State SP and Country Brasil."""
    theirs = (xmp('photoshop:City="Santos" photoshop:State="SP" photoshop:Country="Brasil" photoshop:Credit="me"'),
              iptc((CITY, "Santos"), (STATE, "SP"), (COUNTRY, "Brasil"), (BYLINE, "me")))
    p = pair(tmp_path, theirs[0] if its != "IPTC" else None, theirs[1] if its != "XMP" else None,
             own_xmp=xmp('photoshop:City="Kyoto"') if own == "XMP" else None, own_iptc=iptc((CITY, "Kyoto")) if own == "IPTC" else None)
    whole(p, f"{WARN} [kept the TIFF's own place names]")
    got = {k: v for k, v in says(p).items() if v in ("Kyoto", "Santos", "SP", "Brasil")}
    assert got == {"XMP-photoshop:City" if own == "XMP" else "IPTC:City": "Kyoto"}
    assert "me" in says(p).values(), "what is no place comes"


def test_a_whole_place_comes_to_a_tiff_without_one(tmp_path):
    p = pair(tmp_path, xmp('photoshop:City="Santos" photoshop:State="SP"'), iptc((CITY, "Santos"), (COUNTRY, "Brasil")),
             own_xmp=xmp('photoshop:City=" " photoshop:Credit="me"'))
    whole(p, OK)
    assert {"XMP-photoshop:City": "Santos", "XMP-photoshop:State": "SP", "IPTC:City": "Santos",
            "IPTC:Country-PrimaryLocationName": "Brasil"}.items() <= says(p).items()


# --- 11: an equal second run ---------------------------------------------------------------------------------------------------

@pytest.mark.parametrize("its_xmp,its_iptc,source", [
    (xmp('xmp:Rating="3"'), None, None), (None, iptc((CAPTION, "a caption")), None), (LIGHTROOM, None, None),
    (None, None, {"ifd0": [(305, "A", "a program")]})])
def test_a_jpeg_without_a_cameras_exif_is_no_warning_the_second_time(tmp_path, its_xmp, its_iptc, source):
    bare = [e for e in HYPER if e[0] != 305]
    p = pair(tmp_path, its_xmp, its_iptc, source=source, ifd0=bare)
    assert p.run("--fail-on-warn").startswith(OK)
    first = p.tiff.read_bytes()
    there = "[the TIFF has all of _DSF1.jpg already]"
    assert p.run("--dry-run", "--fail-on-warn") == f"DRY (EXIF) | _DSF1.tif <= _DSF1.jpg {there}"
    assert p.run("--fail-on-warn") == f"{OK} {there}"
    assert p.tiff.read_bytes() == first
    out = tmp_path / "out"
    assert p.run("--output-dir", out) == f"{OK} -> {out} {there}" and (out / "_DSF1.tif").read_bytes() == first


def test_a_jpeg_with_nothing_is_still_a_warning(tmp_path):
    for n, packet in enumerate((None, xmp('xmp:Rating="0"'), xmp('crs:Saturation="1"'))):
        p = pair(tmp_path, packet, source=None, folder=str(n))
        assert p.run("--fail-on-warn", exit_code=1).startswith("WARN (nothing to copy: _DSF1.jpg has no EXIF) | _DSF1.tif")
        assert p.tiff.read_bytes() == p.bytes_before


def test_a_rating_of_0_that_stands_twice(tmp_path):
    whole(pair(tmp_path, xmp('xmp:Label="Red"', "<xmp:Rating>0</xmp:Rating><xmp:Rating>0</xmp:Rating>")), OK)


# --- 14: who holds the photo ------------------------------------------------------------------------------------------------------

@windows
@pytest.mark.parametrize("by_share", [False, True])
def test_a_program_that_holds_the_attributes_alone(tmp_path, by_share):
    """No way of opening the file shows it, and it stops the rename: the line gave Windows' sentence with both paths, and
    the dry run said DRY."""
    p = dated(Pair(tmp_path))
    if by_share:
        p.dir, p.tiff, p.source = shared(p.dir), shared(p.tiff), shared(p.source)
        if p.dir is None:
            pytest.skip("no administrative share")
    code = ("import ctypes, sys; k = ctypes.WinDLL('kernel32'); k.CreateFileW.restype = ctypes.c_void_p; "
            "h = k.CreateFileW(sys.argv[1], 0x80, 7, None, 3, 0, None); print(h, flush=True); sys.stdin.read()")
    import subprocess
    import sys
    holder = subprocess.Popen([sys.executable, "-c", code, str(p.tiff)], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    try:
        assert holder.stdout.readline().strip() not in (b"", str(ctypes.c_void_p(-1).value).encode())
        line = p.run(exit_code=1)
        assert line == "ERROR (exiftool EXIF) | _DSF1.tif | it is open in another program"
        assert p.run("--dry-run", exit_code=1) == line
        assert p.tiff.read_bytes() == p.bytes_before
    finally:
        holder.stdin.close()
        holder.wait(20)
        holder.stdout.close()
    assert not tw.is_held(p.tiff) and p.run() == OK


def test_the_plain_words_where_windows_says_no(tmp_path, monkeypatch):
    p = Pair(tmp_path)

    def denied(src, dst):
        raise PermissionError(13, "Access is denied", str(src), 5, str(dst))
    monkeypatch.setattr(tw, "move_file_replacing", denied)
    monkeypatch.setattr(tw, "LANDING_WAITS", ())
    assert tw.land_over_photo(str(p.dir / "x"), str(p.tiff), tw.file_identity(p.tiff)) == (
        "same", "Windows does not let it be replaced (Access is denied)")


def test_every_name_of_the_place_and_the_ratings_is_on_the_list():
    for key in (*tw.COPY_PLACE, *tw._COPY_RATINGS, *(k for keys in tw.COPY_STATEMENTS.values() for k in keys[1:]), *tw.COPY_KEYWORDS):
        group, tag = key.split(":")
        assert group == "IPTC" or tag in tw.XMP_COPY[group[4:]], key
    assert cx.Exif._fields[-1] == "there"
