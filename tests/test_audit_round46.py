"""Audit round 46 (3.4.0-dev12): float TIFFs and the sample layout (the audit of 2026-12-10: D-2,
D-4, D-5; owner's answers Q10, Q12), and round 45's checker m1.

- m1: a page marked REDUCEDIMAGE AND MASK (SubfileType 5, or 7) passed the marked half of the
  thumbnail rule and --generate-thumbnail dropped it. A MASK page is never a thumbnail now.
- D-4: a BitsPerSample with ONE value for several samples (a shorthand libtiff and magick
  accept) made the source's layout "16" against the copy's "16,16,16": a healthy file was
  refused on every run (`ERROR (sample layout changed ...)`, exit 1). The value is repeated
  for each sample, as tiffraw reads it.
- D-2: a float32 / float64 TIFF went through ImageMagick, which rounds float samples (0.01% of
  float32 samples by one ulp, every float64 sample), and its compare called it identical: mode 8
  replaced the original. Now a file with a float page is never rewritten: `SKIP (not rewritten -
  floating-point samples: ImageMagick would round them)` in every mode, `OK+SKIP-ZIP` in
  copy-exif, and Delete OLD_TIFFs keeps a float pair an earlier version wrote.
- D-5 is documented (pixel_identical's docstring), not changed.

Real ImageMagick and exiftool; float files made with tifffile (no real float fixture exists);
every fixture in a hostile folder (Japanese, [ ], a space, '%', parentheses), built under a plain
name and renamed.
"""

import hashlib
import os
import struct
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

from test_audit_round34 import COPY_EXIF, LANES, compression, exif, make_jpeg  # noqa: E402
from test_audit_round34 import run as run_backend  # noqa: E402
from test_audit_round39 import ROUTES  # noqa: E402
from test_audit_round40 import purge  # noqa: E402
from test_audit_round45 import (REFUSED, compress, need_tools, structure_with,  # noqa: E402
                                two_pages)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

NAME = "0014_14 (2).tif"
FLOAT_SKIP = ("SKIP (not rewritten - floating-point samples: ImageMagick would round them) | "
              + NAME)


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def tifs_under(folder: Path):
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*")
                  if p.suffix.lower() in (".tif", ".tiff"))


# --- m1 of round 45's checker: a MASK page is never a thumbnail -----------------------------------

def test_a_mask_page_is_never_a_thumbnail_whatever_else_it_is_marked():
    r = tw.thumbnail_page_refusal
    assert r(structure_with({254: 5}), 1) == "160x120, mask"     # REDUCEDIMAGE + MASK
    assert r(structure_with({254: 7}), 1) == "160x120, mask"     # REDUCEDIMAGE + PAGE + MASK
    assert r(structure_with({254: 4}), 1) == "160x120, mask"
    assert r(structure_with({254: 1}), 1) == ""                  # the marked thumbnail still is
    assert r(structure_with({254: 3}), 1) == ""                  # REDUCEDIMAGE + PAGE


@need_tools
@pytest.mark.parametrize("subfiletype", [5, 7])
def test_a_reduced_mask_page_is_refused_in_mode_8(tmp_path, monkeypatch, capsys, subfiletype):
    """dev11: `OK (Uncompressed -> ZIP) [thumb replaced]`, exit 0, the mask page gone (mode 8)."""
    folder = tmp_path / ROUTES["pct"]
    src = two_pages(folder, (120, 160), extratags=[(254, "I", 1, subfiletype, True)])
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 1, out
    assert REFUSED.format("160x120, mask") in out, out
    assert md5(src) == before and sorted(p.name for p in folder.iterdir()) == [NAME], out


# --- D-4: one BitsPerSample value for several samples ---------------------------------------------

def _layout(lines):
    return tw._parse_layout("\n".join(lines) + "\n", "x.tif")


def test_one_bits_per_sample_value_is_one_for_each_sample():
    assert _layout(["[IFD0] PhotometricInterpretation: 2", "[IFD0] SamplesPerPixel: 3",
                    "[IFD0] BitsPerSample: 16"]) == ["rgb/3/16,16,16/1/"]
    assert _layout(["[IFD0] PhotometricInterpretation: 2", "[IFD0] SamplesPerPixel: 4",
                    "[IFD0] BitsPerSample: 8", "[IFD0] ExtraSamples: 2"]) == ["rgb/4/8,8,8,8/1/2"]
    # what healthy files give is unchanged
    assert _layout(["[IFD0] PhotometricInterpretation: 2", "[IFD0] SamplesPerPixel: 3",
                    "[IFD0] BitsPerSample: 16 16 16"]) == ["rgb/3/16,16,16/1/"]
    assert _layout(["[IFD0] PhotometricInterpretation: 1", "[IFD0] BitsPerSample: 16"]) == \
        ["gray/1/16/1/"]
    assert _layout(["[IFD0] PhotometricInterpretation: 1"]) == ["gray/1/1/1/"]


def one_bits_value(folder: Path, name=NAME) -> Path:
    """d_bits_single_value.py's file: a 16-bit RGB TIFF whose BitsPerSample holds ONE value
    (count 1) for its 3 samples. Built under a plain name."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_bits_{os.getpid()}.tif"
    img = np.random.default_rng(2).integers(0, 65536, (200, 300, 3), dtype=np.uint16)
    tifffile.imwrite(str(plain), img, photometric="rgb", metadata=None)
    with tifffile.TiffFile(str(plain)) as t:
        ifd = t.pages[0].offset
    raw = bytearray(plain.read_bytes())
    for i in range(struct.unpack_from("<H", raw, ifd)[0]):
        e = ifd + 2 + 12 * i
        if struct.unpack_from("<H", raw, e)[0] == 258:
            struct.pack_into("<HHIHH", raw, e, 258, 3, 1, 16, 0)
    plain.write_bytes(bytes(raw))
    final = folder / name
    os.replace(plain, final)
    return final


@need_tools
@pytest.mark.parametrize("mode", [8, 9])
def test_a_file_with_one_bits_per_sample_value_is_compressed(tmp_path, monkeypatch, capsys, mode):
    """dev11: `ERROR (sample layout changed: rgb/3/16/1/ - output dropped, original untouched)`,
    exit 1, on every run of a healthy file."""
    folder = tmp_path / ROUTES["pct"]
    src = one_bits_value(folder)
    pixels = tifffile.imread(str(src))
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out
    assert compression(src) == "Adobe Deflate"
    assert np.array_equal(tifffile.imread(str(src)), pixels)
    if mode == 9:
        assert np.array_equal(tifffile.imread(str(folder / "OLD_TIFFs" / NAME)), pixels)


# --- D-2: a file with a float page is never rewritten ---------------------------------------------

def float_tiff(folder: Path, dtype="float32", byteorder="<", rgb=True, name=NAME,
               compression=None, page1_float_only=False) -> Path:
    """A floating-point TIFF in `folder` (tifffile; d_float_precision.py's kinds). `byteorder`
    "<" = II, ">" = MM. `compression` without a predictor (a --recompress-zip candidate). `page1_float_only`: page 0 is 8-bit, page 1 a float page. Built under a
    plain name."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_float_{os.getpid()}.tif"
    rng = np.random.default_rng(3)
    shape = (300, 400, 3) if rgb else (300, 400)
    arr = (rng.standard_normal(shape) * 1000).astype(dtype)
    kw = {"compression": compression, "predictor": False} if compression else {}
    with tifffile.TiffWriter(str(plain), byteorder=byteorder) as w:
        if page1_float_only:
            w.write(rng.integers(0, 256, shape, dtype=np.uint8),
                    photometric="rgb" if rgb else "minisblack", metadata=None, **kw)
        w.write(arr, photometric="rgb" if rgb else "minisblack", metadata=None, **kw)
    final = folder / name
    os.replace(plain, final)
    return final


@need_tools
@pytest.mark.parametrize("mode", [0, 1, 2, 8, 9])
@pytest.mark.parametrize("dtype, byteorder, rgb", [("float32", "<", True), ("float64", ">", False)],
                         ids=["f32-II-rgb", "f64-MM-gray"])
def test_a_float_tiff_is_never_rewritten(tmp_path, monkeypatch, capsys, mode, dtype, byteorder,
                                         rgb):
    """dev11: OK, the samples rounded (float32: some by one ulp; float64: every one) and, in
    modes 0/8/9, the original replaced -- its pixel gate called it identical."""
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder, dtype, byteorder, rgb)
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 0, out
    assert FLOAT_SKIP in out, out
    assert md5(src) == before
    assert tifs_under(folder) == [NAME], out


@need_tools
def test_a_float_page_after_an_integer_page_is_enough(tmp_path, monkeypatch, capsys):
    """Any page of SampleFormat 3: page 0 8-bit, page 1 float32 (Safe Mode off)."""
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder, page1_float_only=True)
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 9, "--no-safe-mode")
    assert rc == 0 and FLOAT_SKIP in out, out
    assert md5(src) == before and tifs_under(folder) == [NAME]


@need_tools
def test_a_float_tiff_is_not_rebuilt_with_a_thumbnail(tmp_path, monkeypatch, capsys):
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder)
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 0 and FLOAT_SKIP in out, out
    assert md5(src) == before and tifs_under(folder) == [NAME]


@need_tools
def test_a_float_zip_is_not_rewritten_to_add_a_thumbnail(tmp_path, monkeypatch, capsys):
    """--skip-compressed-with-thumb rewrites a compressed file that has no thumbnail page to add
    one: dev11 rewrote a float ZIP (Deflate, no predictor) that way, OK, the original replaced."""
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder, compression="zlib")
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail",
                       "--skip-compressed-with-thumb")
    assert rc == 0 and FLOAT_SKIP in out, out
    assert md5(src) == before and tifs_under(folder) == [NAME]


@need_tools
def test_recompress_zip_never_took_a_float_zip(tmp_path, monkeypatch, capsys):
    """A guard: tw.recompress_candidate takes SampleFormat 1 only (round 37) -- a float ZIP is
    the plain SKIP of a compressed file, as before."""
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder, compression="zlib")
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip")
    assert rc == 0 and f"SKIP (Adobe Deflate) | {NAME}" in out, out
    assert md5(src) == before and tifs_under(folder) == [NAME]


@need_tools
@pytest.mark.parametrize("lane", LANES)
def test_copy_exif_copies_the_exif_and_skips_the_zip_of_a_float_tiff(tmp_path, lane):
    """dev11: OK+ZIP, the float samples rounded in the TIFF the EXIF went into."""
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder)
    pixels = tifffile.imread(str(src))
    make_jpeg(folder / NAME.replace(".tif", ".jpg"), tmp_path / "plain")
    rc, out = run_backend(lane, COPY_EXIF, ["--input-dir", folder, "--compress-zip"], tmp_path)
    assert rc == 0, out[-3000:]
    assert (f"OK+SKIP-ZIP (floating-point samples: ImageMagick would round them) | {NAME}"
            in out), out[-3000:]
    assert "FUJIFILM" in exif(src, "-s", "-s", "-s", "-EXIF:Make")
    assert compression(src) == "Uncompressed"
    assert np.array_equal(tifffile.imread(str(src)), pixels)


@need_tools
def test_delete_old_tiffs_keeps_a_float_pair_an_earlier_version_wrote(tmp_path, monkeypatch,
                                                                      capsys):
    """The pair dev11's mode 9 wrote of a float32 file (made here with the float SKIP switched
    off): the original in OLD_TIFFs, a ZIP whose samples moved. dev11's purge called it
    IDENTICAL and deleted the only exact copy."""
    folder = tmp_path / ROUTES["pct"]
    src = float_tiff(folder)
    pixels = tifffile.imread(str(src))
    with monkeypatch.context() as m:
        m.setattr(tw, "layout_has_float", lambda pages: False, raising=False)
        rc, out = compress(folder, m, capsys, 9)
    assert rc == 0 and f"OK (Uncompressed -> ZIP) | {NAME}" in out, out
    backup = folder / "OLD_TIFFs" / NAME
    assert np.array_equal(tifffile.imread(str(backup)), pixels)
    assert not np.array_equal(tifffile.imread(str(src)), pixels), "the rewrite moved no sample"
    before = md5(backup)
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False, detail
    assert detail == ("FLOAT_SAMPLES (the pixel compare cannot prove floating-point values: "
                      "the backup is kept)"), detail
    purge(monkeypatch, folder)
    out = capsys.readouterr().out
    assert backup.is_file() and md5(backup) == before, out
    assert "FLOAT_SAMPLES" in out, out


def test_the_float_reading_with_and_without_tiffraw(tmp_path):
    """tiffraw answers for the purge; an exiftool layout answers the same in the backends."""
    folder = tmp_path / ROUTES["pct"]
    f = float_tiff(folder, "float64", ">", rgb=False)
    i = two_pages(tmp_path / ROUTES["plain"], (60, 80))
    assert tw.tiff_has_float_page(str(f)) is True
    assert tw.tiff_has_float_page(str(i)) is False
    assert tw.tiff_has_float_page(str(tmp_path / "missing.tif")) is None
    assert tw.layout_has_float(["gray/1/64/3/"]) and tw.layout_has_float(["rgb/3/8,8,8/1,1,3/"])
    assert not tw.layout_has_float(["rgb/3/16,16,16/1/", "gray/1/8/2/"])
