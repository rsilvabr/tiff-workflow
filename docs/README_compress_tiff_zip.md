# compress (`tiff_workflow/compress_tiff_zip.py`) -- ZIP Compression Backend

Python compression backend with modes 0-9 CLI flags. Called by `convert_tiff.py` wizard or used directly.

**Requires:** Python 3.9+ (standard library only), ImageMagick 7, exiftool. It runs as `python convert_tiff.py compress ...`, from a copy of the whole toolkit (`convert_tiff.py` and the folder `tiff_workflow/`).

Until v2.9.1 this backend was `compress_tiff_zip.ps1`; that edition is described in [powershell_edition.md](powershell_edition.md). v3.0.0 kept the `.ps1` command line; v3.1 writes it the usual Python way (`--mode 9 --no-safe-mode`), and `--mode` is required (the legacy mode of a run without it is gone). [command_line.md](command_line.md) translates every option of v3.0.0.

---

## CLI Reference

```powershell
# In-place, non-recursive (mode 0)
python convert_tiff.py compress --mode 0 --input-dir .

# Recursive, in-place with delete (mode 8)
python convert_tiff.py compress --mode 8 --input-dir F:\Photos --delete-source

# Subfolder per folder (mode 1)
python convert_tiff.py compress --mode 1 --input-dir F:\Photos --zip-subfolder-name "ZIP"

# Flat to output folder (mode 2)
python convert_tiff.py compress --mode 2 --input-dir F:\Photos --output-dir E:\all_zips

# Folder rename (mode 4)
python convert_tiff.py compress --mode 4 --input-dir F:\Photos --zip-suffix "_ZIP"

# With staging and workers
python convert_tiff.py compress --mode 3 --input-dir F:\Photos --staging-dir E:\staging --workers 12

# Dry-run
python convert_tiff.py compress --mode 3 --input-dir F:\Photos --dry-run
```

An option is written in full, in lower case, its value after it: `--workers 8`. A yes/no is
`--safe-mode` / `--no-safe-mode`; a value that starts with `-` is written `--name=value`. The
same line runs as `python convert_tiff.py compress ...`, and `--help` lists every option. A
command line that cannot run as written (an unknown or abbreviated name, a value out of range,
a missing `--mode`, a line of v3.0.0) ends the run with **exit code 2** before anything is
touched; 1 is a run in which something failed.

---

## Parameters

The defaults below are the `PARAMS` table at the top of `tiff_workflow/compress_tiff_zip.py`.

### Core

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `--mode` | int | (required) | **0-9**, see the mode table. There is no default: without `--mode` the script refuses to run (exit code 2), and so does a value outside 0-9. Until v3.0.0 a run without `--mode` was the "legacy mode" (the current folder and its subfolders, compressed in place, no backup). Mode 8 does that (`--mode 8 --input-dir .`; a `.tiff` gets its `.tif` written next to it and is only removed with `--delete-source`); mode 9 does it and keeps the originals in `OLD_TIFFs/` (mode 0: the same for one folder, without its subfolders). Not mode 2: its output is flat, so the files of subfolders would be copied into the root |
| `--input-dir` | string | `.` | Input folder. Can be relative or absolute |
| `--input-dir-file` | string | `""` | UTF-8 text file with one input folder per line, used instead of `--input-dir` (not together). The wizard switches to it automatically when the folder list would exceed the Windows command-line limit. |

### Output path control

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `--output-dir` | string | `""` | Mode 2: flat output root. `""` = same as input dir |
| `--zip-suffix` | string | `_ZIP` | Mode 4: folder rename suffix. `TIFF` in folder name replaced with this |
| `--zip-subfolder-name` | string | `ZIP` | Mode 1/3: subfolder name inside each folder |
| `--export-marker` | string | `_EXPORT` | Modes 6/7: folder name that marks export root |
| `--export-zip-subfolder` | string | `ZIP` | Mode 7: subfolder inside `_EXPORT` tree |

### Behavior

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `--workers` | int | `8` | Files processed at once (1-64) |
| `--cap-workers` | int | `0` | Clamp parallel workers to this value (0 = no cap). Independent of safe mode |
| `--worker-memory-fraction` | double | `0.8` | Cap parallel workers so their ImageMagick processes fit in this share of the memory still free (0 = no cap) |
| `--dry-run` | switch | off | Show what would be compressed, don't write anything. A floating-point TIFF is the real run's SKIP here too (since 3.4.0-dev19). An output folder, `OLD_TIFFs` or staging folder that cannot be made because a file has its name is the real run's ERROR here too, exit 1; so is, with `--overwrite`, an output whose name a folder has or that another program holds open (since 3.4.0-dev18) |
| `--safe-mode` / `--no-safe-mode` | yes/no | on | Skip TIFFs with a second full-size page (a scanner's infrared page, a second photo). A smaller preview page does not stop it: every page is kept. Photoshop's layers are not pages: see [Safe mode](#safe-mode---safe-mode-default-on). Does NOT cap workers |
| `--skip-lzw-as-compressed` / `--no-skip-lzw-as-compressed` | yes/no | off | Treat LZW as already compressed (skip re-compression) |
| `--recompress-zip` | switch | off | Also rewrite TIFFs that are already ZIP **without a predictor** (Capture One's exports), keeping a file only when it comes out smaller. See [Recompressing ZIP TIFFs](#recompressing-zip-tiffs-without-a-predictor---recompress-zip) |
| `--recompress-min-saving` | number | `1` | `--recompress-zip` keeps a rewritten file only when it is at least this many percent smaller (0-50). Settings file: `recompress_min_saving` |
| `--zip-level` | int | `7` | Deflate level 1-9 of the written TIFF: lower writes faster and a little larger, the pixels are the same. `7` is what ImageMagick writes when it is not told (byte for byte); measured on a 45 MP 16-bit export, level 3 took 25 % less time for 0.01 % more bytes. Settings file: `zip_level` |
| `--zip-predictor` | `on` / `auto` | `on` | `on` = always the ZIP predictor (as every version before); `auto` = a sample of each file decides with or without it, whichever is smaller -- the file is still written once. See [Choosing the predictor](#choosing-the-predictor---zip-predictor-auto). Settings file: `zip_predictor` |
| `--overwrite` | switch | off | Overwrite existing ZIP files |
| `--delete-source` | switch | off | Delete each `.tiff` source once its `.tif` is written and checked (mode 8 only; with another mode the run says it is ignored). A `.tiff` whose `.tif` was there before the run is not deleted, and a NOTE names it (since 3.4.0-dev19) |
| `--force-parallel` | switch | off | Does nothing: parallel is the default. Still accepted, for old command lines and presets |
| `--force-sequential` | switch | off | One file at a time |
| `--staging-dir` | string | `""` | SSD staging folder for faster I/O. Files moved to final destination after each group |
| `--duplicate-action` | string | `"Numbered"` | Mode 2 collision handling: `Skip`, `Numbered` (v2, v3...), or `Overwrite` |
| `--restore-stranded` | switch | off | Move originals stranded in `OLD_TIFFs/` (nothing left in their place, see [Stranded originals](#stranded-originals)) back where they came from, before this run's discovery -- so this run compresses them. Never over an existing file; a dry run only says what it would restore |
| `--exclude-folders` | string | `""` | `';'`-separated folder **names** skipped during discovery, in every mode. Segment match (case-insensitive), evaluated **relative to `--input-dir`**: `_EXPORT` skips any `<root>\...\_EXPORT\...` tree but never `My_EXPORT_photos`, and never a folder *above* the root -- including the root's own name, so pointing the tool at `...\_EXPORT` to process it still works. Entries containing `\` or `/` are rejected -- names only, no paths. Every run logs `Excluded N file(s) under: ...` so an exclusion is never invisible |
| `--include-folders` | string | `""` | The opposite: only the TIFFs inside a folder of one of these `';'`-separated **names** (`TIFF16`), in every mode. Whole names, case-insensitive; the root's own name counts (pointing the tool at a `TIFF16` folder takes its files) and the folders below it, never a folder *above* the root. `--exclude-folders` wins over it, and `OLD_TIFFs` stays out. Every run logs `Left out N file(s) not inside a folder named: ...` |

> **Performance note:** the compression probe (Deflate or not?) reads only the IFD0 header tag, but it used to spawn one exiftool process per file. Probing is now batched (~400 files per exiftool invocation, logged as `Compression probe: N/M file(s) in Xms`); files a batch could not answer fall back to the per-file probe, so decisions are identical, just faster.

### Thumbnail Generation (v1.2+)

| Parameter | Type | Default | Description |
|-----------|------|---------|-------------|
| `--generate-thumbnail` | switch | off | Embed thumbnail as additional page in TIFF |
| `--thumb-size` | int | `256` | Thumbnail size in pixels (max width/height) |
| `--thumb-quality` | string | `"85"` | JPEG quality for thumbnail (JPEG only) |
| `--thumb-page` | int | `1` | Output page position for the embedded thumbnail. Must be **>= 1** -- `0` (thumbnail first) is refused at startup, see below |
| `--thumb-format` | string | `"jpg"` | Thumbnail format: `jpg`, `png`, or `tif` |
| `--skip-compressed-with-thumb` | switch | off | Skip TIFFs that are already compressed AND have thumbnail |
| `--srgb-profile` | string | `""` | ICC profile used to convert wide-gamut sources before the profile is stripped. `""` auto-detects the Windows sRGB ICC; pass a path to `.icc` to override |

**Memory and `--workers`.** A `magick compare` (the in-place pixel gate) holds ~68 bytes per
pixel -- measured at **5.35 GiB on an 84 MP scan**, while a plain recompress/decode peaks at
~12.7 B/px. ImageMagick's own limit is 32 GiB per process, so it does not protect the machine.
Before the first worker starts, the run reads the largest image of the batch and logs
`Memory: ~N GB per worker | N GB available | workers N`; if that needs fewer workers than you
asked for, it logs `Workers reduced from N to M` and runs at M. `--cap-workers` still applies
(logged once per run as `Workers capped to N (--cap-workers)`) --
the effective count is the **smaller** of `--workers`, `--cap-workers` and the memory cap. A file
whose size cannot be read is counted as 150 MP, so an unreadable file can only make the cap
stricter; if the available memory cannot be read at all, the count is left alone.

**Example:**
```powershell
# Compress with embedded 512px thumbnail
python convert_tiff.py compress --mode 9 --generate-thumbnail --thumb-size 512 --input-dir F:\Photos
```

**Thumbnail format:**
- Page 0: Original image (compressed with ZIP/Deflate), keeping the `SubfileType` marker the source carried
- Page 1: Thumbnail (sRGB, ICC stripped, aspect ratio preserved), marked `subfiletype=1` (reduced resolution flag)
- The main image is always read from page 0, and the thumbnail is always appended after it.
- The thumbnail is made first, then page 0 and the thumbnail are written together: the main image
  is compressed once (since v3.1.1; until then twice, through a temp TIFF -- 26 s instead of 13
  for a 45 MP scan).

**Thumbnails are colour-managed.** Wide-gamut sources (ProPhoto, AdobeRGB) are converted *through*
their embedded ICC profile before the profile is stripped, so a Capture One ProPhoto export produces
a thumbnail that actually looks like the photo. The sRGB profile is auto-detected on Windows; if
none is found the run logs a single `WARN` and the thumbnails come out with shifted colours --
pass `--srgb-profile <path.icc>` to fix it.

**`--generate-thumbnail` drops only a thumbnail.** It rebuilds the file from page 0 plus a new
thumbnail, so it replaces an existing thumbnail page -- and only that. A page goes when it is a
thumbnail: marked REDUCEDIMAGE and smaller than page 0 on both sides (Capture One's), or a
camera's unmarked thumbnail (smaller than page 0, not a mask, at most 512 px on its long side:
Fuji Hyper Utility's 160x120, NX Studio's), and in both cases holding nothing of its own -- a page
with an ICC profile or a scanner's private tag (SilverFast's film name) is not a thumbnail. Any
other extra page (a second photo, the page of a document, a scanner's IR or preview) refuses the
file, also in a dry run:

```
ERROR (--generate-thumbnail refused) | scan.tif | would drop page 1 (1438x1043, tags 34675): not a thumbnail
```

The file is not touched and the run exits 1. Before 3.4.0-dev11 every page marked REDUCEDIMAGE
or merely smaller than page 0 was dropped ([known_issues.md](known_issues.md)).

**`--thumb-page 0` is refused.** Every page classifier in this toolkit -- safe mode, the
thumbnail-safety gate, the Copy EXIF backend and the wizard's own classifier -- treats page 0 as the
main image and measures the other pages against it. A thumbnail-first file therefore has a
*full-size* page 1, which reads as a real extra page: the file came back `MULTI` and was
skipped by every later run, `--generate-thumbnail` included. The flag now exits 2 (a usage error) with an
explanation instead of writing such a file.

**Already-compressed files are skipped before the thumbnail step.** `--generate-thumbnail`
alone on a library that is already Deflate produces nothing, because the "already
compressed" check runs first; the skip line says so (`[no thumbnail added: pass
--skip-compressed-with-thumb]`). Add `--skip-compressed-with-thumb` to reprocess compressed files
that have no thumbnail yet.

---

## Modes 0-9

| Mode | Name | Input | Output location | Example |
|------|------|-------|-----------------|---------|
| `0` | In-place | Directory (non-recursive) | In-place. Originals → `OLD_TIFFs/` | `photo.tif` → compressed in place |
| `1` | Subfolder | Directory (non-recursive) | `ZIP/` subfolder next to each TIFF | `photo.tif` → `ZIP/photo.tif` |
| `2` | Flat | Directory (recursive) | Single output folder (flat) | `in/photo.tif` → `out/photo.tif` |
| `3` | Recursive subfolders | Directory (recursive) | `ZIP/` inside each folder | `in/folder/photo.tif` → `in/folder/ZIP/photo.tif` |
| `4` | Sibling `_ZIP` folder | Directory (recursive) | Sibling folder named `<parent>_ZIP` (the source folder is NOT renamed) | `photo_TIFF/a.tif` → `photo_ZIP/a.tif` |
| `5` | Sibling folder | Directory (recursive) | `TIFF/ZIP/` → grandparent `ZIP/` | `in/2024/photo.tif` → `in/ZIP/photo.tif` |
| `6` | Export marker | Directory (recursive) | ONLY inside `_EXPORT` trees | `_EXPORT/photo.tif` → `_EXPORT/ZIP/photo.tif` |
| `7` | Export marker subfolder | Directory (recursive) | Only inside `_EXPORT/TIFF` trees | `_EXPORT/TIFF/photo.tif` → `_EXPORT/ZIP/photo.tif` |
| `8` | In-place + delete | Directory (recursive) | In-place, always: the verified output replaces each original. `--delete-source` additionally removes a `.tiff` source | `photo.tif` → replaced; `photo.tiff` → `photo.tif`, source deleted |
| `9` | In-place recursive + OLD_TIFFs | Directory (recursive) | In-place. Originals → `OLD_TIFFs/` | `photo.tif` → compressed in place |

**Modes 6/7** write inside the `_EXPORT` folder each file actually came from — `in\2024\JobA\_EXPORT\photo.tif` produces `in\2024\JobA\_EXPORT\ZIP\photo.tif`. Different jobs never share an output folder.

**Mode 5** never writes above `--input-dir`: a TIFF sitting directly in the input root produces `<input folder>\ZIP\photo.tif` instead of climbing to the drive root.

---

## Destination Collisions

Every mode maps its output to `<stem>.tif`, so two different sources can claim one destination:

- modes 4-7 flatten separate source trees into a shared folder;
- modes 0/1/3/8/9 map both `photo.tif` and `photo.tiff` onto `photo.tif`.

The later claimant is renamed `_v2`, `_v3`, ... and the rename is noted in the result line:

```
OK (Uncompressed -> ZIP) | photo.tiff [renamed to photo_v2.tif to avoid collision]
```

Mode 2 uses `--duplicate-action` instead (`Skip`, `Numbered` (default), `Overwrite`), which also covers names that already exist on disk.
So a repeat of mode 2 into the same folder with `Numbered` adds another set (`photo_v2.tif`); `Skip` leaves the earlier copies as they are, and `--overwrite` replaces them -- but not a name that two photos of the same run want: the second one gets `_v2`, and another one on each repeat.

### Mode 2: the output folder and the input folder (since 3.4.0-dev17)

- **An output folder inside the input is not read.** The wizard's default is `<input>\ZIP_flat`:
  until 3.4.0-dev17 every repeat read the earlier copies there back as input, and with
  `--overwrite` each of them was "another source file of this run", so the repeat refused every
  photo. Now a run says, before the work:

  ```
  Left out 2 file(s) in the output folder D:\Photos\roll\ZIP_flat: it lies inside the input folder D:\Photos\roll, and mode 2 does not read its own output
  ```

  A TIFF you put into that folder yourself is therefore not compressed by a mode 2 run over its
  parent; run it on that folder. The folder is recognised by its name below the input folder, and
  also when `--output-dir` names it another way (a junction, a `subst` letter): the system is asked
  whether a folder of the tree is that folder. A folder the system cannot compare (a read that
  fails, a volume that gives no file index) is left out too -- it may be the output -- and each of
  its TIFFs is an ERROR, so the run ends with exit 1, also in a dry run:

  ```
  ERROR (cannot tell whether its folder is the output folder - left out) | X.tif | D:\Photos\roll\X.tif
  ```
- **`--output-dir` = the input folder itself** still runs, as before: the TIFFs of that folder are
  recompressed in place (temp sibling, every gate, the date kept; no `OLD_TIFFs`), the TIFFs of
  its subfolders are copied into it, and a WARN says so. For in place with a backup, use mode 9.
- **The input folder by another path is refused.** `--output-dir` naming the input folder through a
  junction, a `subst` letter, a mapped drive and its UNC name, or an 8.3 name was "another folder"
  to the text compare: each photo got a `_v2` copy next to it, and with `--overwrite` the photo
  itself was replaced as if it were an earlier output (no pixel gate, its date changed). Now the
  system is asked whether the output is the source file (the volume and the file index), with
  and without `--overwrite`:

  ```
  ERROR (the output is this file by another path - refused) | X.tif | E:\alias to the roll\X.tif
  ```

  A read that fails gives `ERROR (cannot tell whether the output is this file by another path -
  refused)`. The same question guards `would replace another source file of this run`: a
  subfolder's `X.tif` whose output, by another path, is the root's `X.tif` is refused with
  `--overwrite`. Every copy mode (1-7) asks it, not only mode 2.

---

## Safe mode (`--safe-mode`, default: on)

Safe mode leaves TIFFs alone that hold a second full-size page: a scanner's infrared page, a second photo, a document. A smaller preview page does not stop it: the file is compressed and every page is kept. It detects these via `magick identify` with a `--magick-timeout` second timeout (default 30) and skips them.

In modes 0 and 9 this check runs **before** the original is moved to `OLD_TIFFs/`, so a skipped multi-page TIFF stays exactly where it was:

```
MULTI (2 pages - skipped, original untouched) | scan_ir.tif
```

A TIFF with extra pages is treated as "single-page with thumbnail(s)" when every extra page is either:

- tagged `REDUCEDIMAGE` / `REDUCED`, **or**
- **strictly smaller than the main image** -- a thumbnail is a thumbnail even when the tag lies. ImageMagick rewrites multi-page files and stamps `PAGE` on every page, so a previously recompressed Capture One file (small thumbnail marked `PAGE`) would otherwise be skipped as genuinely multi-page.

If any extra page is full-size without a whitelisted tag (scanner IR, a real second photo), safe mode marks the file as multi-page and skips it. This is **fail-closed** behavior: when in doubt, the file is not touched.

**Photoshop's layers are not pages.** Photoshop keeps them in one private tag (37724) of a one-page TIFF, so safe mode does not skip such a file. The tag is carried byte for byte up to 64 MiB. A larger one cannot be carried: mode 8 says `SKIP (private tags 37724 would be lost - original untouched)`, and the other modes write the copy without the layers, `WARN (ZIP ok) [private tags lost: 37724]`. In modes 0/9 the original with its layers is then in `OLD_TIFFs/`, and Delete OLD_TIFFs keeps it. Measured with a made-up tag of 65 MB; no layered file of Photoshop's own was tested. Other programs do the same: Affinity Photo keeps its whole document in one tag. Keep layered files out of the run (`--exclude-folders`) if the copy has to hold them.

> **Note:** `copy_exif_to_tiff.py` applies the same rule under its own `--safe-mode`: only `REDUCEDIMAGE`/`REDUCED` (plus the size rule) make an extra page a thumbnail. A `MASK` or `PAGE` page is a real page there too (scanner RGB+IR files).

```
SKIP Multi-page TIFFs: --safe-mode (the default)
COMPRESS all TIFFs: --no-safe-mode
```

To force compression of all TIFFs (including multi-page):
```powershell
python convert_tiff.py compress --mode 0 --input-dir . --no-safe-mode
```

---

## OLD_TIFFs Protection (all modes)

Modes 0 and 9 move originals to an `OLD_TIFFs/` subfolder. **Every mode then skips any TIFF inside an
`OLD_TIFFs` folder** -- the same relative rule `--exclude-folders` uses, so pointing `--input-dir`
straight at an `OLD_TIFFs` folder still processes it. This protects originals from previous
conversions and prevents re-processing.

`OLD_PADDED` folders are skipped the same way since v3.1.1: there the wizard's Diagnose
workflow keeps the 16-bit originals of the padded files it converted to 8-bit. Before, a
recursive mode compressed those originals in place (mode 8) or wrote its output into the
folder (`OLD_PADDED/OLD_TIFFs/`, `OLD_PADDED/ZIP/`; audit round 31).

Before round 15 only modes 0 and 9 applied the filter, so a mode 2/3/5 run over a tree already
compressed with mode 0/9 walked into the backups: the real file was skipped as already-Deflate,
which left the *backup* to claim the output name and produced a folder of `_v2` copies of backups.
One exclusion list now covers every mode.

Files named as a run's staged or temporary files (an interrupted run leaves them) are skipped the
same way, and both counts are logged.

Since v3.3 (audit round 34) the next run over the same files also REMOVES what a killed run left
next to them -- the temp sibling `<name>.<8 hex>_<12 hex>.tif` (also a temp sibling of a temp
sibling, which versions before 3.4.0-dev8 wrote), a staged file, exiftool's temp file of either
-- but only when all of these hold: it is the leftover shape of a file this run writes in that folder,
another run made it, it is a regular file, it is at least an hour old (write and creation time:
another run working on the same folder at the same time keeps its files), its original is
there, and its 8 + 12 hex characters are not all digits (the toolkit never writes such a name:
`20190815_201908151430_scan.tif` next to `scan.tif` is a photo renamed with a date and a time,
and is never touched). Anything else of that shape is kept and named in the log; `--dry-run`
says `Would remove`. The toolkit's own `tw_*` temp files older than an hour go from the temp
folder (`Removed N old temp file(s) named tw_* from <folder>`), and so do the ImageMagick alias
files of a wizard that ended. A `--staging-dir` is shared by presets of different folders: what
an earlier run left there is only reported (`NOTE: N file(s) ... left in the staging folder by
an earlier run`). So is a mode 8 staging folder an earlier mode 8 run left inside the photo tree:
`NOTE: N file(s) (X GB) left by an earlier mode 8 run in <folder>\_cs8_<id> - not touched` --
look at it, then delete the folder yourself (since 3.4.0-dev15).

exiftool's `<photo>_exiftool_tmp` right next to a PHOTO (not next to a temp or staged file) is
**never deleted** (since 3.4.0-dev15): any program that uses exiftool writes that name, and when
such a program is killed while it copies the new file back over the photo, that file is the
photo's only whole copy. On the same conditions it is renamed aside, which frees the name
exiftool needs:

```
WARN | Set aside 1 file another exiftool left next to D:\Photos\0014.tif: D:\Photos\0014.tif_exiftool_tmp.1a2b3c4d.leftover - it may be the only whole copy of that photo; compare it, then delete it yourself
```

If the photo then fails, its ERROR line ends with `| set aside next to it: <path>`. Nothing ever
deletes a `.leftover` file and no run reads it as a photo; every later run over that folder says
`NOTE: N file(s) set aside by an earlier run (*.leftover) ...` until you delete it. To use it,
compare it with the photo (rename a copy of it to `.tif` and open it), keep the good one.

Do not start a second run over a folder while the first is still working on it for more than
an hour: copy-exif `--compress-zip` without a staging folder keeps its staged ZIPs next to the
photos until its group ends, and modes 0/9 keep their temp siblings there likewise; the second
run removes those once they are an hour old. No photo is lost (the first run refuses to land a
file that is gone), but the first run reports errors for those files.

A TIFF with associated alpha that is not opaque (ImageMagick would change the alpha) is a
`SKIP (not rewritten - associated alpha that is not opaque: ImageMagick would change it)` in
every mode, the file as it was (an ERROR until v3.2).

**A TIFF that ImageMagick writes wrong** is never rewritten either (since 3.4.0-dev21): mostly no compare
can see it, because ImageMagick reads both files the same way. In every mode it is `SKIP (not
rewritten - page N ...)` with the reason, exit 0, the file as it was; `--dry-run` says it too. The kinds,
all rare: a gray file with an alpha or another extra channel stored one channel after the other
(`PlanarConfiguration` 2: the last channel took the picture's place), a gray file with 0 = white
(MinIsWhite) and an extra channel, marked `PlanarConfiguration` 2, or of another depth than 1, 8 or 16 bits
(it came out as a negative), CIELab, a palette file that is marked `PlanarConfiguration` 2 or has an extra
channel other than one alpha, an alpha at an odd depth (gray of 1 or 4 bits, RGB of 10), whole-number samples
of 24 bits or more, and YCbCr of another depth than 8 or 16 bits. And, since 3.4.0-dev25, at any depth, a page whose
header does not fit what it holds (`page 0 does not fit its samples (a strip has 4096 bytes, and its rows 2048) ...`:
one strip holds 64 rows where the page says 32, or the page says one channel and holds three): ImageMagick reads only
what the header says, and the rest would be lost with the original. Every program that goes by the header shows
the same picture; no camera, scanner or editor known here writes such a file. What is checked in every mode: the
size of every uncompressed strip and tile, the number of strips and tiles, the channels and the depth. Rows hidden
inside an LZW, PackBits or Deflate strip are found by decoding it (`a strip holds 4096 bytes once decoded (LZW) ...`,
since 3.4.0-dev26), wherever the output takes the photo's place with no copy kept: mode 8, mode 2 with `--output-dir`
on its own input folder, mode 5 on a TIFF inside `ZIP\`. Decoding LZW takes a few seconds a file (about 10 MiB a
second). Where the copy is written elsewhere and the original stays (modes 0 and 9 keep it in `OLD_TIFFs\`; the copy
modes writing to another folder leave it in place), such a file is copied as before, and Delete OLD_TIFFs decodes the
backup and keeps it (`WRONG_COPY`). A Deflate file is skipped by every mode anyway, and `--recompress-zip` calls one
whose strip holds more `source damaged`. An LZW strip is read as libtiff 4.7 reads it, also past the 4,096th entry of a table with no Clear
(its table has 5,119 places), up to a code nobody can read: past
its rows such a code ends it. Never seen: rows hidden past the picture's edge in the padding of a tile or in the last strip, up to a whole strip (writers round both up and leave anything there; ImageMagick leaves the rows of the tile before); an excess that is no whole number of rows or channels and is smaller than its strip, or than 4 KiB where the strip is smaller; an excess under 512 bytes; an excess of zero bytes (taken for padding); a JPEG strip; the LZW of before 1991; a strip whose LZW stops, at a code nobody can read, inside its rows (nobody reads that strip). Ordinary
gray, RGB and CMYK files are written as always, with transparency or infrared too. What earlier versions
did to such a file: [known_issues.md](known_issues.md).

A TIFF with a floating-point page (32- or 64-bit float samples, SampleFormat 3) is never
rewritten: ImageMagick rounds float samples, and its pixel compare cannot see it. In every mode
it is `SKIP (not rewritten - floating-point samples: ImageMagick would round them)`, exit 0, the
file as it was; copy-exif `--compress-zip` copies the EXIF and says `OK+SKIP-ZIP
(floating-point samples: ...)`; Delete OLD_TIFFs keeps such a pair. Until 3.4.0-dev12 they were
rewritten ([known issues](known_issues.md)).

Mode 8: the result line says what the worker did; a deleted `.tiff` source is the line
`-> Deleted N source file(s) after successful move`, written after the delete (until v3.2 the
worker's line said `[SOURCE DELETED]` before anything was deleted). A file another program holds
open is one `ERROR (move exception) | <name>: ... | not landed: <name> is as it was before the
run`, not also an OK, and its staged file does not stay in the staging folder.

### When the original moves (modes 0/9, since round 26)

The original stays in its place until its compressed copy exists: the copy is written to a
temporary file next to it (or to `--staging-dir`), checked to decode, brought next to its
destination, and only then is the original moved into `OLD_TIFFs/` and the copy renamed into
its place. The original is also checked to be unchanged since the run read it (size and
date); an edit saved meanwhile wins -- the copy is dropped and nothing is archived -- but one that
keeps both the size and the date is not seen (next section). A copy that
fails to decode, or any error, never moves the original.

On Ctrl+C the run first puts back any original it had moved to `OLD_TIFFs/` whose copy was not
in place yet -- a second Ctrl+C does not cut that short -- and then removes the temporary
copies (`<name>.<8 hex>_<12 hex>.tif`) it had written next to the photos. An original that
cannot be put back is named: `ORIGINAL LEFT IN OLD_TIFFs: <path>` (since 3.4.0-dev1).

### An original that changes or vanishes during the run (every mode, since 3.4.0-dev1)

Right before a compressed copy takes the place of its original -- mode 8, modes 0/9, mode 2/5
in place, and copy-exif `--compress-zip` in place -- and right before mode 8 deletes a `.tiff`,
the original must still be the file the run read (same size and date and, since 3.4.1, the same number Windows gives the file):

- **saved again meanwhile** (an export written over it): it stays as it is, the copy of the old
  version is dropped, and the file is an error:
  `ERROR (the original changed while it was being compressed - left as it is) | <name>`
  (mode 8's delete: `ERROR (source not deleted: it changed after it was compressed) | ...`);
- **gone** (moved or deleted by another program) **or cannot be read now** (access denied, since
  3.4.0-dev4): the compressed copy is KEPT where it is -- the temp sibling next to the photo, or
  the staged file in the staging folder -- never put under the photo's name, and the error says
  where:
  `ERROR (the original is gone - the compressed copy was kept) | <name> | <path>` (modes 0/9:
  `ERROR (keep original) | <name> | the original is gone - the compressed copy was kept: <path>`);
  for an original that cannot be read the text is `the original cannot be read now - the
  compressed copy was kept`. Mode 8 asks the same right before its pixel check (3.4.0-dev4:
  until then such an original was "gone" and the copy was dropped).
  No later run removes it while its photo is missing; move it where you want it by hand.

An edit with `exiftool -P`, which can keep the size and the date to the last digit, is seen since 3.4.1: it leaves a new file under the
name. **An edit written into the file itself, with its size and date put back, is not seen**: the copy of the old version then takes the
photo's place, and the line says `OK`. In mode 8 and copy-exif `--compress-zip` that edit is lost; in modes 0/9 it is only in `OLD_TIFFs/`. The
same on a network drive that gives its files no number. Do not edit photos in a folder while a run works on it.

A compressed copy that is gone before it could land is an error too (`ERROR (not landed) |
<name> | the compressed file is gone before it could land: ...`), never an OK.

### Nothing is written under the output's name (since 3.4.0-dev16)

Every mode writes its file under a temporary name next to the output,
`<name>.<8 hex>_<12 hex>.tif` (`ZIP\0014.tif.1a2b3c4d_0123456789ab.tif`), or into the staging
folder, checks it there, and only then renames it to the output's name. Until 3.4.0-dev16 the
copy modes (1-7) without `--staging-dir` let ImageMagick write `ZIP\0014.tif` itself: a run
killed in the middle (a closed window, a crash, Ctrl+C in a wizard older than 3.4.0-dev9) left a
broken or tagless `0014.tif` there, and every later run skipped it as `SKIP (exists)`
([known issues](known_issues.md)). Now a killed run leaves only the temporary name, which the next
run removes once it is an hour old (above), and compresses the file again.

With `--overwrite` the earlier output at the destination is replaced only after the new file is
written and checked (until 3.4.0-dev1 it was written over directly, and a source ImageMagick
could not read left the destination deleted), and only while it is still the file the run saw
there -- same size and date (since 3.4.0-dev16). Another photo saved there meanwhile stays:
`ERROR (the destination changed during the run - not replaced) | <name> | <path>`, exit 1.

A file saved at the destination while the run works -- another program, or a second run
writing into the same output folder -- is never replaced (since 3.4.0-dev8; in the copy modes
without `--staging-dir` since 3.4.0-dev16): `ERROR (the destination appeared during the run -
not replaced) | <name> | <path>`, exit 1. The other file stays as it was, the source in its place
(nothing goes to `OLD_TIFFs`), and the compressed copy is dropped. The same ERROR, not `SKIP
(exists)`, when the name was free while the run planned it (modes 0/9, mode 2's numbering) and
another run took it before this one got to the file (since 3.4.0-dev16: the SKIP exited 0 with
none of that run's files written). Until 3.4.0-dev8 it was replaced and the run said OK; two runs
of a copy mode into one folder without `--staging-dir` wrote the same file, damaged, and both said
OK until 3.4.0-dev16.

An output folder (`ZIP\`, the mode's export folders, `OLD_TIFFs\`) is made when the first file is
written into it, not for every file the run plans: a second mode 3 run over the same tree left an
empty `ZIP\ZIP\` in each folder until 3.4.0-dev16. A folder that cannot be made -- a FILE named
`ZIP` or `OLD_TIFFs` there -- is the error of that folder's files, and the run goes on with the
others: `ERROR (cannot create the output folder) | <name> | <reason>` (modes 0/9: `ERROR (keep
original) | <name> | could not create OLD_TIFFs (<reason>) - original untouched`). Until
3.4.0-dev16 it was `FATAL (unhandled error)` and the run stopped there, every run.

The path of every output is counted with its 26-character temporary name: a destination longer
than 233 characters (as Windows counts them: an emoji or a rare kanji is two) is `ERROR (path too long: N chars, Windows allows 259)` before anything is
written (since 3.4.0-dev16, also for a landing from a `--staging-dir`).

A destination that exists but cannot be read (access denied) is never written over, with or
without `--overwrite`: `ERROR (the destination cannot be read - nothing written) | <name> |
<path>` (since 3.4.0-dev4; until then it read as "nothing there", and mode 1 deleted it when the
write failed). The same holds in modes 0/9 and in the copy modes.

A **read-only** original keeps the attribute after its compressed copy takes its place (mode 8,
modes 0/9, mode 2/5 in place), as it keeps its date; and `IMG.TIF` stays `IMG.TIF` (a `.tiff`
written as `.tif` in mode 8 still changes its extension, and since 3.4.0-dev19 that `.tif` is
read-only when the `.tiff` was). When the original's read-only
attribute cannot be read right before the swap, the swap goes on and the line says
`[read-only not checked]`: the new file is not read-only (owner's decision, 3.4.0-dev4).

Before round 26 these modes moved **every** original of the run to `OLD_TIFFs/` while planning,
before compressing a single file, so for the whole run their places were empty.

A file staged on **another drive** (`--staging-dir`, every mode) reaches its destination as a copy
to a temporary file beside it, then a rename -- never a copy written straight over the
destination. In mode 8 that destination is the original: a run killed mid-copy could leave a
truncated file where the only copy of the image had been. Since 3.4.0-dev1 the copy's bytes are
compared with the staged file (MD5) before that rename whenever it takes the place of a file or
a delete follows (mode 8, a run with `--delete-source`, modes 0/9, a file over an earlier one);
a copy that differs is `copy does not match the staged file`, and the original stays; and the
original is compared once more with the file the run read after that copy, right before the
rename (a large file takes seconds to copy). Whether
the two folders are on one drive is found by trying the rename first, not from the drive
letter: a junction or mount point to another disk works, and `subst` / `\\localhost\C$` names
of the same disk are one rename.

### Stranded originals

Since round 26 the only moment an original is out of its place is between two renames on the
same drive. Older versions (and a kill in that instant) could leave originals in
`OLD_TIFFs/` with **nothing in their place**: the backup is then the only copy of the image.

Every run, in every mode, looks at the `OLD_TIFFs` folders it would walk past and logs each such
file, plus a count at the start and again under `Done:`:

```
WARN | STRANDED (original in OLD_TIFFs, nothing in its place) | ...\OLD_TIFFs\DSC_0001.tif
WARN | STRANDED: 1 original(s) in OLD_TIFFs with nothing in their place (an interrupted run?). Run again with --restore-stranded ...
```

"Its place" is the folder above `OLD_TIFFs`: the same name, the other TIFF extension (a `.tiff`
source is written as `.tif`), and the base name of a timestamped backup
(`DSC_0001_20260803_081300.tif`, made when `DSC_0001.tif` was already in `OLD_TIFFs`) -- only
when `DSC_0001.tif` is still in `OLD_TIFFs`; otherwise the stamp is part of the photo's own name
(`Scan_20190815_143000.tif`, a phone's `IMG_20190815_143000.tif`) and it is restored under that
name (round 28). Mode 0
looks only at `<input folder>\OLD_TIFFs`; the other modes at every `OLD_TIFFs` below the root.
`--exclude-folders` applies, and an `OLD_TIFFs` inside another one is never reported.

A run that ends with an original still stranded (not restored) ends with **exit code 1**, its
last line `exit 1: N original(s) stranded in OLD_TIFFs - run with --restore-stranded` (a run
that had the option and could not put one back: `... - this run could not restore them: see the
STRANDED lines above`; since 3.4.0-dev1; it was 0, so a scheduled preset never showed it).

`--restore-stranded` moves each one back, never over an existing file. Two backups claiming the
same place (an original and its timestamped namesake) are both left alone: which one is the
original cannot be told from the names. **Until they are restored, do not delete `OLD_TIFFs` or
move it to another drive** -- the wizard's *Delete OLD_TIFFs* already keeps a backup whose parent
file is missing, and `tools/move_old_backups.py` refuses to move one (round 25).

---

exiftool checks current compression. Files that are already ZIP (Deflate) are skipped (`--recompress-zip` and `--skip-compressed-with-thumb` are the exceptions). LZW files are written again as ZIP, unless `--skip-lzw-as-compressed` is given.

```
SKIP (Deflate)   -- already compressed
SKIP (ZIP)       -- already compressed
SKIP (LZW)       -- already compressed (with --skip-lzw-as-compressed)
OK (Uncompressed) -- compressed
OK (LZW)         -- re-compressed to ZIP
```

---

## Staging Mode

Use a fast SSD as staging to speed up processing:
```powershell
--staging-dir E:\staging
```

Files are written to staging with UUID names, then moved to final destination after each group. The staging folder is cleaned up on interrupt.

---

## Delete Source (Mode 8)

Mode 8 deletes the original TIFF after successful ZIP compression. **Mode 8 always requires a staging directory** to avoid overwriting the original before verification. If `--staging-dir` is not provided, a temporary `_cs8_<8 hex>` folder is used -- inside the input folder when there is one input root (same volume, so the final move is a rename), else under `%TEMP%` -- and you are prompted to confirm.

The staged ZIP is **always verified** -- every Deflate strip inflated to its end with its checksum (since 3.4.0-dev3: a strip damaged in its middle still decodes), `magick <file> null:` (full pixel decode) and a pixel compare -- before the move — including the `[no thumb]` fallback. A staged ZIP whose metadata restore failed never replaces the original: `ERROR (metadata restore failed - source preserved)` (round 28; it used to be a `WARN` with the file without EXIF moved over the original). If the integrity check fails, times out, or cannot be determined, the staged file is discarded, an error is logged (exit code 1), and the original is preserved. The error names the check that failed (since 3.4.0-dev2): `ERROR (ZIP integrity check failed - source preserved)`, `ERROR (pixel check failed - source preserved)`, `ERROR (the original is gone - the compressed copy was kept) | <name> | <path>` or `ERROR (the original cannot be read now - the compressed copy was kept) | ...` (3.4.0-dev4: the verified copy is kept, never deleted); a file that does not carry its original's metadata never gets that far (see "What a rewritten file carries").

Deletion only happens if:
1. ZIP file was created successfully in staging
2. the ZIP integrity check passes (every Deflate strip, then `magick file null:`), on the staged file and again on the final one
3. File was moved successfully to the final destination
4. Source file still exists

If any check fails, the source is preserved.

No backup is kept. What a power cut right after a swap does to the new file was never tested: use
mode 9 where that matters.

---

## Recompressing ZIP TIFFs without a predictor (`--recompress-zip`)

Capture One writes its TIFF exports with ZIP (Deflate) at zlib level 6 and **no predictor**
(measured on real exports, 15/11/2026: the compressed blocks are byte for byte what zlib level 6
writes). This script writes ZIP with ImageMagick, which adds the horizontal predictor for 8- and
16-bit images: it stores the difference between neighbouring pixels instead of their values, and
Deflate packs those much better. The pixels are the same, bit for bit.

Measured on copies of 30 real 16-bit Capture One exports (12-261 MB, 2024-2026, 15/11/2026): 24
came out between 2.7 % and 28.1 % smaller (median 10.7 %), 6 would not shrink and stayed as they
were. A few of them:

| before | after |
|---|---|
| 234.8 MB (Nikon Z8) | 209.6 MB (-10.7 %) |
| 239.3 MB | 172.1 MB (-28.1 %) |
| 190.0 MB | 140.7 MB (-25.9 %) |
| 28.9 MB | 23.9 MB (-17.3 %) |
| 154.7 MB | 160.9 MB (**+4.0 %**: kept as it was) |
| 11.9 MB (Nikon D700) | not even written: its sample was 24.4 % smaller without the predictor |

So the gain is real but not the same for every image, and on some the predictor makes the file
**larger**. `--recompress-zip` therefore:

- takes a file that is already compressed only when page 0 is Deflate **without** a predictor, 8
  or 16 bits per sample, gray or RGB. A file with a predictor (everything this script wrote), LZW,
  32-bit or palette stays the `SKIP` it always was. So does a file it cannot rewrite safely --
  an RGBA scan whose associated alpha is not opaque, a layout it cannot read: `SKIP (Adobe
  Deflate: not rewritten - associated alpha that is not opaque)`, the file exactly as it was;
- sends it through the normal path of the mode: the same safe-mode check, the same metadata
  copy, the same gates (in mode 8 every pixel is compared before the swap), the same landing;
- first writes a small SAMPLE of the image both ways (see [Choosing the
  predictor](#choosing-the-predictor---zip-predictor-auto)): when it is clearly smaller without
  the predictor, nothing is written at all -- `SKIP (no gain expected: sample -23.2% without it -
  original kept)` -- and the file is remembered;
- first checks every strip of the source (not in a dry run; about 1 s per 200 MB): a strip
  that does not inflate or fails its checksum means the file is damaged, and ImageMagick would
  read it without a word and write the damaged pixels as a valid ZIP. Such a file is never
  rewritten nor remembered: `ERROR (source damaged: page 0: a strip does not inflate (...) -
  original untouched)`, and the run exits 1 every time until the file is repaired or excluded.
  The same check runs before `--skip-compressed-with-thumb` rewrites a compressed file, and
  Delete OLD_TIFFs keeps a pair whose backup is damaged;
- keeps the new file only when it is at least `--recompress-min-saving` percent smaller (default
  1). Otherwise the new file is dropped before any pixel check and the line says
  `SKIP (no gain: 18.0 MB -> 25.1 MB, +39.4% - original kept)`: the original is not touched;
- **remembers** the files that did not shrink (path, size, modification time and the
  `--zip-level`) in `.tiff_workflow_no_gain.json` in your user profile, so the next run at that
  level skips them without reading them: `SKIP (no gain on 2026-11-15 at ZIP level 7 - not tried
  again)`. A run at another level tries them again (since v3.3; an entry of v3.2 counts as level
  7, what v3.2 wrote). A file that changed is tried again;
  deleting the memory file forgets everything (the environment variable `TIFFWORKFLOW_NO_GAIN`
  names another file, set but empty = no memory). A dry run reads it and never writes it.

A kept file says `OK (Deflate -> ZIP, recompressed: 234.8 MB -> 209.6 MB, -10.7%)`, its
`xmpMM:History` entry ends in `- recompressed with predictor - zipcheck 1 predictor 2`, and the
run ends with `Recompressed: N file(s), X -> Y (Z saved, -P%)`. Running it again over its own
output changes nothing: the files now have a predictor. A file `--zip-predictor auto` wrote
WITHOUT the predictor (its History ends in `zipcheck 1 predictor 1`) is skipped as
`SKIP (Adobe Deflate: already the smaller - zipcheck)`, on any machine and after any rename.

Example -- a preset over every `TIFF16` folder of three years of exports, replaced in place, the
staging on a fast drive:

```
python convert_tiff.py compress --mode 8 --input-dir "G:\2024;G:\2025;G:\2026" --include-folders TIFF16 --recompress-zip --staging-dir E:\temp_tiff --workers 8 --safe-mode --no-skip-lzw-as-compressed --magick-timeout 180
```

A recursive mode finds the sessions added since the last run on its own. Things to know before
the first run over a whole library:

- the first run reads and writes every export once (about 15 s of work per 220 MB file); later
  runs only read the headers;
- the new files keep their dates (see [The file's date](#the-files-date)), but their **size**
  changes: a backup tool that compares size copies each of them again once (photo-backup also
  moves the previous copy to its versions folder);
- jxl-photo's own checksum of the TIFF a master came from (`jxlphoto-srcsum`) no longer matches
  the recompressed TIFF: its gates that delete a TIFF after proving the archive by content will
  keep it.

---

## Choosing the predictor (`--zip-predictor auto`)

The predictor is not always the better choice. On 31 varied real TIFFs (film scans from
SilverFast, Epson, VueScan and Noritsu, camera exports from Lightroom, Photoshop, Capture One),
each written whole as compress writes it, with and without the predictor (15/11/2026):

| | files | |
|---|---|---|
| the predictor wins | 27 | 3-83 % smaller with it (most scans: 10-27 %) |
| without it wins | 4 | a Luminar RGBA scan **42 %**, a Photoshop file 5.7 %, a VueScan RGB+IR scan 5.6 %, a Windows Photo file 0.8 % smaller without it |

| the 31 files | total |
|---|---|
| always with the predictor (`on`) | 2.585 GB |
| always without | 2.808 GB |
| `auto` | **2.498 GB (-3.38 %)** |
| the smaller of the two for every file (both written) | 2.497 GB (-3.39 %) |

Which way an image goes cannot be told from its type (none of those four is a padded 8-bit
file); it has to be measured.

There is a choice only where ImageMagick writes the horizontal predictor on its own: 8- and
16-bit gray, RGB and CMYK pages. A float page is written with the floating-point predictor, a
palette or a 1-bit page with none, and `auto` leaves those as `on` does (no sample, no record).

Writing the TIFF both ways and keeping the smaller would cost a full temporary TIFF per file.
`--zip-predictor auto` measures a **sample** instead: one ImageMagick reads page 0 and writes four
full-width bands of 16 rows (at 20/40/60/80 % of the height) both ways, a few MB in the temp
folder, deleted at once -- with the write's own options, so the sample has the channels the
file will have. The sample's smaller decides; a difference under 2 % keeps the predictor; the
TIFF is then written **once**, as always. On the 31 scans and the 22 Capture One exports the
sample never chose against the whole file where it mattered (the one miss: 0.8 % on a
Windows Photo file, inside the margin); `auto` lands 0.01 % from the best possible. It costs
about 0.1-1.7 s per file.

The choice is recorded in the `xmpMM:History` entry the rewrite writes anyway -- no extra write:
its Parameters end in ` - zipcheck 1 predictor 2` (with) or ` - zipcheck 1 predictor 1`
(without). `--recompress-zip` reads it back: a ZIP file without a predictor whose LAST History
entry is that one is already the smaller and is skipped. A later entry by another program (an
edit, jxl-photo's decode back to TIFF), or a predictor that does not match the file, makes the
record count for nothing. jxl-photo copies the History into the JXL with the rest of the XMP --
there it is history, and jxl-photo's own reader skips other programs' entries.

The default stays `on` (the predictor, as every version before): set `"zip_predictor": "auto"` in
the settings file, or pick it on the wizard's Advanced screen, to make it yours.

---

## The file's date

A compressed file that **takes its original's place** -- modes 0, 8 and 9, and a copy mode whose
output is its own source -- keeps the original's modification (and access) time, since v3.2.
The image did not change, and tools that decide by date must not take a lossless rewrite for a
new photo: jxl-photo's smart sync re-encodes every master whose TIFF looks newer than it, and then
every copy made from those masters. A copy written somewhere else (`ZIP/`, a flat folder) is a new
file with a date of its own. Windows' "date created" of the replaced file is the date of the run.
If the date cannot be set the file is still landed and the line ends in `[date not kept]`.

---

## Parallel and Sequential Runs

Every run works on several files at once (`--workers`), on any machine. The per-file work is the
same code either way; only how many files are in flight changes.

- `--force-sequential`: one file at a time.
- `--force-parallel`: does nothing (parallel is the default). It is still accepted, so old command
  lines and presets keep working.

A mode 0-9 run prints which one it is at start-up: `Python 3.13.1 (PARALLEL)`, or
`Python 3.13.1 (SEQUENTIAL) [FORCED via --force-sequential]`.

`magick` calls that need a timeout (page count, ZIP integrity, pixel compare) are killed when the
timeout passes, and a timeout is a failed check, never a pass.

`--workers` accepts 1-64. A value outside that range is refused before the run starts (exit code 2).

---

## Edit history in the file (`xmpMM:History`)

Every TIFF this script **rewrites** gets one entry appended to its `xmpMM:History`, in the
format of the wizard's padded 16 -> 8-bit conversion and of jxl-photo:

```
Action=converted
When=2026-11-10T22:04:16+09:00
SoftwareAgent=tiff-workflow 3.0.0 (https://github.com/rsilvabr/tiff-workflow)
Parameters=compress_tiff_zip mode 1: ZIP (Deflate)          (with a thumbnail:
                                                             "... + thumbnail page";
                                                             --recompress-zip: "... - recompressed
                                                             with predictor"; a predictor that was
                                                             CHOSEN ends in " - zipcheck 1
                                                             predictor 2" or "... predictor 1")
```

- Earlier entries (Capture One, scanner software) are kept, never doubled. The tag copy, the
  page markers and the entry are ONE exiftool command, so the new file is rewritten once (until
  v3.1.1-rc1 three times: exiftool writes the whole file for each command); the entry is
  assigned after the copy, with `=` (`+=` in that command would double the copied entries).
- It is written to the new file before the page-count, integrity and pixel checks, so those
  check the final bytes; the original still leaves its place only after every check passed.
- Only a file this run wrote: skipped files, multi-page files left alone and dry runs get none,
  and a second run over the output adds nothing (it skips the already-ZIP file).
- Always on (no switch). No cost of its own since v3.1.1: it goes in the rewrite that copies
  the metadata back (until then a rewrite of its own, 0.5-0.9 s per file).
- If the entry cannot be written the file is still a good ZIP: the line is a `WARN` ending
  in `[history not written]`, never an `ERROR`. Since 3.4.1 the entry is read back from the written file: in rare files with
  damaged XMP (a property given twice, or nothing but zero bytes) ExifTool leaves it out without an error, and until then so did the line.

The rest of the metadata is copied from the original. The IPTC times (TimeCreated and the
others) are kept exactly as they were since v3.2: exiftool gives a time without a zone the zone
of the computer it runs on, so until then a Capture One export's `15:02:12` came out
`15:02:12+09:00` in Japan and `-03:00` in Brazil, wherever the photo was taken. Now a time
without a zone stays without one, and one with the camera's zone keeps it.

---

## What a rewritten file carries, and how it is proven (since 3.4.0-dev2)

ImageMagick writes the pixels and carries some metadata on its own; the rest is put back after
it, in the same exiftool command as the History entry:

- **What ImageMagick carried exactly stays as it is**: the XMP packet, every page's ICC profile,
  the IPTC datasets and the Photoshop resources are left out of the copy when the written file
  already holds them byte for byte (measured on 91 real TIFFs: always, except the IPTC block of a
  big-endian file stored as LONG, which is then copied). A Lightroom retouch keeps its
  `crs:HealVersion`; the History entry is added after the source's entries.
  A TIFF whose XMP lives only in its Photoshop block (no XMP tag, 700) gains an XMP tag with the
  same XMP and the History entry: a copy, nothing lost (`copy-exif --compress-zip` does the
  same).
- **The EXIF, GPS and Interoperability directories** are copied by value (`-all:all#`): an
  aperture of f/2.83 stays 2.83, a focal length of 6.62 mm stays 6.62.
- **The tags of every page** (Make, Model, Software, dates, Artist, Copyright, Rating, PrintIM,
  a scanner's private tags such as SilverFast's 35243/35244, a preview or IR page's own tags) are
  carried **byte for byte**, in their own type, by the toolkit's TIFF reader
  (`tiff_workflow/tiffraw.py`): a new directory is written at the end of the new file, never
  into an original.
- **Nothing is invented**: the sRGB primaries and white point ImageMagick writes on every RGB
  page, the EXIF `ColorSpace`/`ComponentsConfiguration`/`ExifVersion` exiftool adds, and (since
  3.4.0-dev19) the version tag it adds to a GPS or Interoperability directory are removed when the
  original did not have them; when it had them they stay with its values. Not removed, because
  they are the TIFF defaults and say nothing new: `Orientation` 1, `ResolutionUnit` 2 and
  `ExtraSamples` 0 (a scanner's infrared channel), which ImageMagick writes where the original had
  no such tag, next to its own `FillOrder` and `PageNumber`.

Then the new file is **compared with its original, tag by tag, in every mode**, before the pixel
checks and long before an original moves (`tw.tiff_metadata_diff`, read independently of the
tools that wrote the file): every tag of every page with the same value -- what a rewrite may
change is one list (`REWRITE_MAY_CHANGE`: how the pixels are stored, FillOrder, PageNumber, and
resolution/orientation on a thumbnail page; X/YPosition since 3.4.0-dev13 come back as they
were; width and height are compared too, since 3.4.0-dev19) -- and every value exiftool reads
but the page tags (compared above), the ICC profiles (compared byte for byte, page by page) and
what it says about the file itself: XMP, the IPTC of every block (also the IPTC inside a Photoshop block, since 3.4.0-dev14), EXIF, GPS, Interoperability,
Photoshop, PrintIM (since 3.4.0-dev14), maker notes, and any other group. A difference is
`ERROR (metadata not carried: <what> - output dropped, original untouched)`: the original stays
where it is, and modes 0/9 archive nothing.

Since 3.4.0-dev14 the tags exiftool does not know are read too (`exiftool -u`). One that sits in
the EXIF, GPS or Interoperability directory cannot be carried -- exiftool copies only the tags it
knows -- so a file with one is refused: `ERROR (metadata not carried: ExifIFD:Exif_0xbeef lost
...)`, the original untouched (until then it was dropped with `OK`; see
[known_issues.md](known_issues.md)). None was found in 160 test TIFFs nor in the 1509 TIFFs of a
real library. Unknown page tags (SilverFast's 35243/35244), IPTC datasets, Photoshop resources,
PrintIM entries and maker-note tags travel with their blocks and pass.

A tag that cannot be carried (a private tag of the IFD type, very rare) gives:
- mode 8 and an in-place swap (modes 2/5): `SKIP (private tags <codes> would be lost - original
  untouched)`, nothing written;
- modes 0/9 and the copy modes: the file is written with `WARN (ZIP ok) [private tags lost:
  <codes>]` (in modes 0/9 the original is in `OLD_TIFFs/`).

**A TIFF with an EXIF, GPS or Interoperability directory on a later page, or inside a SubIFD, is
left alone** (since 3.4.0). exiftool reads such a directory under page 0's names, and its copy
wrote it INTO page 0's: before 3.4.0, modes 0/9 and the copy modes gave page 0 the date (or GPS) of
page 1 or of the SubIFD, with only `WARN (ZIP ok) [private tags lost: 34665]` (34853, 330), and the
comparison above did not see it -- it reads one value per tag ([known_issues.md](known_issues.md)).
Now every mode, `--recompress-zip` and `--dry-run` say, before anything is written:
`SKIP (not rewritten - page 1 has its own EXIF directory (tag 34665), which exiftool reads as page
0's) | <name>` (also `... GPS directory (tag 34853)`, `... Interoperability directory (tag 40965)`,
`page 0 has a SubIFD with its own EXIF directory`, `page 0 has a SubIFD inside a SubIFD`, `page 0 has
a SubIFD that cannot be read`). Exit code 0, the original untouched, nothing in `OLD_TIFFs/`. Safe
Mode's `MULTI` and the `--generate-thumbnail` refusal come first. A SubIFD without such a directory
is the case above (`[private tags lost: 330]`). No camera or scanner file known here has this
shape (none of 160 test TIFFs).

**Damage that is already in a photo is copied with it.** Only ZIP (Deflate) data carries a checksum.
A changed byte inside an uncompressed, LZW or PackBits TIFF usually cannot be noticed: the photo is
compressed as it is, `OK`, and the new file looks sound. A damaged ZIP strip is noticed where a ZIP
file is rewritten (`--recompress-zip`, `--skip-compressed-with-thumb`) and, since 3.4.1, on any page of any TIFF, such as a ZIP
preview behind an uncompressed photo: `ERROR (source damaged: page 1: ... - original untouched)`. A dry run does not look for it.

With a `%` in the name the metadata goes through a container file (`tw_<hex>.mie`); a warning
while it is made refuses the write (`ERROR (metadata container failed - write refused)`), except
exiftool's `[minor]` repairs. Files written by earlier versions: see
[known_issues.md](known_issues.md).

---

## Logging

Logs written to `Logs/compress_tiff_zip/<timestamp>.log` in the current working directory. Each run appends to a new timestamped file. The first line of every backend log names the release, the script and the Python version: `tiff-workflow 3.0.0 | compress_tiff_zip.py | Python 3.13.1`.

Sample output:
```
10:23:45 | INFO | tiff-workflow 3.1.0 | compress_tiff_zip.py | Python 3.13.1
10:23:45 | INFO | Log: Logs/compress_tiff_zip/20240415_102345.log
10:23:45 | INFO | Mode: 3 | Workers: 8 | OutputDir: (in-place/flat) | Staging: disabled | DryRun: False | SafeMode: True | SkipLzw: False | Overwrite: False | DeleteSource: OFF
10:23:45 | INFO | Found: 150 TIFF(s)
10:23:45 | INFO | -- Group: E:\photos\session1 (25 file(s))
10:23:46 | INFO | [1/150] OK (Uncompressed -> ZIP) | DSC_0001.tif
...
10:24:12 | INFO | Done: 142 OK | 5 skipped | 3 multi-page (not touched) | 0 warnings | 0 errors | 150/150 processed
```

---

**A folder that cannot be opened** (the same in `copy-exif` and `thumbnails`):

- the input folder itself: `ERROR (cannot read the input folder) | <folder>`, exit code 1 (since 3.4.1; before, a `WARN` and 0);
- a folder below it: a `WARN`, `cannot read folder (skipped): <folder>`, and the exit code stays 0, for the root of a drive always holds
  some. Look for that line in the log of a scheduled run.

**A folder whose name ends in a dot** (they come from macOS or a network share) is not read: Windows would open another
folder, `roll` for `roll.`. It is `ERROR (folder not read: ... - rename it) | <folder>`, exit code 1 (since 3.4.1), when it or a folder below it holds a TIFF the run
would have taken; a folder without one, or one the run leaves out anyway (`OLD_TIFFs`, `--exclude-folders`), is not reported.
**One that ends in a space** is worked in: Windows takes the space off only at the end of a whole path. So only `--input-dir` that ends with such a folder
is refused, as is one with a name that ends in a dot: `ERROR: input directory not read: ...`, exit code 1.

---

## Multi-Page TIFF Report

When safe mode skips multi-page TIFFs, they are listed at the end:
```
-- Multi-page TIFFs found (not compressed - review manually):
   E:\photos\session2\scan_ir.tif
   E:\photos\session2\layered.tif
```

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
