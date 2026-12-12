"""Audit round 53 (3.4.0-dev19).

Part A: no backend reads another file than the one it was given. ImageMagick takes `a[1].tif[0]`
for a pattern and opens `a1.tif` when that file is there too: compress --generate-thumbnail wrote
`a[1].tif` from the pixels of `a1.tif`, and the gate compared `a1.tif` with them: `OK`, exit 0. In
mode 8 the photo's own pixels were then in no file (round 52's checker, O1; every version).

Part B: the leftovers earlier rounds' checkers placed here.

Every fixture in a hostile folder (Japanese, [ ], a space; with '%' too where it does not hide the
bug: a '%' in the path is doubled for ImageMagick, and the pattern then matches nothing).
"""

import ast
import copy
import os
import pickle
import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from backends import allow_read, deny_open  # noqa: E402
from test_audit_round34 import COPY_EXIF, make_jpeg  # noqa: E402
from test_audit_round34 import run as run_backend  # noqa: E402
from test_audit_round41 import exif, library, move_tool  # noqa: E402
from test_audit_round44 import keyword_pair, restore  # noqa: E402
from test_audit_round45 import compress, need_tools  # noqa: E402
from test_audit_round46 import FLOAT_SKIP, float_tiff, tifs_under  # noqa: E402
from test_audit_round47 import IRB_TAG, make_tif, no_iptc_tag_anywhere, page_tags  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

#: A roll's folder: no '%' (see above), and the same with one.
ROLL = "190815_伊豆沼_夏 [FINAL]"
ROLL_PCT = "190815_伊豆沼_夏 [FINAL] 50%"
#: (a name ImageMagick reads as a pattern, the name that pattern matches)
TWINS = {"brackets": ("a[1].tif", "a1.tif"), "final": ("0014 [FINAL] 夏.tif", "0014 F 夏.tif"),
         "braces": ("b{1,2}.tif", "b2.tif"), "selector": ("x.tif[0].tif", "x.tif0.tif")}


# --- Part A: the file that is named is the file that is read --------------------------------------

def photo(path: Path, seed: int, size=(96, 128), pages=1, **kw) -> np.ndarray:
    """An uncompressed RGB photo of noise of its own (`seed`), built under a plain name; page 1 a
    smaller one marked as a thumbnail. Returns page 0's pixels."""
    path.parent.mkdir(parents=True, exist_ok=True)
    plain = path.parent.parent / f"plain53_{os.getpid()}.part"
    rng = np.random.default_rng(seed)
    main = rng.integers(0, 65536, (*size, 3), "uint16")
    with tifffile.TiffWriter(str(plain)) as t:
        t.write(main, photometric="rgb", metadata=None, software=False, **kw)
        for _ in range(1, pages):
            t.write(rng.integers(0, 256, (24, 32, 3), "uint8"), photometric="rgb", metadata=None,
                    software=False, subfiletype=1)
    os.replace(plain, path)
    return main


def pixels(path, page=0):
    with tifffile.TiffFile(str(path)) as t:
        return t.pages[page].asarray()


def roll_of_twins(folder: Path, twins: str, ext=".tif"):
    """The two photos of a pair in `folder`: {name: its pixels}."""
    names = [Path(n).stem + ext for n in TWINS[twins]]
    return {n: photo(folder / n, 10 + k) for k, n in enumerate(names)}


def output_of(folder: Path, name: str, mode: int):
    found = [p for p in folder.parent.rglob("*")        # never rglob(name): that is a pattern too
             if p.name == Path(name).stem + ".tif" and p.parent.name != "OLD_TIFFs"
             and (mode in (0, 8, 9) or p != folder / name)]
    assert len(found) == 1, (name, found)
    return found[0]


@need_tools
@pytest.mark.parametrize("thumb", [True, False], ids=["thumb", "plain"])
@pytest.mark.parametrize("mode", [0, 1, 5, 8, 9])
@pytest.mark.parametrize("twins", list(TWINS))
def test_every_photo_is_compressed_from_its_own_pixels(tmp_path, monkeypatch, capsys, twins, mode,
                                                       thumb):
    """Both photos of a pair, so both directions. dev18 with a thumbnail: `OK (Uncompressed ->
    ZIP)`, exit 0, and the output of the bracketed name holds the OTHER photo. Without one the name
    is given to ImageMagick alone, which opens it as written: a control."""
    folder = tmp_path / ROLL
    own = roll_of_twins(folder, twins)
    rc, out = compress(folder, monkeypatch, capsys, mode,
                       *(["--generate-thumbnail"] if thumb else []))
    assert rc == 0 and out.count("OK (Uncompressed -> ZIP)") == 2, out
    for name, want in own.items():
        made = output_of(folder, name, mode)
        assert np.array_equal(pixels(made), want), f"{made.name} holds another photo"
        with tifffile.TiffFile(str(made)) as t:
            assert len(t.pages) == (2 if thumb else 1) and t.pages[0].compression == 8
        if mode in (0, 9):
            assert np.array_equal(pixels(folder / "OLD_TIFFs" / name), want)


@need_tools
@pytest.mark.parametrize("staging", [False, True], ids=["in place", "staging"])
@pytest.mark.parametrize("ext", [".tif", ".tiff"])
def test_mode_8_keeps_the_pixels_of_a_photo_with_a_twin(tmp_path, monkeypatch, capsys, ext,
                                                        staging):
    """Mode 8 with --delete-source: on dev18 the `.tiff` was deleted, or the `.tif` replaced, and the
    photo's pixels were in no file. With and without a --staging-dir."""
    folder = tmp_path / ROLL
    own = roll_of_twins(folder, "final", ext)
    args = ["--generate-thumbnail", "--delete-source"]
    if staging:
        args += ["--staging-dir", str(tmp_path / "stage [1] 夏")]
    rc, out = compress(folder, monkeypatch, capsys, 8, *args)
    assert rc == 0, out
    files = [p for p in folder.iterdir() if p.is_file()]
    assert len(files) == 2, files
    for name, want in own.items():
        assert any(np.array_equal(pixels(p), want) for p in files), f"{name} is in no file"
        assert np.array_equal(pixels(folder / (Path(name).stem + ".tif")), want)


@need_tools
@pytest.mark.parametrize("twins", list(TWINS))
def test_a_photo_whose_twin_is_another_size_or_has_a_thumbnail(tmp_path, monkeypatch, capsys, twins):
    """A photo that has a thumbnail page already (it is replaced), its twin another size: dev18 wrote
    the twin's size under the photo's name."""
    folder = tmp_path / ROLL
    name, twin = TWINS[twins]
    want = photo(folder / name, 21, pages=2)
    other = photo(folder / twin, 22, size=(64, 80))
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 0 and "[thumb replaced]" in out, out
    assert np.array_equal(pixels(folder / name), want)
    assert np.array_equal(pixels(folder / twin), other)
    assert pixels(folder / name, 1).shape[:2] == (96, 128)


@need_tools
def test_a_percent_in_the_path_changes_nothing(tmp_path, monkeypatch, capsys):
    """A control: with '%' in the folder and in both names every photo keeps its pixels (on dev18
    too: the doubled '%%' made the pattern match nothing)."""
    folder = tmp_path / ROLL_PCT
    own = {n: photo(folder / n, 30 + k) for k, n in enumerate(("a[1] 100%dpi.tif", "a1 100%dpi.tif",
                                                               "50%off.tif", "50%%off.tif"))}
    rc, out = compress(folder, monkeypatch, capsys, 8, "--generate-thumbnail")
    assert rc == 0, out
    for name, want in own.items():
        assert np.array_equal(pixels(folder / name), want), name


def thumbnails(folder: Path, monkeypatch, capsys, *args):
    from tiff_workflow import generate_thumbnails as gt
    monkeypatch.chdir(folder.parent)
    rc = gt.main(["--input-dir", str(folder), "--workers", "1", *args])
    return rc, capsys.readouterr().out


@need_tools
@pytest.mark.parametrize("page", ["0", "1", "all"])
@pytest.mark.parametrize("twins", list(TWINS))
def test_every_thumbnail_is_of_its_own_photo(tmp_path, monkeypatch, capsys, twins, page):
    """The size of a page tells whose it is. dev18: `--page 0` and `--page 1` took the twin's page
    (`--page all`, the plain name, is a control)."""
    folder = tmp_path / ROLL
    shapes = {}
    for k, name in enumerate(TWINS[twins]):
        photo(folder / name, 40 + k, size=(96, 128) if k == 0 else (128, 96))
        plain = folder.parent / "more.part"
        with tifffile.TiffWriter(str(plain)) as t:      # two pages, page 1 its own shape
            for shape in ([(96, 128), (48, 120)] if k == 0 else [(128, 96), (120, 48)]):
                t.write(np.full((*shape, 3), 90 + k, "uint8"), photometric="rgb", metadata=None)
        os.replace(plain, folder / name)
        shapes[name] = [(96, 128), (48, 120)] if k == 0 else [(128, 96), (120, 48)]
    rc, out = thumbnails(folder, monkeypatch, capsys, "--page", page, "--format", "tif",
                         "--size", "32")
    assert rc == 0, out
    for name, pages in shapes.items():
        made = folder / f"{Path(name).stem}_thumb.tif"
        for i, (h, w) in enumerate(pages if page == "all" else [pages[int(page)]]):
            th, tw_ = pixels(made, i).shape[:2]
            assert (th > tw_) == (h > w), f"{made.name}: a thumbnail of the other photo"


@need_tools
def test_a_page_that_is_not_there_is_an_error(tmp_path, monkeypatch, capsys):
    """--page 3 of a one-page file with a pattern name: refused, as for any other name."""
    folder = tmp_path / ROLL
    photo(folder / "a[1].tif", 1)
    rc, out = thumbnails(folder, monkeypatch, capsys, "--page", "3")
    assert rc == 1 and "ERROR (magick failed) | a[1].tif" in out, out
    assert [p.name for p in folder.iterdir()] == ["a[1].tif"]


@need_tools
def test_remove_judges_a_thumbnail_by_its_own_size_and_its_largest_page(tmp_path, monkeypatch,
                                                                        capsys):
    """thumbnails --remove deletes a `*_thumb.tif` no larger than --size. dev18 asked the twin's size
    (`a[1]_thumb.tif`, a photo of 600 px, was deleted because `a1_thumb.tif` is small), and page 0
    alone (round 41's m1: a small first page, the photo on page 1)."""
    folder = tmp_path / ROLL
    photo(folder / "a[1]_thumb.tif", 1, size=(400, 600))
    photo(folder / "a1_thumb.tif", 2, size=(24, 32))
    plain = tmp_path / "two.part"
    with tifffile.TiffWriter(str(plain)) as t:
        t.write(np.zeros((24, 32, 3), "uint8"), photometric="rgb", metadata=None)
        t.write(np.zeros((400, 600, 3), "uint8"), photometric="rgb", metadata=None)
    os.replace(plain, folder / "夏 small first_thumb.tif")
    rc, out = thumbnails(folder, monkeypatch, capsys, "--remove")
    left = sorted(p.name for p in folder.iterdir())
    assert left == ["a[1]_thumb.tif", "夏 small first_thumb.tif"], out
    assert out.count("600x400 is larger than --size 256 - kept") == 2, out


@need_tools
@pytest.mark.parametrize("twins", list(TWINS))
def test_the_pixel_gates_compare_the_files_they_are_given(tmp_path, twins):
    """The two pixel gates on two FINAL names, each with a twin beside it: the photos differ, their
    twins are the same picture. dev18 answered "identical"."""
    name, twin = TWINS[twins]
    a, b = tmp_path / ROLL / "A 夏", tmp_path / ROLL / "B 夏"
    photo(a / name, 1, pages=2)
    photo(b / name, 2, pages=2)
    photo(a / twin, 3, pages=2)
    photo(b / twin, 3, pages=2)
    assert not tw.pixel_identical(str(a / name), str(b / name))
    assert not tw.thumb_output_matches_source(str(a / name), str(b / name), 2)
    # ... and the same photo under both is identical, page by page
    shutil.copy(a / name, b / name)
    assert tw.pixel_identical(str(a / name), str(b / name))
    assert tw.thumb_output_matches_source(str(a / name), str(b / name), 2)


@need_tools
def test_a_difference_on_the_second_page_is_seen(tmp_path):
    """The gate for a pattern name compares every page: one sample of page 1 is another value."""
    folder = tmp_path / ROLL
    for n, last in (("a[1].tif", 7), ("c[1].tif", 8)):
        plain = tmp_path / "p.part"
        folder.mkdir(exist_ok=True)
        with tifffile.TiffWriter(str(plain)) as t:
            t.write(np.full((40, 60, 3), 500, "uint16"), photometric="rgb", metadata=None)
            second = np.full((40, 60, 3), 7, "uint16")
            second[20, 30, 1] = last
            t.write(second, photometric="rgb", metadata=None)
        os.replace(plain, folder / n)
    a, b = str(folder / "a[1].tif"), str(folder / "c[1].tif")
    assert tw.thumb_output_matches_source(a, b, 2), "page 0 is the same"
    assert not tw.pixel_identical(a, b)


@need_tools
def test_a_cut_picture_is_a_difference(tmp_path):
    """ImageMagick repeats the edge of the smaller picture, so a photo with a flat border and its own
    cut inside that border are RMSE 0: the width and height are the metadata gate's, page by page.
    dev18: no gate of a rewrite saw it."""
    folder = tmp_path / ROLL_PCT
    want = photo(folder / "a 夏.tif", 1).copy()
    want[90:] = 40
    plain = tmp_path / "cut.part"
    for n, data in (("a 夏.tif", want), ("b 夏.tif", want[:95])):
        tifffile.imwrite(str(plain), data, photometric="rgb", metadata=None, software=False)
        os.replace(plain, folder / n)
    a, b = str(folder / "a 夏.tif"), str(folder / "b 夏.tif")
    assert tw.pixel_identical(a, b), "what the pixel gate cannot see"
    assert any("pixels" in d for d in tw.tiff_metadata_diff(a, b)), tw.tiff_metadata_diff(a, b)
    assert tw.tiff_metadata_diff(a, a) == []


@need_tools
def test_the_predictor_sample_is_of_the_photo_itself(tmp_path):
    """tw.predictor_probe decides how the file is written (--zip-predictor auto, --recompress-zip):
    the sample of `a[1].tif` was the twin's."""
    folder = tmp_path / ROLL
    photo(folder / "a[1].tif", 1, size=(200, 160))
    photo(folder / "plain 夏.tif", 1, size=(200, 160))
    flat = tmp_path / "flat.part"
    tifffile.imwrite(str(flat), np.zeros((200, 160, 3), "uint16"), photometric="rgb")
    os.replace(flat, folder / "a1.tif")
    probe = tw.predictor_probe(str(folder / "a[1].tif"), 160, 200)
    assert probe is not None
    assert probe == tw.predictor_probe(str(folder / "plain 夏.tif"), 160, 200)


@need_tools
def test_a_photo_that_is_gone_is_not_its_twin(tmp_path):
    """Once `a[1].tif` is gone its plain name is a pattern too. dev18 counted the pages of `a1.tif`
    and called the ZIP of `a1.tif` whole."""
    folder = tmp_path / ROLL
    photo(folder / "a1.tif", 1)
    gone = str(folder / "a[1].tif")
    assert not tw.tiff_page_count(gone).ok
    assert not tw.tiff_has_only_subfile_pages(gone, 2)
    with pytest.raises(tw.ToolError, match="would open another file"):
        tw.magick_run(["-quiet", tw.magick_input(gone), str(tmp_path / "out.tif")])
    assert not (tmp_path / "out.tif").exists()


@need_tools
@pytest.mark.skipif(sys.platform != "win32", reason="Windows' path limit")
def test_a_photo_whose_path_is_too_long_is_refused_not_read_as_its_twin(tmp_path, monkeypatch,
                                                                        capsys):
    """Past 259 characters ImageMagick cannot open `...[1].tif`, and its twin is two characters
    shorter: mode 2 (a short output folder) wrote the twin's picture, `OK`, exit 0 on dev18."""
    folder = tmp_path / ROLL
    while len(str(folder)) < 200:
        folder = folder / ("d" * min(40, 240 - len(str(folder))))
    stem = "z" * (260 - len(str(folder)) - 1 - len("[1].tif"))
    name, twin = f"{stem}[1].tif", f"{stem}1.tif"
    os.makedirs(tw.long_path(str(folder)))
    for n, seed in ((name, 1), (twin, 2)):
        photo(tmp_path / "x" / "p.tif", seed)
        os.replace(tmp_path / "x" / "p.tif", tw.long_path(str(folder / n)))
    assert len(str(folder / name)) == 260
    out_dir = tmp_path / "out 夏"
    rc, out = compress(folder, monkeypatch, capsys, 2, "--output-dir", str(out_dir))
    assert rc == 1 and "ERROR" in out, out
    assert [p.name for p in out_dir.iterdir()] == [twin], "only the twin, from itself"


@need_tools
def test_no_backend_names_a_page_by_hand():
    """Every image a backend reads through ImageMagick is a tw.magick_input: no f-string that ends
    in `[...]` in an argument of magick, and no page suffix anywhere but in magick_input."""
    hits = []
    for name in ("common", "compress_tiff_zip", "copy_exif_to_tiff", "generate_thumbnails"):
        tree = ast.parse((ROOT / "tiff_workflow" / f"{name}.py").read_text(encoding="utf-8"))
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(fn):
                if not isinstance(node, ast.JoinedStr) or len(node.values) < 3:
                    continue
                last, before = node.values[-1], node.values[-3]
                if (isinstance(last, ast.Constant) and str(last.value) == "]"
                        and isinstance(before, (ast.Constant, ast.FormattedValue))
                        and "magick_path_spec" in ast.dump(node)):
                    hits.append(f"{name}.{fn.name}")
    assert hits == ["common.magick_input"], hits




# --- Part B, 1: behaviour and gates ---------------------------------------------------------------

@need_tools
@pytest.mark.parametrize("extra", [[], ["--generate-thumbnail"]], ids=["plain", "thumb"])
@pytest.mark.parametrize("mode", [0, 1, 8, 9])
def test_a_dry_run_says_the_skip_of_a_float_tiff(tmp_path, monkeypatch, capsys, mode, extra):
    """Round 46's checker: the dry run said `DRY (Uncompressed -> ZIP)`, the real run SKIP."""
    folder = tmp_path / ROLL_PCT
    src = float_tiff(folder)
    for dry in (["--dry-run"], []):
        rc, out = compress(folder, monkeypatch, capsys, mode, *extra, *dry)
        assert rc == 0 and FLOAT_SKIP in out and "DRY (" not in out, out
    assert tifs_under(folder) == [src.name]


@need_tools
@pytest.mark.parametrize("dtype, byteorder", [("float16", "<"), ("float32", ">")])
@pytest.mark.parametrize("mode", [3, 4, 5, 6, 7])
def test_a_float_tiff_is_never_rewritten_in_modes_3_to_7(tmp_path, monkeypatch, capsys, mode, dtype,
                                                         byteorder):
    """A control (round 46's m4): round 46's own tests ran modes 0, 1, 2, 8 and 9."""
    folder = tmp_path / ROLL_PCT / ("_EXPORT/TIFF" if mode in (6, 7) else "a_TIFF")
    src = float_tiff(folder, dtype, byteorder)
    before = src.read_bytes()
    rc, out = compress(tmp_path / ROLL_PCT, monkeypatch, capsys, mode)
    assert rc == 0 and FLOAT_SKIP in out, out
    assert src.read_bytes() == before and len(tifs_under(tmp_path / ROLL_PCT)) == 1


@need_tools
def test_recompress_zip_reaches_the_skip_of_a_later_float_page(tmp_path, monkeypatch, capsys):
    """A control (round 46's m3): the comment said --recompress-zip never gets there; it does when
    page 0 holds integers and a later page floats."""
    folder = tmp_path / ROLL_PCT
    src = float_tiff(folder, compression="zlib", page1_float_only=True)
    before = src.read_bytes()
    rc, out = compress(folder, monkeypatch, capsys, 8, "--recompress-zip", "--no-safe-mode")
    assert rc == 0 and FLOAT_SKIP in out, out
    assert src.read_bytes() == before


def gps_tif(folder: Path, versions: bool) -> Path:
    """A TIFF with a GPS and an Interoperability directory, with or without their version tags."""
    src = make_tif(folder)
    exif(src, "-q", "-overwrite_original", "-GPSLatitude=35.5", "-GPSLatitudeRef=N",
         "-InteropIndex=R98")
    if not versions:
        exif(src, "-q", "-overwrite_original", "-GPSVersionID=", "-InteropVersion=")
    have = {"GPS:GPSVersionID", "InteropIFD:InteropVersion"}
    read = tw.metadata_readings([src])[0]
    assert (have <= set(read)) == versions and "GPS:GPSLatitude" in read, sorted(read)
    return src


@need_tools
@pytest.mark.parametrize("versions", [False, True], ids=["without", "with"])
def test_no_version_tag_is_added_to_a_gps_or_interop_directory(tmp_path, monkeypatch, capsys,
                                                               versions):
    """Round 48's m3: exiftool added 2.3.0.0 and 0100, and Delete OLD_TIFFs then kept the backup of
    a healthy copy (`GPS:GPSVersionID added`). "with": a control."""
    folder = tmp_path / ROLL_PCT
    src = gps_tif(folder, versions)
    rc, out = compress(folder, monkeypatch, capsys, 9)
    assert rc == 0 and "OK (Uncompressed -> ZIP)" in out, out
    read = tw.metadata_readings([src])[0]
    for key in ("GPS:GPSVersionID", "InteropIFD:InteropVersion"):
        assert (key in read) == versions, key
    assert read["GPS:GPSLatitude"] == 35.5 and "InteropIFD:InteropIndex" in read
    ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / src.name, src)
    assert ok and detail.startswith("IDENTICAL"), detail


@need_tools
def test_a_color_space_set_by_hand_is_an_edit(tmp_path, monkeypatch, capsys):
    """Round 48's m4: the purge ignored an added ColorSpace whatever it held; only the values the
    writers invent are ignored."""
    folder = tmp_path / ROLL_PCT
    src = make_tif(folder)
    rc, out = compress(folder, monkeypatch, capsys, 9)
    assert rc == 0, out
    backup = folder / "OLD_TIFFs" / src.name
    exif(src, "-q", "-overwrite_original", "-ExifIFD:ColorSpace#=65535")
    ok, detail = ct._compare_tiff_metadata(backup, src)
    assert ok, f"what v3.3.0 added is still ignored: {detail}"
    exif(src, "-q", "-overwrite_original", "-ExifIFD:ColorSpace#=1")
    ok, detail = ct._compare_tiff_metadata(backup, src)
    assert not ok and "ExifIFD:ColorSpace added" in str(detail), detail


def test_the_values_the_writers_invent():
    v = tw.invented_value
    assert v("ExifIFD:ColorSpace", 65535) and v("ExifIFD:ComponentsConfiguration", "1 2 3 0")
    assert v("ExifIFD:ExifVersion", "0232") and v("ExifIFD:ExifVersion", "0230")
    assert not v("ExifIFD:ColorSpace", 1) and not v("ExifIFD:ExifVersion", "0221")
    assert not v("GPS:GPSVersionID", "2 3 0 0"), "the purge does not ignore the directory versions"
    assert set(tw.WRITER_INVENTED_VALUES) <= set(tw.WRITER_INVENTED_TAGS)


@need_tools
@pytest.mark.parametrize("answer", ['[{"SourceFile": "x"}]', "[{}]", "[[]]"])
def test_an_empty_reading_of_the_source_is_no_pass(tmp_path, monkeypatch, capsys, answer):
    """Round 48's m5, round 49's m7: an answer without one tag for the SOURCE read as "nothing to
    lose", and the gate said no difference."""
    folder = tmp_path / ROLL_PCT
    a, b = make_tif(folder, "a (1).tif"), make_tif(folder, "b (2).tif")
    assert tw.tiff_metadata_diff(str(a), str(b)) == []
    real = tw.exiftool
    monkeypatch.setattr(tw, "exiftool", lambda args, **kw: answer if args[-1] == str(a)
                        and "-struct" in args else real(args, **kw))
    diff = tw.tiff_metadata_diff(str(a), str(b))
    assert len(diff) == 1 and diff[0].startswith("the metadata cannot be read"), diff
    assert not isinstance(diff[0], tw.Lost)


@need_tools
@pytest.mark.parametrize("pages, extra", [(1, ["--no-safe-mode"]), (2, ["--no-safe-mode"]),
                                          (1, ["--no-safe-mode", "--generate-thumbnail"])],
                         ids=["1-plain", "2-plain", "1-thumb"])
@pytest.mark.parametrize("byteorder", ["<", ">"], ids=["II", "MM"])
def test_iptc_of_a_photoshop_block_is_not_written_twice_on_any_page(tmp_path, monkeypatch, capsys,
                                                                    pages, byteorder, extra):
    """Round 47's m6: ImageMagick's IPTC tag stayed on page 1. One page, big-endian, a thumbnail:
    controls (its m7)."""
    folder = tmp_path / ROLL_PCT
    src = make_tif(folder, tags0=[IRB_TAG], tags1=[IRB_TAG] if pages == 2 else None,
                   byteorder=byteorder)
    rc, out = compress(folder, monkeypatch, capsys, 9, *extra)
    assert rc == 0 and "OK (Uncompressed -> ZIP)" in out, out
    assert no_iptc_tag_anywhere(src)
    for i in range(pages):
        assert page_tags(src, i)[34377].value == IRB_TAG[3], f"page {i}"
    if "--generate-thumbnail" not in extra:     # this picture is smaller than its thumbnail
        ok, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / src.name, src)
        assert ok, detail


# --- Part B, 1: rounds 41 to 45 and 49 ------------------------------------------------------------

@pytest.mark.parametrize("how, why", [("same", "would be compared with themselves"),
                                      ("inside", "would find its own copies as backups"),
                                      ("contains", "would share one tree")])
def test_the_move_tool_sees_an_overlap_behind_the_long_path_prefix(tmp_path, how, why):
    """Round 41's m2: `--dest \\\\?\\E:\\lib` against `E:\\lib` read as another drive. m4: the sentence
    said "compared with themselves and deleted" of all three."""
    root, backup, _place = library(tmp_path)
    dest = {"same": root, "inside": root / "BCK", "contains": tmp_path}[how]
    for shown in (str(dest), "\\\\?\\" + str(dest)):
        rc, out = move_tool(root, shown)
        assert rc == 2 and why in out, out
        assert backup.is_file() and not (root / "BCK").exists()


def test_a_verdict_can_be_copied_and_pickled():
    """Round 44's n1: `_Mismatch.__new__() missing 1 required positional argument`."""
    m = ct._metadata_refusal([tw.Lost("tag 1 lost"), "a -> b"])
    for again in (pickle.loads(pickle.dumps(m)), copy.copy(m), copy.deepcopy(m)):
        assert again == m and again.differences == m.differences and ct._lost_something(again)


@need_tools
def test_restore_does_not_call_an_unreadable_copy_edited(tmp_path, monkeypatch, capsys):
    """Round 44's n2: "but was also edited (the metadata cannot be read ...)"."""
    folder, _backup, copied = keyword_pair(tmp_path)
    before = copied.read_bytes()

    def cannot(*a, **k):
        raise tw.ToolError("exiftool broke")
    monkeypatch.setattr(ct, "_copy_additions", cannot)
    _ok, out, _asked = restore(monkeypatch, capsys, folder, True)
    assert "its copy lost metadata (" in out and "but the rest could not be checked" in out, out
    assert "edited" not in out.split("KEPT", 1)[1].split("\n", 1)[0] and copied.read_bytes() == before


@need_tools
@pytest.mark.parametrize("overwrite", [False, True])
def test_restore_says_when_it_reads_a_name_as_a_timestamped_backup(tmp_path, monkeypatch, capsys,
                                                                   overwrite):
    """Round 44's m2: `IMG_20190815_143000.tif` alone in OLD_TIFFs, another photo `IMG.tif` in the
    folder: the line named the pair and not why."""
    folder = tmp_path / ROLL_PCT
    make_tif(folder / "OLD_TIFFs", "IMG_20190815_143000.tif")
    photo(folder / "IMG.tif", 5)
    _ok, out, _asked = restore(monkeypatch, capsys, folder, overwrite)
    assert "IMG_20190815_143000.tif: its name is read as a timestamped backup of IMG.tif" in out, out
    assert (folder / "OLD_TIFFs" / "IMG_20190815_143000.tif").is_file()


def test_swept_shares_no_list():
    """Round 49's m5: one list was the default of every Swept."""
    assert tw.Swept._field_defaults == {"leftovers": 0}


def test_the_clean_up_keeps_what_exiftool_left_beside_a_kept_copy(tmp_path):
    """Round 49's m6: the copy is kept when its photo vanished; its `_exiftool_tmp` went."""
    d = tmp_path / ROLL_PCT
    d.mkdir()
    kept, other = (d / f"0a1b2c3d_{c * 12}_写真 (1).tif" for c in "ab")
    for p in (kept, other):
        p.write_bytes(b"x")
        Path(str(p) + "_exiftool_tmp").write_bytes(b"y")
    tw.cleanup_run_files([str(d)], "0a1b2c3d", [str(kept)])
    assert sorted(p.name for p in d.iterdir()) == [kept.name, kept.name + "_exiftool_tmp"]


# --- Part B, 1: B-9, Q20, n2 ----------------------------------------------------------------------

@need_tools
@pytest.mark.parametrize("mode", [3, 9])
def test_delete_source_outside_mode_8_is_said_to_be_ignored(tmp_path, monkeypatch, capsys, mode):
    """B-9 (1): the header said `DeleteSource: ON` and nothing else did."""
    folder = tmp_path / ROLL_PCT
    photo(folder / "a (1).tiff", 1)
    rc, out = compress(folder, monkeypatch, capsys, mode, "--delete-source")
    assert rc == 0 and "DeleteSource: ignored (mode 8 only)" in out, out
    assert f"--delete-source is ignored: only mode 8 deletes a source, and this is mode {mode}" in out


def test_restore_failed_says_why(tmp_path, monkeypatch, capsys):
    """B-9 (2): with a FOLDER of the photo's name in its place the line ended in the path alone."""
    folder = tmp_path / ROLL_PCT
    photo(folder / "OLD_TIFFs" / "a (1).tif", 1)
    (folder / "a (1).tif").mkdir()
    rc, out = compress(folder, monkeypatch, capsys, 9, "--restore-stranded")
    assert rc == 1, out
    assert f"a (1).tif: something is already at {folder / 'a (1).tif'}" in out, out


@need_tools
@pytest.mark.parametrize("other", [True, False], ids=["both listed", "dry run"])
def test_a_tiff_left_beside_an_earlier_tif_is_said(tmp_path, monkeypatch, capsys, other):
    """B-9 (3): after a delete that failed every later run said `SKIP (exists)`, exit 0, for ever."""
    folder = tmp_path / ROLL_PCT
    photo(folder / "a (1).tiff", 1)
    photo(folder / "a (1).tif", 2)
    photo(folder / "b.tiff", 3)
    rc, out = compress(folder, monkeypatch, capsys, 8, "--delete-source",
                       *([] if other else ["--dry-run"]))
    assert rc == 0 and "SKIP (exists) | a (1).tiff" in out, out
    assert out.count("NOTE: 1 .tiff source(s) not deleted: the .tif of that name was there before "
                     "this run") == 1 and "a (1).tiff. Compare" in out, out
    assert (folder / "a (1).tiff").is_file() and (folder / "b.tiff").is_file() != other
    rc, out = compress(folder, monkeypatch, capsys, 8)
    assert "not deleted" not in out, "without --delete-source there is nothing to say"


@need_tools
@pytest.mark.parametrize("extra", [["--delete-source"], []], ids=["delete", "keep"])
def test_a_read_only_tiff_gives_a_read_only_tif_in_mode_8(tmp_path, monkeypatch, capsys, extra):
    """Q20 (decision 6): modes 0/9 did, mode 8 gave a writable .tif. `b.tiff`: a control."""
    folder = tmp_path / ROLL_PCT
    want = photo(folder / "a (1).tiff", 1)
    photo(folder / "b.tiff", 2)
    os.chmod(folder / "a (1).tiff", 0o444)
    try:
        rc, out = compress(folder, monkeypatch, capsys, 8, *extra)
        assert rc == 0 and out.count("OK (Uncompressed -> ZIP)") == 2, out
        assert (folder / "a (1).tiff").exists() != bool(extra)
        assert tw.is_read_only(str(folder / "a (1).tif")) is True
        assert tw.is_read_only(str(folder / "b.tif")) is False
        assert np.array_equal(pixels(folder / "a (1).tif"), want)
    finally:
        for p in folder.iterdir():
            os.chmod(p, 0o666)


@need_tools
@pytest.mark.parametrize("mode", [1, 8, 9])
def test_a_dry_run_names_the_staging_folder_as_the_real_run_does(tmp_path, monkeypatch, capsys,
                                                                 mode):
    """Round 52's n2: the dry run said "cannot create the output folder"."""
    folder = tmp_path / ROLL_PCT
    photo(folder / "a (1).tif", 1)
    blocked = tmp_path / "a file 夏"
    blocked.write_bytes(b"x")
    for dry in (["--dry-run"], []):
        rc, out = compress(folder, monkeypatch, capsys, mode, "--staging-dir", str(blocked / "in"),
                           *dry)
        assert rc == 1 and "ERROR (cannot create the staging folder) | a (1).tif | " in out, out


# --- Part B, 2: messages --------------------------------------------------------------------------

def test_the_menu_says_what_modes_0_4_and_8_do():
    """F-7: "next to each file", "Parent folders renamed", "ZIP next to TIFF"."""
    for m in (0, 8):
        assert "replaced in place by its compressed copy" in ct.MODE_DESCS[m]
        assert "next to" not in ct.MODE_DESCS[m]
    assert "renamed" not in ct.MODE_DESCS[4] and "NO backup" in ct.MODE_DESCS[8]
    assert "replaced in place by its compressed copy, with no backup" in ct._MODE_8_DOES
    assert "replaced in place by its compressed copy, with no backup" in ct._UNATTENDED_QUESTION


def test_a_command_line_is_shown_with_its_quotes(capsys, monkeypatch):
    """F-8: a path with a space was shown bare and could not be pasted. What RUNS is the list."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    roll = "E:" + os.sep + "写真" + os.sep + ROLL_PCT + os.sep        # a final backslash
    cmd = ["py.exe", "convert_tiff.py", "compress", "--input-dir", roll, "--mode", "1"]
    given = list(cmd)
    ct._echo_command(cmd)
    line = next(ln for ln in capsys.readouterr().out.splitlines() if ln.startswith("Running: "))
    assert cmd == given and line == "Running: " + subprocess.list2cmdline(cmd)
    assert f'"{roll}{os.sep}"' in line


def test_the_note_of_an_alias_folder_names_what_is_in_it(tmp_path):
    """Round 52's n5."""
    folder = tmp_path / f"magick_alias_{ROLL_PCT}"
    folder.mkdir()
    for n in ("a.tif", "b.txt", "c.txt", "d.txt"):
        (folder / n).write_bytes(b"x")
    note = tw.alias_kept_note(str(folder))
    assert "a.tif, b.txt, c.txt (+1 more)" in note and ".alias is a photo" not in note
    (folder / f"0123_写真.tif{tw.MAGICK_ALIAS_LINK}").write_bytes(b"x")
    assert "that ends in .alias is a photo with no other name left" in tw.alias_kept_note(str(folder))
    assert tw.alias_kept_note(str(tmp_path / "gone")).startswith("NOTE: ")


# --- The fix pass (the checker's B1): the names ImageMagick cannot open ---------------------------

#: A folder where the photo's path has 260 UTF-16 units and 259 characters, or a photo whose
#: permissions deny reading: ImageMagick cannot open its name and reads the twin.
HOW = ["emoji", "name kanji", "denied"]


def units(path) -> int:
    """The length of a path as Windows counts it."""
    return len(str(path).encode("utf-16-le")) // 2


def unreadable(tmp_path: Path, how: str, end="[1].tif", twin_end="1.tif", size=(96, 128),
               twin_size=(96, 128)):
    """(folder, photo, twin, its pixels, the twin's pixels, what gives the rights back)."""
    start = {"emoji": "📷", "name kanji": "𠮷", "denied": "夏 "}[how]
    name, twin = start + end, start + twin_end
    folder = tmp_path / ROLL
    if how != "denied":
        room = 260 - units(folder) - 2 - units(name)
        while room > 120:
            folder, room = folder / ("d" * 50), room - 51
        folder = folder / ("e" * room)
        assert units(folder / name) == 260 and len(str(folder / name)) == 259
    os.makedirs(tw.long_path(str(folder)))
    own = []
    for n, seed, sz in ((name, 1, size), (twin, 2, twin_size)):
        own.append(photo(tmp_path / "x" / "p.tif", seed, size=sz))
        os.replace(tmp_path / "x" / "p.tif", tw.long_path(str(folder / n)))
    if how == "denied":
        deny_open(folder / name)
    return folder, name, twin, *own, lambda: how == "denied" and allow_read(folder / name)


def held(path) -> np.ndarray:
    with tifffile.TiffFile(tw.long_path(str(path))) as t:
        return t.pages[0].asarray()


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows' limits and ACLs")


@windows_only
@need_tools
@pytest.mark.parametrize("output_dir", [False, True], ids=["in place", "output dir"])
@pytest.mark.parametrize("how", HOW)
def test_copy_exif_never_writes_the_twin_of_a_photo_magick_cannot_open(tmp_path, how, output_dir):
    """d01c29e, in place, 260 units: `OK+ZIP`, exit 0, the twin's picture in the photo, no backup.
    "denied": exiftool refuses it first, a control."""
    folder, name, twin, want, other, give_back = unreadable(tmp_path, how)
    for n in (name, twin):
        jpg = make_jpeg(tmp_path / "one.jpg", tmp_path / "plain")
        os.replace(jpg, tw.long_path(str(folder / (Path(n).stem + ".jpg"))))
    out_dir = tmp_path / "out 夏"
    args = ["--input-dir", folder, "--compress-zip", "--staging-dir", tmp_path / "st",
            *(["--output-dir", out_dir] if output_dir else [])]
    try:
        rc, out = run_backend("parallel", COPY_EXIF, args, tmp_path)
    finally:
        give_back()
    assert np.array_equal(held(folder / name), want), f"the photo holds another picture\n{out}"
    assert np.array_equal(held(folder / twin), other)
    made = out_dir / name
    assert not made.exists() or np.array_equal(held(made), want), out
    assert rc == 1 and f"OK+ZIP | {name}" not in out, out


@windows_only
@need_tools
@pytest.mark.parametrize("extra", [[], ["--generate-thumbnail"], ["--staging-dir", "st"]],
                         ids=["plain", "thumb", "staging"])
@pytest.mark.parametrize("how", HOW)
def test_mode_2_never_copies_the_twin_of_a_photo_magick_cannot_open(tmp_path, monkeypatch, capsys,
                                                                    how, extra):
    """d01c29e, 260 units: the copy under the photo's name held the twin, `OK`, exit 0. "denied": the
    layout cannot be read either, a control."""
    folder, name, twin, want, other, give_back = unreadable(tmp_path, how)
    out_dir = tmp_path / "out 夏"
    extra = [str(tmp_path / a) if a == "st" else a for a in extra]
    try:
        rc, out = compress(folder, monkeypatch, capsys, 2, "--output-dir", str(out_dir), *extra)
    finally:
        give_back()
    assert rc == 1 and "ERROR" in out, out
    assert [p.name for p in out_dir.iterdir()] == [twin], "only the twin, from itself"
    assert np.array_equal(held(out_dir / twin), other)
    assert np.array_equal(held(folder / name), want)


@windows_only
@need_tools
@pytest.mark.parametrize("how", HOW)
def test_no_thumbnail_is_made_of_the_twin(tmp_path, monkeypatch, capsys, how):
    """d01c29e: `OK`, and the thumbnail under the photo's name was the twin's."""
    folder, name, twin, _want, _other, give_back = unreadable(tmp_path, how)
    out_dir = tmp_path / "out 夏"
    try:
        rc, out = thumbnails(folder, monkeypatch, capsys, "--output-dir", str(out_dir))
    finally:
        give_back()
    assert rc == 1 and f"ERROR ({'cannot be opened' if how == 'denied' else 'magick failed'}) | {name}" in out, out
    assert [p.stem for p in out_dir.iterdir()] == [Path(twin).stem + "_thumb"], out


@windows_only
@need_tools
@pytest.mark.parametrize("how", HOW)
def test_remove_never_judges_a_photo_by_the_size_of_its_twin(tmp_path, monkeypatch, capsys, how):
    """d01c29e: a photo of 600x400 was `REMOVED`, exit 0, because its twin is a small thumbnail."""
    folder, name, _twin, want, _other, give_back = unreadable(
        tmp_path, how, "[b]_thumb.tif", "b_thumb.tif", size=(400, 600), twin_size=(24, 32))
    try:
        _rc, out = thumbnails(folder, monkeypatch, capsys, "--remove")
        assert os.path.lexists(tw.long_path(str(folder / name))), f"the photo was deleted\n{out}"
    finally:
        if os.path.lexists(tw.long_path(str(folder / name))):
            give_back()
    assert np.array_equal(held(folder / name), want)
    assert os.listdir(tw.long_path(str(folder))) == [name], "the twin is a thumbnail: removed"


@windows_only
@need_tools
@pytest.mark.parametrize("how", [*HOW, "gone"])
def test_the_wizard_counts_no_pages_of_a_twin(tmp_path, how):
    """The wizard's whole-file reads gave magick the plain name: the page count and the page list of
    the twin, where its own alias of the photo cannot be made or is another file."""
    folder, name, _twin, _want, _other, give_back = unreadable(tmp_path, how if how != "gone"
                                                               else "denied")
    p = folder / name
    if how == "gone":
        give_back()
        p.unlink()
    try:
        assert ct._tiff_page_count(p) is None
        assert ct._tiff_page_geometry(p) is None
        assert ct._tiff_extra_pages_are_thumbnails(p) is None
    finally:
        if how != "gone":
            give_back()


def test_paths_are_counted_as_windows_counts_them():
    assert tw.path_units("E:\\夏 [1].tif") == len("E:\\夏 [1].tif")
    assert tw.path_units("📷𠮷a") == 5 and tw.path_units("\ud83d") == 1
    assert tw.path_units(Path("x") / "📷") == 4


@windows_only
@need_tools
def test_the_output_length_is_counted_as_windows_counts_it(tmp_path, monkeypatch, capsys):
    """compress counts every output with its temp sibling: at 260 units and 259 characters it passed
    the guard, and the write failed late with a message that did not say why."""
    folder = tmp_path / ROLL
    folder.mkdir()
    photo(folder / "📷 a.tif", 1)
    out_dir = tmp_path / "o"
    out_dir = out_dir / ("e" * (260 - 26 - units(out_dir / "📷 a.tif") - 1))
    assert units(out_dir / "📷 a.tif") + 26 == 260
    for dry in (["--dry-run"], []):
        rc, out = compress(folder, monkeypatch, capsys, 2, "--output-dir", str(out_dir), *dry)
        assert rc == 1 and "ERROR (path too long: 260 chars, Windows allows 259)" in out, out


def test_only_a_name_with_pattern_characters_is_opened_first(tmp_path, monkeypatch):
    """The cost: an ordinary name is not looked at, let alone opened, before magick starts."""
    asked = []
    monkeypatch.setattr(tw, "_magick_opens", lambda p: asked.append(p) or True)
    folder = tmp_path / ROLL_PCT
    for page in (None, 0, 2):
        tw._magick_args([tw.magick_input(folder / "0014_14 (2).tif", page)])
    assert asked == []
    tw._magick_args([tw.magick_input(folder / "a[1].tif", 0)])
    assert asked == [str(folder / "a[1].tif")]
