# Known issues by version

The bugs that changed **files the toolkit wrote**, not the ones that only stopped a run, refused
a file or printed something wrong. For each one: which versions wrote such files, how to tell,
and what to do. Everything else that was fixed is in [bugs_fixed.md](bugs_fixed.md).

None of these changed a pixel. They are tags and metadata that a compressed file lost or gained
next to its original.

## Find the files a version wrote

Every TIFF `compress` rewrites records the version that rewrote it in its XMP history
(`xmpMM:History`, the *SoftwareAgent* field: `tiff-workflow 3.3.0 (https://...)`), since v2.8.0
(the wizard's padded conversion since v2.7). To list the files a range of versions rewrote, with
[ExifTool](https://exiftool.org/) (in `cmd`, from any folder):

```
exiftool -r -ext tif -ext tiff -if "$HistorySoftwareAgent =~ /tiff-workflow ([0-2]\.|3\.[0-3]\.|3\.4\.0-dev1 )/" -p "$Directory/$FileName" "D:\Photos"
```

The part between the slashes is a regular expression on the version: `([0-2]\.|3\.[0-3]\.|3\.4\.0-dev1 )`
is every version before 3.4.0-dev2. The originals in `OLD_TIFFs\` carry no entry of the toolkit
and are not listed.

Not found this way: a file rewritten before v2.8.0, and the ZIP that `copy-exif --compress-zip`
writes (it adds no history entry).

## The list, newest first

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
last digits changed, and a numbered value exiftool does not know was dropped.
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
