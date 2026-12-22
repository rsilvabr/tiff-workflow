"""
tiff_workflow.wizard -- TIFF Workflow Manager, the wizard `python convert_tiff.py` starts

Unified wizard for TIFF processing workflows:
  [1] Compress TIFFs  → Zip/Deflate, modes 0-9 (any folder)
  [2] Fuji: Copy EXIF from JPEG to TIFF (AutoFind, S3/S5 Pro)
  [3] Fuji: Compress → Zip/Deflate (AutoFind, S3/S5 Pro)
  [4] Fuji: Copy+Compress, one after the other (AutoFind, S3/S5 Pro)
  [5] Restore OLD_TIFFs move TIFFs back to parent folder
  [6] Delete OLD_TIFFs verify copy, then purge
  [7] Diagnose TIFFs check if 16-bit is real or padded
  [8] Generate Thumbnails create sRGB thumbnails from TIFFs

Supports AutoFind for S3/S5 Pro folders, persistent config,
and streaming output from the backend scripts.
"""

# The release, written into xmpMM:History by the padded 16 -> 8-bit conversion. Not a
# setting: one copy, in tiff_workflow/__init__.py (tests/test_diagnose_preset.py pins it to
# the newest docs/CHANGELOG.md section).
from . import TOOLKIT_NAME, TOOLKIT_URL, TOOLKIT_VERSION  # noqa: F401  (TOOLKIT_URL: read here too)

DEBUG_TIMING = False  # Set True to benchmark compression modes

WORKER_MEMORY_FRACTION = 0.8
# Caps the parallel workers of the Python workflows (diagnose, padded compress,
# Delete OLD_TIFFs) so their ImageMagick processes fit in memory: the peak of one
# worker is estimated from the largest image of the batch (a `magick compare`
# holds ~68 bytes per pixel -- 5.4 GB for an 84 MP scan). The run uses at most
# this fraction of the memory WORKER_MEMORY_LIMIT picks. 0 disables the cap.

WORKER_MEMORY_LIMIT = "both"
# "both" -> the smaller of what the system can still commit (RAM + pagefile)
#           and the physical RAM still available (default);
# "commit" or "physical" -> only that reading.

DIAGNOSE_CACHE = True
# Diagnose (workflow 7, its Repeat and its presets) remembers each TIFF's verdict --
# real 16-bit, padded, partly padded, not 16-bit -- with its size and modification time in
# .convert_tiff_diagnose_cache.json next to the config, written every 30 seconds while
# it runs; the next run checks only the files that are new or changed. Errors, and the padded
# files that cannot be converted, are never remembered. The padded -> 8-bit conversion still
# compares every file's pixels before replacing it. False = check everything on every run.

PADDED_ZIP_LEVEL = 7
# The ZIP (Deflate) level 1-9 of the padded 16 -> 8-bit conversion (Diagnose, workflow 7).
# 7 is what ImageMagick writes when it is not told; 5 measured 56 % faster for 3 % larger on a
# 45 MP 8-bit file (AI_tools, 14/11/2026). The pixels are the same at every level.

BACKEND_STOP_GRACE_S = 60
# Ctrl+C while a backend runs: the backend got the same Ctrl+C and puts things back (originals
# to their places, its temp and staged files removed). The wizard waits this many seconds for
# it to end, printing what it says, before it stops it by force; a second Ctrl+C stops it at
# once (audit round 43, E-2: it was stopped by force at once, and its clean-up never ran).

# Subprocess timeouts (seconds)
CONVERT_TIMEOUT_S = 60   # magick depth/format conversions
COMPARE_TIMEOUT_S = 120  # magick compare (RMSE)

# audit round 16: fixed timeouts false-failed multi-GB film scans on slow disks.
# Every magick/exiftool call that processes a WHOLE file (depth convert, RMSE
# compare, full integrity decode, full metadata dump) now scales its timeout with
# input size:
#
#     timeout_s = base + size_mb * TIMEOUT_S_PER_MB      (floor: base)
#
# 0.25 s/MB tolerates a combined read+decode+write throughput of ~4 MB/s --
# slower than a USB-2 hard disk. Multiplied by the number of workers running at
# once (_TIMEOUT_LOAD): they share the disk. Header-only probes (identify,
# single-tag exiftool reads) keep their short fixed timeouts.
TIMEOUT_S_PER_MB = 0.25

import argparse
import ast
import atexit
import concurrent.futures
import contextlib
import csv
import fnmatch
import functools
import hashlib
import io
import json
import locale
import os
import platform
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections import Counter
from dataclasses import asdict, dataclass, replace
from datetime import date, datetime
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple

# --- Yes / no -------------------------------------------------------
# One reader for every yes/no question, the same words on both screens (v3.1 phase 6, T2):
# until then six readers disagreed -- "yes" typed out counted as NO in 22 questions of the
# plain screen, and the Portuguese "s"/"sim" the owner types was NO nearly everywhere.
_YES_WORDS = ("y", "yes", "s", "sim")
_NO_WORDS = ("n", "no", "nao", "não")


def _yes(answer, default: bool) -> Optional[bool]:
    """A typed answer read as yes/no; Enter is the question's default -- "no" for every
    question that deletes or replaces --, and None for anything else: the question is asked
    again (T2; the plain screen used to take the default for it too, so `nope` at a question
    whose default is yes moved or ran -- review of v3.1, V2)."""
    a = (answer or "").strip().lower()
    if not a:
        return default
    if a in _YES_WORDS:
        return True
    if a in _NO_WORDS:
        return False
    return None


try:
    from rich.console import Console
    from rich.panel import Panel
    from rich.table import Table
    from rich.text import Text
    from rich.box import SIMPLE as BOX_SIMPLE
    from rich.prompt import Prompt, InvalidResponse
    from rich.prompt import Confirm as _RichConfirm

    class Confirm(_RichConfirm):
        """Rich's yes/no question with the plain screen's words (y/yes/s/sim, n/no/nao/não);
        another answer is asked again, as Rich does."""

        def process_response(self, value: str) -> bool:
            a = value.strip().lower()
            if a in _YES_WORDS:
                return True
            if a in _NO_WORDS:
                return False
            raise InvalidResponse(self.validate_error_message)

    class _CaselessPrompt(Prompt):
        """Rich's question whose choices are matched without case (`u` is the menu's `U`;
        audit round 34). Rich's own case_sensitive= needs 13.9: not depended on. `ask` is not
        overridden, so a test double of Prompt.ask still answers it; _ask maps the answer to
        the choice as written."""

        def check_choice(self, value: str) -> bool:
            assert self.choices is not None
            return value.strip().casefold() in [c.casefold() for c in self.choices]

    RICH_AVAILABLE = True
    console: Optional[Console] = Console(force_terminal=True)
except ImportError:
    RICH_AVAILABLE = False
    console = None


# --- One screen (v3.1 phase 7, T4) ----------------------------------------------
# What the wizard shows and asks goes through these functions; only they know whether Rich is
# there (154 `if RICH_AVAILABLE` forks said most things twice, and the two halves drifted
# apart). A text is given plain -- or as a list of parts, each a text or a (text, style)
# pair. On the Rich screen it becomes a Text, in which Rich reads no markup: a folder named
# "[bold]", "[/b]" or "G:\" shows as it is, with nothing to escape.

def _plain(text) -> str:
    """`text` (a text or a list of parts) as the plain screen prints it."""
    if isinstance(text, str):
        return text
    return "".join(p[0] if isinstance(p, tuple) else p for p in text)


def _rich_text(text, style: str = ""):
    """`text` (a text or a list of parts) as a Rich Text, in `style`; a part's own style wins
    over `style`, as an inner markup tag did."""
    out = Text()
    for p in ([text] if isinstance(text, str) else text):
        if isinstance(p, tuple):
            out.append(p[0], style=p[1] or None)
        else:
            out.append(p)
    if style:
        out.stylize_before(style)
    return out


def _highlighted(t):
    """`t` over the console's highlighting -- what console.print does to a string (numbers,
    paths, ...), so the screen keeps its colours."""
    highlighter = getattr(console, "highlighter", None)
    if highlighter is None:
        return t
    out = highlighter(t.plain)
    out.copy_styles(t)
    return out


def _say(text, style: str = "") -> None:
    """Show `text` (a text or a list of parts), in `style` on the Rich screen."""
    if RICH_AVAILABLE and console:
        console.print(_highlighted(_rich_text(text, style)))
    else:
        print(_plain(text))


def _error(text) -> None:
    """An error: red on the Rich screen, `ERROR: ` in front on the plain one."""
    if RICH_AVAILABLE and console:
        console.print(_highlighted(_rich_text(text, "red")))
    else:
        print(f"ERROR: {_plain(text)}")


def _warn(text) -> None:
    """A warning: yellow on the Rich screen, `WARNING: ` in front on the plain one."""
    if RICH_AVAILABLE and console:
        console.print(_highlighted(_rich_text(text, "yellow")))
    else:
        print(f"WARNING: {_plain(text)}")


def _ask(question, default: Optional[str] = None, style: str = "cyan",
         choices: Optional[List[str]] = None) -> str:
    """A question answered with a line of text, stripped. Enter gives `default` (shown
    after the question, also when empty; None = nothing shown, Enter gives ""). With
    `choices`, an answer that is not one of them is asked again, on both screens; a choice is
    matched without case and returned as written in `choices` (audit round 34: `u` was refused
    by a menu that offers `U`)."""
    def as_written(answer: str) -> str:
        for c in choices or ():
            if c.casefold() == answer.casefold():
                return c
        return answer

    if RICH_AVAILABLE and console:
        kw: Dict[str, Any] = {} if default is None else {"default": default}
        if choices is not None:
            kw["choices"] = choices
            return as_written(_CaselessPrompt.ask(_rich_text(question, style), **kw).strip())
        return Prompt.ask(_rich_text(question, style), **kw).strip()
    shown = _plain(question) + (f" ({'/'.join(choices)})" if choices else "")
    prompt = f"{shown}: " if default is None else f"{shown} [{default}]: "
    folded = [c.casefold() for c in choices] if choices is not None else None
    while True:
        answer = input(prompt).strip()
        if not answer and default is not None:
            return default            # unchecked against the choices, as Rich does
        if folded is None or answer.casefold() in folded:
            return as_written(answer)  # Enter without a default: "" -- unless there are choices
        print("Please select one of the available options")


def _ask_yes_no(question, default: bool, style: str = "") -> bool:
    """A yes/no question; the words are _yes's on both screens, and an answer that is neither
    is asked again on both (the Rich screen's own sentence on the plain one)."""
    if RICH_AVAILABLE and console:
        return Confirm.ask(_rich_text(question, style), default=default)
    prompt = f"{_plain(question)} [{'Y/n' if default else 'y/N'}]: "
    while True:
        verdict = _yes(input(prompt), default)
        if verdict is not None:
            return verdict
        print("Please enter Y or N")


def _table(columns: List[Dict], rows: List[list], panel: Optional[Dict] = None, **table_kw) -> None:
    """A table from one description, for both screens. `columns`: dicts with "name" and
    add_column's keywords (style, justify, width); a cell -- and a title -- is a text or a
    (text, style) pair; `table_kw` go to Rich's Table, `panel` (Panel's keywords) puts it in
    a panel. The plain screen prints the title and the columns aligned, two spaces apart.
    A title given as plain text stays Rich markup -- the wizard's own titles, no user text --
    so a Table title keeps Rich's own title style."""
    def text(x):
        if isinstance(x, tuple):
            return Text(str(x[0]), style=x[1] or None)
        return Text("" if x is None else str(x))

    def cell(x):
        return str(x[0]) if isinstance(x, tuple) else ("" if x is None else str(x))

    if RICH_AVAILABLE and console:
        kw = dict(table_kw)
        if isinstance(kw.get("title"), tuple):
            kw["title"] = text(kw["title"])
        table = Table(**kw)
        for c in columns:
            c = dict(c)
            table.add_column(c.pop("name", ""), **c)
        for row in rows:
            table.add_row(*(text(x) for x in row))
        if panel:
            pk = dict(panel)
            if isinstance(pk.get("title"), tuple):
                pk["title"] = text(pk["title"])
            console.print(Panel(table, **pk))
        else:
            console.print(table)
        return
    if panel and panel.get("title"):
        print(f"--- {cell(panel['title'])} ---")
    if table_kw.get("title"):
        print(cell(table_kw["title"]))
    grid = ([[c.get("name", "") for c in columns]] if table_kw.get("show_header", True) else [])
    grid += [[cell(x) for x in row] for row in rows]
    if not grid:
        return
    widths = [max(len(r[i]) for r in grid) for i in range(len(columns))]
    for r in grid:
        cells = []
        for i, value in enumerate(r):
            how = columns[i].get("justify", "left")
            cells.append(value.rjust(widths[i]) if how == "right" else
                         value.center(widths[i]) if how == "center" else value.ljust(widths[i]))
        print(" " + "  ".join(cells).rstrip())


def _panel(text, title: str, style: str = "") -> None:
    """`text` (a text or a list of parts) in a framed panel titled `title`; on the plain
    screen the title over the text."""
    if RICH_AVAILABLE and console:
        console.print(Panel(_highlighted(_rich_text(text)), title=title, border_style=style or "none"))
    else:
        print(f"--- {title} ---")
        print(_plain(text))


# --- Paths ---------------------------------------------------------

#: The package: this wizard, the three backends and what they share (v3.1 phase 9).
PACKAGE_DIR = Path(__file__).parent.resolve()
#: The installation: the entry point convert_tiff.py and the package. The settings overlay
#: (".tiff_workflow_settings.json", "next to the scripts") and manifests/ are here.
INSTALL_DIR = PACKAGE_DIR.parent
#: What runs a backend: the entry point, with the backend's subcommand.
ENTRY = INSTALL_DIR / "convert_tiff.py"

# What the three backends share; the wizard uses its helpers instead of carrying copies of
# them (v3.1 phase 5). The subcommands are the entry point's.
from . import common as tw  # noqa: E402
from .cli import SUBCOMMANDS  # noqa: E402


# --- Settings overlay ----------------------------------------------
#
# `.tiff_workflow_settings.json` changes the settings at the top of the scripts WITHOUT
# editing them (jxl-photo's overlay, same rules). Sections: compress_tiff_zip, copy_exif,
# generate_thumbnails, convert_tiff. Only the names in a script's OVERLAY_SPECS table (or
# _OVERLAY_SETTINGS below) are ever taken: nothing that
# deletes, overwrites or is chosen per run (mode, safe_mode, delete_source, ...). A value that
# does not pass its spec, an unreadable file, an unknown name: the script's own value stays and
# a warning says so; it never stops a run. A `-Param` on the command line always beats the file.

_SETTINGS_OVERLAY_FILE = tw.SETTINGS_OVERLAY_FILE
_SETTINGS_OVERLAY_ENV = tw.SETTINGS_OVERLAY_ENV

#: script file -> its section of the overlay file
_OVERLAY_SECTIONS = {
    "compress_tiff_zip.py": "compress_tiff_zip",
    "copy_exif_to_tiff.py": "copy_exif",
    "generate_thumbnails.py": "generate_thumbnails",
}


def _settings_overlay_path() -> Optional[Path]:
    """The overlay file to read (it may not exist), or None when TIFFWORKFLOW_SETTINGS is
    set but empty (overlay OFF): tw.settings_overlay_path, looking next to this script --
    the variable, then next to the scripts if the file is there, then the user profile."""
    path = tw.settings_overlay_path(str(INSTALL_DIR))
    return Path(path) if path is not None else None

# The overlay grammar is the backends' own (one reader: the wizard plans with the value the
# backend will run with).
_overlay_object_pairs = tw._overlay_object_pairs
_overlay_value = tw._overlay_value


def _settings_overlay_section(path: Optional[Path], section: str) -> Optional[dict]:
    """{name: value} of `section` of the overlay file at `path`; None when there is no path,
    no file or no such section. Raises ValueError/OSError for a file that cannot be read or
    whose root or section is not a JSON object."""
    if path is None or not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8-sig"),
                      object_pairs_hook=_overlay_object_pairs)
    if not isinstance(data, dict):
        raise ValueError("not a JSON object")
    sect = data.get(section)
    if sect is None:
        return None
    if not isinstance(sect, dict):
        raise ValueError(f"the '{section}' entry is not an object")
    return sect


def _parse_setting_text(spec: str, text: str):
    """What the user typed for a setting of this spec, as the JSON value _overlay_value then
    checks; raises ValueError for text that is not that kind at all. An empty answer (or
    none/null) for a `path?` is null."""
    kind = spec.partition(":")[0]
    t = text.strip()
    if kind == "path?" and (t == "" or t.lower() in ("none", "null")):
        return None
    if kind == "bool":
        if t.lower() in ("y", "yes", "true", "on", "1"):
            return True
        if t.lower() in ("n", "no", "false", "off", "0"):
            return False
        raise ValueError("answer yes or no")
    if kind in ("int", "intstr"):
        return int(t)
    if kind == "float":
        return float(t)
    return t


# --- Reading the backend scripts -----------------------------------
#
# The backends declare their parameters in a PARAMS table (name, kind, default, help) and
# what the overlay may change in an OVERLAY_SPECS table, both written with literals. They are
# read here with `ast`, never imported: reading a default must not run the script, and an
# edited default (a user's own setting) is read exactly as written.

@functools.lru_cache(maxsize=None)
def _backend_tables(script_name: str) -> Tuple[Tuple["tw.P", ...], Tuple[Tuple[str, str], ...]]:
    """(params, overlay specs) of a backend next to this file: params as tw.P in the script's
    order -- the very table the backend binds its command line with (it is written with
    literals only) --, specs as ((name, spec), ...). ((), ()) when the file cannot be read or
    parsed; an entry that does not make a tw.P is left out."""
    try:
        text = (PACKAGE_DIR / script_name).read_text(encoding="utf-8", errors="replace")
        tree = ast.parse(text)
    except (OSError, SyntaxError, ValueError):
        return (), ()
    params: List["tw.P"] = []
    specs: List[Tuple[str, str]] = []
    for node in tree.body:
        if not isinstance(node, ast.Assign):
            continue
        names = [t.id for t in node.targets if isinstance(t, ast.Name)]
        if "PARAMS" in names and isinstance(node.value, (ast.Tuple, ast.List)):
            for call in node.value.elts:
                if not (isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
                        and call.func.id == "P"):
                    continue
                try:
                    p = tw.P(*[ast.literal_eval(a) for a in call.args],
                             **{k.arg: ast.literal_eval(k.value) for k in call.keywords if k.arg})
                except (ValueError, SyntaxError, TypeError):
                    continue
                if isinstance(p.name, str) and isinstance(p.kind, str):
                    p.help = str(p.help or "")
                    params.append(p)
        elif "OVERLAY_SPECS" in names:
            try:
                table = ast.literal_eval(node.value)
            except (ValueError, SyntaxError):
                table = {}
            if isinstance(table, dict):
                specs = [(str(k), str(v)) for k, v in table.items()]
    return tuple(params), tuple(specs)


def _backend_param(script_name: str, name: str) -> Optional["tw.P"]:
    """The P of a backend parameter (its range: lo/hi), or None."""
    return next((p for p in _backend_tables(script_name)[0] if p.name == name), None)


def _setting_checked(script_name: Optional[str], name: str, spec: str, value):
    """A settings-file or Advanced value checked as the backend's reader checks it: the spec,
    then the range of its P (tw.overlay_checked; audit round 34). `script_name` None: this
    wizard's own settings (no P)."""
    p = _backend_param(script_name, name) if script_name else None
    return tw.overlay_checked(spec, value, p)


def _backend_overlay_specs(script_name: str) -> Dict[str, str]:
    """{name: spec} of a backend's OVERLAY_SPECS table; {} when the file cannot be read or
    has none."""
    return dict(_backend_tables(script_name)[1])


def _overlay_scan(script_name: str):
    """(path, {name: checked value}, [warning, ...]) of the overlay for a backend. Never
    raises: an unreadable overlay is ([], no values, one warning)."""
    path = None
    try:
        path = _settings_overlay_path()
        section = _settings_overlay_section(path, _OVERLAY_SECTIONS[script_name])
    except Exception as e:
        return path, {}, [f"{path}: not read ({e}); no setting changed"]
    values: Dict[str, object] = {}
    warnings: List[str] = []
    specs = _backend_overlay_specs(script_name)
    for name, value in (section or {}).items():
        spec = specs.get(name)
        if spec is None:
            warnings.append(f"{name} is not a setting the overlay can change in "
                            f"{_OVERLAY_SECTIONS[script_name]}; ignored")
            continue
        ok, checked = _setting_checked(script_name, name, spec, value)
        if not ok:
            warnings.append(f"{name} = {json.dumps(value, ensure_ascii=False)} is not "
                            f"valid ({checked}); the script's value is kept")
            continue
        values[name] = checked
    return path, values, warnings


def _overlay_values(script_name: str) -> Dict[str, object]:
    """{name: checked value} the overlay gives a backend. No cache (a save from the Script
    settings menu counts at once). Never raises."""
    try:
        return _overlay_scan(script_name)[1]
    except Exception:
        return {}


#: What the overlay may change in this file's own settings: name -> spec. A setting that is
#: not here keeps the value written above.
_OVERLAY_SETTINGS = {
    "WORKER_MEMORY_FRACTION": "float:0:2",   # 0 = no cap; above 1 trusts the estimate (jxl-photo: 0-2)
    "WORKER_MEMORY_LIMIT": "choice:both|commit|physical",
    "PADDED_ZIP_LEVEL": "int:1:9",
    "DIAGNOSE_CACHE": "bool",
    "CONVERT_TIMEOUT_S": "int:1:",
    "COMPARE_TIMEOUT_S": "int:1:",
    "TIMEOUT_S_PER_MB": "float:0.01:",
}


def _apply_settings_overlay(namespace: dict) -> dict:
    """Apply the `convert_tiff` section to `namespace` (this module's globals(), right here:
    the settings above are already defined and nothing has read them yet), read by
    tw.read_settings_overlay with _OVERLAY_SETTINGS as its table. Returns {"path", "applied",
    "warnings"} for the start-up notice. Never raises."""
    overlay = tw.read_settings_overlay("convert_tiff", _OVERLAY_SETTINGS, str(INSTALL_DIR))
    namespace.update(overlay["values"])
    return {"path": Path(overlay["path"]) if overlay["path"] else None,
            "applied": list(overlay["values"]), "warnings": list(overlay["warnings"])}

_SETTINGS_OVERLAY = _apply_settings_overlay(globals())


# --- Config -------------------------------------------------------

def _config_base() -> Path:
    """Folder of the config file (and of the Diagnose cache next to it)."""
    if platform.system() == "Windows":
        return Path(os.environ.get("USERPROFILE", Path.home()))
    return Path.home()


@dataclass
class ToolConfig:
    """Configuration for convert_tiff tools."""
    staging_dir: Optional[str] = None
    default_workers: int = 8

    last_input_dir: Optional[str] = None
    last_workers: Optional[int] = None
    last_staging: Optional[str] = None
    last_mode: Optional[int] = None
    # Per-machine default for --exclude-folders (';'-separated folder NAMES).
    # Lives in the local config, never hardcoded: a fresh install defaults to
    # empty so nobody silently skips folders they did not choose to skip.
    last_exclude_folders: Optional[str] = None
    # The same for compress's --include-folders (only the folders of those names, v3.2).
    last_include_folders: Optional[str] = None
    # Journal of the last executed workflow (for "Repeat last workflow").
    # Stores each command line as [subcommand, *args] (_journal_line) -- repeating
    # runs those arguments under this Python with the backend next to this wizard,
    # so no wizard state has to be reconstructed. Dry-run is never stored.
    last_run_kind: Optional[str] = None
    last_run_label: Optional[str] = None
    last_run_commands: Optional[List[List[str]]] = None
    last_run_time: Optional[str] = None
    # Path of the last manifest CSV run (menu option 3). Only the path is
    # kept -- a repeat re-reads the CSV through the same loader guards.
    last_manifest_path: Optional[str] = None
    # Settings of the last manifest run (menu 3), so a repeat or a preset runs it with
    # the SAME answers: the step_basic_params dict and the mode for rows without one.
    last_manifest_workflow: Optional[Dict] = None
    last_manifest_default_mode: Optional[int] = None
    # AutoFind of the last Fuji workflow (2/3/4): {"root": str, "patterns": [str]}.
    # A repeat or preset searches again, so sessions added since are included.
    last_autofind: Optional[Dict] = None
    # Settings of the last Diagnose run (workflow 7): {"roots": [str], "scope": str,
    # "skip_names": str, "workers": int, "temp_dir": str|None, "convert_padded": bool}
    # (until v3.1.1 also "compress_tmp", the compression of the check's temp TIFFs: ignored
    # now). A repeat or preset re-scans the roots and REPORTS; it converts the padded files
    # only with convert_padded, through temp_dir.
    last_diagnose: Optional[Dict] = None
    # Named snapshots of the journal above: name -> {kind, label, commands, time,
    # manifest_path, manifest_workflow, manifest_default_mode, autofind, diagnose,
    # saved_at}.
    presets: Optional[Dict[str, Dict]] = None
    # The menu's "a new release is out" line (see _update_check_start): GitHub is asked at
    # most once a day, and only when this is true. Also off with the environment variable
    # TIFFWORKFLOW_NO_UPDATE_CHECK (any non-empty value). Edited in the config file.
    check_for_updates: bool = True
    update_checked_on: str = ""       # YYYY-MM-DD of the last answer GitHub gave
    update_latest_seen: str = ""      # the tag it answered


def _write_json_file(path: Path, data, prefix: str, ensure_ascii: bool = True,
                     indent: Optional[int] = 2) -> None:
    """`data` as the JSON file `path`, in UTF-8: a temp file in the same folder, then one
    replacing rename (tw.move_file_replacing). The file is whole at every moment -- a run
    killed mid-write leaves the old one. `indent` None: one line (the Diagnose cache, which
    can hold many thousand files). Raises OSError."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=prefix, suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as f:
            json.dump(data, f, indent=indent, ensure_ascii=ensure_ascii)
            f.write("\n")
        tw.move_file_replacing(tmp, str(path))
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _read_config_json(path: Path):
    """The JSON of the config file. Read as UTF-8 (with or without a BOM: what the wizard writes,
    and what an editor saves today); a file saved by hand in the ANSI code page still reads.
    Until the review of v3.1 (V3) it was read in the ANSI code page only, so a hand-edited UTF-8
    file with a Japanese name was "unreadable". Raises what reading or parsing raises."""
    data = path.read_bytes()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode(locale.getpreferredencoding(False), errors="strict")
    return json.loads(text)


class ConfigManager:
    """Persistent JSON config for convert_tiff."""

    def __init__(self):
        self.config_path = self._get_config_path()
        self.config = ToolConfig()
        # Every write of the config file holds this lock: the release check answers from a
        # background thread (save_update_answer) while the menu thread may save too.
        self._save_lock = threading.Lock()
        # Release-notice state of this run (see _update_check_start): the poll function and
        # the (tag, page URL) of a newer release, when there is one.
        self.update_poll = None
        self.update_available = None
        # A config file that exists and could not be read: the first save keeps it aside before
        # writing over it (_keep_unreadable_config) -- it holds the presets.
        self._unreadable = False
        self._load_config()

    def _get_config_path(self) -> Path:
        return _config_base() / ".convert_tiff_config.json"

    def _load_config(self) -> None:
        if self.config_path.exists():
            try:
                data = _read_config_json(self.config_path)
                for k, v in data.items():
                    if hasattr(self.config, k):
                        setattr(self.config, k, v)
                self._sanitise_presets()
            except Exception as e:
                # audit round 16: a corrupt config was swallowed silently and the
                # wizard ran on defaults with no hint why the saved state vanished.
                self._unreadable = True
                print(f"WARNING: ignoring unreadable config file {self.config_path}: {e}",
                      file=sys.stderr)

    def _keep_unreadable_config(self) -> None:
        """Before the first save over a config file that could not be read: a copy of it next
        to it (`.convert_tiff_config.json.unreadable`, or with the time when that exists), so
        the presets in it are not lost to a save of the defaults. Once per run."""
        self._unreadable = False
        if not self.config_path.exists():
            return
        keep = self.config_path.with_name(self.config_path.name + ".unreadable")
        if keep.exists():
            keep = keep.with_name(f"{keep.name}.{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        shutil.copy2(str(self.config_path), str(keep))
        print(f"WARNING: the unreadable config file was kept as {keep}", file=sys.stderr)

    def _sanitise_presets(self) -> None:
        """Drop presets that are not a name -> settings mapping.

        The config file is a plain JSON the user can (and does) hand-edit, and
        every consumer of `presets` assumed both levels were dicts: a list, or a
        single preset saved as a string, took down the preset menu, --list-presets
        and the main menu's counter with a traceback before anything could be
        run. Discarding the malformed entries with a warning keeps the good ones
        usable -- and the file is only rewritten when the user saves, so nothing
        is lost behind their back. An entry whose journal could never run (no
        label, or no commands and not a manifest) is discarded here too: it would
        only refuse at run time.
        """
        raw = self.config.presets
        if raw is None:
            return
        if not isinstance(raw, dict):
            print(f"Warning: 'presets' in the config is a {type(raw).__name__}, not a "
                  f"mapping of name -> settings. Ignoring it.", file=sys.stderr)
            self.config.presets = {}
            return
        clean, bad = {}, []
        for name, body in raw.items():
            if isinstance(name, str) and isinstance(body, dict) and _journal_runnable(body):
                clean[name] = body
            else:
                bad.append(str(name))
        if bad:
            print(f"Warning: ignoring {len(bad)} malformed preset(s) in the config: "
                  f"{', '.join(sorted(bad)[:5])}"
                  + (" ..." if len(bad) > 5 else ""), file=sys.stderr)
        self.config.presets = clean

    def save_config(self) -> None:
        """Write the whole config -- presets included -- through a temp file in its folder and
        one replacing rename, in UTF-8 (v3.1 phase 6, W-O9: it truncated the file and wrote it
        in place, so a run killed mid-write lost every preset)."""
        try:
            with self._save_lock:
                if self._unreadable:
                    self._keep_unreadable_config()
                _write_json_file(self.config_path, asdict(self.config), ".convert_tiff_config.")
        except Exception as e:
            # audit round 16: same story on save -- a config that silently never
            # persisted looked exactly like one that did.
            print(f"WARNING: could not save config file {self.config_path}: {e}",
                  file=sys.stderr)

    def save_update_answer(self, checked_on: str, tag: Optional[str]) -> None:
        """Keep a release lookup's answer, from any thread: set the two fields in memory,
        then rewrite ONLY those two keys in the file on disk (read, change, write through a
        temp file + os.replace, under the save lock). The background thread must never
        serialise the whole config while the menu thread changes it -- it would write a stale
        copy of everything else (presets, the journal). A file that exists but does not parse
        is left alone. Raises OSError when the file cannot be written; the caller decides."""
        with self._save_lock:
            self.config.update_checked_on = checked_on
            if tag:
                self.config.update_latest_seen = tag
            data: Dict = {}
            if self.config_path.exists():
                try:
                    data = _read_config_json(self.config_path)
                except Exception:
                    return
                if not isinstance(data, dict):
                    return
            data["update_checked_on"] = self.config.update_checked_on
            data["update_latest_seen"] = self.config.update_latest_seen
            _write_json_file(self.config_path, data, ".convert_tiff_config.")


# --- New-release notice -------------------------------------------------
# Model: jxl-photo's _update_notice family (v2.25.1), without the jxl-thumb part. GitHub is
# asked for the latest release with one anonymous request: a generic User-Agent, no token,
# nothing else sent. Off with check_for_updates = false in the config or the environment
# variable TIFFWORKFLOW_NO_UPDATE_CHECK. Only the interactive menu asks: --run-preset,
# --list-presets and --version never touch the network.

_UPDATE_OWNER = "rsilvabr"
_UPDATE_TIMEOUT = 3          # seconds: a slow or absent network stays silent
_UPDATE_ENV = "TIFFWORKFLOW_NO_UPDATE_CHECK"


def _update_check_off(cfg) -> bool:
    return (not cfg.config.check_for_updates) or bool(os.environ.get(_UPDATE_ENV))


def _update_repo() -> str:
    """The repository whose releases this copy follows: the Windows program (a frozen
    build) follows tiff-workflow-exe, the scripts follow tiff-workflow."""
    return "tiff-workflow-exe" if getattr(sys, "frozen", False) else "tiff-workflow"


def _version_key(text: Optional[str]):
    """(major, minor, patch, final) of "v3.1.0", "3.1.1-rc1" (a test release of 3.1.1, the
    name since v3.1.1-rc1, as jxl-photo's since v2.30.1-rc1), "3.4.0-dev1" (a development
    version, a tag only, since 3.4.0-dev1: a test version too), "2.7.4_beta1" (the old name)
    or "v3.1.0-exe1" (the exe's package revision is ignored: exe2 of the same release is not
    news here), or None. A test release sorts before its release: a copy running 3.1.1-rc1
    is told when 3.1.1 is out (GitHub's "latest" never names a test release itself)."""
    m = re.match(r"^v?(\d+)\.(\d+)\.(\d+)(_beta\d+|-rc\d+|-dev\d+)?(?:-exe\d+)?$", (text or "").strip())
    if not m:
        return None
    return (int(m.group(1)), int(m.group(2)), int(m.group(3)), 0 if m.group(4) else 1)


def _latest_release_tag(repo: str, timeout: float = _UPDATE_TIMEOUT) -> Optional[str]:
    """The tag of the repository's latest release (GitHub leaves pre-releases out of
    "latest"), or None on any failure: no network, a timeout, a rate limit, an answer that
    is not what it should be. Sends no personal data: a generic User-Agent, no token."""
    import urllib.request
    url = f"https://api.github.com/repos/{_UPDATE_OWNER}/{repo}/releases/latest"
    req = urllib.request.Request(url, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "tiff-workflow-update-check"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            data = json.loads(r.read(65536).decode("utf-8"))
        tag = data.get("tag_name") if isinstance(data, dict) else None
        return tag if isinstance(tag, str) and _version_key(tag) else None
    except Exception:
        return None


def _kept_update_notice(cfg, checked_before: bool = False) -> Optional[Tuple[str, str]]:
    """(the menu line, the release page URL) from the answer kept in the config (no network),
    or None. checked_before: the answer came from an earlier run, so the line says when."""
    if _update_check_off(cfg):
        return None
    latest = cfg.config.update_latest_seen
    mine, theirs = _version_key(TOOLKIT_VERSION), _version_key(latest)
    if not mine or not theirs or theirs <= mine:
        return None
    url = f"https://github.com/{_UPDATE_OWNER}/{_update_repo()}/releases/latest"
    line = (f"A new release is out: {latest} (this copy is {TOOLKIT_VERSION}) -- "
            f"[U] in the menu opens its page.")
    if checked_before and cfg.config.update_checked_on:
        line += f" (Checked by an earlier run on {cfg.config.update_checked_on}.)"
    return (line, url)


def _update_check_start(cfg):
    """The daily release lookup without making the menu wait: GitHub is asked in a background
    thread, which KEEPS the answer itself (save_update_answer) as soon as it is in, so the
    next run shows it even when this one is closed first. A day counts only once GitHub
    answered: no network, a timeout or a rate limit leave the day unmarked and the next run
    asks again. Returns poll(wait=0.0) -> the notice or None: until the answer is in, the one
    an earlier run kept (with its date); after it, the fresh one. Off: no thread, no notice.
    Already asked today: no thread."""
    if _update_check_off(cfg):
        return lambda wait=0.0: None
    today = date.today().isoformat()
    if cfg.config.update_checked_on == today:
        notice = _kept_update_notice(cfg, checked_before=True)
        return lambda wait=0.0: notice
    fresh: Dict[str, bool] = {"answered": False}

    def _ask():
        tag = _latest_release_tag(_update_repo())
        if tag:
            try:
                cfg.save_update_answer(today, tag)
            except Exception:
                pass
            fresh["answered"] = True

    worker = threading.Thread(target=_ask, name="update-check", daemon=True)
    worker.start()

    def poll(wait: float = 0.0):
        if worker.is_alive():
            worker.join(wait)
        answered = not worker.is_alive() and fresh["answered"]
        return _kept_update_notice(cfg, checked_before=not answered)
    return poll


def _update_check_now(cfg) -> Tuple[str, Optional[Tuple[str, str]]]:
    """Menu 4: ask GitHub now (whatever was asked today) and keep the answer. Returns
    (the line to print, the notice or None)."""
    if _update_check_off(cfg):
        return ("Release check: off (check_for_updates in the config file, or "
                f"{_UPDATE_ENV}).", None)
    tag = _latest_release_tag(_update_repo())
    if not tag:
        # what was known stays known (audit round 34: the U line went away with no answer)
        return (f"Release check: GitHub did not answer (this copy is {TOOLKIT_VERSION}).",
                _kept_update_notice(cfg, checked_before=True))
    try:
        cfg.save_update_answer(date.today().isoformat(), tag)
    except Exception:
        pass
    notice = _kept_update_notice(cfg)
    if notice:
        return (notice[0], notice)
    return (f"Release check: up to date ({tag} is the latest release; this copy is "
            f"{TOOLKIT_VERSION}).", None)


# --- Dependency check ----------------------------------------------

#: The backends this wizard runs (in PACKAGE_DIR).
BACKEND_SCRIPTS = [
    "compress_tiff_zip.py",
    "generate_thumbnails.py",
    "copy_exif_to_tiff.py",
]
#: ...and the module the three of them import.
BACKEND_SHARED = "common.py"
#: The name of each backend on the entry point's command line and in a journal (v3.1, T8:
#: [subcommand, *args]) is SUBCOMMANDS, imported from tiff_workflow/cli.py above.

def _probe_version(cmd: List[str], timeout: int = 10) -> Optional[str]:
    """Run a version probe, return the first non-empty output line or None."""
    try:
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if result.returncode != 0:
            return None
        for line in (result.stdout or "").splitlines():
            if line.strip():
                return line.strip()
    except Exception:
        pass
    return None


#: The loose scripts of v3.0.0. Copied over a v3.0.0 folder, v3.1 leaves them in place, and a
#: .bat or scheduled task that starts one of them still runs v3.0.0 (review of v3.1, T1).
_V300_SCRIPTS = ("compress_tiff_zip.py", "copy_exif_to_tiff.py", "generate_thumbnails.py",
                 "tiff_workflow_common.py")


def check_dependencies(cfg) -> List[Tuple[str, bool, str]]:
    """Probe external tools. Returns [(name, ok, detail), ...]. Read-only."""
    results = []
    magick_ver = _probe_version(["magick", "-version"]) if shutil.which("magick") else None
    results.append(("magick", magick_ver is not None, magick_ver or "not found on PATH"))
    exif_ver = _probe_version(["exiftool", "-ver"]) if shutil.which("exiftool") else None
    results.append(("exiftool", exif_ver is not None, exif_ver or "not found on PATH"))
    missing = [s for s in BACKEND_SCRIPTS + [BACKEND_SHARED, "__init__.py"]
               if not (PACKAGE_DIR / s).exists()]
    if not ENTRY.exists():            # the package alone: every backend run would fail
        missing.append(ENTRY.name)
    results.append(("backend scripts", not missing,
                    "all present" if not missing else "missing: " + ", ".join(missing)))
    old = [name for name in _V300_SCRIPTS if (INSTALL_DIR / name).is_file()]
    if old:
        results.append(("old v3.0.0 scripts", False,
                        f"{', '.join(old)} next to convert_tiff.py: a .bat or task that starts "
                        "one of them still runs v3.0.0, without the fixes of v3.1. Delete them "
                        "(v3.1 runs as convert_tiff.py compress|copy-exif|thumbnails)"))
    results.append(("rich", RICH_AVAILABLE,
                    "installed" if RICH_AVAILABLE else "plain-text UI (pip install rich)"))
    return results


def show_environment_panel(cfg) -> None:
    """Print the dependency status panel shown at startup (jxl_photo style)."""
    checks = check_dependencies(cfg)
    parts: List[object] = []
    for name, ok, _ in checks:
        if parts:
            parts.append(" | ")
        parts += [("[OK]", "green") if ok else ("[!!]", "red"), f" {name}"]
    _panel(parts, "TIFF Workflow Environment", "cyan")
    for name, ok, detail in checks:
        if not ok:
            _say(f"  {name}: {detail}", "yellow")


# --- Helpers ------------------------------------------------------

def find_folders_by_pattern(root: Path, patterns: List[str]) -> Dict[Path, int]:
    """
    Recursively find folders matching any of the patterns.
    Returns dict of {folder_path: tiff_count}
    """
    results = {}
    # audit round 16: OLD_PADDED (the padded-compress backup folder) was missing here --
    # AutoFind walked into it and reprocessed the backups. _TOOL_OUTPUT_PARTS had it.
    # audit round 17: one list only -- the ZIP/_EXPORT names are read from the backend's
    # own settings (a literal copy here let an edited --zip-subfolder-name be walked into).
    exclude_names = _TOOL_OUTPUT_PARTS
    for path in root.rglob("*/"):
        if not path.is_dir():
            continue  # Python < 3.11: rglob("*/") also yields files
        if path.name.startswith("."):
            continue
        # Every folder level below the root counts, as in copy_exif's AutoFind: a session
        # INSIDE OLD_TIFFs (S5pro 01\OLD_TIFFs\S5pro bak\) came back as a session to process
        # when only the folder's own name was checked (v3.1 phase 6, W-O1).
        if tw.path_excluded(str(path), str(root), exclude_names):
            continue
        for pat in patterns:
            if pat.lower() in path.name.lower():
                tiffs = [f for f in path.glob("*.tif") if f.stat().st_size > 0] + \
                        [f for f in path.glob("*.tiff") if f.stat().st_size > 0]
                if tiffs:
                    if ";" in str(path):
                        # audit round 28: the folder list reaches the backends ';'-joined,
                        # so '2019;S5pro' was split and ANOTHER folder ('2019') compressed,
                        # one the screen never showed. step_folder refuses ';' too.
                        _say(f"  SKIPPED (';' in the path cannot be passed to the backends): "
                             f"{path}", "yellow")
                    else:
                        results[path] = len(tiffs)
                break
    # ONE order, the one the screen shows: folder name, then the full path for two folders
    # of one name (v3.1 phase 6, W-O13: the first run sorted by name, a preset re-sorted by
    # path, and the --input-dir order of the two differed).
    return dict(sorted(results.items(), key=lambda x: (x[0].name.lower(), str(x[0]).lower())))


def truncate_path(p: Path, max_len: int = 50) -> str:
    """Truncate long paths for display. Result is always <= max_len."""
    s = str(p)
    if len(s) <= max_len:
        return s
    parts = s.split(os.sep)
    ellipsis = "..."
    if len(parts) > 3:
        candidate = f"{parts[0]}{os.sep}{ellipsis}{os.sep}{parts[-2]}{os.sep}{parts[-1]}"
        if len(candidate) <= max_len:
            return candidate
    # Fallback: keep the tail of the path within max_len
    keep = max_len - len(ellipsis)
    if keep <= 0:
        return ellipsis[:max_len]
    return ellipsis + s[-keep:]


#: The backends accept --workers from 1 to 64; anything outside that range is refused
#: when the command line is read and the backend never starts.
MAX_WORKERS = 64


def clamp_workers(value: int, default: Optional[int] = None) -> int:
    """Keep --workers inside the range the backends accept. A value that is no number gives
    `default`, or the config's default_workers (ToolConfig) -- never a second literal."""
    try:
        n = int(value)
    except (TypeError, ValueError):
        return ToolConfig.default_workers if default is None else default
    if n < 1:
        return 1
    if n > MAX_WORKERS:
        return MAX_WORKERS
    return n


#: Shipped defaults of the backend parameters the wizard offers or passes. Used ONLY
#: when the script cannot be read or the parameter is missing -- the source of truth is
#: the PARAMS table of the script itself (tests pin these to it).
_BACKEND_PARAM_FALLBACKS = {
    ("compress_tiff_zip.py", "safe_mode"): True,
    ("compress_tiff_zip.py", "skip_lzw_as_compressed"): False,
    ("compress_tiff_zip.py", "cap_workers"): 0,
    ("compress_tiff_zip.py", "duplicate_action"): "Numbered",
    ("compress_tiff_zip.py", "thumb_size"): 256,
    ("compress_tiff_zip.py", "thumb_quality"): "85",
    ("compress_tiff_zip.py", "thumb_format"): "jpg",
    ("compress_tiff_zip.py", "zip_suffix"): "_ZIP",
    ("compress_tiff_zip.py", "zip_subfolder_name"): "ZIP",
    ("compress_tiff_zip.py", "export_zip_subfolder"): "ZIP",
    ("compress_tiff_zip.py", "export_marker"): "_EXPORT",
    ("copy_exif_to_tiff.py", "safe_mode"): True,
    ("generate_thumbnails.py", "size"): 256,
    ("generate_thumbnails.py", "quality"): "85",
    ("generate_thumbnails.py", "format"): "jpg",
    ("generate_thumbnails.py", "page"): "0",
}


def _backend_param_defaults(script_name: str) -> Dict[str, object]:
    """name -> default of every parameter of the script's PARAMS table that takes a value
    (a switch has none). {} when the file cannot be read."""
    return {p.name: p.default for p in _backend_tables(script_name)[0]
            if p.kind != "switch" and p.default is not None}


def _backend_param_names(script_name: str) -> Tuple[str, ...]:
    """Every parameter name of the script's PARAMS table, in order -- the switches too.
    () when the file cannot be read."""
    return tuple(p.name for p in _backend_tables(script_name)[0])


def _backend_param_help(script_name: str) -> Dict[str, str]:
    """name -> the `help` text of the parameter in the PARAMS table (the one-line help the
    Script settings screen shows); {} when the file cannot be read."""
    return {p.name: p.help for p in _backend_tables(script_name)[0] if p.help}


def _backend_default(script_name: str, param: str):
    """The default of `param` as written in `script_name`'s PARAMS table; the
    shipped value from _BACKEND_PARAM_FALLBACKS only when it cannot be read or has
    another type than the fallback (a typo must not reach a command line). A value the
    settings overlay gives that backend (it passed its spec) wins over the PARAMS table, as
    it does when the script runs -- but only with the fallback's type."""
    fallback = _BACKEND_PARAM_FALLBACKS[(script_name, param)]
    if script_name in _OVERLAY_SECTIONS:
        over = _overlay_values(script_name).get(param)
        if over is not None and type(over) is type(fallback):
            return over
    val = _backend_param_defaults(script_name).get(param)
    if val is None or type(val) is not type(fallback):
        return fallback
    return val


def _tool_output_names() -> set:
    """Lower-cased folder names that hold this toolkit's own output (discovery skips
    them below the scan root). The ZIP/_EXPORT names come from compress_tiff_zip.py's
    own settings: a copy here let an edited --zip-subfolder-name be walked into."""
    names = {"old_tiffs", tw.PADDED_BACKUP_DIR.lower(), "logs", "converted_zip"}
    for p in ("zip_subfolder_name", "export_zip_subfolder", "export_marker"):
        names.add(str(_backend_default("compress_tiff_zip.py", p)).lower())
    return names


#: Folder names that hold this toolkit's own output. Discovery skips them, but only BELOW
#: the folder the user pointed at -- see _is_tool_output_path.
_TOOL_OUTPUT_PARTS = _tool_output_names()


def _refresh_tool_output_parts() -> None:
    """Recompute _TOOL_OUTPUT_PARTS (the Script settings menu calls it after a save: a changed
    zip_subfolder_name / export_marker / export_zip_subfolder must be skipped by discovery too)."""
    global _TOOL_OUTPUT_PARTS
    _TOOL_OUTPUT_PARTS = _tool_output_names()


def _is_tool_output_path(path: Path, root: Path) -> bool:
    """True when `path` sits inside one of this toolkit's own output folders BELOW `root`.

    Evaluated RELATIVE to the scan root, never against the absolute path. Matching the
    absolute path also matched every ancestor: a library under `D:\\Backup\\zip\\2019\\`
    reported "No TIFF files found" and exited 0, and pointing a workflow straight AT a
    folder named `ZIP` or `OLD_TIFFs` could never work. That is the same bug the
    backends fixed in audit round 14 (path_excluded); the diagnose workflow kept the
    absolute form, while the manifest generator already did it relative.

    A path that is not under the root at all falls back to the whole path -- in doubt, skip.
    """
    try:
        rel = path.relative_to(root)
    except ValueError:
        rel = path
    return any(part.lower() in _TOOL_OUTPUT_PARTS for part in rel.parts)


# Captured at import. The wizard's tests replace subprocess.run (the module is shared with
# tiff_workflow.common, whose run_captured the wizard's _run_captured calls).
_CompletedProcess = subprocess.CompletedProcess


def _run_captured(cmd, timeout, text=False, input=None):
    """subprocess.run with stdout/stderr captured through temp FILES.

    capture_output=True makes communicate() start two reader threads per call on
    Windows. Under memory exhaustion a thread can fail in its bootstrap
    (MemoryError) before it signals "started", and Thread.start() then waits
    forever -- before the timeout is even armed (jxl-photo, 2026-10-04: one
    worker hung 60 min). With files there is no thread: a failed spawn raises
    OSError, which the callers already handle. It is tw.run_captured (v3.1: one runner
    for the wizard and the backends); this adapter gives the wizard's callers a
    CompletedProcess. text=True decodes as UTF-8 (what magick and exiftool print), where
    subprocess's text mode used the console code page."""
    rc, o, e = tw.run_captured(cmd, timeout=timeout, input=input)
    if text:
        if isinstance(o, bytes):
            o = o.decode("utf-8", "replace").replace("\r\n", "\n")
        if isinstance(e, bytes):
            e = e.decode("utf-8", "replace").replace("\r\n", "\n")
    return _CompletedProcess(cmd, rc, o, e)


def _run_exiftool(args, timeout, text=False):
    """exiftool with its arguments in a UTF-8 argfile (`-charset filename=utf8`).

    On Windows exiftool reads its command line in the ANSI code page, so a path with
    characters outside it -- `G:\\2019\\190815_Film_伊豆沼_夏\\...` -- arrived mangled
    and could not be opened. Every write gate then failed closed: the padded conversion
    refused every file under a Japanese folder name (`subfile_restore_failed`). An
    argfile is read as UTF-8 and passes any name through; it is how _image_pixels has
    always called exiftool.

    The argfile goes on STDIN (`-@ -`), not as a temp file (audit round 27): its PATH on
    the command line is read in the ANSI code page too, and a %TEMP% outside it failed."""
    data = ("\n".join(["-charset", "filename=utf8"] + [str(a) for a in args]) + "\n").encode("utf-8")
    return _run_captured(["exiftool", "-@", "-"], timeout, text=text, input=data)


# Memory helpers copied from jxl-photo's jxl_recompressor.py (v2.9.0); keep in step.

def _available_commit_bytes():
    """Memory the system can still commit, in bytes, or None if unknown
    (tw.memory_readings)."""
    return tw.memory_readings()[1]


def _available_physical_bytes():
    """Physical RAM still available (free + standby cache), in bytes, or None if unknown
    (tw.memory_readings)."""
    return tw.memory_readings()[0]

_MEMORY_LIMITS = ("both", "commit", "physical")
# How the cap's log and warning name the budget it used.
_MEMORY_BUDGET_TEXT = {"commit": "the system can still commit (RAM + pagefile)",
                       "physical": "of physical RAM still available"}


def _available_memory_bytes():
    """(bytes, "commit"|"physical") the worker cap budgets from, per
    WORKER_MEMORY_LIMIT: the smaller of the two ("both"), or just one. A reading
    that fails is left out; (None, None) when nothing could be read. An unknown
    setting counts as "both", the stricter budget."""
    limit = WORKER_MEMORY_LIMIT if WORKER_MEMORY_LIMIT in _MEMORY_LIMITS else "both"
    readings = []
    if limit in ("both", "commit"):
        readings.append((_available_commit_bytes(), "commit"))
    if limit in ("both", "physical"):
        readings.append((_available_physical_bytes(), "physical"))
    readings = [r for r in readings if r[0] is not None]
    if not readings:
        return None, None
    return min(readings, key=lambda r: r[0])


# Peak private memory of one ImageMagick process, in bytes per pixel of the image's
# main page, measured on an 84 MP 16-bit scan (ImageMagick 7.1.2 Q16-HDRI; plan
# AI_tools/261010_Claude_plan_memory-subprocess.md), +~10% margin.


def _max_image_pixels(paths) -> int:
    """Largest IFD0 width*height among `paths` (see _image_pixels)."""
    return max(_image_pixels(paths).values(), default=0)


def _image_pixels(paths) -> Dict[str, int]:
    """{normcased absolute path: IFD0 width*height} for `paths`, read in batches of 400
    by exiftool (-j). A file exiftool does not report, or reports without a size,
    counts as tw.UNKNOWN_IMAGE_PIXELS -- an unknown size must never shrink the estimate."""
    paths = [str(p) for p in paths]
    sizes: Dict[str, int] = {}
    # On a hard disk each batch of 400 can take a minute: say what is happening and how
    # far it got, instead of a silent screen before the first result line.
    many = len(paths) > 400
    t0 = time.time()
    if many:
        _say(f"Reading the image size of {len(paths)} file(s) for the memory estimate...", "dim")
    for off in range(0, len(paths), 400):
        if many and off:
            _say(f"  sizes read: {off}/{len(paths)} ({time.time() - t0:.0f}s)", "dim")
        chunk = paths[off:off + 400]
        seen = {}
        try:
            # The argfile goes on stdin (`-@ -`), see _run_exiftool (audit round 27).
            data = ("\n".join(["-charset", "filename=utf8", "-j", "-n",
                               "-IFD0:ImageWidth", "-IFD0:ImageHeight"] + chunk) + "\n").encode("utf-8")
            r = _run_captured(["exiftool", "-@", "-"], _work_timeout(60), text=True, input=data)
            for entry in json.loads(r.stdout or "[]"):
                try:
                    px = int(entry.get("ImageWidth") or 0) * int(entry.get("ImageHeight") or 0)
                except (TypeError, ValueError):
                    px = 0
                seen[os.path.normcase(os.path.abspath(str(entry.get("SourceFile", ""))))] = px
        except (OSError, ValueError, subprocess.TimeoutExpired):
            pass
        for p in chunk:
            key = os.path.normcase(os.path.abspath(p))
            px = seen.get(key, 0)
            sizes[key] = px if px > 0 else tw.UNKNOWN_IMAGE_PIXELS
    return sizes


class _MemoryBudget:
    """Bytes of memory the running ImageMagick jobs may hold together. A job reserves
    its OWN estimate before it starts and waits while that would not fit, so small
    files run on every worker and only a huge one waits for room -- instead of
    sizing every worker for the largest file of the batch. A job larger than the
    whole budget runs alone (it waits for the others to finish, never forever)."""

    def __init__(self, total: int):
        self.total = max(1, int(total))
        self.used = 0
        self._cv = threading.Condition()

    def acquire(self, need: int) -> int:
        need = min(max(0, int(need)), self.total)
        with self._cv:
            while self.used and self.used + need > self.total:
                self._cv.wait()
            self.used += need
        return need

    def release(self, held: int) -> None:
        with self._cv:
            self.used -= held
            self._cv.notify_all()


def _memory_budget(paths, bytes_per_pixel: int, what: str):
    """(_MemoryBudget, {path: pixels}) for a pool over `paths`, or (None, {}) when the
    cap is off or the available memory cannot be read. Prints the budget and what the
    largest and the typical file need."""
    if WORKER_MEMORY_FRACTION <= 0 or not paths:
        return None, {}
    avail, budget = _available_memory_bytes()
    if avail is None:
        _say("Memory: could not read the available memory -- workers not capped", "dim")
        return None, {}
    sizes = _image_pixels(paths)
    total = avail * WORKER_MEMORY_FRACTION
    ordered = sorted(sizes.values())
    largest, typical = ordered[-1], ordered[len(ordered) // 2]
    _say(f"Memory: {total / 2**30:.1f} GB for {what} jobs ({avail / 2**30:.1f} GB "
         f"{_MEMORY_BUDGET_TEXT[budget]} x WORKER_MEMORY_FRACTION={WORKER_MEMORY_FRACTION}) "
         f"| typical file {typical / 1e6:.0f} MP ~{typical * bytes_per_pixel / 2**30:.1f} GB, "
         f"largest {largest / 1e6:.0f} MP ~{largest * bytes_per_pixel / 2**30:.1f} GB "
         f"-- a large file waits for room, the workers are not reduced", "dim")
    return _MemoryBudget(total), sizes


def _memory_capped_pool_workers(requested: int, paths, bytes_per_pixel: int,
                                what: str) -> int:
    """`requested` lowered so that many ImageMagick workers fit in memory; prints
    the estimate, and a warning when it lowered the count."""
    if WORKER_MEMORY_FRACTION <= 0 or requested <= 1 or not paths:
        return requested
    avail, budget = _available_memory_bytes()
    if avail is None:
        _say("Memory: could not read the available memory -- workers not capped", "dim")
        return requested
    pixels = _max_image_pixels(paths)
    per_job = pixels * bytes_per_pixel
    cap = max(1, int(avail * WORKER_MEMORY_FRACTION // per_job))
    workers = min(requested, cap)
    _say(f"Memory: ~{per_job / 2**30:.1f} GB per worker ({what}, "
         f"{pixels / 1e6:.0f} MP) | {avail / 2**30:.1f} GB available ({budget}) "
         f"| workers {workers}", "dim")
    if cap < requested:
        _say(f"Workers reduced from {requested} to {workers}: {requested} {what} "
             f"processes at ~{per_job / 2**30:.1f} GB each would not fit in the "
             f"{avail / 2**30:.1f} GB {_MEMORY_BUDGET_TEXT[budget]} "
             f"(WORKER_MEMORY_FRACTION={WORKER_MEMORY_FRACTION}).", "yellow")
    return workers


# Workers running at once in the current pool (set around each ThreadPoolExecutor):
# they share the disk, so each gets ~1/N of the throughput TIMEOUT_S_PER_MB assumes.
_TIMEOUT_LOAD = 1


def _work_timeout(base_s: float, *paths) -> float:
    """Size-scaled subprocess timeout (audit round 16; see TIMEOUT_S_PER_MB for the
    formula). Missing/unreadable paths contribute 0, so the floor is always `base_s`.
    """
    total = 0
    for p in paths:
        try:
            total += Path(p).stat().st_size
        except (OSError, TypeError, ValueError):
            continue
    return base_s + (total / (1024 * 1024)) * TIMEOUT_S_PER_MB * max(1, _TIMEOUT_LOAD)


@contextlib.contextmanager
def _timeout_load(workers: int):
    """While a pool of `workers` runs, every size-scaled timeout counts them (they share the
    disk). Not reentrant: it goes back to 1, not to what it was -- no pool runs inside
    another."""
    global _TIMEOUT_LOAD
    _TIMEOUT_LOAD = workers
    try:
        yield
    finally:
        _TIMEOUT_LOAD = 1


#: The stop of the pool a worker thread belongs to (_run_pool gives it to each of its threads).
_pool_local = threading.local()


def _stopping() -> bool:
    """In a worker thread: its pool was stopped (Ctrl+C). A worker that reads a file itself asks it
    between two blocks (tw.tiffraw.sample_scan's `stop`). False in any other thread."""
    stop = getattr(_pool_local, "stop", None)
    return stop is not None and stop.is_set()


def _run_pool(items: list, work, workers: int, on_done, error_result, verb: str,
              on_stop=None) -> None:
    """`work(item)` for every item on `workers` threads (Diagnose's check, the padded
    conversion, Delete OLD_TIFFs' comparison). Each result is handed to `on_done(n, result)` on THIS
    thread as soon as it is in (n counts from 1); a work that raised is replaced by
    `error_result(item, exc)`. A progress line every 25 items (none when `verb` is empty). On Ctrl+C the items not started yet are cancelled
    instead of all being run first, and _stopping tells the running ones. With `on_stop` the pool
    then waits for those, and hands it every result nobody was given (the padded conversion: an 8-bit
    file that will not land). A second Ctrl+C ends the wait."""
    total = len(items)
    t_start = time.time()
    stop = threading.Event()
    with _timeout_load(workers):
        executor = concurrent.futures.ThreadPoolExecutor(
            max_workers=workers, initializer=lambda: setattr(_pool_local, "stop", stop))
        futures: Dict[Any, Any] = {}
        given = set()
        try:
            futures = {executor.submit(work, item): item for item in items}
            pending, done = set(futures), 0
            nth = {future: n for n, future in enumerate(futures)}
            while pending:
                # a short timeout: on Windows a wait on a lock cannot be interrupted, and Ctrl+C
                # was seen when the next file ended, a minute later (audit round 56, m1)
                ready, pending = concurrent.futures.wait(
                    pending, timeout=0.2, return_when=concurrent.futures.FIRST_COMPLETED)
                for future in sorted(ready, key=nth.__getitem__):
                    done += 1
                    try:
                        result = future.result()
                    except Exception as e:
                        result = error_result(futures[future], e)
                    on_done(done, result)
                    given.add(future)
                    if verb and done % 25 == 0 and done < total:
                        spent = time.time() - t_start
                        _say(f"  {done}/{total} {verb} in {_fmt_duration(spent)} -- about "
                             f"{_fmt_duration(spent / done * (total - done))} left", "cyan")
        except BaseException:
            stop.set()
            executor.shutdown(wait=False, cancel_futures=True)
            running = {f for f in futures if f not in given and not f.cancelled()} if on_stop else set()
            while running:
                ended, running = concurrent.futures.wait(running, timeout=0.2)
                for future in ended:
                    if not future.cancelled() and future.exception() is None:
                        on_stop(future.result())
            raise
        else:
            executor.shutdown(wait=True)


_magick_alias_dir: Optional[Path] = None
# ONE lock for the one-time alias-dir creation. `with threading.Lock():` built a new lock
# per call, so the worker pools raced it and made several alias dirs.
_magick_alias_lock = threading.Lock()
# Per-thread {source: alias} of the file being worked on (see _scoped_magick_aliases).
_magick_alias_scope = threading.local()
# {alias: its source} of every alias alive: a read-only hard link shares its photo's attribute,
# which tw.remove_alias_file puts back on the photo when it had to clear it (audit round 49).
_magick_alias_sources: Dict[str, Optional[str]] = {}
# Every alias folder this wizard made, with the lock file it holds open in it while it lives:
# tw.sweep_alias_folders removes a folder only once that file can be deleted, i.e. once this
# wizard has ended.
_magick_alias_folders: List[Tuple[Path, Any]] = []
# {the root of a photo volume, lower case: the alias folder there; None = no hard link possible}
_magick_alias_volumes: Dict[str, Optional[Path]] = {}
# The volumes whose photos had to be COPIED to %TEMP%, said once each.
_magick_alias_copy_said: set = set()


#: The characters ImageMagick reads as a glob in an input spec that carries a '[n]' ('{a,b}' too:
#: `a{1,2}.tif[0]` read `a1.tif`, measured in audit round 52), and what an alias name has instead.
_GLOB_FREE = str.maketrans("[]{}", "()()")


def _release_alias(alias: Path) -> None:
    """Remove one alias (also a read-only one: round 45's m7) and forget it. A link that became
    the photo's last name while it was read (the photo deleted, or moved to another drive) stays,
    and the end of the wizard names its folder (audit round 52, B1)."""
    with _magick_alias_lock:
        source = _magick_alias_sources.pop(str(alias), None)
    if source is None or not tw.is_last_name(str(alias)):
        tw.remove_alias_file(str(alias), source)


def _remove_alias_folder() -> None:
    """At exit: every alias still alive (made outside a scope), the locks, the folders."""
    for alias in list(_magick_alias_sources):
        _release_alias(Path(alias))
    while _magick_alias_folders:
        _drop_alias_folder(*_magick_alias_folders.pop())


def _drop_alias_folder(folder: Path, lock) -> None:
    """The wizard's own files in it, then the folder; anything else stays and is named. (It was a
    shutil.rmtree: a photo somebody had put there meanwhile went too; audit round 52, B1.)"""
    try:
        lock.close()
    except OSError:
        pass
    for left in tw.clear_alias_folder(str(folder)).kept:
        _say(tw.alias_kept_note(left), "yellow")


def _new_alias_folder(parent, hidden: bool = False) -> Path:
    """A new alias folder in `parent`, removed at exit. The caller holds _magick_alias_lock."""
    folder, lock = tw.make_alias_folder(parent, hidden)
    if not _magick_alias_folders:
        atexit.register(_remove_alias_folder)
    _magick_alias_folders.append((Path(folder), lock))
    return Path(folder)


def _alias_folder_on_volume(root: str) -> Optional[Path]:
    """This wizard's alias folder in the root of a photo volume (audit round 52, F4): hidden, with
    a lock, swept like the one in %TEMP%. The root, because it is the one folder that is surely on
    that volume and is not a folder of photos. None when the volume cannot hold it or a hard link
    (tried once, on a file of the toolkit's own)."""
    key = root.lower()
    with _magick_alias_lock:
        if key in _magick_alias_volumes:
            return _magick_alias_volumes[key]
        for line in tw.alias_sweep_lines(root):        # what a killed wizard left there
            _say(line, "dim")
        folder = None
        try:
            folder = _new_alias_folder(root, hidden=True)
            probe, linked = (folder / name for name in tw.MAGICK_ALIAS_PROBES)
            probe.write_bytes(b"")
            os.link(probe, linked)
            os.remove(linked)
            os.remove(probe)
        except OSError:
            if folder is not None:
                _drop_alias_folder(*_magick_alias_folders.pop())
                folder = None
        _magick_alias_volumes[key] = folder
        return folder


def _link_alias(path: Path, name: str) -> Optional[Path]:
    """A hard link of `path` called `name`: in %TEMP% when that is the photo's volume, else in the
    alias folder of the photo's own volume. None when neither can be made."""
    temp = _magick_alias_dir
    if temp is not None and os.stat(path).st_dev == os.stat(temp).st_dev:
        try:
            os.link(path, temp / name)
            return temp / name
        except OSError:
            pass        # a network name of this disk: the same volume, but no link across names
    root = tw.volume_root(path)
    folder = _alias_folder_on_volume(root) if root else None
    if folder is None:
        return None
    try:
        os.link(path, folder / name)
        return folder / name
    except OSError:
        return None


def _say_alias_copy(path: Path) -> None:
    """Once per volume and run: its photos are copied to %TEMP% to be read."""
    root = tw.volume_root(path) or path.anchor
    with _magick_alias_lock:
        if root.lower() in _magick_alias_copy_said:
            return
        _magick_alias_copy_said.add(root.lower())
    _say(f"NOTE: no hard link can be made on {root}: each photo there with [ ] or {{ }} in its name is "
         f"copied to {tempfile.gettempdir()} for ImageMagick to read, and the copy is deleted "
         f"right after.", "yellow")


def _bracket_free_alias(path: Path) -> Optional[Path]:
    """Hard link (copy fallback) of `path` under a bracket-free name, on the photo's own volume.

    Exists because no '[' escape works on Windows ImageMagick (see _magick_spec).
    Returns None on any failure -- callers fail closed. Inside a _scoped_magick_aliases
    function one alias per source is made and deleted when it returns; outside one,
    aliases are wiped at exit.

    A hard link cannot cross volumes (a photo library on G:, %TEMP% on C:). Until audit round 52
    (F4) the link was tried in %TEMP% only, and the fallback is a FULL COPY of the TIFF: every
    photo read was written once to the SSD of %TEMP% (434 GB on 2026-10-17, when the copies also
    stayed until the run ended). Now the link is made on the photo's volume (_link_alias), and
    only a volume that cannot hold one (FAT, exFAT, some network shares) is copied, said once.
    The alias does not end in .tif: a folder search never takes it for a photo, and ImageMagick
    knows a TIFF by its first bytes.
    """
    global _magick_alias_dir
    try:
        if not path.is_file():
            return None
        scope = getattr(_magick_alias_scope, "items", None)
        key = os.path.normcase(os.path.abspath(path))
        if scope is not None and key in scope and scope[key].exists():
            return scope[key]
        with _magick_alias_lock:
            if _magick_alias_dir is None:
                _magick_alias_dir = _new_alias_folder(tempfile.gettempdir())
        name = f"{uuid.uuid4().hex}_{path.name.translate(_GLOB_FREE)[:100]}"
        alias = _link_alias(path, name + tw.MAGICK_ALIAS_LINK)
        linked = alias is not None
        if alias is None:
            _say_alias_copy(path)
            alias = _magick_alias_dir / (name + tw.MAGICK_ALIAS_COPY)
            # the bytes only: a copied read-only attribute made the copy undeletable (B-7)
            try:
                shutil.copyfile(path, alias)
            except OSError:
                tw.remove_alias_file(str(alias))
                raise
        with _magick_alias_lock:
            _magick_alias_sources[str(alias)] = str(path) if linked else None
        if scope is not None:
            scope[key] = alias
        return alias
    except Exception:
        return None


def _scoped_magick_aliases(fn):
    """Decorator for the per-file workers (diagnose check, padded conversion, OLD_TIFFs
    compare): the bracket-free aliases made while `fn` runs are shared by its magick
    calls and deleted when it returns, so a run holds at most one alias per worker.
    A nested call leaves the cleanup to the outermost one."""
    @functools.wraps(fn)
    def wrapper(*args, **kwargs):
        if getattr(_magick_alias_scope, "items", None) is not None:
            return fn(*args, **kwargs)
        _magick_alias_scope.items = {}
        try:
            return fn(*args, **kwargs)
        finally:
            items, _magick_alias_scope.items = _magick_alias_scope.items, None
            for alias in items.values():
                _release_alias(alias)
    return wrapper


def _magick_spec(path) -> str:
    """Escape '%' for the filename SPECS ImageMagick expands.

    Same rule as magick_path_spec in tiff_workflow/common.py. ImageMagick reads
    printf-style scene specifiers in a filename spec: `50%off.tif` addresses `500ff.tif`
    ('%o' consumed), `100%dpi.tif` addresses `1000pi.tif`. '%%' is the escape.

    WHERE THIS APPLIES, exactly:
      - EVERY output path.
      - An INPUT that carries a '[n]' page suffix -- appending the suffix turns the argument
        into a filename spec.
    And where it must NOT be used:
      - A PLAIN input path. There ImageMagick opens the name literally, so an escaped name is
        simply not found.

    The backends were fixed for this; the Python side was the copy left behind, so workflow
    [6] Delete OLD_TIFFs reported a permanent MISMATCH for any '%' file (it could never be
    purged) and workflow [7] Diagnose reported an ERROR line for each one.

    audit round 16 -- '[' and ']': appending a '[n]' selector ALSO exposes the path to
    glob parsing, and a glob match WINS over the literal file: with `foo[1].tif` and
    `foo1.tif` side by side, `identify "foo[1].tif[0]"` reads foo1.tif. No escape exists
    on Windows ImageMagick (verified live on 7.1.2-27: `\\[` and `[[]` are treated
    literally and simply fail to open, and a `tiff:` prefix still globs), so a file whose
    NAME has brackets is routed through a bracket-free hard-link alias -- the only form
    in which the literal file wins. The folders of a path are never a pattern: 2,213 reads below
    21 kinds of folder with [ ] or { }, alone and nested, their twins beside them, files that are
    gone among them, and none opened another file (audit round 55b, round 52's n1). Until
    3.4.0-dev21 such a folder was a reason too: an alias for nearly every photo of a library with
    `[FINAL]` folders. The long-path prefix does not help either: with a '[n]'
    it read the twin everywhere the plain path did (measured in audit round 52). If the
    alias cannot be made, the name of a file that does not exist
    is returned instead: magick cannot open it, so the caller's gate fails CLOSED rather
    than comparing the wrong file. The '[n]' selectors are appended by CALLERS after this
    returns and are never touched. OUTPUT specs never come here: an output does not exist
    yet, so no alias can be made and the escape made magick write elsewhere -- with a '[ ]'
    in the temp folder every Diagnose and padded file failed (v3.1 phase 6, W-O2). An output
    goes through tw.magick_path_spec ('%' only); magick writes a '[ ]' folder literally.
    """
    s = str(path)
    if tw.magick_input(s).is_pattern:
        alias = _bracket_free_alias(Path(path))
        s = (str(alias) if alias is not None
             else f"no_alias_{uuid.uuid4().hex}_{Path(path).name.translate(_GLOB_FREE)}")
    return s.replace("%", "%%")


def _magick_plain(path) -> List[str]:
    """The arguments for a WHOLE file magick reads by its plain name (no '[n]'): the backends' own
    (tw.magick_input). Raises tw.ToolError where magick cannot open that name -- too long, not
    readable, gone -- and would open another file that matches its [ ] or { } (audit round 53, its
    checker's B1: a page count was the twin's)."""
    return tw.magick_input(str(path)).arguments()


def _file_digest(path: Path) -> str:
    """SHA-256 of a file, streamed so large TIFF sidecars do not land in memory."""
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


class _NotReplaced(OSError):
    """_safe_move found at `dst` what it may not replace: a file that appeared there
    (tw.DESTINATION_APPEARED), or one that is not the file the caller checked (its `recheck`
    said no). Nothing moved."""


def _safe_move(src: Path, dst: Path, *, replace: bool, recheck=None) -> None:
    """Move a file onto `dst` the way the backends land a file (tw.move_file_into_place): on one
    volume ONE rename (killed at any moment, a whole file is at `dst`); from another volume a
    copy next to `dst`, size-checked, then that rename; `src` goes only after. Raises OSError
    when it cannot, with `src` and `dst` as they were. Never shutil.move: on a locked or
    read-only file it turned into a copy and a delete (v3.1 phase 6, W-O8).

    `replace` (a keyword with no default, as the backends' landings: audit round 50, round 44's
    m4): True only where the caller judged the file at `dst` and may replace it -- then pass
    `recheck` too, which is asked right before each rename and refuses when `dst` is no longer
    the file judged (round 44's open item e). False where the caller saw `dst` empty: a file
    that appeared there since stays (_NotReplaced).

    A destination that is a directory is an error, not something to delete -- the old
    shutil.rmtree(dst) would recursively erase a whole folder that merely shared the filename.
    """
    if dst.exists() and dst.is_dir():
        raise IsADirectoryError(f"refusing to replace directory with file: {dst}")
    error = tw.move_file_into_place(str(src), str(dst), tw.new_run_id(), replace=replace,
                                    recheck=recheck)
    if error == tw.DESTINATION_APPEARED or (recheck is not None and error == _CHANGED_SINCE_JUDGED):
        raise _NotReplaced(error)
    if error:
        raise OSError(f"{error}: {src} -> {dst}")


#: What _safe_move's `recheck` says when the file at the destination is not the one judged.
_CHANGED_SINCE_JUDGED = "it changed after it was compared - not replaced"

# --- AutoFind: Pattern Selection ----------------------------------

def step_pattern(cfg: "ConfigManager") -> Optional[List[str]]:
    """Choose AutoFind pattern (S5, S3, Both, Custom)."""
    _say("\nAuto-Find Pattern", "bold cyan")
    _say(["  [1] ", ("S5 Pro", "bold"), " folders -- matches 'S5pro' in folder name"])
    _say(["  [2] ", ("S3 Pro", "bold"), " folders -- matches 'S3pro' in folder name"])
    _say(["  [3] ", ("Both", "bold"), "          -- matches 'S5pro' and 'S3pro'"])
    _say(["  [4] ", ("Custom", "bold"), "         -- type any pattern"])
    choice = _ask("Choice", "1", style="", choices=["1", "2", "3", "4"])

    patterns_map = {
        "1": ["S5pro"],
        "2": ["S3pro"],
        "3": ["S5pro", "S3pro"],
    }
    if choice in patterns_map:
        return patterns_map[choice]
    if choice == "4":
        pat = _ask("Custom pattern (case-insensitive, partial match)", style="")
        if not pat:
            return None
        return [pat]
    return None


# --- AutoFind: Scan and Preview ------------------------------------

def step_autofind(cfg: "ConfigManager", patterns: List[str], root: Path) -> Optional[List[Path]]:
    """Scan folders matching pattern, let user confirm."""
    _say(["\n", ("Scanning for folders matching:", "cyan"), f" {', '.join(patterns)}"])

    found = find_folders_by_pattern(root, patterns)
    if not found:
        _say("No matching folders found.", "yellow")
        return None

    _table([{"name": "#", "justify": "right", "style": "dim", "width": 4},
            {"name": "Folder", "style": "green"},
            {"name": "TIFFs", "justify": "center", "style": "yellow", "width": 6},
            {"name": "Path", "style": "dim"}],
           [[str(i), folder.name, str(count), truncate_path(folder, 40)]
            for i, (folder, count) in enumerate(found.items(), 1)],
           panel={"border_style": "green"}, title=f"Found {len(found)} session(s)",
           header_style="bold cyan")

    total_tiffs = sum(found.values())
    if not _ask_yes_no(f"Proceed with all {len(found)} session(s) ({total_tiffs} TIFFs)?", True, "green"):
        return None

    # Verify folders still exist before returning
    existing = [p for p in found.keys() if p.exists()]
    if len(existing) != len(found):
        _say(f"Note: {len(found) - len(existing)} folder(s) were removed during selection.", "yellow")
    return existing


# --- Mode Selection (Free Compress 0-8) ---------------------------

MODE_NAMES = {
    0: "In-place (same folder, non-recursive)",
    1: "Subfolder (ZIP/ in each folder)",
    2: "Flat (all to one output folder)",
    3: "Recursive subfolders (each folder gets ZIP subfolder)",
    4: "Folder rename (TIFF -> ZIP in parent name)",
    5: "Sibling folder (ZIP at grandparent level)",
    6: "Export marker full (_EXPORT tree)",
    7: "Export marker subfolder (_EXPORT/TIFF tree)",
    8: "In-place recursive + delete source",
    9: "In-place recursive + OLD_TIFFs",
}

MODE_DESCS = {
    0: "Non-recursive. Each TIFF is replaced in place by its compressed copy. Originals moved to OLD_TIFFs/.",
    1: "Non-recursive. Each folder gets a 'ZIP' subfolder with compressed files.",
    2: "Recursive. All TIFFs merged into a single output folder.",
    3: "Recursive. Each subfolder gets its own 'ZIP' subfolder.",
    4: "Recursive. Compressed files go to a new folder next to the original one: foldername_TIFF -> foldername_ZIP.",
    5: "Recursive. ZIP folder created alongside the top-level source folder.",
    6: "Recursive. Only TIFFs inside folders named _EXPORT (Lightroom, Capture One, etc.).",
    7: "Recursive. Only TIFFs inside _EXPORT/TIFF subfolder structure.",
    8: "Recursive. Each TIFF is replaced in place by its compressed copy (checked first), with NO backup. A .tiff is deleted once its .tif is written. Asks before it runs.",
    9: "Recursive. Compressed TIFF in place. Originals moved to OLD_TIFFs/ subfolder.",
}


#: What mode 8 does, in its questions (audit round 53, F-7: they and the menu said three things).
_MODE_8_DOES = ("each TIFF is replaced in place by its compressed copy, with no backup, and each .tiff "
                "is deleted once its .tif is written.")


def step_mode(cfg: "ConfigManager") -> Optional[int]:
    """Select mode 0-9 for Free Compress."""
    _say("\nStep 2: Organization Mode (Free Compress)", "bold cyan")
    for m, name in MODE_NAMES.items():
        _say([f"[{m}] ", (name, "bold red" if m == 8 else "bold green")])
        _say(f"    {MODE_DESCS[m]}\n")
    choice = _ask("Select mode", str(cfg.config.last_mode or 0), style="",
                  choices=[str(m) for m in MODE_NAMES])

    try:
        mode = int(choice)
        if 0 <= mode <= 9:
            return mode
    except ValueError:
        pass
    return None


# --- Folder Selection ----------------------------------------------

def step_folder(cfg: "ConfigManager", prompt_text: str = "Input folder") -> Optional[Path]:
    """Choose input folder."""
    default = cfg.config.last_input_dir or str(Path.cwd())
    folder = _ask(prompt_text, default)
    # Strip surrounding quotes from pasted/dragged paths
    if len(folder) >= 2 and folder[0] == folder[-1] and folder[0] in ("'", '"'):
        folder = folder[1:-1]
    p = Path(folder)
    if not p.exists():
        _error(f"Folder not found: {folder}")
        return None
    if not p.is_dir():
        _error(f"Not a directory: {folder}")
        return None
    # ';' breaks the multi-folder contract (paths are joined/split on ';')
    if ";" in str(p):
        _error(f"Folder path contains ';' which is not supported: {p}")
        return None
    cfg.config.last_input_dir = os.path.abspath(str(p))
    # audit round 28: ABSOLUTE, never the text as typed. A relative answer ("photos") went
    # into the preset journal as --input-dir photos, and --run-preset from another folder --
    # the Task Scheduler starts in System32 -- compressed a different folder. abspath, not
    # resolve(): a mapped or SUBST drive stays the letter the user typed.
    return Path(os.path.abspath(p))


# --- Basic Parameters ---------------------------------------------

def _supports_cap_workers(workflow: Dict) -> bool:
    """True only for workflows whose backend is compress_tiff_zip.py.

    The Copy EXIF backend has no --cap-workers parameter (it takes --workers directly),
    so asking the question there produced an answer nothing could act on. --exclude-folders
    is the opposite call: it now exists on all three backends and is emitted for all of them.
    """
    return workflow.get("origin") in ("free_compress", "compress", "both")


def _read_workers(text: str, cfg: "ConfigManager") -> int:
    """The Workers answer, the same on both screens (v3.1 phase 6, T4): Enter or a text that is
    no number = the value shown ([last used or the config's default]); a number is kept inside
    the range the backends accept, and a clamp is said."""
    shown = cfg.config.last_workers or cfg.config.default_workers
    try:
        raw = int(text) if text.strip() else shown
    except ValueError:
        _say(f"Not a number: {text!r} -- using {shown}.", "yellow")
        raw = shown
    workers = clamp_workers(raw, cfg.config.default_workers)
    if workers != raw:
        _say(f"Workers clamped to {workers} (backend accepts 1-{MAX_WORKERS}).", "yellow")
    return workers


def _staging_default(cfg: "ConfigManager") -> str:
    """The staging folder Enter keeps: the last one used, else the config's staging_dir."""
    return _absolute_folder(cfg.config.last_staging or cfg.config.staging_dir or "")


def _absolute_folder(text: str) -> str:
    """A folder answer as it is kept and shown: without the quotes of a pasted path, and ABSOLUTE
    (audit round 52, F-2): as typed, a relative one went into the preset, and --run-preset from
    the Task Scheduler wrote below System32. "" stays "". The Thumbnails output folder is not an
    answer of this kind: relative, it is a folder next to each TIFF."""
    text = text.strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
        text = text[1:-1]
    return os.path.abspath(text) if text.strip() else ""


def _folder_names_problem(key: str, text: str) -> str:
    """Why the backend would refuse this "Exclude folders" / "Only folders named" answer, in its
    own words (the first line); "" when it is fine (audit round 52, F-5)."""
    try:
        tw.parse_folder_names(text, "Exclude folders" if key == "exclude_folders"
                              else "Only folders named", "")
    except tw.UsageError as e:
        return str(e).splitlines()[0]
    return ""


def _remembered_names(cfg: "ConfigManager", key: str) -> str:
    """The folder names of the last run, offered again. One the backend would refuse (remembered
    by an earlier version) is said and forgotten: it ended the wizard, or every run with exit 2."""
    attr = "last_" + key
    text = getattr(cfg.config, attr) or ""
    problem = _folder_names_problem(key, text)
    if problem:
        _say(f"{problem} -- remembered from an earlier run, dropped.", "yellow")
        setattr(cfg.config, attr, None)
        return ""
    return text


def _ask_folder_names(cfg: "ConfigManager", key: str, question: str, none: str) -> str:
    """The folder names of one option, asked again until the backend would take them; kept for
    the next run."""
    while True:
        text = _review_names(_ask([(question, "cyan"),
                                   f" (';'-separated folder names, '-' = {none})"],
                                  _remembered_names(cfg, key) or "-", style=""))
        problem = _folder_names_problem(key, text)
        if not problem:
            setattr(cfg.config, "last_" + key, text or None)
            return text
        _error(problem)


def _read_staging(text: str, cfg: "ConfigManager") -> str:
    """The Staging answer, the same on both screens (T4): Enter keeps the shown folder, '-'
    (or none) turns staging off. The Rich screen had no way to turn a remembered one off; the
    plain screen forgot it on Enter."""
    t = text.strip()
    if t.lower() in ("-", "none"):
        return ""
    return _absolute_folder(t) or _staging_default(cfg)


def step_basic_params(cfg: "ConfigManager", workflow: Dict) -> bool:
    """Workers, Dry-run, Staging -- then the per-run Advanced options screen, here so that no
    workflow can ask the first without the second."""
    # The backend this run will actually launch: each one's PARAMS defaults are the
    # source of the prompt defaults below (audit round 17).
    _ref = "compress_tiff_zip.py" if _supports_cap_workers(workflow) else "copy_exif_to_tiff.py"
    safe_default = _backend_default(_ref, "safe_mode")
    skip_default = (_backend_default("compress_tiff_zip.py", "skip_lzw_as_compressed")
                    if _ref == "compress_tiff_zip.py" else False)
    cap_default = _backend_default("compress_tiff_zip.py", "cap_workers")
    workflow["workers"] = _read_workers(
        _ask("Workers", str(cfg.config.last_workers or cfg.config.default_workers)), cfg)
    workflow["staging"] = _read_staging(
        _ask("Staging folder (SSD for faster I/O; '-' = none)", _staging_default(cfg) or "-"), cfg)
    cfg.config.last_staging = workflow["staging"]

    workflow["dry_run"] = _ask_yes_no("Dry-run mode?", False)

    # Safe mode and Skip LZW
    workflow["safe_mode"] = _ask_yes_no([("Safe mode?", "cyan"), " (skip TIFFs with a second full-size page)"], safe_default)
    workflow["skip_lzw"] = _ask_yes_no([("Skip LZW as already compressed?", "cyan"),
                                        " (LZW files will be ignored)"], skip_default)
    # compress only (v3.2): rewrite the ZIP files saved without a predictor -- Capture One's
    # exports -- when that makes them smaller. --recompress-zip is a switch: off by type, so
    # the default is No and only a yes is passed.
    if _supports_cap_workers(workflow):
        workflow["recompress_zip"] = _ask_yes_no(
            [("Recompress ZIP TIFFs saved without a predictor?", "cyan"),
             " (Capture One exports: about 10% smaller; a file that would not shrink "
             "stays as it is)"], False)

    # --cap-workers only exists on compress_tiff_zip.py; asking it for a Copy EXIF
    # workflow produced an answer that was silently dropped by the command builder.
    if _supports_cap_workers(workflow):
        cap_str = _ask([("Cap workers?", "cyan"), " (0 = no cap)"], str(cap_default), style="")
        try:
            workflow["cap_workers"] = max(0, min(int(cap_str), MAX_WORKERS))
        except ValueError:
            _say(f"Invalid cap '{cap_str}', using {cap_default}", "yellow")
            workflow["cap_workers"] = cap_default

    workflow["exclude_folders"] = _ask_folder_names(cfg, "exclude_folders", "Exclude folders?", "none")

    # compress only (v3.2): the opposite filter, e.g. TIFF16 -- only the TIFFs inside a folder
    # of one of those names. Offered again like the exclusion; '-' = every folder.
    if _supports_cap_workers(workflow):
        workflow["include_folders"] = _ask_folder_names(cfg, "include_folders",
                                                        "Only folders named?", "all")

    # The backends work on several files at once; --force-sequential turns that off.
    if _ask_yes_no("Force sequential? (override parallelism)", False, "yellow"):
        workflow["force_sequential"] = True

    step_advanced_options(cfg, workflow)
    return True


# --- Advanced options (per run) -------------------------------------

def _advanced_backends(workflow: Dict) -> List[str]:
    """The REGISTRY backends this run will launch (the Advanced screen lists their
    level-"advanced" options): compress for every compress origin, copy_exif for Copy EXIF
    and the combined workflow."""
    backends: List[str] = []
    if _supports_cap_workers(workflow):
        backends.append("compress")
    if workflow.get("origin") in ("copy_exif", "both"):
        backends.append("copy_exif")
    return backends


def _backend_script(cfg: Optional["ConfigManager"], backend: str) -> str:
    return "compress_tiff_zip.py" if backend == "compress" else "copy_exif_to_tiff.py"


def _advanced_current(cfg: "ConfigManager", workflow: Dict, backend: str, opt: "Opt"):
    """(value, where) an Advanced option has right now: what this run edited, else what the
    settings file gives the backend, else the script's own default."""
    mine = _advanced_value(workflow, backend, opt.param)
    if mine is not None:
        return mine, "this run"
    script = _backend_script(cfg, backend)
    over = _overlay_values(script).get(opt.param)
    if over is not None:
        return over, "settings file"
    return _backend_param_defaults(script).get(opt.param), "script"


def _advanced_shown(value, opt: "Opt") -> str:
    if opt.value_spec == "bool":
        return "on" if value else "off"
    if value is None or value == "":
        return "(auto)" if opt.value_spec == "path?" else "-"
    return str(value)


def step_advanced_options(cfg: "ConfigManager", workflow: Dict) -> bool:
    """Per-run Advanced options: the backend parameters no other step asks (timeouts, memory
    share, ...). Default No -- then nothing is stored and the run is exactly what it was. Only
    an option the user EDITS is stored, in workflow["advanced"][backend][param], and it is then
    passed explicitly even when it equals the default (AGENTS.md, round 17); an option that
    was not edited is not passed. Each value is checked with the overlay's spec grammar."""
    backends = _advanced_backends(workflow)
    rows = [(b, o) for b in backends for o in REGISTRY[b] if o.level == "advanced"]
    if not rows:
        return True
    wanted = _ask_yes_no([("Advanced options?", "cyan"), " (timeouts, memory share, ...)"], False)
    if not wanted:
        return True
    return _advanced_screen(cfg, workflow)


def _advanced_screen(cfg: "ConfigManager", workflow: Dict) -> bool:
    """The Advanced options' own screen (step_advanced_options after its yes; the review
    screen's `a` key): a number, a value; 0 = done."""
    backends = _advanced_backends(workflow)
    rows = [(b, o) for b in backends for o in REGISTRY[b] if o.level == "advanced"]
    while True:
        _say("Advanced options (only the ones you change are passed to the script):")
        for n, (backend, opt) in enumerate(rows, 1):
            value, where = _advanced_current(cfg, workflow, backend, opt)
            _say(f"  {n}. [{backend}] {opt.label} ({tw.cli_name(opt.param)}) = "
                     f"{_advanced_shown(value, opt)}  ({where})")
            _say(f"       {opt.help}")
        pick = _ask("Number to change (0 = done)", "0")
        if pick in ("", "0"):
            return True
        if not pick.isdigit() or not 1 <= int(pick) <= len(rows):
            _say(f"No option {pick!r}.")
            continue
        backend, opt = rows[int(pick) - 1]
        expected = _overlay_value(opt.value_spec, object())[1]
        text = _ask(f"New value for {tw.cli_name(opt.param)} ({expected}; '-' = leave it to "
                        f"the script; empty = no change)", "")
        if text == "":
            continue
        adv = workflow.get("advanced")
        if text == "-":
            if isinstance(adv, dict) and isinstance(adv.get(backend), dict):
                adv[backend].pop(opt.param, None)
                if not adv[backend]:
                    adv.pop(backend)
                if not adv:
                    workflow.pop("advanced")
            continue
        try:
            parsed = _parse_setting_text(opt.value_spec, text)
        except ValueError as e:
            _say(f"Not changed: {e}.")
            continue
        ok, checked = _setting_checked(_backend_script(cfg, backend), opt.param,
                                       opt.value_spec, parsed)
        if not ok:
            _say(f"Not changed: {tw.cli_name(opt.param)} must be {checked}.")
            continue
        if not isinstance(adv, dict):
            adv = workflow["advanced"] = {}
        if not isinstance(adv.get(backend), dict):
            adv[backend] = {}
        adv[backend][opt.param] = checked


# --- Summary Panel ------------------------------------------------

def _advanced_summary_rows(workflow: Dict) -> List[list]:
    """The Summary's rows for the Advanced options this run edited, in REGISTRY order:
    [["Advanced:", "[compress] --magick-timeout = 180"], ["", ...]] -- [] when none was
    edited. A value _emit_opt would DROP (it fails its spec: a preset edited by hand) is shown
    as "(ignored: not valid)": the Summary never promises what the command line will not carry
    (audit round 34: the edited options were not shown at all)."""
    texts: List[str] = []
    for backend in _advanced_backends(workflow):
        for opt in REGISTRY[backend]:
            if opt.level != "advanced":
                continue
            v = _advanced_value(workflow, backend, opt.param)
            if v is None:
                continue
            if v == "" and opt.value_spec == "path?":
                shown = _advanced_shown(v, opt)
            elif opt.value_spec and not _advanced_checked(backend, opt, v)[0]:
                shown = f"{v!r} (ignored: not valid)"
            else:
                shown = _advanced_shown(_advanced_checked(backend, opt, v)[1] if opt.value_spec
                                        else v, opt)
            texts.append(f"[{backend}] {tw.cli_name(opt.param)} = {shown}")
    return [["Advanced:" if i == 0 else "", t] for i, t in enumerate(texts)]


# --- Command Builders ----------------------------------------------

#: backend script -> its subcommand
_SUBCOMMAND_OF = {name: sub for sub, name in SUBCOMMANDS.items()}


def _backend_command(script_name: str, args: List[str]) -> List[str]:
    """The command line that runs a backend of this installation: this Python, the entry
    point convert_tiff.py, the backend's subcommand, its arguments (v3.1 phase 9: the
    backends live in the package). In the Windows program `sys.executable` is
    tiff-workflow.exe, whose launcher runs convert_tiff.py the same way."""
    return [sys.executable, str(ENTRY), _SUBCOMMAND_OF[script_name]] + [str(a) for a in args]


def _command_backend(cmd) -> Optional[str]:
    """The subcommand a command line of _backend_command runs; None for any other."""
    cmd = [str(a) for a in cmd]
    if len(cmd) > 2 and Path(cmd[1]).name.lower() == ENTRY.name.lower() and cmd[2] in SUBCOMMANDS:
        return cmd[2]
    return None


def _journal_line(cmd: List[str]) -> List[str]:
    """A backend command line as a journal keeps it: [subcommand, *args] (v3.1, T8).
    Neither the Python nor the folder is kept: a repeat runs the backend next to the wizard
    that repeats it (round 24: a preset saved from another copy ran that copy's backend).
    Anything but a command line of _backend_command is a programming error."""
    sub = _command_backend(cmd)
    if sub is None:
        raise ValueError(f"not a backend command line: {cmd!r}")
    return [sub] + [str(a) for a in cmd[3:]]


@dataclass
class JournalStep:
    """One saved step, as the backend will read it."""
    script: str                 # the backend's file name, next to this wizard
    args: List[str]
    values: Dict[str, object]   # what the backend binds `args` to (tw.parse_args)


def _journal_step(line) -> Optional[JournalStep]:
    """The step a journal line [subcommand, *args] runs; None when it is not one this
    version runs -- never a guess, and the caller refuses the whole journal:
    - another shape: what v3.0.0 saved ([<python>, <folder>/<backend>.py, -Name value]) and
      the PowerShell edition before it (pwsh -File <script>.ps1, powershell -Command);
    - an argument the backend would refuse, read by the backend's own table and reader;
    - a backend whose table cannot be read."""
    if not isinstance(line, list) or not line or line[0] not in SUBCOMMANDS:
        return None
    script = SUBCOMMANDS[line[0]]
    args = [str(a) for a in line[1:]]
    params = _backend_tables(script)[0]
    if not params:
        return None
    try:
        values, _given = tw.parse_args(args, params)
    except tw.UsageError:
        return None
    return JournalStep(script, args, values)


def _step_replaces_sources(step: JournalStep) -> bool:
    """True when a saved step deletes or replaces its source files: --delete-source, or
    compress mode 8 (which puts the ZIP over each .tif it read -- the manifest has always
    counted a mode-8 row as deleting). Read from what the backend binds (audit round 28:
    the refusal once looked for one exact spelling, and an edited preset got past it)."""
    return bool(step.values.get("delete_source")) or step.values.get("mode") == 8


def _option_at(args: List[str], param: str) -> Optional[Tuple[int, int, str]]:
    """Where the option `param` is in `args`, as (index, words, value): `--input-dir X` is
    two words, `--input-dir=X` one. The last one, which is the one a backend binds; None
    when there is none."""
    name = tw.cli_name(param)
    found = None
    for i, a in enumerate(args):
        if a == name and i + 1 < len(args):
            found = (i, 2, args[i + 1])
        elif a.startswith(name + "="):
            found = (i, 1, a[len(name) + 1:])
    return found


# --- Option Registry -----------------------------------------------
#
# Every parameter of every backend is described once, here; ONE generic builder
# (_emit_opt / _emit_all) turns a workflow dict into the argv. The tuple ORDER is the order the
# old hand-written builders emitted, so a command line is byte-identical for the same workflow
# (tests/test_wizard_registry.py, the golden file). A parameter that is not in REGISTRY must be
# in NOT_OFFERED with the reason -- the coverage test fails on a new backend parameter nobody
# decided about.

@dataclass(frozen=True)
class Opt:
    param: str           # the backend parameter, without the dash
    key: str             # slot in the workflow dict; "advanced.<param>" for the Advanced screen's
    kind: str            # how _emit_opt turns the value into argv (see _emit_opt)
    group: str           # "run", "files", "safety", "thumbnail", "performance"
    level: str           # "asked" (a wizard step asks it), "advanced" (the Advanced screen),
                         # "overlay" (settings file only), "internal" (set by the workflow)
    label: str
    help: str
    value_spec: str = ""  # advanced only: the overlay spec syntax (_overlay_value)
    when: Optional[Callable[[Dict], bool]] = None
    danger: bool = False  # a setting that deletes or overwrites: never from the overlay


def _thumb_on(workflow: Dict) -> bool:
    return bool(workflow.get("generate_thumbnail"))


def _thumbs_create(workflow: Dict) -> bool:
    """Thumbnails task: creating (the size, quality, format, page and workers are passed), not
    removing."""
    return not workflow.get("remove")


def _thumbs_recursive(workflow: Dict) -> bool:
    return bool(workflow.get("recursive"))


def _advanced_value(workflow: Dict, backend: str, param: str):
    """The Advanced screen's value for `param`, or None. A malformed `advanced` entry (a
    hand-edited preset) is None, never an error."""
    adv = workflow.get("advanced")
    per_backend = adv.get(backend) if isinstance(adv, dict) else None
    return per_backend.get(param) if isinstance(per_backend, dict) else None


def _emit_opt(opt: Opt, workflow: Dict, folders: Optional[List[Path]] = None,
              backend: str = "") -> List[str]:
    """The argv words `opt` contributes for `workflow`, [] when it contributes none.

    kind: input (--input-dir from `folders`: none / one / ';'-joined) | value (when truthy) |
    notnone | int_notnone | workers (clamped to the backend's range, when truthy) | flag
    (--x, when truthy) | true_flag (when == True) | bool (--x / --no-x, when the value is a
    bool: passed even when it equals the default, audit round 17) | true_bool (--x, when
    truthy) | none (overlay-only or internal: nothing).

    An "advanced.<param>" value lives in workflow["advanced"][backend]; it is checked against
    its value_spec again here and DROPPED when it does not pass (a preset edited by hand must
    not put garbage on a command line: the script's own value then applies)."""
    if opt.when is not None and not opt.when(workflow):
        return []
    p = opt.param
    kind = opt.kind
    if kind == "none":
        return []
    if kind == "input":
        if folders and len(folders) == 1:
            return tw.cli_value(p, folders[0])
        if folders and len(folders) > 1:
            # Pass as semicolon-separated list, the script handles each
            return tw.cli_value(p, ";".join(str(f) for f in folders))
        return []
    if opt.key.startswith("advanced."):
        v = _advanced_value(workflow, backend, opt.key[len("advanced."):])
        # audit round 28: an EDITED path? option left empty (stored as "") means "auto-detect
        # for this run" -- the screen says so -- and must reach the backend as --x "" (bound,
        # so it also beats the settings file). It was dropped (a falsy "value", and "" fails
        # the spec check below), and the backend used the settings file's profile instead.
        if v == "" and opt.value_spec == "path?" and kind == "value":
            return tw.cli_value(p, "")
        if v is not None and opt.value_spec:
            ok, v = _advanced_checked(backend, opt, v)
            if not ok:
                return []
    else:
        v = workflow.get(opt.key)
    if kind == "value":
        return tw.cli_value(p, v) if v else []
    if kind == "notnone":
        return tw.cli_value(p, v) if v is not None else []
    if kind == "int_notnone":
        return tw.cli_value(p, int(v)) if v is not None else []
    if kind == "workers":
        return tw.cli_value(p, clamp_workers(v)) if v else []
    if kind == "flag":
        return [tw.cli_switch(p, True)] if v else []
    if kind == "true_flag":
        return [tw.cli_switch(p, True)] if v == True else []  # noqa: E712 -- 1 == True is the old behaviour
    if kind == "bool":
        return [tw.cli_switch(p, v)] if isinstance(v, bool) else []
    if kind == "true_bool":
        return [tw.cli_switch(p, True)] if v else []
    raise ValueError(f"unknown option kind {kind!r} for {tw.cli_name(opt.param)}")


def _advanced_checked(backend: str, opt: Opt, value):
    """An Advanced value checked as the backend checks it (_setting_checked)."""
    return _setting_checked(_backend_script(None, backend), opt.param, opt.value_spec, value)


def _emit_all(backend: str, workflow: Dict, folders: Optional[List[Path]] = None) -> List[str]:
    """The whole argv tail of `backend` ("compress" or "copy_exif"), in REGISTRY order."""
    argv: List[str] = []
    for opt in REGISTRY[backend]:
        argv += _emit_opt(opt, workflow, folders, backend)
    return argv


_ADV_MAGICK = Opt("magick_timeout", "advanced.magick_timeout", "notnone", "performance", "advanced",
                  "ImageMagick timeout (seconds)",
                  "How long one magick call may run before it is killed. Raise it for very "
                  "large scans on a slow disk.", value_spec="int:1:")
_ADV_ZIP_LEVEL = Opt("zip_level", "advanced.zip_level", "notnone", "performance", "advanced",
                     "ZIP level (1-9)",
                     "Deflate level of the written TIFF: lower writes faster and a little larger; "
                     "the pixels are the same. 7 = ImageMagick's own.", value_spec="int:1:9")
_ADV_MEMORY = Opt("worker_memory_fraction", "advanced.worker_memory_fraction", "notnone",
                  "performance", "advanced", "Memory share for the workers (0-2)",
                  "Caps the parallel workers so their ImageMagick processes fit in this share "
                  "of the free memory; 0 = no cap; above 1 trusts the estimate.", value_spec="float:0:2")

REGISTRY: Dict[str, Tuple[Opt, ...]] = {
    "compress": (
        Opt("mode", "mode", "notnone", "run", "internal", "Mode", "The compress mode 0-9."),
        Opt("input_dir", "folders", "input", "run", "asked", "Input folder(s)",
            "Where the TIFFs are; several folders are passed ';'-joined."),
        # Mode 2 (flat) writes into the input root when --output-dir is missing, which mixes
        # the flattened copies with the sources and overwrites root-level TIFFs in place.
        Opt("output_dir", "output_dir", "value", "files", "asked", "Output folder",
            "Where mode 2 (flat) and the export modes write."),
        Opt("duplicate_action", "duplicate_action", "value", "files", "asked", "Duplicate action",
            "What to do when the output file already exists: Skip, Numbered or Overwrite."),
        Opt("staging_dir", "staging", "value", "performance", "asked", "Staging folder",
            "A fast (SSD) folder the work is done in before the result lands."),
        Opt("workers", "workers", "workers", "performance", "asked", "Workers",
            "Parallel workers (1-64)."),
        Opt("cap_workers", "cap_workers", "int_notnone", "performance", "asked", "Cap workers",
            "Clamp the parallel workers to this value; 0 = no cap."),
        Opt("exclude_folders", "exclude_folders", "value", "files", "asked", "Exclude folders",
            "';'-separated folder NAMES to skip during discovery."),
        # passed like --exclude-folders: only when a name was given
        Opt("include_folders", "include_folders", "value", "files", "asked", "Only folders",
            "';'-separated folder NAMES: only the TIFFs inside a folder of one of them."),
        Opt("dry_run", "dry_run", "flag", "run", "asked", "Dry-run", "Plan and report; change nothing."),
        # Passed explicitly whenever the wizard decided it -- even when it equals the
        # default: omitting it let a backend whose own default was edited run with a
        # different value than the summary showed (audit round 17, the jxl-photo #467 class).
        Opt("safe_mode", "safe_mode", "bool", "safety", "asked", "Safe mode",
            "Skip TIFFs with a second full-size page (a smaller preview page stays in and is kept).", danger=True),
        Opt("skip_lzw_as_compressed", "skip_lzw", "bool", "files", "asked", "Skip LZW",
            "Treat LZW files as already compressed and ignore them."),
        Opt("recompress_zip", "recompress_zip", "flag", "files", "asked", "Recompress ZIP",
            "Rewrite TIFFs already ZIP-compressed without a predictor (Capture One exports) "
            "when that makes them smaller."),
        Opt("overwrite", "overwrite", "flag", "safety", "internal", "Overwrite",
            "Replace an existing output.", danger=True),
        Opt("delete_source", "delete_source", "flag", "safety", "asked", "Delete source",
            "Mode 8: delete the source after the output is verified.", danger=True),
        Opt("force_parallel", "force_parallel", "true_flag", "performance", "internal",
            "Force parallel", "Kept for presets saved by v2.x; parallel is the default."),
        Opt("force_sequential", "force_sequential", "true_flag", "performance", "asked",
            "Force sequential", "One file at a time."),
        Opt("generate_thumbnail", "generate_thumbnail", "flag", "thumbnail", "asked",
            "Generate thumbnail", "Embed an sRGB thumbnail page in the TIFF."),
        Opt("thumb_size", "thumb_size", "value", "thumbnail", "asked", "Thumbnail size",
            "Pixels.", when=_thumb_on),
        Opt("thumb_quality", "thumb_quality", "value", "thumbnail", "asked", "Thumbnail quality",
            "JPEG quality 1-100.", when=_thumb_on),
        Opt("thumb_format", "thumb_format", "value", "thumbnail", "asked", "Thumbnail format",
            "jpg, png, ...", when=_thumb_on),
        Opt("thumb_page", "thumb_page", "value", "thumbnail", "internal", "Thumbnail page",
            "Page position of the embedded thumbnail (>= 1).", when=_thumb_on),
        Opt("skip_compressed_with_thumb", "skip_compressed_with_thumb", "flag", "thumbnail",
            "asked", "Skip compressed with thumbnail",
            "Skip TIFFs that are already compressed AND have a thumbnail.", when=_thumb_on),
        # Advanced screen (per run, passed explicitly when edited):
        _ADV_MAGICK,
        Opt("srgb_profile", "advanced.srgb_profile", "value", "thumbnail", "advanced",
            "sRGB ICC profile", "ICC file used to convert wide-gamut sources; empty = "
            "auto-detect.", value_spec="path?"),
        _ADV_MEMORY,
        Opt("recompress_min_saving", "advanced.recompress_min_saving", "notnone", "files",
            "advanced", "Recompress: minimum saving (%)",
            "--recompress-zip keeps a rewritten file only when it is at least this many "
            "percent smaller.", value_spec="float:0:50"),
        Opt("zip_predictor", "advanced.zip_predictor", "notnone", "files", "advanced",
            "ZIP predictor (on / auto)",
            "on = always the predictor; auto = a sample of each file decides with or without "
            "it, whichever is smaller (the file is still written once).",
            value_spec="choice:on|auto"),
        _ADV_ZIP_LEVEL,
        # Settings file only (decision 6: the discovery must know the folder names, so they
        # are not per-run):
        Opt("zip_suffix", "", "none", "files", "overlay", "ZIP suffix", "Mode 4 folder suffix."),
        Opt("zip_subfolder_name", "", "none", "files", "overlay", "ZIP subfolder name",
            "Modes 1/3 subfolder name."),
        Opt("export_marker", "", "none", "files", "overlay", "Export marker",
            "Modes 6/7 export folder marker."),
        Opt("export_zip_subfolder", "", "none", "files", "overlay", "Export ZIP subfolder",
            "Mode 6 subfolder inside the export folder."),
        Opt("export_tiff_subfolder", "", "none", "files", "overlay", "Export TIFF subfolder",
            "Mode 7 TIFF subfolder inside the export folder."),
    ),
    "copy_exif": (
        Opt("input_dir", "folders", "input", "run", "asked", "Input folder(s)",
            "The Fuji session folders (';'-joined)."),
        Opt("workers", "workers", "workers", "performance", "asked", "Workers",
            "Parallel workers (1-64)."),
        Opt("staging_dir", "staging", "value", "performance", "asked", "Staging folder",
            "A fast (SSD) folder the work is done in before the result lands."),
        Opt("output_dir", "output_dir", "value", "files", "asked", "Output folder",
            "Where the result is written."),
        Opt("dry_run", "dry_run", "flag", "run", "asked", "Dry-run", "Plan and report; change nothing."),
        Opt("skip_if_tiff_has_exif", "skip_exif", "flag", "files", "internal", "Skip if TIFF has EXIF",
            "Leave a TIFF that already carries EXIF alone."),
        Opt("compress_zip", "compress_zip", "flag", "run", "internal", "Compress to ZIP",
            "Compress the TIFF in the same pass."),
        Opt("safe_mode", "safe_mode", "bool", "safety", "asked", "Safe mode",
            "Skip TIFFs with a second full-size page (a smaller preview page stays in and is kept).", danger=True),
        # --skip-lzw-as-compressed is a switch in the Copy EXIF backend (a bool in
        # compress_tiff_zip.py): its default is OFF by type, so only "yes" is passed.
        Opt("skip_lzw_as_compressed", "skip_lzw", "true_bool", "files", "asked", "Skip LZW",
            "Treat LZW files as already compressed and ignore them."),
        Opt("overwrite", "overwrite", "flag", "safety", "internal", "Overwrite",
            "Replace an existing output.", danger=True),
        # step_basic_params asks this for every workflow. It used to be dropped here, so in
        # workflow 4 the exclusion applied to the Compress step and silently not to the
        # Copy EXIF step of the same run.
        Opt("exclude_folders", "exclude_folders", "value", "files", "asked", "Exclude folders",
            "';'-separated folder NAMES to skip during discovery."),
        _ADV_MAGICK,
        _ADV_MEMORY,
        _ADV_ZIP_LEVEL,
        Opt("fail_on_warn", "advanced.fail_on_warn", "flag", "run", "advanced", "Fail on warning",
            "Exit 1 when a file only produced a warning or was missing its JPEG.",
            value_spec="bool"),
    ),
    "thumbnails": (
        # Through the workflow dict since v3.3 (item 13, commit 2): the order is the order
        # run_generate_thumbnails emitted by hand, for creating (input, size, quality, format,
        # page, workers, output, exclusion, recursive, dry run) and for removing (input,
        # --remove, output, recursive, dry run).
        Opt("input_dir", "folders", "input", "run", "asked", "Input folder", "Where the TIFFs are."),
        Opt("remove", "remove", "flag", "run", "asked", "Remove thumbnails",
            "Remove the thumbnails this script made instead of creating them."),
        Opt("size", "size", "value", "thumbnail", "asked", "Size", "Pixels.", when=_thumbs_create),
        Opt("quality", "quality", "value", "thumbnail", "asked", "Quality", "JPEG quality 1-100.",
            when=_thumbs_create),
        Opt("format", "format", "value", "thumbnail", "asked", "Format", "jpg, png, ...",
            when=_thumbs_create),
        Opt("page", "page", "value", "thumbnail", "asked", "Page", "0 = first, or all.",
            when=_thumbs_create),
        Opt("workers", "workers", "workers", "performance", "asked", "Workers", "Parallel workers.",
            when=_thumbs_create),
        Opt("output_dir", "output_dir", "value", "files", "asked", "Output folder",
            "Empty = next to each TIFF."),
        Opt("exclude_folders", "exclude_folders", "value", "files", "asked", "Exclude folders",
            "';'-separated folder NAMES to skip.", when=_thumbs_recursive),
        Opt("recursive", "recursive", "flag", "files", "asked", "Recursive",
            "The subfolders too."),
        Opt("dry_run", "dry_run", "flag", "run", "asked", "Dry-run", "Plan and report; change nothing."),
        Opt("srgb_profile", "", "none", "thumbnail", "overlay", "sRGB ICC profile",
            "ICC file used to convert wide-gamut sources; empty = auto-detect."),
    ),
}

#: Parameters the wizard deliberately never offers: {backend: {param: why}}.
NOT_OFFERED: Dict[str, Dict[str, str]] = {
    "compress": {
        "input_dir_file": "run_subprocess spills -InputDir here",
        "restore_stranded": "own flow (_offer_restore_stranded and menu option 5)",
    },
    "copy_exif": {
        "input_dir_file": "run_subprocess spills -InputDir here",
        "auto_find": "the wizard runs its own AutoFind",
        "folder_pattern": "the wizard runs its own AutoFind",
        "icc_policy": "no documented values; the backend only captures it",
    },
    "thumbnails": {},
}

#: backend key -> the script(s) whose PARAMS tables the coverage test compares with it
REGISTRY_SCRIPTS = {
    "compress": ("compress_tiff_zip.py",),
    "copy_exif": ("copy_exif_to_tiff.py",),
    "thumbnails": ("generate_thumbnails.py",),
}


def build_compress_command(workflow: Dict, folders: Optional[List[Path]] = None) -> List[str]:
    """The command line for compress_tiff_zip.py (the argv comes from REGISTRY)."""
    return _backend_command("compress_tiff_zip.py", _emit_all("compress", workflow, folders))


def build_thumbnails_command(workflow: Dict, folders: Optional[List[Path]] = None) -> List[str]:
    """The command line for generate_thumbnails.py (the argv comes from REGISTRY)."""
    return _backend_command("generate_thumbnails.py", _emit_all("thumbnails", workflow, folders))


def build_copy_exif_command(workflow: Dict, folders: Optional[List[Path]] = None,
                            extra_flags: Optional[List[str]] = None) -> List[str]:
    """The command line for copy_exif_to_tiff.py (the argv comes from REGISTRY)."""
    return _backend_command("copy_exif_to_tiff.py",
                            _emit_all("copy_exif", workflow, folders) + list(extra_flags or []))


# --- Subprocess Runner ----------------------------------------------

def _decode_console_line(raw: bytes) -> str:
    """Decode subprocess output: UTF-8 (what the backends write to a pipe), else the
    console OEM codepage (e.g. cp850: a tool that printed on its own)."""
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        enc = locale.getpreferredencoding(False)
        if sys.platform == "win32":
            try:
                import ctypes
                enc = f"cp{ctypes.windll.kernel32.GetOEMCP()}"
            except Exception:
                pass
        return raw.decode(enc, errors="replace")


# CreateProcess fails past 32767 characters (tw.path_units, not len()). A Fuji preset redoes the AutoFind on
# every run, so its ';'-joined --input-dir grows with every session (round 22).
_CMDLINE_SPILL_CHARS = 24000
_INPUTDIR_FILE_BACKENDS = ("compress_tiff_zip.py", "copy_exif_to_tiff.py")


def _spill_long_input_dir(cmd: List[str]) -> Tuple[List[str], Optional[str]]:
    """Swap a too-long --input-dir for --input-dir-file <temp file> (one folder per line).

    Returns (command, temp path or None). The caller deletes the temp file once the
    process has ended. Commands that are short enough, or that do not run one of
    _INPUTDIR_FILE_BACKENDS, or that carry no --input-dir, come back unchanged."""
    cmd = [str(a) for a in cmd]
    if tw.path_units(subprocess.list2cmdline(cmd)) <= _CMDLINE_SPILL_CHARS:
        return cmd, None
    sub = _command_backend(cmd)
    if sub is None or SUBCOMMANDS[sub] not in _INPUTDIR_FILE_BACKENDS:
        return cmd, None
    args = cmd[3:]
    at = _option_at(args, "input_dir")
    if at is None:
        return cmd, None
    i, words, value = at
    folders = [f for f in value.split(";") if f.strip()]
    fd, list_path = tempfile.mkstemp(prefix="tw_inputdirs_", suffix=".txt")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write("\n".join(folders) + "\n")
    new_args = args[:i] + tw.cli_value("input_dir_file", list_path) + args[i + words:]
    return cmd[:3] + new_args, list_path


# compress_tiff_zip.py's end-of-run line when originals are still stranded in OLD_TIFFs/
# (audit round 25: find_stranded_originals). The wizard offers --restore-stranded on it.
_STRANDED_LEFT_RE = re.compile(r"STRANDED: (\d+) original\(s\) still in OLD_TIFFs")


def _with_restore_stranded(cmd: List[str]) -> List[str]:
    """`cmd` plus --restore-stranded."""
    return list(cmd) + [tw.cli_switch("restore_stranded", True)]


def _offer_restore_stranded(cmd: List[str], stranded: int, stdin) -> Optional[int]:
    """After a compress run that left originals stranded in OLD_TIFFs/ (nothing in their
    place: an earlier run was interrupted), offer to run it again with --restore-stranded,
    which moves them back and compresses them. Returns that run's exit code, or None when
    nothing was run. Never asks on an unattended run (closed stdin, a preset) or a dry
    run: it says what to do instead."""
    if stranded <= 0 or _command_backend(cmd) != "compress":
        return None
    if tw.cli_switch("restore_stranded", True) in [str(c) for c in cmd]:
        return None
    msg = (f"{stranded} original(s) are in OLD_TIFFs with nothing in their place -- left by an "
           f"interrupted run. They are the only copy of those images.")
    interactive = stdin is None and sys.stdin is not None and sys.stdin.isatty()
    dry = tw.cli_switch("dry_run", True) in [str(c) for c in cmd]
    if not interactive or dry:
        hint = (" Run the same compress again with --restore-stranded (or answer yes to this "
                "question in an interactive, non-dry run) to put them back.")
        _say(msg + hint, "yellow")
        return None
    _say(f"\n{msg}", "yellow")
    if not _ask_yes_no("Put them back and compress them now?", True):
        return None
    return run_subprocess(_with_restore_stranded(cmd), stdin=stdin)


def run_subprocess(cmd: List[str], timeout: Optional[int] = None,
                   stdin=None) -> int:
    """Run command, stream output with Rich coloring. Has configurable timeout.

    `stdin` is passed through to Popen when not None (the unattended preset
    path closes it with DEVNULL, so no prompt can wait on the console)."""

    original_cmd = list(cmd)
    cmd, _spill_path = _spill_long_input_dir(cmd)
    stranded_left = [0]

    popen_kwargs: Dict[str, Any] = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        # Binary mode: lines are decoded manually in the reader thread
        # (UTF-8 with locale fallback, see _decode_console_line).
    }
    if stdin is not None:
        popen_kwargs["stdin"] = stdin
    if sys.platform == "win32":
        # Keep the child in the same console process group so Ctrl+C propagates.
        popen_kwargs["creationflags"] = 0

    try:
        try:
            process = subprocess.Popen(cmd, **popen_kwargs)
        except (FileNotFoundError, OSError) as e:
            _say(f"ERROR: Failed to start process: {e}", "red")
            return -1
        output_queue = []
        queue_lock = threading.Lock()
        stop_reader = threading.Event()

        def reader():
            try:
                for raw_line in process.stdout:
                    line = _decode_console_line(raw_line)
                    with queue_lock:
                        output_queue.append(line)
            except Exception:
                pass
            finally:
                stop_reader.set()

        reader_thread = threading.Thread(target=reader, daemon=True)
        reader_thread.start()

        def _kill_tree():
            try:
                if sys.platform == "win32":
                    # taskkill shares this console: a Ctrl+C can end it before it did its work
                    for _ in range(3):
                        if process.poll() is not None or _run_captured(
                                ["taskkill", "/F", "/T", "/PID", str(process.pid)],
                                10).returncode == 0:
                            break
                if process.poll() is None:
                    process.kill()
            except Exception:
                try:
                    process.kill()
                except Exception:
                    pass

        start_time = time.time()

        def _drain_lines():
            # A line leaves the queue only once it is printed: a Ctrl+C in the middle of a print
            # dropped the rest of the batch (audit round 52, round 43's m3). Only the lines that
            # are there now: a backend that never stops talking must not keep the caller here.
            for _ in range(len(output_queue)):
                _print_line(output_queue[0])
                with queue_lock:
                    del output_queue[0]

        def _print_line(line):
            line = line.strip()
            if line:
                m = _STRANDED_LEFT_RE.search(line)
                if m:
                    stranded_left[0] = int(m.group(1))
                _say(["  ", (line, "green" if " OK " in line or "+ZIP" in line else
                                 "red" if " | ERROR |" in line or " ERROR " in line else
                                 "yellow" if " | WARN |" in line or "WARNING" in line else
                                 "blue" if "DRY" in line else "")])

        def _kill_tree_firmly():
            # A Ctrl+C pressed again must not leave the backend running: held while the tree is
            # killed (audit round 52, round 43's m2: three of them gave up). signal.signal works
            # in the main thread only; nothing else gets a Ctrl+C.
            while True:
                try:
                    main = threading.current_thread() is threading.main_thread()
                    old = signal.signal(signal.SIGINT, signal.SIG_IGN) if main else None
                    try:
                        _kill_tree()
                    finally:
                        if old is not None:
                            signal.signal(signal.SIGINT, old)
                    return
                except KeyboardInterrupt:
                    continue        # it landed before it was held: again

        def _wait_for_backend_stop():
            """Ctrl+C (audit round 43, E-2): the backend shares this console and got the same
            Ctrl+C; its clean-up puts the originals back and removes its temp and staged files.
            Killing it at once (taskkill /F, as until then) cut that clean-up short. Wait for it,
            printing what it says, for BACKEND_STOP_GRACE_S; a second Ctrl+C, or the grace
            passing, stops it and what it started by force."""
            try:
                grace = BACKEND_STOP_GRACE_S
                end = time.time() + grace
                _say(f"Stopping: the backend is putting things back - Ctrl+C again to stop it "
                     f"now (it is stopped anyway after {grace} s).", "yellow")
                while process.poll() is None:
                    _drain_lines()
                    if time.time() >= end:
                        # killed first, then said: a Ctrl+C during the print left it running
                        _kill_tree_firmly()
                        _say(f"The backend did not stop within {grace} s: stopped now.", "yellow")
                        return
                    time.sleep(0.05)
                # its last lines: the reader may still be queueing them (polled -- a wait on
                # an event cannot be interrupted on Windows)
                tail = time.time() + 2
                while not stop_reader.is_set() and time.time() < tail:
                    time.sleep(0.05)
                _drain_lines()
            except KeyboardInterrupt:
                _kill_tree_firmly()
                _say("Stopped now.", "yellow")

        try:
            while True:
                _drain_lines()

                if stop_reader.is_set() and process.poll() is not None:
                    _drain_lines()  # final drain: the reader may queue the last lines after our check
                    break

                if timeout is not None and time.time() - start_time > timeout:
                    _kill_tree()
                    _say(f"ERROR: Process timed out after {timeout}s", "red")
                    return -1

                time.sleep(0.05)
        except KeyboardInterrupt:
            _wait_for_backend_stop()
            _say("Interrupted by user.", "yellow")
            return -1
        except Exception as e:
            _kill_tree()
            _say(f"ERROR: {e}", "red")
            return -1

        try:
            if process.stdout is not None:      # a PIPE: always there
                process.stdout.close()
        except (OSError, ValueError):
            pass

        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            _kill_tree()
            return -1

        if process.returncode != 0:
            _say(f"WARNING: Process exited with code {process.returncode}", "red")
        restored_rc = _offer_restore_stranded(original_cmd, stranded_left[0], stdin)
        return process.returncode if restored_rc is None else restored_rc
    finally:
        if _spill_path:
            try:
                os.unlink(_spill_path)
            except OSError:
                pass


# --- Undo OLD_TIFFs ------------------------------------------------
# A timestamped backup is read by the one rule of tiff_workflow/common.py
# (tw.STAMPED_BACKUP_RE; audit round 34 removed an unused copy of it here).


#: a folder of this name is another one's by its plain path (tw.OddFolder; audit round 63, R4)
_ODD_FOLDER = "its name ends in a dot, and Windows opens another folder by it - rename it"


def _dirs_below(folder: Path) -> List[Path]:
    """Every folder below `folder`, sorted, hidden ones too: what Restore and Delete OLD_TIFFs
    look for backup folders in. A junction is listed and entered, as Path.rglob does (an
    OLD_TIFFs that is a junction to another folder is a normal one) -- but not when it leads
    back to a folder on its own path, or when the system cannot tell: rglob walked an OLD_TIFFs
    that is a junction to the photo's own folder into itself down to the path limit, and one
    photo was compared 63 times (audit round 51, its checker's n4). A symbolic link is listed
    and not entered, also as rglob does. A folder that cannot be listed is passed over; a junction
    the system cannot identify is not entered and SAID (audit round 52, round 51's n8: Restore
    answered "No OLD_TIFFs folders found" over backups below one)."""
    found = []
    # (folder, the folders it was reached through, itself included, a junction among them, its full path:
    # made once, for full_path takes a space off the end of a folder's name)
    stack: List[Tuple[Path, Tuple[Path, ...], bool, str]] = [
        (Path(folder), (Path(folder),), False, tw.full_path(str(folder)))]
    while stack:
        cur, trail, linked, full = stack.pop()
        try:
            with os.scandir(tw.long_path(full)) as it:
                entries = list(it)
        except OSError:
            continue
        for e in entries:
            try:
                if not e.is_dir():
                    continue
            except OSError:
                continue
            path = cur / e.name
            if tw.is_odd_name(e.name):
                _warn(f"Not searched: {path}: {_ODD_FOLDER}. OLD_TIFFs folders below it are not in this list.")
                continue
            found.append(path)
            if e.is_symlink():
                continue
            # only a junction can lead back: below one, real folders are looked at too
            through = linked or tw.entry_flags(e)[1]
            if through:
                try:
                    here = tw.disk_id(str(path))
                    back = here is None or any(tw.disk_id(str(p)) == here for p in trail)
                except OSError:
                    back = True
                    _warn(f"Not searched: {path} is a link, and the system cannot tell where it "
                          f"leads (a read failed). OLD_TIFFs folders below it are not in this list.")
                if back:
                    continue
            stack.append((path, trail + (path,), through, os.path.join(full, e.name)))
    return sorted(found)


#: Why a "backup" that is the photo itself is KEPT (_same_as_copy)
_IS_THE_PHOTO = ("this is the photo itself, not a second copy of it: its OLD_TIFFs folder leads "
                 "back to the photo's own folder, or the two names are one file")
_MAYBE_THE_PHOTO = "the system cannot tell whether this is a second copy or the photo itself"


def _same_as_copy(backup: Path, copy: Path) -> Optional[str]:
    """None when `backup` and the `copy` it is checked against are two files; else why the
    backup must be KEPT. Every content gate passes a file compared with itself: with OLD_TIFFs a
    junction to the photo's own folder, Delete OLD_TIFFs verified the photo against itself and
    deleted it, the only copy (audit round 51, its checker's B4)."""
    verdict = tw.same_file(str(backup), str(copy))
    if verdict == "different":
        return None
    return _IS_THE_PHOTO if verdict == "same" else _MAYBE_THE_PHOTO


def _restore_stranded_only(stranded) -> bool:
    """Move each stranded backup to its target, never over a file; two backups claiming
    one target (an original and its timestamped namesake) are both left alone."""
    claims = Counter(str(t).lower() for _, t in stranded)
    moved = kept = failed = 0
    for f, target in stranded:
        if claims[str(target).lower()] > 1:
            kept += 1
            line = f"  KEPT (more than one backup claims {target.name}; move the right one by hand): {f}"
        elif target.exists():
            kept += 1
            line = f"  KEPT ({target.name} appeared meanwhile): {f}"
        else:
            try:
                # The backend's way (--restore-stranded): os.rename never overwrites on
                # Windows, so a file that appeared after the check above stays (audit round
                # 29: _safe_move replaced it). OLD_TIFFs sits in the target's own folder.
                os.rename(tw.long_path(str(f)), tw.long_path(str(target)))
                moved += 1
                line = f"  RESTORED: {target}"
            except FileExistsError:
                kept += 1
                line = f"  KEPT ({target.name} appeared meanwhile): {f}"
            except Exception as e:  # one unmovable file must not stop the rest
                failed += 1
                line = f"  FAILED: {f.name} -- {e}"
        _say(line, "green" if line.startswith("  RESTORED") else
             ("red" if line.startswith("  FAILED") else "yellow"))
    summary = f"Done. Restored {moved} stranded original(s)" + \
              (f", kept {kept}" if kept else "") + (f", FAILED {failed}" if failed else "") + "."
    _say(f"\n{summary}", "red" if failed else "green")
    return failed == 0


#: the backup folder names the backends write and read (compress's TOOL_OUTPUT_NAMES)
_BACKUP_DIR_NAMES = ("OLD_TIFFs", "OLD_TIFF")


def _stranded_backups(root) -> list:
    """(backup, target) Paths of the originals below `root` left in OLD_TIFFs with nothing in
    their place: tw.find_stranded_originals, the backend's own rule (round 25, round 28's
    timestamp rule) -- one rule since v3.1 (W-O5). It never walks INTO a backup folder (a
    nested one is a backup of a backup), accepts only a FILE in the original's place, and
    reads past 260 characters. Target = base stem + the backup's extension."""
    found = tw.find_stranded_originals(str(root), True, _BACKUP_DIR_NAMES, [])
    return [(Path(x["backup"]), Path(x["target"])) for x in found]


def _move_compressed_twin_aside(restored: Path) -> int:
    """After Restore put an x.tiff original back: the compressed x.tif that modes 0/9 wrote
    from it sits next to it (a .tiff source is written as .tif). It is moved into the ZIP
    subfolder of that folder (compress's zip_subfolder_name -- where mode 1 puts compressed
    copies; every tool skips it as output, none takes it for a backup), never deleted, never
    onto a file there (a taken name is numbered). Returns 1 when moved (v3.1 phase 6,
    W-O17, the owner's choice: the folder used to keep both, without a word). The original
    is back BEFORE this runs: a move that fails leaves both side by side, said.
    Only ITS copy goes, proven by the pixel compare Delete OLD_TIFFs uses: a folder that held
    two photos, x.tif and x.tiff, keeps the other one where it is (audit round 29: any x.tif
    was moved and called the compressed copy)."""
    twin = restored.with_suffix(".tif")
    if tw.same_path(str(twin), str(restored)):
        return 0
    # Three states (audit round 38): a twin that cannot be read is said, never taken for "no
    # twin" (os.path / Path.is_file said False, or raised up to Python 3.13).
    there = tw.presence(str(twin))
    if there == "unknown":
        _say(f"  KEPT BESIDE IT (cannot read it): {twin.name} -- not checked against the "
             f"restored {restored.name}", "yellow")
        return 0
    if there != "file":
        return 0
    same, detail = _compare_tiff_metadata(restored, twin)
    if isinstance(detail, _WrongCopy):
        # no compare can say whose copy it is (audit round 55): never "not its copy"
        _say(f"  KEPT BESIDE IT: {twin.name} -- if it is the compressed copy of the restored "
             f"{restored.name}, it is a wrong one ({detail})", "yellow")
        return 0
    if not same:
        _say(f"  KEPT BESIDE IT: {twin.name} -- not the compressed copy of the restored "
             f"{restored.name} ({detail})", "yellow")
        return 0
    zip_dir = restored.parent / str(_backend_default("compress_tiff_zip.py", "zip_subfolder_name"))

    def taken(p) -> bool:
        """A name in ZIP/ that cannot be read is not free: _safe_move REPLACES its target."""
        there = tw.presence(str(p))
        if there == "unknown":
            raise OSError(f"cannot read {p}")
        return there != "absent"
    try:
        target = zip_dir / twin.name
        if taken(target):
            _name, cand = tw.numbered_name(str(zip_dir), twin.stem, twin.suffix,
                                           lambda n, p: taken(p))
            target = Path(cand)
        zip_dir.mkdir(exist_ok=True)
        # a name seen free: a file that appears there meanwhile stays (audit round 50)
        _safe_move(twin, target, replace=False)
    except Exception as e:
        _say(f"  KEPT BESIDE IT ({e}): {twin.name} -- the "
             f"compressed copy of {restored.name} could not be moved to {zip_dir.name}", "yellow")
        return 0
    _say(f"  MOVED ASIDE: {twin.name} -> {zip_dir.name}{os.sep}{target.name} "
         f"(the compressed copy of the restored {restored.name})", "dim")
    return 1


def run_undo_old_tiffs(cfg: "ConfigManager") -> bool:
    """Move TIFFs from OLD_TIFFs/ back to parent folder -- all of them, or (round 26) only
    the stranded ones: originals with nothing left in their place."""
    folder = step_folder(cfg, "Root folder to scan for OLD_TIFFs")
    if folder is None:
        return False

    # Find all OLD_TIFFs folders recursively
    # The backup folders of the backends (OLD_TIFFs, OLD_TIFF), never one nested in another
    # (a backup of a backup: restoring it would put files into a backup folder).
    names = {n.lower() for n in _BACKUP_DIR_NAMES}
    # The name first: is_dir() stats, and a photo that cannot be read raised here up to 3.13.
    old_dirs = sorted([d for d in _dirs_below(folder) if d.name.lower() in names
                       and tw.presence(str(d)) == "other" and d.is_dir()
                       and not tw.path_excluded(str(d.parent), str(folder), _BACKUP_DIR_NAMES)])
    if not old_dirs:
        _say("No OLD_TIFFs folders found.", "yellow")
        return True

    # Count only what the move loop below will actually touch: counting every file made the
    # header promise more than the run delivered whenever sidecars sat in OLD_TIFFs/.
    # Audit round 38 (checker N-2): tw.presence, as the loop -- a backup that cannot be read
    # raised here up to Python 3.13 (Path.is_file) and is counted: the loop says FAILED on it.
    def _restorable(od) -> list:
        return [f for f in Path(od).glob("*")
                if tw.is_tiff_name(f.name) and tw.presence(str(f)) in ("file", "unknown")]

    counts = {od: len(_restorable(od)) for od in old_dirs}
    total_files = sum(counts.values())

    _say(f"\nFound {len(old_dirs)} OLD_TIFFs folder(s) with {total_files} TIFF(s)", "cyan")
    for od in old_dirs:
        _say(f"  {counts[od]:>4} TIFFs: {od}")

    # Round 26: the usual reason to come here is an interrupted mode 0/9 run. Restoring
    # EVERYTHING also brings back the originals of files that were compressed fine (and,
    # with overwrite, puts them over the compressed copies); restoring only the stranded
    # ones -- nothing in their place -- is what such a run needs.
    stranded = _stranded_backups(folder)
    if stranded:
        msg = (f"{len(stranded)} of them have NOTHING in their place (left by an interrupted "
               f"run): restore only those?")
        if _ask_yes_no(f"\n{msg}", True, "yellow"):
            return _restore_stranded_only(stranded)

    # Audit round 44 (B-2, owner's answer Q2): "yes" replaces a file in the parent folder only
    # when the purge's gate says it is this backup's compressed copy, or a copy that lost
    # metadata to it (the remedy docs/known_issues.md gives); any other file there is kept.
    overwrite = _ask_yes_no("\nPut the originals back over their compressed copies?", False,
                            "yellow")
    if overwrite:
        _say("Each file in the parent folder is compared with its backup first: one that is not "
             "its compressed copy (edited since, or another photo) is kept.", "dim")
    else:
        _say("Will skip files that already exist in parent folder.", "dim")

    if not _ask_yes_no("\nMove all files back to parent folder?", True, "yellow"):
        _say("Cancelled.", "dim")
        return False

    # Move files
    moved = 0
    skipped = 0
    failed = 0
    aside = 0
    differs = 0         # kept: the file in the place is not this backup's copy (B-2)
    claimed = 0         # kept: a base backup and its timestamped namesake (B-5)
    wrong_copies = 0    # kept: the backup is a file ImageMagick writes wrong (round 55)

    def _try_move(src: Path, dest: Path, label: str, judged=None) -> bool:
        """
        One unmovable file must not abandon the rest of the restore. _safe_move was called
        bare, so a locked/read-only destination (or a directory sharing the name) raised
        straight out of the workflow: files after it were never attempted, no summary was
        printed, and the traceback killed the wizard. run_purge_old_tiffs already works
        per-file this way.

        `judged`: the (size, write time) of `src` and `dest` the gate compared -- the move
        replaces `dest` only while both are still those files, asked right before the rename
        (audit round 50, round 44's open item e). None: `dest` was seen empty, and a file that
        appears there meanwhile is never replaced (round 44's m4: that branch replaced it).
        """
        nonlocal moved, failed, differs
        recheck = None
        if judged is not None:
            def recheck():
                now = (_size_and_time(src), _size_and_time(dest))
                return None if (None not in now and now == judged) else _CHANGED_SINCE_JUDGED
        try:
            _safe_move(src, dest, replace=judged is not None, recheck=recheck)
        except _NotReplaced as e:
            if judged is not None:
                differs += 1
                _say(f"  KEPT ({e}): {dest.name}", "yellow")
            else:
                failed += 1
                _say(f"  FAILED: {src.name} -- {e}: {dest.name}, left in {src.parent.name}",
                     "red")
            return False
        except Exception as e:
            failed += 1
            _say(f"  FAILED: {src.name} -- {e}", "red")
            return False
        moved += 1
        renamed = f" -> {dest.name}" if dest.name != src.name else ""
        _say(f"  {label}: {src.name}{renamed}", "green")
        return True

    def _overwrite_verdict(src: Path, dest: Path):
        """(the label of a replacing restore of `src` onto the file `dest`, the (size, write
        time) of the two as judged), or (None, None) after saying why `dest` is kept: the
        purge's gate (_compare_tiff_metadata). Verified -> OVERWRITE; every difference a loss to
        this backup (_only_losses) -> OVERWRITE (its copy had lost ...: _what_was_lost); anything else --
        pixels, a value changed, data the backup has not, a loss AND an edit (audit round 44,
        fix pass B-1), a read that failed -- KEPT. A pair that changed while it was compared is
        kept too, and so is one that changes before the rename (_try_move's `judged`)."""
        nonlocal differs, skipped, wrong_copies
        one_file = _same_as_copy(src, dest)
        if one_file:        # nothing to put back: the gate would compare the file with itself
            skipped += 1
            _say(f"  SKIP ({one_file}): {dest.name}", "yellow")
            return None, None
        before = (_size_and_time(src), _size_and_time(dest))
        try:
            match, detail = _compare_tiff_metadata(src, dest)
        except Exception as e:      # a refusal, never a pass
            match, detail = False, f"the gate could not run ({tw.one_line(str(e))[:200]})"
        if match:
            label: Optional[str] = "OVERWRITE"
        elif _only_losses(detail):
            label = f"OVERWRITE (its copy had lost {_what_was_lost(detail)})"
        else:
            label = None
        if label and (None in before or (_size_and_time(src), _size_and_time(dest)) != before):
            label, detail = None, "it changed while it was compared"
        if label is None and isinstance(detail, _WrongCopy):
            wrong_copies += 1
            _say(f"  KEPT (both files; {detail}): {dest.name}", "yellow")
            return None, None
        if label is None:
            differs += 1
            if _lost_something(detail):
                assert isinstance(detail, _Mismatch)
                lost = [s for s in detail.differences if _is_loss(s)]
                edits = [s for s in detail.differences if not _is_loss(s)]
                more = f"; +{len(edits) - 1} more" if len(edits) > 1 else ""
                # what could not be read or judged is no edit (audit round 53, round 44's n2;
                # round 55): an edit that was seen is named first
                edits.sort(key=_is_unchecked)
                also = ("the rest could not be checked" if _is_unchecked(edits[0])
                        else "was also edited")
                why = (f"its copy lost {_what_was_lost(detail)} ({lost[0]}) but {also} "
                       f"({edits[0]}{more}): compare the two")
                _say(f"  KEPT ({why}): {dest.name}", "yellow")
            else:
                _say(f"  KEPT (differs from its backup: {detail}): {dest.name}", "yellow")
            return None, None
        return label, before

    for od in old_dirs:
        old_path = Path(od)
        parent = old_path.parent
        entries = list(old_path.glob("*"))
        targets = _restore_targets(parent, [f for f in entries if tw.is_tiff_name(f.name)])
        claims = Counter(t.name.lower() for t in targets.values())
        for f in entries:
            # audit round 16: is_file, not just exists -- a DIRECTORY named "*.tif" made
            # _safe_move raise IsADirectoryError and count as FAILED, and a dangling
            # symlink reported exists()==False yet passed the suffix check.
            # Audit round 38: a backup or a place that cannot be read is said and left, never
            # "not a file" / "nothing there" -- _safe_move REPLACES its target.
            if not tw.is_tiff_name(f.name):
                continue
            there = tw.presence(str(f))
            if there == "unknown":
                failed += 1
                _say(f"  FAILED: {f.name} -- cannot read it: left in {old_path.name}", "red")
                continue
            if there != "file":
                continue
            dest = targets[f]
            if claims[dest.name.lower()] > 1:
                # B-5: x.tif and x_<stamp>.tif are two backups of one photo; which one belongs
                # in its place is the user's call (_restore_stranded_only's words).
                claimed += 1
                _say(f"  KEPT (more than one backup claims {dest.name}; move the right one by "
                     f"hand): {f.name}", "yellow")
                continue
            dest_there = tw.presence(str(dest))
            if dest_there == "unknown":
                failed += 1
                _say(f"  FAILED: {f.name} -- cannot read {dest.name} in the parent folder: "
                     f"left in {old_path.name}", "red")
            elif dest_there != "absent":
                if dest.name.lower() != f.name.lower():
                    # a photo of its own can have such a name (audit round 53, round 44's m2)
                    _say(f"  {f.name}: its name is read as a timestamped backup of {dest.name}. If "
                         f"it is a photo of its own, move it back by hand.", "yellow")
                if not overwrite:
                    skipped += 1
                    _say(f"  SKIP (exists): {f.name}", "yellow")
                elif dest_there != "file":
                    failed += 1
                    _say(f"  FAILED: {f.name} -- {dest.name} in the parent folder is not a file: "
                         f"left in {old_path.name}", "red")
                else:
                    label, judged = _overwrite_verdict(f, dest)
                    if label:
                        _try_move(f, dest, label, judged)
            else:
                if _try_move(f, dest, "MOVED") and f.suffix.lower() == ".tiff":
                    aside += _move_compressed_twin_aside(dest)

    # Ask to delete empty OLD_TIFFs folders
    def _remove_empty_dirs():
        for od in old_dirs:
            try:
                if any(Path(od).glob("*")):
                    continue
                Path(od).rmdir()
            except OSError as e:
                _say(f"  Could not remove {od}: {e}", "yellow")
                continue
            _say(f"  Removed: {od}", "green")

    if _ask_yes_no("\nDelete empty OLD_TIFFs folders?", False, "cyan"):
        _remove_empty_dirs()

    parts = [f"Moved {moved} file(s)"]
    if skipped > 0:
        parts.append(f"skipped {skipped}")
    if differs > 0:
        parts.append(f"kept {differs} that differ from their backup")
    if wrong_copies > 0:
        parts.append(f"kept {wrong_copies} with a copy that cannot be trusted")
    if claimed > 0:
        parts.append(f"kept {claimed} that share a name with another backup")
    if failed > 0:
        parts.append(f"FAILED {failed}")
    summary = "Done. " + ", ".join(parts) + "."
    _say(f"\n{summary}", "red" if failed else "green")
    if differs:
        # As Delete OLD_TIFFs says it (checker M-4 of round 40): nothing was replaced for them.
        _say(f"{differs} file(s) in the parent folder are not the compressed copy of their "
             f"backup (edited after it was written?): both are kept -- compare the two and "
             f"keep the one you want.", "yellow")
    if wrong_copies:
        _say(f"{wrong_copies} file(s) in the parent folder are copies of a kind of TIFF that "
             f"ImageMagick writes wrong: each can be a negative, hold no picture at all, or "
             f"differ in some values. Both files are kept. Open the two; where the one in "
             f"OLD_TIFFs is right, move it back by hand (docs/known_issues.md).", "yellow")
    if claimed:
        _say(f"{claimed} backup(s) are a photo's backup and its timestamped namesake (it was "
             f"compressed twice): both are kept in OLD_TIFFs -- move the right one by hand.",
             "yellow")

    return failed == 0


def _restore_targets(parent: Path, backups: List[Path]) -> Dict[Path, Path]:
    """Where Restore puts each backup of one OLD_TIFFs folder (audit round 44, B-5): its own
    name, but a timestamped backup (tw.STAMPED_BACKUP_RE) belongs to its BASE name --
    - while its base backup is in the same folder (tw.backup_counterparts, the one rule): the
      two claim one name, and the caller keeps both;
    - alone, when nothing is in its own places and a file is in its base name's place (that
      photo's compressed copy -- or not: the caller's gate decides): its base name.
    Anything else keeps its own name: without its base backup the stamp can be part of the
    photo's own name (IMG_20190815_143000.tif), as the stranded check reads it. So does one
    whose OWN place holds a file, base backup or not (audit round 49, round 44's m3: `x.tif` and
    `x_20190815_143000.tif`, two photos compressed apart, were both "claimed" and neither was
    restored; Delete OLD_TIFFs tries the backup's own name first too): the gate then decides. A
    place that cannot be read counts as taken."""
    out = {}
    for f in backups:
        places = [Path(p) for p in tw.backup_counterparts(str(f), tw.STAMPED_BACKUP_RE)]
        m = tw.STAMPED_BACKUP_RE.match(f.stem)
        if m and any(tw.presence(str(p)) != "absent" for p in places[:2]):
            out[f] = parent / f.name
        elif len(places) > 2:
            # its base backup is here: the base name with the extension that backup has
            base_backups = [f.parent / p.name for p in places[2:]]
            same_ext = [b for b in base_backups if b.suffix.lower() == f.suffix.lower()]
            name = next((b.name for b in same_ext + base_backups
                         if tw.presence(str(b)) != "absent"), places[2].name)
            out[f] = parent / name
        elif m and all(tw.presence(str(p)) == "absent" for p in places) and any(
                tw.presence(str(parent / (m.group("base") + e))) != "absent"
                for e in (".tif", ".tiff")):
            out[f] = parent / (m.group("base") + f.suffix)
        else:
            out[f] = parent / f.name
    return out


def _strip_magick_noise(text: str) -> str:
    """Remove ImageMagick's own warning lines before a metric is parsed out of the text.

    `magick compare -metric RMSE ... null:` prints the metric on stderr and mixes its TIFF
    warnings into the same stream. On real scanner files that reads:

        0 (0)compare: Wrong data type 3 for "PixelXDimension"; tag ignored. ... @ warning/...

    The metric happens to come first, so the regex below still finds it -- but this text
    feeds the gate that authorises permanently deleting an original, and a warning emitted
    while READING (before the metric) would be parsed as the metric instead. Drop anything
    that is tool chatter and parse only what is left.
    """
    cleaned = re.sub(r"(?:compare|magick|identify|convert)\s*:.*?(?:\n|$)", " ", text or "")
    return re.sub(r"@\s+(?:warning|error)/\S+", " ", cleaned)


def _tiff_page_geometry(path) -> Optional[List[Tuple[str, int, int]]]:
    """(subfiletype, width, height) for every page, or None when it cannot be read.

    One `identify` call, same format string the backends' page classifiers use. None means
    "cannot classify" and every caller must treat it as a refusal, never as "no thumbnails".
    """
    try:
        r = _run_captured(
            ["magick", "identify", "-ping", "-format", "%[tiff:subfiletype]|%w|%h\n",
             *_magick_plain(path)],
            _work_timeout(30, path), text=True,
        )
        if r.returncode != 0 or not r.stdout:
            return None
    except Exception:
        return None

    geo: List[Tuple[str, int, int]] = []
    for line in r.stdout.splitlines():
        if not line.strip():
            continue
        parts = line.strip().split("|")
        if len(parts) < 3:
            return None
        try:
            geo.append((parts[0].strip().upper(), int(parts[1]), int(parts[2])))
        except ValueError:
            return None
    return geo or None


def _image_page_indices(geo: List[Tuple[str, int, int]], structure=None) -> List[int]:
    """Indices of the pages that carry the actual image, i.e. everything that is not a
    thumbnail. Page 0 is always an image page.

    With `structure` (the BACKUP's, read with tiffraw) a page is a thumbnail also by the one
    rule of what --generate-thumbnail may drop, tw.thumbnail_page_refusal -- a camera's unmarked
    thumbnail, with nothing of its own (audit round 49, round 45's m4: the purge never let go of
    the backup of a camera TIFF rewritten with --generate-thumbnail, PIXEL_DIFF page 1). The
    copy's pages are read without it: every thumbnail this toolkit writes is marked.

    A later page counts as a thumbnail only when it is BOTH tagged REDUCEDIMAGE/REDUCED
    AND strictly smaller than page 0. That is deliberately stricter than SafeMode's rule
    (which accepts either), because the only caller is the purge gate: being wrong here
    deletes the last backup of a page. Every thumbnail this toolkit writes is tagged
    (Set-TiffThumbMarkers), so the strict rule still covers the case it exists for; an
    untagged small page is simply not excused, and the file is kept.

    A full-size scanner IR (MASK) page is an image page under either rule.
    """
    if not geo:
        return []
    main_w, main_h = geo[0][1], geo[0][2]
    whole_rule = structure is not None and len(structure.pages) == len(geo)
    keep = [0]
    for i, (subfile, w, h) in enumerate(geo[1:], start=1):
        # the marked half of the one thumbnail rule (audit round 45): its facts, its answer
        if tw.marked_thumbnail(subfile in tw.THUMBNAIL_PAGE_TYPES, w, h, main_w, main_h):
            continue
        if whole_rule and tw.thumbnail_page_refusal(structure, i) == "":
            continue
        keep.append(i)
    return keep


def _compare_output(result) -> str:
    """What a finished `magick compare` printed: the metric goes to stderr."""
    return result.stdout.strip() if result.stdout else result.stderr.strip() if result.stderr else ""


# magick prints a large RMSE in scientific notation ("1.23457e+06 (0.0188)"); an older
# pattern read "06" as the RMSE.
_RMSE_RE = re.compile(r"([\d.]+(?:[eE][+-]?\d+)?)\s*\(([\d.eE+-]+)\)")


def _rmse_value(output: str) -> Tuple[Optional[float], str]:
    """(the absolute RMSE in `magick compare -metric RMSE` output, the output without magick's
    noise); the RMSE is None when the output holds no number. Used by both gates -- the purge's
    page compare and the Diagnose round trip -- so a fix to the reading reaches both."""
    output = _strip_magick_noise(output).strip()
    match = _RMSE_RE.search(output)
    return (float(match.group(1)) if match else None), output


def _tiff_dimensions(path):
    """(width, height) of page 0; (None, None) when it cannot be read."""
    try:
        result = _run_captured(
            ["magick", "identify", "-ping", "-format", "%w %h\n", *_magick_plain(path)],
            _work_timeout(30, path), text=True
        )
        if result.returncode == 0:
            parts = result.stdout.split("\n", 1)[0].split()
            if len(parts) >= 2:
                return int(parts[0]), int(parts[1])
        return None, None
    except FileNotFoundError:
        return None, None
    except Exception:
        return None, None


@_scoped_magick_aliases
def _pages_identical(old_path: Path, new_path: Path, pairs) -> tuple[bool, str]:
    for old_page, new_page in pairs:
        try:
            result = _run_captured(
                ["magick", "compare", "-metric", "RMSE",
                 f"{_magick_spec(old_path)}[{old_page}]", f"{_magick_spec(new_path)}[{new_page}]", "null:"],
                _work_timeout(COMPARE_TIMEOUT_S, old_path, new_path), text=True
            )
            output = _compare_output(result)
            if result.returncode not in (0, 1):
                return False, f"compare failed on page {old_page}: {output}"
            rmse, output = _rmse_value(output)
            if rmse is None:
                return False, f"parse failed on page {old_page}: '{output}'"
            if rmse != 0.0:
                return False, f"PIXEL_DIFF page {old_page} RMSE={rmse}"

        except subprocess.TimeoutExpired:
            return False, f"compare timeout on page {old_page}"
        except FileNotFoundError:
            return False, "ImageMagick not found (magick command missing)"
        except Exception as e:
            return False, f"compare error on page {old_page}: {e}"
    return True, ""


def _compare_samples(first: List[str], second: List[str], timeout: float) -> Optional[bool]:
    """True when two images ImageMagick reads hold the same samples and have the same size, False
    when they do not, None when it cannot say. `first` and `second` are the arguments that read
    them (_page_samples) -- one page, its alpha switched off or alone: with the alpha on, magick
    weighs the colour by it, and a colour under alpha 0 counts for nothing (audit round 54, F1).
    The sizes are read in the same command, from the images compared: -compare repeats the edge of
    the smaller one and calls a cut of a flat border the same. It exits 0 also when the images
    differ, so the figure decides; anything but the two sizes and one number is None."""
    r = _run_captured(
        ["magick", "-quiet", "(", *first, ")", "(", *second, ")", "-format", "%w %h\n",
         "-write", "info:", "-metric", "RMSE", "-compare", "-format", "%[distortion]\n", "info:"],
        timeout, text=True)
    lines = [ln.strip() for ln in (r.stdout or "").splitlines() if ln.strip()]
    if r.returncode != 0 or len(lines) != 3:
        return None
    if not all(re.fullmatch(r"\d+ \d+", ln) for ln in lines[:2]):
        return None
    if lines[0] != lines[1]:
        return False
    if not re.fullmatch(r"\d+(?:\.\d+)?(?:[eE][+-]?\d+)?", lines[2]):
        return None             # "nan" is no figure either
    return float(lines[2]) == 0.0


def _page_samples(path, page: int, alpha: str, *reduce: str) -> List[str]:
    """The arguments that read page `page` of `path` -- that file and no other (tw.magick_input:
    no `[n]` after a name with [ ], no alias) -- with its `alpha` "off" (every colour as it is
    stored, an infrared channel included) or "extract" (the alpha channel alone). Raises
    tw.ToolError where magick cannot open the name."""
    return [*tw.magick_input(str(path), page).arguments(), "-alpha", alpha, *reduce]


#: The samples a page's colour takes, by the class of _tiff_sample_layout.
_COLOUR_SAMPLES = {"gray": 1, "rgb": 3, "3": 1, "5": 4, "8": 3, "9": 3, "10": 3}


def _has_extra_samples(page: Dict) -> bool:
    """A _tiff_sample_layout page has another number of samples than its colour: an alpha, an
    infrared channel, both. Samples against colours, never a fixed count: gray with an alpha and
    one more has 3, like RGB, and its alpha was never compared (audit round 54, the checker's
    B1). A colour nobody named here counts as one with extra samples."""
    return page["spp"] != _COLOUR_SAMPLES.get(page["cls"])


def _page_is_compared_twice(page: Dict) -> bool:
    """A page with extra samples: the colour with the alpha off, and the alpha alone (where none
    of them is an alpha, the second answer is always "the same")."""
    return _has_extra_samples(page)


def _same_page_samples(old_path: Path, new_path: Path, pair: Tuple[int, int], twice: bool,
                       timeout: float, reduced: bool = False) -> Optional[bool]:
    """_compare_samples of one page pair, EVERY sample of it: True / False / None. `reduced`: the
    old page reduced to 8 bits first, as the padded conversion writes it."""
    depth = ("-depth", "8") if reduced else ()
    for alpha in ("off", "extract") if twice else ("off",):
        same = _compare_samples(_page_samples(old_path, pair[0], alpha, *depth),
                                _page_samples(new_path, pair[1], alpha), timeout)
        if not same:
            return same
    return True


def _page_is_padded(path: Path, page: int, twice: bool, timeout: float) -> Optional[bool]:
    """True when every sample of a 16-bit page is an 8-bit value stretched to 16 bits: the page
    against itself reduced to 8 bits and brought back, which leaves the multiples of 257 alone
    (all 65,536 values measured). False when one is not, None when magick cannot say. Only for a
    page _unproven_page accepts."""
    for alpha in ("off", "extract") if twice else ("off",):
        same = _compare_samples(_page_samples(path, page, alpha),
                                ["+clone", "-depth", "8", "-depth", "16"], timeout)
        if not same:
            return same
    return True


def _is_16bit_page(page: Dict) -> bool:
    """Every sample of a _tiff_sample_layout page has 16 bits."""
    return set(str(page["bits"]).split()) == {"16"}


_FORMAT_NAMES = {"2": "signed-integer", "3": "floating-point", "4": "undefined-format",
                 "5": "complex", "6": "complex"}
_COLOUR_NAMES = {"3": "palette", "8": "CIELab", "9": "ICCLab", "10": "ITULab"}


#: How _unproven_page's answer starts when a read failed: a refusal that says nothing of the file.
_PAGES_UNREAD = "the pages cannot be read"


def _unproven_page(path: Path, layout: List[Dict], decode: bool = True) -> str:
    """"" when the pixel compares above can judge every page of `layout` (_tiff_sample_layout of
    `path`), else the first page they cannot, as "page N holds ...". A closed list, each kind
    measured in audit round 54 with one sample moved by 1, channel by channel: unsigned samples,
    8-bit, or 16-bit gray / RGB / CMYK with any extra samples. Not judged: signed integers (F3:
    magick reads them moved by half the range and calls an int8 copy of an int16 page the same);
    associated alpha that is not opaque (magick divides the colour by it on reading); Lab, YCbCr
    and any other colour model at 16 bits; any other depth.

    Not judged either, at any depth, a page ImageMagick writes wrong, the same way on both sides
    of every compare: tw.written_wrong, the one question of every writer (audit round 55; the
    checker's B2 and B3 of round 54). Its answer is a tw.WrittenWrong. `decode`: written_wrong's --
    False for Diagnose alone, which writes nothing (audit round 60: it decoded every LZW and PackBits
    16-bit file in Python, 12 times slower than 3.4.0-dev25); the conversion asks it again with the
    decode before it writes (_prove_padded). Ctrl+C stops a decode at its next block (_stopping)."""
    for i, page in enumerate(layout):
        fmt, bits = str(page.get("fmt", "1")), str(page["bits"]).split()
        if fmt != "1":
            name = _FORMAT_NAMES.get(fmt, f"SampleFormat {fmt}")
            return f"page {i} holds {name} samples"
        if set(bits) == {"8"}:
            continue
        if not _is_16bit_page(page):
            return f"page {i} holds {'/'.join(dict.fromkeys(bits))}-bit samples"
        if page["cls"] not in ("gray", "rgb", "5"):
            return f"page {i} holds 16-bit {_COLOUR_NAMES.get(page['cls'], 'Photometric ' + page['cls'])} samples"
    try:
        wrong = tw.written_wrong(str(path), decode=decode, stop=_stopping)
        if wrong:
            return wrong
        for i, tags in enumerate(tw.tiffraw.page_numbers(str(path), (262,))[:len(layout)]):
            # the layout calls YCbCr "rgb" (magick writes it as RGB): not its own samples
            if tags.get(262) == [6] and _is_16bit_page(layout[i]):
                return f"page {i} holds 16-bit YCbCr samples"
    except (tw.tiffraw.TiffRawError, OSError) as e:
        # one read that fails is never "nothing wrong" (audit round 55, round 54's p1: the reads
        # after it can work, and a real 16-bit photo was then converted to its alpha)
        return f"{_PAGES_UNREAD} ({tw.one_line(str(e))[:200]})"
    if not tw.associated_alpha_rewritable(str(path), _layout_texts(layout), _work_timeout(30, path)):
        return "a page holds associated (premultiplied) alpha that is not opaque"
    return ""


#: The verdict of a pair whose 16-bit backup was replaced by an 8-bit copy and holds real 16-bit
#: data (audit round 54, F1-F3).
_REAL_16BIT = "REAL_16BIT"
#: The same pair when no sample is proven lost: the copy was edited, or a check could not run
#: (audit round 55, round 54's m4: these were called REAL_16BIT too).
_8BIT_COPY = "COPY_IN_8_BITS"
#: The verdict of a pair whose backup is a file ImageMagick writes wrong (tw.written_wrong; audit
#: round 55): no compare can see what its copy lost, and no copy of one is right.
_WRONG_COPY = "WRONG_COPY"


class _SampleLoss(tw.Lost):
    """A sentence of the purge gate: 16-bit data the 8-bit copy lost. A loss like a lost tag --
    Restore with Overwrite puts the backup back over such a copy."""


class _SampleDoubt(str):
    """A sentence of the purge gate about samples that is no loss: they could not be judged, or
    the copy is not this backup reduced to 8 bits (_SampleEdit). Both files are kept."""


class _SampleEdit(_SampleDoubt):
    """The copy's samples were compared and are not the backup's: somebody changed it."""


def _padded_copy_problems(old_path: Path, new_path: Path, old_layout: List[Dict],
                          pairs) -> List[str]:
    """Why the backup `old_path` of an 8-bit copy must be kept, [] = every sample of it is in the
    copy (audit round 54): every 16-bit page of the BACKUP -- a thumbnail page too -- is proven
    padded from its own samples (_page_is_padded), and every compared page of the copy is the
    backup's reduced to 8 bits, the colour under alpha 0 included. The pixel compare before this
    gate sees neither: it weighs colour by alpha, and a regenerated thumbnail page is excused."""
    unproven = _unproven_page(old_path, old_layout)
    if unproven:
        return [_SampleDoubt(f"{unproven}: nothing here can prove that its 8-bit copy lost nothing")]
    timeout = _work_timeout(COMPARE_TIMEOUT_S, old_path, new_path)
    out: List[str] = []
    try:
        for i, page in enumerate(old_layout):
            if not _is_16bit_page(page):
                continue
            padded = _page_is_padded(old_path, i, _page_is_compared_twice(page), timeout)
            if padded is None:
                out.append(_SampleDoubt(f"page {i} could not be checked"))
            elif not padded:
                out.append(_SampleLoss(f"page {i} of this backup holds real 16-bit data, and the "
                                       f"8-bit copy only a rounding of it"))
        for sp, dp in pairs:
            same = _same_page_samples(old_path, new_path, (sp, dp),
                                      _page_is_compared_twice(old_layout[sp]), timeout, reduced=True)
            if same is None:
                out.append(_SampleDoubt(f"page {sp} of the copy could not be checked"))
            elif not same:
                out.append(_SampleEdit(f"page {sp} of the copy is not this backup reduced to 8 "
                                       f"bits (edited?)"))
    except Exception as e:      # a refusal, never a pass
        out.append(_SampleDoubt(f"the samples could not be checked ({tw.one_line(str(e))[:200]})"))
    return out


#: The verdict of a pair whose tags differ (audit round 40): _purge_verdict adds _KEEP_IT to it.
_METADATA_MISMATCH = "METADATA_MISMATCH"
#: The verdict of a pair whose BACKUP's Deflate strips do not inflate (audit round 45, D-3).
_BACKUP_DAMAGED = "BACKUP_DAMAGED"
#: The verdict of a pair with a floating-point page (audit round 46, D-2).
_FLOAT_PAIR = "FLOAT_SAMPLES"
_FLOAT_REFUSAL = (f"{_FLOAT_PAIR} (the pixel compare cannot prove floating-point values: "
                  f"the backup is kept)")


def _layout_is_float(layout) -> bool:
    """A page of a _tiff_sample_layout holds floating-point samples (SampleFormat 3)."""
    return layout is not None and any("3" in str(p.get("fmt", "")).split(",") for p in layout)
#: Owner's decision 4 of 07/12/2026: a backup whose copy lost something is the only full copy of
#: it, and the purge says so -- "keep it" and where the affected versions are listed.
_KEEP_IT = ("its copy lost metadata this backup holds: keep the backup "
            "(docs/known_issues.md)")
#: A copy that lost nothing but differs -- a value changed, or the copy has something the
#: backup has not: edited after it was written, not a bug of an old version (checker M-4).
_DIFFERS = ("its copy differs from this backup without having lost anything to it (edited "
            "after it was written?): the backup is kept -- compare the two")
#: A backup with real 16-bit data whose copy has 8 bits (audit round 54, F1-F3): _purge_verdict.
_KEEP_16BIT = ("the copy was converted to 8 bits and is not this photo in full: keep the backup "
               "(docs/known_issues.md)")
_KEEP_UNPROVEN = "the copy has 8 bits: the backup is kept -- compare the two"
#: A backup ImageMagick writes wrong (tw.written_wrong; audit round 55): _purge_verdict.
_KEEP_WRONG = "its copy cannot be trusted: keep the backup (docs/known_issues.md)"
#: What a thumbnail page holds that is no one's data is tw.THUMBNAIL_PAGE_OWN (checker M-1;
#: moved to the common module in audit round 45): a removed thumbnail page that holds anything
#: else is a loss.


class _WrongCopy(str):
    """A WRONG_COPY verdict (_wrong_copy_refusal): the backup is what Restore may never let go
    and never call "edited"."""


def _wrong_copy_refusal(old_path: Path, new_path: Path) -> str:
    """"" or why no copy of the backup `old_path` can be taken for it (audit round 55): it is a
    file ImageMagick writes wrong (tw.written_wrong) -- every version before 3.4.0-dev21 wrote
    one, and Delete OLD_TIFFs deleted the only picture: each compare reads both files through
    ImageMagick, which reads them alike. Two files with the same bytes are no copy ImageMagick
    wrote, and pass. A backup that cannot be read for it is refused."""
    try:
        wrong = tw.written_wrong(str(old_path), stop=_stopping)
    except (tw.tiffraw.TiffRawError, OSError) as e:
        return f"the pages of the backup cannot be read ({tw.one_line(str(e))[:200]})"
    if not wrong:
        return ""
    try:
        if tw.same_file_bytes(str(old_path), str(new_path)):
            return ""
    except OSError:
        pass                    # cannot tell: refused
    what = "compare the two pictures" if wrong.picture else "the copy may not be all of it"
    return _WrongCopy(f"{_WRONG_COPY} ({wrong}: {what})")


def _is_loss(sentence: str) -> bool:
    """A sentence of the metadata gate that says the copy LOST something the backup holds: a
    tw.Lost, made so where the sentence is made (tw.tiff_metadata_diff,
    _removed_thumbnail_losses). Never read from the text (audit round 44, fix pass B-2: a title
    edited to "Paradise lost" read as a loss, and Restore replaced the edit)."""
    return isinstance(sentence, tw.Lost)


class _Mismatch(str):
    """A METADATA_MISMATCH verdict (_metadata_refusal) with the differences behind it, a loss
    first, each with its kind: what _lost_something and _only_losses read (audit round 44, fix
    pass). The text is the verdict as it was; any other refusal, or a text a caller rebuilt,
    is a plain str and names no loss -- the purge then says _DIFFERS (the backup stays either
    way) and Restore keeps the file."""

    differences: Tuple[str, ...]

    def __new__(cls, text: str, differences) -> "_Mismatch":
        self = super().__new__(cls, text)
        self.differences = tuple(differences)
        return self

    def __getnewargs__(self):       # copy and pickle rebuild it from both (round 44's n1)
        return (str(self), self.differences)


#: How a sentence of the metadata gate that says a READER failed starts.
_UNREADABLE = ("the tags cannot be read", "the metadata cannot be read")


def _is_unchecked(sentence: str) -> bool:
    """A sentence of the purge gate about something that could not be read or judged: it is
    neither a loss nor an edit, and Restore never calls it one."""
    return sentence.startswith(_UNREADABLE) or (
        isinstance(sentence, _SampleDoubt) and not isinstance(sentence, _SampleEdit))


def _metadata_refusal(diff: List[str]) -> str:
    """The verdict of a metadata gate that found `diff`: METADATA_UNREADABLE when a reader
    could not read, else METADATA_MISMATCH (<first difference>; +N more), a loss first -- a
    _Mismatch, which carries the list; when a difference is one of the samples of a 16-bit
    backup with an 8-bit copy (_padded_copy_problems), REAL_16BIT where one is lost, else
    COPY_IN_8_BITS."""
    if diff[0].startswith(_UNREADABLE):
        return f"METADATA_UNREADABLE ({diff[0]}) -- refusing purge"
    # what the samples lost is said before any tag (audit round 54)
    diff = sorted(diff, key=lambda s: (not _is_loss(s),
                                       not isinstance(s, (_SampleLoss, _SampleDoubt))))
    samples = [s for s in diff if isinstance(s, (_SampleLoss, _SampleDoubt))]
    more = f"; +{len(diff) - 1} more" if len(diff) > 1 else ""
    if samples:
        label = _REAL_16BIT if any(isinstance(s, _SampleLoss) for s in samples) else _8BIT_COPY
        return _Mismatch(f"{label} ({samples[0]}{more})", diff)
    return _Mismatch(f"{_METADATA_MISMATCH} ({diff[0]}{more})", diff)


def _lost_something(detail: str) -> bool:
    """True when a verdict of the gate (_metadata_refusal) holds a loss -- the purge's
    "keep the backup (docs/known_issues.md)"."""
    return isinstance(detail, _Mismatch) and any(map(_is_loss, detail.differences))


def _lost_samples(detail: str) -> bool:
    """True when a verdict of the gate says the copy lost 16-bit data (_SampleLoss)."""
    return (isinstance(detail, _Mismatch)
            and any(isinstance(s, _SampleLoss) for s in detail.differences))


def _what_was_lost(detail: str) -> str:
    """What a copy lost, for Restore's line: "16-bit data", "metadata" or both (the checker's m3
    of audit round 54: a lost tag went unsaid next to lost samples)."""
    if not _lost_samples(detail):
        return "metadata"
    assert isinstance(detail, _Mismatch)
    tags = any(_is_loss(s) and not isinstance(s, _SampleLoss) for s in detail.differences)
    return "16-bit data and metadata" if tags else "16-bit data"


def _only_losses(detail: str) -> bool:
    """True when EVERY difference of a verdict of the gate is a loss: the copy is the backup
    minus something, edited in no other way -- the one mismatch Restore with Overwrite replaces
    (owner's answer Q2; audit round 44, fix pass B-1: a loss ahead of an edit let Restore
    replace the edit)."""
    return (isinstance(detail, _Mismatch) and bool(detail.differences)
            and all(map(_is_loss, detail.differences)))


def _copy_additions(old_path: Path, new_path: Path, pairs, timeout) -> List[str]:
    """What the copy has and the backup does not, where it changes what the backup is
    (checker M-2; the two-way rule of the purge gate since round 16/28): an ICC profile or a
    SubfileType other than 0 (absent is 0) on a compared page, and a value in any group the
    comparator reads (tw.diff_compared, the same reading as the comparator's,
    tw.metadata_readings: XMP, the IPTC of every block, EXIF, GPS, Photoshop, PrintIM, maker
    notes, ... and the tags exiftool does not know; audit round 48, C-5 -- until then XMP and
    the IPTC tag alone) -- but not what a rewrite writes on purpose (tw._DIFF_OWN: its History
    entry, the XMP toolkit's name), nor an IPTC record version in the IPTC of any block
    (tw.is_iptc_record_version: exiftool adds them when it rewrites a block, as v3.3.0 did --
    the IIM's version, no data of the photo; audit round 41), nor an IPTC dataset the backup
    holds with the same value in another IPTC block (_iptc_from_photoshop_block; round 47), nor
    an EXIF tag the writers invent, with the value they give it (tw.invented_value: ColorSpace,
    ComponentsConfiguration, ExifVersion; another value is an edit, audit round 53 -- every version
    before 3.4.0-dev2 added the first two, before dev13 the third;
    docs/known_issues.md. Measured in round 48 on 125 pairs v3.3.0 wrote: reading EXIF additions
    kept 59 backups for these alone, which every earlier purge released; the rewrite deletes them
    since, and any other EXIF addition is seen).
    tw.tiff_metadata_diff answers the other way, what the copy lost or changed. Raises when a
    reader cannot read -- the caller refuses."""
    s = tw.tiffraw.read_structure(str(old_path))
    d = tw.tiffraw.read_structure(str(new_path))
    out = []
    for sp, dp in pairs:
        a, b = s.pages[sp].tags, d.pages[dp].tags
        if 34675 in b and 34675 not in a:
            out.append(f"page {sp}: tag 34675 (ICC profile) added")
        if 254 in b and 254 not in a and tw.tiffraw.numbers(b[254], d.byteorder) != [0]:
            out.append(f"page {sp}: tag 254 (SubfileType) added")
    old_keys, new_keys = tw.metadata_readings([old_path, new_path], timeout)
    for key, value in new_keys.items():
        if (tw.diff_compared(key) and not tw.is_iptc_record_version(key)
                and key not in old_keys and value not in ("", [], {})
                and not tw.invented_value(key, value)
                and not _iptc_from_photoshop_block(key, value, old_keys)):
            out.append(f"{key} added")
    return out


def _iptc_from_photoshop_block(key: str, value, old_keys: Dict) -> bool:
    """Whether an IPTC dataset the copy holds in one IPTC block (`IPTC:X`, its IPTC tag) is one
    the backup holds, with the same value, in ANOTHER block (`IPTC2:X`, its Photoshop block):
    every version before 3.4.0-dev13 wrote the IPTC of a file that had it only in that block a
    second time, as a 33723 block (audit round 47, C-2; measured on the v3.3.0 and 3.4.0-dev12
    copies of a Sony Edit / Exposure X export: every IPTC dataset they added is such a
    duplicate, or a record version). Any block number since round 48 (exiftool numbers them as
    it meets them). A duplicate of the photo's own data is no edit."""
    tag = tw.iptc_tag(key)
    return tag is not None and any(
        k != key and tw.iptc_tag(k) == tag and v == value for k, v in old_keys.items())


def _removed_thumbnail_losses(old_path: Path, pages,
                              how: str = "a thumbnail page the copy does not have") -> List[str]:
    """The tags of the backup's thumbnail `pages` -- pages its copy does not have, or replaced by
    a thumbnail of its own (`how` says which) -- that are not tw.THUMBNAIL_PAGE_OWN: what
    removing them lost (checker M-1; regenerated since audit round 45). Raises when tiffraw
    cannot read the backup."""
    s = tw.tiffraw.read_structure(str(old_path))
    return [tw.Lost(f"page {i} ({how}): tag {code} lost")
            for i in pages for code in sorted(s.pages[i].tags) if code not in tw.THUMBNAIL_PAGE_OWN]


def _is_padded_copy(old_layout: List[Dict], new_layout: List[Dict], pairs) -> bool:
    """True when, on the compared pages, `new` differs from `old` only by the depth the padded
    conversion changes: every page whose BitsPerSample differs goes from 16 to 8 bits per
    sample, and at least one does. The depth alone: that the 16-bit values ARE padded is proven by
    _padded_copy_problems (until audit round 54 the pixel compare was taken for that proof; it does
    not see the colour under alpha 0, a thumbnail page or a signed sample). Only such a pair is
    judged with tw.PADDED_MAY_CHANGE."""
    changed = False
    for sp, dp in pairs:
        a, b = str(old_layout[sp]["bits"]).split(), str(new_layout[dp]["bits"]).split()
        if a == b:
            continue
        if len(a) != len(b) or any(x != "16" or y != "8" for x, y in zip(a, b)):
            return False
        changed = True
    return changed


def _metadata_gate(old_path: Path, new_path: Path, pairs, thumb_page: bool) -> Tuple[bool, str]:
    """The metadata half of the purge gate, for pages whose pixels are already proven equal
    (audit round 40, the plan's R3b): the sample layout of the compared `pairs`, then
    tw.tiff_metadata_diff -- the gate every rewrite of the backends and the padded conversion
    passes (every tag of every page by value, XMP/IPTC/EXIF/GPS/Interop/Photoshop/maker notes),
    with `thumb_page` when a thumbnail page was added, removed or regenerated (page 0 alone),
    and tw.PADDED_MAY_CHANGE for a padded copy (_is_padded_copy). No other list. A copy that
    went from 16 to 8 bits passes only with the proof that the backup's own samples are all
    padded (_padded_copy_problems; audit round 54). A difference
    or a file either reader cannot read refuses (fail closed). (ok, "" or a note for the
    verdict | the refusal)."""
    old_layout = _tiff_sample_layout(old_path)
    new_layout = _tiff_sample_layout(new_path)
    if _layout_is_float(old_layout) or _layout_is_float(new_layout):
        # audit round 49 (round 46's m2): the float check before the gate had no verdict when
        # tiffraw could not read the pair and exiftool's first reading failed; these readings
        # are the gate's own, and a float page is refused here too
        return False, _FLOAT_REFUSAL
    # The layout stays here: magick can write a neutral RGB page as one gray channel and keep
    # every pixel equal through its own decode (round 28); the tags carry no trace of it.
    layout_diff = _sample_layout_diff(old_layout, new_layout, pages=list(pairs), compare_bits=False)
    if layout_diff:
        return False, f"SAMPLE_LAYOUT_MISMATCH ({layout_diff})"
    assert old_layout is not None and new_layout is not None
    padded = _is_padded_copy(old_layout, new_layout, pairs)
    if not padded:
        layout_diff = _sample_layout_diff(old_layout, new_layout, pages=list(pairs))
        if layout_diff:
            return False, f"SAMPLE_LAYOUT_MISMATCH ({layout_diff})"
    timeout = _work_timeout(60, old_path, new_path)
    try:
        diff = tw.tiff_metadata_diff(str(old_path), str(new_path), thumb_page=thumb_page,
                                     may_change=tw.PADDED_MAY_CHANGE if padded else frozenset(),
                                     timeout=timeout)
    except Exception as e:      # a refusal, never a pass
        diff = [f"the metadata cannot be read ({tw.one_line(str(e))[:200]})"]
    else:
        # What the copy ADDS is asked also when it lost or changed something (audit round 44,
        # fix pass B-1): Restore replaces only a copy whose every difference is a loss, and an
        # addition the gate did not look for let a catalogue's keywords ride along with a loss.
        try:
            diff += _copy_additions(old_path, new_path, pairs, timeout)
        except Exception as e:  # a refusal, never a pass -- and never a loss
            diff.append(f"the metadata cannot be read ({tw.one_line(str(e))[:200]})")
    if padded:
        diff = _padded_copy_problems(old_path, new_path, old_layout, pairs) + diff
    if diff:
        return False, _metadata_refusal(diff)
    return True, ", padded 16 -> 8-bit" if padded else ""


def _which_cannot_be_opened(old_path: Path, new_path: Path) -> str:
    """Which file of a purge pair cannot be opened, and why (tw.open_problem), for the verdict;
    "" when both open."""
    for label, path in (("the backup", old_path), ("the copy", new_path)):
        why = tw.open_problem(path)
        if why:
            return f": {label} cannot be opened, {why}"
    return ""


@_scoped_magick_aliases
def _compare_tiff_metadata(old_path: Path, new_path: Path) -> tuple[bool, str]:
    """The gate of Delete OLD_TIFFs (it authorises deleting the backup `old_path`) and of
    Restore's compressed twin: (match, details). Dimensions, page count, every page's pixels
    (RMSE through magick, _pages_identical), then the sample layout and the tags
    (_metadata_gate: tw.tiff_metadata_diff, the one metadata gate of the toolkit -- audit
    round 40, the plan's R3b; it replaced the wizard's own presence checks, which never saw a
    private tag, an EXIF value or a maker note) and what the copy adds (_copy_additions). A
    thumbnail page added, removed or regenerated is excused only next to page 0, the one image
    page a --generate-thumbnail output has, and never when every page kept its pixels (each
    page is then judged with its own tags); a removed one only when it held nothing of its own
    (_removed_thumbnail_losses). Strict (owner's decision 4 of 07/12/2026): a copy that lost a tag does not
    match, whoever wrote it -- docs/known_issues.md lists the versions that did. A backup whose
    Deflate strips do not inflate never matches (audit round 45, D-3): libtiff reads a flipped
    bit without a word, and the pixels it gives can equal a copy made from them."""

    # The backup first (audit round 45, D-3): a damaged one is not the original any more, and
    # nothing here may let it go or put it back. What tiffraw cannot read is judged below.
    try:
        tw.tiffraw.check_deflate(str(old_path))
    except tw.tiffraw.TiffDamaged as e:
        return False, f"{_BACKUP_DAMAGED} (the backup is damaged: {e} - both kept)"
    except (tw.tiffraw.TiffRawError, OSError):     # cannot read: the gate below decides
        pass

    # A float page (audit round 46, D-2; owner's answer Q10): magick's compare decodes both
    # through its own float and calls a copy whose samples moved by one unit identical -- the
    # pixel compare cannot prove floating-point values, so it never lets a backup go.
    # Unreadable by both readers is no verdict here: every match below goes through
    # _metadata_gate, which reads both layouts and refuses one it cannot read.
    for path in (old_path, new_path):
        has_float = tw.tiff_has_float_page(str(path))
        if has_float is None:                          # tiffraw cannot read it: exiftool's layout
            has_float = _layout_is_float(_tiff_sample_layout(path))
        if has_float:
            return False, _FLOAT_REFUSAL

    old_w, old_h = _tiff_dimensions(old_path)
    new_w, new_h = _tiff_dimensions(new_path)

    if old_w is None or new_w is None:
        return False, "magick identify failed" + _which_cannot_be_opened(old_path, new_path)

    if old_w != new_w or old_h != new_h:
        return False, f"DIMENSION_MISMATCH {old_w}x{old_h} vs {new_w}x{new_h}"

    # Page-count check: RMSE below only compares page [0], so a lost extra page must block the
    # purge. This gate authorises permanent deletion, so an unreadable count fails CLOSED --
    # skipping the check on None let a page-losing conversion pass on nothing but page-0 RMSE.
    old_pages = _tiff_page_count(old_path)
    new_pages = _tiff_page_count(new_path)
    if old_pages is None or new_pages is None:
        return False, ("page count unreadable (cannot verify pages were preserved)"
                       + _which_cannot_be_opened(old_path, new_path))
    # Before any compare: of these files they see nothing (audit round 55).
    wrong_copy = _wrong_copy_refusal(old_path, new_path)
    if wrong_copy:
        return False, wrong_copy
    # A differing page count is still a refusal by default -- it is decided below, together
    # with the one exception (a thumbnail page added or regenerated), so that the exception
    # cannot be reached without reading the page layout of BOTH files.

    # Every page is compared pairwise. `magick compare A B` on multi-page files pairs
    # pages across the two lists and returns garbage RMSE (~27% for identical data), so
    # a single whole-file compare cannot be trusted; comparing only [0] would miss a
    # corrupted extra page. This gate authorises permanent deletion, so any page that
    # differs (or cannot be compared) blocks the purge.
    if old_pages == new_pages:
        strict_ok, strict_detail = _pages_identical(old_path, new_path, [(i, i) for i in range(old_pages)])
        if strict_ok:
            meta_ok, meta_detail = _metadata_gate(old_path, new_path,
                                                  [(i, i) for i in range(old_pages)], False)
            if meta_ok:
                return True, f"IDENTICAL ({old_w}x{old_h}, {old_pages} page(s){meta_detail})"
            # Every page's pixels are equal: nothing was regenerated, every page was judged with
            # its own tags, and a loss on a preview page keeps the backup (checker B-1 of round
            # 40: falling to the thumbnail rule below compared page 0 alone and let a copy
            # v3.3.0 wrote, without its preview page's 35244, delete the backup).
            return False, meta_detail
    else:
        strict_ok, strict_detail = False, f"PAGE_COUNT_MISMATCH {old_pages} vs {new_pages}"

    # One difference is EXPECTED and safe: --generate-thumbnail adds a thumbnail page, or
    # replaces the one the source had with a freshly generated one at another size. Judged
    # strictly, every file in a folder compressed with thumbnails came back MISMATCH
    # ("PAGE_COUNT_MISMATCH 1 vs 2", "PIXEL_DIFF page 1"), so the backups could never be
    # purged and the user was told a perfectly good archive did not match.
    #
    # Compare the IMAGE pages instead -- the thumbnail is derived data, and page 0 (the
    # image the backup exists for) still has to be pixel-identical. Anything else keeps the
    # strict verdict, and an unreadable page layout keeps it too: in doubt, do not delete.
    old_geo = _tiff_page_geometry(old_path)
    new_geo = _tiff_page_geometry(new_path)
    if (old_geo is None or new_geo is None
            or len(old_geo) != old_pages or len(new_geo) != new_pages):
        return False, strict_detail

    try:
        old_structure = tw.tiffraw.read_structure(str(old_path))
    except tw.tiffraw.TiffRawError:
        old_structure = None                # the marked rule alone: in doubt, keep
    old_img = _image_page_indices(old_geo, old_structure)
    new_img = _image_page_indices(new_geo)
    if not old_img or len(old_img) != len(new_img):
        return False, strict_detail
    if len(old_img) == old_pages and len(new_img) == new_pages:
        # No thumbnail on either side -- nothing to excuse, the strict verdict stands.
        return False, strict_detail
    if old_img != [0] or new_img != [0]:
        # Audit round 40: compress writes a thumbnail only next to page 0 and drops every other
        # page that is not one (tw.thumbnail_safe_source); the metadata gate with a thumbnail
        # page compares page 0 alone. Another image page next to a thumbnail is not excused.
        return False, strict_detail

    img_ok, _img_detail = _pages_identical(old_path, new_path, list(zip(old_img, new_img)))
    if not img_ok:
        return False, strict_detail

    lost: List[str] = []
    if old_pages > 1:
        # A thumbnail page removed or regenerated: excused only when it held nothing but what a
        # thumbnail page is made of (checker M-1, owner's decision 4 -- what it held is lost
        # otherwise). Regenerated too since audit round 45: a copy compress wrote before
        # 3.4.0-dev11 replaced a REDUCEDIMAGE preview holding a scanner's 35244 by its own
        # thumbnail, page count equal, and this gate deleted the only copy of the 35244.
        how = ("a thumbnail page the copy does not have" if new_pages < old_pages
               else "a thumbnail page the copy regenerated")
        try:
            lost = _removed_thumbnail_losses(old_path, range(1, old_pages), how)
        except Exception as e:  # a refusal, never a pass
            return False, _metadata_refusal([f"the tags cannot be read ({tw.one_line(str(e))[:200]})"])

    meta_ok, meta_detail = _metadata_gate(old_path, new_path, [(0, 0)], True)
    if lost:
        # Page 0 is judged too, and its differences are named with the losses (audit round 44,
        # fix pass B-1): Restore replaces only a copy that lost something and was not edited.
        if meta_ok:
            page0: List[str] = []
        elif isinstance(meta_detail, _Mismatch):
            page0 = list(meta_detail.differences)
        else:
            page0 = [meta_detail]
        return False, _metadata_refusal(lost + page0)
    if not meta_ok:
        return False, meta_detail

    if new_pages > old_pages:
        note = "thumbnail added"
    elif new_pages < old_pages:
        note = "thumbnail removed"
    else:
        note = "thumbnail regenerated"
    return True, f"IDENTICAL ({old_w}x{old_h}, {len(old_img)} image page(s), {note}{meta_detail})"


class _Unchecked(Exception):
    """A file Diagnose cannot give a verdict on, in words for its line: an error, never cached."""


#: Files whose samples are read at the same time, whatever the workers asked: more bring nothing,
#: the disk and Python set the pace (measured on an SSD and on a hard disk).
_SAMPLE_READERS = threading.BoundedSemaphore(4)
#: A file with more pages than this that only ImageMagick can read is not judged: one process per
#: page, and a photo has three.
_MAGICK_PAGES = 64


def _depth_by_magick(path: Path) -> str:
    """What ImageMagick says of a file that is no TIFF (a JPEG named .tif): its bit depth."""
    try:
        result = _run_captured(["magick", "identify", "-ping", "-format", "%z\n", *_magick_plain(path)],
                               _work_timeout(30, path), text=True)
        depth = (result.stdout or "").split()
        if result.returncode == 0 and depth:
            return f"{depth[0]}-bit, and no TIFF"
        err = result.stderr.strip() if result.stderr else ""
    except FileNotFoundError:
        err = "ImageMagick not found (magick command missing)"
    except Exception as e:
        err = str(e)
    raise _Unchecked(f"magick identify failed: {err}")


#: Tags whose number of values follows the depth of the samples: one table of 2 ** BitsPerSample values
#: (per channel). A 16-bit page holds 65,536 of them, where its 8-bit copy needs 256: carried byte for
#: byte, libtiff ignores the tag of the copy ("Incorrect count"), and through the MIE container exiftool
#: refuses to write it (audit round 60, the whole-series review's m3). The padded conversion refuses such
#: a file, by either route. ColorMap's 16-bit pages (palette) are refused before it (_unproven_page).
_DEPTH_SIZED_TAGS = {301: "TransferFunction", 291: "GrayResponseCurve", 320: "ColorMap"}


def _depth_sized_tag(path: Path) -> str:
    """"" or why the padded conversion refuses `path`: a 16-bit page holds a tag of _DEPTH_SIZED_TAGS,
    which no 8-bit copy can carry as it is. Raises tw.tiffraw.TiffRawError where the tags cannot be read
    (never "nothing there"). Their values are not read: 196,608 of them are more than page_numbers reads."""
    depths = tw.tiffraw.page_numbers(str(path), (258,))
    for i, tags in enumerate(tw.tiffraw.page_tags(str(path), tuple(_DEPTH_SIZED_TAGS))):
        if i >= len(depths) or set(depths[i].get(258, [1])) != {16}:
            continue
        for code, name in _DEPTH_SIZED_TAGS.items():
            if tags.get(code, (0, 0))[1]:
                return f"{'' if i == 0 else f'page {i}: '}its {name} cannot be carried to 8 bits"
    return ""


def _layout_to_convert(path: Path) -> Tuple[List[Dict], str]:
    """(the sample layout of a padded file, "" or why the padded conversion refuses it:
    _unproven_page, the conversion's own question, asked without the decode: Diagnose writes nothing,
    and the conversion asks it again with it; audit round 60). Samples that are padded are no promise
    that ImageMagick reads or writes them right."""
    why = tw.open_problem(path)
    if why:
        raise _Unchecked(f"cannot be opened: {why}")
    layout = _tiff_sample_layout(path)
    if layout is None:
        raise _Unchecked("ERROR: the sample layout cannot be read")
    why = _unproven_page(path, layout, decode=False)
    if why.startswith(_PAGES_UNREAD):
        raise _Unchecked(f"ERROR: {why}")
    return layout, why


def _page_by_magick(path: Path, i: int, scan, layout: List[Dict],
                    budget: Optional["_MemoryBudget"]) -> str:
    """"padded" or "real" for page `i`, which tw.tiffraw.sample_scan cannot settle: ImageMagick
    decodes that page once, by the plain name of the file -- no alias, no copy, no file written --,
    and compares the colour and the extra samples apart (_page_is_padded). With `budget` the step
    waits until its memory fits; the size is the one sample_scan read. Of a name with [ ]
    ImageMagick reads every page and drops the others."""
    if i >= len(layout):
        raise _Unchecked(f"ERROR: page {i} cannot be read")
    read = scan if tw.magick_input(str(path), i).is_pattern else [scan[i]]
    held = (budget.acquire(sum(p.width * p.height for p in read) * tw.COMPARE_BYTES_PER_PIXEL)
            if budget else 0)
    try:
        padded = _page_is_padded(path, i, _page_is_compared_twice(layout[i]),
                                 _work_timeout(2 * CONVERT_TIMEOUT_S + COMPARE_TIMEOUT_S, path))
    except FileNotFoundError:
        raise _Unchecked("ERROR: ImageMagick not found (magick command missing)") from None
    except subprocess.TimeoutExpired:
        raise _Unchecked("ERROR: timeout during comparison") from None
    except tw.ToolError as e:
        raise _Unchecked(f"ERROR: {tw.one_line(str(e))}") from None
    finally:
        if budget:
            budget.release(held)
    if padded is None:
        raise _Unchecked(f"ERROR: ImageMagick could not read page {i}")
    return "padded" if padded else "real"


def _pages_text(pages: List[int]) -> str:
    """`page 2`, `pages 0 and 2`, `pages 0, 1, 2 and 38 more`."""
    if len(pages) == 1:
        return f"page {pages[0]}"
    if len(pages) > 6:
        return f"pages {', '.join(map(str, pages[:5]))} and {len(pages) - 5} more"
    return f"pages {', '.join(map(str, pages[:-1]))} and {pages[-1]}"


def _file_verdict(path: Path, budget: Optional["_MemoryBudget"]) -> Tuple[str, str, Tuple[str, ...]]:
    """(status, detail, the verdict of each page) of one TIFF, from its pages:
    padded    every 16-bit page is proven padded, and the conversion would write it right: the one
              status that is offered for conversion
    refused   the same samples, but the conversion refuses the file; or a page that only ImageMagick
              could judge and that it reads wrong; or one whose header does not fit its samples
    partly    a page is padded and another holds real 16-bit data
    real      no page is padded
    other     no page has 16-bit whole-number samples
    Raises _Unchecked where no verdict can be given."""
    try:
        with _SAMPLE_READERS:
            scan = tw.tiffraw.sample_scan(tw.long_path(tw.full_path(str(path))), _stopping)
    except tw.tiffraw.TiffDamaged as e:
        raise _Unchecked(f"ERROR: damaged, {e}") from None
    except tw.tiffraw.TiffRawError as e:
        why = tw.open_problem(path)
        raise _Unchecked(f"cannot be opened: {why}" if why else
                         f"ERROR: {_PAGES_UNREAD} ({tw.one_line(str(e))[:200]})") from None
    if not scan:
        return "other", _depth_by_magick(path), ()
    pages = [p.verdict for p in scan]
    open_ = [i for i, v in enumerate(pages) if v in ("candidate", "unread", "unfit")]
    refusal = ""
    if "unfit" in pages:        # never ImageMagick: it goes by the same header (audit round 56, m4)
        i = pages.index("unfit")
        refusal = f"page {i} does not fit its samples: {scan[i].why}"
    elif len(open_) > _MAGICK_PAGES:
        refusal = f"only ImageMagick can read {len(open_)} of its pages"
    elif open_ or ("padded" in pages and not {"real", "lowzero"} & set(pages)):
        layout, refusal = _layout_to_convert(path)
        for i in open_ if not refusal else ():
            pages[i] = _page_by_magick(path, i, scan, layout, budget)
    padded = [i for i, v in enumerate(pages) if v == "padded"]
    real = [i for i, v in enumerate(pages) if v in ("real", "lowzero")]
    if not padded and not real and not open_:
        why = scan[0].why
        return "other", why if why.startswith("16-bit") else f"{why} (not 16-bit)", tuple(pages)
    if real:
        detail = (f"partly padded: {_pages_text(padded)} padded, {_pages_text(real)} real 16-bit"
                  if padded else "real 16-bit")
        zero = [i for i in real if pages[i] == "lowzero"]
        if zero:
            detail += f" (the low byte of every sample of {_pages_text(zero)} is 0)"
        if refusal:         # a page ImageMagick reads wrong, next to one that is settled
            detail += f"; {_pages_text(open_)} not judged: {refusal}"
        return "partly" if padded else "real", detail, tuple(pages)
    if not refusal:
        # the conversion's own question (_prove_padded), asked of a file proven padded alone: a real
        # photo with a TransferFunction is "real 16-bit" (audit round 60)
        try:
            refusal = _depth_sized_tag(path)
        except tw.tiffraw.TiffRawError as e:
            raise _Unchecked(f"ERROR: {_PAGES_UNREAD} ({tw.one_line(str(e))[:200]})") from None
        open_ = []
    if refusal:
        return ("refused", ("not judged: " if open_ else "padded, but not converted: ") + refusal,
                tuple(pages))
    return "padded", "padded 8-bit", tuple(pages)


def _diagnose_file(path: Path, budget: Optional["_MemoryBudget"] = None) -> "DiagnoseResult":
    """Does this TIFF hold real 16-bit data, or 8-bit data stretched to 16 (padded)? Every page of
    it, from the samples the file stores (tw.tiffraw.sample_scan, audit round 55b): a real photo
    answers after its first 64 KiB, and ImageMagick is started only for a page stored in a way that
    is not read there. Nothing is written, and no tool starts for an ordinary real photo.

    Until 3.4.0-dev21 page 0 alone went through `magick compare` with its 8-bit round trip: 2 to 6
    GB and 3 to 8 s per photo, a copy of it in %TEMP% before round 52, the colour under alpha 0 and
    every other page unseen."""
    t0 = time.time()
    try:
        result = DiagnoseResult(path, *_file_verdict(path, budget))
    except _Unchecked as e:
        result = DiagnoseResult(path, "error", str(e))
    if DEBUG_TIMING:
        print(f"[DEBUG] {path.name} | check: {time.time() - t0:.2f}s")
    return result


def _split_semicolons(value: Optional[str]) -> List[str]:
    return [v.strip() for v in (value or "").split(";") if v.strip()]


def _scope_parts(scope: Optional[str]) -> List[str]:
    """`_EXPORT/TIFF16` (either slash) -> ["_export", "tiff16"]."""
    return [p.lower() for p in re.split(r"[\\/]+", (scope or "").strip()) if p]


def _is_temp_file_name(name: str) -> bool:
    """A staged file or a temp sibling of this toolkit, by its name, as the backends leave them out:
    since audit round 56 the padded conversion writes next to the photos. Not one whose id is digits
    only: that is a photo with a date in front (tw.sweep_leftovers, condition 6)."""
    return tw.is_leftover_name(name)


def _diagnose_targets(roots, scope: str = "", skip_names: str = "",
                      leftovers: Optional[List[Path]] = None) -> List[Path]:
    """The TIFFs Diagnose checks under `roots`, sorted.

    Folders holding this toolkit's own output are skipped below each root (see
    _is_tool_output_path). `scope` narrows the search to files whose folder path
    contains those folder names one after the other, case-insensitive:
    `_EXPORT/TIFF16` keeps `<root>/2025/Shoot/_EXPORT/TIFF16/a.tif` and everything
    below it -- and everything under a root that already is such a folder. A name in
    the scope is exempt from the tool-output skip: the export marker is one of those
    names, and a scope that names it must be able to enter it. The temporary files of this
    toolkit are left out, and named, each of them (_is_temp_file_name); `leftovers`, when given,
    gets them (_sweep_beside_photos).
    `skip_names` is a ';'-separated list of file-name patterns (`*NXSTUDIO*`),
    case-insensitive.
    """
    want = _scope_parts(scope)
    skip_dirs = _TOOL_OUTPUT_PARTS - set(want)
    patterns = [p.lower() for p in _split_semicolons(skip_names)]
    found: List[Path] = []
    temps: List[Path] = []
    roots = list(roots)
    # A photo library on a hard disk takes minutes to walk: report every few seconds.
    _say(f"Searching for TIFFs under {'; '.join(str(r) for r in roots)} ...", "dim")
    t0 = last = time.time()
    folders = 0
    for root in roots:
        root = Path(root)
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = [d for d in dirnames if d.lower() not in skip_dirs]
            for d in [d for d in dirnames if tw.is_odd_name(d)]:
                _warn(f"Not checked: {Path(dirpath) / d}: {_ODD_FOLDER}.")
                dirnames.remove(d)
            folders += 1
            now = time.time()
            if now - last >= 5:
                last = now
                _say(f"  {folders} folder(s) scanned, {len(found)} TIFF(s) so far "
                     f"({now - t0:.0f}s) -- {Path(dirpath).name}", "dim")
            parts = [p.lower() for p in Path(dirpath).parts]
            if want and not any(parts[i:i + len(want)] == want
                                for i in range(len(parts) - len(want) + 1)):
                continue
            for name in filenames:
                low = name.lower()
                if not tw.is_tiff_name(name):
                    continue
                if any(fnmatch.fnmatchcase(low, p) for p in patterns):
                    continue
                if _is_temp_file_name(name):
                    temps.append(Path(dirpath) / name)
                    continue
                found.append(Path(dirpath) / name)
    _say(f"  Found {len(found)} TIFF(s) in {folders} folder(s) ({time.time() - t0:.0f}s)", "dim")
    if temps:
        # every one of them (audit round 57, round 56's m3): a .tif that is no photo, which other
        # programs show, and jxl-photo would encode
        _say(f"  Left out {len(temps)} temporary file(s) of this toolkit, of a run at work now or one "
             f"that was killed:", "dim")
        for path in sorted(temps):
            _say(f"    {path}", "dim")
    if leftovers is not None:
        leftovers.extend(sorted(temps))
    return sorted(found)


def _sweep_logger(record: Optional[List[str]]):
    """The `log` of tw.report_swept and its kin in the wizard: on the screen, and into `record`, the
    lines of a Diagnose preset's report (audit round 58, round 57's m3: a preset can run unattended,
    and its report was the only record of what was deleted beside the photos, or set aside)."""
    def log(text, level=""):
        _say(f"  {text}", "yellow" if level == "WARN" else "dim")
        if record is not None:
            warn = level == "WARN" and not text.startswith("NOTE")
            record.append(f"  {'WARNING: ' if warn else ''}{text}")
    return log


def _sweep_beside_photos(photos: List[Path], leftovers: List[Path], converted=(),
                         record: Optional[List[str]] = None, run_id: str = "") -> None:
    """What a killed run left beside ANY photo Diagnose found, not only beside those this conversion
    writes (audit round 57, round 56's m3: once its photo was converted by the next run, nothing
    swept a killed run's 8-bit file, and it stayed beside the photos for good). The six conditions of
    tw.sweep_leftovers as they are -- an hour old, the photo there, another run's id, ... --, each
    photo its own source; only in the folders that hold such a file. Run where the conversion is
    on, also when nothing is padded. Not the `converted` photos: the conversion sweeps beside them
    (_sweep_before_conversion). `record`: the lines go there too (_sweep_logger). `run_id`: the
    conversion's sweep's too, so that it does not call what this one set aside an earlier run's
    (audit round 59, round 58's m3)."""
    def key(p):
        return os.path.normcase(os.path.abspath(str(p)))
    folders = {key(p.parent) for p in leftovers}
    skip = {key(p) for p in converted}
    pairs = [(str(p), str(p)) for p in photos if key(p.parent) in folders and key(p) not in skip]
    if not pairs:
        return
    tw.report_swept(_sweep_logger(record), tw.sweep_leftovers(pairs, run_id or tw.new_run_id(), False),
                    False, "next to the photos Diagnose found")


def _fmt_duration(seconds: float) -> str:
    """`45s`, `12m`, `2h05m`."""
    s = int(seconds)
    if s < 60:
        return f"{s}s"
    if s < 3600:
        return f"{s // 60}m"
    return f"{s // 3600}h{(s % 3600) // 60:02d}m"


def _display_path(path: Path, roots=None) -> str:
    """A file as the progress line shows it: from the scan root's own folder down
    (`2025/Shoot [FINAL]/_EXPORT/TIFF16/a.tif`), so same-named files in different
    sessions can be told apart. A long path keeps its first two and last three parts."""
    for r in roots or ():
        try:
            Path(path).relative_to(r)
            rel = Path(path).relative_to(Path(r).parent)
        except ValueError:
            continue
        parts = rel.parts
        if len(parts) > 5 and len(str(rel)) > 110:
            parts = parts[:2] + ("...",) + parts[-3:]
        return os.sep.join(parts)
    return str(path)


@dataclass(frozen=True)
class DiagnoseResult:
    """One file's verdict in Diagnose: checked now (_diagnose_file) or read from the cache
    (_split_cached). `status` is one of _file_verdict's, or "error"; `pages` the verdict of each page
    (tw.tiffraw.PageSamples, the ones ImageMagick settled included)."""
    path: Path
    status: str
    detail: str
    pages: Tuple[str, ...] = ()


def _diagnose_pool(tiff_files: List[Path], workers: int, on_result=None, roots=None,
                   budget: Optional["_MemoryBudget"] = None) -> List[DiagnoseResult]:
    """Run _diagnose_file over `tiff_files` with `workers` threads, printing one line
    per file (its path below `roots`, see _display_path). Returns a DiagnoseResult per
    file, in completion order. `on_result` is called with
    each result as it arrives (the Diagnose cache saves from it). On Ctrl+C the files
    not started yet are cancelled instead of all being run first. `budget`: the memory the
    ImageMagick steps may hold together; reading the samples takes none to speak of."""
    results = []
    total = len(tiff_files)

    def show(done, r: DiagnoseResult):
        results.append(r)
        shown = "PADDED" if r.status == "padded" else r.detail
        progress = f"[{done}/{total}]"
        where = _display_path(r.path, roots)
        color = {"padded": "yellow", "partly": "yellow", "refused": "yellow",
                 "real": "dim"}.get(r.status, "red")
        _say([f"  {progress} ", (shown, color), f" {where}"])
        if on_result is not None:
            on_result(r)

    _run_pool(tiff_files, lambda f: _diagnose_file(f, budget), workers, show,
              lambda f, e: DiagnoseResult(f, "error", f"ERROR: {e}"), "checked")
    return results


#: The files Diagnose names besides the padded ones: the title, and which results.
_NAMED_VERDICTS: Tuple[Tuple[str, Any], ...] = (
    ("Partly padded (some pages hold real 16-bit data: never converted)",
     lambda r: r.status == "partly"),
    ("Padded or not judged, and never converted (the conversion refuses them)",
     lambda r: r.status == "refused"),
    ("Real 16-bit, but the low byte of every sample is 0 (8-bit data times 256: never converted)",
     lambda r: r.status == "real" and "lowzero" in r.pages),
)


def _named_verdicts(results: List[DiagnoseResult]) -> List[Tuple[str, List[str]]]:
    """(title, a line per file) of each kind of _NAMED_VERDICTS that was found."""
    found = []
    for title, is_one in _NAMED_VERDICTS:
        lines = [f"  {r.path} -- {r.detail}" for r in results if is_one(r)]
        if lines:
            found.append((title, lines))
    return found


def _ask_line(prompt_text: str, default: str) -> str:
    """One free-text answer; '-' (the shown default when empty) means none."""
    value = _ask(prompt_text, default or "-")
    return "" if value in ("-", "none") else value


def _usable_temp_dir(path, style: str) -> Optional[Path]:
    """The temp folder `path`, made when it is missing; None -- next to each photo -- when
    no folder is given or it cannot be made (said on the screen, in `style`)."""
    if not path:
        return None
    temp_dir = Path(path)
    try:
        temp_dir.mkdir(parents=True, exist_ok=True)
    except OSError as e:
        _say(f"Cannot use temp dir {temp_dir}: {e} -- the 8-bit files are written next to the photos.", style)
        return None
    return temp_dir


def _ask_temp_dir() -> Optional[Path]:
    """Diagnose's temp folder, where the padded files it finds are converted before they
    land (the check itself writes nothing: _diagnose_file). ONE question, the
    same on both screens (v3.1 phase 6, F3/F4: the Rich screen asked yes/no and then the
    path, the plain one the path under a question that read like yes/no -- so a "y" made a
    folder named y in the current folder). A yes/no word is read as one: no = none, yes = asked
    for the path. A relative path is made absolute and shown before it is used; None = next to each
    photo (the owner's decision, audit round 56: it was the system temp folder, which costs two
    copies on the system's SSD)."""
    answer = _ask("\nTemp folder for converting padded files (Enter = next to each photo)",
                  style="")
    if answer.lower() in _NO_WORDS:
        answer = ""
    elif answer.lower() in _YES_WORDS:
        answer = _ask("Temp folder path", style="")
    if not answer:
        return None
    # audit round 16: an unwritable/invalid temp dir raised out of the wizard.
    temp_dir = _usable_temp_dir(os.path.abspath(answer), "red")
    if temp_dir is not None:
        _say(f"Using temp dir: {temp_dir}", "dim")
    return temp_dir


def run_diagnose_tiffs(cfg: "ConfigManager") -> bool:
    """
    Workflow 7: Diagnose 16-bit TIFFs.
    Check if TIFFs marked as 16-bit are real 16-bit data or padded 8-bit, in parallel; the
    padded ones can then be converted to 8-bit ZIP (through the temp folder asked here).
    """
    folder = step_folder(cfg, "Root folder to scan for TIFFs")
    if folder is None:
        return False

    scope = _ask_line("Only inside this folder path (e.g. _EXPORT/TIFF16, '-' = everywhere)", "")
    skip_names = _ask_line("Skip file names matching (';'-separated, e.g. *NXSTUDIO*, '-' = none)", "")

    # Relative to the folder the user chose (see _is_tool_output_path): testing the absolute
    # path meant an ancestor named zip/logs/_export hid every file under it, and pointing
    # the workflow AT such a folder found nothing at all.
    leftovers: List[Path] = []
    tiff_files = _diagnose_targets([folder], scope, skip_names, leftovers)

    if not tiff_files:
        _say("No TIFF files found.", "yellow")
        return True

    # the Workers answer read as everywhere else (_read_workers): it had a copy of its own
    workers = _read_workers(_ask("\nWorkers", str(cfg.config.last_workers or cfg.config.default_workers)), cfg)
    # Remember the choice like the other workflows do
    cfg.config.last_workers = workers
    cfg.save_config()

    # Until v3.1.1 a second question chose how the check's temp TIFFs were compressed; the
    # check writes none now (_diagnose_file), and a preset that still carries the answer
    # ("compress_tmp") runs as before, the answer ignored.
    temp_dir = _ask_temp_dir()

    convert_padded = _ask_yes_no("\nRepeat/preset: also convert the padded files it finds? "
                                 "(pixel-verified, originals kept in OLD_PADDED)", False, "cyan")

    settings = {"roots": [os.path.abspath(str(folder))], "scope": scope, "skip_names": skip_names,
                "workers": workers, "temp_dir": str(temp_dir) if temp_dir else None,
                "convert_padded": convert_padded}
    _save_last_run(cfg, "diagnose", _diagnose_label(settings), None, diagnose=settings)

    # Same cache as the Diagnose preset: a file already checked and unchanged since is not
    # checked again, so converting what a preset found does not re-read the whole library.
    # The conversion re-verifies every file's pixels itself (_padded_pixels_status).
    cache = _load_diagnose_cache() if DIAGNOSE_CACHE else {}
    results, todo, keys = _split_cached(tiff_files, cache)
    if results:
        _say(f"{len(results)} TIFF(s) unchanged since they were last checked -- verdict reused", "dim")

    total_start = time.time() if DEBUG_TIMING else None
    if todo:
        results += _diagnose_check(todo, keys, cache, workers, [folder])
    statuses = [r.status for r in results]
    padded_files = [r.path for r in results if r.status == "padded"]
    padded_count = len(padded_files)
    real_count = statuses.count("real")
    other_count = statuses.count("other")
    error_count = statuses.count("error")

    _say("\nResults:", "bold")
    rows = [["Real 16-bit", str(real_count)],
            [("Padded 8-bit (stretched)", "yellow"), str(padded_count)] if padded_count
            else ["Padded 8-bit", "0"]]
    if "partly" in statuses:
        rows.append([("Partly padded", "yellow"), str(statuses.count("partly"))])
    if "refused" in statuses:
        rows.append([("Padded or not judged, not converted", "yellow"), str(statuses.count("refused"))])
    if other_count > 0:
        rows.append([("Other bit depth", "magenta"), str(other_count)])
    if error_count > 0:
        rows.append([("Errors/Failed", "red"), str(error_count)])
    _table([{"name": "Type", "style": "cyan"}, {"name": "Count", "style": "green"}], rows,
           box=BOX_SIMPLE)

    for title, lines in _named_verdicts(sorted(results, key=lambda r: str(r.path))):
        _say(f"\n{title}:", "yellow")
        for line in lines:
            _say(line)

    if DEBUG_TIMING and total_start is not None:
        _say(f"\n[DEBUG] Total time: {time.time() - total_start:.2f}s", "dim")

    if padded_count > 0:
        _say(f"\nWarning: {padded_count} file(s) are padded 8-bit (converted from 8-bit to 16-bit "
             f"without adding real data).", "yellow")
        if _ask_yes_no("\nCompress padded files to 8-bit ZIP?", False, "cyan"):
            _say(f"Compressing {len(padded_files)} file(s)...", "cyan")
            sweep_id = tw.new_run_id()      # both sweeps: one run (audit round 59)
            _sweep_beside_photos(tiff_files, leftovers, padded_files, None, sweep_id)
            _compress_padded_files(padded_files, temp_dir, workers, cfg, None, sweep_id)

    return True


def _diagnose_label(settings: Dict) -> str:
    roots = settings.get("roots") or []
    where = truncate_path(Path(roots[0]), 50) if len(roots) == 1 else f"{len(roots)} folders"
    label = f"Diagnose TIFFs -- {settings.get('scope') or 'all folders'}"
    if settings.get("skip_names"):
        label += f", skip {settings['skip_names']}"
    return f"{label} -- {where} " + ("[converts padded]" if settings.get("convert_padded")
                                      else "[report only]")


def _diagnose_cache_path() -> Path:
    return _config_base() / ".convert_tiff_diagnose_cache.json"


def _file_key(path: Path) -> Optional[Tuple[str, int, int]]:
    try:
        st = path.stat()
    except OSError:
        return None
    return os.path.normcase(os.path.abspath(path)), st.st_size, st.st_mtime_ns


def _load_diagnose_cache() -> Dict:
    try:
        with open(_diagnose_cache_path(), encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_diagnose_cache(cache: Dict) -> None:
    """The cache through the config's own writer (a temp file, then one replacing rename): a
    save that fails leaves the old file whole, and is a warning, never a stop. Until v3.3 it
    had its own temp file and the wizard's one os.replace outside tw.move_file_replacing."""
    path = _diagnose_cache_path()
    try:
        _write_json_file(path, cache, ".convert_tiff_diagnose_cache.", indent=None)
    except OSError as e:
        _say(f"WARNING: could not save the Diagnose cache {path}: {e}", "yellow")


#: Seconds between two writes of the cache during a Diagnose run. The whole file is written each
#: time: every 25 results was the largest write of a run once a check took milliseconds (12.9 GB
#: for 50,000 files).
_CACHE_SAVE_S = 30.0
#: The entries of the cache: 2 = every page judged from its samples (audit round 55b). Older ones
#: judged page 0 with ImageMagick, and are checked again.
_CACHE_FORMAT = 2
#: The verdicts worth remembering. Not "refused": what the conversion refuses changes with the
#: version, and those files are rare.
_CACHED_STATUSES = ("real", "padded", "partly", "other")


def _split_cached(files: List[Path], cache: Dict) -> Tuple[List[DiagnoseResult], List[Path], Dict]:
    """(results already known, files to check, {file: key}). A cached verdict counts only
    while the file keeps the size and modification time it had when checked. It spares work and
    authorises nothing: the conversion proves each file itself."""
    cached, todo, keys = [], [], {}
    for f in files:
        key = _file_key(f)
        keys[f] = key
        hit = cache.get(key[0]) if key else None
        if (key is not None and isinstance(hit, dict) and hit.get("v") == _CACHE_FORMAT
                and hit.get("size") == key[1] and hit.get("mtime_ns") == key[2]
                and hit.get("status") in _CACHED_STATUSES and isinstance(hit.get("pages"), list)):
            cached.append(DiagnoseResult(f, hit["status"], str(hit.get("detail") or ""),
                                         tuple(map(str, hit["pages"]))))
        else:
            todo.append(f)
    return cached, todo, keys


def _check_with_cache(todo: List[Path], keys: Dict, cache: Dict, workers: int, roots=None,
                      budget=None) -> List[DiagnoseResult]:
    """_diagnose_pool over `todo`, recording each verdict in `cache` and writing the
    cache every _CACHE_SAVE_S seconds and once more at the end -- also when the
    run is interrupted -- so a stopped run keeps what it already checked."""
    unsaved, saved_at = False, time.monotonic()

    def record(result: DiagnoseResult):
        nonlocal unsaved, saved_at
        key = keys.get(result.path)
        if key and result.status in _CACHED_STATUSES:
            cache[key[0]] = {"v": _CACHE_FORMAT, "size": key[1], "mtime_ns": key[2],
                             "status": result.status, "detail": result.detail,
                             "pages": list(result.pages)}
            unsaved = True
        if unsaved and time.monotonic() - saved_at >= _CACHE_SAVE_S:
            _save_diagnose_cache(cache)
            unsaved, saved_at = False, time.monotonic()

    try:
        return _diagnose_pool(todo, workers, on_result=record, roots=roots, budget=budget)
    finally:
        if unsaved:
            _save_diagnose_cache(cache)


def _diagnose_check(todo: List[Path], keys: Dict, cache: Dict, workers: int,
                    roots) -> List[DiagnoseResult]:
    """The files the cache could not answer, checked: each verdict kept in the cache as it
    comes in (_check_with_cache), or the pool alone with DIAGNOSE_CACHE off. Workflow 7 and
    a Diagnose preset both check through here. The check writes no file, so it needs
    no temp folder. The sizes of the files are not read first (audit round 55b: exiftool opened
    every one of them): only the few ImageMagick steps reserve memory, each its own."""
    avail = _available_memory_bytes()[0] if WORKER_MEMORY_FRACTION > 0 else None
    budget = _MemoryBudget(int(avail * WORKER_MEMORY_FRACTION)) if avail is not None else None
    _say(f"\nDiagnosing {len(todo)} TIFF file(s) with {workers} workers...", "cyan")
    if DIAGNOSE_CACHE:
        return _check_with_cache(todo, keys, cache, workers, roots=roots, budget=budget)
    return _diagnose_pool(todo, workers, roots=roots, budget=budget)


def _run_diagnose_journal(cfg, entry: Dict, title: str, unattended: bool = False,
                          dry_run: bool = False) -> int:
    """A Diagnose repeat/preset: re-scan the saved roots and REPORT the padded files.

    Converts them only when the preset was saved with `convert_padded` (asked in
    workflow 7, default no): the same _compress_padded_files as the menu, which
    verifies every file's pixels and keeps the original in OLD_PADDED/. Files whose verdict is cached (DIAGNOSE_CACHE)
    and whose size and modification time did not change are not checked again. The
    report goes to Logs/convert_tiff/diagnose_<timestamp>.log under the current
    folder. 0 = ran, 1 = a root is
    missing, the run was cancelled, or a file could not be checked."""
    d = entry["diagnose"]
    roots = [Path(r) for r in d.get("roots") or []]
    gone = [r for r in roots if not r.is_dir()]
    if gone:
        _say(f"Diagnose root is gone: {'; '.join(str(r) for r in gone)}", "red")
        return 1

    leftovers: List[Path] = []
    files = _diagnose_targets(roots, d.get("scope") or "", d.get("skip_names") or "", leftovers)
    cache = _load_diagnose_cache() if DIAGNOSE_CACHE else {}
    cached, todo, keys = _split_cached(files, cache)

    _say(f"\n{title}", "bold cyan")
    _say(f"  {entry.get('label') or ''}")
    _say(f"  saved {entry.get('time')}", "dim")
    _say(f"  {len(files)} TIFF(s): {len(todo)} to check, {len(cached)} unchanged since "
         f"they were last checked")
    # audit round 28: only the boolean the wizard saves turns conversion on -- "false",
    # "no" or 0 in an edited preset used to convert by truthiness.
    convert = d.get("convert_padded") is True
    if convert:
        _say("Padded files found are converted to 8-bit ZIP after the check -- each one "
             "pixel-verified, the original kept in OLD_PADDED\\.", "yellow")
    else:
        _say("Report only: padded files are listed, never converted (convert them from "
             "workflow 7 in the menu).", "yellow")
    if dry_run:
        _say("--dry-run: nothing checked.", "yellow")
        return 0
    if not unattended:
        if not _ask_yes_no("Run it now?", False):
            _say("Cancelled.", "dim")
            return 1

    results = list(cached)
    conv_failed = []
    workers = clamp_workers(d.get("workers") or cfg.config.default_workers,
                            cfg.config.default_workers)
    if todo:
        # the check writes nothing: the saved temp folder is the conversion's (below), and
        # the temp-compression answer of a preset saved before v3.1.1 is ignored
        results += _diagnose_check(todo, keys, cache, workers, roots)

    results.sort(key=lambda r: str(r.path))
    by_status: Dict[str, List[Tuple[Path, str]]] = {
        status: [(r.path, r.detail) for r in results if r.status == status]
        for status in ("padded", "partly", "refused", "real", "other", "error")}

    lines = [f"{title} -- {time.strftime('%Y-%m-%d %H:%M:%S')}",
             entry.get("label") or "",
             f"Roots: {'; '.join(str(r) for r in roots)}",
             f"Scope: {d.get('scope') or '(all folders)'} | Skip names: {d.get('skip_names') or '(none)'}",
             f"Checked now: {len(todo)} | unchanged (cached): {len(cached)}",
             "",
             f"Real 16-bit: {len(by_status['real'])}",
             f"Padded 8-bit: {len(by_status['padded'])}",
             *([f"Partly padded: {len(by_status['partly'])}"] if by_status["partly"] else []),
             *([f"Padded or not judged, not converted: {len(by_status['refused'])}"]
               if by_status["refused"] else []),
             f"Other bit depth: {len(by_status['other'])}",
             f"Errors: {len(by_status['error'])}"]
    swept: List[str] = []           # what the sweeps say, for the report too (audit round 58)
    sweep_id = tw.new_run_id()              # both sweeps: one run (audit round 59, round 58's m3)
    if convert:
        _sweep_beside_photos(files, leftovers, [f for f, _ in by_status["padded"]], swept, sweep_id)
    if convert and by_status["padded"]:
        padded = [f for f, _ in by_status["padded"]]
        _say(f"\nConverting {len(padded)} padded file(s) to 8-bit ZIP...", "cyan")
        # audit round 28: the check phase falls back to the system temp when the saved
        # temp_dir cannot be made; this phase re-read the saved value and ended in a
        # traceback. No folder saved, or none that can be made: next to the photos.
        temp_dir = _usable_temp_dir(d.get("temp_dir"), "yellow")
        done = _compress_padded_files(padded, temp_dir, workers, cfg, record=swept, sweep_id=sweep_id)
        n = (done or {}).get("converted", 0) if isinstance(done, dict) else 0
        conv_failed = list((done or {}).get("failed", [])) if isinstance(done, dict) else []
        lines.insert(lines.index(f"Errors: {len(by_status['error'])}") + 1,
                     f"Converted to 8-bit now: {n} of {len(padded)} (originals in OLD_PADDED\\; "
                     f"the rest were kept -- see the lines above)")
        if conv_failed:
            # audit round 28: a failed conversion used to exit 0 and the log never said
            # which file it was.
            lines += ["", "Conversion FAILED (no photo replaced; each line says what was kept):"]
            lines += [f"  {f} -- {why}" for f, why in conv_failed]
    if swept:
        lines += ["", "Swept before the conversion (old temporary files named like this toolkit's):",
                  *swept]
    if by_status["padded"]:
        lines += ["", "Padded 8-bit (16-bit files holding 8-bit data):"]
        lines += [f"  {f}" for f, _ in by_status["padded"]]
    for named, files_of_it in _named_verdicts(results):
        lines += ["", f"{named}:", *files_of_it]
    if by_status["error"]:
        lines += ["", "Could not be checked:"]
        lines += [f"  {f} -- {detail}" for f, detail in by_status["error"]]

    print()
    for line in lines:
        print(line)
    try:
        # Logs\ of the current folder, like the backends' own logs.
        log_dir = Path.cwd() / "Logs" / "convert_tiff"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"diagnose_{time.strftime('%Y%m%d_%H%M%S')}.log"
        with open(log_path, "w", encoding="utf-8") as f:
            f.write(f"{TOOLKIT_NAME} {TOOLKIT_VERSION}\n")
            f.write("\n".join(lines) + "\n")
        print(f"\nReport: {log_path}")
    except OSError as e:
        _say(f"WARNING: could not write the report: {e}", "yellow")
    return 1 if (by_status["error"] or conv_failed) else 0


def _tiff_page_count(path) -> Optional[int]:
    """Number of IFDs in a TIFF, or None when it cannot be read (never a silent 0).

    `%n` prints once per frame, so "%n\\n" plus the first line is the only reliable form."""
    try:
        r = _run_captured(
            ["magick", "identify", "-ping", "-format", "%n\n", *_magick_plain(path)],
            _work_timeout(30, path), text=True,
        )
        if r.returncode != 0 or not r.stdout:
            return None
        return int(r.stdout.splitlines()[0].strip())
    except Exception:
        return None


def _tiff_sample_layout(path) -> Optional[List[Dict]]:
    """Per-page sample layout of a TIFF, or None when it cannot be read (fail closed).

    audit round 28: ImageMagick's TIFF writer silently reduces a page whose every pixel has
    R=G=B (B&W film scanned or exported as RGB) to ONE gray channel -- keeping the RGB ICC
    profile -- and writes a 4-sample neutral RGB+IR scan as 2 samples, half of each row
    lost. Every pixel gate here compares through magick's own decode, where gray and
    neutral RGB are equal, so none of them could see it. Python mirror of
    tiff_sample_layout in the backends.

    One dict per main IFD (IFD0, IFD1, ... -- SubIFDs are not pages), in order:
      cls   -- "gray" (Photometric 0/1), "rgb" (2, or 6 = YCbCr, which magick writes as
               RGB), else the Photometric number as text,
      spp   -- SamplesPerPixel (absent = 1, the TIFF default),
      alpha -- the ExtraSamples values that are alpha (1 associated, 2 unassociated);
               0 (unspecified) and an absent tag are not alpha,
      bits  -- BitsPerSample as printed (absent = "1"),
      fmt   -- SampleFormat as tw.tiff_sample_layout gives it (absent = "1"; audit round 37:
               magick writes a signed int16 page as unsigned, a uint32 page as float).
    """
    try:
        r = _run_exiftool(
            ["-a", "-G1", "-s", "-s", "-n", "-SamplesPerPixel", "-PhotometricInterpretation",
             "-ExtraSamples", "-BitsPerSample", "-SampleFormat", str(path)],
            _work_timeout(30, path), text=True,
        )
        if r.returncode != 0:
            return None
    except Exception:
        return None
    try:
        pages = tw._parse_layout(r.stdout or "", str(path))
    except tw.ToolError:
        return None
    out = []
    for text in pages:
        cls, spp, bits, fmt, alpha = text.split("/")
        if cls.startswith("p"):         # a Photometric the parser does not name: its number
            cls = cls[1:]
        if not cls:
            return None
        try:
            spp_n = int(spp.strip() or "1")
        except ValueError:
            return None
        out.append({"cls": cls, "spp": spp_n, "alpha": tuple(a for a in alpha.split(",") if a),
                    "bits": " ".join(bits.split(",")) or "1", "fmt": fmt})
    return out


def _layout_texts(layout: List[Dict]) -> List[str]:
    """A _tiff_sample_layout as the common module writes one (tw.tiff_sample_layout)."""
    return [f"{p['cls']}/{p['spp']}/{','.join(str(p['bits']).split())}/{p.get('fmt', '1')}/"
            f"{','.join(p['alpha'])}" for p in layout]


def _magick_keep_type_args(layout: Optional[List[Dict]]) -> List[str]:
    """The magick write options that stop the TIFF writer from changing the sample layout.

    tw.magick_keep_type_args decides (one rule). `-type` is a WRITE setting that applies to
    every page of the output (per-page parentheses do not scope it -- verified on 7.1.2-27),
    so it is passed only when every page wants the same one: all RGB without alpha ->
    TrueColor (a neutral RGB+IR scan keeps its 4 samples, pixel-identical), all RGB with
    alpha -> TrueColorAlpha, plus `tiff:alpha=associated` when every alpha is associated
    (magick otherwise relabels it unassociated). A mixed file (RGB page + gray IR page)
    gets nothing; the layout gate after the write refuses it if magick changed a page.
    `-define colorspace:auto-grayscale=false` does NOT stop the reduction.
    """
    if not layout:
        return []
    return tw.magick_keep_type_args(_layout_texts(layout))


def _sample_layout_diff(src: Optional[List[Dict]], dst: Optional[List[Dict]],
                        pages=None, compare_bits: bool = True) -> Optional[str]:
    """None when `dst` keeps the sample layout of `src`, else a short reason (fail closed:
    an unreadable side is a difference). `pages` = list of (src_page, dst_page) pairs to
    compare; default every page, and then the page COUNTS must match too.
    `compare_bits` is False only for the padded 16 -> 8-bit conversion; the sample format
    is compared either way (audit round 37)."""
    if src is None or dst is None:
        return "sample layout unreadable"
    if pages is None:
        if len(src) != len(dst):
            return f"{len(src)} -> {len(dst)} pages"
        pages = [(i, i) for i in range(len(src))]
    for sp, dp in pages:
        if sp >= len(src) or dp >= len(dst):
            return f"page {sp} missing"
        a, b = src[sp], dst[dp]
        keys = ("cls", "spp", "alpha", "fmt") + (("bits",) if compare_bits else ())
        for k in keys:
            if a.get(k) != b.get(k):
                return f"page {sp} {k} {a.get(k)} -> {b.get(k)}"
    return None


#: The Parameters of the conversion's xmpMM:History entry (tw.finish_written_tiff writes it, with
#: the SoftwareAgent "tiff-workflow <version> (<url>)"). The same text since v2.7: the filter of
#: docs/known_issues.md finds the files a version converted by it. No , { } [ ] | in it.
_PADDED_HISTORY = "convert_tiff: 16-bit padded -> 8-bit ZIP (pixel-identical)"


def _padded_pixels_status(orig: Path, new8: Path, layout: List[Dict]
                          ) -> Optional[Tuple[str, str]]:
    """None when EVERY page of the 8-bit rewrite holds exactly the samples of the original's
    (`layout`: the original's pages); ("pixel_mismatch", "page N") when one differs -- that page
    holds real 16-bit data; ("pixel_compare_failed", "page N") when the comparison cannot say.
    Fail closed: only a parsed 0 between two pages of one size passes.

    Audit round 54 (F1, F2): until 3.4.0-dev19 page 0 alone was compared, with its alpha on. A
    16-bit preview page was rounded to 8 bits, and so was the colour under alpha 0, and the file
    landed as "pixel-identical"."""
    timeout = _work_timeout(COMPARE_TIMEOUT_S, orig, new8)
    for i, page in enumerate(layout):
        try:
            same = _same_page_samples(orig, new8, (i, i), _page_is_compared_twice(page), timeout)
        except Exception:
            same = None
        if not same:
            return "pixel_compare_failed" if same is None else "pixel_mismatch", f"page {i}"
    return None if layout else ("pixel_compare_failed", "no page")


def _prove_padded(path: Path) -> Tuple[List[Dict], Optional[Tuple[str, Optional[str]]]]:
    """(the sample layout, None) when EVERY 16-bit page of the file, as it is now, is proven to hold
    8-bit data stretched to 16 bits; ([], (status, why)) when it is not, or cannot be said. The first
    step of the conversion (audit round 56): nothing is written, and no tool that writes is started,
    before it. The verdict of Diagnose and its cache authorise nothing.

    The proof is tw.tiffraw.sample_scan's, which reads the samples itself; ImageMagick settles only a
    page that is stored in a way not read there, and never one whose header does not fit its samples.
    One page with real 16-bit data refuses the whole file. So does a file whose pages are not all
    counted alike -- by the scan, by a strict reading of the directories (a chain that breaks ends
    the scan without a word) and by ImageMagick, which writes the copy."""
    def no(status: str, why: Optional[str] = None):
        return [], (status, why)
    cannot = tw.open_problem(path)
    if cannot:
        return no("page_layout_unreadable", cannot)
    try:
        scan = tw.tiffraw.sample_scan(tw.long_path(tw.full_path(str(path))), _stopping)
        real = [i for i, p in enumerate(scan) if p.verdict in ("real", "lowzero")]
        if real:
            return no("real_16bit", f"{_pages_text(real)} {'hold' if len(real) > 1 else 'holds'}")
        # at any depth (audit round 57, round 56's m1: an 8-bit page that said gray with one sample
        # and stored three was written as the first third of its bytes), and before ImageMagick
        # reads the file at all: it goes by the same header
        for i, p in enumerate(scan):
            if p.verdict == "unfit":
                return no("not_proven", f"page {i} does not fit its samples: {p.why}")
        pages = len(tw.tiffraw.read_structure(str(path)).pages)
    except tw.tiffraw.TiffDamaged as e:
        return no("source_damaged", str(e))
    except tw.tiffraw.TiffRawError as e:
        return no("page_layout_unreadable", tw.one_line(str(e))[:200])
    layout = _tiff_sample_layout(path)
    if layout is None:
        return no("layout_unreadable", tw.open_problem(path) or None)
    # audit round 49 (rounds 45/46 notes): the backends' two source gates, here too -- a float
    # page (float16 reads as 16-bit to magick; its compare cannot prove float values) is never
    # rewritten, and a Deflate source that does not inflate is damaged, never "converted"
    if _layout_is_float(layout) or tw.tiff_has_float_page(str(path)):
        return no("float_refused")
    try:
        tw.tiffraw.check_deflate(str(path))
    except tw.tiffraw.TiffDamaged as e:
        return no("source_damaged", str(e))
    except (tw.tiffraw.TiffRawError, OSError):
        pass                    # a structure tiffraw does not read: no verdict (as compress)
    # audit round 54 (F3): a page whose samples the pixel gate below cannot judge is refused
    # before anything is written -- signed integers passed it and came out as int8, moved
    unproven = _unproven_page(path, layout)
    if unproven:
        return no("samples_not_judged", unproven)
    # a tag of 65,536 values per channel no 8-bit copy carries as it is: refused by either route of the
    # metadata, with or without a % in the path (audit round 60)
    try:
        depth_sized = _depth_sized_tag(path)
    except tw.tiffraw.TiffRawError as e:
        return no("page_layout_unreadable", tw.one_line(str(e))[:200])
    if depth_sized:
        return no("depth_sized_tag", depth_sized)
    if not any(_is_16bit_page(p) for p in layout):
        return no("not_16bit")      # an old verdict: the file is not what was diagnosed
    by_magick = _tiff_page_count(path)
    if by_magick is None:
        return no("page_count_mismatch", tw.open_problem(path) or None)
    if not len(scan) == pages == len(layout) == by_magick:
        return no("not_proven", f"its pages are not counted alike: {len(scan)} here, {pages} in the "
                                f"directories, {by_magick} by ImageMagick")
    open_ = [i for i, p in enumerate(scan) if p.verdict in ("candidate", "unread")]
    if len(open_) > _MAGICK_PAGES:
        return no("not_proven", f"only ImageMagick can read {len(open_)} of its pages")
    for i, p in enumerate(scan):
        if (p.verdict == "other") == _is_16bit_page(layout[i]):
            return no("not_proven", f"page {i}: its depth is not read alike ({p.why or p.verdict}, "
                                    f"{layout[i]['bits']})")
    for i in open_:
        try:
            if _page_by_magick(path, i, scan, layout, None) != "padded":
                return no("real_16bit", f"page {i} holds")
        except _Unchecked as e:
            return no("proof_failed", re.sub("^ERROR: ", "", str(e)))
    return layout, None


def _second_witness(orig: Path, new8: Path) -> Tuple[Optional[Tuple[str, str]], str]:
    """(None or (status, why) of a refusal, the pages ImageMagick alone has compared): our own reader
    compares every sample of the WRITTEN file with the source (tw.tiffraw.compare_samples; audit
    round 56). ImageMagick wrote the file, and its own compare reads both the same way, right or
    wrong: a planar gray photo that came out as its alpha was RMSE 0 (round 54, B1 to B3)."""
    try:
        pages = tw.tiffraw.compare_samples(str(orig), str(new8), _stopping)
    except tw.tiffraw.TiffRawError as e:
        return ("second_compare_failed", tw.one_line(str(e))[:200]), ""
    for i, p in enumerate(pages):
        if p.same is False:
            return ("samples_changed", f"page {i}: {p.why}"), ""
    return None, "; ".join(f"page {i} ({p.why})" for i, p in enumerate(pages) if p.same is None)


@dataclass(frozen=True)
class PaddedResult:
    """What _process_single_padded did with one file. Only "ok" lands the 8-bit file `tmp8`
    (_compress_padded_files does it); any other status leaves the original untouched, and no
    `tmp8`: `left` is True when it could not be deleted. `seen`: the size and write time the
    original had before it was read; without them nothing lands. `one_witness`: the pages only
    ImageMagick has compared (_second_witness)."""
    name: str
    parent: Path
    status: str
    size_orig: Optional[int] = None
    size_zip: Optional[int] = None
    ratio: Optional[float] = None
    exif_ok: bool = False
    error: Optional[str] = None
    tmp8: Optional[Path] = None
    seen: Optional[Tuple[int, int, Optional[int]]] = None
    one_witness: str = ""
    left: bool = False


def _drop_temp(path: Path) -> bool:
    """Delete an 8-bit file that does not land, and exiftool's temp file beside it: True when both
    are gone. Tried for two seconds: a virus scanner, or an ImageMagick that was just stopped, can
    hold a file a moment longer. It is deleted by its own name, and it has no other one: until audit
    round 56 ImageMagick read it through a hard link, and a refused file stayed whole in the
    link's folder in the root of the drive (round 54's m6)."""
    for attempt in range(10):
        if attempt:
            time.sleep(0.2)
        tw.remove_temp_file(str(path))
        if all(tw.presence(f"{path}{end}") == "absent" for end in ("", "_exiftool_tmp")):
            return True
    return False


def _process_single_padded(tiff_path, staging) -> PaddedResult:
    """Convert one padded file to an 8-bit ZIP, through every gate in order: next to the photo, as
    the temp sibling the landing then renames (`staging` None), or in the folder `staging`. Both
    names have a shape the sweeps know. A file that is not "ok" is gone when this returns."""
    run_id = tw.new_run_id()
    tmp8 = Path(tw.new_temp_sibling_path(str(tiff_path), run_id) if staging is None
                else staging / tw.staged_name(run_id, tiff_path.name))
    result = None
    try:
        result = _convert_padded(tiff_path, tmp8)
    finally:
        gone = (result is not None and result.status == "ok") or _drop_temp(tmp8)
    return result if gone else replace(result, left=True)


def _convert_padded(tiff_path: Path, tmp8: Path) -> PaddedResult:
    """Prove `tiff_path` padded, write its 8-bit ZIP as `tmp8`, and check that file."""
    name = tiff_path.name
    parent = tiff_path.parent
    # before the first read of it: the landing compares again, right before the swap (F8)
    seen = tw.file_identity(tiff_path)

    def res(status, error=None) -> PaddedResult:
        return PaddedResult(name, parent, status, error=error, tmp8=tmp8, seen=seen)

    if seen is None:
        return res("page_layout_unreadable", tw.open_problem(tiff_path) or None)
    units = tw.path_units(str(tmp8))
    if units > tw.MAGICK_MAX_PATH:
        return res("temp_path_too_long", f"{units} characters, Windows allows {tw.MAGICK_MAX_PATH}")
    src_layout, refused = _prove_padded(tiff_path)
    if refused:
        return res(*refused)
    type_args = _magick_keep_type_args(src_layout)

    try:
        result = _run_captured(
            ["magick", *_magick_plain(tiff_path), "-depth", "8"] + type_args
            + ["-compress", "zip"] + tw.zip_level_args(PADDED_ZIP_LEVEL)
            + [tw.magick_path_spec(tmp8)],
            _work_timeout(CONVERT_TIMEOUT_S, tiff_path)
        )
    except FileNotFoundError:
        return res("magick_not_found")
    except Exception as e:
        return res("error", str(e))
    if result.returncode != 0:
        return res("magick_error")
    if not tmp8.exists():
        return res("missing")

    # audit round 39 (R3a): the metadata goes through the compress rewrite's own path,
    # tw.finish_written_tiff -- by value, the blocks magick carried exactly left as they are
    # (crs:HealVersion), the page tags byte for byte (a scanner's private tags), the tags the
    # writers invented deleted, the page markers and the History entry in the SAME command.
    # The '%' route is tw.backup_tiff_metadata's container. Until dev4 an `-all:all` copy of
    # its own lost all of that, and this file REPLACES its original.
    # Every exiftool call of the step has a size-scaled timeout, as dev4's had (a hung
    # exiftool is a failed step, never a worker stuck without a message; round 39, N-1).
    exif_timeout = _work_timeout(60, tiff_path)
    try:
        facts = tw.tiff_facts(str(tiff_path), timeout=exif_timeout)
        meta = tw.backup_tiff_metadata(str(tiff_path), str(tmp8), timeout=exif_timeout)
    except tw.ToolError as e:
        return res("metadata_not_carried", f"the tags cannot be read ({tw.one_line(str(e))[:200]})")
    try:
        # Min/MaxSampleValue written for 8 bits first, so the 16-bit values are not carried
        lost = tw.padded_sample_values(str(tiff_path), str(tmp8))
        # magick drops the per-page SubfileType markers on rewrite (a Capture One thumbnail
        # came back stamped PAGE). None = the source's page count unreadable: the markers
        # count as failed, which the gates below report after the page-count gate.
        markers = tw.subfile_marker_args(str(tiff_path), facts.subfile_types,
                                         _work_timeout(30, tiff_path))
        done = tw.finish_written_tiff(str(tmp8), meta or str(tiff_path), markers,
                                      _PADDED_HISTORY, src_iptc_times=facts.iptc_times,
                                      src=str(tiff_path), src_present=facts.present,
                                      timeout=exif_timeout)
    finally:
        tw.remove_quietly(meta)
    # The History entry is the only record that this file held 16-bit samples: not
    # written = treated like a failed copy (original preserved).
    exif_ok = done.metadata and done.history
    # A tag that cannot be carried: refused, never written without it -- the conversion
    # replaces the original (decision 46, mode 8's rule). Not when the copy itself failed:
    # the metadata gate below then says so (compress does the same).
    lost = tuple(sorted(set(lost) | set(done.lost)))
    if lost and done.metadata:
        return res("tags_not_carried", " ".join(str(c) for c in lost))

    # Integrity check: ensure the compressed file decodes and dimensions match
    try:
        verify_result = _run_captured(
            ["magick", *_magick_plain(tmp8), "null:"],
            _work_timeout(30, tmp8)
        )
        if verify_result.returncode != 0:
            return res("integrity_error")

        # This gate authorises replacing the original with a LOSSY 16 -> 8-bit conversion,
        # so every branch fails CLOSED. Previously an unreadable identify (non-zero exit or
        # unparseable output) fell through to status = "ok" and the original was replaced
        # with nothing verified. The module's own readers since v3.3 (they had nested
        # copies here): (None, None) / None when unreadable.
        new_dims = _tiff_dimensions(tmp8)
        orig_dims = _tiff_dimensions(tiff_path)
        if None in new_dims or None in orig_dims:
            return res("dimension_unreadable")
        if new_dims != orig_dims:
            return res("dimension_mismatch")

        # Page-count parity: -depth 8 on a multi-page TIFF can drop pages, and the
        # dimension check above only looks at page [0].
        new_pages = _tiff_page_count(tmp8)
        orig_pages = _tiff_page_count(tiff_path)
        if new_pages is None or orig_pages is None or new_pages != orig_pages:
            return res("page_count_mismatch")

        # audit round 28: magick reduces an all-neutral RGB page to one gray channel (and writes a
        # neutral RGB+IR scan with half its samples), and its own compare cannot tell them apart:
        # same samples per pixel, colour model and alpha kind on every page (the depth changes
        # on purpose). See _tiff_sample_layout.
        if _sample_layout_diff(src_layout, _tiff_sample_layout(tmp8), compare_bits=False):
            return res("layout_changed")

        # The page markers went back with the metadata (above), BEFORE the pixel gate, so the
        # gates read the file exactly as it will land (v3.1 phase 6, W-O11). audit round 16:
        # markers that could not be written are a refusal (WARN, original kept). Reported
        # after the page-count and layout checks, so an unreadable page count surfaces as
        # their own status.
        if not done.markers:
            return res("subfile_restore_failed")

        # The metadata gate (audit round 39; compress's since round 36, decision 45): the
        # 8-bit file read back by an independent reader against the original -- every tag
        # of every page, every XMP/IPTC/EXIF/GPS/Photoshop/maker-note value. What the conversion may
        # change is REWRITE_MAY_CHANGE + PADDED_MAY_CHANGE (owner's decision 3, 07/12/2026).
        # Before the pixel gate and long before the swap: a difference keeps the original.
        diff = tw.tiff_metadata_diff(str(tiff_path), str(tmp8),
                                     may_change=tw.PADDED_MAY_CHANGE, timeout=exif_timeout)
        if diff:
            why = "" if done.metadata else "metadata restore failed - "
            return res("metadata_not_carried", why + diff[0])

        # The 8-bit rewrite must hold exactly the samples of the original, on every page, and two
        # witnesses say so: ImageMagick's compare (audit round 54) and our own reader, which did
        # not write the file (round 56).
        pixels = _padded_pixels_status(tiff_path, tmp8, src_layout)
        if pixels is not None:
            return res(*pixels)
        refused, one_witness = _second_witness(tiff_path, tmp8)
        if refused:
            return res(*refused)
        size_zip = tmp8.stat().st_size
    except Exception as e:
        return res("integrity_error", str(e))
    size_orig = seen[0]             # not asked again: a photo that is gone now keeps its copy (_KeptCopy)
    ratio = (1 - size_zip / size_orig) * 100 if size_orig > 0 else 0
    return PaddedResult(name, parent, "ok", size_orig, size_zip, ratio, exif_ok, None, tmp8, seen,
                        one_witness)


class _KeptCopy(str):
    """An error of _land_padded_conversion that leaves the 8-bit file where it is: the photo is gone,
    or cannot be read, and that file may be the only copy of it (owner's decision 42)."""


def _photo_changed(final_dst: Path, seen: Optional[Tuple[int, int, Optional[int]]], tmp8: Path) -> Optional[str]:
    """None while the photo is the one that was converted (tw.source_state: its size, write time and file id),
    else why nothing lands (audit round 56; F8)."""
    state = tw.source_state(str(final_dst), *(seen or (None, None)))
    if state == "same":
        return None
    if state == "changed":
        return "the photo was changed while it was converted — it stays as it is, the 8-bit file is dropped"
    what = "the photo is not there any more" if state == "gone" else "the photo cannot be read now"
    return _KeptCopy(f"{what} — its 8-bit copy is kept: {tmp8}")


def _not_landed_why(why: str, final_dst: Path, seen: Optional[Tuple[int, int, Optional[int]]], copy: Path) -> str:
    """`why` a landing stopped before the swap, and what that leaves (audit round 57, round 56's m2):
    the photo is asked again, for the error that stopped it may be that the photo went away (a
    hard link, a rename or a stat of a file another program deleted). Still the one converted:
    "original preserved", and the 8-bit file goes; changed: the photo stays as it is, and the 8-bit
    file goes too; gone or unreadable: a _KeptCopy, and `copy`, the whole 8-bit file, stays where it
    is -- never "original preserved" of an original that is not there. The caller deletes."""
    changed = _photo_changed(final_dst, seen, copy)
    return type(changed)(f"{why} — {changed}") if changed else f"{why} — original preserved"


def _land_padded_conversion(tmp8: Path, final_dst: Path, backup_path: Path,
                            seen: Optional[Tuple[int, int, Optional[int]]]):
    """Put the verified 8-bit file at `final_dst` and keep the original as `backup_path`.
    Returns (error_or_None, note_or_None); on an error the original is in its place (a _KeptCopy:
    and `tmp8` too, or what became of it).

    audit round 28 -- the irreversible step comes last (jxl-photo's rule, the one rounds
    25-26 applied to the backends):
      1. the converted file is NEXT TO the photo, under a temp name
         (<name>.<8 hex>_<12 hex>.tif, which every backend skips as a leftover): it was written
         there (audit round 56), or it is brought there from the temp folder the user named --
         from another volume that is a copy, compared byte by byte; a kill here leaves the
         original untouched and only that sibling behind;
      2. the original gets a second name in OLD_PADDED/ -- a HARD LINK, nothing is copied
         or moved, so the photo never leaves its place;
      3. the sibling is renamed over the photo (os.replace: one atomic rename).
    At every instant the photo's name holds either the original or the converted file.
    Where a hard link is impossible (FAT/exFAT, some network shares) step 2 is a rename
    instead, and only the instant between the two renames leaves the place empty.
    Never shutil.move: on a locked file it falls back to copy + delete and left a full
    copy in OLD_PADDED/ while reporting the backup as failed.

    `seen`: the photo as it was read. It is compared right before steps 2 and 3: a photo saved
    again in the meantime stays (_photo_changed).
    """
    sibling = tmp8
    if tmp8.parent != final_dst.parent:
        sibling = Path(tw.new_temp_sibling_path(str(final_dst), tw.new_run_id()))
        try:
            try:
                os.replace(str(tmp8), str(sibling))
            except OSError:
                shutil.copyfile(str(tmp8), str(sibling))
                if not tw.same_file_bytes(str(tmp8), str(sibling)):
                    raise OSError("the copy is not the converted file") from None
                tmp8.unlink(missing_ok=True)
        except Exception as e:
            sibling.unlink(missing_ok=True)
            return _not_landed_why(f"could not bring the converted file next to the original ({e})",
                                   final_dst, seen, tmp8), None
    changed = _photo_changed(final_dst, seen, sibling)
    if changed:
        if not isinstance(changed, _KeptCopy):
            _drop_temp(sibling)
        return changed, None

    # audit round 28 (review): Windows refuses to rename over -- or to unlink -- a READ-ONLY
    # file, and a hard link shares the attribute with the original. A read-only original (a
    # scan copied from a CD) therefore failed at step 3 where the old move-out / move-in had
    # converted it, and the cleanup could not remove the link: a "backup" of a conversion that
    # never happened stayed in OLD_PADDED/. Clear the attribute for the swap; the original
    # gets it back under whichever name it ends with.
    ro_mode = None
    if os.name == "nt":
        try:
            mode = os.stat(str(final_dst)).st_mode
            if not mode & stat.S_IWRITE:
                os.chmod(str(final_dst), mode | stat.S_IWRITE)
                ro_mode = mode
        except OSError as e:
            why = _not_landed_why(f"the read-only attribute of the original cannot be read or changed ({e})",
                                  final_dst, seen, sibling)
            if not isinstance(why, _KeptCopy):
                _drop_temp(sibling)
            return why, None

    def _read_only_again(p):
        if ro_mode is not None:
            try:
                os.chmod(str(p), ro_mode)
            except OSError:
                pass

    linked = False
    try:
        os.link(str(final_dst), str(backup_path))
        linked = True
    except OSError:
        pass
    if linked:
        changed = _photo_changed(final_dst, seen, sibling)
        try:
            if changed is None:
                os.replace(str(sibling), str(final_dst))
        except OSError as e:
            changed = f"could not move the converted file into place ({e}) — original preserved"
        if changed is not None:
            # the link goes -- unless the photo was deleted or replaced in this very moment: then
            # it is the last name of what was converted
            if not tw.is_last_name(str(backup_path)):
                try:
                    backup_path.unlink()
                except OSError:
                    pass
                _read_only_again(final_dst)
            else:
                _read_only_again(backup_path)
                changed = type(changed)(f"{changed} (the original is OLD_PADDED/{backup_path.name})")
            if not isinstance(changed, _KeptCopy):
                _drop_temp(sibling)
            return changed, None
        _read_only_again(backup_path)
        return None, None

    try:
        os.replace(str(final_dst), str(backup_path))
    except OSError as e:
        _read_only_again(final_dst)
        why = _not_landed_why(f"backup to OLD_PADDED failed ({e})", final_dst, seen, sibling)
        if not isinstance(why, _KeptCopy):
            _drop_temp(sibling)
        return why, None
    try:
        # the place is empty now: whatever another program puts there in this moment stays
        tw.move_file_to_empty(str(sibling), str(final_dst))
    except OSError as e:
        try:
            tw.move_file_to_empty(str(backup_path), str(final_dst))
            restored = " — original restored"
            _read_only_again(final_dst)
        except OSError:
            restored = f" — ORIGINAL LEFT IN OLD_PADDED/{backup_path.name}"
            _read_only_again(backup_path)
        sibling.unlink(missing_ok=True)
        return f"could not move the converted file into place ({e}){restored}", None
    _read_only_again(backup_path)
    return None, "(no hard link on this drive: the original was renamed into OLD_PADDED/)"


# A conversion that should have replaced the file and did not: listed as failed. A refusal
# (real 16-bit data, a page nobody can judge, a bigger ZIP) is the gate doing its job, not a failure.
_PADDED_FAILED_STATUSES = ("magick_not_found", "error", "magick_error", "missing",
                           "page_layout_unreadable", "subfile_restore_failed",
                           "integrity_error", "dimension_mismatch", "dimension_unreadable",
                           "page_count_mismatch", "pixel_compare_failed",
                           "layout_unreadable", "layout_changed", "metadata_not_carried",
                           "source_damaged", "proof_failed", "second_compare_failed",
                           "samples_changed", "temp_path_too_long")


def _padded_outcome(status: str, error: Optional[str],
                    kept: str = "original preserved") -> Optional[Tuple[str, str]]:
    """(line, style) for a conversion that replaced nothing; None for "ok" and for a status
    with no line of its own. `kept`: what the line says of the photo (audit round 57: a photo
    deleted during the gates is not "preserved")."""
    if status == "magick_not_found":
        return "    FAILED: magick not found", "red"
    if status == "error":
        return f"    FAILED: {error}", "red"
    if status == "magick_error":
        return "    FAILED: magick error", "red"
    if status == "missing":
        return "    FAILED: output missing", "red"
    if status == "temp_path_too_long":
        return (f"    FAILED: the path of its temporary file next to it is too long ({error}) -- "
                f"{kept}; name a temp folder with a short path", "red")
    if status == "real_16bit":
        return (f"    SKIPPED: {error or 'the file holds'} real 16-bit data -- {kept}, "
                "nothing written", "yellow")
    if status in ("not_proven", "depth_sized_tag"):
        return f"    SKIPPED: {error} -- {kept}, nothing written", "yellow"
    if status == "page_layout_unreadable":
        return (f"    FAILED: page layout unreadable{': ' + error if error else ''} -- {kept}, "
                "nothing written", "red")
    if status == "proof_failed":
        return (f"    FAILED: its pages could not be checked ({error}) -- {kept}, nothing "
                "written", "red")
    if status == "samples_changed":
        return (f"    FAILED: the 8-bit file does not hold the samples of the original ({error}) -- "
                f"{kept}", "red")
    if status == "second_compare_failed":
        return (f"    FAILED: the 8-bit file could not be compared with the original ({error}) -- "
                f"{kept}", "red")
    if status == "float_refused":
        return ("    SKIPPED: floating-point samples -- the pixel compare cannot prove them; "
                f"{kept}", "yellow")
    if status == "source_damaged":
        return (f"    FAILED: source damaged ({error}) -- {kept}, nothing written",
                "red")
    if status == "subfile_restore_failed":
        # audit round 16: the page markers could not be
        # restored, so the rewrite's metadata is not trustworthy -- degraded, not OK.
        return f"    WARN: could not restore per-page SubfileType markers -- {kept}", "yellow"
    if status == "samples_not_judged" and isinstance(error, tw.WrittenWrong):
        return f"    SKIPPED: {error} -- {kept}", "yellow"
    if status == "samples_not_judged":
        return (f"    SKIPPED: {error}, and the pixel compare cannot prove that 8 bits would "
                f"hold them -- {kept}", "yellow")
    if status == "not_16bit":
        return (f"    SKIPPED: no page holds 16-bit samples, nothing to convert -- {kept}",
                "yellow")
    if status == "pixel_mismatch":
        return (f"    SKIPPED: the 8-bit version is not pixel-identical ({error or 'this file'}) -- "
                f"{kept}", "yellow")
    # audit round 39: the metadata gate (compress's ERROR (metadata not carried ...)) and the
    # tags nothing can carry (compress's SKIP (private tags ... would be lost))
    if status == "metadata_not_carried":
        return f"    FAILED: metadata not carried: {error} -- {kept}", "red"
    if status == "tags_not_carried":
        return (f"    SKIPPED: tags {error} cannot be carried to the 8-bit file -- {kept}",
                "yellow")
    if status in ("integrity_error", "dimension_mismatch",
                  "dimension_unreadable", "page_count_mismatch",
                  "pixel_compare_failed", "layout_unreadable", "layout_changed"):
        return f"    FAILED: {status}" + (f": {error}" if error else ""), "red"
    return None


@contextlib.contextmanager
def _ctrl_c_held():
    """Ctrl+C waits until the block is done, and then comes: a landing is a few renames, and one cut
    in the middle left the 8-bit file beside the photo and a second name of it in OLD_PADDED/."""
    came: List[int] = []
    try:
        previous = signal.signal(signal.SIGINT, lambda number, frame: came.append(number))
    except ValueError:              # not the main thread: nothing to hold
        yield
        return
    try:
        yield
    finally:
        signal.signal(signal.SIGINT, previous if previous is not None else signal.default_int_handler)
    if came:
        raise KeyboardInterrupt


def _finalize_padded(n: int, total: int, result: PaddedResult, failed: list) -> bool:
    """One file of the padded conversion, on the caller's thread: its line, then, for an
    "ok" whose ZIP is smaller, the original to OLD_PADDED/ and the 8-bit file into its place
    (_land_padded_conversion). A conversion that should have landed and did not is appended
    to `failed` as (path, why). True = the file was replaced."""
    name, parent, status = result.name, result.parent, result.status
    size_orig, size_zip, ratio = result.size_orig, result.size_zip, result.ratio
    exif_ok, error_msg, tmp8 = result.exif_ok, result.error, result.tmp8
    final_dst = parent / name

    def not_landed(why: str, drop: bool = True) -> bool:
        failed.append((final_dst, why))
        if drop and tmp8 is not None and not _drop_temp(tmp8):
            _say(f"    Could not delete the temporary file {tmp8}", "yellow")
        return False
    if status in _PADDED_FAILED_STATUSES:
        failed.append((final_dst, status + (f": {error_msg}" if error_msg else "")))

    _say(f"  [{n}/{total}] {parent.name}{os.sep}{name}")

    if status != "ok":
        # a photo deleted while it was checked fails a gate, and its line said "original preserved"
        # (audit round 57, round 56's m2)
        there = tw.presence(str(final_dst))
        line = _padded_outcome(status, error_msg, "original preserved" if there == "file" else
                               "the photo cannot be read now" if there == "unknown" else
                               "the photo is not there any more")
        if line:
            _say(*line)
        if result.left:
            _say(f"    Could not delete the temporary file {tmp8}", "yellow")
        return False
    if tmp8 is None or size_orig is None or size_zip is None or ratio is None:
        # An "ok" always carries its 8-bit file and the sizes; without them nothing lands.
        _say("    FAILED: the conversion did not report its 8-bit file — original preserved", "red")
        return not_landed("the conversion did not report its 8-bit file")
    if not exif_ok:
        # Do NOT overwrite original if EXIF was lost
        why = _not_landed_why("EXIF copy or History entry failed", final_dst, result.seen, tmp8)
        _say(f"    FAILED: {why}", "red")
        return not_landed(why, drop=not isinstance(why, _KeptCopy))

    # before the line that says OK, and before the folder is made -- for every size: a ZIP larger
    # than the photo dropped the 8-bit copy of a photo another program had deleted, under an OK
    # (audit round 58, round 57's m1)
    changed = _photo_changed(final_dst, result.seen, tmp8)
    if changed:
        _say(f"    FAILED: {changed}", "red")
        return not_landed(changed, drop=not isinstance(changed, _KeptCopy))

    _say(["    ", ("OK", "green"), f" {_format_size(size_orig)} -> {_format_size(size_zip)} "
          f"({ratio:.1f}% smaller, EXIF preserved)"])

    if size_zip >= size_orig:
        _say("    SKIPPED (ZIP larger than original)", "dim")
        if not _drop_temp(tmp8):
            _say(f"    Could not delete the temporary file {tmp8}", "yellow")
        return False
    if result.one_witness:
        _say(f"    Compared by ImageMagick alone: {result.one_witness}", "dim")

    # Back up the original to OLD_PADDED/ and replace it (lossy 16 -> 8-bit).
    # audit round 28: the irreversible step comes last. The original used to go
    # to OLD_PADDED/ FIRST and the converted file was then moved in from the
    # staging folder -- across volumes a copy straight into the photo's name, so
    # a kill left the place empty or holding a truncated file, and nothing
    # reported it. Now: see _land_padded_conversion.
    backup_dir = parent / tw.PADDED_BACKUP_DIR

    def taken(p: Path) -> bool:
        """Without a hard link the original is RENAMED onto the backup name, replacing what
        is there: a name that cannot be read is not free (audit round 38)."""
        there = tw.presence(str(p))
        if there == "unknown":
            raise OSError(f"cannot read {p.name}")
        return there != "absent"
    try:
        backup_dir.mkdir(exist_ok=True)
        backup_path = backup_dir / name
        if taken(backup_path):
            v = 2
            while taken(backup_dir / f"{final_dst.stem}_v{v}{final_dst.suffix}"):
                v += 1
            backup_path = backup_dir / f"{final_dst.stem}_v{v}{final_dst.suffix}"
    except Exception as e:
        why = _not_landed_why(f"backup to OLD_PADDED failed ({e})", final_dst, result.seen, tmp8)
        _say(f"    FAILED: {why}", "red")
        return not_landed(why, drop=not isinstance(why, _KeptCopy))
    err, note = _land_padded_conversion(tmp8, final_dst, backup_path, result.seen)
    if err:
        _say(f"    FAILED: {err}", "red")
        try:
            backup_dir.rmdir()          # only when it is empty
        except OSError:
            pass
        return not_landed(err, drop=not isinstance(err, _KeptCopy))
    if note:
        _say(f"    {note}", "yellow")
    _say(f"    Original backed up: OLD_PADDED/{backup_path.name}", "dim")
    return True


def _conversion_bytes(path: Path, pixels: int) -> int:
    """The memory one conversion takes: the compare of its largest page, `pixels` (of page 0) at
    least, and the decode of the other pages, which ImageMagick holds while it writes the file --
    and, for a name with [ ] or { }, while it compares, of both files."""
    try:
        pages = [p[256][0] * p[257][0] for p in tw.tiffraw.page_numbers(str(path), (256, 257))]
    except (tw.tiffraw.TiffRawError, OSError, KeyError, IndexError):
        pages = []                  # it will be refused
    largest = max([pixels, *pages])
    others = max(0, sum(pages) - largest)
    return largest * tw.COMPARE_BYTES_PER_PIXEL + others * 2 * tw.CONVERT_BYTES_PER_PIXEL


def _sweep_before_conversion(files: List[Path], temp_dir: Optional[Path],
                             record: Optional[List[str]] = None, run_id: str = "") -> None:
    """What a killed run left beside the files this run converts, as the backends sweep it: removed
    only on tw.sweep_leftovers' six conditions (an hour old, the photo there, ...); in a temp folder
    the user named reported, never removed. And the old temp files of the toolkit in %TEMP%, the
    alias folders of a wizard that ended. `record`: the lines go there too (_sweep_logger). `run_id`:
    _sweep_beside_photos', when it swept first."""
    log = _sweep_logger(record)
    run_id = run_id or tw.new_run_id()
    tw.report_swept(log, tw.sweep_leftovers([(str(f), str(f)) for f in files], run_id, False), False)
    tw.report_temp_sweep(log, False, {os.path.dirname(os.path.abspath(str(f))) for f in files})
    if temp_dir is not None:
        tw.report_staged_leftovers(log, str(temp_dir), run_id)


def _compress_padded_files(padded_files: list, temp_dir: Optional[Path], workers: int, cfg: "ConfigManager",
                           record: Optional[List[str]] = None, sweep_id: str = ""):
    """
    Compress padded 8-bit TIFFs to 8-bit ZIP.
    Converts 16-bit to 8-bit then ZIP compresses. Preserves EXIF via exiftool.
    Originals are backed up to an OLD_PADDED/ subfolder before being replaced.
    Uses parallel processing with ThreadPoolExecutor. Returns {"converted": n} -- the
    files actually replaced (a non-empty dict, so `if _compress_padded_files(...)` holds),
    and "failed": [(path, reason)] for every file that should have been converted and was
    not (refusals such as real 16-bit data are not failures).

    `temp_dir`: the folder the user named for the 8-bit files until they land; None (also a saved
    preset's `"temp_dir": null`) = next to each photo, so the landing is a rename and nothing of a
    photo is written to another disk (the owner's decision, audit round 56; it was %TEMP%).
    Every temporary name holds an id of its own: another run's files are never touched.
    `record`: what the sweep before the conversion says goes there too (a preset's report).
    `sweep_id`: the run id of the sweep beside the photos, when it swept first (audit round 59).
    """
    converted = 0
    failed: List[Tuple[Path, str]] = []
    if temp_dir is not None:
        temp_dir.mkdir(parents=True, exist_ok=True)
    _sweep_before_conversion(padded_files, temp_dir, record, sweep_id)

    # Same per-file memory budget as Diagnose: the workers asked for run, and a huge scan
    # waits for room instead of sizing every worker for itself.
    budget, pixels = _memory_budget(padded_files, tw.COMPARE_BYTES_PER_PIXEL, "8-bit conversion")

    def _process_one(tiff_path):
        need = 0 if budget is None else _conversion_bytes(tiff_path, pixels.get(
            os.path.normcase(os.path.abspath(tiff_path)), tw.UNKNOWN_IMAGE_PIXELS))
        held = budget.acquire(need) if budget is not None else 0
        try:
            result = _process_single_padded(tiff_path, temp_dir)
        finally:
            if budget is not None:
                budget.release(held)
        if _stopping():
            _drop_unlanded(result)          # nobody will land it
        return result

    def _drop_unlanded(result):
        # never the 8-bit copy of a photo that is gone (_KeptCopy)
        if result.status == "ok" and result.tmp8 is not None \
                and tw.presence(str(result.parent / result.name)) == "file":
            _drop_temp(result.tmp8)

    # Each file is finished -- printed, backed up, moved into place -- AS SOON AS its
    # conversion is done. The pool used to convert every file first and only then print
    # and replace them all: an hour of blank screen on a large batch, and every staged
    # file held on the staging disk until the end.
    def _finalize(done, result):
        nonlocal converted
        with _ctrl_c_held():
            if _finalize_padded(done, len(padded_files), result, failed):
                converted += 1

    # audit round 16: a worker that raised gets no tmp8 -- _finalize may unlink that slot,
    # and the SOURCE path there risked deleting the original.
    _run_pool(padded_files, _process_one, workers, _finalize,
              lambda f, e: PaddedResult(f.name, f.parent, "error", error=str(e)), "done",
              on_stop=_drop_unlanded)

    return {"converted": converted, "failed": failed}


def _size_and_time(path: Path):
    """(size, write time in ns, tw.file_id) of a file, or None when it cannot be read: what Delete
    OLD_TIFFs compares right before deleting (W-O16; the id since audit round 63)."""
    try:
        st = os.stat(tw.long_path(str(path)))
    except OSError:
        return None
    return st.st_size, st.st_mtime_ns, tw.file_id(st)


_MISSING_PARENT = "parent file missing"


def _purge_counterpart(backup: Path) -> Path:
    """The file in the parent folder a backup is checked against (audit round 34): the first
    that exists of tw.backup_counterparts -- the same name, the other TIFF extension (a .tiff
    source is written as .tif), the base name of a timestamped backup whose base is still in
    OLD_TIFFs. For the purge only, a stamp-shaped name whose base backup is gone is also tried
    against <base>.tif/.tiff: an earlier version deleted the base and left the stamped one
    behind. The name only picks what to compare; the content gate (_compare_tiff_metadata)
    decides. None found -> the file of the backup's own name (absent: an orphan, kept)."""
    places = [Path(c) for c in tw.backup_counterparts(str(backup), tw.STAMPED_BACKUP_RE)]
    if tw.is_tiff_name(backup.name):
        m = tw.STAMPED_BACKUP_RE.match(backup.stem)
        if m:
            places += [backup.parent.parent / (m.group("base") + e) for e in (".tif", ".tiff")]
    for place in places:
        # one that cannot be read is the one compared, and fails there (audit round 38: it was
        # passed over for the next name)
        if tw.presence(tw.long_path(str(place))) in ("file", "unknown"):
            return place
    return backup.parent.parent / backup.name


def _purge_collect(folder: Path) -> Tuple[List[Path], List[Tuple[Path, Path, int]]]:
    """(the OLD_TIFFs folders below `folder`, every file in them as (backup, the file in the
    parent folder it is checked against -- _purge_counterpart --, backup size))."""
    # Find all OLD_TIFFs folders recursively (case-insensitive for Unix)
    old_dirs = [d for d in _dirs_below(folder) if d.name.lower() == "old_tiffs"]
    items = []
    for od in old_dirs:
        for f in sorted(od.glob("*")):
            if not f.is_file():
                continue
            items.append((f, _purge_counterpart(f), f.stat().st_size))
    return old_dirs, items


def _stamped_sibling(backup: Path) -> Optional[str]:
    """The name of a timestamped backup of `backup`'s stem still in its folder -- read on the
    disk now --, or None. While one is there `backup` is its base and is not deleted: without it
    the stamped one reads as a photo of its own name, stranded (audit round 34).
    Raises OSError when the folder cannot be listed: that is never "no sibling" (audit round
    38), and a sibling that cannot be read counts as one."""
    if not tw.is_tiff_name(backup.name):
        return None
    names = sorted(os.listdir(tw.long_path(str(backup.parent))), key=str.lower)
    for name in names:
        stem, ext = os.path.splitext(name)
        m = tw.STAMPED_BACKUP_RE.match(stem)
        if m and tw.is_tiff_name(name) and m.group("base").lower() == backup.stem.lower() \
                and tw.presence(tw.long_path(str(backup.parent / name))) in ("file", "unknown"):
            return name
    return None


def _purge_verdict(item) -> Optional[Tuple[Path, Path, str]]:
    """Why the backup must be KEPT, as (backup, parent copy, reason); None = its copy in the
    parent folder verified and it may go. A TIFF goes through _compare_tiff_metadata; a
    sidecar needs an identical copy. No copy at all is _MISSING_PARENT: nothing to compare,
    nothing that may be deleted."""
    old_file, new_file, _ = item
    # A parent copy that cannot be read is not a missing one (audit round 38): kept, and why.
    there = tw.presence(str(new_file))
    if there == "absent":
        return (old_file, new_file, _MISSING_PARENT)
    if there == "unknown":
        return (old_file, new_file, "the parent copy cannot be read")
    # One file under two names verifies against itself (B4): never deleted, sidecars included.
    one_file = _same_as_copy(old_file, new_file)
    if one_file:
        return (old_file, new_file, one_file)
    if not tw.is_tiff_name(old_file.name):
        # Compare content, not just size: this gate authorises permanent deletion, and a
        # same-size sidecar with different content used to pass.
        try:
            if new_file.stat().st_size != old_file.stat().st_size:
                return (old_file, new_file, "sidecar differs from parent copy (size)")
            if _file_digest(old_file) != _file_digest(new_file):
                return (old_file, new_file, "sidecar differs from parent copy (content)")
        except OSError as e:
            return (old_file, new_file, f"read failed: {e}")
        return None
    match, detail = _compare_tiff_metadata(old_file, new_file)
    if not match:
        if detail.startswith(_METADATA_MISMATCH):
            detail = f"{detail} -- {_KEEP_IT if _lost_something(detail) else _DIFFERS}"
        elif detail.startswith(_REAL_16BIT):
            detail = f"{detail} -- {_KEEP_16BIT}"
        elif detail.startswith(_8BIT_COPY):
            detail = f"{detail} -- {_KEEP_UNPROVEN}"
        elif detail.startswith(_WRONG_COPY):
            detail = f"{detail} -- {_KEEP_WRONG}"
        return (old_file, new_file, detail)
    return None


def _purge_check(item) -> Tuple[Optional[Tuple[Path, Path, str]], tuple]:
    """(_purge_verdict of the pair, how the pair looked right BEFORE it was compared): the size
    and write time of both files, taken by the worker that compares them (W-O16). A pair that
    changes during its own comparison, or any time after it -- while the rest of a big tree is
    still being checked, or while the questions are open -- is then kept by _purge_delete."""
    before = (_size_and_time(item[0]), _size_and_time(item[1]))
    return _purge_verdict(item), before


def _purge_verify(items: list, cfg) -> Tuple[list, list, Dict]:
    """(orphans, mismatches, checked_as): the backups with no copy in the parent, and the ones
    whose copy did not verify -- both are KEPT --, and how each pair looked right before it was
    compared (_purge_check), for _purge_delete. The workers are capped for the memory a
    compare takes."""
    # A backup whose parent counterpart is simply ABSENT is not a mismatch: there is nothing
    # to compare and nothing that may be deleted, so it is kept and reported. It used to be
    # lumped in with real mismatches and blocked the whole purge -- which a healthy folder
    # reaches routinely, because modes 0/9 rename a backup when one of that name already
    # exists (photo_20260805_101500.tif) and a photo.tiff source produces a photo.tif output.
    orphans: List[tuple] = []
    mismatches: List[tuple] = []
    checked_as: Dict = {}
    workers = clamp_workers(cfg.config.last_workers or cfg.config.default_workers)
    workers = _memory_capped_pool_workers(workers, [it[0] for it in items if tw.is_tiff_name(str(it[0]))], tw.COMPARE_BYTES_PER_PIXEL, "copy verification")
    # Every LZW and PackBits backup is decoded to its end before it may go (audit round 59), in
    # Python, about 10 MB a second: said first, and a line every _PURGE_PROGRESS_EVERY pairs or
    # _PURGE_PROGRESS_S seconds, so that a long decode does not look frozen (round 59's m3)
    _say(f"Comparing {len(items)} pair(s){_purge_decode_note(items)}...", "dim")
    total, t_start = len(items), time.time()
    said = [t_start]
    got: Dict[int, Any] = {}

    def done_one(done: int, result) -> None:
        index, verdict = result
        got[index] = verdict
        now = time.time()
        if done < total and (done % _PURGE_PROGRESS_EVERY == 0 or now - said[0] >= _PURGE_PROGRESS_S):
            said[0] = now
            _say(f"  {done}/{total} pairs compared in {_fmt_duration(now - t_start)} -- about "
                 f"{_fmt_duration((now - t_start) / done * (total - done))} left", "cyan")

    def failed(_item, exc):
        raise exc               # as before: an exception nobody expected ends the purge, nothing deleted

    # _run_pool, not a plain executor (audit round 60): on Ctrl+C the pairs not started are cancelled and
    # a decode in flight stops at its next block (_stopping), where the `with` of an executor waited for
    # every pair of the tree, each decoded to its end
    _run_pool(list(enumerate(items)), lambda numbered: (numbered[0], _purge_check(numbered[1])), workers,
              done_one, failed, "")
    for index, item in enumerate(items):         # in the order of the pairs, whatever order they ended in
        result, before = got[index]
        checked_as[(item[0], item[1])] = before
        if result:
            (orphans if result[2] == _MISSING_PARENT else mismatches).append(result)
    return orphans, mismatches, checked_as


#: Delete OLD_TIFFs' progress line: every so many pairs, or so many seconds (audit round 59).
_PURGE_PROGRESS_EVERY = 25
_PURGE_PROGRESS_S = 30


def _purge_decode_note(items: list) -> str:
    """What of the backups is LZW or PackBits, which the comparison decodes in Python: '' when none.
    Read from each backup's first page (its Compression tag only)."""
    size = 0
    for old_file, _new_file, old_size in items:
        try:
            first = tw.tiffraw.page_numbers(str(old_file), (259,), 0)
            if first and (first[0].get(259) or [1])[0] in (tw.tiffraw.COMPRESSION_LZW, tw.tiffraw.COMPRESSION_PACKBITS):
                size += old_size
        except (tw.tiffraw.TiffRawError, OSError):
            pass
    return (f" -- {_format_size(size)} of LZW or PackBits backups, each decoded to its end (about 10 MB a "
            f"second)" if size else "")


def _purge_report(folder: Path, old_dirs: list, items: list, orphans: list, mismatches: list) -> None:
    """Every backup with its verdict, then the ones kept and why."""
    # Everything in the backup folders, the files kept below included (v3.1 phase 6, F2: this
    # line showed the to-delete sum, so it read as if the kept backups were not there).
    total_in_old = sum(s for _, _, s in items)

    _say(f"\nOLD_TIFFs review -- {len(items)} file(s) in {len(old_dirs)} folder(s)", "cyan")
    _say(f"Total size in OLD_TIFFs: {_format_size(total_in_old)}\n", "dim")
    _say("File comparison (OLD_TIFFs vs parent):", "bold")

    orphan_keys = {(o[0], o[1]) for o in orphans}
    mismatch_detail = {(m[0], m[1]): m[2] for m in mismatches}
    for old_file, new_file, old_size in items:
        # the file it was checked against, when its name is another (audit round 34)
        against = f" (vs {new_file.name})" if new_file.name != old_file.name else ""
        if new_file.exists():
            new_size = new_file.stat().st_size
            size_info = f"{_format_size(old_size)} -> {_format_size(new_size)}{against}"
        else:
            size_info = f"{_format_size(old_size)} (parent missing)"
        detail = ""
        if (old_file, new_file) in mismatch_detail:
            status = ("MISMATCH", "red")
            detail = "  <- " + mismatch_detail.get((old_file, new_file), "")
        elif (old_file, new_file) in orphan_keys:
            status = ("KEPT", "yellow")
            detail = "  <- no counterpart in the parent folder, nothing to verify against"
        else:
            status = ("OK", "")
        _say(["  [", status, f"] {old_file.relative_to(folder)}  {size_info}{detail}"])

    if mismatches:
        head = (f"{len(mismatches)} file(s) did not verify against their parent copy and will "
                f"be KEPT (nothing below is deleted for them):")
        _say(f"\n{head}", "red")
        for old_file, _new_file, reason in mismatches:
            _say(f"  ! {old_file.relative_to(folder)}: {reason}", "red")
        lost = sum(1 for m in mismatches if m[2].endswith(_KEEP_IT))
        differ = sum(1 for m in mismatches if m[2].endswith(_DIFFERS))
        if lost:
            # Owner's decision 4 of 07/12/2026 (audit round 40): said, not only "MISMATCH".
            _say(f"\n{lost} backup(s) hold metadata their copy in the parent folder does not "
                 f"have. compress before 3.4.0-dev2 and the padded conversion before 3.4.0-dev5 "
                 f"wrote copies that lost tags (and compress 3.4.0-dev2 to dev4 a camera's maker "
                 f"note): such a backup is the only full copy of them. Keep it -- "
                 f"docs/known_issues.md says how to find those files and what to do.", "red")
        real = sum(1 for m in mismatches if m[2].endswith(_KEEP_16BIT))
        if real:
            _say(f"\n{real} backup(s) hold real 16-bit data, and the file in the parent folder is "
                 f"an 8-bit copy of them: the padded conversion before 3.4.0-dev20 took a file for "
                 f"padded without looking at every page, nor under transparent pixels. Keep the "
                 f"backup: it is the only full copy -- docs/known_issues.md says what to do.", "red")
        wrong = sum(1 for m in mismatches if m[2].endswith(_KEEP_WRONG))
        if wrong:
            _say(f"\n{wrong} backup(s) are of a kind of TIFF that ImageMagick writes wrong: the "
                 f"file in the parent folder can be a negative, hold no picture at all, or differ "
                 f"in some values. Versions before 3.4.0-dev21 compressed such files. Keep the "
                 f"backup: it can be the only picture -- docs/known_issues.md says what to do.",
                 "red")
        if differ:
            # checker M-4 of round 40: an edited copy is not the bug of an old version.
            _say(f"\n{differ} backup(s) differ from their copy in the parent folder without "
                 f"having lost anything to it: a value changed, or the copy has something the "
                 f"backup has not -- edited after it was written? Both are kept: compare them "
                 f"and keep the one you want.", "red")

    if orphans:
        note = (f"{len(orphans)} file(s) have no counterpart in the parent folder and will be "
                f"KEPT: each is the only copy of that image.")
        _say(f"\n{note}", "yellow")
        for old_file, _new_file, _reason in orphans:
            _say(f"  = {old_file.relative_to(folder)}", "yellow")


def _purge_confirm() -> bool:
    """The question (default no) and the current time typed back, within a minute."""
    if not _ask_yes_no("\nDelete ALL OLD_TIFFs content? THIS CANNOT BE UNDONE.", False, "red"):
        _say("Cancelled.", "dim")
        return False
    # Time confirmation (like mode 8)
    time_str = _ask("Type current time (HH:MM) to confirm deletion", style="red")
    if not _typed_time_matches(time_str, datetime.now()):
        _error(f"Time mismatch: expected {datetime.now().strftime('%H:%M')}, got {time_str}.")
        _say("Cancelled.", "dim")
        return False
    return True


def _typed_time_matches(typed: str, now: datetime) -> bool:
    """The time typed back to confirm a delete: H:MM or HH:MM, a real clock time (hours 0-23,
    minutes 0-59), within one minute of `now` -- also across midnight. Anything else is a "no"
    (audit round 49, round 41's m5: `99:99` passed, its distance to the clock came out negative)."""
    m = re.fullmatch(r"\s*(\d{1,2}):(\d{2})\s*", str(typed or ""))
    if not m or int(m.group(1)) > 23 or int(m.group(2)) > 59:
        return False
    diff = (int(m.group(1)) * 60 + int(m.group(2)) - (now.hour * 60 + now.minute)) % 1440
    return min(diff, 1440 - diff) <= 1     # a minute either way for typing


def _purge_delete(folder: Path, old_dirs: list, deletable: list,
                  checked_as: Dict) -> Tuple[int, list, int]:
    """Delete the verified backups -- `deletable`, never every file: an orphaned backup is the
    only copy of that image left, so it is kept even when everything else in the folder
    verified clean -- then the OLD_TIFFs folders left empty. A pair that changed since it was
    checked (size or write time of either file, `checked_as`) is kept and listed (v3.1 phase
    6, W-O16). A read-only backup is deleted too (tw.remove_file clears the attribute: the gate
    has passed; a scan copied from a CD keeps it in OLD_TIFFs -- audit round 41, B-6).
    (deleted, the backups kept for that, the deletes that FAILED)."""
    deleted = 0
    failed = 0
    changed = []
    # The timestamped backups first: a base goes only once no stamped sibling of it is left
    # (audit round 34; checked on the disk below, so a sibling kept for any reason keeps it).
    deletable = sorted(deletable, key=lambda it: tw.STAMPED_BACKUP_RE.match(it[0].stem) is None)
    for old_file, new_file, _ in deletable:
        there = tw.presence(str(old_file))
        if there == "absent":
            continue
        try:
            if there == "unknown":
                raise OSError("cannot read it")
            sibling = _stamped_sibling(old_file)
        except OSError as e:
            # never "no sibling" on a read that failed (audit round 38)
            changed.append(old_file)
            _say(f"  KEPT (not checked: {e}): {old_file.relative_to(folder)}", "yellow")
            continue
        if sibling:
            changed.append(old_file)
            _say(f"  KEPT (its timestamped sibling {sibling} is still here): "
                 f"{old_file.relative_to(folder)}", "yellow")
            continue
        # Changed since the check (an edit, another run, the copy gone): kept, and listed.
        if (_size_and_time(old_file), _size_and_time(new_file)) != checked_as[(old_file, new_file)] \
                or _size_and_time(new_file) is None:
            changed.append(old_file)
            _say(f"  KEPT (changed since it was checked): {old_file.relative_to(folder)}", "yellow")
            continue
        # ... and asked once more right before the delete (B4): the folder can have been
        # replaced by a link since the check.
        one_file = _same_as_copy(old_file, new_file)
        if one_file:
            changed.append(old_file)
            _say(f"  KEPT ({one_file}): {old_file.relative_to(folder)}", "yellow")
            continue
        read_only = tw.is_read_only(str(old_file))
        try:
            tw.remove_file(str(old_file))
            deleted += 1
            _say(f"  DELETED: {old_file.relative_to(folder)}", "green")
        except Exception as e:
            failed += 1
            if read_only and tw.is_read_only(str(old_file)) is False:
                tw.set_read_only(str(old_file))     # still there: as it was
            _say(f"  ERROR deleting {old_file.relative_to(folder)}: {e}", "red")

    # Try to remove empty directories
    for od in sorted(old_dirs, key=lambda p: len(p.parts), reverse=True):
        try:
            if od.exists() and not any(od.iterdir()):
                od.rmdir()
                _say(f"  Removed folder: {od.relative_to(folder)}", "green")
        except Exception:
            pass
    return deleted, changed, failed


def run_purge_old_tiffs(cfg: "ConfigManager") -> bool:
    """
    Verify and delete OLD_TIFFs/ folders.
    Compares each file in OLD_TIFFs with the equivalent in the parent folder
    (same filename), confirming content matches (ignoring compression).
    Shows sizes and asks for time confirmation before deleting.
    False when something did not verify: those backups were deliberately kept, and the
    caller should not read the run as "everything checked out". False too when a delete
    failed (audit round 41): the summary says FAILED N in red.
    """
    folder = step_folder(cfg, "Root folder to scan for OLD_TIFFs")
    if folder is None:
        return False

    old_dirs, items = _purge_collect(folder)
    if not old_dirs:
        _say("No OLD_TIFFs folders found.", "yellow")
        return True
    if not items:
        _say("No files found in OLD_TIFFs folders.", "yellow")
        return True

    orphans, mismatches, checked_as = _purge_verify(items, cfg)
    # A file that does not verify is KEPT -- and only that file. One mismatch used to abort
    # the purge for the entire tree, so a single bad conversion (or, before the thumbnail
    # rule above, any file compressed with --generate-thumbnail) left the user with no way to
    # clean up the backups except deleting them by hand, which is exactly what this gate
    # exists to prevent.
    kept = {(k[0], k[1]) for k in orphans + mismatches}
    deletable = [it for it in items if (it[0], it[1]) not in kept]
    # `checked_as`: what each pair looked like right before it was compared. The deletion below
    # comes after the rest of the tree and the questions -- minutes later on a big tree -- and
    # re-checks it first (v3.1 phase 6, W-O16, the owner's choice: size and write time, not a
    # second full compare; taken per pair since the review of phases 5-8, T1).

    _purge_report(folder, old_dirs, items, orphans, mismatches)
    if not deletable:
        _say("\nNothing can be purged: no OLD_TIFFs file has a verified copy in its parent folder.",
             "yellow")
        return not mismatches

    _say(f"\n{len(deletable)} of {len(items)} file(s) verified OK.", "green")
    _say(f"Total to delete: {_format_size(sum(size for _, _, size in deletable))}", "dim")
    if not _purge_confirm():
        return False

    deleted, changed, failed = _purge_delete(folder, old_dirs, deletable, checked_as)
    if failed:
        # audit round 41 (B-6): a delete that failed ended in a green "Done." and True
        _say(f"\nDone. Deleted {deleted} file(s), FAILED {failed}: those backups are still "
             f"there (the ERROR lines above say why).", "red")
    else:
        _say(f"\nDone. Deleted {deleted} file(s).", "green")
    if changed:
        _say(f"{len(changed)} kept: they changed after the check, or a timestamped sibling of "
             "theirs is still there -- run Delete OLD_TIFFs again to check them anew.", "yellow")
    return not mismatches and not failed



def _format_size(size_bytes: float) -> str:
    """Format bytes as human-readable string."""
    if size_bytes < 0:
        return "0B"
    for unit in ["B", "KB", "MB", "GB"]:
        if abs(size_bytes) < 1024:
            return f"{size_bytes:.1f}{unit}"
        size_bytes /= 1024
    return f"{size_bytes:.1f}TB"

def _save_last_run(cfg, kind: str, label: str, commands: Optional[List[List[str]]],
                   manifest_workflow: Optional[Dict] = None,
                   manifest_default_mode: Optional[int] = None,
                   autofind: Optional[Dict] = None,
                   diagnose: Optional[Dict] = None) -> None:
    """Record the last executed workflow for the 'Repeat last workflow' menu entry.

    Command-driven workflows (1-4, 8) are journaled with their command lines, each as
    [subcommand, *args] (_journal_line); Diagnose (7) with its settings (`diagnose`, no
    commands) -- a repeat of it only reports. Restore/Delete OLD_TIFFs (5/6) re-ask their
    own questions and are not repeatable.
    Commands are stored with dry-run stripped -- a repeat always runs for real.
    Manifest runs store no commands (None): a repeat re-reads the CSV through
    the loader guards instead of replaying command lines.

    `manifest_workflow`/`manifest_default_mode`/`autofind`/`diagnose` are written ALWAYS
    (None for the kinds that do not use them): keeping an older run's values
    around would let a repeat run with settings the wizard never answered.
    """
    cfg.config.last_run_kind = kind
    cfg.config.last_run_label = label
    cfg.config.last_run_commands = [_journal_line(cmd) for cmd in (commands or [])] or None
    cfg.config.last_run_time = time.strftime("%Y-%m-%d %H:%M:%S")
    if manifest_workflow is not None:
        manifest_workflow = {k: v for k, v in manifest_workflow.items() if k != "dry_run"}
        manifest_workflow["dry_run"] = False
    cfg.config.last_manifest_workflow = manifest_workflow
    cfg.config.last_manifest_default_mode = manifest_default_mode
    cfg.config.last_autofind = autofind
    cfg.config.last_diagnose = diagnose
    cfg.save_config()


_JOURNAL_FIELDS = ("kind", "label", "commands", "time", "manifest_path",
                   "manifest_workflow", "manifest_default_mode", "autofind", "diagnose")


def _journal_snapshot(cfg) -> Dict:
    """The last-run journal as one plain dict -- what a repeat runs and what a preset
    stores. Copies, so a later run cannot change a saved preset."""
    c = cfg.config
    return json.loads(json.dumps({
        "kind": c.last_run_kind, "label": c.last_run_label,
        "commands": c.last_run_commands, "time": c.last_run_time,
        "manifest_path": c.last_manifest_path,
        "manifest_workflow": c.last_manifest_workflow,
        "manifest_default_mode": c.last_manifest_default_mode,
        "autofind": c.last_autofind,
        "diagnose": c.last_diagnose,
    }))


def _journal_runnable(entry: Dict) -> bool:
    """Whether a saved journal (a preset, Repeat last) has the shape _run_journal reads. A
    preset edited by hand into another shape used to reach the runner and stop it with a
    traceback (`af["root"]`, `dict(workflow)`); it is dropped at start instead, with a
    sentence (v3.1 phase 6, W-O22)."""
    if not isinstance(entry, dict) or not entry.get("label"):
        return False
    af = entry.get("autofind")
    if af is not None and not (isinstance(af, dict) and isinstance(af.get("root"), str)
                               and isinstance(af.get("patterns"), list)
                               and all(isinstance(x, str) for x in af["patterns"])):
        return False
    if entry.get("kind") == "diagnose":
        return isinstance(entry.get("diagnose"), dict) and bool(entry["diagnose"].get("roots"))
    if entry.get("kind") == "manifest":
        mw = entry.get("manifest_workflow")
        return mw is None or isinstance(mw, dict)
    cmds = entry.get("commands")
    return (isinstance(cmds, list) and bool(cmds)
            and all(isinstance(c, list) and c and all(isinstance(a, str) for a in c) for c in cmds))


WORKFLOW_OPTIONS = [
    ("1", "Compress TIFFs", "To Zip/Deflate, modes 0-9 (any folder)"),
    ("2", "Fuji: Copy EXIF", "From JPEG to TIFF (AutoFind, S3/S5 Pro)"),
    ("3", "Fuji: Compress", "To Zip/Deflate (AutoFind, S3/S5 Pro)"),
    ("4", "Fuji: Copy + Compress", "Copy EXIF, then compress (AutoFind, S3/S5 Pro)"),
    ("5", "Restore OLD_TIFFs", "Move TIFFs from OLD_TIFFs/ to parent folder"),
    ("6", "Delete OLD_TIFFs", "Verify copy matches, then delete"),
    ("7", "Diagnose TIFFs", "Check if 16-bit is real or padded 8-bit"),
    ("8", "Generate Thumbnails", "Create sRGB thumbnails from TIFFs"),
]


def show_menu() -> Optional[str]:
    """Show workflow submenu (option 1 of the main menu), return choice or "0" for back."""
    valid = [k for k, _, _ in WORKFLOW_OPTIONS] + ["0"]
    _say("")
    _table([{"name": "#", "justify": "center", "style": "cyan", "width": 4},
            {"name": "Workflow", "style": "green"}, {"name": "Description", "style": "dim"}],
           [[key, name, desc] for key, name, desc in WORKFLOW_OPTIONS] + [["0", "Back", "Return to main menu"]],
           title="New Workflow -- select type", box=BOX_SIMPLE, header_style="bold cyan")
    return _ask("\nSelect workflow", choices=valid)


def show_main_menu(cfg) -> str:
    """Display main menu - NO DEFAULT (jxl_photo style)."""
    last_label = cfg.config.last_run_label
    last_time = cfg.config.last_run_time
    has_last_run = _journal_runnable(_journal_snapshot(cfg))
    if has_last_run:
        repeat_text = f"Repeat last workflow ({last_label} -- {last_time})"
        if len(repeat_text) > 100:
            repeat_text = repeat_text[:97] + "..."
    else:
        repeat_text = "Repeat last workflow (none saved)"

    has_manifests = get_latest_manifest() is not None
    presets = cfg.config.presets or {}

    options = [
        ("1", "New workflow", True),
        ("2", repeat_text, has_last_run),
        ("3", "Run from manifest (CSV)", has_manifests),
        ("4", "Check dependencies again", True),
        ("5", f"Presets ({len(presets)} saved)", True),
        ("6", "Script settings", True),
    ]
    # The check runs in the background: its answer is ALWAYS the newest one -- a notice, or
    # none when the fresh answer says this copy is up to date (audit round 34: the answer an
    # earlier run kept stood for the whole session, a retired release advertised with it).
    # The yellow line is said when the notice is new or changed.
    poll = getattr(cfg, "update_poll", None)
    if poll:
        now = poll()
        if now:
            notice = (cfg.config.update_latest_seen, now[1])
            if notice != getattr(cfg, "update_available", None):
                _say(now[0], "yellow")
            cfg.update_available = notice
        else:
            cfg.update_available = None
    if getattr(cfg, "update_available", None):
        options.append(("U", f"Update available: {cfg.update_available[0]} -- open the release page",
                        True))
    options.append(("0", "Exit", True))

    _table([{"name": "Key", "style": "bold cyan"}, {"name": "Option"},
            {"name": "Status", "justify": "center"}],
           [[key, desc, "" if available else ("(unavailable)", "dim")] for key, desc, available in options],
           panel={"title": f"Main Menu -- {TOOLKIT_NAME} {TOOLKIT_VERSION}", "border_style": "green"},
           show_header=False, box=None)
    return _ask("Select option", style="", choices=[o[0] for o in options if o[2]])


# --- Manifest System -------------------------------------------------


# Modes 2/4/5 can land two entries in the same folder (shared flat Destination,
# shared rename target, shared sibling ZIP/). Every other mode writes only
# inside each entry's own Source tree, so the collision scan is skipped there.
_COLLISION_SCAN_MODES = {2, 4, 5}

# Non-recursive modes: the manifest generator writes one entry per folder
# containing TIFFs. Recursive modes get a single entry for the root.
_PER_FOLDER_MODES = {0, 1}


def _is_manifest_header_row(row) -> bool:
    """True only when the first row really is the CSV header -- not when a
    data folder happens to be named 'source'. A header names at least one of
    the other columns."""
    if not row or row[0].strip().lower() != "source":
        return False
    return any(cell.strip().lower() == expected
               for cell, expected in zip(row[1:3], ("destination", "mode")))


def _open_manifest_for_read(manifest_path):
    """Open a manifest CSV. Returns a text stream, or None if undecodable.

    'utf-8-sig' reads both what we write (UTF-8 with BOM, see
    generate_manifest) and a plain UTF-8 file, and strips the BOM.

    If the file is not valid UTF-8 at all, Excel re-saved it in the system
    ANSI codepage. We deliberately do NOT guess an encoding here: guessing
    wrong yields a path that looks plausible and points somewhere else, and
    these paths drive a converter that can delete sources in mode 8. Refuse
    and tell the user how to fix it. (Pure-ASCII manifests are valid UTF-8,
    so this only ever triggers when there really are non-ASCII paths.)
    """
    try:
        with open(manifest_path, 'r', encoding='utf-8-sig') as f:
            return io.StringIO(f.read())
    except UnicodeDecodeError:
        return None


def load_manifest_entries(manifest_path) -> Optional[List[Tuple[str, str, Optional[int]]]]:
    """Parse and validate a manifest CSV. Returns (source, dest, mode) entries
    -- mode is None for rows without a Mode cell -- or None (with an
    explanation already printed) when the file cannot be trusted.

    Shared by the wizard and by "Repeat last workflow" so both get the same
    Mode/traversal guards -- mode 8 deletes sources, so a repeat must never
    take a laxer path than the wizard did.

    A relative Source or Destination is read from the CSV's own folder, as jxl-photo's loader
    does, and that is said (audit round 52, F-2; owner's answer Q17): it was read from the folder
    the wizard was started in, System32 for a preset the Task Scheduler runs."""
    entries = []
    csv_dir = Path(tw.full_path(Path(manifest_path).parent))
    anchored: Dict[str, str] = {}       # a relative path as typed -> where it is
    stream = _open_manifest_for_read(manifest_path)
    if stream is None:
        _error(
            f"Manifest is not UTF-8: {manifest_path}\n"
            f"Excel re-saved it in the system ANSI codepage, so the paths cannot be "
            f"decoded reliably -- and a wrongly-decoded path is worse than no run at all. "
            f"Re-open it in Excel and use 'Save As' -> 'CSV UTF-8 (comma delimited)', "
            f"or re-generate the manifest.")
        return None
    with stream as f:
        reader = csv.reader(f)
        first_row = next(reader, None)
        # Excel in pt-BR/de-DE locales saves "CSV" delimited by ';'. Parsed with ','
        # each line collapses into one cell: the header check fails and the whole
        # line becomes a "source" path containing ';' -- which the backend
        # then SPLITS into two roots (it splits --input-dir on ';'). Detect and refuse.
        if first_row is not None and len(first_row) == 1 and ';' in first_row[0]:
            _error(
                f"Manifest appears to be ';'-delimited: {manifest_path}\n"
                f"This Excel locale saves CSV with ';' instead of ','. Re-save it as "
                f"'CSV UTF-8 (comma delimited)' or re-generate the manifest.")
            return None
        # Only skip the first row if it really is the header; a manifest
        # whose header line was deleted must not silently lose entry #1.
        rows = []
        if first_row is not None:
            if _is_manifest_header_row(first_row):
                rows = list(reader)
            else:
                rows = [first_row] + list(reader)
        # numbered as jxl-photo's loader numbers them: the first row after the header is row 1
        for row_n, row in enumerate(rows, 1):
            if row and len(row) >= 1:
                source = row[0].strip()
                is_comment = not source or source.startswith('#')
                # Comment rows are ignored whole: parse NOTHING on them. An invalid
                # Mode cell on a line that would be skipped anyway used to refuse
                # the entire manifest.
                if is_comment:
                    continue
                # Empty Destination cell must fall back to Source, not to
                # "" -- Path("") becomes "." (the CWD) downstream.
                dest = (row[1].strip() or source) if len(row) > 1 else source
                # Mode cell: Excel often formats integers as "7.0" -- a
                # naive isdigit() check would silently turn that into
                # mode 0 and scatter outputs next to the sources. For the
                # same reason a FRACTION ("7.5") is refused outright rather
                # than truncated to 7.
                entry_mode = None
                if len(row) > 2 and row[2].strip():
                    try:
                        _mode_f = float(row[2].strip())
                        if not _mode_f.is_integer():
                            raise ValueError
                        entry_mode = int(_mode_f)
                    except ValueError:
                        _error(f"Invalid Mode value in manifest: {row[2].strip()!r} (row: {source})")
                        return None
                    if not 0 <= entry_mode <= 9:
                        _error(f"Mode out of range (0-9) in manifest: {entry_mode} (row: {source})")
                        return None
                # Path PARTS are checked as TYPED, before the CSV's folder is put in front (not a
                # substring match, which refuses names like "2024..final").
                if '..' in Path(source).parts or '..' in Path(dest).parts:
                    # Refuse the whole manifest, do not skip the row.
                    # Skipping shrank the run silently: the summary
                    # counts only the entries that LOADED, so a
                    # dropped folder looks exactly like a folder that
                    # compressed cleanly. Same fail-closed rule as the
                    # Mode checks above.
                    _error(
                        f"Path traversal in manifest entry: {source} -> {dest}\n"
                        f"Use absolute paths, or paths relative to the CSV's folder, without '..', "
                        f"and run it again.")
                    return None
                typed = (source, dest)
                if any(Path(p).drive and not Path(p).root for p in typed):
                    # "D:photos": relative to whatever folder is the current one of D:
                    _error(f"Manifest row {row_n}: {typed[0]} -> {typed[1]}: a path with a drive "
                           f"letter needs the '\\' after it. Write the whole path.")
                    return None
                source, dest = (p if Path(p).is_absolute() else str(csv_dir / p) for p in typed)
                anchored.update((t, p) for t, p in zip(typed, (source, dest)) if t != p)
                # ';' is legal in Windows folder names, but the backend splits
                # --input-dir on ';', so one entry would arrive as two roots --
                # and in mode 8 the wrong root gets its sources deleted.
                if ';' in source or ';' in dest:
                    _error(
                        f"';' is not allowed in manifest paths: {source} -> {dest}\n"
                        f"The backend splits folder lists on ';', so this path would be "
                        f"processed as two different folders.")
                    return None
                # Mode 2 into its own Source (audit round 51, F-3; owner's answer Q16): an empty
                # Destination became the Source, and the run recompressed every TIFF of the root
                # in place with no backup after a "Note" -- the thing the review screen refuses.
                # The same check as the screen's; a row without a Mode cell that the run's mode
                # makes mode 2 is refused by _manifest_ready.
                if entry_mode == 2:
                    why = _mode2_pair_refusal(source, dest)
                    if why:
                        cell = ("its Destination is empty (= the Source)"
                                if len(row) < 2 or not row[1].strip() else f"Destination {dest}")
                        _error(f"Manifest row {row_n} ({source}): {why.rstrip('.')} -- {cell}. "
                               f"Give the row another Destination, or mode 9 for in place (the "
                               f"originals kept in OLD_TIFFs).")
                        return None
                entries.append((source, dest, entry_mode))

    if not entries:
        _say("Manifest is empty or only has comments.", "yellow")
        return None
    if anchored:
        _say(f"NOTE: {len(anchored)} relative path(s) in the manifest, read from the manifest's own "
             f"folder: {csv_dir}", "yellow")
        for typed_path, path in list(anchored.items())[:15]:
            _say(f"  {typed_path} -> {path}")
        if len(anchored) > 15:
            _say(f"  ... and {len(anchored) - 15} more")

    return entries


def generate_manifest(root: Path, mode: int) -> Optional[str]:
    """Generate a manifest CSV for `root` and return its path.

    Modes 0/1 are non-recursive, so they get one entry per folder containing
    TIFFs; recursive modes get a single entry for the root. Mode 2 pre-fills
    the Destination column with <root>/ZIP_flat; every other mode writes
    Destination == Source (ignored by the backend, edited by hand if needed).
    """

    root = Path(root)
    tiff_dirs = set()
    # Same exclusions as run_diagnose_tiffs: OLD_TIFFs holds the pristine originals the
    # compression modes archived -- a manifest entry pointing there would recompress the
    # backups, and in mode 8 DELETE them. Relative to the root, via _is_tool_output_path.
    for p in root.rglob("*"):
        try:
            if p.is_file() and tw.is_tiff_name(p.name):
                if _is_tool_output_path(p, root):
                    continue
                tiff_dirs.add(p.parent)
        except OSError:
            continue
    if not tiff_dirs:
        _say("No TIFF files found -- nothing to add to the manifest.", "yellow")
        return None

    if mode in _PER_FOLDER_MODES:
        folders = sorted(tiff_dirs, key=lambda d: str(d).lower())
    else:
        folders = [root]

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    manifest_dir = INSTALL_DIR / "manifests"
    manifest_dir.mkdir(exist_ok=True)
    manifest_path = manifest_dir / f"manifest_{timestamp}.csv"

    # utf-8-sig, not plain utf-8: without the BOM, Excel opens a .csv using
    # the system ANSI codepage, so a path with non-ASCII characters comes out
    # as mojibake -- and saving from there would write those broken bytes
    # back. The BOM costs 3 bytes and makes Excel detect UTF-8 correctly.
    with open(manifest_path, 'w', newline='', encoding='utf-8-sig') as f:
        writer = csv.writer(f)
        writer.writerow(["Source", "Destination", "Mode"])
        for folder in folders:
            dest = str(root / "ZIP_flat") if mode == 2 else str(folder)
            writer.writerow([str(folder), dest, mode])

    return str(manifest_path)


def get_latest_manifest() -> Optional[str]:
    """Get the most recent manifest file."""
    manifest_dir = INSTALL_DIR / "manifests"
    if not manifest_dir.exists():
        return None
    manifests = list(manifest_dir.glob("manifest_*.csv"))
    if not manifests:
        return None
    return str(sorted(manifests, key=lambda p: p.stat().st_mtime, reverse=True)[0])


def pick_manifest() -> Optional[str]:
    """Pick a manifest from manifests/ (newest first). With several files
    the user chooses; with one it is used directly."""
    manifest_dir = INSTALL_DIR / "manifests"
    if not manifest_dir.exists():
        return None
    manifests = sorted(manifest_dir.glob("manifest_*.csv"),
                       key=lambda p: p.stat().st_mtime, reverse=True)
    if not manifests:
        return None
    if len(manifests) == 1:
        return str(manifests[0])
    shown = manifests[:10]
    _say("Available manifests (newest first):", "bold")
    for i, m in enumerate(shown, 1):
        _say(f"  [{i}] {m.name}")
    choice = _ask("Which manifest?", "1", style="", choices=[str(i) for i in range(1, len(shown) + 1)])
    return str(shown[int(choice) - 1])


def confirm_manifest_entries(manifest_path: str, entries: List[Tuple]) -> bool:
    """Preview the entries and ask for a go-ahead."""
    _say(["\n", ("Manifest:", "bold cyan"), f" {manifest_path}"])
    _say([("Entries to process:", "bold"), f" {len(entries)}"])
    _table([{"name": "#", "justify": "right", "style": "dim"}, {"name": "Source", "style": "red"},
            {"name": "Destination", "style": "green"}, {"name": "Mode", "style": "magenta"}],
           [[str(i), truncate_path(Path(src)), truncate_path(Path(dst)), str(mode)]
            for i, (src, dst, mode) in enumerate(entries[:15], 1)],
           show_header=True, header_style="bold cyan")
    if len(entries) > 15:
        _say(f"... and {len(entries) - 15} more entries", "dim")
    _say("")
    return _ask_yes_no("Proceed with manifest?", True)


def manifest_source_overlaps(entries: List[Tuple]) -> List[Tuple[str, str]]:
    """Find manifest entries whose Source folders are equal or nested.

    Two entries covering the same tree re-process the same files as two
    SEPARATE child processes: same outputs written twice, and the collision
    guard deliberately ignores a file compared with itself, so it cannot see
    this. Returns a list of (source_a, source_b) tuples."""
    roots = [(source, os.path.normcase(os.path.abspath(source)))
             for source, _dest, _mode in entries]
    overlaps = []
    for i, (src_a, a) in enumerate(roots):
        for src_b, b in roots[i + 1:]:
            if a == b or a.startswith(b + os.sep) or b.startswith(a + os.sep):
                overlaps.append((src_a, src_b))
    return overlaps


def _resolve_output_folder(f: Path, mode: int, src_root: Path, dest_cell: str) -> Optional[Path]:
    """The output FOLDER compress_tiff_zip will write `f` to in `mode` (2/4/5 reach the
    collision scan): tw.resolve_output, the backend's own rule, with its folder settings
    (script or settings file, never a copy of their defaults -- audit round 28). Until v3.1
    the wizard had its own copy, which differed at a drive root (W-O4)."""
    if mode not in (2, 4, 5):
        return None
    opt = {name: str(_backend_default("compress_tiff_zip.py", name))
           for name in ("zip_suffix", "zip_subfolder_name")}     # all that modes 2/4/5 read
    opt["output_dir"] = dest_cell or ""
    found = tw.FoundFile(str(f), f.name, str(f.parent), 0, 0)
    out = tw.resolve_output(found, mode, str(src_root), opt)
    return Path(os.path.dirname(out)) if out else None


def manifest_output_collisions(entries: List[Tuple], exclude_names=()) -> List[Tuple]:
    """Find files that would be written to the same output folder with the
    same stem -- across different manifest entries OR within a single entry
    (mode 2 flattens recursively, so <src>/a/foto.tif and <src>/b/foto.tif
    share one destination). Within one entry the backend would apply
    duplicate_action, but with Skip/Overwrite that means a silently dropped
    or overwritten image, so flagging is deliberate.

    Only modes 2/4/5 are scanned -- the others write inside each Source's
    own tree (and overlapping Sources were already refused/warned by
    manifest_source_overlaps).

    The walk skips what the backend never reads: the tool folders (OLD_TIFFs, ZIP, ...)
    and the run's --exclude-folders names, at any level below the Source (v3.1 phase 6, W-O3:
    a.tif beside OLD_TIFFs\\a.tif aborted a mode 2 run as a collision).

    Returns a list of (file_a, file_b, dest_folder) tuples."""
    skip = set(_TOOL_OUTPUT_PARTS) | {str(n).lower() for n in exclude_names}
    by_dest: Dict[str, Dict[str, Path]] = {}
    collisions = []
    for source, dest_path, mode in entries:
        if mode not in _COLLISION_SCAN_MODES:
            continue
        src_root = Path(source)
        try:
            if not src_root.is_dir():
                continue
        except OSError:
            continue
        # This walk is the slow part on large trees (recursive glob + per-file
        # stat) -- say so.
        _say(f"Collision check: scanning {src_root} ...", "dim")
        try:
            files = sorted(src_root.rglob("*"))
        except OSError:
            continue
        for f in files:
            try:
                if not f.is_file() or not tw.is_tiff_name(f.name):
                    continue
            except OSError:
                continue
            if tw.path_excluded(str(f.parent), str(src_root), skip):
                continue
            out_folder = _resolve_output_folder(f, mode, src_root, dest_path)
            if out_folder is None:
                continue
            key = os.path.normcase(str(out_folder))
            seen = by_dest.setdefault(key, {})
            # Outputs are named from the stem, so a stem clash is a clash.
            # normcase (not .lower()): case-sensitive filesystems treat
            # Foto.tif/foto.tif as distinct files and must NOT collide.
            stem = os.path.normcase(f.stem)
            prev = seen.get(stem)
            if prev is None:
                seen[stem] = f
            elif os.path.normcase(str(prev)) != os.path.normcase(str(f)):
                collisions.append((prev, f, out_folder))
    return collisions


def build_manifest_entry_cmd(source: str, dest_path: str, mode: int,
                             workflow: Dict) -> List[str]:
    """Build the compress command for a single manifest entry, reusing
    build_compress_command with a per-entry workflow dict.

    The Destination column is only honored by mode 2 (--output-dir); every
    other mode computes its own output location. --delete-source goes only to
    mode-8 entries, and never in a dry run."""
    entry_wf = dict(workflow)
    entry_wf["mode"] = mode
    entry_wf["output_dir"] = dest_path if mode == 2 else None
    entry_wf["delete_source"] = (mode == 8 and not workflow.get("dry_run"))
    return build_compress_command(entry_wf, folders=[Path(source)])


def _manifest_ready(entries: List[Tuple], workflow: Dict, unattended: bool, dry_run: bool) -> bool:
    """The checks before a manifest runs: a note on Destinations a mode ignores; refusals for
    Exclude folders the backend would refuse (a repeat or preset saved before round 52), a
    mode 2 whose Destination is its Source (round 51), Source folders that overlap (asked, never
    unattended), outputs that collide, a Source that is missing, and mode 8 without its
    confirmation. False = do not run (said why)."""
    for key in ("exclude_folders", "include_folders"):
        problem = _folder_names_problem(key, workflow.get(key) or "")
        if problem:
            _error(f"The manifest cannot run: {problem}")
            return False

    # The Destination column is only honored by mode 2 -- every other mode
    # computes its own output location from the backend's rules.
    ignored_dests = [(s, d, m) for s, d, m in entries
                     if m != 2 and d and Path(d) != Path(s)]
    if ignored_dests:
        _warn(f"Note: {len(ignored_dests)} manifest entry(ies) use modes that ignore the "
              f"Destination column (only mode 2 honors it) -- outputs follow the mode rules.")
        for _s, d, m in ignored_dests[:5]:
            print(f"  mode {m}: {d} (ignored)")

    # Mode 2 with Destination == Source recompressed every TIFF of the root in place with no
    # backup after a "Note" (audit round 51, F-3): refused, as the review screen and the loader
    # refuse it -- here also for a row without a Mode cell that the run's mode made mode 2.
    root_mix = [(i, s, why) for i, (s, d, m) in enumerate(entries, 1)
                if m == 2 and (why := _mode2_pair_refusal(s, d))]
    if root_mix:
        _error(f"{len(root_mix)} mode-2 manifest entry(ies) cannot run: give them another "
               f"Destination, or mode 9 for in place (the originals kept in OLD_TIFFs).")
        for i, s, why in root_mix[:10]:
            print(f"  entry {i}: {s} -- {why}")
        if len(root_mix) > 10:
            print(f"  ... and {len(root_mix) - 10} more")
        return False

    # Overlapping source trees: one entry's Source inside another's means the
    # same files are processed twice by SEPARATE child processes.
    overlaps = manifest_source_overlaps(entries)
    if overlaps:
        _warn(f"{len(overlaps)} manifest entry pair(s) have duplicate or nested "
              f"Source folders -- the same files would be processed twice:")
        for a, b in overlaps[:10]:
            print(f"  {a}  <->  {b}")
        if unattended:
            _error("Refused: overlapping sources need a confirmation, which cannot be "
                   "given unattended.")
            return False
        if not _ask_yes_no("Run anyway?", False):
            return False

    # Cross-entry duplicate outputs: refuse loudly instead of silently
    # compressing only one of the two sources.
    entry_modes = {m for _, _, m in entries}
    if entry_modes & _COLLISION_SCAN_MODES:
        collisions = manifest_output_collisions(
            entries, tw.parse_exclude_folders(workflow.get("exclude_folders") or ""))
        if collisions:
            _error(
                "Aborting: manifest entries would write different files to the same output.")
            for a, b, d in collisions[:10]:
                _say(f"  {a} + {b}  ->  same name in {d}", "red")
            if len(collisions) > 10:
                print(f"  ... and {len(collisions) - 10} more")
            _error(
                "Rename the inputs, pick another mode, or run the folder directly.")
            return False
    else:
        _say("Collision check: skipped (per-source output modes).", "dim")

    # A missing Source must fail closed: a folder that silently vanishes from
    # the run looks exactly like a folder that compressed cleanly.
    missing = [s for s, _, _ in entries if not Path(s).is_dir()]
    if missing:
        _error(f"{len(missing)} manifest Source folder(s) do not exist:")
        for s in missing[:10]:
            print(f"  {s}")
        if len(missing) > 10:
            print(f"  ... and {len(missing) - 10} more")
        return False

    # Mode 8 deletes sources. Gate the whole run with the same confirmation
    # the wizard enforces, ONCE, before anything runs. Without it,
    # build_manifest_entry_cmd never emits --delete-source.
    if not dry_run and any(m == 8 for _, _, m in entries):
        if unattended:
            # Defensive only: _run_journal refuses a deleting preset before it
            # reaches this call, because there is nobody to confirm. Fail closed
            # if a future caller ever gets here unattended.
            return False
        if not _ask_yes_no("Manifest contains mode-8 entries, which DELETE source TIFFs: "
                           + _MODE_8_DOES + " Are you sure?", False, "red"):
            _say("Cancelled.", "dim")
            return False

    return True


def execute_manifest_workflow(cfg, entries: List[Tuple], workflow: Dict,
                              unattended: bool = False) -> bool:
    """Execute a compress workflow from manifest entries.

    `entries` must be mode-resolved (no None modes -- the caller replaced
    them with the run's default mode). One child process per entry; a failed
    entry does not stop the rest. Returns True only when every entry exited
    cleanly.

    `unattended` (--run-preset) never asks: overlapping Sources refuse instead
    of offering "Run anyway?", each child gets a closed stdin (a backend never asks
    without a console), and the mode-8 gate below stays as a defensive refusal (the runner
    already refused a deleting preset before calling this)."""
    if not entries:
        _error("No manifest entries found!")
        return False

    dry_run = workflow.get("dry_run", False)

    if not _manifest_ready(entries, workflow, unattended, dry_run):
        return False

    total_entries = len(entries)
    ok_count = 0
    error_count = 0
    entry_reports: List[Dict] = []

    _say(f"\nExecuting manifest: {total_entries} entry(ies)", "bold cyan")
    if dry_run:
        _say("DRY RUN MODE", "yellow")
    _say("")

    for i, (source, dest_path, mode) in enumerate(entries, 1):
        _say([f"[{i}/{total_entries}] ", (f"Mode {mode}", "bold"),
              f" | {truncate_path(Path(source), 40)} -> {truncate_path(Path(dest_path), 40)}"])

        cmd = build_manifest_entry_cmd(source, dest_path, mode, workflow)
        if unattended:
            rc = run_subprocess(cmd, stdin=subprocess.DEVNULL)
        else:
            rc = run_subprocess(cmd)
        if rc == 0:
            ok_count += 1
            state = "ok"
        else:
            error_count += 1
            state = "failed"

        entry_reports.append({
            "index": i, "mode": mode, "source": source, "dest": dest_path,
            "state": state, "rc": rc,
        })

    _render_manifest_summary(entry_reports, ok_count, error_count, dry_run)

    return error_count == 0


def _render_manifest_summary(entry_reports: List[Dict], ok_count: int,
                             error_count: int, dry_run: bool) -> None:
    """Print the end-of-manifest block and write the combined wrapper log.

    A manifest can run for hours and the user walks away -- coming back to a
    single "3 OK" line meant opening N child logs to learn whether anything
    broke in the middle."""

    width = 75
    rule = "-" * width
    lines = ["=" * width]

    head = (f"Manifest complete: {len(entry_reports)} entries - "
            f"{ok_count} ok, {error_count} with failures")
    if dry_run:
        head = "[DRY RUN] " + head
    lines.append(head)
    lines.append(rule)
    lines.append(f"  {'#':<3}{'mode':<5}{'state':<8}folder")
    for rep in entry_reports:
        folder = rep["source"]
        max_folder = width - 18
        if len(folder) > max_folder:
            folder = "..." + folder[-(max_folder - 3):]
        lines.append(f"  {rep['index']:<3}{rep['mode']:<5}{rep['state']:<8}{folder}")

    failed = [r for r in entry_reports if r["state"] == "failed"]
    if failed:
        lines.append(rule)
        lines.append("Failed entries:")
        for r in failed:
            lines.append(f"  [{r['index']}] {r['source']} (exit {r['rc']})")
    lines.append("=" * width)

    print()
    for line in lines:
        print(line)

    # Combined wrapper log: the per-entry child logs live in Logs/compress_tiff_zip/ under the
    # current folder (where every backend and Diagnose write theirs), so before this file
    # there was no single place holding the run's per-entry outcome. It goes there too, and
    # names the children's folder by its full path (v3.1 phase 6, W-O14: it went next to the
    # scripts and pointed at a relative folder that only existed under the current one).
    try:
        log_dir = Path.cwd() / "Logs" / "convert_tiff"
        log_dir.mkdir(parents=True, exist_ok=True)
        log_path = log_dir / f"manifest_{datetime.now().strftime('%Y%m%d_%H%M%S')}.log"
        with open(log_path, 'w', encoding='utf-8') as f:
            f.write(f"{TOOLKIT_NAME} {TOOLKIT_VERSION}\n")
            f.write("\n".join(lines))
            f.write(f"\n\nChild logs: {Path.cwd() / 'Logs' / 'compress_tiff_zip'} (one per entry)\n")
        print(f"Combined log: {log_path}")
    except OSError:
        pass


def run_manifest_workflow(cfg) -> bool:
    """Menu option 3: run the compress workflow from a manifest CSV."""
    manifest_path = pick_manifest()
    if not manifest_path or not Path(manifest_path).exists():
        _say("No manifest found. Generate one from workflow [1] (Compress TIFFs).", "yellow")
        return False

    entries = load_manifest_entries(manifest_path)
    if entries is None:
        return False

    # Rows without a Mode cell inherit a default mode asked once per run.
    default_mode = None
    if any(m is None for _, _, m in entries):
        default_mode = int(_ask("Default mode for manifest rows without a Mode cell",
                                str(cfg.config.last_mode or 0), choices=[str(m) for m in MODE_NAMES]))
    if default_mode is not None:
        entries = [(s, d, m if m is not None else default_mode) for s, d, m in entries]

    workflow = {
        "origin": "free_compress",
        "dest": "zip",
        "workers": cfg.config.default_workers,
        "staging": "",
        "dry_run": False,
    }
    step_basic_params(cfg, workflow)

    # Collision policy for mode-2 (flattened) entries, same as the wizard.
    if any(m == 2 for _, _, m in entries):
        dup_default = _backend_default("compress_tiff_zip.py", "duplicate_action")
        workflow["duplicate_action"] = _ask("Duplicate filenames (mode 2)", dup_default,
                                            choices=["Numbered", "Skip", "Overwrite"])

    advanced = _advanced_summary_rows(workflow)
    if advanced:
        _table([{"style": "bold cyan"}, {}], advanced, box=None, show_header=False, pad_edge=False)
    if not confirm_manifest_entries(manifest_path, entries):
        return False

    cfg.config.last_workers = workflow["workers"]
    cfg.config.last_manifest_path = manifest_path
    cfg.save_config()

    label = f"Manifest: {Path(manifest_path).name} ({len(entries)} entries)"
    if any(m == 8 for _, _, m in entries):
        label += " [DELETES SOURCES]"
    _save_last_run(cfg, "manifest", label, None,
                   manifest_workflow=workflow, manifest_default_mode=default_mode)

    return execute_manifest_workflow(cfg, entries, workflow)


# --- Workflow Runners -----------------------------------------------

def _echo_command(cmd, lead: str = "\n") -> None:
    """The line shown before a backend starts: the command line it gets."""
    _say(f"{lead}Running: {_shown_command(cmd)}\n", "dim")


def _shown_command(cmd) -> str:
    """A command line for the SCREEN, with the quotes a path with spaces needs (audit round 53,
    F-8), so it can be pasted at a cmd prompt. What runs and what a preset stores is the list."""
    return subprocess.list2cmdline([str(a) for a in cmd])


def _run_exif_then_compress(cmd_copy: List[str], cmd_compress: List[str]):
    """Workflow 4's two runs, (exit code of Copy EXIF, of compress). Compress runs only when
    Copy EXIF exited 0 -- it would ZIP TIFFs whose metadata never landed; its code is then
    None. The dry run and the run for real both go through here."""
    _say("\n=== Step 1/2: Copy EXIF ===", "cyan")
    _echo_command(cmd_copy, lead="")
    rc_copy = run_subprocess(cmd_copy)
    if rc_copy != 0:
        _error("Step 1 (Copy EXIF) failed. Skipping Step 2 (Compress).")
        return rc_copy, None
    _say("\n=== Step 2/2: Fuji: Compress ===", "cyan")
    _echo_command(cmd_compress, lead="")
    return rc_copy, run_subprocess(cmd_compress)


# --- The review screen (the wizard by task, v3.3) ----------------------------------
#
# A task asks only what cannot have a default -- the task, the folder (Fuji: the pattern and
# AutoFind), the mode for Compress, create or remove for Thumbnails -- and then shows ONE
# screen with every answer as a numbered row (#, Option, Value, From). A number edits that row;
# a = all options (the Advanced screen), c = the command line(s), d = a dry run and back here,
# s = save as preset, r = run, b = back to the first questions (the answers kept), q = cancel.
# The screen only fills the workflow dict: REGISTRY, _emit_all and the journal are those of the
# question-by-question flow it replaced, and answered with just `r` it gives the same command
# lines as that flow answered with Enter everywhere (tests/data/review_default_argv.json,
# captured from v3.2.1). Danger is never a row: mode 8's question and its --delete-source are
# asked at `r`.

@dataclass(frozen=True)
class ReviewRow:
    key: str                  # the workflow key it edits
    label: str
    editor: str               # how the row is edited (_review_edit)
    tasks: Tuple[str, ...]    # the tasks that show it (_review_task)
    when: Optional[Callable[[Dict], bool]] = None


_COMPRESSING = ("compress", "fuji_compress", "both")
_BATCH = ("compress", "fuji_compress", "both", "copy_exif")
_THUMBS = ("thumbnails", "thumbnails_remove")


def _flat_mode(workflow: Dict) -> bool:
    return workflow.get("mode") == 2


#: Why mode 2 into its own input folder is refused (v3.3's review screen).
_MODE2_ONTO_INPUT = ("Mode 2 cannot write into its own input folder (every TIFF recompressed in "
                     "place, with no backup)")
_MODE2_IN_PLACE_HINT = "For in place, use mode 9 (the originals kept in OLD_TIFFs)."


def _mode2_pair_refusal(input_dir, output_dir) -> Optional[str]:
    """Why mode 2 cannot run with this (input folder, output folder) pair, or None (audit round
    51, F-1/F-3; owner's answer Q16). ONE check, asked by the review screen's editor, by
    `_review_init` (a value kept after `b` is checked against the NEW folder), once more at
    `r`/`d`/`s`, and by the manifest (its loader and `_manifest_ready`). The comparison is
    tw.same_file, the backend's own: a junction, a `subst` letter or a UNC name of the input is
    the input, and "cannot tell" refuses. A saved preset runs as it is (its command line is a
    contract; the backend's in-place route has every gate, and says so with a WARN)."""
    out = str(output_dir or "").strip()
    if not out:
        return "Mode 2 needs an output folder."
    verdict = tw.same_file(out, str(input_dir))
    if verdict == "same":
        return _MODE2_ONTO_INPUT
    if verdict == "unknown":
        return (f"Cannot tell whether the output folder {out} is the input folder {input_dir} "
                f"(a read failed): mode 2 refuses it")
    return None


def _mode2_refusal_sentence(why: str, outcome: str) -> str:
    """The refusal as the screen says it: the reason, what happened, and mode 9's hint where the
    reason is the input folder."""
    text = f"{why.rstrip('.')}: {outcome}."
    if why == _MODE2_ONTO_INPUT:
        text += " " + _MODE2_IN_PLACE_HINT
    return text


#: The rows, in the order the question-by-question flow asked them.
_REVIEW_ROWS: Tuple[ReviewRow, ...] = (
    ReviewRow("output_dir", "Output folder (mode 2 merges all TIFFs here)", "flat_output",
              ("compress",), _flat_mode),
    ReviewRow("duplicate_action", "Duplicate filenames", "duplicate", ("compress",), _flat_mode),
    ReviewRow("size", "Thumbnail size (px)", "thumbs_size", ("thumbnails",)),
    ReviewRow("quality", "JPEG quality (1-100)", "quality", ("thumbnails",)),
    ReviewRow("format", "Format", "choice:jpg|png|tif", ("thumbnails",)),
    ReviewRow("page", "Page", "choice:0|all", ("thumbnails",)),
    ReviewRow("output_dir", "Output folder (empty = next to each TIFF)", "output_dir", _THUMBS),
    ReviewRow("recursive", "Recursive", "bool", _THUMBS),
    ReviewRow("exclude_folders", "Exclude folders", "names", ("thumbnails",), _thumbs_recursive),
    ReviewRow("workers", "Workers", "workers", _BATCH + ("thumbnails",)),
    ReviewRow("staging", "Staging folder (SSD for faster I/O)", "staging", _BATCH),
    ReviewRow("safe_mode", "Safe mode (skip TIFFs with a second full-size page)", "bool", _BATCH),
    ReviewRow("skip_lzw", "Skip LZW as already compressed", "bool", _BATCH),
    ReviewRow("recompress_zip", "Recompress ZIP TIFFs saved without a predictor", "bool",
              _COMPRESSING),
    ReviewRow("cap_workers", "Cap workers (0 = no cap)", "cap", _COMPRESSING),
    ReviewRow("exclude_folders", "Exclude folders", "names", _BATCH),
    ReviewRow("include_folders", "Only folders named", "names", _COMPRESSING),
    ReviewRow("force_sequential", "Force sequential (one file at a time)", "bool", _COMPRESSING),
    ReviewRow("generate_thumbnail", "Generate embedded thumbnails", "bool", ("compress",)),
    ReviewRow("thumb_size", "Thumbnail size (px)", "thumb_size", ("compress",), _thumb_on),
    ReviewRow("thumb_quality", "Thumbnail JPEG quality", "quality", ("compress",), _thumb_on),
    ReviewRow("thumb_format", "Thumbnail format", "choice:jpg|png|tif", ("compress",), _thumb_on),
    ReviewRow("skip_compressed_with_thumb", "Skip already-compressed TIFFs that have thumbnails",
              "bool", ("compress",), _thumb_on),
)

#: The REGISTRY options a wizard step asks that are NOT a row: {backend: {param: where}}.
#: tests/test_review_screen.py fails on an asked option that is neither (a question dropped).
_REVIEW_NOT_ROWS: Dict[str, Dict[str, str]] = {
    "compress": {"input_dir": "the folder, asked first", "dry_run": "the d key",
                 "delete_source": "mode 8's question, at r"},
    "copy_exif": {"input_dir": "the folder and AutoFind, asked first", "dry_run": "the d key",
                  "output_dir": "not offered: the Fuji tasks write next to the photos"},
    "thumbnails": {"input_dir": "the folder, asked first", "dry_run": "the d key",
                   "remove": "create or remove, asked first"},
}


def _review_task(workflow: Dict) -> str:
    """The task a workflow is, as the rows name it."""
    origin = workflow.get("origin")
    if origin == "free_compress":
        return "compress"
    if origin == "compress":
        return "fuji_compress"
    if origin == "thumbnails":
        return "thumbnails_remove" if workflow.get("remove") else "thumbnails"
    return str(origin)


def _review_rows(workflow: Dict) -> List[ReviewRow]:
    task = _review_task(workflow)
    return [r for r in _REVIEW_ROWS if task in r.tasks and (r.when is None or r.when(workflow))]


def _review_defaults(cfg: "ConfigManager", workflow: Dict, folder: Path) -> Dict[str, Tuple[object, str]]:
    """{key: (the value Enter gave in the question-by-question flow, where it comes from)} for
    the rows of this workflow's task: the remembered answers of the last run, the settings
    file, the scripts' own defaults."""
    task = _review_task(workflow)
    c = cfg.config
    out: Dict[str, Tuple[object, str]] = {}

    def backend(script, param):
        over = _overlay_values(script).get(param) if script in _OVERLAY_SECTIONS else None
        return _backend_default(script, param), ("settings file" if over is not None else "script")

    comp = "compress_tiff_zip.py"
    ref = comp if task in _COMPRESSING else "copy_exif_to_tiff.py"
    out["workers"] = (c.last_workers or c.default_workers,
                      "last run" if c.last_workers else "config")
    out["staging"] = (_staging_default(cfg), "last run" if c.last_staging
                      else ("config" if c.staging_dir else "-"))
    out["safe_mode"] = backend(ref, "safe_mode")
    out["skip_lzw"] = (backend(comp, "skip_lzw_as_compressed") if task in _COMPRESSING
                       else (False, "script"))
    out["recompress_zip"] = (False, "script")
    out["cap_workers"] = backend(comp, "cap_workers")
    for key in ("exclude_folders", "include_folders"):
        names = _remembered_names(cfg, key)
        out[key] = (names, "last run" if names else "-")
    out["force_sequential"] = (False, "-")
    out["generate_thumbnail"] = (False, "-")
    out["skip_compressed_with_thumb"] = (False, "-")
    for key, param in (("thumb_size", "thumb_size"), ("thumb_quality", "thumb_quality"),
                       ("thumb_format", "thumb_format")):
        out[key] = backend(comp, param)
    out["output_dir"] = ((str(folder / "ZIP_flat"), "-") if task == "compress" else ("", "-"))
    out["duplicate_action"] = backend(comp, "duplicate_action")
    gt = "generate_thumbnails.py"
    for key in ("size", "quality", "format", "page"):
        out[key] = backend(gt, key)
    out["recursive"] = (False, "-")
    return out


#: The keys whose row shows a value the backend is NOT given until it is edited (the backend
#: then runs on its own setting, as "Configure? No" did): the thumbnail size, quality, format.
_REVIEW_UNSET_UNTIL_EDITED = ("thumb_size", "thumb_quality", "thumb_format")


def _review_init(cfg: "ConfigManager", workflow: Dict, folder: Path, edited: set) -> None:
    """Fill what the rows show: an edited row keeps its answer (b comes back here with the
    answers kept), every other row takes its default again. A key no row of the screen shows is taken
    away, an edit of it too: mode 2's output folder must not reach mode 9 after a b, nor the
    Exclude folders of Thumbnails its Remove (audit round 52, F-4). The thumbnail size, quality and format of
    Compress are set only when edited (the backend's own setting otherwise, as "Configure? No"
    did)."""
    defaults = _review_defaults(cfg, workflow, folder)
    task = _review_task(workflow)
    rows = _review_rows(workflow)
    for key in {r.key for r in _REVIEW_ROWS} - {r.key for r in rows}:
        workflow.pop(key, None)
        edited.discard(key)
    for row in rows:
        if row.key in edited or row.key in _REVIEW_UNSET_UNTIL_EDITED:
            continue
        # not edited: the default as it is NOW (b to another folder moves mode 2's ZIP_flat
        # with it; a dry run makes the remembered answers "last run")
        workflow[row.key] = defaults[row.key][0]
    # Mode 2's output folder kept after `b` is checked against the NEW folder (audit round 51,
    # F-1): set to B for folder A, then `b` and folder B, ran --input-dir B --output-dir B -- in
    # place, no backup, the thing the editor refuses. The row takes its default again, said.
    if task == "compress" and "output_dir" in edited and _flat_mode(workflow):
        why = _mode2_pair_refusal(folder, workflow.get("output_dir"))
        if why:
            edited.discard("output_dir")
            workflow["output_dir"] = defaults["output_dir"][0]
            _say(_mode2_refusal_sentence(
                why, f"the output folder is {workflow['output_dir']} again"), "yellow")


def _review_refusal(workflow: Dict, folder: Path) -> Optional[str]:
    """Why the answers on the screen cannot run (or be saved), or None: mode 2's (input, output)
    pair (audit round 51, F-1)."""
    if _review_task(workflow) == "compress" and _flat_mode(workflow):
        return _mode2_pair_refusal(folder, workflow.get("output_dir"))
    return None


def _review_value(workflow: Dict, row: ReviewRow, defaults) -> Tuple[object, str]:
    """(the value, where it comes from). The caller says "you" for an edited row; any other
    row holds its default (_review_init), so the default's source is the truth (review of
    v3.3.0: every row said "-")."""
    if row.key in workflow:
        return workflow[row.key], defaults[row.key][1]
    return defaults[row.key]


def _review_shown(row: ReviewRow, value) -> str:
    if row.editor == "bool":
        return "yes" if value else "no"
    if row.key == "staging":
        return value or "none"
    if row.key == "output_dir" and row.editor == "flat_output":
        return value or "(the input folder: in place, no backup)"
    if row.key == "output_dir":
        return value or "(next to each TIFF)"
    if row.editor == "names":
        return value or "-"
    return str(value)


def _review_names(text: str) -> str:
    return "" if text.strip() in ("-", "", "none") else text.strip()


def _review_edit(cfg: "ConfigManager", workflow: Dict, row: ReviewRow, value) -> bool:
    """Ask the new value of one row; True when the workflow changed. A wrong answer says why
    and changes nothing; a number out of range is clamped and the clamp is said."""
    ed = row.editor
    if ed == "bool":
        workflow[row.key] = _ask_yes_no(row.label + "?", bool(value), "cyan")
        return True
    if ed == "workers":
        workflow[row.key] = _read_workers(_ask("Workers", str(value)), cfg)
        return True
    if ed == "staging":
        workflow[row.key] = _read_staging(
            _ask("Staging folder (SSD for faster I/O; '-' = none)", value or "-"), cfg)
        return True
    if ed == "cap":
        text = _ask([("Cap workers?", "cyan"), " (0 = no cap)"], str(value), style="")
        try:
            n = int(text)
        except ValueError:
            _say(f"Not a number: {text!r} -- not changed.", "yellow")
            return False
        clamped = max(0, min(n, MAX_WORKERS))
        if clamped != n:
            _say(f"Cap workers {n} is out of range (0-{MAX_WORKERS}): using {clamped}.", "yellow")
        workflow[row.key] = clamped
        return True
    if ed == "names":
        names = _review_names(
            _ask([(row.label + "?", "cyan"), " (';'-separated folder names, '-' = none)"],
                 value or "-", style=""))
        problem = _folder_names_problem(row.key, names)
        if problem:
            _say(f"{problem}: not changed.", "yellow")
            return False
        workflow[row.key] = names
        return True
    if ed in ("flat_output", "output_dir"):
        text = _ask(row.label, value or "")
        if len(text) >= 2 and text[0] == text[-1] and text[0] in ("'", '"'):
            text = text[1:-1]
        if ";" in text:
            _error(f"Output path contains ';' which is not supported: {text}")
            return False
        if ed == "flat_output":
            text = _absolute_folder(text)
            # v3.3 (review): mode 2 into its own input folder would recompress every TIFF in
            # place with no backup. The screen does not offer it -- not changed, said.
            why = _mode2_pair_refusal(workflow.get("input_dir", ""), text)
            if why:
                _say(_mode2_refusal_sentence(why, "not changed"), "yellow")
                return False
        workflow[row.key] = text
        return True
    if ed == "duplicate":
        workflow[row.key] = _ask("Duplicate filenames", str(value),
                                 choices=["Numbered", "Skip", "Overwrite"])
        return True
    if ed.startswith("choice:"):
        workflow[row.key] = _ask(row.label, str(value), choices=ed[len("choice:"):].split("|"))
        return True
    if ed == "quality":
        text = _ask(row.label, str(value))
        if not (text.isdigit() and 1 <= int(text) <= 100):
            _say(f"Invalid quality {text!r} (must be 1-100): not changed.", "yellow")
            return False
        workflow[row.key] = text
        return True
    if ed in ("thumb_size", "thumbs_size"):
        script = "generate_thumbnails.py" if ed == "thumbs_size" else "compress_tiff_zip.py"
        p = _backend_param(script, "size" if ed == "thumbs_size" else "thumb_size")
        lo, hi = (p.lo, p.hi) if p is not None else (None, None)
        text = _ask(row.label + (f" ({lo}-{hi})" if lo is not None and hi is not None else ""),
                    str(value))
        try:
            n = int(text)
        except ValueError:
            _say(f"Not a number: {text!r} -- not changed.", "yellow")
            return False
        if (lo is not None and n < lo) or (hi is not None and n > hi):
            _say(f"Size {n} out of range ({lo}-{hi}): not changed.", "yellow")
            return False
        if n < 1:
            _say(f"Size {n} is not a size: not changed.", "yellow")
            return False
        workflow[row.key] = n
        return True
    raise ValueError(f"unknown review editor {ed!r}")


def _review_screen(cfg: "ConfigManager", workflow: Dict, folder: Path, header: List[list],
                   commands: Callable[[bool], List[List[str]]],
                   run_dry: Callable[[], None], save_preset: Callable[[], None],
                   edited: set, extra_keys: Optional[Dict[str, str]] = None) -> str:
    """The screen. Returns "r", "b", "q" or a key of `extra_keys` (Compress: "m", a manifest
    instead); `d`, `s`, `c`, `a` and the numbers are handled here and the screen is drawn
    again."""
    keys = {"a": "all options", "c": "command line", "d": "dry run", "s": "save as preset",
            "r": "run", "b": "back", "q": "cancel"}
    keys.update(extra_keys or {})
    while True:
        _review_init(cfg, workflow, folder, edited)
        defaults = _review_defaults(cfg, workflow, folder)
        rows = _review_rows(workflow)
        table = []
        for n, row in enumerate(rows, 1):
            value, where = _review_value(workflow, row, defaults)
            if row.key in edited:
                where = "you"
            elif row.key in _REVIEW_UNSET_UNTIL_EDITED:
                where = f"{where} (not passed)"
            table.append([str(n), row.label, _review_shown(row, value), (where or "-", "dim")])
        _table([{"style": "bold cyan"}, {}], header, box=None, show_header=False, pad_edge=False)
        _table([{"name": "#", "justify": "right", "style": "dim"}, {"name": "Option"},
                {"name": "Value", "style": "green"}, {"name": "From"}],
               table, panel={"title": ("Review", "bold"), "border_style": "green"},
               show_header=True, header_style="bold cyan")
        for adv in _advanced_summary_rows(workflow):
            _say(f"  {adv[0] or '         '} {adv[1]}", "dim")
        _say("  ".join(f"[{k}] {v}" for k, v in keys.items()), "dim")
        choice = _ask("Review -- a number edits that row", style="",
                      choices=[str(i) for i in range(1, len(rows) + 1)] + list(keys))
        if choice.isdigit():
            row = rows[int(choice) - 1]
            value, _w = _review_value(workflow, row, defaults)
            if _review_edit(cfg, workflow, row, value):
                edited.add(row.key)
            continue
        if choice == "a":
            if not _advanced_backends(workflow):
                _say("This task has no other options.", "yellow")
            else:
                _advanced_screen(cfg, workflow)
            continue
        if choice == "c":
            for cmd in commands(False):
                _say(_shown_command(cmd), "dim")
            continue
        if choice in ("d", "r") or keys[choice] == "save as preset":
            # once more before commands() (audit round 51, F-1): the pair the run would get
            why = _review_refusal(workflow, folder)
            if why:
                outcome = {"d": "not run", "r": "not run"}.get(choice, "not saved")
                _say(_mode2_refusal_sentence(why, outcome), "red")
                continue
        if choice == "d":
            run_dry()
            continue
        if keys[choice] == "save as preset":    # by its meaning: "s" is also a yes word
            save_preset()
            continue
        return choice


def _review_remember(cfg: "ConfigManager", workflow: Dict) -> None:
    """What the next run offers again (the question-by-question flow remembered them as they
    were answered): the workers, the staging folder, the folder names."""
    task = _review_task(workflow)
    c = cfg.config
    if task in _BATCH:
        c.last_staging = workflow.get("staging") or ""
        c.last_exclude_folders = workflow.get("exclude_folders") or None
        if task in _COMPRESSING:
            c.last_include_folders = workflow.get("include_folders") or None
        c.last_workers = workflow.get("workers")
    elif task == "thumbnails" and workflow.get("recursive"):
        c.last_exclude_folders = workflow.get("exclude_folders") or None


def _review_save_preset(cfg: "ConfigManager", kind: str, label: str, commands: List[List[str]],
                        autofind: Optional[Dict] = None) -> None:
    """The `s` key: the journal of the current answers saved as a preset, without running (a
    mode-8 preset asks whether it may run unattended, _ask_unattended_replace)."""
    name = _clean_preset_name(_ask("Preset name", style=""))
    if not name:
        _say("Invalid name (empty, too long, or contains control characters).", "red")
        return
    presets = dict(cfg.config.presets or {})
    if name in presets and not _ask_yes_no("Replace it?", False):
        return
    entry = {"kind": kind, "label": label, "commands": [_journal_line(c) for c in commands],
             "time": time.strftime("%Y-%m-%d %H:%M:%S"), "manifest_path": None,
             "manifest_workflow": None, "manifest_default_mode": None, "autofind": autofind,
             "diagnose": None, "saved_at": time.strftime("%Y-%m-%d %H:%M")}
    presets[name] = _ask_unattended_replace(entry)
    cfg.config.presets = presets
    cfg.save_config()
    _say(f"Preset '{name}' saved.", "green")


def run_free_compress(cfg: "ConfigManager") -> bool:
    """Workflow 1: Compress, modes 0-9. The mode and the folder, then the review screen (`b`
    comes back to the mode with every answer kept; `m` writes a manifest CSV instead)."""
    workflow: Dict = {"origin": "free_compress", "dest": "zip", "mode": None, "folders": [],
                      "dry_run": False}
    edited: set = set()
    while True:
        mode = step_mode(cfg)
        if mode is None:
            return False
        folder = step_folder(cfg)
        if folder is None:
            return False
        workflow["mode"] = mode
        workflow["input_dir"] = str(folder)
        cfg.config.last_mode = mode
        label = f"Compress TIFFs -- mode {mode} -- {truncate_path(folder, 60)}"
        if mode == 8:
            label += " [DELETES SOURCES]"

        def commands(dry: bool, mode=mode, folder=folder) -> List[List[str]]:
            # mode 8 carries --delete-source, tied to its question at `r` (a dry run deletes
            # nothing and shows what the run would do)
            wf = dict(workflow, dry_run=dry, delete_source=mode == 8)
            return [build_compress_command(wf, folders=[folder])]

        def run_dry(commands=commands, label=label) -> None:
            _review_remember(cfg, workflow)
            cfg.save_config()
            _save_last_run(cfg, "compress", label, commands(False))
            (cmd,) = commands(True)
            _echo_command(cmd)
            if run_subprocess(cmd) != 0:
                _say("Dry-run completed with errors. Review the output above before running "
                     "for real.", "yellow")

        def save(commands=commands, label=label) -> None:
            _review_remember(cfg, workflow)
            _review_save_preset(cfg, "compress", label, commands(False))

        header = [["Task:", "Compress TIFFs"], ["Mode:", f"{mode} - {MODE_NAMES.get(mode, '?')}"],
                  ["Folder:", str(folder)]]
        while True:
            action = _review_screen(cfg, workflow, folder, header, commands, run_dry, save,
                                    edited, {"m": "a manifest CSV instead"})
            if action == "q":
                _say("Cancelled.", "dim")
                return False
            if action == "b":
                break
            if action == "m":
                manifest_path = generate_manifest(folder, mode)
                if manifest_path:
                    cfg.config.last_manifest_path = manifest_path
                    cfg.save_config()
                    _say([("Manifest saved to:", "green"), f" {manifest_path}"])
                    _say("Edit in Excel, then run it from the main menu: [3] Run from manifest",
                         "dim")
                return True
            # r. Mode 8's question: --delete-source is tied to it, never a row.
            if mode == 8 and not _ask_yes_no("Mode 8 will DELETE source TIFFs: " + _MODE_8_DOES
                                             + " Are you sure?", False, "red"):
                _say("Not run.", "dim")
                continue
            workflow["delete_source"] = mode == 8
            workflow["dry_run"] = False
            _review_remember(cfg, workflow)
            cfg.save_config()
            _save_last_run(cfg, "compress", label, commands(False))
            (cmd,) = commands(False)
            _echo_command(cmd)
            run_subprocess(cmd)
            return True


def _run_exif_or_compress(cfg: "ConfigManager", workflow_type: str) -> bool:
    """Copy EXIF (2), Compress ZIP (3), Both (4): the pattern, the root folder and AutoFind,
    then the review screen (`c` shows both command lines of Both). workflow_type: "copy_exif"
    | "compress" | "both"."""
    workflow: Dict = {
        "origin": workflow_type,
        "dest": "zip" if workflow_type in ("compress", "both") else "tiff",
        "folders": [],
        "dry_run": False,
        "pattern": None,
        "mode": 9 if workflow_type in ("compress", "both") else 0,
    }
    edited: set = set()
    wf_names = {"copy_exif": "Fuji: Copy EXIF", "compress": "Fuji: Compress",
                "both": "Fuji: Copy + Compress"}
    while True:
        patterns = step_pattern(cfg)
        if patterns is None:
            return False
        workflow["pattern"] = patterns
        root = step_folder(cfg)
        if root is None:
            return False
        workflow["input_dir"] = str(root)
        found_folders = step_autofind(cfg, patterns, root)
        if not found_folders:
            _say("No folders found matching pattern. Workflow cancelled.", "yellow")
            return False
        workflow["folders"] = found_folders
        label = (f"{wf_names[workflow_type]} -- pattern '{';'.join(patterns)}' under "
                 f"{truncate_path(root, 60)} ({len(found_folders)} folders)")
        autofind = {"root": str(root), "patterns": list(patterns)}

        def commands(dry: bool, found=found_folders) -> List[List[str]]:
            wf = dict(workflow, dry_run=dry)
            if workflow_type == "copy_exif":
                return [build_copy_exif_command(wf, folders=found)]
            if workflow_type == "compress":
                return [build_compress_command(wf, folders=found)]
            return [build_copy_exif_command(dict(wf, compress_zip=False), folders=found),
                    build_compress_command(wf, folders=found)]

        def run(dry: bool, commands=commands, label=label, autofind=autofind) -> Tuple[int, bool]:
            """(exit code, Both's step 2 skipped because step 1 failed)"""
            _review_remember(cfg, workflow)
            cfg.save_config()
            _save_last_run(cfg, workflow_type, label, commands(False), autofind=autofind)
            cmds = commands(dry)
            if workflow_type == "both":
                rc_copy, rc_compress = _run_exif_then_compress(cmds[0], cmds[1])
                return (rc_copy, True) if rc_compress is None else (rc_compress, False)
            _echo_command(cmds[0])
            return run_subprocess(cmds[0]), False

        def run_dry(run=run) -> None:
            if run(True)[0] != 0:
                _say("Dry-run completed with errors. Review the output above before running "
                     "for real.", "yellow")

        def save(commands=commands, label=label, autofind=autofind) -> None:
            _review_remember(cfg, workflow)
            _review_save_preset(cfg, workflow_type, label, commands(False), autofind=autofind)

        if workflow_type != "compress":
            _say("  The EXIF is written into the TIFFs themselves, without a backup. (On the command line, "
                 "--output-dir writes copies instead.)", "yellow")
        pattern_str = ", ".join(patterns)
        header = [["Task:", wf_names[workflow_type]], ["Pattern:", pattern_str],
                  ["Folder:", str(root)], ["Sessions:", f"{len(found_folders)} folder(s)"]]
        action = _review_screen(cfg, workflow, root, header, commands, run_dry, save, edited)
        if action == "b":
            continue
        if action == "q":
            _say("Cancelled.", "dim")
            return False
        workflow["dry_run"] = False
        # Both: step 2 runs only when step 1 exited 0 (_run_exif_then_compress)
        return not run(False)[1]


def run_generate_thumbnails(cfg: "ConfigManager") -> bool:
    """Workflow 8: sRGB thumbnails of the TIFFs. The folder and create-or-remove, then the
    review screen. True when the backend exited 0."""
    script = PACKAGE_DIR / "generate_thumbnails.py"
    if not script.exists():
        _error("generate_thumbnails.py not found.")
        return False
    workflow: Dict = {"origin": "thumbnails", "dry_run": False}
    edited: set = set()
    while True:
        input_dir = _ask("Input directory", str(cfg.config.last_input_dir or "."))
        input_dir = (input_dir or "").strip().strip('"').strip("'")
        p = Path(input_dir)
        if not p.is_dir():
            _error(f"Directory does not exist: {input_dir}")
            return False
        # The backend splits --input-dir on ';' like the other three, so a path containing one
        # would silently become two bogus roots. step_folder rejects it for every other workflow.
        if ";" in str(p):
            _error(f"Folder path contains ';' which is not supported: {p}")
            return False
        cfg.config.last_input_dir = os.path.abspath(str(p))
        cfg.save_config()
        # audit round 28: the backend gets (and a preset saves) the absolute path, never "."
        # or a relative answer -- see step_folder.
        folder = Path(os.path.abspath(p))
        remove = _ask_yes_no("Remove existing thumbnails instead of creating them?", False, "yellow")
        if workflow.get("remove") != remove:
            edited.clear()          # the other task's rows: its own defaults
        workflow["remove"] = remove
        kind = "thumbnails_remove" if remove else "thumbnails"

        def commands(dry: bool, folder=folder) -> List[List[str]]:
            return [build_thumbnails_command(dict(workflow, dry_run=dry), [folder])]

        def label(folder=folder) -> str:
            if workflow.get("remove"):
                return f"Thumbnails: REMOVE under {truncate_path(folder, 60)}"
            return (f"Thumbnails: {workflow.get('size')}px {workflow.get('format')} under "
                    f"{truncate_path(folder, 60)}")

        def run(dry: bool, commands=commands, label=label, kind=kind) -> int:
            _review_remember(cfg, workflow)
            cfg.save_config()
            _save_last_run(cfg, kind, label(), commands(False))
            (cmd,) = commands(dry)
            _echo_command(cmd)
            return run_subprocess(cmd)

        def run_dry(run=run) -> None:
            if run(True) != 0:
                _say("Dry-run completed with errors. Review the output above before running "
                     "for real.", "yellow")

        def save(commands=commands, label=label, kind=kind) -> None:
            _review_remember(cfg, workflow)
            _review_save_preset(cfg, kind, label(), commands(False))

        header = [["Task:", "Thumbnails: " + ("remove" if remove else "create")],
                  ["Folder:", str(folder)]]
        action = _review_screen(cfg, workflow, folder, header, commands, run_dry, save, edited)
        if action == "b":
            continue
        if action == "q":
            _say("Cancelled.", "dim")
            return False
        workflow["dry_run"] = False
        return run(False) == 0


# --- Main ---------------------------------------------------------


def _run_journal(cfg, entry: Dict, title: str, unattended: bool = False,
                 dry_run: bool = False) -> int:
    """Run a journal entry -- the last run (Repeat) or a preset. 0 = ran (or nothing
    to do), 1 = failed or refused. `unattended` (--run-preset): no prompt at all,
    stdin closed; a run that deletes sources is refused unless
    dry_run. `dry_run` comes only from the command line, never from the entry."""
    if not _journal_runnable(entry):
        _say("Nothing saved to run.", "yellow")
        return 1

    if entry.get("kind") == "diagnose":
        return _run_diagnose_journal(cfg, entry, title, unattended=unattended,
                                     dry_run=dry_run)
    if entry.get("kind") == "manifest":
        return _run_manifest_journal(cfg, entry, title, unattended, dry_run)
    return _run_command_journal(entry, title, unattended, dry_run)


def _unknown_advanced_names(workflow: Dict) -> List[str]:
    """The names in a saved workflow's Advanced options that its backend does not take, as
    "backend.name": what an older version saved (v3.0.0 wrote MagickTimeout, v3.1 writes
    magick_timeout) or a hand edit. Such a journal is refused, never run without them (D1)."""
    adv = workflow.get("advanced")
    if not isinstance(adv, dict):
        return []
    unknown = []
    for backend, values in adv.items():
        scripts = REGISTRY_SCRIPTS.get(backend)
        if not scripts or not isinstance(values, dict):
            unknown.append(str(backend))
            continue
        names = {n for script in scripts for n in _backend_param_names(script)}
        unknown += [f"{backend}.{k}" for k in values if k not in names]
    return unknown


def _run_manifest_journal(cfg, entry: Dict, title: str, unattended: bool, dry_run: bool) -> int:
    """A manifest repeat/preset: the CSV read again, run with the settings and the default
    mode the run saved. 0 = ran cleanly, 1 = failed, refused or cancelled."""
    manifest_path = entry.get("manifest_path")
    if not manifest_path or not Path(manifest_path).exists():
        _say(f"Manifest CSV no longer available: {manifest_path or '(not saved)'}",
             "yellow")
        return 1
    entries = load_manifest_entries(manifest_path)
    if entries is None:
        return 1
    workflow = entry.get("manifest_workflow")
    old_manifest_msg = ("This repeat was saved by an older version without the run's "
                        "settings -- run the manifest once more from menu 3, then "
                        "repeat or save it as a preset.")
    if workflow is None:
        _say(old_manifest_msg, "red")
        return 1
    # Review of v3.1 (V1): the Advanced options are kept by name; a name of an older version
    # was ignored without a word and the backend ran with its own value instead.
    unknown = _unknown_advanced_names(workflow)
    if unknown:
        _say("Saved workflow cannot be replayed: its Advanced options were recorded under names "
             f"this version does not take ({', '.join(unknown)}: an older version, or edited by "
             "hand). Run the manifest again from menu 3 and save it again.", "red")
        return 1
    default_mode = entry.get("manifest_default_mode")
    if any(m is None for _, _, m in entries):
        if default_mode is None:
            _say(old_manifest_msg, "red")
            return 1
        entries = [(s, d, m if m is not None else default_mode) for s, d, m in entries]
    workflow = dict(workflow)
    workflow["dry_run"] = dry_run
    deletes = (not dry_run) and any(m == 8 for _, _, m in entries)
    if unattended and deletes:
        _say("Refused: this preset deletes source files (mode 8). That needs a "
             "confirmation, which cannot be given unattended -- run it from the "
             "menu, or pass --dry-run.", "red")
        return 1
    if not unattended:
        _say(["\n", (title, "bold cyan"), f": {Path(manifest_path).name}"])
        _say(f"  {len(entries)} entry(ies)")
        if any(m == 8 for _, _, m in entries):
            _say("WARNING: manifest contains mode-8 entries (DELETES sources).", "red")
        if not _ask_yes_no("Run it now?", False):
            _say("Cancelled.", "dim")
            return 1
    ok = execute_manifest_workflow(cfg, entries, workflow, unattended=unattended)
    return 0 if ok else 1


#: The key of a preset saved with the owner's explicit yes to running mode 8 unattended
#: (v3.3, owner's decision 27/11/2026). Only the JSON value true counts.
UNATTENDED_REPLACE_KEY = "unattended_replace"
_UNATTENDED_QUESTION = ("Allow this preset to run unattended (--run-preset)? Each TIFF is replaced "
                        "in place by its compressed copy, with no backup.")


def _unattended_replace_allowed(entry: Dict, steps: List[JournalStep]) -> bool:
    """Whether a journal may replace sources with nobody there to confirm: it carries the saved
    yes (exactly True, a bool: a hand-edited "yes" is not one), and no step deletes anything
    (--delete-source is refused unattended whatever the preset says). What it may then do is
    mode 8 without --delete-source: each TIFF replaced by a file proven pixel-identical,
    staged, swapped by one rename -- nothing else removed."""
    return (entry.get(UNATTENDED_REPLACE_KEY) is True
            and not any(s.values.get("delete_source") for s in steps))


def _mode8_steps(commands) -> Tuple[bool, bool]:
    """(a step runs compress mode 8, a step passes --delete-source) of saved journal lines."""
    steps = [s for s in (_journal_step(c) for c in commands or []) if s is not None]
    return (any(s.values.get("mode") == 8 for s in steps),
            any(s.values.get("delete_source") for s in steps))


#: Where a yes keeps the lines it took --delete-source out of, so that a No (`[U]`) puts them
#: back exactly as they were saved (review of v3.3.0).
_DELETE_SOURCE_LINES_KEY = "commands_with_delete_source"
_DELETES_TAG = " [DELETES SOURCES]"
_REPLACES_TAG = " [REPLACES IN PLACE]"


def _label_for_lines(label: Optional[str], commands) -> str:
    """A mode-8 preset's label with the tag its lines really earn: `[DELETES SOURCES]` while a
    line passes --delete-source, `[REPLACES IN PLACE]` once none does (review of v3.3.0: the
    label kept `[DELETES SOURCES]` after --delete-source was taken out)."""
    base = str(label or "")
    for tag in (_DELETES_TAG, _REPLACES_TAG):
        if base.endswith(tag):
            base = base[:-len(tag)]
    mode8, deletes = _mode8_steps(commands)
    if deletes:
        return base + _DELETES_TAG
    return base + _REPLACES_TAG if mode8 else base


def _ask_unattended_replace(entry: Dict) -> Dict:
    """For a preset that runs mode 8: the question (default No). Yes stores the answer -- and
    takes --delete-source out of its lines, which can never run unattended (a .tiff source then
    stays next to its .tif), keeping the lines as saved. No (or no mode 8) takes an earlier yes
    away and puts those lines back. The label follows the lines. Returns the entry."""
    entry = dict(entry)
    mode8, deletes = _mode8_steps(entry.get("commands"))
    entry.pop(UNATTENDED_REPLACE_KEY, None)
    if not mode8:
        return entry
    question = _UNATTENDED_QUESTION
    if deletes:
        question += (" --delete-source is taken out of it (a .tiff source stays next to its "
                     ".tif; a No later, main menu 5 [U], puts it back).")
    if not _ask_yes_no(question, False, "red"):
        saved = entry.pop(_DELETE_SOURCE_LINES_KEY, None)
        if isinstance(saved, list) and all(isinstance(line, list) for line in saved):
            entry["commands"] = saved
            _say("--delete-source is back in its command line, as it was saved: from the menu "
                 "it deletes each .tiff source again.", "yellow")
        entry["label"] = _label_for_lines(entry.get("label"), entry.get("commands"))
        return entry
    if deletes:
        entry[_DELETE_SOURCE_LINES_KEY] = json.loads(json.dumps(entry["commands"]))
        switch = tw.cli_switch("delete_source", True)
        entry["commands"] = [[a for a in line if a != switch] for line in entry["commands"]]
        _say("--delete-source is out of this preset, also when it runs from the menu: a .tiff "
             "source stays next to its .tif.", "yellow")
    entry[UNATTENDED_REPLACE_KEY] = True
    entry["label"] = _label_for_lines(entry.get("label"), entry.get("commands"))
    return entry


def _redo_autofind(entry: Dict, steps: List[JournalStep]) -> Optional[int]:
    """AutoFind is redone on every Fuji journal run: the root and the patterns were saved
    with it, so a scheduled preset sees the sessions added since it was saved (a journal from
    an older version has no such data and replays what it saved). Only the Fuji workflows
    (2/3/4) search; their labels all start with "Fuji:". Menu 1 also journals kind "compress"
    but has a fixed folder and no AutoFind. The found sessions replace the --input-dir of
    each step; returns the exit code to stop with (1: the root is gone, 0: nothing found),
    or None to go on."""
    af = entry.get("autofind")
    is_fuji = (entry.get("kind") in ("copy_exif", "compress", "both")
               and str(entry.get("label") or "").startswith("Fuji:"))
    if not is_fuji:
        return None
    if not af:
        _say(f"Folders as saved on {entry.get('time')} (saved by an older version: "
             f"sessions added since are not included)", "yellow")
        return None
    root = Path(af["root"])
    if not root.is_dir():
        _say(f"AutoFind root is gone: {root}", "red")
        return 1
    folders = list(find_folders_by_pattern(root, af["patterns"]))     # its own order
    if not folders:
        _say(f"AutoFind: no matching folders under {root} -- nothing to do.", "yellow")
        return 0
    folder_str = ";".join(str(f) for f in folders)
    for step in steps:
        at = _option_at(step.args, "input_dir")
        if at is not None:
            i, words, _old = at
            step.args[i:i + words] = tw.cli_value("input_dir", folder_str)
    _say(f"AutoFind: {len(folders)} session(s) under {root}")
    return None


def _run_journal_steps(run_cmds: List[List[str]], unattended: bool) -> int:
    """The saved commands in order; a step that fails stops the rest (Copy EXIF must land
    before compress runs). 0 = every step exited 0."""
    for i, c in enumerate(run_cmds):
        if len(run_cmds) > 1:
            _say(f"\n=== Step {i + 1}/{len(run_cmds)} ===", "cyan")
        result = run_subprocess(c, stdin=subprocess.DEVNULL) if unattended else run_subprocess(c)
        if result != 0:
            _say(f"Step {i + 1} failed (exit {result}). Remaining steps skipped.", "red")
            return 1
    return 0


def _run_command_journal(entry: Dict, title: str, unattended: bool, dry_run: bool) -> int:
    """A journal of backend command lines (workflows 1-4 and 8), each [subcommand, *args],
    run by this Python with the backend next to this wizard -- the journal may have been
    written by another copy (see _journal_line)."""
    parsed = [_journal_step(c) for c in entry["commands"]]
    steps = [s for s in parsed if s is not None]
    if len(steps) != len(parsed):
        _say("Saved workflow cannot be replayed: its command line was recorded in a "
             "form this version does not recognise (an older version, or edited by hand). "
             "Run the workflow again from the menu and save it again.", "red")
        return 1

    stop = _redo_autofind(entry, steps)
    if stop is not None:
        return stop

    # What each step deletes is read from what its backend binds.
    deletes = (not dry_run) and any(_step_replaces_sources(s) for s in steps)
    if dry_run:
        for s in steps:
            if not s.values.get("dry_run"):
                s.args.append(tw.cli_switch("dry_run", True))
    if unattended and deletes:
        if not _unattended_replace_allowed(entry, steps):
            _say("Refused: this preset deletes or replaces source files (--delete-source or "
                 "mode 8). That needs a confirmation, which cannot be given unattended -- run "
                 "it from the menu, or pass --dry-run. A mode-8 preset without --delete-source "
                 "may run unattended once it is allowed: main menu 5, [U].", "red")
            return 1
        _say("This preset was saved with the permission to replace TIFFs in place unattended "
             "(mode 8, no --delete-source).", "yellow")

    run_cmds = [_backend_command(s.script, s.args) for s in steps]

    _say(f"\n{title}", "bold cyan")
    _say(f"  {entry.get('label') or ''}")
    _say(["  ", (f"saved {entry.get('time')}", "dim")])
    for c in run_cmds:
        _say(f"\n{_shown_command(c)}", "dim")
    if dry_run:
        _say("Note: --dry-run requested -- this is a simulation.", "yellow")
    else:
        _say("Note: dry-run is never inherited -- this runs for real.", "yellow")
    if deletes:
        _say("WARNING: this workflow DELETES or REPLACES source files (--delete-source / mode 8).", "red")
    if not unattended and not _ask_yes_no("Run it now?", False):
        _say("Cancelled.", "dim")
        return 1
    return _run_journal_steps(run_cmds, unattended)


def run_repeat_last(cfg) -> bool:
    """Re-run the last workflow (menu option 2), through the shared journal runner.

    The stored commands were built with dry-run stripped, so a repeat always
    runs for real. Manifest runs take their own path inside _run_journal: the CSV
    is re-read through the loader guards and re-executed, never replayed blind.
    """
    return _run_journal(cfg, _journal_snapshot(cfg), "Repeat last workflow") == 0


def _clean_preset_name(raw: str) -> Optional[str]:
    """Reject names that would be unusable or would corrupt the config: the
    key ends up in JSON and in a menu row, so control characters and
    runaway lengths are cut here rather than at display time."""
    name = (raw or "").strip().strip('"\'')
    if not name or len(name) > 40:
        return None
    if any(ord(ch) < 32 for ch in name):
        return None
    return name


# --- Script settings menu (main menu 6) ------------------------------

#: (overlay section, menu label, script whose OVERLAY_SPECS and PARAMS help it shows)
_OVERLAY_MENU = [
    ("compress_tiff_zip", "Compress TIFFs (compress_tiff_zip.py)", "compress_tiff_zip.py"),
    ("copy_exif", "Copy EXIF (copy_exif_to_tiff.py)", "copy_exif_to_tiff.py"),
    ("generate_thumbnails", "Generate thumbnails (generate_thumbnails.py)", "generate_thumbnails.py"),
    ("convert_tiff", "This wizard (tiff_workflow/wizard.py)", None),
]

_CONVERT_SETTING_HELP = {
    "WORKER_MEMORY_FRACTION": "Share of the available memory the Python workflows' parallel workers may use; 0 = no cap.",
    "WORKER_MEMORY_LIMIT": "Which memory reading that share is taken from: both, commit or physical.",
    "PADDED_ZIP_LEVEL": "ZIP level 1-9 of the padded 16 -> 8-bit conversion; lower = faster, a little larger.",
    "DIAGNOSE_CACHE": "Diagnose remembers each TIFF's verdict between runs.",
    "CONVERT_TIMEOUT_S": "Base timeout (seconds) of a magick depth/format conversion.",
    "COMPARE_TIMEOUT_S": "Base timeout (seconds) of a magick compare (RMSE).",
    "TIMEOUT_S_PER_MB": "Seconds added to a whole-file magick/exiftool timeout per MB of input.",
}


def _convert_tiff_script_values() -> Dict[str, object]:
    """The value each overlay-able convert_tiff.py setting has WRITTEN in this file (the live
    module value may already be the overlay's)."""
    try:
        text = Path(__file__).read_text(encoding="utf-8")
    except OSError:
        return {}
    out: Dict[str, object] = {}
    for name in _OVERLAY_SETTINGS:
        m = re.search(rf"^{name} = (.+?)\s*(?:#.*)?$", text, re.M)
        if m:
            try:
                out[name] = ast.literal_eval(m.group(1))
            except (ValueError, SyntaxError):
                pass
    return out


def _read_overlay_data(path: Path):
    """(data, problem): the whole overlay file as a dict ({} when it does not exist yet), or
    ({}, why) when it exists and cannot be read as a JSON object -- never to be overwritten."""
    if not path.is_file():
        return {}, None
    try:
        # The same hook as the scripts' reader: a file they refuse (keys that differ only in
        # case, an empty key) is refused here too, never opened for editing (v3.1, W-O6).
        data = json.loads(path.read_text(encoding="utf-8-sig"), object_pairs_hook=_overlay_object_pairs)
    except (OSError, ValueError) as e:
        return {}, str(e)
    if not isinstance(data, dict):
        return {}, "it is not a JSON object"
    return data, None


def _overlay_menu_rows(section: str, script: Optional[str]):
    """[(name, spec, script value, help)] of one section, in the script's own order."""
    if script is None:
        values = _convert_tiff_script_values()
        return [(n, s, values.get(n), _CONVERT_SETTING_HELP.get(n, ""))
                for n, s in _OVERLAY_SETTINGS.items()]
    defaults = _backend_param_defaults(script)
    helps = _backend_param_help(script)
    return [(n, s, defaults.get(n), helps.get(n, "")) for n, s in _backend_overlay_specs(script).items()]


def _v31_name(name: str) -> str:
    """The name a backend setting of v3.0.0 has since v3.1: ZipSubfolderName ->
    zip_subfolder_name (T7). Anything else comes back lower-cased, matching nothing."""
    return re.sub(r"(?<=[a-z0-9])(?=[A-Z])", "_", name).lower()


def _overlay_json_value(spec: str, parsed, checked):
    """What the file stores: the JSON value the user meant (an intstr is a JSON int; a path
    left empty is null), normalised the way the scripts read it."""
    kind = spec.partition(":")[0]
    if kind == "intstr":
        return parsed
    if kind == "path?":
        return None if parsed is None else checked
    return checked


def _edit_overlay_section(path: Path, section: str, label: str, script: Optional[str]) -> None:
    rows = _overlay_menu_rows(section, script)
    if not rows:
        _say(f"No setting of {label} can be changed from the settings file "
                f"(its OVERLAY-SPECS block could not be read).")
        return
    while True:
        data, problem = _read_overlay_data(path)
        if not problem and data.get(section) is not None and not isinstance(data.get(section), dict):
            problem = f"the '{section}' entry is not an object"
        if problem:
            _say(f"{path} cannot be read ({problem}). Fix or delete it first; nothing was "
                    f"written, and the scripts ignore it meanwhile.")
            return
        sect = data.get(section) or {}
        _say(f"{label} -- its settings ('script' = the value written in the script, "
                f"'file' = this settings file):")
        for n, (name, spec, script_value, help_text) in enumerate(rows, 1):
            if name in sect:
                ok, _checked = _setting_checked(script, name, spec, sect[name])
                file_part = json.dumps(sect[name], ensure_ascii=False) + ("" if ok else "  (REFUSED: the scripts keep their own value)")
            else:
                file_part = "-"
            _say(f"  {n:>2}. {name} = script: {json.dumps(script_value, ensure_ascii=False)} | "
                    f"file: {file_part} | {spec}")
            if help_text:
                _say(f"        {help_text}")
        # A name the scripts do not take is ignored by them with a warning at every run; say
        # it here too -- above all the names of v3.0.0 (T7), which look like settings.
        known = {r[0] for r in rows}
        stray = [k for k in sect if k not in known]
        if stray:
            _warn("In the file but not a setting of this script, so ignored: " + "; ".join(
                f"{k} (written {_v31_name(k)} since v3.1: change it here and the old name goes)"
                if _v31_name(k) in known else k for k in stray))
        pick = _ask("Number to change (0 = back)", "0")
        if pick in ("", "0"):
            return
        if not pick.isdigit() or not 1 <= int(pick) <= len(rows):
            _say(f"No setting {pick!r}.")
            continue
        name, spec, script_value, help_text = rows[int(pick) - 1]
        expected = _overlay_value(spec, object())[1]
        text = _ask(f"New value for {name} ({expected}; '-' = back to the script's value; "
                       f"empty = no change)", "")
        if text == "":
            continue
        # the same setting under its name of v3.0.0 goes with any change of it
        old_names = [k for k in sect if k != name and _v31_name(k) == name]
        if text == "-":
            if name not in sect and not old_names:
                continue
            new_sect = {k: v for k, v in sect.items() if k != name and k not in old_names}
            stored = None
        else:
            try:
                parsed = _parse_setting_text(spec, text)
            except ValueError as e:
                _say(f"Not changed: {e}.")
                continue
            ok, checked = _setting_checked(script, name, spec, parsed)
            if not ok:
                _say(f"Not changed: {name} must be {checked}.")
                continue
            stored = _overlay_json_value(spec, parsed, checked)
            new_sect = {k: v for k, v in sect.items() if k not in old_names}
            new_sect[name] = stored
        if new_sect:
            data[section] = new_sect
        else:
            data.pop(section, None)
        try:
            _write_json_file(path, data, ".tiff_workflow_settings_", ensure_ascii=False)
        except OSError as e:
            _say(f"Could not write {path}: {e}")
            return
        _say(f"{name}: " + ("back to the script's value" if text == "-"
                               else f"{json.dumps(stored, ensure_ascii=False)} (settings file)"))
        # discovery skips this toolkit's own folders: a changed folder name counts at once
        _refresh_tool_output_parts()
        if section == "convert_tiff":
            _say("This wizard's own settings apply the next time the wizard starts.")


def script_settings_menu(cfg) -> None:
    """Main menu 6: the scripts' own settings (folder names, timeouts, thumbnail defaults, ...)
    changed in `.tiff_workflow_settings.json` instead of the .py files. Every script
    checks each value again when it starts and never takes a safety or per-run setting from
    the file (mode, safe_mode, overwrite, delete_source, workers, ...)."""
    env = os.environ.get(_SETTINGS_OVERLAY_ENV)
    if env is not None and not env.strip():
        _say(f"The settings overlay is OFF: {_SETTINGS_OVERLAY_ENV} is set and empty. "
                f"Unset it to use a settings file.")
        return
    path = _settings_overlay_path()
    if path is None:                # the variable is set and empty: said above
        return
    data, problem = _read_overlay_data(path)
    if problem:
        _say(f"{path} cannot be read ({problem}). Fix or delete it first; nothing was "
                f"written, and the scripts ignore it meanwhile.")
        return
    _say("Script settings -- the scripts' own defaults, without editing them.")
    _say(f"File: {path}" + ("" if path.is_file() else "  (does not exist yet; the first change creates it)"))
    _say("A change applies to the next run of that script. A value typed on a command line, "
            "and everything this wizard asks per run, still wins. Deletion, overwriting, safe "
            "mode and the other safety settings are never taken from this file.")
    while True:
        for n, (_section, label, _script) in enumerate(_OVERLAY_MENU, 1):
            _say(f"  {n}. {label}")
        pick = _ask("Which script's settings (0 = back)", "0")
        if pick in ("", "0"):
            return
        if not pick.isdigit() or not 1 <= int(pick) <= len(_OVERLAY_MENU):
            _say(f"No entry {pick!r}.")
            continue
        section, label, script = _OVERLAY_MENU[int(pick) - 1]
        _edit_overlay_section(path, section, label, script)


def presets_menu(cfg) -> None:
    """Named snapshots of the last workflow (main menu option 5), so several
    recurring jobs (a nightly manifest sync, a one-off shoot) can coexist
    instead of overwriting the single 'last workflow' slot. Saving stores a copy
    of the journal; running goes through the same _run_journal as 'Repeat last
    workflow', so the two cannot drift apart."""
    while True:
        presets = dict(cfg.config.presets or {})
        names = sorted(presets)

        if names:
            _table([{"name": "#", "justify": "right", "style": "dim"}, {"name": "Name", "style": "bold"},
                    {"name": "Workflow"}, {"name": "Saved", "style": "dim"}],
                   [[str(i), name, presets[name].get("label", ""), presets[name].get("saved_at", "")]
                    for i, name in enumerate(names, 1)],
                   panel={"title": ("Presets", "bold"), "border_style": "green"},
                   show_header=True, header_style="bold cyan", box=BOX_SIMPLE)
        else:
            _say("\nNo presets saved yet.", "dim")
        _say([("[number]", "bold"), " run  ", ("[S]", "bold"), " save last workflow as preset  ",
              ("[U]", "bold"), " allow mode 8 unattended  ", ("[D]", "bold"), " delete  ",
              ("[B]", "bold"), " back"])
        choice = _ask("Presets", style="")

        upper = choice.upper()
        if not choice or upper == "B":
            return

        if upper == "S":
            snapshot = _journal_snapshot(cfg)
            if not _journal_runnable(snapshot):
                _say("Nothing to save yet: run a workflow first.", "yellow")
                continue
            _say(snapshot.get("label") or "", "dim")
            raw_name = _ask("Preset name", style="")
            name = _clean_preset_name(raw_name)
            if not name:
                _say("Invalid name (empty, too long, or contains control characters).", "red")
                continue
            if name in presets and not _ask_yes_no("Replace it?", False):
                continue
            presets[name] = _ask_unattended_replace(
                {**snapshot, "saved_at": time.strftime("%Y-%m-%d %H:%M")})
            cfg.config.presets = presets
            cfg.save_config()
            _say(f"Preset '{name}' saved.", "green")
            continue

        if upper == "U":
            if not names:
                continue
            target = _ask("Which number?", style="")
            if not target.isdigit() or not 1 <= int(target) <= len(names):
                _say("No preset with that number.", "red")
                continue
            name = names[int(target) - 1]
            if presets[name].get("kind") == "manifest":
                _say(f"Preset '{name}' is a manifest: it cannot be allowed -- its rows are read "
                     "when it runs, and a manifest with a mode-8 row never runs unattended.",
                     "yellow")
                continue
            if not _mode8_steps(presets[name].get("commands"))[0]:
                _say(f"Preset '{name}' does not run mode 8: it needs no permission.", "yellow")
                continue
            presets[name] = _ask_unattended_replace(presets[name])
            cfg.config.presets = presets
            cfg.save_config()
            allowed = presets[name].get(UNATTENDED_REPLACE_KEY) is True
            _say(f"Preset '{name}': " + ("may run unattended (--run-preset)." if allowed
                                         else "runs from the menu only."), "green")
            continue

        if upper == "D":
            if not names:
                continue
            target = _ask("Delete which number?", style="")
            if not target.isdigit() or not 1 <= int(target) <= len(names):
                _say("No preset with that number.", "red")
                continue
            name = names[int(target) - 1]
            if _ask_yes_no(f"Delete preset '{name}'?", False):
                del presets[name]
                cfg.config.presets = presets
                cfg.save_config()
                _say(f"Preset '{name}' deleted.", "green")
            continue

        if choice.isdigit() and 1 <= int(choice) <= len(names):
            name = names[int(choice) - 1]
            _run_journal(cfg, presets[name], f"Preset: {name}")
            continue

        _say("Not a valid option.", "red")


def _overlay_notice() -> None:
    """What the settings file changed in THIS file's own settings (applied at import), and every
    entry it refused -- said once at start-up, never when there is nothing to say."""
    result = _SETTINGS_OVERLAY
    if result.get("applied"):
        _say(f"Script settings overlay: {result['path']}: {len(result['applied'])} value(s): "
             f"{', '.join(sorted(result['applied']))}")
    for warning in result.get("warnings", ()):
        _say(f"WARNING: settings overlay: {warning}", "yellow")


def main(argv: Optional[List[str]] = None) -> None:
    """The wizard: the menu, or what --run-preset, --list-presets or --version ask (`argv`,
    sys.argv[1:] when None). A backend's subcommand never comes here: tiff_workflow/cli.py
    runs it without importing this module."""
    # Plain print() on a legacy Windows console (cp850/cp1252) raises
    # UnicodeEncodeError on non-ANSI paths (e.g. 横浜) -- a crash in the middle of a
    # workflow: errors="replace". A redirected output (`--run-preset ... > log.txt`) is
    # UTF-8, as the backends' (audit round 31: it was the ANSI code page, every Japanese
    # name in it '?' -- the wizard's own lines and the backend lines it streams).
    tw.setup_console()

    parser = argparse.ArgumentParser(
        prog="convert_tiff.py",
        description="TIFF Workflow Manager -- interactive wizard for TIFF compression, "
                    "EXIF copy, diagnostics and cleanup.",
        epilog="Run without arguments to start the interactive wizard. A backend runs "
               "directly as `convert_tiff.py compress|copy-exif|thumbnails [options]` "
               "(--help after the name lists its options). "
               "See README.md and docs/README_convert_tiff_py.md for full documentation.",
    )
    parser.add_argument("--run-preset", metavar="NAME",
                        help="Run a saved preset without the menu (Task Scheduler) and exit")
    parser.add_argument("--list-presets", action="store_true",
                        help="List saved presets and exit")
    parser.add_argument("--dry-run", action="store_true",
                        help="With --run-preset: simulate instead of running")
    parser.add_argument("--version", action="version",
                        version=f"{TOOLKIT_NAME} {TOOLKIT_VERSION}",
                        help="Print the release and exit")
    args = parser.parse_args(argv)

    # A stray --dry-run would otherwise be ignored -- the worst outcome is a real
    # run for someone who asked for a simulation. Same rule as jxl-photo.
    if args.dry_run and not args.run_preset:
        parser.error("--dry-run only applies together with --run-preset")

    cfg = ConfigManager()

    # Read-only listing: no environment panel, so it works even on a machine where
    # the tools are not on PATH.
    if args.list_presets:
        presets = cfg.config.presets or {}
        if not presets:
            print("No presets saved. Run a workflow, then save it from menu 5.")
        for name in sorted(presets):
            preset = presets[name]
            saved = preset.get("saved_at", "")
            line = f"    {preset.get('label', '')}" + (f"  (saved {saved})" if saved else "")
            if preset.get(UNATTENDED_REPLACE_KEY) is True:
                line += "  [runs unattended: replaces in place]"
            print(f"{name}\n{line}")
        sys.exit(0)

    _overlay_notice()
    if not args.dry_run:
        # the alias folders of a wizard that was killed (round 45's m7): on another volume
        # than the photos each alias is a whole copy of a TIFF
        for line in tw.alias_sweep_lines(tempfile.gettempdir()):
            print(line)

    if args.run_preset:
        presets = cfg.config.presets or {}
        if args.run_preset not in presets:
            available = ", ".join(sorted(presets)) or "(none saved)"
            print(f"ERROR: no preset named '{args.run_preset}'. Available: {available}")
            sys.exit(2)
        sys.exit(_run_journal(cfg, presets[args.run_preset], f"Preset: {args.run_preset}",
                              unattended=True, dry_run=args.dry_run))

    show_environment_panel(cfg)

    # A new release? Menu runs only: --run-preset, --list-presets and --version have
    # returned above and never ask the network. Asked in the background: the menu waits half
    # a second at most; until the answer is in it shows the one an earlier run kept.
    cfg.update_poll = _update_check_start(cfg)
    upd = cfg.update_poll(0.5)
    if upd:
        _say(upd[0], "yellow")
        cfg.update_available = (cfg.config.update_latest_seen, upd[1])
    _menu_loop(cfg)


# The workflows of "1 New workflow", by the key show_menu returns. Lambdas: the functions
# are looked up when the workflow starts, so a test that replaces one reaches it.
_WORKFLOWS = {
    "1": lambda cfg: run_free_compress(cfg),
    "2": lambda cfg: _run_exif_or_compress(cfg, "copy_exif"),
    "3": lambda cfg: _run_exif_or_compress(cfg, "compress"),
    "4": lambda cfg: _run_exif_or_compress(cfg, "both"),
    "5": lambda cfg: run_undo_old_tiffs(cfg),
    "6": lambda cfg: run_purge_old_tiffs(cfg),
    "7": lambda cfg: run_diagnose_tiffs(cfg),
    "8": lambda cfg: run_generate_thumbnails(cfg),
}


def _menu_loop(cfg) -> None:
    """The main menu until 0 (Exit)."""
    while True:
        choice = show_main_menu(cfg)

        if choice == "0":
            _say("Done.", "dim")
            break

        if choice == "U":
            import webbrowser
            try:
                webbrowser.open(cfg.update_available[1])
            except Exception:
                _say(f"Could not open a browser: {cfg.update_available[1]}", "yellow")
            continue

        if choice == "4":
            show_environment_panel(cfg)
            # ...and the releases, now (the daily background ask may be a day old).
            line, notice = _update_check_now(cfg)
            _say(line, "yellow" if notice else "")
            cfg.update_poll = None          # this answer stands
            cfg.update_available = ((cfg.config.update_latest_seen, notice[1])
                                    if notice else None)
            continue

        if choice == "5":
            presets_menu(cfg)
            continue

        if choice == "6":
            script_settings_menu(cfg)
            continue

        if choice == "3":
            run_manifest_workflow(cfg)
            continue

        if choice == "2":
            run_repeat_last(cfg)
            continue

        # choice == "1": New workflow -- pick the type
        wf = show_menu()
        if wf in _WORKFLOWS:
            _WORKFLOWS[wf](cfg)


def run(argv: Optional[List[str]] = None) -> int:
    """The wizard as the entry point starts it (tiff_workflow/cli.py): main() with `argv`.
    Ctrl+C at a question ends it with "Interrupted." and exit code 1. What prints and exits
    (--help, --version, --list-presets, --run-preset) ends in SystemExit with its code, as
    argparse does."""
    try:
        main(argv)
    except KeyboardInterrupt:
        _say("\nInterrupted.", "dim")
        return 1
    return 0


if __name__ == "__main__":      # python -m tiff_workflow.wizard
    sys.exit(run())
