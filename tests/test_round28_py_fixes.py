"""audit round 28 (Fable bug sweep, 2026-11-11) -- the Python side.

#1/#2  magick collapses an all-neutral RGB page to one gray channel (and writes a neutral
       RGB+IR scan with half its samples); the padded conversion and the Delete OLD_TIFFs
       gate compared pixels through magick's own decode and could not see it.
#3     UTF-8 IPTC text (伊豆沼) came back '???' after a trip through the MIE container.
#5     padded 16 -> 8: the original left its place before the converted file arrived.
#10/16 renamed-backup rules (move_old_backups.py, the wizard's stranded scan).
#11    the Delete OLD_TIFFs gate read EXIF only (XMP/IPTC loss purged the last copy).
#13-15, #21: overlay key case, AutoFind ';', relative preset folders, -SrgbProfile auto,
       manifest folder names, the unattended refusal, Diagnose preset details.

Real files from the owner's fixtures (E:\\TESTE, copied, never modified) where the bug only
shows on real data; every path is hostile (Japanese, [ ], spaces, '%' where it matters).
"""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "tools"))
from tiff_workflow import wizard as ct  # noqa: E402
import move_old_backups as mop  # noqa: E402
from test_presets import _cfg as _preset_cfg, _compress_entry, calls  # noqa: E402,F401
from test_diagnose_preset import (  # noqa: E402,F401
    _cfg as _diag_cfg, _entry as _diag_entry, _padded, _settings, _tree, home)

# TW_FIXTURES is the fixture ROOT, as for the battery and test_round28_backends.py (it named
# TIFF_scans_varied itself here, and a run with TW_FIXTURES=E:\TESTE skipped these: round 40)
FIXTURES = Path(os.environ.get("TW_FIXTURES", r"E:\TESTE")) / "TIFF_scans_varied"
NEUTRAL_RGB = FIXTURES / "rgb16_photoshop_noicc__000015990010.tif"
NEUTRAL_RGBI = FIXTURES / "rgbi16_vuescan_srgb__0019.tif"
HOSTILE = Path("190815_Film_伊豆沼_夏 [FINAL]") / "NORITSU"

requires_tools = pytest.mark.skipif(
    shutil.which("magick") is None or shutil.which("exiftool") is None,
    reason="ImageMagick + exiftool required")
requires_fixtures = pytest.mark.skipif(
    not (NEUTRAL_RGB.is_file() and NEUTRAL_RGBI.is_file()),
    reason="owner's real-photo fixtures not available")


@pytest.fixture(autouse=True)
def _no_overlay(monkeypatch):
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")


def _magick(*args):
    subprocess.run(["magick", *map(str, args)], check=True, capture_output=True, timeout=300)


def _exif_write(path, *tags):
    r = ct._run_exiftool(["-q", "-q", "-overwrite_original", *tags, str(path)], 120)
    assert r.returncode == 0


def _tags(path, *names):
    r = ct._run_exiftool(["-j", "-G1", *names, str(path)], 120, text=True)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)[0]


def _ifd0_layout(path):
    """(SamplesPerPixel, PhotometricInterpretation) of IFD0, read here (not with the code
    under test) so the pre-fix run fails on the bug, not on a missing helper."""
    t = _tags(path, "-n", "-IFD0:SamplesPerPixel", "-IFD0:PhotometricInterpretation")
    return t.get("IFD0:SamplesPerPixel", 1), t.get("IFD0:PhotometricInterpretation")


def _hostile_file(tmp_path: Path, name: str, build) -> Path:
    """Build with an ASCII name (magick globs '[ ]' in outputs), then move it under the
    hostile folder."""
    tmp_path.joinpath("_b").mkdir(exist_ok=True)
    plain = tmp_path / "_b" / "build.tif"
    build(plain)
    dst = tmp_path / HOSTILE / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(str(plain), str(dst))
    return dst


def _padded_crop(src: Path):
    """A padded (8-bit data in 16-bit) crop of a REAL neutral scan, kept RGB(+IR)."""
    def build(out):
        _magick(src, "-crop", "640x400+900+900", "+repage", "-depth", "8", "-depth", "16",
                "-type", "TrueColor", "-compress", "none", out)
    return build


# --- #1/#2: the padded conversion keeps the sample layout -----------------------------


@requires_tools
@requires_fixtures
@pytest.mark.parametrize("src, spp", [(NEUTRAL_RGB, 3), (NEUTRAL_RGBI, 4)],
                         ids=["neutral_rgb", "neutral_rgb_ir"])
def test_padded_conversion_keeps_rgb_of_a_neutral_real_scan(tmp_path, src, spp):
    f = _hostile_file(tmp_path, "0014_14 (2).tif", _padded_crop(src))
    assert _ifd0_layout(f) == (spp, 2)
    staging = tmp_path / "staging"
    staging.mkdir()
    res = ct._process_single_padded(f, staging)
    status, tmp8 = res.status, res.tmp8
    assert status == "ok", res
    assert _ifd0_layout(tmp8) == (spp, 2), "the 8-bit file lost its RGB samples"


def test_layout_gate_refuses_a_collapsed_page():
    rgb = [{"cls": "rgb", "spp": 3, "alpha": (), "bits": "16 16 16", "fmt": "1"}]
    gray = [{"cls": "gray", "spp": 1, "alpha": (), "bits": "16", "fmt": "1"}]
    assert ct._sample_layout_diff(rgb, gray)
    assert ct._sample_layout_diff(rgb, None)
    assert ct._sample_layout_diff(rgb, rgb + gray)          # a page more or less
    assert ct._sample_layout_diff(rgb, [dict(rgb[0], bits="8 8 8")])
    assert not ct._sample_layout_diff(rgb, [dict(rgb[0], bits="8 8 8")], compare_bits=False)
    # round 37 checker N-1: a dict without "fmt" is a difference, never a KeyError
    no_fmt = [{k: v for k, v in rgb[0].items() if k != "fmt"}]
    assert ct._sample_layout_diff(rgb, no_fmt) == "page 0 fmt 1 -> None"
    assert ct._magick_keep_type_args(rgb) == ["-type", "TrueColor"]
    assert ct._magick_keep_type_args(rgb + gray) == []      # -type is global: mixed gets none
    assoc = [{"cls": "rgb", "spp": 4, "alpha": ("1",), "bits": "16 16 16 16", "fmt": "1"}]
    assert ct._magick_keep_type_args(assoc) == ["-type", "TrueColorAlpha",
                                                "-define", "tiff:alpha=associated"]


def test_the_wizards_layout_read(monkeypatch):
    """v3.1 phase 5: the wizard reads the layout with its own exiftool run (a timeout scaled
    by size) and the common parser, into its dictionaries. Each case below is a mutation of
    the phase-5 sweep that no test caught."""
    said = {}
    monkeypatch.setattr(ct, "_run_exiftool", lambda args, timeout, text=False: SimpleNamespace(
        returncode=said.get("rc", 0), stdout=said["out"], stderr=""))
    said["out"] = ("[IFD0] SamplesPerPixel: 4\n[IFD0] PhotometricInterpretation: 2\n"
                   "[IFD0] ExtraSamples: 2\n[IFD0] BitsPerSample: 16 16 16 16\n"
                   "[IFD1] PhotometricInterpretation: 5\n")
    assert ct._tiff_sample_layout("x.tif") == [
        {"cls": "rgb", "spp": 4, "alpha": ("2",), "bits": "16 16 16 16", "fmt": "1"},  # the alpha is kept
        {"cls": "5", "spp": 1, "alpha": (), "bits": "1", "fmt": "1"}]       # "5", as the reasons said
    said["out"] = "[IFD0] SamplesPerPixel: 3\n"
    assert ct._tiff_sample_layout("x.tif") is None, "no Photometric: unreadable, never a file of no pages"
    said["out"] = "[IFD0] PhotometricInterpretation: 2\n[IFD2] PhotometricInterpretation: 2\n"
    assert ct._tiff_sample_layout("x.tif") is None, "a gap in the IFDs"
    said.update(rc=1, out="[IFD0] PhotometricInterpretation: 2\n")
    assert ct._tiff_sample_layout("x.tif") is None, "exiftool failed"


# --- #1 + #11: the Delete OLD_TIFFs gate --------------------------------------------


@requires_tools
@requires_fixtures
def test_purge_gate_sees_a_gray_collapse_and_lost_xmp_iptc(tmp_path):
    def build_old(out):
        _magick(NEUTRAL_RGB, "-crop", "640x400+900+900", "+repage", "-type", "TrueColor",
                "-compress", "none", out)
    old = _hostile_file(tmp_path, "OLD_TIFFs/0014_14 (2).tif", build_old)
    _exif_write(old, "-IPTC:CodedCharacterSet=UTF8", "-IPTC:Keywords=伊豆沼",
                "-IPTC:Caption-Abstract=伊豆沼の夏", "-XMP-dc:Subject=伊豆沼", "-EXIF:Make=FUJIFILM")
    new = tmp_path / HOSTILE / "0014_14 (2).tif"

    def rewrite(type_args):
        plain = tmp_path / "_b" / "rw.tif"
        plain.unlink(missing_ok=True)
        _magick(old, "-compress", "zip", *type_args, plain)
        ct._run_exiftool(["-q", "-overwrite_original", "-tagsfromfile", str(old), "-all:all",
                          "-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet", "-unsafe",
                          str(plain)], 120)
        shutil.move(str(plain), str(new))

    rewrite(["-type", "TrueColor"])                       # a correct copy passes
    ok, detail = ct._compare_tiff_metadata(old, new)
    assert ok, detail

    _exif_write(new, "-XMP:all=", "-IPTC:all=")          # keywords and captions lost
    ok, detail = ct._compare_tiff_metadata(old, new)
    assert not ok and detail.startswith("METADATA_MISMATCH ("), detail
    lost = ct.tw.tiff_metadata_diff(str(old), str(new))  # audit round 40: the purge's comparator
    assert "IPTC:Keywords lost" in lost and "XMP-dc:Subject lost" in lost, lost

    rewrite(["-type", "TrueColor"])
    _exif_write(new, "-IPTC:Keywords=???")                # the '???' of finding #3
    assert not ct._compare_tiff_metadata(old, new)[0]

    rewrite([])                                           # magick's gray collapse
    assert _ifd0_layout(new) == (1, 1), "precondition: magick collapsed it"
    ok, detail = ct._compare_tiff_metadata(old, new)
    assert not ok and "SAMPLE_LAYOUT" in detail, detail


def test_one_rmse_reading():
    """v3.1 phase 7 (W3): magick prints a large RMSE in scientific notation; an older pattern
    read the "06" of "1.23457e+06" as the value -- a large difference taken for a tiny one."""
    assert ct._rmse_value("1.23457e+06 (0.0188)")[0] == 1.23457e+06
    assert ct._rmse_value("12.5 (0.000191)")[0] == 12.5
    assert ct._rmse_value("0 (0)") == (0.0, "0 (0)")
    for nothing in ("", "compare: image widths or heights differ"):
        assert ct._rmse_value(nothing)[0] is None, nothing


@requires_tools
def test_both_gates_read_the_rmse_through_one_function(tmp_path, monkeypatch):
    """v3.1 phase 7 (W3): the purge gate (a page compare) and the Diagnose round trip each
    parsed `magick compare` with a copy of the same regex; now both call _rmse_value, so a fix
    to the reading reaches both. A double that says "they differ" must turn both verdicts."""
    def build(out):
        _magick("-size", "96x64", "gradient:red-blue", "-depth", "8", "-depth", "16",
                "-type", "TrueColor", "-compress", "none", out)
    old = _hostile_file(tmp_path, "OLD_TIFFs/0014_14 (2) 50%.tif", build)
    new = old.parent.parent / old.name
    shutil.copyfile(old, new)
    assert ct._compare_tiff_metadata(old, new)[0], "precondition: a copy passes the gate"
    assert ct._is_real_16bit(new)[0] is False, "precondition: the file is padded"
    seen = []
    monkeypatch.setattr(ct, "_rmse_value", lambda out: seen.append(out) or (7.0, "7 (0.0001)"))
    ok, detail = ct._compare_tiff_metadata(old, new)
    assert not ok and "PIXEL_DIFF" in detail, detail
    assert ct._is_real_16bit(new)[:2] == (True, 7.0)
    assert len(seen) == 2


# --- #3: UTF-8 IPTC through the '%' container ---------------------------------------


@requires_tools
@requires_fixtures
def test_padded_conversion_keeps_japanese_iptc_through_the_mie_container(tmp_path):
    f = _hostile_file(tmp_path, "50%off (2).tif", _padded_crop(NEUTRAL_RGB))
    # -IPTCDigest=new: the Photoshop scan's digest (all zeros) no longer matches the IPTC this
    # writes, and since audit round 39 the conversion's '%' route is compress's container,
    # which refuses a dump that warns ("IPTCDigest is not current"): a file as Photoshop
    # would have saved it. The real scan itself passes as it is.
    _exif_write(f, "-IPTC:CodedCharacterSet=UTF8", "-IPTC:Keywords=伊豆沼",
                "-IPTC:Caption-Abstract=伊豆沼の夏", "-XMP-dc:Subject=伊豆沼", "-IPTCDigest=new")
    staging = tmp_path / "staging"
    staging.mkdir()
    res = ct._process_single_padded(f, staging)
    assert res.status == "ok" and res.exif_ok, res
    t = _tags(res.tmp8, "-IPTC:Keywords", "-IPTC:Caption-Abstract", "-XMP-dc:Subject")
    assert t.get("IPTC:Keywords") == "伊豆沼", t
    assert t.get("IPTC:Caption-Abstract") == "伊豆沼の夏", t


# --- #5: the padded swap never leaves the place empty -------------------------------


class _Kill(BaseException):
    """Stands for the process dying: no `except Exception` catches it."""


def _fake_padded_result(staging_holder):
    def fake(tiff_path, staging):
        tmp8 = staging / f"tmp8_{tiff_path.name.replace('[', '(').replace(']', ')')}"
        tmp8.write_bytes(b"z" * 100)
        return ct.PaddedResult(tiff_path.name, tiff_path.parent, "ok", 2000, 100, 95.0, True, None, tmp8)
    return fake


@pytest.mark.parametrize("kill_on", ["into_place", "backup"])
def test_padded_swap_killed_midway_leaves_a_photo_in_place(tmp_path, monkeypatch, kill_on):
    photo = tmp_path / HOSTILE / "0014_14 (2).tif"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"x" * 2000)
    monkeypatch.setattr(ct, "_process_single_padded", _fake_padded_result(None))
    monkeypatch.setattr(ct, "_memory_budget", lambda *a, **k: (None, {}))
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)

    real_replace, real_move, real_link = os.replace, shutil.move, os.link

    def is_final(dst):
        return os.path.normcase(os.path.abspath(str(dst))) == os.path.normcase(str(photo))

    def is_backup(dst):
        return "OLD_PADDED" in str(dst)

    def guard(real):
        def wrapped(src, dst, *a, **k):
            if kill_on == "into_place" and is_final(dst):
                raise _Kill()
            if kill_on == "backup" and is_backup(dst):
                raise _Kill()
            return real(src, dst, *a, **k)
        return wrapped

    monkeypatch.setattr(os, "replace", guard(real_replace))
    monkeypatch.setattr(shutil, "move", guard(real_move))
    monkeypatch.setattr(os, "link", guard(real_link))
    cfg = SimpleNamespace(config=ct.ToolConfig())
    with pytest.raises(_Kill):
        ct._compress_padded_files([photo], tmp_path / "temp", workers=1, cfg=cfg)
    assert photo.exists(), "the photo's place is EMPTY after a kill"
    assert photo.read_bytes() in (b"x" * 2000, b"z" * 100)


def test_padded_swap_keeps_backup_and_replaces_atomically(tmp_path, monkeypatch):
    photo = tmp_path / HOSTILE / "0014_14 (2).tif"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"x" * 2000)
    monkeypatch.setattr(ct, "_process_single_padded", _fake_padded_result(None))
    monkeypatch.setattr(ct, "_memory_budget", lambda *a, **k: (None, {}))
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    cfg = SimpleNamespace(config=ct.ToolConfig())
    done = ct._compress_padded_files([photo], tmp_path / "temp", workers=1, cfg=cfg)
    assert done["converted"] == 1 and done.get("failed", []) == []
    assert photo.read_bytes() == b"z" * 100
    assert (photo.parent / "OLD_PADDED" / photo.name).read_bytes() == b"x" * 2000
    leftovers = [p.name for p in photo.parent.iterdir() if p.is_file() and p != photo]
    assert leftovers == [], leftovers


def test_padded_swap_on_a_locked_original_leaves_no_copy_in_old_padded(tmp_path, monkeypatch):
    """P4: shutil.move fell back to copy + delete on a locked file and left a full copy in
    OLD_PADDED/ while reporting the backup as failed."""
    photo = tmp_path / HOSTILE / "0014_14 (2).tif"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"x" * 2000)
    monkeypatch.setattr(ct, "_process_single_padded", _fake_padded_result(None))
    monkeypatch.setattr(ct, "_memory_budget", lambda *a, **k: (None, {}))
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    cfg = SimpleNamespace(config=ct.ToolConfig())
    with open(photo, "rb"):                 # open without delete sharing (Windows)
        done = ct._compress_padded_files([photo], tmp_path / "temp", workers=1, cfg=cfg)
    assert photo.read_bytes() == b"x" * 2000
    if sys.platform == "win32":
        assert done["converted"] == 0, done
        copies = list((photo.parent / "OLD_PADDED").glob("*")) if (photo.parent / "OLD_PADDED").exists() else []
        assert copies == [], copies
    assert not [p for p in photo.parent.iterdir() if p.is_file() and p != photo]


@pytest.mark.skipif(sys.platform != "win32", reason="the read-only attribute blocks a rename on Windows only")
def test_padded_swap_replaces_a_read_only_original(tmp_path, monkeypatch):
    """Review of round 28: os.replace refuses a READ-ONLY destination, and the hard link in
    OLD_PADDED/ shares the attribute, so it could not be unlinked either -- the conversion
    failed (v2.9.0 converted the file) and left a "backup" of a swap that never happened."""
    import stat
    photo = tmp_path / HOSTILE / "0014_14 (2).tif"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"x" * 2000)
    os.chmod(photo, stat.S_IREAD)
    monkeypatch.setattr(ct, "_process_single_padded", _fake_padded_result(None))
    monkeypatch.setattr(ct, "_memory_budget", lambda *a, **k: (None, {}))
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    cfg = SimpleNamespace(config=ct.ToolConfig())
    backup = photo.parent / "OLD_PADDED" / photo.name
    try:
        done = ct._compress_padded_files([photo], tmp_path / "temp", workers=1, cfg=cfg)
        assert done["converted"] == 1 and done.get("failed", []) == [], done
        assert photo.read_bytes() == b"z" * 100
        assert os.access(photo, os.W_OK), "the converted file must not be read-only"
        assert backup.read_bytes() == b"x" * 2000
        assert not os.access(backup, os.W_OK), "the original keeps its read-only mark"
        assert [p.name for p in photo.parent.iterdir() if p.is_file()] == [photo.name]
    finally:
        for p in (photo, backup):
            if p.exists():
                os.chmod(p, stat.S_IWRITE)


def test_padded_swap_that_fails_on_a_read_only_original_leaves_it_as_it_was(tmp_path, monkeypatch):
    """The swap still fails when the file is open elsewhere: no link stays in OLD_PADDED/ and
    the original is read-only again."""
    import stat
    photo = tmp_path / HOSTILE / "0014_14 (2).tif"
    photo.parent.mkdir(parents=True)
    photo.write_bytes(b"x" * 2000)
    os.chmod(photo, stat.S_IREAD)
    monkeypatch.setattr(ct, "_process_single_padded", _fake_padded_result(None))
    monkeypatch.setattr(ct, "_memory_budget", lambda *a, **k: (None, {}))
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    cfg = SimpleNamespace(config=ct.ToolConfig())
    try:
        with open(photo, "rb"):                 # open without delete sharing (Windows)
            done = ct._compress_padded_files([photo], tmp_path / "temp", workers=1, cfg=cfg)
        assert photo.read_bytes() == b"x" * 2000
        if sys.platform == "win32":
            assert done["converted"] == 0 and len(done["failed"]) == 1, done
            assert not os.access(photo, os.W_OK), "the original lost its read-only mark"
            old = photo.parent / "OLD_PADDED"
            assert not old.exists() or list(old.glob("*")) == []
        assert [p.name for p in photo.parent.iterdir() if p.is_file()] == [photo.name]
    finally:
        for p in photo.parent.rglob("*"):
            if p.is_file():
                os.chmod(p, stat.S_IWRITE)


# --- #10 / #16: renamed-backup rules -------------------------------------------------


def _put(path, data=b"x"):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def test_wizard_stranded_scan_keeps_a_stamp_that_is_the_photos_own_name(tmp_path):
    cam = tmp_path / HOSTILE
    old = cam / "OLD_TIFFs"
    own = _put(old / "Scan_20190815_143000.tif")          # its own name, nothing in place
    phone = _put(old / "IMG_20190815_143105.tif")         # an unrelated IMG.tif is there
    _put(cam / "IMG.tif")
    real_copy = _put(old / "d_20260803_081300.tif")       # a real collision copy of d.tif
    _put(old / "d.tif")
    _put(cam / "d.tif")
    got = {b.name: t.name for b, t in ct._stranded_backups(old.parent)}
    assert got.get(own.name) == own.name, got
    assert got.get(phone.name) == phone.name, got
    assert real_copy.name not in got and "d.tif" not in got, got


def test_move_old_backups_keeps_a_v2_in_old_tiffs(tmp_path):
    cam = tmp_path / HOSTILE
    v2 = _put(cam / "OLD_TIFFs" / "portrait_v2.tif")
    _put(cam / "portrait.tif")
    assert mop.place_is_empty(v2)
    padded_v2 = _put(cam / "OLD_PADDED" / "p_v2.tif")
    _put(cam / "OLD_PADDED" / "p.tif")
    _put(cam / "p.tif")
    assert not mop.place_is_empty(padded_v2)


# --- #13: overlay keys the PowerShell readers refuse -----------------------------------


@pytest.mark.parametrize("body", [
    {"compress_tiff_zip": {"cap_workers": 2, "CAP_WORKERS": 3}},
    {"compress_tiff_zip": {"": 1}},
    {"compress_tiff_zip": {"cap_workers": 2}, "COMPRESS_TIFF_ZIP": {}},
])
def test_overlay_refuses_case_duplicate_or_empty_keys(tmp_path, body):
    f = tmp_path / ".tiff_workflow_settings.json"
    f.write_text(json.dumps(body), encoding="utf-8")
    with pytest.raises(ValueError):
        ct._settings_overlay_section(f, "compress_tiff_zip")


def test_overlay_exact_duplicate_still_reads(tmp_path):
    f = tmp_path / ".tiff_workflow_settings.json"
    f.write_text('{"compress_tiff_zip": {"cap_workers": 2, "cap_workers": 3}}', encoding="utf-8")
    assert ct._settings_overlay_section(f, "compress_tiff_zip") == {"cap_workers": 3}


# --- #14: AutoFind and ';' ------------------------------------------------------------


def test_autofind_skips_a_folder_with_a_semicolon(tmp_path):
    root = tmp_path / "伊豆沼 [FINAL]"
    _put(root / "2019;S5pro" / "fuji.tif")
    _put(root / "2019" / "scan_not_fuji.tif")
    _put(root / "2020_S5pro" / "ok.tif")
    found = ct.find_folders_by_pattern(root, ["S5pro"])
    assert [p.name for p in found] == ["2020_S5pro"], found


# --- #15: a relative folder is stored absolute ----------------------------------------


def test_step_folder_returns_an_absolute_path(tmp_path, monkeypatch):
    (tmp_path / "伊豆沼 [FINAL]").mkdir()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr("builtins.input", lambda *a, **k: "伊豆沼 [FINAL]")
    cfg = SimpleNamespace(config=ct.ToolConfig())
    p = ct.step_folder(cfg)
    assert p is not None and p.is_absolute(), p
    assert p == tmp_path / "伊豆沼 [FINAL]"


# --- #21: wizard details ------------------------------------------------------------


def test_srgb_profile_auto_for_this_run_is_passed():
    wf = {"mode": 1, "workers": 1, "advanced": {"compress": {"srgb_profile": ""}}}
    argv = ct._emit_all("compress", wf, folders=[Path("C:/x")])
    i = argv.index("--srgb-profile")
    assert argv[i + 1] == "", argv
    # not edited: not passed
    argv = ct._emit_all("compress", {"mode": 1, "workers": 1}, folders=[Path("C:/x")])
    assert "--srgb-profile" not in argv


def test_manifest_collision_reads_the_backend_folder_names(monkeypatch):
    names = {"zip_suffix": "_ARC", "zip_subfolder_name": "ARC"}
    real = ct._backend_default
    monkeypatch.setattr(ct, "_backend_default",
                        lambda s, p: names[p] if p in names else real(s, p))
    root = Path("C:/lib")
    assert ct._resolve_output_folder(root / "Shoot_TIFF" / "a.tif", 4, root, "") == root / "Shoot_ARC"
    assert ct._resolve_output_folder(root / "TIFF" / "a.tif", 4, root, "") == root / "ARC"
    assert ct._resolve_output_folder(root / "s" / "x" / "a.tif", 5, root, "") == root / "s" / "ARC"


@pytest.mark.parametrize("args", [
    ["--delete-source"],
    ["--no-delete-source", "--delete-source"],      # the last one is what the backend binds
    ["--delete-s"], ["--Delete-Source"],            # the backend refuses these: so is the journal
    ["-DeleteSource"], ["-DeleteS"],                # v3.0.0's form: refused
])
def test_unattended_refusal_reads_what_the_backend_binds(tmp_path, calls, args):
    """Round 28: the refusal looked for one exact spelling of the switch, and an edited
    preset got past it. v3.1: what a step deletes is what its backend binds, and a line the
    backend would refuse is refused whole. Mode 9, so only the switch can refuse it."""
    entry = _compress_entry(tmp_path, mode=9)
    entry["commands"][0] += args
    assert ct._run_journal(_preset_cfg(), entry, "Preset: delete", unattended=True) == 1
    assert calls == []


def test_unattended_refuses_mode_8_without_the_switch(tmp_path, calls):
    entry = _compress_entry(tmp_path, mode=8, delete_source=False)
    assert ct._run_journal(_preset_cfg(), entry, "Preset: m8", unattended=True) == 1
    entry = _compress_entry(tmp_path, mode=9)
    entry["commands"][0] += ["--mode=8"]            # given again, last, in the other form
    assert ct._run_journal(_preset_cfg(), entry, "Preset: m8 last", unattended=True) == 1
    assert calls == []
    entry = _compress_entry(tmp_path, mode=9, delete_source=False)
    assert ct._run_journal(_preset_cfg(), entry, "Preset: m9", unattended=True) == 0
    entry = _compress_entry(tmp_path, mode=9)
    entry["commands"][0] += ["--delete-source", "--no-delete-source"]
    assert ct._run_journal(_preset_cfg(), entry, "Preset: off", unattended=True) == 0


def test_diagnose_status_ignores_the_word_padded_in_a_path():
    detail = r"magick identify failed: unable to open G:\padded_scans\x.tif"
    assert ct._diagnose_status(False, detail) == "error"
    assert ct._diagnose_status(False, "padded 8-bit (round-trip RMSE=0)") == "padded"
    assert ct._diagnose_status(False, "8-bit (not 16-bit)") == "other"


requires_cli = pytest.mark.skipif(shutil.which("magick") is None or shutil.which("exiftool") is None,
                                  reason="ImageMagick + exiftool required")


@requires_cli
def test_diagnose_preset_convert_padded_string_false_never_converts(home):
    t = _tree(home)
    _padded(t["padded"])
    before = t["padded"].read_bytes()
    entry = _diag_entry({**_settings(home), "convert_padded": "false"})
    assert ct._run_journal(_diag_cfg(), entry, "Preset: padded", unattended=True) == 0
    assert t["padded"].read_bytes() == before
    assert not any(home.rglob("OLD_PADDED"))


@requires_cli
def test_diagnose_preset_failed_conversion_exits_1_and_names_the_file(home, monkeypatch):
    t = _tree(home)
    _padded(t["padded"])
    before = t["padded"].read_bytes()

    def failing(tiff_path, staging):
        return ct.PaddedResult(tiff_path.name, tiff_path.parent, "integrity_error",
                               tmp8=staging / "nothing.tif")
    monkeypatch.setattr(ct, "_process_single_padded", failing)
    entry = _diag_entry({**_settings(home), "convert_padded": True})
    assert ct._run_journal(_diag_cfg(), entry, "Preset: padded", unattended=True) == 1
    assert t["padded"].read_bytes() == before
    report = sorted((home / "Logs" / "convert_tiff").glob("diagnose_*.log"))[-1]
    text = report.read_text(encoding="utf-8")
    assert "Conversion FAILED" in text and str(t["padded"]) in text, text


@requires_cli
def test_diagnose_preset_with_an_unusable_temp_dir_does_not_crash(home, monkeypatch):
    t = _tree(home)
    _padded(t["padded"])
    blocker = home / "not_a_dir"
    blocker.write_text("x")
    entry = _diag_entry({**_settings(home), "convert_padded": True,
                         "temp_dir": str(blocker / "tmp")})
    assert ct._run_journal(_diag_cfg(), entry, "Preset: padded", unattended=True) == 0


@pytest.mark.skipif(not ct.RICH_AVAILABLE, reason="the Rich screen")
def test_rich_prints_a_folder_name_with_markup_as_it_is(tmp_path, monkeypatch):
    """v3.1 phase 6 (W-O7): a folder named like Rich markup -- [bold] vanished from the
    summary, [/b] raised MarkupError right before the run. Every user text is escaped."""
    import io
    from rich.console import Console
    out = io.StringIO()
    monkeypatch.setattr(ct, "console", Console(file=out, force_terminal=False, width=300))
    monkeypatch.setattr(ct.Prompt, "ask", staticmethod(lambda *a, **k: "q"))
    name = "伊豆沼 [bold]x[/bold] [/b] 50%"
    workflow = {"origin": "free_compress", "dest": "zip", "mode": 1,
                "input_dir": "E:\\" + name, "staging": str(tmp_path / "[red]stg"),
                "exclude_folders": "[/i]RAW", "workers": 2}
    # v3.3: the review screen replaced step_confirm's Summary
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)
    assert ct._review_screen(cfg, workflow, Path("E:\\" + name), [["Folder:", "E:\\" + name]],
                             lambda dry: [], lambda: None, lambda: None,
                             # answers the user gave: an unedited row shows its default
                             {"staging", "exclude_folders", "workers"}) == "q"
    text = out.getvalue()
    assert name in text and "[red]stg" in text and "[/i]RAW" in text, text


def test_the_worker_fallback_is_the_configs(monkeypatch):
    """v3.1 phase 6 (W-O18): a worker count that is no number falls back to the config's
    default_workers, never to a second literal."""
    monkeypatch.setattr(ct.ToolConfig, "default_workers", 5)
    assert ct.clamp_workers("x") == 5 and ct.clamp_workers(None, 3) == 3 and ct.clamp_workers(2) == 2


def test_autofind_never_takes_a_backup_folder_for_a_session(tmp_path):
    """v3.1 phase 6 (W-O1): the wizard checked only the folder's own name; a session inside
    OLD_TIFFs came back as a session to process. copy_exif's AutoFind matches every level
    below the root; so does the wizard's now."""
    root = tmp_path / "190815_伊豆沼 [FINAL] 50%"
    for rel in ("S5pro 01", "S5pro 01/OLD_TIFFs/S5pro bak", "OLD_TIFFs/S5pro 02", "x/ZIP/S5pro 03"):
        d = root / rel
        d.mkdir(parents=True)
        (d / "a.tif").write_bytes(b"TIFF")
    found = ct.find_folders_by_pattern(root, ["S5pro"])
    assert sorted(p.relative_to(root).as_posix() for p in found) == ["S5pro 01"], found
    # pointing AT a folder named like a tool output still works: only levels below count
    inside = ct.find_folders_by_pattern(root / "OLD_TIFFs", ["S5pro"])
    assert sorted(p.name for p in inside) == ["S5pro 02"]


@requires_cli
def test_a_temp_folder_with_brackets_works(tmp_path):
    """v3.1 phase 6 (W-O2, F1 of phase 2): with '[ ]' in the temp folder every Diagnose and
    padded file failed -- the OUTPUT specs went through the bracket-free alias, which needs
    the file to exist, and fell back to an escape magick wrote somewhere else. Since v3.1.1
    the check writes no file (and has no temp folder); the conversion still stages there."""
    from test_regression_classes import make_multipage_tiff
    src = make_multipage_tiff(tmp_path / "padded.tif", [None], padded=True)
    real, _rmse, verdict = ct._is_real_16bit(src)[:3]
    assert real is False and verdict.startswith("padded 8-bit"), (real, verdict)   # not "ERROR: ..."
    staging = tmp_path / "staging [y]"
    staging.mkdir()
    res = ct._process_single_padded(src, staging)
    assert res.status == "ok", res



def test_the_wizard_keeps_a_mapped_drive_letter(tmp_path, monkeypatch):
    r"""v3.1 phase 6 (W-O12): the folder answer went into the config through resolve(), which
    turns a SUBST or mapped drive (G:\...) into its real path (\\server\share\...); the next
    question offered a path the user never typed, and a preset saved from it did not run
    where G: was mapped. The folder is kept absolute, as typed."""
    folder = tmp_path / "伊豆沼 [x] 50%"
    folder.mkdir()
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr("builtins.input", lambda *a, **k: str(folder))
    monkeypatch.setattr(ct.Path, "resolve", lambda self, strict=False: Path(r"\\server\share\elsewhere"))
    cfg = SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)
    assert ct.step_folder(cfg) == folder
    assert cfg.config.last_input_dir == str(folder)



def test_autofind_has_one_order(tmp_path):
    """v3.1 phase 6 (W-O13): the first run listed the sessions by folder name, a preset re-ran
    AutoFind and sorted by full path: the -InputDir order changed between the two. One order:
    the folder name, then the path."""
    root = tmp_path / "伊豆沼 [x]"
    for rel in ("b/S5pro 01", "a/S5pro 02", "c/s5PRO 01"):
        (root / rel).mkdir(parents=True)
        (root / rel / "x.tif").write_bytes(b"TIFF")
    got = [p.relative_to(root).as_posix() for p in ct.find_folders_by_pattern(root, ["S5pro"])]
    assert got == ["b/S5pro 01", "c/s5PRO 01", "a/S5pro 02"], got


def test_one_yes_no_reader_for_both_screens(monkeypatch):
    """v3.1 phase 6 (T2, W-O24): six readers disagreed -- "yes" typed out counted as NO in 22
    plain-screen questions, the Portuguese "s"/"sim" as NO nearly everywhere. One reader now,
    the same words on both screens; Enter is the question's default, and anything else is
    asked again (None here; review of v3.1, V2: the plain screen took the default for it)."""
    for a in ("y", "Yes", " S ", "sim"):
        assert ct._yes(a, False) is True, a
    for a in ("n", "NO", "nao", "não"):
        assert ct._yes(a, True) is False, a
    for a in ("", "  ", None):
        assert ct._yes(a, False) is False and ct._yes(a, True) is True, a
    for a in ("maybe", "1", "nope", "não!"):
        assert ct._yes(a, False) is None and ct._yes(a, True) is None, a
    if ct.RICH_AVAILABLE:
        import io
        from rich.console import Console
        answers = iter(["talvez", "sim"])          # an unknown word is asked again, as in Rich
        console = Console(file=io.StringIO(), force_terminal=False)
        monkeypatch.setattr(console, "input", lambda *a, **k: next(answers))
        assert ct.Confirm.ask("Proceed?", console=console) is True
        answers = iter(["não"])
        assert ct.Confirm.ask("Proceed?", console=console, default=True) is False
        answers = iter(["SIM"])                                  # sweep Q3: without case
        assert ct.Confirm.ask("Proceed?", console=console) is True


def test_every_yes_no_answer_goes_through_the_one_reader():
    """v3.1 phase 6 (T2 finished): T2 replaced 25 hand-made readers and missed eight on the
    plain screen -- the mode 8 and Delete OLD_TIFFs confirmations among them, where "sim" and
    "yes" still cancelled. A yes/no word compared by hand anywhere in the wizard is a reader
    that disagrees with _yes. (_parse_setting_text reads a bool SETTING, not a question.)"""
    import ast
    words = {"y", "n", "yes", "no", "s", "sim", "nao", "não"}
    words |= {w.upper() for w in words} - {"S"}       # "S" is the presets menu's Save letter
    tree = ast.parse(Path(ct.__file__).read_text(encoding="utf-8"))
    found = []
    for fn in ast.walk(tree):
        if not isinstance(fn, ast.FunctionDef) or fn.name == "_parse_setting_text":
            continue
        for node in ast.walk(fn):
            consts = []
            if isinstance(node, ast.Compare):
                for side in [node.left, *node.comparators]:
                    if isinstance(side, ast.Constant):
                        consts.append(side.value)
                    elif isinstance(side, (ast.Tuple, ast.List, ast.Set)):
                        consts += [e.value for e in side.elts if isinstance(e, ast.Constant)]
            elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
                  and node.func.attr in ("startswith", "endswith")):
                consts += [a.value for a in node.args if isinstance(a, ast.Constant)]
            if any(isinstance(c, str) and c.strip() in words for c in consts):
                found.append(f"{fn.name} L{node.lineno}")
    assert found == [], f"a yes/no answer read by hand, not by _yes: {sorted(set(found))}"


@pytest.mark.parametrize("rich", [False, True], ids=["plain", "rich"])
def test_diagnose_temp_folder_is_one_question(tmp_path, monkeypatch, rich):
    """v3.1 phase 6 (F3/F4 of phase 2): the Rich screen asked yes/no then the path, the plain
    one the path under a question that read like yes/no -- "y" made a folder named y in the
    current folder. One question on both screens now; yes/no words are read as such, and a
    relative path is made absolute."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", rich and ct.RICH_AVAILABLE)
    monkeypatch.chdir(tmp_path)

    def ask(*answers):
        it = iter(answers)
        monkeypatch.setattr("builtins.input", lambda *a, **k: next(it))
        return ct._ask_temp_dir()

    assert ask("") is None and ask("n") is None and ask("não") is None
    assert ask("N") is None and ask("Não") is None              # sweep Q4: without case
    assert not any((tmp_path / n).exists() for n in ("n", "não", "N", "Não"))
    assert ask("y", "tmp [x] 伊豆沼") == tmp_path / "tmp [x] 伊豆沼"
    assert ask("sim", "") is None
    assert not (tmp_path / "y").exists() and not (tmp_path / "sim").exists()
    got = ask("rel 50%")
    assert got == tmp_path / "rel 50%" and got.is_absolute() and got.is_dir()



@pytest.mark.parametrize("rich", [False, True], ids=["plain", "rich"])
@pytest.mark.parametrize("workers, staging, want_workers, want_staging", [
    ("", "", 6, r"D:\stg [x]"),          # Enter keeps the shown values
    ("abc", "-", 6, ""),                  # no number: the shown one; '-' turns staging off
    ("0", r"E:\new 伊豆沼", 1, r"E:\new 伊豆沼"),
    ("999", "none", ct.MAX_WORKERS, ""),
])
def test_basic_params_read_the_same_on_both_screens(monkeypatch, rich, workers, staging,
                                                    want_workers, want_staging):
    """v3.1 phase 6 (T4): the Rich screen kept a remembered staging folder on Enter with no way
    to turn it off, the plain one forgot it; a Workers answer that is no number gave the
    config's default on one screen and the last value on the other; 0 was 'invalid' on one
    and 1 on the other. One reading now, on both screens."""
    if rich and not ct.RICH_AVAILABLE:
        pytest.skip("the Rich screen")
    monkeypatch.setattr(ct, "RICH_AVAILABLE", rich)
    monkeypatch.setattr(ct, "step_advanced_options", lambda cfg, wf: True)
    cfg = SimpleNamespace(config=ct.ToolConfig(last_workers=6, last_staging=r"D:\stg [x]"),
                          save_config=lambda: None)
    # workers, staging, then every other question answered with Enter
    answers = iter([workers, staging] + [""] * 10)
    if rich:
        monkeypatch.setattr(ct.Prompt, "ask", classmethod(
            lambda cls, *a, **k: (lambda v: v if v else str(k.get("default", "")))(next(answers))))
        monkeypatch.setattr(ct.Confirm, "ask", classmethod(lambda cls, *a, **k: k.get("default", False)))
    else:
        monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
    wf = {"origin": "free_compress", "dest": "zip"}
    assert ct.step_basic_params(cfg, wf) is True
    assert (wf["workers"], wf["staging"]) == (want_workers, want_staging), wf



@requires_cli
def test_the_padded_markers_go_back_before_the_pixel_gate(tmp_path, monkeypatch):
    """v3.1 phase 6 (W-O11, the owner's choice): the page markers were written onto the 8-bit
    file AFTER the last pixel gate, and nothing read the file again. They go back first now,
    so the gate sees the bytes that land. W-O10: the page count they need scales the timeout.
    Since audit round 39 they are written with the metadata, by tw.finish_written_tiff."""
    from test_regression_classes import make_multipage_tiff
    (tmp_path / "plain").mkdir()                # built under a plain name, then moved (AGENTS.md)
    make_multipage_tiff(tmp_path / "plain" / "p.tif", [0, 1], padded=True)
    folder = tmp_path / "伊豆沼 [FINAL] 50% x"     # review of v3.1: the test ran in an ASCII folder
    (tmp_path / "plain").rename(folder)
    src = folder / "p.tif"
    staging = tmp_path / "staging [x] 一時"
    staging.mkdir()
    order = []
    real_finish, real_pixels = ct.tw.finish_written_tiff, ct._padded_pixels_status
    real_markers = ct.tw.subfile_marker_args
    timeouts = []

    def markers(src, types, timeout=30):
        timeouts.append(timeout)
        return real_markers(src, types, timeout)

    def finish(dst, tag_source, marks, *a, **k):
        order.append("markers" if marks else "no markers")
        return real_finish(dst, tag_source, marks, *a, **k)
    monkeypatch.setattr(ct.tw, "subfile_marker_args", markers)
    monkeypatch.setattr(ct.tw, "finish_written_tiff", finish)
    monkeypatch.setattr(ct, "_padded_pixels_status",
                        lambda a, b: order.append("pixels") or real_pixels(a, b))
    monkeypatch.setattr(ct, "_TIMEOUT_LOAD", 3)
    res = ct._process_single_padded(src, staging)
    assert res.status == "ok", res
    assert order == ["markers", "pixels"], order
    assert timeouts and all(t > 30 for t in timeouts), timeouts
