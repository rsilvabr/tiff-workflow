# copy-exif (`tiff_workflow/copy_exif_to_tiff.py`) -- TIFF Metadata Restoration

Copy EXIF metadata from JPEG to TIFF. Used in Fuji S3/S5 Pro workflows where Hyper Utility exports TIFFs without camera metadata.

**Status:** Implemented. It runs as `python convert_tiff.py copy-exif ...`, or from the wizard.

---

## Script

One module, **`tiff_workflow/copy_exif_to_tiff.py`**, run as `python convert_tiff.py copy-exif ...` or from the wizard.
It works on several TIFFs at once by default (`--workers`), on any machine; `--workers 1` runs
one at a time.

Until v2.9.1 there were two PowerShell scripts, `copy_exif_to_TIFF_ps5.ps1` (sequential) and
`copy_exif_to_TIFF_ps7.ps1` (parallel); that edition is described in
[powershell_edition.md](powershell_edition.md). v3.0.0 kept the `.ps1` command line; v3.1
writes it the usual Python way (`--input-dir X --compress-zip`).

---

## Use Case

Fuji S3 Pro / S5 Pro workflow with Hyper Utility:

1. Shoot RAW + JPEG simultaneously (JPEG contains full EXIF: camera model, lens, date, GPS, etc.)
2. Export TIFF from Hyper Utility (TIFFs come **without** EXIF metadata)
3. Run Copy EXIF script -- JPEG EXIF is extracted and written to matching TIFF
4. TIFFs now have proper metadata for Lightroom, Capture One, exiftool, etc.

**Run copy-exif before you first look at the TIFFs in Capture One.** Capture One takes the date of the shot when it first sees a file. A TIFF that it saw without EXIF keeps the
wrong date (the day Hyper Utility wrote it) in Capture One's own settings, also after copy-exif has put the right one into the file, and Capture One writes it into every export: 33 of 33
such exports had it. If you were there first, reload the metadata of those TIFFs in Capture One before you export, and look at the date of one export. That the reloading mends it is expected, not
tried by us.

---

## Input Requirements

- Folder with `.tif`/`.tiff` files and matching `.jpg`/`.jpeg` files; the `.RAF` beside a TIFF
  is used as the fallback when there is no JPEG (see [Pairing](#pairing))
- Filenames should match between JPEG and TIFF (e.g. `DSC_0001.jpg` and `DSC_0001.tif`)
- EXIF data must be present in the JPEG (or RAF) files

---

## CLI Parameters

```powershell
# Basic usage
python convert_tiff.py copy-exif --input-dir .

# With worker count
python convert_tiff.py copy-exif --input-dir . --workers 12

# One TIFF at a time
python convert_tiff.py copy-exif --input-dir . --workers 1

# Dry-run
python convert_tiff.py copy-exif --input-dir . --dry-run

# Skip TIFFs that already carry camera EXIF (default: overwrite existing EXIF)
python convert_tiff.py copy-exif --input-dir . --skip-if-tiff-has-exif

# Compress TIFF to ZIP after copying EXIF
python convert_tiff.py copy-exif --input-dir . --compress-zip

# Overwrite existing output
python convert_tiff.py copy-exif --input-dir . --overwrite
```

An option is written in full, in lower case, its value after it; a yes/no is `--x` /
`--no-x`. The same line runs as `python convert_tiff.py copy-exif ...`, and `--help` lists
every option. A command line that cannot run as written (an unknown or abbreviated name,
a value out of range, a line of v3.0.0) ends the run with **exit code 2** before anything
is touched; [command_line.md](command_line.md) translates a line of v3.0.0.

---

## Parameters

The defaults below are the `PARAMS` table at the top of `tiff_workflow/copy_exif_to_tiff.py`.

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `--input-dir` | string | `""` | Folder containing JPEG and TIFF pairs. Empty = the current folder |
| `--input-dir-file` | string | `""` | UTF-8 text file with one input folder per line, used instead of `--input-dir` (not together). The wizard switches to it automatically when the folder list would exceed the Windows command-line limit. |
| `--output-dir` | string | `""` | Output folder for processed TIFFs. **If set and different from source folder, the original TIFF is preserved**: the TIFF with its EXIF is written there |
| `--workers` | int | `16` | TIFFs processed at once (1-64). `1` = one at a time |
| `--zip-level` | int | `7` | With `--compress-zip`: the Deflate level 1-9 (lower = faster, a little larger; the pixels are the same). Settings file: `zip_level` |
| `--worker-memory-fraction` | double | `0.8` | Cap parallel workers so their ImageMagick compares fit in this share of the memory still free (0 = no cap; with `--workers 1` there is nothing to cap) |
| `--dry-run` | switch | off | Show what would be copied, don't modify anything. No folder is created either, `--output-dir` included. A TIFF the real run would refuse because of its destination is the same ERROR here, exit 1 (since 3.4.0-dev17; since 3.4.0-dev18 also an `--output-dir` or staging folder that cannot be made because a file has its name and, with `--overwrite`, a folder with the TIFF's name there or a file another program holds open). What only a write can show, such as a missing permission, is not seen |
| `--skip-if-tiff-has-exif` | switch | off | Skip TIFFs that already carry camera EXIF (an Exif IFD: exposure, aperture, dates). The basic tags every TIFF has -- size, resolution, orientation, and the Make/Model some converters write -- do not count. Before v2.7.1 they did, and the option skipped every TIFF |
| `--compress-zip` | switch | off | Compress TIFF to ZIP after copying EXIF |
| `--overwrite` | switch | off | Overwrite existing TIFFs |

**Memory and `--workers`.** The `--compress-zip` flow proves the staged ZIP is
pixel-identical to the TIFF it replaces with a `magick compare`, which holds ~68 bytes per
pixel -- measured at **5.35 GiB on an 84 MP scan** -- and up to `--workers` of those ran at
once with no memory limit. Before the workers of a group start, the run reads the largest TIFF
of the group; if fewer workers than requested fit in `--worker-memory-fraction` of the free
memory, it logs `Memory: ~N GB per worker | N GB available | workers N` and
`Workers reduced from N to M`, and runs at M. A size that cannot be read counts as 150 MP
(never shrinks the estimate); if the available memory cannot be read, the count is left
alone. `--dry-run` skips the cap entirely (nothing runs).

---

## How It Works

1. Scan input folder for TIFF files
2. For each TIFF, find the matching JPEG or RAF (see Pairing below)
3. **A TIFF whose EXIF, GPS or Interoperability directory exiftool would read as page 0's is left
   alone** (since 3.4.0): one on a later page (a thumbnail or preview page), or inside a
   SubIFD. exiftool reads such a directory under page 0's names and writes the camera's tags into it
   too: before 3.4.0 the line said `OK` and that page's own EXIF (or GPS) was overwritten in place
   ([known_issues.md](known_issues.md)). Now nothing is written, with `--compress-zip` and
   `--output-dir` too, and the line says why: `SKIP (EXIF not copied - page 1 has its own EXIF
   directory (tag 34665), which exiftool would write the camera's tags into too) | <name>` (also
   `... GPS directory (tag 34853)`, `... Interoperability directory (tag 40965)`, `page 0 has a SubIFD
   with its own EXIF directory`, `page 0 has a SubIFD inside a SubIFD`, `page 0 has a SubIFD that
   cannot be read`). Exit code 0. It is asked before Safe Mode, so `--dry-run` says the same, and
   such a file is not listed as multi-page. No camera or scanner file known here has this shape
   (none of 160 test TIFFs; a Hyper Utility TIFF has none)
4. Read the EXIF of both files and decide, tag by tag, what is copied and what stays the TIFF's
   ([below](#what-is-copied-and-what-stays-the-tiffs)); exiftool then writes it. Decided before anything is written, so `--dry-run`
   says it too
5. **ExifTool writes a new file, never the photo** (since 3.4.1): the TIFF with the EXIF, under a temporary name beside the photo
   (`<name>.<8 hex>_<12 hex>.tif`), or beside its destination with `--output-dir`. That file is then **compared with the photo and the JPEG**, by a
   reader of this program's own: the stored picture of every page, byte for byte; every tag of every page that is not copied here,
   byte for byte; and every value that was copied. The picture is not decoded: a damaged strip stays what it was. Something of the TIFF's own
   differs: `ERROR (exiftool changed what is the TIFF's own: ... - the photo is as it was)`. Something of the JPEG did not arrive: it is named in a `WARN`.
   Where only an XMP or IPTC is in the way, the EXIF comes all the same, without it ([below](#iptc-and-xmp)).
   A TIFF with SubIFDs is not checked, so it is left alone: `ERROR (page 0 holds SubIFDs: not checked, so nothing is written)`
6. **If `--output-dir` is another folder than the photo's**, the new file takes its name there and the photo is only read (a read-only one too).
   Since 3.4.0-dev9 the copy (and its ZIP with `--compress-zip`) takes its name only where the
   run saw nothing: a file another program -- or another copy-exif run into the same
   `--output-dir` -- saved under that name while the run worked stays as it is, and the TIFF is
   `ERROR (the destination appeared during the run - not replaced) | <name> | <path>` (exit 1;
   a next run skips it as `SKIP (exists in OutputDir)`: move the other file away first, or use
   another `--output-dir`). `--overwrite` replaces only what was there
   when the run looked -- that file: another photo saved there since (a different size or date)
   stays, `ERROR (the destination changed during the run - not replaced) | <name> | <path>`
   (since 3.4.0-dev16). An `--output-dir` (or staging folder) that cannot be made -- a FILE of
   that name -- is `ERROR (cannot create the output folder) | <name> | <reason>` for each TIFF of
   its folder, and the run goes on (since 3.4.0-dev16; until then `FATAL`). A file there that cannot be read (access denied, a share that dropped)
   is never taken for an empty place, also with `--overwrite`: `ERROR (the destination cannot be
   read - nothing written) | <name> | <path>`, as in compress.
   "Different from the source folder" is asked of the system, not only of the text (since
   3.4.0-dev17): an `--output-dir` that is the TIFF's own folder named another way -- a junction,
   a `subst` letter, a mapped drive and its UNC name -- made the "copy" land over the TIFF itself
   with `--overwrite`. Now, with and without `--overwrite` and `--compress-zip`, the TIFF is left
   as it is and the line is `ERROR (the output is this file by another path - refused) | <name> |
   <path>` (exit 1); when the system cannot tell, `ERROR (cannot tell whether the output is this
   file by another path - refused)`. A file of that name in the output folder that is a HARD LINK of
   the TIFF is the TIFF too, and is refused the same way.
   An `--output-dir` that is one of the input folders, with `--overwrite` (since 3.4.0-dev17): a
   TIFF whose name is taken there by another photo of the run is `ERROR (would replace another
   source file of this run - refused) | <name> | <path>` (exit 1), as in compress; until then that
   photo was replaced and lost ([known_issues.md](known_issues.md)). Without `--overwrite` it is
   `SKIP (exists in OutputDir)`, as always. `--dry-run` prints these refusals too, with the same
   exit code
7. **Otherwise the new file replaces the photo**, in one step (a rename) and without a backup: at every moment the photo's name holds the
   whole old file or the whole new one, with the photo's date. Only while the photo is still the file that was read (size, date and the number
   Windows gives a file):
   - saved again meanwhile: `ERROR (the TIFF changed while its EXIF was being written - left as it is)`, the edit stays. A program that writes into
     the file itself and puts the date back is not seen: do not edit the TIFFs while a run works on them;
   - deleted or moved away meanwhile: `ERROR (the TIFF is gone - the copy with its EXIF was kept) | <name> | <path>`: that copy may be the only one
     (`... was kept, not checked` when the photo went before the comparison of step 5 was through);
   - **open in another program** (an image viewer too, also one that would allow deleting it, or that only looks at its attributes): the run waits 1.5 seconds, then
     `ERROR (exiftool EXIF) | <name> | it is open in another program`; the photo is as it was. Close the program and run again. `--dry-run` says it too.
     (Before 3.4.1 it went through on a local disk; on a network share it could leave only `<photo>_exiftool_tmp`: [known_issues.md](known_issues.md));
   - read-only: `ERROR (exiftool EXIF) | <name> | it is read-only`, nothing is written
8. If `--compress-zip` is set, compress the TIFF (with EXIF) to ZIP format; the ZIP replaces the
   TIFF only after it is proven pixel-identical to it. Since 3.4.0-dev1, also only while the TIFF
   is still the file the ZIP was made from (asked as in step 7): a TIFF saved again meanwhile stays
   (`ERROR (the TIFF changed while it was being compressed - left as it is)`), and the ZIP of a
   TIFF that vanished is kept in the staging folder, named in `ERROR (the TIFF is gone - the
   compressed copy was kept) | <name> | <path>`. The landed ZIP gets the date of the TIFF it was
   made from; a ZIP staged on another drive is compared with its copy beside the TIFF (MD5), and
   the TIFF once more with the file that was read, before it takes the TIFF's place
9. A file whose EXIF copy failed is reported as `ERROR`, and the run ends with exit code 1
10. With `--compress-zip`, a TIFF with associated alpha that is not opaque keeps its EXIF and is
   not compressed: `OK+SKIP-ZIP (associated alpha that is not opaque)` (ImageMagick would change
   the alpha; an ERROR until v3.2). The same for a TIFF that ImageMagick writes wrong
   (`OK+SKIP-ZIP (page 0 is gray ...)`, since 3.4.0-dev21, and a page whose header does not fit what it
   holds, since 3.4.0-dev25; where the ZIP takes the TIFF's own place, its LZW and PackBits strips are decoded
   for that since 3.4.0-dev26, and with `--output-dir`, which leaves the TIFF where it is, they are not: the
   kinds are in `docs/README_compress_tiff_zip.md`). The ZIP's size and metadata are compared with the TIFF's before it
   lands (since 3.4.0-dev21: `ERROR (metadata not carried: ...)`, the TIFF stays). A TIFF with a ZIP (Deflate) page that
   is damaged is not compressed either: `ERROR (source damaged: page 1: ... - EXIF copied, not compressed)` (since 3.4.1). A ZIP
   that cannot be moved into place (the TIFF held open by another program) is `ERROR (move failed) | <name> | EXIF copied, the TIFF stays uncompressed`,
   and its staged file is removed. A TIFF with a private tag over 64 MB (Photoshop's layers, an Affinity
   Photo document) gets its EXIF but no ZIP: `ERROR (private tags 37724 would be lost - original
   untouched)`, exit 1, in every run (with `--output-dir`: no copy either)
11. What a killed run left next to the TIFFs (the new file of step 5, a staged ZIP) is
   removed by the next run once it is an hour old, under the rules of compress (`docs/README_compress_tiff_zip.md`).
   A `<photo>_exiftool_tmp` right next to the TIFF is never deleted (since
   3.4.0-dev15): it may be another program's only whole copy of that photo. It is renamed
   `<photo>_exiftool_tmp.<run id>.leftover` and reported; delete it yourself once you have compared it

Each run writes its log to `Logs\Copy-S5Pro-Exif\<timestamp>.log` under the **current
folder** (the one you start it from), like the other backends -- through the wizard, that is
the folder the wizard was started from. Calling the script from somewhere else puts its
`Logs\` there. The first log line names the release, the script and the Python version:
`tiff-workflow 3.1.0 | copy_exif_to_tiff.py | Python 3.13.1`.

### What is copied, and what stays the TIFF's

Since 3.4.1. Until then everything came, as printed, and the line said `OK`: see [known_issues.md](known_issues.md).

| In the JPEG or RAF | What happens |
|---|---|
| Exposure, aperture, ISO, lens, flash, Make, Model, GPS and the other camera values | copied exactly; they replace the TIFF's |
| A position (GPS) | copied with its N or S, E or W, or not at all; so are the height and the other GPS numbers with their references. A position of exactly 0, 0 is none |
| The maker note | copied. A Fuji note arrives byte for byte; ExifTool rebuilds the notes of most other cameras, and the line then says `[maker note rewritten by exiftool]` |
| The date of the shot (`DateTimeOriginal`, `CreateDate`) | copied, always together with its fraction of a second and its time zone. A blank one is never copied. When it replaces another date, the line says so |
| `Copyright`, `Artist`, `ImageDescription`, `UserComment`, and Explorer's title, comment, author, keywords and subject | the TIFF's stays when it has text; else the JPEG's. The first three are one statement in EXIF, XMP and IPTC: a TIFF that has a Copyright in one of them gets no other one in the rest |
| The rating Explorer writes | the TIFF's stays when it is above 0; else the JPEG's |
| `Software`, `ModifyDate` (and the like: `HostComputer`, `DocumentName`) | the TIFF's stays when it has one: they say which program wrote the file, and when |
| Resolution, size, orientation, page name and position | never copied |
| Colour: `WhitePoint`, `PrimaryChromaticities`, `YCbCrCoefficients`, `ReferenceBlackWhite`, `ColorSpace`, `Gamma` | never copied: they describe the JPEG. The ICC profile only with `--icc-policy` |
| The JPEG's thumbnail and its own tags | never copied |
| An empty text (nothing but spaces; a lens named `----` or `-- mm f/--`; a serial number of zeros), or a number stored as 0/0 | never copied, whatever the tag |
| A number that means "unknown" (focal length 0, f-number 0, lens 0 0 0 0, a rating of 0) | does not replace a value the TIFF has: a lens without contacts leaves a lens written by hand alone |
| IPTC, XMP | captions, keywords, rating, place, credit and rights, only where the TIFF has none: [below](#iptc-and-xmp). A JPEG straight from a Fuji has neither; a Nikon's XMP says only "rating 0" and brings nothing |

**What the line can say.** An ordinary Fuji pair ends in a plain `OK`. These make it a `WARN` (counted in `Done:`, exit code 0, or 1 with
`--fail-on-warn`); a dry run prints all but the last line too:

- `[date replaced: 2025:03:09 11:12:07 -> 2025:03:09 10:12:07]`: the TIFF had another date. **If you had corrected it in the TIFF, the correction
  is gone after the real run**: do a dry run first and look for this. When the TIFF's XMP or IPTC still holds the old date, it is named
  (`[XMP-photoshop:DateCreated is still ...]`) and not changed.
- `[kept the TIFF's own Copyright]` (also `Rating`, `place names`, `IPTC:Headline`, ...): both have one, and they differ. It is said in every run,
  for the JPEG's may be the newer one. To take the JPEG's, empty the TIFF's first (`exiftool -IFD0:Copyright= photo.tif`; for the Copyright also
  `-XMP-dc:Rights= -IPTC:CopyrightNotice=`).
- `[may be another photo: ...]`: the two name another camera, another serial number or another moment, or the TIFF was saved before the photo
  was taken. The EXIF is copied all the same: look at the pair.
- `[twice in the JPEG, not copied: ...]`: the JPEG gives a tag twice, with two values.
- `[not read in the JPEG, not copied: ...]`: a second EXIF block that differs from the first (the first is copied), or a GPS directory that is not
  where the file says.
- `[not copied as it is in the JPEG: ...]`: these tags did not come, or with another value (some phones' private tags, a GPS position without its
  side, a rating that is no number, an IPTC time without a zone: ExifTool would write this computer's zone into it). Named in every run.
- `[XMP not copied, the TIFF's is not sound: ...]` (or `IPTC`, or `the source's`), `[IPTC not copied: exiftool would change the TIFF's own ...]`,
  `[the TIFF's own XMP is not sound, left as it is: ...]` (or `Photoshop block`): the EXIF came, that block did not or stayed as it was
  ([below](#iptc-and-xmp)). A dry run says only the first: the others show when ExifTool writes.
- `[added by exiftool: ...]`, and `[maker note rewritten by exiftool]` when it is the TIFF's own note (it reads the same as before, or the line is an `ERROR`).

`WARN (nothing to copy: <JPEG> has no EXIF)`: nothing is written; with `--compress-zip` the TIFF is still compressed. (A second run over a JPEG that
has only XMP or IPTC is no warning: `OK | ... [the TIFF has all of <JPEG> already]`, and nothing is written.)
`ERROR (the EXIF of <JPEG> cannot be read: ...)`: the file is damaged, or no JPEG at all. `ERROR (the tags of the TIFF cannot be read - nothing
written)`: a tag given twice, or of the Exif 3 text type; nobody could check what was written into it. With `ERROR (exiftool EXIF)` the line gives
ExifTool's own reason.

Three remarks do not make an `OK` line a `WARN`, and an equal second run leaves them out: `[maker note rewritten by exiftool]` (every camera but the Fujis: the
values are there, a small preview inside the note may go), `[no value in the JPEG, kept the TIFF's own: FocalLength, ...]`
(the JPEG says "unknown" there), and `[XMP left out: crs, tiff, iptcExt:ImageRegion]` (groups, or single fields of one, that are never copied).

### IPTC and XMP

Since 3.4.1. From a JPEG that went through Lightroom, Bridge or the like come, by name:

- from the XMP: title, caption, creator, keywords, rights and the rest of Dublin Core that is no mark of the file itself; rating and label; the place, headline, credit
  and instructions fields of Photoshop; the IPTC Core fields, and of the Extension the places, people, events, works of art, models and rights; Lightroom's keyword tree;
  the usage-rights groups (`xmpRights`, `cc`, `plus`); the keywords, ratings, captions and labels of digiKam, Windows, ACDSee and Media Pro;
- from the IPTC: every field that is filled.

**Not copied, because they belong to the JPEG:** develop and crop settings (Lightroom might apply them to the TIFF), lens corrections, faces (they are places in the JPEG's
picture), dates, history, sizes, camera data in the XMP, and anything else that is not on the list. Before 3.4.1 all of it came, some of it under another name.

**The TIFF's own always stays.** What it has filled in is not replaced, and the line names it where the two differ. Keyword lists are joined: the TIFF's keywords,
then those of the JPEG it lacks. **The names of a place come together or not at all**: a TIFF that has a city, state, country or location of its own, in its XMP or its IPTC,
gets none of the JPEG's (`[kept the TIFF's own place names]`). When nothing comes, the TIFF's XMP, IPTC and Photoshop block stay byte for byte. When something comes,
every other field of the TIFF is read back and must be what it was.

**An XMP or IPTC that makes trouble hardly ever costs the EXIF.** (It does, with an `ERROR` and the photo as it was, in a BigTIFF, when the damaged block belongs to a later page, and with `--compress-zip --output-dir`.) It is left out, the line names it (a `WARN`), and the EXIF is written:

- the JPEG's or the TIFF's is damaged, or holds a property twice;
- the JPEG brings an IPTC and the TIFF's own has a value longer than the IPTC limits (a keyword of more than 64 bytes, a city of more than 32): ExifTool writes the
  whole IPTC anew and would cut it. Before 3.4.1 the cut value stayed in the TIFF. To get the JPEG's, shorten the value;
- the TIFF has its IPTC only in its Photoshop block: ExifTool would write a second one beside it;
- an IPTC does not say that it is UTF-8, and its letters are not plainly Latin (Japanese in Shift-JIS, for example): ExifTool would take them for Latin and write them wrong;
- ExifTool refuses to write to a TIFF whose own XMP or Photoshop block is damaged: that block is taken out for the write and put back as it was, byte for byte.

With `--compress-zip`, a TIFF whose XMP lives only in its Photoshop block (no XMP tag, 700) gains
an XMP tag with the same XMP and the History entry -- a copy, nothing lost (compress does the same).

### Pairing

Each TIFF takes the first source found, trying every search folder in order (the file's own
folder and its `JPEG`/`JPG` subfolders, then the parent folder and its `JPEG`/`JPG`
subfolders):

1. JPEG with the exact stem (`_DSF4796.TIF` <- `_DSF4796.JPG`)
2. JPEG with the Capture One variant suffix removed (`_DSF4817_1.TIF` <- `_DSF4817.JPG`; the
   `_1`/`_2` exported variants are normal names and report plain `OK`)
3. RAF with the exact stem (`_DSF4796.RAF` for a RAW-only S5 Pro session)
4. RAF with the variant suffix removed (`DSCF0092_1.TIF` <- `DSCF0092.RAF`)
5. JPEG with the `_\d{3,4}$` cut removed (`foto_2024.tif` <- `foto.jpg`) -- a heuristic that
   can match a different photo and reports `WARN (heuristic JPEG match)`

The RAF steps come before the heuristic: for `DSC_0001.tif`, `DSC_0001.RAF` is the right
source and `DSC.jpg` is not. A result whose source was the RAF ends with `[EXIF from RAW]`.

**RAF source specifics.** A RAF carries the same EXIF/MakerNotes as the camera JPEG except
the tags that describe its embedded 1440x960 preview, so when the source is a RAF:

- `FocalPlaneXResolution`, `FocalPlaneYResolution` and `FocalPlaneResolutionUnit` are NOT
  copied (630 vs 1861 px/cm on an S5 Pro -- the preview value would be wrong for the TIFF).
- The ICC profile is never copied, whatever `--icc-policy` (a RAF does not describe the colour
  space of the exported TIFF).
- Everything else (DateTimeOriginal, ExposureTime, FNumber, ISO, Model, ...) is copied
  as it would be from the JPEG (see [above](#what-is-copied-and-what-stays-the-tiffs)).

With neither a JPEG nor a RAF the TIFF is reported `MISS | ... | no matching JPEG or RAF`.

---

## Multi-Session Processing

The wizard's AutoFind feature scans recursively for folders matching `S5pro` or `S3pro` (or custom patterns) and passes multiple folders as a semicolon-separated list:

```powershell
--input-dir "E:\photos\S5pro\session1;E:\photos\S5pro\session2;E:\photos\S3pro\session3"
```

**Note on `--exclude-folders`:** the Copy EXIF backend reads each `--input-dir` folder
**non-recursively**, so inside a folder there is nothing to exclude. Since v3.1 the names apply to
the folders `--auto-find` finds: a session that sits below a folder of that name (or is named so) is
left out, and the log says how many (`Excluded 1 folder(s) under: temp`). Until v3.0.0 the flag did
nothing in this backend. The tool's own folders (`Logs`, `OLD_TIFFs`, `ZIP`, `_EXPORT`,
`converted_zip`) are never searched, with or without the flag.

Each session folder is processed independently.

A folder that cannot be opened, or whose name ends in a dot or a space, is handled as in `compress`
([README_compress_tiff_zip.md](README_compress_tiff_zip.md#logging)); with `--auto-find` only a folder it would have worked on is reported.

---

## Requirements

```
ImageMagick 7    https://imagemagick.org/script/download.php
exiftool         https://exiftool.org
Python 3.9+      https://www.python.org
```

Both `magick.exe` and `exiftool.exe` must be on your PATH. The backends use only Python's
standard library; keep the folder `tiff_workflow/` next to `convert_tiff.py`.

### Verify
```powershell
magick --version    # ImageMagick 7.x.x
exiftool -ver       # 13.xx
python --version    # Python 3.9+
```
