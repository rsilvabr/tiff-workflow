"""Audit round 52 (3.4.0-dev18): the wizard's aliases, relative folders, exclude folders -- and
what earlier rounds' checkers left for it.

- F4: a photo with `[ ]` in its path on another volume than %TEMP% was COPIED whole to %TEMP%
  before ImageMagick read it (Delete OLD_TIFFs, Restore, Diagnose, the padded conversion). The
  alias is now a hard link on the photo's own volume; a volume that cannot hold one keeps the copy
  and says so once. `{a,b}` in a name is a glob for ImageMagick too, and gets an alias.
- round 49's m1: another run swept the new alias folder before its lock was there.
- F-2: the folders typed on the wizard's screens are kept absolute. F-5: Exclude folders that the
  backend would refuse. F-4: a key no row shows leaves the workflow.
- round 43's m2, m3: Ctrl+C while the backend is stopped, and while its lines are printed.
- round 50's m4, round 51's m1, n1, n5, n8.

Every fixture in a hostile folder (Japanese, [ ], a space, '%').
"""

import os
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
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

import review_golden as rg  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round51 import (HOSTILE, NAME, add_camera_jpeg, copy_exif_in_process,  # noqa: E402
                                junction, make_tif, stamp, windows_only)
from test_audit_round51 import subst_letter  # noqa: E402,F401  (a fixture)
from test_review_screen import UIS, _arg, _compress, _row_number, _Seq  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

SECOND_VOLUME = os.environ.get("TW_SECOND_VOLUME", "")


# --- F4: the aliases ---------------------------------------------------------------------------

@pytest.fixture
def fresh_aliases(monkeypatch):
    """The wizard's alias state as a new process has it; its folders removed after the test."""
    monkeypatch.setattr(ct, "_magick_alias_dir", None)
    for name, empty in (("_magick_alias_folders", []), ("_magick_alias_volumes", {}),
                        ("_magick_alias_copy_said", set()), ("_magick_alias_sources", {})):
        monkeypatch.setattr(ct, name, empty, raising=False)
    monkeypatch.setattr(ct.atexit, "register", lambda *a, **k: None)
    yield
    ct._remove_alias_folder()


@pytest.fixture
def other_volume(tmp_path):
    """A hostile folder of photos on another volume than %TEMP%."""
    if not SECOND_VOLUME:
        pytest.skip("TW_SECOND_VOLUME (a folder on another volume) not set")
    base = Path(SECOND_VOLUME) / f"r52_{os.getpid()}_{tmp_path.name}"
    folder = base / HOSTILE
    folder.mkdir(parents=True)
    if os.stat(folder).st_dev == os.stat(tempfile.gettempdir()).st_dev:
        shutil.rmtree(base)
        pytest.skip("TW_SECOND_VOLUME is on the volume of the temp folder")
    yield folder
    for p in base.rglob("*"):
        if p.is_file():
            os.chmod(p, 0o666)
    shutil.rmtree(base)


def photo(path: Path, width: int, pages=1) -> Path:
    """A 16-bit padded RGB TIFF `width` px wide (page 1: width + 1), built under a plain name."""
    path.parent.mkdir(parents=True, exist_ok=True)
    plain = path.parent / f"plain_{width}.part"
    with tifffile.TiffWriter(str(plain)) as t:
        for k in range(pages):
            a = np.random.default_rng(width).integers(0, 256, (16, width + k, 3), "uint16") * 257
            t.write(a.astype("uint16"), photometric="rgb", metadata=None)
    os.replace(plain, path)
    return path


@ct._scoped_magick_aliases
def width_read(path: Path, page: int) -> int:
    """The width of the page ImageMagick reads for the wizard's spec of `path` plus '[page]'."""
    r = subprocess.run(["magick", "identify", "-format", "%w", f"{ct._magick_spec(path)}[{page}]"],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return int(r.stdout)


TWINS = [("a[1] 50%.tif", "a1 50%.tif"), ("0014 [FINAL].tif", "0014 F.tif"),
         ("b{1,2}.tif", "b1.tif"), ("c[[]1].tif", "c[1].tif")]


def check_twins(folder: Path):
    """Each file of a pair whose first name is a glob that matches the second: both directions,
    both pages."""
    for n, (glob, twin) in enumerate(TWINS):
        a = photo(folder / glob, 20 + 4 * n, pages=2)
        b = photo(folder / twin, 60 + 4 * n, pages=2)
        assert [width_read(a, 0), width_read(a, 1)] == [20 + 4 * n, 21 + 4 * n], glob
        assert [width_read(b, 0), width_read(b, 1)] == [60 + 4 * n, 61 + 4 * n], twin
    # the folder's own name as the glob: another folder, the same file name
    a = photo(folder / "roll [1]" / NAME, 30, pages=2)
    b = photo(folder / "roll 1" / NAME, 90, pages=2)
    assert [width_read(a, 0), width_read(b, 0), width_read(a, 1), width_read(b, 1)] == [30, 90, 31, 91]


@need_tools
@pytest.mark.parametrize("folder", [HOSTILE, "夏 x"])
def test_f4_the_file_named_is_the_file_read_not_its_glob_twin(tmp_path, fresh_aliases, folder):
    """These reads decide whether a backup is deleted. dev17: in a folder without `[ ]` (where
    nothing else asks for an alias) `b{1,2}.tif[0]` read `b1.tif`. The second folder has no '%':
    with one in the path, its `%%` escape alone keeps the glob from matching."""
    check_twins(tmp_path / folder)


@need_tools
def test_f4_the_file_named_is_the_file_read_on_another_volume(other_volume, fresh_aliases):
    check_twins(other_volume)
    check_twins(other_volume.parent / "夏 x")


def copies_into_temp(monkeypatch):
    """Every whole-file copy whose destination is in %TEMP%."""
    made = []
    temp = os.path.normcase(os.path.abspath(tempfile.gettempdir()))
    for name in ("copyfile", "copy2"):
        real = getattr(shutil, name)

        def watched(src, dst, *a, real=real, **k):
            if os.path.normcase(os.path.abspath(str(dst))).startswith(temp):
                made.append(str(src))
            return real(src, dst, *a, **k)
        monkeypatch.setattr(shutil, name, watched)
    return made


@need_tools
@windows_only
def test_f4_no_photo_of_another_volume_is_copied_to_temp(other_volume, monkeypatch, fresh_aliases,
                                                         tmp_path, capsys):
    """Delete OLD_TIFFs' gate, Diagnose and the padded conversion, read-only photos with '%' and
    '[ ]': dev17 copied each one to %TEMP% for every gate."""
    from test_audit_round40 import purge
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    a = photo(other_volume / NAME, 64)
    os.chmod(a, stat.S_IREAD)
    assert cz.main(["--mode", "9", "--input-dir", str(other_volume), "--workers", "1"]) == 0
    backup = other_volume / "OLD_TIFFs" / NAME
    b = photo(other_volume / "padded [1] 50%.tif", 48)
    staging = tmp_path / "staging"
    staging.mkdir()
    capsys.readouterr()
    folders = []
    real = getattr(tw, "make_alias_folder", None)
    if real:
        monkeypatch.setattr(tw, "make_alias_folder",
                            lambda *a, **k: folders.append(real(*a, **k)) or folders[-1])
    copied = copies_into_temp(monkeypatch)
    assert ct._diagnose_file(b).status == "padded"
    assert ct._process_single_padded(b, staging).status == "ok"
    assert folders == []        # since audit round 56 the conversion needs no alias either
    assert ct._pages_identical(b, b, [(0, 0)]) == (True, "")        # the purge gate's compare does
    assert tw.is_read_only(str(backup)) is True
    assert ct._compare_tiff_metadata(backup, a)[0] is True
    assert tw.is_read_only(str(backup)) is True and tw.is_read_only(str(a)) is True
    assert copied == [], "whole photos were copied to %TEMP%"
    assert "no hard link can be made" not in capsys.readouterr().out
    # one folder in %TEMP%, one in the root of the photos' volume: hidden, empty between two
    # gates, and both gone when the wizard ends
    root = [Path(f) for f, _lock in folders if os.path.splitdrive(f)[0] == other_volume.drive]
    assert len(root) == 1 and str(root[0].parent) == tw.volume_root(other_volume)
    assert os.stat(root[0]).st_file_attributes & 0x2
    assert [p.name for p in root[0].iterdir()] == [tw.MAGICK_ALIAS_LOCK]
    purge(monkeypatch, other_volume)
    assert not backup.exists() and copied == []
    ct._remove_alias_folder()
    assert not any(Path(f).exists() for f, _lock in folders)
    assert tw.is_read_only(str(a)) is True


@need_tools
def test_f4_an_alias_is_no_tiff_to_a_folder_search(tmp_path, fresh_aliases):
    """The alias folder can stand in the root of a photo volume: a compress of `G:\\` or a
    jxl-photo run must not take a hard link there for a photo."""
    alias = ct._bracket_free_alias(photo(tmp_path / HOSTILE / NAME, 20))
    assert alias is not None and not tw.is_tiff_name(alias.name)
    assert alias.suffix.lower() not in (".tif", ".tiff", ".jxl", ".jpg")


@need_tools
def test_f4_a_volume_without_hard_links_is_copied_and_said_once(tmp_path, monkeypatch, capsys,
                                                               fresh_aliases):
    """FAT, exFAT: os.link fails. Two read-only photos: both read right, one NOTE, the copies
    gone, nothing left in the root."""
    made = []
    real = getattr(tw, "make_alias_folder", None)
    if real:
        monkeypatch.setattr(tw, "make_alias_folder",
                            lambda *a, **k: made.append(real(*a, **k)) or made[-1])

    def no_link(src, dst, **k):
        raise OSError(1, "Incorrect function")
    monkeypatch.setattr(ct.os, "link", no_link)
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    photos = [photo(tmp_path / HOSTILE / f"p [{n}] 50%.tif", 20 + n) for n in (1, 2)]
    for p in photos:
        os.chmod(p, stat.S_IREAD)
    try:
        assert [width_read(p, 0) for p in photos] == [21, 22]
        out = capsys.readouterr().out
        assert out.count("no hard link can be made") == 1, out
        temp = [Path(f) for f, _lock in made if Path(f).exists()]
        assert len(temp) == 1 and temp[0].parent == Path(tempfile.gettempdir())
        assert [p.name for p in temp[0].iterdir()] == [tw.MAGICK_ALIAS_LOCK]
        assert all(tw.is_read_only(str(p)) for p in photos)
    finally:
        for p in photos:
            os.chmod(p, 0o666)


@windows_only
def test_f4_the_root_of_a_subst_letter_and_of_a_junction_is_the_volumes(tmp_path, subst_letter):  # noqa: F811
    """Never a folder of photos: the root of a `subst` letter is one."""
    roll = tmp_path / HOSTILE
    make_tif(roll)
    letter = subst_letter(roll)
    link = junction(roll, tmp_path / "link [1]")
    want = os.path.splitdrive(str(tmp_path))[0].lower() + "\\"
    for folder in (letter, str(link), str(roll)):
        assert tw.volume_root(os.path.join(folder, NAME)).lower() == want


@windows_only
def test_f4_a_killed_wizards_folder_in_the_root_is_swept(tmp_path, monkeypatch, fresh_aliases):
    """By the next wizard that reads a photo of that volume, and by a backend whose input is on
    it; a live wizard's folder stays."""
    root = tmp_path / "volume root 夏 [1]"
    temp = tmp_path / "temp"
    root.mkdir()
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(tw, "volume_root", lambda p: str(root))

    def killed(name):
        d = root / (tw.MAGICK_ALIAS_PREFIX + name)
        d.mkdir()
        (d / tw.MAGICK_ALIAS_LOCK).write_bytes(b"")
        os.link(make_tif(tmp_path / "roll", f"{name}.tif"), d / ("0a" * 16 + "_x.alias"))
        return d
    live, lock = tw.make_alias_folder(root, hidden=True)
    try:
        dead = killed("dead1")
        lines = []
        tw.report_temp_sweep(lines.append, False, [str(root / "in")])
        assert not dead.exists() and Path(live).is_dir()
        assert len([ln for ln in lines if ln.startswith("Removed 1 old ImageMagick alias")
                    and ln.endswith(str(root))]) == 1, lines
        dead = killed("dead2")
        assert ct._alias_folder_on_volume(str(root)) is not None
        assert not dead.exists() and Path(live).is_dir()
    finally:
        lock.close()


@windows_only
def test_49m1_a_new_alias_folder_is_not_swept_before_its_lock_is_there(tmp_path, monkeypatch,
                                                                       fresh_aliases):
    """Round 49's m1: between mkdtemp and the lock another run saw an empty folder without a lock
    and removed it; every alias was then None until the wizard was restarted."""
    monkeypatch.setattr(tempfile, "tempdir", str(tmp_path))
    real = tempfile.mkdtemp

    def mkdtemp(*a, **k):
        made = real(*a, **k)
        tw.sweep_alias_folders()
        assert os.path.isdir(made), "another run's sweep removed the folder"
        return made
    monkeypatch.setattr(tempfile, "mkdtemp", mkdtemp)
    src = tmp_path / HOSTILE / NAME
    src.parent.mkdir()
    src.write_bytes(b"II*\0" + bytes(100))
    alias = ct._bracket_free_alias(src)
    assert alias is not None and alias.read_bytes() == src.read_bytes()
    # an old empty one is a dead run's
    old = tmp_path / (tw.MAGICK_ALIAS_PREFIX + "old")
    old.mkdir()
    monkeypatch.setattr(tw, "LEFTOVER_MIN_AGE_S", -1)
    tw.sweep_alias_folders()
    assert not old.exists()


# --- the fix pass (the round's checker, B1) ------------------------------------------------------
#
# The sweep deleted every file of a `magick_alias_*` folder, in a drive's root too, and the end of
# the wizard removed its folders with whatever was in them. Only what the wizard wrote goes now.

HEX = "0123456789abcdef" * 2


def aged(path, days=30):
    """Write and creation time `days` ago (the sweep asks both)."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.SetFileTime.argtypes = [wintypes.HANDLE] + [ctypes.c_void_p] * 3
    k.CloseHandle.argtypes = [wintypes.HANDLE]
    when = ctypes.c_ulonglong(int((time.time() - 86400 * days + 11644473600) * 1e7))
    handle = k.CreateFileW(str(path), 0x100, 7, None, 3, 0x02000000, None)
    assert k.SetFileTime(handle, ctypes.byref(when), None, ctypes.byref(when))
    k.CloseHandle(handle)
    return path


@pytest.fixture
def drive(tmp_path, monkeypatch):
    """A folder that stands for the root of the photos' drive, and a temp folder apart from it."""
    root, temp = tmp_path / "drive root 夏 [1] 50%", tmp_path / "temp"
    root.mkdir()
    temp.mkdir()
    monkeypatch.setattr(tempfile, "tempdir", str(temp))
    monkeypatch.setattr(tw, "volume_root", lambda p: str(root))
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    monkeypatch.chdir(tmp_path)
    return SimpleNamespace(root=root, temp=temp)


def alias_folder(parent, name="dead", lock=True):
    d = parent / (tw.MAGICK_ALIAS_PREFIX + name)
    d.mkdir()
    if lock:
        (d / ".in_use").write_bytes(b"")
    return d


def sweep(drive):
    lines = []
    tw.report_temp_sweep(lines.append, False, [str(drive.root / "in")])
    return "\n".join(lines)


@need_tools
@windows_only
@pytest.mark.parametrize("run, lock", [("compress", True), ("compress", False), ("copy-exif", False)])
def test_b1_a_run_never_deletes_a_photo_in_an_alias_folder(tmp_path, monkeypatch, capsys, drive,
                                                           run, lock):
    """The checker's three runs: an ordinary run over ANOTHER folder of the drive."""
    folder = alias_folder(drive.root, "x", lock)
    only_copy = aged(make_tif(folder, "IMG_0001 夏 [2].tif"))
    roll = tmp_path / HOSTILE
    make_tif(roll)
    before = only_copy.read_bytes()
    if run == "compress":
        assert cz.main(["--mode", "1", "--input-dir", str(roll), "--workers", "1"]) == 0
    else:
        add_camera_jpeg(roll)
        from tiff_workflow import copy_exif_to_tiff as cx
        assert cx.main(["--input-dir", str(roll), "--workers", "1"]) == 0
    out = capsys.readouterr().out + "".join(
        p.read_text(encoding="utf-8") for p in (tmp_path / "Logs").rglob("*.log"))
    assert only_copy.is_file() and only_copy.read_bytes() == before
    assert f"NOTE: {folder} " in out, out
    assert "Removed" not in out


@windows_only
def test_b1_the_end_of_the_wizard_leaves_what_it_did_not_make(tmp_path, drive, capsys,
                                                             fresh_aliases):
    """Photos put into the LIVE wizard's folder, one in a subfolder, and a junction: both folders
    (the drive's root, %TEMP%)."""
    lib = tmp_path / "lib"
    behind = make_tif(lib, "keep.tif")
    folders = [ct._alias_folder_on_volume(str(drive.root)), ct._new_alias_folder(drive.temp)]
    kept = []
    for f in folders:
        kept += [make_tif(f, NAME), make_tif(f / "sub", f"{HEX}_x.alias")]
        junction(lib, f / f"{HEX}_link.alias")
    empty = ct._new_alias_folder(drive.temp)
    ct._remove_alias_folder()
    out = capsys.readouterr().out
    for f in folders:
        assert f.is_dir() and f"NOTE: {f} " in out, out
        assert not (f / ".in_use").exists()
    assert all(p.is_file() for p in kept) and behind.is_file()
    assert not empty.exists() and str(empty) not in out


@windows_only
@pytest.mark.parametrize("where", ["root", "temp"])
def test_b1_only_the_names_the_wizard_writes_go(tmp_path, drive, where):
    """A killed wizard's real leftovers go, read-only links too, and their photos stay; every
    other file and folder stays, and the second run says it again."""
    folder = alias_folder(getattr(drive, where))
    photos = [make_tif(tmp_path / HOSTILE, f"p [{n}].tif") for n in (1, 2)]
    os.chmod(photos[1], stat.S_IREAD)
    ours = [folder / f"{HEX}_p ({n}).tif.alias" for n in (1, 2)] + [folder / "probe_link"]
    for photo_, alias in zip(photos, ours):
        os.link(photo_, alias)
    ours[2].write_bytes(b"")
    theirs = [make_tif(folder, name) for name in (
        "IMG_1.tif", "x.alias", HEX[:31] + "_x.alias", HEX.upper() + "_x.alias", "probe")]
    theirs.append(make_tif(folder / f"{HEX}_sub.alias", f"{HEX}_x.alias"))
    try:
        out = sweep(drive)
        assert [p for p in ours if p.exists()] == []
        assert [p for p in theirs if not p.is_file()] == []
        assert "Removed 2 old ImageMagick alias" in out and f"NOTE: {folder} " in out, out
        assert all(p.is_file() for p in photos) and tw.is_read_only(str(photos[1])) is True
        assert "Removed" not in sweep(drive) and f"NOTE: {folder} " in sweep(drive)
    finally:
        os.chmod(photos[1], 0o666)


@windows_only
@pytest.mark.parametrize("where", ["root", "temp"])
@pytest.mark.parametrize("fate", ["deleted", "replaced", "moved"])
def test_b1_an_alias_that_is_the_last_name_of_a_photo_stays(tmp_path, drive, where, fate):
    """The wizard was killed and the photo then deleted, saved anew by an editor, or moved on the
    same drive: only then has the link another name still, and goes."""
    folder = alias_folder(getattr(drive, where))
    src = make_tif(tmp_path / HOSTILE)
    pixels = src.read_bytes()
    alias = folder / f"{HEX}_0014.tif.alias"
    os.link(src, alias)
    if fate == "moved":
        src.rename(tmp_path / "moved.tif")
    else:
        src.unlink()
        if fate == "replaced":
            src.write_bytes(b"edited")
    out = sweep(drive)
    if fate == "moved":
        assert not folder.exists() and (tmp_path / "moved.tif").read_bytes() == pixels
        assert "NOTE" not in out
    else:
        assert alias.read_bytes() == pixels and f"NOTE: {folder} " in out, out


@windows_only
def test_b1_a_photo_deleted_while_it_is_read_keeps_its_last_name(tmp_path, drive, capsys,
                                                                fresh_aliases):
    """The release after each file and the end of the wizard: the link is kept and its folder
    named; an alias of a photo that is still there goes at once."""
    gone, there = make_tif(tmp_path / HOSTILE, "a [1].tif"), make_tif(tmp_path / HOSTILE, "b [1].tif")
    pixels = gone.read_bytes()

    @ct._scoped_magick_aliases
    def read():
        aliases = [ct._bracket_free_alias(p) for p in (gone, there)]
        gone.unlink()
        return aliases
    last, other = read()
    assert last.read_bytes() == pixels and not other.exists()
    ct._remove_alias_folder()
    assert last.read_bytes() == pixels
    assert f"NOTE: {last.parent} " in capsys.readouterr().out


@windows_only
def test_b1_an_older_versions_aliases_in_the_temp_folder(tmp_path, drive):
    """v3.3.0 wrote `<hex>_<name>.tif` for a link and for a copy, in %TEMP%: the copies go (they
    filled C:), a link that is the photo's last name stays. In a drive's root no version wrote
    such a name, nor a copy: kept there."""
    src = aged(make_tif(tmp_path / HOSTILE))
    folder = alias_folder(drive.temp)
    link, copy, new_copy = (folder / f"{HEX}_{n}" for n in ("link.tif", "copy.tif", "c.alias_copy"))
    os.link(src, link)
    for c in (copy, new_copy):
        shutil.copy2(src, c)
        os.chmod(c, stat.S_IREAD)
    src.unlink()
    root = alias_folder(drive.root)
    in_root = [make_tif(root, f"{HEX}_{n}") for n in ("copy.tif", "c.alias_copy")]
    out = sweep(drive)
    assert link.is_file() and not copy.exists() and not new_copy.exists()
    assert all(p.is_file() for p in in_root)
    assert f"NOTE: {folder} " in out and f"NOTE: {root} " in out, out


@windows_only
def test_b1_a_lock_that_is_not_the_wizards_and_a_linked_folder(tmp_path, drive):
    """A `.in_use` with something in it is nobody's lock: nothing of that folder is touched. A
    junction CALLED magick_alias_* is not entered."""
    folder = alias_folder(drive.root, lock=False)
    (folder / ".in_use").write_bytes(b"mine")
    src = make_tif(tmp_path / HOSTILE)
    os.link(src, folder / f"{HEX}_x.alias")
    lib = tmp_path / "lib"
    os.link(make_tif(lib), lib / f"{HEX}_x.alias")
    (lib / ".in_use").write_bytes(b"")
    link = junction(lib, drive.root / "magick_alias_link")
    out = sweep(drive)
    assert sorted(p.name for p in folder.iterdir()) == [".in_use", f"{HEX}_x.alias"]
    assert f"NOTE: {folder} " in out and str(link) not in out
    assert len(list(lib.iterdir())) == 3 and link.is_dir()


# --- F-2: typed folders are absolute -----------------------------------------------------------

@pytest.mark.parametrize("ui", UIS)
def test_f2_relative_output_and_staging_folders_are_saved_absolute(tmp_path, monkeypatch, ui):
    """dev17 saved `--output-dir flat_out`: the preset wrote below whatever folder it was started
    from (the Task Scheduler: System32)."""
    if ui == "rich":
        pytest.importorskip("rich")
    start = tmp_path / HOSTILE
    start.mkdir(exist_ok=True)
    monkeypatch.chdir(start)
    _r, _ran, _asked, cfg, _lib = _compress(
        tmp_path, monkeypatch, ui,
        ["1", '"flat out [1]"', _row_number("Staging folder", mode=2), r"..\stg 夏", "s",
         "nightly", "q"], mode=2)
    (line,) = cfg.config.presets["nightly"]["commands"]
    assert _arg(line, "--output-dir") == str(start / "flat out [1]")
    assert _arg(line, "--staging-dir") == str(tmp_path / "stg 夏")


def test_f2_the_staging_answer_and_a_remembered_relative_one(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    cfg = SimpleNamespace(config=ct.ToolConfig())
    assert ct._read_staging("stg [1]", cfg) == str(tmp_path / "stg [1]")
    assert ct._read_staging("-", cfg) == "" and ct._read_staging("", cfg) == ""
    cfg.config.last_staging = "old [2]"         # remembered by an earlier version
    assert ct._read_staging("", cfg) == str(tmp_path / "old [2]")


def test_f2_the_thumbnails_output_folder_stays_relative(monkeypatch):
    """There a relative folder is one next to each TIFF, on purpose."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr("builtins.input", lambda q="": "thumbs [s]")
    row = next(r for r in ct._REVIEW_ROWS if r.editor == "output_dir")
    wf = {"origin": "thumbnails"}
    assert ct._review_edit(SimpleNamespace(config=ct.ToolConfig()), wf, row, "")
    assert wf["output_dir"] == "thumbs [s]"


def manifest(folder, *rows):
    path = folder / "manifest 夏.csv"
    path.write_text("Source,Destination,Mode\n" + "\n".join(rows) + "\n", encoding="utf-8-sig")
    return path


@pytest.mark.parametrize("ui", ["plain", "rich"])
def test_f2_a_relative_path_in_a_manifest_is_read_from_its_own_folder(tmp_path, monkeypatch, capsys,
                                                                      ui):
    """Owner's answer Q17: as jxl-photo. dev17 read it from the folder the wizard was started in."""
    if ui == "rich":
        pytest.importorskip("rich")
    monkeypatch.setattr(ct, "RICH_AVAILABLE", ui == "rich")
    home, started = tmp_path / HOSTILE, tmp_path / "System32"
    for folder in (home / "Lib [1]", started / "Lib [1]"):
        folder.mkdir(parents=True)
    monkeypatch.chdir(started)
    whole = str(tmp_path / "whole")
    path = manifest(home, r"Lib [1],flat\out,2", "Lib [1],,9", f"{whole},{whole},3", "# gone,,9")
    for spelling in (str(path), os.path.relpath(path, started)):
        assert ct.load_manifest_entries(spelling) == [
            (str(home / "Lib [1]"), str(home / "flat" / "out"), 2),
            (str(home / "Lib [1]"), str(home / "Lib [1]"), 9),
            (whole, whole, 3)]
        out = re.sub(r"\x1b\[[0-9;]*m", "", capsys.readouterr().out)
        out = "".join(out.split())
        assert "2relativepath(s)inthemanifest" in out, out
        for typed, read in (("Lib [1]", home / "Lib [1]"), (r"flat\out", home / "flat" / "out")):
            assert "".join(f"{typed} -> {read}".split()) in out, out
    assert ct.load_manifest_entries(str(manifest(home, f"{whole},{whole},3"))) is not None
    assert "relative" not in capsys.readouterr().out


def test_f2_a_manifest_gives_the_same_commands_from_any_folder_and_as_a_preset(tmp_path, monkeypatch,
                                                                             capsys):
    """Menu 3 from two current folders, Repeat last and a preset run unattended from a third
    (System32 for the Task Scheduler): the same backend command lines, all below the CSV's folder;
    the absolute row as it is typed."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    home = tmp_path / HOSTILE
    whole = tmp_path / "whole (2)"
    for folder in (home / "Lib [1]", home / "夏 50%", whole):
        folder.mkdir(parents=True)
    path = manifest(home, r"Lib [1],flat\out,2", r".\夏 50%,,9", f"{whole},{whole},3")
    ran = []
    monkeypatch.setattr(ct, "run_subprocess", lambda cmd, *a, **k: ran.append(cmd) or 0)
    monkeypatch.setattr(ct, "pick_manifest", lambda: str(path))
    monkeypatch.setattr(ct, "step_basic_params", lambda cfg, wf: True)
    monkeypatch.setattr(ct, "confirm_manifest_entries", lambda p, e: True)
    monkeypatch.setattr(ct, "_ask", lambda text, default="", **k: default)
    monkeypatch.setattr(ct, "_ask_yes_no", lambda *a, **k: True)
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)

    def commands(name, run):
        here = tmp_path / name
        (here / "Lib [1]").mkdir(parents=True)      # the folder dev17 read instead
        monkeypatch.chdir(here)
        ran.clear()
        assert run()
        return [list(cmd) for cmd in ran]

    first = commands("here 1", lambda: ct.run_manifest_workflow(cfg))
    assert [_arg(c, "--input-dir") for c in first] == [
        str(home / "Lib [1]"), str(home / "夏 50%"), str(whole)]
    assert _arg(first[0], "--output-dir") == str(home / "flat" / "out")
    assert commands("here 2", lambda: ct.run_manifest_workflow(cfg)) == first
    assert commands("here 3", lambda: ct.run_repeat_last(cfg)) == first
    entry = {"kind": "manifest", "label": "nightly", "commands": None, "autofind": None,
             "manifest_path": cfg.config.last_manifest_path,
             "manifest_workflow": cfg.config.last_manifest_workflow,
             "manifest_default_mode": cfg.config.last_manifest_default_mode}
    assert commands("System32", lambda: ct._run_journal(
        cfg, entry, "Preset: nightly", unattended=True) == 0) == first


@pytest.mark.parametrize("row, why", [
    (r"..\Lib,,9", "Path traversal"), (r"Lib,Lib\..\..\x,2", "Path traversal"),
    ("Q:Lib,,9", "drive letter"), (r"Lib,.\Lib,2", "Manifest row 1"),
    ("Lib,,2", "Manifest row 1")])
def test_f2_a_relative_manifest_path_that_is_refused(tmp_path, monkeypatch, capsys, row, why):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    (tmp_path / HOSTILE / "Lib").mkdir(parents=True)
    assert ct.load_manifest_entries(str(manifest(tmp_path / HOSTILE, row))) is None
    assert why in capsys.readouterr().out


def test_f2_a_drive_letter_without_its_backslash_is_refused_on_the_manifests_drive_too(
        tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    row = f"{tmp_path.drive}Lib,,9"
    assert ct.load_manifest_entries(str(manifest(tmp_path, row))) is None
    assert "drive letter" in capsys.readouterr().out


def test_f2_the_folder_of_the_manifest_may_not_hold_a_separator(tmp_path, monkeypatch, capsys):
    """The backend splits its folder list on ';'."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    (tmp_path / "a;b").mkdir()
    assert ct.load_manifest_entries(str(manifest(tmp_path / "a;b", "Lib,,9"))) is None
    assert "';' is not allowed" in capsys.readouterr().out


# --- F-5: folder names the backend would refuse ------------------------------------------------

BAD = r"D:\Fotos 夏 [1]\temp"


@pytest.mark.parametrize("label,option", [("Exclude folders", "--exclude-folders"),
                                          ("Only folders named", "--include-folders")])
def test_f5_a_path_on_the_review_screen_is_said_and_changes_nothing(tmp_path, monkeypatch, capsys,
                                                                    label, option):
    row = _row_number(label)
    _r, ran, _a, _cfg, _lib = _compress(tmp_path, monkeypatch, "plain",
                                        [row, "keep [1]", row, BAD, "r"])
    out = capsys.readouterr().out
    assert "takes folder NAMES, not paths" in out and "not changed" in out
    assert _arg(ran[0], option) == "keep [1]"


@pytest.mark.parametrize("ui", UIS)
def test_f5_the_question_is_asked_again(monkeypatch, ui):
    """The manifest's questions (step_basic_params): dev17 took the path, remembered it, and
    _manifest_ready ended the wizard with a traceback."""
    if ui == "rich":
        pytest.importorskip("rich")
    cfg = SimpleNamespace(config=ct.ToolConfig())
    answers = {"Exclude folders": [BAD, "temp;夏 [1]"], "Only folders": ["a/b", "TIFF16"]}
    monkeypatch.setattr(ct, "step_advanced_options", lambda *a: None)

    def answer(prompt):
        for key, left in answers.items():
            if key in str(prompt):
                return left.pop(0)
        return ""
    rg._script(monkeypatch, ct, ui, answer)
    wf = {"origin": "free_compress", "mode": 9}
    ct.step_basic_params(cfg, wf)
    assert answers == {"Exclude folders": [], "Only folders": []}
    assert (wf["exclude_folders"], wf["include_folders"]) == ("temp;夏 [1]", "TIFF16")
    assert cfg.config.last_exclude_folders == "temp;夏 [1]"
    assert cfg.config.last_include_folders == "TIFF16"


def test_f5_a_manifest_saved_with_a_bad_name_is_refused_not_a_traceback(tmp_path, monkeypatch,
                                                                        capsys):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    src = tmp_path / HOSTILE
    src.mkdir()
    entries = [(str(src), str(tmp_path / "out"), 2)]
    for key in ("exclude_folders", "include_folders"):
        assert ct._manifest_ready(entries, {key: BAD}, True, False) is False
        assert "takes folder NAMES, not paths" in capsys.readouterr().out
    assert ct._manifest_ready(entries, {"exclude_folders": "temp"}, True, False) is True


def test_f5_a_bad_name_remembered_from_an_earlier_run_is_said_and_dropped(tmp_path, monkeypatch,
                                                                         capsys):
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)
    cfg.config.last_exclude_folders = BAD
    cfg.config.last_include_folders = "TIFF16"
    _r, ran, _a, _c, _lib = _compress(tmp_path, monkeypatch, "plain", ["r"], cfg=cfg)
    out = capsys.readouterr().out
    assert out.count("dropped") == 1 and BAD in out, out
    assert "--exclude-folders" not in ran[0] and _arg(ran[0], "--include-folders") == "TIFF16"
    assert cfg.config.last_exclude_folders is None


# --- F-4: a key no row shows -------------------------------------------------------------------

@pytest.mark.parametrize("ui", UIS)
def test_f4_thumbnails_remove_does_not_get_the_hidden_exclude_folders(tmp_path, monkeypatch, ui):
    """Auditor F's F-4: Create, Recursive, Exclude folders `keep`, `b`, Remove, Recursive, `r`."""
    if ui == "rich":
        pytest.importorskip("rich")
    lib = tmp_path / HOSTILE
    (lib / "keep").mkdir(parents=True)
    seq = _Seq([str(lib), "n", "6", "y", "7", "keep", "b", str(lib), "y", "2", "y", "r"])
    rg._script(monkeypatch, ct, ui, seq)
    ran = []
    monkeypatch.setattr(ct, "run_subprocess",
                        lambda cmd, timeout=None, stdin=None: ran.append([str(a) for a in cmd]) or 0)
    ct.run_generate_thumbnails(SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None))
    assert "--remove" in ran[-1] and "--recursive" in ran[-1]
    assert "--exclude-folders" not in ran[-1], ran[-1]


# --- round 43's m2 and m3: Ctrl+C in run_subprocess --------------------------------------------

def run_with_interrupts(monkeypatch, code, at):
    """run_subprocess on a small Python backend; a Ctrl+C lands in the FIRST print of each text
    of `at`. (the lines said, the backend's Popen, the KeyboardInterrupt that came out)."""
    said, procs, left = [], [], list(at)
    real = subprocess.Popen

    def popen(*a, **k):
        procs.append(real(*a, **k))
        return procs[-1]

    def say(text, *a, **k):
        s = text if isinstance(text, str) else "".join(p if isinstance(p, str) else p[0] for p in text)
        for t in left:
            if t in s:
                left.remove(t)
                raise KeyboardInterrupt
        said.append(s.strip())
    monkeypatch.setattr(ct.subprocess, "Popen", popen)
    monkeypatch.setattr(ct, "_say", say)
    escaped = None
    try:
        ct.run_subprocess([sys.executable, "-u", "-c", code])
    except KeyboardInterrupt as e:
        escaped = e
    return said, procs[0], escaped


@pytest.mark.parametrize("at", [["ready", "Stopping", "Stopped now"],
                                ["ready", "did not stop within"]])
def test_43m2_a_ctrl_c_during_the_last_print_leaves_no_backend_running(monkeypatch, at):
    """dev17 printed first and killed after: the third Ctrl+C left the backend alive."""
    monkeypatch.setattr(ct, "BACKEND_STOP_GRACE_S", 0.2)
    _said, proc, _e = run_with_interrupts(
        monkeypatch, "import time; print('ready'); time.sleep(60)", at)
    try:
        end = time.time() + 10
        while proc.poll() is None and time.time() < end:
            time.sleep(0.05)
        assert proc.poll() is not None, "the backend was left running"
    finally:
        proc.kill()


@windows_only
def test_43m2_ctrl_c_is_held_while_the_tree_is_killed(monkeypatch):
    """dev17 retried the kill, and gave up after three Ctrl+C."""
    import signal
    held = []
    real = ct._run_captured

    def run(cmd, *a, **k):
        if cmd[0] == "taskkill":
            held.append(signal.getsignal(signal.SIGINT))
        return real(cmd, *a, **k)
    monkeypatch.setattr(ct, "_run_captured", run)
    before = signal.getsignal(signal.SIGINT)
    _said, proc, _e = run_with_interrupts(
        monkeypatch, "import time; print('ready'); time.sleep(60)", ["ready", "Stopping"])
    try:
        assert held and held[0] == signal.SIG_IGN
        assert signal.getsignal(signal.SIGINT) == before
        proc.wait(timeout=10)
    finally:
        proc.kill()


def test_43m3_a_ctrl_c_during_a_print_drops_no_line(monkeypatch):
    """dev17 cleared the queue first: the lines after the interrupted one were never shown."""
    said, _p, escaped = run_with_interrupts(
        monkeypatch,
        "import sys; sys.stdout.write(''.join('put back %d\\n' % i for i in range(1, 7)))",
        ["put back 2"])
    assert escaped is None
    assert [s for s in said if s.startswith("put back")] == [f"put back {i}" for i in range(1, 7)]


# --- round 50's m4 and round 51's n5: what cannot land, found before the work -------------------

@pytest.fixture
def roll(tmp_path):
    folder = tmp_path / HOSTILE / "roll [1] 夏"
    make_tif(folder)
    return folder


@need_tools
@pytest.mark.parametrize("dry", [False, True])
def test_50m4_mode9_does_not_compress_when_old_tiffs_cannot_be_made(roll, monkeypatch, capsys, dry):
    (roll / "OLD_TIFFs").write_bytes(b"a file")
    before, listing = stamp(roll / NAME), sorted(os.listdir(roll))
    written = []
    real = tw.magick_run
    monkeypatch.setattr(tw, "magick_run", lambda args: written.append(args) or real(args))
    rc, out = compress(roll, monkeypatch, capsys, 9, *(["--dry-run"] if dry else []))
    assert rc == 1 and f"ERROR (keep original) | {NAME} | could not create OLD_TIFFs" in out, out
    assert written == [], "the photo was compressed first"
    assert stamp(roll / NAME) == before and sorted(os.listdir(roll)) == listing


def blocked_destination(case: str, dest: Path):
    """What stops the landing of NAME in `dest`: (the options, the ERROR's words, a file held)."""
    if case == "folder cannot be made":
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(b"a file")
        return [], "cannot create the output folder", None
    dest.mkdir(parents=True)
    if case == "a folder has the name":
        (dest / NAME).mkdir()
        return ["--overwrite"], "a folder has this name", None
    (dest / NAME).write_bytes(b"an earlier output")
    return ["--overwrite"], "open in another program", open(dest / NAME, "rb")


CASES = ["folder cannot be made", "a folder has the name",
         pytest.param("locked", marks=windows_only)]


@need_tools
@pytest.mark.parametrize("case", CASES)
@pytest.mark.parametrize("backend", ["compress", "copy-exif"])
def test_51n5_a_dry_run_says_the_error_of_the_real_run(roll, tmp_path, monkeypatch, capsys, case,
                                                       backend):
    dest = tmp_path / HOSTILE / "out [2] 50%"
    add_camera_jpeg(roll)
    # one level below a file: --output-dir itself a file is refused before any photo
    target = dest / "flat" if case == "folder cannot be made" else dest
    extra, words, held = blocked_destination(case, dest)
    before = stamp(roll / NAME)

    def run(*more):
        args = ["--output-dir", str(target), *extra, *more]
        if backend == "compress":
            return compress(roll, monkeypatch, capsys, 2, *args)
        return copy_exif_in_process(roll, monkeypatch, capsys, *args)
    try:
        rc, out = run("--dry-run")
        assert rc == 1 and words in out and f"| {NAME} |" in out, out
        assert " DRY (" not in out, out
        rc, out = run()
        assert rc == 1 and "ERROR" in out, out      # the real run: the dry run told the truth
    finally:
        if held:
            held.close()
    assert stamp(roll / NAME) == before
    if held:
        assert (dest / NAME).read_bytes() == b"an earlier output"
        rc, out = run("--dry-run")                  # free again: DRY
        assert rc == 0 and "DRY (" in out, out


def test_output_folder_problem_looks_and_makes_nothing(tmp_path):
    blocked = tmp_path / HOSTILE / "file [1]"
    blocked.parent.mkdir()
    blocked.write_bytes(b"x")
    assert str(blocked) in tw.output_folder_problem(blocked / "a" / "b")
    assert str(blocked) in tw.output_folder_problem(blocked)
    assert tw.output_folder_problem(tmp_path / "new" / "deep") is None
    assert tw.output_folder_problem("") is None and tw.output_folder_problem(None) is None
    assert not (tmp_path / "new").exists()


# --- round 51's m1 and n1: compress mode 2 -----------------------------------------------------

@need_tools
@windows_only
@pytest.mark.parametrize("spelling", ["slashes", "separator", "dot"])
def test_51m1_the_root_in_another_spelling_is_the_root(roll, monkeypatch, capsys, spelling):
    """dev17: `E:/.../roll/` was "this file by another path - refused"; as typed plainly it is
    the in-place route and its WARN."""
    out_dir = {"slashes": roll.as_posix() + "/", "separator": str(roll) + "\\",
               "dot": str(roll) + "\\."}[spelling]
    rc, out = compress(roll, monkeypatch, capsys, 2, "--output-dir", out_dir)
    assert rc == 0 and "refused" not in out, out
    assert tw.is_zip_compression(tw.ifd0_compression(str(roll / NAME)))
    assert [p.name for p in roll.glob("*.tif")] == [NAME]


@need_tools
def test_51n1_a_folder_the_filters_leave_out_is_no_error(roll, monkeypatch, capsys):
    """A file in an --exclude-folders folder, or a backup, that the system cannot compare with the
    output folder is never read: dev17 said ERROR, exit 1. One that would be read still is."""
    make_tif(roll / "skip [me]", "skipped.tif")
    make_tif(roll / "OLD_TIFFs", "backup.tif")
    monkeypatch.setattr(cz, "_flat_output_below", lambda run, mode, root: lambda d: (
        "unknown" if os.path.basename(d) in ("skip [me]", "OLD_TIFFs", "read me") else None))
    dest = roll.parent / "out"
    args = ["--output-dir", str(dest), "--exclude-folders", "skip [me]", "--dry-run"]
    rc, out = compress(roll, monkeypatch, capsys, 2, *args)
    assert "| ERROR |" not in out and "Excluded 1 file(s)" in out, out
    make_tif(roll / "read me", "read.tif")
    rc, out = compress(roll, monkeypatch, capsys, 2, *args)
    assert rc == 1 and "left out) | read.tif" in out, out
    assert "left out) | skipped.tif" not in out and "left out) | backup.tif" not in out, out


# --- round 51's n8 -----------------------------------------------------------------------------

@windows_only
def test_51n8_a_linked_folder_that_cannot_be_identified_is_said(tmp_path, monkeypatch, capsys):
    """dev17 did not enter it and said nothing: Restore answered "No OLD_TIFFs folders found"."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    target = tmp_path / "elsewhere" / "OLD_TIFFs"
    target.mkdir(parents=True)
    lib = tmp_path / HOSTILE
    lib.mkdir()
    link = junction(target.parent, lib / "link [1]")
    real = tw.disk_id
    assert link / "OLD_TIFFs" in ct._dirs_below(lib)
    assert capsys.readouterr().out == ""

    def denied(path):
        if str(path) == str(link):
            raise PermissionError(5, "Access is denied", str(path))
        return real(path)
    monkeypatch.setattr(tw, "disk_id", denied)
    assert ct._dirs_below(lib) == [link]
    out = capsys.readouterr().out
    assert out.count("Not searched") == 1 and str(link) in out
