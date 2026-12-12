"""Audit round 37 (3.4.0-dev3, R2 part 2 of the audit fixes): what the gates see of the file
they let take a photo's place, end to end with the real tools.

37.1 The copy proof: `tw.zip_integrity` inflates every Deflate strip to its end
     (tiffraw.check_deflate) before the decode. A strip damaged in its middle still decodes
     (`magick <file> null:` exits 0, with other pixels), and modes 0/9 land a copy -- and
     archive its original -- on that gate alone.
37.2 The sample format: ImageMagick 7.1.2 writes a signed int16 page as unsigned and a uint32
     page as float, with the same class, samples and bits; its compare calls them identical.
     The layout gate now compares SampleFormat: such a file is refused, the original stays.
37.3 The thumbnail page: with --generate-thumbnail only the page count and page 0 were
     checked; page 1 must be the reduced page this run wrote (SubfileType 1, no side larger
     than --thumb-size), read with tiffraw.

Every fixture in a hostile folder (Japanese, [ ], a space, parentheses; with and without '%'),
written under a plain name and renamed. Read back with tifffile and exiftool called directly.
"""

import hashlib
import os
import shutil
import struct
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
pytestmark = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")

ROUTES = {"pct": "190815_Film_伊豆沼_夏 [FINAL] 100%off %d",
          "plain": "190815_Film_伊豆沼_夏 [FINAL] (x)"}
VICTIM = "0014_14 (2).tif"


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def exif(path, *args) -> str:
    data = ("\n".join(["-charset", "filename=utf8", *[str(a) for a in args], str(path)]) + "\n")
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"),
                       capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace").strip()


def result_lines(out):
    lines = []
    for ln in out.splitlines():
        if not any(f" | {k} | " in ln for k in ("INFO", "WARN", "ERROR")):
            continue
        text = ln.split(" | ", 2)[-1]
        if text.startswith("[") and "] " in text:
            text = text.split("] ", 1)[1]
        if text.startswith(("OK", "WARN (", "ERROR (", "SKIP (")):
            lines.append(text)
    return lines


def make_tiff(folder: Path, array, photometric, byteorder="<", name=VICTIM):
    """`array` written by tifffile, uncompressed, under a plain name, then renamed into the
    hostile `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent.parent / f"_plain_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    tmp = plain / "src.tif"
    tifffile.imwrite(str(tmp), array, photometric=photometric, byteorder=byteorder,
                     metadata=None, software="scanner 1.0")
    final = folder / name
    os.replace(tmp, final)
    shutil.rmtree(plain, ignore_errors=True)
    return final


def compressible_rgb16(seed=6):
    rng = np.random.default_rng(seed)
    return (rng.integers(0, 4, size=(96, 128, 3)) * 1000).astype(np.uint16)


def run_compress(capsys, monkeypatch, cwd, mode, folder, *extra):
    monkeypatch.chdir(cwd)
    args = ["--mode", mode, "--input-dir", str(folder), "--no-safe-mode", "--force-sequential"]
    if mode == "8":
        stg = Path(cwd) / "stg [x] 伊豆"
        stg.mkdir(exist_ok=True)
        args += ["--staging-dir", str(stg)]
    rc = cz.main(args + [str(a) for a in extra])
    out = capsys.readouterr().out
    return rc, out, result_lines(out)


def _sabotage_after_finish(monkeypatch, sabotage):
    real = tw.finish_written_tiff

    def wrapped(dst, *a, **k):
        done = real(dst, *a, **k)
        sabotage(dst)
        return done
    monkeypatch.setattr(tw, "finish_written_tiff", wrapped)


# --- 37.1: a strip damaged in its middle ----------------------------------------------------------

def damage_that_still_decodes(path, scratch: Path):
    """Flip one byte of page 0's first strip where `magick <file> null:` still exits 0 and
    tiffraw.check_deflate refuses. Tried on a plain-named copy (the probe is the real tool,
    called directly), then written back. Returns the position, or None when no position of
    the list does both."""
    with tifffile.TiffFile(str(path)) as tf:
        off, count = tf.pages[0].dataoffsets[0], tf.pages[0].databytecounts[0]
    original = Path(path).read_bytes()
    probe = scratch / "probe.tif"
    for frac in (0.5, 0.45, 0.55, 0.4, 0.6, 0.35, 0.65, 0.3, 0.7, 0.25):
        at = off + int(count * frac)
        data = bytearray(original)
        data[at] ^= 0xFF
        probe.write_bytes(bytes(data))
        decodes = subprocess.run(["magick", str(probe), "null:"], capture_output=True,
                                 timeout=120).returncode == 0
        try:
            tiffraw.check_deflate(str(probe))
            refused = False
        except tiffraw.TiffRawError:
            refused = True
        if decodes and refused:
            Path(path).write_bytes(bytes(data))
            return at
    return None


@pytest.mark.parametrize("route", ["pct", "plain"])
@pytest.mark.parametrize("mode", ["9", "8"])
def test_a_copy_with_a_damaged_strip_never_takes_the_photos_place(tmp_path, monkeypatch,
                                                                  capsys, route, mode):
    folder = tmp_path / ROUTES[route] / "NORITSU"
    victim = make_tiff(folder, compressible_rgb16(), "rgb")
    original = md5(victim)
    scratch = tmp_path / "scratch"
    scratch.mkdir()
    damaged = []
    _sabotage_after_finish(monkeypatch, lambda dst: damaged.append(
        damage_that_still_decodes(dst, scratch)))
    rc, out, lines = run_compress(capsys, monkeypatch, tmp_path, mode, folder.parent)
    assert damaged and damaged[0] is not None, "the fixture: a damage the decode passes"
    assert rc == 1, out
    assert lines == [f"ERROR (ZIP integrity check failed - source preserved) | {VICTIM}"], out
    assert md5(victim) == original
    assert not (folder / "OLD_TIFFs").exists(), "an original archived for a damaged copy"
    assert [n for n in os.listdir(folder) if n != VICTIM] == [], os.listdir(folder)


def test_zip_integrity_on_the_real_tools(tmp_path):
    """The gate itself: a ZIP magick wrote passes; the same with one byte flipped where the
    decode still passes is refused; a file magick wrote without compression is refused (the
    main image of a file written as ZIP is Deflate)."""
    folder = tmp_path / ROUTES["pct"] / "NORITSU"
    victim = make_tiff(folder, compressible_rgb16(), "rgb", byteorder=">")
    plain = tmp_path / "plain"
    plain.mkdir()
    z = plain / "z.tif"
    subprocess.run(["magick", str(victim), "-compress", "zip", str(z)], check=True, timeout=120)
    hostile = folder / "z 伊豆 [1] (a).tif"
    os.replace(z, hostile)
    assert tw.zip_integrity(str(hostile)) is True
    damaged = folder / "damaged [x].tif"
    shutil.copyfile(hostile, damaged)
    assert damage_that_still_decodes(damaged, plain) is not None
    assert tw.zip_integrity(str(damaged)) is False
    assert tw.zip_integrity(str(victim)) is False, "uncompressed: not a ZIP this run wrote"


# --- 37.2: the sample format --------------------------------------------------------------------

def _format_cases():
    rng = np.random.default_rng(2)
    return {
        "float32-rgb": (rng.random((32, 40, 3), dtype=np.float32), "rgb"),
        "float32-gray": (rng.random((32, 40), dtype=np.float32), "minisblack"),
        "int16-gray": (rng.integers(-30000, 30000, (32, 40)).astype(np.int16), "minisblack"),
        "int16-rgb": (rng.integers(-30000, 30000, (32, 40, 3)).astype(np.int16), "rgb"),
        "uint32-gray": (rng.integers(0, 2 ** 32 - 1, (32, 40), dtype=np.uint64).astype(np.uint32),
                        "minisblack"),
        "int8-gray": (rng.integers(-120, 120, (32, 40)).astype(np.int8), "minisblack"),
        "float16-rgb": (rng.random((32, 40, 3)).astype(np.float16), "rgb"),
    }


FORMATS = _format_cases()
#: what ImageMagick 7.1.2-27 Q16-HDRI does with each (measured 07/12/2026): float32 keeps its
#: format; signed int8/int16 come out unsigned, uint32 comes out float, float16 comes out uint16
#: -- refused.
REFUSED = {"int16-gray", "int16-rgb", "uint32-gray", "int8-gray", "float16-rgb"}
#: floating-point samples are never rewritten since audit round 46 (D-2, owner's answer Q10):
#: ImageMagick rounds float32 samples by one ulp here and there, and its compare cannot see it.
FLOAT = {"float32-rgb", "float32-gray", "float16-rgb"}
#: whole numbers of more than 23 bits neither, since audit round 55's fix pass (an ERROR before).
DEEP = {"uint32-gray"}


def sample_format(path):
    with tifffile.TiffFile(str(path)) as tf:
        return [str(p.dtype) for p in tf.pages]


@pytest.mark.parametrize("byteorder", ["<", ">"], ids=["II", "MM"])
@pytest.mark.parametrize("case", list(FORMATS))
@pytest.mark.parametrize("mode", ["9", "8"])
def test_a_rewrite_keeps_the_sample_format_or_is_refused(tmp_path, monkeypatch, capsys, mode,
                                                         case, byteorder):
    array, photometric = FORMATS[case]
    folder = tmp_path / ROUTES["plain"] / "NORITSU"
    victim = make_tiff(folder, array, photometric, byteorder=byteorder)
    original = md5(victim)
    before = sample_format(victim)
    rc, out, lines = run_compress(capsys, monkeypatch, tmp_path, mode, folder.parent)
    assert len(lines) == 1, out
    if case in FLOAT | DEEP:
        why = ("floating-point samples: ImageMagick would round them" if case in FLOAT else
               "page 0 has 32 bits per sample: ImageMagick keeps 23 of them and writes the values changed")
        assert rc == 0 and lines[0].startswith(f"SKIP (not rewritten - {why}) | "), out
        assert md5(victim) == original and not (folder / "OLD_TIFFs").exists()
        assert [n for n in os.listdir(folder) if n != VICTIM] == []
        return
    if lines[0].startswith("OK"):
        assert case not in REFUSED, f"ImageMagick changed its behaviour: {out}"
        assert rc == 0 and sample_format(victim) == before, "OK with another sample format"
        assert exif(victim, "-s3", "-IFD0:Compression") == "Adobe Deflate"
        return
    assert case in REFUSED, out
    assert rc == 1 and lines[0].startswith("ERROR (sample layout changed: "), out
    assert md5(victim) == original and not (folder / "OLD_TIFFs").exists()
    assert [n for n in os.listdir(folder) if n != VICTIM] == []


def test_the_layout_reads_the_sample_format(tmp_path):
    """tw.tiff_sample_layout and the wizard's mirror read SampleFormat (absent = 1)."""
    from tiff_workflow import wizard as wz
    folder = tmp_path / ROUTES["pct"] / "NORITSU"
    signed = make_tiff(folder, FORMATS["int16-rgb"][0], "rgb", byteorder=">", name="s (1).tif")
    floats = make_tiff(folder, FORMATS["float32-gray"][0], "minisblack", name="f (1).tif")
    plain = make_tiff(folder, compressible_rgb16(), "rgb", name="u (1).tif")
    assert tw.tiff_sample_layout(str(signed)) == ["rgb/3/16,16,16/2/"]
    assert tw.tiff_sample_layout(str(floats)) == ["gray/1/32/3/"]
    assert tw.tiff_sample_layout(str(plain)) == ["rgb/3/16,16,16/1/"]
    s, u = wz._tiff_sample_layout(signed), wz._tiff_sample_layout(plain)
    assert s[0]["fmt"] == "2" and u[0]["fmt"] == "1"
    assert wz._sample_layout_diff(s, u) == "page 0 fmt 2 -> 1"
    assert wz._sample_layout_diff(s, u, compare_bits=False) == "page 0 fmt 2 -> 1", \
        "the padded conversion compares the format too"
    assert wz._magick_keep_type_args(s) == ["-type", "TrueColor"]


# --- 37.3: the thumbnail page -------------------------------------------------------------------

def _set_page1_subfiletype(path, value):
    s = tiffraw.read_structure(str(path))
    tag = s.pages[1].tags[254]
    with open(path, "r+b") as f:
        f.seek(tag.offset)
        f.write(struct.pack(s.byteorder + "I", value))


@pytest.mark.parametrize("route", ["pct", "plain"])
@pytest.mark.parametrize("sabotage", [None, "page1-not-reduced"])
def test_mode8_with_a_thumbnail_checks_the_page_it_wrote(tmp_path, monkeypatch, capsys, route,
                                                         sabotage):
    folder = tmp_path / ROUTES[route] / "NORITSU"
    victim = make_tiff(folder, compressible_rgb16(), "rgb")
    original = md5(victim)
    if sabotage:
        _sabotage_after_finish(monkeypatch, lambda dst: _set_page1_subfiletype(dst, 2))
    rc, out, lines = run_compress(capsys, monkeypatch, tmp_path, "8", folder.parent,
                                  "--generate-thumbnail", "--thumb-size", "40")
    if sabotage is None:
        assert rc == 0 and lines == [f"OK (Uncompressed -> ZIP) | {VICTIM}"], out
        with tifffile.TiffFile(str(victim)) as tf:
            assert len(tf.pages) == 2
            thumb = tf.pages[1]
            assert int(thumb.tags[254].value) == 1 and max(thumb.shape[:2]) <= 40
        return
    assert rc == 1, out
    assert lines == [f"ERROR (thumbnail page not as written: page 1 SubfileType 2, not 1 - "
                     f"output dropped, original untouched) | {VICTIM}"], out
    assert md5(victim) == original


# --- checker S-2: --recompress-zip on a signed ZIP stays the SKIP it was -------------------------

@pytest.mark.parametrize("mode", ["9", "8"])
def test_recompress_zip_skips_a_signed_zip_it_could_not_keep(tmp_path, monkeypatch, capsys, mode):
    """A ZIP without a predictor holding signed int16 samples: dev2 said `SKIP (no gain ...)`,
    rc 0; dev3 wrote it, then the layout gate refused it -- ERROR, rc 1, on every run of a
    preset. It is not a candidate: the SKIP of an already compressed file, nothing written."""
    folder = tmp_path / ROUTES["pct"] / "NORITSU"
    folder.mkdir(parents=True)
    ramp = (np.add.outer(np.arange(96), np.arange(128)) * 40 - 8000).astype(np.int16)
    plain = tmp_path / "_plain"
    plain.mkdir()
    tifffile.imwrite(str(plain / "src.tif"), ramp, photometric="minisblack", compression="zlib",
                     predictor=False, metadata=None, software="scanner 1.0")
    victim = folder / VICTIM
    os.replace(plain / "src.tif", victim)
    assert exif(victim, "-s3", "-IFD0:SampleFormat") == "Signed"
    original = md5(victim)
    rc, out, lines = run_compress(capsys, monkeypatch, tmp_path, mode, folder.parent,
                                  "--recompress-zip", "--recompress-min-saving", "0")
    assert rc == 0 and len(lines) == 1 and lines[0].startswith("SKIP ("), out
    assert md5(victim) == original and not (folder / "OLD_TIFFs").exists()
    assert sorted(os.listdir(folder)) == [VICTIM]
