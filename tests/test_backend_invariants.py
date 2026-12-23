"""Invariants of the Python backends, without ImageMagick or exiftool.

Until v2.9.1 the backends were PowerShell and many of their rules could only be pinned by
matching the SHAPE of the source ("this line appears three times, once per worker path").
The Python backends are importable, so the same rules are pinned here by RUNNING the code
with the tool calls replaced: which gate runs before which irreversible step, what a failed
gate leaves on disk, what is sent to exiftool and magick. Each test names the audit round
its rule comes from (docs/bugs_fixed.md).

The end-to-end tests with the real tools are in the other files; these are the ones that
fail in a second when a gate is removed or reordered.
"""

import ast
import errno
import json
import os
import stat
import struct
import subprocess
import sys
import zlib
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from tiff_workflow import compress_tiff_zip as cz  # noqa: E402
from tiff_workflow import copy_exif_to_tiff as cx  # noqa: E402
from tiff_workflow import generate_thumbnails as gt  # noqa: E402
from tiff_workflow import common as tw  # noqa: E402

REPO = Path(__file__).resolve().parent.parent
BACKEND_FILES = ["compress_tiff_zip.py", "copy_exif_to_tiff.py", "generate_thumbnails.py"]
ALL_FILES = BACKEND_FILES + ["common.py"]
RGB = ["rgb/3/8,8,8/1/"]
#: The real gate, before any FakeTools replaces it (audit round 37's tests run it on the bytes).
REAL_ZIP_INTEGRITY = tw.zip_integrity


# ---------------------------------------------------------------------------
# A stand-in for the tools
# ---------------------------------------------------------------------------

def fake_exiftool(answer):
    """An exiftool double with the real one's contract: `answer(args)` gives (exit code,
    text); a non-zero exit raises ToolError unless the caller passed check=False."""
    def exiftool(args, merge_stderr=False, check=True):
        rc, text = answer(list(args))
        if rc != 0 and check:
            raise tw.ToolError(f"exiftool exit {rc}", text, rc)
        return text
    return exiftool


def tool_fails(*args, **kwargs):
    """A tool call that fails: what the five tool helpers raise instead of answering."""
    raise tw.ToolError("fake tool failure", "boom", 1)


def write_side_file(args):
    """What exiftool does with `-o <side>`: the last argument, the photo, as a new file (round 63b: the EXIF is
    written beside the photo). Here with the photo's own bytes."""
    args = [str(a) for a in args]
    if "-o" in args:
        with open(args[-1], "rb") as src, open(args[args.index("-o") + 1].replace("%%c", "%"), "xb") as dst:
            dst.write(src.read())


class FakeTools:
    """Replaces every tool call of tiff_workflow.common and records the order of the steps.
    Defaults describe a healthy single-page uncompressed RGB TIFF; a test overrides what it
    wants to fail."""

    def __init__(self, monkeypatch):
        self.events = []
        self.magick_calls = []
        self.exif_calls = []
        self.comp = "Uncompressed"
        self.pages = 1
        self.only_subfile = True
        self.layout = list(RGB)       # None = unreadable (ToolError)
        self.iptc = ()                # the IPTC times tiff_facts reads of the source
        self.finish_iptc = None       # what finish_written_tiff was given of them
        self.layout_kept = True
        self.alpha_ok = True
        self.meta = "auto"            # "auto" = what backup_tiff_metadata would decide;
                                      # "fail" = no container (ToolError); else the answer
        self.magick_rc = 0
        self.magick_writes = True
        self.magick_data = b"COMPRESSED"     # what a successful magick write puts in the file
        # --recompress-zip: what the predictor read answers (None = exiftool fails)
        self.facts = tw.RecompressFacts("-", "16 16 16", "2")
        # the predictor probe: (bytes with, bytes without) of the sample, None = no answer
        self.probe = None
        self.probe_calls = []
        # one entry per magick call, in order, for a test that needs the calls to differ:
        # "ok", "fail" (exit 1, nothing written), "nofile" (exit 0, nothing written), "half"
        # (exit 1 after writing part of the output: a full disk) or an exception to raise.
        # When it runs out, magick_rc / magick_writes answer.
        self.magick_plan = []
        self.exif_result = (0, "")
        self.subfile_restore = True
        self.history = True
        self.integrity = True
        self.pixels = True
        self.thumb_match = True
        self.thumb_safe = tw.ThumbSafe(True, 1, "")
        self.allowed_seen = []
        m = monkeypatch
        m.setattr(tw, "ifd0_compression", lambda p: self.comp)
        m.setattr(tw, "tiff_page_count", lambda p, t=30: tw.PageCount(True, self.pages, ""))
        m.setattr(tw, "tiff_has_only_subfile_pages", self._only_subfile)
        m.setattr(tw, "tiff_has_thumbnail_page", lambda p, t=30: False)
        # No backend calls tiff_sample_layout directly today (tiff_facts and
        # tiff_sample_layout_kept, both replaced, answer from self.layout): kept so that a
        # backend that calls it again still runs no real tool here (review 3-4, a mute double).
        m.setattr(tw, "tiff_sample_layout", self._layout)
        m.setattr(tw, "tiff_facts", self._facts)
        m.setattr(tw, "tiff_sample_layout_kept", self._layout_kept)
        m.setattr(tw, "associated_alpha_rewritable", lambda p, pages, t=30: self.alpha_ok)
        m.setattr(tw, "backup_tiff_metadata", self._backup)
        m.setattr(tw, "magick_run", self._magick_run)
        m.setattr(tw, "exiftool", fake_exiftool(self._exiftool))
        m.setattr(tw, "subfile_marker_args", lambda src, types, t=30: ["-IFD0:SubfileType#=0"])
        m.setattr(tw, "finish_written_tiff", self._finish)
        # the metadata gate (audit round 36): [] = the written file carries everything
        self.metadata_diff = []
        self.lost = ()                # the tag codes finish_written_tiff could not carry
        m.setattr(tw, "tiff_metadata_diff", self._metadata_diff)
        # the tags tiffraw cannot parse (audit round 60): "" = it parses them all
        self.tags_unreadable = ""
        m.setattr(tw, "tags_unreadable", lambda p: self.tags_unreadable)
        # the EXIF of the photo and of its JPEG or RAF (audit round 63; the "photos" here are a few
        # bytes): one camera tag in the source, and in the TIFF once an exiftool copy ran
        self.source_exif = {("ExifIFD", 34855): tw.tiffraw.ExifEntry(3, 1, b"\x64\x00")}
        self.photo_exif = {}
        m.setattr(tw.tiffraw, "exif_directories", self._directories)
        # no XMP, IPTC or profile in the JPEG, and what copy-exif's gate finds in the file exiftool wrote
        # beside the photo (audit round 63b): nothing
        m.setattr(tw.tiffraw, "jpeg_blocks", lambda p: (False, b"", b""))
        self.exif_diff = tw.CopyDiff([], [], [], False)
        self.exif_writes = True         # False: exit 0 and no file
        m.setattr(tw, "exif_copy_diff", self._exif_diff)
        m.setattr(tw, "zip_integrity", self._integrity)
        m.setattr(tw, "pixel_identical", self._pixels)
        m.setattr(tw, "thumb_output_matches_source", self._thumb_match)
        # the thumbnail page check (audit round 37): what it answers; None = the real one
        # reads the written file (a test that puts a real TIFF in magick_data)
        self.thumb_page_problem = ""
        self._real_thumb_page = tw.thumbnail_page_problem
        m.setattr(tw, "thumbnail_page_problem", self._thumb_page)
        m.setattr(tw, "thumbnail_safe_source", lambda p, t=30: self.thumb_safe)
        m.setattr(tw, "recompress_facts", self._recompress_facts)
        m.setattr(tw, "predictor_probe", self._probe)
        real_replace = tw.move_file_replacing

        def replacing(src, dst):
            self.events.append("replace")
            return real_replace(src, dst)
        m.setattr(tw, "move_file_replacing", replacing)

    def _directories(self, path):
        entries = self.source_exif
        if tw.is_tiff_name(str(path)):
            entries = dict(self.photo_exif)
            if any("-EXIF:All#" in c for c in self.exif_calls):
                entries.update(self.source_exif)
        return tw.tiffraw.ExifDirectories("<", entries, frozenset())

    def _only_subfile(self, path, count, allowed=("REDUCEDIMAGE", "REDUCED", "MASK", "PAGE"), timeout=30):
        self.allowed_seen.append(tuple(allowed))
        return self.only_subfile

    def _facts(self, path):
        self.events.append("facts")
        return tw.TiffFacts(self.comp, None if self.layout is None else list(self.layout), {},
                            iptc_times=self.iptc)

    def _layout(self, path):
        if self.layout is None:
            tool_fails()
        return self.layout

    def _layout_kept(self, pages, dst, main_page_only=False):
        self.events.append("layout")
        return self.layout_kept

    def _backup(self, src, write_dst):
        if self.meta == "fail":
            tool_fails()
        if self.meta == "auto":
            needed = tw.same_path(write_dst, src) or "%" in str(src)
            return str(src) + ".meta" if needed else None
        return self.meta

    def _magick_run(self, args):
        self.events.append("magick")
        self.magick_calls.append([str(a) for a in args])
        if self.magick_plan:
            step = self.magick_plan.pop(0)
            if isinstance(step, BaseException):
                raise step
            if step == "half":
                self._magick_write(args, 0, True, b"HALF")
                rc, writes = 1, False
            else:
                rc, writes = {"ok": (0, True), "fail": (1, False), "nofile": (0, False)}[step]
        else:
            rc, writes = self.magick_rc, self.magick_writes
        return self._magick_write(args, rc, writes)

    def _recompress_facts(self, path):
        self.events.append("predictor")
        if self.facts is None:
            tool_fails()
        return self.facts

    def _probe(self, src, width, height, timeout=30, load_factor=1.0, write_args=()):
        self.events.append("probe")
        self.probe_calls.append(str(src))
        self.probe_write_args = list(write_args)
        return self.probe

    def _magick_write(self, args, rc, writes, data=None):
        data = self.magick_data if data is None else data
        if rc == 0 and writes:
            out = str(args[-1]).replace("%%", "%")
            if ":" in out[:8] and not out[1:3] == ":\\":
                out = out.split(":", 1)[1]
            with open(out, "wb") as fh:
                fh.write(data)
        if rc:
            raise tw.ToolError(f"magick exit {rc}", "magick: boom", rc)
        return ""

    def _exiftool(self, args):
        self.events.append("exif")
        args = [str(a) for a in args]
        self.exif_calls.append(args)
        if self.exif_result[0] == 0 and self.exif_writes:
            write_side_file(args)
        return self.exif_result

    def _exif_diff(self, tiff, side, plan, source, before, blocks=()):
        self.events.append("exifdiff")
        return self.exif_diff

    def _metadata_diff(self, src, dst, lost_ok=(), thumb_page=False):
        self.events.append("metadiff")
        self.diff_lost_ok = tuple(lost_ok)
        return list(self.metadata_diff)

    def _finish(self, dst, tag_source, markers, history=None, src_iptc_times=(), src=None,
                src_present=None, thumb_page=False):
        """finish_written_tiff: the metadata restore goes through the exiftool double (a test
        that sabotages that call still reaches it); the markers and the history entry answer
        from the knobs. The events keep the order of the real commands."""
        self.finish_iptc = src_iptc_times
        try:
            out = tw.exiftool(tw._restore_metadata_args(tag_source, dst), merge_stderr=True)
            metadata = tw._metadata_restored(tw.ExifResult(0, out))
        except tw.ToolError:
            metadata = False
        marks = markers is not None
        if markers != []:
            self.events.append("subfile")
            marks = marks and self.subfile_restore
        done_history = True
        if history is not None:
            done_history = self._history(dst, tw.history_agent(), history)
        return tw.Finished(metadata, marks, done_history, tuple(self.lost))

    def _history(self, path, agent, params):
        self.events.append("history")
        self.history_params = params
        return self.history

    def _integrity(self, path, timeout=30, load_factor=1.0):
        self.events.append("integrity")
        return self.integrity

    def _pixels(self, src, dst, timeout=30, load_factor=1.0):
        self.events.append("pixels")
        return self.pixels

    def _thumb_match(self, src, dst, expected, timeout=30):
        self.events.append("thumb_match")
        self.thumb_expected = expected
        return self.thumb_match

    def _thumb_page(self, path, thumb_size, marked=True):
        self.events.append("thumb_page")
        self.thumb_page_args = (thumb_size, marked)
        if self.thumb_page_problem is None:
            return self._real_thumb_page(path, thumb_size, marked)
        return self.thumb_page_problem


class NoLog:
    path = ""

    def __init__(self):
        self.lines = []

    def __call__(self, msg="", level="INFO"):
        self.lines.append((level, msg))


#: The mode of a job whose final_dst is its own source: mode 2 with the output on the
#: input root writes a file of that folder in place (a temp sibling, the gates, then the
#: rename).
IN_PLACE = ("--mode", "2")


def compress_run(*argv):
    opt, bound = tw.parse_args(list(argv), cz.PARAMS)
    assert "mode" in bound, "a compress run has a mode: run_main refuses one without"
    return cz.Run(opt, NoLog(), [])


def job(run, src, write_dst=None, final_dst=None, **extra):
    t = cz.Job(src=str(src), write_dst=str(write_dst or src), final_dst=str(final_dst or src),
               name=Path(src).name, **extra)
    return cz.process_job(run, t, 1.0)


@pytest.fixture
def tools(monkeypatch):
    return FakeTools(monkeypatch)


@pytest.fixture
def photo(tmp_path):
    p = tmp_path / "伊豆沼 [FINAL] x" / "photo 50%off.tif"
    p.parent.mkdir()
    p.write_bytes(b"ORIGINAL")
    return p


def leftovers(folder):
    return sorted(n for n in os.listdir(folder) if tw.LEFTOVER_NAME_RE.search(n))


def other_volume(monkeypatch):
    """Every rename between two FOLDERS fails the way a rename across two volumes does
    (EXDEV): what move_file_into_place meets with a staging folder on another drive. A rename
    within one folder (the temp sibling onto its destination) works. Since audit round 35 the
    rename is tried first and the drive letter decides nothing (tw._same_volume is gone).
    Install it AFTER any spy on move_file_replacing: the spy then sees only the renames that
    happen."""
    def across(real):
        def rename(src, dst):
            if not tw.same_path(os.path.dirname(os.path.abspath(src)),
                                os.path.dirname(os.path.abspath(dst))):
                raise OSError(errno.EXDEV, "Invalid cross-device link (test)")
            return real(src, dst)
        return rename
    # both renames a landing makes: the one that replaces and the one that never does (round 42)
    monkeypatch.setattr(tw, "move_file_replacing", across(tw.move_file_replacing))
    monkeypatch.setattr(tw, "move_file_to_empty", across(tw.move_file_to_empty))


# ---------------------------------------------------------------------------
# compress: a write onto its own source (mode 2 on the input root, mode 5 in ZIP\)
# ---------------------------------------------------------------------------

class TestMetadataGate:
    """Audit round 36 (F2-1-01, decisions 45/46): the metadata comparator runs in every mode,
    after the copy and before the pixel gates and every swap; a difference is an ERROR and
    nothing is swapped, landed or archived. A tag that cannot be carried is a SKIP where the
    output takes the original's place, a WARN elsewhere."""

    DIFF = "page 0: tag 35244 lost"

    def _error(self, photo):
        return (f"ERROR (metadata not carried: {self.DIFF} - output dropped, original untouched) "
                f"| {photo.name}")

    @pytest.mark.parametrize("argv", [["--mode", "2"], ["--mode", "5"]], ids=["mode2", "mode5"])
    def test_in_place_a_difference_never_swaps(self, tools, photo, argv):
        tools.metadata_diff = [self.DIFF]
        r = job(compress_run(*argv), photo)
        assert r.result == self._error(photo)
        assert photo.read_bytes() == b"ORIGINAL" and "replace" not in tools.events
        assert "pixels" not in tools.events and leftovers(photo.parent) == []

    def test_mode8_a_difference_is_never_staged(self, tools, photo, tmp_path):
        stg = tmp_path / "stg"
        stg.mkdir()
        tools.metadata_diff = [self.DIFF]
        r = job(compress_run("--mode", "8"), photo, write_dst=stg / "abcd1234_0123456789ab_p.tif",
                final_dst=photo)
        assert r.result == self._error(photo) and r.staging_name is None
        assert os.listdir(stg) == [] and photo.read_bytes() == b"ORIGINAL"

    def test_modes_0_9_a_difference_is_never_archived(self, tools, photo):
        tools.metadata_diff = [self.DIFF]
        st = os.stat(photo)
        sibling = Path(str(photo) + ".abcd1234_0123456789ab.tif")
        r = job(compress_run("--mode", "9"), photo, write_dst=sibling, final_dst=photo,
                comp="Uncompressed", safe_checked=True, keep_dir=str(photo.parent / "OLD_TIFFs"),
                src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        assert r.result == self._error(photo) and r.staging_name is None
        assert not sibling.exists() and photo.read_bytes() == b"ORIGINAL"

    def test_it_runs_after_the_copy_and_before_the_pixel_gates(self, tools, photo):
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result.startswith("OK "), r.result
        ev = tools.events
        assert ev.index("history") < ev.index("metadiff") < ev.index("integrity") \
            < ev.index("pixels") < ev.index("replace"), ev

    def test_a_tag_that_cannot_be_carried(self, tools, photo, tmp_path):
        tools.lost = (35244, 61099)
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == (f"SKIP (private tags 35244 61099 would be lost - original untouched) "
                            f"| {photo.name}")
        assert photo.read_bytes() == b"ORIGINAL" and "replace" not in tools.events
        assert leftovers(photo.parent) == []
        out = tmp_path / "ZIP [x]" / photo.name
        out.parent.mkdir()
        r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        assert r.result == f"WARN (ZIP ok) [private tags lost: 35244 61099] | {photo.name}"
        assert tools.diff_lost_ok == (35244, 61099), "the comparator is told what was reported"

    def test_a_copy_that_failed_is_an_error_not_a_skip_for_the_pointer_it_did_not_write(
            self, tools, photo, tmp_path):
        """Review of round 36: exiftool could not open its source (status 0, a warning), so
        the EXIF directory was not written and 34665 comes back "not carried". The tool's
        failure stays an ERROR in the modes that take the original's place -- never the SKIP
        (exit 0) of a tag nothing can carry."""
        tools.exif_result = (0, "Warning: Error opening file - x.mie")
        tools.lost = (34665,)
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"ERROR (metadata restore failed - original untouched) | {photo.name}"
        assert photo.read_bytes() == b"ORIGINAL" and "replace" not in tools.events
        assert leftovers(photo.parent) == []
        stg = tmp_path / "stg"
        stg.mkdir()
        r = job(compress_run("--mode", "8"), photo, write_dst=stg / "abcd1234_0123456789ab_p.tif",
                final_dst=photo)
        assert r.integrity_failed and r.integrity_reason == "metadata restore failed", r
        assert not r.result.startswith("SKIP"), r.result


class TestAuditRound37Gates:
    """Audit round 37: what the gates see of the written file, read with tiffraw.

    37.1: zip_integrity proves every Deflate stream (tiffraw.check_deflate) before the
    decode; a copy whose strip is damaged in its middle decodes (magick exits 0) and was
    landed by modes 0/9 with nothing but that decode. Here magick's decode always says yes:
    only the stream check can refuse.
    37.3: with --generate-thumbnail, page 1 must be the reduced page this run wrote."""

    @pytest.fixture
    def real_integrity(self, tools, monkeypatch):
        monkeypatch.setattr(tw, "zip_integrity", REAL_ZIP_INTEGRITY)
        monkeypatch.setattr(tw, "magick_probe", probe(rc=0))
        tools.magick_data = deflate_tiff(damage=True)

    @pytest.mark.parametrize("mode", ["0", "9"])
    def test_modes_0_and_9_never_archive_for_a_damaged_copy(self, tools, photo, real_integrity, mode):
        sibling = str(photo) + ".abcd1234_0123456789ab.tif"
        st = os.stat(photo)
        r = job(compress_run("--mode", mode), photo, write_dst=sibling,
                keep_dir=str(photo.parent / "OLD_TIFFs"), src_length=st.st_size,
                src_mtime_ns=st.st_mtime_ns)
        assert r.integrity_failed is True, r
        assert photo.read_bytes() == b"ORIGINAL" and not (photo.parent / "OLD_TIFFs").exists()

    def test_mode8_refuses_a_damaged_copy_by_the_integrity_gate(self, tools, photo, tmp_path,
                                                                 real_integrity):
        r = job(compress_run("--mode", "8", "--delete-source"), photo, write_dst=tmp_path / "a.tif")
        assert r.integrity_failed and r.integrity_reason == "ZIP integrity check failed", r
        assert r.can_delete is False and photo.read_bytes() == b"ORIGINAL"

    @pytest.mark.parametrize("argv", [["--mode", "2"], ["--mode", "5"]], ids=["mode2", "mode5"])
    def test_in_place_never_swaps_a_damaged_copy(self, tools, photo, real_integrity, argv):
        r = job(compress_run(*argv), photo)
        assert r.result == (f"ERROR (in-place verification failed: ZIP integrity check - original "
                            f"untouched) | {photo.name}")
        assert photo.read_bytes() == b"ORIGINAL" and "replace" not in tools.events
        assert leftovers(photo.parent) == []

    def test_an_undamaged_copy_still_passes(self, tools, photo, real_integrity):
        tools.magick_data = deflate_tiff()
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}"
        assert photo.read_bytes() == deflate_tiff()

    FULL = [(64, 48, None), (64, 48, 1)]          # page 1 as large as page 0
    PAGE = [(64, 48, None), (16, 12, 2)]          # small, but marked PAGE, not REDUCEDIMAGE
    GOOD = [(64, 48, None), (16, 12, 1)]

    def _thumb_job(self, tools, photo, tmp_path, pages, argv):
        tools.thumb_page_problem = None             # the real check reads the written file
        tools.magick_data = deflate_tiff(pages=pages)
        argv = list(argv) + ["--generate-thumbnail", "--thumb-size", "16"]
        if argv[1] == "8":
            return job(compress_run(*argv), photo, write_dst=tmp_path / "staged [x] 伊豆.tif")
        return job(compress_run(*argv), photo)

    @pytest.mark.parametrize("pages, why", [
        (FULL, "page 1 is 64x48, larger than 16"), (PAGE, "page 1 SubfileType 2, not 1")],
        ids=["full-size", "not-reduced"])
    @pytest.mark.parametrize("argv", [("--mode", "8"), ("--mode", "2"), ("--mode", "5")],
                             ids=["mode8", "mode2", "mode5"])
    def test_a_page1_that_is_not_the_thumbnail_is_refused(self, tools, photo, tmp_path, pages,
                                                          why, argv):
        r = self._thumb_job(tools, photo, tmp_path, pages, argv)
        assert r.result == (f"ERROR (thumbnail page not as written: {why} - output dropped, "
                            f"original untouched) | {photo.name}"), r.result
        assert photo.read_bytes() == b"ORIGINAL" and "replace" not in tools.events
        assert "thumb_match" not in tools.events and "integrity" not in tools.events, \
            "refused before the pixel gates"
        assert not (tmp_path / "staged [x] 伊豆.tif").exists() and leftovers(photo.parent) == []

    @pytest.mark.parametrize("argv", [("--mode", "8"), ("--mode", "2")], ids=["mode8", "mode2"])
    def test_the_thumbnail_this_run_wrote_passes(self, tools, photo, tmp_path, argv):
        r = self._thumb_job(tools, photo, tmp_path, self.GOOD, argv)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}", r.result
        assert tools.thumb_page_args == (16, True)
        assert tools.events.index("metadiff") < tools.events.index("thumb_page") < \
            tools.events.index("thumb_match")

    def test_without_a_thumbnail_page_nothing_is_asked(self, tools, photo):
        """The [no thumb] fallback and a run without --generate-thumbnail: one page, no check."""
        job(compress_run(*IN_PLACE), photo)
        tools.magick_plan = ["fail"]
        r = job(compress_run(*IN_PLACE, "--generate-thumbnail"), photo)
        assert "[no thumb]" in r.result and "thumb_page" not in tools.events

    def test_a_marker_reported_failed_is_not_asked_again(self, tools, photo):
        """The marker went in the same exiftool command as the metadata: when it failed the
        line already says [thumb marker failed]; the size is still checked."""
        tools.subfile_restore = False
        r = job(compress_run(*IN_PLACE, "--generate-thumbnail"), photo)
        assert tools.thumb_page_args == (256, False), r.result


windows_only = pytest.mark.skipif(sys.platform != "win32", reason="Windows access control")


def stat_denied_once_after_source_state(monkeypatch, target):
    """The os.stat double of audit round 38: right after tw.source_state said what it says of
    `target`, the NEXT os.stat of `target` raises PermissionError -- once, that file only. What
    a file the system stops describing between the comparison and the swap looks like."""
    real_stat, real_state = os.stat, tw.source_state
    armed = {"on": False, "hits": 0}

    def state(path, *a, **k):
        result = real_state(path, *a, **k)
        if tw.same_path(str(path), str(target)):
            armed["on"] = True
        return result

    def fake_stat(path, *a, **k):
        if armed["on"] and isinstance(path, (str, os.PathLike)) \
                and tw.same_path(os.fspath(path), str(target)):
            armed["on"] = False
            armed["hits"] += 1
            raise PermissionError(errno.EACCES, "Access is denied (test)", os.fspath(path))
        return real_stat(path, *a, **k)
    monkeypatch.setattr(tw, "source_state", state)
    monkeypatch.setattr(os, "stat", fake_stat)
    return armed


class TestAuditRound39PaddedGates:
    """Audit round 39 (R3a): the wizard's padded conversion writes its tags with
    tw.finish_written_tiff and compares them with tw.tiff_metadata_diff, with
    `may_change=tw.PADDED_MAY_CHANGE`, AFTER the copy and BEFORE the pixel gate and the swap.
    A difference is `metadata_not_carried` and a tag nothing can carry `tags_not_carried`: the
    original stays and nothing goes to OLD_PADDED/. The wizard's tools are replaced at its own
    readers; the metadata step at the common module (tests/backends.py fake_padded_metadata)."""

    @pytest.fixture
    def padded(self, tmp_path, monkeypatch):
        from tiff_workflow import wizard as ct
        from backends import fake_padded_metadata
        photo = tmp_path / "伊豆沼 [FINAL] 50% (x)" / "0014_14 (2).tif"
        photo.parent.mkdir()
        photo.write_bytes(b"ORIGINAL" * 250)
        events = []

        def run_captured(cmd, timeout, text=False, input=None):
            cmd = [str(c) for c in cmd]
            if "-depth" in cmd:                      # the conversion
                events.append("magick")
                Path(cmd[-1].replace("%%", "%")).write_bytes(b"8BIT")
            return SimpleNamespace(returncode=0, stdout="", stderr="")

        def land(tmp8, final_dst, backup_path, seen):
            events.append("swap")
            return real_land(tmp8, final_dst, backup_path, seen)
        real_land = ct._land_padded_conversion
        monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
        monkeypatch.setattr(ct, "_tiff_sample_layout", lambda p: [
            {"cls": "rgb", "spp": 3, "alpha": (), "bits": "16 16 16", "fmt": "1"}])
        monkeypatch.setattr(ct, "_run_captured", run_captured)
        monkeypatch.setattr(ct, "_tiff_dimensions", lambda p: (64, 48))
        monkeypatch.setattr(ct, "_tiff_page_count", lambda p: 1)
        monkeypatch.setattr(ct, "_padded_pixels_status", lambda *a: events.append("pixels"))
        monkeypatch.setattr(ct, "_land_padded_conversion", land)
        seen = {}

        def setup(**answers):
            fake_padded_metadata(monkeypatch, ct, calls=events, **answers)
            fake = tw.tiff_metadata_diff

            def diff(src, dst, **k):
                seen.update(k, src=src, dst=dst)
                return fake(src, dst, **k)
            monkeypatch.setattr(tw, "tiff_metadata_diff", diff)

        def run():
            return ct._compress_padded_files([photo], tmp_path / "stg", workers=1,
                                             cfg=SimpleNamespace(config=ct.ToolConfig()))
        return SimpleNamespace(ct=ct, photo=photo, events=events, seen=seen, setup=setup, run=run)

    def test_the_metadata_gate_runs_after_the_copy_and_before_the_pixels_and_the_swap(
            self, padded):
        padded.setup()
        done = padded.run()
        assert done == {"converted": 1, "failed": []}
        ev = padded.events
        assert ev == ["magick", "facts", "sample_values", "finish", "diff", "pixels", "swap"], ev
        assert padded.seen["may_change"] is tw.PADDED_MAY_CHANGE, padded.seen
        assert padded.seen["src"] == str(padded.photo) and tw.LEFTOVER_NAME_RE.search(Path(padded.seen["dst"]).name)
        assert padded.photo.read_bytes() == b"8BIT"

    def test_a_difference_never_reaches_the_pixels_or_the_swap(self, padded, capsys):
        padded.setup(diff=["page 0: tag 35244 lost"])
        done = padded.run()
        assert done["converted"] == 0
        assert done["failed"] == [(padded.photo, "metadata_not_carried: page 0: tag 35244 lost")]
        assert "pixels" not in padded.events and "swap" not in padded.events
        assert padded.photo.read_bytes() == b"ORIGINAL" * 250
        assert not (padded.photo.parent / "OLD_PADDED").exists()
        assert ("FAILED: metadata not carried: page 0: tag 35244 lost -- original preserved"
                in capsys.readouterr().out)

    def test_a_failed_copy_says_so_first(self, padded):
        padded.setup(metadata=False, lost=(34665,), diff=["ExifIFD:FNumber lost"])
        done = padded.run()
        assert done["failed"] == [(padded.photo, "metadata_not_carried: metadata restore failed - "
                                                 "ExifIFD:FNumber lost")], done
        assert "swap" not in padded.events

    def test_a_tag_nothing_can_carry_is_refused_before_any_gate(self, padded, capsys):
        padded.setup(lost=(35244, 61099))
        done = padded.run()
        assert done == {"converted": 0, "failed": []}, "a refusal, not a failure"
        assert "diff" not in padded.events and "pixels" not in padded.events
        assert "swap" not in padded.events and padded.photo.read_bytes() == b"ORIGINAL" * 250
        assert ("SKIPPED: tags 35244 61099 cannot be carried to the 8-bit file -- original "
                "preserved" in capsys.readouterr().out)

    def test_markers_or_history_not_written_keep_the_original(self, padded):
        for answers in ({"markers": False}, {"history": False}):
            padded.events.clear()
            padded.setup(**answers)
            padded.run()
            assert "swap" not in padded.events, answers
            assert padded.photo.read_bytes() == b"ORIGINAL" * 250

    def test_the_tags_cannot_be_read(self, padded, monkeypatch):
        padded.setup()
        monkeypatch.setattr(tw, "tiff_facts", tool_fails)
        done = padded.run()
        assert done["failed"] and done["failed"][0][1].startswith(
            "metadata_not_carried: the tags cannot be read (fake tool failure)"), done
        assert "finish" not in padded.events and "swap" not in padded.events


class TestAuditRound38ThreeStates:
    """Audit round 38 (38.1): a read that FAILED is not a "no". tw.presence and tw.is_read_only
    say "unknown" / None; the worker's mode 8 gate asks tw.source_state. Real access-denied
    reads (icacls: tests/backends.py deny_read) where the step allows it; the os.stat double
    only for the read-only attribute, which is read right after the source compared "same"."""

    @windows_only
    def test_a_real_access_denied_read_is_unknown_never_absent(self, tmp_path):
        from backends import allow_read, deny_read
        d = tmp_path / "伊豆沼 [FINAL] 50%"
        d.mkdir()
        p = d / "photo (2).tif"
        p.write_bytes(b"ORIGINAL")
        os.chmod(p, stat.S_IREAD)
        st = os.stat(p)
        assert (tw.presence(str(p)), tw.is_read_only(str(p))) == ("file", True)
        deny_read(p)
        try:
            with pytest.raises(PermissionError):
                os.stat(p)
            assert not os.path.exists(p), "the trap itself: exists() says False"
            assert tw.presence(str(p)) == "unknown"
            assert tw.is_read_only(str(p)) is None
            assert tw.source_state(str(p), st.st_size, st.st_mtime_ns) == "unknown"
        finally:
            allow_read(p)
            os.chmod(p, stat.S_IWRITE | stat.S_IREAD)
        assert tw.presence(str(p)) == "file" and tw.is_read_only(str(p)) is False
        assert tw.presence(str(d)) == "other"
        assert tw.presence(str(d / "nothing.tif")) == "absent"
        assert tw.presence(str(d / "no folder" / "x.tif")) == "absent"
        assert tw.presence(str(d / "bad\0name.tif")) == "absent"

    @windows_only
    def test_an_unreadable_destination_is_never_written_over(self, tools, photo, tmp_path):
        """Mode 1: os.path.exists said False of a destination it could not read, and magick
        wrote straight onto it (a failed write then removes what it wrote)."""
        from backends import allow_read, deny_read
        out = tmp_path / "ZIP [x] 伊豆" / photo.name
        out.parent.mkdir()
        out.write_bytes(b"ANOTHER PHOTO")
        deny_read(out)
        try:
            r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        finally:
            allow_read(out)
        assert r.result == f"ERROR ({tw.UNREADABLE_DESTINATION}) | {photo.name} | {out}"
        assert tools.magick_calls == [] and out.read_bytes() == b"ANOTHER PHOTO"
        assert photo.read_bytes() == b"ORIGINAL"

    @windows_only
    def test_modes_0_and_9_never_plan_onto_an_unreadable_destination(self, tools, tmp_path):
        """photo.tiff -> photo.tif: the copy lands with a rename that REPLACES what is there."""
        from backends import allow_read, deny_read
        d = tmp_path / "伊豆沼 [FINAL] x"
        d.mkdir()
        src = d / "photo 50%off.tiff"
        src.write_bytes(b"ORIGINAL")
        place = d / "photo 50%off.tif"
        place.write_bytes(b"ANOTHER PHOTO")
        run = compress_run("--mode", "9")
        f = SimpleNamespace(path=str(src), name=src.name, dir=str(d))
        deny_read(place)
        try:
            planned = cz._keep_original_job(run, f, str(place), str(place), "Uncompressed", {})
        finally:
            allow_read(place)
        assert planned is None
        assert any(f"ERROR ({tw.UNREADABLE_DESTINATION}) | {src.name}" in m
                   for _, m in run.log.lines), run.log.lines
        assert run.err == 1 and place.read_bytes() == b"ANOTHER PHOTO"

    @pytest.fixture
    def mode8(self, tools, photo, tmp_path, monkeypatch):
        """A mode 8 job of `photo` (a .tif: it replaces itself) written to a staging folder.
        go(during_gate): `during_gate` runs right after the ZIP check, before the source is
        compared with what the worker read (another program at work meanwhile)."""
        stg = tmp_path / "stg 一時 [x]"
        stg.mkdir()
        run = compress_run("--mode", "8", "--staging-dir", str(stg))
        staged = stg / tw.staged_name(run.run_id, photo.name)

        def go(during_gate):
            def integrity(path, timeout=30, load_factor=1.0):
                tools.events.append("integrity")
                during_gate()
                return True
            monkeypatch.setattr(tw, "zip_integrity", integrity)
            return job(run, photo, write_dst=staged, final_dst=photo)
        return go, staged

    def test_mode8_a_source_gone_during_the_job_keeps_its_verified_copy(self, mode8, photo, tools):
        """Owner's decision 42 also at the worker's gate: until round 38 os.path.exists said
        "the original is gone", the result failed its gate and the staged copy -- the only copy
        of the photo left -- was dropped by _move_staged."""
        go, staged = mode8
        r = go(lambda: photo.unlink())
        assert r.result == (f"ERROR (the original is gone - the compressed copy was kept) | "
                            f"{photo.name} | {staged}")
        assert r.kept_copy == str(staged) and staged.read_bytes() == b"COMPRESSED"
        assert not r.integrity_failed and not r.can_delete and r.staging_name is None
        assert "pixels" not in tools.events

    @windows_only
    def test_mode8_a_source_that_cannot_be_read_keeps_its_copy_and_says_so(self, mode8, photo, tools):
        from backends import allow_read, deny_read
        go, staged = mode8
        try:
            r = go(lambda: deny_read(photo))
        finally:
            allow_read(photo)
        assert r.result == (f"ERROR (the original cannot be read now - the compressed copy was "
                            f"kept) | {photo.name} | {staged}")
        assert r.kept_copy == str(staged) and staged.exists()
        assert photo.read_bytes() == b"ORIGINAL" and "pixels" not in tools.events

    def test_mode8_a_source_saved_again_during_the_job_stays_and_the_copy_goes(self, mode8, photo, tools):
        go, staged = mode8
        r = go(lambda: photo.write_bytes(b"SAVED AGAIN BY ANOTHER PROGRAM"))
        assert r.integrity_failed and r.integrity_reason == cz.SOURCE_CHANGED
        assert r.kept_copy is None and not r.can_delete
        assert "pixels" not in tools.events, "a changed source is not compared"

    def test_mode8_the_normal_case_is_unchanged(self, mode8, photo, tools):
        go, staged = mode8
        r = go(lambda: None)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}"
        assert not r.integrity_failed and r.kept_copy is None and "pixels" in tools.events

    def test_in_place_an_unreadable_read_only_attribute_is_said_not_refused(self, tools, photo,
                                                                            monkeypatch):
        """Owner's decision (07/12/2026): the swap goes on; the line gets the note. Until round
        38 is_read_only said False on the error, without a word."""
        os.chmod(photo, stat.S_IREAD)
        try:
            armed = stat_denied_once_after_source_state(monkeypatch, photo)
            r = job(compress_run(*IN_PLACE), photo)
        finally:
            os.chmod(photo, stat.S_IWRITE | stat.S_IREAD)
        assert armed["hits"] == 1
        assert r.result == f"OK (Uncompressed -> ZIP) [read-only not checked] | {photo.name}"
        assert photo.read_bytes() == b"COMPRESSED", "the swap went on"

    def test_in_place_the_normal_line_has_no_note(self, tools, photo):
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}"

    def test_mode9_landing_says_the_read_only_attribute_was_not_checked(self, tmp_path, monkeypatch):
        d = tmp_path / "伊豆沼 [FINAL] x"
        d.mkdir()
        src = d / "p (1).tif"
        src.write_bytes(b"ORIGINAL")
        written = d / "w.tif"
        written.write_bytes(b"COMPRESSED")
        st = os.stat(src)
        run = compress_run("--mode", "9")
        armed = stat_denied_once_after_source_state(monkeypatch, src)
        err = cz.complete_keep_original(run, str(written), str(src), str(src), str(d / "OLD_TIFFs"),
                                        st.st_size, st.st_mtime_ns)
        assert err is None and armed["hits"] == 1
        assert src.read_bytes() == b"COMPRESSED"
        assert (d / "OLD_TIFFs" / src.name).read_bytes() == b"ORIGINAL"
        assert ("WARN", f"  [read-only not checked] | {src.name} - the original's read-only "
                        f"attribute could not be read before the swap: the new file is not "
                        f"read-only") in run.log.lines

    @windows_only
    def test_mode8_delete_source_says_a_source_it_cannot_read(self, tools, tmp_path):
        """_delete_sources skipped a source os.path.exists could not see, without a word."""
        from backends import allow_read, deny_read
        d = tmp_path / "伊豆沼 [FINAL] x"
        d.mkdir()
        src = d / "p (1).tiff"
        src.write_bytes(b"ORIGINAL")
        final = tmp_path / "out [x]" / "p (1).tif"
        final.parent.mkdir()
        final.write_bytes(b"COMPRESSED")
        st = os.stat(src)
        run = compress_run("--mode", "8", "--delete-source")
        t = cz.Job(src=str(src), write_dst=str(final), final_dst=str(final), name=src.name)
        r = cz.JobResult(f"OK (Uncompressed -> ZIP) | {src.name}", src.name, str(src),
                         can_delete=True, src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        outcome = cz._GroupOutcome({}, set(), set(), [(t, r)])
        deny_read(src)
        try:
            cz._delete_sources(run, outcome)
        finally:
            allow_read(src)
        assert src.read_bytes() == b"ORIGINAL"
        assert run.err == 1
        assert ("ERROR", f"ERROR (source not deleted: it cannot be read now) | {src.name} | its "
                         f"compressed copy {final.name} is in place, both files are there") in run.log.lines


class TestInPlaceReplace:
    """An in-place write goes over the only copy of the image. It is written to a temp
    sibling, proven (metadata restored, decodes, pixel-identical) and only then renamed onto
    the original -- in every mode that can resolve final_dst == src (rounds 15, 28)."""

    @pytest.mark.parametrize("argv", [["--mode", "2"], ["--mode", "5"]], ids=["mode2", "mode5"])
    def test_the_original_is_replaced_only_after_every_gate(self, tools, photo, argv):
        r = job(compress_run(*argv), photo)
        assert r.result.startswith("OK (Uncompressed -> ZIP)"), r.result
        assert photo.read_bytes() == b"COMPRESSED"
        assert leftovers(photo.parent) == []
        ev = tools.events
        assert ev.index("exif") < ev.index("integrity") < ev.index("pixels") < ev.index("replace"), ev
        assert ev.index("history") < ev.index("integrity"), "the gates must check the final bytes"

    @pytest.mark.parametrize("failing,why", [
        ("pixels", "in-place verification failed: pixel check"),
        ("integrity", "in-place verification failed: ZIP integrity check"),
        ("exif", "metadata restore failed"),
    ])
    def test_a_failed_gate_leaves_the_original_untouched(self, tools, photo, failing, why):
        if failing == "exif":
            tools.exif_result = (0, "Warning: Error opening file - x.mie")
        else:
            setattr(tools, failing, False)
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"ERROR ({why} - original untouched) | {photo.name}"
        assert photo.read_bytes() == b"ORIGINAL"
        assert leftovers(photo.parent) == [], "the dropped temp sibling stayed behind"
        assert "replace" not in tools.events

    def test_a_nonzero_exiftool_exit_is_a_failed_restore_too(self, tools, photo):
        tools.exif_result = (1, "")
        r = job(compress_run(*IN_PLACE), photo)
        assert "metadata restore failed - original untouched" in r.result
        assert photo.read_bytes() == b"ORIGINAL"

    def test_no_writable_tags_is_not_a_failure(self, tools, photo):
        """A tag-less source legitimately reports this; only 'Error opening file' means the
        SOURCE was never read."""
        tools.exif_result = (0, "Warning: No writable tags set from x.tif")
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result.startswith("OK "), r.result

    def test_staged_for_its_own_place_is_verified_like_an_in_place_write(self, tools, photo, tmp_path):
        """Round 28: with --staging-dir the output is not a temp sibling, and the gate keyed on
        the temp sibling alone -- an unverified file was moved over the only copy."""
        stg = tmp_path / "stg"
        stg.mkdir()
        tools.pixels = False
        r = job(compress_run("--mode", "2"), photo, write_dst=stg / "abcd1234_0123456789ab_photo.tif",
                final_dst=photo)
        assert r.result.startswith("ERROR (in-place verification failed"), r.result
        assert r.staging_name is None, "a refused file must never reach the staging move"
        assert os.listdir(stg) == []

    def test_the_metadata_is_parked_first_and_a_failed_container_refuses_the_write(self, tools, photo):
        """In place the original is gone before the restore runs (round 2); without the
        container the write would strip every tag: refuse it, fail closed."""
        tools.meta = "fail"
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"ERROR (metadata container failed - write refused) | {photo.name}"
        assert tools.magick_calls == [], "magick must not run without the container"
        assert photo.read_bytes() == b"ORIGINAL"

    def test_the_restore_reads_the_container_not_the_overwritten_source(self, tools, photo):
        job(compress_run(*IN_PLACE), photo)
        copy = next(c for c in tools.exif_calls if "-tagsfromfile" in c)
        assert copy[copy.index("-tagsfromfile") + 1] == str(photo) + ".meta"
        assert "-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet" in copy, "round 28: UTF-8 IPTC"
        assert copy.count("-q") == 1, "a second -q hides the unreadable-source warning"


class TestMagickArguments:
    def test_input_literal_output_escaped(self, tools, photo, tmp_path):
        """'%' is expanded in every OUTPUT name; a plain input is opened literally (round 13)."""
        out = tmp_path / "out 100%dpi" / "photo 50%off.tif"
        out.parent.mkdir()
        job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        call = tools.magick_calls[0]
        assert call[1] == str(photo), "the input must stay unescaped"
        # written to its temp sibling (audit round 50), escaped like every output name
        assert call[-1].startswith(str(out).replace("%", "%%") + "."), call[-1]
        assert call[call.index("-compress") + 1] == "zip"

    def test_the_source_layout_picks_the_type(self, tools, photo):
        """Round 28: magick writes a neutral RGB file as 1-channel gray unless told."""
        job(compress_run(*IN_PLACE), photo)
        call = tools.magick_calls[0]
        assert call[call.index("-type") + 1] == "TrueColor"

    def test_exit_zero_without_a_file_is_an_error(self, tools, photo, tmp_path):
        out = tmp_path / "o.tif"
        tools.magick_writes = False
        r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        assert r.result.startswith("ERROR (magick reported success but wrote no file)"), r.result

    def test_a_failed_conversion_drops_its_partial_output(self, tools, photo, tmp_path):
        """Audit round 35 (F1-1-05): with --overwrite the earlier output at the destination is
        never written over directly -- a temp sibling is, and it is what a failure drops."""
        out = tmp_path / "o.tif"
        out.write_bytes(b"EARLIER OUTPUT")
        tools.magick_plan = ["half"]
        r = job(compress_run("--mode", "1", "--overwrite"), photo, write_dst=out, final_dst=out)
        assert r.result == f"ERROR (magick) | {photo.name} | magick: boom", r.result
        assert out.read_bytes() == b"EARLIER OUTPUT"
        assert leftovers(tmp_path) == [], "the partial temp sibling stayed"

    def test_a_changed_layout_drops_the_output(self, tools, photo, tmp_path):
        out = tmp_path / "o.tif"
        tools.layout_kept = False
        r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        assert r.result.startswith("ERROR (sample layout changed: rgb/3/8,8,8/1/ - output dropped"), r.result
        assert not out.exists()
        assert photo.read_bytes() == b"ORIGINAL"

    def test_unreadable_layout_and_non_opaque_associated_alpha_are_refused(self, tools, photo):
        tools.layout = None
        assert job(compress_run(*IN_PLACE), photo).result.startswith("ERROR (sample layout unreadable)")
        tools.layout = ["rgb/4/8,8,8,8/1/1"]
        tools.alpha_ok = False
        assert "associated alpha that is not opaque" in job(compress_run(*IN_PLACE), photo).result
        assert tools.magick_calls == []


class TestSafeModeAndSkips:
    def test_safe_mode_passes_the_restricted_list(self, tools, photo):
        """MASK and PAGE are real pages: with the helper's default list a scanner RGB+IR
        file was accepted and rewritten (round 9)."""
        tools.pages = 3
        tools.only_subfile = False
        r = job(compress_run("--mode", "1"), photo, final_dst=photo.with_name("o.tif"))
        assert r.result == f"MULTI (3 pages - skipped) | {photo.name}"
        assert r.multi == str(photo)
        assert tools.allowed_seen == [("REDUCEDIMAGE", "REDUCED")]
        assert tools.magick_calls == []

    def test_already_compressed_is_skipped_on_the_main_image(self, tools, photo):
        tools.comp = "Adobe Deflate"
        assert job(compress_run(*IN_PLACE), photo).result == f"SKIP (Adobe Deflate) | {photo.name}"
        tools.comp = "LZW"
        assert job(compress_run(*IN_PLACE), photo).result.startswith("OK (LZW -> ZIP)")
        assert job(compress_run(*IN_PLACE, "--skip-lzw-as-compressed"), photo).result.startswith("SKIP (")

    def test_a_refused_thumbnail_is_reported_by_a_dry_run_too(self, tools, photo):
        tools.thumb_safe = tw.ThumbSafe(False, 3, "would drop 2 extra page(s)")
        r = job(compress_run(*IN_PLACE, "--generate-thumbnail", "--dry-run"), photo)
        assert r.result.startswith("ERROR (--generate-thumbnail refused)"), r.result

    def test_dry_run_writes_nothing(self, tools, photo):
        r = job(compress_run(*IN_PLACE, "--dry-run"), photo)
        assert r.result == f"DRY (Uncompressed -> ZIP) | {photo.name}"
        assert tools.magick_calls == [] and tools.exif_calls == []


class TestGatesPerMode:
    def test_mode8_needs_pixels_and_metadata_before_it_may_delete(self, tools, photo, tmp_path):
        """Round 12: a decode check cannot see a missing page. Round 28: nor a lost EXIF."""
        stg = tmp_path / "stg"
        stg.mkdir()
        run = compress_run("--mode", "8", "--delete-source")
        ok = job(run, photo, write_dst=stg / "a.tif")
        # the worker only says the gates passed; the delete is said after it happened
        # (audit round 34: the tag was printed before anything was deleted)
        assert ok.can_delete is True and "SOURCE DELETED" not in ok.result
        assert not ok.integrity_failed
        tools.pixels = False
        bad = job(run, photo, write_dst=stg / "b.tif")
        assert bad.integrity_failed is True and bad.can_delete is False
        tools.pixels = True
        tools.exif_result = (0, "Error opening file")
        noexif = job(run, photo, write_dst=stg / "c.tif")
        assert noexif.integrity_failed and noexif.integrity_reason == "metadata restore failed"
        assert noexif.can_delete is False

    def test_mode8_without_delete_source_never_asks_for_a_delete(self, tools, photo, tmp_path):
        r = job(compress_run("--mode", "8"), photo, write_dst=tmp_path / "a.tif")
        assert r.can_delete is False and "SOURCE DELETED" not in r.result

    def test_mode8_thumbnail_output_is_checked_on_page_zero(self, tools, photo, tmp_path):
        """Round 15: whole-file identity refused EVERY --generate-thumbnail file in mode 8."""
        r = job(compress_run("--mode", "8", "--generate-thumbnail"), photo, write_dst=tmp_path / "a.tif")
        assert "thumb_match" in tools.events and "pixels" not in tools.events
        assert tools.thumb_expected == 2
        assert not r.integrity_failed
        assert tools.history_params.endswith("+ thumbnail page")

    @pytest.mark.parametrize("mode", ["0", "9"])
    def test_modes_0_and_9_decode_check_the_copy_before_the_original_is_archived(
            self, tools, photo, mode):
        """Round 26: a copy that does not decode must never cause the archive."""
        tools.integrity = False
        sibling = str(photo) + ".abcd1234_0123456789ab.tif"
        st = os.stat(photo)     # the plan's record of the original (audit round 35)
        r = job(compress_run("--mode", mode), photo, write_dst=sibling, keep_dir=str(photo.parent / "OLD_TIFFs"),
                src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        assert r.integrity_failed is True
        assert photo.read_bytes() == b"ORIGINAL", "the worker never touches the original in modes 0/9"

    @pytest.mark.parametrize("mode", [str(m) for m in range(1, 8)])
    def test_modes_1_to_7_refuse_a_page_count_shrink(self, tools, photo, tmp_path, monkeypatch, mode):
        """Round 16: these modes have no pixel gate, and a dropped page reported OK."""
        counts = {str(photo): 2}
        monkeypatch.setattr(tw, "tiff_page_count",
                            lambda p, t=30: tw.PageCount(True, counts.get(str(p), 1), ""))
        monkeypatch.setattr(tw, "tiff_has_only_subfile_pages", lambda *a, **k: True)
        out = tmp_path / "o.tif"
        r = job(compress_run("--mode", mode), photo, write_dst=out, final_dst=out)
        assert r.result == f"ERROR (page count shrink) | {photo.name} | 2 -> 1 pages"
        assert not out.exists()

    def test_a_degraded_outcome_is_folded_into_the_result_line(self, tools, photo, tmp_path):
        """One line per file, counted: a failed marker restore was once a bare WARN on one
        path and a clean OK on the other (round 9)."""
        out = tmp_path / "o.tif"
        tools.subfile_restore = False
        tools.history = False
        r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        assert r.result == (f"WARN (exiftool failed, ZIP ok) [subfiletype restore failed]"
                               f" [history not written] | {photo.name}")
        assert r.staging_name == "o.tif"

    @pytest.mark.parametrize("argv", [IN_PLACE, ("--mode", "9")], ids=["in-place", "mode9"])
    def test_the_source_iptc_times_reach_the_metadata_copy(self, tools, photo, argv):
        """Audit round 32: the times to keep are the ORIGINAL's, read with its facts -- never the
        container's (the photo's name has a '%': its metadata goes through one, where exiftool
        already added the computer's zone)."""
        tools.iptc = (("TimeCreated", "15:02:12"),)
        r = job(compress_run(*argv), photo, write_dst=str(photo) + ".abcd1234_0123456789ab.tif"
                if argv != IN_PLACE else None)
        assert r.result.startswith(("OK ", "WARN ")), r.result
        assert tools.finish_iptc == (("TimeCreated", "15:02:12"),)

    def test_history_names_the_mode(self, tools, photo, tmp_path):
        job(compress_run("--mode", "9"), photo, write_dst=str(photo) + ".abcd1234_0123456789ab.tif")
        assert tools.history_params == "compress_tiff_zip mode 9: ZIP (Deflate)"
        job(compress_run(*IN_PLACE), photo)
        assert tools.history_params == "compress_tiff_zip mode 2: ZIP (Deflate)"


class TestThumbnailWrite:
    """--generate-thumbnail is two magick calls -- the thumbnail, then page 0 of the source and
    the thumbnail together (v3.1.1; until then the main image went through a temp TIFF and was
    compressed twice) -- plus the main image alone when the thumbnail cannot be made or
    joined, in _write_with_thumbnail, which hands process_job a ThumbWrite. What process_job
    does with each of its fields: the [no thumb] fallback and the page count the gate then
    expects, the marker warning, and what a failure leaves behind (nothing: not the partial
    output, not the metadata container, not the thumbnail's temp file)."""

    @pytest.fixture
    def tmp(self, tmp_path, monkeypatch):
        """The folder of _write_with_thumbnail's temp file."""
        folder = tmp_path / "tmp 一時 [x]"
        folder.mkdir()
        counter = iter(range(100))
        monkeypatch.setattr(tw, "temp_file_path",
                            lambda suffix: str(folder / f"tw_{next(counter):016x}{suffix}"))
        return folder

    def in_place(self, tools, photo, *plan):
        """An in-place run (the output replaces the photo); the metadata container that
        FakeTools names exists, so a test can see whether it was removed."""
        tools.magick_plan = list(plan)
        self.container = Path(str(photo) + ".meta")
        self.container.write_bytes(b"MIE")
        return job(compress_run(*IN_PLACE, "--generate-thumbnail"), photo)

    def nothing_left(self, photo, tmp):
        return (leftovers(photo.parent) == [] and not self.container.exists()
                and os.listdir(tmp) == [])

    def test_the_thumbnail_is_written_and_two_pages_are_expected(self, tools, photo, tmp):
        r = self.in_place(tools, photo)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}"
        assert len(tools.magick_calls) == 2 and tools.thumb_expected == 2
        thumb, joined = tools.magick_calls
        page0 = f"{tw.magick_path_spec(str(photo))}[0]"
        assert thumb[1] == page0 and joined[1] == page0, \
            "both read page 0 of the SOURCE: no temp TIFF of the main image (v3.1.1)"
        assert sum(c.count("-compress") for c in tools.magick_calls) == 1, \
            "the main image is compressed once"
        assert tools.history_params == "compress_tiff_zip mode 2: ZIP (Deflate) + thumbnail page"
        assert tools.events.count("subfile") == 1, "the page markers go with the metadata"
        assert photo.read_bytes() == b"COMPRESSED" and self.nothing_left(photo, tmp)

    @pytest.mark.parametrize("plan", [("fail",), ("nofile",), ("ok", "fail")],
                             ids=["thumbnail-fails", "thumbnail-not-written", "joining-fails"])
    def test_a_failed_thumbnail_falls_back_to_the_main_image_alone(self, tools, photo, tmp, plan):
        """The fallback writes ONE page: the gate must expect one, or it refuses a good file
        (and with two expected it would accept a file that lost its thumbnail)."""
        r = self.in_place(tools, photo, *plan)
        assert r.result == f"OK (Uncompressed -> ZIP) [no thumb] | {photo.name}"
        assert tools.thumb_expected == 1
        assert tools.history_params == "compress_tiff_zip mode 2: ZIP (Deflate)", \
            "the history must not claim a thumbnail page"
        assert "subfile" not in tools.events, "one page: no marker to write"
        assert photo.read_bytes() == b"COMPRESSED" and self.nothing_left(photo, tmp)

    def test_a_failed_page_marker_is_a_warning_on_the_result_line(self, tools, photo, tmp):
        tools.subfile_restore = False
        r = self.in_place(tools, photo)
        assert r.result == f"WARN (exiftool failed, ZIP ok) [thumb marker failed] | {photo.name}"
        assert photo.read_bytes() == b"COMPRESSED" and self.nothing_left(photo, tmp)

    @pytest.mark.parametrize("plan", [("fail", "fail"), ("ok", "fail", "fail")],
                             ids=["no-thumbnail", "joining-fails"])
    def test_a_failed_main_image_leaves_nothing(self, tools, photo, tmp, plan):
        r = self.in_place(tools, photo, *plan)
        assert r.result == f"ERROR (magick compress) | {photo.name} | magick: boom"
        assert r.final_dst is None
        assert photo.read_bytes() == b"ORIGINAL" and self.nothing_left(photo, tmp)
        assert "replace" not in tools.events and "exif" not in tools.events

    def test_a_write_that_dies_half_way_drops_the_partial_output(self, tools, photo, tmp):
        """A full disk during the write of the main image alone: the half-written temp
        sibling must go, or the next run finds a leftover -- and in a copy mode a file that
        says "exists"."""
        r = self.in_place(tools, photo, "ok", "half", "half")
        assert r.result == f"ERROR (magick compress) | {photo.name} | magick: boom"
        assert r.final_dst is None
        assert photo.read_bytes() == b"ORIGINAL" and self.nothing_left(photo, tmp)

    def test_a_write_that_dies_half_way_drops_the_partial_output_of_a_copy_mode(
            self, tools, photo, tmp, tmp_path):
        tools.magick_plan = ["fail", "half"]
        out = tmp_path / "out [x]" / photo.name
        out.parent.mkdir()
        r = job(compress_run("--mode", "1", "--generate-thumbnail"), photo, write_dst=out, final_dst=out)
        assert r.result.startswith("ERROR (magick compress)")
        assert not out.exists(), "the half-written output would be a SKIP (exists) on the next run"
        assert os.listdir(tmp) == []

    def test_success_without_a_file_is_an_error_that_names_the_destination(self, tools, photo, tmp):
        r = self.in_place(tools, photo, "ok", "nofile")
        assert r.result.startswith(f"ERROR (magick reported success but wrote no file) | {photo.name} | expected: ")
        assert r.final_dst == str(photo)
        assert photo.read_bytes() == b"ORIGINAL" and self.nothing_left(photo, tmp)
        assert "replace" not in tools.events


class TestNothingOfAJobIsLeftBehind:
    """v3.1 (O6, O8): what a job made for itself -- the metadata container, the output it
    was writing -- is gone when the job ends in an error, whatever the error. Until v3.0.0
    a staged file refused by the page gate stayed in --staging-dir, and an exception nobody
    expected left the temp sibling and the container next to the photo."""

    STAGED = "abcd1234_0123456789ab_p.tif"

    def start(self, shape, photo, tmp_path):
        """(the job's arguments, the output file it writes) for one of the four ways a job
        writes: in place (temp sibling), staged, straight to its destination, modes 0/9."""
        if shape == "in-place":
            return (compress_run(*IN_PLACE), photo), {}, None
        if shape == "staged":
            stg = tmp_path / "stg 一時 [x]"
            stg.mkdir()
            out = tmp_path / "ZIP [x]" / photo.name
            return (compress_run("--mode", "1", "--staging-dir", str(stg)), photo), \
                dict(write_dst=stg / self.STAGED, final_dst=out), stg / self.STAGED
        if shape == "destination":
            out = tmp_path / "ZIP [x]" / photo.name
            out.parent.mkdir()
            return (compress_run("--mode", "1"), photo), dict(write_dst=out, final_dst=out), out
        st = os.stat(photo)
        sibling = Path(str(photo) + ".abcd1234_0123456789ab.tif")
        return (compress_run("--mode", "9"), photo), dict(
            write_dst=sibling, final_dst=photo, comp="Uncompressed", safe_checked=True,
            keep_dir=str(photo.parent / "OLD_TIFFs"), src_length=st.st_size,
            src_mtime_ns=st.st_mtime_ns), sibling

    @pytest.mark.parametrize("shape, step", [
        ("in-place", "tiff_sample_layout_kept"), ("in-place", "subfile_marker_args"),
        ("in-place", "finish_written_tiff"), ("in-place", "zip_integrity"),
        ("in-place", "pixel_identical"),
        ("staged", "tiff_sample_layout_kept"), ("staged", "finish_written_tiff"),
        ("staged", "tiff_page_count"),
        ("destination", "tiff_sample_layout_kept"), ("destination", "finish_written_tiff"),
        ("modes-0-9", "tiff_sample_layout_kept"), ("modes-0-9", "finish_written_tiff"),
        ("modes-0-9", "zip_integrity"),
    ])
    def test_an_unexpected_exception_leaves_nothing(self, tools, photo, tmp_path, monkeypatch,
                                                    shape, step):
        answer = getattr(tw, step)

        def boom(*a, **k):
            # the page count is also asked of the SOURCE before anything is made: that one
            # answers, the one of the output explodes
            if step == "tiff_page_count" and str(a[0]) == str(photo):
                return answer(*a, **k)
            raise RuntimeError(f"{step} exploded")
        monkeypatch.setattr(tw, step, boom)
        container = Path(str(photo) + ".meta")      # the name FakeTools gives it
        container.write_bytes(b"MIE")
        args, extra, output = self.start(shape, photo, tmp_path)
        with pytest.raises(RuntimeError, match="exploded"):
            job(*args, **extra)
        assert photo.read_bytes() == b"ORIGINAL" and "replace" not in tools.events
        assert not container.exists(), "the metadata container stayed"
        assert leftovers(photo.parent) == [], "the temp sibling stayed"
        assert output is None or not output.exists(), f"the output stayed: {output}"
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    @pytest.mark.parametrize("error", [RuntimeError, KeyboardInterrupt], ids=["error", "ctrl-c"])
    @pytest.mark.parametrize("shape", ["in-place", "staged", "destination", "modes-0-9"])
    def test_a_write_that_dies_half_way_leaves_nothing(self, tools, photo, tmp_path, monkeypatch, shape,
                                                       error):
        """The exception comes out of the write itself, with half a file on disk. Ctrl+C too
        (review V2): in the sequential lane it is raised inside the job."""
        def half_then_dies(args):
            out = str(args[-1]).replace("%%", "%")
            with open(out, "wb") as fh:
                fh.write(b"HALF")
            raise error("magick died")
        monkeypatch.setattr(tw, "magick_run", half_then_dies)
        container = Path(str(photo) + ".meta")
        container.write_bytes(b"MIE")
        args, extra, output = self.start(shape, photo, tmp_path)
        with pytest.raises(error, match="magick died"):
            job(*args, **extra)
        assert photo.read_bytes() == b"ORIGINAL" and not container.exists()
        assert leftovers(photo.parent) == [] and (output is None or not output.exists())
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_an_output_of_an_earlier_run_is_not_this_jobs_before_it_is_written(self, tools, photo,
                                                                              tmp_path):
        """--overwrite in a copy mode: until magick has written, the file at the destination
        is the EARLIER run's output. A failure before the write must not delete it."""
        out = tmp_path / "ZIP [x]" / photo.name
        out.parent.mkdir()
        out.write_bytes(b"EARLIER OUTPUT")
        container = Path(str(photo) + ".meta")
        container.write_bytes(b"MIE")
        tools.magick_plan = [RuntimeError("magick could not start")]
        with pytest.raises(RuntimeError):
            job(compress_run("--mode", "1", "--overwrite"), photo, write_dst=out, final_dst=out)
        assert out.read_bytes() == b"EARLIER OUTPUT" and not container.exists()

    def test_once_written_over_the_earlier_output_is_this_jobs(self, tools, photo, tmp_path, monkeypatch):
        """--overwrite, and the failure comes AFTER magick wrote: what magick wrote is this
        job's output, with nothing verified and maybe no metadata, and it goes. Since audit
        round 35 (F1-1-05) magick writes it to a temp sibling, so the earlier output at the
        destination is still there, untouched."""
        out = tmp_path / "ZIP [x]" / photo.name
        out.parent.mkdir()
        out.write_bytes(b"EARLIER OUTPUT")

        def boom(*a, **k):
            raise RuntimeError("history exploded")
        monkeypatch.setattr(tw, "finish_written_tiff", boom)
        with pytest.raises(RuntimeError):
            job(compress_run("--mode", "1", "--overwrite"), photo, write_dst=out, final_dst=out)
        assert out.read_bytes() == b"EARLIER OUTPUT" and photo.read_bytes() == b"ORIGINAL"
        assert leftovers(out.parent) == []

    @pytest.mark.parametrize("mode", ["1", "3", "5", "7"])
    def test_a_staged_file_the_page_gate_refused_does_not_stay_in_staging(self, tools, photo, tmp_path,
                                                                         monkeypatch, mode):
        counts = {str(photo): 2}
        monkeypatch.setattr(tw, "tiff_page_count",
                            lambda p, t=30: tw.PageCount(True, counts.get(str(p), 1), ""))
        monkeypatch.setattr(tw, "tiff_has_only_subfile_pages", lambda *a, **k: True)
        stg = tmp_path / "stg 一時 [x]"
        stg.mkdir()
        out = tmp_path / "ZIP [x]" / photo.name
        r = job(compress_run("--mode", mode, "--staging-dir", str(stg)), photo,
                write_dst=stg / self.STAGED, final_dst=out)
        assert r.result == f"ERROR (page count shrink) | {photo.name} | 2 -> 1 pages"
        assert os.listdir(stg) == [] and r.staging_name is None
        assert photo.read_bytes() == b"ORIGINAL" and not out.exists()

    def test_a_good_staged_file_stays_for_the_caller_to_move(self, tools, photo, tmp_path):
        """The other side of the rule: success hands the file over, nothing is cleaned."""
        stg = tmp_path / "stg 一時 [x]"
        stg.mkdir()
        r = job(compress_run("--mode", "1", "--staging-dir", str(stg)), photo,
                write_dst=stg / self.STAGED, final_dst=tmp_path / "ZIP [x]" / photo.name)
        assert r.result.startswith("OK (") and r.staging_name == self.STAGED
        assert (stg / self.STAGED).read_bytes() == b"COMPRESSED"


class TestKeepOriginal:
    """Modes 0/9, round 26: the original leaves its place only after the copy is next to
    it, and comes back when the swap fails."""

    def _setup(self, tmp_path):
        d = tmp_path / "d"
        d.mkdir()
        src = d / "p.tif"
        src.write_bytes(b"ORIGINAL")
        written = d / "p.tif.abcd1234_0123456789ab.tif"
        written.write_bytes(b"COMPRESSED")
        st = os.stat(src)
        return d, src, written, st

    def test_lands_the_copy_then_archives(self, tmp_path):
        d, src, written, st = self._setup(tmp_path)
        run = compress_run("--mode", "9")
        err = cz.complete_keep_original(run, str(written), str(src), str(src), str(d / "OLD_TIFFs"),
                                        st.st_size, st.st_mtime_ns)
        assert err is None
        assert src.read_bytes() == b"COMPRESSED"
        assert (d / "OLD_TIFFs" / "p.tif").read_bytes() == b"ORIGINAL"
        assert leftovers(d) == [] and run.moved_originals == []

    def test_an_original_edited_during_the_run_is_not_archived(self, tmp_path):
        d, src, written, st = self._setup(tmp_path)
        src.write_bytes(b"EDITED MEANWHILE")
        err = cz.complete_keep_original(compress_run("--mode", "9"), str(written), str(src), str(src),
                                        str(d / "OLD_TIFFs"), st.st_size, st.st_mtime_ns)
        assert err == cz.SOURCE_CHANGED, err
        assert leftovers(d) == [], "the copy of the old version goes"
        assert src.read_bytes() == b"EDITED MEANWHILE"
        assert not (d / "OLD_TIFFs").exists()

    def test_a_failed_swap_puts_the_original_back(self, tmp_path, monkeypatch):
        d, src, written, st = self._setup(tmp_path)
        real = tw.move_file_to_empty
        calls = []

        def failing(a, b):
            calls.append((a, b))
            if len(calls) == 2:       # 1: written -> temp sibling; 2: temp sibling -> final
                raise OSError("locked")
            return real(a, b)
        # both renames of modes 0/9 never replace (audit round 42)
        monkeypatch.setattr(tw, "move_file_to_empty", failing)
        run = compress_run("--mode", "9")
        err = cz.complete_keep_original(run, str(written), str(src), str(src), str(d / "OLD_TIFFs"),
                                        st.st_size, st.st_mtime_ns)
        assert err and err.endswith("original restored"), err
        assert src.read_bytes() == b"ORIGINAL"
        assert not (d / "OLD_TIFFs" / "p.tif").exists()
        assert run.moved_originals == []

    def test_an_existing_backup_is_never_overwritten(self, tmp_path):
        d, src, written, st = self._setup(tmp_path)
        (d / "OLD_TIFFs").mkdir()
        (d / "OLD_TIFFs" / "p.tif").write_bytes(b"EARLIER BACKUP")
        err = cz.complete_keep_original(compress_run("--mode", "9"), str(written), str(src), str(src),
                                        str(d / "OLD_TIFFs"), st.st_size, st.st_mtime_ns)
        assert err is None
        names = sorted(os.listdir(d / "OLD_TIFFs"))
        assert len(names) == 2 and (d / "OLD_TIFFs" / "p.tif").read_bytes() == b"EARLIER BACKUP"

    def test_interrupt_puts_back_an_original_whose_copy_never_landed(self, tmp_path, monkeypatch):
        """Round 16: Ctrl+C between the archive and the swap (step 4 never ran: its temp
        sibling is still there) -> the original goes back to its free name."""
        d, src, written, st = self._setup(tmp_path)
        (d / "OLD_TIFFs").mkdir()
        backup = d / "OLD_TIFFs" / "p.tif"
        os.rename(src, backup)
        tmp = d / "p.tif.abcdef12_0123456789ab.tif"
        tmp.write_bytes(b"VERIFIED COPY")
        run = compress_run("--mode", "9")
        run.moved_originals.append({"backup": str(backup), "original": str(src),
                                    "final_dst": str(src), "tmp": str(tmp)})
        run.temp_files.update({str(written), str(tmp)})
        cz.cleanup_after_stop(run)
        assert src.read_bytes() == b"ORIGINAL"
        assert not backup.exists() and not written.exists() and not tmp.exists()

    def test_interrupt_never_deletes_what_is_at_the_originals_name(self, tmp_path, monkeypatch):
        """Round 16 deleted a 'partial output' there first; since round 42 step 4 is one rename
        that never replaces, so a file there before it ran is somebody else's (audit round 49,
        round 42's m4): kept, and the original stays in OLD_TIFFs, said by name."""
        d, src, written, st = self._setup(tmp_path)
        (d / "OLD_TIFFs").mkdir()
        backup = d / "OLD_TIFFs" / "p.tif"
        os.rename(src, backup)
        tmp = d / "p.tif.abcdef12_0123456789ab.tif"
        tmp.write_bytes(b"VERIFIED COPY")
        run = compress_run("--mode", "9")
        run.moved_originals.append({"backup": str(backup), "original": str(src),
                                    "final_dst": str(src), "tmp": str(tmp)})
        src.write_bytes(b"ANOTHER PROGRAM'S FILE")
        monkeypatch.setattr(tw, "zip_integrity", lambda *a, **k: False)
        cz.cleanup_after_stop(run)
        assert src.read_bytes() == b"ANOTHER PROGRAM'S FILE"
        assert backup.read_bytes() == b"ORIGINAL"

    def test_interrupt_keeps_an_archived_original_whose_copy_is_good(self, tmp_path, monkeypatch):
        """Step 4 ran (its temp sibling is gone): the copy stays, the original in OLD_TIFFs."""
        d, src, written, st = self._setup(tmp_path)
        (d / "OLD_TIFFs").mkdir()
        backup = d / "OLD_TIFFs" / "p.tif"
        os.rename(src, backup)
        src.write_bytes(b"GOOD COPY")
        run = compress_run("--mode", "9")
        run.moved_originals.append({"backup": str(backup), "original": str(src), "final_dst": str(src),
                                    "tmp": str(d / "p.tif.abcdef12_0123456789ab.tif")})
        monkeypatch.setattr(tw, "zip_integrity", lambda *a, **k: True)
        cz.cleanup_after_stop(run)
        assert src.read_bytes() == b"GOOD COPY" and backup.read_bytes() == b"ORIGINAL"
        assert run.moved_originals == []


# ---------------------------------------------------------------------------
# compress --recompress-zip, the kept date, --include-folders (v3.2)
# ---------------------------------------------------------------------------

SMALLER = b"Z"                          # a recompression that pays (the photo is 8 bytes)
LARGER = b"RECOMPRESSED BUT LARGER"     # one that does not
OLD_NS = 1_700_000_000 * 10 ** 9        # a modification time the photo had (NTFS keeps 100 ns)


def recompress_run(*argv):
    return compress_run(*argv, "--recompress-zip")


#: compress's own --zip-level default, read from its table (never a literal)
ZIP_LEVEL = next(p.default for p in cz.PARAMS if p.name == "zip_level")


class TestRecompressZip:
    """--recompress-zip rewrites a TIFF compressed with Deflate WITHOUT a predictor (Capture
    One's exports: zlib level 6, no predictor) and keeps the new file only when it is smaller:
    the predictor makes some images LARGER (+39 % on one Capture One export, measured
    15/11/2026). Everything else about an already compressed file stays as it was."""

    def test_off_a_zip_file_is_skipped_as_before(self, tools, photo):
        tools.comp = "Deflate"
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"SKIP (Deflate) | {photo.name}"
        assert tools.magick_calls == [] and "predictor" not in tools.events

    def test_a_zip_file_without_a_predictor_goes_the_way_of_an_uncompressed_one(self, tools, photo):
        tools.comp, tools.magick_data = "Deflate", SMALLER
        r = job(recompress_run(*IN_PLACE), photo)
        assert r.result.startswith("OK (Deflate -> ZIP, recompressed: 0.0 MB -> 0.0 MB, -87.5%)"), r.result
        assert photo.read_bytes() == SMALLER
        assert (r.size_before, r.size_after, r.no_gain) == (8, 1, False)
        ev = tools.events
        assert (ev.index("predictor") < ev.index("magick") < ev.index("history")
                < ev.index("integrity") < ev.index("pixels") < ev.index("replace")), ev
        assert tools.history_params == ("compress_tiff_zip mode 2: ZIP (Deflate) - recompressed "
                                        "with predictor - zipcheck 1 predictor 2")

    @pytest.mark.parametrize("thumb", [False, True], ids=["plain", "thumbnail"])
    def test_the_history_entry_has_no_struct_character(self, tools, photo, thumb):
        """exiftool's struct syntax splits a value at , { } [ ] |: the first draft wrote
        "ZIP (Deflate), recompressed ..." and the file's History said "ZIP (Deflate)" -- with
        no warning (caught by the end-to-end test)."""
        tools.comp, tools.magick_data = "Deflate", SMALLER
        argv = (*IN_PLACE, "--generate-thumbnail") if thumb else IN_PLACE
        r = job(recompress_run(*argv), photo)
        assert r.result.startswith("OK "), r.result
        assert "recompressed with predictor" in tools.history_params
        assert not set(",{}[]|") & set(tools.history_params), tools.history_params

    @pytest.mark.parametrize("comp,facts,extra", [
        ("Adobe Deflate", tw.RecompressFacts("2", "16 16 16", "2"), ()),     # has a predictor
        ("Adobe Deflate", tw.RecompressFacts("3", "32 32 32", "2"), ()),     # floating point
        ("Deflate", tw.RecompressFacts("-", "1", "1"), ()),                  # 1 bit
        ("Deflate", tw.RecompressFacts("-", "8", "3"), ()),                  # palette
        ("LZW", tw.RecompressFacts("-", "16 16 16", "2"), ("--skip-lzw-as-compressed",)),
        # round 37 checker: the layout gate now refuses another format AFTER the write, an
        # ERROR on every run of a preset -- a signed or float sample is never a candidate
        ("Adobe Deflate", tw.RecompressFacts("-", "16", "1", sample_format="2"), ()),
        ("Deflate", tw.RecompressFacts("-", "16 16 16", "2", sample_format="3 3 3"), ()),
        ("Deflate", tw.RecompressFacts("-", "8 8 8", "2", sample_format="1 2 1"), ()),
    ], ids=["predictor", "float", "1bit", "palette", "lzw", "int16", "float16", "mixed"])
    def test_anything_else_stays_the_skip_of_today(self, tools, photo, comp, facts, extra):
        tools.comp, tools.facts, tools.magick_data = comp, facts, SMALLER
        r = job(recompress_run(*IN_PLACE, *extra), photo)
        assert r.result == f"SKIP ({comp}) | {photo.name}"
        assert tools.magick_calls == [] and photo.read_bytes() == b"ORIGINAL"

    def test_a_predictor_that_cannot_be_read_is_an_error_and_nothing_is_written(self, tools, photo):
        tools.comp, tools.facts = "Deflate", None
        r = job(recompress_run(*IN_PLACE), photo)
        assert r.result == f"ERROR (exiftool check) | {photo.name} | cannot read the predictor"
        assert tools.magick_calls == [] and photo.read_bytes() == b"ORIGINAL"

    @pytest.mark.parametrize("refusal", ["alpha", "layout", "thumbnail"])
    def test_a_candidate_nothing_can_rewrite_is_the_skip_it_was_not_an_error(self, tools, photo, refusal):
        """Review of v3.2: an RGBA scan with associated alpha that is not opaque, saved as ZIP
        without a predictor, was `SKIP (Adobe Deflate)` without the option and an ERROR -- exit 1,
        every run of a preset -- with it. The file is fine as it is: the SKIP it always was, with
        the reason. A file that HAS to be compressed keeps today's ERROR, word for word."""
        extra = ()
        if refusal == "alpha":
            tools.alpha_ok = False
            why = "associated alpha that is not opaque"
            # audit round 34: a SKIP for an uncompressed file too (nothing is wrong with it)
            error = (f"SKIP (not rewritten - associated alpha that is not opaque: ImageMagick "
                     f"would change it) | {photo.name}")
        elif refusal == "layout":
            tools.layout = None
            why = "sample layout unreadable"
            error = f"ERROR (sample layout unreadable) | {photo.name}"
        else:
            tools.thumb_safe = tw.ThumbSafe(False, 2, "would drop 1 extra page(s)")
            extra = ("--generate-thumbnail",)
            why = "--generate-thumbnail refused, would drop 1 extra page(s)"
            error = f"ERROR (--generate-thumbnail refused) | {photo.name} | would drop 1 extra page(s)"
        tools.comp = "Deflate"
        r = job(recompress_run(*IN_PLACE, *extra), photo)
        assert r.result == f"SKIP (Deflate: not rewritten - {why}) | {photo.name}", r.result
        assert tw.result_kind(r.result) is tw.Kind.SKIP and not r.no_gain
        assert tools.magick_calls == [] and photo.read_bytes() == b"ORIGINAL"
        # an uncompressed file: the ERROR of today
        tools.comp = "Uncompressed"
        r = job(compress_run(*IN_PLACE, *extra), photo)
        assert r.result == error, r.result

    @pytest.mark.parametrize("argv", [IN_PLACE, ("--mode", "9")], ids=["in-place", "mode9"])
    def test_a_rewrite_that_is_not_smaller_is_dropped_before_any_gate(self, tools, photo, argv):
        tools.comp, tools.magick_data = "Deflate", LARGER
        r = job(recompress_run(*argv), photo)
        assert r.result == (f"SKIP (no gain: 0.0 MB -> 0.0 MB, +187.5% - original kept) | "
                            f"{photo.name}"), r.result
        assert r.no_gain and r.staging_name is None and r.size_before is None
        assert photo.read_bytes() == b"ORIGINAL" and leftovers(photo.parent) == []
        for gate in ("integrity", "pixels", "replace"):
            assert gate not in tools.events, f"{gate} ran for a file that is not kept"

    def test_the_minimum_saving_is_the_option(self, tools, photo):
        tools.comp, tools.magick_data = "Deflate", b"1234567"     # 7 of 8 bytes: -12.5 %
        r = job(recompress_run(*IN_PLACE, "--recompress-min-saving", "20"), photo)
        assert r.result.startswith("SKIP (no gain: ") and photo.read_bytes() == b"ORIGINAL"
        r = job(recompress_run(*IN_PLACE, "--recompress-min-saving", "10"), photo)
        assert r.result.startswith("OK (Deflate -> ZIP, recompressed: ") and photo.read_bytes() == b"1234567"
        # the same size is no gain, even with no minimum
        tools.magick_data = b"12345678"
        photo.write_bytes(b"ORIGINAL")
        r = job(recompress_run(*IN_PLACE, "--recompress-min-saving", "0"), photo)
        assert r.result.startswith("SKIP (no gain: ") and photo.read_bytes() == b"ORIGINAL"

    def test_the_dry_run_says_which_files_it_would_recompress(self, tools, photo):
        tools.comp = "Deflate"
        r = job(recompress_run(*IN_PLACE, "--dry-run"), photo)
        assert r.result == f"DRY (Deflate -> ZIP, recompress) | {photo.name}"
        assert tools.magick_calls == []

    def test_modes_0_9_never_land_the_output_of_a_skip(self, tools, photo, monkeypatch):
        """A no-gain SKIP drops the output it wrote. When the drop fails, the leftover must not
        be taken for a written file: until v3.2 only an ERROR kept an output from landing, and
        mode 9 would have archived the original and put the LARGER file in its place."""
        tools.comp, tools.magick_data = "Deflate", LARGER
        monkeypatch.setattr(tw, "remove_quietly", lambda path: None)
        run = recompress_run("--mode", "9")
        f = tw.FoundFile(str(photo), photo.name, str(photo.parent), 8, os.stat(photo).st_mtime_ns)
        t = cz._keep_original_job(run, f, str(photo), str(photo), "Deflate",
                                  {str(photo).lower(): "Deflate"})
        assert t is not None and t.keep_dir
        outcome = cz._run_group(run, [t], 1, {})
        assert outcome.results[0][1].result.startswith("SKIP (no gain: ")
        assert os.path.exists(t.write_dst), "the drop was sabotaged: the leftover is there"
        cz._archive_originals(run, [t], outcome)
        assert photo.read_bytes() == b"ORIGINAL"
        assert not (photo.parent / "OLD_TIFFs").exists(), "the original was archived for a SKIP"

    def test_a_landed_recompression_is_counted_and_a_failed_landing_is_not(self, tools, photo, tmp_path):
        tools.comp, tools.magick_data = "Deflate", SMALLER
        stg = tmp_path / "stg"
        stg.mkdir()
        run = recompress_run("--mode", "8", "--staging-dir", str(stg))
        t = cz.Job(src=str(photo), write_dst=str(stg / tw.staged_name(run.run_id, photo.name)),
                   final_dst=str(photo), name=photo.name)
        outcome = cz._run_group(run, [t], 1, {})
        assert run.recompressed == {str(photo).lower(): (8, 1)}
        cz._move_staged(run, [t], str(photo.parent), outcome)
        assert photo.read_bytes() == SMALLER and run.recompressed == {str(photo).lower(): (8, 1)}
        run.summary()
        assert ("INFO", "Recompressed: 1 file(s), 0.0 MB -> 0.0 MB (0.0 MB saved, -87.5%)") in run.log.lines
        # the same once more, but the landing fails: not counted
        photo.write_bytes(b"ORIGINAL")
        again = recompress_run("--mode", "8", "--staging-dir", str(stg))
        t = cz.Job(src=str(photo), write_dst=str(stg / tw.staged_name(again.run_id, photo.name)),
                   final_dst=str(photo), name=photo.name)
        outcome = cz._run_group(again, [t], 1, {})
        os.remove(t.write_dst)
        cz._move_staged(again, [t], str(photo.parent), outcome)
        assert again.recompressed == {} and photo.read_bytes() == b"ORIGINAL"


class TestTheDateIsKept:
    """A file that takes its original's place keeps the original's modification time (owner's
    decision, 15/11/2026): jxl-photo's smart sync re-encodes every master whose TIFF looks newer
    -- ~4 000 masters and every copy made from them, for identical pixels. In every mode that
    replaces the original, for a recompression and an ordinary compression alike."""

    @pytest.mark.parametrize("recompress", [False, True], ids=["compress", "recompress"])
    def test_an_in_place_write_keeps_the_date(self, tools, photo, recompress):
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        tools.magick_data = SMALLER
        if recompress:
            tools.comp = "Deflate"
        r = job((recompress_run if recompress else compress_run)(*IN_PLACE), photo)
        assert r.result.startswith("OK ") and "[date not kept]" not in r.result, r.result
        assert photo.read_bytes() == SMALLER and os.stat(photo).st_mtime_ns == OLD_NS

    def test_mode8_lands_the_staged_file_with_the_date(self, tools, photo, tmp_path):
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        stg = tmp_path / "stg"
        stg.mkdir()
        run = compress_run("--mode", "8", "--staging-dir", str(stg))
        tools.magick_data = SMALLER
        t = cz.Job(src=str(photo), write_dst=str(stg / tw.staged_name(run.run_id, photo.name)),
                   final_dst=str(photo), name=photo.name)
        outcome = cz._run_group(run, [t], 1, {})
        cz._move_staged(run, [t], str(photo.parent), outcome)
        assert photo.read_bytes() == SMALLER and os.stat(photo).st_mtime_ns == OLD_NS

    def test_mode9_lands_the_copy_with_the_date_and_archives_the_original(self, tools, photo):
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        tools.magick_data = SMALLER
        run = compress_run("--mode", "9")
        f = tw.FoundFile(str(photo), photo.name, str(photo.parent), 8, OLD_NS)
        t = cz._keep_original_job(run, f, str(photo), str(photo), "Uncompressed",
                                  {str(photo).lower(): "Uncompressed"})
        outcome = cz._run_group(run, [t], 1, {})
        cz._archive_originals(run, [t], outcome)
        backup = photo.parent / "OLD_TIFFs" / photo.name
        assert photo.read_bytes() == SMALLER and backup.read_bytes() == b"ORIGINAL"
        assert os.stat(photo).st_mtime_ns == OLD_NS == os.stat(backup).st_mtime_ns

    def test_mode8_across_volumes_lands_the_copy_with_the_date(self, tools, photo, tmp_path, monkeypatch):
        """The preset stages on another drive (E:, the photos on G:): the landing copies the
        staged file next to the original (shutil.copy2) and renames it. The copy must carry the
        date; a plain copy would not (review of v3.2: no test went through this path)."""
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        stg = tmp_path / "stg"
        stg.mkdir()
        other_volume(monkeypatch)
        run = compress_run("--mode", "8", "--staging-dir", str(stg))
        tools.magick_data = SMALLER
        t = cz.Job(src=str(photo), write_dst=str(stg / tw.staged_name(run.run_id, photo.name)),
                   final_dst=str(photo), name=photo.name)
        outcome = cz._run_group(run, [t], 1, {})
        cz._move_staged(run, [t], str(photo.parent), outcome)
        assert photo.read_bytes() == SMALLER and os.stat(photo).st_mtime_ns == OLD_NS
        assert os.listdir(stg) == [], "the staged file was removed after the copy"

    def test_mode0_lands_the_copy_with_the_date_and_archives_the_original(self, tools, photo):
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        tools.magick_data = SMALLER
        run = compress_run("--mode", "0")
        f = tw.FoundFile(str(photo), photo.name, str(photo.parent), 8, OLD_NS)
        t = cz._keep_original_job(run, f, str(photo), str(photo), "Uncompressed",
                                  {str(photo).lower(): "Uncompressed"})
        outcome = cz._run_group(run, [t], 1, {})
        cz._archive_originals(run, [t], outcome)
        backup = photo.parent / "OLD_TIFFs" / photo.name
        assert photo.read_bytes() == SMALLER and backup.read_bytes() == b"ORIGINAL"
        assert os.stat(photo).st_mtime_ns == OLD_NS == os.stat(backup).st_mtime_ns

    def test_a_copy_written_elsewhere_gets_a_date_of_its_own(self, tools, photo, tmp_path):
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        out = tmp_path / "ZIP" / photo.name
        out.parent.mkdir()
        r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        assert r.result.startswith("OK "), r.result
        assert os.stat(out).st_mtime_ns != OLD_NS and photo.read_bytes() == b"ORIGINAL"

    def test_a_date_that_cannot_be_set_is_said_and_the_file_is_kept(self, tools, photo, monkeypatch):
        def denied(*a, **k):
            raise OSError("denied")
        monkeypatch.setattr(cz.os, "utime", denied)
        tools.magick_data = SMALLER
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"OK (Uncompressed -> ZIP) [date not kept] | {photo.name}"
        assert photo.read_bytes() == SMALLER


class TestNoGainMemory:
    """--recompress-zip remembers the files it rewrote and did not keep, so the next run of a
    preset does not read and rewrite them again: path + size + write time, in the user profile
    (TIFFWORKFLOW_NO_GAIN names another file, blank = off)."""

    def _memory(self, tmp_path, monkeypatch):
        mem = tmp_path / "mem 伊豆沼 [x]" / "no gain 50%.json"
        monkeypatch.setenv(cz.NO_GAIN_ENV, str(mem))
        return mem

    def test_a_file_that_did_not_shrink_is_not_read_again(self, tools, photo, tmp_path, monkeypatch):
        mem = self._memory(tmp_path, monkeypatch)
        tools.comp, tools.magick_data = "Deflate", LARGER
        run = recompress_run(*IN_PLACE)
        run.no_gain = cz.NoGainMemory.open(run.log, run.opt["zip_level"])
        t = cz.Job(src=str(photo), write_dst=str(photo), final_dst=str(photo), name=photo.name)
        outcome = cz._run_group(run, [t], 1, {})
        assert outcome.results[0][1].no_gain
        assert not mem.exists(), "saved once, at the end of the run"
        run.no_gain.save()
        files = json.loads(mem.read_text(encoding="utf-8"))["files"]
        assert list(files) == [str(photo).lower()]
        assert files[str(photo).lower()]["size"] == 8
        # the next run knows it and starts no magick for it
        tools.magick_calls.clear()
        again = recompress_run(*IN_PLACE)
        again.no_gain = cz.NoGainMemory.open(again.log, again.opt["zip_level"])
        r = job(again, photo)
        assert r.result.startswith("SKIP (no gain on ") and \
            r.result.endswith(f" - not tried again) | {photo.name}"), r.result
        assert tools.magick_calls == []
        # ...the same in the plan of modes 0/9
        nine = recompress_run("--mode", "9")
        nine.no_gain = cz.NoGainMemory.open(nine.log, nine.opt["zip_level"])
        f = tw.FoundFile(str(photo), photo.name, str(photo.parent), 8, os.stat(photo).st_mtime_ns)
        assert cz._keep_original_job(nine, f, str(photo), str(photo), "Deflate",
                                     {str(photo).lower(): "Deflate"}) is None
        assert tools.magick_calls == []
        # a file that changed since is tried again
        os.utime(photo, ns=(OLD_NS, OLD_NS))
        r = job(again, photo)
        assert r.result.startswith("SKIP (no gain: ") and tools.magick_calls, r.result

    def test_the_zip_level_counts(self, tools, photo, tmp_path, monkeypatch):
        """Review of v3.3.0 (S5): a file that did not shrink at --zip-level 3 was never tried
        again at 9. It is now remembered per level; a v3.2 entry (no levels) counts at 7, what
        v3.2 wrote; a level found no gain again is added to the entry, not put in its place."""
        mem = self._memory(tmp_path, monkeypatch)
        tools.comp, tools.magick_data = "Deflate", LARGER
        three = recompress_run(*IN_PLACE, "--zip-level", "3")
        three.no_gain = cz.NoGainMemory.open(three.log, three.opt["zip_level"])
        t = cz.Job(src=str(photo), write_dst=str(photo), final_dst=str(photo), name=photo.name)
        assert cz._run_group(three, [t], 1, {}).results[0][1].no_gain
        three.no_gain.save()
        entry = json.loads(mem.read_text(encoding="utf-8"))["files"][str(photo).lower()]
        assert entry["zip_levels"] == [3]
        # level 3 again: remembered, no magick
        tools.magick_calls.clear()
        again = recompress_run(*IN_PLACE, "--zip-level", "3")
        again.no_gain = cz.NoGainMemory.open(again.log, again.opt["zip_level"])
        r = job(again, photo)
        assert r.result.startswith("SKIP (no gain on ") and " at ZIP level 3 - " in r.result
        assert tools.magick_calls == []
        # level 9: tried again; no gain there too -> both levels remembered
        nine = recompress_run(*IN_PLACE, "--zip-level", "9")
        nine.no_gain = cz.NoGainMemory.open(nine.log, nine.opt["zip_level"])
        assert cz._run_group(nine, [t], 1, {}).results[0][1].no_gain and tools.magick_calls
        nine.no_gain.save()
        entry = json.loads(mem.read_text(encoding="utf-8"))["files"][str(photo).lower()]
        assert entry["zip_levels"] == [3, 9]

    def test_a_memory_of_v32_still_counts_at_level_7(self, tools, photo, tmp_path, monkeypatch):
        mem = self._memory(tmp_path, monkeypatch)
        mem.parent.mkdir()
        st = os.stat(photo)
        mem.write_text(json.dumps({"version": 1, "files": {str(photo).lower(): {
            "size": st.st_size, "mtime_ns": st.st_mtime_ns, "date": "2026-11-15",
            "release": "3.2.0"}}}), encoding="utf-8")
        assert cz.NoGainMemory.V32_LEVEL == 7
        assert cz.NoGainMemory.open(NoLog(), 7).remembered(str(photo)) == "2026-11-15"
        assert cz.NoGainMemory.open(NoLog(), 1).remembered(str(photo)) is None
        one = cz.NoGainMemory.open(NoLog(), 1)
        one.record(str(photo))
        one.save()
        entry = json.loads(mem.read_text(encoding="utf-8"))["files"][str(photo).lower()]
        assert entry["zip_levels"] == [1, 7]

    def test_a_save_keeps_what_another_run_saved_meanwhile(self, tools, photo, tmp_path, monkeypatch):
        mem = self._memory(tmp_path, monkeypatch)
        first = cz.NoGainMemory.open(NoLog(), ZIP_LEVEL)
        second = cz.NoGainMemory.open(NoLog(), ZIP_LEVEL)
        other = photo.parent / "other.tif"
        other.write_bytes(b"OTHER")
        first.record(str(photo))
        second.record(str(other))
        first.save()
        second.save()
        assert sorted(json.loads(mem.read_text(encoding="utf-8"))["files"]) == \
            sorted([str(photo).lower(), str(other).lower()])

    def test_a_dry_run_reads_the_memory_and_never_writes_it(self, tools, photo, tmp_path, monkeypatch):
        mem = self._memory(tmp_path, monkeypatch)
        tools.comp = "Deflate"
        run = recompress_run(*IN_PLACE, "--dry-run")
        run.no_gain = cz.NoGainMemory.open(run.log, run.opt["zip_level"])
        t = cz.Job(src=str(photo), write_dst=str(photo), final_dst=str(photo), name=photo.name)
        cz._run_group(run, [t], 1, {})
        run.no_gain.save()
        assert not mem.exists()

    def test_an_unreadable_memory_is_an_empty_one_and_a_warning(self, tools, photo, tmp_path, monkeypatch):
        mem = self._memory(tmp_path, monkeypatch)
        mem.parent.mkdir()
        mem.write_text("{not json", encoding="utf-8")
        log = NoLog()
        memory = cz.NoGainMemory.open(log, ZIP_LEVEL)
        assert memory.files == {}
        assert any(level == "WARN" and "not read" in msg for level, msg in log.lines), log.lines
        memory.record(str(photo))
        memory.save()
        assert list(json.loads(mem.read_text(encoding="utf-8"))["files"]) == [str(photo).lower()]

    def test_blank_turns_it_off_and_by_default_it_is_in_the_profile(self, monkeypatch, tmp_path):
        monkeypatch.setenv(cz.NO_GAIN_ENV, "")
        assert cz.NoGainMemory.open(NoLog(), ZIP_LEVEL) is None
        monkeypatch.delenv(cz.NO_GAIN_ENV)
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        memory = cz.NoGainMemory.open(NoLog(), ZIP_LEVEL)
        assert Path(memory.path) == tmp_path / cz.NO_GAIN_FILE and memory.files == {}

    def test_without_a_profile_folder_the_memory_is_off(self, monkeypatch, tmp_path):
        """Review of v3.2: with USERPROFILE unset (a task started with an empty environment)
        the profile was '~', unexpanded, and the memory went into a '~' folder of the current
        one. Off instead, with a WARN."""
        for var in (cz.NO_GAIN_ENV, "USERPROFILE", "HOMEDRIVE", "HOMEPATH", "HOME"):
            monkeypatch.delenv(var, raising=False)
        monkeypatch.chdir(tmp_path)
        log = NoLog()
        assert cz.NoGainMemory.open(log, ZIP_LEVEL) is None
        assert any(level == "WARN" and "no user profile folder" in msg for level, msg in log.lines), log.lines
        assert not (tmp_path / "~").exists()

    def test_an_interrupt_keeps_what_was_learned(self, tools, photo, tmp_path, monkeypatch):
        mem = self._memory(tmp_path, monkeypatch)
        run = recompress_run(*IN_PLACE)
        run.no_gain = cz.NoGainMemory.open(run.log, run.opt["zip_level"])
        run.no_gain.record(str(photo))
        cz.cleanup_after_stop(run)
        assert list(json.loads(mem.read_text(encoding="utf-8"))["files"]) == [str(photo).lower()]


class TestIncludeFolders:
    """--include-folders TIFF16: only the TIFFs inside a folder of that name. The names are
    matched from the scan root down: its own name counts (pointing AT a TIFF16 folder works),
    a folder above it does not (round 14's reason for the exclusion)."""

    def test_the_names_are_matched_from_the_root_down(self):
        root = "E:\\写真 [x] 50%\\2026"
        assert tw.path_included(root + "\\s 1\\_EXPORT\\TIFF16", root, ["tiff16"])
        assert tw.path_included(root, root, ["2026"]), "the root's own name counts"
        assert tw.path_included(root + "\\_EXPORT\\TIFF16\\sub", root, ["TIFF16"]), "and below it"
        assert not tw.path_included("E:\\TIFF16\\2026", "E:\\TIFF16\\2026", ["TIFF16"]), \
            "a folder ABOVE the root does not count"
        assert not tw.path_included(root + "\\_EXPORT\\TIFF16_old", root, ["TIFF16"]), "whole names"
        assert not tw.path_included("E:\\other", root, ["other"]), "not under the root: left out"
        assert tw.path_included(root + "\\x", root, [])

    def test_only_those_folders_are_collected(self, tmp_path):
        root = tmp_path / "伊豆沼 [x] 50%"
        for rel in ("s 1/_EXPORT/TIFF16/a.tif", "s 1/_EXPORT/sRGB/b.tif", "s 1/c.tif",
                    "s 1/_EXPORT/TIFF16/OLD/d.tif", "s 1/_EXPORT/TIFF16/OLD_TIFFs/e.tif"):
            p = root / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_bytes(b"x")
        run = compress_run("--mode", "8")
        run.include_names, run.exclude_names = ["TIFF16"], ["OLD"]
        files = cz._collect_files(run, 8, [str(root)])
        assert [Path(f.path).relative_to(root).as_posix() for f in files] == ["s 1/_EXPORT/TIFF16/a.tif"]
        assert ("INFO", "Left out 2 file(s) not inside a folder named: TIFF16") in run.log.lines
        assert ("INFO", "Excluded 1 file(s) under: OLD") in run.log.lines

    def test_a_path_is_refused_before_anything_runs(self, capsys):
        assert cz.run_main(["--mode", "8", "--include-folders", "_EXPORT\\TIFF16"], {}) == tw.EXIT_USAGE
        out = capsys.readouterr().out
        assert "--include-folders takes folder NAMES, not paths: '_EXPORT\\TIFF16'" in out
        assert '--include-folders "TIFF16"' in out


def tiff_writes(tools):
    """The magick calls that write the TIFF itself (not the thumbnail's JPEG)."""
    return [c for c in tools.magick_calls if not str(c[-1]).lower().startswith(("jpg:", "png:", "tif:"))
            and "-compress" in c]


class TestZipPredictorAuto:
    """--zip-predictor auto: a sample of page 0 (tw.predictor_probe) decides with or without the
    ZIP predictor BEFORE the one write -- writing the TIFF both ways would add a full temporary
    TIFF per file (jxl-photo's I/O round, 14/11/2026). The choice is recorded in the History
    entry the rewrite writes anyway (" - zipcheck 1 predictor N"), read back by
    --recompress-zip."""

    def test_on_never_probes_and_writes_what_it_always_wrote(self, tools, photo):
        tools.magick_data = SMALLER
        r = job(compress_run(*IN_PLACE), photo)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}"
        assert tools.probe_calls == [] and r.zipcheck is None
        assert all("tiff:predictor=1" not in c for c in tools.magick_calls)
        assert tools.history_params == "compress_tiff_zip mode 2: ZIP (Deflate)"

    def test_auto_writes_without_the_predictor_when_the_sample_says_so(self, tools, photo):
        tools.magick_data, tools.probe = SMALLER, (1000, 900)
        r = job(compress_run(*IN_PLACE, "--zip-predictor", "auto"), photo)
        assert r.result == (f"OK (Uncompressed -> ZIP, without predictor (sample -10.0% without it)) "
                            f"| {photo.name}"), r.result
        assert r.zipcheck == 1
        (write,) = tiff_writes(tools)
        assert write[write.index("-define") + 1] == "tiff:predictor=1"
        assert tools.events.index("probe") < tools.events.index("magick"), "decided BEFORE the write"
        # v3.3: and at the level of the real write
        assert tools.probe_write_args == ["-quality", "70", "-type", "TrueColor"], \
            "the sample is written with the write's own options (its level, its channels)"
        assert tools.history_params == ("compress_tiff_zip mode 2: ZIP (Deflate) without predictor"
                                        " - zipcheck 1 predictor 1")

    def test_auto_keeps_the_predictor_on_a_close_call(self, tools, photo):
        tools.magick_data, tools.probe = SMALLER, (1000, 990)     # 1 %: inside the 2 % margin
        r = job(compress_run(*IN_PLACE, "--zip-predictor", "auto"), photo)
        assert r.result.startswith("OK (Uncompressed -> ZIP, with predictor (sample -1.0% without it))")
        assert r.zipcheck == 2 and all("tiff:predictor=1" not in c for c in tools.magick_calls)
        assert tools.history_params.endswith("ZIP (Deflate) - zipcheck 1 predictor 2")

    def test_a_probe_without_an_answer_keeps_the_predictor_and_records_nothing(self, tools, photo):
        tools.magick_data, tools.probe = SMALLER, None
        r = job(compress_run(*IN_PLACE, "--zip-predictor", "auto"), photo)
        assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}"
        assert r.zipcheck is None and "zipcheck" not in tools.history_params
        assert all("tiff:predictor=1" not in c for c in tools.magick_calls)

    def test_the_thumbnail_path_writes_the_choice_too(self, tools, photo):
        tools.magick_data, tools.probe = SMALLER, (1000, 500)
        r = job(compress_run(*IN_PLACE, "--zip-predictor", "auto", "--generate-thumbnail"), photo)
        assert r.result.startswith("OK (Uncompressed -> ZIP, without predictor"), r.result
        writes = tiff_writes(tools)
        assert writes and all("tiff:predictor=1" in w for w in writes), tools.magick_calls

    @pytest.mark.parametrize("layout, probed", [
        (["rgb/3/32,32,32/3/"], False),     # float: never written (round 46)
        (["p3/1/8/1/"], False),               # palette: no predictor
        (["gray/1/1/1/"], False),             # 1 bit: no predictor
        (["gray/1/16/1/"], True),
        (["p5/4/8,8,8,8/1/"], True),          # CMYK
        (["rgb/4/16,16,16,16/1/2"], True),    # RGBA
    ], ids=["float", "palette", "1bit", "gray16", "cmyk", "rgba"])
    def test_auto_chooses_only_where_imagemagick_writes_the_predictor(self, tools, photo, layout, probed):
        """Review of v3.2: on a float file auto weighed predictor 2 against none, ImageMagick
        wrote predictor 3 (its own for float), and the History said "zipcheck 1 predictor 2".
        Where the horizontal predictor is not ImageMagick's default there is nothing to choose:
        the file is written as `on` writes it, with no probe and no record."""
        tools.layout, tools.magick_data, tools.probe = layout, SMALLER, (1000, 500)
        r = job(compress_run(*IN_PLACE, "--zip-predictor", "auto"), photo)
        assert bool(tools.probe_calls) is probed, r.result
        if probed:
            assert r.zipcheck == 1 and "zipcheck 1 predictor 1" in tools.history_params
        elif tw.layout_has_float(layout):
            # audit round 46 (D-2): a float file is never written at all
            assert r.result == (f"SKIP (not rewritten - {tw.FLOAT_NOT_REWRITTEN}) | "
                                f"{photo.name}"), r.result
            assert tools.magick_calls == [] and photo.read_bytes() == b"ORIGINAL"
        else:
            assert r.result == f"OK (Uncompressed -> ZIP) | {photo.name}", r.result
            assert r.zipcheck is None and "zipcheck" not in tools.history_params
            assert all("tiff:predictor=1" not in c for c in tools.magick_calls)

    def test_a_dry_run_says_auto_and_probes_nothing(self, tools, photo):
        r = job(compress_run(*IN_PLACE, "--zip-predictor", "auto", "--dry-run"), photo)
        assert r.result == f"DRY (Uncompressed -> ZIP, predictor auto) | {photo.name}"
        assert tools.probe_calls == [] and tools.magick_calls == []

    def test_a_recompression_the_sample_says_will_not_pay_is_never_written(self, tools, photo):
        """The Capture One export the predictor makes larger: the probe answers first, so the
        200 MB that would be written and dropped by the size gate are never written."""
        tools.comp, tools.magick_data, tools.probe = "Deflate", SMALLER, (1000, 800)
        r = job(recompress_run(*IN_PLACE), photo)
        assert r.result == (f"SKIP (no gain expected: sample -20.0% without it - original kept) | "
                            f"{photo.name}"), r.result
        assert r.no_gain and tools.magick_calls == [] and photo.read_bytes() == b"ORIGINAL"
        assert leftovers(photo.parent) == []

    def test_a_recompression_the_sample_favours_is_written_and_the_gate_decides(self, tools, photo):
        tools.comp, tools.magick_data, tools.probe = "Deflate", LARGER, (1000, 1010)
        r = job(recompress_run(*IN_PLACE), photo)
        assert r.result.startswith("SKIP (no gain: "), "the exact gate still has the last word"
        tools.magick_data = SMALLER
        photo.write_bytes(b"ORIGINAL")
        r = job(recompress_run(*IN_PLACE), photo)
        assert r.result.startswith("OK (Deflate -> ZIP, recompressed: ") and r.zipcheck == 2
        assert tools.history_params.endswith(" - zipcheck 1 predictor 2")

    def test_a_zipcheck_record_skips_the_candidate_without_a_probe(self, tools, photo):
        tools.comp = "Deflate"
        tools.facts = tw.RecompressFacts("-", "16 16 16", "2", "tiff-workflow 3.2.0 (https://x)",
                                         "compress_tiff_zip mode 9: ZIP (Deflate) without predictor"
                                         " - zipcheck 1 predictor 1")
        r = job(recompress_run(*IN_PLACE), photo)
        assert r.result == f"SKIP (Deflate: already the smaller - zipcheck) | {photo.name}"
        assert tools.probe_calls == [] and tools.magick_calls == []

    @pytest.mark.parametrize("agent, params", [
        ("jxl-photo 2.30.2 (https://y)", "jxl_tiff_decoder: from image/jxl to image/tiff"),
        ("tiff-workflow 3.2.0 (https://x)", "compress_tiff_zip mode 9: ZIP (Deflate) - zipcheck 1 predictor 2"),
        ("tiff-workflow 9.0.0 (https://x)", "compress_tiff_zip mode 9: ZIP (Deflate) - zipcheck 2 predictor 1"),
        ("Capture One 16", "export - zipcheck 1 predictor 1"),
    ], ids=["another-program-wrote-after", "names-the-other-predictor", "another-version", "not-ours"])
    def test_a_record_that_does_not_describe_the_file_as_it_is_does_not_count(self, tools, photo,
                                                                               agent, params):
        tools.comp, tools.magick_data, tools.probe = "Deflate", SMALLER, (1000, 1100)
        tools.facts = tw.RecompressFacts("-", "16 16 16", "2", agent, params)
        r = job(recompress_run(*IN_PLACE), photo)
        assert tools.probe_calls, r.result
        assert r.result.startswith("OK (Deflate -> ZIP, recompressed: "), r.result

    def test_the_record_is_read_from_the_last_entry_only(self):
        facts = tw.RecompressFacts("-", "16", "1", "tiff-workflow 3.2.0 (u)",
                                   "compress_tiff_zip mode 8: ZIP (Deflate) without predictor"
                                   " - zipcheck 1 predictor 1")
        assert tw.zipcheck_recorded(facts) == 1
        assert tw.zipcheck_recorded(facts._replace(last_params="...ZIP (Deflate)")) is None
        assert tw.zipcheck_recorded(facts._replace(last_agent="")) is None
        assert tw.zipcheck_recorded(None) is None
        assert tw.zipcheck_segment(2) == " - zipcheck 1 predictor 2"
        assert not set(",{}[]|") & set(tw.zipcheck_segment(1)), "struct characters (round of v3.2)"
        # the History read: the LAST structure, whatever its fields
        entry = {"SourceFile": "x", "Predictor": 1, "BitsPerSample": "16 16 16",
                 "PhotometricInterpretation": 2,
                 "History": [{"SoftwareAgent": "tiff-workflow 3.2.0 (u)",
                              "Parameters": "a - zipcheck 1 predictor 1"},
                             {"Action": "saved", "SoftwareAgent": "Photoshop", "Parameters": "x, y"}]}
        f = tw._recompress_facts_of(entry)
        assert (f.predictor, f.bits, f.photometric, f.last_agent) == ("1", "16 16 16", "2", "Photoshop")
        assert tw.zipcheck_recorded(f) is None, "a program saved the file after tiff-workflow"
        assert tw._recompress_facts_of({"SourceFile": "x"}) == tw.RecompressFacts("-", "-", "-", "", "")
        assert tw._recompress_facts_of({"SourceFile": "x", "SampleFormat": "2 2 2"}).sample_format == "2 2 2"
        assert "-IFD0:SampleFormat#" in tw._RECOMPRESS_ARGS

    @pytest.mark.parametrize("fmt,expected", [("-", True), ("1", True), ("1 1 1", True),
                                              ("2", False), ("3 3 3", False), ("1 2 1", False)])
    def test_only_unsigned_integers_are_candidates(self, fmt, expected):
        """Round 37 checker S-2: a signed int16 ZIP was SKIP in dev2 and ERROR in dev3."""
        facts = tw.RecompressFacts("-", "16 16 16", "2", sample_format=fmt)
        assert tw.recompress_candidate("Adobe Deflate", facts) is expected


class TestPredictorProbe:
    """tw.predictor_probe on its own: what it sends to magick, what it gives back, what it leaves."""

    def _fake(self, monkeypatch, rc=0, sizes=(300, 200)):
        calls = []

        def probe(args, timeout=30):
            calls.append([str(a) for a in args])
            outs = [a for a in args if str(a).lower().endswith(".tif")]
            if rc == 0:
                for out, size in zip(outs, sizes):
                    Path(str(out).replace("%%", "%")).write_bytes(b"x" * size)
            return tw.MagickResult(False, rc, [])
        monkeypatch.setattr(tw, "magick_probe", probe)
        return calls

    def test_one_command_reads_page_0_once_and_writes_the_sample_both_ways(self, monkeypatch, photo):
        calls = self._fake(monkeypatch)
        assert tw.predictor_probe(str(photo), 8000, 5000, write_args=["-type", "TrueColor"]) == (300, 200)
        (args,) = calls
        assert args.index("TrueColor") < args.index("tiff:predictor=2"), "the write's own options"
        assert args[1] == tw.magick_path_spec(str(photo)) + "[0]", "page 0, '%' escaped (a spec)"
        crops = [args[i + 1] for i, a in enumerate(args) if a == "-crop"]
        assert crops == ["8000x16+0+1000", "8000x16+0+2000", "8000x16+0+3000", "8000x16+0+4000"]
        i2, i1 = args.index("tiff:predictor=2"), args.index("tiff:predictor=1")
        assert i2 < args.index("-write", i2) < i1, "the first output with the predictor, the second without"
        outs = [a for a in args if a.lower().endswith(".tif")]
        assert len(outs) == 2 and not any(Path(o).exists() for o in outs), "the sample is removed"

    def test_a_small_page_is_its_own_sample(self, monkeypatch, photo):
        calls = self._fake(monkeypatch)
        assert tw.predictor_probe(str(photo), 640, 100) == (300, 200)
        assert "-crop" not in calls[0]

    def test_no_answer_is_no_decision(self, monkeypatch, photo):
        calls = self._fake(monkeypatch, rc=1)
        assert tw.predictor_probe(str(photo), 8000, 5000) is None
        assert tw.predictor_probe(str(photo), 0, 0) is None
        assert len(calls) == 1, "an unknown size starts no magick"


# ---------------------------------------------------------------------------
# copy_exif
# ---------------------------------------------------------------------------

def exif_run(*argv):
    opt, _bound = tw.parse_args(list(argv), cx.PARAMS)
    return cx.Run(opt, NoLog())


def pair(tiff, jpeg, **extra):
    p = {"tiff": str(tiff), "tif_name": Path(tiff).name, "tif_base": Path(tiff).stem,
         "dest_name": Path(tiff).name, "jpeg": str(jpeg) if jpeg else None,
         "used_base": Path(tiff).stem, "kind": "exact", "source": "JPEG"}
    p.update(extra)
    return cx.Pair(**p)


class TestCopyExif:
    def test_the_jpeg_copy_excludes_the_geometry_and_never_passes_unsafe(self, tools, photo):
        """Round 16: -unsafe stamped the JPEG's size and orientation onto a cropped TIFF. Round 63b: the photo is
        the file exiftool reads, the one it writes is a temp sibling; a camera's JPEG has no XMP and no IPTC, and
        nothing is asked or written for them."""
        jpg = photo.with_suffix(".jpg")
        r = cx.process_pair(exif_run(), pair(photo, jpg), str(photo.parent), str(photo.parent), 1.0)
        assert r.line == f"OK | {photo.name} <= {jpg.name}"
        [call] = tools.exif_calls
        assert "-unsafe" not in call and "-overwrite_original" not in call
        for tag in ("--EXIF:ImageWidth", "--EXIF:ImageHeight", "--EXIF:Orientation", "--ThumbnailImage"):
            assert tag in call
        assert not [a for a in call if "XMP" in a or "IPTC" in a]
        assert call.count("-q") == 1 and call[-1] == str(photo)
        side = Path(call[call.index("-o") + 1].replace("%%c", "%"))
        assert side.parent == photo.parent and tw.LEFTOVER_NAME_RE.search(side.name) and side.name.startswith(photo.name)
        assert tools.events == ["exif", "exifdiff", "replace"], "checked, then landed with the one rename"
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_a_raf_never_gives_its_focal_plane_resolution_or_icc(self, tools, photo):
        raf = photo.with_suffix(".RAF")
        r = cx.process_pair(exif_run("--icc-policy", "always"), pair(photo, raf, source="RAF"),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.endswith("[EXIF from RAW]")
        call = next(c for c in tools.exif_calls if "-EXIF:All#" in c)
        assert "--FocalPlaneXResolution" in call and "-ICC_Profile" not in call

    def test_the_tag_list_of_the_jpeg_copy(self):
        """The same rules, on the list itself: the camera's tags by value and by the one table, the embedded images
        excluded by name, the profile, then what the XMP and IPTC bring (tw.block_copy_args), the file last."""
        blocks = ["-tagsfromfile", "x", "-XMP-dc:Title#"]
        args = cx._jpeg_copy_args("JPEG", "C:\\t\\tw_0123.mie", "-ICC_Profile", "E:\\伊豆沼 [x]\\a 50%.tif", blocks=blocks)
        table = tw.exif_copy_args("JPEG")
        assert table[:2] == ["-EXIF:All#", "--IFD1:all"] and {a[:7] for a in table[2:]} == {"--EXIF:"}
        images = ["--ThumbnailImage", "--PreviewImage", "--JpgFromRaw"]
        assert args == ["-tagsfromfile", "C:\\t\\tw_0123.mie", *table, *images, "-tagsfromfile", "C:\\t\\tw_0123.mie",
                        "-ICC_Profile", *blocks, "E:\\伊豆沼 [x]\\a 50%.tif"]
        assert "-unsafe" not in args and not [a for a in args if a.startswith("--FocalPlane")]
        raf = cx._jpeg_copy_args("RAF", "x.RAF", "", "a.tif")
        assert {a for a in tw.exif_copy_args("RAF")} - set(table) == {
            "--EXIF:FocalPlaneXResolution", "--EXIF:FocalPlaneYResolution", "--EXIF:FocalPlaneResolutionUnit"}
        assert raf[-4:] == ["--FocalPlaneXResolution", "--FocalPlaneYResolution",
                            "--FocalPlaneResolutionUnit", "a.tif"]
        assert "-ICC_Profile" not in raf

    def test_the_arguments_for_xmp_and_iptc(self):
        """Rounds 28, 32, 48, 62: the TIFF's own IPTC first (only where it has one and some comes), without its times;
        the charset by name. Round 63b: names, never `:All` of the source; keywords are queued with the TIFF's own."""
        times = [f"--IPTC:{t}" for t in tw.IPTC_TIME_TAGS]
        charset = "-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet"
        assert tw.block_copy_args(tw.BlockCopy(), "j", True) == []
        assert tw.block_copy_args(tw.BlockCopy(copy=("XMP-dc:Title",)), "j", True) == ["-tagsfromfile", "j", "-XMP-dc:Title#"]
        assert tw.block_copy_args(tw.BlockCopy(copy=("IPTC:City",)), "j", False) == [
            "-tagsfromfile", "j", "-IPTC:City#", charset]
        plan = tw.BlockCopy(copy=("IPTC:City",), merge=("XMP-dc:Subject", "IPTC:Keywords"))
        assert tw.block_copy_args(plan, "j", True) == [
            "-tagsfromfile", "@", "-XMP-dc:Subject#", "-IPTC:All#", *times, "-tagsfromfile", "j", "-IPTC:City#",
            "-+XMP-dc:Subject#", "-+IPTC:Keywords#", charset, "-api", "NoDups=1"]

    def test_an_unreadable_tiff_is_never_overwritten(self, tools, photo):
        """-SkipIfTiffHasExif: the probe's exit code decides, fail closed."""
        tools.exif_result = (1, "")
        r = cx.process_pair(exif_run("--skip-if-tiff-has-exif"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("ERROR (exiftool EXIF check)")
        assert len(tools.exif_calls) == 1

    def test_an_icc_probe_that_cannot_run_never_copies_a_profile_over_the_tiffs(self, tools, photo,
                                                                                monkeypatch):
        """Review V2: --icc-policy preserve_tiff copies the JPEG's profile only when the TIFF has
        none. When the probe cannot run, the TIFF may have one: never copy over it."""
        def exiftool(args, merge_stderr=False, check=True):
            tools.exif_calls.append([str(a) for a in args])
            if "-ICC_Profile:all" in args:
                raise tw.ToolError("exiftool could not be started", "", -1)
            write_side_file(args)
            return ""
        monkeypatch.setattr(tw, "exiftool", exiftool)
        r = cx.process_pair(exif_run("--icc-policy", "preserve_tiff"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("OK |"), r.line
        copy = next(c for c in tools.exif_calls if "-tagsfromfile" in c)
        assert "-ICC_Profile" not in copy, copy

    def test_no_compression_tag_is_not_uncompressed(self, tools, photo):
        """v3.1 phase 4: tiff_facts read the file but IFD0 has no compression: refused as
        before (the ZIP step never rewrites a file whose compression it cannot name)."""
        tools.comp = ""
        r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line == f"ERROR (exiftool check) | {photo.name} | cannot detect compression", r.line
        assert tools.magick_calls == []

    def test_a_nonzero_exit_of_the_exif_copy_is_an_error(self, tools, photo):
        tools.exif_result = (1, "")
        r = cx.process_pair(exif_run(), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line == f"ERROR (exiftool EXIF) | {photo.name} | exiftool ended without a word", r.line

    def test_safe_mode_passes_the_restricted_list(self, tools, photo):
        tools.pages = 3
        tools.only_subfile = False
        r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("MULTI (3 IFDs") and r.multi == str(photo)
        assert tools.allowed_seen == [("REDUCEDIMAGE", "REDUCED")]
        assert tools.exif_calls == [], "a multi-page TIFF must not be written to at all"

    @pytest.mark.parametrize("failing,text", [
        ("pixels", "ERROR (ZIP pixel verification failed - original untouched)"),
        ("layout_kept", "ERROR (sample layout changed: rgb/3/8,8,8/1/ - original untouched)"),
        ("subfile_restore", "ERROR (subfiletype restore failed - original untouched)"),
    ])
    def test_a_failed_gate_never_registers_the_staged_file(self, tools, photo, failing, text):
        """Round 16: the staged ZIP is moved ON TOP of the TIFF; a file registered before
        its gates was moved over the EXIF-bearing original."""
        setattr(tools, failing, False)
        r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith(text), r.line
        assert r.staged is None
        assert sorted(os.listdir(photo.parent)) == [photo.name], "the staged file stayed behind"

    def test_a_failed_metadata_restore_never_registers_the_staged_file(self, tools, photo, monkeypatch):
        calls = []

        def exiftool(args):
            calls.append(list(args))
            if "-all:all#" in args:
                return 0, "Warning: Error opening file"
            write_side_file(args)
            return 0, ""
        monkeypatch.setattr(tw, "exiftool", fake_exiftool(exiftool))
        r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("ERROR (exiftool metadata restore failed - original untouched)")
        assert r.staged is None
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_a_tag_the_zip_could_not_carry_keeps_the_tiff(self, tools, photo):
        """Audit round 36 (decision 46; review): the ZIP takes the TIFF's place with no backup,
        so a tag it lacks is an ERROR and nothing is staged."""
        tools.lost = (35244,)
        r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("ERROR (private tags 35244 would be lost - original untouched)")
        assert r.staged is None and "pixels" not in tools.events
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_a_tiff_whose_tags_cannot_be_read_gets_nothing(self, tools, photo):
        """Audit round 60 wrote the EXIF and no ZIP; since round 63 the EXIF is not written either:
        nobody could say what the copy did to the TIFF's own tags."""
        tools.tags_unreadable = "tag 315 of the IFD at 8 has an unknown type 129"
        r = cx.process_pair(exif_run("--compress-zip"), pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line == ("ERROR (the tags of the TIFF cannot be read - nothing written) | "
                          f"{photo.name} | {tools.tags_unreadable}"), r.line
        assert r.staged is None and tools.exif_calls == [] and "magick" not in tools.events, tools.events
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_success_registers_the_staged_file_under_this_runs_id(self, tools, photo):
        run = exif_run("--compress-zip")
        r = cx.process_pair(run, pair(photo, photo.with_suffix(".jpg")),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("OK+ZIP |"), r.line
        assert r.staged.startswith(run.run_id + "_") and tw.LEFTOVER_NAME_RE.search(r.staged)
        assert photo.read_bytes() == b"ORIGINAL", "the worker stages; the move comes after"
        ev = tools.events
        # Audit round 29 (V2 of the final review of v3.1): the metadata and the page markers
        # go in BEFORE the pixel gate, so the gate reads the bytes that land, as in compress.
        last_exif = max(i for i, e in enumerate(ev) if e == "exif")
        assert ev.index("layout") < ev.index("subfile") < ev.index("pixels"), ev
        assert last_exif < ev.index("pixels"), ev

    def test_associated_alpha_skips_the_zip_and_keeps_the_copy(self, tools, photo, tmp_path):
        """Audit round 34: the EXIF is in, only the ZIP cannot be made without changing the
        alpha: OK+SKIP-ZIP, the copy in --output-dir kept (as for an already compressed TIFF),
        nothing written by magick. Until then an ERROR on every run, and the copy dropped."""
        tools.alpha_ok = False
        out, r = self._to_outputdir(photo, tmp_path, "--compress-zip")
        assert r.line == f"OK+SKIP-ZIP (associated alpha that is not opaque) | {photo.name}", r.line
        assert r.staged is None and tools.magick_calls == []
        assert os.listdir(out) == [photo.name]
        assert photo.read_bytes() == b"ORIGINAL"
        run = exif_run("--compress-zip")
        run.count(r.line)
        assert (run.ok, run.zip_skip, run.err) == (1, 1, 0)

    def _to_outputdir(self, photo, tmp_path, *argv):
        out = tmp_path / "out 伊豆沼 [x] 100%"
        r = cx.process_pair(exif_run("--output-dir", str(out), *argv), pair(photo, photo.with_suffix(".jpg")),
                            str(out), str(out), 1.0)
        return out, r

    @pytest.mark.parametrize("failing,text", [
        ("exif_copy", "ERROR (exiftool EXIF) |"),
        ("jpeg_container", "ERROR (metadata container failed - EXIF copy refused) |"),
        ("compression", "ERROR (exiftool check) |"),
        ("layout", "ERROR (sample layout unreadable) |"),
        ("magick_rc", "ERROR (magick ZIP) |"),
        ("magick_writes", "ERROR (magick ZIP) |"),
        ("layout_kept", "ERROR (sample layout changed: rgb/3/8,8,8/1/ - original untouched) |"),
        ("pixels", "ERROR (ZIP pixel verification failed - original untouched) |"),
        ("tiff_container", "ERROR (exiftool metadata restore failed - original untouched) |"),
        ("restore", "ERROR (exiftool metadata restore failed - original untouched) |"),
        ("subfile_restore", "ERROR (subfiletype restore failed - original untouched) |"),
    ])
    def test_with_outputdir_a_failure_leaves_neither_the_copy_nor_a_staged_file(
            self, tools, photo, tmp_path, monkeypatch, failing, text):
        """With --output-dir the TIFF is copied there first and the ZIP staged next to the
        copy. Whatever fails after the copy, both go: a copy left behind is skipped as
        "exists in OutputDir" by the next run, without EXIF and uncompressed."""
        if failing == "exif_copy":
            tools.exif_result = (0, "Warning: Error opening file - x.jpg")
        elif failing == "jpeg_container":
            tools.meta = "fail"
        elif failing == "compression":
            monkeypatch.setattr(tw, "tiff_facts", tool_fails)
        elif failing == "layout":
            tools.layout = None
        elif failing == "magick_rc":
            tools.magick_rc = 1
        elif failing == "tiff_container":
            answers = [None, "fail"]      # the JPEG's (none needed), then the TIFF's
            monkeypatch.setattr(tw, "backup_tiff_metadata",
                                lambda s, d: tool_fails() if answers.pop(0) == "fail" else None)
        elif failing == "restore":
            monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (
                (0, "Warning: Error opening file") if "-all:all#" in args else (write_side_file(args) or 0, ""))))
        else:
            setattr(tools, failing, False)
        out, r = self._to_outputdir(photo, tmp_path, "--compress-zip")
        assert r.line.startswith(text), r.line
        if failing == "magick_writes":
            assert "magick reported success but wrote no file" in r.line
        if failing == "magick_rc":
            assert r.line == f"ERROR (magick ZIP) | {photo.name} | magick: boom"
        assert r.staged is None
        assert os.listdir(out) == [], "the copy or the staged file stayed in --output-dir"
        assert photo.read_bytes() == b"ORIGINAL"
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    @pytest.mark.parametrize("step", ["exiftool", "tiff_facts", "magick_run",
                                      "tiff_sample_layout_kept", "pixel_identical",
                                      "subfile_marker_args", "finish_written_tiff"])
    def test_with_outputdir_an_unexpected_exception_leaves_nothing_either(
            self, tools, photo, tmp_path, monkeypatch, step):
        """v3.1 (O8): the same, when the step does not answer "no" but raises: the copy in
        --output-dir, the staged ZIP (half written when magick is the one that dies) and the
        two metadata containers used to stay on disk."""
        made = []

        def backup(src, dst):                       # a container that really exists
            container = Path(str(src) + ".meta")
            container.write_bytes(b"MIE")
            made.append(container)
            return str(container)
        monkeypatch.setattr(tw, "backup_tiff_metadata", backup)

        def boom(*a, **k):
            if step == "magick_run":
                with open(str(a[0][-1]).replace("%%", "%"), "wb") as fh:
                    fh.write(b"HALF")
            raise RuntimeError(f"{step} exploded")
        monkeypatch.setattr(tw, step, boom)
        out = tmp_path / "out 伊豆沼 [x] 100%"
        with pytest.raises(RuntimeError, match="exploded"):
            self._to_outputdir(photo, tmp_path, "--compress-zip")
        assert made, "no container was made: the test proves nothing about them"
        assert os.listdir(out) == [], "the copy, the staged file or a container stayed in --output-dir"
        assert not any(c.exists() for c in made)
        assert photo.read_bytes() == b"ORIGINAL"
        assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_with_outputdir_success_leaves_only_the_staged_zip(self, tools, photo, tmp_path):
        """The copy has served (EXIF written to it, the ZIP made from it): the staged ZIP
        takes its name in the move that follows."""
        out, r = self._to_outputdir(photo, tmp_path, "--compress-zip")
        assert r.line.startswith("OK+ZIP |"), r.line
        assert os.listdir(out) == [r.staged]
        assert photo.read_bytes() == b"ORIGINAL"
        ev = tools.events
        assert ev.index("magick") < ev.index("layout") < ev.index("subfile") < ev.index("pixels")
        restore = next(c for c in tools.exif_calls if "-all:all#" in c)
        assert ev.index("layout") < [i for i, e in enumerate(ev) if e == "exif"][-1] < ev.index("pixels"), \
            "the metadata restore runs before the pixel gate, which reads the bytes that land (round 29)"
        assert restore[-1] == str(out / r.staged)

    def test_with_outputdir_and_no_zip_the_copy_carries_the_exif(self, tools, photo, tmp_path):
        out, r = self._to_outputdir(photo, tmp_path)
        assert r.line == f"OK | {photo.name} <= {photo.with_suffix('.jpg').name} -> {out}"
        assert os.listdir(out) == [photo.name]
        # Audit round 35 (F1-3-05): the EXIF goes into a temp sibling of the destination, which
        # takes the final name only when complete -- never the original, never the final name.
        call = next(c for c in tools.exif_calls if "-EXIF:All#" in c)
        assert call[-1] == str(photo), "written from the photo itself, no copy first (round 63b)"
        target = Path(call[call.index("-o") + 1].replace("%%c", "%"))
        assert target.parent == out and tw.LEFTOVER_NAME_RE.search(target.name), target
        assert target.name.startswith(photo.name + "."), target

    def test_a_copy_to_outputdir_that_fails_leaves_no_partial_file(self, tools, photo, tmp_path, monkeypatch):
        out = tmp_path / "out"

        def broken_copy(src, dst):
            Path(dst).write_bytes(b"PART")
            raise OSError("disk full")
        monkeypatch.setattr(cx.shutil, "copy2", broken_copy)
        # a JPEG without EXIF: the TIFF itself is copied there, for the ZIP step (round 63b: only then)
        tools.source_exif = {}
        r = cx.process_pair(exif_run("--output-dir", str(out), "--compress-zip"),
                            pair(photo, photo.with_suffix(".jpg")), str(out), str(out), 1.0)
        assert r.line.startswith("ERROR (copy to OutputDir failed)")
        assert os.listdir(out) == []

    @pytest.mark.parametrize("to_folder", [False, True])
    @pytest.mark.parametrize("state,said", [
        ("no file", "ERROR (exiftool EXIF) | {} | exiftool reported success and wrote no file"),
        ("changed", "ERROR (exiftool changed what is the TIFF's own: Software, XMP - the photo is as it was) | {}"),
        ("unreadable", "ERROR (the written file cannot be checked - the photo is as it was) | {} | cut")])
    def test_a_side_file_that_does_not_pass_never_lands(self, tools, photo, tmp_path, monkeypatch, to_folder, state, said):
        """Round 63b, L13 and the gate: `exit 0` is no proof, and nothing is left behind."""
        if state == "no file":
            tools.exif_writes = False
        elif state == "changed":
            tools.exif_diff = tw.CopyDiff([], ["Software", "XMP"], [], False)
        else:
            def cut(*a, **k):
                raise tw.tiffraw.TiffRawError("cut")
            monkeypatch.setattr(tw, "exif_copy_diff", cut)
        date = os.stat(photo).st_mtime_ns
        for argv in ([], ["--compress-zip"]):
            if to_folder:
                out, r = self._to_outputdir(photo, tmp_path, *argv)
                assert os.listdir(out) == []
            else:
                r = cx.process_pair(exif_run(*argv), pair(photo, photo.with_suffix(".jpg")),
                                    str(photo.parent), str(photo.parent), 1.0)
            assert r.line == said.format(photo.name) and r.staged is None
            assert "replace" not in tools.events and tools.magick_calls == []
            assert photo.read_bytes() == b"ORIGINAL" and os.stat(photo).st_mtime_ns == date
            assert sorted(os.listdir(photo.parent)) == [photo.name]

    def test_heuristic_match_is_a_warning(self, tools, photo):
        r = cx.process_pair(exif_run(), pair(photo, photo.parent / "photo.jpg", used_base="photo",
                                             kind="heuristic"),
                            str(photo.parent), str(photo.parent), 1.0)
        assert r.line.startswith("WARN (heuristic JPEG match) |")

    def test_find_jpeg_pair_order(self, tmp_path):
        """Round 20: JPEG exact -> JPEG variant -> RAF exact -> RAF variant -> heuristic."""
        d = tmp_path / "S5pro [1]"
        (d / "JPEG").mkdir(parents=True)
        for name in ("DSC_0001.tif", "DSC_0001.RAF", "DSC.jpg", "A_1.tif", "B_2.tif", "B.raf",
                     "C_0007.tif", "C.jpeg", "D.tif"):
            (d / name).write_bytes(b"x")
        (d / "JPEG" / "A.JPG").write_bytes(b"x")
        run = exif_run()
        files = {f.name: f for f in tw.list_files(str(d), False)}
        index = {}
        for f in tw.list_files(str(d), True):
            if f.ext.lower() in (".jpg", ".jpeg"):
                index[f.dir.lower() + "|" + f.stem.lower()] = f.path

        def found(name):
            p = cx.find_jpeg_pair(run, files[name], index)
            return (os.path.basename(p.path), p.kind, p.source) if p else None
        assert found("DSC_0001.tif") == ("DSC_0001.RAF", "exact", "RAF")
        assert found("A_1.tif") == ("A.JPG", "variant", "JPEG")
        assert found("B_2.tif") == ("B.raf", "variant", "RAF")
        assert found("C_0007.tif") == ("C.jpeg", "heuristic", "JPEG")
        assert found("D.tif") is None


# ---------------------------------------------------------------------------
# The three staging loops: what they say when the move does not land the file
# ---------------------------------------------------------------------------

def failing_move(kind):
    """A move_file_into_place that fails in one of the three ways a staging loop tells
    apart: it reports an error; it reports success and nothing is at the destination; it
    reports success and the destination has another size than the staged file."""
    def move(src, dst, run_id, **kw):
        if kind == "error":
            return "move failed: boom"
        if kind == "size":
            Path(dst).write_bytes(b"SHORT")
        return None
    return move


class TestCopyExifOutputNames:
    """copy_exif -OutputDir: every session writes into ONE folder, and the cameras restart
    their numbering (two sessions hold DSCF0001.tif). The second claimant of a name gets
    _v2: it is never skipped as "exists in OutputDir", and with --overwrite it never lands on
    the first one's output (_dest_name)."""

    NAME = "DSCF0001 50%.tif"

    def sessions(self, tmp_path, count=2):
        made = []
        for i in range(1, count + 1):
            s = tmp_path / f"0{i} S5pro 伊豆沼 [{i}]"
            s.mkdir()
            (s / self.NAME).write_bytes(f"TIFF {i}".encode())
            (s / self.NAME).with_suffix(".jpg").write_bytes(b"JPEG")
            made.append(s)
        return made

    def run_all(self, tmp_path, folders, *argv):
        out = tmp_path / "out 伊豆沼 [x] 100%"
        run = exif_run("--output-dir", str(out), "--workers", "1", *argv)
        for f in folders:
            cx.process_folder(run, str(f))
        return run, out

    def renames(self, run):
        return [m for level, m in run.log.lines if "RENAME" in m]

    @pytest.mark.parametrize("extra", [[], ["--overwrite"]], ids=["plain", "overwrite"])
    def test_the_second_session_gets_v2(self, tools, tmp_path, extra):
        run, out = self.run_all(tmp_path, self.sessions(tmp_path), *extra)
        assert sorted(os.listdir(out)) == ["DSCF0001 50%.tif", "DSCF0001 50%_v2.tif"]
        assert (out / "DSCF0001 50%.tif").read_bytes() == b"TIFF 1"
        assert (out / "DSCF0001 50%_v2.tif").read_bytes() == b"TIFF 2"
        assert self.renames(run) == [
            "  RENAME (name already taken in OutputDir) | DSCF0001 50%.tif -> DSCF0001 50%_v2.tif"]
        assert ("WARN", self.renames(run)[0]) in run.log.lines
        assert (run.ok, run.err, run.skip) == (2, 0, 0), run.log.lines

    def test_a_third_session_gets_v3_and_a_name_on_disk_is_never_taken(self, tools, tmp_path):
        folders = self.sessions(tmp_path, 3)
        out = tmp_path / "out 伊豆沼 [x] 100%"
        out.mkdir()
        (out / "DSCF0001 50%_v3.tif").write_bytes(b"SOMEONE ELSE'S")
        run, out = self.run_all(tmp_path, folders)
        assert sorted(os.listdir(out)) == ["DSCF0001 50%.tif", "DSCF0001 50%_v2.tif",
                                           "DSCF0001 50%_v3.tif", "DSCF0001 50%_v4.tif"]
        assert (out / "DSCF0001 50%_v3.tif").read_bytes() == b"SOMEONE ELSE'S"
        assert (out / "DSCF0001 50%_v4.tif").read_bytes() == b"TIFF 3"
        assert [r.split(" -> ")[1] for r in self.renames(run)] == ["DSCF0001 50%_v2.tif", "DSCF0001 50%_v4.tif"]

    def test_a_dry_run_gives_each_session_its_own_name(self, tools, tmp_path):
        """Nothing is written in a dry run, so only the claims of this run keep the third
        session off the name the second one was given."""
        run, out = self.run_all(tmp_path, self.sessions(tmp_path, 3), "--dry-run")
        assert [r.split(" -> ")[1] for r in self.renames(run)] == ["DSCF0001 50%_v2.tif", "DSCF0001 50%_v3.tif"]
        assert not out.exists()
        assert len([m for _lv, m in run.log.lines if "] DRY (" in m]) == 3, run.log.lines

    def test_the_same_session_twice_keeps_its_own_name(self, tools, tmp_path):
        """The claim is by source path: a folder listed twice is not its own rival."""
        s1 = self.sessions(tmp_path, 1)[0]
        run, out = self.run_all(tmp_path, [s1, s1])
        assert os.listdir(out) == ["DSCF0001 50%.tif"] and self.renames(run) == []
        assert [m for _lv, m in run.log.lines if "SKIP (exists in OutputDir)" in m]

    def test_without_outputdir_nothing_is_renamed(self, tools, tmp_path):
        folders = self.sessions(tmp_path)
        run = exif_run("--workers", "1")
        for f in folders:
            cx.process_folder(run, str(f))
        assert self.renames(run) == [] and run.claimed_dest == {}
        assert all(sorted(os.listdir(f)) == ["DSCF0001 50%.jpg", "DSCF0001 50%.tif"] for f in folders)

    def test_the_zip_path_lands_under_the_new_name_too(self, tools, tmp_path):
        run, out = self.run_all(tmp_path, self.sessions(tmp_path), "--compress-zip")
        assert sorted(os.listdir(out)) == ["DSCF0001 50%.tif", "DSCF0001 50%_v2.tif"]
        assert (run.ok, run.err) == (2, 0), run.log.lines
        assert len(self.renames(run)) == 1


class TestCopyExifAutoFind:
    """copy_exif -AutoFind: the folders below the root whose name holds the pattern. v3.1
    (O4): --exclude-folders did nothing in this backend; its names now leave out the sessions
    that sit below a folder of that name (or are named so), as in the other backends."""

    @pytest.fixture
    def lib(self, tmp_path):
        root = tmp_path / "伊豆沼 [FINAL] 50% x"
        for rel in ("070101 S5pro [1]", "temp 一時/070102 S5pro", "070103 s5PRO bak",
                    "OLD_TIFFs/070104 S5pro", "070105 Z8"):
            d = root / rel
            d.mkdir(parents=True)
            (d / "DSCF0001.tif").write_bytes(b"TIFF")
            (d / "DSCF0001.jpg").write_bytes(b"JPEG")
        return root

    def names(self, folders, root):
        return [os.path.relpath(d, root) for d in folders]

    def test_without_exclusions_every_session_outside_the_tool_folders(self, lib):
        kept, left_out = cx._autofind_folders(str(lib), "S5pro")
        assert self.names(kept, lib) == ["070101 S5pro [1]", "070103 s5PRO bak", r"temp 一時\070102 S5pro"]
        assert left_out == 0, "a tool-output folder (OLD_TIFFs) is not an exclusion of the user's"

    def test_a_session_below_an_excluded_name_is_left_out(self, lib):
        kept, left_out = cx._autofind_folders(str(lib), "S5pro", ["TEMP 一時"])
        assert self.names(kept, lib) == ["070101 S5pro [1]", "070103 s5PRO bak"] and left_out == 1

    def test_a_session_named_like_an_exclusion_is_left_out(self, lib):
        kept, left_out = cx._autofind_folders(str(lib), "S5pro", ["070103 S5pro bak", "nothing"])
        assert self.names(kept, lib) == ["070101 S5pro [1]", r"temp 一時\070102 S5pro"] and left_out == 1

    def test_a_name_above_the_root_excludes_nothing(self, lib):
        """Names are matched BELOW the scan root (round 14)."""
        kept, left_out = cx._autofind_folders(str(lib), "S5pro", [lib.name, lib.parent.name])
        assert len(kept) == 3 and left_out == 0

    def test_the_run_processes_what_is_left_and_says_how_many_were_not(self, tools, lib, monkeypatch,
                                                                     capsys):
        monkeypatch.chdir(lib)
        monkeypatch.setattr(tw, "find_tool", lambda n: n)
        rc = cx.main(["--input-dir", str(lib), "--auto-find", "--folder-pattern", "S5pro",
                      "--exclude-folders", "temp 一時", "--dry-run", "--workers", "1"])
        out = capsys.readouterr().out
        assert rc == 0, out
        assert "Excluded 1 folder(s) under: temp 一時" in out and "Folders found: 2" in out
        assert out.count("] DRY (") == 2, out
        assert "070102 S5pro" not in out, "the excluded session was listed or processed"

    def test_every_session_excluded_is_a_warning_not_a_crash(self, tools, lib, monkeypatch, capsys):
        monkeypatch.chdir(lib)
        monkeypatch.setattr(tw, "find_tool", lambda n: n)
        rc = cx.main(["--input-dir", str(lib / "temp 一時"), "--auto-find", "--folder-pattern", "S5pro",
                      "--exclude-folders", "070102 S5pro", "--dry-run"])
        out = capsys.readouterr().out
        assert rc == 0 and "Excluded 1 folder(s)" in out and "No folders matching 'S5pro'" in out
        assert "] DRY (" not in out


def error_lines(run):
    return [msg for level, msg in run.log.lines if level == "ERROR"]


class TestStagedMoveFailures:
    """A staged file that did not land is ONE counted error line (exit code 1), and the
    run goes on. The loops: modes 1-8, copy_exif --compress-zip."""

    NAME = "photo 50%off.tif"

    @pytest.mark.parametrize("kind,text", [
        ("missing", f"ERROR (move failed) | {NAME} | the move reported success and nothing is there"),
        ("size", f"ERROR (size mismatch after move) | {NAME} | what is there has another size "
                 f"than the file written: check it"),
        ("error", f"ERROR (move exception) | {NAME}: move failed: boom | not landed: {NAME} is as "
                  f"it was before the run"),
    ])
    def test_modes(self, tools, photo, tmp_path, monkeypatch, kind, text):
        monkeypatch.setattr(tw, "move_file_into_place", failing_move(kind))
        stg = tmp_path / "stg"
        run = compress_run("--mode", "1", "--input-dir", str(photo.parent),
                           "--staging-dir", str(stg), "--force-sequential")
        assert cz.run_modes(run, {"mode", "input_dir", "staging_dir", "force_sequential"}) == 1
        assert error_lines(run) == [text]
        # audit round 34: the file did not land, so it is not ALSO an OK; and its staged
        # file does not stay in the staging folder for ever
        assert (run.err, run.ok, run.counter) == (1, 0, 1)
        assert os.listdir(stg) == []
        assert not [m for _lv, m in run.log.lines if "Moved" in m]
        assert photo.read_bytes() == b"ORIGINAL"

    @pytest.mark.parametrize("kind,detail", [
        ("missing", ""),
        ("size", ""),
        ("error", ": move failed: boom"),
    ])
    def test_copy_exif(self, tools, photo, tmp_path, monkeypatch, kind, detail):
        photo.with_suffix(".jpg").write_bytes(b"JPEG")
        monkeypatch.setattr(tw, "move_file_into_place", failing_move(kind))
        out = tmp_path / "out [x]"
        run = exif_run("--compress-zip", "--output-dir", str(out), "--workers", "1")
        cx.process_folder(run, str(photo.parent))
        assert error_lines(run) == [f"ERROR (move failed) | {self.NAME}{detail} | nothing written "
                                    f"to {out}, the source is as it was"]
        assert (run.err, run.ok, run.counter) == (1, 0, 1)
        staged = [n for n in os.listdir(photo.parent) if tw.LEFTOVER_NAME_RE.search(n)]
        assert staged == [], "the staged ZIP stayed next to the photo"
        assert not [m for _lv, m in run.log.lines if "Moved" in m]
        assert photo.read_bytes() == b"ORIGINAL"

    @pytest.mark.parametrize("kind", ["missing", "size", "error"])
    def test_modes_keep_the_staged_file_when_the_source_is_gone(self, tools, photo, tmp_path,
                                                                monkeypatch, kind):
        """Review of v3.3.0 (S3): the staged file of a failed move is dropped only while its
        source is a file -- otherwise it may be the only copy. The source vanishes during the
        move: the staged file stays in the staging folder and a WARN names it."""
        real = failing_move(kind)

        def move(src, dst, run_id, **kw):
            photo.unlink()
            return real(src, dst, run_id)
        monkeypatch.setattr(tw, "move_file_into_place", move)
        stg = tmp_path / "stg 一時 [x]"
        run = compress_run("--mode", "1", "--input-dir", str(photo.parent),
                           "--staging-dir", str(stg), "--force-sequential")
        assert cz.run_modes(run, {"mode", "input_dir", "staging_dir", "force_sequential"}) == 1
        (staged,) = os.listdir(stg)
        assert (stg / staged).read_bytes() == b"COMPRESSED"
        assert ("WARN", f"  the source is missing: the compressed copy stays in {stg / staged}") \
            in run.log.lines, run.log.lines
        assert (run.err, run.ok) == (1, 0)

    @pytest.mark.parametrize("kind", ["missing", "error"])
    def test_copy_exif_keeps_the_staged_zip_when_the_tiff_is_gone(self, tools, photo, tmp_path,
                                                                  monkeypatch, kind):
        """The same for copy-exif --compress-zip: its staged ZIP stays, named in a WARN. (In
        place the TIFF's place is the destination: "size" means something IS there, and a real
        move that reports success has taken the staged file with it.)"""
        photo.with_suffix(".jpg").write_bytes(b"JPEG")
        real = failing_move(kind)

        def move(src, dst, run_id, **kw):
            photo.unlink()
            return real(src, dst, run_id)
        monkeypatch.setattr(tw, "move_file_into_place", move)
        run = exif_run("--compress-zip", "--workers", "1")
        cx.process_folder(run, str(photo.parent))
        warns = [m for lv, m in run.log.lines if lv == "WARN" and "the TIFF is missing" in m]
        assert len(warns) == 1, run.log.lines
        kept = Path(warns[0].split("its ZIP copy stays in ", 1)[1])
        assert kept.read_bytes() == b"COMPRESSED"
        assert (run.err, run.ok) == (1, 0)

    def test_modes_0_9_a_keep_original_error_is_one_error_not_also_an_ok(self, tools, photo,
                                                                        monkeypatch):
        """Review of v3.3.0 (S3): the uncount of _archive_originals had no test."""
        monkeypatch.setattr(cz, "complete_keep_original", lambda *a, **k: "boom")
        run = compress_run("--mode", "9", "--input-dir", str(photo.parent), "--force-sequential")
        assert cz.run_modes(run, {"mode", "input_dir", "force_sequential"}) == 1
        assert error_lines(run) == [f"ERROR (keep original) | {self.NAME} | boom"]
        assert (run.err, run.ok, run.counter) == (1, 0, 1)
        assert photo.read_bytes() == b"ORIGINAL"

    def test_modes_land_the_staged_file(self, tools, photo, tmp_path):
        stg = tmp_path / "stg"
        run = compress_run("--mode", "1", "--input-dir", str(photo.parent), "--staging-dir", str(stg),
                           "--force-sequential")
        assert cz.run_modes(run, {"mode", "input_dir", "staging_dir", "force_sequential"}) == 0
        out = photo.parent / "ZIP"
        assert (out / self.NAME).read_bytes() == b"COMPRESSED" and os.listdir(stg) == []
        assert ("INFO", f"  -> Moved 1 file(s) -> {out}") in run.log.lines
        assert (run.err, run.ok) == (0, 1) and photo.read_bytes() == b"ORIGINAL"

    def test_copy_exif_lands_the_staged_file_and_keeps_the_date(self, tools, photo, tmp_path):
        """In place the staged ZIP takes the TIFF's name, and the TIFF's write time: the
        EXIF-only path keeps it too."""
        photo.with_suffix(".jpg").write_bytes(b"JPEG")
        old = 1_200_000_000_000_000_000
        os.utime(photo, ns=(old, old))
        stg = tmp_path / "stg [x]"
        run = exif_run("--compress-zip", "--staging-dir", str(stg), "--workers", "1")
        cx.process_folder(run, str(photo.parent))
        assert photo.read_bytes() == b"COMPRESSED" and os.listdir(stg) == []
        assert os.stat(photo).st_mtime_ns == old
        assert ("INFO", f"  -> Moved 1 file(s) -> {photo.parent}") in run.log.lines
        assert (run.err, run.ok) == (0, 1)


def modes(*argv):
    """run_modes on the command line `argv` (one file at a time): (run, exit code)."""
    opt, bound = tw.parse_args(list(argv) + ["--force-sequential"], cz.PARAMS)
    run = cz.Run(opt, NoLog(), [])
    return run, cz.run_modes(run, bound)


def said(run, text):
    return [m for _lv, m in run.log.lines if text in m]


class TestNoLandingReplaces:
    """Audit round 42 (A-1): a landing onto a name the run saw EMPTY is the rename that never
    replaces (tw.move_file_to_empty). Only a file's own source and, with --overwrite, what the
    run saw at the destination may be replaced: with the destination empty and the source not
    swapped in place, no run of any route calls move_file_replacing."""

    @pytest.mark.parametrize("argv, ext, where", [
        (("--mode", "9"), ".tif", "."),
        (("--mode", "9"), ".tiff", "."),
        (("--mode", "0"), ".tiff", "."),
        (("--mode", "1"), ".tif", "ZIP"),
        (("--mode", "8", "--delete-source"), ".tiff", "."),
        (("--mode", "2", "--output-dir", "{out}"), ".tif", "{out}"),
        (("--mode", "2", "--output-dir", "{out}", "--staging-dir", "{stg}"), ".tif", "{out}"),
        (("--mode", "9", "--staging-dir", "{stg}"), ".tiff", "."),
        (("--mode", "1", "--staging-dir", "{stg}"), ".tif", "ZIP"),
    ], ids=["m9-tif", "m9-tiff", "m0-tiff", "m1", "m8-tiff-delete", "m2-out", "m2-out-staged",
            "m9-tiff-staged", "m1-staged"])
    def test_a_landing_onto_an_empty_name_never_replaces(self, tools, tmp_path, argv, ext, where):
        root = tmp_path / "伊豆沼 [FINAL] 50%off x"
        root.mkdir()
        src = root / f"0014_14 (2){ext}"
        src.write_bytes(b"ORIGINAL")
        out, stg = tmp_path / "out [x] 夏", tmp_path / "stg 一時 [x]"
        fill = {"out": str(out), "stg": str(stg)}
        argv = [a.format(**fill) for a in argv]
        run, rc = modes(*argv, "--input-dir", str(root))
        assert rc == 0 and run.ok == 1, run.log.lines
        landed = Path(where.format(**fill)) if where.startswith("{") else root / where
        assert (landed / "0014_14 (2).tif").exists(), sorted(os.listdir(landed))
        assert "replace" not in tools.events, "a landing onto an empty name replaced"


class TestPlan:
    """What run_modes decides before any worker starts (_plan_jobs): which file gets which
    destination, which one is refused or skipped -- and that a refused file is never queued."""

    @pytest.fixture
    def flat(self, tmp_path):
        """Two source folders that hold the same file name, and a flat output folder."""
        root = tmp_path / "伊豆沼 [FINAL] x"
        for sub in ("a", "b"):
            (root / sub).mkdir(parents=True)
            (root / sub / "x 50%.tif").write_bytes(sub.upper().encode())
        return root, tmp_path / "out [x]"

    def test_mode2_numbered_gives_the_second_claimant_v2(self, tools, flat):
        root, out = flat
        run, rc = modes("--mode", "2", "--input-dir", str(root), "--output-dir", str(out))
        assert rc == 0 and sorted(os.listdir(out)) == ["x 50%.tif", "x 50%_v2.tif"]
        assert len(tools.magick_calls) == 2 and (run.ok, run.counter, run.total) == (2, 2, 2)

    def test_mode2_overwrite_takes_the_earlier_claimant_out_of_the_plan(self, tools, flat):
        """Last claimant wins and the dropped one is still reported. The plan is REBOUND
        there: whoever reads the job list afterwards must read the new one, or both files
        are written to the same name."""
        root, out = flat
        run, rc = modes("--mode", "2", "--input-dir", str(root), "--output-dir", str(out),
                        "--duplicate-action", "Overwrite")
        assert rc == 0 and os.listdir(out) == ["x 50%.tif"]
        assert [c[1] for c in tools.magick_calls] == [str(root / "b" / "x 50%.tif")], \
            "only the last claimant is compressed"
        assert len(said(run, "SKIP (superseded by a later duplicate in flat output) | x 50%.tif")) == 1
        assert len(said(run, "OVERWRITE (duplicate filename in flat output) | x 50%.tif")) == 1
        assert (run.ok, run.skip, run.counter, run.total) == (1, 1, 2, 2)

    def test_mode2_skip_leaves_the_later_claimant_out(self, tools, flat):
        root, out = flat
        run, rc = modes("--mode", "2", "--input-dir", str(root), "--output-dir", str(out),
                        "--duplicate-action", "Skip")
        assert rc == 0 and os.listdir(out) == ["x 50%.tif"]
        assert [c[1] for c in tools.magick_calls] == [str(root / "a" / "x 50%.tif")]
        # v3.1: counted through Run.count like every other result, so it has its [n/total]
        assert said(run, "SKIP (duplicate filename in flat output) | x 50%.tif") == \
            ["[1/2] SKIP (duplicate filename in flat output) | x 50%.tif"]
        assert (run.ok, run.skip, run.counter, run.total) == (1, 1, 2, 2)

    @pytest.mark.parametrize("mode", ["1", "0", "9"])
    def test_a_compressed_file_with_its_thumbnail_is_skipped_with_one_line_in_every_mode(
            self, tools, photo, mode, monkeypatch):
        """v3.1 (O1): with --skip-compressed-with-thumb the modes 0/9 said `SKIP (Adobe Deflate)
        ... [no thumbnail added: pass --skip-compressed-with-thumb]` -- the option that WAS passed."""
        tools.comp = "Adobe Deflate"
        monkeypatch.setattr(tw, "tiff_has_thumbnail_page", lambda p, t=30: True)
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent), "--generate-thumbnail",
                        "--skip-compressed-with-thumb")
        assert rc == 0 and tools.magick_calls == []
        assert said(run, "SKIP") == [f"[1/1] SKIP (compressed+thumb) | {photo.name}"]

    @pytest.mark.parametrize("mode", ["1", "0", "9"])
    def test_without_the_switch_the_skip_says_how_to_get_the_thumbnail(self, tools, photo, mode):
        tools.comp = "Adobe Deflate"
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent), "--generate-thumbnail")
        assert said(run, "SKIP") == [f"[1/1] SKIP (Adobe Deflate) | {photo.name} "
                                     "[no thumbnail added: pass --skip-compressed-with-thumb]"]

    @pytest.mark.parametrize("mode", ["0", "9"])
    def test_a_compressed_file_without_a_thumbnail_is_reprocessed_when_asked(self, tools, photo, mode,
                                                                           monkeypatch):
        """--skip-compressed-with-thumb skips ONLY the files that have their thumbnail."""
        tools.comp = "Adobe Deflate"
        monkeypatch.setattr(tw, "tiff_has_thumbnail_page", lambda p, t=30: False)
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent), "--generate-thumbnail",
                        "--skip-compressed-with-thumb")
        assert said(run, "SKIP") == [] and tools.magick_calls

    @pytest.mark.parametrize("memory_for, runs, reduced", [(4, 2, False), (1, 1, True), (8, 2, False)])
    def test_the_memory_limit_starts_from_the_capped_workers(self, tools, monkeypatch,
                                                             memory_for, runs, reduced):
        """v3.1 (O5): --workers 8 --cap-workers 2 with memory for 4 logged `Workers reduced
        from 8 to 4` while 2 ran."""
        run = compress_run("--mode", "1", "--workers", "8", "--cap-workers", "2")
        run.parallel = True
        monkeypatch.setattr(tw, "available_memory_bytes", lambda: memory_for * 1000)
        monkeypatch.setattr(tw, "max_image_pixels", lambda paths, chunk_size=400: 1000 / 75)
        run.opt["worker_memory_fraction"] = 1.0
        assert cz.effective_workers(run, ["a.tif"], tw.COMPARE_BYTES_PER_PIXEL) == runs
        assert said(run, "Workers capped to 2 (--cap-workers)")
        lines = said(run, "Workers reduced")
        assert bool(lines) == reduced
        if reduced:
            assert lines[0].startswith("Workers reduced from 2 to 1: 2 ImageMagick processes")
        assert not said(run, "from 8 to")

    @pytest.mark.parametrize("mode", ["0", "9"])
    def test_modes_0_and_9_refuse_a_multi_page_file_while_planning(self, tools, photo, mode):
        """SafeMode: the file is reported and NOT queued -- queued, the worker would
        compress it and the original would go to OLD_TIFFs."""
        tools.pages, tools.only_subfile = 2, False
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent))
        assert said(run, f"MULTI (2 pages - skipped, original untouched) | {photo.name}")
        assert tools.magick_calls == [] and run.multi_paths == [str(photo)] and run.multi == 1
        assert os.listdir(photo.parent) == [photo.name] and photo.read_bytes() == b"ORIGINAL"

    @pytest.mark.parametrize("mode", ["0", "9"])
    def test_modes_0_and_9_write_a_temp_sibling_never_the_file_itself(self, tools, photo, mode):
        """The worker's output path for a .tif source would BE the original."""
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent))
        assert rc == 0, run.log.lines
        written = tools.magick_calls[0][-1].replace("%%", "%")
        assert written != str(photo) and os.path.dirname(written) == str(photo.parent)
        assert tw.LEFTOVER_NAME_RE.search(os.path.basename(written)), written
        assert photo.read_bytes() == b"COMPRESSED"
        assert (photo.parent / "OLD_TIFFs" / photo.name).read_bytes() == b"ORIGINAL"
        assert leftovers(photo.parent) == [] and run.temp_files

    def test_mode9_with_staging_writes_there_and_leaves_it_empty(self, tools, photo, tmp_path):
        stg = tmp_path / "stg [x]"
        run, rc = modes("--mode", "9", "--input-dir", str(photo.parent), "--staging-dir", str(stg))
        assert rc == 0, run.log.lines
        assert os.path.dirname(tools.magick_calls[0][-1].replace("%%", "%")) == str(stg)
        assert os.listdir(stg) == [] and photo.read_bytes() == b"COMPRESSED"
        assert (photo.parent / "OLD_TIFFs" / photo.name).read_bytes() == b"ORIGINAL"

    @pytest.mark.parametrize("mode", ["1", "8", "9"])
    def test_a_dry_run_plans_without_the_staging_folder(self, tools, photo, tmp_path, mode):
        stg = tmp_path / "stg [x]"
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent), "--staging-dir", str(stg), "--dry-run")
        assert rc == 0 and run.dry == 1 and said(run, f"DRY (Uncompressed -> ZIP) | {photo.name}")
        assert not stg.exists(), "a dry run created the staging folder"
        assert os.listdir(photo.parent) == [photo.name] and tools.magick_calls == []
        assert not run.temp_files

    @pytest.mark.parametrize("mode", ["0", "9"])
    def test_a_dry_run_of_modes_0_and_9_has_nothing_to_clean_or_archive(self, tools, photo, mode):
        run, rc = modes("--mode", mode, "--input-dir", str(photo.parent), "--dry-run")
        assert rc == 0 and run.dry == 1 and not run.temp_files and not run.moved_originals
        assert os.listdir(photo.parent) == [photo.name] and photo.read_bytes() == b"ORIGINAL"

    def test_a_failed_archive_is_a_counted_error(self, tools, photo, monkeypatch):
        """Modes 0/9: complete_keep_original said no -- the run must end with exit code 1."""
        monkeypatch.setattr(cz, "complete_keep_original", lambda *a, **k: "boom")
        run, rc = modes("--mode", "9", "--input-dir", str(photo.parent))
        assert rc == 1 and run.err == 1
        assert error_lines(run) == [f"ERROR (keep original) | {photo.name} | boom"]

    def test_an_output_over_its_own_source_is_refused_in_the_copy_modes(self, tools, tmp_path):
        """Modes 1/3/4/6/7 never mean "in place": a folder name that makes the output resolve
        onto the source (--zip-suffix _TIFF in mode 4) is an error, not a silent replace."""
        d = tmp_path / "伊豆沼 [x]" / "shots_TIFF"
        d.mkdir(parents=True)
        (d / "p.tif").write_bytes(b"ORIGINAL")
        run, rc = modes("--mode", "4", "--input-dir", str(d.parent), "--zip-suffix", "_TIFF")
        assert rc == 1 and tools.magick_calls == [] and (d / "p.tif").read_bytes() == b"ORIGINAL"
        assert said(run, "ERROR (mode 4 would write over its own source - refused;")

    def test_mode5_never_climbs_above_the_input_root(self, tmp_path):
        """A TIFF directly in the root has its grandparent OUTSIDE the chosen tree."""
        root = str(tmp_path / "data")
        opt, _b = tw.parse_args(["--mode", "5"], cz.PARAMS)

        def out(directory):
            f = SimpleNamespace(dir=directory, stem="p", name="p.tif", path=directory + "\\p.tif")
            return cz.resolve_output(f, 5, root, opt)
        assert out(root) == root + "\\ZIP\\p.tif"
        assert out(root + "\\job") == root + "\\ZIP\\p.tif"
        assert out(root + "\\job\\TIFF") == root + "\\job\\ZIP\\p.tif"
        # a prefix is not a parent: C:\data also prefixes C:\database
        assert out(root + "base\\x") == root + "\\ZIP\\p.tif"


class TestMode2InTheInputFolder:
    """Mode 2 writes every output into ONE folder. Without --output-dir (or with --output-dir on
    the root) that folder is the input folder itself: the files of its subfolders become
    copies in the root. v3.1: that is announced, and the one case that lost a photo -- with
    --overwrite, a source replaced by another source of the same name -- is refused."""

    @pytest.fixture(params=["!first [1]", "zz NORITSU [1]"], ids=["subfolder-listed-first", "root-first"])
    def lib(self, request, tmp_path):
        root = tmp_path / "190815_伊豆沼 [FINAL] 50% x"
        sub = root / request.param
        sub.mkdir(parents=True)
        (root / "a 50%.tif").write_bytes(b"ROOT PHOTO")
        (sub / "a 50%.tif").write_bytes(b"ANOTHER PHOTO")
        (sub / "c.tif").write_bytes(b"C")
        return root, sub

    def converted(self, tools):
        return sorted(c[1] for c in tools.magick_calls)

    @pytest.mark.parametrize("extra", [["--overwrite"], ["--duplicate-action", "Overwrite", "--overwrite"],
                                       ["--duplicate-action", "Skip", "--overwrite"]],
                             ids=["overwrite", "duplicates-overwrite", "duplicates-skip"])
    def test_a_photo_is_never_replaced_by_another_source(self, tools, lib, extra):
        root, sub = lib
        run, rc = modes("--mode", "2", "--input-dir", str(root), *extra)
        assert rc == 1, run.log.lines
        refused = said(run, "ERROR (mode 2 would replace another source file of this run - refused; "
                            "pass --output-dir) | a 50%.tif | " + str(root / "a 50%.tif"))
        assert len(refused) == 1 and run.err == 1, run.log.lines
        assert str(sub / "a 50%.tif") not in self.converted(tools), "the other photo was converted"
        assert str(root / "a 50%.tif") in self.converted(tools), "the root photo is compressed in place"
        assert (sub / "a 50%.tif").read_bytes() == b"ANOTHER PHOTO"
        assert (root / "a 50%.tif").read_bytes() == b"COMPRESSED"
        assert not said(run, "superseded"), "the root photo was dropped from the plan"
        assert sorted(os.listdir(root)) == sorted(["a 50%.tif", "c.tif", sub.name])

    def test_without_overwrite_the_other_photo_gets_its_own_name(self, tools, lib):
        """As before: nothing is written over a source; the copy is numbered."""
        root, sub = lib
        run, rc = modes("--mode", "2", "--input-dir", str(root))
        assert rc == 0 and run.err == 0, run.log.lines
        assert not said(run, "would replace another source")
        assert sorted(os.listdir(root)) == sorted(["a 50%.tif", "a 50%_v2.tif", "c.tif", sub.name])
        assert (sub / "a 50%.tif").read_bytes() == b"ANOTHER PHOTO"

    def test_the_copies_into_the_input_folder_are_announced_once(self, tools, lib):
        root, sub = lib
        for argv in (["--input-dir", str(root)], ["--input-dir", str(root), "--output-dir", str(root)],
                     ["--input-dir", str(root), "--dry-run"]):
            run, rc = modes("--mode", "2", *argv)
            lines = said(run, "Mode 2 writes into the input folder itself")
            assert len(lines) == 1, (argv, run.log.lines)
            assert lines[0].startswith(f"Mode 2 writes into the input folder itself: 2 file(s) from its "
                                       f"subfolders will be COPIED into {root} ")
            assert ("WARN", lines[0]) in run.log.lines and "Pass --output-dir" in lines[0]

    def test_an_output_folder_of_its_own_is_not_announced(self, tools, lib, tmp_path):
        root, sub = lib
        run, rc = modes("--mode", "2", "--input-dir", str(root), "--output-dir", str(tmp_path / "out [x]"),
                        "--overwrite")
        assert rc == 0, run.log.lines
        assert not said(run, "Mode 2 writes into the input folder itself")
        assert not said(run, "would replace another source"), "the root photo is not a destination here"

    def test_a_folder_without_subfolders_is_not_announced(self, tools, photo):
        """The mode 2 "in place" of one flat folder: every file is its own destination."""
        run, rc = modes("--mode", "2", "--input-dir", str(photo.parent), "--overwrite")
        assert rc == 0 and photo.read_bytes() == b"COMPRESSED", run.log.lines
        assert not said(run, "Mode 2 writes into the input folder itself")
        assert not said(run, "would replace another source")


class TestCopyModesNeverReplaceASource:
    """v3.1 (review of phases 3+4, V4; already so in v3.0.0): the A8 refusal of mode 2 holds
    in every copy mode. Mode 5 sends sub\\x.tif to ZIP\\x.tif; when ZIP\\x.tif is itself a
    source (an uncompressed TIFF living in ZIP\\), --overwrite replaced that photo with the
    other one, OK and exit code 0. Mode 4 the same with shoot\\x.tif -> shoot_ZIP\\x.tif."""

    LAYOUTS = {
        "5": ("ZIP", "sub [1]"),             # (the folder of the photo in the way, the other's)
        "4": ("shoot 伊豆沼_ZIP", "shoot 伊豆沼"),
    }

    # mode 4 derives the destination from the other photo's folder name: "shoot" always lists
    # before "shoot_ZIP", so it has one order
    @pytest.fixture(params=[("5", "aa first"), ("5", "zz last"), ("4", "natural")],
                    ids=["mode5-other-first", "mode5-other-last", "mode4"])
    def lib(self, request, tmp_path):
        mode, order = request.param
        root = tmp_path / "190815_伊豆沼 [FINAL] 50% x"
        in_the_way, other = self.LAYOUTS[mode]
        if order == "aa first":
            other = "!" + other                 # listed before the photo in the way
        (root / in_the_way).mkdir(parents=True)
        (root / other).mkdir(parents=True)
        (root / in_the_way / "x 50%.tif").write_bytes(b"RED PHOTO")
        (root / other / "x 50%.tif").write_bytes(b"BLUE PHOTO")
        return mode, root, root / in_the_way / "x 50%.tif", root / other / "x 50%.tif"

    def test_a_photo_is_never_replaced_by_another_source(self, tools, lib):
        mode, root, red, blue = lib
        run, rc = modes("--mode", mode, "--input-dir", str(root), "--overwrite")
        refused = said(run, f"ERROR (mode {mode} would replace another source file of this run - refused) "
                            f"| x 50%.tif | {red}")
        assert len(refused) == 1 and run.err == 1 and rc == 1, run.log.lines
        assert str(blue) not in [c[1] for c in tools.magick_calls], "the other photo was converted"
        assert blue.read_bytes() == b"BLUE PHOTO"
        assert red.read_bytes() != b"BLUE PHOTO" and not said(run, "renamed to"), run.log.lines
        if mode == "5":
            assert red.read_bytes() == b"COMPRESSED", "the photo in ZIP\\ is compressed in its own place"

    def test_without_overwrite_nothing_is_written_over_it(self, tools, lib):
        """As before: the other photo is skipped (its destination exists)."""
        mode, root, red, blue = lib
        run, rc = modes("--mode", mode, "--input-dir", str(root))
        assert not said(run, "would replace another source"), run.log.lines
        assert blue.read_bytes() == b"BLUE PHOTO" and red.read_bytes() in (b"RED PHOTO", b"COMPRESSED")


class TestMode8DefaultStaging:
    """Mode 8 without --staging-dir stages in a folder of its own (_cs8_<id>): inside the input
    folder when there is one, in the temp folder when there are several. On an interactive
    console it asks first; an unattended run (the wizard, a preset, a pipe) is never asked."""

    @pytest.fixture
    def console(self, monkeypatch):
        """An interactive console whose answers are the list this returns."""
        answers = []
        asked = []

        def fake_input(prompt=""):
            asked.append(prompt)
            if not answers:
                raise EOFError
            return answers.pop(0)
        monkeypatch.setattr(cz, "_is_interactive", lambda: True)
        monkeypatch.setattr("builtins.input", fake_input)
        monkeypatch.setattr(tw, "say", lambda *a, **k: None)
        return SimpleNamespace(answers=answers, asked=asked)

    def staging_folders(self, folder):
        return [n for n in os.listdir(folder) if n.startswith("_cs8_")]

    def test_unattended_it_is_never_asked(self, tools, photo, monkeypatch):
        def no_input(prompt=""):
            raise AssertionError("an unattended run was asked a question")
        monkeypatch.setattr(cz, "_is_interactive", lambda: False)
        monkeypatch.setattr("builtins.input", no_input)
        run, rc = modes("--mode", "8", "--input-dir", str(photo.parent))
        assert rc == 0, run.log.lines
        staged = tools.magick_calls[0][-1].replace("%%", "%")
        assert os.path.dirname(os.path.dirname(staged)) == str(photo.parent)
        assert os.path.basename(os.path.dirname(staged)).startswith("_cs8_")
        assert photo.read_bytes() == b"COMPRESSED"
        assert os.listdir(photo.parent) == [photo.name], "the staging folder of the run stayed"
        assert said(run, "Default temporary staging will be used: ")

    @pytest.mark.parametrize("answer", ["", "y", "Y", "yes", "s", " "])
    def test_yes_or_enter_uses_the_default_folder(self, tools, photo, console, answer):
        console.answers.append(answer)
        run, rc = modes("--mode", "8", "--input-dir", str(photo.parent))
        assert rc == 0 and console.asked == ["Use default temporary staging? [Y/n]: "]
        assert photo.read_bytes() == b"COMPRESSED" and os.listdir(photo.parent) == [photo.name]

    @pytest.mark.parametrize("answer", ["n", "N", "no", " nao", "Não"])
    def test_no_stops_the_run_before_anything_is_made(self, tools, photo, console, answer):
        console.answers.append(answer)
        run, rc = modes("--mode", "8", "--input-dir", str(photo.parent))
        assert rc == 1
        assert error_lines(run) == ["Mode 8 aborted: no staging directory selected."]
        assert tools.magick_calls == [] and photo.read_bytes() == b"ORIGINAL"
        assert os.listdir(photo.parent) == [photo.name], "a refused run created its staging folder"
        assert not run.cleanup_dirs and not run.created_default_staging

    def test_end_of_input_counts_as_enter(self, tools, photo, console):
        """As it is today: Ctrl+Z at the question goes on with the default folder."""
        run, rc = modes("--mode", "8", "--input-dir", str(photo.parent))
        assert rc == 0 and len(console.asked) == 1 and photo.read_bytes() == b"COMPRESSED"

    def test_with_staging_given_or_in_a_dry_run_there_is_no_question(self, tools, photo, console, tmp_path):
        run, rc = modes("--mode", "8", "--input-dir", str(photo.parent), "--staging-dir", str(tmp_path / "stg"))
        assert rc == 0 and console.asked == []
        photo.write_bytes(b"ORIGINAL")
        run, rc = modes("--mode", "8", "--input-dir", str(photo.parent), "--dry-run")
        assert rc == 0 and console.asked == [] and os.listdir(photo.parent) == [photo.name]
        assert not said(run, "Default temporary staging")

    def test_several_roots_stage_in_the_temp_folder(self, tools, photo, tmp_path, monkeypatch):
        other = tmp_path / "second [x] 一時"
        other.mkdir()
        (other / "q.tif").write_bytes(b"ORIGINAL")
        temp = tmp_path / "temp 50%"
        temp.mkdir()
        monkeypatch.setattr(cz.tempfile, "gettempdir", lambda: str(temp))
        monkeypatch.setattr(cz, "_is_interactive", lambda: False)
        run, rc = modes("--mode", "8", "--input-dir", f"{photo.parent};{other}")
        assert rc == 0, run.log.lines
        for call in tools.magick_calls:
            assert os.path.dirname(os.path.dirname(call[-1].replace("%%", "%"))) == str(temp)
        assert os.listdir(temp) == [] and self.staging_folders(photo.parent) == []
        assert photo.read_bytes() == b"COMPRESSED" and (other / "q.tif").read_bytes() == b"COMPRESSED"


class TestGroupSteps:
    """What run_modes does with a group once its workers are done: move the staged files,
    archive the originals (modes 0/9), delete the sources (mode 8) -- each step on its own."""

    def _outcome(self, **given):
        fields = dict(staging_map={}, unlanded_srcs=set(), integrity_failed_dst=set(), results=[])
        fields.update(given)
        return cz._GroupOutcome(**fields)

    def _tiff_and_tif(self, tmp_path):
        d = tmp_path / "伊豆沼 [FINAL] x"
        d.mkdir()
        src, dst = d / "p 50%.tiff", d / "p 50%.tif"
        src.write_bytes(b"ORIGINAL")
        dst.write_bytes(b"COMPRESSED")
        job = cz.Job(src=str(src), write_dst=str(tmp_path / "stg" / "x.tif"), final_dst=str(dst),
                     name=src.name)
        st = os.stat(src)       # the source as its worker read it (audit round 35)
        return src, dst, job, cz.JobResult("OK (Uncompressed -> ZIP) | p 50%.tiff",
                                           src.name, str(src), can_delete=True,
                                           src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)

    def test_mode8_checks_the_file_where_it_landed_before_it_deletes_the_source(
            self, tmp_path, monkeypatch):
        """Round 12: the pixel gate ran on the STAGED file. The .tiff source goes only after
        the .tif that replaces it decodes at its destination."""
        src, dst, job, result = self._tiff_and_tif(tmp_path)
        run = compress_run("--mode", "8", "--delete-source")
        checked, verdict = [], [False]

        def integrity(path, timeout=30, load_factor=1.0):
            checked.append(path)
            assert src.exists(), "the source must still be there while its replacement is checked"
            return verdict[0]
        monkeypatch.setattr(tw, "zip_integrity", integrity)
        cz._delete_sources(run, self._outcome(results=[(job, result)]))
        assert src.read_bytes() == b"ORIGINAL" and checked == [str(dst)]
        assert error_lines(run) == [f"ERROR (final ZIP failed integrity - source preserved) | {src.name}"]
        assert run.err == 1
        verdict[0] = True
        os.chmod(src, stat.S_IREAD)                      # a read-only source is deleted too
        cz._delete_sources(run, self._outcome(results=[(job, result)]))
        assert not src.exists() and dst.read_bytes() == b"COMPRESSED"
        assert ("INFO", "  -> Deleted 1 source file(s) after successful move") in run.log.lines
        assert run.err == 1, "no new error"

    def test_mode8_keeps_the_source_when_nothing_landed_or_nothing_asked(self, tmp_path, monkeypatch):
        src, dst, job, result = self._tiff_and_tif(tmp_path)
        checked = []
        monkeypatch.setattr(tw, "zip_integrity", lambda p, t=30, load_factor=1.0: checked.append(p) or True)
        run = compress_run("--mode", "8", "--delete-source")
        os.remove(dst)
        cz._delete_sources(run, self._outcome(results=[(job, result)]))
        assert error_lines(run) == [f"ERROR (final destination missing, source preserved) | {src.name}"]
        assert src.exists() and checked == []
        dst.write_bytes(b"COMPRESSED")
        refused = cz.JobResult("ERROR (x) | p", src.name, str(src), can_delete=False)
        cz._delete_sources(run, self._outcome(results=[(job, refused)]))
        dry = compress_run("--mode", "8", "--delete-source", "--dry-run")
        cz._delete_sources(dry, self._outcome(results=[(job, result)]))
        other_mode = compress_run("--mode", "1", "--delete-source")
        cz._delete_sources(other_mode, self._outcome(results=[(job, result)]))
        in_place = cz.Job(src=str(dst), write_dst=job.write_dst, final_dst=str(dst), name=dst.name)
        replaced = cz.JobResult("OK (Uncompressed -> ZIP) | p 50%.tif", dst.name, str(dst), can_delete=True)
        cz._delete_sources(run, self._outcome(results=[(in_place, replaced)]))
        assert src.exists() and dst.exists() and checked == [], "nothing may be deleted in any of these"
        assert run.err == 1 and dry.err == 0 and other_mode.err == 0

    def test_mode8_keeps_the_source_whose_landing_failed(self, tmp_path, monkeypatch):
        """Audit round 29 (V1 of the final review of v3.1): the landing of a.tif failed
        (_move_staged put a.tiff in unlanded_srcs) while an older a.tif -- another photo, hidden
        from the run -- sat at the destination and decoded. That file passed the check and the
        .tiff source was deleted; its compressed copy was left in the staging folder."""
        src, dst, job, result = self._tiff_and_tif(tmp_path)
        checked = []
        monkeypatch.setattr(tw, "zip_integrity", lambda p, t=30, load_factor=1.0: checked.append(p) or True)
        run = compress_run("--mode", "8", "--delete-source", "--overwrite")
        cz._delete_sources(run, self._outcome(results=[(job, result)], unlanded_srcs={str(src).lower()}))
        assert src.read_bytes() == b"ORIGINAL" and dst.read_bytes() == b"COMPRESSED"
        assert ("WARN", f"  -> source preserved, its compressed copy did not land | {src.name}") \
            in run.log.lines
        assert checked == [] and run.err == 0, "the landing counted its own error"
        assert not any("Deleted" in line for _, line in run.log.lines)

    def test_a_staged_file_that_failed_its_gate_is_dropped_never_moved(self, tmp_path, monkeypatch):
        """Round 12: a bad ZIP must not replace the original. The staged file goes; the good
        one of the same group lands."""
        stg, lib = tmp_path / "stg", tmp_path / "lib [x] 50%"
        stg.mkdir()
        lib.mkdir()
        jobs, staging_map = [], {}
        for name in ("a.tif", "b.tif", "c.tif"):
            (lib / name).write_bytes(b"ORIGINAL " + name.encode())
            staged = "abcd1234_0123456789ab_" + name
            (stg / staged).write_bytes(b"COMPRESSED " + name.encode())
            staging_map[str(lib / name).lower()] = staged
            # c.tif is a mode 0/9 job in this group: it lands through _archive_originals
            jobs.append(cz.Job(src=str(lib / name), write_dst=str(stg / staged), final_dst=str(lib / name),
                               name=name, keep_dir=str(lib / "OLD_TIFFs") if name == "c.tif" else None))
        moves = []
        real = tw.move_file_into_place

        def spy(src, dst, run_id, **kw):
            moves.append(os.path.basename(dst))
            return real(src, dst, run_id, **kw)
        monkeypatch.setattr(tw, "move_file_into_place", spy)
        run = compress_run("--mode", "8", "--staging-dir", str(stg))
        # each source as its worker read it: mode 8 lands over a source only while it is that
        # file (audit round 35)
        results = [(j, cz.JobResult(f"OK (Uncompressed -> ZIP) | {j.name}", j.name, j.src,
                                    src_length=os.stat(j.src).st_size,
                                    src_mtime_ns=os.stat(j.src).st_mtime_ns)) for j in jobs]
        outcome = self._outcome(staging_map=staging_map, integrity_failed_dst={str(lib / "b.tif").lower()},
                                results=results)
        cz._move_staged(run, jobs, str(lib), outcome)
        assert (lib / "a.tif").read_bytes() == b"COMPRESSED a.tif"
        assert (lib / "b.tif").read_bytes() == b"ORIGINAL b.tif"
        assert (lib / "c.tif").read_bytes() == b"ORIGINAL c.tif"
        assert moves == ["a.tif"]
        assert os.listdir(stg) == ["abcd1234_0123456789ab_c.tif"], "the failed file is dropped, c.tif waits"
        assert ("INFO", f"  -> Moved 1 file(s) -> {lib}") in run.log.lines and run.err == 0
        (stg / "abcd1234_0123456789ab_a.tif").write_bytes(b"SECOND")
        dry = compress_run("--mode", "8", "--staging-dir", str(stg), "--dry-run")
        cz._move_staged(dry, jobs[:1], str(lib), self._outcome(staging_map=staging_map))
        assert (lib / "a.tif").read_bytes() == b"COMPRESSED a.tif" and moves == ["a.tif"], \
            "a dry run moves nothing"

    @pytest.mark.parametrize("failing,reason", [("pixels", "pixel check failed"),
                                                ("exif", "metadata restore failed")])
    def test_mode8_a_failed_gate_is_an_error_line_and_its_staged_file_never_lands(
            self, tools, photo, tmp_path, failing, reason):
        """Rounds 12 and 28, the whole chain: the worker says the gate failed, the line that
        is counted is an ERROR, the staged file is dropped and the source is kept."""
        stg = tmp_path / "stg"
        stg.mkdir()
        if failing == "exif":
            tools.exif_result = (0, "Warning: Error opening file - x.mie")
        else:
            tools.pixels = False
        run = compress_run("--mode", "8", "--delete-source", "--staging-dir", str(stg), "--force-sequential")
        run.total = 1
        staged = stg / "abcd1234_0123456789ab_photo.tif"
        job = cz.Job(src=str(photo), write_dst=str(staged), final_dst=str(photo), name=photo.name,
                     comp="Uncompressed")
        outcome = cz._run_group(run, [job], 1, {})
        assert error_lines(run) == [f"[1/1] ERROR ({reason} - source preserved) | {photo.name}"]
        key = str(photo).lower()
        assert outcome.integrity_failed_dst == {key} and outcome.staging_map == {key: staged.name}
        assert staged.exists()
        cz._move_staged(run, [job], str(photo.parent), outcome)
        cz._delete_sources(run, outcome)
        assert photo.read_bytes() == b"ORIGINAL" and os.listdir(stg) == []
        assert (run.err, run.ok) == (1, 0)

    def test_a_worker_that_raised_never_gets_its_original_archived(self, tools, photo, monkeypatch):
        """Modes 0/9: a worker that fails AFTER it wrote the copy is that file's ERROR line;
        the copy is dropped and the original stays where it is (round 26)."""
        def boom(*a, **k):
            raise RuntimeError("history exploded")
        monkeypatch.setattr(tw, "finish_written_tiff", boom)
        run = compress_run("--mode", "9", "--force-sequential")
        run.total = 1
        st = os.stat(photo)
        sibling = str(photo) + ".abcd1234_0123456789ab.tif"
        job = cz.Job(src=str(photo), write_dst=sibling, final_dst=str(photo), name=photo.name,
                     comp="Uncompressed", safe_checked=True, keep_dir=str(photo.parent / "OLD_TIFFs"),
                     src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        outcome = cz._run_group(run, [job], 1, {})
        assert error_lines(run) == [
            f"[1/1] ERROR (unexpected) | {photo.name} | RuntimeError: history exploded"]
        assert outcome.unlanded_srcs == {str(photo).lower()} and run.err == 1
        assert not os.path.exists(sibling), "v3.1: the worker drops the copy it was writing"
        cz._archive_originals(run, [job], outcome)
        assert photo.read_bytes() == b"ORIGINAL" and not os.path.exists(sibling)
        assert not (photo.parent / "OLD_TIFFs").exists()
        assert run.err == 1 and not [m for _lv, m in run.log.lines if "archived" in m]

    @pytest.mark.parametrize("why", ["error", "integrity"])
    def test_modes_0_9_never_archive_an_original_whose_copy_failed(self, tmp_path, why):
        """Round 26: a copy that failed never causes the archive; its leftover is dropped."""
        d = tmp_path / "写真 [x]"
        d.mkdir()
        src = d / "p.tif"
        src.write_bytes(b"ORIGINAL")
        written = d / "p.tif.abcd1234_0123456789ab.tif"
        written.write_bytes(b"BAD COPY")
        st = os.stat(src)
        job = cz.Job(src=str(src), write_dst=str(written), final_dst=str(src), name=src.name,
                     keep_dir=str(d / "OLD_TIFFs"), src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        run = compress_run("--mode", "9")
        failed = (self._outcome(unlanded_srcs={str(src).lower()}) if why == "error"
                  else self._outcome(integrity_failed_dst={str(src).lower()}))
        cz._archive_originals(run, [job], failed)
        assert src.read_bytes() == b"ORIGINAL" and not written.exists()
        assert not (d / "OLD_TIFFs").exists() and run.err == 0
        written.write_bytes(b"COMPRESSED")
        cz._archive_originals(run, [job], self._outcome())
        assert src.read_bytes() == b"COMPRESSED"
        assert (d / "OLD_TIFFs" / "p.tif").read_bytes() == b"ORIGINAL"
        assert ("INFO", "  -> 1 original(s) archived in OLD_TIFFs after their compressed copy landed") \
            in run.log.lines


class TestRedundantLayers:
    """Audit round 35 (owner's decision 40): three protections that another layer also gives
    had no test of their own (mutants Z02, Z22 and Z29 of the audit lived). Each is called
    here directly, without the layer above it."""

    def _staged_job(self, tmp_path):
        stg, lib = tmp_path / "stg 一時 [x]", tmp_path / "伊豆沼 [FINAL] 50% x"
        stg.mkdir()
        lib.mkdir()
        src = lib / "p (2).tif"
        src.write_bytes(b"ORIGINAL")
        staged = "abcd1234_0123456789ab_p (2).tif"
        (stg / staged).write_bytes(b"COMPRESSED")
        job = cz.Job(src=str(src), write_dst=str(stg / staged), final_dst=str(src), name=src.name)
        return stg, src, staged, job

    def test_move_staged_drops_the_staged_file_of_an_unlanded_source(self, tmp_path):
        """Z02: _run_group puts a result that is not OK/WARN in unlanded_srcs (a no-gain SKIP
        whose drop failed); _move_staged must drop its staged file, never land it -- even when
        nothing else (no failed gate) says so."""
        stg, src, staged, job = self._staged_job(tmp_path)
        st = os.stat(src)
        skipped = cz.JobResult(f"SKIP (no gain: 8 B -> 10 B, +25.0% - original kept) | {src.name}",
                               src.name, str(src), src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        run = compress_run("--mode", "8", "--staging-dir", str(stg))
        outcome = cz._GroupOutcome(staging_map={str(src).lower(): staged},
                                   unlanded_srcs={str(src).lower()}, integrity_failed_dst=set(),
                                   results=[(job, skipped)])
        cz._move_staged(run, [job], str(src.parent), outcome)
        assert src.read_bytes() == b"ORIGINAL", "the output of a SKIP landed"
        assert os.listdir(stg) == [] and run.err == 0

    def test_keep_original_job_skips_a_tiff_whose_tif_exists(self, tools, tmp_path):
        """Z22: modes 0/9, photo.tiff next to photo.tif (an earlier output, or another photo):
        without --overwrite it is SKIP (exists) at planning, before any work."""
        d = tmp_path / "伊豆沼 [FINAL] 50% x"
        d.mkdir()
        tif, tiff = d / "p (2).tif", d / "p (2).tiff"
        tif.write_bytes(b"THE TIF")
        tiff.write_bytes(b"THE TIFF")
        run = compress_run("--mode", "9")
        f = tw.FoundFile(str(tiff), tiff.name, str(d), 8, os.stat(tiff).st_mtime_ns)
        job = cz._keep_original_job(run, f, str(tif), str(tif), "Uncompressed",
                                    {str(tiff).lower(): "Uncompressed"})
        assert job is None
        assert run.skip == 1 and ("INFO", f"[1/0] SKIP (exists) | {tiff.name}") in run.log.lines, \
            run.log.lines
        assert tif.read_bytes() == b"THE TIF" and tiff.read_bytes() == b"THE TIFF"

    def test_remove_default_staging_removes_only_an_empty_folder(self, tmp_path):
        """Z29: the run's own mode 8 staging folder goes at the end only when empty: a copy kept
        because its original vanished (owner's decision 42) is in it."""
        stg = tmp_path / "伊豆沼 [x]" / "_cs8_abcd1234"
        stg.mkdir(parents=True)
        kept = stg / "abcd1234_0123456789ab_p (2).tif"
        kept.write_bytes(b"THE ONLY COPY")
        run = compress_run("--mode", "8")
        run.staging = str(stg)
        run.created_default_staging = True
        cz._remove_default_staging(run)
        assert kept.read_bytes() == b"THE ONLY COPY"
        assert ("WARN", f"NOTE: 1 file(s) left in temporary staging: {stg}") in run.log.lines
        kept.unlink()
        cz._remove_default_staging(run)
        assert not stg.exists()


class TestSourceCheckedBeforeEverySwap:
    """Audit round 35: tw.source_state, right before every swap over a source and every delete
    of one, without the tools (the real runs are in test_auditfix_r1_landing.py)."""

    def test_source_state(self, tmp_path):
        p = tmp_path / "伊豆沼 [x] 50%.tif"
        p.write_bytes(b"ORIGINAL")
        st = os.stat(p)
        assert tw.source_state(str(p), st.st_size, st.st_mtime_ns) == "same"
        assert tw.source_state(str(p), st.st_size + 1, st.st_mtime_ns) == "changed"
        assert tw.source_state(str(p), st.st_size, st.st_mtime_ns + 1) == "changed"
        assert tw.source_state(str(p), None, None) == "unknown", "nothing recorded is no proof"
        assert tw.source_state(str(tmp_path / "gone.tif"), 1, 1) == "gone"
        assert tw.source_state(str(tmp_path / "no folder" / "x.tif"), 1, 1) == "gone"

    def test_the_worker_refuses_a_mode9_original_that_is_not_the_one_planned(self, tools, photo):
        st = os.stat(photo)
        photo.write_bytes(b"EDITED AFTER THE PLAN")
        sibling = str(photo) + ".abcd1234_0123456789ab.tif"
        r = job(compress_run("--mode", "9"), photo, write_dst=sibling,
                keep_dir=str(photo.parent / "OLD_TIFFs"), src_length=st.st_size, src_mtime_ns=st.st_mtime_ns)
        assert r.result == (f"ERROR (the original changed after it was planned - left as it is) | "
                            f"{photo.name}")
        assert tools.magick_calls == [] and not os.path.exists(sibling)

    def test_every_result_carries_the_source_as_the_worker_read_it(self, tools, photo, tmp_path):
        st = os.stat(photo)
        out = tmp_path / "ZIP [x]" / photo.name
        out.parent.mkdir()
        r = job(compress_run("--mode", "1"), photo, write_dst=out, final_dst=out)
        assert r.result.startswith("OK (") and (r.src_length, r.src_mtime_ns) == (st.st_size, st.st_mtime_ns)

    def test_a_kept_copy_survives_the_interrupt_cleanup(self, tmp_path):
        """cleanup_after_stop removes this run's staged files by their prefix: never a copy kept
        because its original vanished (it is named in an ERROR line)."""
        stg = tmp_path / "stg 一時 [x]"
        stg.mkdir()
        run = compress_run("--mode", "8", "--staging-dir", str(stg))
        run.cleanup_dirs.append(str(stg))
        kept = stg / tw.staged_name(run.run_id, "p (2).tif")
        other = stg / tw.staged_name(run.run_id, "q.tif")
        kept.write_bytes(b"KEPT")
        other.write_bytes(b"STAGED")
        sibling = tmp_path / "p.tif.abcd1234_0123456789ab.tif"
        sibling.write_bytes(b"KEPT TOO")
        run.kept_copies.update({str(kept), str(sibling)})
        run.temp_files.add(str(sibling))
        cz.cleanup_after_stop(run)
        assert kept.exists() and sibling.exists() and not other.exists()

    def test_the_restore_runs_first_with_ctrl_c_held(self, tmp_path, monkeypatch):
        """F2-2-05: the originals come back before anything else is cleaned, and a Ctrl+C
        during that step does not cut it short (the real two-Ctrl+C run: test_ctrl_c.py)."""
        import signal
        d = tmp_path / "伊豆沼 [x]"
        (d / "OLD_TIFFs").mkdir(parents=True)
        src, backup = d / "p.tif", d / "OLD_TIFFs" / "p.tif"
        backup.write_bytes(b"ORIGINAL")
        run = compress_run("--mode", "9")
        run.moved_originals.append({"backup": str(backup), "original": str(src), "final_dst": str(src)})
        seen, order = [], []
        real_cleanup = tw.cleanup_run_files

        def rename(a, b):
            seen.append(signal.getsignal(signal.SIGINT))
            order.append("restore")
            return os.replace(a, b)
        monkeypatch.setattr(cz.os, "rename", rename)
        monkeypatch.setattr(tw, "cleanup_run_files", lambda *a, **k: (order.append("cleanup"),
                                                                       real_cleanup(*a, **k)))
        before = signal.getsignal(signal.SIGINT)
        cz.cleanup_after_stop(run)
        assert src.read_bytes() == b"ORIGINAL"
        assert seen == [signal.SIG_IGN] and order == ["restore", "cleanup"]
        assert signal.getsignal(signal.SIGINT) is before, "the Ctrl+C handler was not put back"


# ---------------------------------------------------------------------------
# tiff_workflow.common: the gates fail closed
# ---------------------------------------------------------------------------

def probe(timed_out=False, rc=0, lines=()):
    return lambda args, timeout=30: tw.MagickResult(timed_out, rc, list(lines))


def deflate_tiff(compression=8, damage=False, width=16, height=16, pages=None):
    """An 8-bit gray TIFF, one strip per page, little-endian, written with the standard
    library: Deflate (8) or uncompressed (1). `pages`: [(width, height, SubfileType or None)]
    (default one page of width x height). `damage` flips one byte in the middle of page 0's
    Deflate stream."""
    pages = pages or [(width, height, None)]
    out = bytearray(b"II*\0" + struct.pack("<I", 8))
    for i, (w, h, subfile) in enumerate(pages):
        pixels = bytes((x * 7 + y * 13 + i) & 0xFF for y in range(h) for x in range(w))
        strip = zlib.compress(pixels) if compression == 8 else pixels
        if damage and i == 0:
            strip = bytearray(strip)
            strip[len(strip) // 2] ^= 0xFF
            strip = bytes(strip)
        tags = [] if subfile is None else [(254, 4, subfile)]
        tags += [(256, 3, w), (257, 3, h), (258, 3, 8), (259, 3, compression), (262, 3, 1),
                 (273, 4, 0), (277, 3, 1), (278, 3, h), (279, 4, len(strip))]
        ifd_at = len(out)
        data_at = ifd_at + 2 + 12 * len(tags) + 4
        strip += b"\0" * (len(strip) & 1)       # the next IFD on a word boundary
        nxt = 0 if i == len(pages) - 1 else data_at + len(strip)
        out += struct.pack("<H", len(tags))
        for code, typ, value in tags:
            value = data_at if code == 273 else value
            field = struct.pack("<HI", value, 0)[:4] if typ == 3 else struct.pack("<I", value)
            out += struct.pack("<HHI", code, typ, 1) + field
        out += struct.pack("<I", nxt) + strip
    return bytes(out)


def tiled_tiff(variant):
    """A one-page 8-bit gray Deflate TIFF with malformed tile tags, written with the standard
    library: "no_length" (TileWidth, no TileLength), "zero_width" (TileWidth 0), "empty_width"
    (TileWidth with count 0), "zero_size" (ImageWidth 0, strips)."""
    tile = zlib.compress(bytes(16 * 16))
    tags = [(256, 3, 1, 0 if variant == "zero_size" else 16), (257, 3, 1, 16), (258, 3, 1, 8),
            (259, 3, 1, 8), (262, 3, 1, 1), (277, 3, 1, 1)]
    if variant == "zero_size":
        tags += [(273, 4, 1, None), (278, 3, 1, 16), (279, 4, 1, len(tile))]
    else:
        tags += [(322, 3, 0 if variant == "empty_width" else 1, 0 if variant == "zero_width" else 16)]
        if variant != "no_length":
            tags += [(323, 3, 1, 16)]
        tags += [(324, 4, 1, None), (325, 4, 1, len(tile))]
    data_at = 8 + 2 + 12 * len(tags) + 4
    out = bytearray(b"II*\0" + struct.pack("<I", 8) + struct.pack("<H", len(tags)))
    for code, typ, count, value in sorted(tags):
        value = data_at if value is None else value
        field = struct.pack("<HH", value, 0) if typ == 3 else struct.pack("<I", value)
        out += struct.pack("<HHI", code, typ, count) + field
    return bytes(out + struct.pack("<I", 0) + tile)


class TestGatesFailClosed:
    """A gate that authorises destroying data: a timeout, a non-zero exit or output that
    cannot be parsed is a failure, never a pass."""

    def test_page_count(self, monkeypatch):
        monkeypatch.setattr(tw, "magick_probe", probe(timed_out=True, rc=-1))
        assert tw.tiff_page_count("x").error == "timeout"
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["", " "]))
        assert tw.tiff_page_count("x").error == "failed"
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["???"]))
        pc = tw.tiff_page_count("x")
        assert not pc.ok and pc.error == "parse:???"
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["3", "3", "3"]))
        assert tw.tiff_page_count("x").count == 3

    def test_page_count_reads_the_directories_not_the_pixels(self, monkeypatch):
        """v3.1: `identify -ping`. Without it every page was decoded: a healthy 700 MB scan
        ran past the timeout on a busy machine and was reported as possibly corrupted."""
        sent = []

        def fake(args, timeout=30):
            sent.append(([str(a) for a in args], timeout))
            return tw.MagickResult(False, 0, ["2", "2"])
        monkeypatch.setattr(tw, "magick_probe", fake)
        assert tw.tiff_page_count(r"E:\伊豆沼 [x]\50%off.tif", 45) == tw.PageCount(True, 2, "")
        assert sent == [(["identify", "-ping", "-format", "%n\\n", r"E:\伊豆沼 [x]\50%off.tif"], 45)]

    def test_zip_integrity(self, monkeypatch, tmp_path):
        f = tmp_path / "伊豆沼 [FINAL] x" / "a (1).tif"
        f.parent.mkdir()
        f.write_bytes(deflate_tiff())
        for bad in (probe(timed_out=True, rc=-1), probe(rc=1), probe(rc=-1)):
            monkeypatch.setattr(tw, "magick_probe", bad)
            assert tw.zip_integrity(str(f)) is False
        monkeypatch.setattr(tw, "magick_probe", probe(rc=0))
        assert tw.zip_integrity(str(f)) is True

    @pytest.mark.parametrize("case", ["not_a_tiff", "damaged", "short", "not_deflate", "missing"])
    def test_zip_integrity_proves_the_deflate_streams_whatever_magick_says(
            self, monkeypatch, tmp_path, case):
        """Audit round 37: the decode passed a strip damaged in its middle (magick exits 0
        with other pixels), and modes 0/9 land a copy on that gate alone. tiffraw inflates
        every strip to its end first; anything it cannot vouch for is False even when the
        decode says yes."""
        f = tmp_path / "伊豆沼 [FINAL] x" / "a (1).tif"
        f.parent.mkdir()
        data = {"not_a_tiff": b"x", "damaged": deflate_tiff(damage=True),
                "short": deflate_tiff()[:-3], "not_deflate": deflate_tiff(compression=1),
                "missing": None}[case]
        if data is not None:
            f.write_bytes(data)
        decoded = []
        monkeypatch.setattr(tw, "magick_probe", lambda args, timeout=30: decoded.append(args)
                            or tw.MagickResult(False, 0, []))
        assert tw.zip_integrity(str(f)) is False
        assert decoded == [], "the stream check runs first: no decode of a file it refuses"

    @pytest.mark.parametrize("variant", ["no_length", "zero_width", "empty_width", "zero_size"])
    def test_zip_integrity_is_false_on_malformed_tiles_never_an_exception(
            self, monkeypatch, tmp_path, variant):
        """Round 37 checker S-3: tiffraw raised TypeError / ZeroDivisionError / IndexError on
        these, past zip_integrity's except -- the restore after Ctrl+C logged RESTORE FAILED and
        left the bad file in the photo's place."""
        f = tmp_path / "伊豆沼 [FINAL] x" / "a 50%off (1).tif"
        f.parent.mkdir()
        f.write_bytes(tiled_tiff(variant))
        monkeypatch.setattr(tw, "magick_probe", lambda args, timeout=30: tw.MagickResult(False, 0, []))
        with pytest.raises(tw.tiffraw.TiffRawError):
            tw.tiffraw.check_deflate(str(f))
        assert tw.zip_integrity(str(f)) is False
        assert tw.thumbnail_page_problem(str(f), 64) != ""

    @pytest.mark.parametrize("compare", [
        tw.MagickResult(True, -1, []), tw.MagickResult(False, 2, ["0"]), tw.MagickResult(False, -1, ["0"]),
        tw.MagickResult(False, 0, []), tw.MagickResult(False, 0, ["nan?"]), tw.MagickResult(False, 1, ["0.25"]),
    ])
    def test_pixel_identical(self, monkeypatch, tmp_path, compare):
        a, b = tmp_path / "a.tif", tmp_path / "b 50%.tif"
        a.write_bytes(b"x")
        b.write_bytes(b"x")
        seen = []

        def fake(args, timeout=30):
            seen.append(list(args))
            if args[0] == "identify":
                return tw.MagickResult(False, 0, ["1"])
            return compare
        monkeypatch.setattr(tw, "magick_probe", fake)
        assert tw.pixel_identical(str(a), str(b)) is False
        cmp_call = next(c for c in seen if c[0] == "compare")
        assert cmp_call[4] == str(b).replace("%", "%%") + "[0]", "a '[n]' spec needs '%' escaped"

    def test_pixel_identical_needs_the_same_page_count_and_every_page(self, monkeypatch, tmp_path):
        a, b = tmp_path / "a.tif", tmp_path / "b.tif"
        a.write_bytes(b"x")
        b.write_bytes(b"x")
        counts = {str(a): 2, str(b): 1}
        compared = []

        def fake(args, timeout=30):
            if args[0] == "identify":
                return tw.MagickResult(False, 0, [str(counts[args[-1]])])
            compared.append(args[3])
            return tw.MagickResult(False, 0, ["0"])
        monkeypatch.setattr(tw, "magick_probe", fake)
        assert tw.pixel_identical(str(a), str(b)) is False, "a page-short copy is not identical"
        counts[str(b)] = 2
        assert tw.pixel_identical(str(a), str(b)) is True
        assert compared == [f"{a}[0]", f"{a}[1]"]

    def test_extra_pages(self, monkeypatch):
        monkeypatch.setattr(tw, "magick_probe", probe(rc=1, lines=["|10|10", "REDUCEDIMAGE|2|2"]))
        assert tw.tiff_has_only_subfile_pages("x", 2) is False
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["|10|10"]))
        assert tw.tiff_has_only_subfile_pages("x", 2) is False, "fewer lines than pages"
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["|10|10", "MASK|10|10"]))
        assert tw.tiff_has_only_subfile_pages("x", 2, ("REDUCEDIMAGE", "REDUCED")) is False
        assert tw.tiff_has_only_subfile_pages("x", 2) is True, "the helper's default list allows MASK"
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["|10|10", "PAGE|4|4"]))
        assert tw.tiff_has_only_subfile_pages("x", 2, ("REDUCEDIMAGE", "REDUCED")) is True, \
            "a strictly smaller page is a thumbnail whatever magick stamped on it"
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["|10|10", "|10|10"]))
        assert tw.tiff_has_only_subfile_pages("x", 2, ("REDUCEDIMAGE", "REDUCED")) is False

    def test_sample_layout(self, monkeypatch):
        def says(rc, text):
            monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (rc, text)))
        def refused(why):
            with pytest.raises(tw.ToolError):
                tw.tiff_sample_layout("x")
        says(1, "[IFD0] PhotometricInterpretation: 2\n")
        refused("exit 1")
        says(0, "[IFD0] SamplesPerPixel: 3\n")
        refused("no photometric = unknown layout")
        says(0, "[IFD1] PhotometricInterpretation: 2\n")
        refused("no IFD0")
        says(0, "[IFD0] PhotometricInterpretation: 2\n[IFD2] PhotometricInterpretation: 2\n")
        refused("a gap in the IFD numbering")
        monkeypatch.setattr(tw, "exiftool", lambda args, merge_stderr=False, check=True: 1 / 0)
        refused("an exception of the call itself")
        says(0, "[IFD0]  SamplesPerPixel: 4\n[IFD0]  PhotometricInterpretation: 2\n"
                "[IFD0]  ExtraSamples: 0\n[IFD0]  BitsPerSample: 16 16 16 16\n"
                "[IFD1]  PhotometricInterpretation: 1\n")
        assert tw.tiff_sample_layout("x") == ["rgb/4/16,16,16,16/1/", "gray/1/1/1/"]

    def test_tiff_facts(self, monkeypatch):
        """v3.1 phase 4: one read of the source. A layout it cannot vouch for is pages=None
        (the caller refuses the rewrite) without losing the compression; exiftool failing
        raises."""
        def says(rc, text):
            monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (rc, text)))
        says(0, "[IFD0] Compression: Adobe Deflate\n[IFD0] SamplesPerPixel: 3\n"
                "[IFD0] PhotometricInterpretation: 2\n[IFD0] BitsPerSample: 8 8 8\n"
                "[IFD1] PhotometricInterpretation: 2\n[IFD0] SubfileType: 0\n[IFD1] SubfileType: 1\n")
        assert tw.tiff_facts("x") == tw.TiffFacts("Adobe Deflate", ["rgb/3/8,8,8/1/", "rgb/1/1/1/"], {0: 0, 1: 1},
                                                  present=frozenset())
        says(0, "[IFD0] Compression: LZW\n[IFD0] SamplesPerPixel: 3\n")
        assert tw.tiff_facts("x") == tw.TiffFacts("LZW", None, {}, present=frozenset()), \
            "no photometric: no layout"
        says(0, "[IFD0] PhotometricInterpretation: 1\n")
        assert tw.tiff_facts("x").compression == "", "no compression tag: empty, the caller refuses"
        says(1, "[IFD0] Compression: LZW\n")
        with pytest.raises(tw.ToolError):
            tw.tiff_facts("x")
        calls = []
        monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: calls.append(args) or (0, "")))
        tw.tiff_facts("E:\\伊豆沼 [x]\\a 50%.tif")
        assert len(calls) == 1 and calls[0][-1] == "E:\\伊豆沼 [x]\\a 50%.tif"
        assert "-n" not in calls[0] and "-IFD0:Compression" in calls[0] and "-SubfileType#" in calls[0]

    def test_ifd0_compression(self, monkeypatch):
        """v3.1: the value, or ToolError -- never an empty value that reads as "not
        compressed"."""
        def says(rc, text):
            monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (rc, text)))
        says(0, "Adobe Deflate\n")
        assert tw.ifd0_compression("x") == "Adobe Deflate"
        says(1, "Uncompressed\n")
        with pytest.raises(tw.ToolError) as e:
            tw.ifd0_compression("x")
        assert e.value.exit_code == 1 and e.value.output == "Uncompressed\n"
        says(0, "\n")
        with pytest.raises(tw.ToolError):
            tw.ifd0_compression("x")

    def test_the_batch_reads(self, monkeypatch):
        """One exiftool call per chunk of files. max_image_pixels uses what a batch printed
        even when exiftool exits 1 (one file of it unreadable); a file it did not report
        counts as the largest size. get_compression_map drops a failed chunk: its files are
        then probed one by one."""
        a, b = "E:\\伊豆沼 [x]\\a 50%.tif", "E:\\伊豆沼 [x]\\b (2).tif"
        printed = "E:/伊豆沼 [x]\ta 50%.tif\t4000\t3000\n"
        monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (1, printed)))
        assert tw.max_image_pixels([a]) == 12_000_000
        assert tw.max_image_pixels([a, b]) == tw.UNKNOWN_IMAGE_PIXELS
        monkeypatch.setattr(tw, "exiftool", tool_fails)
        assert tw.max_image_pixels([a]) == tw.UNKNOWN_IMAGE_PIXELS, "exiftool not started"

        printed = "E:/伊豆沼 [x]\ta 50%.tif\tAdobe Deflate\n"
        monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (0, printed)))
        assert tw.get_compression_map([a]) == {a.lower(): "Adobe Deflate"}
        monkeypatch.setattr(tw, "exiftool", fake_exiftool(lambda args: (1, printed)))
        assert tw.get_compression_map([a]) == {}

    def test_one_reader_of_the_free_memory(self, monkeypatch):
        """v3.1 phase 5: the backends' worker cap and the wizard's memory budget read the
        same two numbers (tw.memory_readings)."""
        from tiff_workflow import wizard as ct
        phys, commit = tw.memory_readings()
        assert phys and commit and phys > 0 and commit > 0, "this machine's memory reads"
        # the free memory moves between two readings: compare on fixed numbers
        monkeypatch.setattr(tw, "memory_readings", lambda: (7 * 2**30, 5 * 2**30))
        if tw.IS_WINDOWS:
            assert tw.available_memory_bytes() == 5 * 2**30
        assert (ct._available_physical_bytes(), ct._available_commit_bytes()) == (7 * 2**30, 5 * 2**30)
        monkeypatch.setattr(tw, "memory_readings", lambda: (None, None))
        assert ct._available_memory_bytes() == (None, None)
        if tw.IS_WINDOWS:
            assert tw.available_memory_bytes() is None

    def test_magick_run(self, monkeypatch):
        """v3.1: what magick printed, or ToolError carrying it and the exit code."""
        answers = []

        def run_captured(cmd, timeout=None, input=None):
            assert timeout is None, "a conversion has no timeout"
            a = answers.pop(0)
            if isinstance(a, BaseException):
                raise a
            return a
        monkeypatch.setattr(tw, "run_captured", run_captured)
        answers.append((0, b"out\r\n", b"warn\n"))
        assert tw.magick_run(["a.tif", "b.tif"]) == "out\nwarn\n"
        answers.append((1, b"", b"magick: unable to open\n"))
        with pytest.raises(tw.ToolError) as e:
            tw.magick_run(["a.tif", "b.tif"])
        assert e.value.exit_code == 1 and e.value.output == "magick: unable to open\n"
        answers.append(FileNotFoundError(2, "not found"))
        with pytest.raises(tw.ToolError) as e:
            tw.magick_run(["a.tif", "b.tif"])
        assert e.value.exit_code == -1 and "not found" in e.value.output

    def test_keep_type_args(self):
        assert tw.magick_keep_type_args(["rgb/3/8,8,8/1/"]) == ["-type", "TrueColor"]
        assert tw.magick_keep_type_args(["rgb/4/8,8,8,8/1/"]) == ["-type", "TrueColor"], "an IR channel"
        assert tw.magick_keep_type_args(["rgb/4/8,8,8,8/1/2"]) == ["-type", "TrueColorAlpha"]
        assert tw.magick_keep_type_args(["rgb/4/8,8,8,8/1/1"]) == [
            "-type", "TrueColorAlpha", "-define", "tiff:alpha=associated"]
        assert tw.magick_keep_type_args(["rgb/3/8,8,8/1/", "gray/1/8/1/"]) == []
        assert tw.magick_keep_type_args(["rgb/3/8,8,8/1/", "rgb/4/8,8,8,8/1/2"]) == []
        assert tw.magick_keep_type_args([]) == []

    def test_layout_kept(self, monkeypatch):
        monkeypatch.setattr(tw, "tiff_sample_layout", tool_fails)
        assert tw.tiff_sample_layout_kept(RGB, "x") is False
        monkeypatch.setattr(tw, "tiff_sample_layout", lambda p: ["gray/1/8/1/"])
        assert tw.tiff_sample_layout_kept(RGB, "x") is False
        monkeypatch.setattr(tw, "tiff_sample_layout", lambda p: RGB + ["rgb/3/8,8,8/1/"])
        assert tw.tiff_sample_layout_kept(RGB, "x") is False, "one page more is not the same file"
        assert tw.tiff_sample_layout_kept(RGB, "x", main_page_only=True) is True
        assert tw.tiff_sample_layout_kept([], "x") is False

    def test_associated_alpha(self, monkeypatch):
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["False"]))
        assert tw.associated_alpha_rewritable("x", ["rgb/4/8,8,8,8/1/1"]) is False
        assert tw.associated_alpha_rewritable("x", ["rgb/4/8,8,8,8/1/2"]) is True, "unassociated: no probe"
        monkeypatch.setattr(tw, "magick_probe", probe(timed_out=True, rc=-1))
        assert tw.associated_alpha_rewritable("x", ["rgb/4/8,8,8,8/1/1"]) is False
        monkeypatch.setattr(tw, "magick_probe", probe(lines=["True", "True"]))
        assert tw.associated_alpha_rewritable("x", ["rgb/4/8,8,8,8/1/1"]) is True

    def test_metadata_container(self, monkeypatch, tmp_path):
        calls = []
        made = {}

        def exiftool(args):
            calls.append(list(args))
            if made.get("write"):
                Path(args[args.index("-o") + 1]).write_bytes(b"MIE")
            return made.get("rc", 0), ""
        monkeypatch.setattr(tw, "exiftool", fake_exiftool(exiftool))
        assert tw.backup_tiff_metadata("a.tif", "b.tif") is None
        assert calls == [], "no container needed: nothing runs"
        with pytest.raises(tw.ToolError):
            tw.backup_tiff_metadata("a.tif", "A.TIF")      # exit 0 without a container
        made["write"] = True
        path = tw.backup_tiff_metadata("50%off.tif", "other.tif")
        assert path and "%" not in path and os.path.exists(path)
        os.remove(path)
        assert "-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet" in calls[-1]
        made["rc"] = 1
        with pytest.raises(tw.ToolError):
            tw.backup_tiff_metadata("a.tif", "a.tif")
        assert not os.path.exists(calls[-1][calls[-1].index("-o") + 1])
        monkeypatch.setattr(tw.tempfile, "gettempdir", lambda: str(tmp_path / "100% temp"))
        # audit round 34: the folder of the file is tried next; with a '%' everywhere, refused
        pct = tmp_path / "伊豆沼 50% [x]"
        with pytest.raises(tw.ToolError, match="'%' in its path"):
            tw.backup_tiff_metadata(str(pct / "a.tif"), str(pct / "a.tif"))

    def test_subfile_markers(self, monkeypatch):
        """v3.1 phase 4: the markers to write come from tiff_facts' read of the source; the
        page count (magick) says how many pages get one."""
        monkeypatch.setattr(tw, "tiff_page_count", lambda p, t=30: tw.PageCount(False, 0, "timeout"))
        assert tw.subfile_marker_args("a", {0: 0}) is None, "page count unreadable: failed"
        monkeypatch.setattr(tw, "tiff_page_count", lambda p, t=30: tw.PageCount(True, 1, ""))
        assert tw.subfile_marker_args("a", {0: 0}) == [], "one page: nothing to put back"
        assert tw.subfile_marker_args("a", None) == []
        monkeypatch.setattr(tw, "tiff_page_count", lambda p, t=30: tw.PageCount(True, 3, ""))
        assert tw.subfile_marker_args("a", None) is None, "markers unread: failed"
        assert tw.subfile_marker_list(1, {0: 0}) == [] and tw.subfile_marker_list(0, {}) == [], \
            "one page: nothing (the wizard's padded restore relies on it; an absent tag cleared " \
            "on a one-page file makes exiftool exit 1)"
        assert tw.subfile_marker_args("a", {0: 0, 2: 4}) == [
            "-IFD0:SubfileType#=0",     # an explicit 0 is kept, not deleted (round 11)
            "-IFD1:SubfileType=",       # a page without the tag gets magick's stamp cleared
            "-IFD2:SubfileType#=4"]

    def test_finish_written_tiff(self, monkeypatch):
        """v3.1.1: the metadata, the markers and the history entry in ONE exiftool command --
        the file is rewritten once (until v3.1.1-rc1, three commands, three rewrites). The
        markers and the history come AFTER the copy, the history with `=` (in one command
        with the copy, `+=` doubles the copied entries, jxl-photo #531). Verdicts from that
        one command; exiftool not started fails all three."""
        seen = []
        answer = [tw.ExifResult(0, "")]

        def commands(cmds):
            seen.append(cmds)
            return [answer[0] for _ in cmds]
        monkeypatch.setattr(tw, "exiftool_commands", commands)
        landed = []         # the entry read back from the written file (round 63): there is none here
        monkeypatch.setattr(tw, "history_recorded", lambda path, when: landed.append((path, when)) or True)
        dst, src = "E:\\伊豆沼 [x]\\a 50%.tif", "C:\\t\\tw_0123.mie"
        assert tw.finish_written_tiff(dst, src, ["-IFD0:SubfileType#=0"], "compress mode 9") == \
            tw.Finished(True, True, True)
        assert len(seen[-1]) == 1, "one command: one rewrite of the file"
        cmd = seen[-1][0]
        restore = tw._restore_metadata_args(src, dst)
        assert cmd[:len(restore) - 1] == restore[:-1] and cmd[-1] == dst
        assert cmd.count("-q") == 1 and cmd.count("-overwrite_original") == 1
        assert cmd[len(restore) - 1] == "-IFD0:SubfileType#=0", "the markers after the copy"
        history = cmd[-2]
        assert history.startswith("-XMP-xmpMM:History={Action=converted,"), \
            "= after the copy: += in the same command doubles the copied entries"
        assert history.endswith(",Parameters=compress mode 9}")
        assert landed[-1][0] == dst and f",When={landed[-1][1]}," in history, "that very entry is looked for"
        monkeypatch.setattr(tw, "history_recorded", lambda path, when: False)
        assert tw.finish_written_tiff(dst, src, [], "x") == tw.Finished(True, True, False)
        monkeypatch.setattr(tw, "history_recorded", lambda path, when: True)
        assert tw.finish_written_tiff(dst, src, [], None) == tw.Finished(True, True, True)
        assert seen[-1] == [restore], "nothing else to write: the copy alone"
        assert tw.finish_written_tiff(dst, src, None) == tw.Finished(True, False, True), \
            "markers that could not be read failed"
        answer[0] = tw.ExifResult(0, "Warning: Error opening file - C:\\t\\tw_0123.mie\n")
        assert tw.finish_written_tiff(dst, src, ["-IFD0:SubfileType#=0"], "x") == \
            tw.Finished(False, True, False), "the source not opened: no metadata, a warning"
        answer[0] = tw.ExifResult(1, "")
        assert tw.finish_written_tiff(dst, src, ["-IFD0:SubfileType#=0"], "x") == \
            tw.Finished(False, False, False)
        answer[0] = tw.ExifResult(0, "Error: XMP format error\n")
        assert tw.finish_written_tiff(dst, src, [], "x") == tw.Finished(True, True, False)
        answer[0] = tw.ExifResult(-1, "")
        assert tw.finish_written_tiff(dst, src, [], "x") == tw.Finished(False, True, False), \
            "a command whose status could not be read failed"
        monkeypatch.setattr(tw, "exiftool_commands", tool_fails)
        assert tw.finish_written_tiff(dst, src, ["-IFD0:SubfileType#=0"], "x") == \
            tw.Finished(False, False, False)

    @pytest.mark.parametrize("written, kept", [
        ("same", True),             # magick carried the IPTC block: left as it is
        ("none", False),            # magick dropped it: copied as before, never lost
        ("other", False),           # something else there: the source wins, as before
        ("unreadable", False),      # cannot tell: copied as before
    ])
    def test_the_iptc_times_are_left_out_only_when_the_written_file_has_them(self, monkeypatch,
                                                                             written, kept):
        """Audit round 32: rewritten by the copy, an IPTC time without a zone gets the
        computer's zone. Left out of the copy only when the written file already holds every one
        of them exactly as the source -- otherwise copied as before."""
        src_times = (("DigitalCreationTime", "15:02:12"), ("TimeCreated", "15:02:12"))
        seen = []
        monkeypatch.setattr(tw, "exiftool_commands", lambda cmds: seen.append(cmds) or
                            [tw.ExifResult(0, "") for _ in cmds])

        def read(path):
            assert path == dst, "the times are read of the WRITTEN file"
            if written == "unreadable":
                tool_fails()
            return {"same": src_times, "none": (),
                    "other": (("TimeCreated", "15:02:12+09:00"),)}[written]
        monkeypatch.setattr(tw, "iptc_times", read)
        monkeypatch.setattr(tw, "history_recorded", lambda path, when: True)
        dst, src = "E:\\伊豆沼 [x]\\a 50%.tif", "C:\\t\\tw_0123.mie"
        assert tw.finish_written_tiff(dst, src, [], "x", src_iptc_times=src_times) == \
            tw.Finished(True, True, True)
        cmd = seen[-1][0]
        excluded = [f"--IPTC:{t}" for t in tw.IPTC_TIME_TAGS]
        if kept:
            i = cmd.index("-all:all#")
            assert cmd[i + 1:i + 1 + len(excluded)] == excluded, cmd
        else:
            assert not set(excluded) & set(cmd), cmd

    def test_a_source_without_iptc_times_reads_nothing_more(self, monkeypatch):
        monkeypatch.setattr(tw, "exiftool_commands", lambda cmds: [tw.ExifResult(0, "") for _ in cmds])
        monkeypatch.setattr(tw, "iptc_times", lambda p: pytest.fail("no read without times to keep"))
        monkeypatch.setattr(tw, "history_recorded", lambda path, when: True)
        assert tw.finish_written_tiff("E:\\a.tif", "E:\\b.tif", [], "x") == tw.Finished(True, True, True)
        assert tw.finish_written_tiff("E:\\a.tif", "E:\\b.tif", [], "x", src_iptc_times=()) == \
            tw.Finished(True, True, True)

    def test_the_iptc_times_are_parsed_from_the_facts_read(self, monkeypatch):
        out = ("[IFD0]          Compression: Uncompressed\n[IFD0]          PhotometricInterpretation: 2\n"
               "[IPTC]          TimeCreated: 15:02:12\n[IPTC]          DigitalCreationTime: 15:02:12\n"
               "[IPTC]          TimeCreated: 99:99:99\n")
        monkeypatch.setattr(tw, "exiftool", lambda args, **k: out)
        facts = tw.tiff_facts("x")
        assert facts.iptc_times == (("DigitalCreationTime", "15:02:12"), ("TimeCreated", "15:02:12")), \
            "the first of a repeated tag, sorted by name"
        assert tw.iptc_times("x") == facts.iptc_times
        assert all(a in tw._FACT_TAGS for a in tw.IPTC_TIME_READ_ARGS), "read in the same exiftool call"

class TestResultKinds:
    """v3.1 (B3): one parser of the result lines, tw.result_kind, for the three tallies."""

    def test_the_first_word_is_the_kind(self):
        K = tw.Kind
        cases = {"OK (Uncompressed -> ZIP) | a.tif": K.OK, "OK+ZIP | a.tif": K.OK,
                 "OK+SKIP-ZIP (exists) | a.tif": K.OK, "SKIP (exists) | a.tif": K.SKIP,
                 "MULTI (3 pages - skipped) | a.tif": K.MULTI, "MISS | a.tif | no JPEG": K.MISS,
                 "WARN (heuristic JPEG match) | a.tif": K.WARN, "DRY (EXIF) | a.tif": K.DRY,
                 "DRY-RUN | a.tif -> a_thumb.jpg": K.DRY, "ERROR (magick) | a.tif | x": K.ERROR,
                 "ERROR | a.tif | x": K.ERROR}
        for line, kind in cases.items():
            assert tw.result_kind(line) is kind, line
        for line in ("EROR (magick) | a.tif", "Ok | a.tif", "OKAY | a.tif", "", "| a.tif"):
            assert tw.result_kind(line) is K.ERROR, f"{line!r}: a misspelt kind is an error"
        assert [k.level for k in K] == ["INFO", "INFO", "WARN", "WARN", "WARN", "INFO", "ERROR"]

    def test_compress_tally(self):
        run = compress_run("--mode", "1")
        run.total = 8
        for line in ("OK (LZW -> ZIP) | a.tif", "SKIP (exists) | b.tif", "MULTI (2 pages) | c.tif",
                     "ERROR (magick) | d.tif | x", "WARN (exiftool failed, ZIP ok) | e.tif",
                     "DRY (LZW -> ZIP) | f.tif", "EROR (typo) | g.tif", "OK (LZW -> ZIP) | h.tif"):
            run.count(line)
        assert (run.ok, run.skip, run.multi, run.err, run.warn, run.dry) == (2, 1, 1, 2, 1, 1)
        assert [lv for lv, _ in run.log.lines] == [
            "INFO", "INFO", "WARN", "ERROR", "WARN", "INFO", "ERROR", "INFO"]
        assert run.log.lines[0][1] == "[1/8] OK (LZW -> ZIP) | a.tif"

    def test_copy_exif_tally(self):
        run = exif_run()
        run.total = 8
        for line in ("OK | a.tif <= a.jpg", "OK+SKIP-ZIP (Adobe Deflate) | b.tif",
                     "OK+ZIP | c.tif", "SKIP (already has EXIF) | d.tif", "MISS | e.tif | none",
                     "ERROR (exiftool EXIF) | f.tif", "WARN (heuristic JPEG match) | g.tif",
                     "MULTI (3 IFDs -- skipped) | h.tif"):
            run.count(line)
        assert (run.ok, run.zip_skip, run.skip, run.miss, run.err, run.warn, run.multi) == \
            (3, 1, 1, 1, 1, 1, 1)
        assert [lv for lv, _ in run.log.lines] == [
            "INFO", "INFO", "INFO", "INFO", "WARN", "ERROR", "WARN", "WARN"]


# ---------------------------------------------------------------------------
# tiff_workflow.common: paths, moves, the command line
# ---------------------------------------------------------------------------

class TestPathsAndMoves:
    def test_exclusion_is_relative_to_the_root(self):
        """Round 14: an absolute match excluded the whole run when a folder ABOVE the root
        (or the root itself) had the name."""
        root = r"E:\Temp\OLD_TIFFs\2019"
        assert tw.path_excluded(root, root, ["OLD_TIFFs", "Temp", "2019"]) is False
        assert tw.path_excluded(root + r"\a", root, ["OLD_TIFFs", "Temp", "2019"]) is False
        assert tw.path_excluded(root + r"\a\old_tiffs\b", root, ["OLD_TIFFs"]) is True
        assert tw.path_excluded(root + r"\My_EXPORT_photos", root, ["_EXPORT"]) is False
        assert tw.path_excluded("E:/Temp/OLD_TIFFs/2019/x/ZIP", "E:/Temp/OLD_TIFFs/2019/", ["zip"]) is True
        assert tw.path_excluded(r"E:\Tempest\zip", r"E:\Temp", ["zip"]) is True, "not under the root: skip"
        assert tw.path_excluded(root + r"\a", root, []) is False

    def test_input_folders_are_taken_once_and_the_missing_ones_apart(self, tmp_path, monkeypatch):
        """v3.1: one resolver for the three backends (tw.resolve_input_dirs)."""
        lib = tmp_path / "伊豆沼 [FINAL] 50% x"
        (lib / "a").mkdir(parents=True)
        (lib / "f.tif").write_bytes(b"x")
        monkeypatch.chdir(lib)
        a, nope, f = str(lib / "a"), str(lib / "nope"), str(lib / "f.tif")
        found, missing = tw.resolve_input_dirs([" a ", "", a.upper(), nope, "nope", r"a\..\a", f])
        assert found == [a] and missing == [nope, f], "a file is not a folder"
        found, missing = tw.resolve_input_dirs(["a", "f.tif", "nope", "F.TIF"], allow_files=True)
        assert found == [a, f] and missing == [nope]
        assert tw.resolve_input_dirs(["."]) == ([str(lib)], [])
        assert tw.resolve_input_dirs([" ", ""]) == ([], [])

    @pytest.mark.parametrize("backend", ["compress", "copy_exif", "thumbnails"])
    def test_a_missing_folder_listed_twice_is_one_error(self, tools, tmp_path, monkeypatch, capsys,
                                                        backend):
        """v3.1 (O3): copy_exif and generate_thumbnails logged and counted it twice,
        compress once. One line, one error, exit code 1 in the three."""
        lib = tmp_path / "伊豆沼 [FINAL] x"
        (lib / "ok").mkdir(parents=True)
        (lib / "ok" / "a.tif").write_bytes(b"ORIGINAL")
        monkeypatch.chdir(lib)
        monkeypatch.setattr(tw, "find_tool", lambda n: n)
        nope = str(lib / "nope")
        dirs = f"{nope};{nope};{lib / 'ok'};{nope.upper()}"
        rc = {"compress": lambda: cz.main(["--mode", "1", "--input-dir", dirs, "--dry-run"]),
              "copy_exif": lambda: cx.main(["--input-dir", dirs, "--dry-run"]),
              "thumbnails": lambda: gt.main(["--input-dir", dirs, "--dry-run"])}[backend]()
        out = capsys.readouterr().out
        assert rc == 1, out
        assert sum("input directory not found" in ln for ln in out.splitlines()) == 1, out
        done = [ln for ln in out.splitlines() if "Done:" in ln]
        assert len(done) == 1 and "| 1 errors" in done[0], out

    @pytest.mark.parametrize("backend", ["compress", "copy_exif", "thumbnails"])
    def test_an_output_dir_that_is_a_file_is_refused_before_anything(self, tools, tmp_path,
                                                                     monkeypatch, capsys, backend):
        """v3.1: one line and exit code 1, before the tools are looked for and before a log
        exists. compress used to end in `FATAL (unhandled error) | FileExistsError`."""
        lib = tmp_path / "伊豆沼 [FINAL] 50% x"
        lib.mkdir()
        (lib / "a.tif").write_bytes(b"ORIGINAL")
        (lib / "a.jpg").write_bytes(b"JPEG")
        not_a_folder = tmp_path / "out 一時 [x].txt"
        not_a_folder.write_bytes(b"MINE")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(tw, "find_tool", lambda n: None)        # not even looked for
        args = ["--input-dir", str(lib), "--output-dir", str(not_a_folder)]
        rc = {"compress": lambda: cz.main(["--mode", "2"] + args),
              "copy_exif": lambda: cx.main(args),
              "thumbnails": lambda: gt.main(args)}[backend]()
        out = capsys.readouterr().out
        assert rc == 1 and f"ERROR: --output-dir is a file, not a folder: {not_a_folder}" in out, out
        assert "FATAL" not in out and "not found in PATH" not in out, out
        assert not (tmp_path / "Logs").exists(), "a refused run made its log"
        assert not_a_folder.read_bytes() == b"MINE" and sorted(os.listdir(lib)) == ["a.jpg", "a.tif"]
        assert tools.magick_calls == [] and tools.exif_calls == []

    def test_a_relative_output_dir_is_judged_against_the_current_folder(self, tmp_path, monkeypatch):
        (tmp_path / "f.txt").write_bytes(b"x")
        (tmp_path / "d").mkdir()
        monkeypatch.chdir(tmp_path)
        assert tw.output_dir_error("f.txt") == f"--output-dir is a file, not a folder: {tmp_path / 'f.txt'}"
        assert tw.output_dir_error("d") == "" and tw.output_dir_error("new") == ""
        assert tw.output_dir_error("") == "" and tw.output_dir_error("  ") == ""

    def test_exclude_folders_takes_names_not_paths(self):
        assert tw.parse_exclude_folders(" _EXPORT ; temp;; ") == ["_EXPORT", "temp"]
        for bad in (r"a\b", "a/b"):
            with pytest.raises(tw.UsageError):
                tw.parse_exclude_folders(bad)

    def test_generated_names_are_short_and_recognised(self):
        """Round 13: two full GUIDs per staged name blew past 260 characters."""
        rid = tw.new_run_id()
        assert len(rid) == 8
        staged = tw.staged_name(rid, "photo.tif")
        sibling = tw.new_temp_sibling_path(r"E:\x\photo.tif", rid)
        assert len(staged) == len("photo.tif") + 22
        assert len(sibling) - len(r"E:\x\photo.tif") == cz.TEMP_SIBLING_CHARS
        assert tw.LEFTOVER_NAME_RE.search(staged) and tw.LEFTOVER_NAME_RE.search(os.path.basename(sibling))
        for photo in ("Scan_20190815_143000.tif", "abcd1234_photo.tif", "photo.tif", "a.b.tif"):
            assert not tw.LEFTOVER_NAME_RE.search(photo), photo

    def test_cleanup_removes_only_this_runs_files(self, tmp_path):
        mine, theirs = tw.new_run_id(), tw.new_run_id()
        for name in (tw.staged_name(mine, "a.tif"), tw.staged_name(theirs, "a.tif"), "a.tif"):
            (tmp_path / name).write_bytes(b"x")
        tw.cleanup_run_files([str(tmp_path), str(tmp_path / "missing")], mine)
        left = sorted(os.listdir(tmp_path))
        assert len(left) == 2 and not any(n.startswith(mine) for n in left)

    def test_replace_takes_a_read_only_destination(self, tmp_path):
        """Round 28 (review): MoveFileEx refuses a read-only destination."""
        src, dst = tmp_path / "new.tif", tmp_path / "photo.tif"
        src.write_bytes(b"NEW")
        dst.write_bytes(b"OLD")
        os.chmod(dst, stat.S_IREAD)
        tw.move_file_replacing(str(src), str(dst))
        assert dst.read_bytes() == b"NEW" and not src.exists()
        assert os.stat(dst).st_mode & stat.S_IWRITE, "the new file is not read-only"

    def test_a_refused_replace_leaves_the_destination_as_it_was(self, tmp_path, monkeypatch):
        src, dst = tmp_path / "new.tif", tmp_path / "photo.tif"
        src.write_bytes(b"NEW")
        dst.write_bytes(b"OLD")
        os.chmod(dst, stat.S_IREAD)

        def refuse(a, b):
            raise PermissionError("in use")
        monkeypatch.setattr(tw.os, "replace", refuse)
        with pytest.raises(OSError):
            tw.move_file_replacing(str(src), str(dst))
        assert dst.read_bytes() == b"OLD"
        assert not os.stat(dst).st_mode & stat.S_IWRITE, "the read-only attribute was not put back"
        os.chmod(dst, stat.S_IWRITE)

    def test_a_move_from_another_volume_copies_next_to_the_destination_first(self, tmp_path, monkeypatch):
        """Round 26: never a copy straight onto the photo's name."""
        src, dst = tmp_path / "stg" / "s.tif", tmp_path / "lib" / "photo.tif"
        src.parent.mkdir()
        dst.parent.mkdir()
        src.write_bytes(b"NEW")
        dst.write_bytes(b"OLD")
        seen = []
        real = tw.move_file_replacing

        def spy(a, b):
            seen.append((os.path.dirname(a), b, Path(b).read_bytes()))
            return real(a, b)
        monkeypatch.setattr(tw, "move_file_replacing", spy)
        other_volume(monkeypatch)
        assert tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True) is None
        assert dst.read_bytes() == b"NEW" and not src.exists()
        assert seen == [(str(dst.parent), str(dst), b"OLD")], \
            "the destination must be whole until the one rename from its own folder"
        assert os.listdir(dst.parent) == ["photo.tif"]

    def test_a_short_copy_never_reaches_the_destination(self, tmp_path, monkeypatch):
        src, dst = tmp_path / "stg" / "s.tif", tmp_path / "photo.tif"
        src.parent.mkdir()
        src.write_bytes(b"NEW DATA")
        dst.write_bytes(b"OLD")
        other_volume(monkeypatch)
        monkeypatch.setattr(tw.shutil, "copy2", lambda a, b: Path(b).write_bytes(b"NE"))
        assert tw.move_file_into_place(str(src), str(dst), "abcd1234", replace=True) \
            == "size mismatch after copy"
        assert dst.read_bytes() == b"OLD" and src.exists()
        assert sorted(os.listdir(tmp_path)) == ["photo.tif", "stg"]

    def _staged(self, tmp_path):
        stg, lib = tmp_path / "stg 伊豆沼 [x]", tmp_path / "lib 50%"
        stg.mkdir()
        lib.mkdir()
        staged = stg / "abcd1234_0123456789ab_photo.tif"
        staged.write_bytes(b"NEW DATA")
        return staged, lib / "photo.tif"

    @pytest.mark.parametrize("same_volume", [True, False])
    def test_land_staged_file(self, tmp_path, monkeypatch, same_volume):
        """The one function every staging loop lands a file with: through
        move_file_into_place, then the destination must exist and have the staged size."""
        if not same_volume:
            other_volume(monkeypatch)
        staged, dest = self._staged(tmp_path)
        dest.write_bytes(b"OLD")
        assert tw.land_staged_file(str(staged), str(dest), "abcd1234", replace=True) is None
        assert dest.read_bytes() == b"NEW DATA" and not staged.exists()
        assert os.listdir(dest.parent) == ["photo.tif"]

    def test_land_staged_file_reports_what_the_move_left(self, tmp_path, monkeypatch):
        staged, dest = self._staged(tmp_path)
        calls = []

        def says(result, leave=None):
            def move(src, dst, run_id, **kw):
                calls.append((src, dst, run_id, kw["replace"]))
                if leave is not None:
                    Path(dst).write_bytes(leave)
                return result
            monkeypatch.setattr(tw, "move_file_into_place", move)
        says(None)
        assert tw.land_staged_file(str(staged), str(dest), "abcd1234", replace=False) \
            == ("missing", "")
        assert calls == [(str(staged), str(dest), "abcd1234", False)], "replace is passed through"
        says(None, leave=b"NEW DAT")
        assert tw.land_staged_file(str(staged), str(dest), "abcd1234", replace=False) == ("size", ""), \
            "one byte short is not the staged file"
        says("copy failed: disk full")
        assert tw.land_staged_file(str(staged), str(dest), "abcd1234", replace=False) \
            == ("error", "copy failed: disk full")
        assert staged.read_bytes() == b"NEW DATA", "a failed move keeps the staged file"

    def test_land_staged_file_without_a_staged_file_or_a_folder(self, tmp_path, monkeypatch):
        staged, dest = self._staged(tmp_path)
        kind, detail = tw.land_staged_file(str(staged) + ".gone", str(dest), "abcd1234", replace=False)
        assert kind == "error" and detail and not dest.exists()
        deeper = dest.parent / "new folder" / "photo.tif"
        kind, detail = tw.land_staged_file(str(staged), str(deeper), "abcd1234", replace=False)
        assert kind == "error" and staged.exists(), "the destination folder is the caller's to make"
        assert not deeper.parent.exists()

    def test_listing_skips_hidden_and_links_and_sorts(self, tmp_path):
        root = tmp_path / "写真 [x]"
        (root / "b").mkdir(parents=True)
        (root / "a").mkdir()
        for rel in ("b/2.tif", "a/1.TIF", "top.tif", "a/hidden.tif"):
            (root / rel).write_bytes(b"x")
        if os.name == "nt":
            subprocess.run(["attrib", "+h", str(root / "a" / "hidden.tif")], check=True)
            (root / "hid").mkdir()
            (root / "hid" / "h.tif").write_bytes(b"x")
            subprocess.run(["attrib", "+h", str(root / "hid")], check=True)
        names = [f.name for f in tw.list_files(str(root), True)]
        assert names == ["1.TIF", "2.tif", "top.tif"] if os.name == "nt" else "top.tif" in names
        assert [f.name for f in tw.list_files(str(root), False)] == ["top.tif"]

    @pytest.mark.skipif(os.name != "nt", reason="Windows' 260-character limit")
    def test_listing_sees_past_260_characters(self, tmp_path):
        """A folder past the limit used to be an "unreadable folder": its files were never
        listed, so nothing said they were skipped."""
        deep = tmp_path / "写真 [x]"
        while len(str(deep)) < 270:
            deep = deep / ("d" * 40)
        os.makedirs("\\\\?\\" + str(deep))
        with open("\\\\?\\" + str(deep / "far.tif"), "wb") as fh:
            fh.write(b"x")
        (tmp_path / "写真 [x]" / "near.tif").write_bytes(b"x")
        try:
            unreadable = []
            found = tw.list_files(str(tmp_path / "写真 [x]"), True, unreadable)
            assert sorted(f.name for f in found) == ["far.tif", "near.tif"] and unreadable == []
            far = next(f for f in found if f.name == "far.tif")
            assert far.path == str(deep / "far.tif") and not far.path.startswith("\\\\")
            assert str(deep) in tw.list_dirs(str(tmp_path / "写真 [x]"), True)
        finally:
            # pytest's own cleanup cannot remove a tree this deep
            import shutil
            shutil.rmtree("\\\\?\\" + str(tmp_path / "写真 [x]"), ignore_errors=True)

    def test_stranded_originals(self, tmp_path):
        """Round 25/28: a backup whose place is empty; a stamp is part of the name unless
        the base is in the backup folder too."""
        d = tmp_path / "写真 [x]"
        old = d / "OLD_TIFFs"
        old.mkdir(parents=True)
        for name in ("gone.tif", "here.tif", "astiff.tiff", "Scan_20190815_143000.tif",
                     "dup.tif", "dup_20260101_101010.tif", "notes.txt"):
            (old / name).write_bytes(b"x")
        (d / "here.tif").write_bytes(b"x")
        (d / "astiff.tif").write_bytes(b"x")
        (d / "dup.tif").write_bytes(b"x")
        got = cz.find_stranded_originals(str(d), True, cz.TOOL_OUTPUT_NAMES, [])
        assert [(os.path.basename(s["backup"]), os.path.basename(s["target"])) for s in got] == [
            ("gone.tif", "gone.tif"), ("Scan_20190815_143000.tif", "Scan_20190815_143000.tif")]
        assert cz.find_stranded_originals(str(tmp_path), False, cz.TOOL_OUTPUT_NAMES, []) == [], \
            "mode 0 only looks at its own depth"


class TestCommandLine:
    """The command line of v3.1 (D3): --kebab-case value, every yes/no as --x / --no-x, no
    abbreviation, names with their exact case (T6). The one of v3.0.0 and the .ps1 backends
    (-Name value, a prefix, any case) is tools/legacy_args.py's: tests/test_legacy_args.py."""

    def test_thumbnail_patterns(self):
        for bad in (["--page", "first"], ["--quality", "0"], ["--quality", "101"]):
            with pytest.raises(tw.UsageError):
                tw.parse_args(bad, gt.PARAMS)
        opt, _ = tw.parse_args(["--page", "all", "--quality", "100"], gt.PARAMS)
        assert opt["page"] == "all" and opt["quality"] == "100"

    def test_binding(self):
        opt, bound = tw.parse_args(["--mode", "9", "--input-dir", r"E:\写真 [x] 50%",
                                    "--no-safe-mode", "--dry-run", "--no-overwrite", "--workers",
                                    "3", "--skip-lzw-as-compressed", "--srgb-profile", "",
                                    "--output-dir=-weird name", "--duplicate-action", "skip"],
                                   cz.PARAMS)
        assert opt["mode"] == 9 and opt["input_dir"] == r"E:\写真 [x] 50%" and opt["workers"] == 3
        assert opt["safe_mode"] is False and opt["dry_run"] is True and opt["overwrite"] is False
        assert opt["skip_lzw_as_compressed"] is True and opt["srgb_profile"] == ""
        assert opt["output_dir"] == "-weird name" and opt["duplicate_action"] == "Skip"
        assert bound == {"mode", "input_dir", "safe_mode", "dry_run", "overwrite", "workers",
                         "skip_lzw_as_compressed", "srgb_profile", "output_dir", "duplicate_action"}
        assert opt["zip_subfolder_name"] == "ZIP" and opt["delete_source"] is False
        assert tw.parse_args([], cz.PARAMS) == ({p.name: p.default for p in cz.PARAMS}, set())

    @pytest.mark.parametrize("argv", [
        ["--mo", "9"], ["--Mode", "9"], ["--MODE", "9"],     # no abbreviation, no other case (T6)
        ["9"], ["--no-such-thing"], ["--workers", "0"], ["--workers", "65"],
        ["--workers", "many"], ["--mode"], ["--safe-mode=1"], ["--safe-mode", "$false"],
        ["--dry-run=perhaps"], ["--no-dry-run=1"], ["--duplicate-action", "Rename"],
        ["--output-dir", "--dry-run"], ["--worker-memory-fraction", "nan"],
    ])
    def test_what_cannot_be_bound_is_refused(self, argv):
        with pytest.raises(tw.UsageError):
            tw.parse_args(argv, cz.PARAMS)

    def test_a_refusal_names_the_option_once(self):
        with pytest.raises(tw.UsageError) as e:
            tw.parse_args(["--workers", "65"], cz.PARAMS)
        assert str(e.value) == "argument --workers: must be from 1 to 64, got 65"
        with pytest.raises(tw.UsageError) as e:
            tw.parse_args(["--page", "first"], gt.PARAMS)
        assert str(e.value) == "argument --page: 'first' is not a valid value"

    def test_the_command_line_of_v3_0_0_is_refused_with_its_translation(self, tmp_path,
                                                                         monkeypatch, capsys):
        """D1: v3.1 does not read -Name value. A .bat of v3.0.0 exits 2 before anything is
        touched, and the message says where the translation is; a line of v3.1 that does not
        bind gets no such note."""
        monkeypatch.chdir(tmp_path)
        for module, argv in ((cz, ["-Mode", "9", "-InputDir", "x"]),
                             (cx, ["-InputDir", "x", "-SafeMode:$false"]),
                             (gt, ["-InputDir", "x", "-Size", "128"])):
            assert module.main(argv) == 2
            out = capsys.readouterr().out
            assert out.startswith("ERROR: ") and "tools/legacy_args.py" in out, out
        assert os.listdir(tmp_path) == [], "a refused run made its log"
        with pytest.raises(tw.UsageError) as e:
            tw.parse_args(["--mode", "9", "--no-such-thing"], cz.PARAMS)
        assert "legacy_args" not in str(e.value)

    def test_a_bad_command_line_exits_2_before_anything_is_touched(self, tmp_path, monkeypatch, capsys):
        monkeypatch.chdir(tmp_path)
        for module in (cz, cx, gt):
            assert module.main(["--no-such-thing"]) == 2
        assert "ERROR: unrecognized arguments: --no-such-thing" in capsys.readouterr().out
        assert os.listdir(tmp_path) == [], "not even a log folder"

    @pytest.mark.parametrize("module, argv", [
        (cz, ["--input-dir", "x"]),                                     # no --mode
        (cz, ["--mode", "10", "--input-dir", "x"]),
        (cz, ["--mode", "1", "--input-dir", "x", "--input-dir-file", "l.txt"]),
        (cx, ["--input-dir", "x", "--input-dir-file", "l.txt"]),
        (cz, ["--mode", "1", "--input-dir", "x", "--exclude-folders", "a\\b"]),
        (cx, ["--input-dir", "x", "--exclude-folders", "a\\b"]),
        (gt, ["--input-dir", "x", "--exclude-folders", "a\\b"]),
        (cz, ["--mode", "1", "--input-dir", "x", "--generate-thumbnail", "--thumb-page", "0"]),
        (gt, ["--input-dir", "x", "--size", "16"]),
        (gt, ["--input-dir", "x", "--format", "gif"]),
    ], ids=["no-mode", "mode-10", "both-inputs-compress", "both-inputs-copy-exif",
            "exclude-path-compress", "exclude-path-copy-exif", "exclude-path-thumbnails",
            "thumb-page-0", "size-16", "format-gif"])
    def test_what_the_command_line_alone_refuses_exits_2(self, tmp_path, monkeypatch, capsys,
                                                         module, argv):
        """v3.1 (T5): a line that cannot run as written exits 2 -- argparse's convention --,
        with one ERROR line, before the tools are looked for and before a log exists. What
        depends on the disk (an --output-dir that is a file, a folder that does not exist)
        stays 1."""
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(tw, "find_tool", lambda n: None)        # not even looked for
        assert tw.EXIT_USAGE == 2
        assert module.main(argv) == 2
        out = capsys.readouterr().out
        assert out.startswith("ERROR: ") and "not found in PATH" not in out, out
        assert os.listdir(tmp_path) == [], "a refused run made its log"

    def test_exiftool_gets_its_arguments_on_stdin(self, monkeypatch):
        """Round 27: its command line -- an argfile path included -- is read in the ANSI
        code page."""
        seen = {}

        def run_captured(cmd, timeout=None, input=None):
            seen["cmd"], seen["input"] = cmd, input
            return seen.get("rc", 0), "ok\r\n".encode(), b"warn"
        monkeypatch.setattr(tw, "run_captured", run_captured)
        out = tw.exiftool(["-s", "G:\\伊豆沼 [FINAL]\\a 50%.tif"], merge_stderr=True)
        assert out == "ok\nwarn"
        assert seen["cmd"][1:] == ["-@", "-"]
        assert seen["input"].decode("utf-8") == "-charset\nfilename=utf8\n-s\nG:\\伊豆沼 [FINAL]\\a 50%.tif\n"
        assert tw.exiftool(["-s", "x.tif"]) == "ok\n", "stderr only when asked for"
        seen["rc"] = 1
        with pytest.raises(tw.ToolError) as e:
            tw.exiftool(["-s", "x.tif"], merge_stderr=True)
        assert (e.value.exit_code, e.value.output) == (1, "ok\nwarn")
        assert tw.exiftool(["-s", "x.tif"], check=False) == "ok\n", \
            "a batch read keeps what one unreadable file did not spoil"

        def not_started(cmd, timeout=None, input=None):
            raise FileNotFoundError(2, "no exiftool")
        monkeypatch.setattr(tw, "run_captured", not_started)
        for check in (True, False):
            with pytest.raises(tw.ToolError) as e:
                tw.exiftool(["-s", "x.tif"], check=check)
            assert e.value.exit_code == -1 and "no exiftool" in e.value.output

    def test_exiftool_commands_in_one_process(self, monkeypatch):
        """v3.1 phase 4: several commands, one exiftool; each command's status and output are
        read between its own markers, and a marker without a number is a failure."""
        seen = {}

        def run_captured(cmd, timeout=None, input=None):
            lines = input.decode("utf-8").split("\n")
            seen["cmd"], seen["lines"] = cmd, lines
            tag = lines[lines.index("-echo3") + 1].split(" ")[0]
            out = f"a\n{tag} 0 0}}\nb\n{tag} 1 1}}\n{tag} 2 }}\n"
            err = f"{tag} 0 0}}\nWarning: Error opening file - x\n{tag} 1 1}}\n"
            return 1, out.encode(), err.encode()
        monkeypatch.setattr(tw, "run_captured", run_captured)
        res = tw.exiftool_commands([["-s", "G:\\伊豆沼 [x]\\a 50%.tif"], ["-q", "b.tif"], ["c.tif"]])
        assert seen["cmd"][1:] == ["-@", "-"]
        lines = seen["lines"]
        assert lines.count("-execute") == 2 and lines.count("-charset") == 3
        assert lines[2:4] == ["-s", "G:\\伊豆沼 [x]\\a 50%.tif"]
        assert res[0] == tw.ExifResult(0, "a\n")
        assert res[1] == tw.ExifResult(1, "b\nWarning: Error opening file - x\n"), \
            "the warning is the second command's, not the first's"
        assert res[2].status == -1, "a marker without a number is a failure"

        def disagree(cmd, timeout=None, input=None):
            lines = input.decode("utf-8").split("\n")
            tag = lines[lines.index("-echo3") + 1].split(" ")[0]
            return 0, f"{tag} 0 0}}\n".encode(), f"{tag} 0 1}}\n".encode()
        monkeypatch.setattr(tw, "run_captured", disagree)
        assert tw.exiftool_commands([["a.tif"]])[0].status == -1, \
            "review V2: the two markers of one command disagree: a failure, not the stdout one"

        def not_started(cmd, timeout=None, input=None):
            raise FileNotFoundError(2, "no exiftool")
        monkeypatch.setattr(tw, "run_captured", not_started)
        with pytest.raises(tw.ToolError):
            tw.exiftool_commands([["a.tif"]])

    def test_thumbnail_goes_through_the_profile_before_strip(self):
        """Round 9: -colorspace alone reinterprets a ProPhoto file's numbers as sRGB."""
        args = tw.thumbnail_magick_args(r"C:\p.icc", 256)
        assert args.index("-profile") < args.index("-strip") < args.index("-thumbnail")
        assert args[args.index("-thumbnail") + 1] == "256x256>"
        assert "-profile" not in tw.thumbnail_magick_args(None, 64)

    def test_thumbnail_frames_need_digits(self, tmp_path):
        """Round 16: name_thumb-old.jpg is not a frame of --page all."""
        for n in ("p [1]_thumb-0.jpg", "p [1]_thumb-12.JPG", "p [1]_thumb-old.jpg", "p [1]_thumb-.jpg",
                  "q_thumb-0.jpg"):
            (tmp_path / n).write_bytes(b"x")
        dest = str(tmp_path / "p [1]_thumb.jpg")
        assert sorted(gt.frame_files(dest)) == ["p [1]_thumb-0.jpg", "p [1]_thumb-12.JPG"]
        assert gt.thumb_exists(dest, True) and not gt.thumb_exists(dest, False)
        for name in ("a_thumb", "a_thumb-0", "a_thumb_v2", "a_thumb_v2-3"):
            assert gt.THUMB_NAME_RE.search(name)
        assert not gt.THUMB_NAME_RE.search("a_thumbnail")


# ---------------------------------------------------------------------------
# generate_thumbnails
# ---------------------------------------------------------------------------

class TestThumbnails:
    @pytest.mark.parametrize("asked, used, said_so", [("64", gt.MAX_PARALLEL, True),
                                                      (str(gt.MAX_PARALLEL + 1), gt.MAX_PARALLEL, True),
                                                      (str(gt.MAX_PARALLEL), gt.MAX_PARALLEL, False),
                                                      ("3", 3, False)])
    def test_more_workers_than_the_limit_is_said_not_silent(self, tools, tmp_path, monkeypatch, capsys,
                                                            asked, used, said_so):
        """v3.1 (O7): --workers accepts up to 64 and at most 16 ran, without a word."""
        lib = tmp_path / "伊豆沼 [FINAL] 50% x"
        lib.mkdir()
        (lib / "a.tif").write_bytes(b"ORIGINAL")
        monkeypatch.chdir(tmp_path)
        monkeypatch.setattr(tw, "find_tool", lambda n: n)
        ran_with = []
        real = tw.run_tasks
        monkeypatch.setattr(tw, "run_tasks", lambda tasks, worker, workers: ran_with.append(workers)
                            or real(tasks, worker, workers))
        rc = gt.main(["--input-dir", str(lib), "--workers", asked, "--dry-run"])
        out = capsys.readouterr().out
        assert rc == 0 and ran_with == [used], out
        line = f"Workers: {asked} asked, {gt.MAX_PARALLEL} used"
        assert (line in out) == said_so, out

    def test_remove_keeps_a_tiff_larger_than_size(self, tmp_path, monkeypatch):
        """Round 28: --remove finds thumbnails by NAME, and a 1200x800 hitchhiker_thumb.tif
        was a photo. This script never writes a thumbnail larger than --size."""
        seen = []

        def says(*lines):
            def fake(args, timeout=30):
                seen.append([str(a) for a in args])
                return tw.MagickResult(False, 0, list(lines))
            monkeypatch.setattr(tw, "magick_probe", fake)
        folder = tmp_path / "伊豆沼 [FINAL] 50%"       # the files are there: each is held open
        folder.mkdir()                              # while it is measured (audit round 55)
        path = str(folder / "hitchhiker_thumb.tif")
        Path(path).write_bytes(b"II")
        says("1200 800")
        assert gt._own_thumbnail(path, 256) == (False, "1200x800 is larger than --size 256")
        assert seen[-1][0] == "identify", "a probe (with a timeout), never a conversion"
        assert seen[-1][-1] == path, "the plain name: a '[0]' would read a '[ ]' twin (round 53)"
        says("256 171")
        assert gt._own_thumbnail(path, 256) == (True, "")
        says("171 257")
        assert gt._own_thumbnail(path, 256) == (False, "171x257 is larger than --size 256"), \
            "the longer side decides"
        says("64 48", "1200 800")
        assert gt._own_thumbnail(path, 256) == (False, "1200x800 is larger than --size 256"), \
            "the largest page decides (round 41's m1)"

    @pytest.mark.parametrize("result", [
        tw.MagickResult(True, -1, []), tw.MagickResult(False, 1, ["64 64"]),
        tw.MagickResult(False, -1, []), tw.MagickResult(False, 0, []),
        tw.MagickResult(False, 0, ["64"]), tw.MagickResult(False, 0, ["64 x"]),
    ])
    def test_remove_keeps_a_tiff_it_cannot_measure(self, tmp_path, monkeypatch, result):
        """Fail closed: a timeout, a non-zero exit or output that is not two numbers."""
        monkeypatch.setattr(tw, "magick_probe", lambda args, timeout=30: result)
        photo = tmp_path / "a_thumb.TIFF"      # it opens: the size alone is at fault (audit round 54)
        photo.write_bytes(b"II")
        assert gt._own_thumbnail(str(photo), 4096) == (False, "size unreadable")

    def test_remove_measures_the_other_formats_too(self, tmp_path, monkeypatch):
        """Audit round 41 (B-3): a hitchhiker_thumb.jpg of 3000x2000 was deleted unread -- this
        test said 'only a .tif thumbnail can be mistaken for a photo' until then. A JPG/PNG is
        one image: its plain path, never '[0]' (it would glob '[FINAL]'), never '%' escaped."""
        seen = []

        def fake(args, timeout=30):
            seen.append([str(a) for a in args])
            return tw.MagickResult(False, 0, ["3000 2000"])
        monkeypatch.setattr(tw, "magick_probe", fake)
        monkeypatch.chdir(tmp_path)
        folder = tmp_path / "伊豆沼 [FINAL] 50%"
        folder.mkdir()
        for name in (str(folder / "a_thumb.jpg"), "a_thumb.PNG", "p [1]_thumb-0.jpeg"):
            Path(name).write_bytes(b"x")
            assert gt._own_thumbnail(name, 256) == (False, "3000x2000 is larger than --size 256")
            assert seen[-1][0] == "identify" and seen[-1][-1] == name

    def test_a_taken_thumbnail_name_is_numbered(self):
        """Round 16: with --output-dir + --recursive the second p_thumb.jpg was reported
        "SKIP (exists)" and never made."""
        files = [tw.FoundFile(f"E:\\r\\{d}\\p.tif", "p.tif", f"E:\\r\\{d}", 1, 1) for d in "abc"]
        log = NoLog()
        pairs = gt._plan(log, files, "E:\\out [x]", "jpg")
        assert pairs == [("E:\\r\\a\\p.tif", "E:\\out [x]\\p_thumb.jpg"),
                         ("E:\\r\\b\\p.tif", "E:\\out [x]\\p_thumb_v2.jpg"),
                         ("E:\\r\\c\\p.tif", "E:\\out [x]\\p_thumb_v3.jpg")]
        assert log.lines == [("WARN", "RENAME (thumbnail name already taken) | p.tif -> p_thumb_v2.jpg"),
                             ("WARN", "RENAME (thumbnail name already taken) | p.tif -> p_thumb_v3.jpg")]
        beside = gt._plan(NoLog(), files, "", "png")
        assert [d for _s, d in beside] == [f"E:\\r\\{d}\\p_thumb.png" for d in "abc"]
        relative = gt._plan(NoLog(), files[:1], "thumbs", "tif")
        assert relative == [("E:\\r\\a\\p.tif", "E:\\r\\a\\thumbs\\p_thumb.tif")]

    def test_what_a_thumbnail_sends_to_magick(self, tmp_path, monkeypatch):
        """Round 13: '%' is expanded in the output name and in an input with a '[n]' suffix;
        a plain input (--page all) is opened literally."""
        calls = []

        def magick_run(args):
            calls.append([str(a) for a in args])
            Path(str(args[-1]).replace("%%", "%")).write_bytes(b"T")
            return ""
        monkeypatch.setattr(tw, "magick_run", magick_run)
        src = str(tmp_path / "伊豆沼 [x] 50%off.tif")
        Path(src).write_bytes(b"not a TIFF")        # it is read first (audit round 55)
        dest = str(tmp_path / "out 100%" / "伊豆沼 [x] 50%off_thumb.jpg")
        cfg = gt.ThumbSettings(64, "85", "jpg", "0", False, None)
        assert gt.make_thumbnail(src, dest, cfg) == \
            "OK | 伊豆沼 [x] 50%off.tif -> 伊豆沼 [x] 50%off_thumb.jpg (1 bytes)"
        call = calls[0]
        assert call[0] == src.replace("%", "%%") + "[0]"
        assert call[-1] == dest.replace("%", "%%")
        assert call[call.index("-quality") + 1] == "85" and "-interlace" in call
        assert call[call.index("-thumbnail") + 1] == "64x64>"
        assert gt.make_thumbnail(src, dest, cfg) == "SKIP (exists) | 伊豆沼 [x] 50%off.tif"
        every_page = cfg._replace(page="all", format="tif")
        tif_dest = dest[:-4] + ".tif"
        gt.make_thumbnail(src, tif_dest, every_page)
        assert calls[-1][0] == src, "a plain input must stay unescaped"
        assert "-quality" not in calls[-1] and calls[-1][-3:-1] == ["-compress", "zip"]
        assert len(calls) == 2
        dry = gt.make_thumbnail(src, dest[:-4] + "_other.jpg", cfg._replace(dry_run=True))
        assert dry == "DRY-RUN | 伊豆沼 [x] 50%off.tif -> 伊豆沼 [x] 50%off_thumb_other.jpg"
        assert len(calls) == 2, "a dry run starts nothing"

        def magick_fails(args):
            raise tw.ToolError("magick exit 1", "\n  magick: no decode delegate \nsecond line\n", 1)
        monkeypatch.setattr(tw, "magick_run", magick_fails)
        assert gt.make_thumbnail(src, dest[:-4] + "_failed.jpg", cfg) == \
            "ERROR (magick failed) | 伊豆沼 [x] 50%off.tif | magick: no decode delegate"


# ---------------------------------------------------------------------------
# Static: what the source of the backends must never contain
# ---------------------------------------------------------------------------

def _tree(name):
    """A module of the package tiff_workflow/ (the wizard is wizard.py)."""
    return ast.parse((REPO / "tiff_workflow" / name).read_text(encoding="utf-8"))


def _calls(tree):
    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, "id", "")
            owner = f.value.id if isinstance(f, ast.Attribute) and isinstance(f.value, ast.Name) else ""
            yield node, owner, name


class TestSourceRules:
    @pytest.mark.parametrize("name", BACKEND_FILES)
    def test_only_the_common_module_starts_a_process(self, name):
        """Every tool call goes through run_captured (no reader threads, round 21) and
        exiftool() (stdin argfile, round 27)."""
        tree = _tree(name)
        imported = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
        assert "subprocess" not in imported
        assert not [1 for _n, owner, _f in _calls(tree) if owner == "subprocess"]

    def test_the_staging_folder_is_read_from_one_place(self):
        """v3.1 (B5): --staging-dir is read once, into run.staging, which mode 8's default
        folder replaces. A step reading the option itself would look in another folder
        than the plan wrote to, and the move skips a file it does not find."""
        readers = set()
        for fn in [n for n in ast.walk(_tree("compress_tiff_zip.py")) if isinstance(n, ast.FunctionDef)]:
            for node in ast.walk(fn):
                if (isinstance(node, ast.Subscript) and isinstance(node.slice, ast.Constant)
                        and node.slice.value == "staging_dir"):
                    readers.add(fn.name)
        assert readers == {"__init__"}, readers

    def test_one_place_runs_subprocess(self):
        tree = _tree("common.py")
        sites = []
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for _node, owner, name in _calls(fn):
                if owner == "subprocess" and name in ("run", "Popen", "call", "check_output"):
                    sites.append(fn.name)
        assert sites == ["run_captured"], sites

    def test_run_captured_starts_no_thread(self, monkeypatch):
        """capture_output=True starts a reader thread per stream on Windows, which can hang
        Thread.start() under memory exhaustion before the timeout is armed (round 21).
        run_captured works with thread creation forbidden, stdin input and a timeout too."""
        import threading

        def no_thread(self, *a, **k):
            raise AssertionError("a reader thread was started")
        monkeypatch.setattr(threading.Thread, "start", no_thread)
        code = "import sys; d = sys.stdin.buffer.read(); sys.stdout.buffer.write(d[::-1]); sys.stderr.write('e')"
        rc, out, err = tw.run_captured([sys.executable, "-c", code], timeout=60, input=b"abc")
        assert (rc, out, err) == (0, b"cba", b"e")
        with pytest.raises(subprocess.TimeoutExpired):
            tw.run_captured([sys.executable, "-c", "import time; time.sleep(30)"], timeout=1)

    def test_a_large_stdin_with_a_timeout_starts_no_thread(self, monkeypatch):
        """Audit round 33: from Python 3.13, subprocess.run(input=..., timeout=...) writes the
        input from a thread on Windows. run_captured hands stdin over as a temp FILE: an input
        far larger than a pipe buffer (4 MB) reaches the program intact, under a timeout, with
        thread creation forbidden."""
        import hashlib
        import threading

        data = bytes(range(256)) * (16 * 1024)   # 4 MiB, every byte value
        assert len(data) == 4 * 1024 * 1024

        def no_thread(self, *a, **k):
            raise AssertionError("a thread was started")
        monkeypatch.setattr(threading.Thread, "start", no_thread)
        code = ("import sys, hashlib; d = sys.stdin.buffer.read(); "
                "sys.stdout.write(str(len(d)) + ' ' + hashlib.sha256(d).hexdigest())")
        rc, out, err = tw.run_captured([sys.executable, "-c", code], timeout=60, input=data)
        assert rc == 0, err
        assert out.decode("ascii").split() == [str(len(data)), hashlib.sha256(data).hexdigest()]

    @pytest.mark.parametrize("name", ALL_FILES)
    def test_probes_have_a_timeout_and_conversions_do_not_probe(self, name):
        """A bare identify/compare has no timeout: a corrupted file hung the whole run."""
        for node, _owner, fname in _calls(_tree(name)):
            if fname != "magick_run" or not node.args:
                continue
            first = node.args[0]
            literals = [e.value for e in ast.walk(first) if isinstance(e, ast.Constant)
                        and isinstance(e.value, str)]
            assert "identify" not in literals and "compare" not in literals, \
                f"{name}:{node.lineno}: use magick_probe for identify/compare"

    def test_the_wizard_never_moves_with_shutil(self):
        """v3.1 phase 6 (W-O8): shutil.move turns into a copy and a delete on a locked file;
        the wizard moves with tw.move_file_into_place, like the backends."""
        for node, owner, fname in _calls(_tree("wizard.py")):
            assert not (owner == "shutil" and fname == "move"), f"wizard.py:{node.lineno}"

    @pytest.mark.parametrize("name", ALL_FILES)
    def test_the_swap_is_one_rename(self, name):
        """os.replace only inside move_file_replacing (which handles a read-only
        destination); never shutil.move, which copies across volumes onto the destination."""
        tree = _tree(name)
        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            for node, owner, fname in _calls(fn):
                assert not (owner == "shutil" and fname == "move"), f"{name}:{node.lineno}"
                if owner == "os" and fname == "replace":
                    assert fn.name == "move_file_replacing", f"{name}:{node.lineno} in {fn.name}"

    @pytest.mark.parametrize("name", ALL_FILES + ["wizard.py"])
    def test_every_landing_says_whether_it_may_replace(self, name):
        """Audit round 42 (P-1): `replace` is a keyword with no default on the two landing
        functions, and every call names it -- a landing that replaces is a decision written at
        the call, never a default nobody chose."""
        for node, _owner, fname in _calls(_tree(name)):
            if fname in ("move_file_into_place", "land_staged_file"):
                assert "replace" in {k.arg for k in node.keywords}, f"{name}:{node.lineno}"

    @pytest.mark.parametrize("name", ALL_FILES)
    def test_compression_is_read_from_ifd0(self, name):
        """Plain -Compression prints one line per IFD: a compressed thumbnail page made an
        uncompressed main image "already compressed" (round 8)."""
        tree = _tree(name)
        # tw.EXIF_COPY_TABLE names the tag to leave it OUT of a copy (audit round 63): nothing is read
        table = {id(n) for a in ast.walk(tree) if isinstance(a, ast.Assign)
                 and ast.unparse(a.targets[0]) == "EXIF_COPY_TABLE" for n in ast.walk(a)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in table:
                if node.value.lstrip("-").lower() == "compression":
                    pytest.fail(f"{name}:{node.lineno}: read -IFD0:Compression")

    @pytest.mark.parametrize("name", BACKEND_FILES)
    def test_the_exit_code_is_mains_return_value(self, name):
        """The wizard gates step 2 on the exit code: an error count that does not reach
        sys.exit reads as success (rounds 5-6)."""
        tree = _tree(name)
        last = tree.body[-1]
        assert isinstance(last, ast.If) and ast.unparse(last.test) == "__name__ == '__main__'"
        assert ast.unparse(last.body[0]) == "sys.exit(main())"
        exits = [n.lineno for n, owner, f in _calls(tree) if owner == "sys" and f == "exit"]
        assert len(exits) == 1, f"{name}: sys.exit outside the entry point at lines {exits}"
        main = next(n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name == "main")
        for ret in [n for n in ast.walk(main) if isinstance(n, ast.Return)]:
            assert ret.value is not None, f"{name}:{ret.lineno}: a bare return exits 0"

    @pytest.mark.parametrize("name", BACKEND_FILES)
    def test_run_functions_never_return_nothing(self, name):
        tree = _tree(name)
        for fn in [n for n in tree.body if isinstance(n, ast.FunctionDef)
                   and n.name in ("run", "run_main", "run_modes", "remove_thumbnails")]:
            for ret in [n for n in ast.walk(fn) if isinstance(n, ast.Return)]:
                assert ret.value is not None, f"{name}:{ret.lineno}: bare return in {fn.name}"
            assert isinstance(fn.body[-1], ast.Return), f"{name}: {fn.name} can fall off its end"

    def test_the_overlay_reader_is_the_wizards(self):
        """One grammar: the wizard plans with the values the backend will run with."""
        from tiff_workflow import wizard as ct
        for fn in ("_overlay_object_pairs", "_overlay_value"):
            assert getattr(ct, fn) is getattr(tw, fn), f"{fn}: v3.1 phase 5, one copy"
        assert ct._SETTINGS_OVERLAY_FILE == tw.SETTINGS_OVERLAY_FILE
        assert ct._SETTINGS_OVERLAY_ENV == tw.SETTINGS_OVERLAY_ENV
