"""Audit round 49 (3.4.0-dev15): leftovers.

- Round 48's m1: exiftool 13.59 with `-u`, given two files in one process, answered for a
  Google Pixel maker note 29 keys fewer for the second file: a file and a byte-identical copy of
  it "lost" 19 tags, and every rewrite of such a file was refused. tw.metadata_readings reads
  each file in its own exiftool now.
- Round 48's m2: the C-1 filter of docs/known_issues.md listed files with an unknown tag in ANY
  group (it is a doc; tested through cmd in the coder's report).
- Round 45's m7: the magick alias of a read-only TIFF could not be removed (its attribute travels
  with the hard link, and with a copy on another volume).
- Round 42's m4: `_restore_moved_originals` deleted whatever stood at the destination unless it
  was a verified ZIP.
- The planned round 49 (B-4, B-8, E-3, E-5) and the leftovers carried into it.

Real ImageMagick and exiftool; every fixture in a hostile folder (Japanese, [ ], a space, '%',
parentheses), built under a plain name and renamed.
"""

import os
import tempfile
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round39 import ROUTES  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round47 import DATE, NAME, make_tif, md5  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402

FIXTURES = Path(os.environ.get("TW_FIXTURES", r"E:\TESTE"))
PIXEL_JPEG = FIXTURES / "JPEG_varied" / "mpf_pixel_srgb__PXL_20250210_050603096.jpg"
need_pixel = pytest.mark.skipif(not PIXEL_JPEG.is_file(),
                                reason=f"TW_FIXTURES with {PIXEL_JPEG.name} (a Google Pixel 7a JPEG)")


# --- round 48's m1: one exiftool per file ------------------------------------------------------

def test_the_metadata_reading_is_taken_one_file_per_exiftool(tmp_path, monkeypatch):
    """Each exiftool the gate starts reads ONE file: two files in one process (one command, or
    two joined by -execute) answer a Pixel maker note short for the second."""
    calls = []

    def spy(args, **kw):
        files = [a for a in args if a not in tw.METADATA_READING]
        calls.append(files)
        return '[{"SourceFile": "%s", "IFD0:Make": "x"}]' % files[0].replace("\\", "/")
    monkeypatch.setattr(tw, "exiftool", spy)
    folder = tmp_path / ROUTES["pct"]
    folder.mkdir(parents=True)
    a, b = folder / "a.tif", folder / "b (1).tif"
    readings = tw.metadata_readings([a, b])
    assert len(readings) == 2 and calls == [[str(a)], [str(b)]]


def pixel_tif(folder: Path, name=NAME) -> Path:
    """A small RGB TIFF holding the Pixel 7a JPEG's metadata (its Google HDR+ maker note), as
    copy-exif puts it there; built under a plain name and renamed into `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / "pixel_plain.tif"
    jpg = folder.parent / "pixel.jpg"
    shutil.copyfile(PIXEL_JPEG, jpg)
    subprocess.run(["magick", "-size", "64x48", "xc:#808070", "-depth", "8", str(plain)],
                   check=True)
    tw.exiftool(["-q", "-overwrite_original", "-tagsfromfile", str(jpg), "-all:all", str(plain)])
    jpg.unlink()
    dst = folder / name
    plain.rename(dst)
    return dst


@need_tools
@need_pixel
def test_a_pixel_maker_note_against_a_byte_identical_copy_has_no_difference(tmp_path):
    folder = tmp_path / ROUTES["pct"]
    src = pixel_tif(folder)
    copy = folder / "copy (1).tif"
    shutil.copyfile(src, copy)
    assert "MakerNotes:Google:HDRPlusMakerNote_14-1-10-2-0" in tw.metadata_readings([src])[0]
    assert tw.tiff_metadata_diff(str(src), str(copy)) == []


@need_tools
@need_pixel
@pytest.mark.parametrize("mode", ["8", "9"])
def test_a_pixel_tiff_is_compressed(tmp_path, monkeypatch, capsys, mode):
    """dev14: `ERROR (metadata not carried: MakerNotes:Google:HDRPlusMakerNote_... lost ...)`."""
    folder = tmp_path / ROUTES["pct"]
    pixel_tif(folder)
    rc, out = compress(folder, monkeypatch, capsys, mode)
    assert rc == 0 and "OK (Uncompressed -> ZIP)" in out, out
    assert "lost" not in out, out


# --- round 45's m7: the magick alias of a read-only TIFF ---------------------------------------

from tiff_workflow import wizard as ct  # noqa: E402

SECOND_VOLUME = os.environ.get("TW_SECOND_VOLUME", "")


def read_only_tif(folder: Path, name=NAME) -> Path:
    src = make_tif(folder, name, exif_entries=[DATE])
    os.chmod(src, 0o444)
    return src


def writable(*paths):
    for p in paths:
        if os.path.exists(p):
            os.chmod(p, 0o666)


@ct._scoped_magick_aliases
def _alias_in_a_scope(path: Path):
    alias = ct._bracket_free_alias(path)
    assert alias is not None and alias.is_file()
    return alias


@need_tools
def test_a_read_only_hard_link_alias_is_removed_and_its_photo_stays_read_only(tmp_path,
                                                                               monkeypatch):
    """dev14: `alias.unlink()` refused the read-only link (the attribute is the photo's) and the
    alias stayed until the wizard ended -- for ever, at exit, through rmtree(ignore_errors)."""
    alias_dir = tmp_path / "alias"
    alias_dir.mkdir()
    monkeypatch.setattr(ct, "_magick_alias_dir", alias_dir)
    src = read_only_tif(tmp_path / ROUTES["pct"])
    before = md5(src)
    chmods = []
    real_chmod = os.chmod
    monkeypatch.setattr(tw.os, "chmod", lambda p, m, **k: chmods.append(p) or real_chmod(p, m))
    try:
        alias = _alias_in_a_scope(src)
        if os.name == "nt":
            assert chmods == [], "the photo's attribute is never cleared, even for a moment"
        assert os.stat(src).st_nlink == 1, "the hard link is gone"
        assert not alias.exists() and list(alias_dir.iterdir()) == []
        assert tw.is_read_only(str(src)) is True and md5(src) == before
    finally:
        writable(src, *alias_dir.iterdir())


@need_tools
@pytest.mark.skipif(not SECOND_VOLUME, reason="TW_SECOND_VOLUME (a folder on another volume) not set")
def test_a_read_only_alias_copied_to_another_volume_is_removed(tmp_path, monkeypatch):
    """On a volume without hard links the alias is a whole copy, read-only like its photo: dev14
    left it. (Since round 52 only there: across volumes the link is made on the photo's own.)"""
    monkeypatch.setattr(ct, "_alias_folder_on_volume", lambda root: None, raising=False)
    alias_dir = Path(SECOND_VOLUME) / f"r49_alias_{os.getpid()}_{tmp_path.name}"
    if os.path.splitdrive(str(alias_dir))[0].lower() == os.path.splitdrive(str(tmp_path))[0].lower():
        pytest.skip("TW_SECOND_VOLUME is on the volume of the test folders")
    alias_dir.mkdir(parents=True)
    monkeypatch.setattr(ct, "_magick_alias_dir", alias_dir)
    src = read_only_tif(tmp_path / ROUTES["pct"])
    try:
        alias = _alias_in_a_scope(src)
        assert not alias.exists() and list(alias_dir.iterdir()) == []
        assert tw.is_read_only(str(src)) is True
    finally:
        writable(src, *alias_dir.iterdir())
        shutil.rmtree(alias_dir, ignore_errors=True)


@need_tools
def test_delete_old_tiffs_leaves_no_alias_of_a_read_only_pair(tmp_path, monkeypatch, capsys):
    """The wizard end to end: a read-only backup and copy in a '[FINAL]' folder; the compare
    makes an alias of each. dev14 left both in the alias folder."""
    from test_audit_round40 import purge
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, NAME, exif_entries=[DATE])
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0, out
    backup, copy = folder / "OLD_TIFFs" / NAME, folder / NAME
    os.chmod(backup, 0o444)
    os.chmod(copy, 0o444)
    alias_dir = tmp_path / "alias"
    alias_dir.mkdir()
    monkeypatch.setattr(ct, "_magick_alias_dir", alias_dir)
    try:
        purge(monkeypatch, folder)
        assert list(alias_dir.iterdir()) == []
        assert tw.is_read_only(str(copy)) is True
        assert not backup.exists(), "verified: deleted, read-only or not (round 41, B-6)"
    finally:
        writable(backup, copy, *alias_dir.iterdir())


def test_the_alias_folders_of_a_wizard_that_ended_are_swept(tmp_path, monkeypatch):
    """A killed wizard's alias folder (its lock no longer held) goes, a whole copy and a
    read-only copy with it; a live wizard's (its lock held open) and an old version's whose files
    are recent stay. dev14 had no such sweep: the copies stayed in the temp folder for ever."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    old = 2 * tw.LEFTOVER_MIN_AGE_S

    def folder(name, lock, files, age=old):
        d = tmp_path / name
        d.mkdir()
        if lock:
            (d / tw.MAGICK_ALIAS_LOCK).write_bytes(b"")
        for f in files:
            (d / f).write_bytes(b"x" * 1000)
            t = os.stat(d / f).st_mtime - age
            os.utime(d / f, (t, t))
        return d

    dead = folder(tw.MAGICK_ALIAS_PREFIX + "dead", True, ["a" * 32 + "_0014.tif", "b" * 32 + "_ro.tif"])
    os.chmod(dead / ("b" * 32 + "_ro.tif"), 0o444)
    live = folder(tw.MAGICK_ALIAS_PREFIX + "live", True, ["c.tif"])
    oldver = folder(tw.MAGICK_ALIAS_PREFIX + "oldver", False, ["d" * 32 + "_d.tif"], age=0)
    other = folder("magick_other", False, ["e.tif"])
    held = open(live / tw.MAGICK_ALIAS_LOCK, "rb")
    try:
        swept = tw.sweep_alias_folders()
    finally:
        held.close()
    assert not dead.exists()
    assert (live / "c.tif").is_file() and (oldver / ("d" * 32 + "_d.tif")).is_file()
    assert (other / "e.tif").is_file()
    assert swept.files == 2 and swept.size == 2000


# --- round 42's m4 and m3: modes 0/9 between steps 3 and 4 ---------------------------------------

OTHER = b"ANOTHER PROGRAM SAVED THIS HERE"


def hook_step_4(monkeypatch, final: Path, then):
    """Step 4 of complete_keep_original (the temp sibling renamed onto `final`): another program
    saves a file at `final` first, then `then` ("ctrl_c": a Ctrl+C before the rename, "rename":
    the real rename, which finds the name taken)."""
    real = tw.move_file_to_empty

    def step(src, dst):
        if tw.same_path(dst, str(final)) and tw._SWEEP_TEMP_SIBLING.match(os.path.basename(src)):
            Path(dst).write_bytes(OTHER)
            if then == "ctrl_c":
                raise KeyboardInterrupt
        return real(src, dst)
    monkeypatch.setattr(tw, "move_file_to_empty", step)


def temp_siblings(folder: Path):
    return [p.name for p in folder.iterdir() if tw._SWEEP_TEMP_SIBLING.match(p.name)]


@need_tools
@pytest.mark.parametrize("ext", [".tif", ".tiff"])
def test_ctrl_c_before_step_4_never_deletes_the_file_at_the_destination(tmp_path, monkeypatch,
                                                                        capsys, ext):
    """dev14: the stop clean-up deleted whatever stood at the destination unless it was a ZIP
    TIFF that verified -- here a file another program saved there -- to put the original back."""
    folder = tmp_path / ROUTES["pct"]
    name = "0014_14 (2)" + ext
    src = make_tif(folder, name, exif_entries=[DATE])
    before = md5(src)
    final = folder / "0014_14 (2).tif"
    hook_step_4(monkeypatch, final, "ctrl_c")
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc != 0, out
    assert final.read_bytes() == OTHER, out
    if ext == ".tiff":      # its own name is free: back there
        assert md5(src) == before and not (folder / "OLD_TIFFs" / name).exists(), out
    else:                   # its own name is taken: it stays in OLD_TIFFs, said by name
        assert md5(folder / "OLD_TIFFs" / name) == before, out
        assert "NOT RESTORED (interrupt cleanup)" in out and "ORIGINAL LEFT IN OLD_TIFFs" in out
    assert temp_siblings(folder) == [], out


@need_tools
def test_a_name_taken_between_steps_3_and_4_leaves_no_copy_and_no_track(tmp_path, monkeypatch,
                                                                       capsys):
    """Round 42's m3: a .tif source, a file saved at its own name in the instant between the two
    renames. dev14: the temp sibling stayed next to the photos and the track stayed for the stop
    clean-up (which then deleted that file)."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, NAME, exif_entries=[DATE])
    before = md5(src)
    hook_step_4(monkeypatch, src, "rename")
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 1, out
    assert src.read_bytes() == OTHER and md5(folder / "OLD_TIFFs" / NAME) == before
    assert tw.DESTINATION_APPEARED in out and "the original is in OLD_TIFFs" in out, out
    assert temp_siblings(folder) == [], out


# --- B-4, B-8, E-3, E-5 and round 42's a06 part b: what a killed run, or another program, left ---

from test_audit_round34 import OTHER_ID, make_jpeg  # noqa: E402


def private_temp(tmp_path, monkeypatch):
    """A temp folder of the test's own, and every leftover old: with the age limit at 0 the run
    sweeps the tw_* files of the temp folder, also the ones other tests are using."""
    monkeypatch.setattr(tw, "LEFTOVER_MIN_AGE_S", -60)
    private = tmp_path / "temp"
    private.mkdir(exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(private))
    return private


def half_written(folder: Path):
    """What another program's `exiftool -overwrite_original_in_place` leaves when it is killed in
    its copy-back (auditor B's b10): the photo cut short, `<photo>_exiftool_tmp` its only whole
    copy. -> (photo, its exiftool temp, that temp's bytes)."""
    photo = make_tif(folder, NAME, exif_entries=[DATE])
    whole = folder.parent / "whole.tif"
    shutil.copyfile(photo, whole)
    tw.exiftool(["-q", "-overwrite_original", "-Artist=NEW VERSION", str(whole)])
    new = whole.read_bytes()
    whole.unlink()
    tmp = folder / f"{NAME}_exiftool_tmp"
    tmp.write_bytes(new)
    photo.write_bytes(new[: int(len(new) * 0.4)])     # cut off in the copy-back
    return photo, tmp, new


@need_tools
def test_another_exiftools_temp_file_is_set_aside_never_deleted(tmp_path, monkeypatch, capsys):
    """B-4 (b10): dev14 deleted `<photo>_exiftool_tmp` -- the only whole copy -- and reported the
    photo unreadable. It is renamed aside now, decodes, and the photo's ERROR line names it."""
    private_temp(tmp_path, monkeypatch)
    folder = tmp_path / ROUTES["pct"]
    photo, tmp, new = half_written(folder)
    rc, out = compress(folder, monkeypatch, capsys, "9")
    aside = list(folder.glob(f"{NAME}_exiftool_tmp.*.leftover"))
    assert len(aside) == 1 and aside[0].read_bytes() == new, out
    assert not tmp.exists()
    assert (f"Set aside 1 file another exiftool left next to {photo}: {aside[0]} - it may be the "
            f"only whole copy of that photo") in out, out
    error = [line for line in out.splitlines() if "ERROR" in line and NAME in line]
    assert error and all(f"set aside next to it: {aside[0]}" in line for line in error), out
    assert rc == 1
    check = tmp_path / "check.tif"          # it decodes: a whole TIFF
    shutil.copyfile(aside[0], check)
    assert subprocess.run(["magick", "identify", "-regard-warnings", str(check)],
                          capture_output=True).returncode == 0
    # a second run: the .leftover is never discovered, never swept, and said once
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert aside[0].read_bytes() == new
    assert ("NOTE: 1 file(s) set aside by an earlier run (*.leftover) next to the files of this "
            "run") in out, out
    assert ".leftover" not in "".join(line for line in out.splitlines() if "] " in line), out


@need_tools
def test_copy_exif_in_place_sets_another_exiftools_temp_aside_and_writes(tmp_path, monkeypatch,
                                                                         capsys):
    """copy-exif writes the photo itself, and exiftool refuses while `<photo>_exiftool_tmp` is
    there (round 34's reason to sweep it): set aside, the name is free, the pair is written."""
    from tiff_workflow import copy_exif_to_tiff as cx
    private_temp(tmp_path, monkeypatch)
    folder = tmp_path / ROUTES["pct"]
    photo = make_tif(folder, NAME, exif_entries=[DATE])
    make_jpeg(folder / "0014_14 (2).jpg", tmp_path / "plain")
    foreign = folder / f"{NAME}_exiftool_tmp"
    foreign.write_bytes(b"ANOTHER PROGRAM'S EXIFTOOL")
    monkeypatch.chdir(tmp_path)
    rc = cx.main(["--input-dir", str(folder), "--workers", "1"])
    out = capsys.readouterr().out
    assert rc == 0 and "] OK |" in out, out
    aside = list(folder.glob(f"{NAME}_exiftool_tmp.*.leftover"))
    assert len(aside) == 1 and aside[0].read_bytes() == b"ANOTHER PROGRAM'S EXIFTOOL", out
    assert photo.is_file() and not foreign.exists()


def test_a_temp_sibling_of_a_temp_sibling_is_swept(tmp_path, monkeypatch):
    """Round 42's coder note (a06 part b): versions before 3.4.0-dev8 wrote
    `X.tif.<id>_<hex>.tif.<id>_<hex>.tif` with staging on another volume; no sweep matched it,
    and every run repeated a WARN without naming it."""
    monkeypatch.setattr(tw, "LEFTOVER_MIN_AGE_S", -60)
    folder = tmp_path / ROUTES["pct"]
    folder.mkdir(parents=True)
    photo = folder / NAME
    photo.write_bytes(b"PHOTO")
    double = folder / f"{NAME}.{OTHER_ID}_0123456789ab.tif.{OTHER_ID}_ba9876543210.tif"
    double.write_bytes(b"LEFTOVER")
    mixed = folder / f"{NAME}.{OTHER_ID}_0123456789ab.tif.aaaa1111_ba9876543210.tif"
    mixed.write_bytes(b"TWO RUNS: NOT A SHAPE ANY VERSION WROTE")
    swept = tw.sweep_leftovers([(str(photo), str(photo))], "aaaa1111", False)
    assert swept.removed == [str(double)] and not double.exists()
    assert mixed.exists() and photo.read_bytes() == b"PHOTO"


@need_tools
def test_mode8_says_what_an_earlier_mode8_run_left_and_touches_nothing(tmp_path, monkeypatch,
                                                                      capsys):
    """E-3 (owner's answer Q14: report only): dev14 passed over a killed run's `_cs8_<id>` in the
    photo tree without a word."""
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, NAME, exif_entries=[DATE])
    old = folder / "_cs8_0badf00d"
    old.mkdir()
    staged = old / f"0badf00d_0123456789ab_{NAME}"
    staged.write_bytes(b"x" * 5000)
    rc, out = compress(folder, monkeypatch, capsys, "8")
    assert rc == 0, out
    assert (f"NOTE: 1 file(s) (0.00 GB) left by an earlier mode 8 run in {old} - not touched"
            in out), out
    assert staged.read_bytes() == b"x" * 5000


def test_the_stop_clean_up_removes_exiftools_temp_of_its_temp_files(tmp_path):
    """E-5: exiftool killed by the same Ctrl+C while it wrote a temp sibling leaves
    `<temp sibling>_exiftool_tmp`; dev14's clean-up removed the sibling and left that."""
    from test_backend_invariants import compress_run
    from tiff_workflow import compress_tiff_zip as cz
    folder = tmp_path / ROUTES["pct"]
    folder.mkdir(parents=True)
    photo = folder / NAME
    photo.write_bytes(b"PHOTO")
    sib = folder / f"{NAME}.abcdef12_0123456789ab.tif"
    sib.write_bytes(b"TEMP")
    ex = folder / f"{sib.name}_exiftool_tmp"
    ex.write_bytes(b"EXIFTOOL TEMP")
    kept = folder / "x.tif.abcdef12_0123456789ab.tif"
    kept.write_bytes(b"KEPT COPY")
    run = compress_run("--mode", "9")
    run.temp_files.update({str(sib), str(kept)})
    run.kept_copies.add(str(kept))
    cz.cleanup_after_stop(run)
    assert not sib.exists() and not ex.exists()
    assert kept.read_bytes() == b"KEPT COPY" and photo.read_bytes() == b"PHOTO"


@need_tools
def test_the_temp_folders_sweep_claims_no_owner(tmp_path, monkeypatch, capsys):
    """B-8: dev14 said `Removed 1 temp file(s) an interrupted run left in ...` of a file it only
    knew by its name and age."""
    private = private_temp(tmp_path, monkeypatch)
    (private / "tw_0123456789abcdef.mie").write_bytes(b"x")
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, NAME, exif_entries=[DATE])
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0, out
    assert f"Removed 1 old temp file(s) named tw_* from {private}" in out, out
    assert "interrupted run" not in out, out


# --- round 41's m5: the time typed back to Delete OLD_TIFFs --------------------------------------

def test_delete_old_tiffs_refuses_a_time_that_is_no_clock_time(monkeypatch):
    """dev14: `99:99` passed (its distance to the clock came out negative) and the backups went."""
    from datetime import datetime
    now = datetime(2026, 12, 12, 23, 59)
    monkeypatch.setattr(ct, "datetime", type("D", (), {"now": staticmethod(lambda: now)}))
    monkeypatch.setattr(ct, "_ask_yes_no", lambda *a, **k: True)
    for typed, ok in (("99:99", False), ("24:00", False), ("23:60", False), ("-1:59", False),
                      ("23:59", True), ("0:00", True), ("23:58", True), ("23:56", False),
                      ("12:00", False), ("2359", False), ("", False)):
        monkeypatch.setattr(ct, "_ask", lambda *a, **k: typed)
        assert ct._purge_confirm() is ok, typed


# --- round 44's m3: two photos x.tif and x_<date>_<time>.tif --------------------------------------

@need_tools
def test_restore_puts_back_two_photos_whose_names_differ_by_a_stamp(tmp_path, monkeypatch,
                                                                    capsys):
    """Case s2 of round 44's checker: two different photos, compressed normally; each backup has
    its own copy in place. dev14 kept both ("more than one backup claims x.tif")."""
    from test_audit_round44 import restore
    folder = tmp_path / ROUTES["pct"]
    a = make_tif(folder, "x [1].tif", exif_entries=[DATE])
    b = make_tif(folder, "x [1]_20190815_143000.tif", exif_entries=[DATE])
    before = {a.name: md5(a), b.name: md5(b)}
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0 and (folder / "OLD_TIFFs" / b.name).is_file(), out
    t = ct._restore_targets(folder, sorted((folder / "OLD_TIFFs").iterdir()))
    assert {k.name: v.name for k, v in t.items()} == {a.name: a.name, b.name: b.name}
    ok, out, _asked = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and "claims" not in out, out
    assert {p.name: md5(p) for p in (a, b)} == before, out


# --- round 45's m4: the purge and a camera TIFF rewritten with --generate-thumbnail ---------------

@need_tools
def test_delete_old_tiffs_lets_go_of_a_camera_tiff_rewritten_with_a_thumbnail(tmp_path,
                                                                              monkeypatch, capsys):
    """dev14: compress mode 9 replaced the camera's unmarked thumbnail (OK [thumb replaced]), and
    the purge kept the backup for ever: PIXEL_DIFF page 1 (its rule read the marked half only)."""
    from test_audit_round40 import purge
    from test_audit_round45 import CAMERA_PAGE_TAGS, two_pages
    folder = tmp_path / ROUTES["pct"]
    two_pages(folder, (120, 160), extratags=CAMERA_PAGE_TAGS)
    rc, out = compress(folder, monkeypatch, capsys, "9", "--generate-thumbnail")
    assert rc == 0 and "thumb replaced" in out, out
    assert purge(monkeypatch, folder) is True
    out = capsys.readouterr().out
    assert "DELETED" in out, out
    assert not (folder / "OLD_TIFFs").exists(), out


@need_tools
def test_delete_old_tiffs_keeps_a_backup_whose_small_page_is_no_thumbnail(tmp_path, monkeypatch,
                                                                          capsys):
    """A guard: a small unmarked page holding a tag of its own (a document page's Software) is no
    thumbnail by the one rule; a copy without it keeps the backup."""
    from test_audit_round40 import purge
    from test_audit_round45 import two_pages
    folder = tmp_path / ROUTES["pct"]
    two_pages(folder, (120, 160), extratags=[(305, "s", 0, "ScanApp 1.0", True)])
    rc, out = compress(folder, monkeypatch, capsys, "9")
    assert rc == 0, out
    copy = folder / NAME
    page0 = tw.tiffraw.read_structure(str(copy))
    assert len(page0.pages) == 2
    # the copy loses page 1 (as a --generate-thumbnail that ignored the rule would)
    subprocess.run(["magick", f"{copy.name}[0]", "-compress", "zip", "one.tif"], cwd=folder,
                   check=True)
    os.replace(folder / "one.tif", copy)
    purge(monkeypatch, folder)
    out = capsys.readouterr().out
    assert (folder / "OLD_TIFFs" / NAME).is_file(), out


# --- round 46's m2: a double fault and a float pair --------------------------------------------

@need_tools
def test_a_float_pair_is_kept_when_tiffraw_is_blind_and_a_reading_fails(tmp_path, monkeypatch,
                                                                        capsys):
    """Round 46's checker: tiffraw cannot read either file and the FIRST exiftool layout read of
    each fails, the later ones succeed. dev14: `True, IDENTICAL` on the float32 pair dev11 wrote
    -- the gate re-read the layouts and never looked at their format."""
    from test_audit_round46 import float_tiff
    folder = tmp_path / ROUTES["pct"]
    float_tiff(folder)
    with monkeypatch.context() as m:
        m.setattr(tw, "layout_has_float", lambda pages: False, raising=False)
        rc, out = compress(folder, m, capsys, 9)
    assert rc == 0, out
    backup, src = folder / "OLD_TIFFs" / NAME, folder / NAME
    real = ct._tiff_sample_layout
    seen = set()

    def flaky(path):
        if str(path) not in seen:
            seen.add(str(path))
            return None
        return real(path)
    monkeypatch.setattr(tw, "tiff_has_float_page", lambda p: None)
    monkeypatch.setattr(ct, "_tiff_sample_layout", flaky)
    match, detail = ct._compare_tiff_metadata(backup, src)
    assert match is False and detail.startswith("FLOAT_SAMPLES"), detail


# --- the padded 16 -> 8 conversion: the backends' two source gates ---------------------------------

@need_tools
def test_the_padded_conversion_refuses_a_float_source(tmp_path):
    """float16 reads as 16-bit to magick, and its compare cannot prove float values (round 46's
    note): never rewritten."""
    from test_audit_round46 import float_tiff
    src = float_tiff(tmp_path / ROUTES["pct"], dtype="float16")
    before = md5(src)
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == "float_refused", r
    assert md5(src) == before and not r.tmp8.exists()
    assert ct._padded_outcome(r.status, r.error)[0].startswith("    SKIPPED: floating-point")


@need_tools
def test_the_padded_conversion_refuses_a_damaged_deflate_source(tmp_path):
    """Round 45's note: the conversion never checked its Deflate source (compress does since
    round 45, D-3): magick decodes such a file with exit 0, other pixels, silently."""
    import tiffgen
    from test_audit_round55b import DEFLATE, flipped, padded
    src = tmp_path / ROUTES["pct"] / "p.tif"
    src.parent.mkdir(parents=True)
    tiffgen.write(src, padded(**DEFLATE))       # padded: a real one is refused for that first
    b = bytearray(src.read_bytes())
    flipped(b)
    src.write_bytes(b)
    before = md5(src)
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == "source_damaged" and "a strip" in (r.error or ""), r
    assert md5(src) == before and not r.tmp8.exists()
    assert "source_damaged" in ct._PADDED_FAILED_STATUSES
