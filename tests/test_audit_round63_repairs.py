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
