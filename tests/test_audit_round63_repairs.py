"""Audit round 63a, the small repairs beside copy-exif's table: R2 (a damaged strip on a later page), R3
(tools/move_old_backups.py), R4 (a folder name that ends in a dot or a space), the unreadable input folder, a
History entry that was not written, a TMP that is too long, R1 (an edit that keeps size and date).

Fixtures in folders with Japanese, `[ ]` and `%`; every refusal checks that nothing changed on disk."""

import hashlib
import os
import re
import shutil
import struct
import sys
import zlib
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent
for p in (ROOT, ROOT / "tests"):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import exifgen  # noqa: E402
import tiffgen  # noqa: E402
from backends import COMPRESS, COPY_EXIF, LANES, run_backend  # noqa: E402
from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import tiffraw  # noqa: E402

need_tools = pytest.mark.skipif(shutil.which("magick") is None or shutil.which("exiftool") is None,
                                reason="magick or exiftool missing")
FOLDER = "190815_伊豆沼 [FINAL] 50%"
#: another installation's folder runs instead (the proof that a test fails on an older version)
INSTALL = os.environ.get("TW_INSTALL_UNDER_TEST")


def md5(path):
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def tree(folder):
    """{relative path: md5} of everything below `folder` but the logs."""
    return {str(p.relative_to(folder)): md5(p) for p in sorted(Path(folder).rglob("*"))
            if p.is_file() and "Logs" not in p.parts}


def run(script, args, cwd, env=None):
    script = os.path.join(INSTALL, "tiff_workflow", script) if INSTALL else script
    r = run_backend(LANES[1], script, args, cwd, env=env)
    return r.returncode, r.stdout


# --- R2: a damaged Deflate strip on a later page --------------------------------------------------------

def damaged_preview(path, comp0, damaged=True):
    """Page 0 uncompressed (1) or LZW (5), page 1 a Deflate preview with one flipped bit that ImageMagick does
    not notice: it decodes wrong samples with exit 0 (the repo check's c05)."""
    rng = np.random.default_rng(5)
    ramp = np.add.outer(np.arange(120), np.arange(160)) % 256
    big = np.stack([ramp, ramp[::-1], (ramp * 3) % 256])
    small = np.stack([ramp[:75, :100] // 2, ramp[:75, :100], (ramp[:75, :100] * 5 + rng.integers(0, 9, (75, 100))) % 256])
    tiffgen.write(str(path), tiffgen.page(big, 2, rows=50, compression=comp0, lzw="libtiff"),
                  tiffgen.page(small, 2, rows=75, deflate=True, tags=[(254, 4, [1])]))
    if not damaged:
        return path
    pg = tiffraw.read_structure(str(path)).pages[1]
    at, n = (int(tiffraw.numbers(pg.tags[c], "<")[0]) for c in (273, 279))
    good = path.read_bytes()
    trial = path.parent / "trial.tif"
    for delta in range(20, n - 8, 7):
        bad = bytearray(good)
        bad[at + delta] ^= 0x10
        trial.write_bytes(bytes(bad))
        if tw.magick_probe([str(trial) + "[1]", "null:"]).exit_code == 0:
            with pytest.raises(tiffraw.TiffDamaged):
                tiffraw.check_deflate(str(trial))
            os.replace(trial, path)
            return path
    raise AssertionError("no silent damage found")


@need_tools
@pytest.mark.parametrize("comp0", [1, 5], ids=["uncompressed", "LZW"])
@pytest.mark.parametrize("mode", [0, 1, 8, 9])
def test_r2_compress_refuses_a_damaged_later_page(tmp_path, comp0, mode):
    """v3.4.0: OK, wrong samples under a valid checksum; in mode 8 no other copy was left."""
    plain = damaged_preview(tmp_path / "x.tif", comp0)
    folder = tmp_path / FOLDER
    folder.mkdir()
    shutil.move(str(plain), str(folder / "a [1].tif"))
    before = tree(folder)
    rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", folder, "--no-safe-mode"], tmp_path)
    assert rc == 1 and re.search(r"ERROR \(source damaged: page 1: a strip .* - original untouched\) \| a \[1\]\.tif",
                                 out), out
    assert tree(folder) == before
    rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", folder, "--no-safe-mode", "--dry-run"], tmp_path)
    assert rc == 0 and "DRY (" in out, "a dry run does not inflate"


@need_tools
@pytest.mark.parametrize("to_folder", [False, True])
def test_r2_copy_exif_writes_no_zip_of_it(tmp_path, to_folder):
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = damaged_preview(tmp_path / "x.tif", 1).replace(folder / "a.tif")
    exifgen.jpeg(folder / "a.jpg", exif=[(34855, "S", 200)])
    before = f.read_bytes()
    out_dir = tmp_path / "out 伊豆沼"
    extra = ["--output-dir", out_dir] if to_folder else []
    rc, out = run(COPY_EXIF, ["--input-dir", folder, "--compress-zip", "--no-safe-mode", *extra], tmp_path)
    what = "original untouched" if to_folder else "EXIF copied, not compressed"
    assert rc == 1 and re.search(rf"ERROR \(source damaged: page 1: .* - {what}\) \| a\.tif", out), out
    assert sorted(p.name for p in folder.iterdir()) == ["a.jpg", "a.tif"]
    if to_folder:
        assert f.read_bytes() == before and list(out_dir.iterdir()) == []
    else:
        assert tiffraw.exif_directories(f).entries["ExifIFD", 34855].count == 1
        assert tiffraw.read_structure(str(f)).pages[0].tags[259].value[:1] == b"\1"


@need_tools
def test_r2_the_error_still_says_which_date_was_replaced(tmp_path):
    """The EXIF is in by then: an ERROR of the ZIP step must not hide what it did."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = damaged_preview(tmp_path / "x.tif", 1).replace(folder / "a.tif")
    tw.exiftool(["-q", "-overwrite_original", "-ExifIFD:DateTimeOriginal=2025:03:09 11:12:07", str(f)])
    exifgen.jpeg(folder / "a.jpg", exif=[(36867, "A", "2025:03:09 10:12:07")])
    rc, out = run(COPY_EXIF, ["--input-dir", folder, "--compress-zip", "--no-safe-mode"], tmp_path)
    assert rc == 1 and "not compressed) | a.tif [date replaced: 2025:03:09 11:12:07 -> 2025:03:09 10:12:07]" in out, out


@need_tools
@pytest.mark.parametrize("comp0", [1, 5])
def test_r2_a_sound_later_page_is_compressed_as_before(tmp_path, comp0):
    folder = tmp_path / FOLDER
    folder.mkdir()
    damaged_preview(tmp_path / "x.tif", comp0, damaged=False).replace(folder / "a.tif")
    rc, out = run(COMPRESS, ["--mode", 8, "--input-dir", folder, "--no-safe-mode"], tmp_path)
    assert rc == 0 and "| a.tif" in out and "OK (" in out, out
    assert tiffraw.check_deflate(str(folder / "a.tif")).verified == [0, 1]


@need_tools
@pytest.mark.parametrize("tag530,sub", [((2, 2), (2, 2)), ((2, 1), (2, 1)), (None, (2, 2)), (None, (1, 1)), ((4, 1), (4, 1))])
def test_a_sound_subsampled_preview_is_not_damaged(tmp_path, tag530, sub):
    """The check of 63a, minor 5: a YCbCr page stores two colours for several pixels (tag 530)."""
    across, down = sub
    w, h = 80, 61
    block = bytes(range(60, 60 + across * down)) + b"\x80\x80"
    ycc = zlib.compress(block * (-(-w // across) * -(-h // down)))
    small = [(254, 4, 1, 1), (256, 3, 1, w), (257, 3, 1, h), (258, 3, 3, (8, 8, 8)), (259, 3, 1, 8), (262, 3, 1, 6),
             (273, 4, 1, 0), (277, 3, 1, 3), (278, 3, 1, h), (279, 4, 1, len(ycc))]
    small += [(530, 3, 2, tag530)] if tag530 else []
    big = tiffgen.page(np.full((3, 90, 120), 90), 2)
    tiffgen.write(str(tmp_path / "a.tif"), big)
    raw = bytearray((tmp_path / "a.tif").read_bytes())
    s = tiffraw.read_structure(str(tmp_path / "a.tif"))
    data = len(raw)
    raw += ycc + b"\0" * (len(ycc) % 2)
    bits = len(raw)
    raw += struct.pack("<3H", 8, 8, 8)
    at = len(raw)
    last = s.pages[0]
    raw[last.offset + 2 + 12 * len(last.tags):last.offset + 6 + 12 * len(last.tags)] = struct.pack("<I", at)
    raw += struct.pack("<H", len(small))
    for code, typ, n, v in small:
        v = data if code == 273 else bits if code == 258 else v
        raw += struct.pack("<HHI", code, typ, n) + (struct.pack("<2H", *v) if isinstance(v, tuple) else struct.pack("<I", v))
    raw += bytes(4)
    (tmp_path / "a.tif").write_bytes(bytes(raw))
    assert tiffraw.check_deflate(str(tmp_path / "a.tif")).verified == [1]
    rc, out = run(COMPRESS, ["--mode", 1, "--input-dir", tmp_path], tmp_path)
    assert rc == 0 and "source damaged" not in out, out
    bad = bytearray(raw)
    bad[data + len(ycc) // 2] ^= 4
    (tmp_path / "a.tif").write_bytes(bytes(bad))
    with pytest.raises(tiffraw.TiffDamaged):
        tiffraw.check_deflate(str(tmp_path / "a.tif"))


# --- R3: tools/move_old_backups.py ------------------------------------------------------------------------

sys.path.insert(0, str(Path(INSTALL or ROOT) / "tools"))
import move_old_backups as mop  # noqa: E402


class Library:
    """One backup in OLD_TIFFs whose photo is in its place, and its place on the backup drive."""

    def __init__(self, tmp_path):
        self.root = tmp_path / "G"
        cam = self.root / "2025" / FOLDER
        (cam / "OLD_TIFFs").mkdir(parents=True)
        self.backup = cam / "OLD_TIFFs" / "a [1].tif"
        self.backup.write_bytes(b"the original")
        (cam / "a [1].tif").write_bytes(b"the zip")
        self.dest = tmp_path / "H"
        self.there = self.dest / self.backup.relative_to(self.root)

    def put(self, data):
        self.there.parent.mkdir(parents=True, exist_ok=True)
        self.there.write_bytes(data)
        return self.there

    def move(self, capsys, *more):
        rc = mop.main(["--source", str(self.root), "--roots", "2024;2025", "--folder", "OLD_TIFFs",
                       "--dest", str(self.dest), *(more or ("--go",))])
        return rc, capsys.readouterr().out


@pytest.mark.skipif(os.name != "nt", reason="NTFS rights")
def test_r3_a_place_that_cannot_be_looked_at_is_not_empty(tmp_path, capsys):
    """v3.4.0: `moved`, exit 0, ANOTHER photo on the backup replaced and the source deleted."""
    from backends import allow_read, deny_read
    lib = Library(tmp_path)
    there = lib.put(b"another photo")
    deny_read(there)
    try:
        assert not os.path.exists(there)
        rc, out = lib.move(capsys)
    finally:
        allow_read(there)
    # Python 3.9 stumbles over the path itself (Path.resolve raises) and says that: FAILED as well
    assert rc == 1 and re.search(r"\] FAILED: (the place on the backup cannot be looked at|\[WinError 5\].*)"
                                 " -- source kept", out), out
    assert there.read_bytes() == b"another photo" and lib.backup.read_bytes() == b"the original"
    assert [p.name for p in there.parent.iterdir()] == ["a [1].tif"]


def test_r3_a_file_that_appears_during_the_copy_is_not_replaced(tmp_path, capsys, monkeypatch):
    lib = Library(tmp_path)
    real = mop._sha256

    def saved_meanwhile(path):
        if str(path).endswith(".copying"):
            lib.put(b"another photo")
        return real(path)
    monkeypatch.setattr(mop, "_sha256", saved_meanwhile)
    rc, out = lib.move(capsys)
    assert rc == 1 and "FAILED: " in out and "source kept" in out, out
    assert lib.there.read_bytes() == b"another photo" and lib.backup.exists()
    assert [p.name for p in lib.there.parent.iterdir()] == ["a [1].tif"], "the .copying file went"


@pytest.mark.parametrize("state", ["nothing there", "a leftover .copying", "identical", "different", "read-only backup",
                                   "a folder of that name"])
def test_r3_the_neighbours(tmp_path, capsys, state):
    lib = Library(tmp_path)
    if state == "a leftover .copying":
        lib.put(b"x")
        lib.there.replace(str(lib.there) + ".copying")
    elif state in ("identical", "different"):
        lib.put(b"the original" if state == "identical" else b"another photo")
    elif state == "read-only backup":
        os.chmod(lib.backup, 0o444)
    elif state == "a folder of that name":
        lib.there.mkdir(parents=True)
    before = tree(tmp_path)
    rc, out = lib.move(capsys, "--dest", str(lib.dest))
    assert rc == 0 and "Dry run" in out and tree(tmp_path) == before
    rc, out = lib.move(capsys)
    if state in ("different", "a folder of that name"):
        assert rc == 1 and lib.backup.read_bytes() == b"the original", out
        assert ("SKIPPED: a DIFFERENT file" in out) == (state == "different"), out
        return
    assert rc == 0 and not lib.backup.exists() and lib.there.read_bytes() == b"the original", out
    assert [p.name for p in lib.there.parent.iterdir()] == ["a [1].tif"]
    assert tw.is_read_only(lib.there) is (state == "read-only backup")
    os.chmod(lib.there, 0o666)


def test_r3_a_source_that_is_not_there_is_an_error(tmp_path, capsys):
    """v3.4.0: "Found 0 file(s)", exit 0, for a drive that is not connected. A year without a folder is
    passed over, as before (every other test here names one)."""
    for source in (tmp_path / "gone 伊豆沼", tmp_path / "a file"):
        (tmp_path / "a file").write_bytes(b"x")
        for go in ([], ["--go"]):
            rc = mop.main(["--source", str(source), "--folder", "OLD_TIFFs", "--dest", str(tmp_path / "H"), *go])
            out = capsys.readouterr().out
            assert rc == 1 and f"ERROR: --source {source} is not a folder that is there" in out, out


# --- R4: a folder whose name ends in a dot or a space, and folders that cannot be listed --------------------

windows = pytest.mark.skipif(os.name != "nt", reason="Windows drops the dot of a folder's name")


def small_tiff(path, value):
    """An 8-bit RGB photo of one colour, by a path Windows takes as it is."""
    tiffgen.write(str(path), tiffgen.page(np.full((3, 40, 60), value), 2))


def colour_of(path):
    return int(tiffgen.read(path)[0][0].ravel()[0]) if Path(path).exists() else None


@pytest.fixture(params=["roll."])
def rolls(tmp_path, request):
    """`roll` with photo 10 and, beside it, `roll.` with photo 200 of the same name."""
    top = tmp_path / FOLDER
    (top / "roll").mkdir(parents=True)
    odd = "\\\\?\\" + str(top / "roll") + request.param[4:]
    os.mkdir(odd)
    small_tiff(top / "roll" / "x.tif", 10)
    small_tiff(tmp_path / "y.tif", 200)
    os.replace(tmp_path / "y.tif", odd + "\\x.tif")
    exifgen.jpeg(top / "roll" / "x.jpg", exif=[(34855, "S", 200)])
    try:
        yield top, request.param
    finally:
        shutil.rmtree(odd, ignore_errors=True)


ODD_LINE = "ERROR (folder not read: Windows opens another folder by its name, which ends in a dot or a space"


@windows
@need_tools
@pytest.mark.parametrize("mode", [2, 3, 8, 9])
@pytest.mark.parametrize("dry", [False, True])
def test_r4_compress_does_not_read_it_and_says_so(tmp_path, rolls, mode, dry):
    """v3.4.0, mode 2: `OK` twice, and x.tif and x_v2.tif both held the photo of `roll`."""
    top, name = rolls
    rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", top] + (["--dry-run"] if dry else []), tmp_path)
    assert rc == 1 and out.count(ODD_LINE) == 1 and f" | {top}\\{name}" in out, out
    assert len(re.findall(r"\| \[\d+/\d+\]", out)) == 1 or mode == 2 and "x_v2" not in out, out
    odd = "\\\\?\\" + str(top / "roll") + name[4:] + "\\x.tif"
    assert int(tiffgen.read(odd)[0][0].ravel()[0]) == 200 and os.listdir(os.path.dirname(odd)) == ["x.tif"]
    if not dry:
        made = [p for p in top.rglob("*.tif") if p.is_file() and "roll" + name[4:] not in p.parts]
        assert made and {colour_of(p) for p in made} == {10}, made


@windows
@need_tools
def test_r4_copy_exif_and_thumbnails(tmp_path, rolls):
    top, name = rolls
    rc, out = run(COPY_EXIF, ["--input-dir", top, "--auto-find", "--folder-pattern", "roll"], tmp_path)
    assert rc == 1 and out.count(ODD_LINE) == 1 and "] OK | x.tif <= x.jpg" in out and "1/1 processed" in out, out
    rc, out = run("generate_thumbnails.py", ["--input-dir", top, "--recursive"], tmp_path)
    assert rc == 1 and out.count(ODD_LINE) == 1 and "1/1 processed" in out, out
    rc, out = run("generate_thumbnails.py", ["--input-dir", top, "--recursive", "--remove"], tmp_path)
    assert rc == 1 and out.count(ODD_LINE) == 1 and "1 removed" in out, out


@pytest.fixture
def spaced(tmp_path):
    """`sp` with photo 10 and, beside it, `sp ` with photo 200, each with a folder `in S5pro` that holds another
    photo (20 and 220) of the same name; every photo has its JPEG."""
    top = tmp_path / FOLDER
    photos = {"sp\\x.tif": 10, "sp\\in S5pro\\x.tif": 20, "sp \\x.tif": 200, "sp \\in S5pro\\x.tif": 220}
    for name, value in photos.items():
        os.makedirs(os.path.dirname(f"\\\\?\\{top}\\{name}"), exist_ok=True)
        small_tiff(f"\\\\?\\{top}\\{name}", value)
        exifgen.jpeg(f"\\\\?\\{top}\\{name[:-3]}jpg", exif=[(34855, "S", value)])
    try:
        yield top, photos
    finally:
        shutil.rmtree(f"\\\\?\\{top}\\sp ", ignore_errors=True)


def colours_below(top):
    """{relative path: its colour} of the TIFFs below `top`, by paths Windows takes as they are."""
    root = "\\\\?\\" + str(top)
    return {os.path.join(d, f)[len(root) + 1:]: colour_of(os.path.join(d, f)) for d, _dirs, files in os.walk(root)
            for f in files if f.endswith(".tif")}


@windows
@need_tools
@pytest.mark.parametrize("mode", [2, 3, 8, 9])
def test_r4_a_folder_ending_in_a_space_is_worked_in(tmp_path, spaced, mode):
    """The check of 63a, minor 1: inside a path Windows keeps the space (`sp \\x.tif` is that photo, WIN-13), and
    v3.4.0 worked there rightly; the first half of the round refused it, exit 1."""
    top, photos = spaced
    rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", top], tmp_path)
    assert rc == 0 and "ERROR" not in out and "4/4" in out, out
    after = colours_below(top)
    if mode == 2:
        assert sorted(after.values()) == sorted(2 * list(photos.values()))
        return
    for name, value in photos.items():
        assert after[name] == value, name
    extra = {3: ("ZIP", 4), 8: ("", 0), 9: ("OLD_TIFFs", 4)}[mode]
    assert len(after) == 4 + extra[1]
    for name, value in after.items():
        if extra[0] and extra[0] in name.split("\\"):
            assert value == photos[name.replace(extra[0] + "\\", "")], name


@windows
@need_tools
def test_r4_below_a_folder_ending_in_a_space(tmp_path, spaced):
    """As --input-dir, by --auto-find, and with --recursive: the photo of that folder, not the twin's."""
    top, photos = spaced
    below = f"{top}\\sp \\in S5pro"

    def iso(name):
        entry = tiffraw.exif_directories(f"\\\\?\\{top}\\{name}").entries.get(("ExifIFD", 34855))
        return None if entry is None else int.from_bytes(entry.value, "little")
    rc, out = run(COPY_EXIF, ["--input-dir", below], tmp_path)
    assert rc == 0 and "1/1" in out, out
    assert {n: iso(n) for n in photos} == {**dict.fromkeys(photos), "sp \\in S5pro\\x.tif": 220}
    rc, out = run(COPY_EXIF, ["--input-dir", top, "--auto-find"], tmp_path)
    assert rc == 0 and out.count("1/1") + out.count("2/2") >= 1, out
    assert {n: iso(n) for n in photos} == {**dict.fromkeys(photos), "sp \\in S5pro\\x.tif": 220, "sp\\in S5pro\\x.tif": 20}
    rc, out = run("generate_thumbnails.py", ["--input-dir", top, "--recursive"], tmp_path)
    assert rc == 0 and "4/4 processed" in out, out
    rc, out = run(COMPRESS, ["--mode", 1, "--input-dir", below], tmp_path)
    after = colours_below(top)
    assert rc == 0 and len(after) == 5 and {v for n, v in after.items() if n not in photos} == {220}, after


@windows
@need_tools
def test_r4_a_folder_ending_in_a_space_as_the_folder_itself(tmp_path, spaced):
    """There Windows takes the space off: as the end of --input-dir (with a separator too), and as what
    --auto-find found, which is worked on as an input folder."""
    top, _photos = spaced
    before = colours_below(top)
    for where in (f"{top}\\sp ", f"{top}\\sp \\"):
        rc, out = run(COPY_EXIF, ["--input-dir", where], tmp_path)
        assert rc == 1 and "ERROR: input directory not read: Windows opens another folder by its name" in out, out
    rc, out = run(COPY_EXIF, ["--input-dir", top, "--auto-find", "--folder-pattern", "sp"], tmp_path)
    assert rc == 1 and out.count(ODD_LINE) == 1 and f"| {top}\\sp " in out and "OK | x.tif <= x.jpg" in out, out
    assert colours_below(top) == before
    e = tiffraw.exif_directories(f"\\\\?\\{top}\\sp \\x.tif").entries
    assert ("ExifIFD", 34855) not in e


@windows
@need_tools
@pytest.mark.parametrize("script,args", [(COPY_EXIF, ["--auto-find"]), (COPY_EXIF, []), (COMPRESS, ["--mode", 3]),
                                         ("generate_thumbnails.py", ["--recursive"])])
def test_r4_an_odd_folder_that_keeps_no_photo_out_is_no_error(tmp_path, script, args):
    """Minor 2: `papers etc.` with texts in it, and for --auto-find a folder it would not take."""
    top = tmp_path / FOLDER
    (top / "S5pro").mkdir(parents=True)
    small_tiff(top / "S5pro" / "x.tif", 10)
    exifgen.jpeg(top / "S5pro" / "x.jpg", exif=[(34855, "S", 200)])
    odd = f"\\\\?\\{top}\\papers etc."
    os.makedirs(odd + "\\below.")
    os.makedirs(f"\\\\?\\{top}\\S5pro\\notes.")
    Path(odd + "\\below.\\x.txt").write_text("x")
    at = top / "S5pro" if args == [] else top
    try:
        rc, out = run(script, [*args, "--input-dir", at], tmp_path)
        assert rc == 0 and "ERROR" not in out and "1/1" in out, out
        small_tiff(odd + "\\below.\\y.tif", 99)
        rc, out = run(script, [*args, "--input-dir", at], tmp_path)
        if script == COPY_EXIF:             # it takes no TIFF of a folder that is not named S5pro
            assert rc == 0 and "ERROR" not in out, out
        else:
            assert rc == 1 and out.count(ODD_LINE) == 1 and "papers etc." in out, out
        if script == COMPRESS:              # nor does a run that is told not to
            shutil.rmtree(top / "S5pro" / "ZIP")
            rc, out = run(script, [*args, "--input-dir", top, "--include-folders", "S5pro"], tmp_path)
            assert rc == 0 and "ERROR" not in out, out
        if args == ["--auto-find"]:
            os.makedirs(odd + "\\old S5pro")
            small_tiff(odd + "\\old S5pro\\z.tif", 99)
            rc, out = run(script, [*args, "--input-dir", at], tmp_path)
            assert rc == 1 and out.count(ODD_LINE) == 1, out
    finally:
        shutil.rmtree(odd, ignore_errors=True)
        shutil.rmtree(f"\\\\?\\{top}\\S5pro\\notes.", ignore_errors=True)


@windows
@need_tools
@pytest.mark.parametrize("script,args", [(COMPRESS, ["--mode", 1]), (COPY_EXIF, []),
                                         ("generate_thumbnails.py", [])])
def test_r4_as_the_input_folder(tmp_path, rolls, script, args):
    r"""`--input-dir "...\roll."` worked on `roll` without a word. In a list file too, where the space stays."""
    top, name = rolls
    before = tree(top)
    lists = [["--input-dir", f"{top}\\{name}"], ["--input-dir", f"{top}\\{name}\\"]]
    if script != "generate_thumbnails.py":
        (tmp_path / "list.txt").write_text(f"{top}\\{name}\n", encoding="utf-8")
        lists.append(["--input-dir-file", tmp_path / "list.txt"])
    for where in lists:
        rc, out = run(script, [*args, *where], tmp_path)
        assert rc == 1 and "ERROR: input directory not read: Windows opens another folder by its name" in out, out
        assert tree(top) == before


@windows
def test_r4_the_neighbours_of_an_input_name(tmp_path, monkeypatch):
    """A dot inside a name, `.` and `..`, a slash at the end, and the spaces of "A ; B" are what they were."""
    for name in ("a.b", "2025.03.09 伊豆沼"):
        (tmp_path / name).mkdir()
    monkeypatch.chdir(tmp_path / "a.b")
    ok = [".", "..", ".\\", "..\\a.b", f"{tmp_path}\\a.b\\", f" {tmp_path}\\a.b ", f"{tmp_path}/2025.03.09 伊豆沼"]
    for entry in ok:
        found, missing = tw.resolve_input_dirs([entry])
        assert len(found) == 1 and not missing, entry
    assert tw.resolve_input_dirs([f"{tmp_path}\\a.b", " ", f"{tmp_path}\\A.B "])[0] == [f"{tmp_path}\\a.b"]
    assert tw.resolve_input_dirs([f"{tmp_path}\\a.b \\"])[0] == [f"{tmp_path}\\a.b"], "no such folder: a slip"
    for entry in (f"{tmp_path}\\a.b.", f"{tmp_path}\\a.b.\\", f"{tmp_path}\\gone.\\x", "a.b.."):
        found, missing = tw.resolve_input_dirs([entry])
        assert not found and isinstance(missing[0], tw.OddFolder), entry
        assert "not read" in tw.input_dir_problem(missing[0])
    assert tw.input_dir_problem(tw.resolve_input_dirs([str(tmp_path / "gone")])[1][0]) == \
        f"input directory not found: {tmp_path / 'gone'}"


@windows
def test_r4_a_folder_the_filters_leave_out_is_not_said(tmp_path, rolls):
    top, name = rolls
    os.rename(top / "roll", top / "ZIP")
    shutil.move("\\\\?\\" + str(top) + "\\" + name, "\\\\?\\" + str(top / "ZIP") + "\\" + name)
    try:
        said = []
        unread: list = []
        tw.list_files(top, True, unread)
        assert [type(f) for f in unread] == [tw.OddFolder]
        tw.report_unread_folders(lambda *a: said.append(a), lambda t: said.append(t), unread, [str(top)],
                                 lambda d: tw.path_excluded(d, str(top), ["ZIP"]))
        assert said == []
        assert [Path(d).name for d in tw.list_dirs(top, True)] == ["ZIP"]
    finally:
        shutil.rmtree("\\\\?\\" + str(top / "ZIP") + "\\" + name, ignore_errors=True)


@windows
def test_r4_the_wizards_own_walks(tmp_path, rolls, monkeypatch, capsys):
    from tiff_workflow import wizard as ct
    monkeypatch.setattr(ct, "console", None)
    top, name = rolls
    os.mkdir("\\\\?\\" + str(top) + "\\" + name + "\\OLD_TIFFs")
    assert [p.name for p in ct._dirs_below(top)] == ["roll"]
    assert "Not searched: " in capsys.readouterr().out
    assert ct._diagnose_targets([top]) == [top / "roll" / "x.tif"]
    out = capsys.readouterr().out
    assert "Not checked: " in out and "rename it" in out


@pytest.mark.skipif(os.name != "nt", reason="NTFS rights")
@need_tools
@pytest.mark.parametrize("script,args", [(COMPRESS, ["--mode", 9]), (COMPRESS, ["--mode", 9, "--dry-run"]),
                                         (COPY_EXIF, []), ("generate_thumbnails.py", ["--recursive"])])
def test_an_input_folder_that_cannot_be_listed_is_an_error(tmp_path, script, args):
    """v3.4.0: a WARN and exit 0, also when it was the only folder of a scheduled run. A folder below it stays a
    WARN and exit 0: the root of a drive always has some."""
    from backends import allow_read, deny_read
    top = tmp_path / FOLDER
    (top / "shut").mkdir(parents=True)
    small_tiff(top / "shut" / "x.tif", 10)
    small_tiff(top / "a.tif", 10)
    exifgen.jpeg(top / "a.jpg", exif=[(34855, "S", 200)])
    deny_read(top / "shut" / "x.tif")
    try:
        rc, out = run(script, [*args, "--input-dir", top / "shut"], tmp_path)
        assert rc == 1 and f"ERROR (cannot read the input folder) | {top}\\shut" in out, out
        rc, out = run(script, [*args, "--input-dir", top], tmp_path)
        assert rc == 0 and f"WARN | cannot read folder (skipped): {top}\\shut" in out, out
    finally:
        allow_read(top / "shut" / "x.tif")


# --- the History entry, read back ------------------------------------------------------------------------

_P = ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
      'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#">%s</rdf:RDF></x:xmpmeta><?xpacket end="w"?>')
_DESC = '<rdf:Description rdf:about="" xmlns:xmp="http://ns.adobe.com/xap/1.0/">%s</rdf:Description>'
PACKETS = {
    "none": None,
    "sound": (_P % (_DESC % "<xmp:CreatorTool>a scanner</xmp:CreatorTool>")).encode(),
    # one property twice: exiftool drops every XMP edit of the command and exits 0
    "dup": (_P % (_DESC % "<xmp:CreatorTool>a</xmp:CreatorTool><xmp:CreatorTool>b</xmp:CreatorTool>")).encode(),
    "NULs": bytes(400),
}


def with_xmp(path, packet, stretched=False):
    img = (np.arange(3 * 40 * 60).reshape(3, 40, 60) * 7) % 256
    page = tiffgen.page(img * 257 if stretched else img, 2, bits=16 if stretched else 8,
                        tags=[] if packet is None else [(700, 1, list(packet))])
    tiffgen.write(str(path), page)
    return path


@need_tools
@pytest.mark.parametrize("kind", PACKETS)
def test_a_history_entry_that_is_not_there_is_said(tmp_path, kind):
    """v3.4.0: `OK` for "dup" and "NULs", without an entry."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    f = with_xmp(tmp_path / "x.tif", PACKETS[kind]).replace(folder / "a.tif")
    rc, out = run(COMPRESS, ["--mode", 1, "--input-dir", folder], tmp_path)
    made = folder / "ZIP" / "a.tif"
    entry = tw.exiftool(["-s3", "-XMP-xmpMM:HistorySoftwareAgent", str(made)]).strip() if made.exists() else ""
    assert f.exists()
    if kind in ("none", "sound"):
        assert rc == 0 and "] OK (" in out and entry == tw.history_agent(), out
    else:
        assert not entry
        assert "[history not written] | a.tif" in out and "] WARN (" in out or "] ERROR (" in out, out


@need_tools
def test_a_second_entry_is_added_and_found(tmp_path):
    """`+=`: magick carried the packet, so the entry joins the one an earlier run wrote -- and a file whose
    only entry is an EARLIER one has not got this run's."""
    folder = tmp_path / FOLDER
    folder.mkdir()
    with_xmp(tmp_path / "x.tif", PACKETS["sound"]).replace(folder / "a.tif")
    for mode in (1, 1):
        rc, out = run(COMPRESS, ["--mode", mode, "--input-dir", folder, "--overwrite"], tmp_path)
        assert rc == 0 and "history not written" not in out, out
    made = folder / "ZIP" / "a.tif"
    when = tw.exiftool(["-s3", "-XMP-xmpMM:HistoryWhen", str(made)]).strip().replace(":", "-", 2)
    packet = tiffraw.read_structure(str(made)).pages[0].tags[700].value.decode()
    stamp = re.search(r'stEvt:when(?:="|>)([^"<]+)', packet).group(1)
    assert when and tw.history_recorded(str(made), stamp)
    assert not tw.history_recorded(str(made), "2001-01-01T00:00:00+09:00")
    assert not tw.history_recorded(str(tmp_path / "gone.tif"), stamp)


@need_tools
@pytest.mark.parametrize("kind", ["sound", "dup", "NULs"])
def test_the_padded_conversion_knows_that_its_entry_is_missing(tmp_path, kind):
    """The entry is the only record that the file held 16 bits: without it the result says so (exif_ok), and
    the photo keeps its 16 bits (_finalize_padded). v3.4.0 landed the "dup" one without it."""
    from tiff_workflow import wizard as ct
    f = with_xmp(tmp_path / "a.tif", PACKETS[kind], stretched=True)
    before = md5(f)
    r = ct._convert_padded(f, tmp_path / "a8.tif")
    assert md5(f) == before
    if kind == "sound":
        assert r.status == "ok" and r.exif_ok, r
        assert tw.history_agent().encode() in tiffraw.read_structure(str(tmp_path / "a8.tif")).pages[0].tags[700].value
    else:
        assert not r.exif_ok, r


# --- a TMP that is too long --------------------------------------------------------------------------------

@windows
@pytest.mark.parametrize("module", ["convert_tiff.py compress", "convert_tiff.py copy-exif", "convert_tiff.py",
                                    "-m compress_tiff_zip", "-m copy_exif_to_tiff", "-m generate_thumbnails"])
@pytest.mark.parametrize("units,name", [(260, "TMP"), (261, "TMP"), (261, "TEMP")])
def test_a_tmp_too_long_is_said_at_once(tmp_path, module, units, name):
    """v3.4.0: nothing was printed and nothing ended (Windows' GetTempPathW). One sentence, exit 1; 260 is
    fine. An emoji is two units."""
    import subprocess
    base = str(tmp_path / "t") + "\\"
    long = base + "\U0001F4F7" + "x" * (units - tw.path_units(base) - 2)
    assert tw.path_units(long) == units
    env = {k: v for k, v in os.environ.items() if k.upper() not in ("TMP", "TEMP", "TMPDIR")}
    env.update({name: long, "PYTHONIOENCODING": "utf-8"})
    if units == 260:
        env["TMP"] = long
    install = Path(INSTALL or ROOT)
    what = ([str(install / "convert_tiff.py"), *module.split()[1:]] if module.startswith("convert")
            else ["-m", "tiff_workflow." + module.split()[1]])
    r = subprocess.run([sys.executable, *what, "--version" if module == "convert_tiff.py" else "--help"],
                       cwd=str(install), env=env, stdin=subprocess.DEVNULL, capture_output=True, timeout=60)
    out = r.stdout.decode("utf-8", "replace")
    if units == 260:
        assert r.returncode == 0 and "ERROR" not in out, out
    else:
        assert r.returncode == 1 and out.count("\n") == 1, out
        assert f"ERROR: the path of the temp folder ({name}) has 261 characters" in out, out


@windows
def test_which_of_the_two_counts(monkeypatch):
    long, short = "C:\\" + "x" * 300, "C:\\t"
    for tmp, temp, bad in ((short, long, ""), (long, short, "TMP"), (None, long, "TEMP"), ("", long, "TEMP"),
                           (None, None, ""), ("C:\\" + "x" * 256 + "\\", short, ""),
                           ("C:\\" + "x" * 257 + "\\", short, "TMP")):
        for key, v in (("TMP", tmp), ("TEMP", temp)):
            monkeypatch.delenv(key, raising=False) if v is None else monkeypatch.setenv(key, v)
        said = tw.temp_path_problem()
        assert (f"({bad})" in said) if bad else said == "", (tmp, temp, said)


# --- R1: an edit that keeps the size and the date ------------------------------------------------------------

def edited(path, old=b"AAAAAAAA", new=b"BBBBBBBB"):
    """Another program's edit of the same length that puts the date back, as `exiftool -P` writes it: a new
    file takes the name. Size and date are the same to the nanosecond, the file id is not."""
    path = Path(path)
    st = os.stat(path)
    data = path.read_bytes()
    assert data.count(old) == 1
    side = path.with_name("edit.tmp")
    side.write_bytes(data.replace(old, new))
    os.utime(side, ns=(st.st_atime_ns, st.st_mtime_ns))
    os.replace(side, path)
    now = os.stat(path)
    assert (now.st_size, now.st_mtime_ns) == (st.st_size, st.st_mtime_ns)
    return data


def test_r1_what_counts_as_the_same_file(tmp_path):
    """Section 4 of the plan: what a run, a viewer, a backup or a sync program does to a photo that stays the
    same leaves its id; an id missing on either side decides nothing."""
    p = tmp_path / "伊豆沼 [x].tif"
    p.write_bytes(b"AAAAAAAA photo")
    seen = tw.file_identity(p)
    assert len(seen) == 3 and seen[2]
    st = os.stat(p)

    def state(*more):
        return tw.source_state(str(p), *(more or seen))
    p.read_bytes()
    shutil.copy2(p, tmp_path / "copy.tif")
    os.chmod(p, 0o444)
    os.chmod(p, 0o666)
    os.link(p, tmp_path / "link.tif")
    os.unlink(tmp_path / "link.tif")
    os.rename(p, tmp_path / "away.tif")
    os.rename(tmp_path / "away.tif", p)
    os.utime(p, ns=(st.st_atime_ns, st.st_mtime_ns))
    if os.name == "nt":
        import ctypes
        assert ctypes.windll.kernel32.SetFileAttributesW(str(p), 0x80)       # the archive mark cleared
    assert state() == "same" and tw.is_as_seen(str(p), seen)
    edited(p)
    assert state() == "changed" and not tw.is_as_seen(str(p), seen)
    assert state(*seen[:2]) == "same" and state(*seen[:2], None) == "same", "no id: size and date decide"
    assert tw.is_as_seen(str(p), seen[:2]), "what an older caller recorded"


def test_r1_a_volume_that_gives_no_id(tmp_path, monkeypatch):
    p = tmp_path / "a.tif"
    p.write_bytes(b"photo")
    seen = tw.file_identity(p)
    monkeypatch.setattr(tw, "file_id", lambda st: None)
    assert tw.source_state(str(p), *seen) == "same"
    assert tw.file_identity(p)[2] is None
    p.write_bytes(b"another")
    assert tw.source_state(str(p), *seen) == "changed"


@need_tools
@pytest.mark.parametrize("mode,extra", [(0, []), (9, []), (8, []), (2, "in place"), (1, [])])
def test_r1_compress_keeps_an_edit_saved_during_the_run(tmp_path, monkeypatch, capsys, mode, extra):
    """v3.4.0: mode 8 put the old photo over the edit, `OK`; modes 0/9 had it only in OLD_TIFFs."""
    from tiff_workflow import compress_tiff_zip as cz
    folder = tmp_path / FOLDER
    folder.mkdir()
    img = np.arange(3 * 40 * 60).reshape(3, 40, 60) % 256
    tiffgen.write(str(tmp_path / "x.tif"), tiffgen.page(img, 2, tags=[(315, 2, [b"AAAAAAAA\0"])]))
    f = (tmp_path / "x.tif").replace(folder / "a.tif")
    real = tw.tiff_metadata_diff

    def then_somebody_edits(src, dst, *a, **k):
        out = real(src, dst, *a, **k)
        edited(src)
        return out
    monkeypatch.setattr(tw, "tiff_metadata_diff", then_somebody_edits)
    monkeypatch.chdir(tmp_path)
    args = ["--mode", str(mode), "--input-dir", str(folder), "--force-sequential"]
    if extra == "in place":
        args += ["--output-dir", str(folder), "--overwrite"]
    rc = cz.main(args)
    out = capsys.readouterr().out
    assert b"BBBBBBBB" in f.read_bytes() and tiffraw.read_structure(str(f)).pages[0].tags[259].value[:1] == b"\1"
    if mode == 1:           # the photo is not touched there: nothing to refuse
        assert rc == 0, out
        return
    assert rc == 1 and "ERROR (" in out and "changed" in out, out
    assert [p.name for p in folder.rglob("*") if p.is_file()] == ["a.tif"], "the copy of the old photo went"


@need_tools
def test_r1_copy_exif_keeps_an_edit_saved_before_the_zip_lands(tmp_path, monkeypatch, capsys):
    """Its own EXIF write gives the photo a new id: what is compared is recorded after it."""
    from tiff_workflow import copy_exif_to_tiff as cx
    folder = tmp_path / FOLDER
    folder.mkdir()
    img = np.arange(3 * 40 * 60).reshape(3, 40, 60) % 256
    for name in ("a.tif", "b.tif"):
        tiffgen.write(str(tmp_path / "x.tif"), tiffgen.page(img, 2, tags=[(315, 2, [b"AAAAAAAA\0"])]))
        (tmp_path / "x.tif").replace(folder / name)
        exifgen.jpeg((folder / name).with_suffix(".jpg"), exif=[(34855, "S", 200)])
    real = tw.tiff_metadata_diff

    def then_somebody_edits(src, dst, *a, **k):
        out = real(src, dst, *a, **k)
        if Path(src).name == "a.tif":
            edited(src)
        return out
    monkeypatch.setattr(tw, "tiff_metadata_diff", then_somebody_edits)
    monkeypatch.chdir(tmp_path)
    rc = cx.main(["--input-dir", str(folder), "--compress-zip", "--workers", "1"])
    out = capsys.readouterr().out
    assert rc == 1 and "ERROR (the TIFF changed while it was being compressed - left as it is) | a.tif" in out, out
    assert "OK+ZIP | b.tif" in out, out
    assert b"BBBBBBBB" in (folder / "a.tif").read_bytes()
    assert tiffraw.exif_directories(folder / "a.tif").entries["ExifIFD", 34855].count == 1
    assert sorted(p.name for p in folder.iterdir()) == ["a.jpg", "a.tif", "b.jpg", "b.tif"]


def test_r1_a_destination_seen_before_is_another_file_now(tmp_path):
    """--overwrite replaces what the run saw there: not a file of the same size and date that took its name."""
    p = tmp_path / "out.tif"
    p.write_bytes(b"AAAAAAAA earlier output")
    seen = tw.file_identity(p)
    edited(p)
    from tiff_workflow import compress_tiff_zip as cz
    written = tmp_path / "new.tif"
    written.write_bytes(b"new")
    route = cz._Route(str(written), str(p), cz.ROUTE_OVER)
    assert tw.DESTINATION_CHANGED in cz._land_own_output(route, seen, "out.tif")
    assert b"BBBBBBBB" in p.read_bytes()


@need_tools
def test_r1_the_wizards_conversion_moves_no_id(tmp_path, monkeypatch, capsys):
    """Its own chmod and hard link change the change time, never the id: an untouched photo is converted."""
    from tiff_workflow import wizard as ct
    f = with_xmp(tmp_path / "a.tif", None, stretched=True)
    os.chmod(f, 0o444)
    seen = tw.file_identity(f)
    os.chmod(f, 0o666)
    os.link(f, tmp_path / "backup.tif")
    assert ct._photo_changed(f, seen, tmp_path / "x") is None
    os.unlink(tmp_path / "backup.tif")
    data = f.read_bytes()
    side = tmp_path / "side"
    side.write_bytes(data)
    os.utime(side, ns=(seen[1], seen[1]))
    os.replace(side, f)
    assert "changed" in ct._photo_changed(f, seen, tmp_path / "x")
