"""Audit round 55b (3.4.0-dev22): Diagnose reads the samples of a TIFF itself, every page of them.

First the leftovers of round 55a's re-check: the thumbnail of a gray page of 24 bits or more that
ImageMagick reads as another picture (m1), and what Restore says of a wrong copy beside an `x.tiff`
(b of the first check)."""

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
from test_audit_round53 import thumbnails  # noqa: E402
from test_audit_round54 import restore_all  # noqa: E402
from test_audit_round55 import (ALPHA, BLACK, LOST, NEGATIVE, NEGATIVE_BITS, RGB, WHITE,  # noqa: E402
                                WRONG, deep, earlier_run, folder_of, md5)

from tiff_workflow import common as tw  # noqa: E402
from tiff_workflow import wizard as ct  # noqa: E402

pytestmark = need_tools

FOLDER = "190815_Film_伊豆沼_夏 [FINAL] 50%"


@pytest.fixture(autouse=True)
def plain_screen(monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)


# --- leftovers of round 55a ----------------------------------------------------------------------

@pytest.mark.parametrize("bits", [24, 28, 32])
def test_no_thumbnail_is_made_of_a_deep_page_read_wrong(tmp_path, monkeypatch, capsys, bits):
    """m1. dev21 asked "more than 23 bits" first, which calls a thumbnail fine: a negative, or the
    alpha as the picture, with `OK`."""
    wrong = {"white": ([deep(bits, 1, WHITE)], NEGATIVE_BITS.format(bits)),
             "white, alpha": ([deep(bits, 2, WHITE, [ALPHA])], NEGATIVE),
             "planar, alpha": ([dict(deep(bits, 2, BLACK, [ALPHA]), planar=2)], LOST)}
    right = {"gray": [deep(bits)], "RGB": [deep(bits, 3, RGB)],
             "planar RGB": [dict(deep(bits, 3, RGB), planar=2)]}
    files, folder = folder_of(tmp_path, {**{k: v[0] for k, v in wrong.items()}, **right})
    rc, out = thumbnails(folder, monkeypatch, capsys)
    assert rc == 0, out
    for case, f in files.items():
        made = f.with_name(f.stem + "_thumb.jpg").exists()
        if case in right:
            assert made and "bits per sample: ImageMagick keeps 23" in tw.written_wrong(str(f)), case
        else:
            why = f"page 0 {wrong[case][1]}"
            assert not made and f"SKIP (no thumbnail: {why}) | {f.name}" in out, (case, out)
            assert tw.written_wrong(str(f)) == why, case


@pytest.mark.parametrize("case", ["planar, alpha", "white, alpha", "CIELab"])
def test_restore_says_what_it_knows_of_a_wrong_copy_beside_a_tiff(tmp_path, monkeypatch, capsys, case):
    """b. `x.tiff` is written as `x.tif`; Restore puts the original back next to it."""
    copy, backup = earlier_run(tmp_path, monkeypatch, WRONG[case])
    original = backup.with_suffix(".tiff")
    backup.rename(original)
    before = md5(original), md5(copy)
    capsys.readouterr()
    restore_all(copy.parent, monkeypatch)
    out = capsys.readouterr().out
    restored = copy.with_suffix(".tiff")
    assert (md5(restored), md5(copy)) == before and not original.exists(), out
    assert "not the compressed copy" not in out, out
    assert (f"KEPT BESIDE IT: {copy.name} -- if it is the compressed copy of the restored "
            f"{restored.name}, it is a wrong one (WRONG_COPY (page 0 ") in out, out
