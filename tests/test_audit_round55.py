"""Audit round 55a (3.4.0-dev21): no backend rewrites a TIFF that ImageMagick writes wrong.

ImageMagick reads or writes a few kinds of page wrong, the same way on both sides of every compare,
so `compress` and `copy-exif --compress-zip` said OK over them (the checker of round 54, and two
searches with readers that are not ImageMagick):
- gray with an extra channel, stored one channel after the other: only the last channel is left.
  Mode 8 and copy-exif in place lost the photo;
- gray with 0 = white: a negative, unless it has one channel of 1, 8 or 16 bits and is not planar;
- one alpha at an odd depth: gray of 1 or 4 bits, RGB of 10;
- a palette page that is planar, or has an extra channel that is not one alpha (only the modes of
  compress without a pixel compare wrote those);
- CIELab: an a or b of -1 becomes 0;
- whole-number samples of more than 23 bits, which it keeps as a 32-bit float, and an uncompressed
  YCbCr page of another depth than 8 or 16 bits, whose brightest colours wrap around (the fix pass).
One question answers it for every writer, tw.written_wrong. Delete OLD_TIFFs and Restore ask it of a
backup whose copy an earlier version wrote; thumbnails make no picture of such a page.

The leftovers of rounds 53 and 54 are at the end: what copy-exif says of a read-only TIFF or of one
another program holds open, its size and metadata check after the ZIP, `thumbnails --remove`. What
that check may not call lost (the checker's B2) and the reader on damaged files: after it.

The fixtures are written by tests/tiffgen.py (struct and zlib) from known numbers, and what a run
wrote is read back by it and by tifffile, never by ImageMagick. Hostile folder and names
(Japanese, [ ], a space, %)."""

import hashlib
import os
import re
import stat
import struct
import subprocess
import sys
import tracemalloc
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from backends import COMPRESS, COPY_EXIF, LANES  # noqa: E402
from test_audit_round34 import make_jpeg  # noqa: E402
from test_audit_round34 import run as run_backend  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round53 import thumbnails  # noqa: E402
from test_audit_round54 import purge, restore_all  # noqa: E402
from test_exiftool_stdin import exif_stdin  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import copy_exif_to_tiff as cx  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

pytestmark = need_tools
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows' locks and cmd")

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"
BLACK, WHITE, RGB, PALETTE, CMYK, YCBCR, LAB = 1, 0, 2, 3, 5, 6, 8
X, ASSOCIATED, ALPHA = 0, 1, 2          # ExtraSamples: unspecified (infrared), premultiplied, alpha


@pytest.fixture(autouse=True)
def plain_screen(monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def pictures(channels, bits=8, h=33, w=41):
    """`channels` pictures, each another one; every one has the highest value (-1 in CIELab)."""
    y, x = np.mgrid[0:h, 0:w]
    top = 1 << bits
    planes = np.stack([(x * (7 + 2 * i) + y * (3 + i) + 31 * i) * max(1, top // 256) % top
                       for i in range(channels)])
    planes[:, 0, 0] = top - 1
    return planes


def gray(photometric, *extras, bits=8, **kw):
    planes = pictures(1 + len(extras), bits)
    for i, kind in enumerate(extras):
        if kind == ASSOCIATED:          # opaque: one that is not is refused for that already
            planes[1 + i] = (1 << bits) - 1
    return tiffgen.page(planes, photometric, bits, extras, **kw)


def colour(photometric, *extras, bits=8, **kw):
    channels = (4 if photometric == CMYK else 3) + len(extras)
    return tiffgen.page(pictures(channels, bits), photometric, bits, extras, **kw)


def palette(*extras, **kw):
    table = np.random.default_rng(9).integers(0, 65536, 768).tolist()
    return tiffgen.page(pictures(1 + len(extras)), PALETTE, 8, extras, tags=[(320, 3, table)], **kw)


def deep(bits, channels=1, photometric=BLACK, extras=()):
    """`channels` pictures of `bits` bits whose low bits are in use: at 24 bits the only 127 values a
    32-bit float gives back changed (0x000181, 0x010282, ...), at any other depth all kinds."""
    values = (0x181 + 0x10101 * np.arange(33 * 41) % (127 * 0x10101) if bits == 24 else
              np.random.default_rng(bits).integers(0, 1 << bits, 33 * 41))
    planes = np.stack([np.roll(values, 5 * i).reshape(33, 41) for i in range(channels)])
    return tiffgen.page(planes, photometric, bits, extras)


def ycbcr(bits, **kw):
    """Colours inside the RGB range and, at the right, beyond it: near-white with a blue tint."""
    y, x = np.mgrid[0:33, 0:41]
    full = np.stack([60 + x * 195 // 40, 128 + y, 128 - x // 4])
    planes = np.rint(full / 255 * ((1 << bits) - 1)).astype(np.int64)
    return tiffgen.page(planes, YCBCR, bits, tags=[(530, 3, [1, 1])], **kw)


def preview(page):
    """`page` marked as a thumbnail (SubfileType 1)."""
    return dict(page, tags=[(254, 4, [1])])


LOST = ("is gray with an alpha or another extra channel, stored one channel after the other "
        "(PlanarConfiguration 2): ImageMagick writes only the last channel, not the picture")
NEGATIVE = ("is gray with 0 = white (MinIsWhite) and an alpha or another extra channel, which "
            "ImageMagick writes as a negative")
NEGATIVE_PLANAR = ("is gray with 0 = white (MinIsWhite) and PlanarConfiguration 2, which "
                   "ImageMagick writes as a negative")
NEGATIVE_BITS = ("is gray with 0 = white (MinIsWhite) and {} bits per sample, which ImageMagick "
                 "writes as a negative")
ONE_BIT = "is gray with 1 bit per sample and an alpha, which ImageMagick reads and writes wrong"
FOUR_BITS = "is gray with 4 bits per sample and an alpha, which ImageMagick writes wrong"
TEN_BITS = "is RGB with 10 bits per sample and an alpha, which ImageMagick writes wrong"
PALETTE_PLANAR = ("is a palette page marked PlanarConfiguration 2, which ImageMagick reads as "
                  "another picture")
PALETTE_EXTRA = ("is a palette page with an extra channel, which ImageMagick reads as another "
                 "picture")
CIELAB = "is CIELab, where ImageMagick writes every a or b of -1 as 0"
DEEP = "has {} bits per sample: ImageMagick keeps 23 of them and writes the values changed"
YCC = ("is YCbCr with {} bits per sample, which ImageMagick writes as RGB with some bright or dark "
       "colours turned around")
#: These are read right: a thumbnail of them is made.
READ_RIGHT = (FOUR_BITS, TEN_BITS, CIELAB, YCC.format(10), YCC.format(12),
              *(DEEP.format(bits) for bits in (24, 28, 31, 32)))

#: {name: (its pages, the page that is wrong, why)}
WRONG = {
    "planar, alpha": ([gray(BLACK, ALPHA, planar=2)], 0, LOST),
    "planar, alpha, 16 bits": ([gray(BLACK, ALPHA, bits=16, planar=2)], 0, LOST),
    "planar, infrared": ([gray(BLACK, X, planar=2)], 0, LOST),
    "planar, alpha and infrared": ([gray(BLACK, ALPHA, X, bits=16, planar=2)], 0, LOST),
    "planar, opaque premultiplied": ([gray(BLACK, ASSOCIATED, planar=2)], 0, LOST),
    "planar, white, alpha": ([gray(WHITE, ALPHA, planar=2)], 0, LOST),
    "white, alpha": ([gray(WHITE, ALPHA)], 0, NEGATIVE),
    "white, alpha, 16 bits": ([gray(WHITE, ALPHA, bits=16)], 0, NEGATIVE),
    "white, infrared": ([gray(WHITE, X)], 0, NEGATIVE),
    "white, two infrareds": ([gray(WHITE, X, X, bits=16)], 0, NEGATIVE),
    "white, planar, one channel": ([gray(WHITE, planar=2)], 0, NEGATIVE_PLANAR),
    "white, planar, one channel, 16 bits": ([gray(WHITE, bits=16, planar=2)], 0, NEGATIVE_PLANAR),
    "white, 12 bits": ([gray(WHITE, bits=12)], 0, NEGATIVE_BITS.format(12)),
    "white, 4 bits": ([gray(WHITE, bits=4)], 0, NEGATIVE_BITS.format(4)),
    "1 bit, alpha": ([gray(BLACK, ALPHA, bits=1)], 0, ONE_BIT),
    "4 bits, alpha": ([gray(BLACK, ALPHA, bits=4)], 0, FOUR_BITS),
    "RGB of 10 bits, alpha": ([colour(RGB, ALPHA, bits=10)], 0, TEN_BITS),
    "planar palette": ([palette(planar=2)], 0, PALETTE_PLANAR),
    "planar palette, infrared": ([palette(X, planar=2)], 0, PALETTE_PLANAR),
    "CIELab": ([colour(LAB)], 0, CIELAB),
    "CIELab, 16 bits": ([colour(LAB, bits=16)], 0, CIELAB),
    "24 bits": ([deep(24)], 0, DEEP.format(24)),
    "RGB of 24 bits": ([deep(24, 3, RGB)], 0, DEEP.format(24)),
    "RGB of 28 bits, alpha": ([deep(28, 4, RGB, [ALPHA])], 0, DEEP.format(28)),
    "CMYK of 31 bits": ([deep(31, 4, CMYK)], 0, DEEP.format(31)),
    "32 bits, whole numbers": ([deep(32)], 0, DEEP.format(32)),
    "YCbCr of 10 bits": ([ycbcr(10)], 0, YCC.format(10)),
    "YCbCr of 12 bits, planar": ([ycbcr(12, planar=2)], 0, YCC.format(12)),
    "a second page": ([colour(RGB, bits=16), preview(gray(BLACK, ALPHA, planar=2))], 1, LOST),
}
#: The layouts next to them, which ImageMagick writes exactly.
RIGHT = {
    "planar gray, one channel": [gray(BLACK, planar=2)],
    "planar gray, one channel, 16 bits": [gray(BLACK, bits=16, planar=2)],
    "planar RGB": [colour(RGB, bits=16, planar=2)],
    "planar RGB and alpha": [colour(RGB, ALPHA, planar=2)],
    "planar CMYK": [colour(CMYK, planar=2)],
    "gray and alpha": [gray(BLACK, ALPHA)],
    "gray and alpha, 16 bits": [gray(BLACK, ALPHA, bits=16)],
    "gray and infrared": [gray(BLACK, X, bits=16)],
    "white, 8 bits": [gray(WHITE)],
    "white, 16 bits": [gray(WHITE, bits=16)],
    "white, 1 bit": [gray(WHITE, bits=1)],
    "gray, 12 bits": [gray(BLACK, bits=12)],
    "gray and alpha, 2 bits": [gray(BLACK, ALPHA, bits=2)],
    "RGB and alpha, 12 bits": [colour(RGB, ALPHA, bits=12)],
    "23 bits": [deep(23)],
    "RGB and alpha, 23 bits": [deep(23, 4, RGB, [ALPHA])],
    "CMYK, 20 bits": [deep(20, 4, CMYK)],
    "palette": [palette()],
    "RGB and a white preview": [colour(RGB), preview(gray(WHITE))],
}


def folder_of(tmp_path, cases, jpeg=None, end="<"):
    """Every case as a photo of its own in the hostile folder: ({case: path}, the folder)."""
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True)
    files = {}
    for i, (case, what) in enumerate(cases.items()):
        files[case] = folder / f"a [{i}] 5%off.tif"
        tiffgen.write(files[case], *(what[0] if isinstance(what, tuple) else what), end=end)
        if jpeg:
            files[case].with_suffix(".jpg").write_bytes(jpeg.read_bytes())
    return files, folder


def judged(before, after):
    """"" when the file `after` holds the pictures of the pages `before` (tiffgen.read), read by
    tiffgen and by tifffile; else what is wrong."""
    pages = tiffgen.read(after)
    if len(pages) != len(before):
        return f"{len(before)} -> {len(pages)} pages"
    with tifffile.TiffFile(str(after)) as t:
        for (a, _tags), p in zip(pages, t.pages):
            b = p.asarray()
            if b.dtype.kind == "f":
                return "whole numbers written as floating-point ones"
            if p.bitspersample == 24 and t.byteorder == "<":    # tifffile reads them as in MM
                b = (b & 255) << 16 | b & 0xFF00 | b >> 16
            b = b[None] if b.ndim == 2 else b if p.planarconfig == 2 else np.moveaxis(b, -1, 0)
            assert np.array_equal(a, b.astype(np.int64)), "the two readers do not agree"
    return "; ".join(filter(None, (tiffgen.same_picture(b, a) for b, a in zip(before, pages))))


# --- the question ------------------------------------------------------------------------------

@pytest.mark.parametrize("end", ["<", ">"], ids=["II", "MM"])
def test_the_question_names_the_page_and_the_reason(tmp_path, end):
    files, _folder = folder_of(tmp_path, WRONG, end=end)
    for case, (_pages, page, why) in WRONG.items():
        f = str(files[case])
        assert tw.written_wrong(f) == f"page {page} {why}", case
        assert tw.written_wrong(f, (page + 1,)) == "", case
        assert (tw.written_wrong(f, picture=True) == "") is (why in READ_RIGHT), case


def test_a_palette_page_with_an_extra_channel(tmp_path):
    """Read by chance, the same file once right and once wrong: not in WRONG, which is measured. One
    alpha is read right, and the layout gate refuses what is written."""
    f = tmp_path / "a [1] 夏.tif"
    for extras, why in ((X,), PALETTE_EXTRA), ((X, X), PALETTE_EXTRA), ((ALPHA,), None):
        tiffgen.write(f, palette(*extras))
        assert tw.written_wrong(str(f)) == (f"page 0 {why}" if why else ""), extras
        assert tw.written_wrong(str(f), picture=True) == tw.written_wrong(str(f))


def test_floating_point_samples_are_another_question(tmp_path):
    """They have 32 bits too: every writer asks layout_has_float, and says that reason."""
    f = tmp_path / "a [1] 夏.tif"
    tiffgen.write(f, dict(deep(32), tags=[(339, 3, [3])]))
    assert tw.written_wrong(str(f)) == ""
    assert tw.layout_has_float(tw.tiff_sample_layout(str(f))) and tw.tiff_has_float_page(str(f))


def test_the_question_passes_what_is_written_right(tmp_path):
    files, _folder = folder_of(tmp_path, RIGHT)
    assert {case: tw.written_wrong(str(f)) for case, f in files.items()} == dict.fromkeys(RIGHT, "")


@pytest.mark.parametrize("case", [*WRONG, *RIGHT])
def test_imagemagick_still_writes_them_as_measured(tmp_path, case):
    """The fact behind the list, with ImageMagick alone. The day a version writes one of them
    right, this fails: the kind can then go from the list."""
    files, _folder = folder_of(tmp_path, {case: WRONG.get(case) or RIGHT[case]})
    out = tmp_path / "o.tif"
    keep = tw.magick_keep_type_args(tw.tiff_sample_layout(str(files[case])))
    tw.magick_run(["-quiet", tw.magick_input(str(files[case])), "-compress", "zip", *keep,
                   str(out)])
    wrong = judged(tiffgen.read(files[case]), out)
    assert bool(wrong) is (case in WRONG), (case, wrong)


def tag(code, kind, *values):
    return code, kind, list(values)


ODD = {"a private tag twice": [tag(65000, 3, 5), tag(65000, 3, 6)],
       "a type of Exif 3": [(315, 129, b"abc\0")],
       "an unknown type": [(65000, 99, b"\xff\xff\xff\x00")]}


@pytest.mark.parametrize("odd", ODD)
def test_the_question_is_answered_where_the_whole_file_is_not_read(tmp_path, odd):
    """tiffraw.read_structure refuses these files for a tag that has nothing to do with it."""
    f = tmp_path / "a [1] 夏.tif"
    tiffgen.write(f, dict(gray(BLACK, ALPHA, planar=2), tags=ODD[odd]))
    with pytest.raises(tw.tiffraw.TiffRawError):
        tw.tiffraw.read_structure(str(f))
    assert tw.written_wrong(str(f)) == f"page 0 {LOST}"


def test_an_empty_tag_is_not_there_and_a_text_for_a_number_is_refused(tmp_path):
    """ImageMagick reads the first as a file without the tag, and refuses the second itself."""
    f = tmp_path / "a [1] 夏.tif"
    for kind, count, answer in ((3, 0, ""), (3, 1, f"page 0 {NEGATIVE}"), (2, 1, None)):
        tiffgen.write(f, gray(BLACK if count == 0 else WHITE, ALPHA))
        data = bytearray(f.read_bytes())
        at = data.index((338).to_bytes(2, "little") + (3).to_bytes(2, "little"))
        data[at + 2:at + 8] = kind.to_bytes(2, "little") + count.to_bytes(4, "little")
        f.write_bytes(data)
        if answer is None:
            with pytest.raises(tw.tiffraw.TiffRawError):
                tw.written_wrong(str(f))
        else:
            assert tw.written_wrong(str(f)) == answer


def test_a_chain_that_breaks_ends_there_and_a_jpeg_is_no_tiff(tmp_path):
    f = tmp_path / "a [1] 夏.tif"
    tiffgen.write(f, gray(BLACK), gray(BLACK, ALPHA, planar=2))
    assert tw.written_wrong(str(f)) == f"page 1 {LOST}"
    data = bytearray(f.read_bytes())
    first = tw.tiffraw.read_structure(str(f)).pages[0]
    at = first.offset + 2 + 12 * len(first.tags)
    for after in (len(data) + 100, first.offset):     # outside the file; itself
        data[at:at + 4] = after.to_bytes(4, "little")
        f.write_bytes(data)
        assert len(tw.tiffraw.page_numbers(str(f), (262,))) == 1
    f.write_bytes(b"\xff\xd8\xff\xe0 a JPEG named .tif")
    assert tw.tiffraw.page_numbers(str(f), (262,)) == [] and tw.written_wrong(str(f)) == ""
    for broken in (f.parent / "gone.tif", f.parent):
        with pytest.raises(tw.tiffraw.TiffRawError):
            tw.written_wrong(str(broken))
    f.write_bytes(b"II*\0" + (4000).to_bytes(4, "little") + bytes(40))
    with pytest.raises(tw.tiffraw.TiffRawError):
        tw.written_wrong(str(f))


# --- compress ----------------------------------------------------------------------------------

@pytest.mark.parametrize("mode", range(10))
def test_compress_refuses_it_in_every_mode(tmp_path, mode):
    """dev20: OK, exit 0; in mode 8 the planar photo was in no file any more."""
    files, folder = folder_of(tmp_path, WRONG)
    before = {case: md5(f) for case, f in files.items()}
    args = ["--mode", mode, "--input-dir", folder]
    if mode == 2:
        args += ["--output-dir", tmp_path / "out 夏 [1]"]
    if mode in (6, 7):                  # these two look for an export folder
        export = folder / "_EXPORT" / next(p.default for p in cz.PARAMS
                                           if p.name == "export_tiff_subfolder")
        export.mkdir(parents=True)
        for case, f in files.items():
            files[case] = export / f.name
            os.replace(f, files[case])
    rc, out = run_backend(LANES[mode % 2], COMPRESS, args, tmp_path)
    assert rc == 0, out[-3000:]
    for case, (_pages, page, why) in WRONG.items():
        assert f"SKIP (not rewritten - page {page} {why}) | {files[case].name}" in out, (case, out)
        assert md5(files[case]) == before[case], case
    written = [p for p in tmp_path.rglob("*") if p.is_file() and p not in files.values()
               and p.suffix.lower() not in (".log", ".txt")]
    assert written == [], "something was written"


@pytest.mark.parametrize("what", ["mode 8", "copy-exif"])
def test_what_is_written_right_is_still_written(tmp_path, what):
    """The controls: every sample, read by two readers that are not ImageMagick."""
    jpeg = make_jpeg(tmp_path / "j.jpg", tmp_path / "plain") if what == "copy-exif" else None
    files, folder = folder_of(tmp_path, RIGHT, jpeg)
    before = {case: tiffgen.read(f) for case, f in files.items()}
    if jpeg:
        rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", folder, "--compress-zip"],
                              tmp_path)
    else:
        rc, out = run_backend(LANES[0], COMPRESS, ["--mode", 8, "--input-dir", folder], tmp_path)
    assert rc == 0, out[-3000:]
    for case, f in files.items():
        assert tiffgen.read(f)[0][1][259] == (8,), (case, out)
        assert judged(before[case], f) == "", case


def test_the_dry_run_says_it_too(tmp_path, monkeypatch, capsys):
    files, folder = folder_of(tmp_path, {"lab": WRONG["CIELab"], "lost": WRONG["planar, alpha"]})
    rc, out = compress(folder, monkeypatch, capsys, 8, "--dry-run")
    assert rc == 0 and "DRY (" not in out, out
    assert f"SKIP (not rewritten - page 0 {CIELAB}) | {files['lab'].name}" in out
    assert f"SKIP (not rewritten - page 0 {LOST}) | {files['lost'].name}" in out


def test_a_zip_of_this_kind_is_skipped_as_before_and_not_recompressed(tmp_path, monkeypatch,
                                                                      capsys):
    """A file that is only skipped goes on as it did; --recompress-zip rewrote it."""
    files, folder = folder_of(tmp_path, {"w": [gray(WHITE, ALPHA, deflate=True)]})
    name, before = files["w"].name, md5(files["w"])
    _rc, out = compress(folder, monkeypatch, capsys, 8)
    assert f"SKIP (Adobe Deflate) | {name}" in out and "not rewritten" not in out, out
    for args in ([], ["--dry-run"]):
        rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip", *args)
        assert rc == 0, out
        assert f"SKIP (Adobe Deflate: not rewritten - page 0 {NEGATIVE}) | {name}" in out, out
        assert md5(files["w"]) == before


def test_the_embedded_thumbnail_is_never_made_of_one(tmp_path, monkeypatch, capsys):
    """--generate-thumbnail rewrites page 0 alone: page 0 decides, and a wrong thumbnail page that
    is replaced is no reason to refuse the photo."""
    small = preview(tiffgen.page(pictures(1, h=12, w=16), WHITE, planar=2))
    files, folder = folder_of(tmp_path, {"lost": WRONG["planar, alpha"],
                                         "white": WRONG["white, 12 bits"],
                                         "replaced": [colour(RGB), small]})
    before = {case: (md5(f), tiffgen.read(f)) for case, f in files.items()}
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 0, out
    for case, why in (("lost", LOST), ("white", NEGATIVE_BITS.format(12))):
        assert f"SKIP (not rewritten - page 0 {why}) | {files[case].name}" in out, out
        assert md5(files[case]) == before[case][0]
    assert f"OK (Uncompressed -> ZIP) [thumb replaced] | {files['replaced'].name}" in out, out
    main = tiffgen.read(files["replaced"])[0]
    assert tiffgen.same_picture(before["replaced"][1][0], main) == ""


# --- copy-exif ---------------------------------------------------------------------------------

@pytest.mark.parametrize("output_dir", [False, True], ids=["in place", "output dir"])
def test_copy_exif_writes_the_exif_and_no_zip(tmp_path, output_dir):
    """The route of an alpha that cannot be rewritten: the EXIF is in, the pictures are the bytes
    they were, nothing is compressed. dev20: OK+ZIP."""
    files, folder = folder_of(tmp_path, WRONG, make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    before = {case: (md5(f), tiffgen.read(f)) for case, f in files.items()}
    out_dir = tmp_path / "out 夏 [1]"
    args = ["--input-dir", folder, "--compress-zip",
            *(["--output-dir", out_dir] if output_dir else [])]
    rc, out = run_backend(LANES[1], COPY_EXIF, args, tmp_path)
    assert rc == 0, out[-3000:]
    for case, (_pages, page, why) in WRONG.items():
        f = files[case]
        made = out_dir / f.name if output_dir else f
        assert f"OK+SKIP-ZIP (page {page} {why}) | {f.name}" in out, (case, out)
        assert b"FUJIFILM" in made.read_bytes(), case
        for (a, s), (b, d) in zip(before[case][1], tiffgen.read(made)):
            assert np.array_equal(a, b), case
            assert all(s.get(c) == d.get(c) for c in (258, 259, 262, 277, 284, 338)), case
        assert not output_dir or md5(f) == before[case][0]
    there = out_dir if output_dir else folder
    assert len(list(there.iterdir())) == len(WRONG) * (1 if output_dir else 2), "something is left"


def test_copy_exif_without_the_zip_goes_on_as_before(tmp_path):
    files, folder = folder_of(tmp_path, {"w": WRONG["planar, alpha"]},
                              make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", folder], tmp_path)
    assert rc == 0 and f"OK | {files['w'].name} <= " in out, out


def copy_exif(folder, monkeypatch, capsys, *args):
    """copy-exif --compress-zip in this process: (exit code, screen)."""
    monkeypatch.chdir(folder.parent)
    rc = cx.main(["--input-dir", str(folder), "--compress-zip", "--workers", "1", *args])
    return rc, capsys.readouterr().out


# --- a file that cannot be read for the question -----------------------------------------------

def failing_once(monkeypatch):
    """The first read of the question fails, and every read after it works: a file another program
    holds for a moment, a network drive."""
    real, failed = tw.tiffraw.page_numbers, []

    def page_numbers(path, *a):
        if not failed:
            failed.append(path)
            raise tw.tiffraw.TiffRawError(f"cannot read {path}: [Errno 13] Permission denied")
        return real(path, *a)
    monkeypatch.setattr(tw.tiffraw, "page_numbers", page_numbers)
    return failed


@pytest.mark.parametrize("what", ["compress", "copy-exif", "thumbnails"])
def test_a_read_that_fails_is_never_nothing_wrong(tmp_path, monkeypatch, capsys, what):
    files, folder = folder_of(tmp_path, {"w": WRONG["planar, alpha"]},
                              make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    f = files["w"]
    before = tiffgen.read(f)[0][0]
    failed = failing_once(monkeypatch)
    run = {"compress": lambda *a: compress(*a, 8), "copy-exif": copy_exif,
           "thumbnails": thumbnails}[what]
    rc, out = run(folder, monkeypatch, capsys)
    assert failed and rc == 1, out
    assert f"ERROR (the pages cannot be read) | {f.name} | cannot read" in out, out
    assert np.array_equal(tiffgen.read(f)[0][0], before)
    assert sorted(p.suffix for p in folder.iterdir()) == [".jpg", ".tif"], "something is left"


def test_the_conversion_refuses_a_file_it_cannot_read_once(tmp_path, monkeypatch):
    """p1 of round 54: `except (TiffRawError, OSError): pass`. A real 16-bit photo with an opaque
    alpha was then converted to its alpha."""
    planes = np.random.default_rng(55).integers(0, 256, (2, 33, 41)) * 257      # padded: see round 56
    planes[1] = 65535
    files, _folder = folder_of(tmp_path, {"w": [tiffgen.page(planes, BLACK, 16, [ALPHA], planar=2)]})
    staging = tmp_path / "st"
    staging.mkdir()
    reads = []

    def once(real):
        """The read that _unproven_page makes, whichever function makes it, fails once."""
        def read(path, *a):
            callers = [sys._getframe(k).f_code.co_name for k in (1, 2)]
            if not reads and ("_unproven_page" in callers or "written_wrong" in callers):
                reads.append(path)
                raise tw.tiffraw.TiffRawError(f"cannot read {path}: [Errno 13] Permission denied")
            return real(path, *a)
        return read
    for name in ("read_structure", "page_numbers"):     # dev20 has the first one only
        if hasattr(tw.tiffraw, name):
            monkeypatch.setattr(tw.tiffraw, name, once(getattr(tw.tiffraw, name)))
    r = ct._process_single_padded(files["w"], staging)
    assert reads and r.status == "samples_not_judged", r
    assert r.error.startswith("the pages cannot be read (cannot read "), r
    assert list(staging.iterdir()) == []


def test_delete_keeps_a_backup_it_cannot_read_once(tmp_path, monkeypatch):
    copy, backup = earlier_run(tmp_path, monkeypatch, WRONG["planar, alpha"])
    failing_once(monkeypatch)
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert match is False and detail.startswith("the pages of the backup cannot be read ("), detail


@pytest.mark.parametrize("odd", ["a private tag twice", "a type of Exif 3"])
def test_copy_exif_leaves_a_file_with_a_tag_nobody_reads_alone(tmp_path, odd):
    """Its tags cannot be checked after a write. Audit round 60 wrote the EXIF and no ZIP (until then
    `OK+ZIP [tags not checked: ...]`, and a private tag was lost); since round 63 the EXIF is not
    written either: an ERROR, the file as it was. That comes before the question of a wrong kind."""
    files, folder = folder_of(tmp_path, {
        "good": [dict(colour(RGB), tags=ODD[odd])],
        "lost": [dict(gray(BLACK, ALPHA, planar=2), tags=ODD[odd])]},
        make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    before = {case: md5(f) for case, f in files.items()}
    rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", folder, "--compress-zip"], tmp_path)
    assert rc == 1, out
    assert len(re.findall(r"ERROR \(the tags of the TIFF cannot be read - nothing written\) \| .* \| tag ", out)) == 2, out
    assert {case: md5(f) for case, f in files.items()} == before


# --- what an earlier version left: Delete OLD_TIFFs, Restore -----------------------------------

def earlier_run(tmp_path, monkeypatch, case):
    """(the copy, its backup) that compress mode 9 of an earlier version left of one photo: this
    version's with the question taken out (the same write, the same tags)."""
    files, folder = folder_of(tmp_path, {"w": case})
    f = files["w"]
    before = md5(f)
    with monkeypatch.context() as m:
        m.setattr(tw, "written_wrong", lambda *a, **k: "", raising=False)
        m.chdir(tmp_path)
        assert cz.main(["--mode", "9", "--input-dir", str(folder), "--workers", "1"]) == 0
    backup = folder / "OLD_TIFFs" / f.name
    assert md5(backup) == before and tiffgen.read(f)[0][1][259] == (8,)
    return f, backup


#: With two extra channels ImageMagick leaves one unread, and its compare answers at random; a
#: premultiplied alpha comes back as an ordinary one, and 32-bit whole numbers as floating-point
#: ones, which the layout gate always refused.
PAIRS = [case for case in WRONG
         if case not in ("planar, alpha and infrared", "planar, opaque premultiplied",
                         "32 bits, whole numbers")]


@pytest.mark.parametrize("case", PAIRS)
def test_the_backup_of_an_earlier_version_is_kept_by_both(tmp_path, monkeypatch, capsys, case):
    """dev20: IDENTICAL, and Delete OLD_TIFFs deleted the only picture."""
    _pages, page, why = WRONG[case]
    copy, backup = earlier_run(tmp_path, monkeypatch, WRONG[case])
    assert judged(tiffgen.read(backup), copy) != "", "the fixture must be a wrong copy"
    before = md5(backup), md5(copy)
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert match is False and detail.startswith(f"WRONG_COPY (page {page} {why}: "), detail
    capsys.readouterr()
    assert purge(monkeypatch, copy.parent) is False
    out = capsys.readouterr().out
    assert (md5(backup), md5(copy)) == before, out
    assert "its copy cannot be trusted: keep the backup (docs/known_issues.md)" in out, out
    assert "1 backup(s) are of a kind of TIFF that ImageMagick writes wrong" in out, out
    assert "edited after it" not in out and "REAL_16BIT" not in out, out
    restore_all(copy.parent, monkeypatch)
    out = capsys.readouterr().out
    assert (md5(backup), md5(copy)) == before, out
    assert f"KEPT (both files; WRONG_COPY (page {page} {why}" in out, out
    assert "kept 1 with a copy that cannot be trusted" in out and "also edited" not in out, out


def test_a_negative_that_lost_a_tag_was_not_edited(tmp_path, monkeypatch, capsys):
    """n3 of round 54: `its copy lost metadata ... but was also edited`."""
    copy, backup = earlier_run(tmp_path, monkeypatch,
                               [dict(gray(WHITE, ALPHA), tags=[(305, 2, [b"scanner\0"])])])
    exif_stdin(copy, "-q", "-overwrite_original", "-IFD0:Software=")
    before = md5(copy)
    capsys.readouterr()
    restore_all(copy.parent, monkeypatch)
    out = capsys.readouterr().out
    assert md5(copy) == before and backup.is_file() and "KEPT (both files; WRONG_COPY (" in out, out
    assert "also edited" not in out and "not the compressed copy" not in out, out


@pytest.mark.parametrize("case", ["planar, alpha", "white, alpha", "CIELab"])
def test_two_files_with_the_same_bytes_are_still_released(tmp_path, monkeypatch, capsys, case):
    files, folder = folder_of(tmp_path, {"w": WRONG[case]})
    backup = folder / "OLD_TIFFs" / files["w"].name
    backup.parent.mkdir()
    backup.write_bytes(files["w"].read_bytes())
    assert purge(monkeypatch, folder) is True, capsys.readouterr().out
    assert not backup.exists() and files["w"].is_file()


@pytest.mark.parametrize("case", RIGHT)
def test_the_backup_of_a_good_copy_still_goes(tmp_path, monkeypatch, capsys, case):
    copy, backup = earlier_run(tmp_path, monkeypatch, RIGHT[case])
    assert purge(monkeypatch, copy.parent) is True, capsys.readouterr().out
    assert not backup.exists() and copy.is_file()


def test_a_page_that_could_not_be_checked_is_no_edit():
    """m4, and the other half of n3: what could not be checked is neither real 16-bit data nor an
    edit."""
    doubt = ct._SampleDoubt("page 1 of the copy could not be checked")
    edit = ct._SampleEdit("page 0 of the copy is not this backup reduced to 8 bits (edited?)")
    loss = ct._SampleLoss("page 0 of this backup holds real 16-bit data")
    assert [ct._is_unchecked(s) for s in (doubt, edit, loss, "the tags cannot be read (x)",
                                          "XMP-dc:Title added")] == [True, False, False, True, False]
    assert ct._metadata_refusal([doubt]).startswith("COPY_IN_8_BITS (")
    assert ct._metadata_refusal([edit, doubt]).startswith("COPY_IN_8_BITS (")
    assert ct._metadata_refusal([doubt, loss]).startswith("REAL_16BIT (")


# --- thumbnails --------------------------------------------------------------------------------

def test_no_thumbnail_is_made_of_a_picture_read_wrong(tmp_path, monkeypatch, capsys):
    """dev20: OK, and the JPEG of a photo with an opaque alpha was blank white. CIELab is read right
    but for one step of a or b, and so are the odd depths of an alpha: those thumbnails are made."""
    files, folder = folder_of(tmp_path, {**WRONG, **RIGHT})
    for dry in (True, False):
        rc, out = thumbnails(folder, monkeypatch, capsys, *(["--dry-run"] if dry else []))
        assert rc == 0, out
        for case, f in files.items():
            _pages, page, why = WRONG.get(case, (None, 1, ""))
            jpeg = f.with_name(f.stem + "_thumb.jpg")
            if page == 0 and why not in READ_RIGHT:
                assert f"SKIP (no thumbnail: page 0 {why}) | {f.name}" in out, (case, out)
                assert not jpeg.exists()
            else:
                assert ("DRY-RUN | " if dry else "OK | ") + f.name in out, (case, out)
                assert jpeg.exists() is not dry


@pytest.mark.parametrize("page,made", [("0", True), ("1", False), ("all", False)])
def test_the_page_that_is_asked_for_decides(tmp_path, monkeypatch, capsys, page, made):
    files, folder = folder_of(tmp_path, {"second": WRONG["a second page"]})
    rc, out = thumbnails(folder, monkeypatch, capsys, "--page", page)
    f = files["second"]
    assert rc == 0 and f.with_name(f.stem + "_thumb.jpg").exists() is made, out
    assert (f"SKIP (no thumbnail: page 1 {LOST}) | {f.name}" in out) is not made, out
    assert len(list(folder.iterdir())) == (2 if made else 1)


# --- what copy-exif says of a TIFF it cannot write (round 53's m2, round 54's m5) ---------------

@windows_only
@pytest.mark.parametrize("how,output_dir,why", [
    ("read-only", False, "it is read-only"), ("read-only", True, None),
    ("held", False, "it is open in another program")])
def test_copy_exif_says_why_a_tiff_cannot_be_written(tmp_path, how, output_dir, why):
    """dev20: `ERROR (exiftool EXIF)` and nothing else; with --output-dir "it is not there any
    more", of the copy it had just removed itself. Since round 63b a read-only one is only read there, and works."""
    files, folder = folder_of(tmp_path, {"p": [colour(RGB)]},
                              make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    f = files["p"]
    before = md5(f)
    out_dir = tmp_path / "out 夏 [1]"
    args = ["--input-dir", folder, *(["--output-dir", out_dir] if output_dir else [])]
    handle = open(f, "rb") if how == "held" else None
    if how == "read-only":
        os.chmod(f, stat.S_IREAD)
    try:
        rc, out = run_backend(LANES[0], COPY_EXIF, args, tmp_path)
    finally:
        if handle:
            handle.close()
        os.chmod(f, stat.S_IREAD | stat.S_IWRITE)
    if why is None:
        assert rc == 0 and f"OK | {f.name}" in out and [p.name for p in out_dir.iterdir()] == [f.name], out
        assert md5(f) == before
        return
    assert rc == 1 and f"ERROR (exiftool EXIF) | {f.name} | {why}" in out, out
    assert md5(f) == before and sorted(p.suffix for p in folder.iterdir()) == [".jpg", ".tif"]
    assert not output_dir or list(out_dir.iterdir()) == []


# --- copy-exif checks the size and the metadata after the ZIP (round 53's m1) ------------------

@pytest.mark.parametrize("what", ["cut", "tag"])
def test_copy_exif_never_lands_a_zip_that_lost_something(tmp_path, monkeypatch, capsys, what):
    """A ZIP cut in a flat border is RMSE 0 for `magick compare`, and a changed tag no pixel: dev20
    put both over the TIFF, OK+ZIP."""
    planes = np.full((3, 40, 56), 200)
    planes[:, 10:20, 10:20] = pictures(3, h=10, w=10)
    files, folder = folder_of(
        tmp_path, {"p": [tiffgen.page(planes, RGB, tags=[(305, 2, [b"scanner\0"])])]},
        make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    f = files["p"]
    real_run, real_finish = tw.magick_run, tw.finish_written_tiff

    def magick_run(args):
        return real_run([*args[:-1], "-crop", "56x36+0+0", "+repage", args[-1]])

    def finish(dst, *a, **k):
        done = real_finish(dst, *a, **k)
        tw.exiftool(["-q", "-overwrite_original", "-IFD0:Software=other", dst])
        return done
    if what == "cut":
        monkeypatch.setattr(tw, "magick_run", magick_run)
    else:
        monkeypatch.setattr(tw, "finish_written_tiff", finish)
    rc, out = copy_exif(folder, monkeypatch, capsys)
    page, tags = tiffgen.read(f)[0]
    assert np.array_equal(page, planes) and tags[259] == (1,), out
    assert rc == 1 and "ERROR (metadata not carried: page 0: " in out, out
    assert f"original untouched) | {f.name}" in out, out
    assert sorted(p.suffix for p in folder.iterdir()) == [".jpg", ".tif"], "something is left"


# --- what that check may not call lost (the checker's B2) ----------------------------------------

#: The resolution resource of a Photoshop block: its ppi, shown in inches, and another resource.
def photoshop(ppi, note=b"a layer's name"):
    fixed = round(ppi * 65536)
    data = struct.pack(">IHHIHH", fixed, 1, 2, fixed, 1, 2)
    out = b"8BIM" + struct.pack(">HHI", 0x03ED, 0, len(data)) + data
    return out + b"8BIM" + struct.pack(">HHI", 0x0FA0, 0, len(note)) + note + b"\0" * (len(note) % 2)


def photoshop_photo(ppi, note=b"a layer's name"):
    block = list(photoshop(ppi, note))
    return [colour(RGB, tags=[(282, 5, [ppi, 1]), (283, 5, [ppi, 1]), (34377, 1, block)])]


def with_tags(page, *tags):
    return dict(page, tags=[*page["tags"], *tags])


def camera_jpeg(tmp_path, *args):
    """make_jpeg's, with the 300 dpi every S5 Pro writes (or `args`)."""
    jpeg = make_jpeg(tmp_path / "j.jpg", tmp_path / "plain")
    exif_stdin(jpeg, "-q", "-overwrite_original",
               *(args or ("-IFD0:XResolution=300", "-IFD0:YResolution=300",
                          "-IFD0:ResolutionUnit=inches")))
    return jpeg


def block_resolution(path):
    return exif_stdin(path, "-s3", "-n", "-Photoshop:XResolution", "-Photoshop:YResolution").split()


@pytest.mark.parametrize("how", ["copy-exif", "copy-exif, then compress"])
@pytest.mark.parametrize("percent", [True, False], ids=["%", "no %"])
@pytest.mark.parametrize("ppi", [72, 240, 300])
def test_a_photoshop_tiff_of_another_resolution_is_compressed(tmp_path, monkeypatch, capsys, ppi,
                                                              percent, how):
    """In a path with a `%` ImageMagick sets the resolution in the Photoshop block to the TIFF's new
    one, the JPEG's: the first version of this round said `Photoshop:XResolution: 240 -> 300`. Since
    round 63 the TIFF keeps its own resolution, so there is no new one."""
    monkeypatch.setattr(sys.modules[__name__], "FOLDER", FOLDER if percent else FOLDER[:-4])
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = folder / ("a [1] 5%off.tif" if percent else "a [1].tif")
    tiffgen.write(f, *photoshop_photo(ppi))
    f.with_suffix(".jpg").write_bytes(camera_jpeg(tmp_path).read_bytes())
    before = tiffgen.read(f)
    if how == "copy-exif":
        rc, out = copy_exif(folder, monkeypatch, capsys)
        assert rc == 0 and "OK+ZIP | " in out, out
    else:
        rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", folder], tmp_path)
        assert rc == 0, out
        rc, out = compress(folder, monkeypatch, capsys, 8)
        assert rc == 0 and "OK (Uncompressed -> ZIP)" in out, out
    assert judged(before, f) == "" and tiffgen.read(f)[0][1][259] == (8,)
    assert tiffgen.read(f)[0][1][282] == (ppi, 1)
    assert block_resolution(f) == [str(ppi)] * 2
    assert b"a layer's name" in bytes(tiffgen.read(f)[0][1][34377])


@pytest.mark.parametrize("what,why", [
    ("the block says a third resolution", "Photoshop:XResolution: 240 -> 123"),
    ("another resource is changed", "Photoshop:"),
    ("a tag is changed", "page 0: tag 305 changed")])
def test_a_real_loss_next_to_it_is_still_refused(tmp_path, monkeypatch, capsys, what, why):
    note = b"a layer's name"
    page = with_tags(photoshop_photo(240, note)[0], (305, 2, [b"scanner\0"]))
    files, folder = folder_of(tmp_path, {"p": [page]}, camera_jpeg(tmp_path))
    f = files["p"]
    before = tiffgen.read(f)
    real = tw.finish_written_tiff

    def finish(dst, *a, **k):
        done = real(dst, *a, **k)
        data = Path(dst).read_bytes()
        old, new = {"the block says a third resolution": (photoshop(240, note), photoshop(123, note)),
                    "another resource is changed": (b"layer's name", b"layer's NAME"),
                    "a tag is changed": (b"scanner", b"SCANNER")}[what]
        assert data.count(old) == 1
        Path(dst).write_bytes(data.replace(old, new))
        return done
    monkeypatch.setattr(tw, "finish_written_tiff", finish)
    rc, out = copy_exif(folder, monkeypatch, capsys)
    assert rc == 1 and "ERROR (metadata not carried: " in out and why in out, out
    after = tiffgen.read(f)
    assert np.array_equal(after[0][0], before[0][0]) and after[0][1][259] == (1,), out


def test_the_block_follows_the_tiff_and_nothing_else_does(tmp_path):
    """The one value that is no loss: the source's own resolution, in pixels per inch."""
    f = tmp_path / "a [1] 夏.tif"

    def follows(key, old, new, x=240, unit=2, tags=()):
        tiffgen.write(f, with_tags(colour(RGB, tags=[(282, 5, [x, 1]), (283, 5, [72, 1]),
                                                     (296, 3, [unit])])))
        s = tw.tiffraw.read_structure(str(f))
        return tw._follows_the_tiff(key, old, new, s.pages[0], s.byteorder)
    for new, yes in ((240, True), (240.00001, True), (240.01, False), (72, False), ("240", False),
                     (0, False)):
        assert follows("Photoshop:XResolution", 300, new) is yes, new
    assert follows("Photoshop:YResolution", 300, 72) and not follows("Photoshop:YResolution", 300, 240)
    assert follows("Photoshop:XResolution", 300, 254.0, x=100, unit=3), "centimetres"
    assert not follows("Photoshop:XResolution", 300, 100, x=100, unit=3)
    assert not follows("Photoshop:XResolution", 300, 1, x=1, unit=1), "no unit"
    assert follows("Photoshop:DisplayedUnitsX", 1, 2, unit=3)
    assert not follows("Photoshop:DisplayedUnitsX", 1, 2) and not follows("Photoshop:Copyright", 0, 1)
    assert not follows("ExifIFD:FocalPlaneXResolution", 300, 240)
    none = {"Fired": False, "Function": False, "Mode": 0, "RedEyeMode": False, "Return": 0}
    assert follows("XMP-exif:Flash", "", none)
    assert not follows("XMP-exif:Flash", "", dict(none, Mode=1))
    assert not follows("XMP-exif:Flash", dict(none, Fired=True), none)
    assert not follows("XMP-exif:Title", "", none)


@pytest.mark.parametrize("percent", [True, False], ids=["%", "no %"])
def test_an_empty_flash_in_the_jpegs_xmp_is_no_loss(tmp_path, monkeypatch, capsys, percent):
    """A real JPEG of 2003 has one; exiftool writes it back with every field 0."""
    packet = tmp_path / "x.xmp"
    packet.write_text(
        "<?xpacket begin='' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta xmlns:x='adobe:ns:meta/'>"
        "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'><rdf:Description "
        "xmlns:exif='http://ns.adobe.com/exif/1.0/' "
        "xmlns:photoshop='http://ns.adobe.com/photoshop/1.0/'><photoshop:City>a town</photoshop:City>"
        "<exif:Flash rdf:parseType='Resource'>\n</exif:Flash></rdf:Description></rdf:RDF>"
        "</x:xmpmeta><?xpacket end='w'?>", encoding="utf-8")
    jpeg = camera_jpeg(tmp_path, f"-XMP<={packet}")
    monkeypatch.setattr(sys.modules[__name__], "FOLDER", FOLDER if percent else FOLDER[:-4])
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = folder / ("a [1] 5%off.tif" if percent else "a [1].tif")
    tiffgen.write(f, colour(RGB))
    f.with_suffix(".jpg").write_bytes(jpeg.read_bytes())
    before = tiffgen.read(f)
    rc, out = copy_exif(folder, monkeypatch, capsys)
    assert rc == 0 and "OK+ZIP | " in out, out
    assert judged(before, f) == "" and b"a town" in f.read_bytes()


# --- the reader on damaged files (the checker's c) ------------------------------------------------

def cut_before_the_next_pointer(tmp_path, *pages, end="<", big=False, cut=4):
    """A TIFF whose last IFD is the end of the file, without the last `cut` bytes of its pointer."""
    f = tmp_path / "a [1] 夏.tif"
    tiffgen.write(f, *pages, end=end)
    f.write_bytes(f.read_bytes()[:-cut])
    return f


@pytest.mark.parametrize("end", ["<", ">"], ids=["II", "MM"])
@pytest.mark.parametrize("cut", [1, 4])
def test_an_ifd_cut_in_its_last_bytes_is_read_as_imagemagick_does(tmp_path, end, cut):
    """The first version of this round left the page out and said nothing about it."""
    f = cut_before_the_next_pointer(tmp_path, colour(RGB), gray(BLACK, ALPHA, planar=2), end=end,
                                    cut=cut)
    r = tw.magick_probe(["identify", "-format", "%w\n", tw.magick_input(str(f))])
    assert [ln for ln in r.lines if ln] == ["41", "41"], "ImageMagick reads both pages"
    assert tw.written_wrong(str(f)) == f"page 1 {LOST}"


@pytest.mark.parametrize("pages,page,made", [(1, "0", True), (2, "1", False), (2, "all", False)])
def test_the_thumbnail_of_a_cut_file(tmp_path, monkeypatch, capsys, pages, page, made):
    """dev20 made the one of a one-page file, and the first version of this round refused it; and made
    the wrong picture of a page it did not see."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = cut_before_the_next_pointer(
        folder, *([colour(RGB)] if pages == 1 else [colour(RGB), gray(BLACK, ALPHA, planar=2)]))
    _rc, out = thumbnails(folder, monkeypatch, capsys, "--page", page)
    assert bool(list(folder.glob("*.jpg"))) is made, out
    assert (f"SKIP (no thumbnail: page 1 {LOST}) | {f.name}" in out) is not made, out


def chain(pages, end="<", count=1):
    """A file of `pages` IFDs of one tag, 262, which claims `count` values at the same place."""
    out = bytearray(struct.pack(end + "2sHI", b"II" if end == "<" else b"MM", 42, 8))
    for i in range(pages):
        out += struct.pack(end + "HHHI", 1, 262, 3, count)
        out += struct.pack(end + "HH", RGB, 0) if count == 1 else struct.pack(end + "I", 8)
        out += struct.pack(end + "I", 8 + 18 * (i + 1) if i < pages - 1 else 0)
    return bytes(out + b"\0" * (2 * count))


def test_a_chain_of_too_many_pages_is_refused(tmp_path):
    """ImageMagick reads on; the first version of this round stopped at 65,535 without a word."""
    f = tmp_path / "a [1] 夏.tif"
    f.write_bytes(chain(tw.tiffraw.MAX_PAGES))
    assert len(tw.tiffraw.page_numbers(str(f), (262,))) == tw.tiffraw.MAX_PAGES
    f.write_bytes(chain(tw.tiffraw.MAX_PAGES + 1))
    with pytest.raises(tw.tiffraw.TiffRawError, match="more than 65535 pages"):
        tw.written_wrong(str(f))
    assert tw.written_wrong(str(f), (0,)) == "", "page 0 alone is asked"


def test_the_memory_does_not_follow_what_a_file_claims(tmp_path):
    """A made-up file of 1.6 MB took over 100 GB: 65,001 pages, 65,000 values of a tag on each."""
    f = tmp_path / "a [1] 夏.tif"
    f.write_bytes(chain(1000, count=65000))
    assert f.stat().st_size < 200_000
    tracemalloc.start()
    try:
        pages = tw.tiffraw.page_numbers(str(f), (262,))
        peak = tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()
    assert len(pages) == 1000 and peak < 5_000_000, peak


# --- thumbnails --remove (round 53's r4) -------------------------------------------------------

@windows_only
def test_remove_holds_the_file_while_imagemagick_measures_it(tmp_path, monkeypatch, capsys):
    """Another program takes the photo `a[1]_thumb.tif` away right before ImageMagick opens it, and
    puts it back: ImageMagick measured its twin, `a1_thumb.tif`, and the photo was deleted."""
    folder = tmp_path / FOLDER.replace("%", "")
    folder.mkdir()
    photo, twin = folder / "a[1]_thumb.tif", folder / "a1_thumb.tif"
    tiffgen.write(photo, tiffgen.page(pictures(3, h=400, w=500), RGB))
    tiffgen.write(twin, tiffgen.page(pictures(3, h=20, w=30), RGB))
    before = md5(photo)
    real, taken = tw.run_captured, []

    def run_captured(cmd, *a, **k):
        away = tmp_path / "away.tif"
        if str(photo) not in cmd:
            return real(cmd, *a, **k)
        try:
            os.rename(photo, away)
        except PermissionError:
            return real(cmd, *a, **k)
        taken.append(photo)
        try:
            return real(cmd, *a, **k)
        finally:
            os.rename(away, photo)
    monkeypatch.setattr(tw, "run_captured", run_captured)
    _rc, out = thumbnails(folder, monkeypatch, capsys, "--remove")
    assert photo.is_file() and md5(photo) == before, out
    assert not taken and "500x400 is larger than --size 256" in out, out
    assert not twin.exists(), "the control: the small one is a thumbnail and goes"


# --- docs/known_issues.md ----------------------------------------------------------------------

@windows_only
def test_the_known_issues_commands_find_the_kinds_of_this_round(tmp_path):
    """The five commands this round adds, typed in cmd as they are written."""
    files, folder = folder_of(tmp_path, {**WRONG, **RIGHT})
    page = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")

    def listed(word):
        (command,) = {ln for ln in page.splitlines() if ln.startswith("exiftool -r ") and word in ln}
        command = command.replace('"D:\\Photos"', ".")
        r = subprocess.run(f'cmd /c "{command}"', cwd=folder, capture_output=True, text=True,
                           encoding="utf-8", errors="replace", timeout=120)
        return {case for case, f in files.items() if f.name in r.stdout}
    depths = {case for case, (_p, _n, why) in WRONG.items()
              if "(MinIsWhite) and" in why and "bits per sample" in why}
    assert len(depths) == 2 and listed("/WhiteIsZero/ and $IFD0:BitsPerSample !~") == depths
    deep_ones = {case for case, (_p, _n, why) in WRONG.items() if "ImageMagick keeps" in why}
    assert len(deep_ones) == 5 and listed("(2[4-9]|3[0-2])") == deep_ones
    assert listed("/YCbCr/") == {"YCbCr of 10 bits", "YCbCr of 12 bits, planar"}
    assert listed("CIELab") == {"CIELab", "CIELab, 16 bits"}
    assert listed("/Palette/") == {case for case, (_p, _n, why) in WRONG.items()
                                   if why in (PALETTE_PLANAR, FOUR_BITS, TEN_BITS)}
