# tiff-workflow -- agent notes

Rules for anyone (human or AI) changing this repo. Most of them were paid for
by an audit round; the round is named where it helps to know why.

## PENDING work -- read first
At the start of a session, look for `AI_tools/*_PENDING_*.md` (local,
gitignored). If one exists:
- **If you are Claude Opus:** read it and carry out its items in order --
  they are the owner's agreed plan for the next session.
- **If you are any other AI** (DeepSeek, Kimi, GLM, ...): do NOT start those
  items. Tell the user there is pending work reserved for Claude Opus (name
  the file), then continue with what the user asked.

## The files
Everything is Python since v3.0.0; until v2.9.1 the three backends were
PowerShell scripts (`docs/powershell_edition.md`; tag `v2.9.1`). Since v3.1 the
toolkit is the package `tiff_workflow/` and one file at the root that only
starts it.

- `convert_tiff.py` -- the entry point and nothing else (`tiff_workflow.cli.main`):
  `python convert_tiff.py` is the wizard, `python convert_tiff.py
  compress|copy-exif|thumbnails ...` a backend, run in the same process by
  `tiff_workflow/cli.py` (`run_backend`) without importing the wizard or Rich;
  `python -m tiff_workflow` is the same. Its folder is the installation
  (`INSTALL_DIR`; `tw.INSTALL_DIR` in the backends): the settings overlay "next to
  the scripts" and `manifests/` are there. The modules of the package do not
  start on their own (relative imports).
- `tiff_workflow/wizard.py` -- the interactive wizard. Builds the backends' command
  lines and runs them as subprocesses (`_backend_command`: this Python, the
  installation's `convert_tiff.py`, the backend's subcommand), owns the manifest,
  the AutoFind search and the multi-step workflows (it gates step 2 on step 1's
  exit code). Since v3.3 the tasks that run a backend (1-4, 8) ask only the
  up-front questions and then show ONE review screen (`_review_screen`, rows in
  `_REVIEW_ROWS`; an asked REGISTRY option is a row or named in `_REVIEW_NOT_ROWS`):
  answered with just `r` it must give the command lines of v3.2.1 answered with Enter
  everywhere -- `tests/data/review_default_argv.json`, captured once from v3.2.1's code,
  never regenerated. Danger is never a row (mode 8's question is asked at `r`). Presets
  (menu 5, `--run-preset`, `--list-presets`) are named journal snapshots run
  by `_run_journal`, the same runner as Repeat last. A Diagnose journal
  (kind `diagnose`, settings in `diagnose`, no commands) is REPORT ONLY unless its
  settings carry `convert_padded: true` (an explicit workflow-7 answer, default no);
  then `_run_diagnose_journal` calls `_compress_padded_files`, whose proof before the write
  (`_prove_padded`), two witnesses after it and OLD_PADDED backup are what make that safe unattended.
  The verdict (round 55b, `_file_verdict`) comes from the samples of EVERY page, read by `tiffraw.sample_scan`:
  two equal bytes per sample in every channel, left at the first 64 KiB that prove a page real. It never says
  "padded" of what it did not read to the end: a page with the predictor whose differences could be padded is a
  `candidate` (the sums can leave the 8 bits), LZW, PackBits and tiles are `unread`, and ImageMagick settles those
  (`_page_by_magick` -> `_page_is_padded`: the plain name, one decode, colour and extra samples apart) -- after
  `_unproven_page`, for it reads some kinds wrong (asked WITHOUT the decode: Diagnose writes nothing, round 60; the
  conversion asks it again with it). Only `padded` is offered; a file the conversion would refuse is
  `refused`, with the reason (its samples ARE padded: the WRITE is wrong; round 60: also a 16-bit page with a
  tag of 2 ^ depth values, `_DEPTH_SIZED_TAGS` -- TransferFunction, GrayResponseCurve, ColorMap -- which no 8-bit copy
  carries as it is: carried byte for byte libtiff ignores it, through the MIE container exiftool refuses it).
  Damage is an error, never a verdict.
  `unfit` = the header does not fit the samples (round 56: no SamplesPerPixel, another number of strips or depths;
  round 57: an 8-bit page too, in a file with a 16-bit page -- the conversion rewrites it):
  not judged, and NEVER given to ImageMagick, which goes by the same header. A strip table is read only where it has
  as many entries as the page needs, and the tables of all pages together can have the file's bytes (`_Room`). The sizes
  of uncompressed strips are taken as libtiff takes them (`_PageReader.strips`). The verdict and the cache (`"v": 2`,
  saved every 30 s; `refused` and errors never in it) authorise nothing: the conversion proves each file itself.
  **The padded conversion** (round 56) in order: `tw.file_identity`; `_prove_padded` -- EVERY 16-bit page padded, as the
  file is now, the pages counted alike by the scan, `read_structure`, exiftool and ImageMagick, no `_DEPTH_SIZED_TAGS`
  -- before anything is written; the write to a temp sibling NEXT TO THE PHOTO (the owner's decision; a folder the user names gets a
  staged name); the metadata gate; the two witnesses; `tw.source_state` before the link and again before the rename.
  **Two witnesses**: ImageMagick's compare of every page pair, and `tiffraw.compare_samples`, which reads the WRITTEN
  file and the source itself. ImageMagick is the writer, and reads what it wrote wrong the same way twice (rounds 54, 55):
  never take one of the two away, and never let the second say "not read here" without the line naming the page
  (`PaddedResult.one_witness`). Nothing in the conversion reads through an alias (round 54's m6: a refused file stayed
  in the alias folder). `_drop_temp` deletes what does not land; a landing runs with Ctrl+C held (`_ctrl_c_held`).
- `tiff_workflow/compress_tiff_zip.py` -- TIFF -> ZIP/Deflate, modes 0-9 (`--mode` is
  required since v3.1; the legacy mode is gone), backups in `OLD_TIFFs/`, thumbnails,
  `--exclude-folders` / `--include-folders`, `--recompress-zip` (v3.2: a ZIP without a
  predictor -- Capture One's exports -- rewritten and kept only when smaller; the files that do
  not shrink are remembered in `.tiff_workflow_no_gain.json` in the profile, env
  `TIFFWORKFLOW_NO_GAIN`, blank = off; a candidate the rewrite refuses before writing is a SKIP
  with the reason, never an ERROR: it is fine as it is -- except a source whose Deflate does not
  inflate (`tiffraw.check_deflate` raises `tiffraw.TiffDamaged`; round 45, every mode, never in a
  dry run; asked of every source since round 63, whatever page 0 is, and by copy-exif `--compress-zip` before its ZIP): that file
  is not fine, and the line is an ERROR (`source damaged`, exit 1), never
  remembered as no gain; a plain `TiffRawError`, a structure tiffraw does not read, is no
  verdict), `--zip-predictor on|auto` (auto: a
  SAMPLE of page 0, `tw.predictor_probe`, decides with or without the predictor before the one
  write -- never the whole TIFF written twice; only where ImageMagick writes the horizontal
  predictor itself, `tw.predictor_choice_applies`: 8/16-bit gray, RGB, CMYK; the choice is
  recorded as ` - zipcheck 1 predictor N` at the end of the History entry the rewrite writes
  anyway, and counts only while it is the file's LAST entry). ONE per-file worker,
  `process_job`, for every mode; ONE skip decision, `_compressed_skip`, for the plan of modes
  0/9 and the worker. A TIFF whose EXIF, GPS or Interop directory exiftool reads as page 0's is a
  SKIP before anything is written, in every mode and its dry run (rule A, `tw.folded_directory`,
  round 62; after Safe Mode and the `--generate-thumbnail` refusal).
- `tiff_workflow/copy_exif_to_tiff.py` -- EXIF from the Fuji S3/S5 Pro JPEG (or RAF) into
  the TIFF, optionally compressing it (`--compress-zip`). Worker: `process_pair`. **What the copy carries is ONE list,
  `tw.EXIF_COPY_TABLE`** (round 63: place, code, exiftool name, rule); the decision (`tw.exif_copy_plan`, from both files' EXIF read by
  `tiffraw.exif_directories`, before the dry-run return), the arguments (`tw.exif_copy_args`, `exif_copy_deletions`) and the reading after the
  write (`tw.exif_copy_result`) are made from it: never name a tag of that copy anywhere else, and a new row is the owner's decision. Its
  rules: what describes the JPEG's own picture or file never enters the TIFF (resolution, colour, IFD1); an empty value never replaces a
  filled one, whatever the tag, nor does a number that says "unknown"; a date goes with its fraction and zone or not at all (`EXIF_DATES`); by
  value, `-EXIF:All#`; what belongs together comes together (`GPS_POSITIONS`, `GPS_REFERENCES`, `EXIF_STARS`). **Its XMP and IPTC are ONE closed list too**
  (`tw.XMP_COPY`, `block_copy_plan`, `block_copy_args`, `block_copy_diff`; the owner's decision 2: captions, keywords, rating, place, rights): by name, the TIFF's own always stays,
  keywords are joined (`-+TAG` adds only to a list queued in the same command: `-tagsfromfile @ -TAG` first, or the TIFF's go), `COPY_STATEMENTS` and the rating are decided once for EXIF, XMP and IPTC, the names of a place
  (`COPY_PLACE`) come together or not at all; a block that is not sound (`tw.iptc_unsound` too: ExifTool does not see a cut dataset nor letters it takes for Latin) is never written into. **Whatever is wrong with an XMP or IPTC never costs the
  EXIF** (`_next_try`: the source's block stays out, or the TIFF's own is taken out for the write and put back byte for byte); the gate is the same for every try, and a change of anything else is an ERROR at once.
  **exiftool never writes to the photo** (round 63b; ET-01): `-o` to a temp sibling, `tw.exif_copy_diff` (tiffraw, never exiftool or ImageMagick) says that nothing of the TIFF's own changed -- else ERROR, nothing lands --, the
  photo's date, `tw.land_over_photo` (one rename, only while the photo is the file read: `tw.file_identity`). `-overwrite_original` stands in `_restore_metadata_args` alone, on files of ours. The gate cannot see a
  wrong maker note. A new claim of a gate needs a planted change in `test_audit_round63_gate.py` or `_blocks.py`. What does not arrive, a replaced date and a text kept against the JPEG's are WARNs, in every run where they are true. A TIFF or a source
  whose tags cannot be read is an ERROR, nothing written. Rule A is asked
  of the source right after the plan's refusal, before the dry run and Safe Mode: `SKIP (EXIF not
  copied - ...)`, nothing written, nothing copied to `--output-dir` (round 62).
- `tiff_workflow/generate_thumbnails.py` -- sRGB thumbnails, standalone.
- `tiff_workflow/common.py` -- what the three backends share: the command
  line (`P`, `parse_args`), the settings overlay, the log, every call to
  ImageMagick and exiftool, the gates, the moves, the directory listing, the
  thread pool (`run_tasks`).
  compress and copy_exif also take `--input-dir-file` (one folder per line); the
  wizard's `run_subprocess` switches to it when the command line would pass
  `_CMDLINE_SPILL_CHARS`.
- `tiff_workflow/tiffraw.py` -- a TIFF reader of the standard library (audit round 36): the
  main chain of IFDs and the bytes of their tags (`read_structure`, `canonical`; `page_numbers`: a few
  tags of every page, without judging the rest, round 55; `page_tags`: which of them a page has and how many
  values, none read -- a 16-bit TransferFunction has 196,608, more than `page_numbers` reads, round 60; `subifd_tags`:
  which of them the SubIFDs of each page hold -- every offset of a tag 330 and the chain each starts, nothing else
  followed and no value read, round 62; `exif_directories`: the EXIF of a TIFF, a JPEG or a RAF, page 0 with its EXIF, GPS and Interop directories, by
  content, round 63), the Deflate
  check of every strip (`check_deflate`, the first half of `tw.zip_integrity` since round 37), the samples of every
  16-bit page (`sample_scan`, round 55b: what Diagnose asks), every sample of a written file against its source
  (`compare_samples`, round 56: the second witness of the padded conversion), the fit check of every page at
  its own depth (`page_fits`, round 58: `tw.written_wrong` asks it; round 59: with `decode` it decodes every Deflate,
  LZW and PackBits strip and tile -- LZW and PackBits by decoders of its own, libtiff's rules, compared with imagecodecs
  in the tests; LZW in Python is ~10 MiB/s with the interpreter held, so it is asked where the original does not
  outlive the run: compress where the output replaces its source, copy-exif --compress-zip in place, the padded
  conversion, Delete OLD_TIFFs and Restore -- never by Diagnose (round 60: 83 s against 8 s for 5 LZW photos); its
  `stop` (the wizard's `_stopping`, the backends' `tw.tasks_stopping`, which `run_tasks` sets when it is left and clears once its pool has shut down, round 61) is asked
  between strips and between 1 MiB blocks of one, and raises `TiffStopped`, never "it fits"; LZW read as libtiff 4.7 reads it -- past the 4,096th entry of a table with no Clear too, to its 5,119 places -- up to a code nobody can read; the limits it
  does not see are listed in known_issues.md), and `append_tags`, which adds tags to a file THIS run
  wrote (a new IFD at the end, flushed, then one pointer swapped, then the file READ BACK --
  anything but "what it said plus the new tags" puts the pointer back and refuses; never an
  original; an offset tag, also one typed LONG, is in `POINTER_TAGS` and never appended). No import
  of the common module (common imports it); tifffile checks it in the tests only.
- `tiff_workflow/__init__.py` -- the release (`TOOLKIT_VERSION`), its only copy.
- `pyproject.toml` -- the settings of the development tools (`ruff`, `mypy`), nothing else.

## Hard constraints of the backends
- **The command line is a contract.** Presets, journals and users' `.bat` files
  hold the arguments. Never rename or remove a parameter of a `PARAMS` table or
  change what a value means. Since v3.1 (phase 8) `parse_args` is argparse:
  `--kebab-case value`, every yes/no `--x` / `--no-x`, no abbreviation, exact
  case; a parameter has ONE name, `snake_case`, in the table, the code
  (`opt["thumb_size"]`) and the settings file, and `--thumb-size` on the line
  (`tw.cli_name`). Build an argument with `tw.cli_value` / `tw.cli_switch`
  (a value that starts with `-` goes as `--name=value`), never by hand. What
  the line alone refuses exits `tw.EXIT_USAGE` (2), before a log exists; 1 is
  every other failure. The command line of v3.0.0 (`-Name value`) is refused;
  its reader lives on in `tools/legacy_args.py` (the translation,
  `docs/command_line.md`). `tests/test_wizard_registry.py` replays the golden
  PowerShell command lines through that translation;
  `tests/test_journal_lines.py` the journal forms (`[subcommand, *args]`, read
  back with the backend's own table and reader).
- **One copy of everything.** A helper two backends need goes in
  `tiff_workflow/common.py`, never into both. Since v3.1 the wizard imports
  that module too (never a backend: it reads a backend's `PARAMS` with `ast`),
  and reads the overlay with its functions; its own copies went in v3.1 phase 5.
  The wizard's own
  TIFF helpers that remain (`_tiff_sample_layout`, `_magick_spec`, ...) serve the padded
  conversion and the purge gate and are a separate pipeline; the padded conversion's metadata
  copy and gate are the common module's (`finish_written_tiff`, `tiff_metadata_diff`; round 39),
  and so is the purge gate's metadata half (`_metadata_gate` -> `tiff_metadata_diff`; round 40).
- **A worker never logs, counts or lands a STAGED file.** `process_job` and
  `process_pair` run on pool threads: they run the tools, apply the gates to
  the file they wrote and RETURN a result. The caller's thread logs it, counts
  it and does the moves (`run_tasks` yields each result there). The worker writes
  onto a photo only its own verified swap: a same-folder rename of the temp sibling it
  wrote, in place, over an earlier output it SAW (`--overwrite`), or onto an empty place
  (a copy mode without `--staging-dir`; the plan's P-3, audit round 50).
- **Nothing is written under a final name** (audit round 50, E-1/E-4): every write of
  compress goes to a temp sibling with the run's id or to a staged file, chosen in ONE
  place, `_write_route` (in place / over an earlier output / onto an empty place / staged),
  and lands by a rename. No run writes, or removes, a file under a final name it did not
  land; `own` holds only this run's files. An output folder (`ZIP\`, `OLD_TIFFs\`) is made when a
  file is about to be written or land in it, never by the plan (A-5; a `--staging-dir` is made by
  the plan, when the first file that goes through it is planned, never in a dry run), and one that
  cannot be made is that file's `ERROR (tw.CANNOT_CREATE_FOLDER)`, never
  a FATAL (A-3; `tw.make_output_folder`).
- **The exit code is `main()`'s return value.** `sys.exit` appears once per
  backend, at the entry point; a run function never falls off its end or
  returns nothing (`tests/test_backend_invariants.py`). The wizard
  relies on "any error -> a non-zero exit" (1; 2 for a line that cannot run).
- **Paths are compared with `same_path` / `.lower()`, never `==`.** Windows
  names files without case, and the PowerShell scripts compared that way. That is TEXT: where
  "another file" lets something be written or replaced, ask the system too, `tw.same_file`
  ("same" / "different" / "unknown" -- the volume and file index, through junctions, `subst`,
  UNC names, 8.3 names; "unknown" refuses). The backends and the wizard ask the same function
  (audit round 51: mode 2 into the input folder by another path replaced the photo; copy-exif's
  `--output-dir` the same, its checker's B1) -- for an output that may be its source,
  `tw.output_is_source`, whose two refusals both backends print; for one that may be ANOTHER source
  of the run, `tw.another_source` (B3). A compare that authorises a delete asks it as well: a file
  compared with itself passes every gate (B4: Delete OLD_TIFFs through a junction; `_same_as_copy`).
- **The backends use the standard library only**, and run on Python 3.9.
- **The irreversible step comes last** (jxl-photo's rule; rounds 25-26). An original
  leaves its place only after its replacement is written, checked and sitting next to it
  on the same volume, and the swap is a rename: modes 0/9 land through
  `complete_keep_original` (never move originals while planning again), every staging loop
  through `move_file_into_place` (never a copy from another drive onto a file).
  **"Still the same file" is size, write time and file id** (`tw.file_identity`, `tw.source_state(..., ident)`, `Job`/`JobResult`/`PairResult.src_ident`;
  round 63): an `exiftool -P` edit keeps the first two to the nanosecond. An id missing on either side decides nothing. An edit in place with
  its date put back is not seen: documented, no change time (it moves for backups and hard links too).
  A landing replaces only what it may (audit round 42, owner's answer Q1): the file's own
  source, and with `--overwrite` what the run SAW at the destination (`dst_seen`) -- that FILE,
  its size and write time (`dst_seen_as`, `tw.file_identity`), compared right before the
  replacing rename (`tw.is_as_seen`; else `ERROR (tw.DESTINATION_CHANGED)`; round 50, round
  42's m1); anywhere else a file lands with `tw.move_file_to_empty`, the rename that never
  replaces (`FileExistsError` -> `ERROR (the destination appeared during the run - not
  replaced)`). A name the PLAN saw free (modes 0/9, mode 2's numbering, a collision rename:
  `Job.planned_free`) and taken at the worker's look is that ERROR too, never `SKIP (exists)`
  (round 42's m6). Across volumes a non-replacing landing asks `tw.presence` before it copies
  (round 42's m2). The wizard's Restore follows the same rule (`_safe_move(..., replace=,
  recheck=)`, round 50: round 44's m4 and open item e).
  `move_file_into_place` / `land_staged_file` take `replace` as a keyword with no default, and
  every call names it (an AST rule). copy-exif's `--output-dir` follows the same rule since
  round 43 (`land_copy`, `PairResult.dst_seen`); a destination `tw.presence` cannot read is
  `ERROR (tw.UNREADABLE_DESTINATION)` in both backends, also with `--overwrite`.
  The rename that replaces is `move_file_replacing` (`os.replace`, MoveFileEx REPLACE_EXISTING),
  the backends' only one. `os.replace` appears in three more places, each a rename of a file the
  same code wrote or proved, onto a name it chose and saw (round 60, the whole-series review's m6):
  the padded landing (`_land_padded_conversion`: the converted file brought from the temp folder
  the user named to its temp sibling; that sibling over the photo, after `_photo_changed`; the photo
  to its `OLD_PADDED\` name, seen free, where no hard link can be made). `tools/move_old_backups.py` lands
  its `.copying` file with `tw.move_file_to_empty` (round 63: a destination it may not look at is no empty one). Add no other;
  `shutil.move` appears nowhere (round 28: a delete followed by a rename left a photo's place empty).
  The rename refuses a READ-ONLY destination: the attribute is cleared for the swap and
  restored when the swap fails; a hard link shares the attribute with the original
  (`_land_padded_conversion` in the wizard). A read-only original gets it back after the swap,
  after its date (owner's decision 6), and keeps the spelling of its name (`IMG.TIF`, decision 7).
  When the attribute cannot be read (`tw.is_read_only` is None) the swap goes on and the line says
  `[read-only not checked]` (owner's decision, audit round 38).
  **A read that failed is not a "no"** (audit round 38): `os.path.exists`/`isfile` say False on
  any error, pathlib's `exists`/`is_file` raise it up to Python 3.13 and say False from 3.14.
  Where "nothing there" lets a file be written over, moved or deleted, or a copy be dropped,
  ask `tw.presence` ("file", "other", "absent", "unknown") and treat "unknown" as there.
  Right before EVERY swap over a source and every delete of one, `tw.source_state` compares the
  source with what the worker read (size + mtime_ns, `JobResult`/`PairResult`): "changed" =
  the copy goes and the source stays; "gone" or "unknown" = the copy is KEPT where it is (never
  under the photo's name), the ERROR names its path, and the clean-up keeps it
  (`run.kept_copies`; owner's decision 42; audit round 35). The one comparison of that kind.
  A staging loop hands it to the landing (`land_staged_file(..., recheck=)`), which asks right
  before EACH rename onto the destination -- also after the copy from another volume, which
  takes seconds: never compare only before calling the landing.
  A landing tries the rename first: the volume is never decided by the drive letter; only
  EXDEV / `ERROR_NOT_SAME_DEVICE` takes the copy route, and that copy is compared by MD5 with
  the staged file whenever the destination exists or a delete follows (`verify`, owner's
  decision 9).
  Every run reports originals left in `OLD_TIFFs/` with nothing in their place
  (`find_stranded_originals`); never delete or move an `OLD_TIFFs` backup whose place is
  empty (`tools/move_old_backups.py`, the wizard's Delete OLD_TIFFs). A timestamped (or
  `_vN`) backup is read by ONE rule (`tw.STAMPED_BACKUP_RE`, `backup_counterparts`), and a base
  backup goes only once no renamed sibling of it is left in its folder (round 34).
  What a KILLED run left (staged file, temp sibling -- also a temp sibling of a temp sibling
  with one id twice, which versions before 3.4.0-dev8 wrote -- the `_exiftool_tmp` of either,
  `tw_*` temp files) is removed by `tw.sweep_leftovers` only when all six hold: a leftover shape
  of a file THIS run writes in that folder; another run's id; a regular file, not a link; older
  than `LEFTOVER_MIN_AGE_S` by write AND creation time (a safety constant, never a setting); its
  source a file right now; its id and hex not digits only (a date-prefixed PHOTO has the staged
  shape; `_name_hex` never writes such a name -- review of v3.3.0). `<photo>_exiftool_tmp`
  directly next to a photo has NO id: any exiftool writes that name, and another program's
  killed copy-back leaves it the photo's only whole copy (audit round 49, B-4). It is NEVER
  deleted: on the same conditions (its id counts as another run's) it is renamed aside,
  `<photo>_exiftool_tmp.<run id>.leftover` (`tw.move_file_to_empty`), reported, and named in
  the photo's ERROR line; nothing deletes a `.leftover` (`tw.SET_ASIDE_RE`, a NOTE in every
  later run). A shared `--staging-dir` is only reported, never swept (round 34), and so is a
  `_cs8_<id>` an earlier mode 8 run left in the photo tree (E-3, owner's answer Q14). No sweep
  line claims who left a file (B-8). The stop clean-up removes the `_exiftool_tmp` of each
  temp file it removes (`tw.remove_temp_file`, E-5), with Ctrl+C held until it is done, and
  never deletes what is at a destination: modes 0/9 put an original back only where nothing is
  (`_restore_moved_originals`; its track's temp sibling tells whether step 4 ran; round 49).
  A file that did not land is never also counted OK: `Run.uncount` takes its line back.
  Only an OK/WARN result lands (`_run_group`'s `unlanded_srcs`): a SKIP that drops its output
  after writing it (`--recompress-zip`'s size gate) must not have a leftover landed.
  A file that takes its original's place keeps the original's modification time
  (`_keep_source_times`, set after the last write onto it; owner's decision 15/11/2026):
  jxl-photo's smart sync re-encodes every master whose TIFF looks newer. (The wizard's padded conversion does not.)
- **Gates that authorise destroying data fail CLOSED**: a timeout, a non-zero
  exit or unparseable output is a failure, never a pass (`zip_integrity`,
  `tiff_page_count`, `pixel_identical`, `tiff_sample_layout`,
  `backup_tiff_metadata`; in the wizard `_compare_tiff_metadata`,
  `_prove_padded`, `_convert_padded`). Ask what a gate can actually OBSERVE: a decode
  check cannot see a missing page (round 12), nor a Deflate strip damaged in its middle (round 37:
  `zip_integrity` inflates every strip with tiffraw first). The sample layout includes
  SampleFormat (`class/spp/bits/format/alpha`, round 37: magick writes int16 as uint16, uint32 as
  float); with `--generate-thumbnail` page 1 is checked with tiffraw (`thumbnail_page_problem`).
  **Two page rules, one implementation each** (audit round 45): "may be rewritten with every
  page kept" is Safe Mode's `tw.tiff_has_only_subfile_pages` (a marker OR smaller: MULTI
  otherwise); "is a thumbnail that may be dropped" is `tw.thumbnail_page_refusal` (tiffraw, no
  magick): marked REDUCEDIMAGE and smaller than page 0 on both sides (`tw.marked_thumbnail`,
  also the wizard's `_image_page_indices`), or unmarked, not a MASK,
  smaller and at most `tw.THUMBNAIL_UNMARKED_MAX_SIDE` (a safety constant, never a setting) on
  its long side -- and holding no tag outside `tw.THUMBNAIL_PAGE_OWN` (the one list, also the
  purge's for a thumbnail page it removed or regenerated). `--generate-thumbnail` drops a page
  only when the second rule says so (`thumbnail_safe_source`); anything else is an ERROR.
  Delete OLD_TIFFs keeps a pair whose Deflate BACKUP is damaged (`BACKUP_DAMAGED`).
  copy-exif's ZIP passes the metadata gate too since round 55 (`_zip_staged`); a TIFF tiffraw cannot
  parse gets no ZIP, `OK+SKIP-ZIP (the tags cannot be read: ...)`, as compress refuses it (round 60; rounds 55-59
  compressed it with `[tags not checked]`, and a private tag was lost).
  `pixel_identical` (and the wizard's `_pages_identical`) cannot see the colour under alpha 0 nor
  a float sample moved by one ulp (audit round 46, D-5, documented): a file with a float page is
  therefore never rewritten (`tw.layout_has_float`: SKIP in every mode, `OK+SKIP-ZIP` in
  copy-exif, `FLOAT_SAMPLES` in Delete OLD_TIFFs), and no writer changes the colour under alpha 0
  -- but the padded conversion's 16 -> 8 bits, which has gates of its own (round 54):
  `_compare_samples` compares the colour with the alpha OFF and the alpha alone, on EVERY page, and
  reads both sizes; `_unproven_page` is the closed list of what it can judge (unsigned, 8-bit, or
  16-bit gray/RGB/CMYK; no signed, premultiplied, Lab, YCbCr), measured channel by channel -- a kind
  is added to it only with that measurement. A page is compared twice when its samples are not its
  colours (`_has_extra_samples`: gray 1, RGB 3, CMYK 4), never by a fixed count: gray + alpha + IR
  has 3 too.
  **What ImageMagick writes wrong is ONE question, `tw.written_wrong`** (audit round 55), asked by every
  writer (compress, copy-exif `--compress-zip`, thumbnails with `picture=True`, `_unproven_page`) and,
  of the BACKUP, by Delete OLD_TIFFs and Restore (`_wrong_copy_refusal`: `WRONG_COPY`, both kept unless the
  bytes are equal); never a second copy of the rule. magick reads source and copy alike, so no compare through
  it sees these: PLANAR gray (tag 284 = 2) with any extra sample (each channel is read over the one before:
  the alpha becomes the picture, the photo is lost); MinIsWhite unless it has one sample, of 1, 8 or 16 bits,
  not planar (a negative); CIELab (an a or b of -1 becomes 0; its thumbnail is fine); whole numbers of more than 23
  bits (`_EXACT_BITS`: it keeps a sample as a 32-bit float; thumbnail fine); at any depth, a page whose header
  does not fit its samples (`tiffraw.page_fits`, round 58: it reads what the header says; thumbnail fine; round 59:
  `written_wrong(decode=)`, the compressed strips decoded where the original goes -- compress passes `_decodes(...)`:
  mode 8 or `_replaces_source`, the ONE rule of an output that replaces its source, which replaces_source asks too
  (mode 2 on its own input folder, mode 5 inside ZIP\; the fix pass of round 59)). And where modes 0-7
  and 9 write without a pixel compare, the ones a compare does see: palette that is planar or has an extra
  that is not one alpha, one alpha at an odd depth (`_ALPHA_DEPTHS_WRONG`), YCbCr not of 8 or 16 bits (it
  wraps around outside the RGB range): search for such kinds through mode 1 too, never mode 8 alone, at
  every depth from 1 to 32. compress: `SKIP (not rewritten - <reason>)`; copy-exif: `OK+SKIP-ZIP`, the
  EXIF in. It reads the file with `tiffraw.page_numbers`, which judges the tags asked for and no other:
  `read_structure` refuses a file for ANY tag it does not know (a tag twice, a type of Exif 3), and
  copy-exif compresses such files right. A read that FAILS raises, and every caller refuses. A witness that is not ImageMagick (tifffile,
  `tests/tiffgen.py`, which writes the fixture too) is the only test of such a list: run every layout it
  accepts through one, and one kind is added only with that measurement.
  **Rule A: a directory exiftool reads as page 0's is ONE question, `tw.folded_directory`** (audit round 62,
  B-1), asked by both writers BEFORE they write (compress in every mode, copy-exif of its source): an EXIF,
  GPS or Interop directory (`tw.FOLDED_DIRECTORY_TAGS`) on a page after 0 or in a SubIFD, a SubIFD inside a
  SubIFD, a SubIFD that cannot be read (fail closed). exiftool names those directories as page 0's
  (`ExifIFD`, `GPS`, `InteropIFD`) and the last one read wins when it copies or writes them: compress's
  metadata copy put page 1's date into page 0 with only `WARN [private tags lost: 34665]`, copy-exif wrote
  the camera's EXIF into page 1's directory too, `OK`. A SKIP, never an ERROR (as float and `written_wrong`).
  A main chain tiffraw cannot read gives "" (no verdict: `written_wrong` and copy-exif's ZIP step refuse it).
  Never a second copy of the rule.
  **The metadata gate** (audit round 36, owner's decision 45): every rewrite, in every mode, is
  compared with its source by `tw.tiff_metadata_diff` -- tiffraw for every tag of every page,
  ONE exiftool reading (`tw.METADATA_READING` through `tw.metadata_readings`, ONE exiftool
  process per file -- see the tool traps; with
  `-u`: the tags exiftool does not know too, round 48, owner's answer Q3; `-U` measured, not used)
  of every group but ONE named list, `tw._DIFF_NOT_COMPARED` (the page tags `IFDn`/`SubIFD*`,
  which tiffraw compares; the ICC profiles; `File`, `System`, `Composite`, `ExifTool`; owner's
  answer Q4: a list of the groups to compare is how the gate went blind to `IPTC2` and PrintIM,
  round 48) -- before the pixel gates; a difference is an ERROR and the source stays. A group
  added to that list is the owner's decision; `MAKER_NOTE_OFFSET_TAGS` stays a list of names (an
  unknown maker-note tag is compared by value). What a rewrite may change is ONE list,
  `REWRITE_MAY_CHANGE` (plus `THUMBNAIL_PAGE_MAY_CHANGE` on a page the source marks as a
  thumbnail), and what a writer replaces with nothing lost is ONE function, `_follows_the_tiff`, each by the
  one value it accepts (round 55: the Photoshop block's resolution set to the TIFF's own in a `%` path, an
  empty XMP `Flash`): a tag added to either is the owner's decision, and one taken off too (round 47:
  X/YPosition off, PageNumber kept -- a rewrite that changes the page count changes it). The
  purge does not count an IPTC dataset its copy holds twice, the same value as the backup's
  in another IPTC block (`_iptc_from_photoshop_block`; rounds 47, 48). The wizard's padded conversion uses the
  same copy and gate since round 39, with `may_change=PADDED_MAY_CHANGE` (BitsPerSample and the
  four sample-value tags, which `padded_sample_values` writes for 8 bits; owner's decision 3 of
  07/12/2026) -- a tag on a may-change list must still be there. The wizard's Delete OLD_TIFFs
  gate (`_compare_tiff_metadata`, also Restore's twin) uses the same function since round 40
  (`_metadata_gate`): no list but `PADDED_MAY_CHANGE`, and that one only for a pair whose depth
  went 16 -> 8 (`_is_padded_copy`) -- and such a pair passes only with the proof that every 16-bit
  page of the BACKUP is padded, from its own samples (`_padded_copy_problems`, verdict `REAL_16BIT`;
  round 54); `thumb_page=True` only for a thumbnail next
  to page 0, and only when no page pair kept every pixel (equal pixels: every page is judged with
  its own tags, and that verdict is final); a removed thumbnail page only when it held nothing of
  its own. What the copy ADDS (ICC, SubfileType, and any value of a compared group, the same
  reading -- `tw.diff_compared`; round 48) is checked too (`_copy_additions`), all but an IPTC
  record version it gained in the IPTC of any block (`tw.is_iptc_record_version` reads
  `tw.IPTC_RECORD_VERSION_TAGS`, the one list; rounds 41, 48) and an EXIF tag the writers invent, with
  the value they give it (`tw.invented_value`, round 53: any other value is an edit; versions before
  3.4.0-dev2 added them, and every purge before round 48 released such a pair).
  Strict (owner's decision 4 of 07/12/2026): a copy an earlier version wrote that lost a tag
  keeps its backup, and the purge says "keep the backup (docs/known_issues.md)"; a copy that only
  differs gets its own message (`_DIFFERS`). The gate does not tell folded directories apart (round 62):
  its exiftool reading keeps one value per tag, so page 1's date written into page 0 reads as "the same"
  -- the writers refuse such a file before (rule A), and do not change the gate: a copy an older version
  wrote of one ALWAYS lost a pointer (`carry_missing_tags` never carries one), which tiffraw sees (`page 1:
  tag 34665 lost`, 34853, 330), so the purge keeps the backup and Restore puts the original back. A
  non-`Lost` sentence for it would make Restore keep the copy with the wrong date. A writer that one day
  carries pointers must answer this first. A list that only got shorter (one of two keywords)
  is a loss (`tw._items_lost`; round 44). A loss is a `tw.Lost` sentence, made so where the
  sentence is made (`tiff_metadata_diff`, `_removed_thumbnail_losses`), and the verdict carries
  its list (`_Mismatch`): never read "lost" back from a text. Restore with Overwrite replaces the
  file in a backup's place only on that verdict (round 44, owner's answer Q2): verified, or EVERY
  difference a loss (`_only_losses`; the gate asks what the copy adds also when it lost
  something); a loss with an edit, and anything else, is KEPT -- never a second copy of the
  verdict logic.
  Since v3.1 the tool helpers (`exiftool`, `magick_run`, `ifd0_compression`,
  `tiff_sample_layout`, `backup_tiff_metadata`) RAISE `tw.ToolError` instead of
  returning `(ok, value)`; the yes/no gates still answer False. Catch
  `tw.ToolError` exactly where the exit code used to be tested and refuse there --
  never with a broader `except` that could turn a tool failure into a pass.
  `exiftool(..., check=False)` is only for a batch read whose output counts even
  when one file of it could not be read.
- **Every tool call goes through the common module**: `run_captured` is the
  only place that starts a process, `exiftool()` the only way to exiftool
  (`exiftool_commands`, several commands in one exiftool, goes through the same
  `_exiftool_process`),
  `magick_probe` (timeout, killed when it passes) for identify/compare/decode
  checks, `magick_run` (no timeout) for conversions only.

## Settings are never hardcoded
- The user-editable settings are the defaults in the `PARAMS` table at the top
  of each backend (and the constants at the top of `tiff_workflow/wizard.py`). Code
  READS them -- never repeat a default as a literal. A literal equal to the
  default passes every test and silently discards the user's edit.
- When the wizard passes a setting to a backend, pass it explicitly,
  even when it equals the default: omitting it "because it is the default"
  lets a backend whose own setting was edited run with a different value
  than the wizard planned with.
- The wizard reads a backend default with `_backend_default(script, param)`,
  from the script's `PARAMS` table parsed with `ast` (`_backend_tables`: the
  table is written with literals only, and a backend is never imported by the
  wizard); its `_BACKEND_PARAM_FALLBACKS` is used only when the script cannot
  be read, and `tests/test_settings_literals.py` pins it to the scripts.
- **The settings overlay** `.tiff_workflow_settings.json` (env
  `TIFFWORKFLOW_SETTINGS`, blank = off; else next to `convert_tiff.py`; else the
  user profile) changes those settings without editing a file. It is read by
  the wizard (`_OVERLAY_SETTINGS`) and by every backend
  (`apply_settings_overlay`). Only the names in a script's `OVERLAY_SPECS`
  table are taken: **never add a safety or per-run parameter to one**
  (tests/test_settings_overlay.py T6 pins the forbidden list). A `--param` on
  the command line wins; a bad file or value changes nothing and warns. Tests
  and the battery switch it off -- and compress's no-gain memory too
  (`TIFFWORKFLOW_NO_GAIN` set but empty), so no test reads or writes the owner's files.
- **Every backend parameter is in `REGISTRY` or in `NOT_OFFERED`** (with the
  reason) in the wizard; the argv comes from `_emit_all`, in REGISTRY
  order. `tests/test_wizard_registry.py` fails on a new parameter nobody
  decided about, and its golden file `tests/data/wizard_registry_golden.json`
  is never regenerated: it holds the PowerShell edition's command lines, and
  since v3.1 the wizard's arguments must be their translation by
  `tools/legacy_args.py`, option by option.

## Tool traps (verified, all silent)
- **exiftool `-tagsfromfile SRCFILE` expands printf codes** in SRCFILE: `%o`
  in `50%off.tif` is eaten, it warns and STILL exits 0. Doubling does not
  escape it; use a `%`-free container name (`backup_tiff_metadata`). One `-q`
  only (`-q -q` hides the warning); fail on `Error opening file` regardless of
  the exit code -- but NOT on `No writable tags set`.
- **`magick identify -format "%[compression]"` prints once per page**
  (`zipzip`); read `exiftool -IFD0:Compression` instead (`ifd0_compression`).
  `%[tiff:subfiletype]` is empty both when absent and when 0 -- use
  `exiftool -a -G1 -s -s -n -SubfileType` when the difference matters.
- **magick picks the output channel layout from the PIXELS** (round 28): an RGB file whose
  every pixel is R=G=B comes out as 1-channel gray (RGB+IR as 2 samples), with the RGB ICC
  still in it, and every pixel compare says identical. Every rewrite passes
  `magick_keep_type_args` (`-type TrueColor`/`TrueColorAlpha`) and is checked by
  `tiff_sample_layout_kept`; `-define colorspace:auto-grayscale=false` does NOT help.
- **The metadata copy after magick is narrow and by value** (audit round 36,
  `finish_written_tiff`): `-tagsfromfile SRC -all:all#` (never `-all:all`: the printed value
  rounded MaxApertureValue 2.83 -> 2.8), with `--IFDn:all` for every page (exiftool trims a value
  it rewrites -- a Model padded with spaces; those tags go byte for byte through
  `carry_missing_tags`, after the command -- but Make and Model go BEFORE it,
  `carry_maker_note_condition`: exiftool writes a maker note it identifies by the Make (Canon's)
  only into a file that already says that Make, and dropped it silently, round 39) and `--XMP:all`/`--ICC_Profile:all`/`--IPTC:all`/`--Photoshop:all` for
  each block magick carried exactly (`carried_groups`; rewritten, the XMP lost
  `crs:HealVersion`). The History entry is `+=` when the XMP is left out (`=` would replace the
  source's entries with this one) and `=` when it is copied (jxl-photo #531). It counts as written only when it is read back from the
  written file's packet (`history_recorded`, round 63: exiftool drops it with exit 0 where a property stands twice). The tags the
  writers invent, `WRITER_INVENTED_TAGS` (sRGB primaries and white point on every page, ExifIFD
  ColorSpace/ComponentsConfiguration/ExifVersion, YCbCrPositioning), and the version tag it adds to
  a GPS or Interoperability directory (`DIRECTORY_VERSION_TAGS`, round 53), are deleted in the same
  command where the SOURCE lacks them (`tiff_facts().present`). magick ROUNDS a page's
  XPosition/YPosition to whole pixels (round 47): where the source has them, magick's are deleted
  in the same command (`position_deletions`) and `carry_missing_tags` puts the source's bytes back.
  Protected tags are copied only when named (`-ExifIFD:Padding`).
- **IPTC inside the Photoshop block** (34377, resource 0x0404; exiftool's group `IPTC2`; Sony's
  Edit / Exposure X exports; round 47): magick carries the block byte for byte AND writes a 33723
  of its own from it; copied by exiftool, the IPTC came out twice, the block edited.
  `carried_groups` counts that IPTC as carried when the block came through and magick's 33723
  holds exactly its datasets, and `photoshop_iptc_copy_deletion` deletes that 33723 by its tag,
  `-IFD0:IPTC-NAA=` -- never `-IPTC:all=`, which deletes the IPTC inside the block as well.
  exiftool (13.59) writes `IPTC:ApplicationRecordVersion` back when it writes record 2, even when
  the same command deletes it (only a second command removes it): the purge tolerates the record
  versions instead (`tw.IPTC_RECORD_VERSION_TAGS`).
- **`-tagsfromfile ... -all:all` does not copy `IPTC:CodedCharacterSet`** (round 28): into a
  file (or the MIE container) without it, UTF-8 IPTC text is written as Latin, Japanese as
  `?`. Add `-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet` after `-all:all`. `-IPTC:All` has
  the same hole (copy_exif's JPEG -> TIFF copy); there the destination can hold IPTC of its
  own, so its IPTC is copied onto itself first (`-tagsfromfile @ -IPTC:All`) and exiftool
  rewrites the whole block in the new charset -- without that a Latin caption is left
  mislabelled as UTF-8. Only a TIFF with an IPTC tag (33723) of its own gets that self-copy
  (`_tiff_has_iptc_tag`; round 48): from IPTC that lives only in a Photoshop block it made a NEW
  tag without the charset (`???`) nor the times, and `--compress-zip` then wrote it over the block.
  And only when the JPEG brings IPTC (`_brings_iptc`, asked after it with `and`, so a TIFF without
  a 33723 costs no exiftool call; round 62): with a camera's JPEG there is no charset to change, and
  the rewrite cut long values (the next trap), wrote into a MeSa 0x0404 record, traded datasets
  between two 0x0404 records and overwrote a Photoshop block whose IPTC differs from the tag's. With
  a JPEG that brings IPTC those remain, documented (owner's answer Q2).
- **exiftool cuts an IPTC value over the IIM limit when it rewrites it** (round 62, 13.59): a keyword
  to 64 bytes, a city to 32 -- inside a UTF-8 character too, which leaves broken text -- with only a
  `Warning: [Minor] ... (truncated)` and exit 0. `-m` keeps it whole, but it is global: it also lets
  exiftool write files with the minor errors it refuses today. Never rewrite IPTC a writer did not
  have to (`_brings_iptc`); the limits are `exiftool -listx -IPTC:All` (`count=`).
- **exiftool `-u` reads the second file of a process short** (round 49, round 48's checker m1):
  13.59, given two files in one process -- one command, or two joined by `-execute` -- answered a
  Google Pixel maker note with 29 keys fewer for the second; a file "lost" 19 tags against a
  byte-identical copy of itself. `tw.metadata_readings` starts one exiftool per file; never read
  the two sides of a comparison in one process.
- **exiftool `-m` makes a missing tag an empty text in `-if` and `-p`** (round 48): `defined
  $Tag` is then true for EVERY file -- test the value (`$IFD0:IPTC-NAA and ...`). A tag exiftool
  does not know (`-u`) is not there in `-if` at all; in `-p` it is
  (`${FileName;undef $_ unless ...}` drops the line). Test a `docs/known_issues.md` filter typed
  at the `cmd` prompt (one `%`; a `.bat` needs `%%`).
- **exiftool gives an IPTC time without a zone the COMPUTER's zone** when it writes it (round
  32; `WriteIPTC.pl`, no option): any copy that rewrites IPTC turned Capture One's `15:02:12`
  into `+09:00` in Japan, `-03:00` in Brazil. ImageMagick carries the IPTC block byte for byte:
  every metadata copy onto a file magick wrote leaves the five IPTC time tags out when that file
  holds them as the source (`tw.iptc_times_kept_args`, `finish_written_tiff(...,
  src_iptc_times=)`, also for the wizard's padded conversion), and copy-exif's self-copy leaves them
  out. Do not "fix" a time by writing it again: `#` does not help, `-api TimeZone` neither.
- **An exiftool struct value takes no `, { } [ ] |`** (v3.2): `-XMP-xmpMM:History={...,
  Parameters=ZIP (Deflate), recompressed}` stored `ZIP (Deflate)` and exited 0 with no warning
  the History check sees. Keep every value `_history_assignment` writes free of them
  (`test_the_history_entry_has_no_struct_character`).
- **exiftool reads its command line in the ANSI code page -- an argfile PATH
  too** (round 27). Every call sends the argfile's CONTENT on stdin,
  `exiftool -@ -` (`tw.exiftool`, `_run_exiftool` in the wizard), with
  `-charset filename=utf8`. A test that reads tags must not put a Japanese path
  on exiftool's command line either (`exif_stdin` in
  `tests/test_exiftool_stdin.py`), and a fixture built by exiftool or magick is
  made under a plain name and renamed.
- **magick expands `%` in every output name and in an input with a `[n]`
  suffix** (`magick_path_spec`: `%%`); a plain input must stay unescaped.
- **magick globs `[ ]` in a spec that carries a `[n]` selector**, and a glob
  match wins over the literal file (`foo[1].tif[0]` reads `foo1.tif` when both
  exist; no escape works on Windows, and neither does the `\\?\` prefix: it read the twin
  wherever the plain path did, round 52). `{a,b}` globs the same way. **In the backends every image
  magick READS is a `tw.magick_input(path, page)`** (round 53: compress --generate-thumbnail wrote a
  photo from its twin's pixels, `OK`): for such a name it sends the plain path and `-delete`s the
  other pages, and refuses a file magick cannot open -- gone, not readable (Python's `open` is asked:
  `presence` says "file" for one whose permissions deny reading), or past 259 `tw.path_units` (UTF-16
  units, what every Windows limit counts, of the path as written AND cleaned; `tw.open_problem` is the one
  place that says why, and every message about a file that did not read asks it -- never "corrupted"
  for a file that does not open, round 54; `len()` gives 1 for an emoji or U+20BB7, which are 2: its
  checker's B1, a photo replaced by its twin) -- for there the name is a pattern again; no alias, no
  copy. The wizard's whole-file reads go the same way (`_magick_plain`). Only the FILE name counts (3,077 reads with globs in folder names, 0 wrong; the wizard's aliases follow that rule
  since round 55b), and no output name globs.
  Never write `f"{...}[0]"` by hand (an AST test). The wizard routes such
  paths through a hard-link alias without those characters (`_magick_spec`, released per file) on
  the photo's OWN volume (round 52, F4: until then every photo on another drive than %TEMP% was
  copied whole to it): in %TEMP% on the same volume, else in a hidden `magick_alias_*` folder in
  the volume's root (`tw.volume_root`); the full COPY is left for a volume that cannot hard-link,
  said once. An alias never ends in `.tif`. A read-only TIFF's alias is read-only too (a hard link
  shares the FILE's attribute): `tw.remove_alias_file` deletes it without clearing the attribute
  (`tw.delete_ignoring_read_only`), else clears it and puts it back on the photo; a killed
  wizard's alias folder is removed by the next run once its lock file (held open while the
  wizard lives) can be deleted (`tw.sweep_alias_folders`; round 49, round 45's m7). In an alias folder
  only what the wizard writes is ever deleted, in ONE place (`tw.clear_alias_folder`, the sweep's and
  the wizard's end's; round 52, its checker's B1: every file went, a photo put there too), never with
  `rmtree`; a link whose photo has no other name left IS the photo and stays (`tw.is_last_name`), so a
  link ends in `.alias` and a copy in `.alias_copy`. **A plain path globs too when the literal file
  does not exist** (round 38): with `a[1].tif` gone, `magick identify a[1].tif`
  reads `a1.tif` (`0014 [FINAL].tif` -> `0014 F.tif`), so a page count of a
  file that vanished can be the twin's. Never let a magick read of a path that
  may be gone decide a replace or a delete: the gates read pixels through the
  alias or `magick_input` and integrity/metadata through `open()`.
- **`magick compare` does not say that two sizes differ**: it repeats the edge of the smaller picture,
  so a cut is RMSE 0, exit 0, where the part cut off repeats the edge (a flat border, a scan's black
  frame); a cut of real picture content is seen (round 53). Width and height are `tiff_metadata_diff`'s. The `-compare` of a `magick` command (the
  form `_same_pixels` uses for those names) gives the same figure but exits 0 when they differ.
- **A wait on a lock cannot be interrupted on Windows**: `run_tasks` polls
  with a timeout so Ctrl+C is seen while files are in flight.
- **The backend shares the wizard's console and gets the same Ctrl+C** (round 43, E-2):
  `run_subprocess` never kills it at once -- that cut its clean-up short. It waits
  `BACKEND_STOP_GRACE_S`, draining its lines; a second Ctrl+C or the grace passing kills the
  tree. Never start a backend in a new process group or console.
- **`shutil.which` returns `magick.EXE`**, and ImageMagick prints the name it
  was started under in every message (`find_tool` lower-cases the extension).
- **A folder name that ends in a dot is another folder's by its plain path** (round 63, R4): `list_files`, `list_dirs` and the wizard's
  walks do not enter one (`tw.is_odd_name`, `tw.OddFolder`), `resolve_input_dirs` looks at the text before `full_path`, and
  `tw.report_unread_folders` makes it an ERROR when it keeps a TIFF out of the run, as an input folder that cannot be listed; below one it stays a WARN. A name that ends in a SPACE is right inside a path and wrong at its
  end (measured beside a twin): such a folder is entered, refused only as the input folder itself or what `--auto-find` would take, and `full_path` of the folder alone must never be used to open it.
- **A TMP over 260 characters stops every program start** (`GetTempPathW` never returns): `tw.temp_path_problem`, asked first by `cli.main` and each backend.
- Windows' 260-character path limit: staged names in mode 8 blew past it
  (round 13). Keep generated names short: by its plain name `magick.exe` opens 259 characters;
  behind the `\\?\` prefix it opens longer ones, but the prefix does not stop `[ ]` globbing (above).
  exiftool opens a longer path by its plain name. Every
  destination of compress is counted with its 26-character temp sibling
  (`TEMP_SIBLING_CHARS`, audit round 50): every write lands through one, and so does a
  landing from a `--staging-dir` on another volume. The owner's library (G:, 1509 TIFFs,
  2026-12-12) has no TIFF path over 140 characters.

## Shared semantics with jxl-photo
`jxl-photo` (sibling repo) is the **reference implementation** of the features
both toolkits have -- `--exclude-folders` (folder NAMES, matched as segments,
case-insensitive, only BELOW the scan root; round 14 fixed a matcher that
split the absolute path), export-marker matching, manifests. When a shared
feature's semantics are in doubt, read jxl-photo's version and ask before
inventing a new one.

## Verification
- **ALWAYS test with hostile paths** (owner's rule, 2026-10-17: "SEMPRE da erro").
  The owner's real library has every one of these, often in one path:
  `G:\2019\190815_Filmbbb_伊豆沼_夏 [FINAL]\NORITSU\0014_14 (2).tif` -- Japanese,
  `[ ]` brackets, spaces, `%`, parentheses, long paths, files on another drive
  than `%TEMP%`. Every change that touches a path (discovery, magick, exiftool,
  staging, moves, reports) gets a REAL test whose fixture path has Japanese
  characters AND `[ ]` AND a space -- not only an ASCII `tmp_path`. Round
  2026-10-17 shipped three such bugs (alias copies filling C:, every conversion
  refused under `伊豆沼`, Delete OLD_TIFFs refused).
On the owner's machine (2026-11-27) Pythons 3.9-3.15 are installed, every one with
pytest and rich; ruff and mypy (the lint tests) are in 3.10 and 3.13. `py` is 3.13, and
so is `python` in a shell started after that date (an older one may still find 3.10):
name the version, `py -3.X`. The backends the suite starts run under the same
interpreter (`sys.executable`). Before a release the suite runs on the floor and the
newest, `py -3.9` and `py -3.15` (round 33: 3.13 changed `subprocess`, and the tests
themselves had stopped running on 3.9).
- **A mini run before every long run** (owner's rule, 2026-11-12: "quando for rodar
  algo demorado, 10min ou mais, faz um mini teste rápido"). Anything of ~10 min or
  more (the literal suite, the battery, a side-by-side, a timing measurement, a chain
  in the background) is first run in miniature -- the SAME command, folders and
  redirections, one scenario or a few files, 1-2 min -- and the miniature must show
  three things: it runs (the right code, hostile paths), its result lands where it
  will be read (the log is written, the summary line the grep/monitor waits for is
  there) and that result answers the question. Say what the long run is for and how
  long it takes (from a real log, never a guess) before starting it. Two long runs
  never side by side (two suites, a suite and the battery, or another repo's suite):
  they make magick time out. The battery's two lanes as two processes (below) are one run.
- **Where a test run writes** (owner's choice, 2026-12-11, to spare C:): TEMP, TMP and the
  battery's `--scratch` on E: (`E:\TEMP\...`); `TW_SECOND_VOLUME` on C:
  (`C:\Users\yhang\tw_second_volume`, never under AppData: this app virtualizes new folders
  there), holding only the cross-volume test files -- it must be another volume than TEMP and
  the scratch, or C15/C18 do not cross (their lines then say NOTE). The two disks: C: is a 1 TB
  Kingston KC3000 NVMe (the fast, expensive one), E: a 512 GB BIWIN NV7400 NVMe (DRAM-less).
  E: is the default by the owner's choice, to save C:. Measured in round 45, each run alone: the
  suite at `-n 24` takes 227 s with TEMP on E: against 218 s on C: (+4%) and puts at most 21 KB
  on C:; the two-process battery takes 507 s with TEMP on E: against 503 s and 505 s on C: (one
  E: run took 715 s and its rerun 507 s: the battery's time varies, 821-1116 s in one process
  over rounds 38-44, so compare two runs before you blame a disk). E: was never the bottleneck
  (busy 8% on average). The battery's C15 and C18 put about 0.3 GB at a time on C: (real TIFF16
  copies; 325 MB peak).
- **One suite: `python -m pytest tests`, run with 24 workers and magick on one
  thread each** (2026-12-07; workers measured again in round 45, 2026-12-11): in PowerShell
  `$env:MAGICK_THREAD_LIMIT=1; $env:OMP_NUM_THREADS=1; py -3.X -m pytest tests -n 24 -q`.
  Measured on the owner's machine (32 threads), Python 3.12, alone, 2277 passed, no timeout:
  `-n 24` 218 s and 229 s, `-n 16` 276 s, `-n 8` 391 s and 406 s, against about 35 min in one
  process. It is CPU-bound (median 89% at `-n 24`); the disks stay idle. Without the two
  variables every magick takes all the cores and the workers time out. pytest-xdist (`-n`) is in
  every Python 3.9-3.15 here; without it, drop `-n 24` and the run is serial. The
  battery runs as TWO processes started together, one lane each: `--lanes parallel` and
  `--lanes sequential`, each with its own `--scratch` (round 45: 503 s against 917 s in one
  process, the same 528 checks, all PASS; each writes its own report,
  `<YYMMDD>_battery_report_<lane>.md`). The suite drives the backends end to end
  as subprocesses with real TIFFs, once per LANE (`tests/backends.py`:
  `parallel` and `sequential` -- what the two PowerShell shells were).
  `tests/test_backend_invariants.py` runs the backends' code with the tools
  replaced (`FakeTools`): which gate runs before which irreversible step, what
  a failed gate leaves on disk, what is sent to the tools. Add a rule there by
  RUNNING the code; match the text of the source only for what cannot be run
  (the AST rules at its end).
- **`ruff` and `mypy` find nothing** (settings in `pyproject.toml`; mypy 1.x, the
  last that checks Python 3.9): `tests/test_lint.py` runs both, and is skipped
  in a Python that does not have them (`python -m pip install ruff "mypy<2"`).
  They are development tools: nothing imports them at run time.
- **Real-photo battery** -- `python tools/real_photo_battery.py
  --fixtures <folder>` (or `TW_FIXTURES`) runs the backends unattended on COPIES
  of real photos in both lanes and checks the files on disk. Run it before
  every release and after any change to what magick/exiftool read or write, to a
  delete or in-place path, or to discovery. Paste its summary into the report (both
  lanes' when it ran as two processes).
- **Prove every regression test FAILS against the pre-fix code** (mutation
  check): extract the old file and run the test against it, then compare the
  restored file's hash with the original bytes.
  ```
  git show HEAD:tiff_workflow/compress_tiff_zip.py > <tmpdir>/compress_tiff_zip.py
  ```
  Never `git stash` for this.
- **Changing a function's signature OR its return shape** (a new parameter, a
  result dict gaining or losing a key): first list every caller and every test
  double (`FakeTools`, the monkeypatches in the wizard's tests). jxl-photo's
  round 43 shipped a crash because one loop unpacked a result tuple at a fixed
  arity.
- **Run the tool twice and feed it its own output** when auditing or testing a
  destructive path: two of round 13's three serious findings only appear on a
  second run over files the toolkit wrote itself.
- **Real files beat reasoning.** Codec/metadata/multi-page bugs only show up on
  actual files (scanner RGB + preview + IR `MASK` pages, Capture One 2-page
  layouts, names with `%`). The owner keeps local real-photo fixtures: ask for
  the folder, never modify them, work on copies.
- Fixtures with `%` in the name are built under a safe name and renamed
  (`make_tiff_named`), or `magick` writes `500ff.tif`.
- **Every subprocess call in the wizard (`tiff_workflow/wizard.py`) goes through `_run_captured`**
  except the version probe (`_probe_version`) and the streaming
  `run_subprocess`; `tests/test_memory_subprocess.py` enforces it.
  `capture_output=True` starts reader threads that can hang `Thread.start()`
  under memory exhaustion, before the timeout is armed. The backends have the
  same rule (`tw.run_captured`).

## Editing source safely
- **Bash heredocs eat backslashes** even with a quoted delimiter
  (`python - <<'PY'`): `'[\\\\/]'` landed as `'[\/]'`, a path guard that
  silently stopped matching `\`. Use the Edit tool for exact edits. When a bulk
  edit needs Python, write the script to a file first (not a heredoc),
  `assert s.count(old) == N` before replacing, then verify the bytes on disk
  (`grep ... | cat -A`) against a sibling construct.
- **Stage files by name, never `git add -A`**: it once swept the owner's
  untracked bug report into a commit.
- **Code inserted right above a `def` can land between it and its decorator**
  (v3.1 phase 7, twice): `@_scoped_magick_aliases` then wraps the new code, the
  gate keeps every alias copy, and nothing fails until a test reaches it. Anchor
  such an insertion on the decorator line;
  `test_every_function_that_makes_aliases_releases_them` checks the gates.

## AI workflow: planner -> coder -> reviewer
Heavy changes run in three steps, each leaving a document in `AI_tools/`
(gitignored, local only): `YYMMDD_<Tool>_<plan|report|review>_<topic>.md`,
same `<topic>` across the three.

**Ask first who codes** (owner's rule, 2026-11-12). Before planning a heavy
change, ask the owner: will the coder be a cheap model (DeepSeek, Kimi, GLM,
...) or a strong one (Claude Opus or Fable) that plans and codes itself?
- **Cheap coder:** the three steps below, as written. The literal plan and the
  full review are what make its work safe.
- **Strong model doing both:** a one-page plan (what changes for the user, the
  decisions taken and the ones that are the owner's, the callers and test
  doubles when a signature or return shape changes, the tests to write, what
  can go wrong), the code, and a short closing report (the proofs with their
  REAL output, what is left for later, what was NOT verified). No line-by-line
  "current -> required" tables, and the independent review (step 3) runs when
  the owner asks for it, not by default.
- **Either way, unchanged:** one step per commit, every new test proved to fail
  against the pre-fix code, hostile paths, the suite and the battery as
  "Verification" says.

1. **Plan (Claude/Opus)** -- literal and complete, no design decision left to
   the coder: file + function, current -> required behaviour and why, every
   decision already taken, the caller list when a signature or return shape
   changes, the tests to write (real files where it matters) and the command
   that proves each one fails against the pre-fix code, and the rules above
   most often broken (the command-line contract, one copy of everything,
   fail-closed, no hardcoded settings, hostile paths).
2. **Code (DeepSeek or another coder)** -- follow the plan literally; when it
   is wrong or ambiguous take the most conservative option (fail closed,
   change less) and record it. Never commit. Report: each plan item done /
   partly / not done; every decision and deviation, with why; the commands run
   with their REAL output (the pytest summary, the pre-fix failure proof); what
   was NOT verified. Tell the user the report's path.
3. **Review (Claude/Opus)** -- read plan, report and the full diff; re-run the
   suite and the pre-fix proofs instead of trusting the report; must-fix /
   should-fix list and a commit verdict.

## Docs map
- `README.md` -- short by design, in jxl-photo's format (owner's rule, 2026-11-11:
  the README must not grow): the opening lines and the size table, the scripts, a
  short install, the wizard's quick start, one command per script, the mode table,
  a one-line-per-item "Good to know", the documentation table and a SHORT "What's
  new" for the current release ONLY (replaced at each release, never appended to;
  earlier releases are `docs/CHANGELOG.md`). Anything longer goes to a page below
  with a link.
- `docs/install.md` -- the Python install step by step (downloads, PATH, verify,
  troubleshooting).
- `docs/README_compress_tiff_zip.md`, `docs/README_convert_tiff_py.md`,
  `docs/README_copy_exif.md`, `docs/README_generate_thumbnails.md` -- per-script
  reference.
- `docs/command_line.md` -- the command line of v3.1 and every option of v3.0.0
  in its new form (`tests/test_legacy_args.py` checks the table against the
  `PARAMS` tables: a new option needs its row).
- `docs/powershell_edition.md` -- the PowerShell scripts of v2.9.1: where they
  are, what changes for someone moving to v3, and the problems found in them
  while porting. **Written once, with v3.0.0, and frozen** (owner's decision,
  2026-11-11): never spend time finding out whether a bug fixed later also
  existed in the `.ps1`, and never add to its list -- the page itself says to
  assume it did.
- `docs/bugs_fixed.md` -- one section per audit round, newest first (severity
  emoji, `**Issue:** / - **Fix:** / - **Files:**`). Its old version headings
  are not the real numbering: find the next round with
  `git log --grep audit-round`. Rounds 1-28 describe the PowerShell scripts;
  the function names in them map to Python ones (`Test-PixelIdentical` ->
  `pixel_identical`, ...).
- `docs/CHANGELOG.md` -- per release. `tests/README.md` -- what each suite pins.
- `docs/known_issues.md` -- only the bugs that changed FILES the toolkit wrote (owner's decision
  47, as jxl-photo's): which versions, how to find those files (an `exiftool -if` on the
  `xmpMM:History` version, tested on a real file) and what to do. A fix of such a bug adds its
  entry at the top in the same change.
- `RELEASE_vX.Y.md` (root, gitignored) -- notes pasted into the GitHub release
  with `gh release create --notes-file`. Their FIRST line points to the Windows
  program (owner's rule, 2026-11-08):
  `> **Windows program, no Python needed:** [tiff-workflow-exe](https://github.com/rsilvabr/tiff-workflow-exe/releases/latest) — the same scripts with ExifTool and ImageMagick included.`
  Every release has a TITLE, as jxl-photo's do (owner's rule, 2026-11-11):
  `--title "vX.Y.Z — What Changed, In Title Case"`, never the bare number. The
  exe's is `vX.Y.Z-exe1 — tiff-workflow vX.Y.Z`.

## Commits and releases
- Commits carry the repo owner's authorship only -- **no `Co-Authored-By`,
  session or generated-with trailers**; AI assistance is credited in the
  README's Acknowledgments.
- An audit round is one `fix(audit-round-N): ...` commit plus its
  `docs/bugs_fixed.md` section.
- The release number has one copy, `TOOLKIT_VERSION` in
  `tiff_workflow/__init__.py` (the Windows program's build reads it there;
  `tests/test_version_parity.py` fails on a second copy), and it must match
  the newest `docs/CHANGELOG.md` section (`tests/test_diagnose_preset.py`).
- **Test releases** (owner's rule, 2026-11-14, as jxl-photo's since v2.30.1-rc1): tag
  `vX.Y.Z-rcN`, a GitHub PRE-release (never "latest"), title `vX.Y.Z-rcN — What Changed
  (Pre-release)`. `TOOLKIT_VERSION` carries the suffix (`3.1.1-rc1`): it is what every file
  rewritten with that release records in its `xmpMM:History`, so `vX.Y.Z` stays for the final
  and each edited test release takes the next `-rcN`. The release check (`_version_key`) reads
  `-rcN` and the old `_betaN`; a test release sorts before its release. The README's version
  line says "pre-release; last stable: vX.Y.Z", the notes' first line points to the exe's
  `/releases` (its `/latest` never names a pre-release), and the exe follows with
  `vX.Y.Z-rcN-exe1`, a pre-release too (its Windows version info takes the numbers only).
- **Development versions `vX.Y.Z-devN`** (owner's rule, 2026-12-02, as jxl-photo's): commits
  that run from this repo and from `tiff-workflow_LOCAL` between releases. A git tag only -- no
  GitHub release, no exe, no release notes, the README keeps the published version;
  `docs/CHANGELOG.md` gets a short 'not published' section (the version test needs it). Any
  change to what a conversion does takes the next `-devN`; `-rcN` stays for a published test
  release.
- Commit or push only when the owner asks.
- **Every tiff-workflow release updates tiff-workflow-exe too** (owner's rule,
  2026-10-25), in the sibling repo `../tiff-workflow-exe`: `TIFFWORKFLOW_TAG`
  in its `build.py` set to the new tag and `PACKAGE_REVISION` back to 1, its
  README -- the "Current version" line AND every example, command line and file
  name in it: the README ships inside the zip (review of v3.1: it still taught
  the command line of v3.0.0) -- and `docs/version_history.md`, then a tag
  `vX.Y.Z-exe1`: GitHub Actions builds the zip with a build attestation and
  creates a DRAFT release; `gh attestation verify` on the zip, then
  `python tests/battery_on_exe.py --app <that zip, extracted>` (runs the
  program from a hostile, internet-marked folder; must pass) before it is
  published as a regular release. A bundled tool update (ExifTool,
  ImageMagick: URL + SHA-256 in its `TOOLS`) goes the same way with the next
  `PACKAGE_REVISION`. Its `build.py` copies `convert_tiff.py` and every `.py` of
  `tiff_workflow/` (nothing to list) and reads the release from
  `tiff_workflow/__init__.py`; its `tiff-workflow.spec` analyses the package and
  leaves it OUT of the bundle, so the plain files in the program's `scripts/` are
  what runs (a setting edited there counts).

## Pending list
The owner keeps one list of everything still pending, across all repos, in
`../PENDENCIAS.md` (the folder above this repo, outside git, in Portuguese).
Read it when asked what is left to do. When work here finishes an item, leaves
something for later, or waits on a decision from the owner, update that file in
the same session: remove what is done, add what is new. It is private: never
copy its contents into tracked files, commits or release notes.
