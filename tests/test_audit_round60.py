"""Audit round 60 (3.4.0-dev27): the six minors of the whole-series review of rounds 41-59.

m1: copy-exif --compress-zip replaced a TIFF whose tags tiffraw cannot parse (a type of Exif 3, a tag given
twice) with its ZIP, "[tags not checked]", and a private tag nothing carries was lost; compress mode 8
refuses the same file. Now the EXIF is written and no ZIP: `OK+SKIP-ZIP (the tags cannot be read: ...)`.

m2: Diagnose decoded every LZW and PackBits 16-bit file in Python (round 59's page_fits with `decode`),
12 times slower than dev25, and after Ctrl+C the decode went on for 22 seconds. Diagnose writes nothing and
asks without the decode; the conversion asks it again with it. A decode stops at its next block when its
pool stops (the wizard's _stopping, the backends' tw.tasks_stopping), never with "it fits".

m3: the padded conversion carried a 16-bit TransferFunction (3 x 65,536 values) into the 8-bit file, which
libtiff then ignores; with a % in the path the same file was refused. Either way it is refused now, before
anything is written, and Diagnose calls it refused; a real photo with one is still "real 16-bit".

m4: thumbnails made a thumbnail of the temp sibling a killed run left beside a photo.

m6: os.replace appears where AGENTS.md says, and nowhere else.

(m5 is a fix of test_audit_round56's child process, which ran without PYTHONIOENCODING.)

The fixtures are tests/tiffgen.py's, in `190815_Film_伊豆沼_夏 [FINAL] 50%`, named `a [1] 50%off.tif`."""

import ast
import sys
import threading
import time
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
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
from test_audit_round53 import thumbnails  # noqa: E402
from test_audit_round55 import md5  # noqa: E402
from test_audit_round55b import padded, plain_screen, real, run_preset  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

__all__ = ["plain_screen"]          # a fixture

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"
PHOTO = "a [1] 50%off.tif"
RGB = 2
LZW, PACKBITS = 5, 32773
PRIVATE = list(range(1, 33))
TRANSFER = 301


def a_photo(tmp_path, *pages, name=PHOTO, folder=FOLDER):
    where = tmp_path / folder
    where.mkdir(parents=True, exist_ok=True)
    tiffgen.write(where / name, *pages)
    return where / name


def colour(**kw):
    a = np.random.default_rng(60).integers(0, 256, (3, 30, 40))
    return tiffgen.page(a, RGB, 8, **kw)


def private_of(path):
    with tifffile.TiffFile(str(path)) as t:
        tag = t.pages[0].tags.get(65000)
        return None if tag is None else list(tag.value)


# --- m1: copy-exif --compress-zip and tags nobody can parse ---------------------------------------

UNPARSED = {"a type of Exif 3": [(315, 129, b"abc\0")],          # 4 bytes: the value field
            "a tag given twice": [(65001, 3, [5]), (65001, 3, [6])]}


@need_tools
@pytest.mark.parametrize("odd", UNPARSED)
def test_copy_exif_writes_no_zip_of_a_file_whose_tags_cannot_be_read(tmp_path, odd):
    """dev26: `OK+ZIP [tags not checked: ...]`, exit 0, the TIFF replaced and its private tag 65000 gone.
    compress mode 8 refuses the same file: so does copy-exif now, after the EXIF."""
    f = a_photo(tmp_path, colour(tags=[*UNPARSED[odd], (65000, 1, PRIVATE)]))
    make_jpeg(f.with_suffix(".jpg"), tmp_path / "plain")
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.read_structure(str(f))
    rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", f.parent, "--compress-zip"], tmp_path)
    assert rc == 0, out
    assert "OK+SKIP-ZIP (the tags cannot be read: " in out and f"| {f.name}" in out, out
    assert "OK+ZIP" not in out and "tags not checked" not in out, out
    with tifffile.TiffFile(str(f)) as t:
        assert t.pages[0].compression == 1                      # no ZIP took its place
        assert t.pages[0].tags.get(271).value == "FUJIFILM"     # the EXIF is in
    assert private_of(f) == PRIVATE
    assert sorted(p.name for p in f.parent.iterdir()) == sorted([f.name, f.with_suffix(".jpg").name])


@need_tools
def test_compress_refuses_the_same_file(tmp_path):
    """The other path (a control: dev26 did the same)."""
    f = a_photo(tmp_path, colour(tags=[*UNPARSED["a type of Exif 3"], (65000, 1, PRIVATE)]))
    before = md5(f)
    rc, out = run_backend(LANES[0], COMPRESS, ["--input-dir", f.parent, "--mode", "8"], tmp_path)
    assert rc == 1 and "the tags cannot be read" in out, out
    assert md5(f) == before


@need_tools
def test_a_file_whose_tags_are_read_is_still_compressed(tmp_path):
    """The control: the same file with its Artist as ASCII. Its ZIP carries the private tag."""
    f = a_photo(tmp_path, colour(tags=[(315, 2, [b"an artist\0"]), (65000, 1, PRIVATE)]))
    make_jpeg(f.with_suffix(".jpg"), tmp_path / "plain")
    rc, out = run_backend(LANES[0], COPY_EXIF, ["--input-dir", f.parent, "--compress-zip"], tmp_path)
    assert rc == 0 and f"OK+ZIP | {f.name} <= " in out, out
    with tifffile.TiffFile(str(f)) as t:
        assert t.pages[0].compression == 8
    assert private_of(f) == PRIVATE


# --- m2: Diagnose decodes nothing, and a decode stops -----------------------------------------------

@pytest.fixture
def decodes(monkeypatch):
    """The decodes of a compressed strip in Python, counted."""
    seen = []
    real_length = tiffraw._decoded_length

    def counted(codec, *a, **k):
        seen.append(codec)
        return real_length(codec, *a, **k)
    monkeypatch.setattr(tiffraw, "_decoded_length", counted)
    return seen


@need_tools
@pytest.mark.parametrize("compression", [LZW, PACKBITS])
def test_diagnose_decodes_no_strip(tmp_path, decodes, compression):
    """dev26 decoded each strip of the file in Python, and ImageMagick then decoded it again."""
    f = a_photo(tmp_path, padded(compression=compression, lzw="libtiff"))
    (result,) = ct._diagnose_pool([f], 1)
    assert (result.status, result.detail) == ("padded", "padded 8-bit")
    assert decodes == []


@need_tools
def test_the_conversion_still_decodes_before_it_writes(tmp_path, decodes):
    """Where the original does not outlive the run, the strips are decoded (round 59), and the file is
    converted."""
    f = a_photo(tmp_path, padded(compression=LZW, lzw="libtiff"))
    layout, refusal = ct._prove_padded(f)
    assert refusal is None and layout
    assert decodes and set(decodes) == {"lzw"}


def big_packbits(tmp_path, size=5 << 20):
    """A file of `size` bytes of PackBits literals (128 bytes each): five blocks of a strip's."""
    block = np.random.default_rng(1).integers(0, 256, (size // 129, 129), dtype=np.uint8)
    block[:, 0] = 127
    p = tmp_path / "strip.bin"
    p.write_bytes(block.tobytes())
    return p, block.size


def test_a_decode_stops_between_two_blocks(tmp_path):
    """dev26 had no stop there: a strip of 100 MiB went on to its end after Ctrl+C."""
    p, count = big_packbits(tmp_path)
    asked = []

    def stop():
        asked.append(1)
        return len(asked) >= 2
    with open(p, "rb") as f:
        assert tiffraw._decoded_length("packbits", f, 0, count, 0) == (count // 129 * 128, "")
        with pytest.raises(tiffraw.TiffStopped):
            tiffraw._decoded_length("packbits", f, 0, count, 0, stop)
    assert len(asked) == 2


@pytest.mark.parametrize("compression", [LZW, PACKBITS])
def test_a_stop_is_never_it_fits(tmp_path, compression):
    """page_fits and written_wrong raise TiffStopped: no answer. (fit() took any TiffRawError for "nothing
    can be told", a stop too.)"""
    f = a_photo(tmp_path, padded(compression=compression, lzw="libtiff"))
    assert tiffraw.page_fits(str(f)) == []
    with pytest.raises(tiffraw.TiffStopped):
        tiffraw.page_fits(str(f), stop=lambda: True)
    with pytest.raises(tiffraw.TiffStopped):
        tw.written_wrong(str(f), stop=lambda: True)
    assert tw.written_wrong(str(f), decode=False) == ""


def test_a_stopped_pool_stops_the_check_of_the_wizard(tmp_path):
    """Ctrl+C in Diagnose's or the conversion's pool (_stopping): the conversion's own question gives no
    answer instead of decoding to the end -- and refuses."""
    f = a_photo(tmp_path, padded(compression=LZW, lzw="libtiff"))
    layout = ct._tiff_sample_layout(f)
    stop = threading.Event()
    stop.set()
    ct._pool_local.stop = stop
    try:
        why = ct._unproven_page(f, layout)
    finally:
        del ct._pool_local.stop
    assert why.startswith(ct._PAGES_UNREAD) and "stopped" in why, why
    assert ct._unproven_page(f, layout) == ""


def test_the_backends_pool_sets_the_stop_when_it_is_left(tmp_path):
    """run_tasks left before its end (Ctrl+C, or the caller leaving its loop): the worker in flight sees
    tw.tasks_stopping and stops, and the next pool starts clear."""
    saw, started = [], threading.Event()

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
    start = time.monotonic()
    gen.close()
    assert saw == [True] and time.monotonic() - start < 10
    assert [t for t, _r in tw.run_tasks(["a", "b"], lambda t: t, 2)] and not tw.tasks_stopping()


def test_delete_old_tiffs_stops_its_pairs_when_it_is_stopped(tmp_path, monkeypatch):
    """Its comparison ran in an executor's `with`, which waits for EVERY pair after Ctrl+C (or a pair that
    raised), each decoded to its end -- 45 s for 5 real LZW backups after a Ctrl+C at 3 s. It runs in
    _run_pool now: the pairs not started are cancelled and the one in flight is told (_stopping)."""
    saw, started = [], threading.Event()

    def check(item):
        if item[0] == "boom":
            started.wait(10)
            raise RuntimeError("boom")
        started.set()
        end = time.monotonic() + 30
        while not ct._stopping() and time.monotonic() < end:
            time.sleep(0.01)
        saw.append(ct._stopping())
        return None, ()
    monkeypatch.setattr(ct, "_purge_check", check)
    monkeypatch.setattr(ct, "_purge_decode_note", lambda items: "")
    monkeypatch.setattr(ct, "_memory_capped_pool_workers", lambda n, *a: n)
    cfg = SimpleNamespace(config=ct.ToolConfig(last_workers=2, default_workers=2))
    start = time.monotonic()
    with pytest.raises(RuntimeError):
        ct._purge_verify([("slow", "a", 1), ("boom", "b", 1)], cfg)
    while not saw and time.monotonic() - start < 40:     # the pair in flight is not waited for: it is told
        time.sleep(0.01)
    assert time.monotonic() - start < 10 and saw == [True]


def test_delete_old_tiffs_keeps_the_order_of_the_pairs(tmp_path, monkeypatch):
    """Whatever order the pairs end in, the lists are in the order of the pairs."""
    def check(item):
        time.sleep(0.05 * (5 - item[2]))        # the last pair ends first
        return (item[0], item[1], f"reason {item[2]}"), (item[2],)
    monkeypatch.setattr(ct, "_purge_check", check)
    monkeypatch.setattr(ct, "_purge_decode_note", lambda items: "")
    monkeypatch.setattr(ct, "_memory_capped_pool_workers", lambda n, *a: n)
    cfg = SimpleNamespace(config=ct.ToolConfig(last_workers=4, default_workers=4))
    items = [(f"old{i}.tif", f"new{i}.tif", i) for i in range(5)]
    orphans, mismatches, checked_as = ct._purge_verify(items, cfg)
    assert orphans == [] and [m[2] for m in mismatches] == [f"reason {i}" for i in range(5)]
    assert checked_as == {(f"old{i}.tif", f"new{i}.tif"): (i,) for i in range(5)}


# --- m3: a tag whose size follows the depth ---------------------------------------------------------

def with_transfer(make=padded, **kw):
    curve = [v for _ in range(3) for v in range(65536)]
    return make(tags=[(TRANSFER, 3, curve)], **kw)


@need_tools
@pytest.mark.parametrize("folder", [FOLDER, "190815_Film_伊豆沼_夏 [FINAL]"], ids=["%", "no %"])
def test_a_padded_file_with_a_transfer_function_is_refused(tmp_path, monkeypatch, capsys, folder):
    """dev26: without % the conversion wrote an 8-bit file with 196,608 TransferFunction values, which
    libtiff ignores; with % (the MIE route) it said FAILED: metadata not carried. Both refuse it now, before
    anything is written; Diagnose calls it refused and a preset converts nothing."""
    name = PHOTO if "%" in folder else "a [1] off.tif"
    f = a_photo(tmp_path, with_transfer(), name=name, folder=folder)
    before = md5(f)
    why = "its TransferFunction cannot be carried to 8 bits"
    (result,) = ct._diagnose_pool([f], 1)
    assert (result.status, result.detail) == ("refused", f"padded, but not converted: {why}")
    assert ct._prove_padded(f) == ([], ("depth_sized_tag", why))
    assert ct._padded_outcome("depth_sized_tag", why, "the original preserved") == (
        f"    SKIPPED: {why} -- the original preserved, nothing written", "yellow")
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and md5(f) == before and not (f.parent / "OLD_PADDED").exists(), out
    assert why in out, out


@need_tools
def test_a_real_photo_with_a_transfer_function_is_real(tmp_path):
    """The tag is asked of a file proven padded alone: a real photo is "real 16-bit", as before."""
    f = a_photo(tmp_path, with_transfer(real))
    (result,) = ct._diagnose_pool([f], 1)
    assert (result.status, result.detail) == ("real", "real 16-bit")


def test_every_tag_whose_size_follows_the_depth_is_asked(tmp_path):
    """Of a 16-bit page alone: an 8-bit page's table is the copy's as it is."""
    for code, name in ct._DEPTH_SIZED_TAGS.items():
        f = a_photo(tmp_path, padded(tags=[(code, 3, [0] * 3)]), name=f"{code}.tif")
        assert ct._depth_sized_tag(f) == f"its {name} cannot be carried to 8 bits"
        g = a_photo(tmp_path, padded(), padded(tags=[(code, 3, [0] * 3)]), name=f"{code} 2.tif")
        assert ct._depth_sized_tag(g) == f"page 1: its {name} cannot be carried to 8 bits"
    eight_bit = a_photo(tmp_path, colour(tags=[(TRANSFER, 3, list(range(256)) * 3)]), name="8.tif")
    assert ct._depth_sized_tag(eight_bit) == ""
    assert ct._depth_sized_tag(a_photo(tmp_path, padded(), name="none.tif")) == ""


# --- m4: thumbnails and a killed run's temp file ----------------------------------------------------

@need_tools
def test_no_thumbnail_is_made_of_a_temp_file(tmp_path, monkeypatch, capsys):
    """dev26: `OK | a [1] 50%off.tif.<id>.tif -> a [1] 50%off.tif.<id>_thumb.jpg`. A photo with a date in front
    of its name has the staged shape with digits only, and is a photo (Diagnose's rule)."""
    f = a_photo(tmp_path, colour())
    dated = a_photo(tmp_path, colour(), name="20190815_201908151430_scan.tif")
    temp = Path(tw.new_temp_sibling_path(str(f), tw.new_run_id()))
    tiffgen.write(temp, colour())
    rc, out = thumbnails(f.parent, monkeypatch, capsys)
    assert rc == 0, out
    made = sorted(p.name for p in f.parent.iterdir() if p.suffix.lower() == ".jpg")
    assert made == sorted([f"{f.stem}_thumb.jpg", f"{dated.stem}_thumb.jpg"]), out
    assert "temporary files of an interrupted run" in out, out


# --- m6: os.replace -----------------------------------------------------------------------------------

def replace_calls(path):
    """{the function: how many os.replace calls} in a source file."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    found = {}
    for fn in ast.walk(tree):
        if isinstance(fn, ast.FunctionDef):
            for node in ast.walk(fn):
                f = getattr(node, "func", None)
                if (isinstance(node, ast.Call) and isinstance(f, ast.Attribute) and f.attr == "replace"
                        and isinstance(f.value, ast.Name) and f.value.id == "os"):
                    found[fn.name] = found.get(fn.name, 0) + 1
    return found


def test_os_replace_is_where_agents_md_says():
    """AGENTS.md: move_file_replacing in the backends, three renames of the padded landing, one in
    tools/move_old_backups.py. A new one is a decision, written there first."""
    found = {}
    for path in [*sorted((ROOT / "tiff_workflow").glob("*.py")), *sorted((ROOT / "tools").glob("*.py")),
                 ROOT / "convert_tiff.py"]:
        for fn, n in replace_calls(path).items():
            found[f"{path.name}:{fn}"] = found.get(f"{path.name}:{fn}", 0) + n
    assert found == {"common.py:move_file_replacing": 1, "wizard.py:_land_padded_conversion": 3,
                     "move_old_backups.py:main": 1}, found
    text = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
    assert "the only place `os.replace` appears" not in text
    assert "`os.replace` appears in four more places" in text
