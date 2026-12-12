"""Audit round 51, second fix pass (3.4.0-dev17): two ways a photo was lost for good.

- B3: copy-exif `--input-dir "A;B" --output-dir B --overwrite`, the same TIFF name in both: A's
  copy landed over B's original, exit 0, B's pixels in no file. Refused as compress refuses it, by
  the text and by the system's answer (a junction to B); "cannot tell" refuses. A dry run says the
  same refusals as the real run (n2), B1's too.
- B4: Delete OLD_TIFFs with OLD_TIFFs a junction to the photo's own folder: the photo was compared
  with itself, "verified" and deleted. tw.same_file is asked in the verdict and again right before
  the delete; Restore and tools/move_old_backups.py ask too.
- n4: neither walks such a junction into itself (one photo was compared 63 times).

Every fixture in a hostile folder (Japanese, [ ], a space, '%'); real junctions.
"""

import importlib.util
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round34 import make_jpeg, make_tiff  # noqa: E402
from test_audit_round40 import purge  # noqa: E402
from test_audit_round44 import mode9, restore  # noqa: E402
from test_audit_round45 import need_tools  # noqa: E402
from test_audit_round51 import (CX_RUNS, HOSTILE, IS_SOURCE, NAME, copy_exif_in_process,  # noqa: E402
                                junction, md5, stamp, windows_only)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

ANOTHER = "would replace another source file of this run - refused"
MAYBE_ANOTHER = "cannot tell whether the output is another source file of this run - refused"


def pixels(path):
    import tifffile
    return tifffile.imread(str(path)).tobytes()


# --- B3: copy-exif never replaces another TIFF of the run ---------------------------------------

@pytest.fixture
def rolls(tmp_path):
    """A and B, two rolls with the same TIFF name and its Fuji JPEG: two different photos."""
    made = []
    for i, name in enumerate(("A roll [1] 夏", "B roll [2] 50%")):
        folder = tmp_path / HOSTILE / name
        make_tiff(folder, NAME, seed=70 + i)
        make_jpeg(folder / NAME.replace(".tif", ".jpg"), tmp_path / "plain")
        made.append(folder)
    return made


def run_rolls(folders, out, monkeypatch, capsys, *extra):
    from tiff_workflow import copy_exif_to_tiff as cx
    monkeypatch.chdir(folders[0].parent)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    rc = cx.main(["--input-dir", ";".join(str(f) for f in folders), "--output-dir", str(out),
                  "--workers", "1", *extra])
    return rc, capsys.readouterr().out


@need_tools
@pytest.mark.parametrize("dry", [[], ["--dry-run"]], ids=["run", "dry-run"])
@pytest.mark.parametrize("order", ["A;B", "B;A"])
@pytest.mark.parametrize("run_", ["overwrite", "zip-overwrite"])
def test_b3_another_tiff_of_the_run_is_never_replaced(rolls, monkeypatch, capsys, run_, order, dry):
    a, b = rolls
    of_b, of_a = pixels(b / NAME), stamp(a / NAME)
    folders = rolls if order == "A;B" else rolls[::-1]
    rc, out = run_rolls(folders, b, monkeypatch, capsys, *CX_RUNS[run_], *dry)
    assert pixels(b / NAME) == of_b, "B's photo is gone: " + out
    assert out.count(f"ERROR ({ANOTHER}) | {NAME} | {b / NAME}") == 1, out
    assert rc == 1, out
    assert stamp(a / NAME) == of_a
    assert sorted(os.listdir(b)) == sorted([NAME, NAME.replace(".tif", ".jpg")])


@need_tools
@windows_only
@pytest.mark.parametrize("dry", [[], ["--dry-run"]], ids=["run", "dry-run"])
@pytest.mark.parametrize("order", ["A;B", "B;A"])
@pytest.mark.parametrize("run_", ["overwrite", "zip-overwrite"])
def test_b3_another_tiff_of_the_run_through_a_junction(rolls, tmp_path, monkeypatch, capsys, run_,
                                                       order, dry):
    """The output folder is B by a junction: A's copy would replace B's photo (B3), B's own copy
    the photo itself (B1). Both refused, nothing written -- no `_v2` next to B's photo either."""
    a, b = rolls
    alias = junction(b, tmp_path / HOSTILE / "alias [J] 50%")
    before = stamp(a / NAME), stamp(b / NAME)
    folders = rolls if order == "A;B" else rolls[::-1]
    rc, out = run_rolls(folders, alias, monkeypatch, capsys, *CX_RUNS[run_], *dry)
    assert (stamp(a / NAME), stamp(b / NAME)) == before, out
    assert out.count(f"ERROR ({ANOTHER}) | {NAME} | {alias / NAME}") == 1, out
    assert out.count(f"ERROR ({IS_SOURCE}) | {NAME} | {alias / NAME}") == 1, out
    assert rc == 1, out
    assert sorted(os.listdir(b)) == sorted([NAME, NAME.replace(".tif", ".jpg")])


@need_tools
def test_b3_cannot_tell_refuses(rolls, tmp_path, monkeypatch, capsys):
    """A source whose disk id cannot be read: the file at the destination may be that photo."""
    out_dir = tmp_path / HOSTILE / "out [x]"
    there = make_tiff(out_dir, NAME, seed=79)
    before = stamp(there)
    real, b = tw.disk_id, rolls[1]

    def cannot(path):
        if tw.same_path(str(path), str(b / NAME)):
            raise OSError("cannot read")
        return real(path)
    monkeypatch.setattr(tw, "disk_id", cannot)
    rc, out = run_rolls(rolls, out_dir, monkeypatch, capsys, "--overwrite")
    assert stamp(there) == before, out
    assert f"ERROR ({MAYBE_ANOTHER}) | {NAME} | {there}" in out, out
    assert rc == 1


@need_tools
@windows_only
@pytest.mark.parametrize("run_", list(CX_RUNS))
def test_n2_a_dry_run_says_the_refusal_of_the_real_run(rolls, tmp_path, monkeypatch, capsys, run_):
    """B1 in a dry run: it said `DRY (EXIF)`, exit 0, where the real run refuses."""
    a = rolls[0]
    alias = junction(a, tmp_path / HOSTILE / "alias [J] 50%")
    before = stamp(a / NAME)
    rc, out = copy_exif_in_process(a, monkeypatch, capsys, "--output-dir", str(alias), "--dry-run",
                                   *CX_RUNS[run_])
    assert f"ERROR ({IS_SOURCE}) | {NAME} | {alias / NAME}" in out, out
    assert rc == 1 and stamp(a / NAME) == before


@need_tools
@pytest.mark.parametrize("run_", list(CX_RUNS))
def test_control_a_separate_output_folder_works_as_before(rolls, tmp_path, monkeypatch, capsys,
                                                          run_):
    """Guard: two rolls into a third folder: x.tif and x_v2.tif, each from its own photo; a
    repeat SKIPs the first without --overwrite and replaces it with it."""
    out_dir = tmp_path / HOSTILE / "out [x] 夏"
    before = [stamp(f / NAME) for f in rolls]
    rc, out = run_rolls(rolls, out_dir, monkeypatch, capsys, *CX_RUNS[run_])
    assert rc == 0, out
    v2 = NAME.replace(".tif", "_v2.tif")
    assert sorted(os.listdir(out_dir)) == [NAME, v2]
    assert [pixels(out_dir / n) for n in (NAME, v2)] == [pixels(f / NAME) for f in rolls]
    (out_dir / v2).unlink()
    rc, out = run_rolls(rolls[:1], out_dir, monkeypatch, capsys, *CX_RUNS[run_])
    assert rc == 0 and ("SKIP (exists in OutputDir)" in out) == ("overwrite" not in run_), out
    assert pixels(out_dir / NAME) == pixels(rolls[0] / NAME)
    assert [stamp(f / NAME) for f in rolls] == before


# --- B4: Delete OLD_TIFFs never deletes the photo itself ----------------------------------------

@pytest.fixture
def photo(tmp_path):
    folder = tmp_path / HOSTILE / "roll [1] 夏"
    return make_tiff(folder, NAME, seed=81)


@need_tools
@windows_only
@pytest.mark.parametrize("compressed", [False, True], ids=["never-compressed", "after-mode-9"])
def test_b4_an_old_tiffs_that_is_the_photos_own_folder_is_kept(photo, monkeypatch, capsys,
                                                               compressed):
    folder = photo.parent
    link = junction(folder, folder / "OLD_TIFFs")
    if compressed:
        mode9(folder, monkeypatch, capsys)
    before = {p.name: md5(p) for p in folder.glob("*.tif")}
    assert len(before) == (2 if compressed else 1)
    ok = purge(monkeypatch, folder)
    screen = capsys.readouterr().out
    assert {p.name: md5(p) for p in folder.glob("*.tif")} == before, screen
    assert ok is False and "DELETED" not in screen, screen
    assert "this is the photo itself" in screen, screen
    os.rmdir(link)


@need_tools
def test_b4_the_system_cannot_tell(photo, monkeypatch, capsys):
    mode9(photo.parent, monkeypatch, capsys)
    backup = photo.parent / "OLD_TIFFs" / NAME
    real = tw.disk_id

    def cannot(path):
        if tw.same_path(str(path), str(backup)):
            raise OSError("no file index")
        return real(path)
    monkeypatch.setattr(tw, "disk_id", cannot)
    ok = purge(monkeypatch, photo.parent)
    screen = capsys.readouterr().out
    assert backup.exists() and ok is False, screen
    assert "cannot tell whether this is a second copy" in screen, screen


@windows_only
def test_b4_a_sidecar_is_the_same(tmp_path):
    folder = tmp_path / HOSTILE
    folder.mkdir()
    (folder / "note 夏.txt").write_bytes(b"x")
    link = junction(folder, folder / "OLD_TIFFs")
    verdict = ct._purge_verdict((link / "note 夏.txt", folder / "note 夏.txt", 1))
    assert verdict is not None and "the photo itself" in verdict[2]
    os.rmdir(link)


@windows_only
def test_b4_asked_again_right_before_the_delete(photo, monkeypatch, capsys):
    """The verdict was given for two files; by the delete they are one (the folder was replaced
    by a link, with the sizes and dates that were checked)."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    folder = photo.parent
    link = junction(folder, folder / "OLD_TIFFs")
    item = (link / NAME, photo, photo.stat().st_size)
    looked = (ct._size_and_time(item[0]), ct._size_and_time(photo))
    deleted, kept, failed = ct._purge_delete(folder, [link], [item], {(item[0], item[1]): looked})
    screen = capsys.readouterr().out
    assert photo.exists(), screen
    assert (deleted, kept, failed) == (0, [item[0]], 0) and "KEPT (this is the photo" in screen
    os.rmdir(link)


@need_tools
@windows_only
def test_restore_skips_the_photo_itself(photo, monkeypatch, capsys):
    link = junction(photo.parent, photo.parent / "OLD_TIFFs")
    before = stamp(photo)
    ok, screen, _asked = restore(monkeypatch, capsys, photo.parent, overwrite=True)
    assert stamp(photo) == before
    assert ok and screen.count("SKIP (this is the photo itself") == 1, screen
    assert "OVERWRITE" not in screen
    os.rmdir(link)


@need_tools
@windows_only
@pytest.mark.parametrize("linked", [False, True], ids=["real-folder", "junction-elsewhere"])
@pytest.mark.parametrize("what", ["delete", "restore"])
def test_control_a_normal_old_tiffs_works_as_before(photo, tmp_path, monkeypatch, capsys, linked,
                                                    what):
    """Guard: a real OLD_TIFFs and one that is a junction to a folder of backups elsewhere."""
    folder, original, shot = photo.parent, md5(photo), pixels(photo)
    link = folder / "OLD_TIFFs"
    if linked:
        (tmp_path / HOSTILE / "backups elsewhere").mkdir()
        junction(tmp_path / HOSTILE / "backups elsewhere", link)
    mode9(folder, monkeypatch, capsys)
    assert md5(link / NAME) == original != md5(photo)
    if what == "delete":
        ok = purge(monkeypatch, folder)
        screen = capsys.readouterr().out
        assert ok and "Done. Deleted 1 file(s)." in screen, screen
        assert os.listdir(folder) == [NAME] and pixels(photo) == shot
    else:
        ok, screen, _asked = restore(monkeypatch, capsys, folder, overwrite=True)
        assert ok and "Moved 1 file(s)" in screen, screen
        assert md5(photo) == original and os.listdir(link) == []


# --- n4: the walk -------------------------------------------------------------------------------

@windows_only
def test_n4_a_junction_to_its_own_path_is_listed_and_not_entered(tmp_path):
    root = tmp_path / HOSTILE
    roll, other = root / "roll [1]", tmp_path / "elsewhere 夏"
    roll.mkdir(parents=True)
    (other / "day" / "OLD_TIFFs").mkdir(parents=True)
    links = [junction(roll, roll / "OLD_TIFFs"),            # its own folder
             junction(root, roll / "up"),                   # a folder above
             junction(other, root / "linked library")]      # somewhere else: entered, as before
    found = ct._dirs_below(root)
    assert found == sorted([roll, links[0], links[1], links[2], links[2] / "day",
                            links[2] / "day" / "OLD_TIFFs"])
    old_dirs, items = ct._purge_collect(root)
    assert old_dirs == sorted([links[0], links[2] / "day" / "OLD_TIFFs"]) and items == []
    for link in links:
        os.rmdir(link)


def test_n4_the_walk_finds_what_rglob_found(tmp_path):
    """Guard: without a loop, the folders of Path.rglob, in its order."""
    root = tmp_path / HOSTILE
    for d in ("a [1]/OLD_TIFFs/OLD_TIFFs", ".hidden/OLD_TIFFs", "b 夏/c/old_tiffs", "d"):
        (root / d).mkdir(parents=True)
    (root / "a [1]" / "x.tif").write_bytes(b"x")
    assert ct._dirs_below(root) == sorted(d for d in root.rglob("*") if d.is_dir())


# --- the same hole in tools/move_old_backups.py -------------------------------------------------

@windows_only
@pytest.mark.parametrize("go", [True, False])
def test_move_tool_never_moves_the_photo_itself(tmp_path, monkeypatch, capsys, go):
    """OLD_TIFFs a junction to the photo's folder: the "backup" was copied to the backup drive,
    verified there and removed -- the photo left the library. (`find` is replaced: os.walk enters
    a junction up to Python 3.11 only.)"""
    spec = importlib.util.spec_from_file_location("mob51", ROOT / "tools" / "move_old_backups.py")
    tool = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(tool)
    source = tmp_path / HOSTILE
    folder = source / "2019" / "roll [1]"
    folder.mkdir(parents=True)
    photo = folder / NAME
    photo.write_bytes(b"PHOTO")
    link = junction(folder, folder / "OLD_TIFFs")
    monkeypatch.setattr(tool, "find", lambda *a: [link / NAME])
    monkeypatch.setattr(sys, "stdout", SimpleNamespace(write=sys.stdout.write,
                                                       flush=lambda: None))
    rc = tool.main(["--source", str(source), "--roots", "2019", "--folder", "OLD_TIFFs",
                    "--dest", str(tmp_path / "backup drive")] + (["--go"] if go else []))
    out = capsys.readouterr().out
    assert photo.exists() and photo.read_bytes() == b"PHOTO", out
    assert rc == 1 and "are the photo itself, not a backup of it" in out, out
    os.rmdir(link)
