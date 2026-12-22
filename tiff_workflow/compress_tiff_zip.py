"""compress_tiff_zip.py -- TIFF -> ZIP/Deflate, lossless and verified.

    python convert_tiff.py compress --mode 9 --input-dir <folder> [--dry-run]

Modes: 0 in place (one folder, originals kept in OLD_TIFFs/), 1 ZIP/ subfolder, 2 flat
output, 3 ZIP/ subfolder (recursive), 4 sibling folder (_TIFF -> _ZIP), 5 ZIP/ next to the
parent, 6/7 inside an _EXPORT folder, 8 replace in place (no backup, pixel-verified),
9 in place recursive (originals kept in OLD_TIFFs/).

The command line (v3.1): `--name value`, every yes/no as `--x` / `--no-x`, also as
`python -m tiff_workflow.compress_tiff_zip ...`; `--help` lists the options.
tools/legacy_args.py translates a line of v3.0.0 or of the .ps1 (`-Name value`,
`-SafeMode:$false`). Exit code 0 when every file went right, 1 when any file failed or an
input folder does not exist, 2 when the command line cannot run as written.
docs/README_compress_tiff_zip.md has the reference.

An already compressed TIFF is skipped. --recompress-zip also rewrites one compressed with
ZIP/Deflate WITHOUT a predictor (Capture One's exports) and keeps the new file only when it is
at least --recompress-min-saving percent smaller; --include-folders limits any mode to the
folders of the given names (--include-folders TIFF16).

The irreversible step comes last: an original leaves its place only after its replacement
is written, checked and sitting next to it on the same volume, and the swap is one rename.
A file that takes its original's place keeps the original's modification time.
"""

import json
import os
import re
import signal
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime
from typing import NamedTuple, Optional

from . import common as tw
from .common import P

# -- CLI PARAMETERS -----------------------------------------------
# The defaults are the settings of this script: edit them here, or leave the file alone
# and put them in .tiff_workflow_settings.json (the names in OVERLAY_SPECS).
PARAMS = (
    P("mode", "int", -1, help="required: 0-9 (the default only means: not given)"),

    P("input_dir", "str", "."),

    # Output path control
    P("output_dir", "str", "", help='"" = in-place (modes 0/8), or flat root (mode 2)'),
    P("zip_suffix", "str", "_ZIP", help="Mode 4: folder rename suffix"),
    P("zip_subfolder_name", "str", "ZIP", help="Mode 1/3: subfolder name"),
    P("export_marker", "str", "_EXPORT", help="Modes 6/7"),
    P("export_zip_subfolder", "str", "ZIP", help="Mode 6: subfolder inside _EXPORT"),
    P("export_tiff_subfolder", "str", "TIFF", help="Mode 7: TIFF subfolder inside _EXPORT"),

    # Behavior
    P("workers", "int", 8, lo=1, hi=64),
    P("cap_workers", "int", 0, lo=0, hi=64, help="0 = no cap; >0 = clamp parallel workers to this value"),
    P("dry_run", "switch"),
    P("safe_mode", "bool", True, help="skip TIFFs with a second full-size page (a smaller preview page stays in and is kept)"),
    P("skip_lzw_as_compressed", "bool", False, help="true = treat LZW as already compressed"),
    P("recompress_zip", "switch", help="Also rewrite TIFFs already ZIP-compressed WITHOUT a predictor (Capture One exports); a file is kept only when it comes out smaller"),
    P("recompress_min_saving", "float", 1.0, lo=0, hi=50, help="--recompress-zip keeps a rewritten file only when it is at least this many percent smaller"),
    P("zip_level", "int", 7, lo=1, hi=9, help="ZIP (Deflate) level 1-9: lower writes faster and a little larger, the pixels are the same (7 = what ImageMagick writes when it is not told)"),
    P("zip_predictor", "str", "on", choices=("on", "auto"), help="on = always the ZIP predictor; auto = a sample of each file decides with or without it, whichever is smaller (the file is still written once)"),
    P("overwrite", "switch"),
    P("delete_source", "switch"),
    P("force_parallel", "switch", help="accepted for old command lines; parallel is the default"),
    P("force_sequential", "switch", help="one file at a time"),
    P("staging_dir", "str", ""),
    P("duplicate_action", "str", "Numbered", choices=("Skip", "Numbered", "Overwrite")),
    P("magick_timeout", "int", 30),
    P("exclude_folders", "str", "", help="';'-separated folder NAMES to skip during discovery (any mode)"),
    P("include_folders", "str", "", help="';'-separated folder NAMES: only the TIFFs inside a folder of one of these names (any mode)"),

    # Thumbnail generation
    P("generate_thumbnail", "switch", help="Generate embedded thumbnail in TIFF"),
    P("thumb_size", "int", 256, help="Thumbnail size in pixels"),
    P("thumb_quality", "str", "85", help="JPEG quality for thumbnail"),
    P("thumb_format", "str", "jpg", help="Thumbnail format (jpg, png, etc.)"),
    P("thumb_page", "int", 1, help="Output page position for the embedded thumbnail; must be >= 1 (after the main image)"),
    P("skip_compressed_with_thumb", "switch", help="Skip TIFFs that are already compressed AND have thumbnail"),
    P("srgb_profile", "str", "", help='ICC profile used to convert wide-gamut sources; "" = auto-detect'),
    P("worker_memory_fraction", "float", 0.8, help="Cap parallel workers so their ImageMagick processes fit in this share of free memory; 0 = no cap"),
    P("input_dir_file", "str", "", help="UTF-8 text file, one input folder per line (the wizard uses it when --input-dir would exceed the command-line limit)"),
    P("restore_stranded", "switch", help="Move originals stranded in OLD_TIFFs/ (nothing left in their place) back where they came from"),
)

# Settings overlay (.tiff_workflow_settings.json): the ONLY names it can change in this script,
# each with the type/range it must have. Never a safety or per-run setting (mode, input_dir,
# output_dir, staging_dir, workers, dry_run, safe_mode, skip_lzw_as_compressed, overwrite,
# delete_source, ...): tests/test_settings_overlay.py pins that.
# OVERLAY-SPECS-BEGIN
OVERLAY_SPECS = {
    "zip_suffix": "name",
    "zip_subfolder_name": "name",
    "export_marker": "name",
    "export_zip_subfolder": "name",
    "export_tiff_subfolder": "name",
    "cap_workers": "int:0:64",
    "magick_timeout": "int:1:",
    "thumb_size": "int:1:",
    "thumb_quality": "intstr:1:100",
    "thumb_format": "name",
    "srgb_profile": "path?",
    "worker_memory_fraction": "float:0:2",
    "recompress_min_saving": "float:0:50",
    "zip_predictor": "choice:on|auto",
    "zip_level": "int:1:9",
}
# OVERLAY-SPECS-END

SCRIPT_NAME = "compress_tiff_zip"

# OLD_TIFFs holds the PRISTINE originals that modes 0/9 archived. Excluded from discovery in
# EVERY mode, matched RELATIVE to the scan root: pointing the tool AT an OLD_TIFFs folder on
# purpose still works.
TOOL_OUTPUT_NAMES = ("OLD_TIFFs", "OLD_TIFF")
# What discovery skips, the same way: those, and the wizard's OLD_PADDED (the 16-bit originals
# of its padded conversion; audit round 31). Only TOOL_OUTPUT_NAMES hold this tool's own
# originals: the stranded check looks for them there and nowhere else.
SKIPPED_BACKUP_NAMES = TOOL_OUTPUT_NAMES + (tw.PADDED_BACKUP_DIR,)

# Mode 8's own staging folders: `_cs8_<8 hex>` is the short form; the long
# `compress_staging*_<32 hex>` form is still matched so a folder left behind by an old
# version is not picked up as input.
_STAGING_DIR_RE = re.compile(
    r"[\\/](compress_staging(_mode8)?_[0-9a-f]{32}|_cs8_[0-9a-f]{8})([\\/]|$)", re.I)

# The overlay names that decide where an output lands (see the "would write over its own
# source" refusal).
_OVERLAY_PATH_NAMES = ("zip_suffix", "zip_subfolder_name", "export_marker", "export_zip_subfolder",
                       "export_tiff_subfolder")

# By its plain name magick.exe opens no longer path (behind the \\?\ prefix it does, but reads a `[ ]` there
# as a pattern). In tw.path_units, not len().
MAX_PATH_CHARS = 259
TEMP_SIBLING_CHARS = 26  # ".<8 hex>_<12 hex>.tif"

# A copy mode's output that is its own source by another path (audit round 51, A-6): the common
# module's words, which copy-exif says too (tw.output_is_source).
OUTPUT_IS_SOURCE = tw.OUTPUT_IS_SOURCE
OUTPUT_MAYBE_SOURCE = tw.OUTPUT_MAYBE_SOURCE
# Mode 2's discovery: a file whose folder the system cannot compare with --output-dir (F-6, B2)
FOLDER_MAYBE_OUTPUT = "cannot tell whether its folder is the output folder - left out"

# --recompress-zip remembers the files whose rewrite was not kept (the predictor makes some
# images larger: +39 % on one Capture One export), so a later run skips them without reading
# them again. One file per user, in the profile; TIFFWORKFLOW_NO_GAIN names another file, and
# set but blank turns the memory off (the tests and the battery). A file that changed (size or
# write time) is tried again; deleting the memory file forgets everything.
NO_GAIN_FILE = ".tiff_workflow_no_gain.json"
NO_GAIN_ENV = "TIFFWORKFLOW_NO_GAIN"

# The predictor probe (tw.predictor_probe) says "without the predictor" only when its sample
# without it is more than this share smaller; a closer call keeps the predictor (today's
# choice). Measured 15/11/2026 on 53 real files: the close calls were a Capture One export
# (-0.6 % in the sample, -3.8 % on the file: written, and refused by the exact size gate) and a
# Windows Photo file (0.8 % on the file): this margin sends both to the predictor.
PREDICTOR_PROBE_MARGIN = 0.02


class Run:
    """The state of one run: options, log, counters, and what an interrupt has to undo."""

    def __init__(self, opt, log, overlay_applied):
        self.opt = opt
        self.log = log
        self.overlay_applied = overlay_applied
        self.run_id = tw.new_run_id()
        self.srgb_profile = None
        self.exclude_names = []
        self.include_names = []
        # --recompress-zip: the batch read of the ZIP files' predictors ({lower path:
        # RecompressFacts}; a file missing from it is read alone), the no-gain memory (None
        # when off), and the recompressed files that landed ({final_dst lower: (bytes before,
        # bytes after)}) for the summary.
        self.recompress_facts = {}
        self.no_gain = None
        self.recompressed = {}
        # --zip-predictor auto: how many written files came out with / without the predictor
        self.predictor_chosen = {2: 0, 1: 0}
        self.parallel = not opt["force_sequential"]
        # The staging folder of this run: --staging-dir, or mode 8's own folder
        # (_default_mode8_staging). Every step reads it HERE: the plan writing into one
        # folder and the move looking in another skipped every file without a word.
        self.staging = opt["staging_dir"]
        self.counter = self.total = 0
        self.ok = self.skip = self.multi = self.warn = self.err = self.dry = 0
        self.stranded = self.restored = 0
        self.multi_paths = []
        # Folders an interrupt removes THIS run's staged files from (names with its id).
        self.cleanup_dirs = []
        # Temp siblings this run writes next to the photos (<name>.<run id>_<12 hex>.tif).
        self.temp_files = set()
        # Originals moved to OLD_TIFFs/ whose compressed copy has not landed yet
        # ({"backup", "original", "final_dst"}): an interrupt puts them back. Checked
        # against the DISK at that time, so a stale entry is a no-op, never a wrong restore.
        self.moved_originals = []
        self.created_default_staging = False
        # Compressed copies kept because their original vanished before they could land
        # (owner's decision 42): named in their ERROR line, never removed by this run's
        # clean-up (cleanup_after_stop, cleanup_run_files).
        self.kept_copies = set()
        # mode 8: the names of the .tiff sources _note_tiff_left kept
        self.tiffs_left = []
        # what the sweep set aside next to the photos (B-4): a photo's ERROR line names it
        self.swept = tw.Swept([], [], [])
        # mode 8: {folder lower: [folder, files, bytes]} of the staging folders an earlier
        # run left in the photo tree (E-3: reported, never removed)
        self.earlier_staging = {}

    def count(self, line):
        """Log one result line with its [n/total] prefix and count it."""
        self.counter += 1
        kind = tw.result_kind(line)
        if kind is tw.Kind.OK:
            self.ok += 1
        elif kind is tw.Kind.SKIP:
            self.skip += 1
        elif kind is tw.Kind.MULTI:
            self.multi += 1
        elif kind is tw.Kind.ERROR:
            self.err += 1
        elif kind is tw.Kind.WARN:
            self.warn += 1
        elif kind is tw.Kind.DRY:
            # counted on its own -- nothing was written
            self.dry += 1
        self.log(f"[{self.counter}/{self.total}] {line}", kind.level)

    def error(self, text):
        """Count an error and log it, in one step: an error that is logged but not
        counted ends in exit code 0, and the wizard reads that as success."""
        self.err += 1
        self.log(text, "ERROR")

    def uncount(self, line):
        """The mirror of count: take back the OK or WARN of a result whose file did not land
        after all (its landing failed; the ERROR that says so is counted by error()). The
        file was still processed: `counter` is not touched. Called on the caller's thread,
        only for a line count() took (audit round 34: a file held open by another program
        was counted OK and error at once)."""
        kind = tw.result_kind(line)
        if kind is tw.Kind.OK:
            self.ok -= 1
        elif kind is tw.Kind.WARN:
            self.warn -= 1

    def summary(self):
        """The end-of-run tally plus the multi-page list. Also printed by the early
        "nothing to do" exits: a folder where every file was correctly skipped must not end
        on a bare WARN that reads like a failure."""
        log = self.log
        log("")
        log("-" * 50)
        dry = f" | {self.dry} dry-run (nothing written)" if self.dry > 0 else ""
        log(f"Done: {self.ok} OK | {self.skip} skipped | {self.multi} multi-page (not touched) | "
            f"{self.warn} warnings | {self.err} errors | {self.counter}/{self.total} processed{dry}")
        if self.recompressed:
            before = sum(b for b, _a in self.recompressed.values())
            after = sum(a for _b, a in self.recompressed.values())
            log(f"Recompressed: {len(self.recompressed)} file(s), {_size_text(before)} -> "
                f"{_size_text(after)} ({_size_text(before - after)} saved, "
                f"{_percent(after, before)})")
        if self.predictor_chosen[1] or self.predictor_chosen[2]:
            log(f"ZIP predictor chosen per file: {self.predictor_chosen[2]} with, "
                f"{self.predictor_chosen[1]} without (the smaller in a sample of each)")
        if self.stranded > self.restored:
            log(f"STRANDED: {self.stranded - self.restored} original(s) still in OLD_TIFFs with "
                f"nothing in their place -- see the STRANDED lines above", "WARN")
        self.multi_list()

    def multi_list(self):
        if self.multi > 0:
            self.log("")
            self.log("-- Multi-page TIFFs found (not compressed - review manually):")
            for p in sorted(self.multi_paths, key=str.lower):
                self.log(f"   {p}", "WARN")


_size_text = tw.size_text


def _percent(after, before):
    """How much `after` differs from `before`: -10.7%, +39.4%."""
    return f"{(after - before) * 100.0 / before:+.1f}%" if before else "?"


# -- The no-gain memory of --recompress-zip ---------------------------

class NoGainMemory:
    """The files --recompress-zip rewrote and did not keep, so the next run does not read them
    again: {lower-case path: {"size", "mtime_ns", "date", "release", "zip_levels"}} in a JSON
    file. Read once at the start; the caller's thread records each no-gain result (a worker
    never writes it) and the run saves once, at its end or after an interrupt. A memory file
    that cannot be read is an empty memory and a WARN, never a stopped run.

    The ZIP level counts (v3.3, review): a file that did not shrink at one --zip-level is tried
    again at another, and its entry then lists both levels. An entry written by v3.2 has no
    "zip_levels": v3.2 wrote without -quality, ImageMagick's own level, which level 7 writes
    byte for byte (V32_LEVEL)."""

    VERSION = 1
    #: The level of an entry without "zip_levels" (v3.2): a fact about what v3.2 wrote, not a
    #: setting -- the default is opt["zip_level"], from the PARAMS table.
    V32_LEVEL = 7

    def __init__(self, path, log, zip_level):
        self.path = path
        self.log = log
        self.zip_level = zip_level
        self.files = {}         # what was read at the start
        self.new = {}           # what this run found, saved by save()

    @classmethod
    def open(cls, log, zip_level):
        """The memory of this user (or TIFFWORKFLOW_NO_GAIN's file), for a run that writes at
        `zip_level`; None when the variable is set but blank (no memory)."""
        env = os.environ.get(NO_GAIN_ENV)
        if env is not None and not env.strip():
            return None
        if env is not None:
            path = env.strip()
        else:
            # Without USERPROFILE (a task started with an empty environment) the profile is
            # '~' unexpanded: the memory would land in a '~' folder of the current one.
            home = tw.user_profile_dir()
            if not os.path.isabs(home):
                log("no user profile folder (USERPROFILE is not set): the no-gain memory of "
                    "--recompress-zip is off for this run", "WARN")
                return None
            path = os.path.join(home, NO_GAIN_FILE)
        memory = cls(path, log, zip_level)
        memory.files = memory._read(warn=True)
        return memory

    @classmethod
    def _levels(cls, entry):
        """The ZIP levels an entry was found no gain at (v3.2's entry: V32_LEVEL)."""
        levels = entry.get("zip_levels")
        if levels is None:
            return {cls.V32_LEVEL}
        if not isinstance(levels, list):
            return set()
        return {n for n in levels if isinstance(n, int) and not isinstance(n, bool)}

    @staticmethod
    def _same_file(entry, size, mtime_ns):
        return entry.get("size") == size and entry.get("mtime_ns") == mtime_ns

    def _read(self, warn):
        try:
            with open(self.path, "r", encoding="utf-8") as fh:
                data = json.load(fh)
            files = data.get("files") if isinstance(data, dict) else None
            if not isinstance(files, dict):
                raise ValueError("no 'files' object")
            return {str(k).lower(): v for k, v in files.items() if isinstance(v, dict)}
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as e:      # a JSONDecodeError is a ValueError
            if warn:
                self.log(f"no-gain memory {self.path}: not read ({e}); starting empty", "WARN")
            return {}

    def remembered(self, path):
        """The date `path` was found not worth recompressing at this run's ZIP level, when it
        has not changed since (same size and write time); else None."""
        entry = self.files.get(str(path).lower())
        if not entry:
            return None
        try:
            st = os.stat(path)
        except OSError:
            return None
        if not self._same_file(entry, st.st_size, st.st_mtime_ns):
            return None
        if self.zip_level not in self._levels(entry):
            return None
        return str(entry.get("date") or "?")

    def _merged(self, entry, earlier):
        """`entry` with the levels of `earlier` when both describe the same file."""
        if earlier and self._same_file(earlier, entry["size"], entry["mtime_ns"]):
            levels = self._levels(entry) | self._levels(earlier)
            return dict(entry, zip_levels=sorted(levels))
        return entry

    def record(self, path):
        """Remember `path` as it is now (a no-gain rewrite leaves it untouched), at this run's
        ZIP level -- with the levels it was already remembered at."""
        try:
            st = os.stat(path)
        except OSError:
            return
        key = str(path).lower()
        entry = {"size": st.st_size, "mtime_ns": st.st_mtime_ns,
                 "date": datetime.now().strftime("%Y-%m-%d"), "release": tw.TOOLKIT_VERSION,
                 "zip_levels": [self.zip_level]}
        self.new[key] = self._merged(entry, self.files.get(key))

    def save(self):
        """Write what this run found, merged into the file as it is now (another run may have
        saved meanwhile): a temp file next to it, then one rename. A failure is a WARN."""
        if not self.new:
            return
        files = self._read(warn=False)
        for key, entry in self.new.items():
            files[key] = self._merged(entry, files.get(key))
        tmp = f"{self.path}.{tw.new_run_id()}.tmp"
        try:
            folder = os.path.dirname(self.path)
            if folder:
                os.makedirs(folder, exist_ok=True)
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                json.dump({"version": self.VERSION, "files": files}, fh, ensure_ascii=False,
                          indent=1, sort_keys=True)
            tw.move_file_replacing(tmp, self.path)
        except OSError as e:
            tw.remove_quietly(tmp)
            self.log(f"no-gain memory not saved ({e}): {self.path}", "WARN")
            return
        self.log(f"No-gain memory: {len(self.new)} file(s) added to {self.path}")
        self.files = files
        self.new = {}


# -- Stranded originals ---------------------------------------------

# Originals left in OLD_TIFFs with nothing in their place: one rule for the backend, the
# wizard's Restore (tiff_workflow.common.find_stranded_originals; v3.1 phase 6, W-O5).
find_stranded_originals = tw.find_stranded_originals


def report_stranded(run, input_roots):
    """Report (and with --restore-stranded move back) the stranded originals of every root.
    On EVERY run, whatever the mode: discovery skips OLD_TIFFs/ and nothing else would ever
    notice them. Runs BEFORE discovery, so a restored original is compressed by this run."""
    opt = run.opt
    log = run.log
    seen = set()
    for root in input_roots:
        stranded = find_stranded_originals(root, opt["mode"] != 0, TOOL_OUTPUT_NAMES,
                                           run.exclude_names)
        # One target claimed by two backups (an original and its timestamped namesake):
        # which one is the original cannot be told from the names, so neither is moved.
        by_target = {}
        for s in stranded:
            by_target.setdefault(s["target"].lower(), []).append(s)
        for s in stranded:
            if s["backup"].lower() in seen:
                continue
            seen.add(s["backup"].lower())
            run.stranded += 1
            run.warn += 1
            log(f"STRANDED (original in OLD_TIFFs, nothing in its place) | {s['backup']}", "WARN")
            if not opt["restore_stranded"]:
                continue
            if len(by_target[s["target"].lower()]) > 1:
                log(f"  not restored: more than one backup claims {s['target']} -- move the "
                    f"right one by hand", "WARN")
                continue
            if opt["dry_run"]:
                log(f"  DRY: would restore to {s['target']}")
                continue
            if os.path.isfile(tw.long_path(s["target"])):
                log(f"  not restored: {s['target']} appeared meanwhile", "WARN")
                continue
            try:
                # os.rename never overwrites on Windows: a file that appeared after the
                # check above stays.
                if os.path.exists(tw.long_path(s["target"])):
                    raise FileExistsError(f"something is already at {s['target']}")
                os.rename(tw.long_path(s["backup"]), tw.long_path(s["target"]))
                run.restored += 1
                log(f"  RESTORED (stranded original) | {s['target']}", "WARN")
            except OSError as e:
                run.error(f"  RESTORE FAILED | {s['backup']}: {e}")
    if run.stranded > 0:
        if opt["restore_stranded"] and not opt["dry_run"]:
            log(f"STRANDED: {run.stranded} original(s) found in OLD_TIFFs with nothing in their "
                f"place, {run.restored} restored", "WARN")
        else:
            log(f"STRANDED: {run.stranded} original(s) in OLD_TIFFs with nothing in their place "
                f"(an interrupted run?). Run again with --restore-stranded to move them back; "
                f"never delete or move OLD_TIFFs away until then.", "WARN")


#: The verdicts of tw.source_state right before a swap or a delete (audit round 35).
SOURCE_CHANGED = "the original changed while it was being compressed - left as it is"


def _kept_copy_text(state):
    """The error of a copy kept because its original is not there to be replaced (owner's
    decision 42): "gone", or "unknown" (it cannot be read now). The caller adds the path."""
    if state == "gone":
        return "the original is gone - the compressed copy was kept"
    return "the original cannot be read now - the compressed copy was kept"


class KeptCopy(str):
    """complete_keep_original's error when the compressed copy was KEPT (its original is gone
    or cannot be read): the text, and the path of the copy in `path`. The caller must not
    remove that copy."""
    path = ""


class Appeared(str):
    """complete_keep_original's error when something appeared at final_dst during the run
    (audit round 42, A-1), or --overwrite found there another file than the one the plan saw
    (round 50, round 42's m1): nothing was replaced, the original is in its place."""


class _DestinationChanged(OSError):
    """Step 4 of complete_keep_original found at final_dst another file than the one seen."""


def complete_keep_original(run, written, src, final_dst, keep_dir, src_length, src_mtime_ns,
                           dst_seen=False, dst_seen_as=None, src_ident=None):
    """Modes 0/9: land a verified compressed copy and only THEN archive the original in
    OLD_TIFFs/. Returns None on success, else the error text (the original is left, or put
    back, in its place).

      1. the output is brought next to its destination as a temp sibling (a copy from
         another volume goes straight into it, `dst_is_temp`, and is size- and MD5-checked);
      2. the original must be the one read (tw.source_state: size, write time, file id) -- one that
         changed keeps its place and the copy goes; one that is gone, or cannot be read now,
         keeps the copy where it is (the temp sibling), never on the final name (owner's
         decision 42; the copy has passed the decode gate only): the error is a KeptCopy;
      3. the original moves to OLD_TIFFs/ (a unique name);
      4. the temp sibling is renamed onto final_dst -- for a .tif source the place the
         original just left, so only the two renames on one volume ever leave it empty. A
         read-only original's copy gets the attribute back (owner's decision 6).
    A failure in 4 puts the original back. An interrupt between 3 and 4 is undone from
    run.moved_originals; a kill in that instant is what find_stranded_originals reports.

    The rename of 4 never replaces (tw.move_file_to_empty, audit round 42): for a .tif source
    the place was just vacated, for a .tiff source the plan saw final_dst empty -- unless it
    saw a file there and --overwrite lets it go (`dst_seen`, owner's answer Q1(a)) -- and then
    only while it is that file (`dst_seen_as`, its size and write time; audit round 50, round
    42's m1), asked before 3 and again right before 4. For a .tiff source final_dst is looked at
    again before 3, so the original is not moved for nothing ("unknown" is "there"). Something
    there is an Appeared error: nothing replaced, the copy goes, the original stays (or is put
    back). OLD_TIFFs that cannot be made is that file's error (round 50, A-3)."""
    if not os.path.exists(written):
        return f"compressed file missing: {written}"
    tmp = tw.new_temp_sibling_path(final_dst, run.run_id)
    run.temp_files.add(tmp)
    err = tw.move_file_into_place(written, tmp, run.run_id, replace=False, dst_is_temp=True,
                                  verify=True)
    if err:
        return err
    state = tw.source_state(src, src_length, src_mtime_ns, src_ident)
    if state == "changed":
        tw.remove_quietly(tmp)
        return SOURCE_CHANGED
    if state != "same":
        run.temp_files.discard(tmp)
        run.kept_copies.add(tmp)
        kept = KeptCopy(f"{_kept_copy_text(state)}: {tmp}")
        kept.path = tmp
        return kept
    replace = False
    if not tw.same_path(final_dst, src):
        if dst_seen:
            # what the plan saw there, with --overwrite -- and only while it is that file
            # (audit round 50, round 42's m1)
            if not tw.is_as_seen(final_dst, dst_seen_as):
                tw.remove_quietly(tmp)
                return Appeared(tw.DESTINATION_CHANGED)
            replace = True
        elif tw.presence(final_dst) != "absent":
            tw.remove_quietly(tmp)
            return Appeared(tw.DESTINATION_APPEARED)
    was_read_only = tw.is_read_only(src)
    # A folder that cannot be made (a FILE named OLD_TIFFs there) is this file's error, never the
    # run's FATAL (audit round 50, A-3): the copy goes, the original stays.
    failed = tw.make_output_folder(keep_dir)
    if failed:
        tw.remove_quietly(tmp)
        return f"could not create OLD_TIFFs ({failed}) - original untouched"
    src_name = os.path.basename(src)
    backup = os.path.join(keep_dir, src_name)
    if os.path.exists(backup):
        stem, ext = os.path.splitext(src_name)
        base = os.path.join(keep_dir, f"{stem}_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
        backup = base + ext
        n = 1
        while os.path.exists(backup):
            backup = f"{base}_{n}{ext}"
            n += 1
    # `tmp`: step 4 ran exactly when it is gone (the stop clean-up asks; audit round 49)
    track = {"backup": backup, "original": src, "final_dst": final_dst, "tmp": tmp}
    run.moved_originals.append(track)
    try:
        os.rename(src, backup)      # never overwrites
    except OSError as e:
        run.moved_originals.remove(track)
        tw.remove_quietly(tmp)
        return f"could not move the original to OLD_TIFFs: {e}"
    try:
        if replace:
            if not tw.is_as_seen(final_dst, dst_seen_as):
                # changed in the instant since the look above: nothing replaced
                raise _DestinationChanged(tw.DESTINATION_CHANGED)
            tw.move_file_replacing(tmp, final_dst)
        else:
            tw.move_file_to_empty(tmp, final_dst)
    except OSError as e:
        try:
            os.rename(backup, src)
            run.moved_originals.remove(track)
            tw.remove_quietly(tmp)
            if isinstance(e, _DestinationChanged):
                return Appeared(tw.DESTINATION_CHANGED)
            if isinstance(e, FileExistsError) and not replace:
                return Appeared(tw.DESTINATION_APPEARED)
            return f"could not put the compressed file in place ({e}) - original restored"
        except OSError:
            if isinstance(e, FileExistsError) and not replace:
                # a file saved at the original's own name between steps 3 and 4 (round 42's
                # m3): nothing replaced, nothing for the stop clean-up to undo, no copy left
                run.moved_originals.remove(track)
                tw.remove_quietly(tmp)
                return (f"{tw.DESTINATION_APPEARED}; the original is in OLD_TIFFs: {backup}")
            return (f"could not put the compressed file in place ({e}) - "
                    f"ORIGINAL LEFT IN OLD_TIFFs: {backup}")
    run.moved_originals.remove(track)
    if was_read_only:
        tw.set_read_only(final_dst)
    elif was_read_only is None:
        _read_only_unchecked(run, src)
    return None


def _read_only_unchecked(run, src):
    """A swap whose original's read-only attribute could not be read went on (owner's decision
    for audit round 38): its line, already counted, gets READ_ONLY_UNCHECKED in a line of its
    own. On the caller's thread."""
    run.log(f"  {tw.READ_ONLY_UNCHECKED} | {os.path.basename(src)} - the original's read-only "
            f"attribute could not be read before the swap: the new file is not read-only", "WARN")


# -- Output path per mode -------------------------------------------

# Where a mode writes: one rule for the backend and the wizard's collision scan
# (tiff_workflow.common.resolve_output; v3.1 phase 6, W-O4).
resolve_output = tw.resolve_output


def discover(run, mode, root, unreadable):
    """The TIFFs of `root` that `mode` works on."""
    opt = run.opt
    files = [f for f in tw.list_files(root, mode not in (0, 1), unreadable)
             if tw.is_tiff_name(f.name)]
    if mode == 6:
        # the marker RELATIVE to the scan root, same contract as the folder exclusion
        files = [f for f in files if tw.path_excluded(f.dir, root, [opt["export_marker"]])]
    elif mode == 7:
        marker = opt["export_marker"].lower()
        sub = opt["export_tiff_subfolder"].lower()

        def below_marker(f):
            parts = tw.segments_below(f.dir, root)
            if not parts:
                return False
            return any(parts[i].lower() == marker and parts[i + 1].lower() == sub
                       for i in range(len(parts) - 1))
        files = [f for f in files if below_marker(f)]
    elif mode == 8:
        files = [f for f in files if not _earlier_mode8_staging(run, f)]
    return files


def _earlier_mode8_staging(run, f):
    """True for a file inside a mode 8 staging folder (`_cs8_<8 hex>`, or the long form of an
    older version): never input. It is counted for a NOTE (audit round 49, E-3; owner's answer
    Q14: reported, never removed) -- the whole ZIP copies a killed mode 8 run left INSIDE the
    photo tree, which every later mode 8 run used to pass over without a word."""
    m = _STAGING_DIR_RE.search(f.dir)
    if not m:
        return False
    folder = f.dir[:m.end(1)]
    if not (run.staging and tw.same_path(folder, run.staging)):
        entry = run.earlier_staging.setdefault(folder.lower(), [folder, 0, 0])
        entry[1] += 1
        entry[2] += f.size or 0
    return True


def _report_earlier_staging(run):
    """The NOTE of each mode 8 staging folder an earlier run left (E-3): report only."""
    for folder, n, size in sorted(run.earlier_staging.values(), key=lambda e: e[0].lower()):
        run.log(f"NOTE: {n} file(s) ({size / 1e9:.2f} GB) left by an earlier mode 8 run in "
                f"{folder} - not touched; check them, then delete the folder yourself", "WARN")


# -- One TIFF -> ZIP job --------------------------------------------

@dataclass(frozen=True)
class Job:
    """One TIFF to compress: what process_job works on. `write_dst` is where the worker
    writes (a staged file, a temp sibling, or final_dst itself), `final_dst` where the
    result ends up."""
    src: str
    write_dst: str
    final_dst: str
    name: str
    comp: str = ""                      # IFD0 compression when the plan already read it
    safe_checked: bool = False          # the plan already ran the safe_mode page check
    keep_dir: Optional[str] = None      # modes 0/9: where the original is archived
    src_length: int = 0                 # modes 0/9: the original as it was when planned
    src_mtime_ns: int = 0
    src_ident: Optional[int] = None     # ... and its tw.file_id (audit round 63, R1)
    # modes 0/9: the plan SAW something at final_dst (not the source) and --overwrite lets it
    # be replaced; else the landing never replaces (audit round 42, owner's answer Q1(a))
    dst_seen: bool = False
    # ... and what it saw there, (size, write time): only that file is replaced (round 50,
    # round 42's m1)
    dst_seen_as: Optional[tuple] = None
    # the plan looked and saw final_dst free (modes 0/9; mode 2's numbering; a collision
    # rename): a file there at the worker's look is the P-2 ERROR, never SKIP (round 42's m6)
    planned_free: bool = False


@dataclass(frozen=True)
class JobResult:
    """What process_job returns. `result` is the line to log and count."""
    result: str
    name: str
    src: str
    staging_name: Optional[str] = None  # the file written, by name: registered for the move
    final_dst: Optional[str] = None     # None on the results that carry no rename note
    multi: Optional[str] = None         # the path of a multi-page TIFF that was skipped
    can_delete: bool = False            # mode 8 -DeleteSource: every gate passed
    integrity_failed: bool = False
    integrity_reason: str = ""
    no_gain: bool = False               # --recompress-zip did not keep it (or did not try it)
    size_before: Optional[int] = None   # a kept recompression: the source's bytes ...
    size_after: Optional[int] = None    # ... and the new file's
    zipcheck: Optional[int] = None      # the predictor CHOSEN for the written file (1 or 2);
                                        # None = not chosen (--zip-predictor on)
    # The source as the worker found it before its first read (os.stat): every swap over it
    # and every delete of it compares with these first (tw.source_state, audit round 35).
    src_length: Optional[int] = None
    src_mtime_ns: Optional[int] = None
    src_ident: Optional[int] = None     # tw.file_id (audit round 63, R1)
    kept_copy: Optional[str] = None     # the source vanished before the in-place swap: the
                                        # compressed copy stays at this path (decision 42)
    # The worker SAW something at final_dst (not the source) and --overwrite lets it be
    # replaced: only then may the staged file's landing replace it (audit round 42, Q1(a)) --
    # and only while it is still that file, (size, write time) as seen (round 50, 42's m1).
    dst_seen: bool = False
    dst_seen_as: Optional[tuple] = None


class ThumbWrite(NamedTuple):
    """What _write_with_thumbnail did. With `error` (the ERROR result line) nothing usable
    was written: `keep_final_dst` says whether that result carries final_dst, `drop_output`
    whether write_dst may hold a partial file the caller has to remove."""
    error: str = ""
    keep_final_dst: bool = False
    drop_output: bool = False
    no_thumb: bool = False          # written without the thumbnail: the [no thumb] fallback


def _write_with_thumbnail(run, src, write_dst, type_args, name):
    """-GenerateThumbnail: write page 0 of `src` as ZIP to `write_dst`, with an sRGB
    thumbnail appended as page 1. Returns a ThumbWrite. The caller removes the metadata
    container on an error, and writes the page markers (thumbnail_marker_list) with the
    metadata; the thumbnail's temp file is this function's and is always removed.

    The thumbnail is made first, then ONE magick reads page 0 of the source and the thumbnail
    and writes the ZIP (v3.1.1). Until v3.1.1-rc1 page 0 was compressed into a temp TIFF in
    the temp folder, read back and compressed again together with the thumbnail: the main
    image deflated twice, 26 s against 13 for a 45 MP export, for the same bytes (real files,
    old and new side by side). A thumbnail that cannot be made or joined leaves the main
    image alone (the [no thumb] fallback)."""
    opt = run.opt
    # The main image is always page 0; the thumbnail is appended after it.
    main_page = tw.magick_input(src, 0)
    out_spec = tw.magick_path_spec(write_dst)
    thumb_ext = (opt["thumb_format"] or "jpg").lower()
    thumb_temp = tw.temp_file_path("." + thumb_ext)
    try:
        thumb_cmd = ["-quiet", main_page] + tw.thumbnail_magick_args(run.srgb_profile, opt["thumb_size"])
        if thumb_ext == "jpg":
            thumb_cmd += ["-quality", str(opt["thumb_quality"])]
        thumb_cmd.append(f"{thumb_ext}:{tw.magick_path_spec(thumb_temp)}")
        try:
            tw.magick_run(thumb_cmd)
            no_thumb = not os.path.exists(thumb_temp)
        except tw.ToolError:
            no_thumb = True
        if not no_thumb:
            # The thumbnail INPUT stays literal: a plain input is opened verbatim.
            try:
                tw.magick_run(["-quiet", main_page, f"{thumb_ext}:{thumb_temp}",
                               "-compress", "zip"] + tw.zip_level_args(opt["zip_level"])
                              + type_args + [out_spec])
            except tw.ToolError:
                no_thumb = True
        if no_thumb:
            # the thumbnail failed: the main image alone (over what a failed join left)
            try:
                tw.magick_run(["-quiet", main_page, "-compress", "zip"]
                              + tw.zip_level_args(opt["zip_level"]) + type_args + [out_spec])
            except tw.ToolError as e:
                return ThumbWrite(error=f"ERROR (magick compress) | {name} | {tw.one_line(e.output)}",
                                  drop_output=True)
        # magick can exit 0 and still leave nothing at write_dst (a full disk).
        if not os.path.exists(write_dst):
            return ThumbWrite(
                error=f"ERROR (magick reported success but wrote no file) | {name} | expected: {write_dst}",
                keep_final_dst=True)
    except OSError as e:
        return ThumbWrite(error=f"ERROR (magick compress) | {name} | {e}", drop_output=True)
    finally:
        tw.remove_quietly(thumb_temp)
    return ThumbWrite(no_thumb=no_thumb)


def _compressed_skip(run, path, name, comp):
    """(the line that reports `path` instead of writing it, or None; whether the write is a
    --recompress-zip of an already compressed file). ONE decision for the plan of modes 0/9
    and the worker of the other modes (until v3.2 the same lines were written in both).

    An uncompressed file is written. An already compressed one is skipped -- unless
    --skip-compressed-with-thumb rewrites it to add a thumbnail, or --recompress-zip finds
    Deflate without a predictor on page 0 (tw.recompress_candidate) that the no-gain memory
    does not already know. A predictor that cannot be read is an ERROR: never guessed."""
    opt = run.opt
    if not tw.is_compressed(comp, opt["skip_lzw_as_compressed"]):
        return None, False
    if opt["skip_compressed_with_thumb"]:
        if not tw.tiff_has_thumbnail_page(path, opt["magick_timeout"]):
            return None, False      # compressed without a thumbnail: rewritten to add one
        line = f"SKIP (compressed+thumb) | {name}"
    else:
        # Say WHY nothing was produced when a thumbnail was asked for: this SKIP runs before
        # the thumbnail step.
        note = (" [no thumbnail added: pass --skip-compressed-with-thumb]"
                if opt["generate_thumbnail"] else "")
        line = f"SKIP ({comp}) | {name}{note}"
    if not opt["recompress_zip"] or not tw.is_zip_compression(comp):
        return line, False
    facts = run.recompress_facts.get(str(path).lower())
    if facts is None:
        try:
            facts = tw.recompress_facts(path)
        except tw.ToolError:
            return f"ERROR (exiftool check) | {name} | cannot read the predictor", False
    if not tw.recompress_candidate(comp, facts):
        return line, False
    # Written by tiff-workflow without the predictor because that was the smaller (its last
    # History entry says so): already the best -- on any machine, after any rename.
    if tw.zipcheck_recorded(facts) == 1:
        return f"SKIP ({comp}: already the smaller - zipcheck) | {name}", False
    when = run.no_gain.remembered(path) if run.no_gain is not None else None
    if when:
        return (f"SKIP (no gain on {when} at ZIP level {opt['zip_level']} - not tried again) "
                f"| {name}"), False
    return None, True


def _keep_source_times(src, dst):
    """Give `dst` the access and modification times of `src`: a file that takes its
    original's place keeps the original's date (owner's decision, 15/11/2026). The image did
    not change, and a tool that compares dates must not take a lossless rewrite for a new photo
    -- jxl-photo's smart sync re-encodes every master whose TIFF looks newer, and then every
    copy made from those masters. False when either call fails (the file is fine; the result
    line says the date was not kept)."""
    try:
        st = os.stat(src)
        os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
        return True
    except OSError:
        return False


ROUTE_IN_PLACE = "in place"
ROUTE_OVER = "over an earlier output"
ROUTE_EMPTY = "onto an empty place"
ROUTE_STAGED = "staged"


class _Route(NamedTuple):
    """Where _compress_job writes (`write`), what it renames that file onto itself after the
    gates (`lands_on`; None when the caller's thread lands it) and how (`how`)."""
    write: str
    lands_on: Optional[str]
    how: str


def _write_route(run, write_dst, final_dst, src, dst_seen):
    """The ONE route choice of a write (audit round 50: E-1, E-4, A-1's no-staging variant; the
    plan's P-3), for (write_dst, final_dst, src):

      * in place -- the output takes its source's place (write_dst IS the source): magick writes
        a temp sibling of it, swapped over it after every gate (move_file_replacing);
      * over an earlier output -- --overwrite, and the worker SAW a file at final_dst
        (`dst_seen`, from its one look: never from a second one, round 42's m5): a temp sibling
        of final_dst, renamed over it only while it is still the file seen (round 42's m1);
      * onto an empty place -- a copy mode without --staging-dir and nothing at final_dst when
        the worker looked: a temp sibling of final_dst, landed with the rename that never
        replaces (tw.move_file_to_empty); something there by then is the P-2 ERROR. Until round
        50 magick wrote straight onto final_dst: a killed run left a broken file under the
        photo's name that every later run skipped as "exists" (E-1), and two runs at once wrote
        one file and both said OK (E-4);
      * staged -- a --staging-dir, or modes 0/9's temp sibling the plan made: written where the
        plan said, landed by the caller's thread.

    No run writes, or removes, a file under a final name it did not land. A temp sibling carries
    this run's id and is in run.temp_files (the stop clean-up; a killed run's is swept)."""
    if tw.same_path(write_dst, src):
        tmp = tw.new_temp_sibling_path(write_dst, run.run_id)
        run.temp_files.add(tmp)
        return _Route(tmp, write_dst, ROUTE_IN_PLACE)
    if tw.same_path(write_dst, final_dst):
        tmp = tw.new_temp_sibling_path(final_dst, run.run_id)
        run.temp_files.add(tmp)
        return _Route(tmp, final_dst, ROUTE_OVER if dst_seen else ROUTE_EMPTY)
    return _Route(write_dst, None, ROUTE_STAGED)


def _land_own_output(route, dst_seen_as, name):
    """The worker lands its verified temp sibling on final_dst (the routes "over an earlier
    output" and "onto an empty place"; the plan's P-3: a same-folder rename of the job's own
    file). None, or the ERROR line -- the temp sibling is then removed and final_dst is as it
    was."""
    tmp, final = route.write, route.lands_on
    if route.how == ROUTE_OVER:
        # --overwrite replaces the file the worker saw, nothing else (round 42's m1)
        if not tw.is_as_seen(final, dst_seen_as):
            tw.remove_quietly(tmp)
            return f"ERROR ({tw.DESTINATION_CHANGED}) | {name} | {final}"
        try:
            tw.move_file_replacing(tmp, final)
        except OSError as e:
            tw.remove_quietly(tmp)
            return f"ERROR (replace failed) | {name} | {e} | {os.path.basename(final)} is as it was"
        return None
    try:
        tw.move_file_to_empty(tmp, final)
    except FileExistsError:
        # another run or program saved a file there since the look (P-2): it stays
        tw.remove_quietly(tmp)
        return f"ERROR ({tw.DESTINATION_APPEARED}) | {name} | {final}"
    except OSError as e:
        tw.remove_quietly(tmp)
        return f"ERROR (not landed) | {name} | {e} | nothing was written to {os.path.basename(final)}"
    return None


def _folder_refusal(run, t, name):
    """The ERROR line when the folder a file needs cannot be made, or None. Asked without making
    anything (tw.output_folder_problem), in the real run's order and words: the
    --staging-dir (audit round 53, round 52's n2), OLD_TIFFs for modes 0/9, where the output
    lands."""
    problem = tw.output_folder_problem(run.staging)
    if problem:
        return f"ERROR (cannot create the staging folder) | {name} | {problem}"
    keep_dir = (tw.join_path(os.path.dirname(t.src), "OLD_TIFFs") if run.opt["mode"] in (0, 9)
                else None)      # t.keep_dir is not set in a dry run
    problem = tw.output_folder_problem(keep_dir)
    if problem:
        return (f"ERROR (keep original) | {name} | could not create OLD_TIFFs ({problem}) - "
                f"original untouched")
    problem = tw.output_folder_problem(os.path.dirname(t.final_dst))
    if problem:
        return f"ERROR ({tw.CANNOT_CREATE_FOLDER}) | {name} | {problem}"
    return None


def _replaces_source(mode, write_dst, final_dst, src):
    """Whether the output takes its source's place with no copy of it kept: written in place (the
    planned write_dst IS the source, a temp sibling swapped over it: mode 8 without a staging folder,
    a copy mode onto its source), or staged for a destination that is the source itself (mode 2 with
    --output-dir on the input root, mode 5 inside ZIP/). Never modes 0 and 9: they keep the original
    in OLD_TIFFs/ -- and their dry run makes no temp sibling, so its write_dst IS the source (the
    second fix pass of round 59: the dry run decoded and said SKIP where the run says OK). Known before
    anything is written: asked for the decode (_decodes) and after the write (replaces_source)."""
    return mode not in (0, 9) and (tw.same_path(write_dst, src) or (
        1 <= mode <= 7 and tw.same_path(final_dst, src)))


def _decodes(mode, write_dst, final_dst, src):
    """tw.written_wrong's `decode` (audit round 59): the compressed strips are decoded where no copy
    of the original outlives the run -- mode 8, and an output that replaces its source in modes 1-7
    (_replaces_source; the fix pass of round 59: modes 2 and 5 can). Modes 0 and 9 keep it in
    OLD_TIFFs, and Delete OLD_TIFFs decodes it before it lets it go; a copy written elsewhere leaves it
    where it is. LZW costs seconds a file in Python, with the interpreter held: every worker would
    wait on it."""
    return mode == 8 or _replaces_source(mode, write_dst, final_dst, src)


def _written_wrong_line(wrong, name, comp=None):
    """The SKIP of a file ImageMagick would write wrong (tw.written_wrong's answer), the real
    run's and the dry run's. `comp`: the compression of a --recompress-zip candidate."""
    return f"SKIP ({comp + ': ' if comp else ''}not rewritten - {wrong}) | {name}"


def process_job(run, t, load):
    """Compress one TIFF (`t`, a Job). Runs on a worker thread: it never logs or counts.
    Returns a JobResult.

    `load` = workers running at once (they share the disk; it scales the probe timeouts).

    An exception nobody expected (the caller reports it as that file's `ERROR
    (unexpected)`) must not leave this file's own temporaries behind: the metadata
    container, and the output that was being written -- a temp sibling, a staged file, or
    the copy at its destination, which nothing has verified at that point (v3.1; until
    v3.0.0 they stayed on disk)."""
    own = []
    try:
        return _compress_job(run, t, load, own)
    except BaseException:
        for path in own:
            tw.remove_quietly(path)
        raise


def _compress_job(run, t, load, own):
    """process_job's work. `own`: the files of this job that exist only while it works, in
    the order they were made (process_job removes them when this raises)."""
    opt = run.opt
    mode = opt["mode"]
    src = t.src
    write_dst = t.write_dst
    final_dst = t.final_dst
    name = os.path.basename(src)
    timeout = opt["magick_timeout"]
    generate_thumb = opt["generate_thumbnail"]
    src_length = src_mtime_ns = src_ident = None

    dst_seen = False
    dst_seen_as = None

    def res(line, fd=False, **extra):
        return JobResult(result=line, name=name, src=src,
                         final_dst=final_dst if fd else None, src_length=src_length,
                         src_mtime_ns=src_mtime_ns, src_ident=src_ident, dst_seen=dst_seen,
                         dst_seen_as=dst_seen_as, **extra)

    # The source as it is before the first read by a tool (audit round 35): every swap over
    # it and every delete of it compares with this first (tw.source_state). Modes 0/9 planned
    # with it already: a source that is not the one planned is not touched.
    if t.keep_dir:
        if tw.source_state(src, t.src_length, t.src_mtime_ns, t.src_ident) != "same":
            return res(f"ERROR (the original changed after it was planned - left as it is) | {name}")
        src_length, src_mtime_ns, src_ident = t.src_length, t.src_mtime_ns, t.src_ident
    else:
        try:
            st = os.stat(src)
        except OSError as e:
            return res(f"ERROR (cannot read the original) | {name} | {e}")
        src_length, src_mtime_ns, src_ident = st.st_size, st.st_mtime_ns, tw.file_id(st)

    def refused(error_line, why):
        """A refusal before anything is written. For a file that has to be compressed it is
        the ERROR it has always been. For --recompress-zip's file -- already compressed, and
        fine as it is -- it is the SKIP that file had before the option existed, with the
        reason: an ERROR there failed every run of a preset over a file nothing can rewrite
        (an RGBA scan with associated alpha, review of v3.2)."""
        if recompress:
            return res(f"SKIP ({comp}: not rewritten - {why}) | {name}")
        return res(error_line, fd=True)

    comp = t.comp
    if not comp:
        try:
            comp = tw.ifd0_compression(src)
        except tw.ToolError:
            return res(f"ERROR (exiftool check) | {name} | cannot detect compression{tw.because(src)}")
    # The SKIP decision runs for pre-probed files too: the plan of modes 0/9 made the same one.
    skip_line, recompress = _compressed_skip(run, src, name, comp)
    if skip_line:
        return res(skip_line)

    if not tw.same_path(final_dst, src):
        # A destination that cannot be read is not "nothing there" (audit round 38).
        there = tw.presence(final_dst)
        if there == "unknown":
            return res(f"ERROR ({tw.UNREADABLE_DESTINATION}) | {name} | {final_dst}")
        if there != "absent":
            # the source itself by another path (audit round 51, A-6): never replaced as an
            # "earlier output", whatever --overwrite says -- the plan asked too
            why = tw.output_is_source(final_dst, src)
            if why:
                return res(f"ERROR ({why}) | {name} | {final_dst}")
        if there != "absent" and t.planned_free:
            # The PLAN looked and saw the name free (modes 0/9, mode 2's numbering, a collision
            # rename): another run or program took it since. The P-2 ERROR, never a SKIP with
            # exit 0 -- a whole second run said "0 OK | 3 skipped", exit 0, with none of its
            # photos in the output (audit round 50, round 42's m6).
            return res(f"ERROR ({tw.DESTINATION_APPEARED}) | {name} | {final_dst}")
        if there != "absent" and not opt["overwrite"]:
            return res(f"SKIP (exists) | {name}")
        # What the run saw: only THIS file may be replaced, with --overwrite (audit round 42,
        # owner's answer Q1(a)) -- its size and write time, compared right before the replacing
        # rename (round 50, round 42's m1: a different photo saved there since stays).
        dst_seen = there != "absent"
        if dst_seen:
            dst_seen_as = tw.file_identity(final_dst)

    if opt["safe_mode"] and not t.safe_checked:
        pc = tw.tiff_page_count(src, timeout)
        if not pc.ok:
            return res(tw.page_count_error_line(pc, name, src))
        if pc.count > 1 and not tw.tiff_has_only_subfile_pages(
                src, pc.count, tw.THUMBNAIL_PAGE_TYPES, timeout):
            return res(f"MULTI ({pc.count} pages - skipped) | {name}", multi=src)
        # only thumbnails: go on

    # --generate-thumbnail rebuilds the file from page 0 only, so every other source page is
    # dropped. Refuse when that would lose a real page. Before the dry-run return on
    # purpose: a dry run reports the refusal instead of promising an OK.
    thumb_note = ""
    if generate_thumb:
        ts = tw.thumbnail_safe_source(src, timeout)
        if not ts.ok:
            return refused(f"ERROR (--generate-thumbnail refused) | {name} | {ts.reason}",
                           f"--generate-thumbnail refused, {ts.reason}")
        if ts.reason == "thumb-replaced":
            thumb_note = " [thumb replaced]"

    # An EXIF, GPS or Interop directory exiftool reads as page 0's (on a later page, in a SubIFD):
    # the metadata copy wrote it INTO page 0's, the gate did not see it (audit round 62, B-1). Every
    # mode, a --recompress-zip candidate too (a SKIP, never "no gain"); before the dry-run return,
    # so both say the same.
    why = tw.folded_directory(src)
    if why:
        tail = tw.folded_reason_tail(why, ", which exiftool reads as page 0's")
        return res(f"SKIP (not rewritten - {why}{tail}) | {name}")

    if opt["dry_run"]:
        # the SKIP the real run takes from the layout (audit round 53); a file tiffraw cannot read
        # stays a DRY
        if tw.tiff_has_float_page(src):
            return res(f"SKIP (not rewritten - {tw.FLOAT_NOT_REWRITTEN}) | {name}")
        try:
            wrong = tw.written_wrong(src, (0,) if generate_thumb else None,
                                     decode=_decodes(mode, write_dst, final_dst, src))
        except tw.tiffraw.TiffRawError:
            wrong = ""          # the real run refuses it
        if wrong:
            return res(_written_wrong_line(wrong, name, comp if recompress else None))
        # what the real run would find only when it writes or lands (audit round 52, round 51's n5)
        problem = _folder_refusal(run, t, name)
        if problem:
            return res(problem)
        problem = tw.replace_problem(final_dst) if dst_seen else None
        if problem:
            return res(f"ERROR ({tw.CANNOT_REPLACE}: {problem}) | {name} | {final_dst}")
        what = f"{comp} -> ZIP"
        if recompress:
            what += ", recompress"
        elif opt["zip_predictor"] == "auto":
            what += ", predictor auto"
        return res(f"DRY ({what}){thumb_note} | {name}", fd=True)

    # A Deflate source whose strips do not inflate is not "fine as it is" (audit round 45, D-3;
    # owner's answer Q11, P-4): rewritten, a strip with one flipped bit came out as valid
    # Deflate with wrong pixels, OK, and the original -- damaged but recoverable -- was gone.
    # Every Deflate strip of EVERY page is read before anything is written (about 1 s per 200 MB of
    # it, 3 ms where no page is Deflate; never in a dry run). Asked of every source since audit
    # round 63 (R2): a damaged preview behind an uncompressed or LZW page 0 was rewritten as sound.
    # What tiffraw cannot READ (a structure it does not parse) is not "damaged": that
    # file goes on as before, and the gates after the write decide.
    try:
        tw.tiffraw.check_deflate(src)
    except tw.tiffraw.TiffDamaged as e:
        return res(f"ERROR (source damaged: {e} - original untouched) | {name}")
    except (tw.tiffraw.TiffRawError, OSError):     # cannot read: no verdict
        pass

    # magick turned a neutral RGB file into a 1-channel gray one and every pixel gate said
    # OK (audit round 28). The source layout picks the -type that keeps it and is the
    # reference for the gate after the write.
    # One exiftool read of the source: its layout and its page markers (v3.1 phase 4).
    try:
        facts = tw.tiff_facts(src)
    except tw.ToolError:
        facts = None
    if facts is None or facts.pages is None:
        return refused(f"ERROR (sample layout unreadable) | {name}{tw.because(src)}",
                       "sample layout unreadable")
    src_pages = facts.pages
    # Floating-point samples come back rounded through ImageMagick, and its compare calls the
    # result identical (audit round 46, D-2; owner's answer Q10): such a file is never
    # rewritten, in any mode -- decided from the layout just read, before anything is written.
    # (--recompress-zip gets here with one only for a later page: tw.recompress_candidate reads
    # page 0's SampleFormat. audit round 53, round 46's m3)
    if tw.layout_has_float(src_pages):
        return res(f"SKIP (not rewritten - {tw.FLOAT_NOT_REWRITTEN}) | {name}")
    layout_pages = [src_pages[0]] if generate_thumb else list(src_pages)
    type_args = tw.magick_keep_type_args(layout_pages)
    # A page ImageMagick would write as another picture, with every gate below blind to it (audit
    # round 55): a planar gray photo with an alpha became its alpha, OK, in mode 8 with no copy
    # left. Refused before anything is written, as the alpha below; a file that cannot be read for
    # it is never taken for a good one.
    try:
        wrong = tw.written_wrong(src, (0,) if generate_thumb else None,
                                 decode=_decodes(mode, write_dst, final_dst, src))
    except tw.tiffraw.TiffRawError as e:
        return refused(tw.pages_unreadable_line(src, name, e), "the pages cannot be read")
    if wrong:
        return res(_written_wrong_line(wrong, name, comp if recompress else None))
    if not tw.associated_alpha_rewritable(src, layout_pages, timeout):
        # Nothing can write this file without changing it, and nothing is wrong with it: a
        # SKIP with the reason, in every mode (audit round 34; until then an ERROR, exit 1, on
        # every run of a preset over it).
        if recompress:
            return refused("", "associated alpha that is not opaque")
        return res(f"SKIP (not rewritten - associated alpha that is not opaque: ImageMagick "
                   f"would change it) | {name}")

    # The predictor, decided BEFORE the one write (tw.predictor_probe: a sample of page 0
    # written both ways, a few MB in the temp folder -- never the whole TIFF twice).
    #   --zip-predictor auto: the sample's smaller wins; a close call keeps the predictor.
    #   --recompress-zip: a sample that is clearly smaller WITHOUT the predictor means the
    #   original (which has none) stays -- nothing is written; otherwise the write and the
    #   exact size gate below decide.
    # zipcheck = the predictor recorded in the History: only when it was CHOSEN.
    # auto only where ImageMagick writes the horizontal predictor on its own (8/16 bits, gray,
    # RGB, CMYK): a float page gets predictor 3 and a palette none, whatever the sample says,
    # and the History said "predictor 2" of a float file written with 3 (review of v3.2).
    predictor_args = []
    zipcheck = None
    sample_note = ""
    if recompress or (opt["zip_predictor"] == "auto" and tw.predictor_choice_applies(layout_pages)):
        # the sample is written at the level of the real write, or auto decides on other bytes
        probe = tw.predictor_probe(src, facts.width, facts.height, timeout, load,
                                   tw.zip_level_args(opt["zip_level"]) + type_args)
        without_wins = False
        if probe:
            with_size, without_size = probe
            without_wins = without_size < with_size * (1.0 - PREDICTOR_PROBE_MARGIN)
            sample_note = f"sample {_percent(without_size, with_size)} without it"
        if recompress:
            if without_wins:
                return res(f"SKIP (no gain expected: {sample_note} - original kept) | {name}",
                           no_gain=True)
            zipcheck = 2          # the exact size gate compares it with the original
        elif probe:
            zipcheck = 1 if without_wins else 2
            if without_wins:
                predictor_args = ["-define", "tiff:predictor=1"]

    # Where this file is written, and what the worker lands itself (the one route choice).
    route = _write_route(run, write_dst, final_dst, src, dst_seen)
    # The output folder is made now, when a file is about to be written into it (audit round
    # 50): until then the plan made the folder of EVERY planned file, and a second mode 3 run
    # left an empty ZIP\ZIP\ for the files it then skipped (A-5); a folder that could not be
    # made -- a FILE named ZIP there -- was FATAL for the whole run (A-3). A staged file's
    # folder is made where it lands (_move_staged).
    # Before anything is written (audit round 52, round 50's m4): mode 9 compressed the photo, then
    # found that OLD_TIFFs cannot be made.
    problem = _folder_refusal(run, t, name)
    if problem:
        return res(problem)
    if route.lands_on and route.how == ROUTE_EMPTY:
        failed = tw.make_output_folder(os.path.dirname(route.lands_on))
        if failed:
            return res(f"ERROR ({tw.CANNOT_CREATE_FOLDER}) | {name} | {failed}")

    # When the output overwrites the input the original is gone by the time the EXIF
    # restore runs: park the metadata in a temp MIE container first (also for a '%' name).
    # Asked with the planned write_dst: the source itself for an in-place write.
    try:
        meta_backup = tw.backup_tiff_metadata(src, write_dst)
    except tw.ToolError:
        # Fail-closed: a write without the container would strip every tag
        return res(f"ERROR (metadata container failed - write refused) | {name}", fd=True)
    if meta_backup:
        own.append(meta_backup)

    write_dst = route.write
    in_place_final = route.lands_on if route.how == ROUTE_IN_PLACE else None
    # A temp sibling or a staged file carries this run's id: it is this job's from here on,
    # also half written. Nothing is ever written onto a final name (audit round 50), so `own`
    # never holds a file this run did not make.
    own.append(write_dst)

    no_thumb_note = ""

    if generate_thumb:
        written = _write_with_thumbnail(run, src, write_dst, type_args + predictor_args, name)
        if written.error:
            tw.remove_quietly(meta_backup)
            if written.drop_output:
                tw.remove_quietly(write_dst)
            return res(written.error, fd=written.keep_final_dst)
        if written.no_thumb:
            no_thumb_note = " [no thumb]"
    else:
        # The OUTPUT is escaped, or a '%' in the name silently redirects it.
        try:
            tw.magick_run(["-quiet", tw.magick_input(src), "-compress", "zip"] + tw.zip_level_args(opt["zip_level"])
                          + type_args + predictor_args + [tw.magick_path_spec(write_dst)])
        except tw.ToolError as e:
            tw.remove_quietly(meta_backup)
            # The partial output is this run's own file (never the source: an in-place
            # write goes to a temp sibling): drop it. A leftover also vetoes a later
            # "exists" check.
            tw.remove_quietly(write_dst)
            return res(f"ERROR (magick) | {name} | {tw.one_line(e.output)}", fd=True)
        if not os.path.exists(write_dst):
            tw.remove_quietly(meta_backup)
            return res(f"ERROR (magick reported success but wrote no file) | {name} | expected: {write_dst}", fd=True)

    # The written file must have the source's sample layout, page for page (page 0 on the
    # thumbnail path). The output is always this run's own file here.
    if not tw.tiff_sample_layout_kept(layout_pages, write_dst, main_page_only=generate_thumb):
        tw.remove_quietly(meta_backup)
        tw.remove_quietly(write_dst)
        return res(f"ERROR (sample layout changed: {' '.join(layout_pages)} - output dropped, original untouched) | {name}", fd=True)

    staging_name = os.path.basename(write_dst)
    # The writes onto the output, one rewrite of it (tw.finish_written_tiff): the metadata
    # from the source (or the container), the page markers, and this rewrite in
    # xmpMM:History. Before the gates, so they check the final bytes; the irreversible step
    # stays last. A failed history entry is a WARN.
    thumb_page = generate_thumb and not no_thumb_note
    if thumb_page:
        markers = tw.thumbnail_marker_list(facts.subfile_types)
    elif generate_thumb:
        markers = []        # the main image alone: one page, nothing stamped on it
    else:
        markers = tw.subfile_marker_args(src, facts.subfile_types, timeout)
    # The History struct takes no , { } [ ] | in a value (tw._history_assignment): a comma
    # here cut the entry short and nothing said so (v3.2's first draft, caught end to end).
    history = f"compress_tiff_zip mode {mode}: ZIP (Deflate)"
    if predictor_args:
        history += " without predictor"
    if recompress:
        history += " - recompressed with predictor"
    if thumb_page:
        history += " + thumbnail page"
    if zipcheck is not None:
        history += tw.zipcheck_segment(zipcheck)
    # The IPTC times of the source stay as they are (audit round 32): from the source's own
    # facts, not from the container, where exiftool already added the computer's zone.
    # Audit round 36: the copy leaves out what magick carried exactly and copies the rest by
    # value, deletes the tags the writers invented, and the tags neither tool carried are
    # appended (`done.lost`: what could not be).
    done = tw.finish_written_tiff(write_dst, meta_backup or src, markers, history,
                                  src_iptc_times=facts.iptc_times, src=src,
                                  src_present=facts.present, thumb_page=thumb_page)
    tw.remove_quietly(meta_backup)
    exif_warn = not done.metadata
    thumb_marker_failed = thumb_page and not done.markers
    subfile_restore_failed = not done.markers and not thumb_marker_failed
    history_failed = not done.history

    # This output REPLACES the original when it is written in place (temp sibling) -- and
    # also when it is staged (--staging-dir) for a destination that is the source itself
    # (mode 2 with --output-dir on the input root, mode 5 inside ZIP/). Modes 0/9 keep the
    # original in OLD_TIFFs/ and mode 8 has its own gate below. The rule the decode asked
    # before the write (_replaces_source, with the planned write_dst).
    replaces_source = _replaces_source(mode, t.write_dst, final_dst, src)

    # Tags of the source that could not be carried (decision 46): where the output takes the
    # original's place with no backup (mode 8, an in-place swap) nothing is written -- a SKIP
    # with the codes, the source untouched; elsewhere the original stays (OLD_TIFFs/ in modes
    # 0/9, the source itself in a copy mode) and the line says what the copy lacks.
    # Not when the copy itself failed (review of audit round 36): the EXIF directory exiftool
    # did not write is then "a pointer that could not be carried" (34665), and the tool's
    # failure would read as a SKIP, exit 0. That one stays the ERROR it was, below.
    lost_note = ""
    if done.lost:
        codes = " ".join(str(c) for c in done.lost)
        if (mode == 8 or replaces_source) and not exif_warn:
            tw.remove_quietly(write_dst)
            return res(f"SKIP (private tags {codes} would be lost - original untouched) | {name}")
        lost_note = f" [private tags lost: {codes}]"

    # --recompress-zip: the new file is kept only when it is smaller by the minimum saving (the
    # predictor makes some images LARGER). Measured on the final bytes, before the gates that
    # read every pixel: a file that will not be kept is never compared. Not kept = the output
    # is dropped and the source stays exactly as it was; the caller remembers it (no_gain).
    sizes = None
    if recompress:
        try:
            before, after = tw.file_size(src), tw.file_size(write_dst)
        except OSError as e:
            tw.remove_quietly(write_dst)
            return res(f"ERROR (file size unreadable - output dropped, original untouched) | {name} | {e}")
        if after >= before * (1.0 - opt["recompress_min_saving"] / 100.0):
            tw.remove_quietly(write_dst)
            return res(f"SKIP (no gain: {_size_text(before)} -> {_size_text(after)}, "
                       f"{_percent(after, before)} - original kept) | {name}", no_gain=True)
        sizes = (before, after)

    # A file that takes its original's place keeps the original's dates (_keep_source_times):
    # set after the last write onto it (finish_written_tiff, above); the gates below only read
    # it, and the landing (a rename, or shutil.copy2 from another volume) carries the dates.
    date_note = ""
    if (mode in (0, 8, 9) or replaces_source) and not _keep_source_times(src, write_dst):
        date_note = " [date not kept]"

    # Modes 1-7 have no pixel gate: a rewrite that dropped pages is data loss (audit
    # round 16). Fail closed and drop an output this run created.
    if not generate_thumb and 1 <= mode <= 7:
        pc_src = tw.tiff_page_count(src, timeout)
        pc_dst = tw.tiff_page_count(write_dst, timeout)
        if not pc_dst.ok or (pc_src.ok and pc_dst.count < pc_src.count):
            # The output is this run's own file wherever it was written: a temp sibling,
            # the destination of a copy mode, or a staged file -- which until v3.0.0 stayed
            # in --staging-dir, refused and never moved.
            tw.remove_quietly(write_dst)
            detail = (f"output page count unreadable ({pc_dst.error})" if not pc_dst.ok
                      else f"{pc_src.count} -> {pc_dst.count} pages")
            return res(f"ERROR (page count shrink) | {name} | {detail}", fd=True)

    # The metadata gate, in EVERY mode (audit round 36, decision 45): the written file read
    # back by an independent reader against the source -- every tag of every page, every
    # XMP/IPTC/EXIF/GPS field, by value (tw.tiff_metadata_diff). Before the pixel gates and
    # long before any swap or archive: a file that lacks something is dropped and the source
    # stays (in modes 0/9 nothing goes to OLD_TIFFs/). A file the reader cannot read fails.
    diff = tw.tiff_metadata_diff(src, write_dst, lost_ok=done.lost, thumb_page=thumb_page)
    if diff:
        tw.remove_quietly(write_dst)
        # a copy exiftool reported failed says so first: that is the cause
        why = "metadata restore failed - " if exif_warn else ""
        return res(f"ERROR ({why}metadata not carried: {diff[0]} - output dropped, original "
                   f"untouched) | {name}")

    # The thumbnail page itself (audit round 37): the gates above and below see page 0 and the
    # page COUNT only. Page 1 must be the reduced page this run made, read independently. A
    # marker exiftool reported failed is already said on the line ([thumb marker failed]).
    if thumb_page:
        problem = tw.thumbnail_page_problem(write_dst, opt["thumb_size"],
                                            marked=not thumb_marker_failed)
        if problem:
            tw.remove_quietly(write_dst)
            return res(f"ERROR (thumbnail page not as written: {problem} - output dropped, "
                       f"original untouched) | {name}")

    def pixels_match(dst):
        """The pixel gate of an output that takes its source's place. With a thumbnail the
        file has a new page layout on purpose: page 0 is compared, and the page count."""
        if generate_thumb:
            return tw.thumb_output_matches_source(src, dst, 1 if no_thumb_note else 2, timeout)
        return tw.pixel_identical(src, dst, timeout, load)

    if replaces_source:
        # Only a fully decoded, pixel-verified ZIP whose metadata was restored may replace
        # the original; on any failure the new file is dropped and the source stays.
        why = ""
        if exif_warn:
            why = "metadata restore failed"
        elif not tw.zip_integrity(write_dst, timeout, load):
            why = "in-place verification failed: ZIP integrity check"
        elif not pixels_match(write_dst):
            why = "in-place verification failed: pixel check"
        if why:
            tw.remove_quietly(write_dst)
            return res(f"ERROR ({why} - original untouched) | {name}")
        if in_place_final:
            # The source must still be the file this job read (audit round 35): an edit saved
            # meanwhile is kept, and the copy of a source that vanished is kept, not landed
            # on its empty name (owner's decision 42).
            state = tw.source_state(src, src_length, src_mtime_ns, src_ident)
            if state == "changed":
                tw.remove_quietly(write_dst)
                return res(f"ERROR ({SOURCE_CHANGED}) | {name}")
            if state != "same":
                return res(f"ERROR ({_kept_copy_text(state)}) | {name} | {write_dst}",
                           kept_copy=write_dst)
            # A read-only original keeps the attribute (owner's decision 6): the swap, the date
            # (already on the copy), then the attribute.
            was_read_only = tw.is_read_only(src)
            try:
                tw.move_file_replacing(write_dst, in_place_final)
            except OSError as e:
                tw.remove_quietly(write_dst)
                return res(f"ERROR (in-place replace failed) | {name} | {e}")
            if was_read_only:
                tw.set_read_only(in_place_final)
            elif was_read_only is None:
                # it could not be read: the swap went on, the line says so (audit round 38)
                date_note += f" {tw.READ_ONLY_UNCHECKED}"

    if route.how in (ROUTE_OVER, ROUTE_EMPTY):
        landed = _land_own_output(route, dst_seen_as, name)
        if landed:
            return res(landed, fd=True)
        staging_name = os.path.basename(route.lands_on)     # the file now has its name

    can_delete = False
    integrity_failed = False
    integrity_reason = ""
    if mode == 8:
        # Always verified, the [no thumb] path included: the staged file overwrites the
        # original. Decode alone is not enough (a truncated page still decodes): it must be
        # pixel-identical to the source it replaces, and its metadata restored.
        verify = write_dst if not tw.same_path(write_dst, src) else src
        # The line names the gate that failed (audit round 36, F2-1-12): until then a pixel
        # difference read "ZIP integrity check failed".
        if exif_warn:
            integrity_reason = "metadata restore failed"
        elif not tw.zip_integrity(verify, timeout, load):
            integrity_reason = "ZIP integrity check failed"
        else:
            # The source must still be the file this job read (audit round 38: until then
            # os.path.exists, False also when it cannot be read, and its verified copy was
            # dropped as "the original is gone"). A source that is gone or cannot be read keeps
            # the copy where it is, named (owner's decision 42); one that changed keeps its
            # place and the copy goes.
            state = tw.source_state(src, src_length, src_mtime_ns, src_ident)
            if state == "changed":
                integrity_reason = SOURCE_CHANGED
            elif state != "same":
                return res(f"ERROR ({_kept_copy_text(state)}) | {name} | {verify}",
                           kept_copy=verify)
            elif not pixels_match(verify):
                integrity_reason = "pixel check failed"
        if integrity_reason:
            integrity_failed = True
        else:
            can_delete = bool(opt["delete_source"])
    elif mode in (0, 9):
        # The original is archived in OLD_TIFFs/ only after this copy lands, so it must
        # decode first. Checked here, in the worker, to keep the decode parallel.
        if not tw.zip_integrity(write_dst, timeout, load):
            integrity_failed = True

    if lost_note and not (exif_warn or thumb_marker_failed or subfile_restore_failed
                          or history_failed):
        text = f"WARN (ZIP ok){lost_note}{no_thumb_note}{thumb_note}{date_note} | {name}"
    elif exif_warn or thumb_marker_failed or subfile_restore_failed or history_failed:
        text = ("WARN (exiftool failed, ZIP ok)" + lost_note + no_thumb_note + thumb_note + date_note
                + (" [thumb marker failed]" if thumb_marker_failed else "")
                + (" [subfiletype restore failed]" if subfile_restore_failed else "")
                + (" [history not written]" if history_failed else "")
                + f" | {name}")
    else:
        what = f"{comp} -> ZIP"
        if sizes:
            what += (f", recompressed: {_size_text(sizes[0])} -> {_size_text(sizes[1])}, "
                     f"{_percent(sizes[1], sizes[0])}")
        elif zipcheck is not None:
            what += f", {'without' if zipcheck == 1 else 'with'} predictor ({sample_note})"
        # Never "[SOURCE DELETED]" here (audit round 34): nothing is deleted yet, and in place
        # nothing ever is. The delete is said by _delete_sources, after it happened.
        text = f"OK ({what}){no_thumb_note}{thumb_note}{date_note} | {name}"
    return res(text, fd=True, staging_name=staging_name, can_delete=can_delete,
               integrity_failed=integrity_failed, integrity_reason=integrity_reason,
               size_before=sizes[0] if sizes else None, size_after=sizes[1] if sizes else None,
               zipcheck=zipcheck)


def _job_result(t, result):
    """A worker that raised is that file's error, never a lost file."""
    if isinstance(result, Exception):
        name = os.path.basename(t.src)
        return JobResult(f"ERROR (unexpected) | {name} | {type(result).__name__}: {result}",
                         name, t.src)
    return result


def effective_workers(run, paths, bytes_per_pixel):
    """The workers this run uses: --workers, clamped by --cap-workers and by the memory the
    ImageMagick processes need (not in a dry run, which starts none). 1 with
    --force-sequential."""
    opt = run.opt
    if not run.parallel:
        return 1
    workers = opt["workers"]
    if opt["cap_workers"] > 0:
        if workers > opt["cap_workers"]:
            run.log(f"Workers capped to {opt['cap_workers']} (--cap-workers)")
        workers = min(workers, opt["cap_workers"])
    if not opt["dry_run"]:
        # from the capped value: "reduced from 8 to 4" while 2 run said two wrong things
        workers = tw.memory_capped_workers(
            workers, paths, bytes_per_pixel, opt["worker_memory_fraction"], run.log)
    return max(1, workers)


# -- Modes 0-9 ------------------------------------------------------

@dataclass
class _Plan:
    """What run_modes is going to do."""
    jobs: list                  # the Jobs, in file order
    collision_notes: dict       # final_dst (lower case) -> the rename note of its result line


def _flat_destination(run, plan, f, final_dst, used_names):
    """Mode 2: where `f` goes in the flat output once --duplicate-action has dealt with a
    name another source folder already gave out; None when the file is skipped (reported
    here). `used_names`: the names given out so far, per output folder. Overwrite takes
    the earlier claimant out of the plan."""
    opt = run.opt
    log = run.log
    dest_dir = os.path.dirname(final_dst)
    dest_name = os.path.basename(final_dst)
    names = used_names.setdefault(dest_dir.lower(), set())
    stem, ext = os.path.splitext(dest_name)

    def taken(n, p):
        return n.lower() in names or os.path.exists(p)

    if dest_name.lower() in names:
        action = opt["duplicate_action"]
        if action == "Skip":
            run.count(f"SKIP (duplicate filename in flat output) | {f.name}")
            return None
        if action == "Overwrite":
            # Last claimant wins; the dropped file is still REPORTED.
            for sup in [t for t in plan.jobs if tw.same_path(t.final_dst, final_dst)]:
                run.count(f"SKIP (superseded by a later duplicate in flat output) | {sup.name}")
            plan.jobs = [t for t in plan.jobs if not tw.same_path(t.final_dst, final_dst)]
            log(f"OVERWRITE (duplicate filename in flat output) | {f.name}", "INFO")
        else:
            dest_name, final_dst = tw.numbered_name(dest_dir, stem, ext, taken)
    elif opt["duplicate_action"] == "Numbered" and not opt["overwrite"] \
            and not tw.same_path(final_dst, f.path) and os.path.exists(final_dst):
        # not claimed in this run but already on disk
        dest_name, final_dst = tw.numbered_name(dest_dir, stem, ext, taken)
    names.add(dest_name.lower())
    return final_dst


def _note_tiff_left(run, src):
    """A mode 8 run with --delete-source SKIPs a .tiff whose .tif was there before it (another
    run wrote it and could not delete the source, or it is another photo): nothing proves the .tif
    is its copy, so it stays, and the run says so (_report_tiffs_left; audit round 53, B-9)."""
    if (run.opt["mode"] == 8 and run.opt["delete_source"]
            and os.path.splitext(src)[1].lower() == ".tiff"):
        run.tiffs_left.append(os.path.basename(src))


def _report_tiffs_left(run):
    """The NOTE of the .tiff sources _note_tiff_left kept: one line, the first three names."""
    names = run.tiffs_left
    if names:
        more = f" (+{len(names) - 3} more)" if len(names) > 3 else ""
        run.log(f"NOTE: {len(names)} .tiff source(s) not deleted: the .tif of that name was there "
                f"before this run, and nothing shows it is their copy: {', '.join(names[:3])}{more}. "
                f"Compare the two and delete the one you do not want.", "WARN")


def _claimed_destination(run, plan, f, final_dst, claimed):
    """Modes other than 2: where `f` goes once a destination another source already
    claimed is renamed (the note for its result line goes into the plan); None when the
    file is skipped (reported here). `claimed`: destination -> the source that claimed it."""
    overwrite = run.opt["overwrite"]
    # Two sources can claim one destination: modes 4-7 flatten different trees
    # into a shared folder, and photo.tif and photo.tiff both map onto photo.tif.
    key = final_dst.lower()
    first = claimed.get(key)
    # When the earlier claimant IS the destination file (photo.tif, the output of an
    # earlier run, next to the photo.tiff it came from) this output already exists.
    if not overwrite and first and not tw.same_path(first, f.path) \
            and tw.same_path(first, final_dst):
        run.count(f"SKIP (exists) | {f.name}")
        _note_tiff_left(run, f.path)
        return None
    if first and not tw.same_path(first, f.path):
        stem, ext = os.path.splitext(os.path.basename(final_dst))
        cand_name, cand = tw.numbered_name(
            os.path.dirname(final_dst), stem, ext,
            lambda n, p: p.lower() in claimed or os.path.exists(p))
        plan.collision_notes[cand.lower()] = f" [renamed to {cand_name} to avoid collision]"
        final_dst = cand
    claimed[final_dst.lower()] = f.path
    return final_dst


def _keep_original_job(run, f, final_dst, write_dst, pre_comp, comp_map):
    """Modes 0/9: the Job for `f`, or None when the file is refused or skipped (reported
    here). `pre_comp`: its compression from the batch probe ("" when unknown);
    `comp_map`: that probe's result, to tell "not probed" from "probed, nothing read"."""
    opt = run.opt
    dry = opt["dry_run"]
    overwrite = opt["overwrite"]
    # Everything that can refuse the file is decided HERE, while planning, so a
    # skipped file is never queued.
    comp = pre_comp
    if f.path.lower() not in comp_map:
        try:
            comp = tw.ifd0_compression(f.path)
        except tw.ToolError:
            comp = ""
    if not comp:
        run.count(f"ERROR (exiftool check) | {f.name} | cannot detect compression{tw.because(f.path)}")
        return None
    # the decision process_job makes for the other modes (_compressed_skip, one copy)
    skip_line, _recompress = _compressed_skip(run, f.path, f.name, comp)
    if skip_line:
        run.count(skip_line)
        return None

    safe_checked = False
    if opt["safe_mode"]:
        pc = tw.tiff_page_count(f.path, opt["magick_timeout"])
        if not pc.ok:
            run.count(tw.page_count_error_line(pc, f.name, f.path))
            return None
        if pc.count > 1 and not tw.tiff_has_only_subfile_pages(
                f.path, pc.count, tw.THUMBNAIL_PAGE_TYPES, opt["magick_timeout"]):
            run.multi_paths.append(f.path)
            run.count(f"MULTI ({pc.count} pages - skipped, original untouched) | {f.name}")
            return None
        safe_checked = True

    if not tw.same_path(final_dst, f.path):
        # the copy lands on final_dst with a rename that replaces (audit round 38: an
        # unreadable file there read as "nothing there")
        there = tw.presence(final_dst)
        if there == "unknown":
            run.count(f"ERROR ({tw.UNREADABLE_DESTINATION}) | {f.name} | {final_dst}")
            return None
        if there != "absent" and not overwrite:
            run.count(f"SKIP (exists) | {f.name}")
            return None
        # only what the plan saw may be replaced, with --overwrite (audit round 42, Q1(a)):
        # that file, by its size and write time (round 50, round 42's m1)
        dst_seen = there != "absent"
        dst_seen_as = tw.file_identity(final_dst) if dst_seen else None
        planned_free = not dst_seen
    else:
        dst_seen = planned_free = False
        dst_seen_as = None

    keep_dir = None
    src_length = src_mtime_ns = 0
    src_ident = None
    if not dry:
        # Nothing moves here: the original stays in place until its compressed copy
        # has been written, decoded and put next to it (complete_keep_original).
        # Without --staging-dir the worker writes a temp sibling of final_dst, never
        # final_dst itself: for a .tif source that IS the original.
        if not run.staging:
            write_dst = tw.new_temp_sibling_path(final_dst, run.run_id)
            run.temp_files.add(write_dst)
        try:
            st = os.stat(f.path)
        except OSError as e:
            run.count(f"ERROR (cannot read the original) | {f.name} | {e}")
            return None
        keep_dir = tw.join_path(f.dir, "OLD_TIFFs")
        src_length = st.st_size
        src_mtime_ns = st.st_mtime_ns
        src_ident = tw.file_id(st)
    return Job(src=f.path, write_dst=write_dst, final_dst=final_dst, name=f.name,
               comp=comp, safe_checked=safe_checked, keep_dir=keep_dir,
               src_length=src_length, src_mtime_ns=src_mtime_ns, src_ident=src_ident, dst_seen=dst_seen,
               dst_seen_as=dst_seen_as, planned_free=planned_free)


def _warn_flat_output_in_the_input(run, files):
    """Mode 2 whose output folder is an input folder itself (no --output-dir, or --output-dir on
    the root): the files of its subfolders are COPIED into it, their originals stay
    uncompressed where they are, and every run adds another set of copies. Said once,
    before the work; nothing is refused for it."""
    opt = run.opt
    roots = {(f.input_root or f.dir).lower() for f in files}
    copies = {}
    is_root = {}           # out_dir -> is it an input root, by its name or by the system (A-6)
    apart = {}             # (out_dir, folder) -> is the folder another one than out_dir
    for f in files:
        dst = resolve_output(f, 2, f.input_root or f.dir, opt)
        if not dst:
            continue
        out_dir = os.path.dirname(dst)
        key = out_dir.lower()
        if key not in is_root:
            is_root[key] = key in roots or any(tw.same_file(out_dir, r) == "same" for r in roots)
        if not is_root[key] or tw.same_path(out_dir, f.dir):
            continue
        pair = (key, f.dir.lower())
        if pair not in apart:
            apart[pair] = key in roots or tw.same_file(out_dir, f.dir) != "same"
        if apart[pair]:
            copies[out_dir] = copies.get(out_dir, 0) + 1
    for out_dir, n in copies.items():
        run.log(f"Mode 2 writes into the input folder itself: {n} file(s) from its subfolders will be "
                f"COPIED into {out_dir} (the originals stay where they are, uncompressed, and "
                f"another run adds another set of copies). Pass --output-dir to keep the output apart.",
                "WARN")


def _plan_jobs(run, files, comp_map):
    """The Job of every file `mode` can work on: a _Plan. A file with no place to go, or
    refused before any work (a path too long, an output onto its own source, in modes
    0/9 an already compressed or multi-page file), is reported here, in file order, and
    not queued. Creates the output folders (not in a dry run)."""
    opt = run.opt
    staging = run.staging
    mode = opt["mode"]
    dry = opt["dry_run"]
    plan = _Plan(jobs=[], collision_notes={})
    used_names = {}        # mode 2: names given out per output folder
    claimed = {}           # other modes: destination -> the source that claimed it
    sources = {f.path.lower() for f in files} if 1 <= mode <= 7 else set()
    source_ids = {}        # tw.another_source's: the sources' disk ids, read once when asked
    if mode == 2:
        _warn_flat_output_in_the_input(run, files)
    for f in files:
        final_dst = resolve_output(f, mode, f.input_root or f.dir, opt)
        if not final_dst:
            run.count(f"SKIP (mode {mode} cannot resolve an output path) | {f.name}")
            continue
        # An output that takes its source's place keeps the source's name as it is spelled:
        # resolve_output writes ".tif", and `IMG.TIF` became `IMG.tif` (owner's decision 7).
        if tw.same_path(final_dst, f.path):
            final_dst = f.path

        # Modes 1-7 write a COPY elsewhere. A folder name can still make the output resolve
        # onto the source (export_zip_subfolder "TIFF" in mode 7, zip_suffix "_TIFF" in mode
        # 4), and the original was replaced with no OLD_TIFFs and no question. Modes
        # 1/3/4/6/7 never mean that; modes 2 (--output-dir on the input root) and 5 (a file
        # already inside ZIP\) do when the user asked for it on the command line, but not
        # when the settings overlay set the name.
        if 1 <= mode <= 7 and tw.same_path(final_dst, f.path):
            overlay_names = [n for n in run.overlay_applied if n in _OVERLAY_PATH_NAMES]
            if mode not in (2, 5) or overlay_names:
                why = (f"settings overlay: {', '.join(overlay_names)}" if overlay_names else
                       "check --zip-suffix / --zip-subfolder-name / --export-zip-subfolder / --export-tiff-subfolder")
                run.count(f"ERROR (mode {mode} would write over its own source - refused; {why}) | {f.name}")
                continue
        # The same source by ANOTHER path (A-6): --output-dir the input folder through a junction,
        # `subst` or a UNC name. Text says "another file"; with --overwrite the source was
        # replaced as an "earlier output" -- no pixel gate, no source_state, a new date -- and
        # without it every run added a `_vN` copy next to it. Asked of the system only where
        # something is there.
        if 1 <= mode <= 7 and not tw.same_path(final_dst, f.path) \
                and tw.presence(final_dst) in ("file", "other"):
            why = tw.output_is_source(final_dst, f.path)
            if why:
                run.count(f"ERROR ({why}) | {f.name} | {final_dst}")
                continue

        # An over-long output path used to fail deep inside the worker with a bare "No such
        # file or directory". Refused here, before anything is written. Every write lands
        # through a temp sibling of final_dst (+26 characters): in place, over an earlier
        # output, onto an empty place (audit round 50, E-1), modes 0/9 -- and a landing from a
        # --staging-dir on another volume copies into one (round 50, A-4).
        final_len = tw.path_units(final_dst) + TEMP_SIBLING_CHARS
        if final_len > MAX_PATH_CHARS:
            run.count(f"ERROR (path too long: {final_len} chars, Windows allows {MAX_PATH_CHARS}) | {f.name} | {final_dst}")
            continue
        # The output folder is NOT made here (audit round 50, A-5): the worker makes it when a
        # file is about to be written into it, the staging loop when one lands there.

        # A copy mode whose destination is ANOTHER source of this run: mode 2 with its output
        # in the input folder (a.tif in the root, a.tif in a subfolder), mode 5 with an
        # uncompressed TIFF living in ZIP\ (sub\x.tif -> ZIP\x.tif), mode 4 with a source in a
        # folder that ends in the suffix. With --overwrite that photo was replaced by the other
        # one, the only copy of it gone, exit code 0 (mode 5 since v3.0.0 at least). Never:
        # the file is refused, and the source it would have replaced is compressed as usual.
        # (Without --overwrite nothing is written over it: the worker answers SKIP (exists), or
        # --duplicate-action gives another name.) A file whose destination is ITSELF is the
        # in-place write, allowed. Modes 0/8/9 write in place and are not copy modes.
        replaces_another = final_dst.lower() in sources and not tw.same_path(final_dst, f.path)
        if 1 <= mode <= 7 and opt["overwrite"] and not replaces_another \
                and not tw.same_path(final_dst, f.path):
            # ... and ANOTHER source by another path (A-6): the system's answer, asked only of a
            # destination that is there; "cannot tell" refuses too.
            other = tw.another_source(source_ids, (s.path for s in files), final_dst)
            if other == "unknown":
                run.count(f"ERROR ({OUTPUT_MAYBE_SOURCE}) | {f.name} | {final_dst}")
                continue
            replaces_another = other == "same"
        if 1 <= mode <= 7 and opt["overwrite"] and replaces_another:
            hint = "; pass --output-dir" if mode == 2 else ""
            run.count(f"ERROR (mode {mode} {tw.REPLACES_ANOTHER_SOURCE}{hint}) | {f.name} | {final_dst}")
            continue

        if mode == 2:
            planned_free = (opt["duplicate_action"] == "Numbered" and not opt["overwrite"]
                            and not tw.same_path(final_dst, f.path))
            final_dst = _flat_destination(run, plan, f, final_dst, used_names)
        else:
            final_dst = _claimed_destination(run, plan, f, final_dst, claimed)
            # a collision rename looked at the disk for a free name
            planned_free = bool(final_dst) and final_dst.lower() in plan.collision_notes
        if not final_dst:
            continue

        if staging and not dry:
            if os.path.isfile(staging):
                run.count(f"ERROR (StagingDir exists as a file) | {f.name} | {staging}")
                continue
            # a staging folder that cannot be made is each file's ERROR, never FATAL (A-3)
            failed = tw.make_output_folder(staging)
            if failed:
                run.count(f"ERROR (cannot create the staging folder) | {f.name} | {failed}")
                continue
            write_dst = tw.join_path(staging, tw.staged_name(run.run_id, f.name))
        else:
            write_dst = final_dst

        # The same length guard for the staged path and for a final_dst a rename lengthened:
        # final_dst always with its temp sibling (above); a staged file is written as it is.
        write_len = tw.path_units(write_dst) + (0 if staging and not dry else TEMP_SIBLING_CHARS)
        final_len2 = tw.path_units(final_dst) + TEMP_SIBLING_CHARS
        if write_len > MAX_PATH_CHARS:
            run.count(f"ERROR (path too long: {write_len} chars, Windows allows {MAX_PATH_CHARS}) | {f.name} | {write_dst}")
            continue
        if final_len2 > MAX_PATH_CHARS:
            run.count(f"ERROR (path too long: {final_len2} chars, Windows allows {MAX_PATH_CHARS}) | {f.name} | {final_dst}")
            continue

        pre_comp = comp_map.get(f.path.lower(), "")
        if pre_comp == "-":
            pre_comp = ""

        if mode in (0, 9):
            job = _keep_original_job(run, f, final_dst, write_dst, pre_comp, comp_map)
            if job is None:
                continue
            plan.jobs.append(job)
        else:
            plan.jobs.append(Job(src=f.path, write_dst=write_dst, final_dst=final_dst,
                                 name=f.name, comp=pre_comp, planned_free=planned_free))
    return plan


class _GroupOutcome(NamedTuple):
    """What the workers of one group left for the steps that land their files."""
    staging_map: dict               # final_dst (lower case) -> the name of the file written
    unlanded_srcs: set              # the sources (lower case) whose output must not land:
                                    # every result that is not OK/WARN, and a failed landing
    integrity_failed_dst: set       # the final_dst (lower case) whose output failed its gate
    results: list                   # [(Job, JobResult)], in the order the workers finished


def _run_group(run, group_tasks, workers, collision_notes):
    """Run the workers of one group. Each result is logged and counted here, on the
    caller's thread, as it arrives. Returns a _GroupOutcome."""
    staging_map = {}
    unlanded_srcs = set()
    integrity_failed_dst = set()
    results = []
    load = float(max(1, min(workers, len(group_tasks))))
    for t, result in tw.run_tasks(group_tasks, lambda q: process_job(run, q, load), workers):
        r = _job_result(t, result)
        results.append((t, r))
        key_dst = t.final_dst.lower()
        if r.kept_copy:
            # its source vanished before the in-place swap: the copy stays (decision 42)
            run.temp_files.discard(r.kept_copy)
            run.kept_copies.add(r.kept_copy)
        if r.staging_name:
            staging_map[key_dst] = r.staging_name
        if r.multi:
            run.multi_paths.append(r.multi)
        text = r.result
        # Only an OK or WARN output ever lands. Until v3.2 only an ERROR kept its output from
        # landing: a --recompress-zip SKIP drops its output after writing it, and a leftover
        # the drop could not remove would have been landed by modes 0/9 -- and the original
        # archived for it.
        if tw.result_kind(text) not in (tw.Kind.OK, tw.Kind.WARN):
            unlanded_srcs.add(t.src.lower())
        if r.integrity_failed:
            integrity_failed_dst.add(key_dst)
            text = (f"ERROR ({r.integrity_reason or 'ZIP integrity check failed'} - "
                    f"source preserved) | {r.name}")
        elif t.src.lower() not in unlanded_srcs:
            if r.size_before is not None:
                run.recompressed[key_dst] = (r.size_before, r.size_after)
            elif r.zipcheck in run.predictor_chosen:
                run.predictor_chosen[r.zipcheck] += 1
        if r.no_gain and run.no_gain is not None:
            run.no_gain.record(t.src)
        if r.final_dst and key_dst in collision_notes:
            text += collision_notes[key_dst]
        if tw.result_kind(text) is tw.Kind.ERROR:
            text += tw.set_aside_note(run.swept, t.src)
        run.count(text)
    return _GroupOutcome(staging_map, unlanded_srcs, integrity_failed_dst, results)


def _counted_lines(outcome):
    """{id(Job): the result line _run_group counted as OK or WARN}: the lines Run.uncount may
    take back when that job's file then does not land. A result whose gate failed was counted
    as an ERROR and is not in it."""
    return {id(t): r.result for t, r in outcome.results
            if not r.integrity_failed and tw.result_kind(r.result) in (tw.Kind.OK, tw.Kind.WARN)}


def _move_staged(run, group_tasks, group_dir, outcome):
    """Move the staged files of a group to their final destination (modes 0/9 land in
    _archive_originals). A staged file whose gate failed is dropped, never moved."""
    log = run.log
    staging = run.staging
    dry = run.opt["dry_run"]
    staging_map = outcome.staging_map
    unlanded_srcs = outcome.unlanded_srcs
    integrity_failed_dst = outcome.integrity_failed_dst
    counted = _counted_lines(outcome)
    result_of = {id(t): r for t, r in outcome.results}
    opt = run.opt

    def not_landed(t, key_dst, text):
        """`t`'s OK/WARN was counted when its worker finished: the file did not land, so it is
        this error and nothing else (audit round 34)."""
        unlanded_srcs.add(t.src.lower())
        run.recompressed.pop(key_dst, None)
        if id(t) in counted:
            run.uncount(counted[id(t)])
        run.error(text)

    if staging and not dry:
        moved = 0
        for t in group_tasks:
            if t.keep_dir:
                continue
            key_dst = t.final_dst.lower()
            if key_dst not in staging_map:
                continue
            stage_path = tw.join_path(staging, staging_map[key_dst])
            if key_dst in integrity_failed_dst or t.src.lower() in unlanded_srcs:
                # a bad ZIP must not replace the original: drop the staged file
                tw.remove_quietly(stage_path)
                run.recompressed.pop(key_dst, None)
                continue
            dest_path = t.final_dst
            if tw.same_path(stage_path, dest_path):
                continue
            dest_name = os.path.basename(dest_path)
            if not os.path.exists(stage_path):
                # never an OK (audit round 35, F1-1-06)
                not_landed(t, key_dst, f"ERROR (not landed) | {dest_name} | the compressed file "
                                       f"is gone before it could land: {os.path.basename(stage_path)}")
                continue
            r = result_of.get(id(t))
            replaces = tw.same_path(dest_path, t.src)
            deletes_after = (opt["mode"] == 8 and bool(opt["delete_source"])
                             and r is not None and r.can_delete)
            # The source must still be the file the worker read (audit round 35): an edit saved
            # meanwhile is kept and the staged copy of the old one goes; the copy of a source
            # that vanished stays in the staging folder (owner's decision 42). Asked by the
            # landing itself, right before each rename onto the destination: a copy from a
            # staging folder on another volume takes seconds, and a comparison made only before
            # it let the old version land over a file saved during the copy (the review).
            # Replaced: the own source, or what the worker SAW there with --overwrite (audit
            # round 42, owner's answer Q1(a)) -- while it is still that file (round 50, round
            # 42's m1: its size and write time, asked right before each rename). A file saved
            # there since is never replaced.
            over_seen = (not replaces and r is not None and r.dst_seen and bool(opt["overwrite"]))
            may_replace = replaces or over_seen
            seen = {}
            recheck = None
            if replaces or deletes_after or over_seen:
                def recheck(t=t, r=r, seen=seen, over_seen=over_seen, dest_path=dest_path,
                            asks_source=replaces or deletes_after):
                    if over_seen and not tw.is_as_seen(dest_path, r.dst_seen_as):
                        return tw.DESTINATION_CHANGED
                    if not asks_source:
                        return None
                    seen["state"] = tw.source_state(t.src, r.src_length if r else None,
                                                    r.src_mtime_ns if r else None,
                                                    r.src_ident if r else None)
                    return None if seen["state"] == "same" else "the source is not the file that was read"
            # Mode 8 and a run that deletes prove the bytes of a copy from another volume
            # (owner's decision 9); a read-only original keeps the attribute (decision 6) -- in
            # mode 8 the .tif of a read-only .tiff too (owner's answer Q20, audit round 53).
            was_read_only = (replaces or opt["mode"] == 8) and tw.is_read_only(t.src)
            verify = True if (replaces or opt["mode"] == 8 or opt["delete_source"]) else None
            # The output folder is made when the first file lands in it (audit round 50: A-5;
            # one that cannot be made is this file's ERROR, A-3).
            failed = tw.make_output_folder(os.path.dirname(dest_path))
            failure = (("error", f"{tw.CANNOT_CREATE_FOLDER}: {failed}") if failed else
                       tw.land_staged_file(stage_path, dest_path, run.run_id,
                                           replace=may_replace, verify=verify, recheck=recheck))
            if failure is None:
                if was_read_only:
                    tw.set_read_only(dest_path)
                elif was_read_only is None:
                    _read_only_unchecked(run, t.src)
                moved += 1
                continue
            state = seen.get("state", "same")
            if state == "changed":
                tw.remove_quietly(stage_path)
                not_landed(t, key_dst, f"ERROR ({SOURCE_CHANGED}) | {t.name}")
                continue
            if state != "same":
                run.kept_copies.add(stage_path)
                not_landed(t, key_dst, f"ERROR ({_kept_copy_text(state)}) | {t.name} | {stage_path}")
                continue
            unlanded_srcs.add(t.src.lower())
            run.recompressed.pop(key_dst, None)
            # Its OK/WARN was counted when the worker finished: the file did not land, so it
            # is this error and nothing else (audit round 34).
            if id(t) in counted:
                run.uncount(counted[id(t)])
            kind, detail = failure
            if kind == "missing":
                run.error(f"ERROR (move failed) | {dest_name} | the move reported success and "
                          f"nothing is there")
            elif kind == "size":
                run.error(f"ERROR (size mismatch after move) | {dest_name} | what is there has "
                          f"another size than the file written: check it")
            elif detail in (tw.DESTINATION_APPEARED, tw.DESTINATION_CHANGED):
                # audit round 42 (A-1): another program or run saved a file there meanwhile;
                # round 50 (round 42's m1): not the file the worker saw there
                run.error(f"ERROR ({detail}) | {t.name} | {dest_path}")
            elif detail.startswith(tw.CANNOT_CREATE_FOLDER):
                run.error(f"ERROR ({tw.CANNOT_CREATE_FOLDER}) | {t.name} | "
                          f"{detail[len(tw.CANNOT_CREATE_FOLDER) + 2:]}")
            else:
                # A failed move leaves the destination whole (one rename, or a copy to a temp
                # sibling first): what is there is what was there.
                run.error(f"ERROR (move exception) | {dest_name}: {detail} | not landed: "
                          f"{dest_name} is as it was before the run")
            # The staged file would stay in the staging folder for ever. It goes only while
            # its source is there: otherwise it may be the only copy (fail closed).
            if os.path.exists(stage_path):
                if os.path.isfile(t.src):
                    tw.remove_quietly(stage_path)
                else:
                    run.kept_copies.add(stage_path)
                    run.log(f"  the source is missing: the compressed copy stays in "
                            f"{stage_path}", "WARN")
        if moved > 0:
            log(f"  -> Moved {moved} file(s) -> {group_dir}")


def _archive_originals(run, group_tasks, outcome):
    """Modes 0/9: the copy lands first, THEN the original goes to OLD_TIFFs/. A task
    whose worker failed, skipped or wrote a copy that does not decode never touches
    its original; its leftover is dropped."""
    log = run.log
    staging = run.staging
    dry = run.opt["dry_run"]
    staging_map = outcome.staging_map
    unlanded_srcs = outcome.unlanded_srcs
    integrity_failed_dst = outcome.integrity_failed_dst
    counted = _counted_lines(outcome)
    if not dry:
        kept = 0
        for t in group_tasks:
            if not t.keep_dir:
                continue
            key_dst = t.final_dst.lower()
            if staging:
                written = tw.join_path(staging, staging_map[key_dst]) if key_dst in staging_map else None
            else:
                written = t.write_dst
            if t.src.lower() in unlanded_srcs or key_dst in integrity_failed_dst:
                if written:
                    tw.remove_quietly(written)
                run.recompressed.pop(key_dst, None)
                continue
            if not written or not os.path.exists(written):
                # The verified copy is gone before it could land (another program, a cleaner):
                # never an OK (audit round 35, F1-1-06).
                run.recompressed.pop(key_dst, None)
                if id(t) in counted:
                    run.uncount(counted[id(t)])
                run.error(f"ERROR (not landed) | {t.name} | the compressed file is gone before it "
                          f"could land: {os.path.basename(written or t.write_dst)}")
                continue
            # the values the worker checked the source against (the plan's: modes 0/9)
            k_err = complete_keep_original(run, written, t.src, t.final_dst, t.keep_dir,
                                           t.src_length, t.src_mtime_ns, dst_seen=t.dst_seen,
                                           dst_seen_as=t.dst_seen_as, src_ident=t.src_ident)
            if k_err:
                if not isinstance(k_err, KeptCopy):
                    tw.remove_quietly(written)
                run.recompressed.pop(key_dst, None)
                if id(t) in counted:
                    run.uncount(counted[id(t)])     # it did not land (audit round 34)
                if isinstance(k_err, Appeared):
                    # audit round 42 (A-1): a file saved there during the run is never replaced
                    run.error(f"ERROR ({k_err}) | {t.name} | {t.final_dst}")
                else:
                    run.error(f"ERROR (keep original) | {t.name} | {k_err}")
            else:
                kept += 1
        if kept > 0:
            log(f"  -> {kept} original(s) archived in OLD_TIFFs after their compressed copy landed")


def _delete_sources(run, outcome):
    """Mode 8: a .tiff source is deleted only after its .tif landed and decodes there."""
    opt = run.opt
    log = run.log
    mode = opt["mode"]
    dry = opt["dry_run"]
    results = outcome.results
    if mode == 8 and not dry:
        deleted = 0
        for t, r in results:
            if r.result.startswith("SKIP (exists)"):
                _note_tiff_left(run, t.src)
            # nothing to delete when it is gone; one that cannot be read is said below, by
            # tw.source_state (audit round 38: os.path.exists skipped it without a word)
            if not r.can_delete or tw.presence(t.src) == "absent":
                continue
            if tw.same_path(t.src, t.final_dst):
                # in place: the original was already replaced by the compressed file
                continue
            src_name = os.path.basename(t.src)
            if t.src.lower() in outcome.unlanded_srcs:
                # Its landing failed (_move_staged, which counted the error): whatever sits at
                # final_dst is not this run's file -- an older one would pass the check below
                # (audit round 29).
                log(f"  -> source preserved, its compressed copy did not land | {src_name}", "WARN")
                continue
            if not os.path.exists(t.final_dst):
                run.error(f"ERROR (final destination missing, source preserved) | {src_name}")
                continue
            # The pixel gate ran on the STAGED file: the file that authorises the delete
            # is checked again where it actually sits.
            if not tw.zip_integrity(t.final_dst, opt["magick_timeout"]):
                run.error(f"ERROR (final ZIP failed integrity - source preserved) | {src_name}")
                continue
            # Right before the delete: the source must still be the file the worker read
            # (audit round 35). A file saved meanwhile is another photo: it stays.
            state = tw.source_state(t.src, r.src_length, r.src_mtime_ns, r.src_ident)
            if state == "gone":
                continue
            if state != "same":
                why = ("changed after it was compressed" if state == "changed"
                       else "cannot be read now")
                run.error(f"ERROR (source not deleted: it {why}) | {src_name} | its compressed "
                          f"copy {os.path.basename(t.final_dst)} is in place, both files are there")
                continue
            try:
                tw.remove_file(t.src)     # a read-only source is deleted too
                deleted += 1
            except OSError as e:
                # The compressed copy DID land: its OK stands, and the line says what is on
                # disk (audit round 34).
                run.error(f"ERROR (source not deleted: {e}) | {src_name} | its compressed copy "
                          f"{os.path.basename(t.final_dst)} is in place, both files are there")
        if deleted > 0:
            log(f"  -> Deleted {deleted} source file(s) after successful move")


def _input_roots(run):
    """(the input folders, the entries that do not exist), or None after logging why the
    run cannot start: an unusable list file, or no folder that exists (--input-dir together
    with --input-dir-file is refused before, by run_main). The missing ones are logged here;
    the caller counts them."""
    opt = run.opt
    log = run.log
    # Several input folders separated by ';' (the wizard's AutoFind), or --input-dir-file.
    entries = opt["input_dir"].split(";")
    if opt["input_dir_file"]:
        try:
            entries = tw.read_input_dir_file(opt["input_dir_file"])
        except tw.UsageError as e:
            log(f"ERROR: {e}", "ERROR")
            return None

    # A typo used to fall through to "No TIFF files found" and exit 0.
    input_roots, missing_roots = tw.resolve_input_dirs(entries)

    for m in missing_roots:
        log(f"ERROR: {tw.input_dir_problem(m)}", "ERROR")
    if not input_roots:
        log("No valid input directories specified.", "ERROR")
        log(f"Log: {log.path}")
        return None
    return input_roots, missing_roots


def _flat_output_below(run, mode, root):
    """Mode 2 with an --output-dir INSIDE the input folder `root` (audit round 51, F-6; owner's
    answer Q15: the backend's fix): the wizard's default `<folder>\\ZIP_flat` was read back as
    input on every repeat, and Numbered gave every photo another `_vN` copy, exit 0. None when
    nothing is left out; else a function of a file's folder: "in" (the output folder or below
    it: left out), "unknown" (the system could not compare it: left out too) or None.

    Inside by the folder segments (the text), or -- the output named by another path, a junction
    or a `subst` letter -- by tw.same_file's question, asked of each folder of the tree once. The
    output being the root ITSELF keeps what it did (the WARN of _warn_flat_output_in_the_input:
    the in-place route, every gate)."""
    out = run.opt["output_dir"]
    if mode != 2 or not out:
        return None
    out = tw.full_path(out)
    relation = tw.same_file(out, root)
    if relation == "same":
        return None
    if relation == "unknown":
        return lambda d: "unknown"
    if tw.segments_below(out, root) is not None:
        # below the root by its name: list_files follows no link, so nothing else of the tree
        # can be that folder
        return lambda d: "in" if tw.segments_below(d, out) is not None else None
    try:
        out_id = tw.disk_id(out)
        root_id = tw.disk_id(root)
    except OSError:
        return lambda d: "unknown"
    if out_id is None or root_id is None or out_id[0] != root_id[0]:
        return None             # not there yet, or on another volume: no folder of the tree is it
    verdicts = {root.lower(): None}

    def where(d):
        key = d.lower()
        if key in verdicts:
            return verdicts[key]
        parent = os.path.dirname(d)
        v = where(parent) if parent and not tw.same_path(parent, d) and \
            tw.segments_below(parent, root) is not None else None
        if v is None:
            try:
                v = "in" if tw.disk_id(d) == out_id else None
            except OSError:
                v = "unknown"
        verdicts[key] = v
        return v
    return where


def _collect_files(run, mode, input_roots):
    """The TIFFs of every input folder that `mode` works on, each with the root it was
    found under, sorted by path. Logs what was left out and why."""
    log = run.log
    all_files = []
    seen_files = set()
    excluded = backups = leftovers = outside = 0
    unreadable = []
    in_output = {}
    cannot_tell = []        # (root, file): left out because the system could not compare
    for root in input_roots:
        dir_files = discover(run, mode, root, unreadable)
        in_flat_output = _flat_output_below(run, mode, root)
        for f in dir_files:
            # overlapping roots ("dir;dir\sub") list the same file twice
            if f.path.lower() in seen_files:
                continue
            seen_files.add(f.path.lower())
            # mode 2's own output folder inside the input (F-6): never input
            where = in_flat_output(f.dir) if in_flat_output is not None else None
            if where is not None and where != "unknown":
                in_output[root] = in_output.get(root, 0) + 1
                continue
            # this toolkit's own backups, in EVERY mode, relative to THIS root
            if tw.path_excluded(f.dir, root, SKIPPED_BACKUP_NAMES):
                backups += 1
                continue
            # staged/temp files an interrupted run left behind -- not a photo with a date in front of its
            # name (tw.is_leftover_name, thumbnails' and Diagnose's rule; audit round 61, round 60's check m4)
            if tw.is_leftover_name(f.name):
                leftovers += 1
                continue
            if tw.path_excluded(f.dir, root, run.exclude_names):
                excluded += 1
                continue
            # --include-folders: only the folders of those names (the root's own name counts)
            if not tw.path_included(f.dir, root, run.include_names):
                outside += 1
                continue
            # after the filters: a file they leave out is no ERROR (audit round 52, round 51's n1)
            if where == "unknown":
                cannot_tell.append((root, f))
                continue
            f.input_root = root
            all_files.append(f)
        if len(input_roots) > 1 and dir_files:
            log(f"  Found {len(dir_files)} TIFF(s) in: {root}")

    def left_out(folder):
        """The run's filters leave this folder out below every input folder it lies in."""
        inside = [r for r in input_roots if tw.segments_below(folder, r) is not None]
        return all(tw.path_excluded(folder, r, [*SKIPPED_BACKUP_NAMES, *run.exclude_names])
                   or not tw.path_included(folder, r, run.include_names) for r in inside)
    tw.report_unread_folders(log, run.error, unreadable, input_roots, left_out)
    for root, n in in_output.items():
        out = tw.full_path(run.opt["output_dir"])
        log(f"Left out {n} file(s) in the output folder {out}: it lies inside the input "
            f"folder {root}, and mode 2 does not read its own output")
    # A file left out because the system could not tell whether its folder is the output folder
    # is not "nothing to do": each is an ERROR and the run ends with exit 1, in a dry run too
    # (round 51's checker, B2: an output folder whose stat is denied left the whole tree out,
    # "No TIFF files found", exit 0 -- dev16 said 2 ERRORs, exit 1). Still never read as input:
    # it may be this run's own output.
    if cannot_tell:
        out = tw.full_path(run.opt["output_dir"])
        log(f"Left out {len(cannot_tell)} file(s): the system cannot tell whether their folder is "
            f"the output folder {out} (a read failed) - mode 2 does not read its own output", "WARN")
        for _root, f in cannot_tell:
            run.error(f"ERROR ({FOLDER_MAYBE_OUTPUT}) | {f.name} | {f.path}")
    _report_earlier_staging(run)
    if run.exclude_names:
        log(f"Excluded {excluded} file(s) under: {'; '.join(run.exclude_names)}")
    if run.include_names:
        log(f"Left out {outside} file(s) not inside a folder named: {'; '.join(run.include_names)}")
    if backups > 0:
        log(f"Skipped {backups} file(s) in {'/'.join(SKIPPED_BACKUP_NAMES)} (this toolkit's own backups)")
    if leftovers > 0:
        log(f"Skipped {leftovers} staged/temp file(s): they are named as a run's staged or temp file", "WARN")

    # Sorted by full path: the _v2 renames of the plan must not depend on the listing order.
    return sorted(all_files, key=lambda f: f.path.lower())


def _default_mode8_staging(run, input_roots):
    """Mode 8 without -StagingDir: this run's own staging folder, created and registered
    for the cleanup. Returns it, or None when the user refuses it (asked only on an
    interactive console) or it cannot be made (audit round 50); the reason is logged here."""
    log = run.log
    # Same-volume staging makes the final move one rename. With several input roots
    # there is no single same-volume choice: the temp folder (the move then copies next
    # to the destination first).
    if len(input_roots) == 1:
        # a short name: it sits INSIDE the user's tree and every staged path is built
        # under it
        default_staging = tw.join_path(input_roots[0], "_cs8_" + tw.new_run_id())
    else:
        default_staging = os.path.join(tempfile.gettempdir(), "_cs8_" + tw.new_run_id())
    msg = ("Mode 8 deletes source files after compression. A staging directory is required "
           "to avoid overwriting originals before verification.")
    log(msg, "WARN")
    log("Recommended: provide --staging-dir on a fast local drive.", "WARN")
    log(f"Default temporary staging will be used: {default_staging}", "WARN")
    if _is_interactive():
        tw.say("")
        tw.say(msg)
        tw.say(f"Staging directory: {default_staging}")
        try:
            answer = input("Use default temporary staging? [Y/n]: ")
        except EOFError:
            answer = ""
        if answer.strip().lower().startswith("n"):
            log("Mode 8 aborted: no staging directory selected.", "ERROR")
            return None
    failed = tw.make_output_folder(default_staging)
    if failed:
        # a logged refusal with exit 1, never a FATAL (audit round 50, A-3)
        log(f"Mode 8 cannot create its staging folder ({failed}): nothing was written.", "ERROR")
        return None
    staging = default_staging
    run.staging = staging
    run.cleanup_dirs.append(staging)
    run.created_default_staging = True
    return staging


def run_modes(run, bound):
    opt = run.opt
    log = run.log
    mode = opt["mode"]
    dry = opt["dry_run"]
    overwrite = opt["overwrite"]

    resolved = _input_roots(run)
    if resolved is None:
        return 1
    input_roots, missing_roots = resolved

    # A RELATIVE --output-dir is resolved ONCE, against the current folder: re-based on each
    # input root it scattered one flat output across A\out and B\out.
    # Normalised too when it is absolute (audit round 52, round 51's m1): the root typed with `/`,
    # a trailing separator or `\\.` is the root, not "the same folder by another path".
    if opt["output_dir"]:
        opt["output_dir"] = tw.full_path(opt["output_dir"])

    # a bad path in a ';' list still yields exit code 1
    run.err += len(missing_roots)

    log(f"Log: {log.path}")
    # Mode 8 resolves final_dst == src for a .tif source, so the compressed file is moved ON
    # TOP of the original whether or not --delete-source was passed.
    if mode == 8 and not opt["delete_source"]:
        log("NOTE: mode 8 replaces each original in place (verified pixel-identical first). "
            "--delete-source additionally removes a .tiff source whose output is written as .tif.", "WARN")
    delete_text = "ON" if opt["delete_source"] else "OFF"
    if opt["delete_source"] and mode != 8:
        delete_text = "ignored (mode 8 only)"
        log(f"--delete-source is ignored: only mode 8 deletes a source, and this is mode {mode}. "
            f"Every original stays.", "WARN")
    log(f"Mode: {mode} | Workers: {opt['workers']} | "
        f"OutputDir: {opt['output_dir'] or '(in-place/flat)'} | Staging: {run.staging or 'disabled'} | "
        f"DryRun: {dry} | SafeMode: {opt['safe_mode']} | SkipLzw: {opt['skip_lzw_as_compressed']} | "
        f"Overwrite: {overwrite} | DeleteSource: {delete_text}")
    if opt["recompress_zip"]:
        memory = run.no_gain.path if run.no_gain is not None else "off"
        log(f"RecompressZip: ON (ZIP without a predictor; kept when at least "
            f"{opt['recompress_min_saving']:g}% smaller) | no-gain memory: {memory}")
    if opt["zip_predictor"] == "auto":
        log("ZipPredictor: auto (a sample of each file decides with or without the predictor; "
            "the file is written once)")
    if run.include_names:
        log(f"Only folders named: {'; '.join(run.include_names)}")

    report_stranded(run, input_roots)

    files = _collect_files(run, mode, input_roots)
    run.total = len(files)

    if run.total == 0:
        if run.err:     # every file left out by an ERROR above (B2): not "none found"
            log(f"No TIFF file left to process for mode {mode} in: {'; '.join(input_roots)} "
                f"(see the ERROR lines above)", "WARN")
        else:
            log(f"No TIFF files found for mode {mode} in: {'; '.join(input_roots)}", "WARN")
        run.summary()
        log(f"Log: {log.path}")
        return _exit_code(run)

    log(f"Found: {run.total} TIFF(s)")

    # One exiftool run per ~400 files instead of one per file. A file missing from the map
    # is probed on its own at its decision point.
    probe_start = time.time()
    comp_map = tw.get_compression_map([f.path for f in files])
    log(f"Compression probe: {len(comp_map)}/{run.total} file(s) in "
        f"{int((time.time() - probe_start) * 1000)}ms")
    if opt["recompress_zip"]:
        # The predictor of the ZIP files, the same way: one exiftool per ~400 of them.
        zips = [f.path for f in files if tw.is_zip_compression(comp_map.get(f.path.lower(), ""))]
        if zips:
            probe_start = time.time()
            run.recompress_facts = tw.get_recompress_facts(zips)
            log(f"Predictor probe: {len(run.recompress_facts)}/{len(zips)} ZIP file(s) in "
                f"{int((time.time() - probe_start) * 1000)}ms")

    # Mode 8 always stages: the original stays until its replacement is verified.
    if mode == 8 and not dry and not run.staging.strip():
        if _default_mode8_staging(run, input_roots) is None:
            return 1

    plan = _plan_jobs(run, files, comp_map)
    tasks = plan.jobs
    _sweep_leftovers(run, tasks)

    if not tasks:
        # INFO when nothing went wrong: every file skipped as already compressed is the
        # expected outcome of a re-run.
        log(f"No tasks to process (mode {mode} filtered all {run.total} file(s))",
            "WARN" if run.err > 0 else "INFO")
        if run.no_gain is not None:
            run.no_gain.save()
        _report_tiffs_left(run)
        run.summary()
        log(f"Log: {log.path}")
        _remove_default_staging(run)
        return _exit_code(run)

    # Only an in-place write or mode 8's delete gate runs a pixel compare in the workers;
    # modes 0/9 only decode-check the output before it lands.
    needs_compare = mode == 8 or any(tw.same_path(t.write_dst, t.src) for t in tasks)
    workers = effective_workers(run, [t.src for t in tasks],
                                tw.COMPARE_BYTES_PER_PIXEL if needs_compare
                                else tw.CONVERT_BYTES_PER_PIXEL)

    # Grouped by the folder the outputs land in
    groups = {}
    for t in tasks:
        groups.setdefault(os.path.dirname(t.final_dst).lower(), []).append(t)

    for key in sorted(groups):
        group_tasks = groups[key]
        group_dir = os.path.dirname(group_tasks[0].final_dst)
        # the header names the folder the outputs land in
        if len(groups) > 1 or len(group_tasks) > 1:
            log("")
            log(f"-- Group: {group_dir} ({len(group_tasks)} file(s))")
        # The group's folder is made when its first file is written (the worker) or lands (the
        # staging loop): never here, for files that are then all skipped (audit round 50, A-5),
        # and one that cannot be made is its files' ERROR, not a FATAL (A-3).

        outcome = _run_group(run, group_tasks, workers, plan.collision_notes)
        _move_staged(run, group_tasks, group_dir, outcome)
        _archive_originals(run, group_tasks, outcome)
        _delete_sources(run, outcome)

    if run.no_gain is not None:
        run.no_gain.save()
    _report_tiffs_left(run)
    run.summary()
    log(f"Log: {log.path}")
    _remove_default_staging(run)
    return _exit_code(run)


def _exit_code(run):
    """run_modes' exit code: 1 on any error, and 1 when an original is still stranded in
    OLD_TIFFs with nothing in its place (owner's decision 16: a scheduled preset must show it;
    the STRANDED lines are WARN), said on the last line."""
    left = run.stranded - run.restored
    if left > 0:
        # A run WITH --restore-stranded that could not put one back says so instead of asking
        # for the option it was given (the review of that round).
        tried = run.opt["restore_stranded"] and not run.opt["dry_run"]
        what = ("this run could not restore them: see the STRANDED lines above" if tried
                else "run with --restore-stranded")
        run.log(f"exit 1: {left} original(s) stranded in OLD_TIFFs - {what}", "WARN")
        return 1
    return 1 if run.err > 0 else 0


def _sweep_leftovers(run, tasks):
    """What a killed run left next to the files this run writes (tw.sweep_leftovers: removed
    only on all six conditions; another exiftool's temp file next to a photo set aside, never
    removed), the temp folder's own temp files, and a note about the files an earlier run left
    in a --staging-dir (reported, never removed). On the caller's thread, before the first group
    (audit round 34)."""
    dry = run.opt["dry_run"]
    swept = tw.sweep_leftovers([(t.final_dst, t.src) for t in tasks], run.run_id, dry)
    tw.report_swept(run.log, swept, dry)
    run.swept = swept
    tw.report_temp_sweep(run.log, dry, {os.path.dirname(t.src) for t in tasks})
    if run.staging and not run.created_default_staging:
        tw.report_staged_leftovers(run.log, run.staging, run.run_id)


def _is_interactive():
    try:
        return sys.stdin is not None and sys.stdin.isatty() and sys.stdout.isatty()
    except (AttributeError, ValueError):
        return False


def _remove_default_staging(run):
    """Remove the default staging folder only when this run created it (mode 8) and it is
    empty; one that still holds staged files is kept, with a pointer to it."""
    staging = run.staging
    if not run.created_default_staging or not os.path.isdir(staging):
        return
    try:
        left = os.listdir(staging)
    except OSError:
        return
    if not left:
        try:
            os.rmdir(staging)
        except OSError:
            pass
    else:
        run.log(f"NOTE: {len(left)} file(s) left in temporary staging: {staging}", "WARN")


# -- Entry point ----------------------------------------------------

def run_main(argv, state):
    if tw.asks_for_help(argv):
        tw.say(tw.help_text(PARAMS, "convert_tiff.py compress", __doc__))
        return 0
    try:
        opt, bound = tw.parse_args(argv, PARAMS)
    except tw.UsageError as e:
        tw.say(f"ERROR: {e}")
        return tw.EXIT_USAGE

    # The overlay is applied before anything reads a parameter. A -Param given on the command
    # line always beats it; an invalid entry never stops the run.
    overlay = tw.apply_settings_overlay(SCRIPT_NAME, OVERLAY_SPECS, opt, bound,
                                        tw.INSTALL_DIR, PARAMS)
    if overlay["info"]:
        tw.say(overlay["info"])
    for w in overlay["warnings"]:
        tw.say(f"WARNING: settings overlay: {w}")

    # There is no default mode: until v3.0.0 a run without --mode was the "legacy" mode,
    # which compressed the CURRENT folder in place. A forgotten --mode must never do that.
    if "mode" not in bound:
        tw.say("ERROR: --mode is required: the modes are 0 to 9")
        tw.say("       Example: python convert_tiff.py compress --mode 9 --input-dir <folder>")
        return tw.EXIT_USAGE
    if not 0 <= opt["mode"] <= 9:
        tw.say(f"ERROR: --mode {opt['mode']} does not exist: the modes are 0 to 9")
        return tw.EXIT_USAGE
    if opt["input_dir_file"] and "input_dir" in bound:
        tw.say("ERROR: pass --input-dir or --input-dir-file, not both")
        return tw.EXIT_USAGE
    if tw.output_dir_error(opt["output_dir"]):
        tw.say(f"ERROR: {tw.output_dir_error(opt['output_dir'])}")
        return 1

    try:
        exclude_names = tw.parse_exclude_folders(opt["exclude_folders"])
        include_names = tw.parse_folder_names(opt["include_folders"], "--include-folders", "TIFF16")
    except tw.UsageError as e:
        tw.say(f"ERROR: {e}")
        return tw.EXIT_USAGE

    # Only "thumbnail AFTER the main image" is supported: every page classifier of this
    # project treats page 0 as the main image, so a thumbnail-first file would read as
    # multi-page and be refused by every later run.
    if opt["generate_thumbnail"] and opt["thumb_page"] < 1:
        tw.say(f"ERROR: --thumb-page {opt['thumb_page']} is not supported: the thumbnail must come AFTER the main image.")
        tw.say("       Page 0 has to stay the full-resolution image -- safe mode classifies a")
        tw.say("       thumbnail-first file as multi-page, so every later run would skip it.")
        tw.say("       Use --thumb-page 1 (the default).")
        return tw.EXIT_USAGE

    srgb = tw.resolve_srgb_profile(opt["srgb_profile"])
    # A profile path from the settings overlay that does not exist must never stop a run:
    # warn and auto-detect. A --srgb-profile typed on the command line still fails.
    if opt["srgb_profile"] and not srgb and "srgb_profile" in overlay["applied"]:
        tw.say(f"WARNING: settings overlay: srgb_profile not found: {opt['srgb_profile']}; "
               f"using the auto-detected profile")
        opt["srgb_profile"] = ""
        srgb = tw.resolve_srgb_profile("")
    if opt["srgb_profile"] and not srgb:
        tw.say(f"ERROR: --srgb-profile not found: {opt['srgb_profile']}")
        return 1

    missing = tw.missing_tools(["exiftool", "magick"])
    if missing:
        tw.say(f"ERROR: Required tools not found in PATH: {', '.join(missing)}")
        tw.say("Please install the missing tools and try again.")
        return 1
    problem = tw.exiftool_status_problem()
    if problem:
        tw.say(f"ERROR: {problem}")
        return 1

    log = tw.RunLog(SCRIPT_NAME)
    run = Run(opt, log, overlay["applied"])
    run.srgb_profile = srgb
    run.exclude_names = exclude_names
    run.include_names = include_names
    if opt["recompress_zip"]:
        run.no_gain = NoGainMemory.open(log, opt["zip_level"])
    state["run"] = run
    if run.staging.strip():
        run.cleanup_dirs.append(run.staging)

    log(f"tiff-workflow {tw.TOOLKIT_VERSION} | compress_tiff_zip.py | {tw.python_label()}")
    if overlay["info"]:
        log(overlay["info"])
    for w in overlay["warnings"]:
        log(f"settings overlay: {w}", "WARN")
    if opt["generate_thumbnail"] and not srgb:
        log("WARN: no sRGB ICC profile found -- embedded thumbnails from wide-gamut sources "
            "(ProPhoto, AdobeRGB) will have shifted colours. Pass --srgb-profile <path.icc> to fix.", "WARN")
    # --thumb-page is accepted for compatibility but only page 1 is implemented.
    if opt["generate_thumbnail"] and opt["thumb_page"] > 1:
        log(f"WARN: --thumb-page {opt['thumb_page']} is not implemented -- the thumbnail is always "
            f"written at page 1 (right after the main image). Ignoring the value.", "WARN")

    note = " [FORCED via --force-sequential]" if opt["force_sequential"] else ""
    tw.say(f"{tw.python_label()} ({'PARALLEL' if run.parallel else 'SEQUENTIAL'}){note}")
    return run_modes(run, bound)


def _restore_moved_originals(run):
    """Put back every original whose compressed copy never landed (complete_keep_original
    stopped between its steps 3 and 4). Step 4 ran exactly when its temp sibling is gone: the
    copy is in place and the original stays in OLD_TIFFs, as for every completed file.

    Nothing at the destination is ever deleted (audit round 49, round 42's m4: whatever stood
    there went unless it was a ZIP TIFF that verified -- a photo another program saved there
    meanwhile too). Step 4 is one rename that never replaces, so nothing of this run is ever
    half-written there. The original goes back to its own name only where NOTHING is (the
    rename that never replaces); anything else keeps it in OLD_TIFFs, said by name."""
    for mv in list(run.moved_originals):
        try:
            if tw.presence(mv["backup"]) != "file":
                continue
            tmp = mv.get("tmp")
            if tmp and tw.presence(tmp) == "absent" and tw.presence(mv["final_dst"]) == "file":
                run.moved_originals.remove(mv)      # landed: kept in OLD_TIFFs as planned
                continue
            if tw.presence(mv["original"]) != "absent":
                run.log(f"NOT RESTORED (interrupt cleanup) | {mv['original']} - something is at "
                        f"its name now and is kept", "ERROR")
                run.log(f"ORIGINAL LEFT IN OLD_TIFFs: {mv['backup']}", "ERROR")
                continue
            os.makedirs(os.path.dirname(mv["original"]), exist_ok=True)
            tw.move_file_to_empty(mv["backup"], mv["original"])
            run.moved_originals.remove(mv)
            run.log(f"RESTORED (interrupt cleanup) | {mv['original']}", "WARN")
        except Exception as e:
            run.log(f"RESTORE FAILED | {mv['original']}: {e}", "ERROR")
            run.log(f"ORIGINAL LEFT IN OLD_TIFFs: {mv['backup']}", "ERROR")


def cleanup_after_stop(run):
    """After Ctrl+C or an unhandled error: put back any original whose compressed copy never
    landed, THEN remove this run's staged and temp files.

    The originals come first, and a second Ctrl+C cannot cut the clean-up short: SIGINT is
    ignored until it is done (audit round 35, F2-2-05; until then a second Ctrl+C during the
    clean-up of the temporaries ended it silently and left the original in OLD_TIFFs). Since
    audit round 49 the hold covers the temporaries too (a handful of deletes): a second Ctrl+C
    there left a temp sibling next to the photos. The copies kept because their original
    vanished (run.kept_copies) stay."""
    held = False
    previous = None
    try:
        previous = signal.signal(signal.SIGINT, signal.SIG_IGN)
        held = True
    except (ValueError, OSError):
        pass                    # not the main thread: nothing to hold
    try:
        _restore_moved_originals(run)
        tw.cleanup_run_files(run.cleanup_dirs, run.run_id, keep=run.kept_copies)
        for path in list(run.temp_files):
            if path not in run.kept_copies:
                tw.remove_temp_file(path)       # with its _exiftool_tmp (E-5)
        if run.created_default_staging:
            try:
                os.rmdir(run.staging)     # only when it is empty
            except OSError:
                pass
    finally:
        if held:
            try:
                signal.signal(signal.SIGINT, previous if previous is not None else signal.default_int_handler)
            except (ValueError, OSError, TypeError):
                pass
    # what --recompress-zip learned before the stop is kept
    if run.no_gain is not None:
        run.no_gain.save()


def main(argv=None):
    tw.setup_console()
    problem = tw.temp_path_problem()
    if problem:
        tw.say(problem)
        return 1
    state = {}
    try:
        return run_main(sys.argv[1:] if argv is None else argv, state)
    except BaseException as e:
        if isinstance(e, SystemExit):
            raise
        # Only Ctrl+C is an interrupt; any other error is a failed run and exits 1 (a real
        # failure was once logged as "Interrupted!" and read as success).
        run = state.get("run")
        interrupted = isinstance(e, KeyboardInterrupt)
        text = ("Interrupted! Cleaning up staging files..." if interrupted else
                f"FATAL (unhandled error) | {type(e).__name__}: {e} | cleaning up staging files...")
        if run:
            run.log(text, "WARN" if interrupted else "ERROR")
            try:
                cleanup_after_stop(run)
            except BaseException:
                # The originals were put back first, with Ctrl+C held; what was cut short is
                # the removal of this run's temporary files (audit round 35: say so).
                try:
                    run.log("Clean-up interrupted: some temporary files of this run may be "
                            "left (a later run removes them)", "WARN")
                except BaseException:
                    pass
        else:
            tw.say(text)
        return 130 if interrupted else 1


if __name__ == "__main__":
    sys.exit(main())
