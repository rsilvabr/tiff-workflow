"""Audit round 54 (3.4.0-dev20): the padded conversion (16-bit padded -> 8-bit) refuses every file
it would change for real, and Delete OLD_TIFFs keeps the backup of one an earlier version changed.

Until 3.4.0-dev19 the last gate compared page 0 alone, with its alpha on (findings F1-F3 of the
padded design):
- F1: a colour under alpha 0 counts for nothing in ImageMagick's compare: real 16-bit colour there
  was rounded to 8 bits, the file landed as "pixel-identical", and the purge let its backup go;
- F2: a REDUCEDIMAGE page of 16 bits was rounded and nothing looked at it;
- F3: a signed 16-bit page came out as signed 8-bit, its values moved.

Now every page is compared, the colour with the alpha off and the alpha alone; a sample format the
compare cannot judge is refused before anything is written; and the purge asks the BACKUP's own
samples. The controls (files that ARE padded, in every layout) still convert, sample-exact, and
their backups still go. r1 and r2 of round 53 (a photo that cannot be opened is not "corrupted";
the path as it is written is measured too) come after them, and the fix passes (the checker's B1, B2 and
B3: gray with an alpha and one more sample, MinIsWhite with an extra sample, gray with an extra
sample stored one channel after the other; m1, m3) are at the end.

Real ImageMagick and exiftool. Every fixture is in `190815_Film_伊豆沼_夏 [FINAL] 50%`, named
`a [1] 50%off.tif`, with the file that name matches as a pattern next to it, built under a plain
name and renamed, and read back with tifffile."""

import hashlib
import os
import re
import shutil
import subprocess
import sys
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

from backends import COMPRESS, COPY_EXIF  # noqa: E402
from test_audit_round53 import (held, make_jpeg, run_backend, thumbnails, units,  # noqa: E402
                                unreadable)
from test_exiftool_stdin import exif_stdin  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
pytestmark = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"
NAME = "a [1] 50%off.tif"
TWIN = "a 1 50%off.tif"         # what ImageMagick opens for NAME when it reads it as a pattern
H, W = 96, 128


@pytest.fixture(autouse=True)
def plain_screen(monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)


def cfg():
    return SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def eight(samples, h=H, w=W, seed=54):
    """8-bit values (h, w, samples)."""
    return np.random.default_rng(seed + samples).integers(0, 256, (h, w, samples))


def stretched(values, dtype=np.uint16):
    """The values stretched to 16 bits (v*257), as tifffile wants a page."""
    a = (np.asarray(values) * 257).astype(np.uint16).view(dtype)
    return a if a.shape[2] > 1 else a[..., 0]


def transparent_band(values):
    """`values` with its 4th (or 2nd) sample 0 in rows 10 to 19."""
    values = np.array(values)
    values[10:20, :, 3 if values.shape[2] >= 4 else 1] = 0
    return values


RGB = {"photometric": "rgb"}
GRAY = {"photometric": "minisblack"}
PREVIEW = {"photometric": "rgb", "subfiletype": 1}


def extra(kind, *samples):
    return dict(kind, extrasamples=list(samples), planarconfig="contig")


def planar(kind):
    """The same page stored one channel after the other (PlanarConfiguration 2)."""
    return dict(kind, planarconfig="separate")


def write(folder: Path, *pages, name=NAME) -> Path:
    """`pages`: (array (h, w) or (h, w, samples), tifffile's arguments). The glob twin next to it is a small black picture."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / "_plain.tif"
    for target, content in ((name, pages), (TWIN, [(np.zeros((9, 9, 3), np.uint16), RGB)])):
        with tifffile.TiffWriter(str(plain)) as out:
            for i, (array, kw) in enumerate(content):
                if kw.get("planarconfig") == "separate":
                    array = np.moveaxis(array, -1, 0)
                # no Software on a later page: one with a tag of its own is kept for that already
                out.write(array, metadata=None, resolution=(300, 300), resolutionunit=2,
                          software=False if i else "SilverFast 8.8.0 r25", **kw)
        os.replace(plain, folder / target)
    return folder / name


def pages_of(path):
    """Each page as (h, w) or (h, w, samples), however it is stored."""
    with tifffile.TiffFile(str(path)) as t:
        return [np.moveaxis(a, 0, -1) if a.ndim == 3 and p.planarconfig == 2 else a
                for p, a in ((p, p.asarray()) for p in t.pages)]


def looks_padded(path):
    """What Diagnose asked until 3.4.0-dev21, of page 0 alone, its alpha on: the page against itself
    reduced to 8 bits and brought back. Since audit round 55b Diagnose reads the samples itself."""
    page = [*tw.magick_input(str(path), 0).arguments(), "-depth", "16"]
    r = subprocess.run(["magick", "-quiet", "(", *page, ")", "(", "+clone", "-depth", "8", "-depth",
                        "16", ")", "-metric", "RMSE", "-compare", "-format", "%[distortion]", "info:"],
                       capture_output=True, text=True, timeout=120)
    return r.stdout.strip() == "0"


def convert(src: Path):
    """The wizard's conversion of one file, landing included."""
    return ct._compress_padded_files([src], src.parent.parent / "temp folder", workers=1, cfg=cfg())


# --- the files that look padded and are not ---------------------------------------------------

def real_under_alpha0(folder):
    """F1: every visible pixel padded, real 16-bit colour under alpha 0 (design D1)."""
    a = stretched(transparent_band(eight(4)))
    a[10:20, :, :3] = np.random.default_rng(1).integers(0, 65536, (10, W, 3))
    return write(folder, (a, extra(RGB, "unassalpha")))


def real_gray_under_alpha0(folder):
    a = stretched(transparent_band(eight(2)))
    a[10:20, :, 0] += 1
    return write(folder, (a, extra(GRAY, "unassalpha")))


def real_preview(folder):
    """F2: page 0 padded, a REDUCEDIMAGE page of real 16 bits (design D2), no tag of its own."""
    preview = np.random.default_rng(2).integers(0, 65536, (12, 16, 3)).astype(np.uint16)
    return write(folder, (stretched(eight(3)), RGB), (preview, PREVIEW))


def signed(folder):
    """F3: signed 16-bit samples whose two bytes are equal (design D11)."""
    return write(folder, (stretched(eight(3), np.int16), RGB))


def signed_gray(folder):
    return write(folder, (stretched(eight(1), np.int16), GRAY))


CHANGED_FOR_REAL = {"V1 colour under alpha 0": (real_under_alpha0, "page 0 holds real 16-bit data"),
                    "V1 gray under alpha 0": (real_gray_under_alpha0, "page 0 holds real 16-bit data"),
                    "V2 preview page": (real_preview, "page 1 holds real 16-bit data"),
                    "V6 signed RGB": (signed, "page 0 holds signed-integer samples"),
                    "V6 signed gray": (signed_gray, "page 0 holds signed-integer samples")}


@pytest.mark.parametrize("case", CHANGED_FOR_REAL)
def test_a_file_it_would_change_is_not_converted(tmp_path, case, capsys):
    """dev19: `OK`, the 8-bit file in the photo's place, "pixel-identical" in its History."""
    make, why = CHANGED_FOR_REAL[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    assert looks_padded(src), "the fixture must look padded"
    done = convert(src)
    out = capsys.readouterr().out
    assert done == {"converted": 0, "failed": []}, out
    assert md5(src) == before, "the original was replaced"
    assert sorted(p.name for p in src.parent.iterdir()) == sorted([NAME, TWIN]), "something is left"
    (line,) = [ln for ln in out.splitlines() if "SKIPPED" in ln]
    assert why in line and "original preserved" in line, line


@pytest.mark.parametrize("make", [signed, signed_gray])
def test_a_signed_page_is_refused_before_anything_is_written(tmp_path, make, monkeypatch):
    src = make(tmp_path / FOLDER)
    ran = []
    real = ct._run_captured

    def run(cmd, *a, **k):
        ran.append([str(c) for c in cmd])
        return real(cmd, *a, **k)
    monkeypatch.setattr(ct, "_run_captured", run)
    staging = tmp_path / "st"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert (r.status, r.error) == ("samples_not_judged", "page 0 holds signed-integer samples"), r
    assert not [c for c in ran if "-compress" in c] and list(staging.iterdir()) == []


def _ycbcr(folder):
    return write(folder, (stretched(eight(3)), {"photometric": "ycbcr"}))


def _premultiplied(folder):
    return write(folder, (stretched(transparent_band(eight(4))), extra(RGB, "assocalpha")))


NOT_JUDGED = {
    "float16": (lambda f: write(f, ((eight(3) / 255).astype(np.float16), RGB)), "float_refused", ""),
    "8-bit": (lambda f: write(f, (eight(3).astype(np.uint8), RGB)), "not_16bit", ""),
    "1-bit": (lambda f: write(f, (eight(1)[..., 0] > 127, GRAY)), "samples_not_judged",
              "page 0 holds 1-bit samples"),
    "uint32": (lambda f: write(f, ((eight(3) * 16843009).astype(np.uint32), RGB)),
               "samples_not_judged", "page 0 holds 32-bit samples"),
    "YCbCr": (_ycbcr, "samples_not_judged", "page 0 holds 16-bit YCbCr samples"),
    "Lab": (lambda f: write(f, (stretched(eight(3)), {"photometric": "cielab"})),
            "samples_not_judged", "page 0 holds 16-bit CIELab samples"),
    "premultiplied": (_premultiplied, "samples_not_judged", "that is not opaque"),
}


@pytest.mark.parametrize("case", NOT_JUDGED)
def test_the_conversion_refuses_what_the_compare_cannot_judge(tmp_path, case, capsys):
    """D11 on the conversion's side: an old verdict may name such a file. dev19 "converted" the
    8-bit, the 1-bit and the uint32 one (its samples lost 24 bits), status ok."""
    make, status, why = NOT_JUDGED[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    staging = tmp_path / "st"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == status and why in (r.error or ""), r
    assert convert(src) == {"converted": 0, "failed": []} and md5(src) == before
    assert "SKIPPED" in capsys.readouterr().out


# --- the gate itself: the write altered on one page, or under alpha 0 only (V4, V5) ------------

def _write_from(monkeypatch, src, altered):
    """The conversion's magick reads `altered` in place of `src`: the output is whole, with every
    tag of the photo, and holds other pixels. Returns the list of writes."""
    real, writes = ct._run_captured, []

    def run(cmd, *a, **k):
        cmd = list(cmd)
        if "-compress" in [str(c) for c in cmd]:
            writes.append(cmd)
            cmd = [str(altered) if str(c) == str(src) else c for c in cmd]
            assert str(altered) in [str(c) for c in cmd], "the stand-in altered nothing"
        return real(cmd, *a, **k)
    monkeypatch.setattr(ct, "_run_captured", run)
    return writes


@pytest.mark.parametrize("page", [0, 1, 2])
def test_the_pixel_gate_sees_every_page(tmp_path, page, monkeypatch, capsys):
    """V4: one sample of one page written one 8-bit step off."""
    values = [eight(3), eight(3, 12, 16, seed=7), eight(3, 6, 8, seed=9)]
    kinds = [RGB, PREVIEW, PREVIEW]
    src = write(tmp_path / FOLDER, *[(stretched(v), k) for v, k in zip(values, kinds)])
    values[page] = values[page].copy()
    values[page][3, 4, 1] ^= 1
    altered = write(tmp_path / "altered", *[(stretched(v), k) for v, k in zip(values, kinds)],
                    name="b.tif")
    writes = _write_from(monkeypatch, src, altered)
    before = md5(src)
    done = convert(src)
    out = capsys.readouterr().out
    assert len(writes) == 1 and done["converted"] == 0 and md5(src) == before, out
    assert f"not pixel-identical (page {page})" in out, out


@pytest.mark.parametrize("channel", [0, 1, 2, 3])
def test_the_pixel_gate_sees_under_alpha_0(tmp_path, channel, monkeypatch, capsys):
    """V5: one sample under alpha 0 written one 8-bit step off (channel 3: the alpha itself)."""
    values = transparent_band(eight(4))
    kind = extra(RGB, "unassalpha")
    src = write(tmp_path / FOLDER, (stretched(values), kind))
    values[15, 7, channel] ^= 1
    altered = write(tmp_path / "altered", (stretched(values), kind), name="b.tif")
    writes = _write_from(monkeypatch, src, altered)
    before = md5(src)
    done = convert(src)
    out = capsys.readouterr().out
    assert len(writes) == 1 and done["converted"] == 0 and md5(src) == before, out
    assert "not pixel-identical (page 0)" in out, out


def test_the_pixel_gate_sees_a_cut_of_a_flat_border(tmp_path):
    """ImageMagick's compare repeats the edge of the smaller picture: a page cut inside a flat
    border is figure 0, exit 0. The sizes are read from the images compared."""
    a = np.zeros((40, 60, 3), np.uint16)
    a[2:20, 2:50] = 257 * 9
    src = write(tmp_path / FOLDER, (a, RGB))
    new = write(tmp_path / "cut", ((a[:30] // 257).astype(np.uint8), RGB), name="b.tif")
    layout = ct._tiff_sample_layout(src)
    assert ct._padded_pixels_status(src, new, layout) == ("pixel_mismatch", "page 0")
    whole = write(tmp_path / "whole", ((a // 257).astype(np.uint8), RGB), name="b.tif")
    assert ct._padded_pixels_status(src, whole, layout) is None


@pytest.mark.parametrize("answer", [
    SimpleNamespace(returncode=1, stdout="128 96\n128 96\n0\n", stderr=""),
    SimpleNamespace(returncode=0, stdout="128 96\n0\n", stderr=""),
    SimpleNamespace(returncode=0, stdout="128 96\n128 96\n", stderr=""),
    SimpleNamespace(returncode=0, stdout="128 96\n128 96\nnan\n", stderr=""),
    SimpleNamespace(returncode=0, stdout="128 96\n128 96\n-1.#IND\n", stderr=""),
    SimpleNamespace(returncode=0, stdout="", stderr="0 (0)"),
    subprocess.TimeoutExpired("magick", 1), FileNotFoundError("magick")])
def test_a_compare_that_does_not_answer_is_a_failure(monkeypatch, answer):
    """`-compare` exits 0 also when the images differ: only two equal sizes and a 0 pass."""
    def run(cmd, *a, **k):
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(ct, "_run_captured", run)
    layout = [{"cls": "rgb", "spp": 3, "alpha": (), "bits": "16 16 16", "fmt": "1"}]
    assert ct._padded_pixels_status(Path("x.tif"), Path("y.tif"), layout) == (
        "pixel_compare_failed", "page 0")
    assert ct._padded_pixels_status(Path("x.tif"), Path("y.tif"), []) == (
        "pixel_compare_failed", "no page")


LAYOUTS = {"gray": (1, GRAY), "gray + alpha": (2, extra(GRAY, "unassalpha")),
           "gray + IR": (2, extra(GRAY, "unspecified")), "RGB": (3, RGB),
           "RGB + alpha": (4, extra(RGB, "unassalpha")), "RGB + IR": (4, extra(RGB, "unspecified")),
           "RGB + alpha + IR": (5, extra(RGB, "unassalpha", "unspecified")),
           "gray + alpha + IR": (3, extra(GRAY, "unassalpha", "unspecified")),
           "gray + two channels": (3, extra(GRAY, "unspecified", "unspecified")),
           "CMYK": (4, {"photometric": "separated", "planarconfig": "contig"}),
           "CMYK + alpha": (5, extra({"photometric": "separated"}, "unassalpha")),
           "CMYK + alpha + IR": (6, extra({"photometric": "separated"}, "unassalpha",
                                          "unspecified")),
           "planar RGB": (3, planar(RGB)),
           "planar RGB + alpha": (4, planar(extra(RGB, "unassalpha"))),
           "planar RGB + alpha + IR": (5, planar(extra(RGB, "unassalpha", "unspecified"))),
           "planar CMYK": (4, planar({"photometric": "separated"})),
           "planar CMYK + alpha": (5, planar(extra({"photometric": "separated"}, "unassalpha")))}


@pytest.mark.parametrize("kind", LAYOUTS)
def test_every_sample_counts_in_both_compares(tmp_path, kind):
    """Every channel, one sample moved by 1 of 65535, in rows 10 to 19 (the alpha of gray and RGB
    is 0 there) and elsewhere: the gate of the conversion (against an 8-bit copy) and the proof of the purge (the page
    alone) both say so; the page as it was passes both."""
    samples, kw = LAYOUTS[kind]
    values = transparent_band(eight(samples)) if samples > 1 else eight(samples)
    copy = values.astype(np.uint8)
    new = write(tmp_path / "copy", (copy if samples > 1 else copy[..., 0], kw), name="b.tif")
    whole = write(tmp_path / FOLDER, (stretched(values), kw))
    layout = ct._tiff_sample_layout(whole)
    assert ct._unproven_page(whole, layout) == ""
    twice = ct._page_is_compared_twice(layout[0])
    assert ct._padded_pixels_status(whole, new, layout) is None
    assert ct._page_is_padded(whole, 0, twice, 60) is True
    for channel in range(samples):
        for row in (15, 30):
            a = stretched(values).copy().reshape(H, W, samples)
            a[row, 7, channel] += 1 if a[row, 7, channel] < 65535 else -1
            moved = write(tmp_path / FOLDER, (a if samples > 1 else a[..., 0], kw))
            assert ct._padded_pixels_status(moved, new, layout) == ("pixel_mismatch", "page 0"), (
                channel, row)
            assert ct._page_is_padded(moved, 0, twice, 60) is False, (channel, row)


# --- the files that ARE padded: converted, sample-exact, and their backups go ------------------

def _thumb8(folder):
    return write(folder, (stretched(eight(3)), RGB), (eight(3, 12, 16).astype(np.uint8), PREVIEW))


def _opaque_premultiplied(folder):
    values = eight(4)
    values[..., 3] = 255
    return write(folder, (stretched(values), extra(RGB, "assocalpha")))


PADDED = {kind: (lambda f, n=n, kw=kw: write(
    f, (stretched(transparent_band(eight(n)) if n > 1 else eight(n)), kw)))
    for kind, (n, kw) in LAYOUTS.items()}
PADDED["RGB + 8-bit thumbnail page"] = _thumb8
PADDED["RGB + padded 16-bit preview"] = lambda f: write(
    f, (stretched(eight(3)), RGB), (stretched(eight(3, 12, 16)), PREVIEW))
PADDED["RGB + opaque premultiplied alpha"] = _opaque_premultiplied


def exact(old, new):
    """`new` (8 bits) holds every sample of `old` (v*257, or 8 bits already)."""
    a, b = pages_of(old), pages_of(new)
    return len(a) == len(b) and all(
        x.shape == y.shape and y.dtype == np.uint8
        and np.array_equal(x, y.astype(np.uint16) * 257 if x.dtype == np.uint16 else y)
        for x, y in zip(a, b))


def as_old_tiffs(src: Path) -> Path:
    """The original the conversion kept in OLD_PADDED moved to OLD_TIFFs, the folder the wizard's
    Delete and Restore judge (where it is when compress mode 0/9 ran before the conversion)."""
    backup = src.parent / "OLD_TIFFs" / src.name
    backup.parent.mkdir()
    os.replace(src.parent / "OLD_PADDED" / src.name, backup)
    return backup


def purge(monkeypatch, folder):
    monkeypatch.setattr(ct, "step_folder", lambda c, prompt: folder)
    monkeypatch.setattr(ct, "_purge_confirm", lambda: True)
    c = SimpleNamespace(config=ct.ToolConfig())
    c.config.last_workers = 2
    return ct.run_purge_old_tiffs(c)


@pytest.mark.parametrize("kind", PADDED)
def test_a_padded_file_is_still_converted_and_its_backup_goes(tmp_path, kind, monkeypatch, capsys):
    """The controls: dev19 does all of this too."""
    src = PADDED[kind](tmp_path / FOLDER)
    before = md5(src)
    assert convert(src) == {"converted": 1, "failed": []}, capsys.readouterr().out
    backup = as_old_tiffs(src)
    assert md5(backup) == before and exact(backup, src)
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is True and detail.endswith("padded 16 -> 8-bit)"), detail
    assert purge(monkeypatch, src.parent) is True
    assert not backup.exists() and src.is_file(), capsys.readouterr().out


# --- Delete OLD_TIFFs and Restore on what an earlier version converted (V12) -------------------

def without_this_round(m):
    """The conversion as dev19 had it: no gate of this round, nor the proof before the write and the
    second witness of audit round 56."""
    m.setattr(ct, "_padded_pixels_status", lambda *a: None)
    m.setattr(ct, "_unproven_page", lambda *a: "", raising=False)
    m.setattr(ct, "_prove_padded", lambda p: (ct._tiff_sample_layout(p), None), raising=False)
    m.setattr(ct, "_second_witness", lambda *a: (None, ""), raising=False)


def converted_by_dev19(src: Path, monkeypatch) -> Path:
    """The pair 3.4.0-dev19 left: the conversion with the refusals of this round taken out (the
    same write, the same tags), the original then in OLD_TIFFs. Returns the backup."""
    with monkeypatch.context() as m:
        without_this_round(m)
        assert convert(src)["converted"] == 1
    return as_old_tiffs(src)


LOST = {"V1 colour under alpha 0": (real_under_alpha0, 0),
        "V1 gray under alpha 0": (real_gray_under_alpha0, 0),
        "V2 preview page": (real_preview, 1)}


@pytest.mark.parametrize("case", LOST)
def test_the_backup_of_a_wrong_conversion_is_kept(tmp_path, case, monkeypatch, capsys):
    """dev19: `IDENTICAL (..., padded 16 -> 8-bit)`, and the only full copy was deleted."""
    make, page = LOST[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    backup = converted_by_dev19(src, monkeypatch)
    assert not exact(backup, src), "the fixture must have lost something"
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and detail.startswith(
        f"REAL_16BIT (page {page} of this backup holds real 16-bit data, and the 8-bit copy only "
        f"a rounding of it"), detail
    capsys.readouterr()
    assert purge(monkeypatch, src.parent) is False
    out = capsys.readouterr().out
    assert md5(backup) == before, out
    assert "keep the backup (docs/known_issues.md)" in out, out
    assert "1 backup(s) hold real 16-bit data" in out and "the only full copy" in out, out
    assert "lost metadata" not in out and "edited after it was written" not in out, out


@pytest.mark.parametrize("make", [signed, signed_gray])
def test_the_backup_of_a_signed_conversion_is_kept(tmp_path, make, monkeypatch, capsys):
    """F3: nothing here can judge signed samples, so nothing here may delete the backup."""
    src = make(tmp_path / FOLDER)
    before = md5(src)
    backup = converted_by_dev19(src, monkeypatch)
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and detail.startswith(
        "COPY_IN_8_BITS (page 0 holds signed-integer samples: nothing here can prove"), detail
    assert purge(monkeypatch, src.parent) is False
    out = capsys.readouterr().out
    assert md5(backup) == before and "the copy has 8 bits: the backup is kept" in out, out


def restore_all(folder, monkeypatch):
    """The wizard's Restore OLD_TIFFs, Overwrite = yes."""
    monkeypatch.setattr(ct, "step_folder", lambda c, prompt="": folder)
    monkeypatch.setattr(ct, "_ask_yes_no", lambda q, d=False, *a, **k: "elete" not in q)
    return ct.run_undo_old_tiffs(cfg())


@pytest.mark.parametrize("case", LOST)
def test_restore_puts_the_original_back_over_a_wrong_conversion(tmp_path, case, monkeypatch,
                                                                capsys):
    """The remedy of docs/known_issues.md: such a copy is the backup minus something, like one
    that lost a tag, so Overwrite replaces it (a plain refusal would have kept the bad copy)."""
    src = LOST[case][0](tmp_path / FOLDER)
    before = md5(src)
    converted_by_dev19(src, monkeypatch)
    restore_all(src.parent, monkeypatch)
    out = capsys.readouterr().out
    assert "OVERWRITE (its copy had lost 16-bit data): " + NAME in out, out
    assert md5(src) == before


@pytest.mark.parametrize("real", [False, True])
def test_a_copy_edited_under_alpha_0_is_kept_by_both(tmp_path, real, monkeypatch, capsys):
    """A copy that is not the backup reduced to 8 bits was edited: neither Delete nor Restore may
    choose -- also when it lost 16-bit data as well."""
    src = (real_under_alpha0 if real else PADDED["RGB + alpha"])(tmp_path / FOLDER)
    if real:
        backup = converted_by_dev19(src, monkeypatch)
    else:
        assert convert(src)["converted"] == 1
        backup = as_old_tiffs(src)
    values = pages_of(src)[0].copy()
    values[15, 7, 0] ^= 64
    with tifffile.TiffFile(str(src)) as t:          # same tags: only the strip's bytes change
        page = t.pages[0]
        offsets, counts, rows = page.dataoffsets, page.databytecounts, page.rowsperstrip
        assert page.compression.value in (8, 32946)
        predictor = page.predictor
    strip = 15 // rows
    block = values[strip * rows:(strip + 1) * rows]
    if predictor == 2:
        wide = block.astype(np.int16)
        wide[:, 1:] -= block[:, :-1].astype(np.int16)
        block = wide.astype(np.uint8)
    data = zlib.compress(block.tobytes(), 9)
    with open(src, "r+b") as f:
        assert len(data) <= counts[strip], "the edited strip must fit where it was"
        f.seek(offsets[strip])
        f.write(data + b"\0" * (counts[strip] - len(data)))
    assert np.array_equal(pages_of(src)[0], values)
    edited = md5(src)
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and detail.startswith("REAL_16BIT (" if real else "COPY_IN_8_BITS ("), detail
    sentences = [str(s) for s in detail.differences]
    assert "page 0 of the copy is not this backup reduced to 8 bits (edited?)" in sentences, detail
    assert any("real 16-bit data" in s for s in sentences) is real, sentences
    assert purge(monkeypatch, src.parent) is False and backup.is_file()
    capsys.readouterr()
    restore_all(src.parent, monkeypatch)
    assert md5(src) == edited and "KEPT (" in capsys.readouterr().out


def test_a_proof_that_cannot_run_keeps_the_backup(tmp_path, monkeypatch):
    src = PADDED["RGB"](tmp_path / FOLDER)
    assert convert(src)["converted"] == 1
    backup = as_old_tiffs(src)
    with monkeypatch.context() as m:
        m.setattr(ct, "_compare_samples", lambda *a: None, raising=False)
        match, detail = ct._compare_tiff_metadata(backup, src)
        assert match is False and "page 0 could not be checked" in detail, detail

    def boom(*a):
        raise OSError("no magick")
    monkeypatch.setattr(ct, "_compare_samples", boom, raising=False)
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and "the samples could not be checked (no magick)" in detail, detail


# --- docs/known_issues.md: the filter, on real files -------------------------------------------

def test_the_known_issues_filter_finds_what_earlier_versions_converted(tmp_path, monkeypatch):
    """Listed: the kinds dev19 changed -- an alpha next to another extra sample too, which exiftool
    prints as `Unknown (2 0)` (the checker's m1) -- and an 8-bit thumbnail page (it cannot tell that
    one is fine). Not listed: an ordinary padded file dev19 converted, one with an infrared channel,
    and the same kinds converted by this version."""
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    entry = text[text.index('### A 16-bit TIFF taken for "padded"'):]
    cond = re.search(r'exiftool -r -ext tif -ext tiff -if "([^"]+)" -p', entry).group(1)
    folder = tmp_path / FOLDER
    made = {}
    kinds = {"alpha": real_under_alpha0, "preview": real_preview, "signed": signed,
             "thumb": _thumb8, "rgb": PADDED["RGB"], "ir": PADDED["RGB + IR"],
             "alpha and ir": real_under_alpha0_with_ir, "gray alpha and ir": gray_alpha_ir_real,
             "white and alpha": white_alpha, "white and ir": white_ir, "white": white_plain,
             "planar alpha": planar_gray(GRAY, "unassalpha", real=True),
             "planar ir": planar_gray(GRAY, "unspecified")}
    for version, labels in (("3.4.0-dev19", list(kinds)), ("3.3.0", ["alpha", "alpha and ir", "planar ir"]),
                            ("3.4.0-dev20", ["alpha", "thumb", "white and ir"])):
        for label in labels:
            make = kinds[label]
            src = make(tmp_path / "one" / FOLDER)
            with monkeypatch.context() as m:
                m.setattr(tw, "TOOLKIT_VERSION", version)
                without_this_round(m)
                assert convert(src)["converted"] == 1
            folder.mkdir(exist_ok=True)
            made[f"{label} {version}.tif"] = version != "3.4.0-dev20" and label not in (
                "rgb", "ir", "white")
            os.replace(src, folder / f"{label} {version}.tif")
            shutil.rmtree(src.parent)
    data = "\n".join(["-charset", "filename=utf8", "-r", "-ext", "tif", "-ext", "tiff",
                      "-if", cond, "-p", "$FileName", str(folder)]) + "\n"
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"), capture_output=True,
                       timeout=120)
    listed = sorted(r.stdout.decode("utf-8").splitlines())
    assert listed == sorted(n for n, want in made.items() if want), (listed, r.stderr)


# --- r1: a photo that cannot be opened is not "possibly corrupted"; r2: the path as written ------

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows' limits and ACLs")
TOO_LONG = "its path is too long (260 characters, Windows allows 259)"
DENIED = "you have no permission to read it, or another program holds it open"
#: what stops the photo, and whether its name has [ ] (then the twin beside it is what ImageMagick
#: would open)
STOPPED = [("emoji", "[1].tif", TOO_LONG), ("emoji", "b.tif", TOO_LONG),
           ("denied", "[1].tif", DENIED), ("denied", "b.tif", DENIED)]


def stopped(tmp_path, how, end, **kw):
    return unreadable(tmp_path, how, end, "1.tif", **kw)


@windows_only
@pytest.mark.parametrize("how,end,why", STOPPED)
@pytest.mark.parametrize("command", ["compress", "copy-exif"])
def test_a_photo_that_cannot_be_opened_is_not_called_corrupted(tmp_path, command, how, end, why):
    """dev19: `ERROR (magick page count failed) | <photo> | possibly corrupted`, a reason to delete
    a good photo; compress, denied: `cannot detect compression` and nothing else."""
    folder, name, _twin, want, _other, give_back = stopped(tmp_path, how, end)
    script, args = (COMPRESS, ["--mode", "2", "--output-dir", tmp_path / "out 夏"])
    if command == "copy-exif":
        script, args = COPY_EXIF, []
        jpg = make_jpeg(tmp_path / "one.jpg", tmp_path / "plain")
        os.replace(jpg, tw.long_path(str(folder / (Path(name).stem + ".jpg"))))
    try:
        rc, out = run_backend("parallel", script, ["--input-dir", folder, *args], tmp_path)
    finally:
        give_back()
    (line,) = [ln for ln in out.splitlines() if "ERROR (" in ln and name in ln]
    assert rc == 1 and line.endswith(why) and "corrupt" not in out, out
    assert np.array_equal(held(folder / name), want)


@windows_only
@pytest.mark.parametrize("how,end,why", STOPPED)
def test_thumbnails_and_the_wizard_say_why_a_photo_cannot_be_opened(tmp_path, how, end, why,
                                                                    monkeypatch, capsys):
    folder, name, _twin, _want, _other, give_back = stopped(tmp_path, how, end)
    photo = folder / name
    good = write(tmp_path / "good", (stretched(eight(3)), RGB), name="b.tif")
    (tmp_path / "st").mkdir()
    try:
        _rc, out = thumbnails(folder, monkeypatch, capsys, "--output-dir", str(tmp_path / "out"))
        assert why in next(ln for ln in out.splitlines() if "ERROR (" in ln), out
        assert tw.open_problem(photo) == why
        r = ct._process_single_padded(photo, tmp_path / "st")
        assert why in ct._padded_outcome(r.status, r.error)[0], r
        assert ct._compare_tiff_metadata(photo, good)[1].endswith(f"the backup cannot be opened, {why}")
        assert ct._compare_tiff_metadata(good, photo)[1].endswith(f"the copy cannot be opened, {why}")
        if how == "denied":     # a long path with [ ] in it is read through the wizard's alias
            result = ct._diagnose_file(photo)
            assert (result.status, result.detail) == ("error", f"cannot be opened: {why}")
    finally:
        give_back()


@windows_only
def test_remove_says_why_it_keeps_a_photo_it_cannot_open(tmp_path, monkeypatch, capsys):
    folder, name, _twin, _want, _other, give_back = stopped(tmp_path, "denied", "b_thumb.tif")
    try:
        _rc, out = thumbnails(folder, monkeypatch, capsys, "--remove")
    finally:
        give_back()
    assert f"size unreadable: {DENIED} - kept) | {name}" in out, out


def test_a_file_that_opens_and_is_no_tiff_is_still_called_corrupted(tmp_path):
    """The control: the sentence stays where it is true."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    (folder / NAME).write_bytes(b"II*\0junk" * 40)
    pc = tw.tiff_page_count(str(folder / NAME))
    line = tw.page_count_error_line(pc, NAME, str(folder / NAME))
    assert line == f"ERROR (magick page count failed) | {NAME} | possibly corrupted"
    (folder / NAME).unlink()
    assert tw.page_count_error_line(pc, NAME, str(folder / NAME)).endswith("it is not there any more")


@windows_only
def test_the_path_as_it_is_written_is_measured_too(tmp_path):
    """r2: `...\\x\\..\\a [1] 50%off.tif` of 260 to 262 units names a file whose cleaned path is short:
    dev19 let ImageMagick try, and it opened the twin."""
    src = write(tmp_path / FOLDER, (stretched(eight(3)), RGB), (eight(3, 12, 16).astype(np.uint8),
                                                               PREVIEW))
    assert tw.tiff_page_count(str(src)).count == 2 and tw.tiff_page_count(
        str(src.parent / TWIN)).count == 1
    for length in (259, 260, 261, 262):
        fill = length - units(src.parent) - units(NAME) - len("\\\\..\\")
        parts = []
        while fill > 100:
            parts, fill = [*parts, "x" * 50, ".."], fill - 54
        written = os.path.join(str(src.parent), *parts, "x" * fill, "..", NAME)
        assert units(written) == length and os.path.abspath(written) == str(src)
        pc = tw.tiff_page_count(written)
        if length == 259:
            assert (pc.ok, pc.count) == (True, 2), pc
            continue
        assert not pc.ok, f"{length} units: {pc.count} page(s), the twin's"
        with pytest.raises(tw.ToolError, match="too long"):
            tw.magick_run([tw.magick_input(written, 0), "info:"])
        assert ct._tiff_page_count(Path(written)) is None


# --- the fix pass: the checker's B1, gray with an alpha and one more sample --------------------

GRAY_A_X = extra(GRAY, "unassalpha", "unspecified")


def gray_alpha_ir(alpha):
    """Gray + alpha + one more sample, everything padded but the alpha, which `alpha` writes."""
    def make(folder):
        a = stretched(eight(3)).copy()
        alpha(a)
        return write(folder, (a, GRAY_A_X))
    return make


def _smooth(a):
    a[..., 1] = np.linspace(0, 65535, W).astype(np.uint16)


def _random(a):
    a[..., 1] = np.random.default_rng(5).integers(0, 65536, (H, W))


def _one_moved(a):
    a[15, 7, 1] += 1 if a[15, 7, 1] < 65535 else -1


gray_alpha_ir_real = gray_alpha_ir(_smooth)
REAL_ALPHA = {"smooth": _smooth, "random": _random, "one sample moved by 1": _one_moved}


def real_under_alpha0_with_ir(folder):
    a = stretched(transparent_band(eight(5)))
    a[10:20, :, :3] = np.random.default_rng(1).integers(0, 65536, (10, W, 3))
    return write(folder, (a, extra(RGB, "unassalpha", "unspecified")))


@pytest.mark.parametrize("case", REAL_ALPHA)
def test_a_real_alpha_of_gray_with_two_extra_samples_is_not_converted(tmp_path, case, capsys):
    """B1. 3 samples were taken for RGB, and the alpha was not compared: up to 59,400 of 60,000
    alpha samples rounded, `pixel-identical` in the History (d45cd0c; dev19 refused them)."""
    src = gray_alpha_ir(REAL_ALPHA[case])(tmp_path / FOLDER)
    before = md5(src)
    done = convert(src)
    out = capsys.readouterr().out
    assert done == {"converted": 0, "failed": []} and md5(src) == before, out
    assert "page 0 holds real 16-bit data" in out, out
    assert sorted(p.name for p in src.parent.iterdir()) == sorted([NAME, TWIN]), "something is left"


@pytest.mark.parametrize("case", REAL_ALPHA)
def test_the_backup_of_such_a_conversion_is_kept(tmp_path, case, monkeypatch):
    """The proof of Delete OLD_TIFFs and of Restore asks the same question. (The older pixel
    compare of the purge sees this alpha too, so the pair never reached the proof.)"""
    src = gray_alpha_ir(REAL_ALPHA[case])(tmp_path / FOLDER)
    before = md5(src)
    backup = converted_by_dev19(src, monkeypatch)
    problems = ct._padded_copy_problems(backup, src, ct._tiff_sample_layout(backup), [(0, 0)])
    assert problems and isinstance(problems[0], ct._SampleLoss), problems
    assert ct._compare_tiff_metadata(backup, src)[0] is False
    assert purge(monkeypatch, src.parent) is False and md5(backup) == before


@pytest.mark.parametrize("cls,colours", [("gray", 1), ("rgb", 3), ("5", 4)])
def test_a_page_is_compared_twice_by_samples_against_colours(cls, colours):
    for spp in range(1, 9):
        page = {"cls": cls, "spp": spp, "alpha": (), "bits": "16", "fmt": "1"}
        assert ct._page_is_compared_twice(page) is (spp != colours), page


# --- the fix pass: B2, MinIsWhite with an extra sample comes out as a negative -----------------

WHITE = {"photometric": "miniswhite"}


def white_page(*samples, dtype=np.uint16):
    """A padded MinIsWhite page: gray, and one channel per name in `samples`."""
    values = eight(1 + len(samples))
    a = stretched(values) if dtype == np.uint16 else values.astype(np.uint8)
    return a, (extra(WHITE, *samples) if samples else WHITE)


def white_alpha(folder):
    return write(folder, white_page("unassalpha"))


def white_ir(folder):
    return write(folder, white_page("unspecified"))


def white_plain(folder):
    return write(folder, white_page())


def white_alpha_preview(folder):
    """Page 0 padded RGB; an 8-bit MinIsWhite preview page with an alpha behind it."""
    a = eight(2, 12, 16).astype(np.uint8)
    return write(folder, (stretched(eight(3)), RGB),
                 (a, dict(extra(WHITE, "unassalpha"), subfiletype=1)))


NEGATIVE = {"alpha": (white_alpha, 0), "infrared": (white_ir, 0),
            "alpha and infrared": (lambda f: write(f, white_page("unassalpha", "unspecified")), 0),
            "8-bit preview page": (white_alpha_preview, 1)}


def photometric(path, page):
    with tifffile.TiffFile(str(path)) as t:
        return t.pages[page].photometric.name


@pytest.mark.parametrize("case", NEGATIVE)
def test_min_is_white_with_an_extra_sample_is_not_converted(tmp_path, case, capsys):
    """B2. Diagnose offers it (it is padded); it was converted, and the picture was a negative."""
    make, page = NEGATIVE[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    assert looks_padded(src), "the fixture must look padded"
    staging = tmp_path / "st"
    staging.mkdir()
    # since audit round 56 a real photo is refused for that, before the question how it is written
    status = "real_16bit" if "real 16-bit" in str(case) else "samples_not_judged"
    assert ct._process_single_padded(src, staging).status == status
    assert list(staging.iterdir()) == []
    assert convert(src) == {"converted": 0, "failed": []} and md5(src) == before
    (line,) = [ln for ln in capsys.readouterr().out.splitlines() if "SKIPPED" in ln]
    assert line.strip() == (
        f"SKIPPED: page {page} is gray with 0 = white (MinIsWhite) and an alpha or another extra "
        f"channel, which ImageMagick writes as a negative -- original preserved"), line


@pytest.mark.parametrize("case", NEGATIVE)
def test_the_backup_of_a_negative_is_kept(tmp_path, case, monkeypatch, capsys):
    """The pair an older version left: the numbers are all there, their meaning is turned around,
    and ImageMagick reads both alike. d45cd0c deleted the backup. Restore keeps both too."""
    make, page = NEGATIVE[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    backup = converted_by_dev19(src, monkeypatch)
    assert exact(backup, src) and (photometric(backup, page), photometric(src, page)) == (
        "MINISWHITE", "MINISBLACK"), "the fixture must be a negative"
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and f"page {page} is gray with 0 = white" in detail, detail
    assert purge(monkeypatch, src.parent) is False
    out = capsys.readouterr().out
    assert md5(backup) == before, out
    assert "writes as a negative: compare the two pictures" in out, out
    copy = md5(src)
    restore_all(src.parent, monkeypatch)
    out = capsys.readouterr().out
    assert md5(src) == copy and md5(backup) == before and "KEPT (" in out, out


def test_min_is_white_alone_is_still_converted_and_its_backup_goes(tmp_path, monkeypatch, capsys):
    """The control: with one sample ImageMagick turns the values around with the tag."""
    src = white_plain(tmp_path / FOLDER)
    assert convert(src) == {"converted": 1, "failed": []}, capsys.readouterr().out
    backup = as_old_tiffs(src)
    assert photometric(src, 0) == "MINISBLACK"
    assert np.array_equal(pages_of(backup)[0], (255 - pages_of(src)[0]).astype(np.uint16) * 257)
    assert purge(monkeypatch, src.parent) is True and not backup.exists()


# --- the second fix pass: B3, gray with an extra sample stored one channel after the other ------

def planar_gray(kind, *samples, real=False):
    """A gray page of 16 bits and one channel per name in `samples`, planar. `real`: the gray is
    a real 16-bit photo and the extra channel an ordinary opaque alpha."""
    def make(folder):
        a = stretched(eight(1 + len(samples))).copy()
        if real:
            a[..., 0] = np.random.default_rng(6).integers(0, 65536, (H, W))
            a[..., 1:] = 65535
        return write(folder, (a, planar(extra(kind, *samples))))
    return make


def planar_preview(folder):
    """Page 0 padded RGB; an 8-bit planar gray preview page with an alpha behind it."""
    a = eight(2, 12, 16).astype(np.uint8)
    return write(folder, (stretched(eight(3)), RGB),
                 (a, dict(planar(extra(GRAY, "unassalpha")), subfiletype=1)))


GONE = {"a real 16-bit photo, opaque alpha": (planar_gray(GRAY, "unassalpha", real=True), 0),
        "alpha": (planar_gray(GRAY, "unassalpha"), 0),
        "infrared": (planar_gray(GRAY, "unspecified"), 0),
        "alpha and infrared": (planar_gray(GRAY, "unassalpha", "unspecified"), 0),
        "MinIsWhite and alpha": (planar_gray(WHITE, "unassalpha"), 0),
        "8-bit preview page": (planar_preview, 1)}


@pytest.mark.parametrize("case", GONE)
def test_planar_gray_with_an_extra_sample_is_not_converted(tmp_path, case, capsys):
    """B3. ImageMagick reads each channel over the one before: the alpha was written as the
    picture, `OK`, and a photo with an opaque alpha came out blank white. Diagnose offers it, a
    real 16-bit one too (it looked at the alpha). MinIsWhite: this reason, not the negative."""
    make, page = GONE[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    if "infrared" not in case:          # ImageMagick's answer is not the same in every run then
        assert looks_padded(src), "the fixture must look padded"
    staging = tmp_path / "st"
    staging.mkdir()
    # since audit round 56 a real photo is refused for that, before the question how it is written
    status = "real_16bit" if "real 16-bit" in str(case) else "samples_not_judged"
    assert ct._process_single_padded(src, staging).status == status
    assert list(staging.iterdir()) == []
    assert convert(src) == {"converted": 0, "failed": []} and md5(src) == before
    (line,) = [ln for ln in capsys.readouterr().out.splitlines() if "SKIPPED" in ln]
    if status == "real_16bit":
        assert "page 0 holds real 16-bit data" in line, line
        return
    assert line.strip() == (
        f"SKIPPED: page {page} is gray with an alpha or another extra channel, stored one channel "
        f"after the other (PlanarConfiguration 2): ImageMagick writes only the last channel, not "
        f"the picture -- original preserved"), line


@pytest.mark.parametrize("case", [c for c in GONE if c != "alpha and infrared"])
def test_the_backup_of_a_lost_picture_is_kept(tmp_path, case, monkeypatch, capsys):
    """The pair an older version left: Delete OLD_TIFFs deleted the only picture. Restore with
    Overwrite keeps both. (With two extra channels the older pixel compare answers at random:
    ImageMagick leaves the second one unread.)"""
    make, page = GONE[case]
    src = make(tmp_path / FOLDER)
    before = md5(src)
    backup = converted_by_dev19(src, monkeypatch)
    old, new = pages_of(backup)[page][..., 0], pages_of(src)[page]
    wide = new.astype(np.uint16) * (257 if old.dtype == np.uint16 else 1)
    assert not any(np.array_equal(old, x) for i in range(new.shape[2])
                   for x in (wide[..., i], np.iinfo(old.dtype).max - wide[..., i])), (
        "the fixture must have lost its picture")
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and (f"page {page} is gray with an alpha or another extra channel, stored "
                               f"one channel after the other") in detail, detail
    assert purge(monkeypatch, src.parent) is False
    out = capsys.readouterr().out
    assert md5(backup) == before and "not the picture: compare the two pictures" in out, out
    copy = md5(src)
    restore_all(src.parent, monkeypatch)
    out = capsys.readouterr().out
    assert md5(src) == copy and md5(backup) == before and "KEPT (" in out, out


def one_channel_planar(kind):
    """Gray with ONE channel, marked PlanarConfiguration 2."""
    def make(folder):
        src = write(folder, (stretched(eight(1)), kind))
        exif_stdin(src, "-q", "-overwrite_original", "-n", "-IFD0:PlanarConfiguration=2")
        with tifffile.TiffFile(str(src)) as t:
            assert t.pages[0].planarconfig == 2 and t.pages[0].samplesperpixel == 1
        return src
    return make


def test_planar_gray_with_one_sample_is_still_converted(tmp_path, monkeypatch, capsys):
    """The control: with one channel and 0 = black, planar or not is the same file."""
    src = one_channel_planar(GRAY)(tmp_path / FOLDER)
    assert convert(src) == {"converted": 1, "failed": []}, capsys.readouterr().out
    backup = as_old_tiffs(src)
    assert exact(backup, src)
    assert purge(monkeypatch, src.parent) is True and not backup.exists()


def test_planar_min_is_white_with_one_sample_is_a_negative_too(tmp_path, monkeypatch, capsys):
    """One kind more, found when every layout the gate accepts was tried: ImageMagick does not
    turn the values of a page marked planar around, though it has one channel. Refused, and the
    backup of the negative an older version left is kept."""
    src = one_channel_planar(WHITE)(tmp_path / FOLDER)
    before = md5(src)
    assert convert(src) == {"converted": 0, "failed": []} and md5(src) == before
    assert ("SKIPPED: page 0 is gray with 0 = white (MinIsWhite) and PlanarConfiguration 2, which "
            "ImageMagick writes as a negative -- original preserved") in capsys.readouterr().out
    backup = converted_by_dev19(src, monkeypatch)
    assert exact(backup, src) and photometric(src, 0) == "MINISBLACK", "it must be a negative"
    assert purge(monkeypatch, src.parent) is False and md5(backup) == before
    copy = md5(src)
    restore_all(src.parent, monkeypatch)
    assert md5(src) == copy and md5(backup) == before


# --- the fix pass: Restore says everything the copy lost (m3) ----------------------------------

@pytest.mark.parametrize("edited", [False, True])
def test_restore_says_that_the_copy_lost_metadata_too(tmp_path, edited, monkeypatch, capsys):
    """d45cd0c: `its copy had lost 16-bit data`, and nothing of the tag."""
    src = real_under_alpha0(tmp_path / FOLDER)
    before = md5(src)
    converted_by_dev19(src, monkeypatch)
    args = ["-IFD0:Software=", *(["-XMP-dc:Title=夏"] if edited else [])]
    exif_stdin(src, "-q", "-overwrite_original", *args)
    copy = md5(src)
    restore_all(src.parent, monkeypatch)
    out = capsys.readouterr().out
    if edited:
        assert "KEPT (its copy lost 16-bit data and metadata (page 0 of this backup" in out, out
        assert "but was also edited (" in out and md5(src) == copy, out
    else:
        assert "OVERWRITE (its copy had lost 16-bit data and metadata): " + NAME in out, out
        assert md5(src) == before


# --- the fix pass: docs/known_issues.md, the negative ------------------------------------------

def test_the_known_issues_commands_find_a_negative_and_turn_it_back(tmp_path, monkeypatch):
    """The entry's first two commands (test_audit_round55.py runs the third), on what the conversion of dev19 writes and on the ZIP files
    compress writes (the same numbers, 0 = black). Not listed: gray alone, RGB with an alpha, and a
    file that still says 0 = white. The second command gives the picture back, every sample."""
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    entry = text[text.index("### A gray TIFF with 0 = white"):]
    entry = entry[:entry.index("\n### ")]
    find, would, _depth = re.findall(r'exiftool -r -ext tif -ext tiff -if "([^"]+)" -p', entry)
    back = re.search(r"^exiftool (.*) \S+$", entry[entry.index("**What to do:**"):], re.M).group(1)
    src = white_alpha(tmp_path / "one" / FOLDER)
    original = pages_of(src)[0]
    converted_by_dev19(src, monkeypatch)
    folder = tmp_path / FOLDER
    folder.mkdir()
    os.replace(src, folder / "padded.tif")
    plain = tmp_path / "_plain.tif"
    for name, page in {
            "compress alpha.tif": (original, extra(GRAY, "unassalpha")),
            "compress ir.tif": (original, extra(GRAY, "unspecified")),
            "compress two.tif": (stretched(eight(3)), GRAY_A_X),
            "no gray.tif": (stretched(eight(1)), GRAY),
            "no rgba.tif": (stretched(eight(4)), extra(RGB, "unassalpha")),
            "no white.tif": (original, extra(WHITE, "unassalpha"))}.items():
        tifffile.imwrite(plain, page[0], metadata=None, compression="zlib", **page[1])
        os.replace(plain, folder / name)
    listed = sorted(exif_stdin(folder, "-r", "-ext", "tif", "-ext", "tiff", "-if", find, "-p",
                               "$FileName").splitlines())
    assert listed == sorted(["padded.tif", "compress alpha.tif", "compress ir.tif",
                             "compress two.tif"]), listed
    # the files it would happen to: an extra channel, or one channel marked planar
    for name, make in (("no one channel.tif", white_plain),
                       ("white planar.tif", one_channel_planar(WHITE))):
        os.replace(make(tmp_path / "two" / FOLDER), folder / name)
    assert sorted(exif_stdin(folder, "-r", "-ext", "tif", "-ext", "tiff", "-if", would, "-p",
                             "$FileName").splitlines()) == ["no white.tif", "white planar.tif"]
    for name in ("padded.tif", "compress alpha.tif"):
        exif_stdin(folder / name, *back.split())
        a = pages_of(folder / name)[0]
        assert photometric(folder / name, 0) == "MINISWHITE"
        assert np.array_equal(a.astype(np.uint16) * 257 if a.dtype == np.uint8 else a, original)


def test_the_known_issues_commands_find_a_planar_gray_file(tmp_path, monkeypatch):
    """The entry of the lost picture (the second fix pass). The first command lists the files it
    would happen to, and the originals of those it happened to; the second the copies that hold no
    picture. Not listed by the first: planar gray with one channel, planar RGB with an alpha, gray
    with an alpha stored together."""
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    entry = text[text.index("### A gray TIFF with an extra channel, stored one channel after"):]
    entry = entry[:entry.index("\n### ")]
    would, did = re.findall(r'exiftool -r -ext tif -ext tiff -if "([^"]+)" -p', entry)
    folder = tmp_path / FOLDER
    (folder / "OLD_TIFFs").mkdir(parents=True)

    def put(make, name):
        src = make(tmp_path / "one" / FOLDER)
        os.replace(src, folder / name)
        shutil.rmtree(tmp_path / "one")
    put(planar_gray(GRAY, "unassalpha", real=True), "alpha.tif")
    put(planar_gray(WHITE, "unspecified"), "white ir.tif")
    put(lambda f: write(f, (stretched(eight(4)), planar(extra(RGB, "unassalpha")))), "no rgba.tif")
    put(lambda f: write(f, (stretched(eight(2)), extra(GRAY, "unassalpha"))), "no together.tif")
    put(lambda f: write(f, (stretched(eight(1)), GRAY)), "no one channel.tif")
    exif_stdin(folder / "no one channel.tif", "-q", "-overwrite_original", "-n",
               "-IFD0:PlanarConfiguration=2")
    src = planar_gray(GRAY, "unassalpha", real=True)(tmp_path / "one" / FOLDER)
    os.replace(converted_by_dev19(src, monkeypatch), folder / "OLD_TIFFs" / "done.tif")
    os.replace(src, folder / "done.tif")

    def listed(condition):
        lines = exif_stdin(folder, "-r", "-ext", "tif", "-ext", "tiff", "-if", condition, "-p",
                           "$Directory/$FileName").splitlines()
        return sorted(Path(ln).relative_to(folder).as_posix() for ln in lines)
    assert listed(would) == ["OLD_TIFFs/done.tif", "alpha.tif", "white ir.tif"]
    assert listed(did) == ["done.tif"]
