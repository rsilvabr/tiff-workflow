"""Audit round 56 (3.4.0-dev23): the padded conversion proves every page of the file it is about to
replace, writes next to the photo, and has two witnesses.

First the leftovers of round 55b (m1 to m5): what a made-up file can cost Diagnose and how fast it
stops, the sizes of uncompressed strips libtiff forgives, and a page whose header does not fit its
samples, which nobody judges.

The fixtures are round 55b's: written by tests/tiffgen.py from known numbers, in
`190815_Film_伊豆沼_夏 [FINAL] 50%`, named `a [1] 50%off.tif`, the file that name matches as a pattern
next to it. What a file holds is read back with tiffgen or tifffile, never with ImageMagick."""

import os
import shutil
import signal
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from test_audit_round45 import need_tools  # noqa: E402
from test_audit_round55 import ALPHA, CMYK, WHITE, X, md5  # noqa: E402
from test_audit_round55b import (BLACK, FOLDER, H, NAME, PREDICTED, RGB, STORED, TWIN, W,  # noqa: E402
                                 cfg, channels_of, eight, field, infrared, padded, page, photo,
                                 plain_screen, preview, real, run_preset, scan, strip, verdict)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

pytestmark = need_tools
__all__ = ["plain_screen"]          # the autouse fixture


def changed(path, *changes):
    """Apply each `changes(bytearray)` to the file."""
    b = bytearray(path.read_bytes())
    for change in changes:
        change(b)
    path.write_bytes(b)
    return path


# --- m1: what a made-up file costs ------------------------------------------------------------------

def shared(path, pages, tags, table):
    """`pages` directories that all point at one `table`, at offset 8."""
    at = 8 + len(table)
    size = 2 + 12 * len(tags) + 4
    out = bytearray(struct.pack("<2sHI", b"II", 42, at) + table)
    body = struct.pack("<H", len(tags)) + b"".join(struct.pack("<HHII", *t) for t in sorted(tags))
    for i in range(pages):
        out += body + struct.pack("<I", at + size * (i + 1) if i < pages - 1 else 0)
    path.write_bytes(out)
    return path


GRAY_PAGE = [(256, 3, 1, 100), (258, 3, 1, 16), (259, 3, 1, 1), (262, 3, 1, 1), (277, 3, 1, 1)]
SHARED = {
    # since round 59 the entries past the page's one strip repeat it, and are nothing: unread for the
    # tables the pages share (it was unfit, "100000 strips for 1")
    "a table for 1 strip": ([(257, 3, 1, 100), (273, 3, 100_000, 8), (279, 3, 100_000, 8)], "unread"),
    "a table as long as the page needs": (
        [(257, 4, 1, 50_000), (278, 3, 1, 1), (273, 3, 50_000, 8), (279, 3, 50_000, 8)], "unread"),
    "a list of 50,000 depths": ([(257, 3, 1, 100), (258, 3, 50_000, 8), (273, 3, 1, 8),
                                 (279, 3, 1, 8)], "unread"),
}


@pytest.mark.parametrize("case", SHARED)
def test_pages_that_share_a_table_cost_nothing(tmp_path, case):
    """dev22 read the shared table once for each page: this 0.7 MB for minutes."""
    own, want = SHARED[case]
    codes = {t[0] for t in own}
    f = shared(tmp_path / "a [1] 夏.tif", 5000, [t for t in GRAY_PAGE if t[0] not in codes] + own,
               b"\x10\0" * 100_000)
    out = []
    worker = threading.Thread(target=lambda: out.append(scan(f)), daemon=True)
    worker.start()
    worker.join(20)
    assert out, "not done after 20 seconds"
    assert set(out[0][10:]) == {want}


def test_directories_that_share_their_bytes_are_refused(tmp_path):
    """Directories of 4,000 entries that start 4 bytes apart: 48 KB read for each."""
    n, count = 300, 4000
    out = bytearray(struct.pack("<2sHI", b"II", 42, 8))
    size = 2 + 12 * count
    out += b"\0" * (4 * n + size + 4)
    for i in range(n):
        struct.pack_into("<H", out, 8 + 4 * i, count)
    for i in range(n):
        at = 8 + 4 * i + size
        struct.pack_into("<I", out, at, 8 + 4 * (i + 1) if i < n - 1 else 0)
    f = tmp_path / "x.tif"
    f.write_bytes(out)
    with pytest.raises(tw.tiffraw.TiffRawError, match="share their bytes"):
        tw.tiffraw.sample_scan(str(f))


@pytest.mark.parametrize("how", ["uncompressed", "deflate"])
def test_ctrl_c_stops_the_reading_of_a_file(tmp_path, monkeypatch, how):
    """dev22 saw Ctrl+C when the file was done, and the program ended when every running one was."""
    f = photo(tmp_path, padded(h=400, w=400, rows=400, **STORED[how]))
    reading, blocks = threading.Event(), []
    inner = {"uncompressed": "_stored", "deflate": "_inflated"}[how]
    stream = getattr(tw.tiffraw, inner)

    def slow(*a):
        for data in stream(*a):
            blocks.append(len(data))
            reading.set()
            time.sleep(0.2)
            yield data
    monkeypatch.setattr(tw.tiffraw, inner, slow)

    def ctrl_c(*a, **k):
        assert reading.wait(10)
        raise KeyboardInterrupt
    monkeypatch.setattr(ct.concurrent.futures, "wait", ctrl_c)
    before = set(threading.enumerate())
    with pytest.raises(KeyboardInterrupt):
        ct._diagnose_pool([f], 1)
    for t in set(threading.enumerate()) - before:
        t.join(5)
        assert not t.is_alive()
    assert len(blocks) <= 3, "it was read on after Ctrl+C"
    monkeypatch.setattr(tw.tiffraw, inner, stream)
    assert ct._file_verdict(f, None)[0] == "padded", "the stop is the pool's, not the next read's"


# --- m2: the sizes libtiff forgives --------------------------------------------------------------------

def counts(number, i=0):
    """Write `number(the size in the table)` as the size of strip `i`."""
    def change(b):
        at = strip(b, 279, i)
        struct.pack_into("<I", b, at, number(struct.unpack_from("<I", b, at)[0]))
    return change


def write_tails(path, p, tail, end="<"):
    """`p` with `tail` bytes after the rows of each strip, counted in its size (what a writer that
    rounds its strips up gives)."""
    stored = tiffgen._stored
    tiffgen._stored = lambda *a: stored(*a) + bytes(i % 251 for i in range(tail))
    try:
        tiffgen.write(path, p, end=end)
    finally:
        tiffgen._stored = stored


@pytest.mark.parametrize("tail", [1, 2, 4, 200])
@pytest.mark.parametrize("rows", [7, 100])
def test_a_strip_a_little_longer_than_its_rows_is_read(tmp_path, tail, rows):
    """dev22: `ERROR: damaged`, also for a real photo, and the preset ended with exit code 1."""
    f = photo(tmp_path, padded(rows=rows))
    for planar in (1, 2):
        for end in "<>":
            for make, want in ((padded, "padded"), (real, "real")):
                write_tails(f, make(rows=rows, planar=planar), tail, end)
                assert verdict(f)[0] == want, (planar, end)


ONE_STRIP = {"0": lambda n: 0, "too small": lambda n: n - 2, "past the end": lambda n: n + 10**6}


@pytest.mark.parametrize("case", ONE_STRIP)
def test_the_one_strip_of_a_page_has_the_size_of_its_rows(tmp_path, case):
    """libtiff computes it where the table cannot be right."""
    for make, want in ((padded, "padded"), (real, "real")):
        f = changed(photo(tmp_path, make(rows=100)), counts(ONE_STRIP[case]))
        assert verdict(f)[0] == want


def test_the_one_strip_of_a_page_without_a_table_of_sizes(tmp_path):
    def no_sizes(b):
        struct.pack_into("<H", b, field(b, 279)[0] - 8, 65001)
        # the entries stay in order for libtiff: 65001 is a tag nobody knows
    f = changed(photo(tmp_path, padded(rows=100)), no_sizes)
    assert scan(f) == ["padded"]


def test_a_few_bytes_more_are_a_rounding_whatever_they_fit(tmp_path):
    """A page 5 pixels wide: 30 bytes more are exactly one more row. dev22 converted such a file."""
    f = photo(tmp_path, padded(w=5, h=11, rows=2))
    for tail in (30, 20, 60):
        write_tails(f, padded(w=5, h=11, rows=2), tail)
        assert scan(f) == ["padded"], tail


NOT_FORGIVEN = {
    "its data is cut off": (dict(rows=100), lambda b: struct.pack_into("<I", b, strip(b, 273, 0),
                                                                          len(b) - 50),
                            "a strip lies outside the file"),
    "several strips, one of size 0": (dict(rows=7), counts(lambda n: 0), "a strip has 0 bytes"),
    "several strips, one too small": (dict(rows=7), counts(lambda n: n - 2, 1), "a strip has"),
    "several strips, one past the end": (dict(rows=7), counts(lambda n: n + 10**6, 1),
                                         "a strip lies outside the file"),
    "Deflate of another size": (dict(rows=100, compression=8), counts(lambda n: 0), "has no end"),
}


@pytest.mark.parametrize("case", NOT_FORGIVEN)
def test_what_libtiff_does_not_forgive_stays_an_error(tmp_path, case):
    """Controls: dev22 says the same."""
    how, change, why = NOT_FORGIVEN[case]
    status, detail = verdict(changed(photo(tmp_path, padded(**how)), change))
    assert status == "error" and why in detail, (status, detail)


# --- m4: a header that does not fit the samples ----------------------------------------------------------

def without(code):
    """A tag the page does not have: its entry gets a code nobody knows."""
    def change(b):
        at = field(b, code)[0] - 8
        struct.pack_into("<H", b, at, 65000 + code)
    return change


def value(code, number):
    def change(b):
        struct.pack_into("<I", b, field(b, code)[0], number)
    return change


def one_red_channel():
    """Planar RGB, the red padded, the others real: who reads one sample sees the red."""
    return page(np.concatenate([eight(1) * 257, real()["planes"][1:]]), RGB, planar=2)


UNFIT = {
    "no SamplesPerPixel, the red padded": (one_red_channel(), without(277)),
    "no SamplesPerPixel, LZW": (dict(one_red_channel(), compression=5), without(277)),
    "no SamplesPerPixel, predictor": (dict(one_red_channel(), **{"compression": 8, "predictor": 2}),
                                      without(277)),
    "SamplesPerPixel 1 for RGB": (one_red_channel(), value(277, 1)),
    "one depth, RGB, no SamplesPerPixel": (
        dict(one_red_channel(), tags=[(258, 3, [16])]), without(277)),
    "more strips than it needs": (padded(rows=7), value(257, 8)),
    "a strip as long as two": (padded(BLACK, rows=100, h=40), value(257, 20)),
    "a strip with one more row": (padded(BLACK, rows=100, h=41, w=256), value(257, 40)),
    "a strip with another channel": (padded(BLACK, X, rows=100, h=40), lambda b: (
        value(277, 1)(b), struct.pack_into("<I", b, field(b, 258)[0] - 4, 1))),
    "two channels of three, 41 rows": (padded(BLACK, X, X, rows=100, h=41), lambda b: (
        value(277, 2)(b), struct.pack_into("<IHH", b, field(b, 258)[0] - 4, 2, 16, 16))),
}


@pytest.mark.parametrize("case", UNFIT)
def test_a_page_that_does_not_fit_its_samples_is_not_judged(tmp_path, case, monkeypatch, capsys):
    """dev22 gave it to ImageMagick, which goes by the same header: `PADDED`, with two real channels
    in the file. Nothing is asked of ImageMagick, nothing is offered."""
    p, change = UNFIT[case]
    f = changed(photo(tmp_path, p), change)
    monkeypatch.setattr(ct, "_page_is_padded", lambda *a: pytest.fail("ImageMagick was asked"))
    assert scan(f) == ["unfit"]
    status, detail = verdict(f)
    assert status == "refused" and detail.startswith(
        "not judged: page 0 does not fit its samples: "), detail
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "Padded 8-bit: 0" in out and f"{f} -- not judged: page 0" in out, out


def test_a_gray_page_without_samples_per_pixel_fits(tmp_path):
    """Control: TIFF 6.0 asks a gray image for no SamplesPerPixel, and one depth says one sample."""
    for make, want in ((padded, "padded"), (real, "real")):
        for how in ("uncompressed", "lzw"):
            f = changed(photo(tmp_path, make(BLACK, **STORED[how])), without(277))
            assert verdict(f)[0] == want


def test_an_unfit_page_next_to_a_real_one_is_named(tmp_path):
    f = photo(tmp_path, dict(one_red_channel(), tags=[(258, 3, [16, 16])]), infrared(real))
    assert scan(f) == ["unfit", "real"]
    status, detail = verdict(f)
    assert status == "real" and "page 0 not judged: page 0 does not fit its samples" in detail, detail


# --- m5: the two tests that were missing --------------------------------------------------------------------

@pytest.mark.parametrize("how", ["lzw", "predictor", "tiles"])
def test_a_page_imagemagick_cannot_read_is_an_error(tmp_path, monkeypatch, how, capsys):
    """It said "real" when the line that raises here was taken out, and no test saw it."""
    f = photo(tmp_path, padded(**STORED[how]))
    monkeypatch.setattr(ct, "_page_is_padded", lambda *a: None)
    assert verdict(f) == ("error", "ERROR: ImageMagick could not read page 0")
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys)
    assert rc == 1 and "Errors: 1" in out, out


@pytest.mark.parametrize("version", [None, 1, 3, "2"])
def test_a_cache_entry_of_another_format_is_checked_again(tmp_path, version):
    """The entry is whole but for its number: the missing `pages` of dev21's hid the check of it."""
    f = photo(tmp_path, real())
    key, size, mtime = ct._file_key(f)
    entry = {"v": version, "size": size, "mtime_ns": mtime, "status": "padded",
             "detail": "padded 8-bit", "pages": ["padded"]}
    assert ct._split_cached([f], {key: entry})[1] == [f]
    assert ct._split_cached([f], {key: dict(entry, v=2)})[1] == []


# =============================================================================================
# The conversion
# =============================================================================================

def convert(path, temp=None, workers=1):
    """The conversion of one file, or of several, landing included; by default next to the photos."""
    files = path if isinstance(path, list) else [path]
    return ct._compress_padded_files(files, temp, workers, cfg())


def there(folder):
    """The names of the files below a folder, but for the glob twin."""
    return sorted(str(p.relative_to(folder)) for p in folder.rglob("*") if p.is_file() and p.name != TWIN)


def held_in(path):
    """The samples of every page: tiffgen reads them, struct and zlib."""
    return [planes for planes, _tags in tiffgen.read(path)]


def holds(path, pages):
    """Every sample of `pages` (16-bit, padded, or 8-bit) is in the 8-bit file `path`."""
    got = held_in(path)
    return len(got) == len(pages) and all(
        np.array_equal(a, p["planes"] // 257 if p["bits"] == 16 else p["planes"])
        for a, p in zip(got, pages))


@pytest.fixture
def no_age(monkeypatch):
    """Every leftover is old enough for the sweep. Not for the one of %TEMP%, which the other tests
    running now share."""
    monkeypatch.setattr(tw, "LEFTOVER_MIN_AGE_S", -60)
    monkeypatch.setattr(tw, "report_temp_sweep", lambda *a, **k: None)


@pytest.fixture
def commands(monkeypatch):
    """Every command the wizard runs."""
    ran, run = [], ct._run_captured
    monkeypatch.setattr(ct, "_run_captured",
                        lambda cmd, *a, **k: ran.append([str(c) for c in cmd]) or run(cmd, *a, **k))
    return ran


def writes(ran):
    return [c for c in ran if "-compress" in c]


def written_as(command):
    """The path of the file a write command made."""
    return Path(command[-1].replace("%%", "%"))


# --- prove first (C2, F7) -----------------------------------------------------------------------------

def text(words):
    return [bytes([b]) for b in words + b"\0"]


def scan_pages(**how):
    """The three pages of a SilverFast scan: the photo, its preview, the infrared, with their tags."""
    photo_page, small, ir = padded(**how), preview(padded, **how), infrared(lambda c: padded(c, **how))
    photo_page["tags"] = [(35243, 2, text(b"batch 7"))]
    ir["tags"] = [*ir["tags"], (35244, 2, text(b"Kodak Gold 200"))]
    return [photo_page, small, ir]


def with_page(i, other):
    pages = scan_pages()
    pages[i] = dict(other, tags=pages[i]["tags"])
    return pages


def one_sample(p, channel=0, by=1):
    """`p` with its last sample but one, in one channel, off by one."""
    planes = p["planes"].copy()
    planes[channel, -1, -2] ^= by
    return dict(p, planes=planes)


REAL_PAGE = {
    "a real photo": ([real()], "page 0"),
    "one sample": ([one_sample(padded())], "page 0"),
    "one sample, predictor": ([one_sample(padded(**PREDICTED), 2)], "page 0"),
    "one sample, LZW": ([one_sample(padded(compression=5), 1)], "page 0"),
    "the preview": (with_page(1, preview(real)), "page 1"),
    "the infrared": (with_page(2, infrared(real)), "page 2"),
    "one sample of the infrared": (with_page(2, one_sample(infrared(padded))), "page 2"),
    "the alpha": ([one_sample(padded(RGB, ALPHA), 3)], "page 0"),
    "the low byte 0": ([page(eight(3) * 256, RGB)], "page 0"),
}


@pytest.mark.parametrize("case", REAL_PAGE)
def test_one_real_page_refuses_the_file_before_anything_is_written(tmp_path, case, commands, capsys):
    """dev22 wrote the whole 8-bit file first, twice, and the last gate refused it."""
    pages, where = REAL_PAGE[case]
    f = photo(tmp_path, *pages)
    before = md5(f), f.stat().st_mtime_ns
    assert convert(f) == {"converted": 0, "failed": []}
    out = capsys.readouterr().out
    assert f"SKIPPED: {where} holds real 16-bit data -- original preserved, nothing written" in out, out
    assert writes(commands) == [] and there(f.parent) == [NAME]
    assert (md5(f), f.stat().st_mtime_ns) == before


def test_c2_a_stale_verdict_writes_nothing(tmp_path, monkeypatch, capsys, commands):
    """The cache says `padded` of a file of this size and time; it was replaced by a real photo."""
    f = photo(tmp_path, padded(rows=100))
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys)
    assert "Padded 8-bit: 1" in out
    st = f.stat()
    tiffgen.write(f, real(rows=100))
    os.utime(f, ns=(st.st_atime_ns, st.st_mtime_ns))
    assert f.stat().st_size == st.st_size
    before = md5(f)
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert "0 to check, 2 unchanged" in out and "Converted to 8-bit now: 0 of 1" in out, out
    assert "page 0 holds real 16-bit data" in out, out
    assert writes(commands) == [] and there(f.parent) == [NAME] and md5(f) == before


def broken_chain(where):
    """The first directory points at a second one that is none."""
    def change(b):
        at = struct.unpack_from("<I", b, 4)[0]
        end = at + 2 + 12 * struct.unpack_from("<H", b, at)[0]
        assert struct.unpack_from("<I", b, end)[0]
        struct.pack_into("<I", b, end, len(b) + 100 if where == "outside" else 4)
    return change


@pytest.mark.parametrize("where", ["outside", "no directory"])
def test_a_file_whose_second_directory_is_broken_is_refused(tmp_path, where, commands, capsys):
    """The scan, like ImageMagick, reads the pages before the break. All of them are padded; what the
    rest was, nobody knows."""
    f = changed(photo(tmp_path, padded(), infrared(real)), broken_chain(where))
    before = md5(f)
    assert scan(f) == ["padded"]
    done = convert(f)
    out = capsys.readouterr().out
    assert done["converted"] == 0 and len(done["failed"]) == 1, out
    assert "nothing written" in out and writes(commands) == []
    assert md5(f) == before and there(f.parent) == [NAME]


def test_a_file_whose_pages_are_not_counted_alike_is_refused(tmp_path, monkeypatch, capsys, commands):
    """ImageMagick writes the file: the pages it reads must be the ones that were proven."""
    f = photo(tmp_path, *scan_pages())
    monkeypatch.setattr(ct, "_tiff_page_count", lambda p: 4)
    assert convert(f)["converted"] == 0
    assert ("SKIPPED: its pages are not counted alike: 3 here, 3 in the directories, 4 by ImageMagick"
            in capsys.readouterr().out)
    assert writes(commands) == [] and there(f.parent) == [NAME]


@pytest.mark.parametrize("case", ["no SamplesPerPixel, LZW", "SamplesPerPixel 1 for RGB"])
def test_a_page_that_does_not_fit_is_never_converted(tmp_path, case, commands, capsys):
    """dev22 wrote it, as one channel, and refused it for that (`layout_changed`)."""
    p, change = UNFIT[case]
    f = changed(photo(tmp_path, p), change)
    before = md5(f)
    assert convert(f) == {"converted": 0, "failed": []}
    out = capsys.readouterr().out
    assert "SKIPPED: page 0 does not fit its samples" in out and writes(commands) == [], out
    assert md5(f) == before


@pytest.mark.parametrize("answer", [None, False])
def test_a_page_imagemagick_must_settle_and_does_not(tmp_path, monkeypatch, answer, commands, capsys):
    f = photo(tmp_path, padded(compression=5))
    monkeypatch.setattr(ct, "_page_is_padded", lambda *a: answer)
    done = convert(f)
    out = capsys.readouterr().out
    assert done["converted"] == 0 and len(done["failed"]) == (answer is None), out
    assert ("page 0 holds real 16-bit data" if answer is False else
            "its pages could not be checked (ImageMagick could not read page 0)") in out, out
    assert writes(commands) == []


# --- what goes through (V3, V10) -----------------------------------------------------------------------

@pytest.mark.parametrize("how", ["uncompressed", "deflate", "predictor", "lzw", "tiles"])
def test_v3_a_scan_whose_pages_are_all_padded_is_converted(tmp_path, how, capsys, commands):
    """dev22 refused it: "the extra pages must be thumbnails". Every sample, every tag, every marker."""
    pages = scan_pages(**STORED[how])
    f = photo(tmp_path, *pages)
    before = md5(f)
    assert verdict(f)[0] == "padded"
    assert convert(f) == {"converted": 1, "failed": []}, capsys.readouterr().out
    assert holds(f, pages)
    tags = [t for _planes, t in tiffgen.read(f)]
    assert [t.get(254) for t in tags] == [None, (1,), (4,)]
    assert [t[258][0] for t in tags] == [8, 8, 8]
    with tifffile.TiffFile(str(f)) as t:
        assert t.pages[0].tags[35243].value == "batch 7"
        assert t.pages[2].tags[35244].value == "Kodak Gold 200"
    assert there(f.parent) == sorted([NAME, os.path.join("OLD_PADDED", NAME)])
    assert md5(f.parent / "OLD_PADDED" / NAME) == before and len(writes(commands)) == 1
    alone = "Compared by ImageMagick alone: " in capsys.readouterr().out
    assert alone is (how == "tiles")            # LZW: read by the second witness since round 59


HOSTILE_NAMES = ["a [1] 50%off.tif", "b {1,2} 夏.TIF", "0014_14 (2) [FINAL] 100%d.tiff", "c{}[!x].Tif"]


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("name", HOSTILE_NAMES)
def test_v10_hostile_names_end_to_end(tmp_path, name, read_only, monkeypatch, capsys):
    """Detected, converted, exact, its name as it was spelled, the original whole. Twins that the name
    matches as a pattern lie beside it. No second name of any file is made for ImageMagick."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    twins = [folder / n for n in (TWIN, "b1 夏.TIF", "0014_14 (2) F 100%d.tiff", "ca.Tif")]
    for twin in twins:
        tiffgen.write(twin, real(h=9, w=11))
    pages = [padded(RGB, ALPHA, X), preview(padded)]
    tiffgen.write(folder / name, *pages)
    f = folder / name
    if read_only:
        os.chmod(f, 0o444)
    before, others = md5(f), [md5(t) for t in twins]
    monkeypatch.setattr(tw, "make_alias_folder", lambda *a, **k: pytest.fail("an alias folder"))
    monkeypatch.setattr(ct, "_magick_alias_dir", None)
    monkeypatch.setattr(ct, "_magick_alias_volumes", {})
    backup = folder / "OLD_PADDED" / name
    try:
        assert verdict(f)[0] == "padded"
        assert convert(f) == {"converted": 1, "failed": []}, capsys.readouterr().out
        assert holds(f, pages) and md5(backup) == before
        assert [p.name for p in folder.iterdir() if p.is_file() and p not in twins] == [name]
        assert [md5(t) for t in twins] == others
        assert os.access(backup, os.W_OK) is not read_only
    finally:
        for p in (f, backup):
            if p.exists():
                os.chmod(p, 0o666)


# --- where it writes (V7) ---------------------------------------------------------------------------------

def test_v7_it_writes_next_to_the_photo_and_copies_nothing(tmp_path, monkeypatch, commands):
    """dev22: in a folder of %TEMP%, and from there a copy to the photo's drive."""
    system = tmp_path / "system temp"
    system.mkdir()
    monkeypatch.setattr(ct.tempfile, "gettempdir", lambda: str(system))
    for copy in ("copyfile", "copy2", "copy"):
        monkeypatch.setattr(shutil, copy, lambda *a, **k: pytest.fail("a file was copied"))
    f = photo(tmp_path, *scan_pages())
    seen = []
    prove = ct._prove_padded
    monkeypatch.setattr(ct, "_prove_padded", lambda p: seen.append(there(p.parent)) or prove(p))
    monkeypatch.setattr(ct, "_padded_pixels_status", lambda *a: seen.append(there(f.parent)))
    assert convert(f)["converted"] == 1
    (write,) = writes(commands)
    out = written_as(write)
    assert out.parent == f.parent and tw._SWEEP_TEMP_SIBLING.match(out.name).group("target") == NAME
    assert seen == [[NAME], sorted([NAME, out.name])]
    assert [p for p in system.rglob("*") if p.is_file()] == []


def test_a_saved_preset_without_a_temp_folder_writes_next_to_the_photo(tmp_path, monkeypatch, capsys,
                                                                       commands):
    f = photo(tmp_path, padded())
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True, temp_dir=None)
    assert rc == 0 and "Converted to 8-bit now: 1 of 1" in out, out
    assert written_as(writes(commands)[0]).parent == f.parent
    blocked = tmp_path / "a file"
    blocked.write_text("x")
    tiffgen.write(f.with_name("g [1].tif"), padded())
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True,
                         temp_dir=str(blocked / "x"))
    assert rc == 0 and "are written next to the photos" in out, out
    assert written_as(writes(commands)[-1]).parent == f.parent


@pytest.mark.parametrize("volume", ["the same", "another"])
def test_a_temp_folder_the_user_names_still_works(tmp_path, volume, commands):
    if volume == "another":
        root = os.environ.get("TW_SECOND_VOLUME")
        if not root or os.stat(root).st_dev == os.stat(tmp_path).st_dev:
            pytest.skip("TW_SECOND_VOLUME is not another volume")
        stage = Path(tempfile.mkdtemp(prefix="r56 [x] ", dir=root))
    else:
        stage = tmp_path / "stage [x] {1} 一時"
    try:
        pages = scan_pages()
        f = photo(tmp_path, *pages)
        before = md5(f)
        assert convert(f, stage) == {"converted": 1, "failed": []}
        out = written_as(writes(commands)[0])
        assert out.parent == stage and tw._SWEEP_STAGED.match(out.name).group("target") == NAME
        assert holds(f, pages) and md5(f.parent / "OLD_PADDED" / NAME) == before
        assert there(f.parent) == sorted([NAME, os.path.join("OLD_PADDED", NAME)])
        assert list(stage.iterdir()) == []
    finally:
        shutil.rmtree(stage, ignore_errors=True)


def test_a_copy_from_the_temp_folder_is_compared_byte_by_byte(tmp_path, monkeypatch, capsys):
    """dev22 looked at the size only."""
    f = photo(tmp_path, padded())
    before = md5(f)
    replace = os.replace

    def other_volume(src, dst):
        if Path(src).parent != Path(dst).parent:
            raise OSError(18, "Invalid cross-device link")
        replace(src, dst)

    def bad_copy(src, dst):
        b = bytearray(Path(src).read_bytes())
        b[len(b) // 2] ^= 1
        Path(dst).write_bytes(b)
    monkeypatch.setattr(os, "replace", other_volume)
    monkeypatch.setattr(shutil, "copyfile", bad_copy)
    stage = tmp_path / "stage"
    assert convert(f, stage)["converted"] == 0
    assert "the copy is not the converted file" in capsys.readouterr().out
    assert md5(f) == before and there(f.parent) == [NAME] and list(stage.iterdir()) == []


def test_the_question_says_where_the_files_go(monkeypatch):
    asked = []
    monkeypatch.setattr("builtins.input", lambda *a, **k: asked.append(str(a)) or "")
    assert ct._ask_temp_dir() is None
    assert "next to each photo" in asked[0] and "system temp" not in asked[0]


def test_a_path_too_long_for_the_temporary_file_is_said(tmp_path, capsys, commands):
    f = photo(tmp_path, padded())
    room = 259 - tw.path_units(str(f.parent)) - 1
    long = f.with_name("x" * (room - 4) + ".tif")
    f.rename(long)
    done = convert(long)
    assert done["converted"] == 0 and done["failed"][0][1].startswith("temp_path_too_long: 285 characters")
    assert "name a temp folder with a short path" in capsys.readouterr().out
    assert writes(commands) == [] and there(long.parent) == [long.name]


# --- the second witness (V4, V5) -----------------------------------------------------------------------------

@pytest.mark.parametrize("photometric,extras", [(RGB, ()), (RGB, (ALPHA,)), (BLACK, ()),
                                                (BLACK, (ALPHA, X)), (CMYK, (X,))])
def test_the_second_witness_reads_every_storage(tmp_path, photometric, extras):
    """compare_samples against known numbers: 16 and 8 bits, II and MM, classic and BigTIFF, chunky
    and planar on either side, each storage it reads, with and without a sample off by one."""
    old, new = tmp_path / "old.tif", tmp_path / "new.tif"
    small = eight(3, 8, 7)
    n = channels_of(photometric, extras)
    values = eight(n, 23, 37)
    for a, how in enumerate(("uncompressed", "deflate", "predictor", "fill order 2")):
        for b, (copied, planar, rows) in enumerate((("predictor", 1, 5), ("deflate", 2, 100),
                                                    ("uncompressed", 1, 1), ("predictor", 2, 7))):
            end, big = "<>"[(a + b) % 2], bool((a * b) % 2)
            tiffgen.write(old, page(values * 257, photometric, *extras, planar=1 + (a + b // 2) % 2,
                                    rows=(7, 100)[b % 2], **STORED[how]),
                          page(small, RGB, bits=8, rows=3), end=end, big=big)
            for off in (None, *range(n)):
                copy = values.copy()
                if off is not None:
                    copy[off, (a * 7) % 23, (b * 11) % 37] ^= 1
                tiffgen.write(new, page(copy, photometric, *extras, bits=8, planar=planar, rows=rows,
                                        **STORED[copied]), page(small, RGB, bits=8))
                got = tw.tiffraw.compare_samples(str(old), str(new))
                assert [p.same for p in got] == [off is None, True], (how, copied, planar, end, off)


def test_the_second_witness_asks_for_both_bytes(tmp_path):
    """A sample that is no 8-bit value times 257 is in no 8-bit file, whatever its high byte."""
    old, new = tmp_path / "old.tif", tmp_path / "new.tif"
    for how in ("uncompressed", "predictor"):
        good = padded(**STORED[how])
        tiffgen.write(new, page(good["planes"] // 257, RGB, bits=8, **STORED["predictor"]))
        for by, want in ((0, True), (1, False), (256, False)):
            tiffgen.write(old, one_sample(good, 1, by))
            (got,) = tw.tiffraw.compare_samples(str(old), str(new))
            assert got.same is want


def test_the_second_witness_turns_0_is_white(tmp_path):
    """ImageMagick writes an ordinary MinIsWhite page as 0 = black, the values turned around."""
    old, new = tmp_path / "old.tif", tmp_path / "new.tif"
    v = eight(1)
    tiffgen.write(old, page(v * 257, WHITE))
    for values, photometric, want in ((255 - v, BLACK, True), (v, BLACK, False), (v, WHITE, True)):
        tiffgen.write(new, page(values, photometric, bits=8))
        (got,) = tw.tiffraw.compare_samples(str(old), str(new))
        assert got.same is want


def test_what_the_second_witness_cannot_read_it_says(tmp_path):
    old, new = tmp_path / "old.tif", tmp_path / "new.tif"
    tiffgen.write(new, page(eight(3), RGB, bits=8))
    tiffgen.write(old, padded(**STORED["tiles"]))
    (got,) = tw.tiffraw.compare_samples(str(old), str(new))
    assert got.same is None and got.why == "the original: tiles"
    # since round 59 an original's LZW and PackBits strips are read too
    for how in ("lzw", "packbits"):
        tiffgen.write(old, padded(**STORED[how]))
        assert tuple(tw.tiffraw.compare_samples(str(old), str(new))[0]) == (True, ""), how
    # the written file is ours to read: stored in any other way than ImageMagick writes it is a difference
    tiffgen.write(old, padded())
    for how, why in (("lzw", "compression 5"), ("tiles", "tiles")):
        tiffgen.write(new, page(eight(3), RGB, bits=8, **STORED[how]))
        assert tuple(tw.tiffraw.compare_samples(str(old), str(new))[0]) == (False, f"the new file: {why}")
    tiffgen.write(new, page(eight(3) * 257, RGB))
    assert tuple(tw.tiffraw.compare_samples(str(old), str(new))[0]) == (False, "the new file: 16-bit samples")
    tiffgen.write(new, page(eight(3), RGB, bits=8))
    tiffgen.write(old, padded(), padded())
    with pytest.raises(tw.tiffraw.TiffRawError):
        tw.tiffraw.compare_samples(str(old), str(new))
    tiffgen.write(old, padded())
    changed(new, counts(lambda n: n - 2, 1))
    with pytest.raises(tw.tiffraw.TiffDamaged):
        tw.tiffraw.compare_samples(str(old), str(new))


def test_the_second_witness_reads_every_channel_to_its_end(tmp_path, monkeypatch):
    """Planar, the last channel's Deflate stream without its checksum: every sample is there, but the
    file is not whole. The channels are read side by side, and the first one is whole."""
    old, new = tmp_path / "old.tif", tmp_path / "new.tif"
    p = padded(rows=100)
    tiffgen.write(old, p)
    tiffgen.write(new, page(p["planes"] // 257, RGB, bits=8, planar=2, rows=100, compression=8))
    assert tw.tiffraw.compare_samples(str(old), str(new))[0].same is True
    changed(new, counts(lambda n: n - 2, 2))
    monkeypatch.setattr(tw.tiffraw, "_BAND", 1)         # row by row: the last one ends with the picture
    with pytest.raises(tw.tiffraw.TiffDamaged):
        tw.tiffraw.compare_samples(str(old), str(new))


def blind(monkeypatch, src, altered):
    """ImageMagick writes other pixels than the photo's and calls them the same, as it did with a
    planar gray photo (round 54's B3)."""
    run = ct._run_captured

    def wrong(cmd, *a, **k):
        cmd = [str(c) for c in cmd]
        if "-compress" in cmd:
            cmd = [str(altered) if c == str(src) else c for c in cmd]
            assert str(altered) in cmd
        return run(cmd, *a, **k)
    monkeypatch.setattr(ct, "_run_captured", wrong)
    monkeypatch.setattr(ct, "_compare_samples", lambda *a: True)


def one_step(p, channel=0):
    """`p`, padded, with one sample off by one 8-bit step: padded still."""
    values = one_sample(dict(p, planes=p["planes"] // 257), channel)["planes"]
    return dict(p, planes=values * 257)


@pytest.mark.parametrize("at", [0, 1])
@pytest.mark.parametrize("temp", [False, True], ids=["beside", "temp folder"])
def test_v4_a_file_imagemagick_writes_wrong_and_calls_right_never_lands(tmp_path, at, temp, monkeypatch,
                                                                        capsys):
    """One sample of one page, of a photo with a preview. On dev22, whose only witness is ImageMagick,
    it lands with OK."""
    pages = [padded(), preview(padded)]
    f = photo(tmp_path, *pages)
    altered = tmp_path / "altered.tif"
    tiffgen.write(altered, *(one_step(p) if i == at else p for i, p in enumerate(pages)))
    before = md5(f)
    blind(monkeypatch, f, altered)
    stage = tmp_path / "t" if temp else None
    done = convert(f, stage or tmp_path)
    out = capsys.readouterr().out
    assert done["converted"] == 0 and len(done["failed"]) == 1 and md5(f) == before, out
    assert f"does not hold the samples of the original (page {at}: a sample differs)" in out, out
    assert there(f.parent) == [NAME] and not (temp and list(stage.iterdir()))


@pytest.mark.parametrize("channel", [0, 1, 2, 3])
def test_v5_also_under_alpha_0(tmp_path, channel, monkeypatch, capsys):
    p = padded(RGB, ALPHA)
    p["planes"][3, -1] = 0
    f = photo(tmp_path, p)
    altered = tmp_path / "altered.tif"
    tiffgen.write(altered, one_step(p, channel))
    before = md5(f)
    blind(monkeypatch, f, altered)
    assert convert(f, tmp_path)["converted"] == 0 and md5(f) == before
    assert "page 0: a sample differs" in capsys.readouterr().out


def test_imagemagick_stays_a_witness(tmp_path, monkeypatch, capsys):
    """The other way round: our reader says yes, ImageMagick's compare no. Both must say yes."""
    f = photo(tmp_path, padded())
    before = md5(f)
    monkeypatch.setattr(ct, "_second_witness", lambda *a: (None, ""))
    monkeypatch.setattr(ct, "_compare_samples", lambda *a: False)
    assert convert(f)["converted"] == 0
    assert "not pixel-identical (page 0)" in capsys.readouterr().out
    assert md5(f) == before and there(f.parent) == [NAME]


# --- the photo changes meanwhile (V9, F8) ----------------------------------------------------------------------

def touched(f):
    os.utime(f, ns=(f.stat().st_atime_ns, f.stat().st_mtime_ns + 10**9))


def longer(f):
    with open(f, "ab") as out:
        out.write(b"more")


def saved_again(f):
    new = f.with_name("new one")
    tiffgen.write(new, real())
    os.replace(new, f)


CHANGES = {"its time": touched, "its size": longer, "saved again": saved_again}


@pytest.mark.parametrize("when", ["before the landing", "after the link"])
@pytest.mark.parametrize("case", CHANGES)
def test_v9_a_photo_that_changes_while_it_is_converted_stays(tmp_path, case, when, monkeypatch, capsys):
    """dev22 replaced it by the 8-bit file of its old version."""
    f = photo(tmp_path, padded())
    original = md5(f)
    if when == "after the link":
        link = os.link

        def linked(*a):
            link(*a)
            CHANGES[case](f)
        monkeypatch.setattr(os, "link", linked)
    else:
        gate = ct._padded_pixels_status

        def checked(*a):
            answer = gate(*a)
            CHANGES[case](f)
            return answer
        monkeypatch.setattr(ct, "_padded_pixels_status", checked)
        monkeypatch.setattr(ct, "_second_witness", lambda *a: (None, ""), raising=False)
    done = convert(f, tmp_path)
    out = capsys.readouterr().out
    assert done["converted"] == 0 and len(done["failed"]) == 1, out
    assert "the photo was changed while it was converted" in out, out
    assert (" OK " in out) is (when == "after the link"), out
    assert tiffgen.read(f)[0][1][258][0] == 16, "the photo was replaced"
    kept = os.path.join("OLD_PADDED", NAME)
    if when == "after the link" and case == "saved again":
        # the version that was converted has no other name any more: its link stays
        assert there(f.parent) == sorted([NAME, kept]) and md5(f.parent / kept) == original
    else:
        assert there(f.parent) == [NAME] and not (f.parent / "OLD_PADDED").exists()


def no_link(*a):
    raise OSError(1, "this drive has no hard links")


def test_a_drive_without_hard_links(tmp_path, monkeypatch, capsys):
    """FAT, exFAT, some shares: the original is renamed into OLD_PADDED, then the 8-bit file into its
    place."""
    p = padded()
    f = photo(tmp_path, p)
    before = md5(f)
    monkeypatch.setattr(os, "link", no_link)
    assert convert(f) == {"converted": 1, "failed": []}
    assert "no hard link on this drive" in capsys.readouterr().out
    assert holds(f, [p]) and md5(f.parent / "OLD_PADDED" / NAME) == before
    assert there(f.parent) == sorted([NAME, os.path.join("OLD_PADDED", NAME)])


@pytest.mark.parametrize("what", ["a file appears", "the rename fails"])
def test_without_hard_links_nothing_is_replaced(tmp_path, what, monkeypatch, capsys):
    """Between the two renames the photo's place is empty. What another program puts there stays
    (dev22 replaced it); a rename that fails puts the original back."""
    f = photo(tmp_path, padded())
    before = md5(f)
    monkeypatch.setattr(os, "link", no_link)
    to_empty = tw.move_file_to_empty

    def moment(src, dst):
        if Path(dst) == f and tw._SWEEP_TEMP_SIBLING.match(Path(src).name):
            if what == "the rename fails":
                raise OSError(5, "no")
            f.write_bytes(b"another program's")
        to_empty(src, dst)
    monkeypatch.setattr(tw, "move_file_to_empty", moment)
    done = convert(f)
    out = capsys.readouterr().out
    assert done["converted"] == 0 and len(done["failed"]) == 1, out
    if what == "a file appears":
        assert f.read_bytes() == b"another program's"
        assert "ORIGINAL LEFT IN OLD_PADDED" in out and md5(f.parent / "OLD_PADDED" / NAME) == before
        assert there(f.parent) == sorted([NAME, os.path.join("OLD_PADDED", NAME)])
    else:
        assert "original restored" in out and md5(f) == before and there(f.parent) == [NAME]


@pytest.mark.parametrize("state", ["gone", "unknown"])
def test_the_copy_of_a_photo_that_is_gone_is_kept_and_named(tmp_path, state, monkeypatch, capsys):
    """Owner's decision 42, as in the backends: it may be the only copy."""
    p = padded()
    f = photo(tmp_path, p)
    witness = ct._second_witness

    def vanish(*a):
        answer = witness(*a)
        if state == "gone":
            f.unlink()
        else:
            monkeypatch.setattr(tw, "source_state", lambda *a: "unknown")
        return answer
    monkeypatch.setattr(ct, "_second_witness", vanish)
    done = convert(f)
    out = capsys.readouterr().out
    (left,) = [n for n in there(f.parent) if n != NAME]
    assert done["converted"] == 0 and f"its 8-bit copy is kept: {f.parent / left}" in out, out
    assert holds(f.parent / left, [p]) and f.exists() is (state == "unknown")
    if state == "gone":                 # and the sweep of a later run leaves it
        monkeypatch.setattr(tw, "LEFTOVER_MIN_AGE_S", -60)
        assert tw.sweep_leftovers([(str(f), str(f))], "0000000a", False).removed == []


def test_without_what_the_worker_read_nothing_lands(tmp_path, capsys):
    f = photo(tmp_path, padded())
    copy = f.with_name("x.tif")
    copy.write_bytes(b"8 bits")
    failed = []
    r = ct.PaddedResult(NAME, f.parent, "ok", 2000, 100, 95.0, True, None, copy)
    assert ct._finalize_padded(1, 1, r, failed) is False and len(failed) == 1
    assert "FAILED" in capsys.readouterr().out and scan(f) == ["padded"]


# --- what is left behind (V8, m6 of round 54) --------------------------------------------------------------------

@pytest.mark.parametrize("name", ["a [1] 50%off.tif", "b {1,2}.tif", "c.tif"])
@pytest.mark.parametrize("gate", ["tiff_metadata_diff", "_padded_pixels_status", "_second_witness",
                                  "finish_written_tiff"])
def test_a_refusal_leaves_no_file(tmp_path, name, gate, monkeypatch, capsys):
    """Since dev18 a refused 8-bit file stayed, whole, in `X:\\magick_alias_*` where the staging
    folder or its name had `[ ]` or `{ }`, and every later run said it might be a photo."""
    folder = tmp_path / "y {a,b} [FINAL] 夏"
    folder.mkdir()
    f = folder / name
    tiffgen.write(f, padded())
    made = []
    real_folder = tw.make_alias_folder
    monkeypatch.setattr(tw, "make_alias_folder", lambda *a, **k: made.append(a) or real_folder(*a, **k))
    monkeypatch.setattr(ct, "_magick_alias_dir", None)
    monkeypatch.setattr(ct, "_magick_alias_volumes", {})

    def boom(*a, **k):
        raise OSError("boom")
    answer = {"tiff_metadata_diff": lambda *a, **k: ["a tag"], "finish_written_tiff": boom,
              "_padded_pixels_status": lambda *a: ("pixel_mismatch", "page 0"),
              "_second_witness": lambda *a: (("samples_changed", "page 0"), "")}[gate]
    monkeypatch.setattr(ct if hasattr(ct, gate) else tw, gate, answer)
    stage = tmp_path / "t {1}"
    for temp in (None, stage):
        assert convert(f, temp)["converted"] == 0
    assert made == [] and [p.name for p in folder.iterdir()] == [name] and list(stage.iterdir()) == []


def test_a_temporary_file_that_cannot_be_deleted_is_named(tmp_path, monkeypatch, capsys):
    f = photo(tmp_path, padded())
    monkeypatch.setattr(ct.time, "sleep", lambda s: None)
    held = []
    monkeypatch.setattr(ct, "_second_witness", lambda orig, new8: held.append(open(new8, "rb")) or
                        (("samples_changed", "page 0"), ""))
    try:
        convert(f)
    finally:
        for h in held:
            h.close()
    out = capsys.readouterr().out
    if sys.platform == "win32":
        assert f"Could not delete the temporary file {held[0].name}" in out, out


KILL_CHILD = r"""
import os, sys
from pathlib import Path
from types import SimpleNamespace
root, photo, step, temp = sys.argv[1:5]
sys.path.insert(0, root)
from tiff_workflow import wizard as ct
tw = ct.tw
ct.RICH_AVAILABLE = False

def die(*a, **k):
    os._exit(77)

def then_die(module, name):
    f = getattr(module, name)
    def run(*a, **k):
        f(*a, **k)
        die()
    setattr(module, name, run)

run = ct._run_captured
def write_and_die(cmd, *a, **k):
    r = run(cmd, *a, **k)
    if "-compress" in [str(c) for c in cmd]:
        out = Path(str(cmd[-1]).replace("%%", "%"))
        if step == "half written":
            out.write_bytes(out.read_bytes()[:500])
        die()
    return r

def exiftool_dies(dst, *a, **k):
    Path(str(dst) + "_exiftool_tmp").write_bytes(b"half")
    die()

if step in ("half written", "written"):
    ct._run_captured = write_and_die
elif step == "in exiftool":
    tw.finish_written_tiff = exiftool_dies
elif step == "before the link":
    os.link = die
else:
    then_die(*{"proven": (ct, "_prove_padded"), "compared": (ct, "_second_witness"),
               "after the link": (os, "link"), "after the swap": (os, "replace")}[step])
ct._compress_padded_files([Path(photo)], Path(temp) if temp else None, 1,
                          SimpleNamespace(config=ct.ToolConfig()))
"""
STEPS = {"proven": 0, "half written": 1, "written": 1, "in exiftool": 2, "compared": 1,
         "before the link": 1, "after the link": 1, "after the swap": 0}


def killed(tmp_path, f, step, temp=""):
    child = tmp_path / "child.py"
    child.write_text(KILL_CHILD, encoding="utf-8")
    # the child prints a Japanese folder name to a pipe: in a shell with no PYTHONIOENCODING (Git Bash)
    # its cp1252 died on it (audit round 60, the whole-series review's m5)
    r = subprocess.run([sys.executable, "-B", str(child), str(ROOT), str(f), step, str(temp)],
                       capture_output=True, timeout=300, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
    assert r.returncode == 77, (r.stdout + r.stderr).decode("utf-8", "replace")


@pytest.mark.parametrize("read_only", [False, True])
@pytest.mark.parametrize("step", STEPS)
def test_v8_killed_at_every_step(tmp_path, step, read_only, request, capsys):
    """The original is whole under its name or in OLD_PADDED at every one; what is left has a name the
    sweep knows; and the next run removes it, an hour later, and converts the photo."""
    pages = scan_pages()
    f = photo(tmp_path, *pages)
    (f.parent / TWIN).unlink()
    before = md5(f)
    if read_only:
        os.chmod(f, 0o444)
    killed(tmp_path, f, step)
    backup = f.parent / "OLD_PADDED" / NAME
    whole = [p for p in (f, backup) if p.exists() and md5(p) == before]
    left = [p for p in f.parent.iterdir() if p.is_file() and p != f]
    try:
        assert f.exists() and whole and (f in whole) is (step != "after the swap"), there(f.parent)
        assert all(tw._sweep_match(p.name, {f.name.lower(): str(f)}) for p in left), left
        assert len(left) == STEPS[step], left
        if step == "after the swap":
            assert holds(f, pages)
            return
        # a moment later they are "too recent", and stay
        assert len(tw.sweep_leftovers([(str(f), str(f))], "0000000a", False).kept) == len(left)
        request.getfixturevalue("no_age")
        assert convert(f) == {"converted": 1, "failed": []}, capsys.readouterr().out
        assert holds(f, pages)
        assert [p for p in f.parent.iterdir() if p.is_file()] == [f]
        backups = list((f.parent / "OLD_PADDED").iterdir())
        assert backups and all(md5(p) == before for p in backups)
    finally:
        for p in f.parent.rglob("*.tif"):
            os.chmod(p, 0o666)


def test_a_file_a_kill_left_in_a_named_temp_folder_is_reported(tmp_path, request, capsys):
    """As the backends' --staging-dir: a folder of the user's is never swept."""
    f = photo(tmp_path, padded())
    stage = tmp_path / "stage"
    killed(tmp_path, f, "written", stage)
    (left,) = stage.iterdir()
    assert tw._SWEEP_STAGED.match(left.name).group("target") == NAME
    request.getfixturevalue("no_age")
    assert convert(f, stage)["converted"] == 1
    assert "left in the staging folder by an earlier run" in capsys.readouterr().out
    assert list(stage.iterdir()) == [left]


def test_ctrl_c_leaves_no_file(tmp_path, monkeypatch):
    """Two photos at work, one waiting: Ctrl+C comes in the middle of the first one's landing. That
    landing is finished, the 8-bit file of the second one goes, nothing happens to the third."""
    f = photo(tmp_path, padded())
    files = [f, *(f.with_name(f"b {i} [x].tif") for i in range(2))]
    for g in files[1:]:
        tiffgen.write(g, padded())
    before = [md5(g) for g in files]
    first_landed = threading.Event()
    witness, link = ct._second_witness, os.link

    def second(orig, new8):
        answer = witness(orig, new8)
        if orig != f:
            assert first_landed.wait(30)
            time.sleep(0.5)                 # it ends after Ctrl+C
        return answer

    def ctrl_c(*a):
        link(*a)
        first_landed.set()
        signal.raise_signal(signal.SIGINT)
    monkeypatch.setattr(ct, "_second_witness", second)
    monkeypatch.setattr(os, "link", ctrl_c)
    handler = signal.getsignal(signal.SIGINT)
    with pytest.raises(KeyboardInterrupt):
        convert(files, workers=2)
    assert signal.getsignal(signal.SIGINT) is handler
    assert there(f.parent) == sorted([NAME, os.path.join("OLD_PADDED", NAME), *(g.name for g in files[1:])])
    assert md5(f.parent / "OLD_PADDED" / NAME) == before[0] and scan(f) == ["other"]
    assert [md5(g) for g in files[1:]] == before[1:]


def test_diagnose_leaves_the_temporary_files_out(tmp_path, capsys):
    """The 8-bit file beside a photo at work, or of a killed run, is no photo. A photo that a renaming
    tool gave a date and a time has the same shape, in digits."""
    f = photo(tmp_path, padded())
    (f.parent / TWIN).unlink()
    for name in (f"{NAME}.0a1b2c3d_0123456789ab.tif", f"0a1b2c3d_0123456789ab_{NAME}"):
        shutil.copyfile(f, f.parent / name)
    dated = f.parent / "20190815_201908151430_scan.tif"
    shutil.copyfile(f, dated)
    assert ct._diagnose_targets([f.parent]) == sorted([f, dated])
    assert "Left out 2 temporary file(s) of this toolkit" in capsys.readouterr().out


def test_the_memory_of_every_page_is_reserved(tmp_path):
    f = photo(tmp_path, *scan_pages())
    size, small = H * W, 12 * 16
    assert ct._conversion_bytes(f, size) == (size * tw.COMPARE_BYTES_PER_PIXEL
                                             + (size + small) * 2 * tw.CONVERT_BYTES_PER_PIXEL)
    tiffgen.write(f, padded())
    assert ct._conversion_bytes(f, size) == size * tw.COMPARE_BYTES_PER_PIXEL
