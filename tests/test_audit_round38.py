"""Audit round 38 (3.4.0-dev4, R2 part 2 of the audit fixes): three-state reads, and the `[ ]`
twin, end to end with the real tools and REAL access-denied reads.

38.1 A read that failed was a "no": os.path.exists / isfile say False on an error (pathlib's
     exists / is_file RAISE it up to Python 3.13). Where that "no" let a file be written
     over, moved or deleted, or a copy be dropped, the code now asks tw.presence ("file",
     "other", "absent", "unknown") or tw.source_state, and tw.is_read_only says None.
     - mode 8: a source that cannot be read at the worker's gate keeps its verified copy,
       named (owner's decision 42) -- it was "the original is gone" and the copy was dropped;
     - modes 0/9 and the copy modes never write onto a destination they cannot read;
     - Restore: a compressed twin, or a place, that cannot be read is said and left;
     - Delete OLD_TIFFs: a parent copy, a timestamped sibling or a backup folder that cannot
       be read keeps the backup;
     - the padded conversion never renames an original onto an OLD_PADDED name it cannot read.
38.2 ImageMagick globs `[...]` in a file name: `a[1].tif` matches `a1.tif`, `0014 [FINAL].tif`
     matches `0014 F.tif`, and a PLAIN path globs too when the literal name does not exist.
     Reproduced (ImageMagick 7.1.2-27) for a MISSING literal: the page counters count the
     twin. Every gate that decides a replace or a delete fails closed. Pinned here; no code
     change this round (tw.magick_input is the owner's call).

The access-denied reads are real (icacls: this user denied ReadAttributes on the file and
ListDirectory on its folder; os.stat raises WinError 5). Every path is hostile (Japanese,
[ ], a space, parentheses, '%'); fixtures are written under a plain name and renamed.
"""

import ctypes
import hashlib
import os
import shutil
import subprocess
import sys
from ctypes import wintypes
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import wizard as convert_tiff  # noqa: E402
from tiff_workflow.wizard import ToolConfig  # noqa: E402
from backends import allow_read, deny_read  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
needs_tools = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")
pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Windows access control")

HOSTILE = "190815_Film_伊豆沼_夏 [FINAL] 100%off (x)"
VICTIM = "0014_14 (2).tif"
OTHER = "0015_15 (3).tif"


def make_tiff(folder: Path, name: str, seed=1, size=(40, 56), pages=1, compression=None) -> Path:
    """An 8-bit RGB TIFF named `name` (`pages` pages of their own pixels; uncompressed unless
    `compression`), written under a plain name and renamed."""
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"_fixture_{seed}_{os.getpid()}.tif"
    rng = np.random.default_rng(seed)
    with tifffile.TiffWriter(str(tmp)) as w:
        for _ in range(pages):
            w.write(rng.integers(0, 255, size=(*size, 3), dtype=np.uint8), photometric="rgb",
                    compression=compression)
    final = folder / name
    os.replace(tmp, final)
    return final


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def pixels(path, page=0):
    with tifffile.TiffFile(str(path)) as tf:
        return tf.pages[page].asarray().tobytes()


def in_process(module, args, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    rc = module.main([str(a) for a in args])
    return rc, capsys.readouterr().out


def _wrap(monkeypatch, module, name, before=None, after=None):
    """`module.name` runs `before(*args)` first and `after(result, *args)` after the real step."""
    real = getattr(module, name)

    def wrapped(*a, **k):
        if before:
            before(*a)
        result = real(*a, **k)
        if after:
            after(result, *a)
        return result
    monkeypatch.setattr(module, name, wrapped)


@pytest.fixture
def lib(tmp_path):
    folder = tmp_path / HOSTILE / "NORITSU"
    return folder, make_tiff(folder, VICTIM, seed=1), make_tiff(folder, OTHER, seed=2)


# --- 38.1 in the backend, real tools ------------------------------------------------------------

@needs_tools
def test_mode8_a_source_that_cannot_be_read_at_the_gate_keeps_its_verified_copy(
        tmp_path, lib, monkeypatch, capsys):
    """Until round 38 the worker asked os.path.exists: a source it could not read was "the
    original is gone", the result failed its gate and _move_staged DROPPED the verified copy."""
    folder, victim, other = lib
    before, old = md5(victim), pixels(victim)
    denied = []

    def deny_after_the_zip_check(result, path, *a):
        if os.path.basename(str(path)).endswith(VICTIM) and not denied:
            deny_read(victim)
            denied.append(victim)

    _wrap(monkeypatch, tw, "zip_integrity", after=deny_after_the_zip_check)
    _wrap(monkeypatch, cz, "_move_staged", before=lambda *a: [allow_read(p) for p in denied])
    try:
        rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder.parent, "--workers", 1],
                             tmp_path, monkeypatch, capsys)
    finally:
        for p in denied:
            allow_read(p)
    assert denied, "the gate was never reached"
    assert rc == 1, out
    line = next((ln for ln in out.splitlines() if "ERROR (the original cannot be read now" in ln), None)
    assert line and "the original is gone" not in out, out
    kept = Path(line.rsplit(" | ", 1)[1])
    assert kept.exists() and pixels(kept) == old, "the kept copy is not the photo"
    assert md5(victim) == before, "the source was touched"
    assert "Adobe Deflate" in subprocess.run(
        ["exiftool", "-@", "-"], input=f"-charset\nfilename=utf8\n-s3\n-IFD0:Compression\n{other}\n".encode("utf-8"),
        capture_output=True, timeout=120).stdout.decode("utf-8"), "the other file was compressed"


@needs_tools
def test_mode1_never_writes_onto_a_copy_it_cannot_read(tmp_path, lib, monkeypatch, capsys):
    """Mode 1 writes ZIP/x.tif. An earlier ZIP/x.tif that cannot be read: os.path.exists said
    False, so no "SKIP (exists)" and magick wrote straight onto it."""
    folder, victim, other = lib
    place = make_tiff(folder / "ZIP", VICTIM, seed=7)       # an earlier copy, edited since
    src_md5, place_md5 = md5(victim), md5(place)
    deny_read(place)
    try:
        rc, out = in_process(cz, ["--mode", 1, "--input-dir", folder, "--workers", 1],
                             tmp_path, monkeypatch, capsys)
    finally:
        allow_read(place)
    assert rc == 1, out
    assert f"ERROR ({tw.UNREADABLE_DESTINATION}) | {VICTIM} | {place}" in out, out
    assert md5(place) == place_md5, "the earlier copy was written over"
    assert md5(victim) == src_md5
    assert (folder / "ZIP" / OTHER).exists(), "the other file of the folder was compressed"


@needs_tools
def test_mode8_landing_says_a_read_only_attribute_it_could_not_read(tmp_path, lib, monkeypatch, capsys):
    """_move_staged: the swap goes on (owner's decision), the line says so."""
    folder, victim, other = lib
    real = tw.is_read_only
    monkeypatch.setattr(tw, "is_read_only",
                        lambda p: None if os.path.basename(p) == VICTIM else real(p))
    rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder.parent, "--workers", 1],
                         tmp_path, monkeypatch, capsys)
    assert rc == 0, out
    assert f"[read-only not checked] | {VICTIM} - the original's read-only attribute could not " \
           f"be read before the swap" in out, out
    assert "[read-only not checked] | " + OTHER not in out


def make_jpeg(path: Path, plain: Path):
    """A camera JPEG (Fuji EXIF), made in the plain folder `plain` and copied to `path`."""
    plain.mkdir(parents=True, exist_ok=True)
    tmp = plain / "_fixture.jpg"
    subprocess.run(["magick", "-size", "16x16", "xc:gray", str(tmp)], check=True,
                   capture_output=True, timeout=120)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-EXIF:Make=FUJIFILM",
                    "-EXIF:Model=FinePixS5Pro", str(tmp)], check=True, capture_output=True,
                   timeout=120)
    shutil.copy2(tmp, path)
    tmp.unlink()


@needs_tools
def test_copy_exif_in_place_says_a_read_only_attribute_it_could_not_read(tmp_path, lib,
                                                                         monkeypatch, capsys):
    from tiff_workflow import copy_exif_to_tiff as cx
    folder, victim, other = lib
    os.remove(other)
    make_jpeg(victim.with_suffix(".jpg"), tmp_path / "plain")
    monkeypatch.setattr(tw, "is_read_only", lambda p: None)
    rc, out = in_process(cx, ["--input-dir", folder, "--compress-zip", "--workers", 1],
                         tmp_path, monkeypatch, capsys)
    assert rc == 0, out
    assert f"[read-only not checked] | {VICTIM} - the TIFF's read-only attribute could not be " \
           f"read before the swap: the new file is not read-only" in out, out


# --- 38.1 in the wizard --------------------------------------------------------------------------

@pytest.fixture
def plain_screen(monkeypatch):
    monkeypatch.setattr(convert_tiff, "RICH_AVAILABLE", False)


def test_restore_a_twin_that_cannot_be_read_is_said_and_left(tmp_path, capsys, plain_screen):
    """Path.is_file RAISED PermissionError up to Python 3.13 (the Restore stopped there) and
    says False from 3.14 ("no twin", silent)."""
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    restored = make_tiff(cam, "x (1).tiff", seed=1)
    twin = make_tiff(cam, "x (1).tif", seed=1)
    twin_md5 = md5(twin)
    deny_read(twin)
    try:
        moved = convert_tiff._move_compressed_twin_aside(restored)
    finally:
        allow_read(twin)
    assert moved == 0
    assert md5(twin) == twin_md5 and not (cam / "ZIP").exists()
    assert ("KEPT BESIDE IT (cannot read it): x (1).tif -- not checked against the restored "
            "x (1).tiff") in capsys.readouterr().out


@needs_tools
def test_restore_never_moves_the_twin_onto_a_zip_name_it_cannot_read(tmp_path, capsys, plain_screen):
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    restored = make_tiff(cam, "x (1).tiff", seed=1)
    twin = make_tiff(cam, "x (1).tif", seed=1)
    taken = make_tiff(cam / "ZIP", "x (1).tif", seed=9)
    twin_md5, taken_md5 = md5(twin), md5(taken)
    deny_read(taken)
    try:
        moved = convert_tiff._move_compressed_twin_aside(restored)
    finally:
        allow_read(taken)
    assert moved == 0
    assert md5(twin) == twin_md5 and md5(taken) == taken_md5
    assert sorted(os.listdir(cam / "ZIP")) == ["x (1).tif"]
    assert "KEPT BESIDE IT (cannot read" in capsys.readouterr().out


def test_undo_never_moves_a_backup_onto_a_place_it_cannot_read(tmp_path, capsys, monkeypatch,
                                                              plain_screen):
    """"Move all back" without overwrite: dest.exists() raised up to 3.13 and said False from
    3.14 -- and _safe_move REPLACES its target."""
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    backup = make_tiff(cam / "OLD_TIFFs", "p (1).tif", seed=1)
    place = make_tiff(cam, "p (1).tif", seed=2)
    backup_md5, place_md5 = md5(backup), md5(place)
    denied = []

    def answer(prompt=""):
        if "Move all" in prompt:
            deny_read(place)        # after the listing: the folder cannot be listed from here
            denied.append(place)
            return "y"
        return "n"
    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(convert_tiff, "step_folder", lambda cfg, *a, **k: cam)
    try:
        ok = convert_tiff.run_undo_old_tiffs(SimpleNamespace(config=ToolConfig()))
    finally:
        allow_read(place)
    assert denied and ok is False
    assert md5(place) == place_md5 and md5(backup) == backup_md5
    assert "FAILED: p (1).tif -- cannot read p (1).tif in the parent folder: left in OLD_TIFFs" \
        in capsys.readouterr().out


def test_undo_counts_a_backup_it_cannot_read_and_says_it(tmp_path, capsys, monkeypatch, plain_screen):
    """"Move all back" counted with Path.is_file, which raised up to 3.13 before anything was
    moved (checker N-2). A double on os.stat: a real deny hides the backup from the listing."""
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    backup = make_tiff(cam / "OLD_TIFFs", "p (1).tif", seed=1)
    other = make_tiff(cam / "OLD_TIFFs", "q (2).tif", seed=3)
    place = make_tiff(cam, "p (1).tif", seed=2)
    make_tiff(cam, "q (2).tif", seed=4)
    backup_md5, place_md5, other_md5 = md5(backup), md5(place), md5(other)
    real_stat = os.stat

    def stat(p, *a, **k):
        if os.path.normcase(os.fspath(p)).endswith(os.path.normcase(os.path.join("OLD_TIFFs", "p (1).tif"))):
            raise PermissionError(13, "Access is denied", os.fspath(p))
        return real_stat(p, *a, **k)
    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr("builtins.input", lambda prompt="": "y" if "Move all" in prompt else "n")
    monkeypatch.setattr(convert_tiff, "step_folder", lambda cfg, *a, **k: cam)
    ok = convert_tiff.run_undo_old_tiffs(SimpleNamespace(config=ToolConfig()))
    monkeypatch.undo()
    out = capsys.readouterr().out
    assert ok is False and "with 2 TIFF(s)" in out, out
    assert "FAILED: p (1).tif -- cannot read it: left in OLD_TIFFs" in out, out
    assert md5(backup) == backup_md5 and md5(place) == place_md5 and md5(other) == other_md5


def test_purge_compares_with_the_counterpart_it_cannot_read_not_the_next_name(tmp_path):
    """_purge_counterpart passed over a same-name file it could not read for the next name."""
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    backup = make_tiff(cam / "OLD_TIFFs", "p (1).tiff", seed=1)
    same = make_tiff(cam, "p (1).tiff", seed=2)
    make_tiff(cam, "p (1).tif", seed=1)
    deny_read(same)
    try:
        assert convert_tiff._purge_counterpart(backup) == same
        verdict = convert_tiff._purge_verdict((backup, same, 0))
    finally:
        allow_read(same)
    assert verdict == (backup, same, "the parent copy cannot be read")


def test_purge_keeps_a_base_backup_whose_folder_cannot_be_listed(tmp_path, capsys, plain_screen):
    """_stamped_sibling read a listing that failed as "no timestamped sibling" and the base
    backup went."""
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    base = make_tiff(cam / "OLD_TIFFs", "p (1).tif", seed=1)
    stamped = make_tiff(cam / "OLD_TIFFs", "p (1)_20260805_101500.tif", seed=3)
    parent = make_tiff(cam, "p (1).tif", seed=1)
    checked = {(base, parent): (convert_tiff._size_and_time(base), convert_tiff._size_and_time(parent))}
    deny_read(stamped)          # ListDirectory denied on OLD_TIFFs
    try:
        deleted, kept, failed = convert_tiff._purge_delete(cam, [cam / "OLD_TIFFs"],
                                                           [(base, parent, 0)], checked)
    finally:
        allow_read(stamped)
    assert deleted == 0 and kept == [base] and failed == 0 and base.exists()
    assert "KEPT (not checked: " in capsys.readouterr().out


def test_purge_a_timestamped_sibling_that_cannot_be_read_still_keeps_its_base(tmp_path, monkeypatch):
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    base = make_tiff(cam / "OLD_TIFFs", "p (1).tif", seed=1)
    stamped = make_tiff(cam / "OLD_TIFFs", "p (1)_20260805_101500.tif", seed=3)
    """A sibling the folder lists and os.stat cannot describe (the real ACL cannot do that: it
    denies the listing too). os.path.isfile said False and the base backup went."""
    real_stat, real_isfile = os.stat, os.path.isfile

    def denied(p):
        return isinstance(p, (str, os.PathLike)) and os.fspath(p).endswith(stamped.name)

    def stat(p, *a, **k):
        if denied(p):
            raise PermissionError(13, "Access is denied (test)", os.fspath(p))
        return real_stat(p, *a, **k)
    # what the system answers for such a file: stat raises, isfile (native since 3.12) says False
    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(os.path, "isfile", lambda p: False if denied(p) else real_isfile(p))
    assert convert_tiff._stamped_sibling(base) == stamped.name


def test_padded_never_renames_onto_an_old_padded_name_it_cannot_read(tmp_path, capsys, plain_screen):
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    original = make_tiff(cam, "p (1).tif", seed=1)
    earlier = make_tiff(cam / "OLD_PADDED", "p (1).tif", seed=2)
    tmp8 = make_tiff(tmp_path / "stg [x]", "p (1).tif", seed=3)
    o_md5, e_md5 = md5(original), md5(earlier)
    r = convert_tiff.PaddedResult("p (1).tif", cam, "ok", 1000, 10, 99.0, True, None, tmp8)
    failed = []
    deny_read(earlier)
    try:
        landed = convert_tiff._finalize_padded(1, 1, r, failed)
    finally:
        allow_read(earlier)
    assert landed is False and md5(original) == o_md5 and md5(earlier) == e_md5
    assert failed and "cannot read p (1).tif" in failed[0][1], failed


# --- 38.2: the `[ ]` twin -- reproduced for a MISSING literal, pinned --------------------------

def _lock(path):
    """Open `path` with no sharing (another program holding it): every other open fails."""
    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = wintypes.HANDLE
    h = k32.CreateFileW(str(path), 0x80000000, 0, None, 3, 0x80, None)
    assert h not in (None, wintypes.HANDLE(-1).value), ctypes.get_last_error()
    return lambda: k32.CloseHandle(h)


# (literal, glob twin): ImageMagick GLOBS `[...]` in a file name -- `a[1].tif` matches `a1.tif`,
# `0014 [FINAL].tif` matches `0014 F.tif` -- and a PLAIN path globs too when the literal name
# does not exist. (It never strips `[1]` out of the middle of a name: `a.tif` is no twin.)
GLOB_TWINS = [("a[1].tif", "a1.tif"), ("0014 [FINAL].tif", "0014 F.tif")]


@needs_tools
@pytest.mark.parametrize("names", GLOB_TWINS, ids=["a[1]", "[FINAL]"])
@pytest.mark.parametrize("how", ["normal", "locked", "denied", "missing"])
def test_the_glob_twin_of_a_bracketed_name(tmp_path, how, names, plain_screen):
    """38.2, the real behaviour (the backends' counter is fixed since round 53, tw.magick_input):
    the literal has 1 page of 30x20, its glob twin 2 pages of 30x25.
    - normal: every reader reads the literal;
    - locked / denied: the page counters fail, never the twin;
    - MISSING: tw.tiff_page_count refuses (until round 53 it counted the TWIN's pages, as the
      wizard's _tiff_page_count still does -- a wrong message at worst);
    - every gate that decides a replace or a delete fails closed in every state: pixels
      (through a bracket-free alias), the dimensions (same alias), tiffraw's zip integrity.
    Both are ZIP TIFFs and `ref` is a copy of the twin: a gate that read the twin would say
    "sound" / "identical"."""
    literal_name, twin_name = names
    d = tmp_path / HOSTILE
    lit = make_tiff(d, literal_name, seed=1, size=(20, 30), compression="adobe_deflate")
    twin = make_tiff(d, twin_name, seed=2, size=(25, 30), pages=2, compression="adobe_deflate")
    ref = tmp_path / "ref" / "ref.tif"
    ref.parent.mkdir()
    shutil.copyfile(twin, ref)
    assert tw.pixel_identical(str(twin), str(ref)), "the fixture: ref IS a copy of the twin"
    assert tw.zip_integrity(str(twin)) is True, "the fixture: the twin is a sound ZIP TIFF"
    release = lambda: None  # noqa: E731
    if how == "locked":
        release = _lock(lit)
    elif how == "denied":
        deny_read(lit)
        release = lambda: allow_read(lit)  # noqa: E731
    elif how == "missing":
        lit.unlink()
    try:
        pc, wpc = tw.tiff_page_count(str(lit)), convert_tiff._tiff_page_count(lit)
        if how == "normal":
            assert (pc.ok, pc.count, wpc) == (True, 1, 1)
            assert convert_tiff._tiff_dimensions(lit) == (30, 20)
            assert tw.zip_integrity(str(lit)) is True
        elif how == "missing":
            assert not pc.ok, "never the twin's pages"
            assert wpc == 2, "the wizard counts the twin (pinned)"
        else:
            assert not pc.ok and wpc is None
        assert tw.pixel_identical(str(lit), str(ref)) is False
        assert convert_tiff._compare_tiff_metadata(lit, ref)[0] is False
        if how != "normal":
            assert tw.zip_integrity(str(lit)) is False
            assert convert_tiff._tiff_dimensions(lit) == (None, None)
    finally:
        release()


@needs_tools
@pytest.mark.parametrize("twin_is_the_copy", [True, False])
def test_restore_twin_with_a_final_name_is_judged_on_its_own_pixels(tmp_path, capsys, plain_screen,
                                                                   twin_is_the_copy):
    """`0014 [FINAL].tif` with `0014 F.tif` beside it: `[FINAL]` is a glob of one letter, and a
    spec with a `[n]` selector reads the glob match (AGENTS.md, tool traps). The wizard's compare
    goes through a bracket-free alias: the twin is judged on its OWN pixels."""
    cam = tmp_path / "伊豆沼 [FINAL] 50%"
    restored = make_tiff(cam, "0014 [FINAL].tiff", seed=1)
    if twin_is_the_copy:
        twin = make_tiff(cam, "0014 [FINAL].tif", seed=1)
        decoy = make_tiff(cam, "0014 F.tif", seed=5)
    else:
        twin = make_tiff(cam, "0014 [FINAL].tif", seed=5)
        decoy = make_tiff(cam, "0014 F.tif", seed=1)
    twin_md5, decoy_md5 = md5(twin), md5(decoy)
    moved = convert_tiff._move_compressed_twin_aside(restored)
    out = capsys.readouterr().out
    assert md5(decoy) == decoy_md5 and decoy.exists()
    if twin_is_the_copy:
        assert moved == 1 and md5(cam / "ZIP" / "0014 [FINAL].tif") == twin_md5, out
        assert "MOVED ASIDE: 0014 [FINAL].tif -> ZIP" in out
    else:
        assert moved == 0 and md5(twin) == twin_md5, out
        assert "KEPT BESIDE IT: 0014 [FINAL].tif -- not the compressed copy" in out
