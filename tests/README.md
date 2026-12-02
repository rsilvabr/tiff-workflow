# Test Suite for tiff-workflow

One suite: `pytest tests`. Since v3.0.0 the three backends are Python (since v3.1 modules
of the package `tiff_workflow/`: `compress_tiff_zip.py`, `copy_exif_to_tiff.py`,
`generate_thumbnails.py`, sharing `common.py`, with the wizard in `wizard.py`, all started through
`convert_tiff.py`), so the same runner covers the wizard and the backends. The Pester
suites and every `tests/*.ps1` of the PowerShell edition (up to v2.9.1) are gone with the
scripts they read.

## Python Tests (pytest)

### Setup
```bash
pip install pytest numpy tifffile
```

The end-to-end tests also need ImageMagick 7 (`magick`) and exiftool on PATH. They skip
automatically when a tool is missing, so the suite is safe to run anywhere -- but the coverage
is only real where the tools exist.

### Run Python tests
```bash
# Run everything (from the repo root)
pytest tests -v

# Unit tests only
pytest tests/test_convert_tiff.py -v

# The backend rules, without ImageMagick or exiftool (about a second)
pytest tests/test_backend_invariants.py -v

# Regression suite only
pytest tests/test_regression_classes.py -v

# Skip two of the slow end-to-end groups
pytest tests -v -k "not InPlaceExif and not ExitCodeContract"

# Run with coverage
pytest tests --cov=..
```

### `backends.py` -- how a test starts a backend
- `backend_cmd(lane, script, args)` builds the command line of one backend run: the Python that runs the tests (`sys.executable`), the script, the arguments. `run_backend(...)` runs it as an unattended subprocess (stdin closed) and decodes the output as UTF-8
- `LANES = ["parallel", "sequential"]`. `parallel` is the backend's default (`--workers` as the script has it). `sequential` adds `--force-sequential` for compress and `--workers 1` for copy_exif and generate_thumbnails, unless the test already chose
- **Every end-to-end test runs once per lane.** This replaces "both shells" (Windows PowerShell 5.1 = sequential, PowerShell 7 = parallel) of the PowerShell edition. The per-file work is one implementation now; what is left of that axis is whether it runs on the caller's thread or on a thread pool
- `stdin_bytes(kwargs)`: what a stand-in for `subprocess.run` was given on stdin -- `input=` or the temp file `run_captured` passes as `stdin=` (audit round 33)
- The suite runs on every Python from 3.9 (the backends' floor) to the newest: `py -3.9 -m pytest tests`, `py -3.15 -m pytest tests`. `Path.write_text(newline=)` is 3.10+: the tests write exact bytes with `write_bytes`

### `test_backend_invariants.py` covers
- 300 tests that run the Python backends with ImageMagick and exiftool replaced by fakes (`FakeTools` answers every tool call and records the order of the steps). No tools needed. Each test names the audit round its rule comes from
- What a failed step leaves behind, on the paths a real run cannot reach: copy_exif with `-OutputDir` leaves neither the copy nor a staged file (12 failure points), and on success only the staged ZIP; the tag list of the JPEG copy (`_jpeg_copy_args`)
- The staging loops (modes 1-8, copy_exif `-CompressZip`): the six error lines of a staged file that did not land (destination missing, wrong size, the move's own error), each counted once; `tw.land_staged_file` on its own (same volume, another volume, the folder made only when asked)
- The steps of a group in `run_modes`, each called on its own (`_run_group`, `_move_staged`, `_archive_originals`, `_delete_sources`): mode 8 checks the file where it landed before it deletes the source; a staged file that failed its gate is dropped, never moved; modes 0/9 never archive an original whose copy failed or whose worker raised
- v3.1, the thumbnail page inside `process_job` (`_write_with_thumbnail`, `TestThumbnailWrite`): the magick calls of `-GenerateThumbnail` -- since v3.1.1 two, the thumbnail and then page 0 of the SOURCE with it, the main image compressed once (until then a temp TIFF compressed it twice), and the page markers written with the metadata; a thumbnail that fails, is not written or cannot be joined falls back to the main image alone -- `[no thumb]`, the gate then expects ONE page and the history does not claim a thumbnail; a failed page marker is a `WARN ... [thumb marker failed]`; a failed main image, a full disk in the middle of a write and "success" without a file leave nothing behind (no partial output, no metadata container, no temp file), in place and in a copy mode
- v3.1, copy_exif `-OutputDir` names (`_dest_name`, `TestCopyExifOutputNames`): the second session that holds `DSCF0001.tif` gets `_v2` with a `RENAME` line, also with `-Overwrite` and with `-CompressZip`; a third gets the next free number and a name already on disk is never taken; a dry run gives each session its own name; a folder listed twice is not its own rival; without `-OutputDir` nothing is renamed
- v3.1, what `run_modes` decides before a worker starts (`_plan_jobs`, `TestPlan`): mode 2 `Numbered` / `Overwrite` / `Skip` for two sources with one name (the dropped one is reported and never compressed); modes 0/9 refuse a multi-page file while planning and write a temp sibling, never the file itself; a dry run plans without creating the staging folder; a failed archive is a counted error; a copy mode whose output resolves onto its own source is refused; mode 5 never climbs above the input root
- v3.1, mode 8 without `-StagingDir` (`TestMode8DefaultStaging`): an unattended run is never asked and stages in `_cs8_<id>` inside the input folder (in the temp folder for several roots), which is gone afterwards; on an interactive console Enter / `y` go on, `n` ends the run with exit 1 before anything is made, end of input counts as Enter; with `-StagingDir` or `-DryRun` there is no question
- v3.1 phase 3, small defects fixed (each test fails on the v3.0.0 behaviour): the SKIP line of a compressed file that has its thumbnail is the same in every mode (`TestPlan`); the skipped duplicate of mode 2 has its `[n/total]`; the memory limit of the workers starts from the `-CapWorkers` value; one resolver of the input folders for the three backends (`tw.resolve_input_dirs`: each entry once, a missing folder listed twice is one error, a file is a root only for generate_thumbnails); copy_exif `-AutoFind` leaves out the sessions below a `-ExcludeFolders` name and says how many (`TestCopyExifAutoFind`); the page count is `identify -ping` (what is sent to magick); an `-OutputDir` that names a file is refused by the three backends before the tools are looked for and before a log exists; mode 2 with its output in the input folder (`TestMode2InTheInputFolder`): with `-Overwrite` a source is never replaced by another source of the same name, whichever is listed first, the in-place write of a root file stays allowed, and the copies into the root are announced once; generate_thumbnails says when `-Workers` is above its limit (`MAX_PARALLEL`) and runs with the limit. What a job made for itself is gone when it ends in an error, whatever the error (`TestNothingOfAJobIsLeftBehind`, and the copy_exif twin in `TestCopyExif`): an exception raised by each step after the write, in the four ways a job writes (in place, staged, straight to its destination, modes 0/9), a write that dies half way, a staged file the page gate refused; an output of an EARLIER run at the destination is not deleted by a failure that comes before the write, and a good staged file stays for the caller
- v3.1 phase 3, the inside of the backends: the five tool helpers raise `tw.ToolError` (`TestGatesFailClosed`: `exiftool` and `magick_run` raise on a non-zero exit with the tool's text, and when the tool cannot be started; `exiftool(check=False)` keeps a batch's output; `max_image_pixels` uses a batch exiftool exits 1 on and `get_compression_map` drops a failed chunk; the subfile marker writes answer False when exiftool exits 1); `FakeTools` and every double follow that contract (`fake_exiftool`, `tool_fails`), and the error lines still carry magick's message (compress, copy_exif ZIP, thumbnails). One parser of the result lines (`tw.result_kind`, `TestResultKinds`): a misspelt kind counts as an error. compress reads its staging folder from `run.staging` only (`TestSourceRules`). `tw.run_captured` works with thread creation forbidden (it replaced a text match on the source)
- v3.1 phase 4, fewer exiftool processes per file: `tw.exiftool_commands` runs several commands in one exiftool and reads each one's status and output between its own `${status}` markers (a marker without a number is a failure; real run in `test_exiftool_stdin.py`, hostile path); `tw.tiff_facts` reads the compression, the layout and the page markers of the source in one call (an unreadable layout refuses the rewrite, a missing compression tag is refused by copy_exif); `tw.finish_written_tiff` writes the metadata, the page markers and the history entry (since v3.1.1 as ONE command: one rewrite of the file; the history entry assigned with `=` after the copy -- `+=` there doubles the copied entries and `test_compress_history.py` fails). `FakeTools` answers `tiff_facts` and `finish_written_tiff` and sends the metadata restore through the exiftool double. `test_v31_backends.py`: copy_exif `-CompressZip` keeps the page markers of a 2-page TIFF
- generate_thumbnails: `-Remove` keeps a `.tif` larger than `-Size` or one it cannot measure (`_own_thumbnail`), a taken thumbnail name is numbered (`_plan`), what one thumbnail sends to magick
- Gate order: an in-place write replaces the original only after every gate; the metadata is parked first and restored from the container; a staged file for its own place is verified like an in-place write; modes 0/9 land the copy, then archive (round 26), and an interrupt puts back an original whose copy never landed
- Fail-closed gates: page count, ZIP integrity, pixel compare (same page count, every page), extra pages, sample layout, associated alpha, the metadata container, the subfiletype restore -- a timeout, a non-zero exit or unparseable output is a failure
- What is sent to the tools: magick input literal and output `%`-escaped, `-type` from the source layout, exit 0 without a file is an error; exiftool arguments on stdin; the copy_exif tag list (geometry excluded, never `-unsafe`, a RAF never gives its focal-plane resolution or ICC); SafeMode passes the restricted `REDUCEDIMAGE`/`REDUCED` list
- Paths and moves: exclusion relative to the root, short generated names, cleanup of this run's files only, a read-only destination, a move from another volume copies next to the destination first, stranded originals
- The command line (v3.1, D3): `--kebab-case value`, every yes/no as `--x` / `--no-x`, no abbreviation, names with their exact case, a refusal that names the option once; what cannot be bound is refused with exit 2 (T5) before anything is touched. What the line alone refuses -- no `--mode`, `--mode 10`, `--input-dir` with `--input-dir-file`, a path in `--exclude-folders`, `--thumb-page 0` with a thumbnail, a thumbnail `--size`/`--format` out of range -- exits 2 too, with one ERROR line, before the tools are looked for and before a log exists (each backend). The old command line is `tools/legacy_args.py`'s (`test_legacy_args.py`)
- v3.2, `--recompress-zip`, the kept date and `--include-folders` (`TestRecompressZip`, `TestTheDateIsKept`, `TestNoGainMemory`, `TestIncludeFolders`): a Deflate file without a predictor goes the way of an uncompressed one (predictor read, magick, history, gates, swap, in that order) and anything else -- a predictor, floating point, 1 bit, palette, LZW -- stays today's SKIP line; an unreadable predictor is an ERROR and nothing is written; a rewrite that is not smaller by `--recompress-min-saving` (same size included) is dropped before any gate and the source stays; the History entry has no struct character (a comma cut it short); a result that is not OK/WARN never lands -- with its leftover still on disk, mode 9 keeps the original in place (until v3.2 only an ERROR stopped the landing); the saving is counted only for a file that landed. A file that takes its original's place keeps the original's dates in place, in mode 8 through the staging and in mode 9 through the temp sibling, a copy elsewhere gets its own, a date that cannot be set is said. The no-gain memory: written by the caller once at the end (also after an interrupt), read next time without starting magick (in the worker and in the plan of modes 0/9), a changed file tried again, a save merges what another run saved, a dry run never writes it, an unreadable file is an empty memory and a WARN, blank turns it off, default in the user profile. `path_included`: the root's own name counts, a folder above it does not, whole names; `_collect_files` with exclude and include together
- v3.2, `--zip-predictor auto` and the zipcheck record (`TestZipPredictorAuto`, `TestPredictorProbe`): `on` never probes and writes what it always wrote; `auto` decides BEFORE the write (probe, then magick), writes `-define tiff:predictor=1` only when the sample is more than 2 % smaller without it (plain and thumbnail paths alike), keeps the predictor on a close call or when the probe has no answer (then no record); a dry run probes nothing; a recompression the sample says will not pay is never written (SKIP, remembered), one it favours is written and the exact gate decides; the History ends in `zipcheck 1 predictor N` only when the predictor was chosen, with no struct character; a candidate whose LAST History entry is tiff-workflow's `zipcheck 1 predictor 1` is skipped without a probe -- not when another program wrote after, the record names the other predictor, another version, or another agent. `tw.predictor_probe`: one magick reads page 0 (`[0]`, `%` escaped) and writes four 16-row bands both ways, the sample files are removed, a small page is its own sample, an unknown size or a failure is no decision
- v3.2, the review's fixes (`TestRecompressZip`, `TestZipPredictorAuto`, `TestNoGainMemory`, `TestTheDateIsKept`): a `--recompress-zip` candidate the rewrite refuses before writing (associated alpha that is not opaque, an unreadable layout, `--generate-thumbnail` refused) is `SKIP (<comp>: not rewritten - <why>)`, while a file to compress keeps today's ERROR word for word; `--zip-predictor auto` probes only 8/16-bit gray, RGB, RGBA and CMYK (float, palette and 1-bit pages are written as `on`, no record); without a profile folder the no-gain memory is off with a WARN (no `~` folder); the date is kept in mode 0 and when mode 8 lands from a staging folder on another volume (the copy path)
- Audit round 32, the IPTC times: `finish_written_tiff` leaves the five IPTC time tags out of the copy only when the written file holds them exactly as the source (equal / missing / different / unreadable, and no read at all for a source without them); compress gives it the ORIGINAL's times (in place and in mode 9, the '%' name's container path); `tiff_facts` reads them in its one exiftool call; copy-exif's self-copy excludes them
- Audit round 33, no thread for stdin: from Python 3.13, `subprocess.run(input=, timeout=)` writes the input from a thread on Windows; `run_captured` hands stdin over as a temp FILE. With thread creation forbidden it still works with stdin input and a timeout, kills on the timeout, and a 4 MiB input (larger than any pipe buffer) reaches the program intact (length + SHA-256). `test_memory_subprocess.py` T2b runs the wizard's real `_run_exiftool` the same way. The test doubles that patch `subprocess.run` read stdin through `backends.stdin_bytes`, the input whichever way it was passed
- AST rules on the source (`TestSourceRules`): only `tiff_workflow/common.py` starts a process and only in `run_captured`; identify/compare go through `magick_probe` (a timeout); `os.replace` only inside `move_file_replacing`, never `shutil.move`; compression is read from `-IFD0:Compression`; the exit code is `main()`'s return value, with no bare `return`; the overlay reader is the wizard's, function for function
- It replaces the checks that matched the SHAPE of the PowerShell source, and `test_ps_helper_parity.py` (deleted: every helper has one copy now)

### `test_convert_tiff.py` covers
- `_format_size()` - file size formatting
- `truncate_path()` - path truncation
- `build_compress_command()` - command building
- `build_copy_exif_command()` - command building
- `_compare_tiff_metadata()` - TIFF comparison using magick compare RMSE (all pages)
- `_is_real_16bit()` - diagnose: real 16-bit vs padded 8-bit, incl. Capture One 2-page layout (in memory since v3.1.1: no temp folder)
- `_compress_padded_files()`, `run_purge_old_tiffs()` gates, `_magick_spec()`, the size-scaled timeouts, page-count gates

### `test_manifest.py` covers
- Manifest encoding (BOM in, ANSI refused, `;`-delimited refused, `;` in paths refused)
- Mode parsing (Excel floats, fractions/text/out-of-range refused, comment rows ignored whole)
- Guards: `..` traversal, source overlaps, output collisions (modes 2/4/5), mode-8 delete gate
- Generation (per-folder vs root entries, backup/output folder exclusions), repeat-last

### `test_inputdir_file.py` covers
- `--input-dir-file` end to end in the two backends that take it, compress and copy_exif (non-ASCII folder list, both lanes), the gates (`--input-dir` with it: exit 2 in both backends, before a log; a missing or empty list: exit 1), and the wizard's spill rewrite plus its temp-file cleanup

### `test_stranded_originals.py` covers
- Round 25: originals left in `OLD_TIFFs/` with nothing in their place are reported in every mode (and mode 0 only at its own depth), `-RestoreStranded` puts them back and the same run compresses them, a dry run moves nothing, ambiguous and excluded backups are left alone, paths past 260 characters are seen and restored (both lanes, hostile folder)

### `test_mode9_keep_original.py` covers
- Round 26: modes 0/9 archive an original only after its copy landed -- a killed run (`taskkill /T /F`, polled every 50 ms) never leaves a place empty; an edit saved during the run is never archived; staged and in-place runs, `.tiff` sources, a second run over its own output (hostile folder). The order of the landing steps and `move_file_into_place` are pinned without the tools in `test_backend_invariants.py`

### `test_wizard_stranded.py` covers
- Round 26: the wizard offers `-RestoreStranded` after a run that ends with stranded originals (never on presets or dry runs; the flag is one more argument of the same command), and option 5 can restore only the stranded ones (same rule as the backend, never over a file)

### `test_move_old_backups.py` covers
- Round 25: `tools/move_old_backups.py` (formerly `move_old_padded.py`) never moves a backup whose original place is empty (same name, `.tif`/`.tiff`, `_vN` and timestamped backups, sidecars), re-checks before each move, exits 1 when it kept any; `--folder` is required and picks its own destination

### `test_exiftool_stdin.py` covers
- Round 27: exiftool never gets an argfile PATH on its command line (it reads it in the ANSI code page). Static: `generate_thumbnails.py` never calls exiftool, and Python (`tiff_workflow/wizard.py`, `tiff_workflow/common.py`, `tools/real_photo_battery.py`) only passes `"-@", "-"`. Real (needs a non-UTF-8 ANSI code page): `%TEMP%` set to `一時 Ωμ ąę [x] 100%`, compress modes 1/8/0 and copy_exif `-CompressZip` in both lanes (plus a three-worker run in the parallel lane), and `_tiff_metadata_signature` / `_image_pixels` with `tempfile.tempdir` there. Defines `exif_stdin`, the helper the other tests use to read tags with a Japanese path

### `test_dry_run_creates_nothing.py` covers
- A `-DryRun` creates no staging/output folder and changes nothing in the fixture folder: compress modes 1/2/8, copy_exif `-CompressZip -StagingDir`, generate_thumbnails `-OutputDir` (both lanes, hostile folder). A pin, not a regression: it passes before round 27 too (there is no `TEMP_DIR` setting here, unlike jxl-photo #613/#614)

### `test_version_parity.py` covers
- The release number has one copy, `tiff_workflow/__init__.py` (v3.1 phase 9): the wizard, `common` (the three backends read it there) and the entry point carry none of their own. `convert_tiff.py --version` prints `tiff-workflow <version>` and exits 0; every backend's `-DryRun` output carries `tiff-workflow <version> | <script>.py | Python <n>` (both lanes)

### `test_compress_history.py` covers
- The `xmpMM:History` entry `compress_tiff_zip.py` appends (both lanes, hostile folder, a `%` in the file name), in the four ways the per-file work runs (a copy mode and mode 2 in place, each sequential and parallel with three workers): exactly one entry in the padded conversion's format, earlier entries kept and not doubled (jxl-photo #531), a second mode 0 run adds nothing, mode 8 `-DeleteSource` and `-GenerateThumbnail` (page markers intact), and the Delete OLD_TIFFs gate still accepts the pair

### `test_io_rewrites.py` covers
- v3.1.1, the I/O round: what a file costs in writes, with real tools on a hostile path (the direct route and a `%` name through the metadata container). The writes after magick -- the metadata, the page markers, the History entry -- are ONE exiftool command, one rewrite of the file (three until v3.1.1-rc1); the History keeps the earlier entries once each, the markers and a UTF-8 IPTC keyword survive, and the bytes equal the three old commands run one exiftool each. `--generate-thumbnail` compresses the main image ONCE, reading page 0 of the source (until v3.1.1-rc1 a temp TIFF, compressed twice), and rewrites the output once: the page markers go with the metadata. The page classifiers (`tiff_has_only_subfile_pages`, `tiff_has_thumbnail_page`) read the directories (`identify -ping`, what is sent to magick), give the answers of the full identify on the layouts the gates meet, and a scan with damaged pixels is still an image and its preview (the integrity gate sees the damage; since round 33 the damage covers page 0's first strip from its zlib header, so the fixture fails its full identify every time -- in mid-strip it decoded 24 times in 200). Diagnose's 16-bit check (`_is_real_16bit`) is one `magick compare` in memory: no command writes a file (until v3.1.1 an 8-bit and a 16-bit temp TIFF), and the RMSE of a padded, a real and a padded 2-page file is the one of the old file route

### `test_old_padded_skipped.py` covers
- Round 31: the backends skip `OLD_PADDED/`, where the wizard's padded conversion keeps the 16-bit originals, as compress skips its own `OLD_TIFFs/` (real files, both lanes, `写真 [x] 50% 伊豆沼`): compress modes 3, 8 and 9 leave the original kept there byte for byte and write nothing into the folder (until v3.1.1 mode 8 rewrote it in place, 9 made `OLD_PADDED/OLD_TIFFs/`, 3 `OLD_PADDED/ZIP/`), log the skip and compress the photo beside it; a run pointed AT the folder still compresses what is in it (matched below the scan root); `generate_thumbnails --recursive` writes no thumbnail into it

### `test_iptc_times.py` covers
- Audit round 32, real files, `写真 [x] 50% 伊豆沼`: a raw IPTC block as Capture One writes it (times without a zone, a Japanese caption, UTF-8), written with exiftool's `IPTC` block tag: compress in modes 8 and 9, both lanes, keeps `15:02:12` without a zone (a '%' name, through the container, and a plain one) and a camera's `+09:00`; copy-exif's self-copy with a camera JPEG leaves the TIFF's own times alone, and so does copy-exif `--compress-zip` (both lanes); the wizard's padded conversion keeps them

### `test_recompress_zip.py` covers
- v3.2, real files, both lanes, `写真 [x] 50% 伊豆沼`, on a Capture One export in small (16-bit RGB in Deflate without a predictor, a 160 px reduced page, EXIF/XMP/UTF-8 IPTC with Japanese text, an ICC): `--recompress-zip` in mode 8 makes it smaller with a predictor, both pages pixel-identical, every tag and the ICC kept, the History entry, the date kept, and a second run over its own output changes nothing; mode 9 keeps the original byte for byte in `OLD_TIFFs`; a copy mode writes a smaller copy and leaves the source; `--recompress-min-saving 50` leaves the file byte for byte, remembers it (`TIFFWORKFLOW_NO_GAIN`) and the next run does not try it again; the dry run names the files. An ordinary compression in place (modes 8 and 9, no new option) keeps the date too. `--include-folders TIFF16` compresses only the TIFF16 folder of a tree. `--zip-predictor auto`: noise on 4 levels comes out without the predictor, smaller than with it, pixel-identical, its History ending in `zipcheck 1 predictor 1`, and a later `--recompress-zip` skips it by that record; a smooth plasma keeps the predictor with `zipcheck 1 predictor 2` (mode 9, the original in `OLD_TIFFs`). `tests/conftest.py` turns the no-gain memory off for every test (`TIFFWORKFLOW_NO_GAIN` set but empty). The batch read of the predictors keeps the answers of the other files when one of them cannot be read (gone, not a TIFF): exiftool exits 1 for the batch

### `test_console_encoding.py` covers
- What reaches a pipe is UTF-8, with Japanese folder names intact (`260517_谷津バラ園_お台場 [FINAL]`): a backend's streamed lines and its first `Log:` line (both lanes, 2026-10-17), and since round 31 the wizard's own output -- `--list-presets` and a `--run-preset --dry-run`, its own lines and the backend lines it streams (until v3.1.1 the ANSI code page, every Japanese name `?`)

### `test_release_notice.py` covers
- The menu's new-release notice with **no network** (`_latest_release_tag` monkeypatched): newer/same/older/beta/exe tags, a day without an answer stays unmarked, one answer per day, the background thread keeps a late answer and writes only its two config keys, `--run-preset`/`--list-presets`/`--version` never ask, the environment variable and `check_for_updates` switch it off. `conftest.py` sets `TIFFWORKFLOW_NO_UPDATE_CHECK=1` for every other test

### `test_wizard_registry.py` covers
- v2.9.0: the wizard's option REGISTRY (`convert_tiff.py`, "Option Registry"). T1 **golden**: `tests/data/wizard_registry_golden.json` holds the command lines `build_compress_command` / `build_copy_exif_command` produced before the registry existed, for 13 workflow dicts, in the two forms the PowerShell edition wrote (`pwsh -NoProfile -File <script>.ps1 args` and the Windows PowerShell 5.1 `-Command` line). The file is unchanged and **never regenerated**. The test compares today's ARGUMENTS with the golden ones translated into v3.1's form by `tools/legacy_args.py` (option by option; only what runs them changed: this Python and `<script>.py`), and checks that neither golden form is read by `_journal_step` (v3.1: a preset saved by v2.x is refused), while today's own command round-trips through the journal. T2 coverage: every parameter of every backend's `PARAMS` table (`_backend_param_names`) is in `REGISTRY` or `NOT_OFFERED` with a reason, and nothing registered is missing from the script. T3 the per-run Advanced options screen, plain and rich UI: "No" stores nothing, an edited value equal to the default is still emitted, a value not edited is not, invalid values are not stored, the two backends of workflow 4 stay apart, and `step_basic_params` ends with the screen (v3.1: it calls it itself, so no workflow can skip it; checked by running it). T4 a saved workflow that carries `advanced` rebuilds the same argv. `tests/conftest.py` answers "No" to the Advanced screen for every other test (they script the prompts); this file keeps the real one

### `test_journal_lines.py` covers
- What a journal (a preset, the last run) holds since v3.1 (T8): each step as `[subcommand, *args]` (`compress`, `copy-exif`, `thumbnails`; `_journal_line`), no Python and no folder -- a repeat runs the backend next to the wizard (round 24). `_journal_step` reads a step with the backend's own table and reader (`tw.parse_args`): today's journal round-trips for every backend, and what a step deletes (`--delete-source`, compress mode 8, the last one given wins) is what the backend binds (round 28). Refused, whole, nothing run: what v3.0.0 saved (`[<python>, <folder>/compress_tiff_zip.py, -Mode 9 ...]`), what the PowerShell edition saved (`pwsh -File <script>.ps1`, `powershell -Command`), a line its backend would refuse (an abbreviation, another case, a value out of range, an option of another backend), a backend whose table cannot be read; also when one step of two is bad. The old preset stays in the config and the message says to save it again; the same preset in today's form runs; a dry run of a preset adds `--dry-run` once. The real `--run-preset` on a PowerShell-form preset exits 1, with and without `--dry-run`, runs nothing and leaves the config byte for byte, and a v3.0.0 preset that points at an older copy runs nothing of it (`test_presets.py`)

### `test_entry_point.py` covers
- v3.1 phases 8 and 9, one entry point (`tiff_workflow/cli.py`, started by `convert_tiff.py`): `convert_tiff.py compress|copy-exif|thumbnails ...` runs that backend in the same process, exactly as `python -m tiff_workflow.<module>`: the three names are the three backends, `sys.argv` is given back, the exit code is the backend's (2 for a usage error, 1 for a folder that does not exist -- the same first line as the script), and a real compression from a hostile folder gives the same result lines and files both ways. `--help` (and `-h`, anywhere on the line) prints every option of a backend with its `--no-` form and its default, exits 0 and makes no log -- in the process and through the entry point; the wizard's own `--help` names the subcommands. Phase 9: a backend run never imports the wizard or Rich (started as a preset starts it, by the full path from a hostile folder; `--version`, the wizard, is the positive control), `python -m tiff_workflow` is the same entry point, the root of the repository holds only `convert_tiff.py` and it only starts the package, the installation folder (settings overlay, `manifests/`, the entry point) is the folder of `convert_tiff.py` for the wizard and the backends, the wizard reads the argv it is given, Ctrl+C at a question of the wizard ends with `Interrupted.` and exit code 1, and the startup panel names the files of the package that are missing

### `test_legacy_args.py` covers
- v3.1 phase 8: `tools/legacy_args.py` translates a command line of v3.0.0 (`-Name value`, `-Name:value`, `-Switch:$false`, names without case, unambiguous prefixes) into v3.1's (`--kebab-case value`, `--x` / `--no-x`; a value that starts with `-` as `--x=value`). Every parameter of the three backends has a clean long name; the 13 golden lines of the wizard and every form the old reader took, for every parameter (exact name, other case, shortest prefix; every value shape, hostile ones included), bind to the same values and given names after translation; the last of a repeated parameter wins in both; what v3.0.0 refused is refused; the tool prints the new line, its own documented example included, and exits 2 on a refused one

### `test_v3_fixes.py` covers
- v3.0.0: four problems of the PowerShell edition found while porting, each confirmed on the v2.9.1 scripts. `-InputDir .` is normalised before the folder exclusion (an `-ExcludeFolders` entry equal to the folder's own name no longer excludes the whole run); copy_exif `-DryRun -CompressZip -OutputDir X` no longer creates `X`; `-StagingDir` or `-OutputDir` naming an existing FILE exits 1 and touches nothing (found in the legacy mode, pinned on mode 2 since v3.1); `--mode 10/19/99` and `--mode -1/-5` are refused (exit 2 since v3.1: a usage error); v3.1: a run without `--mode` (until v3.0.0 the legacy mode, the current folder in place) is refused, exit 2, nothing touched or created. Also the two round-16 rules about how compress resolves `-InputDir` and a relative `-OutputDir`, end to end (both lanes)

### `test_settings_overlay.py` covers
- v2.9.0: the settings overlay `.tiff_workflow_settings.json`. T5 the wizard's reader and the backends' reader (`tiff_workflow.common.read_settings_overlay`) give the same verdict, value and type on ~70 (spec, JSON value) cases (`true` for an int, `1.5`, `"85"` for an intstr, 101, `..`, `a/b`, `null` for `path?`, ...). T6 no safety or per-run name is in any `OVERLAY_SPECS` table (a mutation that lets `safe_mode` in fails T6 and T7), the tables are exactly the planned ones, a name of v3.0.0 in the file (`ZipSubfolderName`; v3.1 takes `zip_subfolder_name`, T7) is an unknown name -- a warning, the script's value stays, the table the wizard reads from the file is the one the script runs with, and each backend applies the overlay once, after `parse_args` and before anything reads a parameter (v3.1: watched during a run of each backend, every read of the options recorded) and logs it right after its first line. T7 real runs from `写真 [FINAL] x` (both lanes): the file's `zip_subfolder_name` is the folder mode 1 really writes, `--zip-subfolder-name` beats it, a `safe_mode` entry is refused and multi-page handling is unchanged, every script applies its own section. T8 corrupt JSON, root array/scalar, empty file, wrong-case name, unknown section, invalid value, a UTF-8 BOM: same results and exit codes as without a file, a warning where one is due. T9 discovery order in the wizard and in a backend (variable, blank = off, next to the scripts, user profile). T10 `_backend_default` and `_tool_output_names` follow the overlay, a wrong type falls back, the `convert_tiff` section applies to the module. T11 the Script settings menu: atomic write, unknown sections/keys kept, a corrupt file or section refused and left byte for byte, `-` removes a key. `tests/conftest.py` sets `TIFFWORKFLOW_SETTINGS` to empty for every test so the owner's real file never reaches one

### `test_round28_backends.py` covers
- Round 28, found and fixed in the PowerShell backends of v2.9.1; the same runs now drive the Python backends (both lanes, `190815_Film_伊豆沼_夏 [FINAL]`, `50%` where it matters). A neutral RGB16 file keeps 3 samples in modes 1/2 (in place)/8/9, and both real neutral scans of `TW_FIXTURES` (Photoshop RGB, VueScan RGB+IR) keep every sample in mode 9; a neutral RGB page beside a gray page is refused (the layout gate), opaque associated alpha stays associated and translucent associated alpha is refused; Japanese IPTC survives a `%` path and a mode 2 in-place write; mode 2 in place with `-StagingDir` still replaces through the gate; an overlay `ExportZipSubfolder` cannot make mode 7 overwrite; the backends' overlay reader refuses the files the wizard refuses (comments, trailing comma, single quotes, bare key, hex, `010`, UTF-16, cp932, text after the end, an empty key, keys that differ only in case) and reads the good ones; `Scan_20190815_143000.tif` is restored under its own name and a real collision copy still points at the base name; mode 8 without `-DeleteSource` on a `.tiff` makes no `_v2`; `generate_thumbnails -Remove` keeps a 1200x800 `*_thumb.tif`; `move_file_replacing` never leaves the destination missing (400 swaps under a poller). Review of the round: `move_file_replacing` replaces a READ-ONLY destination and leaves it read-only when the swap still fails; a read-only original is compressed in place (mode 2) and in mode 8 as in v2.9.0; copy_exif keeps the JPEG's UTF-8 IPTC (`伊豆沼`) and the TIFF's own Latin IPTC (`São Paulo`), with and without `%`, and creates no IPTC when neither file has one; with the metadata restore failing (an `exiftool` in front of PATH that fails only that call), mode 2 in place and mode 8 end in `ERROR (metadata restore failed ...)`, exit 1, the original byte for byte, and mode 9 stays a `WARN` with the original in OLD_TIFFs. The paths a real run cannot reach without sabotaging a tool are in `test_backend_invariants.py`

### `test_round28_py_fixes.py` covers
- Round 28, the wizard side: the padded conversion keeps RGB on both real neutral scans and refuses a collapsed layout; the Delete OLD_TIFFs gate sees a gray collapse and lost XMP/IPTC; Japanese IPTC through the MIE container; the padded swap (hard link + `os.replace`) killed at each step always leaves a photo in place and leaves no copy in OLD_PADDED on a locked original; the stranded-stem rule in the wizard and `move_old_backups.py` (a `_v2` in OLD_TIFFs is kept); overlay case-duplicate / empty keys refused; AutoFind skips a `;` folder; `step_folder` returns an absolute path; the Advanced `-SrgbProfile` is passed; the manifest collision reads the backend's folder names; the unattended refusal reads every `-DeleteSource` spelling and mode 8; Diagnose ignores "padded" in a path, a `"false"` preset never converts, a failed conversion exits 1 naming the file, an unusable `temp_dir` does not crash. Review of the round: the padded swap converts a read-only original (the backup in OLD_PADDED keeps the attribute, the new file does not), and when the swap still fails no link stays in OLD_PADDED and the original is read-only again

### `test_exclude_folders_parity.py` covers
- `tiff_workflow.common.path_excluded` -- one copy for the three backends -- against jxl-photo's exclusion semantics (12-row table)

### `test_v31_backends.py` covers
- v3.1 phase 3, what needs real files: `tw.tiff_page_count` with `-ping` counts every page of the layouts the gates meet (one page, image + preview, scanner image + preview + IR mask, three unmarked pages) in a hostile folder with a `%` name; a file cut short is not counted (fails closed); damaged pixel data with the directory intact still counts 1, as the full identify did. Mode 2 without `-OutputDir` and with `-Overwrite`, both lanes: the red photo of the root is not replaced by the blue one of a subfolder (refused, exit 1), it is compressed in its own place, and the blue one is byte for byte

### `test_wizard_thumbnails.py` covers
- v3.1: workflow 8 of the wizard, Generate Thumbnails (`run_generate_thumbnails`), which had no test. On both screens (plain text and Rich; the answers go in through `builtins.input`, so Rich's own handling of an answer runs): the questions in order and how many, the exact command line of `generate_thumbnails.py` for Enter everywhere (the backend's own defaults, read from its `PARAMS`) and for every answer, what is journalled for Repeat last and the presets (a dry run never is), the `-Remove` flow and its three questions, `-ExcludeFolders` asked only for a recursive run, the backend's exit code as the answer, a missing folder, a `;` in the input or output path, quotes around a pasted path, a relative folder made absolute, sizes and qualities out of range, workers clamped. A format or a page that is not offered, and the long format names, are asked again on both screens (phase 7, T4; v3.0.0's plain screen took them or the default)

### `test_wizard_ui.py` covers
- v3.1 phase 7 (T4): the wizard's one screen -- `_say`, `_error`, `_ask`, `_ask_yes_no`, the only code that knows whether Rich is there. The Rich screen shows exactly the words the plain screen prints for hostile names (`[FINAL]`, `[bold]`, `[/b]`, `\[`, a backslash at the end -- escaped markup misread the last one next to a tag); a part's own style wins over the line's; the screen keeps console.print's highlighting (numbers, paths) and works with a console that has none; the plain prompts (`[y/N]`, `[default]`, a choice not offered asked again) and what the Rich questions receive (the text, the default, the choices)

### `test_ctrl_c.py` covers
- v3.1: a REAL Ctrl+C in the middle of the work, which nothing in the suite did. The program under test gets a hidden console of its own; a helper attaches to that console and raises `CTRL_C_EVENT` there (the suite's own console is never touched). A `magick` in front of PATH converts for real and then does not return, so the interrupt lands with a finished staged file on disk. compress mode 9, with and without `-StagingDir`: exit code 130, the line `Interrupted! Cleaning up staging files...`, the photo in flight byte for byte, no staged or temp file left, and the next run finds nothing stranded and compresses both; mode 8 with `-DeleteSource`: nothing replaced or deleted and the run's own staging folder gone. Audit round 35: mode 9, two Ctrl+C -- the first between "the original moved to OLD_TIFFs" and "its copy renamed into its place", the second inside the clean-up -- and the original is back in its place (the clean-up puts originals back first, with Ctrl+C held). The wizard's `run_subprocess` (both screens): returns -1, says `Interrupted by user.`, and the process it started is gone with ITS children, also when they ignore Ctrl+C. Windows only; hostile folder without `%` (the stand-in magick is a `.cmd`)

### `test_audit_round34.py` covers
- Audit round 34, real files in hostile folders, both lanes: mode 8 with two files held open by another handle (one result each, no `[SOURCE DELETED]` promise, nothing left in the staging folder, the next run compresses the held file); Delete OLD_TIFFs with a timestamped backup and its base (the stamped one checked against the file in place, an older base kept as MISMATCH, a stamped one changed after the check keeps its base, a `.tiff` backup of a `.tif`, a lone stamped one) and `tools/move_old_backups.py` (a base waits for its skipped sibling; run from a copy laid out like `_LOCAL`, and alone: exit 2); `tw.sweep_leftovers`, each of its five conditions failing alone, and a copy-exif folder a killed run left (staged file, temp sibling, `_exiftool_tmp`); associated non-opaque alpha a SKIP in modes 8/9 and copy-exif (a crop of the owner's real scan when `E:\TESTE` is there); the Summary's Advanced rows (both screens); a thumbnail size out of range in the settings file; a `%` in the temp folder

### `test_auditfix_r1_landing.py` covers
- Audit round 35 (3.4.0-dev1), real files in a hostile folder (`190815_Film_伊豆沼_夏 [FINAL] 100%off %d`): a source saved again or deleted right before its swap or delete -- mode 8 `.tif` in place and `.tiff --delete-source` (before the landing and before the delete), mode 9 with and without a staging folder, mode 2 in place (the worker's own swap), copy-exif `--compress-zip` in place: a changed source stays and the copy goes; a vanished source's copy is kept where the ERROR line says, and a second run (its leftover aged past the sweep's limit) leaves it; the landed copy-exif ZIP takes the date the ZIP step read. A landing across volumes: a rename failing with EXDEV / `ERROR_NOT_SAME_DEVICE` takes the copy route, a corrupted copy of the right size is refused by its MD5 (unit and mode 8 runs, `.tif` and `.tiff --delete-source`), a good one lands, a rename refused for another reason copies nothing; the same with a staging folder on a real second volume when `TW_SECOND_VOLUME` names one. The review of the round: a source saved again or deleted WHILE its staged file is copied from the other volume (mode 8 and copy-exif in place) -- the landing asks again right before each rename (`recheck`). `--overwrite` over an earlier output with a damaged source (mode 1) keeps it; copy-exif `--output-dir` killed at the EXIF write leaves no final name and the next run writes it with EXIF. A staged file / temp sibling that vanished before its landing is an ERROR (modes 8, 9). A stranded original at the end is exit 1. A read-only original keeps the attribute and its date (modes 8, 9); `IMG.TIF` keeps its spelling (modes 8, 9). `test_ctrl_c.py` has the two-Ctrl+C run, `test_backend_invariants.py` (`TestRedundantLayers`, `TestSourceCheckedBeforeEverySwap`) the units

### `test_tidy_v330.py` covers
- v3.3 tidy: the padded gate refuses when its dimension or page reader (the module's `_tiff_dimensions` / `_tiff_page_count`) cannot read either file -- the original stays; the Diagnose cache written by v3.2.1 still loads, is written on one line through `_write_json_file`, and a save that fails leaves the old file whole and no temp file

### `test_zip_level.py` covers
- v3.3 `--zip-level` (compress, copy-exif, settings file `zip_level`, the wizard's Advanced) and `PADDED_ZIP_LEVEL`: one setting per backend with its range; every ZIP write and the predictor sample pass `tw.zip_level_args(<the option>)`, never a literal; the wizard passes it only when edited; on real files lower levels are larger and the pixels identical; the settings file sets it; level 7 is byte for byte what magick writes untold

### `test_review_screen.py` covers
- The wizard by task (v3.3): every task -- Compress in each mode 0-9, the three Fuji tasks, Thumbnails create and remove -- answered with just `r` on the review screen gives the command lines and the journal of v3.2.1's flow answered with Enter everywhere (`tests/data/review_default_argv.json`, captured ONCE from v3.2.1's code by `tests/review_golden.py`, never regenerated), on both screens, asking only the up-front questions; each editor (valid, invalid, clamped and said); `d` then `r`; `b` back with the answers kept (mode 2's rows go with mode 2); `q`; `c`; `s` then the preset runs what `r` runs; mode 8's question at `r` only; Both's two command lines and its gate; every asked REGISTRY option is a row or named in `_REVIEW_NOT_ROWS`; a Rich transcript of each task's screen with the hostile folder name

### `test_lint.py` covers
- v3.1 (T11): `ruff check` and `mypy` find nothing in `convert_tiff.py`, the package and `tools/`, with the settings of `pyproject.toml` (ruff: pyflakes, pycodestyle's errors, bugbear; mypy 1.x against Python 3.9, the annotated functions). Skipped in a Python without them (`python -m pip install ruff "mypy<2"`); proved by mutation with them installed: an unused import, a type error at the entry point, the copy_exif loop closure unbound

## Regression Suite (`test_regression_classes.py`)

Audit rounds 1-6 kept re-finding the same five failure classes in modes and files the previous
round had not visited, because every fix was pointwise and nothing pinned it. This suite has one
group per class, and each test was mutation-checked: revert the fix, the test fails.

| Class | What it pins |
|---|---|
| Exit code | An early exit that discards the error count reads as success, and `convert_tiff.py` gates step 2 on the exit code. Covers the three backends, including a missing input directory |
| Data loss | In-place compression must not strip EXIF (the metadata container), whatever the lane; `OLD_TIFFs` backups stay untouched in every mode, and an uncompressed photo beside them is still compressed (modes 2, 3, 8) |
| Two paths | The sequential and the parallel lane must behave identically: every end-to-end test runs in both |
| Fail-closed gates | A gate that authorises deleting or replacing data must treat "cannot read" as failure |
| Staging / collision | A run must not touch another run's in-flight files, and a failed move must not lose both files |
| Round-trip | What a workflow creates, the same workflow must be able to find and undo -- thumbnail generate/remove, and OLD_TIFFs restore surviving a per-file failure |
| Multi-page | SafeMode skips MASK (scanner IR) files without moving them; REDUCEDIMAGE markers survive compression; mode 8 deletes the `.tiff` source only with pixel-identical output; copy_exif copies Make/Model end to end |

Later audit rounds pinned their own fixes the same way; the round-specific classes
(`TestRound15Reporting`, the `TestAuditRound16*` group, ...) sit below the classes above.

The backends run **end to end as subprocesses**, with the real ImageMagick and exiftool, once
per lane (`tests/backends.py`: parallel and sequential -- what the two shells of v2.x were).
Those tests skip automatically when ImageMagick or exiftool is missing, so they are safe to run
anywhere -- but the coverage is only real where the tools exist. They create their own TIFFs in
`tmp_path`; nothing outside the temp folder is written or deleted.

The rules that used to be pinned on the shape of the PowerShell source (script-scope `return`,
a helper missing from a `-Parallel` block, parse errors: `helpers/Find-PsInvariantViolations.ps1`,
deleted) are in `test_backend_invariants.py`, which runs the Python code with the tools replaced
and checks the source with `ast`.

## Real-Photo Battery (`tools/real_photo_battery.py`)

`python tools/real_photo_battery.py --fixtures <folder>` (or set `TW_FIXTURES`) runs the
backends unattended on COPIES of real photos, once per lane (`--lanes parallel,sequential`, the
default), and checks the files on disk --
metadata, pixels, page counts and scanner page layouts, OLD_TIFFs, `%` and near-260-char
paths, embedded and standalone thumbnails, Purge/Restore, and real Fuji Copy EXIF (incl.
`-InputDirFile` with a non-ASCII session). The fixtures are never modified; the scratch folder
is deleted on success and kept on failure. Needs `magick` and `exiftool`; the report lands in
`AI_tools/<YYMMDD>_battery_report.md`.

## Test Philosophy

Three layers, on purpose:

1. **Unit / contract tests** (`test_convert_tiff.py`, `test_manifest.py`, ...) - fast, no
   external tools, verify functions return the expected structure.
2. **Backend invariants** (`test_backend_invariants.py`) - the backends' own code, run with
   ImageMagick and exiftool replaced by fakes: which gate runs before which irreversible step,
   what a failed gate leaves on disk, what is sent to the tools. They fail in a second when a
   gate is removed or reordered.
3. **Regression tests** (`test_regression_classes.py` and the per-round files) - one group per
   recurring failure class. These *do* use real TIFFs, ImageMagick, exiftool and both lanes,
   because the classes they pin (EXIF lost on in-place writes, the two lanes diverging, exit
   codes) are only fully observable on real files. Each one is mutation-checked against the
   fix it protects.

When fixing a bug, ask which of the classes it belongs to and add the case to the matching
group -- a pointwise fix with no test is how the same bug came back six rounds running.
