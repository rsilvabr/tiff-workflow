"""copy_exif_to_tiff.py -- copy the EXIF of a Fuji S3/S5 Pro JPEG (or RAF) into the TIFF
exported from the same shot, optionally compressing the TIFF to ZIP/Deflate in the same
pass.

    python convert_tiff.py copy-exif --input-dir <session folder> [--compress-zip] [--dry-run]
    python convert_tiff.py copy-exif --input-dir <root> --auto-find --folder-pattern S5pro

The command line (v3.1): `--name value`, every yes/no as `--x` / `--no-x`, also as
`python -m tiff_workflow.copy_exif_to_tiff ...`; `--help` lists the options.
tools/legacy_args.py translates a line of v3.0.0 or of the .ps1 (`-Name value`,
`-SafeMode:$false`). Exit code 0 when every file went right, 1 when any file failed or an
input folder does not exist (with --fail-on-warn also on a warning or a TIFF without a
JPEG), 2 when the command line cannot run as written. docs/README_copy_exif.md has the
reference.
"""

import os
import re
import shutil
import sys
from dataclasses import dataclass
from typing import NamedTuple, Optional

from . import common as tw
from .common import P

# -- CLI PARAMETERS -------------------------------------------------
# The defaults are the settings of this script: edit them here, or leave the file alone
# and put them in .tiff_workflow_settings.json (the names in OVERLAY_SPECS).
PARAMS = (
    P("input_dir", "str", ""),
    P("workers", "int", 16, lo=1, hi=64),
    P("dry_run", "switch"),
    P("skip_if_tiff_has_exif", "switch"),
    P("skip_lzw_as_compressed", "switch"),
    P("safe_mode", "bool", True),
    P("icc_policy", "str", "never"),
    P("compress_zip", "switch"),
    P("output_dir", "str", ""),
    P("staging_dir", "str", ""),
    P("overwrite", "switch"),
    P("auto_find", "switch"),
    P("folder_pattern", "str", "S5pro"),
    P("magick_timeout", "int", 30),
    P("fail_on_warn", "switch"),
    P("zip_level", "int", 7, lo=1, hi=9, help="ZIP (Deflate) level 1-9: lower writes faster and a little larger, the pixels are the same (7 = what ImageMagick writes when it is not told)"),
    P("exclude_folders", "str", "", help="';'-separated folder NAMES to skip during discovery"),
    P("worker_memory_fraction", "float", 0.8, help="Cap parallel workers so their ImageMagick processes fit in this share of free memory; 0 = no cap"),
    P("input_dir_file", "str", "", help="UTF-8 text file, one input folder per line (the wizard uses it when --input-dir would exceed the command-line limit)"),
)

# Settings overlay (.tiff_workflow_settings.json): the ONLY names it can change in this script,
# each with the type/range it must have. Never a safety or per-run setting (input_dir,
# output_dir, staging_dir, workers, dry_run, safe_mode, skip_lzw_as_compressed, overwrite, ...):
# tests/test_settings_overlay.py pins that.
# OVERLAY-SPECS-BEGIN
OVERLAY_SPECS = {
    "magick_timeout": "int:1:",
    "worker_memory_fraction": "float:0:2",
    "zip_level": "int:1:9",
}
# OVERLAY-SPECS-END

SCRIPT_NAME = "copy_exif"          # section of the settings overlay
LOG_NAME = "Copy-S5Pro-Exif"       # Logs/<this>/, the name the logs always had

# A destination that cannot be compared with the other TIFFs of the run (B3 of audit round 51's
# checker; one that IS one of them is tw.REPLACES_ANOTHER_SOURCE, compress's words).
MAYBE_REPLACES_ANOTHER = ("cannot tell whether the output is another source file of this run - "
                          "refused")

# Tool-output folders AutoFind never descends into, matched as segments BELOW the root.
AUTOFIND_SKIP = ("Logs", "OLD_TIFFs", "ZIP", "_EXPORT", "converted_zip")


class Run:
    """The state of one run: options, log, counters."""

    def __init__(self, opt, log):
        self.opt = opt
        self.log = log
        self.run_id = tw.new_run_id()
        self.cleanup_dirs = []
        self.exclude_names = []
        self.counter = self.total = 0
        self.ok = self.skip = self.zip_skip = self.miss = 0
        self.err = self.warn = self.multi = 0
        self.multi_paths = []
        # Destinations already claimed in this run (only used with --output-dir, where every
        # session writes into the same folder). Shared across folders on purpose.
        self.claimed_dest = {}
        # Every TIFF of the run ({lower path: path}) and their disk ids (tw.another_source):
        # with --output-dir and --overwrite none of them may be replaced by another's copy
        # (B3). Filled before the first folder is processed (_add_sources).
        self.sources = {}
        self.source_ids = {}
        self._dir_listing = {}
        # Staged ZIPs kept because their TIFF vanished before they could land (owner's
        # decision 42): named in their ERROR line, never removed by the interrupt clean-up.
        self.kept_copies = set()
        # what the sweep set aside next to the photos (B-4): a photo's ERROR line names it
        self.swept = tw.Swept([], [], [])

    def count(self, line):
        self.counter += 1
        kind = tw.result_kind(line)
        if kind is tw.Kind.OK:
            self.ok += 1
            # OK+SKIP-ZIP: the EXIF WAS written, only the ZIP step was skipped (already
            # compressed / output exists) -- an OK, not a skip (audit round 21).
            if line.startswith("OK+SKIP-ZIP"):
                self.zip_skip += 1
        elif kind is tw.Kind.SKIP:
            self.skip += 1
        elif kind is tw.Kind.MISS:
            self.miss += 1
        elif kind is tw.Kind.ERROR:
            self.err += 1
        elif kind is tw.Kind.WARN:
            self.warn += 1
        elif kind is tw.Kind.MULTI:
            self.multi += 1
        self.log(f"[{self.counter}/{self.total}] {line}", kind.level)

    def error(self, text):
        """Count an error and log it, in one step: an error that is logged but not
        counted ends in exit code 0, and the wizard reads that as success."""
        self.err += 1
        self.log(text, "ERROR")

    def uncount(self, line):
        """The mirror of count: take back the OK or WARN of a result whose staged ZIP did not
        land after all (the ERROR that says so is counted by error()). `counter` is not
        touched: the file was processed. Caller's thread only (audit round 34)."""
        kind = tw.result_kind(line)
        if kind is tw.Kind.OK:
            self.ok -= 1
            if line.startswith("OK+SKIP-ZIP"):
                self.zip_skip -= 1
        elif kind is tw.Kind.WARN:
            self.warn -= 1

    def names_in(self, directory):
        """{lower-case name: real name} of the files in a folder (cached)."""
        key = directory.lower()
        if key not in self._dir_listing:
            self._dir_listing[key] = {f.name.lower(): f.name
                                      for f in tw.list_files(directory, False)}
        return self._dir_listing[key]


class JpegMatch(NamedTuple):
    """The file find_jpeg_pair chose for a TIFF."""
    path: str
    used_base: str      # the base name that matched (the TIFF's own, or with a suffix stripped)
    kind: str           # "exact", "variant" or "heuristic"
    source: str         # "JPEG" or "RAF"


@dataclass(frozen=True)
class Pair:
    """One TIFF and the file its EXIF comes from: what process_pair works on. `jpeg` to
    `source` are None when no JPEG or RAF was found. `refused`: why its destination may not be
    written (_refused_destination), None when it may."""
    tiff: str
    tif_name: str
    tif_base: str
    dest_name: str
    jpeg: Optional[str]
    used_base: Optional[str]
    kind: Optional[str]
    source: Optional[str]
    refused: Optional[str] = None


class PairResult(NamedTuple):
    """What process_pair returns: the result line, the path of a multi-page TIFF it
    skipped, the name of the staged ZIP it registered for the move, and the TIFF as it was
    when the ZIP read it (size, write time: os.stat after the EXIF write, before the ZIP step
    reads it). A staged ZIP lands over its TIFF only while the TIFF is still that file
    (tw.source_state, audit round 35), and gets that write time. `dst_seen`: the worker saw a
    file at the destination in another folder (--output-dir) and --overwrite lets it go: only
    then may the staged ZIP replace what is there (audit round 43, owner's answer Q1(a)) -- and
    only while it is that file: `dst_seen_as`, its (size, write time) at the look (audit round
    50, round 42's m1)."""
    line: str
    multi: Optional[str] = None
    staged: Optional[str] = None
    src_length: Optional[int] = None
    src_mtime_ns: Optional[int] = None
    src_ident: Optional[int] = None     # tw.file_id (audit round 63, R1)
    dst_seen: bool = False
    dst_seen_as: Optional[tuple] = None


def find_jpeg_pair(run, tif, jpg_index):
    """The JPEG (or RAF) a TIFF takes its EXIF from, or None.

    Search order (first hit wins), each step over every search folder: JPEG exact -> JPEG
    without the Capture One variant suffix (_1, _2 ...) -> RAF exact -> RAF without the
    variant suffix -> JPEG heuristic (_\\d{3,4} stripped). The RAF steps come before the
    heuristic: for DSC_0001.tif, DSC_0001.RAF is the right source and DSC.jpg is not
    (audit round 20). Folders: the TIFF's, its JPEG/ and JPG/ subfolders, then the same
    three one level up."""
    d = tif.dir
    base = tif.stem
    parent = tw.parent_dir(d)
    variant = re.sub(r"_\d{1,2}$", "", base)
    heur = re.sub(r"(_\d{3,4})$", "", base)
    steps = [(base, "exact", "JPEG")]
    if variant != base and variant:
        steps.append((variant, "variant", "JPEG"))
    steps.append((base, "exact", "RAF"))
    if variant != base and variant:
        steps.append((variant, "variant", "RAF"))
    if heur != base and heur:
        steps.append((heur, "heuristic", "JPEG"))
    candidates = [d, tw.join_path(d, "JPEG"), tw.join_path(d, "JPG")]
    if parent:
        candidates += [parent, tw.join_path(parent, "JPEG"), tw.join_path(parent, "JPG")]
    search_dirs = [c for c in candidates if os.path.isdir(c)]
    for b, kind, src in steps:
        for sd in search_dirs:
            if src == "JPEG":
                key = sd.lower() + "|" + b.lower()
                if key in jpg_index:
                    return JpegMatch(jpg_index[key], b, kind, "JPEG")
                # The index only covers the scanned root, so the parent folder (and its
                # JPEG/JPG subfolders) is probed on disk.
                for ext in (".jpg", ".jpeg"):
                    probe = tw.join_path(sd, b + ext)
                    if os.path.isfile(probe):
                        return JpegMatch(probe, b, kind, "JPEG")
            else:
                # From the folder listing, not a built path: the listing has the real
                # name (.RAF), a built path the case it was given.
                real = run.names_in(sd).get((b + ".raf").lower())
                if real:
                    return JpegMatch(tw.join_path(sd, real), b, kind, "RAF")
    return None


def _jpeg_copy_args(source, tag_source, icc_tag, target, plan=None, blocks=(), exif_source=None):
    """The exiftool tag arguments that copy the camera's EXIF onto the TIFF `target`.
    `source` is "JPEG" or "RAF"; `tag_source` the file the tags are read from (the JPEG/RAF
    itself, or the container made for a '%' name), `exif_source` the one the EXIF is read from where that is another
    (_tag_sources); `icc_tag` "-ICC_Profile" or ""; `plan`: what tw.exif_copy_plan decided for this pair (None: the
    table alone); `blocks`: the arguments for its XMP and IPTC (tw.block_copy_args), [] when they bring nothing: the
    TIFF's blocks then stay byte for byte.

    The EXIF goes by the ONE table, tw.EXIF_COPY_TABLE (audit round 63): by value, without the
    source's thumbnail directory, and without what describes the JPEG's picture or file -- its
    resolution and colour tags made a 300 dpi TIFF one of 72 dpi, and gave a ProPhoto TIFF the
    white point of sRGB.

    No -unsafe: it stamps the JPEG's GEOMETRY (ImageWidth/Height, ExifImageWidth/Height,
    Orientation) onto a TIFF whose dimensions legitimately differ (Capture One crops and
    resizes). The embedded thumbnail/preview images do not belong on the TIFF either."""
    tags = (["-tagsfromfile", exif_source or tag_source] + tw.exif_copy_args(source, plan)
            + ["--ThumbnailImage", "--PreviewImage", "--JpgFromRaw"])
    # A RAF's EXIF describes its embedded 1440x960 preview: the focal-plane resolution
    # (630 vs 1861 px/cm on an S5 Pro) is wrong for the TIFF.
    if source == "RAF":
        tags += ["--FocalPlaneXResolution", "--FocalPlaneYResolution", "--FocalPlaneResolutionUnit"]
    if icc_tag:
        tags += ["-tagsfromfile", tag_source, icc_tag]
    tags += blocks
    if plan is not None:
        tags += tw.exif_copy_deletions(plan)
    tags.append(target)
    return tags


class Exif(NamedTuple):
    """Both sides of a pair as tiffraw.exif_directories read them, and what the copy does with them
    (tw.exif_copy_plan), with their XMP and IPTC (tw.block_copy_plan). `nothing`: why there is nothing to copy, or
    "". `there`: what the source has to give stands in the TIFF already, as after an earlier run: nothing is written,
    and nothing is wrong. `tiff_blocks`: the TIFF's tw.BlockReading where it was read, else None."""
    source: tw.tiffraw.ExifDirectories
    before: tw.tiffraw.ExifDirectories
    plan: tw.ExifCopy
    nothing: str = ""
    blocks: tw.BlockCopy = tw.BlockCopy()
    tiff_blocks: Optional[tw.BlockReading] = None
    there: bool = False

    @property
    def idle(self):
        """Nothing is to be written."""
        return bool(self.nothing) or self.there


#: The tags of page 0 with metadata that is no EXIF: XMP, IPTC, Photoshop.
_BLOCK_TAGS = (700, 33723, 34377)


def _read_blocks(p, source, before, without):
    """(tw.BlockCopy, the TIFF's tw.BlockReading or None, what its XMP and IPTC say of tw.COPY_STATEMENTS, whether the
    source's would bring a TIFF without any something): what the XMP and the IPTC of the pair do in this copy. A camera's
    JPEG has none and a Hyper Utility TIFF neither: then nothing is started for them. Blocks that cannot be read are not
    copied, and the line says so; an exiftool that was ended while it read them (Ctrl+C, no answer) is no such block:
    ToolError. `without`: see tw.block_copy_plan."""
    try:
        xmp, photoshop, _icc = tw.tiffraw.jpeg_blocks(p.jpeg)
    except tw.tiffraw.TiffRawError:         # exif_directories read it a moment ago
        xmp, photoshop = True, b"?"
    trouble = []

    def reading(path, packet=b""):
        try:
            return tw.block_reading(path, packet)
        except (tw.ToolError, ValueError) as e:
            if isinstance(e, tw.ToolError) and (tw.tasks_stopping() or not (e.output or "").strip()):
                raise
            trouble.append(f"the XMP and IPTC of {os.path.basename(path)} cannot be read, none is copied")
            return None
    its = tw.NO_BLOCKS
    if xmp or photoshop or any(("IFD0", c) in source.entries for c in _BLOCK_TAGS):
        its = reading(p.jpeg) or tw.NO_BLOCKS
        tag = source.entries.get(("IFD0", 33723))
        its = its._replace(iptc_trouble=its.iptc_trouble or tw.iptc_unsound(tag and tag.value, photoshop))
    exif_says = tw.exif_statements(before)
    gives = bool(tw.block_copy_plan(its, tw.NO_BLOCKS, {}).wanted)
    brings = tw.block_copy_plan(its, tw.NO_BLOCKS, exif_says, without)
    own = tw.NO_BLOCKS if not any(("IFD0", c) in before.entries for c in _BLOCK_TAGS) else None
    # The TIFF's are read when something comes, or when the source's EXIF has a text the TIFF's own has not
    ask = brings.wanted or brings.kept or any(
        texts and not exif_says[name] for name, texts in tw.exif_statements(source).items())
    if own is None and ask:
        try:
            tags = tw.tiffraw.read_structure(p.tiff).pages[0].tags
        except tw.tiffraw.TiffRawError:
            tags = {}
        packet, iptc, photoshop = map(tags.get, (700, 33723, 34377))
        own = reading(p.tiff, (packet.value or b"RDF") if packet else b"")
        if own is None:             # nobody can say what it holds: nothing comes beside it
            says = {name: [None] for name in exif_says}
            return tw.BlockCopy(warns=tuple(trouble)), None, says, gives
        own = own._replace(iptc_trouble=own.iptc_trouble or tw.iptc_unsound(
            iptc and iptc.value, photoshop and photoshop.value, of_tiff=True))
    if own is None:
        return brings._replace(warns=(*trouble, *brings.warns)), None, {}, gives
    plan = tw.block_copy_plan(its, own, exif_says, without)
    return plan._replace(warns=(*trouble, *plan.warns)), own, tw.block_statements(own), gives


#: The dates a TIFF can hold once more in its XMP or IPTC, and the EXIF date each one repeats.
_DATE_TWINS = {"XMP-photoshop:DateCreated": "DateTimeOriginal", "XMP-exif:DateTimeOriginal": "DateTimeOriginal",
               "IPTC:DateCreated": "DateTimeOriginal", "XMP-xmp:CreateDate": "CreateDate",
               "XMP-exif:DateTimeDigitized": "CreateDate", "IPTC:DigitalCreationDate": "CreateDate"}


def _stale_dates(tiff, before, dates, own=None):
    """["XMP-photoshop:DateCreated is still 2025:03:09 11:12:07"] for the XMP and IPTC dates of the TIFF that
    contradict the EXIF date this copy brings (`dates`, ExifCopy.dates): programs that prefer the XMP go on
    showing the old one, and copy-exif does not change it. `own`: the TIFF's tw.BlockReading where it was read.
    Asked only when a date changes, so not on a second run."""
    if not dates or not any(("IFD0", c) in before.entries for c in _BLOCK_TAGS):
        return []
    try:
        found = (own or tw.block_reading(tiff)).values
    except (tw.ToolError, ValueError):
        return ["the TIFF's XMP and IPTC dates could not be read"]

    def digits(text):
        return re.sub(r"\D", "", text[:19])
    return [f"{tag} is still {found[tag]}" for tag, name in _DATE_TWINS.items()
            if name in dates and digits(str(found.get(tag, "")))
            and not digits(dates[name]).startswith(digits(str(found[tag])))]


def _read_exif(p, icc_policy, without=None):
    """(Exif, None), or (None, the ERROR line): what this pair's copy does, decided from the EXIF of both
    files before anything is written (audit round 63). A JPEG or RAF whose EXIF cannot be read is not one
    without EXIF; a TIFF whose tags cannot be read (one given twice, a type of Exif 3) is left alone: nobody
    could say what the copy did to it. `without`: the blocks of the source left out (tw.block_copy_plan)."""
    try:
        source = tw.tiffraw.exif_directories(p.jpeg)
    except tw.tiffraw.TiffRawError as e:
        why = tw.open_problem(p.jpeg) or tw.one_line(tw.without_paths(e, [p.jpeg]))
        return None, f"ERROR (the EXIF of {os.path.basename(p.jpeg)} cannot be read: {why}) | {p.tif_name}"
    why = tw.tags_unreadable(p.tiff)
    if not why:
        try:
            before = tw.tiffraw.exif_directories(p.tiff)
        except tw.tiffraw.TiffRawError as e:
            why = tw.open_problem(p.tiff) or tw.one_line(tw.without_paths(e, [p.tiff]))
        else:
            odd = [(k, e.why) for k, e in before.entries.items() if e.value is None and e.why != "not loaded"]
            if odd:
                why = f"{odd[0][0][0]} tag {odd[0][0][1]}: {odd[0][1]}"
            elif before.twice:
                why = "{} tag {} is there twice".format(*min(before.twice))
    if why:
        return None, f"ERROR (the tags of the TIFF cannot be read - nothing written) | {p.tif_name} | {why}"
    try:
        blocks, tiff_blocks, elsewhere, gives = _read_blocks(p, source, before, without)
    except tw.ToolError as e:
        return None, f"ERROR (the XMP and IPTC could not be read - nothing written) | {p.tif_name} | {tw.one_line(e)}"
    plan = tw.exif_copy_plan(source, before, p.source, elsewhere, blocks.kept)
    warns, notes = [*plan.warns, *blocks.warns], [*plan.notes]
    if blocks.left_out and (plan.changes or blocks.wanted):
        notes.append(f"XMP left out: {', '.join(blocks.left_out)}")
    nothing, there = "", False
    if not plan.brings and not blocks.wanted and not (
            icc_policy != "never" and p.source != "RAF" and tw.tiffraw.jpeg_blocks(p.jpeg)[2]):
        # A second run over a pair whose JPEG has only XMP, IPTC or the name of a program: the first said OK
        fresh = tw.exif_copy_plan(source, tw.tiffraw.NO_EXIF, p.source).brings
        there = not warns and (gives or any(k in before.entries and tw.same_exif_value(
            k, e, source.byteorder, before.entries[k], before.byteorder) for k, e in fresh.items()))
        if there:
            notes.append(f"the TIFF has all of {os.path.basename(p.jpeg)} already")
        else:
            nothing = "nothing to copy: {} has no EXIF{}".format(
                os.path.basename(p.jpeg), " of a camera" if source.entries else "")
    if not nothing and not there:
        why = tw.unfollowed_pointer(p.tiff)
        if why:
            return None, f"ERROR ({why}: not checked, so nothing is written) | {p.tif_name}"
        warns += _stale_dates(p.tiff, before, plan.dates, tiff_blocks)
    plan = plan._replace(warns=tuple(warns), notes=tuple(notes), cannot=plan.cannot + blocks.cannot)
    return Exif(source, before, plan, nothing, blocks, tiff_blocks, there), None


def _tag_sources(p, exif, side, own):
    """(the file the EXIF is copied from, the one the rest is copied from): the JPEG or RAF itself, or what stands
    in for it, a temp file added to `own`. exiftool expands printf codes in the -tagsfromfile ARGUMENT: a JPEG named
    `50%off.jpg` is read as `50ff.jpg`, exiftool warns and STILL EXITS 0, so its tags are parked in a container with
    a safe name; and of a JPEG with a second EXIF that differs only the first is given. So is the EXIF alone of one whose
    XMP or IPTC exiftool cannot park, when nothing of them is to come. Raises ToolError."""
    try:
        meta = tw.backup_tiff_metadata(p.jpeg, side)
    except tw.ToolError as e:
        if exif.blocks.wanted or not _blocks_named([_exiftool_sentence(e.output, [p.jpeg])]):
            raise
        try:
            meta = tw.exif_container(tw.tiffraw.jpeg_exif_block(p.jpeg), side, p.jpeg)
        except tw.tiffraw.TiffRawError:
            raise e from None
    if meta:
        own.append(meta)
    if not exif.source.first:
        return meta or p.jpeg, meta or p.jpeg
    first = tw.exif_container(exif.source.first, side, p.jpeg)
    own.append(first)
    return first, meta or p.jpeg


def _exiftool_sentence(output, paths):
    """What exiftool gave as the reason of a failure, for the line: its first "Error: ...", else its first
    "Warning: ...", without the paths."""
    said = tw.without_paths(output or "", paths)
    for word in ("Error", "Warning"):
        m = re.search(rf"^\s*{word}:\s*(.+?)[\s-]*$", said, re.M)
        if m:
            return f"exiftool: {m.group(1)}"
    return ""


class ZipStaged(NamedTuple):
    """What _zip_staged did. Neither `error` nor `skip` set: the staged file may be registered for the move.
    `error`: the ERROR result line -- the staged file is gone, and so is the copy in
    --output-dir. `skip`: why the ZIP step was not even tried; nothing was written, the EXIF
    copy (and the copy in --output-dir) stays: OK+SKIP-ZIP."""
    error: str = ""
    skip: str = ""


def _zip_staged(run, name, tiff_target, facts, write_dst, timeout, load_factor, drop_copy, own, decode):
    """The ZIP half of process_pair: write `tiff_target` as ZIP to the staged file
    `write_dst` and prove it. Returns a ZipStaged. `facts`: tiff_target's tw.tiff_facts.
    `drop_copy` removes the copy in --output-dir; `own`: see process_pair. `decode`: the ZIP lands
    over the photo itself, which no copy outlives -- tw.written_wrong decodes its compressed strips
    (audit round 59)."""
    own.append(write_dst)       # a staged name carries this run's id: this pair's, half written too
    # magick turned a neutral RGB TIFF into a 1-channel gray one with the RGB profile still
    # in it, and the pixel gate below cannot see that (audit round 28). The source layout
    # picks the -type that keeps it and is the reference for the layout gate after the write.
    src_pages = facts.pages
    if src_pages is None:
        why = tw.because(tiff_target)
        drop_copy()
        return ZipStaged(error=f"ERROR (sample layout unreadable) | {name}{why}")
    if tw.layout_has_float(src_pages):
        # The EXIF is in; a ZIP through ImageMagick would round floating-point samples (audit
        # round 46, D-2): the ZIP step is skipped and the copy kept, as for the alpha below.
        return ZipStaged(skip=tw.FLOAT_NOT_REWRITTEN)
    type_args = tw.magick_keep_type_args(src_pages)
    # A page ImageMagick would write as another picture, with the pixel gate below blind to it
    # (audit round 55): the ZIP step is skipped and the EXIF copy kept, as for the alpha below.
    try:
        wrong = tw.written_wrong(tiff_target, decode=decode)
    except tw.tiffraw.TiffRawError as e:
        line = tw.pages_unreadable_line(tiff_target, name, e)
        drop_copy()
        return ZipStaged(error=line)
    if wrong:
        return ZipStaged(skip=wrong)
    if not tw.associated_alpha_rewritable(tiff_target, src_pages, timeout):
        # The EXIF is in; only the ZIP cannot be made without changing the alpha. Nothing is
        # wrong with the file: the ZIP step is skipped and the copy kept (audit round 34;
        # until then an ERROR on every run).
        return ZipStaged(skip="associated alpha that is not opaque")
    # Tags tiffraw cannot parse (a tag given twice, a type of Exif 3) cannot be checked after the
    # write, and a tag nothing carries would go with no copy kept (audit round 60, the whole-series
    # review's m1: round 55 compressed such a file with "[tags not checked]", and a private tag was
    # lost). compress refuses the same file: the EXIF is in, no ZIP is written.
    unparsed = tw.tags_unreadable(tiff_target)
    if unparsed:
        return ZipStaged(skip=f"the tags cannot be read: {unparsed}")

    def drop_staged():
        tw.remove_quietly(write_dst)
        drop_copy()

    # The OUTPUT is escaped: a '%' in the name sends the output somewhere else while
    # magick still exits 0.
    try:
        tw.magick_run(["-quiet", tw.magick_input(tiff_target), "-compress", "zip"]
                      + tw.zip_level_args(run.opt["zip_level"]) + type_args
                      + [tw.magick_path_spec(write_dst)])
    except tw.ToolError as e:
        failure = tw.one_line(e.output)
    else:
        failure = (None if os.path.exists(write_dst)
                   else f"magick reported success but wrote no file (expected: {write_dst})")
    if failure is not None:
        drop_staged()
        return ZipStaged(error=f"ERROR (magick ZIP) | {name} | {failure}")

    # The staged ZIP is moved ON TOP of the TIFF it came from and there is no OLD_TIFFs
    # backup on this path, so it must be proven pixel-identical first. A zero exit from
    # magick is not proof: a page-short or truncated file still exits 0 and still decodes.
    if not tw.tiff_sample_layout_kept(src_pages, write_dst):
        drop_staged()
        return ZipStaged(error=f"ERROR (sample layout changed: {' '.join(src_pages)} - original untouched) | {name}")

    # The metadata and the page markers go in BEFORE the pixel gate, so the gate reads the
    # bytes that land, as in compress (audit round 29; until then the gate ran first and
    # exiftool rewrote the file after it).
    # Same '%' trap as the JPEG copy, for a TIFF whose NAME carries one.
    # The metadata and the page markers go back in one exiftool (v3.1 phase 4).
    try:
        tiff_meta = tw.backup_tiff_metadata(tiff_target, write_dst)
    except tw.ToolError:
        done = tw.Finished(False, False, True)
    else:
        if tiff_meta:
            own.append(tiff_meta)
        markers = tw.subfile_marker_args(tiff_target, facts.subfile_types, timeout)
        # its IPTC times stay as they are (audit round 32)
        done = tw.finish_written_tiff(write_dst, tiff_meta or tiff_target, markers,
                                      src_iptc_times=facts.iptc_times, src=tiff_target,
                                      src_present=facts.present)
        tw.remove_quietly(tiff_meta)
    if not done.metadata:
        drop_staged()
        return ZipStaged(error=f"ERROR (exiftool metadata restore failed - original untouched) | {name}")
    if not done.markers:
        drop_staged()
        return ZipStaged(error=f"ERROR (subfiletype restore failed - original untouched) | {name}")
    if done.lost:
        # the ZIP takes the TIFF's place with no backup: a tag it could not carry keeps the
        # TIFF as it is (audit round 36, decision 46)
        drop_staged()
        codes = " ".join(str(c) for c in done.lost)
        return ZipStaged(error=f"ERROR (private tags {codes} would be lost - original untouched) | {name}")
    # The size and the metadata, read back by an independent reader as in compress (audit round 55,
    # round 53's m1): until then nothing looked at them, and the ZIP takes the TIFF's place.
    diff = tw.tiff_metadata_diff(tiff_target, write_dst)
    if diff:
        drop_staged()
        return ZipStaged(error=f"ERROR (metadata not carried: {diff[0]} - original untouched) "
                               f"| {name}")
    if not tw.pixel_identical(tiff_target, write_dst, timeout, load_factor):
        drop_staged()
        return ZipStaged(error=f"ERROR (ZIP pixel verification failed - original untouched) | {name}")
    return ZipStaged()


def process_pair(run, p, write_dir, final_dir, load_factor):
    """One TIFF: copy the EXIF from its JPEG/RAF and, with --compress-zip, stage a verified
    ZIP copy. `p` is a Pair; returns a PairResult. Runs on a worker thread: it never logs
    or counts.

    An exception nobody expected must not leave this pair's own files behind: the copy in
    --output-dir (the next run would skip it as "exists", without EXIF), the metadata
    containers and the staged ZIP (v3.1; until v3.0.0 they stayed on disk)."""
    own = []
    try:
        return _copy_pair(run, p, write_dir, final_dir, load_factor, own)
    except BaseException:
        for path in own:
            tw.remove_temp_file(tw.any_path(path))      # with its _exiftool_tmp (E-5)
        raise


def _dry_refusal(run, p, final_dir, writes):
    """The ERROR line of a dry run for what the real run would find only when it writes or lands
    (audit round 52, round 51's n5), or None: an output or staging folder that cannot be made;
    with --overwrite, a folder at the destination or a file another program holds open; in place, the
    photo another program has open (`writes`: the EXIF is written; audit round 63)."""
    opt = run.opt
    folders = [opt["output_dir"]]
    if opt["compress_zip"]:
        folders.append(opt["staging_dir"])
    for folder in folders:
        problem = tw.output_folder_problem(folder)
        if problem:
            return f"ERROR ({tw.CANNOT_CREATE_FOLDER}) | {p.tif_name} | {problem}"
    if opt["overwrite"] and final_dir and \
            final_dir.lower() != tw.full_path(os.path.dirname(p.tiff)).rstrip("\\/").lower():
        dest = tw.join_path(final_dir, p.dest_name)
        problem = tw.replace_problem(dest)
        if problem:
            return f"ERROR ({tw.CANNOT_REPLACE}: {problem}) | {p.tif_name} | {dest}"
    if writes and tw.is_held(p.tiff):
        return f"ERROR ({NOT_REPLACED}) | {p.tif_name} | it is open in another program"
    return None


class Written(NamedTuple):
    """What _write_exif did; all empty: `side` is right. `error`: the ERROR line. `gone`: the photo is not there any more
    ("gone") or cannot be read ("unknown"), and `side` was finished: it may be the only copy. `fault`: ({which of "XMP" and
    "IPTC" brought it on}, why) where the failure lies in these blocks (_next_try); None, or an empty set, where it lies
    elsewhere or nobody can say."""
    error: str = ""
    gone: str = ""
    fault: Optional[tuple] = None


#: {a block: (its tag on page 0, how exiftool takes it out)}. The IPTC in the Photoshop block goes with that one.
_OWN_BLOCKS = {"XMP": (700, "-IFD0:ApplicationNotes="), "IPTC": (34377, "-Photoshop:All=")}


def _blocks_named(names):
    """Which of the two blocks the names of tags (or a sentence of exiftool) speak of: {"XMP", "IPTC"} or a part."""
    return frozenset(block for block, words in (("XMP", "XMP"), ("IPTC", "IPTC|Photoshop(?! layers)|APP13"))
                     if any(re.search(words, n) for n in names))


def _next_try(p, exif, fault, without, aside):
    """After a failure that lies in the XMP or the IPTC (`fault`: Written.fault), what the next write goes without: True
    with one more entry in `without` (a block of the source that does not come) or in `aside` (one of the TIFF's own that
    exiftool cannot read: it is taken out for the write and put back as it was, byte for byte), False when nothing is
    left to try. Whatever is wrong with these two never costs the EXIF, and every file is held against the photo by the
    same gate, the last one too. A failure that names neither block is none of theirs (a full disk, an exiftool that was
    ended), and after Ctrl+C nothing is tried again: the captions would stay out, and no line would be read."""
    if fault is None or not fault[0] or tw.tasks_stopping():
        return False
    named, why = fault
    wanted = {k[:4].rstrip("-:") for k in exif.blocks.wanted}
    drop = named & wanted
    if not drop:
        for block in sorted(named - set(aside)):
            tag = None
            try:
                tag = tw.tiffraw.read_structure(p.tiff).pages[0].tags.get(_OWN_BLOCKS[block][0])
            except tw.tiffraw.TiffRawError:
                pass
            if tag and tag.value is not None:
                aside[block] = (tag, why)
                return True
        drop = wanted
    without.update((block, why) for block in drop)
    return bool(drop)


def _write_exif(p, exif, side, seen, icc_tag, own, warns, notes, missing, aside):
    """The one exiftool command that writes the photo with the EXIF (and XMP, IPTC) of the pair to `side`, a file
    that was not there -- never onto the photo: in place exiftool can lose it (on a share, with a viewer holding
    it, only its `_exiftool_tmp` was left) -- and the proof that it did that and nothing else (tw.exif_copy_diff,
    audit round 63). A Written; `side` is the caller's to remove. It gets the photo's date. The
    names of what did not arrive as it is in the source go into `missing`, the rest there is to say into `warns` and
    `notes`. `seen`: the photo before its first read (tw.file_identity); `own`: see process_pair; `aside`: see
    _next_try."""
    name = p.tif_name
    parked: list = []
    try:
        exif_source, tag_source = _tag_sources(p, exif, side, parked)
    except tw.ToolError as e:
        for path in parked:
            tw.remove_quietly(path)
        why = _exiftool_sentence(e.output, [p.jpeg])
        return Written(f"ERROR (metadata container failed - EXIF copy refused) | {name}{f' | {why}' if why else ''}",
                       fault=(_blocks_named([why]), why) if _blocks_named([why]) else None)
    own += parked
    blocks = tw.block_copy_args(exif.blocks, tag_source, ("IFD0", 33723) in exif.before.entries)
    tags = _jpeg_copy_args(p.source, tag_source, icc_tag, p.tiff, exif.plan,
                           blocks + [_OWN_BLOCKS[block][1] for block in aside], exif_source)

    # ONE -q, not two: the second suppresses WARNINGS, and a warning is the only signal
    # exiftool gives when the tagsfromfile source could not be opened -- it still exits 0.
    # exiftool expands a '%' in the name after -o as well; there `%%c` is one.
    try:
        out = tw.exiftool(["-q", "-o", side.replace("%", "%%c")] + tags, merge_stderr=True)
        copied = True
    except tw.ToolError as e:
        out, copied = e.output or "", False
    for path in parked:
        tw.remove_quietly(path)
    # Only "Error opening file" is fatal: the SOURCE was never read. A JPEG that carries
    # nothing writable reports differently and stays non-fatal.
    # The phrase is looked for in what exiftool SAID, without the command's paths: a folder
    # named "Error opening file [x]" made every TIFF an ERROR (audit round 36, F2-2-07).
    paths = [p.jpeg, *parked, side, p.tiff]
    if not copied or re.search("Error opening file", tw.without_paths(out, paths), re.I):
        cannot_open = tw.open_problem(p.tiff)
        why = cannot_open or _exiftool_sentence(out, paths) or "exiftool ended without a word"
        return Written(f"ERROR (exiftool EXIF) | {name} | {why}",
                       fault=None if cannot_open else (_blocks_named([why]), why))
    if tw.presence(tw.any_path(side)) != "file":
        return Written(f"ERROR (exiftool EXIF) | {name} | exiftool reported success and wrote no file")
    try:
        for block, (tag, _why) in aside.items():
            code = _OWN_BLOCKS[block][0]
            if code not in tw.tiffraw.read_structure(tw.any_path(side)).pages[0].tags:
                tw.tiffraw.append_tags(tw.any_path(side), 0, {code: (tag.type, tag.count, tag.value)}, exif.before.byteorder)
    except tw.tiffraw.TiffRawError as e:
        return Written(f"ERROR (the TIFF's own {block} could not be put back - the photo is as it was) | {name} | "
                       f"{tw.one_line(tw.without_paths(e, [side, tw.any_path(side)]))}")
    try:
        os.utime(tw.any_path(side), ns=(os.stat(tw.any_path(side)).st_atime_ns, seen[1]))
    except OSError as e:
        return Written(f"ERROR (the photo's date could not be set - the photo is as it was) | {name} | {tw.one_line(e)}")

    def failed(line, fault):
        """The gate did not let the file pass: what the photo is by now comes first, for what the gate then finds is
        another program's work, not exiftool's."""
        state = tw.source_state(p.tiff, *seen)
        if state == "changed":
            return Written(f"ERROR ({CHANGED_MEANWHILE}) | {name}")
        return Written(line, fault=fault) if state == "same" else Written(gone=state)

    profile = tw.tiffraw.jpeg_blocks(p.jpeg)[2] if icc_tag else b""
    xmp, iptc = (any(k.startswith(b) for k in exif.blocks.wanted) for b in ("XMP", "IPTC"))
    judged = ([700] if xmp else []) + ([33723, 34377] if iptc else []) + ([34675] if profile else [])
    try:
        diff = tw.exif_copy_diff(p.tiff, side, exif.plan, exif.source, exif.before, judged)
        if exif.blocks.wanted:
            diff = _with_blocks(p, exif, side, iptc, diff)
        icc = tw.tiffraw.read_structure(tw.any_path(side)).pages[0].tags.get(34675) if profile else None
    except tw.tiffraw.TiffRawError as e:
        why = tw.open_problem(p.tiff) or tw.one_line(tw.without_paths(e, [side, tw.any_path(side), p.tiff]))
        return failed(f"ERROR (the written file cannot be checked - the photo is as it was) | {name} | {why}",
                      (_blocks_named([why]), why))
    if diff.changed:
        what = ", ".join(diff.changed)
        # only where nothing but the two blocks is concerned
        only = all(_blocks_named([n]) and not n.startswith("page ") for n in diff.changed)
        return failed(f"ERROR (exiftool changed what is the TIFF's own: {what} - the photo is as it was) | {name}",
                      (_blocks_named(diff.changed), f"exiftool would change the TIFF's own {what}") if only else None)
    missing += [tag for tag in diff.missing if tag not in missing]
    if profile and (icc is None or icc.value != profile):
        missing.append("ICC profile")
    if diff.added:
        warns.append(f"added by exiftool: {', '.join(diff.added)}")
    if diff.note_rewritten:
        # every camera but the Fujis: exiftool rebuilds the note, without its preview at most -- a remark; one of the
        # TIFF's own that it rebuilt (it reads the same: the gate) is a WARN
        (warns if exif.plan.brings.get(tw.MAKER_NOTE) is None else notes).append("maker note rewritten by exiftool")
    warns += [f"the TIFF's own {'XMP' if block == 'XMP' else 'Photoshop block'} is not sound, left as it is: {why}"
              for block, (_tag, why) in aside.items()]
    return Written()


def _with_blocks(p, exif, side, iptc, diff):
    """`diff` with what the XMP and the IPTC add to it, read by exiftool: the source's names that came, and every other
    one of the TIFF's as it was (tw.block_copy_diff). TiffRawError when they cannot be read."""
    try:
        after = tw.block_reading(side)
        before = exif.tiff_blocks or tw.NO_BLOCKS
    except (tw.ToolError, ValueError) as e:
        raise tw.tiffraw.TiffRawError(f"its XMP and IPTC cannot be read back ({tw.one_line(e)[:80]})") from e
    missing, changed, added = tw.block_copy_diff(exif.blocks, before, after)
    if iptc:
        a, b = (tw.tiffraw.read_structure(f).pages[0].tags.get(34377) for f in (p.tiff, tw.any_path(side)))
        if not tw.same_photoshop_block(a and a.value, b and b.value):
            changed.append("Photoshop block")
    return diff._replace(missing=diff.missing + missing, changed=diff.changed + changed, added=diff.added + added)


#: The words of every version for a photo that cannot take its EXIF: read-only, held open, ...
NOT_REPLACED = "exiftool EXIF"
CHANGED_MEANWHILE = "the TIFF changed while its EXIF was being written - left as it is"


def _copy_pair(run, p, write_dir, final_dir, load_factor, own):
    """process_pair's work. `own`: the files of this pair that exist only while it works
    (process_pair removes them when this raises)."""
    opt = run.opt
    name = p.tif_name
    tiff = p.tiff
    # the photo before its first read: it is replaced only while it is this file (audit round 63)
    seen = tw.file_identity(tiff)

    if not p.jpeg:
        return PairResult(f"MISS | {name} | no matching JPEG or RAF (base: {p.tif_base})")

    # Only the _\d{3,4}$ strip is heuristic: it can match an unrelated JPEG (foto_2024.tif
    # -> foto.jpg). The Capture One variant suffix (_DSF4817_1 -> _DSF4817) is the normal
    # name of the photo and reports OK. Without case: DSC_0001.tif + dsc_0001.jpg is an
    # EXACT stem match.
    heur = bool(p.used_base and p.used_base.lower() != p.tif_base.lower()
                and p.kind == "heuristic")
    heur_suffix = f" | TIFF base '{p.tif_base}' matched JPEG base '{p.used_base}'" if heur else ""
    raw_suffix = " [EXIF from RAW]" if p.source == "RAF" else ""
    jpeg_name = os.path.basename(p.jpeg)

    if opt["skip_if_tiff_has_exif"]:
        # Camera EXIF only (the Exif IFD): -EXIF:all includes IFD0 -- the size and
        # resolution every TIFF has -- and skipped every TIFF (round 23).
        try:
            out = tw.exiftool(["-q", "-q", "-G1", "-s", "-ExifIFD:all", tiff])
        except tw.ToolError:
            # Fail-closed: an unreadable TIFF must not be overwritten by the copy below
            return PairResult(f"ERROR (exiftool EXIF check) | {name} | cannot inspect TIFF, not overwriting"
                              f"{tw.because(tiff)}")
        if any(ln.strip() for ln in out.split("\n")):
            return PairResult(f"SKIP (already has EXIF) | {name}")

    # Decided by the plan, so a dry run says what the real run would (round 51, n2)
    if p.refused:
        return PairResult(f"ERROR ({p.refused}) | {name} | {tw.join_path(final_dir, p.dest_name)}")

    # An EXIF, GPS or Interop directory exiftool reads as page 0's (on a later page, in a SubIFD):
    # exiftool wrote the camera's tags into it too, in place, OK (audit round 62, B-1). Asked of the
    # source, before the dry-run return and Safe Mode, so a dry run says what the real run does.
    why = tw.folded_directory(tiff)
    if why:
        tail = tw.folded_reason_tail(why, ", which exiftool would write the camera's tags into too")
        return PairResult(f"SKIP (EXIF not copied - {why}{tail}) | {name}")

    # What the copy brings, leaves and says, from the EXIF of both files (audit round 63): before the
    # dry-run return, so that a dry run names the date it would replace.
    exif, failed = _read_exif(p, opt["icc_policy"].lower())
    if failed:
        return PairResult(failed)
    warns, notes, missing = list(exif.plan.warns), list(exif.plan.notes), list(exif.plan.cannot)

    if seen is None:        # not there, or not readable, when this began
        return PairResult(f"ERROR (cannot read the TIFF) | {name}{tw.because(tiff)}")
    # another folder than the photo's, by its text: the photo is only read
    src_dir = tw.full_path(os.path.dirname(tiff)).rstrip("\\/")
    to_folder = bool(final_dir) and final_dir.lower() != src_dir.lower()
    # The rename that replaces the photo would take a read-only one too; nobody asked copy-exif to
    if not exif.idle and not to_folder and tw.is_read_only(tiff):
        return PairResult(f"ERROR (exiftool EXIF) | {name} | it is read-only")

    def said():
        lost = [f"not copied as it is in the {p.source}: {', '.join(missing)}"] if missing else []
        return "".join(f" [{t}]" for t in warns + lost + notes)

    if opt["dry_run"]:
        refusal = _dry_refusal(run, p, final_dir, not exif.idle and not to_folder)
        if refusal:
            return PairResult(refusal)
        if exif.nothing:
            return PairResult(f"WARN ({exif.nothing}) | {name}{said()}")
        zip_info = " + ZIP" if opt["compress_zip"] else ""
        head = f"WARN (dry run: EXIF{zip_info})" if warns or missing else f"DRY (EXIF{zip_info})"
        return PairResult(f"{head} | {name} <= {jpeg_name}{raw_suffix}{said()}")

    timeout = opt["magick_timeout"] if opt["magick_timeout"] > 0 else 30

    if opt["safe_mode"]:
        pc = tw.tiff_page_count(tiff, timeout)
        if not pc.ok:
            return PairResult(tw.page_count_error_line(pc, name, tiff, "output"))
        if pc.count > 1:
            # REDUCEDIMAGE/REDUCED only, like compress_tiff_zip.py: MASK and PAGE are real
            # pages here (scanner RGB+IR files).
            if not tw.tiff_has_only_subfile_pages(tiff, pc.count, tw.THUMBNAIL_PAGE_TYPES, timeout):
                return PairResult(f"MULTI ({pc.count} IFDs -- skipped) | {name}", multi=tiff)

    if exif.nothing and not opt["compress_zip"]:
        return PairResult(f"WARN ({exif.nothing}) | {name}{said()}")

    icc_policy = opt["icc_policy"].lower()
    tiff_has_icc = False
    if icc_policy in ("preserve_tiff", "always"):
        try:
            out = tw.exiftool(["-s", "-s", "-s", "-ICC_Profile:all", tiff], check=False)
            tiff_has_icc = bool(out.strip())
        except tw.ToolError:
            tiff_has_icc = True     # not started: never replace a profile nobody could see
    copy_icc = icc_policy == "always" or (icc_policy == "preserve_tiff" and not tiff_has_icc)
    # A RAF does not describe the colour space of the exported TIFF.
    icc_tag = "-ICC_Profile" if (copy_icc and p.source != "RAF") else ""

    # With --output-dir (another folder than the source's) the photo with its EXIF is written there, under a
    # temp sibling of the destination, renamed onto it only when complete (land_copy): a run killed between
    # the copy and the EXIF write left a TIFF without EXIF under the final name, and every
    # later run skipped it as "exists in OutputDir" (audit round 35, F1-3-05). In place it is a temp sibling
    # of the photo.
    tiff_target = tiff
    tiff_copied = False
    dest_tiff = None
    copy_tmp = None
    # What the worker saw at the destination: only that may be replaced, and only with
    # --overwrite (audit round 43, A-1's copy-exif path; owner's answer Q1(a)). Everything else
    # lands with the rename that never replaces (tw.move_file_to_empty).
    dst_seen = False
    dst_seen_as = None      # what was seen there: (size, write time) (audit round 50, 42's m1)
    if to_folder:
        dest_tiff = tw.join_path(final_dir, p.dest_name)
        # A destination that cannot be read is not "nothing there" (audit round 43, A-2; compress
        # since round 38): os.path.exists said False and the file there was replaced.
        there = tw.presence(dest_tiff)
        if there == "unknown":
            return PairResult(f"ERROR ({tw.UNREADABLE_DESTINATION}) | {name} | {dest_tiff}")
        # "Another folder" is TEXT: --output-dir the TIFF's own folder through a junction, a
        # `subst` letter or a UNC name made the "copy" land over the TIFF itself with --overwrite
        # -- its bytes and date changed, through the "over what was seen" route, no verify (audit
        # round 51, B1, as compress's A-6). Asked of the system wherever something is there, with
        # and without --overwrite: "same" or "cannot tell" refuses, and the TIFF is not touched.
        # (The plan asked too, _refused_destination: this is the worker's own look.)
        if there != "absent":
            why = tw.output_is_source(dest_tiff, tiff)
            if why:
                return PairResult(f"ERROR ({why}) | {name} | {dest_tiff}")
        if there != "absent" and not opt["overwrite"]:
            return PairResult(f"SKIP (exists in OutputDir) | {name}")
        dst_seen = there != "absent"
        if dst_seen:
            dst_seen_as = tw.file_identity(dest_tiff)
        # the folder, made when a file is about to be written into it: one that cannot be made
        # is this file's ERROR (audit round 50, A-3)
        failed = tw.make_output_folder(final_dir)
        if failed:
            return PairResult(f"ERROR ({tw.CANNOT_CREATE_FOLDER}) | {name} | {failed}")
        copy_tmp = tw.new_temp_sibling_path(dest_tiff, run.run_id)
        own.append(copy_tmp)
        tiff_target = copy_tmp
        tiff_copied = True

    def drop_copy():
        if tiff_copied:
            tw.remove_temp_file(tw.any_path(copy_tmp))      # with its _exiftool_tmp (E-5)

    def kept(side, state, checked=True):
        """The ERROR line of a photo that is not there any more, or cannot be read: the finished file may be its
        only copy, so it stays where it is (owner's decision 42), also when the photo went before the check of that file
        was through (`checked`)."""
        run.kept_copies.add(side)
        own[:] = [f for f in own if f != side]
        why = "is gone" if state == "gone" else "cannot be read now"
        return (f"ERROR (the TIFF {why} - the copy with its EXIF was kept{'' if checked else ', not checked'})"
                f" | {name} | {side}")

    def land_copy():
        """The copy in --output-dir, its EXIF written, takes its name: None, or the ERROR
        line (the copy is dropped; what was at the destination is as it was). It replaces only
        what the worker saw there with --overwrite (`dst_seen`); a file saved there since --
        another program, another run into the same folder -- stays, and the line says so
        (audit round 43; until then os.replace took it with an OK). With --overwrite, the file
        seen only while it is that file (audit round 50, round 42's m1)."""
        if not tiff_copied:
            return None
        state = tw.source_state(tiff, *seen) if seen else "unknown"
        if state == "changed":
            drop_copy()
            return f"ERROR ({CHANGED_MEANWHILE}) | {name}"
        if state != "same":
            return kept(copy_tmp, state)
        try:
            if dst_seen:
                if not tw.is_as_seen(dest_tiff, dst_seen_as):
                    drop_copy()
                    return f"ERROR ({tw.DESTINATION_CHANGED}) | {name} | {dest_tiff}"
                tw.move_file_replacing(tw.any_path(copy_tmp), tw.any_path(dest_tiff))
            else:
                tw.move_file_to_empty(tw.any_path(copy_tmp), tw.any_path(dest_tiff))
            return None
        except FileExistsError as e:
            drop_copy()
            if dst_seen:
                return f"ERROR (copy to OutputDir failed) | {name}: {e}"
            return f"ERROR ({tw.DESTINATION_APPEARED}) | {name} | {dest_tiff}"
        except OSError as e:
            drop_copy()
            return f"ERROR (copy to OutputDir failed) | {name}: {e}"

    side = copy_tmp or tw.new_temp_sibling_path(tiff, run.run_id)
    without, aside = {}, {}
    while not exif.idle:
        if not tiff_copied and side not in own:
            own.append(side)
        written = _write_exif(p, exif, side, seen, icc_tag, own, warns, notes, missing, aside)
        failed = written.error
        if written.gone:
            return PairResult(kept(side, written.gone, checked=False))
        if failed and _next_try(p, exif, written.fault, without, aside):
            # not for the XMP or the IPTC: the EXIF comes without them
            tw.remove_quietly(tw.any_path(side))
            exif, failed = _read_exif(p, opt["icc_policy"].lower(), without)
            if failed:
                return PairResult(failed)
            warns[:], notes[:], missing[:] = exif.plan.warns, exif.plan.notes, exif.plan.cannot
            continue
        if not failed and not tiff_copied:
            state, why = tw.land_over_photo(side, tiff, seen, tw.tasks_stopping)
            if state == "changed":
                failed = f"ERROR ({CHANGED_MEANWHILE}) | {name}"
            elif state != "same":
                return PairResult(kept(side, state))
            elif why:
                failed = f"ERROR ({NOT_REPLACED}) | {name} | {why}"
        if failed:
            tw.remove_quietly(tw.any_path(side))
            return PairResult(failed)
        break
    if exif.nothing and not opt["compress_zip"]:        # (the XMP or IPTC that was to come did not)
        return PairResult(f"WARN ({exif.nothing}) | {name}{said()}")
    if exif.idle and tiff_copied:       # the photo as it is, for the ZIP step or because it has it all
        try:
            shutil.copy2(tiff, tw.any_path(copy_tmp))
        except OSError as e:
            tw.remove_quietly(tw.any_path(copy_tmp))
            return PairResult(f"ERROR (copy to OutputDir failed) | {name}: {e}")

    def head(ok, warn):
        """The first words of the line: `ok`, or with something to say the same as a WARN."""
        if heur:
            return "WARN (heuristic JPEG match)"
        if exif.nothing:
            return f"WARN ({exif.nothing}{warn})"
        return f"WARN (EXIF copied{warn})" if warns or missing else ok

    def but_exif_in(error):
        """An ERROR of the ZIP step: the EXIF is in the TIFF itself by then, so the line says what that did."""
        return error if tiff_copied or exif.idle else error + said()

    if not opt["compress_zip"]:
        failed = land_copy()
        if failed:
            return PairResult(failed)
        copy_note = f" -> {final_dir}" if tiff_copied else ""
        return PairResult(f"{head('OK', '')} | {name} <= {jpeg_name}{copy_note}{heur_suffix}{raw_suffix}"
                          f"{said()}")

    # The TIFF as the ZIP step reads it, its EXIF written (with the photo's own write time):
    # the staged ZIP lands over it only while it is still this file (audit round 35, F1-3-06).
    try:
        st = os.stat(tiff_target)
    except OSError as e:
        drop_copy()
        return PairResult(but_exif_in(f"ERROR (cannot read the TIFF) | {name} | {e}"))
    read_length, read_mtime_ns, read_ident = st.st_size, st.st_mtime_ns, tw.file_id(st)

    # One exiftool read: the compression here, the layout and the page markers for the ZIP
    # step (v3.1 phase 4).
    try:
        facts = tw.tiff_facts(tiff_target)
    except tw.ToolError:
        facts = None
    comp = facts.compression if facts else ""
    if not comp:
        why = tw.because(tiff_target)
        drop_copy()
        return PairResult(but_exif_in(f"ERROR (exiftool check) | {name} | cannot detect compression{why}"))
    if tw.is_compressed(comp, opt["skip_lzw_as_compressed"]):
        failed = land_copy()
        if failed:
            return PairResult(failed)
        first = (f"WARN (heuristic JPEG match, already {comp} -- ZIP skipped)" if heur
                 else head(f"OK+SKIP-ZIP ({comp})", f", already {comp} -- ZIP skipped"))
        return PairResult(f"{first} | {name}{heur_suffix}{raw_suffix}{said()}")

    # Run-scoped prefix: the interrupt cleanup only removes this run's staged files
    staging_name = tw.staged_name(run.run_id, p.dest_name)
    write_dst = tw.join_path(write_dir, staging_name)
    final_dst = tw.join_path(final_dir, p.dest_name)

    if not tiff_copied and not tw.same_path(final_dst, tiff):
        # the same three states as the copy above (audit round 43, A-2)
        there = tw.presence(final_dst)
        if there == "unknown":
            return PairResult(f"ERROR ({tw.UNREADABLE_DESTINATION}) | {name} | {final_dst}")
        if there != "absent":
            # the TIFF itself by another name (a hard link): never replaced as "what was seen"
            why = tw.output_is_source(final_dst, tiff)
            if why:
                return PairResult(f"ERROR ({why}) | {name} | {final_dst}")
        if there != "absent" and not opt["overwrite"]:
            return PairResult(f"{head('OK+SKIP-ZIP (exists)', ', ZIP exists')} | {name}{raw_suffix}{said()}"
                              if not heur else f"OK+SKIP-ZIP (exists) | {name}{raw_suffix}{said()}")
        dst_seen = there != "absent"
        if dst_seen:
            dst_seen_as = tw.file_identity(final_dst)

    # A Deflate strip that does not inflate, on any page (page 0 is not Deflate here: such a TIFF is
    # already compressed): the ZIP would hold wrong pixels under a valid checksum, and no copy is kept
    # (audit round 63, R2). As in compress: what tiffraw cannot read is no verdict.
    try:
        tw.tiffraw.check_deflate(tiff_target)
    except tw.tiffraw.TiffDamaged as e:
        drop_copy()
        what = "original untouched" if tiff_copied or exif.idle else "EXIF copied, not compressed"
        return PairResult(but_exif_in(f"ERROR (source damaged: {e} - {what}) | {name}"))
    except (tw.tiffraw.TiffRawError, OSError):
        pass

    # The staged file is registered for the move ONLY after every gate has passed: a staged
    # ZIP whose metadata restore failed was once moved ON TOP of the EXIF-bearing original.
    zipped = _zip_staged(run, name, tiff_target, facts, write_dst, timeout, load_factor, drop_copy, own,
                         decode=not tiff_copied and tw.same_path(final_dst, tiff))
    if zipped.error:
        return PairResult(but_exif_in(zipped.error))
    if zipped.skip:
        failed = land_copy()
        if failed:
            return PairResult(failed)
        first = (f"WARN (heuristic JPEG match, {zipped.skip} -- ZIP skipped)" if heur
                 else head(f"OK+SKIP-ZIP ({zipped.skip})", f", {zipped.skip} -- ZIP skipped"))
        return PairResult(f"{first} | {name}{heur_suffix}{raw_suffix}{said()}")

    drop_copy()
    return PairResult(f"{head('OK+ZIP', ', ZIP ok')} | {name} <= {jpeg_name}{heur_suffix}{raw_suffix}{said()}",
                      staged=staging_name,
                      src_length=read_length, src_mtime_ns=read_mtime_ns, src_ident=read_ident,
                      dst_seen=dst_seen,
                      dst_seen_as=dst_seen_as)


def _add_sources(run, files):
    """The TIFFs among `files` (a folder's listing), remembered as sources of this run. A temp
    sibling or a staged file a killed run left behind is not a photo; a photo with a date in front of its
    name is (tw.is_leftover_name; audit round 61, round 60's check m4)."""
    tiffs = [f for f in files
             if tw.is_tiff_name(f.name) and not tw.is_leftover_name(f.name)]
    for f in tiffs:
        run.sources.setdefault(f.path.lower(), f.path)
    return tiffs


def _refused_destination(run, tif, final_dir, dest_name):
    """None, or why `tif`'s copy may not be written to `final_dir`\\`dest_name` (--output-dir
    another folder than the TIFF's, by its text). Asked by the plan, on the caller's thread,
    in a dry run too:
    - a destination that cannot be read;
    - the TIFF itself by another path (tw.output_is_source, B1), with and without --overwrite;
    - with --overwrite, ANOTHER TIFF of this run (B3: `--input-dir "A;B" --output-dir B` put A's
      photo over B's of the same name, exit 0, and B's pixels were in no file) -- by its text or,
      through a junction, by its disk id; "cannot tell" refuses. Without --overwrite nothing is
      replaced: SKIP (exists in OutputDir)."""
    if not run.opt["output_dir"] or final_dir.lower() == tif.dir.lower():
        return None
    dest = tw.join_path(final_dir, dest_name)
    there = tw.presence(dest)
    if there == "unknown":
        return tw.UNREADABLE_DESTINATION
    if there != "absent":
        why = tw.output_is_source(dest, tif.path)
        if why:
            return why
    if not run.opt["overwrite"]:
        return None
    if dest.lower() in run.sources:
        return tw.REPLACES_ANOTHER_SOURCE
    other = tw.another_source(run.source_ids, run.sources.values(), dest)
    if other == "different":
        return None
    return tw.REPLACES_ANOTHER_SOURCE if other == "same" else MAYBE_REPLACES_ANOTHER


def _dest_name(run, tif, final_dir):
    """The name `tif` gets in its destination folder.

    With --output-dir every session writes into the SAME folder, so two sessions holding
    DSC_0001.tif used to overwrite/skip each other. Later claimants get _v2, _v3, ..."""
    dest_name = tif.name
    if run.opt["output_dir"] and final_dir.lower() != tif.dir.lower():
        d_key = tw.join_path(final_dir, dest_name).lower()
        if d_key in run.claimed_dest and run.claimed_dest[d_key].lower() != tif.path.lower():
            dest_name, cand_path = tw.numbered_name(
                final_dir, tif.stem, tif.ext,
                lambda name, path: path.lower() in run.claimed_dest or os.path.exists(path))
            d_key = cand_path.lower()
            run.log(f"  RENAME (name already taken in OutputDir) | {tif.name} -> {dest_name}", "WARN")
        run.claimed_dest[d_key] = tif.path
    return dest_name


def _move_staged(run, group_files, staging_map, dest_names, write_dir, final_dir, counted=None,
                 read_state=None, seen_dst=None):
    """Move the staged ZIPs of a group to their final destination. Only what this run
    registered: an unprefixed file of the same name in the staging folder belongs to
    somebody else. `counted`: {TIFF path, lower case: the result line counted for it}; a
    staged ZIP that does not land takes its OK/WARN back (audit round 34). `read_state`:
    {TIFF path, lower case: (size, write time, file id) of the TIFF as the ZIP step read it}
    (PairResult): in place the ZIP lands only while the TIFF is still that file, and the
    landed ZIP gets that write time (audit round 35). `seen_dst`: {TIFF path, lower case:
    (True when its worker saw a file at the destination in another folder, that file's (size,
    write time))} (PairResult.dst_seen, dst_seen_as): with --overwrite only that file may be
    replaced (audit rounds 43, 50)."""
    counted = counted or {}
    read_state = read_state or {}
    seen_dst = seen_dst or {}
    opt = run.opt
    if not (opt["compress_zip"] and not opt["dry_run"]):
        return
    moved = 0
    for tif in group_files:
        staged = staging_map.get(tif.path.lower())
        if not staged:
            continue
        stage_path = tw.join_path(write_dir, staged)
        dest_path = tw.join_path(final_dir, dest_names.get(tif.path.lower(), tif.name))
        if tw.same_path(stage_path, dest_path):
            continue
        line = counted.get(tif.path.lower())
        if not os.path.exists(stage_path):
            # never an OK (audit round 35, as compress's F1-1-06)
            if line is not None:
                run.uncount(line)
            run.error(f"ERROR (not landed) | {tif.name} | the compressed file is gone before it "
                      f"could land: {staged}")
            continue
        length, mtime_ns, ident = (*read_state.get(tif.path.lower(), (None, None)), None)[:3]
        in_place = tw.same_path(dest_path, tif.path)
        # The TIFF must still be the file the ZIP was made from (audit round 35, F1-3-06): a
        # TIFF saved again meanwhile is kept and the staged ZIP of the old one goes; the ZIP of
        # a TIFF that vanished stays where it is (owner's decision 42). Asked by the landing
        # itself, right before each rename onto the TIFF (also after the copy from a staging
        # folder on another drive, which takes seconds: the review of that round).
        # Replaced: the TIFF itself (in place), or what the worker SAW at the destination with
        # --overwrite (audit round 43, owner's answer Q1(a)) -- while it is still that file (audit
        # round 50, round 42's m1: size and write time, asked right before each rename). A file
        # saved there since -- another program, another run into the same --output-dir -- is
        # never replaced.
        was_seen, seen_as = seen_dst.get(tif.path.lower(), (False, None))
        over_seen = not in_place and bool(was_seen) and bool(opt["overwrite"])
        seen = {}
        recheck = None
        if in_place:
            def recheck(path=tif.path, length=length, mtime_ns=mtime_ns, ident=ident, seen=seen):
                seen["state"] = tw.source_state(path, length, mtime_ns, ident)
                return None if seen["state"] == "same" else "the TIFF is not the file that was read"
        elif over_seen:
            def recheck(dest_path=dest_path, seen_as=seen_as):
                return None if tw.is_as_seen(dest_path, seen_as) else tw.DESTINATION_CHANGED
        # A read-only TIFF keeps the attribute (owner's decision 6): swap, date, attribute.
        was_read_only = in_place and tw.is_read_only(tif.path)
        # Never a copy straight onto the photo's name (a --staging-dir on another drive):
        # copied next to it, its bytes compared when it replaces the TIFF (owner's decision 9),
        # then swapped with one rename.
        may_replace = in_place or over_seen
        failure = tw.land_staged_file(stage_path, dest_path, run.run_id, replace=may_replace,
                                      verify=True if in_place else None, recheck=recheck)
        state = seen.get("state", "same")
        if failure is not None and state != "same":
            if line is not None:
                run.uncount(line)
            if state == "changed":
                tw.remove_quietly(stage_path)
                run.error(f"ERROR (the TIFF changed while it was being compressed - left as "
                          f"it is) | {tif.name}")
            else:
                run.kept_copies.add(stage_path)
                why = "is gone" if state == "gone" else "cannot be read now"
                run.error(f"ERROR (the TIFF {why} - the compressed copy was kept) | "
                          f"{tif.name} | {stage_path}")
            continue
        if failure is None:
            # The EXIF-only path keeps the source date (_write_exif); the ZIP path does the
            # same: the write time of the TIFF the ZIP was made from, never of whatever file
            # is at the TIFF's name now (audit round 35).
            if mtime_ns is not None:
                try:
                    os.utime(dest_path, ns=(os.stat(dest_path).st_atime_ns, mtime_ns))
                except OSError:
                    pass
            if was_read_only:
                tw.set_read_only(dest_path)
            elif was_read_only is None:
                # it could not be read: the swap went on (owner's decision, audit round 38)
                run.log(f"  {tw.READ_ONLY_UNCHECKED} | {tif.name} - the TIFF's read-only "
                        f"attribute could not be read before the swap: the new file is not "
                        f"read-only", "WARN")
            moved += 1
        else:
            if line is not None:
                run.uncount(line)
            # In place the EXIF went into the TIFF itself, which stays as it is; with
            # --output-dir the copy there was dropped once the ZIP was made from it.
            if tw.same_path(dest_path, tif.path):
                what = "EXIF copied, the TIFF stays uncompressed"
            else:
                what = f"nothing written to {final_dir}, the source is as it was"
            if failure in (("error", tw.DESTINATION_APPEARED), ("error", tw.DESTINATION_CHANGED)):
                # audit round 43 (A-1): another program or run saved a file there meanwhile;
                # round 50 (round 42's m1): not the file the worker saw there
                run.error(f"ERROR ({failure[1]}) | {tif.name} | {dest_path}")
            else:
                detail = f": {failure[1]}" if failure[0] == "error" else ""
                run.error(f"ERROR (move failed) | {tif.name}{detail} | {what}")
            # The staged ZIP goes, while its TIFF is there (fail closed: otherwise it may be
            # the only copy).
            if os.path.exists(stage_path):
                if os.path.isfile(tif.path):
                    tw.remove_quietly(stage_path)
                else:
                    run.kept_copies.add(stage_path)
                    run.log(f"  the TIFF is missing: its ZIP copy stays in {stage_path}", "WARN")
    if moved > 0:
        run.log(f"  -> Moved {moved} file(s) -> {final_dir}")


def process_folder(run, root):
    """Every TIFF directly in `root` (the session folder)."""
    opt = run.opt
    log = run.log
    unreadable = []
    all_files = tw.list_files(root, False, unreadable)
    # The JPEG index is always built recursively so JPEG/JPG subfolders are found
    jpg_files = [f for f in tw.list_files(root, True, unreadable)
                 if f.ext.lower() in (".jpg", ".jpeg")]
    tiffs = _add_sources(run, all_files)
    # The TIFFs of `root` itself are all it takes: a folder of an odd name below it keeps none out (63b)
    tw.report_unread_folders(log, run.error, [d for d in unreadable if not isinstance(d, tw.OddFolder)], [root])

    if not tiffs:
        log(f"No TIFFs found in: {root}", "WARN")
        return

    run.total += len(tiffs)
    log(f"TIFFs: {len(tiffs)} | JPEGs: {len(jpg_files)}")

    jpg_index = {}
    for j in jpg_files:
        key = j.dir.lower() + "|" + j.stem.lower()
        if key not in jpg_index or j.ext.lower() == ".jpg":
            jpg_index[key] = j.path

    groups = {}
    for f in tiffs:
        groups.setdefault(f.dir.lower(), []).append(f)

    for key in sorted(groups):
        group_files = groups[key]
        group_dir = group_files[0].dir
        if len(groups) > 1 or len(group_files) > 1 or opt["auto_find"]:
            log("")
            log(f"-- Group: {group_dir} ({len(group_files)} file(s))")

        final_dir = opt["output_dir"] or group_dir
        write_dir = opt["staging_dir"] if (opt["staging_dir"] and not opt["dry_run"]) else final_dir

        # With no --staging-dir the staged ZIP is written INTO the source folder: register
        # whatever folder this run stages into, so an interrupt can clean it.
        if not opt["dry_run"]:
            if write_dir not in run.cleanup_dirs:
                run.cleanup_dirs.append(write_dir)
            # A folder that cannot be made is the ERROR of each file of the group, never the
            # run's FATAL: the other groups go on (audit round 50, A-3).
            failed = None
            if opt["compress_zip"] and opt["staging_dir"]:
                failed = tw.make_output_folder(opt["staging_dir"])
            if not failed and opt["compress_zip"] and opt["output_dir"]:
                failed = tw.make_output_folder(opt["output_dir"])
            if failed:
                for f in group_files:
                    run.count(f"ERROR ({tw.CANNOT_CREATE_FOLDER}) | {f.name} | {failed}")
                continue

        dest_names = {}
        pairs = []
        for tif in group_files:
            match = find_jpeg_pair(run, tif, jpg_index)
            # A refused TIFF claims no name: another one of that name is judged for itself, never
            # renamed to a _v2 next to the photo.
            dest_name = tif.name
            refused = _refused_destination(run, tif, final_dir, dest_name)
            if not refused:
                dest_name = _dest_name(run, tif, final_dir)
                if dest_name != tif.name:
                    refused = _refused_destination(run, tif, final_dir, dest_name)
            dest_names[tif.path.lower()] = dest_name
            pairs.append(Pair(
                tiff=tif.path, tif_name=tif.name, tif_base=tif.stem, dest_name=dest_name,
                jpeg=match.path if match else None,
                used_base=match.used_base if match else None,
                kind=match.kind if match else None,
                source=match.source if match else None, refused=refused))

        # What a killed run left next to the files this group writes: the TIFF itself (the
        # EXIF copy, exiftool's _exiftool_tmp) and its ZIP's destination (audit round 34).
        swept = tw.sweep_leftovers(
            [(p.tiff, p.tiff) for p in pairs]
            + [(tw.join_path(final_dir, p.dest_name), p.tiff) for p in pairs],
            run.run_id, opt["dry_run"])
        tw.report_swept(log, swept, opt["dry_run"])
        for photo, aside in swept.set_aside:
            run.swept.set_aside.append((photo, aside))

        # The cap is about how many ImageMagick processes run at once; --dry-run starts none.
        workers = opt["workers"]
        if not opt["dry_run"]:
            workers = tw.memory_capped_workers(workers, [p.tiff for p in pairs],
                                               tw.COMPARE_BYTES_PER_PIXEL,
                                               opt["worker_memory_fraction"], log, quiet=True)
        load = float(max(1, min(workers, len(pairs))))   # workers running at once share the disk

        staging_map = {}
        counted = {}
        read_state = {}
        seen_dst = {}
        for p, result in tw.run_tasks(pairs,
                                      # this group's folders and load, bound now
                                      lambda q, wd=write_dir, fd=final_dir, lf=load:
                                      process_pair(run, q, wd, fd, lf),
                                      workers):
            if isinstance(result, Exception):
                result = PairResult(f"ERROR | {p.tif_name} | {type(result).__name__}: {result}")
            if result.multi:
                run.multi_paths.append(result.multi)
            if result.staged:
                staging_map[p.tiff.lower()] = result.staged
                counted[p.tiff.lower()] = result.line
                read_state[p.tiff.lower()] = (result.src_length, result.src_mtime_ns, result.src_ident)
                seen_dst[p.tiff.lower()] = (result.dst_seen, result.dst_seen_as)
            line = result.line
            if tw.result_kind(line) is tw.Kind.ERROR:
                line += tw.set_aside_note(run.swept, p.tiff)
            run.count(line)

        _move_staged(run, group_files, staging_map, dest_names, write_dir, final_dir, counted,
                     read_state, seen_dst)


def _input_dirs(opt, log):
    """(the folders to process, the entries that do not exist), or None after logging why
    the list file cannot be used (--input-dir together with --input-dir-file is refused
    before, by run_main). Without --input-dir and --input-dir-file: the current folder.

    A bad path used to fall through to "No TIFFs found" and exit 0, and convert_tiff.py
    gates Step 2 of the combined workflow on this exit code."""
    entries = []
    if opt["input_dir_file"]:
        try:
            entries = tw.read_input_dir_file(opt["input_dir_file"])
        except tw.UsageError as e:
            log(f"ERROR: {e}", "ERROR")
            return None
    elif opt["input_dir"]:
        entries = opt["input_dir"].split(";")

    if not entries:
        return [os.getcwd()], []
    return tw.resolve_input_dirs(entries)


def _autofind_folders(root, pattern, exclude_names=(), unreadable=None):
    """(the folders below `root` whose name contains `pattern`, how many more of them
    --exclude-folders left out). `unreadable`: see tw.list_dirs. The pattern is text, not a wildcard: a '[' in a folder name
    is itself. The tool-output folders and the --exclude-folders names are matched as
    segments BELOW the root (a session inside an excluded folder, or named like one)."""
    hits = [d for d in tw.list_dirs(root, True, unreadable)
            if pattern.lower() in os.path.basename(d).lower()
            and not tw.path_excluded(d, root, AUTOFIND_SKIP)]
    kept = [d for d in hits if not tw.path_excluded(d, root, exclude_names)]
    return kept, len(hits) - len(kept)


def _log_summary(run):
    log = run.log
    log("")
    log("-" * 50)
    zip_note = f" (ZIP step skipped on {run.zip_skip})" if run.zip_skip > 0 else ""
    log(f"Done: {run.ok} OK{zip_note} | {run.skip} skipped | {run.miss} no JPEG pair | "
        f"{run.multi} multi-page | {run.warn} warnings | {run.err} errors | "
        f"{run.counter}/{run.total} processed")
    if run.multi > 0:
        log("")
        log("-- Multi-page TIFFs found (not touched):")
        for mp in sorted(run.multi_paths, key=str.lower):
            log(f"   {mp}", "WARN")
    log(f"Log: {log.path}")


def run_main(argv, state):
    if tw.asks_for_help(argv):
        tw.say(tw.help_text(PARAMS, "convert_tiff.py copy-exif", __doc__))
        return 0
    try:
        opt, bound = tw.parse_args(argv, PARAMS)
    except tw.UsageError as e:
        tw.say(f"ERROR: {e}")
        return tw.EXIT_USAGE

    overlay = tw.apply_settings_overlay(SCRIPT_NAME, OVERLAY_SPECS, opt, bound,
                                        tw.INSTALL_DIR, PARAMS)
    if overlay["info"]:
        tw.say(overlay["info"])
    for w in overlay["warnings"]:
        tw.say(f"WARNING: settings overlay: {w}")

    if opt["input_dir_file"] and opt["input_dir"]:
        tw.say("ERROR: pass --input-dir or --input-dir-file, not both")
        return tw.EXIT_USAGE

    # ';'-separated folder NAMES (not paths). This backend lists the TIFFs of a folder
    # without descending, so inside a folder there is nothing to exclude: the names apply
    # to the folders --auto-find finds (v3.1; until v3.0.0 the flag did nothing here).
    try:
        exclude_names = tw.parse_exclude_folders(opt["exclude_folders"])
    except tw.UsageError as e:
        tw.say(f"ERROR: {e}")
        return tw.EXIT_USAGE

    if tw.output_dir_error(opt["output_dir"]):
        tw.say(f"ERROR: {tw.output_dir_error(opt['output_dir'])}")
        return 1

    need = ["exiftool"] + (["magick"] if (opt["safe_mode"] or opt["compress_zip"]) else [])
    missing = tw.missing_tools(need)
    if missing:
        tw.say(f"ERROR: Required tools not found in PATH: {', '.join(missing)}")
        tw.say("Please install the missing tools and try again.")
        return 1
    # Only the ZIP step writes through exiftool_commands; the EXIF copy alone works with an
    # older exiftool as before.
    problem = tw.exiftool_status_problem() if opt["compress_zip"] else None
    if problem:
        tw.say(f"ERROR: {problem}")
        return 1

    log = tw.RunLog(LOG_NAME)
    run = Run(opt, log)
    run.exclude_names = exclude_names
    state["run"] = run
    if opt["staging_dir"].strip():
        run.cleanup_dirs.append(opt["staging_dir"])

    if opt["output_dir"].strip():
        opt["output_dir"] = tw.full_path(opt["output_dir"].rstrip("\\/"))
    else:
        opt["output_dir"] = ""

    # Before the banner: an unusable --input-dir-file is the first line of the log.
    resolved = _input_dirs(opt, log)
    if resolved is None:
        return 1
    input_dirs, missing_roots = resolved

    log(f"tiff-workflow {tw.TOOLKIT_VERSION} | copy_exif_to_tiff.py | {tw.python_label()}")
    if overlay["info"]:
        log(overlay["info"])
    for w in overlay["warnings"]:
        log(f"settings overlay: {w}", "WARN")
    log(f"Log: {log.path}")

    for m in missing_roots:
        log(f"ERROR: {tw.input_dir_problem(m)}", "ERROR")
    run.err += len(missing_roots)

    if not input_dirs:
        log("No valid input directories specified.", "ERROR")
        log(f"Log: {log.path}")
        return 1

    log(f"Workers: {opt['workers']} | CompressZip: {opt['compress_zip']} | "
        f"SkipIfTiffHasExif: {opt['skip_if_tiff_has_exif']} | "
        f"OutputDir: {opt['output_dir'] or '(overwrite in place)'} | "
        f"Staging: {opt['staging_dir'] or 'disabled'} | DryRun: {opt['dry_run']}")

    tw.report_temp_sweep(log, opt["dry_run"], input_dirs)
    if opt["staging_dir"] and opt["compress_zip"]:
        tw.report_staged_leftovers(log, opt["staging_dir"], run.run_id)

    pattern = opt["folder_pattern"]
    unread = {root: [] for root in input_dirs}
    found = {root: _autofind_folders(root, pattern, run.exclude_names, unread[root]) if opt["auto_find"]
             else ([root], 0) for root in input_dirs}
    if opt["output_dir"] and opt["overwrite"]:
        # every TIFF of the run, known before the first copy lands (B3): the folder that holds
        # the photo in the way can come later in the list
        for folders, _left_out in found.values():
            for d in folders:
                _add_sources(run, tw.list_files(d, False))

    for root in input_dirs:
        if opt["auto_find"]:
            log(f"AutoFind mode | Pattern: '{pattern}' | Root: {root}")
            matching, left_out = found[root]
            tw.report_unread_folders(
                log, run.error, unread[root], [root],
                lambda d, top=root: pattern.lower() not in os.path.basename(d).lower()
                or tw.path_excluded(d, top, [*AUTOFIND_SKIP, *run.exclude_names]))
            if left_out:
                log(f"Excluded {left_out} folder(s) under: {'; '.join(run.exclude_names)}")
            if not matching:
                log(f"No folders matching '{pattern}' found in: {root}", "WARN")
            else:
                log(f"Folders found: {len(matching)}")
                for d in matching:
                    log(f"  {d}")
                log("")
                for d in matching:
                    log(f"==== Processing: {d}")
                    process_folder(run, d)
                    log("")
        else:
            log(f"Root: {root}")
            process_folder(run, root)

    _log_summary(run)

    if run.err > 0 or (opt["fail_on_warn"] and (run.warn + run.miss) > 0):
        return 1
    return 0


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
                # a staged ZIP kept because its TIFF vanished stays (owner's decision 42)
                tw.cleanup_run_files(run.cleanup_dirs, run.run_id, keep=run.kept_copies)
            except BaseException:
                # a second Ctrl+C here: no traceback (audit round 35, F2-2-05)
                pass
        else:
            tw.say(text)
        return 130 if interrupted else 1


if __name__ == "__main__":
    sys.exit(main())
