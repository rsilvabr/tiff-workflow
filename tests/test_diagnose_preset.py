"""
Diagnose as a preset (workflow 7 journalled, report only).

Workflow 7 used to be a Python-only workflow outside the journal, so it could not be
repeated or saved as a preset. It now records its settings (`diagnose`) and a repeat
or preset re-scans the saved roots and REPORTS: it never runs the 16 -> 8-bit
conversion, attended or not. Two new questions narrow the search -- a folder path
the file must sit under (`_EXPORT/TIFF16`) and file-name patterns to skip
(`*NXSTUDIO*`) -- and a cache keyed by size + mtime spares the files already checked.

The scan tests are pure Python; the run tests need ImageMagick (real padded and real
16-bit TIFFs, real round-trip check) and the CLI test needs the whole wizard.
"""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from tiff_workflow import wizard as ct

REPO = Path(__file__).resolve().parent.parent

requires_magick = pytest.mark.skipif(shutil.which("magick") is None,
                                     reason="ImageMagick (magick) required")
requires_cli = pytest.mark.skipif(
    shutil.which("magick") is None or shutil.which("exiftool") is None,
    reason="ImageMagick + exiftool required for the CLI run")


# --- Helpers --------------------------------------------------------


def _touch(path: Path, data: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    return path


def _padded(path: Path) -> Path:
    """8-bit data stored as 16-bit -- what an 8-bit JPEG exported as TIFF16 gives."""
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp8 = path.with_name("_m8_" + path.stem + ".tif")
    subprocess.run(["magick", "-size", "48x48", "gradient:red-blue", "-depth", "8", str(tmp8)],
                   capture_output=True, check=True, timeout=120)
    subprocess.run(["magick", str(tmp8), "-depth", "16", str(path)],
                   capture_output=True, check=True, timeout=120)
    tmp8.unlink()
    return path


def _real16(path: Path) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["magick", "-size", "48x48", "plasma:fractal", "-depth", "16", str(path)],
                   capture_output=True, check=True, timeout=120)
    return path


def real_verdict(path, *a, **k):
    """Stands for the check of one file."""
    return ct.DiagnoseResult(path, "real", "real 16-bit", ("real",))


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _settings(root, scope="_EXPORT/TIFF16", skip="*NXSTUDIO*"):
    return {"roots": [str(root)], "scope": scope, "skip_names": skip, "workers": 2,
            "temp_dir": None, "compress_tmp": "none"}


def _entry(settings):
    return {"kind": "diagnose", "label": ct._diagnose_label(settings), "commands": None,
            "time": "2026-10-17 12:00:00", "manifest_path": None, "manifest_workflow": None,
            "manifest_default_mode": None, "autofind": None, "diagnose": settings}


def _cfg():
    return SimpleNamespace(config=ct.ToolConfig(),
                           save_config=lambda: None)


@pytest.fixture
def home(tmp_path, monkeypatch):
    """Config, cache and the report's Logs\\ all under tmp_path; no prompt may run."""
    monkeypatch.setenv("USERPROFILE", str(tmp_path))
    monkeypatch.setenv("HOME", str(tmp_path))
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)

    def no_prompt(*a, **k):
        raise AssertionError("an unattended Diagnose preset prompted")
    monkeypatch.setattr("builtins.input", no_prompt)
    return tmp_path


def _tree(root: Path):
    """The owner's layout: shoot folder with TIFFs beside _EXPORT and TIFF16 inside."""
    shoot = root / "2025" / "250118_Shoot [FINAL]"
    return {
        "padded": shoot / "_EXPORT" / "TIFF16" / "DSC_0001.tif",
        "real": shoot / "_EXPORT" / "TIFF16" / "DSC_0002.tif",
        "nx": shoot / "_EXPORT" / "TIFF16" / "DSC_0003_NXstudio.TIF",
        "beside": shoot / "DSC_0004.tif",
        "other_export": shoot / "_EXPORT" / "AdobeRGB" / "DSC_0005.tif",
        "backup": shoot / "_EXPORT" / "TIFF16" / "OLD_PADDED" / "DSC_0006.tif",
    }


# --- Discovery ------------------------------------------------------


class TestTargets:
    def test_scope_keeps_only_files_under_export_tiff16(self, tmp_path):
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        found = ct._diagnose_targets([tmp_path], "_EXPORT/TIFF16", "")
        assert set(found) == {t["padded"], t["real"], t["nx"]}, \
            "only TIFF16 files, never the backup folder, the shoot folder or another export"

    def test_scope_accepts_either_slash_and_any_case(self, tmp_path):
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        a = ct._diagnose_targets([tmp_path], "_export\\tiff16", "")
        b = ct._diagnose_targets([tmp_path], "_EXPORT/TIFF16", "")
        assert a == b and a

    def test_skip_names_is_case_insensitive(self, tmp_path):
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        found = ct._diagnose_targets([tmp_path], "_EXPORT/TIFF16", "*NXSTUDIO*")
        assert t["nx"] not in found, "DSC_0003_NXstudio.TIF must match *NXSTUDIO*"
        assert set(found) == {t["padded"], t["real"]}

    def test_several_skip_patterns(self, tmp_path):
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        found = ct._diagnose_targets([tmp_path], "_EXPORT/TIFF16", "*nxstudio*; DSC_0001.*")
        assert found == [t["real"]]

    def test_root_already_inside_the_scope(self, tmp_path):
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        root = t["padded"].parent  # ...\_EXPORT\TIFF16 itself
        found = ct._diagnose_targets([root], "_EXPORT/TIFF16", "")
        assert set(found) == {t["padded"], t["real"], t["nx"]}

    def test_no_scope_keeps_the_old_exclusions(self, tmp_path):
        """Without a scope the search is what workflow 7 always did: the export tree
        and the toolkit's own folders are skipped below the root."""
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        found = ct._diagnose_targets([tmp_path], "", "")
        assert found == [t["beside"]]

    def test_several_roots(self, tmp_path):
        a = _touch(tmp_path / "2024" / "x" / "_EXPORT" / "TIFF16" / "a.tif")
        b = _touch(tmp_path / "2025" / "y" / "_EXPORT" / "TIFF16" / "b.tif")
        _touch(tmp_path / "2026" / "z" / "_EXPORT" / "TIFF16" / "c.tif")
        found = ct._diagnose_targets([tmp_path / "2024", tmp_path / "2025"], "_EXPORT/TIFF16")
        assert found == [a, b]


# --- Journal --------------------------------------------------------


class TestJournal:
    def test_workflow_7_journals_the_root_as_typed(self, tmp_path, monkeypatch):
        """v3.1 phase 6 (W-O12; sweep Q5): the root went into the journal through resolve(),
        which turns a mapped or SUBST drive into its network path."""
        monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        real_resolve = ct.Path.resolve
        monkeypatch.setattr(ct.Path, "resolve", lambda self, strict=False: (
            ct.Path(r"\\server\share\elsewhere") if str(self) == str(tmp_path) else real_resolve(self, strict)))
        monkeypatch.setattr(ct, "_memory_capped_pool_workers", lambda req, *a, **k: req)
        monkeypatch.setattr(ct, "_diagnose_file", real_verdict)
        answers = iter([str(tmp_path), "_EXPORT/TIFF16", "*NXSTUDIO*", "3", "", "n"])
        monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
        cfg = _cfg()
        assert ct.run_diagnose_tiffs(cfg) is True
        assert ct._journal_snapshot(cfg)["diagnose"]["roots"] == [str(tmp_path)]

    def test_workflow_7_journals_its_settings(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
        t = _tree(tmp_path)
        for p in t.values():
            _touch(p)
        monkeypatch.setattr(ct, "_memory_capped_pool_workers", lambda req, *a, **k: req)
        monkeypatch.setattr(ct, "_diagnose_file", real_verdict)
        answers = iter([str(tmp_path), "_EXPORT/TIFF16", "*NXSTUDIO*", "3", "", "n"])
        monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
        cfg = _cfg()

        assert ct.run_diagnose_tiffs(cfg) is True

        snap = ct._journal_snapshot(cfg)
        assert snap["kind"] == "diagnose"
        assert snap["commands"] is None
        assert snap["diagnose"] == {"roots": [str(tmp_path.resolve())],
                                    "scope": "_EXPORT/TIFF16", "skip_names": "*NXSTUDIO*",
                                    "workers": 3, "temp_dir": None, "convert_padded": False}
        assert "[report only]" in snap["label"]
        assert ct._journal_runnable(snap)

    def test_a_later_workflow_clears_the_diagnose_settings(self):
        cfg = _cfg()
        ct._save_last_run(cfg, "diagnose", "d", None, diagnose=_settings("C:\\x"))
        ct._save_last_run(cfg, "compress", "c", [ct._backend_command("compress_tiff_zip.py",
                                                                     ["--mode", "1"])])
        assert cfg.config.last_diagnose is None

    def test_a_diagnose_preset_survives_the_config_sanitiser(self, tmp_path, monkeypatch):
        monkeypatch.setenv("USERPROFILE", str(tmp_path))
        monkeypatch.setenv("HOME", str(tmp_path))
        (tmp_path / ".convert_tiff_config.json").write_text(json.dumps({"presets": {
            "padded": _entry(_settings(tmp_path)),
            "broken": {**_entry(_settings(tmp_path)), "diagnose": {"roots": []}},
        }}), encoding="utf-8")
        mgr = ct.ConfigManager()
        assert list(mgr.config.presets) == ["padded"]


# --- Running the journal --------------------------------------------


@requires_magick
class TestRun:
    def test_unattended_reports_padded_and_touches_nothing(self, home, capsys):
        t = _tree(home)
        _padded(t["padded"])
        _real16(t["real"])
        _padded(t["nx"])
        _padded(t["beside"])
        before = {k: _sha(p) for k, p in t.items() if p.exists()}

        rc = ct._run_journal(_cfg(), _entry(_settings(home)), "Preset: padded",
                             unattended=True)

        assert rc == 0
        assert {k: _sha(p) for k, p in t.items() if p.exists()} == before, \
            "a Diagnose preset must never change a file"
        assert not any(home.rglob("OLD_PADDED")), "the 8-bit conversion ran"
        reports = list((home / "Logs" / "convert_tiff").glob("diagnose_*.log"))
        assert len(reports) == 1
        text = reports[0].read_text(encoding="utf-8")
        assert str(t["padded"]) in text
        assert "Padded 8-bit: 1" in text and "Real 16-bit: 1" in text
        assert str(t["nx"]) not in text, "NXSTUDIO files are skipped"
        assert str(t["beside"]) not in text, "outside the scope"

    def test_second_run_checks_only_new_or_changed_files(self, home, monkeypatch):
        t = _tree(home)
        _padded(t["padded"])
        _real16(t["real"])
        entry = _entry(_settings(home))
        assert ct._run_journal(_cfg(), entry, "Preset: padded", unattended=True) == 0
        cache = json.loads((home / ".convert_tiff_diagnose_cache.json").read_text(encoding="utf-8"))
        assert {v["status"] for v in cache.values()} == {"padded", "real"}

        checked = []
        real_check = ct._diagnose_file

        def spy(path, *a, **k):
            checked.append(Path(path).name)
            return real_check(path, *a, **k)
        monkeypatch.setattr(ct, "_diagnose_file", spy)

        assert ct._run_journal(_cfg(), entry, "Preset: padded", unattended=True) == 0
        assert checked == [], "unchanged files were checked again"

        _padded(t["real"])  # the file is replaced: new size/mtime, now padded
        st = t["real"].stat()
        os.utime(t["real"], ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        assert ct._run_journal(_cfg(), entry, "Preset: padded", unattended=True) == 0
        assert checked == ["DSC_0002.tif"]
        last = sorted((home / "Logs" / "convert_tiff").glob("diagnose_*.log"))[-1]
        assert "Padded 8-bit: 2" in last.read_text(encoding="utf-8"), \
            "the cached padded file must still be reported"

    def test_errors_are_reported_never_cached(self, home):
        t = _tree(home)
        _touch(t["padded"], b"not a tiff")
        rc = ct._run_journal(_cfg(), _entry(_settings(home)), "Preset: padded", unattended=True)
        assert rc == 1, "a file that could not be checked must show in the exit code"
        cache_file = home / ".convert_tiff_diagnose_cache.json"
        cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
        assert cache == {}

    def test_dry_run_checks_nothing(self, home, monkeypatch):
        t = _tree(home)
        _padded(t["padded"])
        monkeypatch.setattr(ct, "_diagnose_file",
                            lambda *a, **k: pytest.fail("a dry run checked a file"))
        rc = ct._run_journal(_cfg(), _entry(_settings(home)), "Preset: padded",
                             unattended=True, dry_run=True)
        assert rc == 0
        assert not (home / ".convert_tiff_diagnose_cache.json").exists()

    def test_missing_root_refuses(self, home):
        rc = ct._run_journal(_cfg(), _entry(_settings(home / "gone")), "Preset: padded",
                             unattended=True)
        assert rc == 1

    def test_attended_run_asks_once_and_never_offers_the_conversion(self, home, monkeypatch):
        t = _tree(home)
        _padded(t["padded"])
        asked = []

        def answer(prompt=""):
            asked.append(prompt)
            return "y"
        monkeypatch.setattr("builtins.input", answer)
        rc = ct._run_journal(_cfg(), _entry(_settings(home)), "Preset: padded")
        assert rc == 0
        assert asked == ["Run it now? [y/N]: "], f"unexpected prompts: {asked}"
        assert not any(home.rglob("OLD_PADDED"))


# --- CLI ------------------------------------------------------------


@requires_cli
def test_run_preset_cli_end_to_end(tmp_path):
    t = _tree(tmp_path)
    _padded(t["padded"])
    _real16(t["real"])
    (tmp_path / ".convert_tiff_config.json").write_text(
        json.dumps({"presets": {"TIFF16 PADDED": _entry(_settings(tmp_path))}}),
        encoding="utf-8")
    env = os.environ.copy()
    env["USERPROFILE"] = str(tmp_path)
    env["HOME"] = str(tmp_path)

    def run(*args):
        return subprocess.run([sys.executable, str(REPO / "convert_tiff.py"), *args],
                              cwd=str(tmp_path), env=env, stdin=subprocess.DEVNULL,
                              capture_output=True, text=True, encoding="utf-8",
                              errors="replace", timeout=300)

    listing = run("--list-presets")
    assert "TIFF16 PADDED" in listing.stdout and "[report only]" in listing.stdout

    r = run("--run-preset", "TIFF16 PADDED")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Padded 8-bit: 1" in r.stdout
    assert "Traceback" not in r.stdout + r.stderr


# --- v2.6.1: the cache serves the conversion, survives an interruption, and the
# --- conversion checks pixels itself ---------------------------------------


def _depth(path: Path) -> str:
    r = subprocess.run(["magick", "identify", "-format", "%z", f"{path}[0]"],
                       capture_output=True, text=True, timeout=120)
    return r.stdout.strip()


@requires_cli
class TestCacheServesTheConversion:
    def test_menu_converts_what_the_preset_found_without_rechecking(self, home, monkeypatch):
        t = _tree(home)
        _padded(t["padded"])
        _real16(t["real"])
        assert ct._run_journal(_cfg(), _entry(_settings(home)), "Preset: padded",
                               unattended=True) == 0

        monkeypatch.setattr(ct, "_diagnose_file",
                            lambda *a, **k: pytest.fail("the menu re-checked a cached file"))
        # folder, scope, skip names, workers, temp dir, preset converts?, convert now?
        answers = iter([str(home), "_EXPORT/TIFF16", "*NXSTUDIO*", "2", "", "n", "y"])
        monkeypatch.setattr("builtins.input", lambda *a, **k: next(answers))
        assert ct.run_diagnose_tiffs(_cfg()) is True

        assert _depth(t["padded"]) == "8", "the padded file was not converted"
        assert (t["padded"].parent / "OLD_PADDED" / t["padded"].name).exists()
        assert _depth(t["real"]) == "16", "a real 16-bit file was converted"


@requires_magick
class TestCacheSurvivesAnInterruption:
    def test_interrupted_run_keeps_what_it_checked(self, home, monkeypatch):
        t = _tree(home)
        for k in ("padded", "real", "nx"):
            _padded(t[k])
        settings = {**_settings(home, skip=""), "workers": 1}
        real_check = ct._diagnose_file
        seen = []

        def stop_on_third(path, *a, **k):
            seen.append(path)
            if len(seen) == 3:
                raise KeyboardInterrupt
            return real_check(path, *a, **k)
        monkeypatch.setattr(ct, "_diagnose_file", stop_on_third)

        with pytest.raises(KeyboardInterrupt):
            ct._run_journal(_cfg(), _entry(settings), "Preset: padded", unattended=True)

        cache = json.loads((home / ".convert_tiff_diagnose_cache.json").read_text(encoding="utf-8"))
        assert len(cache) == 2, "the two files checked before Ctrl+C were lost"

    def test_cache_is_written_while_the_run_goes(self, home, monkeypatch):
        t = _tree(home)
        for k in ("padded", "real", "nx"):
            _padded(t[k])
        monkeypatch.setattr(ct, "_CACHE_SAVE_S", 0)
        sizes = []
        real_save = ct._save_diagnose_cache
        monkeypatch.setattr(ct, "_save_diagnose_cache",
                            lambda cache: (sizes.append(len(cache)), real_save(cache)))
        settings = {**_settings(home, skip=""), "workers": 1}
        assert ct._run_journal(_cfg(), _entry(settings), "Preset: padded", unattended=True) == 0
        assert sizes == [1, 2, 3], f"the cache was not saved file by file: {sizes}"


@requires_cli
class TestConversionChecksPixels:
    def test_a_real_16bit_file_is_never_converted(self, tmp_path):
        """The verdict may come from the cache; the conversion must not trust it."""
        real = _real16(tmp_path / "real.tif")
        before = _sha(real)
        ct._compress_padded_files([real], tmp_path / "staging", workers=1, cfg=_cfg())
        assert _sha(real) == before, "a real 16-bit file was replaced by its 8-bit rounding"
        assert not (tmp_path / "OLD_PADDED").exists()

    def test_a_padded_file_is_still_converted(self, tmp_path):
        padded = _padded(tmp_path / "padded.tif")
        ct._compress_padded_files([padded], tmp_path / "staging", workers=1, cfg=_cfg())
        assert _depth(padded) == "8"
        assert (tmp_path / "OLD_PADDED" / "padded.tif").exists()


# --- v2.6.2: no alias copies piling up in %TEMP% ------------------------------


@requires_magick
class TestBracketAliasesAreReleased:
    """A '[FINAL]' folder makes every magick input go through a bracket-free alias in
    %TEMP%. Across volumes the alias is a full COPY, and v2.6.1 kept every one (~3 per
    file) until the run ended: 434 GB on the owner's C: during one Diagnose preset."""

    def _setup(self, tmp_path, monkeypatch):
        alias_dir = tmp_path / "alias"
        alias_dir.mkdir()
        monkeypatch.setattr(ct, "_magick_alias_dir", alias_dir)
        made = []

        def copy_not_link(src, dst):  # behave like G: -> C:, where linking fails
            if str(dst).endswith(".alias"):     # not the trial link of a volume (round 52)
                made.append(dst)
            raise OSError("cross-volume")
        monkeypatch.setattr(ct.os, "link", copy_not_link)
        return alias_dir, made

    def test_diagnose_check_makes_no_alias(self, tmp_path, monkeypatch):
        """Since audit round 55b it makes none (one per file until 3.4.0-dev21)."""
        alias_dir, made = self._setup(tmp_path, monkeypatch)
        a = _padded(tmp_path / "250118_Shoot [FINAL]" / "_EXPORT" / "TIFF16" / "a.tif")
        b = _real16(tmp_path / "250118_Shoot [FINAL]" / "_EXPORT" / "TIFF16" / "b.tif")

        assert ct._diagnose_file(a).status == "padded"
        assert ct._diagnose_file(b).status == "real"
        assert list(alias_dir.iterdir()) == [] and made == []

    def test_padded_conversion_leaves_no_alias(self, tmp_path, monkeypatch):
        alias_dir, _ = self._setup(tmp_path, monkeypatch)
        src = _padded(tmp_path / "Shoot [FINAL]" / "p.tif")
        staging = tmp_path / "stg"
        staging.mkdir()
        status = ct._process_single_padded(src, staging).status
        assert status == "ok", status
        assert list(alias_dir.iterdir()) == []

    def test_purge_gate_leaves_no_alias(self, tmp_path, monkeypatch):
        """v3.1 phase 7: W3 put two helpers between @_scoped_magick_aliases and
        _compare_tiff_metadata, so the decorator wrapped one of them and Delete OLD_TIFFs
        kept every alias copy until the run ended. Nothing tested the purge gate's aliases."""
        folder = tmp_path / "190815_Film_伊豆沼 [FINAL] 50%"
        _padded(folder / "p 1.tif").rename(folder / "p [1].tif")
        new = folder / "p [1].tif"
        old = folder / "OLD_TIFFs" / "p [1].tif"
        old.parent.mkdir()
        shutil.copyfile(new, old)
        alias_dir, made = self._setup(tmp_path, monkeypatch)
        ok, detail = ct._compare_tiff_metadata(old, new)
        assert ok, detail
        assert made, "precondition: the '[1]' in the name sends magick through aliases"
        assert list(alias_dir.iterdir()) == [], "alias copies were left in %TEMP%"


def test_every_function_that_makes_aliases_releases_them():
    """v3.1 phase 7: code inserted above a `def` slid between it and @_scoped_magick_aliases
    twice (a9c437e, and once caught before a commit); the decorator went to the new code and
    the gate kept its alias copies. Every module function that calls _magick_spec must be the
    wrapper -- read from the module as it runs, not from the text."""
    import ast
    tree = ast.parse(Path(ct.__file__).read_text(encoding="utf-8"))
    callers = sorted(
        fn.name for fn in tree.body
        if isinstance(fn, ast.FunctionDef) and fn.name != "_magick_spec"
        and any(isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id == "_magick_spec"
                for n in ast.walk(fn)))
    assert callers == ["_pages_identical"]      # the purge gate reads by page
    unscoped = [name for name in callers if not hasattr(getattr(ct, name), "__wrapped__")]
    assert unscoped == [], f"_magick_spec called outside an alias scope: {unscoped}"


# --- progress line names the folder, not only the file -----------------------


class TestDisplayPath:
    def test_starts_at_the_root_folder(self, tmp_path):
        root = tmp_path / "2025"
        f = root / "Shoot [FINAL]" / "_EXPORT" / "TIFF16" / "DSC_0001.tif"
        assert ct._display_path(f, [root]) == os.sep.join(
            ["2025", "Shoot [FINAL]", "_EXPORT", "TIFF16", "DSC_0001.tif"])

    def test_picks_the_root_the_file_is_under(self, tmp_path):
        a, b = tmp_path / "2024", tmp_path / "2025"
        f = b / "S" / "x.tif"
        assert ct._display_path(f, [a, b]).startswith("2025" + os.sep)

    def test_long_path_keeps_session_and_file(self, tmp_path):
        root = tmp_path / "2025"
        f = root / ("S" * 60) / "a" / ("b" * 40) / "_EXPORT" / "TIFF16" / "DSC_0001.tif"
        shown = ct._display_path(f, [root])
        assert shown.startswith("2025" + os.sep + "S" * 60)
        assert shown.endswith(os.sep.join(["_EXPORT", "TIFF16", "DSC_0001.tif"]))
        assert "..." in shown

    def test_outside_every_root_shows_the_full_path(self, tmp_path):
        f = tmp_path / "elsewhere" / "x.tif"
        assert ct._display_path(f, [tmp_path / "2025"]) == str(f)


@requires_magick
def test_same_named_files_are_told_apart_on_screen(home, capsys):
    a = _padded(home / "2025" / "S1 [FINAL]" / "_EXPORT" / "TIFF16" / "DSC_0001.tif")
    b = _padded(home / "2025" / "S2 [FINAL]" / "_EXPORT" / "TIFF16" / "DSC_0001.tif")
    settings = _settings(home / "2025", skip="")
    assert ct._run_journal(_cfg(), _entry(settings), "Preset: padded", unattended=True) == 0
    out = capsys.readouterr().out
    for f in (a, b):
        assert ct._display_path(f, [home / "2025"]) in out, f"no folder shown for {f}"


# --- v2.7: the padded conversion records itself in xmpMM:History --------------


def _history(path: Path) -> list:
    r = subprocess.run(["exiftool", "-j", "-struct", "-XMP-xmpMM:History", str(path)],
                       capture_output=True, text=True, encoding="utf-8", timeout=120)
    hist = json.loads(r.stdout)[0].get("History") or []
    return hist if isinstance(hist, list) else [hist]


@requires_cli
class TestPaddedHistory:
    def test_one_entry_appended_earlier_ones_kept(self, tmp_path):
        src = _padded(tmp_path / "photo.tif")
        subprocess.run(["exiftool", "-q", "-overwrite_original",
                        "-XMP-xmpMM:History+={Action=saved,When=2025-01-18T10:00:00+09:00,"
                        "SoftwareAgent=Capture One 16.5}", "-EXIF:Artist=Owner", str(src)],
                       capture_output=True, check=True, timeout=120)
        assert len(_history(src)) == 1

        ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=_cfg())

        assert _depth(src) == "8", "not converted"
        hist = _history(src)
        assert len(hist) == 2, f"History must gain exactly ONE entry (jxl-photo #531): {hist}"
        assert hist[0]["SoftwareAgent"] == "Capture One 16.5"
        new = hist[1]
        assert new["Action"] == "converted"
        assert new["SoftwareAgent"] == (f"{ct.TOOLKIT_NAME} {ct.TOOLKIT_VERSION} "
                                        f"({ct.TOOLKIT_URL})")
        assert "16-bit padded -> 8-bit" in new["Parameters"]
        assert new.get("When")

    def test_a_history_failure_keeps_the_original(self, tmp_path, monkeypatch):
        src = _padded(tmp_path / "photo.tif")
        before = _sha(src)
        real = ct.tw.finish_written_tiff      # since audit round 39 it writes the entry

        def no_history(*a, **k):
            return real(*a, **k)._replace(history=False)
        monkeypatch.setattr(ct.tw, "finish_written_tiff", no_history)
        ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=_cfg())
        assert _sha(src) == before
        assert not (tmp_path / "OLD_PADDED").exists()


def test_toolkit_version_matches_the_newest_changelog_section():
    text = (REPO / "docs" / "CHANGELOG.md").read_text(encoding="utf-8")
    import re
    newest = re.search(r"^## v(\S+)", text, re.M).group(1)
    assert ct.TOOLKIT_VERSION == newest, (ct.TOOLKIT_VERSION, newest)


# --- no silent phases: discovery, the size read and the checks report progress --


def test_fmt_duration():
    assert [ct._fmt_duration(s) for s in (5, 125, 3600 + 5 * 60)] == ["5s", "2m", "1h05m"]


def test_discovery_says_what_it_does(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    _touch(tmp_path / "2019" / "a" / "x.tif")
    ct._diagnose_targets([tmp_path / "2019"])
    out = capsys.readouterr().out
    assert "Searching for TIFFs under" in out
    assert "Found 1 TIFF(s)" in out


def test_size_read_reports_its_batches(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr(ct, "_run_captured",
                        lambda *a, **k: SimpleNamespace(returncode=0, stdout="[]", stderr=""))
    ct._max_image_pixels([tmp_path / f"{i}.tif" for i in range(900)])
    out = capsys.readouterr().out
    assert "Reading the image size of 900 file(s)" in out
    assert "sizes read: 400/900" in out and "sizes read: 800/900" in out


def test_checks_report_time_left(tmp_path, capsys, monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr(ct, "_diagnose_file", real_verdict)
    files = [tmp_path / f"{i}.tif" for i in range(60)]
    ct._diagnose_pool(files, 1)
    out = capsys.readouterr().out
    assert "25/60 checked in" in out and "50/60 checked in" in out
    assert "left" in out


# --- v2.7.1: memory is budgeted per file, not by the largest file of the batch ---


def _concurrency_probe(monkeypatch, sizes, delay=0.15):
    """Files whose one page only ImageMagick can settle: {name: pixels}."""
    import threading
    import time as _t
    state = {"now": 0, "peak": 0, "with_big": []}
    lock = threading.Lock()

    def fake_magick_step(path, *a, **k):
        with lock:
            state["now"] += 1
            state["peak"] = max(state["peak"], state["now"])
            if Path(path).name == "big.tif":
                state["with_big"].append(state["now"])
        _t.sleep(delay)
        with lock:
            state["now"] -= 1
        return False
    monkeypatch.setattr(ct, "_page_is_padded", fake_magick_step)
    monkeypatch.setattr(ct, "_layout_to_convert", lambda path: ([{"spp": 3, "cls": "rgb"}], ""))
    monkeypatch.setattr(ct.tw.tiffraw, "sample_scan", lambda path, stop: [ct.tw.tiffraw.PageSamples(
        "unread", sizes[Path(path).name], 1, "compression 5")])
    return state


def test_small_files_use_every_worker_and_a_huge_one_runs_alone(tmp_path, monkeypatch):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    small = [tmp_path / f"s{i}.tif" for i in range(12)]
    big = tmp_path / "big.tif"
    files = small[:6] + [big] + small[6:]
    bpp = ct.tw.COMPARE_BYTES_PER_PIXEL
    state = _concurrency_probe(monkeypatch, {**{f.name: 30_000_000 for f in small},
                                             big.name: 220_000_000})
    # room for 4 small checks at once, but not for the big one next to anything
    budget = ct._MemoryBudget(4 * 30_000_000 * bpp)

    results = ct._diagnose_pool(files, 4, budget=budget)

    assert len(results) == len(files)
    assert state["peak"] == 4, f"small files did not use every worker: {state['peak']}"
    assert state["with_big"] == [1], "the oversized file ran next to others"
    assert budget.used == 0, "a reservation leaked"


def test_budget_releases_when_a_check_fails(tmp_path, monkeypatch):
    _concurrency_probe(monkeypatch, {f"{i}.tif": 1000 for i in range(5)})

    def boom(*a, **k):
        raise RuntimeError("magick died")
    monkeypatch.setattr(ct, "_page_is_padded", boom)
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    budget = ct._MemoryBudget(10**9)
    files = [tmp_path / f"{i}.tif" for i in range(5)]
    results = ct._diagnose_pool(files, 2, budget=budget)
    assert all(r.detail.startswith("ERROR") for r in results)
    assert budget.used == 0


def test_the_one_pool(monkeypatch):
    """v3.1 phase 7 (W6): Diagnose and the padded conversion ran two copies of one pool. Now
    one: each result reaches the caller's thread as it comes in, a work that raised is
    replaced, the timeout load counts the workers while they run and is 1 after, and a
    Ctrl+C on the caller's thread cancels what has not started."""
    import threading
    import time
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    main = threading.current_thread()
    seen = []

    def work(i):
        if i == 3:
            raise ValueError("boom")
        return ("ok", i, ct._TIMEOUT_LOAD)

    def on_done(n, r):
        assert threading.current_thread() is main
        seen.append((n, r))

    ct._run_pool(list(range(6)), work, 3, on_done, lambda item, e: ("error", item, str(e)), "done")
    assert [n for n, _ in seen] == [1, 2, 3, 4, 5, 6]
    assert sorted(r[1] for _, r in seen) == [0, 1, 2, 3, 4, 5]
    assert ("error", 3, "boom") in [r for _, r in seen]
    assert {r[2] for _, r in seen if r[0] == "ok"} == {3}, "the timeout load must count the workers"
    assert ct._TIMEOUT_LOAD == 1

    started = []

    def slow(i):
        started.append(i)
        time.sleep(0.2)
        return i

    def interrupt(n, r):
        raise KeyboardInterrupt
    with pytest.raises(KeyboardInterrupt):
        ct._run_pool(list(range(40)), slow, 2, interrupt, lambda i, e: None, "done")
    time.sleep(1.5)
    assert len(started) <= 4, f"Ctrl+C let the queue run on: {len(started)} of 40 started"
    assert ct._TIMEOUT_LOAD == 1


def test_budget_line_names_typical_and_largest(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr(ct, "_available_memory_bytes", lambda: (40 * 2**30, "commit"))
    sizes = {"a": 30_000_000, "b": 32_000_000, "c": 220_000_000}
    monkeypatch.setattr(ct, "_image_pixels", lambda paths: dict(sizes))
    budget, pixels = ct._memory_budget(["a", "b", "c"], ct.tw.COMPARE_BYTES_PER_PIXEL, "16-bit check")
    out = capsys.readouterr().out
    assert budget.total == int(40 * 2**30 * ct.WORKER_MEMORY_FRACTION)
    assert pixels == sizes
    assert "typical file 32 MP" in out and "largest 220 MP" in out
    assert "the workers are not reduced" in out


# --- the identify probes read the header only, with a size-scaled timeout ------


def test_depth_probe_pings_and_scales_its_timeout(tmp_path, monkeypatch):
    """A 782 MB film scan on a busy hard disk timed out the depth probe at a fixed
    30 s: `identify` without -ping decodes the whole image. Since audit round 55b only a file that
    is no TIFF is asked for its depth."""
    big = tmp_path / "scan.tif"
    with open(big, "wb") as f:
        f.seek(800 * 2**20 - 1)
        f.write(b"\0")
    seen = []

    def fake(cmd, timeout, text=False, input=None):
        seen.append((list(cmd), timeout))
        return SimpleNamespace(returncode=0, stdout="8", stderr="")
    monkeypatch.setattr(ct, "_run_captured", fake)
    monkeypatch.setattr(ct, "_TIMEOUT_LOAD", 4)
    ct._diagnose_file(big)
    cmd, timeout = seen[0]
    assert cmd[:3] == ["magick", "identify", "-ping"], cmd
    assert timeout > 30 + 800 * ct.TIMEOUT_S_PER_MB, timeout


def test_every_identify_probe_pings():
    src = (REPO / "tiff_workflow" / "wizard.py").read_text(encoding="utf-8")
    import re
    calls = re.findall(r'\["magick", "identify", ([^\]]*)', src)
    assert calls and all(c.startswith('"-ping"') for c in calls), calls


# --- a preset may convert what it finds (opt-in) -------------------------------


@requires_cli
class TestPresetConverts:
    def test_unattended_preset_converts_padded_and_keeps_the_rest(self, home):
        t = _tree(home)
        _padded(t["padded"])
        _real16(t["real"])
        real_before = _sha(t["real"])
        settings = {**_settings(home), "convert_padded": True}
        entry = _entry(settings)
        assert "[converts padded]" in entry["label"]

        assert ct._run_journal(_cfg(), entry, "Preset: padded", unattended=True) == 0

        assert _depth(t["padded"]) == "8", "the padded file was not converted"
        assert (t["padded"].parent / "OLD_PADDED" / t["padded"].name).exists()
        assert _sha(t["real"]) == real_before, "a real 16-bit file was touched"
        report = sorted((home / "Logs" / "convert_tiff").glob("diagnose_*.log"))[-1]
        assert "Converted to 8-bit now: 1 of 1" in report.read_text(encoding="utf-8")

    def test_dry_run_never_converts(self, home):
        t = _tree(home)
        _padded(t["padded"])
        before = _sha(t["padded"])
        entry = _entry({**_settings(home), "convert_padded": True})
        assert ct._run_journal(_cfg(), entry, "Preset: padded", unattended=True,
                               dry_run=True) == 0
        assert _sha(t["padded"]) == before
        assert not any(home.rglob("OLD_PADDED"))

    def test_a_preset_saved_without_the_answer_only_reports(self, home):
        t = _tree(home)
        _padded(t["padded"])
        before = _sha(t["padded"])
        entry = _entry(_settings(home))          # older preset: no convert_padded key
        assert "[report only]" in entry["label"]
        assert ct._run_journal(_cfg(), entry, "Preset: padded", unattended=True) == 0
        assert _sha(t["padded"]) == before


# --- the conversion finishes each file as soon as it is ready -----------------


def test_conversion_replaces_each_file_as_it_finishes(tmp_path, monkeypatch, capsys):
    """v2.7 converted all files first and replaced/printed them only at the end: an
    hour of blank screen on 472 scans, and every staged file kept until then."""
    import time as _t
    monkeypatch.setattr(ct, "RICH_AVAILABLE", False)
    monkeypatch.setattr(ct, "_memory_budget", lambda *a, **k: (None, {}))
    srcs = [tmp_path / "Shoot" / f"p{i}.tif" for i in range(3)]
    for s in srcs:
        _touch(s, b"x" * 2000)
    first_backup = srcs[0].parent / "OLD_PADDED" / srcs[0].name
    seen_backup_before_next = []

    def fake_single(tiff_path, staging):
        if tiff_path != srcs[0]:
            deadline = _t.time() + 5
            while not first_backup.exists() and _t.time() < deadline:
                _t.sleep(0.05)
            seen_backup_before_next.append(first_backup.exists())
        tmp8 = staging / f"tmp8_{tiff_path.name}"
        tmp8.write_bytes(b"z" * 100)
        return ct.PaddedResult(tiff_path.name, tiff_path.parent, "ok", 2000, 100, 95.0, True, None, tmp8,
                               ct.tw.file_identity(tiff_path))
    monkeypatch.setattr(ct, "_process_single_padded", fake_single)

    done = ct._compress_padded_files(srcs, tmp_path / "staging", workers=1, cfg=_cfg())

    assert done == {"converted": 3, "failed": []}
    assert seen_backup_before_next and all(seen_backup_before_next), \
        "a file was only replaced after the whole batch had been converted"
    out = capsys.readouterr().out
    assert f"Shoot{os.sep}p0.tif" in out, "the line must name the folder"


# --- exiftool sees non-ASCII paths (argfile, -charset filename=utf8) ----------


@requires_cli
class TestNonAsciiPaths:
    """exiftool reads its command line in the ANSI code page: under a Japanese folder
    every metadata step failed and the padded conversion refused every file
    (`subfile_restore_failed`) -- the owner's 472 Noritsu scans sit in such folders."""

    def test_padded_file_under_a_japanese_folder_is_converted(self, tmp_path):
        src = _padded(tmp_path / "190815_Filmbbb_伊豆沼_夏" / "NORITSU" / "0014_14.tif")
        subprocess.run(["exiftool", "-q", "-overwrite_original", "-EXIF:Artist=Owner",
                        src.name], cwd=str(src.parent), capture_output=True, check=True,
                       timeout=120)
        done = ct._compress_padded_files([src], tmp_path / "staging", workers=1, cfg=_cfg())
        assert done == {"converted": 1, "failed": []}, "the file under a Japanese folder was refused"
        assert _depth(src) == "8"
        r = subprocess.run(["exiftool", "-s3", "-EXIF:Artist", src.name], cwd=str(src.parent),
                           capture_output=True, text=True, timeout=120)
        assert r.stdout.strip() == "Owner", "EXIF was not carried over"
        assert len(_history_rel(src)) == 1

    def test_metadata_compare_reads_a_japanese_path(self, tmp_path):
        a = _padded(tmp_path / "松本城" / "a.tif")
        b = tmp_path / "松本城" / "b.tif"
        shutil.copy2(a, b)
        match, detail = ct._compare_tiff_metadata(a, b)
        assert match is True, detail


def _history_rel(path: Path) -> list:
    """xmpMM:History read with a relative name (cwd), so the test's own exiftool call does
    not hit the very ANSI-command-line problem under test."""
    r = subprocess.run(["exiftool", "-j", "-struct", "-XMP-xmpMM:History", path.name],
                       cwd=str(path.parent), capture_output=True, text=True,
                       encoding="utf-8", timeout=120)
    hist = json.loads(r.stdout)[0].get("History") or []
    return hist if isinstance(hist, list) else [hist]
