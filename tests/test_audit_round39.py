"""Audit round 39 (3.4.0-dev5, R3a of the audit fixes): the wizard's padded conversion (16-bit
padded -> 8-bit ZIP, which REPLACES the original and keeps it in OLD_PADDED/) goes through the
compress rewrite's own metadata path and gate.

- tw.finish_written_tiff: the metadata by value, the XMP magick carried left as it is
  (crs:HealVersion), the page tags byte for byte (a scanner's private 35244, Rating), the sRGB
  primaries ImageMagick invents deleted from a ProPhoto file, the page markers and the History
  entry in one command. Min/MaxSampleValue are written for 8 bits (tw.padded_sample_values).
- tw.tiff_metadata_diff(src, tmp8, may_change=tw.PADDED_MAY_CHANGE) BEFORE the pixel gate: a
  difference is `metadata_not_carried` (FAILED, original preserved).
- a tag nothing can carry (Finished.lost) is `tags_not_carried`: refused, original preserved
  (the conversion replaces the original: mode 8's rule, decision 46).
- docs/known_issues.md: the filter that lists the files a version before 3.4.0-dev5 converted.

Until 3.4.0-dev4 the conversion copied the tags with `-tagsfromfile SRC -all:all` and checked
none: it lost 35244, every HealVersion and MinSampleValue/MaxSampleValue, rounded
MaxApertureValue 2.8284 to 2.8 and added sRGB primaries to a ProPhoto file (measured,
ImageMagick 7.1.2-27, exiftool 13.59).

Real ImageMagick and exiftool; every fixture in a hostile folder (Japanese, [ ], a space,
parentheses; with and without '%'), built under a plain name and renamed. Read back with
tifffile and exiftool called directly -- never with the project's own functions.
"""

import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
pytestmark = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")

ROUTES = {"pct": "190815_Film_伊豆沼_夏 [FINAL] 100%off (x)",
          "plain": "190815_Film_伊豆沼_夏 [FINAL] (x)"}
VICTIM = "0014_14 (2).tif"
PROPHOTO = Path(os.environ.get("SystemRoot", r"C:\Windows")) / "System32" / "spool" / \
    "drivers" / "color" / "ProPhoto.icm"

AREA = ('<rdf:li><rdf:Description crs:What="Mask/Image" crs:SpotType="heal" '
        'crs:HealVersion="+1" crs:Feather="0.709" crs:MaskValue="1"/></rdf:li>')
XMP = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?>\n'
       '<x:xmpmeta xmlns:x="adobe:ns:meta/" x:xmptk="Adobe XMP Core 7.0-c000 1.000000">\n'
       ' <rdf:RDF xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">\n'
       '  <rdf:Description rdf:about=""'
       ' xmlns:crs="http://ns.adobe.com/camera-raw-settings/1.0/"'
       ' xmlns:xmp="http://ns.adobe.com/xap/1.0/"'
       ' xmlns:xmpMM="http://ns.adobe.com/xap/1.0/mm/"'
       ' xmlns:stEvt="http://ns.adobe.com/xap/1.0/sType/ResourceEvent#"'
       ' xmp:Rating="4" crs:Version="15.0">\n'
       '   <crs:RetouchAreas><rdf:Seq>' + AREA * 5 + '</rdf:Seq></crs:RetouchAreas>\n'
       '   <xmpMM:History><rdf:Seq><rdf:li rdf:parseType="Resource"><stEvt:action>saved'
       '</stEvt:action><stEvt:softwareAgent>Adobe Photoshop Lightroom Classic 13.0'
       '</stEvt:softwareAgent><stEvt:when>2024-01-01T10:00:00+09:00</stEvt:when></rdf:li>'
       '</rdf:Seq></xmpMM:History>\n'
       '  </rdf:Description>\n </rdf:RDF>\n</x:xmpmeta>\n' + ' ' * 200 + '\n<?xpacket end="w"?>')


# --- independent readers ----------------------------------------------------------------------

def exif(path, *args) -> str:
    data = "\n".join(["-charset", "filename=utf8", *[str(a) for a in args], str(path)]) + "\n"
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"),
                       capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace").strip()


def exif_json(path):
    return json.loads(exif(path, "-j", "-n", "-G1", "-a", "-struct", "-u"))[0]


def tag_values(path):
    with tifffile.TiffFile(str(path)) as tf:
        return [{t.code: t.value for t in p.tags.values()} for p in tf.pages]


def raw_tag(path, page, code):
    with tifffile.TiffFile(str(path)) as tf:
        t = tf.pages[page].tags.get(code)
        if t is None:
            return None
        tf.filehandle.seek(t.valueoffset)
        return int(t.dtype), t.count, tf.filehandle.read(t.valuebytecount)


def page0(path):
    with tifffile.TiffFile(str(path)) as tf:
        return tf.pages[0].asarray()


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def cfg():
    return SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)


@pytest.fixture
def plain_screen(monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)


# --- the fixture: a padded scan with what the audit saw lost ----------------------------------

def make_padded_scan(folder: Path, name=VICTIM, type13=False) -> Path:
    """A 2-page RGB TIFF, uncompressed: page 0 16-bit PADDED (every sample an 8-bit value times
    257), with a ProPhoto ICC profile and no PrimaryChromaticities/WhitePoint, Lightroom XMP
    (5 RetouchAreas with crs:HealVersion, xmp:Rating 4, a History entry), IFD0 Rating 4,
    SilverFast's private 35244, MinSampleValue 0 and MaxSampleValue 65535, MaxApertureValue
    sqrt(8) (a rational a printed copy rounds); page 1 an 8-bit SubfileType-1 preview with a
    private 61010 and its own Software. `type13`: a private tag typed IFD (13) on page 0, which
    nothing can carry. Built under a plain name, renamed into `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    tmp = plain / "scan.tif"
    rng = np.random.default_rng(39)
    main = rng.integers(0, 256, size=(48, 64, 3)).astype(np.uint16) * 257
    thumb = rng.integers(0, 256, size=(12, 16, 3)).astype(np.uint8)
    xmp = XMP.encode("utf-8")
    tags0 = [(700, "B", len(xmp), xmp, True),
             (271, "s", 0, "PIE", True),
             (272, "s", 0, "PFXA            ", True),
             (18246, "H", 1, 4, True),
             (280, "H", 3, (0, 0, 0), True),
             (281, "H", 3, (65535, 65535, 65535), True),
             (35244, "s", 0, "Kodak Gold 200", True)]
    if PROPHOTO.exists():
        icc = PROPHOTO.read_bytes()
        tags0.append((34675, 7, len(icc), icc, True))
    if type13:
        tags0.append((61099, "I", 1, 0, True))
    with tifffile.TiffWriter(str(tmp)) as w:
        w.write(main, photometric="rgb", resolution=(300, 300), resolutionunit=2,
                extratags=tags0, metadata=None, software="SilverFast 8.8.0 r25")
        w.write(thumb, photometric="rgb", subfiletype=1, metadata=None,
                software="SilverFast preview", extratags=[(61010, "H", 1, 7, True)])
    if type13:
        _retype(tmp, 61099, 13)
    out = exif(tmp, "-q", "-overwrite_original", "-ExifIFD:MaxApertureValue#=2.82842712474619")
    assert "error" not in out.lower(), out
    final = folder / name
    os.replace(tmp, final)
    shutil.rmtree(plain, ignore_errors=True)
    t = tag_values(final)
    assert 35244 in t[0] and 281 in t[0] and 318 not in t[0] and 61010 in t[1], t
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


def _as_list(v):
    return [] if v is None else v if isinstance(v, list) else [v]


# --- the conversion carries everything ---------------------------------------------------------

@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_padded_scan_keeps_every_tag(tmp_path, route, capsys, plain_screen):
    """The prove-it test of the round: on 3.4.0-dev4 the 8-bit file lost 35244, HealVersion and
    MaxSampleValue, had MaxApertureValue 2.8 and sRGB primaries -- and replaced the original."""
    src = make_padded_scan(tmp_path / ROUTES[route])
    ref = tmp_path / "ref.tif"
    shutil.copyfile(src, ref)
    before_md5 = md5(src)
    s_json, s_tags = exif_json(ref), tag_values(ref)

    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done == {"converted": 1, "failed": []}, out

    backup = src.parent / "OLD_PADDED" / VICTIM
    assert md5(backup) == before_md5, "the original is kept byte for byte"
    d_tags = tag_values(src)
    d_json = exif_json(src)
    # the conversion happened: 8-bit, Deflate, the same pixels / 257
    assert d_tags[0][258] == (8, 8, 8) and int(d_tags[0][259]) == 8
    assert np.array_equal(page0(src).astype(np.uint16) * 257, page0(ref))
    # the page tags byte for byte, on both pages
    for page, code in ((0, 35244), (0, 18246), (0, 271), (0, 272), (1, 61010), (1, 305)):
        a, b = raw_tag(ref, page, code), raw_tag(src, page, code)
        assert b is not None, f"page {page}: tag {code} lost"
        assert b[2].rstrip(b"\0") == a[2].rstrip(b"\0"), f"page {page}: tag {code}"
    if PROPHOTO.exists():
        assert raw_tag(src, 0, 34675)[2] == raw_tag(ref, 0, 34675)[2], "the ICC profile"
    # the sample values written for 8 bits (owner's decision 3: they may change)
    assert d_tags[0][280] == (0, 0, 0) and d_tags[0][281] == (255, 255, 255), d_tags[0]
    # nothing invented
    for code in (318, 319):
        assert code not in d_tags[0] and code not in d_tags[1], f"tag {code} invented"
    # the page markers
    assert d_tags[1][254] == 1 and s_tags[1][254] == 1
    # the XMP field by field: every retouch area keeps its HealVersion; the Rating
    areas = d_json["XMP-crs:RetouchAreas"]
    assert len(areas) == 5 and all(a.get("HealVersion") == "+1" for a in areas), areas
    assert d_json["XMP-xmp:Rating"] == 4
    # the EXIF by value
    assert d_json["ExifIFD:MaxApertureValue"] == pytest.approx(
        s_json["ExifIFD:MaxApertureValue"], rel=1e-7)
    # the History: the source's entry, then this conversion's
    hs, hd = _as_list(s_json.get("XMP-xmpMM:History")), _as_list(d_json.get("XMP-xmpMM:History"))
    assert hd[:len(hs)] == hs and len(hd) == len(hs) + 1, (hs, hd)
    assert hd[-1]["SoftwareAgent"].startswith(f"tiff-workflow {tw.TOOLKIT_VERSION} (")
    assert hd[-1]["Parameters"] == "convert_tiff: 16-bit padded -> 8-bit ZIP (pixel-identical)"
    # and the independent comparator agrees
    assert tw.tiff_metadata_diff(str(ref), str(src), may_change=tw.PADDED_MAY_CHANGE) == []
    assert not list((tmp_path / "staging").glob("*/*")), "nothing left in staging"


def test_a_tag_nothing_can_carry_refuses_the_conversion(tmp_path, capsys, plain_screen):
    """A private tag typed IFD (13) cannot be carried: the 8-bit file would replace the original
    without it. Refused (decision 46), the original untouched, nothing in OLD_PADDED/."""
    src = make_padded_scan(tmp_path / ROUTES["plain"], type13=True)
    before = md5(src)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done["converted"] == 0, out
    assert "SKIPPED: tags 61099 cannot be carried to the 8-bit file -- original preserved" in out
    assert md5(src) == before
    assert not (src.parent / "OLD_PADDED").exists()


def test_a_metadata_difference_refuses_before_the_pixel_gate(tmp_path, monkeypatch, capsys,
                                                               plain_screen):
    """The gate itself, end to end: a tag that went missing after the copy (here the Rating of
    the XMP, taken out right after tw.finish_written_tiff) is `metadata_not_carried`: FAILED,
    the original untouched, and the pixel gate never ran."""
    src = make_padded_scan(tmp_path / ROUTES["pct"])
    before = md5(src)
    real_finish = tw.finish_written_tiff

    def finish_then_lose(dst, *a, **k):
        done = real_finish(dst, *a, **k)
        exif(dst, "-q", "-overwrite_original", "-XMP-xmp:Rating=")
        return done

    pixel_calls = []
    monkeypatch.setattr(tw, "finish_written_tiff", finish_then_lose)
    monkeypatch.setattr(ct, "_padded_pixels_status", lambda *a: pixel_calls.append(a))
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done["converted"] == 0 and len(done["failed"]) == 1, out
    assert done["failed"][0][1].startswith("metadata_not_carried: XMP-xmp:Rating lost"), done
    assert "FAILED: metadata not carried: XMP-xmp:Rating lost -- original preserved" in out
    assert pixel_calls == []
    assert md5(src) == before and not (src.parent / "OLD_PADDED").exists()


def test_the_comparator_holds_a_padded_rewrite_to_its_own_list(tmp_path):
    """PADDED_MAY_CHANGE is the comparator's `may_change` and nothing else: without it the
    8-bit file's MaxSampleValue is a difference; a tag the list names must still be THERE."""
    src = make_padded_scan(tmp_path / ROUTES["plain"])
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == "ok", r
    assert tw.tiff_metadata_diff(str(src), str(r.tmp8), may_change=tw.PADDED_MAY_CHANGE) == []
    assert tw.tiff_metadata_diff(str(src), str(r.tmp8)) == [
        "page 0: tag 281 [65535, 65535, 65535] -> [255, 255, 255]"]
    exif(r.tmp8, "-q", "-overwrite_original", "-IFD0:MaxSampleValue=")
    assert "page 0: tag 281 lost" in tw.tiff_metadata_diff(
        str(src), str(r.tmp8), may_change=tw.PADDED_MAY_CHANGE)
    assert tw.PADDED_MAY_CHANGE == frozenset({258, 280, 281, 340, 341})


# --- docs/known_issues.md: the filter, on real files ---------------------------------------------

def _known_issues_filter():
    """The -if condition of the padded entry of docs/known_issues.md, as cmd passes it."""
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    entry = text[text.index("### The wizard's padded conversion"):]
    entry = entry[:entry.index("\n### ")]
    m = re.search(r'exiftool -r -ext tif -ext tiff -if "([^"]+)" -p', entry)
    assert m, entry
    return m.group(1)


def test_the_known_issues_filter_finds_the_files_dev4_converted(tmp_path, plain_screen):
    """The filter lists a file the padded conversion of 3.4.0-dev4 wrote (its History entry as
    dev4 wrote it) and not the same file converted by this version, nor a file compress
    rewrote."""
    src = make_padded_scan(tmp_path / ROUTES["plain"])
    ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    folder = src.parent
    old = folder / "old dev4.tif"
    shutil.copyfile(src, old)
    out = exif(old, "-q", "-overwrite_original",
               "-XMP-xmpMM:History={Action=converted,When=2026-12-01T10:00:00+09:00,"
               "SoftwareAgent=tiff-workflow 3.4.0-dev4 (https://github.com/rsilvabr/tiff-workflow),"
               "Parameters=convert_tiff: 16-bit padded -> 8-bit ZIP (pixel-identical)}")
    assert "error" not in out.lower(), out
    other = folder / "compress dev4.tif"
    shutil.copyfile(src, other)
    exif(other, "-q", "-overwrite_original",
         "-XMP-xmpMM:History={Action=converted,When=2026-12-01T10:00:00+09:00,"
         "SoftwareAgent=tiff-workflow 3.4.0-dev4 (https://github.com/rsilvabr/tiff-workflow),"
         "Parameters=compress_tiff_zip mode 8: ZIP (Deflate)}")
    cond = _known_issues_filter()
    data = "\n".join(["-charset", "filename=utf8", "-r", "-ext", "tif", "-ext", "tiff",
                      "-if", cond, "-p", "$FileName", str(folder)]) + "\n"
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"),
                       capture_output=True, timeout=120)
    listed = sorted(r.stdout.decode("utf-8").split())
    assert r.stdout.decode("utf-8").strip().splitlines() == ["old dev4.tif"], (cond, listed)


# --- a maker note exiftool identifies by Make (the checker's finding, round 39) -----------------

def make_canon_scan(folder: Path, name=VICTIM, photoshop=False) -> Path:
    """A one-page 16-bit PADDED RGB TIFF (II, uncompressed) with Make "Canon", a Model, and an
    ExifIFD holding ExposureTime and a Canon MakerNote IFD (one ASCII entry, 0x0007
    CanonFirmwareVersion). exiftool writes a Canon MakerNote only when the file it writes
    already says Make=Canon. `photoshop`: a Photoshop block (34377) with ResolutionInfo
    300 dpi -- exiftool does not create one. Built under a plain name, renamed into `folder`."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_canon_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    w, h = 40, 32
    pix = (np.random.default_rng(39).integers(0, 256, size=(h, w, 3)).astype(np.uint16)
           * 257).astype("<u2").tobytes()
    out = bytearray(b"II*\0\0\0\0\0")

    def put(b):
        if len(out) & 1:
            out.append(0)
        at = len(out)
        out.extend(b)
        return at
    strip = put(pix)
    bits = put(struct.pack("<3H", 16, 16, 16))
    make, model = put(b"Canon\0"), put(b"Canon EOS TEST\0")
    expo = put(struct.pack("<2I", 1, 250))
    fw = b"Firmware Version 1.2.3\0"
    mn_at = len(out) + (len(out) & 1)
    mn = (struct.pack("<H", 1) + struct.pack("<HHII", 7, 2, len(fw), mn_at + 18)
          + struct.pack("<I", 0) + fw)
    assert put(mn) == mn_at
    exif_entries = [(0x829A, 5, 1, expo), (0x927C, 7, len(mn), mn_at)]
    exif_at = put(struct.pack("<H", 2) + b"".join(struct.pack("<HHII", *e) for e in exif_entries)
                  + struct.pack("<I", 0))
    e = [(256, 3, 1, w), (257, 3, 1, h), (258, 3, 3, bits), (259, 3, 1, 1), (262, 3, 1, 2),
         (271, 2, 6, make), (272, 2, 15, model), (273, 4, 1, strip), (277, 3, 1, 3),
         (278, 3, 1, h), (279, 4, 1, len(pix)), (284, 3, 1, 1), (34665, 4, 1, exif_at)]
    if photoshop:
        res = struct.pack(">IHHIHH", 300 << 16, 1, 1, 300 << 16, 1, 1)
        irb = b"8BIM" + struct.pack(">H", 0x03ED) + b"\x00\x00" + struct.pack(">I", len(res)) + res
        e.append((34377, 7, len(irb), put(irb)))
        e.sort()
    ifd = put(struct.pack("<H", len(e)) + b"".join(struct.pack("<HHII", *x) for x in e)
              + struct.pack("<I", 0))
    out[4:8] = struct.pack("<I", ifd)
    tmp = plain / "canon.tif"
    tmp.write_bytes(bytes(out))
    dst = folder / name
    os.replace(tmp, dst)
    plain.rmdir()
    return dst


def canon_firmware(path):
    return exif_json(path).get("Canon:CanonFirmwareVersion")


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_canon_maker_note_is_kept(tmp_path, route, capsys, plain_screen):
    """magick writes no Make, and the copy leaves the page tags out (they go byte for byte
    after it): exiftool then dropped the Canon MakerNote with exit 0, and the run said OK and
    replaced the original. Make and Model now go first (tw.carry_maker_note_condition)."""
    src = make_canon_scan(tmp_path / ROUTES[route])
    ref = tmp_path / "ref.tif"
    shutil.copyfile(src, ref)
    assert canon_firmware(ref) == "Firmware Version 1.2.3"
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    assert done == {"converted": 1, "failed": []}, capsys.readouterr().out
    assert tag_values(src)[0][258] == (8, 8, 8)
    assert canon_firmware(src) == "Firmware Version 1.2.3"
    assert tw.tiff_metadata_diff(str(ref), str(src), may_change=tw.PADDED_MAY_CHANGE) == []


def test_compress_keeps_a_canon_maker_note(tmp_path, monkeypatch, capsys):
    """The same copy (tw.finish_written_tiff) is compress's since 3.4.0-dev2: mode 1 wrote
    ZIP/ without the Canon MakerNote and said OK."""
    from tiff_workflow import compress_tiff_zip as cz
    src = make_canon_scan(tmp_path / ROUTES["pct"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    rc = cz.main(["--mode", "1", "--input-dir", str(src.parent), "--workers", "1"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert canon_firmware(src.parent / "ZIP" / VICTIM) == "Firmware Version 1.2.3", out


def test_the_comparator_sees_a_maker_note_lost(tmp_path):
    """Part c of tw.tiff_metadata_diff reads the maker notes too ("MakerNotes:<maker>:<tag>"):
    without them the file above passed every gate."""
    src = make_canon_scan(tmp_path / ROUTES["plain"])
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == "ok", r
    assert tw.tiff_metadata_diff(str(src), str(r.tmp8), may_change=tw.PADDED_MAY_CHANGE) == []
    exif(r.tmp8, "-q", "-overwrite_original", "-MakerNotes:all=")
    assert canon_firmware(r.tmp8) is None
    assert tw.tiff_metadata_diff(str(src), str(r.tmp8), may_change=tw.PADDED_MAY_CHANGE) == [
        "MakerNotes:Canon:CanonFirmwareVersion lost"]


def test_a_sample_value_between_the_ends_is_scaled(tmp_path, plain_screen):
    """MaxSampleValue 32896 (128 x 257) is 128 in the 8-bit file -- not 255 (clamped), not
    carried as it is."""
    src = make_padded_scan(tmp_path / ROUTES["plain"])
    with tifffile.TiffFile(str(src), mode="r+b") as tf:     # exiftool cannot write them
        tf.pages[0].tags[281].overwrite((32896,) * 3)
        tf.pages[0].tags[280].overwrite((257,) * 3)
    assert tag_values(src)[0][281] == (32896,) * 3
    staging = tmp_path / "stg"
    staging.mkdir()
    r = ct._process_single_padded(src, staging)
    assert r.status == "ok", r
    t = tag_values(r.tmp8)[0]
    assert t[281] == (128, 128, 128) and t[280] == (1, 1, 1), (t.get(280), t.get(281))


def _compress_maker_note_filter():
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    entry = text[text.index("### compress dropped a camera's maker notes"):]
    entry = entry[:entry.index("\n### ")]
    m = re.search(r'exiftool -r -ext tif -ext tiff -if "([^"]+)" -p', entry)
    assert m, entry
    return m.group(1)


def test_the_known_issues_filter_finds_what_compress_dev2_to_dev4_wrote(tmp_path):
    """The filter of the maker-note entry lists a file with a Make and an entry of compress
    3.4.0-dev2..dev4; not one of dev1 or dev5, not a padded conversion of dev4, not a file
    without a Make."""
    folder = tmp_path / ROUTES["plain"]
    src = make_canon_scan(folder, "canon.tif")
    agent = "tiff-workflow {} (https://github.com/rsilvabr/tiff-workflow)"
    cases = {"compress dev3.tif": ("3.4.0-dev3", "compress_tiff_zip mode 8: ZIP (Deflate)"),
             "compress dev2.tif": ("3.4.0-dev2", "compress_tiff_zip mode 1: ZIP (Deflate)"),
             "compress dev1.tif": ("3.4.0-dev1", "compress_tiff_zip mode 1: ZIP (Deflate)"),
             "compress dev5.tif": ("3.4.0-dev5", "compress_tiff_zip mode 1: ZIP (Deflate)"),
             "padded dev4.tif": ("3.4.0-dev4",
                                 "convert_tiff: 16-bit padded -> 8-bit ZIP (pixel-identical)"),
             "no make dev4.tif": ("3.4.0-dev4", "compress_tiff_zip mode 1: ZIP (Deflate)")}
    for name, (version, params) in cases.items():
        f = folder / name
        shutil.copyfile(src, f)
        extra = ["-IFD0:Make="] if name.startswith("no make") else []
        out = exif(f, "-q", "-overwrite_original", *extra,
                   "-XMP-xmpMM:History={Action=converted,When=2026-12-01T10:00:00+09:00,"
                   f"SoftwareAgent={agent.format(version)},Parameters={params}}}")
        assert "error" not in out.lower(), out
    src.unlink()
    cond = _compress_maker_note_filter()
    data = "\n".join(["-charset", "filename=utf8", "-r", "-ext", "tif", "-ext", "tiff",
                      "-if", cond, "-p", "$FileName", str(folder)]) + "\n"
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"),
                       capture_output=True, timeout=120)
    assert sorted(r.stdout.decode("utf-8").strip().splitlines()) == [
        "compress dev2.tif", "compress dev3.tif"], (cond, r.stdout, r.stderr)


# --- the comparator reads every group it names (round 39's checker, B-1) -----------------------
# One change per group of tw._DIFF_GROUPS, made by exiftool on a copy of the scan: the first
# version of the -G0:1 reading made "IPTC:..." and "Photoshop:..." keys lose their group, and
# the gate passed a changed caption.
GROUP_CHANGES = {
    "XMP-": (["-XMP-dc:Title=Other"], "XMP-dc:Title: Title -> Other"),
    "IPTC:": (["-IPTC:Caption-Abstract=Other"], "IPTC:Caption-Abstract: Caption -> Other"),
    "ExifIFD:": (["-ExifIFD:ExposureTime=1/125"], "ExifIFD:ExposureTime: 0.004 -> 0.008"),
    "GPS:": (["-GPS:GPSLatitude=36.5"], "GPS:GPSLatitude: 35.5 -> 36.5"),
    "InteropIFD:": (["-InteropIFD:InteropIndex=THM"], "InteropIFD:InteropIndex: R98 -> THM"),
    "Photoshop:": (["-Photoshop:XResolution=123"], "Photoshop:XResolution: 300 -> 123"),
    "MakerNotes:": (["-Canon:CanonFirmwareVersion=Firmware Version 9.9.9"],
                    "MakerNotes:Canon:CanonFirmwareVersion: Firmware Version 1.2.3 -> "
                    "Firmware Version 9.9.9"),
}


def make_every_group_scan(folder: Path, name=VICTIM) -> Path:
    """The Canon scan with a value in every group the comparator reads."""
    src = make_canon_scan(folder, name, photoshop=True)
    out = exif(src, "-q", "-overwrite_original", "-XMP-dc:Title=Title",
               "-IPTC:Caption-Abstract=Caption", "-GPS:GPSLatitude=35.5", "-GPS:GPSLatitudeRef=N",
               "-InteropIFD:InteropIndex=R98")
    assert out == "", out
    return src


def test_every_group_of_the_comparator_has_a_case():
    # Since round 48 the comparator reads every group but tw._DIFF_NOT_COMPARED (owner's
    # answer Q4); these are the groups it read before, each still compared.
    assert set(GROUP_CHANGES) == {"XMP-", "IPTC:", "ExifIFD:", "GPS:", "InteropIFD:",
                                  "Photoshop:", "MakerNotes:"}
    assert all(tw.diff_compared(expected.split(": ")[0])
               for _, expected in GROUP_CHANGES.values())


@pytest.mark.parametrize("group", sorted(GROUP_CHANGES))
def test_the_comparator_sees_a_change_in_every_group(tmp_path, group):
    src = make_every_group_scan(tmp_path / ROUTES["pct"])
    changed = src.parent / "changed.tif"
    shutil.copyfile(src, changed)
    assert tw.tiff_metadata_diff(str(src), str(changed)) == []
    args, expected = GROUP_CHANGES[group]
    assert exif(changed, "-q", "-overwrite_original", *args) == ""
    assert tw.tiff_metadata_diff(str(src), str(changed)) == [expected]


def test_the_comparator_sees_an_iptc_dataset_lost(tmp_path):
    src = make_every_group_scan(tmp_path / ROUTES["plain"])
    changed = src.parent / "changed.tif"
    shutil.copyfile(src, changed)
    exif(changed, "-q", "-overwrite_original", "-IPTC:Keywords=k")
    exif(src, "-q", "-overwrite_original", "-IPTC:Keywords=k", "-IPTC:Urgency=5")
    assert tw.tiff_metadata_diff(str(src), str(changed)) == ["IPTC:Urgency lost"]


def test_a_caption_changed_after_the_copy_keeps_the_original(tmp_path, monkeypatch, capsys,
                                                             plain_screen):
    """End to end (the checker's case): an IPTC caption changed right after the copy -- dev5 as
    first committed said OK and replaced the original."""
    src = make_every_group_scan(tmp_path / ROUTES["pct"])
    before = md5(src)
    real_finish = tw.finish_written_tiff

    def finish_then_change(dst, *a, **k):
        done = real_finish(dst, *a, **k)
        exif(dst, "-q", "-overwrite_original", "-IPTC:Caption-Abstract=WRONG")
        return done
    monkeypatch.setattr(tw, "finish_written_tiff", finish_then_change)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done["converted"] == 0, out
    assert ("FAILED: metadata not carried: IPTC:Caption-Abstract: Caption -> WRONG -- original "
            "preserved" in out), out
    assert md5(src) == before and not (src.parent / "OLD_PADDED").exists()


# --- a copy exiftool only warned about (the rule of the removed TestExiftoolCopyGate) ----------

def test_a_copy_that_only_warned_never_lands(tmp_path, monkeypatch, capsys, plain_screen):
    """exiftool exits 0 on a partial copy and only warns ("Sorry, ... isn't writable"). Until
    dev4 the conversion read the warning (_exiftool_copy_failed); now the comparator holds the
    rule: what the copy did not write is a difference, the original stays."""
    src = make_every_group_scan(tmp_path / ROUTES["plain"])
    before = md5(src)
    real = tw.exiftool_commands

    def partial(commands, **k):
        results = real(commands, **k)
        dst = commands[0][-1]
        exif(dst, "-q", "-overwrite_original", "-ExifIFD:ExposureTime=")
        return [tw.ExifResult(r.status, r.output + "Warning: Sorry, ExifIFD:ExposureTime "
                                                   "doesn't exist or isn't writable\n")
                for r in results]
    monkeypatch.setattr(tw, "exiftool_commands", partial)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done["converted"] == 0, out
    assert "FAILED: metadata not carried: ExifIFD:ExposureTime lost -- original preserved" in out
    assert md5(src) == before


# --- every exiftool call of the conversion has a timeout (round 39's checker, N-1) ------------

def test_every_exiftool_call_of_the_conversion_has_a_timeout(tmp_path, monkeypatch, plain_screen):
    src = make_every_group_scan(tmp_path / ROUTES["pct"])
    real = tw.run_captured
    seen = []

    def recording(cmd, timeout=None, input=None):
        if "exiftool" in Path(str(cmd[0])).name.lower():
            seen.append(timeout)
        return real(cmd, timeout=timeout, input=input)
    monkeypatch.setattr(tw, "run_captured", recording)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    assert done == {"converted": 1, "failed": []}
    assert len(seen) >= 4 and all(t and t >= 30 for t in seen), seen


def test_a_hung_exiftool_keeps_the_original(tmp_path, monkeypatch, capsys, plain_screen):
    src = make_every_group_scan(tmp_path / ROUTES["plain"])
    before = md5(src)
    real = tw.run_captured

    def hangs_on_the_gate(cmd, timeout=None, input=None):
        if "exiftool" in Path(str(cmd[0])).name.lower() and b"-struct" in (input or b""):
            raise subprocess.TimeoutExpired(cmd, timeout)
        return real(cmd, timeout=timeout, input=input)
    monkeypatch.setattr(tw, "run_captured", hangs_on_the_gate)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done["converted"] == 0, out
    assert "FAILED: metadata not carried: the metadata cannot be read (exiftool did not finish" \
        in out, out
    assert md5(src) == before


# --- a maker note's file offset (owner's decision 7, round 39's checker S-1) ------------------

def make_pentax_scan(folder: Path, name=VICTIM, offset=True, preview=False) -> Path:
    """A one-page 16-bit PADDED RGB TIFF (II) with a Pentax "AOC" maker note: PreviewImageLength,
    PreviewImageStart -- a FILE OFFSET, which exiftool moves on every rewrite -- and Quality.
    The preview's length is 0, as in a TIFF that took a camera JPEG's maker note without its
    preview (the checker's fixtures); `preview`: 34 bytes of preview, outside the note.
    `offset=False`: the same file without PreviewImageStart. Built under a plain name, renamed."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_pentax_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    w, h = 40, 32
    pix = (np.random.default_rng(7).integers(0, 256, size=(h, w, 3)).astype(np.uint16)
           * 257).astype("<u2").tobytes()
    out = bytearray(b"II*\x00\x00\x00\x00\x00")

    def put(b):
        if len(out) & 1:
            out.append(0)
        at = len(out)
        out.extend(b)
        return at
    strip = put(pix)
    bits = put(struct.pack("<3H", 16, 16, 16))
    make, model = put(b"PENTAX Corporation\x00"), put(b"PENTAX K10D\x00")
    expo = put(struct.pack("<2I", 1, 250))
    prev = put(b"\xff\xd8" + b"\x00" * 30 + b"\xff\xd9")
    ents = ([(0x0003, 4, 1, 34 if preview else 0)] + ([(0x0004, 4, 1, prev)] if offset else [])
            + [(0x0008, 3, 1, 2)])
    mn = (b"AOC\x00II" + struct.pack("<H", len(ents))
          + b"".join(struct.pack("<HHII", *e) for e in ents) + struct.pack("<I", 0))
    mn_at = put(mn)
    exif_entries = [(0x829A, 5, 1, expo), (0x927C, 7, len(mn), mn_at)]
    exif_at = put(struct.pack("<H", 2) + b"".join(struct.pack("<HHII", *e) for e in exif_entries)
                  + struct.pack("<I", 0))
    e = [(256, 3, 1, w), (257, 3, 1, h), (258, 3, 3, bits), (259, 3, 1, 1), (262, 3, 1, 2),
         (271, 2, 19, make), (272, 2, 12, model), (273, 4, 1, strip), (277, 3, 1, 3),
         (278, 3, 1, h), (279, 4, 1, len(pix)), (284, 3, 1, 1), (34665, 4, 1, exif_at)]
    ifd = put(struct.pack("<H", len(e)) + b"".join(struct.pack("<HHII", *x) for x in e)
              + struct.pack("<I", 0))
    out[4:8] = struct.pack("<I", ifd)
    tmp = plain / "pentax.tif"
    tmp.write_bytes(bytes(out))
    dst = folder / name
    os.replace(tmp, dst)
    plain.rmdir()
    return dst


def pentax(path):
    j = exif_json(path)
    return {k: v for k, v in j.items() if k.startswith("Pentax:")}


def test_the_offset_list_is_one_named_list():
    assert tw.MAKER_NOTE_OFFSET_TAGS == frozenset({"PreviewImageStart", "ThumbnailOffset",
                                                   "JpgFromRawStart", "OtherImageStart"})


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_maker_note_offset_may_move_in_the_conversion(tmp_path, route, capsys, plain_screen):
    """exiftool moves the preview and corrects PreviewImageStart on every rewrite: before
    decision 7 the conversion refused every such Nikon, Pentax, Olympus, Casio, Ricoh file."""
    src = make_pentax_scan(tmp_path / ROUTES[route])
    ref = tmp_path / "ref.tif"
    shutil.copyfile(src, ref)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    assert done == {"converted": 1, "failed": []}, capsys.readouterr().out
    a, b = pentax(ref), pentax(src)
    assert a.pop("Pentax:PreviewImageStart") != b.pop("Pentax:PreviewImageStart")
    assert a == b and a["Pentax:Quality"] == 2, (a, b)


def test_a_maker_note_offset_may_move_in_compress(tmp_path, monkeypatch, capsys):
    from tiff_workflow import compress_tiff_zip as cz
    src = make_pentax_scan(tmp_path / ROUTES["pct"])
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    rc = cz.main(["--mode", "1", "--input-dir", str(src.parent), "--workers", "1"])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert pentax(src.parent / "ZIP" / VICTIM)["Pentax:Quality"] == 2


def test_a_maker_note_offset_lost_is_a_difference(tmp_path):
    src = make_pentax_scan(tmp_path / "a")
    without = make_pentax_scan(tmp_path / "b", offset=False)
    assert "MakerNotes:Pentax:PreviewImageStart lost" in tw.tiff_metadata_diff(
        str(src), str(without))


def test_a_maker_note_preview_the_copy_cannot_carry_keeps_the_original(tmp_path, capsys,
                                                                     plain_screen):
    """exiftool does not copy a preview that sits outside the maker note (with or without
    `#`; dev4's `-all:all` lost it too, silently): its length comes back 0, which is a
    difference -- the original stays."""
    src = make_pentax_scan(tmp_path / ROUTES["plain"], preview=True)
    before = md5(src)
    done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=cfg())
    out = capsys.readouterr().out
    assert done["converted"] == 0, out
    assert ("FAILED: metadata not carried: MakerNotes:Pentax:PreviewImageLength: 34 -> 0 -- "
            "original preserved" in out), out
    assert md5(src) == before


def test_a_maker_note_value_that_is_not_an_offset_must_be_equal(tmp_path):
    src = make_pentax_scan(tmp_path / ROUTES["plain"])
    changed = src.parent / "changed.tif"
    shutil.copyfile(src, changed)
    assert exif(changed, "-q", "-overwrite_original", "-Pentax:Quality#=1") == ""
    assert tw.tiff_metadata_diff(str(src), str(changed)) == ["MakerNotes:Pentax:Quality: 2 -> 1"]
