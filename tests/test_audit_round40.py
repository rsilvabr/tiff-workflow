"""Audit round 40 (3.4.0-dev6, R3b of the audit fixes): the wizard's Delete OLD_TIFFs gate
(`_compare_tiff_metadata`, which authorises DELETING a backup, and decides Restore's compressed
twin) judges the tags with tw.tiff_metadata_diff -- the one metadata gate of the toolkit -- in
place of its own presence checks (`_metadata_matches`, `_tiff_metadata_signature`, gone).

- a backup whose copy lost a tag is KEPT, and the purge says why and points to
  docs/known_issues.md: "keep it" (owner's decision 4 of 07/12/2026, strict). Until 3.4.0-dev5
  a copy that lost SilverFast's private 35244 (what compress wrote before 3.4.0-dev2) let its
  backup be deleted: the gate saw only that page 0 "had EXIF".
- a copy this version writes lets its backup go; with a thumbnail added too (page 0 alone is
  compared, thumb_page=True).
- a padded copy (16-bit padded -> 8-bit) may differ in tw.PADDED_MAY_CHANGE and nothing else;
  a pair that is not padded is held to every tag. Maker-note file offsets: presence only.
- every group the comparator reads is seen by the purge (round 39's B-1).
- the checker's corrections: a loss on a PREVIEW page keeps the backup (B-1: it fell to the
  thumbnail rule, page 0 alone); a removed thumbnail page is excused only when it held nothing of
  its own (M-1); what the copy ADDS -- an ICC profile, a SubfileType, an XMP or IPTC entry --
  keeps the backup too (M-2, the gate's two-way rule since round 16/28); an edited copy is said
  as such, not blamed on an old version (M-4).

Real ImageMagick and exiftool; every fixture in a hostile folder (Japanese, [ ], a space,
parentheses; with and without '%'), built under a plain name and renamed. Read back with
tifffile and exiftool called directly.
"""

import os
import shutil
import subprocess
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

from test_audit_round39 import (GROUP_CHANGES, ROUTES, VICTIM, exif,  # noqa: E402
                                make_every_group_scan, make_padded_scan, make_pentax_scan, md5,
                                tag_values)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

TOOLS = shutil.which("magick") is not None and shutil.which("exiftool") is not None
pytestmark = pytest.mark.skipif(not TOOLS, reason="ImageMagick and exiftool required")


@pytest.fixture
def plain_screen(monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)


def cfg():
    return SimpleNamespace(config=ct.ToolConfig(), save_config=lambda: None)


def purge(monkeypatch, folder):
    """The wizard's Delete OLD_TIFFs on `folder`, answered yes."""
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr(ct, "step_folder", lambda c, prompt: folder)
    monkeypatch.setattr(ct, "_purge_confirm", lambda: True)
    c = SimpleNamespace(config=ct.ToolConfig())
    c.config.last_workers = 2
    return ct.run_purge_old_tiffs(c)


def compress_mode9(folder, monkeypatch, capsys, *extra):
    """compress mode 9 of this version on `folder`: the original to OLD_TIFFs/, the ZIP copy in
    its place -- the pair Delete OLD_TIFFs judges."""
    from tiff_workflow import compress_tiff_zip as cz
    monkeypatch.chdir(folder.parent)
    monkeypatch.setenv("TIFFWORKFLOW_SETTINGS", "")
    monkeypatch.setenv("TIFFWORKFLOW_NO_GAIN", "")
    rc = cz.main(["--mode", "9", "--input-dir", str(folder), "--workers", "1", *extra])
    out = capsys.readouterr().out
    assert rc == 0, out
    assert (folder / "OLD_TIFFs" / VICTIM).is_file(), out
    return out


@pytest.fixture(scope="module")
def v330(tmp_path_factory):
    """v3.3.0 itself (`git archive v3.3.0`): its compress wrote the copies the audit found
    without a scanner's private tags. Skipped where the repository or the tag is not there (a
    copy of the tree without .git, as the battery runs; TW_GIT_REPO names a clone for such a
    copy -- the proof against an older tree)."""
    if shutil.which("git") is None:
        pytest.skip("git not found")
    out = tmp_path_factory.mktemp("v330")
    repo = os.environ.get("TW_GIT_REPO") or str(ROOT)
    arc = subprocess.run(["git", "-C", repo, "archive", "--format=zip", "-o",
                          str(out / "v330.zip"), "v3.3.0"], capture_output=True, timeout=120)
    if arc.returncode != 0:
        pytest.skip(f"no v3.3.0 to run: {arc.stderr.decode(errors='replace')[:200]}")
    import zipfile
    with zipfile.ZipFile(out / "v330.zip") as z:
        z.extractall(out / "tree")
    return out / "tree" / "convert_tiff.py"


def v330_compress(entry, folder):
    """compress mode 9 of v3.3.0 on `folder`: the original to OLD_TIFFs/, its ZIP in place."""
    env = dict(os.environ, TIFFWORKFLOW_SETTINGS="", TIFFWORKFLOW_NO_GAIN="")
    r = subprocess.run([sys.executable, str(entry), "compress", "--mode", "9", "--input-dir",
                        str(folder), "--workers", "1"], env=env, capture_output=True,
                       timeout=300, cwd=str(folder.parent))
    out = r.stdout.decode("utf-8", "replace")
    assert r.returncode == 0 and "1 OK" in out, out[-2000:]


SCAN_TAGS = ((271, "s", 0, "PIE", True), (272, "s", 0, "PFXA", True), (18246, "H", 1, 4, True),
             (35244, "s", 0, "Kodak Gold 200", True))


def make_scan(folder: Path, name=VICTIM, tags=SCAN_TAGS, preview=None, icc=None,
              software="SilverFast 8.8.0 r25", subfiletype=None) -> Path:
    """A one-page 8-bit RGB scan (II, uncompressed) as SilverFast writes one: its Software, a
    Make/Model, IFD0 Rating and the private 35244 (the film's name). No XMP -- a retouched
    Lightroom XMP made 3.4.0-dev5's own XMP check refuse the pair, this one it deleted. Built
    under a plain name, renamed into `folder`. The pixels are always the same: a backup and a
    copy made by two calls differ only in what the arguments change -- `preview`: the tags of
    a 16x12 preview page (SubfileType 1) after page 0, None for none; `icc`: page 0's profile;
    `subfiletype`: page 0's SubfileType (None: no tag)."""
    folder.mkdir(parents=True, exist_ok=True)
    plain = folder.parent / f"_plain_scan_{os.getpid()}"
    plain.mkdir(exist_ok=True)
    tmp = plain / "scan.tif"
    main = np.random.default_rng(40).integers(0, 256, size=(48, 64, 3)).astype(np.uint8)
    with tifffile.TiffWriter(str(tmp)) as w:
        w.write(main, photometric="rgb", resolution=(300, 300), resolutionunit=2, metadata=None,
                software=software, extratags=list(tags), iccprofile=icc,
                **({} if subfiletype is None else {"subfiletype": subfiletype}))
        if preview is not None:
            w.write(main[::4, ::4], photometric="rgb", metadata=None, subfiletype=1,
                    software=False, extratags=list(preview))
    final = folder / name
    os.replace(tmp, final)
    shutil.rmtree(plain, ignore_errors=True)
    return final


def pair(tmp_path, backup_args=None, copy_args=None, route="pct"):
    """(folder, backup, copy): make_scan into OLD_TIFFs/ and into the hostile folder."""
    folder = tmp_path / ROUTES[route]
    backup = make_scan(folder / "OLD_TIFFs", **(backup_args or {}))
    return folder, backup, make_scan(folder, **(copy_args or {}))


def srgb_profile() -> bytes:
    cms = pytest.importorskip("PIL.ImageCms")
    return cms.ImageCmsProfile(cms.createProfile("sRGB")).tobytes()


# --- the case of decision 4: a copy that lost a tag keeps its backup ---------------------------

@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_copy_v330_wrote_keeps_its_backup_and_says_why(tmp_path, route, monkeypatch, capsys,
                                                         v330):
    """The prove-it test of the round: on 3.4.0-dev5 this backup was DELETED -- the gate saw
    the same pixels, page 0 "had EXIF" on both sides and no XMP/IPTC to compare; the copy v3.3.0
    wrote had lost SilverFast's 35244."""
    folder = tmp_path / ROUTES[route]
    make_scan(folder)
    v330_compress(v330, folder)
    backup = folder / "OLD_TIFFs" / VICTIM
    assert 35244 in tag_values(backup)[0] and 35244 not in tag_values(folder / VICTIM)[0]
    before = md5(backup)
    assert tw.tiff_metadata_diff(str(backup), str(folder / VICTIM)) == ["page 0: tag 35244 lost"]

    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    assert backup.is_file() and md5(backup) == before, out
    assert "DELETED" not in out
    assert (f"[MISMATCH] OLD_TIFFs{os.sep}{VICTIM}" in out
            and "<- METADATA_MISMATCH (page 0: tag 35244 lost) -- its copy lost metadata this "
                "backup holds: keep the backup (docs/known_issues.md)" in out), out
    assert "Keep it -- docs/known_issues.md says how to find those files" in out, out
    assert "compress before 3.4.0-dev2 and the padded conversion before 3.4.0-dev5" in out


def test_the_verdict_names_the_difference_and_the_page(tmp_path, monkeypatch, capsys, v330):
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder)
    v330_compress(v330, folder)
    backup = folder / "OLD_TIFFs" / VICTIM
    match, detail = ct._compare_tiff_metadata(backup, folder / VICTIM)
    assert (match, detail) == (False, "METADATA_MISMATCH (page 0: tag 35244 lost)")
    verdict = ct._purge_verdict((backup, folder / VICTIM, 0))
    assert verdict[2] == f"{detail} -- {ct._KEEP_IT}"


# --- checker B-1: a loss on a preview page keeps the backup --------------------------------------

PREVIEW_35244 = ((35244, "s", 0, "Kodak Gold 200", True),)
NO_35244 = SCAN_TAGS[:3]


def test_a_lost_tag_on_a_preview_page_keeps_the_backup(tmp_path, monkeypatch, capsys, v330):
    """The copy v3.3.0 wrote of a scan whose PREVIEW page holds 35244: same pages, same pixels,
    the tag lost. In ea12b01 (the first 3.4.0-dev6) the refusal of the all-pages gate fell to
    the thumbnail rule, which compares page 0 alone: IDENTICAL (..., thumbnail regenerated),
    and the backup was deleted."""
    folder = tmp_path / ROUTES["pct"]
    make_scan(folder, tags=NO_35244, preview=PREVIEW_35244)
    v330_compress(v330, folder)
    backup = folder / "OLD_TIFFs" / VICTIM
    assert tw.tiff_metadata_diff(str(backup), str(folder / VICTIM)) == ["page 1: tag 35244 lost"]
    assert ct._compare_tiff_metadata(backup, folder / VICTIM) == (
        False, "METADATA_MISMATCH (page 1: tag 35244 lost)")
    before = md5(backup)
    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    assert backup.is_file() and md5(backup) == before, out
    assert ct._KEEP_IT in out, out


def test_a_preview_page_judged_with_its_own_tags_without_v330(tmp_path):
    """The same case built directly (no git needed): pixels equal on both pages, the preview's
    35244 missing from the copy."""
    _f, backup, copy = pair(tmp_path, {"tags": NO_35244, "preview": PREVIEW_35244},
                            {"tags": NO_35244, "preview": ()})
    assert ct._compare_tiff_metadata(backup, copy) == (
        False, "METADATA_MISMATCH (page 1: tag 35244 lost)")
    _f, backup, copy = pair(tmp_path / "same", {"tags": NO_35244, "preview": PREVIEW_35244},
                            {"tags": NO_35244, "preview": PREVIEW_35244})
    assert ct._compare_tiff_metadata(backup, copy) == (True, "IDENTICAL (64x48, 2 page(s))")


# --- checker M-1: a thumbnail page removed is excused only when it held nothing ------------------

@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_removed_thumbnail_page_that_held_nothing_lets_the_backup_go(tmp_path, route,
                                                                       monkeypatch, capsys):
    folder, backup, copy = pair(tmp_path, {"preview": ()}, None, route)
    assert ct._compare_tiff_metadata(backup, copy) == (
        True, "IDENTICAL (64x48, 1 image page(s), thumbnail removed)")
    assert purge(monkeypatch, folder) is True
    assert not backup.exists(), capsys.readouterr().out


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_removed_thumbnail_page_with_a_tag_of_its_own_keeps_the_backup(tmp_path, route,
                                                                         monkeypatch, capsys):
    folder, backup, copy = pair(tmp_path, {"preview": PREVIEW_35244}, None, route)
    expected = ("METADATA_MISMATCH (page 1 (a thumbnail page the copy does not have): tag 35244 "
                "lost)")
    assert ct._compare_tiff_metadata(backup, copy) == (False, expected)
    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    assert backup.is_file() and f"{expected} -- {ct._KEEP_IT}" in out, out


def test_a_removed_thumbnail_page_that_cannot_be_read_keeps_the_backup(tmp_path, monkeypatch):
    _f, backup, copy = pair(tmp_path, {"preview": ()})
    real = tw.tiffraw.read_structure

    def unreadable(path):
        if Path(path) == backup:
            raise tw.tiffraw.TiffRawError("an IFD outside the file")
        return real(path)
    monkeypatch.setattr(tw.tiffraw, "read_structure", unreadable)
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert match is False and detail.startswith("METADATA_UNREADABLE (the tags cannot be read"), detail


# --- checker M-2: what the copy has and the backup has not ---------------------------------------

def test_an_icc_profile_added_to_the_copy_keeps_the_backup(tmp_path, monkeypatch, capsys):
    """Until ea12b01 the gate looked one way only: the copy with a profile its backup never had
    was IDENTICAL (3.4.0-dev5: ICC_PROFILE_MISMATCH). The same pixels mean another colour."""
    folder, backup, copy = pair(tmp_path, None, {"icc": srgb_profile()})
    detail = "METADATA_MISMATCH (page 0: tag 34675 (ICC profile) added)"
    assert ct._compare_tiff_metadata(backup, copy) == (False, detail)
    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    assert backup.is_file() and f"{detail} -- {ct._DIFFERS}" in out, out


def test_a_subfiletype_added_to_the_copy_keeps_the_backup_and_0_is_none(tmp_path):
    _f, backup, copy = pair(tmp_path, None, {"subfiletype": 2})
    assert ct._compare_tiff_metadata(backup, copy) == (
        False, "METADATA_MISMATCH (page 0: tag 254 (SubfileType) added)")
    _f, backup, copy = pair(tmp_path / "zero", None, {"subfiletype": 0})
    assert 254 in tag_values(copy)[0] and 254 not in tag_values(backup)[0]
    assert ct._compare_tiff_metadata(backup, copy) == (True, "IDENTICAL (64x48, 1 page(s))")


@pytest.mark.parametrize("args, added", [
    (("-XMP-dc:Description=edited after the copy",), "XMP-dc:Description added"),
    (("-IPTC:Keywords=伊豆沼", "-IPTC:CodedCharacterSet=UTF8"), "IPTC:Keywords added"),
])
def test_an_xmp_or_iptc_entry_added_to_the_copy_keeps_the_backup(tmp_path, args, added):
    _f, backup, copy = pair(tmp_path)
    assert exif(copy, "-q", "-overwrite_original", *args) == ""
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert match is False and detail.startswith(f"METADATA_MISMATCH ({added.split(':')[0]}:"), detail
    assert added in ct._copy_additions(backup, copy, [(0, 0)], 60)
    assert not ct._lost_something(detail)


# --- checker M-4: an edited copy is not a copy that lost something --------------------------------

def test_an_edited_copy_keeps_the_backup_without_blaming_an_old_version(tmp_path, monkeypatch,
                                                                         capsys):
    folder, backup, copy = pair(tmp_path, None, {"software": "Adobe Photoshop 25.0"})
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert match is False and detail.startswith("METADATA_MISMATCH (page 0: tag 305 "), detail
    assert ct._purge_verdict((backup, copy, 0))[2] == f"{detail} -- {ct._DIFFERS}"
    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    assert backup.is_file()
    assert "known_issues" not in out and ct._KEEP_IT not in out, out
    assert "1 backup(s) differ from their copy in the parent folder without having lost" in out


def test_a_loss_is_named_first_and_decides_the_message(tmp_path):
    """A copy that lost a tag AND was edited: the loss is the first difference, and the message
    is the one of a loss."""
    _f, backup, copy = pair(tmp_path, None, {"tags": NO_35244, "software": "Adobe Photoshop"})
    match, detail = ct._compare_tiff_metadata(backup, copy)
    assert (match, detail) == (False, "METADATA_MISMATCH (page 0: tag 35244 lost; +1 more)")
    assert ct._purge_verdict((backup, copy, 0))[2] == f"{detail} -- {ct._KEEP_IT}"


@pytest.mark.parametrize("diff, lost", [
    ([tw.Lost("page 0: tag 35244 lost")], True),
    (["XMP-dc:Title: 'lost' -> 'found'", tw.Lost("IPTC:Keywords lost"), "b", "c"], True),
    ([tw.Lost("XMP-xmpMM:History: the source's entries are not all kept")], True),
    (["page 0: tag 305 'a (lost)' -> 'b'"], False),
    (["XMP-dc:Title: 'lost' -> 'found'", "page 0: tag 34675 (ICC profile) added"], False),
    (["page 0: tag 34675 (ICC profile) added"], False),
    (["the tags cannot be read (x lost)"], False),
])
def test_what_counts_as_a_loss(diff, lost):
    """Since audit round 44's fix pass the kind of a sentence is made with it (tw.Lost) and the
    verdict carries the list; a text is never read back -- one that only says "lost" names no
    loss."""
    detail = ct._metadata_refusal(diff)
    assert ct._lost_something(detail) is lost
    assert not ct._lost_something(str(detail))


# --- a copy this version writes lets the backup go --------------------------------------------

@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_copy_this_version_wrote_lets_its_backup_go(tmp_path, route, monkeypatch, capsys):
    folder = tmp_path / ROUTES[route]
    make_padded_scan(folder)
    compress_mode9(folder, monkeypatch, capsys)
    backup = folder / "OLD_TIFFs" / VICTIM
    assert ct._compare_tiff_metadata(backup, folder / VICTIM) == (
        True, "IDENTICAL (64x48, 2 page(s))")
    assert purge(monkeypatch, folder) is True
    out = capsys.readouterr().out
    assert not backup.exists(), out
    assert f"DELETED: OLD_TIFFs{os.sep}{VICTIM}" in out
    assert (folder / VICTIM).is_file()


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_thumbnail_added_lets_its_backup_go(tmp_path, route, monkeypatch, capsys):
    folder = tmp_path / ROUTES[route]
    make_every_group_scan(folder)
    compress_mode9(folder, monkeypatch, capsys, "--generate-thumbnail", "--thumb-size", "16")
    backup = folder / "OLD_TIFFs" / VICTIM
    assert len(tag_values(folder / VICTIM)) == 2
    match, detail = ct._compare_tiff_metadata(backup, folder / VICTIM)
    assert match is True and "thumbnail added" in detail, detail
    assert purge(monkeypatch, folder) is True
    assert not backup.exists(), capsys.readouterr().out


def test_a_thumbnail_added_compares_page_0_with_the_metadata_gate(tmp_path, monkeypatch, capsys):
    """thumb_page=True (page 0 alone, as compress's own gate) only on the thumbnail route, and
    every call with the may-change list of its case -- none other."""
    folder = tmp_path / ROUTES["plain"]
    make_every_group_scan(folder)
    compress_mode9(folder, monkeypatch, capsys, "--generate-thumbnail", "--thumb-size", "16")
    calls = []
    real = tw.tiff_metadata_diff

    def spy(*a, **k):
        calls.append(k)
        return real(*a, **k)
    monkeypatch.setattr(tw, "tiff_metadata_diff", spy)
    assert ct._compare_tiff_metadata(folder / "OLD_TIFFs" / VICTIM, folder / VICTIM)[0] is True
    assert [(k["thumb_page"], k["may_change"]) for k in calls] == [(True, frozenset())], calls


def test_another_image_page_next_to_a_thumbnail_is_not_excused(tmp_path):
    """A full-size page (a scanner's IR) next to a thumbnail: compress never writes that with
    --generate-thumbnail (it drops no such page), and the metadata gate with a thumbnail page
    compares page 0 alone -- so the thumbnail rule no longer applies (until 3.4.0-dev5 it
    compared the IR page's pixels and its presence of EXIF)."""
    folder = tmp_path / ROUTES["pct"]
    plain = tmp_path / "plain"
    plain.mkdir()
    rng = np.random.default_rng(40)
    main = rng.integers(0, 256, size=(48, 64, 3)).astype(np.uint8)
    ir = rng.integers(0, 256, size=(48, 64)).astype(np.uint8)
    for name, seed in (("old.tif", 1), ("new.tif", 2)):
        thumb = np.random.default_rng(seed).integers(0, 256, size=(12, 16, 3)).astype(np.uint8)
        with tifffile.TiffWriter(str(plain / name)) as w:
            w.write(main, photometric="rgb", metadata=None)
            w.write(ir, photometric="minisblack", metadata=None)
            w.write(thumb, photometric="rgb", subfiletype=1, metadata=None)
    (folder / "OLD_TIFFs").mkdir(parents=True)
    os.replace(plain / "old.tif", folder / "OLD_TIFFs" / VICTIM)
    os.replace(plain / "new.tif", folder / VICTIM)
    match, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / VICTIM, folder / VICTIM)
    assert match is False and detail.startswith("PIXEL_DIFF page 2"), detail


# --- a padded copy: PADDED_MAY_CHANGE and no other list ---------------------------------------

def _compress_then_pad(folder, monkeypatch, capsys, make=make_padded_scan):
    """compress mode 9 (the 16-bit original into OLD_TIFFs/), then the wizard's padded
    conversion of the copy in place (16 -> 8-bit): the pair a library converted by both has."""
    make(folder)
    compress_mode9(folder, monkeypatch, capsys)
    done = ct._compress_padded_files([folder / VICTIM], folder.parent / "staging", workers=1,
                                     cfg=cfg())
    assert done == {"converted": 1, "failed": []}, capsys.readouterr().out
    assert tag_values(folder / VICTIM)[0][258] == (8, 8, 8)
    return folder / "OLD_TIFFs" / VICTIM


@pytest.mark.parametrize("route", ["pct", "plain"])
def test_a_padded_copy_lets_its_backup_go(tmp_path, route, monkeypatch, capsys, plain_screen):
    folder = tmp_path / ROUTES[route]
    backup = _compress_then_pad(folder, monkeypatch, capsys)
    a, b = tag_values(backup)[0], tag_values(folder / VICTIM)[0]
    assert a[281] == (65535,) * 3 and b[281] == (255,) * 3, (a[281], b[281])
    match, detail = ct._compare_tiff_metadata(backup, folder / VICTIM)
    assert (match, detail) == (True, "IDENTICAL (64x48, 2 page(s), padded 16 -> 8-bit)")
    assert purge(monkeypatch, folder) is True
    assert not backup.exists(), capsys.readouterr().out


def test_a_padded_copy_is_held_to_every_other_tag(tmp_path, monkeypatch, capsys, plain_screen):
    folder = tmp_path / ROUTES["pct"]
    backup = _compress_then_pad(folder, monkeypatch, capsys)
    assert exif(folder / VICTIM, "-q", "-overwrite_original", "-IFD0:Software=Other") == ""
    match, detail = ct._compare_tiff_metadata(backup, folder / VICTIM)
    assert match is False and detail.startswith("METADATA_MISMATCH (page 0: tag 305 "), detail
    assert purge(monkeypatch, folder) is False
    assert backup.is_file()


def test_the_padded_list_is_only_for_a_padded_copy(tmp_path, monkeypatch, capsys):
    """A 16-bit copy whose MaxSampleValue differs is no padded conversion: no list excuses it."""
    folder = tmp_path / ROUTES["plain"]
    make_padded_scan(folder)
    compress_mode9(folder, monkeypatch, capsys)
    assert exif(folder / VICTIM, "-q", "-overwrite_original",
                "-IFD0:MaxSampleValue=255") == ""
    match, detail = ct._compare_tiff_metadata(folder / "OLD_TIFFs" / VICTIM, folder / VICTIM)
    assert match is False and detail.startswith("METADATA_MISMATCH (page 0: tag 281 "), detail


def test_the_metadata_gate_passes_the_padded_list_and_no_other(tmp_path, monkeypatch, capsys,
                                                               plain_screen):
    folder = tmp_path / ROUTES["plain"]
    backup = _compress_then_pad(folder, monkeypatch, capsys)
    calls = []
    real = tw.tiff_metadata_diff

    def spy(*a, **k):
        calls.append(k)
        return real(*a, **k)
    monkeypatch.setattr(tw, "tiff_metadata_diff", spy)
    assert ct._compare_tiff_metadata(backup, folder / VICTIM)[0] is True
    assert len(calls) == 1 and calls[0]["may_change"] is tw.PADDED_MAY_CHANGE, calls
    assert calls[0]["thumb_page"] is False


def test_a_maker_note_offset_may_move_in_a_padded_copy(tmp_path, monkeypatch, capsys,
                                                       plain_screen):
    """MAKER_NOTE_OFFSET_TAGS by presence only (decision 7): the padded conversion moved the
    Pentax preview's offset, and the backup may go."""
    folder = tmp_path / ROUTES["pct"]
    backup = _compress_then_pad(folder, monkeypatch, capsys, make=make_pentax_scan)
    assert ct._compare_tiff_metadata(backup, folder / VICTIM)[0] is True
    assert purge(monkeypatch, folder) is True
    assert not backup.exists()


# --- every group the comparator reads (round 39's B-1) -----------------------------------------

def test_every_group_of_the_comparator_has_a_purge_case():
    # Round 48: every group but tw._DIFF_NOT_COMPARED; these are the ones read before.
    assert all(tw.diff_compared(expected.split(": ")[0])
               for _, expected in GROUP_CHANGES.values())


@pytest.mark.parametrize("group", sorted(GROUP_CHANGES))
def test_the_purge_sees_a_change_in_every_group(tmp_path, group):
    folder = tmp_path / ROUTES["pct"]
    backup = make_every_group_scan(folder / "OLD_TIFFs")
    copy = folder / VICTIM
    shutil.copyfile(backup, copy)
    assert ct._compare_tiff_metadata(backup, copy)[0] is True
    args, expected = GROUP_CHANGES[group]
    assert exif(copy, "-q", "-overwrite_original", *args) == ""
    assert ct._compare_tiff_metadata(backup, copy) == (False, f"METADATA_MISMATCH ({expected})")


# --- fail closed --------------------------------------------------------------------------------

def test_a_metadata_gate_that_cannot_run_keeps_the_backup(tmp_path, monkeypatch, capsys):
    folder = tmp_path / ROUTES["plain"]
    backup = make_every_group_scan(folder / "OLD_TIFFs")
    shutil.copyfile(backup, folder / VICTIM)

    def broken(*a, **k):
        raise OSError("exiftool vanished")
    monkeypatch.setattr(tw, "tiff_metadata_diff", broken)
    match, detail = ct._compare_tiff_metadata(backup, folder / VICTIM)
    assert match is False and detail.startswith("METADATA_UNREADABLE ("), detail
    assert "exiftool vanished" in detail
    assert purge(monkeypatch, folder) is False
    out = capsys.readouterr().out
    assert backup.is_file()
    assert "known_issues" not in out, "a gate that could not read is not a copy that lost tags"


def test_a_copy_that_cannot_be_read_by_tiffraw_keeps_the_backup(tmp_path, monkeypatch):
    folder = tmp_path / ROUTES["pct"]
    backup = make_every_group_scan(folder / "OLD_TIFFs")
    shutil.copyfile(backup, folder / VICTIM)
    real = tw.tiffraw.read_structure

    def unreadable(path):
        if Path(path) == folder / VICTIM:
            raise tw.tiffraw.TiffRawError("an IFD outside the file")
        return real(path)
    monkeypatch.setattr(tw.tiffraw, "read_structure", unreadable)
    match, detail = ct._compare_tiff_metadata(backup, folder / VICTIM)
    assert match is False and detail.startswith("METADATA_UNREADABLE (the tags cannot be read"), detail


def test_the_wizard_has_no_metadata_check_of_its_own():
    for gone in ("_metadata_matches", "_tiff_metadata_signature", "_METADATA_STRUCTURAL_TAGS"):
        assert not hasattr(ct, gone), gone


# --- Restore's twin: the same gate ---------------------------------------------------------------

def test_restore_keeps_a_twin_that_lost_a_tag_beside_it(tmp_path, monkeypatch, capsys, v330):
    """Restore moves the compressed copy of a restored x.tiff into ZIP/ only when the gate
    proves it is that copy. The x.tif v3.3.0 wrote from it, which lost 35244, is no longer
    proven: it stays beside the original, said (it is never deleted either way; 3.4.0-dev5
    moved it)."""
    cam = tmp_path / ROUTES["pct"]
    make_scan(cam, name="x.tiff")
    v330_compress(v330, cam)
    assert (cam / "OLD_TIFFs" / "x.tiff").is_file() and (cam / "x.tif").is_file()
    twin = (cam / "x.tif").read_bytes()
    monkeypatch.setattr(ct, "step_folder", lambda c, *a, **k: cam)
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    it = iter(["n", "y", "n"])            # nothing stranded: no overwrite, move, keep dirs
    monkeypatch.setattr("builtins.input", lambda *a, **k: next(it))
    assert ct.run_undo_old_tiffs(SimpleNamespace(config=ct.ToolConfig())) is True
    out = capsys.readouterr().out
    assert (cam / "x.tiff").is_file() and (cam / "x.tif").read_bytes() == twin, out
    assert "KEPT BESIDE IT: x.tif -- not the compressed copy of the restored x.tiff " \
           "(METADATA_MISMATCH (page 0: tag 35244 lost))" in out, out
    assert not (cam / "ZIP").exists()
