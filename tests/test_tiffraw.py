"""tiff_workflow/tiffraw.py, the standard-library TIFF reader (audit round 36), checked
against tifffile -- an independent reader -- on files tifffile writes: II and MM, one to
three pages, strips and tiles, planar, BigTIFF (read only), a file cut short, a chain that
loops. append_tags: tifffile reads the new tags with the same values, the pixels and every
other tag unchanged, and magick and `exiftool -validate` see no new problem.

Every fixture sits in a hostile folder (Japanese, [ ], a space, %, parentheses)."""
import shutil
import struct
import subprocess
import zlib

import numpy as np
import pytest

tifffile = pytest.importorskip("tifffile")

from tiff_workflow import tiffraw  # noqa: E402

HOSTILE = "190815_Film_伊豆沼_夏 [FINAL] 100%off %d"
NAME = "0014_14 (2).tif"


@pytest.fixture
def folder(tmp_path):
    d = tmp_path / HOSTILE / "NORITSU"
    d.mkdir(parents=True)
    return d


def _exif(path, *args):
    data = ("\n".join(["-charset", "filename=utf8", *[str(a) for a in args], str(path)])
            + "\n").encode("utf-8")
    r = subprocess.run(["exiftool", "-@", "-"], input=data, capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace") + r.stderr.decode("utf-8", "replace")


def _pages(rng, n, shape, dtype):
    return [rng.integers(0, 200, size=shape).astype(dtype) for _ in range(n)]


def _write(path, pages, byteorder="<", compression="zlib", tile=None, planar=None,
           bigtiff=False, extratags=(), rowsperstrip=None):
    with tifffile.TiffWriter(path, byteorder=byteorder, bigtiff=bigtiff) as w:
        for i, a in enumerate(pages):
            kw = {}
            if tile:
                kw["tile"] = tile
            if planar:
                kw["planarconfig"] = planar
            if rowsperstrip:
                kw["rowsperstrip"] = rowsperstrip
            w.write(a, compression=compression, photometric="rgb" if a.ndim == 3 else
                    "minisblack", extratags=list(extratags) if i == 0 else [], metadata=None,
                    **kw)


def _tifffile_tags(path):
    with tifffile.TiffFile(path) as tf:
        return [{t.code: (t.dtype, t.count) for t in p.tags.values()} for p in tf.pages]


CASES = [
    ("II-1page-strips", dict(byteorder="<"), 1, (37, 53, 3), np.uint16),
    ("MM-2pages-strips", dict(byteorder=">"), 2, (37, 53, 3), np.uint16),
    ("II-3pages-gray8", dict(byteorder="<", rowsperstrip=5), 3, (41, 29), np.uint8),
    ("MM-tiles", dict(byteorder=">", tile=(16, 16)), 1, (37, 53, 3), np.uint16),
    ("II-planar", dict(byteorder="<", planar="separate", rowsperstrip=7), 2, (3, 37, 53),
     np.uint16),
    ("MM-planar-tiles", dict(byteorder=">", planar="separate", tile=(16, 32)), 1,
     (3, 40, 50), np.uint8),
]


@pytest.mark.parametrize("label,kw,n,shape,dtype", CASES, ids=[c[0] for c in CASES])
def test_the_structure_is_what_tifffile_reads(folder, label, kw, n, shape, dtype):
    p = folder / NAME
    pages = _pages(np.random.default_rng(3), n, shape, dtype)
    _write(p, pages, **kw)
    s = tiffraw.read_structure(str(p))
    assert s.byteorder == kw["byteorder"]
    assert not s.bigtiff
    ref = _tifffile_tags(p)
    assert len(s.pages) == len(ref) == n
    for mine, theirs in zip(s.pages, ref):
        assert set(mine.tags) == set(theirs)
        for code, (_dtype, count) in theirs.items():
            assert mine.tags[code].count == count
    # canonical: the same value in an II and an MM file gives the same bytes
    other = folder / ("other " + NAME)
    _write(other, pages, **dict(kw, byteorder="<" if kw["byteorder"] == ">" else ">"))
    s2 = tiffraw.read_structure(str(other))
    for code in (256, 257, 258, 262, 277):
        a = tiffraw.canonical(s.pages[0].tags[code], s.byteorder)
        b = tiffraw.canonical(s2.pages[0].tags[code], s2.byteorder)
        assert a == b, code


@pytest.mark.parametrize("label,kw,n,shape,dtype", CASES, ids=[c[0] for c in CASES])
def test_check_deflate_inflates_every_strip(folder, label, kw, n, shape, dtype):
    p = folder / NAME
    _write(p, _pages(np.random.default_rng(4), n, shape, dtype), **kw)
    r = tiffraw.check_deflate(str(p))
    assert r.verified == list(range(n)) and r.other == []


def test_check_deflate_names_the_pages_it_cannot_check(folder):
    p = folder / NAME
    _write(p, _pages(np.random.default_rng(5), 2, (20, 30, 3), np.uint8), compression=None)
    r = tiffraw.check_deflate(str(p))
    assert r.verified == [] and r.other == [(0, 1), (1, 1)]


def _strip_spans(path):
    with tifffile.TiffFile(path) as tf:
        p = tf.pages[0]
        return list(zip(p.dataoffsets, p.databytecounts))


def test_check_deflate_refuses_a_damaged_strip_that_magick_still_decodes(folder):
    """F2-1-07: 4 bytes flipped in the middle of a strip; zlib's Adler-32 (or the stream)
    catches every one of them -- the audit's damaged.py found 8 of 24 that magick passes."""
    p = folder / NAME
    rng = np.random.default_rng(6)
    a = (rng.integers(0, 4, size=(64, 64, 3)) * 1000).astype(np.uint16)
    _write(p, [a], rowsperstrip=16)
    spans = _strip_spans(p)
    caught = 0
    for k in range(12):
        q = folder / f"damaged {k} [x].tif"
        shutil.copyfile(p, q)
        off, count = spans[k % len(spans)]
        at = off + count // 2 + (k // len(spans))
        with open(q, "r+b") as f:
            f.seek(at)
            b = f.read(4)
            f.seek(at)
            f.write(bytes(x ^ 0xFF for x in b))
        with pytest.raises(tiffraw.TiffRawError):
            tiffraw.check_deflate(str(q))
        caught += 1
    assert caught == 12


def test_check_deflate_refuses_a_strip_of_the_wrong_size(folder):
    """A valid Deflate stream that inflates to fewer bytes than the page needs."""
    p = folder / NAME
    _write(p, [np.random.default_rng(12).integers(0, 255, (16, 16)).astype(np.uint8)],
           rowsperstrip=16)
    (off, count), = _strip_spans(p)
    short = zlib.compress(b"\0" * 100)
    data = bytearray(p.read_bytes())
    assert len(short) <= count
    data[off:off + len(short)] = short
    p.write_bytes(bytes(data))
    with pytest.raises(tiffraw.TiffRawError, match="expected 256"):
        tiffraw.check_deflate(str(p))


def test_bigtiff_is_read(folder):
    p = folder / NAME
    pages = _pages(np.random.default_rng(7), 2, (20, 30, 3), np.uint16)
    _write(p, pages, byteorder=">", bigtiff=True)
    s = tiffraw.read_structure(str(p))
    assert s.bigtiff and s.byteorder == ">" and len(s.pages) == 2
    assert set(s.pages[1].tags) == set(_tifffile_tags(p)[1])
    assert tiffraw.check_deflate(str(p)).verified == [0, 1]


def test_bigtiff_takes_no_appended_tag(folder):
    p = folder / NAME
    _write(p, _pages(np.random.default_rng(7), 1, (20, 30, 3), np.uint16), bigtiff=True)
    before = p.read_bytes()
    with pytest.raises(tiffraw.TiffRawError, match="BigTIFF"):
        tiffraw.append_tags(str(p), 0, {35244: (2, 4, b"abc\0")}, "<")
    assert p.read_bytes() == before


def test_a_file_cut_short_is_refused(folder):
    p = folder / NAME
    _write(p, _pages(np.random.default_rng(8), 2, (40, 30, 3), np.uint16))
    data = p.read_bytes()
    s = tiffraw.read_structure(str(p))
    cut = folder / "cut [x].tif"
    cut.write_bytes(data[:s.pages[1].offset + 10])
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.read_structure(str(cut))
    cut.write_bytes(data[:len(data) // 3])
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.check_deflate(str(cut))
    cut.write_bytes(b"II*\0")
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.read_structure(str(cut))


def test_a_chain_that_loops_is_refused(folder):
    p = folder / NAME
    _write(p, _pages(np.random.default_rng(9), 2, (20, 30), np.uint8))
    s = tiffraw.read_structure(str(p))
    data = bytearray(p.read_bytes())
    # page 1's next pointer back at page 0
    at = s.pages[1].offset + 2 + 12 * len(s.pages[1].tags)
    data[at:at + 4] = struct.pack("<I", s.pages[0].offset)
    p.write_bytes(bytes(data))
    with pytest.raises(tiffraw.TiffRawError, match="loops"):
        tiffraw.read_structure(str(p))


def test_iptc_datasets_ignore_the_padding_and_refuse_garbage():
    block = (b"\x1c\x02\x00\x00\x02\x00\x04" + b"\x1c\x02\x19\x00\x03abc"
             + b"\x1c\x02\x78\x80\x02\x00\x02xy" + b"\0\0\0")
    assert tiffraw.iptc_datasets(block) == [(2, 0, b"\x00\x04"), (2, 25, b"abc"),
                                            (2, 120, b"xy")]
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.iptc_datasets(block + b"\x07")


PRIVATE = {
    35244: (2, 12, b"Kodak Gold\0\0"),             # ASCII, out of line
    61000: (3, 1, struct.pack("<H", 513)),         # SHORT, inline
    61001: (4, 3, struct.pack("<3I", 1, 2, 70000)),
    61002: (5, 2, struct.pack("<4I", 1, 3, 299, 7)),
    61003: (7, 5, b"\x01\x02\x03\x04\x05"),       # UNDEFINED, odd length
    61004: (12, 1, struct.pack("<d", 2.8284271247461903)),
    61005: (8, 2, struct.pack("<2h", -5, 7)),
}


@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("page", [0, 1])
def test_append_tags_adds_them_and_changes_nothing_else(folder, byteorder, page):
    p = folder / NAME
    pages = _pages(np.random.default_rng(10), 2, (33, 47, 3), np.uint16)
    _write(p, pages, byteorder=byteorder, extratags=[(305, "s", 0, "a writer", True)])
    with tifffile.TiffFile(p) as tf:
        before = [{t.code: t.value for t in pg.tags.values()
                   if t.code not in (273, 279, 324, 325)} for pg in tf.pages]
        pixels = [pg.asarray() for pg in tf.pages]
    validate_before = _exif(p, "-validate", "-warning", "-a")
    tiffraw.append_tags(str(p), page, PRIVATE, "<")
    with tifffile.TiffFile(p) as tf:
        assert len(tf.pages) == 2
        for i, pg in enumerate(tf.pages):
            assert np.array_equal(pg.asarray(), pixels[i])
            tags = {t.code: t.value for t in pg.tags.values() if t.code not in (273, 279, 324, 325)}
            for code, val in before[i].items():
                got = tags[code]
                assert (np.array_equal(got, val) if isinstance(val, np.ndarray)
                        else got == val), (i, code)
            if i == page:
                assert pg.tags[35244].value == "Kodak Gold"
                assert pg.tags[61000].value == 513
                assert tuple(pg.tags[61001].value) == (1, 2, 70000)
                assert tuple(pg.tags[61002].value) == (1, 3, 299, 7)
                assert pg.tags[61003].value == b"\x01\x02\x03\x04\x05"
                assert pg.tags[61004].value == pytest.approx(2.8284271247461903, rel=0, abs=0)
                assert tuple(pg.tags[61005].value) == (-5, 7)
            else:
                assert 35244 not in pg.tags
    # every IFD still on a word boundary, and the reader agrees
    s = tiffraw.read_structure(str(p))
    assert all(pg.offset % 2 == 0 for pg in s.pages)
    assert set(PRIVATE) <= set(s.pages[page].tags)
    r = subprocess.run(["magick", "identify", str(p)], capture_output=True)
    assert r.returncode == 0, r.stderr
    validate_after = _exif(p, "-validate", "-warning", "-a")

    def problems(text):
        return {ln.split(":", 1)[1].strip() for ln in text.splitlines()
                if ln.startswith("Warning") and "IFD" not in ln}
    # new warnings would be a broken file; "IFD" lines name offsets that moved
    assert problems(validate_after) <= problems(validate_before), validate_after


def test_append_tags_refuses_what_it_must_not_write(folder):
    p = folder / NAME
    _write(p, _pages(np.random.default_rng(11), 1, (20, 30, 3), np.uint8),
           extratags=[(305, "s", 0, "x", True)])
    before = p.read_bytes()
    for tags, why in [({305: (2, 2, b"y\0")}, "already"), ({34665: (4, 1, b"\0\0\0\0")}, "pointer"),
                      # an offset typed LONG: KodakIFD, an old-JPEG table (review of round 36)
                      ({33424: (4, 1, b"\0\0\0\0")}, "pointer"),
                      ({519: (4, 3, b"\0" * 12)}, "pointer"),
                      ({61000: (13, 1, b"\0\0\0\0")}, "type 13"),
                      ({61000: (16, 1, b"\0" * 8)}, "type 16"),
                      ({61000: (3, 2, b"\0\0")}, "bytes for")]:
        with pytest.raises(tiffraw.TiffRawError, match=why):
            tiffraw.append_tags(str(p), 0, tags, "<")
        assert p.read_bytes() == before
    with pytest.raises(tiffraw.TiffRawError, match="no page"):
        tiffraw.append_tags(str(p), 3, {61000: (3, 1, b"\0\0")}, "<")


# Where one byte of the IFD append_tags writes is damaged, counted from the END of the file
# (the IFD is the last thing written: ... | code 2 | type 2 | count 4 | value 4 | next 4):
# the next pointer, the last entry's value, count, type and code -- and, from the IFD's START,
# its entry count and the value of its first (an old) entry.
DAMAGE = {"next": -1, "new value": -6, "new count": -9, "new type": -13, "new code": -15,
          "entries": 0, "old value": 2 + 8}


@pytest.mark.parametrize("where", list(DAMAGE))
@pytest.mark.parametrize("byteorder", ["<", ">"])
@pytest.mark.parametrize("page", [0, 1])
def test_append_tags_reads_back_and_undoes_a_write_that_went_wrong(folder, monkeypatch, where,
                                                                   byteorder, page):
    """Review of audit round 36: the gates after append_tags do not see every byte of the new
    IFD (libtiff decodes the same pixels through a damaged structural entry). So append_tags
    reads the file back: one byte of the new IFD wrong on disk -> TiffRawError, and the file
    reads as before -- every tag, every pixel -- and still takes a clean append."""
    p = folder / NAME
    pages = _pages(np.random.default_rng(13), 2, (33, 47, 3), np.uint16)
    _write(p, pages, byteorder=byteorder, extratags=[(305, "s", 0, "a writer", True)])
    with tifffile.TiffFile(p) as tf:
        before = [{t.code: (t.dtype, t.count, t.value if not isinstance(t.value, np.ndarray)
                            else t.value.tolist()) for t in pg.tags.values()} for pg in tf.pages]
        pixels = [pg.asarray() for pg in tf.pages]
    old = tiffraw.read_structure(str(p))
    ifd_size = 2 + 12 * (len(old.pages[page].tags) + len(PRIVATE)) + 4
    real_fsync = tiffraw.os.fsync
    calls = []

    def fsync_then_damage(fd):
        real_fsync(fd)
        calls.append(fd)
        if len(calls) == 1:         # the new IFD is on disk, the pointer not yet swapped
            size = p.stat().st_size
            at = size + DAMAGE[where] if DAMAGE[where] < 0 else size - ifd_size + DAMAGE[where]
            with open(p, "r+b") as g:
                g.seek(at)
                b = g.read(1)
                g.seek(at)
                g.write(bytes([b[0] ^ 0x55]))

    monkeypatch.setattr(tiffraw.os, "fsync", fsync_then_damage)
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.append_tags(str(p), page, PRIVATE, "<")
    monkeypatch.setattr(tiffraw.os, "fsync", real_fsync)
    assert len(calls) >= 3, "the pointer was put back and flushed"
    now = tiffraw.read_structure(str(p))
    assert [pg.offset for pg in now.pages] == [pg.offset for pg in old.pages]
    with tifffile.TiffFile(p) as tf:
        after = [{t.code: (t.dtype, t.count, t.value if not isinstance(t.value, np.ndarray)
                           else t.value.tolist()) for t in pg.tags.values()} for pg in tf.pages]
        assert after == before
        assert all(np.array_equal(pg.asarray(), pixels[i]) for i, pg in enumerate(tf.pages))
    # the file is as good as before: a clean append works on it
    tiffraw.append_tags(str(p), page, PRIVATE, "<")
    with tifffile.TiffFile(p) as tf:
        assert tf.pages[page].tags[35244].value == "Kodak Gold"
        assert all(np.array_equal(pg.asarray(), pixels[i]) for i, pg in enumerate(tf.pages))
