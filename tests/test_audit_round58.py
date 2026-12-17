"""Audit round 58 (3.4.0-dev25): the four minors of round 57's check.

m1: a padded conversion whose 8-bit ZIP came out larger than the photo dropped the 8-bit file without
asking whether the photo was still there, and said OK: a photo another program deleted in that instant
lost its only whole copy. The photo is asked before the OK line now, for every size.

m2: compress (every mode) and copy-exif --compress-zip rewrote a page whose header does not fit its
samples (one strip holds 64 rows, the page says 32) on ImageMagick's word, which goes by the header, and
Delete OLD_TIFFs then let the backup go: the rows only the strip held were lost for good. The check of
the padded conversion (tiffraw.page_fits, at every depth) is part of tw.written_wrong now: no writer
rewrites such a file, and the purge keeps its backup (WRONG_COPY).

m3: what the sweep beside the photos removed or set aside was on the screen only; a Diagnose preset can
run unattended, and its report says it now. The line says "next to the photos Diagnose found".

m4 is docs/known_issues.md alone (the IFD0 filter, tested in cmd).

The fixtures are tests/tiffgen.py's, in `190815_Film_伊豆沼_夏 [FINAL] 50%`, named `a [1] 50%off.tif`."""

import dataclasses
import os
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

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
from test_audit_round54 import purge, restore_all  # noqa: E402
from test_audit_round55 import md5  # noqa: E402
from test_audit_round55b import NAME, TWIN, cfg, padded, photo, plain_screen, run_preset  # noqa: E402
from test_audit_round56 import no_age, there  # noqa: E402
from test_audit_round57 import converted_folder, entry_of  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

pytestmark = need_tools
__all__ = ["plain_screen", "no_age"]          # fixtures

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"
PHOTO = "a [1] 50%off.tif"
BLACK, RGB = 1, 2


# --- m2: a page whose header does not fit its samples ----------------------------------------------------

def samples(channels, h, w, bits, seed=5):
    return np.random.default_rng([seed, bits, channels]).integers(0, 1 << bits, (channels, h, w))


def page(channels, bits, h=64, w=64, **kw):
    """One page of `bits` bits: gray (1 channel) or RGB (3)."""
    return tiffgen.page(samples(channels, h, w, bits), BLACK if channels == 1 else RGB, bits, **kw)


def rows_hidden(channels, bits, w=64):
    """One strip of 64 rows; the page says 32: the lower half is in the strip alone."""
    return page(channels, bits, w=w, rows=64, tags=[(257, 4, [32]), (278, 4, [32])])


def gray_of_three():
    """Says gray with one sample, stores three (its BitsPerSample has three values)."""
    return page(3, 8, tags=[(262, 3, [1]), (277, 3, [1])])


UNFIT = {
    "8-bit gray, rows only the strip holds": (rows_hidden(1, 8), "a strip has 4096 bytes, and its rows 2048"),
    "8-bit RGB, rows only the strip holds": (rows_hidden(3, 8), "a strip has 12288 bytes, and its rows 6144"),
    "16-bit RGB, rows only the strip holds": (rows_hidden(3, 16), "a strip has 24576 bytes, and its rows 12288"),
    "1-bit, rows only the strip holds": (rows_hidden(1, 1, w=256), "a strip has 2048 bytes, and its rows 1024"),
    "8-bit gray of three": (gray_of_three(), "it says 1 sample(s) per pixel, and gives the depth of 3"),
}

FIT = {
    "8-bit gray": page(1, 8),
    "8-bit RGB, three strips": page(3, 8, rows=24),
    "16-bit RGB": page(3, 16),
    "1-bit, width no multiple of 8": page(1, 1, w=61),
    "4-bit gray": page(1, 4, w=33),
    "8-bit RGB, Deflate": page(3, 8, deflate=True),
}


def a_photo(tmp_path, *pages):
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    tiffgen.write(folder / PHOTO, *pages)
    return folder / PHOTO


@pytest.mark.parametrize("case", UNFIT)
def test_page_fits_names_the_page_at_every_depth(tmp_path, case):
    """dev24 has no such question outside sample_scan, which asks it of 8 and 16 bits beside a 16-bit
    page only."""
    p, why = UNFIT[case]
    f = a_photo(tmp_path, page(1, 8), p)
    assert tw.tiffraw.page_fits(str(f)) == [(1, why)]
    assert tw.tiffraw.page_fits(str(f), (0,)) == []
    wrong = tw.written_wrong(str(f))
    assert wrong == f"page 1 does not fit its samples ({why}): ImageMagick reads only what its header says"
    assert wrong.picture is False and tw.written_wrong(str(f), picture=True) == ""


@pytest.mark.parametrize("case", FIT)
def test_a_page_that_fits_is_not_named(tmp_path, case):
    f = a_photo(tmp_path, FIT[case], FIT[case])
    assert tw.tiffraw.page_fits(str(f)) == [] and tw.written_wrong(str(f)) == ""


def test_what_libtiff_forgives_is_forgiven(tmp_path):
    """A last strip written whole, a strip a few bytes longer than its rows, and the one strip of a page
    with no StripByteCounts: libtiff reads them, and they fit."""
    whole = page(1, 8, h=64, rows=16, tags=[(257, 4, [50])])        # 4 strips of 16 rows, 50 said
    longer = page(1, 8, h=33, rows=33, tags=[(257, 4, [32]), (278, 4, [32])])   # 64 bytes more
    f = a_photo(tmp_path, whole, longer)
    assert tw.tiffraw.page_fits(str(f)) == []
    b = bytearray(f.read_bytes())
    struct.pack_into("<H", b, entry_of(b, 0, 279), 65279)            # page 0: no StripByteCounts
    f.write_bytes(b)
    assert tw.tiffraw.page_fits(str(f)) == []


def test_sample_scan_answers_as_before(tmp_path):
    """The check is the one sample_scan asks (prepare): a file of 8 bits still says `other`, an
    unfit 8-bit page beside a padded one `unfit`."""
    f = a_photo(tmp_path, rows_hidden(1, 8))
    assert [p.verdict for p in tw.tiffraw.sample_scan(str(f))] == ["other"]
    g = a_photo(tmp_path / "b", padded(), rows_hidden(1, 8))
    assert [p.verdict for p in tw.tiffraw.sample_scan(str(g))] == ["padded", "unfit"]


def unfit_folder(tmp_path, jpeg=None):
    """Every UNFIT case as a photo of its own, page 0, in the hostile folder; and one that fits."""
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True)
    files = {}
    for i, case in enumerate([*UNFIT, "fits"]):
        files[case] = folder / f"a [{i}] 50%off.tif"
        tiffgen.write(files[case], FIT["8-bit RGB, three strips"] if case == "fits" else UNFIT[case][0])
        if jpeg:
            files[case].with_suffix(".jpg").write_bytes(jpeg.read_bytes())
    return files, folder


@pytest.mark.parametrize("mode", range(10))
def test_compress_refuses_it_in_every_mode(tmp_path, mode):
    """dev24: `OK (Uncompressed -> ZIP)`; in mode 8 the rows only the strip held were in no file any
    more, in mode 0 only in the backup, which Delete OLD_TIFFs then deleted."""
    files, folder = unfit_folder(tmp_path)
    before = {case: md5(f) for case, f in files.items()}
    args = ["--mode", mode, "--input-dir", folder]
    if mode == 2:
        args += ["--output-dir", tmp_path / "out 夏 [1]"]
    if mode in (6, 7):                  # these two look for an export folder
        export = folder / "_EXPORT" / next(p.default for p in cz.PARAMS if p.name == "export_tiff_subfolder")
        export.mkdir(parents=True)
        for case, f in files.items():
            files[case] = export / f.name
            os.replace(f, files[case])
    rc, out = run_backend(LANES[mode % 2], COMPRESS, args, tmp_path)
    assert rc == 0, out[-3000:]
    for case, (_p, why) in UNFIT.items():
        line = (f"SKIP (not rewritten - page 0 does not fit its samples ({why}): ImageMagick reads only "
                f"what its header says) | {files[case].name}")
        assert line in out, (case, out[-3000:])
        assert md5(files[case]) == before[case], case
    assert f"OK (Uncompressed -> ZIP) | {files['fits'].name}" in out, out[-3000:]


def test_the_dry_run_says_it_too(tmp_path, monkeypatch, capsys):
    files, folder = unfit_folder(tmp_path)
    rc, out = compress(folder, monkeypatch, capsys, 0, "--dry-run")
    assert rc == 0, out
    for case, (_p, why) in UNFIT.items():
        assert f"SKIP (not rewritten - page 0 does not fit its samples ({why})" in out, (case, out)
    assert f"DRY (Uncompressed -> ZIP) | {files['fits'].name}" in out, out


@pytest.mark.parametrize("output_dir", [False, True], ids=["in place", "output dir"])
def test_copy_exif_writes_the_exif_and_no_zip(tmp_path, output_dir):
    """dev24: OK+ZIP, the ZIP holding what the header says."""
    files, folder = unfit_folder(tmp_path, make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    before = {case: tiffgen.read(f) for case, f in files.items()}
    out_dir = tmp_path / "out 夏 [1]"
    args = ["--input-dir", folder, "--compress-zip", *(["--output-dir", out_dir] if output_dir else [])]
    rc, out = run_backend(LANES[1], COPY_EXIF, args, tmp_path)
    assert rc == 0, out[-3000:]
    for case, (_p, why) in UNFIT.items():
        f = files[case]
        made = out_dir / f.name if output_dir else f
        assert f"OK+SKIP-ZIP (page 0 does not fit its samples ({why})" in out, (case, out[-3000:])
        assert b"FUJIFILM" in made.read_bytes(), case
        (a, s), = before[case]
        (b, d), = tiffgen.read(made)
        assert np.array_equal(a, b) and d[259] == s[259], case
    made = out_dir / files["fits"].name if output_dir else files["fits"]
    assert f"OK+ZIP | {files['fits'].name}" in out and tiffgen.read(made)[0][1][259] == (8,), out[-3000:]


def earlier_run(tmp_path, monkeypatch, p):
    """(the copy, its backup) that compress mode 9 of an earlier version left of one photo: this
    version's with the question taken out."""
    f = a_photo(tmp_path, p)
    before = md5(f)
    with monkeypatch.context() as m:
        m.setattr(tw.tiffraw, "page_fits", lambda *a, **k: [], raising=False)
        m.chdir(tmp_path)
        assert cz.main(["--mode", "9", "--input-dir", str(f.parent), "--workers", "1"]) == 0
    backup = f.parent / "OLD_TIFFs" / f.name
    assert md5(backup) == before and tiffgen.read(f)[0][1][259] == (8,)
    return f, backup


@pytest.mark.parametrize("case", [c for c in UNFIT if "rows" in c])
def test_delete_old_tiffs_keeps_the_backup(tmp_path, monkeypatch, capsys, case):
    """dev24: `[OK]`, and the backup -- the only file that held the lower rows -- was deleted."""
    p, why = UNFIT[case]
    copy, backup = earlier_run(tmp_path, monkeypatch, p)
    before = md5(backup), md5(copy)
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert match is False and detail.startswith(f"WRONG_COPY (page 0 does not fit its samples ({why})"), detail
    capsys.readouterr()
    assert purge(monkeypatch, copy.parent) is False
    out = capsys.readouterr().out
    assert (md5(backup), md5(copy)) == before, out
    assert "its copy cannot be trusted: keep the backup (docs/known_issues.md)" in out, out
    restore_all(copy.parent, monkeypatch)
    out = capsys.readouterr().out
    assert (md5(backup), md5(copy)) == before and "KEPT (both files; WRONG_COPY (page 0 does not fit" in out, out


def test_the_backup_of_a_copy_that_fits_still_goes(tmp_path, monkeypatch, capsys):
    copy, backup = earlier_run(tmp_path, monkeypatch, FIT["8-bit RGB, three strips"])
    assert purge(monkeypatch, copy.parent) is True, capsys.readouterr().out
    assert not backup.exists() and copy.is_file()


# --- m1: a ZIP larger than the photo ----------------------------------------------------------------------

def larger(tmp_path):
    """The worker's result of a padded photo, its ZIP said larger than the photo (as the checker's
    real file had it: 6.3 KB -> 7.5 KB)."""
    f = photo(tmp_path, padded())
    (f.parent / TWIN).unlink()
    r = ct._process_single_padded(f, None)
    assert r.status == "ok" and r.tmp8.is_file(), r
    return f, dataclasses.replace(r, size_zip=r.size_orig + 1, ratio=-0.1)


def test_a_larger_zip_keeps_the_copy_of_a_photo_that_is_gone(tmp_path, capsys):
    """dev24: `OK`, `SKIPPED (ZIP larger than original)`, and the folder was empty."""
    f, r = larger(tmp_path)
    os.remove(f)
    failed: list = []
    assert ct._finalize_padded(1, 1, r, failed) is False
    out = capsys.readouterr().out
    assert r.tmp8.is_file() and there(f.parent) == [r.tmp8.name], out
    assert f"FAILED: the photo is not there any more — its 8-bit copy is kept: {r.tmp8}" in out, out
    assert " OK " not in out and failed == [(f, f"the photo is not there any more — its 8-bit copy is kept: {r.tmp8}")]


def test_a_larger_zip_of_a_photo_that_changed_is_dropped(tmp_path, capsys):
    f, r = larger(tmp_path)
    f.write_bytes(f.read_bytes() + b"\0" * 16)
    failed: list = []
    assert ct._finalize_padded(1, 1, r, failed) is False
    out = capsys.readouterr().out
    assert "FAILED: the photo was changed while it was converted" in out and len(failed) == 1, out
    assert there(f.parent) == [NAME]


def test_a_larger_zip_of_a_photo_that_is_there_is_skipped(tmp_path, capsys):
    """Control: as before -- the photo stays, the 8-bit file goes, nothing failed."""
    f, r = larger(tmp_path)
    before = md5(f)
    failed: list = []
    assert ct._finalize_padded(1, 1, r, failed) is False
    out = capsys.readouterr().out
    assert "SKIPPED (ZIP larger than original)" in out and failed == [], out
    assert there(f.parent) == [NAME] and md5(f) == before


# --- m3: the preset's report says what the sweep did --------------------------------------------------

def report_of(tmp_path):
    (log,) = (tmp_path / "work" / "Logs" / "convert_tiff").glob("diagnose_*.log")
    return log.read_text(encoding="utf-8")


def test_the_report_of_a_preset_that_converts_says_what_went(tmp_path, monkeypatch, capsys, no_age):
    """dev24: on the screen only, and "next to the files this run writes" of photos it did not write."""
    f, b, (beside_a, beside_gone) = converted_folder(tmp_path)
    aside = f.with_name(f.name + "_exiftool_tmp")
    tiffgen.write(aside, padded())
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and not beside_a.exists() and not aside.exists(), out
    report = report_of(tmp_path)
    removed = "Removed 1 old temporary file(s) named like this toolkit's, next to the photos Diagnose found"
    assert removed in out and removed in report, report
    assert f"    {beside_a}" in report, report
    (set_aside,) = [p for p in f.parent.iterdir()
                    if p.name.startswith(f"{f.name}_exiftool_tmp.") and p.name.endswith(".leftover")]
    assert (f"WARNING: Set aside 1 file another exiftool left next to {f}: {set_aside} - it may be the only "
            f"whole copy of that photo") in report, report
    assert beside_gone.exists() and str(beside_gone) not in report, report   # its photo is gone: not asked
    assert "WARNING: NOTE" not in report, report
    assert "next to the files this run writes" not in out.split("Converting")[0], out


def test_a_report_only_preset_has_no_such_lines(tmp_path, monkeypatch, capsys, no_age):
    f, b, (beside_a, _) = converted_folder(tmp_path)
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys)
    assert rc == 0 and beside_a.exists(), out
    assert "Swept before the conversion" not in report_of(tmp_path)


def test_the_menu_still_says_it_on_the_screen(tmp_path, monkeypatch, capsys, no_age):
    f, b, (beside_a, _) = converted_folder(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ct, "DIAGNOSE_CACHE", False)
    answers = iter([str(f.parent), "-", "-", "2", "", "n", "y"])
    monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
    assert ct.run_diagnose_tiffs(cfg()) is True
    out = capsys.readouterr().out
    assert not beside_a.exists() and "next to the photos Diagnose found" in out, out
