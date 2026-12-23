# Bug Fixes History

This document tracks critical and significant bug fixes applied to the TIFF Workflow project.

> **How this file is numbered.** Sections carry the version the work actually **shipped in**,
> plus the audit round, newest first. Audit rounds are the stable identifier -- they match the
> `fix(audit-round-N)` commits -- so cross-references in this file and in the test suite name
> the round, not a version.
>
> Rounds 4-7 used to be titled `v2.3`-`v2.6`. Those versions were never released: all five of
> rounds 3-7 landed before the `v2.2` tag and shipped as part of **v2.2**, so they are labelled
> that way now. Rounds 8-14 shipped after v2.2 and make up **v2.3**. Rounds 15-16 make up **v2.4**,
> rounds 17-22 **v2.5**.

## v3.4.1 - Audit round 63, the minors of its last check

Tests: `tests/test_audit_round63_final.py`. None cost a real photo anything: 0 of the test photos had the first two.

### MEDIUM - an XMP or IPTC could cost the EXIF
**Issue:** a TIFF whose IPTC holds a value over the limits, or stands only in the Photoshop block, with a JPEG that brings IPTC: ERROR, nothing written. The same with a rating that is no number (`4,0`:
`could not convert string to float`), a TIFF whose XMP or Photoshop block is damaged (exiftool refuses every write), and a JPEG with a damaged XMP in a folder with a `%` (the container failed).
- **Fix:** `_write_exif` says in which block a failure lies (`Written.fault`), `_next_try` leaves that block of the source out (`block_copy_plan(without=)`) or takes the TIFF's own out for the write, and
  `tiffraw.append_tags` puts it back; each file is held against the photo by the whole gate. A change of anything else is the ERROR it was, at the first try. `_rating`; `tiffraw.jpeg_exif_block` for the container.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/common.py`, `tiff_workflow/tiffraw.py`

### MEDIUM - an IPTC in letters nobody can tell was written anew in Latin; a cut dataset was dropped
**Issue:** exiftool reads an IPTC without the UTF-8 mark as Latin: Japanese in Shift-JIS came back as `Œ©o‚µ`, which it reads the same, so the gate saw nothing. A dataset that runs past the end it leaves out, without a word.
- **Fix:** `tw.iptc_unsound` reads the bytes: such a block is "not sound", on either side, and nothing is written into it or taken from it.
- **Files:** `tiff_workflow/common.py`

### LOW - the closed list, the place, the second run, the photo that goes, the holder
**Issue:** the list let in faces (`iptcExt:ImageRegion`), histories, lens corrections, sizes and the camera; ACDSee's rating, author and caption stood beside other ones; a TIFF with City Kyoto got State SP and Country Brasil; the second, equal
run of a JPEG that has only XMP warned that it has no EXIF, and a rating of 0 given twice was a WARN; a photo deleted while its new file was being compared took that file with it; a program that holds only the attributes was not recognised.
- **Fix:** `tw.XMP_COPY` names what comes, nothing else; `COPY_STATEMENTS`, `COPY_STARS`, `COPY_PLACE`; `Exif.there`; `Written.gone`; `tw.is_held` asks Windows which programs have the file open.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/copy_exif_to_tiff.py`

## v3.4.1 - Audit round 63, after the check of the release

- **Ctrl+C beside an edited JPEG left photos with the EXIF and without the captions, and no line said so.** Ctrl+C ends ExifTool too; `_next_try` took a failure that names no block for a fault of the XMP and wrote again without it. It now tries again only when the failure names a block and the run is not being left (`tw.tasks_stopping`); `_read_blocks` takes an ExifTool without an answer for an `ERROR`, not for blocks that cannot be read. Never in a release. `test_a_failure_that_names_no_block_is_none_of_theirs`, `test_blocks_whose_reading_was_cut_off_are_not_left_out`, `test_nothing_is_tried_again_after_ctrl_c`
- By the same way a full disk ended as `WARN (nothing to copy)` with a JPEG that has captions and no EXIF. Same tests
- `tiffraw.jpeg_blocks` joined an `Adobe_CM` segment to the Photoshop block, and an IPTC in Shift-JIS was then copied as Latin. `test_another_app13_beside_photoshops`

## v3.4.1 - Audit round 63, second half: how copy-exif lands, and the XMP and IPTC of the source

Tests: `tests/test_audit_round63_gate.py` (one planted change for each thing the gate claims to see), `tests/test_audit_round63_landing.py` (the states L0 to L18:
real holders, kills, Ctrl+C, a share), `tests/test_audit_round63_blocks.py` (XMP and IPTC).

### HIGH - exiftool wrote the EXIF into the photo itself
**Issue:** `-overwrite_original` replaces the photo with two renames. On a share, with a holder that allows deleting, the photo's name was empty and only `_exiftool_tmp` left; what exiftool had
changed besides the EXIF was seen after it had happened; an edit saved during the write was lost or kept by chance.
- **Fix:** `-o` to a temp sibling (`_write_exif`), `tw.exif_copy_diff` (tiffraw alone: stored pictures, every tag of every page, one over 64 MB in blocks from both files, the EXIF directories),
  the photo's date, then `tw.land_over_photo`: one `os.replace`, asked before each try whether the photo is still the file that was read, five waits for a holder. `--output-dir` goes the same way
  (`land_copy`), without the copy it made first. `-overwrite_original` is left in one place, `_restore_metadata_args`, on files of ours. A page with SubIFDs is an ERROR before the write.
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`, `tiff_workflow/copy_exif_to_tiff.py`

### HIGH - the JPEG's XMP and IPTC replaced the TIFF's own, and its develop settings came along
**Issue:** `-XMP:All -IPTC:All`: a Nikon's own "rating 0" over the TIFF's stars, keywords over keywords, `crs` settings by their bare name (Saturation into another group), a Copyright in the XMP beside another one
in the EXIF; the TIFF's long IPTC values cut by the self-copy.
- **Fix:** one closed list (`tw.XMP_COPY`), a decision per property from both readings (`tw.block_copy_plan`: the TIFF's stays and is named, `COPY_KEYWORDS` are joined, `COPY_STATEMENTS` are decided once for
  EXIF, XMP and IPTC), arguments by name (`tw.block_copy_args`), and every other value read back (`tw.block_copy_diff`: a changed one is an ERROR, nothing written). dc:Relation and dc:Identifier are not on
  the list: jxl-photo's marks of a reduced copy. An XMP that is damaged or holds a property twice is never written into.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/copy_exif_to_tiff.py`

### MEDIUM - the minors of the first half's check
**Issue:** a folder ending in a space was refused although only the end of a whole path loses it; an odd folder without a TIFF failed the run; a UserComment without its 8 alphabet bytes lost 8 letters or was left out;
a second EXIF segment, stray bytes or a cut after the EXIF refused a sound JPEG; a sound 4:2:0 preview was "damaged"; `----`, zeros and a position of 0, 0 replaced real values; the values read from one file had no limit together;
a coordinate could land beside the TIFF's old N or S.
- **Fix:** `is_odd_name` for the dot, `_odd_input` for the space at the end; `_folders_with_tiffs`; `_exif_alphabet`; `_jpeg_segments`, `ExifDirectories.lost` and `first`; tag 530 in `_chunks`; `_EXIF_NO_TEXT`; `_copy_gps`
  (`GPS_POSITIONS`, `GPS_REFERENCES`), `_copy_stars`; `tiffraw._Budget`; `_EXIF_NOT_WRITTEN` is said before the write.
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`, the backends, `tiff_workflow/wizard.py`

## v3.4.1 - Audit round 63, first half: what copy-exif carries, and small safe repairs

Tests: `tests/test_audit_round63.py` (the reader), `tests/test_audit_round63_table.py` (a test per row of the table),
`tests/test_audit_round63_repairs.py` (R1 to R4, History, TMP); fixtures: `tests/exifgen.py`.

### HIGH - copy-exif emptied, rounded and replaced the TIFF's own tags
**Issue:** `-EXIF:All` copied everything, by its printed value. Every Fuji S3/S5 JPEG and RAF holds a Copyright of 511 spaces and an empty
UserComment: the TIFF's own were gone. MaxApertureValue 2.83 became 2.8; the JPEG's resolution (72 dpi in an S3 Pro's RAF), white point,
primaries, ColorSpace, Gamma, Software and ModifyDate replaced the TIFF's; the tags of the JPEG's thumbnail directory (IFD1) landed in page 0; a
date came without its fraction and zone, or they without it. All `OK`.
- **Fix:** both files' EXIF is read first (`tiffraw.exif_directories`), one table (`tw.EXIF_COPY_TABLE`) decides, and `-EXIF:All# --IFD1:all` with the table's
  exclusions copies the rest by value. In a path with a `%` the container brought an ExifVersion of exiftool's own: excluded too. The result is read back; what did not
  arrive is named. Notes: `date replaced`, `kept the TIFF's own`, `may be another photo` (Make, Model, serial number, date; a TIFF saved more than a day before the shot;
  dates before 2010 are not believed: a reset clock).
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`, `tiff_workflow/copy_exif_to_tiff.py`

### HIGH - an edit that kept the size and the date was lost (R1)
**Issue:** `source_state` and `file_identity` compared size and write time. An `exiftool -P` edit of the same length keeps both to the nanosecond: mode 8 and
`copy-exif --compress-zip` put the old photo over it, `OK`.
- **Fix:** the file id too (`tw.file_id`; `src_ident` in `Job`, `JobResult`, `PairResult`); one missing on either side decides nothing.
- **Files:** `tiff_workflow/common.py`, `compress_tiff_zip.py`, `copy_exif_to_tiff.py`, `wizard.py`

### MEDIUM - a damaged Deflate strip on a later page was rewritten as sound (R2)
**Issue:** compress asked `check_deflate` only when page 0 is Deflate, copy-exif never.
- **Fix:** asked of every source, 3 ms where no page is Deflate; copy-exif asks before its ZIP (the EXIF stays in).
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`

### MEDIUM - move_old_backups replaced a photo it could not look at (R3)
**Issue:** `os.path.exists` says False where the attributes may not be read; then `os.replace`, and the source was deleted.
- **Fix:** `tw.presence` ("unknown" = FAILED) and `tw.move_file_to_empty`. A `--source` that is not there: an error, exit 1 (it said "Found 0 file(s)").
- **Files:** `tools/move_old_backups.py`

### MEDIUM - the photo of `roll` was compressed under the name of `roll.` (R4)
**Issue:** the listing used the long-path prefix and found the folder; every later call used the plain path, and Windows drops the dot of a name (a space only at the end of the whole path: see the second half).
`--input-dir "...\roll."` worked on `roll` without a word.
- **Fix:** such a folder is not entered and is an ERROR (`tw.OddFolder`, `tw.report_unread_folders`), as is `--input-dir` naming one. An input folder that cannot be listed: an ERROR, exit 1 (a WARN, exit 0).
- **Files:** `tiff_workflow/common.py`, the three backends, `tiff_workflow/wizard.py`

### LOW - "History written" was believed; a long TMP hung every run
**Issue:** exiftool drops every XMP edit where a property stands twice or the packet is all zero bytes, exit 0. With a TMP over 260 characters Windows' GetTempPathW never returns.
- **Fix:** the entry is read back from tag 700 (`tw.history_recorded`); `tw.temp_path_problem` is asked first of all.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/cli.py`, the three backends

## v3.4.0 - Audit round 62: the metadata findings of the cross audit of 2026-12-19

Tests: `tests/test_audit_round62.py` (fixtures: `tests/tiffdirs.py`, the shapes S01-S22 of the round's state table).
Nothing here reached a real photo in normal use: none of 160 test TIFFs has a shape the round refuses, and the Hyper
Utility TIFFs copy-exif is for carry no IPTC tag. copy-exif's output on them is byte for byte what 3.4.0-dev29 wrote.

### MEDIUM - copy-exif rewrote a TIFF's own IPTC with a camera's JPEG (B-2, B-3, and S14/S15)
**Issue:** the self-copy (`-tagsfromfile @ -IPTC:All`, round 28) ran whenever the TIFF had an IPTC tag (33723), also
with a camera's JPEG, which has no IPTC. exiftool then cut the TIFF's own values over the IIM limit (80 -> 64, 40 -> 32
bytes; Japanese inside a character) with only a `[Minor] ... truncated` warning, which copy-exif ignores; wrote the
datasets into a MeSa 0x0404 record; traded datasets between two 0x0404 records; and overwrote a Photoshop block whose
IPTC differed from the tag's. All `OK`.
- **Fix:** `_brings_iptc(p.jpeg)` (`exiftool -s -s -s -IPTC:All` of the real JPEG or RAF; any output counts,
  CodedCharacterSet alone too; a `ToolError` keeps the self-copy, as every earlier version did) is asked after
  `_tiff_has_iptc_tag` with `and`: a TIFF without a 33723 makes no extra exiftool call. Without the self-copy the
  command writes no IPTC, and the tag and the block stay byte for byte. S14 with `--compress-zip` is now refused as
  compress refuses it (`ERROR (metadata not carried ...)`, the EXIF in, exit 1). With a JPEG that brings IPTC the three
  effects remain (documented, the owner's answer Q2; no `-m`: it also lets exiftool write files with minor errors).
  Two FakeTools tests of `test_backend_invariants.py` look for the write among the calls: the double's TIFF cannot be
  read, so the JPEG is read first.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py` (`_brings_iptc`, `_copy_pair`, the docstring of `_jpeg_copy_args`)

### HIGH - compress and copy-exif wrote into an EXIF, GPS or Interoperability directory exiftool reads as page 0's (B-1, B-4 E1)
**Issue:** exiftool reads the EXIF, GPS and Interop directory of every page, and of a SubIFD, under page 0's names
(`ExifIFD`, `GPS`, `InteropIFD`), and when it copies or writes them the last one read wins. compress's metadata copy
(`finish_written_tiff`) wrote them all into page 0's: modes 0/9 gave page 0 page 1's date, and the gate's exiftool
reading, one value per tag, did not see it; the line said only `WARN (ZIP ok) [private tags lost: 34665]` (34853, 330).
copy-exif wrote the camera's EXIF (and GPS, from a JPEG that has it) into page 1's or the SubIFD's own directory too,
in place, `OK`; with `--compress-zip` it then refused the ZIP, exit 1, after the write.
- **Fix:** rule A, one question asked by both writers before they write: `tw.folded_directory` -- an EXIF, GPS or
  Interop directory on a page after 0, one in a SubIFD, a SubIFD inside a SubIFD, a SubIFD that cannot be read (fail
  closed). It reads with `tiffraw.page_tags`, then the new `tiffraw.subifd_tags` (every offset of a tag 330 and the
  chain each starts, with a loop guard, classic and BigTIFF, II and MM; no value read) only for a page with a 330. A
  main chain tiffraw cannot read gives no verdict: the writers refuse it on their own. compress asks it after the
  `--generate-thumbnail` refusal and before the dry-run return: `SKIP (not rewritten - <why>, which exiftool reads as
  page 0's)` in every mode, a `--recompress-zip` candidate too (never remembered as no gain). copy-exif asks it of the
  source right after the plan's refusal, before the dry run and Safe Mode: `SKIP (EXIF not copied - <why>, which
  exiftool would write the camera's tags into too)`, nothing copied to `--output-dir`. SKIP, not ERROR: the repo's
  precedent for a file nothing can rewrite faithfully (float, associated alpha, `written_wrong`). The purge gate does
  not change: a copy an older version wrote of such a file lost a pointer, which tiffraw sees, so Delete OLD_TIFFs keeps
  its backup and Restore puts the original back; a non-`Lost` sentence would make Restore keep the wrong copy.
- **Files:** `tiff_workflow/tiffraw.py` (`subifd_tags`, `SubIfdError`, `MAX_SUBIFDS`), `tiff_workflow/common.py`
  (`FOLDED_DIRECTORY_TAGS`, `folded_directory`; the docstring of `tiff_metadata_diff`),
  `tiff_workflow/compress_tiff_zip.py` (`_compress_job`), `tiff_workflow/copy_exif_to_tiff.py` (`_copy_pair`)

## v3.4.0-dev28 and dev29 - Audit round 61: the five minors of round 60's check, and a fix pass

Tests: `tests/test_audit_round61.py`. The last round before round 62 and v3.4.0. Nothing here lost or changed a photo.

### MEDIUM - the temp file of a photo with a date in front of its name was taken for a photo (fix pass, the check's B1; 3.4.0-dev29)
**Issue:** `tw.is_leftover_name` matched `LEFTOVER_NAME_RE` once and read the id of that match. For
`20190815_201908151430_scan.tif.<id>_<hex>.tif` (the temp sibling of a dated photo) the STAGED alternative matched first,
at the start -- the photo's own date, digits only -- and the name was called a photo. Since dev27 thumbnails made a
thumbnail of it and Diagnose listed it (the padded conversion converted it, its 16-bit copy in `OLD_PADDED\`); since dev28
compress rewrote a fresh one in place (mode 8) or archived it (mode 0), and an hour-old one was listed, removed by the
sweep, then failed (`ERROR (cannot read the original)`, `ERROR (the original changed after it was planned ...)`, exit 1);
copy-exif listed it. Round 61's tests built the sibling of the plain photo only.
- **Fix:** the temp-sibling ending and the staged start are read each on its own (`_LEFTOVER_TEMP_END`,
  `_LEFTOVER_STAGED_START`); either one whose id and hex are not digits only is a leftover. The one rule of compress,
  copy-exif, thumbnails and Diagnose (and so the conversion). The sweep's own matcher, which reads a target's name,
  was right; a test asks both of every shape. Delete OLD_TIFFs and Restore list no photos by this rule: they pair a
  backup with its copy by name, and a leftover pairs with nothing.
- **Files:** `tiff_workflow/common.py` (`is_leftover_name`)

### LOW - compress and copy-exif left out a photo with a date in front of its name (m4)
**Issue:** a photo named `20190815_201908151430_scan.tif` has the shape of a staged file (`<8 hex>_<12 hex>_<name>`) with
digits only. compress (`WARN Skipped 1 staged/temp file(s)`, then `No TIFF files found`, exit 0) and copy-exif (`No TIFFs
found`, no line naming it) left it out with the bare `tw.LEFTOVER_NAME_RE`, since v3.0.0; thumbnails, Diagnose and the
sweep already knew such a name is a photo (`tw.is_leftover_name`: `_name_hex` never writes digits only). Nothing was lost:
the photo never got its ZIP or its EXIF. None such on the owner's library.
- **Fix:** both ask `tw.is_leftover_name`. A real temp sibling or staged file is still left out (the one of a dated photo
  only since the fix pass above).
- **Files:** `tiff_workflow/compress_tiff_zip.py` (the plan's leftover filter), `tiff_workflow/copy_exif_to_tiff.py` (`_add_sources`)

### LOW - the stop of `run_tasks` stayed set after its pool (m3)
**Issue:** `run_tasks` set `_TASKS_STOPPED` when its pool was left early and cleared it only when a later call started a
POOL. In the same process a later serial run (one worker or one file) found it set: every decode of `written_wrong` raised
`TiffStopped`, `ERROR (the pages cannot be read) | ... | stopped`. Fails closed, and no user saw it (each backend run is its
own process, and the wizard never calls `run_tasks`); the suite runs backends in-process.
- **Fix:** cleared in `run_tasks`'s `finally`, after `pool.shutdown(wait=True)`: the workers in flight have seen it by then.
- **Files:** `tiff_workflow/common.py` (`run_tasks`)

### Docs (m1, m2, m5)
- **m1:** the TransferFunction entry of known_issues.md told the history of a page-0 TransferFunction only. Measured on dev4,
  dev5 and dev26: dev5-dev26 carried a page-0 TransferFunction or GrayResponseCurve; with a `%` only the TransferFunction
  of page 0 was refused; a table on a later page was carried by dev23-dev26 (earlier versions skipped such a file); dev4
  dropped page 0's table. The entry, its title and the notes in CHANGELOG dev27, round 60's section here and
  README_convert_tiff_py.md say so. The filter now reads the first three pages and both tags (`-m`: without it a page
  that lacks one of the tags is never listed), in `cmd` and in PowerShell 7 (single quotes: in double quotes PowerShell
  empties `$IFD0...` and the old line listed nothing); the top of the page says how to turn any of its `cmd` lines into
  PowerShell. `tests/test_audit_round61.py` runs it. exiftool cannot delete a GrayResponseCurve: the entry says so.
- **m2:** Diagnose does not decode since round 60, so it lists a padded file whose rows hide inside an LZW or PackBits
  strip as `PADDED`; the conversion decodes it and skips it, nothing written. README_convert_tiff_py.md (the `not judged`
  row and "does not offer such a file") and CHANGELOG dev22 and dev27 say so. No code change.
- **m5:** CHANGELOG dev27 dated the loss of copy-exif's ZIP from dev21: every version before replaced such a TIFF.
- **Files:** `docs/known_issues.md`, `docs/CHANGELOG.md`, `docs/README_convert_tiff_py.md`, `docs/bugs_fixed.md`

## v3.4.0-dev27 - Audit round 60: the six minors of the whole-series review of rounds 41-59

Tests: `tests/test_audit_round60.py`; `tests/test_audit_round55.py` and `tests/test_audit_round56.py` changed with it.

### LOW - copy-exif `--compress-zip` replaced a TIFF whose tags cannot be read, and a private tag was lost (m1)
**Issue:** where `tw.tiff_metadata_diff` could not read the source's tags (a tag given twice, a type of Exif 3) and the page
sizes were equal, round 55 dropped the gate's answer: the ZIP took the TIFF's place with no copy kept, `OK+ZIP [tags not
checked: ...]`, exit 0, and a private tag nothing carries was lost (`carry_missing_tags` cannot read such a file either, so
decision 46 never fired). `compress --mode 8` refuses the same file.
- **Fix:** `_zip_staged` asks `tw.tags_unreadable` before anything is written: such a file keeps its EXIF and gets no ZIP,
  `OK+SKIP-ZIP (the tags cannot be read: ...)`. A metadata difference after the write is an ERROR, with no exception left
  (`_same_page_sizes` and the OK line's note are gone). known_issues.md has the entry.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py` (`_zip_staged`, `ZipStaged`), `tiff_workflow/common.py` (`tags_unreadable`), `tests/test_backend_invariants.py` (FakeTools)

### LOW - Diagnose decoded every LZW and PackBits 16-bit file in Python, and Ctrl+C did not stop a decode (m2)
**Issue:** round 59 made `tw.written_wrong` decode compressed strips by default, and Diagnose asked it (`_layout_to_convert`
-> `_unproven_page`) of every file ImageMagick settles: 5 real LZW photos, 650 MiB, took 83 s against 8 s, for a task that
writes nothing. `page_fits` had no stop: after Ctrl+C Diagnose's threads decoded on for 50 s, and the pool of the conversion
waits for its threads. A stop raised inside `fit()` would have been taken for "nothing can be told" -- "it fits".
- **Fix:** `_unproven_page(..., decode=)`, False from `_layout_to_convert` alone; the conversion asks it again with the
  decode (`_prove_padded`), and so do Delete OLD_TIFFs and Restore. `page_fits(..., stop=)` and `written_wrong(..., stop=)`:
  asked between strips and between 1 MiB blocks of a strip that is decoded (`_until_stopped`), it raises `TiffStopped`,
  which `fit()` and `compare_samples` pass on. The wizard passes `_stopping`; in the backends `run_tasks` sets
  `tw.tasks_stopping` when it is left before its end (Ctrl+C), before it waits for the workers in flight. After Ctrl+C
  Diagnose's threads end in 1.5 s (s6). A dry run of mode 8 still decodes: it says what the run will. Delete OLD_TIFFs
  compared its pairs in an executor's `with`, which after Ctrl+C (or a pair that raised) waited for EVERY pair of the tree,
  each decoded to its end (5 LZW backups, Ctrl+C at 3 s: 45 s); it runs in `_run_pool` now (pairs not started cancelled,
  the one in flight told by `_stopping`; 3.3 s), its lists still in the order of the pairs.
- **Files:** `tiff_workflow/tiffraw.py` (`page_fits`, `_PageReader.fit`/`stored`, `_decoded_length`, `_until_stopped`,
  `compare_samples`), `tiff_workflow/common.py` (`written_wrong`, `run_tasks`, `tasks_stopping`), `tiff_workflow/wizard.py`
  (`_unproven_page`, `_layout_to_convert`, `_wrong_copy_refusal`, `_purge_verify`, `_run_pool`)

### LOW - the padded conversion wrote a 16-bit TransferFunction into the 8-bit file; with `%` in the path it refused it (m3)
**Issue:** TransferFunction (301) has 2 ^ depth values per channel. The conversion carried a 16-bit file's 196,608 byte for
byte (`carry_missing_tags`) and the gate called them equal; libtiff ignores the tag of the 8-bit file (`Incorrect count`).
Through the MIE container (a `%` in the path) exiftool refuses to write a TransferFunction of page 0: `FAILED: metadata not
carried`. Two paths, two answers. A GrayResponseCurve, and a table on a later page (such files are converted since
3.4.0-dev23), were carried on both paths. Since 3.4.0-dev5 (3.4.0-dev4 dropped page 0's table; the history as round 61
measured it on dev4, dev5 and dev26).
- **Fix:** one rule before anything is written: a 16-bit page with a tag of `_DEPTH_SIZED_TAGS` (TransferFunction,
  GrayResponseCurve, ColorMap -- the tags whose size follows the depth) is refused, `SKIPPED: its TransferFunction cannot be
  carried to 8 bits -- original preserved, nothing written` (`_prove_padded`, status `depth_sized_tag`), and Diagnose calls
  such a padded file `refused` (`_file_verdict`, after every page is judged: a real photo with one is `real 16-bit`). The
  tags are read with `tiffraw.page_tags`, which reads no value: `page_numbers` refuses a tag of more than 65,535. known_issues.md
  has the entry and a filter, tested on a file 3.4.0-dev5 converted.
- **Files:** `tiff_workflow/wizard.py` (`_DEPTH_SIZED_TAGS`, `_depth_sized_tag`, `_prove_padded`, `_file_verdict`,
  `_padded_outcome`), `tiff_workflow/tiffraw.py` (`page_tags`)

### LOW - `thumbnails` made a thumbnail of a temp file (m4)
**Issue:** `_discover` left out thumbnails and tool folders, not the staged files and temp siblings a killed run leaves
(`<photo>.<8 hex>_<12 hex>.tif`), which compress, copy-exif and Diagnose leave out.
- **Fix:** `tw.is_leftover_name`, Diagnose's rule moved to the common module: `tw.LEFTOVER_NAME_RE`, but not a name whose
  id and hex are digits only -- a photo with a date in front (`20190815_201908151430_scan.tif`), which the bare pattern of
  compress and copy-exif leaves out too. The log line names them.
- **Files:** `tiff_workflow/generate_thumbnails.py` (`_discover`), `tiff_workflow/common.py` (`is_leftover_name`),
  `tiff_workflow/wizard.py` (`_is_temp_file_name`)

### LOW - six tests of round 56 failed in a shell without `PYTHONIOENCODING` (m5)
**Issue:** `test_v8_killed_at_every_step`'s child prints a Japanese folder name to a pipe; under cp1252 (Git Bash) it died
with `UnicodeEncodeError`. The product is not involved.
- **Fix:** the child gets `PYTHONIOENCODING=utf-8`.
- **Files:** `tests/test_audit_round56.py`

### LOW - AGENTS.md said `os.replace` appears in one place; it appears in five (m6)
- **Fix:** AGENTS.md names the four others (the padded landing's three renames, `tools/move_old_backups.py`'s verified
  copy) and the rule they follow; `test_os_replace_is_where_agents_md_says` counts them.
- **Files:** `AGENTS.md`, `tests/test_audit_round60.py`

## v3.4.0-dev26 - Audit round 59: the three minors of round 58's check

Tests: `tests/test_audit_round59.py`. The round's check rejected its first commit (B1, m1-m3 of the check); the fix pass
is the four entries after the next three. A second check rejected the fix pass (B1, m1, m2 of that check); the second fix
pass is the three entries just below.

### MEDIUM - the dry run of modes 0 and 9 decoded, and said SKIP of a file the run converts (second check's B1)
**Issue:** the fix pass's `_replaces_source` took "the planned write_dst is the source" for a write in place. A dry run makes
no temp sibling, so in modes 0 and 9 -- which keep the original in `OLD_TIFFs\` -- its write_dst is the source: the dry run
decoded every LZW file (0.8 s -> 8.9 s on 4 real scans) and said `SKIP (not rewritten - ...)` where the run says `OK (LZW ->
ZIP)`. A regression of the fix pass; no photo at risk.
- **Fix:** `_replaces_source` is never true in modes 0 and 9; the real runs answer as before in every mode. A test runs the dry
  run and the run of modes 0-9 on the hidden-rows file and compares their status, and fails if modes 0 and 9 decode.
- **Files:** `tiff_workflow/compress_tiff_zip.py` (`_replaces_source`)

### LOW - rows past the 4,096th entry of an LZW table with no Clear were not seen (second check's m1)
**Issue:** libtiff 4.7's LZW table has 5,119 places (CSIZE): past the 4,096th entry it reads on, codes of 12 bits making entries no
code can name. tiffraw stopped at the 4,096th, judged the strip short of its rows and gave no answer: rows hidden after it were
rewritten in mode 8 and deleted with the backup, while the docs said LZW is read as libtiff reads it.
- **Fix:** `_LZW_ENTRIES` is 5,119 - 258 and the last run of 12 bits takes 1,025 codes; a table past its 5,119 places stops as
  libtiff stops. Checked against libtiff 4.7.2 (Pillow): 60 random strips that run past the full table decode alike, and at the
  5,119th place both stop at the same byte. `tiffgen.lzw(past_full=True)` writes such a strip for the tests.
- **Files:** `tiff_workflow/tiffraw.py` (`_LZW_RUNS`, `_LZW_ENTRIES`, `_lzw_steps`), `tests/tiffgen.py`

### LOW - "smaller than its strip (and than 4 KiB)" said less than the rule lets through (second check's m2)
**Issue:** `hides()` passes an excess that is no whole number of rows or channels when it is smaller than `max(size, 4096)`; the
docs read as smaller than both.
- **Fix:** "smaller than its strip, or than 4 KiB where the strip is smaller", in CHANGELOG, known_issues, README_compress and
  `page_fits`' docstring.
- **Files:** docs, `tiff_workflow/tiffraw.py`

### HIGH - compress modes 2 and 5 wrote over the photo without decoding it (check's B1)
**Issue:** the round decoded in mode 8 only. Mode 2 with `--output-dir` on its own input folder and mode 5 on a TIFF inside
`ZIP\` also write over the photo, with no copy kept: a file whose LZW strip hides rows was `OK (LZW -> ZIP)`, its rows in no
file any more, and the docs said modes 0-7 and 9 keep the original. Not new (every version did it), but the round's promise
was false.
- **Fix:** `_replaces_source(mode, write_dst, final_dst, src)`, the one rule of an output that takes its source's place (in place,
  or modes 1-7 onto the source itself), asked before the write for the decode (`_decodes`: mode 8 or that rule, the dry run too)
  and after it for `replaces_source`. The docs say "where the copy is written elsewhere and the original stays".
- **Files:** `tiff_workflow/compress_tiff_zip.py` (`_replaces_source`, `_decodes`, `_compress_job`), docs

### LOW - a code nobody can read past a strip's rows: no answer, and the second witness refused a photo libtiff reads (check's m2)
**Issue:** the decoders refused a whole strip at its first bad code. libtiff decodes the rows its page says and stops, so a
bad code after them (a real VueScan scan of the owner's, strip 836) is never met: the padded conversion refused such a photo
(`FAILED ... an LZW code that is not in its table yet`), and page_fits gave no answer, so rows hidden before such a code went
unseen.
- **Fix:** `_lzw_length` returns the length up to the bad code and why it stopped; `_lzw_bytes` yields the bytes before it, then
  raises. page_fits judges that length (a strip that stops inside its rows gives no answer: nobody reads it); `samples_of` ends
  a strip there when the code lies past its rows, and calls it damage inside them. Codes are checked only where the fast path
  fails (`_lzw_valid`).
- **Files:** `tiff_workflow/tiffraw.py` (`_lzw_steps`, `_lzw_valid`, `_lzw_length`, `_lzw_bytes`, `_decoded_length`,
  `_PageReader.stored`, `zero_past`, `samples_of`, `_up_to_a_bad_code`)

### LOW - the shapes that still hide rows were not named (check's m1)
**Issue:** the docs listed a tile's padding, JPEG and the old-style LZW as what is not seen; three more shapes pass, also on
dev25 for uncompressed strips: the last strip holding a whole strip, an excess that is no whole number of rows and smaller than
its strip, and fewer than 512 bytes; and an excess of zeros is taken for padding.
- **Fix:** CHANGELOG, known_issues, README_compress and the docstrings name them all; tests pin each (`test_the_limits_the_docs_name`).
  The rules are as they were (the owner's call).
- **Files:** docs, `tiff_workflow/tiffraw.py` (`page_fits`' docstring)

### LOW - Delete OLD_TIFFs decoded every LZW backup with no line on the screen (check's m3)
**Issue:** 4 pairs of a real 61.5 MiB LZW scan: 22 s with nothing printed (5 s before the round).
- **Fix:** `_purge_verify` says how much of the backups is LZW or PackBits before it starts (`_purge_decode_note`), and a line every
  25 pairs or 30 seconds: `25/120 pairs compared in 2m -- about 8m left`.
- **Files:** `tiff_workflow/wizard.py` (`_purge_verify`, `_purge_decode_note`)

### MEDIUM - rows hidden in an LZW or PackBits strip were still rewritten, and Delete OLD_TIFFs let the backup go (m1)
**Issue:** round 58's `page_fits` measured the size of uncompressed strips only. One LZW or PackBits strip of 64 rows on a page that
says 32: `compress` wrote `OK (LZW -> ZIP)`, the copy holding 32 rows, in every mode; Delete OLD_TIFFs said `[OK]` and deleted the
backup. CHANGELOG, known_issues and the compress README said "never rewritten, at any depth". Every version.
- **Fix:** `tiffraw` decodes LZW (libtiff's: codes of 9 to 12 bits, the early change, a Clear anywhere, no End needed; the codes cut
  out by lanes of one long integer, the table grown by `list.extend` over a lazy map) and PackBits, of the standard library, and
  `page_fits(decode=True)` measures what every Deflate, LZW and PackBits strip and tile decodes to, by the rule of uncompressed strips
  (`_PageReader.hides`); uncompressed tiles are measured in every case. LZW goes at about 10 MiB of stored bytes a second in Python
  (measured on four real scans of 14 to 92 MiB, 22 MiB of memory), with the interpreter held: `tw.written_wrong(decode=)` decodes where the original does not outlive the run (compress mode 8,
  `copy-exif --compress-zip` in place, the padded conversion) and before Delete OLD_TIFFs or Restore lets a backup go; modes 0-7 and
  9 keep the original and the cheap check. Not judged: a tile's padding (ImageMagick itself leaves the rows of the tile before there),
  JPEG, the old-style LZW. The second witness of the padded conversion (`compare_samples`) reads LZW and PackBits originals with the
  same decoders, each strip as libtiff reads it: WinPhoto left 5 and 6 bytes more in two of 3,859 strips of a real scan, which the
  rule of page_fits calls no samples (read as Deflate is, the file was damaged). Measured against imagecodecs on random strips and every LZW strip of the fixtures; over 18,206 TIFFs of the owner's
  library no answer changed.
- **Files:** `tiff_workflow/tiffraw.py` (`_lzw_*`, `_packbits_*`, `_decoded*`, `page_fits`, `_PageReader.fit`, `stored`, `pieces`,
  `hides`, `zero_past`, `prepare`, `samples_of`, `compare_samples`), `common.py` (`written_wrong`), `compress_tiff_zip.py`
  (`_decodes`), `copy_exif_to_tiff.py` (`_zip_staged`)

### LOW - three kinds of whole files were called unfit (m2)
**Issue:** `prepare` called unfit an RGB page that gives four BitsPerSample values for three samples, strips padded to 4 KiB (when the
row divides 4096), and a table of strips with a 5th entry for 4 strips: libtiff reads each whole. A refusal, never a loss.
- **Fix:** a longer BitsPerSample is read as libtiff reads it (the first values), and its strips must then hold that many samples:
  measured where the bytes are (uncompressed here, the others decoded), not measured it is unfit as before; an excess of bytes that
  are all 0 is padding (`zero_past`); entries past the strips a page has are nothing where they have no bytes or repeat one of its
  strips (`extra_strips`). Their counterparts that hide samples are still unfit.
- **Files:** `tiff_workflow/tiffraw.py` (`prepare`, `extra_strips`, `strips`, `fit`)

### LOW - the preset's report called a file this run set aside "set aside by an earlier run" (m3)
**Issue:** the sweep beside the photos set a file aside, and the conversion's sweep, a moment later in the same run, counted it among
the `.leftover` files of earlier runs.
- **Fix:** the two sweeps of a conversion are one run (`sweep_id`), and `tw.sweep_leftovers` does not count a `.leftover` that carries
  its own run's id.
- **Files:** `tiff_workflow/common.py` (`sweep_leftovers`), `wizard.py` (`_sweep_beside_photos`, `_sweep_before_conversion`,
  `_compress_padded_files`, `run_diagnose_tiffs`, `_run_diagnose_journal`)

## v3.4.0-dev25 - Audit round 58: the four minors of round 57's check

Tests: `tests/test_audit_round58.py`.

### MEDIUM - compress and copy-exif rewrote a page whose header does not fit its samples, and Delete OLD_TIFFs let the backup go (m2)
**Issue:** the fit check of round 57 was the padded conversion's alone. `compress` (every mode) and `copy-exif --compress-zip` wrote
an 8-bit gray page whose one strip holds 64 rows while the page says 32 on ImageMagick's word, which goes by the header: `OK
(Uncompressed -> ZIP)`, the copy holding 32 rows. In mode 8 the other 32 were in no file any more; in mode 0 they were in the backup,
and Delete OLD_TIFFs compared the two through ImageMagick, called them the same and deleted it. Older than 3.4.0-dev22.
- **Fix:** `tiffraw.page_fits(path, pages)` asks `_PageReader.prepare` -- the check of sample_scan's `unfit` -- of every page at its own
  depth (rows of 1 to 7 bits rounded up to a byte, as libtiff counts them); a page whose samples it cannot place gives no answer.
  `tw.written_wrong` asks it (never for a thumbnail: its picture is the one every reader shows), so every writer refuses such a file
  before writing, the dry run says so, and Delete OLD_TIFFs and Restore keep the backup (`WRONG_COPY`). Read over 18,206 TIFFs of
  the owner's library and the 160 fixtures: none is unfit.
- **Files:** `tiff_workflow/tiffraw.py` (`page_fits`, `_PageReader.fit`, `prepare`, `strips`), `common.py` (`written_wrong`)

### LOW - a ZIP larger than the photo dropped the 8-bit copy of a photo that was gone (m1)
**Issue:** `_finalize_padded` asked whether the photo was still the one converted only for a smaller ZIP. With a larger one it
printed `OK`, then `SKIPPED (ZIP larger than original)`, and deleted the 8-bit file: a photo another program had deleted in that
instant lost its only whole copy (owner's decision 42). Older than round 56.
- **Fix:** the photo is asked before the OK line, for every size: gone or unreadable, the 8-bit file stays and is named; changed, it
  goes, the photo stays, and the file is a failure of the run.
- **Files:** `tiff_workflow/wizard.py` (`_finalize_padded`)

### LOW - what the sweep removed or set aside was on the screen only (m3)
**Issue:** a Diagnose preset that converts sweeps beside the photos (round 57), and its report -- the only record of an unattended
run -- did not say what was deleted, nor that a file another exiftool left was set aside as a photo's possible only whole copy. The
line said "next to the files this run writes" of photos the run did not write.
- **Fix:** `_sweep_logger` puts the lines of both sweeps in the report too (`Swept before the conversion ...`, a warning as
  `WARNING: ...`); `tw.report_swept(..., where=)`: `next to the photos Diagnose found`. The backends' lines are as they were.
- **Files:** `tiff_workflow/wizard.py` (`_sweep_logger`, `_sweep_beside_photos`, `_sweep_before_conversion`,
  `_compress_padded_files`, `_run_diagnose_journal`), `common.py` (`report_swept`)

### LOW - known_issues' filter missed an unfit first page (m4)
**Issue:** the exiftool filter of the newest entry read `IFD1` and named only the later pages.
- **Fix:** the entry says to write `IFD0` for the first page and gives that line; tested in `cmd` on a hostile path.
- **Files:** `docs/known_issues.md`

## v3.4.0-dev24 - Audit round 57: the three minors of round 56's check

Tests: `tests/test_audit_round57.py`.

### MEDIUM - an 8-bit page whose header does not fit its samples was rewritten on ImageMagick's word (m1)
**Issue:** `tiffraw.sample_scan` called every page that is not 16-bit `other` before its fit check ran. Beside a padded 16-bit page,
an 8-bit page that said gray with one sample and stored three (BitsPerSample with three values) was converted: ImageMagick goes
by the header and wrote the first third of the bytes of each strip, the original went to `OLD_PADDED\`, and the line said
`Compared by ImageMagick alone: page 1 (...)`. One with SamplesPerPixel 1 for RGB, or none, was written whole and then refused
(`layout_changed`): safe, but not "prove first". As a marked, smaller thumbnail 3.4.0-dev22 and before converted it the same way.
- **Fix:** `_PageReader.fit_eight` runs the fit check (`prepare`) on an 8-bit unsigned page too. In a file with a 16-bit page,
  `sample_scan` calls such a page `unfit` (and a strip of it outside the file damage); `_prove_padded` refuses `unfit` at any depth
  right after the scan, before ImageMagick reads the file. A file of 8 bits is not asked: Diagnose says `8-bit` of it, as before.
- **Files:** `tiff_workflow/tiffraw.py` (`sample_scan`, `_PageReader.fit_eight`), `wizard.py` (`_prove_padded`)

### MEDIUM - a photo deleted in the instant of the landing lost its 8-bit copy, and the line said "original preserved" (m2)
**Issue:** where the hard link, the rename into `OLD_PADDED\` (no hard links), the read-only probe or the `OLD_PADDED` folder
failed because another program had just deleted the photo, the landing deleted the 8-bit file and said `original preserved`:
the folder was empty. Owner's decision 42 (`_KeptCopy`) keeps that file. A photo deleted while its 8-bit file was checked failed
a gate, rightly, and its line said `original preserved` as well.
- **Fix:** `_not_landed_why` asks `_photo_changed` again at each of those failures (also when the file cannot be brought from a
  named temp folder, and on a failed EXIF/History copy): gone or unreadable, the 8-bit file stays and is named; changed, it goes and
  the photo stays. `_padded_outcome` takes what to say of the photo: `the photo is not there any more` / `cannot be read now`.
- **Files:** `tiff_workflow/wizard.py` (`_not_landed_why`, `_land_padded_conversion`, `_finalize_padded`, `_padded_outcome`)

### LOW - a killed run's 8-bit file stayed beside the photos for good (m3)
**Issue:** the conversion swept only beside the photos it converted. After a kill, the next run converted the photo (its leftover
was "too recent"), and from then on no run looked beside it: an 8-bit `.tif` with a temp name, which other programs show and
jxl-photo would encode. Diagnose listed the first one.
- **Fix:** `_sweep_beside_photos`: a Diagnose preset that converts, also with nothing padded, and the menu's conversion sweep
  beside every photo Diagnose found in a folder that holds such a file, with `tw.sweep_leftovers`' six conditions as they are.
  Diagnose names each file it leaves out.
- **Files:** `tiff_workflow/wizard.py` (`_diagnose_targets`, `_sweep_beside_photos`, `run_diagnose_tiffs`, `_run_diagnose_journal`),
  `docs/README_convert_tiff_py.md`

## v3.4.0-dev23 - Audit round 56: the padded conversion proves every page first

Tests: `tests/test_audit_round56.py`; section C21 of `tools/real_photo_battery.py`. (F7 and F8 of the padded design, m6 of
round 54.) The leftovers of round 55b (its checker's m1 to m5) come last.

### HIGH - ImageMagick wrote the 8-bit file of a padded photo and was its only witness
**Issue:** what ImageMagick reads wrong it reads wrong on both sides, and every compare says 0: rounds 54 and 55 found four kinds
of file it wrote wrong that way, one after the other, and a list of the known ones is no proof that there is no fifth.
- **Fix:** `tiffraw.compare_samples` reads the WRITTEN file and the source itself, after ImageMagick's compare of every page
  pair, which stays: a 16-bit sample must be 257 times the 8-bit one, an 8-bit one the same, with the predictor undone, planar or not,
  MinIsWhite turned around. One difference is `FAILED: the 8-bit file does not hold the samples of the original`, and so is a page of the new file that cannot be read.
- **Only ImageMagick still compares** pages stored as LZW, PackBits, JPEG or tiles, Deflate with FillOrder 2 or another predictor, samples
  of several depths, and palette, Lab and YCbCr pages (only 8-bit ones reach this point). The line names them.
- **Measured:** 12,000 random files of known samples from two writers (1 to 3 pages, gray, RGB and CMYK with 0 to 2 extra channels, six
  storages, strips in any order, shared, longer than their rows), through whole conversions: 6,196 converted, every sample right for two
  readers that are not ImageMagick, none of the files 3.4.0-dev22 converted refused, and 1,805 converted that it refused. For 45 MP it takes 0.3 s more than 3.4.0-dev22, 7.5 s when the file is stored with the predictor.
- **Files:** `tiff_workflow/tiffraw.py` (`compare_samples`), `wizard.py` (`_second_witness`)

### MEDIUM - an old verdict cost a whole conversion, and a scan with all pages padded was refused (F7)
**Issue:** the conversion wrote the 8-bit file and let the last gate find that the photo holds real 16-bit data: 28 s and 127 MB
for 45 MP. And it refused any file whose extra pages are no thumbnails, because nothing looked at them.
- **Fix:** `_prove_padded`, before anything is written: `sample_scan` must prove every 16-bit page padded, ImageMagick settles
  only a `candidate` or an `unread` page, and a page that does not fit its samples refuses the file. The question about the
  number of pages is gone (`_tiff_extra_pages_are_thumbnails`). In its place: the scan, the strict reading of the directories,
  exiftool and ImageMagick must count the same pages, so a file whose second directory is broken stays refused.

### MEDIUM - the 8-bit file went through %TEMP%, and a refused one could stay on the photo's drive (m6 of round 54)
**Issue:** with no temp folder named, the file was written to the system's disk and copied to the photo's. Its checks read it through a
hard link when the folder or the name had `[ ]` or `{ }`; the refused file was deleted before that link, which was then its
last name: the whole file stayed in `X:\magick_alias_*`, and each later run said it might be a photo.
- **Fix:** it is written as a temp sibling of the photo (`tw.new_temp_sibling_path`; in a folder the user names as a staged
  file, `tw.staged_name`), the shapes `sweep_leftovers` knows, and the conversion sweeps before it starts. Nothing reads it through a link.
  `_drop_temp` deletes it, with exiftool's temp file beside it, after every refusal, error and Ctrl+C. A landing in progress is finished first
  (`_ctrl_c_held`). Diagnose leaves files of these shapes out.
- **Killed at each step** (eight, read-only or not) and at 120 random moments of real runs (720 photos): each photo whole, the
  original under its name or in `OLD_PADDED/`; 341 files left beside photos, all of a shape the sweep knows, and gone after the next
  run, all but one, which we take for the output of an ImageMagick the kill had missed. 60 real Ctrl+C: no file left.

### LOW - a photo saved again while it was converted was replaced (F8)
**Issue:** nothing compared the photo with what had been read. The new version went to `OLD_PADDED/`, and the 8-bit file of the old one took its place.
- **Fix:** `tw.source_state` before the original gets its second name and again before the rename. Changed: the photo stays and the 8-bit
  file goes. Gone, or not readable: the 8-bit file is kept and named (owner's decision 42).
- **Also:** the copy from a temp folder on another volume is compared byte by byte (its size only until now), and where no hard
  link can be made the second rename never replaces a file that appeared in the photo's place.

### LOW - a made-up file of a megabyte held Diagnose for minutes, and Ctrl+C waited for it (m1)
**Issue:** pages can share one huge strip table, or one list of 65,535 depths, and each page read it whole: 3,000 pages,
39 s; 7,000, minutes. The entry of round 55b said that what a file claims moves the work no more; that was true
of the memory only. Ctrl+C was seen when the next file ended, and the program ended when the running ones were done.
- **Fix:** a strip table is read only where it has as many entries as the page needs, and the tables and the directories of
  all pages together can have the bytes of the file (`_Room`): 0.2 s for the same files. `sample_scan` asks `stop` between two
  blocks, and `_run_pool` looks for Ctrl+C five times a second.
- **Files:** `tiff_workflow/tiffraw.py`, `wizard.py` (`_run_pool`)

### LOW - `ERROR: damaged` for a TIFF whose uncompressed strips have another size in the table than their rows (m2)
**Issue:** 3.4.0-dev22 asked for the exact size. libtiff computes the size of a page's one strip when the table says 0, too little
or more than the file holds, and reads only the rows of a strip that is longer. 3.4.0-dev21 judged and converted such files right.
- **Fix:** the same two rules (`_PageReader.strips`), for uncompressed strips only. Where what is too much (512 bytes at least) is exactly
  more rows or more samples per pixel, or more than the rows themselves, the page does not fit its samples. Several strips with one that is too short, and
  a Deflate strip of another size, stay errors: libtiff refuses the first too.

### LOW - a page whose header does not fit its samples was judged by ImageMagick (m4)
**Issue:** without SamplesPerPixel, or with another number of strips or depths than it needs, the page went to
ImageMagick, which goes by the same header: a planar RGB photo without the tag was read as its red
channel, and was `PADDED` when that one was, whatever the others held. The conversion refused it (`layout_changed`).
- **Fix:** a verdict of its own, `unfit`: `not judged: page 0 does not fit its samples: ...`, never offered, ImageMagick not
  asked. A gray page without the tag fits (TIFF 6.0 asks for none).
- **Also:** tests for the two lines nothing pinned (m5: a page ImageMagick cannot read is an error; the number of the cache
  format), and the conversion's SKIPPED line no longer says that Diagnose looked at page 0 only (m3).

## v3.4.0-dev22 - Audit round 55b: Diagnose reads the samples itself, every page of them

Tests: `tests/test_audit_round55b.py`. (F4 to F6 and F10 of the padded design.)

### MEDIUM - Diagnose called files padded that are not, and offered them for conversion
**Issue:** it asked ImageMagick about page 0 alone, with its alpha on. "Padded" were: a file with a
padded page 0 in front of a preview or an infrared page that holds real 16-bit data, real colour under alpha 0, a signed page, and a
real 16-bit gray photo with an opaque alpha that is stored planar, of which ImageMagick reads the alpha. Since
3.4.0-dev20 the conversion refuses them all; before, it did not ([known_issues.md](known_issues.md)).
- **Fix:** `tiffraw.sample_scan` reads the strips itself and compares the two bytes of every sample of every 16-bit page:
  `real`, `padded`, `lowzero` (v * 256) are proven; a page with the predictor whose differences could all be
  padded is a `candidate`, LZW, PackBits, tiles and subsampled YCbCr are `unread`. Only these two go to ImageMagick, one page, one
  decode, the plain name of the file, colour and extra samples apart (`_page_is_padded`, round 54's). `_file_verdict`
  makes the file's verdict of its pages: `padded` is offered, `partly`, `refused`, `real`, `other` are not.
- **Refused:** a file whose samples are padded but that `_unproven_page` (the conversion's own question) refuses: it is
  the write that is wrong, and no test of the samples can see that. Diagnose says why.
- **Damage** is an error, never a verdict and never cached: a strip that does not inflate, has another size than its page
  says or lies outside the file. What a file claims does not move the memory: the strip tables are streamed,
  and strips that share their bytes are `unread`.
- **Measured** against tifffile: every page of the 160 real TIFFs, and 512,339 pages of 320,000 random files of known
  samples (strips and tiles, five compressions, the predictor, II and MM, BigTIFF, planar, 1 to 7 samples, FillOrder 2): no wrong
  verdict. 8,000 files with a few bytes changed or cut: no real page was called padded.
- **Files:** `tiff_workflow/tiffraw.py` (`sample_scan`), `wizard.py` (`_file_verdict`, `_diagnose_file`, `_page_by_magick`;
  `_is_real_16bit` is gone)

### LOW - what a check cost: 2 to 6 GB, seconds, a link or a copy of the photo, and the size of every file first
**Issue:** ImageMagick decoded page 0 of each photo, real ones too. With `[ ]` in the path it got another name of the file (until
3.4.0-dev17 a whole copy in `%TEMP%`). exiftool read the size of every file before the first check, and the cache was
written whole every 25 results.
- **Fix:** no tool starts for a real photo. 45 real 16-bit TIFFs, cold from an SSD, one at a time: 104.4 s, 7.3 GB read and up
  to 6.1 GB of memory in 3.4.0-dev21; 4.7 s and 0.34 GB read now, with 32 MB of memory (1.3 GB for the two LZW ones, which
  ImageMagick decodes). 17 padded copies: 47.6 s before, 16.7 s now. The sizes are not read first: the few
  ImageMagick steps reserve their memory from the size the scan read. Cache entries are version 2 (older ones are checked
  again) and the file is saved every 30 seconds, at the end and on Ctrl+C.
- **Aliases (round 52's n1):** `_magick_spec` makes one only when the NAME of the file has `[ ]` or `{ }`. 2,213 reads of files
  below 21 kinds of folder with such names, alone and nested, with their twins beside them: none opened another file.

### LOW - a wrong thumbnail of a 24- to 32-bit gray page, `OK` (round 55a's re-check, m1)
**Issue:** `written_wrong` asked its rule "more than 23 bits" first, and that rule calls a thumbnail fine. So a gray
page of 24 bits or more that is also MinIsWhite, or planar with an extra channel, got a negative or its alpha as the
thumbnail, as in 3.4.0-dev20. The photo was never touched.
- **Fix:** that rule is asked last. compress and copy-exif name the other reason of such a file now.
- **Files:** `tiff_workflow/common.py` (`_page_written_wrong`)

### LOW - Restore called a wrong copy "not the compressed copy" (round 55a's checker, b)
**Issue:** Restore of an `x.tiff` whose copy is an `x.tif` that an earlier version wrote wrong put the original back, and
said `KEPT BESIDE IT: x.tif -- not the compressed copy of the restored x.tiff (WRONG_COPY ...)`. It is its copy, a wrong one.
- **Fix:** `if it is the compressed copy of the restored x.tiff, it is a wrong one (WRONG_COPY ...)`: no compare can say
  whose copy such a file is. Both files stay, as before.
- **Files:** `tiff_workflow/wizard.py` (`_move_compressed_twin_aside`)

## v3.4.0-dev21 - Audit round 55a: no backend rewrites a TIFF that ImageMagick writes wrong

The faults round 54's checker and coder found in the padded conversion (B2, B3, the "fourth kind"), in the
backends, and five kinds more. Tests: `tests/test_audit_round55.py`; its fixtures are written and read by
`tests/tiffgen.py` (struct and zlib): ImageMagick wrote the file and was also its only witness.

### CRITICAL - compress and copy-exif lost a planar gray photo with an extra channel
**Issue:** ImageMagick reads each channel of a planar gray page (PlanarConfiguration 2) over the one before, and
writes the last one, an alpha or an infrared, as the gray. It reads the source and the copy the same way: RMSE
0, the layout and the tags equal, `OK (Uncompressed -> ZIP)`. Mode 8 and `copy-exif --compress-zip` in place
left no other copy; after modes 0 and 9 Delete OLD_TIFFs deleted the original. Every version (v3.0.0 and v3.3.0 measured).
- **Fix:** one question for every writer, `tw.written_wrong`: the first page ImageMagick writes wrong, and the true
  reason. compress asks it where it asks `associated_alpha_rewritable`, before anything is written, in every
  mode and in a dry run: `SKIP (not rewritten - <reason>)`, or `SKIP (<compression>: not rewritten - <reason>)` for
  a `--recompress-zip` candidate. copy-exif: `OK+SKIP-ZIP (<reason>)`, the EXIF in, the strips the bytes they were.
  `_unproven_page` of the padded conversion asks it too; its own copy of the rule is gone. With
  `--generate-thumbnail` page 0 alone is rewritten, and page 0 alone is asked.
- **Files:** `tiff_workflow/common.py` (`written_wrong`), `tiffraw.py` (`page_numbers`), `compress_tiff_zip.py`
  (`_compress_job`), `copy_exif_to_tiff.py` (`_zip_staged`), `wizard.py` (`_unproven_page`)

### HIGH - a gray page with 0 = white came out as a negative
**Issue:** ImageMagick writes MinIsWhite as MinIsBlack and turns the values around only where the page has ONE
sample, of 1, 8 or 16 bits, and is not marked planar. With an extra channel, marked planar, or at 2, 4, 10, 12 and
14 bits (found in this round) it writes the values as they were: a negative, no sample lost (but for the alpha at 1 and
4 bits, the next entries).
- **Fix:** the same question refuses them.

### MEDIUM - a CIELab page with one value changed, a 1-bit page with an alpha
**Issue:** found by the search of this round. Every a or b of -1 (255, or 65535) is written as 0; all other values,
of 256 and of 65,536, come back exact. A 1-bit gray page with one alpha has other pixels at the end of each row where
its width is no multiple of 4. Both `OK`.
- **Fix:** the same question refuses both kinds, as a float TIFF is refused since round 46. A thumbnail of a CIELab
  page is right but for that one step, and is made (`WrittenWrong.picture`).

### MEDIUM - compress wrote a wrong copy in the modes that compare no pixels
**Issue:** modes 1-7 check the layout, the tags and the page count, never a pixel, and modes 0 and 9 leave that to
Delete OLD_TIFFs. A palette page that is planar, or has an extra channel that is not one alpha, came out in other
colours; gray of 4 bits with an alpha got another alpha; RGB of 10 bits with an alpha other samples: `OK`. Mode 8, copy-exif
and Delete OLD_TIFFs saw it (`pixel check failed`, `PIXEL_DIFF`), so no photo was lost. Found when the search was
run through mode 1 too.
- **Fix:** the same question refuses them, in every mode.
- **Measured:** ImageMagick alone, gray, RGB, CMYK, palette and CIELab, every depth from 1 to 16 bits, 0 to 2
  extra samples, planar or not, several widths: what is changed is what the question refuses. Uncompressed YCbCr of 8 and
  16 bits becomes RGB, within two steps of 8 bits of the TIFF formula: the same picture, as before (mode 8 refuses it).
  At other depths it is not: the entry after the next.

### HIGH - whole-number samples of 24 to 31 bits came back changed (the checker's B1)
**Issue:** ImageMagick keeps a sample as a 32-bit float. At 24 bits 127 of the 16.7 million values come back 65,536
higher, at 25 a quarter of the samples change, from 28 on nearly all; its own compare says `0 (0)`. `OK` in
mode 8 and copy-exif, and Delete OLD_TIFFs deleted the original. Every version. (32 bits: the layout gate refuses
them since round 37, as an ERROR.) The first version of this round said that 24 bits were refused: not true.
- **Fix:** the same question refuses a page with more than 23 bits per sample (`_EXACT_BITS`), 32 included, unless it
  is floating-point, which has its own refusal. A thumbnail of one is right, and is made.
- **Measured:** every value of 22 and of 23 bits, in every channel of gray, RGB and CMYK, with and without an
  alpha: exact. Random files of every colour at every depth from 16 to 32.

### MEDIUM - compress wrote wrong colours of YCbCr at an odd depth (the checker's a)
**Issue:** YCbCr that is not JPEG-compressed, at another depth than 8 or 16 bits, becomes RGB, and a value outside the RGB
range wraps around: a near-white pixel's blue of 255 became 0. `OK` in modes 0-7 and 9; mode 8 and copy-exif refused it.
- **Fix:** the same question refuses it. ImageMagick READS these right: the thumbnails are made.

### CRITICAL - Delete OLD_TIFFs deleted the original of such a copy
**Issue:** `_compare_tiff_metadata` compares through ImageMagick: `IDENTICAL`.
- **Fix:** it asks `written_wrong` of the BACKUP before any compare (`_wrong_copy_refusal`): `WRONG_COPY (<reason>)`,
  kept, whatever the copy looks like, unless the two files have the same bytes. Restore keeps both
  (`KEPT (both files; WRONG_COPY ...)`): putting the original back would lose an edit nothing here can see. It no longer says
  that an old negative which lost a tag "was also edited" (round 54's n3). Any page of the backup counts, a preview too.

### HIGH - a read that failed counted as "nothing wrong" (round 54's p1)
**Issue:** `except (TiffRawError, OSError): pass` in `_unproven_page`: one failed read, the next ones good, and a real
16-bit photo was converted to its alpha.
- **Fix:** refused there, in compress, copy-exif, thumbnails (`ERROR (cannot be opened)` or `ERROR (the pages cannot be
  read)`) and in the purge.
- **A file only `tiffraw.read_structure` refuses** -- a tag given twice, a type of Exif 3, a value outside the file --
  is not one that cannot be read: `page_numbers` reads the five tags the question needs and judges nothing else.
  compress always ended such a file with `ERROR (metadata not carried: the tags cannot be read ...)`, and still does;
  copy-exif compresses some of them with the picture exact, and still does.
- **The reader on damaged files** (the fix pass, the checker's c): an IFD cut inside its last pointer is read, as
  ImageMagick does, and ends the chain (it was left out without a word: `thumbnails --page all` then made the
  wrong picture of that page); more than 65,535 pages are refused, not cut; of a tag only the first 16 values are kept
  (a made-up file of 1.6 MB took over 100 GB of memory).

### MEDIUM - thumbnails showed the alpha, or a negative
**Issue:** the JPEG of a planar gray photo with an opaque alpha was blank white, `OK`.
- **Fix:** `SKIP (no thumbnail: <reason>)`, for the page or pages asked for; also in a dry run.

### MEDIUM - copy-exif never checked the size and the metadata of its ZIP (round 53's m1)
**Issue:** the pixel compare calls a cut of a flat border identical, and sees no tag; the ZIP replaces the TIFF.
- **Fix:** `tw.tiff_metadata_diff` before the pixel gate, as in compress: `ERROR (metadata not carried: ...)`. A TIFF with a tag
  tiffraw cannot parse cannot be checked: its page sizes are, and the line says `OK+ZIP [tags not checked: ...]`
  (round 60: such a file gets no ZIP, `OK+SKIP-ZIP (the tags cannot be read: ...)`).
- **Two values that are no loss** (the fix pass, the checker's B2: the new check refused files that were
  compressed before; `_follows_the_tiff`, for compress, Delete OLD_TIFFs and Restore too). In a path with a `%` the Photoshop block goes through
  ImageMagick, which sets the resolution in it, and its display unit, to the TIFF's own -- which copy-exif just made the
  JPEG's: `Photoshop:XResolution: 240 -> 300`. Accepted when the new value is the source's own tag 282 or 283, in
  pixels per inch. And an XMP `Flash` with nothing in it comes back from exiftool with every field 0. Any other
  new value, and any other difference next to it, is refused.

### LOW - reasons that were missing or not true
- copy-exif on a read-only TIFF, or one another program holds open, said only `ERROR (exiftool EXIF)`; with
  `--output-dir` it added `it is not there any more`, of the copy it had removed itself. `tw.write_problem` says why, and is
  asked before the copy goes (round 53's m2, round 54's m5).
- `REAL_16BIT` also labelled an 8-bit copy that was only edited, or a check that could not run: `COPY_IN_8_BITS` now
  (round 54's m4). Restore calls what could not be checked by its name, never "edited" (`_is_unchecked`).

### LOW - thumbnails --remove measured a file that could be swapped (round 53's r4)
**Issue:** a photo `a[1]_thumb.tif` taken away in the milliseconds before ImageMagick opened it: the twin was measured and
the photo, back again, deleted.
- **Fix:** the file is held open while ImageMagick runs; Windows then refuses to move it.

## v3.4.0-dev20 - Audit round 54: the padded conversion proves every sample

The first of the three rounds of `261212_padded_detection_design.md` (its findings F1-F3; detection
is round 55, the conversion's order and staging round 56). Tests: `tests/test_audit_round54.py`.

### HIGH - the padded conversion rounded real 16-bit data to 8 bits (F1, F2, F3)
**Issue:** `_padded_pixels_status`, the gate that lets the 8-bit file replace the photo, ran one
`magick compare -metric AE` on page 0 with its alpha on. Three things it cannot see: the colour under
alpha 0 (the compare weighs colour by alpha), any page but the first (a REDUCEDIMAGE page of 16 bits is
let through by `_tiff_extra_pages_are_thumbnails` and was never looked at), and a signed sample (magick
reads int16 moved by half the range, and calls the int8 copy of an int16 page the same). All three
landed with `pixel-identical` in the History. The original went to `OLD_PADDED\`.
- **Fix:** every page pair is compared; a page with more samples than its colour (gray 1, RGB 3, CMYK 4:
  `_has_extra_samples`) twice, the colour with
  the alpha off (an infrared channel counts there) and the alpha alone (`_same_page_samples`,
  `_compare_samples`). The sizes of the two images come from the same command, and the figure decides,
  never the exit code. The images are read through `tw.magick_input`: no `[n]` after a name, no alias.
- **Measured:** one sample moved by 1 of 65,535, channel by channel, under alpha 0 and elsewhere, in
  gray, RGB and CMYK with no, one and two extra samples: all seen (seventeen layouts, five of them planar, in the tests). Until the
  fix pass this was not true of gray with two: the code took a page of 3 samples for RGB and never
  compared its alpha (the checker's B1; 59,400 of 60,000 samples of a real 16-bit alpha rounded, a file dev19 refused). Premultiplied alpha and Lab cannot be
  judged that way (the round trip of a padded page is not 0), YCbCr is decoded to another representation.
  `_unproven_page` is the closed list of what can be judged; anything else is refused before a write
  (`samples_not_judged`), and a file without a 16-bit page too (`not_16bit`: a stale verdict;
  dev19 rewrote an 8-bit file, and cut a uint32 one to 8 bits).

### CRITICAL - a planar gray page with an extra sample lost its picture (the checker's B3)
**Issue:** ImageMagick reads a gray page stored one channel after the other (PlanarConfiguration 2) wrong
when it has an alpha or another extra sample: each channel overwrites the one before, and the last one is
written as the gray. It reads source and copy the same way, so every compare said 0, the purge's proof too.
Diagnose looked at the alpha and called a real 16-bit photo padded: `OK`, and the 8-bit file was blank white.
The original went to `OLD_PADDED\`; a backup in `OLD_TIFFs\` was deleted by Delete OLD_TIFFs. Every version
before did it.
- **Fix:** `_unproven_page` refuses such a page, at any depth and on any page, MinIsWhite or not, before a write
  (`SKIPPED: page 0 is gray ... stored one channel after the other (PlanarConfiguration 2): ImageMagick writes
  only the last channel, not the picture`); Delete OLD_TIFFs and Restore keep both files of an old pair.
- **Measured:** every layout the list accepts, through the conversion, the written file compared with the
  source's numbers by two readers that are not ImageMagick (tifffile, and the raw strips): gray, MinIsWhite,
  RGB and CMYK, planar or not, 0 to 3 extra samples of every kind, strips and tiles, none/LZW/ZIP/PackBits,
  predictor, II/MM, FillOrder, 32,640 files; and 4,824 more with odd contents, odd tags and a second page of
  every colour. 2,716 files are converted, and none changed a sample; the others are refused. (Trying one
  channel marked planar as well gave one more kind, refused since: the next entry.)
- **Not fixed here:** `compress` and `copy-exif --compress-zip` lose the picture the same way, at 8 and 16 bits,
  in the published v3.3.0 too (known_issues.md, the first entry).

### HIGH - a MinIsWhite gray page with an extra sample came out as a negative (the checker's B2)
**Issue:** ImageMagick writes a MinIsWhite page as MinIsBlack. With one sample it turns the values around
too; with an alpha, an infrared or any other extra sample it keeps them, and the picture is a negative.
It reads both files the same, so no compare sees it, and Delete OLD_TIFFs let the original go. Every
version before did it. No sample is lost: the tag back to 0 gives the picture back.
- **One kind more,** found in the second fix pass: MinIsWhite with ONE sample, marked
  PlanarConfiguration 2, which for one sample means nothing. ImageMagick does not turn its values around either.
- **Fix:** `_unproven_page` refuses such a page, at any depth and on any page, before a write
  (`SKIPPED: page 0 is gray with 0 = white ... which ImageMagick writes as a negative`); the purge and
  Restore, which ask the same list, keep both files of a pair an older version left. MinIsWhite with one sample, not planar,
  converts as before. `compress` and `copy-exif --compress-zip` have the same fault, at 8 and 16 bits: not
  fixed here, known_issues.md says how to find the files.

### HIGH - Delete OLD_TIFFs deleted the 16-bit original of such a copy
**Issue:** `_is_padded_copy` took "the pixels are identical and the depth went 16 -> 8" for the proof that
the 16-bit values are padded, and the pixels had been compared the same way. With a preview page rounded,
the pair went through the thumbnail rule, which compares page 0 alone. The purge never opens `OLD_PADDED\`
itself; the pair it saw is a 16-bit backup of mode 0/9 in `OLD_TIFFs\` whose copy was converted later.
- **Fix:** `_padded_copy_problems`, in the metadata gate, so every way to "IDENTICAL" passes it: each 16-bit page
  of the BACKUP, a thumbnail page too, is compared with itself reduced to 8 bits and brought back, and each
  page of the copy with the backup's reduced to 8 bits. Verdict `REAL_16BIT (...)`: kept, with the reason.
- **Restore with Overwrite** reads the same verdict. A copy that only lost the low bits is a loss
  (`_SampleLoss`, a `tw.Lost`), so the original goes back over it, as known_issues.md advises; a copy that is not the
  backup reduced to 8 bits was edited (`_SampleDoubt`): both kept. The line names everything the copy lost
  (`its copy had lost 16-bit data and metadata`; the fix pass, m3).
- **Files:** `tiff_workflow/wizard.py`.

### MEDIUM - a good photo was called "possibly corrupted" (round 53's r1)
**Issue:** `page_count_error_line` says `possibly corrupted` whenever ImageMagick gives no page count. Since
round 53 a photo refused for the length of its path or its permissions takes that way too, and the
sentence is a reason to delete it. The other messages of such a file named the step that failed
(`cannot detect compression`, `magick identify failed`, `page layout unreadable`, `size unreadable`), or
ImageMagick's `No such file or directory` for a file that is there.
- **Fix:** `tw.open_problem(path)`, the one place that says why a file cannot be opened: path too long, no
  permission or held by another program, gone, not a file. Every message above asks it. A file that opens and
  has no page count is still `possibly corrupted`.

### LOW - the length of the path as it is written (round 53's r2)
**Issue:** `_magick_opens` measured the cleaned path; ImageMagick measures what it is given.
`x\..\a[1].tif` of 260 units passed and was read as `a1.tif`. No command writes such a path.
- **Fix:** `open_problem` counts both.
- **Files:** `tiff_workflow/common.py`, the three backends, `tiff_workflow/wizard.py`.

## v3.4.0-dev19 - Audit round 53: the wrong photo read, and the leftovers of rounds 41 to 52

The last of the rounds planned in `261211_Fable_plan_audit-fixes.md` before the padded ones: round
52's checker's O1 first, then what the checkers of rounds 41 to 52 left. Tests:
`tests/test_audit_round53.py`.

### CRITICAL - compress --generate-thumbnail wrote a photo from the pixels of another one (O1)
**Issue:** ImageMagick takes a file NAME with `[ ]` or `{ }` for a pattern as soon as the argument as a
whole is not a file -- and with a page selector it never is: `a[1].tif[0]` opens `a1.tif` when that
file is there. `_write_with_thumbnail` read the photo that way, so the output of `a[1].tif` was made
from `a1.tif`; the gate read `a[1].tif[0]` too, compared `a1.tif` with a copy of itself and said
identical. `OK`, exit 0. Mode 8: the photo replaced or deleted, its pixels in no file. Modes 0/9: the
wrong picture in place, the original in `OLD_TIFFs`. Modes 1-7: a wrong copy. Every release with
embedded thumbnails (run on v3.3.0 and 3.4.0-dev18). Not reached without two such names in one folder.
- **Also there:** `pixel_identical` and `thumb_output_matches_source` (two final names with a twin each:
  "identical" for two different photos; without `--generate-thumbnail` mode 8 refused a healthy copy),
  `predictor_probe` (the sample of the twin), `generate_thumbnails` (the thumbnail of the other
  photo) and its `--remove` (the twin's size: a photo named `a[1]_thumb.tif` was deleted because
  `a1_thumb.tif` is small).
- **Measured:** 14 name pairs in 4 folders, 7 ways of naming them: the `[n]` form reads the twin, the
  plain name never does, and no folder name matters (864 reads with `[ ]`, `{ }`, `%` in folder names
  and a twin folder beside: 0 wrong). `100%dpi` / `100%%dpi` and the like: 0 wrong. A plain name IS a
  pattern again when ImageMagick cannot open it: a file that is gone, and one of 260 or 261
  characters, whose twin is two characters shorter (mode 2 wrote the twin's picture, `OK`). exiftool
  takes no name for a pattern, and ImageMagick no output name.
- **Fix:** every image a backend reads is a `tw.magick_input(path, page)`. Its text is what it was;
  `magick_run` and `magick_probe` send, for a name with pattern characters, the plain path and drop the
  other pages after the read (`( a[1].tif -delete 1--1 )`). A file that is gone or too long is refused
  (`ImageMagick cannot open ... by its name, and would open another file ...: not read`). `magick
  compare` takes no parentheses: for those names the pixel gates use the `-compare` of a `magick`
  command (`_same_pixels`), the same metric: 129 pairs (8/16-bit, gray, CMYK, Lab, palette, alpha, real
  scans) gave the same figure to the last digit. It exits 0 also for different images, so any other
  exit is a failure there.
- **Not chosen:** the wizard's hard-link alias. It writes into the root of the photos' drive or copies
  the photo to `%TEMP%`, and its clean-up was rejected once for deleting photos; the plain name needs
  no file and no clean-up. The cost is the decode of the pages that are dropped, for such names only.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/generate_thumbnails.py`.

### CRITICAL - the same wrong photo, where ImageMagick cannot open the name (the checker's B1)
**Issue:** the test for "ImageMagick can open this name", new in this round, was wrong twice. (a) It
counted the path in Python characters; Windows counts UTF-16 units, and an emoji or U+20BB7 is two. A
path of 260 units passed as 259, ImageMagick could not open it, took it for a pattern and read the
twin. (b) `presence` says "file" for a file whose permissions deny reading: the same.
`copy-exif --compress-zip` in place then wrote the twin over the photo: `OK+ZIP`, exit 0, no backup.
`thumbnails --remove` deleted a photo `a[b]_thumb.tif` because the twin is small; `thumbnails` and mode
2 wrote the twin's picture. Every version before did it, with plain letters too at 260 and 261.
- **Fix:** the path is counted with `path_units`, and the file is opened for reading right before
  ImageMagick starts (`_magick_opens`). `open()` asks Windows what ImageMagick will ask, so it also
  answers for a file another program holds, whatever the reason. Only names with `[ ]` or `{ }` are
  asked: for every other name nothing is called.
- **Also there:** the three lengths of compress's plan (260 units passed the guard, and the write
  failed later) and the length at which the wizard writes the folder list to a file. The wizard's page
  count, its page list and the padded conversion's read gave ImageMagick the plain name of a file that
  may be gone: they go through `tw.magick_input` too (`_magick_plain`). Its hard-link alias was never
  affected: the alias has no pattern characters, so a photo that cannot be read is a failure.
- **Measured:** 7 kinds of name (kanji, emoji, U+20BB7, a decomposed accent, a lone surrogate) at 255 to
  263 units, read whole and by page: the wrong photo 8 times before, never now. Which permissions do it: a
  denial that takes Synchronize (`icacls /deny user:(R)`, `(GR)`, `(F)`); with only the data denied
  ImageMagick fails by itself.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/wizard.py`.

### LOW - what `move_file_replacing` promises
**Issue:** its docstring said there is never a moment with nothing at the destination, and a test asked
that of a second thread: under load it failed now and then. In 4,421 kills the checker always found a
whole photo, the newest one swapped in; but while the rename runs another program can be told, for some
milliseconds, that the name is not there.
- **Fix:** the sentence, and the tests: the old photo stays until the one call that replaces it, a
  failed call leaves both files, and a real kill leaves a whole photo.
- **Files:** `tiff_workflow/common.py`, `tests/test_round28_backends.py`.

### LOW - no gate of a rewrite compared the size of a page
**Issue:** `magick compare` repeats the edge of the smaller picture, so it answers RMSE 0, exit 0 for a
picture and its own cut where the part cut off repeats the edge (a flat border), and the metadata gate left width and height out as "structural". With a twin of another size the wrong photo
passed all the same.
- **Fix:** `tiff_metadata_diff` compares width and height, page by page.
- **Files:** `tiff_workflow/common.py`.

### LOW - thumbnails --remove judged a file by its first page (round 41's m1)
**Fix:** by the largest page. A TIFF named `*_thumb.tif` with a small first page is kept when a larger
one follows. **Files:** `tiff_workflow/generate_thumbnails.py`.

### LOW - the metadata gates: an empty reading, a hand-made ColorSpace, two added version tags
**Issue:** four leftovers of rounds 47 to 49. (a) An exiftool answer with no tag for a file (`[{}]`)
was read as a file without tags: empty for the SOURCE, the gate found nothing lost. (b) Delete
OLD_TIFFs ignored an added `ColorSpace`, `ComponentsConfiguration` or `ExifVersion` whatever it
held, so a ColorSpace set by hand let the backup go. (c) exiftool gives a GPS or Interoperability
directory it rebuilds a version tag (`GPSVersionID` 2.3.0.0, `InteropVersion` 0100); the copy had a
tag its source did not, and Delete OLD_TIFFs kept the backup for ever. (d) The 33723 ImageMagick makes
from the IPTC of a Photoshop block was deleted on page 0 only (round 47); on a later page it stayed.
- **Fix:** (a) `metadata_readings` raises on an answer without a key besides `SourceFile`, and every gate
  refuses. (b) only the values the writers give are ignored (`WRITER_INVENTED_VALUES`,
  `invented_value`). (c) `DIRECTORY_VERSION_TAGS`, deleted in the copy where the source lacks them;
  the purge does not ignore them, so the backups of copies made before stay. (d)
  `photoshop_iptc_copy_deletion` does it for every page whose block came through.
- **Left:** a Photoshop block on a later page ONLY, none on page 0: its IPTC is still written to page 0
  and that page's block changed. No real file like that is known.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`.

### LOW - mode 8 and `--delete-source`: what was not said (B-9), and the read-only attribute (Q20)
**Issue:** the log said `DeleteSource: ON` in modes that ignore it. A `.tiff` whose `.tif` was there
before the run (an earlier run could not delete it, or it is another photo) was `SKIP (exists)` at
every run, for ever, with no word that it stays. `RESTORE FAILED` ended in the path alone where a
folder had the photo's name. And a read-only `.tiff` gave a writable `.tif` in mode 8.
- **Fix:** `ignored (mode 8 only)` and a WARN; one NOTE that names them (nothing is deleted: no check
  proves that the `.tif` is their copy); the reason; the attribute, as in modes 0/9.
- **Files:** `tiff_workflow/compress_tiff_zip.py`.

### LOW - messages (F-7, F-8, rounds 41 to 52)
- The menu described modes 0 and 8 as "next to each file" and mode 4 as "parent folders renamed"; mode
  8's three questions said three different things. One sentence now (`_MODE_8_DOES`).
- The command lines on the screen had no quotes: a path with a space could not be pasted
  (`_shown_command`; what runs is the list, as before).
- A dry run says the SKIP of a float TIFF (round 46) and names the staging folder (round 52's n2).
- Restore: "also edited" of a copy whose tags could not be read (round 44's n2); a photo of its own whose
  name looks like a dated backup (its m2); a verdict could not be copied (its n1).
- `tools/move_old_backups.py`: `\\?\E:\lib` against `E:\lib` read as another drive (round 41's m2), and
  one sentence for three cases (its m4).
- The clean-up keeps the `_exiftool_tmp` of a copy it keeps; one list was shared by every `Swept`
  (round 49's m6, m5). The NOTE of an alias folder names what is in it (round 52's n5).
- **Files:** `tiff_workflow/wizard.py`, `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/common.py`,
  `tools/move_old_backups.py`.

## v3.4.0-dev18 - Audit round 52: the wizard's aliases, relative folders, exclude folders

The twelfth round of the fixes for the audit of 2026-12-10, from the plan
`261211_Fable_plan_audit-fixes.md`, round 52 (B-7's rest, F-2, F-4, F-5), with the padded design's
F4 and what the checkers of rounds 43, 49, 50 and 51 left for it. Every new test that is not a
guard fails on dev17 (`tests/test_audit_round52.py`).

### MEDIUM - every photo with `[ ]` in its path was copied whole to %TEMP% to be read (F4, B-7)
**Issue:** ImageMagick reads `[ ]` as a glob once a page selector `[n]` follows the path, and a glob
match wins over the file of that name. The wizard gives it an alias: a hard link in `%TEMP%`. A
hard link cannot cross volumes, so with the photos on another drive than `%TEMP%` each one was
COPIED, once per gate: Delete OLD_TIFFs, Restore's twin, Diagnose, the padded conversion. Four real
scans through Delete OLD_TIFFs wrote 495 MB to the SSD of `%TEMP%`, and 92 % of the owner's library
has `[ ]` in its paths.
- **Measured, rejected:** the `\\?\` prefix instead of an alias. With a page selector it reads the
  glob twin wherever the plain path does (`a[1].tif` with `a1.tif` next to it; `0014 [FINAL].tif`
  with `0014 F.tif`; 18 names, the twin there, gone, and the file itself gone): the `?` of the
  prefix does not turn the glob off. These reads decide whether a backup is deleted.
- **Fix:** the hard link is made on the photo's own volume: in `%TEMP%` when that is the same one,
  else in a folder of its own in the volume's ROOT (`tw.volume_root`: of the real path, so never the
  root of a `subst` letter, which is a folder of photos). The folder is hidden, has the same lock
  file as the one in `%TEMP%`, goes when the wizard ends, and what a killed wizard left is swept by
  the next wizard that reads a photo of that volume and by every backend run whose input is there.
  An alias does not end in `.tif` any more: no folder search (this toolkit's, jxl-photo's) takes it
  for a photo; ImageMagick knows a TIFF by its first bytes.
- A volume that cannot hold a hard link (tried once, on an empty file of the toolkit's own) keeps
  the copy, said once per volume and run. The copy has the bytes only, no read-only attribute (B-7;
  round 49 had fixed the delete of a read-only alias and the sweep of a dead wizard's folder).
- **`{ }` too:** `a{1,2}.tif[0]` read `a1.tif`. Such a name gets an alias as well; without one the
  wizard now gives magick a name that does not exist (it was the path with `\[`).
- **To know:** a hard link is a second name of the SAME file. Where the system cannot delete a
  read-only link without clearing its attribute (before Windows 10 1809, or not NTFS), the attribute
  of the PHOTO is cleared and set back for an instant (`tw.remove_alias_file`, since round 49).
- **Files:** `tiff_workflow/wizard.py`, `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`.

### HIGH - the clean-up of the alias folders deleted whatever was in them (round 52's checker, B1)
**Issue:** found in this round's first version, never published. `sweep_alias_folders` deleted every
regular file of a `magick_alias_*` folder, whatever its name; since round 49 in `%TEMP%`, and F4
above sent it to the root of each photo drive, at every compress and copy-exif run. A photo whose
only copy somebody had put in such a folder was deleted, exit 0, as an "old ImageMagick alias file";
with a killed wizard's lock there, whatever its age. The wizard's own end did the same through
`shutil.rmtree`, subfolders too.
- **Fix:** one function cleans, for the sweep and for the wizard's end (`tw.clear_alias_folder`), and
  deletes only what the wizard writes: `<32 hex>_<name>.alias` (a link), `<32 hex>_<name>.alias_copy`
  (a copy, in `%TEMP%` only), the two probe files and the lock while they are empty. Then `rmdir`.
  No subfolder is entered, no link followed. Anything else stays, and a NOTE names the folder at every
  run that looks there (`tw.alias_kept_note`).
- **A link that is the last name of its photo stays too**, in both places and also at the release
  after each file (`tw.is_last_name`): where the photo was deleted, saved anew by an editor or moved
  to another drive while the link existed, the link IS the photo. Moved on the same drive, the photo
  still has its name, and the link goes. The copy has a name of its own so that the two are never
  mixed up: its file is the toolkit's, not the photo's, and is always deleted.
- Versions before this one named links and copies alike (`<32 hex>_<name>.tif`), in `%TEMP%` only.
  There, with one name left, a file is a copy when it was created after its folder was; a link has
  the creation time of the photo, and stays.
- **To know:** the link count is read right before the delete, not in one step with it.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`.

### MEDIUM - a relative output or staging folder was saved as typed (F-2)
**Issue:** `flat_out` typed as mode 2's Output folder went into the preset as `--output-dir
flat_out`, next to an absolute `--input-dir`; the backend resolves it against the folder it is
started in, which for `--run-preset` in the Task Scheduler is System32.
- **Fix:** `_absolute_folder` at the answer (the row then shows the full path), for mode 2's output
  and for the Staging answer of both screens, a remembered relative one included. The Thumbnails
  output folder is relative on purpose and stays as typed.
- **A manifest** had the same hole: a relative Source or Destination was read from the folder the
  wizard was started in. It is read from the CSV's own folder, as jxl-photo's loader does (owner's
  answer Q17), and each one is said with the path it became; `..` is refused as typed, `D:photos` (a drive
  letter without the `\`) too, and the mode-2 and `;` checks see the whole path.
- **Files:** `tiff_workflow/wizard.py`.

### MEDIUM - a path as "Exclude folders" ended the wizard (F-5)
**Issue:** the answer was taken as it was. On a manifest run `_manifest_ready` let `tw.UsageError`
through: a traceback, after the value had been saved as the last run's, so Repeat ended the same
way and every later run was refused by the backend (exit 2).
- **Fix:** the backend's own check (`tw.parse_folder_names`) at the answer, also for "Only folders
  named": the review row says why and is not changed, the manifest's question is asked again. A bad
  remembered value is said and dropped. `_manifest_ready` refuses a saved one with the sentence.
- **Files:** `tiff_workflow/wizard.py`.

### LOW - Thumbnails Remove got an option its screen does not show (F-4)
**Issue:** `_review_init` looked only at the rows of the CURRENT task: Create's Exclude folders
stayed in the workflow after `b` and Remove, and `--exclude-folders` was in the command line.
- **Fix:** every key no shown row has is taken away, an edit of it too (Create's size and quality
  after a visit to Remove are the defaults again).
- **Files:** `tiff_workflow/wizard.py`.

### LOW - Ctrl+C while the backend is stopped (round 43's m2, m3)
**Issue:** the wizard printed "Stopped now." and killed after: a Ctrl+C in that print left the
backend running; so did three of them during the kill. A Ctrl+C in the print of a backend line
dropped the rest of that batch from the screen.
- **Fix:** the kill comes first, with Ctrl+C ignored until it is done; `taskkill` shares the console
  and can be stopped by the same Ctrl+C, so it is tried again and then the process is ended directly.
  A line leaves the queue only once it is printed.
- **Files:** `tiff_workflow/wizard.py`.

### LOW - what cannot land is found before the work (round 50's m4, round 51's n5)
**Issue:** with a FILE named `OLD_TIFFs`, modes 0/9 compressed each photo and then refused to land
it. A dry run said DRY, exit 0, for an output folder that cannot be made, and with `--overwrite` for
an output whose name a folder has or that another program holds open; the real run ends in an ERROR.
- **Fix:** `tw.output_folder_problem` looks (a file where the folder or one of its parents should
  be; a drive that is not there) without making anything: asked before the write and in the dry run.
  `tw.replace_problem`, dry run only: the real run tries, and the file may be free by then. A folder
  that is refused for a PERMISSION is still found only by the real run.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`.

### LOW - the rest
- Round 49's m1: an empty alias folder without a lock is swept only when it is old itself: another
  run removed a new wizard's folder between its making and its lock, and every `[ ]` path then
  failed closed until the wizard was restarted.
- Round 51's m1: compress normalises `--output-dir` once (`tw.full_path`), as copy-exif does: the
  input folder typed `E:/roll/` or `E:\roll\.` is the input folder, with its WARN.
- Round 51's n1: mode 2 says "cannot tell whether its folder is the output folder" only of a file
  that the other filters would have read.
- Round 51's n8: a junction the system cannot identify is not entered and is named (`Not searched:
  ...`); Restore answered `No OLD_TIFFs folders found` over the backups below one.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/wizard.py`.

## v3.4.0-dev17 - Audit round 51: mode 2 -- the output is, or is inside, the input

The eleventh round of the fixes for the audit of 2026-12-10, from the plan
`261211_Fable_plan_audit-fixes.md`, round 51 (A-6, F-1, F-3, F-6; owner's answers Q15, Q16, Q18
with their defaults), and two fix passes for its checker's blocking findings (B1, B2, then B3, B4
with n2 and n4: the last sections). Every new test that is not a guard fails on dev16, and each fix
pass's on the commit before it (`tests/test_audit_round51.py`, `tests/test_audit_round51_links.py`).

### MEDIUM - the input folder by another path was "another folder" (A-6)
**Issue:** `same_path` compares lower-cased TEXT. Mode 2 with `--output-dir` naming the input
folder through a junction, a `subst` letter, a mapped drive and its UNC name or an 8.3 name: each
photo's output resolved onto the photo itself, and nothing saw it. Without `--overwrite` every run
added `X_v2.tif` next to it; with it the photo was replaced through the "over an earlier output"
route -- no `zip_integrity`, no pixel gate, no `source_state`, its date the run's. The refusal
"would replace another source file of this run" compared text too.
- **Fix:** one helper, `tw.same_file(a, b)` -> "same" / "different" / "unknown": the text compare
  of the absolute paths first, then, where both exist, the volume and the file index
  (`tw.disk_id`, `os.stat` through links; a volume that gives no index is "unknown"). The plan of
  every copy mode (1-7) asks it of a destination that is there: `ERROR (the output is this file by
  another path - refused)`, or `ERROR (cannot tell whether ...)`, with and without `--overwrite`
  (owner's answer Q18: refused, never re-routed). The worker asks again at its look, before the
  route. "would replace another source file of this run" also compares the destination's disk id
  with the run's sources (`tw.another_source`, read once, only when a destination is there).
  The WARN "Mode 2 writes into the input folder itself" sees the root by another path too.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tests/test_audit_round51.py`.

### MEDIUM - mode 2 read its own output folder back (F-6)
**Issue:** the wizard's default output is `<input>\ZIP_flat`, inside the input. Every repeat
listed the earlier copies there as sources: skipped as already ZIP, but with `--overwrite` each of
them was "another source file of this run", and the repeat refused every photo (exit 1).
- **Fix:** (owner's answer Q15: the backend only; the wizard's default and the v3.2.1 golden stay)
  `_flat_output_below`: an `--output-dir` below an input root, by its segments, or -- named
  another way -- by `tw.same_file`'s ids, asked once per folder of the tree (only on the root's
  volume), is left out of the discovery with one line, `Left out N file(s) in the output folder
  ...`; a folder that cannot be compared is left out too (an ERROR since the fix pass, B2 below). The output being the root
  ITSELF keeps its WARN and its in-place route.
- **Not changed:** the auditor's "every repeat adds a `_vN` set" is `--duplicate-action Numbered`'s
  documented rule for a name already on disk, the same with an output folder outside the input
  (measured on dev16 and dev17); changing it is the owner's decision.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_audit_round51.py`.

### MEDIUM - the wizard ran mode 2 into its own input folder (F-1, F-3)
**Issue:** the review screen refused "output = input" only when the row was edited: an output set
to B for folder A, kept after `b` and folder B, ran `--input-dir B --output-dir B` -- every TIFF of
B recompressed in place with no backup, the thing the screen says it refuses. A manifest row
`"<Lib>",,2` became Destination = Source and ran the same way after a "Note".
- **Fix:** one check, `_mode2_pair_refusal(input, output)` (asking `tw.same_file`, so the wizard
  never refuses what the backend treats as another folder, nor the reverse): the row's editor;
  `_review_init`, which runs at each drawing (an edited output that is now the input goes back to
  its default, said); `d`, `s` and `r` once more (`_review_refusal`, "cannot tell" refuses); the
  manifest loader (the row's number, as jxl-photo numbers rows); `_manifest_ready` (a row without a
  Mode cell that the run's mode makes mode 2). The "Note" is gone. A compress preset saved earlier
  runs as it was saved (owner's answer Q16; the backend's in-place route has every gate and
  WARNs); a manifest preset reads the CSV through the loader and is refused.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_audit_round51.py`.

### MEDIUM - copy-exif wrote over its own TIFF through a second spelling (round 51's checker, B1)
**Issue:** copy-exif decided "another folder" by TEXT (`final_dir.lower() != src_dir.lower()`).
`--output-dir` the TIFF's own folder through a junction, a `subst` letter or a UNC name: the
destination was the TIFF itself, and with `--overwrite` the "copy" landed over it through the "over
what was seen" route -- its bytes and date changed, exit 0; with `--compress-zip --overwrite` an
uncompressed TIFF became Deflate, no verify. Without `--overwrite` it was `SKIP (exists in
OutputDir)`. Older than this round (dev16 the same), found by its checker. **v3.0.0 to v3.3.0 lost
the photo** (measured on v3.3.0): the copy onto itself failed, and the clean-up of "a partial copy"
removed the destination -- the TIFF (`ERROR (copy to OutputDir failed)`, exit 1).
- **Fix:** where the text says "another folder" and something is at the destination, copy-exif asks
  the system, `tw.output_is_source` (`tw.same_file`; the words are compress's, now in the common
  module): `ERROR (the output is this file by another path - refused)` or `ERROR (cannot tell
  whether ...)`, exit 1, with and without `--overwrite` and `--compress-zip`; the TIFF untouched.
  The same question on the ZIP's own destination (a hard link). (This entry first said that no
  other such decision leads to a write over a source. Wrong: B3 below is one.)
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tiff_workflow/compress_tiff_zip.py`, `tests/test_audit_round51.py`.

### MEDIUM - "cannot tell" left the tree out with exit 0 (round 51's checker, B2)
**Issue:** a regression of F-6 above. An output folder the system could not compare with the input
(its stat denied; a volume that gives no file index) made `_flat_output_below` leave every file of
the tree out with a WARN: "No TIFF files found", `0/0 processed`, exit 0, also in a dry run (dev16:
two ERRORs, exit 1). A run that did nothing said success -- the wizard reads exit 0 as success.
- **Fix:** those files are still left out (one of them may be this run's output), but each is
  `ERROR (cannot tell whether its folder is the output folder - left out)`, counted, exit 1, in a
  dry run too; the same for a single folder of the tree the system cannot compare. With every file
  left out that way the last line says `No TIFF file left to process ... (see the ERROR lines
  above)`.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_audit_round51.py`.

### HIGH - copy-exif replaced ANOTHER photo of the same run (round 51's checker, B3)
**Issue:** `--input-dir "A;B" --output-dir B --overwrite`, the same TIFF name in both rolls (the
cameras restart their numbering): A's copy landed over B's original as "what was at the
destination", exit 0, and B's pixels were in no file. The same with `--compress-zip`, with
`--auto-find`, and through a junction to B. compress has refused this since v3.1.0; copy-exif
compared the destination with the one TIFF being copied only. v3.3.0 does the same.
- **Fix:** the plan asks before any name is given out (`_refused_destination`), knowing every TIFF
  of the run before the first folder is processed (the photo in the way can come later in the
  list): a destination that is one of them -- by its text or, through a junction, by its disk id
  (`tw.another_source`, compress's helper, now in the common module) -- is `ERROR (would replace
  another source file of this run - refused)`, compress's words; one that cannot be compared is
  `ERROR (cannot tell whether the output is another source file of this run - refused)`; exit 1.
  Only with `--overwrite`: without it nothing is replaced (`SKIP (exists in OutputDir)`, as
  before). A refused TIFF claims no name: through a junction the roll's own photo got a `_v2` copy
  next to itself.
- **n2:** `--dry-run` said `DRY (EXIF)`, exit 0, where the real run refuses. The refusals are the
  plan's, so it prints the same ERROR lines with the same exit code -- B1's and the unreadable
  destination's too.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/common.py`,
  `tiff_workflow/compress_tiff_zip.py`, `tests/test_audit_round51_links.py`;
  `docs/known_issues.md`.

### HIGH - Delete OLD_TIFFs deleted the photo itself (round 51's checker, B4)
**Issue:** with `OLD_TIFFs` a junction to the photo's own folder, the "backup" and the copy it is
checked against are one file. A file compared with itself passes every gate: `verified OK`,
`DELETED`, and the only copy was gone. v3.3.0 does the same.
- **Fix:** `_same_as_copy` (`tw.same_file`) in `_purge_verdict`, before the sidecar branch (a
  sidecar was deleted the same way), and again right before the delete: "same" is KEPT, `this is
  the photo itself, not a second copy of it: its OLD_TIFFs folder leads back to the photo's own
  folder, or the two names are one file`; "unknown" is KEPT, `the system cannot tell whether ...`.
- **The other places that delete or replace after a comparison:** Restore with Overwrite renamed the
  photo onto itself (`OVERWRITE`, no loss): it SKIPs it with the same reason.
  `tools/move_old_backups.py` had the hole (its check compares the backup with the archive copy, not
  with the photo): the photo was copied to the backup drive and removed from the library. It now
  asks whether the "backup" is the photo (`is_the_photo`), in the plan and right before each move,
  and keeps it, exit 1. OLD_PADDED has no purge in the wizard; the padded conversion into such a
  folder names its backup `x_v2.tif` and keeps the original. compress's modes 0/9 likewise
  (`x_<date>.tif`). Mode 8's delete compares two different names in one folder.
- **n4:** both menus walked such a junction into itself down to the path limit (one photo, 63
  comparisons). `_dirs_below` lists and enters folders as `Path.rglob` did, but not one that leads
  back to a folder on its own path; a junction to another folder is entered as before.
- **Files:** `tiff_workflow/wizard.py`, `tools/move_old_backups.py`,
  `tests/test_audit_round51_links.py`; `docs/known_issues.md`.

---

## v3.4.0-dev16 - Audit round 50: the copy modes write through a temp sibling

The tenth round of the fixes for the audit of 2026-12-10, from the plan
`261211_Fable_plan_audit-fixes.md`, round 50 (E-1, E-4, A-1's no-staging variant, A-3, A-4, A-5),
round 42's checker m1, m2, m5 and m6, and round 44's m4 with its coder's open item e. Every new
test that is not a guard fails on dev15 (`tests/test_audit_round50.py`).

### HIGH - the copy modes wrote under the output's final name (E-1, E-4, A-1)
**Issue:** modes 1-7 without `--staging-dir` let ImageMagick write `ZIP\X.tif` itself, then ran
the metadata copy and the gates on it there. A run killed in between left a broken or tagless
`X.tif` that every later run skipped as `SKIP (exists)`, exit 0. Two runs into one output folder
wrote the same file and both said OK, and a run whose gate failed removed "its" output -- the
other run's file. `--overwrite` decided "an earlier output" from a second look.
- **Fix:** ONE route choice, `_write_route`: in place (the source's temp sibling, swapped after
  the gates), over an earlier output (a temp sibling, then the replacing rename only while the
  file there is the one the run saw), onto an empty place (a temp sibling, then
  `tw.move_file_to_empty`: a name taken meanwhile is `ERROR (the destination appeared during the
  run - not replaced)`, exit 1), staged (the caller lands it). The route comes from the worker's
  one look (round 42's m5). The worker lands its own temp sibling, a same-folder rename (the
  plan's P-3). `own` holds only this run's temp; nothing is written or removed under a final name
  the run did not land. A killed run leaves `ZIP\X.tif.<id>_<hex>.tif`, which the sweep removes
  after an hour (its shape was already swept).
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_backend_invariants.py`,
  `tests/test_audit_round50.py`.

### MEDIUM - `--overwrite` replaced whatever held the name (round 42's m1)
**Issue:** a name the run SAW taken could be replaced by the landing, whatever file held it by
then: another photo saved there between the look and the rename was lost (direct route, staging,
modes 0/9, copy-exif `--output-dir` with and without `--compress-zip`).
- **Fix:** the look records the file's size and write time (`tw.file_identity`; `Job`/`JobResult`
  /`PairResult.dst_seen_as`); right before the replacing rename `tw.is_as_seen` asks again, and
  anything else -- changed, gone, unreadable -- is `ERROR (the destination changed during the run
  - not replaced)`, the file as it is. In modes 0/9 the check runs before the original moves and
  again at step 4 (`complete_keep_original(..., dst_seen_as=)`); in a staging loop it is part of
  the landing's `recheck`, so it is asked right before each rename.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_audit_round42.py`, `tests/test_audit_round50.py`.

### MEDIUM - a folder that could not be made was FATAL for the whole run (A-3, A-5)
**Issue:** a FILE named `ZIP` or `OLD_TIFFs` in one folder ended every run there with `FATAL
(unhandled error)` (compress's plan and group, copy-exif's group); and the plan made the output
folder of every planned file, so a second mode 3 run left an empty `ZIP\ZIP\` in each folder.
- **Fix:** `tw.make_output_folder` (the error text or None); a folder is made when a file is about
  to be written or land in it (the worker, `complete_keep_original`, the staging loops, mode 8's
  staging folder). One that cannot be made is that file's `ERROR (cannot create the output
  folder)` (modes 0/9: `ERROR (keep original) | ... could not create OLD_TIFFs ... - original
  untouched`), exit 1, and the run goes on.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_audit_round50.py`.

### MEDIUM - a name the plan saw free and taken at the worker's look was SKIP (round 42's m6)
**Issue:** modes 0/9 and mode 2's numbering choose a name the plan saw free; another run that
took it before this run's worker got there made the file `SKIP (exists)`, exit 0 -- a whole
second run could end "0 OK | N skipped" with nothing written.
- **Fix:** `Job.planned_free`; such a name taken at the look is the P-2 ERROR, exit 1.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_audit_round50.py`.

### LOW - the path-length guard did not count the temp sibling (A-4)
**Issue:** every write now lands through a 26-character temp sibling of its destination, and so
did a landing from a `--staging-dir` on another volume; a destination of 234-259 characters
passed the plan and failed in the middle of the run.
- **Fix:** the plan counts `len(final) + TEMP_SIBLING_CHARS` for every destination, and a write
  path without staging likewise. (The owner's library: 1509 TIFFs, longest path 140.)
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_audit_round50.py`.

### LOW - across volumes the whole file was copied before a taken name was seen (round 42's m2)
**Issue:** `move_file_into_place(replace=False)`: the first rename across volumes answers "other
device", not "exists"; the file was copied (and MD5-read) before the last rename refused.
- **Fix:** before the copy, `tw.presence(dst)`: taken -> `DESTINATION_APPEARED`, unreadable ->
  `UNREADABLE_DESTINATION`, nothing copied.
- **Files:** `tiff_workflow/common.py`, `tests/test_audit_round50.py`.

### LOW - Restore OLD_TIFFs renamed over a file saved meanwhile (round 44's m4, open item e)
**Issue:** the MOVED branch (a place Restore saw empty) renamed the original with replace; the
OVERWRITE branch replaced the file it had compared even when it changed after the verdict.
- **Fix:** `_safe_move(..., replace=, recheck=)`. MOVED never replaces (`FAILED: ... the
  destination appeared during the run - not replaced`, the backup stays); OVERWRITE replaces only
  while both files have the size and date they had when judged, asked right before the rename
  (`KEPT (it changed after it was compared - not replaced)`).
- **Files:** `tiff_workflow/wizard.py`, `tests/test_regression_classes.py`,
  `tests/test_audit_round50.py`.

## v3.4.0-dev15 - Audit round 49: leftovers

The ninth round of the fixes for the audit of 2026-12-10, from the plan
`261211_Fable_plan_audit-fixes.md`, round 49 (B-4, B-8, E-3, E-5), round 48's checker m1 and m2,
and the minors carried from rounds 41-46 (41 m5, 42 m3/m4, 44 m3, 45 m4/m7, 46 m2, a06 part b, and
the padded conversion's two source gates). Every new test that is not a guard fails on dev14
(`tests/test_audit_round49.py`).

### HIGH - the stop clean-up of modes 0/9 deleted the file at the destination (round 42's m4)
**Issue:** after Ctrl+C, `_restore_moved_originals` deleted whatever was at the photo's name
unless it was a verified ZIP, then put the original back: a file another program saved there in
the meantime -- or the toolkit's own copy, when the check could not finish -- was gone.
- **Fix:** nothing at a destination is deleted. The track of each archived original now carries
  its temp sibling: gone with the copy at the photo's name means step 4 ran (the copy landed, the
  original stays in `OLD_TIFFs`); the original goes back only to a free name
  (`tw.move_file_to_empty`), else `NOT RESTORED (interrupt cleanup) | <name> - something is at
  its name now and is kept` and `ORIGINAL LEFT IN OLD_TIFFs`. The Ctrl+C hold now covers the
  whole clean-up (a second Ctrl+C cut the temp files' removal short). Round 42's m3: a name taken
  between steps 3 and 4 (`DESTINATION_APPEARED`) leaves no temp copy and no track behind.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_backend_invariants.py`,
  `tests/test_audit_round49.py`.

### HIGH - another program's `<photo>_exiftool_tmp` was deleted (B-4)
**Issue:** the sweep (round 34) removed an hour-old `<photo>_exiftool_tmp` next to a photo. Any
exiftool writes that name; when a program is killed while exiftool copies the new file back over
the photo, the photo is cut short and that file is its only whole copy.
- **Fix:** that id-less shape is never deleted: on the sweep's conditions it is renamed
  `<photo>_exiftool_tmp.<run id>.leftover` (which frees the name exiftool needs), a WARN says
  where, the photo's ERROR line ends with `| set aside next to it: <path>` (`tw.set_aside_note`),
  and every later run counts the `.leftover` files it sees (`tw.SET_ASIDE_RE`, a NOTE). Nothing
  deletes them. The `_exiftool_tmp` of the toolkit's OWN temp and staged files is still removed.
  B-8: no sweep line claims who left a file ("an interrupted run").
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_audit_round34.py`,
  `tests/test_audit_round49.py`.

### MEDIUM - a Google Pixel TIFF was refused, its maker note "lost" (round 48's checker, m1)
**Issue:** exiftool 13.59 with `-u`, given two files in one process (one command, or two joined
by `-execute`), answers the second file's Pixel maker note with 29 keys fewer (2207 against
2178 on the same bytes). The gate read both sides in one process: a byte-identical copy "lost"
19 tags, every rewrite of such a TIFF was an ERROR and every purge kept its backup.
- **Fix:** `tw.metadata_readings` starts one exiftool per file (the same reading,
  `tw.METADATA_READING`). The cost is one exiftool start per file and side (battery: see the
  round's report).
- **Files:** `tiff_workflow/common.py`, `AGENTS.md`, `tests/test_audit_round48.py`,
  `tests/test_audit_round49.py`.

### MEDIUM - the wizard left the ImageMagick alias of a read-only TIFF (round 45's m7)
**Issue:** a read-only TIFF in a `[ ]` folder gets a hard-link alias that shares its read-only
attribute, and its removal failed silently: Delete OLD_TIFFs, Restore, Diagnose and the padded
conversion left one per file, a full copy when the alias crossed to another drive. A killed
wizard's alias folder stayed in the temp folder for ever.
- **Fix:** `tw.remove_alias_file` deletes a read-only hard link without clearing the attribute
  (`tw.delete_ignoring_read_only`, POSIX delete semantics with IGNORE_READONLY_ATTRIBUTE), else
  clears it and puts it back on the photo; the wizard holds a lock file open in its alias folder,
  and the next run removes the folders whose lock can be deleted (`tw.sweep_alias_folders`,
  Windows; a line with the count and size).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `AGENTS.md`,
  `tests/test_audit_round49.py`.

### MEDIUM - Delete OLD_TIFFs kept the backup of every camera TIFF rewritten with `--generate-thumbnail` (round 45's m4)
**Issue:** compress drops a camera's UNMARKED small page as a thumbnail (the one rule,
`tw.thumbnail_page_refusal`), but the purge read the backup's pages with the marked half only:
page 1 was an image page, `PIXEL_DIFF`, the backup kept.
- **Fix:** `_image_page_indices` also skips a page the one rule calls a thumbnail (tiffraw's
  structure of the backup); a small page with a tag of its own stays an image page (guard).
- **Files:** `tiff_workflow/wizard.py`, `tests/test_audit_round49.py`.

### MEDIUM - the padded 16 -> 8 conversion read a damaged Deflate source and a float16 file
**Issue:** the conversion had neither of compress's source gates (round 45's damaged Deflate,
round 46's float).
- **Fix:** `float_refused` (SKIPPED) and `source_damaged` (FAILED, nothing written), before
  magick runs.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_audit_round49.py`.

### LOW
- **Round 46's m2:** with tiffraw blind and the first exiftool reading failing, the float check
  had no verdict and `_metadata_gate` did not look at the format of the layouts it re-read: a
  float pair was `IDENTICAL`. It refuses `FLOAT_SAMPLES` there too.
- **Round 41's m5:** the time typed back to confirm Delete OLD_TIFFs was matched by digits
  (`99:99` passed); it must be a clock time within a minute (`_typed_time_matches`).
- **Round 44's m3:** Restore kept `x.tif` and `x_<date>_<time>.tif` as "claimed" when both names
  hold a file: they are two photos, each goes back to its own name.
- **a06 part b:** a temp sibling of a temp sibling (one id twice, versions before dev8) is swept.
- **E-3:** mode 8 reports the `_cs8_<id>` folders an earlier mode 8 run left in the tree (count,
  size), never touches them. **E-5:** the stop clean-up removes exiftool's temp file of each temp
  file it removes (`tw.remove_temp_file`).
- **Round 48's m2 (docs):** known_issues' filter for unknown EXIF/GPS tags listed a file with an
  unknown tag in any group; it asks each tag's own group (tested through `cmd`: 0 of 160).
- **Files:** `tiff_workflow/wizard.py`, `tiff_workflow/common.py`,
  `tiff_workflow/compress_tiff_zip.py`, `docs/known_issues.md`, `tests/test_audit_round49.py`.

## v3.4.0-dev14 - Audit round 48: what the metadata gate reads

The eighth round of the fixes for the audit of 2026-12-10 (the unified report's U-06, U-10;
auditor C's C-1 and C-5), from the plan `261211_Fable_plan_audit-fixes.md`, round 48, and round
47's checker m1-m4. Owner's answers Q3 (refuse, the gate reads with `-u`; `u01` over the library
once, read only) and Q4 (every group but a named list). Measured BEFORE the code was final (the
plan's 5.2): the 160 test TIFFs and 8 camera TIFFs rebuilt uncompressed, rewritten in mode 9 with
`--recompress-zip --no-safe-mode` through the new gate -- 125 rewritten, not one difference (41 skipped, 2 copies of one CMYK file refused before any gate, `cannot detect compression`, as on dev13); `-U` added nothing. The same reading on the 125 pairs v3.3.0 wrote of that set: Delete OLD_TIFFs keeps the same 39 backups as dev13 (the losses known_issues lists: rounded MaxApertureValue / FocalLength, Padding, HealVersion, page tags), and on 3.4.0-dev12's copies of the Sony Edit export and 9 SilverFast scans it keeps none. IrfanView (`/info /fullinfo`) shows the same fields on both sides of each kind but the numbers' format and the thumbnail's Orientation. The library (1509 TIFFs, read
only): no tag exiftool does not know in an EXIF, GPS or Interoperability directory. Every new
test that is not a guard fails on dev13 (`tests/test_audit_round48.py`).

### HIGH - a tag ExifTool does not know, in the EXIF or GPS directory, was dropped with OK
**Issue:** the copy (`-tagsfromfile -all:all#`) carries only the tags exiftool knows, and the gate
read both files without `-u`, so such a tag existed for neither: `compress` mode 8 replaced the
original without it, `OK`; mode 0/9 then let Delete OLD_TIFFs delete the backup, `IDENTICAL`; the
padded conversion the same. Every version (auditor C, `repro_C1_unknown_exif_tag.py`).
- **Fix:** one reading for the comparator and the purge's additions, `tw.METADATA_READING` (with
  `-u`) through `tw.metadata_readings`: the tag lost is `ExifIFD:Exif_0x.... lost`, an ERROR, the
  original untouched; the purge keeps the backup ("keep the backup"); the padded conversion
  refuses. Carrying such a tag (rewriting the EXIF directory with tiffraw) is not done (owner's
  Q3). `-U` was measured and is not used. `MAKER_NOTE_OFFSET_TAGS` stays a list of names: an
  unknown maker-note tag is compared by value.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `docs/known_issues.md`,
  `docs/README_compress_tiff_zip.md`, `AGENTS.md`, `tests/test_audit_round48.py`.

### HIGH - the gate did not read the IPTC inside a Photoshop block, nor PrintIM
**Issue:** the comparator held the written file to a list of groups (`XMP-`, `IPTC:`, `ExifIFD:`,
`GPS:`, `InteropIFD:`, `Photoshop:`, `MakerNotes:`); exiftool's `IPTC2` (the IPTC of a Photoshop
block, Sony Edit / Exposure X) and `PrintIM` were outside it, so a copy that lost them passed, and
the purge released its backup (`repro_C5_blind_groups.py`). Round 47's checker, m4: a source with
an IPTC tag AND a different IPTC in its Photoshop block lost the block's datasets (magick writes
the tag's IPTC into the block), `OK`, the purge `IDENTICAL`.
- **Fix:** every group is compared but one named list, `tw._DIFF_NOT_COMPARED` (the page tags,
  which tiffraw compares; the ICC profiles; `File`, `System`, `Composite`, `ExifTool`), and the
  purge's `_copy_additions` reads the same groups (`tw.diff_compared`). Round 41's record versions
  and round 47's duplicates are matched in the IPTC of any block (`tw.is_iptc_record_version`,
  `_iptc_from_photoshop_block`), so the copies older versions wrote of an IRB-only file -- which
  hold the record versions inside the block too -- are not kept again. m4's file is now
  `ERROR (metadata not carried: IPTC2:...)` and its older pair is kept. The EXIF the purge now
  reads on the copy's side would have kept 59 of the 125 pairs v3.3.0 wrote for the ColorSpace /
  ComponentsConfiguration / ExifVersion every version before dev2 (dev13) added -- known_issues
  lists them, and every earlier purge released such a pair -- so those three are tolerated as
  additions (`tw.WRITER_INVENTED_TAGS`); any other EXIF tag the copy gained keeps the backup.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `tests/test_audit_round48.py`,
  `tests/test_audit_round39.py`, `tests/test_audit_round40.py`, `tests/test_audit_round41.py`.

### HIGH - copy-exif garbled the IPTC of a TIFF that had it only in its Photoshop block (round 47's checker, m3)
**Issue:** copy-exif copies the TIFF's own IPTC onto itself (round 28, for the charset). On a TIFF
whose IPTC lives only in its Photoshop block that made a NEW IPTC tag without the charset and the
times (`Legenda ç 伊豆沼` -> `Legenda ç ???`); with `--compress-zip` magick then wrote that tag
over the block's IPTC: the text gone, `OK+ZIP`. v2.9.1 to 3.4.0-dev13 (measured on v3.3.0 and
dev13).
- **Fix:** the self-copy only for a TIFF with an IPTC tag (33723) of its own
  (`_tiff_has_iptc_tag`; a TIFF tiffraw cannot read keeps it, as before). With `--compress-zip`
  such a file can still come out with its IPTC twice and the record versions added, nothing lost,
  when the camera JPEG's resolution differs from the TIFF's (magick then rewrites the block's
  resolution resource and the block is copied back: round 53, with m5). copy-exif's ZIP has no
  metadata gate (pixel and private-tag checks only): noted for a later round.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `docs/known_issues.md`, `AGENTS.md`,
  `tests/test_audit_round48.py`.

### LOW (docs) - known_issues: the rounded page positions (round 47's checker, m1, m2)
- **Fix:** "3.4.0-dev2 to dev12 (development versions only)" -- v3.3.0 kept them; the filter's
  range is dev2-dev12 and it has `-m`, so a file with one of the two positions is listed (retested
  in `cmd` on dev12, v3.3.0 and dev13 copies). The CHANGELOG's release-notes line of dev13 no
  longer names them.
- **Files:** `docs/known_issues.md`, `docs/CHANGELOG.md`.

## v3.4.0-dev13 - Audit round 47: what the rewrite writes

The seventh round of the fixes for the audit of 2026-12-10 (the unified report's U-13, U-18, U-31;
auditor C's C-2 written half, C-3, C-4's ExifVersion), from the plan
`261211_Fable_plan_audit-fixes.md`, round 47, and round 46's checker m1. Owner's answers Q5 first
half (both (a) and (b), (b) only if exiftool keeps the deletion), Q6 (X/YPosition off the list;
PageNumber measured), Q7 (ExifVersion deleted). Reproduced with auditor C's
`repro_C2_iptc_rewritten.py --real`, `repro_C3_xposition.py`, `repro_C4_added_tags.py` and
`padded_check.py`; every new test that is not a guard fails on dev12 (`tests/test_audit_round47.py`).

### MEDIUM - the IPTC of a file that has it only in its Photoshop block was written a second time
**Issue:** Sony's Edit / Exposure X exports hold their IPTC only inside the Photoshop block (tag
34377, resource 0x0404; exiftool's group IPTC2). ImageMagick carried the block byte for byte but
wrote a 33723 of its own from it, and `carried_groups` counted the IPTC carried only through a
33723 of the source, so exiftool copied the IPTC again: the copy held it twice, with the two
record versions added to both blocks. `compress` said OK; Delete OLD_TIFFs kept the backup for
ever, `METADATA_MISMATCH (IPTC:CodedCharacterSet added; +4 more) -- ... (edited after it was
written?)`. Every version; the gate cannot see the IPTC2 side (round 48).
- **Fix:** with no 33723 on any page of the source and the Photoshop block carried byte for byte,
  the IPTC counts as carried when magick's 33723 holds exactly the block's datasets
  (`tiffraw.photoshop_resources`, `_is_photoshop_iptc_copy`), and the copy's own command deletes
  that 33723 by its tag (`photoshop_iptc_copy_deletion`: `-IFD0:IPTC-NAA=`; `-IPTC:all=` would
  delete the block's IPTC too). Delete OLD_TIFFs does not count an IPTC dataset a copy holds with
  the same value as the backup's Photoshop block (`_iptc_from_photoshop_block`): measured on the
  v3.3.0 and dev12 copies of the Sony export and of a synthetic file, every IPTC dataset they
  added was such a duplicate or a record version. The tests read the IPTC directly (exiftool
  `-IPTC:all` and the block's bytes), not through the gate.
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`, `tiff_workflow/wizard.py`,
  `docs/known_issues.md`, `AGENTS.md`, `tests/test_audit_round47.py`.

### LOW (measured, not changed) - the IPTC record versions of a SilverFast scan
**Issue:** a big-endian SilverFast scan whose IPTC is typed LONG (magick byte-swaps it, so the copy
writes it) gains `ApplicationRecordVersion`. C-2(b) was to delete it in the same command.
- **Fix:** none: exiftool 13.59 writes `ApplicationRecordVersion` back when it writes record 2,
  even when the same command deletes it (with and without `-m`; only a second command removes it,
  and the copy is one command). Round 41's tolerance (`IPTC_RECORD_VERSION_TAGS`) stays the
  answer; a guard test pins exiftool's behaviour.
- **Files:** `tiff_workflow/common.py` (comment), `AGENTS.md`, `tests/test_audit_round47.py`.

### MEDIUM - XPosition / YPosition were rounded and never compared
**Issue:** 286 and 287 were in `REWRITE_MAY_CHANGE` ("ImageMagick writes 0"); magick reads a
source's value as an offset in whole pixels and writes that back: 1.2345 in at 300 dpi became
1.233333349. `compress` said OK and the purge IDENTICAL.
- **Fix:** off the list (owner's answer Q6); where the source has them, the copy's command deletes
  magick's (`position_deletions`) and `carry_missing_tags` puts the source's bytes back, on every
  page. PageNumber (297) stays on the list, measured: the 35 fixtures that have it hold the
  (page, pages) magick writes, but `--generate-thumbnail` turns (0, 1) into (0, 2). A pair an
  earlier version wrote with a rounded position is now kept by Delete OLD_TIFFs (all 49 positions
  of the fixtures are 0).
- **Files:** `tiff_workflow/common.py`, `tests/test_audit_round47.py`.

### LOW - an ExifVersion was added to an EXIF directory that had none
**Issue:** exiftool adds `ExifVersion 0232` when it writes an EXIF directory without one (Photoshop
CS6, Windows Photos, SilverFast r9).
- **Fix:** `ExifIFD:ExifVersion` joins `WRITER_INVENTED_TAGS` (and so `tiff_facts` reads it): deleted
  in the copy's command where the source had none (owner's answer Q7). magick's Orientation 1,
  ResolutionUnit 2 and ExtraSamples 0 stay (TIFF defaults; documented in round 53).
- **Files:** `tiff_workflow/common.py`, `tests/test_audit_round47.py`.

### LOW (docs) - the float entry of known_issues sent the reader to Restore (round 46's checker, m1)
- **Fix:** move `OLD_TIFFs\<name>` over the copy by hand; Restore keeps such a pair (`FLOAT_SAMPLES`).
- **Files:** `docs/known_issues.md`.

## v3.4.0-dev12 - Audit round 46: float TIFFs and the sample layout

The sixth round of the fixes for the audit of 2026-12-10 (the unified report's U-07, U-24, U-11;
auditor D's D-2, D-4, D-5), from the plan `261211_Fable_plan_audit-fixes.md`, round 46, and the
first two findings of round 45's checker (m1, m2). Owner's answers Q10 (skip every float TIFF)
and Q12 (D-5 documented only). Reproduced with auditor D's `d_bits_single_value.py`,
`d_e2e_mode8.py f32 f64` and `d_float_precision.py`; every new test fails on dev11
(`tests/test_audit_round46.py`).

### HIGH - a floating-point TIFF was rewritten with its samples rounded
**Issue:** ImageMagick (Q16-HDRI) carries a sample through a float of its own: rewritten, a
float32 TIFF had about 0.01% of its samples moved by one unit in the last place, a float64 TIFF
every sample (relative error up to 6e-8). `pixel_identical` decodes both through the same float
and said identical, so mode 8 replaced the original (`d_e2e_mode8.py f32`: 87 of 720 000 samples
moved, `OK`, exit 0), modes 0/9 kept it only in `OLD_TIFFs`, and Delete OLD_TIFFs deleted that
backup as `IDENTICAL`.
- **Fix:** a file with a page of SampleFormat 3 is never rewritten (`tw.layout_has_float`, read
  from the layout the worker already has, before anything is written): `SKIP (not rewritten -
  floating-point samples: ImageMagick would round them)`, exit 0, in every mode (also with
  `--generate-thumbnail` and `--skip-compressed-with-thumb`; `--recompress-zip` takes no file
  whose page 0 is float, round 37; one with a later float page gets the same SKIP). copy-exif `--compress-zip` copies the EXIF and says `OK+SKIP-ZIP
  (floating-point samples: ...)`. Delete OLD_TIFFs and Restore refuse a pair with a float page
  (`tw.tiff_has_float_page`, tiffraw; exiftool's layout when tiffraw cannot read it):
  `FLOAT_SAMPLES (the pixel compare cannot prove floating-point values: the backup is kept)`.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/wizard.py`, `docs/known_issues.md`,
  `tests/test_audit_round46.py`.

### MEDIUM - a TIFF with one BitsPerSample value for its samples was refused on every run
**Issue:** a writer may store ONE BitsPerSample value for an RGB file (count 1, a shorthand
libtiff and ImageMagick accept). The source's layout said `rgb/3/16/1/`, the copy's
`rgb/3/16,16,16/1/`, and the layout gate refused the healthy file on every run: `ERROR (sample
layout changed ... - output dropped, original untouched)`, exit 1.
- **Fix:** `_parse_layout` repeats a single value once per sample, as `tiffraw._chunks` reads it
  (the wizard's `_tiff_sample_layout` calls the same function). The layout of every other file is
  the same string as before.
- **Files:** `tiff_workflow/common.py`, `tests/test_audit_round46.py`.

### MEDIUM - `--generate-thumbnail` dropped a page marked REDUCEDIMAGE and MASK (round 45's checker, m1)
**Issue:** the marked half of round 45's rule asked only for REDUCEDIMAGE, so a page with
SubfileType 5 (or 7) passed as a thumbnail and mode 8 dropped it. dev10 dropped it too; 0 of the
110 multi-page fixtures has such a page.
- **Fix:** a page marked MASK is never a thumbnail, before either half of the rule.
- **Files:** `tiff_workflow/common.py`, `tests/test_audit_round46.py`.

### LOW (documented) - what `pixel_identical` cannot see
**Issue:** two files that differ only in the colour under a fully transparent pixel, or by a
float sample moved one ulp, compare as identical (`d_alpha_zero.py`: 8 of 8 layouts). No writer of
the toolkit produces the first (magick with `magick_keep_type_args` returns those samples bit for
bit; non-opaque associated alpha is a SKIP), and the second is closed above.
- **Fix:** the docstring of `pixel_identical` and one line in AGENTS.md say so (owner's answer
  Q12: no second compare without its own measurement).
- **Files:** `tiff_workflow/common.py`, `AGENTS.md`.

### LOW (test tool) - the battery never ran `--generate-thumbnail` in mode 8 on real files (round 45's checker, m2)
- **Fix:** C20: an uncompressed rebuild of a camera TIFF (its thumbnail unmarked) and of a Capture
  One export (its thumbnail marked REDUCEDIMAGE again) in a hostile folder -> `[thumb replaced]`,
  page 0 pixel-identical, a new REDUCEDIMAGE thumbnail page, no tag lost; a copy of
  `tiff_scan\000001-rescan.tif` (its preview holds an ICC) -> ERROR, exit 1, byte for byte.
- **Files:** `tools/real_photo_battery.py`.

## v3.4.0-dev11 - Audit round 45: what a rewrite may drop or heal

The fifth round of the fixes for the audit of 2026-12-10 (the unified report's U-03, U-09;
auditor D's D-1, D-3), from the plan `261211_Fable_plan_audit-fixes.md`, round 45. Owner's
answers Q9 (an unmarked camera thumbnail is one: smaller, not a mask, at most 512 px) and Q11
(check the source, every mode); the plan's P-4. Reproduced with auditor D's `d_e2e_mode8.py
thumbdrop thumbdrop_page thumbdrop_fullsize`, `d_damaged_deflate_source.py`,
`d_real_camera_thumb.py` and the unifier's `u04_thumb_rule_on_fixtures.py`; every new test
proved failing on dev10 but the guards.

### HIGH - `--generate-thumbnail` dropped a page that was not a thumbnail
**Issue:** the thumbnail path rebuilds the file from page 0 and lets `thumbnail_safe_source`
decide whether the other pages may go. It asked Safe Mode's rule (`tiff_has_only_subfile_pages`:
every extra page marked REDUCEDIMAGE OR smaller than page 0), which answers "may be rewritten with
every page kept", not "is a thumbnail". A second photo smaller than the first, the page of a
document (SubfileType PAGE), a page marked REDUCEDIMAGE but larger than page 0, a scanner's
preview holding 35244 or an ICC: all dropped, `OK (Uncompressed -> ZIP) [thumb replaced]`, exit 0
-- in mode 8 the page was gone (`d_e2e_mode8.py`, three cases; two real scans of the fixtures,
SilverFast previews with an ICC).
- **Fix:** ONE thumbnail rule in the common module, read with tiffraw (no magick, no `[ ]` glob):
  `tw.thumbnail_page_refusal` -- marked REDUCEDIMAGE and strictly smaller than page 0 on both
  sides (`tw.marked_thumbnail`, which the wizard's `_image_page_indices` and the padded
  conversion now call: their answers did not change), or unmarked, not a MASK, strictly smaller
  and at most `tw.THUMBNAIL_UNMARKED_MAX_SIDE` = 512 on its long side (Q9) -- and either way
  holding no tag outside `tw.THUMBNAIL_PAGE_OWN`, the list moved from the wizard (round 40's
  `_THUMBNAIL_PAGE_OWN`) and widened by the six tags every camera thumbnail of the fixtures holds
  (FillOrder, X/YPosition, PageNumber, WhitePoint, PrimaryChromaticities -- owner's answer A;
  on an EXTRA page only: page 0's WhitePoint and chromaticities are compared as before, and the
  purge's rule for a removed thumbnail page is loosened by exactly these six, an ICC or 35244 on
  it still a loss). Anything else:
  `ERROR (--generate-thumbnail refused) | <name> | would drop page N (WxH[, mask][, tags ...]):
  not a thumbnail`, the file untouched, also in a dry run. Safe Mode's rule is unchanged (its
  MULTI set over the 110 multi-page fixtures is identical). Over the fixtures: 103 of 110
  multi-page files rebuilt as before (84 Capture One, 17 camera, the two copies of a 1500x999
  gray preview), 7 refused (the 5 IR scans, and two SilverFast scans whose preview holds an ICC).
- **Also:** Delete OLD_TIFFs judged a backup whose preview a thumbnail had REPLACED (same page
  count) by page 0 alone and deleted it -- the only copy of the preview's 35244, for a file an
  earlier version rewrote this way. The tags of a regenerated thumbnail page are now checked like
  those of a removed one: `METADATA_MISMATCH (page 1 (a thumbnail page the copy regenerated): tag
  35244 lost)`, keep the backup.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `tests/test_audit_round45.py`,
  `docs/known_issues.md`.

### HIGH - `--recompress-zip` rewrote a damaged Deflate source as a valid file
**Issue:** a Deflate TIFF with a strip that fails its Adler-32 is decoded by libtiff (inside
ImageMagick) with exit 0 and wrong pixels. `--recompress-zip` wrote those pixels as a valid ZIP;
every gate compares with what libtiff reads of the source, so all passed, `OK (Adobe Deflate ->
ZIP, recompressed: 1.6 MB -> 0.0 MB, -98.0%)`, and the damaged but recognisable original was
replaced (`d_damaged_deflate_source.py`: 49 069 pixels differ from the picture). A noisy file
whose predictor gains nothing was remembered as "no gain" instead, and never read again.
- **Fix:** in a real run, before a Deflate source is rewritten (every mode), the worker inflates
  every strip with `tiffraw.check_deflate`. A new subclass, `tiffraw.TiffDamaged`, is raised for
  what is wrong with the FILE (a strip outside the file, cut short, that does not inflate, whose
  stream has no end, or inflates to the wrong size): `ERROR (source damaged: <reason> - original
  untouched)`, exit 1, nothing written, nothing remembered. A plain `TiffRawError` -- a structure
  tiffraw does not read -- or an `OSError` while reading it is no verdict: the file goes on as
  before and the gates after the write decide. `zip_integrity` (the
  output's check) is unchanged. The wizard's `_compare_tiff_metadata` checks a Deflate backup the
  same way: `BACKUP_DAMAGED (the backup is damaged: ... - both kept)` (Delete OLD_TIFFs, Restore).
  Cost: 0.6 s on a 196 MB Capture One ZIP, a run of it 15.6 s -> 16.3 s. copy-exif's
  `--compress-zip` never rewrites a Deflate file (`OK+SKIP-ZIP`), so it needs no check.
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/wizard.py`, `tests/test_audit_round45.py`, `docs/known_issues.md`.

### LOW (test tool) - the battery's C18 never crossed volumes on the owner's machine
**Issue:** `TW_SECOND_VOLUME` and the battery's scratch were both on E: in every run since round
35; C18's landing "from another volume" was a rename on one volume, and its check said nothing.
Two batteries started together (one lane each) also wrote one report and, without `--scratch`,
shared -- and each deleted at its start -- one default scratch folder.
- **Fix:** C15 stages on `TW_SECOND_VOLUME` when it is set (else TEMP), and C15/C18 append `(NOTE:
  ... on the scratch's drive here)` when they do not cross. A run of one lane names it in its
  report and default scratch (`_parallel`, `_sequential`). AGENTS.md: the suite at `-n 24`, the
  battery as two processes, TEMP and scratch on E:, `TW_SECOND_VOLUME` on C:, with the times.
- **Files:** `tools/real_photo_battery.py`, `AGENTS.md`, `tests/README.md`.

## v3.4.0-dev10 - Audit round 44: Restore OLD_TIFFs puts an original back only over its own compressed copy

The fourth round of the fixes for the audit of 2026-12-10 (the unified report's U-02, U-17;
auditor B's B-2, B-5; round 41's checker, m6), from the plan `261211_Fable_plan_audit-fixes.md`,
round 44. Owner's answer Q2 of 2026-12-11: no hotfix; the gate decides, in three classes.
Reproduced with auditor B's `b03_restore.py` and `b03b_restore_overwrites_keywords.py`; every new
test proved failing on dev9 but two guards.

### HIGH - Restore with Overwrite replaced a photo edited after it was compressed
**Issue:** the wizard's Restore OLD_TIFFs, "restore everything" with "Overwrite existing files in
parent folder? = y", put every backup over whatever was in its place (`run_undo_old_tiffs`, the
`overwrite` branch). A photo retouched after it was compressed and saved over its compressed copy
-- the only copy of the new version: Photoshop writes Deflate, so no later compress run takes it
and no second backup is made -- was replaced by the old original, `OVERWRITE`, "Done. Moved 2
file(s)." (`b03` part a). Keywords and a rating a catalogue wrote into the copy went the same way
(`b03b`), where Delete OLD_TIFFs on the same folder kept the backup ("its copy differs ... compare
the two"). Nothing was written wrongly by the toolkit: the loss was the user's edit
(`docs/known_issues.md` has no entry).
- **Fix:** with Overwrite each pair (backup, file in the place) gets the purge's verdict,
  `_compare_tiff_metadata` read as `_purge_verdict` reads it: verified -> `OVERWRITE`; the copy
  lost something to this backup (`_lost_something`: the copies `docs/known_issues.md` tells the
  user to restore) -> `OVERWRITE (its copy had lost metadata)`; anything else -- pixels, data the
  backup has not, a gate that cannot read, a pair whose size or time changed while it was
  compared -- `KEPT (differs from its backup: <reason>)`: nothing moves, the summary counts them
  and says "compare the two". A folder in the place is `FAILED ... is not a file` (it was
  `_safe_move`'s IsADirectoryError). The question reads "Put the originals back over their
  compressed copies?". The twin path (a `.tiff` restored next to its `.tif`: `MOVED ASIDE` /
  `KEPT BESIDE IT`) and round 38's three-state reads are as they were.
- **Measured:** `b03` part a on dev9: the retouched version gone; dev10: `KEPT (differs from its
  backup: PIXEL_DIFF page 0 ...)`, the untouched photo restored. `b03b`: the three tags still
  there.
- **Files:** `tiff_workflow/wizard.py`

### MEDIUM - Restore brought a timestamped backup back as a new photo
**Issue:** a photo compressed, saved again and compressed again has two backups in OLD_TIFFs,
`scan.tif` and `scan_<stamp>.tif` (round 34's rule). Restore everything put the stamped one back
under its stamped name -- a photo that never existed, which the next compress run backed up as
its own; with Overwrite the place got version 1, the OLDER one (`b03` part b). The stranded path
and `--restore-stranded` knew the rule; "everything" did not.
- **Fix:** each backup is mapped by the one rule (`tw.backup_counterparts`, `_restore_targets`):
  with its base backup in the folder both stay, listed `KEPT (more than one backup claims scan.tif;
  move the right one by hand)`; alone, when nothing is in its own places and a file is in the base
  name's place, it goes back to the base name through the verdict above (`OVERWRITE:
  scan_<stamp>.tif -> scan.tif`; Overwrite = no: `SKIP (exists)`). Otherwise the stamp is the
  photo's own name (a phone's `IMG_20190815_143000.tif`), as the stranded check reads it.
- **Files:** `tiff_workflow/wizard.py`

### LOW - one of two keywords removed read as "differs", not "lost"
**Issue:** round 41's checker (m6): `tw.tiff_metadata_diff` reported a list that got shorter as
a changed value -- `IPTC:Keywords: ["伊豆沼", "夏"] -> 伊豆沼` -- so the purge said "its copy
differs ... without having lost anything to it". The backup was kept either way; Restore is
built on the lost / differs split.
- **Fix:** a list value of the source whose items the written value keeps only part of, nothing
  else, is a loss: `...: 1 of 2 items lost` (`tw._items_lost`). The rewrite gates of the backends
  refuse it as before (an ERROR, with the new wording).
- **Files:** `tiff_workflow/common.py`

### HIGH - fix pass: a copy that lost something AND was edited was still replaced
**Issue:** the checker of the first commit of this round (Fable, B-1 and B-2). Restore with
Overwrite replaced a copy on `_lost_something`, which read the FIRST sentence of the verdict, and
the gate put a loss first: every other difference rode along with it. The gate did not even ask
what the copy ADDED once it had found a loss (`_copy_additions` ran only on an empty diff), nor
judge page 0 once a removed thumbnail page had lost a tag. So a v3.3.0 copy that lost 35244 and
then got keywords and a rating from a catalogue -- the path `docs/known_issues.md` sends v3.3.0's
users down -- was replaced, the keywords gone; with m6, removing one of two keywords was enough to
let a rating and a caption written in the same edit go too. And a loss was read from the text
(`endswith(" lost")`): a title edited from "Paradise" to "Paradise lost" was a "loss", and Restore
replaced the edit (round 40's reading; there it only chose the purge's message).
- **Fix:** a loss is decided where its sentence is made: `tw.Lost` (a str) for a tag, a value,
  items of a list or the History's entries the copy lost (`tw.tiff_metadata_diff`), and a tag of a
  removed thumbnail page (`_removed_thumbnail_losses`); the verdict of `_metadata_refusal` carries
  the list (`_Mismatch`, the same text as before). The gate asks what the copy adds also when it
  lost or changed something (a read that fails there is one more difference, never a loss), and
  a removed thumbnail page's losses are named with page 0's differences. Restore replaces only
  when EVERY difference is a loss (`_only_losses`, owner's decision of 2026-12-11: "KEPT"); a loss
  with an edit is `KEPT (its copy lost metadata (<the loss>) but was also edited (<the edit>; +N
  more): compare the two)`. The purge's verdict is unchanged -- a loss anywhere says "keep the
  backup (docs/known_issues.md)" -- but for the text "lost" in a value, which now says `_DIFFERS`,
  and the "+N more" that now counts the additions. A keyword the user only removed from the copy,
  with no other change, still reads as a loss and comes back (accepted, the README says so).
- **Measured:** the checker's cases on e280c12 -> `OVERWRITE (its copy had lost metadata)`, the
  edit gone; now a1 `KEPT (its copy lost metadata (page 0: tag 35244 lost) but was also edited
  (XMP-dc:Subject added; +3 more): ...)`, a2/a3 the keyword's loss and the edit, v1 `KEPT
  (differs from its backup: METADATA_MISMATCH (XMP-dc:Title: Paradise -> Paradise lost))`, each
  copy byte for byte.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`

### For the release notes
- Restore OLD_TIFFs with Overwrite puts an original back only over its own compressed copy, or
  over one that lost metadata to it and was not edited; a file edited since is kept, and the run
  says so.
- A photo compressed twice keeps both of its backups in OLD_TIFFs instead of coming back as two
  photos.

## v3.4.0-dev9 - Audit round 43: copy-exif lands only where it saw nothing; the wizard waits for the backend after Ctrl+C

The third round of the fixes for the audit of 2026-12-10 (the unified report's U-01 for
copy-exif, U-20, U-21; auditors' A-1, A-2, E-2), from the plan `261211_Fable_plan_audit-fixes.md`,
round 43. Owner's answers of 2026-12-11: Q13's default (the wizard waits 60 s for the backend's
clean-up; a second Ctrl+C stops it at once), Q22's (A-2 is in). Reproduced with auditor A's and
auditor E's scripts; every new test proved failing on dev8.

### HIGH - copy-exif replaced a photo saved in `--output-dir` during the run
**Issue:** the last of the four routes of A-1 (round 42 fixed compress's three). copy-exif
`--output-dir` looked at the destination once, when the pair's worker started, and landed the
copy -- its EXIF written -- with `os.replace` (`land_copy`); with `--compress-zip` the staged ZIP
landed through `tw.land_staged_file(replace=True)`. A photo another program, or another
copy-exif run into the same `--output-dir`, saved under that name meanwhile was replaced, OK,
exit 0 (auditor A's `a01`, path `cx`).
- **Fix:** `land_copy` uses round 42's `tw.move_file_to_empty`, and `_move_staged` passes
  `replace=` by compress's rule: the TIFF itself (in place), or what the worker SAW at the
  destination with `--overwrite` (`PairResult.dst_seen`, owner's answer Q1(a)). A name taken at
  the landing is `ERROR (the destination appeared during the run - not replaced) | <name> |
  <path>`, the OK taken back, exit 1; the other file stays byte for byte, the session's TIFF is
  untouched (`--output-dir` never writes to it), the temp copy and the staged ZIP go.
- **Measured:** `a01` on dev8: the other program's photo GONE, exit 0; dev9: still there, the
  ERROR line, exit 1.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`

### MEDIUM - copy-exif took a destination it could not read for an empty one
**Issue:** `copy_exif_to_tiff.py` asked `os.path.exists` of the copy's destination in
`--output-dir` (and of the ZIP's, when no copy was made); it says False when the file cannot be
read -- access denied, a share that dropped. The file there was replaced WITHOUT `--overwrite`,
OK, exit 0 (auditor A's `a05`, a real deny). compress answers that case since round 38; the
round-38 coder report had left copy-exif "for later".
- **Fix:** `tw.presence` at both places; "unknown" is `ERROR (the destination cannot be read -
  nothing written) | <name> | <path>`, also with `--overwrite`. The text is compress's, now one
  copy in the common module (`tw.UNREADABLE_DESTINATION`).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`

### MEDIUM - Ctrl+C in the wizard killed the backend before its clean-up
**Issue:** `run_subprocess` answered Ctrl+C with `taskkill /F /T` at once. The backend shares the
wizard's console and had the same Ctrl+C: its clean-up (`cleanup_after_stop`: originals back,
Ctrl+C held, temp and staged files removed) was cut short on the path users actually take --
mode 8 left `_cs8_<id>\` with staged copies, mode 9 temp siblings and `_exiftool_tmp` files
(auditor E's `repro_E2`, four 12 MP photos: the backend alone cleans up, through the wizard it
did not). The wizard also stopped printing at that moment, so nothing said what was left.
- **Fix:** on the first Ctrl+C the wizard says `Stopping: the backend is putting things back -
  Ctrl+C again to stop it now`, keeps printing the backend's lines and waits for it to end; a
  second Ctrl+C, or `BACKEND_STOP_GRACE_S` (60, a constant at the top of `wizard.py`) passing,
  stops it and what it started by force. The timeout and the unexpected-error branches still
  stop it at once. The return value stays -1 and "Interrupted by user." is still said: the
  two-step workflows gate on it.
- **Files:** `tiff_workflow/wizard.py`

### For the release notes
- copy-exif `--output-dir`: a file saved under a copy's name while the run works is no longer
  replaced (`ERROR (the destination appeared during the run - not replaced)`, exit 1), nor one
  that cannot be read (`ERROR (the destination cannot be read - nothing written)`, also with
  `--overwrite`).
- Ctrl+C in the wizard waits for the backend to put things back (up to 60 s; a second Ctrl+C
  stops it at once).

## v3.4.0-dev8 - Audit round 42: a file lands only where the run saw nothing, or on what it may replace

The second round of the fixes for the audit of 2026-12-10 (the unified report's U-01 for
compress and the shared code, U-36's double temp sibling; auditor A's A-1 and A-4), from the plan
`261211_Fable_plan_audit-fixes.md`, round 42. Owner's answers of 2026-12-11: Q1's defaults --
(a) `--overwrite` replaces only what the run SAW at the destination, (b) the second run that
finds a name taken gets an ERROR, not a `_v2` name. Plan decisions P-1 (`replace` is a keyword
with no default) and P-2 (whoever finds the destination taken at landing time gets the ERROR).
Reproduced with auditor A's scripts; every new test proved failing on dev7.

### HIGH - A photo saved at the destination during the run was replaced without a word
**Issue:** the destination was looked at once -- when the file was planned (modes 0/9) or when
its worker started -- and the landing, minutes later on a real folder (a group lands when all its
files are done), was `os.replace`. A photo another program saved under that name meanwhile was
replaced, the run said OK, exit 0. Three routes of compress (auditor A's `a01`): mode 8
`--delete-source` of a `.tiff` (it lands on `<stem>.tif` through mode 8's own staging folder, and
the `.tiff` was then deleted), mode 9 of a `.tiff` (the swap of `complete_keep_original`), and
every copy mode with `--staging-dir`. The everyday form (`a01b`): two mode-2 runs at the same
time, two rolls of film numbered the same way, into ONE flat `--output-dir` -- each planned
`0001.tif` while nothing was there, and the later landing replaced the earlier run's photo: six
photos went in, three came out, both runs OK.
- **Fix:** `tw.move_file_to_empty`, a rename that NEVER replaces (`os.rename` on Windows;
  `os.link` + `os.unlink` elsewhere), raising `FileExistsError` when something is there: the one
  way a file lands where the run saw nothing. `move_file_into_place` and `land_staged_file` take
  `replace` as a keyword with no default (P-1; an AST rule checks every call names it):
  `replace=False` uses the new rename for the rename tried first AND for the one that ends the
  copy from another volume. Only two landings replace: a file's own source (in place) and, with
  `--overwrite`, what the run SAW at the destination (`Job.dst_seen` from the plan of modes 0/9,
  `JobResult.dst_seen` from the worker's look). `complete_keep_original` asks `tw.presence` of
  the destination of a `.tiff` again right before the original moves to `OLD_TIFFs` ("unknown"
  is "there"), and its last rename never replaces; a `FileExistsError` there puts the original
  back. The file is `ERROR (the destination appeared during the run - not replaced) | <name> |
  <path>`, its OK taken back, exit 1; the other file stays byte for byte, the source in its
  place, nothing in `OLD_TIFFs`; the compressed copy goes while its source is a file, else it is
  kept and named (decision 42). The wizard's `_safe_move` (Restore, the padded landing) passes
  `replace=True`, and copy-exif's landing too in this round (round 43 tightens it).
- **Measured:** `a01` on dev7: the other program's photo GONE on all three routes; dev8: still
  there on all three, one ERROR line each, exit 1. `a01b` with `--staging-dir`: dev7 three of
  six photos with no copy in the output, both runs exit 0; dev8 every output is one roll's photo
  whole, the run that lost the names exits 1.
- **Not in this round:** the copy modes WITHOUT a staging folder (magick writes straight to the
  final name: E-4 and A-1's no-staging variant, round 50) and copy-exif's own landings (round 43).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/wizard.py`

### MEDIUM - Modes 0/9 with a staging folder on another volume wrote a temp sibling OF a temp sibling; Ctrl+C during that copy left a full-size temp
**Issue:** `complete_keep_original`'s temp sibling (`X.tif.<id>_<hex>.tif`) was the destination of
a landing that, across volumes, made its OWN temp sibling for the copy:
`X.tif.<id>_<hex>.tif.<id>_<hex>.tif`, 26 characters more next to a path near the 260-character
limit, and a leftover shape the next run's sweep does not know (auditor A's `a06` part b). The
copy route removed its temp on an `OSError` only: a Ctrl+C during the copy of a large scan left
it next to the photo.
- **Fix:** `move_file_into_place(..., dst_is_temp=True)`: `dst` is already a temp sibling, so the
  copy goes straight into it; modes 0/9 pass it. The copy route removes its temp on ANY exception
  (`except BaseException`: remove, re-raise).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`

### For the release notes
- A file saved under the output's name while a run works (another program, or a second run into
  the same flat output folder) is no longer replaced: `ERROR (the destination appeared during
  the run - not replaced) | <name> | <path>`, exit 1, the source left as it is. `--overwrite`
  replaces what was there when the run looked, never a file saved after that.

## v3.4.0-dev7 - Audit round 41: Delete OLD_TIFFs on v3.3.0's IPTC copies; three deletes by name or path

The first round of the fixes for the audit of 2026-12-10 (the unified report's U-13 purge half,
U-05, U-22, U-04; auditors' C-2, B-1, B-6, B-3), from the plan `261211_Fable_plan_audit-fixes.md`,
round 41. Owner's answers of 2026-12-11: every default (Q5: the two record versions may be
ignored; Q21 unknown: the known_issues entry says "check your backup drive"). Reproduced with the
auditors' scripts and on copies of real Capture One exports; every new test proved failing on
dev6.

### HIGH - Delete OLD_TIFFs kept every backup of a v3.3.0 copy with IPTC, saying it was edited
**Issue:** v3.3.0 rewrote the IPTC block of every file that had one, and exiftool added
`IPTC:EnvelopeRecordVersion` (Capture One writes none: 0 of the 94 fixtures with IPTC carry it,
84 of them Capture One exports). dev6's purge gate counts what the copy ADDS (`_copy_additions`)
and refused any added `IPTC:*`: the backup of such a copy was kept for ever with `METADATA_MISMATCH
(IPTC:EnvelopeRecordVersion added) -- its copy differs from this backup without having lost
anything to it (edited after it was written?)` -- also where the copy lost nothing at all
(`DSC0001_srgb.tif`, the Nikon Z f and two more Capture One ZIPs, measured: `tiff_metadata_diff`
empty). Nobody had edited anything.
- **Fix:** `tw.IPTC_RECORD_VERSION_TAGS` (`IPTC:EnvelopeRecordVersion`,
  `IPTC:ApplicationRecordVersion`; the IIM's format version, no data of the photo) in the common
  module, next to `_DIFF_OWN`; `_copy_additions` does not count an ADDED key that is exactly one
  of them. A record version the copy lost or changed is still `tiff_metadata_diff`'s to judge
  (lost: "keep the backup"; changed: "differs"), and every other added IPTC/XMP key is a
  difference as before. The pair must still pass the pixels, the pages and the lost half.
- **Measured:** v3.3.0 mode 9 on copies of seven real fixtures in a hostile folder: dev6 kept the
  four Capture One pairs with the false sentence; dev7 deletes them and keeps the three that
  lost a tag (254, 35244, `CompressedBitsPerPixel`), each with "keep the backup".
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`

### HIGH - `move_old_backups.py` deleted the backups when `--dest` was the source
**Issue:** with `--dest` naming the source tree itself -- the same path, a junction, a `subst`
letter, a folder inside it -- each backup's "copy already on the backup" was the backup: its
SHA-256 equalled itself, and the tool removed it, `already on the backup (identical) -- source
removed`, exit 0. No copy of the uncompressed original was left (auditor B's `b02`).
- **Fix:** before anything is touched, source and dest are resolved (`os.path.realpath`: a
  junction, a `subst` letter) and a dest that is, is inside or contains the source is refused
  with exit 2. Before EVERY delete of a source, `os.path.samefile(src, dst)` (a share onto the same
  disk, a hard link): the same file is `SKIPPED: the destination IS this file -- source kept`,
  and a `samefile` that fails counts as the same file. The `.copying` file is `fsync`ed before
  its SHA-256 read-back.
- **Files:** `tools/move_old_backups.py`; `docs/known_issues.md` (backups such a run deleted,
  every version before 3.4.0-dev7: nothing on disk tells which -- check your backup drive)

### MEDIUM - A read-only backup was never deleted, and the purge said "Done." in green
**Issue:** a scan copied from a CD is read-only, and mode 9 keeps the attribute on its backup.
Delete OLD_TIFFs deleted with `Path.unlink()`: `ERROR deleting ... Access denied`, then a green
`Done. Deleted N file(s).` and True -- on every run. `move_old_backups.py --go` copied the backup,
could not delete it, `FAILED ... source kept`, exit 1, on every run. Nothing was lost.
- **Fix:** `_purge_delete` deletes with `tw.remove_file` (it clears the attribute; the gate has
  already passed and the pair was re-checked), counts the deletes that fail and returns them as a
  third element; a backup it could not delete gets its read-only attribute back. The summary
  says `Done. Deleted N file(s), FAILED M: ...` in red and `run_purge_old_tiffs` returns False
  when M > 0. The tool clears the attribute right before its delete (after the SHA-256 matched,
  set back when the delete fails), and the copy on the backup drive gets the attribute.
- **Return shape:** `_purge_delete` -> `(deleted, kept, failed)`. Callers: `run_purge_old_tiffs`
  and `tests/test_audit_round38.py` (updated); no test double replaces it.
- **Files:** `tiff_workflow/wizard.py`, `tools/move_old_backups.py`

### MEDIUM - `thumbnails --remove` deleted any JPG/PNG named `*_thumb*`
**Issue:** `--remove` finds thumbnails by NAME. Round 28 kept a `.tif` larger than `--size` (a
1200x800 `hitchhiker_thumb.tif` was a photo), but any other format was `return True` unread: a
3000x2000 `hitchhiker_thumb.jpg`, a gallery's `gallery_thumb.png`, `cover_thumb_v2.jpeg` were
deleted. And `--dry-run` did not ask at all, so it promised to remove the TIFF the real run kept
(auditor B's `b08`).
- **Fix:** `_own_thumbnail` measures every format (`magick identify -ping` under a timeout; a JPG
  or PNG by its plain path -- one image, and no `[0]` to glob a `[FINAL]` folder): larger than
  `--size` on its long side, or unreadable, is kept with the same `SKIP (not a thumbnail this
  script wrote ...)` line. The dry run calls it before its `DRY-RUN (would remove)` line, so the
  preview names what the run removes.
- **Files:** `tiff_workflow/generate_thumbnails.py`, `docs/README_generate_thumbnails.md`;
  `tests/test_backend_invariants.py` (the test that pinned "only a .tif is probed" now pins the
  probe of the other formats)

**Battery:** C13 gains a v3.3.0 Capture One pair (the Nikon Z f export compressed by `git archive
v3.3.0` in mode 9 with `--recompress-zip`): its backup is deleted, the copy unchanged.

**For the release notes:** Delete OLD_TIFFs now deletes read-only backups, and a run in which a
delete failed ends with `FAILED N` and counts as failed (a workflow that chains on it stops);
`thumbnails --remove` keeps a JPG/PNG named `*_thumb*` that is larger than `--size` (pass the
`--size` the thumbnails were made with); `move_old_backups.py` refuses a `--dest` that is or
touches the source (exit 2).

## v3.4.0-dev6 - Audit round 40: Delete OLD_TIFFs judges the tags with tw.tiff_metadata_diff (R3b)

The second half of R3 of the full audit of 01/12/2026 ("the wizard's Delete OLD_TIFFs gate and
padded conversion are to use the same function and list"), rebuilt from the code of dev5
(`AI_tools/261207_Opus_plan_R2p2-R3.md`, round 40). Reproduced with the real tools on a scan in a
hostile folder and proved failing on the code of dev5.

### HIGH - Delete OLD_TIFFs deleted a backup whose copy had lost tags
**Issue:** `_compare_tiff_metadata`, the gate that authorises DELETING a backup in `OLD_TIFFs/`
(and decides which file is Restore's compressed twin), proved pixels, dimensions and pages, and
for the metadata ran `_metadata_matches` over `_tiff_metadata_signature`: per-page SubfileType,
whether a page "had EXIF" at all, the ICC profile, the XMP/IPTC text and the sample layout. It
saw no private tag, no EXIF value, no maker note, no tag a writer invented. A copy compress wrote
before 3.4.0-dev2 -- SilverFast's 35244, PrintIM, Rating, exact EXIF values and
`crs:HealVersion` lost (`docs/known_issues.md`) -- passed, and its backup, the only full copy of
those tags, was deleted. Measured: a one-page SilverFast-like scan (35244, Rating, no XMP)
compressed by v3.3.0 itself (mode 9, `git archive v3.3.0`) in a hostile folder: the copy lacks
35244 and nothing else, and dev5's gate said `IDENTICAL` and deleted the backup. (A scan with
retouched Lightroom XMP was already kept by dev5's XMP text check: `crs:HealVersion` lost.)
- **Fix:** the metadata half of the gate is `_metadata_gate`: the sample layout of the compared
  pages (kept: a neutral RGB page written as gray has no trace in the tags, round 28), then
  `tw.tiff_metadata_diff(old, new, thumb_page=..., may_change=...)` -- the gate of every rewrite.
  The lists: none for a plain copy; `tw.PADDED_MAY_CHANGE` only for a padded copy
  (`_is_padded_copy`: every page whose depth differs went from 16 to 8 bits per sample, the rest
  of the layout equal, after the pixels were proven equal); `MAKER_NOTE_OFFSET_TAGS` by presence
  only, always (inside the comparator). `thumb_page=True` (page 0 alone, as compress's own gate
  with `--generate-thumbnail`) only on the thumbnail route. A difference is `METADATA_MISMATCH
  (<first difference>; +N more)`; a file either reader cannot read (or the call failing) is
  `METADATA_UNREADABLE (...) -- refusing purge`. Pixels and pages are unchanged
  (`_pages_identical`).
- **Strict** (owner's decision 4, 07/12/2026): a backup whose copy lost something is not
  deletable, whoever wrote the copy. The purge's line says `... -- its copy lost metadata this
  backup holds: keep the backup (docs/known_issues.md)` and, after the list of kept files, which
  versions wrote such copies and "Keep it". A refusal for another reason (unreadable, pixels,
  layout) does not point there.
- **The thumbnail rule:** a thumbnail page added, removed or regenerated is excused next to page 0
  alone -- the one image page a `--generate-thumbnail` output has (`thumbnail_safe_source` drops no
  other page). Another full-size page next to a thumbnail (a scanner's IR) used to be excused with
  its pixels and its "presence of EXIF" compared; with the comparator reading page 0 only there,
  that pair is now kept. When every page's pixels are equal nothing was regenerated: the pages
  are judged with their own tags and that verdict is final -- a copy that lost a preview page's
  tags keeps the backup (the checker's B-1: the first version of this round let such a refusal
  fall to the thumbnail rule, which compares page 0 alone, and a copy v3.3.0 wrote without its
  preview page's 35244 deleted the backup: `IDENTICAL (..., thumbnail regenerated)`). A thumbnail
  page removed is excused only when it held nothing but what a thumbnail page is made of
  (`STRUCTURAL_TAGS`, `THUMBNAIL_PAGE_MAY_CHANGE`, SubfileType); anything else on it is
  `METADATA_MISMATCH (page N (a thumbnail page the copy does not have): tag X lost)` (M-1,
  decision 4; no version of the toolkit removes a thumbnail without writing another).
- **Both ways** (the checker's M-2): `tw.tiff_metadata_diff` answers what the copy lost or
  changed. What the copy ADDS is checked as the gate did since round 16/28
  (`_copy_additions`): an ICC profile or a SubfileType other than 0 on a compared page, an XMP
  field or IPTC dataset anywhere but the History entry and the XMP toolkit's name a rewrite
  writes (`tw._DIFF_OWN`). Measured on the first version of the round: a copy with an sRGB
  profile its backup never had was `IDENTICAL` (dev5: `ICC_PROFILE_MISMATCH`).
- **Lost or edited** (the checker's M-4): the losses come first in the verdict, and only a loss
  gets "its copy lost metadata ... (docs/known_issues.md)" and the paragraph on the versions that
  wrote such copies. A copy that lost nothing but differs (a value changed, something added --
  edited after it was written) is `... -- its copy differs from this backup without having lost
  anything to it (edited after it was written?): the backup is kept -- compare the two`.
- **Behaviour changes** (the checker's M-3 and M-5, kept): a padded pair (a 16-bit backup, an
  8-bit copy with the same pixels) was always `SAMPLE_LAYOUT_MISMATCH` and is now judged, so
  such a backup can be deleted; Restore's twin that lost a tag stays beside the original
  instead of moving into `ZIP\`.
- **Restore's twin** uses the same gate: a compressed `x.tif` next to a restored `x.tiff` that
  lost a tag is no longer proven to be its copy -- it stays beside it (`KEPT BESIDE IT: ...
  (METADATA_MISMATCH ...)`) instead of moving into `ZIP\`. Nothing is deleted on either path.
- **Not changed:** `tools/move_old_backups.py` does not compare content (it moves backups to
  another drive, SHA-256-verified, and refuses one whose place is empty); the purge has no dry
  run of its own -- the review list before the question is the same `_purge_verify`.
- **Gone from the wizard:** `_metadata_matches`, `_tiff_metadata_signature`,
  `_METADATA_STRUCTURAL_TAGS`.
- **Tests:** `tests/test_round28_py_fixes.py` read `TW_FIXTURES` as the `TIFF_scans_varied` folder
  itself, the battery and every other test as the fixture root: with `TW_FIXTURES=E:\TESTE` its
  4 real-file tests were skipped (the checker's M-6). It is the root there too now.
- **Files:** `tiff_workflow/wizard.py`, `docs/known_issues.md` (Delete OLD_TIFFs before
  3.4.0-dev6, decision 47), `docs/README_convert_tiff_py.md`

## v3.4.0-dev5 - Audit round 39: the padded conversion through the compress rewrite (R3a)

The first half of R3 of the full audit of 01/12/2026 ("the wizard's Delete OLD_TIFFs gate and
padded conversion are to use the same function and list"), rebuilt from the code of dev4
(`AI_tools/261207_Opus_plan_R2p2-R3.md`, round 39; the audit's own findings were lost).
Reproduced with the real tools (ImageMagick 7.1.2-27, exiftool 13.59) on a padded scan in a
hostile folder and proved failing on the code of dev4.

### HIGH - the padded conversion lost tags and replaced the original anyway
**Issue:** `_process_single_padded` (16-bit padded -> 8-bit ZIP; the 8-bit file takes the
original's place, the original goes to `OLD_PADDED/`) copied the tags with an exiftool command
of its own, `-tagsfromfile SRC -all:all`, and checked dimensions, pages, layout and pixels --
never the tags. Round 36 had fixed exactly this copy in compress (F2-1-01, -02, -05, -06); the
padded path kept the old one. On a padded scan the 8-bit file lost SilverFast's 35244,
`MinSampleValue`/`MaxSampleValue` and every retouch area's `crs:HealVersion` (the XMP rewritten
from its printed values), had `MaxApertureValue` 2.8 for 2.8284, and gained sRGB's
`PrimaryChromaticities`/`WhitePoint` next to a ProPhoto profile -- and the run said OK.
- **Fix:** the conversion writes its tags with `tw.finish_written_tiff`, as compress does: by
  value, each block magick carried exactly left out (`carried_groups`), the page tags byte for
  byte (`carry_missing_tags`), the WRITER_INVENTED_TAGS the source lacks deleted, the page markers
  and the History entry in the same command (`+=` after the source's entries; the same Parameters
  text as before). The `%` route is `tw.backup_tiff_metadata`'s container. Then, after the
  dimension, page-count and layout checks and BEFORE the pixel gate, `tw.tiff_metadata_diff(src,
  tmp8, may_change=tw.PADDED_MAY_CHANGE)`: a difference is the new status `metadata_not_carried`
  (`FAILED: metadata not carried: <first difference> -- original preserved`, listed as failed).
  A tag nothing can carry (`Finished.lost`: a type-13 tag, a BigTIFF) is `tags_not_carried`
  (`SKIPPED: tags <codes> cannot be carried to the 8-bit file -- original preserved`), never a
  file written without it: the conversion replaces the original (mode 8's rule, decision 46).
  The swap (`_land_padded_conversion`) is unchanged.
- **What it may change** (owner's decision 3, 07/12/2026): `PADDED_MAY_CHANGE = {258, 280, 281,
  340, 341}` (BitsPerSample, Min/MaxSampleValue, SMin/SMaxSampleValue) in `common.py` next to
  `REWRITE_MAY_CHANGE`, passed as the new `may_change=` of `tw.tiff_metadata_diff`; no other
  place lists them. A tag on that list must still be there: `tw.padded_sample_values` writes the
  four sample-value tags of a page that went from 16 to 8 bits as v * 255 / 65535 (65535 -> 255)
  before the copy -- magick writes none, and carried as they are the 8-bit file would say its
  samples reach 65535; one it cannot write (a type other than BYTE/SHORT/LONG) is
  `tags_not_carried`.
- **Timeouts:** every exiftool call of the step has a size-scaled timeout (`timeout=` of
  `tw.tiff_facts`, `backup_tiff_metadata`, `finish_written_tiff`, `tiff_metadata_diff`, new and
  optional; dev4's own commands had one): a hung exiftool is `metadata_not_carried`, never a
  worker stuck without a message. Without a timeout the call is the same as before (compress).
- **The `%` route** reads the tags through `tw.backup_tiff_metadata`'s container, whose rule is
  compress's: a warning of the dump refuses the file, `[minor]` ones excepted -- an IPTC block
  edited without updating its `IPTCDigest` ("IPTCDigest is not current") is now `FAILED:
  metadata not carried: the tags cannot be read (...)` in a folder with `%`; dev4 converted it.
- **Gone from the wizard** (their only caller was this copy): `_safe_tag_source`,
  `_iptc_times_of`/`_iptc_times_kept`, `_restore_subfile_types`, `_exiftool_copy_failed`,
  `_padded_history_arg`/`_append_padded_history`. Their rules live on in the common module
  (`metadata_container_path`, `iptc_times_kept_args`, `subfile_marker_args`, `_metadata_restored`,
  `_history_assignment`); a copy exiftool only warned about ("Sorry, ... isn't writable") is
  held by the comparator: what it did not write is a difference.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `docs/known_issues.md` (the
  files earlier versions converted, decision 47)

### HIGH - a maker note identified by the Make was dropped (compress since 3.4.0-dev2; the conversion with this fix)
**Issue** (found by the round's second reader, Fable, and confirmed): the copy of
`tw.finish_written_tiff` leaves the page tags out (`--IFD0:all`; they are appended byte for
byte afterwards, round 36). magick writes no Make, so when exiftool wrote the EXIF the written
file had none, and a maker note exiftool identifies by `$$self{Make}` (Canon's; some Minolta,
Kodak, Casio, Ricoh, Samsung) was left out with exit 0 and no warning. The comparator did not
read maker notes (`_DIFF_GROUPS`), so compress mode 1 wrote `ZIP\` without Canon's MakerNote and
said OK (measured on dev4), and the padded conversion of this round did the same and replaced
the original. dev4's padded conversion kept it (its own `-all:all` copy took the Make too).
Header-identified notes (Nikon type 2, Fujifilm, Olympus) were not affected.
- **Fix:** `tw.carry_maker_note_condition(src, dst)` appends the source's Make and Model (271,
  272) byte for byte to page 0 of the written file BEFORE the exiftool command (when the page
  tags go raw); `carry_missing_tags` then finds them there. `tw.tiff_metadata_diff` reads with
  `-G0:1` and compares `MakerNotes:<maker>:<tag>` too: a maker note lost is a difference, in
  compress, copy-exif and the conversion.
- **The keys of the `-G0:1` reading** (the round's checker, B-1, before the tag): exiftool
  writes ONE group when both families have the same name (`IPTC:Keywords`,
  `Photoshop:XResolution`). The first `_diff_keys` cut the first part of every key, so those
  became `Keywords`/`XResolution`, outside `_DIFF_GROUPS`, and every gate passed a changed IPTC
  caption or Photoshop resolution. A key keeps its group when it has only two parts; a test
  changes one value in each group of `_DIFF_GROUPS` (`test_audit_round39.py`).
- **A maker note's file offsets** (the checker's S-1; owner's decision 7, 07/12/2026): with
  maker notes compared, every Nikon, Pentax, Olympus, Casio or Ricoh note with a
  `PreviewImageStart` was refused (compress `ERROR`, the conversion `FAILED`) -- the value is
  where the preview starts in the FILE, and exiftool corrects it on every rewrite (3920 -> 6786).
  `MAKER_NOTE_OFFSET_TAGS` (`PreviewImageStart`, `ThumbnailOffset`, `JpgFromRawStart`,
  `OtherImageStart`), one named list in `common.py` next to `PADDED_MAY_CHANGE`: under
  `MakerNotes:` these are held to presence only (one lost is still a difference); every other
  maker-note value must be equal. A preview that sits outside the maker note is not copied by
  exiftool at all (with or without `#`; dev4's `-all:all` lost it silently too): its
  `PreviewImageLength` comes back 0, a difference -- the file is refused, never written without it.
- **Files:** `tiff_workflow/common.py`, `docs/known_issues.md` (the files compress 3.4.0-dev2 to
  dev4 wrote: a filter on the History and the Make)

## v3.4.0-dev4 - Audit round 38: three-state reads, and the `[ ]` twin (R2, second part)

Items 10 and 7 of section 4.2 of the full audit of 01/12/2026 (the three-state reads, the `[ ]`
twin), rebuilt from the code of dev3 (`AI_tools/261207_Opus_plan_R2p2-R3.md`, round 38; the
audit's own findings were lost). The rule of round 35's `tw.source_state` -- "it cannot be read"
is not "it is not there" -- applied to the other reads where a "no" lets a file be written over,
moved or deleted, or a copy be dropped. Every call of `exists()` / `is_file()` / `isfile()` in
compress (23) and the wizard (40) was asked that question; those below were the ones where it
did. The trap: `os.path.exists`/`isfile` say False on any error, and pathlib's `exists`/`is_file`
RAISE a `PermissionError` up to Python 3.13 and say False from 3.14. All reproduced with a REAL
access-denied read (icacls: ReadAttributes denied on the file, ListDirectory on its folder;
`os.stat` raises WinError 5) and proved failing on the code of dev3, on 3.12 and on 3.14.

### HIGH - mode 8 deleted the verified copy of a source it could not read, as "the original is gone"
**Issue:** the worker's mode 8 gate asked `os.path.exists(src)` before the pixel check. A source
that could not be read at that moment (another program holding it, access denied) -- or that had
really vanished -- failed the gate as `the original is gone`, and `_move_staged` dropped the
staged copy: the copy that had passed the stream check, possibly the only one of the photo left.
Owner's decision 42 (a copy whose original is gone or cannot be read is KEPT and named) held at
the landing since round 35, not here. Reproduced end to end (real tools, source denied right
after the ZIP check): `ERROR (the original is gone - source preserved)`, the copy gone.
- **Fix:** the gate asks `tw.source_state` with what the worker read: "gone"/"unknown" return
  `ERROR (the original is gone|cannot be read now - the compressed copy was kept) | name | path`
  with `kept_copy` (never removed by the clean-up); "changed" is `SOURCE_CHANGED` and the copy
  goes, without a pixel compare of a file that is not the one read. `_delete_sources` no longer
  skips, silently, a source `os.path.exists` could not see: one that is absent is skipped, one
  that cannot be read reaches `source_state` and is `ERROR (source not deleted: it cannot be
  read now)`.
- **Files:** `tiff_workflow/compress_tiff_zip.py`

### HIGH - compress wrote onto a destination it could not read, as onto an empty name
**Issue:** `process_job` decided "SKIP (exists)" and "write through a temp sibling" with
`os.path.exists(final_dst)`; modes 0/9's plan the same. A destination that could not be read
(an earlier mode 1 copy edited since, a file of that name in a flat output) was "nothing there":
no `SKIP (exists)`, and magick was told to write straight onto it; modes 0/9 would land the copy
with a rename that replaces. Reproduced in mode 1 (real tools, the earlier copy denied):
magick could not open it (`ERROR (magick) ... Permission denied`) and the job's clean-up of its
own failed output then DELETED it -- the earlier copy was gone.
- **Fix:** `tw.presence(path)` ("file", "other", "absent", "unknown"; one function, in
  `common.py`). A destination that is "unknown" is `ERROR (the destination cannot be read -
  nothing written) | name | path`, with or without `--overwrite` -- in the worker and in the
  plan of modes 0/9; nothing is written.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`

### MEDIUM - Restore and Delete OLD_TIFFs took a file they could not read for no file
**Issue:** in the wizard, on Python 3.14 (`Path.exists`/`is_file` say False): Restore moved the
compressed twin onto a name in `ZIP\` it could not read (`_safe_move` replaces), and "Move all
back" without overwrite moved a backup over a photo it could not read; the padded conversion
chose an `OLD_PADDED` name it could not read and, without a hard link, renamed the original over
that earlier backup. On every version (`os.path.isfile` and a listing that failed): Delete
OLD_TIFFs read a folder it could not list as "no timestamped sibling" and deleted the base
backup (round 34's rule), and compared a backup with the NEXT counterpart name when the first one
could not be read. Up to 3.13 the same reads raised and stopped the wizard mid-Restore.
- **Fix:** the same `tw.presence`. Restore: a twin that cannot be read is `KEPT BESIDE IT (cannot
  read it)`; a name in `ZIP\` that cannot be read is not free (`KEPT BESIDE IT (cannot read
  ...)`); a backup or a place that cannot be read is `FAILED ... left in OLD_TIFFs` (the run
  returns False). Delete OLD_TIFFs: `_stamped_sibling` raises when the folder cannot be listed
  and counts a sibling it cannot read; `_purge_delete` keeps the backup (`KEPT (not checked:
  ...)`); a parent copy that cannot be read is the one compared and is kept with "the parent copy
  cannot be read". Padded: an `OLD_PADDED` name that cannot be read fails the file, original
  preserved. "Move all back" also finds its `OLD_TIFFs` folders by name before it stats, and
  counts with `tw.presence` (checker N-2): up to 3.13 one photo or backup that could not be read
  stopped it before the first move; now the backup is counted and said `FAILED`.
- **Files:** `tiff_workflow/wizard.py`

### LOW - a read-only attribute that could not be read was "not read-only", without a word
**Issue:** `tw.is_read_only` returned False on an `OSError`: a read-only original whose attribute
could not be read right before its swap lost it (owner's decision 6), and nothing said so.
- **Fix:** it returns None. Owner's decision for this round (07/12/2026): the swap goes on, it is
  not refused, and the file's line says `[read-only not checked]` -- on the worker's own line
  for an in-place swap, as a WARN line right after the landing in modes 0/9, the staging loop and
  copy-exif.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`

### Reproduced, no code change - the `[ ]` twin (item 7)
The plan's hypothesis ("magick reads `a[1].tif` as page 1 of `a.tif`") was worded wrong, and the
coder's first test pinned `a.tif`, which proves nothing; the round 38 checker found the real twin.
ImageMagick does not strip `[1]` out of a name: it GLOBS `[...]`, so `a[1].tif` matches `a1.tif`
and `0014 [FINAL].tif` matches `0014 F.tif`. A plain path (no `[n]` selector) globs too when the
literal file does not exist.
- **Measured** (ImageMagick 7.1.2-27 Q16-HDRI, hostile folder; the literal 1 page of 30x20, its
  glob twin 2 pages of 30x25, both ZIP TIFFs): with the literal MISSING, `magick identify <plain
  path>`, `tw.tiff_page_count` and the wizard's `_tiff_page_count` read the twin (2 pages). With
  the literal locked (opened without sharing) or denied (icacls), they fail. With the literal
  present, they read the literal.
- **Impact:** a wrong count in a message. Every gate that decides a replace or a delete fails
  closed in every state: `tw.pixel_identical` and `_tiff_dimensions`/`_compare_tiff_metadata`
  (bracket-free alias), `tw.zip_integrity` (tiffraw, `open()`), and the round 36 metadata gate
  (`open()`). A compress run whose `0014 [FINAL].tif` is moved away right before magick, with
  `0014 F.tif` beside it, ends in `ERROR (metadata not carried ...)` in modes 1 and 8 (checker).
  Nothing is written with the twin's pixels.
- **Not changed this round:** routing every magick read through a bracket-free input
  (`tw.magick_input`) is the owner's decision, left for later.
- **Test:** `tests/test_audit_round38.py` `test_the_glob_twin_of_a_bracketed_name` (normal /
  locked / denied / missing, for `a[1].tif` + `a1.tif` and `0014 [FINAL].tif` + `0014 F.tif`),
  and the Restore twin of a `[FINAL]` name judged on its own pixels (the wizard's alias).

Not in `known_issues.md` (decision 47): none of these changed the content of a file the toolkit
wrote; what they did was write over, move or delete another file, or drop a copy, and none
leaves a mark to search for.

Tests: `tests/test_audit_round38.py` (real tools, real access-denied reads, hostile folders) and
`tests/test_backend_invariants.py` `TestAuditRound38ThreeStates`.

## v3.4.0-dev3 - Audit round 37: what the gates see (R2, second part)

R2 part 2 of the fixes of the full audit of 01/12/2026, items 5, 6 and 9 of section 4.2 (the
copy proof by checksum, the sample format, the thumbnail). The plan and the final report of that
audit were lost with the C: disk; these three items were rebuilt from the code of dev2
(`AI_tools/261207_Opus_plan_R2p2-R3.md`, round 37) and each reproduced with a test before the fix.
Items 7 and 10 (the `[ ]` twin, the three-state reads) are round 38.

### HIGH - modes 0/9 landed a copy with a damaged Deflate strip, and archived its original, OK
**Issue:** `tw.zip_integrity` was `magick <file> null:` alone, and modes 0/9 land the copy and
move the original to `OLD_TIFFs/` on that gate alone. One byte flipped in the middle of a strip
of a ZIP that magick wrote: the decode exits 0 with other pixels (libtiff stops inflating when it
has the bytes it needs). Reproduced end to end in mode 9: `OK (Uncompressed -> ZIP)`, `1
original(s) archived in OLD_TIFFs`, the damaged copy under the photo's name. `tiffraw.check_deflate`
(round 36, written for this) was called by nothing. Mode 8 and the in-place swap were saved by
their pixel gate; the check of the final file before mode 8's delete was the decode alone.
- **Fix:** `zip_integrity` first inflates every Deflate strip or tile of every page to its end,
  Adler-32 checked, to exactly the page's size (`tiffraw.check_deflate`), and requires page 0 to
  be one of them; then the decode. A `TiffRawError`/`OSError` is False; a page that is not
  Deflate is left to the decode. One function: every caller (modes 0/9 before the archive, mode
  8 before the pixel gate and again on the final file before the delete, the in-place swap,
  the restore after Ctrl+C) gets it unchanged. Cost: ~0.95 s per call on a 45 MP 16-bit RGB
  (208 MB ZIP, warm cache; the decode is 1.16 s), so ~2.1 s instead of ~1.2 s; mode 8 calls it
  twice. Not changed (the plan's recommendation, which the owner accepted on 07/12/2026):
  `move_file_into_place` with `verify=None`
  still compares by MD5 only when the destination exists or a delete follows (decision 9): the
  new copy of modes 1-7 replaces nothing and its original stays.
- **Files:** `tiff_workflow/common.py`, `tests/test_audit_round37.py`,
  `tests/test_backend_invariants.py`

### HIGH - a signed or 32-bit integer TIFF was rewritten in another sample format, mode 8 OK
**Issue:** the sample layout the rewrite gate compares was class/samples/bits/alpha; SampleFormat
was not read. ImageMagick 7.1.2-27 Q16-HDRI (measured, II and MM): int16 and int8 come out
unsigned, uint32 comes out float, float16 comes out uint16 -- same class, samples and bits -- and
its compare says AE 0 for all but float16. Mode 8 replaced a signed 16-bit file with an unsigned
one (other values) with an OK. float32 keeps its format.
- **Fix:** `-SampleFormat#` is read with the other facts (one exiftool read, as before) and the
  layout is `class/spp/bits/format/alpha` (format absent = 1, TIFF 6.0; one number when every
  sample has the same); `tiff_sample_layout_kept` compares it, so such a write is `ERROR (sample
  layout changed: ... - output dropped, original untouched)`, in compress and copy-exif
  `--compress-zip`. `--recompress-zip` takes only unsigned integers as candidates
  (`RecompressFacts.sample_format`, read with the predictor): a signed or float ZIP stays the SKIP
  of an already compressed file it always was, not an ERROR after the write (checker S-2).
  `docs/known_issues.md` has the files the old versions wrote this way and how to find their
  originals. `tw.layout_alpha` reads the alpha field for `magick_keep_type_args` and
  `associated_alpha_rewritable`. The wizard's mirror (`_tiff_sample_layout`,
  `_sample_layout_diff`, the Delete OLD_TIFFs and padded gates) reads and compares `fmt` too, the
  padded conversion included (it changes the depth on purpose, never the format).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `tests/test_audit_round37.py`,
  `tests/test_backend_invariants.py`, `tests/test_round28_py_fixes.py`

### MEDIUM - page 1 of a --generate-thumbnail output was never looked at
**Issue:** with a thumbnail, the layout gate compares page 0 only, `tiff_metadata_diff` pairs
page 0 only, and `thumb_output_matches_source` checks the page COUNT and page 0's pixels. A
second page that is not the reduced page this run wrote -- full size, or marked PAGE -- passed.
Reproduced: page 1 re-marked SubfileType 2 after the write, mode 8 OK.
- **Fix:** `tw.thumbnail_page_problem(path, thumb_size, marked=)`, read with tiffraw: two
  pages, page 1 no larger than `--thumb-size` on either side and SubfileType 1; checked right
  after the metadata gate, before the pixel gates and any swap, in every mode, `ERROR (thumbnail
  page not as written: <what> - output dropped, original untouched)`. When exiftool reported the
  markers failed (the line already says `[thumb marker failed]`) only the size is checked.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tests/test_audit_round37.py`, `tests/test_backend_invariants.py`

### LOW - checker of round 37: a malformed tiled TIFF escaped the stream check as another exception
**Issue:** `tiffraw._chunks` read TileWidth/TileLength without checking them: TileWidth without
TileLength was a `TypeError`, TileWidth 0 a `ZeroDivisionError`, a TileWidth with no value an
`IndexError` -- past `zip_integrity`'s `except`. It never accepted, but the restore after Ctrl+C
logged `RESTORE FAILED` and left such a file in the photo's place, where dev2's decode failed and
put the original back.
- **Fix:** `_chunks` refuses a missing or non-positive tile size and a page of size 0 with
  `TiffRawError`, and `check_deflate` turns any `ValueError`/`TypeError`/`IndexError`/`KeyError`/
  `ZeroDivisionError`/`OverflowError` of a malformed file into `TiffRawError`: `zip_integrity` is
  False, `thumbnail_page_problem` says unreadable. The wizard's `_sample_layout_diff` names a
  missing `fmt` with `.get` instead of a `KeyError` (N-1).
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`, `tiff_workflow/wizard.py`,
  `tests/test_backend_invariants.py`, `tests/test_round28_py_fixes.py`

## v3.4.0-dev2 - Audit round 36: what a rewritten TIFF carries (first part)

R2 of the fixes of the full audit of 01/12/2026 (`AI_tools`, local: the final report and the plan
`261202_Fable_plan_audit-fixes.md`, items 0-4, 8 and 11 of section 4.2; items 5-7, 9 and 10 -- the
copy proof by checksum, the sample format, the `[ ]` twin, the thumbnail and the three-state reads
-- are the second part). Owner's decisions 2, 3, 40, 44 (measured), 45, 46, 47, 5 (measured only).
New: `tiff_workflow/tiffraw.py`, a TIFF reader of the standard library (the IFDs and the bytes of
their tags, the Deflate check of every strip, tags appended to a file this run wrote), checked
against tifffile in `tests/test_tiffraw.py`.

### HIGH - F2-1-01: private tags (and the tags of pages 1+) were lost, and mode 8 replaced the original without them, OK
**Issue:** ImageMagick drops every tag it does not know and the `-tagsfromfile -all:all` copy
puts back only what exiftool knows: SilverFast's 35243/35244 (the film), PrintIM, Rating, a mask
page's Software, PageName, Min/MaxSampleValue, Padding... (measured on 91 real TIFFs). "Metadata
restored" meant "exiftool exited 0"; nothing read the result. Mode 8 has no backup.
- **Fix:** the tags of the page directories (IFD0..IFDn) are no longer copied by exiftool; every
  tag a source page has and the written page lacks is appended byte for byte, in the source's
  type, by `tiffraw.append_tags` (`tw.carry_missing_tags`, called by `finish_written_tiff`: a new
  IFD at the end of the file, flushed, then the one pointer swapped; only on the file this run
  wrote). What cannot be carried (a pointer the copy did not write, a type-13 tag, a BigTIFF
  output) is `Finished.lost`: mode 8 and the in-place swap of modes 2/5 -> `SKIP (private tags
  <codes> would be lost - original untouched)`, the rest -> `WARN (ZIP ok) [private tags lost:
  <codes>]` (decision 46). Then the gate `tw.tiff_metadata_diff` (decision 45), in EVERY mode,
  before the pixel gates: every tag of every source page on the written page with the same value
  (`REWRITE_MAY_CHANGE`: what a rewrite may change, one list), and every XMP/IPTC/EXIF/GPS/
  Interop/Photoshop field of exiftool's reading of the two files; `ERROR (metadata not carried:
  <the first difference> - output dropped, original untouched)`, nothing archived (prefixed
  `metadata restore failed - ` when exiftool reported the copy failed: in modes 0/9 and the
  copy modes that was a `WARN (exiftool failed, ZIP ok)` with the file lacking its metadata).
  A file it cannot read is a difference.
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`,
  `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_auditfix_r2_fidelity.py`, `tests/test_tiffraw.py`

### HIGH - F2-1-02: the copy rewrote the XMP magick had carried intact and dropped crs:HealVersion (decision 2)
**Issue:** the written file already held the source's XMP packet byte for byte; `-all:all`
rewrote it, and every Lightroom retouch area lost its `HealVersion`.
- **Fix:** a block ImageMagick carried exactly is left out of the copy (`tw.carried_groups`,
  read with tiffraw: the XMP packet, every page's ICC profile, the IPTC datasets, the Photoshop
  resources -- 91 of 91 real TIFFs for the first three, all 13 for the last; the IPTC datasets of
  a big-endian file typed LONG are byte-swapped by magick, so that block is copied as before).
  The History entry is then `+=` (the source's entries kept, this one after them); `=` stays when
  the XMP is copied (`_history_assignment(append=)`; jxl-photo #531).
- **Files:** `tiff_workflow/common.py`, `tests/test_auditfix_r2_fidelity.py`,
  `tests/test_io_rewrites.py`

### MEDIUM - F2-1-05: EXIF copied through its printed value (decision 2)
**Issue:** `-all:all` copies the printed value: MaxApertureValue 2.8284 -> 2.8, FocalLength 6.62
-> 6.6, an enumerated value exiftool does not know vanished.
- **Fix:** `-all:all#` (by value), in the copy and in the metadata container of the '%' route.
- **Files:** `tiff_workflow/common.py`, `tests/test_auditfix_r2_fidelity.py`

### MEDIUM - F2-1-06: sRGB primaries and ColorSpace=65535 written into ProPhoto/Adobe RGB masters (decision 3)
**Issue:** ImageMagick's writer stamps sRGB's PrimaryChromaticities/WhitePoint on every RGB page
(70 of 91 real files) and exiftool adds ExifIFD ColorSpace/ComponentsConfiguration when it rebuilds
the EXIF directory; the copy never took anything out.
- **Fix:** `WRITER_INVENTED_TAGS` (`IFDn:WhitePoint`, `IFDn:PrimaryChromaticities`,
  `ExifIFD:ColorSpace`, `ExifIFD:ComponentsConfiguration`, `IFD0:YCbCrPositioning`) are deleted in
  the copy's own command on every page where the SOURCE lacks them (`tiff_facts().present`, read in
  the read every file already had); what the source has stays.
- **Files:** `tiff_workflow/common.py`, `tests/test_auditfix_r2_fidelity.py`

### MEDIUM - F2-1-08: the '%' route carried less than the direct one
**Issue:** the metadata container (`backup_tiff_metadata`) was dumped with `-q -q` (no warning
seen) and without `-unsafe`: `ExifIFD:CompressedBitsPerPixel` was lost only in a folder with '%'.
- **Fix:** one `-q`, `-all:all#`, `-unsafe`; a warning of the dump refuses the write (`ERROR
  (metadata container failed - write refused)`), except exiftool's `[minor]` repairs (3 of 91 real
  TIFFs say "Fixed incorrect URI for xmlns:MicrosoftPhoto"). The YCbCrPositioning the container
  adds is one of the invented tags.
- **Files:** `tiff_workflow/common.py`, `tests/test_auditfix_r2_fidelity.py`

### LOW - F2-1-12: the mode-8 error did not say which gate failed
**Issue:** a pixel difference read `ERROR (ZIP integrity check failed - source preserved)`.
- **Fix:** mode 8 names the gate (`metadata restore failed`, `ZIP integrity check failed`, `the
  original is gone`, `pixel check failed`), and so does the in-place swap of modes 2/5 (`in-place
  verification failed: ZIP integrity check` / `: pixel check`). The other cosmetic changes of the
  finding (MM -> II, PageNumber, FillOrder, X/YPosition) stay: they are in `REWRITE_MAY_CHANGE`.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_backend_invariants.py`

### LOW - F2-2-07: a folder named "Error opening file" made every copy-exif TIFF an error
**Issue:** the phrase was searched in exiftool's whole output, and its ordinary warning carries
the TIFF's path.
- **Fix:** `tw.without_paths(text, paths)` takes the command's paths out (both separators, any
  case) before a phrase is judged: copy-exif's EXIF copy, `_metadata_restored`, the History check
  of `finish_written_tiff`, the container's warnings.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_auditfix_r2_fidelity.py`

### LOW - review of round 36: the new gates, tightened before they shipped
**Issue:** found by the reviewer in the code of this round, none of it in a released version.
(1) The gates after `tiffraw.append_tags` do not see every byte of the IFD it writes: of 588
one-byte changes of a new IFD, modes 0/9 accepted 143 and mode 8 126 -- padding bytes, tags only
the writers add, and structural entries libtiff decodes the same pixels through. (2) The
comparator's 1e-6 tolerance applied to whole numbers too (a LONG 30123456 "equal" to 30123457),
and a rational n/0 carried byte for byte differed from itself (NaN), so such a file was an ERROR
for ever. (3) In mode 8 and the in-place swap, a copy exiftool could not make (status 0, "Error
opening file") read `SKIP (private tags 34665 would be lost)`, exit 0, instead of the ERROR.
(4) Offsets typed LONG (KodakIFD, LeafSubIFD, GlobalParametersIFD, the old-JPEG tables) would
have been appended as dangling pointers.
- **Fix:** (1) `append_tags` reads the file back (`_verify_appended`): every old tag as it was,
  every new one as asked, nothing else, the other pages untouched -- otherwise the pointer goes
  back to the old IFD and the tags are reported not carried; a write that fails is reported the
  same way. (2) `_same_tag`/`_same_value`: the same bytes are the same tag; whole numbers
  exactly; the tolerance for RATIONAL/FLOAT/DOUBLE and non-whole printed numbers only. (3) the
  SKIP only when the copy itself did not fail. (4) those codes are in `tiffraw.POINTER_TAGS`.
- **Files:** `tiff_workflow/tiffraw.py`, `tiff_workflow/common.py`,
  `tiff_workflow/compress_tiff_zip.py`, `tests/test_tiffraw.py`,
  `tests/test_auditfix_r2_fidelity.py`, `tests/test_backend_invariants.py`

### Records: `docs/known_issues.md` (decision 47)
A new page: the files earlier versions wrote that lost something, how to find them by their
`xmpMM:History` and what to do.

## v3.4.0-dev1 - Audit round 35: landing, swap and delete in the backends

R1 of the fixes of the full audit of 01/12/2026 (`AI_tools`, local: the final report and the plan
`261202_Fable_plan_audit-fixes.md`). Owner's decisions 6, 7, 9, 16, 40 and 42.

### HIGH - F1-1-01: mode 8 replaced a TIFF saved again during the run with the compressed OLD version (and deleted a re-exported .tiff)
**Issue:** the staged files of a group wait for the whole group; a TIFF exported again in that
window was replaced by the staged copy of the version read before (`OK`, exit 0, with the old
version's date), and with `.tiff` + `--delete-source` the new `.tiff` was deleted. Only modes
0/9 compared the original with the one read, and only at planning.
- **Fix:** one comparison, `tw.source_state(path, length, mtime_ns)` -> `same` / `changed` /
  `gone` / `unknown`. The worker records the source (`os.stat`) before its first read and returns
  it in `JobResult.src_length/src_mtime_ns` (modes 0/9: the plan's record, checked by the worker:
  `ERROR (the original changed after it was planned - left as it is)`). Right before every swap
  over a source (`_move_staged` when the destination is the source or a delete follows, the
  worker's in-place swap of modes 2/5, `complete_keep_original`) and right before mode 8's
  `remove_file`, the source must be `same`: `changed` drops the copy and is `ERROR (the original
  changed while it was being compressed - left as it is)` (the delete: `ERROR (source not deleted:
  it changed after it was compressed)`), the OK taken back, exit 1.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tests/test_auditfix_r1_landing.py`, `tests/test_backend_invariants.py`

### HIGH - F1-1-03: modes 0/9 deleted the compressed copy of an original that vanished (decision 42)
**Issue:** `complete_keep_original` told "changed" and "vanished" apart in nothing: an original
moved away by another program during the group had its verified copy deleted, and nothing of the
photo was left anywhere.
- **Fix:** `gone` (and `unknown`: cannot be read now) keeps the copy where it is -- the temp
  sibling next to the photo, or the staged file -- never under the photo's name (in modes 0/9 it
  passed the decode gate only), and the error names it: `the original is gone - the compressed
  copy was kept: <path>`. The same in mode 8, mode 2/5 in place and copy-exif in place. The path
  leaves `run.temp_files` and goes to `run.kept_copies`, which the interrupt clean-up keeps
  (`cleanup_run_files(keep=)`); the next run does not sweep it (its source is missing).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_auditfix_r1_landing.py`

### HIGH - F1-1-02: a copy from a staging folder on another drive was checked by its size only (decision 9)
**Issue:** `move_file_into_place` copied the staged file next to the destination and compared
the sizes: a copy with the right size and wrong bytes took the original's place (a file that did
not decode, in mode 8) or authorised deleting the `.tiff` (a broken ICC profile).
- **Fix:** the copy route compares the MD5 of the temp sibling with the staged file
  (`tw.same_file_bytes`) before the rename whenever the copy replaces a file or a delete follows
  (`verify`: `None` = the destination exists; `True` from `complete_keep_original`, every landing
  of mode 8 and of a run with `--delete-source`, copy-exif in place). A copy that differs:
  `copy does not match the staged file`, the temp sibling removed, the staged file kept.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_auditfix_r1_landing.py`

### HIGH - F1-1-05: modes 1-7 with --overwrite deleted the good copy of an earlier run when the source was damaged
**Issue:** without a staging folder, magick wrote straight onto the existing destination; when it
failed to read a damaged source, the backend removed `write_dst` -- the earlier run's good copy.
- **Fix:** an existing destination without staging is written through a temp sibling
  (`overwrite_final`) and renamed over it only after the gates; the 260-character guard counts
  the temp name when `--overwrite` meets an existing destination.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_auditfix_r1_landing.py`,
  `tests/test_backend_invariants.py`

### HIGH - F1-3-06: copy-exif --compress-zip in place landed the ZIP over a TIFF saved again meanwhile, with the new date
**Issue:** `_move_staged` compared nothing, and stamped the landed ZIP with the date of the file
at the TIFF's name at that moment.
- **Fix:** `PairResult.src_length/src_mtime_ns` record the TIFF as the ZIP step reads it (after
  the EXIF write, which keeps the date); in place the landing checks `tw.source_state` first
  (`changed`: `ERROR (the TIFF changed while it was being compressed - left as it is)`, the staged
  ZIP dropped; `gone`: kept and named), and the landed ZIP takes the recorded date.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_auditfix_r1_landing.py`

### MEDIUM - F1-3-05: copy-exif --output-dir killed after the copy left a TIFF without EXIF under its final name
**Issue:** the TIFF was copied straight to its final name and the EXIF written after; a run
killed in between left a copy without EXIF that every later run skipped (`SKIP (exists in
OutputDir)`, exit 0).
- **Fix:** the copy and its EXIF go to a temp sibling of the destination, renamed onto it when
  complete (`land_copy`); the sweep of a later run knows that shape.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_auditfix_r1_landing.py`,
  `tests/test_backend_invariants.py`

### LOW - F1-1-14: the drive letter decided whether two folders were on one volume
**Issue:** `_same_volume` compared drive letters: a junction or mount point to another disk
failed every landing (`WinError 17`), and `subst` / `\\localhost\C$` / `\\?\` names of one disk
took the copy route.
- **Fix:** `_same_volume` is gone: `move_file_into_place` tries the rename first and takes the
  copy route only on EXDEV / Windows' `ERROR_NOT_SAME_DEVICE` (17); any other failure is the
  error, with nothing copied. Tests replaced `_same_volume` by a double of the rename that fails
  between folders with EXDEV (`other_volume`).
- **Files:** `tiff_workflow/common.py`, `tests/test_backend_invariants.py`,
  `tests/test_auditfix_r1_landing.py`

### LOW - F1-1-06: a staged file or temp sibling that vanished before its landing stayed counted OK
**Issue:** `_move_staged` and `_archive_originals` skipped it without a word: `Done: 2 OK`, exit
0, the photo still uncompressed.
- **Fix:** `ERROR (not landed) | <name> | the compressed file is gone before it could land: ...`,
  the OK taken back, the source unlanded (so mode 8 never deletes for it). The same in copy-exif.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_auditfix_r1_landing.py`

### LOW - F2-2-05: a second Ctrl+C during the clean-up left the original in OLD_TIFFs
**Issue:** `cleanup_after_stop` removed the temporaries first and put the originals back last; a
second Ctrl+C in between ended the clean-up silently (exit 130), the original in `OLD_TIFFs`.
copy-exif's clean-up had no `try` at all (a traceback).
- **Fix:** the originals of `run.moved_originals` come back FIRST, with SIGINT ignored for that
  step; one that cannot come back is named (`ORIGINAL LEFT IN OLD_TIFFs: <path>`); a clean-up cut
  short says so. copy-exif's clean-up is guarded the same way.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_ctrl_c.py`, `tests/test_backend_invariants.py`

### LOW - decision 16: a run that left an original stranded ended with exit code 0
**Issue:** the STRANDED lines are WARN; a scheduled preset never showed them.
- **Fix:** `run_modes` ends with exit 1 while an original is still stranded (not restored), its
  last line `exit 1: N original(s) stranded in OLD_TIFFs - run with --restore-stranded`.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_auditfix_r1_landing.py`

### LOW - decisions 6 and 7: a read-only original lost the attribute, and IMG.TIF became IMG.tif
**Issue:** the swap clears the read-only attribute and the new file did not get it back; the
output name is always `<stem>.tif`, so an upper-case extension changed in place.
- **Fix:** after the swap over a read-only original (modes 0/9, mode 8, mode 2/5 in place,
  copy-exif in place) the attribute is set again, after the date; an output that takes its
  source's place takes the source's spelling (`_plan_jobs`). A `.tiff` written as `.tif` is
  unchanged.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_auditfix_r1_landing.py`

### Tests of three protections another layer also gives (decision 40)
F3-4-01, F3-4-03, F3-4-04: the audit's mutants Z02 (`_move_staged`'s `unlanded_srcs` filter), Z22
(`_keep_original_job`'s `SKIP (exists)`) and Z29 (`_remove_default_staging` removes only an empty
folder) lived. Each is now called directly (`TestRedundantLayers`).

### Development versions
`TOOLKIT_VERSION` takes `-devN` between releases (a git tag only, as jxl-photo's); the wizard's
release check reads it as a test version (`_version_key`).

### Found by the review of the round, fixed before the commit
- **MEDIUM - with a staging folder on another drive the source was compared only BEFORE the
  copy.** `_move_staged` (compress and copy-exif) called `tw.source_state` and then the landing,
  which on the copy route copies the staged file next to the destination and compares its MD5
  before the rename: seconds for a large file. A TIFF saved again in that time was replaced by
  the copy of its old version (OK, exit 0), and the copy of one that vanished landed on its empty
  name. **Fix:** the comparison is handed to the landing (`land_staged_file` /
  `move_file_into_place(..., recheck=)`), which asks right before each rename onto the
  destination: the one tried first and the one that ends the copy route. Refused there, the temp
  sibling goes, and the caller does what it did before (`changed`: the staged copy goes;
  `gone`: it is kept and named). **Files:** `tiff_workflow/common.py`,
  `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_auditfix_r1_landing.py`
- The last line of a run WITH `--restore-stranded` that could not put an original back (two
  backups claim one place) asked to "run with --restore-stranded": it now says `this run could
  not restore them: see the STRANDED lines above`.
- `docs/README_copy_exif.md` said a read-only TIFF keeps the attribute after copy-exif
  `--compress-zip`: exiftool does not write into a read-only TIFF at all (`ERROR (exiftool
  EXIF)`, as before this round), so that landing is never reached.

## v3.3.0 - Audit round 34: what a held file, a killed run and an old backup left behind

From the planner's pending list of 27/11/2026 (`AI_tools`, local): a mode-8 probe and an exiftool
probe run on v3.2.1, and items carried over from the reviews of v3.1 and v3.2.

### MEDIUM - compress mode 8: a file another program held open was reported OK and error, and its staged file stayed
**Issue:** `--mode 8 --delete-source --staging-dir`, two files held open by another program
(run on v3.2.1): every line said `OK (...) [SOURCE DELETED]` -- printed by the worker before
anything was deleted, and for a `.tif` in place, where mode 8 never deletes anything. The held
`.tif` could not be replaced: `ERROR (move exception)`, yet still counted OK (`Done: 3 OK ...
2 errors`), and its staged file stayed in the user's staging folder for ever. The held `.tiff`
landed as `.tif` and could not be deleted: `ERROR (failed to delete source after move)`, which
did not say that both files were there. The photos themselves were safe.
- **Fix:** the worker never says `[SOURCE DELETED]`: the delete is the line `-> Deleted N source
  file(s)` written after it happened. A new `Run.uncount` (both backends) takes back the OK/WARN
  of a file whose landing failed (`_move_staged`, modes 0/9's `ERROR (keep original)`, copy-exif's
  `ERROR (move failed)`), on the caller's thread and only for a line that was counted. The
  failed move's line says `not landed: <name> is as it was before the run` (copy-exif: `EXIF
  copied, the TIFF stays uncompressed`, or with `--output-dir` `nothing written to <folder>`),
  and the staged file is dropped -- only while its source is a file (otherwise it is kept and
  the line says where). The undeleted source: `ERROR (source not deleted: <error>) | b.tiff |
  its compressed copy b.tif is in place, both files are there`.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_audit_round34.py`, `tests/test_backend_invariants.py`, `tests/test_ctrl_c.py`,
  `tests/test_regression_classes.py`

### MEDIUM - Delete OLD_TIFFs and move_old_backups.py: a timestamped backup was left behind without its base
**Issue:** modes 0/9 archive an original as `photo_YYYYMMDD_HHMMSS.tif` when `OLD_TIFFs\photo.tif`
is already there (the base is an OLDER original). The wizard's Delete OLD_TIFFs paired every
backup with the file of its own name: the stamped one -- the original of the file in place --
was an orphan and kept, while the base was compared and deleted. From then on the stamped backup
had no base next to it, every compress run printed `STRANDED` for it, and `--restore-stranded`
would have put `photo_20260805_101500.tif` into the folder as a new photo. A `.tiff` backup of a
`.tif` output was an orphan too. `tools/move_old_backups.py` moved renamed backups first, but one
that was skipped (a different file of its name on the backup drive) still let its base go.
- **Fix:** one rule in `tiff_workflow/common.py`: `STAMPED_BACKUP_RE`, `PADDED_RENAMED_RE`,
  `backup_base_stem`, `backup_counterparts` (`find_stranded_originals` now stands on them,
  behaviour unchanged). Delete OLD_TIFFs checks a backup against the first file in place of
  those counterparts -- and, for a stamp-shaped name whose base backup an earlier version
  deleted, against `<base>.tif/.tiff`: the content gate decides, never the name. The group rule,
  read on the disk at delete/move time in the wizard and in the tool: stamped/renamed backups go
  first, and a base goes only when no renamed sibling of it is left (`KEPT (its timestamped
  sibling <name> is still here)`). An older base that does not match the file in place stays a
  MISMATCH: it is the only copy of that version. `move_old_backups.py` imports the common module
  from the installation (its own folder, as in the owner's `_LOCAL`, or the folder above; neither
  -> exit 2 with the reason).
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `tools/move_old_backups.py`,
  `tests/test_audit_round34.py`, `tests/test_regression_classes.py`

### MEDIUM - what a killed run left next to the photos stayed, and exiftool's temp file failed every later run
**Issue:** a run that is killed (not Ctrl+C) leaves its staged file, the temp sibling of an
in-place write, exiftool's `<name>_exiftool_tmp` and its temp files. With `x.tif_exiftool_tmp`
there, every later exiftool write of `x.tif` fails (`Temporary file already exists`): copy-exif
reported `ERROR (exiftool EXIF)` on that photo on every run until someone deleted it by hand.
- **Fix:** `tw.sweep_leftovers`, called by compress after its plan and by copy-exif per group,
  removes such a file only when all five hold: it is exactly a leftover shape of a file THIS run
  writes in that folder (or a metadata container `tw_<16 hex>.mie` there), its run id is another
  run's, it is a regular file and not a link, it is at least `LEFTOVER_MIN_AGE_S` (one hour, a
  safety constant) old by its write AND creation time, and its source is a file right now. What
  is kept is reported; `--dry-run` says `Would remove`. The toolkit's own temp files older than
  an hour go from the temp folder. A `--staging-dir` is shared by presets of different folders
  and a staged file waits there until its group ends: an earlier run's files there are reported
  (`NOTE: N file(s) ... left in the staging folder by an earlier run`), never removed.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_audit_round34.py`, `AGENTS.md`

### LOW - associated, non-opaque alpha: an ERROR on every run for a file nothing is wrong with
**Issue:** v3.2.0 made it a SKIP only for a `--recompress-zip` candidate. An uncompressed TIFF
with associated alpha that is not opaque (ImageMagick would change the alpha) was still `ERROR
(... refused)`, exit 1, on every run -- in compress and in copy-exif `--compress-zip`, where the
copy in `--output-dir` was dropped too.
- **Fix:** compress: `SKIP (not rewritten - associated alpha that is not opaque: ImageMagick would
  change it)` in every mode. copy-exif: the EXIF is in, `OK+SKIP-ZIP (associated alpha that is
  not opaque)`, the copy kept; `_zip_staged` returns a `ZipStaged(error, skip)`. Proved on a crop
  of the owner's real associated-RGBA scan and on a synthetic one.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_audit_round34.py`, `tests/test_backend_invariants.py`, `tests/test_round28_backends.py`

### LOW - '%' in the temp folder refused every file with '%' in its name
**Issue:** the metadata container went to the temp folder only; with a '%' in its path
(exiftool expands '%' in `-o` and `-tagsfromfile`) every '%'-named file was refused. Fail
closed, but on such a machine those photos could never be compressed.
- **Fix:** `tw.metadata_container_path`: the first folder whose path has no '%' -- the temp
  folder, the staging folder, the photo's folder -- else the refusal of before. The wizard's
  `_safe_tag_source` asks the same function.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `tests/test_audit_round34.py`

### Smaller
- **Menu:** `u` is the menu's `U` (a choice is matched without case on both screens, and returned
  as written); the "new release" line follows the newest answer of the background check (a
  retired release was advertised for the whole session); menu 4 without network keeps the
  known notice. (`tiff_workflow/wizard.py`, `tests/test_release_notice.py`, `tests/test_wizard_ui.py`)
- **Summary:** the Advanced options a run edited are listed (`[compress] --magick-timeout = 180`);
  a value the command line would drop is shown `(ignored: not valid)`. (`tiff_workflow/wizard.py`)
- **Thumbnail size:** `"size": 16` in the settings file passed its spec and stopped every run
  of generate_thumbnails with exit 2. The range is now in `size`'s `P` (32-4096, its one copy);
  the settings-file readers check a number against its parameter's range too
  (`tw.overlay_checked`), and the wizard asks the range from the table.
  (`tiff_workflow/common.py`, `tiff_workflow/generate_thumbnails.py`, `tiff_workflow/wizard.py`,
  `tests/test_settings_overlay.py`)
- **Tidy (9c):** the rule of a renamed backup has one copy (above).

### Found by the review of v3.3.0, fixed before the release
- 🟠 **MEDIUM - the new leftover cleanup could delete a photo by its name alone.**
  **Issue:** a folder holding `scan.tif` and the owner's own `20190815_201908151430_scan.tif` (a
  date and a time put in front by a renaming tool; digits are hex) -- any run that wrote
  `scan.tif` removed the second photo once it was an hour old: it had the staged shape, and the
  five conditions above all held. Found by the reviewer's probe before anything was published.
  - **Fix:** a sixth condition: the 8 + 12 hex characters are not all digits. Such a name is no
    leftover -- neither removed nor reported -- and the toolkit never writes one (`_name_hex`
    draws again; the wizard's padded conversion uses the same name builder). exiftool's
    `_exiftool_tmp` of a staged file or a temp sibling is now that file's leftover (it matched no
    shape and stayed).
  - **Files:** `tiff_workflow/common.py`, `tiff_workflow/wizard.py`, `tests/test_audit_round34.py`,
    `AGENTS.md`, `docs/README_compress_tiff_zip.md`
- 🟡 **LOW - the review screen's `From` column said `-` for every row** (the remembered workers,
  staging folder and exclusions never said `last run`), and an unedited row kept the default of
  the first folder after `b` to another one (mode 2's `ZIP_flat`). An unedited row now takes its
  default again on every draw and says where it comes from. (`tiff_workflow/wizard.py`,
  `tests/test_review_screen.py`)
- 🟡 **LOW - mode 2 into its own input folder:** the confirmed answer was replaced by
  `<input>\ZIP_flat` while the row said `you`. The screen refuses it with a sentence (it would
  recompress every TIFF in place with no backup; mode 9 is the in-place mode with a backup).
- 🟡 **LOW - an unattended mode-8 preset kept `[DELETES SOURCES]`** after the yes took
  `--delete-source` out, and a No did not put it back. The label follows the lines (`[REPLACES
  IN PLACE]`), the yes keeps the lines as saved and a No restores them exactly; `[U]` on a
  manifest preset says it cannot be allowed. (`tiff_workflow/wizard.py`,
  `tests/test_preset_unattended_replace.py`)
- 🟡 **LOW - `--recompress-zip`'s no-gain memory ignored `--zip-level`:** a file that did not
  shrink at level 3 was never tried at 9. Entries list their levels (`zip_levels`); a v3.2 entry
  counts as level 7, what v3.2 wrote. (`tiff_workflow/compress_tiff_zip.py`,
  `tests/test_backend_invariants.py`)
- **Tests:** the two "the staged file stays while its source is gone" branches and the modes 0/9
  uncount had none (their mutants survived the suite); they have now.
- **Smaller:** two line continuations lost to the heredoc trap restored; the staging-folder NOTE
  has one copy (`tw.report_staged_leftovers`); the docs say what a second run over a folder still
  in its first run's group does.

## v3.2.1 - Audit round 33: Python 3.13 writes a program's input from a thread

Found by running the whole suite once per installed Python, 3.9 to 3.15 (2026-11-27): the rule
of round 21 failed on 3.13, 3.14 and 3.15, and the suite itself no longer ran on 3.9.

### LOW - wizard, Python 3.13+: every exiftool call started a thread
**Issue:** round 21 took every reader thread out of the tool calls: under memory exhaustion a
thread can fail in its bootstrap before it signals "started", and `Thread.start()` then waits
forever, before the timeout is armed (jxl-photo, 2026-10-04: one worker hung 60 min).
`run_captured` sends exiftool its argfile on stdin (`input=`, round 27). Python 3.13 changed
`Popen._communicate` on Windows: when a timeout is given, `input=` is written by a writer
thread (`_writerthread`) so that the timeout also covers the write. The wizard's
`_run_exiftool` passes a timeout, so from 3.13 every exiftool call of the wizard -- the padded
conversion, the purge gate, the Diagnose -- started a thread again.
`test_run_captured_starts_no_thread` had pinned it since round 21 and failed on 3.13-3.15,
nobody had run it there. The backends' exiftool calls pass no timeout and take the thread-free
path of `communicate()`; the Windows program is built with Python 3.12: neither was affected.
- **Fix:** `run_captured` writes `input` to a temp FILE and hands it over as `stdin=`, the way
  stdout and stderr already were: no pipe, so no thread on any Python, with the timeout and the
  kill unchanged. `input` must be bytes (a `TypeError` otherwise; every caller encodes).
  Two new tests run with thread creation forbidden: a 4 MiB input under a timeout reaches the
  program intact (length + SHA-256), and the wizard's real `_run_exiftool`. The test doubles
  that patch `subprocess.run` read stdin through one helper, `tests/backends.py`
  `stdin_bytes`; with it returning nothing, 27 tests fail -- none passes without seeing the
  argfile. The three tests fail on HEAD's `common.py` under Python 3.13 (`3 failed`) and pass
  on 3.12 and 3.9 there, as expected.
- **Files:** `tiff_workflow/common.py`, `tests/backends.py`, `tests/test_backend_invariants.py`,
  `tests/test_memory_subprocess.py`, `tests/test_convert_tiff.py`, `tests/test_regression_classes.py`

### LOW - tests: the suite did not run on Python 3.9
**Issue:** the backends run on Python 3.9, but five test files and the real-photo battery wrote
their fixtures with `Path.write_text(..., newline=)`, a keyword of 3.10: on 3.9, 20 tests failed
before reaching the code they test.
- **Fix:** the same bytes written with `write_bytes`. A fixture of `test_io_rewrites.py` that
  failed its own precondition in 24 of 200 builds (random pixels: the damaged bytes in mid-strip
  often still decoded as valid Deflate) now damages page 0's first strip from its zlib header:
  0 of 200. The whole suite passes on 3.9, 3.10, 3.13, 3.14 and 3.15; the real-photo battery
  464/464 on 3.13.
- **Files:** `tests/test_ctrl_c.py`, `tests/test_inputdir_file.py`, `tests/test_round28_backends.py`,
  `tests/test_settings_literals.py`, `tests/test_v31_backends.py`, `tests/test_io_rewrites.py`,
  `tools/real_photo_battery.py`

## v3.2.0 - Audit round 32: the IPTC times were given the computer's time zone

Found by the independent review of v3.2.0 (2026-11-15), in the metadata copy every compress has
made since v2.x; `--recompress-zip` was about to take it to every Capture One export of a library.

### MEDIUM - compress, copy-exif, Diagnose: an IPTC time without a zone was given the computer's zone
**Issue:** exiftool writes every IPTC time (TimeCreated, DigitalCreationTime, and TimeSent,
ReleaseTime, ExpirationTime) through a conversion that completes a time without a zone with the
zone of the computer running it (`WriteIPTC.pl`, "use local system timezone by default"; no
option turns it off). The metadata copy rewrites every tag it copies, so a Capture One export's
`15:02:12` -- Capture One leaves the zone out when the camera recorded none -- came out
`15:02:12+09:00` on a computer in Japan and `-03:00` on one in Brazil, wherever the photo was
taken; the XMP dates of the same file kept no zone. The same in compress's container path (a `%`
in the name, an in-place write), in copy-exif's copy of the TIFF's own IPTC onto itself, and in
the wizard's padded conversion. Nothing was lost; a time zone nobody recorded was added.
- **Fix:** ImageMagick carries the IPTC block byte for byte, so the copy leaves the five IPTC
  time tags out when the file it just wrote holds them exactly as the source
  (`tw.iptc_times_kept_args`; the source's times come with `tiff_facts`, one exiftool read of the
  written file more, no extra write): a time without a zone stays without one, one with the
  camera's zone keeps it. When the written file lacks them (ImageMagick did not carry the block)
  they are copied as before -- never lost. copy-exif's self-copy leaves them out; a time the
  JPEG brings is still copied (a camera's JPEG has no IPTC). Files written by earlier versions
  keep what they have: the zone they were given cannot be told from one a camera recorded.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/wizard.py`, `tests/test_iptc_times.py`,
  `tests/test_backend_invariants.py`

## v3.1.1 - Audit round 31: what the check of the owner's install found

The owner's presets, run on a copy of the config to check the install of v3.1.1 (2026-11-14),
showed these two. Both were there before v3.1.1; the release was taken back for a day to ship
with them.

### MEDIUM - compress, generate_thumbnails: the originals kept in OLD_PADDED/ were processed
**Issue:** the wizard's padded conversion (Diagnose, workflow 7) keeps each 16-bit original it
replaces with an 8-bit copy in `OLD_PADDED/`. The wizard's own discovery skipped that folder
(round 16); the backends skipped only `OLD_TIFFs`/`OLD_TIFF` (thumbnails also `converted_zip`).
The owner's mode-8 preset, run over a folder the Diagnose had converted, rewrote those originals
in place: losslessly (the pixel gate passed), but the backup was no longer the original's bytes.
Mode 9 made `OLD_PADDED/OLD_TIFFs/`, mode 3 `OLD_PADDED/ZIP/`, and `generate_thumbnails
--recursive` wrote its JPEGs into the folder. Modes 0 and 1 do not enter subfolders, and
copy_exif lists a session's TIFFs without descending: neither reached it.
- **Fix:** `OLD_PADDED` -- one name, `tw.PADDED_BACKUP_DIR`, which the wizard uses too -- is
  skipped by compress in every mode and by generate_thumbnails, below the scan root as
  `OLD_TIFFs` is: a run pointed AT the folder still processes it. The stranded-originals check
  still looks only in `OLD_TIFFs`/`OLD_TIFF`, compress's own backups. The log line reads
  `Skipped N file(s) in OLD_TIFFs/OLD_TIFF/OLD_PADDED (this toolkit's own backups)`.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/generate_thumbnails.py`, `tiff_workflow/wizard.py`,
  `tests/test_old_padded_skipped.py`

### LOW - Wizard: a redirected output had '?' for every Japanese name
**Issue:** the wizard told its output to replace what the code page cannot show (a crash
otherwise, 2026-08-03) but kept the code page when the output went to a file or a pipe
(`--run-preset ... > log.txt`): every Japanese name was '?', in its own lines (a preset's label,
the Diagnose report's paths) and in the backend lines it streams, which reach it as UTF-8. On
screen it was right, and so were the backends' own logs.
- **Fix:** the wizard switches a redirected output to UTF-8, as the backends do since 2026-10-17
  (`tw.setup_console`); an interactive console is left as it was.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_console_encoding.py`

## v3.1.1 - Audit round 30: what the I/O round found

A round that measured what every step writes and reads (`AI_tools/261114_Claude_report_io-optimizations.md`)
cut the rewrites of each TIFF (the `perf:` commits of v3.1.1) and found these two on the way.

### MEDIUM - Wizard, Diagnose: a padded black-and-white scan with its IR channel was never found
**Issue:** the 16-bit check wrote page 0 as an 8-bit temp TIFF, read it back as 16-bit and compared.
ImageMagick picks the layout of a file it writes from the pixels (audit round 28): a film scan in
RGB whose every pixel is neutral (R = G = B), with its IR channel as a 4th sample, came out as
gray + one extra sample, with other values -- a pixel R = G = B = 10, IR = 117 came back 8 and 8.
The RMSE against the original (~12 800, a fifth of the range) measured that other image whatever
the data: such a file was always "real 16-bit" and never offered for conversion. Nothing was lost
(a padded file that is not found stays as it was).
- **Fix:** the round trip runs in memory, in one `magick compare` (`f[0]` against
  `( f[0] -depth 8 -depth 16 )`): nothing is written (380 MB per 45 MP file until now) and the
  RMSE is the rounding only. 127 of 128 real and padded files gave the same verdict and RMSE both
  ways; the 128th is a scan of this kind (real, RMSE 12 801 → 74). Padded, real, and padded RGB
  with a real IR: found right, and the padded one converts to 8-bit with its 4 samples.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_io_rewrites.py`, the tests that called the
  check with a temp folder

### LOW - compress safe mode: a scan with damaged pixels was skipped as multi-page
**Issue:** `tiff_has_only_subfile_pages` decoded every page to read each page's marker and size.
Damaged pixel data on page 0 made identify fail, and a 2-page scan (image + preview) was reported
`MULTI (2 pages)`, the wrong reason, instead of meeting the integrity gate.
- **Fix:** `identify -ping` (each page's directory), as `tiff_page_count` since v3.1 -- the same
  answers on 95 real TIFFs, 0.3 s less per Capture One export (commit `e2c2594`).
- **Files:** `tiff_workflow/common.py`, `tests/test_io_rewrites.py`

## v3.1.1-rc1 - Audit round 29: the final review of v3.1

An independent review of v3.1.0 and of its Windows program (2026-11-14) found nothing that had to
be fixed; these are its "worth fixing" items and the small ones. The first two were already so
in v3.0.0.

### MEDIUM - compress mode 8, --delete-source: a source was deleted after its copy failed to land
**Issue:** `_delete_sources` checked only that something at the destination decoded. With
`--overwrite`, when the landing of `x.tif` failed (the destination open in another program) and
an older `x.tif` that the run did not take as a source (a hidden file: another photo) sat there,
that file passed the check and the `x.tiff` source was deleted. Its verified compressed copy
stayed in the staging folder, under a name every later run skips; exit code 1.
- **Fix:** a source whose landing failed (`error_srcs`) is kept, with a WARN line
  (`source preserved, its compressed copy did not land`); the landing already counted the error.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_backend_invariants.py`

### LOW - copy_exif --compress-zip: the pixel gate ran before exiftool rewrote the file
**Issue:** `_zip_staged` ran the pixel gate on the staged ZIP and only then wrote its metadata and
page markers with exiftool; nothing read the file again before it replaced the TIFF (a path with
no backup). compress, and the wizard's padded conversion since v3.1, write first and check after,
and this file said the backends all did. No case of damage is known: exiftool rewrites through
a temporary file and its status is checked.
- **Fix:** magick, the layout gate, the metadata and the markers, then the pixel gate -- the
  order of compress: the gate reads the bytes that land.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `tests/test_backend_invariants.py`

### LOW - Wizard, Restore OLD_TIFFs: another photo named x.tif was moved aside
**Issue:** after an `x.tiff` original went back, any `x.tif` next to it was moved into `ZIP\` and
called its compressed copy (W-O17). In a folder that had held two photos, `x.tif` and `x.tiff`,
the other photo ended in `ZIP\`, where every tool skips it as output. Nothing was deleted. And
the Restore of stranded originals checked that the place was free, then moved with a function
that replaces: a file that appeared in between was replaced (a window of microseconds).
- **Fix:** only the restored photo's own copy goes, proven by the pixel compare of Delete
  OLD_TIFFs (`KEPT BESIDE IT ... not the compressed copy` otherwise). The stranded restore renames,
  as the backend's `--restore-stranded`: a rename never overwrites on Windows.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_regression_classes.py`,
  `tests/test_audit_round29.py`

### Smaller
- `pixel_identical` returned True for two files of 0 pages, with nothing compared; it fails
  closed now.
- `--exclude-folders -old` was refused (right) with the hint about the command line of v3.0.0;
  it says to write `--exclude-folders=-old`.
- The padded conversion's refusal of extra pages nobody can classify (`page_layout_unreadable`)
  had no test; it has one.
- Texts: the comment over the settings overlay's readers, `docs/install.md` (`rich` is
  optional; what exiftool prints for an uncompressed TIFF), `AGENTS.md` (`exiftool_commands`).

## v3.1.0 - The rework of the Python code

Not an audit round: the backends and the wizard were reworked in ten phases (one implementation
of each rule, the usual Python command line, the package `tiff_workflow/`). These are the
defects found and fixed on the way, present in v3.0.0 unless said otherwise. File names are
those of v3.1. What changed on purpose -- the command line, the presets, where the files are --
is in the CHANGELOG.

### HIGH - compress modes 2, 4 and 5 could replace one photo with another
**Issue:** mode 2 writes every output into one folder; without `-OutputDir` that is the input
folder itself, and the files of its subfolders become copies in the root. With `-Overwrite`, a
file of the root was replaced by a subfolder's file of the same name -- another photo -- with
`OK` and exit code 0: the first photo's only copy was gone. Mode 5 (`sub\x.tif` -> `ZIP\x.tif`,
when `ZIP\x.tif` is itself a photo of the run) and mode 4 (a source in a folder that ends in the
suffix) could do the same; those two were found by the review of v3.1.
- **Fix:** before the work, an output that would land on another source of the same run is
  refused (`ERROR (mode N would replace another source file of this run - refused)`, exit code
  1), and the photo in the way is compressed in its own place. Mode 2 announces the copies it
  makes into the input folder. Modes 0, 8 and 9 write in place and are unchanged.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tests/test_backend_invariants.py`,
  `tests/test_v31_backends.py`

### HIGH - Wizard, plain screen: a typed "no" ran what it declined
**Issue:** six readers of a yes/no answer disagreed. On the plain screen `yes` typed out counted
as NO in 22 questions and `s`/`sim` nearly everywhere, and where the default is yes only a bare
`n` said no: `no` at "Proceed?" ran the compression, `no` at Restore's "Move all files back?"
moved the files. Nine more questions -- the mode 8 confirmations of free compress and of the
manifest, Delete OLD_TIFFs, "Run it now?" -- had readers of their own.
- **Fix:** one reader, `_yes`: `y`/`yes`/`s`/`sim` and `n`/`no`/`nao`/`não`, on both screens.
  Enter is the question's default ("no" wherever something is deleted or replaced), and
  anything else is asked again on both screens -- the first version of this fix still took the
  default for it on the plain screen, so `nope` at a question whose default is yes moved or ran
  (found by the review of v3.1). A test by AST flags a reader made by hand.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_round28_py_fixes.py`, `tests/test_manifest.py`

### MEDIUM - copy_exif ignored `-ExcludeFolders` with `-AutoFind`
**Issue:** the flag was accepted and did nothing in this backend: a session folder below a
folder with an excluded name, or named so, was processed.
- **Fix:** the sessions AutoFind finds go through the exclusion matcher of the other backends
  (names below the scan root), and the log says how many were left out.
- **Files:** `tiff_workflow/copy_exif_to_tiff.py`, `tiff_workflow/common.py`,
  `tests/test_backend_invariants.py`

### MEDIUM - Delete OLD_TIFFs deleted a backup minutes after checking its copy
**Issue:** each pair was compared before the questions and the backup deleted after them, with
only an `exists()` in between -- minutes later, or at the end of a big folder. An edit or another
run that changed the copy meanwhile did not stop the deletion.
- **Fix (the owner's choice of check):** the size and write time of both files are taken by the
  worker that compares the pair, right before the comparison, and compared again right before
  each deletion; a change, or the copy gone, keeps the backup (`KEPT (changed since it was
  checked)`), and the summary counts them. The first version took them once the WHOLE tree was
  checked, so a copy changed while the rest of a big tree was still being checked kept no backup
  (found by the review of v3.1, with real files: the photo was gone).
- **Files:** `tiff_workflow/wizard.py`, `tests/test_regression_classes.py`

### MEDIUM - Wizard, Restore: a rule of its own for "nothing in its place"
**Issue:** the wizard decided with its own copy which originals in `OLD_TIFFs` were stranded,
and it disagreed with compress's: it walked into a backup folder nested in another
(`OLD_TIFFs\sub\OLD_TIFFs\deep.tif` would have been restored into `OLD_TIFFs\sub\`), missed the
singular `OLD_TIFF` the backends also write, and took a folder of the photo's name for the photo.
- **Fix:** one rule, `find_stranded_originals` in the common module, for compress and the wizard;
  "restore all" never touches a nested backup folder.
- **Files:** `tiff_workflow/common.py`, `tiff_workflow/compress_tiff_zip.py`,
  `tiff_workflow/wizard.py`, `tests/test_wizard_stranded.py`, `tests/test_round28_py_fixes.py`

### MEDIUM - Wizard, AutoFind offered a folder inside `OLD_TIFFs` as a session
**Issue:** only the folder's own name was checked, so `S5pro 01\OLD_TIFFs\S5pro bak\` was listed
as a session to process.
- **Fix:** every level below the chosen folder counts (no tool folder: `OLD_TIFFs`, `ZIP`,
  `OLD_PADDED`, ...), as in copy_exif's own `-AutoFind`.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_round28_py_fixes.py`

### MEDIUM - A file that ended in an error left its temporary files, and one was taken for done
**Issue:** with `-StagingDir` in modes 1-7, a staged file refused by the page gate stayed in the
staging folder. After an unforeseen error (`ERROR (unexpected)`), the temp sibling next to the
photo, the metadata container and -- in copy_exif with `-OutputDir` -- the copy and the staged
ZIP stayed on disk; the next run skipped that copy as `exists in OutputDir`, without its EXIF.
- **Fix:** each worker removes what it made for its file, whatever the error. An original is
  never among these files.
- **Files:** `tiff_workflow/compress_tiff_zip.py`, `tiff_workflow/copy_exif_to_tiff.py`,
  `tests/test_backend_invariants.py`

### MEDIUM - A config edited by hand in UTF-8 was unreadable, and the next save erased the presets
**Issue:** `ConfigManager._load_config` opened the config without an encoding, in the ANSI code
page; the save (W-O9) writes UTF-8. A file edited by hand in UTF-8 with a Japanese preset or folder
name failed to decode, the wizard warned and went on with an empty config, and its first save --
every workflow saves -- wrote the defaults over the file: every preset gone. Already so in v3.0.0;
found by the review of v3.1.
- **Fix:** `_read_config_json` reads UTF-8 with or without a BOM, and a file saved in the ANSI code
  page still reads (the release check's reader too). A config that cannot be read at all is copied
  to `.convert_tiff_config.json.unreadable` before the first save writes over it.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_review_v31.py`

### MEDIUM - The config file with the presets was not written atomically
**Issue:** the wizard wrote its config in place: killed mid-write, it left a truncated file, and
every preset was lost.
- **Fix:** written whole to a temp file and renamed over the old one, in UTF-8.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_presets.py`

### MEDIUM - Wizard, padded conversion: the page markers were written after the last pixel gate
**Issue:** the 8-bit file got its page markers (SubfileType) after the pixel gate, and nothing
read the file again: the bytes that landed were not the ones checked.
- **Fix (owner's decision: write first, gate after):** the markers go back right after the page
  count and layout checks, so the pixel gate reads the bytes that land, as in compress since
  v3.1 (copy_exif got the same order in audit round 29, v3.1.1); a failed marker write is still its own refusal. Their exiftool calls scale the timeout
  with the file, like the others.
- **Files:** `tiff_workflow/wizard.py`, `tests/test_round28_py_fixes.py`

### LOW - Counting the pages of a TIFF decoded every page
**Issue:** `tiff_page_count` (SafeMode and the page gates) ran `magick identify` without
`-ping`: seconds on a large scan, about half of a Copy EXIF run, and on a busy machine a healthy
file could run past the timeout and end as `ERROR (magick timeout) ... possibly corrupted`, exit
code 1 (nothing touched).
- **Fix:** `-ping` reads the file's directories only. The same count on 104 real TIFFs, 91 s
  against 4 s.
- **Files:** `tiff_workflow/common.py`, `tests/test_v31_backends.py`

### LOW - Smaller ones
- `-OutputDir` naming an existing file: compress ended in `FATAL (unhandled error) |
  FileExistsError` in the middle of the run; the three backends now refuse it before it starts.
- A missing folder listed twice in `-InputDir` was one error in compress and two in the other
  backends: the three read their input folders with one function (`resolve_input_dirs`).
- compress, three result lines: modes 0/9 with `-SkipCompressedWithThumb` named the option that
  was passed; mode 2 `-DuplicateAction Skip` lost its `[n/total]`; `Workers reduced from 8 to 4`
  while 2 ran (`-CapWorkers 2`).
- An exiftool older than 12.15 cannot report the result of each command of one run: every file
  ended as an ERROR or a WARN although the writes were done. The run now stops at the start.
- A failure nobody foresaw while the metadata were written back was a `WARN` and the file went
  on; it is `ERROR (unexpected)` now, with nothing replaced.
- generate_thumbnails ran at most 16 thumbnails at once whatever `-Workers` said, without a word.
- `tools/move_old_backups.py` took a FOLDER of the photo's name for the photo (`place_is_empty` asked whether the path exists), and `--go` moved the backup -- the only copy -- to the archive disk; only a file counts now (found by the review of v3.1).
- Wizard: with `[ ]` in the temp folder, Diagnose and the padded conversion failed every file
  (nothing touched); Diagnose's temp-folder question took `y` for a folder name; Workers and
  Staging were read differently on the two screens; a folder name such as `[/b]` stopped the
  wizard right before a run; the Script settings menu opened an overlay file the scripts refuse;
  the manifest's collision check counted the files inside `OLD_TIFFs`; Restore moved files with
  `shutil.move` (a copy and a delete on a locked file; one replacing rename now), and a restored
  `x.tiff` was left beside the compressed `x.tif` (which now moves to `ZIP\`, the owner's
  decision).

## v3.0.0 - The port to Python

Not an audit round: the three PowerShell backends were rewritten in Python (one file each plus
`tiff_workflow_common.py`). The sections below this one describe the PowerShell scripts; their
function names map to the Python ones (`Test-PixelIdentical` -> `pixel_identical`,
`Move-FileReplacing` -> `move_file_replacing`, `Complete-KeepOriginal` ->
`complete_keep_original`, ...), and `tests/test_round28_ps_backends.py` is now
`tests/test_round28_backends.py`. Every fix of rounds 1-28 was carried over; the tests that
pinned them on the shape of the PowerShell source now run the Python code with the tools
replaced (`tests/test_backend_invariants.py`).

Found in the PowerShell scripts while porting, confirmed by running v2.9.1 (both shells), fixed
in the port. None of them damaged a file.

### LOW - `-InputDir .` with an exclusion equal to the folder's own name excluded the whole run
**Issue:** `generate_thumbnails.ps1` and both copy_exif scripts joined a relative root to the
current folder without normalising it (`E:\session\.`), so the exclusion matcher did not find
the file's folder under the root and fell back to matching the WHOLE path: `-ExcludeFolders
session` run from inside `session` excluded every file, exit 0. `compress_tiff_zip.ps1` had
been fixed in round 16; these copies were left behind.
- **Fix:** every root goes through `full_path` before anything else, in all three backends.
- **Files:** `generate_thumbnails.py`, `copy_exif_to_tiff.py`, `tests/test_v3_fixes.py`

### LOW - A Copy EXIF dry run created the `-OutputDir` folder
**Issue:** `-DryRun -CompressZip -OutputDir X` created `X` (the folder was made before the
dry-run check, for every group).
- **Fix:** a dry run creates no folder.
- **Files:** `copy_exif_to_tiff.py`, `tests/test_v3_fixes.py`,
  `tests/test_dry_run_creates_nothing.py` (new row)

### LOW - Legacy mode: a file where a folder was expected logged an ERROR and exited 0
**Issue:** with `-StagingDir` (or the output path) naming an existing file, every folder
logged `ERROR: StagingDir exists as a file` and was skipped, but the error was never counted:
nothing compressed, exit 0.
- **Fix:** counted as an error (exit 1).
- **Files:** `compress_tiff_zip.py` (`run_legacy`), `tests/test_v3_fixes.py`

### LOW - `-Mode 10` and above exited 0
**Issue:** an unknown mode discovered no files: "No TIFF files found for mode 19", exit 0. A
typo in a `.bat` read as "nothing to do".
- **Fix:** refused before anything is created, exit 1.
- **Files:** `compress_tiff_zip.py` (`run_main`), `tests/test_v3_fixes.py`

### LOW - A probe that timed out left its `magick.exe` running
**Issue:** `Invoke-MagickWithTimeout` could not stop the native process (its own comment said
so): after a timeout the identify/compare kept running until the script ended.
- **Fix:** `magick_probe` runs the process under `subprocess`'s timeout, which kills it.
- **Files:** `tiff_workflow_common.py`

### LOW - Ctrl+C in modes 0/9 left the temp copies next to the photos
**Issue:** the interrupt handler removed this run's files from the staging folder only. Without
`-StagingDir` the copies in flight (`<name>.<8 hex>_<12 hex>.tif`) stayed in the photo folders;
later runs skip them (and say so) but never remove them.
- **Fix:** the run keeps the list of temp siblings it writes and removes them on an interrupt
  or an unhandled error; an empty default staging folder (mode 8) is removed too.
- **Files:** `compress_tiff_zip.py` (`cleanup_after_stop`), `tests/test_backend_invariants.py`

## v2.9.1 - Audit Round 28

The bug sweep of 2026-11-11 (22 findings, `AI_tools/261111_Fable_review_bug-sweep.md`).

### HIGH - A neutral RGB file came out as a 1-channel grayscale TIFF, and every gate said OK
**Issue:** ImageMagick's TIFF writer picks the channel layout from the pixels. An RGB file whose
every pixel has R=G=B (black-and-white film scanned in RGB, a B&W conversion exported as RGB)
was written with ONE sample per pixel and the RGB ICC profile still embedded -- an invalid pair
colour-managed programs reject or ignore. A VueScan RGB+IR scan in the same case came out with
2 samples and half of every row lost (modes 0-7 and 9 said OK; 8 refused it). Every gate
decodes through magick, where gray and neutral RGB are equal: in mode 8 the original was
deleted, and the Delete OLD_TIFFs gate answered IDENTICAL. Every `magick -compress zip` of the
toolkit had it: compress (all modes), copy_exif `-CompressZip`, the padded conversion.
- **Fix:** the source layout (per page: colour class, samples, bits, alpha kind; exiftool) picks
  the write options (`Get-MagickKeepTypeArgs`: `-type TrueColor`, `TrueColorAlpha`, and
  `-define tiff:alpha=associated`, which also stops associated alpha turning unassociated), and
  `Test-TiffSampleLayoutKept` checks the written file page for page before anything else -- a
  neutral RGB page next to a gray IR page cannot be kept both ways and is refused, original
  untouched. The same gate is the page-count check modes 0/9 and legacy never had (#12).
  `-define colorspace:auto-grayscale=false` does not work on IM 7.1.2.
- **Files:** `compress_tiff_zip.ps1` (3 workers), both copy_exif, `convert_tiff.py`,
  `tests/test_round28_ps_backends.py` (both real neutral scans included)

### HIGH - IPTC text outside Latin became `???` through the MIE container
**Issue:** `-tagsfromfile ... -all:all` does not copy `IPTC:CodedCharacterSet`, so the MIE dump
(a `%` anywhere in the path, or any in-place write) stored UTF-8 IPTC as Latin: `伊豆沼` became
`???`, written over the good IPTC magick had kept. OK, exit 0; permanent in mode 8 and in place.
- **Fix:** `-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet` after `-all:all` in the dump and in
  every restore. Verified: UTF-8 kept, Latin IPTC without the tag kept, no IPTC created.
- **Files:** `Backup-TiffMetadata` (3 copies), the restore of the 3 compress workers and both
  copy_exif, `convert_tiff.py`

### HIGH - copy_exif `-CompressZip -StagingDir` on another drive emptied the photo's place
**Issue:** the move loop used `Move-Item -Force` from the staging folder onto the TIFF: it
deletes the destination, then copies across drives into its name. A kill mid-copy left the
place empty and the only copy in the staging folder under a run name; the log said `OK+ZIP`.
- **Fix:** `Move-FileIntoPlace` (copy next to the destination, size check, one rename), ported
  from compress; copy_exif discovery skips the temp names a killed run leaves.
- **Files:** both copy_exif

### MEDIUM - `Move-Item -Force` is not a swap even on one volume
**Issue:** onto an existing file it deletes and then renames (PowerShell 5.1 and 7): a swap loop
saw the destination missing 4792 times in 60764 looks. A kill in between left the place of a
photo empty, the verified replacement under a leftover name every later run ignores.
- **Fix:** `Move-FileReplacing`: MoveFileEx(REPLACE_EXISTING) -- `File.Move(a, b, $true)` on 7,
  `Microsoft.VisualBasic.FileIO.FileSystem.MoveFile` on 5.1 (paths over 260 too). 0 misses.
  Used by every in-place swap, `Move-FileIntoPlace` and `Complete-KeepOriginal`.

### MEDIUM - The new swap refused a read-only original (found by the review of this round)
**Issue:** MoveFileEx does not replace a read-only file, which `Move-Item -Force` did. With the
first `Move-FileReplacing`, a TIFF that kept the read-only attribute (a scan copied from a CD)
failed in mode 8 (`move failed`, the staged copy left behind) and in every in-place swap, where
v2.9.0 compressed it. In the padded conversion the hard link in `OLD_PADDED/` shares the
attribute, so the cleanup could not remove it either: the run said "original preserved" and left
a backup of a swap that never happened. No data was at risk; both failed closed.
- **Fix:** `Move-FileReplacing` (3 copies) and `_land_padded_conversion` clear the attribute for
  the swap and put it back when the swap fails; the original keeps it in `OLD_PADDED/`.
- **Files:** `compress_tiff_zip.ps1`, both copy_exif, `convert_tiff.py`

### MEDIUM - copy_exif wrote a JPEG's UTF-8 IPTC into the TIFF as `???` (found by the review)
**Issue:** the JPEG -> TIFF copy is `-IPTC:All` as well, so it had the same hole as the MIE
container, with or without a `%` in the path: Japanese keywords and captions of the JPEG reached
the TIFF as `?`, and the run said OK. XMP was not affected.
- **Fix:** `-IPTC:CodedCharacterSet<IPTC:CodedCharacterSet` in that copy, after the TIFF's own
  IPTC is copied onto itself (`-tagsfromfile @ -IPTC:All`), so exiftool rewrites the whole block
  in the new charset and a Latin caption the TIFF already had is not left mislabelled as UTF-8.
  Checked on six pairs (no IPTC / Latin / UTF-8 on either side); no IPTC block is created.
- **Files:** both copy_exif

### MEDIUM - A failed metadata restore let the file without EXIF replace the original
**Issue:** in mode 8 and in place a failed restore was `WARN (exiftool failed, ZIP ok)` and the
file without EXIF replaced (or deleted) the original, exit 0. On PS7 an exception in the
`-Parallel` worker (no trap in a runspace) left `$copyExit` at its initial 0: `OK [SOURCE
DELETED]` with no EXIF, where PS 5.1 stopped with FATAL.
- **Fix:** `$copyExit` starts at 1 and a `catch` keeps it there; a failed restore blocks the
  replace (`ERROR (metadata restore failed - original untouched)`) and mode 8
  (`... - source preserved`). Modes 0/9 keep the original in OLD_TIFFs and stay a WARN.

### MEDIUM - With `-StagingDir` the in-place gate was skipped
**Issue:** the gate keyed on the temp sibling (`writeDst -eq srcPath`); with `-StagingDir` the
write goes to staging, so legacy, mode 2 with `-OutputDir` on the root and mode 5 inside `ZIP\`
moved an unchecked file over the original.
- **Fix:** the gate keys on the destination: it runs whenever the output replaces the source.

### MEDIUM - An overlay folder name turned a copy mode into an in-place replace
**Issue:** `{"ExportZipSubfolder": "TIFF"}` made mode 7 write over `_EXPORT\TIFF\*.tif`,
`{"ZipSuffix": "_TIFF"}` did it in mode 4: no OLD_TIFFs, no `-Overwrite`, no question.
- **Fix:** modes 1/3/4/6/7 refuse an output that resolves onto its source; modes 2 and 5 keep
  their verified in-place case only when the name did not come from the overlay.

### LOW-MEDIUM - The PowerShell overlay readers accepted files the wizard refuses
**Issue:** comments, trailing commas, single quotes, bare keys, `0x10`, `010` (octal on 7),
UTF-16 and ANSI bytes: the wizard said "not read" and planned with the script value, the backend
applied the file.
- **Fix:** `Get-SettingsOverlay` (4 identical copies) decodes strict UTF-8 and checks the JSON
  grammar Python's `json.loads` takes before `ConvertFrom-Json`; the wizard refuses the keys only
  PowerShell refused (case-variant duplicates, `""`).

### MEDIUM - The padded 16->8 conversion moved the original out before its replacement landed
**Issue:** the original went to `OLD_PADDED/` first and the 8-bit file was then moved in from
`%TEMP%` -- across drives a copy into the photo's name. A kill left the place empty, or holding
a truncated file that still identified as 8-bit, and no tool reported it.
- **Fix:** `_land_padded_conversion`: the converted file is brought next to the photo under a
  leftover name (size-checked copy from another volume), the original gets a hard link in
  `OLD_PADDED/`, and one `os.replace` swaps it in. No hard link on the drive: two renames.
  Never `shutil.move` (on a locked file it copied the whole original into `OLD_PADDED/`).

### MEDIUM - The Delete OLD_TIFFs gate did not see XMP or IPTC, nor a gray collapse
- **Fix:** `_compare_tiff_metadata` compares every XMP and IPTC value (only `xmpMM:History`, and
  the `XMPToolkit` exiftool adds to a file that had no XMP, are left out) and the sample layout.

### LOW - Smaller ones
- `tools/move_old_backups.py --folder OLD_TIFFs` moved a `name_v2.tif` whose place was empty:
  `_vN` is a rename only in `OLD_PADDED`, the date stamp only in `OLD_TIFFs`.
- AutoFind accepted a folder with `;` in its name, which the backend split into two other folders;
  it is skipped with a warning. A relative folder was stored in a preset as typed (Task
  Scheduler starts in System32); presets now store absolute paths.
- `--run-preset` refused only the exact word `-DeleteSource`: any case, an abbreviation,
  `-DeleteSource:$true` and mode 8 without the switch are refused unattended now.
- Diagnose preset: `"convert_padded": "false"` converted; a failed conversion exited 0. Advanced
  `-SrgbProfile` "auto for this run" was shown and not passed; the manifest collision check
  repeated `_ZIP`/`ZIP` as literals; Diagnose took a path containing "padded" for a verdict.
- A backup named `<stem>_yyyyMMdd_HHmmss.tif` is a collision copy only when `<stem>` itself is in
  OLD_TIFFs; otherwise it is the photo's own name and is restored under it (was `Scan.tif`).
- Mode 8 without `-DeleteSource`, `.tiff` source: the second run made `photo_v2.tif`, the third
  `_v3`, ...; a claimant that is the destination file itself is now `SKIP (exists)`.
- `generate_thumbnails.ps1 -Remove` deleted any TIFF named `*_thumb`; a TIFF larger than `-Size`
  (or unreadable) is now kept and reported.
- An overlay `SrgbProfile` that does not exist stopped every run; it now warns and auto-detects.
- copy_exif `-AutoFind` matched its tool-output folders on the absolute path (round 14's shape):
  nothing was found under a root below a `ZIP` or `_EXPORT` folder.

## v2.8.0 - Audit Round 27

### HIGH - Every exiftool call failed when `%TEMP%` held a character outside the ANSI code page
**Issue:** exiftool reads its command line in the ANSI code page, and every exiftool call of
the toolkit passed `-@ <argfile>` with the argfile in `%TEMP%`. A `%TEMP%` with characters the
code page lacks (a Windows user name in Japanese, Greek, Polish...) gave
`Error opening arg file C:\...\?? O? ae [x] 100%\probe.args` on EVERY call:
- `compress_tiff_zip.ps1` modes 1 and 8: every file `ERROR (exiftool check) | cannot detect
  compression`, exit 1;
- both copy_exif backends with `-CompressZip`: every file `ERROR (exiftool EXIF)`, exit 1;
- `convert_tiff.py`: the metadata purge gate returned "cannot know" and refused.

It fails closed: nothing was written, no file was touched. The same bug as jxl-photo #553.
- **Fix:** the argfile's CONTENT goes on stdin (`exiftool -@ -`), always, not only when the
  path is outside the code page: one code path, no code-page detection to get wrong in
  PowerShell. The scripts pipe `[System.IO.File]::ReadAllText($argFile)`; PowerShell 5.1 encodes
  what it pipes with `$OutputEncoding`, which is `us-ascii` there, so every script sets it to
  UTF-8 without BOM at script scope and as the first statement of every `-Parallel` block.
  Python (`_run_exiftool`, `_image_pixels`, the battery's `exif_tag`) sends the bytes as
  `input=`.
- **Files:** `compress_tiff_zip.ps1` (14 call sites, 2 `-Parallel` blocks),
  `copy_exif_to_TIFF_ps5.ps1` (5), `copy_exif_to_TIFF_ps7.ps1` (6, 1 block),
  `convert_tiff.py`, `tools/real_photo_battery.py`, `tests/test_exiftool_stdin.py` (real runs
  under both shells with `%TEMP%` set to `一時 Ωμ ąę [x] 100%` -- all fail against v2.7.4)

## v2.7.4 - Audit Round 26

### HIGH - Modes 0/9 moved every original of the run to OLD_TIFFs before compressing any
**Issue:** the round 25 root cause. The planning loop moved each original to `OLD_TIFFs/`
and queued the task to read it from there, for the WHOLE run (all folders) before a single
file was compressed; the compressed copy was then written into the empty original place.
For the duration of the run the places were empty, and a run killed by anything but Ctrl+C
stranded every unprocessed file (365 on 2026-08-03). Reproduced: `taskkill /T /F` seven
seconds into a 6-file run left all six places empty.
- **Fix:** nothing moves while planning. The worker writes a temp sibling of FinalDst (or the
  staging file) and decode-checks it in both worker paths (`Test-ZipIntegrity`, parallel);
  after each group `Complete-KeepOriginal` brings the copy next to its destination, checks
  the original is unchanged since planning (size + LastWriteTimeUtc), moves the original
  into `OLD_TIFFs/`, then renames the copy into place (and puts the original back if that
  fails). The window is two renames on one volume; the round 16 rollback of early-moved
  originals is gone with the early move. jxl-photo's rule: the irreversible step comes last.
- **Files:** `compress_tiff_zip.ps1`, `tests/test_mode9_keep_original.py` (10 tests, both
  shells: a killed run polled every 50 ms never leaves a place empty; an edit saved during
  the run is never archived; normal and staged runs, `.tiff` sources, second run; all fail
  against v2.7.3), `tests/test_regression_classes.py` and `tests/test_compress_tiff_zip.ps1`
  (the round 16 rollback assertions rewritten to the new invariant), battery C15

### MEDIUM - A staged file from another drive was copied straight over its destination
**Issue:** with `-StagingDir` on another drive (the owner's preset: `E:\temp_tiff` for `G:\`)
every staged file reached its destination with `Move-Item -Force`, which between drives is a
copy written into the destination, then a delete. In mode 8 the destination is the original:
a run killed mid-copy left a truncated file where the only copy of the image had been. Mode 8's
automatic staging is created on the photos' drive for exactly this reason; an explicit one was
not covered. Same in the legacy mode's staging loop.
- **Fix:** `Move-FileIntoPlace` -- from another volume, copy to a temp sibling of the
  destination (size checked), then rename it over the destination; all three staging loops.
- **Files:** `compress_tiff_zip.ps1`, `tests/test_mode9_keep_original.py`, battery C15b (mode 8
  with the photos on E: and the staging folder in %TEMP% on C:)

### LOW - Wizard: no way to restore stranded originals, and option 5 restored everything
- **Fix:** after a compress run that ends with `STRANDED: N ... still in OLD_TIFFs`, the wizard
  offers to run it again with `-RestoreStranded` (interactive, non-dry runs only; presets and
  dry runs get a hint). Option 5 first offers to restore only the stranded originals
  (`_stranded_backups`, the same rule as the backend; never over a file; ambiguous pairs left).
  `Find-StrandedOriginals` walks with .NET and `\\?\` paths: 0.2 s instead of 0.9-1.0 s on
  G:\2025 with a warm cache (17.6 s cold under PS 5.1), and it no longer depends on Windows'
  LongPathsEnabled for paths past 260 characters (enabled on the owner's PC, so the new
  long-path test passes against v2.7.3 there too -- a guard, not a reproduced bug).
- **Files:** `convert_tiff.py`, `compress_tiff_zip.ps1`, `tests/test_wizard_stranded.py`
  (8 tests, all fail against v2.7.3), `tests/test_stranded_originals.py` (long paths),
  `tests/test_regression_classes.py` (option 5 answers)

## v2.7.3 - Audit Round 25

### HIGH - Originals stranded in OLD_TIFFs went unnoticed, and a backup script moved them off the disk
**Issue:** modes 0/9 move every original of a folder to `OLD_TIFFs/` before writing its
compressed copy. On 2026-08-03 a mode 9 run died in the middle of a 43-file group without a
`Done:` or `Interrupted!` line (window closed / process killed: the round 16 trap only runs on
Ctrl+C). 365 originals were left in `OLD_TIFFs/` with nothing in their place. The run 24
minutes later ended "all SKIP": discovery excludes `OLD_TIFFs/` and the original place was
empty, so nothing looked wrong. On 2026-10-17 `move_old_padded.py --folder OLD_TIFFs` moved
every `OLD_TIFFs` file to a backup drive as a leftover -- including those 365 (and 2 more),
the only copies. Nothing was lost (the move verifies and the drive was intact); the files
were restored on 2026-11-07. Reproduced on real photos: a mode 9 run killed with
`taskkill /T /F` leaves all six originals in `OLD_TIFFs/` and an empty folder.
- **Fix:** `Find-StrandedOriginals` -- every run, in every mode, reports each `OLD_TIFFs`
  file whose counterpart in the parent folder is missing (`STRANDED`, counted as a warning,
  repeated under `Done:`), BEFORE discovery. `-RestoreStranded` moves them back (never over a
  file; two backups claiming one place are both left alone), so the same run compresses
  them. The move script is now in the repo as `tools/move_old_backups.py` (it was a local
  `move_old_padded.py`, named after its first job, OLD_PADDED): it never moves a backup
  whose original place is empty, re-checks right before each move, exits 1 when it kept
  any, and `--folder` (OLD_PADDED / OLD_TIFFs) is required, with a destination per folder. Not changed yet: modes 0/9 still move the originals before compressing -- the
  root cause, planned for the next round.
- **Files:** `compress_tiff_zip.ps1`, `tools/move_old_backups.py`,
  `tests/test_stranded_originals.py` (both shells, Japanese/bracket/`%` folder; all 8 fail
  against v2.7.2), `tests/test_move_old_backups.py` (5 tests; the 4 safety tests fail against the old script),
  `docs/README_compress_tiff_zip.md`

## v2.7.2 - Audit Round 24

### LOW - A preset ran the backend of the folder it was saved from
**Issue:** a journal (Repeat last, presets) stores each command with the absolute path of
its backend, and `_journaled_script_path` re-resolved only the two Copy EXIF backends (to
follow the shell). Saved from another copy of the toolkit -- an older version, the same
scripts moved, the config shared with another install -- a preset ran THAT copy's
`compress_tiff_zip.ps1` / `generate_thumbnails.ps1`, while the wizard read its settings
(`_backend_default`) from its own folder; once the old folder was gone, the run stopped
with `Backend script no longer exists`.
- **Fix:** every name in `BACKEND_SCRIPTS` resolves to `SCRIPT_DIR`; the Copy EXIF swap
  is unchanged. The existence check still runs on the resolved path.
- **Files:** `convert_tiff.py`, `tests/test_presets.py`
  (`TestPresetRunsTheBackendNextToTheWizard`: a deleted folder and an older copy still on
  disk whose backend leaves a marker, in a Japanese/bracket/`%` folder; both fail against
  v2.7.1)

## v2.7.1 - Audit Round 23

### MEDIUM - Copy EXIF: -SkipIfTiffHasExif skipped every TIFF
**Issue:** the gate probed `exiftool -EXIF:all`, and exiftool's EXIF group includes IFD0 --
ImageWidth, resolution, orientation -- which every TIFF has. So `firstExif` was never empty
and every TIFF was reported `SKIP (already has EXIF)`, the Hyper Utility exports the option
exists for included: 451 of 451 on a real S5 Pro folder, nothing written. Only reachable from
the command line (the wizard never passes the switch).
- **Fix:** both copies probe `-ExifIFD:all` -- camera EXIF (exposure, aperture, dates) -- so
  a TIFF with only IFD0 tags, Make/Model included, gets its EXIF and one that already has an
  Exif IFD is skipped. The fail-closed exit-code gate is unchanged.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `tests/test_regression_classes.py` (`TestCopyExifSkipIfTiffHasExif`, both shells, a
  Japanese/bracket/`%` folder; fails against v2.7: `Done: 0 OK | 2 skipped`),
  `tools/real_photo_battery.py` (C14 runs fresh copies of the real Fuji sessions with the
  switch and checks their EXIF was written; its second-run check passed either way)

## v2.5 - Audit Round 22

### LOW - A failed metadata dump left a partial MIE container in %TEMP%
**Issue:** when the `exiftool` dump in `Backup-TiffMetadata` exited non-zero, the compress copy
returned "needed, path $null" (correctly refusing the write) but left a possibly PARTIAL `.mie`
container in `%TEMP%`, and the `catch` branch left it too. The two copy_exif copies deleted it in
both failure paths. The name is unique per call, so nothing read the stray file back; it was
litter, and a divergence between copies that the parity test had to carry as an exception.
- **Fix:** the compress copy removes the container on a non-zero exit and in the `catch` block,
  code-identical to the copy_exif copies; the `"Backup-TiffMetadata"` entry left
  `_KNOWN_DIVERGENT` (three exceptions remain) in `tests/test_ps_helper_parity.py`.
- **Files:** `compress_tiff_zip.ps1`, `tests/test_ps_helper_parity.py`

### MEDIUM - A long AutoFind folder list made the backend launch fail past 32767 characters
**Issue:** the wizard joined every AutoFind folder into one `-InputDir "a;b;c..."` argument, and
a Fuji preset redoes the AutoFind on every run, so the list grew with every session. Past 32767
characters `CreateProcess` fails, `run_subprocess` catches the OSError and returns -1 -- the run
did nothing, silently.
- **Fix:** `compress_tiff_zip.ps1` and both copy_exif backends take `-InputDirFile`, a UTF-8
  file with one folder per line (refused together with `-InputDir`, fail closed); the wizard's
  `run_subprocess` swaps a command line past `_CMDLINE_SPILL_CHARS` (24000) for a temp list file
  and deletes it when the process ends. Journals and presets still record the folders themselves.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`,
  `copy_exif_to_TIFF_ps7.ps1`, `convert_tiff.py`, `tests/test_inputdir_file.py`

## v2.5 - Audit Round 21

### LOW - With -CompressZip, a TIFF that got its EXIF was counted as "skipped"
**Issue:** with `-CompressZip`, a TIFF that is already ZIP (every Capture One export) gets its
EXIF written and only the ZIP step is skipped -- the line is `OK+SKIP-ZIP`. The summary counted
that line as *skipped*, so a run that wrote EXIF into every file ended in
`Done: 0 OK | 8 skipped` (real Fuji session, round 20 review).
- **Fix:** `OK+SKIP-ZIP` counts as OK, and the summary says how many skipped the ZIP step:
  `Done: 8 OK (ZIP step skipped on 8) | 0 skipped | ...`.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `tests/test_regression_classes.py`

## v2.5 - Audit Round 20

Copy EXIF pairing on real Capture One exports: `<stem>_1.TIF`/`<stem>_2.TIF` variants never
found their `<stem>.JPG`, and a session with no JPEG (S3 Pro RAW-only) got no EXIF at all
although the `<stem>.RAF` beside each TIFF carries the same data. Both found on the owner's
real photos; pinned by `tests/test_copy_exif_real_fuji.py` (fixtures outside the repo, env
var `TW_FUJI_FIXTURES`).

### MEDIUM - Capture One variant TIFFs never found their JPEG
**Issue:** `Find-JpegPair` tried only the exact stem and the `_\d{3,4}$` heuristic cut, so
Capture One's exported variants (`_DSF4817_1.TIF`, `_DSF4817_2.TIF` next to `_DSF4817.JPG`)
matched nothing and were reported `MISS` in every real session.
- **Fix:** a new search step strips the variant suffix `_\d{1,2}$` (for JPEG and RAF), ahead
  of the `_\d{3,4}$` heuristic; a variant match is the normal name and reports plain `OK`.
  `Find-JpegPair` now returns `MatchKind` (`exact`/`variant`/`heuristic`) and `SourceKind`,
  and the heuristic WARN is gated on `MatchKind -eq "heuristic"`.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `tests/test_copy_exif_real_fuji.py`, `tests/test_ps_helper_parity.py`

### LOW - No JPEG meant no EXIF although the RAF carries it
**Issue:** a RAW-only session (or a run after the JPEGs were deleted) left every TIFF without
EXIF even though the RAF beside it has the same DateTimeOriginal/ExposureTime/FNumber/ISO
(the S5 Pro session `_DSF4796.TIF` + `_DSF4796.RAF`, the S3 Pro `DSCF0092_1.TIF` +
`DSCF0092.RAF`).
- **Fix:** fall back to the RAF (exact stem, then variant suffix) after the JPEG steps and
  before the heuristic. The RAF's preview-only `FocalPlaneXResolution`/`YResolution`/
  `ResolutionUnit` are excluded and the ICC is never taken from a RAF; result lines end with
  `[EXIF from RAW]`. MISS now reads `no matching JPEG or RAF (base: ...)`.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `tests/test_copy_exif_real_fuji.py`

## v2.5 - Audit Round 19

Presets (menu 5, `--run-preset`/`--list-presets`) and the two repeat bugs they exposed:
a manifest repeat silently dropped the run's answers, and a Fuji repeat never saw
sessions added since the journal was saved. Repeat and presets now run through one
runner (`_run_journal`), so the two cannot drift apart. An unattended preset that
deletes sources is refused (exit 1) unless `--dry-run`; an unattended run never prompts.

### MEDIUM - Repeat of a manifest dropped the run's answers and could change the mode
**Issue:** `_repeat_manifest` rebuilt the workflow from `last_workers`/`last_staging`
only, forced `duplicate_action = "Numbered"`, and used `last_mode` -- the last FREE
workflow's mode, which `run_manifest_workflow` never writes -- for rows without a Mode
cell. Repeating a manifest ran with other rules than the original run, and a row without
a Mode could silently run a different mode (mode 8 deletes sources).
- **Fix:** `run_manifest_workflow` now saves the whole `step_basic_params` dict and the
  default mode with the journal (`last_manifest_workflow`, `last_manifest_default_mode`),
  and a repeat or preset re-runs with exactly those answers. A journal saved by an older
  version (no workflow stored) is refused with "run the manifest once more from menu 3",
  never re-run with invented values.
- **Files:** `convert_tiff.py`

### LOW - Repeating a Fuji workflow never saw new sessions
**Issue:** workflows 2/3/4 journaled the folder list AutoFind found that day. A repeat
(or a scheduled preset) replayed that list forever: sessions added since were invisible.
- **Fix:** the Fuji runs save the AutoFind root and patterns (`last_autofind`) and every
  repeat/preset re-runs the search ("all or nothing", the same choice the wizard offers).
  A journal without that data replays its saved folders with a note saying so.
- **Files:** `convert_tiff.py`

## v2.5 - Audit Round 18

Memory, subprocesses and timeouts under load. A real measurement on an 84 MP 16-bit scan
(`E:\TESTE\tiff_scan\000001-rescan.tif`, 490 MB, ImageMagick 7.1.2-27 Q16-HDRI) found the
peak private memory of one `magick compare` at **5.35 GiB (68 B/px)**; the pool sizes
(up to 64) were never limited by memory. Round 16's fix for that class had reached only
one of the three copies of the function. Lessons ported from jxl-photo rounds 44/45/47.

### HIGH - Parallel ImageMagick Compares Were Never Limited by Memory
**Issue:** every parallel pool ran as many workers as the user asked -- the wizard's
diagnose, padded-compress and purge pools (up to 64), and the `-Parallel` blocks of
`compress_tiff_zip.ps1` and `copy_exif_to_TIFF_ps7.ps1`. One `magick compare` holds ~68 bytes
per pixel (5.35 GiB on an 84 MP scan) and ImageMagick's own per-process limit is 32 GiB, so
8 workers on a 120 MP scan asked for ~8 GB each: past the RAM of a 64 GB machine. `-CapWorkers`
existed but is a count, not a memory budget.
- **Fix:** each pool now estimates its peak from the largest image of the batch and lowers the
  worker count so the run fits in `WORKER_MEMORY_FRACTION` (wizard) / `-WorkerMemoryFraction`
  (backends, default 0.8) of the memory still available. The smaller of `-Workers`,
  `-CapWorkers` and the memory cap wins; a file whose size cannot be read counts as the
  150 MP placeholder, so an unknown size never shrinks the estimate, and unreadable memory
  leaves the count alone (fail-open by design -- nothing is destroyed by running too many
  workers, and the caps only reduce concurrency).
- **Files:** `convert_tiff.py`, `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `copy_exif_to_TIFF_ps5.ps1` (parameter accepted for interface parity; sequential)

### MEDIUM - `capture_output=True` Started Two Reader Threads per Subprocess Call
**Issue:** the wizard's 22 captured subprocess calls started two reader threads each on
Windows. Under memory exhaustion a thread's bootstrap can fail with MemoryError before it
signals "started", and `Thread.start()` then waits forever -- *before* the timeout is armed
(jxl-photo hung 60 min on 2026-10-04).
- **Fix:** `_run_captured` writes stdout/stderr through temp FILES (no thread); a failed
  spawn raises OSError, which the callers already handle. Every captured call in
  `convert_tiff.py` goes through it, except the two version probes and the streaming
  `run_subprocess` (one reader thread created at process start, documented exception).
- **Files:** `convert_tiff.py`, `tests/test_memory_subprocess.py`

### MEDIUM - A Round-16 Fix Reached Only One of Three Copies
**Issue:** round 16 scaled `Test-PixelIdentical`'s flat 30 s timeout by input size -- but
only in `compress_tiff_zip.ps1`. Both `copy_exif` copies kept the flat timeout while their
docstrings said "Keep implementations identical", so a multi-hundred-MB pair could false-fail
the gate that authorises overwriting the original. No test pinned the parity.
- **Fix:** the scaling (and the new `-LoadFactor`) was copied into both `copy_exif` scripts,
  and `tests/test_ps_helper_parity.py` now extracts every duplicated function from the four
  backends and requires identical bodies, with four annotated known divergences (none
  reviewed by this round).
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `tests/test_ps_helper_parity.py`

### LOW - Timeouts Were Measured With One File and Failed Good Files Under Load
**Issue:** `0.25 s/MB` was measured with one file at a time. With W workers sharing the
disk each gets ~1/W of the throughput, so good files false-failed: jxl-photo round 47 lost
12 good files to timeouts with 17 workers.
- **Fix:** `_work_timeout` (wizard) and `Test-PixelIdentical`/`Test-ZipIntegrity` (backends)
  multiply the size-scaled part by the number of workers running at once (`_TIMEOUT_LOAD`,
  `-LoadFactor`); only the calls inside `-Parallel` blocks pass it, sequential callers keep 1.
- **Files:** `convert_tiff.py`, `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`,
  `copy_exif_to_TIFF_ps7.ps1`

## v2.5 - Audit Round 17

The wizard carried literal copies of the backends' shipped defaults (the jxl-photo #467/#528
class) and in two places passed a setting only when the answer differed from the copy -- so
editing a default at the top of a `.ps1` silently lost to the wizard's answer. The wizard now
reads the `param()` block of the backend it is about to run.

### MEDIUM - Safe Mode, LZW and the Worker Cap Were Passed Only When They Differed From the Default
**Issue:** `build_compress_command` passed `-SafeMode:$false` only when the answer was "no",
`-SkipLzwAsCompressed:$true` only when it was "yes", and `-CapWorkers` only when the answer was
above 0. All three are user-editable at the top of `compress_tiff_zip.ps1`/the Copy EXIF backends.
With `$SafeMode = $false` edited, a user answering "Safe mode? Yes" had nothing passed and the
backend processed multi-page TIFFs the summary said were skipped; with `$CapWorkers = 4` edited,
the answer "0 (no cap)" silently ran capped at 4.
- **Fix:** the wizard's decision is passed explicitly whenever it was made, even when it equals
  the shipped default (`-SafeMode:$true`/`:$false`, `-SkipLzwAsCompressed:$true`/`:$false`,
  `-CapWorkers 0`). The Copy EXIF backends keep only the positive LZW form -- there it is a
  `[switch]`, whose default is OFF by type.
- **Files:** `convert_tiff.py`

### LOW - Thumbnail, Duplicate-Name and Output-Folder Defaults Were Literal Copies in the Wizard
**Issue:** the prompts offered `256`/`"85"`/`jpg`/`Numbered`/`"0"` from literals instead of the
scripts' `param()` defaults, and "Configure thumbnail settings? No" wrote all three `thumb_*`
keys anyway -- so an edited `$ThumbSize`/`$ThumbQuality`/`$ThumbFormat`/`$DuplicateAction` was
always overridden. AutoFind, diagnose and the manifest collision check also kept their own
literal `zip`/`_export` list, so an edited `-ZipSubfolderName`/`-ExportMarker` was walked into as
if it were a source folder.
- **Fix:** a new `_backend_default(script, param)` reads the default from the backend's own
  `param()` block (falling back to the shipped value only when the file cannot be read or the
  value has the wrong type). Every prompt default, the "No" thumbnail path, the duplicate-name
  default and `_tool_output_names()` now come from it.
- **Files:** `convert_tiff.py`

### LOW - A Dead `export_marker` Setting
**Issue:** `ToolConfig.export_marker` (`"_EXPORT"`) was never read anywhere; editing it did
nothing.
- **Fix:** removed. An old config JSON with the key still loads (unknown keys are ignored) and the
  next save drops it.
- **Files:** `convert_tiff.py`

## v2.4 - Audit Round 16

A full audit of the four backends and the wizard against real files: Capture One 16-bit exports
(`TIFF16`, `TIFF16_Z8`) and multi-page film scans including an RGB+IR file whose IR channel is a
separate full-size `MASK` page (`raw_scan_2`, 700 MB per frame). Every finding below was traced to
the code path that causes it; the externally verifiable ones were reproduced on disk first. Each
fix is pinned by a test, and the round-16 classes in `tests/test_regression_classes.py` pin the
fixes in all three PowerShell backends at once so the copies cannot drift apart again.

The recurring theme this round: **gates that verified pixels but not metadata, and writes that were
safe only until something interrupted them.**

### HIGH - A Failed Metadata Restore Still Overwrote the Original (Copy EXIF, in-place)
**Issue:** the in-place `-CompressZip` flow writes EXIF into the original, builds a staged ZIP
(which magick does not populate with the full EXIF/XMP/IPTC block), then restores the tags into the
staged file with `exiftool -tagsfromfile`. The staged file was registered in the staging map
**before** the restore result was checked, so a failed restore -- or a failed `Backup-TiffMetadata`
container, whose own docblock says "the caller must REFUSE the write" -- still moved the
metadata-poor ZIP on top of the EXIF-bearing original. Reported as `WARN`, exit 0. The same hole
existed for a failed `Restore-TiffSubfileTypes`.
- **Fix:** the staging mapping is registered only after the restore, backup and subfiletype gates
  all pass. Any failure deletes the staged file, leaves the original untouched, and reports
  `ERROR (... - original untouched)` with a nonzero exit.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### HIGH - Ctrl+C Stranded Originals in `OLD_TIFFs/` With No Rollback
**Issue:** modes 0/9 move each original into `OLD_TIFFs/` before any worker runs, and the rollback
only executed on per-group processing errors -- never on an interrupt. A Ctrl+C left originals in
`OLD_TIFFs/` with no output and no `ROLLBACK` line; since discovery excludes `OLD_TIFFs/`, no later
run would ever touch or restore them.
- **Fix:** every move registers the triple (backup, original, destination) in
  `$script:movedOriginals`; the interrupt trap walks it and restores any original whose output is
  missing or fails a full decode (`Test-ZipIntegrity`), deleting the partial output first. Verified
  outputs are kept.
- **Files:** `compress_tiff_zip.ps1`

### HIGH - A Corrupt Output Blocked the Rollback Forever ("SKIP rollback (ZIP exists)")
**Issue:** without `-StagingDir`, the worker writes straight to the final destination. If magick
left a partial file behind (disk full, killed mid-write), the rollback saw a file at the
destination and skipped restoring the original -- leaving a corrupt file under the photo's name and
the pristine original hidden in `OLD_TIFFs/`.
- **Fix:** "ZIP exists" now means "ZIP exists **and decodes fully**". A destination that fails the
  integrity check is deleted and the original restored. The magick-failure paths also delete a
  partial `writeDst` when it is the final destination, not only when it is an in-place temp
  sibling.
- **Files:** `compress_tiff_zip.ps1`

### HIGH - The Copy EXIF Backends Passed Filenames to exiftool as Raw argv
**Issue:** round 4 routed every exiftool call in `compress_tiff_zip.ps1` through a `-@` argfile
beginning with `-charset filename=utf8`, because exiftool decodes argv in the ANSI codepage. The
Copy EXIF backends never got the port: their EXIF probe, ICC probe, `-tagsfromfile` copy,
compression probe and metadata restore all passed paths as plain argv, so a non-ANSI name
(`äphoto.tif`, CJK) failed or addressed the wrong file -- while the same script's
`Backup-TiffMetadata` handled that name correctly through an argfile.
- **Fix:** a single `Invoke-ExifTool` helper (UTF-8 argfile, one argument per line, exit code on
  `.ExitCode`) now backs every exiftool invocation in both backends, injected into the PS7
  `-Parallel` runspace. The fail-closed `Error opening file` checks are unchanged.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### HIGH - The Purge Gate Verified Pixels Only; Metadata Loss in the Parent Was Never Checked
**Issue:** workflow [6] deletes the `OLD_TIFFs/` backup when the compressed parent compares
pixel-identical. A backend that compressed successfully but lost EXIF/ICC/SubfileType (an exiftool
failure, or the restore-return bug below) still passed RMSE 0 on every page -- so the purge deleted
the last copy of that metadata.
- **Fix:** `_compare_tiff_metadata` now also requires `_metadata_matches`: per-IFD `SubfileType` on
  aligned page pairs, EXIF *presence* per compared page plus non-IFD groups file-wide, and ICC
  *identity* by SHA-256. Unreadable metadata or a missing exiftool refuses the purge (fail
  closed). EXIF is presence-not-identity because a bare `magick -compress zip` rewrite legitimately
  drops IFD0 user tags -- verified live, and pinned by the round-15 read-only tests.
- **Files:** `convert_tiff.py`

### HIGH - ImageMagick Globs `[`/`]` in Filenames, and a Glob Match Wins Over the Literal File
**Issue:** `_magick_spec` escaped `%` but not `[`/`]`, which ImageMagick reads as a filename glob.
With `Scan [1].tif` and `Scan 1.tif` in the same folder -- plausible scanner naming -- the
`[1]`-named file's compares could silently read the other file's pixels, and a `True` verdict from
`_compare_tiff_metadata` authorizes deleting the `OLD_TIFFs` backup. Verified live on IM 7.1.2:
a glob match **wins** over an existing literal file, and **no** escape exists on Windows
(`\[`, `[[]` and the `tiff:` prefix all fail or still glob).
- **Fix:** paths containing brackets are routed through a bracket-free hard-link alias (copy
  fallback cross-volume, wiped at exit); if the alias cannot be created, the spec returned is
  deliberately unopenable so every gate fails closed. Appended `[n]` page selectors are unaffected
  (callers append them after the function returns). The padded-conversion staging name is
  bracket-sanitized at creation so outputs never need an alias.
- **Files:** `convert_tiff.py`

### HIGH - `-ExcludeFolders` Degraded to Absolute-Path Matching With the Default `-InputDir .`
**Issue:** the round 14 fix made matching relative to the scan root, but the root itself was built
with `Join-Path $PWD.Path $dir` and never normalized: with the default `-InputDir .` it stayed
`C:\some\dir\.`. `Test-PathExcluded` then never recognised the root, fell into its "should not
happen" absolute-path fallback for **every** file, and matched exclusion names against the drive,
every ancestor and the root's own name -- the exact failure round 14 fixed, back through the
default parameter value. An ancestor name like `Documents` or `GitHub` excluded the entire run,
logged as a normal exclusion, exit 0. The same un-normalized root also broke the mode 5
grandparent clamp, collapsing output into `<root>\.\ZIP`.
- **Fix:** every `-InputDir` root is normalized with `[System.IO.Path]::GetFullPath()` right after
  the join.
- **Files:** `compress_tiff_zip.ps1`

### MEDIUM - Modes 6/7 Could Write Output Outside the Chosen `-InputDir`
The `_EXPORT` marker was matched against the file's **absolute** directory -- including segments
above the root -- so `-Mode 6 -InputDir C:\jobs\_EXPORT\archive` wrote to
`C:\jobs\_EXPORT\ZIP\...`, outside the selected tree. Both discovery and `Resolve-Output` now match
the marker **relative to the scan root** (the round 14 rule); a marker above the root yields no
prefix and the file is reported rather than written outside.
- **Files:** `compress_tiff_zip.ps1`

### MEDIUM - The 30-Second magick Timeout False-Failed the Files This Toolkit Exists For
A full decode+compare of a 500 MB film scan takes 20-35 s on a fast disk (the function's own
`.NOTES` said so), and every integrity/pixel gate ran under the same `-MagickTimeout`. Mode 8 and
every in-place replace therefore refused 500-700 MB scans. The effective timeout is now
`max(base, ceil(sizeMB * 0.25))` on the PowerShell side and `base + sizeMB * 0.25` in
`convert_tiff.py`, floors unchanged -- a 700 MB scan gets ~3 minutes.
- **Files:** `compress_tiff_zip.ps1`, `convert_tiff.py`

### MEDIUM - A Page-Short Multi-Page Output Shipped as `OK` in Modes 1-7
On a damaged multi-page scan with `-SafeMode:$false`, magick can write fewer pages than the source;
only the in-place and mode 8 paths had a gate. Modes 1-7 now compare source/output page counts
after the write; a shrink or an unreadable output is an `ERROR (page count shrink)` and the partial
file is dropped.
- **Files:** `compress_tiff_zip.ps1`

### MEDIUM - `copy_exif` In-Place ZIP Dropped the File's mtime
The code read `LastWriteTime` from the destination **after** the move replaced it -- a self
-assignment. The original's mtime is now captured before the move and applied after, matching the
`-P` behaviour of the EXIF-only path.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### MEDIUM - `-unsafe` Stamped the JPEG's Geometry Onto the TIFF
The JPEG→TIFF `-tagsfromfile` copy passed `-unsafe`, lifting exiftool's block on tags that describe
the image data. Verified live with an 80x60 JPEG and a 200x150 TIFF: the TIFF came out tagged
`Orientation=Rotate 90 CW` and `ExifImageWidth=80`. `-unsafe` is gone, replaced by explicit
exclusions (`--ImageWidth --ImageHeight --ImageLength --ExifImageWidth --ExifImageHeight
--PixelXDimension --PixelYDimension --Orientation --ThumbnailImage --PreviewImage --JpgFromRaw`).
Same live pair afterwards: geometry untouched, `DateTimeOriginal`/Make/XMP/IPTC/MakerNotes copied.
The TIFF→TIFF restore copy keeps `-unsafe` -- it restores between identical files.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### MEDIUM - The Padded-File Converter Treated Any Smaller Page as a Thumbnail
`_tiff_extra_pages_are_thumbnails` excused an **untagged** page merely for being smaller than page
0, and the padded-compress path then down-converted it to 8-bit without ever diagnosing it -- while
the purge path's `_image_page_indices` required the `REDUCEDIMAGE` tag. The two classifiers now use
the same rule: tag **and** strictly smaller. An untagged extra page refuses the lossy path.
- **Files:** `convert_tiff.py`

### MEDIUM - Small Gates Hardened
- `_restore_subfile_types` returning False was ignored; the file now gets a
  `subfile_restore_failed` status, a WARN, and the original is preserved (`convert_tiff.py`).
- `exif_ok` accepted exiftool's exit 0 with warnings that tags went unwritten; a warning
  containing `sorry`/`not written`/`can't` now fails the copy (`convert_tiff.py`).
- Heuristic-match detection used case-sensitive `-cne`, so an exact case-differing stem pair
  (`DSC_0001.tif` / `dsc_0001.jpg`) was reported as a heuristic WARN and failed `-FailOnWarn`
  runs (Copy EXIF backends).
- The 259-char guard now charges the +26 characters the in-place temp sibling adds, so a
  234-259-char destination no longer fails inside magick with a bare "No such file or directory"
  (`compress_tiff_zip.ps1`).
- Mode 2 with a relative `-OutputDir` and several `;` roots scattered one output per root, and
  cross-root name collisions were never seen; the output is resolved once against `$PWD`
  (`compress_tiff_zip.ps1`).

### LOW
- Mode 4 `-ZipSuffix` was an unescaped `-replace` replacement; `$` in it is now doubled.
- `-InputDir` lists are deduped (`A;A` no longer double-processes) in both compress and Copy EXIF.
- File lists are sorted before duplicate-name claiming, so `_v2` assignment is reproducible
  (compress, Copy EXIF, thumbnail generator).
- Dry runs now carry `FinalDst`, so the collision-rename note shows on `DRY` lines.
- `generate_thumbnails.ps1`: only `name_thumb-<digits>.<ext>` counts as a `-Page all` frame (a
  stray `photo_thumb-old.jpg` no longer suppresses generation forever); `-Remove` matches the
  OutputDir tail literally instead of via `-like`; `-FolderPattern` is escaped before `-like`.
- `convert_tiff.py`: the error tuple no longer carries the **source** path in the temp-file slot;
  the OLD_TIFFs undo skips non-files; AutoFind excludes `old_padded`; the plain-text wizard
  validates `thumb_format` instead of crashing at binding; `temp_dir.mkdir` failures fall back to
  the system temp with a message; a corrupt config file warns on stderr instead of silently
  reverting to defaults.
- A partial `.mie` container is deleted when `Backup-TiffMetadata` fails (Copy EXIF backends).

### Verified correct, not changed
- The `[IFDn] SubfileType:` regex in `convert_tiff.py` matches exiftool 13.59's `-a -G1 -s -s -n`
  output exactly (tested on a synthetic multi-page TIFF).
- `_compare_tiff_metadata`'s page-count gate and IR-page refusal could not be false-passed with the
  RGB+IR or Capture One main+thumbnail shapes.
- The MIE backup/restore round-trip, the run-scoped staging prefixes, and the manifest loader
  guards all behaved as designed.

## v2.4 - Audit Round 15

Started from a full re-read of the four backends and the wizard, with every finding reproduced on
disk before it was fixed and pinned by a test that fails when the fix is reverted (6 targeted
mutations, all caught). Real files again: `tiff_scan`, `raw_scan_2`, `TIFF16`.

The recurring theme this round: **a fix that stopped at the first tool.** The `%` work already in
flight had made every ImageMagick filename *spec* escape correctly. exiftool expands the same kind
of code in a different argument, and the Python mirror had not been touched at all -- so the same
`%` walked straight through the half of the pipeline nobody had looked at. Two of the three tools
that read a path were fixed; the third silently ate the metadata.

### CRITICAL - A `%` in the File Name Stripped Every Metadata Tag, and exiftool Reported Success
**Issue:** `exiftool -tagsfromfile SRCFILE` expands printf-style **filename format codes** in
`SRCFILE`. `50%off.tif` is read as `50ff.tif` (`%o` consumed), `100%dpi.tif` as `100pi.tif`.
exiftool prints `Warning: Error opening file` and **still exits 0**, so every caller's
`$LASTEXITCODE -ne 0` check passed. The output carried no EXIF, XMP, IPTC or GPS at all and the
run reported `OK` with exit 0:

```
[1/2] OK (Uncompressed -> ZIP) | 50%off.tif
[2/2] OK (Uncompressed -> ZIP) | plain.tif
Done: 2 OK | 0 skipped | 0 warnings | 0 errors

exiftool -EXIF:Make -EXIF:Artist "50%off.tif"  ->  (nothing)
exiftool -EXIF:Make -EXIF:Artist plain.tif     ->  FujiTest / Ricardo
```

In **mode 8 with `-DeleteSource` this is permanent**: the source is removed right afterwards.
Copy EXIF was hit on both sides -- the JPEG it reads tags *from*, and the TIFF it restores tags
from into the staged ZIP -- so a `50%off.jpg` / `50%off.tif` pair reported `OK+ZIP` while the TIFF
never received any EXIF.

Doubling does **not** escape it (verified on exiftool 13.59): `50%%off.jpg` -> `50%ff.jpg`,
`50%%%off.jpg` -> `50%%ff.jpg`. Each extra `%` is emitted literally and the trailing `%o` is
consumed anyway. Only the `-tagsfromfile` **argument** is expanded; the source *file operand* is
not, which is what makes the fix possible.

Why it survived the `%` work already in flight: the in-place paths already route through
`Backup-TiffMetadata`, whose MIE container lives in `%TEMP%` under a generated name with no `%`
in it -- and those are exactly the paths the new `%` tests exercised.
- **Fix:** `Backup-TiffMetadata` now triggers on **two** conditions, not one: the write
  overwrites its own source (as before), **or** the source name contains a `%`. The container it
  already produced answers both, so all three compress workers were fixed by widening one
  condition. The same function was added, byte-identical, to both Copy EXIF backends and used at
  both of their `-tagsfromfile` sites. `_safe_tag_source` mirrors it in `convert_tiff.py` for the
  padded-file conversion, which replaces the original with a lossy 8-bit rewrite. `-o` is
  format-expanded too, so a `%` anywhere in `%TEMP%` fails the container closed rather than
  writing it somewhere else.
- **Fix (generic):** every `-tagsfromfile` call now runs with **one** `-q` instead of two -- the
  second suppresses warnings, and the warning is the only signal exiftool gives -- captures the
  output, and treats `Error opening file` as a failure regardless of the exit code. That catches
  the whole class, not just `%`. Benign per-tag warnings (scanner files emit plenty) and a
  legitimately tag-less source stay non-fatal.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `convert_tiff.py`

### HIGH - Modes 1-7 Walked Into `OLD_TIFFs/` and Compressed the Backups
**Issue:** `OLD_TIFFs` holds the pristine originals modes 0/9 deliberately archived. Only the
legacy scan, `Get-Files-Mode8` and the modes 0/9 task builder excluded it, each with its own
**absolute** regex; `Get-Files-Mode2` through `Get-Files-Mode7` had nothing at all. The run even
printed `(N in OLD_TIFFs)` with a code comment reading *"already processed, will be skipped"* --
about files it went on to compress.

The result is worse than duplicated work. The real file is already Deflate, so it is `SKIP`ped,
which leaves the **backup** as the only candidate: it claims the output name, or loses the
collision guard and lands as `_v2`. After a mode 9 run, mode 2 into a flat folder produced:

```
Found: 2 TIFF(s) (1 in OLD_TIFFs)
[1/2] SKIP (Adobe Deflate) | a.tif      <- the real file
[2/2] OK (Uncompressed -> ZIP) | a.tif  <- the backup
=>  FLAT/a_v2.tif   and no a.tif at all
```

Mode 3 wrote `OLD_TIFFs/ZIP/a.tif`; mode 5 wrote `ZIP/a_v2.tif`. All of it then confuses the
Restore and Delete OLD_TIFFs workflows, which start finding `ZIP/` folders inside the backups.
- **Fix:** one `$script:toolOutputNames` list applied in the collection loop, so **every** mode is
  covered and a new mode is covered the day it is added. Matched **relative to the scan root** via
  `Test-PathExcluded` -- the round 14 rule -- which also means pointing `-InputDir` straight at an
  `OLD_TIFFs` folder now works in every mode; the three absolute regexes it replaces made that
  impossible in the modes that had one. The `(N in OLD_TIFFs)` note is gone: it is always zero
  now, and it never described what the run did.
- **Files:** `compress_tiff_zip.ps1`

### MEDIUM - Files Left by an Interrupted Run Were Compressed as Photos
**Issue:** Two file shapes this toolkit writes are not photos, and both end in `.tif`:
`<8 hex>_<12 hex>_<name>.tif` (a staged file) and `<name>.<8 hex>_<12 hex>.tif` (the temp sibling
of an in-place write). A run interrupted between the write and the move leaves one behind, and
every later run discovered it as an ordinary source -- compressed, kept, counted as a photo, and
in mode 8 given a `[SOURCE DELETED]` line of its own.

Two reasons they were left: `$script:cleanupDirs` in the Copy EXIF backends only ever held
`-StagingDir`, so with no staging directory -- where the staged file is written **into the source
folder** -- the interrupt trap had nothing to clean; and the mode >= 0 `-Parallel` worker built
its temp sibling without the `$runStagingId` prefix the other two workers use, so it could not
even be attributed to a run.
- **Fix:** discovery skips both shapes by name, in every mode, and reports the count. By name, so
  a **concurrent** run's in-flight files are skipped too -- never deleted. The Copy EXIF backends
  register whatever folder they actually stage into for cleanup, and the third worker's temp
  sibling now carries the run id like its twins.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### MEDIUM - The Thumbnail Generator Silently Refused `_EXPORT` and `ZIP` Trees
**Issue:** `generate_thumbnails.ps1` carried a hardcoded exclusion list --
`OLD_TIFFs, OLD_TIFF, ZIP, converted_zip, _EXPORT` -- with no flag to override it, no line in the
log, and no mention in the docs. Two of those entries are wrong for this toolkit: `_EXPORT` is
what compress modes 6/7 exist to process, and `ZIP/` is where modes 1/3/5/6/7 **put** the
compressed library. "Generate thumbnails for my compressed library" produced nothing and looked
exactly like an empty folder:

```
2024/_EXPORT/TIFF/e.tif + 2024/normal/n.tif, -Recursive  ->  "Found: 1 TIFF(s)"
```
- **Fix:** `ZIP` and `_EXPORT` dropped from the default; what is left really is backup/tool
  output. `-ExcludeFolders` added with the same contract as the other three backends (segment
  match, relative to the root, paths refused), so the old behaviour is one flag away. Every run
  now logs how many files were left out. The wizard asks the question for workflow 8 too.
- **Files:** `generate_thumbnails.ps1`, `convert_tiff.py`, `docs/README_generate_thumbnails.md`

### MEDIUM - `-Page all` Made `-Page 0` Permanently Unrunnable
**Issue:** With `-Page all` ImageMagick writes `name_thumb-0.jpg`, `name_thumb-1.jpg`, ...; with
`-Page <n>` it writes `name_thumb.jpg`. `Test-ThumbExists` looked for the frame set
**unconditionally**, so once a `-Page all` run had happened every later `-Page 0` run reported
`SKIP (exists)` for every file, and `name_thumb.jpg` could only be produced by deleting the frames
by hand.
- **Fix:** the frame set is only accepted when the caller actually asked for `-Page all`. The
  repeat-is-a-no-op behaviour for identical flags is unchanged, and the docs now say plainly that
  the check is by name -- changing `-Size` alone does not regenerate anything.
- **Files:** `generate_thumbnails.ps1`, `docs/README_generate_thumbnails.md`

### MEDIUM - The Python Mirror Never Got the `%` Filename-Spec Fix
**Issue:** Seven call sites in `convert_tiff.py` build `f"{path}[0]"` specs without escaping, so
for any `%` name workflow **[6] Delete OLD_TIFFs** returned `(False, 'magick identify failed')` --
a permanent `MISMATCH`, meaning those backups could never be cleaned up -- and workflow
**[7] Diagnose** printed an ERROR line for every one. Fail-closed, so nothing was deleted, but the
message blamed the file rather than the tool.
- **Fix:** `_magick_spec()` mirrors `ConvertTo-MagickPathSpec`, applied to every spec and every
  output path (a plain input stays literal, same rule as the backends).
- **Files:** `convert_tiff.py`

### LOW - A Failed Move Took the Whole Padded-File Workflow Down
**Issue:** In `_compress_padded_files` the `try/except` covered the backup into `OLD_PADDED/`, but
the `_safe_move(tmp8, final_dst)` right after it was bare. A failure there raised out of the loop:
the remaining files were never processed, no summary was printed, and the original sat in
`OLD_PADDED/` looking as though it had been replaced. `run_undo_old_tiffs` already had `_try_move`
for exactly this shape.
- **Fix:** the move is guarded per file; on failure the backup is put back, the file is reported,
  and the run continues.
- **Files:** `convert_tiff.py`

### LOW - Two Compression Probes Disagreed About Which IFD to Read
**Issue:** The batched map and both Copy EXIF backends read `-IFD0:Compression`. The three
compress workers' per-file fallback read plain `-Compression` and took line `[0]` -- which is the
first IFD that **has** the tag, not necessarily IFD0. Same bug four other call sites had already
fixed, surviving on the fallback path.
- **Fix:** all four probes read `-IFD0:Compression`.
- **Files:** `compress_tiff_zip.ps1`

### LOW - Mode 8 Replaced Originals Without `-DeleteSource`, and the Docs Said Otherwise
**Issue:** Mode 8 resolves `finalDst == srcPath` for a `.tif` source, so the verified output is
moved on top of the original whether or not `-DeleteSource` was passed. The flag only decides the
fate of a `.tiff` source, whose output is written beside it as `.tif`. The README read
"Originals deleted after confirm", which suggests nothing is touched without it.
- **Fix:** the run says so at startup when mode 8 is used without the flag, and the README row
  describes what actually happens. Behaviour unchanged -- the pixel gate has always guarded it.
- **Files:** `compress_tiff_zip.ps1`, `README.md`

### LOW - Test Suite: Two Stale Assertions and One Helper Carrying the Bug It Was Pinning
**Issue:** Three tests failed against correct code. `rmse_pages` built `f"{path}[{page}]"` without
escaping `%` -- the very bug `TestPercentInFileNames` exists to pin -- so it opened `500ff.tif`
and reported the *product* as broken. And
`test_legacy_in_place_writes_go_through_verified_temp_sibling` had only its first count raised
from 2 to 3 when the in-place guard grew a third worker; the other two assertions were left
behind.
- **Fix:** the helper escapes like the backends do, and the two counts match the three workers.
- **Files:** `tests/test_regression_classes.py`

### Docs
- README: mode 4 does not rename anything (it creates a sibling `<parent>_ZIP` folder and leaves
  the source folder in place); the mode 8 row was rewritten (above).
- `docs/README_generate_thumbnails.md`: `-Quality` is deliberately **not** passed for `png` or
  `tif`; folder exclusions documented; `-ExcludeFolders` added to the parameter table.

## v2.3 - Audit Round 14

### 🟠 MEDIUM - `-ExcludeFolders` Matched the Absolute Path, Not the Tree Below the Root
**Issue:** The exclusion split each file's **absolute** directory and tested every segment --
the drive letter, every folder above the one the user pointed at, and the scan root's own name.
An entry matching any of those excluded the entire run, logged it as a normal exclusion and
exited 0. `FileInfo.DirectoryName` is always absolute, even when `Get-ChildItem` was handed a
relative path, so this was never visible from the call site. Reproduced on
`%TEMP%\exclchk\TESTE` with `raw_scan\a.tif` and `_EXPORT\TIFF16\b.tif`:

```
-ExcludeFolders      kept
(none)               a.tif, b.tif
_EXPORT              a.tif            <- correct
raw_scan             b.tif            <- correct
TESTE (the root)     (NOTHING)        <- the whole run, silently
Temp (an ancestor)   (NOTHING)        <- the whole run, silently
```

The two correct rows are the normal case, which is why it went unnoticed: you would not
normally name an ancestor. It bites when a folder you legitimately want to exclude also
appears above the root -- `zip`, `logs`, `old`, `temp`, `export`, a year, a client name.
- **Fix:** New `Test-PathExcluded` in all three backends matches only segments **below** the
  scan root, following `jxl-photo`'s `_is_tool_output_path` exactly: `p.relative_to(root)`
  strips the root, so a folder passed *as* a root is not excluded by its own name (pointing
  the tool at `..._EXPORT` to process it still works), and a path that is somehow not under
  the root falls back to the whole path -- in doubt, skip. Forward slashes are normalised
  first, so a `-InputDir` given with `/` still matches.
- **Note:** the Copy EXIF backends read each folder non-recursively, so in practice nothing
  sits below their roots to exclude. The flag is still accepted and applied there for
  consistency (the wizard asks once per workflow), but it only really bites in the recursive
  compression modes. Documented in both READMEs.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`,
  `README.md`, `docs/README_compress_tiff_zip.md`

## v2.3 - Audit Round 13

Driven by the same real files as round 12 (`raw_scan`, `raw_scan_2`, `tiff_scan`, `TIFF16`), with
every finding reproduced on disk before it was fixed and pinned by a test that fails when the fix
is reverted (13 targeted mutations, all caught). Round 12's suite of 243 tests passed against
every bug below -- they all sat outside its coverage.

The recurring theme this round: **the toolkit was not checked against its own output.** Two of the
three serious findings only appear on the *second* run over a file the toolkit itself wrote, and
one whole mode failed on nothing but the length of the names it generates.

### 🔴 HIGH - `-GenerateThumbnail` Left ImageMagick's `PAGE` Stamp on the Main Image
**Issue:** The thumbnail path is deliberately exempt from `Restore-TiffSubfileTypes` (it builds a
new page layout rather than copying the source's), and the only marker it wrote was
`-IFD1:SubfileType#=1`. ImageMagick stamps `PAGE` (2) on page 0 of every multi-page write, so that
stamp survived: **every** thumbnail-generated file claimed its main image was one page of a
multi-page document instead of a full-resolution image. On `tiff_scan/000001-rescan.tif`:

```
source: [IFD0] SubfileType: 0   [IFD1] SubfileType: 1
output: [IFD0] SubfileType: 2   [IFD1] SubfileType: 1
```

This is the same tag damage `Restore-TiffSubfileTypes` exists to undo on the normal path, and
`convert_tiff.py` already documented the behaviour ("magick stamps PAGE on IFD0 of multi-page
output; clear it when the source had none") -- the thumbnail path never acted on it.
- **Fix:** New `Set-TiffThumbMarkers` writes **both** markers: the thumbnail page gets
  `REDUCEDIMAGE`, the main page gets back the numeric marker the source carried (or has the tag
  cleared when the source had none). It reads the source with `exiftool -n -SubfileType`, never
  `%[tiff:subfiletype]`, which cannot tell an absent tag from an explicit 0. Called from all three
  workers and injected into both `-Parallel` runspaces.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 HIGH - `-ThumbPage 0` Produced Files the Toolkit Then Refused Forever
**Issue:** With the thumbnail first, the output is `[thumb, main]`. Every page classifier in the
project -- `Test-TiffHasOnlySubfilePages` (SafeMode), `Test-ThumbnailSafeSource`, both `copy_exif`
backends and the Python mirror -- treats page 0 as the main image and measures the other pages
against it, so the *full-size* main image at page 1 read as a real extra page:

```
-ThumbPage 0 output:  IFD0 SubfileType 1 (128x96)   IFD1 SubfileType 2 (800x600)
next run:             [1/1] MULTI (2 IFDs - skipped) | thumbfirst.tif
```

From then on the file was skipped by every compress and copy_exif run, and refused by
`-GenerateThumbnail` itself. Round 7 fixed which IFD the marker went to; the consequence was never
followed through.
- **Fix:** `-ThumbPage 0` is refused at startup (exit 1) with an explanation, and the now
  unreachable thumbnail-first branches were removed from the three workers. Documented in
  `README.md` and `docs/README_compress_tiff_zip.md`.
- **Files:** `compress_tiff_zip.ps1`, `README.md`, `docs/README_compress_tiff_zip.md`

### 🟠 MEDIUM - Mode 8 Failed on Every File Because of the Names It Generates
**Issue:** Staged files were named `<32 hex>_<32 hex>_<name>` (+66 characters) and mode 8's
default staging folder `compress_staging_mode8_<32 hex>` (+55) is created **inside the input
tree**. Windows still refuses paths over 260 characters and `magick.exe` is not long-path aware,
so on a normally nested archive every file failed with a bare, causeless error:

```
ERROR (magick) | p2.tif | magick.exe: unable to open image '...' : No such file or directory
Done: 0 OK | ... | 4 errors            (the same run at C:\tw_t: 4 OK [SOURCE DELETED])
```

Measured staged path: 275 characters. The failure was safe -- sources were preserved and the run
exited 1 -- but the whole run was lost and nothing said why.
- **Fix:** Run id shortened to 8 hex and the per-file id to 12 (66 -> 22 characters) in all three
  backends; mode 8's staging folder is now `_cs8_<8 hex>` (`Get-Files-Mode8` still excludes the old
  long form so a leftover directory is not picked up as input). A fail-closed guard now refuses an
  over-long path *before* any directory is created and before modes 0/9 move anything, reporting
  `ERROR (path too long: N chars, Windows allows 259)`.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟠 MEDIUM - `Repeat last workflow` Could Flip SafeMode Back On
**Issue:** `run_repeat_last` swapped `argv[0]` for the currently detected PowerShell and replayed
the journalled command otherwise unchanged. A command recorded under `pwsh` is in `-File` form, and
`powershell.exe` 5.1 cannot bind `-SafeMode:$false` through `-File` -- the argument arrives as the
**string** `'$false'`, which is truthy. The repeat therefore ran with SafeMode **ON** when the user
had turned it off: exactly the trap `_wrap_ps5_command` was written to avoid. The same swap left a
`copy_exif_to_TIFF_ps7.ps1` command pointing at the PS7 backend while running it under PS5 (and
vice versa), and `deletes_sources` never matched under PS5, where every argument is folded into one
`-Command` string -- so the "this DELETES sources" warning was silently skipped.
- **Fix:** The journal is reduced to its shell-neutral `[script, *args]` (`_journal_parts`, with
  `_unwrap_ps5_invocation` as the exact inverse of the `-Command` quoting) and rebuilt for the shell
  detected now, re-applying `_wrap_ps5_command` and picking the `copy_exif` backend that matches.
  An unrecognisable journal is refused rather than guessed at.
- **Files:** `convert_tiff.py`

### 🟠 MEDIUM - Sequential Worker Reported Marker Failures Differently From the Parallel Ones
**Issue:** `Process-TiffJob` (the PS5 worker, and the legacy PS5 path) logged a bare
`Write-Log "WARN (subfiletype restore failed)"` and returned `OK`, while both `-Parallel` workers
folded the same event into the result string as `WARN (...) [subfiletype restore failed]`. The same
failure was therefore a counted warning on PS7 and a clean `OK` on PS5, and the PS5 line printed
without the `[n/total]` prefix every other result line carries -- the project's own PS5/PS7
divergence class.
- **Fix:** `Process-TiffJob` accumulates `$thumbMarkerFailed` / `$subfileRestoreFailed` and builds
  its result exactly like the parallel workers.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 LOW - Python Mirror Deleted the Explicit `SubfileType 0` Every Scanner TIFF Carries
**Issue:** `_restore_subfile_types` read the markers with `magick %[tiff:subfiletype]`, which prints
an empty string both for an absent tag and for an explicit `0`, and mapped only four symbolic
names. The padded-file conversion (workflow 7) therefore deleted the tag instead of preserving it:

```
before: [IFD0] SubfileType: 0   [IFD1] SubfileType: 1
after:                          [IFD1] SubfileType: 1
```

The PowerShell twin was fixed for exactly this in round 12; the mirror was left behind, and the
test that covers it used a fixture whose IFD0 had no marker at all, so it could not fail.
- **Fix:** Rewritten to read `exiftool -a -G1 -n -SubfileType` and rewrite the numeric values,
  clearing pages the source did not mark -- a faithful mirror of `Restore-TiffSubfileTypes`. New
  helper `_tiff_page_count`.
- **Files:** `convert_tiff.py`

### 🟡 LOW - `-GenerateThumbnail` Was a Silent No-Op on an Already-Compressed Library
**Issue:** The "already compressed" SKIP runs before the thumbnail step, so `-GenerateThumbnail`
on a Deflate library produced nothing at all and still reported a clean run
(`SKIP (Adobe Deflate) | already.tif`, no output file). Nothing in the docs said
`-SkipCompressedWithThumb` was also required.
- **Fix:** The skip line now says `[no thumbnail added: pass -SkipCompressedWithThumb]` in all four
  decision points, and both READMEs document it.
- **Files:** `compress_tiff_zip.ps1`, `README.md`, `docs/README_compress_tiff_zip.md`

### 🟡 LOW - Purge Was Blocked Whole by a Backup With No Counterpart
**Issue:** `run_purge_old_tiffs` treated "parent file missing" as a mismatch, which aborts the
entire purge. A healthy folder reaches that routinely: modes 0/9 rename a backup when one of that
name already exists (`photo_20260805_101500.tif`) and a `photo.tiff` source produces `photo.tif`,
so the names need not line up. The result was a dead end with a misleading reason.
- **Fix:** Such a file is now classified as an orphan: never deleted (it is the only copy left),
  reported as `KEPT` with the reason, and no longer blocking the files that did verify. Real
  mismatches still abort the whole purge. When nothing is deletable the run says so.
- **Files:** `convert_tiff.py`

### 🟡 LOW - Copy EXIF Backends Kept Three Shapes the Compression Backend Had Fixed
**Issue:** (a) the compression probe read `-Compression` for every IFD and `-match` on an array is
truthy when **any** page matches, so an uncompressed main image with a compressed thumbnail page
would be reported "already ZIP"; (b) the `-SkipIfTiffHasExif` gate read `$LASTEXITCODE` after
`... | Select-Object -First 1`, which stops the upstream pipeline and can leave a stale value in a
gate that decides whether a TIFF may be overwritten; (c) `Restore-TiffSubfileTypes` was called
without `-TimeoutSec`, ignoring `-MagickTimeout`.
- **Fix:** `-IFD0:Compression` plus `"$(@($comp)[0])".Trim()`, the exit code captured before any
  pipeline-stopping operator, and the timeout passed through.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 LOW - Log Named a Folder the Run Never Wrote To
**Issue:** Tasks were grouped by the **parent** of the output folder, so `-- Group:` and
`-> Moved N file(s) -> <dir>` named the wrong directory -- for TIFFs directly under the input root
that was the drive root (`-> Moved 3 file(s) -> c:\` for files written to `C:\tw_t`), which reads
like the run scattered files into the root. The pre-create step also created the parent instead of
the output folder.
- **Fix:** Group by `GetDirectoryName($_.FinalDst)`.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 LOW - RMSE Was Parsed Out of a Stream That Also Carries Warnings
**Issue:** `magick compare -metric RMSE ... null:` prints the metric on **stderr**, and mixes its
TIFF warnings into the same stream. On the real scan files that reads
`0 (0)compare: Wrong data type 3 for "PixelXDimension"; ...`. The metric happens to come first, so
the regex found it -- but this text feeds the gate that authorises permanently deleting an
original, and a warning emitted while *reading* would be parsed as the metric.
- **Fix:** `_strip_magick_noise` removes tool chatter before either parse. The absolute-RMSE
  format is deliberately kept (switching to `%[distortion]` on stdout would change the number the
  diagnose workflow reports).
- **Files:** `convert_tiff.py`

### 🟢 INFO - Two Limitations Documented Rather Than "Fixed"
- **Conversions are deliberately not under `-MagickTimeout`.** Wrapping them was in the plan and
  then dropped: the default is 30 s, and a single 500 MB scan takes 20-35 s to compress, so the
  timeout would abort real work. The probes stay wrapped; a hanging conversion hangs the run,
  which is visible, interruptible and non-destructive.
- **`Invoke-MagickWithTimeout` leaks one runspace per timeout.** `BeginStop` is asynchronous;
  disposing there would block on the native `magick.exe` child, which is precisely what the
  timeout exists to avoid. Both are now stated in the function's `.NOTES`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - `generate_thumbnails.ps1` Cosmetics
**Issue:** `Process-Results` read `$total` through dynamic scoping (breaks under `Set-StrictMode`),
and `-quality` was passed for every format -- ImageMagick reinterprets it for PNG as zlib level +
filter, so `-Quality 85` quietly chose a worse PNG compression than the default.
- **Fix:** `$script:total` throughout; `-quality` only for `jpg`/`jpeg`.
- **Files:** `generate_thumbnails.ps1`

## v2.3 - Audit Round 12

> Rounds 8-11 shipped as commits (`83c08af`, `bdac2c1`, `22a763f`, `f78c9d5`) without a section
> here. They are part of v2.3 as well; see the commit messages for their findings.

Driven by real scanner files (`raw_scan`, `raw_scan_2`: RGB + reduced preview + **full-size IR
`MASK` page**; `tiff_scan`: RGB + preview; `TIFF16`/`TIFF16_Z8`: Capture One ProPhoto exports with
an embedded thumbnail). Every finding was reproduced on disk first, and every fix is pinned by a
test that fails when the fix is reverted (17 of 18 targeted mutations are caught; the 18th is a
provably redundant defensive line, noted in the source).

The recurring theme this round is different from rounds 6-7: not "a fix that was never
generalised", but **gates that only checked what was cheap to check**. Three separate paths
authorised destroying data on a decode check alone, and a decode check cannot see a missing page.

### 🔴 CRITICAL - `-GenerateThumbnail` Silently Dropped Every Page But the First
**Issue:** The thumbnail path rebuilds the output from page 0 only (`"$srcPath[0]"`) and writes
main + freshly generated thumbnail. Every other source page was discarded, and the result line was
a clean `OK`. On a 3-page scanner file:

```
pages before: 3    [1/1] OK (Uncompressed -> ZIP) | scan3.tif    pages after: 2
```

In **legacy mode (no `-Mode`, in-place)** the loss was irreversible: the only gate there was
`Test-ZipIntegrity`, a decode check, and a page-short TIFF decodes perfectly. Modes 0/9 kept the
original in `OLD_TIFFs/` but still reported `OK`; mode 8 was already safe because its gate
pixel-compares page counts.
- **Fix:** New `Test-ThumbnailSafeSource` (fail-closed) runs in all three workers before any
  write. A source whose extra pages are all `REDUCEDIMAGE`/`REDUCED` is processed and reported as
  `[thumb replaced]`; anything else -- scanner IR, Photoshop layers, a second photo -- is refused
  with `ERROR (-GenerateThumbnail refused) | ... | would drop N extra page(s)`. The check runs
  before the dry-run return, so a dry run reports the refusal too.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - Legacy In-Place Replacement Was Authorised by a Decode Check Alone
**Issue:** Both legacy workers replaced the original with the temp sibling after
`Test-ZipIntegrity` only. That is the same class as the bug above and the reason it was silent:
truncated pages, a wrong bit depth and a colorspace shift all still decode.
- **Fix:** In-place replacement now requires `Test-ZipIntegrity` **and** `Test-PixelIdentical`
  (the gate mode 8 already used), skipped only on the thumbnail path, which legitimately rewrites
  the pages. Verified by sabotaging `magick` to emit a page-short file: both hosts now report
  `ERROR (in-place verification failed - original untouched)` and leave the source at 3 pages.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 HIGH - `copy_exif` SafeMode Did Not Protect the Files the README Promises
**Issue:** `README.md` says Safe Mode "skips multi-page TIFFs (**scanner IR files**, Photoshop
layers)". The `copy_exif` call site omitted `-AllowedSubfileTypes` and fell back to the parameter
default, which also allows `MASK` and `PAGE` -- so a full-size IR channel counted as a thumbnail:

```
Image2.tif  pages=3  copy_exif_says_safe=True   compress_says_safe=False
```

`compress_tiff_zip.ps1` passes the restricted list explicitly at all four of its call sites.
- **Fix:** Both `copy_exif` scripts now pass `@("REDUCEDIMAGE", "REDUCED")` explicitly. The three
  backends give the same verdict for the same file, pinned by a test.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🔴 HIGH - `copy_exif -CompressZip` Overwrote the Original With No Pixel Check
**Issue:** The staged ZIP is moved on top of the TIFF it came from and there is no `OLD_TIFFs`
backup on that path, yet the only thing authorising the move was `magick`'s exit code.
- **Fix:** `Test-PixelIdentical` ported into both scripts (with the `PixelCompareFnDef` capture
  and runspace re-injection PS7 needs) and applied before the metadata copy; on failure the staged
  file is dropped and the original is left untouched. Verified by mutation on both hosts.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🔴 HIGH - Mode 5 Collapsed the Whole Tree When `-InputDir` Used Forward Slashes
**Issue:** The "never climb above the input root" guard compared with a hardcoded backslash
(`$gpL.StartsWith("$rootL\")`). `-InputDir` is used verbatim, and `/` is a legal Windows
separator, so the compare failed for every nested file and the fallback fired every time:

```
-InputDir "...\M5b"   ->  M5b/other/ZIP/a.tif      (correct)
-InputDir ".../M5"    ->  M5/ZIP/a_v2.tif          (collapsed + spurious rename)
```

Two different photos ended up as `a.tif` and `a_v2.tif` in one folder. This was the only
hardcoded separator left in the repo; every other path test already used `[\\/]`.
- **Fix:** `$inputRootP` is normalised once at the top of `Resolve-Output`. Both path forms now
  produce byte-identical output trees on both hosts.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Thumbnails Ignored the Source ICC Profile
**Issue:** `-colorspace sRGB` converts between *colorspaces*, not between *ICC profiles*. On a
TIFF ImageMagick already reads as RGB it is a no-op, and `-strip` then discarded the source
profile, so a ProPhoto export was reinterpreted as sRGB. The tagged and untagged versions of the
same image produced **byte-identical** thumbnails (2159 bytes), 10.0% RMSE from a colour-managed
conversion. This affected the whole Capture One workflow, which exports ProPhoto.
- **Fix:** New `-SrgbProfile` parameter (auto-detects the Windows sRGB ICC, warns once and keeps
  the old behaviour if none is found) and `-profile <icc>` applied before `-strip` in all five
  thumbnail command sites. Untagged sources are unaffected -- ImageMagick treats `-profile` as
  "assign" there. Result now matches the colour-managed reference exactly (RMSE 0).
- **Files:** `generate_thumbnails.ps1`, `compress_tiff_zip.ps1`

### 🟡 MEDIUM - The Wizard Asked Two Questions It Then Threw Away
**Issue:** `step_basic_params` asks `-ExcludeFolders` and `-CapWorkers` for **every** workflow, but
`build_copy_exif_command` emitted neither and the `copy_exif` backends declared neither. In
workflow 4 ("Copy + Compress") the exclusion applied to the Compress step and silently not to the
Copy EXIF step of the same run.
- **Fix:** `-ExcludeFolders` implemented in both `copy_exif` backends with the same
  segment-match semantics as `compress_tiff_zip.ps1` (`_EXPORT` never matches
  `My_EXPORT_photos`; a path instead of a name is refused) and emitted by the builder.
  `-CapWorkers`, which has no equivalent there, is no longer asked for those workflows.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`, `convert_tiff.py`

### 🟡 MEDIUM - A Partial Copy Into `-OutputDir` Was Left Behind on PS7
**Issue:** `$copiedTiffPath` was assigned only *after* `Copy-Item` returned, so a copy that threw
mid-write returned `CopiedTiffPath = $null`, the cleanup found nothing, and the truncated file
stayed. A later run without `-Overwrite` then skipped it as "exists in OutputDir". PS5 already
guarded this inline and carried the comment explaining why; the fix was never ported.
- **Fix:** The destination is recorded before the copy and the `catch` reports it as an
  intermediate. Verified by simulating a disk-full copy: HEAD leaves a 1024-byte file, the fixed
  version leaves nothing.
- **Files:** `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - The Padded-File Converter Judged Page 0 and Rewrote Every Page
**Issue:** `_is_real_16bit` diagnoses `[0]` only, but `_process_single_padded` ran
`magick <file> -depth 8` on the whole file. On a scanner RGB+IR scan whose RGB is padded, the IR
channel -- which may hold real 16-bit data and was never diagnosed -- was down-converted with it.
This was also the only rewrite path in the project that did not restore `SubfileType` markers.
- **Fix:** New `_tiff_extra_pages_are_thumbnails` (a Python mirror of
  `Test-TiffHasOnlySubfilePages`, fail-closed) refuses files with non-thumbnail extra pages; a
  Capture One main+thumbnail pair still converts. New `_restore_subfile_types` re-applies the
  markers after `-depth 8`.
- **Files:** `convert_tiff.py`

### 🔵 LOW - An Explicit `SubfileType = 0` Was Deleted Instead of Preserved
**Issue:** `%[tiff:subfiletype]` prints an empty string both when the tag is **absent** and when
it is **0** ("full-resolution image"), and the restore treated both as absent -- so every scanner
TIFF (all of which carry an explicit 0 on IFD0) lost the tag.
- **Fix:** The markers are now read with `exiftool -a -G1 -s -s -n -SubfileType`, which prints one
  line per IFD that really has the tag, telling the two cases apart. Single-page sources return
  early (magick does not stamp them), and pages the source did not mark are now cleared rather
  than left with magick's `PAGE`.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🔵 LOW - No `Done:` Line When Every File Was Filtered
**Issue:** Modes 0/9 filter in a pre-check loop; when it filtered everything the run exited before
the summary. Re-running mode 9 on an already-compressed folder -- the expected outcome -- ended on
a bare `WARN` with no tally, and any log parser keyed on `Done:` saw nothing.
- **Fix:** The summary is extracted into `Write-RunSummary` and called from the normal end and
  both early exits; the message is `INFO` when nothing actually failed.
- **Files:** `compress_tiff_zip.ps1`

### 🔵 LOW - Pre-Check Results Bypassed the Counter
**Issue:** The `SKIP`/`MULTI`/`ERROR` lines emitted by the modes 0/9 pre-check called `Write-Log`
directly and incremented the counters by hand, so they printed without the `[n/total]` prefix
every other result line carries.
- **Fix:** All eight sites routed through `Process-Results`, which does both.
- **Files:** `compress_tiff_zip.ps1`

### 🔵 LOW - A Folder Named Exactly `TIFF` Became `_ZIP`
**Issue:** Mode 4's suffix rule matched an empty stem, so `other/TIFF/` produced `other/_ZIP/`
instead of `other/ZIP/`. The Python mirror used by the manifest collision scanner had the same
rule, so both agreed on the wrong answer.
- **Fix:** A folder named exactly `TIFF` maps to the plain subfolder name in both.
- **Files:** `compress_tiff_zip.ps1`, `convert_tiff.py`

### 🔵 LOW - Plain-Text `step_mode` Ignored the Remembered Mode
**Issue:** The Rich path offers `last_mode` as the default; the plain-text path hardcoded `0`.
- **Fix:** Both use the same default.
- **Files:** `convert_tiff.py`

## v2.2 - Audit Round 7

A full read of all five files. Ten findings; the five that mattered were reproduced on disk
before being touched, and every fix is pinned by a test that fails when reverted. Four of the
five are the same story as round 6: **a fix that landed in one file and was never generalised**.

### 🔴 HIGH - `copy_exif` Reported Success for a Folder That Does Not Exist
**Issue:** The round 6 exit-code fix ("a bad path in a `;` list must exit 1") was applied to
`compress_tiff_zip.ps1` and `generate_thumbnails.ps1` and never to the two `copy_exif` scripts,
which had **no input validation at all**. `Get-ChildItem` on a missing path raises a
*non-terminating* error, so it never became an `ERROR` line and never reached `$errTotal`:

```
copy_exif_to_TIFF_ps5.ps1 -InputDir "<does not exist>"   ->  0 errors, EXIT 0
copy_exif_to_TIFF_ps7.ps1 -InputDir "<valid>;<missing>"  ->  0 errors, EXIT 0
```

`convert_tiff.py` gates Step 2 of workflow 4 on that exit code, so a stale or mistyped AutoFind
folder made Copy EXIF "succeed" without touching a file and Compress ran anyway.
- **Fix:** Both scripts now resolve, validate and report each root exactly like the other two
  backends: missing roots are logged as `ERROR`, counted in `$errTotal`, and a run with no valid
  root exits 1. Verified on both hosts: bad path -> 1, `valid;bad` -> 1, valid empty folder -> 0.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - `-Remove` Could Not Find the Thumbnails `-Remove`'s Own Flags Had Created
**Issue:** Generation resolves a relative `-OutputDir` **per file directory**
(`Join-Path $f.DirectoryName $OutputDir`); removal resolved it **per input root**. With
`-Recursive` the thumbnails land in `<any subfolder>\<OutputDir>`, so the identical command with
`-Remove` looked in `<root>\<OutputDir>`, a folder that was never created, reported
"No thumbnails found" and exited 0 with every thumbnail still on disk.
- **Fix:** A relative `-OutputDir` now expands to every matching subfolder under each input root
  when `-Recursive` is set. Search roots can nest, so the collected list is de-duplicated --
  deleting one file twice would have counted a phantom error.
- **Files:** `generate_thumbnails.ps1`

### 🟡 MEDIUM - The Collision Rename Escaped Both the Self-Exclusion and `-Remove`
**Issue:** The `_v2` numbering added in round 4 produces `photo_thumb_v2.tif`, but both filters
matched only `_thumb(-\d+)?$`. So a renamed **.tif** thumbnail was neither excluded from the
input scan nor removable: the next run treated it as a source and produced
`photo_thumb_v2_thumb.tif` -- the `_thumb_thumb` bug round 4 fixed, coming back through a feature
added in the same round.
- **Fix:** One `$script:ThumbNamePattern` (`_thumb(_v\d+)?(-\d+)?$`) shared by the input scan and
  the `-Remove` filter, covering all four shapes this script can emit (`_thumb`, `_thumb-0`,
  `_thumb_v2`, `_thumb_v2-0`).
- **Files:** `generate_thumbnails.ps1`

### 🟡 MEDIUM - One Unmovable File Aborted the Whole OLD_TIFFs Restore
**Issue:** `run_undo_old_tiffs` called `_safe_move` bare. A locked, read-only or otherwise
unmovable destination raised straight out of the workflow: files queued after it were never
attempted, no summary was printed, and since `main()` only catches `KeyboardInterrupt` the
traceback killed the wizard. `run_purge_old_tiffs` already worked per-file.
- **Fix:** Each move is guarded, failures are reported and counted, the run continues, and the
  workflow returns `False` when anything failed. `rmdir` on the empty OLD_TIFFs folders is
  guarded the same way.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Legacy Mode Recompressed the Pristine Originals in `OLD_TIFFs/`
**Issue:** Every mode >= 0 excludes `OLD_TIFFs` (the `Get-Files-Mode8` filter, the guard in the
modes 0/9 task loop). Legacy mode scanned `$PWD` recursively with **no exclusion at all**, so
running it in a folder already processed by mode 0/9 rewrote the backups in place -- the one
copy that exists specifically to stay untouched (`None` -> `Zip`, verified).
- **Fix:** The legacy file scan carries the same `OLD_TIFFs` exclusion as the other modes.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Probe and Hygiene Fixes
- The modes 0/9 pre-check ran the only bare `magick identify` left in the script, so a corrupted
  file could hang the whole run there while the three workers used the timeout wrapper for the
  same probe. It now uses `Invoke-MagickWithTimeout` and the workers' output handling.
  (`compress_tiff_zip.ps1`)
- `exiftool -Compression` prints one line per IFD, and `-match` on an array is truthy when **any**
  element matches: an uncompressed main image with a compressed thumbnail page was skipped as
  "already compressed", and the log printed `SKIP (None Deflate/Adobe)`. All four probe sites now
  decide on IFD0, and the task carries the collapsed value. (`compress_tiff_zip.ps1`)
- Workflow 8 accepted a `;` in the input and output paths that `step_folder` rejects for every
  other workflow, even though the backend splits `-InputDir` on it. (`convert_tiff.py`)
- The staging move fell back to `<writeDir>\<tif.Name>` when this run had staged nothing for a
  TIFF. Every name this run stages carries the run-scoped prefix, so that file belongs to another
  session -- it would have been moved on top of the user's TIFF. Fallback removed.
  (`copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`)
- Dead `if ($tiffCopied) { Remove-Item ... }` inside a branch guarded by `-not $tiffCopied`.
  (`copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`)

**Checked and cleared** (suspected, then disproved): the legacy parallel worker's `$stagingName`
is assigned early, so staged files are not orphaned; ImageMagick handles the `[0]` frame selector
on filenames that contain brackets; and the `errorSrcPaths` / `IntegrityFailed` interaction in
mode 8 cannot affect rollback, which only applies to modes 0/9.

**Verification:** four `.ps1` parse clean under 5.1 and 7 and stay pure ASCII without BOM;
`pytest` 128/128 (17 new) and `Invoke-Pester` 82/82 (6 new). Each of the five reproduced bugs was
demonstrated before the fix, re-run after it, and mutation-checked: the fix was reverted in the
working tree, the new test was confirmed to fail, and the file restored and md5-compared.

## v2.2 - Audit Round 6

Round 6 was a **class-directed** audit rather than a free read: the five recurring failure
classes from rounds 1-5 (destination collision, data loss, PS5/PS7 divergence, path
resolution, exit code) were swept across all ten modes and all five scripts. Every finding
below is an instance of a class that had already been fixed *somewhere else* — the fixes had
never been generalised, and no regression test pinned them.

### 🔴 CRITICAL - Legacy In-Place Compression Silently Stripped All EXIF
**Issue:** With no `-StagingDir` and no output folder, `$writeDst` equals `$srcPath`. `magick`
overwrote the original, and the EXIF restore that follows then ran
`-tagsfromfile <source> -all:all` against the **already-compressed file** — so it copied
nothing. Every tag (Make, Model, Artist, XMP, IPTC) was lost, reported as `OK` with `0 warnings`.
Reproduced on both PS5 and PS7, with and without `-GenerateThumbnail`; the same applied to
Mode 2 without `-OutputDir`, where files at the input root also resolve to an in-place write.
- **Fix:** New `Backup-TiffMetadata` parks the source metadata in a temp MIE container before
  compression whenever the write target is the source, and the restore reads from that
  container. Cleaned up on every exit path, including the `magick` error returns.
- **Files:** `compress_tiff_zip.ps1` (all three workers: `Process-TiffJob`, legacy `-Parallel`, mode `-Parallel`)

### 🟠 HIGH - `return` at Script Scope Reported Exit 0 With Errors Recorded
**Issue:** Two early exits used `return`, which at script scope always yields exit code **0**,
discarding the `$errTotal -gt 0 -> exit 1` contract. Reachable two ways: a bad path in a `;`
list when the valid folders hold no TIFFs, and — worse — modes 0/9 failing *every* file in the
pre-check loop, which empties `$tasks` and lands on the second `return` with N errors logged.
`convert_tiff.py` gates Step 2 on this exit code, so a fully failed Step 1 read as success.
Direct regression of the v2.2 fix "Scripts Exited 0 Despite Per-File Errors".
- **Fix:** Both sites now end with `if ($script:errTotal -gt 0) { exit 1 } else { exit 0 }`.
  The same treatment was applied to the two `exit 0` sites in `generate_thumbnails.ps1`, which
  additionally gained `;`-list splitting and missing-directory validation to match the other
  backends. Verified end to end: bad path -> exit 1, valid empty folder -> exit 0.
- **Files:** `compress_tiff_zip.ps1`, `generate_thumbnails.ps1`

### 🟠 HIGH - Purge and Padded-Compress Gates Failed Open
**Issue:** Two gates that authorise destroying data skipped their own check when they could not
read it, instead of refusing:
- `_compare_tiff_metadata` only compared page counts when *both* were readable. An unreadable
  count left page-0 RMSE as the sole evidence, and `run_purge_old_tiffs` **permanently deletes**
  on that verdict — despite the comment stating a lost page must block the purge.
- `_process_single_padded` only compared dimensions when both `identify` calls returned 0 with
  parseable output; any other outcome fell through to `status = "ok"` and the original was
  replaced by a **lossy 16 -> 8-bit** conversion. It also never checked page count at all.
- **Fix:** Both fail closed. Unreadable dimensions yield `dimension_unreadable`, unreadable or
  differing page counts yield `page_count_mismatch`, and a page-count parity check was added to
  the padded path. Matches the fail-closed contract of `Test-ZipIntegrity`/`Get-TiffPageCount`.
- **Files:** `convert_tiff.py`

### 🟠 HIGH - Legacy PS7 Lost EXIF Where PS5 Kept It (`[no thumb]` Fallback)
**Issue:** In legacy mode with `-GenerateThumbnail`, a failed thumbnail made the PS7 `-Parallel`
block `return` immediately, skipping the EXIF restore that the PS5 path (`Process-TiffJob`)
reaches via `$noThumbNote`. Same input, same file: PS7 produced a TIFF with no metadata, PS5
kept it. The mode `>= 0` worker had already been fixed this way; legacy never got the backport.
- **Fix:** The legacy `-Parallel` block now accumulates `$noThumbNote`/`$exifWarn` and falls
  through to the shared EXIF restore, matching the sequential path.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Staging Cleanup Destroyed Other Runs' In-Flight Files
**Issue:** `compress_tiff_zip.ps1` scopes staging cleanup to `$script:runStagingId`; the other
three did not.
- Both `copy_exif` scripts' interrupt trap deleted anything matching `^[0-9a-f]{32}_`, and their
  staging names were bare GUIDs. Ctrl-C in one session wiped a concurrent session's staged output.
- `_compress_padded_files` deleted *every* file in a shared `compress_staging/`. A run caught
  between its `OLD_PADDED` backup and its final move lost the file from the source folder.
- **Fix:** Both `copy_exif` scripts gained a run-scoped `$script:runStagingId` prefix (passed
  into the PS7 runspaces via `$using:`); the Python staging directory is now per-run
  (`compress_staging_<uuid>`) and removed wholesale.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`, `convert_tiff.py`

### 🟡 MEDIUM - `_safe_move` Destroyed the Destination Before It Could Fail
**Issue:** `dst.unlink()` ran before `shutil.move`. A move that then failed (disk full,
permission, cross-device) left **both** files gone. Worst in `run_undo_old_tiffs` with
overwrite enabled. Separately, `shutil.rmtree(dst)` would recursively erase an entire directory
that merely shared a filename.
- **Fix:** An existing destination is parked under a sibling `.bak-<uuid>` name via `os.replace`
  and only unlinked after the move succeeds; on failure it is restored. A directory destination
  now raises `IsADirectoryError` instead of being deleted.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Rollback Blind to Staging-Move and Mode 8 Delete Failures
**Issue:** `$groupErrs` was measured *before* the staging-move block that increments
`$script:errTotal`, so a modes 0/9 file whose staged output failed to move never triggered the
rollback: the original stayed in `OLD_TIFFs/` with no output and no `ROLLBACK` line. Move
failures were also never added to `$errorSrcPaths`. Mode 8's delete block logged `ERROR` for
"final destination missing" and "failed to delete source" without counting them, so those runs
still exited 0.
- **Fix:** `$groupErrs` is computed immediately before the rollback in both branches, move
  failures register their `$t.Src` in `$errorSrcPaths`, and the mode 8 delete errors increment
  `$script:errTotal`.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Dry-Run -> Real Path Dropped the Step 1 Gate
**Issue:** The first pass refuses to run Step 2 when Copy EXIF fails, but the "run for real now?"
follow-up called both steps unconditionally — a failed Copy EXIF still proceeded to Compress.
Present in both the Rich and plain-input branches.
- **Fix:** Both branches apply the same gate as the first pass.
- **Files:** `convert_tiff.py`

### 🟢 LOW - Reporting and Verification Hygiene
- Purge verified non-TIFF sidecars by **size only**; a same-size sidecar with different content
  passed and was deleted. Now compared by streamed SHA-256 (`_file_digest`). (`convert_tiff.py`)
- `run_undo_old_tiffs` counted every file in the header but only moved `.tif`/`.tiff`, promising
  more than the run delivered. Counts now match what is moved. (`convert_tiff.py`)
- `Process-Results` carried a dead `^OK\+SKIP-ZIP` branch; that result string belongs to
  `copy_exif` and is never emitted here. (`compress_tiff_zip.ps1`)
- The non-SafeMode legacy summary omitted `warnTotal`. (`compress_tiff_zip.ps1`)
- The PS7 `MULTI` return omitted `SrcPath`/`CopiedTiffPath` that every sibling return carries.
  Harmless today (`$copiedTiffPath` is still `$null` there and the consumer is guarded by
  `StagingName`), but the uneven shape is exactly how the rollback bugs above started.
  (`copy_exif_to_TIFF_ps7.ps1`)

### Regression coverage

Every finding above is an instance of a class that had already been fixed elsewhere and was never
pinned by a test, so round 6 closes with `tests/test_regression_classes.py` — one group per class,
each written to fail when the fix is reverted:

| Class | Coverage |
|---|---|
| Exit code | `compress_tiff_zip.ps1` and `generate_thumbnails.ps1` driven end to end on both shells: bad path in a `;` list → 1, valid empty folder → 0, every file failing the mode 0 pre-check → 1. Plus a static AST guard against `return` at script scope in all four backends. |
| Data loss | In-place compression of a real TIFF across all three workers (`Process-TiffJob`, legacy `-Parallel`, mode `-Parallel`) × both shells, asserting the EXIF survives and the file really was compressed. |
| PS5/PS7 divergence | The `[no thumb]` fallback forced via an unencodable `-ThumbFormat`, sequential and parallel, both shells. Plus an AST check that every `-Parallel` block re-injects — transitively — each script-level helper it calls. |
| Fail-closed gates | `_compare_tiff_metadata` and `_process_single_padded` with `identify` returning non-zero, empty and unparseable output on either side, asserting no deletion or replacement is authorised, and that the happy path still is. |
| Staging / collision | Run-scoped staging is not shared between runs and does not delete a concurrent run's files; `_safe_move` restores the destination when the move fails and refuses a directory destination. |

The PowerShell behaviour is exercised from pytest through the real shells rather than from Pester,
because it needs real TIFFs and both hosts; the Pester suites stay what they are, static pattern
checks over the sources. Tests requiring a shell or ImageMagick/exiftool skip when those are
absent. The static AST checks live in `tests/helpers/Find-PsInvariantViolations.ps1`.

### Pester suites unblocked and refreshed

Pester 6.0.1 was installed (`Install-Module Pester -Force -SkipPublisherCheck -Scope CurrentUser`),
so the five `.ps1` suites ran for the first time since v2.1 — and 17 tests failed. All 17 were
**stale assertions**, not regressions: they pinned code shapes that rounds 4-6 deliberately
replaced (`[int]` cast → `[int]::TryParse`; `magick "$p" null:` → `Invoke-MagickWithTimeout`;
`Start-Job`'s `$jobOutput` → the runspace helper's `TimedOut`/`ExitCode`; `$stagingUsed` →
`$verifyTarget`; collision numbering restricted to modes 4-7 → every mode; `_thumb$` →
`_thumb(-\d+)?$`; `$destPath`/`$tif.Name` → the `$destNameMap` fallback). Each was rewritten to
pin the *current* invariant rather than the old syntax.

One was the opposite of stale: `No-Thumb StagingName` asserted that every `[no thumb]` path
returns early with a `StagingName` — the exact shape the CRITICAL/HIGH fixes above removed. It is
now inverted: no worker may return there, and all three must accumulate `$noThumbNote` and fall
through to the EXIF restore.

**Verification:** all four `.ps1` files parse clean under both PowerShell 5.1 and 7 and remain
pure ASCII without BOM (the round 5 constraint); `pytest` 111/111 (52 existing + 59 new) and
`Invoke-Pester` 76/76; modes 0-9 swept on both shells with real TIFFs, exit 0 throughout, EXIF
preserved in-place on every worker, and no leaked temp files. Each new regression test was
mutation-checked by reverting the corresponding round 6 fix and confirming the test fails.

## v2.2 - Audit Round 5

### 🔴 CRITICAL - `copy_exif_to_TIFF_ps5.ps1` Did Not Run on PowerShell 5.1 At All
**Issue:** The script is saved as UTF-8 **without BOM** but contains non-ASCII characters (`─`, `═`, `—`, `→`). Windows PowerShell 5.1 decodes BOM-less files as ANSI (cp1252), so `─` and `—` become `â”`/`â€”` — and `”` (U+201D) is a **string delimiter** for the PowerShell parser. Every affected string terminated early:
```
Token 'skipped' inesperado na expressão ou instrução.
+ "MULTI ($pageCount IFDs â€” skipped) | $($p.T ...
```
The PS5-only script — whose entire reason to exist is PowerShell 5.1 — failed to parse before executing a single line. It was invisible in review because PS7 (used by the tokenizer checks in `Notes`) reads BOM-less files as UTF-8.
- **Fix:** All four `.ps1` files are now pure ASCII (`─`→`-`, `═`→`=`, `—`→`--`, `→`→`->`). Verified by running the script end-to-end under `powershell.exe` 5.1.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`, `compress_tiff_zip.ps1`

### 🔴 CRITICAL - Modes 0/9: Multi-Page TIFFs Left Stranded in `OLD_TIFFs/`
**Issue:** The pre-check moved the original to `OLD_TIFFs/` and only then queued the task; SafeMode's multi-page test ran later, inside the worker. A multi-page TIFF was therefore rejected *after* being moved, and since `MULTI` is not an `ERROR`, the rollback never restored it. The log said "skipped" while the file had disappeared from its folder, leaving nothing in the parent — the opposite of the documented "multi-page TIFFs are not touched".
- **Fix:** The page-count/subfiletype check now runs in the task-building loop, before `Move-Item`. Rejected files are reported as `MULTI (n pages - skipped, original untouched)` and never moved.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - `photo.tif` + `photo.tiff` Overwrote Each Other (Modes 0/1/3/8/9)
**Issue:** `Resolve-Output` always returns `<stem>.tif`, but destination de-duplication existed only for mode 2 and modes 4-7. With both extensions present, two parallel workers wrote the same output file simultaneously, `$stagingMap` (keyed by destination) kept only the last entry — orphaning one staged file — and in mode 8 the `.tiff` source was deleted after the move. One of the two images was lost.
- **Fix:** The claimed-destination map now covers every mode except 2 (which keeps its own `-DuplicateAction` policy). The later claimant becomes `_v2`, `_v3`, ...
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Mode 8 Skipped Its Own Integrity Gate on Three Paths
**Issue:** The docs promise the staged ZIP is *always* verified with `magick ... null:` before replacing the original. But the `[no thumb]` fallbacks (thumbnail generation or merge failure) and the `WARN (exiftool failed, ZIP ok)` path returned early, before the mode 8 block — while still setting `StagingName`, so the move loop happily overwrote the original with a file that was never decoded.
- **Fix:** Those paths no longer return early; they set `$noThumbNote` / `$exifWarn` and fall through to a single tail that always runs the integrity gate and builds the result string.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Wizard Had No Output Folder for Mode 2
**Issue:** `build_compress_command()` never emitted `-OutputDir`. Mode 2 ("merge all TIFFs into a single output folder") therefore always ran with an empty `-OutputDir`, which the backend resolves to the *input root*: every TIFF from every subfolder was dumped next to the sources, and root-level TIFFs were recompressed in place (`magick photo.tif ... photo.tif`) with no backup.
- **Fix:** The wizard asks for the output folder when mode 2 is selected (default `<input>\ZIP_flat`), warns and requires confirmation if it equals the input folder, and also exposes `-DuplicateAction`. `build_compress_command()` now passes `-OutputDir` and `-DuplicateAction`.
- **Files:** `convert_tiff.py`

### 🟠 HIGH - `copy_exif` `-OutputDir` Merged Every Session Into One Folder
**Issue:** With AutoFind (or a `;` list) all sessions share a single `-OutputDir`, so a second session holding `DSC_0001.tif` hit `SKIP (exists in OutputDir)` and silently produced nothing (or overwrote the first with `-Overwrite`). None of the numbering added to `compress_tiff_zip.ps1` in rounds 3-4 existed here.
- **Fix:** Destinations are claimed per run across folders; later claimants get `_v2`, `_v3`, ... with a `RENAME` log line. The staging→final move uses the same mapping.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟠 HIGH - Modes 6/7 Wrote Outside the Source `_EXPORT` Tree
**Issue:** `Resolve-Output` built `<inputRoot>\_EXPORT\<ZIP>\...`, discarding the path between the root and the actual `_EXPORT`. `root\2024\JobA\_EXPORT\shot.tif` and `root\2024\JobB\_EXPORT\shot.tif` both landed in `root\_EXPORT\ZIP\` (one renamed `_v2`), inside an `_EXPORT` folder created at the root that never existed. The documented mapping is `_EXPORT/photo.tif → _EXPORT/ZIP/photo.tif`.
- **Fix:** New `Get-PathPrefix` helper rebuilds the real `_EXPORT` location from the path segments; each tree now gets its own `ZIP/`. Mode 7 additionally requires the TIFF subfolder to sit *below* the marker.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - `Start-Job` Per File (Performance)
**Issue:** SafeMode's page count and mode 8's integrity check used `Start-Job`, which spawns a full PowerShell **process** per file (~700 ms measured), inside `ForEach-Object -Parallel`. On the sequential PS5 path that cost was paid back-to-back for every file.
- **Fix:** New `Invoke-MagickWithTimeout` runs `magick` in an in-process runspace with the same timeout semantics (`BeginStop` async, since `Stop()` blocks until the native child exits). `Get-TiffPageCount` and `Test-ZipIntegrity` are built on it and replace all six `Start-Job` call sites; `_Verify-ZipIntegrity` was removed. Arguments are passed as a real array, so no manual quoting. Measured: **5.66 s → 3.60 s (-36%)** on 24 files / 8 workers, identical output.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - Modes 0/9 Probed Every File Twice
**Issue:** The exiftool compression probe and (after the fix above) the page count ran once in the task loop and again inside the worker.
- **Fix:** Tasks carry `Comp` and `SafeChecked`; `Process-TiffJob` and the parallel block accept them and skip the redundant probes.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - `_compare_tiff_metadata` Mis-Parsed Scientific-Notation RMSE
**Issue:** The regex fixed in `_is_real_16bit` was never applied here. For `1.23457e+06 (0.0188238)` it matched `06` as the RMSE, so the purge verification (workflow 6) reported a wrong value.
- **Fix:** Same pattern as `_is_real_16bit`, accepting an exponent in the integer part.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - `copy_exif`: JPEG Search in the Parent Folder Was Dead Code
**Issue:** `Find-JpegPair` searched `$parent`, `$parent\JPEG` and `$parent\JPG`, but the JPEG index is built only from `$RootPath` — those three directories could never produce a hit. Half the documented search path silently did nothing (the same class of bug as "JPEG Search in Subfolders Never Worked" in v2.1).
- **Fix:** When the index misses, the filesystem is probed directly for `<base>.jpg` / `<base>.jpeg` in each search directory.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - `generate_thumbnails.ps1`: Collisions, Idempotence and `-Remove`
- **Collisions:** with `-OutputDir` + `-Recursive`, `a\photo.tif` and `b\photo.tif` both mapped to `photo_thumb.jpg`; the second reported `SKIP (exists)` and was never generated. Later claimants now get `_thumb_v2`, `_thumb_v3`, ...
- **Idempotence:** with `-Page all` the "already exists" test checked the unsuffixed path while ImageMagick writes `name_thumb-0.jpg`, `name_thumb-1.jpg`, so every run regenerated everything. New `Test-ThumbExists` also matches suffixed frames.
- **`-Remove`:** now enumerates the thumbnails themselves instead of deriving them from source TIFFs, so orphans (whose TIFF was moved or deleted) are cleaned up, and the counters no longer mix "source files" with "thumbnails removed".
- **`-Workers`:** gained `[ValidateRange(1, 64)]`.
- **Files:** `generate_thumbnails.ps1`

### 🟡 MEDIUM - Wizard Sent `-Workers` Values the Backends Reject
**Issue:** The backends declare `[ValidateRange(1, 64)]`; the wizard accepted any integer, so `-Workers 100` aborted at parameter binding with a raw PowerShell error and the backend never started.
- **Fix:** New `clamp_workers()` used by every command builder and prompt (workflow 7 included), with a message when the value is clamped.
- **Files:** `convert_tiff.py`

### 🟢 LOW - Stability & Hygiene Fixes
- `Test-TiffHasOnlySubfilePages` now fails closed when `identify` returns fewer lines than pages, and honours `-MagickTimeout` (it previously called `magick` with no timeout at all). **Files:** all three PS scripts
- Mode 5 no longer climbs above the input root: a TIFF sitting directly in the root used to produce `<drive>:\ZIP\`, outside the selected tree. **Files:** `compress_tiff_zip.ps1`
- A non-existent `-InputDir` is now an error with exit code 1 instead of falling through to "No TIFF files found" and exit 0 (a typo was indistinguishable from an empty folder). **Files:** `compress_tiff_zip.ps1`
- Files that `Resolve-Output` cannot map are reported as `SKIP` instead of being dropped silently, so the `N/N processed` total closes. **Files:** `compress_tiff_zip.ps1`
- Mode 8's temporary staging directory is removed whenever it is empty (previously kept on any error) and any leftovers are reported with their path instead of being discarded silently. **Files:** `compress_tiff_zip.ps1`
- Workflow 7 (Diagnose) now persists `last_workers` like every other workflow; workflow 8 gained `-OutputDir`, `-Page` and `-Remove`, and validates size/quality/format before starting the backend (invalid `-Quality` used to abort it at binding). **Files:** `convert_tiff.py`
- Dead code removed: unused `$bagL` / `$multiPageBagCapture` in the PS7 parallel block, unused `$markerLower` in `Get-Files-Mode6`. **Files:** `copy_exif_to_TIFF_ps7.ps1`, `compress_tiff_zip.ps1`

---

## v2.2 - Audit Round 4

### 🔴 CRITICAL - copy_exif `-OutputDir` + `-CompressZip` Deleted Its Own Output
**Issue:** With `-OutputDir` (different from the source dir) and `-CompressZip` (without `-Overwrite`), the script copied the TIFF to the output dir, applied EXIF, then tested `Test-Path $finalDst` — but `$finalDst` and `$destTiff` are the same path the script itself just created. It entered the "exists" branch, deleted its own output, and returned `OK+SKIP-ZIP (exists)` producing no file at all.
- **Fix:** The exists-check now skips files copied by the current run (`-and -not $tiffCopied`).
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟠 HIGH - Mode 8: Integrity Check Did Not Protect the Original
**Issue:** For `.tif` sources `finalDst == srcPath`, and the staging→final move loop overwrote the original unconditionally. The verification only ran with `-DeleteSource`, and even when it failed (`CanDeleteSource = $false`) the move still replaced the original — the delete loop's `src == final` guard made it dead code for `.tif` files.
- **Fix:** Mode 8 now always verifies the staged ZIP with `magick file null:` before the move. On failure the worker flags `IntegrityFailed`, the result is reported as `ERROR (ZIP integrity check failed - source preserved)`, the staged file is discarded, and the move loop skips it (exit code 1).
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Modes 4/5: Untreated Destination Collisions
**Issue:** Dedup existed only for mode 2 and modes 6/7. Mode 5 flattens one level (`in\A\x.tif` and `in\B\x.tif` → same output) and mode 4 merges `X`/`X_TIFF` into `X_ZIP`. With staging, one output silently vanished; without staging, two magick processes raced on the same file.
- **Fix:** The collision detection (number later claimants `_v2`, `_v3`, ...) now covers all flattening modes 4–7.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Page Count via `identify -format "%n"` Concatenated Digits
**Issue:** `%n` prints once per frame with no separator: a 3-page TIFF returned `"333"` (log lied), and 10+ pages produced 20+ digit strings that overflowed int32 parsing → spurious `ERROR (page count parse)` instead of a clean MULTI skip.
- **Fix:** Use `"%n\n"` and parse the first line (existing array handling).
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - Rollback Broken for `ERROR (magick)` (PS7 Parallel Path)
**Issue:** The plain-compression `ERROR (magick)` return was the only one without `SrcPath`, so `errorSrcPaths` never contained it and the OLD_TIFFs rollback silently did not run.
- **Fix:** Added `SrcPath` to that return.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Mode 8 Abort Exited 0
**Issue:** Declining the default staging dir logged `Mode 8 aborted` as ERROR but used `return`, so the wizard/CI saw success.
- **Fix:** `exit 1`.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - PS 5.1: Wizard Generated Invalid Commands
**Issue:** `build_compress_command`/`build_copy_exif_command` pass `-SafeMode:$false`/`-SkipLzwAsCompressed:$true`. `powershell.exe -File` (5.1) cannot bind `:$bool` values from the command line (verified empirically) — the backend failed to start when those defaults were changed.
- **Fix:** For PS5 the wizard wraps the invocation in `-Command "& 'script' ..."` so `$true`/`$false` literals are evaluated by the PowerShell parser; parameter names stay unquoted, values are single-quoted with `''` escaping. PS7 path unchanged.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Integrity Verification Failed Open on Job Failure
**Issue:** In `_Verify-ZipIntegrity` and the inline parallel check, a failed job returning no output made `[int]$null = 0` → treated as "intact", the exact path that authorizes source destruction in mode 8.
- **Fix:** Empty job output now fails closed (`return $false`).
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Exiftool Argfiles Broke Non-ASCII Paths
**Issue:** Argfiles are written UTF-8 but exiftool interpreted file names in the system ANSI codepage unless told otherwise → paths like `Fotos_João` failed with mass `ERROR (exiftool check)`.
- **Fix:** All 13 argfiles now start with `-charset filename=utf8`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Stability & Hygiene Fixes
- Mode 2: `-Overwrite` no longer renamed to `_v2` under the default `Numbered` action; intra-run duplicates with `DuplicateAction=Overwrite` now drop the earlier task (last claimant wins) instead of racing/orphaning staging files. **Files:** `compress_tiff_zip.ps1`
- Legacy PS7 honors `-SkipCompressedWithThumb`; legacy PS5 staging names use the run-scoped prefix so the interrupt trap cleans them. **Files:** `compress_tiff_zip.ps1`
- Wizard: `Workers = 0` clamped to 1 (was a `ValueError` traceback); `_compress_padded_files` catches worker exceptions per file instead of aborting the batch; `run_subprocess` does a final queue drain (last output lines could be lost); `run_generate_thumbnails` strips pasted quotes, validates `is_dir`, and passes `-Workers`; PS5 output decoding falls back to the console OEM codepage (cp850/cp866, not just ANSI). **Files:** `convert_tiff.py`
- Purge: non-TIFF sidecars in OLD_TIFFs must have an identical-size copy in the parent or the purge is blocked; `_compare_tiff_metadata` now also compares page counts (RMSE only covered page `[0]`, so lost extra pages went unnoticed). **Files:** `convert_tiff.py`
- Last `magick convert` (deprecated IM7) removed from `_process_single_padded`; AutoFind `rglob("*/")` guards `is_dir()` for Python < 3.11. **Files:** `convert_tiff.py`
- `generate_thumbnails.ps1` self-exclusion now also covers multi-frame thumbs (`_thumb-0`, `_thumb-1`, ...).

---

## v2.2 - Audit Round 3

### 🔴 CRITICAL - `[no thumb]` Fallback Orphaned Output in Staging
**Issue:** When thumbnail generation failed, the compressed main image was copied to the write destination but the result carried `StagingName = $null`, so the staging→final move loop skipped it. With `-StagingDir` the final output was missing while the result said "OK" and the original was already in `OLD_TIFFs/` (modes 0/9), with no rollback.
- **Fix:** The `[no thumb]` returns now set `StagingName` to the written file name, mirroring the success path, in `Process-TiffJob` and the PS7 parallel block.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - `-SkipCompressedWithThumb` Was a No-Op
**Issue:** A compressed TIFF without a thumbnail was always skipped; the flag only changed the log wording, and the check existed only in the PS7 new-mode parallel path.
- **Fix:** All three paths (`Process-TiffJob`, mode 0/9 pre-check, PS7 parallel) now implement consistent semantics: flag off → skip all compressed; flag on → skip only compressed+thumbnail, reprocess compressed-without-thumbnail to add one.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - `-Page all` + jpg/png Reported False Errors
**Issue:** ImageMagick writes `name-0.jpg`, `name-1.jpg`, ... for multi-page input with single-frame formats, but `generate_thumbnails.ps1` tested the exact unsuffixed path and reported `ERROR (output not created)` despite success.
- **Fix:** When the exact path is missing, the script now looks for suffixed frames (`base-*.ext`) and reports OK with the frame count.
- **Files:** `generate_thumbnails.ps1`

### 🟠 HIGH - Modes 6/7 Destination Collisions Across `_EXPORT` Trees
**Issue:** `Resolve-Output` flattened outputs to `<inputRoot>\_EXPORT\ZIP\<rel-after-_EXPORT>\name.tif`, discarding the path between the root and `_EXPORT`. Same-named files under different `_EXPORT` trees collided and were skipped or silently overwritten.
- **Fix:** Claimed destinations are tracked per run; a different source claiming the same destination gets `_v2`, `_v3`, ... with a note in the result.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - `DuplicateAction: Numbered` Ignored On-Disk Duplicates
**Issue:** Mode 2 only numbered intra-run collisions; a name existing only on disk fell through to `SKIP (exists)`, contradicting the documented behavior.
- **Fix:** When `DuplicateAction` is `Numbered` and the destination exists on disk, `_v2`, `_v3`, ... are generated until a free name is found. Skip/Overwrite unchanged.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - `_compress_padded_files` Replaced Originals Without Backup
**Issue:** The lossy 16→8-bit padded-file conversion replaced originals in place with no backup.
- **Fix:** The original is moved to an `OLD_PADDED/` subfolder (with `_v2` collision suffixes) before the converted file is written; backup failure preserves the original.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Undefined/Before-Assignment Variables
**Issue:** The legacy PS7 parallel block referenced undefined `$srcPath` (only `$src` existed), and `copy_exif_to_TIFF_ps7.ps1` used `$copiedTiffPath` before assignment in MISS/SKIP/DRY returns.
- **Fix:** Corrected the variable reference; `$copiedTiffPath` is now initialized at the top of the parallel block.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - Wizard Crashed When PowerShell Executable Missing
**Issue:** `subprocess.Popen` ran outside any try block, so a missing PowerShell executable crashed the wizard with a raw traceback.
- **Fix:** Wrapped in try/except with a handled error message.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Rich Markup Silently Eaten from Echoed Output
**Issue:** Subprocess lines echoed via `console.print` were parsed as Rich markup; a file named `IMG_[test].tif` printed as `IMG_.tif`.
- **Fix:** All echoed subprocess/user content is escaped with `rich.markup.escape()`.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Legacy Path Divergences (PS5 vs PS7)
**Issue:** The legacy PS7 parallel path ignored `-GenerateThumbnail`, and legacy PS5 forced `.tif` output names while PS7 kept the original extension.
- **Fix:** Legacy PS7 now honors `-GenerateThumbnail`; legacy PS5 keeps the original extension.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Scripts Exited 0 Despite Per-File Errors
**Issue:** None of the scripts exited non-zero on processing errors, so the wizard/CI could not detect failures.
- **Fix:** All scripts now `exit 1` when the error count > 0 (dry-run errors included), `exit 0` otherwise.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`, `generate_thumbnails.ps1`

### 🟢 LOW - Stability & Hygiene Fixes
- Deprecated `magick convert` replaced with IM7 `magick ... null:` in `_Verify-ZipIntegrity`; 0-byte `.tmp` files from `GetTempFileName()` are deleted immediately; mode-8 default temp staging dir is removed after a successful run; mode 8 no longer recurses into `OLD_TIFFs/`; staging files carry a per-run prefix so the trap only deletes files created by this run; `-Workers` validates `[ValidateRange(1, 64)]`; `[int]` casts on `identify` output use `TryParse` with explicit error results; dead `$script:cleanupFiles` trap code removed. **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`
- `generate_thumbnails.ps1`: `*_thumb` files excluded from input scans (no more `_thumb_thumb` on re-runs); `-Page`/`-Quality` validated; `-Remove` cleans thumbnails of all formats; magick stderr included in error results. **Files:** `generate_thumbnails.ps1`
- `copy_exif`: `-OutputDir` normalized (trailing slashes) and self-copy guarded. **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`
- `convert_tiff.py`: `--help` now works via argparse; PS5 (OEM codepage) output decoded with UTF-8 → locale fallback; `ps_major`/`ps_name` no longer persisted to config; purge verification only feeds TIFFs to `magick identify`; timeouts lifted to `CONVERT_TIMEOUT_S`/`COMPARE_TIMEOUT_S` constants; pasted paths strip surrounding quotes; `truncate_path` guarantees `max_len`; folder names containing `;` rejected; dead imports removed.
- Docs aligned with code: default thumbnail output location (next to source TIFF), no `-AsJob`, AutoFind exclusions include `OLD_TIFFs`, Python 3.9+ requirement.

---

## v2.1 - Data Loss Prevention & Stability Fixes

### 🔴 CRITICAL - Thumbnail Page Used as Source Page
**Issue:** `-GenerateThumbnail` read the main image from page `$ThumbPage` instead of page 0.
- **Root Cause:** Commit `6b08bbb` replaced `[0]` with `[$thumbPage]` in the wrong place; `ThumbPage` was intended as the output position for the thumbnail, not the source page.
- **Impact:** Single-page TIFFs failed with "no images defined"; multi-page TIFFs with existing thumbnails compressed the thumbnail instead of the main image, causing silent data loss.
- **Fix:** Always read the main image from `[0]`; `ThumbPage` now controls where the thumbnail is inserted in the output.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - Rollback + Staging Destroyed Originals
**Issue:** In modes 0/9 with `-StagingDir`, successful files lost their originals when any file in the group errored.
- **Root Cause:** Rollback checked `Test-Path $t.FinalDst`, which is false while files are still in staging, so it "restored" the original from `OLD_TIFFs/` and the subsequent staging move overwrote it.
- **Fix:** Rollback now uses the task result (`Result -like "ERROR*"`) and staging is moved to the final destination *before* rollback runs.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - Mode 8 Staging Trap Deleted Only Copy
**Issue:** Mode 8 with `-StagingDir` deleted the source before the staging file was moved to the final destination.
- **Root Cause:** The worker deleted the source after verification; if a terminating error occurred before the group-level move, the trap removed the staging files.
- **Fix:** Mode 8 now requires staging, deletes sources only after a successful final move, and prompts for confirmation when using a default temp staging dir.
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - `-DeleteSource` Switch Ignored in New Modes
**Issue:** Passing `-DeleteSource` on the command line had no effect; mode 8 never deleted sources.
- **Root Cause:** Legacy settings block set `$script:DeleteSource = $false`, shadowing the bound parameter value in the new-mode path.
- **Fix:** Changed to `$script:DeleteSource = $DeleteSource.IsPresent` so the CLI flag is honored.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Multi-Page Detection Missed Non-Thumbnail Extra Pages
**Issue:** SafeMode did not skip TIFFs whose extra pages included masks/transparency pages alongside thumbnails.
- **Root Cause:** Subfiletype check only looked at `IFD1` or compared a single numeric value, missing pages with symbolic types like `MASK`.
- **Fix:** Check all extra pages using `magick identify -format "%[tiff:subfiletype]\n"` and accept only `REDUCEDIMAGE`/`REDUCED` as thumbnails.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Output Directory Not Created (Modes 1/3/5/6/7)
**Issue:** Modes that create subfolders failed on clean trees.
- **Root Cause:** `Group-Object` keyed on the parent directory and only that parent was created, never the actual output folder.
- **Fix:** Ensure the full `FinalDst` directory exists when building tasks.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Wrong inputRoot Broke Modes 6/7 and Relative Mode 2
**Issue:** Path resolution used each file's own directory as the input root.
- **Root Cause:** `$fileInputRoot = $f.DirectoryName` discarded the user-provided root.
- **Fix:** Propagate the original `$inputRoot` from file discovery via a new `InputRoot` note property.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - copy_exif Left UUID Files Without StagingDir
**Issue:** `copy_exif` with `-CompressZip` and no `-StagingDir` wrote files with UUID prefixes that were never renamed.
- **Root Cause:** Rename/move block was gated by `$StagingDir`.
- **Fix:** Always rename staging files to final names when compression is enabled.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟠 HIGH - _is_real_16bit False Positives Reintroduced
**Issue:** Worker exceptions in `run_diagnose_tiffs` were reported as "real 16-bit".
- **Root Cause:** Exception handler set `is_real = True`.
- **Fix:** Set `is_real = False` and `detail = f"ERROR: {e}"`.
- **Files:** `convert_tiff.py`

### 🟠 HIGH - Timeout/Process Group Handling in Python
**Issue:** `run_subprocess` timeout only fired between output lines; `CREATE_NEW_PROCESS_GROUP` broke Ctrl+C and did not kill child processes.
- **Root Cause:** Blocking `readline()` loop and incorrect use of process group flag.
- **Fix:** Reader thread + `process.wait(timeout)`; use `taskkill /F /T /PID` on Windows; handle `KeyboardInterrupt`.
- **Files:** `convert_tiff.py`

### 🟠 HIGH - Thumbnail SubfileType Marker Broken
**Issue:** Generated thumbnails were never marked as `ReducedResolution`, so `SkipCompressedWithThumb` and multi-page detection never matched.
- **Root Cause:** Used `SubfileType=ReducedResolution` string (PrintConv error) and compared `%[tiff:subfiletype]` to `"1"`.
- **Fix:** Write `-IFD1:SubfileType#=1` and read symbolic subfiletype strings (`REDUCEDIMAGE`/`REDUCED`) with ImageMagick.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Diagnose/Purge Broke on Multi-Page TIFFs
**Issue:** `%z`, `%w`, `%h` concatenate per page, producing bogus depths/dimensions; `magick compare` compared all pages.
- **Fix:** Use `file[0]` for single-page metadata and comparison.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - `$script:cleanupFiles` in PS7 Parallel Runspace
**Issue:** `copy_exif_ps7` referenced `$script:cleanupFiles` inside `-Parallel`, which is null in the local runspace.
- **Fix:** Removed runspace-scoped cleanup; intermediate copied TIFFs are returned and cleaned up by the parent loop.
- **Files:** `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - Mode 2 Duplicated Files Every Run
**Issue:** Mode 2 generated random UUID suffixes on collisions, creating new files each run.
- **Fix:** Added `-DuplicateAction` parameter (`Skip | Numbered | Overwrite`, default `Numbered`) producing predictable `v2`, `v3`, etc. suffixes.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Padded Compression Without Integrity Check
**Issue:** `_compress_padded_files` replaced originals without verifying the compressed output.
- **Fix:** Added decode check and dimension comparison before overwriting.
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - JPEG Search in Subfolders Never Worked
**Issue:** `Find-JpegPair` searched `JPEG/`/`JPG/` subfolders, but the JPEG index was built non-recursively.
- **Fix:** JPEG index is now always built recursively.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟢 LOW - `-ThumbFormat` Ignored
**Issue:** Thumbnail format parameter was declared but unused; thumbnails were always JPEG.
- **Fix:** Use `$thumbFormat` for the temporary thumbnail file and magick format prefix, pass it explicitly into `Process-TiffJob`, and fix the missing `$using:ThumbFormat` in the PS7 parallel block.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - SubfileType Marker Used Wrong IFD for `ThumbPage=0`
**Issue:** When `-ThumbPage 0` was used, the thumbnail page was still written to `IFD1`, so the marker (`IFD1:SubfileType#=1`) could mark the main image.
- **Fix:** Choose `IFD0` when `ThumbPage -le 0`, otherwise `IFD1`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Mode 8 Default Temp Staging Not Cleaned Up on Interrupt
**Issue:** If mode 8 used the default temp staging directory and the script was interrupted, the staging directory could be left behind.
- **Fix:** Add the default temp staging directory to `$script:cleanupDirs`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - `MagickTimeout` Hard-Coded
**Issue:** The `$script:MagickTimeout` value was hard-coded to 30 seconds with no CLI override.
- **Fix:** Added `-MagickTimeout` parameter (default 30) to `compress_tiff_zip.ps1`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Multi-Page False Positives in `copy_exif`
**Issue:** TIFFs with a single logical image plus thumbnail/MASK pages were skipped as multi-page.
- **Fix:** Apply the same `tiff:subfiletype` heuristic used by `compress_tiff_zip.ps1`; treat `REDUCEDIMAGE`/`REDUCED`/`MASK`/`PAGE` pages as non-independent.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟢 LOW - Duplicate `get_dimensions` Call in `_compare_tiff_metadata`
**Issue:** Dimensions were fetched twice, duplicating work and leaving redundant code.
- **Fix:** Removed the second identical call pair.
- **Files:** `convert_tiff.py`

---

## v2.1 - Audit Round 2

### 🔴 CRITICAL - SubfileType Check Still Fail-Open in PS7 New-Mode Parallel
**Issue:** The Audit Round 1 follow-up fixed the fail-closed subfiletype behavior in two of the three checks inside `compress_tiff_zip.ps1`, but the PS7 parallel path for new modes (the default wizard path on PS7) still used `$st -and $st -notin`. Genuine multi-page TIFFs without a subfiletype tag on extra pages were allowed through SafeMode, and `-GenerateThumbnail` silently discarded the extra pages.
- **Fix (Audit Round 2):** Extracted the subfiletype iteration logic into `Test-TiffHasOnlySubfilePages`. The function is placed in `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, and `copy_exif_to_TIFF_ps7.ps1` (kept inline so each script remains self-contained). All call sites now treat missing/empty subfiletype as non-thumbnail.
- **Fix (Audit Round 2 patch):** Functions defined in the parent scope are not visible inside `ForEach-Object -Parallel` runspaces. The function definition is captured once as `$script:TestSubfileFnDef` and re-injected at the top of every parallel block with `${function:Test-TiffHasOnlySubfilePages} = $using:TestSubfileFnDef`, so the check now works in the PS7 parallel paths as well as the sequential ones.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - Different SubfileType Whitelists Between Scripts
**Issue:** `compress_tiff_zip.ps1` rejected `MASK`/`PAGE` extra pages while `copy_exif_to_TIFF_ps*.ps1` accepted them, which could be confusing and was not documented.
- **Rationale:** The difference is intentional. `compress_tiff_zip.ps1` with `-GenerateThumbnail` discards existing extra pages and replaces them with a generated thumbnail, so it only trusts `REDUCEDIMAGE`/`REDUCED`. `copy_exif_to_TIFF_ps*.ps1` preserve all existing pages while copying metadata, so `MASK`/`PAGE` pages are also safe to keep.
- **Fix:** Documented the whitelist difference in `bugs_fixed.md` and the README.
- **Files:** `compress_tiff_zip.ps1`, `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`, `docs/bugs_fixed.md`, `docs/README_compress_tiff_zip.md`

---

## v2.1 - Audit Round 1

### 🔴 CRITICAL - PS7 `copy_exif` Deleted Final Outputs with `-OutputDir`
**Issue:** When `copy_exif_to_TIFF_ps7.ps1` was run with `-OutputDir` (and no `-CompressZip`), the final output file was copied, EXIF was applied, the script reported OK, and then the parent loop deleted the output file because every return carried `CopiedTiffPath`.
- **Fix:** Added an explicit `IsIntermediate` flag to parallel returns. The cleanup loop now only removes files marked as intermediate (error paths and OK+ZIP staging paths). OK and OK+SKIP-ZIP final outputs are preserved.
- **Files:** `copy_exif_to_TIFF_ps7.ps1`

### 🔴 CRITICAL - SubfileType Check Failed Open (Multi-Page False Negative)
**Issue:** `compress_tiff_zip.ps1` treated an unset `tiff:subfiletype` as a thumbnail, so genuine multi-page TIFFs without the tag passed SafeMode and had extra pages silently discarded.
- **Fix:** Removed the `$st -and` guard; an empty/missing subfiletype is now treated as non-thumbnail, keeping the fail-closed behavior.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Mode 2 Re-Executions Created GUID-Suffixed Duplicates
**Issue:** `Resolve-Output` mode 2 generated a random GUID suffix whenever the destination file already existed on disk, before `DuplicateAction` was evaluated. Running the script twice produced unpredictable `_a1b2c3d4` files instead of numbered versions.
- **Fix:** Removed the GUID fallback from `Resolve-Output`. `DuplicateAction` (`Skip | Numbered | Overwrite`, default `Numbered`) now handles both intra-run collisions and on-disk duplicates consistently, producing `_v2`, `_v3`, etc.
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Mode 6 Path Resolution Broke for Files Directly in `_EXPORT/`
**Issue:** Mode 6 built a relative path without validating that the relative part was non-empty. When a TIFF sat directly inside the `_EXPORT` folder, the PowerShell range `$parts[($exportIdx + 1)..($parts.Count - 1)]` returned the last element instead of an empty array, causing the output path to repeat the `_EXPORT` segment (`_EXPORT/ZIP/_EXPORT/photo.tif`).
- **Fix:** Guard the range so `$relParts` is `@()` when there are no components after `_EXPORT` (or `_EXPORT/TIFF` for Mode 7), and only append the relative path when it actually exists.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - `copy_exif` Multi-Page Detection Only Checked Page `[0]`
**Issue:** The thumbnail/MASK heuristic only looked at the first IFD, so the canonical case (page 0 untagged, page 1 `REDUCEDIMAGE`) was still skipped, while a `PAGE` tag on IFD0 could let a genuine multi-page file through.
- **Fix:** Iterates all extra pages (`1..n`) and only treats the TIFF as single-page when every extra page is `REDUCEDIMAGE`/`REDUCED`/`MASK`/`PAGE`, matching `compress_tiff_zip.ps1`.
- **Files:** `copy_exif_to_TIFF_ps5.ps1`, `copy_exif_to_TIFF_ps7.ps1`

### 🟡 MEDIUM - Legacy Mode (`-1`) Left Files in Staging
**Issue:** Legacy mode populated the staging map but never moved files from `-StagingDir` to the final output directory.
- **Fix:** Added a staging-to-final move block after group processing, mirroring the new-mode logic.
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - PS7 Parallel Thumbnail Marker Failure Skipped EXIF Copy
**Issue:** In the PS7 parallel path, if the thumbnail `SubfileType` marker failed, the script returned immediately with an OK status before copying EXIF metadata, producing a ZIP file without metadata. The sequential path correctly logged a warning and continued.
- **Fix:** The PS7 parallel path now sets a `$thumbMarkerFailed` flag, continues through EXIF copy, and emits a `WARN` result at the end.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - DryRun Created Output Directories
**Issue:** Several `CreateDirectory` calls in legacy and new-mode paths ran even when `-DryRun` was specified.
- **Fix:** Guarded all output-directory creations with `-not $DryRun`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Mode 8 Default Staging Prompt Could Hang in Non-Interactive Sessions
**Issue:** The `Read-Host` prompt used a case-sensitive `-NonInteractive` check, and ignored `[Environment]::UserInteractive`, so CI/scheduled tasks could hang.
- **Fix:** Detect `-NonInteractive` case-insensitively and skip the prompt when `[Environment]::UserInteractive` is `$false`.
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Wizard Prompts Misleading
**Issue:** "Safe mode" and "Skip LZW" prompts described the opposite behavior.
- **Fix:** Rewrote prompts to match actual effects.
- **Files:** `convert_tiff.py`

---

## v1.2.2 - Critical Fixes & Regression Repair (2024-04-30)

### 🔴 CRITICAL - Data Loss Regression (Fixed in fba6801)
**Issue:** `copy_exif_to_TIFF_ps7.ps1` OutputDir files deleted after successful EXIF copy
- **Root Cause:** `try/finally` block (introduced in fdfa074) unconditionally deleted `destTiff` on ALL returns, including success paths
- **Impact:** Files copied to OutputDir with EXIF applied were silently deleted when:
  - Using `-OutputDir` without `-CompressZip` (output file deleted)
  - Using `-OutputDir` with already-compressed source (OK+SKIP-ZIP path)
- **Fix:** Removed blanket `try/finally`, added explicit cleanup only for intermediate `destTiff`:
  - **Preserve:** OK (no compression), OK+SKIP-ZIP (already Deflate)
  - **Delete:** Error paths, OK+ZIP (intermediate), SKIP exists (copied unnecessarily)
- **Files:** `copy_exif_to_TIFF_ps7.ps1`, `copy_exif_to_TIFF_ps5.ps1`

### 🔴 CRITICAL - Orphaned PowerShell Jobs (Fixed in 6b08bbb)
**Issue:** `Start-Job` instances not removed on timeout in parallel processing
- **Root Cause:** If `Receive-Job` failed after timeout, `Remove-Job` never executed
- **Impact:** Memory leak with orphaned `magick identify` processes accumulating
- **Fix:** Wrapped all `Start-Job` calls in `try/finally` to guarantee `Remove-Job -Force`
- **Files:** `compress_tiff_zip.ps1` (3 locations: Process-TiffJob, legacy parallel, PS7 parallel)

### 🔴 CRITICAL - Thumbnail Page Ignored (Fixed in 6b08bbb)
**Issue:** `-ThumbPage` parameter completely ignored, always used page 0
- **Root Cause:** Hardcoded `"$srcPath[0]"` instead of using `$thumbPage` variable
- **Impact:** Users could not select which TIFF page to use for thumbnail generation
- **Fix:** Replaced `[0]` with `[$thumbPage]` in both sequential and parallel paths
- **Files:** `compress_tiff_zip.ps1`

### 🔴 CRITICAL - Orphaned Child Processes on Timeout (Fixed in 6b08bbb)
**Issue:** `magick`/`exiftool` child processes survived parent kill
- **Root Cause:** `process.kill()` only killed Python process, not Windows child processes
- **Impact:** Zombie processes consuming CPU/memory after timeout
- **Fix:** Added `subprocess.CREATE_NEW_PROCESS_GROUP` flag for Windows
- **Files:** `convert_tiff.py`

### 🟠 HIGH - Parallel Processing Disabled for Thumbnails (Fixed in 05df501)
**Issue:** `-GenerateThumbnail` forced sequential processing in PS7
- **Root Cause:** `$useParallel = $IS_PS7 -and -not $GenerateThumbnail` blocked all parallelism
- **Impact:** 1300+ files processed sequentially on 5950X = massive performance loss
- **Fix:** Removed restriction, added thumbnail generation logic inside PS7 `-Parallel` block
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Fake ZIP Verification (Fixed in fdfa074)
**Issue:** ZIP integrity check only read header, not actual pixels
- **Root Cause:** Used `magick identify` (metadata only) instead of forcing full decode
- **Impact:** Corrupted ZIPs could pass verification in Mode 8 (delete source), causing data loss
- **Fix:** Replaced with `magick convert "$p" null:` which forces pixel decode
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - PS5/PS7 Divergence in Multi-Page Handling (Fixed in 72825cd)
**Issue:** PS7 parallel path ignored subfiletype=1 (thumbnail) detection
- **Root Cause:** PS7 parallel block always skipped multi-page TIFFs without checking if pages were thumbnails
- **Impact:** Same file produced different results in PS5 vs PS7
- **Fix:** Added subfiletype check in PS7 parallel path to match PS5 behavior
- **Files:** `compress_tiff_zip.ps1`

### 🟠 HIGH - Race Condition in Cleanup (Fixed in fdfa074)
**Issue:** `$script:cleanupFiles += $destTiff` in PS7 `-Parallel` used local runscope
- **Root Cause:** `$script:` inside `-Parallel` block references local runspace, not parent
- **Impact:** Ctrl+C during parallel processing left orphaned files in OutputDir
- **Fix:** Migrated to `try/finally` local cleanup, replaced array with `ConcurrentBag`
- **Files:** `copy_exif_to_TIFF_ps7.ps1`, `compress_tiff_zip.ps1`

### 🟡 MEDIUM - IndentationError in Python (Fixed in 72825cd)
**Issue:** `convert_tiff.py` had `IndentationError` at line 707
- **Root Cause:** `if not f.exists():` at same indentation as `for f in old_path.glob("*"):`
- **Impact:** Entire module failed to import - wizard completely broken
- **Fix:** Indented loop body correctly (4 spaces)
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Unbalanced Braces in PowerShell (Fixed in 72825cd)
**Issue:** `compress_tiff_zip.ps1` had 2 extra closing braces
- **Root Cause:** Merge conflict resolution left orphaned braces and duplicate logic block
- **Impact:** PowerShell parser rejected entire script
- **Fix:** Removed duplicate `if (-not $hasOnlyThumbnails)` block and orphaned braces
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Double Underscore in Mode 4 (Fixed in 72825cd)
**Issue:** Mode 4 produced `photo__ZIP` instead of `photo_ZIP`
- **Root Cause:** Default `$ZipSuffix = "_ZIP"` + code concatenation `"_$zipSuffix"` = double underscore
- **Fix:** Removed underscore from concatenation template
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - Broken Mode 7 Loop (Fixed in 72825cd)
**Issue:** Mode 7 never produced output
- **Root Cause:** `break` after first `if` prevented finding second index
- **Fix:** Removed `break` statements, added condition to break only when both indices found
- **Files:** `compress_tiff_zip.ps1`

### 🟡 MEDIUM - _is_real_16bit False Positives (Fixed in 05df501)
**Issue:** Failures reported as "real 16-bit" instead of errors
- **Root Cause:** `True, 1.0` returned for compare failures, timeouts, exceptions
- **Impact:** Corrupted files classified as "genuine 16-bit"
- **Fix:** Return `False, 0.0, "ERROR: ..."` for all failure paths
- **Files:** `convert_tiff.py`

### 🟡 MEDIUM - Missing ThumbFormat Parameter (Fixed in fdfa074)
**Issue:** `compress_tiff_zip.ps1` didn't declare `-ThumbFormat` parameter
- **Root Cause:** Wizard passed `-ThumbFormat` but script didn't accept it
- **Impact:** PowerShell aborted with "parameter not found" when thumbnails enabled
- **Fix:** Added `[string]$ThumbFormat = "jpg"` to parameter block
- **Files:** `compress_tiff_zip.ps1`

### 🟢 LOW - Various Documentation Fixes (Fixed in e4edb96)
- Removed non-existent `LEGACY/` folder from README
- Fixed workflow count: "Eight" (was "Nine")
- Fixed mode range: "0-9" (was "0-8")
- Replaced "Planned" with actual parameters in copy_exif docs
- Created `README_generate_thumbnails.md`

## v1.2.1 - Claude AI Analysis Fixes (d798b69)

Original fixes from Claude AI analysis (some introduced regressions fixed in v1.2.2 above):
- Fixed subfiletype check for multi-page TIFFs
- Added ZIP integrity verification (initial implementation)
- Fixed array handling for pageCountStr
- Added StagingDir cleanup filters
- Various syntax fixes

---

## Notes

- All fixes tested with `python -m py_compile` for Python files
- All fixes tested with `[System.Management.Automation.PSParser]::Tokenize()` for PowerShell files
- Tested against real TIFF files from `E:\TIFF16` (21 files, ~250MB each)
- Commit `fba6801` validates the regression fix with explicit per-return cleanup