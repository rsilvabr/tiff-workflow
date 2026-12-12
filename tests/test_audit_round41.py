"""Audit round 41 (3.4.0-dev7): Delete OLD_TIFFs on v3.3.0's IPTC copies; three deletes by name
or path (the audit of 2026-12-10: C-2's purge half, B-1, B-6, B-3).

- 41.1 (C-2, the unifier's extension): v3.3.0 rewrote the IPTC of every file that had one and
  added `IPTC:EnvelopeRecordVersion`; Capture One writes none. dev6's Delete OLD_TIFFs kept the
  backup of every such copy -- also one that lost nothing -- with "edited after it was
  written?". `_copy_additions` ignores the two record-version datasets
  (`tw.IPTC_RECORD_VERSION_TAGS`, owner's answer Q5) when the copy only GAINED them.
- 41.2 (B-1): `tools/move_old_backups.py` with a `--dest` that is the source (the same folder, a
  junction, a folder inside it) compared each backup with itself and deleted it, exit 0.
- 41.3 (B-6): a read-only backup was never deleted -- Delete OLD_TIFFs printed an ERROR and a
  green "Done.", returned True; the tool failed on it on every run.
- 41.4 (B-3): `thumbnails --remove` deleted any JPG/PNG named `*_thumb*` unread (a 3000x2000
  photo), and its --dry-run promised to remove the TIFF the real run kept.

Real ImageMagick and exiftool; every fixture in a hostile folder (Japanese, [ ], a space, '%',
parentheses), built under a plain name and renamed.
"""

import hashlib
import os
import shutil
import stat
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from backends import LANES, run_backend  # noqa: E402
from test_audit_round39 import ROUTES, VICTIM, exif  # noqa: E402
from test_audit_round40 import make_scan, purge, v330, v330_compress  # noqa: E402,F401

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
need_tools = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")
HOSTILE = "190815_Film_伊豆沼_夏 [FINAL] 50%off (x)"
MOVE_TOOL = ROOT / "tools" / "move_old_backups.py"


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def tree(root: Path) -> dict:
    """Every file under `root`: relative path -> md5 (a junction is not followed)."""
    out = {}
    for dirpath, dirnames, filenames in os.walk(root):
        dirnames[:] = [d for d in dirnames if not os.path.islink(os.path.join(dirpath, d))
                       and not _is_junction(os.path.join(dirpath, d))]
        for f in filenames:
            full = Path(dirpath) / f
            out[str(full.relative_to(root))] = md5(full)
    return out


def _is_junction(path) -> bool:
    try:
        return bool(os.lstat(path).st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except (OSError, AttributeError):
        return False


# --- 41.1 an IPTC record version the copy gained ----------------------------------------------

def dataset(record: int, number: int, data: bytes) -> bytes:
    """One IIM dataset: 0x1C, record, dataset number, length (2 bytes), data."""
    return bytes([0x1C, record, number]) + len(data).to_bytes(2, "big") + data


#: What Capture One writes into tag 33723 (read on DSC0001_srgb.tif of the owner's fixtures):
#: CodedCharacterSet UTF-8 and ApplicationRecordVersion 4 -- no EnvelopeRecordVersion.
ENVELOPE = dataset(1, 0, b"\x00\x04")
CHARSET = dataset(1, 90, b"\x1b%G")
APPLICATION = dataset(2, 0, b"\x00\x04")
DATA = (dataset(2, 10, b"3") + dataset(2, 25, "伊豆沼".encode()) + dataset(2, 55, b"20260429"))
C1_IIM = CHARSET + APPLICATION + DATA


def iptc_tags(iim: bytes, private=False):
    """The extratags of a scan whose IPTC is `iim` in tag 33723 (UNDEFINED, as Capture One),
    with SilverFast's private 35244 when `private`."""
    tags = [(33723, 7, len(iim), iim, True)]
    if private:
        tags.append((35244, "s", 0, "Kodak Gold 200", True))
    return tuple(tags)


def iptc(path) -> dict:
    """The IPTC datasets of `path` as exiftool names them (read with -n)."""
    out = {}
    for line in exif(path, "-a", "-G1", "-s", "-n", "-IPTC:all").splitlines():
        if ":" in line:
            key, value = line.split(":", 1)
            out[key.replace("[IPTC]", "").strip()] = value.strip()
    return out


@need_tools
@pytest.mark.parametrize("old_iim, new_iim, gained", [
    (C1_IIM, ENVELOPE + C1_IIM, {"EnvelopeRecordVersion"}),
    (CHARSET + DATA, CHARSET + APPLICATION + DATA, {"ApplicationRecordVersion"}),
    (CHARSET + DATA, ENVELOPE + CHARSET + APPLICATION + DATA,
     {"EnvelopeRecordVersion", "ApplicationRecordVersion"}),
], ids=["envelope", "application", "both"])
def test_a_record_version_the_copy_gained_is_no_addition(tmp_path, old_iim, new_iim, gained):
    """dev6: `IPTC:EnvelopeRecordVersion added` -> the backup kept, "edited after it was
    written?". The record version is the IIM's version, no data of the photo."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_scan(folder / "OLD_TIFFs", tags=iptc_tags(old_iim))
    copy = make_scan(folder, tags=iptc_tags(new_iim))
    assert set(iptc(copy)) - set(iptc(backup)) == gained
    assert tw.tiff_metadata_diff(str(backup), str(copy)) == []
    assert ct._copy_additions(backup, copy, [(0, 0)], 60) == []
    assert ct._compare_tiff_metadata(backup, copy) == (True, "IDENTICAL (64x48, 1 page(s))")


def test_the_record_version_tags_are_one_tuple_in_the_common_module():
    """The wizard reads the one list (no second copy): round 48 widens the groups and must keep
    this tuple the one place."""
    assert tw.IPTC_RECORD_VERSION_TAGS == ("IPTC:EnvelopeRecordVersion",
                                           "IPTC:ApplicationRecordVersion")
    src = (ROOT / "tiff_workflow" / "wizard.py").read_text(encoding="utf-8")
    # round 48: read through tw.is_iptc_record_version (the IPTC of any block), still this tuple
    assert "tw.is_iptc_record_version" in src
    assert "EnvelopeRecordVersion\"" not in src and "ApplicationRecordVersion\"" not in src


@need_tools
@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_v330_copy_of_a_capture_one_export_lets_its_backup_go(tmp_path, route, monkeypatch,
                                                                capsys, v330):
    """The prove-it test of 41.1: v3.3.0's own mode 9 on a scan with Capture One's IPTC. The copy
    lost nothing; it gained `IPTC:EnvelopeRecordVersion`. dev6 KEPT the backup for ever with
    "its copy differs ... (edited after it was written?)"."""
    folder = tmp_path / ROUTES[route]
    make_scan(folder, tags=iptc_tags(C1_IIM))
    v330_compress(v330, folder)
    backup, copy = folder / "OLD_TIFFs" / VICTIM, folder / VICTIM
    assert "EnvelopeRecordVersion" in iptc(copy) and "EnvelopeRecordVersion" not in iptc(backup)
    assert purge(monkeypatch, folder) is True
    out = capsys.readouterr().out
    assert not backup.exists(), out
    assert f"DELETED: OLD_TIFFs{os.sep}{VICTIM}" in out and ct._DIFFERS not in out, out
    assert copy.is_file()


@need_tools
def test_every_other_pair_keeps_its_verdict_and_its_sentence(tmp_path, monkeypatch, capsys,
                                                             v330):
    """One folder of v3.3.0 copies, the purge over all of them: the copy that lost nothing goes
    (dev6 kept it); a copy that lost 35244 keeps "keep the backup (docs/known_issues.md)"; one
    with an IPTC dataset added by hand, or a record version CHANGED, keeps "differs"; one whose
    record version was REMOVED keeps "lost". Only ADDED, only the two exact keys."""
    folder = tmp_path / ROUTES["pct"]
    names = {"good": "a good (1).tif", "lost": "b lost 35244 [x].tif",
             "added": "c caption added.tif", "changed": "d version 2.tif",
             "removed": "e version gone.tif"}
    for key, name in names.items():
        make_scan(folder, name=name, tags=iptc_tags(C1_IIM, private=key == "lost"))
    v330_compress_all(v330, folder, len(names))
    edits = {"added": ("-IPTC:Caption-Abstract=伊豆沼の夏",),
             "changed": ("-IPTC:ApplicationRecordVersion=2",),
             "removed": ("-IPTC:ApplicationRecordVersion=",)}
    for key, args in edits.items():
        assert exif(folder / names[key], "-q", "-overwrite_original", *args) == ""
    assert "ApplicationRecordVersion" not in iptc(folder / names["removed"])
    assert iptc(folder / names["changed"])["ApplicationRecordVersion"] == "2"

    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    old = folder / "OLD_TIFFs"
    assert not (old / names["good"]).exists(), out
    for key in ("lost", "added", "changed", "removed"):
        assert (old / names[key]).is_file(), (key, out)
    line = {key: next(ln for ln in out.splitlines()
                      if ln.startswith(f"  ! OLD_TIFFs{os.sep}{names[key]}:"))
            for key in ("lost", "added", "changed", "removed")}
    assert "(page 0: tag 35244 lost)" in line["lost"] and line["lost"].endswith(ct._KEEP_IT)
    assert "IPTC:Caption-Abstract added" in line["added"] and line["added"].endswith(ct._DIFFERS)
    assert "IPTC:ApplicationRecordVersion" in line["changed"] \
        and line["changed"].endswith(ct._DIFFERS), line["changed"]
    assert "IPTC:ApplicationRecordVersion lost" in line["removed"] \
        and line["removed"].endswith(ct._KEEP_IT), line["removed"]


def v330_compress_all(entry, folder, count):
    """compress mode 9 of v3.3.0 on a folder of `count` scans."""
    env = dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="")
    r = subprocess.run([sys.executable, str(entry), "compress", "--mode", "9", "--input-dir",
                        str(folder), "--workers", "1"], env=env, capture_output=True,
                       timeout=600, cwd=str(folder.parent))
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0 and f"{count} OK" in out, out[-2000:]


# --- 41.3 a read-only backup ------------------------------------------------------------------

def said(monkeypatch):
    """Every (text, style) the wizard shows."""
    lines = []
    real = ct._say

    def record(text, style=""):
        lines.append((ct._plain(text), style))
        real(text, style)
    monkeypatch.setattr(ct, "_say", record)
    return lines


@need_tools
def test_a_read_only_backup_of_mode9_is_deleted(tmp_path, monkeypatch, capsys):
    """A scan copied from a CD is read-only; mode 9 keeps the attribute on its backup. dev6:
    `ERROR deleting ... Access denied`, then a green "Done. Deleted 0 file(s)." and True -- on
    every run."""
    from tiff_workflow import compress_tiff_zip as cz
    folder = tmp_path / HOSTILE
    src = make_scan(folder)
    os.chmod(src, stat.S_IREAD)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    assert cz.main(["--mode", "9", "--input-dir", str(folder), "--workers", "1"]) == 0
    backup = folder / "OLD_TIFFs" / VICTIM
    assert tw.is_read_only(str(backup)) is True, capsys.readouterr().out
    capsys.readouterr()
    shown = said(monkeypatch)
    assert purge(monkeypatch, folder) is True
    out = capsys.readouterr().out
    assert not backup.exists() and not (folder / "OLD_TIFFs").exists(), out
    assert ("\nDone. Deleted 1 file(s).", "green") in shown, out
    assert tw.is_read_only(str(folder / VICTIM)) is True, "the copy keeps its attribute"


@need_tools
@pytest.mark.parametrize("read_only", [False, True], ids=["writable", "read-only"])
def test_a_delete_that_fails_is_said_red_and_the_run_fails(tmp_path, monkeypatch, capsys,
                                                           read_only):
    """A backup held open by another program cannot be deleted: dev6 printed the ERROR, then a
    green "Done. Deleted 0 file(s)." and returned True. A read-only one keeps its attribute."""
    folder = tmp_path / HOSTILE
    backup = make_scan(folder / "OLD_TIFFs")
    make_scan(folder)
    if read_only:
        os.chmod(backup, stat.S_IREAD)
    shown = said(monkeypatch)
    try:
        with open(backup, "rb"):            # no FILE_SHARE_DELETE: the delete is refused
            result = purge(monkeypatch, folder)
        out = capsys.readouterr().out
        assert result is False, out
        assert backup.is_file()
        assert f"ERROR deleting OLD_TIFFs{os.sep}{VICTIM}" in out, out
        done = [s for s in shown if s[0].lstrip().startswith("Done.")]
        assert done and done[0][1] == "red" and "FAILED 1" in done[0][0], done
        assert tw.is_read_only(str(backup)) is read_only
    finally:
        if backup.exists():
            os.chmod(backup, stat.S_IWRITE)


# --- 41.2 / 41.3 tools/move_old_backups.py ------------------------------------------------------

def library(base: Path):
    """(root, backup, its place): root/2019/<hostile>/OLD_TIFFs/<photo> and the copy in its
    place. The tool reads no pixel: the bytes are enough."""
    root = base / "写真 [lib] 50%"
    shoot = root / "2019" / HOSTILE
    (shoot / "OLD_TIFFs").mkdir(parents=True)
    backup = shoot / "OLD_TIFFs" / VICTIM
    backup.write_bytes(b"II*\x00" + os.urandom(4000))
    (shoot / VICTIM).write_bytes(b"II*\x00" + os.urandom(1000))
    return root, backup, shoot / VICTIM


def move_tool(source: Path, dest: Path, go=True):
    args = [sys.executable, "-B", str(MOVE_TOOL), "--folder", "OLD_TIFFs", "--source",
            str(source), "--roots", "2019", "--dest", str(dest)] + (["--go"] if go else [])
    env = dict(os.environ, TIFFWORKFLOW_SETTINGS="", PYTHONIOENCODING="utf-8")
    r = subprocess.run(args, capture_output=True, env=env, timeout=120)
    return r.returncode, r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def junction(link: Path, target: Path):
    r = subprocess.run(["cmd", "/c", "mklink", "/J", str(link), str(target)], capture_output=True)
    if r.returncode != 0:
        pytest.skip(f"mklink /J failed: {r.stdout!r} {r.stderr!r}")


@pytest.mark.parametrize("how", ["same", "junction", "inside", "contains"])
def test_move_tool_refuses_a_dest_that_is_the_source(tmp_path, how):
    """B-1: every backup was `already on the backup (identical) -- source removed`, exit 0: it
    had been compared with itself. Refused with exit 2 before anything is touched."""
    root, backup, _place = library(tmp_path)
    if how == "same":
        dest = root
    elif how == "junction":
        dest = tmp_path / "バックアップ [J] drive"
        junction(dest, root)
    elif how == "inside":
        dest = root / "OLD_TIFFS_BCK"
    else:
        dest = tmp_path
    before = tree(tmp_path)
    try:
        rc, out = move_tool(root, dest)
        assert rc == 2, out
        why = {"inside": "would find its own copies as backups",     # each case its own reason
               "contains": "would share one tree"}.get(how, "would be compared with themselves")
        assert "ERROR: --dest" in out and why in out, out
        assert tree(tmp_path) == before, out
        assert backup.is_file()
        if how == "inside":
            assert not dest.exists()
    finally:
        if how == "junction":
            os.rmdir(dest)


def test_move_tool_never_deletes_a_backup_that_is_its_own_copy(tmp_path):
    """A second name the folder check cannot see (a share onto the same disk; here a hard
    link at the destination): os.samefile before every delete. dev6 removed the source."""
    root, backup, _place = library(tmp_path)
    dest = tmp_path / "backup drive [H]"
    twin = dest / backup.relative_to(root)
    twin.parent.mkdir(parents=True)
    os.link(backup, twin)
    before = md5(backup)
    rc, out = move_tool(root, dest)
    assert rc == 1, out
    assert "SKIPPED: the destination IS this file -- source kept" in out, out
    assert backup.is_file() and md5(backup) == before


def test_move_tool_moves_to_a_real_destination(tmp_path):
    """The control: a destination apart from the source still moves and removes."""
    root, backup, place = library(tmp_path)
    data = backup.read_bytes()
    dest = tmp_path / "backup drive [H]"
    rc, out = move_tool(root, dest)
    assert rc == 0 and "] moved  " in out, out
    assert not backup.exists() and place.is_file()
    assert (dest / backup.relative_to(root)).read_bytes() == data


def test_move_tool_moves_a_read_only_backup_and_keeps_the_attribute(tmp_path):
    """B-6: `FAILED: [WinError 5] ... -- source kept`, exit 1, on every run: the copy was made
    and verified, the delete refused. Now moved; the copy on the backup drive is read-only
    too."""
    root, backup, _place = library(tmp_path)
    data = backup.read_bytes()
    os.chmod(backup, stat.S_IREAD)
    dest = tmp_path / "backup drive [H]"
    moved = dest / backup.relative_to(root)
    try:
        rc, out = move_tool(root, dest)
        assert rc == 0 and "] moved  " in out, out
        assert not backup.exists()
        assert moved.read_bytes() == data and tw.is_read_only(str(moved)) is True
    finally:
        for p in (backup, moved):
            if p.exists():
                os.chmod(p, stat.S_IWRITE)


# --- 41.4 thumbnails --remove -------------------------------------------------------------------

def picture(folder: Path, name: str, size: str):
    """A JPG/PNG of `size` (WxH) named `name`, written by magick under a plain name."""
    tmp = folder.parent / f"_plain_{os.getpid()}{Path(name).suffix}"
    subprocess.run(["magick", "-size", size, "xc:gray50", str(tmp)], check=True,
                   capture_output=True, timeout=120)
    os.replace(tmp, folder / name)
    return folder / name


@need_tools
@pytest.mark.parametrize("lane", LANES)
def test_remove_keeps_a_jpg_or_png_larger_than_size(tmp_path, lane):
    """B-3: hitchhiker_thumb.jpg (3000x2000), gallery_thumb.png, cover_thumb_v2.jpeg were
    REMOVED unread, and a JPG that does not decode too; the dry run listed the 1200x800 TIFF the
    real run kept. Now the dry run and the run name the same file: the thumbnail this script
    wrote."""
    folder = tmp_path / HOSTILE
    folder.mkdir()
    src = folder / "scan.tif"
    tifffile.imwrite(str(tmp_path / "plain.tif"),
                     np.random.default_rng(41).integers(0, 256, (300, 400, 3), dtype=np.uint8),
                     photometric="rgb")
    os.replace(tmp_path / "plain.tif", src)
    env = dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_UPDATE_CHECK="1")
    r = run_backend(lane, "generate_thumbnails.py", ["--input-dir", folder], tmp_path, env=env)
    assert r.returncode == 0 and (folder / "scan_thumb.jpg").is_file(), r.stdout
    kept = [picture(folder, "hitchhiker_thumb.jpg", "3000x2000"),
            picture(folder, "gallery_thumb.png", "1024x768"),
            picture(folder, "cover_thumb_v2.jpeg", "2400x1600"),
            picture(folder, "hitchhiker_thumb.tif", "1200x800")]
    broken = folder / "broken_thumb.jpg"
    broken.write_bytes(b"\xff\xd8\xff\xe0 not a jpeg " + os.urandom(200))
    kept.append(broken)
    sums = {p: md5(p) for p in kept}

    dry = run_backend(lane, "generate_thumbnails.py",
                      ["--input-dir", folder, "--remove", "--dry-run"], tmp_path, env=env)
    assert dry.returncode == 0, dry.stdout
    would = [ln.split("| ")[-1] for ln in dry.stdout.splitlines() if "DRY-RUN (would remove)" in ln]
    assert would == ["scan_thumb.jpg"], dry.stdout
    assert (folder / "scan_thumb.jpg").is_file()

    run = run_backend(lane, "generate_thumbnails.py", ["--input-dir", folder, "--remove"],
                      tmp_path, env=env)
    assert run.returncode == 0, run.stdout
    removed = [ln.split("| ")[-1] for ln in run.stdout.splitlines() if "] REMOVED |" in ln]
    assert removed == would, run.stdout
    assert not (folder / "scan_thumb.jpg").exists()
    for p in kept:
        assert p.is_file() and md5(p) == sums[p], (p.name, run.stdout)
    assert "3000x2000 is larger than --size 256 - kept) | hitchhiker_thumb.jpg" in run.stdout
    assert "size unreadable - kept) | broken_thumb.jpg" in run.stdout
    assert src.is_file()
