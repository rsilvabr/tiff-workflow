"""Audit round 56 (3.4.0-dev23): the padded conversion proves every page of the file it is about to
replace, writes next to the photo, and has two witnesses.

First the leftovers of round 55b (m1 to m5): what a made-up file can cost Diagnose and how fast it
stops, the sizes of uncompressed strips libtiff forgives, and a page whose header does not fit its
samples, which nobody judges.

The fixtures are round 55b's: written by tests/tiffgen.py from known numbers, in
`190815_Film_伊豆沼_夏 [FINAL] 50%`, named `a [1] 50%off.tif`, the file that name matches as a pattern
next to it. What a file holds is read back with tiffgen or tifffile, never with ImageMagick."""

import struct
import sys
import threading
import time
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from test_audit_round45 import need_tools  # noqa: E402
from test_audit_round55b import (BLACK, H, NAME, PREDICTED, RGB, STORED, TWIN, W, eight,  # noqa: E402
                                 field, infrared, padded, page, photo, plain_screen, real, run_preset,
                                 scan, strip, verdict)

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
    "a table for 1 strip": ([(257, 3, 1, 100), (273, 3, 100_000, 8), (279, 3, 100_000, 8)], "unfit"),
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
                if planar == 2 and tail == 200:
                    continue                # longer than a row of one channel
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


_USED = (H, W, NAME, TWIN, PREDICTED)
