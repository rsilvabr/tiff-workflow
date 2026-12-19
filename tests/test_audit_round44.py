"""Audit round 44 (3.4.0-dev10): Restore OLD_TIFFs (the audit of 2026-12-10: B-2, B-5; round 41's
checker, m6).

- m6: one of two `IPTC:Keywords` removed from the copy read as "its copy differs" -- a value that
  changed -- not as a loss. A list that only got shorter is a loss now (`tw._items_lost`): the
  sentence ends in "lost", the purge says "keep the backup", Restore puts the original back.
- 44.1 (B-2, owner's answer Q2): Restore all with Overwrite = yes replaced whatever was in the
  photo's place -- a photo retouched after it was compressed, keywords a catalogue wrote into the
  copy. Now the purge's gate decides: the backup's compressed copy -> OVERWRITE; a copy that lost
  metadata to it -> OVERWRITE (its copy had lost metadata); anything else -> KEPT, nothing moves.
- 44.2 (B-5): a timestamped backup (x_<stamp>.tif, a photo compressed twice) came back as a new
  photo under the stamped name. With its base backup: both stay, listed. Alone, with a file in
  the base name's place: restored to the base name, through the gate.

Real ImageMagick and exiftool, real compress runs (this version and v3.3.0); every fixture in a
hostile folder (Japanese, [ ], a space, '%', parentheses), built under a plain name and renamed.
"""

import hashlib
import os
import re
import shutil
import sys
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
import tifffile

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

from test_audit_round39 import ROUTES, VICTIM, exif, tag_values  # noqa: E402
from test_audit_round40 import make_scan, v330, v330_compress  # noqa: E402,F401
from test_audit_round41 import C1_IIM, iptc_tags  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
need_tools = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")
PORTRAIT = "portrait [v] 50%.tif"
QUESTION = "Put the originals back over their compressed copies?"


def md5(path) -> str:
    return hashlib.md5(Path(path).read_bytes()).hexdigest()


def mode9(folder: Path, monkeypatch, capsys) -> str:
    """compress mode 9 of this version on `folder`, in this process."""
    from tiff_workflow import compress_tiff_zip as cz
    monkeypatch.chdir(folder.parent)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    rc = cz.main(["--mode", "9", "--input-dir", str(folder), "--workers", "1"])
    out = capsys.readouterr().out
    assert rc == 0, out
    return out


def restore(monkeypatch, capsys, folder: Path, overwrite: bool):
    """The wizard's Restore OLD_TIFFs on `folder`: not "stranded only", Overwrite as given, move
    all, keep the empty folders. dev9 asked "Overwrite existing files ...?" where this version
    asks QUESTION: both get the same answer, so the old code runs its old way. (ok, screen,
    the questions asked)."""
    asked = []

    def answer(prompt=""):
        asked.append(prompt)
        if "Put the originals back" in prompt or "Overwrite existing" in prompt:
            return "y" if overwrite else "n"
        return "y" if "Move all" in prompt else "n"
    monkeypatch.setattr("builtins.input", answer)
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr(ct, "step_folder", lambda c, *a, **k: folder)
    ok = ct.run_undo_old_tiffs(SimpleNamespace(config=ct.ToolConfig()))
    return ok, capsys.readouterr().out, asked


def retouch(path: Path, seed=77):
    """Save another picture over `path` as Photoshop would (Deflate with the predictor: no later
    compress run takes it, so no second backup is made). Built under a plain name."""
    plain = path.parent.parent / f"_plain_retouch_{os.getpid()}.tif"
    pixels = np.random.default_rng(seed).integers(0, 256, size=(48, 64, 3)).astype(np.uint8)
    tifffile.imwrite(str(plain), pixels, photometric="rgb", compression="zlib", predictor=True,
                     metadata=None, software="Adobe Photoshop 26.0")
    os.replace(plain, path)


# --- m6: a list that got shorter is a loss -----------------------------------------------------

def test_items_lost_counts_only_a_list_that_got_shorter():
    assert tw._items_lost(["伊豆沼", "夏"], "伊豆沼") == 1          # exiftool: a list of one is a value
    assert tw._items_lost(["a", "b", "c"], ["c", "a"]) == 1
    assert tw._items_lost(["a", "a"], ["a"]) == 1
    assert tw._items_lost(["a"], []) == 1
    assert tw._items_lost(["a", "b"], ["a", "x"]) == 0               # changed, not only shorter
    assert tw._items_lost(["a", "b"], ["a", "b", "c"]) == 0          # longer
    assert tw._items_lost("a", "b") == 0                             # not a list


def keyword_pair(tmp_path, kept=("伊豆沼",)):
    """(folder, backup, copy): one scan with the keywords 伊豆沼 and 夏 in OLD_TIFFs/, the same
    scan in its place with only `kept`."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_scan(folder / "OLD_TIFFs")
    copy = make_scan(folder)
    exif(backup, "-q", "-overwrite_original", "-IPTC:CodedCharacterSet=UTF8",
         "-IPTC:Keywords=伊豆沼", "-IPTC:Keywords=夏")
    exif(copy, "-q", "-overwrite_original", "-IPTC:CodedCharacterSet=UTF8",
         *[f"-IPTC:Keywords={k}" for k in kept])
    return folder, backup, copy


@need_tools
def test_a_keyword_removed_from_the_copy_is_a_loss(tmp_path):
    """m6 (round 41's checker, k03 case 1b): dev9 said `IPTC:Keywords: ["伊豆沼", "夏"] -> 伊豆沼
    -- its copy differs ... without having lost anything to it`."""
    folder, backup, copy = keyword_pair(tmp_path)
    diff = tw.tiff_metadata_diff(str(backup), str(copy))
    assert diff == ['IPTC:Keywords: ["伊豆沼", "夏"] -> 伊豆沼: 1 of 2 items lost'], diff
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert not match and ct._lost_something(detail), detail
    verdict = ct._purge_verdict((backup, copy, 0))
    assert verdict is not None and verdict[2].endswith(ct._KEEP_IT), verdict


@need_tools
def test_restore_puts_the_original_back_over_a_copy_that_lost_a_keyword(tmp_path, monkeypatch,
                                                                         capsys):
    folder, backup, copy = keyword_pair(tmp_path)
    original = md5(backup)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert f"  OVERWRITE (its copy had lost metadata): {VICTIM}" in out, out
    assert md5(folder / VICTIM) == original and not backup.exists()


# --- 44.1 B-2: only the backup's copy is replaced ------------------------------------------------

@need_tools
def test_restore_keeps_a_photo_retouched_after_it_was_compressed(tmp_path, monkeypatch, capsys):
    """b03 part a. dev9: `OVERWRITE: portrait...` -- the retouched file, the only copy of the new
    version, replaced by the old original; "Done. Moved 2 file(s)." """
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder, name=PORTRAIT)
    make_scan(folder, software="SilverFast 9.0")
    originals = {n: md5(folder / n) for n in (PORTRAIT, VICTIM)}
    mode9(folder, monkeypatch, capsys)
    retouch(folder / PORTRAIT)
    version2 = md5(folder / PORTRAIT)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert md5(folder / PORTRAIT) == version2, out
    assert md5(folder / "OLD_TIFFs" / PORTRAIT) == originals[PORTRAIT], out
    assert f"  KEPT (differs from its backup: PIXEL_DIFF page 0" in out and f"): {PORTRAIT}" in out
    assert f"  OVERWRITE: {VICTIM}" in out and md5(folder / VICTIM) == originals[VICTIM], out
    assert "Done. Moved 1 file(s), kept 1 that differ from their backup." in out, out
    assert "compare the two and keep the one you want" in out, out


@need_tools
def test_restore_keeps_a_copy_a_catalogue_wrote_keywords_into(tmp_path, monkeypatch, capsys):
    """b03b. dev9: `OVERWRITE: ...`, and the keywords and rating were gone."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    original = md5(folder / VICTIM)
    mode9(folder, monkeypatch, capsys)
    exif(folder / VICTIM, "-q", "-overwrite_original", "-XMP-dc:Subject=Izunuma",
         "-XMP-dc:Subject+=夏", "-XMP-xmp:Rating=5", "-IPTC:CodedCharacterSet=UTF8",
         "-IPTC:Keywords=伊豆沼")
    edited = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert md5(folder / VICTIM) == edited, out
    assert md5(folder / "OLD_TIFFs" / VICTIM) == original
    tags = exif(folder / VICTIM, "-s", "-XMP-dc:Subject", "-XMP-xmp:Rating", "-IPTC:Keywords")
    assert "Izunuma, 夏" in tags and "Rating" in tags and "伊豆沼" in tags, tags
    assert f"  KEPT (differs from its backup: METADATA_MISMATCH (" in out, out
    assert "Moved 0 file(s), kept 1 that differ" in out, out


@need_tools
def test_restore_overwrites_the_copy_this_version_wrote(tmp_path, monkeypatch, capsys):
    """A pristine pair: the gate verifies it and the original goes back, as before. (dev9 did the
    same; it asked "Overwrite existing files in parent folder?".)"""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    original = md5(folder / VICTIM)
    mode9(folder, monkeypatch, capsys)
    ok, out, asked = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and f"  OVERWRITE: {VICTIM}\n" in out, out
    assert md5(folder / VICTIM) == original and not (folder / "OLD_TIFFs" / VICTIM).exists()
    assert any(QUESTION in q for q in asked), asked
    assert "Done. Moved 1 file(s)." in out, out


@need_tools
def test_restore_is_the_remedy_for_a_v330_copy_that_lost_35244(tmp_path, monkeypatch, capsys, v330):
    """docs/known_issues.md tells the owner to put the original back over such a copy: the strict
    gate must not refuse it. The restored file has the film's name again."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    original = md5(folder / VICTIM)
    v330_compress(v330, folder)
    assert 35244 not in tag_values(folder / VICTIM)[0]
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert f"  OVERWRITE (its copy had lost metadata): {VICTIM}" in out, out
    assert md5(folder / VICTIM) == original
    assert tag_values(folder / VICTIM)[0][35244] == "Kodak Gold 200"


@need_tools
def test_restore_overwrites_a_v330_copy_with_iptc_that_lost_nothing(tmp_path, monkeypatch, capsys,
                                                                    v330):
    """Round 41: v3.3.0's copy of a Capture One export only gained IPTC:EnvelopeRecordVersion --
    verified, so a plain OVERWRITE, never KEPT."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder, tags=iptc_tags(C1_IIM))
    original = md5(folder / VICTIM)
    v330_compress(v330, folder)
    ok, out, asked = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and f"  OVERWRITE: {VICTIM}\n" in out, out
    assert md5(folder / VICTIM) == original
    assert any(QUESTION in q for q in asked), asked


@need_tools
def test_a_copy_that_changes_while_it_is_compared_is_kept(tmp_path, monkeypatch, capsys):
    """A program saves over the copy while the gate reads it: the verdict is about a file that is
    no longer there. dev9 never compared: it replaced the new save."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    mode9(folder, monkeypatch, capsys)
    real = ct._compare_tiff_metadata

    def compare(old, new):
        result = real(old, new)
        with open(new, "ab") as fh:
            fh.write(b"saved meanwhile")
        return result
    monkeypatch.setattr(ct, "_compare_tiff_metadata", compare)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert (folder / VICTIM).read_bytes().endswith(b"saved meanwhile"), out
    assert (folder / "OLD_TIFFs" / VICTIM).is_file()
    assert f"  KEPT (differs from its backup: it changed while it was compared): {VICTIM}" in out


@need_tools
def test_a_gate_that_cannot_read_keeps_the_file(tmp_path, monkeypatch, capsys):
    """A copy tiffraw cannot read is not verified: kept, never replaced."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    mode9(folder, monkeypatch, capsys)
    place = md5(folder / VICTIM)
    real = tw.tiffraw.read_structure

    def read(path):
        if os.path.normcase(os.fspath(path)) == os.path.normcase(str(folder / VICTIM)):
            raise tw.tiffraw.TiffRawError("cannot read")
        return real(path)
    monkeypatch.setattr(tw.tiffraw, "read_structure", read)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and md5(folder / VICTIM) == place, out
    assert f"  KEPT (differs from its backup: METADATA_UNREADABLE (" in out, out
    assert (folder / "OLD_TIFFs" / VICTIM).is_file()


def test_a_folder_in_the_place_is_not_overwritten_and_says_so(tmp_path, monkeypatch, capsys):
    folder = tmp_path / ROUTES["pct"]
    (folder / "OLD_TIFFs").mkdir(parents=True)
    (folder / "OLD_TIFFs" / VICTIM).write_bytes(b"ORIGINAL")
    (folder / VICTIM).mkdir()
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is False and (folder / VICTIM).is_dir(), out
    assert f"  FAILED: {VICTIM} -- {VICTIM} in the parent folder is not a file: left in " \
           f"OLD_TIFFs" in out, out


# --- 44.2 B-5: a timestamped backup belongs to its base name ------------------------------------

def compressed_twice(tmp_path, monkeypatch, capsys, sub):
    """b03 part b: a scan compressed, saved again uncompressed (version 2), compressed again --
    OLD_TIFFs holds the scan (version 1) and scan_<stamp> (version 2). (folder, v1, v2 md5s,
    the stamped backup)."""
    folder = tmp_path / sub / ROUTES["pct"]
    make_scan(folder, software="VERSION 1")
    v1 = md5(folder / VICTIM)
    mode9(folder, monkeypatch, capsys)
    make_scan(folder, software="VERSION 2")
    v2 = md5(folder / VICTIM)
    mode9(folder, monkeypatch, capsys)
    stamped = [p for p in (folder / "OLD_TIFFs").iterdir() if p.name != VICTIM]
    assert len(stamped) == 1 and tw.STAMPED_BACKUP_RE.match(stamped[0].stem), stamped
    return folder, v1, v2, stamped[0]


@need_tools
@pytest.mark.parametrize("overwrite", [False, True], ids=["keep", "overwrite"])
def test_a_backup_and_its_timestamped_namesake_both_stay(tmp_path, monkeypatch, capsys, overwrite):
    """dev9: `MOVED: 0014_14 (2)_<stamp>.tif` -- a photo that never existed under that name; with
    Overwrite the place got version 1, the OLDER one."""
    folder, v1, v2, stamped = compressed_twice(tmp_path, monkeypatch, capsys, "b")
    place = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite)
    assert ok is True, out
    assert md5(folder / VICTIM) == place and not (folder / stamped.name).exists(), out
    assert md5(folder / "OLD_TIFFs" / VICTIM) == v1 and md5(stamped) == v2
    for name in (VICTIM, stamped.name):
        assert f"  KEPT (more than one backup claims {VICTIM}; move the right one by hand): " \
               f"{name}" in out, out
    assert "kept 2 that share a name with another backup" in out, out


@need_tools
@pytest.mark.parametrize("overwrite", [False, True], ids=["keep", "overwrite"])
def test_a_timestamped_backup_alone_goes_back_to_its_base_name(tmp_path, monkeypatch, capsys,
                                                               overwrite):
    """Its base backup gone (moved by hand): the stamped one is version 2, whose compressed copy
    is in the base name's place. Overwrite = yes: through the gate, onto scan.tif; no: SKIP.
    dev9: `MOVED: <stamped>` next to it, a second photo."""
    folder, v1, v2, stamped = compressed_twice(tmp_path, monkeypatch, capsys, "b")
    shutil.move(str(folder / "OLD_TIFFs" / VICTIM), str(tmp_path / "base moved away.tif"))
    place = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite)
    assert ok is True, out
    assert not (folder / stamped.name).exists(), out
    if overwrite:
        assert f"  OVERWRITE: {stamped.name} -> {VICTIM}" in out, out
        assert md5(folder / VICTIM) == v2 and not stamped.exists()
    else:
        assert f"  SKIP (exists): {stamped.name}" in out, out
        assert md5(folder / VICTIM) == place and md5(stamped) == v2


@need_tools
def test_a_timestamped_backup_alone_is_kept_when_the_base_place_holds_another_photo(
        tmp_path, monkeypatch, capsys):
    """The gate stands between the stamped backup and the base name: a retouched file there is
    kept."""
    folder, v1, v2, stamped = compressed_twice(tmp_path, monkeypatch, capsys, "b")
    shutil.move(str(folder / "OLD_TIFFs" / VICTIM), str(tmp_path / "base moved away.tif"))
    retouch(folder / VICTIM)
    place = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and md5(folder / VICTIM) == place and md5(stamped) == v2, out
    assert f"  KEPT (differs from its backup: PIXEL_DIFF page 0" in out and f"): {VICTIM}" in out


def test_a_stamped_name_with_no_base_anywhere_is_the_photo_s_own(tmp_path, monkeypatch, capsys):
    """A phone's IMG_20190815_143000.tif: no base backup and nothing at IMG.tif -- the stamp is its
    own name (the stranded check's rule), restored under it as before."""
    folder = tmp_path / ROUTES["pct"]
    (folder / "OLD_TIFFs").mkdir(parents=True)
    phone = folder / "OLD_TIFFs" / "IMG_20190815_143000.tif"
    phone.write_bytes(b"PHONE")
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=False)
    assert ok is True and (folder / "IMG_20190815_143000.tif").read_bytes() == b"PHONE", out
    assert not (folder / "IMG.tif").exists()


def test_restore_targets_reads_the_one_rule(tmp_path):
    """_restore_targets maps through tw.backup_counterparts: a .tiff base backup claims the
    stamped .tif too; the photo's own stamped name stays when its own place is taken."""
    folder = tmp_path / ROUTES["pct"]
    old = folder / "OLD_TIFFs"
    old.mkdir(parents=True)
    for n in ("a [1].tiff", "a [1]_20261211_101500.tif", "IMG_20190815_143000.tif"):
        (old / n).write_bytes(b"x")
    (folder / "IMG_20190815_143000.tif").write_bytes(b"its copy")
    (folder / "IMG.tif").write_bytes(b"another photo named IMG")
    t = ct._restore_targets(folder, sorted(old.iterdir()))
    assert t[old / "a [1]_20261211_101500.tif"] == folder / "a [1].tiff"
    assert t[old / "a [1].tiff"] == folder / "a [1].tiff"
    assert t[old / "IMG_20190815_143000.tif"] == folder / "IMG_20190815_143000.tif"


# --- the dev number has two digits ----------------------------------------------------------------

def test_the_version_filters_of_known_issues_do_not_list_dev10_to_dev19():
    """Every `-if` of docs/known_issues.md matches a version followed by its space (the History's
    SoftwareAgent is "tiff-workflow <version> (<url>)"): `3.4.0-dev1 ` must not read 3.4.0-dev10.
    A guard for the rounds to come (dev9 passes it: no filter changed). Round 45 lists dev10 on
    purpose (its bugs were still in dev10): the dev numbers a filter matches run without a
    gap -- `dev1 ` reading dev10 would be {1, 10} -- and never reach the current version."""
    text = (ROOT / "docs" / "known_issues.md").read_text(encoding="utf-8")
    filters = set(re.findall(r"HistorySoftwareAgent =~ /(.+?)/", text))
    assert filters, "no version filter found"
    agent = "tiff-workflow {} (https://github.com/rsilvabr/tiff-workflow)"
    for f in filters:
        rx = re.compile(f)
        hit = {n for n in range(1, 20) if rx.search(agent.format(f"3.4.0-dev{n}"))}
        assert not hit or hit == set(range(min(hit), max(hit) + 1)), (f, sorted(hit))
        assert not rx.search(agent.format(tw.TOOLKIT_VERSION)), f
    assert any(re.search(f, agent.format("3.4.0-dev1")) for f in filters)
    # the current version parses, and is 3.4.0 or one of its development versions or later (a
    # development version until v3.4.0, round 62's release commit)
    assert ct._version_key(tw.TOOLKIT_VERSION) >= (3, 4, 0, 0)
    assert ct._version_key("v3.4.0-dev10-exe1") == (3, 4, 0, 0)


# --- fix pass B-1: a copy that lost something AND was edited is kept ------------------------------
# The checker's cases a1-a3 (261211_round44_checker_report.md). e280c12 replaced each of them with
# "OVERWRITE (its copy had lost metadata)": the gate put the loss first and Restore read the first
# sentence alone; what the copy ADDED was not even asked once a loss was found.

def kept_mixed(out: str, lost: str, edited: str) -> bool:
    line = f"  KEPT (its copy lost metadata ({lost}) but was also edited ({edited}"
    return line in out and f": compare the two): {VICTIM}" in out


def assert_kept(folder, out, edited, original):
    assert md5(folder / VICTIM) == edited, out
    assert md5(folder / "OLD_TIFFs" / VICTIM) == original, out
    assert "Moved 0 file(s), kept 1 that differ from their backup." in out, out


@need_tools
def test_a1_a_v330_copy_that_lost_35244_and_then_got_keywords_is_kept(tmp_path, monkeypatch,
                                                                      capsys, v330):
    """The path docs/known_issues.md sends v3.3.0's users down, after a catalogue wrote into the
    copy: the loss is the toolkit's, the keywords are the user's."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    original = md5(folder / VICTIM)
    v330_compress(v330, folder)
    exif(folder / VICTIM, "-q", "-overwrite_original", "-XMP-dc:Subject=Izunuma",
         "-XMP-xmp:Rating=5", "-IPTC:CodedCharacterSet=UTF8", "-IPTC:Keywords=伊豆沼")
    edited = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert_kept(folder, out, edited, original)
    assert kept_mixed(out, "page 0: tag 35244 lost", "XMP-dc:Subject added; +"), out
    tags = exif(folder / VICTIM, "-s", "-XMP-dc:Subject", "-XMP-xmp:Rating", "-IPTC:Keywords")
    assert "Izunuma" in tags and "Rating" in tags and "伊豆沼" in tags, tags


def keywords_then_mode9(tmp_path, monkeypatch, capsys, *more):
    """A pristine pair of this version: a scan with the keywords 伊豆沼 and 夏 (and `more`),
    compressed. (folder, the original's md5)."""
    folder = tmp_path / ROUTES["pct"]
    src = make_scan(folder)
    exif(src, "-q", "-overwrite_original", "-IPTC:CodedCharacterSet=UTF8",
         "-IPTC:Keywords=伊豆沼", "-IPTC:Keywords=夏", *more)
    original = md5(src)
    mode9(folder, monkeypatch, capsys)
    return folder, original


KEYWORD_LOST = 'IPTC:Keywords: ["伊豆沼", "夏"] -> 伊豆沼: 1 of 2 items lost'


@need_tools
def test_a2_one_keyword_removed_and_a_rating_and_caption_added_is_kept(tmp_path, monkeypatch,
                                                                       capsys):
    folder, original = keywords_then_mode9(tmp_path, monkeypatch, capsys)
    exif(folder / VICTIM, "-q", "-overwrite_original", "-IPTC:Keywords-=夏",
         "-XMP-xmp:Rating=5", "-XMP-dc:Description=the best frame of the roll")
    edited = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert_kept(folder, out, edited, original)
    assert kept_mixed(out, KEYWORD_LOST, "XMP-dc:Description added; +1 more"), out
    match, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / VICTIM, folder / VICTIM)
    assert not match and ct._lost_something(detail) and not ct._only_losses(detail), detail


@need_tools
def test_a3_one_keyword_removed_and_the_caption_rewritten_is_kept(tmp_path, monkeypatch, capsys):
    """A loss and a CHANGED value, both in tiff_metadata_diff's own list (no addition)."""
    folder, original = keywords_then_mode9(tmp_path, monkeypatch, capsys,
                                           "-IPTC:Caption-Abstract=draft")
    exif(folder / VICTIM, "-q", "-overwrite_original", "-IPTC:Keywords-=夏",
         "-IPTC:Caption-Abstract=Izunuma at dawn, August 2019")
    edited = md5(folder / VICTIM)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert_kept(folder, out, edited, original)
    assert kept_mixed(out, KEYWORD_LOST,
                      "IPTC:Caption-Abstract: draft -> Izunuma at dawn, August 2019"), out


@need_tools
def test_a_removed_thumbnail_page_that_held_a_tag_and_an_edit_of_page_0_is_kept(
        tmp_path, monkeypatch, capsys):
    """The other gate path with a loss: a thumbnail page the copy does not have held 35244, and
    keywords were written into page 0. e280c12 returned the page's loss without judging page 0."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_scan(folder / "OLD_TIFFs", preview=((35244, "s", 0, "Kodak Gold 200", True),))
    copy = make_scan(folder)
    original = md5(backup)
    exif(copy, "-q", "-overwrite_original", "-IPTC:CodedCharacterSet=UTF8", "-IPTC:Keywords=伊豆沼")
    edited = md5(copy)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert_kept(folder, out, edited, original)
    assert kept_mixed(out, "page 1 (a thumbnail page the copy does not have): tag 35244 lost",
                      "IPTC:CodedCharacterSet added; +1 more"), out


@need_tools
def test_a_removed_thumbnail_page_that_held_a_tag_alone_is_put_back(tmp_path, monkeypatch, capsys):
    """Its control: only the page's loss -- the original goes back."""
    folder = tmp_path / ROUTES["pct"]
    backup = make_scan(folder / "OLD_TIFFs", preview=((35244, "s", 0, "Kodak Gold 200", True),))
    make_scan(folder)
    original = md5(backup)
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and f"  OVERWRITE (its copy had lost metadata): {VICTIM}" in out, out
    assert md5(folder / VICTIM) == original


# --- fix pass B-2: "lost" in a value is not a loss -------------------------------------------------

@need_tools
@pytest.mark.parametrize("before, after", [
    ("Paradise", "Paradise lost"),                                  # the checker's v1
    ("draft", "draft: 1 of 2 items lost"),                          # the shape _items_lost writes
], ids=["paradise-lost", "items-lost-shape"])
def test_a_value_edited_to_end_in_lost_is_an_edit(tmp_path, monkeypatch, capsys, before, after):
    """e280c12 read a loss from the sentence's text (`endswith(" lost")`), and Restore replaced the
    edit. The kind is made with the sentence now (tw.Lost)."""
    folder = tmp_path / ROUTES["pct"]
    src = make_scan(folder)
    exif(src, "-q", "-overwrite_original", f"-XMP-dc:Title={before}")
    original = md5(src)
    mode9(folder, monkeypatch, capsys)
    exif(folder / VICTIM, "-q", "-overwrite_original", f"-XMP-dc:Title={after}")
    edited = md5(folder / VICTIM)
    backup = folder / "OLD_TIFFs" / VICTIM
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True, out
    assert_kept(folder, out, edited, original)
    assert f"  KEPT (differs from its backup: METADATA_MISMATCH (XMP-dc:Title: {before} -> " \
           f"{after})): {VICTIM}" in out, out
    verdict = ct._purge_verdict((backup, folder / VICTIM, 0))     # the purge's message too
    assert verdict is not None and verdict[2].endswith(ct._DIFFERS), verdict
    diff = tw.tiff_metadata_diff(str(backup), str(folder / VICTIM))
    assert diff == [f"XMP-dc:Title: {before} -> {after}"], diff
    assert not isinstance(diff[0], tw.Lost)


def test_the_kind_of_a_sentence_is_made_with_it():
    """Only what tiff_metadata_diff / _removed_thumbnail_losses make as tw.Lost is a loss, and only
    a verdict made by _metadata_refusal carries its list: its text alone names nothing."""
    loss = tw.Lost("page 0: tag 35244 lost")
    assert loss == "page 0: tag 35244 lost" and f"{loss}" == "page 0: tag 35244 lost"
    edit = "XMP-dc:Title: Paradise -> Paradise lost"
    assert ct._only_losses(ct._metadata_refusal([loss, tw.Lost("IPTC:Keywords lost")]))
    mixed = ct._metadata_refusal([edit, loss])
    assert mixed == "METADATA_MISMATCH (page 0: tag 35244 lost; +1 more)"
    assert ct._lost_something(mixed) and not ct._only_losses(mixed)
    assert not ct._lost_something(ct._metadata_refusal([edit]))
    assert not ct._only_losses("METADATA_MISMATCH (page 0: tag 35244 lost)")
    assert not ct._only_losses(ct._metadata_refusal(["the tags cannot be read (x lost)"]))


# --- m5: stamped names the checker read by hand ----------------------------------------------------

@need_tools
def test_two_stamped_backups_and_no_base_both_stay(tmp_path, monkeypatch, capsys):
    """The checker's s3: scan_<stamp1> and scan_<stamp2>, no scan.tif backup, the newest's copy at
    scan.tif. Both claim scan.tif: both stay, the place is untouched."""
    folder = tmp_path / ROUTES["pct"]
    s1 = make_scan(folder / "OLD_TIFFs", name="0014 [2]_20261211_101500.tif", software="V2")
    s2 = make_scan(folder / "OLD_TIFFs", name="0014 [2]_20261211_111500.tif", software="V3")
    make_scan(folder, name="0014 [2].tif", software="V3")
    place = md5(folder / "0014 [2].tif")
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and md5(folder / "0014 [2].tif") == place, out
    assert s1.is_file() and s2.is_file(), out
    for s in (s1, s2):
        assert f"  KEPT (more than one backup claims 0014 [2].tif; move the right one by hand): " \
               f"{s.name}" in out, out


@need_tools
def test_a_stamped_tiff_alone_goes_back_over_its_tif_copy(tmp_path, monkeypatch, capsys):
    """The checker's s4: scan.tiff compressed twice (its copy is scan.tif), the base backup moved
    away. The stamped .tiff goes back as scan.tiff; its compressed twin scan.tif is set aside."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder, name="0014 [2].tiff", software="V1")
    mode9(folder, monkeypatch, capsys)
    os.remove(folder / "0014 [2].tif")
    make_scan(folder, name="0014 [2].tiff", software="V2")
    v2 = md5(folder / "0014 [2].tiff")
    mode9(folder, monkeypatch, capsys)
    stamped = [p for p in (folder / "OLD_TIFFs").iterdir() if p.name != "0014 [2].tiff"]
    assert len(stamped) == 1 and stamped[0].suffix == ".tiff", stamped
    shutil.move(str(folder / "OLD_TIFFs" / "0014 [2].tiff"), str(tmp_path / "away.tiff"))
    ok, out, _ = restore(monkeypatch, capsys, folder, overwrite=True)
    assert ok is True and md5(folder / "0014 [2].tiff") == v2, out
    assert f"  MOVED: {stamped[0].name} -> 0014 [2].tiff" in out, out
    assert not (folder / "0014 [2].tif").exists() and not (folder / stamped[0].name).exists(), out
