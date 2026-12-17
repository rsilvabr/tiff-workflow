"""Audit round 61 (3.4.0-dev28): the minors of round 60's check.

m3: tw.tasks_stopping stayed set once a pool of run_tasks was left early, and only a later POOL cleared it:
a later serial run in the same process (one worker, or one file) had every decode say "stopped". It is
cleared once the pool has shut down.

m4: compress and copy-exif left out a photo with a date in front of its name
(`20190815_201908151430_scan.tif`: the staged shape with digits only), as a killed run's temp file;
compress called it one, copy-exif said nothing. Both now ask tw.is_leftover_name, as thumbnails and
Diagnose do. A real temp sibling is still left out.

m1 (docs): the filter of docs/known_issues.md for the 16-bit tables the padded conversion carried into an 8-bit
file finds a GrayResponseCurve and a table on a later page too, in cmd and in PowerShell.

The fixtures are tests/tiffgen.py's, in `190815_Film_伊豆沼_夏 [FINAL] 50%`."""

import re
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from backends import COMPRESS, COPY_EXIF, LANES  # noqa: E402
from test_audit_round34 import make_jpeg  # noqa: E402
from test_audit_round34 import run as run_backend  # noqa: E402
from test_audit_round45 import need_tools  # noqa: E402
from test_audit_round55 import md5  # noqa: E402
from test_audit_round60 import a_photo, colour  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402

DATED = "20190815_201908151430_scan.tif"


# --- m3: the stop of run_tasks ends with its pool ---------------------------------------------------

def test_the_stop_is_cleared_once_the_pool_has_shut_down():
    """dev27: True after gen.close(), until the next POOL; a serial run in between saw it."""
    started = threading.Event()
    saw = []

    def worker(t):
        if t == "slow":
            started.set()
            end = time.monotonic() + 30
            while not tw.tasks_stopping() and time.monotonic() < end:
                time.sleep(0.01)
            saw.append(tw.tasks_stopping())
        return t
    gen = tw.run_tasks(["fast", "slow"], worker, 2)
    assert next(gen)[0] == "fast"
    while not started.wait(0.01):
        pass
    gen.close()
    assert saw == [True]                       # the worker in flight saw the stop
    assert not tw.tasks_stopping()             # and nothing after the pool does
    serial = [tw.tasks_stopping() for _t, _r in tw.run_tasks(["one"], lambda t: t, 1)]
    assert serial == [False]


def test_the_stop_is_cleared_after_a_worker_error_too():
    """The caller leaving its loop on an error of its own (not Ctrl+C) is the same exit."""
    def worker(t):
        time.sleep(0.05 if t == "b" else 0)
        return t
    try:
        for _t, _r in tw.run_tasks(["a", "b", "c"], worker, 2):
            raise RuntimeError("the caller's own error")
    except RuntimeError:
        pass
    assert not tw.tasks_stopping()


def test_a_serial_run_after_a_stopped_pool_decodes(tmp_path):
    """The checker's repro (c5): written_wrong with decode, on one LZW file, after a pool was left early.
    dev27 raised tiffraw.TiffStopped ("the pages cannot be read ... stopped")."""
    f = a_photo(tmp_path, colour(compression=5, lzw="libtiff"))
    gen = tw.run_tasks(["a", "b"], lambda t: time.sleep(0.2) or t, 2)
    next(gen)
    gen.close()
    assert tw.written_wrong(str(f), decode=True) == ""


# --- m4: a photo with a date in front of its name ----------------------------------------------------

def _dated_folder(tmp_path):
    """A photo, a photo with a date in front of its name, and a temp sibling of the first, as a killed run
    leaves it (fresh: no sweep removes it)."""
    f = a_photo(tmp_path, colour())
    dated = a_photo(tmp_path, colour(), name=DATED)
    temp = Path(tw.new_temp_sibling_path(str(f), tw.new_run_id()))
    temp.write_bytes(f.read_bytes())
    return f, dated, temp


def _compression(path):
    with tifffile.TiffFile(str(path)) as t:
        return t.pages[0].compression


def test_the_name_rule():
    assert not tw.is_leftover_name(DATED)
    assert not tw.is_leftover_name("x.20190815_201908151430.tif")
    assert tw.is_leftover_name("x.1a2b3c4d_0123456789ab.tif")
    assert tw.is_leftover_name("1a2b3c4d_0123456789ab_x.tif")


@need_tools
def test_compress_compresses_a_photo_with_a_date_in_its_name(tmp_path):
    """dev27: `WARN Skipped 1 staged/temp file(s)` for the dated photo, left uncompressed."""
    f, dated, temp = _dated_folder(tmp_path)
    temp_md5 = md5(temp)
    rc, out = run_backend(LANES[0], COMPRESS, ["--input-dir", f.parent, "--mode", "8"], tmp_path)
    assert rc == 0, out
    assert _compression(f) == 8 and _compression(dated) == 8, out
    assert md5(temp) == temp_md5, out                     # the temp sibling: still no photo
    assert "Skipped 1 staged/temp file(s)" in out, out


@need_tools
def test_copy_exif_takes_a_photo_with_a_date_in_its_name(tmp_path):
    """dev27: the dated photo was never listed (no line named it), no EXIF, no ZIP."""
    f, dated, temp = _dated_folder(tmp_path)
    for tif in (f, dated):
        make_jpeg(tif.with_suffix(".jpg"), tmp_path / "plain")
    temp_md5 = md5(temp)
    rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", f.parent, "--compress-zip"], tmp_path)
    assert rc == 0, out
    assert f"OK+ZIP | {dated.name} <= " in out and f"OK+ZIP | {f.name} <= " in out, out
    for tif in (f, dated):
        with tifffile.TiffFile(str(tif)) as t:
            assert t.pages[0].compression == 8
            assert t.pages[0].tags.get(271).value == "FUJIFILM"
    assert md5(temp) == temp_md5, out


# --- m1: the filter of docs/known_issues.md for the depth-sized tags --------------------------------

def _known_issues_lines():
    """The two exiftool lines of the TransferFunction entry: cmd's and PowerShell's."""
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    entry = text[text.index("### The padded conversion wrote a 16-bit TransferFunction"):]
    entry = entry[:entry.index("\n### ")]
    return re.findall(r"^exiftool .*$", entry, re.M)


def _arguments(line, quote):
    """The line's arguments, split as the shell whose quote is `quote` splits them (no `''` in these lines)."""
    parts = re.findall(r"%s([^%s]*)%s|(\S+)" % (quote, quote, quote), line)
    return [a or b for a, b in parts][1:]


def _tables(tmp_path):
    """The files 3.4.0-dev26 wrote, and files that are right. Written with tests/tiffgen.py: a 16-bit table's
    count is 2 ^ 16 per channel, an 8-bit one's 2 ^ 8."""
    where = tmp_path / "190815_Film_伊豆沼_夏 [FINAL] 50%"
    where.mkdir()
    rng = np.random.default_rng(61)

    def rgb(bits, tf=None):
        top = 2 ** bits
        return tiffgen.page(rng.integers(0, top, (3, 6, 8)), 2, bits,
                            tags=[] if tf is None else [(301, 3, [v % top for v in range(3 * 2 ** tf)])])

    def gray(bits, grc):
        return tiffgen.page(rng.integers(0, 2 ** bits, (1, 6, 8)), 1, bits,
                            tags=[(291, 3, [v % 65536 for v in range(2 ** grc)])])
    files = {"tf8 page0.tif": [rgb(8, 16)], "tf8 page1.tif": [rgb(8), rgb(8, 16)], "grc8.tif": [gray(8, 16)],
             "tf16 real.tif": [rgb(16, 16)], "tf16 page1 real.tif": [rgb(16), rgb(16, 16)],
             "grc16 real.tif": [gray(16, 16)], "tf8 own size.tif": [rgb(8, 8)],
             "tf8 page1 own size.tif": [rgb(8), rgb(8, 8)], "grc8 own size.tif": [gray(8, 8)],
             "plain8.tif": [rgb(8)]}
    for name, pages in files.items():
        tiffgen.write(where / name, *pages)
    return where


@need_tools
def test_the_known_issues_filter_lists_the_files_that_carry_a_16_bit_table(tmp_path):
    """dev27's filter (page 0's TransferFunction alone) listed neither `grc8.tif` nor `tf8 page1.tif`, and it had
    no PowerShell form: pasted there, with its double quotes, it lists nothing."""
    lines = _known_issues_lines()
    assert len(lines) == 2, lines
    cmd, pwsh = _arguments(lines[0], '"'), _arguments(lines[1], "'")
    assert cmd == [a.strip('"') for a in pwsh] and cmd[-1] == "D:\\Photos", (cmd, pwsh)
    args = cmd[:-1]
    assert args[args.index("-p") + 1] == "$Directory/$FileName"
    args[args.index("-p") + 1] = "$FileName"
    where = _tables(tmp_path)
    data = "\n".join(["-charset", "filename=utf8", *args, str(where)]) + "\n"
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"), capture_output=True, timeout=120)
    listed = sorted(n for n in r.stdout.decode("utf-8").splitlines() if n)
    assert listed == ["grc8.tif", "tf8 page0.tif", "tf8 page1.tif"], (data, r.stderr)
