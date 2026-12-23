"""Shared code of the tiff-workflow backends (compress_tiff_zip, copy_exif_to_tiff,
generate_thumbnails, in this package): the command line, the settings overlay, the log, the
calls to ImageMagick and exiftool, the gates that decide whether a rewritten TIFF may replace
its original, and the moves that put it in place. Until v3.1 it was
tiff_workflow_common.py, next to the scripts.

Until v2.9.1 the backends were PowerShell scripts and every helper here existed in up to
four copies (three worker paths in compress_tiff_zip.ps1, two copy_exif scripts). The
behaviour is the same; there is now one copy of each.

Rules this module keeps (docs/bugs_fixed.md has the history of each):
  - exiftool reads its command line in the ANSI code page: every call sends a UTF-8
    argfile on stdin (`exiftool -@ -`, `-charset filename=utf8`).
  - exiftool expands '%' in `-tagsfromfile` and `-o`: a name with '%' goes through a
    container with a '%'-free name (backup_tiff_metadata).
  - ImageMagick expands '%' in every output name and in an input with a '[n]' page suffix
    (magick_path_spec), and picks the output channel layout from the pixels
    (magick_keep_type_args + tiff_sample_layout_kept).
  - ImageMagick reads a file name with '[ ]' or '{ }' as a pattern when a '[n]' follows it, and
    opens ANOTHER file that matches: every image it reads is a magick_input (audit round 53).
  - A gate that authorises replacing or deleting a file fails closed: a timeout, a
    non-zero exit or output that cannot be parsed is a failure.
  - The swap that replaces a file is one rename on one volume and comes last
    (move_file_replacing, move_file_into_place); a file lands where the run saw nothing only
    with a rename that never replaces (move_file_to_empty, audit round 42).
"""

import argparse
import contextlib
import ctypes
import errno
import hashlib
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta
from enum import Enum
from fractions import Fraction
from stat import S_ISREG
from typing import NamedTuple, Optional, Tuple

from . import TOOLKIT_NAME, TOOLKIT_URL, TOOLKIT_VERSION  # noqa: F401  (the backends read them here)
from . import tiffraw

#: The folder of an installation: convert_tiff.py and this package. The settings file
#: ".tiff_workflow_settings.json" is looked for here ("next to the scripts").
INSTALL_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

IS_WINDOWS = os.name == "nt"

# Peak memory of one ImageMagick process per pixel of the main page, measured on an
# 84 MP 16-bit scan (IM 7.1.2 Q16-HDRI): compare 68 B/px, conversion/decode 12.7 B/px.
# +~10% margin.
COMPARE_BYTES_PER_PIXEL = 75
CONVERT_BYTES_PER_PIXEL = 15
UNKNOWN_IMAGE_PIXELS = 150000000

# Two file shapes this toolkit writes are NOT photos, both named `*.tif`:
#   <8 hex>_<12 hex>_<name>.tif   a staged file
#   <name>.<8 hex>_<12 hex>.tif   the temp sibling of an in-place write
# A run interrupted between the write and the move leaves one behind. Matched by NAME so a
# CONCURRENT run's in-flight files are skipped too, never deleted.
LEFTOVER_NAME_RE = re.compile(
    r"^[0-9a-f]{8}_[0-9a-f]{12}_.+\.tiff?$|\.[0-9a-f]{8}_[0-9a-f]{12}\.tiff?$", re.I)


#: The two shapes of LEFTOVER_NAME_RE, each read on its own: the id and the hex of the END of a temp
#: sibling's name, and of the START of a staged one.
_LEFTOVER_TEMP_END = re.compile(r"\.([0-9a-f]{8})_([0-9a-f]{12})\.tiff?$", re.I)
_LEFTOVER_STAGED_START = re.compile(r"^([0-9a-f]{8})_([0-9a-f]{12})_.+\.tiff?$", re.I)


def _written_by_this_toolkit(m):
    """A match of one leftover shape whose id and hex are not digits only (_name_hex never writes those)."""
    return m is not None and not (m.group(1) + m.group(2)).isdigit()


def is_leftover_name(name):
    """`name` is a staged file or a temp sibling of this toolkit (LEFTOVER_NAME_RE) -- but not one whose
    id and hex are digits only: that is a photo with a date in front (`20190815_201908151430_scan.tif`;
    _name_hex never writes such a name, condition 6 of sweep_leftovers). The rule of every command that
    lists photos: compress, copy-exif, thumbnails, Diagnose (and so the padded conversion).

    The temp-sibling ending and the staged start are read each on its own (audit round 61's fix pass,
    its check's B1): the temp sibling of a dated photo, `20190815_201908151430_scan.tif.<id>_<hex>.tif`,
    also has the staged shape at its start -- the photo's own date, digits only -- and was taken for a
    photo."""
    return (_written_by_this_toolkit(_LEFTOVER_TEMP_END.search(name))
            or _written_by_this_toolkit(_LEFTOVER_STAGED_START.match(name)))

TIFF_EXT_RE = re.compile(r"^\.(tif|tiff)$", re.I)

# Where the wizard's padded conversion (Diagnose, workflow 7) keeps each 16-bit original it
# replaced with an 8-bit copy. Not a backend's own backup folder, but the backends' discovery
# skips it as compress skips OLD_TIFFs: matched as a folder name BELOW the scan root, so
# pointing a backend AT it on purpose still works (audit round 31: compress mode 8 rewrote
# the originals kept there in place, and modes 0/9/1 wrote their own output into it).
PADDED_BACKUP_DIR = "OLD_PADDED"

# The page markers that make an extra page a thumbnail, for safe_mode and --generate-thumbnail.
# MASK and PAGE are NOT in it: they are real pages (a scanner's IR channel, a second photo),
# and with the default list of tiff_has_only_subfile_pages, which has them, an RGB+IR scan
# was accepted and rewritten (audit round 9).
THUMBNAIL_PAGE_TYPES = ("REDUCEDIMAGE", "REDUCED")


# --- Command line ---------------------------------------------------

class P:
    """One command-line parameter of a backend.

    kind: "int", "float", "str", "bool" or "switch". Both yes/no kinds are --x / --no-x on
    the command line; a switch is off unless given (--dry-run), a bool has a default of its
    own (--safe-mode is on). In v3.0.0's command line a bool took a value (-SafeMode:$false)
    and a switch stood alone (-DryRun): the old reader, kept for the translation, still
    tells them apart. lo/hi: allowed range of a number. choices: allowed
    values of a string, matched without case. pattern: a regex the value must match.
    `help` is the one-line text the wizard's Script settings screen shows.

    The PARAMS table of each backend is written with literal arguments only:
    convert_tiff.py reads it with `ast`, without running the file."""

    __slots__ = ("name", "kind", "default", "lo", "hi", "choices", "pattern", "help")

    def __init__(self, name, kind, default=None, lo=None, hi=None, choices=None,
                 pattern=None, help=""):
        self.name = name
        self.kind = kind
        self.default = False if (kind == "switch" and default is None) else default
        self.lo = lo
        self.hi = hi
        self.choices = choices
        self.pattern = pattern
        self.help = help


class UsageError(Exception):
    """A command line that cannot be bound to the parameters."""


#: The exit code of a command line that cannot run as written (v3.1, T5: argparse's
#: convention): an option that does not bind, a missing --mode, two options that exclude each
#: other -- what the line alone shows, before anything is touched. 1 stays every other
#: failure, also what depends on the disk (a folder that does not exist, an --output-dir that
#: is a file); 0 is a clean run. The wizard gates a step on "not 0".
EXIT_USAGE = 2


class ToolError(Exception):
    """A tool did not do what was asked: it could not be started, it exited non-zero, or
    what it printed cannot be read. `output` is what it printed (the OSError text when it
    could not be started); `exit_code` its exit code, -1 when it could not be started, 0
    when it exited 0 and printed nothing usable.

    FAIL-CLOSED: a caller that decides whether a file may be written over or replaced
    catches it where it would have tested the exit code, and refuses -- never a pass."""

    def __init__(self, message, output="", exit_code=-1):
        super().__init__(message)
        self.output = output
        self.exit_code = exit_code


def _convert_param(p, raw):
    """The value `raw` gives `p` (int, float or str; a yes/no takes no value): checked against
    its kind, range, choices (matched without case) and pattern. The UsageError says what is
    wrong without naming the option -- each reader names it its own way ("argument --workers:
    must be from 1 to 64, got 65"; tools/legacy_args.py's old reader, "-Workers ...")."""
    if p.kind == "int":
        if not re.fullmatch(r"\s*[+-]?\d+\s*", raw):
            raise UsageError(f"needs a whole number, got '{raw}'")
        val = int(raw)
    elif p.kind == "float":
        try:
            val = float(raw)
        except ValueError:
            raise UsageError(f"needs a number, got '{raw}'") from None
        if not math.isfinite(val):
            raise UsageError(f"needs a number, got '{raw}'")
    else:
        val = raw
    if p.kind in ("int", "float"):
        if (p.lo is not None and val < p.lo) or (p.hi is not None and val > p.hi):
            raise UsageError(f"must be from {p.lo} to {p.hi}, got {raw}")
    if p.choices:
        for c in p.choices:
            if c.lower() == str(val).lower():
                return c
        raise UsageError(f"must be one of {', '.join(p.choices)}, got '{raw}'")
    if p.pattern and not re.search(p.pattern, str(val)):
        raise UsageError(f"'{raw}' is not a valid value")
    return val


def cli_name(name: str) -> str:
    """The long option of a PARAMS name: safe_mode -> --safe-mode, input_dir_file ->
    --input-dir-file (v3.1, D3; T7: the one name of an option everywhere else)."""
    return "--" + name.replace("_", "-")


def cli_switch(name: str, on: bool) -> str:
    """A yes/no on the command line: --safe-mode or --no-safe-mode."""
    return cli_name(name) if on else "--no-" + cli_name(name)[2:]


def cli_value(name: str, value) -> list:
    """An option and its value: [--input-dir, D:\\x]. A value that starts with '-' goes in one
    piece, [--exclude-folders=-old]: argparse would read it as an option of its own."""
    value = str(value)
    if value.startswith("-"):
        return [f"{cli_name(name)}={value}"]
    return [cli_name(name), value]


class _ArgParser(argparse.ArgumentParser):
    """argparse that raises UsageError instead of printing and exiting: the backend says the
    error its own way and decides the exit code."""

    def error(self, message):
        raise UsageError(message)


def _arg_type(p):
    """argparse's type for a PARAMS entry: the same checks as the old reader (range, choices
    matched without case, pattern). argparse names the option itself: "argument --workers:
    must be from 1 to 64, got 65"."""
    def convert(raw):
        try:
            return _convert_param(p, raw)
        except UsageError as e:
            raise argparse.ArgumentTypeError(str(e)) from None
    convert.__name__ = p.kind
    return convert


def _new_parser(params) -> argparse.ArgumentParser:
    """The parser of the new command line: --kebab-case, every yes/no as --x / --no-x, no
    abbreviation, names with their exact case (T6)."""
    ap = _ArgParser(add_help=False, allow_abbrev=False, argument_default=argparse.SUPPRESS)
    for p in params:
        if p.kind in ("bool", "switch"):
            ap.add_argument(cli_name(p.name), dest=p.name, action=argparse.BooleanOptionalAction,
                            help=p.help)
        else:
            ap.add_argument(cli_name(p.name), dest=p.name, type=_arg_type(p), help=p.help)
    return ap


def asks_for_help(argv) -> bool:
    """`--help` or `-h` anywhere on the command line."""
    return any(str(a) in ("--help", "-h") for a in argv)


def help_text(params, prog: str, doc: str = "") -> str:
    """What --help prints: the script's own description (its docstring) and every option with
    its default. Built apart from the parser that reads the command line, which has no --help
    of its own: the wizard binds saved command lines with that one, and it must never print
    and exit."""
    ap = argparse.ArgumentParser(prog=prog, usage=f"{prog} [options]", add_help=False,
                                 description=doc.strip(),
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    for p in params:
        yes_no = p.kind in ("bool", "switch")
        shown = ("on" if p.default else "off") if yes_no else (
            p.default if p.default not in ("", None) else "none")
        text = (f"{p.help} (default: {shown})" if p.help else f"default: {shown}").replace("%", "%%")
        if yes_no:
            ap.add_argument(cli_name(p.name), "--no-" + cli_name(p.name)[2:], action="store_true",
                            help=text)
        else:
            metavar = ("{" + ",".join(p.choices) + "}" if p.choices
                       else {"int": "N", "float": "NUMBER"}.get(p.kind, "TEXT"))
            ap.add_argument(cli_name(p.name), metavar=metavar, help=text)
    ap.add_argument("--help", "-h", action="store_true", help="this text")
    return ap.format_help()


# A word of the command line of v3.0.0: -Name, one dash and a letter -- v3.0.0 took names in
# any case, -mode too (v3.1 writes --name, and a value that starts with '-' goes as --name=value).
_OLD_FORM = re.compile(r"-[A-Za-z]")


def parse_args(argv, params):
    """Bind `argv` to `params`: ({name: value}, {names given on the command line}). The
    command line is `--kebab-case value`, `--switch` / `--no-switch` (v3.1, D3). Raises
    UsageError for anything it cannot bind; a line in the form of v3.0.0 (-Name value) is one
    of those, and the error says where its translation is (tools/legacy_args.py)."""
    argv = [str(a) for a in argv]
    try:
        given = vars(_new_parser(params).parse_args(argv))
    except UsageError as e:
        # A value that starts with '-' right after an option that takes one (--exclude-folders
        # -old) is not the line of v3.0.0: say how to write it (audit round 29).
        takes_value = {cli_name(p.name) for p in params if p.kind not in ("switch", "bool")}
        for prev, word in zip(argv, argv[1:]):
            if prev in takes_value and _OLD_FORM.match(word):
                raise UsageError(f"{e} -- a value that starts with '-' is written "
                                 f"{prev}={word}") from None
        if any(_OLD_FORM.match(a) for a in argv):
            raise UsageError(f"{e} -- the command line of v3.0.0 (-Name value) is written "
                             f"--name value since v3.1: tools/legacy_args.py translates a "
                             f"line, docs/command_line.md has the table") from None
        raise
    values = {p.name: p.default for p in params}
    values.update(given)
    return values, set(given)


# --- Settings overlay -----------------------------------------------
#
# `.tiff_workflow_settings.json` changes the settings at the top of the scripts without
# editing them. Only the names in a script's OVERLAY_SPECS are taken, each checked against its
# spec; nothing that deletes, overwrites or is chosen per run is ever in a spec table. A
# --param on the command line wins; a bad file or value changes nothing and warns.
# The wizard reads the overlay with these same functions (one copy since v3.1 phase 5): it
# plans with the values the backend will run with.

SETTINGS_OVERLAY_FILE = ".tiff_workflow_settings.json"
SETTINGS_OVERLAY_ENV = "TIFFWORKFLOW_SETTINGS"
_OVERLAY_INT_MAX = 2147483647
_OVERLAY_NAME_FORBIDDEN = '/\\:*?"<>|'


def _overlay_object_pairs(pairs):
    """json object_pairs_hook for the overlay file. audit round 28: the PowerShell readers
    refuse the WHOLE file when an object has an empty "" key or two keys that differ only
    in case (a PowerShell object cannot hold them), so the wizard planned with a value the
    backends never applied. Refuse the same files here. Exact duplicates keep the last
    value in every reader."""
    seen = {}
    for k, _v in pairs:
        if k == "":
            raise ValueError('an empty "" key')
        low = k.casefold()
        if low in seen and seen[low] != k:
            raise ValueError(f"keys that differ only in case: '{seen[low]}' and '{k}'")
        seen.setdefault(low, k)
    return dict(pairs)


def _overlay_bound(text: str):
    return None if text.strip() == "" else float(text) if "." in text else int(text)


def _overlay_value(spec: str, value):
    """`value` (from JSON) checked against an overlay spec: (True, the value to use) or
    (False, what it should have been). Grammar: int:lo:hi | float:lo:hi | intstr:lo:hi (a
    JSON int; the value used is its string) | bool | name | path? | choice:a|b|c. A bool is
    never a number; an int must fit 32 bits. The wizard (convert_tiff.py) reads the overlay
    with this same function (v3.1: until then it carried a copy), so it plans with the value
    the backend will run with."""
    kind, _, rest = spec.partition(":")
    if kind == "choice":
        options = rest.split("|")
        if isinstance(value, str) and value in options:
            return True, value
        return False, "one of " + ", ".join(options)
    if kind == "bool":
        return (True, value) if isinstance(value, bool) else (False, "true or false")
    if kind in ("int", "float", "intstr"):
        lo_t, _, hi_t = rest.partition(":")
        lo, hi = _overlay_bound(lo_t), _overlay_bound(hi_t)
        if isinstance(value, bool):
            ok = False
        elif kind == "float":
            try:
                ok = isinstance(value, (int, float)) and math.isfinite(value)
            except OverflowError:    # an int too large for a float
                ok = False
        else:
            ok = isinstance(value, int) and -_OVERLAY_INT_MAX - 1 <= value <= _OVERLAY_INT_MAX
        if ok and (lo is None or value >= lo) and (hi is None or value <= hi):
            if kind == "float":
                return True, float(value)
            return True, (str(value) if kind == "intstr" else value)
        what = "a number" if kind == "float" else "a whole number"
        if lo is not None and hi is not None:
            what += f" from {lo_t} to {hi_t}"
        elif lo is not None:
            what += f" of at least {lo_t}"
        return False, what
    if kind == "name":
        if isinstance(value, str):
            v = value.strip()
            if v and v not in (".", "..") and not any(ch in v for ch in _OVERLAY_NAME_FORBIDDEN):
                return True, v
        return False, "a folder or file name (no path separators)"
    if kind == "path?":
        if value is None:
            return True, ""
        if isinstance(value, str) and value.strip():
            return True, value.strip()
        return False, "a path, or null"
    return False, "a setting the overlay cannot change"


def overlay_checked(spec: str, value, p=None):
    """_overlay_value, then the range of the parameter `p` (its P's lo/hi) for a number: the
    overlay refuses what the command line refuses, where the file is read (audit round 34: a
    thumbnail size of 16 in the file passed "int:1:" and stopped every run of the backend with
    exit 2). The spec stays as it is; the limit's one copy is the P."""
    ok, checked = _overlay_value(spec, value)
    if not ok or p is None or p.kind not in ("int", "float") or isinstance(checked, str):
        return ok, checked
    if (p.lo is not None and checked < p.lo) or (p.hi is not None and checked > p.hi):
        what = "a whole number" if p.kind == "int" else "a number"
        if p.lo is not None and p.hi is not None:
            return False, f"{what} from {p.lo} to {p.hi}"
        if p.lo is not None:
            return False, f"{what} of at least {p.lo}"
        return False, f"{what} of at most {p.hi}"
    return ok, checked


def user_profile_dir():
    """The user's profile folder (USERPROFILE on Windows, else the home folder): where the
    settings overlay is looked for last and where compress keeps its no-gain memory."""
    return (os.environ.get("USERPROFILE") if IS_WINDOWS else None) or os.path.expanduser("~")


def settings_overlay_path(script_root):
    """The overlay file to read (it may not exist), or None when TIFFWORKFLOW_SETTINGS is
    set but blank (overlay OFF): the variable, then next to the scripts if the file is
    there, then the user profile."""
    env = os.environ.get(SETTINGS_OVERLAY_ENV)
    if env is not None:
        return env if env.strip() else None
    if script_root:
        portable = os.path.join(script_root, SETTINGS_OVERLAY_FILE)
        if os.path.isfile(portable):
            return portable
    return os.path.join(user_profile_dir(), SETTINGS_OVERLAY_FILE)


def read_settings_overlay(section, specs, script_root, params=()):
    """{"path", "values": {name: checked value}, "warnings": [text]} of `section` of the
    overlay file. NEVER raises: a file that cannot be read changes nothing and says so.
    `params`: the script's PARAMS, whose ranges a number must also be in (overlay_checked)."""
    result = {"path": "", "values": {}, "warnings": []}
    by_name = {p.name: p for p in params}
    try:
        path = settings_overlay_path(script_root)
        if path is None:
            return result
        result["path"] = path
        if not os.path.isfile(path):
            return result
        with open(path, "r", encoding="utf-8-sig") as fh:
            data = json.loads(fh.read(), object_pairs_hook=_overlay_object_pairs)
        if not isinstance(data, dict):
            raise ValueError("not a JSON object")
        sect = data.get(section)
        if sect is None:
            return result
        if not isinstance(sect, dict):
            raise ValueError(f"the '{section}' entry is not an object")
        for name, value in sect.items():
            spec = specs.get(name)
            if spec is None:
                result["warnings"].append(
                    f"{name} is not a setting the overlay can change in {section}; ignored")
                continue
            ok, checked = overlay_checked(spec, value, by_name.get(name))
            if not ok:
                result["warnings"].append(
                    f"{name} = {json.dumps(value, ensure_ascii=False)} is not valid "
                    f"({checked}); the script's value is kept")
                continue
            result["values"][name] = checked
    except Exception as e:
        result["values"] = {}
        result["warnings"] = [f"{result['path']}: not read ({e}); no setting changed"]
    return result


def apply_settings_overlay(section, specs, values, bound, script_root, params=()):
    """Apply the overlay to `values` (the parsed parameters), before anything reads one. A
    parameter given on the command line (`bound`) always beats it. `params`: the script's
    PARAMS (their ranges). Returns {"path", "applied": [names], "warnings": [text], "info": the
    line to print or ""}."""
    overlay = read_settings_overlay(section, specs, script_root, params)
    applied = []
    for name, value in overlay["values"].items():
        if name in bound or name not in values:
            continue
        values[name] = value
        applied.append(name)
    info = ""
    if applied:
        info = (f"Script settings overlay: {overlay['path']}: {len(applied)} value(s): "
                + ", ".join(sorted(applied, key=str.lower)))
    return {"path": overlay["path"], "applied": applied,
            "warnings": list(overlay["warnings"]), "info": info}


# --- Console and log ------------------------------------------------

def setup_console():
    """UTF-8 output, one line at a time, when it goes to a pipe (the wizard reads it):
    the ANSI code page turned every Japanese folder name into '?', and a block-buffered
    pipe showed nothing until the run ended. An interactive console is left alone."""
    for stream in (sys.stdout, sys.stderr):
        try:
            if stream is not None and not stream.isatty():
                stream.reconfigure(encoding="utf-8", errors="replace", line_buffering=True)
            elif stream is not None:
                stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass


def say(text=""):
    """Print one line to the console (not to the log file)."""
    try:
        print(text, flush=True)
    except (OSError, ValueError):
        pass


class RunLog:
    """`HH:MM:SS | LEVEL | message` on the console and in Logs/<script>/<timestamp>.log
    under the current folder (UTF-8)."""

    def __init__(self, script_name):
        self.dir = os.path.join(os.getcwd(), "Logs", script_name)
        os.makedirs(self.dir, exist_ok=True)
        self.path = os.path.join(self.dir, datetime.now().strftime("%Y%m%d_%H%M%S") + ".log")
        self._lock = threading.Lock()

    def __call__(self, msg="", level="INFO"):
        line = f"{datetime.now().strftime('%H:%M:%S')} | {level} | {msg}"
        with self._lock:
            say(line)
            try:
                with open(self.path, "a", encoding="utf-8", newline="") as fh:
                    fh.write(line + os.linesep)
            except OSError:
                pass


class Kind(Enum):
    """The kind of a per-file result line: its first word, as printed ("OK | ...",
    "ERROR (magick) | ...", "OK+ZIP | ...", "DRY-RUN | ..."). The three backends tally
    their lines by it (result_kind); tests/test_backend_invariants.py checks that every
    result line the backends write starts with one."""
    OK = "OK"
    SKIP = "SKIP"
    MULTI = "MULTI"
    MISS = "MISS"
    WARN = "WARN"
    DRY = "DRY"
    ERROR = "ERROR"

    @property
    def level(self):
        """The log level of a line of this kind."""
        if self is Kind.ERROR:
            return "ERROR"
        if self in (Kind.WARN, Kind.MULTI, Kind.MISS):
            return "WARN"
        return "INFO"


_KIND_WORD = re.compile(r"[A-Z]+")


def result_kind(line):
    """The Kind of a result line. A line whose first word is no Kind is an ERROR: a
    misspelt kind must end the run with exit 1, not pass uncounted."""
    m = _KIND_WORD.match(line)
    try:
        return Kind(m.group(0)) if m else Kind.ERROR
    except ValueError:
        return Kind.ERROR


def python_label():
    return "Python " + sys.version.split()[0]


# --- Paths ----------------------------------------------------------

def same_path(a, b):
    """Two paths compared the way Windows names files: without case."""
    return str(a).lower() == str(b).lower()


def norm_sep(path):
    return str(path).replace("/", "\\") if IS_WINDOWS else str(path)


def join_path(a, b):
    """`a` and `b` joined with ONE separator, whatever `b` starts with (os.path.join drops
    `a` when `b` is rooted)."""
    a = str(a)
    b = str(b)
    if not a:
        return b
    if not b:
        return a
    return a.rstrip("\\/") + os.sep + b.lstrip("\\/")


def parent_dir(path):
    """The folder a path is in; "" for a drive or share root (os.path.dirname returns the
    root itself there)."""
    p = str(path)
    stripped = p.rstrip("\\/")
    drive, tail = os.path.splitdrive(stripped)
    if not tail.strip("\\/"):
        return ""
    return os.path.dirname(stripped)


def full_path(path):
    """Absolute, normalised path ('.' and '..' resolved, one kind of separator)."""
    return os.path.abspath(str(path))


def path_units(path):
    """The length of `path` as Windows counts it for its limits: UTF-16 units. An emoji or a rare
    kanji (U+20BB7, in Japanese family names) is ONE Python character and two units, so len()
    took a 260-unit path for a 259 one (audit round 53, its checker's B1)."""
    return len(str(path).encode("utf-16-le", "surrogatepass")) // 2


class OddFolder(str):
    """The path of a folder Windows opens ANOTHER one for (audit round 63, R4). NTFS holds folders whose name
    ends in a dot or a space (they come from macOS or a share). A dot goes wherever it stands in a path:
    `roll.\\x.tif` was found and `roll\\x.tif` was compressed under its name, `OK`; the listings do not enter
    such a folder. A space goes only at the end of a whole path: `roll \\x.tif` is that photo, and only the folder
    itself, given as an input folder, is another one. An ERROR where it keeps a TIFF out of the run
    (report_unread_folders)."""


def is_odd_name(name):
    """Whether Windows opens another folder by a path with this folder's name in it: it ends in a dot."""
    return name.endswith(".") and name not in (".", "..")


def _odd_input(entry):
    """Whether the text of an --input-dir entry names a folder Windows would take for another one: asked
    before full_path, which turns `roll.` into `roll`. A space counts at the end of the whole path only, and
    only when a folder of exactly that name is there: mostly it is a slip of the typing ("A ; B")."""
    if any(is_odd_name(p) for p in re.split(r"[\\/]", entry.strip())):
        return True
    raw = entry.lstrip().rstrip("\t\r\n").rstrip("\\/")
    if not IS_WINDOWS or not raw.endswith(" "):
        return False
    head, name = os.path.split(raw)
    return bool(name.strip()) and os.path.isdir(long_path(join_path(full_path(head or "."), name)))


def input_dir_problem(entry):
    """Why an --input-dir entry resolve_input_dirs did not take cannot be used, for its ERROR line."""
    if isinstance(entry, OddFolder):
        return f"input directory not read: {_ODD_WHY}: {entry}"
    return f"input directory not found: {entry}"


_ODD_WHY = "Windows opens another folder by its name, which ends in a dot or a space"


def _folders_with_tiffs(folder):
    """`folder` and the folders below it that hold a TIFF of their own, as list_files walks them, by paths Windows
    takes as they are. One that cannot be listed counts: nobody can say that it holds none. Below a folder whose
    name ends in a space list_dirs looked itself: only that folder is asked."""
    stack = [str(folder)]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(long_path(cur)) as it:
                entries = [e for e in it if not entry_flags(e)[0]]
            if is_odd_name(os.path.basename(folder)):
                stack += [os.path.join(cur, e.name) for e in entries if e.is_dir() and not entry_flags(e)[1]]
            here = any(is_tiff_name(e.name) and not is_leftover_name(e.name) and e.is_file() for e in entries)
        except OSError:
            here = True
        if here:
            yield cur


def report_unread_folders(log, error, unreadable, roots, left_out=lambda folder: False):
    """Say which folders a listing did not read (`unreadable` of list_files / list_dirs), each once. An ERROR
    (`error(text)`: counted, so the run ends with exit 1) for a folder of an odd name (OddFolder) and for an
    input folder itself (`roots`): nothing of it was looked at, and a scheduled run said exit 0 (audit round
    63). Below an input folder one that cannot be opened stays a WARN: a drive's root always holds some.
    `left_out(folder)`: the run would not take the TIFFs of that folder anyway. An odd folder is said only when
    it, or one below it, holds a TIFF the run would have taken (63b: `papers etc.` with texts in it made every
    scheduled run a failure)."""
    for folder in sorted(set(unreadable), key=lambda f: (f.lower(), isinstance(f, OddFolder))):
        if isinstance(folder, OddFolder):
            if not all(map(left_out, _folders_with_tiffs(folder))):
                error(f"ERROR (folder not read: {_ODD_WHY} - rename it) | {folder}")
        elif any(same_path(folder, full_path(r)) for r in roots):
            error(f"ERROR (cannot read the input folder) | {folder}")
        else:
            log(f"cannot read folder (skipped): {folder}", "WARN")


def resolve_input_dirs(entries, allow_files=False):
    """The entries of --input-dir / --input-dir-file as (the ones that exist, the ones that do not, or
    whose name Windows takes for another folder's: input_dir_problem says which). Each is made absolute
    ("." or "a\\..\\b" once broke the root compare of the folder exclusion), blank ones dropped, and a
    repeated one taken ONCE -- "A;A" used to process a folder twice, and a missing folder listed twice
    was two errors in one backend and one in another. An entry must be a folder; `allow_files` also
    takes a file (generate_thumbnails: a TIFF passed directly is its own root)."""
    found, missing, seen = [], [], set()
    for entry in entries:
        if not entry.strip():
            continue
        if _odd_input(entry):
            if entry.lower() not in seen:
                seen.add(entry.lower())
                missing.append(OddFolder(entry))
            continue
        # a space before the last separator goes too: up to Python 3.10 abspath leaves it there
        entry = full_path(re.sub(r"\s+[\\/]+$", "", entry.strip()))
        if entry.lower() in seen:
            continue
        seen.add(entry.lower())
        exists = os.path.exists(entry) if allow_files else os.path.isdir(entry)
        (found if exists else missing).append(entry)
    return found, missing


def output_dir_error(path):
    """The usage error for an --output-dir that names an existing FILE, or "". Until v3.0.0
    compress ended in `FATAL (unhandled error) | FileExistsError` when it tried to make the
    folder; the answer is the same (exit code 1, nothing touched), said before anything
    starts. A relative path is checked against the current folder."""
    path = str(path).strip()
    if path and os.path.isfile(full_path(path)):
        return f"--output-dir is a file, not a folder: {full_path(path)}"
    return ""


def numbered_name(directory, stem, ext, taken):
    """<stem>_v2<ext>, _v3, ...: the first name `taken(name, path)` does not refuse.
    Returns (name, its path in `directory`)."""
    n = 2
    while True:
        name = f"{stem}_v{n}{ext}"
        path = join_path(directory, name)
        n += 1
        if not taken(name, path):
            return name, path


def long_path(path):
    """`path` behind the \\\\?\\ prefix, which lifts Windows' 260-character limit for the
    file calls of this process. For the tools the backends refuse an over-long output name
    instead: ImageMagick opens 259 characters by the plain name, and behind the prefix it reads
    a `[ ]` as a pattern (exiftool opens a longer path by its plain name)."""
    p = str(path)
    if not IS_WINDOWS or p.startswith("\\\\"):
        return p
    return "\\\\?\\" + p


def any_path(path):
    """`path` for a file call of this process whatever its length and place: as it is while Windows takes it so, else
    long_path, and a share's too (`\\\\?\\UNC\\server\\share`). For the temp sibling of a photo, 26 characters longer
    than its name."""
    p = full_path(path)
    if path_units(p) <= MAGICK_MAX_PATH:
        return p
    if IS_WINDOWS and p.startswith("\\\\") and not p.startswith(("\\\\?\\", "\\\\.\\")):
        return "\\\\?\\UNC" + p[1:]
    return long_path(p)


def segments_below(directory, root):
    """The folder segments of `directory` below `root`: [] for the root itself, None when
    it is not under it. Without case, '/' and '\\' alike, and on a separator boundary:
    "C:\\data" is also a prefix of "C:\\database", which is not below it."""
    dir_n = str(directory).replace("/", "\\").rstrip("\\")
    root_n = str(root).replace("/", "\\").rstrip("\\")
    if dir_n.lower() == root_n.lower():
        return []
    if dir_n.lower().startswith(root_n.lower() + "\\"):
        return dir_n[len(root_n) + 1:].split("\\")
    return None


def path_excluded(directory, root, names):
    """True when any folder segment BELOW `root` matches one of `names` (without case).

    Matching is relative to the scan root, never absolute: an absolute match also matched
    every folder ABOVE the one the user pointed at -- an entry that happened to match one of
    those (`Temp`, a year, the root's own name) excluded the ENTIRE run and exited 0 (audit
    round 14). Pointing the tool AT a folder named `_EXPORT` therefore works: only folders
    nested below the root are considered. A directory that is not under the root falls back
    to the whole path: in doubt, skip the file."""
    if not names:
        return False
    parts = segments_below(directory, root)
    if parts is None:
        parts = str(directory).replace("/", "\\").rstrip("\\").split("\\")
    lowered = {str(n).lower() for n in names}
    return any(seg and seg.lower() in lowered for seg in parts)


def path_included(directory, root, names):
    """--include-folders: True when `names` is empty, or when the scan root's own folder or
    a folder BELOW it is named one of `names` (without case). The root's own name counts, so
    pointing the tool AT a TIFF16 folder with --include-folders TIFF16 takes its files; the
    folders ABOVE the root never count (the reason of round 14's exclusion rule: a name the
    user did not point at must not decide a whole run). A directory that is not under the
    root is left out: in doubt, the file is not touched."""
    if not names:
        return True
    parts = segments_below(directory, root)
    if parts is None:
        return False
    root_name = str(root).replace("/", "\\").rstrip("\\").rsplit("\\", 1)[-1]
    lowered = {str(n).lower() for n in names}
    return any(seg and seg.lower() in lowered for seg in [root_name] + parts)


def resolve_output(f, mode, input_root, opt):
    """Where compress_tiff_zip writes the compressed copy of `f` (a FoundFile) in `mode`;
    None when the mode has no place for it (reported, never dropped silently). The output is
    always <stem>.tif. `opt` needs zip_subfolder_name, zip_suffix, output_dir, export_marker,
    export_tiff_subfolder and export_zip_subfolder. The wizard's manifest collision scan asks
    here too: one rule for where a mode writes (v3.1 phase 6, W-O4)."""
    parent = f.dir
    out_name = f.stem + ".tif"
    # One separator: '/' is legal on Windows, and --input-dir given that way used to defeat
    # the mode 5 prefix compare and collapse the whole tree into <root>\ZIP.
    root_p = input_root.replace("/", "\\").rstrip("\\")

    if mode in (0, 8, 9):
        return join_path(parent, out_name)
    if mode in (1, 3):
        return join_path(join_path(parent, opt["zip_subfolder_name"]), out_name)
    if mode == 2:
        return join_path(opt["output_dir"] or root_p, out_name)
    if mode == 4:
        folder = os.path.basename(parent.rstrip("\\/"))
        grandparent = parent_dir(parent)
        if not grandparent or not folder:
            return None
        suffix = opt["zip_suffix"]
        if re.search(r"_(TIFF)$", folder, re.I):
            new = re.sub(r"_(TIFF)$", lambda m: suffix, folder, flags=re.I)
        elif folder.lower() == "tiff":
            # A folder named exactly "TIFF" has no stem: the suffix rule made it "_ZIP".
            new = opt["zip_subfolder_name"]
        elif re.search(r"^(.+)(TIFF)$", folder, re.I):
            new = re.sub(r"(TIFF)$", lambda m: suffix, folder, flags=re.I)
        else:
            new = folder + suffix
        return join_path(join_path(grandparent, new), out_name)
    if mode == 5:
        grandparent = parent_dir(parent)
        # Never climb above the input root: a TIFF sitting directly in the root would land
        # in the drive root, outside the chosen tree. The prefix compare needs a separator
        # boundary: "C:\data" also prefixes "C:\database".
        if not grandparent or segments_below(grandparent, root_p) is None:
            grandparent = root_p
        return join_path(join_path(grandparent, opt["zip_subfolder_name"]), out_name)
    if mode in (6, 7):
        # The marker only counts AT/BELOW the input root: an _EXPORT folder ABOVE the
        # chosen --input-dir once rebuilt the output outside the selected tree.
        parts = segments_below(parent, root_p)
        if parts is None:
            return None
        marker = opt["export_marker"].lower()
        export_idx = -1
        tail_from = -1
        for i, seg in enumerate(parts):
            if export_idx < 0 and seg.lower() == marker:
                export_idx = i
                if mode == 6:
                    tail_from = i + 1
                    break
                continue
            # mode 7: the TIFF subfolder only counts when it sits below the marker
            if mode == 7 and export_idx >= 0 and seg.lower() == opt["export_tiff_subfolder"].lower():
                tail_from = i + 1
                break
        if export_idx < 0 or tail_from < 0:
            return None
        # Inside the _EXPORT folder the file actually came from (<root>\_EXPORT would
        # merge every job into one folder).
        export_root = join_path(root_p, "\\".join(parts[:export_idx + 1]))
        new_parent = join_path(export_root, opt["export_zip_subfolder"])
        rel = [p for p in parts[tail_from:] if p]
        if rel:
            new_parent = join_path(new_parent, "\\".join(rel))
        return join_path(new_parent, out_name)
    return None


#: A backup renamed by its writer because one of that name was already there, in the stem
#: (group "base"): compress modes 0/9 add a date stamp in OLD_TIFFs (complete_keep_original:
#: photo_20260805_101500[_1].tif), the wizard's padded conversion adds _vN in OLD_PADDED
#: (_finalize_padded: photo_v2.tif). A name of that shape is a RENAME only while its base
#: backup <base>.tif/.tiff is in the same folder (backup_base_stem): otherwise the suffix is part
#: of the photo's own name (IMG_20190815_143000.tif from a phone, portrait_v2.tif). One rule for
#: the stranded check, the wizard's Delete OLD_TIFFs and tools/move_old_backups.py (audit
#: round 34).
STAMPED_BACKUP_RE = re.compile(r"^(?P<base>.+)_\d{8}_\d{6}(?:_\d+)?$")
PADDED_RENAMED_RE = re.compile(r"^(?P<base>.+)_v\d+$")
_TIFF_EXTS = (".tif", ".tiff")


def backup_base_stem(backup_dir, stem, renamed_re):
    """The stem of the backup a renamed backup collided with -- `stem` without its rename
    suffix -- when `renamed_re` matches it AND <base>.tif or <base>.tiff is a file in
    `backup_dir`; else None."""
    m = renamed_re.match(stem)
    if not m:
        return None
    base = m.group("base")
    if any(os.path.isfile(long_path(os.path.join(backup_dir, base + e))) for e in _TIFF_EXTS):
        return base
    return None


def backup_counterparts(backup_path, renamed_re):
    """The places, in the folder above the backup folder, where the file this backup was made
    from can be, in order: the same name; for a TIFF the same stem with the other extension
    too (a .tiff source is written as .tif), then the base stem of a renamed backup
    (backup_base_stem) with both. A sidecar (not a TIFF) has only its own name."""
    backup_dir = os.path.dirname(backup_path)
    parent = os.path.dirname(backup_dir)
    name = os.path.basename(backup_path)
    stem, ext = os.path.splitext(name)
    if not TIFF_EXT_RE.match(ext):
        return [os.path.join(parent, name)]
    other = ".tiff" if ext.lower() == ".tif" else ".tif"
    places = [os.path.join(parent, name), os.path.join(parent, stem + other)]
    base = backup_base_stem(backup_dir, stem, renamed_re)
    if base:
        places += [os.path.join(parent, base + e) for e in _TIFF_EXTS]
    return places


def find_stranded_originals(root, recurse, backup_names, exclude_names):
    """Backups in OLD_TIFFs/ whose original place is EMPTY: the only copy of that image.

    Modes 0/9 once moved every original of a folder to OLD_TIFFs/ before its compressed
    copy was written; a run that died in between left those originals there with nothing in
    the parent folder, and every later run walks past them because discovery excludes
    OLD_TIFFs/ (audit round 25: 365 originals on 2026-08-03).

    A backup counts as stranded when none of its possible counterparts exists in the parent
    folder: <stem>.tif / <stem>.tiff (a .tiff source is written as .tif), and for a
    timestamped backup (<stem>_yyyyMMdd_HHmmss[_n], made when the name was taken) the same
    for the base stem -- but only when OLD_TIFFs/ also holds <base> itself: otherwise the
    stamp is part of the photo's own name (Scan_20190815_143000.tif). Returns
    [{"backup", "target"}]; target = where a restore puts it (that stem with the backup's
    extension).

    Folders only are walked, never INTO a backup folder (a nested one is a backup of a
    backup), links are not followed, and every file call goes through the long-path prefix:
    past 260 characters "no original here" was once said about a file that was there.

    The wizard's Restore asks here too (v3.1 phase 6, W-O5: its own copy walked INTO backup
    folders and would have restored OLD_TIFFs\\sub\\OLD_TIFFs\\deep.tif into OLD_TIFFs\\sub\\)."""
    found = []
    full = full_path(root)
    backup_lower = {n.lower() for n in backup_names}
    backup_dirs = []
    stack = [full]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(long_path(cur)) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir():
                    continue
            except OSError:
                continue
            plain = os.path.join(cur, e.name)
            if e.name.lower() in backup_lower:
                backup_dirs.append(plain)
                continue
            if not recurse or is_odd_name(e.name):      # (OddFolder: the listing reports it)
                continue
            if entry_flags(e)[1]:
                continue
            stack.append(plain)
    backup_dirs.sort(key=str.lower)

    for d in backup_dirs:
        parent = os.path.dirname(d)
        if exclude_names and path_excluded(parent, root, exclude_names):
            continue
        try:
            with os.scandir(long_path(d)) as it:
                names = sorted((e.name for e in it if e.is_file()), key=str.lower)
        except OSError:
            continue
        for b_name in names:
            stem, ext = os.path.splitext(b_name)
            if not TIFF_EXT_RE.match(ext):
                continue
            backup = os.path.join(d, b_name)
            present = any(os.path.isfile(long_path(c))
                          for c in backup_counterparts(backup, STAMPED_BACKUP_RE))
            if not present:
                base = backup_base_stem(d, stem, STAMPED_BACKUP_RE)
                found.append({"backup": backup,
                              "target": os.path.join(parent, (base or stem) + ext)})
    return found


def parse_folder_names(text, option, example):
    """The ';'-separated folder NAMES of a folder option (--exclude-folders,
    --include-folders), or raises UsageError for a path."""
    names = []
    for entry in str(text or "").split(";"):
        entry = entry.strip()
        if not entry:
            continue
        if "\\" in entry or "/" in entry:
            raise UsageError(
                f"{option} takes folder NAMES, not paths: '{entry}'\n"
                f"       Use a ';'-separated list of bare names, e.g. {option} \"{example}\"")
        names.append(entry)
    return names


def parse_exclude_folders(text):
    """The ';'-separated folder NAMES of --exclude-folders, or raises UsageError for a path."""
    return parse_folder_names(text, "--exclude-folders", "_EXPORT;temp")


_FILE_ATTRIBUTE_HIDDEN = 0x2
_FILE_ATTRIBUTE_REPARSE_POINT = 0x400
_IO_REPARSE_TAG_SYMLINK = 0xA000000C
_IO_REPARSE_TAG_MOUNT_POINT = 0xA0000003


class FoundFile:
    """One file of a directory listing: full path, name, folder, size and write time."""

    __slots__ = ("path", "name", "dir", "size", "mtime_ns", "input_root")

    def __init__(self, path, name, directory, size, mtime_ns):
        self.path = path
        self.name = name
        self.dir = directory
        self.size = size
        self.mtime_ns = mtime_ns
        self.input_root = None

    @property
    def stem(self):
        return os.path.splitext(self.name)[0]

    @property
    def ext(self):
        return os.path.splitext(self.name)[1]


def entry_flags(entry):
    """(hidden, link) of a directory entry. link = a symbolic link or a junction: a name
    for a folder that lives somewhere else. A OneDrive folder is a reparse point too, but
    not a link, and is walked like any other."""
    try:
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return False, False
    attrs = getattr(st, "st_file_attributes", 0)
    hidden = bool(attrs & _FILE_ATTRIBUTE_HIDDEN)
    link = entry.is_symlink()
    if not link and attrs & _FILE_ATTRIBUTE_REPARSE_POINT:
        link = getattr(st, "st_reparse_tag", 0) in (_IO_REPARSE_TAG_SYMLINK,
                                                    _IO_REPARSE_TAG_MOUNT_POINT)
    return hidden, link


def list_files(root, recurse, unreadable=None):
    """Every file in `root` (and below it with `recurse`), as FoundFile, sorted by path
    without case. Hidden files and folders are left out ($RECYCLE.BIN and System Volume
    Information at a drive root are hidden) and links to folders are not followed, like
    the directory listing the PowerShell backends used. A folder that cannot be read is
    skipped and appended to `unreadable`, and so is one that is not entered for its name (OddFolder).

    The folders are read through the long-path prefix: a file past 260 characters is
    FOUND (and then refused by name, with the length, where it cannot be processed)
    instead of its whole folder being skipped as unreadable."""
    root = full_path(root)
    found = []
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(long_path(cur)) as it:
                entries = list(it)
        except OSError:
            if unreadable is not None:
                unreadable.append(cur)
            continue
        for e in entries:
            hidden, link = entry_flags(e)
            if hidden:
                continue
            path = os.path.join(cur, e.name)
            try:
                if e.is_dir():
                    if recurse and not link:
                        if not is_odd_name(e.name):
                            stack.append(path)
                        elif unreadable is not None:
                            unreadable.append(OddFolder(path))
                    continue
                if not e.is_file():
                    continue
                st = e.stat()
            except OSError:
                continue
            found.append(FoundFile(path, e.name, cur, st.st_size, st.st_mtime_ns))
    found.sort(key=lambda f: f.path.lower())
    return found


def list_dirs(root, recurse, unreadable=None):
    """Every folder below `root` (full paths), same rules as list_files. One whose name ends in a space is
    entered, as there, but it is no answer: the caller takes each folder as an input folder, and by that path
    alone Windows opens another one (OddFolder)."""
    root = full_path(root)
    found = []
    stack = [root]
    while stack:
        cur = stack.pop()
        try:
            with os.scandir(long_path(cur)) as it:
                entries = list(it)
        except OSError:
            if unreadable is not None:
                unreadable.append(cur)
            continue
        for e in entries:
            hidden, link = entry_flags(e)
            if hidden:
                continue
            try:
                if not e.is_dir():
                    continue
            except OSError:
                continue
            path = os.path.join(cur, e.name)
            if is_odd_name(e.name):
                if unreadable is not None:
                    unreadable.append(OddFolder(path))
                continue
            if not e.name.endswith(" "):
                found.append(path)
            elif unreadable is not None:
                unreadable.append(OddFolder(path))
            if recurse and not link:
                stack.append(path)
    found.sort(key=str.lower)
    return found


def is_tiff_name(name):
    return bool(TIFF_EXT_RE.match(os.path.splitext(name)[1]))


def read_input_dir_file(path):
    """The folders of -InputDirFile: a UTF-8 text file, one folder per line (the wizard
    writes it when --input-dir would pass the command-line limit). Raises UsageError."""
    if not os.path.isfile(path):
        raise UsageError(f"--input-dir-file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8-sig") as fh:
            entries = fh.read().splitlines()
    except (OSError, UnicodeError) as e:
        raise UsageError(f"cannot read --input-dir-file: {path} ({e})") from None
    entries = [e for e in entries if e.strip()]     # resolve_input_dirs takes the spaces off
    if not entries:
        raise UsageError(f"--input-dir-file lists no folders: {path}")
    return entries


# --- Running ImageMagick and exiftool -------------------------------

_tool_paths = {}


def find_tool(name):
    """Full path of `magick` / `exiftool` on PATH, or None."""
    if name not in _tool_paths:
        path = shutil.which(name)
        if path:
            # which() appends the PATHEXT spelling (".EXE"), and ImageMagick prints the name
            # it was started under in every message
            root, ext = os.path.splitext(path)
            path = root + ext.lower()
        _tool_paths[name] = path
    return _tool_paths[name]


def missing_tools(names):
    """The display names of the tools of `names` that are not on PATH."""
    labels = {"magick": "ImageMagick (magick)", "exiftool": "exiftool"}
    return [labels.get(n, n) for n in names if not find_tool(n)]


def run_captured(cmd, timeout=None, input=None):
    """Run `cmd` and return (exit code, stdout bytes, stderr bytes), captured through temp
    FILES. capture_output=True makes communicate() start two reader threads per call on
    Windows; under memory exhaustion a thread can fail in its bootstrap before it signals
    "started", and Thread.start() then waits forever -- before the timeout is armed
    (jxl-photo, 2026-10-04: one worker hung 60 min). With files there is no thread.
    `input` (bytes) reaches stdin through a temp FILE too: from Python 3.13 subprocess writes
    `input=` from a thread whenever a timeout is given (audit round 33).
    Raises OSError when the program cannot be started and subprocess.TimeoutExpired when
    `timeout` seconds pass (the program is killed first)."""
    if input is not None and not isinstance(input, (bytes, bytearray)):
        raise TypeError("run_captured: input must be bytes")
    with contextlib.ExitStack() as files:
        out = files.enter_context(tempfile.TemporaryFile())
        err = files.enter_context(tempfile.TemporaryFile())
        inp = None
        if input is not None:
            inp = files.enter_context(tempfile.TemporaryFile())
            inp.write(input)
            inp.flush()
            inp.seek(0)
        r = subprocess.run(cmd, stdin=subprocess.DEVNULL if inp is None else inp,
                           stdout=out, stderr=err, timeout=timeout)
        out.seek(0)
        err.seek(0)
        # A real run leaves r.stdout None (the output is in the files); a stand-in for
        # subprocess.run in the wizard's tests hands its output back on the result.
        o = r.stdout if r.stdout is not None else out.read()
        e = r.stderr if r.stderr is not None else err.read()
        return r.returncode, o, e


def _text(data):
    return data.decode("utf-8", "replace").replace("\r\n", "\n")


def _lines(data):
    return [ln for ln in _text(data).split("\n")]


def one_line(text):
    """Tool output folded to one line, for a result line."""
    return " ".join(part.strip() for part in str(text).splitlines() if part.strip())


def without_paths(text, paths):
    """`text` with every one of `paths` taken out, spelled with '\\' and with '/', whatever
    the case: a tool's message is judged by what it SAYS, never by a name in it. A folder
    called "Error opening file [x]" made every copy-exif TIFF an ERROR with its EXIF already
    written (audit round 36, F2-2-07): exiftool's ordinary warning carries the path."""
    out = str(text)
    variants = set()
    for p in paths:
        if not p:
            continue
        p = str(p)
        for v in (p, full_path(p)):
            variants.add(v.replace("/", "\\"))
            variants.add(v.replace("\\", "/"))
    for v in sorted(variants, key=len, reverse=True):
        out = re.sub(re.escape(v), "", out, flags=re.I)
    return out


class MagickResult(NamedTuple):
    timed_out: bool
    exit_code: int
    lines: list


#: ImageMagick takes these in a file NAME for a pattern (never in a folder's name: 864 reads
#: measured in audit round 53). '*' and '?' are in no Windows file name.
_MAGICK_PATTERN_RE = re.compile(r"[\[\]{}*?]")
#: The longest path magick.exe opens by its plain name; past it the name is a pattern again
#: (measured: a `...[1].tif` of 260 read `...1.tif`). In path_units, never len().
MAGICK_MAX_PATH = 259


def open_problem(path):
    """Why ImageMagick cannot open this file by its plain name, in words for the user, or "" when it
    can. The one place that says it (audit round 54, round 53's r1: a photo refused for the length of
    its path or its permissions was called "possibly corrupted", which is a reason to delete it).
    The length is asked of the path as it is written too, not only of the cleaned one: `x\\..\\a[1].tif`
    of 260 is too long for ImageMagick although the file it names is not (r2). And the file is opened
    here the way ImageMagick will: one whose permissions deny reading is "there" to os.stat (audit
    round 53, its checker's B1)."""
    units = max(path_units(path), path_units(full_path(path)))
    if units > MAGICK_MAX_PATH:
        return f"its path is too long ({units} characters, Windows allows {MAGICK_MAX_PATH})"
    there = presence(path)
    if there == "absent":
        return "it is not there any more"
    if there == "other":
        return "it is not a file"
    try:
        with open(path, "rb"):
            return ""
    except PermissionError:
        return "you have no permission to read it, or another program holds it open"
    except OSError as e:
        return f"it cannot be opened ({e.strerror or e})"


def because(path):
    """` | <why>` for a result line about a file that could not be read, or "" when it opens: then
    something in the file is at fault, and the line says only what failed."""
    why = open_problem(path)
    return f" | {why}" if why else ""


def _magick_opens(path):
    """Can ImageMagick open this file by its plain name? Asked of a name with pattern characters
    only, right before magick starts."""
    return not open_problem(path)


class MagickInput(str):
    """An image ImageMagick reads: what magick_input returns. As text it is the argument for a
    name without pattern characters (the path, or `<path>[n]`); magick_probe and magick_run ask
    arguments() for what they really send."""
    path: str
    page: Optional[int]

    @property
    def is_pattern(self):
        """Would ImageMagick read the file name as a pattern?"""
        return bool(_MAGICK_PATTERN_RE.search(os.path.basename(self.path.replace("\\", "/"))))

    def arguments(self):
        """The arguments that read this file and no other. Raises ToolError when there are none."""
        if not self.is_pattern:
            return [str(self)]
        # A plain name is opened as it is written -- while magick can open it. One that is gone,
        # cannot be read, or is too long for it, is a pattern again, and magick would open a file
        # that matches.
        if not _magick_opens(self.path):
            text = (f"not read, {open_problem(self.path) or 'it did not open'}: {self.path} "
                    f"(ImageMagick would open another file that matches the [ ] or {{ }} in its name)")
            raise ToolError(text, text, -1)
        if self.page is None:
            return [self.path]
        before = ["-delete", f"0-{self.page - 1}"] if self.page else []
        return ["(", self.path, *before, "-delete", "1--1", ")"]


def magick_input(path, page=None):
    """The argument for an image ImageMagick READS: the file `path`, or its page `page` alone
    (0 = the first). Every read of a photo goes through here (audit round 53).

    `a[1].tif[0]` is a pattern to ImageMagick, and it opens `a1.tif` when that file is there: the
    [n] makes the whole argument a name that does not exist, and only a name that does exist is
    taken literally. compress --generate-thumbnail wrote `a[1].tif` from the pixels of `a1.tif`, and
    the gate compared `a1.tif` with them: OK, exit 0 (every version before 3.4.0-dev19). No escape and
    no prefix stops it, `\\\\?\\` included. So a name with pattern characters is given plain, and the
    other pages are dropped after it is read (`( a[1].tif -delete 1--1 )`): the same pixels, no
    link and no copy of the photo made; it costs the decode of those pages, for such names only.

    Only in a `magick ...` command (magick_run, magick_probe), never in `magick compare` or
    `magick identify` with a page: those take no `( )` (see _same_pixels)."""
    path = str(path)
    spec = MagickInput(path if page is None else f"{magick_path_spec(path)}[{int(page)}]")
    spec.path, spec.page = path, None if page is None else int(page)
    return spec


def _magick_args(args):
    """The command line of `args`: every MagickInput as the arguments that read that file."""
    out = []
    for a in args:
        out += a.arguments() if isinstance(a, MagickInput) else [str(a)]
    return out


def magick_probe(args, timeout=30):
    """`magick <args>` under a timeout, for the PROBES (identify, compare, decode checks):
    MagickResult(timed_out, exit_code, stdout lines). exit_code -1 means "could not
    determine" -- every caller treats it as a failure, never as success. On a timeout the
    magick process is killed. The conversions do not come through here: 30 s is right for
    a probe and far too short for writing a 500 MB scan."""
    if not timeout or timeout <= 0:
        timeout = 30
    try:
        rc, out, _err = run_captured([find_tool("magick") or "magick"] + _magick_args(args),
                                     timeout=timeout)
    except subprocess.TimeoutExpired:
        return MagickResult(True, -1, [])
    except (OSError, ToolError):        # ToolError: a name magick cannot be given
        return MagickResult(False, -1, [])
    return MagickResult(False, rc, _lines(out))


def magick_run(args):
    """`magick <args>` with no timeout, for the conversions: what it printed (stdout +
    stderr, as text). Raises ToolError, with that text as its `output`, when magick exits
    non-zero or cannot be started (exit_code -1, the OSError text as output), or when an input
    has a name it would read as a pattern and cannot open (magick_input). A
    file that cannot be opened is said first, with the reason (open_problem). A
    conversion that hangs hangs the run -- visible, interruptible and non-destructive,
    since nothing replaces an original before the gates have passed. Exit 0 is not proof
    of a file: the callers check that the output exists."""
    try:
        rc, out, err = run_captured([find_tool("magick") or "magick"] + _magick_args(args))
    except OSError as e:
        raise ToolError(f"magick could not be started: {e}", str(e), -1) from e
    text = _text(out) + _text(err)
    if rc != 0:
        for a in args:
            why = open_problem(a.path) if isinstance(a, MagickInput) else ""
            if why:
                text = f"not read, {why}: {a.path}\n{text}"
                break
        raise ToolError(f"magick exit {rc}", text, rc)
    return text


def _timeout_arg(timeout):
    """The `timeout=` to pass on: none when the caller gave none, so a call without a timeout
    is the same call as before it existed (round 39: the padded conversion passes one)."""
    return {"timeout": timeout} if timeout else {}


def exiftool(args, merge_stderr=False, check=True, timeout=None):
    """exiftool with its arguments in a UTF-8 argfile read on STDIN (`-@ -`), one argument
    per line, `-charset filename=utf8` first: its output text. exiftool reads its command
    line in the ANSI code page -- a name outside it could not be opened, and neither could
    an argfile whose own path was outside it (audit round 27). `merge_stderr` adds stderr
    to the output, for the callers whose fail-closed 'Error opening file' check reads both.

    Raises ToolError when exiftool cannot be started (exit_code -1) and, with `check`, when
    it exits non-zero (the output in the exception). `check=False` is for a batch read
    whose output is used even when one file of the batch could not be read. `timeout`
    (seconds): exiftool is killed after it and ToolError raised."""
    rc, out, err = _exiftool_process(["-charset", "filename=utf8"] + [str(a) for a in args],
                                     timeout)
    text = _text(out)
    if merge_stderr:
        text += _text(err)
    if check and rc != 0:
        raise ToolError(f"exiftool exit {rc}", text, rc)
    return text


def _exiftool_process(arg_lines, timeout=None):
    """One exiftool process, its arguments on stdin (`-@ -`, UTF-8, one per line): (exit
    code, stdout bytes, stderr bytes). Raises ToolError when it cannot be started, or when
    `timeout` seconds pass (it is killed first)."""
    data = ("\n".join(arg_lines) + "\n").encode("utf-8")
    try:
        return run_captured([find_tool("exiftool") or "exiftool", "-@", "-"], timeout=timeout,
                            input=data)
    except subprocess.TimeoutExpired as e:
        raise ToolError(f"exiftool did not finish in {timeout:.0f} s", "", -1) from e
    except OSError as e:
        raise ToolError(f"exiftool could not be started: {e}", str(e), -1) from e


class ExifResult(NamedTuple):
    status: int        # the command's own exit status; -1 when it could not be read
    output: str        # what the command printed, stdout then stderr


def exiftool_commands(commands, timeout=None):
    """Several exiftool commands in ONE process (`-execute`), each with its own exit status
    and output: [ExifResult] in command order. Starting exiftool costs ~0.15 s; a file's
    writes after a conversion are three commands that used to start it three times.

    Each command ends with `-echo3`/`-echo4` markers carrying `${status}` (exiftool 12.15 or
    later), on stdout and on stderr: what a command printed is what came before its marker
    and after the previous one, so the 'Error opening file' of one command is never read as
    another's. FAIL-CLOSED: a marker that is missing, or carries no number, gives status -1.
    Raises ToolError when exiftool cannot be started or `timeout` seconds pass."""
    tag = "{tw" + uuid.uuid4().hex[:12]
    lines = []
    for i, cmd in enumerate(commands):
        if i:
            lines.append("-execute")
        marker = f"{tag} {i} " + "${status}}"
        lines += (["-charset", "filename=utf8"] + [str(a) for a in cmd]
                  + ["-echo3", marker, "-echo4", marker])
    _rc, out, err = _exiftool_process(lines, timeout)
    streams = [_split_by_marker(_text(out), tag, len(commands)),
               _split_by_marker(_text(err), tag, len(commands))]
    results = []
    for i in range(len(commands)):
        (s_out, t_out), (s_err, t_err) = streams[0][i], streams[1][i]
        status = s_out if s_out == s_err else -1
        results.append(ExifResult(status, t_out + t_err))
    return results


def exiftool_status_problem():
    """None when exiftool reports the exit status of each command of one run -- what
    exiftool_commands, and so every write after a conversion, reads (`${status}` in -echo3,
    exiftool 12.15 or later). Else the sentence the run stops with, before any file: an
    older exiftool would make every write look failed (every file an ERROR or a WARN) although
    the writes were done. Asked once per run: one exiftool start."""
    try:
        r = exiftool_commands([["-ver"]])[0]
    except ToolError as e:
        return f"exiftool could not be started: {one_line(e.output)}"
    if r.status == 0:
        return None
    version = one_line(r.output).split(" ")[0] or "(version unknown)"
    return (f"exiftool {version} does not report the result of each command it runs; "
            f"update it to 12.15 or later (https://exiftool.org)")


def _split_by_marker(text, tag, n):
    """[(status, text)] of `n` commands from one stream of exiftool_commands."""
    parts = [(-1, "") for _ in range(n)]
    pending = []
    for line in text.split("\n"):
        m = re.fullmatch(re.escape(tag) + r" (\d+) (-?\d+)\}", line.strip())
        if m and int(m.group(1)) < n:
            parts[int(m.group(1))] = (int(m.group(2)), "".join(pending))
            pending = []
        else:
            pending.append(line + "\n")
    return parts


def magick_path_spec(path):
    """Escape '%' for the filename SPECS ImageMagick expands.

    ImageMagick reads printf-style scene specifiers in a filename spec: `50%off.tif` writes
    `500ff.tif` ('%o'), `100%dpi.tif` writes `1000pi.tif`, and on a multi-page image it
    writes ONE FILE PER PAGE. magick still exits 0. '%%' is the escape.

    WHERE THIS APPLIES, exactly:
      - EVERY output path.
      - An INPUT that carries a '[n]' page suffix -- the suffix turns the argument into a
        filename spec (magick_input does it; an input never comes here from anywhere else).
    And where it must NOT be used:
      - A PLAIN input path. There ImageMagick opens the name literally, so an escaped name
        is simply not found."""
    if not path:
        return path
    return str(path).replace("%", "%%")


def temp_path_problem():
    """"" or why no run can start with this temp folder: with a TMP of more than 260 characters Windows'
    GetTempPathW never comes back, and starting any program calls it -- every run hung without a word (audit
    round 63). Counted as Windows does (path_units), a backslash at the end included; TEMP counts only when
    TMP is not set. Asked before anything else: it starts nothing itself."""
    if not IS_WINDOWS:
        return ""
    name = "TMP" if os.environ.get("TMP") else "TEMP"
    units = path_units(os.environ.get(name) or "")
    if units <= 260:
        return ""
    return (f"ERROR: the path of the temp folder ({name}) has {units} characters, and Windows starts no program "
            f"with more than 260: set {name} to a shorter one")


def temp_file_path(suffix):
    """A new name in the temp folder (the file is not created)."""
    return os.path.join(tempfile.gettempdir(), f"tw_{uuid.uuid4().hex[:16]}{suffix}")


def metadata_container_path(*near):
    """A new name for a metadata container (`tw_<16 hex>.mie`, the shape sweep_leftovers and
    sweep_temp_files know; .mie is not a TIFF, discovery never takes it) in the first folder
    whose full path has no '%': the temp folder, then the folder of each `near` path in order.
    exiftool expands '%' in `-o` and in `-tagsfromfile`, so a container there would be
    written, or read, somewhere else. Until audit round 34 only the temp folder was tried: a
    '%' in it refused every file with a '%' in its name. None fits -> ToolError (the caller
    refuses the write, as before)."""
    folders = [tempfile.gettempdir()] + [os.path.dirname(full_path(str(n))) for n in near if n]
    for folder in folders:
        if "%" not in full_path(folder):
            return os.path.join(folder, f"tw_{uuid.uuid4().hex[:16]}.mie")
    raise ToolError("no metadata container: every folder it could go in has a '%' in its "
                    "path (" + "; ".join(folders) + ")")


def remove_quietly(path):
    """Delete a file; never raises. A read-only file is deleted too."""
    if not path:
        return
    try:
        os.remove(path)
    except FileNotFoundError:
        return
    except OSError:
        try:
            os.chmod(path, 0o666)
            os.remove(path)
        except OSError:
            pass


def remove_temp_file(path):
    """Delete a temp or staged file of THIS run and exiftool's `<path>_exiftool_tmp` of it --
    exiftool killed while it wrote that file (a Ctrl+C reaches it too) leaves that one, and only
    the sweep of a later run took it, an hour on (audit round 49, E-5). Never raises."""
    remove_quietly(path)
    if path:
        remove_quietly(f"{path}_exiftool_tmp")


def remove_file(path):
    """Delete a file, a read-only one too. Raises OSError (remove_quietly never does)."""
    try:
        os.remove(path)
    except PermissionError:
        os.chmod(path, 0o666)
        os.remove(path)


def file_size(path):
    return os.stat(path).st_size


# --- TIFF probes and gates ------------------------------------------

def _size_scaled_timeout(timeout, paths, load_factor=1.0):
    """A flat probe timeout false-failed huge scans: a full decode of a 700 MB film scan
    takes longer than 30 s (audit round 16). ~0.25 s/MB of the larger input, times the
    workers running at once (they share the disk), never below the caller's value. A file
    that cannot be read leaves the value as it is."""
    try:
        max_mb = max(os.stat(p).st_size for p in paths) / (1024 * 1024)
    except OSError:
        return timeout
    return max(timeout, int(math.ceil(max_mb * 0.25 * max(1.0, load_factor))))


class PageCount(NamedTuple):
    ok: bool
    count: int  # type: ignore[assignment]  # a field named like tuple.count; read as .count
    error: str


def tiff_page_count(path, timeout=30):
    """PageCount(ok, count, error) of a TIFF. error is "timeout", "failed" or
    "parse:<raw>" -- never silently 0. `%n` prints once per frame, so the first line of
    "%n\\n" is the only reliable form.

    `-ping` (v3.1): the pages are counted from the file's directories, without decoding a
    pixel. Without it identify decoded every page -- seconds on a large scan, half the time
    of a Copy EXIF run -- and under load a healthy file ran past the timeout and was
    reported as "possibly corrupted". The count never said anything about the pixels (the
    exit code is not read here): zip_integrity and pixel_identical do that."""
    r = magick_probe(["identify", "-ping", "-format", "%n\\n", magick_input(path)], timeout)
    if r.timed_out:
        return PageCount(False, 0, "timeout")
    lines = [ln for ln in r.lines if ln.strip()]
    if not lines:
        return PageCount(False, 0, "failed")
    val = lines[0].strip()
    if not re.fullmatch(r"[+-]?\d+", val):
        return PageCount(False, 0, "parse:" + val)
    return PageCount(True, int(val), "")


def page_count_error_line(pc, name, path, what="identify output"):
    """The ERROR result line for a page count that could not be read. `path`: the file itself -- one
    that cannot be opened is said as that, never "possibly corrupted" (audit round 54)."""
    why = open_problem(path)
    if why:
        return f"ERROR (cannot be opened) | {name} | {why}"
    if pc.error == "timeout":
        return f"ERROR (magick timeout) | {name} | possibly corrupted"
    if pc.error.startswith("parse:"):
        return f"ERROR (magick page count parse) | {name} | unexpected {what}: {pc.error[6:]}"
    return f"ERROR (magick page count failed) | {name} | possibly corrupted"


def zip_integrity(path, timeout=30, load_factor=1.0):
    """True only when the ZIP TIFF this run wrote is whole: every Deflate strip or tile of
    every page inflates to its end, its Adler-32 checked, to exactly the page's size
    (`tiffraw.check_deflate`), page 0 is one of them, AND every pixel decodes (`magick <file>
    null:`). The decode alone passed a strip damaged in its middle (audit round 37: magick
    exits 0 with other pixels; modes 0/9 landed such a copy with an OK). A page that is not
    Deflate is left to the decode. Anything unreadable, a timeout, a non-zero exit or a
    failure to run is False: this gate authorises replacing or deleting a source."""
    try:
        deflate = tiffraw.check_deflate(path)
    except (tiffraw.TiffRawError, OSError):
        return False
    if 0 not in deflate.verified:
        return False        # the main image of a file written as ZIP is not Deflate
    timeout = _size_scaled_timeout(timeout, [path], load_factor)
    r = magick_probe([magick_input(path), "null:"], timeout)
    if r.timed_out:
        return False
    return r.exit_code == 0


def _distortion_is_zero(r):
    # compare exits 1 when the images differ -- that is data, not an error. Only a timeout
    # or an undetermined/error exit code fails directly; the parsed value has the last word.
    if r.timed_out or r.exit_code < 0 or r.exit_code > 1:
        return False
    lines = [ln for ln in r.lines if ln.strip()]
    if not lines:
        return False
    try:
        val = float(lines[0].strip())
    except ValueError:
        return False
    return val == 0


def _same_pixels(src, dst, page, timeout):
    """True only when page `page` of both files holds the same pixels (RMSE 0). `magick compare`,
    and for a name ImageMagick would read as a pattern the `-compare` of a `magick` command, the
    one that takes the pages the way magick_input gives them: the same metric and the same
    figures (129 pairs side by side, audit round 53). It exits 0 also when the images differ, so
    there any other exit is a failure, never data. Unreadable fails CLOSED."""
    a, b = magick_input(src, page), magick_input(dst, page)
    answer = ["-format", "%[distortion]\n", "info:"]
    if not (a.is_pattern or b.is_pattern):
        return _distortion_is_zero(
            magick_probe(["compare", "-metric", "RMSE", a, b] + answer, timeout))
    r = magick_probe(["-quiet", a, b, "-metric", "RMSE", "-compare"] + answer, timeout)
    return r.exit_code == 0 and _distortion_is_zero(r)


def pixel_identical(src, dst, timeout=30, load_factor=1.0):
    """True only when two TIFFs hold pixel-identical data: the same page count and RMSE 0
    on every page. A decode check cannot see a truncated page, a wrong bit depth or a
    colorspace shift -- all of those still decode -- so this is the gate that authorises
    destroying the source. `magick compare A B` on multi-page files pairs pages across the
    two lists and returns nonsense, so pages are compared one by one. Anything unreadable
    fails CLOSED.

    What it cannot see (audit round 46, D-5; owner's answer Q12: documented, not changed):
      - the colour under a fully transparent pixel (alpha 0): magick's compare weighs colour
        by alpha, so two files that differ only there are "identical" (d_alpha_zero.py: 8 of 8
        layouts). No writer reaches it today: magick with magick_keep_type_args returns those
        samples bit for bit, and associated alpha that is not opaque is never rewritten
        (associated_alpha_rewritable).
      - floating-point samples moved by one unit in the last place: both sides decode through
        magick's own float. Such a file is never rewritten (layout_has_float)."""
    timeout = _size_scaled_timeout(timeout, [src, dst], load_factor)
    ps = tiff_page_count(src, timeout)
    pd = tiff_page_count(dst, timeout)
    if not ps.ok or not pd.ok:
        return False
    if ps.count != pd.count or ps.count < 1:
        return False        # no page compared is no proof (audit round 29)
    return all(_same_pixels(src, dst, i, timeout) for i in range(ps.count))


def thumb_output_matches_source(src, dst, expected_pages, timeout=30):
    """The gate for a --generate-thumbnail output: True only when the output has exactly
    `expected_pages` pages (2 with the thumbnail, 1 on the [no thumb] fallback) and its
    page 0 is PIXEL-IDENTICAL to the source's page 0. pixel_identical cannot serve: the
    thumbnail path builds a new page layout on purpose, and the thumbnail is derived data
    that is allowed to differ. Anything unreadable fails CLOSED."""
    timeout = _size_scaled_timeout(timeout, [src, dst])
    pd = tiff_page_count(dst, timeout)
    if not pd.ok:
        return False
    if expected_pages > 0 and pd.count != expected_pages:
        return False
    return _same_pixels(src, dst, 0, timeout)


def thumbnail_page_problem(path, thumb_size, marked=True):
    """"" when page 1 of a --generate-thumbnail output is the thumbnail this run wrote:
    the file has two pages, and page 1 is no larger than `thumb_size` on either side and
    (`marked`: the marker was written) carries SubfileType 1, REDUCEDIMAGE; else what is
    wrong. Read with tiffraw, not through the tools that wrote it (audit round 37): until
    then only the page COUNT and page 0 were checked, and a full-size second page passed.
    Unreadable is a problem (fail CLOSED)."""
    try:
        s = tiffraw.read_structure(path)
        if len(s.pages) != 2:
            return f"{len(s.pages)} pages"
        page = s.pages[1]
        sizes = []
        for code in (256, 257):
            tag = page.tags.get(code)
            vals = tiffraw.numbers(tag, s.byteorder) if tag is not None else None
            if not vals:
                return "page 1 has no size"
            sizes.append(int(vals[0]))
        if max(sizes) > thumb_size:
            return f"page 1 is {sizes[0]}x{sizes[1]}, larger than {thumb_size}"
        if marked:
            tag = page.tags.get(254)
            vals = tiffraw.numbers(tag, s.byteorder) if tag is not None else None
            if not vals or int(vals[0]) != 1:
                return f"page 1 SubfileType {int(vals[0]) if vals else 'absent'}, not 1"
    except (tiffraw.TiffRawError, OSError, ValueError, TypeError, IndexError) as e:
        return f"unreadable ({e})"
    return ""


def backup_tiff_metadata(src, write_dst, timeout=None):
    """Park the metadata of `src` in a temp MIE container when `src` cannot be the
    `-tagsfromfile` source itself. Returns the container's path, or None when `src` can be
    the source itself.

    Two cases need it: `write_dst` IS `src` (an in-place write destroys the original before
    the restore runs), and a '%' in `src` (exiftool expands printf codes in the
    -tagsfromfile argument: `50%off.tif` is read as `50ff.tif`, it warns and STILL EXITS 0;
    doubling the '%' does not escape it). The file operand is not expanded, so dumping FROM
    the '%' name works. The caller deletes the container.

    Where: metadata_container_path -- the temp folder, else the folder of `write_dst` (a
    staging folder before the photo's), else the folder of `src`.

    FAIL-CLOSED: raises ToolError when the container is needed and could not be written;
    the caller must refuse the write, which would strip every tag."""
    if not same_path(write_dst, src) and "%" not in str(src):
        return None
    meta = metadata_container_path(write_dst, src)
    # Audit round 36 (F2-1-08): ONE -q (the second hid every warning of the dump), the
    # values copied as numbers (`#`, as the copy itself: MaxApertureValue 2.8284 was dumped
    # as 2.8) and -unsafe (CompressedBitsPerPixel was left out of the container, so the '%'
    # route wrote less than the direct one). A warning of the dump is a failure: the
    # container may lack what it warned about -- but not exiftool's "[minor]" ones, which
    # name what it repaired ("Fixed incorrect URI for xmlns:MicrosoftPhoto": 3 of the 91 real
    # TIFFs measured), the same rule as jxl-photo's _EXIFTOOL_MINOR. The comparator
    # (tiff_metadata_diff) reads the result either way.
    try:
        out = exiftool(["-q", "-all:all#", "-unsafe", "-ExifIFD:Padding",
                        "-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet", "-o", meta, src],
                       merge_stderr=True, **_timeout_arg(timeout))
    except ToolError:
        # a failed dump can leave a PARTIAL container behind
        remove_quietly(meta)
        raise
    except Exception as e:
        remove_quietly(meta)
        raise ToolError(f"no metadata container for {src}: {e}") from e
    warning = [ln for ln in without_paths(out, [src, meta]).split("\n")
               if re.match(r"\s*(Warning|Error)\b", ln)
               and not re.match(r"\s*Warning:\s*\[minor\]", ln, re.I)]
    if warning:
        remove_quietly(meta)
        raise ToolError(f"the metadata container of {src} warned: {warning[0].strip()}", out, 0)
    if not os.path.exists(meta):
        raise ToolError(f"exiftool wrote no metadata container for {src}", out, 0)
    return meta


def exif_container(block, *near):
    """A temp file (named and placed like metadata_container_path's) that is a JPEG of nothing but the EXIF `block`:
    the source of a copy from a JPEG that holds a second EXIF which differs -- exiftool brings the values of both,
    the second over the first (audit round 63). The caller deletes it. Raises ToolError."""
    path = metadata_container_path(*near)
    parts = [block[i:i + 65527] for i in range(0, len(block), 65527)]
    try:
        with open(path, "wb") as f:
            f.write(b"\xff\xd8" + b"".join(b"\xff\xe1" + struct.pack(">H", len(p) + 8) + b"Exif\0\0" + p
                                            for p in parts) + b"\xff\xd9")
    except OSError as e:
        remove_quietly(path)
        raise ToolError(f"no metadata container: {e}", str(e)) from e
    return path


#: The IPTC times. exiftool writes each of them through IptcTime, which completes a time without
#: a zone with the zone of the COMPUTER that runs the rewrite (WriteIPTC.pl, "use local system
#: timezone by default"; no option turns it off): a Capture One export's 15:02:12 came out
#: 15:02:12+09:00 in Japan and -03:00 in Brazil, wherever the photo was taken (audit round 32).
#: ImageMagick carries the IPTC block byte for byte, so a copy that leaves these tags out keeps
#: them exactly as they were: a time without a zone stays without one (the camera recorded none),
#: one with the camera's zone keeps it (owner's decision, 15/11/2026).
IPTC_TIME_TAGS = ("TimeSent", "ReleaseTime", "ExpirationTime", "TimeCreated", "DigitalCreationTime")
IPTC_TIME_READ_ARGS = [f"-IPTC:{t}#" for t in IPTC_TIME_TAGS]
_IPTC_TIME_LINE = re.compile(r"^\[IPTC\]\s+(" + "|".join(IPTC_TIME_TAGS) + r"):\s*(.*?)\s*$")


def parse_iptc_times(out):
    """The IPTC times in what exiftool -a -G1 -s -s printed: ((tag, value), ...) sorted by tag,
    the value as exiftool converts the stored digits (15:02:12, 15:02:12+09:00); () for none."""
    found = {}
    for line in out.split("\n"):
        m = _IPTC_TIME_LINE.match(line)
        if m:
            found.setdefault(m.group(1), m.group(2))
    return tuple(sorted(found.items()))


def iptc_times(path, timeout=None):
    """The IPTC times of `path` (parse_iptc_times). Raises ToolError when exiftool fails."""
    return parse_iptc_times(exiftool(["-a", "-G1", "-s", "-s"] + IPTC_TIME_READ_ARGS + [path],
                                     **_timeout_arg(timeout)))


def iptc_times_kept_args(src_times, dst_times):
    """The exclusions that leave the IPTC times of a written file as they are: when the file
    already holds every one of them exactly as its source (ImageMagick carried the block), the
    metadata copy must not rewrite them -- exiftool would add the computer's zone to a time that
    has none. [] when the source has none, or the written file lacks or changed one: then they
    are copied as before, so a time is never lost."""
    if src_times and tuple(dst_times) == tuple(src_times):
        return [f"--IPTC:{t}" for t in IPTC_TIME_TAGS]
    return []


#: The blocks ImageMagick carries byte for byte (measured on 91 real TIFFs, audit round 36:
#: the XMP packet, every page's ICC profile and the Photoshop resources always; the IPTC
#: datasets unless the source is big-endian with the block typed LONG, which magick
#: byte-swaps). The metadata copy leaves a block OUT when the written file already holds the
#: source's -- rewritten by exiftool, the XMP lost crs:HealVersion from every Lightroom retouch
#: area, the Photoshop block an empty URL_List (F2-1-02, F2-1-12). Group name -> exclusion.
CARRIED_GROUPS = {"XMP": "--XMP:all", "ICC_Profile": "--ICC_Profile:all",
                  "IPTC": "--IPTC:all", "Photoshop": "--Photoshop:all"}


def _restore_metadata_args(tag_source, dst, keep=(), carried=(), main_pages=0):
    """The exiftool command that copies the tags of `tag_source` (the source TIFF, or the
    container backup_tiff_metadata made) onto `dst`, a TIFF magick just wrote. `keep`: the
    exclusions of the tags `dst` already holds as they must stay (iptc_times_kept_args).
    `carried`: the groups of CARRIED_GROUPS `dst` already holds exactly as the source
    (carried_groups): left out of the copy. `main_pages`: the written file's page count --
    the tags of its IFD0..IFDn are left out of the copy too (audit round 36): exiftool
    rewrites a value it reads (trailing spaces trimmed: VueScan's Model "PFXA      ",
    SilverFast's Software), so those tags are carried byte for byte by carry_missing_tags
    instead; exiftool writes only what lives outside the page directories (the EXIF, GPS and
    Interoperability directories, the blocks magick did not carry).

    BY VALUE (`-all:all#`, audit round 36, F2-1-05): copied through its printed form,
    MaxApertureValue 2.8284 came back 2.8, FocalLength 6.62 6.6, and an enumerated value
    exiftool does not know vanished (jxl-photo #684).

    ONE -q, not two: the second suppresses WARNINGS, and a warning is the only signal
    exiftool gives when the -tagsfromfile source could not be opened -- it still exits 0.
    IPTC:CodedCharacterSet is not part of -all:all: without it UTF-8 IPTC text was written
    back as Latin, every Japanese keyword a '?' (audit round 28). Not asked when the IPTC is
    left out: it would rewrite the block."""
    out = ["-q", "-overwrite_original", "-tagsfromfile", tag_source, "-all:all#"]
    out += [f"--IFD{i}:all" for i in range(main_pages)]
    out += [CARRIED_GROUPS[g] for g in CARRIED_GROUPS if g in carried]
    if "IPTC" not in carried:
        out += list(keep) + ["-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet"]
    # Windows Photos' ExifIFD:Padding is a protected tag: copied only when named (the IFD0 one
    # is carried byte for byte with the page tags). Without it the comparator refused every
    # file Windows Photos had edited (audit round 36).
    return out + ["-unsafe", "-ExifIFD:Padding", dst]


def _metadata_restored(r, paths=()):
    """Whether the restore command (an ExifResult) wrote the tags. Only 'Error opening file'
    is a failure besides the exit status: the SOURCE was never opened. A tag-less source
    legitimately reports "No writable tags set". The phrase is looked for in what exiftool
    SAID, without the command's `paths` (without_paths)."""
    return r.status == 0 and not re.search("Error opening file", without_paths(r.output, paths),
                                           re.I)


def carried_groups(src, dst):
    """The groups of CARRIED_GROUPS that `dst` (a TIFF magick wrote from `src`) already holds
    exactly as `src`, read with tiffraw: the XMP packet (tag 700 of page 0) byte for byte;
    every page's ICC profile (34675) byte for byte, page by page; the IPTC datasets (33723 of
    page 0) as a list of (record, dataset, bytes), the padding after them ignored -- or, when
    neither file has a 33723, the Photoshop block that holds the source's IPTC carried (audit
    round 47); the Photoshop resources (34377 of page 0) byte for byte. A group the source does
    not have is not in the answer (nothing to leave out), but for that IPTC. Anything that
    cannot be read: not carried -- copied as before, never lost."""
    try:
        s = tiffraw.read_structure(src)
        d = tiffraw.read_structure(dst)
    except tiffraw.TiffRawError:
        return frozenset()
    out = set()

    def raw(struct_, page, code):
        if page >= len(struct_.pages):
            return None
        t = struct_.pages[page].tags.get(code)
        return None if t is None else t.value

    for group, code in (("XMP", 700), ("Photoshop", 34377)):
        a = raw(s, 0, code)
        if a is not None and a == raw(d, 0, code):
            out.add(group)
    a = raw(s, 0, 33723)
    b = raw(d, 0, 33723)
    if a is not None and b is not None:
        try:
            if tiffraw.iptc_datasets(a) == tiffraw.iptc_datasets(b):
                out.add("IPTC")
        except tiffraw.TiffRawError:
            pass
    elif (a is None and "Photoshop" in out
          and not any(33723 in p.tags for p in s.pages)
          and (b is None or _is_photoshop_iptc_copy(b, raw(s, 0, 34377)))):
        # No IPTC tag on any page of the source, and the Photoshop block came through byte for
        # byte: the source's IPTC, if it has any, lives in that block (Sony's Edit / Exposure X
        # exports; exiftool's IPTC2) and is there exactly as it was. Copied, exiftool wrote it
        # again, added the record versions and edited the Photoshop block too (audit round 47,
        # C-2(a)). ImageMagick writes a 33723 of its own from that block: it counts only when
        # it holds exactly the block's datasets, and the copy then deletes it
        # (photoshop_iptc_copy_deletion).
        out.add("IPTC")
    icc = [(i, raw(s, i, 34675)) for i in range(len(s.pages))]
    icc = [(i, v) for i, v in icc if v is not None]
    if icc and all(raw(d, i, 34675) == v for i, v in icc):
        out.add("ICC_Profile")
    return frozenset(out)


def _is_photoshop_iptc_copy(iptc, photoshop):
    """Whether the IPTC tag value `iptc` (33723) holds exactly the datasets of the IPTC resource
    (0x0404) of the Photoshop block `photoshop` (34377): what ImageMagick writes when its source
    has its IPTC only there. Anything that cannot be read: False."""
    if photoshop is None:
        return False
    try:
        blocks = [v for rid, v in tiffraw.photoshop_resources(photoshop) if rid == 0x0404]
        return len(blocks) == 1 and tiffraw.iptc_datasets(iptc) == tiffraw.iptc_datasets(blocks[0])
    except tiffraw.TiffRawError:
        return False


def photoshop_iptc_copy_deletion(src, dst, carried):
    """["-IFD0:IPTC-NAA="] when `dst` (a TIFF magick wrote) holds on page 0 an IPTC tag its
    source never had: magick's copy of the IPTC in the source's Photoshop block, which
    carried_groups found equal to it (audit round 47, C-2(a)). Deleted in the copy's own command
    -- by its tag, never `-IPTC:all=`, which deletes the IPTC inside the Photoshop block as well.
    The same on each later page whose block came through and whose IPTC tag is its copy (audit
    round 53, round 47's m6). `src`, `dst`: tiffraw structures."""
    if "IPTC" not in carried or any(33723 in p.tags for p in src.pages):
        return []
    out = []
    for i, (sp, dp) in enumerate(zip(src.pages, dst.pages)):
        if 33723 not in dp.tags:
            continue
        block = sp.tags[34377].value if 34377 in sp.tags else None
        if i == 0 or (block is not None and 34377 in dp.tags and dp.tags[34377].value == block
                      and _is_photoshop_iptc_copy(dp.tags[33723].value, block)):
            out.append(f"-IFD{i}:IPTC-NAA=")
    return out


#: The tags the writers ADD to a file that did not have them (audit round 36, F2-1-06,
#: F2-1-08; measured on 91 real TIFFs): ImageMagick's TIFF writer stamps sRGB's
#: PrimaryChromaticities and WhitePoint on every RGB page -- false on a ProPhoto or Adobe RGB
#: master --, and exiftool, rebuilding the EXIF directory, adds ColorSpace (65535) and
#: ComponentsConfiguration, and YCbCrPositioning through the metadata container of the '%'
#: route. Each is deleted in the copy's own command, after the copy, on every page where the
#: SOURCE does not have it ("IFDn" = each page). What the source has is copied as it is.
#: ExifVersion too (audit round 47, C-4; owner's answer Q7): exiftool adds 0232 to an EXIF
#: directory that had none (Photoshop CS6, Windows Photos, SilverFast r9).
#: Not here, measured (audit round 47, C-2(b)): the IPTC record versions exiftool adds when it
#: writes the IPTC of a big-endian SilverFast scan (typed LONG, byte-swapped by magick) -- the
#: delete in the same command does not hold, exiftool 13.59 writes ApplicationRecordVersion
#: back; the purge tolerates them instead (IPTC_RECORD_VERSION_TAGS).
WRITER_INVENTED_TAGS = ("IFDn:WhitePoint", "IFDn:PrimaryChromaticities", "ExifIFD:ColorSpace",
                        "ExifIFD:ComponentsConfiguration", "IFD0:YCbCrPositioning",
                        "ExifIFD:ExifVersion")
#: What exiftool writes in the ones the purge reads (audit round 53, round 48's m4): a copy that
#: gained one of these tags with ANOTHER value (ColorSpace 1, set by hand) has been edited.
WRITER_INVENTED_VALUES = {"ExifIFD:ColorSpace": ("65535",),
                          "ExifIFD:ComponentsConfiguration": ("1 2 3 0",),
                          "ExifIFD:ExifVersion": ("0230", "0231", "0232")}
#: The version tag exiftool adds to a GPS or Interoperability directory it rebuilds and that had
#: none (2.3.0.0, 0100). Deleted from the copy like the tags above (audit round 53, round 48's m3:
#: Delete OLD_TIFFs kept the backup of every such healthy copy), but NOT ignored by the purge.
DIRECTORY_VERSION_TAGS = ("GPS:GPSVersionID", "InteropIFD:InteropVersion")


def invented_value(key, value):
    """Whether `key` of a reading is a WRITER_INVENTED_TAGS one holding a value the writers give
    it (WRITER_INVENTED_VALUES)."""
    return str(value) in WRITER_INVENTED_VALUES.get(key, ())


def invented_tag_deletions(present, pages):
    """The deletions (`-GROUP:Tag=`) of the WRITER_INVENTED_TAGS and the DIRECTORY_VERSION_TAGS
    the source does not have.
    `present`: the "Group:Tag" names the source has (tiff_facts); None = the source could not
    be read: nothing is deleted. `pages`: the written file's page count."""
    if present is None:
        return []
    out = []
    for name in WRITER_INVENTED_TAGS + DIRECTORY_VERSION_TAGS:
        group, tag = name.split(":")
        groups = [f"IFD{i}" for i in range(max(pages, 1))] if group == "IFDn" else [group]
        out += [f"-{g}:{tag}=" for g in groups if f"{g}:{tag}" not in present]
    return out


#: The page tags ImageMagick writes from its own reading of the source's value (audit round 47,
#: C-3): it reads XPosition / YPosition as an offset in whole pixels and writes that back
#: (1.2345 in at 300 dpi -> 1.2333). Code -> exiftool name.
POSITION_TAGS = {286: "XPosition", 287: "YPosition"}


def position_deletions(src, pages, thumb_page=False):
    """The deletions (`-IFDn:XPosition=`, `-IFDn:YPosition=`) of what magick wrote on each page
    of the written file where the SOURCE has the tag: the copy leaves the page tags out
    (`--IFDn:all`), and carry_missing_tags, which runs after the command, appends the source's
    bytes in their place. `src`: the source's tiffraw structure; `pages`: the written file's
    page count; with `thumb_page` only page 0 is the source's (_page_pairs)."""
    out = []
    for i in range(min(pages, 1 if thumb_page else len(src.pages))):
        out += [f"-IFD{i}:{name}=" for code, name in POSITION_TAGS.items()
                if code in src.pages[i].tags]
    return out


#: The tags of a page that describe how its pixels are STORED: a ZIP rewrite changes them on
#: purpose, so they are neither carried over (carry_missing_tags) nor compared
#: (tiff_metadata_diff). What the pixels ARE (layout, bits) is tiff_sample_layout_kept's.
STRUCTURAL_TAGS = frozenset({256, 257, 258, 259, 262, 273, 277, 278, 279, 284, 317, 322, 323,
                             324, 325})

#: What a rewrite may change in a page's tags -- the comparator (tiff_metadata_diff) does not
#: hold the written file to the source's value for these. A tag added to this list is the
#: owner's decision (audit round 36, decision 45): every other tag must come back with the
#: same value, or the rewrite is refused.
#: XPosition / YPosition (286, 287) are not on it since audit round 47 (C-3; owner's answer
#: Q6): ImageMagick rounds a source's value to whole pixels (1.2345 in at 300 dpi -> 370/300),
#: so the copy deletes the ones magick wrote where the source has them (position_deletions)
#: and carry_missing_tags puts the source's bytes back; the 0 magick writes where the source
#: had none is not compared (the comparator iterates the source's tags).
REWRITE_MAY_CHANGE = STRUCTURAL_TAGS | frozenset({
    266,            # FillOrder: ImageMagick writes 1 (the default when absent)
    297,            # PageNumber: ImageMagick writes (page, pages) on every page -- measured in
                    # audit round 47 (Q6): the 35 fixtures that have it hold exactly that, but a
                    # healthy rewrite that changes the page count changes it
                    # (--generate-thumbnail: (0, 1) -> (0, 2)), so it stays
    700,            # XMP: compared field by field from exiftool's reading (part c)
    33723,          # IPTC: compared dataset by dataset from exiftool's reading (part c)
    34377,          # Photoshop resources: compared from exiftool's reading (part c)
    34665, 34853,   # the EXIF and GPS directories: compared from exiftool's reading (part c)
    40965,          # the Interoperability directory: likewise
})
#: On a thumbnail page (a page the source marks REDUCEDIMAGE): ImageMagick adds 72 dpi and
#: Orientation 1 to a page that had none, and a camera's thumbnail page never had them.
THUMBNAIL_PAGE_MAY_CHANGE = frozenset({274, 282, 283, 296})
#: What a thumbnail page holds that is no one's data: how its pixels are stored
#: (STRUCTURAL_TAGS), what ImageMagick adds to one (THUMBNAIL_PAGE_MAY_CHANGE), its SubfileType,
#: and what a camera or a writer puts on every page it writes -- FillOrder, X/YPosition and
#: PageNumber (ImageMagick writes them too: REWRITE_MAY_CHANGE), WhitePoint and
#: PrimaryChromaticities (the page's colorimetry). The 17 camera thumbnails of the fixtures hold
#: exactly these six beyond the rest (Fuji Hyper Utility, Nikon E990, NX Studio; audit round 45).
#: A page holding any other tag -- an ICC profile, a scanner's 35244 -- holds something of its
#: own. ONE list (audit round 45, moved from the wizard): the thumbnail rule of
#: --generate-thumbnail (thumbnail_page_refusal) and the purge's removed thumbnail page read it.
THUMBNAIL_PAGE_OWN = (STRUCTURAL_TAGS | THUMBNAIL_PAGE_MAY_CHANGE
                      | frozenset({254, 266, 286, 287, 297, 318, 319}))
#: The longest side of an UNMARKED page that --generate-thumbnail may take for a camera's
#: thumbnail (owner's answer Q9, audit round 45): the cameras write 160x120 / 107x160. A
#: safety constant, never a setting.
THUMBNAIL_UNMARKED_MAX_SIDE = 512
#: What the wizard's padded conversion (16-bit padded -> 8-bit) may change besides
#: REWRITE_MAY_CHANGE (audit round 39, owner's decision 3 of 07/12/2026): the depth on purpose
#: (BitsPerSample) and the sample values that describe it -- Min/MaxSampleValue,
#: SMin/SMaxSampleValue, written for 8 bits (padded_sample_values). Passed to
#: tiff_metadata_diff as `may_change`; no other place lists them.
PADDED_MAY_CHANGE = frozenset({258, 280, 281, 340, 341})

#: Maker-note tags whose value is a FILE OFFSET (where a preview or thumbnail starts):
#: exiftool moves the data and corrects the offset on any rewrite, so it never comes back the
#: same (Nikon's PreviewImageStart 3920 -> 6786, measured on Nikon, Pentax, Olympus, Casio and
#: Ricoh notes). tiff_metadata_diff holds them to PRESENCE only -- a lost one is still a
#: difference; every other maker-note value must be equal. Owner's decision 7 (07/12/2026,
#: round 39, the checker's S-1). By name, under "MakerNotes:<maker>:" alone.
MAKER_NOTE_OFFSET_TAGS = frozenset({"PreviewImageStart", "ThumbnailOffset", "JpgFromRawStart",
                                    "OtherImageStart"})


def _page_pairs(s, d, thumb_page):
    """(source page, written page) pairs: page 0 with page 0; with a thumbnail this run made
    (`thumb_page`, the --generate-thumbnail path) nothing else -- the source's other pages were
    thumbnails it replaced (thumbnail_safe_source) --; otherwise every page in order."""
    if thumb_page:
        return [(0, 0)]
    return [(i, i) for i in range(min(len(s.pages), len(d.pages)))]


def carry_missing_tags(src, dst, thumb_page=False):
    """Append to `dst` (a TIFF this run wrote; NEVER an original) every tag a page of `src`
    has and the matching page of `dst` lacks -- the private tags of a scanner (SilverFast's
    35243/35244), PrintIM, Rating, a Software tag of an IR mask page, the explicit 0 of a
    one-page file's SubfileType -- byte for byte, with tiffraw.append_tags (audit round 36,
    F2-1-01, decision 46). The STRUCTURAL_TAGS and the pointers are not carried.

    Returns the codes that could not be carried (a pointer such as 34665 the copy did not
    write, a type-13 tag, a value too large to load, a BigTIFF output): the caller refuses the
    rewrite or warns. A source or output tiffraw cannot read returns () -- the comparator,
    which reads them again, then refuses the file (fail closed)."""
    try:
        s = tiffraw.read_structure(src)
        d = tiffraw.read_structure(dst)
    except tiffraw.TiffRawError:
        return ()
    lost = set()
    for si, di in _page_pairs(s, d, thumb_page):
        if di >= len(d.pages):
            continue
        missing = {c: t for c, t in s.pages[si].tags.items()
                   if c not in d.pages[di].tags and c not in STRUCTURAL_TAGS}
        if not missing:
            continue
        add = {}
        for code, t in missing.items():
            if code in tiffraw.POINTER_TAGS or t.type in (13, 16, 17, 18) or t.value is None:
                lost.add(code)
            else:
                add[code] = (t.type, t.count, t.value)
        if not add:
            continue
        if d.bigtiff:
            lost.update(add)
            continue
        try:
            tiffraw.append_tags(dst, di, add, s.byteorder)
        except tiffraw.TiffRawError:
            lost.update(add)
    return tuple(sorted(lost))


#: The page tags exiftool reads from the WRITTEN file to decide which maker notes it may
#: write: a maker note identified by Make (Canon, Minolta, Kodak, ...) rather than by a header
#: in the block is copied only when the destination already says the same Make/Model.
MAKER_NOTE_CONDITION_TAGS = (271, 272)


def carry_maker_note_condition(src, dst):
    """Append to `dst` (a TIFF this run wrote; NEVER an original) the Make and Model of page 0
    of `src` that its page 0 lacks, byte for byte, BEFORE the metadata copy (audit round 39).
    magick writes neither, and the copy leaves the page tags out (`--IFD0:all`, carried by
    carry_missing_tags AFTER it): exiftool then found no Make in the written file and dropped
    a Canon MakerNote with exit 0 and no warning. Nothing it cannot do raises: what is still
    missing is carried (or reported lost) by carry_missing_tags, and a maker note lost is a
    difference of tiff_metadata_diff."""
    try:
        s = tiffraw.read_structure(src)
        d = tiffraw.read_structure(dst)
    except tiffraw.TiffRawError:
        return
    if not s.pages or not d.pages or d.bigtiff:
        return
    add = {c: (t.type, t.count, t.value) for c, t in s.pages[0].tags.items()
           if c in MAKER_NOTE_CONDITION_TAGS and c not in d.pages[0].tags
           and t.value is not None and t.type not in (13, 16, 17, 18)}
    if add:
        try:
            tiffraw.append_tags(dst, 0, add, s.byteorder)
        except tiffraw.TiffRawError:
            pass


def padded_sample_values(src, dst):
    """Append to `dst` -- the 8-bit TIFF the wizard's padded conversion wrote from `src`, a
    16-bit file whose samples are 8-bit values times 257; NEVER an original -- the sample
    value tags of PADDED_MAY_CHANGE (Min/MaxSampleValue, SMin/SMaxSampleValue) each page of
    `src` has and the page of `dst` lacks, written for 8 bits: v * 255 / 65535, rounded (65535
    -> 255; a padded sample is exact). ImageMagick writes none of them, and carried as they
    are (carry_missing_tags) an 8-bit file would say its samples reach 65535 (audit round 39).
    Only a page that went from 16 to 8 bits; another page is left to carry_missing_tags. Run
    BEFORE finish_written_tiff, which then finds them there and does not carry the 16-bit ones.

    Returns the codes that could not be written (a type other than BYTE/SHORT/LONG, a BigTIFF,
    a failed append): the caller refuses the conversion. A file tiffraw cannot read returns ()
    -- the comparator reads it again and refuses (fail closed)."""
    codes = sorted(PADDED_MAY_CHANGE - STRUCTURAL_TAGS)
    try:
        s = tiffraw.read_structure(src)
        d = tiffraw.read_structure(dst)
    except tiffraw.TiffRawError:
        return ()
    lost = set()

    def bits(page, bo):
        t = page.tags.get(258)
        vals = tiffraw.numbers(t, bo) if t is not None else None
        return {int(v) for v in vals} if vals else {1}     # absent = 1 (TIFF 6.0)

    for si, di in _page_pairs(s, d, False):
        sp, dp = s.pages[si], d.pages[di]
        if bits(sp, s.byteorder) != {16} or bits(dp, d.byteorder) != {8}:
            continue
        add = {}
        for code in codes:
            t = sp.tags.get(code)
            if t is None or code in dp.tags:
                continue
            vals = tiffraw.numbers(t, s.byteorder) if t.type in (1, 3, 4) else None
            if not vals:
                lost.add(code)
                continue
            fmt = {1: "B", 3: "H", 4: "I"}[t.type]
            scaled = [int(round(int(v) * 255 / 65535)) for v in vals]
            add[code] = (t.type, t.count, struct.pack(s.byteorder + fmt * len(scaled), *scaled))
        if not add:
            continue
        if d.bigtiff:
            lost.update(add)
            continue
        try:
            tiffraw.append_tags(dst, di, add, s.byteorder)
        except tiffraw.TiffRawError:
            lost.update(add)
    return tuple(sorted(lost))


#: Relative tolerance of a number the comparator reads back: exiftool writes a RATIONAL from
#: its value (an APEX ApertureValue 6.30000074841941 comes back 6.30000002134263, jxl-photo
#: #684) and libtiff keeps a resolution as a float (105.0910813 -> 105.0910816).
_NUMBER_TOLERANCE = 1e-6
#: The ONE exiftool reading of the metadata gates (tiff_metadata_diff, the purge's
#: _copy_additions; metadata_readings). `-u` (audit round 48, C-1, owner's answer Q3): a tag
#: exiftool does not know -- in the EXIF, GPS or Interoperability directory, a maker note, an
#: IPTC dataset, a Photoshop resource, PrintIM -- is read too, so a copy that lacks it has LOST
#: it (until 3.4.0-dev14 it was invisible to both readings and a rewrite dropped it with OK).
#: `-U` (unknown binary tags too) was measured and is not used.
METADATA_READING = ("-j", "-n", "-G0:1", "-a", "-struct", "-u")
#: The family-1 groups of that reading the comparator does NOT hold the written file to (audit
#: round 48, C-5, owner's answer Q4): every other group is compared, also one this list never
#: heard of. A list of the groups to compare is how the gate went blind to the IPTC inside a
#: Photoshop block (`IPTC2`) and to PrintIM. Not compared: the page tags (`IFD0`, `IFD1`, ...,
#: and `SubIFD*`; tiffraw compares every tag of every page, part b), the ICC profiles (tiffraw,
#: byte for byte, as tag 34675), what exiftool says about the FILE (`File`, `System`: name,
#: size, dates) and computes (`Composite`), and exiftool itself (`ExifTool`: its version, its
#: warnings). A group added here is the owner's decision.
_DIFF_NOT_COMPARED = ("IFD[0-9]+", "SubIFD[0-9]*", "ICC_Profile", "ICC-.*", "File", "System",
                      "Composite", "ExifTool")
_NOT_COMPARED_RE = re.compile("|".join(f"(?:{g})" for g in _DIFF_NOT_COMPARED))
#: Inside the compared groups, what a rewrite writes on purpose: its own History entry (checked
#: apart: the source's entries, then entries of this toolkit) and the XMP toolkit's name.
_DIFF_OWN = ("XMP-xmpMM:History", "XMP-x:XMPToolkit")
#: The two IPTC datasets that hold the IIM format's version and no data of the photo (audit
#: round 41, owner's answer Q5 of 2026-12-11): exiftool adds them when it rewrites an IPTC block
#: (v3.3.0 did so for every file with IPTC; Capture One writes no EnvelopeRecordVersion). A copy
#: that only GAINED one of them has not been edited: the purge's _copy_additions ignores them,
#: in the IPTC of any block (`IPTC:`, `IPTC2:` -- the Photoshop block's --, ...;
#: is_iptc_record_version; round 48). One that was lost or changed is still
#: tiff_metadata_diff's to judge.
IPTC_RECORD_VERSION_TAGS = ("IPTC:EnvelopeRecordVersion", "IPTC:ApplicationRecordVersion")
#: exiftool's family-1 name of an IPTC block: `IPTC` (the TIFF's tag 33723), `IPTC2` (the
#: Photoshop block's, or a second block), `IPTC3`, ...
_IPTC_GROUP_RE = re.compile(r"IPTC[0-9]*")


def diff_compared(key):
    """Whether the comparator holds a key of the reading (as _diff_keys names it,
    "<group>:<tag>") to the source: in a group that is not _DIFF_NOT_COMPARED, and not what a
    rewrite writes on purpose (_DIFF_OWN). A key without a group (exiftool's "SourceFile") is
    none of the photo's."""
    group, sep, _ = key.partition(":")
    return bool(sep) and not _NOT_COMPARED_RE.fullmatch(group) and key not in _DIFF_OWN


def iptc_tag(key):
    """The IPTC dataset a key names, whatever block it was read in ("IPTC2:Caption-Abstract" ->
    "Caption-Abstract"), or None for a key that is not IPTC."""
    group, sep, tag = key.partition(":")
    return tag if sep and _IPTC_GROUP_RE.fullmatch(group) else None


def is_iptc_record_version(key):
    """An IPTC record version (IPTC_RECORD_VERSION_TAGS) in the IPTC of any block."""
    tag = iptc_tag(key)
    return tag is not None and f"IPTC:{tag}" in IPTC_RECORD_VERSION_TAGS


def metadata_readings(paths, timeout=None):
    """METADATA_READING of `paths`, ONE exiftool process per file: one dict per file, keyed as
    _diff_keys names them. Raises ToolError (exiftool failed) or ValueError (not one answer, no
    JSON, or an answer that names no tag of the file -- exiftool always gives its name and size;
    audit round 53, round 48's m5): the caller refuses -- a gate never passes on a reading it does
    not have, and an empty one for the SOURCE read as "nothing to lose".

    One process per file (audit round 49, round 48's m1): exiftool 13.59 with `-u`, given two
    files in one process -- one command or two joined by `-execute` alike -- answered for a
    Google Pixel maker note 29 keys fewer for the second file than for the first, and a file
    compared with a byte-identical copy of itself "lost" 19 tags."""
    readings = []
    for path in paths:
        data = json.loads(exiftool([*METADATA_READING, str(path)], **_timeout_arg(timeout)))
        if not isinstance(data, list) or len(data) != 1:
            raise ValueError(f"{len(data) if isinstance(data, list) else 'no'} answers for "
                             f"{path}")
        if not isinstance(data[0], dict) or not set(data[0]) - {"SourceFile"}:
            raise ValueError(f"an empty answer for {path}")
        readings.append(_diff_keys(data[0]))
    return readings


#: A whole number as exiftool prints it, and the TIFF types that hold a real number
#: (RATIONAL, SRATIONAL, FLOAT, DOUBLE): the tolerance is for those alone.
_WHOLE = re.compile(r"[+-]?\d+$")
_REAL_TYPES = frozenset({5, 10, 11, 12})


def _close(a, b):
    return a == b or abs(a - b) <= _NUMBER_TOLERANCE * max(abs(a), abs(b))


def _same_value(a, b):
    """exiftool's reading of a value in the source (`a`) and the written file (`b`): the
    same text, the same numbers (to _NUMBER_TOLERANCE, also inside a space-separated list),
    and a struct or list with every field of `a` and the same value in each -- a field whose
    value is empty ("", an empty list) carries nothing and may be missing. Two WHOLE numbers
    are the same only when equal: the tolerance is for a rational or a float read back, and
    a serial number or a counter of seven digits is not "close" to the next one."""
    if isinstance(a, dict):
        return isinstance(b, dict) and all(
            _same_value(v, b[k]) if k in b else v in ("", [], {}) for k, v in a.items())
    if isinstance(a, list):
        return isinstance(b, list) and len(a) == len(b) and all(map(_same_value, a, b))
    if a == b:
        return True
    num = (int, float)
    if isinstance(a, num) and isinstance(b, num) and not isinstance(a, bool):
        if isinstance(a, int) and isinstance(b, int):
            return False
        return _close(float(a), float(b))
    ta, tb = str(a).split(), str(b).split()
    if len(ta) != len(tb) or not ta:
        return False
    try:        # numbers only: a text that differs, also in its spaces, is another text
        pairs = [(x, y, float(x), float(y)) for x, y in zip(ta, tb)]
    except ValueError:
        return False
    return all(int(x) == int(y) if _WHOLE.match(x) and _WHOLE.match(y) else _close(fx, fy)
               for x, y, fx, fy in pairs)


def _short(value, n=60):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    return text if len(text) <= n else text[:n - 3] + "..."


def _same_tag(a, a_bo, b, b_bo):
    """Two TIFF tag values (tiffraw.Tag) as stored in files of byte orders `a_bo`, `b_bo`:
    the same bytes in the same type first (a rational n/0 is no number, and is still the
    same tag); then numbers by value (a SHORT equals a LONG of the same value, exactly; a
    rational or a float to _NUMBER_TOLERANCE), text without its trailing NULs, anything else
    byte for byte."""
    if a.value is None or b.value is None:
        return False
    if a.type == b.type and tiffraw.canonical(a, a_bo) == tiffraw.canonical(b, b_bo):
        return True
    na, nb = tiffraw.numbers(a, a_bo), tiffraw.numbers(b, b_bo)
    if na is not None and nb is not None:
        if len(na) != len(nb):
            return False
        if a.type in _REAL_TYPES or b.type in _REAL_TYPES:
            return all(_close(float(x), float(y)) for x, y in zip(na, nb))
        return na == nb
    if a.type == 2 and b.type == 2:
        return a.value.rstrip(b"\0") == b.value.rstrip(b"\0")
    return a.type == b.type and tiffraw.canonical(a, a_bo) == tiffraw.canonical(b, b_bo)


class Lost(str):
    """A sentence of tiff_metadata_diff that says the written file LOST something the source
    holds: a tag, an XMP/IPTC/EXIF value, items of a list, the History's entries. Its kind is
    decided where the sentence is made (audit round 44, fix pass B-2): a value that only READS
    "... lost" -- a title edited to "Paradise lost" -- is a change like any other. It is the
    text it says everywhere else: logged, compared and joined as a plain str."""

    __slots__ = ()


def _is_reduced(page, bo):
    t = page.tags.get(254)
    vals = tiffraw.numbers(t, bo) if t is not None else None
    return bool(vals) and int(vals[0]) & 1 == 1


# --- What copy-exif carries (audit round 63) --------------------------------------------------------
#
# ONE list holds, per tag, its place, its code (what tiffraw.exif_directories reads), its name (what exiftool
# is told) and the rule. exif_copy_plan decides with it, exif_copy_args and exif_copy_result are made from it:
# as two lists, a tag slips between them (285 did, in the round's prototype). A tag that is in no row follows
# "source".
#
#: the TIFF's stays, also its absence: it describes a picture or a file, and the JPEG's is another one
LEAVE = "leave"
#: the same, but only when the source is a RAF (its EXIF describes the preview inside it)
LEAVE_RAF = "leave of a RAF"
#: the TIFF's when it has text, else the source's; both filled and different: the TIFF's, and the line says so
OWN_TEXT = "own text"
#: the same for the stars: a 0 is none, and the two tags of them (EXIF_STARS) are one rating
OWN_STARS = "own stars"
#: the TIFF's when it has one, else the source's, without a word: it says which program wrote the file, and when
OWN_FIRST = "own first"
#: the source's replaces the TIFF's (the camera values)
SOURCE = "source"
#: the same, and a 0 of it means "unknown", as a 0/0 of any tag does: it replaces no value of the TIFF
SOURCE_0 = "source, 0 is unknown"

EXIF_COPY_TABLE = (
    # size, orientation, how the samples are stored, previews
    (LEAVE, "IFD0", {
        254: "SubfileType", 255: "OldSubfileType", 256: "ImageWidth", 257: "ImageHeight", 258: "BitsPerSample",
        259: "Compression", 262: "PhotometricInterpretation", 263: "Thresholding", 264: "CellWidth",
        265: "CellLength", 266: "FillOrder", 273: "StripOffsets", 274: "Orientation", 277: "SamplesPerPixel",
        278: "RowsPerStrip", 279: "StripByteCounts", 280: "MinSampleValue", 281: "MaxSampleValue",
        284: "PlanarConfiguration", 290: "GrayResponseUnit", 291: "GrayResponseCurve", 317: "Predictor",
        320: "ColorMap", 321: "HalftoneHints", 322: "TileWidth", 323: "TileLength", 324: "TileOffsets",
        325: "TileByteCounts", 332: "InkSet", 337: "TargetPrinter", 338: "ExtraSamples", 339: "SampleFormat",
        340: "SMinSampleValue", 341: "SMaxSampleValue", 512: "JPEGProc", 513: "ThumbnailOffset",
        514: "ThumbnailLength", 515: "JPEGRestartInterval", 517: "JPEGLosslessPredictors",
        518: "JPEGPointTransforms", 519: "JPEGQTables", 520: "JPEGDCTables", 521: "JPEGACTables",
        530: "YCbCrSubSampling", 531: "YCbCrPositioning", 52553: "JXLDistance", 52554: "JXLEffort",
        52555: "JXLDecodeSpeed"}),
    (LEAVE, "ExifIFD", {
        37121: "ComponentsConfiguration", 37122: "CompressedBitsPerPixel", 40962: "ExifImageWidth",
        40963: "ExifImageHeight"}),
    # resolution
    (LEAVE, "IFD0", {282: "XResolution", 283: "YResolution", 296: "ResolutionUnit"}),
    # colour
    (LEAVE, "IFD0", {301: "TransferFunction", 318: "WhitePoint", 319: "PrimaryChromaticities",
                     529: "YCbCrCoefficients", 532: "ReferenceBlackWhite"}),
    (LEAVE, "ExifIFD", {40961: "ColorSpace", 42240: "Gamma"}),
    # the page, and its place on a map
    (LEAVE, "IFD0", {
        285: "PageName", 286: "XPosition", 287: "YPosition", 297: "PageNumber", 33550: "PixelScale",
        33920: "IntergraphMatrix", 33922: "ModelTiePoint", 34264: "ModelTransform", 34735: "GeoTiffDirectory",
        34736: "GeoTiffDoubleParams", 34737: "GeoTiffAsciiParams", 42112: "GDALMetadata", 42113: "GDALNoData"}),
    (LEAVE_RAF, "ExifIFD", {41486: "FocalPlaneXResolution", 41487: "FocalPlaneYResolution",
                            41488: "FocalPlaneResolutionUnit"}),
    (OWN_TEXT, "IFD0", {270: "ImageDescription", 315: "Artist", 33432: "Copyright", 40091: "XPTitle",
                        40092: "XPComment", 40093: "XPAuthor", 40094: "XPKeywords", 40095: "XPSubject"}),
    (OWN_TEXT, "ExifIFD", {37510: "UserComment"}),
    (OWN_FIRST, "IFD0", {11: "ProcessingSoftware", 269: "DocumentName", 305: "Software", 306: "ModifyDate",
                         316: "HostComputer"}),
    (OWN_FIRST, "ExifIFD", {42042: "RAWDevelopingSoftware", 42043: "ImageEditingSoftware",
                            42044: "MetadataEditingSoftware"}),
    (OWN_STARS, "IFD0", {18246: "Rating", 18249: "RatingPercent"}),
    (SOURCE_0, "IFD0", {50736: "DNGLensInfo"}),
    # an ApertureValue or MaxApertureValue of 0 would be f/1.0: a lens without contacts writes it too
    (SOURCE_0, "ExifIFD", {
        33434: "ExposureTime", 33437: "FNumber", 34850: "ExposureProgram", 34855: "ISO", 37378: "ApertureValue",
        37381: "MaxApertureValue", 37382: "SubjectDistance", 37383: "MeteringMode", 37384: "LightSource",
        37386: "FocalLength", 41989: "FocalLengthIn35mmFormat", 41996: "SubjectDistanceRange", 42034: "LensInfo"}),
    # the rest by name: a blank one of the source must be named to be left out, a missing one to be told
    (SOURCE, "IFD0", {
        271: "Make", 272: "Model", 34118: "SEMInfo", 50341: "PrintIM", 50708: "UniqueCameraModel",
        50709: "LocalizedCameraModel", 50735: "CameraSerialNumber", 50741: "MakerNoteSafety",
        50898: "PanasonicTitle", 50899: "PanasonicTitle2", 51044: "FrameRate", 51058: "TStop", 51081: "ReelName",
        51105: "CameraLabel"}),
    (SOURCE, "ExifIFD", {
        34852: "SpectralSensitivity", 34858: "TimeZoneOffset", 34859: "SelfTimerMode", 34864: "SensitivityType",
        34865: "StandardOutputSensitivity", 34866: "RecommendedExposureIndex", 34867: "ISOSpeed",
        34868: "ISOSpeedLatitudeyyy", 34869: "ISOSpeedLatitudezzz", 36864: "ExifVersion",
        36867: "DateTimeOriginal", 36868: "CreateDate", 36873: "GooglePlusUploadCode", 36880: "OffsetTime",
        36881: "OffsetTimeOriginal", 36882: "OffsetTimeDigitized", 37377: "ShutterSpeedValue",
        37379: "BrightnessValue", 37380: "ExposureCompensation", 37385: "Flash", 37388: "SpatialFrequencyResponse",
        37389: "Noise", 37393: "ImageNumber", 37394: "SecurityClassification", 37395: "ImageHistory",
        37396: "SubjectArea", 37500: "MakerNotes", 37511: "LearningOptOutIn", 37520: "SubSecTime",
        37521: "SubSecTimeOriginal", 37522: "SubSecTimeDigitized", 37888: "AmbientTemperature",
        37889: "Humidity", 37890: "Pressure", 37891: "WaterDepth", 37892: "Acceleration",
        37893: "CameraElevationAngle", 39321: "XiaomiSettings", 39424: "XiaomiModel", 40960: "FlashpixVersion",
        40964: "RelatedSoundFile", 41483: "FlashEnergy", 41492: "SubjectLocation", 41493: "ExposureIndex",
        41495: "SensingMethod", 41728: "FileSource", 41729: "SceneType", 41730: "CFAPattern",
        41985: "CustomRendered", 41986: "ExposureMode", 41987: "WhiteBalance", 41988: "DigitalZoomRatio",
        41990: "SceneCaptureType", 41991: "GainControl", 41992: "Contrast", 41993: "Saturation",
        41994: "Sharpness", 41995: "DeviceSettingDescription", 41997: "DevelopmentType",
        41998: "DevelopmentTypeDescription", 41999: "DistortionCorrection",
        42000: "ChromaticAberrationCorrection", 42001: "ShadingCorrection", 42002: "NoiseReduction",
        42016: "ImageUniqueID", 42032: "OwnerName", 42033: "SerialNumber", 42035: "LensMake", 42036: "LensModel",
        42037: "LensSerialNumber", 42038: "ImageTitle", 42039: "Photographer", 42040: "ImageEditor",
        42041: "CameraFirmware", 42080: "CompositeImage", 42081: "CompositeImageCount",
        42082: "CompositeImageExposureTimes", 65000: "OwnerName", 65001: "SerialNumber", 65002: "Lens",
        65100: "RawFile", 65101: "Converter", 65102: "WhiteBalance", 65105: "Exposure", 65106: "Shadows",
        65107: "Brightness", 65108: "Contrast", 65109: "Saturation", 65110: "Sharpness", 65111: "Smoothness",
        65112: "MoireFilter"}),
    (SOURCE, "GPS", {
        0: "GPSVersionID", 1: "GPSLatitudeRef", 2: "GPSLatitude", 3: "GPSLongitudeRef", 4: "GPSLongitude",
        5: "GPSAltitudeRef", 6: "GPSAltitude", 7: "GPSTimeStamp", 8: "GPSSatellites", 9: "GPSStatus",
        10: "GPSMeasureMode", 11: "GPSDOP", 12: "GPSSpeedRef", 13: "GPSSpeed", 14: "GPSTrackRef", 15: "GPSTrack",
        16: "GPSImgDirectionRef", 17: "GPSImgDirection", 18: "GPSMapDatum", 19: "GPSDestLatitudeRef",
        20: "GPSDestLatitude", 21: "GPSDestLongitudeRef", 22: "GPSDestLongitude", 23: "GPSDestBearingRef",
        24: "GPSDestBearing", 25: "GPSDestDistanceRef", 26: "GPSDestDistance", 27: "GPSProcessingMethod",
        28: "GPSAreaInformation", 29: "GPSDateStamp", 30: "GPSDifferential", 31: "GPSHPositioningError"}),
)
_EXIF_NAMES = {(d, code): name for _rule, d, tags in EXIF_COPY_TABLE for code, name in tags.items()}
_EXIF_RULES = {(d, code): rule for rule, d, tags in EXIF_COPY_TABLE for code in tags}
#: Where a tag belongs; cameras write some into the other directory, and exiftool puts them back.
_EXIF_HOME = {code: d for d, code in _EXIF_NAMES if d != "GPS"}
#: Pointers, whole blocks with rows of their own (XMP, IPTC, ICC, Photoshop) and Microsoft's own notes: no EXIF
#: tag of the photo.
_NOT_EXIF_TAGS = frozenset({330, 700, 33723, 34377, 34665, 34675, 34853, 37724, 40965, 59932, 59933})
#: A date, its fraction and its zone are one moment: they come together or not at all.
EXIF_DATES = ((("IFD0", 306), ("ExifIFD", 37520), ("ExifIFD", 36880)),
              (("ExifIFD", 36867), ("ExifIFD", 37521), ("ExifIFD", 36881)),
              (("ExifIFD", 36868), ("ExifIFD", 37522), ("ExifIFD", 36882)))
EXIF_STARS = (("IFD0", 18246), ("IFD0", 18249))
#: The camera's place and the one it looked at: latitude, longitude and the side of each, one position. It comes
#: whole or not at all (audit round 63): the new number would stand beside the old N or S, and one without its
#: side is read as north or east.
#: (One of the two alone, with its side, comes where the TIFF has no position.)
GPS_POSITIONS = tuple(tuple(("GPS", c) for c in codes) for codes in ((1, 2, 3, 4), (19, 20, 21, 22)))
#: {a GPS number: (the tag that says how to read it, what that one may hold)}. The reference comes with its
#: number and never without it; one the source lacks (EXIF then has a default) takes the TIFF's old one away.
GPS_REFERENCES = {("GPS", 6): (("GPS", 5), "0123"), ("GPS", 13): (("GPS", 12), "KMN"),
                  ("GPS", 15): (("GPS", 14), "TM"), ("GPS", 17): (("GPS", 16), "TM"),
                  ("GPS", 24): (("GPS", 23), "TM"), ("GPS", 26): (("GPS", 25), "KMN")}
#: The tags the rules above decide in groups, not one by one.
_EXIF_GROUPED = frozenset(k for group in (*EXIF_DATES, *GPS_POSITIONS, EXIF_STARS) for k in group) | frozenset(
    k for number, (ref, _) in GPS_REFERENCES.items() for k in (number, ref))
#: What of the EXIF directory exiftool reads and does not write into a TIFF: said before the write, not after it.
_EXIF_NOT_WRITTEN = frozenset(("ExifIFD", c) for c in (37388, 37389, 39321, 39424, 41995))
#: Tags exiftool adds to a directory it makes or rebuilds: deleted in the same command where neither file has them.
_EXIF_INVENTED = (("ExifIFD", 40961), ("ExifIFD", 37121), ("ExifIFD", 36864), ("GPS", 0))
#: Texts that begin with 8 bytes naming their alphabet, and texts stored as another type than ASCII.
_EXIF_CODED_TEXT = frozenset({("ExifIFD", 37510), ("GPS", 27), ("GPS", 28)})
_EXIF_BYTE_TEXT = frozenset({("IFD0", c) for c in (40091, 40092, 40093, 40094, 40095, 50898, 50899)}
                            | {("ExifIFD", 36864), ("ExifIFD", 40960)})
#: Degrees, minutes, seconds (and hours): exiftool writes them as another three numbers with the same sum.
_EXIF_SEXAGESIMAL = frozenset({("GPS", c) for c in (2, 4, 7, 20, 22)})
_EXIF_ALPHABET = re.compile(rb"(ASCII|JIS|UNICODE)?[\0 ]*")
MAKER_NOTE = ("ExifIFD", 37500)
#: What a camera writes for a lens or a number it does not know: `----` (Sony), `-- mm f/--` (NX Studio, with a
#: lens without contacts), `0000000000`. An empty text like any other.
_NO_LENS = re.compile(rb"(?=.*-)[-\s]*(mm)?[-\s]*(f/)?[-\s]*")
_NO_SERIAL = re.compile(rb"[0\s]+")
_EXIF_NO_TEXT = {("ExifIFD", 42036): _NO_LENS, ("ExifIFD", 65002): _NO_LENS, ("ExifIFD", 42033): _NO_SERIAL,
                 ("ExifIFD", 42037): _NO_SERIAL, ("ExifIFD", 65001): _NO_SERIAL, ("IFD0", 50735): _NO_SERIAL}
#: Dates before this one are not believed when two files are compared: a camera whose clock was reset (the S3
#: Pro and S5 Pro are of 2004 and 2007) or a computer without its battery would warn on every photo. The real
#: pairs are of 2025, exported 2 to 145 days after the shot.
_PLAUSIBLE_FROM = datetime(2010, 1, 1)


def _exif_text(entry):
    """The text of an entry up to its first NUL, without the padding around it."""
    if entry is None or entry.value is None:
        return ""
    return entry.value.split(b"\0")[0].decode("utf-8", "replace").strip()


def _exif_alphabet(value):
    """(the 8 bytes that name the alphabet of a UserComment or a GPS text of its kind, the text). b"" for a value
    without them, which is a text as it stands: two phones write a bare `GPS` or `network` (audit round 63)."""
    head = value[:8]
    return (head, value[8:]) if len(head) == 8 and _EXIF_ALPHABET.fullmatch(head) else (b"", value)


def _exif_coded_text(entry, bo):
    """The text of a UserComment (or a GPS text of its kind), whichever alphabet and byte order it is in."""
    head, data = _exif_alphabet(entry.value)
    if head[:7] == b"UNICODE":
        if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
            bo, data = ("<" if data[:1] == b"\xff" else ">"), data[2:]
        return data[:len(data) & ~1].decode("utf-16-le" if bo == "<" else "utf-16-be", "replace").strip("\0 ")
    return data.strip(b"\0 ").decode("utf-8", "replace")


def _exif_blank(key, entry):
    """Whether an entry is an empty text: no character but spaces and NUL (511 spaces in every Fuji S3/S5
    Copyright), nothing at all, or what a camera writes for "none" (_EXIF_NO_TEXT)."""
    if entry.value is None:
        return False
    data = _exif_alphabet(entry.value)[1] if key in _EXIF_CODED_TEXT else entry.value
    if entry.count and entry.type not in (2, 129) and key not in _EXIF_CODED_TEXT | _EXIF_BYTE_TEXT:
        return False
    data = data.strip(b"\0 \t\r\n")
    return not data or (key in _EXIF_NO_TEXT and bool(_EXIF_NO_TEXT[key].fullmatch(data.split(b"\0")[0])))


def _exif_numbers(entry, bo):
    """The numbers of an entry -- a RATIONAL as a Fraction, or (numerator, 0) where the denominator is 0 -- or
    None for a type without numbers."""
    if entry.value is None:
        return None
    if entry.type in (5, 10):
        v = struct.unpack(f"{bo}{2 * entry.count}{'I' if entry.type == 5 else 'i'}", entry.value)
        return [Fraction(v[i], v[i + 1]) if v[i + 1] else (v[i], 0) for i in range(0, len(v), 2)]
    return tiffraw.numbers(tiffraw.Tag(entry.type, entry.count, entry.value, 0, len(entry.value)), bo)


def _exif_unknown(key, entry, bo):
    """Whether an entry only says "I do not know": every number of it 0/0, or 0 where the table says that 0
    means that (a lens without contacts: FocalLength 0, FNumber 0, LensInfo 0 0 0 0). `key` None: 0/0 alone."""
    numbers = _exif_numbers(entry, bo)
    zero = _EXIF_RULES.get(key) == SOURCE_0
    return bool(numbers) and all(n == (0, 0) or (zero and n == 0) for n in numbers)


def same_exif_value(key, a, a_bo, b, b_bo):
    """Two entries of tiffraw.exif_directories, of files of byte orders `a_bo` and `b_bo`, with the same value:
    the same bytes; else numbers as numbers, fractions as fractions (to 1e-7: exiftool writes 70.5999 as
    141341/2002, 1.4e-9 away; whole ones exactly), GPS coordinates and times as their sum, texts without the
    padding at their end."""
    if a.value is None or b.value is None:
        return False
    if key in _EXIF_CODED_TEXT:
        heads = [_exif_alphabet(e.value)[0].strip(b"\0 ") for e in (a, b)]
        return a.value == b.value or (
            heads[0] in (heads[1], b"") and _exif_coded_text(a, a_bo) == _exif_coded_text(b, b_bo))
    if a.type == b.type and a.value == b.value and (a_bo == b_bo or tiffraw.TYPE_SIZES.get(a.type) == 1):
        return True
    if a.type in (2, 129) and b.type in (2, 129) or key in _EXIF_BYTE_TEXT:
        return a.value.rstrip(b"\0 ") == b.value.rstrip(b"\0 ")
    if key == ("ExifIFD", 41730) and len(a.value) == len(b.value):     # two numbers, then the pattern
        return a.value[4:] == b.value[4:] and b.value[:4] in (a.value[:4], a.value[1::-1] + a.value[3:1:-1])
    x, y = _exif_numbers(a, a_bo), _exif_numbers(b, b_bo)
    if x is None or y is None:
        return a.value == b.value
    if key in _EXIF_SEXAGESIMAL and not any(isinstance(n, tuple) for n in x + y):
        return abs(sum(n / 60 ** i for i, n in enumerate(x)) - sum(n / 60 ** i for i, n in enumerate(y))) < 1e-9
    if len(x) != len(y):
        return False

    def same(m, n):
        if isinstance(m, tuple) or isinstance(n, tuple):        # 0/0, and n/0: endless
            return isinstance(m, tuple) and isinstance(n, tuple) and bool(m[0]) == bool(n[0])
        return m == n or (bool({a.type, b.type} & _REAL_TYPES) and not (m == int(m) and n == int(n))
                          and abs(m - n) <= 1e-7 * max(abs(m), abs(n)))
    return all(map(same, x, y))


def _at_home(directories):
    """{key: entry} of the tags copy-exif judges, each under the directory it belongs in."""
    out = {}
    for (d, code), entry in directories.entries.items():
        if d == "InteropIFD" or code in _NOT_EXIF_TAGS:
            continue
        home = _EXIF_HOME.get(code, d) if d != "GPS" else d
        if home == d or (home, code) not in directories.entries:
            out[home, code] = entry
    return out


def _exif_filled_date(entry):
    """The text of a date that says one (any digit from 1 to 9), else ""."""
    text = _exif_text(entry)
    return text if re.search("[1-9]", text) else ""


def _plausible_date(text):
    """The moment `text` names, or None: no date, one before _PLAUSIBLE_FROM or one in the future."""
    try:
        when = datetime.strptime(text[:19], "%Y:%m:%d %H:%M:%S")
    except ValueError:
        return None
    return when if _PLAUSIBLE_FROM <= when <= datetime.now() + timedelta(days=1) else None


_BLOCK_NAMES = {700: "XMP", 33723: "IPTC", 34377: "Photoshop block", 34675: "colour profile", 37724: "Photoshop layers"}


def _tag_name(key):
    return _EXIF_NAMES.get(key) or f"tag {key[1]}"


class ExifCopy(NamedTuple):
    """What the copy of one pair does (exif_copy_plan)."""
    brings: dict        # {(directory, code): the source's entry}: what must be in the TIFF afterwards
    left_out: tuple     # exiftool names left out of this pair, on top of the table's fixed ones
    deletions: tuple    # the (directory, code) keys deleted in the same command
    notes: tuple        # what the line says: [...]
    warns: tuple        # the same, but each makes the line a WARN
    cannot: tuple       # names of the source's tags that cannot come: exiftool does not write them, half a position
    changes: bool       # False: the TIFF already holds all of it (a second run)
    dates: dict         # {tag name: its new text} of DateTimeOriginal / CreateDate where this copy changes them


class _Sides:
    """The two EXIFs of a pair, asked one tag at a time (exif_copy_plan and its groups)."""

    def __init__(self, source, tiff):
        self.source, self.tiff = source, tiff
        self.src, self.own = _at_home(source), _at_home(tiff)
        self.twice = {(_EXIF_HOME.get(c, d) if d != "GPS" else d, c) for d, c in source.twice}

    def filled(self, key):
        """The TIFF has it and it is no empty text."""
        return key in self.own and not _exif_blank(key, self.own[key])

    def comes(self, key):
        """The source has it, once, readable, and it is no empty text and no 0/0."""
        return (key in self.src and key not in self.twice and self.src[key].value is not None
                and not _exif_blank(key, self.src[key]) and not _exif_unknown(None, self.src[key], self.source.byteorder))

    def equal(self, key):
        return key in self.src and key in self.own and same_exif_value(
            key, self.src[key], self.source.byteorder, self.own[key], self.tiff.byteorder)

    def is_zero(self, key):
        return self.comes(key) and all(
            n in (0, (0, 0)) for n in _exif_numbers(self.src[key], self.source.byteorder) or (1,))

    def letter(self, key):
        """What a one-letter (or one-number) reference of the source says."""
        if not self.comes(key):
            return ""
        numbers = _exif_numbers(self.src[key], self.source.byteorder)
        return _exif_text(self.src[key]) if numbers is None else ",".join(str(n) for n in numbers)


def _copy_stars(sides):
    """(the keys of EXIF_STARS that come, those the line names as kept unknown, whether the TIFF's rating was kept
    against another one). A 0 is no rating; two different ratings are never mixed (5 stars and 75 %)."""
    def rated(entries, bo):
        return [k for k in EXIF_STARS if k in entries and any(
            n not in (0, (0, 0)) for n in _exif_numbers(entries[k], bo) or ())]
    mine, its = rated(sides.own, sides.tiff.byteorder), rated(sides.src, sides.source.byteorder)
    both = [k for k in its if k in mine]
    if mine and its and not (both and all(map(sides.equal, both))):
        return [], [], True
    return [k for k in its if sides.comes(k)], [k for k in mine if k in sides.src and k not in its], False


def _copy_gps(sides):
    """(the keys of GPS_POSITIONS and GPS_REFERENCES that come, those of the TIFF that go, those the line names as
    "the source has none", those of the source that cannot come)."""
    brings, deletions, unknown, cannot = [], [], [], []
    nowhere = False
    for group in GPS_POSITIONS:
        ref1, lat, ref2, lon = group
        good = [sides.letter(ref1) in ("N", "S"), sides.comes(lat), sides.letter(ref2) in ("E", "W"), sides.comes(lon)]
        if sides.is_zero(lat) and sides.is_zero(lon):           # 0, 0: a receiver without a fix
            nowhere = nowhere or group is GPS_POSITIONS[0]
            unknown += [k for k in (lat, lon) if k in sides.own and not sides.equal(k)]
            continue
        # a coordinate has its side; one alone comes only where the TIFF has none it could be mixed with
        halves = [group[i:i + 2] for i in (0, 2) if all(good[i:i + 2])]
        if len(halves) == 2 or not (lat in sides.own or lon in sides.own):
            brings += [k for half in halves for k in half]
        cannot += [k for k, ok, number in zip(group, good, (0, 1, 0, 1))    # a lone N says nothing
                   if k not in brings and sides.comes(k) and (number or not ok)]
    for key, (ref, letters) in GPS_REFERENCES.items():
        if key == ("GPS", 6) and nowhere and sides.is_zero(key):        # the height of that place
            unknown += [key] if key in sides.own and not sides.equal(key) else []
            continue
        if not sides.comes(key):
            continue
        brings.append(key)
        says = sides.letter(ref)
        if len(says) == 1 and says in letters:
            brings.append(ref)
        else:
            cannot += [ref] if says else []
            if ref in sides.own and not sides.equal(key):
                deletions.append(ref)
    return brings, deletions, unknown, cannot


def exif_copy_plan(source, tiff, kind, elsewhere=None, kept_blocks=()):
    """What copying the EXIF of `source` onto `tiff` (both tiffraw.exif_directories) brings, leaves out,
    deletes and says; `kind` is "JPEG" or "RAF". EXIF_COPY_TABLE decides, and on top of it, for every tag
    (audit round 63): an empty text and a 0/0 are never brought; a number that says "unknown" replaces no value
    of the TIFF, and the line names it; a tag the source holds twice with different contents is not brought. What
    belongs together comes together: a date with its fraction and zone, a position with its sides, a GPS number with
    its reference, the two tags of the stars. `elsewhere`: what the XMP and the IPTC of the TIFF say (block_statements)
    where its EXIF is empty: the source's Copyright does not come beside another one in them. `kept_blocks`: names
    the same line gives as kept (BlockCopy.kept). Reads nothing and writes nothing: a dry run says what the real run
    does."""
    sides = _Sides(source, tiff)
    src, own, twice_keys, filled = sides.src, sides.own, sides.twice, sides.filled
    kept, notes, warns, left_out = [], [], [], []
    elsewhere = elsewhere or {}
    stars, unknown_keys, stars_kept = _copy_stars(sides)
    if stars and elsewhere.get("Rating") and not any(
            n in elsewhere["Rating"] for k in stars[:1] for n in _exif_numbers(src[k], source.byteorder) or ()):
        stars, stars_kept = [], True
    gps, deletions, gps_unknown, cannot_keys = _copy_gps(sides)
    unknown_keys += gps_unknown
    brings = {key: src[key] for key in stars + gps}
    for key in (k for k in src if k in _EXIF_GROUPED and k not in brings and not any(k in t for t in EXIF_DATES)):
        left_out.append(_EXIF_NAMES[key])
        if src[key].value is None:
            cannot_keys.append(key)
        elif key[0] == "GPS" and key in own and _exif_unknown(None, src[key], source.byteorder):
            unknown_keys.append(key)
    twice = [_tag_name(k) for k in src if k in twice_keys and k in _EXIF_NAMES and _EXIF_RULES[k] != LEAVE]
    for key, entry in src.items():
        rule = _EXIF_RULES.get(key, SOURCE)
        if rule == LEAVE or (rule == LEAVE_RAF and kind == "RAF") or key in _EXIF_GROUPED:
            continue
        if key in twice_keys and key in _EXIF_NAMES:
            pass
        elif _exif_blank(key, entry):
            pass
        elif key in _EXIF_NOT_WRITTEN or key not in _EXIF_NAMES:
            cannot_keys.append(key)
        elif rule == OWN_TEXT and filled(key):
            if not sides.equal(key):
                kept.append(_tag_name(key))
        elif rule == OWN_TEXT and elsewhere.get(_tag_name(key)) and _exif_text(entry) not in elsewhere[_tag_name(key)]:
            kept.append(_tag_name(key))
        elif rule == OWN_FIRST and filled(key):
            pass
        elif filled(key) and _exif_unknown(key, entry, source.byteorder):
            if not _exif_unknown(key, own[key], tiff.byteorder):
                unknown_keys.append(key)
        elif _exif_unknown(None, entry, source.byteorder):
            pass        # 0/0 and nothing else: exiftool would write 0, and a MaxApertureValue of 0 is f/1.0
        else:
            brings[key] = entry
            continue
        if key in _EXIF_NAMES:          # one without a name exiftool does not know, and does not copy
            left_out.append(_EXIF_NAMES[key])
    dates, replaced = {}, []
    for trio in EXIF_DATES:
        date = trio[0]
        new, old = _exif_filled_date(src.get(date)), _exif_filled_date(own.get(date))
        comes = bool(new) and date not in twice_keys and not (old and _EXIF_RULES[date] == OWN_FIRST)
        differs = comes and new != old
        was, now = old, new
        for key in trio:
            entry = src.get(key)
            has = entry is not None and not _exif_blank(key, entry) and key not in twice_keys
            if comes and has:
                brings[key] = entry
            elif entry is not None:
                left_out.append(_EXIF_NAMES[key])
            if key == date or not comes:
                continue
            dot = "." if key[1] in (37520, 37521, 37522) else ""
            mine, its = _exif_text(own.get(key)), _exif_text(entry) if has else ""
            was += dot + mine if mine else ""
            now += dot + its if its else ""
            if new != old:
                if not has and key in own:
                    deletions.append(key)       # the fraction or zone of another moment
            elif mine and its and mine != its:
                differs = True
        if differs and date != ("IFD0", 306):
            dates[_EXIF_NAMES[date]] = new
            if old and (was, now) not in [r[1:] for r in replaced]:
                what = "date replaced" if date == ("ExifIFD", 36867) else f"{_EXIF_NAMES[date]} replaced"
                replaced.append((what, was, now))
    kept = list(dict.fromkeys([*kept, *(["Rating"] if stars_kept else []), *kept_blocks]))
    if kept:
        warns.append(f"kept the TIFF's own {', '.join(kept)}")
    warns += [f"{what}: {was} -> {now}" for what, was, now in replaced]
    if twice:
        warns.append(f"twice in the {kind}, not copied: {', '.join(twice)}")
    if source.lost:
        warns.append(f"not read in the {kind}, not copied: {'; '.join(source.lost)}")
    another = _another_photo(src, own)
    if another:
        warns.append(f"may be another photo: {'; '.join(another)}")
    # exiftool puts them into the container of a '%' name too, and the copy would bring them from there
    left_out += [_EXIF_NAMES[k] for k in _EXIF_INVENTED if k not in brings]
    deletions += [k for k in _EXIF_INVENTED if k not in own and k not in brings]
    # (a note exiftool rebuilds is never the source's bytes again: beside one of the TIFF's it says nothing)
    changes = any(k not in own or (k != MAKER_NOTE and not same_exif_value(k, e, source.byteorder, own[k], tiff.byteorder))
                  for k, e in brings.items()) or any(k in own for k in deletions)
    if unknown_keys and changes:
        notes.append(f"no value in the {kind}, kept the TIFF's own: {', '.join(map(_tag_name, unknown_keys))}")
    return ExifCopy(brings, tuple(left_out), tuple(deletions), tuple(notes), tuple(warns),
                    tuple(map(_tag_name, cannot_keys)), changes, dates)


def _another_photo(src, own):
    """Why the TIFF may be another photo than the source, as texts for the line: both name another camera or
    another moment, or the TIFF was saved before the source was taken -- the one thing a Hyper Utility TIFF,
    which has no date of the shot, can show. A hint, never a refusal: a date or a name can have been corrected."""
    out = []
    for key in (("IFD0", 271), ("IFD0", 272), ("ExifIFD", 42033)):
        mine, its = ("" if key in side and _exif_blank(key, side[key]) else _exif_text(side.get(key))
                     for side in (own, src))
        if mine and its and mine.lower() != its.lower():
            out.append(f"{_EXIF_NAMES[key]} {mine} / {its}")
    taken, mine = _exif_filled_date(src.get(("ExifIFD", 36867))), _exif_filled_date(own.get(("ExifIFD", 36867)))
    shot = _plausible_date(taken)
    if shot and mine != taken:
        if _plausible_date(mine):
            out.append("another DateTimeOriginal")
        saved = _exif_filled_date(own.get(("IFD0", 306)))
        when = _plausible_date(saved)
        if when and shot - when > timedelta(days=1):
            out.append(f"the TIFF is of {saved}, before the photo was taken: {taken}")
    return out


def exif_copy_args(kind, plan=None):
    """The exiftool arguments of the table: `-EXIF:All#` (by value: `-EXIF:All` rounds, f/2.83 becomes 2.8)
    without the source's IFD1 -- the JPEG's thumbnail, whose tags exiftool writes into page 0 -- and without
    what the table and `plan` (None: the table alone) leave out. The exclusions name the EXIF group: XMP and
    IPTC have rows of their own."""
    fixed = [name for rule, _d, tags in EXIF_COPY_TABLE for name in tags.values()
             if rule == LEAVE or (rule == LEAVE_RAF and kind == "RAF")]
    out = ["-EXIF:All#", "--IFD1:all"] + [f"--EXIF:{n}" for n in fixed]
    if plan is not None:
        out += [f"--EXIF:{n}" for n in dict.fromkeys(plan.left_out)]
    return out


def exif_copy_deletions(plan):
    """The assignments that delete, in the same command, what must not stay (plan.deletions)."""
    return [f"-{d}:{_EXIF_NAMES[d, code]}=" for d, code in plan.deletions]


class CopyDiff(NamedTuple):
    """What a copy of the EXIF did not do as planned (exif_copy_result, exif_copy_diff)."""
    missing: list       # of the source: it did not arrive, or with another value
    changed: list       # of the TIFF's own: it differs, or it is gone. Forbids the landing
    added: list         # nobody asked for it
    note_rewritten: bool    # the maker note is there in other bytes than the source's (or the TIFF's own)


def exif_copy_result(plan, source, before, after):
    """The EXIF part of exif_copy_diff: `before` and `after` are the exif_directories of the TIFF and of the
    written file, `source` the source's. What the plan did not bring or delete must be the same type and bytes,
    in the Interoperability directory too. A maker note of the TIFF's own that came out in other bytes is
    "rewritten": the caller asks whether it still says the same."""
    own, new = _at_home(before), _at_home(after)
    missing = []
    for key, entry in plan.brings.items():
        if key == MAKER_NOTE:
            if key not in new:
                missing.append(_tag_name(key))
        elif key not in new or not same_exif_value(key, entry, source.byteorder, new[key], after.byteorder):
            missing.append(_tag_name(key))
    changed = [f"{d} directory" for d in {k[0] for k in after.twice}] + list(after.lost)
    skipped = set(tiffraw.EXIF_POINTERS) | {at for at, _size in tiffraw.PICTURE_TAGS} | _NOT_EXIF_TAGS
    for (d, code), entry in before.entries.items():
        key = (_EXIF_HOME.get(code, d) if d != "GPS" else d, code)
        if code in skipped or key in plan.brings or key in plan.deletions or (d, code) == MAKER_NOTE:
            continue
        # a value too large to load stands in page 0, where exif_copy_diff compares it from the files
        if d == "IFD0" and entry.value is None and entry.why == "not loaded":
            continue
        if entry.value is None or after.entries.get((d, code)) != entry:
            changed.append(_tag_name(key))
    changed += [_tag_name(k) for k in plan.deletions if k in own and k in new]
    added = [_tag_name(k) for k in new if k not in own and k not in plan.brings]
    note, was, now = plan.brings.get(MAKER_NOTE), own.get(MAKER_NOTE), new.get(MAKER_NOTE)
    if was is not None and now is None and note is None:
        changed.append(_tag_name(MAKER_NOTE))
    rewritten = now is not None and now.value != (note or was or now).value and (
        was is None or was.value != now.value)
    # one tag can stand in two directories
    return CopyDiff(list(dict.fromkeys(missing)), list(dict.fromkeys(changed)), added, rewritten)


def exif_copy_diff(tiff, side, plan, source, before, blocks=()):
    """The gate of copy-exif (audit round 63): `side`, the file exiftool wrote from the photo `tiff` and the EXIF of
    `source` (`before` and `source`: their exif_directories), held against both. Read by tiffraw, by nothing that
    wrote it:

    - as many pages, the same byte order and kind of file;
    - the stored picture of every page, strip by strip or tile by tile, the same BYTES (so a damaged strip stays
      what it was);
    - every tag of every page the same type, count and bytes, one of any size too (it is compared in blocks from
      both files), except positions, what the plan brings to page 0 and the `blocks` (tag codes) the caller judges;
    - the EXIF, GPS and Interoperability directories: exif_copy_result.

    A CopyDiff: anything in `changed` forbids the landing. TiffRawError when one of the two cannot be read or holds
    a pointer nothing follows (tiffraw.unfollowed): never "the same"."""
    written = any_path(side)
    s, d = tiffraw.read_structure(tiff), tiffraw.read_structure(written)
    changed = []
    if (s.byteorder, s.bigtiff) != (d.byteorder, d.bigtiff):
        changed.append("the byte order")
    if len(s.pages) != len(d.pages):
        return CopyDiff([], [*changed, f"{len(s.pages)} page(s) are {len(d.pages)}"], [], False)
    if tiffraw.unfollowed(s) or tiffraw.unfollowed(d):
        raise tiffraw.TiffRawError("a tag points at something that is not compared")
    positions = {at for at, _size in tiffraw.PICTURE_TAGS}
    judged = {code for d_, code in [*plan.brings, *plan.deletions] if d_ != "GPS"} | set(blocks) | set(tiffraw.EXIF_POINTERS)
    for i, (p, q) in enumerate(zip(s.pages, d.pages)):
        a, b = tiffraw.stored_picture(p, s.byteorder), tiffraw.stored_picture(q, d.byteorder)
        if len(a) != len(b) or not tiffraw.same_stored(tiff, written, zip(a, b)):
            changed.append(f"the picture of page {i}")
        for code in sorted(set(p.tags) | set(q.tags)):
            x, y = p.tags.get(code), q.tags.get(code)
            if (i == 0 and code in judged) or (code in positions and x and y):
                continue
            if x is None and i == 0 and _EXIF_HOME.get(code) and code not in _NOT_EXIF_TAGS:
                continue            # "added", by exif_copy_result
            if x is None or y is None or (x.type, x.count) != (y.type, y.count) or (
                    i and code in tiffraw.EXIF_POINTERS) or (
                    x.value != y.value if x.value is not None and y.value is not None
                    else not tiffraw.same_stored(tiff, written, [((x.offset, x.size), (y.offset, y.size))])):
                name = _BLOCK_NAMES.get(code) or _tag_name((_EXIF_HOME.get(code, "IFD0"), code))
                changed.append(f"page {i} {name}" if i else name)
    result = exif_copy_result(plan, source, before, tiffraw.exif_directories(written))
    changed += [name for name in result.changed if name not in changed]
    if result.note_rewritten and MAKER_NOTE not in plan.brings and not _same_maker_note(tiff, side):
        changed.append(_tag_name(MAKER_NOTE))
    return result._replace(changed=changed)


def _same_maker_note(a, b):
    """Whether exiftool reads the same out of the maker notes of two files (its offsets apart): it wrote the TIFF's
    own anew. False when it cannot say."""
    try:
        x, y = ({k: v for k, v in reading.items() if k.startswith("MakerNotes:")} for reading in metadata_readings([a, b]))
    except (ToolError, ValueError):
        return False
    return bool(x) and x.keys() == y.keys() and all(
        _is_maker_note_offset(k) or _same_value(v, y[k]) for k, v in x.items())


# --- The XMP and the IPTC of the source (audit round 63) ------------------------------------------------
#
# From a JPEG edited in a catalogue program come its captions, keywords, rating, place and rights, by name, each
# into its own group, and only where the TIFF has nothing: its crop and develop settings, dates and history belong
# to the JPEG (the owner's decision 2). What is not on this list is left out and named. A packet that
# brings nothing -- a Nikon's own says rating 0 -- leaves the TIFF's blocks as they are, byte for byte.

#: {XMP group: the properties of it that come}: a list of what comes, so that what a program adds tomorrow stays out.
#: Left out on purpose: dc:Relation and dc:Identifier, marks of files (jxl-photo writes there what a JPEG was made
#: from, and that it is a reduced copy), dc:Format and dc:Type, its kind; the faces (iptcExt:ImageRegion: places in the
#: JPEG's picture), histories, lens corrections, sizes, dates and the camera.
XMP_COPY = {group: frozenset(names.split()) for group, names in {
    "dc": "Title Description Creator Subject Rights Publisher Contributor Coverage Language Source",
    "xmp": "Rating Label",
    "photoshop": "Headline CaptionWriter AuthorsPosition Credit Source City State Country TransmissionReference "
                 "Instructions Category SupplementalCategories Urgency",
    "iptcCore": "AltTextAccessibility CountryCode CreatorContactInfo ExtDescrAccessibility IntellectualGenre Location "
                "Scene SubjectCode",
    "iptcExt": "AboutCvTerm AdditionalModelInformation ArtworkOrObject ControlledVocabularyTerm CopyrightYear "
               "DigitalSourceType EmbdEncRightsExpr Event EventID Genre LinkedEncRightsExpr LocationCreated LocationShown "
               "ModelAge OrganisationInImageCode OrganisationInImageName PersonInImage PersonInImageWDetails "
               "ProductInImage RegistryID",
    "xmpRights": "Certificate Marked Owner UsageTerms WebStatement",
    "lr": "HierarchicalSubject WeightedFlatSubject",
    "cc": "AttributionName AttributionURL DeprecatedOn Jurisdiction LegalCode License MorePermissions Permits "
          "Prohibits Requires UseGuidelines",
    "plus": "AdultContentWarning CopyrightOwner CopyrightOwnerImageID CopyrightRegistrationNumber CopyrightStatus "
            "CreditLineRequired Custom1 Custom2 Custom3 Custom4 Custom5 Custom6 Custom7 Custom8 Custom9 Custom10 "
            "DataMining EndUser FirstPublicationDate ImageAlterationConstraints ImageCreator ImageCreatorImageID "
            "ImageDuplicationConstraints ImageFileConstraints ImageSupplier ImageSupplierImageID ImageType LicenseEndDate "
            "LicenseID LicenseStartDate LicenseTransactionDate Licensee LicenseeImageID LicenseeImageNotes "
            "LicenseeProjectReference LicenseeTransactionID Licensor LicensorImageID LicensorNotes LicensorTransactionID "
            "MediaConstraints MediaSummaryCode MinorModelAgeDisclosure ModelReleaseID ModelReleaseStatus OtherConditions "
            "OtherConstraints OtherImageInfo OtherLicenseDocuments OtherLicenseInfo OtherLicenseRequirements PLUSVersion "
            "ProductOrServiceConstraints PropertyReleaseID PropertyReleaseStatus RegionConstraints Reuse "
            "TermsAndConditionsText TermsAndConditionsURL",
    "digiKam": "CaptionsAuthorNames ColorLabel PickLabel TagsList",
    "microsoft": "LastKeywordIPTC LastKeywordXMP RatingPercent",
    "mwg-kw": "KeywordInfo",
    "acdsee": "Author Caption Categories Collections Keywords Notes Rating Tagged",
    "mediapro": "CatalogSets Event Location People Status UserFields"}.items()}
#: Groups whose other properties are left out without a word: every camera and program fills them in.
_XMP_COPY_QUIET = frozenset({"dc", "xmp", "photoshop"})
#: Lists of keywords: the TIFF's stay, and those of the source it lacks come after them.
COPY_KEYWORDS = frozenset({"XMP-dc:Subject", "XMP-lr:HierarchicalSubject", "XMP-lr:WeightedFlatSubject",
                           "XMP-digiKam:TagsList", "XMP-microsoft:LastKeywordXMP", "XMP-microsoft:LastKeywordIPTC",
                           "XMP-mediapro:CatalogSets", "XMP-photoshop:SupplementalCategories", "IPTC:Keywords",
                           "IPTC:SupplementalCategories"})
#: What a photo says once, in three places: decided once for all of them (a TIFF must not say "(c) A" in its EXIF
#: and "(c) B" in its XMP).
COPY_STATEMENTS = {"Copyright": (("IFD0", 33432), "XMP-dc:Rights", "IPTC:CopyrightNotice"),
                   "Artist": (("IFD0", 315), "XMP-dc:Creator", "IPTC:By-line", "XMP-acdsee:Author"),
                   "ImageDescription": (("IFD0", 270), "XMP-dc:Description", "IPTC:Caption-Abstract", "XMP-acdsee:Caption")}
_STATEMENT_OF = {key: name for name, keys in COPY_STATEMENTS.items() for key in keys}
#: The rating is a fourth (EXIF_STARS in the EXIF): the stars, and Windows' percent of them.
COPY_STARS = ("XMP-xmp:Rating", "XMP-acdsee:Rating")
_COPY_RATINGS = (*COPY_STARS, "XMP-microsoft:RatingPercent")
#: The names of a place are one thing, as a GPS position is: a TIFF with one of its own gets none of another place.
COPY_PLACE = frozenset({"XMP-photoshop:City", "XMP-photoshop:State", "XMP-photoshop:Country", "XMP-iptcCore:Location",
                        "XMP-iptcCore:CountryCode", "XMP-iptcExt:LocationCreated", "XMP-iptcExt:LocationShown",
                        "XMP-mediapro:Location", "IPTC:City", "IPTC:Sub-location", "IPTC:Province-State",
                        "IPTC:Country-PrimaryLocationCode", "IPTC:Country-PrimaryLocationName", "IPTC:ContentLocationCode",
                        "IPTC:ContentLocationName"})
#: An IPTC date and its time are one moment.
_IPTC_MOMENTS = {f"IPTC:{part}": day for day, clock in (
    ("DateCreated", "TimeCreated"), ("DigitalCreationDate", "DigitalCreationTime"), ("DateSent", "TimeSent"),
    ("ReleaseDate", "ReleaseTime"), ("ExpirationDate", "ExpirationTime")) for part in (day, clock)}
#: What exiftool writes for itself when it writes one of the two blocks: no change of the TIFF's.
_BLOCK_OWN = frozenset({"XMP-x:XMPToolkit", "XMP-rdf:About", "IPTC:CodedCharacterSet", "Photoshop:IPTCDigest",
                        *IPTC_RECORD_VERSION_TAGS})


class BlockReading(NamedTuple):
    """The XMP, the IPTC of every block and the Photoshop resources of a file as exiftool reads them."""
    values: dict                # {"XMP-dc:Subject": value, "IPTC:City": ..., "IPTC2:City": ...}
    xmp_trouble: str = ""       # why its XMP is not sound: exiftool read a part of it
    iptc_trouble: str = ""
    twice: tuple = ()           # the XMP properties that stand in it twice: exiftool then writes nothing into it, exit 0


NO_BLOCKS = BlockReading({})


def block_reading(path, packet=b""):
    """The BlockReading of `path`; `packet`: the bytes of its XMP where they are known (an XMP without one property
    is "empty" to exiftool, and so is one that is no XMP at all). Raises ToolError or ValueError: "cannot be read"
    is never "there is none". A damaged block reads as a shorter one with only a warning (ET-07), and exiftool
    then writes a new one over it: that is trouble, not a reading."""
    data = json.loads(exiftool(["-j", "-n", "-a", "-u", "-struct", "-G0:1:4", "-XMP:all", "-IPTC:all", "-Photoshop:all",
                                "-ExifTool:Warning", "-ExifTool:Error", str(path)]))
    if not isinstance(data, list) or len(data) != 1 or not isinstance(data[0], dict):
        raise ValueError(f"no answer for {path}")
    values: dict = {}
    trouble = {"XMP": "", "IPTC": ""}
    twice = []
    for name, value in data[0].items():
        parts = [p for p in name.split(":") if not re.fullmatch(r"Copy\d+", p)]
        if parts[0] == "ExifTool" and str(value).startswith("IPTCDigest is not current"):
            continue            # another program changed the IPTC and not its digest: the IPTC itself is sound
        if parts[0] == "ExifTool":
            for block in trouble:
                if block in str(value).upper() and not (
                        "Empty XMP" in str(value) and (not packet.strip(b"\0 ") or b"RDF" in packet.replace(b"\0", b""))):
                    trouble[block] = trouble[block] or one_line(value)
        elif len(parts) > 1:
            key = ":".join(parts[-2:])
            if key in values:
                values[key] = _as_list(values[key]) + _as_list(value)
                if key.startswith("XMP-"):
                    twice.append(key)
            else:
                values[key] = value
    return BlockReading(values, trouble["XMP"], trouble["IPTC"], tuple(dict.fromkeys(twice)))


#: Bytes that Latin text has at most as a sign of its own (Windows-1252), and those it hardly ever has.
_IPTC_NOT_LATIN = re.compile(rb"[\x80-\xff]{3}|[\x81\x83\x86-\x89\x8b\x8d\x8f\x90\x98\x9b\x9d]")


def _iptc_letters_unclear(text):
    """Whether the bytes of an IPTC text whose block does not say that it is UTF-8 may be anything but the Latin that
    exiftool takes them for: UTF-8 as it is, Shift-JIS, Cyrillic. Rather once too often: then the source's IPTC stays
    out, else the TIFF's Japanese is written anew as `\u0152\u00a9\u201do`, which reads the same to exiftool."""
    if text.isascii():
        return False
    try:
        text.decode("utf-8")
        return True
    except UnicodeDecodeError:
        pass
    if _IPTC_NOT_LATIN.search(text.replace(b"\xab\xa0", b" ").replace(b"\xa0\xbb", b" ")):
        return True
    try:                                    # one or two Japanese characters and nothing else
        return text[0] < 0xA0 and all(ord(c) > 0xFF for c in text.decode("cp932"))
    except UnicodeDecodeError:
        return False


def iptc_unsound(iptc, photoshop, of_tiff=False):
    """Why an IPTC must not be read as it stands or written anew, or "": a dataset is cut (exiftool drops it, exit 0),
    its letters are of an alphabet it does not name, or, `of_tiff`, it stands only in the Photoshop block (exiftool
    then writes a second one beside it, MT-12). `iptc`: the bytes of tag 33723 or None; `photoshop`: those of the
    Photoshop block. "" too for what exiftool judges itself, a block that is no IPTC at all."""
    try:
        inside = [v for rid, v in tiffraw.photoshop_resources(photoshop or b"") if rid == 0x0404 and v.strip(b"\0")]
    except tiffraw.TiffRawError:
        inside = []
    if of_tiff and inside and not iptc:
        return "it stands only in the Photoshop block"
    for block in [iptc or b"", *inside]:
        if block[:1] != b"\x1c":
            continue
        try:
            sets = tiffraw.iptc_datasets(block)
        except tiffraw.TiffRawError as e:
            if "marker" in str(e):          # exiftool says so too
                continue
            return one_line(e)
        # record 2 but its version, a picture of the caption and the preview: texts
        if not any(r == 1 and n == 90 and v.startswith(b"\x1b%G") for r, n, v in sets) and any(
                r == 2 and n not in (0, 125, 200, 201, 202) and _iptc_letters_unclear(v) for r, n, v in sets):
            return "it does not say which alphabet its letters are of"
    return ""


class BlockCopy(NamedTuple):
    """What the copy does with the XMP and the IPTC (block_copy_plan)."""
    copy: tuple = ()        # "XMP-dc:Title", "IPTC:City": copied by name, the TIFF has none
    merge: tuple = ()       # lists of keywords: the TIFF's, then those it lacks
    wanted: dict = {}       # {name: what must be there afterwards}
    kept: tuple = ()        # names: the TIFF's own stays against another one of the source
    left_out: tuple = ()    # XMP groups that are not on the list
    cannot: tuple = ()      # names of the source that cannot come as they are
    warns: tuple = ()


def _block_empty(key, value):
    """Whether a value of a reading says nothing: no text, an empty list or structure, a rating of 0."""
    if isinstance(value, dict):
        return all(_block_empty("", v) for v in value.values())
    if isinstance(value, list):
        return all(_block_empty(key, v) for v in value)
    if value is None or not str(value).strip("\0 \t\r\n"):
        return True
    return key.split(":")[-1] in ("Rating", "RatingPercent") and str(value).strip() in ("0", "0.0")


def _rating(value):
    """A rating as a number, or None: `4,0`, `high` and a list are none."""
    return float(value) if re.fullmatch(r"[+-]?\d{1,4}(\.\d+)?", str(value).strip()) else None


def _block_text(value):
    """A caption, a name or a list of names as the one text EXIF holds."""
    return "; ".join(str(v).strip() for v in _as_list(value))


def _block_base(key):
    """The property of a key without its language ("XMP-dc:Description-pt-BR" is a Description)."""
    group, _, tag = key.partition(":")
    return f"{group}:{tag.split('-')[0]}" if group.startswith("XMP") else key


def exif_statements(tiff):
    """{name of COPY_STATEMENTS, and "Rating": what the EXIF `tiff` (exif_directories) says, [] for nothing}."""
    own = _at_home(tiff)
    out: dict = {name: [_exif_text(own[keys[0]])] if keys[0] in own and not _exif_blank(keys[0], own[keys[0]]) else []
                 for name, keys in COPY_STATEMENTS.items()}
    stars = own.get(EXIF_STARS[0])
    out["Rating"] = [n for n in (_exif_numbers(stars, tiff.byteorder) if stars else None) or [] if n]
    return out


def block_statements(reading):
    """The same of the XMP and the IPTC of a BlockReading. A rating that is no number stays the text it is: it equals none
    of the source's."""
    out: dict = {name: [] for name in (*COPY_STATEMENTS, "Rating")}
    for key, value in reading.values.items():
        tag = iptc_tag(key)
        name = _STATEMENT_OF.get(f"IPTC:{tag}" if tag else _block_base(key))
        if not _block_empty(key, value) and (name or key in COPY_STARS):
            out[name or "Rating"] += [_block_text(value)] if name else [
                str(v) if _rating(v) is None else _rating(v) for v in _as_list(value)]
    return out


def block_copy_plan(source, tiff, exif_says, without=None):
    """What of the BlockReading `source` comes to the TIFF, whose own is `tiff` and whose EXIF says `exif_says`
    (exif_statements): a BlockCopy. What the TIFF has filled in stays, whatever the source says; the line names it
    where the two differ. Keywords are joined; the names of a place come together or not at all (COPY_PLACE). `without`:
    {"XMP" or "IPTC": why nothing of that block may come}. Reads nothing."""
    copy, merge, wanted, kept, left_out, cannot, warns = [], [], {}, [], [], [], []
    values: dict = {}
    for key, value in source.values.items():
        group, _, tag = key.partition(":")
        if group.startswith("XMP-"):
            if tag.split("-")[0] not in XMP_COPY.get(group[4:], ()):
                if group[4:] not in (*XMP_COPY, "x", "rdf", "xmpNote"):
                    left_out.append(group[4:])
                elif group[4:] in XMP_COPY and group[4:] not in _XMP_COPY_QUIET and not _block_empty(key, value):
                    left_out.append(f"{group[4:]}:{tag}")
                continue
        elif iptc_tag(key) and f"IPTC:{tag}" not in _BLOCK_OWN:
            key = f"IPTC:{tag}"
            # a dataset exiftool does not know, and a time without a zone: it would write the computer's into it
            if re.fullmatch(r"IPTC_\w+_\d+", tag) or (tag in IPTC_TIME_TAGS and not re.search(r"[+-]\d\d:?\d\d$", str(value))):
                cannot.append(key)
                continue
        else:
            continue
        if _block_empty(key, value):
            continue
        if key in source.twice or (key in _COPY_RATINGS and _rating(value) is None):    # which of the two? how many?
            cannot.append(key)
        else:
            values.setdefault(key, value)
    own_trouble = tiff.xmp_trouble or (f"{tiff.twice[0]} stands in it twice" if tiff.twice else "")
    for block, its, own in (("XMP", source.xmp_trouble, own_trouble), ("IPTC", source.iptc_trouble, tiff.iptc_trouble)):
        there = [k for k in values if k.startswith(block)]
        if its or (own and there):
            warns.append(f"{block} not copied, the {'source' if its else 'TIFF'}'s is not sound: {its or own}")
        elif there and block in (without or {}):
            warns.append(f"{block} not copied: {without[block]}")
        else:
            continue
        for key in there:
            del values[key]
    mine: dict = {}
    for key, value in tiff.values.items():
        if not _block_empty(key, value):
            tag = iptc_tag(key)
            mine.setdefault(f"IPTC:{tag}" if tag else key, value)
    bases = {_block_base(k) for k in mine}
    said = {name: texts + exif_says.get(name, []) for name, texts in block_statements(tiff).items()}
    moments = {_IPTC_MOMENTS[k] for k in mine if k in _IPTC_MOMENTS}
    moments = {day for day in moments if any(not _same_value(v, mine.get(k)) for k, v in values.items()
                                             if _IPTC_MOMENTS.get(k) == day)}
    stars = {key: _rating(values[key]) for key in COPY_STARS if key in values}
    own_place = any(_block_base(k) in COPY_PLACE for k in mine)
    for key, value in values.items():
        name = _STATEMENT_OF.get(_block_base(key)) or ("Rating" if key in _COPY_RATINGS else None)
        if own_place and _block_base(key) in COPY_PLACE:
            if key not in mine or (not _same_value(value, mine[key]) and _block_text(value) != _block_text(mine[key])):
                kept.append("place names")
        elif key in mine and key not in COPY_KEYWORDS:
            if not _same_value(value, mine[key]) and _block_text(value) != _block_text(mine[key]):
                kept.append(name or key)
        elif key in COPY_KEYWORDS and key in mine:
            own_list = _as_list(mine[key])
            more = [v for v in _as_list(value) if not any(_same_value(v, w) for w in own_list)]
            if more:
                merge.append(key)
                wanted[key] = own_list + more
        elif _IPTC_MOMENTS.get(key) in moments:
            kept.append(f"IPTC:{_IPTC_MOMENTS[key]}")
        elif name and said[name] and not (
                stars.get(key, next(iter(stars.values()), None)) in said[name] if name == "Rating"
                else _block_text(value) in said[name]):
            kept.append(name)
        elif not name and _block_base(key) in bases:        # it has that text in another language
            kept.append(key)
        else:
            copy.append(key)
            wanted[key] = value
    cannot = [k for k in dict.fromkeys(cannot) if not _same_value(source.values.get(k), mine.get(k))]
    return BlockCopy(tuple(copy), tuple(merge), wanted, tuple(dict.fromkeys(kept)), tuple(sorted(set(left_out))),
                     tuple(cannot), tuple(warns))


def block_copy_args(plan, tag_source, has_iptc):
    """The exiftool arguments of a BlockCopy, [] when it brings nothing: first the TIFF's own that must be there for
    the rest -- its keywords, which `-+` adds to only when they are queued too, and with `has_iptc` (page 0 has an IPTC
    tag) its whole IPTC, so that a Latin caption is written anew in the characters the source brings (audit round
    28), without its times, which exiftool would give the computer's zone (audit round 32). By value (`#`)."""
    names = [*plan.copy, *plan.merge]
    if not names:
        return []
    iptc = any(k.startswith("IPTC:") for k in names)
    own = [f"-{k}#" for k in plan.merge if k.startswith("XMP")]
    if iptc and has_iptc:
        own += ["-IPTC:All#"] + [f"--IPTC:{t}" for t in IPTC_TIME_TAGS]
    out = ["-tagsfromfile", "@", *own] if own else []
    out += ["-tagsfromfile", tag_source] + [f"-{k}#" for k in plan.copy] + [f"-+{k}#" for k in plan.merge]
    out += ["-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet"] if iptc else []
    return out + (["-api", "NoDups=1"] if plan.merge else [])


def block_copy_diff(plan, before, after):
    """(what of the source did not arrive, what of the TIFF's own changed or went, what nobody asked for) in the XMP,
    the IPTC and the Photoshop resources: the BlockReadings of the TIFF and of the written file."""
    missing, changed, added = [], [], []

    def same(key, a, b):
        """IPTC has fields of a fixed length: exiftool fills the country code `BR` up to three letters."""
        return _same_value(a, b) or bool(iptc_tag(key) and isinstance(a, str) and isinstance(b, str)
                                         and a.rstrip(" ") == b.rstrip(" "))
    for key, value in plan.wanted.items():
        keys = [k for k in after.values if k == key or (iptc_tag(key) and iptc_tag(k) == iptc_tag(key))]
        there = [v for k in keys for v in _as_list(after.values[k])]
        if key in plan.merge or isinstance(value, list):
            if not all(any(_same_value(v, w) for w in there) for v in _as_list(value)):
                missing.append(key)
        elif not any(same(key, value, after.values[k]) for k in keys):
            missing.append(key)
    for key, value in before.values.items():
        if key in _BLOCK_OWN or _block_empty(key, value) and (key not in after.values or key in plan.wanted):
            continue
        if key in plan.merge:
            now = _as_list(after.values.get(key))
            if not all(any(_same_value(v, w) for w in now) for v in _as_list(value)):
                changed.append(key)
        elif key not in after.values or not same(key, value, after.values[key]):
            changed.append(key)
    added = [k for k in after.values if k not in before.values and k not in plan.wanted and k not in _BLOCK_OWN]
    for block, was, now in (("XMP", before.xmp_trouble, after.xmp_trouble or ", ".join(set(after.twice) - set(before.twice))), ("IPTC", before.iptc_trouble, after.iptc_trouble)):
        if now and not was:
            changed.append(f"{block} ({now})")
    return missing, changed, added


def same_photoshop_block(a, b):
    """Whether two Photoshop blocks (the bytes of tag 34377, or None) hold the same resources, the IPTC inside them
    (block_copy_diff compares its datasets) and its digest apart: exiftool writes both anew with the IPTC."""
    if a is None or b is None or a == b:
        return a == b
    try:
        x, y = ([r for r in tiffraw.photoshop_resources(v) if r[0] not in (0x0404, 0x0425)] for v in (a, b))
    except tiffraw.TiffRawError:
        return False
    return x == y


def unfollowed_pointer(path):
    """Why the gate of copy-exif could not vouch for the TIFF `path`, or "": a page holds SubIFDs, or a tag that
    points at something else nobody here compares (tiffraw.unfollowed). Asked before the write. "" too for a file
    tiffraw cannot read: tags_unreadable says that."""
    try:
        found = tiffraw.unfollowed(tiffraw.read_structure(path))
    except tiffraw.TiffRawError:
        return ""
    if not found:
        return ""
    page, code = found[0]
    return f"page {page} holds {'SubIFDs' if code == 330 else f'tag {code}, which points at something'}"


def tags_unreadable(path):
    """What of the TIFF `path` tiffraw cannot parse, so that tiff_metadata_diff cannot compare its tags
    -- a tag given twice, a type of Exif 3, no TIFF at all --, or "". "" too for a file that cannot be
    opened: the steps after this one say why (open_problem). Asked by copy-exif before its ZIP, which
    replaces the TIFF with no copy kept (audit round 60, the whole-series review's m1)."""
    try:
        tiffraw.read_structure(path)
    except tiffraw.TiffRawError as e:
        return "" if open_problem(path) else one_line(str(e))[:120]
    return ""


def tiff_metadata_diff(src, dst, lost_ok=(), thumb_page=False, may_change=frozenset(),
                       timeout=None):
    """The metadata gate of a rewrite (audit round 36, F2-1-01, F2-1-12; decisions 2, 45): what
    `src` has and `dst`, the TIFF this run wrote from it, does not -- [] when the written file
    carries it all. Read by an independent reader, never by the tools that wrote the file:

    a. pages: page 0 with page 0; the others in order -- with `thumb_page` (a thumbnail page
       this run made) page 0 alone (_page_pairs);
    b. per page, with tiffraw: the same width and height; every tag of the source but the
       STRUCTURAL_TAGS is on the written page (`lost_ok`: the codes the caller already reported lost), with the same
       value (_same_tag) unless REWRITE_MAY_CHANGE (and, on a page the source marks as a
       thumbnail, THUMBNAIL_PAGE_MAY_CHANGE; and `may_change`, the caller's own list:
       PADDED_MAY_CHANGE for the padded conversion) says otherwise -- a tag in them must
       still be THERE;
    c. ONE exiftool reading of both files (METADATA_READING, with `-u`: the tags exiftool does
       not know too; round 48): every value of a group that is not _DIFF_NOT_COMPARED -- XMP
       field (structs field by field), IPTC dataset of every block (IPTC2 is the Photoshop
       block's), EXIF, GPS, Interoperability, Photoshop, PrintIM and maker-note tag (round 39;
       the file offsets of MAKER_NOTE_OFFSET_TAGS by presence only), and any other group -- of
       the source is in the written file with the same value (text exact, numbers to
       _NUMBER_TOLERANCE); the History is the source's entries, then entries of this toolkit.

    A sentence per difference, the first one first; one that says the written file lost
    something is a Lost. A file either reader cannot read is a sentence too (fail CLOSED): never
    "the same". Reads only, writes nothing.

    It does not tell folded directories apart (audit round 62): exiftool reads the EXIF, GPS and
    Interop directory of every page and SubIFD under page 0's names, and (c) keeps one value per tag.
    The writers refuse such a file before they write (folded_directory). A copy an older version
    wrote of one always lost a pointer (carry_missing_tags never carries a pointer), which (b) sees as
    a Lost, so the purge keeps its backup and Restore puts the original back. A non-Lost sentence for
    it here would make Restore keep the copy with the wrong date instead."""
    out = []
    try:
        s = tiffraw.read_structure(src)
        d = tiffraw.read_structure(dst)
    except tiffraw.TiffRawError as e:
        return [f"the tags cannot be read ({e})"]
    if not thumb_page and len(s.pages) != len(d.pages):
        out.append(f"{len(s.pages)} page(s) -> {len(d.pages)}")
    lost_ok = set(lost_ok)
    for si, di in _page_pairs(s, d, thumb_page):
        sp, dp = s.pages[si], d.pages[di]
        may = REWRITE_MAY_CHANGE | frozenset(may_change) | (
            THUMBNAIL_PAGE_MAY_CHANGE if _is_reduced(sp, s.byteorder) else frozenset())
        # `magick compare` repeats the edge of the smaller picture: a cut whose missing part repeats
        # the edge (a flat border) is RMSE 0, exit 0 (audit round 53), so the size is compared here.
        size = [[tiffraw.numbers(p.tags[c], bo) if c in p.tags else None for c in (256, 257)]
                for p, bo in ((sp, s.byteorder), (dp, d.byteorder))]
        if size[0] != size[1]:
            out.append(f"page {si}: {_short(size[0])} -> {_short(size[1])} pixels")
        for code in sorted(sp.tags):
            if code in STRUCTURAL_TAGS or code in lost_ok:
                continue
            if code not in dp.tags:
                out.append(Lost(f"page {si}: tag {code} lost"))
            elif code not in may and not _same_tag(sp.tags[code], s.byteorder, dp.tags[code],
                                                     d.byteorder):
                a = tiffraw.numbers(sp.tags[code], s.byteorder)
                b = tiffraw.numbers(dp.tags[code], d.byteorder)
                out.append(f"page {si}: tag {code} " + (f"{_short(a)} -> {_short(b)}"
                                                         if a is not None and b is not None
                                                         else "changed"))
    try:
        a, b = metadata_readings([src, dst], timeout)
    except (ToolError, ValueError) as e:
        return out + [f"the metadata cannot be read ({one_line(str(e))[:200]})"]
    for key, va in a.items():
        if not diff_compared(key):
            continue
        if key not in b:
            # An EMPTY value carries nothing: exiftool drops an empty XMP list when it writes
            # the packet again for the History entry (Exposure X6's alienexposure:virtualpaths).
            if va not in ("", [], {}):
                out.append(Lost(f"{key} lost"))
        elif not (_same_value(va, b[key]) or _is_maker_note_offset(key)
                  or _follows_the_tiff(key, va, b[key], s.pages[0], s.byteorder)):
            gone = _items_lost(va, b[key])
            changed = f"{key}: {_short(va)} -> {_short(b[key])}"
            out.append(Lost(f"{changed}: {gone} of {len(va)} items lost") if gone else changed)
    ha, hb = (_as_list(x.get("XMP-xmpMM:History")) for x in (a, b))
    if len(hb) < len(ha) or not all(map(_same_value, ha, hb[:len(ha)])):
        out.append(Lost("XMP-xmpMM:History: the source's entries are not all kept"))
    elif any(not (isinstance(e, dict) and str(e.get("SoftwareAgent", "")).startswith(
            TOOLKIT_NAME + " ")) for e in hb[len(ha):]):
        out.append("XMP-xmpMM:History: an entry that is not this toolkit's was added")
    return out


def _follows_the_tiff(key, va, vb, page, bo):
    """Two values of a source that the writers replace with nothing lost (the checker's B2 of audit
    round 55), each by the one value they write:
    - the resolution inside the Photoshop block, and the unit Photoshop shows it in: ImageMagick
      sets them to the TIFF's own (tags 282, 283 and 296 of `page`, the source's page 0). copy-exif
      puts the JPEG's 300 dpi on a TIFF whose block still says 240; compress meets such a TIFF
      later. Always pixels per inch in the block, whatever the unit, to 1/65536;
    - an XMP `Flash` with nothing in it: exiftool writes one whose every field is 0, whatever the
      EXIF Flash says.
    Any other new value is a difference like any other."""
    if key == "XMP-exif:Flash":
        return va in ("", {}) and isinstance(vb, dict) and not any(vb.values())
    group, _, tag = key.partition(":")
    code = {"XResolution": 282, "DisplayedUnitsX": 282,
            "YResolution": 283, "DisplayedUnitsY": 283}.get(tag)
    if group != "Photoshop" or code is None or not isinstance(vb, (int, float)):
        return False
    value, unit = ((tiffraw.numbers(page.tags[c], bo) or [None])[0] if c in page.tags else default
                   for c, default in ((code, None), (296, 2)))
    if value is None or unit not in (2, 3):
        return False
    if tag.startswith("Displayed"):
        return vb == unit - 1
    ppi = value * (2.54 if unit == 3 else 1)
    return abs(vb - ppi) <= 2 / 65536 + _NUMBER_TOLERANCE * ppi


def _items_lost(a, b):
    """How many items of the list `a` (the source's value) the written value `b` lost, when
    every item of `b` is one of them (_same_value, each matched once) and there are fewer: a
    list that only got SHORTER (one of two IPTC:Keywords removed; exiftool reads a list of one
    as a plain value). 0 for any other change -- a value that changed, or an item `a` has not.
    Such a difference is a Lost sentence: the wizard's purge keeps the backup on it, and
    Restore puts the original back over a copy whose every difference is one (round 41's
    checker, m6; audit round 44)."""
    if not isinstance(a, list):
        return 0
    rest = list(a)
    for item in _as_list(b):
        hit = next((i for i, x in enumerate(rest) if _same_value(x, item)), None)
        if hit is None:
            return 0
        del rest[hit]
    return len(rest)


def _is_maker_note_offset(key):
    """A maker-note key ("MakerNotes:<maker>:<tag>") whose tag is in MAKER_NOTE_OFFSET_TAGS."""
    return key.startswith("MakerNotes:") and key.rsplit(":", 1)[-1] in MAKER_NOTE_OFFSET_TAGS


def _diff_keys(answer):
    """exiftool's -G0:1 reading as the comparator names it: the family-1 group ("XMP-dc:...",
    "ExifIFD:...", "IPTC:..."), and a maker note's "MakerNotes:<maker>:<tag>" -- its family-1
    group is the maker's name, so it is kept under its family 0 (audit round 39).
    exiftool writes ONE group when the two families have the same name: "IPTC:Keywords",
    "Photoshop:XResolution", never "IPTC:IPTC:Keywords" -- such a key is already the family-1
    name and stays as it is (cutting its first part left "Keywords", a key without a group: the
    first version of this function made the gate blind to IPTC and Photoshop, round 39's
    checker, B-1)."""
    out = {}
    for key, value in answer.items():
        parts = key.split(":")
        out[key if parts[0] == "MakerNotes" or len(parts) < 3 else ":".join(parts[1:])] = value
    return out


def _as_list(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]

def tiff_has_only_subfile_pages(path, page_count, allowed=("REDUCEDIMAGE", "REDUCED", "MASK", "PAGE"),
                                timeout=30):
    """True when every page after the first is a thumbnail/preview: its subfiletype is in
    `allowed`, OR it is strictly smaller than the main image (the tag alone is unreliable:
    ImageMagick stamps PAGE on every page it rewrites). A full-size extra page with an
    empty or unlisted tag is a real page (scanner IR, a layer, a second photo). A page that
    cannot be classified fails closed.

    `-ping` (v3.1.1), as tiff_page_count since v3.1: each page's marker and size come from
    its directory. The full identify decoded every page -- 0.3 s for a 45 MP Capture One
    export, which is always multi-page (its thumbnail page) -- for the same answers (95 real
    TIFFs read both ways). Whether the pixels decode is not this probe's question:
    zip_integrity and pixel_identical answer it."""
    if page_count <= 1:
        return True
    r = magick_probe(["identify", "-ping", "-format", "%[tiff:subfiletype]|%w|%h\n",
                      magick_input(path)], timeout)
    if r.timed_out or r.exit_code != 0:
        return False
    lines = [ln for ln in r.lines if ln.strip()]
    if len(lines) < page_count:
        return False

    def _wh(line):
        parts = line.strip().split("|")
        w = h = 0
        if len(parts) >= 3:
            if re.fullmatch(r"\s*[+-]?\d+\s*", parts[1]):
                w = int(parts[1])
            if re.fullmatch(r"\s*[+-]?\d+\s*", parts[2]):
                h = int(parts[2])
        return parts[0].strip(), w, h

    _st0, main_w, main_h = _wh(lines[0])
    allowed_u = {a.upper() for a in allowed}
    for i in range(1, page_count):
        st, w, h = _wh(lines[i])
        if st.upper() in allowed_u:
            continue
        reduced = (main_w > 0 and main_h > 0 and w > 0 and h > 0 and w < main_w and h < main_h)
        if not reduced:
            return False
    return True


def tiff_has_thumbnail_page(path, timeout=30):
    """True when a page of the TIFF is tagged REDUCEDIMAGE (an embedded thumbnail). The
    markers come from the directories (`-ping`, v3.1.1): no page is decoded."""
    r = magick_probe(["identify", "-ping", "-format", "%[tiff:subfiletype]\\n",
                      magick_input(path)], timeout)
    return any(ln.strip().upper() in THUMBNAIL_PAGE_TYPES for ln in r.lines)


_SUBFILE_LINE = re.compile(r"^\[IFD(\d+)\]\s+SubfileType:\s*(\d+)\s*$")


def _parse_subfile_types(out):
    """{ifd index: numeric SubfileType} of the IFDs whose line exiftool printed (`-a -G1 -s
    -s -n -SubfileType`). Read with exiftool: magick's `%[tiff:subfiletype]` is empty both
    when the tag is absent and when it is 0, and every scanner TIFF carries an explicit 0."""
    types = {}
    for line in out.split("\n"):
        m = _SUBFILE_LINE.match(line)
        if m:
            types[int(m.group(1))] = int(m.group(2))
    return types


def subfile_marker_args(src, types, timeout=30):
    """The exiftool assignments that put the source's per-page NewSubfileType markers back
    on a TIFF magick wrote from it (finish_written_tiff writes them). ImageMagick rewrites
    every page and does not keep the tag: a REDUCEDIMAGE thumbnail comes back as PAGE, and
    an IR MASK page as what viewers take for a regular image. A page that had no marker gets
    whatever magick stamped on it cleared; an explicit 0 is written back, not deleted.

    `types`: the source's markers as tiff_facts read them. [] when there is nothing to
    restore (one page), None when the source's page count cannot be read (fail closed: the
    restore counts as failed)."""
    pc = tiff_page_count(src, timeout)
    if not pc.ok:
        return None
    if pc.count <= 1:
        return []
    if types is None:
        return None
    return subfile_marker_list(pc.count, types)


def subfile_marker_list(page_count, types):
    """The marker assignments for a file of `page_count` pages whose source carried `types`
    ({ifd: SubfileType}): the value back where the source had one (an explicit 0 included),
    the tag cleared where it had none. [] for one page: magick only stamps PAGE on a
    multi-page write. The wizard's padded conversion builds its list here too."""
    if page_count <= 1:
        return []
    return [f"-IFD{i}:SubfileType#={types[i]}" if i in types else f"-IFD{i}:SubfileType="
            for i in range(page_count)]

def thumbnail_marker_list(types):
    """The page markers of a --generate-thumbnail output (finish_written_tiff writes them
    with the metadata): page 0 keeps the marker the SOURCE had on its main image (absent
    stays absent), page 1 is stamped REDUCEDIMAGE (1). magick stamps PAGE on every page of a
    multi-page write, so both have to be written. `types`: the source's markers as tiff_facts
    read them. Until v3.1.1-rc1 a read and a rewrite of their own (set_tiff_thumb_markers)."""
    main_tag = f"-IFD0:SubfileType#={types[0]}" if 0 in types else "-IFD0:SubfileType="
    return [main_tag, "-IFD1:SubfileType#=1"]


def history_agent():
    return f"tiff-workflow {TOOLKIT_VERSION} ({TOOLKIT_URL})"


def _history_when():
    """Now, as the When of a History entry: 2026-12-22T21:05:07+09:00."""
    now = datetime.now().astimezone()
    off = now.strftime("%z")
    return now.strftime("%Y-%m-%dT%H:%M:%S") + (off[:3] + ":" + off[3:5] if off else "")


def history_recorded(path, when):
    """Whether page 0 of the TIFF at `path` holds a History entry of this toolkit of the moment `when`, read
    from the packet's own bytes (tag 700; exiftool writes UTF-8). exiftool drops every XMP edit of a command
    where the packet holds one property twice or only zero bytes, and exits 0 (audit round 63): the entry was
    believed to be there, and in the padded conversion it is the only record of the 16 bits."""
    try:
        packet = tiffraw.read_structure(path).pages[0].tags.get(700)
    except tiffraw.TiffRawError:
        return False
    return (packet is not None and packet.value is not None
            and when.encode() in packet.value and history_agent().encode() in packet.value)


def _history_assignment(parameters, append=False, when=None):
    """The exiftool assignment that adds this rewrite to xmpMM:History (Action, When,
    SoftwareAgent, Parameters); earlier entries (Capture One, scanner software) are kept.
    It goes in the SAME command as the metadata copy (finish_written_tiff), and which
    operator depends on whether that copy writes the XMP:

    - the XMP is COPIED (`append` False): `=`. The copied list and this entry are queued
      together and REPLACE the list the file has -- the source's entries once, this one after
      them. `+=` there keeps the list magick carried over and adds the copied one to it: every
      earlier entry doubled (jxl-photo #531; measured again in v3.1.1).
    - the XMP is LEFT OUT of the copy because magick carried it byte for byte (`append` True,
      audit round 36): `+=`. Nothing is copied into the list, so `=` would REPLACE the
      source's entries with this one alone (measured); `+=` adds it after them.

    `when`: its moment (_history_when), now when not given. The values must stay free of the struct
    characters , { } [ ] |."""
    when = when or _history_when()
    op = "+=" if append else "="
    return (f"-XMP-xmpMM:History{op}{{Action=converted,When={when},"
            f"SoftwareAgent={history_agent()},Parameters={parameters}}}")


class Finished(NamedTuple):
    metadata: bool      # every tag of the source is on the written file
    markers: bool       # the page markers are back (True when there were none to put back)
    history: bool       # the xmpMM:History entry is written (True when none was asked for)
    lost: tuple = ()    # tag codes of the source that could not be carried (carry_missing_tags)


def finish_written_tiff(dst, tag_source, markers, history=None, src_iptc_times=(), src=None,
                        src_present=None, thumb_page=False, timeout=None):
    """The writes onto a TIFF magick just wrote, in ONE exiftool command, so the file is
    rewritten ONCE: the metadata from `tag_source`, then the deletions of what the writers
    invented (invented_tag_deletions), the page positions magick rounded
    (position_deletions) and magick's copy of an IPTC that lives in the Photoshop block
    (photoshop_iptc_copy_deletion), then the page `markers` (subfile_marker_args: [] =
    none to write, None = could not be read, so failed), then, with `history`, this rewrite
    in xmpMM:History (`history` is its Parameters text; _history_assignment says when it is
    `=` and when `+=`). Then the tags neither tool carried are appended (carry_missing_tags).
    Run before the gates, so they check the final bytes.

    `src`: the ORIGINAL source TIFF (default: `tag_source`, when that is the source itself).
    The copy leaves out each block magick already carried exactly (carried_groups, read from
    `src` and `dst`, audit round 36): only what magick does not carry is copied, by value.
    `src_present`: the WRITER_INVENTED_TAGS names the source has (tiff_facts' `present`);
    None = unknown, nothing is deleted. `thumb_page`: `dst` carries a thumbnail page this run
    made (page 1), so only page 0 is matched with the source.

    `src_iptc_times`: the IPTC times of the ORIGINAL source (tiff_facts) -- not of
    `tag_source`, which may be the container, where exiftool already added the computer's
    zone. When the IPTC is copied and `dst` holds them unchanged they are left out of the
    copy (audit round 32): one exiftool READ of `dst` more, never a write.

    Until v3.1.1-rc1 these were three commands, and exiftool writes the WHOLE file for each:
    a 215 MB ZIP of a 45 MP scan was written four times (magick + three), 861 MB on the
    staging disk. The one command gives the same bytes (84 of 87 varied real TIFFs, 7 of 8
    full size; the others keep an XMP namespace prefix the three commands in one exiftool
    process renamed).

    Verdicts, all from the one command: the metadata as before (status 0 and the source was
    opened), the markers by the status, the History by the status and no "error" in what
    exiftool printed (its paths taken out first, without_paths) -- a warning about any part
    now fails the History too (the safe side) -- and by the entry itself, read back from the written
    file (history_recorded, audit round 63). FAIL-CLOSED: exiftool that cannot be started
    fails all three; never raises for it."""
    original = tag_source if src is None else src
    carried = carried_groups(original, dst)
    keep = []
    if src_iptc_times and "IPTC" not in carried:
        try:
            keep = iptc_times_kept_args(src_iptc_times,
                                        iptc_times(dst, **_timeout_arg(timeout)))
        except ToolError:
            keep = []       # cannot tell: copied as before, never lost
    try:
        dst_structure = tiffraw.read_structure(dst)
        pages = len(dst_structure.pages)
    except tiffraw.TiffRawError:
        dst_structure = None
        pages = 0
    try:
        src_structure = tiffraw.read_structure(original)
        raw_pages = pages       # the page tags go byte for byte (carry_missing_tags)
        if pages:
            carry_maker_note_condition(original, dst)
    except tiffraw.TiffRawError:
        src_structure = None
        raw_pages = 0           # the original cannot be read raw: copied by exiftool as before
    command = _restore_metadata_args(tag_source, dst, keep, carried, raw_pages)
    extra = invented_tag_deletions(src_present, pages) if pages else []
    if src_structure is not None:
        extra += position_deletions(src_structure, raw_pages, thumb_page)
        if dst_structure is not None:
            extra += photoshop_iptc_copy_deletion(src_structure, dst_structure, carried)
    extra += list(markers or [])
    if history is not None:
        when = _history_when()
        extra.append(_history_assignment(history, append="XMP" in carried, when=when))
    command = command[:-1] + extra + command[-1:]
    try:
        r = exiftool_commands([command], **_timeout_arg(timeout))[0]
    except ToolError:
        r = ExifResult(-1, "")
    said = without_paths(r.output, [tag_source, dst, original])
    metadata = _metadata_restored(r, [tag_source, dst, original])
    done_markers = markers is not None and (not markers or r.status == 0)
    done_history = history is None or (r.status == 0 and not re.search("error", said, re.I)
                                       and history_recorded(dst, when))
    lost = carry_missing_tags(original, dst, thumb_page) if r.status == 0 else ()
    return Finished(metadata, done_markers, done_history, lost)

class ThumbSafe(NamedTuple):
    ok: bool
    page_count: int
    reason: str


def marked_thumbnail(marked, w, h, main_w, main_h):
    """The MARKED half of the thumbnail rule, from facts the caller read: a page marked
    REDUCEDIMAGE (`marked`) and strictly smaller than page 0 (`main_w` x `main_h`) on both
    sides. The wizard's purge (_image_page_indices) asks this alone; --generate-thumbnail asks the
    whole rule (thumbnail_page_refusal)."""
    return bool(marked) and main_w > 0 and main_h > 0 and 0 < w < main_w and 0 < h < main_h


def thumbnail_page_refusal(structure, index):
    """"" when page `index` of a tiffraw structure is a thumbnail --generate-thumbnail may drop
    (audit round 45, D-1; owner's answer Q9); else what it is, "WxH[, mask][, tags ...]".

    A thumbnail is never marked MASK, and is either MARKED (SubfileType REDUCEDIMAGE and
    strictly smaller than page 0 on both sides: marked_thumbnail) or a CAMERA's (strictly
    smaller, its long side at most THUMBNAIL_UNMARKED_MAX_SIDE), and holds nothing of its own: no tag
    outside THUMBNAIL_PAGE_OWN. Read with tiffraw alone (no magick: no [ ] glob). Safe Mode's
    rule (tiff_has_only_subfile_pages) answers another question and is not this one."""
    bo = structure.byteorder

    def first(page, code, default=0):
        t = page.tags.get(code)
        v = tiffraw.numbers(t, bo) if t is not None else None
        return int(v[0]) if v else default
    main, page = structure.pages[0], structure.pages[index]
    main_w, main_h = first(main, 256), first(main, 257)
    w, h = first(page, 256), first(page, 257)
    subfile = first(page, 254)
    own = sorted(code for code in page.tags if code not in THUMBNAIL_PAGE_OWN)
    smaller = main_w > 0 and main_h > 0 and 0 < w < main_w and 0 < h < main_h
    # A MASK page is never a thumbnail, whatever else it is marked (audit round 46, m1 of round
    # 45's checker: SubfileType 5 = REDUCEDIMAGE + MASK passed the marked half and was dropped).
    thumb = not subfile & 4 and (
        marked_thumbnail(subfile & 1, w, h, main_w, main_h)
        or (smaller and max(w, h) <= THUMBNAIL_UNMARKED_MAX_SIDE))
    if thumb and not own:
        return ""
    return (f"{w}x{h}" + (", mask" if subfile & 4 else "")
            + (f", tags {' '.join(str(c) for c in own)}" if own else ""))


def thumbnail_safe_source(path, timeout=30):
    """Whether --generate-thumbnail may rewrite `path`: the thumbnail path rebuilds the file
    from page 0 only, so EVERY other page of the source is dropped. Replacing a thumbnail is
    the intent (reason "thumb-replaced"); dropping anything else -- a scanner IR (MASK) page, a
    layer, a second photo, a preview that holds a tag of its own -- is data loss, and no later
    gate can see it (a page-short file still decodes). Every page after the first must be a
    thumbnail by thumbnail_page_refusal (audit round 45, D-1: until then Safe Mode's rule, a
    marker OR a smaller page, let a smaller real image go). Read with tiffraw: a file it cannot
    read fails closed. `timeout` is no longer used (the signature is the callers')."""
    try:
        s = tiffraw.read_structure(path)
    except tiffraw.TiffRawError as e:
        return ThumbSafe(False, 0, f"pages unreadable ({e})")
    if len(s.pages) <= 1:
        return ThumbSafe(True, len(s.pages), "")
    for i in range(1, len(s.pages)):
        what = thumbnail_page_refusal(s, i)
        if what:
            return ThumbSafe(False, len(s.pages), f"would drop page {i} ({what}): not a thumbnail")
    return ThumbSafe(True, len(s.pages), "thumb-replaced")


_LAYOUT_LINE = re.compile(
    r"^\[IFD(\d+)\]\s+(SamplesPerPixel|PhotometricInterpretation|ExtraSamples|BitsPerSample"
    r"|SampleFormat):\s*(.*?)\s*$")


def layout_alpha(page):
    """The alpha field of one tiff_sample_layout page ("" = no alpha)."""
    parts = str(page).split("/")
    return parts[4] if len(parts) >= 5 else ""


def tiff_sample_layout(path):
    """The sample layout of every page of a TIFF, read with exiftool, one
    "<class>/<spp>/<bits>/<format>/<alpha>" per IFD in page order. class: gray (Photometric
    0/1), rgb (2, and 6 = YCbCr, which decodes to RGB), else "p<n>". format: SampleFormat (1
    unsigned, 2 signed, 3 float; absent = 1, TIFF 6.0), one number when every sample has the
    same, else each one. alpha: the ExtraSamples values that are alpha (1 associated, 2
    unassociated); 0 (a scanner's IR channel) and an absent tag both count as no alpha.
    ImageMagick 7.1.2 writes a signed int16 or int8 page as unsigned, a uint32 page as
    float and a float16 page as uint16, with the same class, samples and bits, and its own
    compare calls most of them identical (audit round 37): the format is part of the layout.

    ImageMagick's TIFF writer picks the output layout from the PIXELS, not from the source
    tags: an RGB file whose every pixel has R=G=B (black-and-white film scanned in RGB) was
    written as a ONE-channel grayscale TIFF with the RGB ICC profile still embedded, and
    the pixel gates decode both through magick, where gray and neutral RGB are equal (audit
    round 28). FAIL-CLOSED: any read or parse failure raises ToolError."""
    return _parse_layout(_read_tags(path, "the sample layout"), path)


#: what tiff_facts and tiff_sample_layout read: the layout tags as numbers (`#`), the
#: compression as the text the SKIP lines print, the size of page 0 (--zip-predictor's probe),
#: the IPTC times (the metadata copy leaves them as they are, audit round 32).
#: The WRITER_INVENTED_TAGS and DIRECTORY_VERSION_TAGS too, by name on every IFD (audit round
#: 36): the copy deletes the ones the source does not have.
_INVENTED_NAMES = tuple(dict.fromkeys(n.split(":")[1]
                                      for n in WRITER_INVENTED_TAGS + DIRECTORY_VERSION_TAGS))
_FACT_TAGS = (["-IFD0:Compression", "-SamplesPerPixel#", "-PhotometricInterpretation#",
               "-ExtraSamples#", "-BitsPerSample#", "-SampleFormat#", "-SubfileType#",
               "-IFD0:ImageWidth#",
               "-IFD0:ImageHeight#"] + IPTC_TIME_READ_ARGS
              + [f"-{n}#" for n in _INVENTED_NAMES])
_COMPRESSION_LINE = re.compile(r"^\[IFD0\]\s+Compression:\s*(.*?)\s*$")
_DIMENSION_LINE = re.compile(r"^\[IFD0\]\s+(ImageWidth|ImageHeight):\s*(\d+)\s*$")
_INVENTED_LINE = re.compile(r"^\[(\w+)\]\s+(" + "|".join(_INVENTED_NAMES) + r"):")


def _read_tags(path, what, timeout=None):
    """The _FACT_TAGS of every IFD of `path` (exiftool -a -G1 -s -s); ToolError when
    exiftool fails."""
    try:
        return exiftool(["-a", "-G1", "-s", "-s"] + _FACT_TAGS + [path],
                        **_timeout_arg(timeout))
    except ToolError:
        raise
    except Exception as e:
        raise ToolError(f"cannot read {what} of {path}: {e}") from e


class TiffFacts(NamedTuple):
    compression: str        # IFD0:Compression as text; "" when IFD0 has none
    pages: Optional[list]   # tiff_sample_layout's answer; None when it cannot vouch for one
    subfile_types: dict     # {ifd: SubfileType} of the IFDs that carry the tag
    width: int = 0          # page 0's size in pixels; 0 when it was not read
    height: int = 0
    iptc_times: tuple = ()  # ((tag, value), ...): parse_iptc_times
    present: Optional[frozenset] = None  # the "Group:Tag" names of _INVENTED_NAMES it has


def tiff_facts(path, timeout=None):
    """What a rewrite needs to know of its source, in ONE exiftool read (v3.1: three reads
    until then): the IFD0 compression, the sample layout of every page and the per-page
    SubfileType markers. Raises ToolError when exiftool fails; a layout it cannot vouch for
    is pages=None, which the caller refuses as before -- a file it never rewrites (already
    compressed) is not refused for it."""
    out = _read_tags(path, "the tags", timeout)
    try:
        pages = _parse_layout(out, path)
    except ToolError:
        pages = None
    comp = ""
    dims = {}
    present = set()
    for line in out.split("\n"):
        m = _COMPRESSION_LINE.match(line)
        if m and not comp:
            comp = m.group(1)
        d = _DIMENSION_LINE.match(line)
        if d:
            dims.setdefault(d.group(1), int(d.group(2)))
        v = _INVENTED_LINE.match(line)
        if v:
            present.add(f"{v.group(1)}:{v.group(2)}")
    return TiffFacts(comp, pages, _parse_subfile_types(out), dims.get("ImageWidth", 0),
                     dims.get("ImageHeight", 0), parse_iptc_times(out), frozenset(present))


def _parse_layout(out, path):
    """tiff_sample_layout's pages from what _read_tags printed; ToolError when the IFDs
    do not describe a layout this can vouch for."""
    ifds = {}
    for line in out.split("\n"):
        m = _LAYOUT_LINE.match(line)
        if m:
            ifds.setdefault(int(m.group(1)), {})[m.group(2)] = m.group(3)
    pages = []
    i = 0
    while i in ifds:
        t = ifds[i]
        if "PhotometricInterpretation" not in t:
            raise ToolError(f"IFD{i} of {path} has no PhotometricInterpretation", out, 0)
        ph = t["PhotometricInterpretation"].strip()
        cls = "p" + ph
        if ph in ("0", "1"):
            cls = "gray"
        elif ph in ("2", "6"):
            cls = "rgb"
        spp = t["SamplesPerPixel"].strip() if "SamplesPerPixel" in t else "1"
        bit_values = t["BitsPerSample"].split() if "BitsPerSample" in t else ["1"]
        # ONE value for several samples is a shorthand libtiff and magick read as that value for
        # each (tiffraw._chunks too); magick writes it out in full, so the source's "16" never
        # matched the copy's "16,16,16" and a healthy file was refused on every run (audit
        # round 46, D-4).
        if len(bit_values) == 1 and spp.isdigit() and int(spp) > 1:
            bit_values = bit_values * int(spp)
        bits = ",".join(bit_values)
        fmts = t["SampleFormat"].split() if "SampleFormat" in t else []
        fmt = (fmts[0] if len(set(fmts)) == 1 else ",".join(fmts)) if fmts else "1"
        alpha = []
        if "ExtraSamples" in t:
            alpha = [v for v in t["ExtraSamples"].split() if v in ("1", "2")]
        pages.append(f"{cls}/{spp}/{bits}/{fmt}/{','.join(alpha)}")
        i += 1
    # a gap in the IFD numbering (or no IFD0 at all) is not a layout this can vouch for
    if not pages or len(pages) != len(ifds):
        raise ToolError(f"the IFDs of {path} are not numbered 0..n", out, 0)
    return pages


def magick_keep_type_args(pages):
    """The magick write options that keep the source's channel layout: `-type TrueColor`
    when every page is RGB without alpha (a scanner IR channel included), `-type
    TrueColorAlpha` when every page is RGB with alpha, plus `-define tiff:alpha=associated`
    when all that alpha is associated. Anything else -- a gray page, a mixed file -- gets no
    options: -type applies to every page of the write, and tiff_sample_layout_kept refuses
    the result instead."""
    if not pages:
        return []
    with_alpha = 0
    associated_only = True
    for p in pages:
        if str(p).split("/")[0] != "rgb":
            return []
        alpha = layout_alpha(p)
        if alpha:
            with_alpha += 1
            if any(a != "1" for a in alpha.split(",")):
                associated_only = False
    if with_alpha == 0:
        return ["-type", "TrueColor"]
    if with_alpha != len(pages):
        return []
    args = ["-type", "TrueColorAlpha"]
    if associated_only:
        args += ["-define", "tiff:alpha=associated"]
    return args


#: what a rewrite says of a file with floating-point samples (audit round 46, D-2; owner's answer
#: Q10): compress's SKIP, copy-exif's OK+SKIP-ZIP and the purge's refusal name it the same way.
FLOAT_NOT_REWRITTEN = "floating-point samples: ImageMagick would round them"


def layout_has_float(pages):
    """True when a page of a tiff_sample_layout holds floating-point samples (SampleFormat 3,
    on any of its samples). ImageMagick (Q16-HDRI) carries a sample through a float of its own:
    about 0.01% of float32 samples move by one unit in the last place, and EVERY float64 sample
    moves (relative error up to 6e-8, float32's precision); its pixel compare calls the result
    identical (audit round 46, D-2: d_float_precision.py). Such a file is never rewritten."""
    for p in pages or ():
        parts = str(p).split("/")
        if len(parts) >= 4 and "3" in parts[3].split(","):
            return True
    return False


def tiff_has_float_page(path):
    """layout_has_float of a file read with tiffraw (no tool): True/False, None when tiffraw
    cannot read it (the caller asks its own reading then, or refuses)."""
    try:
        s = tiffraw.read_structure(path)
    except (tiffraw.TiffRawError, OSError):
        return None
    for page in s.pages:
        t = page.tags.get(339)
        if t is None:
            continue
        values = tiffraw.numbers(t, s.byteorder)
        if values is None:
            return None
        if 3 in values:
            return True
    return False


#: The directories exiftool names as page 0's wherever they are (audit round 62): ExifIFD, GPS and
#: InteropIFD of any page, and of a SubIFD, have the group names of page 0's.
FOLDED_DIRECTORY_TAGS = {34665: "EXIF", 34853: "GPS", 40965: "Interoperability"}


def folded_directory(path):
    """"" or why exiftool would read a directory of `path` as page 0's: an EXIF, GPS or
    Interoperability directory (FOLDED_DIRECTORY_TAGS) of a page after page 0, or of a SubIFD; a
    SubIFD inside a SubIFD; a SubIFD that cannot be read (fail closed: nothing proves it holds no EXIF).
    compress and copy-exif ask it BEFORE they write, and leave such a file alone (audit round 62, B-1).

    Why: exiftool reads every page's (and every SubIFD's) EXIF, GPS and Interop directory under page
    0's names, and when it copies or writes them, the last one read wins. Measured on 3.4.0-dev29: compress's
    metadata copy wrote them all into page 0's, and its gate's reading (one value per tag) did not see
    it: modes 0/9 left page 0 with page 1's date, with `WARN (ZIP ok) [private tags lost: 34665]`.
    copy-exif wrote the camera's EXIF (and GPS) into page 1's or the SubIFD's directory too, in place,
    with `OK`.

    Read with tiffraw.page_tags (libtiff's rules, nothing else judged), then tiffraw.subifd_tags only
    for a file with a tag 330. A main chain tiffraw cannot read gives "": there is no verdict, and the
    writers refuse that file on their own (compress through written_wrong; copy-exif's --compress-zip
    through _zip_staged, round 60). Reads only, writes nothing, about 0.3 ms."""
    codes = set(FOLDED_DIRECTORY_TAGS)
    try:
        pages = tiffraw.page_tags(path, codes | {330})
    except tiffraw.TiffRawError:
        return ""
    for n, tags in enumerate(pages[1:], 1):
        for code, what in FOLDED_DIRECTORY_TAGS.items():
            if code in tags:
                return f"page {n} has its own {what} directory (tag {code})"
    with_subifds = [n for n, tags in enumerate(pages) if 330 in tags]
    if not with_subifds:
        return ""
    try:
        held = tiffraw.subifd_tags(path, codes)
    except tiffraw.TiffRawError as e:
        return f"page {getattr(e, 'page', with_subifds[0])} has a SubIFD that cannot be read"
    for n, found in enumerate(held):
        for code, what in FOLDED_DIRECTORY_TAGS.items():
            if code in found:
                return f"page {n} has a SubIFD with its own {what} directory (tag {code})"
        if 330 in found:
            return f"page {n} has a SubIFD inside a SubIFD (tag 330)"
    return ""


def folded_reason_tail(why, tail):
    """The end of a rule-A SKIP line after `why` (folded_directory's answer): `tail` when a directory
    was found; for a SubIFD that cannot be read, why the file is left alone instead (round 62 check,
    minor 2: "...cannot be read, which exiftool reads as page 0's" said something untrue)."""
    if why.endswith("cannot be read"):
        return ": nothing proves it holds no EXIF"
    return tail


class WrittenWrong(str):
    """A reason of written_wrong: what ImageMagick writes of this page is not the page. Mostly no
    compare that reads through ImageMagick can see it -- it reads both files the same way.
    `picture`: it READS the page as another picture, so a thumbnail of it is wrong too."""
    picture: bool

    def __new__(cls, text, picture=True):
        self = super().__new__(cls, text)
        self.picture = picture
        return self


#: The tags written_wrong judges a page by: BitsPerSample, PhotometricInterpretation,
#: SamplesPerPixel, PlanarConfiguration, ExtraSamples, SampleFormat.
_WRONG_PAGE_TAGS = (258, 262, 277, 284, 338, 339)
#: The most bits per whole-number sample that ImageMagick writes back exactly: it keeps a sample as
#: a 32-bit float. At 24 bits 127 of the 16.7 million values come back changed, at 28 nearly all.
_EXACT_BITS = 23
#: The depths at which ImageMagick writes a chunky page with ONE alpha wrong, by the samples of its
#: colour: gray and RGB, every depth from 1 to 23 measured. CMYK: none.
_ALPHA_DEPTHS_WRONG = {1: (1, 4), 3: (10,)}


def _page_written_wrong(index, tags):
    """written_wrong of one page (tiffraw.page_numbers: the _WRONG_PAGE_TAGS it has)."""
    def first(code, default):
        return tags[code][0] if tags.get(code) else default
    photometric, bits = first(262, None), first(258, 1)
    page = f"page {index}"
    if photometric == 6 and bits not in (8, 16):
        return WrittenWrong(f"{page} is YCbCr with {bits} bits per sample, which ImageMagick writes "
                            f"as RGB with some bright or dark colours turned around", picture=False)
    if photometric == 8:
        return WrittenWrong(f"{page} is CIELab, where ImageMagick writes every a or b of -1 as 0",
                            picture=False)
    samples, planar = first(277, 1), first(284, 1) == 2
    if photometric == 3:
        one_alpha = samples == 2 and first(338, 0) in (1, 2) and bits != 1
        if planar or (samples > 1 and not one_alpha):
            what = "marked PlanarConfiguration 2" if planar else "with an extra channel"
            return WrittenWrong(f"{page} is a palette page {what}, which ImageMagick reads as "
                                f"another picture")
    colours = {0: 1, 1: 1, 2: 3}.get(photometric, 0)
    if samples == colours + 1 and not planar and first(338, 0) in (1, 2) \
            and bits in _ALPHA_DEPTHS_WRONG.get(colours, ()):
        # gray of 1 bit is read as a negative too; the others are read right
        return WrittenWrong(f"{page} is {'gray' if colours == 1 else 'RGB'} with {bits} bit"
                            f"{'s' if bits > 1 else ''} per sample and an alpha, which ImageMagick "
                            f"{'reads and ' if bits == 1 else ''}writes wrong",
                            picture=bits == 1 or photometric == 0)
    if photometric in (0, 1) and samples > 1 and planar:
        return WrittenWrong(f"{page} is gray with an alpha or another extra channel, stored one "
                            f"channel after the other (PlanarConfiguration 2): ImageMagick writes "
                            f"only the last channel, not the picture")
    if photometric == 0 and (samples > 1 or planar or bits not in (1, 8, 16)):
        what = ("an alpha or another extra channel" if samples > 1 else
                "PlanarConfiguration 2" if planar else f"{bits} bits per sample")
        return WrittenWrong(f"{page} is gray with 0 = white (MinIsWhite) and {what}, which "
                            f"ImageMagick writes as a negative")
    # Last: a thumbnail of such a page is right, and "fine" here hid the wrong pictures above (audit
    # round 55b, the re-check's m1). Floating-point samples are another question (layout_has_float),
    # which every writer asks.
    if max(tags.get(258) or [1]) > _EXACT_BITS and first(339, 1) != 3:
        return WrittenWrong(f"{page} has {max(tags[258])} bits per sample: ImageMagick keeps "
                            f"{_EXACT_BITS} of them and writes the values changed", picture=False)
    return ""


def written_wrong(path, pages=None, picture=False, decode=True, stop=None):
    """The ONE question of audit round 55: does ImageMagick (7.1.2) write a page of this TIFF
    wrong, most of them the same way on both sides of every compare that reads through it? (Where
    the pixel compare does see it, modes 0-7 and 9 of compress make none.) The first such page
    and the true reason (a WrittenWrong), or "". `pages`: only these page numbers (None: all);
    `picture`: only what it reads as another PICTURE, the question of a thumbnail.

    The kinds, each found and measured with two readers that are not ImageMagick (rounds 54, 55:
    gray, RGB, CMYK, palette, CIELab and YCbCr, 1 to 32 bits, 0 to 2 extra samples, planar or not):
    - gray with any extra sample, planar (PlanarConfiguration 2): each channel is read over the
      one before, and the last one, an alpha, is written as the picture. The picture is lost;
    - gray with 0 = white (MinIsWhite): written as 0 = black, and the values are turned around
      only where the page has ONE sample, of 1, 8 or 16 bits, and is not marked planar (which
      means nothing for one sample). Anything else comes out as a negative;
    - one alpha at an odd depth (_ALPHA_DEPTHS_WRONG): gray of 1 bit is read as a negative (0 =
      black) and written with other pixels at the end of each row where the width is no multiple
      of 4; gray of 4 bits gets another alpha; RGB of 10 bits other samples everywhere;
    - a palette page that is planar, also with one sample, or has an extra channel that is not one
      alpha (by chance, the same file once right and once wrong): other colours;
    - CIELab: an a or b of -1 (255, or 65535) is written as 0, every other value as it is;
    - whole-number samples of more than 23 bits: values are rounded (_EXACT_BITS);
    - YCbCr of another depth than 8 or 16 bits: it becomes RGB, and a value outside the RGB range
      wraps around (a near-white pixel's blue of 255 is written as 0). It is read right.
    And, at any depth, a page whose header does not fit its samples (tiffraw.page_fits, the check of
    the padded conversion; audit round 58): it is read as far as the header says, and the copy
    holds that part alone. Never a question of `picture`. `decode` (audit round 59): the strips and
    tiles stored with Deflate, LZW or PackBits are decoded for it to their end -- in Python, a few MiB
    of LZW a second, with the interpreter held. False only where the original outlives the run (compress
    where the copy is written elsewhere -- modes 0 and 9 keep it in OLD_TIFFs, a copy mode writing to
    another folder leaves it --, copy-exif with --output-dir): Delete OLD_TIFFs and Restore ask it of the
    backup with `decode` before it can go; Diagnose, which writes nothing, without it (audit round 60).
    `stop`: asked between two strips, and between two blocks of a strip that is decoded (None: the
    stop of run_tasks, tasks_stopping); True raises tiffraw.TiffStopped (audit round 60: after Ctrl+C a
    decode went on for 22 seconds).

    Asked by everything that writes a file from what ImageMagick reads: compress, copy-exif
    --compress-zip, thumbnails, the padded conversion; and by Delete OLD_TIFFs and Restore, of a
    backup whose copy an earlier version wrote. Read from the file with tiffraw.page_numbers (no
    tool), which refuses less than read_structure: a file with a tag nobody knows converts.

    Raises tiffraw.TiffRawError when the file or one of the tags cannot be read. That is never
    "nothing wrong": the caller refuses."""
    for i, tags in enumerate(tiffraw.page_numbers(path, _WRONG_PAGE_TAGS,
                                                  None if pages is None else max(pages))):
        if pages is None or i in pages:
            wrong = _page_written_wrong(i, tags)
            if wrong and (wrong.picture or not picture):
                return wrong
    if not picture:
        # a page whose header does not fit its samples (audit round 58, round 57's m2): ImageMagick
        # goes by the header, and its copy holds the part of the samples the header names -- the
        # rest lost for good once Delete OLD_TIFFs lets the backup go. Its picture is the one every
        # reader shows: a thumbnail of it is right.
        for i, why in tiffraw.page_fits(path, pages, decode, stop or tasks_stopping):
            return WrittenWrong(f"page {i} does not fit its samples ({why}): ImageMagick reads only "
                                f"what its header says", picture=False)
    return ""


def pages_unreadable_line(path, name, error):
    """The ERROR result line of a file written_wrong cannot answer for (`error`: the TiffRawError
    it raised): why it does not open, or what in it cannot be read."""
    why = open_problem(path)
    return (f"ERROR (cannot be opened) | {name} | {why}" if why else
            f"ERROR (the pages cannot be read) | {name} | {one_line(str(error))[:200]}")


def associated_alpha_rewritable(path, pages, timeout=30):
    """False when a page carries ASSOCIATED alpha and the image is not fully opaque:
    ImageMagick un-premultiplies on read and re-premultiplies on write, and the alpha
    samples come back changed, even with -define tiff:alpha=associated; no gate that
    decodes through magick sees it. Opaque associated alpha comes back identical.
    Unreadable fails CLOSED."""
    assoc = False
    for p in pages:
        if "1" in layout_alpha(p).split(","):
            assoc = True
    if not assoc:
        return True
    r = magick_probe(["identify", "-format", "%[opaque]\n", magick_input(path)], timeout)
    if r.timed_out or r.exit_code != 0:
        return False
    lines = [ln for ln in r.lines if ln.strip()]
    if not lines:
        return False
    return all(ln.strip() == "True" for ln in lines)


def tiff_sample_layout_kept(src_pages, dst, main_page_only=False):
    """True only when `dst` has the sample layout `src_pages` describe: the same number of
    pages and, per page, the same color class, samples per pixel, bits per sample, sample
    format (audit round 37) and alpha kind. `main_page_only` compares page 0 alone (the --generate-thumbnail path builds a new
    page layout on purpose). Anything unreadable fails CLOSED."""
    if not src_pages:
        return False
    try:
        pages = tiff_sample_layout(dst)
    except ToolError:
        return False
    if main_page_only:
        return pages[0] == src_pages[0]
    if len(pages) != len(src_pages):
        return False
    return all(pages[i] == src_pages[i] for i in range(len(src_pages)))


def ifd0_compression(path):
    """IFD0:Compression as text ("Uncompressed", "Adobe Deflate", "LZW", ...). The main
    image is IFD0: plain -Compression prints one line per IFD, and a file whose thumbnail
    page was the compressed one was skipped as already compressed. Raises ToolError when
    exiftool fails or prints nothing."""
    out = exiftool(["-s", "-s", "-s", "-IFD0:Compression", path])
    lines = [ln for ln in out.split("\n") if ln.strip()]
    if not lines:
        raise ToolError(f"cannot read IFD0:Compression of {path}", out, 0)
    return lines[0].strip()


def is_compressed(comp, skip_lzw):
    """Whether an IFD0:Compression value counts as already compressed."""
    return bool(re.search("Deflate|ZIP|Adobe|LZW" if skip_lzw else "Deflate|ZIP|Adobe", comp, re.I))


def _batch_tags(paths, tags, chunk_size=400):
    """{lower-case full path: [the value of each of `tags`, "-" when absent]}: one exiftool
    -T run per `chunk_size` files instead of one per file. A chunk exiftool fails on is left
    out: its files are MISSING from the map, and the caller reads each one alone."""
    result = {}
    for off in range(0, len(paths), chunk_size):
        chunk = paths[off:off + chunk_size]
        try:
            out = exiftool(["-T", "-Directory", "-FileName"] + list(tags) + chunk)
        except ToolError:
            continue
        for line in out.split("\n"):
            cols = line.split("\t")
            if len(cols) < 2:
                continue
            full = norm_sep(join_path(cols[0], cols[1]))
            values = [c.strip() for c in cols[2:2 + len(tags)]]
            result[full.lower()] = values + ["-"] * (len(tags) - len(values))
    return result


def get_compression_map(paths, chunk_size=400):
    """{lower-case full path: IFD0 compression or "-"}: one exiftool run per `chunk_size`
    files instead of one per file. A file MISSING from the map is probed on its own by the
    caller: a failed chunk never changes a SKIP/compress decision."""
    return {k: v[0] for k, v in _batch_tags(paths, ["-IFD0:Compression"], chunk_size).items()}


# --- --recompress-zip ---------------------------------------------------------------
#
# A TIFF already compressed with Deflate but WITHOUT a predictor (Capture One's exports:
# level 6, no predictor, measured 15/11/2026) comes out about 10 % smaller when ImageMagick
# writes it again: it adds the horizontal predictor for 8 and 16 bits. Some images grow
# instead (one Capture One export, +39 %), so compress keeps a recompressed file only when it
# is smaller (its size gate).

class RecompressFacts(NamedTuple):
    """What decides whether a ZIP TIFF is worth recompressing: page 0's predictor, bits and
    photometric as exiftool prints the numbers ("-" when the tag is absent), the file's LAST
    xmpMM:History entry (its agent and parameters: the zipcheck record, zipcheck_recorded), and
    page 0's SampleFormat ("-" absent = 1, unsigned integer)."""
    predictor: str          # 1 none, 2 horizontal, 3 floating point
    bits: str               # BitsPerSample, one number per sample: "16 16 16"
    photometric: str        # 0/1 gray, 2 RGB, ...
    last_agent: str = ""
    last_params: str = ""
    sample_format: str = "-"    # 1 unsigned, 2 signed, 3 float; one number per sample


#: JSON, not -T: the History is a list of structures, and a -T column joins every entry's
#: fields with ", " -- other programs write commas in their Parameters.
_RECOMPRESS_ARGS = ["-j", "-struct", "-IFD0:Predictor#", "-IFD0:BitsPerSample#",
                    "-IFD0:PhotometricInterpretation#", "-IFD0:SampleFormat#",
                    "-XMP-xmpMM:History"]


def is_zip_compression(comp):
    """An IFD0:Compression value that is Deflate (8 "Adobe Deflate", 32946 "Deflate")."""
    return bool(re.search("Deflate|ZIP", str(comp), re.I))


def _recompress_facts_of(entry):
    def text(key):
        v = entry.get(key)
        return "-" if v is None else str(v)
    history = entry.get("History")
    if isinstance(history, dict):
        history = [history]
    last = history[-1] if isinstance(history, list) and history and isinstance(history[-1], dict) else {}
    return RecompressFacts(text("Predictor"), text("BitsPerSample"), text("PhotometricInterpretation"),
                           str(last.get("SoftwareAgent") or ""), str(last.get("Parameters") or ""),
                           text("SampleFormat"))


def get_recompress_facts(paths, chunk_size=400):
    """{lower-case full path: RecompressFacts}, one exiftool run per `chunk_size` files. A file
    missing from the map (a chunk exiftool could not answer as JSON) is read alone
    (recompress_facts)."""
    result = {}
    for off in range(0, len(paths), chunk_size):
        chunk = paths[off:off + chunk_size]
        try:
            # one unreadable file must not lose the answers of the others
            data = json.loads(exiftool(_RECOMPRESS_ARGS + chunk, check=False) or "[]")
        except (ToolError, ValueError):
            continue
        for entry in data if isinstance(data, list) else []:
            if isinstance(entry, dict) and entry.get("SourceFile") and not entry.get("Error"):
                result[norm_sep(entry["SourceFile"]).lower()] = _recompress_facts_of(entry)
    return result


def recompress_facts(path):
    """RecompressFacts of one file. Raises ToolError when exiftool fails or prints nothing
    usable: the caller refuses the file, it never guesses a predictor."""
    out = exiftool(_RECOMPRESS_ARGS + [path])
    try:
        data = json.loads(out)
        entry = data[0]
        if not isinstance(entry, dict) or entry.get("Error"):
            raise ValueError("no answer for the file")
    except (ValueError, IndexError, TypeError) as e:
        raise ToolError(f"cannot read the predictor of {path}: {e}", out, 0) from e
    return _recompress_facts_of(entry)


# --- The zipcheck record and the predictor probe ------------------------------------
#
# A file whose predictor tiff-workflow CHOSE (--zip-predictor auto, or a recompression kept
# because it was smaller than the original without one) says so in the xmpMM:History entry the
# rewrite writes anyway: its Parameters end in " - zipcheck 1 predictor 2" (or 1). No extra
# write, and the way jxl-photo keeps its own encode record (in its History entry; its reader
# skips other programs' entries). The record counts only while that entry is the file's LAST
# one: a later program's entry -- jxl-photo's encode and decode included, which carry the
# History into the JXL and back -- means the file was rewritten since.

ZIPCHECK_VERSION = 1
_ZIPCHECK_RE = re.compile(r"\bzipcheck (\d+) predictor ([12])\b")


def zipcheck_segment(predictor):
    """The end of the History Parameters of a file whose predictor was chosen. No struct
    character in it (see _history_assignment)."""
    return f" - zipcheck {ZIPCHECK_VERSION} predictor {int(predictor)}"


def zipcheck_recorded(facts):
    """The predictor (1 or 2) a zipcheck record of this version names, when the file's LAST
    History entry is tiff-workflow's and carries one; else None."""
    if facts is None or not str(facts.last_agent).startswith("tiff-workflow "):
        return None
    m = _ZIPCHECK_RE.search(str(facts.last_params))
    if not m or int(m.group(1)) != ZIPCHECK_VERSION:
        return None
    return int(m.group(2))


#: The sample of page 0 the predictor probe writes: four full-width bands of 16 rows at
#: 20/40/60/80 % of the height (measured 15/11/2026 on 31 varied scans and 22 Capture One
#: exports, the whole files written as compress writes them: no choice against the whole file
#: beyond the 2 % margin; on the 31 scans auto is 0.01 % from the best possible).
_PROBE_BANDS = (0.2, 0.4, 0.6, 0.8)
_PROBE_BAND_ROWS = 16


def predictor_probe(src, width, height, timeout=30, load_factor=1.0, write_args=()):
    """(bytes with the predictor, bytes without) of a SAMPLE of `src`'s page 0 written as ZIP:
    one magick reads the page once and writes the sample twice, two small files in the temp
    folder (a few MB for a 45 MP export), removed. The decision is taken on these so that the
    TIFF itself is written ONCE -- writing it both ways and keeping the smaller would add a full
    temporary TIFF per file. `write_args` are the write's own options (magick_keep_type_args):
    the sample must have the channels the file will have -- without `-type TrueColor` a
    scanner's IR channel is written another way and the sample measures another image (a
    VueScan RGB+IR scan: -47 % without the predictor in such a sample, -5.6 % in the file).
    None when the size is unknown or anything fails: the caller keeps the predictor, today's
    choice."""
    if width <= 0 or height <= 0:
        return None
    with_p, without_p = temp_file_path(".tif"), temp_file_path(".tif")
    page0 = magick_input(src, 0)
    if height <= _PROBE_BAND_ROWS * len(_PROBE_BANDS) * 2:
        sample = [page0]
    else:
        sample = [page0, "-write", "mpr:twprobe", "+delete"]
        for share in _PROBE_BANDS:
            sample += ["(", "mpr:twprobe", "-crop",
                       f"{width}x{_PROBE_BAND_ROWS}+0+{int(height * share)}", "+repage", ")"]
        sample.append("-append")
    args = (["-quiet"] + sample + ["+repage", "-compress", "zip"] + list(write_args)
            + ["-define", "tiff:predictor=2", "-write", magick_path_spec(with_p),
               "-define", "tiff:predictor=1", magick_path_spec(without_p)])
    try:
        r = magick_probe(args, _size_scaled_timeout(timeout, [src], load_factor))
        if r.timed_out or r.exit_code != 0:
            return None
        return os.path.getsize(with_p), os.path.getsize(without_p)
    except OSError:
        return None
    finally:
        remove_quietly(with_p)
        remove_quietly(without_p)


def predictor_choice_applies(pages):
    """Whether --zip-predictor auto has a choice to make for a file of this layout (`pages`, as
    tiff_sample_layout gives them; page 0 decides): ImageMagick writes ZIP with the horizontal
    predictor on its own for 8- and 16-bit gray, RGB and CMYK pages (min-is-white included: it
    writes those as min-is-black), and that is what the sample weighs against none. A float page
    is written with the floating-point predictor (3), a palette or a 1-bit page with none: auto
    leaves them as `on` does, with no probe and no record (measured 15/11/2026: a float file's
    History said "predictor 2" while it had 3)."""
    if not pages:
        return False
    parts = str(pages[0]).split("/")
    if len(parts) < 3 or parts[0] not in ("gray", "rgb", "p5"):
        return False
    bits = parts[2].split(",")
    return all(b in ("8", "16") for b in bits)


def recompress_candidate(comp, facts):
    """Whether --recompress-zip rewrites a file: Deflate on page 0, no predictor, 8 or 16
    bits in every sample, unsigned integers (SampleFormat absent or 1), gray or RGB (the
    layouts compress keeps; ImageMagick adds the predictor only to those). Anything else stays
    the SKIP of an already compressed file -- a signed or float sample included: the rewrite
    would change its format and the layout gate would refuse it only after writing, an ERROR
    on every run of a preset (audit round 37 checker)."""
    if not is_zip_compression(comp) or facts is None:
        return False
    if facts.predictor not in ("-", "", "1"):
        return False
    bits = facts.bits.split()
    if not bits or any(b not in ("8", "16") for b in bits):
        return False
    if any(f not in ("-", "1") for f in str(facts.sample_format).split()):
        return False
    return facts.photometric in ("0", "1", "2")


# --- Memory ---------------------------------------------------------

def memory_readings():
    """(physical RAM still available, memory the system can still commit), in bytes; an
    entry is None when it cannot be read. Windows: ullAvailPhys and ullAvailPageFile of
    GlobalMemoryStatusEx (RAM + pagefile not yet committed -- the limit WinError 1455
    reports). Elsewhere both are /proc/meminfo MemAvailable (no commit limit by default).
    The wizard's memory budget reads them too."""
    if IS_WINDOWS:
        class _MemoryStatusEx(ctypes.Structure):
            _fields_ = [("dwLength", ctypes.c_ulong), ("dwMemoryLoad", ctypes.c_ulong),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong),
                        ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong),
                        ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        try:
            st = _MemoryStatusEx()
            st.dwLength = ctypes.sizeof(st)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(st)):
                return None, None
            return int(st.ullAvailPhys), int(st.ullAvailPageFile)
        except Exception:
            return None, None
    try:
        with open("/proc/meminfo", "r", encoding="ascii", errors="replace") as fh:
            for line in fh:
                if line.startswith("MemAvailable:"):
                    v = int(line.split()[1]) * 1024
                    return v, v
    except (OSError, ValueError, IndexError):
        pass
    return None, None


def available_memory_bytes():
    """The smaller of the memory the system can still commit and the physical RAM still
    available, in bytes; None when it cannot be read."""
    phys, commit = memory_readings()
    if not IS_WINDOWS:
        return phys
    if phys is None or commit is None or commit <= 0 or phys <= 0:
        return None
    return min(commit, phys)

def max_image_pixels(paths, chunk_size=400):
    """Largest IFD0 width*height among the files, read by exiftool in chunks. A file
    exiftool does not report, or reports without a size, counts as UNKNOWN_IMAGE_PIXELS: an
    unknown size must never shrink the estimate."""
    best = 0.0
    for off in range(0, len(paths), chunk_size):
        chunk = paths[off:off + chunk_size]
        seen = {}
        try:
            out = exiftool(["-T", "-n", "-Directory", "-FileName",
                            "-IFD0:ImageWidth", "-IFD0:ImageHeight"] + chunk, check=False)
        except ToolError:
            out = ""            # not started: every size of the chunk is unknown
        for line in out.split("\n"):
            cols = line.split("\t")
            if len(cols) < 4:
                continue
            full = norm_sep(join_path(cols[0], cols[1])).lower()
            w, h = cols[2].strip(), cols[3].strip()
            if re.fullmatch(r"\d+", w) and re.fullmatch(r"\d+", h):
                seen[full] = float(int(w)) * float(int(h))
        for p in chunk:
            px = seen.get(norm_sep(p).lower())
            if not px or px <= 0:
                px = float(UNKNOWN_IMAGE_PIXELS)
            if px > best:
                best = px
    return best


def memory_capped_workers(requested, paths, bytes_per_pixel, fraction, log, quiet=False):
    """`requested` lowered so that many parallel ImageMagick processes fit in `fraction`
    of the free memory. Logs the estimate; `quiet` logs only when it lowers the count.
    A fraction of 0 or less = no cap."""
    if fraction <= 0 or requested <= 1 or not paths:
        return requested
    avail = available_memory_bytes()
    if avail is None:
        log("Memory: could not read the available memory -- workers not capped", "WARN")
        return requested
    px = max_image_pixels(paths)
    per = px * bytes_per_pixel
    cap = max(1, int(math.floor(avail * fraction / per)))
    w = min(requested, cap)
    gb = 1024.0 ** 3
    if not quiet or cap < requested:
        log(f"Memory: ~{per / gb:,.1f} GB per worker ({px / 1e6:,.0f} MP) | "
            f"{avail / gb:,.1f} GB available | workers {w}")
    if cap < requested:
        log(f"Workers reduced from {requested} to {w}: {requested} ImageMagick processes at "
            f"~{per / gb:,.1f} GB each would not fit (worker_memory_fraction={fraction:g})", "WARN")
    return w


# --- sRGB profile for colour-managed thumbnails ---------------------
# `-colorspace sRGB` converts between COLORSPACES, not between ICC profiles: on a TIFF that
# ImageMagick already reads as RGB it is a no-op, and `-strip` then throws the source profile
# away, so a ProPhoto/AdobeRGB export produced a thumbnail whose numbers were reinterpreted
# as sRGB. `-profile <icc>` does the real conversion; on an untagged source ImageMagick
# treats it as "assign".

def resolve_srgb_profile(explicit):
    """The sRGB ICC file to use: `explicit` when it exists (None when it does not: the
    caller reports it, an explicit bad path is never silently ignored), else Windows' own
    sRGB profile, else None."""
    if explicit:
        return full_path(explicit) if os.path.isfile(explicit) else None
    win_dir = os.environ.get("SystemRoot") or "C:\\Windows"
    for name in ("sRGB Color Space Profile.icm", "sRGB_ICC_v4_Appearance.icc"):
        cand = os.path.join(win_dir, "System32", "spool", "drivers", "color", name)
        if os.path.isfile(cand):
            return cand
    return None


def zip_level_args(level):
    """The ImageMagick options that write a ZIP (Deflate) TIFF at zlib `level` (1-9): its
    -quality is level x 10 for a ZIP TIFF. Passed on EVERY ZIP write, also at 7: -quality 70 is
    byte for byte what magick writes without it (measured 27/11/2026, 8 and 16 bits), so the
    default changes nothing, and a level set anywhere (the PARAMS table, the settings file, the
    command line) is the level written."""
    return ["-quality", str(int(level) * 10)]


def thumbnail_magick_args(srgb_profile, size):
    """The magick options that turn a page into an sRGB thumbnail no larger than `size`."""
    args = []
    if srgb_profile:
        args += ["-profile", srgb_profile]
    # -colorspace after -profile is a no-op for RGB but still normalises grayscale/CMYK
    args += ["-colorspace", "sRGB", "-strip", "-thumbnail", f"{size}x{size}>"]
    return args


# --- Moves ----------------------------------------------------------

def new_run_id():
    """8 hex characters that separate this run's staged and temp files from another run's.
    Short on purpose: it is prepended to every staged name, and Windows still refuses paths
    over 260 characters."""
    return uuid.uuid4().hex[:8]


def _name_hex(run_id):
    """The 12 hex characters of a staged or temp-sibling name: never, together with the run id,
    decimal digits only. A name of digits only is a date or a counter, and sweep_leftovers
    never removes one (review of v3.3.0: `20190815_201908151430_scan.tif` is a photo), so a
    leftover of this toolkit must not have that shape."""
    while True:
        h = uuid.uuid4().hex[:12]
        if not (run_id + h).isdigit():
            return h


def new_temp_sibling_path(path, run_id):
    """A temporary name next to `path` (same folder, so same volume):
    <path>.<run id>_<12 hex>.tif. LEFTOVER_NAME_RE matches it, so a copy an interrupted run
    leaves behind is never taken for a photo (nor for a stranded original)."""
    return f"{path}.{run_id}_{_name_hex(run_id)}.tif"


def staged_name(run_id, name):
    """<run id>_<12 hex>_<name>: the name of a file in the staging folder."""
    return f"{run_id}_{_name_hex(run_id)}_{name}"


#: The note a swap's line gets when is_read_only could not tell (owner's decision for audit
#: round 38, 07/12/2026: the swap goes on; it is not refused).
READ_ONLY_UNCHECKED = "[read-only not checked]"


def is_read_only(path):
    """True when `path` has the read-only attribute, False when it has not, None when it
    cannot be read (audit round 38: an error read as "not read-only", and a read-only original
    lost the attribute after its swap without a word -- owner's decision 6). A swap goes on
    with None and its line says READ_ONLY_UNCHECKED."""
    try:
        return not os.stat(path).st_mode & 0o200
    except OSError:
        return None


def presence(path):
    """What is at `path`: "file", "other" (there, not a regular file -- a folder), "absent"
    (nothing there) or "unknown" (it cannot be read: access denied, a drive not ready). The
    three-state read of audit round 38: os.path.exists / isfile say False on an error, and
    pathlib's exists / is_file RAISE it up to Python 3.13 and say False from 3.14. Where a
    "no" would let a file be written over, moved or deleted, "unknown" is never "absent"."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "absent"
    except ValueError:              # an embedded NUL: no file can have that name
        return "absent"
    except OSError as e:
        if getattr(e, "winerror", None) == 123:     # ERROR_INVALID_NAME: no file can either
            return "absent"
        return "unknown"
    return "file" if S_ISREG(st.st_mode) else "other"


def disk_id(path):
    """(volume, file index) of what `path` names as the SYSTEM sees it -- through a junction, a
    symbolic link, a `subst` letter, a mapped drive and its UNC name, an 8.3 name, a hard link
    (audit round 51, A-6: same_path compares TEXT). None when nothing is there. Raises OSError
    when it cannot be read, and when the volume gives no file index (0: Python's stat falls back
    to the folder listing for a file it cannot open, and two files would then look alike)."""
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return None
    except ValueError:              # an embedded NUL: no file can have that name
        return None
    except OSError as e:
        if getattr(e, "winerror", None) == 123:     # ERROR_INVALID_NAME: no file can either
            return None
        raise
    if not st.st_ino:
        raise OSError(f"the volume gives no file index: {path}")
    return (st.st_dev, st.st_ino)


def same_file(a, b):
    """Are `a` and `b` the same file or folder as the system sees it? "same", "different" or
    "unknown" (cannot tell: a read failed) -- and "unknown" refuses wherever the answer lets a
    file be written (audit round 51, A-6 and F-1/F-3: the backend and the wizard ask THIS
    function, so one never refuses what the other treats as the same folder). The text compare
    first (same_path on the absolute paths: no disk read); then, when both exist, the volume and
    the file index (disk_id). Something that is not there is not the other one."""
    if same_path(full_path(a), full_path(b)):
        return "same"
    try:
        ida = disk_id(a)
        if ida is None:
            return "different"
        idb = disk_id(b)
    except OSError:
        return "unknown"
    if idb is None:
        return "different"
    return "same" if ida == idb else "different"


# An output that is its own source by another path -- a junction, a `subst` letter, a mapped drive,
# an 8.3 name, a hard link (audit round 51, A-6; owner's answer Q18: refused, never re-routed to the
# in-place swap): same_file says "same", or cannot tell. compress and copy-exif say the same words.
OUTPUT_IS_SOURCE = "the output is this file by another path - refused"
OUTPUT_MAYBE_SOURCE = "cannot tell whether the output is this file by another path - refused"


def output_is_source(dst, src):
    """None, or why the output `dst` -- named by another path than its source `src`, and there --
    may not be written: it is `src` itself as the system sees it (OUTPUT_IS_SOURCE), or the system
    cannot tell (OUTPUT_MAYBE_SOURCE). Asked by compress (plan and worker) and copy-exif wherever
    the TEXT says "another folder" and something is at the destination (round 51)."""
    verdict = same_file(dst, src)
    if verdict == "different":
        return None
    return OUTPUT_IS_SOURCE if verdict == "same" else OUTPUT_MAYBE_SOURCE


# With --overwrite, an output that is ANOTHER source of the run: that photo would be gone.
REPLACES_ANOTHER_SOURCE = "would replace another source file of this run - refused"


def another_source(cache, paths, dst):
    """Is the file at `dst` -- named by a path no source of this run has -- one of the run's
    sources (`paths`) all the same, by another path (audit round 51, A-6; copy-exif too since its
    checker's B3)? "same", "different" or "unknown". Nothing there is "different" (and a
    destination that cannot be read is the caller's UNREADABLE_DESTINATION). The sources' disk
    ids are read once into `cache` (a dict the caller keeps for the run), the first time a
    destination is there; one that cannot be read makes every answer "unknown" but "same"."""
    if presence(dst) not in ("file", "other"):
        return "different"
    try:
        dst_id = disk_id(dst)
    except OSError:
        return "unknown"
    if dst_id is None:
        return "different"
    if not cache:
        ids, unread = set(), False
        for path in paths:
            try:
                fid = disk_id(path)
            except OSError:
                unread = True
                continue
            if fid is not None:
                ids.add(fid)
        cache["ids"], cache["unread"] = ids, unread
    if dst_id in cache["ids"]:
        return "same"
    return "unknown" if cache["unread"] else "different"


def move_file_replacing(src, dst):
    """Rename `src` onto `dst`, replacing `dst` in ONE call of the system (MoveFileEx
    REPLACE_EXISTING; a delete followed by a rename left the place of a photo empty when the run
    was killed in between -- audit round 28). What it promises: whenever this process ends, a whole
    file is at `dst`, the old one or the new one (4,421 kills under load, audit round 53: always).
    What it does not: under load ANOTHER program that looks at `dst` during the call can be told
    for some milliseconds that nothing is there. Both paths must be on one volume. Raises OSError.

    A read-only `dst` is replaced too: a scan copied from a CD keeps that attribute and the
    rename refuses it. It is cleared for the swap and put back when the swap fails, so a
    refused swap leaves the original exactly as it was; the new file is not read-only."""
    was_read_only = os.path.isfile(dst) and is_read_only(dst)
    if was_read_only:
        os.chmod(dst, 0o666)
    try:
        os.replace(src, dst)
    except OSError:
        if was_read_only:
            try:
                os.chmod(dst, 0o444)
            except OSError:
                pass
        raise


#: The error of a landing that found something at a destination the run saw empty (audit
#: round 42, A-1; owner's answer Q1): nothing is replaced, the caller says it.
DESTINATION_APPEARED = "the destination appeared during the run - not replaced"

#: The error of a landing with --overwrite that found at the destination another file than the
#: one the run SAW there (audit round 50, round 42's m1; owner's answer Q1(a): --overwrite replaces
#: what the run saw, not whatever holds the name later): nothing is replaced.
DESTINATION_CHANGED = "the destination changed during the run - not replaced"

#: The error of a destination that cannot be read (tw.presence "unknown": access denied, a share
#: that dropped): it is never taken for "nothing there", also with --overwrite -- nothing is
#: written. compress since audit round 38, copy-exif since round 43 (A-2): one text.
UNREADABLE_DESTINATION = "the destination cannot be read - nothing written"

#: The error of a file whose output folder cannot be made (a FILE named ZIP or OLD_TIFFs there, a
#: folder where a file can be made but not a subfolder): that file's ERROR, never the run's FATAL
#: (audit round 50, A-3). Both backends say it.
CANNOT_CREATE_FOLDER = "cannot create the output folder"


def make_output_folder(path):
    """Make the folder `path` (and its parents) when it is not there: None, or the error text
    (audit round 50: A-3, one folder that cannot be made is its files' ERROR, never FATAL; A-5,
    a folder is made when a file is about to be written into it, never for a file that is then
    skipped)."""
    if not path or not str(path).strip():
        return None
    try:
        os.makedirs(path, exist_ok=True)
    except OSError as e:
        return str(e)
    return None


def output_folder_problem(path):
    """Why the folder `path` could not be made, asked WITHOUT making it: None, or a sentence -- a
    FILE stands where it or one of its parents should be, or its drive is not there (audit round
    52: a dry run said DRY, and mode 9 compressed the whole photo before it found out). What a
    look cannot tell -- a permission -- is None: make_output_folder says it."""
    if not path or not str(path).strip():
        return None
    here = full_path(path)
    while True:
        there = presence(here)
        if there == "file":
            return f"a file stands where a folder is needed: {here}"
        if there != "absent":
            return None
        parent = os.path.dirname(here)
        if parent == here:
            return f"there is no {here}"
        here = parent


def replace_problem(path):
    """Why the file at `path` could not be replaced by a rename now, for a DRY run with
    --overwrite (audit round 52): None, or a sentence -- a folder has the name, or another
    program holds the file open. Nothing is changed. A real run does not ask: it tries, and the
    file may be free by then."""
    there = presence(path)
    if there == "other":
        return "a folder has this name"
    if there != "file" or os.name != "nt":
        return None
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                    wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # DELETE access, what a replacing rename needs; every share mode; OPEN_EXISTING
        handle = k32.CreateFileW(long_path(full_path(path)), 0x00010000, 0x7, None, 3, 0, None)
        if handle is None or handle == wintypes.HANDLE(-1).value:
            return ("it is open in another program"
                    if ctypes.get_last_error() == 32 else None)     # ERROR_SHARING_VIOLATION
        k32.CloseHandle(handle)
    except (OSError, AttributeError, ValueError):
        pass
    return None


#: The error line's reason of a dry run whose destination could not be replaced (replace_problem).
CANNOT_REPLACE = "cannot replace the destination"


#: How long a landing waits for another program that has the photo open to let it go, in seconds, one after the other.
LANDING_WAITS = (0.05, 0.1, 0.2, 0.4, 0.8)


def is_held(path):
    """Whether another program has the file at `path` open, whatever it lets others do meanwhile: a viewer that
    allows deleting still stops the rename that replaces it, and so does a program that asked for the attributes alone,
    which no way of opening the file shows: the system is asked who has it. False where it cannot tell."""
    if os.name != "nt":
        return False
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        k32.CreateFileW.restype = wintypes.HANDLE
        k32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                                    wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        # to read, and shared with nobody
        handle = k32.CreateFileW(any_path(path), 0x80000000, 0, None, 3, 0, None)
        if handle is None or handle == wintypes.HANDLE(-1).value:
            return ctypes.get_last_error() == 32        # ERROR_SHARING_VIOLATION
        try:
            ask = ctypes.WinDLL("ntdll").NtQueryInformationFile
            ask.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_void_p, wintypes.ULONG, ctypes.c_int]
            status, found = (ctypes.c_size_t * 2)(), (ctypes.c_size_t * 256)()
            # FileProcessIdsUsingFileInformation: how many, then their ids
            if ask(handle, status, found, ctypes.sizeof(found), 47) == 0:
                return any(pid != os.getpid() for pid in found[1:1 + (found[0] & 0xFFFFFFFF)])
        finally:
            k32.CloseHandle(handle)
    except (OSError, AttributeError, ValueError):
        pass
    return False


def land_over_photo(side, photo, seen, stop=lambda: False):
    """Give the finished file `side`, a temp sibling of `photo`, the photo's name, in one rename, while the photo
    is still the file `seen` (file_identity's answer before its first read). (state, why): ("same", "") -- landed;
    ("same", why) -- not: `why` in words, the photo is as it was; "changed", "gone" or "unknown" (source_state)
    -- not, and `why` is "". Asked right before each try. Another program that has the photo open is waited for
    (LANDING_WAITS), but not when `stop` says that the run ends."""
    why = ""
    for wait in (0, *LANDING_WAITS):
        if wait:
            if stop():
                break
            time.sleep(wait)
        state = source_state(photo, *seen) if seen else "unknown"
        if state != "same":
            return state, ""
        if is_read_only(photo):         # move_file_replacing would clear it: nobody asked for that here
            return state, "it is read-only"
        try:
            move_file_replacing(any_path(side), any_path(photo))
            return "same", ""
        except PermissionError as e:    # held (5 or 32), or not allowed
            why = "it is open in another program" if getattr(e, "winerror", None) == 32 or is_held(photo) else (
                f"Windows does not let it be replaced ({one_line(e.strerror or type(e).__name__)})")
        except OSError as e:
            return "same", one_line(e)
    return "same", why or "it is open in another program"


def write_problem(path):
    """Why a program could not write the file at `path` in place just now, in words for the user, or
    "" when nothing here says why: it does not open (open_problem), it is read-only, or another
    program holds it open. Asked after a write failed, never to decide one (audit round 55: a
    read-only `.tif` said only `ERROR (exiftool EXIF)`)."""
    return (open_problem(path) or ("it is read-only" if is_read_only(path) else "")
            or replace_problem(path) or "")


def file_id(st):
    """The number the volume gives a file, from its os.stat answer; None where it gives none (0: a share, or a
    file Python could only read from its folder's listing). It stays with a rename, a new date, a read or an
    attribute, and is another one when a new file took the name -- what an `exiftool -P` edit leaves, often
    with the same size and date to the nanosecond (audit round 63, R1)."""
    return st.st_ino or None


def file_identity(path):
    """(size, write time in ns, file_id) of what is at `path` now, or None when it cannot be read: what a
    run SAW at a destination that --overwrite lets it replace (audit round 50, round 42's m1).
    is_as_seen compares it right before the replacing rename."""
    try:
        st = os.stat(path)
    except (OSError, ValueError):
        return None
    return st.st_size, st.st_mtime_ns, file_id(st)


def is_as_seen(path, seen):
    """Is what is at `path` still the file the run saw there (`seen`, file_identity's answer)?
    False when it changed, is gone, cannot be read, or nothing was recorded: then a replacing
    rename onto `path` does not run (DESTINATION_CHANGED). source_state's comparison."""
    if not seen:
        return False
    return source_state(path, *seen) == "same"


def move_file_to_empty(src, dst):
    """Rename `src` onto `dst` only where NOTHING is: never replaces (audit round 42, A-1). The
    one way a file lands on a place the run saw empty -- a photo another program saved there
    meanwhile was replaced with an OK until then. Raises FileExistsError when something is at
    `dst` (a file, a folder, a link), the cross-volume OSError (EXDEV / ERROR_NOT_SAME_DEVICE)
    when the two are on two volumes, any other OSError as it comes.

    Windows: os.rename (MoveFileEx without REPLACE_EXISTING: one step, refused when `dst`
    exists). POSIX, where rename replaces: a hard link, refused when `dst` exists, then the
    unlink of `src`."""
    if os.name == "nt":
        os.rename(src, dst)
    else:
        os.link(src, dst)
        os.unlink(src)


def set_read_only(path):
    """Give `path` the read-only attribute again (a source that had it keeps it after its
    swap: owner's decision 6, audit round 35). False when it cannot be set."""
    try:
        os.chmod(path, 0o444)
        return True
    except OSError:
        return False


def source_state(path, length, mtime_ns, ident=None):
    """Is the file at `path` still the one that was read? "same" (size, write time and `ident`, its
    file_id, as given), "changed" (it is there with another one), "gone" (nothing there), or
    "unknown" (it cannot be read now, or nothing was recorded when it was read). The ONE
    comparison of this kind in the backends (audit round 35): it runs right before every swap
    over a source and every delete of one. "gone" and "unknown" are never "go on": the caller
    keeps its copy (owner's decision 42).

    An id missing on either side is not compared: neither "same" nor "changed" follows from it. Not seen:
    an edit written into the file itself (its id stays) with its size and date put back (round 63; the
    documents say so)."""
    if length is None or mtime_ns is None:
        return "unknown"
    try:
        st = os.stat(path)
    except (FileNotFoundError, NotADirectoryError):
        return "gone"
    except OSError:
        return "unknown"
    if st.st_size != length or st.st_mtime_ns != mtime_ns:
        return "changed"
    if ident is not None and file_id(st) not in (None, ident):
        return "changed"
    return "same"


def same_file_bytes(a, b):
    """True when the files `a` and `b` hold the same bytes (size, then MD5, read in blocks).
    Raises OSError when either cannot be read. The content proof of a landing from another
    volume (move_file_into_place, owner's decision 9)."""
    if os.stat(a).st_size != os.stat(b).st_size:
        return False

    def digest(path):
        h = hashlib.md5()
        with open(path, "rb") as fh:
            for block in iter(lambda: fh.read(1 << 20), b""):
                h.update(block)
        return h.digest()
    return digest(a) == digest(b)


def _other_volume(e):
    """The rename failed because `src` and `dst` are on two volumes (EXDEV; Windows
    ERROR_NOT_SAME_DEVICE, 17)."""
    return e.errno == errno.EXDEV or getattr(e, "winerror", None) == 17


def move_file_into_place(src, dst, run_id, *, replace, dst_is_temp=False, verify=None,
                         recheck=None):
    """Put `src` at `dst` so that `dst` is never a half-written file. Returns None, or the
    error text.

    `replace` (a keyword with no default, audit round 42, the plan's P-1: every caller says
    it): True only where the caller may replace what is at `dst` -- the run's own source, or
    a destination the run SAW occupied and may overwrite (--overwrite, owner's answer Q1(a)),
    Restore and the padded conversion (the wizard's _safe_move). False everywhere else: every
    rename onto `dst` is then move_file_to_empty, and something at `dst` -- a photo another
    program or another run saved there since the run looked (A-1) -- stays as it is and the
    result is DESTINATION_APPEARED.

    `dst_is_temp` (A-4): `dst` is already a temp sibling of the real destination (modes 0/9's
    step 1). A copy from another volume then goes straight into it: no temp sibling OF the
    temp sibling (a name 52 characters longer that the sweep never matched).

    The rename is tried first: when it works, both were on one volume (audit round 35: the
    drive letter decided before, and a junction to another disk failed every landing while
    `subst`, `\\\\localhost\\C$` and `\\\\?\\` copied within one disk). When the system says the
    two are on different volumes, the file is copied: a move between two volumes is a copy
    then a delete, and a copy straight onto `dst` left a truncated file where the only copy
    of the image had been when the run died mid-copy (audit round 26). So the copy goes to a
    temp sibling of `dst`, its size is checked and -- with `verify` -- its bytes are compared
    with `src` (MD5); only then is that sibling renamed over `dst`, and `src` removed after.
    Any other failure of the rename is the error, with nothing copied.

    `verify` None = when `dst` exists at the call (owner's decision 9: the bytes are proven
    whenever the copy takes the place of a file or a delete follows; callers that land over
    an original or before a delete pass True).

    `recheck`: the caller's last word, asked right before EACH rename onto `dst` -- the one
    tried first, and the one that ends the copy route. It returns None to go on, or the error
    text: then nothing is renamed, the temp sibling goes and `src` stays. A caller that lands
    over a source passes its tw.source_state comparison here: the copy and its MD5 take
    seconds for a large file, and a source saved again in that time was replaced by the copy
    of its old version when the comparison ran only before this call (review of audit round
    35). With `dst_is_temp` there is no rename after the copy: it is asked once the copy is
    checked.

    The temp file of the copy route is removed on ANY exception, a Ctrl+C during the copy
    included (E-5), and the exception goes on."""
    if verify is None:
        verify = os.path.lexists(dst)
    if recheck is not None:
        refused = recheck()
        if refused:
            return refused

    def land(a, b):
        # looked up at the call: the tests' doubles of either function see every rename
        if replace:
            move_file_replacing(a, b)
        else:
            move_file_to_empty(a, b)
    try:
        land(src, dst)
        return None
    except FileExistsError as e:
        return DESTINATION_APPEARED if not replace else f"move failed: {e}"
    except OSError as e:
        if not _other_volume(e):
            return f"move failed: {e}"
    if not replace and not dst_is_temp:
        # Across volumes Windows answers a taken name with ERROR_NOT_SAME_DEVICE, not "exists":
        # ask before copying, never a whole copy for a name that is taken (audit round 50, round
        # 42's m2). The rename after the copy still decides; "unknown" is "there".
        there = presence(dst)
        if there == "unknown":
            return f"move failed: {UNREADABLE_DESTINATION}"
        if there != "absent":
            return DESTINATION_APPEARED
    tmp = dst if dst_is_temp else new_temp_sibling_path(dst, run_id)
    try:
        size = os.stat(src).st_size
        shutil.copy2(src, tmp)
        if os.stat(tmp).st_size != size:
            remove_quietly(tmp)
            return "size mismatch after copy"
        if verify and not same_file_bytes(tmp, src):
            remove_quietly(tmp)
            return "copy does not match the staged file"
        if is_read_only(tmp):
            os.chmod(tmp, 0o666)
        if recheck is not None:
            refused = recheck()
            if refused:
                remove_quietly(tmp)
                return refused
        if not dst_is_temp:
            land(tmp, dst)
    except FileExistsError:
        remove_quietly(tmp)
        if not replace:
            return DESTINATION_APPEARED
        return f"copy failed: {dst} exists"
    except OSError as e:
        remove_quietly(tmp)
        return f"copy failed: {e}"
    except BaseException:
        remove_quietly(tmp)
        raise
    remove_quietly(src)
    return None


def land_staged_file(stage_path, dest_path, run_id, *, replace, verify=None, recheck=None):
    """Move a staged file to its destination and check that it is there: the one way a
    staging loop lands a file. Never a copy straight onto the destination (a staging folder
    on another volume): move_file_into_place, with `replace`, `verify` and `recheck` (see
    there; what `recheck` refuses, and DESTINATION_APPEARED, come back as ("error", the
    text)). Returns None when
    `dest_path` now holds the staged file, else (kind, detail): ("missing", "") -- the move
    reported success and nothing is there; ("size", "") -- what is there has another size
    than the staged file; ("error", text) -- the move, or reading either file, failed. The
    caller words the error line. The destination folder is the caller's to make."""
    try:
        stage_size = os.stat(stage_path).st_size
        err = move_file_into_place(stage_path, dest_path, run_id, replace=replace, verify=verify,
                                   recheck=recheck)
        if err:
            raise OSError(err)
        if not os.path.exists(dest_path):
            return "missing", ""
        if os.stat(dest_path).st_size != stage_size:
            return "size", ""
    except OSError as e:
        return "error", str(e)
    return None


def cleanup_run_files(dirs, run_id, keep=()):
    """Remove from `dirs` the staged files THIS run created (names starting with its id).
    Another run sharing the folder keeps its own. `keep`: paths that stay -- a compressed copy
    whose original vanished, named in its ERROR line (owner's decision 42) -- each with the
    `_exiftool_tmp` beside it (audit round 53, round 49's m6: a killed exiftool's, and the copy may
    be the photo's only one)."""
    prefix = run_id + "_"
    kept = {os.path.normcase(os.path.abspath(p + end)) for p in map(str, keep)
            for end in ("", "_exiftool_tmp")}
    for d in dirs:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for name in names:
            if name.startswith(prefix):
                target = os.path.join(d, name)
                if os.path.normcase(os.path.abspath(target)) in kept:
                    continue
                if os.path.isdir(target):
                    shutil.rmtree(target, ignore_errors=True)
                else:
                    remove_quietly(target)


# --- What a killed run left behind (audit round 34) -------------------
#
# A run that is KILLED (not Ctrl+C: cleanup_run_files never runs) leaves its files where they
# were: a staged file, a temp sibling next to the photo, exiftool's `<name>_exiftool_tmp` (with
# it there, every later exiftool write of that photo fails: "Temporary file already exists"),
# and the temp files of the temp folder. None of them is ever the only copy of a photo: an
# original leaves its place only by the rename that consumes its staged or temp file. The
# risks are a CONCURRENT run's file in flight and a photo that merely looks like a leftover,
# so a name is removed only when ALL of these hold (sweep_leftovers):
#   1. it is exactly one of the shapes built from the name of a file THIS run is about to
#      write in that folder (or a metadata container `tw_<16 hex>.mie` in such a folder);
#   2. its run id is not this run's;
#   3. it is a regular file, not a link;
#   4. it is old: LEFTOVER_MIN_AGE_S since its last write AND its creation (a staged file is
#      given its original's old write time);
#   5. the source of that file is a regular file right now;
#   6. its run id and 12 hex characters are not decimal digits only (review of v3.3.0): a
#      photo named `20190815_201908151430_scan.tif` next to `scan.tif` -- a date and a time
#      put in front by a renaming tool -- has the staged shape. This toolkit never writes such
#      a name (_name_hex); one is not a leftover, and is neither removed nor reported.
# exiftool's `_exiftool_tmp` of a staged file or a temp sibling (exiftool killed while writing
# it) is that file's leftover: the same conditions, with that file's run id.
# `<photo>_exiftool_tmp` directly next to a photo carries NO run id: every exiftool user writes
# that name, and another program's exiftool killed in its copy-back
# (-overwrite_original_in_place) leaves the photo half written and that file its only whole
# copy (audit round 49, B-4). It is never deleted: on the same conditions it is RENAMED aside to
# `<photo>_exiftool_tmp.<run id>.leftover` (the rename that never replaces), which frees the
# name exiftool needs, and reported; nothing ever deletes a `.leftover`, and every later run says
# how many it sees (SET_ASIDE_RE). A temp sibling of a temp sibling (`X.tif.<id>_<hex>.tif.<id>_
# <hex>.tif`, the same id twice: versions before 3.4.0-dev8 wrote it with staging on another
# volume) is that target's leftover too.
# A SAFETY constant, not a setting: never in an OVERLAY_SPECS table.
LEFTOVER_MIN_AGE_S = 3600

_SWEEP_TEMP_SIBLING = re.compile(
    r"^(?P<target>.+)\.(?P<id>[0-9a-f]{8})_(?P<hex>[0-9a-f]{12})\.tif$", re.I)
_SWEEP_STAGED = re.compile(r"^(?P<id>[0-9a-f]{8})_(?P<hex>[0-9a-f]{12})_(?P<target>.+)$", re.I)
_SWEEP_EXIFTOOL_TMP = re.compile(r"^(?P<target>.+)_exiftool_tmp$", re.I)
#: What sweep_leftovers sets aside (`<photo>_exiftool_tmp.<run id>.leftover`): never deleted,
#: never discovered (not .tif), counted in a NOTE by every later run.
SET_ASIDE_RE = re.compile(r"^.+_exiftool_tmp\.[0-9a-f]{8}\.leftover$", re.I)


def _sweep_match(name, targets):
    """(the source, the run id or None) when `name` is a leftover shape built from the name of
    a target (`targets`: {lower-case name: source}); else None. None for the run id: the
    id-less `<photo>_exiftool_tmp`, which is set aside, never removed (B-4). Condition 6 is
    here: a name whose id and hex are digits only is no leftover."""
    m = _SWEEP_EXIFTOOL_TMP.match(name)
    if m:
        inner = m.group("target")
        if inner.lower() in targets:
            return targets[inner.lower()], None
        return _sweep_match_named(inner, targets)
    return _sweep_match_named(name, targets)


def _sweep_match_named(name, targets):
    for rx in (_SWEEP_TEMP_SIBLING, _SWEEP_STAGED):
        m = rx.match(name)
        if m and m.group("target").lower() in targets:
            if (m.group("id") + m.group("hex")).isdigit():
                return None
            return targets[m.group("target").lower()], m.group("id")
    # a temp sibling of a temp sibling of a target, the same run id twice (round 42's a06 b)
    m = _SWEEP_TEMP_SIBLING.match(name)
    inner = _SWEEP_TEMP_SIBLING.match(m.group("target")) if m else None
    if (inner and inner.group("target").lower() in targets
            and inner.group("id").lower() == m.group("id").lower()
            and not (m.group("id") + m.group("hex")).isdigit()
            and not (inner.group("id") + inner.group("hex")).isdigit()):
        return targets[inner.group("target").lower()], m.group("id")
    return None
#: The temp files of this toolkit (temp_file_path): metadata containers, predictor samples,
#: thumbnails.
TEMP_FILE_RE = re.compile(r"^tw_[0-9a-f]{16}\.(mie|tif|tiff|jpg|jpeg|png)$", re.I)


class Swept(NamedTuple):
    """What sweep_leftovers did: the paths removed (or, in a dry run, that would be), the
    leftover-shaped ones kept, as (path, why), the id-less `_exiftool_tmp` set aside (or that
    would be), as (its photo, the path it has now), and how many `.leftover` files an earlier
    run set aside are in the folders swept (audit round 49, B-4)."""
    removed: list
    kept: list
    set_aside: list
    leftovers: int = 0


def _leftover_old_enough(st, now):
    return now - max(st.st_mtime, st.st_ctime) >= LEFTOVER_MIN_AGE_S


def sweep_leftovers(pairs, run_id, dry_run):
    """Remove what a killed run left next to the files this run is about to write. `pairs`:
    (the file this run writes, the source it is made from). One listing per folder of a
    target. The six conditions are in the comment above; anything else of a leftover's shape
    is kept and reported. Never raises: a delete that fails is "kept"."""
    folders = {}
    for target, source in pairs:
        d = os.path.dirname(str(target))
        entry = folders.setdefault(d.lower(), (d, {}))
        entry[1].setdefault(os.path.basename(str(target)).lower(), str(source))
    removed, kept, set_aside = [], [], []
    leftovers = 0
    now = time.time()
    for d, targets in folders.values():
        try:
            with os.scandir(long_path(d)) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            if SET_ASIDE_RE.match(e.name):
                # one THIS run set aside is said by the run, not as an earlier run's (audit round 59,
                # round 58's m3: the wizard sweeps twice with one id)
                if e.name[-17:-9].lower() != run_id.lower():
                    leftovers += 1
                continue
            source = None
            its_id = ""
            other_run = True
            found = _sweep_match(e.name, targets)
            if found is not None:
                source, its_id = found
                other_run = its_id is None or its_id.lower() != run_id.lower()
            if source is None and e.name.lower().endswith(".mie") and TEMP_FILE_RE.match(e.name):
                # a metadata container (metadata_container_path) next to the photos: any
                # source of this folder that is there
                source = next((s for s in targets.values()
                               if os.path.isfile(long_path(s))), next(iter(targets.values())))
            if source is None:
                continue
            path = os.path.join(d, e.name)
            why = _leftover_kept_why(e, now, other_run, source)
            if why:
                kept.append((path, why))
                continue
            if its_id is None:
                # B-4: the id-less exiftool temp next to a photo: renamed aside, never deleted
                aside = f"{path}.{run_id}.leftover"
                if not dry_run:
                    try:
                        move_file_to_empty(long_path(path), long_path(aside))
                    except OSError as err:
                        kept.append((path, f"not set aside: {err}"))
                        continue
                set_aside.append((source, aside))
                continue
            if not dry_run:
                try:
                    os.remove(long_path(path))
                except OSError as err:
                    kept.append((path, f"not removed: {err}"))
                    continue
            removed.append(path)
    return Swept(removed, kept, set_aside, leftovers)


def report_swept(log, swept, dry_run, where=None):
    """The lines of a sweep_leftovers result, on the caller's thread: what was removed (up to
    ten names), what was set aside (each), what of that shape was kept, and the `.leftover`
    files of earlier runs. No line claims who left a file (audit round 49, B-8). `where`: the
    files they were next to, where that is not the files this run writes (audit round 58:
    Diagnose sweeps beside photos it does not write)."""
    if swept.removed:
        verb = "Would remove" if dry_run else "Removed"
        log(f"{verb} {len(swept.removed)} old temporary file(s) named like this toolkit's, "
            f"{where or 'next to the files this run writes'}")
        for path in swept.removed[:10]:
            log(f"  {path}")
        if len(swept.removed) > 10:
            log(f"  ... and {len(swept.removed) - 10} more")
    for photo, aside in swept.set_aside:
        verb = "Would set aside" if dry_run else "Set aside"
        log(f"{verb} 1 file another exiftool left next to {photo}: {aside} - it may be the only "
            f"whole copy of that photo; compare it, then delete it yourself", "WARN")
    kept = [(p, why) for p, why in swept.kept if why != "this run's own"]
    if kept:
        log(f"Kept {len(kept)} file(s) named like this toolkit's temporary files (too recent, "
            f"or their original is missing): {kept[0][0]} ({kept[0][1]})"
            + (f" and {len(kept) - 1} more" if len(kept) > 1 else ""), "WARN")
    if swept.leftovers:
        log(f"NOTE: {swept.leftovers} file(s) set aside by an earlier run (*.leftover) "
            f"{where or 'next to the files of this run'} - compare each with its photo, then "
            f"delete it yourself", "WARN")


def set_aside_note(swept, source):
    """The words a photo's ERROR line ends with when a file next to it was set aside
    (B-4: the half-written photo fails, and its line says where the whole copy may be)."""
    key = os.path.normcase(os.path.abspath(str(source)))
    for photo, aside in swept.set_aside:
        if os.path.normcase(os.path.abspath(str(photo))) == key:
            return f" | set aside next to it: {aside}"
    return ""


def _leftover_kept_why(entry, now, other_run, source):
    """Why a leftover-shaped entry stays, or "" when it may go."""
    if not other_run:
        return "this run's own"
    try:
        if not entry.is_file(follow_symlinks=False) or entry_flags(entry)[1]:
            return "not a regular file"
        st = entry.stat(follow_symlinks=False)
    except OSError:
        return "unreadable"
    if not _leftover_old_enough(st, now):
        return "too recent"
    if not os.path.isfile(long_path(source)):
        return "its original is missing"
    return ""


def sweep_temp_files(dry_run=False):
    """Remove this toolkit's own temp files (TEMP_FILE_RE) older than LEFTOVER_MIN_AGE_S from
    the temp folder: what a killed run left there. Returns how many. Never raises."""
    folder = tempfile.gettempdir()
    count = 0
    now = time.time()
    try:
        with os.scandir(folder) as it:
            entries = list(it)
    except OSError:
        return 0
    for e in entries:
        if not TEMP_FILE_RE.match(e.name):
            continue
        try:
            if not e.is_file(follow_symlinks=False) or entry_flags(e)[1]:
                continue
            if not _leftover_old_enough(e.stat(follow_symlinks=False), now):
                continue
            if not dry_run:
                os.remove(os.path.join(folder, e.name))
            count += 1
        except OSError:
            continue
    return count


def delete_ignoring_read_only(path):
    """Delete the NAME `path` without touching its read-only attribute: True when it is gone.
    Windows 10 1809+ on NTFS (FileDispositionInfoEx with IGNORE_READONLY_ATTRIBUTE); False
    anywhere else, and on any failure. For a hard link that matters: the attribute belongs to
    the FILE, so clearing it on the link to delete it cleared it on the photo (audit round 49,
    round 45's m7)."""
    if os.name != "nt":
        return False
    try:
        from ctypes import wintypes
        k32 = ctypes.WinDLL("kernel32", use_last_error=True)
        create = k32.CreateFileW
        create.restype = wintypes.HANDLE
        create.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                           wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
        setinfo = k32.SetFileInformationByHandle
        setinfo.restype = wintypes.BOOL
        setinfo.argtypes = [wintypes.HANDLE, ctypes.c_int, wintypes.LPVOID, wintypes.DWORD]
        close = k32.CloseHandle
        close.argtypes = [wintypes.HANDLE]
        # DELETE access, every share mode, OPEN_EXISTING, a link itself (never its target)
        handle = create(long_path(os.path.abspath(str(path))), 0x00010000, 0x7, None, 3,
                        0x00200000, None)
        if handle is None or handle == wintypes.HANDLE(-1).value:
            return False
        try:
            # FILE_DISPOSITION_FLAG_DELETE | POSIX_SEMANTICS | IGNORE_READONLY_ATTRIBUTE
            flags = wintypes.DWORD(0x1 | 0x2 | 0x10)
            ok = setinfo(handle, 21, ctypes.byref(flags), ctypes.sizeof(flags))
        finally:
            close(handle)
        return bool(ok) and presence(path) == "absent"
    except (OSError, AttributeError, ValueError):
        return False


def remove_alias_file(alias, source=None):
    """Remove a magick alias (the wizard's bracket-free hard link, or its copy on another
    volume): True when it is gone. A read-only alias is removed too (audit round 49, round 45's
    m7: `unlink` refuses it, and Delete OLD_TIFFs, Restore, Diagnose and the padded conversion
    left one per read-only TIFF with '[' or ']' in its path -- on another volume a whole copy).
    The attribute of a hard link is its photo's: it is never cleared when the delete can ignore
    it, and otherwise put back on `source` (the photo) right after the delete."""
    try:
        os.remove(alias)
        return True
    except FileNotFoundError:
        return True
    except OSError:
        if is_read_only(alias) is not True:
            return False
    if delete_ignoring_read_only(alias):
        return True
    try:
        os.chmod(alias, 0o666)
    except OSError:
        return False
    try:
        os.remove(alias)
    except OSError:
        try:
            os.chmod(alias, 0o444)
        except OSError:
            pass
        return False
    if source is not None and presence(source) == "file":
        set_read_only(source)
    return True


#: The folders of the wizard's magick aliases in the temp folder (tempfile.mkdtemp with this
#: prefix), and the file a LIVE wizard holds open in its own: Windows refuses to delete a file
#: that is open, so a folder whose lock can be removed belongs to a run that has ended.
MAGICK_ALIAS_PREFIX = "magick_alias_"
MAGICK_ALIAS_LOCK = ".in_use"


def volume_root(path):
    """The root folder of the VOLUME that holds `path` (which must exist), or None when it cannot
    be told. The real path first: the root of a `subst` letter or of a junction is a folder of
    photos, not the volume's."""
    try:
        real = os.path.realpath(str(path))
        if os.name != "nt":
            while not os.path.ismount(real):
                real = os.path.dirname(real)
            return real
        buf = ctypes.create_unicode_buffer(32768)
        if not ctypes.WinDLL("kernel32").GetVolumePathNameW(real, buf, len(buf)):
            return None
        return buf.value or None
    except (OSError, AttributeError, ValueError):
        return None


def make_alias_folder(parent, hidden=False):
    """A new folder for the wizard's magick aliases in `parent`, its lock file held open: (the
    folder, the open lock). Raises OSError; nothing is left then. `hidden`: not shown in Explorer
    (the folder in the root of a photo volume, audit round 52)."""
    folder = tempfile.mkdtemp(prefix=MAGICK_ALIAS_PREFIX, dir=str(parent))
    try:
        if hidden and os.name == "nt":
            ctypes.WinDLL("kernel32").SetFileAttributesW(folder, 0x2)
        return folder, open(os.path.join(folder, MAGICK_ALIAS_LOCK), "wb")
    except OSError:
        try:
            os.rmdir(folder)
        except OSError:
            pass
        raise


#: What the wizard writes in an alias folder, and nothing else is ever deleted there (audit round
#: 52, its checker's B1: the sweep deleted every file, also a photo someone had put there):
#: "<32 hex>_<name>" + MAGICK_ALIAS_LINK (a hard link) or MAGICK_ALIAS_COPY (a copy, in the temp
#: folder only), the two empty probe files, the empty lock. Versions before 3.4.0-dev18 wrote
#: links and copies without an ending, in the temp folder only.
MAGICK_ALIAS_LINK = ".alias"
MAGICK_ALIAS_COPY = ".alias_copy"
MAGICK_ALIAS_PROBES = ("probe", "probe_link")
_ALIAS_NAME_RE = re.compile(r"[0-9a-f]{32}_.", re.DOTALL)


def is_last_name(path):
    """True unless the file `path` surely has another name (a hard link elsewhere). An alias that
    is a link and whose photo was deleted, replaced or moved to another volume meanwhile IS the
    photo now: deleting it would delete the last copy of those pixels."""
    try:
        return os.stat(path, follow_symlinks=False).st_nlink < 2
    except FileNotFoundError:
        return False
    except OSError:
        return True


def _is_own_alias(entry, folder, in_temp):
    """Is this entry of the alias folder `folder` a file the wizard wrote, and one that may go?
    A link only while the photo has another name. In the temp folder an older version's alias has
    the same name as a link and as a copy: with one name left it is a copy when it was created
    after the folder was (a copy always is; a link has the photo's own creation time)."""
    try:
        st = os.stat(entry.path, follow_symlinks=False)     # DirEntry has no st_nlink here
        if not entry.is_file(follow_symlinks=False) or entry_flags(entry)[1]:
            return False
        if entry.name in MAGICK_ALIAS_PROBES:
            return st.st_size == 0
        if not _ALIAS_NAME_RE.match(entry.name):
            return False
        if entry.name.endswith(MAGICK_ALIAS_LINK):
            return st.st_nlink > 1
        if not in_temp:
            return False
        return (entry.name.endswith(MAGICK_ALIAS_COPY) or st.st_nlink > 1
                or st.st_ctime >= os.stat(folder).st_ctime)
    except OSError:
        return False


class AliasSweep(NamedTuple):
    files: int
    size: int
    kept: Tuple[str, ...] = ()      # the folders that hold something that is not deleted


def clear_alias_folder(folder):
    """Delete the wizard's OWN files in its alias folder `folder` (_is_own_alias), then the folder
    when it is empty. The one place that does (the sweep, and the wizard's end). The lock goes
    first: while a live wizard holds it open nothing else is touched. Never enters a subfolder,
    never follows a link. Never raises. -> AliasSweep."""
    files = size = 0
    in_temp = same_path(os.path.dirname(str(folder)), tempfile.gettempdir())
    try:
        with os.scandir(folder) as it:
            entries = list(it)
    except OSError:
        return AliasSweep(0, 0)
    for e in entries:
        if e.name == MAGICK_ALIAS_LOCK:
            try:
                st = os.stat(e.path, follow_symlinks=False)
                if not e.is_file(follow_symlinks=False) or entry_flags(e)[1] or st.st_size:
                    return AliasSweep(0, 0, (str(folder),))     # not the wizard's lock
                os.remove(e.path)
            except OSError:
                return AliasSweep(0, 0)       # held open: a live wizard's
    for e in entries:
        if e.name == MAGICK_ALIAS_LOCK or not _is_own_alias(e, folder, in_temp):
            continue
        try:
            st = os.stat(e.path, follow_symlinks=False)
        except OSError:
            continue
        if st.st_nlink > 1 and not st.st_mode & 0o200:
            # a read-only hard link: the attribute is its photo's, never cleared here
            gone = delete_ignoring_read_only(e.path)
        else:
            gone = remove_alias_file(e.path)
        if gone and e.name not in MAGICK_ALIAS_PROBES:
            files += 1
            size += st.st_size if st.st_nlink <= 1 else 0
    try:
        os.rmdir(folder)
    except FileNotFoundError:
        pass
    except OSError:
        return AliasSweep(files, size, (str(folder),))
    return AliasSweep(files, size)


def sweep_alias_folders(folders=None):
    """Clear the magick alias folders a wizard that was KILLED left in `folders` (the temp folder
    when None; since audit round 52 also the root of a photo volume; audit round 49, round 45's
    m7: on another volume than the photos every alias is a whole copy of a TIFF, and nothing
    removed them). A folder whose lock file is held open is a live wizard's and is not touched;
    one without a lock (an older version's) only when every file of the wizard's in it is older
    than LEFTOVER_MIN_AGE_S -- an EMPTY one only when the folder itself is: a wizard that starts
    makes the folder first and its lock a moment later (audit round 52, round 49's m1). What may
    be deleted in it: clear_alias_folder. Windows only (the lock is the proof the owner ended).
    Never raises. -> AliasSweep(files removed, bytes freed by the copies among them, the folders
    left with something in them)."""
    if os.name != "nt":
        return AliasSweep(0, 0)
    files = size = 0
    kept = []
    now = time.time()
    dirs = []
    for folder in ([tempfile.gettempdir()] if folders is None else folders):
        try:
            with os.scandir(folder) as it:
                dirs += [e for e in it if e.name.startswith(MAGICK_ALIAS_PREFIX)]
        except OSError:
            continue
    for d in dirs:
        try:
            if not d.is_dir(follow_symlinks=False) or entry_flags(d)[1]:
                continue
            with os.scandir(d.path) as it:
                entries = list(it)
            if all(e.name != MAGICK_ALIAS_LOCK for e in entries):
                own = [e for e in entries
                       if _ALIAS_NAME_RE.match(e.name) and e.is_file(follow_symlinks=False)]
                if not all(_leftover_old_enough(e.stat(follow_symlinks=False), now)
                           for e in (own if entries else [d])):
                    continue
        except OSError:
            continue
        done = clear_alias_folder(d.path)
        files += done.files
        size += done.size
        kept += done.kept
    return AliasSweep(files, size, tuple(kept))


def alias_kept_note(folder):
    """The line for an alias folder that still holds something (audit round 52, B1), with the
    first three names in it (audit round 53, round 52's n5)."""
    try:
        names = sorted(os.listdir(folder), key=str.lower)
    except OSError:
        names = []
    what = ", ".join(names[:3]) + (f" (+{len(names) - 3} more)" if len(names) > 3 else "")
    text = (f"NOTE: {folder} is a folder for the wizard's temporary files, and something in it was "
            f"kept{': ' + what if what else ''}. Move what is yours to a folder of yours.")
    if any(n.lower().endswith(MAGICK_ALIAS_LINK) for n in names):
        text += (f" A file that ends in {MAGICK_ALIAS_LINK} is a photo with no other name left, or "
                 f"one a program still has open: if the next run leaves it there too, it is the "
                 f"photo -- rename it back to .tif.")
    return text


def report_temp_sweep(log, dry_run=False, inputs=()):
    """The temp folder's sweep and its lines, for every backend (audit round 49, B-8: no line
    claims who left a file). tw_* temp files older than LEFTOVER_MIN_AGE_S, then the alias
    folders of a wizard that ended (sweep_alias_folders), in the temp folder and in the root of
    each volume of `inputs` (audit round 52). Nothing in a dry run."""
    if dry_run:
        return
    folder = tempfile.gettempdir()
    n = sweep_temp_files()
    if n:
        log(f"Removed {n} old temp file(s) named tw_* from {folder}")
    roots = {r.lower(): r for r in map(volume_root, inputs) if r}
    for where in [folder] + [r for r in roots.values() if not same_path(r, folder)]:
        for line in alias_sweep_lines(where):
            log(line)


def alias_sweep_lines(folder):
    """sweep_alias_folders of one folder, and its lines (none when there was nothing to say)."""
    swept = sweep_alias_folders([folder])
    lines = [alias_kept_note(left) for left in swept.kept]
    if swept.files:
        lines.insert(0, f"Removed {swept.files} old ImageMagick alias file(s) of the wizard"
                     + (f" ({swept.size / 1e9:.2f} GB)" if swept.size else "") + f" from {folder}")
    return lines


def staged_leftovers(staging_dir, run_id):
    """(how many, bytes) of the files in a --staging-dir that an EARLIER run left there: the
    staged shape, another run id, old. REPORTED, never removed: a staging folder is shared by
    presets of different folders, and a staged file waits there until its group ends -- hours
    on a big folder -- so age alone proves nothing (audit round 34)."""
    count = size = 0
    now = time.time()
    try:
        with os.scandir(long_path(staging_dir)) as it:
            entries = list(it)
    except OSError:
        return 0, 0
    for e in entries:
        m = _SWEEP_STAGED.match(e.name)
        if (not m or m.group("id").lower() == run_id.lower()
                or (m.group("id") + m.group("hex")).isdigit()):
            continue
        try:
            if not e.is_file(follow_symlinks=False):
                continue
            st = e.stat(follow_symlinks=False)
        except OSError:
            continue
        if _leftover_old_enough(st, now):
            count += 1
            size += st.st_size
    return count, size


def size_text(n):
    """A file size for the log: 234.8 MB, 2.45 GB (powers of ten, like the measurements of the
    docs)."""
    return f"{n / 1e9:.2f} GB" if abs(n) >= 1e9 else f"{n / 1e6:.1f} MB"


def report_staged_leftovers(log, staging_dir, run_id):
    """The NOTE both backends give for what an earlier run left in a --staging-dir
    (staged_leftovers): reported, never removed."""
    count, size = staged_leftovers(staging_dir, run_id)
    if count:
        log(f"NOTE: {count} file(s) ({size_text(size)}) left in the staging folder by an "
            f"earlier run: {staging_dir}", "WARN")


# --- Running the per-file work --------------------------------------

#: Set when run_tasks is left before its end (Ctrl+C): a worker that reads a file itself in Python
#: stops at its next block (tasks_stopping; audit round 60). Cleared when run_tasks starts a pool, and
#: again once its pool has shut down (audit round 61, round 60's check m3: a later serial run in the same
#: process found it still set, and every decode said "stopped").
_TASKS_STOPPED = threading.Event()


def tasks_stopping():
    """True once the pool of run_tasks was left before its end (Ctrl+C): the decode of a worker in
    flight stops (written_wrong's `stop`) instead of going on to the end of the file."""
    return _TASKS_STOPPED.is_set()


def run_tasks(tasks, worker, workers):
    """Run `worker(task)` for every task, `workers` at a time, and yield (task, result)
    as each finishes, on the caller's thread: the caller logs, counts and moves files; the
    workers only run magick and exiftool. With one worker everything runs on the caller's
    thread, in order. An exception in a worker is yielded as its result. Left before its end
    (Ctrl+C), it sets the stop of tasks_stopping before it waits for the workers in flight."""
    if workers <= 1 or len(tasks) <= 1:
        for t in tasks:
            try:
                yield t, worker(t)
            except Exception as e:      # reported by the caller as that file's error
                yield t, e
        return
    from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
    _TASKS_STOPPED.clear()
    pool = ThreadPoolExecutor(max_workers=workers)
    try:
        futures = {pool.submit(worker, t): t for t in tasks}
        pending = set(futures)
        while pending:
            # A short timeout, not a plain wait: on Windows a wait on a lock cannot be
            # interrupted, and Ctrl+C would only be seen when the next file finished.
            done, pending = wait(pending, timeout=0.2, return_when=FIRST_COMPLETED)
            for fut in done:
                t = futures[fut]
                try:
                    yield t, fut.result()
                except Exception as e:
                    yield t, e
    except BaseException:
        # Ctrl+C, or the caller left the loop: a decode in flight stops at its next block
        _TASKS_STOPPED.set()
        raise
    finally:
        # also on Ctrl+C: nothing new starts, and the files in flight finish their step
        pool.shutdown(wait=True, cancel_futures=True)
        # every worker has ended: the stop was theirs, and the next run of this process starts clear
        _TASKS_STOPPED.clear()
