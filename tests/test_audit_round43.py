"""Audit round 43 (3.4.0-dev9): copy-exif's landings; the wizard waits for the backend.

43.1 (A-1, copy-exif's path). copy-exif --output-dir looked at the destination once, when the
pair's worker started, and landed with os.replace: a photo another program (or another run
into the same --output-dir) saved there meanwhile was replaced, OK, exit 0. Now the copy (and
the staged ZIP of --compress-zip) lands with tw.move_file_to_empty, the rename that never
replaces; only what the worker SAW there may be replaced, with --overwrite (owner's answer
Q1(a)); whoever finds the name taken gets
`ERROR (the destination appeared during the run - not replaced) | <name> | <path>`, exit 1.

43.2 (A-2). A destination in --output-dir that cannot be READ (access denied, a share that
dropped) was "nothing there" (os.path.exists) and was replaced, without --overwrite. Now it is
`ERROR (the destination cannot be read - nothing written) | <name> | <path>`, also with
--overwrite -- compress's line since round 38, one text (tw.UNREADABLE_DESTINATION).

43.3 (E-2). Ctrl+C in the wizard killed the backend at once (taskkill /F /T): the clean-up the
backend promises (originals back, its temp and staged files removed) never ran. Now the wizard
says it is waiting, keeps printing the backend's lines and waits for it to end; a second
Ctrl+C, or BACKEND_STOP_GRACE_S passing, stops it by force (owner's answer Q13: 60 s, yes).

Real ImageMagick and exiftool where a backend runs; every path in a hostile folder (Japanese,
[ ], a space, parentheses; '%' where no .cmd stand-in reads the name). "Another program saves a
file there" is done by wrapping the step that lands. The Ctrl+C is real: the program under test
has a console of its own and a helper raises CTRL_C_EVENT there (tests/test_ctrl_c.py).
"""

import os
import re
import subprocess
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import copy_exif_to_tiff as cx  # noqa: E402
from backends import allow_read, deny_read  # noqa: E402
from test_auditfix_r1_landing import (HOSTILE, compression, in_process, leftovers,  # noqa: E402
                                      make_jpeg, make_tiff, md5, needs_tools)
from test_backend_invariants import FakeTools, exif_run, pair  # noqa: E402
from test_ctrl_c import (REPO, alive, kill_tree, photos, send_ctrl_c, slow_magick,  # noqa: E402,F401
                         wait_for)
from test_ctrl_c import leftovers as run_leftovers  # noqa: E402

#: the texts of the two ERROR lines (written out: the proof against the code before the round
#: fails on what the run DOES, not on a missing name)
APPEARED = "the destination appeared during the run - not replaced"
UNREADABLE = "the destination cannot be read - nothing written"

VICTIM = "DSCF0014 (2).tif"
OTHER = "DSCF0015 (3).tif"

windows_only = pytest.mark.skipif(os.name != "nt", reason="console control events and ACLs are Windows'")


def lines_with(out, text):
    return [ln for ln in out.splitlines() if text in ln]


def done_line(out):
    return next(ln for ln in out.splitlines() if "Done: " in ln)


@pytest.fixture
def session(tmp_path):
    """A Fuji session in a hostile folder: two TIFFs with their camera JPEGs; the --output-dir
    every session of the day writes into."""
    folder = tmp_path / HOSTILE / "S5Pro [1]"
    victim = make_tiff(folder, VICTIM, seed=1)
    other = make_tiff(folder, OTHER, seed=2)
    for t in (victim, other):
        make_jpeg(t.with_suffix(".jpg"), tmp_path / "plain")
    return folder, victim, other, tmp_path / "out 伊豆沼 [x] 50%"


def save_before(monkeypatch, names, dest_index, dest, intruder_seed=77):
    """Each `tw.<name>` saves another photo at `dest` (once, the first time one of them is
    called for that destination), then runs the real step: another program saving a file
    there after the worker looked and before the landing. Returns the list that gets the
    photo's MD5 when it happened."""
    done = []
    for name in names:
        real = getattr(tw, name, None)
        if real is None:
            continue

        def wrapped(*a, _real=real, **k):
            if not done and tw.same_path(str(a[dest_index]), str(dest)):
                make_tiff(Path(dest).parent, Path(dest).name, seed=intruder_seed, size=(48, 64))
                done.append(md5(dest))
            return _real(*a, **k)
        monkeypatch.setattr(tw, name, wrapped)
    return done


# --- 43.1: copy-exif --output-dir lands on an empty place ------------------------------------

CX_ROUTES = {
    # the copy, its EXIF written, renamed onto its name by the worker (land_copy)
    "output-dir": ([], ("move_file_replacing", "move_file_to_empty"), 1),
    # the staged ZIP of the copy, landed by the caller's thread (tw.land_staged_file)
    "output-dir-zip": (["--compress-zip"], ("land_staged_file",), 1),
    "output-dir-zip-staging": (["--compress-zip", "--staging-dir", "{stg}"], ("land_staged_file",), 1),
}


def _cx_route(tmp_path, session, monkeypatch, capsys, route, overwrite):
    folder, victim, other, out_dir = session
    extra, steps, index = CX_ROUTES[route]
    stg = tmp_path / "stg 一時 [x] 50%"
    extra = [a.replace("{stg}", str(stg)) for a in extra]
    dest = out_dir / VICTIM
    saved = save_before(monkeypatch, steps, index, dest)
    before = {p: md5(p) for p in (victim, other)}
    argv = ["--input-dir", folder, "--output-dir", out_dir, "--workers", 1] + extra
    if overwrite:
        argv.append("--overwrite")
    rc, out = in_process(cx, argv, tmp_path, monkeypatch, capsys)
    return folder, victim, other, out_dir, stg, dest, saved, before, rc, out


@needs_tools
@pytest.mark.parametrize("overwrite", [False, True], ids=["plain", "overwrite"])
@pytest.mark.parametrize("route", list(CX_ROUTES))
def test_copy_exif_never_replaces_a_photo_saved_in_the_output_dir_during_the_run(
        tmp_path, session, monkeypatch, capsys, route, overwrite):
    """A-1, copy-exif's path (a01_destination_appears.py, `cx`): the other program's photo is
    byte for byte as it was, one ERROR names it, the run exits 1 and the other pair lands as
    usual. With --overwrite too: the worker saw nothing there (owner's answer Q1(a))."""
    folder, victim, other, out_dir, stg, dest, saved, before, rc, out = _cx_route(
        tmp_path, session, monkeypatch, capsys, route, overwrite)
    assert saved, f"the landing step was not reached:\n{out}"
    assert md5(dest) == saved[0], f"the other program's photo was replaced:\n{out}"
    errors = lines_with(out, f"ERROR ({APPEARED}) | ")
    assert len(errors) == 1 and errors[0].endswith(f" | {VICTIM} | {dest}"), out
    assert rc == 1, out
    assert re.search(r"Done: 1 OK.* \| 1 errors \|", done_line(out)), done_line(out)
    assert {p: md5(p) for p in (victim, other)} == before, "a source was touched"
    assert (out_dir / OTHER).exists(), "the other pair did not land"
    if "--compress-zip" in CX_ROUTES[route][0]:
        assert compression(out_dir / OTHER) == "Adobe Deflate", out
    assert leftovers(out_dir) == [] and leftovers(folder) == [], "a temp or staged file stayed"
    assert not stg.exists() or os.listdir(stg) == [], f"staged files stayed: {os.listdir(stg)}"


@needs_tools
@pytest.mark.parametrize("route", list(CX_ROUTES))
def test_copy_exif_overwrite_still_replaces_what_the_worker_saw_there(
        tmp_path, session, monkeypatch, capsys, route):
    """The control (passes before the round too): an earlier output that was there when the
    worker looked is replaced with --overwrite, a read-only one included."""
    folder, victim, other, out_dir = session
    earlier = make_tiff(out_dir, VICTIM, seed=55)
    os.chmod(earlier, 0o444)
    old = md5(earlier)
    extra = [a.replace("{stg}", str(tmp_path / "stg [x]")) for a in CX_ROUTES[route][0]]
    rc, out = in_process(cx, ["--input-dir", folder, "--output-dir", out_dir, "--workers", 1,
                              "--overwrite"] + extra, tmp_path, monkeypatch, capsys)
    assert rc == 0, out
    assert md5(out_dir / VICTIM) != old, f"the earlier output was not replaced:\n{out}"
    assert lines_with(out, "ERROR") == [], out


@needs_tools
def test_copy_exif_without_overwrite_still_skips_what_is_there(tmp_path, session, monkeypatch, capsys):
    """The control: no --overwrite, an earlier output there -> SKIP, untouched."""
    folder, victim, other, out_dir = session
    earlier = make_tiff(out_dir, VICTIM, seed=55)
    old = md5(earlier)
    rc, out = in_process(cx, ["--input-dir", folder, "--output-dir", out_dir, "--workers", 1],
                         tmp_path, monkeypatch, capsys)
    assert rc == 0, out
    assert lines_with(out, f"SKIP (exists in OutputDir) | {VICTIM}"), out
    assert md5(earlier) == old


# --- 43.2: an unreadable destination is not an empty one -------------------------------------

@needs_tools
@windows_only
@pytest.mark.parametrize("extra", [[], ["--overwrite"], ["--compress-zip"],
                                   ["--compress-zip", "--overwrite"]],
                         ids=["plain", "overwrite", "zip", "zip-overwrite"])
def test_copy_exif_never_writes_onto_a_destination_it_cannot_read(
        tmp_path, session, monkeypatch, capsys, extra):
    """A-2 (a05_unreadable_destination_copy_exif.py): the destination is denied for real
    (tests/backends.py deny_read: os.stat raises WinError 5, os.path.exists says False). It
    was replaced -- without --overwrite. Now nothing is written there, also with --overwrite,
    and the line is compress's."""
    folder, victim, other, out_dir = session
    there = make_tiff(out_dir, VICTIM, seed=77)            # an earlier session's photo
    old = md5(there)
    deny_read(there)
    try:
        assert not os.path.exists(there), "the deny did not take"
        rc, out = in_process(cx, ["--input-dir", folder, "--output-dir", out_dir, "--workers", 1]
                             + extra, tmp_path, monkeypatch, capsys)
    finally:
        allow_read(there)
    assert md5(there) == old, f"the file that could not be read was replaced:\n{out}"
    assert lines_with(out, f"ERROR ({UNREADABLE}) | {VICTIM} | {there}"), out
    assert rc == 1, out
    assert (out_dir / OTHER).exists(), "the other pair did not land"
    assert leftovers(out_dir) == [], "a temp copy stayed"


@pytest.fixture
def tools(monkeypatch):
    return FakeTools(monkeypatch)


def test_copy_exif_zip_destination_that_cannot_be_read_is_not_written(tools, tmp_path, monkeypatch):
    """The second look (copy_exif_to_tiff.py, the ZIP's destination when no copy was made): a
    destination there that cannot be read was "nothing there". Reached by a Pair whose
    destination name differs from the TIFF's, in its own folder; os.stat refuses that one."""
    folder = tmp_path / "伊豆沼 [FINAL] 50%off x"
    folder.mkdir()
    photo = folder / "photo (1).tif"
    photo.write_bytes(b"ORIGINAL")
    photo.with_suffix(".jpg").write_bytes(b"JPEG")
    dest = folder / "photo (1)_v2.tif"
    dest.write_bytes(b"SOMEONE ELSE'S")
    real_stat = os.stat

    def stat(p, *a, **k):
        if tw.same_path(str(p), str(dest)):
            raise PermissionError(13, "Access is denied", str(p))
        return real_stat(p, *a, **k)
    monkeypatch.setattr(os, "stat", stat)
    monkeypatch.setattr(os.path, "exists", lambda p: False if tw.same_path(str(p), str(dest))
                        else os.path.lexists(p))
    r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg"),
                                                         dest_name=dest.name),
                        str(folder), str(folder), 1.0)
    monkeypatch.undo()
    assert r.line == f"ERROR ({UNREADABLE}) | {photo.name} | {dest}", r.line
    assert r.staged is None
    assert dest.read_bytes() == b"SOMEONE ELSE'S"


@pytest.mark.parametrize("extra", [[], ["--compress-zip"],
                                   ["--compress-zip", "--staging-dir", "{stg}"]],
                         ids=["copy", "zip", "zip-staged"])
def test_copy_exif_landing_onto_an_empty_name_never_replaces(tools, tmp_path, extra):
    """FakeTools: with --output-dir and nothing there, no landing of copy-exif calls
    move_file_replacing (it replaced on every run until this round)."""
    folder = tmp_path / "伊豆沼 [FINAL] 50%off x"
    folder.mkdir()
    photo = folder / "photo (1).tif"
    photo.write_bytes(b"ORIGINAL")
    photo.with_suffix(".jpg").write_bytes(b"JPEG")
    out = tmp_path / "out [x] 夏"
    extra = [a.replace("{stg}", str(tmp_path / "stg 一時 [x]")) for a in extra]
    run = exif_run("--output-dir", str(out), "--workers", "1", *extra)
    cx.process_folder(run, str(folder))
    assert (run.ok, run.err) == (1, 0), run.log.lines
    assert (out / photo.name).exists()
    assert "replace" not in tools.events, "a landing onto an empty name replaced"


def test_pair_result_carries_what_the_worker_saw(tools, tmp_path):
    """PairResult.dst_seen: the staged ZIP may replace only what the worker saw (with
    --overwrite); nothing seen -> False."""
    folder = tmp_path / "伊豆沼 [FINAL] x"
    folder.mkdir()
    photo = folder / "photo (1).tif"
    photo.write_bytes(b"ORIGINAL")
    photo.with_suffix(".jpg").write_bytes(b"JPEG")
    out = tmp_path / "out [x]"
    out.mkdir()
    for there, expect in ((False, False), (True, True)):
        if there:
            (out / photo.name).write_bytes(b"EARLIER")
        r = cx.process_pair(exif_run("--compress-zip", "--output-dir", str(out), "--overwrite"),
                            pair(photo, photo.with_suffix(".jpg")), str(out), str(out), 1.0)
        assert r.staged, r.line
        assert getattr(r, "dst_seen", None) is expect, r
        tw.remove_quietly(str(out / r.staged))


def test_one_text_for_an_unreadable_destination():
    """compress and copy-exif say it with the same words: one copy, in common."""
    from tiff_workflow import compress_tiff_zip as cz
    assert getattr(tw, "UNREADABLE_DESTINATION", None) == UNREADABLE
    assert not hasattr(cz, "_UNREADABLE_DESTINATION"), "a second copy of the text"


# --- 43.3: Ctrl+C in the wizard: the backend cleans up first ---------------------------------

def _wizard_driver(cmd, grace=None):
    """The wizard's run_subprocess on `cmd`, with the plain screen; every taskkill it runs is
    printed as TASKKILL (the wizard's one way to stop a process tree by force)."""
    return (
        "import ctypes, sys\n"
        "ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)\n"
        f"sys.path.insert(0, {str(REPO)!r})\n"
        "from tiff_workflow import wizard as ct\n"
        "ct.RICH_AVAILABLE = False\nct.console = None\n"
        + (f"ct.BACKEND_STOP_GRACE_S = {grace}\n" if grace is not None else "")
        + "real = ct._run_captured\n"
        "def spy(args, *a, **k):\n"
        "    if args and str(args[0]).lower().startswith('taskkill'):\n"
        "        print('TASKKILL', flush=True)\n"
        "    return real(args, *a, **k)\n"
        "ct._run_captured = spy\n"
        f"rc = ct.run_subprocess({[str(c) for c in cmd]!r})\n"
        "print('RC=%d' % rc, flush=True)\n"
    )


def _start(driver, tmp_path, env=None):
    out_file = tmp_path / "wizard_output.txt"
    out = open(out_file, "wb")
    env = env or dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="",
                      PYTHONIOENCODING="utf-8", TIFFWORKFLOW_NO_UPDATE_CHECK="1")
    # what the wizard prints reaches the file at once: the test waits on its lines
    env = dict(env, PYTHONUNBUFFERED="1")
    p = subprocess.Popen([sys.executable, "-c", driver], cwd=str(tmp_path), env=env,
                         stdin=subprocess.DEVNULL, stdout=out, stderr=subprocess.STDOUT,
                         creationflags=subprocess.CREATE_NO_WINDOW)
    return p, out, out_file


def _text(out_file):
    return out_file.read_text(encoding="utf-8", errors="replace")


_POLITE = (
    "import os, sys, time\n"
    "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
    "print('backend ready', flush=True)\n"
    "try:\n"
    "    time.sleep(600)\n"
    "except KeyboardInterrupt:\n"
    "    print('Interrupted! Cleaning up staging files...', flush=True)\n"
    "    time.sleep(2.0)\n"                         # the clean-up takes its time
    "    open(sys.argv[2], 'w').write('cleaned')\n"
    "    print('CLEAN-UP DONE', flush=True)\n"
    "    sys.exit(130)\n"
)


@windows_only
def test_the_wizard_waits_for_the_backend_to_clean_up(tmp_path):
    """E-2: the backend got the same Ctrl+C and needs two seconds to put things back. The
    wizard says it waits, prints the backend's lines, never stops it by force (no taskkill),
    and still returns -1 with "Interrupted by user." (the multi-step workflows gate on it)."""
    folder = tmp_path / "伊豆沼 [FINAL] x"
    folder.mkdir()
    script = folder / "polite backend.py"
    script.write_text(_POLITE, encoding="utf-8")
    pid_file, done_file = folder / "pid.txt", folder / "done.txt"
    p, out, out_file = _start(_wizard_driver([sys.executable, script, pid_file, done_file]), tmp_path)
    try:
        wait_for(lambda: "backend ready" in _text(out_file), 60, "the backend stand-in")
        time.sleep(0.5)
        send_ctrl_c(p.pid)
        rc = p.wait(timeout=60)
    finally:
        out.close()
        if p.poll() is None:
            kill_tree(p.pid)
    text = _text(out_file)
    assert rc == 0, text
    assert done_file.exists(), f"the backend's clean-up was cut short:\n{text}"
    assert "Stopping: the backend is putting things back - Ctrl+C again to stop it now" in text, text
    assert text.index("Interrupted! Cleaning up") < text.index("CLEAN-UP DONE") \
        < text.index("Interrupted by user.") < text.index("RC=-1"), text
    assert "TASKKILL" not in text, f"a backend that ended by itself was killed:\n{text}"


def _stubborn(tmp_path):
    """A process that ignores Ctrl+C and starts a child that does the same: only being KILLED
    ends them (tests/test_ctrl_c.py's)."""
    script = tmp_path / "stubborn [x] 伊豆沼.py"
    script.write_text(
        "import ctypes, os, subprocess, sys, time\n"
        "ctypes.windll.kernel32.SetConsoleCtrlHandler(None, True)\n"
        "open(sys.argv[1], 'w').write(str(os.getpid()))\n"
        "if len(sys.argv) > 2:\n"
        "    subprocess.Popen([sys.executable, __file__, sys.argv[2]])\n"
        "print('child ready', flush=True)\n"
        "time.sleep(600)\n", encoding="utf-8")
    return script


def _pids(*files):
    return [int(f.read_text()) for f in files]


@windows_only
def test_a_backend_that_does_not_stop_is_killed_after_the_grace(tmp_path):
    """BACKEND_STOP_GRACE_S (read, never a literal): the stubborn backend and its child are
    stopped by force once it passes -- not before."""
    script = _stubborn(tmp_path)
    a, b = tmp_path / "a.pid", tmp_path / "b.pid"
    p, out, out_file = _start(_wizard_driver([sys.executable, script, a, b], grace=3), tmp_path)
    pids = []
    try:
        wait_for(lambda: a.exists() and b.exists() and a.read_text() and b.read_text(), 60,
                 "the stand-in and its child")
        pids = _pids(a, b)
        time.sleep(0.5)
        send_ctrl_c(p.pid)
        t0 = time.time()
        rc = p.wait(timeout=60)
        took = time.time() - t0
        text = _text(out_file)
        assert rc == 0 and "RC=-1" in text and "Interrupted by user." in text, text
        assert "The backend did not stop within 3 s: stopped now." in text, text
        assert took >= 2.5, f"stopped after {took:.1f} s, before the grace:\n{text}"
        wait_for(lambda: not any(alive(x) for x in pids), 20, "the stand-in and its child to be gone")
    finally:
        out.close()
        if p.poll() is None:
            kill_tree(p.pid)
        for x in pids:
            if alive(x):
                kill_tree(x)


@windows_only
def test_a_second_ctrl_c_stops_the_backend_at_once(tmp_path):
    """The way out of the wait, said in its message: the second Ctrl+C stops the backend and
    what it started at once, long before the 60 s."""
    script = _stubborn(tmp_path)
    a, b = tmp_path / "a.pid", tmp_path / "b.pid"
    p, out, out_file = _start(_wizard_driver([sys.executable, script, a, b]), tmp_path)
    pids = []
    try:
        wait_for(lambda: a.exists() and b.exists() and a.read_text() and b.read_text(), 60,
                 "the stand-in and its child")
        pids = _pids(a, b)
        time.sleep(0.5)
        send_ctrl_c(p.pid)
        wait_for(lambda: "Stopping: the backend is putting things back" in _text(out_file), 20,
                 "the wizard to say it waits")
        assert p.poll() is None, _text(out_file)
        time.sleep(0.5)
        t0 = time.time()
        send_ctrl_c(p.pid)
        rc = p.wait(timeout=30)
        took = time.time() - t0
        text = _text(out_file)
        assert rc == 0 and "RC=-1" in text and "Stopped now." in text, text
        assert took < 20, f"the second Ctrl+C took {took:.1f} s"
        wait_for(lambda: not any(alive(x) for x in pids), 20, "the stand-in and its child to be gone")
    finally:
        out.close()
        if p.poll() is None:
            kill_tree(p.pid)
        for x in pids:
            if alive(x):
                kill_tree(x)


@needs_tools
@windows_only
@pytest.mark.parametrize("mode", ["8", "9"])
def test_ctrl_c_in_the_wizard_lets_compress_put_everything_back(tmp_path, slow_magick, mode):
    """repro_E2_wizard_ctrl_c.py: the wizard runs the real compress; Ctrl+C while a conversion
    is in flight. The backend's clean-up runs to its end: no _cs8_<id> folder, no temp or
    staged file, every original in its place -- as when the backend alone gets the Ctrl+C."""
    env, mark = slow_magick
    env = dict(env, TIFFWORKFLOW_NO_GAIN="", TIFFWORKFLOW_NO_UPDATE_CHECK="1")
    work, fast, slow = photos(tmp_path)
    before = {q.name: q.read_bytes() for q in (fast, slow)}
    cmd = [sys.executable, REPO / "convert_tiff.py", "compress", "--mode", mode, "--input-dir",
           work, "--force-sequential"] + (["--delete-source"] if mode == "8" else [])
    p, out, out_file = _start(_wizard_driver(cmd), tmp_path, env)
    try:
        wait_for(lambda: mark.exists() or p.poll() is not None, 120, "the slow conversion")
        assert p.poll() is None, _text(out_file)
        time.sleep(0.5)
        send_ctrl_c(p.pid)
        rc = p.wait(timeout=120)
    finally:
        out.close()
        if p.poll() is None:
            kill_tree(p.pid)
    time.sleep(1)
    text = _text(out_file)
    assert rc == 0 and "RC=-1" in text and "Interrupted by user." in text, text
    # what the clean-up leaves on disk first (killed at once, it left them all)
    assert run_leftovers(work) == [], text
    assert not [d for d in work.iterdir() if d.is_dir() and d.name.startswith("_cs8_")], \
        f"mode 8's staging folder stayed:\n{text}"
    # (with files this small the backend's clean-up can win the race against an immediate
    # taskkill; test_the_wizard_waits_for_the_backend_to_clean_up is the one that cannot)
    assert "TASKKILL" not in text, f"the backend was stopped by force:\n{text}"
    assert "Interrupted! Cleaning up staging files..." in text, \
        f"the backend's clean-up line was not printed:\n{text}"
    assert slow.read_bytes() == before[slow.name], "the photo in flight was touched"
    # the first photo was finished or was not: either way it is whole and in its place
    assert fast.exists(), "the first photo is not in its place"
    backup = work / "OLD_TIFFs" / fast.name
    if mode == "9":
        if backup.exists():
            assert backup.read_bytes() == before[fast.name]
        else:
            assert fast.read_bytes() == before[fast.name]
