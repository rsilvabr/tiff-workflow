"""Audit round 55b (3.4.0-dev22): Diagnose reads the samples of a TIFF itself, every page of them.

Until 3.4.0-dev21 it asked ImageMagick about page 0 alone, with its alpha on: real colour under alpha
0, a real preview or infrared page, a signed page and a real planar gray photo with an opaque alpha
were all "padded" and offered for conversion. tiffraw.sample_scan compares the two bytes of every
sample the file stores (D1 to D16, C1, C3 and C4 of the padded design), ImageMagick judges only a page
stored in a way that is not read there, and a file the conversion would refuse is not offered.

The fixtures are written by tests/tiffgen.py (struct and zlib) from known numbers: what a page holds
is known from them, never from ImageMagick. Each is in `190815_Film_伊豆沼_夏 [FINAL] 50%`, named
`a [1] 50%off.tif`, with the file that name matches as a pattern next to it, and is judged through
`_diagnose_pool`, what the menu and the presets run.

First the leftovers of round 55a's re-check: the thumbnail of a gray page of 24 bits or more that
ImageMagick reads as another picture (m1), and what Restore says of a wrong copy beside an `x.tiff`
(b of the first check)."""

import os
import struct
import sys
import tracemalloc
import zlib
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from test_audit_round45 import need_tools  # noqa: E402
from test_audit_round53 import thumbnails  # noqa: E402
from test_audit_round54 import restore_all  # noqa: E402
from test_audit_round55 import (ALPHA, ASSOCIATED, BLACK, CMYK, LOST, NEGATIVE,  # noqa: E402
                                NEGATIVE_BITS, NEGATIVE_PLANAR, RGB, WHITE, WRONG, X, deep,
                                earlier_run, folder_of, md5)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

pytestmark = need_tools

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"
NAME, TWIN = "a [1] 50%off.tif", "a 1 50%off.tif"
H, W = 33, 41


@pytest.fixture(autouse=True)
def plain_screen(monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)


# --- leftovers of round 55a ----------------------------------------------------------------------

@pytest.mark.parametrize("bits", [24, 28, 32])
def test_no_thumbnail_is_made_of_a_deep_page_read_wrong(tmp_path, monkeypatch, capsys, bits):
    """m1. dev21 asked "more than 23 bits" first, which calls a thumbnail fine: a negative, or the
    alpha as the picture, with `OK`."""
    wrong = {"white": ([deep(bits, 1, WHITE)], NEGATIVE_BITS.format(bits)),
             "white, alpha": ([deep(bits, 2, WHITE, [ALPHA])], NEGATIVE),
             "planar, alpha": ([dict(deep(bits, 2, BLACK, [ALPHA]), planar=2)], LOST)}
    right = {"gray": [deep(bits)], "RGB": [deep(bits, 3, RGB)],
             "planar RGB": [dict(deep(bits, 3, RGB), planar=2)]}
    files, folder = folder_of(tmp_path, {**{k: v[0] for k, v in wrong.items()}, **right})
    rc, out = thumbnails(folder, monkeypatch, capsys)
    assert rc == 0, out
    for case, f in files.items():
        made = f.with_name(f.stem + "_thumb.jpg").exists()
        if case in right:
            assert made and "bits per sample: ImageMagick keeps 23" in tw.written_wrong(str(f)), case
        else:
            why = f"page 0 {wrong[case][1]}"
            assert not made and f"SKIP (no thumbnail: {why}) | {f.name}" in out, (case, out)
            assert tw.written_wrong(str(f)) == why, case


@pytest.mark.parametrize("case", ["planar, alpha", "white, alpha", "CIELab"])
def test_restore_says_what_it_knows_of_a_wrong_copy_beside_a_tiff(tmp_path, monkeypatch, capsys, case):
    """b. `x.tiff` is written as `x.tif`; Restore puts the original back next to it."""
    copy, backup = earlier_run(tmp_path, monkeypatch, WRONG[case])
    original = backup.with_suffix(".tiff")
    backup.rename(original)
    before = md5(original), md5(copy)
    capsys.readouterr()
    restore_all(copy.parent, monkeypatch)
    out = capsys.readouterr().out
    restored = copy.with_suffix(".tiff")
    assert (md5(restored), md5(copy)) == before and not original.exists(), out
    assert "not the compressed copy" not in out, out
    assert (f"KEPT BESIDE IT: {copy.name} -- if it is the compressed copy of the restored "
            f"{restored.name}, it is a wrong one (WRONG_COPY (page 0 ") in out, out


# --- the fixtures --------------------------------------------------------------------------------

def eight(channels, h=H, w=W, seed=3):
    """8-bit values, the darkest and the brightest among them."""
    a = np.random.default_rng([seed, channels]).integers(0, 256, (channels, h, w))
    a[:, 0, :2] = 0, 255
    return a


def page(samples, photometric, *extras, **kw):
    return tiffgen.page(samples, photometric, kw.pop("bits", 16), list(extras), **kw)


def channels_of(photometric, extras):
    return {RGB: 3, CMYK: 4}.get(photometric, 1) + len(extras)


def padded(photometric=RGB, *extras, h=H, w=W, **kw):
    return page(eight(channels_of(photometric, extras), h, w) * 257, photometric, *extras, **kw)


def real(photometric=RGB, *extras, h=H, w=W, **kw):
    samples = np.random.default_rng(7).integers(0, 65536, (channels_of(photometric, extras), h, w))
    return page(samples, photometric, *extras, **kw)


def photo(tmp_path, *pages, twin=None, **kw):
    """`pages` as the photo NAME, and `twin` (real 16-bit data) as the file that matches it."""
    folder = tmp_path / FOLDER
    folder.mkdir(exist_ok=True)
    tiffgen.write(folder / TWIN, twin or real(h=9, w=11))
    tiffgen.write(folder / NAME, *pages, **kw)
    return folder / NAME


def verdict(path):
    """(status, detail), through the pool the menu and the presets run."""
    (result,) = ct._diagnose_pool([Path(path)], 1)
    return result.status, result.detail


def scan(path):
    return [p.verdict for p in tw.tiffraw.sample_scan(str(path))]


def cfg():
    return SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)


def run_preset(root, tmp_path, monkeypatch, capsys, **kw):
    """(exit code, what it printed) of a Diagnose preset over `root`."""
    work = tmp_path / "work"
    work.mkdir(exist_ok=True)
    monkeypatch.chdir(work)
    capsys.readouterr()
    entry = {"kind": "diagnose", "label": "Diagnose", "commands": None, "time": "2026-12-13 12:00:00",
             "manifest_path": None, "manifest_workflow": None, "manifest_default_mode": None,
             "autofind": None, "diagnose": {"roots": [str(root)], "scope": "", "skip_names": "",
                                            "workers": 2, "temp_dir": None, **kw}}
    rc = ct._run_journal(cfg(), entry, "Preset: padded", unattended=True)
    return rc, capsys.readouterr().out


# --- what is padded, page by page (D1 to D5, D11, D12) --------------------------------------------

def under_alpha_0(photometric):
    """D1: every visible pixel padded; under alpha 0 the colour is real 16-bit data."""
    p = padded(photometric, ALPHA)
    p["planes"][-1, 10:20] = 0
    p["planes"][:-1, 10:20] = np.minimum(p["planes"][:-1, 10:20] + 1, 65534)
    return p


def infrared(kind):
    """An infrared page as a scanner writes it: gray, full size, SubfileType 4 (a mask)."""
    return dict(kind(BLACK), tags=[(254, 4, [4])])


def preview(kind, **kw):
    return dict(kind(RGB, h=12, w=16, **kw), tags=[(254, 4, [1])])


PREDICTED = {"deflate": True, "predictor": 2}
PARTLY = "partly padded: {} padded, {} real 16-bit"
LOW = "real 16-bit (the low byte of every sample of page 0 is 0)"
FILES = {
    "D1 real under alpha 0": ([under_alpha_0(RGB)], "real", "real 16-bit"),
    "D1 gray, real under alpha 0": ([under_alpha_0(BLACK)], "real", "real 16-bit"),
    "D2 a real preview page": ([padded(), preview(real)], "partly", PARTLY.format("page 0", "page 1")),
    "D2 with the predictor": ([padded(**PREDICTED), preview(real, **PREDICTED)], "partly",
                              PARTLY.format("page 0", "page 1")),
    "D3 a real infrared page": ([padded(), preview(padded), infrared(real)], "partly",
                                PARTLY.format("pages 0 and 1", "page 2")),
    "D3 padded infrared, real photo": ([real(), infrared(padded)], "partly",
                                       PARTLY.format("page 1", "page 0")),
    "D3 a real infrared channel": ([page(np.concatenate([eight(3) * 257, real(BLACK)["planes"]]),
                                         RGB, X)], "real", "real 16-bit"),
    "D4 three padded pages": ([padded(), preview(padded), infrared(padded)], "padded", "padded 8-bit"),
    "D4 a padded photo, an 8-bit preview": (
        [padded(), dict(page(eight(3, 12, 16), RGB, bits=8), tags=[(254, 4, [1])])], "padded",
        "padded 8-bit"),
    "D5 low byte zero": ([page(eight(3) * 256, RGB)], "real", LOW),
    "D5 low byte zero, predictor": ([page(eight(3) * 256, RGB, **PREDICTED)], "real", LOW),
    "D11 signed": ([dict(padded(), tags=[(339, 3, [2, 2, 2])])], "other", "16-bit signed-integer"),
    "D11 signed, second page": ([padded(), dict(padded(BLACK), tags=[(254, 4, [4]), (339, 3, [2])])],
                                "refused",
                                "padded, but not converted: page 1 holds signed-integer samples"),
    "D11 float16": ([dict(padded(), tags=[(339, 3, [3, 3, 3])])], "other", "16-bit floating-point"),
    "D11 8 bits": ([page(eight(3), RGB, bits=8)], "other", "8-bit (not 16-bit)"),
    "D11 1 bit": ([page(eight(1) % 2, BLACK, bits=1)], "other", "1-bit (not 16-bit)"),
    "D11 12 bits": ([page(eight(3) * 16, RGB, bits=12)], "other", "12-bit (not 16-bit)"),
    "D12 all black": ([page(np.zeros((3, H, W), int), RGB)], "padded", "padded 8-bit"),
    "D12 all white": ([page(np.full((3, H, W), 65535), RGB)], "padded", "padded 8-bit"),
    "a real photo": ([real()], "real", "real 16-bit"),
}


@pytest.mark.parametrize("case", FILES)
def test_the_verdict_comes_from_every_sample_of_every_page(tmp_path, case):
    pages, status, detail = FILES[case]
    got, why = verdict(photo(tmp_path, *pages))
    assert got == status and why.startswith(detail), (got, why)


# --- each storage (D6 to D9) -----------------------------------------------------------------------

def ps(v):
    """Photoshop's 8 -> 16 bits, through its 15-bit range: off by one for half of the values."""
    return np.floor(np.floor(v * 32768 / 255 + .5) * 65535 / 32768 + .5).astype(int)


def one_off(*at, by=1):
    a = eight(3) * 257
    a[at] = (a[at] + by) % 65536
    return a


def wrapped():
    """D7: every difference is one of a padded row (257 * 200), and the second sample is 257 * 400
    modulo 65536, which is no 8-bit value stretched."""
    a = eight(3) * 257
    a[:, 5] = np.cumsum(np.full((3, W), 200 * 257), axis=1) % 65536
    return a


#: {name: (samples, the verdict of the page)}
SAMPLES = {"padded": (eight(3) * 257, "padded"), "low byte zero": (eight(3) * 256, "lowzero"),
           "photoshop": (ps(eight(3)), "real"),
           "dither": (np.clip(eight(3) * 257 + np.arange(W) % 3 - 1, 0, 65535), "real"),
           "first sample": (one_off(0, 0, 0), "real"), "last sample": (one_off(2, H - 1, W - 1), "real"),
           "middle sample": (one_off(1, H // 2, W // 2, by=256), "real"),
           "sums leave the 8 bits": (wrapped(), "real")}
STORED = {"uncompressed": {}, "deflate": {"compression": 8}, "old deflate": {"compression": 32946},
          "fill order 2": {"fill": 2},
          "predictor": {"compression": 8, "predictor": 2},
          "old deflate, predictor": {"compression": 32946, "predictor": 2},
          "fill order 2, deflate": {"fill": 2, "compression": 8},
          "lzw": {"compression": 5}, "lzw, predictor": {"compression": 5, "predictor": 2},
          "packbits": {"compression": 32773}, "tiles": {"tile": (16, 32)},
          "tiles, predictor": {"tile": (16, 32), "compression": 8, "predictor": 2}}
#: Read by sample_scan to the end; with the predictor it can only prove that a page is real.
READ = ("uncompressed", "deflate", "old deflate", "fill order 2")
PREDICTOR = ("predictor", "old deflate, predictor")


@pytest.mark.parametrize("how", STORED)
@pytest.mark.parametrize("what", SAMPLES)
def test_each_storage_is_read_right_or_handed_on(tmp_path, how, what):
    """D6 to D9, with tifffile as the witness of the fixture: II and MM, classic and BigTIFF, chunky
    and planar, 1, 7 and all rows per strip."""
    samples, want = SAMPLES[what]
    for end, big, planar, rows in (("<", False, 1, 7), (">", False, 2, 1), ("<", True, 2, 100),
                                   (">", True, 1, 100)):
        f = tmp_path / "x.tif"
        tiffgen.write(f, page(samples, RGB, planar=planar, rows=rows, **STORED[how]), end=end, big=big)
        with tifffile.TiffFile(str(f)) as t:
            a = t.pages[0].asarray()
        assert np.array_equal(a if planar == 2 else np.moveaxis(a, -1, 0), samples), "the fixture"
        (got,) = scan(f)
        if how in READ:
            assert got == want
        elif how in PREDICTOR:
            assert got == ("candidate" if what in ("padded", "sums leave the 8 bits") else want)
        else:
            assert got == "unread"


@pytest.mark.parametrize("how", [k for k in STORED if k not in READ])
def test_what_is_handed_on_is_settled_by_imagemagick(tmp_path, how):
    for what in ("padded", "last sample", "sums leave the 8 bits", "low byte zero"):
        samples, want = SAMPLES[what]
        f = photo(tmp_path, page(samples, RGB, **STORED[how]))
        assert verdict(f)[0] == ("padded" if want == "padded" else "real"), what


@pytest.mark.parametrize("photometric,extras", [(BLACK, ()), (BLACK, (ALPHA,)), (RGB, (X,)),
                                                (RGB, (ALPHA, X)), (CMYK, ()), (CMYK, (ALPHA,))],
                         ids=["gray", "gray+alpha", "RGB+IR", "RGB+alpha+IR", "CMYK", "CMYK+alpha"])
@pytest.mark.parametrize("how", ["uncompressed", "predictor", "lzw", "tiles"])
def test_every_channel_counts(tmp_path, photometric, extras, how):
    """One sample off by one in each channel in turn, an infrared and an alpha among them."""
    good = padded(photometric, *extras, **STORED[how])
    assert verdict(photo(tmp_path, good))[0] == "padded"
    for channel in range(len(good["planes"])):
        samples = good["planes"].copy()
        samples[channel, 20, 30] ^= 1
        assert verdict(photo(tmp_path, dict(good, planes=samples)))[0] == "real", channel


# --- what is never a verdict (D10, C4) --------------------------------------------------------------

def field(b, code):
    """(where the value field of tag `code` is, its count) in page 0 of a classic II file."""
    at = struct.unpack_from("<I", b, 4)[0]
    for i in range(struct.unpack_from("<H", b, at)[0]):
        c, _kind, count = struct.unpack_from("<HHI", b, at + 2 + 12 * i)
        if c == code:
            return at + 10 + 12 * i, count
    raise KeyError(code)


def strip(b, code, i):
    """Where the number of strip `i` is in table `code` (273 the places, 279 the sizes)."""
    at, count = field(b, code)
    return (at if count == 1 else struct.unpack_from("<I", b, at)[0]) + 4 * (i % count)


def number(b, at):
    return struct.unpack_from("<I", b, at)[0]


def outside(b):
    struct.pack_into("<I", b, strip(b, 273, -1), 1 << 30)


def sized(by, i):
    def damage(b):
        at = strip(b, 279, i)
        struct.pack_into("<I", b, at, number(b, at) + by)
    return damage


def flipped(b):
    """Four bytes in the middle of the first Deflate strip."""
    at = number(b, strip(b, 273, 0)) + number(b, strip(b, 279, 0)) // 2
    b[at:at + 4] = bytes(x ^ 0x5A for x in b[at:at + 4])


def another_size(b):
    """The first Deflate strip is another one, whole, of 10 rows instead of 7."""
    data = zlib.compress(b"\1\1" * (3 * W * 10))
    struct.pack_into("<I", b, strip(b, 273, 0), len(b))
    struct.pack_into("<I", b, strip(b, 279, 0), len(data))
    b += data


def table_outside(b):
    struct.pack_into("<I", b, field(b, 273)[0], len(b) - 8)


DEFLATE = {"compression": 8}
DAMAGE = {"a strip outside the file": ({}, outside, "a strip lies outside the file"),
          "outside, LZW": ({"compression": 5}, outside, "a strip lies outside the file"),
          "outside, tiles": ({"tile": (16, 16)}, None, "a strip lies outside the file"),
          "cut short": ({}, sized(-2, -1), "a strip has"),
          "too long": ({}, sized(2, 0), "a strip has more than"),
          "does not inflate": (DEFLATE, flipped, "a strip"),
          "does not inflate, predictor": (PREDICTED, flipped, "a strip"),
          "no end": (DEFLATE, sized(-6, 0), "has no end"),
          "another size": (DEFLATE, another_size, "a strip has more than"),
          "the table outside the file": ({}, table_outside, "the table of its strips lies outside")}


@pytest.mark.parametrize("case", DAMAGE)
def test_a_damaged_page_is_an_error_and_never_cached(tmp_path, case, monkeypatch, capsys):
    how, damage, why = DAMAGE[case]
    f = photo(tmp_path, padded(**how))
    b = bytearray(f.read_bytes())
    if damage:
        damage(b)
    else:
        at, count = field(b, 324)
        struct.pack_into("<I", b, number(b, at) + 4 * (count - 1), 1 << 30)
    f.write_bytes(b)
    status, detail = verdict(f)
    assert status == "error" and why in detail, (status, detail)
    with pytest.raises(tw.tiffraw.TiffDamaged):
        tw.tiffraw.sample_scan(str(f))
    (f.parent / TWIN).unlink()
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 1 and "Errors: 1" in out and "Could not be checked:" in out, out
    assert ct._load_diagnose_cache() == {}


def test_a_real_photo_cut_short_is_an_error_too(tmp_path):
    """Its first block proves it real; the table of its strips says that the file is not whole."""
    f = photo(tmp_path, real())
    b = bytearray(f.read_bytes())
    outside(b)
    f.write_bytes(b)
    assert verdict(f) == ("error", "ERROR: damaged, page 0: a strip lies outside the file")


def test_a_file_that_is_no_tiff(tmp_path):
    """The bit depth of a PNG named .tif is ImageMagick's to say; a broken file is an error."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    tw.magick_run(["-size", "20x10", "gradient:", "-depth", "8", f"png:{tmp_path / 'p.png'}"])
    (tmp_path / "p.png").rename(folder / NAME)
    assert verdict(folder / NAME) == ("other", "8-bit, and no TIFF")
    for data in (b"", b"II*\0", b"II*\0" + b"\xff" * 60, b"no picture"):
        (folder / NAME).write_bytes(data)
        assert verdict(folder / NAME)[0] == "error", data


# --- a file the conversion refuses is never offered ----------------------------------------------------

def premultiplied():
    p = padded(RGB, ASSOCIATED)
    p["planes"][-1] = 257 * 100
    return p


NOT_OFFERED = {
    "planar gray, alpha": (padded(BLACK, ALPHA, planar=2), f"page 0 {LOST}"),
    "planar gray, infrared, predictor": (padded(BLACK, X, planar=2, **PREDICTED), f"page 0 {LOST}"),
    "white, alpha": (padded(WHITE, ALPHA), f"page 0 {NEGATIVE}"),
    "white, planar": (padded(WHITE, planar=2), f"page 0 {NEGATIVE_PLANAR}"),
    "white, infrared, lzw": (padded(WHITE, X, compression=5), f"page 0 {NEGATIVE}"),
    "premultiplied alpha": (premultiplied(),
                            "a page holds associated (premultiplied) alpha that is not opaque"),
    "CIELab": (page(eight(3) * 257, 8), "page 0 holds 16-bit CIELab samples"),
    "YCbCr": (page(eight(3) * 257, 6, tags=[(530, 3, [1, 1])]), "page 0 holds 16-bit YCbCr samples"),
}


@pytest.mark.parametrize("case", NOT_OFFERED)
def test_a_padded_file_that_would_be_written_wrong_is_not_offered(tmp_path, case, monkeypatch, capsys):
    """Its samples are padded: it is the WRITE that is wrong. Diagnose says why, converts nothing and
    asks again on the next run (what is refused depends on the version)."""
    what, why = NOT_OFFERED[case]
    f = photo(tmp_path, what)
    before = md5(f)
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "Padded 8-bit: 0" in out, out
    assert "Padded or not judged, not converted: 1" in out and "SKIPPED" not in out, out
    assert md5(f) == before and not (f.parent / "OLD_PADDED").exists()
    judged = "not judged: " if scan(f)[0] in ("candidate", "unread") else "padded, but not converted: "
    assert f"{f} -- {judged}{why}" in out, out
    assert verdict(f) == ("refused", judged + why)
    assert [Path(k).name for k in ct._load_diagnose_cache()] == [TWIN.lower()]


@pytest.mark.parametrize("how", ["uncompressed", "predictor", "lzw", "tiles"])
@pytest.mark.parametrize("planar", [1, 2])
def test_a_real_gray_photo_with_an_opaque_alpha_is_never_padded(tmp_path, how, planar):
    """B3 of round 54: ImageMagick reads the alpha of the planar one over the picture. Diagnose called
    it padded, and the conversion made it blank white."""
    samples = np.stack([real(BLACK)["planes"][0], np.full((H, W), 65535)])
    f = photo(tmp_path, page(samples, BLACK, ALPHA, planar=planar, **STORED[how]))
    if planar == 2 and how in ("lzw", "tiles"):         # nobody here can read it: said, not judged
        assert verdict(f) == ("refused", f"not judged: page 0 {LOST}")
    else:
        assert verdict(f)[0] == "real"


def test_the_menu_names_them_and_offers_the_padded_ones_alone(tmp_path, monkeypatch, capsys):
    folder = photo(tmp_path, padded()).parent
    tiffgen.write(folder / "b partly.tif", padded(), infrared(real))
    tiffgen.write(folder / "c white.tif", padded(WHITE, ALPHA))
    tiffgen.write(folder / "d low.tif", page(eight(3) * 256, RGB))
    offered = []
    monkeypatch.setattr(ct, "_compress_padded_files", lambda files, *a: offered.append(files) or {})
    monkeypatch.chdir(tmp_path)
    for _again in range(2):             # the second time from the cache
        answers = iter([str(folder), "-", "-", "2", "", "n", "y"])
        monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
        assert ct.run_diagnose_tiffs(cfg()) is True
        out = capsys.readouterr().out
        assert offered.pop() == [folder / NAME] and offered == []
        assert f"{folder / 'b partly.tif'} -- partly padded: page 0 padded, page 1 real 16-bit" in out
        assert f"{folder / 'c white.tif'} -- padded, but not converted: page 0 {NEGATIVE}" in out, out
        assert f"{folder / 'd low.tif'} -- real 16-bit (the low byte of every sample" in out, out


def test_a_preset_converts_the_padded_file_and_leaves_the_others(tmp_path, monkeypatch, capsys):
    folder = photo(tmp_path, padded()).parent
    partly = folder / "b [2] partly.tif"
    tiffgen.write(partly, padded(), preview(real))
    before = {p.name: md5(p) for p in (partly, folder / TWIN)}
    rc, out = run_preset(folder, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "Converted to 8-bit now: 1 of 1" in out and "Partly padded: 1" in out, out
    assert {p.name: md5(p) for p in (partly, folder / TWIN)} == before
    assert [p.name for p in (folder / "OLD_PADDED").iterdir()] == [NAME]
    assert np.array_equal(tiffgen.read(folder / NAME)[0][0], eight(3))


# --- what a check costs (D13 to D15) -----------------------------------------------------------------

class Counting:
    """A file that counts the bytes read from it."""

    def __init__(self, f, seen):
        self.f, self.seen = f, seen

    def read(self, n=-1):
        data = self.f.read(n)
        self.seen.append(len(data))
        return data

    def __getattr__(self, name):
        return getattr(self.f, name)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self.f.close()


def claims(width, height, rows, offsets, counts, compression=1, data=b"", pages=1, behind=0):
    """A little II file whose `pages` pages claim all this, 16-bit gray; its directories `behind`
    bytes further on."""
    out = bytearray(b"II*\0\0\0\0\0" + data)
    start = behind or len(out) + len(out) % 2
    tail, tables = bytearray(), []
    for values in (offsets, counts):
        tables.append(start + len(tail) if len(values) > 1 else values[0])
        tail += struct.pack(f"<{len(values)}I", *values) if len(values) > 1 else b""
    struct.pack_into("<I", out, 4, start + len(tail))
    for i in range(pages):
        tags = [(256, 4, 1, width), (257, 4, 1, height), (258, 3, 1, 16), (259, 3, 1, compression),
                (262, 3, 1, 1), (273, 4, len(offsets), tables[0]), (277, 3, 1, 1), (278, 4, 1, rows),
                (279, 4, len(counts), tables[1])]
        tail += struct.pack("<H", len(tags)) + b"".join(struct.pack("<HHII", *t) for t in tags)
        tail += struct.pack("<I", start + len(tail) + 4 if i < pages - 1 else 0)
    return out, start, tail


def write_claims(path, *a, **kw):
    out, start, tail = claims(*a, **kw)
    with open(path, "wb") as f:
        f.write(out)
        f.seek(start)
        f.write(tail)


@pytest.mark.parametrize("compression", [1, 8])
def test_a_real_photo_is_settled_by_its_first_64_kib(tmp_path, monkeypatch, compression):
    """D13, a file of 250 MB in one strip: the rest of it is never read."""
    f = tmp_path / "a [1] 夏.tif"
    data = np.random.default_rng(1).integers(0, 65536, 100_000, np.uint16).tobytes()
    if compression == 8:
        data = zlib.compress(data, 1)
    size = 250 * 2**20
    write_claims(f, 10_000, size // 20_000, size, [8], [size // 20_000 * 20_000], compression, data,
                 behind=size + 8)
    assert f.stat().st_size > size
    seen = []
    monkeypatch.setattr(tw.tiffraw, "open", lambda *a: Counting(open(*a), seen), raising=False)
    assert scan(f) == ["real"]
    assert max(seen) == 65536 and sum(seen) < 65536 + 1024, seen


def test_no_tool_starts_and_no_size_is_read_for_a_real_photo(tmp_path, monkeypatch, capsys):
    """D15: exiftool opened every file of the library before the pool started, and ImageMagick
    decoded each one."""
    folder = photo(tmp_path, real(**PREDICTED)).parent
    for i in range(6):
        tiffgen.write(folder / f"b [{i}].tif", real() if i % 2 else page(eight(3), RGB, bits=8))
    tiffgen.write(folder / "c.tif", padded())
    ran = []
    run = ct._run_captured
    monkeypatch.setattr(ct, "_run_captured",
                        lambda cmd, *a, **k: ran.append((cmd, k)) or run(cmd, *a, **k))
    rc, out = run_preset(folder, tmp_path, monkeypatch, capsys)
    assert rc == 0 and "Real 16-bit: 5" in out and "Padded 8-bit: 1" in out, out
    (cmd, kw), = ran                    # the sample layout of the padded one
    assert cmd[0] == "exiftool" and kw["input"].decode("utf-8").count(".tif") == 1, ran


@pytest.mark.parametrize("name,twin", [(padded, real), (real, padded)], ids=["padded", "real"])
@pytest.mark.parametrize("how", ["lzw", "predictor"])
def test_no_alias_is_made_no_file_written_and_no_twin_read(tmp_path, monkeypatch, name, twin, how):
    """D14, on pages ImageMagick has to settle (but the real one with the predictor). dev21 gave it a
    second name of the photo, in %TEMP% or the root of its volume."""
    f = photo(tmp_path, name(**STORED[how]), twin=twin())
    made = []
    real_folder = tw.make_alias_folder
    monkeypatch.setattr(tw, "make_alias_folder", lambda *a, **k: made.append(a) or real_folder(*a, **k))
    monkeypatch.setattr(ct, "_magick_alias_dir", None)
    monkeypatch.setattr(ct, "_magick_alias_volumes", {})
    before = {p: (md5(p), p.stat().st_mtime_ns) for p in f.parent.iterdir()}
    assert verdict(f)[0] == ("padded" if name is padded else "real")
    assert {p: (md5(p), p.stat().st_mtime_ns) for p in f.parent.iterdir()} == before
    assert made == []


@pytest.mark.parametrize("folder,twin", [("x [FINAL] 夏", "x F 夏"), ("a[1]", "a1"), ("a{1,2} 50%", "a1 50%"),
                                         ("r[0-9][!x]", "r12"), ("[FINAL]/a[1]", "F/a1")])
def test_a_folder_with_brackets_needs_no_alias(tmp_path, monkeypatch, folder, twin):
    """n1 of round 52: ImageMagick takes the folders of a path as they are. The purge gate of two files
    below such a folder, each with another picture of the same name in the folder that matches."""
    name = "0014_14 (2) 50%off.tif"
    for place, seed in ((folder, 3), (twin, 4)):
        for sub in ("", "OLD_TIFFs"):
            f = tmp_path / place / sub / name
            f.parent.mkdir(parents=True, exist_ok=True)
            same = seed == 3 or not sub         # the pair of the twin folder does not match
            tiffgen.write(f, page(eight(3, seed=seed if same else 9) * 257, RGB, deflate=not sub))
    made = []
    real_folder = tw.make_alias_folder
    monkeypatch.setattr(tw, "make_alias_folder", lambda *a, **k: made.append(a) or real_folder(*a, **k))
    monkeypatch.setattr(ct, "_magick_alias_dir", None)
    monkeypatch.setattr(ct, "_magick_alias_volumes", {})

    def judge(place):
        return ct._compare_tiff_metadata(tmp_path / place / "OLD_TIFFs" / name, tmp_path / place / name)
    assert judge(folder)[0] is True, judge(folder)
    assert judge(twin)[0] is False
    assert made == []


# --- what a file may claim --------------------------------------------------------------------------

ZEROS = b"\0" * 200_000
BOMB = zlib.compress(b"\0" * 50_000_000, 9)
CLAIMS = {
    "20,000 strips that are the same 200,000 bytes": (
        (100_000, 20_000, 1, [8] * 20_000, [200_000] * 20_000, 1, ZEROS), "unread"),
    "300 pages of one strip": ((100_000, 1, 1, [8], [200_000], 1, ZEROS, 300), "padded"),
    "a strip that inflates to 50 MB for a page of 2,000 bytes": (
        (1000, 1, 1, [8], [len(BOMB)], 8, BOMB), "damaged"),
    "4 billion rows in one strip": ((1000, 2**32 - 1, 1, [8], [2000], 1, ZEROS), "unread"),
    "4 exabytes of samples": ((2**31, 2**31, 2**31, [8], [200_000], 1, ZEROS), "damaged"),
}


@pytest.mark.parametrize("case", CLAIMS)
def test_the_memory_and_the_work_do_not_follow_what_a_file_claims(tmp_path, case):
    what, want = CLAIMS[case]
    f = tmp_path / "a [1] 夏.tif"
    write_claims(f, *what)
    tracemalloc.start()
    try:
        got = scan(f)
    except tw.tiffraw.TiffDamaged:
        got = ["damaged"]
    finally:
        peak = tracemalloc.get_traced_memory()[1]
        tracemalloc.stop()
    assert got[0] == want and set(got[1:]) <= {"unread"} and peak < 2_000_000, (want, got[:3], peak)


def test_a_stack_only_imagemagick_can_read_is_not_started(tmp_path, monkeypatch):
    """One process per page: a file of hundreds of them is said, not judged."""
    f = photo(tmp_path, *[padded(BLACK, h=2, w=2, compression=5)] * (ct._MAGICK_PAGES + 1))
    monkeypatch.setattr(ct, "_page_is_padded", lambda *a: pytest.fail("ImageMagick was started"))
    assert verdict(f) == ("refused", "not judged: only ImageMagick can read 65 of its pages")


@pytest.mark.parametrize("odd", [(315, 129, b"abc\0"), (65000, 99, b"\xff\xff\xff\0")],
                         ids=["a type of Exif 3", "an unknown type"])
def test_a_tag_nobody_knows_is_no_reason(tmp_path, odd):
    """tiffraw.read_structure refuses such a file; ImageMagick and Diagnose read it."""
    assert verdict(photo(tmp_path, dict(padded(), tags=[odd])))[0] == "padded"
    assert verdict(photo(tmp_path, dict(real(), tags=[odd])))[0] == "real"


# --- the cache (C1, C3, C4) -------------------------------------------------------------------------

def test_an_entry_of_an_earlier_version_is_checked_again(tmp_path, monkeypatch, capsys):
    """C1: dev21 had looked at page 0 alone."""
    f = photo(tmp_path, *FILES["D3 a real infrared page"][0])
    key, size, mtime = ct._file_key(f)
    ct._save_diagnose_cache({key: {"size": size, "mtime_ns": mtime, "status": "padded", "rmse": 0.0,
                                   "detail": "padded 8-bit (round-trip RMSE=0)"}})
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys)
    assert rc == 0 and "2 to check, 0 unchanged" in out and "Partly padded: 1" in out, out
    detail = "partly padded: pages 0 and 1 padded, page 2 real 16-bit"
    assert ct._load_diagnose_cache()[key] == {
        "v": 2, "size": size, "mtime_ns": mtime, "status": "partly", "detail": detail,
        "pages": ["padded", "padded", "real"]}
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys)
    assert "0 to check, 2 unchanged" in out and f"{f} -- {detail}" in out, out


@pytest.mark.parametrize("step,saves", [(0.01, 1), (1.0, 4)])
def test_the_cache_is_saved_by_time_at_the_end_and_on_ctrl_c(tmp_path, monkeypatch, step, saves):
    """C3: the whole file was written every 25 results, the largest write of a fast run."""
    clock, saved, stop = [0.0], [], []
    files = [tmp_path / f"{i}.tif" for i in range(100)]
    keys = {f: (str(f), 1, 2) for f in files}
    monkeypatch.setattr(ct, "time", SimpleNamespace(**{**vars(ct.time), "monotonic": lambda: clock[0]}))
    monkeypatch.setattr(ct, "_save_diagnose_cache", lambda cache: saved.append(len(cache)))

    def pool(todo, workers, on_result=None, **kw):
        for i, f in enumerate(todo):
            clock[0] += step
            on_result(SimpleNamespace(path=f, status="real", detail="real 16-bit", rmse=1.0,
                                      pages=("real",)))
            if stop and i == 9:
                raise KeyboardInterrupt
        return []
    monkeypatch.setattr(ct, "_diagnose_pool", pool)
    ct._check_with_cache(files, keys, {}, 1)
    assert len(saved) == saves and saved[-1] == 100, saved
    saved.clear()
    stop.append(True)
    with pytest.raises(KeyboardInterrupt):
        ct._check_with_cache(files, keys, {}, 1)
    assert saved == [10]


# --- the real files (D16) ---------------------------------------------------------------------------

FIXTURES = os.environ.get("TW_FIXTURES")


@pytest.mark.skipif(not FIXTURES, reason="TW_FIXTURES is not set")
def test_the_real_files_are_judged_as_tifffile_reads_them():
    """The fixtures of up to 60 MB; all 160 were read for the round's report."""
    files = [p for p in Path(FIXTURES).rglob("*")
             if p.suffix.lower() in (".tif", ".tiff") and p.stat().st_size < 60 * 2**20]
    assert files
    for f in files:
        with tifffile.TiffFile(str(f)) as t:
            want = []
            for p in t.pages:
                if p.bitspersample != 16 or p.sampleformat != 1:
                    want.append("other")
                    continue
                a = p.asarray()
                want.append("padded" if np.array_equal(a >> 8, a & 255) else
                            "real" if (a & 255).any() else "lowzero")
        got = scan(f)
        assert len(got) == len(want) and all(
            g == w or g == "unread" or (g, w) == ("candidate", "padded") for g, w in zip(got, want)), f
