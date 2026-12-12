"""Audit round 36 (3.4.0-dev2, R2 of the audit fixes): a rewritten TIFF carries everything its
source had, and an independent comparator proves it.

2. The metadata copy leaves out what ImageMagick carried exactly (the XMP packet, the ICC
   profiles, the IPTC datasets, the Photoshop resources), copies the rest BY VALUE, appends
   the History entry after the source's, and deletes what the writers invented
   (PrimaryChromaticities/WhitePoint, ColorSpace) when the source did not have it.
3. The page tags neither tool carries (private tags, a mask page's Software, the trailing
   spaces of a scanner's Model) are appended byte for byte; what cannot be (a type-13 tag) is
   a SKIP where the original is replaced and a WARN where it is kept.
4. tiff_metadata_diff, the gate: one difference of each kind refuses a mode-8 rewrite and the
   original stays.
8. A tool's message is judged without the paths in it (copy-exif in a folder called "Error
   opening file"), and the '%' route (the MIE container) carries what the direct one does.

Real ImageMagick and exiftool, every fixture in a hostile folder (Japanese, [ ], a space,
parentheses; with and without '%'), written under a plain name and renamed. Read back with
tifffile and exiftool called directly -- never with the project's own functions.
"""

import hashlib
import json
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
from backends import backend_cmd  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
pytestmark = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")

ROUTES = {"pct": "190815_Film_伊豆沼_夏 [FINAL] 100%off %d",
          "plain": "190815_Film_伊豆沼_夏 [FINAL] (x)"}
VICTIM = "0014_14 (2).tif"
SRGB_ICC = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "spool" / \
    "drivers" / "color" / "sRGB Color Space Profile.icm"

AREA = ('<rdf:li><rdf:Description crs:What="Mask/Image" crs:SpotType="heal" '
        'crs:HealVersion="+1" crs:Feather="0.709" crs:Opacity="1" crs:SourceState="sourceAutoComputed" '
        'crs:MaskValue="1"/></rdf:li>')
XMP = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
       '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0-c000 1.000000">\n'
       ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
       '  <rdf:Description rdf:about=""'
       ' xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"'
       ' xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"'
       ' xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#"'
       ' xmlns:dc="http://purl.org/dc/elements/1.1/" crs:Version="15.0">\n'
       '   <crs:RetouchAreas><rdf:Seq>' + AREA * 5 + '</rdf:Seq></crs:RetouchAreas>\n'
       '   <xmpMM:History><rdf:Seq><rdf:li rdf:parseType="Resource"><stEvt:action>saved'
       '</stEvt:action><stEvt:softwareAgent>Adobe Photoshop Lightroom Classic 13.0'
       '</stEvt:softwareAgent><stEvt:when>2024-01-01T10:00:00+09:00</stEvt:when></rdf:li>'
       '</rdf:Seq></xmpMM:History>\n'
       '   <dc:subject><rdf:Bag><rdf:li>伊豆沼 [FINAL]</rdf:li></rdf:Bag></dc:subject>\n'
       '  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n' + ' ' * 200 + '\n<?xpacket end="w"?>')
KEYWORDS = [f"伊豆沼の夏 [FINAL] {i:03d} あいうえお" for i in range(150)]   # 4.9 KB of IPTC


# --- independent readers ----------------------------------------------------------------------

def exif(path, *args) -> str:
    data = ("\n".join(["-charset", "filename=utf8", *[str(a) for a in args], str(path)]) + "\n")
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"),
                       capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace").strip()


def exif_json(path):
    return json.loads(exif(path, "-j", "-n", "-G1", "-a", "-struct", "-u"))[0]


def raw_tags(path):
    """[{code: (dtype, count, raw bytes of the value in the file's byte order)}] per page."""
    out = []
    with tifffile.TiffFile(str(path)) as tf:
        fh = tf.filehandle
        for p in tf.pages:
            d = {}
            for t in p.tags.values():
                fh.seek(t.valueoffset)
                d[t.code] = (int(t.dtype), t.count, fh.read(t.valuebytecount))
            out.append(d)
    return out


def tag_values(path):
    with tifffile.TiffFile(str(path)) as tf:
        return [{t.code: t.value for t in p.tags.values()} for p in tf.pages]


def page_pixels(path):
    with tifffile.TiffFile(str(path)) as tf:
        return [p.asarray().tobytes() for p in tf.pages]


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def env_off():
    return dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="",
                TIFFWORKFLOW_NO_UPDATE_CHECK="1", PYTHONIOENCODING="utf-8")


def backend(script, args, cwd, timeout=600):
    r = subprocess.run(backend_cmd("sequential", script, [str(a) for a in args]), cwd=str(cwd),
                       stdin=subprocess.DEVNULL, capture_output=True, text=True, encoding="utf-8",
                       errors="replace", timeout=timeout, env=env_off())
    return r.returncode, r.stdout + r.stderr


def result_lines(out):
    out_lines = []
    for ln in out.splitlines():
        if not any(f" | {k} | " in ln for k in ("INFO", "WARN", "ERROR")):
            continue
        text = ln.split(" | ", 2)[-1]
        if text.startswith("[") and "] " in text:
            text = text.split("] ", 1)[1]
        if text.startswith(("OK", "WARN (", "ERROR (", "SKIP (")):
            out_lines.append(text)
    return out_lines


# --- the fixture: a scan with everything the audit saw lost ----------------------------------

def make_scan(folder: Path, name=VICTIM, byteorder="<", whitepoint=False, type13=False,
              cbpp=False, icc=True):
    """A 2-page 16-bit RGB TIFF (the image and a SubfileType-1 preview), uncompressed, with:
    Lightroom XMP (5 RetouchAreas with crs:HealVersion, a History entry), MaxApertureValue
    sqrt(8) and FocalLength 6.62 (rationals a printed copy rounds), GPS, 70 Japanese IPTC
    keywords (> 4 KB, UTF-8), an ICC profile, a scanner's Model padded with spaces, private
    tags (35244 ASCII, 61000 SHORT on page 0; 61010 SHORT and a Software on page 1).
    `whitepoint`: the source HAS WhitePoint and ColorSpace 1. `type13`: a private tag of type
    13 (IFD), which nothing can carry. `cbpp`: ExifIFD:CompressedBitsPerPixel (an unsafe
    tag). Built under a plain name, renamed into `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent.parent / f"_plain_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    tmp = plain / "scan.tif"
    rng = np.random.default_rng(7)
    main = rng.integers(0, 65535, size=(48, 64, 3), dtype=np.uint16)
    thumb = rng.integers(0, 65535, size=(12, 16, 3), dtype=np.uint16)
    xmp = XMP.encode("utf-8")
    with tifffile.TiffWriter(str(tmp), byteorder=byteorder) as w:
        tags0 = [(700, "B", len(xmp), xmp, True),
                 (271, "s", 0, "PIE", True),
                 (272, "s", 0, "PFXA            ", True),
                 (274, "H", 1, 1, True),
                 (35244, "s", 0, "Kodak Gold 200", True),
                 (61000, "H", 1, 513, True)]
        if type13:
            tags0.append((61099, "I", 1, 0, True))
        w.write(main, photometric="rgb", resolution=(300, 300), resolutionunit=2,
                extratags=tags0, metadata=None,
                software="SilverFast 8.8.0 r25 (Jun 25 2021)  d6df961 25.06. ")
        w.write(thumb, photometric="rgb", subfiletype=1, metadata=None,
                software="SilverFast preview", extratags=[(61010, "H", 1, 7, True)])
    if type13:
        _retype(tmp, 61099, 13)
    args = ["-q", "-overwrite_original",
            "-ExifIFD:MaxApertureValue#=2.82842712474619", "-ExifIFD:FocalLength#=6.62",
            "-ExifIFD:ExposureTime#=0.000303030303", "-ExifIFD:FNumber#=2.83",
            "-GPS:GPSLatitude#=35.1234567", "-GPS:GPSLatitudeRef=N",
            "-IPTC:CodedCharacterSet=UTF8", "-charset", "iptc=UTF8"]
    args += [f"-IPTC:Keywords={k}" for k in KEYWORDS]
    if whitepoint:
        args += ["-IFD0:WhitePoint#=0.34 0.35", "-ExifIFD:ColorSpace#=1"]
    if cbpp:
        args += ["-ExifIFD:CompressedBitsPerPixel#=4"]
    if icc and SRGB_ICC.exists():
        args += [f"-ICC_Profile<={SRGB_ICC}"]
    out = exif(tmp, *args)
    assert "error" not in out.lower(), out
    final = folder / name
    os.replace(tmp, final)
    shutil.rmtree(plain, ignore_errors=True)
    # the fixture holds what it should
    t = tag_values(final)
    assert 35244 in t[0] and 61000 in t[0] and 61010 in t[1] and 305 in t[1], t
    assert (61099 in t[0]) == type13
    return final


def _retype(path, code, typ):
    """Change the TYPE field of tag `code`'s entry in IFD0 (tifffile writes no type 13)."""
    data = bytearray(Path(path).read_bytes())
    bo = "<" if data[:2] == b"II" else ">"
    ifd = struct.unpack(bo + "I", data[4:8])[0]
    n = struct.unpack(bo + "H", data[ifd:ifd + 2])[0]
    for i in range(n):
        at = ifd + 2 + 12 * i
        if struct.unpack(bo + "H", data[at:at + 2])[0] == code:
            data[at + 2:at + 4] = struct.pack(bo + "H", typ)
            Path(path).write_bytes(bytes(data))
            return
    raise AssertionError(f"no tag {code}")


def _strip_history(xmp):
    return {k: v for k, v in xmp.items() if k not in ("XMP-xmpMM:History", "XMP-x:XMPToolkit")}


def assert_carried(src_snapshot, dst, n_new_history=1, thumb=False):
    """Everything item 2/3 promise, read independently."""
    s_json, s_raw = src_snapshot
    d_json = exif_json(dst)
    d_raw = raw_tags(dst)
    # XMP field by field, HealVersion in every area
    sx = {k: v for k, v in s_json.items() if k.startswith("XMP-")}
    dx = {k: v for k, v in d_json.items() if k.startswith("XMP-")}
    assert _strip_history(sx) == _strip_history(dx)
    areas = dx["XMP-crs:RetouchAreas"]
    assert len(areas) == 5 and all(a.get("HealVersion") == "+1" for a in areas), areas
    hs, hd = sx.get("XMP-xmpMM:History", []), dx.get("XMP-xmpMM:History", [])
    hs = hs if isinstance(hs, list) else [hs]
    hd = hd if isinstance(hd, list) else [hd]
    assert hd[:len(hs)] == hs and len(hd) == len(hs) + n_new_history, (hs, hd)
    assert str(hd[-1]["SoftwareAgent"]).startswith("tiff-workflow ")
    # EXIF by value
    for k in ("ExifIFD:MaxApertureValue", "ExifIFD:FocalLength", "ExifIFD:ExposureTime",
              "ExifIFD:FNumber", "GPS:GPSLatitude"):
        assert d_json[k] == pytest.approx(s_json[k], rel=1e-7), k
    # IPTC, Japanese, > 4 KB
    assert d_json["IPTC:Keywords"] == s_json["IPTC:Keywords"] == KEYWORDS
    assert sum(len(k.encode("utf-8")) for k in KEYWORDS) > 4096
    # nothing invented
    for k in d_json:
        if k.split(":")[-1] in ("PrimaryChromaticities", "WhitePoint", "ColorSpace",
                                "ComponentsConfiguration", "YCbCrPositioning"):
            assert k in s_json and d_json[k] == s_json[k], f"{k} invented"
    # the page tags byte for byte
    for page, codes in ((0, (271, 272, 305, 35244, 61000, 34675)), (1, ()) if thumb else
                        (1, (61010, 305))):
        for c in codes:
            if c == 34675 and c not in s_raw[0]:
                continue
            assert c in d_raw[page], f"page {page}: tag {c} lost"
            assert d_raw[page][c][2].rstrip(b"\0") == s_raw[page][c][2].rstrip(b"\0") or \
                _same_swapped(s_raw[page][c], d_raw[page][c]), f"page {page}: tag {c}"


def _same_swapped(a, b):
    """A SHORT written MM in the source and II in the output."""
    if a[0] != b[0] or a[0] not in (3, 4):
        return False
    size = 2 if a[0] == 3 else 4
    return all(a[2][i:i + size][::-1] == b[2][i:i + size] for i in range(0, len(a[2]), size))


def snapshot(path):
    return exif_json(path), raw_tags(path)


# --- items 2 and 3: the whole rewrite, both routes, modes 8 and 9 ----------------------------

@pytest.mark.parametrize("route", ["pct", "plain"])
@pytest.mark.parametrize("mode", ["8", "9"])
@pytest.mark.parametrize("byteorder", ["<", ">"], ids=["II", "MM"])
def test_a_rewrite_carries_everything_the_source_had(tmp_path, route, mode, byteorder):
    """F2-1-01/02/05/06: HealVersion, the exact EXIF values, the private tags of every page and
    the padded Model come back; nothing the writers invented stays."""
    folder = tmp_path / ROUTES[route] / "NORITSU"
    victim = make_scan(folder, byteorder=byteorder)
    before = snapshot(victim)
    pixels = page_pixels(victim)
    args = ["--mode", mode, "--input-dir", folder.parent, "--no-safe-mode"]
    if mode == "8":
        stg = tmp_path / "stg [x] 伊豆"
        stg.mkdir()
        args += ["--staging-dir", stg]
    rc, out = backend("compress_tiff_zip.py", args, tmp_path)
    assert rc == 0, out
    assert any(ln.startswith("OK (Uncompressed -> ZIP)") for ln in result_lines(out)), out
    assert exif(victim, "-s3", "-IFD0:Compression") == "Adobe Deflate"
    assert page_pixels(victim) == pixels
    assert_carried(before, victim)
    if mode == "9":
        backup = folder / "OLD_TIFFs" / VICTIM
        assert raw_tags(backup) == before[1]


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_source_that_has_whitepoint_and_colorspace_keeps_them(tmp_path, route):
    folder = tmp_path / ROUTES[route] / "NORITSU"
    victim = make_scan(folder, whitepoint=True)
    before = snapshot(victim)
    rc, out = backend("compress_tiff_zip.py", ["--mode", "9", "--input-dir", folder.parent,
                                               "--no-safe-mode"], tmp_path)
    assert rc == 0, out
    after = exif_json(victim)
    assert [float(x) for x in str(after["IFD0:WhitePoint"]).split()] == \
        pytest.approx([float(x) for x in str(before[0]["IFD0:WhitePoint"]).split()], rel=1e-7)
    assert after["ExifIFD:ColorSpace"] == 1
    assert "IFD0:PrimaryChromaticities" not in after and "IFD1:WhitePoint" not in after


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_the_second_run_over_its_own_output_changes_nothing(tmp_path, route):
    """Run twice: the rewritten file is already ZIP -- a SKIP, the file untouched."""
    folder = tmp_path / ROUTES[route] / "NORITSU"
    victim = make_scan(folder)
    rc, out = backend("compress_tiff_zip.py", ["--mode", "8", "--input-dir", folder.parent,
                                               "--no-safe-mode"], tmp_path)
    assert rc == 0, out
    first = md5(victim)
    rc, out = backend("compress_tiff_zip.py", ["--mode", "8", "--input-dir", folder.parent,
                                               "--no-safe-mode"], tmp_path)
    assert rc == 0, out
    assert any(ln.startswith("SKIP (Adobe Deflate)") for ln in result_lines(out)), out
    assert md5(victim) == first


REAL_SCAN = Path(os.environ.get("TW_FIXTURES", "")) / "tiff_scan" / "000001-rescan.tif"


@pytest.mark.skipif(not os.environ.get("TW_FIXTURES") or not REAL_SCAN.is_file(),
                    reason="TW_FIXTURES with tiff_scan\\000001-rescan.tif (a 490 MB real scan)")
@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_real_scan_keeps_its_private_tag_and_its_retouch_areas(tmp_path, route):
    """F2-1-01/02 on the audit's own file: a real 2-page SilverFast scan (image + preview) with
    the private tag 35244 and Lightroom's 5 retouch areas, mode 8, both routes."""
    folder = tmp_path / ROUTES[route] / "NORITSU"
    folder.mkdir(parents=True)
    victim = folder / VICTIM
    shutil.copy2(REAL_SCAN, victim)
    before = raw_tags(victim)
    areas = exif_json(victim).get("XMP-crs:RetouchAreas")
    assert 35244 in before[0] and areas
    stg = tmp_path / "stg"
    stg.mkdir()
    rc, out = backend("compress_tiff_zip.py", ["--mode", "8", "--input-dir", folder.parent,
                                               "--staging-dir", stg, "--workers", "1"], tmp_path,
                      timeout=1800)
    assert rc == 0, out
    assert exif(victim, "-s3", "-IFD0:Compression") == "Adobe Deflate"
    after = raw_tags(victim)
    assert after[0][35244] == before[0][35244]
    assert exif_json(victim)["XMP-crs:RetouchAreas"] == areas


def test_a_private_tag_nothing_can_carry_skips_mode8_and_warns_mode9(tmp_path):
    """Decision 46: a type-13 private tag. Mode 8 (no backup): SKIP with the code, the original
    byte for byte. Mode 9: written with a WARN naming it; the original kept in OLD_TIFFs."""
    folder = tmp_path / ROUTES["plain"] / "NORITSU"
    victim = make_scan(folder, type13=True)
    original = md5(victim)
    rc, out = backend("compress_tiff_zip.py", ["--mode", "8", "--input-dir", folder.parent,
                                               "--no-safe-mode"], tmp_path)
    assert rc == 0, out
    assert result_lines(out) == [f"SKIP (private tags 61099 would be lost - original untouched) "
                                 f"| {VICTIM}"], out
    assert md5(victim) == original
    rc, out = backend("compress_tiff_zip.py", ["--mode", "9", "--input-dir", folder.parent,
                                               "--no-safe-mode"], tmp_path)
    assert rc == 0, out
    lines = result_lines(out)
    assert lines and lines[0].startswith("WARN (ZIP ok) [private tags lost: 61099]"), out
    assert md5(folder / "OLD_TIFFs" / VICTIM) == original
    assert 61099 not in tag_values(victim)[0] and 35244 in tag_values(victim)[0]


@pytest.mark.parametrize("mode", ["8", "9"])
def test_a_metadata_container_that_warns_refuses_the_write(tmp_path, mode):
    """F2-1-08: through the '%' route the container is dumped with ONE -q, and a warning of
    the dump (here exiftool cannot handle the type-13 tag) refuses the write -- the original
    as it was, nothing archived."""
    folder = tmp_path / ROUTES["pct"] / "NORITSU"
    victim = make_scan(folder, type13=True)
    original = md5(victim)
    rc, out = backend("compress_tiff_zip.py", ["--mode", mode, "--input-dir", folder.parent,
                                               "--no-safe-mode"], tmp_path)
    assert rc == 1, out
    assert result_lines(out) == [f"ERROR (metadata container failed - write refused) | {VICTIM}"]
    assert md5(victim) == original and not (folder / "OLD_TIFFs").exists()


# --- item 4: the comparator refuses one difference of each kind ------------------------------

def _sabotage_after_finish(monkeypatch, sabotage):
    real = tw.finish_written_tiff

    def wrapped(dst, *a, **k):
        done = real(dst, *a, **k)
        sabotage(dst)
        return done
    monkeypatch.setattr(tw, "finish_written_tiff", wrapped)


def _write(dst, *args):
    out = exif(dst, "-q", "-overwrite_original", *args)
    assert "error" not in out.lower(), out


def _other_icc(tmp_path):
    data = bytearray(SRGB_ICC.read_bytes())
    data[24:36] = struct.pack(">6H", 2001, 1, 2, 3, 4, 5)      # another creation date
    p = tmp_path / "other.icc"
    p.write_bytes(bytes(data))
    return p


SABOTAGE = {
    "clean": None,
    "page1_tag_lost": lambda dst, tmp: _write(dst, "-IFD1:Software="),
    "exif_value": lambda dst, tmp: _write(dst, "-ExifIFD:FocalLength#=50"),
    "resolution": lambda dst, tmp: _write(dst, "-IFD0:XResolution#=72", "-IFD0:YResolution#=72"),
    "orientation": lambda dst, tmp: _write(dst, "-IFD0:Orientation#=6"),
    "xmp_struct_field": lambda dst, tmp: _write(dst, "-XMP-crs:RetouchAreas=",
                                                "-XMP-crs:RetouchAreas={SpotType=heal}"),
    "icc": lambda dst, tmp: _write(dst, f"-ICC_Profile<={_other_icc(tmp)}"),
    # review of round 36: the kinds a mutant of the comparator survived
    "history_dropped": lambda dst, tmp: _write(dst, "-XMP-xmpMM:History="),
    "xmp_field_lost": lambda dst, tmp: _write(dst, "-XMP-dc:Subject="),
    "gps_value": lambda dst, tmp: _write(dst, "-GPS:GPSLatitude#=36.5"),
    "page_lost": lambda dst, tmp: _cut_after_page0(dst),
}


def _cut_after_page0(path):
    """The file ends after page 0: its next-IFD pointer set to 0."""
    data = bytearray(Path(path).read_bytes())
    bo = "<" if data[:2] == b"II" else ">"
    ifd = struct.unpack(bo + "I", data[4:8])[0]
    n = struct.unpack(bo + "H", data[ifd:ifd + 2])[0]
    data[ifd + 2 + 12 * n:ifd + 6 + 12 * n] = b"\0\0\0\0"
    Path(path).write_bytes(bytes(data))


@pytest.mark.parametrize("case", list(SABOTAGE))
def test_the_metadata_gate_refuses_each_kind_of_difference(tmp_path, monkeypatch, capsys, case):
    """F2-1-01, F2-1-12: the written file differs from the source in one way; mode 8 must
    refuse it, name it, and leave the original as it was."""
    if case == "icc" and not SRGB_ICC.exists():
        pytest.skip("no sRGB profile to start from")
    folder = tmp_path / ROUTES["pct"] / "NORITSU"
    victim = make_scan(folder)
    original = md5(victim)
    if SABOTAGE[case]:
        _sabotage_after_finish(monkeypatch, lambda dst: SABOTAGE[case](dst, tmp_path))
    monkeypatch.chdir(tmp_path)
    stg = tmp_path / "stg"
    stg.mkdir()
    rc = cz.main(["--mode", "8", "--input-dir", str(folder.parent), "--no-safe-mode",
                  "--staging-dir", str(stg), "--force-sequential"])
    out = capsys.readouterr().out
    lines = result_lines(out)
    if case == "clean":
        assert rc == 0 and lines[0].startswith("OK (Uncompressed -> ZIP)"), out
        return
    assert rc == 1, out
    assert lines and lines[0].startswith("ERROR (metadata not carried: "), out
    assert md5(victim) == original
    assert [p.name for p in stg.iterdir()] == [], "the refused copy stayed in the staging folder"


def test_a_block_is_left_out_only_when_the_written_file_has_it_exactly(tmp_path):
    """carried_groups, the decision of item 2a, on files tifffile writes: the same XMP, ICC,
    IPTC datasets and Photoshop block -> all four left out; each missing or changed -> copied."""
    folder = tmp_path / ROUTES["plain"] / "NORITSU"
    folder.mkdir(parents=True)
    xmp = XMP.encode("utf-8")
    iptc = b"\x1c\x02\x19\x00\x03abc"
    ps = b"8BIM\x04\x04\x00\x00\x00\x00\x00\x08" + iptc + b"\0"

    def write(name, blocks):
        p = folder / name
        tags = [(code, "B", len(v), v, True) for code, v in blocks.items()]
        tifffile.imwrite(str(p), np.zeros((8, 8, 3), np.uint8), photometric="rgb",
                         extratags=tags, metadata=None)
        return str(p)
    full = {700: xmp, 34675: b"ICC" * 50, 33723: iptc + b"\0", 34377: ps}
    src = write("src (1).tif", full)
    assert tw.carried_groups(src, write("same.tif", {**full, 33723: iptc})) == \
        {"XMP", "ICC_Profile", "IPTC", "Photoshop"}, "the IPTC padding is not a difference"
    assert tw.carried_groups(src, write("none.tif", {})) == frozenset()
    changed = {700: xmp.replace(b"HealVersion", b"HealVersioN"), 34675: b"ICD" * 50,
               33723: b"\x1c\x02\x19\x00\x03abd", 34377: ps[:-1] + b"\1"}
    assert tw.carried_groups(src, write("changed.tif", changed)) == frozenset()
    assert tw.carried_groups(src, str(folder / "missing.tif")) == frozenset()
    assert tw.invented_tag_deletions(None, 2) == [], "the source unread: nothing deleted"
    assert tw.invented_tag_deletions(frozenset({"IFD0:WhitePoint", "ExifIFD:ColorSpace"}), 2) == [
        "-IFD1:WhitePoint=", "-IFD0:PrimaryChromaticities=", "-IFD1:PrimaryChromaticities=",
        "-ExifIFD:ComponentsConfiguration=", "-IFD0:YCbCrPositioning=",
        "-ExifIFD:ExifVersion=",          # audit round 47, C-4 (owner's answer Q7)
        "-GPS:GPSVersionID=", "-InteropIFD:InteropVersion="]        # audit round 53


def test_the_comparator_says_unreadable_never_the_same(tmp_path, monkeypatch):
    folder = tmp_path / ROUTES["plain"] / "NORITSU"
    victim = make_scan(folder)
    broken = folder / "broken (1).tif"
    broken.write_bytes(b"II*\0" + b"\0" * 20)
    assert tw.tiff_metadata_diff(str(victim), str(broken))
    assert tw.tiff_metadata_diff(str(victim), str(folder / "missing.tif"))
    assert tw.tiff_metadata_diff(str(victim), str(victim)) == []
    # review of round 36: exiftool's reading that fails, or answers for one file only

    def boom(*a, **k):
        raise tw.ToolError("exiftool timed out", "", -1)
    monkeypatch.setattr(tw, "exiftool", boom)
    assert tw.tiff_metadata_diff(str(victim), str(victim)) == [
        "the metadata cannot be read (exiftool timed out)"]
    # (round 49: one exiftool per file -- an answer for another count of files than one; an
    # answer with no tag at all is round 48's m5, for round 53)
    monkeypatch.setattr(tw, "exiftool",
                        lambda *a, **k: '[{"SourceFile": "x"}, {"SourceFile": "y"}]')
    diff = tw.tiff_metadata_diff(str(victim), str(victim))
    assert len(diff) == 1 and diff[0].startswith("the metadata cannot be read"), diff


# --- item 8: messages without paths; the '%' route as the direct one -------------------------

def test_copy_exif_in_a_folder_named_error_opening_file(tmp_path):
    """F2-2-07: exiftool's ordinary "No writable tags set from <the TIFF's path>" carried the
    folder's name, and the phrase in it made every TIFF an ERROR with its EXIF written."""
    results = {}
    for label in ("Error opening file [x] 伊豆沼", "plain [x] 伊豆沼"):
        folder = tmp_path / label / "S5"
        folder.mkdir(parents=True)
        plain = tmp_path / f"_plain_{len(results)}"
        plain.mkdir()
        tif = plain / "a.tif"
        tifffile.imwrite(str(tif), np.zeros((16, 16, 3), np.uint8), photometric="rgb")
        jpg = plain / "a.jpg"
        subprocess.run(["magick", "-size", "16x16", "xc:gray", str(jpg)], check=True,
                       capture_output=True, timeout=120)
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-EXIF:Make=FUJIFILM",
                        "-EXIF:Model=FinePixS5Pro", "-ExifIFD:ExposureTime=1/80", str(jpg)],
                       check=True, capture_output=True, timeout=120)
        os.replace(tif, folder / "_DSF0311.TIF")
        os.replace(jpg, folder / "_DSF0311.JPG")
        rc, out = backend("copy_exif_to_tiff.py", ["--input-dir", folder], tmp_path)
        results[label] = (rc, result_lines(out), exif(folder / "_DSF0311.TIF", "-s3", "-Model"))
    for label, (rc, lines, model) in results.items():
        assert rc == 0 and lines and lines[0].startswith("OK"), (label, lines)
        assert model == "FinePixS5Pro"


def test_the_percent_route_carries_what_the_direct_one_does(tmp_path):
    """F2-1-08: the MIE container of the '%' route lost CompressedBitsPerPixel (two -q hid the
    warning; no -unsafe) and invented YCbCrPositioning. The same fixture in both routes: the
    comparator finds nothing and the EXIF tags are the same set with the same values."""
    got = {}
    for route in ("pct", "plain"):
        folder = tmp_path / route / ROUTES[route] / "NORITSU"
        victim = make_scan(folder, cbpp=True)
        before = snapshot(victim)
        keep = folder.parent.parent / "source copy.tif"
        shutil.copy2(victim, keep)
        rc, out = backend("compress_tiff_zip.py", ["--mode", "9", "--input-dir", folder.parent,
                                                   "--no-safe-mode"], tmp_path)
        assert rc == 0, out
        after = exif_json(victim)
        assert after.get("ExifIFD:CompressedBitsPerPixel") == \
            before[0]["ExifIFD:CompressedBitsPerPixel"], route
        assert "IFD0:YCbCrPositioning" not in after, route
        assert tw.tiff_metadata_diff(str(keep), str(victim)) == []
        got[route] = {k: v for k, v in after.items() if k.startswith(("ExifIFD:", "GPS:", "IFD"))
                      and not k.endswith(("StripOffsets", "StripByteCounts", "RowsPerStrip"))}
    assert got["pct"] == got["plain"]


# --- review of round 36: what "the same value" means ------------------------------------------

def test_the_tolerance_is_for_real_numbers_only():
    """The comparator's 1e-6 is for a rational or a float read back. A whole number is the
    same only when equal (a serial number of eight digits is not "close" to the next one), a
    text that differs in its spaces is another text, and the same bytes are the same tag even
    when they are no number (a rational n/0)."""
    from tiff_workflow import tiffraw

    def tag(typ, fmt, *vals):
        data = struct.pack("<" + fmt, *vals)
        return tiffraw.Tag(typ, len(data) // tiffraw.TYPE_SIZES[typ], data, 0, len(data))
    same = tw._same_tag
    assert same(tag(5, "2I", 5, 0), "<", tag(5, "2I", 5, 0), "<"), "n/0 is still the same tag"
    assert not same(tag(5, "2I", 5, 0), "<", tag(5, "2I", 7, 0), "<")
    assert same(tag(5, "2I", 1050910813, 10000000), "<", tag(5, "2I", 6887249, 65536), "<"), \
        "libtiff's float of a resolution"
    assert not same(tag(5, "2I", 300, 1), "<", tag(5, "2I", 72, 1), "<")
    assert same(tag(3, "H", 513), "<", tag(4, "I", 513), "<"), "a SHORT and a LONG of one value"
    assert not same(tag(4, "I", 30123456), "<", tag(4, "I", 30123457), "<"), "whole: exactly"
    assert same(tag(4, "I", 30123456), "<", tiffraw.Tag(4, 1, struct.pack(">I", 30123456), 0, 4),
                ">")
    value = tw._same_value
    assert not value(30123456, 30123457) and value(30123456, 30123456)
    assert value(8.99999999100239, 9.00000007521977) and value(9, 9.00000007521977)
    assert not value(2.8284, 2.8)
    assert not value("30123456 7", "30123457 7") and value("0.34 0.35", "0.3400000001 0.35")
    assert not value("two  spaces", "two spaces") and not value("PFXA  ", "PFXA")
    assert value({"a": 1, "b": ""}, {"a": 1}) and not value({"a": 1, "b": "x"}, {"a": 1})


def test_a_private_rational_with_a_zero_denominator_is_carried(tmp_path):
    """Review of round 36: 5/0 is "not a number"; compared as one, the tag the copy had just
    carried byte for byte differed from itself and the file was an ERROR for ever."""
    folder = tmp_path / ROUTES["pct"] / "NORITSU"
    folder.mkdir(parents=True)
    plain = tmp_path / "plain.tif"
    img = np.random.default_rng(5).integers(0, 65535, size=(40, 50, 3), dtype=np.uint16)
    tifffile.imwrite(str(plain), img, photometric="rgb", metadata=None,
                     extratags=[(61002, 5, 2, (5, 0, 0, 0), True)])
    victim = folder / VICTIM
    os.replace(plain, victim)
    before = raw_tags(victim)[0][61002]
    rc, out = backend("compress_tiff_zip.py", ["--mode", "9", "--input-dir", folder.parent], tmp_path)
    assert rc == 0, out
    assert any(ln.startswith("OK (Uncompressed -> ZIP)") for ln in result_lines(out)), out
    assert raw_tags(victim)[0][61002] == before
    assert page_pixels(victim) == [img.tobytes()]
