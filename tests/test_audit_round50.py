"""Audit round 50 (3.4.0-dev16): the copy modes write through a temp sibling; output folders are
made when a file is written.

- E-1 / E-4 / A-1's no-staging variant: a copy mode without --staging-dir wrote straight onto the
  final name. A killed run left a broken file there that every later run skipped as "exists"
  (exit 0); two runs at once wrote one file, and each run removed "its" output on a failed gate
  -- also the other run's. Now the one route choice (`_write_route`): in place, over an earlier
  output, onto an empty place -- always a temp sibling, landed by the worker with a rename that
  never replaces (or, over an earlier output, replaces only the file it saw).
- A-3: an output folder that cannot be made (a FILE named ZIP or OLD_TIFFs) was FATAL for the
  whole run; now that file's ERROR, and the run goes on (compress and copy-exif).
- A-5: the plan made the output folder of every planned file, and a second mode 3 run left an
  empty ZIP\\ZIP\\. The folder is made when a file is about to be written into it.
- A-4 (path length): every write lands through a temp sibling of final_dst, and so does a landing
  from a --staging-dir on another volume: the plan's guard counts +26 for both.
- Round 42's m1: --overwrite replaced whatever held a name the run saw taken; now only the file
  it saw (size and write time), in compress (direct route, staging, modes 0/9) and copy-exif.
- Round 42's m2: across volumes the whole file was copied before the landing learned that the
  name was taken.
- Round 42's m5: the direct route took "over an earlier output" from a second look.
- Round 42's m6: a name the PLAN saw free and taken at the worker's look was SKIP (exists), exit 0.
- Round 44's m4 and open item e: Restore OLD_TIFFs' MOVED branch replaced a file that appeared;
  the OVERWRITE branch replaced a file that changed after it was compared.

Every fixture in a hostile folder (Japanese, [ ], a space, '%', parentheses).
"""

import errno
import hashlib
import inspect
import os
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round39 import ROUTES  # noqa: E402
from test_audit_round44 import restore  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round47 import make_tif as _make_tif  # noqa: E402
from test_audit_round49 import private_temp  # noqa: E402
from test_backend_invariants import (  # noqa: E402
    FakeTools, compress_run, exif_run, job, leftovers, pair)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import copy_exif_to_tiff as cx  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

NAME = "0014_14 (2).tif"
APPEARED = "the destination appeared during the run - not replaced"
CHANGED = "the destination changed during the run - not replaced"
FOLDER_ERROR = "cannot create the output folder"


@pytest.fixture
def tools(monkeypatch):
    """test_backend_invariants' tool doubles: a healthy single-page RGB TIFF."""
    return FakeTools(monkeypatch)


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "伊豆沼 [FINAL] x" / "photo 50%off.tif"
    p.parent.mkdir()
    p.write_bytes(b"ORIGINAL")
    return p


def make_tif(folder: Path, name=NAME) -> Path:
    """A small RGB TIFF in `folder` (round 47's, built under a plain name), without the empty
    build folder it leaves next to `folder`."""
    made = _make_tif(folder, name)
    shutil.rmtree(folder.parent / f"_plain47_{os.getpid()}", ignore_errors=True)
    return made


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def call(fn, *a, **kw):
    """`fn(*a, **kw)` without the keywords `fn` does not take: the same test runs against the
    code before the round, where it must fail on what the code DOES."""
    params = inspect.signature(fn).parameters
    return fn(*a, **{k: v for k, v in kw.items() if k in params})


def identity(path):
    st = os.stat(path)
    return st.st_size, st.st_mtime_ns


def hook_gate(monkeypatch, tools, action):
    """Run `action(dst)` when the metadata gate reads the written file: the moment between the
    write and the landing."""
    real = tools._metadata_diff

    def diff(src, dst, lost_ok=(), thumb_page=False):
        action(dst)
        return real(src, dst, lost_ok, thumb_page)
    monkeypatch.setattr(tw, "tiff_metadata_diff", diff)


# --- E-1 / E-4: the copy modes write through a temp sibling -------------------------------------

def test_a_copy_mode_never_writes_under_the_final_name(tools, photo, tmp_path, monkeypatch):
    """E-1: magick writes a temp sibling with this run's id, the gates read it, and only then is
    it renamed onto the final name. Until round 50 magick wrote ZIP\\X.tif itself: a killed run
    left a broken file there that every later run skipped as "exists"."""
    out = tmp_path / ROUTES["pct"] / "ZIP" / NAME
    out.parent.mkdir(parents=True)
    during = []
    hook_gate(monkeypatch, tools, lambda dst: during.append((dst, out.exists())))
    r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
    assert r.result.startswith("OK"), r.result
    written = tools.magick_calls[0][-1].replace("%%", "%")
    assert not tw.same_path(written, str(out)), "magick wrote the final name"
    assert tw.LEFTOVER_NAME_RE.search(os.path.basename(written)), written
    assert during and during[0][1] is False, "the final name existed while the gates ran"
    assert out.read_bytes() == b"COMPRESSED" and leftovers(out.parent) == []


def test_a_file_saved_at_the_name_during_the_gates_is_not_replaced(tools, photo, tmp_path,
                                                                     monkeypatch):
    """E-4 / P-2: another run (or program) lands its file while this one runs its gates: the
    landing never replaces it -- ERROR, the other file byte for byte as it was, no temp left.
    Until round 50 both runs wrote the same file and both said OK."""
    out = tmp_path / ROUTES["pct"] / "ZIP" / NAME
    out.parent.mkdir(parents=True)
    hook_gate(monkeypatch, tools,
              lambda dst: out.exists() or out.write_bytes(b"THE OTHER RUN'S WHOLE PHOTO"))
    r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
    assert r.result == f"ERROR ({APPEARED}) | {photo.name} | {out}", r.result
    assert out.read_bytes() == b"THE OTHER RUN'S WHOLE PHOTO"
    assert leftovers(out.parent) == [] and photo.read_bytes() == b"ORIGINAL"


def test_a_file_that_appears_after_the_look_is_not_an_earlier_output(tools, photo, tmp_path,
                                                                       monkeypatch):
    """Round 42's m5: the worker looked (nothing there, no --overwrite needed); a file saved
    there before the route choice was taken for "an earlier output" by a second look and
    replaced, OK. The route comes from the one look: onto an empty place, so the P-2 ERROR."""
    out = tmp_path / ROUTES["pct"] / "ZIP" / NAME
    out.parent.mkdir(parents=True)
    real_facts = tools._facts

    def facts(path):
        if not out.exists():
            out.write_bytes(b"SAVED AFTER THE LOOK")
        return real_facts(path)
    monkeypatch.setattr(tw, "tiff_facts", facts)
    r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
    assert r.result == f"ERROR ({APPEARED}) | {photo.name} | {out}", r.result
    assert out.read_bytes() == b"SAVED AFTER THE LOOK" and leftovers(out.parent) == []


# --- round 42's m1: --overwrite replaces the file it saw, nothing else --------------------------

def test_overwrite_replaces_only_the_file_it_saw_direct_route(tools, photo, tmp_path,
                                                             monkeypatch):
    """The direct route (no --staging-dir): an earlier output seen at the look is replaced; a
    different photo saved there before the landing is not -- ERROR, it stays."""
    out = tmp_path / ROUTES["pct"] / "ZIP" / NAME
    out.parent.mkdir(parents=True)
    # the control: the earlier output, unchanged, is replaced
    out.write_bytes(b"AN EARLIER COPY")
    r = job(compress_run("--mode", "1", "--overwrite"), photo, write_dst=out, final_dst=out)
    assert r.result.startswith("OK"), r.result
    assert out.read_bytes() == b"COMPRESSED"
    # the case: another photo saved there between the look and the landing
    out.write_bytes(b"AN EARLIER COPY")
    hook_gate(monkeypatch, tools, lambda dst: out.write_bytes(b"ANOTHER PHOTO, SAVED SINCE"))
    r = job(compress_run("--mode", "1", "--overwrite"), photo, write_dst=out, final_dst=out)
    assert r.result == f"ERROR ({CHANGED}) | {photo.name} | {out}", r.result
    assert out.read_bytes() == b"ANOTHER PHOTO, SAVED SINCE" and leftovers(out.parent) == []


def test_overwrite_in_modes_0_9_replaces_only_the_file_the_plan_saw(tmp_path):
    """complete_keep_original with --overwrite (a .tiff source, the .tif there when planned):
    another file saved there since stays, the original stays in its place, nothing goes to
    OLD_TIFFs, no temp is left."""
    d = tmp_path / ROUTES["pct"] / "roll 伊豆沼 [1]"
    d.mkdir(parents=True)
    src = d / "0014_14 (2).tiff"
    src.write_bytes(b"ORIGINAL")
    written = d / "0014_14 (2).tif.abcd1234_0123456789ab.tif"
    written.write_bytes(b"COMPRESSED")
    final = d / NAME
    final.write_bytes(b"AN EARLIER COPY")
    seen = identity(final)
    final.write_bytes(b"ANOTHER PHOTO, SAVED SINCE")
    st = os.stat(src)
    err = call(cz.complete_keep_original, compress_run("--mode", "9", "--overwrite"),
               str(written), str(src), str(final), str(d / "OLD_TIFFs"), st.st_size,
               st.st_mtime_ns, dst_seen=True, dst_seen_as=seen)
    assert err == CHANGED, err
    assert final.read_bytes() == b"ANOTHER PHOTO, SAVED SINCE" and src.read_bytes() == b"ORIGINAL"
    assert not (d / "OLD_TIFFs").exists() and leftovers(d) == []


@need_tools
def test_overwrite_with_staging_replaces_only_the_file_it_saw(tmp_path, monkeypatch, capsys):
    """Mode 1 --staging-dir --overwrite: the earlier output at ZIP\\ when the worker looked is
    replaced only while it is that file; one saved there before the landing stays (ERROR,
    exit 1). The same run without the change replaces it (the control)."""
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, NAME)
    stg = tmp_path / "stg 一時 [x] 50%"
    out = folder / "ZIP" / NAME
    out.parent.mkdir()
    out.write_bytes(b"AN EARLIER COPY")
    rc, screen = compress(folder, monkeypatch, capsys, 1, "--staging-dir", str(stg), "--overwrite")
    assert rc == 0 and "OK (" in screen, screen
    out.write_bytes(b"AN EARLIER COPY")
    real = cz._move_staged

    def move_staged(run, group_tasks, group_dir, outcome):
        out.write_bytes(b"ANOTHER PHOTO, SAVED SINCE")
        return real(run, group_tasks, group_dir, outcome)
    monkeypatch.setattr(cz, "_move_staged", move_staged)
    rc, screen = compress(folder, monkeypatch, capsys, 1, "--staging-dir", str(stg), "--overwrite")
    assert rc == 1 and f"ERROR ({CHANGED}) | {NAME} | {out}" in screen, screen
    assert out.read_bytes() == b"ANOTHER PHOTO, SAVED SINCE"
    assert not stg.exists() or not os.listdir(stg)


def test_copy_exif_overwrite_replaces_only_the_file_it_saw(tools, photo, tmp_path, monkeypatch):
    """copy-exif --output-dir --overwrite (land_copy): the TIFF there when the worker looked is
    replaced only while it is that file; another one saved there since stays."""
    out = tmp_path / "out 伊豆沼 [x] 50%"
    out.mkdir()
    dest = out / photo.name
    dest.write_bytes(b"AN EARLIER COPY")
    real = tw.exiftool

    def exiftool(args, *a, **kw):
        answer = real(args, *a, **kw)
        if "-tagsfromfile" in [str(x) for x in args]:
            dest.write_bytes(b"ANOTHER PHOTO, SAVED SINCE")
        return answer
    monkeypatch.setattr(tw, "exiftool", exiftool)
    run = exif_run("--output-dir", str(out), "--overwrite")
    r = cx.process_pair(run, pair(photo, photo.with_suffix(".jpg")), str(out), str(out), 1.0)
    assert r.line == f"ERROR ({CHANGED}) | {photo.name} | {dest}", r.line
    assert dest.read_bytes() == b"ANOTHER PHOTO, SAVED SINCE" and leftovers(out) == []


def test_copy_exif_staged_zip_replaces_only_the_file_it_saw(tmp_path):
    """copy-exif --compress-zip --output-dir --overwrite (_move_staged): the staged ZIP replaces
    the TIFF its worker saw at the destination, not another one saved there since."""
    src_dir = tmp_path / ROUTES["pct"]
    src_dir.mkdir(parents=True)
    tif = src_dir / NAME
    tif.write_bytes(b"THE SOURCE TIFF")
    out = tmp_path / "out 伊豆沼 [x] 50%"
    out.mkdir()
    dest = out / NAME
    dest.write_bytes(b"AN EARLIER COPY")
    seen = identity(dest)
    dest.write_bytes(b"ANOTHER PHOTO, SAVED SINCE")
    run = exif_run("--compress-zip", "--output-dir", str(out), "--overwrite")
    staged = f"{run.run_id}_0123456789ab_{NAME}"
    (out / staged).write_bytes(b"THE STAGED ZIP")
    key = str(tif).lower()
    line = f"OK+ZIP | {NAME} <= x.jpg"
    run.count(line)
    cx._move_staged(run, [SimpleNamespace(path=str(tif), name=NAME)], {key: staged},
                    {key: NAME}, str(out), str(out), {key: line}, {key: identity(tif)},
                    {key: (True, seen)})
    assert dest.read_bytes() == b"ANOTHER PHOTO, SAVED SINCE"
    assert not (out / staged).exists() and tif.read_bytes() == b"THE SOURCE TIFF"
    assert run.err == 1


# --- round 42's m2: across volumes, ask before the copy -----------------------------------------

def test_across_volumes_a_taken_name_is_never_copied_first(tmp_path, monkeypatch):
    """move_file_into_place(replace=False): the rename across volumes answers "other device", not
    "exists" -- the whole file was copied (and MD5-read) before the last rename refused. Now the
    destination is asked first: nothing copied, DESTINATION_APPEARED."""
    d = tmp_path / ROUTES["pct"]
    d.mkdir(parents=True)
    staged = d / "abcd1234_0123456789ab_伊豆沼 [x].tif"
    staged.write_bytes(b"STAGED")
    dst = d / NAME
    dst.write_bytes(b"ANOTHER PHOTO")

    def other_volume(a, b):
        raise OSError(errno.EXDEV, "not the same device", str(b))
    monkeypatch.setattr(tw, "move_file_to_empty", other_volume)
    copies = []
    real_copy = shutil.copy2
    monkeypatch.setattr(tw.shutil, "copy2", lambda a, b, **k: copies.append(b) or real_copy(a, b))
    err = tw.move_file_into_place(str(staged), str(dst), "abcd1234", replace=False, verify=True)
    assert err == APPEARED, err
    assert copies == [], "a whole copy for a name that is taken"
    assert dst.read_bytes() == b"ANOTHER PHOTO" and staged.read_bytes() == b"STAGED"
    assert sorted(os.listdir(d)) == sorted([staged.name, dst.name])


# --- round 42's m6: the plan saw the name free -------------------------------------------------

@need_tools
@pytest.mark.parametrize("mode", [9, 2])
def test_a_name_the_plan_saw_free_is_the_error_at_the_worker(tmp_path, monkeypatch, capsys, mode):
    """Modes 0/9 (a .tiff source) and mode 2's numbering look at the disk while planning. A name
    taken between the plan and the worker's look is the P-2 ERROR, exit 1 -- never SKIP
    (exists) with exit 0, which let a whole second run end "0 OK | 3 skipped" with none of its
    photos written."""
    folder = tmp_path / ROUTES["pct"]
    src = make_tif(folder, NAME)
    extra = []
    if mode == 9:
        src = src.rename(src.with_suffix(".tiff"))
        final = folder / NAME
    else:
        out = tmp_path / "out 伊豆沼 [x]"
        extra = ["--output-dir", str(out)]
        final = out / NAME
    before = md5(src)
    real = cz._sweep_leftovers

    def sweep(run, tasks):              # after the plan, before the first worker
        final.parent.mkdir(parents=True, exist_ok=True)
        final.write_bytes(b"ANOTHER RUN'S PHOTO")
        return real(run, tasks)
    monkeypatch.setattr(cz, "_sweep_leftovers", sweep)
    rc, screen = compress(folder, monkeypatch, capsys, mode, *extra)
    assert rc == 1, screen
    assert f"ERROR ({APPEARED}) | {src.name} | {final}" in screen, screen
    assert "SKIP (exists)" not in screen
    assert final.read_bytes() == b"ANOTHER RUN'S PHOTO" and md5(src) == before
    assert not (folder / "OLD_TIFFs").exists()


# --- A-3 / A-5: output folders ------------------------------------------------------------------

def three_rolls(tmp_path):
    root = tmp_path / ROUTES["pct"]
    rolls = [root / "a roll", root / "b roll [x] 伊豆沼", root / "c roll"]
    for r in rolls:
        make_tif(r, NAME)
    return root, rolls


@need_tools
@pytest.mark.parametrize("mode,blocker", [(3, "ZIP"), (9, "OLD_TIFFs")])
def test_a_folder_that_cannot_be_made_is_its_files_error(tmp_path, monkeypatch, capsys, mode,
                                                        blocker):
    """A-3: a FILE named ZIP (mode 3) or OLD_TIFFs (mode 9) in the middle folder. That folder's
    file is an ERROR, its source untouched; the folders after it are compressed; exit 1; no
    FATAL. Until round 50 the run ended there with FATAL, every run."""
    root, rolls = three_rolls(tmp_path)
    (rolls[1] / blocker).write_bytes(b"a file, not a folder")
    before = md5(rolls[1] / NAME)
    rc, screen = compress(root, monkeypatch, capsys, mode)
    assert rc == 1 and "FATAL" not in screen, screen
    assert "Done: 2 OK" in screen, screen
    if mode == 3:
        assert f"ERROR ({FOLDER_ERROR}) | {NAME} |" in screen
        assert (rolls[0] / "ZIP" / NAME).is_file() and (rolls[2] / "ZIP" / NAME).is_file()
    else:
        assert f"ERROR (keep original) | {NAME} | could not create OLD_TIFFs" in screen
        assert (rolls[0] / "OLD_TIFFs" / NAME).is_file() and (rolls[2] / "OLD_TIFFs" / NAME).is_file()
    assert md5(rolls[1] / NAME) == before and leftovers(rolls[1]) == []


@need_tools
def test_a_second_mode_3_run_leaves_no_empty_zip_zip(tmp_path, monkeypatch, capsys):
    """A-5: the second run finds the ZIP\\ copies too and skips them as compressed; the plan made
    ZIP\\ZIP\\ for them anyway. The folder is made only when a file is written into it."""
    root, rolls = three_rolls(tmp_path)
    rc, screen = compress(root, monkeypatch, capsys, 3)
    assert rc == 0 and "Done: 3 OK" in screen, screen
    rc, screen = compress(root, monkeypatch, capsys, 3)
    assert rc == 0, screen
    empty = [str(p) for p in root.rglob("*") if p.is_dir() and not any(p.iterdir())]
    assert empty == [], empty
    assert not [p for p in root.rglob("ZIP") if p.parent.name == "ZIP"]


@need_tools
def test_copy_exif_output_folder_that_cannot_be_made_is_each_files_error(tmp_path, monkeypatch,
                                                                       capsys):
    """copy-exif --compress-zip --output-dir under a FILE: each TIFF of the group is an ERROR,
    nothing written, exit 1 -- not FATAL."""
    folder = tmp_path / ROUTES["pct"]
    folder.mkdir(parents=True)
    (folder / NAME).write_bytes(b"TIFF")
    (folder / "0014_14 (2).jpg").write_bytes(b"JPEG")
    blocker = tmp_path / "out 伊豆沼 [x]"
    blocker.write_bytes(b"a file, not a folder")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    rc = cx.main(["--input-dir", str(folder), "--output-dir", str(blocker / "sub"),
                  "--compress-zip", "--workers", "1"])
    screen = capsys.readouterr().out
    assert rc == 1 and "FATAL" not in screen, screen
    assert f"ERROR ({FOLDER_ERROR}) | {NAME} |" in screen
    assert (folder / NAME).read_bytes() == b"TIFF"


# --- A-4: the path-length guard -----------------------------------------------------------------

@need_tools
@pytest.mark.parametrize("staged", [False, True])
def test_the_path_guard_counts_the_temp_sibling(tmp_path, monkeypatch, capsys, staged):
    """A copy-mode destination that fits only without its 26-character temp sibling is refused in
    the plan, for a direct write (the temp sibling of round 50) and for a landing from a
    --staging-dir (its copy from another volume goes through one). The limit is lowered here
    to the fixture's length instead of making a 250-character path."""
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, NAME)
    final = folder / "ZIP" / NAME
    extra = ["--dry-run"]
    if staged:
        extra = ["--staging-dir", str(tmp_path / "s")]
    monkeypatch.setattr(cz, "MAX_PATH_CHARS", len(str(final)) + 10)
    rc, screen = compress(folder, monkeypatch, capsys, 1, *extra)
    assert rc == 1, screen
    assert f"ERROR (path too long: {len(str(final)) + 26} chars" in screen, screen
    assert not final.exists()


# --- the sweep knows the new leftover --------------------------------------------------------------

@need_tools
def test_a_killed_runs_temp_sibling_in_zip_is_removed_only_after_an_hour(tmp_path, monkeypatch,
                                                                         capsys):
    """What a killed copy-mode run leaves now: ZIP\\X.tif.<id>_<hex>.tif, never ZIP\\X.tif. The
    next run compresses the file (never SKIP (exists)); the leftover is kept while it is young
    and removed once it is older than the sweep's age (a guard: the sweep had the shape)."""
    folder = tmp_path / ROUTES["pct"]
    make_tif(folder, NAME)
    (folder / "ZIP").mkdir()
    left = folder / "ZIP" / f"{NAME}.abcd1234_0123456789ab.tif"
    left.write_bytes(b"HALF WRITTEN")
    rc, screen = compress(folder, monkeypatch, capsys, 1)
    assert rc == 0 and "OK (" in screen and "SKIP (exists)" not in screen, screen
    assert left.exists(), "a young leftover is another run's file in flight"
    (folder / "ZIP" / NAME).unlink()
    # every leftover old -- in a temp folder of the test's own: at age 0 the run also sweeps the
    # tw_* files of the temp folder, the ones other tests are using
    private_temp(tmp_path, monkeypatch)
    rc, screen = compress(folder, monkeypatch, capsys, 1)
    assert rc == 0 and "OK (" in screen, screen
    assert not left.exists() and leftovers(folder / "ZIP") == []


# --- round 44's m4 and open item e: Restore OLD_TIFFs -------------------------------------------

def restore_folder(tmp_path):
    folder = tmp_path / ROUTES["pct"]
    old = folder / "OLD_TIFFs"
    old.mkdir(parents=True)
    (old / NAME).write_bytes(b"THE ORIGINAL")
    return folder, old


def test_restore_never_replaces_a_file_that_appeared_in_the_empty_place(tmp_path, monkeypatch,
                                                                         capsys):
    """Round 44's m4: the photo's place was empty when Restore looked (MOVED), and a file saved
    there before the rename was replaced. Now the rename never replaces: FAILED, both kept."""
    folder, old = restore_folder(tmp_path)
    place = folder / NAME
    real = tw.move_file_into_place

    def into_place(src, dst, run_id, **kw):
        if tw.same_path(dst, str(place)) and not place.exists():
            place.write_bytes(b"ANOTHER PHOTO, SAVED MEANWHILE")
        return real(src, dst, run_id, **kw)
    monkeypatch.setattr(tw, "move_file_into_place", into_place)
    ok, screen, _asked = restore(monkeypatch, capsys, folder, overwrite=False)
    assert ok is False and "FAILED" in screen, screen
    assert place.read_bytes() == b"ANOTHER PHOTO, SAVED MEANWHILE"
    assert (old / NAME).read_bytes() == b"THE ORIGINAL"


def test_restore_overwrite_never_replaces_a_file_changed_after_the_verdict(tmp_path, monkeypatch,
                                                                          capsys):
    """Round 44's open item e: the gate judged the file in the place to be the backup's copy;
    a file saved there in the instant before the rename was replaced. Now the rename asks
    again: KEPT, both as they are."""
    folder, old = restore_folder(tmp_path)
    place = folder / NAME
    place.write_bytes(b"ITS COMPRESSED COPY")
    monkeypatch.setattr(ct, "_compare_tiff_metadata", lambda a, b: (True, ""))
    real = tw.move_file_into_place

    def into_place(src, dst, run_id, **kw):
        if tw.same_path(dst, str(place)):
            place.write_bytes(b"EDITED AFTER THE VERDICT, LONGER")
        return real(src, dst, run_id, **kw)
    monkeypatch.setattr(tw, "move_file_into_place", into_place)
    ok, screen, _asked = restore(monkeypatch, capsys, folder, overwrite=True)
    assert "KEPT" in screen and "OVERWRITE" not in screen, screen
    assert place.read_bytes() == b"EDITED AFTER THE VERDICT, LONGER"
    assert (old / NAME).read_bytes() == b"THE ORIGINAL"
