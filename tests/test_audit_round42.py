"""Audit round 42 (3.4.0-dev8): a landing replaces only what the run may replace (A-1, A-4).

The destination was looked at once -- when the file was planned or when its worker started --
and the landing, minutes later on a real folder, was os.replace: a photo another program (or a
second run into the same flat output) saved there meanwhile was replaced without a word, and
both runs said OK. Now (owner's answer Q1, P-1, P-2):

- a file lands where the run saw nothing with tw.move_file_to_empty, the rename that never
  replaces; only the file's own source and, with --overwrite, what the run SAW at the
  destination are replaced (move_file_replacing);
- whoever finds the destination taken at landing time gets
  `ERROR (the destination appeared during the run - not replaced) | <name> | <path>`, the OK
  is taken back, the exit code is 1, the other file is left byte for byte and the source stays;
- modes 0/9 with a staging folder on another volume copy straight into the temp sibling (no
  temp sibling OF a temp sibling, A-4), and a Ctrl+C during that copy leaves no temp.

Real ImageMagick and exiftool where a backend runs; every path in a hostile folder (Japanese,
[ ], a space, '%', parentheses). "Another program saves a file there" is done by wrapping the
step that lands (the wrapper saves the file, then calls the real step), so it happens at the
same instant on every run.
"""

import inspect
import os
import re
import shutil
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from test_auditfix_r1_landing import (HOSTILE, OTHER, SECOND_VOLUME, VICTIM, backend,  # noqa: E402
                                      compression, in_process, leftovers, make_tiff, md5,
                                      needs_tools, other_volume, pixels)
from test_backend_invariants import compress_run  # noqa: E402

#: the text of the new ERROR line (tw.DESTINATION_APPEARED; written out here so that the
#: proof against the code before the round fails on the behaviour, not on a missing name)
APPEARED = "the destination appeared during the run - not replaced"


def appeared_lines(out):
    return [ln for ln in out.splitlines() if f"ERROR ({APPEARED}) | " in ln]


def done_line(out):
    return next(ln for ln in out.splitlines() if "Done: " in ln)


def call(fn, *a, **kw):
    """`fn(*a, **kw)` without the keywords `fn` does not take: the same test runs against the
    code before the round, where it must fail on what the landing DOES."""
    params = inspect.signature(fn).parameters
    return fn(*a, **{k: v for k, v in kw.items() if k in params})


def save_before(monkeypatch, module, name, dest_index, dest, intruder_seed=77):
    """`module.name` saves another photo at `dest` (once, the first time it is called for that
    destination), then runs the real step: another program saving a file there after the run
    looked and before it landed. Returns the list that gets an entry when it happened."""
    real = getattr(module, name)
    done = []

    def wrapped(*a, **k):
        if not done and tw.same_path(str(a[dest_index]), str(dest)):
            make_tiff(Path(dest).parent, Path(dest).name, seed=intruder_seed, size=(48, 64))
            done.append(md5(dest))
        return real(*a, **k)
    monkeypatch.setattr(module, name, wrapped)
    return done


@pytest.fixture
def lib(tmp_path):
    folder = tmp_path / HOSTILE / "NORITSU [1]"
    victim = make_tiff(folder, VICTIM, seed=1)
    other = make_tiff(folder, OTHER, seed=2)
    return folder, victim, other


# --- a01: the three routes of compress -------------------------------------------------------

ROUTES = {
    # mode 8 lands through its internal staging folder (_cs8_) and tw.land_staged_file
    "mode8-tiff-delete-source": (["--mode", 8, "--delete-source"], ".tiff", "", "land_staged_file"),
    # modes 0/9: the temp sibling, then complete_keep_original's swap
    "mode9-tiff": (["--mode", 9], ".tiff", "", "complete_keep_original"),
    # a copy mode with a staging folder: tw.land_staged_file
    "mode1-staging-dir": (["--mode", 1, "--staging-dir", "{stg}"], ".tif", "ZIP", "land_staged_file"),
}


def _route(tmp_path, lib, monkeypatch, capsys, route, overwrite=False):
    folder, victim, other = lib
    argv, ext, sub, step = ROUTES[route]
    if ext == ".tiff":
        victim = victim.rename(victim.with_suffix(".tiff"))
    stg = tmp_path / "stg 一時 [x] 50%"
    argv = [str(a).replace("{stg}", str(stg)) for a in argv]
    dest = folder / sub / VICTIM
    if step == "land_staged_file":
        saved = save_before(monkeypatch, tw, "land_staged_file", 1, dest)
    else:
        saved = save_before(monkeypatch, cz, "complete_keep_original", 3, dest)
    before = md5(victim)
    extra = ["--overwrite"] if overwrite else []
    rc, out = in_process(cz, argv + ["--input-dir", folder, "--force-sequential"] + extra,
                         tmp_path, monkeypatch, capsys)
    return folder, victim, other, dest, saved, before, rc, out, stg


@needs_tools
@pytest.mark.parametrize("overwrite", [False, True], ids=["plain", "overwrite"])
@pytest.mark.parametrize("route", list(ROUTES))
def test_a_photo_saved_at_the_destination_during_the_run_is_never_replaced(
        tmp_path, lib, monkeypatch, capsys, route, overwrite):
    """A-1 (a01_destination_appears.py): the other program's photo is still there byte for
    byte, the line says so, the run exits 1, the source is in its place and nothing went to
    OLD_TIFFs. With --overwrite too: the run saw nothing there, so it replaces nothing
    (owner's answer Q1(a))."""
    folder, victim, other, dest, saved, before, rc, out, stg = _route(
        tmp_path, lib, monkeypatch, capsys, route, overwrite)
    assert saved, f"the landing step was not reached:\n{out}"
    assert md5(dest) == saved[0], f"the other program's photo was replaced:\n{out}"
    lines = appeared_lines(out)
    assert len(lines) == 1 and lines[0].endswith(f" | {dest}"), out
    assert rc == 1, out
    assert re.search(r"Done: 1 OK .*\| 1 errors \|", done_line(out)), done_line(out)
    assert victim.exists() and md5(victim) == before, "the source left its place"
    assert not (folder / "OLD_TIFFs" / victim.name).exists(), "the source was archived"
    assert compression(other.parent / ROUTES[route][2] / OTHER) == "Adobe Deflate", \
        "the other file of the run landed as usual"
    assert leftovers(folder) == [], "a temp or staged file stayed next to the photos"
    if stg.exists():
        assert [p for p in stg.rglob("*") if p.is_file()] == [], "the staged copy stayed"


@needs_tools
@pytest.mark.parametrize("route", ["mode1-staging-dir", "mode1", "mode2-staging-dir"])
def test_overwrite_still_replaces_what_the_run_saw_there(tmp_path, lib, monkeypatch, capsys, route):
    """The control of Q1(a): an earlier copy that was at the destination when the run looked
    is replaced with --overwrite, as before."""
    folder, victim, other = lib
    out_dir = folder / "ZIP" if route.startswith("mode1") else tmp_path / "out [x] 夏 %d"
    argv = ["--mode", 1] if route.startswith("mode1") else ["--mode", 2, "--output-dir", out_dir]
    if route.endswith("staging-dir"):
        argv += ["--staging-dir", tmp_path / "stg 一時 [x] 50%"]
    earlier = make_tiff(out_dir, VICTIM, seed=50, size=(48, 64))
    old = md5(earlier)
    rc, out = in_process(cz, argv + ["--input-dir", folder, "--force-sequential", "--overwrite"],
                         tmp_path, monkeypatch, capsys)
    assert rc == 0 and appeared_lines(out) == [], out
    assert md5(earlier) != old and pixels(earlier) == pixels(victim)
    assert leftovers(out_dir) == []


@needs_tools
def test_overwrite_never_replaces_a_file_saved_after_the_run_looked(tmp_path, lib, monkeypatch, capsys):
    """Mode 2 into a flat folder with a staging folder and --overwrite: the output folder held
    nothing of that name when the worker looked; what is there at landing time stays."""
    folder, victim, other = lib
    out_dir = tmp_path / "out [x] 夏 %d"
    dest = out_dir / VICTIM
    saved = save_before(monkeypatch, tw, "land_staged_file", 1, dest)
    rc, out = in_process(cz, ["--mode", 2, "--input-dir", folder, "--output-dir", out_dir,
                              "--staging-dir", tmp_path / "stg 一時 [x] 50%", "--overwrite",
                              "--force-sequential"], tmp_path, monkeypatch, capsys)
    assert saved and md5(dest) == saved[0], out
    assert rc == 1 and len(appeared_lines(out)) == 1, out
    assert pixels(out_dir / OTHER) == pixels(other)


# --- a01b: two runs into one flat output --------------------------------------------------------

@needs_tools
def test_two_runs_into_one_flat_output_never_replace_each_others_photos(tmp_path, monkeypatch, capsys):
    """A-1, the everyday form (a01b_two_runs_one_flat_output.py, with --staging-dir): two rolls
    of film numbered the same way, two mode-2 runs into ONE flat --output-dir at the same time.
    Each planned out\\0001.tif while nothing was there. Here roll A's run lands all its photos
    right before roll B's first landing: B finds every name taken, replaces none of them, says
    so for each and exits 1. Both runs said OK before, and three of the six photos were gone."""
    base = tmp_path / HOSTILE
    out_dir = base / "flat [out] 夏"
    rolls = {}
    for r, roll in enumerate(("roll A 伊豆沼", "roll B [2]")):
        rolls[roll] = [make_tiff(base / roll, f"000{i} (x).tif", seed=100 * r + i) for i in range(1, 4)]
    a, b = rolls.values()
    b_before = [md5(p) for p in b]
    real = tw.land_staged_file
    ran = []

    def land(*args, **kw):
        if not ran:
            ran.append(backend("compress_tiff_zip.py",
                               ["--mode", 2, "--input-dir", a[0].parent, "--output-dir", out_dir,
                                "--staging-dir", base / "stage A [0]"], tmp_path))
        return real(*args, **kw)
    monkeypatch.setattr(tw, "land_staged_file", land)
    rc, out = in_process(cz, ["--mode", 2, "--input-dir", b[0].parent, "--output-dir", out_dir,
                              "--staging-dir", base / "stage B [1]", "--force-sequential"],
                         tmp_path, monkeypatch, capsys)
    assert ran and ran[0][0] == 0, ran
    assert sorted(p.name for p in out_dir.iterdir()) == [p.name for p in a]
    assert [pixels(out_dir / p.name) for p in a] == [pixels(p) for p in a], \
        "roll A's photos were replaced by roll B's"
    assert rc == 1 and len(appeared_lines(out)) == 3, out
    assert [md5(p) for p in b] == b_before, "roll B's photos left their place"
    assert [p for p in (base / "stage B [1]").rglob("*") if p.is_file()] == []


# --- modes 0/9: the swap itself ------------------------------------------------------------------

class TestKeepOriginal:
    """complete_keep_original: the destination is asked about right before the original moves,
    and the last rename never replaces (A-1 in modes 0/9 for a .tiff source)."""

    def _setup(self, tmp_path):
        d = tmp_path / HOSTILE / "roll 伊豆沼 [1]"
        d.mkdir(parents=True)
        src = d / "0014_14 (2).tiff"
        src.write_bytes(b"ORIGINAL")
        written = d / "0014_14 (2).tif.abcd1234_0123456789ab.tif"
        written.write_bytes(b"COMPRESSED")
        st = os.stat(src)
        return d, src, written, d / "0014_14 (2).tif", st

    def _keep(self, d, src, written, final, st, **kw):
        run = compress_run("--mode", "9")
        return call(cz.complete_keep_original, run, str(written), str(src), str(final),
                    str(d / "OLD_TIFFs"), st.st_size, st.st_mtime_ns, **kw)

    def test_a_file_that_appeared_before_the_swap_stays_and_the_original_too(self, tmp_path):
        d, src, written, final, st = self._setup(tmp_path)
        final.write_bytes(b"ANOTHER PROGRAM")
        err = self._keep(d, src, written, final, st, dst_seen=False)
        assert err == APPEARED, err
        assert final.read_bytes() == b"ANOTHER PROGRAM" and src.read_bytes() == b"ORIGINAL"
        assert not (d / "OLD_TIFFs").exists() and leftovers(d) == []

    def test_a_file_that_appeared_between_the_last_look_and_the_rename(self, tmp_path, monkeypatch):
        """The original is already in OLD_TIFFs when the other program saves its file: the
        rename refuses (FileExistsError), the original comes back, nothing is replaced."""
        d, src, written, final, st = self._setup(tmp_path)

        def at_the_rename(name):
            real = getattr(tw, name)

            def rename(a, b):
                if tw.same_path(b, str(final)) and not final.exists():
                    final.write_bytes(b"ANOTHER PROGRAM")
                return real(a, b)
            monkeypatch.setattr(tw, name, rename)
        at_the_rename("move_file_replacing")
        if hasattr(tw, "move_file_to_empty"):
            at_the_rename("move_file_to_empty")
        err = self._keep(d, src, written, final, st, dst_seen=False)
        assert err == APPEARED, err
        assert final.read_bytes() == b"ANOTHER PROGRAM" and src.read_bytes() == b"ORIGINAL"
        assert not (d / "OLD_TIFFs" / src.name).exists() and leftovers(d) == []

    def test_what_the_plan_saw_there_is_replaced(self, tmp_path):
        """The control: --overwrite with the file there when the run planned it (Q1(a))."""
        d, src, written, final, st = self._setup(tmp_path)
        final.write_bytes(b"AN EARLIER COPY")
        # what the plan saw: the file, by size and write time (audit round 50, round 42's m1)
        seen = ({"dst_seen_as": tw.file_identity(str(final))}
                if hasattr(tw, "file_identity") else {})
        assert self._keep(d, src, written, final, st, dst_seen=True, **seen) is None
        assert final.read_bytes() == b"COMPRESSED"
        assert (d / "OLD_TIFFs" / src.name).read_bytes() == b"ORIGINAL"


# --- the landing primitive and the copy from another volume (P-2, A-4) --------------------------

def _two_folders(tmp_path):
    stg, lib_ = tmp_path / "stg 一時 [x] 50%", tmp_path / HOSTILE
    stg.mkdir(parents=True)
    lib_.mkdir(parents=True)
    src = stg / "abcd1234_0123456789ab_0014_14 (2).tif"
    src.write_bytes(os.urandom(64 * 1024))
    return stg, lib_, src


def test_the_rename_that_never_replaces(tmp_path):
    """tw.move_file_to_empty: a rename onto a free name; onto a taken one FileExistsError and
    both files as they were."""
    stg, lib_, src = _two_folders(tmp_path)
    data = src.read_bytes()
    taken = lib_ / "0014_14 (2).tif"
    taken.write_bytes(b"TAKEN")
    with pytest.raises(FileExistsError):
        tw.move_file_to_empty(str(src), str(taken))
    assert taken.read_bytes() == b"TAKEN" and src.read_bytes() == data
    free = lib_ / "0015 新 [x].tif"
    tw.move_file_to_empty(str(src), str(free))
    assert free.read_bytes() == data and not src.exists()


@pytest.mark.parametrize("volume", ["same", "other"])
def test_a_landing_that_may_not_replace_finds_the_name_taken(tmp_path, monkeypatch, volume):
    """P-2: the file is there when the landing renames -- on the same volume, and on another
    one where it appears DURING the copy. The landing says DESTINATION_APPEARED, the file
    stays, the staged copy stays for its caller, no temp is left."""
    stg, lib_, src = _two_folders(tmp_path)
    dest = lib_ / "0014_14 (2).tif"
    if volume == "same":
        dest.write_bytes(b"ANOTHER PROGRAM")
    else:
        other_volume(monkeypatch)
        real = shutil.copy2

        def copy2(a, b, *x, **k):
            out = real(a, b, *x, **k)
            dest.write_bytes(b"ANOTHER PROGRAM")
            return out
        monkeypatch.setattr(tw.shutil, "copy2", copy2)
    kind, detail = call(tw.land_staged_file, str(src), str(dest), "abcd1234", replace=False)
    assert (kind, detail) == ("error", APPEARED)
    assert dest.read_bytes() == b"ANOTHER PROGRAM" and src.exists()
    assert os.listdir(lib_) == [dest.name], "a temp sibling stayed"


def interrupted_copy(monkeypatch):
    """shutil.copy2 that copies, then Ctrl+C arrives (KeyboardInterrupt) before it returns."""
    real = shutil.copy2

    def copy2(a, b, *x, **k):
        real(a, b, *x, **k)
        raise KeyboardInterrupt
    monkeypatch.setattr(tw.shutil, "copy2", copy2)


@pytest.mark.parametrize("into", ["temp sibling", "caller's temp"])
def test_ctrl_c_during_the_copy_from_another_volume_leaves_no_temp(tmp_path, monkeypatch, into):
    """A-4: the copy route removed its temp on an OSError only; Ctrl+C during a copy of a large
    scan left a full-size temp next to the photo. The caller's own temp (modes 0/9,
    dst_is_temp) goes the same way."""
    stg, lib_, src = _two_folders(tmp_path)
    data = src.read_bytes()
    photo = lib_ / "0014_14 (2).tif"
    photo.write_bytes(b"THE ORIGINAL")
    other_volume(monkeypatch)
    interrupted_copy(monkeypatch)
    if into == "temp sibling":
        with pytest.raises(KeyboardInterrupt):
            call(tw.move_file_into_place, str(src), str(photo), "abcd1234", replace=True)
    else:
        tmp = tw.new_temp_sibling_path(str(photo), "abcd1234")
        with pytest.raises(KeyboardInterrupt):
            call(tw.move_file_into_place, str(src), tmp, "abcd1234", replace=False,
                 dst_is_temp=True, verify=True)
    assert os.listdir(lib_) == [photo.name], "the temp stayed after Ctrl+C"
    assert photo.read_bytes() == b"THE ORIGINAL" and src.read_bytes() == data


def double_sibling(name):
    """X.tif.<id>_<hex>.tif.<id>_<hex>.tif: a temp sibling OF a temp sibling."""
    return len(tw.LEFTOVER_NAME_RE.findall(name)) > 1 or name.count(".tif.") > 1


def recorded_copies(monkeypatch):
    real = shutil.copy2
    names = []

    def copy2(a, b, *x, **k):
        names.append(os.path.basename(b))
        return real(a, b, *x, **k)
    monkeypatch.setattr(tw.shutil, "copy2", copy2)
    return names


@needs_tools
@pytest.mark.parametrize("volume", ["double", "real"])
def test_mode9_from_a_staging_folder_on_another_volume_copies_straight_into_the_temp(
        tmp_path, lib, monkeypatch, capsys, volume):
    """A-4 (a06_long_paths_and_double_sibling.py, part b): complete_keep_original's temp
    sibling was the destination of a landing that made its OWN temp sibling for the copy:
    X.tif.<id>_<hex>.tif.<id>_<hex>.tif, 26 characters more next to a path at the limit, and
    a leftover shape the sweep does not know. With TW_SECOND_VOLUME the staging folder is on a
    real second volume; without it the rename is made to fail as across two volumes."""
    folder, victim, other = lib
    if volume == "real":
        if not SECOND_VOLUME:
            pytest.skip("TW_SECOND_VOLUME (a folder on another volume) not set")
        stg = Path(SECOND_VOLUME) / f"stg {os.getpid()}_{time.time_ns()} 一時 [x] 50%"
        assert os.path.splitdrive(str(stg))[0].lower() != os.path.splitdrive(str(tmp_path))[0].lower(), \
            "TW_SECOND_VOLUME is on the volume of the test folders"
    else:
        stg = tmp_path / "stg 一時 [x] 50%"
        other_volume(monkeypatch)
    before = md5(victim)
    copies = recorded_copies(monkeypatch)
    try:
        rc, out = in_process(cz, ["--mode", 9, "--input-dir", folder, "--staging-dir", stg,
                                  "--force-sequential"], tmp_path, monkeypatch, capsys)
    finally:
        if volume == "real":
            shutil.rmtree(stg, ignore_errors=True)
    assert rc == 0, out
    assert len(copies) == 2 and not [n for n in copies if double_sibling(n)], copies
    assert compression(victim) == "Adobe Deflate"
    assert md5(folder / "OLD_TIFFs" / VICTIM) == before
    assert leftovers(folder) == []


def test_a_landing_that_may_replace_still_replaces(tmp_path, monkeypatch):
    """The control of P-1: replace=True (the file's own source, or what --overwrite saw) is the
    rename that replaces, on one volume and from another (EXDEV)."""
    for n, across in enumerate((False, True)):
        stg, lib_, src = _two_folders(tmp_path / str(n))
        data = src.read_bytes()
        dest = lib_ / "0014_14 (2).tif"
        dest.write_bytes(b"THE ORIGINAL")
        if across:
            other_volume(monkeypatch)
        assert call(tw.move_file_into_place, str(src), str(dest), "abcd1234", replace=True) is None
        assert dest.read_bytes() == data and os.listdir(lib_) == [dest.name]


def test_the_error_text_is_one_constant():
    assert tw.DESTINATION_APPEARED == APPEARED
