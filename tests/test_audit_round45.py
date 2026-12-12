"""Audit round 45 (3.4.0-dev11): what a rewrite may drop or heal (the audit of 2026-12-10: D-1,
D-3; owner's answers Q9, Q11; plan decision P-4).

- 45.1 (D-1): --generate-thumbnail rebuilds the file from page 0 and dropped every other page
  that was marked REDUCEDIMAGE OR merely smaller than page 0 (Safe Mode's rule): a second photo,
  a page of a document, a REDUCEDIMAGE page at any size -- `OK ... [thumb replaced]`, and in
  mode 8 the page existed nowhere any more. Now ONE strict rule in the common module
  (`tw.thumbnail_page_refusal`, read with tiffraw): marked REDUCEDIMAGE and strictly smaller, or
  a camera's unmarked page (no MASK marker, strictly smaller, at most
  `tw.THUMBNAIL_UNMARKED_MAX_SIDE` on its long side); both hold nothing outside
  `tw.THUMBNAIL_PAGE_OWN`. Anything else is `ERROR (--generate-thumbnail refused) | <name> |
  would drop page N (...): not a thumbnail`.
- 45.2 (D-3): a Deflate source with a strip that does not inflate was rewritten by
  --recompress-zip as a valid ZIP (libtiff does not check a strip's Adler-32), OK, and the
  recoverable original was replaced. Now `tiffraw.check_deflate` reads the source first, in a
  real run: `tiffraw.TiffDamaged` -> `ERROR (source damaged: ... - original untouched)`, exit 1;
  a structure it does not read is no verdict. Delete OLD_TIFFs keeps a pair whose backup is
  damaged.

Real ImageMagick and exiftool, compress run in process; every fixture in a hostile folder
(Japanese, [ ], a space, '%', parentheses), built under a plain name and renamed.
"""

import hashlib
import json
import os
import shutil
import sys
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

from test_audit_round39 import ROUTES  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
need_tools = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")
NAME = "0014_14 (2).tif"

#: What the 17 camera thumbnail pages of the fixtures hold beyond the structural tags (Fuji
#: Hyper Utility, Nikon E990, NX Studio; read with tiffraw): FillOrder, X/YPosition,
#: PageNumber, WhitePoint, PrimaryChromaticities -- and Orientation/resolution. (tifffile does
#: not write FillOrder, 266; the rule's list has it.)
CAMERA_PAGE_TAGS = [(286, "2I", 1, (0, 1), True),
                    (287, "2I", 1, (0, 1), True), (297, "H", 2, (1, 2), True),
                    (318, "2I", 2, (313, 1000, 329, 1000), True),
                    (319, "2I", 6, (64, 100, 33, 100, 30, 100, 60, 100, 15, 100, 6, 100), True),
                    (274, "H", 1, 1, True)]


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def compress(folder: Path, monkeypatch, capsys, mode, *extra):
    """compress of this version on `folder`, in this process: (exit code, screen)."""
    from tiff_workflow import compress_tiff_zip as cz
    monkeypatch.chdir(folder.parent)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    if "TIFFWORKFLOW_NO_GAIN" not in os.environ:
        monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    rc = cz.main(["--mode", str(mode), "--input-dir", str(folder), "--workers", "1", *extra])
    return rc, capsys.readouterr().out


def two_pages(folder: Path, page1, name=NAME, subfiletype=None, extratags=(), page0=(600, 800),
              compression=None):
    """A two-page RGB TIFF in `folder`: page 0 of `page0` (h, w), page 1 of `page1` (h, w) with
    `subfiletype` (None: no tag) and `extratags`, nothing else (no Software, no description).
    Built under a plain name. Returns its path."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_{os.getpid()}.tif"
    rng = np.random.default_rng(45)
    p0 = rng.integers(0, 256, size=(*page0, 3)).astype(np.uint8)
    p1 = rng.integers(0, 256, size=(*page1, 3)).astype(np.uint8)
    kw = {"compression": compression} if compression else {}
    with tifffile.TiffWriter(str(plain)) as w:
        w.write(p0, photometric="rgb", metadata=None, software=False, **kw)
        w.write(p1, photometric="rgb", metadata=None, software=False, extratags=list(extratags),
                **({} if subfiletype is None else {"subfiletype": subfiletype}), **kw)
    final = folder / name
    os.replace(plain, final)
    return final


def pages_of(path):
    with tifffile.TiffFile(str(path)) as t:
        return [(pg.shape, int(pg.subfiletype)) for pg in t.pages]


# --- 45.1: --generate-thumbnail drops only a thumbnail ------------------------------------------

REFUSED = "ERROR (--generate-thumbnail refused) | " + NAME + " | would drop page 1 ({}): not a thumbnail"


@need_tools
@pytest.mark.parametrize("case, page1, subfiletype, extratags, what", [
    # d_e2e_mode8.py thumbdrop: a second photo, smaller than page 0, no marker
    ("second photo", (450, 600), None, (), "600x450"),
    # thumbdrop_page: a page of a document (SubfileType PAGE), smaller, with its own Software
    ("document page", (300, 500), 2, [(305, "s", 0, "ScanApp 1.0", True)], "500x300, tags 305"),
    # thumbdrop_fullsize: marked REDUCEDIMAGE but larger than page 0
    ("reduced but big", (700, 900), 1, (), "900x700"),
    # SilverFast: a REDUCEDIMAGE preview that holds the film's name (35244)
    ("preview with 35244", (150, 200), 1, [(35244, "s", 0, "Kodak Gold 200", True)],
     "200x150, tags 35244"),
    # a smaller page marked MASK (a scanner's IR at preview size)
    ("small mask", (120, 160), None, [(254, "I", 1, 4, True)], "160x120, mask"),
], ids=lambda v: v if isinstance(v, str) else None)
def test_a_page_that_is_not_a_thumbnail_is_refused_in_mode_8(tmp_path, monkeypatch, capsys, case,
                                                             page1, subfiletype, extratags, what):
    """dev10: `OK (Uncompressed -> ZIP) [thumb replaced]`, the page gone for good (mode 8)."""
    folder = tmp_path / ROUTES["pct"]
    src = two_pages(folder, page1, subfiletype=subfiletype, extratags=extratags)
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 1, out
    assert REFUSED.format(what) in out, out
    assert md5(src) == before and sorted(p.name for p in folder.iterdir()) == [NAME], out


@need_tools
def test_a_camera_thumbnail_without_a_marker_is_replaced(tmp_path, monkeypatch, capsys):
    """The 17 camera TIFFs (Fuji Hyper Utility 160x120, NX Studio 107x160): no REDUCEDIMAGE, only
    what a camera writes on every page -- replaced, as before."""
    folder = tmp_path / ROUTES["pct"]
    src = two_pages(folder, (120, 160), subfiletype=2, extratags=CAMERA_PAGE_TAGS)
    s = tiffraw.read_structure(str(src))
    held = {c for c in s.pages[1].tags if c not in tw.STRUCTURAL_TAGS}
    assert {254, 286, 287, 297, 318, 319} <= held, sorted(held)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 0 and f"OK (Uncompressed -> ZIP) [thumb replaced] | {NAME}" in out, out
    pages = pages_of(src)
    assert pages[0][0] == (600, 800, 3) and pages[1][1] == 1 and len(pages) == 2, pages


@need_tools
def test_a_marked_capture_one_thumbnail_is_replaced(tmp_path, monkeypatch, capsys):
    """Capture One: a 160 px page marked REDUCEDIMAGE, nothing of its own."""
    folder = tmp_path / ROUTES["pct"]
    src = two_pages(folder, (107, 160), subfiletype=1)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 0 and f"[thumb replaced] | {NAME}" in out, out
    assert len(pages_of(src)) == 2


@need_tools
def test_the_dry_run_reports_the_refusal(tmp_path, monkeypatch, capsys):
    """dev10: `DRY (Uncompressed -> ZIP) [thumb replaced]`, a promise the real run would keep."""
    folder = tmp_path / ROUTES["pct"]
    src = two_pages(folder, (450, 600))
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail", "--dry-run")
    assert REFUSED.format("600x450") in out and "DRY" not in out.split(NAME)[0][-40:], out
    assert md5(src) == before


@need_tools
def test_skip_compressed_with_thumb_over_a_multi_page_zip_is_refused(tmp_path, monkeypatch, capsys):
    """A ZIP whose page 1 is a second photo, not marked: --skip-compressed-with-thumb rewrites a
    compressed file without a REDUCEDIMAGE page to add one -- and dropped the photo."""
    folder = tmp_path / ROUTES["pct"]
    src = two_pages(folder, (450, 600), compression="zlib")
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail",
                       "--skip-compressed-with-thumb")
    assert rc == 1 and REFUSED.format("600x450") in out, out
    assert md5(src) == before


def structure_with(page1_tags, page1=(120, 160), page0=(600, 800)):
    """A tiffraw-like structure of two pages for the units (no file)."""
    def tag(v):
        return tiffraw.Tag(4, 1, int(v).to_bytes(4, "little"), 0, 4)
    p0 = SimpleNamespace(tags={256: tag(page0[1]), 257: tag(page0[0])})
    tags = {256: tag(page1[1]), 257: tag(page1[0])}
    tags.update({c: tag(v) for c, v in page1_tags.items()})
    return SimpleNamespace(byteorder="<", pages=[p0, SimpleNamespace(tags=tags)])


def test_the_one_thumbnail_rule():
    r = tw.thumbnail_page_refusal
    assert r(structure_with({254: 1}), 1) == ""                               # marked
    assert r(structure_with({}), 1) == ""                                     # a camera's
    assert r(structure_with({254: 2, 266: 1, 297: 0, 318: 0}), 1) == ""       # PAGE + its tags
    assert r(structure_with({}, page1=(400, 513)), 1) == "513x400"            # unmarked, > 512
    assert r(structure_with({254: 1}, page1=(400, 513)), 1) == ""             # marked: any size
    assert r(structure_with({254: 1}, page1=(600, 700)), 1) == "700x600"      # not smaller
    assert r(structure_with({254: 4}), 1) == "160x120, mask"
    assert r(structure_with({254: 1, 34675: 1}), 1) == "160x120, tags 34675"  # an ICC of its own
    assert tw.THUMBNAIL_UNMARKED_MAX_SIDE == 512
    assert tw.marked_thumbnail(True, 159, 119, 160, 120)
    assert not tw.marked_thumbnail(True, 160, 119, 160, 120)
    assert not tw.marked_thumbnail(False, 10, 10, 160, 120)


def test_the_wizard_s_two_classifiers_give_the_same_answers():
    """_image_page_indices (the purge) and the padded conversion ask the marked half only: a
    camera's unmarked page is still an image page there (being wrong deletes a backup)."""
    assert ct._image_page_indices([("", 800, 600), ("REDUCEDIMAGE", 160, 120)]) == [0]
    assert ct._image_page_indices([("", 800, 600), ("", 160, 120)]) == [0, 1]
    assert ct._image_page_indices([("", 800, 600), ("REDUCEDIMAGE", 800, 600)]) == [0, 1]
    assert ct._image_page_indices([("", 800, 600), ("MASK", 800, 600)]) == [0, 1]
    assert 34675 not in tw.THUMBNAIL_PAGE_OWN and 35244 not in tw.THUMBNAIL_PAGE_OWN
    assert not hasattr(ct, "_THUMBNAIL_PAGE_OWN")


# --- 45.2: a damaged Deflate source is not rewritten ---------------------------------------------

def deflate_tiff(folder: Path, name=NAME, damaged=True, noise=False, bigtiff=False) -> Path:
    """A Capture One-like ZIP (Deflate, no predictor, strips of 64 rows) in `folder`. `damaged`:
    one bit of its middle strip flipped where libtiff (magick) still reads the file with exit 0
    -- other pixels, silently -- and the stream fails its Adler-32 (tiffraw.TiffDamaged).
    `noise`: random pixels (the predictor gains nothing). Built under a plain name."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_deflate_{os.getpid()}.tif"
    if noise:
        img = (np.random.default_rng(3).integers(0, 256, size=(600, 800, 3))
               * 257).astype(np.uint16)
    else:
        yy, xx = np.indices((600, 800))
        img = np.stack([(xx * 60) % 65536, (yy * 90) % 65536, ((xx + yy) * 30) % 65536],
                       -1).astype(np.uint16)
    tifffile.imwrite(str(plain), img, photometric="rgb", compression="zlib", predictor=False,
                     rowsperstrip=64, metadata=None, bigtiff=bigtiff)
    if damaged:
        at, flip = _silent_damage(plain, (noise, bigtiff))
        data = bytearray(plain.read_bytes())
        data[at] ^= flip
        plain.write_bytes(bytes(data))
    final = folder / name
    os.replace(plain, final)
    return final


_DAMAGE: dict = {}


def _silent_damage(clean: Path, key):
    """(offset, flip) of one bit in the middle strip of `clean` that tiffraw refuses as damaged
    while ImageMagick still decodes the file with exit 0 -- the auditor's search
    (d_damaged_deflate_source.py), cached per fixture kind."""
    if key in _DAMAGE:
        return _DAMAGE[key]
    with tifffile.TiffFile(str(clean)) as t:
        offs, cnts = t.pages[0].dataoffsets, t.pages[0].databytecounts
    k = len(offs) // 2
    data0 = clean.read_bytes()
    trial = clean.with_name("trial.tif")
    for delta in range(10, cnts[k] - 10, max(1, cnts[k] // 300)):
        for flip in (0x01, 0x10, 0x80):
            bad = bytearray(data0)
            bad[offs[k] + delta] ^= flip
            trial.write_bytes(bytes(bad))
            try:
                tiffraw.check_deflate(str(trial))
                continue
            except tiffraw.TiffRawError:     # (the base class: the fixture is the same on dev10)
                pass
            if tw.magick_probe([str(trial), "null:"]).exit_code == 0:
                trial.unlink()
                _DAMAGE[key] = (offs[k] + delta, flip)
                return _DAMAGE[key]
    trial.unlink()
    raise AssertionError("no silent damage found")


def test_damaged_and_unreadable_are_two_answers(tmp_path):
    good = deflate_tiff(tmp_path / ROUTES["pct"] / "a", damaged=False)
    assert tiffraw.check_deflate(str(good)).verified == [0]
    bad = deflate_tiff(tmp_path / ROUTES["pct"] / "b")
    with pytest.raises(tiffraw.TiffDamaged, match="does not inflate"):
        tiffraw.check_deflate(str(bad))
    cut = tmp_path / "cut [x].tif"
    cut.write_bytes(good.read_bytes()[:len(good.read_bytes()) // 2])
    with pytest.raises(tiffraw.TiffDamaged, match="outside the file|cut short"):
        tiffraw.check_deflate(str(cut))
    not_tiff = tmp_path / "伊豆沼 [x].tif"
    not_tiff.write_bytes(b"not a TIFF at all")
    with pytest.raises(tiffraw.TiffRawError) as e:
        tiffraw.check_deflate(str(not_tiff))
    assert not isinstance(e.value, tiffraw.TiffDamaged)
    assert tw.zip_integrity(str(bad)) is False          # the output's check: unchanged


@need_tools
@pytest.mark.parametrize("mode", [8, 9])
def test_a_damaged_deflate_source_is_not_rewritten(tmp_path, monkeypatch, capsys, mode):
    """d_damaged_deflate_source.py. dev10: `OK (Adobe Deflate -> ZIP, recompressed ...)`, the
    damaged original replaced (mode 8) or moved to OLD_TIFFs (mode 9)."""
    folder = tmp_path / ROUTES["pct"]
    src = deflate_tiff(folder)
    assert tw.magick_probe([str(src), "null:"]).exit_code == 0     # magick reads it, silent
    before = md5(src)
    rc, out = compress(folder, monkeypatch, capsys, mode, "--recompress-zip")
    assert rc == 1, out
    assert f"ERROR (source damaged: page 0: a strip does not inflate (" in out, out
    assert f"- original untouched) | {NAME}" in out, out
    assert md5(src) == before
    assert sorted(p.name for p in folder.iterdir()) == [NAME], out


@need_tools
def test_a_damaged_source_is_never_remembered_as_no_gain(tmp_path, monkeypatch, capsys):
    """Random pixels: the predictor gains nothing. dev10 wrote the damaged file into the no-gain
    memory ("SKIP (no gain expected ...)"), and no later run read it again."""
    folder = tmp_path / ROUTES["pct"]
    deflate_tiff(folder, noise=True)
    memory = tmp_path / "no gain [x].json"
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", str(memory))
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip")
    remembered = json.loads(memory.read_text(encoding="utf-8")) if memory.exists() else {}
    assert NAME.lower() not in json.dumps(remembered, ensure_ascii=False).lower(), out
    assert rc == 1 and "ERROR (source damaged:" in out, out


@need_tools
def test_a_healthy_capture_one_zip_is_rewritten_as_before(tmp_path, monkeypatch, capsys):
    folder = tmp_path / ROUTES["pct"]
    src = deflate_tiff(folder, damaged=False)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip")
    assert rc == 0 and f"OK (Adobe Deflate -> ZIP, recompressed:" in out, out
    tiffraw.check_deflate(str(src))


@need_tools
def test_a_bigtiff_source_goes_on_as_before(tmp_path, monkeypatch, capsys):
    """A healthy BigTIFF ZIP: tiffraw reads it, nothing is damaged, the run is what it was."""
    folder = tmp_path / ROUTES["pct"]
    deflate_tiff(folder, damaged=False, bigtiff=True)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip")
    assert rc == 0 and "OK (" in out and "source damaged" not in out, out


@need_tools
def test_a_structure_tiffraw_does_not_read_is_no_verdict(tmp_path, monkeypatch, capsys):
    """check_deflate's plain TiffRawError ("cannot parse") says nothing about the file: the run
    goes on as before."""
    folder = tmp_path / ROUTES["pct"]
    src = deflate_tiff(folder, damaged=False)
    real = tiffraw.check_deflate

    def unparsed(path, chunk=1 << 20):
        if os.path.normcase(str(path)) == os.path.normcase(str(src)):
            raise tiffraw.TiffRawError("page 0: 3 strips for 10x1")
        return real(path, chunk)        # the output's own check (zip_integrity) as it is
    monkeypatch.setattr(tw.tiffraw, "check_deflate", unparsed)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip")
    assert rc == 0 and "OK (Adobe Deflate -> ZIP, recompressed:" in out, out


@need_tools
def test_the_dry_run_does_not_inflate(tmp_path, monkeypatch, capsys):
    folder = tmp_path / ROUTES["pct"]
    deflate_tiff(folder)
    called = []
    monkeypatch.setattr(tw.tiffraw, "check_deflate", lambda *a, **k: called.append(a))
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip", "--dry-run")
    assert rc == 0 and "DRY (Adobe Deflate -> ZIP, recompress) | " + NAME in out, out
    assert called == []


from test_audit_round40 import purge  # noqa: E402  (Delete OLD_TIFFs, answered yes)


@need_tools
def test_delete_old_tiffs_keeps_a_damaged_backup(tmp_path, monkeypatch, capsys):
    """A damaged Deflate backup and the same bytes in the parent folder: libtiff reads both the
    same, every gate of dev10 said IDENTICAL, and the backup was deleted."""
    folder = tmp_path / ROUTES["pct"]
    backup = deflate_tiff(folder / "OLD_TIFFs")
    shutil.copyfile(backup, folder / NAME)
    before = md5(backup)
    match, detail = ct._compare_tiff_metadata(backup, folder / NAME)
    assert match is False and detail.startswith(
        "BACKUP_DAMAGED (the backup is damaged: page 0: a strip does not inflate ("), detail
    assert detail.endswith(" - both kept)"), detail
    purge(monkeypatch, folder)
    out = capsys.readouterr().out
    assert backup.is_file() and md5(backup) == before, out
    assert "BACKUP_DAMAGED" in out, out


# --- the purge: a backup whose preview a thumbnail REPLACED ---------------------------------------

def copy_with_a_new_thumbnail(folder: Path) -> Path:
    """The copy compress before 3.4.0-dev11 wrote of round 40's scan (make_scan) with
    --generate-thumbnail: page 0 the same, page 1 a thumbnail of its own (other size, other
    pixels, SubfileType 1, nothing else) -- the preview it replaced is gone."""
    from test_audit_round40 import SCAN_TAGS
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder.parent / f"_plain_copy_{os.getpid()}.tif"
    main = np.random.default_rng(40).integers(0, 256, size=(48, 64, 3)).astype(np.uint8)
    with tifffile.TiffWriter(str(tmp)) as w:
        w.write(main, photometric="rgb", resolution=(300, 300), resolutionunit=2, metadata=None,
                software="SilverFast 8.8.0 r25", extratags=list(SCAN_TAGS))
        w.write(main[::2, ::2], photometric="rgb", metadata=None, subfiletype=1, software=False)
    final = folder / NAME
    os.replace(tmp, final)
    return final


@pytest.mark.parametrize("preview, verdict", [
    # dev10: True, "IDENTICAL (64x48, 1 image page(s), thumbnail regenerated)" -- deleted
    ("35244", (False, "METADATA_MISMATCH (page 1 (a thumbnail page the copy regenerated): "
                      "tag 35244 lost)")),
    ("nothing", (True, "IDENTICAL (64x48, 1 image page(s), thumbnail regenerated)")),
])
def test_delete_old_tiffs_keeps_a_backup_whose_preview_a_thumbnail_replaced(
        tmp_path, monkeypatch, capsys, preview, verdict):
    """A REDUCEDIMAGE preview holding a scanner's 35244, replaced by compress's own thumbnail
    (what --generate-thumbnail did before 3.4.0-dev11): the page count is the same, page 0 the
    same, so the gate compared page 0 alone and the backup -- the only copy of the 35244 -- was
    deleted. A preview that held nothing of its own still lets the backup go."""
    from test_audit_round40 import PREVIEW_35244, make_scan
    folder = tmp_path / ROUTES["pct"]
    backup = make_scan(folder / "OLD_TIFFs", name=NAME,
                       preview=PREVIEW_35244 if preview == "35244" else ())
    copy = copy_with_a_new_thumbnail(folder)
    assert ct._compare_tiff_metadata(backup, copy) == verdict
    before = md5(backup)
    purge(monkeypatch, folder)
    out = capsys.readouterr().out
    if verdict[0]:
        assert not backup.exists(), out
    else:
        assert backup.is_file() and md5(backup) == before, out
        assert f"{verdict[1]} -- {ct._KEEP_IT}" in out, out


# --- the orchestrator's conditions on A (Q9): the six tags count on an EXTRA page only -----------

SIX = (266, 286, 287, 297, 318, 319)


def one_page(folder: Path, name, white=(313, 1000, 329, 1000)) -> Path:
    """A one-page RGB TIFF whose page 0 holds WhitePoint `white` and fixed chromaticities."""
    folder.mkdir(parents=True, exist_ok=True)
    tmp = folder.parent / f"_plain_one_{os.getpid()}.tif"
    main = np.random.default_rng(7).integers(0, 256, size=(48, 64, 3)).astype(np.uint8)
    tifffile.imwrite(str(tmp), main, photometric="rgb", metadata=None, software=False,
                     extratags=[(318, "2I", 2, white, True),
                                (319, "2I", 6, (64, 100, 33, 100, 30, 100, 60, 100, 15, 100,
                                                6, 100), True)])
    final = folder / name
    os.replace(tmp, final)
    return final


@pytest.mark.parametrize("thumb_page", [False, True])
def test_page_0_s_white_point_is_still_compared(tmp_path, thumb_page):
    """The six tags are no one's data only on an extra page: on page 0 a WhitePoint that changed
    is a difference, also on the --generate-thumbnail path (thumb_page)."""
    folder = tmp_path / ROUTES["pct"]
    src = one_page(folder / "a", NAME)
    dst = one_page(folder / "b", NAME, white=(3127, 10000, 3290, 10000))
    diff = tw.tiff_metadata_diff(str(src), str(dst), thumb_page=thumb_page)
    assert any("318" in d or "WhitePoint" in d for d in diff), diff
    # FillOrder, X/YPosition and PageNumber are ImageMagick's own on every page since round 36
    # (REWRITE_MAY_CHANGE, unchanged here); the two colorimetry tags are compared on page 0.
    # (286/287 left REWRITE_MAY_CHANGE in audit round 47, C-3: still on THUMBNAIL_PAGE_OWN.)
    assert set(SIX) & tw.REWRITE_MAY_CHANGE == {266, 297}
    assert {286, 287} <= tw.THUMBNAIL_PAGE_OWN
    assert not {318, 319} & (tw.REWRITE_MAY_CHANGE | tw.THUMBNAIL_PAGE_MAY_CHANGE)
    assert set(SIX) <= tw.THUMBNAIL_PAGE_OWN


LOMO = "TIFF_scans_varied/rgb8_84mp__lomo400.tif"


@pytest.mark.skipif(not (Path(os.environ.get("TW_FIXTURES", "-")) / LOMO).is_file(),
                    reason="TW_FIXTURES with TIFF_scans_varied/rgb8_84mp__lomo400.tif")
def test_lomo400_s_preview_with_an_icc_is_refused():
    """A real SilverFast scan (read in place, never written): page 1 is a REDUCEDIMAGE preview
    1438x1043 that carries its own ICC profile -- not a thumbnail. dev10: ok, "thumb-replaced"."""
    ts = tw.thumbnail_safe_source(str(Path(os.environ["TW_FIXTURES"]) / LOMO))
    assert not ts.ok and ts.reason == ("would drop page 1 (1438x1043, tags 34675): "
                                       "not a thumbnail"), ts


ICC_PAGE = ((34675, 7, 128, bytes(128), True),)
#: (tifffile does not write FillOrder, 266: the unit test has it)
SIX_PAGE = ((286, "2I", 1, (0, 1), True), (287, "2I", 1, (0, 1), True),
            (297, "H", 2, (1, 2), True), (318, "2I", 2, (313, 1000, 329, 1000), True),
            (319, "2I", 6, (64, 100, 33, 100, 30, 100, 60, 100, 15, 100, 6, 100), True))


@pytest.mark.parametrize("preview, verdict", [
    # loosened by exactly the six: a removed page holding them is a thumbnail's (dev10: kept)
    ("six", (True, "IDENTICAL (64x48, 1 image page(s), thumbnail removed)")),
    # still a loss: 35244 (round 40's test) and an ICC
    ("icc", (False, "METADATA_MISMATCH (page 1 (a thumbnail page the copy does not have): "
                    "tag 34675 lost)")),
    ("35244", (False, "METADATA_MISMATCH (page 1 (a thumbnail page the copy does not have): "
                      "tag 35244 lost)")),
])
def test_the_purge_s_removed_thumbnail_rule_takes_exactly_the_six(tmp_path, preview, verdict):
    """The one list widened by the six camera tags (owner's answer A to Q9) loosens Delete
    OLD_TIFFs' rule for a thumbnail page the copy does not have by exactly those six."""
    from test_audit_round40 import PREVIEW_35244, pair
    extra = {"six": SIX_PAGE, "icc": ICC_PAGE, "35244": PREVIEW_35244}[preview]
    _f, backup, copy = pair(tmp_path, {"preview": extra})
    assert ct._compare_tiff_metadata(backup, copy) == verdict


@need_tools
def test_a_source_that_cannot_be_opened_for_the_check_is_no_verdict(tmp_path, monkeypatch, capsys):
    """An OSError while the strips are read (a file another program holds, a read error) is
    "cannot read", not "damaged": no ERROR of its own, the run goes on and the gates decide."""
    folder = tmp_path / ROUTES["pct"]
    src = deflate_tiff(folder, damaged=False)
    real = tiffraw.check_deflate

    def locked(path, chunk=1 << 20):
        if os.path.normcase(str(path)) == os.path.normcase(str(src)):
            raise PermissionError(13, "The process cannot access the file", str(path))
        return real(path, chunk)
    monkeypatch.setattr(tw.tiffraw, "check_deflate", locked)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip")
    assert rc == 0 and "OK (Adobe Deflate -> ZIP, recompressed:" in out, out
    assert "source damaged" not in out, out
