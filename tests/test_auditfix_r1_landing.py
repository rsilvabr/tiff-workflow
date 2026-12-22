"""Audit round 35 (3.4.0-dev1, R1 of the audit fixes): landing, swap and delete in the backends.

1. The source is checked again right before every swap over it and every delete of it
   (tw.source_state): a file saved meanwhile stays, the copy of the old one goes; the copy of a
   source that VANISHED stays where it is and the ERROR names it (owner's decision 42) -- mode
   8 (.tif in place, .tiff + --delete-source), mode 9, mode 2 in place, copy-exif in place.
2. A landing from another volume is proven by its bytes (MD5) whenever it replaces a file or a
   delete follows (owner's decision 9); the volume is found by trying the rename, never by the
   drive letter.
3. No output is born under its final name: an earlier output at the destination (--overwrite)
   and copy-exif's copy in --output-dir go through a temp sibling.
4. A file whose staged/temp copy vanished before it could land is never an OK.
6. An original still stranded in OLD_TIFFs at the end is exit 1 (owner's decision 16).
7. A read-only original keeps the attribute, and `IMG.TIF` keeps its spelling (decisions 6, 7).

Real ImageMagick and exiftool; every path in a hostile folder (Japanese, [ ], a space, '%',
parentheses). The fixtures are written under a plain name and renamed. The "something
happens right before the step" cases run the backend in this process with the step wrapped
(the wrapper does what another program would do, then calls the real step).
"""

import ctypes
import errno
import hashlib
import os
import shutil
import stat
import subprocess
import sys
import time
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import copy_exif_to_tiff as cx  # noqa: E402
from backends import backend_cmd  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
needs_tools = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")
windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows file attributes")

HOSTILE = "190815_Film_伊豆沼_夏 [FINAL] 100%off %d"
VICTIM = "0014_14 (2).tif"
OTHER = "0015_15 (3).tif"


# --- fixtures and readers ----------------------------------------------------------------------

def make_tiff(folder: Path, name: str, seed=1, size=(40, 56)) -> Path:
    """An uncompressed 8-bit RGB TIFF named `name`, written under a plain name and renamed."""
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder / f"_fixture_{seed}_{os.getpid()}.tif"
    a = np.random.default_rng(seed).integers(0, 255, size=(*size, 3), dtype=np.uint8)
    tifffile.imwrite(str(tmp), a, photometric="rgb")
    final = folder / name
    os.replace(tmp, final)
    return final


def rewrite(path: Path, seed=99):
    """Another program saves the file again: another photo, another size, a new date."""
    make_tiff(path.parent, path.name, seed=seed, size=(48, 64))


def make_jpeg(path: Path, plain: Path):
    """A JPEG with camera EXIF, written in the plain folder `plain` (exiftool reads its command
    line in the ANSI code page) and copied to `path`."""
    plain.mkdir(parents=True, exist_ok=True)
    tmp = plain / "_fixture.jpg"
    subprocess.run(["magick", "-size", "16x16", "xc:gray", str(tmp)], check=True,
                   capture_output=True, timeout=120)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-EXIF:Make=FUJIFILM",
                    "-EXIF:Model=FinePixS5Pro", str(tmp)], check=True, capture_output=True,
                   timeout=120)
    shutil.copy2(tmp, path)
    tmp.unlink()
    return path


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def pixels(path):
    """The decoded samples of page 0, read by tifffile (not by the project, not by magick)."""
    with tifffile.TiffFile(str(path)) as tf:
        return tf.pages[0].asarray().tobytes()


def exif(path, *args) -> str:
    """exiftool with every argument on stdin (a Japanese path on the command line is mangled)."""
    data = ("\n".join(["-charset", "filename=utf8", *[str(a) for a in args], str(path)]) + "\n")
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"),
                       capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace").strip()


def compression(path) -> str:
    return exif(path, "-s", "-s", "-s", "-IFD0:Compression")


def leftovers(root: Path):
    return sorted(str(p.relative_to(root)) for p in root.rglob("*")
                  if p.is_file() and tw.LEFTOVER_NAME_RE.search(p.name))


def env_off(**extra):
    e = dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="",
             TIFFWORKFLOW_NO_UPDATE_CHECK="1", PYTHONIOENCODING="utf-8")
    e.update(extra)
    return e


def backend(script, args, cwd, timeout=900):
    """The real backend, unattended, in a process of its own (the second run)."""
    r = subprocess.run(backend_cmd("sequential", script, [str(a) for a in args]), cwd=str(cwd),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=env_off())
    return r.returncode, r.stdout + r.stderr


def in_process(module, args, tmp_path, monkeypatch, capsys):
    """The backend's main() in this process (a step of it wrapped by the test)."""
    monkeypatch.chdir(tmp_path)
    rc = module.main([str(a) for a in args])
    return rc, capsys.readouterr().out


def error_lines(out):
    return [ln.split(" | ", 2)[-1] for ln in out.splitlines() if " | ERROR | " in ln]


def kept_path(out):
    """The path an ERROR line says the compressed copy was kept at (its last field, or what
    follows 'kept: ')."""
    for ln in out.splitlines():
        if "compressed copy was kept" in ln and " | ERROR | " in ln:
            tail = ln.split("compressed copy was kept", 1)[1]
            return Path(tail.split(": ", 1)[1] if tail.startswith(": ") else tail.split(" | ")[-1])
    raise AssertionError(f"no line names a kept copy:\n{out}")


def set_times_old(path, seconds=7200):
    """Creation, access and write time of `path` moved into the past (SetFileTime): what the
    disk looks like that long after, for the leftover sweep's age rule."""
    k32 = ctypes.windll.kernel32
    k32.CreateFileW.restype = ctypes.c_void_p
    h = k32.CreateFileW("\\\\?\\" + str(path), 0x100, 7, None, 3, 0x02000000, None)
    assert h not in (None, ctypes.c_void_p(-1).value), path
    t = int((time.time() - seconds) * 10_000_000) + 116444736000000000
    ft = ctypes.c_ulonglong(t)
    try:
        assert k32.SetFileTime(ctypes.c_void_p(h), ctypes.byref(ft), ctypes.byref(ft), ctypes.byref(ft))
    finally:
        k32.CloseHandle(ctypes.c_void_p(h))


@pytest.fixture
def lib(tmp_path):
    folder = tmp_path / HOSTILE / "NORITSU"
    victim = make_tiff(folder, VICTIM, seed=1)
    other = make_tiff(folder, OTHER, seed=2)
    return folder, victim, other


# --- item 1: the source is the one read, right before every swap and delete -------------------

def _wrap(monkeypatch, module, name, action):
    """`module.name` does `action` first, then the real step. Returns the real step."""
    real = getattr(module, name)

    def wrapped(*a, **k):
        action()
        return real(*a, **k)
    monkeypatch.setattr(module, name, wrapped)
    return real


@needs_tools
@pytest.mark.parametrize("case", ["tif_in_place", "tiff_delete_source"])
def test_mode8_a_source_saved_again_before_the_landing_stays(tmp_path, lib, monkeypatch, capsys, case):
    """F1-1-01: the staged copy of the OLD version landed over the re-exported file (and, with
    .tiff + --delete-source, the new .tiff was deleted), OK, exit 0."""
    folder, victim, other = lib
    if case == "tiff_delete_source":
        victim = victim.rename(victim.with_suffix(".tiff"))
    _wrap(monkeypatch, cz, "_move_staged", lambda: rewrite(victim))
    args = ["--mode", 8, "--input-dir", folder.parent, "--workers", 2]
    if case == "tiff_delete_source":
        args.append("--delete-source")
    rc, out = in_process(cz, args, tmp_path, monkeypatch, capsys)
    new = md5(victim)
    assert rc == 1, out
    assert f"({cz.SOURCE_CHANGED}) | {victim.name}" in out, out
    assert victim.exists() and md5(victim) == new, "the file saved meanwhile was touched"
    assert compression(victim) == "Uncompressed"
    if case == "tiff_delete_source":
        assert not victim.with_suffix(".tif").exists(), "the old version's copy landed"
    assert compression(other) == "Adobe Deflate", "the other file of the group is compressed"
    assert leftovers(tmp_path / HOSTILE) == [], "a staged file stayed"
    assert [p.name for p in (tmp_path / HOSTILE).iterdir()] == ["NORITSU"], \
        "the run's own staging folder stayed"


@needs_tools
@pytest.mark.parametrize("case", ["tif_in_place", "tiff_delete_source"])
def test_mode8_a_source_that_vanished_keeps_its_copy_also_after_a_second_run(
        tmp_path, lib, monkeypatch, capsys, case):
    """Owner's decision 42: the copy of a source that vanished is not landed on its empty name
    and is not deleted -- the ERROR says where it is, and the next run leaves it alone."""
    folder, victim, other = lib
    if case == "tiff_delete_source":
        victim = victim.rename(victim.with_suffix(".tiff"))
    old = pixels(victim)
    _wrap(monkeypatch, cz, "_move_staged", lambda: victim.unlink())
    args = ["--mode", 8, "--input-dir", folder.parent, "--workers", 2]
    if case == "tiff_delete_source":
        args.append("--delete-source")
    rc, out = in_process(cz, args, tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    kept = kept_path(out)
    assert "the original is gone" in out and kept.exists(), out
    assert pixels(kept) == old, "the kept copy is not the vanished photo"
    assert not victim.with_suffix(".tif").exists() and not victim.exists(), \
        "the copy was landed on the final name"
    set_times_old(kept)
    rc2, out2 = backend("compress_tiff_zip.py", ["--mode", 8, "--input-dir", folder.parent], tmp_path)
    assert kept.exists() and pixels(kept) == old, out2
    assert rc2 == 0, out2


@needs_tools
def test_mode8_delete_source_keeps_a_tiff_saved_again_after_the_landing(tmp_path, lib, monkeypatch,
                                                                        capsys):
    """The last of the five places: right before the delete itself."""
    folder, victim, other = lib
    victim = victim.rename(victim.with_suffix(".tiff"))
    _wrap(monkeypatch, cz, "_delete_sources", lambda: rewrite(victim))
    rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder.parent, "--delete-source",
                              "--workers", 2], tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert f"ERROR (source not deleted: it changed after it was compressed) | {victim.name}" in out, out
    assert victim.exists() and compression(victim) == "Uncompressed"
    assert compression(victim.with_suffix(".tif")) == "Adobe Deflate", "its copy landed before"


@needs_tools
@pytest.mark.parametrize("staging", [False, True], ids=["temp-sibling", "staging"])
def test_mode9_changed_and_vanished_originals(tmp_path, lib, monkeypatch, capsys, staging):
    """F1-1-03: modes 0/9 told "changed" and "vanished" apart in nothing -- the copy of a
    vanished original was deleted, and nothing of the photo was left anywhere."""
    folder, victim, other = lib
    old = pixels(victim)
    args = ["--mode", 9, "--input-dir", folder.parent, "--workers", 2]
    if staging:
        args += ["--staging-dir", tmp_path / "stg 一時 [x] 50%"]
    real = _wrap(monkeypatch, cz, "_archive_originals", lambda: victim.unlink())
    rc, out = in_process(cz, args, tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    kept = kept_path(out)
    assert kept.exists() and pixels(kept) == old, out
    assert not victim.exists(), "the copy was landed on the vanished original's name"
    assert not (folder / "OLD_TIFFs" / VICTIM).exists()
    assert compression(other) == "Adobe Deflate"
    set_times_old(kept)
    rc2, out2 = backend("compress_tiff_zip.py", ["--mode", 9, "--input-dir", folder.parent], tmp_path)
    assert rc2 == 0 and kept.exists(), out2

    # and an original saved again before the landing: it stays, the copy of the old one goes
    victim2 = make_tiff(folder, "c 再.tif", seed=5)
    monkeypatch.setattr(cz, "_archive_originals", real)
    _wrap(monkeypatch, cz, "_archive_originals", lambda: rewrite(victim2))
    rc3, out3 = in_process(cz, ["--mode", 9, "--input-dir", folder.parent, "--workers", 2],
                           tmp_path, monkeypatch, capsys)
    assert rc3 == 1 and cz.SOURCE_CHANGED in out3, out3
    assert compression(victim2) == "Uncompressed"
    assert not (folder / "OLD_TIFFs" / victim2.name).exists()
    assert [p for p in leftovers(folder.parent) if "c 再" in p] == [], out3


@needs_tools
@pytest.mark.parametrize("what", ["changed", "gone"])
def test_mode2_in_place_checks_the_source_right_before_its_swap(tmp_path, lib, monkeypatch, capsys,
                                                                what):
    """Mode 2 with --output-dir on the input root writes a file of that folder in place: the
    worker's own swap (temp sibling -> the photo) is the step."""
    folder, victim, other = lib
    old = pixels(victim)
    real = tw.pixel_identical

    def pixel_gate(src, dst, *a, **k):
        ok = real(src, dst, *a, **k)
        if tw.same_path(src, victim):
            if what == "changed":
                rewrite(victim)
            else:
                victim.unlink()
        return ok
    monkeypatch.setattr(tw, "pixel_identical", pixel_gate)
    rc, out = in_process(cz, ["--mode", 2, "--input-dir", folder, "--output-dir", folder,
                              "--force-sequential"], tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert compression(other) == "Adobe Deflate"
    if what == "changed":
        assert f"ERROR ({cz.SOURCE_CHANGED}) | {VICTIM}" in out, out
        assert compression(victim) == "Uncompressed" and pixels(victim) != old
        assert leftovers(folder) == []
    else:
        kept = kept_path(out)
        assert kept.exists() and pixels(kept) == old and not victim.exists(), out
        set_times_old(kept)
        rc2, out2 = backend("compress_tiff_zip.py", ["--mode", 2, "--input-dir", folder,
                                                     "--output-dir", folder], tmp_path)
        assert kept.exists(), out2


@needs_tools
@pytest.mark.parametrize("what", ["changed", "gone"])
def test_copy_exif_compress_zip_in_place_checks_the_tiff_right_before_the_landing(
        tmp_path, lib, monkeypatch, capsys, what):
    """F1-3-06: the staged ZIP landed over a TIFF re-exported meanwhile (and took its date)."""
    folder, victim, other = lib
    for t in (victim, other):
        make_jpeg(t.with_suffix(".jpg"), tmp_path / "plain")
    action = (lambda: rewrite(victim)) if what == "changed" else (lambda: victim.unlink())
    _wrap(monkeypatch, cx, "_move_staged", action)
    rc, out = in_process(cx, ["--input-dir", folder, "--compress-zip", "--workers", 2],
                         tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert compression(other) == "Adobe Deflate"
    if what == "changed":
        new = md5(victim)
        assert f"ERROR (the TIFF changed while it was being compressed - left as it is) | {VICTIM}" \
            in out, out
        assert md5(victim) == new and compression(victim) == "Uncompressed"
        assert leftovers(folder) == []
    else:
        kept = kept_path(out)
        assert kept.exists() and compression(kept) == "Adobe Deflate" and not victim.exists(), out
        set_times_old(kept)
        rc2, out2 = backend("copy_exif_to_tiff.py", ["--input-dir", folder, "--compress-zip"], tmp_path)
        assert kept.exists(), out2


@needs_tools
def test_copy_exif_the_landed_zip_gets_the_date_of_the_tiff_it_was_made_from(tmp_path, lib,
                                                                             monkeypatch, capsys):
    """Item 1e: the date stamped on the landed ZIP is the one the ZIP step read, never the date
    of whatever file is at the TIFF's name when it lands."""
    folder, victim, other = lib
    old_ns = 1_500_000_000 * 10 ** 9
    os.utime(victim, ns=(old_ns, old_ns))
    make_jpeg(victim.with_suffix(".jpg"), tmp_path / "plain")
    os.remove(other)
    rc, out = in_process(cx, ["--input-dir", folder, "--compress-zip", "--workers", 1],
                         tmp_path, monkeypatch, capsys)
    assert rc == 0, out
    assert compression(victim) == "Adobe Deflate"
    assert os.stat(victim).st_mtime_ns == old_ns


# --- item 2: the landing from another volume is proven by its bytes ---------------------------

def other_volume(monkeypatch, record=None):
    """A rename between two folders fails as across two volumes (EXDEV); a rename within one
    folder works. `record`: the (src, dst) of every rename tried. (On the code before audit
    round 35 the drive letter decided, through tw._same_volume: it is made to say "another
    volume" there too, so the pre-fix proof shows the missing content check itself.)"""
    if hasattr(tw, "_same_volume"):
        monkeypatch.setattr(tw, "_same_volume", lambda a, b: False)
    def across(real):
        def rename(src, dst):
            if record is not None:
                record.append((src, dst))
            if not tw.same_path(os.path.dirname(os.path.abspath(src)),
                                os.path.dirname(os.path.abspath(dst))):
                raise OSError(errno.EXDEV, "Invalid cross-device link (test)")
            return real(src, dst)
        return rename
    # both renames a landing makes: the one that replaces and the one that never does (round 42)
    monkeypatch.setattr(tw, "move_file_replacing", across(tw.move_file_replacing))
    if hasattr(tw, "move_file_to_empty"):
        monkeypatch.setattr(tw, "move_file_to_empty", across(tw.move_file_to_empty))


def corrupting_copy(monkeypatch):
    """shutil.copy2 whose copy has 4 KB of zeros in the middle and the right size: a copy
    between two disks that went wrong without a word."""
    real = shutil.copy2

    def copy2(src, dst, *a, **k):
        out = real(src, dst, *a, **k)
        size = os.path.getsize(dst)
        with open(dst, "r+b") as fh:
            fh.seek(max(0, size // 2 - 2048))
            fh.write(b"\0" * min(4096, size))
        return out
    monkeypatch.setattr(tw.shutil, "copy2", copy2)


def test_a_bad_copy_from_another_volume_never_takes_the_place_of_a_file(tmp_path, monkeypatch):
    stg = tmp_path / "stg 一時 [x] 50%"
    lib_ = tmp_path / HOSTILE
    stg.mkdir()
    lib_.mkdir()
    src, dst = stg / "abcd1234_0123456789ab_photo (2).tif", lib_ / "photo (2).tif"
    src.write_bytes(os.urandom(64 * 1024))
    dst.write_bytes(b"THE ORIGINAL")
    other_volume(monkeypatch)
    corrupting_copy(monkeypatch)
    err = tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True)
    assert err == "copy does not match the staged file"
    assert dst.read_bytes() == b"THE ORIGINAL" and src.exists(), "the staged file is still there"
    assert os.listdir(lib_) == ["photo (2).tif"], "the bad temp sibling stayed"
    # a new name, the bytes asked for by the caller (a landing before a delete)
    third = lib_ / "third 新.tif"
    assert tw.move_file_into_place(str(src), str(third), "abcd1234", replace=False, verify=True) \
        == "copy does not match the staged file"
    assert not third.exists() and src.exists()


def test_a_good_copy_from_another_volume_lands(tmp_path, monkeypatch):
    stg, lib_ = tmp_path / "stg 一時 [x] 50%", tmp_path / HOSTILE
    stg.mkdir()
    lib_.mkdir()
    src, dst = stg / "s.tif", lib_ / "photo (2).tif"
    data = os.urandom(64 * 1024)
    src.write_bytes(data)
    dst.write_bytes(b"THE ORIGINAL")
    other_volume(monkeypatch)
    assert tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True) is None
    assert dst.read_bytes() == data and not src.exists()
    assert os.listdir(lib_) == ["photo (2).tif"]


def test_a_rename_that_fails_for_another_reason_copies_nothing(tmp_path, monkeypatch):
    """Only "another volume" takes the copy route: a locked or denied file is the error itself."""
    stg, lib_ = tmp_path / "stg 一時 [x]", tmp_path / HOSTILE
    stg.mkdir()
    lib_.mkdir()
    src, dst = stg / "s.tif", lib_ / "photo.tif"
    src.write_bytes(b"NEW")
    dst.write_bytes(b"OLD")

    def denied(a, b):
        raise PermissionError(errno.EACCES, "Access is denied (test)", b)
    copies = []
    monkeypatch.setattr(tw, "move_file_replacing", denied)
    monkeypatch.setattr(tw.shutil, "copy2", lambda *a, **k: copies.append(a))
    err = tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True)
    assert err.startswith("move failed: ") and "Access is denied" in err
    assert copies == [] and dst.read_bytes() == b"OLD" and src.read_bytes() == b"NEW"


def test_the_volume_is_found_by_the_rename_not_by_the_drive_letter(tmp_path, monkeypatch):
    """F1-1-14: one rename is tried first; with Windows' own ERROR_NOT_SAME_DEVICE (17) the
    copy route is taken."""
    stg, lib_ = tmp_path / "stg", tmp_path / HOSTILE
    stg.mkdir()
    lib_.mkdir()
    src, dst = stg / "s.tif", lib_ / "photo.tif"
    src.write_bytes(b"NEW DATA")
    real = tw.move_file_to_empty
    tried = []

    def to_empty(a, b):
        tried.append((os.path.basename(a), os.path.basename(b)))
        if len(tried) == 1:
            # Windows' own error: winerror 17, ERROR_NOT_SAME_DEVICE
            raise OSError(0, "The system cannot move the file to a different disk drive", b, 17)
        return real(a, b)
    # the destination is empty: both renames are the one that never replaces (round 42)
    monkeypatch.setattr(tw, "move_file_to_empty", to_empty)
    assert tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=False) is None
    assert dst.read_bytes() == b"NEW DATA" and not src.exists()
    assert tried[0] == ("s.tif", "photo.tif") and tried[1][1] == "photo.tif" \
        and tw.LEFTOVER_NAME_RE.search(tried[1][0]), tried
    assert not hasattr(tw, "_same_volume"), "the drive letter decides nothing any more"


@needs_tools
@pytest.mark.parametrize("ext", [".tif", ".tiff"])
def test_mode8_a_bad_copy_from_another_volume_is_an_error_and_nothing_is_lost(
        tmp_path, lib, monkeypatch, capsys, ext):
    """F1-1-02: what landed was taken on its size alone -- an image that does not decode in the
    photo's place (.tif), or a .tiff deleted for a copy with a broken profile."""
    folder, victim, other = lib
    if ext == ".tiff":
        victim = victim.rename(victim.with_suffix(".tiff"))
    os.remove(other)
    before = md5(victim)
    other_volume(monkeypatch)
    corrupting_copy(monkeypatch)
    rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder, "--staging-dir",
                              tmp_path / "stg 一時 [x] 50%", "--delete-source", "--force-sequential"],
                         tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert "copy does not match the staged file" in out, out
    assert victim.exists() and md5(victim) == before, "the original was replaced or deleted"
    if ext == ".tiff":
        assert not victim.with_suffix(".tif").exists()
    assert leftovers(folder) == []


@needs_tools
def test_mode8_a_good_copy_from_another_volume_lands_and_deletes(tmp_path, lib, monkeypatch, capsys):
    """The control: the same run with a copy that is right."""
    folder, victim, other = lib
    victim = victim.rename(victim.with_suffix(".tiff"))
    os.remove(other)
    other_volume(monkeypatch)
    rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder, "--staging-dir",
                              tmp_path / "stg 一時 [x] 50%", "--delete-source", "--force-sequential"],
                         tmp_path, monkeypatch, capsys)
    assert rc == 0, out
    assert not victim.exists() and compression(victim.with_suffix(".tif")) == "Adobe Deflate"


@needs_tools
def test_mode9_a_bad_copy_from_another_volume_never_archives_the_original(tmp_path, lib, monkeypatch,
                                                                          capsys):
    """Modes 0/9 with a staging folder on another volume: the copy brought next to the
    original is compared with the staged file before the original goes to OLD_TIFFs (the
    review's mutant: complete_keep_original without `verify` lived)."""
    folder, victim, other = lib
    os.remove(other)
    before = md5(victim)
    other_volume(monkeypatch)
    corrupting_copy(monkeypatch)
    rc, out = in_process(cz, ["--mode", 9, "--input-dir", folder, "--staging-dir",
                              tmp_path / "stg 一時 [x] 50%", "--force-sequential"],
                         tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert "copy does not match the staged file" in out, out
    assert md5(victim) == before and not (folder / "OLD_TIFFs").exists(), \
        "the original was archived for a copy that is not the staged file"
    assert leftovers(folder) == []


# --- the review of the round: the source is asked about again AFTER the copy ------------------

def test_the_landing_asks_its_caller_again_right_before_each_rename(tmp_path, monkeypatch):
    """A copy from another volume and its MD5 take seconds for a large file: the caller's
    comparison of the source runs right before the rename tried first AND right before the one
    that ends the copy route. Refused there: the temp sibling goes, the staged file stays."""
    stg, lib_ = tmp_path / "stg 一時 [x] 50%", tmp_path / HOSTILE
    stg.mkdir()
    lib_.mkdir()
    src, dst = stg / "abcd1234_0123456789ab_photo (2).tif", lib_ / "photo (2).tif"
    src.write_bytes(os.urandom(64 * 1024))
    dst.write_bytes(b"THE ORIGINAL")
    other_volume(monkeypatch)
    asked = []

    def recheck():
        asked.append(sorted(os.listdir(lib_)))
        return None if len(asked) == 1 else "the source is not the file that was read"
    err = tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True, verify=True,
                                  recheck=recheck)
    assert err == "the source is not the file that was read"
    assert len(asked) == 2 and asked[0] == ["photo (2).tif"], asked
    assert len(asked[1]) == 2, "the second question comes after the copy was made and compared"
    assert dst.read_bytes() == b"THE ORIGINAL" and src.exists()
    assert os.listdir(lib_) == ["photo (2).tif"], "the temp sibling stayed"
    assert tw.land_staged_file(str(src), str(dst), "abcd1234", replace=True, recheck=lambda: "no") \
        == ("error", "no")
    # refused before the first rename: nothing is copied at all
    copies = []
    monkeypatch.setattr(tw.shutil, "copy2", lambda *a, **k: copies.append(a))
    assert tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True,
                                   recheck=lambda: "no") == "no"
    assert copies == [] and dst.read_bytes() == b"THE ORIGINAL" and src.exists()


def during_the_copy(monkeypatch, victim, action):
    """shutil.copy2 that runs `action` once, right after it copied a file to a temp sibling of
    `victim`: what another program does while a large staged file is copied from another
    volume. Returns the list that gets an entry when it happened."""
    real = shutil.copy2
    done = []

    def copy2(src, dst, *a, **k):
        out = real(src, dst, *a, **k)
        if not done and str(dst).lower().startswith(str(victim).lower() + "."):
            done.append(str(dst))
            action()
        return out
    monkeypatch.setattr(tw.shutil, "copy2", copy2)
    return done


@needs_tools
@pytest.mark.parametrize("what", ["changed", "gone"])
@pytest.mark.parametrize("backend_name", ["mode8", "copy_exif"])
def test_a_source_saved_or_gone_during_the_copy_from_another_volume(
        tmp_path, lib, monkeypatch, capsys, backend_name, what):
    """The comparison ran only BEFORE the landing: with a staging folder on another volume
    the old version's copy landed over a file saved while it was being copied (OK, exit 0), and
    the copy of a file that vanished meanwhile landed on its empty name."""
    folder, victim, other = lib
    os.remove(other)
    old = pixels(victim)
    if backend_name == "copy_exif":
        make_jpeg(victim.with_suffix(".jpg"), tmp_path / "plain")
    stg = tmp_path / "stg 一時 [x] 50%"
    other_volume(monkeypatch)
    done = during_the_copy(monkeypatch, victim,
                           (lambda: rewrite(victim)) if what == "changed" else (lambda: victim.unlink()))
    if backend_name == "mode8":
        rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder, "--staging-dir", stg,
                                  "--force-sequential"], tmp_path, monkeypatch, capsys)
        changed_line = f"ERROR ({cz.SOURCE_CHANGED}) | {VICTIM}"
    else:
        rc, out = in_process(cx, ["--input-dir", folder, "--compress-zip", "--staging-dir", stg,
                                  "--workers", 1], tmp_path, monkeypatch, capsys)
        changed_line = f"ERROR (the TIFF changed while it was being compressed - left as it is) | {VICTIM}"
    assert len(done) == 1, f"the copy route was not taken:\n{out}"
    assert rc == 1, out
    assert leftovers(folder) == [], "the temp sibling of the refused landing stayed"
    if what == "changed":
        assert changed_line in out, out
        assert compression(victim) == "Uncompressed" and pixels(victim) != old, \
            "the file saved during the copy was replaced by the old version"
        assert not stg.exists() or os.listdir(stg) == [], "the staged copy of the old version stayed"
    else:
        kept = kept_path(out)
        assert kept.parent == stg and kept.exists() and compression(kept) == "Adobe Deflate", out
        assert pixels(kept) == old, "the kept copy is not the vanished photo"
        assert not victim.exists(), "the copy was landed on the vanished photo's name"


SECOND_VOLUME = os.environ.get("TW_SECOND_VOLUME", "")


@needs_tools
@pytest.mark.skipif(not SECOND_VOLUME, reason="TW_SECOND_VOLUME (a folder on another volume) not set")
@pytest.mark.parametrize("copy", ["good", "bad"])
def test_mode8_with_a_staging_folder_on_a_real_second_volume(tmp_path, lib, monkeypatch, capsys, copy):
    """Owner's decision D-3: the same landing with a staging folder on a real second volume
    (TW_SECOND_VOLUME). No double of the rename: Windows itself refuses it across volumes."""
    folder, victim, other = lib
    victim = victim.rename(victim.with_suffix(".tiff"))
    before = md5(victim)
    stg = Path(SECOND_VOLUME) / f"stg {os.getpid()}_{time.time_ns()} 一時 [x] 50%"
    assert os.path.splitdrive(str(stg))[0].lower() != os.path.splitdrive(str(tmp_path))[0].lower()
    if copy == "bad":
        corrupting_copy(monkeypatch)
    try:
        rc, out = in_process(cz, ["--mode", 8, "--input-dir", folder, "--staging-dir", stg,
                                  "--delete-source", "--force-sequential"], tmp_path, monkeypatch, capsys)
        if copy == "good":
            assert rc == 0, out
            assert not victim.exists() and compression(victim.with_suffix(".tif")) == "Adobe Deflate"
            assert compression(other) == "Adobe Deflate"
        else:
            assert rc == 1 and "copy does not match the staged file" in out, out
            assert victim.exists() and md5(victim) == before
        assert leftovers(folder) == []
    finally:
        shutil.rmtree(stg, ignore_errors=True)


# --- item 3: no output is born under its final name --------------------------------------------

@needs_tools
def test_mode1_overwrite_a_damaged_source_leaves_the_earlier_copy(tmp_path, lib):
    """F1-1-05: magick failing on a damaged source made the backend delete the good copy an
    earlier run had written at the destination."""
    folder, victim, other = lib
    rc, out = backend("compress_tiff_zip.py", ["--mode", 1, "--input-dir", folder], tmp_path)
    assert rc == 0, out
    earlier = folder / "ZIP" / VICTIM
    good = md5(earlier)
    data = victim.read_bytes()
    victim.write_bytes(data[: int(len(data) * 0.6)])      # cut: a bad disk, a broken copy
    rc, out = backend("compress_tiff_zip.py", ["--mode", 1, "--input-dir", folder, "--overwrite"],
                      tmp_path)
    assert rc == 1 and "ERROR (magick)" in out, out
    assert md5(earlier) == good, "the earlier good copy was deleted or changed"
    assert leftovers(folder / "ZIP") == []
    # an --overwrite that works still replaces it
    rewrite(victim)
    rc, out = backend("compress_tiff_zip.py", ["--mode", 1, "--input-dir", folder, "--overwrite"],
                      tmp_path)
    assert rc == 0, out
    assert md5(earlier) != good and pixels(earlier) == pixels(victim)
    assert leftovers(folder / "ZIP") == []


_KILL_AT_EXIF = r'''import os, sys
sys.path.insert(0, sys.argv[1])
from tiff_workflow import common as tw
from tiff_workflow import copy_exif_to_tiff as cx
real = tw.exiftool
def exiftool(args, *a, **k):
    if "-o" in [str(x) for x in args] and "-EXIF:All#" in args:
        real(args, *a, **k)
        os._exit(9)          # killed once the TIFF with its EXIF is written, before it has its name
    return real(args, *a, **k)
tw.exiftool = exiftool
sys.exit(cx.main(sys.argv[2:]))
'''


@needs_tools
def test_copy_exif_output_dir_killed_at_the_exif_write_leaves_no_final_name(tmp_path, lib):
    """F1-3-05: the copy without EXIF had the final name, and every later run skipped it
    ("SKIP (exists in OutputDir)", exit 0)."""
    folder, victim, other = lib
    os.remove(other)
    make_jpeg(victim.with_suffix(".jpg"), tmp_path / "plain")
    out_dir = tmp_path / "out 出力 [x] 50%"
    driver = tmp_path / "kill_at_exif.py"
    driver.write_text(_KILL_AT_EXIF, encoding="utf-8")
    r = subprocess.run([sys.executable, str(driver), str(ROOT), "--input-dir", str(folder),
                        "--output-dir", str(out_dir), "--workers", "1"], cwd=str(tmp_path),
                       stdin=subprocess.DEVNULL, capture_output=True, env=env_off(), timeout=300)
    assert r.returncode == 9, r.stdout.decode("utf-8", "replace")
    assert not (out_dir / VICTIM).exists(), "a TIFF without EXIF got the final name"
    rc, out = backend("copy_exif_to_tiff.py", ["--input-dir", folder, "--output-dir", out_dir], tmp_path)
    assert rc == 0 and f"] OK | {VICTIM}" in out, out
    assert exif(out_dir / VICTIM, "-s", "-s", "-s", "-Make") == "FUJIFILM"
    assert compression(victim) == "Uncompressed" and not exif(victim, "-s", "-s", "-s", "-Make")


# --- item 4: a copy that vanished before it landed is never an OK ------------------------------

@needs_tools
@pytest.mark.parametrize("mode", [8, 9])
def test_a_written_copy_that_vanished_before_the_landing_is_an_error(tmp_path, lib, monkeypatch,
                                                                     capsys, mode):
    """F1-1-06: Done: 2 OK, exit 0, and the photo was still uncompressed."""
    folder, victim, other = lib

    def take_it():
        for p in list(folder.parent.rglob("*")):
            if p.is_file() and tw.LEFTOVER_NAME_RE.search(p.name) and VICTIM in p.name:
                p.unlink()
    step = "_move_staged" if mode == 8 else "_archive_originals"
    _wrap(monkeypatch, cz, step, take_it)
    rc, out = in_process(cz, ["--mode", mode, "--input-dir", folder.parent, "--workers", 2],
                         tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert any("the compressed file is gone before it could land" in e for e in error_lines(out)), out
    assert "Done: 1 OK |" in out, out
    assert compression(victim) == "Uncompressed" and compression(other) == "Adobe Deflate"


@needs_tools
def test_copy_exif_a_staged_zip_that_vanished_before_the_landing_is_an_error(tmp_path, lib,
                                                                             monkeypatch, capsys):
    """The same in copy-exif --compress-zip (its staging loop had the same silent `continue`;
    the review's mutant of it lived)."""
    folder, victim, other = lib
    for t in (victim, other):
        make_jpeg(t.with_suffix(".jpg"), tmp_path / "plain")

    def take_it():
        for p in list(folder.rglob("*")):
            if p.is_file() and tw.LEFTOVER_NAME_RE.search(p.name) and VICTIM in p.name:
                p.unlink()
    _wrap(monkeypatch, cx, "_move_staged", take_it)
    rc, out = in_process(cx, ["--input-dir", folder, "--compress-zip", "--workers", 2],
                         tmp_path, monkeypatch, capsys)
    assert rc == 1, out
    assert any("the compressed file is gone before it could land" in e for e in error_lines(out)), out
    assert "Done: 1 OK |" in out, out
    assert compression(victim) == "Uncompressed" and compression(other) == "Adobe Deflate"


# --- item 6: a stranded original at the end is exit 1 ------------------------------------------

@needs_tools
def test_a_stranded_original_that_is_not_restored_is_exit_1(tmp_path, lib):
    """Owner's decision 16: a scheduled preset must show it (the STRANDED lines are WARN)."""
    folder, victim, other = lib
    (folder / "OLD_TIFFs").mkdir()
    victim.rename(folder / "OLD_TIFFs" / VICTIM)           # a run killed between the renames
    rc, out = backend("compress_tiff_zip.py", ["--mode", 9, "--input-dir", folder.parent], tmp_path)
    assert rc == 1, out
    assert out.rstrip().splitlines()[-1].endswith(
        "exit 1: 1 original(s) stranded in OLD_TIFFs - run with --restore-stranded"), out
    assert "0 errors" in out, "no file failed: the exit code is the stranded original's"
    rc, out = backend("compress_tiff_zip.py", ["--mode", 9, "--input-dir", folder.parent,
                                               "--restore-stranded"], tmp_path)
    assert rc == 0, out
    assert compression(victim) == "Adobe Deflate"


# --- item 7: read-only and the spelling of the extension ---------------------------------------

@needs_tools
@windows_only
@pytest.mark.parametrize("mode", [8, 9])
def test_a_read_only_original_keeps_the_attribute_and_its_date(tmp_path, lib, mode):
    folder, victim, other = lib
    old_ns = 1_500_000_000 * 10 ** 9
    os.utime(victim, ns=(old_ns, old_ns))
    os.chmod(victim, stat.S_IREAD)
    try:
        rc, out = backend("compress_tiff_zip.py", ["--mode", mode, "--input-dir", folder.parent],
                          tmp_path)
        assert rc == 0, out
        assert compression(victim) == "Adobe Deflate"
        assert not os.stat(victim).st_mode & stat.S_IWRITE, "the read-only attribute is gone"
        assert os.stat(victim).st_mtime_ns == old_ns
    finally:
        for p in folder.rglob("*"):
            if p.is_file():
                os.chmod(p, stat.S_IWRITE | stat.S_IREAD)


@needs_tools
@windows_only
@pytest.mark.parametrize("staging", [False, True], ids=["worker-swap", "staging"])
def test_mode2_in_place_a_read_only_original_keeps_the_attribute(tmp_path, lib, staging):
    """Mode 2 with --output-dir on the input folder replaces the file in place: the worker's own
    swap without a staging folder, the staging loop with one (the review's mutant of the
    worker's swap lived)."""
    folder, victim, other = lib
    old_ns = 1_500_000_000 * 10 ** 9
    os.utime(victim, ns=(old_ns, old_ns))
    os.chmod(victim, stat.S_IREAD)
    args = ["--mode", 2, "--input-dir", folder, "--output-dir", folder]
    if staging:
        args += ["--staging-dir", tmp_path / "stg 一時 [x] 50%"]
    try:
        rc, out = backend("compress_tiff_zip.py", args, tmp_path)
        assert rc == 0, out
        assert compression(victim) == "Adobe Deflate"
        assert not os.stat(victim).st_mode & stat.S_IWRITE, "the read-only attribute is gone"
        assert os.stat(victim).st_mtime_ns == old_ns
        assert os.stat(other).st_mode & stat.S_IWRITE, "a file that was not read-only became so"
    finally:
        os.chmod(victim, stat.S_IWRITE | stat.S_IREAD)


@needs_tools
@pytest.mark.parametrize("mode", [8, 9])
def test_an_upper_case_extension_keeps_its_spelling(tmp_path, lib, mode):
    folder, victim, other = lib
    upper = victim.rename(folder / "IMG 伊豆 (1).TIF")
    rc, out = backend("compress_tiff_zip.py", ["--mode", mode, "--input-dir", folder.parent], tmp_path)
    assert rc == 0, out
    assert "IMG 伊豆 (1).TIF" in os.listdir(folder), os.listdir(folder)
    assert compression(upper) == "Adobe Deflate"
