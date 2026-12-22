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
| `--output-dir` | string | `""` | Output folder for processed TIFFs. **If set and different from source folder, the original TIFF is preserved** — a copy is created in the output folder and EXIF is applied to the copy |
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
5. **If `--output-dir` is specified and different from source folder:** copy TIFF to the output folder first, then write EXIF to the copy (original is preserved). Since 3.4.0-dev1 the copy is made under a temporary name beside its destination (`<name>.<8 hex>_<12 hex>.tif`) and renamed when its EXIF is written: a run killed in between no longer leaves a TIFF without EXIF under the final name, which every later run skipped as `SKIP (exists in OutputDir)`.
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
6. **Otherwise:** write EXIF directly to the original TIFF, without a backup. The EXIF is read back afterwards (since
   3.4.1) and what did not arrive is named; the picture is not compared. exiftool writes it in place
   (`-overwrite_original`: a temporary `<photo>_exiftool_tmp`, then renamed over the photo). On a
   network share, with the photo open in another program that allows deleting it, a rename that
   fails can leave only `<photo>_exiftool_tmp`: close the other programs first, or use `--output-dir`
7. If `--compress-zip` is set, compress the TIFF (with EXIF) to ZIP format; the ZIP replaces the
   TIFF only after it is proven pixel-identical to it. Since 3.4.0-dev1, also only while the TIFF
   is still the file the ZIP was made from (size, date and, since 3.4.1, the number Windows gives the file: an
   `exiftool -P` edit is seen. A program that writes into the file itself and puts the date back is not, and that edit is
   lost: do not edit the TIFFs while a run works on them): a TIFF saved again meanwhile stays
   (`ERROR (the TIFF changed while it was being compressed - left as it is)`), and the ZIP of a
   TIFF that vanished is kept in the staging folder, named in `ERROR (the TIFF is gone - the
   compressed copy was kept) | <name> | <path>`. The landed ZIP gets the date of the TIFF it was
   made from; a ZIP staged on another drive is compared with its copy beside the TIFF (MD5), and
   the TIFF once more with the file that was read, before it takes the TIFF's place. (A
   read-only TIFF is an error at step 6, exiftool does not write into it: `ERROR (exiftool EXIF) |
   <name> | it is read-only`; one another program holds open: `| it is open in another program`)
8. A file whose EXIF copy failed is reported as `ERROR`, and the run ends with exit code 1
9. With `--compress-zip`, a TIFF with associated alpha that is not opaque keeps its EXIF and is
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
10. What a killed run left next to the TIFFs (a staged file, exiftool's temp file of one) is
   removed by the next run under the rules of compress (`docs/README_compress_tiff_zip.md`).
   exiftool's `<photo>_exiftool_tmp` right next to the TIFF is never deleted (since
   3.4.0-dev15): it may be another program's only whole copy of that photo. It is renamed
   `<photo>_exiftool_tmp.<run id>.leftover` -- which frees the name, so the EXIF copy works --
   and reported; delete it yourself once you have compared it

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
| The maker note | copied. A Fuji note arrives byte for byte; ExifTool rebuilds the notes of most other cameras, and the line then says `[maker note rewritten by exiftool]` |
| The date of the shot (`DateTimeOriginal`, `CreateDate`) | copied, always together with its fraction of a second and its time zone. A blank one is never copied. When it replaces another date, the line says so |
| `Copyright`, `Artist`, `ImageDescription`, `UserComment` | the TIFF's stays when it has text; else the JPEG's |
| `Software`, `ModifyDate` (and the like: `HostComputer`, `DocumentName`) | the TIFF's stays when it has one: they say which program wrote the file, and when |
| Resolution, size, orientation, page name and position | never copied |
| Colour: `WhitePoint`, `PrimaryChromaticities`, `YCbCrCoefficients`, `ReferenceBlackWhite`, `ColorSpace`, `Gamma` | never copied: they describe the JPEG. The ICC profile only with `--icc-policy` |
| The JPEG's thumbnail and its own tags | never copied |
| An empty text (nothing but spaces), or a number stored as 0/0 | never copied, whatever the tag |
| A number that means "unknown" (focal length 0, f-number 0, lens 0 0 0 0, a rating of 0) | does not replace a value the TIFF has: a lens without contacts leaves a lens written by hand alone |
| IPTC, XMP | see below. XMP from an edited JPEG is copied field by field: Lightroom settings and unknown fields can be renamed or lost, and lists stop at 1,000 items. A JPEG straight from a Fuji has none |

**What the line can say.** An ordinary Fuji pair ends in a plain `OK`. These make it a `WARN` (counted in `Done:`, exit code 0, or 1 with
`--fail-on-warn`); a dry run prints the first four too:

- `[date replaced: 2025:03:09 11:12:07 -> 2025:03:09 10:12:07]`: the TIFF had another date. **If you had corrected it in the TIFF, the correction
  is gone after the real run**: do a dry run first and look for this. When the TIFF's XMP or IPTC still holds the old date, it is named
  (`[XMP-photoshop:DateCreated is still ...]`) and not changed.
- `[kept the TIFF's own Copyright]`: both have one, and they differ. It is said in every run, for the JPEG's may be the newer one. To take the
  JPEG's, empty the TIFF's first (`exiftool -IFD0:Copyright= photo.tif`).
- `[may be another photo: ...]`: the two name another camera, another serial number or another moment, or the TIFF was saved before the photo
  was taken. The EXIF is copied all the same: look at the pair.
- `[twice in the JPEG, not copied: ...]`: the JPEG gives a tag twice, with two values.
- `[not copied as it is in the JPEG: ...]`: read back after the write, these tags are missing or have another value (some
  phones' private tags, a GPS position without its side). A tag nobody can carry is named in every run.
- `[added by exiftool: ...]` and `[maker note rewritten by exiftool]`.

`WARN (nothing to copy: <JPEG> has no EXIF)`: nothing is written; with `--compress-zip` the TIFF is still compressed.
`ERROR (the EXIF of <JPEG> cannot be read: ...)`: the file is damaged, or no JPEG at all. `ERROR (the tags of the TIFF cannot be read - nothing
written)`: a tag given twice, or of the Exif 3 text type; nobody could check what was written into it. With `ERROR (exiftool EXIF)` the line gives
ExifTool's own reason.

`[no value in the JPEG, kept the TIFF's own: FocalLength, ...]` on an `OK` line is only a remark: the JPEG says "unknown" there.

### The TIFF's own IPTC and XMP

The JPEG's IPTC is written in its own character set. Since round 28 a TIFF with an IPTC tag of its
own has that IPTC copied onto itself first (`-tagsfromfile @ -IPTC:All`), so exiftool rewrites it
in the JPEG's set: a Latin caption is not left labelled as UTF-8. **Since 3.4.0 that happens
only when the JPEG (or RAF) brings IPTC** -- a character set alone counts. A camera's JPEG has
none: the TIFF's IPTC tag and Photoshop block now stay byte for byte. Before 3.4.0 the self-copy
ran with a camera's JPEG too, and exiftool cut the TIFF's own values longer than the IPTC limits
(a keyword over 64 bytes, a city over 32; Japanese inside a character), wrote them into a rare
Photoshop record, traded them between two IPTC records and overwrote a Photoshop block whose IPTC
differed from the tag's ([known_issues.md](known_issues.md)). Such a TIFF with `--compress-zip` is
now `ERROR (metadata not carried ...)`, the EXIF in and the TIFF not compressed, as compress
refuses it. A TIFF without an IPTC tag (a Hyper Utility export) costs no extra exiftool call.

With a JPEG that brings IPTC (one someone tagged after the shot: not the camera's), the self-copy
still runs, and so do those three: a value of the TIFF's own over the limit is cut (exiftool says
only a `[Minor] ... truncated` warning), a rare record gets the datasets, two IPTC blocks are
merged. This is documented, not refused; the JPEG's lists (keywords) replace the TIFF's, by design.

A TIFF whose XMP lives only in its Photoshop block (no XMP tag, 700) gains, with `--compress-zip`,
an XMP tag with the same XMP and the History entry -- a copy, nothing lost (compress does the
same). With a JPEG that brings XMP, both hold the JPEG's XMP, by the same design.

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
([README_compress_tiff_zip.md](README_compress_tiff_zip.md#logging)).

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
