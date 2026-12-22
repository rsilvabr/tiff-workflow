"""Audit round 63a, the small repairs beside copy-exif's table: R2 (a damaged strip on a later page), R3
(tools/move_old_backups.py), R4 (a folder name that ends in a dot or a space), the unreadable input folder, a
History entry that was not written, a TMP that is too long, R1 (an edit that keeps size and date).

Fixtures in folders with Japanese, `[ ]` and `%`; every refusal checks that nothing changed on disk."""

import hashlib
import os
import re
import shutil
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import exifgen  # noqa: E402
import tiffgen  # noqa: E402
from backends import COMPRESS, COPY_EXIF, LANES, run_backend  # noqa: E402
from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402

need_tools = pytest.mark.skipif(shutil.which("magick") is None or shutil.which("exiftool") is None,
                                reason="magick or exiftool missing")
FOLDER = "190815_伊豆沼 [FINAL] 50%"
#: another installation's folder runs instead (the proof that a test fails on an older version)
INSTALL = os.environ.get("TW_INSTALL_UNDER_TEST")


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def tree(folder):
    """{relative path: md5} of everything below `folder` but the logs."""
    return {str(p.relative_to(folder)): md5(p) for p in sorted(Path(folder).rglob("*"))
            if p.is_file() and "Logs" not in p.parts}


def run(script, args, cwd, env=None):
    script = os.path.join(INSTALL, "tiff_workflow", script) if INSTALL else script
    r = run_backend(LANES[1], script, args, cwd, env=env)
    return r.returncode, r.stdout


# --- R2: a damaged Deflate strip on a later page --------------------------------------------------------

def damaged_preview(path, comp0, damaged=True):
    """Page 0 uncompressed (1) or LZW (5), page 1 a Deflate preview with one flipped bit that ImageMagick does
    not notice: it decodes wrong samples with exit 0 (the repo check's c05)."""
    rng = np.random.default_rng(5)
    ramp = np.add.outer(np.arange(120), np.arange(160)) % 256
    big = np.stack([ramp, ramp[::-1], (ramp * 3) % 256])
    small = np.stack([ramp[:75, :100] // 2, ramp[:75, :100], (ramp[:75, :100] * 5 + rng.integers(0, 9, (75, 100))) % 256])
    tiffgen.write(str(path), tiffgen.page(big, 2, rows=50, compression=comp0, lzw="libtiff"),
                  tiffgen.page(small, 2, rows=75, deflate=True, tags=[(254, 4, [1])]))
    if not damaged:
        return path
    pg = tiffraw.read_structure(str(path)).pages[1]
    at, n = (int(tiffraw.numbers(pg.tags[c], "<")[0]) for c in (273, 279))
    good = path.read_bytes()
    trial = path.parent / "trial.tif"
    for delta in range(20, n - 8, 7):
        bad = bytearray(good)
        bad[at + delta] ^= 0x10
        trial.write_bytes(bytes(bad))
        if tw.magick_probe([str(trial) + "[1]", "null:"]).exit_code == 0:
            with pytest.raises(tiffraw.TiffDamaged):
                tiffraw.check_deflate(str(trial))
            os.replace(trial, path)
            return path
    raise AssertionError("no silent damage found")


@need_tools
@pytest.mark.parametrize("comp0", [1, 5], ids=["uncompressed", "LZW"])
@pytest.mark.parametrize("mode", [0, 1, 8, 9])
def test_r2_compress_refuses_a_damaged_later_page(tmp_path, comp0, mode):
    """v3.4.0: OK, wrong samples under a valid checksum; in mode 8 no other copy was left."""
    plain = damaged_preview(tmp_path / "x.tif", comp0)
    folder = tmp_path / FOLDER
    folder.mkdir()
    shutil.move(str(plain), str(folder / "a [1].tif"))
    before = tree(folder)
    rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", folder, "--no-safe-mode"], tmp_path)
    assert rc == 1 and re.search(r"ERROR \(source damaged: page 1: a strip .* - original untouched\) \| a \[1\]\.tif",
                                 out), out
    assert tree(folder) == before
    rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", folder, "--no-safe-mode", "--dry-run"], tmp_path)
    assert rc == 0 and "DRY (" in out, "a dry run does not inflate"


@need_tools
@pytest.mark.parametrize("to_folder", [False, True])
def test_r2_copy_exif_writes_no_zip_of_it(tmp_path, to_folder):
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = damaged_preview(tmp_path / "x.tif", 1).replace(folder / "a.tif")
    exifgen.jpeg(folder / "a.jpg", exif=[(34855, "S", 200)])
    before = f.read_bytes()
    out_dir = tmp_path / "out 伊豆沼"
    extra = ["--output-dir", out_dir] if to_folder else []
    rc, out = run(COPY_EXIF, ["--input-dir", folder, "--compress-zip", "--no-safe-mode", *extra], tmp_path)
    what = "original untouched" if to_folder else "EXIF copied, not compressed"
    assert rc == 1 and re.search(rf"ERROR \(source damaged: page 1: .* - {what}\) \| a\.tif", out), out
    assert sorted(p.name for p in folder.iterdir()) == ["a.jpg", "a.tif"]
    if to_folder:
        assert f.read_bytes() == before and list(out_dir.iterdir()) == []
    else:
        assert tiffraw.exif_directories(f).entries["ExifIFD", 34855].count == 1
        assert tiffraw.read_structure(str(f)).pages[0].tags[259].value[:1] == b"\1"


@need_tools
@pytest.mark.parametrize("comp0", [1, 5])
def test_r2_a_sound_later_page_is_compressed_as_before(tmp_path, comp0):
    folder = tmp_path / FOLDER
    folder.mkdir()
    damaged_preview(tmp_path / "x.tif", comp0, damaged=False).replace(folder / "a.tif")
    rc, out = run(COMPRESS, ["--mode", 8, "--input-dir", folder, "--no-safe-mode"], tmp_path)
    assert rc == 0 and "| a.tif" in out and "OK (" in out, out
    assert tiffraw.check_deflate(str(folder / "a.tif")).verified == [0, 1]


# --- R3: tools/move_old_backups.py ------------------------------------------------------------------------

sys.path.insert(0, str(Path(INSTALL or ROOT) / "tools"))
import move_old_backups as mop  # noqa: E402


class Library:
    """One backup in OLD_TIFFs whose photo is in its place, and its place on the backup drive."""

    def __init__(self, tmp_path):
        self.root = tmp_path / "G"
        cam = self.root / "2025" / FOLDER
        (cam / "OLD_TIFFs").mkdir(parents=True)
        self.backup = cam / "OLD_TIFFs" / "a [1].tif"
        self.backup.write_bytes(b"the original")
        (cam / "a [1].tif").write_bytes(b"the zip")
        self.dest = tmp_path / "H"
        self.there = self.dest / self.backup.relative_to(self.root)

    def put(self, data):
        self.there.parent.mkdir(parents=True, exist_ok=True)
        self.there.write_bytes(data)
        return self.there

    def move(self, capsys, *more):
        rc = mop.main(["--source", str(self.root), "--roots", "2024;2025", "--folder", "OLD_TIFFs",
                       "--dest", str(self.dest), *(more or ("--go",))])
        return rc, capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="NTFS rights")
def test_r3_a_place_that_cannot_be_looked_at_is_not_empty(tmp_path, capsys):
    """v3.4.0: `moved`, exit 0, ANOTHER photo on the backup replaced and the source deleted."""
    from backends import allow_read, deny_read
    lib = Library(tmp_path)
    there = lib.put(b"another photo")
    deny_read(there)
    try:
        assert not os.path.exists(there)
        rc, out = lib.move(capsys)
    finally:
        allow_read(there)
    assert rc == 1 and "FAILED: the place on the backup cannot be looked at -- source kept" in out, out
    assert there.read_bytes() == b"another photo" and lib.backup.read_bytes() == b"the original"
    assert [p.name for p in there.parent.iterdir()] == ["a [1].tif"]


def test_r3_a_file_that_appears_during_the_copy_is_not_replaced(tmp_path, capsys, monkeypatch):
    lib = Library(tmp_path)
    real = mop._sha256

    def saved_meanwhile(path):
        if str(path).endswith(".copying"):
            lib.put(b"another photo")
        return real(path)
    monkeypatch.setattr(mop, "_sha256", saved_meanwhile)
    rc, out = lib.move(capsys)
    assert rc == 1 and "FAILED: " in out and "source kept" in out, out
    assert lib.there.read_bytes() == b"another photo" and lib.backup.exists()
    assert [p.name for p in lib.there.parent.iterdir()] == ["a [1].tif"], "the .copying file went"


@pytest.mark.parametrize("state", ["nothing there", "a leftover .copying", "identical", "different", "read-only backup",
                                   "a folder of that name"])
def test_r3_the_neighbours(tmp_path, capsys, state):
    lib = Library(tmp_path)
    if state == "a leftover .copying":
        lib.put(b"x")
        lib.there.replace(str(lib.there) + ".copying")
    elif state in ("identical", "different"):
        lib.put(b"the original" if state == "identical" else b"another photo")
    elif state == "read-only backup":
        os.chmod(lib.backup, 0o444)
    elif state == "a folder of that name":
        lib.there.mkdir(parents=True)
    before = tree(tmp_path)
    rc, out = lib.move(capsys, "--dest", str(lib.dest))
    assert rc == 0 and "Dry run" in out and tree(tmp_path) == before
    rc, out = lib.move(capsys)
    if state in ("different", "a folder of that name"):
        assert rc == 1 and lib.backup.read_bytes() == b"the original", out
        assert ("SKIPPED: a DIFFERENT file" in out) == (state == "different"), out
        return
    assert rc == 0 and not lib.backup.exists() and lib.there.read_bytes() == b"the original", out
    assert [p.name for p in lib.there.parent.iterdir()] == ["a [1].tif"]
    assert tw.is_read_only(lib.there) is (state == "read-only backup")
    os.chmod(lib.there, 0o666)


def test_r3_a_source_that_is_not_there_is_an_error(tmp_path, capsys):
    """v3.4.0: "Found 0 file(s)", exit 0, for a drive that is not connected. A year without a folder is
    passed over, as before (every other test here names one)."""
    for source in (tmp_path / "gone 伊豆沼", tmp_path / "a file"):
        (tmp_path / "a file").write_bytes(b"x")
        for go in ([], ["--go"]):
            rc = mop.main(["--source", str(source), "--folder", "OLD_TIFFs", "--dest", str(tmp_path / "H"), *go])
            out = capsys.readouterr().out
            assert rc == 1 and f"ERROR: --source {source} is not a folder that is there" in out, out
