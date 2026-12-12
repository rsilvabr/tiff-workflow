"""Audit round 51 (3.4.0-dev17): mode 2 -- the output is, or is inside, the input.

- A-6: an --output-dir that is the input folder by ANOTHER path (a junction, a `subst` letter, a
  UNC name): same_path compares text, so the source of a copy mode was replaced as an "earlier
  output" with --overwrite (no pixel gate, no source_state, a new date) and got a `_v2` copy next
  to it without. Now refused by the system's answer (`tw.same_file`, owner's answer Q18), in the
  plan and in the worker; "cannot tell" refuses too. The same question guards "would replace
  another source file of this run".
- F-6: mode 2 with its output INSIDE the input (the wizard's default `<folder>\\ZIP_flat`) read
  its own output back on every repeat; with --overwrite each earlier output was "another source
  of this run" and the repeat refused every photo. The backend leaves that folder out of the
  discovery, with a line (owner's answer Q15).
- F-1 / F-3: mode 2 into its own input folder -- in place, no backup -- ran from the wizard after
  `b` (an output set for folder A kept for folder B) and from a manifest row with an empty
  Destination, the thing the review screen refuses. One check (`_mode2_pair_refusal`, asking
  tw.same_file): the editor, `_review_init`, `r`/`d`/`s`, the manifest loader (with the row
  number) and `_manifest_ready` (owner's answer Q16). A saved compress preset runs as it is.

Every fixture in a hostile folder (Japanese, [ ], a space, '%').
"""

import hashlib
import os
import shutil
import string
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round47 import make_tif as _make_tif  # noqa: E402
from test_backend_invariants import FakeTools, compress_run, job  # noqa: E402
from test_review_screen import UIS, _arg, _compress, _row_number  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

HOSTILE = "伊豆沼 [FINAL] 50% x"
NAME = "0014_14 (2).tif"
IS_SOURCE = "the output is this file by another path - refused"
MAYBE_SOURCE = "cannot tell whether the output is this file by another path - refused"
ONTO_INPUT = "cannot write into its own input folder"

windows_only = pytest.mark.skipif(sys.platform != "win32", reason="junctions are Windows'")


def make_tif(folder: Path, name=NAME) -> Path:
    """A small uncompressed RGB TIFF in `folder` (round 47's), without its build folder."""
    made = _make_tif(folder, name)
    shutil.rmtree(folder.parent / f"_plain47_{os.getpid()}", ignore_errors=True)
    return made


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def stamp(path):
    st = os.stat(path)
    return md5(path), st.st_mtime_ns


def junction(target: Path, link: Path) -> Path:
    """A real NTFS junction `link` -> `target` (made by the system call: cmd's mklink reads the
    Japanese name in the console's code page)."""
    import _winapi
    _winapi.CreateJunction(str(target), str(link))
    return link


@pytest.fixture
def subst_letter():
    """A free drive letter for `subst` (removed after the test); skip when subst cannot."""
    made = []

    def make(target: Path) -> str:
        used = {d[0].upper() for d in os.listdrives()} if hasattr(os, "listdrives") else set()
        for letter in reversed(string.ascii_uppercase[3:]):
            if letter in used or os.path.exists(f"{letter}:\\"):
                continue
            r = subprocess.run(["subst", f"{letter}:", str(target)], capture_output=True)
            if r.returncode == 0:
                made.append(letter)
                return f"{letter}:\\"
        pytest.skip("subst is not available")
    yield make
    for letter in made:
        subprocess.run(["subst", f"{letter}:", "/d"], capture_output=True)


def unc_name(path: Path) -> str:
    """`path` by its administrative share (\\\\localhost\\E$\\...); skip when it is not readable."""
    drive, rest = os.path.splitdrive(str(path))
    unc = f"\\\\localhost\\{drive[0]}$" + rest
    if not os.path.exists(unc):
        pytest.skip("the administrative share is not readable here")
    return unc


@pytest.fixture
def roll(tmp_path):
    """<tmp>/<hostile>/roll [1]/ holding one uncompressed TIFF."""
    folder = tmp_path / HOSTILE / "roll [1] 夏"
    make_tif(folder)
    return folder


# --- the helper: the same file or folder as the SYSTEM sees it --------------------------------

@windows_only
@pytest.mark.parametrize("spelling", ["junction", "subst", "unc"])
def test_same_file_sees_another_spelling_of_a_folder_and_of_its_file(roll, tmp_path, spelling,
                                                                    subst_letter):
    """A-6: same_path compares lower-cased TEXT; a junction, a subst letter and a UNC name of
    the same folder are "another folder" to it."""
    if spelling == "junction":
        other = str(junction(roll, tmp_path / HOSTILE / "alias to the roll"))
    elif spelling == "subst":
        other = subst_letter(roll)
    else:
        other = unc_name(roll)
    assert not tw.same_path(other, roll)
    assert tw.same_file(other, roll) == "same"
    assert tw.same_file(os.path.join(other, NAME), roll / NAME) == "same"
    assert tw.same_file(os.path.join(other, "absent.tif"), roll / NAME) == "different"
    assert tw.same_file(roll.parent, roll) == "different"


def test_same_file_cannot_tell_when_a_read_fails(roll, monkeypatch):
    """A read that fails is "unknown", never "different" (it refuses where it matters); so is a
    volume that gives no file index (st_ino 0: two files would look alike)."""
    real = os.stat
    target = str(roll / NAME)
    other = str(roll.parent / "other [1].tif")
    Path(other).write_bytes(b"x")

    def denied(path, *a, **k):
        if str(path) == other:
            raise PermissionError(5, "Access is denied", str(path))
        return real(path, *a, **k)
    monkeypatch.setattr(os, "stat", denied)
    assert tw.same_file(other, target) == "unknown"
    monkeypatch.setattr(os, "stat", real)

    def no_index(path, *a, **k):
        st = real(path, *a, **k)
        return os.stat_result((st.st_mode, 0) + tuple(st)[2:])
    monkeypatch.setattr(os, "stat", no_index)
    assert tw.same_file(other, target) == "unknown"
    assert tw.same_file(str(roll / "absent.tif"), target) == "different"


# --- A-6: the backend refuses the source by another path ---------------------------------------

@need_tools
@windows_only
@pytest.mark.parametrize("overwrite", [False, True])
def test_a10_mode2_into_the_input_through_a_junction_is_refused(roll, tmp_path, monkeypatch,
                                                                capsys, overwrite):
    """Auditor A's a10: `--output-dir` a junction to the input folder. Without --overwrite every
    run added `X_v2.tif` next to the photo; with it the photo was replaced as an "earlier output"
    (no pixel gate, its date the run's), exit 0. Now refused, and the photo is as it was."""
    alias = junction(roll, tmp_path / HOSTILE / "alias to the roll")
    before = stamp(roll / NAME)
    extra = ["--overwrite"] if overwrite else []
    rc, out = compress(roll, monkeypatch, capsys, 2, "--output-dir", str(alias), *extra)
    assert f"ERROR ({IS_SOURCE}) | {NAME}" in out, out
    assert rc == 1
    assert stamp(roll / NAME) == before
    assert sorted(os.listdir(roll)) == [NAME], "no copy next to the photo"


@need_tools
@windows_only
def test_a10_by_a_subst_letter_with_overwrite(roll, monkeypatch, capsys, subst_letter):
    letter = subst_letter(roll)
    before = stamp(roll / NAME)
    rc, out = compress(roll, monkeypatch, capsys, 2, "--output-dir", letter, "--overwrite")
    assert f"ERROR ({IS_SOURCE}) | {NAME}" in out, out
    assert rc == 1 and stamp(roll / NAME) == before
    assert sorted(os.listdir(roll)) == [NAME]


@need_tools
@windows_only
def test_overwrite_onto_another_source_by_another_path_is_refused(roll, tmp_path, monkeypatch,
                                                                 capsys):
    """The output folder is the input folder by a junction, and a TIFF of a subfolder has the
    root's photo's name: its output was ANOTHER source of this run by another path, replaced with
    --overwrite (the text compare saw no source there). Both are refused, both photos stay."""
    sub = make_tif(roll / "sub (2) 夏")
    alias = junction(roll, tmp_path / HOSTILE / "alias to the roll")
    before_root, before_sub = stamp(roll / NAME), stamp(sub)
    rc, out = compress(roll, monkeypatch, capsys, 2, "--output-dir", str(alias), "--overwrite")
    assert f"ERROR ({IS_SOURCE}) | {NAME}" in out, out
    assert "ERROR (mode 2 would replace another source file of this run - refused" in out, out
    assert rc == 1
    assert stamp(roll / NAME) == before_root and stamp(sub) == before_sub
    assert sorted(os.listdir(roll)) == sorted([NAME, "sub (2) 夏"])


@windows_only
def test_the_worker_refuses_a_destination_that_is_its_source_by_another_path(roll, tmp_path,
                                                                            monkeypatch):
    """The worker's own look (a job the plan did not refuse -- the junction made after the
    plan): never the route "over an earlier output" onto its own source."""
    FakeTools(monkeypatch)
    alias = junction(roll, tmp_path / HOSTILE / "alias to the roll")
    dst = alias / NAME
    before = stamp(roll / NAME)
    run = compress_run("--mode", "2", "--input-dir", str(roll), "--output-dir", str(alias),
                       "--overwrite")
    r = job(run, roll / NAME, write_dst=dst, final_dst=dst)
    assert r.result.startswith(f"ERROR ({IS_SOURCE})"), r.result
    assert stamp(roll / NAME) == before


def test_the_plan_refuses_with_overwrite_when_it_cannot_tell(roll, tmp_path, monkeypatch):
    """--overwrite onto an existing destination the system cannot compare with the run's
    sources: refused ("cannot tell"), never replaced."""
    FakeTools(monkeypatch)
    out = tmp_path / HOSTILE / "flat out"
    make_tif(out)                                   # an earlier output of the same name
    real = getattr(tw, "disk_id", None)  # none before the round: the plan never asks

    def cannot(path):
        if Path(path) == roll / NAME:
            raise OSError("the volume gives no file index")
        return real(path)
    monkeypatch.setattr(tw, "disk_id", cannot, raising=False)
    run = compress_run("--mode", "2", "--input-dir", str(roll), "--output-dir", str(out),
                       "--overwrite")
    files = [f for f in tw.list_files(str(roll), True) if tw.is_tiff_name(f.name)]
    for f in files:
        f.input_root = str(roll)
    plan = cz._plan_jobs(run, files, {})
    assert plan.jobs == []
    assert any(MAYBE_SOURCE in msg for _lvl, msg in run.log.lines), run.log.lines


# --- F-6: mode 2's output inside the input is not read back -------------------------------------

def _tree(tmp_path):
    lib = tmp_path / HOSTILE / "lib [1]"
    make_tif(lib, "a 50%.tif")
    make_tif(lib / "sub (2) 夏", "b [1].tif")
    return lib


@need_tools
def test_f6_a_repeat_never_reads_zip_flat_back(tmp_path, monkeypatch, capsys):
    """Auditor F's repro_f6: the wizard's default `<folder>\\ZIP_flat`. Every repeat read the
    earlier outputs back as input (four sources for two photos). Now they are left out, with a
    line. (The `_vN` set a repeat adds is --duplicate-action Numbered's documented rule for a name
    already on disk -- the same with an output folder outside the input: not this round's.)"""
    lib = _tree(tmp_path)
    flat = lib / "ZIP_flat"
    rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(flat))
    assert rc == 0, out
    assert sorted(os.listdir(flat)) == ["a 50%.tif", "b [1].tif"]
    for _ in range(2):
        there = len(os.listdir(flat))
        rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(flat))
        assert rc == 0, out
        assert f"Left out {there} file(s) in the output folder" in out, out
        assert out.count("/2] ") == 2, out


@need_tools
def test_f6_a_repeat_with_overwrite_replaces_its_earlier_outputs(tmp_path, monkeypatch, capsys):
    """With --overwrite the earlier outputs in ZIP_flat were "other sources of this run": the
    repeat refused every photo (exit 1). Now it replaces the outputs it saw, and only them."""
    lib = _tree(tmp_path)
    flat = lib / "ZIP_flat"
    rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(flat))
    assert rc == 0, out
    rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(flat), "--overwrite")
    assert rc == 0, out
    assert out.count("] OK") == 2 and "would replace another source" not in out, out
    assert sorted(os.listdir(flat)) == ["a 50%.tif", "b [1].tif"]


@need_tools
@windows_only
def test_f6_the_output_named_through_a_junction_is_not_read_back(tmp_path, monkeypatch, capsys):
    """The output folder inside the input named by a path outside it (a junction): the folder
    itself is asked of the system."""
    lib = _tree(tmp_path)
    (lib / "ZIP_flat").mkdir()
    alias = junction(lib / "ZIP_flat", tmp_path / HOSTILE / "flat alias")
    rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(alias))
    assert rc == 0, out
    assert sorted(os.listdir(lib / "ZIP_flat")) == ["a 50%.tif", "b [1].tif"]
    rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(alias), "--overwrite")
    assert rc == 0, out
    assert "Left out 2 file(s) in the output folder" in out, out
    assert out.count("/2] ") == 2 and out.count("] OK") == 2, out
    assert sorted(os.listdir(lib / "ZIP_flat")) == ["a 50%.tif", "b [1].tif"]


def test_f6_a_folder_that_cannot_be_compared_is_left_out(tmp_path, monkeypatch):
    """The system cannot say whether a folder of the tree is the output folder: left out
    ("unknown"), never read as input -- fail closed."""
    lib = tmp_path / HOSTILE / "lib [1]"
    (lib / "sub (2)").mkdir(parents=True)
    out = tmp_path / HOSTILE / "flat out"
    out.mkdir()
    real = tw.disk_id

    def cannot(path):
        if Path(path) == lib / "sub (2)":
            raise OSError("cannot read")
        return real(path)
    monkeypatch.setattr(tw, "disk_id", cannot)
    run = compress_run("--mode", "2", "--input-dir", str(lib), "--output-dir", str(out))
    where = cz._flat_output_below(run, 2, str(lib))
    assert where(str(lib / "sub (2)")) == "unknown"
    assert where(str(lib)) is None


@need_tools
def test_output_dir_on_the_root_itself_keeps_its_warn(tmp_path, monkeypatch, capsys):
    """Guard (owner's answer Q16): `--mode 2 --output-dir <the root>` from the command line keeps
    v3.3's WARN and its in-place route; nothing is left out. Passes before the round too."""
    lib = _tree(tmp_path)
    rc, out = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(lib), "--dry-run")
    assert "Mode 2 writes into the input folder itself: 1 file(s)" in out, out
    assert "Left out" not in out and rc == 0


# --- F-1: the review screen --------------------------------------------------------------------

@pytest.mark.parametrize("ui", UIS)
def test_f1_an_output_kept_after_b_is_checked_against_the_new_folder(tmp_path, monkeypatch, ui):
    """Auditor F's F-1: Output folder -> B for folder A, `b`, mode 2 again with folder B, `r`:
    the command was --input-dir B --output-dir B (in place, no backup) and the screen that
    refuses it was never shown. Now the row takes its default again, and says why."""
    if ui == "rich":
        pytest.importorskip("rich")
    said = []
    real_say = ct._say
    monkeypatch.setattr(ct, "_say", lambda text, style="": said.append(ct._plain(text))
                        or real_say(text, style))
    import review_golden as rg
    other = rg.make_tree(tmp_path) / "070101 S5pro [1]"
    row = _row_number("Output folder", mode=2)
    ok, ran, asked, cfg, lib = _compress(tmp_path, monkeypatch, ui,
                                         [row, str(other), "b", "2", str(other), "r"], mode=2)
    (cmd,) = ran
    assert _arg(cmd, "--input-dir") == str(other)
    assert _arg(cmd, "--output-dir") == str(other / "ZIP_flat")
    assert any(ONTO_INPUT in s and "again" in s for s in said), said


@pytest.mark.parametrize("ui", UIS)
def test_f1_r_d_and_s_refuse_a_pair_the_system_cannot_tell(tmp_path, monkeypatch, ui):
    """Once more before commands(): `d`, `s` and `r` ask the same check, and "cannot tell"
    refuses -- nothing runs, nothing is saved."""
    if ui == "rich":
        pytest.importorskip("rich")
    monkeypatch.setattr(tw, "same_file", lambda a, b: "unknown", raising=False)
    ok, ran, asked, cfg, lib = _compress(tmp_path, monkeypatch, ui, ["d", "s", "r", "q"], mode=2)
    assert ok is False and ran == []
    assert not any("Preset name" in q for q in asked), asked
    assert not cfg.config.presets


# --- F-3: the manifest ---------------------------------------------------------------------------

def _manifest(path: Path, rows) -> Path:
    import csv
    with open(path, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f)
        w.writerow(["Source", "Destination", "Mode"])
        w.writerows(rows)
    return path


@windows_only
@pytest.mark.parametrize("dest", ["empty", "same", "trailing", "junction"])
def test_f3_the_loader_refuses_mode2_into_its_own_source(tmp_path, monkeypatch, capsys, dest):
    """Auditor F's F-3: `"<Lib>",,2` became Destination = Source and ran in place with no backup
    after a "Note". The loader refuses the row, with its number (jxl-photo's numbering)."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    lib = tmp_path / HOSTILE / "Lib [1] 50%"
    lib.mkdir(parents=True)
    ok_src = tmp_path / HOSTILE / "other (2)"
    ok_src.mkdir()
    cell = {"empty": "", "same": str(lib), "trailing": str(lib) + "\\",
            "junction": str(tmp_path / HOSTILE / "lib alias")}[dest]
    if dest == "junction":
        junction(lib, Path(cell))
    m = _manifest(tmp_path / "m.csv", [[str(ok_src), str(tmp_path / "flat"), 2],
                                       [str(lib), cell, 2]])
    assert ct.load_manifest_entries(str(m)) is None
    out = capsys.readouterr().out
    assert "Manifest row 2" in out and ONTO_INPUT in out, out


def test_f3_a_row_the_run_makes_mode2_is_refused_before_anything_runs(tmp_path, monkeypatch,
                                                                      capsys):
    """A row without a Mode cell takes the run's mode: mode 2 with Destination = Source is
    refused by _manifest_ready (the same check), nothing runs."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    calls = []
    monkeypatch.setattr(ct, "run_subprocess", lambda cmd, timeout=None, **kw: calls.append(cmd) or 0)
    lib = tmp_path / HOSTILE / "Lib [1] 50%"
    lib.mkdir(parents=True)
    wf = {"origin": "free_compress", "dest": "zip", "workers": 8, "staging": "", "dry_run": False}
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)
    assert ct.execute_manifest_workflow(cfg, [(str(lib), str(lib), 2)], wf) is False
    assert calls == []
    assert ONTO_INPUT in capsys.readouterr().out


def test_f3_a_manifest_preset_reads_the_csv_again_and_is_refused(tmp_path, monkeypatch):
    """A manifest preset holds no command line: it reads the CSV again through the same loader,
    so its mode 2 row into its own Source is refused too (exit 1, nothing run)."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    calls = []
    monkeypatch.setattr(ct, "run_subprocess", lambda cmd, timeout=None, **kw: calls.append(cmd) or 0)
    lib = tmp_path / HOSTILE / "Lib [1] 50%"
    lib.mkdir(parents=True)
    m = _manifest(tmp_path / "m.csv", [[str(lib), "", 2]])
    entry = {"kind": "manifest", "label": "nightly", "commands": None, "manifest_path": str(m),
             "manifest_workflow": {"origin": "free_compress", "dest": "zip", "workers": 8,
                                   "staging": "", "dry_run": False},
             "manifest_default_mode": 2, "autofind": None}
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)
    assert ct._run_journal(cfg, entry, "Preset: nightly", unattended=True) == 1
    assert calls == []


def test_a_saved_compress_preset_runs_as_it_is(tmp_path, monkeypatch):
    """Guard (owner's answer Q16): a compress preset saved with mode 2 into its own input folder
    runs as saved -- its command line is a contract, the backend's in-place route has every gate
    and its WARN. Passes before the round too."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    calls = []
    monkeypatch.setattr(ct, "run_subprocess", lambda cmd, timeout=None, **kw: calls.append(cmd) or 0)
    lib = tmp_path / HOSTILE / "Lib [1] 50%"
    lib.mkdir(parents=True)
    line = ct._journal_line(ct.build_compress_command(
        {"mode": 2, "workers": 1, "staging": "", "dry_run": False, "output_dir": str(lib)},
        folders=[lib]))
    entry = {"kind": "compress", "label": "Compress TIFFs -- mode 2", "commands": [line],
             "time": "2026-12-12 03:00:00", "manifest_path": None, "manifest_workflow": None,
             "manifest_default_mode": None, "autofind": None}
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)
    assert ct._run_journal(cfg, entry, "Preset: flat", unattended=True) == 0
    (cmd,) = calls
    assert _arg(cmd, "--input-dir") == str(lib) and _arg(cmd, "--output-dir") == str(lib)


# --- the fix pass (round 51's checker) ----------------------------------------------------------
#
# B1: copy-exif decided "another folder" by TEXT. --output-dir the TIFF's own folder through a
# junction, a `subst` letter or a UNC name: with --overwrite the "copy" landed over the TIFF itself
# (its bytes and date changed, exit 0; with --compress-zip an uncompressed TIFF became Deflate
# through the "over what was seen" route, no verify). Now the system is asked (tw.output_is_source)
# wherever something is at the destination: "same" or "cannot tell" is an ERROR, exit 1, the TIFF
# untouched -- with and without --overwrite and --compress-zip.
# B2: mode 2 with an output folder the system cannot compare left the whole tree out, "No TIFF
# files found", exit 0 (dev16: 2 ERRORs, exit 1). Each file left out for "cannot tell" is now an
# ERROR, exit 1, in a dry run too.

FOLDER_MAYBE_OUTPUT = "cannot tell whether its folder is the output folder - left out"
CX_RUNS = {"plain": [], "overwrite": ["--overwrite"], "zip": ["--compress-zip"],
           "zip-overwrite": ["--compress-zip", "--overwrite"]}


def add_camera_jpeg(folder: Path):
    """The Fuji JPEG of the folder's TIFF (copy-exif's pair), made under a plain name."""
    from test_audit_round34 import make_jpeg
    make_jpeg(folder / NAME.replace(".tif", ".jpg"), folder.parent.parent / "plain")


def copy_exif_in_process(folder: Path, monkeypatch, capsys, *extra):
    from tiff_workflow import copy_exif_to_tiff as cx
    monkeypatch.chdir(folder.parent)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    rc = cx.main(["--input-dir", str(folder), "--workers", "1", *extra])
    return rc, capsys.readouterr().out


@need_tools
@windows_only
@pytest.mark.parametrize("run_", list(CX_RUNS))
@pytest.mark.parametrize("spelling", ["junction", "subst", "unc"])
def test_b1_copy_exif_never_writes_over_its_tiff_by_another_path(roll, tmp_path, monkeypatch,
                                                                capsys, subst_letter, spelling,
                                                                run_):
    if spelling == "junction":
        other = str(junction(roll, tmp_path / HOSTILE / "alias [J] 50%"))
    elif spelling == "subst":
        other = subst_letter(roll)
    else:
        other = unc_name(roll)
    add_camera_jpeg(roll)
    before = stamp(roll / NAME)
    listing = sorted(os.listdir(roll))
    rc, out = copy_exif_in_process(roll, monkeypatch, capsys, "--output-dir", other,
                                   *CX_RUNS[run_])
    assert f"ERROR ({IS_SOURCE}) | {NAME}" in out, out
    assert rc == 1, out
    assert stamp(roll / NAME) == before, "the TIFF itself was written"
    assert sorted(os.listdir(roll)) == listing


@need_tools
@windows_only
@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry-run"])
def test_b2_an_output_folder_that_cannot_be_compared_is_an_error_not_a_no_op(tmp_path, monkeypatch,
                                                                            capsys, dry):
    """The checker's ck_f6_unknown: the output folder lies OUTSIDE the tree and its stat is
    denied (the real WinError 5). dev17 left both photos out with a WARN, "No TIFF files found",
    exit 0. Still left out (it may be this run's output), but each is an ERROR and the run exit 1."""
    from backends import allow_read, deny_read
    lib = _tree(tmp_path)
    out = tmp_path / HOSTILE / "elsewhere [x]" / "flat out"
    out.mkdir(parents=True)
    before = {p: stamp(p) for p in lib.rglob("*.tif")}
    deny_read(out)
    try:
        with pytest.raises(OSError):
            os.stat(out)
        extra = ["--dry-run"] if dry else []
        rc, screen = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(out), *extra)
    finally:
        allow_read(out)
    assert screen.count(f"ERROR ({FOLDER_MAYBE_OUTPUT})") == len(before) == 2, screen
    assert rc == 1, screen
    assert {p: stamp(p) for p in lib.rglob("*.tif")} == before
    assert os.listdir(out) == []


@need_tools
def test_b2_one_folder_that_cannot_be_compared_is_its_files_error(tmp_path, monkeypatch, capsys):
    """The same per folder: the output folder is named another way (here: the system says one
    subfolder cannot be compared), that folder's photo is an ERROR, the others run, exit 1."""
    lib = _tree(tmp_path)
    out = tmp_path / HOSTILE / "flat out"
    out.mkdir()
    subs = [d for d in lib.iterdir() if d.is_dir()]
    assert len(subs) == 1
    real = tw.disk_id

    def cannot(path):
        if tw.same_path(str(path), str(subs[0])):
            raise OSError("cannot read")
        return real(path)
    monkeypatch.setattr(tw, "disk_id", cannot)
    rc, screen = compress(lib, monkeypatch, capsys, 2, "--output-dir", str(out))
    assert screen.count(f"ERROR ({FOLDER_MAYBE_OUTPUT})") == 1, screen
    assert rc == 1, screen
    assert len(os.listdir(out)) == 1, "the root's photo still ran"
