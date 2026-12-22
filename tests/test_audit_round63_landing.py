"""Audit round 63b, step 2: how copy-exif lands. The states L0 to L18 of the round's plan: exiftool writes a new
file beside the photo, tiffraw checks it, one rename gives it the photo's name while the photo is still the file
that was read. Real exiftool, real holders of the file, real kills and a real Ctrl+C."""

import ctypes
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest

import exifgen as g
import tiffgen
from test_audit_round63_table import FUJI, HYPER, Pair, also
from test_ctrl_c import _RUN_SCRIPT, _SEND_CTRL_C, kill_tree, send_ctrl_c, wait_for
from tiff_workflow import common as tw
from tiff_workflow import copy_exif_to_tiff as cx
from tiff_workflow import tiffraw as tr

pytestmark = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")
windows = pytest.mark.skipif(os.name != "nt", reason="Windows' sharing modes")
REPO = Path(__file__).resolve().parent.parent
OLD_DATE = 1_741_500_000_123_456_700
NOT_REPLACED = "ERROR (exiftool EXIF) | _DSF1.tif | "
CHANGED = "ERROR (the TIFF changed while its EXIF was being written - left as it is) | _DSF1.tif"


def dated(p):
    os.utime(p.tiff, ns=(OLD_DATE, OLD_DATE))
    p.bytes_before = p.tiff.read_bytes()
    return p


def names(p):
    return sorted(x.name for x in p.dir.iterdir())


def untouched(p):
    return p.tiff.read_bytes() == p.bytes_before and os.stat(p.tiff).st_mtime_ns == OLD_DATE and names(p) == [
        "_DSF1.jpg", "_DSF1.tif"]


def main(monkeypatch, capsys, p, *args):
    """copy-exif in this process: (exit code, its one result line)."""
    monkeypatch.chdir(p.cwd)
    rc = cx.main(["--input-dir", str(p.dir), "--no-safe-mode", *map(str, args)])
    out = capsys.readouterr().out
    lines = [ln.split("] ", 1)[1] for ln in out.splitlines() if re.search(r"\| \[\d+/\d+\] ", ln)]
    assert len(lines) == 1, out
    return rc, lines[0]


def an_hour_later(monkeypatch, tmp_path):
    """The next run in this process takes every leftover for an old one. Its temp folder is its own: the run sweeps
    that too, and the shared one holds the containers of the other workers' runs in flight."""
    private = tmp_path / "private temp"
    private.mkdir(exist_ok=True)
    monkeypatch.setattr(tempfile, "tempdir", str(private))
    monkeypatch.setattr(tw, "LEFTOVER_MIN_AGE_S", 0)


class Holder:
    """Another program that has the file open, sharing what `share` says (1 read, 2 write, 4 delete)."""

    def __init__(self, path, share):
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateFileW.restype = ctypes.c_void_p
        k.CloseHandle.argtypes = [ctypes.c_void_p]
        self.k, self.h = k, k.CreateFileW(str(path), 0x80000000, share, None, 3, 0, None)
        assert self.h and self.h != ctypes.c_void_p(-1).value, "could not hold the file: the test would prove nothing"

    def close(self):
        if self.h:
            self.k.CloseHandle(ctypes.c_void_p(self.h))
        self.h = None

    def __enter__(self):
        return self

    def __exit__(self, *_):
        self.close()


# --- L0, L1: nobody is in the way ---------------------------------------------------------------------------

@pytest.mark.parametrize("folder", ["plain", "50%d 伊豆沼 [x] 100%off"])
def test_l0_l1_twice(tmp_path, folder):
    """The date to the nanosecond, no file left behind, and a second run that writes the same bytes."""
    p = dated(Pair(tmp_path, folder=folder))
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    first = p.tiff.read_bytes()
    assert first != p.bytes_before and os.stat(p.tiff).st_mtime_ns == OLD_DATE
    assert names(p) == ["_DSF1.jpg", "_DSF1.tif"]
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert p.tiff.read_bytes() == first and os.stat(p.tiff).st_mtime_ns == OLD_DATE


def test_the_photo_itself_is_never_given_to_exiftool_to_write(tmp_path, monkeypatch, capsys):
    """The one place that may say -overwrite_original is the restore onto a file of ours."""
    calls = []
    real = tw.exiftool

    def spy(args, *a, **k):
        calls.append([str(x) for x in args])
        return real(args, *a, **k)
    monkeypatch.setattr(tw, "exiftool", spy)
    p = Pair(tmp_path)
    assert main(monkeypatch, capsys, p)[0] == 0
    writes = [c for c in calls if any(a.startswith("-tagsfromfile") for a in c)]
    assert len(writes) == 1 and "-o" in writes[0] and not any("overwrite_original" in a for c in calls for a in c)
    sources = {f: (REPO / "tiff_workflow" / f).read_text(encoding="utf-8")
               for f in ("common.py", "copy_exif_to_tiff.py", "compress_tiff_zip.py", "generate_thumbnails.py")}
    found = {f: len(re.findall(r'"-overwrite_original', s)) for f, s in sources.items()}
    assert found == {"common.py": 1, "copy_exif_to_tiff.py": 0, "compress_tiff_zip.py": 0, "generate_thumbnails.py": 0}
    assert '"-overwrite_original"' in sources["common.py"].split("def _restore_metadata_args", 1)[1].split("\ndef ", 1)[0]


# --- L2 to L5: another program has the photo open ------------------------------------------------------------

def shared(path):
    """The same file by this computer's own share, or None."""
    p = Path("\\\\localhost\\" + str(path).replace(":", "$", 1))
    return p if os.path.exists(p) else None


@windows
@pytest.mark.parametrize("by_share", [False, True])
@pytest.mark.parametrize("share", [7, 3], ids=["may delete", "may not delete"])
def test_l2_l3_l4_held(tmp_path, share, by_share):
    """A viewer that allows deleting stops the rename as well. On a share v3.4.0 left only `_exiftool_tmp` (ET-01)."""
    p = dated(Pair(tmp_path))
    if by_share:
        p.dir, p.tiff, p.source = shared(p.dir), shared(p.tiff), shared(p.source)
        if p.dir is None:
            pytest.skip("no administrative share")
    with Holder(p.tiff, share):
        t0 = time.time()
        line = p.run(exit_code=1)
        assert line == NOT_REPLACED + "it is open in another program" and time.time() - t0 > 1.5
        assert p.run("--dry-run", exit_code=1) == line, "the dry run says it too"
        assert untouched(p)
    assert untouched(p), "not when the other program lets go either"
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert os.stat(p.tiff).st_mtime_ns == OLD_DATE and names(p) == ["_DSF1.jpg", "_DSF1.tif"]


@windows
def test_l5_the_holder_leaves_within_a_second(tmp_path, monkeypatch, capsys):
    p = dated(Pair(tmp_path))
    holder = Holder(p.tiff, 7)
    real = tw.land_over_photo

    def landing(*a, **k):
        threading.Timer(0.5, holder.close).start()
        return real(*a, **k)
    monkeypatch.setattr(tw, "land_over_photo", landing)
    assert main(monkeypatch, capsys, p) == (0, "OK | _DSF1.tif <= _DSF1.jpg")
    assert names(p) == ["_DSF1.jpg", "_DSF1.tif"] and p.tiff.read_bytes() != p.bytes_before


@windows
def test_a_stop_does_not_wait_for_the_holder(tmp_path):
    p = dated(Pair(tmp_path))
    side = p.dir / "side"
    side.write_bytes(b"new")
    with Holder(p.tiff, 7):
        t0 = time.time()
        assert tw.land_over_photo(str(side), str(p.tiff), tw.file_identity(p.tiff), lambda: True) == (
            "same", "it is open in another program")
        assert time.time() - t0 < 1


@windows
def test_a_photo_that_may_not_be_replaced_is_not_called_open(tmp_path):
    """The reason is the system's own where nobody holds the file."""
    p = dated(Pair(tmp_path))
    real = tw.move_file_replacing

    def denied(src, dst):
        e = PermissionError(13, "Access is denied", str(src), 5, str(dst))
        raise e
    tw.move_file_replacing, waits = denied, tw.LANDING_WAITS
    tw.LANDING_WAITS = (0.01,)
    try:
        state, why = tw.land_over_photo(str(p.dir / "x"), str(p.tiff), tw.file_identity(p.tiff))
    finally:
        tw.move_file_replacing, tw.LANDING_WAITS = real, waits
    assert state == "same" and "denied" in why and "another program" not in why and str(p.dir) not in why


# --- L6 to L8: the photo changed, or went, while its EXIF was being written ------------------------------------

def new_date(p):
    p.tiff.write_bytes(p.bytes_before + b"edited")


def same_size_and_date(p):
    """What `exiftool -P` leaves: a new file under the name, its size and date the same to the nanosecond."""
    other = p.dir / "other"
    other.write_bytes(p.bytes_before[:-3] + b"xyz")
    os.replace(other, p.tiff)
    os.utime(p.tiff, ns=(OLD_DATE, OLD_DATE))


def gone(p):
    os.remove(p.tiff)


MOMENTS = {"during the write": "exiftool", "before the check": "exif_copy_diff", "before the rename": "source_state"}


def at(monkeypatch, moment, p, change):
    """Let another program do `change` once, at a moment of the pair's work."""
    name = MOMENTS[moment]
    real, done = getattr(tw, name), []

    def hooked(*a, **k):
        if name == "exiftool" and "-o" not in a[0]:
            return real(*a, **k)
        after = real(*a, **k) if name == "exiftool" else None
        if not done:
            done.append(True)
            change(p)
        return after if name == "exiftool" else real(*a, **k)
    monkeypatch.setattr(tw, name, hooked)
    return done


@pytest.mark.parametrize("to_folder", [False, True])
@pytest.mark.parametrize("moment", MOMENTS)
@pytest.mark.parametrize("change", [new_date, same_size_and_date])
def test_l6_l7_an_edit_stays(tmp_path, monkeypatch, capsys, moment, change, to_folder):
    p = dated(Pair(tmp_path))
    done = at(monkeypatch, moment, p, change)
    out = tmp_path / "out"
    assert main(monkeypatch, capsys, p, *(["--output-dir", out] if to_folder else [])) == (1, CHANGED)
    assert done and p.tiff.read_bytes() != p.bytes_before
    assert p.tiff.read_bytes() in (p.bytes_before + b"edited", p.bytes_before[:-3] + b"xyz"), "the edit is there"
    assert names(p) == ["_DSF1.jpg", "_DSF1.tif"] and (not to_folder or os.listdir(out) == [])


@pytest.mark.parametrize("to_folder", [False, True])
def test_l8_a_photo_that_went_leaves_the_finished_copy(tmp_path, monkeypatch, capsys, to_folder):
    """The owner's decision 42: it may be the only one now. Never under the photo's name."""
    p = dated(Pair(tmp_path))
    at(monkeypatch, "before the rename", p, gone)
    out = tmp_path / "out"
    rc, line = main(monkeypatch, capsys, p, *(["--output-dir", out] if to_folder else []))
    assert rc == 1 and line.startswith("ERROR (the TIFF is gone - the copy with its EXIF was kept) | _DSF1.tif | ")
    side = Path(line.rsplit(" | ", 1)[1])
    assert side.parent == (out if to_folder else p.dir) and tw.LEFTOVER_NAME_RE.search(side.name)
    assert tr.exif_directories(side).entries["ExifIFD", 34855].value == b"\x64\x00"
    assert names(p) == (["_DSF1.jpg"] if to_folder else sorted(["_DSF1.jpg", side.name]))
    an_hour_later(monkeypatch, tmp_path)            # and no later run takes it while the photo is away
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode"]) == 0
    assert side.exists()


def test_a_photo_that_cannot_be_read_any_more_leaves_the_finished_copy(tmp_path, monkeypatch, capsys):
    p = dated(Pair(tmp_path))
    monkeypatch.setattr(tw, "source_state", lambda *a: "unknown")
    rc, line = main(monkeypatch, capsys, p)
    assert rc == 1 and line.startswith("ERROR (the TIFF cannot be read now - the copy with its EXIF was kept) | ")
    assert Path(line.rsplit(" | ", 1)[1]).exists() and p.tiff.read_bytes() == p.bytes_before


# --- L9 to L11: killed, stopped --------------------------------------------------------------------------------

_DRIVER = r'''import os, sys, time
sys.path.insert(0, os.environ["TW_REPO"])
from tiff_workflow import common as tw, copy_exif_to_tiff as cx
stage, mark = os.environ["TW_STAGE"], os.environ["TW_MARK"]
real = {n: getattr(tw, n) for n in ("exiftool", "exif_copy_diff", "land_over_photo", "move_file_replacing")}
def wait():
    open(mark, "w").write("here")
    end = time.time() + float(os.environ.get("TW_WAIT", "600"))
    while time.time() < end:
        time.sleep(0.05)
def exiftool(args, *a, **k):
    if "-o" in args and stage == "write":
        side = args[args.index("-o") + 1].replace("%%c", "%")
        out = real["exiftool"](args, *a, **k)
        whole = open(side, "rb").read()
        open(side, "wb").write(whole[:len(whole) // 2])
        wait()
        open(side, "wb").write(whole)
        return out
    return real["exiftool"](args, *a, **k)
def exif_copy_diff(*a, **k):
    if stage == "check":
        wait()
    return real["exif_copy_diff"](*a, **k)
def land_over_photo(*a, **k):
    if stage == "before the rename":
        wait()
    return real["land_over_photo"](*a, **k)
def move_file_replacing(*a, **k):
    out = real["move_file_replacing"](*a, **k)
    if stage == "after the rename":
        wait()
    return out
for n, f in (("exiftool", exiftool), ("exif_copy_diff", exif_copy_diff), ("land_over_photo", land_over_photo),
             ("move_file_replacing", move_file_replacing)):
    setattr(tw, n, f)
sys.exit(cx.main(sys.argv[1:]))
'''
STAGES = ["write", "check", "before the rename", "after the rename"]


def start(p, stage, tmp_path, *args, wait=600):
    """copy-exif in a console of its own, which stops at `stage`; returns once it is there."""
    mark, driver = tmp_path / "mark", tmp_path / "driver.py"
    driver.write_text(_DRIVER, encoding="utf-8")
    env = dict(os.environ, TW_REPO=str(REPO), TW_STAGE=stage, TW_MARK=str(mark), TW_WAIT=str(wait),
               PYTHONIOENCODING="utf-8")
    info = subprocess.STARTUPINFO()
    info.dwFlags |= subprocess.STARTF_USESHOWWINDOW
    log = open(tmp_path / "log.txt", "wb")
    proc = subprocess.Popen([sys.executable, "-c", _RUN_SCRIPT, str(driver), "--input-dir", str(p.dir), "--no-safe-mode", *args],
                            cwd=tmp_path, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log, startupinfo=info,
                            creationflags=subprocess.CREATE_NEW_CONSOLE)
    log.close()
    try:
        wait_for(mark.exists, 60, stage)
    except AssertionError:
        kill_tree(proc.pid)
        raise
    return proc


@windows
@pytest.mark.parametrize("stage", STAGES)
def test_l9_l10_killed(tmp_path, monkeypatch, stage):
    """The photo's name holds the whole old file or the whole new one; at most one sibling stays, which the next
    run after an hour takes away."""
    twin = Pair(tmp_path, folder="twin")
    twin.run()
    p = dated(Pair(tmp_path))
    proc = start(p, stage, tmp_path)
    kill_tree(proc.pid)
    proc.wait(30)
    left = [n for n in names(p) if n not in ("_DSF1.jpg", "_DSF1.tif")]
    if stage == "after the rename":
        assert p.tiff.read_bytes() == twin.tiff.read_bytes() and left == []
    else:
        assert p.tiff.read_bytes() == p.bytes_before and len(left) == 1 and tw.LEFTOVER_NAME_RE.search(left[0])
    assert os.stat(p.tiff).st_mtime_ns == OLD_DATE
    monkeypatch.chdir(tmp_path)
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode"]) == 0
    assert [n for n in names(p) if n not in ("_DSF1.jpg", "_DSF1.tif")] == left, "a fresh one may be another run's"
    an_hour_later(monkeypatch, tmp_path)
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode"]) == 0
    assert names(p) == ["_DSF1.jpg", "_DSF1.tif"] and p.tiff.read_bytes() == twin.tiff.read_bytes()


def press_twice(pid):
    """Two presses 30 ms apart, from one helper: after the first alone the console may be gone."""
    code = _SEND_CTRL_C.replace("k.GenerateConsoleCtrlEvent(0, 0)\n", "k.GenerateConsoleCtrlEvent(0, 0)\ntime.sleep(0.03)\n"
                                "k.GenerateConsoleCtrlEvent(0, 0)\n", 1)
    assert code.count("GenerateConsoleCtrlEvent") == 2
    r = subprocess.run([sys.executable, "-c", code, str(pid)], creationflags=subprocess.CREATE_NO_WINDOW, timeout=30)
    assert r.returncode == 0


@windows
@pytest.mark.parametrize("presses", [1, 2])
@pytest.mark.parametrize("stage", STAGES)
def test_l11_ctrl_c(tmp_path, stage, presses):
    """One press: nothing left behind. Two in a row may cut the clean-up: the photo is whole all the same."""
    twin = Pair(tmp_path, folder="twin")
    twin.run()
    p = dated(Pair(tmp_path))
    proc = start(p, stage, tmp_path, "--workers", "1")
    try:
        send_ctrl_c(proc.pid) if presses == 1 else press_twice(proc.pid)
        assert proc.wait(60) in ((130,) if presses == 1 else (130, 0xC000013A, 1)), (tmp_path / "log.txt").read_text("utf-8")
    finally:
        kill_tree(proc.pid)
    assert p.tiff.read_bytes() == (twin.tiff.read_bytes() if stage == "after the rename" else p.bytes_before)
    assert os.stat(p.tiff).st_mtime_ns == OLD_DATE
    left = [n for n in names(p) if n not in ("_DSF1.jpg", "_DSF1.tif")]
    assert left == [] or presses == 2 and len(left) == 1 and tw.LEFTOVER_NAME_RE.search(left[0]), left


@windows
def test_l11_ctrl_c_with_workers(tmp_path):
    """Two photos in work on the pool: each finishes its step or leaves its photo as it was."""
    p = dated(Pair(tmp_path))
    for n in ("a", "b"):
        shutil.copy2(p.tiff, p.dir / f"{n}.tif")
        shutil.copy2(p.source, p.dir / f"{n}.jpg")
    proc = start(p, "before the rename", tmp_path, "--workers", "2", wait=2)
    try:
        send_ctrl_c(proc.pid)
        assert proc.wait(60) == 130
    finally:
        kill_tree(proc.pid)
    assert not [n for n in names(p) if tw.is_leftover_name(n)]
    for n in ("a", "b", "_DSF1"):
        assert len(tr.read_structure(str(p.dir / f"{n}.tif")).pages) == 1


# --- L12, L13: exiftool does not do it --------------------------------------------------------------------------

@pytest.mark.parametrize("to_folder", [False, True])
def test_l12_the_disk_is_full(tmp_path, monkeypatch, capsys, to_folder):
    p = dated(Pair(tmp_path))
    real = tw.exiftool

    def full(args, *a, **k):
        if "-o" not in args:
            return real(args, *a, **k)
        Path(args[args.index("-o") + 1]).write_bytes(p.bytes_before[:100])
        raise tw.ToolError("exiftool exit 1", f"Error: Error writing output file - {p.tiff}\n", 1)
    monkeypatch.setattr(tw, "exiftool", full)
    out = tmp_path / "out"
    assert main(monkeypatch, capsys, p, *(["--output-dir", out] if to_folder else [])) == (
        1, "ERROR (exiftool EXIF) | _DSF1.tif | exiftool: Error writing output file")
    assert untouched(p) and (not to_folder or os.listdir(out) == [])


def test_an_exception_nobody_expected_leaves_nothing(tmp_path, monkeypatch, capsys):
    p = dated(Pair(tmp_path))

    def boom(*a, **k):
        raise RuntimeError("boom")
    monkeypatch.setattr(tw, "exif_copy_diff", boom)
    rc, line = main(monkeypatch, capsys, p)
    assert rc == 1 and line == "ERROR | _DSF1.tif | RuntimeError: boom" and untouched(p)


# --- L14, L15: beside the photo, in another folder ----------------------------------------------------------------

def test_l14_a_foreign_exiftool_tmp_does_not_stop_the_copy(tmp_path):
    """Set aside when it is old (round 49's test); a fresh one -- another exiftool at work -- no longer fails it."""
    p = dated(Pair(tmp_path))
    foreign = p.dir / "_DSF1.tif_exiftool_tmp"
    foreign.write_bytes(b"another program's")
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert foreign.read_bytes() == b"another program's"


def test_l15_a_read_only_photo(tmp_path):
    """In place an ERROR, in the dry run too: the rename would take it. Into another folder it is only read."""
    p = dated(Pair(tmp_path))
    os.chmod(p.tiff, 0o444)
    try:
        for args in ([], ["--dry-run"], ["--compress-zip"]):
            assert p.run(*args, exit_code=1) == "ERROR (exiftool EXIF) | _DSF1.tif | it is read-only"
        assert untouched(p) and tw.is_read_only(p.tiff)
        out = tmp_path / "out 50% 伊豆沼"
        assert p.run("--output-dir", out) == f"OK | _DSF1.tif <= _DSF1.jpg -> {out}"
        assert untouched(p) and os.listdir(out) == ["_DSF1.tif"] and os.stat(out / "_DSF1.tif").st_mtime_ns == OLD_DATE
        assert tr.exif_directories(out / "_DSF1.tif").entries["ExifIFD", 34855].value == b"\x64\x00"
    finally:
        os.chmod(p.tiff, 0o666)


def test_l15_the_two_routes_write_the_same_file(tmp_path):
    p = dated(Pair(tmp_path))
    out = tmp_path / "out"
    p.run("--output-dir", out)
    assert untouched(p)
    p.run()
    assert (out / "_DSF1.tif").read_bytes() == p.tiff.read_bytes()


@windows
@pytest.mark.parametrize("by_share", [False, True])
def test_a_photo_at_the_end_of_the_longest_path(tmp_path, by_share):
    """Its temp sibling is 26 characters longer, past what a plain path may have; on a share too."""
    root = shared(tmp_path) if by_share else tmp_path
    if root is None:
        pytest.skip("no administrative share")
    room = 259 - len(str(root)) - len("\\\\_DSF1.tif")
    if room < 5:
        pytest.skip("the temp folder is too deep")
    p = dated(Pair(root, folder="k" * room))
    assert len(str(p.tiff)) == 259
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    assert names(p) == ["_DSF1.jpg", "_DSF1.tif"] and os.stat(p.tiff).st_mtime_ns == OLD_DATE


# --- L18: the kinds of TIFF -------------------------------------------------------------------------------------

def kinds():
    rng = np.random.default_rng(63)
    rgb, small = rng.integers(0, 65536, (3, 40, 60)), rng.integers(0, 256, (3, 20, 30))
    xmp = (b'<x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">'
           b'<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/" xmp:Label="own"/></rdf:RDF></x:xmpmeta>')
    own = [(700, 1, list(xmp)), (33723, 7, list(b"\x1c\x02\x5a\x00\x04Izu\xe9")), (50000, 7, list(range(256)) * 9)]
    return {
        "big-endian": (">", [tiffgen.page(rgb, 2, bits=16, tags=own)]),
        "two pages": ("<", [tiffgen.page(rgb, 2, bits=16, tags=own), tiffgen.page(small, 2, deflate=True)]),
        "three pages, big-endian": (">", [tiffgen.page(rgb, 2, bits=16, predictor=2, compression=5),
                                          tiffgen.page(small, 2, tags=[(305, 2, [b"SilverFast\0"])]), tiffgen.page(rgb[:1], 1, bits=16)]),
        "infrared": ("<", [tiffgen.page(np.concatenate([rgb, rgb[:1]]), 2, bits=16, extras=(0,), tags=own)]),
        "tiles": ("<", [tiffgen.page(rgb, 2, bits=16, tile=(16, 16), deflate=True)])}


@pytest.mark.parametrize("kind", ["big-endian", "two pages", "three pages, big-endian", "infrared", "tiles"])
def test_l18_every_kind_of_tiff_keeps_its_pages_and_blocks(tmp_path, kind):
    end, pages = kinds()[kind]
    p = Pair(tmp_path)
    tiffgen.write(str(p.tiff), *pages, end=end)
    shutil.copy2(p.tiff, tmp_path / "before.tif")
    blocks = tr.read_structure(str(p.tiff))
    p.before = tr.exif_directories(p.tiff)
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    now = tr.read_structure(str(p.tiff))
    assert len(blocks.pages) == len(now.pages) == len(pages)
    if kind != "tiles" and "three" not in kind:
        for a, b in zip(tiffgen.read(str(tmp_path / "before.tif")), tiffgen.read(str(p.tiff))):
            assert (a[0] == b[0]).all()
    for i, (x, y) in enumerate(zip(blocks.pages, now.pages)):
        pairs = list(zip(tr.stored_picture(x, end), tr.stored_picture(y, end)))
        assert pairs and tr.same_stored(tmp_path / "before.tif", p.tiff, pairs)
        for code in (700, 33723, 50000, *([305] if i else [])):
            assert (x.tags.get(code) and x.tags[code].value) == (y.tags.get(code) and y.tags[code].value)
    assert p.value("ExifIFD", 34855) == 100


def test_l18_a_tag_over_64_mb(tmp_path):
    """Photoshop's layers: written by the real exiftool and compared from the files."""
    layers = bytes(range(256)) * (65 << 12)
    p = Pair(tmp_path, ifd0=HYPER + [(37724, "U", layers)])
    assert tr.read_structure(str(p.tiff)).pages[0].tags[37724].value is None
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    tag = tr.read_structure(str(p.tiff)).pages[0].tags[37724]
    with open(p.tiff, "rb") as f:
        f.seek(tag.offset)
        assert f.read(tag.size) == layers


def test_a_page_with_subifds_is_refused_before_the_write(tmp_path):
    """Decision 10: nothing here looks into them. In the dry run too."""
    p = Pair(tmp_path, ifd0=HYPER + [(330, "L", 0xFFFF)])
    data = bytearray(p.tiff.read_bytes())
    at0 = len(data)
    data += struct.pack("<HHHII", 1, 254, 4, 1, 1) + bytes(4)
    data = data.replace(struct.pack("<HHII", 330, 4, 1, 0xFFFF), struct.pack("<HHII", 330, 4, 1, at0))
    p.tiff.write_bytes(bytes(data))
    dated(p)
    for args in ([], ["--dry-run"], ["--compress-zip"]):
        assert p.run(*args, exit_code=1) == "ERROR (page 0 holds SubIFDs: not checked, so nothing is written) | _DSF1.tif"
    assert untouched(p)


def test_a_damaged_strip_stays_what_it_was(tmp_path):
    """The bytes are compared, not what they decode to: a photo with a damaged strip still gets its EXIF."""
    p = Pair(tmp_path)
    ramp = np.add.outer(np.arange(60), np.arange(80)) % 256
    tiffgen.write(str(p.tiff), tiffgen.page(np.stack([ramp] * 3), 2, deflate=True))
    page = tr.read_structure(str(p.tiff)).pages[0]
    at0 = tr.stored_picture(page, "<")[0][0]
    data = bytearray(p.tiff.read_bytes())
    data[at0 + 20] ^= 0x55
    p.tiff.write_bytes(bytes(data))
    assert p.run() == "OK | _DSF1.tif <= _DSF1.jpg"
    offset, size = tr.stored_picture(tr.read_structure(str(p.tiff)).pages[0], "<")[0]
    assert p.tiff.read_bytes()[offset:offset + size] == bytes(data[at0:at0 + size])


def test_the_profile_of_the_jpeg_is_checked_too(tmp_path):
    """--icc-policy always: tag 34675 is then the JPEG's, byte for byte; by default it is the TIFF's."""
    profile = bytes(range(200)) * 2
    icc = g.segment(0xE2, b"ICC_PROFILE\0\1\1" + profile)
    p = Pair(tmp_path, source=also(FUJI), ifd0=HYPER + [(34675, "U", b"the TIFF's" * 20)])
    p.source.write_bytes(g.jpeg_bytes(g.block(**FUJI), after=icc))
    p.run()
    assert tr.read_structure(str(p.tiff)).pages[0].tags[34675].value == b"the TIFF's" * 20
    line = p.run("--icc-policy", "always")
    tag = tr.read_structure(str(p.tiff)).pages[0].tags[34675]
    assert (tag.value == profile) == (line == "OK | _DSF1.tif <= _DSF1.jpg"), line
