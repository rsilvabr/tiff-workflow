# Known issues by version

The bugs that changed **files the toolkit wrote**, not the ones that only stopped a run, refused
a file or printed something wrong. For each one: which versions wrote such files, how to tell,
and what to do. Everything else that was fixed is in [bugs_fixed.md](bugs_fixed.md).

Most of them are tags and metadata that a compressed file lost or gained next to its original.
Six lost a photo; the last of them, "A gray TIFF with an extra channel, stored one channel after the
other, lost its picture" below, was fixed in 3.4.0-dev21.
Others changed pixel values: a signed, 32-bit integer or 16-bit float TIFF rewritten in another sample
format, a 32- or 64-bit float TIFF rewritten with its samples rounded, a 16-bit TIFF taken for padded
and rounded to 8 bits, and some rare kinds (CIELab, a planar palette, an alpha at an odd depth, YCbCr at an odd depth, whole-number
samples of 24 to 31 bits). One, "A gray TIFF with 0 = white" below, makes a negative of some kinds of gray TIFF: but for
two kinds named there, it loses no sample.

## Find the files a version wrote

Every TIFF `compress` rewrites records the version that rewrote it in its XMP history
(`xmpMM:History`, the *SoftwareAgent* field: `tiff-workflow 3.3.0 (https://...)`), since v2.8.0
(the wizard's padded conversion since v2.7). To list the files a range of versions rewrote, with
[ExifTool](https://exiftool.org/) (in `cmd`, from any folder; for a folder whose own path has
Japanese or other letters your Windows does not write, see below):

```
exiftool -r -ext tif -ext tiff -if "$HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev1 )/" -p "$Directory/$FileName" "D:\Photos"
```

The part between the slashes is a regular expression on the version: `([0-2]\.|3\.[0-3]\.|3\.4\.0-dev1 )`
is every version before 3.4.0-dev2. The originals in `OLD_TIFFs\` carry no entry of the toolkit
and are not listed.

**cmd or PowerShell.** The exiftool lines of this page are written for `cmd`. Pasted in PowerShell
they list nothing and say only `files failed condition`: PowerShell takes each `$` inside double
quotes for its own. In PowerShell, put each argument that holds a `$` in single quotes instead,
and write each `'` inside it twice (`|| ''` becomes `|| ''''`). Four entries give both forms.

**A folder whose path has Japanese letters** (or any your Windows does not write in its own
language): exiftool answers `No matching files`, which reads like "nothing is wrong". Every
exiftool command of this page has that limit. Name the folder above it, or go into it and give a
point instead:

```
cd /d "D:\Photos\190815_伊豆沼"
exiftool -r -ext tif -ext tiff -if "..." -p "$Directory/$FileName" .
```

Not found this way: a file rewritten before v2.8.0, and the ZIP that `copy-exif --compress-zip`
writes (it adds no history entry).

## The list, newest first

### copy-exif rounds EXIF values, puts the JPEG's own tags on the TIFF and empties its Copyright and comment -- before 3.4.1

**What:** copy-exif took everything the JPEG's EXIF says, as it is printed, and the line said `OK`. The picture and its
ICC profile never changed. In the TIFF:

- **An empty Copyright and an empty comment replaced the TIFF's own.** Every Fuji S3 Pro and S5 Pro JPEG and RAF holds a
  Copyright of 511 spaces and an empty `UserComment`: a TIFF whose owner had filled them in lost both, on **every** pair of these cameras. So did
  any other text the JPEG holds empty, such as the name of a lens written by hand.
- **Numbers were rounded**: `MaxApertureValue` 2.8284 became 2.8, `ApertureValue` 6.342 became 6.3, a focal length of
  84.24 mm became 84.2.
- **The JPEG's colour tags came along**: `WhitePoint`, `PrimaryChromaticities`, `ColorSpace`, `Gamma`. A TIFF in sRGB beside
  a JPEG in Adobe RGB then says Adobe RGB next to its sRGB profile. A program that reads these tags instead of the profile
  would show other colours.
- **A TIFF of an S3 Pro with its EXIF from the RAF went from 300 to 72 dpi** (the RAF's preview says 72). Only the print size.
- `Software` and `ModifyDate` became the camera's (harmless; the program and the date of the export are gone).

**Which versions:** every version before 3.4.1, 3.4.0 included.

**What to do, in this order:**

1. **Do not run 3.4.0 or an older version again to mend anything**: it empties Copyright and comment. Use 3.4.1 or later.
2. **Run copy-exif 3.4.1 or later again on the same folders**, with the JPEG or RAF still beside the TIFFs. It writes the exact numbers and
   leaves the TIFF's own Copyright, comment, artist and description alone. **It puts the date of the JPEG back over a date you corrected in the TIFF**: do a dry
   run first (`--dry-run`) and look for `date replaced` in its lines.
3. What was replaced does not come back that way. The commands below find it and say what can be done.

The commands only list files, but for those that say so. Go into the folder first (`cd`). In PowerShell a folder with `[ ]` in its name needs
`Set-Location -LiteralPath '...'`: `cd` says that it does not exist, and the command then runs in the folder you were in. **Look at the folder in the prompt before you
run a command that writes**: Windows PowerShell 5.1 started in a folder with `[ ]` stands in `C:\Windows\System32\WindowsPowerShell\v1.0`. In PowerShell:

**A TIFF without its EXIF.** The commonest case, and no fault of any version: copy-exif never ran on it. This lists the TIFFs without a date of the shot
(scans have none either). With the JPEG or RAF beside them, run copy-exif.

```
exiftool -r -m -ext tif -ext tiff -if 'not $ExifIFD:DateTimeOriginal' -p '$Directory/$FileName' .
```

**Rounded numbers.** A Fuji camera stores these three values in hundredths; a rounded one is no longer a hundredth. Made for the S3 Pro and S5
Pro: files of other cameras can be listed although nothing is wrong with them. Running 3.4.1 again mends them. (Exports of Capture One are left out:
copy-exif did not write them. A TIFF without `MaxApertureValue` is not listed either, whatever is rounded in it; the files of these two cameras have it.)

```
exiftool -r -m -ext tif -ext tiff -if 'not $IFD0:Software =~ /Capture One/ and (($ExifIFD:MaxApertureValue#>0 and abs(abs(200*log($ExifIFD:MaxApertureValue#)/log(2))-int(abs(200*log($ExifIFD:MaxApertureValue#)/log(2))+0.5))>0.02) or ($ExifIFD:ApertureValue#>0 and abs(abs(200*log($ExifIFD:ApertureValue#)/log(2))-int(abs(200*log($ExifIFD:ApertureValue#)/log(2))+0.5))>0.02) or ($ExifIFD:ShutterSpeedValue#>0 and abs(abs(100*log($ExifIFD:ShutterSpeedValue#)/log(2))-int(abs(100*log($ExifIFD:ShutterSpeedValue#)/log(2))+0.5))>0.02))' -p '$Directory/$FileName' .
```

**The JPEG's colour tags beside a profile.** Running again does not take them out: the TIFF's own are gone, and they are not needed beside
a profile. The second command removes them (and `ComponentsConfiguration`, which came the same way) from exactly the files the first one lists; the
profile, the picture and the date stay. It leaves the file as it was beside each one, as `<name>_original`: as large as the photo.

```
exiftool -r -m -ext tif -ext tiff -if '$IFD0:WhitePoint =~ /^0\.313 0\.329\b/ and $ICC_Profile:ProfileDescription' -p '$Directory/$FileName  $ICC_Profile:ProfileDescription' .
```

```
exiftool -r -m -P -ext tif -ext tiff -if '$IFD0:WhitePoint =~ /^0\.313 0\.329\b/ and $ICC_Profile:ProfileDescription' '-IFD0:WhitePoint=' '-IFD0:PrimaryChromaticities=' '-ExifIFD:ColorSpace=' '-ExifIFD:Gamma=' '-ExifIFD:ComponentsConfiguration=' .
```

These two do not find a TIFF whose white point is still Hyper Utility's own and whose `ColorSpace` alone came from the JPEG: it says sRGB beside a profile that is
not sRGB (Adobe RGB, for example). Programs that use the profile show the right colours. The next two list such files and take out that one tag, nothing else. They go by what the
file says, not by who wrote it, so the first shows the profile too:

```
exiftool -r -m -ext tif -ext tiff -if '$ExifIFD:ColorSpace# == 1 and $ICC_Profile:ProfileDescription and not $ICC_Profile:ProfileDescription =~ /sRGB/i' -p '$Directory/$FileName  $ICC_Profile:ProfileDescription' .
```

```
exiftool -r -m -P -ext tif -ext tiff -if '$ExifIFD:ColorSpace# == 1 and $ICC_Profile:ProfileDescription and not $ICC_Profile:ProfileDescription =~ /sRGB/i' '-ExifIFD:ColorSpace=' .
```

**S3 Pro at 72 dpi**, and the command that puts 300 back (it leaves an `_original` too):

```
exiftool -r -m -ext tif -ext tiff -if '$IFD0:Model =~ /S3Pro/ and $IFD0:XResolution == 72' -p '$Directory/$FileName' .
```

```
exiftool -r -m -P -ext tif -ext tiff -if '$IFD0:Model =~ /S3Pro/ and $IFD0:XResolution == 72' '-IFD0:XResolution=300' '-IFD0:YResolution=300' .
```

**A Copyright that was emptied.** This finds the TIFFs that still have it in their XMP or IPTC. One that had it only in the EXIF cannot
be told from one that never had any. Type it again, or take it from a backup; 3.4.1 leaves it alone.

```
exiftool -r -m -ext tif -ext tiff -if '($XMP-dc:Rights =~ /\S/ or $IPTC:CopyrightNotice =~ /\S/) and not length $IFD0:Copyright' -p '$Directory/$FileName' .
```

**The `_original` files**, once you have looked at the photos (it asks before it deletes):

```
exiftool -r -ext tif -ext tiff -delete_original .
```

The same lines for `cmd`, typed or in a `.cmd` file:

```
exiftool -r -m -ext tif -ext tiff -if "not $ExifIFD:DateTimeOriginal" -p "$Directory/$FileName" .
exiftool -r -m -ext tif -ext tiff -if "not $IFD0:Software =~ /Capture One/ and (($ExifIFD:MaxApertureValue#>0 and abs(abs(200*log($ExifIFD:MaxApertureValue#)/log(2))-int(abs(200*log($ExifIFD:MaxApertureValue#)/log(2))+0.5))>0.02) or ($ExifIFD:ApertureValue#>0 and abs(abs(200*log($ExifIFD:ApertureValue#)/log(2))-int(abs(200*log($ExifIFD:ApertureValue#)/log(2))+0.5))>0.02) or ($ExifIFD:ShutterSpeedValue#>0 and abs(abs(100*log($ExifIFD:ShutterSpeedValue#)/log(2))-int(abs(100*log($ExifIFD:ShutterSpeedValue#)/log(2))+0.5))>0.02))" -p "$Directory/$FileName" .
exiftool -r -m -ext tif -ext tiff -if "$IFD0:WhitePoint =~ /^0\.313 0\.329\b/ and $ICC_Profile:ProfileDescription" -p "$Directory/$FileName  $ICC_Profile:ProfileDescription" .
exiftool -r -m -P -ext tif -ext tiff -if "$IFD0:WhitePoint =~ /^0\.313 0\.329\b/ and $ICC_Profile:ProfileDescription" -IFD0:WhitePoint= -IFD0:PrimaryChromaticities= -ExifIFD:ColorSpace= -ExifIFD:Gamma= -ExifIFD:ComponentsConfiguration= .
exiftool -r -m -ext tif -ext tiff -if "$ExifIFD:ColorSpace# == 1 and $ICC_Profile:ProfileDescription and not $ICC_Profile:ProfileDescription =~ /sRGB/i" -p "$Directory/$FileName  $ICC_Profile:ProfileDescription" .
exiftool -r -m -P -ext tif -ext tiff -if "$ExifIFD:ColorSpace# == 1 and $ICC_Profile:ProfileDescription and not $ICC_Profile:ProfileDescription =~ /sRGB/i" -ExifIFD:ColorSpace= .
exiftool -r -m -ext tif -ext tiff -if "$IFD0:Model =~ /S3Pro/ and $IFD0:XResolution == 72" -p "$Directory/$FileName" .
exiftool -r -m -P -ext tif -ext tiff -if "$IFD0:Model =~ /S3Pro/ and $IFD0:XResolution == 72" -IFD0:XResolution=300 -IFD0:YResolution=300 .
exiftool -r -m -ext tif -ext tiff -if "($XMP-dc:Rights =~ /\S/ or $IPTC:CopyrightNotice =~ /\S/) and not length $IFD0:Copyright" -p "$Directory/$FileName" .
```

(Tested as printed in a Japanese folder, typed in `cmd`, in a `.cmd` file, in PowerShell 7 and in Windows PowerShell 5.1, on 33 TIFFs: 8 that
3.4.0 wrote, 7 of them after 3.4.1 ran again, 7 that only 3.4.1 wrote, 3 copy-exif never saw, and 8 made for these commands. Without EXIF: the 2 that have none. Rounded numbers: the 8
and no other. Colour tags: the 8 and the 7 run again. `ColorSpace` alone: the 2 made ones that say sRGB beside an Adobe RGB profile. 72 dpi: the 4 of the S3 Pro. Copyright: the 2
that had it in their XMP, not the one that holds only spaces there; and, on other made files in the same four places, the 3 of 6 that still had it in their XMP, their IPTC or both.)

A TIFF `compress` wrote can hold primaries and a white point it never had, for another reason: see
[sRGB primaries](#srgb-primaries-white-point-and-colorspace-uncalibrated-in-a-file-with-another-profile----before-340-dev2) below.

### copy-exif on a network share could leave only `<photo>_exiftool_tmp` -- before 3.4.1

**What:** ExifTool wrote the EXIF into the TIFF in place. On a network share, with the photo open in another program that allows deleting it (many viewers and
indexers do), its last step failed after the old file was gone: the photo's name was empty, and the whole new file was left as `<photo>_exiftool_tmp`. The line said
`ERROR (exiftool EXIF)`. On a local disk it does not happen. Repeated here on this computer's own share; no real case is known.

**What to do:** look for such files (`dir /s /b *_exiftool_tmp`, or `*.leftover`: a later run renames them and never deletes them). When no TIFF of that name is beside one, rename it
back. Since 3.4.1 ExifTool never writes to the photo: the photo stays until the checked file takes its place in one step.

### copy-exif took the develop settings of an edited JPEG along, and its keywords replaced the TIFF's -- before 3.4.1

**What:** from a JPEG with XMP (one that went through Lightroom or the like; a camera's has none, or only "rating 0") every property was copied: crop and develop settings, which Lightroom
may then apply to the TIFF, some under another name; the JPEG's keywords, rating and captions replaced the TIFF's own, also a Nikon's "rating 0" the TIFF's stars. The line said `OK`. From a JPEG
with IPTC the TIFF's own values longer than the IPTC limits were cut, and Japanese in an IPTC that does not say that it is UTF-8 was written anew as `Œ©o‚µ`.

**Which files**, in PowerShell, from inside the folder (TIFFs that hold crop or develop settings; one exported by Lightroom or Camera Raw holds its own, so look before you change anything):

```
exiftool -r -m -ext tif -ext tiff -if '$XMP-crs:HasSettings or $XMP-crs:HasCrop' -p '$Directory/$FileName' .
```

**What to do:** what was replaced does not come back; take it from a backup or type it again. `exiftool -XMP-crs:all= photo.tif` takes the settings out. Since 3.4.1 only captions, keywords, rating,
place and rights come, and only where the TIFF has none.

### What copy-exif still does not do -- 3.4.1

Rare, and the EXIF and the picture are right in each of them:

- A TIFF with more than 1,000 keywords that gets one more from the JPEG loses those after the 1,000th (ExifTool's limit). The line is a `WARN` that names the keywords as not copied whole.
- When IPTC comes from the JPEG, the checksum of the IPTC in the TIFF's Photoshop block (`IPTCDigest`) is not renewed: Photoshop then takes the IPTC for newer than the XMP.
- A TIFF whose file name has 230 to 242 characters is an `ERROR` (path too long) and stays as it was: the new file beside it has a longer name. 3.4.0 still wrote it. Shorten the name.
- A JPEG in a folder or with a name that holds a `%` is refused when ExifTool warns while it reads it (`ERROR (metadata container failed - EXIF copy refused)`, as before 3.4.1);
  5 of 97 test JPEGs. Rename the folder for the run.

### Four rare ways to lose a photo or an edit -- before 3.4.1

None is known to have happened to a real photo. Every version before 3.4.1 did them; the lines said `OK`.

- **A damaged ZIP (Deflate) preview page behind an uncompressed or LZW photo** was rewritten as a sound one, by `compress` and by `copy-exif
  --compress-zip`: only the first page's compression decided whether the strips were checked. The photo itself was right; the preview has wrong
  pixels under a valid checksum. Nothing in the file says so; an original in `OLD_TIFFs\` still shows the damage. Now an ERROR, the file as it was.
- **An edit saved during a run that kept the size and the date of the photo** (`exiftool -P` often does) was replaced by the compressed copy of
  the photo as it was before (mode 8, `copy-exif --compress-zip`), or moved to `OLD_TIFFs\` (modes 0 and 9). Now the edit stays and the line is an ERROR. Still not seen: a
  program that writes into the file itself and puts the date back. Do not edit photos in a folder while a run works on it.
- **A folder whose name ends in a dot, beside one without it** (`roll.` and `roll`; they come from macOS or a network share): mode 2
  wrote the photo of `roll` a second time, under the name of the other folder's photo. The originals stayed. Look for `_v2` files that show the same
  photo twice. Now such a folder is an ERROR and is not read. (One that ends in a space was only mistaken when it was the input folder itself.)
- **`tools/move_old_backups.py` replaced a photo on the backup drive** whose name it wanted, when Windows did not let it look at that photo. Now FAILED, both files as they were.

**The History entry can be missing**, before 3.4.1, in a TIFF whose XMP holds one property twice or only zero bytes: ExifTool left the entry out
without an error, so the commands of this page do not list such a file. The padded conversion replaced it all the same. Now the line says
`[history not written]`, and the padded conversion leaves the photo as it is.

### copy-exif rewrote a TIFF's own IPTC with a camera's JPEG: long values cut, rare records written, two blocks merged -- before 3.4.0

**What:** to relabel a TIFF's own IPTC in the character set of the JPEG's, copy-exif copies that IPTC onto itself
before the camera's tags. Before 3.4.0 it did so whenever the TIFF had an IPTC tag of its own, also with a camera's
JPEG, which brings no IPTC. exiftool then rewrote the TIFF's IPTC: a value longer than the IPTC limit was cut (a
keyword to 64 bytes, a city to 32, a title to 64; Japanese text inside a character, which leaves a broken last
letter), with only a `[Minor] ... truncated` warning and `OK`; IPTC in a rare record of the Photoshop block (`MeSa`)
got the TIFF's datasets; two IPTC records in that block traded datasets; and a Photoshop block whose IPTC differed
from the tag's was overwritten with the tag's. The EXIF was right.

**Which versions:** every version before 3.4.0, on TIFFs with an IPTC tag of their own (a Capture One or Lightroom
export, a scan tagged later; not a Hyper Utility export, which has none). Since 3.4.0 the self-copy runs only
when the JPEG brings IPTC: with a camera's JPEG the TIFF's IPTC stays byte for byte. With a JPEG that brings IPTC it
still did what it did until 3.4.1, which writes nothing when a value would be cut. No such file is known among real
photos: copy-exif's targets carry no IPTC tag.

**Which files**, in `cmd` (the TIFFs whose IPTC tag exiftool rewrote; from inside the folder, as above):

```
exiftool -r -ext tif -ext tiff -if "$IFD0:IPTC-NAA and $IPTC:EnvelopeRecordVersion" -p "$Directory/$FileName" .
```

In PowerShell the same line with single quotes:

```
exiftool -r -ext tif -ext tiff -if '$IFD0:IPTC-NAA and $IPTC:EnvelopeRecordVersion' -p '$Directory/$FileName' .
```

(Tested in both: on seven TIFFs with IPTC of their own, copy-exif 3.4.0-dev29 with a camera's JPEG made six listed --
the self-copy adds an EnvelopeRecordVersion; a TIFF without IPTC and one with XMP only in its block were not listed,
and nothing new was listed with 3.4.0. A TIFF whose IPTC already had an EnvelopeRecordVersion is listed
whether copy-exif ran or not.)

**What to do:** compare the IPTC of each file listed with a copy made before the run (`exiftool -a -G1 -s
-IPTC:all`); a value cut short comes back only from that copy.

### copy-exif wrote the camera's EXIF into a thumbnail page's or a SubIFD's own EXIF directory too -- before 3.4.0

**What:** exiftool reads the EXIF, GPS and Interoperability directory of every page of a TIFF, and of a SubIFD (an
image inside a page), under page 0's names, and writes into all of them. On a TIFF with such a directory on a later
page (a thumbnail or preview page) or inside a SubIFD, copy-exif wrote the camera's EXIF (and with a JPEG that has GPS,
its GPS) into that directory too, in place, and said `OK`: that page's own EXIF (or GPS) was overwritten, with no copy
kept. With `--compress-zip` the TIFF then got no ZIP (`ERROR (private tags 34665 would be lost)`, 34853 or 330, exit 1),
but its EXIF was written all the same.

**Which versions:** every version before 3.4.0. Since 3.4.0 such a TIFF is left alone: `SKIP (EXIF not copied -
page 1 has its own EXIF directory (tag 34665), which exiftool would write the camera's tags into too)`. No such file is
known among real photos: none of 160 test TIFFs has this shape, and a Hyper Utility TIFF (what copy-exif is for) has
no EXIF of its own on any page.

**Which files**, in `cmd` (the TIFFs with two EXIF or GPS directories; from inside the folder, as above):

```
exiftool -r -ext tif -ext tiff -a -m -if "$Copy1:ExifIFD:ExifVersion or $Copy1:ExifIFD:DateTimeOriginal or $Copy1:GPS:GPSVersionID" -p "$Directory/$FileName" .
```

In PowerShell the same line with single quotes:

```
exiftool -r -ext tif -ext tiff -a -m -if '$Copy1:ExifIFD:ExifVersion or $Copy1:ExifIFD:DateTimeOriginal or $Copy1:GPS:GPSVersionID' -p '$Directory/$FileName' .
```

(Tested in both, on TIFFs 3.4.0-dev29 wrote this way -- EXIF on pages 0 and 1, on page 1 only, GPS on pages 0 and 1 with a
GPS JPEG, EXIF in a SubIFD, in IFD0 and a SubIFD: all listed; a one-page TIFF with EXIF, a TIFF with XMP on two pages
and one with a SubIFD without EXIF: not listed. It lists such a TIFF also when copy-exif never ran on it: one whose
directories hold the same camera tags is one it wrote.)

**What to do:** the overwritten EXIF of the other page or the SubIFD comes back only from a copy of the TIFF made
before the run. Page 0's EXIF is the camera's, as copy-exif meant.

### compress gave page 0 the EXIF or GPS of another page, or of a SubIFD -- before 3.4.0

**What:** compress copies the metadata onto the file ImageMagick wrote with exiftool, which reads the EXIF, GPS and
Interoperability directory of every page and of a SubIFD under page 0's names: the last one read was written as page 0's.
On a TIFF with an EXIF (or GPS) directory on a later page, or inside a SubIFD, the copy's page 0 got the date (or GPS
position) of page 1 or of the SubIFD, and the later page or the SubIFD lost its own. The comparison with the original
did not see the swap (its reading keeps one value per tag); the line said only `WARN (ZIP ok) [private tags lost: 34665]`
(34853 for GPS, 40965 for an Interoperability directory, 330 for a SubIFD). Modes 0/9 and the copy modes 1-7 wrote such copies; mode 8 and the in-place modes 2
and 5 refused the file (`SKIP (private tags ... would be lost)`).

**Which versions:** every version before 3.4.0. Since 3.4.0 such a file is left alone in every mode: `SKIP (not
rewritten - page 1 has its own EXIF directory (tag 34665), which exiftool reads as page 0's)`. No such file is known
among real photos (none of 160 test TIFFs has this shape).

**Which files:** the original is in `OLD_TIFFs\` (modes 0/9), or the copy in `ZIP\` or the output folder (modes 1-7)
sits next to it. The logs name them (PowerShell, in the folder the backend or the wizard ran from):

```
Select-String -Path "Logs\compress_tiff_zip\*.log" -Pattern "private tags lost: [^\]]*\b(34665|34853|40965|330)\b" -Encoding UTF8 | Format-List Filename, Line
```

(Tested on the log of 3.4.0-dev29's mode 0 over such files. A `330` line is also a SubIFD without EXIF, which only lost the
SubIFD -- the entry is a loss either way.)

**What to do:** keep the original. Delete OLD_TIFFs keeps such a backup (`page 1: tag 34665 lost`, or the 330 or 34853
of its page), and Restore with Overwrite puts the original back over the copy. A copy in `ZIP\`: delete it and keep the
original.

### The padded conversion wrote a 16-bit TransferFunction or GrayResponseCurve into the 8-bit file -- 3.4.0-dev5 to 3.4.0-dev26

**What:** a TransferFunction (tag 301) holds one table of 2 ^ depth values per channel: 3 x 65,536 in a 16-bit RGB
file, 3 x 256 in an 8-bit one. A GrayResponseCurve (tag 291) holds one of 2 ^ depth values. The wizard's padded
conversion carried a 16-bit page's table byte for byte into the 8-bit file. The picture is right; libtiff, and the
programs built on it, ignore the tag of that file (`Incorrect count for "TransferFunction"; tag ignored`). The 16-bit
original is in `OLD_PADDED\`.

**Which versions** (development versions only):

- a table on page 0: 3.4.0-dev5 to 3.4.0-dev26. With a `%` in the path, a TransferFunction on page 0 was refused
  (`FAILED: metadata not carried`); a GrayResponseCurve was carried all the same.
- a table on a later page (a scan's preview or infrared page): 3.4.0-dev23 to 3.4.0-dev26, with or without a `%`.
  Before 3.4.0-dev23 the conversion skipped a file whose other pages are not thumbnails.
- 3.4.0-dev4 and earlier dropped the table of page 0 (the entry "The wizard's padded conversion lost tags" below).

Since 3.4.0-dev27 such a file is not converted: `padded, but not converted: its TransferFunction cannot be carried to 8
bits` (`page 1: its ...` for a later page). Such files are rare: none among the test files, and none of 18,206 TIFFs of
a real library has either tag.

**Which files**, in `cmd` (the first three pages of each file; for a file of more pages, add the same clause for `IFD3`):

```
exiftool -m -r -ext tif -ext tiff -if "($IFD0:BitsPerSample.$IFD0:TransferFunction.$IFD0:GrayResponseCurve) =~ /^8\D.*\d{6,} bytes/ or ($IFD1:BitsPerSample.$IFD1:TransferFunction.$IFD1:GrayResponseCurve) =~ /^8\D.*\d{6,} bytes/ or ($IFD2:BitsPerSample.$IFD2:TransferFunction.$IFD2:GrayResponseCurve) =~ /^8\D.*\d{6,} bytes/" -p "$Directory/$FileName" "D:\Photos"
```

In PowerShell the same line with single quotes:

```
exiftool -m -r -ext tif -ext tiff -if '($IFD0:BitsPerSample.$IFD0:TransferFunction.$IFD0:GrayResponseCurve) =~ /^8\D.*\d{6,} bytes/ or ($IFD1:BitsPerSample.$IFD1:TransferFunction.$IFD1:GrayResponseCurve) =~ /^8\D.*\d{6,} bytes/ or ($IFD2:BitsPerSample.$IFD2:TransferFunction.$IFD2:GrayResponseCurve) =~ /^8\D.*\d{6,} bytes/' -p '$Directory/$FileName' "D:\Photos"
```

(Tested in both, on the files 3.4.0-dev26 converted -- a TransferFunction on page 0, one on page 1, a
GrayResponseCurve -- listed; and on their originals, a real 16-bit photo with a TransferFunction and 8-bit files with
tables of their own size, not listed. `tests/test_audit_round61.py` runs it. `-m` matters: without it a page that lacks
one of the tags is never listed.)

**What to do:** keep the original in `OLD_PADDED\` next to each file it lists. To drop a TransferFunction that nothing
reads, `exiftool -IFD0:TransferFunction= <file>` (`-IFD1:` for page 1); exiftool cannot delete a GrayResponseCurve.
To have a table of the right size, put the original back and keep it 16-bit.

### copy-exif `--compress-zip` replaced a TIFF whose tags cannot be read, and lost a private tag -- before 3.4.0-dev27

**What:** a TIFF with a tag given twice, or a tag of the type the newer Exif 3 added, cannot be read by the toolkit's
own tag reader, so the check that the ZIP carried every tag cannot be made. `copy-exif --compress-zip` replaced such a
TIFF with its ZIP all the same; a tag nothing carries (a private tag of a program) was lost with it. In place nothing
else is left of it; with `--output-dir` the TIFF in the input folder is whole.

**Which versions:** every version before 3.4.0-dev27. 3.4.0-dev21 to dev26 said so in the line: `OK+ZIP [tags not
checked: ...]`; earlier versions said `OK+ZIP`. `compress` refuses the same file (`ERROR (metadata not carried: the
tags cannot be read ...)`). Since 3.4.0-dev27 copy-exif writes the EXIF and no ZIP: `OK+SKIP-ZIP (the tags cannot be
read: ...)`. No such file is known among real photos.

**Which files:** the logs of 3.4.0-dev21 to dev26 name them (PowerShell, in the folder the backend ran from):

```
Select-String -Path "Logs\Copy-S5Pro-Exif\*.log" -Pattern "tags not checked" -Encoding UTF8 | Format-List Filename, Line
```

**What to do:** nothing brings the lost tag back but a copy of the TIFF made before the run.

### A page whose header does not fit what it holds was compressed with part of it -- before 3.4.0-dev25 (inside LZW and PackBits strips: before 3.4.0-dev26)

**What:** a page of a TIFF says how many rows, channels and bits it has, and where its strips are. A made-up or damaged
file can hold more than it says: one strip of 64 rows where the page says 32. `compress` (every mode) and `copy-exif
--compress-zip` rewrote such a page through ImageMagick, which goes by what the page says: the copy holds the 32 rows
the header names. Every program that goes by the header shows the same picture in both files; the other rows were only
in the original. In modes 0 and 9 the original went to `OLD_TIFFs\`, and Delete OLD_TIFFs took the copy for a complete
one and deleted it.

**Which versions:** every version before 3.4.0-dev25 (`OK (Uncompressed -> ZIP)`); a page that says one channel and
holds three was refused after the write (`sample layout changed`). 3.4.0-dev25 refuses such a file where its strips are
stored uncompressed, at any depth (`SKIP (not rewritten - page 0 does not fit its samples (...) ...)`, `OK+SKIP-ZIP` in
copy-exif), but not where the rows are inside an LZW or PackBits strip (`OK (LZW -> ZIP)`), and its Delete OLD_TIFFs
deleted the backup of such a one (`[OK]`). Since 3.4.0-dev26 those strips are decoded wherever the output takes the
photo's place with no copy kept: `compress` in mode 8, in mode 2 into its own input folder and in mode 5 on a TIFF inside
`ZIP\`, and `copy-exif --compress-zip` in place refuse that file too (`... (a strip holds 4096 bytes once decoded (LZW),
and its rows 2048) ...`), and Delete OLD_TIFFs and Restore decode every backup and keep such a one (`WRONG_COPY (page 0
does not fit its samples ...)`). Where the copy is written elsewhere and the original stays (modes 0 and 9 keep it in
`OLD_TIFFs\`, where Delete OLD_TIFFs now keeps it; a copy mode writing to another folder leaves it in place), the copy is
still written, as before: decoding LZW takes a few seconds a file. No version sees these: rows hidden past the picture's edge in the padding of a tile or in the last strip, up to a whole strip (writers round both up and leave anything there; ImageMagick leaves the rows of the tile before); an excess that is no whole number of rows or channels and is smaller than its strip, or than 4 KiB where the strip is smaller; an excess under 512 bytes; an excess of zero bytes (taken for padding); a JPEG strip; the LZW of before 1991; a strip whose LZW stops, at a code nobody can read, inside its rows (nobody reads that strip).
Such files are rare: no camera, scanner or editor known here writes one, and none of 18,206 TIFFs of a
real library is one (all its LZW strips decoded).

**Which files:** the copy cannot be told from a good one. Run Delete OLD_TIFFs of 3.4.0-dev26 or later over the folder:
it reads every backup in `OLD_TIFFs\`, its LZW, PackBits and Deflate strips decoded, and keeps such a one, named in its
list with `WRONG_COPY (page N does not fit its samples`. Of a photo compressed in mode 8, or by `copy-exif --compress-zip`
in place, and of a backup an earlier Delete OLD_TIFFs deleted, nothing else is left.

**What to do:** keep the backups Delete OLD_TIFFs names so: each is the whole file. Restore keeps both files of such a
pair; to have the original in the photo's place, move it there yourself.

### An 8-bit page whose header does not fit what it holds lost part of it in the padded conversion -- before 3.4.0-dev24

**What:** a page of a TIFF says how many channels it has and of how many bits. A made-up or damaged file can
say one thing and hold another: a page that says gray, one channel, and holds three (its `BitsPerSample`
has three values), or one that does not say how many it has. Beside a padded 16-bit page, the wizard's
padded conversion rewrote such an **8-bit** page through ImageMagick, which goes by what the page says: the
8-bit file holds the first third of the bytes of that page. Every program that goes by the header shows the
same picture in both files; what the other bytes held is only in the original.

**Which versions:** 3.4.0-dev23 converted such a file whatever its pages were (`OK`, and `Compared by
ImageMagick alone: page 1 (the original: it says 1 sample(s) per pixel, and gives the depth of 3)`).
Before it, the conversion did so only where that page was a thumbnail (marked, and smaller than the photo).
Since 3.4.0-dev24 it refuses the file before writing anything: `SKIPPED: page 1 does not fit its samples`.
The original is in `OLD_PADDED\`, and Delete OLD_TIFFs keeps it (its pages are not the copy's). Such files
are rare: no camera, scanner or editor known here writes one.

**Which files:** the original says it, the converted file does not. This lists the files whose second page
gives more depths than channels (in `cmd`; for a later page write `IFD2`, `IFD3` ... for `IFD1`):

```
exiftool -r -ext tif -ext tiff -if "$IFD1:BitsPerSample and scalar(split / /, $IFD1:BitsPerSample) != ($IFD1:SamplesPerPixel or 1)" -p "$Directory/$FileName" "D:\Photos"
```

and this the files whose first page does (`IFD0`):

```
exiftool -r -ext tif -ext tiff -if "$IFD0:BitsPerSample and scalar(split / /, $IFD0:BitsPerSample) != ($IFD0:SamplesPerPixel or 1)" -p "$Directory/$FileName" "D:\Photos"
```

**What to do:** for each file it lists in an `OLD_PADDED\` folder, keep that original: do not delete it by hand.

### A gray TIFF with an extra channel, stored one channel after the other, lost its picture -- before 3.4.0-dev21

**What:** a TIFF can store its channels together, pixel by pixel, or one whole channel after the other
(`PlanarConfiguration` 2, Planar; a program may call it "per channel"). ImageMagick reads such a file
wrong when it is **gray and has an alpha or another extra channel**: each channel is read over the one
before. The file that is written holds the LAST channel where the picture was. With an ordinary opaque
alpha that is a blank white picture; with an infrared or a mask, it is the infrared or the mask. ImageMagick
reads both files the same way, so every check passed and the line said `OK (Uncompressed -> ZIP)`.

**Fixed for new runs in 3.4.0-dev21:** `compress` refuses such a file in every mode, `SKIP (not rewritten -
page 0 is gray with an alpha or another extra channel, stored one channel after the other ...)`, and
`copy-exif --compress-zip` writes the EXIF and leaves it uncompressed (`OK+SKIP-ZIP`). The files an earlier
version wrote stay as they are. What those versions did, measured on v3.0.0, v3.3.0 and 3.4.0-dev20, at any
depth, `compress` and `copy-exif --compress-zip` (`OK+ZIP`):

- **mode 8, and `copy-exif --compress-zip` in place: the photo is lost.** Its picture is in no file;
- modes 0 and 9: the original is in `OLD_TIFFs\`, but Delete OLD_TIFFs took the copy for a complete
  one and **deleted the original**: the photo is lost then. Since 3.4.0-dev21 it keeps it
  (`WRONG_COPY ...`), and Restore keeps both files and says so;
- modes 1-7, and `copy-exif` with `--output-dir`: the copy is wrong, the original is where it was.

The wizard's padded conversion did the same before 3.4.0-dev20, also to a photo with real 16-bit data
(Diagnose looked at the alpha and called it padded). The original went to `OLD_PADDED\`. Since
3.4.0-dev20 it refuses such a file, and Delete OLD_TIFFs keeps the 16-bit original of one that an earlier
version converted.

Not affected: a gray file with one channel (with 0 = white, see the next entry), and RGB or CMYK however it
is stored. An earlier version refused some of these files with an ERROR: always when the alpha is stored
multiplied into the gray (premultiplied); and by chance, in mode 8 and in `copy-exif`, when there is an
infrared, a mask or any other extra channel that is not an alpha, or more than one extra channel: ImageMagick
leaves a channel unread, and its answer changes from run to run.
Such files are rare.

**Which files:** this lists the files it would happen to (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /IsZero/ and $IFD0:SamplesPerPixel > 1 and $IFD0:PlanarConfiguration =~ /Planar/" -p "$Directory/$FileName" "D:\Photos"
```

It also finds the ones it did happen to, where the original is left: for each file it lists in an
`OLD_TIFFs\` or `OLD_PADDED\` folder, the copy in the folder above holds no picture.

Where no original is left, nothing in the file says it: the copy is stored the other way and looks like
any other. This lists every ZIP file that is gray and has an extra channel:

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /BlackIsZero/ and $IFD0:SamplesPerPixel > 1 and $IFD0:Compression =~ /Deflate/" -p "$Directory/$FileName" "D:\Photos"
```

Open each one. Blank white, or only a mask or an infrared picture: it is one of these. The right picture: it
is fine. The picture as a negative: that is the next entry. Both commands look at the first page only.

**What to do:** with a version before 3.4.0-dev21, keep the files the first command lists out of every run, and
do not run its Delete OLD_TIFFs on their folder. Never delete the originals it finds in `OLD_TIFFs\` or
`OLD_PADDED\`. Where the original is left, move it back over the copy by hand. Where it is not, the picture
can only come from your own backup: no command brings it back.

### A gray TIFF with 0 = white came out as a negative, but for the ordinary 1-, 8- and 16-bit ones -- before 3.4.0-dev21

**What:** a gray TIFF can say that 0 is white (`PhotometricInterpretation` 0, MinIsWhite). ImageMagick
writes such a file as 0 = black and turns the values around with it, so the picture stays the same.
Where the page has a second channel (an alpha, an infrared or any other extra one) it changes the tag
and leaves the values: the file that was written shows the picture **as a negative**. The same happens to a
file with one channel only that is marked `PlanarConfiguration` 2 (Planar; for one channel it means
nothing), and to one whose samples have another depth than 1, 8 or 16 bits: 2, 4, 10, 12 or 14, as some
medical and document scanners write. A **1-bit file with an alpha** belongs here too, whatever its 0 means: the
last one to three pixels of each row came out wrong where its width is no multiple of 4, and with 0 = white
the picture is a negative as well.

**Fixed for new runs in 3.4.0-dev21:** `compress` refuses such a file (`SKIP (not rewritten - page 0 is gray
with 0 = white (MinIsWhite) and ...)`), `copy-exif --compress-zip` writes the EXIF and leaves it
uncompressed, Delete OLD_TIFFs keeps the original of such a copy. The files an earlier version wrote stay as
they are. What those versions did, with an `OK (Uncompressed -> ZIP)`:

- mode 8 wrote the negative over the photo. No other copy is left;
- modes 0 and 9: the original is in `OLD_TIFFs\`, but Delete OLD_TIFFs took the negative for a
  complete copy and deleted it;
- modes 1-7: the copy is a negative, the original is where it was.

`copy-exif --compress-zip` did it too (`OK+ZIP`). The padded conversion did it before 3.4.0-dev20
(its own entry, below). **No sample is lost**: every number is as it was, only what 0 means is
wrong. Two kinds are an exception: a 1-bit file with an alpha lost the pixels named above, in every mode, and a
4-bit one with an alpha has another alpha, in modes 0-7 and 9 (mode 8 and `copy-exif` refused it; the fourth
entry of this list). Nor is it true of a file that has an extra channel AND is Planar: it lost its picture, it belongs
to the entry above, and nothing here helps it. An ordinary gray file, one channel of 1, 8 or 16 bits and
not marked Planar, is not affected, whatever its 0 means.

Measured on v3.0.0, v3.3.0 and 3.4.0-dev20. With one of those, leave these files out of a run, and do not
let its Delete OLD_TIFFs delete their originals.

**Which files:** this lists the ZIP files that are gray, say 0 = black and have an extra channel (in
`cmd`):

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /BlackIsZero/ and $IFD0:SamplesPerPixel > 1 and $IFD0:Compression =~ /Deflate/" -p "$Directory/$FileName" "D:\Photos"
```

A file that always had 0 = black is listed too, and it is fine. Open each one: a negative of the picture
is this entry; a blank white picture, or only a mask or an infrared, is the entry above. And this lists the
files it would happen to:

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /WhiteIsZero/ and ($IFD0:SamplesPerPixel > 1 or $IFD0:PlanarConfiguration =~ /Planar/)" -p "$Directory/$FileName" "D:\Photos"
```

And the ones it would happen to for their depth:

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /WhiteIsZero/ and $IFD0:BitsPerSample !~ /^(1|8|16)( |$)/" -p "$Directory/$FileName" "D:\Photos"
```

All three look at the first page only. The second one lists files of the entry above too (those with an extra
channel that are Planar). The first one cannot list a negative with one channel: nothing in such a file
tells it from any other gray ZIP, except an odd depth. Where the original is left, the second and the third
command find it: for each file they list in an `OLD_TIFFs\` or `OLD_PADDED\` folder, the copy in the folder above is a negative (or lost its
picture, the entry above). Where none is left, look at your gray files.

**What to do:** for a file that shows the negative of its picture, put the tag back (in `cmd`, in the folder
of the file). The picture is then as it was, every sample:

```
exiftool -overwrite_original -P -n -IFD0:PhotometricInterpretation=0 photo.tif
```

Only for a file that IS a negative: on any other one this command makes one. Do not let
a version before 3.4.0-dev21 write it again (`--recompress-zip`): it would be turned once more. It turns the photo only: a
thumbnail that `--generate-thumbnail` put inside the file stays a negative.

### A CIELab TIFF came back with one value of a and b changed -- before 3.4.0-dev21

**What:** ImageMagick writes every a or b of exactly -1 as 0 when it rewrites a CIELab TIFF (Photoshop's
"Lab Color" mode), at 8 bits (255 becomes 0) and at 16 (65535 becomes 0). Every other value is exact, and so
is the lightness. It reads both files alike, so `compress` said `OK` and `copy-exif --compress-zip` `OK+ZIP`.
At 8 bits that is one step of colour in almost neutral places; at 16 bits a 256th of a step. You cannot
see it, but the file is not the one you had. Measured on v3.0.0, v3.3.0 and 3.4.0-dev20.

**Fixed for new runs in 3.4.0-dev21:** a CIELab TIFF is never rewritten, `SKIP (not rewritten - page 0 is
CIELab, where ImageMagick writes every a or b of -1 as 0)`, and Delete OLD_TIFFs keeps the original of an
earlier copy. Nothing here can compress such a file without that change.

**Which files:** all the CIELab ones that are ZIP now, when a version before 3.4.0-dev21 made them so (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /CIELab/" -p "$Directory/$FileName | $IFD0:Compression" "D:\Photos"
```

**What to do:** where the original is in `OLD_TIFFs\`, move it back by hand if one step matters to you.
Where it is not, nothing tells which values were -1.

### A palette TIFF marked Planar, an alpha at 4 or 10 bits, and YCbCr at an odd depth came out wrong in the modes that compare no pixels -- before 3.4.0-dev21

**What:** four more rare kinds that ImageMagick writes wrong:

- a palette TIFF marked `PlanarConfiguration` 2 (Planar), or one with an extra channel that is not an alpha:
  other colours (for the second kind only now and then);
- a gray TIFF of 4 bits per sample with an alpha: the picture is right, the alpha is not;
- an RGB TIFF of 10 bits per sample with an alpha: every sample is a little off;
- a YCbCr TIFF of another depth than 8 or 16 bits per sample (an ordinary YCbCr one has 8, and JPEG inside):
  it becomes RGB, and some very bright or very dark colours turn around. The blue of a near-white pixel
  goes from 255 to 0. At 8 and 16 bits the colours are right.

Here the comparison of the pixels does see it, and where there is one nothing was lost: mode 8 and
`copy-exif --compress-zip` refused such a file (`ERROR (pixel check failed - source preserved)`), and Delete
OLD_TIFFs keeps its original (`PIXEL_DIFF`). **Modes 1-7 compare no pixels, nor do 0 and 9 before Delete
OLD_TIFFs: the copy is wrong, with an `OK`.** The original is where it was, or in `OLD_TIFFs\`. Measured
on v3.3.0 and 3.4.0-dev20. Since 3.4.0-dev21 every mode leaves such a file as it is (`SKIP (not rewritten - ...)`).

**Which files** (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "($IFD0:PhotometricInterpretation =~ /Palette/ and ($IFD0:PlanarConfiguration =~ /Planar/ or $IFD0:SamplesPerPixel > 1)) or (($IFD0:ExtraSamples || '') =~ /ssociated/ and ($IFD0:BitsPerSample eq '4 4' or $IFD0:BitsPerSample eq '10 10 10 10'))" -p "$Directory/$FileName" "D:\Photos"
```

And the YCbCr ones:

```
exiftool -r -ext tif -ext tiff -if "$IFD0:PhotometricInterpretation =~ /YCbCr/ and $IFD0:BitsPerSample !~ /^(8|16)( |$)/" -p "$Directory/$FileName" "D:\Photos"
```

**What to do:** take the original again, and delete the copy.

### A TIFF with whole-number samples of 24 to 31 bits came back with values changed -- before 3.4.0-dev21

**What:** ImageMagick keeps a sample as a 32-bit floating-point number, which holds 23 bits of a whole number
exactly, and not more. A TIFF with 24 or more bits per sample (gray, RGB or CMYK) was written with some values
changed, and the line said `OK (Uncompressed -> ZIP)`, or `OK+ZIP` in `copy-exif --compress-zip`: ImageMagick
compares the two files in the same 32 bits. At 24 bits only 127 of the 16.7 million values change, each by 0.4% of
the whole range; at 25 bits about a quarter of the samples, from 28 on nearly all, by a tiny amount. Measured on
v3.3.0 and 3.4.0-dev20; mode 8 and `copy-exif` in place left no other copy, and after modes 0 and 9 Delete
OLD_TIFFs deleted the original. Up to 23 bits every value comes back. We know no camera or scanner program that
writes 24 bits or more as whole numbers. (32 bits as whole numbers had another fault, before 3.4.0-dev3: its own entry
below. Floating-point TIFFs too.)

**Fixed for new runs in 3.4.0-dev21:** such a file is never rewritten, `SKIP (not rewritten - page 0 has 24 bits
per sample: ImageMagick keeps 23 of them and writes the values changed)`, and Delete OLD_TIFFs keeps the original
of an earlier copy.

**Which files:** all of them, with their compression (in `cmd`; it looks at the first page only):

```
exiftool -r -ext tif -ext tiff -if "$IFD0:BitsPerSample =~ /^(2[4-9]|3[0-2])( |$)/ and ($IFD0:SampleFormat || '') !~ /Float/" -p "$Directory/$FileName | $IFD0:Compression" "D:\Photos"
```

**What to do:** where the original is in `OLD_TIFFs\`, move it back by hand. Where it is not, nothing can tell
which values changed.

### A 16-bit TIFF taken for "padded" was rounded to 8 bits -- before 3.4.0-dev20

**What:** the wizard's "convert padded 16-bit files to 8-bit" (Diagnose, workflow 7, a Diagnose preset
that converts) looked at the visible colour of the first page only. Three kinds of file that are not
padded passed, a fourth that is padded came out as a negative, and a fifth lost its picture. Their history
says `pixel-identical`:

- a file with transparency (an alpha channel) that is padded where it can be seen and holds real
  16-bit colour under fully transparent pixels: that colour was rounded;
- a file whose first page is padded and whose preview page (marked as a reduced image, as a scanner
  program writes it) holds real 16-bit data: the preview was rounded. The photo itself was not;
- a file with signed 16-bit samples: every value moved, by up to 1.2% of the full scale;
- a gray file that says 0 = white (MinIsWhite) and has an alpha or another extra channel, or is marked
  `PlanarConfiguration` 2: every value was kept, but the 8-bit file says 0 = black, so it shows the negative;
- a gray file with an alpha or another extra channel, stored one channel after the other (0 = white or
  black, padded or not): the 8-bit file holds the last channel and **not the picture**. The first entry of
  this list says more.

A page of ordinary 16-bit RGB or gray without transparency was always compared completely, and a file
with an infrared page was always refused: those are not affected. (Since 3.4.0-dev23 a file with an infrared page
is converted when every page is proven padded, and a second reader compares every sample. Before that version, a photo that another
program saved again in the seconds of its conversion was replaced by the 8-bit file of its old version: the new one is in
`OLD_PADDED\`.) The original went to `OLD_PADDED\`,
where the wizard never deletes anything. But when the file had a 16-bit original in `OLD_TIFFs\` (compressed
by mode 0 or 9 first), Delete OLD_TIFFs took the 8-bit copy for a complete one and deleted that
original.

**Which files:** the converted files that have an alpha channel, a second page, signed samples, or are
gray with any extra channel (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$HistoryParameters =~ /16-bit padded/ and $HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev1?[0-9] )/ and (($IFD0:ExtraSamples || '') =~ /ssociated|[12]/ or $IFD1:ImageWidth or ($SampleFormat || '') =~ /Signed/ or ($IFD0:PhotometricInterpretation =~ /BlackIsZero/ and $IFD0:SamplesPerPixel > 1))" -p "$Directory/$FileName" "D:\Photos"
```

(tested on the five kinds converted by 3.4.0-dev19 and, all but the signed one, by v3.3.0, listed, and
on an ordinary padded file converted by them and the files 3.4.0-dev20 converts, not listed;
`tests/test_audit_round54.py` runs it.) The `[12]` is for a file with an alpha AND another extra channel,
whose ExtraSamples exiftool prints as `Unknown (2 0)`. Listed
although most are not affected: every file with a second page, so every one with an 8-bit thumbnail.
Not listed: a file converted before v2.7, which wrote no history entry; a negative with one channel only (the
second command of the entry above finds its original in `OLD_PADDED\`); and a signed file converted
before 3.4.0-dev3, whose 8-bit copy says it is unsigned (its own entry below): look for the `OLD_PADDED\` folders.

**What to do:** where the original is in `OLD_PADDED\` (or in `OLD_TIFFs\`), move it back over the
8-bit file by hand, then run Diagnose on that folder and convert again with 3.4.0-dev20 or later: a file
that is padded on every page is converted as before, any other is refused, with the reason, and stays
as it is. Tags you added to the 8-bit file since are only in that one: copy them first. Where no original is left,
nothing brings the 16-bit values back; the visible picture is unchanged, except in the signed files. A
file that shows the negative of its picture lost nothing: the command of the entry above turns it back,
also without the original. A gray one that is blank, or shows only a mask or an infrared, lost its picture:
only the original has it.
Delete OLD_TIFFs now keeps the backup of such a copy (`REAL_16BIT ...`), and Restore with Overwrite
puts it back (not over a signed one, a negative or one that lost its picture, which nothing here can
judge: move those by hand).

### compress `--generate-thumbnail` wrote a photo from the pixels of another one -- before 3.4.0-dev19

**What:** with embedded thumbnails, a photo whose FILE name has `[ ]` or `{ }` (`a[1].tif`) was read
by ImageMagick as a pattern, and where a file that matches it was in the same folder (`a1.tif`), that
one was read instead. The output under the first photo's name holds the second photo; the line says
`OK`, exit 0, and no check saw it. `0014 [FINAL].tif` next to `0014 F.tif` is such a pair, `b{1,2}.tif`
next to `b2.tif` too. Every version with embedded thumbnails (measured on v3.3.0 and 3.4.0-dev18);
with `--generate-thumbnail` (the wizard's "Generate embedded thumbnails"), and only for such a
pair in ONE folder. `[ ]` in a folder's name never did it, nor did a `%` anywhere in the path.

**Without thumbnails** the same happened only where the photo's whole path has 260 or 261 characters
(an emoji or a rare kanji counts as two): `copy-exif --compress-zip` in place wrote the second photo
over the first, `OK+ZIP`, **and the first is in no file**; mode 2 wrote a wrong copy, the original is
where it was.

- **Mode 8: the photo is lost.** Its own pixels are in no file.
- Modes 0 and 9: the wrong picture is in place, the original is in `OLD_TIFFs\`. The wizard's
  Delete OLD_TIFFs keeps such a backup.
- Modes 1-7: the copy is wrong, the original is where it was.

`thumbnails` made the thumbnail of the other photo in the same case, and `thumbnails --remove` could
delete a photo named like `a[1]_thumb.tif` next to a small `a1_thumb.tif`.
**Which files:** this lists every pair of names that can do it. In PowerShell (paste all of it, with
your folder in the first line):

```
$root = "D:\Photos"
Get-ChildItem -LiteralPath $root -Recurse -File | Where-Object Extension -in '.tif','.tiff' | Group-Object DirectoryName | ForEach-Object {
  $folder = $_.Name; $names = @($_.Group | ForEach-Object Name)
  foreach ($a in $names -match '[\[{]') {
    $p = [regex]::Escape($a) -replace '\\\[([^\]]+)\]', '[$1]'
    $p = [regex]::Replace($p, '\\\{([^}]+)}', { param($m) '(' + $m.Groups[1].Value.Replace(',', '|') + ')' })
    $names | Where-Object { $_ -ne $a -and $_ -match "^$p$" } | ForEach-Object { "$folder : $a  reads  $_" }
  }
}
```

Tested on folders with such pairs (every one listed) and without (`a[1].tif` next to `a2.tif`: not
listed). Nothing listed: no photo of yours was touched. A pair listed is only a possible one: open the
two files, they must be two different pictures. The other photo can also have been moved or renamed
since.
**What to do:** where both names show the same picture, take the first photo from `OLD_TIFFs\` (modes
0/9), compress it again (modes 1-7), or bring it back from your backup (mode 8, `copy-exif`). Since 3.4.0-dev19 each
photo is read by its own name.

### Delete OLD_TIFFs deleted the photo when `OLD_TIFFs` led back to its own folder -- before 3.4.0-dev17

**What:** the wizard's Delete OLD_TIFFs compares each file in `OLD_TIFFs\` with the file of that
name in the folder above and deletes it when they match. Where `OLD_TIFFs` was a junction to the
photo's OWN folder, the two were one file: it matched itself and was deleted -- the only copy.
Measured on v3.3.0 and 3.4.0-dev16. `tools/move_old_backups.py --go` did the same after copying the
photo to the backup drive: there the copy is in its archive. An `OLD_TIFFs` that is a real folder
(what the toolkit makes) or a junction to a different folder was never affected.
**Which files:** only where someone made such a junction. In PowerShell, every `OLD_TIFFs` that is a
link, with the folder it leads to:

```
Get-ChildItem "D:\Photos" -Recurse -Directory -Filter OLD_TIFFs | Where-Object LinkType | Format-List FullName, Target
```

A `Target` that is the folder `OLD_TIFFs` is in is the case: the photos Delete OLD_TIFFs listed as
`DELETED` there are gone. Tested on a junction to its own folder (listed) and a real `OLD_TIFFs`
(not listed). The junction can be gone too: Delete OLD_TIFFs removes an `OLD_TIFFs` left empty.
**What to do:** remove such a junction (`rmdir "D:\Photos\roll\OLD_TIFFs"` in `cmd` removes the link,
not the photos), and bring the missing photos back from your backup drive, or from the archive of
`move_old_backups.py`. Since 3.4.0-dev17 the photo is KEPT, with the reason.

### compress `--overwrite` replaced another photo of the same run, through a linked output folder -- before 3.4.0-dev17

**What:** `compress --overwrite` in a copy mode, where the folder the copies go to is a LINK (a
junction, a `subst` letter) to another folder of the same run: `--mode 2 --input-dir "A;B"
--output-dir` a junction to `B`, or mode 1 where `A\ZIP` is a junction to `B`. A photo of `A`
was written over the photo of the same name in `B`, `OK`, exit 0, and that one is in no file --
except that mode 2 with more than one worker can have copied it first: look for `<name>_v2.tif` in `B`.
Measured on v3.3.0. Named without a link, the same folder was refused. The wizard never passes
`--overwrite`: only a command somebody typed or put in a `.bat` can have done it.
**Which files:** only a run with `--overwrite` in modes 1 to 7. In PowerShell, from the folder that
holds `Logs`:

```
Select-String -Path "Logs\compress_tiff_zip\*.log" -Pattern "Mode: [1-7] .*Overwrite: True" -Encoding UTF8 | Format-List Filename, Line
```

Tested on logs v3.3.0 wrote: the run that replaced a photo (listed) and a run without
`--overwrite` (not listed). Nothing listed: none of the runs logged there did this (look in each
folder you started `compress` from). For a run that is listed, look whether its output folder
(`OutputDir:` in the line, or the `ZIP` folders) is a link to a folder of photos: in PowerShell, `Get-ChildItem "D:\Photos" -Recurse -Directory | Where-Object LinkType | Format-List
FullName, Target`.
**What to do:** in mode 2, open `<name>_v2.tif` in that folder first: it can hold the photo (or a
second copy of the other one). Else export or scan it again, or take it from a backup. Since
3.4.0-dev17 the run refuses it: `ERROR (would replace another source file of this run - refused)`.

### copy-exif `--overwrite` replaced another photo of the same run -- before 3.4.0-dev17

**What:** `copy-exif --overwrite` with several input folders (or `--auto-find`) and an
`--output-dir` that is one of them: where two folders hold a TIFF of the same name (`DSCF0001.tif`
of two sessions), the copy of one photo was written over the other's original, with `OK` and exit
0. The photo that was there is in no file. Then its folder's turn came, and the wrong picture got
the EXIF of the right JPEG. Measured on v3.3.0 and 3.4.0-dev16, also with `--compress-zip`.
**Which files:** the TIFFs of that output folder whose name is also in another input folder; their
EXIF is right, only the picture is the other roll's. The logs tell: in PowerShell, from the folder
that holds `Logs`, the runs whose output folder was also an input folder:

```
Get-ChildItem "Logs\Copy-S5Pro-Exif\*.log" | Where-Object { $t = [IO.File]::ReadAllText($_.FullName); $o = [regex]::Match($t, 'OutputDir: (.+?) \| Staging').Groups[1].Value; $t -match ('(?mi)(Root|Group): ' + [regex]::Escape($o) + '( \(\d+ file|\r?$)') } | Select-Object -ExpandProperty FullName
```

In such a log, a TIFF name with `OK` (or `OK+ZIP`) under two folders was replaced, and so was one
with `OK` under one folder and `MISS` (no JPEG or RAF) under the output folder; `SKIP (exists in
OutputDir)` under the first one is a run without `--overwrite`, which replaced nothing. Tested on
logs v3.3.0 wrote, with input folders and with `--auto-find`. An output folder named another way
(a junction, a `subst` letter) is not found.
**What to do:** export the photo again from its RAF, or take it from a backup. Since 3.4.0-dev17
the run refuses that TIFF: `ERROR (would replace another source file of this run - refused)`.

### copy-exif `--overwrite` deleted the TIFF when `--output-dir` was its own folder by another name -- v3.0.0 to v3.3.0

**What:** `copy-exif --overwrite` with an `--output-dir` that is the TIFF's own folder named another
way (a junction, a `subst` letter, a mapped drive's UNC name): the copy onto itself failed, and the
run then removed the destination as a half-written copy. It was the photo, and it is in no file.
The line was an ERROR, exit 1. The same folder written the same way was never affected. From 3.4.0-dev1
to dev16 the TIFF stayed, written over by its own copy.
**Which files:** the run's log names each one. In PowerShell, from the folder that holds `Logs`:

```
Select-String -Path "Logs\Copy-S5Pro-Exif\*.log" -Pattern "copy to OutputDir failed" -Encoding UTF8 | Format-List Filename, Line
```

Tested on v3.3.0's logs. The same line is also written for a copy that failed for another reason (a
full disk, a read-only folder): there the original is in its place. Look whether the TIFF named in
the line is still in its folder.
**What to do:** export the photo again from its RAF, or take it from a backup. Since 3.4.0-dev17 such
an output folder is refused before anything is written.

### A killed copy-mode run left a broken file under the output's name -- every version before 3.4.0-dev16

**What:** modes 1-7 without `--staging-dir` let ImageMagick write the output (`ZIP\X.tif`, or
the file in `--output-dir`) under its final name, then copied the metadata into it and checked
it there. A run killed in between -- a closed window, a crash, a power cut, Ctrl+C in a wizard
before 3.4.0-dev9 -- left there a file cut short, or a whole image without its EXIF, XMP and
IPTC; every later run skipped it as `SKIP (exists)`, exit 0. Two runs of a copy mode into the same
output folder at once could also leave one file both had written. The original is never touched
by these modes: only the copy is wrong. Since 3.4.0-dev16 the copy is written under a temporary
name and renamed when it is checked.
**Which files:** a complete output carries the toolkit's History entry; a broken one does not. In
`cmd`, the TIFFs of an output folder without it:

```
exiftool -r -m -ext tif -ext tiff -if "$HistorySoftwareAgent !~ /tiff-workflow/" -p "$Directory/$FileName" "D:\Photos\roll\ZIP"
```

Tested on a mode 1 output of 3.4.0-dev16 (not listed), a file ImageMagick wrote without the
metadata copy (listed) and a file cut short in the middle (listed, with `Warning: Bad IFD0
directory`), in `cmd` (`!~` is "does not match"; `-m` makes a missing History an empty
text, which does not match either). Point it at the `ZIP` folders (modes 1/3) or at your `--output-dir` (modes 2, 4-7):
a TIFF of your own in that folder, never rewritten by the toolkit, is listed too. An output
written before v2.8.0 has no History entry either.
**What to do:** delete the listed copies and run the same mode again: the originals are where
they were.

### copy-exif wrote the IPTC of the Photoshop block again, without its character set -- v2.9.1 to 3.4.0-dev13

**What:** `copy-exif` copies a TIFF's own IPTC onto itself before the camera's tags (so a caption
keeps its character set when the JPEG brings UTF-8 IPTC). On a TIFF whose IPTC lives only in its
Photoshop block (Sony's Edit / Exposure X exports; exiftool calls that IPTC `IPTC2`) that self-copy
made a NEW IPTC tag without the character set and without the times: a Japanese caption came out
as `???` there. Without `--compress-zip` the Photoshop block still holds the original. **With
`--compress-zip` ImageMagick then wrote that tag over the block's IPTC: the original text and the
time are gone from the file**, and the line said `OK+ZIP`. Measured on v3.3.0 and 3.4.0-dev13; rare
for copy-exif's usual files (Fuji's converter and Capture One write no Photoshop block, or their
own IPTC tag). Since 3.4.0-dev14 a TIFF without an IPTC tag of its own gets no self-copy. (With
`--compress-zip` such a file can still come out with its IPTC held twice, with nothing lost, when
the camera JPEG's resolution differs from the TIFF's: the IPTC block is then copied back.)
**Which files:** in `cmd`, the TIFFs with an IPTC tag AND IPTC in their Photoshop block that no
`compress` rewrote, with the caption of each:

```
exiftool -r -ext tif -ext tiff -m -if "$IFD0:IPTC-NAA and $IPTC2:ApplicationRecordVersion and not $HistorySoftwareAgent" -p "$Directory/$FileName | tag: $IPTC:Caption-Abstract | block: $IPTC2:Caption-Abstract" "D:\Photos"
```

(`-m` makes a missing tag an empty text, which the condition reads as false; `defined` would be
true for every file.) Tested on the files v3.3.0 and 3.4.0-dev13 wrote with and without
`--compress-zip` (listed, `tag: Legenda ç ???`); not listed: the original, the file 3.4.0-dev14
wrote without `--compress-zip`, and a copy `compress` wrote (it has a History). Listed too, with
the same text in both: a file 3.4.0-dev14 wrote with `--compress-zip` and the IPTC twice.
**What to do:** where `block:` still holds the right text (`--compress-zip` not used), delete the
tag the self-copy made: `exiftool -overwrite_original -IFD0:IPTC-NAA= <file>` (tested: the IPTC
is then the block's, Japanese and time included). Where both show `?`, the text is not in the
file any more: export the photo again from the program that made it.

### A tag ExifTool does not know, in the EXIF or GPS directory, was dropped -- before 3.4.0-dev14

**What:** a rewrite copies the EXIF, GPS and Interoperability directories with exiftool, which
copies only the tags it knows; a tag it does not know there (a maker's or an app's private EXIF
tag) was left out, and the metadata gate, which read the files the same way, did not see it: the
line said `OK`, and Delete OLD_TIFFs let the backup -- the tag's last copy -- go. Every version
(measured on v3.3.0 and 3.4.0-dev6, `compress` mode 8, and the padded conversion). None known
among real files: no such tag in the 160 test TIFFs nor in the 1509 TIFFs of a real library
(read with `exiftool -u`). Since 3.4.0-dev14 the gate reads them (`-u`): such a file is refused,
`ERROR (metadata not carried: ExifIFD:Exif_0xbeef lost ...)`, the original untouched, and
Delete OLD_TIFFs keeps the backup of a copy that lost one.
**Which files:** the originals (in `OLD_TIFFs\`, or anywhere) that hold such a tag, in `cmd`:

```
exiftool -q -q -r -ext tif -ext tiff -u -ExifIFD:all -GPS:all -InteropIFD:all -p "$Directory/${FileName;my $et=$self;undef $_ unless grep {/_0x[0-9a-f]{4}( \(\d+\))?$/i and $et->GetGroup($_,1)=~/^(ExifIFD|GPS|InteropIFD)$/} keys %{$$et{VALUE}}}" "D:\Photos"
```

(exiftool names a tag it does not know `Exif_0xbeef`, `GPS_0x0050`: its number; in a `.bat` file
write `%%` for `%`.) Tested, typed at the `cmd` prompt, on a file with an unknown tag in each of
the EXIF and GPS directories in `OLD_TIFFs\` (listed) and its copy 3.4.0-dev13 wrote (not listed).
A copy that lost the tag has no trace of it; mode 8 replaced the original, so only a backup tells.
**What to do:** for a listed backup in `OLD_TIFFs\`, keep it (Delete OLD_TIFFs keeps it since
3.4.0-dev14) or put it back over the copy by hand.

### IPTC written twice, a page position rounded, an ExifVersion added -- before 3.4.0-dev13

**What:** things a rewrite added or changed that the source did not have. None touches the
picture, and none lost data.
- **The IPTC written a second time.** A TIFF whose IPTC lives only in its Photoshop block (Sony's
  Edit / Exposure X exports; exiftool calls that IPTC `IPTC2`) came out with the same IPTC in a
  second block (the TIFF's own IPTC tag), and the Photoshop block's copy gained the two IPTC
  record versions (`EnvelopeRecordVersion`, `ApplicationRecordVersion`: the IIM's version, no
  data of the photo). Delete OLD_TIFFs kept the backup for ever, saying the copy was "edited
  after it was written?" -- it was not. Every version that rewrote such a file.
- **A page position rounded.** `XPosition` / `YPosition` (where a page sits on a page of paper,
  in inches) were rounded to whole pixels: 1.2345 in at 300 dpi became 1.2333. The 49 positions of
  the test files are all 0, which does not change. 3.4.0-dev2 to dev12 (development versions only;
  v3.3.0 kept the position).
- **An ExifVersion added.** Where a file's EXIF had no version (Photoshop CS6, Windows Photos,
  SilverFast r9), the copy says `0232`. Every version.
- **A GPS or Interoperability version tag added** (`GPSVersionID` 2.3.0.0, `InteropVersion` 0100)
  where the photo had that directory without one, and, in a TIFF with two pages, the second copy of
  the IPTC above on page 2. Every version before 3.4.0-dev19. Delete OLD_TIFFs keeps the backup of a
  copy that gained such a version tag.

Not changed in 3.4.0-dev13: a big-endian SilverFast scan whose IPTC ImageMagick cannot carry
gains `ApplicationRecordVersion` (exiftool writes it back even when the same command deletes
it); Delete OLD_TIFFs does not count it (since 3.4.0-dev7).
**Which files:** in `cmd`, the files with the IPTC twice:

```
exiftool -r -ext tif -ext tiff -if "defined $IFD0:IPTC-NAA and defined $IPTC2:EnvelopeRecordVersion and $HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev([1-9]|1[0-2]) )/" -p "$Directory/$FileName" "D:\Photos"
```

and the files with a page position that is not 0 (a candidate: compare it with its original):

```
exiftool -r -ext tif -ext tiff -m -if "($XPosition or $YPosition) and $HistorySoftwareAgent =~ /tiff-workflow 3\.4\.0-dev([2-9]|1[0-2]) /" -p "$Directory/$FileName $XPosition $YPosition" "D:\Photos"
```

Tested on the copies v3.3.0 and 3.4.0-dev12 wrote of a Sony Edit export and of a file with its
IPTC only in the Photoshop block (listed by the first), and the copies 3.4.0-dev12 wrote of a file
with XPosition 1.2345 and of one with only an XPosition (listed by the second, as 1.233333349; `-m`
lists a file that has one of the two); not listed: their originals in `OLD_TIFFs\`, a SilverFast
scan whose IPTC is its own tag, the copies 3.4.0-dev13 wrote, and v3.3.0's copy of the position
file (1.2345, kept). An added ExifVersion cannot be
told from one the source had: `exiftool -ExifIFD:ExifVersion` on the copy and its original shows
it. Not found this way: the ZIP `copy-exif --compress-zip` wrote (no history).
**What to do:** nothing for the IPTC and the ExifVersion: the IPTC is the photo's own, twice, and
since 3.4.0-dev13 Delete OLD_TIFFs releases such a backup. For a position that mattered (a
document laid out on a page), put the original back from `OLD_TIFFs\` -- since 3.4.0-dev13
Delete OLD_TIFFs keeps such a pair, the rounded position being a difference.

### A floating-point TIFF was rewritten with its samples rounded -- before 3.4.0-dev12

**What:** a TIFF with 32- or 64-bit floating-point samples (SampleFormat 3: HDR merges,
scientific images) was rewritten by every mode of `compress`, and by
`copy-exif --compress-zip`, through ImageMagick, which carries a sample through a float of its
own: about 0.01% of float32 samples moved by one unit in the last place (a relative error of
1e-7), and EVERY float64 sample moved (up to 6e-8, float32's precision). The pixel gate decodes
both files the same way and called them identical, so modes 0, 8 and 9 replaced the original and
Delete OLD_TIFFs later deleted its backup as identical. The pictures look the same; the exact
values are not.
**Which files:** a float TIFF `compress` rewrote records it in its history (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$SampleFormat =~ /Float/ and $HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev([1-9]|1[01]) )/" -p "$Directory/$FileName" "D:\Photos"
```

The versions are every one before 3.4.0-dev12 (since then a float TIFF is never rewritten).
Tested on a float32 file dev11's
mode 9 rewrote (listed), its original in `OLD_TIFFs\`, a 16-bit file and a float file
`copy-exif` gave its EXIF in dev12 (not listed). Not found this way: the ZIP `copy-exif
--compress-zip` wrote of a float TIFF before 3.4.0-dev12 (it records no history); a float file
compressed as ZIP in a copy-exif session folder is one (`-if "$SampleFormat =~ /Float/ and
$Compression =~ /Deflate/"` lists every float ZIP, whoever wrote it).
**What to do:** where the exact values matter, put the original back from `OLD_TIFFs\` (modes 0
and 9, if the backup was not deleted) by hand: move `OLD_TIFFs\<name>` over the copy. Restore
OLD_TIFFs keeps such a pair (`FLOAT_SAMPLES`), as Delete OLD_TIFFs does. Or put it back from
another copy. Since 3.4.0-dev12
such a file is never rewritten: `SKIP (not rewritten - floating-point samples: ImageMagick would
round them)` in every mode, `OK+SKIP-ZIP` in copy-exif, and Delete OLD_TIFFs keeps a float pair
(`FLOAT_SAMPLES (the pixel compare cannot prove floating-point values: the backup is kept)`).

### `--generate-thumbnail` dropped a page that was not a thumbnail -- before 3.4.0-dev11

**What:** with `--generate-thumbnail`, `compress` rebuilds the file from page 0 and writes a new
256 px thumbnail as page 1. Every other page of the source was dropped when it was marked
REDUCEDIMAGE OR merely smaller than page 0 -- the rule that decides what Safe Mode lets through,
not what a thumbnail is. Dropped with `OK ... [thumb replaced]`, exit 0: a second photo or the
page of a document smaller than the first; a page marked REDUCEDIMAGE at any size, even larger
than page 0; a scanner's preview holding a tag of its own (SilverFast's film name, 35244, or an
ICC profile). In mode 8 the page existed nowhere any more. The same with
`--skip-compressed-with-thumb --generate-thumbnail` over a compressed file without a thumbnail.
The PowerShell edition had the same rule (assume it did).
**Which files:** every file `compress --generate-thumbnail` rewrote records ` + thumbnail page` in
its history entry (since v2.8.0) -- also the files whose dropped page WAS a thumbnail, and the
files that had only one page. Nothing in the file tells them apart: the new file holds page 0 and
a thumbnail of page 0, whatever the source held after it. To list the candidates (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$HistoryParameters =~ /\+ thumbnail page/ and $HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev([1-9]|10) )/" -p "$Directory/$FileName" "D:\Photos"
```

Only a source that had two pages or more matters: a scanner's TIFF (preview page, IR page), a
Capture One or camera TIFF with its own thumbnail (those were real thumbnails -- nothing lost), a
multi-page document.
**What to do:** modes 0 and 9 kept the source in `OLD_TIFFs\` -- it still has every page. Delete
OLD_TIFFs keeps such a backup since 3.4.0-dev11 when its second page was a photo (other pixels)
or a preview holding a tag of its own (`METADATA_MISMATCH (page 1 (a thumbnail page the copy
regenerated): tag 35244 lost)`, "keep the backup"); put it back with Restore OLD_TIFFs. Mode 8
replaced the file in place: the dropped page is only on another copy (a backup drive, the
scanner's own output folder). Since 3.4.0-dev11 a page that is not a thumbnail is never dropped:
`ERROR (--generate-thumbnail refused) | <name> | would drop page N (WxH[, mask][, tags ...]): not a
thumbnail`.

### `--recompress-zip` rewrote a damaged Deflate file as a valid one -- before 3.4.0-dev11

**What:** a Deflate (ZIP) TIFF with one damaged strip -- a bit flipped by a failing disk or a
copy, so the strip no longer matches its own checksum -- is read by ImageMagick (libtiff) without
an error: libtiff does not check the checksum and decodes wrong pixels in that strip. Since v3.2
`--recompress-zip` rewrites Capture One's ZIP files: such a file was written again from those
wrong pixels, as a VALID ZIP, every gate passed (they compare with what libtiff reads of the
source), OK, and the original -- damaged but still recognisable as damaged -- was replaced (mode
8) or moved to `OLD_TIFFs\` (modes 0/9), where Delete OLD_TIFFs found the pair identical and
deleted it. `--skip-compressed-with-thumb --generate-thumbnail` rewrote compressed files the same
way.
**Which files:** a rewritten file holds no trace of it: its strips are valid, the wrong pixels are
in it as data (a band of noise or a shifted stripe across the picture). The candidates are the
files `--recompress-zip` rewrote: `-if "$HistoryParameters =~ /recompressed/"` in the command of
the entry above, with the same version range. A damaged file that did not get smaller was kept as
it was, and remembered: `--recompress-zip` then skips it without reading it, also in a newer
version. To have every one read and reported once, delete `.tiff_workflow_no_gain.json` in your
user folder, or run once with the variable `TIFFWORKFLOW_NO_GAIN` set to a space.
**What to do:** look at a candidate only if the picture shows a band that is not in the photo;
the original is in `OLD_TIFFs\` (modes 0/9) unless Delete OLD_TIFFs ran, or on another copy.
Since 3.4.0-dev11 every strip of a Deflate source is checked before it is rewritten: `ERROR
(source damaged: <reason> - original untouched)`, exit 1, nothing written; Delete OLD_TIFFs and
Restore keep a pair whose backup is damaged (`BACKUP_DAMAGED (the backup is damaged: ... - both
kept)`). Still so in 3.4.0: a damaged Deflate strip on a LATER page of a TIFF whose first page is
uncompressed or LZW is not noticed, by `compress` or by `copy-exif --compress-zip`, and is written again as
a sound one. No such file is known.

### copy-exif replaced a file in `--output-dir` that appeared during the run, or that it could not read -- before 3.4.0-dev9

**What:** `copy-exif --output-dir` copies each session's TIFF into the output folder, writes the
camera EXIF into the copy and renames it onto its name. Two cases replaced a file that was not
the run's: (a) a photo another program -- or a second copy-exif run into the same
`--output-dir` -- saved under that name while the run worked (the run had looked once, when the
pair started); (b) a file already there that Windows refused to describe (access denied, a
network share that dropped for a moment): it was taken for "nothing there" and replaced
WITHOUT `--overwrite`. Both said OK, exit 0. With `--compress-zip` the same, through the ZIP.
**Which files:** the files replaced are gone; what is there is a correct copy of the run's own
TIFF with its EXIF, so nothing on disk tells which they were (copy-exif writes no history
entry). Case (b) needs a folder whose files you could not read at the time.
**What to do:** the session's TIFFs were never touched by `--output-dir`: if an output looks
wrong, run copy-exif on that session again. A file another program saved there is lost unless
that program or your backup drive still has it. Since 3.4.0-dev9 neither file is replaced: the
run says `ERROR (the destination appeared during the run - not replaced)` or `ERROR (the
destination cannot be read - nothing written)`.

### A file saved where a run was about to land was replaced -- before 3.4.0-dev8

**What:** `compress` looked at the destination of a file once, when it planned or started it,
and put the compressed file there minutes later with a rename that replaces. A photo another
program saved under that name in between -- or a second run writing into the same flat output
folder -- was replaced by the run's file, and the run said OK. Routes: mode 8 `--delete-source`
and mode 9 of a `.tiff` (the output is `<stem>.tif`), and modes 1-7 with `--staging-dir`.
**Which files:** the files saved in that window are gone; what is there is a correct compressed
copy of the run's own source, so nothing on disk tells which they were. The one case you can
check: two runs at the same time into ONE flat `--output-dir` from folders whose files have the
same names (two rolls a scanner numbered the same way) -- the output holds fewer files than the
two sources together.
**What to do:** for two runs into one flat output, run the second roll again on its own (its
sources were never touched; with the default `--duplicate-action Numbered` its files get `_v2` names). A file
another program saved during a run is lost unless that program or a backup still has it. Since
3.4.0-dev8 such a file is never replaced: the run says `ERROR (the destination appeared during
the run - not replaced)`. Not yet covered: the copy modes without `--staging-dir` (a later
round). `copy-exif`: the entry above (since 3.4.0-dev9).

### `tools/move_old_backups.py` deleted backups when `--dest` was the source -- before 3.4.0-dev7

**What:** `move_old_backups.py --go` copies each backup of `OLD_TIFFs\` or `OLD_PADDED\` to the
backup drive, reads the copy back, and deletes the backup. When `--dest` named the source tree
itself -- the same folder, a folder inside it, a junction or a `subst` letter pointing to it, a
share mapped onto the same disk -- the "copy already on the backup" WAS the backup: it compared
equal to itself, and the tool deleted it with `already on the backup (identical) -- source
removed` and exit 0. No copy of that uncompressed original was left anywhere.
**Which files:** the backups such a run deleted, with any version before 3.4.0-dev7. They are
gone, and nothing on disk tells which they were: the tool writes no history entry, and the
compressed copies in the photo folders look the same either way.
**What to do:** check your backup drive. If you ever ran the tool with a `--dest` that was, or
was inside, the folder you gave as `--source` (or a second name of that folder), look on the
backup drive for the `OLD_TIFFs\` / `OLD_PADDED\` folders of that tree: the backups missing there
and missing in the photo folders were deleted. Nothing brings them back; the compressed copy in
the photo's folder is still there (for one an older version wrote, the entries below say which
tags it may have lost). Since 3.4.0-dev7 the tool refuses such a `--dest` with exit 2 before
it touches anything, and compares the two files as files before every delete.

### The wizard's Delete OLD_TIFFs deleted backups whose copy had lost tags -- before 3.4.0-dev6

**What:** Delete OLD_TIFFs deletes a backup in `OLD_TIFFs\` once its copy in the parent folder
is verified. The check compared the pixels and only some metadata: whether page 0 had EXIF at
all, the ICC profile, the XMP and IPTC text. A copy that had lost what the entries below
describe -- a scanner's private tags, PrintIM, Rating, a preview page's tags, exact EXIF values,
`crs:HealVersion`, a camera's maker note -- passed, and its backup, the only full copy of those
tags, was deleted.
**Which files:** the backups Delete OLD_TIFFs deleted with a version before 3.4.0-dev6, next to a
copy listed by the entries below. They are gone; nothing on disk tells which they were.
**What to do:** nothing brings a deleted backup back (a backup drive or `tools/move_old_backups.py`'s
archive may still hold it). Since 3.4.0-dev6 Delete OLD_TIFFs compares every tag and keeps such a
backup, listed as `MISMATCH (METADATA_MISMATCH ...)` with "keep the backup": keep it.

### The wizard's padded conversion lost tags -- before 3.4.0-dev5

**What:** the wizard's "convert padded 16-bit files to 8-bit" (Diagnose, workflow 7, a Diagnose
preset) replaces the 16-bit original with an 8-bit ZIP and keeps the original in `OLD_PADDED\`.
Its metadata copy was one of its own (`-tagsfromfile ... -all:all`), and nothing compared the
tags afterwards. The 8-bit file lost what compress lost before 3.4.0-dev2 (the three entries
below): a scanner's private tags (SilverFast's 35243/35244, the film's name), PrintIM,
`MinSampleValue`/`MaxSampleValue`, the tags of a preview page; every Lightroom retouch area's
`crs:HealVersion`; exact EXIF values (`MaxApertureValue` 2.8284 became 2.8); and it gained
sRGB's `PrimaryChromaticities` and `WhitePoint` next to a ProPhoto or Adobe RGB profile.
**Which files:** the files a version before 3.4.0-dev5 converted (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$HistoryParameters =~ /16-bit padded/ and $HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev[1-4] )/" -p "$Directory/$FileName" "D:\Photos"
```

In PowerShell the same line with single quotes (in double quotes PowerShell empties `$History...`
and exiftool only says `files failed condition`):

```
exiftool -r -ext tif -ext tiff -if '$HistoryParameters =~ /16-bit padded/ and $HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev[1-4] )/' -p '$Directory/$FileName' "D:\Photos"
```

(tested on an 8-bit file 3.4.0-dev4 converted, listed, and on the same file converted by
3.4.0-dev5 and on one compress rewrote, not listed; `tests/test_audit_round39.py` runs it.)
Not listed: a file v2.0 to v2.6 converted (the conversion wrote no History entry before v2.7);
look for the `OLD_PADDED\` folders instead -- each holds the originals of the files next to it.
Listed although not affected: a file converted by 3.4.0-dev5 or later whose History also has an
entry of compress before 3.4.0-dev5 (the regular expressions are matched on all the entries
together); compare it with its original in `OLD_PADDED\`.
**What to do:** keep the original in `OLD_PADDED\` next to every file the command lists (do not
delete it): it is the only copy of those tags. To get a converted file with them, put the
original back in the file's place and run the conversion again with 3.4.0-dev5 or later: it
carries every tag, or refuses the file and leaves it as it is. Without a backup, nothing can
bring them back; the primaries can be taken out as in the last section.

### compress dropped a camera's maker notes -- 3.4.0-dev2 to 3.4.0-dev4

**What:** since 3.4.0-dev2 the metadata copy of `compress` (and of `copy-exif --compress-zip`)
leaves the page tags out of the exiftool command and appends them byte for byte afterwards. A
maker note that exiftool identifies by the camera's Make rather than by a header in the note
(Canon's; also some of Minolta, Kodak, Casio, Ricoh, Samsung, ...) is written only when the
file being written already says that Make: it did not yet, so exiftool left the whole maker
note out without a warning, and the comparator did not read maker notes. The run said OK. Most
scans and exports from Lightroom, Capture One or Photoshop have no maker note; a TIFF straight
from a camera or a converter that keeps it does.
**Which files:** the files compress 3.4.0-dev2 to dev4 rewrote that have a Make (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "$Make and $HistoryParameters =~ /compress_tiff_zip/ and $HistorySoftwareAgent =~ /tiff-workflow 3\.4\.0-dev[2-4] /" -p "$Directory/$FileName" "D:\Photos"
```

(in PowerShell with single quotes, as above; `tests/test_audit_round39.py` runs it.) Then
`exiftool -G1 -s -MakerNotes:all <file>` next to the same on its original says whether that one
lost it. `copy-exif --compress-zip` writes no History entry: its files are not listed.
**What to do:** with the original in `OLD_TIFFs\` (modes 0/9) or the original next to a ZIP/
copy: compress it again with 3.4.0-dev5 or later, or copy the maker note back
(`exiftool -tagsfromfile <original> -MakerNotes:all <file>`, after the Make is in the file).
Mode 8 and the in-place modes kept no original: the maker note is gone.

### A signed, 32-bit integer or 16-bit float TIFF rewritten in another sample format -- before 3.4.0-dev3

**What:** ImageMagick wrote a signed 8- or 16-bit integer TIFF (SampleFormat 2) as unsigned: the
same bits, read as other numbers (-1 became 65535, -32768 became 32768). It wrote a 32-bit
unsigned integer TIFF as 32-bit float, and a 16-bit float TIFF as 16-bit unsigned integers. The
rewrite gate compared class, samples, bits and alpha, not the format, and ImageMagick's own
`compare` said 0 for all but the float16 case, so the run said OK. Modes 0/9 archived the
original in `OLD_TIFFs\` (the float16 copy had other pixels); mode 8, the in-place modes 2/5
and `copy-exif --compress-zip` replaced it. A photo from a camera or a scanner is unsigned 8 or
16 bits and was never touched by this: only files made by scientific or HDR tools are.
**Which files:** the compressed file does not say which format it came from. Look for the
originals in `OLD_TIFFs\` instead (in `cmd`):

```
exiftool -r -ext tif -ext tiff -if "($SampleFormat || 0) =~ /Signed/ or ($BitsPerSample =~ /^32/ and ($SampleFormat || 0) !~ /Float/) or ($BitsPerSample =~ /^16/ and ($SampleFormat || 0) =~ /Float/)" -p "$Directory/$FileName" "D:\Photos"
```

(tested on int8, int16, uint32, float16, float32 and uint16 TIFFs: it lists the first four.
`($SampleFormat || 0)` is needed: a file without the tag fails the whole condition otherwise.)
Each one it lists inside `OLD_TIFFs\` has a compressed copy of the same name next to the folder
that holds other values. A file mode 8, 2/5 or copy-exif replaced has no original left to find:
only you know whether that source was signed.
**What to do:** keep every original the command lists (do not delete that backup) and delete the
compressed copy next to it, or run this version on the original: it leaves it as it is. A signed file
is `ERROR (sample layout changed ...)` since 3.4.0-dev3, a 32-bit integer one `SKIP (not rewritten -
page 0 has 32 bits per sample ...)` since 3.4.0-dev21 and a 16-bit float one `SKIP (not rewritten -
floating-point samples ...)` since 3.4.0-dev12. Without a backup, a signed file
written as unsigned still holds the same bits: a program that can set SampleFormat back to 2
reads the old values again; the float16 and uint32 cases cannot be put back that way.

### Tags of a page lost: a scanner's private tags, PrintIM, Rating, a preview page's own tags -- before 3.4.0-dev2

**What:** ImageMagick drops every tag it does not know, and the copy after it put back only what
exiftool knows. Lost, for example: SilverFast's 35243/35244 (the film's name), PrintIM, the
`Rating` tag of the TIFF itself, `PageName`, `Min/MaxSampleValue`, Windows Photos' padding, and
the tags of a preview or IR page (its `Software`). A scanner's Model padded with spaces lost the
spaces. In mode 8 the original was replaced without them; in modes 0/9 the original is in
`OLD_TIFFs\`.
**Which files:** TIFFs `compress` rewrote with a version before 3.4.0-dev2 (the command above).
There is no way to tell from the compressed file which tag it had.
**What to do:** if the original is still in `OLD_TIFFs\`, keep it (do not delete that backup):
it is the only copy of those tags. Without a backup, nothing can bring them back.

### XMP structure fields and rounded EXIF values -- before 3.4.0-dev2

**What:** the copy rewrote the XMP that ImageMagick had carried intact: every Lightroom retouch
area lost its `crs:HealVersion`. It also copied the EXIF through the printed value:
`MaxApertureValue` 2.8284 (f/1.4 x 2) became 2.8, `FocalLength` 6.62 became 6.6, an aperture's
last digits changed, and a numbered value exiftool does not know was dropped. (This entry is about
`compress`. `copy-exif` rounded until 3.4.1: the first entry of this list.)
**Which files:** the same command as above.
**What to do:** as above: the original in `OLD_TIFFs\` holds the exact values; keep it. Without a
backup, nothing can bring them back.

### sRGB primaries, white point and ColorSpace "Uncalibrated" in a file with another profile -- before 3.4.0-dev2

**What:** ImageMagick's TIFF writer adds sRGB's `PrimaryChromaticities` and `WhitePoint` to every
RGB page, and exiftool added `ExifIFD:ColorSpace` = 65535 (Uncalibrated) and
`ComponentsConfiguration`. In a ProPhoto or Adobe RGB master they say "sRGB" next to the real
profile; a program that reads them instead of the profile shows other colours.
**Which files:** (in `cmd`)

```
exiftool -r -ext tif -ext tiff -if "$HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev1 )/ and $IFD0:PrimaryChromaticities and $ICC_Profile:ProfileDescription !~ /sRGB/i" -p "$Directory/$FileName" "D:\Photos"
```

(tested on files 3.4.0-dev1 rewrote: it lists an Adobe RGB scan and an Epson-profile scan, not a
file with an sRGB profile, and none of the same files rewritten by 3.4.0-dev2.)
**What to do:** when the original is still in `OLD_TIFFs\`, look first whether IT has these tags
(`exiftool -a -G1 -PrimaryChromaticities -WhitePoint -ColorSpace "OLD_TIFFs\photo.tif"`); if it
does not, take them out of the compressed file. `-P` keeps the file's date (jxl-photo's sync
compares it); the pixels do not change:

```
exiftool -overwrite_original -P -IFD0:PrimaryChromaticities= -IFD0:WhitePoint= -IFD1:PrimaryChromaticities= -IFD1:WhitePoint= "D:\Photos\photo.tif"
exiftool -overwrite_original -P -if "$ExifIFD:ColorSpace# == 65535" -ExifIFD:ColorSpace= "D:\Photos\photo.tif"
```

(tested on an Adobe RGB scan rewritten by 3.4.0-dev1: the tags are gone, the pixels identical.)
