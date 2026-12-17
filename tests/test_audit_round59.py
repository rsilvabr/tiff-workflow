"""Audit round 59 (3.4.0-dev26): the three minors of round 58's check.

m1: a page whose extra rows sit inside an LZW or PackBits strip was still rewritten on ImageMagick's word,
which decodes what the header says and stops, and Delete OLD_TIFFs then deleted its backup -- while the
docs said "never rewritten, at any depth". tiffraw decodes LZW (libtiff's, every code width) and
PackBits now, of the standard library, and page_fits measures what each compressed strip and tile holds
(`decode`). In Python LZW goes at some MiB a second: decoded where the original does not outlive the run
-- compress mode 8, copy-exif --compress-zip in place, the padded conversion -- and before Delete OLD_TIFFs
or Restore lets a backup go. The padded conversion's second witness reads LZW and PackBits originals too.
What lies in the padding of a tile is not judged (ImageMagick itself leaves the rows of the tile before
there), nor JPEG, nor the old-style LZW: the docs say so.

m2: three kinds of files libtiff reads whole were called unfit: RGB with 4 BitsPerSample values, strips
padded to 4 KiB, a 5th strip entry that repeats the 4th. They fit now, and their counterparts that hide
samples do not.

m3: the Diagnose preset's report called the file this same run had just set aside "set aside by an earlier
run". The two sweeps of a conversion are one run now.

The fixtures are tests/tiffgen.py's, in `190815_Film_伊豆沼_夏 [FINAL] 50%`, named `a [1] 50%off.tif`."""

import os
import random
import struct
import sys
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from backends import COPY_EXIF, LANES  # noqa: E402
from test_audit_round34 import make_jpeg  # noqa: E402
from test_audit_round34 import run as run_backend  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round54 import purge, restore_all  # noqa: E402
from test_audit_round55 import md5  # noqa: E402
from test_audit_round55b import eight, padded, plain_screen, run_preset  # noqa: E402
from test_audit_round56 import no_age  # noqa: E402
from test_audit_round57 import converted_folder, entry_of  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

__all__ = ["plain_screen", "no_age"]          # fixtures

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"
PHOTO = "a [1] 50%off.tif"
BLACK, RGB = 1, 2
LZW, PACKBITS = 5, 32773


def samples(channels, h, w, bits, seed=5):
    return np.random.default_rng([seed, bits, channels]).integers(0, 1 << bits, (channels, h, w))


def page(channels, bits, h=64, w=64, **kw):
    """One page of `bits` bits: gray (1 channel) or RGB (3)."""
    return tiffgen.page(samples(channels, h, w, bits), BLACK if channels == 1 else RGB, bits, **kw)


def rows_hidden(channels, bits, w=64, **kw):
    """One strip of 64 rows; the page says 32: the lower half is in the strip alone."""
    tags = [(257, 4, [32]), (278, 4, [32]), *kw.pop("tags", [])]
    return page(channels, bits, w=w, rows=64, tags=tags, **kw)


def a_photo(tmp_path, *pages, name=PHOTO):
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True, exist_ok=True)
    tiffgen.write(folder / name, *pages)
    return folder / name


def wrong_line(why):
    return f"page 0 does not fit its samples ({why}): ImageMagick reads only what its header says"


# --- the decoders ---------------------------------------------------------------------------------------

def slow_lzw(data):
    """libtiff's LZWDecode (tif_lzw.c) written out code by code: the reference. (the bytes, "" or why
    libtiff stops there): what it decoded before a code it cannot read is the strip's (round 59's fix
    pass: libtiff decodes the rows its page says, and never meets a bad code past them)."""
    out = bytearray()
    try:
        return bytes(_slow_lzw(data, out)), ""
    except ValueError as e:
        return bytes(out), str(e)


def _slow_lzw(data, out):
    pos, nbits, table, old = 0, 9, None, 0
    bits = len(data) * 8

    def get():
        nonlocal pos
        if pos + nbits > bits:
            return 257                  # the bytes end: libtiff takes it for an End
        v = int.from_bytes(data[pos >> 3:(pos >> 3) + 4].ljust(4, b"\0"), "big")
        pos += nbits
        return (v >> (32 - ((pos - nbits) & 7) - nbits)) & ((1 << nbits) - 1)
    while True:
        code = get()
        if code == 257:
            return bytes(out)
        if code == 256 or table is None:
            if code != 256:
                raise ValueError("no Clear first")       # its first entry would be made of nothing
            while code == 256:
                nbits = 9
                code = get()
            if code == 257:
                return bytes(out)
            if code > 255:
                raise ValueError("a table starts with no byte")
            table, nbits = [bytes([i]) for i in range(256)] + [b"", b""], 9
            out += table[code]
            old = code
            continue
        if len(table) >= 5119:                       # libtiff 4.7's CSIZE
            raise ValueError("table full")
        if code < len(table):
            entry = table[code]
            table.append(table[old] + entry[:1])
        elif code == len(table):
            table.append(table[old] + table[old][:1])
            entry = table[code]
        else:
            raise ValueError("a code not in the table")
        if len(table) > (1 << nbits) - 2 and nbits < 12:
            nbits += 1
        out += entry
        old = code


def lzw_of_codes(codes):
    """Codes written with the decoder's widths, for streams no encoder makes."""
    bits, width, w, free, first = 0, 0, 9, 258, True
    for code in codes:
        bits, width = (bits << w) | code, width + w
        if code == 256:
            w, free, first = 9, 258, True
        elif code != 257:
            if not first:
                free += 1
                if free > (1 << w) - 2 and w < 12:
                    w += 1
            first = False
    pad = -width % 8
    return (bits << pad).to_bytes((width + pad) // 8, "big")


def pieces(data, size):
    return [data[i:i + size] for i in range(0, len(data), size)] or [b""]


def decoded(data, size=1 << 16):
    """(the bytes, the length, "" or why it stops short) of an LZW strip, read `size` bytes at a time:
    the bytes up to a code libtiff cannot read, and _lzw_bytes raises there."""
    parts = []
    try:
        for part in tiffraw._lzw_bytes(pieces(data, size), 0):
            parts.append(part)
        raised = False
    except tiffraw.TiffDamaged:
        raised = True
    length, short = tiffraw._lzw_length(pieces(data, size), 0)
    assert raised is bool(short)
    return b"".join(parts), length, short


def libtiff_packbits(raw):
    """libtiff's PackBitsDecode with room for all of it: a run cut short by the end is left out."""
    out, i = bytearray(), 0
    while i < len(raw):
        n = raw[i] - 256 if raw[i] >= 128 else raw[i]
        i += 1
        if n == -128:
            continue
        if n < 0:
            if i >= len(raw):
                break
            out += raw[i:i + 1] * (1 - n)
            i += 1
        elif len(raw) - i >= n + 1:
            out += raw[i:i + n + 1]
            i += n + 1
        else:
            break
    return bytes(out)


def lzw_inputs():
    rng = random.Random(59)
    smooth = (np.cumsum(np.random.default_rng(3).integers(-2, 3, 200_000)) % 256).astype(np.uint8).tobytes()
    return {"nothing": b"", "one byte": b"a", "every byte": bytes(range(256)) * 40,
            "random": bytes(rng.randrange(256) for _ in range(60_000)), "abab": b"ab" * 70_000,
            "zeros": bytes(300_000), "smooth": smooth}


@pytest.mark.parametrize("clear_every", [None, 1, 7, 300], ids=["full tables", "1", "7", "300"])
@pytest.mark.parametrize("what", list(lzw_inputs()))
def test_lzw_decodes_as_libtiff_writes_it(what, clear_every):
    """Every code width, a Clear at the full table and anywhere libtiff's ratio check may put one, an entry
    made at its own step (abab), long entries (zeros); read one byte at a time and in blocks."""
    data = lzw_inputs()[what]
    stream = tiffgen.lzw(data, clear_every)
    for size in (1, 3, 1 << 16):
        assert decoded(stream, size) == (data, len(data), ""), size


def test_lzw_ends_and_refusals_are_libtiffs():
    data = lzw_inputs()["smooth"][:50_000]
    stream = tiffgen.lzw(data)
    assert decoded(stream + b"\xff" * 100) == (data, len(data), "")        # past the End: nothing
    no_end = lzw_of_codes([256, 97, 98, 258, 99])                         # the bytes end: an End
    assert decoded(no_end) == (b"ababc", 5, "") and slow_lzw(no_end) == (b"ababc", "")
    assert decoded(lzw_of_codes([256, 256, 97, 256, 98, 257])) == (b"ab", 2, "")
    assert decoded(lzw_of_codes([257, 97])) == (b"", 0, "")
    # past the 4,096th entry libtiff 4.7 reads on, to its 5,119 places (codes of 12 bits name none of them)
    full = [256, 97, *range(258, 4096), *[97] * 1023, 256, 98, 257]
    assert decoded(lzw_of_codes(full))[:2] == (slow_lzw(lzw_of_codes(full))[0], len(slow_lzw(lzw_of_codes(full))[0]))
    # where libtiff stops: what came before the code is the strip's, and the reason is said
    stopped = {"no Clear first": ([97, 98, 257], b""),
               "a code not in the table yet": ([256, 97, 98, 260, 99, 257], b"ab"),
               "the same, the last code of its run": ([256, 97, 98, 300], b"ab"),
               "a table that starts with no byte": ([256, 97, 256, 300, 257], b"a"),
               "a table past libtiff's 5,119 places": ([256, 97, *range(258, 4096), *[97] * 1024, 257], None)}
    for why, (codes, before) in stopped.items():
        stream = lzw_of_codes(codes)
        want, libtiff_why = slow_lzw(stream)
        got, length, short = decoded(stream)
        assert libtiff_why and short and (got, length) == (want, len(want)), why
        assert before is None or got == before, why
    with pytest.raises(tiffraw.TiffRawError) as e:           # libtiff's LZW of before 1991
        tiffraw._lzw_length([b"\x00\x01\x02"], 0)
    assert not isinstance(e.value, tiffraw.TiffDamaged)


def test_lzw_against_the_reference_on_damaged_strips():
    """Bytes flipped and strips cut short: the same bytes as libtiff's rules, up to where both stop."""
    rng = random.Random(7)
    agreed = refused = 0
    for _ in range(300):
        data = bytes(rng.randrange(rng.choice([2, 16, 256])) for _ in range(rng.choice([10, 500, 5000])))
        stream = bytearray(tiffgen.lzw(data, rng.choice([None, 50])))
        for _ in range(rng.randrange(1, 4)):
            stream[rng.randrange(len(stream))] ^= 1 << rng.randrange(8)
        stream = bytes(stream[:rng.randrange(1, len(stream) + 1)])
        want, why = slow_lzw(stream)
        if stream[:1] == b"\0" and len(stream) > 1 and stream[1] & 1:
            continue                    # old-style: not read here
        got, length, short = decoded(stream, rng.choice([1, 5, 4096]))
        assert (got, length, bool(short)) == (want, len(want), bool(why))
        agreed += not why
        refused += bool(why)
    assert agreed > 50 and refused > 10


def test_packbits_as_libtiff_reads_it():
    rng = random.Random(3)
    for _ in range(500):
        raw = bytes(rng.randrange(256) for _ in range(rng.choice([0, 1, 2, 3, 40, 700])))
        want = libtiff_packbits(raw)
        for size in (1, 2, 64):
            assert b"".join(tiffraw._packbits_bytes(pieces(raw, size), 0)) == want
            assert tiffraw._packbits_length(pieces(raw, size), 0) == (len(want), "")


def test_the_decoders_against_imagecodecs():
    imagecodecs = pytest.importorskip("imagecodecs")
    rng = random.Random(11)
    for _ in range(60):
        data = bytes(rng.randrange(rng.choice([3, 256])) for _ in range(rng.choice([0, 9, 3000, 90_000])))
        assert decoded(imagecodecs.lzw_encode(data)) == (data, len(data), "")
        assert b"".join(tiffraw._packbits_bytes([imagecodecs.packbits_encode(data)], 0)) == data


# --- m1: page_fits decodes ------------------------------------------------------------------------------

HIDDEN = {
    "LZW, 8-bit gray": (rows_hidden(1, 8, compression=LZW, lzw="libtiff"),
                        "a strip holds 4096 bytes once decoded (LZW), and its rows 2048"),
    "LZW, 16-bit RGB, predictor": (rows_hidden(3, 16, compression=LZW, lzw="libtiff", predictor=2),
                                   "a strip holds 24576 bytes once decoded (LZW), and its rows 12288"),
    "LZW, 1-bit": (rows_hidden(1, 1, w=256, compression=LZW),
                   "a strip holds 2048 bytes once decoded (LZW), and its rows 1024"),
    "LZW, FillOrder 2": (rows_hidden(1, 8, compression=LZW, fill=2),
                         "a strip holds 4096 bytes once decoded (LZW), and its rows 2048"),
    "PackBits, 8-bit RGB": (rows_hidden(3, 8, compression=PACKBITS),
                            "a strip holds 12288 bytes once decoded (PackBits), and its rows 6144"),
    "Deflate, 8-bit gray": (rows_hidden(1, 8, compression=8),
                            "a strip holds 4096 bytes once decoded (Deflate), and its rows 2048"),
    "an LZW tile": (page(1, 8, tile=(64, 64), compression=LZW, lzw="libtiff", tags=[(257, 4, [32]), (323, 4, [32])]),
                    "a tile holds 4096 bytes once decoded (LZW), and its rows 2048"),
}

FIT = {
    "LZW, RGB, predictor, 3 strips": page(3, 8, rows=24, compression=LZW, lzw="libtiff", predictor=2),
    "LZW, 16-bit gray, big": page(1, 16, h=300, w=301, rows=300, compression=LZW, lzw="libtiff"),
    "PackBits, 16-bit RGB": page(3, 16, rows=10, compression=PACKBITS),
    "LZW, tiles past the edge": page(3, 8, h=70, w=100, tile=(64, 64), compression=LZW, lzw="libtiff"),
    "Deflate, predictor": page(3, 8, rows=7, compression=8, predictor=2),
}


@pytest.mark.parametrize("case", HIDDEN)
def test_page_fits_decodes_what_a_strip_holds(tmp_path, case):
    """dev25: [] -- the size of a compressed strip was never looked at."""
    p, why = HIDDEN[case]
    f = a_photo(tmp_path, page(1, 8), p)
    assert tiffraw.page_fits(str(f)) == [(1, why)]
    assert tiffraw.page_fits(str(f), decode=False) == []
    assert tw.written_wrong(str(f)) == wrong_line(why).replace("page 0", "page 1")
    assert tw.written_wrong(str(f), decode=False) == ""


@pytest.mark.parametrize("case", FIT)
def test_a_compressed_page_that_fits_is_not_named(tmp_path, case):
    f = a_photo(tmp_path, FIT[case], FIT[case])
    assert tiffraw.page_fits(str(f)) == [] and tw.written_wrong(str(f)) == ""


def test_a_tile_holds_more_than_its_rows_without_decoding(tmp_path):
    """An uncompressed tile is measured as an uncompressed strip is, in every mode."""
    f = a_photo(tmp_path, page(1, 8, tile=(64, 64), tags=[(257, 4, [32]), (323, 4, [32])]))
    assert tiffraw.page_fits(str(f), decode=False) == [(0, "a tile has 4096 bytes, and its rows 2048")]


def test_what_a_tile_holds_past_the_edge_is_not_judged(tmp_path):
    """The limit the docs state: a 64x64 tile on a page that says 64x32 is a tile whose lower half is
    padding, as every tiled file with another size has; ImageMagick leaves the rows of the tile before
    there. Not called unfit, decoded or not."""
    f = a_photo(tmp_path, page(1, 8, tile=(64, 64), tags=[(257, 4, [32])]),
                page(1, 8, tile=(64, 64), compression=LZW, tags=[(257, 4, [32])]))
    assert tiffraw.page_fits(str(f)) == []


def unfit_folder(tmp_path, jpeg=None):
    """The LZW and PackBits cases, each a photo of its own in the hostile folder, and one that fits."""
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True)
    cases = ["LZW, 8-bit gray", "LZW, 16-bit RGB, predictor", "PackBits, 8-bit RGB"]
    files = {}
    for i, case in enumerate([*cases, "fits"]):
        files[case] = folder / f"a [{i}] 50%off.tif"
        tiffgen.write(files[case], FIT["LZW, RGB, predictor, 3 strips"] if case == "fits" else HIDDEN[case][0])
        if jpeg:
            files[case].with_suffix(".jpg").write_bytes(jpeg.read_bytes())
    return files, folder, cases


@need_tools
@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry run"])
def test_mode_8_refuses_it(tmp_path, monkeypatch, capsys, dry):
    """dev25: `OK (LZW -> ZIP)`, and the rows only the strip held were in no file any more."""
    files, folder, cases = unfit_folder(tmp_path)
    before = {case: md5(f) for case, f in files.items()}
    rc, out = compress(folder, monkeypatch, capsys, 8, *(["--dry-run"] if dry else []))
    assert rc == 0, out
    for case in cases:
        assert f"SKIP (not rewritten - {wrong_line(HIDDEN[case][1])}) | {files[case].name}" in out, (case, out)
        assert md5(files[case]) == before[case], case
    assert f"{'DRY' if dry else 'OK'} (LZW -> ZIP) | {files['fits'].name}" in out, out


@need_tools
@pytest.mark.parametrize("how", ["mode 2 into the input folder", "mode 5 inside ZIP", "mode 2 elsewhere"])
def test_a_copy_mode_that_replaces_its_source_decodes(tmp_path, monkeypatch, capsys, how):
    """Round 59's B1: mode 2 with --output-dir on the input folder and mode 5 on a TIFF inside ZIP\\ write
    over the photo, with no copy kept. dev26 decoded in mode 8 only: `OK (LZW -> ZIP)`, the hidden rows in no
    file any more. They decode where the output replaces its source now (the rule of replaces_source); a
    copy written elsewhere does not (control: the photo stays as it is)."""
    p, why = HIDDEN["LZW, 8-bit gray"]
    root = tmp_path / FOLDER
    folder = root / "ZIP" if "mode 5" in how else root
    folder.mkdir(parents=True)
    f, fits = folder / PHOTO, folder / "b [2] fits.tif"
    tiffgen.write(f, p)
    tiffgen.write(fits, FIT["LZW, RGB, predictor, 3 strips"])
    before = md5(f)
    out_dir = tmp_path / "out 夏 [1]" if "elsewhere" in how else root
    args = ["--output-dir", str(out_dir)] if "mode 2" in how else []
    rc, out = compress(root, monkeypatch, capsys, 2 if "mode 2" in how else 5, *args)
    assert rc == 0, out
    assert md5(f) == before, out
    assert f"OK (LZW -> ZIP) | {fits.name}" in out, out
    if "elsewhere" in how:
        assert f"OK (LZW -> ZIP) | {f.name}" in out and (out_dir / f.name).is_file(), out
    else:
        assert f"SKIP (not rewritten - {wrong_line(why)}) | {f.name}" in out, out


def hidden_in(tmp_path, mode):
    """The hidden-rows LZW photo where `mode` takes it: (the folder to give compress, the photo, its args)."""
    root = tmp_path / FOLDER
    folder = root
    if mode in (6, 7):                  # these two look for an export folder
        folder = root / "_EXPORT" / next(p.default for p in cz.PARAMS if p.name == "export_tiff_subfolder")
    folder.mkdir(parents=True)
    tiffgen.write(folder / PHOTO, HIDDEN["LZW, 8-bit gray"][0])
    return root, folder / PHOTO, ["--output-dir", str(tmp_path / "out 夏 [1]")] if mode == 2 else []


@need_tools
@pytest.mark.parametrize("mode", range(10))
def test_the_dry_run_says_what_the_run_does(tmp_path, monkeypatch, capsys, mode):
    """The second fix pass of round 59 (its check's B1): bbd6e48's dry run of modes 0 and 9 decoded --
    with no temp sibling made, its write_dst IS the source -- and said `SKIP (not rewritten ...)` of a file
    the real run converts, `OK (LZW -> ZIP)`, keeping the original in OLD_TIFFs (and ten times slower on
    LZW). The dry run is the run's forecast, in every mode."""
    root, f, args = hidden_in(tmp_path, mode)
    before = md5(f)
    with monkeypatch.context() as m:
        if mode in (0, 9):              # they keep the original: never decoded, in the dry run either
            m.setattr(tiffraw, "_decoded_length", lambda *a: pytest.fail("decoded in a mode that keeps it"))
        rc, dry = compress(root, monkeypatch, capsys, mode, *args, "--dry-run")
    assert rc == 0 and md5(f) == before, dry
    rc, out = compress(root, monkeypatch, capsys, mode, *args)
    assert rc == 0, out
    line = next(ln for ln in out.splitlines() if f"| {PHOTO}" in ln and "] " in ln)
    status = line.split("] ", 1)[1].split(" | ")[0]
    want = status.replace("OK (", "DRY (", 1) if status.startswith("OK (") else status
    assert f"{want} | {PHOTO}" in dry, (status, dry)
    assert status.startswith("SKIP (not rewritten") is (mode == 8), status


@need_tools
def test_mode_0_keeps_the_original_and_delete_old_tiffs_keeps_it(tmp_path, monkeypatch, capsys):
    """Mode 0 does not decode (it keeps the original). dev25's Delete OLD_TIFFs then said `[OK]` and deleted
    the backup, the only file with the lower rows; it decodes it now, and keeps it (WRONG_COPY), and so does
    Restore."""
    files, folder, cases = unfit_folder(tmp_path)
    before = {case: md5(f) for case, f in files.items()}
    rc, out = compress(folder, monkeypatch, capsys, 0)
    assert rc == 0, out
    backups = {case: folder / "OLD_TIFFs" / f.name for case, f in files.items()}
    for case in cases:
        what = "PackBits" if "PackBits" in case else "LZW"
        assert f"OK ({what} -> ZIP) | {files[case].name}" in out, (case, out)
        assert md5(backups[case]) == before[case], case
    capsys.readouterr()
    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    for case in cases:
        assert backups[case].is_file() and md5(backups[case]) == before[case], (case, out)
        assert f"WRONG_COPY ({wrong_line(HIDDEN[case][1])}: the copy may not be all of it)" in out, (case, out)
    assert not backups["fits"].exists(), out
    copies = {case: md5(files[case]) for case in cases}
    restore_all(folder, monkeypatch)
    out = capsys.readouterr().out
    for case in cases:
        assert (md5(backups[case]), md5(files[case])) == (before[case], copies[case]), (case, out)
    assert "KEPT (both files; WRONG_COPY (page 0 does not fit" in out, out


@need_tools
@pytest.mark.parametrize("output_dir", [False, True], ids=["in place", "output dir"])
def test_copy_exif_zips_it_only_beside_the_original(tmp_path, output_dir):
    """In place the ZIP would take the photo's place: dev25's OK+ZIP held what the header says. With
    --output-dir the original stays where it is, and the ZIP is made as in mode 0."""
    files, folder, cases = unfit_folder(tmp_path, make_jpeg(tmp_path / "j.jpg", tmp_path / "plain"))
    before = {case: md5(f) for case, f in files.items()}
    out_dir = tmp_path / "out 夏 [1]"
    args = ["--input-dir", folder, "--compress-zip", *(["--output-dir", out_dir] if output_dir else [])]
    rc, out = run_backend(LANES[1], COPY_EXIF, args, tmp_path)
    assert rc == 0, out[-3000:]
    for case in cases:
        f = files[case]
        if output_dir:
            assert f"OK+ZIP | {f.name}" in out and md5(f) == before[case], (case, out[-3000:])
        else:
            assert f"OK+SKIP-ZIP ({wrong_line(HIDDEN[case][1])})" in out, (case, out[-3000:])
            assert b"FUJIFILM" in f.read_bytes(), case
            assert tiffraw.page_numbers(str(f), (259,))[0][259][0] in (LZW, PACKBITS), case


# --- m1: the second witness reads LZW and PackBits ------------------------------------------------------

def test_the_second_witness_reads_lzw_and_packbits(tmp_path):
    """dev25: (None, "the original: compression 5"), and the padded conversion of such a scan was
    ImageMagick's word alone."""
    old, new = tmp_path / "old.tif", tmp_path / "new.tif"
    for how in ({"compression": LZW, "lzw": "libtiff"}, {"compression": LZW, "lzw": "libtiff", "predictor": 2},
                {"compression": LZW}, {"compression": PACKBITS}):
        p = padded(rows=10, **how)
        tiffgen.write(old, p)
        tiffgen.write(new, tiffgen.page(p["planes"] // 257, RGB, bits=8, rows=10, compression=8))
        assert tuple(tiffraw.compare_samples(str(old), str(new))[0]) == (True, ""), how
        other = p["planes"] // 257
        other[1, 5, 7] ^= 1
        tiffgen.write(new, tiffgen.page(other, RGB, bits=8, rows=10, compression=8))
        assert tuple(tiffraw.compare_samples(str(old), str(new))[0]) == (False, "a sample differs"), how
    hidden = padded(rows=eight(3).shape[1], compression=LZW, lzw="libtiff",
                    tags=[(257, 4, [20]), (278, 4, [20])])
    tiffgen.write(old, hidden)
    tiffgen.write(new, tiffgen.page(hidden["planes"][:, :20] // 257, RGB, bits=8, rows=20, compression=8))
    with pytest.raises(tiffraw.TiffDamaged):
        tiffraw.compare_samples(str(old), str(new))
    tiffgen.write(old, padded(rows=10, compression=LZW))
    b = bytearray(old.read_bytes())
    at = struct.unpack_from("<I", b, entry_of(b, 0, 273) + 8)[0]
    first = struct.unpack_from("<I", b, at)[0]
    b[first:first + 2] = b"\x00\x01"                   # the old-style LZW starts so
    old.write_bytes(b)
    assert tuple(tiffraw.compare_samples(str(old), str(new))[0]) == (None, "the original: the old-style LZW")


def strip_longer(path, index, extra, keep=None, bad_end=False):
    """Strip `index` of page 0 (LZW) decoded, its first `keep` bytes (all) and `extra` bytes after them,
    written again at the end of the file; `bad_end`: ending with a code not in the table, no End."""
    b = bytearray(path.read_bytes())
    where = []                          # of the offset and the size: in the entry (one strip) or a table
    for code in (273, 279):
        e = entry_of(b, 0, code)
        one = struct.unpack_from("<HHI", b, e)[2] == 1
        where.append(e + 8 if one else struct.unpack_from("<I", b, e + 8)[0] + 4 * index)
    at, count = (struct.unpack_from("<I", b, w)[0] for w in where)
    data, why = slow_lzw(bytes(b[at:at + count]))
    assert not why and data
    new = tiffgen.lzw(data[:keep] + extra, bad_end=bad_end)
    struct.pack_into("<I", b, where[0], len(b))
    struct.pack_into("<I", b, where[1], len(new))
    path.write_bytes(bytes(b + new))


def test_a_writers_few_bytes_more_are_no_samples(tmp_path):
    """WinPhoto, a real scan of the owner's: two of its 3,859 LZW strips decode to 5 and 6 bytes more than
    their row, and libtiff reads the row. The second witness read the strip as Deflate is read and called
    the file damaged; it reads it as libtiff does, as page_fits judges it. More rows than that are damage."""
    old, new = tmp_path / "old [1] 夏.tif", tmp_path / "new.tif"
    p = padded(rows=1, compression=LZW, lzw="libtiff")
    tiffgen.write(old, p)
    tiffgen.write(new, tiffgen.page(p["planes"] // 257, RGB, bits=8, rows=1, compression=8))
    strip_longer(old, 7, b"\x12\x34\x56\x78\x9a\xbc")
    strip_longer(old, 9, bytes(1000))                           # zeros: a writer's padding
    assert tiffraw.page_fits(str(old)) == []
    assert tuple(tiffraw.compare_samples(str(old), str(new))[0]) == (True, "")
    strip_longer(old, 11, (bytes(range(256)) * 4)[:4 * 246])     # four rows more
    assert tiffraw.page_fits(str(old)) == [(0, "a strip holds 1230 bytes once decoded (LZW), and its rows 246")]
    with pytest.raises(tiffraw.TiffDamaged):
        tiffraw.compare_samples(str(old), str(new))


def test_a_bad_code_past_the_rows_is_libtiffs_end(tmp_path):
    """Round 59's m2: VueScan ended a strip of a real scan with a code not in its table, right after its
    rows; libtiff decodes the rows and never meets it. dev26 refused the whole strip: the second witness
    called a padded photo damaged (`FAILED ... an LZW code that is not in its table yet`), and page_fits
    gave no answer, so rows hidden before such a code went unseen. Decoded up to the code now: past the
    rows it ends the strip; inside them the strip cannot be read, by libtiff either."""
    old, new = tmp_path / "old [1] 夏.tif", tmp_path / "new.tif"
    p = padded(rows=1, compression=LZW, lzw="libtiff")
    tiffgen.write(new, tiffgen.page(p["planes"] // 257, RGB, bits=8, rows=1, compression=8))
    tiffgen.write(old, p)
    strip_longer(old, 5, b"", bad_end=True)                       # VueScan: the rows, then the code
    assert tiffraw.page_fits(str(old)) == []
    assert tuple(tiffraw.compare_samples(str(old), str(new))[0]) == (True, "")
    tiffgen.write(old, p)
    strip_longer(old, 5, b"", keep=100, bad_end=True)            # the code inside the rows
    assert tiffraw.page_fits(str(old)) == []                      # no answer: nobody reads that strip
    with pytest.raises(tiffraw.TiffDamaged):
        tiffraw.compare_samples(str(old), str(new))
    f = a_photo(tmp_path, rows_hidden(1, 8, compression=LZW, lzw="libtiff"))
    strip_longer(f, 0, b"", bad_end=True)                          # 32 rows hidden, then the code
    assert tiffraw.page_fits(str(f)) == [(0, "a strip holds 4096 bytes once decoded (LZW), and its rows 2048")]


def test_rows_past_a_full_table_are_seen(tmp_path):
    """The second fix pass of round 59 (its check's m1): a strip with no Clear at the full table, its
    hidden rows after the 4,096th entry. libtiff 4.7 reads them (its table has 5,119 places); bbd6e48
    stopped at 4,096, judged the strip short of its rows and gave no answer, and mode 8 rewrote the photo."""
    data = samples(1, 128, 64, 8)
    f = a_photo(tmp_path, page(1, 8, h=128, rows=128, compression=LZW, lzw="past full",
                               tags=[(257, 4, [100]), (278, 4, [100])]))
    assert tiffraw.page_fits(str(f)) == [(0, "a strip holds 8192 bytes once decoded (LZW), and its rows 6400")]
    stream = tiffgen.lzw(data.astype("uint8").tobytes(), past_full=True)
    assert decoded(stream) == (data.astype("uint8").tobytes(), 8192, "")
    assert len(slow_lzw(stream)[0]) == 8192
    whole = a_photo(tmp_path / "w", page(1, 8, h=128, rows=128, compression=LZW, lzw="past full"))
    assert tiffraw.page_fits(str(whole)) == []


def last_strip_whole(**kw):
    """100 rows in strips of 64: the last one holds 64 rows where the page needs 36."""
    return page(1, 8, h=128, rows=64, tags=[(257, 4, [100])], **kw)


LIMITS = {
    "the last strip holds a whole strip": last_strip_whole(compression=LZW, lzw="libtiff"),
    "the same, uncompressed": last_strip_whole(),
    "99 rows and 1 byte more in a strip of 100": None,
    "fewer than 512 bytes more": None,
    "rows of zeros": None,
}


@pytest.mark.parametrize("case", LIMITS)
def test_the_limits_the_docs_name(tmp_path, case):
    """What page_fits does not see, decoded or not, as the docs say (round 59's m1): the rows of a last
    strip, up to a whole strip, past the picture; an excess that is no whole number of rows or channels
    and smaller than the strip (and than 4 KiB); fewer than 512 bytes; bytes that are all 0."""
    f = tmp_path / FOLDER / PHOTO
    if LIMITS[case] is not None:
        a_photo(tmp_path, LIMITS[case])
    else:
        rows = {"99 rows and 1 byte more in a strip of 100": (100, 99 * 64 + 1),
                "fewer than 512 bytes more": (32, 500), "rows of zeros": (32, 32 * 64)}[case][0]
        more = {"99 rows and 1 byte more in a strip of 100": 99 * 64 + 1, "fewer than 512 bytes more": 500,
                "rows of zeros": 32 * 64}[case]
        a_photo(tmp_path, page(1, 8, h=rows, rows=rows, compression=LZW, lzw="libtiff"))
        extra = bytes(more) if case == "rows of zeros" else (bytes(range(1, 256)) * 30)[:more]
        strip_longer(f, 0, extra)
    assert tiffraw.page_fits(str(f)) == [] and tw.written_wrong(str(f)) == ""


@need_tools
def test_delete_old_tiffs_says_how_far_it_is(tmp_path, monkeypatch, capsys):
    """Round 59's m3: every LZW backup is decoded before it may go, in Python, and the purge printed
    nothing until the end (4 pairs of a real 61.5 MiB scan: 22 s of silence). It says what it decodes,
    and a line every so many pairs."""
    folder = tmp_path / FOLDER
    folder.mkdir(parents=True)
    for i in range(3):
        tiffgen.write(folder / f"a [{i}] 50%off.tif", FIT["LZW, RGB, predictor, 3 strips"])
    rc, out = compress(folder, monkeypatch, capsys, 0)
    assert rc == 0 and out.count("OK (LZW -> ZIP)") == 3, out
    monkeypatch.setattr(ct, "_PURGE_PROGRESS_EVERY", 1)
    capsys.readouterr()
    assert purge(monkeypatch, folder) is True
    out = capsys.readouterr().out
    assert "Comparing 3 pair(s) -- " in out and "of LZW or PackBits backups, each decoded to its end" in out, out
    assert "  1/3 pairs compared in " in out and "  2/3 pairs compared in " in out, out


# --- m2: what libtiff reads whole fits ---------------------------------------------------------------------

def four_bits_values(**kw):
    return page(3, 8, rows=16, tags=[(258, 3, [8, 8, 8, 8])], **kw)


def gray_of_three(**kw):
    """Says gray, one sample, and its BitsPerSample has three values: its strips hold three."""
    return page(3, 8, h=12, w=16, tags=[(262, 3, [1]), (277, 3, [1])], **kw)


def padded_strips(path, w, pad, fill=0):
    """Uncompressed gray, one row a strip, each strip's size rounded up to `pad` with `fill` bytes."""
    rows = np.random.default_rng(w).integers(0, 256, (8, w), dtype=np.uint8)
    data, offsets, counts = bytearray(b"II*\0\0\0\0\0"), [], []
    for row in rows:
        offsets.append(len(data))
        counts.append(-(-w // pad) * pad)
        data += row.tobytes() + bytes([fill]) * (counts[-1] - w)
    entries = sorted([(256, 4, 1, w), (257, 4, 1, 8), (258, 3, 1, 8), (259, 3, 1, 1), (262, 3, 1, 1),
                      (277, 3, 1, 1), (278, 4, 1, 1)])
    ifd = len(data)
    tables = ifd + 2 + 12 * (len(entries) + 2) + 4
    entries = sorted(entries + [(273, 4, 8, tables), (279, 4, 8, tables + 32)])
    data += struct.pack("<H", len(entries)) + b"".join(struct.pack("<HHII", *e) for e in entries) + bytes(4)
    data += struct.pack("<8I", *offsets) + struct.pack("<8I", *counts)
    struct.pack_into("<I", data, 4, ifd)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(bytes(data))
    return path


def fifth_strip(path, last=None):
    """Four strips, and a table of five: the 5th entry repeats the 4th, or is `last` (offset, size)."""
    tiffgen.write(path, page(1, 8, rows=16))
    b = bytearray(path.read_bytes())
    for i, code in enumerate((273, 279)):
        e = entry_of(b, 0, code)
        _code, typ, count, at = struct.unpack_from("<HHII", b, e)
        table = list(struct.unpack_from(f"<{count}I", b, at))
        extra = table[-1] if last is None else last[i]
        struct.pack_into("<II", b, e + 4, count + 1, len(b))
        b += struct.pack(f"<{count + 1}I", *table, extra)
    path.write_bytes(b)
    return path


def test_what_libtiff_reads_whole_fits(tmp_path):
    """dev25: unfit, all three (round 58's quirks.py)."""
    assert tiffraw.page_fits(str(a_photo(tmp_path, four_bits_values()))) == []
    assert tiffraw.page_fits(str(padded_strips(tmp_path / FOLDER / "pad 4k.tif", 1024, 4096))) == []
    assert tiffraw.page_fits(str(fifth_strip(tmp_path / FOLDER / "fifth.tif"))) == []
    assert tiffraw.page_fits(str(fifth_strip(tmp_path / FOLDER / "empty fifth.tif", (12345, 0)))) == []


def test_what_hides_samples_still_does_not_fit(tmp_path):
    """The same shapes where the bytes the reader leaves are samples: more channels than the page says,
    padding that is not 0, a 5th strip of its own."""
    lzw4 = a_photo(tmp_path, four_bits_values(compression=LZW, lzw="libtiff"), name="lzw four.tif")
    assert tiffraw.page_fits(str(lzw4)) == []
    assert tiffraw.page_fits(str(lzw4), decode=False) == [
        (0, "it says 3 sample(s) per pixel, and gives the depth of 4")]        # not measured: as dev25
    for kw in ({}, {"compression": LZW}):
        f = a_photo(tmp_path, gray_of_three(**kw), name=f"three {len(kw)}.tif")
        assert tiffraw.page_fits(str(f)) == [(0, "it says 1 sample(s) per pixel, and gives the depth of 3")]
    f = padded_strips(tmp_path / FOLDER / "pad 4k 1.tif", 1024, 4096, fill=1)
    assert tiffraw.page_fits(str(f)) == [(0, "a strip has 4096 bytes, and its rows 1024")]
    f = fifth_strip(tmp_path / FOLDER / "own fifth.tif", (16, 1024))
    assert tiffraw.page_fits(str(f)) == [(0, "it has 5 strips for 4")]


@need_tools
def test_compress_no_longer_calls_them_unfit(tmp_path, monkeypatch, capsys):
    """dev25: `SKIP (not rewritten - page 0 does not fit its samples ...)` for each. Now the other gates
    judge them: the one with four values comes back with three (the layout gate refuses it), exiftool
    cannot make the metadata container of the hand-made 4 KiB one; the fifth entry is rewritten."""
    folder = tmp_path / FOLDER
    a_photo(tmp_path, four_bits_values(), name="a [1] four.tif")
    padded_strips(folder / "b [2] 4k.tif", 1024, 4096)
    fifth_strip(folder / "c [3] fifth.tif")
    rc, out = compress(folder, monkeypatch, capsys, 0)
    assert "does not fit its samples" not in out, out
    assert "ERROR (sample layout changed: rgb/3/8,8,8,8/1/ - output dropped, original untouched) | a [1] four.tif" \
        in out, out
    assert f"OK (Uncompressed -> ZIP) | c [3] fifth.tif" in out, out


# --- m3: the preset's report ---------------------------------------------------------------------------

@need_tools
def test_the_report_says_once_what_this_run_set_aside(tmp_path, monkeypatch, capsys, no_age):
    """dev25: "WARNING: Set aside 1 file ... a [1] 50%off.tif ..." and, a line later, "NOTE: 1 file(s) set
    aside by an earlier run (*.leftover)" -- the same file, set aside seconds before beside a photo this run
    does not convert. What an earlier run set aside is still said."""
    f, b, _left = converted_folder(tmp_path)
    tiffgen.write(f.with_name(f.name + "_exiftool_tmp"), padded())
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0, out
    (log,) = (tmp_path / "work" / "Logs" / "convert_tiff").glob("diagnose_*.log")
    report = log.read_text(encoding="utf-8")
    assert f"WARNING: Set aside 1 file another exiftool left next to {f}" in report, report
    assert "set aside by an earlier run" not in report and "set aside by an earlier run" not in out, report
    # the next run (nothing left to convert, the sweeps run): that file is an earlier run's now
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "NOTE: 1 file(s) set aside by an earlier run (*.leftover)" in out, out
