#!/usr/bin/env python3
"""Real-photo battery: the backends end to end on the owner's real photos.

The pytest suite is synthetic; multi-page layouts, ICC profiles, non-ASCII and
'%' names, metadata round-trips and the destructive in-place paths only show up
on real files. This battery runs every backend as a SUBPROCESS with stdin closed
(exactly like an unattended run), on COPIES of real photos, and checks the files
on disk afterwards.

    python tools/real_photo_battery.py --fixtures <folder>
    (or set TW_FIXTURES=<folder> and omit the flag)

Options: --scratch <dir>, --keep, --lanes parallel,sequential.

Every check runs once per lane: "parallel" (the backends' default) and "sequential"
(compress: --force-sequential; copy_exif and generate_thumbnails: --workers 1) -- what the
two PowerShell shells were until v2.9.1.

The backends are run with v3.1's command line (--mode 9 --no-safe-mode). The scripts of an
older release (tiff-workflow-exe's battery runs a package's own scripts) are refused at the
start: run the battery of their release (TIFFWORKFLOW_REPO=<a checkout of that tag>).

Fixtures (never modified -- everything is copied to a scratch folder first):
    <fixtures>/TIFF16/*.tif    >= 2 single-image 16-bit RGB TIFFs with ICC + EXIF
                               (the first two sorted by name are used)
    <fixtures>/raw_scan/*.tif  a 3-page film scan [image, reduced preview, IR MASK]
    <fixtures>/tiff_scan/*.tif a 2-page scan [image, reduced preview]
    <fixtures>/fuji_s3s5/<session>/   Fuji S3/S5 sessions: TIF + JPG and/or RAF
    <fixtures>/TIFF_tagless/S5Pro/    S5 Pro TIFFs without a single tag + their JPGs
    <fixtures>/TIFF_scans_varied/     the uncompressed scans C17 names (C17_SCANS) and the three
                                      C21 makes padded (C21_SCAN, C21_PLAIN)

A missing optional folder (raw_scan, tiff_scan, fuji_s3s5, TIFF_tagless, TIFF_scans_varied) skips its section
and the report says so. On the owner's machine the fixtures live in E:\\TESTE.
TW_SECOND_VOLUME=<a folder on another volume than the scratch> adds C18's landing from a
staging folder there (skipped, and said, without it) and is C15's staging folder (else TEMP);
both check lines say when it is on the scratch's drive. On the owner's machine (round 45):
scratch and TEMP on E:, TW_SECOND_VOLUME on C: -- real TIFF16 copies, about 0.3 GB at a time.

The scratch folder (default <fixtures drive>\\tw_battery_<YYMMDD_HHMMSS>) is
deleted at the end unless --keep, or a check failed -- then it is kept and its
path printed. Every backend run is logged under <scratch>\\_logs\\<lane>__<tag>.log.
The report is written to AI_tools/<YYMMDD>_battery_report.md and printed; a run of one lane
adds it to the report's name and the default scratch's (_parallel, _sequential), so the two
lanes can run as two processes started together, each with its own report.
Exit code 0 when every check passed, 1 otherwise. Needs magick and exiftool.
"""
import argparse
import builtins
import hashlib
import importlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from contextlib import redirect_stdout
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

REPO = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO))
# The settings overlay (.tiff_workflow_settings.json) OFF, for this process and every backend
# it starts: the checks expect the scripts' own defaults (ZIP/, _EXPORT, ...), and the owner's
# file must never change what the battery measures. Set before convert_tiff is imported, which
# applies its own section on import.
os.environ["TIFFWORKFLOW_SETTINGS"] = ""
# compress --recompress-zip's memory of the files it did not shrink OFF too: the battery's
# copies must never land in the owner's real memory file (C16 measures with it off).
os.environ["TIFFWORKFLOW_NO_GAIN"] = ""
from tiff_workflow import wizard as convert_tiff  # noqa: E402  (the repo root must be on sys.path first)
from tiff_workflow import common as tw  # noqa: E402  (the comparator of audit round 36)

try:  # folder names with Japanese characters must not kill the console print
    if isinstance(sys.stdout, io.TextIOWrapper):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

results = []          # (section, name, ok, detail)
skips = []            # text lines for the report
SCRATCH = None
LANE_DIR = None
LOGS = None
CURRENT_LANE = None
_section = ""


def section(name):
    global _section
    _section = name
    print(f"\n== {name}", flush=True)


def check(name, ok, detail=""):
    results.append((_section, name, bool(ok), str(detail)))
    print(("PASS " if ok else "FAIL ") + name + (f" - {detail}" if detail else ""),
          flush=True)


# What starts a backend: this Python, with the entry point convert_tiff.py and the backend's
# subcommand. tiff-workflow-exe's battery puts the built program here.
RUNNER = [sys.executable]
_SUBCOMMANDS = {"compress_tiff_zip.py": "compress", "copy_exif_to_tiff.py": "copy-exif",
                "generate_thumbnails.py": "thumbnails"}


def backend_cmd(script, args):
    """The command line of one backend run in the current lane."""
    args = [str(a) for a in args]
    if CURRENT_LANE == "sequential":
        if script == "compress_tiff_zip.py":
            if "--force-sequential" not in args and "--force-parallel" not in args:
                args.append("--force-sequential")
        elif "--workers" not in args:
            args += ["--workers", "1"]
    return RUNNER + [str(REPO / "convert_tiff.py"), _SUBCOMMANDS[script]] + args


def run(tag, script, args, timeout=1800):
    """One backend run as an unattended subprocess (stdin closed)."""
    cmd = backend_cmd(script, args)
    t = time.time()
    rc = None
    try:
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, encoding="utf-8", errors="replace",
                           timeout=timeout, cwd=str(LANE_DIR))
        rc, out = r.returncode, (r.stdout or "") + (r.stderr or "")
    except subprocess.TimeoutExpired as e:
        def _part(v):
            if v is None:
                return ""
            return v if isinstance(v, str) else v.decode("utf-8", "replace")
        out = _part(e.stdout) + _part(e.stderr) + f"\n[TIMEOUT after {timeout}s]"
    (LOGS / f"{CURRENT_LANE}__{tag}.log").write_text(
        f"$ {' '.join(cmd)}\nrc={rc} ({time.time() - t:.0f}s)\n\n{out}",
        encoding="utf-8")
    print(f"   [{tag}] rc={rc} {time.time() - t:.0f}s", flush=True)
    bad = [m for m in ("Traceback (most recent call last)", "FATAL (unhandled error)")
           if m in out]
    check(f"{tag}: no traceback or unhandled error", not bad,
          f"found {bad}" if bad else "")
    return rc, out


# -- helpers ----------------------------------------------------------------

def md5(p):
    h = hashlib.md5()
    with open(p, "rb") as f:
        for c in iter(lambda: f.read(1 << 20), b""):
            h.update(c)
    return h.hexdigest()


def cp(src, dst):
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    shutil.copy2(src, dst)
    return dst


def _exe(args, timeout=600):
    return subprocess.run([str(a) for a in args], capture_output=True, timeout=timeout)


def small(src, dst):
    """Fast working copy: page 0, 1024x1024, uncompressed, with src's EXIF + ICC."""
    dst = Path(dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = _exe(["magick", f"{src}[0]", "-crop", "1024x1024+0+0", "+repage",
              "-compress", "none", dst])
    if r.returncode != 0:
        raise RuntimeError(f"magick small({src}) failed: {r.stderr[:200]!r}")
    r = _exe(["exiftool", "-q", "-q", "-overwrite_original",
              "-tagsfromfile", str(src), "-all:all", dst])
    if r.returncode != 0:
        raise RuntimeError(f"exiftool small({src}) failed: {r.stderr[:200]!r}")
    return dst


def _all_uncompressed(p):
    r = _exe(["exiftool", "-a", "-s", "-s", "-s", "-n", "-Compression", p])
    vals = [ln.strip() for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()]
    return bool(vals) and all(v == "1" for v in vals)


def uncompressed(src, dst):
    """Full-size working copy (every page), uncompressed, with src's EXIF + ICC.

    An already-uncompressed fixture is copied byte for byte: an ImageMagick rewrite
    turns every SubfileType into 2 (page), and the scanner layout [0 image,
    1 preview, 4 IR mask] is exactly what C6-C8 exist to exercise (round 22 review)."""
    dst = Path(dst)
    if _all_uncompressed(src):
        return cp(src, dst)
    dst.parent.mkdir(parents=True, exist_ok=True)
    r = _exe(["magick", str(src), "-compress", "none", dst])
    if r.returncode != 0:
        raise RuntimeError(f"magick uncompressed({src}) failed: {r.stderr[:200]!r}")
    r = _exe(["exiftool", "-q", "-q", "-overwrite_original",
              "-tagsfromfile", str(src), "-all:all", dst])
    if r.returncode != 0:
        raise RuntimeError(f"exiftool uncompressed({src}) failed: {r.stderr[:200]!r}")
    return dst


def pixels_equal(a, b, page=0):
    """AE of one page pair; True only for exit 0/1 and an AE of exactly 0."""
    try:
        r = subprocess.run(["magick", "compare", "-metric", "AE",
                            f"{a}[{page}]", f"{b}[{page}]", "null:"],
                           capture_output=True, timeout=600)
    except subprocess.TimeoutExpired:
        return False
    if r.returncode not in (0, 1):
        return False
    text = (r.stderr or r.stdout or b"").decode("utf-8", "replace").strip()
    try:
        return float(text.split()[0]) == 0.0
    except (ValueError, IndexError):
        return False


def meta(p):
    """The tags the compress path must preserve, plus the ICC profile's md5."""
    r = _exe(["exiftool", "-j", "-n", "-G0", "-EXIF:Make", "-EXIF:Model",
              "-EXIF:DateTimeOriginal", "-EXIF:ExposureTime", "-EXIF:FNumber",
              "-EXIF:ISO", "-XMP:CreatorTool", "-ICC_Profile:ProfileDescription", p])
    try:
        d = json.loads(r.stdout.decode("utf-8", "replace"))[0]
        d.pop("SourceFile", None)
    except (ValueError, IndexError, KeyError):
        # The nonce keeps two failed reads from comparing equal (a false PASS).
        d = {"meta_error": r.stdout[:200].decode("utf-8", "replace"),
             "nonce": os.urandom(8).hex()}
    d["ICC_md5"] = hashlib.md5(_exe(["exiftool", "-b", "-ICC_Profile", p]).stdout).hexdigest()
    return d


def compression(p):
    return _exe(["exiftool", "-s", "-s", "-s", "-IFD0:Compression", p]).stdout.decode(
        "utf-8", "replace").strip()


def pages(p):
    r = _exe(["magick", "identify", "-format", "%p\n", p])
    return len([ln for ln in r.stdout.decode("utf-8", "replace").splitlines() if ln.strip()])


def subfiletype_by_ifd(p):
    """{IFD index: value} for the pages that CARRY the tag -- exiftool prints no
    line at all when a page has no SubfileType (the main image usually has none)."""
    r = _exe(["exiftool", "-a", "-G1", "-s", "-s", "-n", "-SubfileType", p])
    by_ifd = {}
    for ln in r.stdout.decode("utf-8", "replace").splitlines():
        m = re.match(r"\[IFD(\d+)\]\s+SubfileType:?\s+(\d+)\s*$", ln.strip())
        if m:
            by_ifd[int(m.group(1))] = int(m.group(2))
    return by_ifd


def exif_tag(path, tag):
    """One tag via a UTF-8 argfile on stdin (`-@ -`) so non-ASCII and '%' paths stay
    intact, whatever code page the command line or %TEMP% is in (audit round 27)."""
    data = ("\n".join(["-charset", "filename=utf8", "-s", "-s", "-s", tag,
                       str(path)]) + "\n").encode("utf-8")
    r = subprocess.run(["exiftool", "-@", "-"], input=data, capture_output=True, timeout=120)
    return r.stdout.decode("utf-8", "replace").strip()


def tw_history_count(p):
    """How many xmpMM:History entries of `p` were written by tiff-workflow. The agent is
    `tiff-workflow <version> (<url>)`: one `tiff-workflow ` (with the space) per entry.
    Counted, not assumed to be 0 or 1: a real photo may already carry entries (Capture
    One, an earlier toolkit run), and those must be kept, never doubled."""
    return exif_tag(p, "-XMP-xmpMM:HistorySoftwareAgent").count("tiff-workflow ")


def find_pair(tif):
    r"""Find-JpegPair's search order: JPEG exact -> JPEG variant (_1.._99 stripped)
    -> RAF exact -> RAF variant -> JPEG heuristic (_\d{3,4} stripped)."""
    base = tif.stem
    variant = re.sub(r"_\d{1,2}$", "", base)
    heur = re.sub(r"_\d{3,4}$", "", base)
    search_dirs = [d for d in (
        tif.parent, tif.parent / "JPEG", tif.parent / "JPG",
        tif.parent.parent, tif.parent.parent / "JPEG", tif.parent.parent / "JPG")
        if d.is_dir()]
    steps = [(base, "JPEG")]
    if variant and variant != base:
        steps.append((variant, "JPEG"))
    steps.append((base, "RAF"))
    if variant and variant != base:
        steps.append((variant, "RAF"))
    if heur and heur != base:
        steps.append((heur, "JPEG"))
    for b, kind in steps:
        for d in search_dirs:
            if kind == "JPEG":
                for ext in (".jpg", ".jpeg"):
                    p = d / (b + ext)
                    if p.is_file():
                        return p
            else:
                for f in d.iterdir():
                    if (f.is_file() and f.stem.lower() == b.lower()
                            and f.suffix.lower() == ".raf"):
                        return f
    return None


def _make_long_path(base, target=240):
    """Nest folders under base until str(<deepest>/p.tif) is exactly target chars."""
    base.mkdir(parents=True, exist_ok=True)
    dirstring_len = target - len(str(base)) - len("p.tif") - 2
    assert dirstring_len > 41, f"scratch path too long for a {target}-char fixture"
    n_full, rem = divmod(dirstring_len, 41)
    parts = ["d" * 40] * n_full
    if rem == 0:
        parts[-1] = "d" * 41
    else:
        parts.append("d" * rem)
    p = base
    for name in parts:
        p = p / name
    p.mkdir(parents=True, exist_ok=True)
    f = p / "p.tif"
    assert len(str(f)) == target, f"built path has {len(str(f))} chars, not {target}"
    return p


def _wizard(fn, folder, tag):
    """Call a wizard function in-process with the prompts answered, log its output."""
    cfg = SimpleNamespace(config=convert_tiff.ToolConfig())
    prompts = []

    def fake_input(prompt=""):
        prompts.append(prompt)
        if "[y/N]" in prompt or "[Y/n]" in prompt or "Delete" in prompt:
            return "y"
        return datetime.now().strftime("%H:%M")

    old = (convert_tiff.step_folder, convert_tiff.RICH_AVAILABLE, builtins.input)
    buf = io.StringIO()
    try:
        convert_tiff.step_folder = lambda cfg, *a, **k: folder
        convert_tiff.RICH_AVAILABLE = False
        builtins.input = fake_input
        with redirect_stdout(buf):
            result = fn(cfg)
    finally:
        (convert_tiff.step_folder, convert_tiff.RICH_AVAILABLE,
         builtins.input) = old
    (LOGS / f"{CURRENT_LANE}__{tag}.log").write_text(
        buf.getvalue() + "\nPROMPTS:\n" + "\n".join(prompts) + "\n", encoding="utf-8")
    return result


# -- checks -----------------------------------------------------------------

def c1(A1, A2):
    section(f"C1: mode 0 in place, full size [{CURRENT_LANE}]")
    m0 = LANE_DIR / "m0"
    files = [uncompressed(A1, m0 / A1.name), uncompressed(A2, m0 / A2.name)]
    before = {f.name: md5(f) for f in files}
    before_meta = {f.name: meta(f) for f in files}
    before_hist = {f.name: tw_history_count(f) for f in files}

    rc, _ = run("c1_run1", "compress_tiff_zip.py",
                ["--mode", "0", "--input-dir", str(m0), "--workers", "2"])
    check("C1: first run rc == 0", rc == 0, f"rc={rc}")
    for f in files:
        comp = compression(f)
        check(f"C1: {f.name}: Deflate in place", comp in ("Deflate", "Adobe Deflate"), comp)
        n_hist = tw_history_count(f)
        check(f"C1: {f.name}: History: one tiff-workflow entry added",
              n_hist == before_hist[f.name] + 1, f"{before_hist[f.name]} -> {n_hist}")
        old = m0 / "OLD_TIFFs" / f.name
        check(f"C1: {f.name}: OLD_TIFFs backup exists", old.is_file())
        if old.is_file():
            check(f"C1: {f.name}: backup md5 == pre-run md5", md5(old) == before[f.name])
            check(f"C1: {f.name}: backup pixels == compressed pixels", pixels_equal(old, f))
        after_meta = meta(f)
        check(f"C1: {f.name}: metadata unchanged", after_meta == before_meta[f.name],
              "" if after_meta == before_meta[f.name]
              else repr((before_meta[f.name], after_meta))[:300])
        if old.is_file():
            diff = tw.tiff_metadata_diff(str(old), str(f))
            check(f"C1: {f.name}: tiff_metadata_diff(backup, output) is empty (R2)", diff == [],
                  "; ".join(diff)[:300])

    old_list1 = sorted(p.name for p in (m0 / "OLD_TIFFs").glob("*"))
    md5_1 = {f.name: md5(f) for f in files}
    rc, _ = run("c1_run2", "compress_tiff_zip.py",
                ["--mode", "0", "--input-dir", str(m0), "--workers", "2"])
    check("C1: second run rc == 0", rc == 0, f"rc={rc}")
    check("C1: second run: output md5 unchanged",
          {f.name: md5(f) for f in files} == md5_1)
    check("C1: second run: History unchanged",
          all(tw_history_count(f) == before_hist[f.name] + 1 for f in files))
    check("C1: second run: OLD_TIFFs list unchanged",
          sorted(p.name for p in (m0 / "OLD_TIFFs").glob("*")) == old_list1)


def c2(A1, A2):
    section(f"C2: mode 1 subfolder [{CURRENT_LANE}]")
    m1 = LANE_DIR / "m1"
    files = [small(A1, m1 / A1.name), small(A2, m1 / A2.name)]
    src_md5 = {f.name: md5(f) for f in files}
    src_meta = {f.name: meta(f) for f in files}
    src_hist = {f.name: tw_history_count(f) for f in files}

    rc, _ = run("c2_run1", "compress_tiff_zip.py",
                ["--mode", "1", "--input-dir", str(m1), "--workers", "2"])
    check("C2: first run rc == 0", rc == 0, f"rc={rc}")
    for f in files:
        out = m1 / "ZIP" / f.name
        check(f"C2: {f.name}: ZIP output exists", out.is_file())
        if out.is_file():
            n_hist = tw_history_count(out)
            check(f"C2: {f.name}: History: one tiff-workflow entry added",
                  n_hist == src_hist[f.name] + 1, f"{src_hist[f.name]} -> {n_hist}")
            comp = compression(out)
            check(f"C2: {f.name}: output is Deflate", comp in ("Deflate", "Adobe Deflate"), comp)
            check(f"C2: {f.name}: pixels equal", pixels_equal(f, out))
            out_meta = meta(out)
            check(f"C2: {f.name}: metadata equal", out_meta == src_meta[f.name],
                  "" if out_meta == src_meta[f.name] else repr((src_meta[f.name], out_meta))[:300])
        check(f"C2: {f.name}: source md5 unchanged", md5(f) == src_md5[f.name])

    def _out_state():
        return {f.name: (md5(m1 / "ZIP" / f.name), (m1 / "ZIP" / f.name).stat().st_mtime_ns)
                for f in files if (m1 / "ZIP" / f.name).is_file()}

    state = _out_state()
    rc, _ = run("c2_run2", "compress_tiff_zip.py",
                ["--mode", "1", "--input-dir", str(m1), "--workers", "2"])
    check("C2: second run rc == 0", rc == 0, f"rc={rc}")
    check("C2: second run: outputs md5/mtime unchanged", _out_state() == state)


def c3(A1, A2):
    section(f"C3: mode 2 flat name collision [{CURRENT_LANE}]")
    m2 = LANE_DIR / "m2"
    a = small(A1, m2 / "in" / "a" / "x.tif")
    b = small(A2, m2 / "in" / "b" / "x.tif")
    rc, _ = run("c3", "compress_tiff_zip.py",
                ["--mode", "2", "--input-dir", str(m2 / "in"),
                 "--output-dir", str(m2 / "out"), "--workers", "2"])
    check("C3: rc == 0", rc == 0, f"rc={rc}")
    out = m2 / "out"
    names = sorted(p.name for p in out.iterdir() if p.is_file()) if out.is_dir() else []
    check("C3: out holds exactly x.tif and x_v2.tif", names == ["x.tif", "x_v2.tif"], str(names))
    o1, o2 = out / "x.tif", out / "x_v2.tif"
    if o1.is_file() and o2.is_file():
        srcs = {"a": a, "b": b}
        mapping = {o.name: sorted(k for k, s in srcs.items() if pixels_equal(s, o))
                   for o in (o1, o2)}
        ok = (len(mapping["x.tif"]) == 1 and len(mapping["x_v2.tif"]) == 1
              and mapping["x.tif"] != mapping["x_v2.tif"])
        check("C3: each output matches one source, outputs map to different sources",
              ok, str(mapping))


def c4(A1, A2):
    section(f"C4: mode 8 with delete [{CURRENT_LANE}]")
    m8 = LANE_DIR / "m8"
    ref8 = LANE_DIR / "ref8"
    pairs = []
    for src in (A1, A2):
        ref = small(src, ref8 / src.name)
        pairs.append((ref, cp(ref, m8 / src.name)))
    rc, _ = run("c4", "compress_tiff_zip.py",
                ["--mode", "8", "--input-dir", str(m8), "--delete-source",
                 "--staging-dir", str(LANE_DIR / "stage8"), "--workers", "2"])
    check("C4: rc == 0", rc == 0, f"rc={rc}")
    for ref, f in pairs:
        comp = compression(f)
        check(f"C4: {f.name}: Deflate in place", comp in ("Deflate", "Adobe Deflate"), comp)
        check(f"C4: {f.name}: no OLD_TIFFs", not (m8 / "OLD_TIFFs").exists())
        check(f"C4: {f.name}: pixels == reference", pixels_equal(ref, f))
        out_meta = meta(f)
        check(f"C4: {f.name}: metadata == reference", out_meta == meta(ref),
              "" if out_meta == meta(ref) else repr(out_meta)[:300])
        diff = tw.tiff_metadata_diff(str(ref), str(f))
        check(f"C4: {f.name}: tiff_metadata_diff(reference, output) is empty (R2)", diff == [],
              "; ".join(diff)[:300])


def c5(A1):
    # Without -StagingDir, mode 8 picks a default staging folder by itself (no prompt)
    # and replaces each original in place after the pixel check -- the documented
    # contract. The round 22 plan assumed a Read-Host that blocks; there is none.
    section(f"C5: mode 8 without -StagingDir on a closed stdin [{CURRENT_LANE}]")
    m8b = LANE_DIR / "m8b"
    ref = small(A1, LANE_DIR / "ref8b" / A1.name)
    f = cp(ref, m8b / A1.name)
    rc, _ = run("c5", "compress_tiff_zip.py",
                ["--mode", "8", "--input-dir", str(m8b), "--delete-source", "--workers", "1"],
                timeout=300)
    check("C5: run did not hang (timeout not hit)", rc is not None,
          "" if rc is not None else "timeout hit")
    check("C5: rc == 0", rc == 0, f"rc={rc}")
    check("C5: file still exists", f.is_file())
    if f.is_file():
        comp = compression(f)
        check("C5: Deflate in place", comp in ("Deflate", "Adobe Deflate"), comp)
        check("C5: pixels == reference", pixels_equal(ref, f))
        check("C5: metadata == reference", meta(f) == meta(ref))
    left = [p.name for p in m8b.iterdir() if p.is_dir() and p.name.lower().startswith("_cs8_")]
    check("C5: default staging folder removed", not left, ", ".join(left))


def _check_layout(tag, fixture, copy):
    """The working copy must keep the fixture's page layout, or the multi-page checks
    test something other than the real scanner file."""
    a, b = (pages(fixture), subfiletype_by_ifd(fixture)), (pages(copy), subfiletype_by_ifd(copy))
    check(f"{tag}: working copy keeps the fixture's page layout", a == b, f"{b} vs {a}")


def c6(raw_scan):
    section(f"C6: multi-page, SafeMode on [{CURRENT_LANE}]")
    mp = LANE_DIR / "mp"
    f = uncompressed(raw_scan, mp / raw_scan.name)
    _check_layout("C6", raw_scan, f)
    before = md5(f)
    rc, out = run("c6", "compress_tiff_zip.py",
                  ["--mode", "0", "--input-dir", str(mp), "--workers", "1"])
    check("C6: rc == 0", rc == 0, f"rc={rc}")
    check("C6: multi-page md5 unchanged", md5(f) == before)
    check("C6: no OLD_TIFFs backup was created", not (mp / "OLD_TIFFs" / f.name).exists())
    check("C6: output mentions MULTI", "MULTI" in out)


def c7(raw_scan):
    section(f"C7: multi-page, SafeMode off, mode 1 [{CURRENT_LANE}]")
    mp = LANE_DIR / "mp"
    src = mp / raw_scan.name
    before = md5(src)
    n_pages = pages(src)
    last = n_pages - 1
    rc, _ = run("c7", "compress_tiff_zip.py",
                ["--mode", "1", "--input-dir", str(mp), "--no-safe-mode", "--workers", "1"])
    check("C7: rc == 0", rc == 0, f"rc={rc}")
    out = mp / "ZIP" / src.name
    check("C7: ZIP output exists", out.is_file())
    if out.is_file():
        check("C7: page count equal", pages(out) == n_pages,
              f"{pages(out)} vs {n_pages}")
        st_src, st_out = subfiletype_by_ifd(src), subfiletype_by_ifd(out)
        check("C7: subfiletypes equal", st_out == st_src, f"{st_out} vs {st_src}")
        check("C7: page 0 pixels equal", pixels_equal(src, out, 0))
        check(f"C7: last page ({last}) pixels equal", pixels_equal(src, out, last))
    check("C7: source md5 unchanged", md5(src) == before)


def c8(tiff_scan):
    section(f"C8: 2-page scan with preview, SafeMode on, mode 1 [{CURRENT_LANE}]")
    sc = LANE_DIR / "sc"
    src = uncompressed(tiff_scan, sc / tiff_scan.name)
    _check_layout("C8", tiff_scan, src)
    n_pages = pages(src)
    rc, _ = run("c8", "compress_tiff_zip.py",
                ["--mode", "1", "--input-dir", str(sc), "--workers", "1"])
    check("C8: rc == 0", rc == 0, f"rc={rc}")
    out = sc / "ZIP" / src.name
    check("C8: output exists", out.is_file())
    if out.is_file():
        check("C8: page count equal", pages(out) == n_pages, f"{pages(out)} vs {n_pages}")
        st_src, st_out = subfiletype_by_ifd(src), subfiletype_by_ifd(out)
        check("C8: subfiletypes equal", st_out == st_src, f"{st_out} vs {st_src}")
        check("C8: page 0 pixels equal", pixels_equal(src, out, 0))


def c9(A1):
    section(f"C9: '%' in the name [{CURRENT_LANE}]")
    pct = LANE_DIR / "pct"
    safe = small(A1, pct / "tmpsmall.tif")
    f = safe.rename(pct / "50%off.tif")
    rc, _ = run("c9", "compress_tiff_zip.py",
                ["--mode", "0", "--input-dir", str(pct), "--workers", "1"])
    check("C9: rc == 0", rc == 0, f"rc={rc}")
    comp = compression(f)
    check("C9: file is Deflate", comp in ("Deflate", "Adobe Deflate"), comp)
    old = pct / "OLD_TIFFs" / "50%off.tif"
    check("C9: metadata(new) == metadata(OLD_TIFFs backup)",
          old.is_file() and meta(f) == meta(old),
          "" if old.is_file() and meta(f) == meta(old) else repr(meta(f))[:300])


def c10(A1):
    section(f"C10: path near 260 chars [{CURRENT_LANE}]")
    deep = _make_long_path(LANE_DIR / "lp")
    f = small(A1, deep / "p.tif")
    assert len(str(f)) == 240
    before = md5(f)
    rc, _ = run("c10", "compress_tiff_zip.py",
                ["--mode", "0", "--input-dir", str(deep), "--workers", "1"])
    comp = compression(f)
    ok_a = (rc == 0 and comp in ("Deflate", "Adobe Deflate")
            and pixels_equal(deep / "OLD_TIFFs" / "p.tif", f))
    ok_b = rc != 0 and md5(f) == before
    which = ("A: compressed with a pixel-equal backup" if ok_a else
             "B: refused, source untouched" if ok_b else "neither")
    check("C10: either compressed with a verified backup, or refused with source intact",
          ok_a or ok_b, f"rc={rc}, {which}")


def c11(A1, A2):
    section(f"C11: -ExcludeFolders [{CURRENT_LANE}]")
    ex = LANE_DIR / "ex"
    small(A1, ex / "a.tif")
    small(A2, ex / "_EXPORT" / "b.tif")
    small(A1, ex / "My_EXPORT_photos" / "c.tif")
    rc, _ = run("c11a", "compress_tiff_zip.py",
                ["--mode", "3", "--input-dir", str(ex), "--exclude-folders", "_EXPORT",
                 "--workers", "2"])
    check("C11: rc == 0", rc == 0, f"rc={rc}")
    check("C11: ex\\ZIP\\a.tif exists", (ex / "ZIP" / "a.tif").is_file())
    check("C11: My_EXPORT_photos processed",
          (ex / "My_EXPORT_photos" / "ZIP" / "c.tif").is_file())
    check("C11: _EXPORT skipped", not (ex / "_EXPORT" / "ZIP" / "b.tif").exists())
    rc, _ = run("c11b", "compress_tiff_zip.py",
                ["--mode", "3", "--input-dir", str(ex / "_EXPORT"),
                 "--exclude-folders", "_EXPORT", "--workers", "1"])
    check("C11: pointing AT the name rc == 0", rc == 0, f"rc={rc}")
    check("C11: pointing AT the name processes it",
          (ex / "_EXPORT" / "ZIP" / "b.tif").is_file())


def c12(A1):
    section(f"C12: thumbnail add / remove [{CURRENT_LANE}]")
    th = LANE_DIR / "th"
    src = small(A1, th / A1.name)
    rc, _ = run("c12a", "compress_tiff_zip.py",
                ["--mode", "1", "--input-dir", str(th), "--generate-thumbnail", "--workers", "1"])
    check("C12: add rc == 0", rc == 0, f"rc={rc}")
    out = th / "ZIP" / src.name
    if out.is_file():
        check("C12: output has 2 pages", pages(out) == 2, f"{pages(out)} pages")
        by_ifd = subfiletype_by_ifd(out)
        check("C12: page 1 subfiletype is 1", by_ifd.get(1) == 1, str(by_ifd))
        check("C12: page 0 pixels equal after add", pixels_equal(src, out, 0))
    else:
        check("C12: output exists after add", False, str(out))

    # generate_thumbnails -Remove deletes standalone <name>_thumb.* FILES; it never edits
    # a TIFF, so the embedded thumbnail page above must survive it untouched.
    embedded_md5 = md5(out) if out.is_file() else None
    rc, _ = run("c12b", "generate_thumbnails.py",
                ["--input-dir", str(th / "ZIP"), "--remove"])
    check("C12: -Remove over embedded thumbnails rc == 0", rc == 0, f"rc={rc}")
    if embedded_md5:
        check("C12: -Remove leaves the TIFF with an embedded thumbnail untouched",
              out.is_file() and md5(out) == embedded_md5)

    th2 = LANE_DIR / "th2"
    src2 = small(A1, th2 / A1.name)
    src2_md5 = md5(src2)
    rc, _ = run("c12c", "generate_thumbnails.py", ["--input-dir", str(th2)])
    check("C12: standalone add rc == 0", rc == 0, f"rc={rc}")
    thumbs = sorted(p.name for p in th2.glob(f"{src2.stem}_thumb*"))
    check("C12: a standalone thumbnail file was written", bool(thumbs), str(thumbs))
    rc, _ = run("c12d", "generate_thumbnails.py", ["--input-dir", str(th2), "--remove"])
    check("C12: standalone remove rc == 0", rc == 0, f"rc={rc}")
    left = sorted(p.name for p in th2.glob(f"{src2.stem}_thumb*"))
    check("C12: -Remove deleted the standalone thumbnail", not left, str(left))
    check("C12: source TIFF untouched by add + remove", md5(src2) == src2_md5)


def c13(A1, A2, fixtures):
    section(f"C13: Restore and Purge (wizard, in-process) [{CURRENT_LANE}]")
    m0 = LANE_DIR / "m0"
    if not m0.is_dir():
        check("C13: C1 tree available", False, "m0 missing")
        return

    pg = LANE_DIR / "pg"
    shutil.copytree(m0, pg)
    parent_md5 = {p.name: md5(p) for p in pg.iterdir() if p.is_file()}
    ok = _wizard(convert_tiff.run_purge_old_tiffs, pg, "c13_purge")
    check("C13: purge returns True", ok is True, f"{ok!r}")
    left = list((pg / "OLD_TIFFs").glob("*.tif")) if (pg / "OLD_TIFFs").is_dir() else []
    check("C13: pg\\OLD_TIFFs holds no .tif", not left,
          ", ".join(p.name for p in left))
    check("C13: parent files unchanged (md5)",
          {p.name: md5(p) for p in pg.iterdir() if p.is_file()} == parent_md5)

    pgm = LANE_DIR / "pgm"
    shutil.copytree(m0, pgm)
    victim = pgm / "OLD_TIFFs" / A1.name
    uncompressed(A2, victim)
    _wizard(convert_tiff.run_purge_old_tiffs, pgm, "c13_purge_mismatch")
    check("C13: mismatching backup is still there after the purge", victim.is_file())

    rs = LANE_DIR / "rs"
    shutil.copytree(m0, rs)
    pre = {p.name: md5(p) for p in (rs / "OLD_TIFFs").iterdir() if p.is_file()}
    ok = _wizard(convert_tiff.run_undo_old_tiffs, rs, "c13_undo")
    check("C13: undo returns True", ok is True, f"{ok!r}")
    restored = {n: md5(rs / n) for n in pre if (rs / n).is_file()}
    check("C13: every parent has the pre-C1 md5 again",
          bool(pre) and restored == pre,
          "" if restored == pre else str({n: (pre[n], restored.get(n)) for n in pre}))
    c13_v330_capture_one(fixtures)


#: C13 (audit round 41): a Capture One export (IPTC with CodedCharacterSet and
#: ApplicationRecordVersion, no EnvelopeRecordVersion) that v3.3.0 itself compressed.
C13_C1_EXPORT = Path("TIFF16_varied") / "NIKONZf_c1deflate_thumb_xpcomment__DSC_8320_ProPhoto-g22_v1.tif"
_V330: list = []           # [the v3.3.0 entry point, or None], once per battery


def _v330_entry():
    """convert_tiff.py of v3.3.0 (`git archive v3.3.0` of TW_GIT_REPO, else of this checkout),
    extracted once into the scratch folder; None when git or the tag is not there."""
    if not _V330:
        entry = None
        repo = os.environ.get("TW_GIT_REPO") or str(REPO)
        arc = SCRATCH / "_v330.zip"
        if shutil.which("git"):
            r = subprocess.run(["git", "-C", repo, "archive", "--format=zip", "-o", str(arc),
                                "v3.3.0"], capture_output=True, timeout=120)
            if r.returncode == 0:
                import zipfile
                with zipfile.ZipFile(arc) as z:
                    z.extractall(SCRATCH / "_v330")
                entry = SCRATCH / "_v330" / "convert_tiff.py"
        _V330.append(entry)
    return _V330[0]


def c13_v330_capture_one(fixtures):
    """v3.3.0 rewrote the IPTC of every file that had one and added IPTC:EnvelopeRecordVersion:
    3.4.0-dev6's Delete OLD_TIFFs kept such a backup for ever ("edited after it was written?")
    though the copy lost nothing. The record version is no difference: the backup goes."""
    src = fixtures / C13_C1_EXPORT
    entry = _v330_entry()
    if not src.is_file() or entry is None:
        why = f"no {C13_C1_EXPORT}" if not src.is_file() else "no git or no tag v3.3.0 (TW_GIT_REPO)"
        print(f"(C13 v3.3.0 Capture One pair skipped: {why})")
        skips.append(f"C13 v3.3.0 Capture One pair skipped [{CURRENT_LANE}]: {why}")
        return
    folder = LANE_DIR / "c13 v330 [C1] 伊豆沼 50%"
    copy = cp(src, folder / src.name)
    backup = folder / "OLD_TIFFs" / src.name
    r = subprocess.run([sys.executable, str(entry), "compress", "--mode", "9", "--input-dir",
                        str(folder), "--recompress-zip", "--workers", "1"], capture_output=True,
                       stdin=subprocess.DEVNULL, timeout=1800, cwd=str(LANE_DIR))
    out = r.stdout.decode("utf-8", "replace")
    (LOGS / f"{CURRENT_LANE}__c13_v330_compress.log").write_text(out, encoding="utf-8")
    check("C13: v3.3.0 mode 9 rewrote the Capture One export", r.returncode == 0
          and backup.is_file(), f"rc={r.returncode}")
    if not backup.is_file():
        return
    check("C13: v3.3.0's copy gained IPTC:EnvelopeRecordVersion, the backup has none",
          exif_tag(copy, "-IPTC:EnvelopeRecordVersion") != ""
          and exif_tag(backup, "-IPTC:EnvelopeRecordVersion") == "")
    copy_md5 = md5(copy)
    ok = _wizard(convert_tiff.run_purge_old_tiffs, folder, "c13_purge_v330_c1")
    check("C13: purge over v3.3.0's Capture One copy returns True", ok is True, f"{ok!r}")
    check("C13: the backup of v3.3.0's Capture One copy was deleted", not backup.exists())
    check("C13: v3.3.0's Capture One copy unchanged (md5)", md5(copy) == copy_md5)


def c14(fixtures):
    section(f"C14: Copy EXIF on real Fuji sessions [{CURRENT_LANE}]")
    fuji = fixtures / "fuji_s3s5"
    if not fuji.is_dir():
        print("(no fuji_s3s5 fixture: C14 skipped)")
        skips.append("C14 skipped: no fuji_s3s5 folder under the fixtures")
        return
    sessions = sorted(d for d in fuji.iterdir() if d.is_dir())
    fj = LANE_DIR / "fj"
    fj_ref = LANE_DIR / "fj_ref"
    for s in sessions:
        shutil.copytree(s, fj / s.name)
    tifs = sorted(p for p in fj.rglob("*")
                  if p.is_file() and p.suffix.lower() in (".tif", ".tiff"))
    for tif in tifs:
        cp(tif, fj_ref / tif.relative_to(fj))

    backend = "copy_exif_to_tiff.py"
    input_arg = ";".join(str(fj / s.name) for s in sessions)
    rc, _ = run("c14_run1", backend, ["--input-dir", input_arg, "--workers", "2"])
    check("C14: first run rc == 0", rc == 0, f"rc={rc}")
    for tif in tifs:
        rel = tif.relative_to(fj)
        pair = find_pair(tif)
        if pair is None:
            check(f"C14: {rel}: has a paired source", False, "no pair found")
            continue
        for tag in ("-EXIF:Make", "-EXIF:Model", "-EXIF:DateTimeOriginal"):
            a, b = exif_tag(tif, tag), exif_tag(pair, tag)
            check(f"C14: {rel}: {tag} == its source", a == b and a != "",
                  ascii((a, b)))
        check(f"C14: {rel}: page 0 pixels unchanged", pixels_equal(fj_ref / rel, tif, 0))

    after1 = {t.relative_to(fj): md5(t) for t in tifs}
    rc, _ = run("c14_run2", backend,
                ["--input-dir", input_arg, "--skip-if-tiff-has-exif", "--workers", "2"])
    check("C14: second run (-SkipIfTiffHasExif) rc == 0", rc == 0, f"rc={rc}")
    check("C14: second run: every TIF md5 unchanged",
          {t.relative_to(fj): md5(t) for t in tifs} == after1)

    fj2 = LANE_DIR / "fj2"
    for s in sessions:
        shutil.copytree(s, fj2 / s.name)
    list_file = LANE_DIR / "fj2_dirs.txt"
    # write_bytes, not write_text(newline=): that keyword is Python 3.10+.
    list_file.write_bytes("".join(str(fj2 / s.name) + "\n" for s in sessions).encode("utf-8"))
    rc, _ = run("c14_run3", backend, ["--input-dir-file", str(list_file), "--workers", "2"])
    check("C14: third run (-InputDirFile) rc == 0", rc == 0, f"rc={rc}")
    for tif in sorted(p for p in fj2.rglob("*")
                      if p.is_file() and p.suffix.lower() in (".tif", ".tiff")):
        rel = tif.relative_to(fj2)
        pair = find_pair(tif)
        if pair is None:
            check(f"C14: {rel} (-InputDirFile): has a paired source", False, "no pair found")
            continue
        make_t, make_s = exif_tag(tif, "-EXIF:Make"), exif_tag(pair, "-EXIF:Make")
        model_t, model_s = exif_tag(tif, "-EXIF:Model"), exif_tag(pair, "-EXIF:Model")
        check(f"C14: {rel} (-InputDirFile): Make/Model match the source",
              make_t == make_s and model_t == model_s and make_t != "",
              ascii((make_t, make_s, model_t, model_s)))

    # Round 23: -SkipIfTiffHasExif on FRESH exports must still write them -- it used to
    # count the IFD0 tags every TIFF has as EXIF and skip every file (the second run
    # above passes either way).
    fj3 = LANE_DIR / "fj3"
    for s in sessions:
        shutil.copytree(s, fj3 / s.name)
    rc, _ = run("c14_run4", backend, ["--input-dir", ";".join(str(fj3 / s.name) for s in sessions),
                                      "--skip-if-tiff-has-exif", "--workers", "2"])
    check("C14: fresh exports with -SkipIfTiffHasExif: rc == 0", rc == 0, f"rc={rc}")
    for tif in sorted(p for p in fj3.rglob("*")
                      if p.is_file() and p.suffix.lower() in (".tif", ".tiff")):
        rel = tif.relative_to(fj3)
        pair = find_pair(tif)
        if pair is None:
            continue
        a, b = exif_tag(tif, "-EXIF:DateTimeOriginal"), exif_tag(pair, "-EXIF:DateTimeOriginal")
        check(f"C14: {rel} (fresh, -SkipIfTiffHasExif): EXIF written, not skipped",
              a == b and a != "", ascii((a, b)))

    # S5 Pro TIFFs that lost EVERY tag (no Software, no Make, no EXIF; image + the
    # 160x120 camera thumbnail page), as found in a real library: EXIF from the
    # JPEG, both pages pixel-identical.
    tagless = fixtures / "TIFF_tagless" / "S5Pro"
    if not tagless.is_dir():
        print("(no TIFF_tagless/S5Pro fixture: tagless check skipped)")
        return
    ft = LANE_DIR / "ft" / "S5Pro"
    shutil.copytree(tagless, ft)
    rc, _ = run("c14_tagless", backend, ["--input-dir", str(ft), "--skip-if-tiff-has-exif",
                                         "--workers", "2"])
    check("C14: tagless S5 Pro TIFFs: rc == 0", rc == 0, f"rc={rc}")
    for tif in sorted(p for p in ft.iterdir() if p.suffix.lower() in (".tif", ".tiff")):
        pair = find_pair(tif)
        a = exif_tag(tif, "-EXIF:DateTimeOriginal")
        b = exif_tag(pair, "-EXIF:DateTimeOriginal") if pair else ""
        same = all(pixels_equal(tagless / tif.name, tif, pg) for pg in (0, 1))
        check(f"C14: tagless {tif.name}: EXIF from its JPEG, both pages unchanged",
              a == b and a != "" and same, ascii((a, b, same)))


def c15(A1, A2):
    """Round 26: modes 0/9 archive an original only after its copy landed, and a staged
    file from another drive never lands as a copy straight over the original."""
    section(f"C15: mode 9 killed mid-run; mode 8 with staging on another drive [{CURRENT_LANE}]")
    k = LANE_DIR / "m9kill"
    srcs = [A1, A2, A1, A2, A1, A2]
    files = [uncompressed(s, k / f"P{i:02d} ({i}) {s.stem}.tif") for i, s in enumerate(srcs)]
    before = {f.name: md5(f) for f in files}
    cmd = backend_cmd("compress_tiff_zip.py",
                      ["--mode", "9", "--input-dir", str(k), "--force-sequential"])
    p = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                         stderr=subprocess.STDOUT, cwd=str(LANE_DIR))
    empty_seen = set()
    stop = []

    def watch():
        streak = {f.name: 0 for f in files}
        while not stop:
            for f in files:
                streak[f.name] = 0 if f.exists() else streak[f.name] + 1
                if streak[f.name] >= 3:
                    empty_seen.add(f.name)
            time.sleep(0.05)
    import threading
    w = threading.Thread(target=watch, daemon=True)
    w.start()
    got_ok = False
    log = []
    for raw in iter(p.stdout.readline, b""):
        line = raw.decode("utf-8", "replace")
        log.append(line)
        if "archived in OLD_TIFFs" in line or "OK (" in line:
            got_ok = True
            break
    subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
    p.wait(timeout=120)
    time.sleep(0.3)
    stop.append(1)
    w.join(timeout=5)
    (LOGS / f"{CURRENT_LANE}__c15_killed.log").write_text("".join(log), encoding="utf-8")
    check("C15: the killed run had finished a file first", got_ok)
    check("C15: no original place was ever empty during the run", not empty_seen,
          str(sorted(empty_seen)))
    old = k / "OLD_TIFFs"
    for f in files:
        b = old / f.name
        ok = f.exists() and (
            (b.exists() and md5(b) == before[f.name]
             and compression(f) in ("Deflate", "Adobe Deflate"))
            or (not b.exists() and md5(f) == before[f.name]))
        check(f"C15: after the kill {f.name}: original or verified copy in place", ok)
    rc, out = run("c15_rerun", "compress_tiff_zip.py",
                  ["--mode", "9", "--input-dir", str(k), "--workers", "2"])
    check("C15: rerun rc == 0", rc == 0, f"rc={rc}")
    check("C15: rerun finds nothing stranded", "STRANDED" not in out)
    for f in files:
        b = old / f.name
        check(f"C15: {f.name}: compressed in place, backup md5 == original, pixels equal",
              compression(f) in ("Deflate", "Adobe Deflate") and b.exists()
              and md5(b) == before[f.name] and pixels_equal(b, f))

    # b) mode 8 with -StagingDir on ANOTHER drive than the photos (the owner's preset:
    #    E:\temp_tiff for G:\). The staged file must reach the original through a temp
    #    sibling + rename, never as a copy written straight over it.
    m8 = LANE_DIR / "m8xvol"
    f8 = [uncompressed(A1, m8 / A1.name), uncompressed(A2, m8 / A2.name)]
    ref = {f.name: md5(f) for f in f8}
    # TW_SECOND_VOLUME when set (round 45: the owner's TEMP and scratch both on E:, the second
    # volume on C:), else TEMP -- the check line says when the two are on one drive.
    stage = Path(os.environ.get("TW_SECOND_VOLUME") or tempfile.gettempdir()) \
        / f"tw_c15_{CURRENT_LANE}_{os.getpid()}"
    same_drive = Path(stage).drive.lower() == m8.drive.lower()
    keep = LANE_DIR / "m8xvol_ref"
    for f in f8:
        cp(f, keep / f.name)
    rc, out = run("c15_mode8_xvol", "compress_tiff_zip.py",
                  ["--mode", "8", "--input-dir", str(m8), "--staging-dir", str(stage)])
    check("C15: mode 8, staging on another drive: rc == 0"
          + (" (NOTE: staging is on the same drive here)" if same_drive else ""),
          rc == 0, f"rc={rc}")
    for f in f8:
        check(f"C15: mode 8 xvol {f.name}: Deflate in place, pixels equal to the original",
              compression(f) in ("Deflate", "Adobe Deflate") and md5(f) != ref[f.name]
              and pixels_equal(keep / f.name, f))
    import re as _re
    left = [p for p in m8.rglob("*") if _re.search(r"\.[0-9a-f]{8}_[0-9a-f]{12}\.tiff?$", p.name, _re.I)]
    check("C15: mode 8 xvol left no temp sibling", not left, str(left))
    shutil.rmtree(stage, ignore_errors=True)


def c16(A1, A2):
    """v3.2: the owner's preset on copies of real Capture One exports (Deflate at level 6, no
    predictor, a 160 px thumbnail page): mode 8, --include-folders TIFF16, --recompress-zip.
    Each file comes out smaller with the same pixels, tags and date -- or, when the predictor
    does not pay, stays byte for byte; a copy outside TIFF16 is never touched; a second run
    on its own output changes nothing."""
    section(f"C16: --recompress-zip + --include-folders, mode 8 on Capture One exports [{CURRENT_LANE}]")
    root = LANE_DIR / "c16 [x] s 1"
    exp = root / "_EXPORT" / "TIFF16"
    files = [cp(A1, exp / A1.name), cp(A2, exp / A2.name)]
    side = cp(A1, root / "_EXPORT" / "sRGB" / A1.name)
    refs = {f.name: cp(f, LANE_DIR / "c16_ref" / f.name) for f in files}
    old_ns = 1_700_000_000 * 10 ** 9
    for f in files:
        os.utime(f, ns=(old_ns, old_ns))
    side_md5 = md5(side)
    args = ["--mode", "8", "--input-dir", str(root), "--include-folders", "TIFF16",
            "--recompress-zip", "--staging-dir", str(LANE_DIR / "c16_stage")]
    rc, out = run("c16_run1", "compress_tiff_zip.py", args)
    check("C16: rc == 0", rc == 0, f"rc={rc}")
    check("C16: the run counted what it saved", "Recompressed: " in out or "SKIP (no gain" in out)
    for f in files:
        r = refs[f.name]
        before, after = r.stat().st_size, f.stat().st_size
        if after < before:
            check(f"C16: {f.name}: {before} -> {after} bytes "
                  f"({(after - before) * 100.0 / before:+.1f}%), predictor added",
                  exif_tag(f, "-IFD0:Predictor") == "Horizontal differencing")
            check(f"C16: {f.name}: both pages pixel-identical to the export",
                  pixels_equal(r, f, 0) and pixels_equal(r, f, 1))
            check(f"C16: {f.name}: tags and ICC kept", meta(f) == meta(r))
            check(f"C16: {f.name}: the export's date kept", f.stat().st_mtime_ns == old_ns,
                  str(f.stat().st_mtime_ns))
        else:
            check(f"C16: {f.name}: not smaller, left byte for byte", md5(f) == md5(r)
                  and "SKIP (no gain" in out)
    check("C16: the copy outside TIFF16 untouched", md5(side) == side_md5)
    sums = {f.name: md5(f) for f in files}
    rc, out = run("c16_run2", "compress_tiff_zip.py", args)
    check("C16: second run on its own output rc == 0", rc == 0, f"rc={rc}")
    check("C16: second run changes nothing", all(md5(f) == sums[f.name] for f in files))


#: C17: two real scans the ZIP predictor makes LARGER (41.9 % and 5.6 % smaller without it,
#: written whole as compress writes them, 15/11/2026) and one it makes smaller (13 %), all
#: uncompressed in the fixtures
C17_SCANS = {"rgba16_unassoc_luminar__UN54_FX39ii_0008.tif": 1,
             "rgbi16_vuescan_srgb__0019.tif": 1,
             "rgb16_epsonrgb18__img012.tif": 2}


def c17(varied):
    """v3.2: --zip-predictor auto on real scans: the sample of each file decides, the file is
    written once with the smaller choice, pixel-identical, its History records the choice, and
    a later --recompress-zip skips the ones written without the predictor by that record."""
    section(f"C17: --zip-predictor auto on real scans [{CURRENT_LANE}]")
    root = LANE_DIR / "c17 [x] scans"
    files, refs = {}, {}
    for name in C17_SCANS:
        files[name] = cp(varied / name, root / name)
        refs[name] = cp(varied / name, LANE_DIR / "c17_ref" / name)
    args = ["--mode", "8", "--input-dir", str(root), "--zip-predictor", "auto",
            "--staging-dir", str(LANE_DIR / "c17_stage")]
    rc, out = run("c17_run1", "compress_tiff_zip.py", args)
    check("C17: rc == 0", rc == 0, f"rc={rc}")
    for name, want in C17_SCANS.items():
        f, r = files[name], refs[name]
        pred = exif_tag(f, "-IFD0:Predictor")
        got = 1 if pred in ("None", "") else 2 if pred == "Horizontal differencing" else None
        check(f"C17: {name}: {'without' if want == 1 else 'with'} the predictor, as the whole "
              f"file measured", got == want, f"Predictor: {pred!r}")
        check(f"C17: {name}: pixel-identical to the scan", pixels_equal(r, f, 0))
        check(f"C17: {name}: tags and ICC kept", meta(f) == meta(r))
        history = exif_tag(f, "-XMP-xmpMM:HistoryParameters")
        check(f"C17: {name}: the History records the choice",
              history.endswith(f"zipcheck 1 predictor {want}"), history[-80:])
    # the smaller of the two, really: the VueScan scan written WITH the predictor, by magick
    name = "rgbi16_vuescan_srgb__0019.tif"
    with_p = LANE_DIR / "c17_with_predictor.tif"
    _exe(["magick", refs[name], "-type", "TrueColor", "-define", "tiff:predictor=2",
          "-compress", "zip", with_p])
    check(f"C17: {name}: smaller than with the predictor "
          f"({files[name].stat().st_size} < {with_p.stat().st_size if with_p.exists() else '?'})",
          with_p.exists() and files[name].stat().st_size < with_p.stat().st_size)
    sums = {n: md5(f) for n, f in files.items()}
    rc, out = run("c17_run2", "compress_tiff_zip.py", args + ["--recompress-zip"])
    check("C17: second run with --recompress-zip rc == 0", rc == 0, f"rc={rc}")
    for name, want in C17_SCANS.items():
        if want == 1:
            check(f"C17: {name}: skipped by its record", f"already the smaller - zipcheck) | {name}" in out)
    check("C17: second run changes nothing", all(md5(f) == sums[n] for n, f in files.items()))


def c18(A1, A2):
    """Audit round 35 (3.4.0-dev1) on real exports: a READ-ONLY export named `.TIF` in mode 8 is
    replaced by a pixel-identical copy with its name as it was spelled, its date, its tags and
    the read-only attribute; a second run changes nothing. With TW_SECOND_VOLUME (a folder on
    another volume) a `.tiff` with --delete-source and the staging folder there: the copy from
    the other volume lands (its bytes compared) and the `.tiff` goes."""
    section(f"C18: read-only, .TIF spelling, staging on another volume [{CURRENT_LANE}]")
    root = LANE_DIR / "c18 [x] ro 1"
    # the exports are ZIP already: uncompressed copies (every page, tags and ICC kept)
    ref = uncompressed(A1, LANE_DIR / "c18_ref" / A1.name)
    upper = cp(ref, root / (A1.stem + " (1).TIF"))
    old_ns = 1_700_000_000 * 10 ** 9
    os.utime(upper, ns=(old_ns, old_ns))
    os.chmod(upper, 0o444)
    args = ["--mode", "8", "--input-dir", str(root), "--staging-dir", str(LANE_DIR / "c18_stage")]
    try:
        rc, out = run("c18_run1", "compress_tiff_zip.py", args)
        check("C18: rc == 0", rc == 0, f"rc={rc}")
        check("C18: the name keeps its spelling (.TIF)", upper.name in os.listdir(root),
              str(os.listdir(root)))
        check("C18: compressed", exif_tag(upper, "-IFD0:Compression") == "Adobe Deflate")
        check("C18: pixel-identical to the export", pixels_equal(ref, upper, 0))
        check("C18: tags and ICC kept", meta(upper) == meta(ref))
        check("C18: the date kept", upper.stat().st_mtime_ns == old_ns, str(upper.stat().st_mtime_ns))
        check("C18: still read-only", not os.access(upper, os.W_OK))
        sums = md5(upper)
        rc, out = run("c18_run2", "compress_tiff_zip.py", args)
        check("C18: second run rc == 0, nothing changed", rc == 0 and md5(upper) == sums, f"rc={rc}")
    finally:
        for p in root.rglob("*"):
            if p.is_file():
                os.chmod(p, 0o666)
    second = os.environ.get("TW_SECOND_VOLUME", "")
    if not second:
        skips.append(f"C18 other volume skipped [{CURRENT_LANE}]: TW_SECOND_VOLUME not set")
        return
    stg = Path(second) / f"c18_stage_{CURRENT_LANE} [x]"
    ref2 = uncompressed(A2, LANE_DIR / "c18_ref" / A2.name)
    src = cp(ref2, root / (A2.stem + ".tiff"))
    try:
        rc, out = run("c18_other_volume", "compress_tiff_zip.py",
                      ["--mode", "8", "--input-dir", str(root), "--staging-dir", str(stg),
                       "--delete-source"])
        landed = src.with_suffix(".tif")
        same_drive = stg.drive.lower() == root.drive.lower()
        check("C18: other volume: rc == 0"
              + (" (NOTE: TW_SECOND_VOLUME is on the scratch's drive here)" if same_drive else ""),
              rc == 0, f"rc={rc}")
        check("C18: other volume: the .tiff deleted after its copy landed",
              not src.exists() and landed.exists())
        check("C18: other volume: the landed copy is pixel-identical",
              landed.exists() and pixels_equal(ref2, landed, 0))
        check("C18: other volume: nothing left in its staging folder",
              not stg.exists() or not any(stg.iterdir()))
    finally:
        shutil.rmtree(stg, ignore_errors=True)


def _exif_stdin(p, *args):
    """exiftool with every argument on stdin (UTF-8 argfile): a Japanese path on the command
    line reaches exiftool mangled in the ANSI code page."""
    data = ("\n".join(["-charset", "filename=utf8", *[str(a) for a in args], str(p)]) + "\n")
    r = subprocess.run(["exiftool", "-@", "-"], input=data.encode("utf-8"), capture_output=True,
                       timeout=600)
    return r.stdout.decode("utf-8", "replace")


def _heal_versions(p):
    """The crs:HealVersion of every Lightroom retouch area (exiftool -struct, called directly)."""
    try:
        areas = json.loads(_exif_stdin(p, "-j", "-struct", "-XMP-crs:RetouchAreas"))[0] \
            .get("RetouchAreas") or []
    except (ValueError, IndexError):
        return None
    return [a.get("HealVersion") for a in (areas if isinstance(areas, list) else [areas])]


def _page0_samples(p):
    """Page 0's decoded samples, read with tifffile (independent of magick and of the project)."""
    tifffile = importlib.import_module("tifffile")
    with tifffile.TiffFile(str(p)) as tf:
        return hashlib.sha256(tf.pages[0].asarray().tobytes()).hexdigest()


def _private_tag(p, code):
    """The raw bytes of tag `code` on page 0, read with tifffile (not with the project).
    Imported by name: mypy, set for Python 3.9, must not parse tifffile's own source."""
    tifffile = importlib.import_module("tifffile")
    with tifffile.TiffFile(str(p)) as tf:
        t = tf.pages[0].tags.get(code)
        if t is None:
            return None
        tf.filehandle.seek(t.valueoffset)
        return tf.filehandle.read(t.valuebytecount)


def c19(tiff_scan):
    """Audit round 36 (R2): mode 8 over a real 2-page scan with SilverFast's private tag 35244
    and Lightroom's retouch XMP, in a folder with '%' (the metadata container's route): every
    tag carried, nothing lost, checked independently and by the comparator."""
    section(f"C19: mode 8 carries every tag of a real scan (35244, HealVersion) [{CURRENT_LANE}]")
    folder = LANE_DIR / "c19 伊豆沼 [x] 100%off %d"
    ref = cp(tiff_scan, LANE_DIR / "c19_ref" / tiff_scan.name)
    f = cp(tiff_scan, folder / tiff_scan.name)
    heal = _heal_versions(ref)
    tag = _private_tag(ref, 35244)
    rc, _ = run("c19", "compress_tiff_zip.py",
                ["--mode", "8", "--input-dir", str(folder), "--staging-dir",
                 str(LANE_DIR / "c19_stage"), "--workers", "1"])
    check("C19: rc == 0", rc == 0, f"rc={rc}")
    comp = _exif_stdin(f, "-s3", "-IFD0:Compression").strip()
    check("C19: compressed", comp in ("Deflate", "Adobe Deflate"), comp)
    check("C19: the fixture has 35244 and retouch areas", tag is not None and bool(heal),
          f"35244={tag is not None} areas={heal}")
    check("C19: 35244 kept byte for byte", _private_tag(f, 35244) == tag)
    check("C19: crs:HealVersion of every retouch area kept", _heal_versions(f) == heal,
          f"{heal} -> {_heal_versions(f)}")
    check("C19: page 0 samples equal (tifffile)", _page0_samples(ref) == _page0_samples(f))
    diff = tw.tiff_metadata_diff(str(ref), str(f))
    check("C19: tiff_metadata_diff(source, output) is empty", diff == [], "; ".join(diff)[:300])


def c20(fixtures, A1, tiff_scan):
    """Audit round 46 (round 45's checker, m2; the plan's section 6 for round 45): mode 8
    --generate-thumbnail on real files in a hostile folder. A camera TIFF (its thumbnail page
    unmarked, holding the camera's six tags) and a Capture One export (its 160 px page marked
    REDUCEDIMAGE, put back after the uncompressed rebuild, which writes every page as 2) are
    rebuilt with a new 256 px thumbnail: page 0's pixels and tags as they were. A copy of the
    scanner TIFF whose preview holds an ICC profile is refused (ERROR, byte for byte)."""
    section(f"C20: mode 8 --generate-thumbnail on real files [{CURRENT_LANE}]")
    cams = sorted(p for p in (fixtures / "TIFF_camera_thumb").glob("*")
                  if p.suffix.lower() in (".tif", ".tiff"))
    if not cams:
        skips.append(f"C20 skipped [{CURRENT_LANE}]: no TIFF_camera_thumb folder under the fixtures")
        return
    build = LANE_DIR / "c20_build"
    cam = uncompressed(cams[0], build / "cam.tif")
    c1 = uncompressed(A1, build / "c1.tif")
    r = _exe(["exiftool", "-q", "-overwrite_original", "-IFD1:SubfileType#=1", str(c1)])
    check("C20: the Capture One copy's page 1 marked REDUCEDIMAGE again",
          r.returncode == 0 and subfiletype_by_ifd(c1).get(1) == 1, str(subfiletype_by_ifd(c1)))
    folder = LANE_DIR / "c20 伊豆沼 [x] 100%off"
    files = [cp(cam, folder / cams[0].name.replace(".TIF", ".tif")),
             cp(c1, folder / ("c1 " + A1.name))]
    refs = {f.name: cp(f, LANE_DIR / "c20_ref" / f.name) for f in files}
    size = convert_tiff._backend_default("compress_tiff_zip.py", "thumb_size")
    rc, out = run("c20_thumbs", "compress_tiff_zip.py",
                  ["--mode", "8", "--input-dir", str(folder), "--generate-thumbnail",
                   "--staging-dir", str(LANE_DIR / "c20_stage")])
    check("C20: rc == 0", rc == 0, f"rc={rc}")
    for f in files:
        ref = refs[f.name]
        check(f"C20: {f.name}: OK [thumb replaced]",
              f"(Uncompressed -> ZIP) [thumb replaced] | {f.name}" in out)
        comp = _exif_stdin(f, "-s3", "-IFD0:Compression").strip()
        check(f"C20: {f.name}: compressed", comp in ("Deflate", "Adobe Deflate"), comp)
        check(f"C20: {f.name}: page 1 is a new {size} px REDUCEDIMAGE thumbnail",
              tw.thumbnail_page_problem(str(f), size) == "",
              tw.thumbnail_page_problem(str(f), size))
        # tifffile, not magick: a "[0]" spec under "[x] 100%off" is another name to magick
        check(f"C20: {f.name}: page 0 samples equal (tifffile)",
              _page0_samples(ref) == _page0_samples(f))
        diff = tw.tiff_metadata_diff(str(ref), str(f), thumb_page=True)
        check(f"C20: {f.name}: tiff_metadata_diff(source, output, thumb_page) is empty",
              diff == [], "; ".join(diff)[:300])
    if tiff_scan is None:
        skips.append(f"C20 refusal skipped [{CURRENT_LANE}]: no tiff_scan folder")
        return
    refused = LANE_DIR / "c20 refused 伊豆沼 [x]"
    scan = cp(tiff_scan, refused / tiff_scan.name)
    before = md5(scan)
    rc, out = run("c20_refused", "compress_tiff_zip.py",
                  ["--mode", "8", "--input-dir", str(refused), "--generate-thumbnail",
                   "--staging-dir", str(LANE_DIR / "c20_stage_refused")])
    check("C20: the scan with an ICC preview: rc == 1", rc == 1, f"rc={rc}")
    check("C20: the scan: ERROR, would drop page 1 (its ICC, 34675)",
          f"ERROR (--generate-thumbnail refused) | {scan.name} | would drop page 1 (" in out
          and "tags 34675): not a thumbnail" in out)
    check("C20: the scan byte for byte, nothing else in its folder",
          md5(scan) == before and sorted(p.name for p in refused.iterdir()) == [scan.name],
          str(sorted(p.name for p in refused.iterdir())))


#: C21 (audit round 56): the scans it makes padded, below TIFF_scans_varied: a SilverFast scan of three
#: 16-bit pages (image, preview, infrared), and a plain gray and a plain RGB one.
C21_SCAN = "rgb16_sfproft_linear__0005.tif"
C21_PLAIN = ("gray16_epsongray18__fomapan400008.tif", "rgb16_epsonrgb18__img012.tif")


def make_padded(p, pages=None):
    """The 16-bit samples of an uncompressed TIFF made 8-bit data stretched to 16 bits, in place: the
    high byte of each over its low one, in its strips alone. `pages`: only these. Everything else of
    the real file stays as its program wrote it."""
    raw = tw.tiffraw
    s = raw.read_structure(str(p))
    with open(p, "r+b") as f:
        for i, page in enumerate(s.pages):
            tag = {c: raw.numbers(page.tags[c], s.byteorder) for c in (258, 259, 273, 279)
                   if c in page.tags}
            if set(tag[258]) != {16} or (pages is not None and i not in pages):
                continue
            assert tag.get(259, (1,))[0] == 1, f"{p}: page {i} is compressed"
            low, high = (0, 1) if s.byteorder == "<" else (1, 0)
            for at, size in zip(tag[273], tag[279]):
                for start in range(at, at + size, 1 << 24):
                    f.seek(start)
                    data = bytearray(f.read(min(1 << 24, at + size - start)))
                    data[low::2] = data[high::2]
                    f.seek(start)
                    f.write(data)
    return p


def _every_sample_in_8_bits(old, new):
    """Each page of `new` holds `old`'s samples in 8 bits: v * 257, or the same 8 bits (tifffile,
    independent of ImageMagick and of the project)."""
    tifffile = importlib.import_module("tifffile")
    with tifffile.TiffFile(str(old)) as a, tifffile.TiffFile(str(new)) as b:
        if len(a.pages) != len(b.pages):
            return False
        for p, q in zip(a.pages, b.pages):
            x, y = p.asarray(), q.asarray()
            if x.shape != y.shape or str(y.dtype) != "uint8" \
                    or not (x == (y.astype("uint16") * 257 if x.dtype.itemsize == 2 else y)).all():
                return False
    return True


def c21(fixtures, A1):
    """Audit round 56: Diagnose (menu 7) and its padded conversion on real files made padded in place:
    a Capture One export with its thumbnail page (read-only, `.TIF`), a three-page SilverFast scan with
    its preview and its infrared page, a gray scan stored with the predictor, an RGB one; and what must
    be refused: the export as it is, and the scan whose infrared page is real. In a folder and under
    names with Japanese, [ ], { }, a space and %. Then Delete OLD_TIFFs, with the originals where it
    looks for them, lets every one go."""
    section(f"C21: padded TIFFs to 8 bits [{CURRENT_LANE}]")
    varied = fixtures / "TIFF_scans_varied"
    missing = [n for n in (C21_SCAN, *C21_PLAIN) if not (varied / n).is_file()]
    if missing:
        skips.append(f"C21 skipped [{CURRENT_LANE}]: TIFF_scans_varied lacks {', '.join(missing)}")
        return
    folder = LANE_DIR / "c21 伊豆沼 [FINAL] {1,2} 100%off"
    build = LANE_DIR / "c21_build"
    export = uncompressed(A1, build / "export.tif")
    gray = make_padded(cp(varied / C21_PLAIN[0], build / "gray.tif"))
    r = _exe(["magick", gray, "-compress", "zip", "-define", "tiff:predictor=2", build / "gray_p.tif"])
    scan = [v.verdict for v in tw.tiffraw.sample_scan(str(build / "gray_p.tif"))] if not r.returncode else []
    check("C21: the gray scan is stored with the predictor", scan == ["candidate"], str(scan))
    good = [make_padded(cp(export, folder / "a [1] 50%off.TIF")),
            make_padded(cp(varied / C21_SCAN, folder / "scan {1,2} (2).tif")),
            cp(build / "gray_p.tif", folder / "0014_14 (2) [FINAL].tiff"),
            make_padded(cp(varied / C21_PLAIN[1], folder / "夏 100%d.tif"))]
    bad = [cp(export, folder / "real [2].tif"),
           make_padded(cp(varied / C21_SCAN, folder / "real infrared {3}.tif"), pages=(0, 1))]
    refs = {f: cp(f, LANE_DIR / "c21_ref" / f.name) for f in good}
    sums = {f: md5(f) for f in (*good, *bad)}
    os.chmod(good[0], 0o444)
    asked, buf = [], io.StringIO()

    def answer(prompt=""):
        asked.append(prompt)
        if "Compress padded files" in prompt:
            return "y"
        return "2" if "Workers" in prompt and CURRENT_LANE == "parallel" else \
            "1" if "Workers" in prompt else ""
    old = (convert_tiff.step_folder, convert_tiff.RICH_AVAILABLE, builtins.input)
    t = time.time()
    try:
        convert_tiff.step_folder = lambda cfg, *a, **k: folder
        convert_tiff.RICH_AVAILABLE, builtins.input = False, answer
        convert_tiff.DIAGNOSE_CACHE, cache = False, convert_tiff.DIAGNOSE_CACHE
        with redirect_stdout(buf):
            convert_tiff.run_diagnose_tiffs(SimpleNamespace(config=convert_tiff.ToolConfig(),
                                                            save_config=lambda: None))
    finally:
        convert_tiff.step_folder, convert_tiff.RICH_AVAILABLE, builtins.input = old
        convert_tiff.DIAGNOSE_CACHE = cache
    out = buf.getvalue()
    (LOGS / f"{CURRENT_LANE}__c21.log").write_text(out + "\nPROMPTS:\n" + "\n".join(asked), encoding="utf-8")
    print(f"   [c21] {time.time() - t:.0f}s", flush=True)
    check("C21: 4 padded, 1 partly padded, 1 real", "Compressing 4 file(s)" in out
          and "partly padded: pages 0 and 1 padded, page 2 real 16-bit" in out
          and re.search(r"\] real 16-bit .*real \[2\]\.tif", out) is not None)
    for f in good:
        backup = f.parent / "OLD_PADDED" / f.name
        check(f"C21: {f.name}: converted, the original whole in OLD_PADDED",
              backup.is_file() and md5(backup) == sums[f] and md5(f) != sums[f])
        check(f"C21: {f.name}: every sample of every page (tifffile)", _every_sample_in_8_bits(refs[f], f))
        diff = tw.tiff_metadata_diff(str(refs[f]), str(f), may_change=tw.PADDED_MAY_CHANGE)
        check(f"C21: {f.name}: every tag kept", diff == [], "; ".join(diff)[:300])
    check("C21: the original keeps its read-only mark and its spelling",
          not os.access(folder / "OLD_PADDED" / good[0].name, os.W_OK)
          and good[0].name in os.listdir(folder))
    markers = [[p.get(254) for p in tw.tiffraw.page_numbers(str(f), (254,))] for f in (refs[good[1]], good[1])]
    check("C21: the scan's three page markers kept", markers[0] == markers[1] == [[0], [1], [4]], str(markers))
    for f in bad:
        check(f"C21: {f.name}: left as it was", md5(f) == sums[f])
    left = sorted(p.name for p in folder.iterdir() if p.is_file())
    check("C21: nothing is left beside the photos", left == sorted(f.name for f in sums), str(left))
    # the conversion by itself, on the two it must never touch (an old verdict may name them)
    buf, rich = io.StringIO(), convert_tiff.RICH_AVAILABLE
    convert_tiff.RICH_AVAILABLE = False
    with redirect_stdout(buf):
        done = convert_tiff._compress_padded_files(bad, None, 2, SimpleNamespace(config=convert_tiff.ToolConfig()))
    convert_tiff.RICH_AVAILABLE = rich
    said = buf.getvalue()
    check("C21: the conversion refuses a real photo and a real infrared page before it writes",
          done == {"converted": 0, "failed": []} and "page 0 holds real 16-bit data" in said
          and "page 2 holds real 16-bit data" in said and all(md5(f) == sums[f] for f in bad)
          and sorted(p.name for p in folder.iterdir() if p.is_file()) == left, said[-300:])
    os.rename(folder / "OLD_PADDED", folder / "OLD_TIFFs")
    ok = _wizard(convert_tiff.run_purge_old_tiffs, folder, "c21_purge")
    kept = sorted(p.name for p in (folder / "OLD_TIFFs").rglob("*") if p.is_file()) \
        if (folder / "OLD_TIFFs").is_dir() else []
    check("C21: Delete OLD_TIFFs lets the four originals go", ok is True and kept == [], str(kept))
    check("C21: and leaves the photos", all(f.is_file() for f in sums))


def run_checks_for_lane(lane, fixtures, A1, A2, raw_scan, tiff_scan):
    global CURRENT_LANE, LANE_DIR, LOGS
    CURRENT_LANE = lane
    LANE_DIR = SCRATCH / lane
    LANE_DIR.mkdir(parents=True, exist_ok=True)
    LOGS = SCRATCH / "_logs"
    LOGS.mkdir(parents=True, exist_ok=True)

    c1(A1, A2)
    c2(A1, A2)
    c3(A1, A2)
    c4(A1, A2)
    c5(A1)
    if raw_scan is not None:
        c6(raw_scan)
        c7(raw_scan)
    else:
        print("\n(no raw_scan fixture: C6/C7 skipped)")
        skips.append(f"C6/C7 skipped [{lane}]: no raw_scan folder under the fixtures")
    if tiff_scan is not None:
        c8(tiff_scan)
        c19(tiff_scan)
    else:
        print("\n(no tiff_scan fixture: C8 skipped)")
        skips.append(f"C8 skipped [{lane}]: no tiff_scan folder under the fixtures")
    c9(A1)
    c10(A1)
    c11(A1, A2)
    c12(A1)
    c13(A1, A2, fixtures)
    c14(fixtures)
    c15(A1, A2)
    c16(A1, A2)
    c18(A1, A2)
    c20(fixtures, A1, tiff_scan)
    varied = fixtures / "TIFF_scans_varied"
    if all((varied / n).is_file() for n in C17_SCANS):
        c17(varied)
    else:
        print("\n(no TIFF_scans_varied fixture: C17 skipped)")
        skips.append(f"C17 skipped [{lane}]: TIFF_scans_varied lacks {', '.join(C17_SCANS)}")
    c21(fixtures, A1)


def pick_tiff16(fixtures):
    tiffs = sorted((fixtures / "TIFF16").glob("*.tif"), key=lambda p: p.name)
    if len(tiffs) < 2:
        print(f"need at least 2 TIFFs in {fixtures / 'TIFF16'}")
        sys.exit(2)
    return tiffs[0], tiffs[1]


def first_tif(folder):
    if not folder.is_dir():
        return None
    files = sorted(folder.glob("*.tif"), key=lambda p: p.name)
    return files[0] if files else None


def main():
    global SCRATCH
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--fixtures", type=Path,
                    default=(Path(os.environ["TW_FIXTURES"])
                             if os.environ.get("TW_FIXTURES") else None),
                    help="fixture folder (default: the TW_FIXTURES variable)")
    ap.add_argument("--scratch", type=Path, default=None,
                    help="scratch folder (default: <fixtures drive>\\tw_battery_<date>)")
    ap.add_argument("--keep", action="store_true", help="keep the scratch folder")
    ap.add_argument("--lanes", default="parallel,sequential",
                    help="comma-separated lanes: parallel, sequential (default: both)")
    args = ap.parse_args()
    if args.fixtures is None or not args.fixtures.is_dir():
        ap.error("pass --fixtures <folder> or set TW_FIXTURES "
                 "(see the module docstring for the layout)")

    lanes = list(dict.fromkeys(s.strip() for s in args.lanes.split(",") if s.strip()))
    if not lanes:
        ap.error("no lanes selected (--lanes)")
    for sh in lanes:
        if sh not in ("parallel", "sequential"):
            ap.error(f"unknown lane: {sh}")
    for tool in ("magick", "exiftool"):
        if shutil.which(tool) is None:
            print(f"{tool} is not on PATH")
            sys.exit(2)
    common = REPO / "tiff_workflow" / "common.py"
    if not common.is_file() or "def cli_value(" not in common.read_text(encoding="utf-8",
                                                                         errors="replace"):
        print(f"The scripts in {REPO} take the command line of v3.0.x or older; this battery "
              f"runs v3.1's. Run the battery of their release (TIFFWORKFLOW_REPO=<a checkout "
              f"of that tag>).")
        sys.exit(2)

    A1, A2 = pick_tiff16(args.fixtures)
    raw_scan = first_tif(args.fixtures / "raw_scan")
    tiff_scan = first_tif(args.fixtures / "tiff_scan")

    # One process per lane (round 45: two processes started together take 503 s against 917 s
    # for one): a run of some lanes names them in its default scratch and in its report, or the
    # two processes would share -- and the second delete -- one folder, and write one report.
    suffix = "" if set(lanes) == {"parallel", "sequential"} else "_" + "_".join(lanes)
    SCRATCH = args.scratch or (Path(args.fixtures.anchor)
                               / f"tw_battery_{time.strftime('%y%m%d_%H%M%S')}{suffix}")
    if SCRATCH.exists():
        shutil.rmtree(SCRATCH)
    SCRATCH.mkdir(parents=True)

    t0 = time.time()
    try:
        for lane in lanes:
            try:
                run_checks_for_lane(lane, args.fixtures, A1, A2, raw_scan, tiff_scan)
            except Exception as e:
                check(f"{lane}: section completed without crashing", False,
                      f"{type(e).__name__}: {e}")
    finally:
        n_ok = sum(1 for *_, ok, _ in results if ok)
        failed = [r for r in results if not r[2]]
        lines = [
            f"# Real-photo battery -- {time.strftime('%Y-%m-%d %H:%M')}", "",
            f"**{n_ok}/{len(results)} passed** in {time.time() - t0:.0f}s, "
            f"fixtures `{args.fixtures}`, lanes {', '.join(lanes)}", ""]
        if skips:
            lines += [f"Skipped: {s}" for s in skips] + [""]
        cur = None
        for sec, name, ok, d in results:
            if sec != cur:
                lines += ["", f"## {sec}", "", "| | Check | Detail |", "|---|---|---|"]
                cur = sec
            lines.append(f"| {'PASS' if ok else 'FAIL'} | {name} | {d.replace('|', '/')} |")
        report = REPO / "AI_tools" / f"{time.strftime('%y%m%d')}_battery_report{suffix}.md"
        report.parent.mkdir(exist_ok=True)
        report.write_text("\n".join(lines) + "\n", encoding="utf-8")
        print(f"\n{n_ok}/{len(results)} passed -- report: {report}")
        if failed:
            print(f"{len(failed)} FAIL(s):")
            for _sec, name, _ok, d in failed:
                print(f"  FAIL {name} - {d}")
        if not args.keep and not failed:
            shutil.rmtree(SCRATCH, ignore_errors=True)
        elif not args.keep:
            print(f"Scratch folder KEPT for inspection (a check failed): {SCRATCH}")
    sys.exit(0 if results and all(ok for *_, ok, _ in results) else 1)


if __name__ == "__main__":
    main()
