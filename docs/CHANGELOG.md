# Changelog

Release-level history, moved here from `README.md`. Per-bug technical detail -- what broke, why,
which code path, and which test pins it -- is in [`bugs_fixed.md`](bugs_fixed.md). Downloads are on
the [GitHub Releases page](https://github.com/rsilvabr/tiff-workflow/releases).

> **Numbering.** Sections carry the version the work shipped in. Audit rounds are the stable
> identifier and match the `fix(audit-round-N)` commits: rounds 8-14 shipped as **v2.3**, rounds
> 15-16 as **v2.4**, rounds 17-22 as **v2.5**.

---

## v3.4.1

2026-12-23. `copy-exif`, reviewed from end to end (audit round 63): what it takes from the JPEG, how it writes, and what it says. The other commands write the same files as v3.4.0.

### What you need to do

- **If you used `copy-exif` of v3.4.0 or earlier, read the first entry of [known_issues.md](known_issues.md)**: those versions rounded some EXIF values, put the JPEG's colour tags and resolution on the TIFF, and emptied its Copyright and comment. The page has the commands that find such files. Running `copy-exif` again mends most of it
- **Do a dry run first if you corrected dates in your TIFFs**: the date of the JPEG replaces the TIFF's, as always, and now the line says so (`[date replaced: A -> B]`)
- Close the photos in other programs before a run: a TIFF that is open somewhere, in a viewer too, is an `ERROR` after 1.5 seconds and stays as it was
- With `--fail-on-warn` more runs end with exit code 1: a line that has something to say is a `WARN` now. An ordinary Fuji pair ends in a plain `OK`

### What is copied

- **The camera's values arrive exactly** (f/2.83 was 2.8), and the TIFF's own stay: its resolution (an S3 Pro TIFF went from 300 to 72 dpi with its RAF), its colour tags, `Software` and `ModifyDate`, and its Copyright, Artist, ImageDescription, comment, Explorer's texts and rating when they have a value (every Fuji S3/S5 pair emptied Copyright and comment)
- An empty text or a number that means "unknown" replaces nothing, nor does a lens named `----` or a serial number of zeros. A date comes with its fraction and time zone, a GPS position with its N or S, E or W, or not at all
- **From an edited JPEG only captions, keywords, rating, place and rights come** (XMP and IPTC), each only where the TIFF has none; keywords are joined, and the names of a place come together or not at all. Develop and crop settings, faces, histories and dates stay out. Copyright, Artist, description and rating are decided once for EXIF, XMP and IPTC
- An XMP or IPTC that is damaged, or that ExifTool would spoil by writing it, does not cost the EXIF: that block is left out or as it was, and the line names it (the few exceptions are in [README_copy_exif.md](README_copy_exif.md))
- The line says what it did not say: `[date replaced: ...]`, `[kept the TIFF's own Copyright]`, `[may be another photo: ...]`, a tag that did not arrive. The dry run says it too, but for what only ExifTool's writing shows

### How it is written

- **ExifTool never writes to the photo.** It writes a new file beside it; that file is compared with the photo and the JPEG (the stored picture of every page and every tag that is not copied, byte for byte), and takes the photo's place in one step. A TIFF edited meanwhile stays as it is, and one that was deleted leaves the finished copy. About 0.2 s more per photo of 50 MB
- On a network share a photo that was open in another program could vanish and leave only `<photo>_exiftool_tmp`: not any more
- `--output-dir` works for read-only TIFFs. A TIFF with SubIFDs is an `ERROR`, nothing written
- A JPEG without EXIF is `WARN (nothing to copy: ...)`, one that cannot be read an `ERROR`, and so is a TIFF whose tags cannot be read (it got its EXIF unchecked). A failure gives ExifTool's own reason. A JPEG with a whole EXIF and rubbish around it is read

### All commands

- A damaged ZIP (Deflate) strip on a later page is an `ERROR` in `compress` and `copy-exif --compress-zip`; only the first page's compression decided whether it was looked for
- An edit saved during a run that keeps the size and the date (`exiftool -P`) is seen and stays
- A folder whose name ends in a dot is an `ERROR` and is not read when it holds a TIFF (Windows opened another one by that name), also as `--input-dir`. An input folder that cannot be listed is an `ERROR`, exit code 1
- A History entry that ExifTool left out is said (`[history not written]`), and the padded conversion then leaves the photo as it is
- `tools/move_old_backups.py` never replaces a file it may not look at, and a `--source` that is not there is an error
- A temp folder path (`TMP`) over 260 characters is said at once; until now every command hung without a word

---

## v3.4.0

2026-12-18. The audit release: everything that writes, replaces or deletes a file was reviewed again, in audit rounds 35 to 62. Nothing to relearn: the wizard, the command line and the presets of v3.3.0 work as before. Most of what changed closes rare cases -- made-up or damaged files, a file another program changes during a run, names with `[ ]`, kinds of TIFF that no camera or scanner known here writes. A few of them could lose a photo or its tags; those are the ones [known_issues.md](known_issues.md) lists.

### What you need to do

- **If you used v3.3.0 or earlier, read [known_issues.md](known_issues.md) before you delete any `OLD_TIFFs\` backup.** It lists what earlier versions wrote wrong (most often a tag lost next to the original), how to find those files with one exiftool command, and what to do. Delete OLD_TIFFs itself now keeps the backup of a copy that lost something, and says why.
- `thumbnails --remove` keeps a JPG or PNG thumbnail larger than `--size`: give it the `--size` the thumbnails were made with.
- A manifest line with mode 2 and no Destination is refused: give it a Destination, or use mode 9. A relative path in a manifest is read from the manifest's own folder.
- The padded conversion writes its 8-bit file next to the photo, no longer in `%TEMP%`: the photo's drive needs room for it while it is written.
- `--dry-run` of `compress` and `copy-exif` ends with exit code 1 where the real run would refuse a file (v3.3.0 said 0): a script that reads a dry run's exit code sees the difference.

### Rewrites keep everything, or leave the file alone

- Every rewrite (`compress`, `copy-exif --compress-zip`, the padded conversion) is compared with its original tag by tag, on every page: a scanner's private tags, Lightroom's retouch settings, exact EXIF values, a camera's maker note, IPTC in a Photoshop block. Nothing is invented either. A difference is an ERROR and the original stays as it is.
- Kinds of TIFF that ImageMagick writes wrong are left as they are, with the reason: `SKIP (not rewritten - ...)`, `OK+SKIP-ZIP (...)` in copy-exif. Among them a gray photo with an alpha stored one channel after the other (mode 8 and copy-exif in place lost the picture), gray with 0 = white, CIELab, floating-point and signed samples, and a page that holds more than its header says.
- Every Deflate strip of a copy is inflated to its end before it counts, and `compress` reports a damaged Deflate source instead of rewriting it when its first page is Deflate (a damaged Deflate strip on a later page of a TIFF whose first page is not Deflate is not noticed). Where the copy replaces its source, LZW and PackBits strips are decoded first too.
- A photo whose name has `[ ]` or `{ }` is always read as itself: `--generate-thumbnail` could compress it with the pixels of a twin in the same folder.
- A TIFF with an EXIF, GPS or Interoperability directory on a later page (a thumbnail or preview page) or inside a SubIFD is left alone by `compress` and `copy-exif`, in every mode and in a dry run: `SKIP (not rewritten - page 1 has its own EXIF directory (tag 34665), which exiftool reads as page 0's)`, in copy-exif `SKIP (EXIF not copied - ...)`, exit 0. exiftool reads such a directory as page 0's: earlier versions gave page 0 the date (or GPS) of the other page in `compress`, with only a `WARN`, and wrote the camera's EXIF into that page's own directory too in `copy-exif`, with `OK`. A SubIFD that cannot be read is left alone the same way, with its own reason. [known_issues.md](known_issues.md) says how to find such files; none is known among real photos.
- **`copy-exif` leaves a TIFF's own IPTC as it is when the JPEG brings none** (a camera's JPEG never does): earlier versions rewrote it anyway, and exiftool cut values longer than the IPTC limits (Japanese inside a character), wrote into a rare Photoshop record and merged two IPTC blocks, with `OK`. With a JPEG that brings IPTC it still relabels the TIFF's IPTC in the JPEG's character set ([README_copy_exif.md](README_copy_exif.md)). A Hyper Utility TIFF has no IPTC: nothing changes for it. A TIFF whose IPTC tag and Photoshop block differ is refused by `copy-exif --compress-zip` as `compress` refuses it.

### Nothing compressed, restored or deleted without a check

- `compress` never writes an output under its final name: it lands by one rename, and only over what the run saw there. A photo another program saves, changes or deletes during a run is left as it is when its size or date changed, and the line says so (exit 1). An edit that keeps both is not seen: do not edit photos in a folder while a run works on it.
- `copy-exif` is the exception: ExifTool writes the EXIF into the TIFF itself, without a backup, and nothing is compared afterwards (`--compress-zip` checks the ZIP it makes of that TIFF). `--output-dir` leaves the original alone.
- Ctrl+C puts originals back first. What a killed run left is cleaned up by the next one; a file another program may own is set aside, never deleted.
- Delete OLD_TIFFs deletes a backup only when its copy is proven complete: every page, every tag, every pixel. It never deletes the photo itself, also through a linked folder. Restore with Overwrite never replaces a photo edited since.
- Mode 2 into its own input folder, and copy-exif with `--output-dir` the TIFF's own folder, named by another path (a junction, `subst`, a network name) are refused. A run that leaves an original in `OLD_TIFFs\` with nothing in its place ends with exit code 1.

### Diagnose and the padded conversion

- Diagnose reads the samples itself, every page and every channel: many times faster (45 real 16-bit TIFFs: 104 s before, 5 s now) and with almost no memory. New verdicts say why a file is not offered: `partly padded`, `padded, but not converted`, `not judged`.
- The conversion proves every page before it writes, keeps every tag, and compares the 8-bit file with the original through two readers. A scan whose pages are all padded is converted with its preview and infrared page.

### Speed and messages

- No photo is copied to `%TEMP%` to be read: a photo with `[ ]` in its name is read through a hard link on its own drive.
- Each copy costs about 1 s more per 45 MP 16-bit file (the strip check), and a few seconds per LZW file where the copy replaces its source.
- `compress` and `copy-exif` now take a photo whose name starts with a date and a time in digits (`20190815_201908151430_scan.tif`): v3.3.0 left it out as a temporary file of its own, so such photos get their ZIP and their EXIF on the next run. A real temporary file a killed run left is left out by every command (v3.3.0's Diagnose and `thumbnails` took it for a photo).
- A photo that cannot be opened says why, never `possibly corrupted`; Delete OLD_TIFFs says how far it is; the command lines the wizard shows can be pasted at a `cmd` prompt.

The detailed history follows: the 29 development versions (3.4.0-dev1 to dev29, tags only, never published; audit round 62 came after them and is described above), and [bugs_fixed.md](bugs_fixed.md), rounds 35 to 62.

---

## v3.4.0-dev29

Development version, not published (tag only). Audit round 61, fix pass: the check of round 61 found one blocker.

- **The temporary file a killed run leaves beside a photo with a date in front of its name is left out again**, by every command (`20190815_201908151430_scan.tif.<8 hex>_<12 hex>.tif`). Its name starts with the photo's date, and the rule of 3.4.0-dev27 read only that start: `thumbnails` made a thumbnail of it and Diagnose listed it (the padded conversion then converted it) since 3.4.0-dev27; in 3.4.0-dev28 `compress` rewrote it as a photo, or, the run after a kill, removed it as a leftover and then failed on it (`ERROR`, exit 1), and `copy-exif` listed it. Nothing of a photo was lost or changed. It concerns only photos named `<8 digits>_<12 digits>_...`.

---

## v3.4.0-dev28

Development version, not published (tag only). Audit round 61: the five minors of round 60's check.

- **`compress` and `copy-exif` no longer leave out a photo with a date in front of its name** (`20190815_201908151430_scan.tif`): its name has the shape of a killed run's staged file, with digits only, which the toolkit never writes. compress said `Skipped 1 staged/temp file(s)`, copy-exif nothing; the photo got no ZIP and no EXIF. Since v3.0.0; `thumbnails` and Diagnose already took it
- The filter in [known_issues.md](known_issues.md) for the 16-bit TransferFunction that the padded conversion carried into an 8-bit file finds a GrayResponseCurve and a table on a later page too, and is given for PowerShell as well; the page says how to turn any of its `cmd` lines into PowerShell
- In-process only (the tests): after a pool of workers was stopped, a later run with one worker in the same process took every decode for stopped

---

## v3.4.0-dev27

Development version, not published (tag only). Audit round 60: the six minors of the review of rounds 41-59 as one change.

- **`copy-exif --compress-zip` no longer compresses a TIFF whose tags cannot be read** (a tag given twice, a tag of the newer Exif 3 type): it writes the EXIF and no ZIP, `OK+SKIP-ZIP (the tags cannot be read: ...)`, as `compress` refuses the same file. Every version before let the ZIP take the TIFF's place (`OK+ZIP`; since 3.4.0-dev21 `OK+ZIP [tags not checked: ...]`), and a private tag that nothing carries was lost with it; no such file is known among real photos
- **Diagnose is fast again on LZW and PackBits 16-bit files**: 3.4.0-dev26 decoded each of them in Python before ImageMagick read it again (5 real LZW photos, 650 MiB: 83 s, now 8 s). Diagnose writes nothing, so it no longer decodes: a padded file whose rows hide inside an LZW or PackBits strip is listed as `PADDED` again, and the conversion, which decodes it first, skips it (`SKIPPED: page 0 does not fit its samples ... -- original preserved`), nothing written. The conversion of a padded file still decodes it before it writes, and so do every writer where the original does not outlive the run (its dry run too: it says what the run will), Delete OLD_TIFFs and Restore. **Ctrl+C stops such a decode** at its next block, in the wizard and in the backends: in 3.4.0-dev26 Diagnose's threads went on for 50 s after it. Delete OLD_TIFFs also stops comparing after Ctrl+C: it went on with every pair of the tree first (5 LZW backups: 45 s, now at once)
- **A padded 16-bit file with a TransferFunction is not converted**: `padded, but not converted: its TransferFunction cannot be carried to 8 bits`, and the conversion says `SKIPPED: ... -- original preserved, nothing written`. Its 65,536 values per channel were carried byte for byte into the 8-bit file, where libtiff, and the programs built on it, ignore the tag (since 3.4.0-dev5; with a `%` in the path a TransferFunction of page 0 was refused, `FAILED: metadata not carried`). The same for a GrayResponseCurve or ColorMap of a 16-bit page: a GrayResponseCurve, and a table on a later page (since 3.4.0-dev23), were carried with or without a `%`. Which files, in `cmd` and PowerShell: [known_issues.md](known_issues.md). A real photo with one is still `real 16-bit`
- `thumbnails` no longer makes a thumbnail of the temporary file a killed run left beside a photo (`<photo>.<8 hex>_<12 hex>.tif`), as Diagnose leaves it out; a photo whose name starts with a date of that shape (`20190815_201908151430_scan.tif`) still gets one. (The temporary file of such a dated photo was still taken for a photo, by `thumbnails` and Diagnose, until 3.4.0-dev29)

---

## v3.4.0-dev26

Development version, not published (tag only). Audit round 59: the three minors of round 58's check.

- **A TIFF whose rows hide inside an LZW or PackBits strip is found now.** The toolkit decodes those strips itself (Deflate too), so a strip that holds more rows than its page says is seen, but for the shapes named at the end. Wherever the output takes the photo's place with no copy kept -- `compress` in mode 8, in mode 2 into its own input folder and in mode 5 on a TIFF inside `ZIP\`, `copy-exif --compress-zip` in place -- such a file is refused (`SKIP (not rewritten - page 0 does not fit its samples (a strip holds 4096 bytes once decoded (LZW), and its rows 2048) ...)`); so does the padded conversion. Delete OLD_TIFFs and Restore decode every backup before it can go, and keep such a one (`WRONG_COPY`): 3.4.0-dev25 deleted it, and now say how far they are. Where the copy is written elsewhere and the original stays (modes 0 and 9 keep it in `OLD_TIFFs\`; a copy mode writing to another folder leaves it where it is), the copy is still written, as before: decoding LZW costs a few seconds a file. (Diagnose decoded too, 12 times slower: not since 3.4.0-dev27.) An LZW strip is read as libtiff 4.7 reads it, also past the 4,096th entry of a table with no Clear (its table has 5,119 places), up to a code nobody can read; past its rows such a code ends it (VueScan wrote one). Not seen, by any version: rows hidden past the picture's edge in the padding of a tile or in the last strip, up to a whole strip (writers round both up and leave anything there; ImageMagick leaves the rows of the tile before); an excess that is no whole number of rows or channels and is smaller than its strip, or than 4 KiB where the strip is smaller; an excess under 512 bytes; an excess of zero bytes (taken for padding); a JPEG strip; the LZW of before 1991; a strip whose LZW stops, at a code nobody can read, inside its rows (nobody reads that strip) ([known_issues.md](known_issues.md))
- **The padded conversion's second reader reads LZW and PackBits originals too**: the line `Compared by ImageMagick alone` is gone for them, and reads a strip up to a code nobody can read when that code lies past its rows, as libtiff does (a VueScan scan has one)
- **Three kinds of TIFF that every program reads whole are no longer refused**: RGB that gives four depths for three channels, strips padded to 4 KiB with zeros, a table of strips with one more entry that repeats the last. Such a file with more channels or rows than it says still is
- The report of a Diagnose preset that converts no longer says "set aside by an earlier run" of the file it set aside a line before
- Delete OLD_TIFFs says how much of the backups it decodes, and how far it is every 25 pairs or 30 seconds

---

## v3.4.0-dev25

Development version, not published (tag only). Audit round 58: the four minors of round 57's check.

- **A TIFF whose header does not fit what it holds is never rewritten**, at any depth, where its strips are stored uncompressed (the rows inside an LZW or PackBits strip: 3.4.0-dev26): `compress` in every mode says `SKIP (not rewritten - page 0 does not fit its samples (...): ImageMagick reads only what its header says)`, `copy-exif --compress-zip` writes the EXIF and no ZIP (`OK+SKIP-ZIP`), and Delete OLD_TIFFs keeps the backup of such a file that an earlier version compressed (`WRONG_COPY`). Example: one strip holds 64 rows where the page says 32; the copy held the 32 the header names, and once the backup was deleted the others were lost ([known_issues.md](known_issues.md)). No real photo known here is such a file: 18,206 TIFFs read, none
- **The padded conversion keeps the 8-bit copy of a photo deleted in the instant its ZIP came out larger than the photo**, and names it. It was deleted too, under an `OK` line
- **A Diagnose preset's report lists what the sweep removed or set aside beside the photos** (`WARNING: Set aside ...` for a file another exiftool left, which may be a photo's only whole copy). It was on the screen only. The line says `next to the photos Diagnose found`
- known_issues.md: the filter for the conversion of 3.4.0-dev23 says how to look at the first page (`IFD0`)

---

## v3.4.0-dev24

Development version, not published (tag only). Audit round 57: the three minors of round 56's check.

- **An 8-bit page whose header does not fit what it holds is never converted.** A page that says gray with one channel and holds three, or does not say how many channels it has, beside a padded 16-bit page: 3.4.0-dev23 converted the file and kept a third of that page (the original is in `OLD_PADDED\`; [known_issues.md](known_issues.md)). `SKIPPED: page 1 does not fit its samples: ... -- original preserved, nothing written`
- **A photo deleted by another program in the instant it was being replaced keeps its 8-bit copy**, which is named: `... — the photo is not there any more — its 8-bit copy is kept: ...`. It was deleted too, and the line said "original preserved". A photo deleted while it was checked is no longer said to be "preserved" either
- **The 8-bit file a killed run left beside a photo is removed by the next Diagnose that converts**, an hour after the kill, whether or not that photo is converted again; and by the menu's conversion. Until now it stayed for good once its photo had been converted. Diagnose names every such file it leaves out

---

## v3.4.0-dev23

Development version, not published (tag only). Audit round 56: the padded conversion proves every page first.

- **The conversion of padded 16-bit files to 8 bits proves every page of the file before it writes anything.** Until now it wrote the whole 8-bit file first, and the last check refused it. `SKIPPED: page 2 holds real 16-bit data -- original preserved, nothing written`. What Diagnose said of the file before is not enough
- **A scan whose pages are all padded is converted, with its preview and its infrared page.** It was skipped ("multi-page TIFF with non-thumbnail pages")
- **The 8-bit file is compared with the original by two readers**: ImageMagick, which wrote it, and now also the wizard itself, sample by sample. Where only ImageMagick can (tiles, palette pages ...; LZW and PackBits until 3.4.0-dev26), the line says so
- **Changed: the 8-bit file is written next to the photo, not in `%TEMP%`**, also by a preset saved before. Nothing of the photo is written to another disk any more. A temp folder you name still works; one on another drive is checked byte by byte when its file is copied back
- A photo that is changed while it is converted stays as it is (`FAILED: the photo was changed while it was converted`); the new version used to go to `OLD_PADDED\`
- Ctrl+C during the conversion leaves no 8-bit file behind, and a refused file leaves none in a `magick_alias_...` folder in the root of the drive (since 3.4.0-dev18, for a photo or a temp folder with `[ ]` or `{ }` in its name). What a killed run left beside a photo is removed by the next run, after an hour; Diagnose does not take it for a photo (`thumbnails` made a thumbnail of it until 3.4.0-dev27)
- A photo with `[ ]` or `{ }` in its name is converted without a hard link
- Diagnose reads a TIFF whose uncompressed strips are longer than their rows, or whose one strip has a wrong size in the table, as other programs do: 3.4.0-dev22 called it `ERROR: damaged`
- A file that does not say how many channels it has, or whose header does not fit what it holds, is `not judged: page 0 does not fit its samples: ...`: it could be listed as padded while it held real 16-bit data (the conversion refused it)
- Ctrl+C stops Diagnose at once, also in the middle of a large file, and no made-up file can hold it for minutes any more (3.4.0-dev26 went on decoding LZW and PackBits files after it; 3.4.0-dev27 stops that too)

---

## v3.4.0-dev22

Development version, not published (tag only). Audit round 55b: Diagnose reads the samples itself, every page of them.

- **Diagnose is many times faster, and needs almost no memory**: a real 16-bit photo is settled by its first 64 KB, without ImageMagick. 45 real 16-bit TIFFs (half of them over 100 MB), one after the other from an SSD: 104 s before, 5 s now; for half of them 2.1 s and 1.6 GB of memory each before, 0.01 s and 32 MB now. A padded file is still read whole: 2.6 s before, 0.9 s now. Nothing is written and nothing is copied to `%TEMP%`
- **It looks at every page and every channel.** A scan whose infrared or preview page holds real 16-bit data, a photo with real colour under transparent pixels, and a real gray photo with an opaque alpha stored one channel after the other were listed as padded. (The conversion refuses them since 3.4.0-dev20.) New lines: `partly padded: page 0 padded, page 2 real 16-bit`, and `real 16-bit (the low byte of every sample of page 0 is 0)` for 8-bit data times 256, which is never converted
- **A padded file that the conversion would refuse is not offered any more**: `padded, but not converted: page 0 is gray with 0 = white ...`. The report lists them with the reason. (One kind is offered again since 3.4.0-dev27, which does not decode in Diagnose: a file whose rows hide inside an LZW or PackBits strip; the conversion decodes it first and skips it, nothing written)
- A damaged TIFF (a strip that does not inflate, has another size or lies outside the file) is an error, never a verdict. So is a real photo that was cut short
- The verdicts of earlier versions are checked again, once. The list of verdicts is saved every 30 seconds instead of every 25 files
- Before the first result, Diagnose no longer reads the image size of every file
- Delete OLD_TIFFs and Restore no longer need a hard link of a photo in a folder with `[ ]` in its name, only of one whose own name has them: ImageMagick takes the folders of a path as they are
- `thumbnails` makes no picture of a gray page of 24 to 32 bits that ImageMagick reads as a negative (0 = white) or as its alpha (planar): it did again in 3.4.0-dev21, with `OK`
- Restore OLD_TIFFs no longer says that an `x.tif` is `not the compressed copy` of the `x.tiff` it put back when it cannot know: `if it is the compressed copy ..., it is a wrong one`

---

## v3.4.0-dev21

Development version, not published (tag only). Audit round 55a: no backend rewrites a TIFF that ImageMagick writes wrong.

- **`compress` and `copy-exif --compress-zip` refuse the kinds of TIFF that ImageMagick writes wrong.** It reads the source and the copy wrong in the same way, so every check passed and the line said `OK`. A gray photo with an alpha or an infrared, stored one channel after the other (`PlanarConfiguration` 2), came out as that alpha: **in mode 8 and in `copy-exif` in place the photo was lost**, in every version before this one. Now the file is left as it is, in every mode: `SKIP (not rewritten - page 0 is gray with an alpha or another extra channel, stored one channel after the other ...)`, exit 0. `copy-exif` writes the EXIF and leaves the TIFF uncompressed: `OK+SKIP-ZIP (...)`. All these files are rare
- **So is a gray file with 0 = white (MinIsWhite) that came out as a negative**: with an extra channel, marked `PlanarConfiguration` 2, or of another depth than 1, 8 or 16 bits (12-bit scans, for example). The ordinary 1-, 8- and 16-bit ones are written as always
- **So is a TIFF with whole-number samples of 24 bits or more** (gray, RGB or CMYK): ImageMagick keeps 23 bits of them, and some values came back changed, with an `OK` (at 32 bits it was an ERROR, and is this SKIP now). We know no camera or scanner program that writes one
- **A CIELab TIFF is not rewritten any more**: ImageMagick writes every a or b of -1 as 0. You cannot see the difference, but the copy was not the photo. Nor are a palette TIFF marked Planar or with an extra channel that is not an alpha, an alpha at an odd depth (gray of 1 or 4 bits, RGB of 10), and YCbCr of another depth than 8 or 16 bits: modes 1-7 wrote a wrong copy of those, the original stayed
- **Delete OLD_TIFFs keeps the original of a copy an earlier version made of such a file**: `MISMATCH ... WRONG_COPY (...)`. It took the copy for complete and deleted the only picture. Restore OLD_TIFFs keeps both files and says why
- `thumbnails` makes no picture of a page that ImageMagick reads as another one: `SKIP (no thumbnail: page 0 is gray ...)`. A photo with an opaque alpha got a blank white JPEG
- Which files earlier versions wrote wrong, and what to do: [known_issues.md](known_issues.md)
- `copy-exif --compress-zip` compares the size and the metadata of the ZIP with the TIFF before it takes its place, as `compress` does: `ERROR (metadata not carried: ...)`. Both accept one change that loses nothing: the resolution inside a Photoshop block becomes the TIFF's own (it happens in a path with a `%`, when the JPEG's resolution was just copied). A TIFF whose tags cannot be read for that was still compressed, `OK+ZIP [tags not checked: ...]`; since 3.4.0-dev27 it gets no ZIP
- `copy-exif` says why it cannot write a TIFF: `ERROR (exiftool EXIF) | <photo> | it is read-only`, or `it is open in another program`. With `--output-dir` it said `it is not there any more`, which was not true
- Delete OLD_TIFFs says `REAL_16BIT` only where 16-bit data is lost; an 8-bit copy that was edited, or could not be checked, is `COPY_IN_8_BITS`
- `thumbnails --remove` holds the file open while it is measured, so another program cannot swap it in that moment
- The padded conversion refuses a file whose pages cannot be read at that moment; until now it went on

Not changed yet: Diagnose still looks at the first page only, so it can list a file as padded that the conversion then refuses (every page since 3.4.0-dev22).

---

## v3.4.0-dev20

Development version, not published (tag only). Audit round 54: the padded conversion refuses every file it would change for real.

- **Diagnose's conversion of padded 16-bit files to 8 bits compares every page, and every sample of it.** It compared the visible colour of the first page: real 16-bit colour under fully transparent pixels, and a real 16-bit preview page behind a padded photo, were rounded to 8 bits while the file's history said `pixel-identical`. Such a file is now refused and stays as it is: `SKIPPED: ... page 1 holds real 16-bit data`. Which files an earlier version changed, and what to do: [known_issues.md](known_issues.md)
- **Files that ImageMagick's compare cannot judge are refused before anything is written**: signed 16-bit samples (they were converted, and every value moved), transparency stored multiplied into the colour, Lab and YCbCr at 16 bits, 1-bit and 32-bit pages. So is a gray file with 0 = white (MinIsWhite) and an alpha or another extra channel, or marked `PlanarConfiguration` 2: ImageMagick writes it as a negative; and a gray file with an extra channel that is stored one channel after the other (`PlanarConfiguration` 2): ImageMagick writes the last channel in place of the picture, and an 8-bit blank white file took the photo's place. A file with no 16-bit page (an old Diagnose verdict) is left alone
- **Delete OLD_TIFFs lets the 16-bit original of an 8-bit copy go only when every page of the original itself is proven padded**, a preview page included. Until now it took the copies above for complete and deleted their originals. They are kept now: `MISMATCH ... REAL_16BIT (page 0 of this backup holds real 16-bit data ...)`
- Restore OLD_TIFFs with Overwrite puts the original back over such a copy: `OVERWRITE (its copy had lost 16-bit data)`, or `(... 16-bit data and metadata)`. A copy that was also edited is kept, as before
- Files that are padded are converted exactly as before, with transparency, an infrared channel, CMYK and a thumbnail page too
- **A photo that cannot be opened is no longer called `possibly corrupted`**: the line says why, `ERROR (cannot be opened) | <photo> | its path is too long (260 characters, Windows allows 259)` or `you have no permission to read it, or another program holds it open`. The same reason is in the messages of thumbnails, Diagnose, the padded conversion and Delete OLD_TIFFs, and after `cannot detect compression`
- A photo whose path is short only once a `..` in it is resolved is refused too when the path as written is too long for ImageMagick: for a name with `[ ]` it opened the twin

Not changed yet: Diagnose still looks at the first page only, so it can list such a file as padded; the conversion then refuses it. `compress` and `copy-exif --compress-zip` still do both: **a gray file with an extra channel, stored one channel after the other, loses its picture** (mode 8: the photo is lost), and one with 0 = white and an extra channel, or marked Planar, comes out as a negative (no sample is lost). They refuse such files since 3.4.0-dev21. Which ones they are, and what to do, in [known_issues.md](known_issues.md).

---

## v3.4.0-dev19

Development version, not published (tag only). Audit round 53: no backend reads another photo than the one it was given.

- **`--generate-thumbnail` compressed the WRONG photo where a file name with `[ ]` or `{ }` had a twin in its folder**: for `a[1].tif` next to `a1.tif` ImageMagick opened `a1.tif`, the output was made from it, and the check compared `a1.tif` with itself: `OK`, exit 0. In mode 8 the photo's own pixels were then in no file. Every version before this one; how to find such folders: [known_issues.md](known_issues.md). Such a name is now always given to ImageMagick in the one form it opens as written; nothing is linked or copied for it. The same in `thumbnails` (the thumbnail of the other photo; `--remove` asked the other file's size), in the sample that chooses the predictor and in every pixel check
- **A photo that ImageMagick cannot open and whose name has `[ ]` or `{ }` is refused**, where ImageMagick would open a twin: a path of 260 characters or more, a file whose permissions deny reading, one gone meanwhile. At 260 and 261 characters `copy-exif --compress-zip` in place wrote the twin over the photo, `OK+ZIP`, with no backup, and mode 2 wrote a wrong copy, both without thumbnails
- Path lengths are counted as Windows counts them: an emoji or a rare kanji is two, not one. The wizard's page count and padded conversion refuse the same names
- **Mode 8 compresses such a photo too without thumbnails**: the check read the twin, so a healthy copy was refused (`pixel check failed`)
- The metadata check of every rewrite compares the width and height of each page: ImageMagick calls a picture and a cut of it identical where the part cut off is a flat border
- `thumbnails --remove` judges a file by its largest page: a TIFF named `*_thumb.tif` with a small first page and a photo behind it is kept
- **A read-only `.tiff` gives a read-only `.tif` in mode 8**, as modes 0 and 9 already did
- **Mode 8 with `--delete-source` names the `.tiff` files it does not delete** because their `.tif` was there before the run: `NOTE: N .tiff source(s) not deleted ...`. Until now every later run said `SKIP (exists)` and nothing else
- `--delete-source` with another mode than 8 is said to be ignored: `DeleteSource: ignored (mode 8 only)` and a WARN. It never deleted anything there, but the log said `DeleteSource: ON`
- **A dry run says the SKIP of a floating-point TIFF** (it said `DRY (Uncompressed -> ZIP)`), and names the staging folder, not the output folder, when that is the one that cannot be made
- `RESTORE FAILED` says why when something else is already in the photo's place
- **A copy no longer gains a GPS or Interoperability version tag** the photo did not have; Delete OLD_TIFFs kept the backup of each such copy
- **Delete OLD_TIFFs keeps the backup of a copy whose ColorSpace, ComponentsConfiguration or ExifVersion somebody added by hand**: any value was taken for one that earlier versions wrote
- The metadata check refuses a file when exiftool answers without one tag for it: an empty answer for the original read as "nothing to lose"
- A two-page TIFF whose pages hold their IPTC in a Photoshop block no longer gets the IPTC a second time on its second page
- Restore OLD_TIFFs no longer calls a copy "also edited" when its tags could not be read, and says when it reads a photo's name (`IMG_20190815_143000.tif`) as a dated backup of another one
- `tools/move_old_backups.py` sees a `--dest` inside its `--source` also when one is written with `\\?\`, and says what would go wrong in each case
- The wizard's menu and questions say the same of mode 8: each TIFF is replaced in place by its compressed copy, with no backup. The menu said "next to each file"
- The command lines the wizard shows have the quotes a path with spaces needs: they can be pasted at a `cmd` prompt

For the release notes: a manifest preset whose CSV has a mode 2 row without a Destination (or with its Source as Destination) stops running since 3.4.0-dev17; the message names the row.

---

## v3.4.0-dev18

Development version, not published (tag only). Audit round 52: the wizard's aliases, relative folders, exclude folders.

- **No photo is copied to %TEMP% just to be read**: Delete OLD_TIFFs, Restore, Diagnose and the padded conversion wrote a whole copy of every TIFF with `[ ]` in its path to %TEMP% (C:) when the photos are on another drive -- ImageMagick cannot read such a name with a page number. The stand-in is now a hard link on the photo's own drive, in a hidden `magick_alias_*` folder in the drive's root, gone when the wizard ends. Four real scans through Delete OLD_TIFFs: 495 MB written to %TEMP% before, none now. A drive that cannot hold a hard link (FAT, exFAT, some network shares) keeps the copy, and the wizard says so once
- **Nothing but the wizard's own temporary files is deleted in a `magick_alias_*` folder**, in %TEMP% and in a drive's root, by the clean-up of a killed wizard's folder and at the wizard's end: a file of yours in it stays, and so does a link that is the last name of a photo that was deleted or moved to another drive meanwhile. A NOTE names the folder. (Until 3.4.0-dev17 every file in such a folder in %TEMP% was deleted.) Keep nothing in a folder of that name
- **A TIFF named `a{1,2}.tif` next to `a1.tif` is read as itself** by those four: ImageMagick takes `{ }` for a pattern too
- **The Output folder (mode 2) and the Staging folder typed on the review screen are kept as full paths**: a relative one was saved in the preset as typed, and the same preset started by the Task Scheduler wrote below `C:\Windows\System32`. (The Thumbnails output folder stays relative: there it is a folder next to each TIFF)
- **A relative Source or Destination in a manifest is read from the manifest's own folder**, as in jxl-photo, and the run says which ones; it was read from the folder the wizard was started in. `..` is refused, as before
- **A path typed as "Exclude folders" or "Only folders named" is refused at the answer**: it was remembered, ended the wizard with a traceback on a manifest run, and failed every later run. One remembered by an earlier version is said and dropped; a manifest saved with one is refused with the reason
- **Thumbnails: Remove no longer gets the Exclude folders of an earlier Create** (`b` and then Remove): the command line carried an option the screen did not show
- **Ctrl+C**: the backend is stopped first and the sentence printed after, with Ctrl+C held meanwhile (a third Ctrl+C at the wrong moment left it running); a Ctrl+C during a print no longer drops the backend's next lines from the screen
- **compress and copy-exif `--dry-run`** say the ERROR of the real run, exit 1, where the output folder (or `OLD_TIFFs`, or the staging folder) cannot be made because a file has its name, and, with `--overwrite`, where a folder has the output's name or another program holds that file open
- **Modes 0/9 look for a file named `OLD_TIFFs` before they compress**, not after
- **Mode 2**: `--output-dir` is the input folder however it is typed (`E:/roll/`, `E:\roll\.`): those spellings were refused since 3.4.0-dev17. A file that `--exclude-folders` leaves out, or a backup, is never an ERROR because its folder cannot be compared with the output folder
- Delete and Restore OLD_TIFFs say which linked folder they did not search, when the system cannot tell where the link leads

For the release notes ("changed behaviour"):
- The wizard makes a hidden `magick_alias_*` folder in the root of the photos' drive while it checks photos with `[ ]` in their path, and removes it at the end
- A relative Source or Destination in a manifest CSV is read from the CSV's own folder; until 3.4.0-dev17 it was read from the folder the wizard was started in
- A preset saved from the review screen holds full paths for the output and staging folders
- `--dry-run` ends with exit 1 when an output folder cannot be made or an existing output could not be replaced

---

## v3.4.0-dev17

Development version, not published (tag only). Audit round 51: mode 2 -- the output is, or is inside, the input.

- **The input folder named another way is refused as mode 2's output** (a junction, a `subst` letter, a mapped drive and its UNC name, an 8.3 name): each photo got a `_v2` copy next to it, and with `--overwrite` the photo itself was replaced as an "earlier output", without the pixel gate and with a new date. Now `ERROR (the output is this file by another path - refused)`, exit 1, the photo as it is -- in every copy mode (1-7), with and without `--overwrite`. The backend and the wizard ask the system the same question (`tw.same_file`); a read that fails refuses
- **Mode 2 does not read its own output folder back**: with the wizard's default `<input>\ZIP_flat`, a repeat read the earlier copies as input, and with `--overwrite` refused every photo as "would replace another source file of this run". A run now says `Left out N file(s) in the output folder ...`. (`Numbered` still adds a `_v2` set on a repeat into the same folder, inside or outside the input: that is its documented rule for a name already on disk)
- **The wizard no longer starts mode 2 into its own input folder**: an output folder set for one folder and kept after `b` is checked against the new folder (it goes back to `<folder>\ZIP_flat`, said), and `d`, `s` and `r` check the pair once more
- **A manifest row with mode 2 and an empty Destination (or Destination = Source) refuses the manifest**, with the row's number -- it ran in place with no backup after a "Note"; a manifest preset reads the CSV again and is refused too. A compress preset saved earlier runs as it was saved, with the backend's WARN
- **copy-exif never writes over its own TIFF through another path**: `--output-dir` the TIFF's own folder named another way (a junction, a `subst` letter, a UNC name) made the "copy" land over the TIFF with `--overwrite` (with `--compress-zip`, an uncompressed TIFF became Deflate). Now `ERROR (the output is this file by another path - refused)`, exit 1, the TIFF as it is
- **copy-exif never replaces another photo of the same run**: `--input-dir "A;B" --output-dir B --overwrite` with the same TIFF name in both folders put A's photo over B's, exit 0, and B's was in no file. Now `ERROR (would replace another source file of this run - refused)`, exit 1, as compress says. To find the runs that did it: [known_issues.md](known_issues.md)
- **copy-exif `--dry-run` says the refusals of the real run** (same ERROR lines, exit 1), where it said `DRY (EXIF)`, exit 0
- **Delete OLD_TIFFs never deletes the photo itself**: with `OLD_TIFFs` a junction to the photo's own folder, the photo was compared with itself, "verified" and deleted -- the only copy. It is KEPT with the reason; `tools/move_old_backups.py` had the same hole. Delete and Restore no longer walk such a junction into itself
- **Mode 2: a folder the system cannot compare with the output folder is an ERROR**: its TIFFs are left out (one may be the output), and the run ends with exit 1 instead of "No TIFF files found", exit 0

For the release notes ("changed behaviour"):
- A manifest line `"<folder>",,2` (mode 2, empty Destination) is refused; give it a Destination or use mode 9
- Mode 2 with its output folder inside the input folder no longer compresses TIFFs that are inside that output folder
- Mode 2 into the input folder by another path (junction, `subst`, UNC) is an ERROR, where it made `_v2` copies or, with `--overwrite`, replaced the photo
- copy-exif with `--output-dir` the TIFF's own folder by another path is an ERROR, where it skipped the TIFF or, with `--overwrite`, wrote over it (v3.0.0 to v3.3.0: deleted it)
- copy-exif with `--overwrite` and an `--output-dir` that is one of the input folders refuses the TIFFs whose name is taken there by another photo of the run
- copy-exif `--dry-run` ends with exit 1 when the real run would refuse a file

---

## v3.4.0-dev16

Development version, not published (tag only). Audit round 50: the copy modes write through a temp sibling.

- **Modes 1-7 never write under the output's final name**: without `--staging-dir` ImageMagick wrote `ZIP\X.tif` itself, so a killed run (or Ctrl+C in an older wizard) left a broken or tagless `X.tif` there that every later run skipped as "exists", exit 0; two runs into one folder wrote the same file and both said OK. The file is written as `X.tif.<run id>_<hex>.tif`, checked, and only then renamed to `X.tif` -- a rename that never replaces: a file another run saved there meanwhile stays, and this run says `ERROR (the destination appeared during the run - not replaced)`, exit 1. To find the broken copies an earlier killed run left: [known_issues.md](known_issues.md)
- **`--overwrite` replaces the file the run saw at the destination, nothing else**: a different photo saved there before the landing stays (`ERROR (the destination changed during the run - not replaced)`), in every mode and in copy-exif
- **A folder that cannot be made is that file's ERROR, not FATAL**: a FILE named `ZIP` or `OLD_TIFFs` in one folder ended the whole run there, every run (`ERROR (cannot create the output folder)` / `ERROR (keep original) ... could not create OLD_TIFFs`; copy-exif too)
- **No more empty `ZIP\ZIP\`**: the output folder is made when a file is written into it, not for every planned file -- a second mode 3 run left an empty `ZIP\ZIP\` in each folder
- **The path-length check counts the temp name (+26 characters) for every write**, also for a landing from a `--staging-dir`: a destination of 234-259 characters is refused before anything is written (the longest TIFF path of the owner's library is 140)
- A name the plan saw free and taken by another run before this one's worker looked is the same ERROR (exit 1), no longer `SKIP (exists)` with exit 0; across drives a taken name is seen before the file is copied
- **Restore OLD_TIFFs never replaces a file saved in the photo's place while it runs** (a place it saw empty; or a file it compared and that changed before the rename): `FAILED` / `KEPT`, both files as they are

For the release notes:
- Copy modes (1-7) write through a temporary name: a killed run never leaves a broken file under the photo's name, and two runs into one folder never mix their files
- `--overwrite` replaces only the file that was there when the run looked
- A `ZIP` or `OLD_TIFFs` that cannot be made fails its folder's files, not the whole run; no empty `ZIP\ZIP\`

---

## v3.4.0-dev15

Development version, not published (tag only). Audit round 49: leftovers.

- **A Google Pixel TIFF is no longer refused with a false "lost"**: exiftool, reading two files in one process, answered the Pixel maker note short for the second; each file is read by an exiftool of its own now (round 48's checker, m1)
- **Another program's `<photo>_exiftool_tmp` is never deleted**: it can be the only whole copy of a photo whose copy-back was killed. It is renamed `<photo>_exiftool_tmp.<run id>.leftover` and reported, the photo's ERROR line names it, and every later run says how many such files it sees; nothing deletes them
- **The stop clean-up of modes 0/9 never deletes the file at the destination** (it removed anything but a verified ZIP, a photo another program saved there too); the original goes back only to a free name, else it stays in `OLD_TIFFs`, said by name. A name taken between the two renames leaves no temporary copy behind
- **Wizard: the ImageMagick alias of a read-only TIFF in a `[ ]` folder is removed** (Delete OLD_TIFFs, Restore, Diagnose and the padded conversion left one per file -- a whole copy on another drive), without touching the photo's read-only attribute; the alias folders a killed wizard left are removed by the next run
- **Restore OLD_TIFFs puts back `x.tif` and `x_<date>_<time>.tif`**, two photos compressed apart (both were kept as "claimed")
- **Delete OLD_TIFFs releases the backup of a camera TIFF rewritten with `--generate-thumbnail`** (its unmarked thumbnail is judged by the one thumbnail rule); refuses a time typed back that is no clock time (`99:99` passed); and refuses a float pair also when its first reading failed
- **The padded 16 -> 8-bit conversion refuses a float file and a damaged Deflate source**, as compress does
- Mode 8 says what an earlier mode 8 run left in a `_cs8_<id>` folder (`NOTE: N file(s) (X GB) left by an earlier mode 8 run in ...`, never removed); Ctrl+C also removes exiftool's temp file of a temp file; a temp copy of a temp copy an older version left is swept; the sweeps' lines no longer claim "an interrupted run" left the files
- `docs/known_issues.md`: the filter for the unknown EXIF / GPS tags listed a file with an unknown tag in any group (round 48's checker, m2); it asks each tag's own group now (0 of the 160 test TIFFs)

For the release notes:
- A file another program's exiftool left next to a photo (`<photo>_exiftool_tmp`) is set aside as `.leftover`, never deleted
- Ctrl+C in modes 0/9 never deletes what is at the photo's name
- Delete OLD_TIFFs releases the backups of camera TIFFs rewritten with `--generate-thumbnail`; Restore puts back two photos whose names differ by a date stamp

---

## v3.4.0-dev14

Development version, not published (tag only). Audit round 48: what the metadata gate reads.

- **A tag ExifTool does not know, in the EXIF or GPS directory, is no longer dropped with OK**: the gate reads such tags now (`exiftool -u`), and since exiftool cannot carry them, a file that has one is refused (`ERROR (metadata not carried: ExifIFD:Exif_0x... lost)`), the original untouched; Delete OLD_TIFFs keeps the backup of a copy that lost one. None was found in 160 test TIFFs nor in 1509 TIFFs of a real library. [known_issues.md](known_issues.md)
- **The gate compares every group exiftool reads**, but a named few (the page tags and ICC profiles it compares itself, what exiftool says about the file): the IPTC inside a Photoshop block and PrintIM were not compared at all. A source whose IPTC tag and Photoshop block hold DIFFERENT IPTC lost the block's (ImageMagick writes the tag's into the block): refused now. Delete OLD_TIFFs keeps tolerating the IPTC record versions and the duplicated IPTC older versions wrote, in every IPTC block
- **copy-exif no longer damages the IPTC of a TIFF that has it only in its Photoshop block** (Sony Edit / Exposure X): it copied it onto itself as a new IPTC tag without the character set (`???`) and without the times, and with `--compress-zip` that tag replaced the block's -- the text was gone, `OK+ZIP`. v2.9.1 to 3.4.0-dev13. [known_issues.md](known_issues.md)
- `docs/known_issues.md`: the rounded page position was 3.4.0-dev2 to dev12 only (development versions; v3.3.0 kept it), and its filter lists a file with one of the two positions (`-m`) (round 47's checker, m1/m2)

For the release notes:
- copy-exif no longer garbles the IPTC (`???`) of a TIFF whose IPTC lives in its Photoshop block (Sony Edit / Exposure X), nor loses it with `--compress-zip` (v2.9.1 to v3.3.0)
- A TIFF with an EXIF or GPS tag ExifTool does not know is refused instead of losing that tag (every version; none known among real files)
- The metadata check also compares the IPTC inside a Photoshop block and PrintIM

---

## v3.4.0-dev13

Development version, not published (tag only). Audit round 47: what the rewrite writes.

- **A TIFF whose IPTC lives only in its Photoshop block keeps it as it is**: Sony's Edit / Exposure X exports came out with the IPTC written a second time (its own IPTC tag) and the record versions added to the Photoshop block's copy, and Delete OLD_TIFFs then kept the backup for ever ("edited after it was written?"). The Photoshop block now goes through byte for byte with nothing added, and Delete OLD_TIFFs releases a copy an earlier version wrote that way. [known_issues.md](known_issues.md)
- **A page's XPosition / YPosition comes back exactly**: ImageMagick rounded them to whole pixels (1.2345 in -> 1.2333 at 300 dpi) and nothing compared them; they are compared now
- **No ExifVersion is added** to an EXIF directory that had none (Photoshop CS6, Windows Photos, SilverFast r9)
- Measured and left: a big-endian SilverFast scan whose IPTC ImageMagick cannot carry still gains `ApplicationRecordVersion` (exiftool writes it back); Delete OLD_TIFFs does not count it, as since 3.4.0-dev7
- `docs/known_issues.md`: a float TIFF rewritten before 3.4.0-dev12 is put back from `OLD_TIFFs\` by hand -- Restore keeps such a pair (round 46's checker, m1)

For the release notes:
- A TIFF with its IPTC in the Photoshop block (Sony Edit / Exposure X) keeps it exactly, without a second copy
- No ExifVersion is added to an EXIF that had none (the rounded page positions were a development-only bug, 3.4.0-dev2 to dev12: not for the notes; round 47's checker, m1)

---

## v3.4.0-dev12

Development version, not published (tag only). Audit round 46: float TIFFs and the sample layout.

- **A floating-point TIFF is never rewritten**: ImageMagick carried float samples through a float of its own -- about 0.01% of float32 samples moved by one ulp, every float64 sample moved -- and its pixel compare called the result identical, so modes 0, 8 and 9 replaced the original. Now a file with any float page is `SKIP (not rewritten - floating-point samples: ImageMagick would round them)` in every mode (exit 0), `OK+SKIP-ZIP` in copy-exif `--compress-zip`, and Delete OLD_TIFFs keeps such a pair (`FLOAT_SAMPLES`). [known_issues.md](known_issues.md)
- **A TIFF whose BitsPerSample holds one value for several samples is compressed**: the shorthand (`16` for a 16-bit RGB file) was compared with the copy's `16,16,16`, and every run refused the healthy file (`ERROR (sample layout changed ...)`, exit 1)
- **`--generate-thumbnail` never drops a MASK page**: a page marked REDUCEDIMAGE and MASK at once (SubfileType 5 or 7) was taken for a thumbnail (round 45's checker, m1)
- `pixel_identical` documents what it cannot see (the colour under alpha 0, a float sample moved by one ulp); no writer of the toolkit reaches either now
- Development: the real-photo battery has a C20 section, mode 8 `--generate-thumbnail` on real files: a camera TIFF and a Capture One export rebuilt, a scanner TIFF whose preview holds an ICC refused

For the release notes:
- Floating-point TIFFs are skipped (never rewritten): ImageMagick would round their samples
- A TIFF with a single BitsPerSample value for its samples is compressed instead of refused on every run

---

## v3.4.0-dev11

Development version, not published (tag only). Audit round 45: what a rewrite may drop or heal.

- **`--generate-thumbnail` drops only a thumbnail**: the file is rebuilt from page 0, and every other page was dropped when it was marked REDUCEDIMAGE OR merely smaller than page 0 -- a second photo, a page of a document, a page marked REDUCEDIMAGE at any size, all replaced by a 256 px thumbnail with `OK ... [thumb replaced]` (in mode 8 the page existed nowhere any more). Now a page goes only when it is a thumbnail: marked REDUCEDIMAGE and smaller than page 0 on both sides, or a camera's unmarked thumbnail (smaller, at most 512 px on its long side), and in both cases it holds nothing of its own (an ICC profile or a scanner's tag keeps it). Anything else: `ERROR (--generate-thumbnail refused) | <name> | would drop page N (WxH[, tags ...]): not a thumbnail`, exit 1, the file untouched. [known_issues.md](known_issues.md)
- **A damaged Deflate source is never rewritten**: `--recompress-zip` (and `--skip-compressed-with-thumb --generate-thumbnail`) read a Capture One ZIP with one damaged strip through libtiff, which does not check it, and wrote the damaged pixels as a valid ZIP with an OK -- the original, damaged but recoverable, was replaced. Now every strip of a Deflate source is checked before it is rewritten (about 1 s per 200 MB; not in a dry run): `ERROR (source damaged: <reason> - original untouched)`, exit 1 on every run until the file is repaired or excluded. Delete OLD_TIFFs and Restore keep a pair whose backup is damaged (`BACKUP_DAMAGED (the backup is damaged: ... - both kept)`)
- Development: the real-photo battery run with one lane names it in its report and default scratch, so the two lanes can run as two processes at once; C15 stages on `TW_SECOND_VOLUME` when it is set, and C15/C18 say when that folder is on the scratch's drive (it was, on the owner's machine: C18 never crossed volumes)

For the release notes:
- `--generate-thumbnail` replaces only a real thumbnail page; a file with any other extra page is refused (an ERROR), never rebuilt without it
- A Deflate TIFF whose data is damaged is reported (`source damaged`, exit 1) instead of being rewritten over the original; Delete OLD_TIFFs keeps a damaged backup

---

## v3.4.0-dev10

Development version, not published (tag only). Audit round 44: Restore OLD_TIFFs puts an original
back only over its own compressed copy.

- **Restore with Overwrite never replaces a photo edited after it was compressed**: "Overwrite existing files in parent folder?" replaced whatever was in the place -- a photo retouched and saved over its compressed copy (the only copy of the new version), keywords and a rating a catalogue wrote into the copy. The question is now "Put the originals back over their compressed copies?", and each file in the place is compared with its backup first (the check of Delete OLD_TIFFs): its compressed copy -> `OVERWRITE`; a copy that lost metadata to the backup and differs in nothing else -> `OVERWRITE (its copy had lost metadata)`, the remedy [known_issues.md](known_issues.md) gives (a keyword you only removed from the copy yourself reads the same way, and comes back); anything else -> `KEPT (differs from its backup: <reason>)`, nothing moves -- also a copy that lost metadata AND was edited (keywords, a rating, a caption): `KEPT (its copy lost metadata (...) but was also edited (...): compare the two)`. Restore with Overwrite now reads both files of every pair: slower on a big folder
- **A photo compressed twice is not restored as a second photo**: its timestamped backup (`scan_<date>_<time>.tif`) came back under that name, and with Overwrite the place got the OLDER version. Now both backups stay in OLD_TIFFs, listed; a timestamped backup alone goes back to its base name, through the same comparison
- Delete OLD_TIFFs: a copy that lost one of several keywords is said to have LOST metadata ("keep the backup"), not to differ; a value edited to end in "lost" (a title "Paradise lost") is no longer read as a loss

For the release notes:
- Restore OLD_TIFFs with Overwrite puts an original back only over its own compressed copy (or one that lost metadata to it and was not edited); a file edited since is kept and said
- A photo compressed twice keeps both backups in OLD_TIFFs instead of coming back as two photos

---

## v3.4.0-dev9

Development version, not published (tag only). Audit round 43: copy-exif lands only where it
saw nothing; the wizard waits for the backend after Ctrl+C.

- **copy-exif `--output-dir` never replaces a photo saved there during the run**: the copy (and its ZIP with `--compress-zip`) took its name with a rename that replaces -- a file another program, or another copy-exif run into the same folder, saved there meanwhile was replaced with an OK. Now it is `ERROR (the destination appeared during the run - not replaced) | <name> | <path>`, exit 1; `--overwrite` replaces only what was there when the run looked. [known_issues.md](known_issues.md)
- **copy-exif never writes onto a file in `--output-dir` it cannot read** (access denied, a share that dropped): it was taken for an empty place and replaced, without `--overwrite`. Now `ERROR (the destination cannot be read - nothing written)`, also with `--overwrite`, as compress since 3.4.0-dev4
- **Ctrl+C in the wizard lets the backend put things back**: the backend was stopped by force at once and its clean-up never ran (mode 8 left its `_cs8_` staging folder, mode 9 temporary files next to the photos). The wizard now says it is waiting, prints what the backend says and waits up to 60 s (`BACKEND_STOP_GRACE_S`); a second Ctrl+C stops it at once

For the release notes:
- copy-exif `--output-dir` no longer replaces a file saved there during the run, nor one it cannot read: an ERROR, exit 1
- Ctrl+C in the wizard waits for the backend to put things back (up to 60 s; Ctrl+C again stops it at once)

---

## v3.4.0-dev8

Development version, not published (tag only). Audit round 42: a file lands only where the run
saw nothing, or on what it may replace.

- **A photo saved at the destination during a run is never replaced**: compress looked at the destination once and landed minutes later with a rename that replaces -- a photo another program saved under that name meanwhile was replaced and the run said OK (mode 8 `--delete-source` and mode 9 of a `.tiff`, every copy mode with `--staging-dir`; two runs into one flat output folder replaced each other's photos). Now such a file is `ERROR (the destination appeared during the run - not replaced) | <name> | <path>`, exit 1; the other file stays as it was and the source in its place. [known_issues.md](known_issues.md)
- **`--overwrite` replaces what was there when the run looked** (owner's answer): a file saved there after that is the same ERROR, never replaced
- Modes 0/9 with a staging folder on another volume copy straight into the temporary file next to the photo (until now a temporary file of a temporary file, 26 characters longer), and a Ctrl+C during that copy leaves no temporary file
- Not yet: the copy modes without a staging folder (magick writes straight to the output's name) and copy-exif's landings -- later rounds of the same audit (3.4.0-dev16 and 3.4.0-dev9)

For the release notes:
- A file saved under the output's name while a run works is no longer replaced: `ERROR (the destination appeared during the run - not replaced)`, exit 1. `--overwrite` replaces only what was there when the run looked

---

## v3.4.0-dev7

Development version, not published (tag only). Audit round 41, the first round of the fixes for
the audit of 2026-12-10.

- **Delete OLD_TIFFs lets the backup of a v3.3.0 copy with IPTC go**: v3.3.0 added `IPTC:EnvelopeRecordVersion` to every file with IPTC it compressed (every Capture One export); 3.4.0-dev6 kept those backups for ever, saying the copy was "edited after it was written?". An IPTC record version the copy gained is no difference now (it holds the IIM's format version, no data of the photo); one it lost or changed still is
- **Delete OLD_TIFFs deletes a read-only backup** (a scan copied from a CD): every run used to fail on it with a green "Done.". A delete that fails is counted: `Done. Deleted N file(s), FAILED M` in red, and the run counts as failed
- **`tools/move_old_backups.py` never deletes a backup that is its own "copy"**: a `--dest` that is the source, inside it or containing it (a junction and a `subst` letter included) is refused with exit 2 before anything is touched, and before every delete the two files are compared as files. Until now such a run deleted every backup, exit 0 -- [known_issues.md](known_issues.md). Read-only backups are moved too, and keep the attribute on the backup drive
- **`thumbnails --remove` reads the size of every file named `*_thumb*`**: a JPG or PNG larger than `--size` (a photo that happens to be called `cover_thumb.jpg`) or one that cannot be read is kept, as a TIFF already was; `--dry-run` makes the same check and lists what the run removes

For the release notes:
- Delete OLD_TIFFs deletes read-only backups, and a run with a failed delete says `FAILED` and counts as failed; it no longer keeps the backups of v3.3.0's copies of Capture One exports
- `thumbnails --remove` keeps a JPG/PNG thumbnail larger than `--size`: pass the `--size` the thumbnails were made with
- `tools/move_old_backups.py` refuses a `--dest` that is, is inside or contains the source (exit 2)

---

## v3.4.0-dev6

Development version, not published (tag only). Audit round 40 (R3b): the wizard's Delete
OLD_TIFFs judges the tags of a backup's copy with the same check every rewrite passes.

- **Delete OLD_TIFFs keeps a backup whose copy lost something**: every tag of every page by value, every XMP/IPTC/EXIF/GPS/Photoshop field and the maker notes of the copy in the parent folder are read back against the backup (the gate compress, copy-exif and the padded conversion pass since 3.4.0-dev2/dev5). Until now it checked only that page 0 "had EXIF", the ICC profile and the XMP/IPTC text: a copy compress wrote before 3.4.0-dev2, which lost a scanner's private tags (SilverFast's 35244), PrintIM, Rating, exact EXIF values or `crs:HealVersion`, let its backup be DELETED -- the only copy of those tags. Strict (owner's decision): such a backup is kept, listed as `MISMATCH` with the first difference, and the run says why and points to [known_issues.md](known_issues.md): keep it
- A copy this version writes lets its backup go, also with a thumbnail added or regenerated (page 0 is compared). A copy whose pages all have the same pixels is judged page by page, a preview page's own tags included (a copy that lost them keeps its backup). A thumbnail page removed is excused only when it held nothing of its own (a private tag, a description: the backup is kept). A thumbnail next to another full-size page (a scanner's IR) is no longer excused: compress never writes that
- What the copy has and the backup has not keeps the backup too: an ICC profile, a SubfileType, an XMP field or IPTC dataset (besides the History entry a rewrite adds) -- as before this version. A copy that lost nothing but differs (edited after it was written) is said as such, not as a copy an old version damaged
- **Behaviour change -- a padded copy can let its 16-bit backup go:** the padded conversion's 8-bit copy of a 16-bit backup (compress mode 0/9, then the padded conversion of the copy) is now judged instead of refused for its depth: equal pixels, and it may differ only in the depth and the sample values that describe it, as in the conversion itself (since 3.4.0-dev20 also every page of the backup proven padded from its own samples). Until this version every pair whose depth differed was kept (`SAMPLE_LAYOUT_MISMATCH`). The padded conversion's own backups (`OLD_PADDED\`) are not in Delete OLD_TIFFs' reach
- **Behaviour change -- Restore** moves the compressed twin of a restored `.tiff` into `ZIP\` only when the same gate proves it is that copy; a copy that lost a tag (what compress wrote before 3.4.0-dev2) stays beside the original, said (`KEPT BESIDE IT: ... (METADATA_MISMATCH ...)`) -- it was moved into `ZIP\` until this version; never deleted either way. The next compress of that folder finds the `.tif` where its output goes

For the release notes:
- Delete OLD_TIFFs compares every tag and metadata field of the compressed copy with its backup and keeps the backup when anything is missing or different -- also when an earlier version wrote that copy (`docs/known_issues.md`: keep those backups). Before, it checked only some of them and deleted backups whose copy had lost tags
- A 16-bit backup whose copy the padded conversion made 8-bit can now be deleted when the pixels are the same; Restore leaves a compressed copy that lost tags next to the restored original instead of moving it into `ZIP\`

---

## v3.4.0-dev5

Development version, not published (tag only). Audit round 39 (R3a): the wizard's padded
conversion (16-bit padded -> 8-bit ZIP, the original kept in `OLD_PADDED\`) writes and checks
its tags the way compress does since 3.4.0-dev2.

- **The 8-bit file keeps every tag of the original**: a scanner's private tags (SilverFast's 35244), PrintIM, Rating, the tags of a preview page byte for byte; every Lightroom retouch area's `crs:HealVersion`; exact EXIF values (`MaxApertureValue` 2.8284 stayed 2.8284, not 2.8); no sRGB `PrimaryChromaticities`/`WhitePoint` in a ProPhoto or Adobe RGB file that had none. Until now the conversion lost them and still replaced the original
- **The metadata gate before the pixel check**: the 8-bit file is read back against the original, every tag of every page and every XMP/IPTC/EXIF field; a difference is `FAILED: metadata not carried: ... -- original preserved`, and a tag nothing can carry is `SKIPPED: tags ... cannot be carried to the 8-bit file -- original preserved`. What the conversion may change besides what compress may: the depth and the sample values that describe it (BitsPerSample, Min/MaxSampleValue, SMin/SMaxSampleValue; owner's decision). `MaxSampleValue` 65535 is written as 255. Every exiftool call of the conversion has a timeout again. In a folder with `%` in its path, a file whose `IPTCDigest` is not current is refused, as compress does since 3.4.0-dev2
- **A camera's maker note kept by compress, copy-exif and the conversion**: since 3.4.0-dev2 a maker note exiftool identifies by the camera's Make (Canon's, some Minolta, Kodak, ...) was dropped without a warning -- the written file did not say the Make yet when exiftool wrote the note -- and the run said OK. The Make and Model now go into the written file first, and the metadata gate reads the maker notes too: a maker note lost is `metadata not carried`. The file offsets inside a maker note (`PreviewImageStart` and the like, `MAKER_NOTE_OFFSET_TAGS`), which exiftool corrects on every rewrite, need only be there (owner's decision); a preview exiftool cannot copy (one outside the note) refuses the file
- **[known_issues.md](known_issues.md)** lists the files earlier versions converted, the files compress 3.4.0-dev2 to dev4 wrote without a maker note, and how to find them

For the release notes:
- The wizard's padded conversion (16-bit padded -> 8-bit) keeps every tag of the original, or refuses the file and leaves it as it is; before, it lost a scanner's private tags, Lightroom's retouch versions and exact EXIF values. `docs/known_issues.md` says how to find the files earlier versions converted (keep their originals in `OLD_PADDED\`). In a folder with `%` in its path, a file whose IPTC was edited without updating its `IPTCDigest` is now refused (as compress does); `exiftool -IPTCDigest=new` fixes the digest
- compress and `copy-exif --compress-zip` keep a camera's maker note (Canon's and others identified by the Make); the 3.4.0 development versions dev2 to dev4 dropped it (`docs/known_issues.md`)

---

## v3.4.0-dev4

Development version, not published (tag only). Audit round 38: a file the system cannot read
right now is never taken for "no file there". Nothing changes when every file can be read.

- **Mode 8 keeps the copy of a source it cannot read**: when the original cannot be read (or is gone) right before the pixel check, the verified compressed copy is kept where it is and the `ERROR` names it, as at the landing since 3.4.0-dev1. Until now the line said "the original is gone" and the copy was deleted (the only copy left when the original really was gone). A source saved again meanwhile is said as such (`the original changed while it was being compressed`)
- **No file is written over because it could not be read**: compress refuses a destination it cannot read (`ERROR (the destination cannot be read - nothing written)`), instead of writing onto it as onto an empty name; the same in the plan of modes 0/9
- **The read-only attribute**: when it cannot be read right before a swap, the swap still happens and the file's line says `[read-only not checked]` (owner's decision); until now it was taken as "not read-only" without a word. compress and copy-exif
- **The wizard's Restore and Delete OLD_TIFFs**: a compressed twin, a name in `ZIP\`, a place in the parent folder, a parent copy, a timestamped sibling or a backup folder that cannot be read is said and left alone. Until now such a file read as absent -- on Python 3.14 the twin went onto a name in `ZIP\` it could not read and a backup over a photo; on every version a base backup was deleted when its folder could not be listed -- or, up to Python 3.13, stopped the wizard with an error. The padded conversion never renames an original onto an `OLD_PADDED` name it cannot read
- The `[ ]` twin the audit suspected is real, for a file that no longer exists: ImageMagick globs `[...]` in a name (`a[1].tif` matches `a1.tif`, `0014 [FINAL].tif` matches `0014 F.tif`), and a plain path globs too when the literal file is missing. Then the page counters (`tw.tiff_page_count`, the wizard's `_tiff_page_count`) count the twin's pages: a wrong message at worst. Every check that decides a replace or a delete (pixels, dimensions, ZIP integrity, the metadata gate) fails closed, so no file is touched; a locked or unreadable literal is an error, never the twin. No code change this round; the behaviour is pinned by a test

For the release notes:
- A file that cannot be read (another program's lock, access denied, a drive not ready) is never treated as absent: compress refuses to write onto it, mode 8 keeps the compressed copy of a source it cannot read (and names it), Restore and Delete OLD_TIFFs leave such files alone and say so
- `[read-only not checked]` on a line: the read-only attribute of that original could not be read before the swap; the new file is not read-only

---

## v3.4.0-dev3

Development version, not published (tag only). Audit round 37: what the gates see of the file
that takes a photo's place. Nothing changes for a file that comes out right.

- **The compressed copy is proven stream by stream**: every Deflate strip of every page is inflated to its end and its checksum checked before the decode. A copy damaged in the middle of a strip decoded without an error, with other pixels, and modes 0/9 put it in the photo's place and archived the original with an OK; now it is an error and nothing moves. About 1 s more per 45 MP 16-bit file
- **The sample format is part of the layout**: ImageMagick writes a signed 16-bit or 8-bit file as unsigned, a 32-bit integer file as floating point and a 16-bit float file as integer, and its own compare called most of them identical. Such a file is now `ERROR (sample layout changed: ...)` and the original stays; a float32 file keeps its format and compresses as before
- **`--recompress-zip` leaves a signed or float ZIP alone**: it is the `SKIP` of an already compressed file it always was, not an `ERROR` after writing it (the new format check would refuse the rewrite)
- **[known_issues.md](known_issues.md)** lists the signed, 32-bit integer and 16-bit float files older versions rewrote in another format, and how to find their originals in `OLD_TIFFs`
- **The thumbnail page is checked**: with `--generate-thumbnail`, page 1 of the written file must be the reduced page (SubfileType 1, no side larger than `--thumb-size`); otherwise `ERROR (thumbnail page not as written: ...)` and the original stays

For the release notes:
- Signed-integer, 32-bit integer and 16-bit float TIFFs are refused by compress (and copy-exif `--compress-zip`): ImageMagick cannot write them back in the same sample format. Before, mode 8 replaced a signed 16-bit file with an unsigned one with an OK
- A compressed copy with a damaged strip is an ERROR in every mode (exit 1); modes 0/9 no longer archive the original for it
- Known issue: versions before 3.4.0-dev3 rewrote such files in another sample format with an OK; `docs/known_issues.md` says how to find their originals

---

## v3.4.0-dev2

Development version, not published (tag only). Audit round 36, first part: what a rewritten TIFF
carries. The pixels were always the same; now the tags are too, and a file that would come out
with less than its original had is not written.

- **Everything the original had stays**: a scanner's private tags (SilverFast's film name), the tags of a preview or IR page, Lightroom's retouch settings (`crs:HealVersion`), the exact EXIF values (an aperture of f/2.83 no longer becomes f/2.8) and text as it was written (a model name with its trailing spaces)
- **Nothing is invented**: the sRGB primaries and white point ImageMagick wrote into ProPhoto and Adobe RGB masters, and the EXIF `ColorSpace` exiftool added, are left out when the original did not have them
- **Every rewrite is checked tag by tag** against its original, read independently; a file that lacks something is an error and the original stays as it was (in modes 0/9 it is not archived)
- **A tag nothing can carry** (rare: an odd private tag) keeps the original in mode 8 and in an in-place swap (`SKIP`); modes 0/9 and the copy modes write the file with a `WARN` that names it
- A folder whose name contains "Error opening file" no longer makes copy-exif fail
- Files whose name has a `%` carry exactly what the others do

For the release notes:
- A rewrite that could not carry every tag is now an ERROR (exit 1) instead of an OK, in every mode; mode 8 and the in-place swap leave a file with an uncarriable tag alone (`SKIP`)
- Modes 0/9 and the copy modes: a metadata copy exiftool reports failed is an ERROR (`metadata restore failed - metadata not carried: ...`), the original left in place, instead of a `WARN (exiftool failed, ZIP ok)` with the file lacking its metadata
- Files written by earlier versions: `docs/known_issues.md` says how to find the ones that lost something

---

## v3.4.0-dev1

Development version, not published (tag only). Audit round 35: how a compressed file takes its
original's place. Nothing changes for a run where every file goes right.

- **An original saved again while the run works on it stays as it is**, in every mode that replaces or deletes one (mode 8, modes 0/9, mode 2/5 in place, copy-exif `--compress-zip` in place): the copy of the old version is dropped and the file is an error. **An original that vanished** keeps its compressed copy where it is (next to the photo or in the staging folder), and the error says where
- **A copy from a staging folder on another drive is compared byte for byte** (MD5) before it takes the place of a file or before mode 8 deletes a `.tiff`; whether two folders are on one drive is found by trying the rename, not from the drive letter (a junction to another disk works)
- **`--overwrite` without a staging folder** (modes 1-7) and copy-exif `--output-dir` write to a temporary name first: a damaged source no longer deletes the good copy an earlier run wrote, and a killed run no longer leaves a TIFF without EXIF under the final name
- **A compressed file that vanished before it landed is an error**, never an OK
- **Ctrl+C puts originals back first**, and a second Ctrl+C does not stop that
- **A run that leaves an original stranded in `OLD_TIFFs` ends with exit code 1**
- A **read-only** original keeps the attribute, and `IMG.TIF` keeps its upper-case extension, when its compressed copy takes its place

For the release notes:
- `compress` exits 1 (was 0) when an original stays stranded in `OLD_TIFFs` at the end of the run (run it again with `--restore-stranded`)
- A source changed or deleted while the run works on it is now an ERROR (exit 1) in the modes that replace or delete it; a vanished source's compressed copy is kept and named

---

## v3.3.0

2026-11-27. **The wizard shows every answer on one screen**, compression can be told to go
faster, and a mode-8 preset can run on its own. Nothing to change for whoever runs v3.2.1: the
same command line, presets, settings and files, and answered with just `r` the wizard runs
exactly what v3.2.1 ran with Enter everywhere (pinned by a test captured from v3.2.1).

- **The review screen** (options 1-4 and 8): a task asks only what cannot have a default -- the mode and the folder, the Fuji pattern and AutoFind, create or remove thumbnails -- and then shows every other answer as a numbered row with where it comes from (`last run`, `config`, `settings file`, `script`, `you`). A number edits a row; `c` shows the command line, `d` runs a dry run and comes back, `s` saves a preset, `r` runs, `b` goes back with every answer kept. Enter never runs anything; mode 8's question is asked at `r`
- **`--zip-level 1-9`** (compress, copy-exif `--compress-zip`; settings file `zip_level`; the Advanced screen): lower writes faster and a little larger, the pixels are the same. The default `7` is byte for byte what ImageMagick wrote before; on a 45 MP 16-bit export level 3 took 25 % less time for 0.01 % more bytes. `--recompress-zip` remembers per level the files that did not shrink, so another level tries them again
- **A mode-8 preset may run unattended** (`--run-preset`) once you say yes to `Allow this preset to run unattended?` -- asked when a mode-8 workflow is saved as a preset, and for an existing one by `[U]` in menu 5. Mode 8 replaces each TIFF only with a file proven pixel-identical; `--delete-source` is never run unattended, and the preset's label says `[REPLACES IN PLACE]`. A No puts everything back as it was saved
- **A killed run cleans up after itself on the next run** (audit round 34): a staged file, a temp sibling or exiftool's `_exiftool_tmp` left next to a photo is removed by the next run over that photo -- only when it is an hour old, another run's, a plain file, its photo is there and its name is one the toolkit writes. With `x.tif_exiftool_tmp` there, every later exiftool write of `x.tif` used to fail
- **A file another program holds open** (mode 8) is one clear error and nothing is left in the staging folder; a file that did not land is never also counted OK
- **Delete OLD_TIFFs** and `tools/move_old_backups.py` take a timestamped backup together with its base
- **Smaller:** associated, non-opaque alpha is a SKIP instead of an error on every run; `u` works in the main menu; the summary lists the Advanced options you changed; a thumbnail size outside 32-4096 in the settings file is refused where it is read; a `%` in the temp folder no longer refuses every file with `%` in its name
- **Found by the review and fixed before the release:** the new cleanup now never touches a name of digits only (a photo renamed `20190815_201908151430_scan.tif` next to `scan.tif` has the staged shape); the review screen says where each value comes from; mode 2 into its own input folder is refused with a sentence. Detail: [bugs_fixed.md](bugs_fixed.md) (round 34)

---

## v3.2.1

2026-11-27. **Checked on every Python from 3.9 to 3.15.** Nothing to change for whoever runs
v3.2.0: the same command line, presets, settings and files. The Windows program is built with
Python 3.12 and was not affected; it follows the release.

- **Python 3.13 and newer:** the wizard's exiftool calls start no thread again (audit round 33). Python 3.13 changed how a program's input is sent when a time limit is set: it now writes it from a thread, the thing round 21 removed because, with the memory exhausted, starting a thread can hang forever. The input now reaches exiftool through a temporary file, as its output already did, on every Python version
- **The test suite runs on Python 3.9 again**, the oldest version the toolkit supports: some tests used a 3.10 feature to write their fixtures. Every version from 3.9 to 3.15 now passes the whole suite, and a test that failed now and then (a damaged-pixels fixture that was sometimes not damaged enough) passes every time

---

## v3.2.0

2026-11-15. Nothing to change for whoever runs v3.1.1: the same command line, presets and
settings, and every new option is off until asked for. Two things improve for everyone: a
compressed file that takes its original's place keeps the original's date, and the IPTC times
are no longer given the computer's time zone.

- **Capture One exports about 10 % smaller, the same pixels:** `compress --recompress-zip` rewrites TIFFs that are already ZIP but were saved without a predictor -- what Capture One writes -- and keeps a file only when it shrinks by at least `--recompress-min-saving` percent (default 1). On copies of 30 real 16-bit exports, 24 came out 2.7-28.1 % smaller (median 10.7 %) and 6 stayed as they were. A sample of each file spots the clear losers before anything is written, and the files that do not shrink are remembered (`.tiff_workflow_no_gain.json` in the user profile), so the next run does not read them again. The same checks and the same landing as any compression: mode 8 compares every pixel before the swap
- **`--include-folders TIFF16`:** only the TIFFs inside folders of those names, in every mode -- the opposite of `--exclude-folders`; the folder you point at counts
- **`--zip-predictor auto`:** a sample of each file picks ZIP with or without the predictor, whichever is smaller, and the file is still written once. On 31 varied real scans: 3.38 % smaller than always with the predictor (the best possible, both written: 3.39 %). The choice is recorded in the file's history entry, and `--recompress-zip` reads it. The default stays `on`
- **Dates kept:** a compressed file that takes its original's place -- modes 0, 8 and 9, and a copy mode whose output is its own source -- keeps the original's modification date, so tools that sync by date (jxl-photo's smart mode, backups) do not take a lossless rewrite for a new photo
- **IPTC times as they were** (audit round 32): exiftool gives an IPTC time without a zone the zone of the computer it runs on, so until now a compressed Capture One export's `15:02:12` came out `15:02:12+09:00` in Japan and `-03:00` in Brazil, wherever the photo was taken. A time without a zone now stays without one, and a camera's zone stays as it is -- in compress, in copy-exif and in the Diagnose's padded conversion. Files written by earlier versions keep what they have
- **Wizard:** two questions in the compress workflows (recompress ZIP files, only the folders named) and two entries on the Advanced screen (the minimum saving, the predictor)

---

## v3.1.1

2026-11-15. **The release of v3.1.1**: everything of the test release [v3.1.1-rc1](#v311-rc1)
(the final review of v3.1), a round that measured what every step writes and reads, and two
fixes found while installing it (first published on 2026-11-14 and taken back the same night
to ship with them). Nothing to change for whoever runs v3.1.0 or the rc: the same command line,
presets and settings; workflow 7 asks one question less. **Coming from v3.0.0?** Read
[v3.1.0](#v310) first.

- **Compression is lighter on the disk.** The metadata, the page markers and the history entry of each compressed TIFF are written in a single pass (one exiftool command), which halves the disk writes of a run: 431 MB per 45 MP Capture One export to the staging folder. The same files, byte for byte (compared with the rc on real files, in modes 1, 8 and 9 and copy-exif `--compress-zip`)
- **`--generate-thumbnail` is about twice as fast:** the photo is compressed in a single pass, 13-15 s instead of 26 s for a 45 MP export -- the same files
- **Safe mode checks the pages faster:** each page's marker and size come from the file's directory, without decoding the image (0.3 s less per Capture One export, which always has a thumbnail page). A scan with damaged pixels is reported by the integrity check instead of being skipped as multi-page (audit round 30)
- **Diagnose works in memory** (workflow 7 and its presets): no temporary files, a third faster, the same memory and verdicts -- and it now recognizes padded black-and-white scans whose IR channel is a 4th sample, which it reported as real 16-bit (audit round 30). Workflow 7 no longer asks how to compress temporary files; the temp folder it asks for is where the padded files are converted. A preset with the old answer runs as before
- **The originals Diagnose keeps stay as they are:** compress (every mode) and `generate_thumbnails` skip `OLD_PADDED/`, where workflow 7 keeps the 16-bit originals of the files it converted, as they skip `OLD_TIFFs/`. A recursive run used to compress those originals in place (mode 8, losslessly) or write its output into the folder (modes 3 and 9, thumbnails). A run pointed at the folder itself still processes it (audit round 31)
- **Japanese names survive a redirected wizard:** `--run-preset ... > log.txt` writes UTF-8, as the scripts do; until now every Japanese name was `?` there -- on screen it was right (audit round 31)

---

## v3.1.1-rc1

2026-11-14. Superseded by [v3.1.1](#v311). **A test release (GitHub pre-release) of v3.1.1**; the last stable release is
[v3.1.0](#v310). Test releases are named `-rc1`, `-rc2`, ... (as jxl-photo's): that name is what
a file rewritten with one records in its history (`xmpMM:History`: `tiff-workflow 3.1.1-rc1`),
so `v3.1.1` stays for the final. Nothing changes for whoever runs v3.1.0: the same command line,
presets and settings. These close rare edge cases found by the final review of v3.1 (audit
round 29); none was seen on real photos.

- **compress mode 8 with `--delete-source` keeps a `.tiff` source whose compressed copy could not land.** It took `--overwrite`, an older `.tif` of the same name that the run did not take as a source (a hidden file), and the move failing (the destination open in another program): that older file passed the check and the source was deleted, while its verified compressed copy stayed in the staging folder (exit code 1). The log says `source preserved, its compressed copy did not land` now. Already so in v3.0.0
- **copy_exif `--compress-zip` checks the pixels of the file as it will land.** The metadata and the page markers are written first and the pixel check comes after, as in compress; the check used to run before exiftool rewrote the file. No case of damage is known. Already so in v3.0.0
- **Restore OLD_TIFFs.** The compressed `x.tif` next to a restored `x.tiff` goes into `ZIP\` only when it is that photo's own copy (the same pixels): another photo of that name stays where it is (`KEPT BESIDE IT`). Restoring only the stranded originals never moves over a file that appeared after the check, as compress's `--restore-stranded`
- **Small ones.** The pixel check never passes without comparing a page. `--exclude-folders -old` (a value that starts with `-`) says to write `--exclude-folders=-old`, not that the line is of v3.0.0. The wizard's new-release notice reads the `-rcN` names, and a copy running a test release hears of its final release. `docs/install.md`: `rich` is optional

---

## v3.1.0

**What breaks for whoever types commands or has presets of v3.0.0.** The backends take the usual
Python command line, `--mode 9 --input-dir "D:\photos" --no-safe-mode`, through one entry point,
`python convert_tiff.py compress|copy-exif|thumbnails ...`: a `.bat`, a scheduled task or a
shortcut written for v3.0.0 or earlier is refused (exit code 2, nothing touched) until it is
rewritten -- [command_line.md](command_line.md) translates every option. Presets and *Repeat last*
saved by v3.0.0 or earlier no longer run: save them again. The settings file takes the new names.
**Copied over a v3.0.0 folder, v3.1 leaves four loose scripts of v3.0.0 there: delete
`compress_tiff_zip.py`, `copy_exif_to_tiff.py`, `generate_thumbnails.py` and `tiff_workflow_common.py`.** Until then a `.bat` that starts one of them still runs v3.0.0, without any fix of
v3.1, silently (the wizard's start panel names them). Whoever only uses the wizard's menus has
nothing else to change.

- **One entry point; the rest is the folder `tiff_workflow/`.** `convert_tiff.py` is the only file at the top. The wizard and the three backends are modules of the package `tiff_workflow/` next to it: `wizard.py`, `compress_tiff_zip.py`, `copy_exif_to_tiff.py`, `generate_thumbnails.py`, and `common.py`, which was `tiff_workflow_common.py`. They no longer start on their own: `python convert_tiff.py compress ...` (`python -m tiff_workflow ...` is the same). Copy the folder together with `convert_tiff.py`. The settings file and `manifests\` stay next to `convert_tiff.py`, as before; the defaults a user may edit are at the top of each module (the wizard's at the top of `tiff_workflow/wizard.py`), and the settings file (menu 6) still changes them without editing anything. A backend started by its name no longer loads the wizard or Rich
- **The command line of the three scripts is the usual Python one.** `--mode 9 --input-dir "D:\photos" --no-safe-mode` instead of `-Mode 9 -InputDir "D:\photos" -SafeMode:$false`: an option is written in full and in lower case (no prefix, no other case), a yes/no is `--x` / `--no-x`, a value that starts with `-` is written `--name=value`. **A `.bat`, scheduled task or shortcut written for v3.0.0 or earlier stops working until it is rewritten**: the scripts refuse the old form (exit code 2, nothing touched) and say where the translation is -- [command_line.md](command_line.md) has every option, and `tools/legacy_args.py` translates a whole line. `python convert_tiff.py compress ...` (also `copy-exif`, `thumbnails`) runs a backend, and `--help` after the name lists its options. A command line that cannot run as written now exits with **2** (an unknown option, a missing `--mode`, `--mode 10`, `--input-dir` with `--input-dir-file`, a path in `--exclude-folders`, a thumbnail size or format out of range); 1 stays a run in which something failed. The settings file takes the names of the code -- `zip_subfolder_name`, not `ZipSubfolderName`; an old name is ignored with a warning
- **Presets and *Repeat last* saved by v3.0.0 or earlier are no longer run.** They hold the command line of then (`python ...\compress_tiff_zip.py -Mode 9 ...`; for v2.x a PowerShell one). Such a preset stays in the list; choosing it says `Saved workflow cannot be replayed` and runs nothing. Run the workflow once more from the menu and save it again. A manifest preset keeps no command line but the Advanced answers, by name: one saved by v3.0.0 (`MagickTimeout`, `WorkerMemoryFraction`, `SrgbProfile`) is refused the same way -- it used to run with those answers dropped (found by the review of v3.1). A preset saved by v3.1 keeps each step as the backend's name and its arguments, no folder, and the wizard checks it with the backend's own reader before running it -- what it deletes is what the backend will do
- **`compress_tiff_zip.py` needs `--mode`; the legacy mode is gone.** Until v3.0.0, `python compress_tiff_zip.py` with no `--mode` compressed every TIFF under the *current* folder in place, with no `OLD_TIFFs` backup. A forgotten `--mode` now does nothing: the script says `--mode is required` and exits with code 2 (so does `--mode -1`). What it did -- the folder and its subfolders, each file replaced in place after a pixel check -- is mode 8 (`--mode 8 --input-dir .`; a `.tiff` gets its `.tif` next to it and is only removed with `--delete-source`); mode 9 does the same and keeps the originals in `OLD_TIFFs/` (mode 0: one folder, without its subfolders). Mode 2 is *not* a replacement: its output is flat, so the files of subfolders would be copied into the root. The wizard always passed `--mode`: nothing changes there. New files no longer get the `xmpMM:History` note `compress_tiff_zip legacy: ...`
- **copy_exif: `--exclude-folders` now applies to `--auto-find`.** The flag was accepted and did nothing in this backend. A session folder that sits below a folder with an excluded name (or is named so) is no longer processed, and the log says how many were left out (`Excluded 1 folder(s) under: temp`). Names are matched below the scan root, as in the other backends
- **A missing folder listed twice in `--input-dir` is one error in every backend.** copy_exif and generate_thumbnails logged and counted it once per mention, compress once. The three now read their input folders with the same function; the exit code is 1 as before
- **compress, three result lines corrected.** Modes 0/9 with `--generate-thumbnail --skip-compressed-with-thumb` on a file that is already compressed and has its thumbnail said `SKIP (Adobe Deflate) ... [no thumbnail added: pass --skip-compressed-with-thumb]` -- the option that was passed; they now say `SKIP (compressed+thumb)` like the other modes. Mode 2 with `--duplicate-action Skip`: the line of the skipped duplicate has its `[n/total]` prefix. `--workers 8 --cap-workers 2` with memory for 4 logged `Workers reduced from 8 to 4` while 2 ran: the memory limit now starts from the capped value, and the line appears only when memory lowers it further
- **Counting the pages of a TIFF no longer decodes it.** The page count behind SafeMode and the page gates ran `magick identify` without `-ping`, which decodes every page: seconds on a large scan, about half the time of a Copy EXIF run, and on a busy machine a healthy file could run past the timeout and be reported as `ERROR (magick timeout) ... possibly corrupted` (nothing was touched, but the run ended with exit code 1). It now reads the file's directories only. Checked on 104 real TIFFs (camera exports, film scans with preview and infrared pages, camera thumbnails): the same count on every one, 91 s against 4 s. What the count answers is unchanged; whether the pixels decode is still decided by the decode and pixel gates
- **`--output-dir` naming an existing file is refused before the run starts**, in the three backends: `ERROR: --output-dir is a file, not a folder: <path>`, exit code 1, no log created. compress used to end in `FATAL (unhandled error) | FileExistsError` in the middle of the run (also exit code 1, nothing touched)
- **compress mode 2 with its output in the input folder: a photo is never replaced by another one.** Mode 2 writes every output into one folder; without `--output-dir` that folder is the input folder itself, and the files of its subfolders become copies in the root. With `--overwrite`, a file of the root was replaced by a file of the same name from a subfolder -- another photo, the only copy of the first one gone, `OK` and exit code 0. That file is now refused (`ERROR (mode 2 would replace another source file of this run - refused; pass --output-dir)`, exit code 1) and the photo of the root is compressed in its own place. The copies themselves are still made, and announced before the work: `Mode 2 writes into the input folder itself: N file(s) from its subfolders will be COPIED into <folder> ...`. The wizard already asked for confirmation here; this is for the script run directly
- **Restore OLD_TIFFs: a restored `.tiff` takes its place alone.** Modes 0/9 write `x.tif` from an `x.tiff` original; restoring all put `x.tiff` back next to `x.tif`, and the folder kept both without a word. The original now goes back first, then the compressed `x.tif` moves into the `ZIP` subfolder of that folder (where mode 1 puts compressed copies; a name already there gets `_v2`), with a `MOVED ASIDE` line. Nothing is deleted, and if the original cannot go back the compressed copy stays where it is
- **Delete OLD_TIFFs checks again right before it deletes.** Each backup is compared with its copy before the questions, and deleted after them -- minutes later, or at the end of a big folder. If the copy changed after its pair was checked (an edit, another run -- also while the rest of the tree was still being checked) or is gone, the backup is now kept and listed (`KEPT (changed since it was checked)`), and the summary says to run Delete OLD_TIFFs again for those. What it compares at that moment is the size and the write time of the two files, against what they were right before that pair was compared
- **Wizard: Workers and Staging read the same on both screens.** Enter keeps the staging folder shown (the last one used) and `-` turns staging off -- the Rich screen had no way to turn a remembered folder off, the plain screen forgot it on Enter. A Workers answer that is no number uses the value shown, and one outside 1-64 is clamped and said
- **Wizard, Diagnose: the temp folder is one question.** The Rich screen asked "Use a specific temp directory?" and then the path; the plain screen asked for the path under a question that read like yes/no, so `y` made a folder named `y` in the current folder. Both screens now ask `Temp folder for the checks (Enter = the system temp folder)`; a yes/no answer is read as one (yes asks for the path), and a relative path is made absolute and shown before it is used
- **Wizard without Rich: the plain screen says and asks what the Rich screen does.** Without `rich` installed the wizard printed its own versions of most screens, and they had drifted: other wording, lists instead of the Rich tables (Diagnose's results lacked "(stretched)", the summary showed `free_compress` for "Compress TIFFs"), and an answer that is not offered (a thumbnail format, a page, the duplicate policy, a menu choice) taken as the default or as something else -- so the next answers landed on the wrong questions (in one case `101` became `--output-dir 101`). Both screens now come from one description: the plain one shows the same tables and asks again as Rich does, and an error starts with `ERROR:`. On the Rich screen, three names that hold `[ ]` showed wrong: the environment panel printed `[[OK]]`, and a folder or preset name such as `sub [x]` lost its `[x]` in the manifest preview, the presets list and the main menu's "Repeat last workflow" line. Diagnose's Workers answer is read like everywhere else
- **Wizard: every yes/no question reads the same words.** `y`, `yes`, `s`, `sim` are yes and `n`, `no`, `nao`, `não` are no, on both screens. On the plain screen `yes` typed out counted as NO in 22 questions, `s`/`sim` was NO nearly everywhere, and where the default is yes only a bare `n` said no: `no` at "Proceed?" ran the compression and `no` at Restore's "Move all files back?" moved the files. The Rich screen took only `y`/`n`. Enter is the question's default (always "no" where something is deleted or replaced), and an answer that is none of these is asked again, on both screens (until the review of v3.1 the plain screen took the default for it too: `nope` at "Move all files back? [Y/n]" moved the files)
- **Wizard, small things.** The manifest's combined log is written to `Logs\convert_tiff\` under the current folder, beside the backends' logs and Diagnose's report (it went next to the scripts), and names the backends' log folder by its full path. A folder answer is kept as typed (a mapped or SUBST drive letter stays; it was replaced by the network path). AutoFind lists the sessions in one order, the first run and a preset alike
- **Wizard, Restore: the same "nothing in its place" rule as the backends.** The wizard decided with its own copy which originals in `OLD_TIFFs` had nothing left in their place, and it disagreed with compress's in three cases: it walked into a backup folder nested in another (`OLD_TIFFs\sub\OLD_TIFFs\deep.tif` would have been restored into `OLD_TIFFs\sub\`), it missed the singular `OLD_TIFF` the backends also write, and it took a folder of the photo's name for the photo. It now asks the backends' own rule; "restore all" never touches a nested backup folder either
- **Wizard, manifest: no false collision from a backup.** The check that two files of a manifest run would land on one name counted the files inside `OLD_TIFFs` (and the run's `--exclude-folders`), which the backend never reads: `a.tif` beside `OLD_TIFFs\a.tif` stopped a mode 2 run as a collision
- **Wizard: a temp folder with `[ ]` in its name works.** Diagnose and the padded conversion reported every file as `ERROR: 8-bit conversion failed` when the temp folder had square brackets (`D:\tmp [x]`); nothing was touched, nothing was done. Fixed
- **Wizard, AutoFind no longer offers a backup as a session.** A folder matching the pattern INSIDE `OLD_TIFFs` (or another tool folder: `ZIP`, `OLD_PADDED`, ...) -- `S5pro 01\OLD_TIFFs\S5pro bak\` -- was listed as a session to process, because only the folder's own name was checked. Every level below the chosen folder counts now, as in copy_exif's own `--auto-find`
- **Wizard: the config file is read as UTF-8.** A `.convert_tiff_config.json` edited by hand in UTF-8 -- what an editor saves today -- with a Japanese preset or folder name could not be read: the wizard warned, went on with an empty config, and its first save wrote the defaults over the file, every preset gone (already so in v3.0.0; found by the review of v3.1). It is read as UTF-8 now (with or without a BOM; a file saved in the ANSI code page still reads), and a config that cannot be read at all is kept as `.convert_tiff_config.json.unreadable` before the first save writes over it
- **Wizard: Restore, the config file and the Script settings menu.** Restore moves files the way the backends land them (one replacing rename; never a copy-then-delete on a locked file). The config file that holds the presets is written whole through a temp file (a run killed mid-write lost every preset). The Script settings menu refuses an overlay file the scripts refuse (two keys that differ only in case, an empty key), instead of opening it. A folder name that looks like Rich markup (`[bold]`, `[/b]`) is shown as it is; `[/b]` used to stop the wizard right before a run
- **exiftool 12.15 or later.** compress, and copy_exif with `--compress-zip`, read the result of each exiftool command of one run (see "Fewer exiftool runs per file" below); an older exiftool cannot report it, and every file would have ended as an ERROR or a WARN although the writes were done. The run now checks it once at the start and stops before touching anything: `ERROR: exiftool 12.10 does not report the result of each command it runs; update it to 12.15 or later`. The Windows program ships 13.59
- **Two small changes of lines.** `--output-dir` naming a file is refused in every mode, also in the modes that do not use `--output-dir` (until v3.0.0, `--mode 9 --output-dir file.txt` ran). And a failure nobody foresaw while the metadata are written back now ends that file as `ERROR (unexpected)`, with nothing replaced; it used to be a `WARN` and the file went on
- **The same protection in every copy mode (1-7), not only mode 2.** Mode 5 sends `sub\x.tif` to `ZIP\x.tif`; when `ZIP\x.tif` was itself a photo of the run (an uncompressed TIFF living in a `ZIP` folder), `--overwrite` replaced it with the other photo, `OK` and exit code 0 -- already so in v3.0.0, found by the review of v3.1. Mode 4 could do the same with a source in a folder ending in the suffix. That file is now refused (`ERROR (mode 5 would replace another source file of this run - refused)`, exit code 1) and the photo in the way is compressed as usual. Modes 0, 8 and 9 write in place and are unchanged
- **generate_thumbnails says when it uses fewer workers than asked.** `--workers` accepts up to 64 and at most 16 thumbnails were made at once, without a word. The limit is the same (the setting `MAX_PARALLEL` at the top of the script); a run that asks for more now logs `Workers: 64 asked, 16 used`
- **Fewer exiftool runs per file.** compress read the source's tags in up to two exiftool runs and wrote the metadata, the page markers and the history entry in three more; copy_exif `--compress-zip` did the same. Each file now takes one read before the conversion and one write after it (the three writes are commands of one exiftool, each still checked on its own). Measured with one worker on the same machine: 20 small TIFFs in mode 9, 31.6 s → 26.4 s; on 120 MB photos and film scans, where the conversion and the pixel check are most of the time, 3-4%. With the page count of the previous item, Copy EXIF on 8 Fuji TIFFs went from 25.2 s (v3.0.0) to 13.1 s. What is written and checked is unchanged
- **A file that ends in an error leaves none of its temporary files behind.** Two leftovers of compress and copy_exif are gone. With `--staging-dir` in the modes 1-7, a staged file refused by the page gate (`ERROR (page count shrink)`) stayed in the staging folder until someone deleted it. And when a step failed in a way nobody had foreseen (`ERROR (unexpected)`), the temp sibling next to the photo, the metadata container and -- in copy_exif with `--output-dir` -- the copy and the staged ZIP stayed on disk; the copy was then skipped as `exists in OutputDir` by the next run, without its EXIF. Each worker now removes what it made for that file, whatever the error. Nothing changes for a file that succeeds, and an original is never among these files
- **`tools/move_old_backups.py` no longer takes a folder for the photo.** A backup counted as "its original is in place" when anything of the photo's name sat in the folder above, a folder too -- and `--go` moved that backup, the only copy, to the archive disk. Only a file counts now, as in the backends' rule (found by the review of v3.1). A command line of v3.0.0 written in lower case (`-mode 9`) gets the pointer to the translation too
- **Development.** `pyproject.toml` holds the settings of `ruff` and `mypy` (checked against Python 3.9); `tests/test_lint.py` runs both where they are installed. What they found was fixed; none of it changed what a run does. The suite and the real-photo battery (both lanes) pass

## v3.0.0

**The backends are Python now.** Until v2.9.1 the wizard was Python and the backends were
PowerShell scripts (four files: Copy EXIF had one per PowerShell version). They were rewritten
in Python, one file each. What a run does to your files is the same: before the PowerShell
scripts were removed, each was run next to its replacement on copies of the same files with the
same arguments -- 63 scenarios, synthetic and real photos, every mode -- and the resulting
files, pixels, metadata, exit codes and result lines were the same.
[The PowerShell edition](powershell_edition.md) says what to change if you call the scripts
yourself, and what was found wrong in the old scripts on the way.

- **No PowerShell needed.** Python 3.9+, ImageMagick and exiftool run everything. The backends
  use only what Python ships with (`rich` is still only the wizard's)
- **The same command line.** `python compress_tiff_zip.py -Mode 9 -InputDir F:\Photos` takes
  the parameters `compress_tiff_zip.ps1` took, written the same way (`-Name value`, `-Switch`,
  `-SafeMode:$false` or `-SafeMode:false`, names without case)
- **Presets, *Repeat last* and manifests saved by v2.x keep working.** A saved PowerShell
  command line is read and run with the Python script and the same arguments
- **Several files at once on every machine.** That used to need PowerShell 7; Windows
  PowerShell 5.1 worked one file at a time. `-ForceSequential` (compress) or `-Workers 1` turn
  it off; `-ForceParallel` is still accepted and does nothing
- **Copy EXIF is one script**, `copy_exif_to_tiff.py`, in place of `copy_exif_to_TIFF_ps5.ps1`
  and `copy_exif_to_TIFF_ps7.ps1`
- **`tiff_workflow_common.py`** holds what the three backends share (it must stay next to
  them). The PowerShell scripts carried up to four copies of each helper, and a fix made in
  one copy and not in the others was this project's most frequent bug
- **Settings:** the defaults a user may edit are the `PARAMS` table at the top of each script.
  The settings file (`.tiff_workflow_settings.json`, main menu **[6]**) is unchanged
- **Fixed on the way** (present in v2.9.1, none damages a file): with `-InputDir .`, an
  `-ExcludeFolders` entry equal to the folder's own name excluded the whole run in
  `generate_thumbnails` and Copy EXIF; a Copy EXIF dry run created the `-OutputDir` folder;
  legacy mode with a file where a folder was expected, and `-Mode 10` or higher, ended with
  exit code 0; a check that timed out left its `magick.exe` running; Ctrl+C in modes 0/9 left
  the temporary copies it was writing next to the photos
- **Output:** the first log line names the Python script; a multi-page file skipped by Safe
  mode always reads `MULTI (N pages - skipped)`; `-- Group:` shows the folder as spelled on
  disk; `Workers capped to N (CapWorkers limit)` is printed once, not once per folder
- **Windows program:** [tiff-workflow-exe](https://github.com/rsilvabr/tiff-workflow-exe) no
  longer carries PowerShell 7
- **Tests:** the suite drives the Python backends end to end in two lanes, parallel and
  sequential (what the two shells were). The rules that used to be checked on the shape of the
  PowerShell source are now checked by running the code with the tools replaced
  (`tests/test_backend_invariants.py`). Pester is gone. 944 tests and the real-photo battery
  (394 checks, in both lanes) pass

## v2.9.1

Fixes only (audit round 28: a bug sweep of v2.9.0, 22 findings, and its review).

- **A black-and-white photo stored as RGB stays RGB.** When every pixel of an RGB TIFF had
  R=G=B (B&W film scanned in colour mode, a B&W conversion exported as RGB), ImageMagick wrote
  the compressed file with ONE gray channel and left the RGB colour profile in it. The tones
  were all there, but the file was no longer RGB, and a gray file with an RGB profile is a pair
  some programs reject. A VueScan RGB + infrared scan in the same case (4 samples, R=G=B) came
  out scrambled in modes 0-7 and 9 (mode 8 refused it). Every check said OK, because they all
  decode through ImageMagick, where gray and neutral RGB look the same. The compressed file
  now keeps the channel layout of the source, and a new check compares it page by page before
  anything is replaced. **If you compressed such files with v2.9.0 or earlier, see the release
  notes of v2.9.1**
- **IPTC text outside Latin (Japanese, Greek, ...) survives.** With a `%` anywhere in the path,
  or in an in-place run, keywords and captions stored in IPTC came back as `???` (XMP was not
  affected). Copy EXIF did the same to a JPEG's UTF-8 IPTC
- **No swap leaves a photo's place empty.** Replacing a file is now a single rename everywhere
  (PowerShell's own move deletes the destination first). Copy EXIF with `-CompressZip` and a
  staging folder on another drive copied straight into the photo's name; the padded 16 -> 8-bit
  conversion moved the original out before its replacement had arrived. Both now bring the new
  file next to the photo first and swap last
- **A file whose metadata could not be restored never replaces the original** (mode 8 and
  in-place runs; it used to be a warning). On PowerShell 7 an error inside a worker could even
  report `OK [SOURCE DELETED]` for a file left without EXIF
- **With a staging folder, an in-place run is checked like any other** (the pixel check was
  skipped when the destination was the file itself)
- **Settings file:** a folder name in it can no longer turn a copy mode into an in-place
  replace, and the PowerShell scripts now refuse exactly the files the wizard refuses (comments,
  trailing commas, UTF-16, ...), so both always run with the same values
- **Delete OLD_TIFFs** also compares XMP, IPTC and the channel layout before it deletes a backup
- Associated alpha that is not fully opaque is refused (ImageMagick cannot rewrite it without
  changing samples); such a file is left as it is and reported
- Smaller: a backup named like `Scan_20190815_143000.tif` is restored under its own name;
  `move_old_backups.py` keeps a `name_v2.tif` whose place is empty; AutoFind skips a folder with
  `;` in its name; presets store absolute folders; `--run-preset` refuses every spelling of
  `-DeleteSource` and mode 8 when unattended; mode 8 without `-DeleteSource` no longer makes
  `_v2`, `_v3` copies of a `.tiff`; `generate_thumbnails.ps1 -Remove` keeps a full-size TIFF
  named `*_thumb.tif`; a read-only TIFF is still replaced

## v2.9.0

- **A settings file instead of editing the scripts.** The settings at the top of the scripts
  -- folder names (`ZIP`, `_EXPORT`, ...), timeouts, thumbnail defaults, the memory share of the
  workers -- can live in `.tiff_workflow_settings.json`, next to the scripts or in your user
  profile (or wherever `TIFFWORKFLOW_SETTINGS` points). The wizard and the four PowerShell
  scripts read it, in PowerShell 5.1 and 7, so an update no longer means re-applying your
  edits. Main menu **[6] Script settings** edits it. It can never change anything that deletes,
  overwrites or skips a safety check; a bad file or value changes nothing and is reported, and
  a `-Param` typed on a command line still wins
- **Advanced options per run:** after the basic parameters the wizard offers the options it
  never asked (ImageMagick timeout, sRGB profile, memory share, fail on warnings). Only what
  you change is passed; presets and Repeat last keep it
- Every option of every script is now known to the wizard in one place, and a test fails when
  a script gains one nobody decided about. The commands the wizard builds are byte for byte
  the same as before

## v2.8.0

- **exiftool works when the Windows temp folder has characters outside the system's code page**
  (a user name in Japanese, Greek, Polish...). Every exiftool call used to fail there --
  compress refused every file with "cannot detect compression", Copy EXIF with "exiftool
  EXIF", and the wizard's checks could not read any tag. Nothing was ever written wrong: the
  runs stopped with an error. exiftool now gets its arguments on stdin (round 27)
- **Every TIFF compress rewrites records it in the photo's `xmpMM:History`** (tool, version,
  date, mode), like the padded 16 -> 8-bit conversion since v2.7. Earlier entries (Capture One,
  scanner software) are kept, a second run adds nothing, and a file whose entry cannot be
  written is still a good ZIP (a `WARN`). About half a second to a second per file
- **The release is in every script and log:** `python convert_tiff.py --version`, the main
  menu's title, and the first line of each backend's log and of the wizard's own reports
- **New-release notice:** the main menu looks once a day, in the background, for a newer
  release and offers `U` to open its page. One anonymous request to GitHub, nothing else sent;
  never for `--run-preset`. Off with `"check_for_updates": false` in the config file or the
  environment variable `TIFFWORKFLOW_NO_UPDATE_CHECK`

## v2.7.4

- **Modes 0 and 9 keep each original in place until its compressed copy is ready.** The copy is
  written beside it, checked, and only then is the original moved to `OLD_TIFFs` and the copy
  put in its place. These modes used to move every original of the run to `OLD_TIFFs` first,
  so a run stopped by closing the window or a power cut could leave folders without their
  photos (the case v2.7.3 learned to detect). An edit saved to a photo during the run is kept
  (round 26)
- **A staging folder on another drive is safe in every mode.** A staged file now reaches its
  place as a copy beside it plus a rename; before, mode 8 copied it straight over the original,
  so a run stopped mid-copy could leave a damaged file (round 26)
- **The wizard helps with stranded originals:** after a run that reports them it offers to
  put them back, and *Restore OLD_TIFFs* can restore only those. The check is also faster
  (round 26)

## v2.7.3

- **Compress notices originals left behind in `OLD_TIFFs`.** Modes 0 and 9 move a folder's
  originals to `OLD_TIFFs` before writing the compressed copies; a run stopped by closing the
  window or a power cut could leave some there with nothing in their place, and later runs did
  not notice. Every run, in any mode, now lists them (`STRANDED`, also counted under `Done:`),
  and `-RestoreStranded` puts them back -- the same run then compresses them (round 25)
- **`tools/move_old_backups.py`**, the script that moves `OLD_PADDED` / `OLD_TIFFs` folders to
  another drive, joins the repo and never moves a backup whose original is missing -- that
  backup is the only copy (round 25)

## v2.7.2

- **A preset runs the backends next to the wizard it is started from.** It used to run
  the backend at the path recorded when it was saved: after moving or updating the
  toolkit into another folder, a preset failed with "Backend script no longer exists", or
  quietly ran the older copy if that folder was still there (round 24)

## v2.7.1

- **Copy EXIF: `-SkipIfTiffHasExif` works.** It checked for any EXIF tag, and in exiftool
  that includes the basic tags every TIFF has (size, resolution), so it skipped every TIFF --
  including the Hyper Utility exports it is meant for (451 of 451 on a real S5 Pro folder).
  It now looks for camera EXIF only (the Exif IFD: exposure, aperture, dates). The wizard
  never passes it, so wizard runs and presets were not affected (round 23)
- The Copy EXIF reference says where its log goes (`Logs\Copy-S5Pro-Exif\` under the folder
  the run starts from)

## v2.7

- **The padded 16 -> 8-bit conversion records itself in the photo.** It appends one entry
  to `xmpMM:History`, in the format jxl-photo uses: `Action=converted`, `When`,
  `SoftwareAgent=tiff-workflow <version> (<link>)` and
  `Parameters=convert_tiff: 16-bit padded -> 8-bit ZIP (pixel-identical)`. Earlier entries
  (Capture One, ...) are kept, and the entry travels on into a jxl-photo master made from the
  file. If the entry cannot be written, the original is kept, as for a failed EXIF copy.
  Read it with `exiftool -struct -XMP-xmpMM:History file.tif`
- **No silent phases in Diagnose.** The folder search reports every few seconds (folders
  scanned, TIFFs found, elapsed), the image-size read for the memory estimate reports each
  batch, and the checks print `N/total checked in X -- about Y left` every 25 files
- **Diagnose no longer cuts the workers because of one huge scan.** The memory cap sized
  every worker for the largest file of the batch: one 220 MP scan among 32 MP photos made
  each worker count as 15 GB. Diagnose now keeps the requested workers and each check
  reserves the memory its own file needs; a large file waits for room (alone if it must)
- **Large scans no longer time out the header probes.** `magick identify` (bit depth,
  dimensions, page count, SubfileType) ran without `-ping`, so it decoded the whole image
  under a fixed 30 s limit: 782 MB film scans on a busy hard disk failed with
  "timed out after 30.0 seconds". The probes now read the header only and their limit grows
  with the file size and the number of workers
- **A Diagnose preset can convert what it finds.** Workflow 7 asks whether a repeat or
  preset should also convert the padded files (default no). Answered yes, it runs the
  menu's conversion right after the check, unattended too -- pixel-verified, originals in
  `OLD_PADDED/` -- and the report says how many were converted
- **Folder names in Japanese (or any non-ANSI script) work in the wizard's own steps.**
  exiftool reads its command line in the ANSI code page, so under `伊豆沼_夏` every metadata
  step failed: the padded conversion refused every file (`subfile_restore_failed`) and
  Delete OLD_TIFFs refused every purge. All its exiftool calls now pass their arguments in a
  UTF-8 argfile, as the PowerShell backends always did
- **The padded conversion finishes each file as soon as it is ready** -- printed, backed up,
  moved into place, with `N/total done -- about X left` every 25 files -- instead of
  converting the whole batch first and replacing everything at the end; it also budgets
  memory per file like Diagnose
- **Japanese folder names show correctly on screen.** The backends' output reached the
  wizard in the console's OEM code page, so `谷津バラ園` printed as `?????` (the log file was
  always right). Each backend writes UTF-8 when its output is redirected
- **PowerShell 5.1 started from a folder with `[ ]` in its name** silently began in
  `System32` and died before its first log line; every backend now re-enters the real
  start folder, and builds its log path with `[System.IO.Path]` instead of `Join-Path`

## v2.6.2

- **Temporary copies no longer pile up in `%TEMP%`.** ImageMagick cannot open a path with
  `[` `]` on Windows (a `[FINAL]` folder), so the wizard reads such files through a
  bracket-free alias in `%TEMP%`. When the photos sit on another drive than `%TEMP%` the alias
  is a full copy, and every one was kept until the run ended -- about three copies per file. A
  Diagnose over 5000 TIFFs filled 434 GB of the system drive. Each file now gets one alias,
  deleted as soon as that file is done (Diagnose, the padded conversion, Delete OLD_TIFFs)
- The one-time creation of the alias folder is properly locked (parallel workers made several)
- Diagnose's progress line shows the file's path below the scan root
  (`2025\Shoot [FINAL]\_EXPORT\TIFF16\DSC_0001.tif`), not only its name, so same-named files
  in different sessions can be told apart

## v2.6.1

- The Diagnose cache is written every 25 files and when a run is stopped, not only at the
  end, so an interrupted run keeps what it already checked
- Workflow 7 from the menu uses the cache too: converting what a preset found no longer
  re-checks the whole library
- The padded 16 -> 8-bit conversion compares the rewrite with the original pixel by pixel
  and keeps only identical results. It used to trust the Diagnose verdict, so a file
  wrongly passed to it would have been rounded down to 8-bit

## v2.6

One new feature; nothing changes for the other workflows.

- **Diagnose as a preset** -- workflow 7 can now be repeated and saved as a preset. A preset
  run re-scans the saved folders and only reports (full paths in
  `Logs\convert_tiff\diagnose_<timestamp>.log`); it never converts. Two new questions narrow
  the search: a folder path the files must sit under (`_EXPORT/TIFF16`) and file-name
  patterns to skip (`*NXSTUDIO*`). Files already checked and unchanged are not checked again
  (`DIAGNOSE_CACHE`)

## v2.5

Audit rounds 17-22. New features plus hardening; nothing changes for a run that already works.

- **Presets** -- save the last workflow under a name (main menu **[5]**) and run it unattended with
  `python convert_tiff.py --run-preset NAME` (`--list-presets`, `--dry-run`). A Fuji preset redoes
  the AutoFind each time, so new sessions are picked up. An unattended preset that would delete
  sources is refused unless `--dry-run`
- **Parallel workers fit in memory** -- the number of parallel ImageMagick jobs is capped by the
  free memory (`-WorkerMemoryFraction`, default 0.8; 0 turns the cap off), so big film scans no
  longer push the machine into swapping
- **Copy EXIF finds Capture One variants** (`_DSF4817_1.TIF` -> `_DSF4817.JPG`) and falls back
  to the RAF when a session has no JPEG
- **Long AutoFind lists** -- a folder list past the Windows command-line limit is passed to the
  backend through a temporary file (`-InputDirFile`)
- The wizard reads the backends' own settings instead of keeping copies, and passes them
  explicitly, so an edited default in a `.ps1` is respected
- Copy EXIF with `-CompressZip` counts a file that got its EXIF as OK in the summary
- Hardening: subprocess calls without reader threads, timeouts that scale with the number of
  workers, and helper functions pinned identical across the PowerShell backends
- New `tools/real_photo_battery.py`: the backends end to end on copies of real photos, under both
  shells

**Upgrading:** "Repeat last" of a manifest workflow saved by v2.4 is refused with a message --
run the manifest once more from menu **[3]** and it is recorded with the new data.

Per-bug detail: [`bugs_fixed.md`](bugs_fixed.md), rounds 17-22.

---

## v2.4

Audit rounds 15 and 16. Round 15 is the section below -- it was written while unreleased and landed
after the v2.3 tag. Round 16 (interrupt rollback, metadata-aware purge gate, fail-closed metadata
restores in Copy EXIF, size-scaled timeouts) is covered in `RELEASE_v2.4.md` and, per bug, in
[`bugs_fixed.md`](bugs_fixed.md).

### Audit round 15

Two of these lose data silently; if you have file names containing `%`, this round matters.

- **A `%` in a file name stripped every metadata tag** and the run still said `OK`. exiftool
  expands printf-style filename codes in the `-tagsfromfile` argument (`50%off.tif` is read as
  `50ff.tif`), warns, and **exits 0** — so the check every backend relied on passed. In mode 8
  with `-DeleteSource` it was permanent. Doubling the `%` does not escape it; the metadata now
  travels in a container whose name has none. Every `-tagsfromfile` call also fails on
  `Error opening file` now, whatever the exit code
- **Modes 1-7 walked into `OLD_TIFFs/` and compressed the backups.** The real file is already
  Deflate so it was skipped, which left the *backup* to claim the output name — a mode 2 run
  over a mode 9 tree produced a flat folder holding nothing but `_v2` copies of backups. One
  exclusion list now covers every mode, relative to the folder you point at
- **The thumbnail generator no longer refuses `ZIP/` and `_EXPORT/` trees** — that is where the
  compressed library and the export trees live, and the exclusion was silent, undocumented and
  impossible to turn off. It takes `-ExcludeFolders` now and logs what it left out
- **`-Page all` no longer makes `-Page 0` unrunnable**: the frame set only counts as "already
  there" when `-Page all` was actually asked for
- Files left behind by an interrupted run are no longer discovered as photos
- Workflows [6] and [7] work on `%` names (the Python side never got the escaping fix)
- Mode 8 says at startup that it replaces each original in place, with or without
  `-DeleteSource` — it always did, and the docs implied otherwise

---

## v2.3

Six audit rounds (8-13), driven by real scanner and Capture One files:

- **Folder exclusion** — `-ExcludeFolders "_EXPORT;temp"` skips whole folder trees by name, in every mode and in all three backends; the wizard asks once per workflow. Matching is relative to the folder you point at, so a name appearing higher up the path never excludes anything
- **Worker cap decoupled from Safe Mode** — `-CapWorkers` (default: no cap), so Safe Mode no longer quietly limits parallelism
- **Discovery is much faster** — the "already compressed?" probe is batched, one `exiftool` per ~400 files instead of one process per file
- **Colour-managed thumbnails** — wide-gamut sources are converted through their embedded ICC profile before it is stripped, so a ProPhoto export finally produces a thumbnail that looks like the photo
- `-GenerateThumbnail` no longer silently drops pages, and no longer leaves the main image marked as a page of a multi-page document; `-ThumbPage 0` is refused, because those files were classified multi-page by the tool's own Safe Mode on every later run
- **Mode 8 works on deeply nested archives** — staged names were long enough to blow past Windows' 260-character path limit, which failed *every* file with an unexplained error; an over-long path is now refused up front, with the number
- In-place replacement and the mode 8 delete now require a pixel-identical check, not just "the file decodes"
- Safe Mode classifies a thumbnail by size as well as by tag, so a full-size IR `MASK` page is always treated as a real page
- "Repeat last workflow" rebuilds the command for the PowerShell it is about to run; it could previously turn Safe Mode back on

⚠️ **Breaking:** `-ThumbPage 0` is now refused (exit 1). It only ever produced files this toolkit would not touch again.

See [`bugs_fixed.md`](bugs_fixed.md) for the complete list.

---

## Earlier releases

Per-release notes for v2.0, v2.2, v2.3 and v2.4 are kept at the repository root
(`RELEASE_v2.0.md`, `RELEASE_v2.2.md`, `RELEASE_v2.3.md`, `RELEASE_v2.4.md`).
