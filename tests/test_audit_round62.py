"""Audit round 62, first commit (3.4.1-dev1): rule A, B-1 and B-4 E1 of the cross audit of 2026-12-19.

exiftool reads the EXIF, GPS and Interoperability directory of EVERY page, and of a SubIFD, under page 0's
names (ExifIFD, GPS, InteropIFD), and when it copies or writes them the last one read wins. Measured on
v3.4.0:
- compress's metadata copy wrote them all into page 0's, and its gate (one value per tag) did not see it:
  modes 0/9 left page 0 with page 1's date, `WARN (ZIP ok) [private tags lost: 34665]`;
- copy-exif wrote the camera's EXIF (and GPS) into page 1's or the SubIFD's directory too, in place, `OK`.

Both writers now ask tw.folded_directory before they write, and leave such a file alone with a SKIP (the
dry run says the same). The purge gate does not change: a copy an older version wrote of such a file lost a
pointer, so the purge keeps its backup and Restore puts the original back (test 6, a control).

The fixtures are tests/tiffdirs.py's (the state table's shapes S01-S22), in `伊豆沼 [x] 50% (1)`."""

import hashlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffdirs  # noqa: E402
from tiffdirs import E, FOLDED, GPS, INTEROP, SHAPES  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402

HOSTILE = "伊豆沼 [x] 50% (1)"
RULE_A = ["S02_exif_p0_and_p1reduced", "S03_exif_p1_only", "S04_exif_p2_only_3pages", "S05_gps_p0_and_p1",
          "S06_exif_subifd_only"]
LAYOUTS = {"II": ("<", False), "MM": (">", False), "BigTIFF II": ("<", True), "BigTIFF MM": (">", True)}


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def hostile_name(shape):
    """`S02 [1] 50%off.tif`: the shape's number, brackets, a space and a '%'."""
    return f"{shape[:3]} [1] 50%off.tif"


def compress_skip(why, name):
    return f"SKIP (not rewritten - {why}, which exiftool reads as page 0's) | {name}"


def exif_skip(why, name):
    return f"SKIP (EXIF not copied - {why}, which exiftool would write the camera's tags into too) | {name}"


def camera_jpeg(path: Path, plain: Path, *extra):
    """A JPEG with camera EXIF (and `extra` exiftool assignments), made under a plain name and moved."""
    plain.mkdir(parents=True, exist_ok=True)
    tmp = plain / "_camera.jpg"
    subprocess.run(["magick", "-size", "16x16", "xc:gray", str(tmp)], check=True, capture_output=True,
                   timeout=120)
    subprocess.run(["exiftool", "-q", "-overwrite_original", "-EXIF:Make=FUJIFILM", "-EXIF:Model=FinePixS5Pro",
                    "-EXIF:DateTimeOriginal=2024:05:06 07:08:09", *extra, str(tmp)], check=True,
                   capture_output=True, timeout=120)
    shutil.move(str(tmp), str(path))
    return path


GPS_JPEG = ["-GPS:GPSLatitude=38.7", "-GPS:GPSLatitudeRef=N", "-GPS:GPSLongitude=141.1", "-GPS:GPSLongitudeRef=E"]


def copy_exif(folder: Path, monkeypatch, capsys, *extra):
    """copy-exif of this version on `folder`, in this process: (exit code, screen)."""
    from tiff_workflow import copy_exif_to_tiff as cx
    monkeypatch.chdir(folder.parent)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    rc = cx.main(["--input-dir", str(folder), "--workers", "1", *extra])
    return rc, capsys.readouterr().out


# --- 1. rule A, unit ----------------------------------------------------------------------------------

@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("shape", SHAPES)
def test_folded_directory_of_every_shape(tmp_path, shape, layout):
    bo, big = LAYOUTS[layout]
    f = tiffdirs.build(tmp_path / hostile_name(shape), SHAPES[shape], bo, big)
    assert tw.folded_directory(str(f)) == FOLDED.get(shape, "")


ODD = {
    "Interop on page 1": ([{}, dict(interop=INTEROP)], "page 1 has its own Interoperability directory (tag 40965)"),
    "GPS on page 1 only": ([{}, dict(gps=GPS("S"))], "page 1 has its own GPS directory (tag 34853)"),
    "EXIF on page 1 of a full-size page": ([{}, dict(exif=E("x"), subfile=0)],
                                           "page 1 has its own EXIF directory (tag 34665)"),
    "a SubIFD with GPS only": ([dict(subifds=[dict(gps=GPS("N"))])],
                               "page 0 has a SubIFD with its own GPS directory (tag 34853)"),
    "a SubIFD with Interop only": ([dict(subifds=[dict(interop=INTEROP)])],
                                   "page 0 has a SubIFD with its own Interoperability directory (tag 40965)"),
    "a SubIFD on page 1": ([{}, dict(subifds=[dict(exif=E("x"))])],
                           "page 1 has a SubIFD with its own EXIF directory (tag 34665)"),
    "a SubIFD inside a SubIFD": ([dict(subifds=[dict(subifds=[dict()])])],
                                 "page 0 has a SubIFD inside a SubIFD (tag 330)"),
    "EXIF two SubIFDs deep": ([dict(subifds=[dict(subifds=[dict(exif=E("x"))])])],
                              "page 0 has a SubIFD inside a SubIFD (tag 330)"),
    "a SubIFD offset outside the file": ([dict(subifd_offsets=[10 ** 6])], "page 0 has a SubIFD that cannot be read"),
    "a SubIFD offset of 0": ([dict(subifd_offsets=[0])], "page 0 has a SubIFD that cannot be read"),
    "a SubIFD offset into nothing, page 1": ([{}, dict(subifd_offsets=[3])], "page 1 has a SubIFD that cannot be read"),
    "a tag 330 of SHORTs": ([dict(subifds=[dict()], subifd_type=3)], "page 0 has a SubIFD that cannot be read"),
    "20 SubIFDs, EXIF in the 20th": ([dict(subifds=[dict()] * 19 + [dict(exif=E("x"))])],
                                     "page 0 has a SubIFD with its own EXIF directory (tag 34665)"),
    "20 SubIFDs, none with EXIF": ([dict(subifds=[dict()] * 20)], ""),
    "EXIF in the second IFD of a SubIFD's chain": ([dict(subifds=[dict(then=dict(exif=E("x")))])],
                                                   "page 0 has a SubIFD with its own EXIF directory (tag 34665)"),
    "a SubIFD chain that loops": ([dict(subifds=[dict(then=dict(), loop=True)])], ""),
    "a SubIFD typed IFD (13)": ([dict(subifds=[dict(exif=E("x"))], subifd_type=13)],
                                "page 0 has a SubIFD with its own EXIF directory (tag 34665)"),
    "XMP and IPTC on page 1 (out of scope)": ([{}, dict(xmp=tiffdirs.X("p1"), iptc=tiffdirs.K("p1"))], ""),
}


@pytest.mark.parametrize("layout", LAYOUTS)
@pytest.mark.parametrize("case", ODD)
def test_folded_directory_of_the_neighbour_shapes(tmp_path, case, layout):
    pages, why = ODD[case]
    bo, big = LAYOUTS[layout]
    f = tiffdirs.build(tmp_path / "x [1].tif", pages, bo, big)
    assert tw.folded_directory(str(f)) == why


def test_a_bigtiff_subifd_typed_ifd8():
    """BigTIFF writes its offsets as LONG8 (16) or IFD8 (18): both read."""
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        for typ in (16, 18):
            f = tiffdirs.build(Path(d) / f"big{typ}.tif", [dict(subifds=[dict(exif=E("x"))], subifd_type=typ)],
                               "<", True)
            assert tw.folded_directory(str(f)) == FOLDED["S06_exif_subifd_only"]


def test_more_subifd_offsets_than_the_cap_cannot_be_read(tmp_path):
    f = tiffdirs.build(tmp_path / "many.tif", [dict(subifd_offsets=[8] * (tiffraw.MAX_SUBIFDS + 1))])
    assert tw.folded_directory(str(f)) == "page 0 has a SubIFD that cannot be read"
    with pytest.raises(tiffraw.SubIfdError) as e:
        tiffraw.subifd_tags(str(f), {34665})
    assert e.value.page == 0


def test_subifd_tags_reads_every_offset_and_every_page(tmp_path):
    """page_numbers keeps 16 values of a tag: subifd_tags reads all of them."""
    f = tiffdirs.build(tmp_path / "x.tif", [dict(subifds=[dict()] * 30 + [dict(gps=GPS("N"))]),
                                            dict(),
                                            dict(subifds=[dict(subifds=[dict()]), dict(interop=INTEROP)])])
    assert tiffraw.subifd_tags(str(f), set(tw.FOLDED_DIRECTORY_TAGS)) == [{34853}, set(), {330, 40965}]
    assert tiffraw.subifd_tags(str(f), set()) == [set(), set(), {330}]          # 330 is always said


def test_what_is_no_verdict(tmp_path):
    """A file that is no TIFF, one that is not there, and a main chain tiffraw cannot read: "" (compress's
    written_wrong and copy-exif's ZIP step refuse those on their own)."""
    jpeg = tmp_path / "a JPEG named.tif"
    jpeg.write_bytes(b"\xff\xd8\xff\xe0" + b"\0" * 64)
    assert tw.folded_directory(str(jpeg)) == ""
    assert tw.folded_directory(str(tmp_path / "gone.tif")) == ""
    broken = tmp_path / "broken.tif"
    broken.write_bytes(b"II*\0" + (10 ** 6).to_bytes(4, "little") + b"\0" * 64)
    with pytest.raises(tiffraw.TiffRawError):
        tiffraw.page_tags(str(broken), {34665})
    assert tw.folded_directory(str(broken)) == ""
    assert tiffraw.subifd_tags(str(jpeg), {34665}) == []


def test_a_later_page_tiffraw_cannot_read_ends_the_chain_there(tmp_path):
    """page_tags' rule (libtiff's): the chain ends before a page that is no IFD -- its EXIF is not seen,
    as ImageMagick and exiftool do not read that page either."""
    f = tiffdirs.build(tmp_path / "x.tif", [dict(), dict(exif=E("x"))])
    data = bytearray(f.read_bytes())
    s = tiffraw.read_structure(str(f))
    page1 = s.pages[1].offset
    data[page1:page1 + 2] = (0).to_bytes(2, "little")                     # an IFD with 0 entries
    f.write_bytes(bytes(data))
    assert len(tiffraw.page_tags(str(f), {34665})) == 1
    assert tw.folded_directory(str(f)) == ""


# --- 2. compress, end to end --------------------------------------------------------------------------

def rule_a_folder(tmp_path, where=(), names=None, deflate=False):
    """The rule-A shapes S02-S06 and one normal page in `伊豆沼 [x] 50% (1)` (or a subfolder `where` of it)."""
    root = tmp_path / HOSTILE
    folder = root.joinpath(*where)
    folder.mkdir(parents=True)
    files = {}
    for shape in names or RULE_A:
        files[shape] = tiffdirs.build(folder / hostile_name(shape), SHAPES[shape], deflate=deflate)
    files["normal"] = tiffdirs.build(folder / "normal [1] 50%.tif", [dict(exif=E("2001:01:01 00:00:00"))],
                                     deflate=deflate)
    return root, folder, files


COMPRESS_MODES = {"0": (0, ()), "1": (1, ()), "8": (8, ()), "9": (9, ()),
                  "2 into its own folder": (2, ("--output-dir", "{root}")), "5 inside ZIP": (5, ())}


@need_tools
@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry run"])
@pytest.mark.parametrize("how", COMPRESS_MODES)
def test_compress_leaves_a_folded_directory_alone(tmp_path, monkeypatch, capsys, how, dry):
    """v3.4.0: modes 0/9 and 1-7 wrote a copy whose page 0 held page 1's (or the SubIFD's) EXIF or GPS,
    `WARN (ZIP ok) [private tags lost: ...]`; mode 8 said `SKIP (private tags 34665 would be lost)`. Now
    every mode, and its dry run, says the rule-A SKIP: the source as it was, nothing written, exit 0. The
    normal file next to them is compressed (control)."""
    mode, extra = COMPRESS_MODES[how]
    root, folder, files = rule_a_folder(tmp_path, ("ZIP",) if mode == 5 else ())
    before = {k: md5(f) for k, f in files.items()}
    extra = [a.format(root=root) for a in extra]
    rc, out = compress(root if mode in (2, 5) else folder, monkeypatch, capsys, mode,
                       "--no-safe-mode", *extra, *(["--dry-run"] if dry else []))
    assert rc == 0, out
    for shape in RULE_A:
        f = files[shape]
        assert compress_skip(FOLDED[shape], f.name) in out, (shape, out)
        assert md5(f) == before[shape], shape
        for p in root.rglob("*"):
            assert p == f or p.name != f.name, (p, out)      # no copy, nothing in OLD_TIFFs\ or ZIP\
    normal = files["normal"].name
    assert f"{'DRY' if dry else 'OK'} (Uncompressed -> ZIP" in out and f"| {normal}" in out, out


@need_tools
def test_compress_with_safe_mode_says_multi_first(tmp_path, monkeypatch, capsys):
    """S01 (EXIF on page 0 and on a full-size page 1): Safe Mode (the default, and the wizard's) keeps its
    MULTI (control); without Safe Mode, the rule-A SKIP (v3.4.0: a copy with page 1's date)."""
    root, folder, files = rule_a_folder(tmp_path, names=["S01_exif_p0_and_p1full"])
    f = files["S01_exif_p0_and_p1full"]
    before = md5(f)
    rc, out = compress(folder, monkeypatch, capsys, 0)
    assert rc == 0 and "MULTI (2 pages - skipped" in out and f"| {f.name}" in out, out
    assert "which exiftool reads" not in out, out
    rc, out = compress(folder, monkeypatch, capsys, 0, "--no-safe-mode")
    assert rc == 0 and compress_skip(FOLDED["S01_exif_p0_and_p1full"], f.name) in out, out
    assert md5(f) == before
    assert not (folder / "OLD_TIFFs" / f.name).exists()


@need_tools
@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry run"])
def test_compress_recompress_zip_skips_a_folded_directory(tmp_path, monkeypatch, capsys, dry):
    """A Deflate S02 without the predictor is a --recompress-zip candidate: the rule-A SKIP, never
    remembered as no gain."""
    memory = tmp_path / "no gain.json"
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", str(memory))
    root, folder, files = rule_a_folder(tmp_path, names=["S02_exif_p0_and_p1reduced"], deflate=True)
    f = files["S02_exif_p0_and_p1reduced"]
    before = md5(f)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip", *(["--dry-run"] if dry else []))
    assert rc == 0 and compress_skip(FOLDED["S02_exif_p0_and_p1reduced"], f.name) in out, out
    assert md5(f) == before
    assert not memory.exists() or f.name not in memory.read_text(encoding="utf-8")


@need_tools
@pytest.mark.parametrize("dry", [False, True], ids=["run", "dry run"])
def test_compress_generate_thumbnail_order(tmp_path, monkeypatch, capsys, dry):
    """--generate-thumbnail's refusal comes first: S02's thumbnail page holds an EXIF pointer, a tag outside
    THUMBNAIL_PAGE_OWN, so it stays `ERROR (--generate-thumbnail refused)` (control). S06 has one page: the
    rule-A SKIP."""
    root, folder, files = rule_a_folder(tmp_path, names=["S02_exif_p0_and_p1reduced", "S06_exif_subifd_only"])
    before = {k: md5(f) for k, f in files.items()}
    rc, out = compress(folder, monkeypatch, capsys, 1, "--generate-thumbnail", *(["--dry-run"] if dry else []))
    s02, s06 = files["S02_exif_p0_and_p1reduced"], files["S06_exif_subifd_only"]
    assert f"ERROR (--generate-thumbnail refused) | {s02.name}" in out, out
    assert compress_skip(FOLDED["S06_exif_subifd_only"], s06.name) in out, out
    assert rc == 1, out
    assert md5(s02) == before["S02_exif_p0_and_p1reduced"] and md5(s06) == before["S06_exif_subifd_only"]


@need_tools
def test_compress_a_subifd_without_exif_is_as_it_was(tmp_path, monkeypatch, capsys):
    """S22 (a SubIFD with no directory of its own): decision 46's WARN in mode 1, SKIP in mode 8 (control,
    as v3.4.0)."""
    root, folder, files = rule_a_folder(tmp_path, names=["S22_subifd_without_exif"])
    f = files["S22_subifd_without_exif"]
    rc, out = compress(folder, monkeypatch, capsys, 1)
    assert rc == 0 and "[private tags lost: 330]" in out and f"| {f.name}" in out, out
    assert "WARN (ZIP ok)" in out and "which exiftool reads" not in out, out
    shutil.rmtree(folder / "ZIP")
    rc, out = compress(folder, monkeypatch, capsys, 8)
    assert rc == 0 and f"SKIP (private tags 330 would be lost - original untouched) | {f.name}" in out, out


# --- 3. copy-exif, end to end -------------------------------------------------------------------------

EXIF_RULE_A = ["S02_exif_p0_and_p1reduced", "S03_exif_p1_only", "S05_gps_p0_and_p1", "S06_exif_subifd_only",
               "S07_exif_ifd0_and_subifd", "S01_exif_p0_and_p1full"]
EXIF_HOW = {"plain": (), "--compress-zip": ("--compress-zip",), "--output-dir": ("--output-dir", "{out}"),
            "--dry-run": ("--dry-run",), "--compress-zip --dry-run": ("--compress-zip", "--dry-run")}


@need_tools
@pytest.mark.parametrize("how", EXIF_HOW)
def test_copy_exif_leaves_a_folded_directory_alone(tmp_path, monkeypatch, capsys, how):
    """v3.4.0 wrote the camera's EXIF (S05: its GPS) into page 1's or the SubIFD's directory too, in place,
    `OK`; with --compress-zip it wrote it and then said ERROR, exit 1; S01 was MULTI. Now the rule-A SKIP
    before anything is written (and before Safe Mode, so the dry run says the same): the TIFF as it was,
    nothing in --output-dir, exit 0. S22 (a SubIFD without EXIF) still gets its EXIF (control)."""
    root = tmp_path / HOSTILE
    root.mkdir()
    files = {}
    for shape in EXIF_RULE_A + ["S22_subifd_without_exif"]:
        files[shape] = tiffdirs.build(root / hostile_name(shape), SHAPES[shape])
        camera_jpeg(files[shape].with_suffix(".jpg"), tmp_path / "plain",
                    *(GPS_JPEG if shape.startswith("S05") else ()))
    before = {k: md5(f) for k, f in files.items()}
    out_dir = tmp_path / "out 夏 [1]"
    rc, out = copy_exif(root, monkeypatch, capsys, *[a.format(out=out_dir) for a in EXIF_HOW[how]])
    for shape in EXIF_RULE_A:
        f = files[shape]
        assert exif_skip(FOLDED.get(shape) or FOLDED["S02_exif_p0_and_p1reduced"], f.name) in out, (shape, out)
        assert md5(f) == before[shape], shape
    assert not out_dir.exists() or [p.name for p in out_dir.iterdir()] == [hostile_name("S22")], out
    s22 = files["S22_subifd_without_exif"]
    if "--dry-run" in how:
        assert "DRY (EXIF" in out and f"| {s22.name}" in out, out
    elif how == "--compress-zip":
        assert rc == 1 and "ERROR" in out and f"| {s22.name}" in out, out   # decision 46: the 330, as v3.4.0
        return
    else:
        assert f"OK | {s22.name}" in out, out
    assert rc == 0, out


@need_tools
def test_copy_exif_from_a_raf_leaves_a_folded_directory_alone(tmp_path, monkeypatch, capsys):
    """The RAF route asks the same question first (the RAF is not even read)."""
    root = tmp_path / HOSTILE
    root.mkdir()
    f = tiffdirs.build(root / hostile_name("S03_exif_p1_only"), SHAPES["S03_exif_p1_only"])
    (root / (f.stem + ".RAF")).write_bytes(b"FUJIFILMCCD-RAW not read")
    before = md5(f)
    rc, out = copy_exif(root, monkeypatch, capsys)
    assert rc == 0 and exif_skip(FOLDED["S03_exif_p1_only"], f.name) in out, out
    assert md5(f) == before


# --- 5. the owner's normal run: copy-exif's output byte for byte as v3.4.0's ----------------------------

REAL_SESSIONS = {"250309_東京駅_S5Pro": ["_DSF4796.TIF", "_DSF4796.JPG", "_DSF4817_1.TIF", "_DSF4817_2.TIF",
                                        "_DSF4817.JPG", "_DSF4828_1.TIF", "_DSF4828.JPG", "_DSF4853_1.TIF",
                                        "_DSF4853.JPG"],
                 "250428_S3Pro": ["DSCF0092_1.TIF", "DSCF0092.RAF", "DSCF0095_1.TIF", "DSCF0095.RAF"]}


@pytest.fixture(scope="module")
def v340(tmp_path_factory):
    """v3.4.0 itself (`git archive v3.4.0`); skipped where the repository or the tag is not there (TW_GIT_REPO
    names a clone for a copy of the tree without .git)."""
    if shutil.which("git") is None:
        pytest.skip("git not found")
    out = tmp_path_factory.mktemp("v340")
    repo = os.environ.get("TW_GIT_REPO") or str(ROOT)
    arc = subprocess.run(["git", "-C", repo, "archive", "--format=zip", "-o", str(out / "v340.zip"), "v3.4.0"],
                         capture_output=True, timeout=120)
    if arc.returncode != 0:
        pytest.skip(f"no v3.4.0 to run: {arc.stderr.decode(errors='replace')[:200]}")
    import zipfile
    with zipfile.ZipFile(out / "v340.zip") as z:
        z.extractall(out / "tree")
    return out / "tree" / "convert_tiff.py"


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


@need_tools
@pytest.mark.skipif(not os.environ.get("TW_FIXTURES"), reason="TW_FIXTURES (the owner's real fixtures) not set")
@pytest.mark.parametrize("session", REAL_SESSIONS)
def test_copy_exif_on_the_real_sessions_writes_what_v340_wrote(tmp_path, v340, session):
    """The owner's normal run must not change: copy-exif on copies of the real S5 Pro session (5 pairs) and the
    S3 Pro one (2 TIFFs from RAF), by v3.4.0 and by this version -- the same bytes, TIFF by TIFF (copy-exif's
    output is deterministic, the round-62 planner's p08)."""
    src = Path(os.environ["TW_FIXTURES"]) / "fuji_s3s5" / session
    if not src.is_dir():
        pytest.skip(f"{src} not there")
    env = dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="", PYTHONIOENCODING="utf-8")
    hashes = {}
    for who, entry in (("v3.4.0", v340), ("this", ROOT / "convert_tiff.py")):
        folder = tmp_path / who / session
        folder.mkdir(parents=True)
        for name in REAL_SESSIONS[session]:
            shutil.copy2(src / name, folder / name)
        r = subprocess.run([sys.executable, str(entry), "copy-exif", "--input-dir", str(folder), "--workers", "4"],
                           env=env, capture_output=True, timeout=600, cwd=str(tmp_path / who))
        out = r.stdout.decode("utf-8", "replace")
        tifs = [n for n in REAL_SESSIONS[session] if n.endswith(".TIF")]
        assert r.returncode == 0 and f"Done: {len(tifs)} OK" in out, out[-3000:]
        hashes[who] = {n: sha256(folder / n) for n in tifs}
    assert hashes["this"] == hashes["v3.4.0"]
    assert all(hashes["this"][n] != sha256(src / n) for n in hashes["this"])     # the EXIF was written


# --- 6. the purge gate (a control: it does not change) ------------------------------------------------

@need_tools
def test_the_purge_keeps_a_pair_an_older_version_wrote_and_restore_puts_the_original_back(
        tmp_path, monkeypatch, capsys):
    """What v3.4.0's mode 0 left of S02: the original in OLD_TIFFs\\, a ZIP copy in its place whose page 0
    holds page 1's EXIF and whose page 1 has none. Delete OLD_TIFFs keeps the backup (`page 1: tag 34665
    lost`), and Restore with Overwrite puts the original back: every difference is a loss."""
    from test_audit_round40 import purge
    from test_audit_round44 import restore
    folder = tmp_path / HOSTILE
    (folder / "OLD_TIFFs").mkdir(parents=True)
    name = hostile_name("S02")
    original = tiffdirs.build(folder / "OLD_TIFFs" / name, SHAPES["S02_exif_p0_and_p1reduced"])
    copy = tiffdirs.build(folder / name, [dict(exif=E("2001:01:02 00:00:00")), dict()], deflate=True)
    before = md5(original)
    purge(monkeypatch, folder)
    out = capsys.readouterr().out
    assert original.is_file(), out
    assert "page 1: tag 34665 lost" in out, out
    ok, out, _asked = restore(monkeypatch, capsys, folder, overwrite=True)
    assert md5(copy) == before, out                      # the original is back in its place
    assert not original.exists(), out

