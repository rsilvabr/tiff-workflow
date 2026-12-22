# convert_tiff.py -- TIFF Workflow Manager (Wizard)

Unified Python/Rich wizard for TIFF processing. Use this for guided workflows with AutoFind, persistent config, and streaming output from the backends.

**Requires:** Python 3.9+, ImageMagick 7, exiftool. Rich (`pip install rich`) is optional: without it the wizard falls back to a plain-text UI. No PowerShell is needed: the backends (`compress_tiff_zip.py`, `copy_exif_to_tiff.py`, `generate_thumbnails.py` and the module they share, `common.py`) are Python modules of the folder `tiff_workflow/`, beside the wizard (`wizard.py`), and the wizard starts each with the same Python that runs it, as `convert_tiff.py compress`, `copy-exif` or `thumbnails`. The PowerShell backends of v2.9.1 and earlier are described in [powershell_edition.md](powershell_edition.md).

---

## Quick Start

```powershell
python convert_tiff.py
```

Eight workflows available:
- **[1] Compress TIFFs** -- To Zip/Deflate, modes 0-9 (any folder)
- **[2] Fuji: Copy EXIF** -- From JPEG to TIFF (AutoFind, S3/S5 Pro)
- **[3] Fuji: Compress** -- To Zip/Deflate (AutoFind, S3/S5 Pro)
- **[4] Fuji: Copy + Compress** -- Copy EXIF, then compress (AutoFind, S3/S5 Pro)
- **[5] Restore OLD_TIFFs** -- Move TIFFs back to parent folder
- **[6] Delete OLD_TIFFs** -- Verify copy matches, then delete
- **[7] Diagnose TIFFs** -- Check if 16-bit is real or padded 8-bit
- **[8] Generate Thumbnails** -- Create sRGB thumbnails from TIFFs (standalone or embedded in compression)

---

## Workflows

### The review screen (options 1-4 and 8)

A task asks first only what cannot have a default -- Compress: the mode and the folder; the
Fuji tasks: the pattern, the root folder and the AutoFind list; Thumbnails: the folder and
whether to create or remove -- and then shows **one screen** with every other answer as a
numbered row: `#`, the option, its value, and where the value comes from (`last run`, `config`,
`settings file`, `script`, or `you` once you changed it).

```
 #  Option                                   Value                From
 1  Workers                                  12                   last run
 2  Staging folder (SSD for faster I/O)      D:\stage             last run
 3  Safe mode (skip multi-page TIFFs)        yes                  script
 4  Skip LZW as already compressed           no                   settings file
 ...
[a] all options  [c] command line  [d] dry run  [s] save as preset  [r] run  [b] back  [q] cancel
```

| Key | What it does |
|---|---|
| a number | edits that row (a wrong value is said and not kept; a number out of range is clamped and the clamp is said) |
| `a` | all options: the Advanced options below |
| `c` | shows the command line(s) the run would start (both steps of Fuji: Copy + Compress), with the quotes they need at a `cmd` prompt |
| `d` | runs it as a dry run and comes back to the screen with every answer kept |
| `s` | saves the current answers as a preset (menu 5), without running |
| `r` | runs it |
| `b` | back to the first questions (the mode, the folder), every answer kept |
| `q` | cancels |
| `m` | Compress only: writes a manifest CSV of the folder instead (see Manifest System) |

Answered with just `r`, a task runs exactly what the question-by-question wizard of v3.2 ran
when every question was answered with Enter (a test holds that command line for every task and
mode). **Mode 8** is never a row: `r` asks `Mode 8 will DELETE source TIFFs: each TIFF is
replaced in place by its compressed copy, with no backup, and each .tiff is deleted once its .tif is
written. Are you sure? [y/N]` (No comes back to the screen), and its `--delete-source` is tied to that
answer; `d` deletes nothing.

### Compress TIFFs (option 1)

Full TIFF ZIP compression with modes 0-9: the mode, the folder, then the review screen.

**Mode 2** merges every TIFF into one folder, so its screen has two more rows: where that
folder is (default `<input>\ZIP_flat`) and how to handle duplicate filenames (`Numbered`
(default), `Skip`, `Overwrite`). The input folder itself is refused (`Mode 2 cannot write into
its own input folder ... not changed`): that would recompress every TIFF in place with no
backup. For in place, use mode 9 (the originals kept in `OLD_TIFFs`). Until v3.2 the wizard
allowed it after a confirmation. The check is the backend's own (the system is asked, so a
junction or a `subst` letter of the input folder is the input folder) and runs again whenever the
screen is drawn: an output folder you set for one folder and kept after `b` is checked against the
new folder, and goes back to its default with a sentence (`... : the output folder is
<folder>\ZIP_flat again.`); `d`, `s` and `r` check the pair once more (`... : not run.`). Since
3.4.0-dev17. A preset saved earlier runs as it was saved. The default `<input>\ZIP_flat` lies inside
the input folder: the backend does not read it back as input (since 3.4.0-dev17).

**Folders you type** (mode 2's output folder, the staging folder) are kept and shown as full paths
(since 3.4.0-dev18): a relative one is taken from the folder the wizard was started in, once, so a
preset writes to the same place whoever starts it. The output folder of Thumbnails is different: a
relative one is a folder next to each TIFF, and stays as typed.

**Exclude folders** and **Only folders named** take folder NAMES, separated by `;`. A path is said
and not kept (`... takes folder NAMES, not paths ... not changed`).

**Workers** are clamped to 1-64, the range the backends accept.

Two rows exist only for compress (since v3.2):

- `Recompress ZIP TIFFs saved without a predictor` -- `--recompress-zip`: Capture One's
  exports, already ZIP but without a predictor, are rewritten when that makes them smaller
  (about 10 %; a file that would not shrink stays as it is and is remembered).
  [More](README_compress_tiff_zip.md#recompressing-zip-tiffs-without-a-predictor---recompress-zip)
- `Only folders named?` -- `--include-folders`: only the TIFFs inside a folder of one of these
  `;`-separated names (`TIFF16`); `-` = every folder. Offered again on the next run, like the
  exclusion before it.

**Advanced options.** The review screen's `a` (and, in the manifest workflow, the question
`Advanced options? [y/N]` after its basic questions; default **No**, then nothing changes) lists
the backend parameters no row shows, with what each one is right now (this run, the settings
file, or the script's own default). The ones you changed are listed under the review table:

| Option | Backend | What it is |
|---|---|---|
| `--magick-timeout` | compress, Copy EXIF | seconds one `magick` call may run before it is killed (whole number >= 1) |
| `--worker-memory-fraction` | compress, Copy EXIF | share of the free memory the workers may use, `0`-`2` (`0` = no cap; above `1` trusts the memory estimate) |
| `--srgb-profile` | compress | ICC file used to convert wide-gamut sources; empty = auto-detect |
| `--recompress-min-saving` | compress | `--recompress-zip` keeps a rewritten file only when it is at least this many percent smaller, `0`-`50` |
| `--zip-predictor` | compress | `on` (always the ZIP predictor, the default) or `auto` (a sample of each file decides with or without it, whichever is smaller; the file is still written once) |
| `--zip-level` | compress, Copy EXIF | the Deflate level `1`-`9` of the written TIFF: lower writes faster and a little larger, the pixels are the same (`7`, the default, is ImageMagick's own) |
| `--fail-on-warn` | Copy EXIF | exit 1 when a file only produced a warning or had no JPEG |

Type a number, then a value; `-` takes your change back; `0` is done. A value is checked
before it is kept (the same rules as the settings file below) and a wrong one says what was
expected and is not stored. **Only an option you change is passed to the script, and it is
passed explicitly even when it equals the default** -- an option you did not touch is not on
the command line, so the script's own setting (or the settings file) applies. The choice is
part of the workflow, so Repeat last, presets and the manifest runs carry it. In the combined
workflow (4) the Copy EXIF options go to step 1 and the compress ones to step 2.

**Thumbnail rows (v1.2+):** `Generate embedded thumbnails` (no); once it is yes, four more
rows: the thumbnail size (256), JPEG quality (85) and format (jpg/png/tif) -- each passed only
when you change it, otherwise the script's own setting applies -- and `Skip already-compressed
TIFFs that have thumbnails` (no).

When enabled, creates a multi-page TIFF:
- Page 0: Original image (ZIP/Deflate compressed)
- Page 1: Thumbnail (sRGB, ICC stripped, aspect ratio preserved)

Mode 8 asks its confirmation at `r`: it replaces each TIFF in place with no backup.

### Fuji: Copy EXIF (option 2)

For Fuji S3/S5 Pro users who export TIFFs via Hyper Utility (which strips EXIF metadata). The wizard uses **AutoFind** to automatically locate all `S5pro` or `S3pro` folders recursively.

**AutoFind pattern options:**
- [1] S5 Pro folders -- matches `S5pro` in folder name
- [2] S3 Pro folders -- matches `S3pro` in folder name
- [3] Both -- matches `S5pro` and `S3pro`
- [4] Custom -- type any pattern (e.g. `S2pro`, `mycamera`)

**Workflow:**
1. Shoot RAW + JPEG (JPEG has EXIF)
2. Export TIFF from Hyper Utility
3. Run Fuji: Copy EXIF wizard
4. TIFFs now have camera model, lens, date, GPS

**Each TIFF is replaced by a checked copy with its EXIF, without a backup** (also by option 4). A TIFF that is open in another
program, an image viewer too, is an error and stays as it was: close it and run again. The command line has `--output-dir`, which the
wizard does not offer: [README_copy_exif.md](README_copy_exif.md#how-it-works), steps 5 to 7.

### Fuji: Compress (option 3)

Same as Compress TIFFs but filtered to S3/S5 Pro sessions found via AutoFind.

### Fuji: Copy + Compress (option 4)

Runs Fuji: Copy EXIF first, then Fuji: Compress -- two steps, one after the other (the second
runs only when the first ended cleanly).

### Restore OLD_TIFFs (option 5)

Move TIFFs from OLD_TIFFs/ subfolders back to their parent folders.

When some of them have **nothing in their place** (originals left behind by an interrupted
mode 0/9 run -- see *Stranded originals* in the compress reference), the first question is
whether to restore only those (default yes). That restores them without touching the
originals of files that were compressed fine, never over an existing file, and leaves alone two
backups that claim the same name (an original and its timestamped namesake: move the right one
by hand). Answer no to restore everything, as before.

Restoring everything then asks **"Put the originals back over their compressed copies?"**
(default no). No: a backup whose place holds a file stays in OLD_TIFFs (`SKIP (exists)`). Yes
(since 3.4.0-dev10): each file in the place is first compared with its backup by the check
Delete OLD_TIFFs uses (option 6), and one of four things happens:

- it is the backup's compressed copy -> `OVERWRITE`: the original takes its place;
- it is a copy that lost metadata the backup holds and differs from it in nothing else (what
  [known_issues.md](known_issues.md) tells you to fix by restoring) -> `OVERWRITE (its copy had
  lost metadata)`. A keyword you only removed from the copy yourself, with no other change, reads
  the same way: Restore puts it back. An 8-bit copy of a backup with real 16-bit data is one too:
  `OVERWRITE (its copy had lost 16-bit data)`, or `(... 16-bit data and metadata)` when it lost
  both (since 3.4.0-dev20);
- the backup is of a kind that ImageMagick writes wrong ([known_issues.md](known_issues.md), the first
  entries) -> `KEPT (both files; WRONG_COPY (<why>))` (since 3.4.0-dev21): the copy can be a negative or hold
  no picture. Open the two, and move the original back by hand where it is the right one;
- anything else -- pixels that differ (retouched after it was compressed, or another photo),
  keywords, a rating or a caption a catalogue wrote into the copy, a value changed, a file that
  cannot be read or changed while it was compared -> `KEPT (differs from its backup: <reason>)`.
  A copy that lost metadata AND was edited is kept too, `KEPT (its copy lost metadata (<what>)
  but was also edited (<what>): compare the two)`: putting the original back would lose the edit.
  Nothing moves; the run ends with how many were kept: compare the two and keep the one you want,
  by hand.

The original takes the place only while that place still holds what Restore saw (since
3.4.0-dev16): a file saved there after the comparison is `KEPT (it changed after it was
compared - not replaced)`, and a file saved in a place Restore found empty is `FAILED: ... the
destination appeared during the run - not replaced`, the backup left in OLD_TIFFs. Until then the
original was renamed over either.

The comparison reads every page of both files: on a big folder Restore with Overwrite takes a
while.

**A photo compressed twice** has two backups: `scan.tif` and `scan_<date>_<time>.tif` (the second
backup of the same name). Both stay in OLD_TIFFs, listed `KEPT (more than one backup claims
scan.tif; move the right one by hand)`. A `scan_<date>_<time>.tif` alone -- its base backup gone
-- whose own name is free while `scan.tif` is in the folder goes back as `scan.tif`, through the
comparison above (`OVERWRITE: scan_<date>_<time>.tif -> scan.tif`; with Overwrite = no, `SKIP
(exists)`). Without a `scan.tif` anywhere the date is part of the photo's own name (a phone's
`IMG_20190815_143000.tif`) and it goes back under it. So does a stamped backup whose own name
holds a file (since 3.4.0-dev15): `scan.tif` and `scan_20190815_143000.tif` are then two photos,
compressed apart, and each goes back to its own name through the comparison (until then both
were kept as "claimed").

### Stranded originals after a compress run

When a compress run ends with `STRANDED: N original(s) still in OLD_TIFFs ...`, the wizard asks
whether to put them back and compress them now (it runs the same command again with
`--restore-stranded`). It never asks on a preset, a scheduled run or a dry run -- there it prints
what to do instead.

### Photos with `[ ]` in their name

ImageMagick reads `[ ]` and `{ }` in the name of a file as a pattern: for `a[1].tif` it can open `a1.tif`.
Restore and Delete OLD_TIFFs therefore give it another name of the
same file, a hard link, while they check such a photo. (Until 3.4.0-dev21 they did it for `[ ]` in the name of a
folder too, where ImageMagick takes it as it is. Diagnose needs no link since 3.4.0-dev22, the padded conversion
none since 3.4.0-dev23.) Since 3.4.0-dev18 the link is on the photo's own
drive, so nothing is copied: when the photos are on another drive than `%TEMP%` you may see a hidden
folder `magick_alias_...` in that drive's root while the wizard works. It is removed when the wizard
ends; one that a killed wizard left is removed by the next run. **Keep nothing in a folder called
`magick_alias_...`**: it is for the wizard's temporary files. Only the files the wizard wrote there
are deleted; anything else stays, and so does a link that became the only name of its photo (the
photo was deleted, or moved to another drive, while a killed wizard's link to it was still there).
The run then says `NOTE: <folder> is a folder for the wizard's temporary files ...: kept`: move what
you want to keep to a folder of yours, and delete that one. (Such a photo is called
`<32 letters and digits>_<its name>.alias`: give it its `.tif` back.) Close a wizard of a version before
3.4.0-dev15 before you start a newer one: the newer run can take the old wizard's links for
leftovers, and the old one then refuses the photos it was checking. A drive that cannot hold a hard link (FAT, exFAT, some network shares) is said once
(`NOTE: no hard link can be made on ...`): there each photo is copied to `%TEMP%` to be read and the
copy deleted right after, as every version before did for every other drive.

### Delete OLD_TIFFs (option 6)

Verify each TIFF in OLD_TIFFs matches the parent copy, then delete if identical: the same
dimensions and pages, every page's pixels (RMSE), the sample layout, and -- since 3.4.0-dev6 --
every tag and metadata field read back by the check every rewrite passes (`tw.tiff_metadata_diff`:
every tag of every page by value, XMP, IPTC, EXIF, GPS, Photoshop, maker notes), and that the
copy added no ICC profile, SubfileType, XMP or IPTC entry. A thumbnail page added or regenerated
next to page 0 is allowed, and one removed when it held nothing of its own -- a camera's thumbnail
without the REDUCEDIMAGE marker counts as one too, by the rule `--generate-thumbnail` uses (since
3.4.0-dev15: the backup of a camera TIFF rewritten with `--generate-thumbnail` was kept for ever);
the padded
conversion's 8-bit copy of a 16-bit backup may differ only in the depth and the sample values, and
lets the backup go only when every page of the backup itself is proven padded (since 3.4.0-dev20;
else `REAL_16BIT`: the backup is the only full copy, keep it; `COPY_IN_8_BITS` when the copy was edited or
something could not be checked: it is kept, compare the two).
A backup of a kind that ImageMagick writes wrong is kept whatever its copy looks like (since 3.4.0-dev21:
`WRONG_COPY (page 0 is gray ...)`), because no compare can see what the copy lost; only a copy with exactly
the same bytes lets it go.
Anything else keeps the backup: `MISMATCH` with the reason. A copy that lost metadata (what
compress wrote before 3.4.0-dev2, the padded conversion before 3.4.0-dev5) never lets its backup
go -- it is the only full copy of those tags; the run says so and points to
[known_issues.md](known_issues.md) ("keep it"). A copy that lost nothing but differs (edited
after it was written) keeps its backup too, said as such: compare the two. An IPTC record
version the copy gained (`EnvelopeRecordVersion`, `ApplicationRecordVersion`: the IIM format's
version, no data of the photo; v3.3.0 added one to every file with IPTC it compressed) is not a
difference (since 3.4.0-dev7).

The time typed back to confirm must be a clock time within a minute of the computer's
(`H:MM` or `HH:MM`; `99:99` passed until 3.4.0-dev15).

Ctrl+C during the comparison stops it at once, and nothing is deleted (since 3.4.0-dev27; until then the
comparison went on with every pair of the tree first, each LZW or PackBits backup decoded to its end).

A "backup" that is the photo itself is never deleted (since 3.4.0-dev17): where `OLD_TIFFs` is a
junction to the photo's own folder, or the two names are one file (a hard link), the file would be
compared with itself. It is kept as `MISMATCH ... this is the photo itself, not a second copy of
it`, and so is one the system cannot tell apart; Restore skips it with the same words. An
`OLD_TIFFs` that is a junction to a different folder works like any other.

A read-only backup (a scan copied from a CD keeps the attribute in `OLD_TIFFs`) is deleted like
any other once it verified (since 3.4.0-dev7; before, every run failed on it). A delete that
fails is an `ERROR deleting ...` line, the summary says `Done. Deleted N file(s), FAILED M` in
red, and the run counts as failed.

### Diagnose TIFFs (option 7)

Check if 16-bit TIFFs hold real 16-bit data or padded 8-bit data (stretched from 8 bits by software that only converted the depth).

**How it works** (since 3.4.0-dev22). A value stretched from 8 bits to 16 is the same byte twice. The wizard reads
the samples of the file itself and compares the two bytes of each one, on **every page** and in every channel: an
infrared page or channel, a preview, an alpha and the colour under fully transparent pixels count too. It stops at the
first block that proves a page real, so a real photo answers after its first 64 KB. Only a page stored in a way that is
not read there (LZW, PackBits, tiles; a padded-looking page with a Deflate predictor) goes to ImageMagick. Nothing is
written, and nothing is copied to `%TEMP%`. Diagnose does not decode LZW or PackBits strips itself (3.4.0-dev26 did, 12
times slower); the conversion does, before it writes (below). Until 3.4.0-dev21 ImageMagick decoded page 0 of each file (2 to 6 GB of memory and
seconds per photo), and the other pages were not looked at.

| Verdict | What it means | Offered for conversion |
|---|---|---|
| `PADDED` | every 16-bit page is 8-bit data (8-bit thumbnail pages do not matter) | **yes** |
| `partly padded: page 0 padded, page 2 real 16-bit` | a page holds real 16-bit data, an infrared page for example | never |
| `padded, but not converted: <reason>` | 8-bit data, but the conversion refuses the file: a kind that ImageMagick writes wrong, or that cannot be checked afterwards, or a tag that cannot be carried to 8 bits (a TransferFunction) | never |
| `not judged: <reason>` | only ImageMagick could read the page, and it reads that kind wrong; or the page does not fit its samples: it does not say how many channels it has, or holds another number of strips or bytes than it says (rows hidden inside an LZW or PackBits strip are not seen here: such a file is `PADDED`, and the conversion skips it, below) | never |
| `real 16-bit` | no page is padded | never |
| `real 16-bit (the low byte of every sample of page 0 is 0)` | 8-bit data times 256. Turned into 8 bits its white would become brighter, so it is only named | never |
| `8-bit (not 16-bit)`, `16-bit signed-integer` ... | no page has ordinary 16-bit samples | never |
| an error | the file cannot be read, or is damaged: a strip that does not inflate, has too few bytes or lies outside the file | never |

Photoshop's own 8 to 16 bits conversion does not give the same byte twice; such a file counts as real 16-bit.

The partly padded ones, the ones not converted and the ones with a low byte of 0 are listed after the counts, with the
reason. A preset saved before v3.1.1 keeps its old compression answer; it is ignored.

**What a padded file costs** (45 MP, Deflate): 70 MB kept as 16-bit, 59 MB as 8-bit (~17% smaller).

Two questions narrow the search before anything is checked:

- **Only inside this folder path** -- e.g. `_EXPORT/TIFF16` (either slash, any case):
  only TIFFs whose folder path contains those folder names one after the other, and
  everything below them. Pointing the root straight at such a folder works too. `-` =
  everywhere (the old behaviour: the export trees and the toolkit's own folders are
  skipped below the root).
- **Skip file names matching** -- `;`-separated patterns, case-insensitive, e.g.
  `*NXSTUDIO*` (an NX Studio export is always real 16-bit). `-` = none.

`OLD_TIFFs/`, `OLD_PADDED/`, `ZIP/`, `Logs/` and `converted_zip/` are skipped below the
root in every case.

When padded files are found, the workflow offers to rewrite them as 8-bit ZIP. What happens to each file:

1. **It is proven first.** Every 16-bit page of the file, as it is now, must hold 8-bit data only; the verdict in
   the list, or in the cache, is not enough. One page with real 16-bit data refuses the whole file: `SKIPPED: page 2
   holds real 16-bit data -- original preserved, nothing written`. A scan whose pages are all padded is converted,
   with its preview and its infrared page (since 3.4.0-dev23; until then any file whose extra pages are not thumbnails was skipped).
2. **The 8-bit file is written next to the photo**, as `<photo>.<8 characters>_<12 characters>.tif`, and nothing of the
   photo goes to another disk (since 3.4.0-dev23, also for a preset saved before; it was `%TEMP%`). The question
   "Temp folder for converting padded files" takes another folder: the file then waits there, and is copied next to
   the photo when that folder is on another drive. The photo's drive needs room for the 8-bit file, about twice its size while it is written.
3. **Its tags and its samples are compared with the original's.** The tags are written as compress writes them (every tag of
   every page, the XMP, the exact EXIF); a difference is `FAILED: metadata not carried: ...`, and a tag that cannot be
   carried `SKIPPED: tags ... cannot be carried to the 8-bit file`. Only the depth and the sample values that describe it
   may change (`MaxSampleValue` 65535 becomes 255). The samples are compared twice, on every page and in every
   channel, the colour under fully transparent pixels too: by ImageMagick, and by the wizard itself, which reads both files without it
   (since 3.4.0-dev23: ImageMagick writes the file, and what it reads wrong it reads wrong on both sides). The
   wizard reads originals stored as LZW and PackBits too (since 3.4.0-dev26), but not JPEG or tiles, nor palette, Lab
   and YCbCr pages; for these ImageMagick is the only one: `Compared by ImageMagick alone: page 0 (the original: tiles)`.
   Before it writes, the conversion also decodes every LZW, PackBits and Deflate strip of the file to see that none holds
   more rows than its page says (since 3.4.0-dev26).
4. **Then it takes the photo's place**, by one rename; the original is in `OLD_PADDED\` before that (a second name of the
   same file: nothing is copied). A photo that was changed, moved or deleted while it was converted is left alone:
   `FAILED: the photo was changed while it was converted ...`. If it is gone, its 8-bit copy is kept and named.

Skipped, with the reason, and never changed: a file of a kind that ImageMagick writes wrong (the ones that compress refuses,
[README_compress_tiff_zip.md](README_compress_tiff_zip.md)) or whose samples the comparison cannot judge (signed, premultiplied
transparency, Lab or YCbCr at 16 bits); a file whose 16-bit page has a TransferFunction (or a GrayResponseCurve): a table
of 65,536 values per channel that no 8-bit file can carry as it is, `SKIPPED: its TransferFunction cannot be carried to 8
bits` (since 3.4.0-dev27; 3.4.0-dev5 to dev26 carried it into the 8-bit file, where nothing reads it -- a TransferFunction
of page 0 with a `%` in the path excepted, which was refused); a file with a broken directory, or whose pages are not counted alike by the
wizard and ImageMagick. Diagnose asks nearly the same questions and does not offer such a file, but for one kind: it
does not decode, so a file whose rows hide inside an LZW or PackBits strip is listed as `PADDED`. The conversion decodes it
first and skips it, nothing written: `SKIPPED: page 0 does not fit its samples (a strip holds 8118 bytes once decoded
(LZW), and its rows 4920): ImageMagick reads only what its header says -- original preserved`. A photo whose path
has more than 233 characters needs a temp folder with a short path: the file next to it would pass Windows' 259.
What earlier versions changed: [known_issues.md](known_issues.md).

Ctrl+C ends the conversion in a few seconds: a file that is being put in its place is finished, the others stay as they
were, and their 8-bit files are deleted. A file whose strips are being decoded stops at the next block (since
3.4.0-dev27; 3.4.0-dev26 decoded it to its end). If the wizard is killed (the task manager, a power cut), the photo is
still whole, under its own name or in `OLD_PADDED\`, and an 8-bit file can stay beside it, named
`<photo>.tif.<8 hex>_<12 hex>.tif`. Diagnose leaves such files out and names each one. A Diagnose preset saved with the
conversion (also when it finds nothing padded) and the menu's conversion remove those beside any photo they found, and so
does a compress run in place over that photo: only when the file is more than an hour old and its photo is there. A Diagnose that only reports leaves them: delete them yourself, or run one that converts. In a temp folder that you
named they are only reported: delete them yourself. A preset's report (below) lists what was removed, and what was set aside
(`WARNING: Set aside ...`: a file another exiftool left beside a photo, which may be its only whole copy).

In a folder whose path has a `%`, the tags go through a temporary container, as in compress: a file whose IPTC was edited
without updating its `IPTCDigest` (exiftool: "IPTCDigest is not current") is refused there (`FAILED: metadata not
carried: the tags cannot be read (...)`); `exiftool -IPTCDigest=new <file>` brings the digest up to date.
Each converted file gets one new `xmpMM:History` entry (`Action=converted`,
`SoftwareAgent=tiff-workflow <version> (<link>)`,
`Parameters=convert_tiff: 16-bit padded -> 8-bit ZIP (pixel-identical)`), after the entries it
already had; if it cannot be written, the original is kept. See it with
`exiftool -struct -XMP-xmpMM:History file.tif`.
Think twice inside an export tree that another tool reads (jxl-photo encodes
`_EXPORT\TIFF16`): the backup folder sits next to the files -- exclude `OLD_PADDED` there.

Workflow 7 uses the same verdict cache as the preset (below): a file already checked and
unchanged since is not checked again. Running the preset first and converting from the menu
afterwards therefore only re-reads the padded files, for the conversion itself.

**As a preset.** Workflow 7 is journalled like the others, so it can be repeated (menu 2)
or saved as a preset (menu 5) and run with `--run-preset`. A repeat or preset re-scans the
saved folder(s) with the saved answers. The report -- counts plus the full path of every
padded file and of every file that could not be checked -- is printed and written to
`Logs\convert_tiff\diagnose_<timestamp>.log` under the current folder. Exit code `0` ran,
`1` a folder is gone, the run was cancelled or a file could not be checked. `--dry-run`
only counts the files and never converts.

Workflow 7 asks one more question for this: **"Repeat/preset: also convert the padded files
it finds?"** (default no, label `[report only]`). Answered yes (label `[converts padded]`), the
repeat or preset runs the same conversion as the menu right after the check, unattended
too: every page of every file proven first, the original kept in `OLD_PADDED/`. The report adds `Converted to 8-bit now: N of M`,
and what the sweep before the conversion removed or set aside beside the photos (since 3.4.0-dev25). A preset saved by
an earlier version has no answer and only reports.

Diagnose remembers each verdict (real 16-bit, padded, partly padded, not 16-bit) with the file's size
and modification time in `.convert_tiff_diagnose_cache.json` next to the config, so the
next run checks only new or changed files and still reports the cached padded ones. The
cache is written every 30 seconds while the run goes and once more when it ends or is
stopped with Ctrl+C, so an interrupted run keeps what it already checked. Errors are never
remembered, nor are padded files that cannot be converted. What a version before 3.4.0-dev22 remembered is
checked again, once: it had looked at the first page only. The cache only saves time: the conversion checks each file itself. `DIAGNOSE_CACHE = False` at the top of `tiff_workflow/wizard.py` (or in the
settings file, menu 6) turns it off. A hand-edited preset may list several folders in `"roots"`.

### Generate Thumbnails (option 8)

Create sRGB thumbnails from TIFFs. Can be used standalone or as part of the compression workflow.

**First:** the input directory, then whether to remove existing thumbnails instead of
creating them. **The review screen's rows:**
- Thumbnail size (32-4096 px, default: 256)
- JPEG quality (1-100, default: 85)
- Format: jpg, png, or tif (default: jpg)
- Page: `0` (first) or `all`
- Output folder (empty = next to each TIFF)
- Recursive processing, and then the excluded folder names
- Workers

Removing has two rows: the output folder and recursive. A dry run is the screen's `d`.
Size, quality and format are checked when you type them -- a value out of range is said and
not kept, so the backend never refuses the run.

**Output:** `filename_thumb.jpg` next to each TIFF (or in specified output folder)

**Thumbnail format:**
- Converted to sRGB
- ICC profile stripped
- Aspect ratio preserved (only downscales)
- First page only for multi-page TIFFs

---

## Manifest System (main menu option 3)

Run the Compress workflow (modes 0-9) over many folders in one pass, driven by a
CSV edited in Excel.

**Generate:** start workflow [1] (Compress TIFFs), pick mode and folder, and answer
"yes" when asked to generate a manifest instead of running. The CSV is saved to
`manifests/manifest_<timestamp>.csv`:

- Modes 0/1 (non-recursive): one row per folder containing TIFFs.
- Modes 2-9 (recursive): a single row for the root folder.
- Mode 2 pre-fills `Destination` with `<root>/ZIP_flat`.

**Format:**

```csv
Source,Destination,Mode
F:\2025\Tokyo\TIFF,F:\2025\Tokyo\ZIP_flat,2
# F:\2025\Osaka\TIFF,F:\2025\Osaka\TIFF,3
```

- Written as UTF-8 **with BOM** so Excel detects the encoding. A manifest re-saved
  by Excel in ANSI is refused, not guessed (paths drive a tool that can delete
  sources in mode 8).
- A relative `Source` or `Destination` is read from the folder the CSV is in, as in jxl-photo, and
  the run says which ones and the path each became (since 3.4.0-dev18; until then it was read from
  the folder the wizard was started in). Repeat last and a manifest preset read it the same way,
  whoever starts them. `..` refuses the whole manifest, and so does `D:photos` (a drive letter
  without the `\`).
- Rows starting with `#` are skipped. An empty `Destination` falls back to `Source`.
- A **mode 2** row whose `Destination` is empty or is its `Source` (also by another path: a
  junction, a `subst` letter) refuses the whole manifest, with the row's number (`Manifest row 2
  (...)`: the first row after the header is row 1, as in jxl-photo): it would recompress every
  TIFF of that folder in place with no backup. Give the row another Destination, or mode 9.
  jxl-photo accepts such a row in a TIFF -> JXL manifest, so a CSV shared by the two can run there
  and be refused here. The messages printed right before a run count `entry N` instead: the rows
  that were loaded, without the `#` ones.
  Until 3.4.0-dev17 it ran after a "Note". A row without a Mode cell that the run's default makes
  mode 2 is refused the same way before anything runs; a manifest preset reads the CSV again, so
  it is refused too.
- An empty `Mode` cell inherits a default mode asked once per run.
- `Mode` accepts Excel floats (`7.0` → 7) but refuses fractions, text, and values
  outside 0-9 — any invalid row refuses the whole manifest.
- Only mode **2** honors the `Destination` column; other modes compute their own
  outputs (a warning lists ignored Destinations).
- A manifest is guaranteed to work with the version that generated it. Regenerate
  after upgrading.

**Run:** main menu [3] lists manifests (newest first), shows a preview table, asks
for workers/staging/dry-run (and the duplicate policy when mode 2 is present), then
executes **one child process per entry**. A failed entry does not stop the rest;
the end-of-run summary lists every entry's state and is written to
`Logs/convert_tiff/manifest_<timestamp>.log`.

**Safety guards (fail closed):**

- Paths containing `..` refuse the whole manifest.
- Duplicate or nested Source folders warn and require confirmation (default: no).
- Mode 2/4/5 entries are scanned for cross-entry output collisions before anything
  runs; a conflict aborts the run.
- Missing Source folders refuse the run.
- Mode-8 entries (delete sources) require an explicit confirmation once, before any
  entry starts; `--delete-source` is passed only to mode-8 entries, and never in a
  dry run.

**Repeat:** main menu [2] ("Repeat last workflow") re-reads the manifest CSV through
the same loader guards and re-executes it — it never replays stored command lines,
so edits to the CSV between runs are honored. The run's answers (Safe mode, exclusions,
worker cap, duplicate policy, the default mode for rows without a Mode cell) travel
with the journal, so a repeat runs with exactly the settings of the original run. A
journal saved by an older version without those settings is refused: run the manifest
once more from menu [3], then repeat it.

---

## Presets (menu 5)

"Repeat last workflow" only ever remembers **one** run. Presets are named snapshots of
that journal, so several recurring jobs (a nightly manifest sync, a per-shoot
compression) can coexist instead of overwriting each other:

```
--- Presets ---
  1. nightly-zip
     Compress TIFFs -- mode 9 -- D:\Fotos  (saved 2026-10-10 03:00)
  2. fuji-copy
     Fuji: Copy EXIF -- pattern 'S5pro' under E:\Fuji (12 folders)  (saved 2026-10-10 03:00)
[number] run | [S] save last workflow as preset | [D] delete | [B] back
```

- **`[S]`** snapshots whatever ran last (including a manifest run) under a name you
  choose, so it stops being affected by later runs. A manifest preset re-reads the CSV
  on every run, exactly like "Repeat last workflow".
- **`[number]`** runs a preset. It goes through the same questions as
  "Repeat last workflow" (`Run it now?`, the mode-8 warning), because it is the same
  runner — the two cannot drift apart.
- A workflow that deletes sources keeps `[DELETES SOURCES]` in its label. A mode-8 preset
  allowed to run unattended says `[REPLACES IN PLACE]` instead: its label follows its lines.
- Presets live in the same `~/.convert_tiff_config.json` as the rest of the settings.
- A preset runs the backends next to the wizard that starts it, not the ones of the
  folder it was saved from: it keeps working after the toolkit is moved or updated
  into another folder.
- A preset keeps each step as the backend's name and its arguments
  (`["compress", "--mode", "9", ...]`), and the wizard reads them back with the backend's
  own reader before anything runs: what it deletes is what the backend will do.
- A preset or "Repeat last workflow" saved by v3.0.0 or earlier holds the command line of
  then (`python ...\compress_tiff_zip.py -Mode 9 ...`, or for v2.x a PowerShell one). It is
  no longer run: it stays in the list, and choosing it says `Saved workflow cannot be
  replayed` and runs nothing. Run the workflow once more from the menu and save it again
  ([command_line.md](command_line.md)). A manifest preset keeps the Advanced answers by name;
  one saved by v3.0.0 (`MagickTimeout`, ...) is refused the same way.

### Running a preset unattended (Task Scheduler)

```powershell
python convert_tiff.py --list-presets                    # names + what each one does
python convert_tiff.py --run-preset nightly-zip          # runs it, no menu, no prompts
python convert_tiff.py --run-preset nightly-zip --dry-run
```

`--run-preset` runs once and exits. It never waits on stdin (the backends are started with
a closed stdin), so a prompt left on the path is a refusal, not a hang.

| | |
|---|---|
| **Dry-run** | off unless you pass `--dry-run`. It is **never** inherited from the stored run |
| **Exit code** | `0` ran (or nothing to do), `1` failed or refused, `2` no such preset (available names are printed) |

- A preset that deletes or replaces sources (`--delete-source` in any spelling the backends
  bind -- any case, an abbreviation such as `-DeleteS`, `--delete-source` -- compress
  mode 8, or a manifest with a mode-8 row) is **refused** unattended (exit 1) unless you
  pass `--dry-run`: the confirmation cannot be given without a console. Run those from the
  menu. **Since v3.3 one exception:** a compress mode-8 preset WITHOUT `--delete-source` runs
  unattended when it was saved with an explicit yes to `Allow this preset to run unattended
  (--run-preset)? It replaces each TIFF in place, with no backup.` (default No; asked when a
  mode-8 workflow is saved as a preset, and for an existing preset by `[U]` in menu 5, which
  also takes the yes back). Mode 8 replaces each TIFF only with a file proven pixel-identical,
  staged and swapped by one rename. Answering yes takes `--delete-source` out of the preset (a
  `.tiff` source then stays next to its `.tif`, from the menu too), and its label then ends in
  `[REPLACES IN PLACE]`: `--delete-source` is refused unattended whatever the preset says. A
  No later (`[U]`) puts `--delete-source` back exactly as it was saved. `[U]` on a manifest
  preset says it cannot be allowed. The answer is stored as `"unattended_replace": true` (exactly
  `true`: a hand-edited `"yes"` is no yes); `--list-presets` marks such a preset `[runs
  unattended: replaces in place]`; Repeat last never carries it.
- There is no `--overwrite`: the stored command already carries `--overwrite` if the
  wizard asked for it, and an override has no clear meaning for the backends. A preset
  runs exactly as it was saved.
- A Fuji preset (workflows 2/3/4) **redoes the AutoFind** on every run, so sessions
  added since it was saved are included. A journal saved by an older version replays
  the folders it saved and says so.
- `--dry-run` without `--run-preset` is an error (exit 2) rather than silently ignored:
  a stray flag must never turn a requested simulation into a real run.

### Scheduling on Windows (Task Scheduler)

One line — it works the same in `cmd` and in PowerShell (a `^` line continuation does
**not** work in PowerShell; keep it on one line):

```text
schtasks /Create /TN "tiff-workflow nightly" /SC DAILY /ST 03:00 /RL LIMITED /TR "cmd /k cd /d C:\Users\You\Documents\GitHub\tiff-workflow && python convert_tiff.py --run-preset nightly-zip"
```

`cmd /k` keeps the window open when the run ends, so a failure is in front of you the
next morning instead of buried in a log. The `cd /d` matters: the backends write their
logs to `Logs\` of the **current directory**, so the run must start in the
folder where the scripts live. Or use the task editor (*Create Task -> Actions -> New ->
Start a program*):

- **Program/script:** `cmd`
- **Add arguments:** `/k python convert_tiff.py --run-preset "nightly-zip"` — quote a
  name that contains spaces
- **Start in:** the folder where `convert_tiff.py` lives (same reason as `cd /d`).

### Several presets in one scheduled run (a `.cmd` file)

One scheduled task can run any number of presets, in order. Save this as
`run_scheduled_presets.cmd` in the folder where `convert_tiff.py` lives:

```bat
@echo off
rem One block per preset, in the order they must run.
cd /d "%~dp0"

echo === %date% %time%  nightly-zip
python convert_tiff.py --run-preset "nightly-zip"
echo === exit code %errorlevel%

echo === %date% %time%  fuji-copy
python convert_tiff.py --run-preset "fuji-copy"
echo === exit code %errorlevel%

rem python convert_tiff.py --run-preset "backup-zip"
echo === %date% %time%  done
```

- The `echo === exit code %errorlevel%` lines are the morning report: `0` ran, `1`
  failed or refused, `2` no such preset.
- Each line runs even if the one before failed. Join lines with `&&` only if a failure
  must stop everything after it.
- `rem` disables a line without deleting it.
- Do not list presets that delete sources: they are refused unattended (exit 1) and only
  clutter the log. A mode-8 preset allowed with `[U]` (`[REPLACES IN PLACE]`) runs.

Then point one task at the batch file:

```text
schtasks /Create /TN "tiff-workflow" /SC WEEKLY /D SAT /ST 23:30 /RL LIMITED /TR "cmd /k C:\Users\You\Documents\GitHub\tiff-workflow\run_scheduled_presets.cmd"
```

---

## AutoFind

Recursively scans a root folder for sessions matching the chosen pattern. Shows a table with session name, TIFF count, and truncated path. Prompts for confirmation before processing.

Excluded from scan: `Logs`, `logs`, `converted_zip`, `ZIP`, `_EXPORT`, `OLD_TIFFs`, `OLD_PADDED` folders.

A long AutoFind folder list is passed to the backend through a temporary `--input-dir-file` when it would exceed the command-line limit; journals and presets still record the folders themselves.

---

## Persistent Config

Config saved to `~/.convert_tiff_config.json`:
- `last_input_dir` -- last used folder
- `last_workers` -- last worker count
- `last_staging` -- last staging folder
- `last_pattern` -- last AutoFind pattern
- `last_mode` -- last mode selected
- `last_origin` -- last workflow used
- `last_manifest_path` -- last manifest CSV run (repeat re-reads it via the loader)
- `last_manifest_workflow` / `last_manifest_default_mode` -- the answers of that manifest
  run (Safe mode, exclusions, cap, duplicate policy, default mode), so a repeat or preset
  re-runs it with the same rules
- `last_autofind` -- root and patterns of the last Fuji run (2/3/4); a repeat/preset
  searches again, so sessions added since are included
- `last_diagnose` -- folders and answers of the last Diagnose run (7); a repeat/preset
  re-scans and reports only
- `presets` -- named snapshots of the journal above (menu 5 and `--run-preset`)
- `last_exclude_folders` -- last `--exclude-folders` list. The wizard asks once per workflow and
  offers this as the default; a fresh install defaults to nothing excluded
- `last_include_folders` -- the same for compress's `--include-folders`; a fresh install takes
  every folder
- `check_for_updates` -- `true` (default) lets the main menu look for a new release (see
  [New-release notice](#new-release-notice)); set it to `false` to turn that off
- `update_checked_on` / `update_latest_seen` -- the day GitHub last answered and the tag it
  answered; written by the check itself, nothing to edit

The wizard's defaults for Safe mode, LZW, thumbnails and duplicate names are read from the
backends' own defaults (the `PARAMS` table at the top of each backend) — edit them there, or
change them without editing a file in the [settings file](#script-settings-main-menu-6) below.

The wizard's own workflows that run ImageMagick in parallel (Diagnose, the padded-8-bit
compress, Delete OLD_TIFFs) are capped by memory instead of by the worker count alone. Two
settings at the top of `tiff_workflow/wizard.py` (or in the settings file, menu 6) control it:

- `WORKER_MEMORY_FRACTION` (default `0.8`) — the run may use at most this share of the
  available memory; `0` disables the cap.
- `WORKER_MEMORY_LIMIT` (default `"both"`) — which reading to budget from: `"both"` (the
  smaller of what the system can still commit and the physical RAM still free), `"commit"`
  or `"physical"`.

The peak of one worker is estimated from the largest image of the batch: a `magick compare`
holds ~68 bytes per pixel — 5.4 GB on an 84 MP scan. The estimate is printed before the pool
starts (`Memory: ~N GB per worker | N GB available | workers N`), with a warning whenever
the count is reduced. An image whose size cannot be read counts as 150 MP, so an unknown
size never shrinks the estimate.

**The padded conversion and Diagnose budget per file instead.** A film-scan library mixes 30 MP photos with the odd
200 MP scan, and sizing every worker for the largest one cut the workers on a machine with
plenty of free RAM. They keep the workers you asked for and give the run a memory
budget (available memory x `WORKER_MEMORY_FRACTION`); each file reserves its own estimate
before it starts, so typical files run side by side and a huge scan waits until there is
room -- alone, if it needs more than the whole budget. The line printed before the conversion
says the budget and what the typical and the largest file need. Diagnose reserves memory only for the few pages it
gives to ImageMagick: reading the samples itself takes none to speak of.

---

## Script settings (main menu 6)

The settings at the top of the scripts -- folder names, timeouts, thumbnail defaults -- can be
changed **without editing a `.py`**: they live in one JSON file, read by this wizard
and by the three backends, and menu **[6]** edits it. In a backend, the settings are the
defaults of the `PARAMS = (P("name", "kind", default, ...), ...)` table at the top of the file
(`tiff_workflow/compress_tiff_zip.py` and the other two; the wizard's own at the top of
`tiff_workflow/wizard.py`).

```json
{
  "compress_tiff_zip":   { "zip_subfolder_name": "ZIPPED", "thumb_quality": 90, "magick_timeout": 120 },
  "copy_exif":           { "magick_timeout": 120 },
  "generate_thumbnails": { "size": 128, "format": "png" },
  "convert_tiff":        { "CONVERT_TIMEOUT_S": 120, "DIAGNOSE_CACHE": false }
}
```

**Where the file is** (first that applies): the path in the environment variable
`TIFFWORKFLOW_SETTINGS` (**set but empty = no overlay at all**), else
`.tiff_workflow_settings.json` next to `convert_tiff.py` if it is there, else the same name in the
user profile (`%USERPROFILE%`). Menu 6 shows which one it is using. `copy_exif` is the section
of `copy_exif_to_tiff.py`. Since v3.1 a name is the one of the code and of the option
(`zip_subfolder_name`, `--zip-subfolder-name`); a name written for v3.0.0 or earlier
(`ZipSubfolderName`) is ignored with a warning -- [command_line.md](command_line.md) has every one.

**What it can change** -- only the names in each script's `OVERLAY_SPECS` table (the
`OVERLAY_SPECS = {...}` table right below `PARAMS` at the top of each backend), each with a
type and range:

| Section | Names |
|---|---|
| `compress_tiff_zip` | `zip_suffix`, `zip_subfolder_name`, `export_marker`, `export_zip_subfolder`, `export_tiff_subfolder` (folder/file names), `cap_workers` (0-64), `magick_timeout`, `thumb_size` (whole numbers >= 1), `thumb_quality` (1-100), `thumb_format` (name), `srgb_profile` (path or `null`), `worker_memory_fraction` (0-2), `recompress_min_saving` (0-50), `zip_predictor` (`on`, `auto`), `zip_level` (1-9) |
| `copy_exif` | `magick_timeout`, `worker_memory_fraction`, `zip_level` (1-9) |
| `generate_thumbnails` | `size` (32-4096), `quality`, `format`, `srgb_profile` |
| `convert_tiff` | `WORKER_MEMORY_FRACTION`, `WORKER_MEMORY_LIMIT` (`both`, `commit`, `physical`), `PADDED_ZIP_LEVEL` (1-9: the Deflate level of the padded 16 -> 8-bit conversion), `DIAGNOSE_CACHE`, `CONVERT_TIMEOUT_S`, `COMPARE_TIMEOUT_S`, `TIMEOUT_S_PER_MB` |

**What it can never change:** anything that deletes, overwrites or is chosen per run -- `mode`,
the input/output/staging folders, `workers`, `dry_run`, `safe_mode`, `skip_lzw_as_compressed`,
`overwrite`, `delete_source`, `duplicate_action`, `force_parallel`/`force_sequential`,
`restore_stranded`, the thumbnail on/off switches, `fail_on_warn`, `exclude_folders`,
`include_folders`, `recompress_zip`. A name that is not in a script's table is ignored with a
warning.

A folder name in the file can never turn a copy mode into an in-place replace either: when an
overlay `zip_suffix`, `zip_subfolder_name` or `Export*` name makes an output resolve onto its own
source, compress refuses that file (round 28).

**It never stops a run.** A file that cannot be read (bad JSON -- strict JSON in UTF-8 for the
wizard and every backend alike: no comments, trailing commas, single quotes, `0x10` or `010` --
the root is not an object), an
unknown name, a value of the wrong type or range, or an `srgb_profile` that does not exist
changes nothing -- the script keeps its own
value and says so: `WARNING: settings overlay: ...` on the console and in the script's log,
which also names the file and the settings it did change (`Script settings overlay: <file>: N
value(s): ...`). **A `-Param` on the command line always beats the file**, and so does anything
the wizard passes for the run.

**Menu 6** lists a script's settings with the value written in the script, the value from the
file (`-` when it has none) and a one-line help; pick a number, type a value (`-` = back to the
script's value, `0` = back). The value is checked as the scripts will check it; the file is
written whole through a temp file and `os.replace` in its own folder, keeping every section and
key it does not know. A file that exists and cannot be parsed is **not touched**: the menu
says why and stops. A change to a script applies to its next run; a change to the `convert_tiff`
section applies the next time the wizard starts. The folder names are also what discovery skips
as this toolkit's own output (`ZIP`, `_EXPORT`, ...), so a changed name counts at once.

---

## CLI Flags (all optional)

```powershell
python convert_tiff.py                    # Interactive wizard
python convert_tiff.py --help             # Show help
python convert_tiff.py --list-presets     # List saved presets and exit
python convert_tiff.py --run-preset NAME  # Run a preset unattended and exit
python convert_tiff.py --run-preset NAME --dry-run
python convert_tiff.py --version          # Print the release (tiff-workflow 3.1.0) and exit
python convert_tiff.py compress ...       # A backend: also copy-exif, thumbnails
python convert_tiff.py compress --help    # Its options
```

No CLI flags are required -- the wizard is fully interactive. `--run-preset` and
`--list-presets` are for Task Scheduler/cron: see
[Presets (menu 5)](#presets-menu-5). `--version` prints before any config, menu, dependency
check or network access. `convert_tiff.py compress|copy-exif|thumbnails ...` runs that
backend, without loading the wizard, with the command line of v3.1
([command_line.md](command_line.md)).

The release is also in the main menu's title, on the first line of the logs the wizard
writes (`Logs/convert_tiff/`), and on the first line of every backend's log.

---

## New-release notice

When the main menu opens, the wizard looks once a day for a newer release of the project on
GitHub and, if there is one, adds a line and a **[U]** entry that opens the release page:

```
A new release is out: v3.1.0 (this copy is 3.0.0) -- [U] in the menu opens its page.
```

- It is **one anonymous request** to `api.github.com` (`releases/latest`; a generic
  `User-Agent: tiff-workflow-update-check`, no token, nothing else sent), made in a
  background thread with a 3-second timeout; the menu waits at most half a second. No
  network, a timeout or a rate limit are silent, and the day is only counted once GitHub
  answered, so the next run asks again.
- The Windows program (`tiff-workflow-exe`) follows its own releases; the scripts follow
  `tiff-workflow`. A re-packaged build of the same release (`-exe2`) is not news.
- Menu **[4] Check dependencies again** asks GitHub too, right then.
- `--run-preset`, `--list-presets` and `--version` never ask, so a scheduled run does not
  touch the network.
- **To turn it off:** `"check_for_updates": false` in `~/.convert_tiff_config.json`, or set
  the environment variable `TIFFWORKFLOW_NO_UPDATE_CHECK` to any non-empty value.

---

## Output

The wizard runs each backend as a subprocess -- the same Python, `convert_tiff.py compress`, `copy-exif` or `thumbnails` -- and streams its output with color coding:
- `[OK]` lines -- green
- `[ERROR]` lines -- red
- `[WARNING]` / `[WARN]` lines -- yellow
- `[DRY` / `DRY` lines -- blue

---

## Error Handling

- Folder not found: stops with error message
- No matching folders (AutoFind): stops with "No matching folders found"
- Mode 8 delete confirmation: requires explicit `y` to proceed
- Keyboard interrupt: exits cleanly
- Ctrl+C while a backend runs (since 3.4.0-dev9): the backend gets the same Ctrl+C and puts
  things back -- originals to their places, its temporary and staged files removed. The wizard
  says `Stopping: the backend is putting things back - Ctrl+C again to stop it now`, keeps
  printing what the backend says and waits for it to end. A second Ctrl+C stops it (and the
  ImageMagick / ExifTool it started) at once; so do `BACKEND_STOP_GRACE_S` seconds (60, a
  constant at the top of `tiff_workflow/wizard.py`, not in the settings menu) without an end. Until then the backend was
  stopped at once and its clean-up never ran. Either way the step counts as interrupted: the
  next step of a two-step workflow does not start. Use Ctrl+C, not Ctrl+Break: Ctrl+Break ends the
  wizard and the backend at once, without the clean-up

---

## Requirements

```
ImageMagick 7    https://imagemagick.org/script/download.php
exiftool         https://exiftool.org
Python 3.9+      https://www.python.org
Rich (optional)  pip install rich
```

Both `magick.exe` and `exiftool.exe` must be on your PATH. Without Rich the wizard uses a
plain-text UI; the backends themselves use only Python's standard library.

### Verify
```powershell
magick --version    # ImageMagick 7.x.x
exiftool -ver       # 13.xx
python --version    # Python 3.9+
```
