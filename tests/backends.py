"""How the tests start a backend script.

Until v2.9.1 the backends were PowerShell scripts and every end-to-end test ran under two
shells: Windows PowerShell 5.1 (one file at a time) and PowerShell 7 (`ForEach-Object
-Parallel`). The two paths were separate code, and divergence between them was the most
recurring bug class of the project. The Python backends have ONE implementation of the
per-file work; what is left of that axis is whether it runs on the caller's thread or on a
thread pool. So every end-to-end test still runs twice, once per LANE:

    parallel    the default (--workers as the script has it)
    sequential  compress: --force-sequential; copy_exif and generate_thumbnails: --workers 1
"""

import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

COMPRESS = "compress_tiff_zip.py"
COPY_EXIF = "copy_exif_to_tiff.py"
THUMBNAILS = "generate_thumbnails.py"
COMMON = "common.py"
BACKENDS = [COMPRESS, COPY_EXIF, THUMBNAILS]
#: since v3.1 a backend is a module of the package `tiff_workflow` and runs through the
#: entry point: `python convert_tiff.py <subcommand> ...`
SUBCOMMANDS = {COMPRESS: "compress", COPY_EXIF: "copy-exif", THUMBNAILS: "thumbnails"}
PACKAGE = "tiff_workflow"


def install_copy(dest):
    """A copy of the installation (convert_tiff.py and the package) in `dest`, for a test that
    edits a script or puts a settings file "next to the scripts". Returns `dest`."""
    import shutil
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    shutil.copy2(REPO / "convert_tiff.py", dest / "convert_tiff.py")
    shutil.copytree(REPO / PACKAGE, dest / PACKAGE, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__"))
    return dest


def wizard_uses_install(monkeypatch, ct, install):
    """Point the imported wizard `ct` at the installation `install` (an install_copy): the
    backends' tables it reads and the entry point its command lines run."""
    install = Path(install)
    monkeypatch.setattr(ct, "INSTALL_DIR", install)
    monkeypatch.setattr(ct, "PACKAGE_DIR", install / PACKAGE)
    monkeypatch.setattr(ct, "ENTRY", install / "convert_tiff.py")
    ct._backend_tables.cache_clear()
    return install


def stdin_bytes(kwargs):
    """What a stand-in for subprocess.run would read on stdin, from the keyword arguments it
    was called with: `input=` when given, else the bytes of the `stdin=` file (tw.run_captured
    hands exiftool's argfile over as a temp FILE since audit round 33; read from the start and
    put back where it was), else b""."""
    if kwargs.get("input") is not None:
        return kwargs["input"]
    f = kwargs.get("stdin")
    if not hasattr(f, "read"):
        return b""
    pos = f.tell()
    f.seek(0)
    data = f.read()
    f.seek(pos)
    return data


LANES = ["parallel", "sequential"]


def lane_args(lane, script, args):
    """`args` plus what makes `script` run in `lane` (nothing when the test already chose)."""
    args = [str(a) for a in args]
    if lane != "sequential":
        return args
    if Path(str(script)).name == COMPRESS:
        if "--force-sequential" in args or "--force-parallel" in args:
            return args
        return args + ["--force-sequential"]
    if "--workers" in args or any(a.startswith("--workers=") for a in args):
        return args
    return args + ["--workers", "1"]


def backend_cmd(lane, script, args):
    """The command line of one backend run: this Python, the entry point of the installation
    the script belongs to (the repo for a bare name; for a full path, the folder that holds
    its package, or the script's own folder -- an install_copy), the subcommand, the
    arguments."""
    path = Path(str(script))
    install = REPO
    if path.is_absolute():
        install = path.parent.parent if path.parent.name == PACKAGE else path.parent
    return ([sys.executable, str(install / "convert_tiff.py"), SUBCOMMANDS[path.name]]
            + lane_args(lane, script, args))


def run_backend(lane, script, args, cwd, timeout=300, env=None):
    """Run a backend as an unattended subprocess (stdin closed) and return the
    CompletedProcess. Output is decoded as UTF-8: that is what a backend writes to a pipe."""
    return subprocess.run(
        backend_cmd(lane, script, args), cwd=str(cwd), stdin=subprocess.DEVNULL,
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=timeout, env=env)


# --- a REAL "access denied" (audit round 38) ------------------------------------------------

def _user_sid():
    out = subprocess.run(["whoami", "/user", "/fo", "csv", "/nh"], capture_output=True,
                         text=True, check=True).stdout.strip()
    return out.rsplit(",", 1)[-1].strip().strip('"')


def deny_open(path):
    """Make `path` a file this user may not READ, its folder still listed: os.stat says "a file"
    and nobody can open it (audit round 53's checker, B1). Undo with allow_read, ALWAYS. ReadData
    AND Synchronize, measured: with ReadData alone magick fails and reads no other file; without
    Synchronize (which the usual "deny read", (R), takes too) it reads the glob twin. Not (R): it
    denies reading the permissions as well, and in pytest's folders (OWNER RIGHTS) icacls could
    then not take it back."""
    subprocess.run(["icacls", str(path), "/deny", f"*{_user_sid()}:(RD,S)"], capture_output=True,
                   check=True)


def deny_read(path):
    """Make `path` a file Windows refuses to describe: this user is denied ReadAttributes on it
    and ListDirectory on its folder (os.stat falls back to listing the folder when the file's
    own attributes are denied). os.stat then raises PermissionError -- WinError 5, the real
    one, not a double -- and os.path.exists says False. Undo with allow_read, ALWAYS (a
    finally): the folder cannot be listed meanwhile, and pytest cannot clean it up."""
    sid = _user_sid()
    path = Path(path)
    for target, right in ((path, "(RA)"), (path.parent, "(RD)")):
        subprocess.run(["icacls", str(target), "/deny", f"*{sid}:{right}"], capture_output=True,
                       check=True)


def allow_read(path):
    """Undo deny_read: this user's deny entries on `path` and its folder go."""
    sid = _user_sid()
    path = Path(path)
    for target in (path.parent, path):
        subprocess.run(["icacls", str(target), "/remove:d", f"*{sid}"], capture_output=True)


def fake_nothing_written_wrong(monkeypatch, ct):
    """The first question of the Delete OLD_TIFFs gate answered "nothing wrong" (tw.written_wrong,
    audit round 55: it reads the backup itself), for a test whose files are names only: a file
    that is not there is refused before the gate the test is about."""
    monkeypatch.setattr(ct.tw, "written_wrong", lambda *a, **k: "")


def fake_purge_metadata(monkeypatch, ct, diff=()):
    """The Delete OLD_TIFFs gate's metadata comparator replaced (audit round 40: its metadata
    half is tw.tiff_metadata_diff, which reads the files with tiffraw -- a test that fakes
    `subprocess.run` over placeholder bytes cannot serve it). `diff`: its answer. The sample
    layout is still read through the faked exiftool. The other way, what the copy adds
    (`_copy_additions`, the checker's M-2 of round 40), answers nothing added."""
    fake_nothing_written_wrong(monkeypatch, ct)
    monkeypatch.setattr(ct.tw, "tiff_metadata_diff", lambda *a, **k: list(diff))
    monkeypatch.setattr(ct, "_copy_additions", lambda *a, **k: [])


def fake_padded_metadata(monkeypatch, ct, metadata=True, markers=True, history=True, lost=(),
                         diff=(), calls=None):
    """The wizard's padded conversion with its metadata step replaced (audit round 39): the
    reads, the copy (tw.finish_written_tiff) and the gate (tw.tiff_metadata_diff) of the
    common module, which a test that fakes `subprocess.run` cannot serve. The answers are the
    arguments; `calls` (a list) records each step's name in order. The two steps that read the
    samples themselves (audit round 56: the proof before the write, the second witness after it)
    say yes: the files of such a test hold no samples."""
    tw = ct.tw
    monkeypatch.setattr(ct, "_prove_padded", lambda p: (ct._tiff_sample_layout(p), None))
    monkeypatch.setattr(ct, "_second_witness", lambda orig, new8: (None, ""))

    def note(name):
        if calls is not None:
            calls.append(name)

    monkeypatch.setattr(tw, "tiff_facts", lambda p, timeout=None: note("facts") or tw.TiffFacts(
        "Uncompressed", None, {}, 0, 0, (), frozenset()))
    monkeypatch.setattr(tw, "backup_tiff_metadata", lambda s, d, timeout=None: None)
    monkeypatch.setattr(tw, "padded_sample_values", lambda s, d: note("sample_values") or ())
    monkeypatch.setattr(tw, "subfile_marker_args", lambda s, t, timeout=30: [])
    monkeypatch.setattr(tw, "finish_written_tiff", lambda *a, **k: note("finish") or tw.Finished(
        metadata, markers, history, tuple(lost)))
    monkeypatch.setattr(tw, "tiff_metadata_diff", lambda *a, **k: note("diff") or list(diff))
    # the purge gate's other half (round 40, M-2) reads the files too: nothing added
    monkeypatch.setattr(ct, "_copy_additions", lambda *a, **k: [])


def is_padded_temp(path):
    """Is it the 8-bit file of the padded conversion before it lands: a staged name or a temp
    sibling (audit round 56; it was `tmp8_<id>_<name>`)?"""
    from tiff_workflow import common as tw
    return bool(tw.LEFTOVER_NAME_RE.search(Path(path).name))
