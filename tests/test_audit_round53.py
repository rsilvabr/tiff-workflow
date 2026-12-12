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
import os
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

from test_audit_round45 import compress, need_tools  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402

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
    """ImageMagick compares a 96x128 photo with its own 95x128 cut and answers RMSE 0: the width and
    height are the metadata gate's, page by page. dev18: no gate of a rewrite saw it."""
    folder = tmp_path / ROLL_PCT
    want = photo(folder / "a 夏.tif", 1)
    plain = tmp_path / "cut.part"
    tifffile.imwrite(str(plain), want[:95], photometric="rgb", metadata=None, software=False)
    os.replace(plain, folder / "b 夏.tif")
    a, b = str(folder / "a 夏.tif"), str(folder / "b 夏.tif")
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
