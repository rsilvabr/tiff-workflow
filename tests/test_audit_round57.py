"""Audit round 57 (3.4.0-dev24): the three minors of round 56's check.

m1: an 8-bit page whose header does not fit its samples (it says gray with one sample and stores three,
it has no SamplesPerPixel) was rewritten by the padded conversion on ImageMagick's word, which goes by
the same header: the 8-bit file held the first third of its bytes. It is refused now, before anything
is written, as a 16-bit page was.

m2: a photo another program deleted in the instant the landing touched it (the hard link, the rename
into OLD_PADDED, the read-only probe, the OLD_PADDED folder) lost its 8-bit copy too, and the line said
"original preserved". A photo deleted while its 8-bit file was checked was "preserved" as well.

m3: a killed run's 8-bit file beside a photo stayed for good once the next run had converted that photo:
only the photos a conversion writes were swept. A Diagnose that converts sweeps beside every photo it
finds now, with the six conditions as they were; and its line names each such file.

The fixtures are round 55b's and 56's: tests/tiffgen.py, in `190815_Film_伊豆沼_夏 [FINAL] 50%`, named
`a [1] 50%off.tif`, with the file that name matches as a pattern next to it."""

import os
import struct
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent
TESTS = Path(__file__).resolve().parent
for p in (ROOT, TESTS):
    if str(p) not in sys.path:
        sys.path.insert(0, str(p))

import tiffgen  # noqa: E402
from test_audit_round45 import need_tools  # noqa: E402
from test_audit_round55 import md5  # noqa: E402
from test_audit_round55b import (BLACK, NAME, RGB, TWIN, cfg, eight, padded, page, photo,  # noqa: E402
                                 plain_screen, run_preset, scan, verdict)
from test_audit_round56 import commands, convert, holds, no_age, there, writes  # noqa: E402

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

pytestmark = need_tools
__all__ = ["plain_screen", "commands", "no_age"]          # fixtures


def entry_of(b, index, code):
    """Where the entry of tag `code` starts in page `index` of a classic II file."""
    at = struct.unpack_from("<I", b, 4)[0]
    for _ in range(index):
        at = struct.unpack_from("<I", b, at + 2 + 12 * struct.unpack_from("<H", b, at)[0])[0]
    for i in range(struct.unpack_from("<H", b, at)[0]):
        if struct.unpack_from("<H", b, at + 2 + 12 * i)[0] == code:
            return at + 2 + 12 * i
    raise KeyError(code)


def edited(path, change):
    b = bytearray(path.read_bytes())
    change(b)
    path.write_bytes(b)
    return path


def no_samples_per_pixel(b):
    """Page 1 has no SamplesPerPixel: its entry gets a code nobody knows."""
    struct.pack_into("<H", b, entry_of(b, 1, 277), 65277)


def outside(b):
    """The last strip of page 1 lies outside the file."""
    at, count = struct.unpack_from("<I", b, entry_of(b, 1, 273) + 8)[0], \
        struct.unpack_from("<I", b, entry_of(b, 1, 273) + 4)[0]
    struct.pack_into("<I", b, at + 4 * (count - 1), 1 << 30)


def eight_bit(channels=3, photometric=RGB, h=33, w=41, **kw):
    return page(eight(channels, h, w), photometric, bits=8, **kw)


# --- m1: an 8-bit page that does not fit its samples ----------------------------------------------------

GRAY_OF_THREE = [(262, 3, [1]), (277, 3, [1])]
UNFIT_EIGHT = {
    "gray, one sample, three stored": (dict(eight_bit(), tags=GRAY_OF_THREE), None),
    "the same, a marked thumbnail": (dict(eight_bit(h=12, w=16), tags=[*GRAY_OF_THREE, (254, 4, [1])]),
                                     None),
    "RGB, SamplesPerPixel 1": (dict(eight_bit(), tags=[(277, 3, [1])]), None),
    "RGB, no SamplesPerPixel": (eight_bit(), no_samples_per_pixel),
    "the same, LZW": (eight_bit(compression=5), no_samples_per_pixel),
}


def unfit_eight(tmp_path, case):
    p, change = UNFIT_EIGHT[case]
    f = photo(tmp_path, padded(), p)
    return edited(f, change) if change else f


@pytest.mark.parametrize("case", UNFIT_EIGHT)
def test_an_8bit_page_that_does_not_fit_is_never_converted(tmp_path, case, commands, capsys):
    """dev23 converted the first two (`OK`, "Compared by ImageMagick alone: page 1"), its page 1 the
    first third of the bytes it stores, and wrote the others whole to refuse them (`layout_changed`)."""
    f = unfit_eight(tmp_path, case)
    before = md5(f)
    assert scan(f) == ["padded", "unfit"]
    assert convert(f) == {"converted": 0, "failed": []}
    out = capsys.readouterr().out
    assert "SKIPPED: page 1 does not fit its samples: it says 1 sample(s) per pixel" in out, out
    assert "original preserved, nothing written" in out and writes(commands) == [], out
    assert md5(f) == before and there(f.parent) == [NAME]


@pytest.mark.parametrize("case", ["gray, one sample, three stored", "RGB, no SamplesPerPixel"])
def test_diagnose_does_not_offer_it(tmp_path, case, monkeypatch, capsys):
    f = unfit_eight(tmp_path, case)
    monkeypatch.setattr(ct, "_page_is_padded", lambda *a: pytest.fail("ImageMagick was asked"))
    status, detail = verdict(f)
    assert status == "refused" and detail.startswith("not judged: page 1 does not fit its samples: "), detail
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "Padded 8-bit: 0" in out and f"{f} -- not judged: page 1" in out, out


def test_a_file_of_8_bits_is_not_asked(tmp_path):
    """Control: nothing converts a file without a 16-bit page, and Diagnose says "8-bit", as before."""
    f = photo(tmp_path, dict(eight_bit(), tags=GRAY_OF_THREE))
    assert scan(f) == ["other"]
    assert verdict(f) == ("other", "8-bit (not 16-bit)")
    g = edited(photo(tmp_path, eight_bit(), eight_bit()), outside)
    assert scan(g) == ["other", "other"]


def test_an_8bit_page_that_fits_is_converted(tmp_path, capsys):
    """Control: an 8-bit page beside the padded one, stored three ways."""
    pages = [padded(), eight_bit(), eight_bit(1, BLACK, compression=5), eight_bit(deflate=True)]
    f = photo(tmp_path, *pages)
    assert scan(f) == ["padded", "other", "other", "other"]
    assert convert(f) == {"converted": 1, "failed": []}, capsys.readouterr().out
    assert holds(f, pages)


def test_a_damaged_8bit_page_beside_a_16bit_one_is_damage(tmp_path, commands, capsys):
    """dev23 did not look at it: Diagnose called the file padded, and ImageMagick read what it could."""
    f = edited(photo(tmp_path, padded(), eight_bit()), outside)
    before = md5(f)
    with pytest.raises(tw.tiffraw.TiffDamaged, match="page 1: a strip lies outside the file"):
        tw.tiffraw.sample_scan(str(f))
    assert verdict(f) == ("error", "ERROR: damaged, page 1: a strip lies outside the file")
    done = convert(f)
    out = capsys.readouterr().out
    assert done["converted"] == 0 and "FAILED: source damaged (page 1: a strip lies outside" in out, out
    assert writes(commands) == [] and md5(f) == before


# --- m2: the photo deleted at the landing ------------------------------------------------------------------

def no_link(*a):
    raise OSError(1, "this drive has no hard links")


def delete_when(monkeypatch, f, moment):
    """Another program deletes the photo at `moment` of the landing."""
    def gone():
        os.remove(f)
    if moment in ("the hard link", "the rename (no hard links)"):
        link = os.link

        def at_link(src, dst, *a, **k):
            if Path(src) == f:
                gone()
                if moment != "the hard link":
                    raise OSError(1, "this drive has no hard links")
            return link(src, dst, *a, **k)
        monkeypatch.setattr(os, "link", at_link)
    elif moment == "the read-only probe":
        looks, stat, photo_changed = [], os.stat, ct._photo_changed

        def look(*a, **k):              # the second look is the landing's, right before the probe
            answer = photo_changed(*a, **k)
            looks.append(1)
            return answer

        def at_stat(p, *a, **k):
            if len(looks) == 2 and str(p) == str(f):
                looks.append(1)
                gone()
            return stat(p, *a, **k)
        monkeypatch.setattr(ct, "_photo_changed", look)
        monkeypatch.setattr(os, "stat", at_stat)
    else:
        mkdir = Path.mkdir

        def at_mkdir(self, *a, **k):
            if self.name == tw.PADDED_BACKUP_DIR:
                gone()
                raise OSError(13, "the folder cannot be made")
            return mkdir(self, *a, **k)
        monkeypatch.setattr(Path, "mkdir", at_mkdir)


MOMENTS = ["the hard link", "the rename (no hard links)", "the read-only probe", "the OLD_PADDED folder"]


@pytest.mark.parametrize("temp", [False, True])
@pytest.mark.parametrize("moment", MOMENTS)
def test_a_photo_deleted_at_the_landing_keeps_its_8bit_copy(tmp_path, moment, temp, monkeypatch, capsys):
    """dev23 deleted the 8-bit file too, and said "original preserved": the folder was empty."""
    p = padded()
    f = photo(tmp_path, p)
    (f.parent / TWIN).unlink()
    stage = tmp_path / "temp [x] 50%" if temp else None
    delete_when(monkeypatch, f, moment)
    done = convert(f, stage)
    out = capsys.readouterr().out
    monkeypatch.undo()
    kept = [q for folder in (f.parent, *([stage] if stage else [])) for q in folder.rglob("*") if q.is_file()]
    assert done["converted"] == 0 and len(done["failed"]) == 1 and len(kept) == 1, (out, kept)
    assert f"the photo is not there any more — its 8-bit copy is kept: {kept[0]}" in out, out
    assert "original preserved" not in out and not f.exists(), out
    assert holds(kept[0], [p])


def refused(*a, **k):
    raise OSError(5, "refused")


@pytest.mark.parametrize("moment", MOMENTS[1:])
def test_a_photo_that_is_there_still_loses_the_8bit_file(tmp_path, moment, monkeypatch, capsys):
    """Control: the same failures, the photo still there -- the 8-bit file goes, the photo stays."""
    f = photo(tmp_path, padded())
    before = md5(f)
    if moment == "the rename (no hard links)":
        monkeypatch.setattr(os, "link", no_link)
        replace = os.replace
        monkeypatch.setattr(os, "replace", lambda s, d, *a: refused() if Path(s) == f else replace(s, d, *a))
    elif moment == "the read-only probe":
        stat, looks, photo_changed = os.stat, [], ct._photo_changed
        monkeypatch.setattr(ct, "_photo_changed", lambda *a, **k: (photo_changed(*a, **k), looks.append(1))[0])
        # once: a stat that keeps failing makes the photo "cannot be read now", and its copy is kept
        monkeypatch.setattr(os, "stat", lambda p, *a, **k: refused(looks.append(1))
                            if len(looks) == 2 and str(p) == str(f) else stat(p, *a, **k))
    else:
        mkdir = Path.mkdir
        monkeypatch.setattr(Path, "mkdir", lambda self, *a, **k: refused() if self.name == tw.PADDED_BACKUP_DIR
                            else mkdir(self, *a, **k))
    done = convert(f)
    out = capsys.readouterr().out
    monkeypatch.undo()
    assert done["converted"] == 0 and "— original preserved" in out, out
    assert md5(f) == before and there(f.parent) == [NAME], out


@pytest.mark.parametrize("state", ["gone", "unknown"])
def test_a_photo_deleted_while_it_was_checked_is_not_said_preserved(tmp_path, state, monkeypatch, capsys):
    """Its 8-bit file is not verified and goes; the line said "original preserved" of a photo that was
    not there."""
    f = photo(tmp_path, padded())

    def refuse(orig, new8):
        if state == "gone":
            os.remove(orig)
        else:
            presence = tw.presence
            monkeypatch.setattr(tw, "presence", lambda p: "unknown" if p == str(f) else presence(p))
        return ("samples_changed", "page 0: a sample differs"), ""
    monkeypatch.setattr(ct, "_second_witness", refuse)
    done = convert(f)
    out = capsys.readouterr().out
    monkeypatch.undo()
    what = "the photo is not there any more" if state == "gone" else "the photo cannot be read now"
    assert done["converted"] == 0 and f"(page 0: a sample differs) -- {what}" in out, out
    assert "original preserved" not in out and there(f.parent) == ([] if state == "gone" else [NAME]), out


# --- m3: what a killed run left beside a photo that is converted already ----------------------------------

LEFT = "{}.0a1b2c3d_0123456789ab.tif"


def converted_folder(tmp_path):
    """Two photos: `a` was converted by the run after the kill, `b` is padded. The killed run's 8-bit
    files beside `a` and beside a photo that is gone, a photo a renaming tool gave a date, all of
    them whole TIFFs."""
    f = photo(tmp_path, eight_bit())
    (f.parent / TWIN).unlink()
    b = f.with_name("b [2] 夏.tif")
    tiffgen.write(b, padded())
    left = [f.with_name(LEFT.format(NAME)), f.with_name(LEFT.format("gone.tif"))]
    for p in [*left, f.with_name("20190815_201908151430_scan.tif")]:
        tiffgen.write(p, eight_bit())
    return f, b, left


def test_a_preset_that_converts_sweeps_beside_every_photo(tmp_path, monkeypatch, capsys, no_age):
    """dev23 swept beside `b` alone: the file beside `a` stayed, run after run."""
    f, b, (beside_a, beside_gone) = converted_folder(tmp_path)
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "Converted to 8-bit now: 1 of 1" in out, out
    assert not beside_a.exists() and beside_gone.exists(), out
    assert "Removed 1 old temporary file(s)" in out and f"  {beside_a}" in out, out
    assert there(f.parent) == sorted(["20190815_201908151430_scan.tif", NAME, b.name, beside_gone.name,
                                      os.path.join("OLD_PADDED", b.name)])


def test_it_sweeps_also_when_nothing_is_padded(tmp_path, monkeypatch, capsys, no_age):
    f, b, (beside_a, _) = converted_folder(tmp_path)
    b.unlink()
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and "Padded 8-bit: 0" in out and not beside_a.exists(), out


def test_a_preset_that_only_reports_names_them_and_leaves_them(tmp_path, monkeypatch, capsys, no_age):
    """Report only: nothing is written or deleted. Each file is named: dev23 named the first."""
    f, b, left = converted_folder(tmp_path)
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys)
    assert rc == 0 and "Left out 2 temporary file(s) of this toolkit" in out, out
    assert all(f"    {p}" in out and p.exists() for p in left), out


def test_a_leftover_too_recent_stays(tmp_path, monkeypatch, capsys):
    """Condition 4 as it was: an hour old. A kill just now may be a run at work."""
    f, b, (beside_a, _) = converted_folder(tmp_path)
    rc, out = run_preset(f.parent, tmp_path, monkeypatch, capsys, convert_padded=True)
    assert rc == 0 and beside_a.exists() and "too recent" in out, out


@pytest.mark.parametrize("answer", ["y", "n"])
def test_the_menu_sweeps_with_the_conversion(tmp_path, answer, monkeypatch, capsys, no_age):
    f, b, (beside_a, beside_gone) = converted_folder(tmp_path)
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ct, "DIAGNOSE_CACHE", False)
    answers = iter([str(f.parent), "-", "-", "2", "", "n", answer])
    monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
    assert ct.run_diagnose_tiffs(cfg()) is True
    out = capsys.readouterr().out
    assert beside_a.exists() is (answer == "n") and beside_gone.exists(), out
    assert (f.parent / "OLD_PADDED" / b.name).exists() is (answer == "y")


def test_only_the_folders_that_hold_one_are_listed(tmp_path, monkeypatch, no_age):
    """The sweep lists a folder; one where Diagnose found no such file is not listed. The converted
    photos are left to the conversion's own sweep."""
    f, b, (beside_a, _) = converted_folder(tmp_path)
    other = tmp_path / "other [x]"
    other.mkdir()
    tiffgen.write(other / NAME, eight_bit())
    listed = []
    sweep = tw.sweep_leftovers
    monkeypatch.setattr(tw, "sweep_leftovers", lambda pairs, *a: listed.extend(pairs) or sweep(pairs, *a))
    leftovers = []
    photos = ct._diagnose_targets([tmp_path], "", "", leftovers)
    assert leftovers == sorted([beside_a, f.with_name(LEFT.format("gone.tif"))])
    ct._sweep_beside_photos(photos, leftovers, [b])
    assert sorted(p for p, _ in listed) == sorted(str(p) for p in photos if p.parent == f.parent and p != b)
    assert not beside_a.exists()
