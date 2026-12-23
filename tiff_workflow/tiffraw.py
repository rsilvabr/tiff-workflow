"""tiffraw -- a TIFF reader of the standard library only: the directories and the bytes of
their tags, the Deflate check of every strip, the samples of a 16-bit page (is it 8-bit data
stretched to 16?, audit round 55b), and one way to ADD tags to a TIFF this run wrote (audit
round 36). And the EXIF block of a TIFF, a JPEG or a RAF, tag by tag (exif_directories, round 63).

Why it exists: the gates of the backends used to judge a rewritten TIFF through the same
tools that wrote it. ImageMagick and exiftool both drop what they do not know (a scanner's
private tags: SilverFast's 35244, the film's name, was lost in mode 8 with an OK), and a
damaged Deflate strip that still inflates passed `magick <file> null:` (8 of 24 in the
audit). This module reads the file itself: it is the independent witness the comparator
(common.tiff_metadata_diff) and the copy proof (check_deflate) rest on.

It reads the main chain of IFDs, one per page, and never follows the EXIF/GPS/Interop
pointers -- only exif_directories does, page 0's. Only subifd_tags looks inside SubIFDs (tag 330), and only to say which tags they
have (audit round 62: exiftool reads a SubIFD's EXIF as page 0's). Anything it does not
understand raises TiffRawError -- a caller that authorises replacing or deleting a file
treats that as a failure (fail CLOSED).

tifffile reads the same files in the tests (tests/test_tiffraw.py); it is never imported
here: the backends run on the standard library, Python 3.9.
"""

import io
import operator
import os
import struct
import sys
import zlib
from array import array
from itertools import islice, zip_longest
from typing import NamedTuple, Optional

#: Values larger than this are not loaded: the tag keeps its offset and size.
MAX_LOADED_VALUE = 64 * 1024 * 1024
#: The values of all the tags of one file together may have the bytes of the file and this much more (some
#: writers let two tags share one value): 600 entries that point at the same 60 MB made 36 GB (audit round 63).
SHARED_VALUES = 64 * 1024 * 1024
#: More pages than this in one chain is not a photo: refused.
MAX_PAGES = 65535

#: Bytes per element of each TIFF field type (TIFF 6.0 + BigTIFF).
TYPE_SIZES = {1: 1, 2: 1, 3: 2, 4: 4, 5: 8, 6: 1, 7: 1, 8: 2, 9: 4, 10: 8, 11: 4, 12: 8,
              13: 4, 16: 8, 17: 8, 18: 8}
#: The unit that is byte-swapped inside one element: a RATIONAL is two 4-byte numbers.
_SWAP_UNIT = {1: 1, 2: 1, 3: 2, 4: 4, 5: 4, 6: 1, 7: 1, 8: 2, 9: 4, 10: 4, 11: 4, 12: 8,
              13: 4, 16: 8, 17: 8, 18: 8}
#: Types that hold numbers read as such by the comparator (int or float).
_STRUCT_CODES = {1: "B", 3: "H", 4: "I", 6: "b", 8: "h", 9: "i", 11: "f", 12: "d",
                 13: "I", 16: "Q", 17: "q", 18: "Q"}
#: Tags whose value is an offset into the file (or a sub-IFD): their bytes mean nothing
#: in another file, and appending one would point at nothing. Never appended. The second
#: line (review of audit round 36): offsets that are typed LONG, so the type-13 refusal does
#: not see them -- GlobalParametersIFD, the old-JPEG table offsets, KodakIFD, LeafSubIFD.
POINTER_TAGS = frozenset({273, 279, 288, 289, 324, 325, 330, 513, 514, 34665, 34853, 40965,
                          400, 519, 520, 521, 33424, 34954})

COMPRESSION_DEFLATE = (8, 32946)


class TiffRawError(Exception):
    """The file is not a TIFF this module can vouch for (or the write was refused)."""


class TiffDamaged(TiffRawError):
    """check_deflate read the structure and a strip or tile of it does not give back its bytes:
    it lies outside the file, is cut short, does not inflate (a bad Adler-32 included), has no
    end, or inflates to another size than its page says. The FILE is damaged (audit round 45,
    D-3) -- unlike the plain TiffRawError of a structure this module does not parse or of a
    file it cannot open, which says nothing about the file. A rewrite refuses a damaged source;
    zip_integrity treats both as a failure of its OUTPUT, as before."""


class Tag(NamedTuple):
    type: int
    count: int  # type: ignore[assignment]  # a field named like tuple.count
    value: Optional[bytes]  # the bytes as stored (the file's byte order); None when too big
    offset: int             # where the value starts in the file (inline: inside the entry)
    size: int               # count * the type's size


class Page(NamedTuple):
    offset: int             # where the IFD starts
    pointer_at: int         # where the offset that points at this IFD is stored
    tags: dict              # {code: Tag}
    next_offset: int        # the IFD's next pointer (0 at the end of the chain)


class Structure(NamedTuple):
    byteorder: str          # "<" (II) or ">" (MM)
    bigtiff: bool
    pages: list             # [Page] in chain order
    file_size: int


class DeflateCheck(NamedTuple):
    verified: list          # indexes of the pages whose every strip/tile inflated exactly
    other: list             # [(page index, compression code)] of the pages not checked


class _Budget:
    """How many bytes of values may still be loaded from one file (SHARED_VALUES)."""

    def __init__(self, file_size):
        self.left = file_size + SHARED_VALUES

    def take(self, size):
        self.left -= size
        if self.left < 0:
            raise TiffRawError("its tags hold more bytes than the file has")


def _read_at(f, offset, size, file_size):
    if offset < 0 or size < 0 or offset + size > file_size:
        raise TiffRawError(f"a value at {offset} (+{size}) lies outside the file ({file_size} bytes)")
    f.seek(offset)
    data = f.read(size)
    if len(data) != size:
        raise TiffRawError(f"short read at {offset}")
    return data


def read_structure(path):
    """The main chain of IFDs of a TIFF (classic or BigTIFF): Structure(byteorder, bigtiff,
    pages, file_size). Raises TiffRawError on anything it does not understand: a bad header,
    an IFD or a value outside the file, a loop in the chain, more than MAX_PAGES pages."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            head = _read_at(f, 0, 8, file_size) if file_size >= 8 else b""
            if len(head) < 8 or head[:2] not in (b"II", b"MM"):
                raise TiffRawError("not a TIFF (no II/MM header)")
            bo = "<" if head[:2] == b"II" else ">"
            magic = struct.unpack(bo + "H", head[2:4])[0]
            if magic == 42:
                bigtiff = False
                first = struct.unpack(bo + "I", head[4:8])[0]
                pointer_at = 4
            elif magic == 43:
                bigtiff = True
                more = _read_at(f, 8, 8, file_size)
                if struct.unpack(bo + "H", head[4:6])[0] != 8:
                    raise TiffRawError("BigTIFF with an offset size other than 8")
                first = struct.unpack(bo + "Q", more)[0]
                pointer_at = 8
            else:
                raise TiffRawError(f"not a TIFF (magic {magic})")
            pages = []
            seen = set()
            budget = _Budget(file_size)
            offset = first
            while offset:
                if offset in seen:
                    raise TiffRawError(f"the IFD chain loops (IFD at {offset} again)")
                if len(pages) >= MAX_PAGES:
                    raise TiffRawError(f"more than {MAX_PAGES} pages")
                seen.add(offset)
                page = _read_ifd(f, bo, bigtiff, offset, pointer_at, file_size, budget)
                pages.append(page)
                pointer_at = page.offset + (8 + 20 * len(page.tags) if bigtiff
                                            else 2 + 12 * len(page.tags))
                offset = page.next_offset
            if not pages:
                raise TiffRawError("no IFD")
            return Structure(bo, bigtiff, pages, file_size)
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


def _read_ifd(f, bo, bigtiff, offset, pointer_at, file_size, budget):
    if bigtiff:
        n = struct.unpack(bo + "Q", _read_at(f, offset, 8, file_size))[0]
        entry_size, head_size, ptr_size = 20, 8, 8
    else:
        n = struct.unpack(bo + "H", _read_at(f, offset, 2, file_size))[0]
        entry_size, head_size, ptr_size = 12, 2, 4
    if n == 0 or n > 4096:
        raise TiffRawError(f"an IFD at {offset} with {n} entries")
    raw = _read_at(f, offset + head_size, n * entry_size + ptr_size, file_size)
    tags = {}
    for i in range(n):
        e = raw[i * entry_size:(i + 1) * entry_size]
        if bigtiff:
            code, typ, count = struct.unpack(bo + "HHQ", e[:12])
            field = e[12:20]
            inline_max = 8
        else:
            code, typ, count = struct.unpack(bo + "HHI", e[:8])
            field = e[8:12]
            inline_max = 4
        if typ not in TYPE_SIZES:
            raise TiffRawError(f"tag {code} of the IFD at {offset} has an unknown type {typ}")
        size = count * TYPE_SIZES[typ]
        entry_at = offset + head_size + i * entry_size
        if size <= inline_max:
            value = field[:size]
            at = entry_at + (12 if bigtiff else 8)
        else:
            at = struct.unpack(bo + ("Q" if bigtiff else "I"), field)[0]
            if at + size > file_size:
                raise TiffRawError(f"tag {code} points outside the file")
            if size <= MAX_LOADED_VALUE:
                budget.take(size)
                value = _read_at(f, at, size, file_size)
            else:
                value = None
        if code in tags:
            raise TiffRawError(f"tag {code} twice in the IFD at {offset}")
        tags[code] = Tag(typ, count, value, at, size)
    nxt = struct.unpack(bo + ("Q" if bigtiff else "I"), raw[n * entry_size:])[0]
    if nxt and nxt + head_size > file_size:
        raise TiffRawError(f"the IFD at {offset} points at an IFD outside the file")
    return Page(offset, pointer_at, tags, nxt)


#: How many values of a tag page_numbers keeps: what it is asked for has one value, or one per
#: sample, and libtiff reads no page whose samples have different depths. A damaged file can claim
#: 65,535 values on each of 65,535 pages of a megabyte (audit round 55's checker: over 100 GB).
_VALUES_KEPT = 16


def page_numbers(path, codes, last=None):
    """[{code: [its values as numbers, the first _VALUES_KEPT]}] of every page of the main chain
    (`last`: up to that page number, the rest of the chain unread), for the tags `codes`
    ALONE (audit round 55). read_structure vouches for a whole file and refuses one for any tag it
    does not understand (a type of Exif 3, a private tag given twice, a value outside the file);
    ImageMagick reads such files, so a question about what it does with one is asked here: nothing
    else in a page is judged, and the rules are libtiff's: the first of two tags with one code
    counts, a file that ends inside an IFD's next pointer ends the chain AFTER that page, and a
    chain that loops or points at something that is no IFD ends before it.

    [] for a file that is no TIFF (a JPEG named .tif: ImageMagick goes by the content).
    TiffRawError when the file cannot be read, its first page cannot, one of `codes` cannot, or
    the chain has more than MAX_PAGES pages: ImageMagick would read on."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            return [{code: _entry_numbers(f, bo, big, code, *entry, file_size)
                     for code, entry in entries.items()}
                    for bo, big, entries in _page_entries(f, file_size, codes, last)]
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


def page_tags(path, codes):
    """[{code: (type, the number of values)}] of every page of the main chain, for the tags `codes` that
    are there, by the rules of page_numbers; no value is read (audit round 60: a TransferFunction of
    196,608 values, which page_numbers refuses to read). TiffRawError as page_numbers."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            return [{code: entry[:2] for code, entry in entries.items()}
                    for _bo, _big, entries in _page_entries(f, f.tell(), codes)]
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


#: More SubIFD offsets in one tag 330, or more IFDs in all the SubIFD chains of one page, than
#: this is not a photo: subifd_tags refuses it (a damaged count could claim billions).
MAX_SUBIFDS = 4096
#: The types a SubIFD offset is written with: LONG, IFD, and in BigTIFF LONG8, IFD8.
_SUBIFD_TYPES = (4, 13, 16, 18)


class SubIfdError(TiffRawError):
    """subifd_tags could not read a SubIFD of page `page` (its list or one of its IFDs)."""

    def __init__(self, page, why):
        super().__init__(f"page {page}: a SubIFD cannot be read ({why})")
        self.page = page


def subifd_tags(path, codes):
    """[set(...)] per page of the main chain (the pages page_tags reads): the codes of `codes` that the
    page's SubIFDs hold, and 330 when a SubIFD holds a 330 of its own (audit round 62: exiftool reads the
    EXIF, GPS and Interoperability directories of a SubIFD as page 0's, and writes into them). Every
    offset of a page's tag 330 is read -- not page_numbers' first 16 -- and the chain each one starts,
    with a loop guard, by the rules of page_tags (the first of two tags with one code counts); no value
    is read. An empty set for a page without SubIFDs.
    SubIfdError (a TiffRawError with the page) when a SubIFD cannot be read: its list (an unknown type,
    more than MAX_SUBIFDS offsets, values outside the file) or one of its IFDs; TiffRawError as
    page_tags for the main chain."""
    want = set(codes) | {330}
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            found = []
            for n, (bo, big, entries) in enumerate(list(_page_entries(f, file_size, want))):
                found.append(_subifd_codes(f, bo, big, entries.get(330), file_size, want, n))
            return found
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


def _subifd_codes(f, bo, big, entry, file_size, want, page):
    """The codes of `want` the SubIFDs of one page hold, from its tag-330 entry (or None)."""
    if entry is None:
        return set()
    typ, count, field = entry
    if typ not in _SUBIFD_TYPES or count > MAX_SUBIFDS:
        raise SubIfdError(page, f"tag 330 of type {typ} with {count} values")
    try:
        offsets = _entry_numbers(f, bo, big, 330, typ, count, field, file_size, keep=count)
        held: set = set()
        seen: set = set()
        for offset in offsets:
            if not offset:
                raise TiffRawError("a SubIFD offset of 0")
            while offset and offset not in seen:        # a chain that comes back ends there
                if len(seen) >= MAX_SUBIFDS:
                    raise TiffRawError(f"more than {MAX_SUBIFDS} SubIFDs")
                seen.add(offset)
                raw, offset, _size = _raw_entries(f, bo, big, offset, file_size, want)
                held.update(e[0] for e in raw)
    except SubIfdError:
        raise
    except (TiffRawError, struct.error) as e:
        raise SubIfdError(page, str(e)) from e
    return held


def _page_entries(f, file_size, codes, last=None):
    """(byte order, BigTIFF?, {code: (type, count, value field)}) of each page of the main chain, by
    the rules of page_numbers; none for a file that is no TIFF."""
    f.seek(0)
    head = f.read(16)
    bo = {b"II": "<", b"MM": ">"}.get(head[:2])
    magic = struct.unpack(bo + "H", head[2:4])[0] if bo and len(head) >= 8 else 0
    if magic not in (42, 43) or (magic == 43 and len(head) < 16):
        return
    big = magic == 43
    offset = struct.unpack(bo + ("Q" if big else "I"), head[8:16] if big else head[4:8])[0]
    seen: set = set()
    room = file_size            # two directories never share their bytes in a file a program wrote
    while (offset or not seen) and offset not in seen:
        if last is not None and len(seen) > last:
            break
        if len(seen) >= MAX_PAGES:
            raise TiffRawError(f"more than {MAX_PAGES} pages")
        try:
            raw, following, size = _raw_entries(f, bo, big, offset, file_size, codes)
        except TiffRawError:
            if seen:
                break
            raise
        room -= size
        if room < 0:
            raise TiffRawError("its directories share their bytes")
        seen.add(offset)
        offset = following
        entries: dict = {}
        for code, typ, count, field in raw:
            entries.setdefault(code, (typ, count, field))
        yield bo, big, entries


def _raw_entries(f, bo, big, offset, file_size, codes):
    """([(code, type, count, value field)] of the entries with one of `codes`, the next IFD's
    offset, the bytes of the entries) of the IFD at `offset`. The offset is 0, the end of the chain, where the file ends
    before its last byte: libtiff reads such a page, and so does ImageMagick (audit round 55's
    checker: the page was left out without a word)."""
    n = struct.unpack(bo + ("Q" if big else "H"), _read_at(f, offset, 8 if big else 2, file_size))[0]
    if n == 0 or n > 4096:
        raise TiffRawError(f"an IFD at {offset} with {n} entries")
    size, head, ptr = (20, 8, 8) if big else (12, 2, 4)
    raw = _read_at(f, offset + head, n * size, file_size)
    entries = [e for e in struct.iter_unpack(bo + ("HHQ8s" if big else "HHI4s"), raw)
               if e[0] in codes]
    at = offset + head + n * size
    if at + ptr > file_size:
        return entries, 0, len(raw)
    following = struct.unpack(bo + ("Q" if big else "I"), _read_at(f, at, ptr, file_size))[0]
    return entries, following, len(raw)


def _entry_numbers(f, bo, big, code, typ, count, field, file_size, keep=_VALUES_KEPT):
    """The first `keep` numbers of one entry, [] for one without values (an empty
    ExtraSamples: libtiff reads it as not there); TiffRawError when they cannot be read, or when
    the values it does not keep lie outside the file."""
    if count == 0:
        return []
    if typ not in _STRUCT_CODES or count > 65535:
        raise TiffRawError(f"tag {code} cannot be read (type {typ}, {count} values)")
    size = count * TYPE_SIZES[typ]
    kept = min(count, keep)
    if size > len(field):
        at = struct.unpack(bo + ("Q" if big else "I"), field)[0]
        if at + size > file_size:
            raise TiffRawError(f"tag {code} points outside the file")
        field = _read_at(f, at, kept * TYPE_SIZES[typ], file_size)
    return list(struct.unpack(bo + _STRUCT_CODES[typ] * kept, field[:kept * TYPE_SIZES[typ]]))


#: The directories of an EXIF block, by the names exiftool gives them, and the tags that point at
#: them (exif_directories). Interoperability hangs below the EXIF directory; one below page 0 is read too.
EXIF_POINTERS = {34665: "ExifIFD", 34853: "GPS", 40965: "InteropIFD"}
#: So many bytes between the segments of a JPEG are passed over; after more it is none.
_MAX_STRAY = 65536
#: The two of them an EXIF is whole without: one that is not where its pointer says is named (ExifDirectories.lost)
#: and the rest is read; a real JPEG has its Interoperability directory outside the block.
_SIDE_DIRECTORIES = {"GPS": 34853, "InteropIFD": 40965}
#: Page tags of a TIFF whose values exif_directories does not load: whole blocks of other metadata,
#: judged by others (XMP, IPTC, Photoshop, ICC profile, Photoshop's layers).
_NOT_EXIF_VALUES = frozenset({700, 33723, 34377, 34675, 37724})
#: More EXIF data than this in one JPEG is refused (an APP1 has 64 KB; exiftool joins several).
_MAX_EXIF_BLOCK = 64 * 1024 * 1024


class ExifEntry(NamedTuple):
    type: int
    count: int  # type: ignore[assignment]
    value: Optional[bytes]  # the bytes as stored (the block's byte order); None: not read, `why` says
    why: str = ""           # "" , "not loaded", or what is wrong with the entry


class ExifDirectories(NamedTuple):
    byteorder: str          # "<" or ">"
    entries: dict           # {(directory, code): ExifEntry}, the first of two with one code
    twice: frozenset        # the keys given twice with different contents
    lost: tuple = ()        # what is there and was not read, in words: a GPS directory outside the block, ...
    first: bytes = b""      # a JPEG with a second EXIF block that differs: the bytes of the first, the one read


#: No EXIF at all: a JPEG without an EXIF segment.
NO_EXIF = ExifDirectories("<", {}, frozenset())


def exif_directories(path):
    """The EXIF of a TIFF (page 0 and the EXIF, GPS and Interoperability directories it points at), of a
    JPEG, or of the JPEG inside a Fuji RAF, by the file's CONTENT, never by its name: ExifDirectories, whose
    keys are ("IFD0" | "ExifIFD" | "GPS" | "InteropIFD", tag code) and whose values are the stored bytes
    (audit round 63). What copy-exif decides with, and the witness of what exiftool then wrote: exiftool
    tidies what it reads. NO_EXIF for a JPEG that has none; IFD1 and SubIFDs are not read (page 1 of a
    TIFF is another picture, the JPEG's IFD1 its thumbnail).

    An ENTRY that cannot be read (a type nobody knows, a value outside the block) is kept with value None
    and `why`: exiftool skips such a tag and reads the rest. TiffRawError for a file that is neither, that
    cannot be opened, that is cut inside its EXIF or before one was seen, or whose page or EXIF directory lies
    outside it or loops: "cannot be read" is never "there is none". A whole EXIF with rubbish around it is
    read: stray bytes between two segments, a cut after it, an equal or an empty second EXIF block. What is
    left unread beside it is named in `lost`: a second block that differs, a GPS or Interoperability directory
    that is not where its pointer says (audit round 63, the check of its first half)."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            size = f.tell()
            f.seek(0)
            head = f.read(16)
            if head[:4] in (b"II*\0", b"MM\0*", b"II+\0", b"MM\0+"):
                return _exif_block(f, size)
            block, second = _jpeg_exif(f, *_jpeg_place(f, size))
        if block is None:
            return NO_EXIF
        with io.BytesIO(block) as f:
            found = _exif_block(f, len(block))
        if second:
            found = found._replace(lost=(*found.lost, "a second EXIF block that differs"), first=block)
        return found
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


def _jpeg_exif(f, start, end):
    """(the bytes of the EXIF block of the JPEG at `start`, from its II/MM on, or None without one; whether
    another block that differs follows)."""
    if _read_at(f, start, 2, end) != b"\xff\xd8":
        raise TiffRawError("no JPEG and no TIFF")
    blocks: list = []
    full = False                    # the last EXIF segment had the most a segment holds: it may go on
    try:
        for code, at, n in _jpeg_segments(f, start + 2, end):
            if code != 0xE1 or n < 6 or _read_at(f, at, 5, end) != b"Exif\0":
                continue
            data = _read_at(f, at + 6, n - 6, end)
            if full and data[:4] not in (b"II*\0", b"MM\0*"):
                blocks[-1] += data                  # exiftool's EXIF of more than one segment
                if len(blocks[-1]) > _MAX_EXIF_BLOCK:
                    raise TiffRawError("an EXIF block of more than 64 MB")
            elif not blocks or not blocks[0].strip(b"\0"):
                blocks[:1] = [bytearray(data)]
            elif data.strip(b"\0"):
                blocks.append(bytearray(data))
            full = n >= 65531
    except TiffRawError:
        if full or not blocks:      # cut inside the EXIF, or nobody can say whether there was one
            raise
    if not blocks:
        return None, False
    return bytes(blocks[0]), any(b != blocks[0] for b in blocks[1:])


def jpeg_exif_block(path):
    """The bytes of the EXIF block of a JPEG or of the JPEG inside a Fuji RAF, the one exif_directories reads, or b"".
    TiffRawError as there."""
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            return _jpeg_exif(f, *_jpeg_place(f, f.tell()))[0] or b""
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e


def _jpeg_segments(f, at, end):
    """(marker code, where its data starts, how many bytes) of each segment of a JPEG up to its picture. Bytes
    between two segments that belong to none are passed over, as exiftool does. TiffRawError where the file ends
    before the picture, or inside a segment."""
    stray = 0
    while True:
        marker = _read_at(f, at, 2, end)
        while marker[0] != 0xFF or marker[1] in (0, 0xFF):      # stray bytes, or fill bytes
            stray += 1
            if stray > _MAX_STRAY:
                raise TiffRawError(f"a JPEG marker is missing at {at}")
            at += 1
            marker = _read_at(f, at, 2, end)
        at += 2
        code = marker[1]
        if code in (0xDA, 0xD9):                # the picture starts, or the file ends
            return
        if code == 0x01 or 0xD0 <= code <= 0xD8:
            continue
        n = struct.unpack(">H", _read_at(f, at, 2, end))[0]
        if n < 2 or at + n > end:
            raise TiffRawError("the JPEG is cut inside a segment")
        yield code, at + 2, n - 2
        at += n


def _exif_block(f, size):
    """exif_directories of an open TIFF or EXIF block of `size` bytes."""
    head = _read_at(f, 0, 8, size)
    bo = {b"II": "<", b"MM": ">"}.get(head[:2])
    magic = struct.unpack(bo + "H", head[2:4])[0] if bo else 0
    if magic not in (42, 43):
        raise TiffRawError("the EXIF block has no II/MM header")
    big = magic == 43
    first = struct.unpack(bo + ("Q" if big else "I"),
                          _read_at(f, 8, 8, size) if big else head[4:8])[0]
    entries: dict = {}
    twice = set()
    seen = set()
    lost = []
    budget = _Budget(size)
    todo = [("IFD0", first)]
    while todo:
        name, offset = todo.pop(0)
        try:
            if not offset or offset in seen:
                raise TiffRawError(f"the {name} directory is not where it should be")
            found = _exif_entries(f, bo, big, offset, size, name, budget)
        except TiffRawError as e:
            if name not in _SIDE_DIRECTORIES:
                raise
            pointer = _SIDE_DIRECTORIES[name]
            key = next(k for k in (("ExifIFD", pointer), ("IFD0", pointer)) if k in entries)
            entries[key] = entries[key]._replace(value=None, why=str(e))
            lost.append(f"its {name} directory ({e})")
            continue
        seen.add(offset)
        for code, entry in found:
            key = (name, code)
            if key in entries:
                if entries[key] != entry:
                    twice.add(key)
                continue
            entries[key] = entry
            target = EXIF_POINTERS.get(code)
            if target is None or name in ("GPS", "InteropIFD"):
                continue
            if any(t == target for t, _ in todo) or any(k[0] == target for k in entries):
                raise TiffRawError(f"two {target} directories")
            if entry.value is None or entry.type not in _SUBIFD_TYPES or entry.count != 1:
                raise TiffRawError(f"the pointer to the {target} directory cannot be read")
            todo.append((target, struct.unpack(bo + _STRUCT_CODES[entry.type], entry.value)[0]))
    return ExifDirectories(bo, entries, frozenset(twice), tuple(lost))


def _exif_entries(f, bo, big, offset, size, name, budget):
    """[(code, ExifEntry)] of the directory at `offset`, in its order. An empty directory is one: cameras
    write a GPS directory without entries."""
    n = struct.unpack(bo + ("Q" if big else "H"), _read_at(f, offset, 8 if big else 2, size))[0]
    if n > 4096:
        raise TiffRawError(f"the {name} directory has {n} entries")
    one, head = (20, 8) if big else (12, 2)
    out = []
    for code, typ, count, field in struct.iter_unpack(
            bo + ("HHQ8s" if big else "HHI4s"), _read_at(f, offset + head, n * one, size)):
        # 129 is Exif 3's UTF-8 text: bytes
        unit = 1 if typ == 129 else TYPE_SIZES.get(typ)
        value, why = None, ""
        at = struct.unpack(bo + ("Q" if big else "I"), field)[0]
        if unit is None:
            why = f"an unknown type {typ}"
        elif count * unit > len(field) and at + count * unit > size:
            why = "its value lies outside the file"
        elif (name == "IFD0" and code in _NOT_EXIF_VALUES) or count * unit > MAX_LOADED_VALUE:
            why = "not loaded"
        elif count * unit <= len(field):
            value = field[:count * unit]
        else:
            budget.take(count * unit)
            value = _read_at(f, at, count * unit, size)
        out.append((code, ExifEntry(typ, count, value, why)))
    return out


def jpeg_blocks(path):
    """What else than EXIF a JPEG, or the JPEG inside a Fuji RAF, holds before its picture: (has it XMP, the bytes of
    its Photoshop block -- where a JPEG keeps its IPTC --, those of its colour profile; b"" for none). TiffRawError as
    exif_directories; a file cut after them is read as far as it goes."""
    xmp = False
    photoshop = b""
    parts = {}
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            start, end = _jpeg_place(f, f.tell())
            if _read_at(f, start, 2, end) != b"\xff\xd8":
                raise TiffRawError("no JPEG and no TIFF")
            try:
                for code, at, n in _jpeg_segments(f, start + 2, end):
                    if code not in (0xE1, 0xE2, 0xED):
                        continue
                    data = _read_at(f, at, n, end)
                    if code == 0xE1 and data.startswith((b"http://ns.adobe.com/xap/1.0/\0",
                                                         b"http://ns.adobe.com/xmp/extension/\0")):
                        xmp = True
                    elif code == 0xE2 and data.startswith(b"ICC_PROFILE\0") and n > 14:
                        parts.setdefault(data[12], data[14:])
                    elif code == 0xED and data.startswith(b"Photoshop 3.0\0"):     # not Adobe_CM, which stands there too
                        photoshop += data[14:]
            except TiffRawError:
                pass
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    return xmp, photoshop, b"".join(parts[k] for k in sorted(parts))


def _jpeg_place(f, size):
    """(start, end) of the JPEG in the open file: the whole of it, or the one inside a Fuji RAF."""
    f.seek(0)
    if f.read(16) != b"FUJIFILMCCD-RAW ":
        return 0, size
    start, length = struct.unpack(">II", _read_at(f, 84, 8, size))
    if not start or start + length > size:
        raise TiffRawError("the JPEG inside the RAF lies outside the file")
    return start, start + length


# --- One file against another, as they are stored (audit round 63) ------------------------------------------

#: The positions a rewrite moves, and the tag with the sizes of what lies there.
PICTURE_TAGS = ((273, 279), (324, 325), (513, 514))
#: Tags that point at something this module does not follow: SubIFDs, and what old JPEG compression, Kodak and Leaf
#: keep outside the directory. (A tag of type IFD that is none of EXIF_POINTERS is one too.)
UNFOLLOWED_TAGS = frozenset({330, 400, 519, 520, 521, 33424, 34954})


def unfollowed(structure):
    """[(page, code)] of the tags of a file that point at something nothing here compares."""
    return [(i, code) for i, page in enumerate(structure.pages) for code, tag in sorted(page.tags.items())
            if code in UNFOLLOWED_TAGS or (tag.type in (13, 18) and code not in EXIF_POINTERS)]


def stored_picture(page, byteorder):
    """[(offset, size)] of the strips, the tiles and the embedded JPEG of a page, in their order. TiffRawError
    where one of the two lists is missing or shorter than the other."""
    out = []
    for at, size in PICTURE_TAGS:
        offsets, sizes = _ints(page, at, byteorder), _ints(page, size, byteorder)
        if offsets is None and sizes is None:
            continue
        if offsets is None or sizes is None or len(offsets) != len(sizes):
            raise TiffRawError(f"the lists {at} and {size} of a page do not fit each other")
        out += zip(offsets, sizes)
    return out


def same_stored(a, b, pairs, chunk=1 << 20):
    """Whether the file `a` holds at each (offset, size) of a pair the bytes the file `b` holds at the other one:
    `pairs` is [((offset, size), (offset, size))]. Read block by block, so a value of any size is compared.
    TiffRawError where one lies outside its file or cannot be read."""
    try:
        with open(a, "rb") as fa, open(b, "rb") as fb:
            for (at, size), (to, other) in pairs:
                if size != other:
                    return False
                fa.seek(at)
                fb.seek(to)
                left = size
                while left:
                    x, y = fa.read(min(left, chunk)), fb.read(min(left, chunk))
                    if not x or len(x) != len(y):
                        raise TiffRawError("a strip or a value lies outside the file")
                    if x != y:
                        return False
                    left -= len(x)
    except OSError as e:
        raise TiffRawError(f"cannot read: {e}") from e
    return True


def _swapped(data, typ):
    unit = _SWAP_UNIT[typ]
    if unit == 1:
        return data
    return b"".join(data[i:i + unit][::-1] for i in range(0, len(data), unit))


def canonical(tag, byteorder):
    """The bytes of a tag's value in little-endian order, element by element: a value of an
    MM file compares with the same value in an II file. TiffRawError when the value was too
    large to load."""
    if tag.value is None:
        raise TiffRawError(f"a value of {tag.size} bytes was not loaded")
    return tag.value if byteorder == "<" else _swapped(tag.value, tag.type)


def numbers(tag, byteorder):
    """The values of a numeric tag as Python numbers (a RATIONAL as a float); None for a
    type that is not a number (ASCII, UNDEFINED) or a value not loaded."""
    if tag.value is None:
        return None
    if tag.type in (5, 10):
        fmt = "I" if tag.type == 5 else "i"
        vals = struct.unpack(byteorder + fmt * (2 * tag.count), tag.value)
        out = []
        for i in range(0, len(vals), 2):
            num, den = vals[i], vals[i + 1]
            out.append(num / den if den else float("nan") if num else 0.0)
        return out
    code = _STRUCT_CODES.get(tag.type)
    if code is None:
        return None
    return list(struct.unpack(byteorder + code * tag.count, tag.value))


def iptc_datasets(data):
    """The IPTC-IIM datasets of a tag 33723 value as [(record, dataset, bytes)], in file
    order; the zero padding after the last one is ignored (writers pad the block to 4
    bytes). The block is a byte stream whatever type the tag declares. TiffRawError on a
    block that is not IIM."""
    out = []
    i = 0
    n = len(data)
    while i < n:
        if data[i] != 0x1C:
            if any(data[i:]):
                raise TiffRawError(f"IPTC block: byte {i} is not a dataset marker")
            break
        if i + 5 > n:
            raise TiffRawError("IPTC block cut inside a dataset header")
        rec, ds = data[i + 1], data[i + 2]
        length = struct.unpack(">H", data[i + 3:i + 5])[0]
        i += 5
        if length & 0x8000:
            k = length & 0x7FFF
            if k == 0 or k > 4 or i + k > n:
                raise TiffRawError("IPTC block: a bad extended length")
            length = int.from_bytes(data[i:i + k], "big")
            i += k
        if i + length > n:
            raise TiffRawError("IPTC block: a dataset runs past the end")
        out.append((rec, ds, bytes(data[i:i + length])))
        i += length
    return out


def photoshop_resources(data):
    """The image resources of a tag 34377 value (Photoshop's "8BIM" blocks) as [(id, bytes)],
    in file order: the signature, the resource id, a Pascal name padded to an even length, the
    data's length and the data, padded to an even length. Zero padding after the last one is
    ignored. TiffRawError on a block that is not that (audit round 47: the IPTC of a file that
    has it only there is resource 0x0404)."""
    out = []
    i = 0
    n = len(data)
    while i < n:
        if data[i:i + 4] not in (b"8BIM", b"MeSa", b"PHUT", b"AgHg", b"DCSR"):
            if any(data[i:]):
                raise TiffRawError(f"Photoshop block: byte {i} is not a resource signature")
            break
        if i + 7 > n:
            raise TiffRawError("Photoshop block cut inside a resource header")
        rid = struct.unpack(">H", data[i + 4:i + 6])[0]
        name_len = data[i + 6]
        i += 6 + ((name_len + 2) & ~1)
        if i + 4 > n:
            raise TiffRawError("Photoshop block cut inside a resource header")
        size = struct.unpack(">I", data[i:i + 4])[0]
        i += 4
        if i + size > n:
            raise TiffRawError("Photoshop block: a resource runs past the end")
        out.append((rid, bytes(data[i:i + size])))
        i += size + (size & 1)
    return out


def _ints(page, code, byteorder, default=None):
    t = page.tags.get(code)
    if t is None:
        return default
    vals = numbers(t, byteorder)
    if vals is None:
        raise TiffRawError(f"tag {code} is not a number")
    return [int(v) for v in vals]


def check_deflate(path, chunk=1 << 20):
    """Inflate every strip or tile of every page compressed with Deflate (8 or 32946): each
    stream must reach its end (zlib then checks its Adler-32) and give exactly the bytes
    the page's size says -- the last strip may hold its remaining rows or a whole strip.
    Nothing is kept in memory but one chunk. DeflateCheck(verified pages, other pages with
    their compression code). Raises TiffDamaged on the first strip that fails, and
    TiffRawError on a structure it does not read -- any tag that does not make sense (a
    malformed file never escapes as another exception) says nothing about the file."""
    try:
        return _check_deflate(path, chunk)
    except (ValueError, TypeError, IndexError, KeyError, ZeroDivisionError, OverflowError) as e:
        raise TiffRawError(f"malformed TIFF: {type(e).__name__}: {e}") from e


def _check_deflate(path, chunk):
    s = read_structure(path)
    bo = s.byteorder
    verified, other = [], []
    with open(path, "rb") as f:
        for idx, page in enumerate(s.pages):
            comp = (_ints(page, 259, bo, [1]) or [1])[0]
            if comp not in COMPRESSION_DEFLATE:
                other.append((idx, comp))
                continue
            for at, count, sizes in _chunks(page, bo, idx):
                if at + count > s.file_size:
                    raise TiffDamaged(f"page {idx}: a strip lies outside the file")
                got = _inflated_size(f, at, count, chunk, idx)
                if got not in sizes:
                    raise TiffDamaged(f"page {idx}: a strip inflated to {got} bytes, "
                                      f"expected {' or '.join(str(x) for x in sorted(sizes))}")
            verified.append(idx)
    return DeflateCheck(verified, other)


def _chunks(page, bo, idx):
    """[(offset, byte count, {acceptable inflated sizes})] of a page's strips or tiles."""
    width = _ints(page, 256, bo)
    height = _ints(page, 257, bo)
    if not width or not height:
        raise TiffRawError(f"page {idx} has no size")
    w, h = width[0], height[0]
    spp = (_ints(page, 277, bo, [1]) or [1])[0]
    bits = _ints(page, 258, bo, [1]) or [1]
    if len(bits) == 1 and spp > 1:
        bits = bits * spp
    if len(bits) != spp:
        raise TiffRawError(f"page {idx}: {len(bits)} BitsPerSample values for {spp} samples")
    planar = (_ints(page, 284, bo, [1]) or [1])[0]
    shared = _shared_colours(page, bo, spp, planar)
    if w <= 0 or h <= 0:
        raise TiffRawError(f"page {idx} is {w}x{h}")
    if 322 in page.tags:
        tile_w = _ints(page, 322, bo)
        tile_h = _ints(page, 323, bo)
        if not tile_w or not tile_h or tile_w[0] <= 0 or tile_h[0] <= 0:
            raise TiffRawError(f"page {idx}: TileWidth/TileLength missing or not positive")
        tw_, tl = tile_w[0], tile_h[0]
        offsets = _ints(page, 324, bo)
        counts = _ints(page, 325, bo)
        if offsets is None or counts is None:
            raise TiffRawError(f"page {idx}: no tiles")
        across = -(-w // tw_)
        down = -(-h // tl)
        planes = spp if planar == 2 else 1
        if len(offsets) != across * down * planes or len(counts) != len(offsets):
            raise TiffRawError(f"page {idx}: {len(offsets)} tiles for {across}x{down}x{planes}")
        out = []
        for i, (o, c) in enumerate(zip(offsets, counts)):
            plane_bits = bits[i // (across * down)] if planar == 2 else sum(bits)
            out.append((o, c, {-(-tw_ * plane_bits // 8) * tl}
                        | {_shared_size(tw_, tl, hv, bits[0]) for hv in shared}))
        return out
    rps = (_ints(page, 278, bo, [h]) or [h])[0]
    rps = min(max(rps, 1), h)
    offsets = _ints(page, 273, bo)
    counts = _ints(page, 279, bo)
    if offsets is None or counts is None or len(offsets) != len(counts):
        raise TiffRawError(f"page {idx}: no strips")
    per_plane = -(-h // rps)
    planes = spp if planar == 2 else 1
    if len(offsets) != per_plane * planes:
        raise TiffRawError(f"page {idx}: {len(offsets)} strips for {per_plane}x{planes}")
    out = []
    for i, (o, c) in enumerate(zip(offsets, counts)):
        plane_bits = bits[i // per_plane] if planar == 2 else sum(bits)
        row = -(-w * plane_bits // 8)
        strip = i % per_plane
        rows = min(rps, h - strip * rps)
        out.append((o, c, {row * rows, row * rps}
                    | {_shared_size(w, n, hv, bits[0]) for hv in shared for n in (rows, rps)}))
    return out


def _shared_colours(page, bo, spp, planar):
    """[(across, down)]: how many pixels of a YCbCr page can share one pair of colour samples (tag 530). A page
    that does not say means 2 x 2 to libtiff and 1 x 1 to some writers: a strip may have either size. [] for
    any other page (audit round 63: a sound 4:2:0 preview in Deflate was called damaged)."""
    if (_ints(page, 262, bo, [0]) or [0])[0] != 6 or spp != 3 or planar != 1:
        return []
    across, down = ((_ints(page, 530, bo, [2, 2]) or [2, 2]) + [1])[:2]
    return [(across, down)] if across in (1, 2, 4) and down in (1, 2, 4) else []


def _shared_size(width, rows, hv, bits):
    """The bytes of `rows` rows of such a page: blocks of across x down brightness samples and one Cb and Cr."""
    across, down = hv
    return -(-(-(-width // across) * (across * down + 2) * bits) // 8) * -(-rows // down)


def _inflated_size(f, at, count, chunk, idx):
    return sum(len(data) for data in _inflated(f, at, count, chunk, idx))


def _inflated(f, at, count, chunk, idx):
    """The bytes one Deflate strip gives, at most `chunk` at a time. TiffDamaged, at the block where
    it shows, when it is cut short, does not inflate or has no end."""
    d = zlib.decompressobj()
    left = count
    try:
        while left > 0 and not d.eof:
            f.seek(at + count - left)
            data = f.read(min(chunk, left))
            if not data:
                raise TiffDamaged(f"page {idx}: a strip is cut short")
            left -= len(data)
            while data and not d.eof:
                out = d.decompress(data, chunk)
                data = d.unconsumed_tail
                yield out
        while not d.eof:
            out = d.decompress(d.unconsumed_tail, chunk)
            if not out:
                break
            yield out
        if not d.eof:
            yield d.flush()
    except zlib.error as e:
        raise TiffDamaged(f"page {idx}: a strip does not inflate ({e})") from e
    if not d.eof:
        raise TiffDamaged(f"page {idx}: a strip's Deflate stream has no end")


# --- LZW and PackBits (audit round 59) -------------------------------------------------------------
#
# A strip or tile can hold more rows than its page says inside its compression. A reader that goes by
# the header -- libtiff, so ImageMagick -- decodes what the page says and stops there, and a copy it
# writes holds that part alone (round 58's m1). These read such a strip to its end, as libtiff would
# without a limit. Pure Python: LZW goes at a few MiB of stored bytes a second (round 59's report), so
# page_fits decodes only where it is asked to.

COMPRESSION_LZW, COMPRESSION_PACKBITS = 5, 32773
#: How the samples of a page are stored, by Compression, for what this module decodes.
_CODECS = {1: "none", 8: "deflate", 32946: "deflate", COMPRESSION_LZW: "lzw",
           COMPRESSION_PACKBITS: "packbits"}
_CODEC_NAMES = {"deflate": "Deflate", "lzw": "LZW", "packbits": "PackBits"}
#: The codes of one LZW table after its first (a byte): (bits, how many). libtiff widens the code one
#: entry before the table needs it (TIFF 6.0's "early change"). Its table (CSIZE) has 5,119 places, not
#: 4,096: past the 4,096th entry libtiff 4.7 reads on, codes of 12 bits making entries no code can name,
#: and refuses a code once all 5,119 are made (the second fix pass of round 59: rows past the 4,096th
#: entry were not seen). The last run here is one code more than a table takes.
_LZW_RUNS = ((9, 253), (10, 512), (11, 1024), (12, 2048), (12, 1025))
_LZW_ENTRIES = 5119 - 258
_LZW_CLEAR, _LZW_END = 256, 257
#: Codes of w bits start at the same place in a byte every PERIOD codes.
_LZW_PERIOD = {9: 8, 10: 4, 11: 8, 12: 2}
_LZW_LENGTHS = [1] * 256 + [0, 0]
_LZW_ROOTS = [bytes((i,)) for i in range(256)] + [b"", b""]
_PLUS_ONE = (1).__add__
_LITTLE_HOST = sys.byteorder == "little"
_lzw_lanes: dict = {}


def _extends_as_it_goes():
    """True where list.extend appends each value before it takes the next (CPython does): an LZW table
    is built so, each entry from one made before it -- several times faster than a loop. Asked once."""
    table = [1]
    try:
        table.extend(map(table.__getitem__, range(3)))
    except IndexError:
        return False
    return table == [1, 1, 1, 1]


_EXTENDS_AS_IT_GOES = _extends_as_it_goes()


def _grow(table, values):
    """table.extend(values), where `values` reads entries this same call makes."""
    if _EXTENDS_AS_IT_GOES:
        table.extend(values)
    else:
        append = table.append
        for value in values:
            append(value)


def _lzw_unpack(buf, at, w, n):
    """The `n` codes of `w` bits from bit `at` of `buf` (most significant bit first), as big-endian
    16-bit numbers. The codes that start at the same place in a byte are cut out together, from the
    bytes they span, in the lanes of one long integer: no Python step per code."""
    start, end = at >> 3, (at + n * w + 7) >> 3
    chunk = buf[start:end]
    shift = at & 7
    if shift:
        size = len(chunk)
        chunk = ((int.from_bytes(chunk, "big") << shift) & ((1 << size * 8) - 1)).to_bytes(size, "big")
    chunk += b"\0\0\0"
    period = _LZW_PERIOD[w]
    group = period * w // 8
    out = bytearray(2 * n)
    for k in range(min(period, n)):
        b, s = k * w >> 3, k * w & 7
        count = (n - k + period - 1) // period
        lanes = bytearray(4 * count)
        lanes[1::4] = chunk[b::group][:count]
        lanes[2::4] = chunk[b + 1::group][:count]
        if s + w > 16:
            lanes[3::4] = chunk[b + 2::group][:count]
        mask = _lzw_lanes.get((count, w))
        if mask is None:
            if len(_lzw_lanes) > 256:
                _lzw_lanes.clear()
            mask = _lzw_lanes[count, w] = int.from_bytes(((1 << w) - 1).to_bytes(4, "big") * count, "big")
        x = ((int.from_bytes(lanes, "big") >> (24 - w - s)) & mask).to_bytes(4 * count, "big")
        out[2 * k::2 * period] = x[2::4]
        out[2 * k + 1::2 * period] = x[3::4]
    return out


def _even_find(data, pattern):
    """The first even index of `pattern` in `data` (a code of two bytes), or -1."""
    i = data.find(pattern)
    while i > 0 and i & 1:
        i = data.find(pattern, i + 1)
    return i


class _LzwCodes:
    """The codes of one LZW strip, `n` of `w` bits at a time, from the chunks of its bytes."""

    def __init__(self, chunks, idx):
        self.chunks, self.idx = iter(chunks), idx
        self.buf, self.at, self.ended = b"", 0, False
        self.start = self.w = 0
        self.fill(2)
        if len(self.buf) >= 2 and self.buf[0] == 0 and self.buf[1] & 1:
            # libtiff's LZW of before 1991 (bits the other way round): not read here
            raise TiffRawError(f"page {idx}: a strip of the old-style LZW")

    def fill(self, need):
        while need > len(self.buf) and not self.ended:
            more = next(self.chunks, b"")
            if not more:
                self.ended = True
                break
            skip = self.at >> 3
            self.buf = self.buf[skip:] + more
            self.at -= skip * 8
            need -= skip

    def take(self, w, n):
        """([up to `n` codes: fewer where the strip ends], the index of the first Clear or End among them,
        or -1). The next take starts after them, or after a code given back()."""
        self.fill((self.at + n * w + 7) >> 3)
        n = min(n, (len(self.buf) * 8 - self.at) // w)
        if n <= 0:
            return [], -1
        out = _lzw_unpack(self.buf, self.at, w, n)
        self.start, self.w = self.at, w
        self.at += n * w
        found = [i for i in (_even_find(out, b"\x01\x00"), _even_find(out, b"\x01\x01")) if i >= 0]
        codes = array("H")
        codes.frombytes(out)
        if _LITTLE_HOST:
            codes.byteswap()
        return codes.tolist(), min(found) // 2 if found else -1

    def back(self, i):
        """The next take starts after the code `i` of the last one."""
        self.at = self.start + (i + 1) * self.w


def _lzw_steps(chunks, idx):
    """An LZW strip as libtiff's decoder reads it: (first, prevs, codes) for each run of codes. A new
    table starts with `first` (prevs and codes None); then its entry 258 + k is made of the entry of
    prevs[k] and the first byte of codes[k]'s. Ends at the End code, or where the bytes end, which
    libtiff takes for one. TiffDamaged where libtiff stops reading: a strip that does not start with a
    Clear, a table that starts with no byte, a table past libtiff's 5,119 places (its codes before
    that point come first), and, for the callers, a code not in the table yet (_lzw_valid)."""
    codes = _LzwCodes(chunks, idx)
    cleared = False
    while True:
        got, _special = codes.take(9, 1)
        if not got or got[0] == _LZW_END:
            return
        prev = got[0]
        if prev == _LZW_CLEAR:
            cleared = True
            continue
        if not cleared:
            raise TiffDamaged(f"page {idx}: an LZW strip that does not start with a Clear")
        if prev > 255:
            raise TiffDamaged(f"page {idx}: an LZW table starts with the code {prev}")
        yield prev, None, None
        made = 0
        for w, n in _LZW_RUNS:
            body, special = codes.take(w, n)
            got_all = len(body)
            code = None
            if special >= 0:
                code = body[special]
                codes.back(special)
                del body[special:]
            full = made + len(body) > _LZW_ENTRIES
            if full:
                del body[_LZW_ENTRIES - made:]
            if body:
                made += len(body)
                prevs = [prev]
                prevs += body
                prev = prevs.pop()
                yield None, prevs, body
            if full:
                raise TiffDamaged(f"page {idx}: an LZW table has more than 5,119 entries")
            if code == _LZW_END or (code is None and got_all < n):
                return
            if code == _LZW_CLEAR:
                break


def _lzw_valid(start, codes):
    """How many of `codes` the table takes, from a table of `start` entries: code k first makes entry
    start + k, and may be that one at most."""
    for k, code in enumerate(codes):
        if code > start + k:
            return k
    return len(codes)


def _lzw_length(chunks, idx):
    """(the bytes an LZW strip decodes to, "" or why it stops short), counted without building them: the
    length of each entry of the table is the length of the one it is made from, and one. As libtiff, it
    decodes up to a code it cannot read (audit round 59's fix pass: VueScan wrote one past the rows of
    a strip, and libtiff, which decodes only the rows its page says, never reaches it): what came
    before it is the strip's."""
    total, lengths, last, made = 0, None, 0, 0

    def segment():
        # the codes but the last are each an entry's length less one; the last one's own
        return sum(lengths, -256) - made + lengths[last] if lengths is not None else 0
    try:
        for first, prevs, codes in _lzw_steps(chunks, idx):
            if first is not None:
                total += segment()
                lengths, last, made = _LZW_LENGTHS[:], first, 0
                continue
            start = len(lengths)
            try:
                # a code not in the table yet shows as an IndexError: the entry made from it is read
                # before it exists (each code may be at most the entry its own step makes)
                _grow(lengths, map(_PLUS_ONE, map(lengths.__getitem__, prevs)))
                if codes[-1] >= len(lengths):
                    raise IndexError
            except IndexError:
                del lengths[start:]
                good = _lzw_valid(start, codes)
                _grow(lengths, map(_PLUS_ONE, map(lengths.__getitem__, prevs[:good])))
                if good:
                    last, made = codes[good - 1], made + good
                return total + segment(), f"page {idx}: an LZW code that is not in its table yet"
            last, made = codes[-1], made + len(codes)
    except TiffDamaged as e:
        return total + segment(), str(e)
    return total + segment(), ""


def _lzw_bytes(chunks, idx):
    """The bytes of an LZW strip, a run of codes at a time, up to a code libtiff cannot read: then
    TiffDamaged, after the bytes that came before it."""
    table = firsts = []
    for first, prevs, codes in _lzw_steps(chunks, idx):
        if first is not None:
            table, firsts = _LZW_ROOTS[:], _LZW_ROOTS[:]
            yield table[first]
            continue
        start, bad = len(firsts), False
        try:
            # the first byte of an entry is the first byte of the one it is made from; a code may be
            # the entry made at its own step, and its first byte is then known before the entry
            _grow(firsts, map(firsts.__getitem__, prevs))
            if codes[-1] >= len(firsts):
                raise IndexError
        except IndexError:                  # a code not in the table yet: the codes before it
            del firsts[start:]
            good = _lzw_valid(start, codes)
            prevs, codes, bad = prevs[:good], codes[:good], True
            _grow(firsts, map(firsts.__getitem__, prevs))
        _grow(table, map(operator.add, map(table.__getitem__, prevs), map(firsts.__getitem__, codes)))
        yield b"".join(map(table.__getitem__, codes))
        if bad:
            raise TiffDamaged(f"page {idx}: an LZW code that is not in its table yet")


def _packbits_runs(chunks):
    """(the runs of a PackBits strip: (byte string, times) each) per chunk of its bytes, as libtiff
    reads them: a literal of n + 1 bytes after n < 128, one byte 257 - n times after n > 128, nothing
    after 128. A run cut short by the end of the strip is left out, as libtiff leaves it."""
    rest = b""
    for data in chunks:
        data = rest + data
        runs, i, n = [], 0, len(data)
        while i < n:
            h = data[i]
            if h < 128:
                if i + h + 2 > n:
                    break
                runs.append((data[i + 1:i + h + 2], 1))
                i += h + 2
            elif h > 128:
                if i + 2 > n:
                    break
                runs.append((data[i + 1:i + 2], 257 - h))
                i += 2
            else:
                i += 1
        rest = data[i:]
        yield runs


def _packbits_length(chunks, _idx):
    """(the bytes a PackBits strip decodes to, ""): nothing stops it short (_packbits_runs)."""
    return sum(len(data) * times for runs in _packbits_runs(chunks) for data, times in runs), ""


def _packbits_bytes(chunks, _idx):
    for runs in _packbits_runs(chunks):
        yield b"".join(data * times for data, times in runs)


class _Turned:
    """A file read with the bits of each byte the other way round (FillOrder 2): libtiff turns them
    before it decodes a strip."""

    def __init__(self, f):
        self.f = f

    def seek(self, at):
        self.f.seek(at)

    def read(self, n):
        return self.f.read(n).translate(_TURNED_BITS)


#: Bytes read at a time for a strip that is only measured.
_MEASURE_BLOCK = 1 << 20


def _decoded_length(codec, f, at, count, idx, stop=None):
    """(the bytes the strip (or tile) at `at` decodes to, "" or why it stops short of its end: an LZW
    code libtiff cannot read, after the bytes before it). A Deflate strip that does not inflate whole
    raises TiffDamaged. `stop`: asked before each block of stored LZW or PackBits bytes, which Python
    decodes at a few MiB a second; True raises TiffStopped (audit round 60: Ctrl+C waited for a whole
    strip, 22 seconds of them)."""
    if codec == "deflate":
        return _inflated_size(f, at, count, _MEASURE_BLOCK, idx), ""
    raw = _stored(f, at, count, _MEASURE_BLOCK, idx)
    if stop is not None:
        raw = _until_stopped(raw, stop)
    return (_lzw_length if codec == "lzw" else _packbits_length)(raw, idx)


def _until_stopped(chunks, stop):
    """`chunks`, with `stop` asked before each one."""
    for data in chunks:
        if stop():
            raise TiffStopped("stopped")
        yield data


def _decoded(codec, f, at, count, chunk, idx):
    """The bytes of a strip (or tile), decoded, a part at a time."""
    if codec == "deflate":
        return _inflated(f, at, count, chunk, idx)
    raw = _stored(f, at, count, chunk, idx)
    if codec == "none":
        return raw
    return (_lzw_bytes if codec == "lzw" else _packbits_bytes)(raw, idx)


# --- the samples of 16-bit pages (audit round 55b) ----------------------------------------------

class PageSamples(NamedTuple):
    """What sample_scan says of one page. `verdict`:
    other      not 16-bit unsigned whole numbers (8-bit, 1-bit, signed, floating-point)
    real       proven: a sample no 8-bit value stretched to 16 bits gives
    padded     proven: every sample of every strip has two equal bytes (v * 257)
    lowzero    proven: the low byte of every sample is 0 (v * 256), and the page is not padded
    candidate  stored with the horizontal predictor, and no difference proves it real: it may be
               padded or real. Never take it for padded
    unread     stored in a way this module does not read; `why` names it
    unfit      what the page says of itself does not fit its samples (`why`): a reader that goes by
               it sees a part of them, so nobody's answer is worth anything, ImageMagick's neither.
               Also an 8-bit page, in a file with a 16-bit page (audit round 57)"""
    verdict: str
    width: int
    height: int
    why: str = ""


class TiffStopped(TiffRawError):
    """`stop` said so (Ctrl+C): no answer, and nothing about the file."""


class _Unfit(TiffRawError):
    """The header of a page does not fit its samples."""


#: The tags sample_scan reads: the size, the samples, how and where they are stored.
_SCAN_TAGS = frozenset({256, 257, 258, 259, 262, 266, 273, 277, 278, 279, 284, 317, 322, 323, 324,
                        325, 339, 530})
#: The bytes of samples tested at a time: one block is what a real photo costs.
_SCAN_BLOCK = 1 << 16
_FORMAT_WORDS = {2: " signed-integer", 3: " floating-point"}
#: The samples a colour takes, by PhotometricInterpretation; 1 for every other.
_COLOURS = {2: 3, 5: 4, 6: 3, 8: 3, 9: 3, 10: 3}


def sample_scan(path, stop=None):
    """[PageSamples] of every page of the main chain, [] for a file that is no TIFF: do its 16-bit
    samples hold 16 bits of data, or 8 stretched to 16? Every sample of a page counts, an alpha or
    infrared channel and the colour under alpha 0 included. Two bytes are compared per sample and
    nothing is decoded but Deflate, so the answer does not come from ImageMagick, which writes the
    conversion; and the page is left at the first block that proves it real, 64 KiB for a photo.

    Read here: strips, uncompressed or Deflate. The bytes of a sample are equal in either byte
    order and in either FillOrder; with the predictor the DIFFERENCES are stored, and a padded page
    can only hold 257 * k for k from -255 to 255 (_could_be_padded).

    Raises TiffDamaged when a strip it needs does not inflate, has another size than its page says
    (_PageReader.strips has what libtiff forgives), or when any strip or tile of a 16-bit page lies
    outside the file -- or of an 8-bit page, in a file with a 16-bit page: never a verdict. A page that was proven real before such a strip is real.
    TiffRawError as page_numbers does. Neither the memory nor the work follows what the file claims:
    a strip table is read only where it has as many entries as the page needs, streamed, and tables
    or strips that share their bytes, which could claim any size, are `unread`.

    `stop`: asked between two blocks; True raises TiffStopped (Ctrl+C in the wizard)."""
    pages = []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            room = _Room(file_size)
            eights = []
            for bo, big, entries in _page_entries(f, file_size, _SCAN_TAGS):
                page = _PageReader(f, bo, big, entries, file_size, len(pages), room, stop)
                page.going_on()
                try:
                    verdict, why = page.scan()
                except (TiffDamaged, TiffStopped):
                    raise
                except _Unfit as e:
                    verdict, why = "unfit", str(e)
                except TiffRawError as e:
                    verdict, why = "unread", str(e)
                if page.misfit or page.damage is not None:
                    eights.append((len(pages), page))
                pages.append(PageSamples(verdict, page.width, page.height, why))
            # an 8-bit page counts where the file has a 16-bit page, which the conversion rewrites
            # with it (audit round 57): of a file of 8 bits nothing is asked
            if any(p.verdict != "other" for p in pages):
                for i, page in eights:
                    if page.damage is not None:
                        raise page.damage
                    pages[i] = pages[i]._replace(verdict="unfit", why=page.misfit)
            return pages
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


def page_fits(path, pages=None, decode=True, stop=None):
    """[(page number, why)] of every page of the main chain whose header does not fit its samples, at
    any depth (audit round 58, round 57's m2): the check of sample_scan's `unfit`
    (_PageReader.prepare), asked by tw.written_wrong for every writer and for Delete OLD_TIFFs. A
    reader that goes by the header -- ImageMagick -- sees a part of the samples (one strip holds 64
    rows where the page says 32), and a copy it writes holds that part alone. `pages`: only these
    page numbers (None: every page). A page whose samples cannot be placed is not listed
    (_PageReader.fit): nothing is decided on it. [] for a file that is no TIFF. TiffRawError as
    page_numbers, when the file or its chain cannot be read.

    Read without decoding: the size of every uncompressed strip and tile, the number of strips and
    tiles, the channels and the depth. `decode` (audit round 59, round 58's m1): every strip and tile
    stored with Deflate, LZW or PackBits is decoded to its end, and one that holds more rows than its
    page says does not fit either. LZW costs: a few MiB of stored bytes a second, in Python, so the
    callers ask it where the original does not outlive the run (tw.written_wrong). An LZW strip is
    read up to a code nobody can read, as libtiff 4.7 reads it (past the 4,096th entry of a table with
    no Clear too, to its 5,119 places): past its rows such a code ends it, inside
    them the strip gives no answer. Not seen (hides(), zero_past()): rows past the picture's edge in the
    padding of a tile or in the last strip, up to a whole one (writers round both up and leave anything
    there, ImageMagick the rows of the tile before); an excess that is no whole number of rows or
    channels and is smaller than its strip, or than 4 KiB where the strip is smaller (hides():
    max(size, 4096)); fewer than 512 bytes; zeros; JPEG; the old-style
    LZW. `stop`: asked between two strips or tiles, and between two blocks of one that is decoded; True
    raises TiffStopped -- never "it fits" (audit round 60)."""
    found = []
    try:
        with open(path, "rb") as f:
            f.seek(0, os.SEEK_END)
            file_size = f.tell()
            room = _Room(file_size)
            last = None if pages is None else max(pages, default=-1)
            for i, (bo, big, entries) in enumerate(_page_entries(f, file_size, _SCAN_TAGS, last)):
                if pages is None or i in pages:
                    why = _PageReader(f, bo, big, entries, file_size, i, room, stop).fit(decode)
                    if why:
                        found.append((i, why))
            return found
    except OSError as e:
        raise TiffRawError(f"cannot read {path}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {path}: {e}") from e


class _Room:
    """The bytes the strips, and the tables, of all pages can have together: the file's. Pages that
    share them can claim any number (audit round 56: 3,000 pages that pointed at one table took 39
    seconds, 7,000 of them minutes)."""

    def __init__(self, file_size):
        self.strips = self.tables = file_size


class _PageReader:
    """One page for sample_scan."""
    damage: Optional[TiffDamaged]

    def __init__(self, f, bo, big, entries, file_size, idx, room, stop=None):
        self.f, self.bo, self.big, self.file_size, self.idx = f, bo, big, file_size, idx
        self.entries, self.room, self.stop = entries, room, stop
        self.width = self.height = 0
        self.misfit, self.damage = "", None     # of an 8-bit page: fit_eight()
        self.decoding = False                   # fit(): stored() decodes the strips

    def going_on(self):
        if self.stop is not None and self.stop():
            raise TiffStopped("stopped")

    def values(self, code, default, keep=65535):
        """The whole numbers of a tag, the first `keep`; [default] where it is not there or holds
        none."""
        entry = self.entries.get(code)
        if entry is None:
            return [default]
        self.take_table(min(entry[1], keep) * TYPE_SIZES.get(entry[0], 0))
        got = _entry_numbers(self.f, self.bo, self.big, code, *entry, self.file_size, keep=keep)
        if any(not isinstance(v, int) for v in got):
            raise TiffRawError(f"tag {code} is not a whole number")
        return got or [default]

    def one(self, code, default):
        return self.values(code, default, keep=1)[0]

    def take_table(self, size):
        """Count `size` bytes of values outside the directory; they are not read where the file
        cannot have them."""
        if size > (8 if self.big else 4):
            self.room.tables -= size
            if self.room.tables < 0:
                raise TiffRawError("tables that share their bytes")

    def table(self, code):
        """The numbers of a strip table, streamed: a file can claim as many as it has bytes."""
        typ, count, field = self.entries[code]
        size, kind = TYPE_SIZES.get(typ, 0), _STRUCT_CODES.get(typ)
        if count * size <= len(field):
            yield from struct.unpack(f"{self.bo}{count}{kind}", field[:count * size])
            return
        at = struct.unpack(self.bo + ("Q" if self.big else "I"), field)[0]
        if at + count * size > self.file_size:
            raise TiffDamaged(f"page {self.idx}: the table of its strips lies outside the file")
        for i in range(0, count, 8192):
            self.going_on()
            n = min(8192, count - i)
            yield from struct.unpack(f"{self.bo}{n}{kind}",
                                     _read_at(self.f, at + i * size, n * size, self.file_size))

    def prepare(self, bits, codecs=False):
        """"" when strips() can give the samples of this page of `bits` bits each, else the reason it
        cannot (the page is `unread`). Every strip is in the file then, and none is shared. Raises
        _Unfit, TiffDamaged. `bits` below 8, or no multiple of it, only for the fit check
        (page_fits): a row then has its bits rounded up to a byte, as libtiff counts it. `codecs`:
        LZW and PackBits strips are read too (compare_samples; audit round 59)."""
        self.bits, self.bytes = bits, bits // 8
        self.shared = True          # until every strip is counted: stored() reads nothing before
        self.samples, photometric = self.one(277, 1), self.one(262, 1)
        if self.width <= 0 or self.height <= 0 or self.samples <= 0:
            raise _Unfit(f"its size is {self.width}x{self.height} with {self.samples} samples")
        n_bits = self.entries[258][1] if 258 in self.entries else 1
        colours = _COLOURS.get(photometric, 1)
        said = "" if 277 in self.entries else " (it has no SamplesPerPixel)"
        depth = f"it says {self.samples} sample(s) per pixel{said}, and gives the depth of {n_bits}"
        if (n_bits != 1 and n_bits < self.samples) or self.samples < colours:
            raise _Unfit(depth if n_bits != 1 and n_bits < self.samples else
                         f"it says {self.samples} sample(s) per pixel{said}, and has the colour of {colours}")
        self.planar = self.one(284, 1) == 2 and self.samples > 1
        self.tiled = 322 in self.entries or 324 in self.entries
        compression, predictor = self.one(259, 1), self.one(317, 1)
        self.codec = _CODECS.get(compression)
        # libtiff reads the first SamplesPerPixel values of a longer BitsPerSample (audit round 59, round
        # 58's m2: RGB with 4 values was called unfit). Its strips must then hold that many samples, not
        # as many as it has values: measured where the bytes are -- an uncompressed strip's size here
        # (strips()), the others decoded (stored()). Not measured, it does not fit (as until 3.4.0-dev25)
        self.wide_row, self.wide_why, self.n_bits = 0, depth, n_bits
        if n_bits > self.samples:
            if not self.planar:
                self.wide_row = -(-self.width * bits * n_bits // 8)
            if (self.tiled or self.codec != "none") and not self.decoding:
                raise _Unfit(depth)
        self.deflate, planes = self.codec == "deflate", self.samples if self.planar else 1
        # libtiff (and tifffile) take no notice of a Predictor tag on an uncompressed page, nor on one
        # of PackBits
        self.predicted = self.codec in ("deflate", "lzw") and predictor == 2
        # libtiff's scanline: the bits of a row rounded up to a byte (the same as width * bytes *
        # samples at 8, 16, ... bits)
        self.row = -(-self.width * bits * (1 if self.planar else self.samples) // 8)
        if self.tiled:
            across, down = self.one(322, 0), self.one(323, 0)
            if across <= 0 or down <= 0:
                raise _Unfit(f"its tiles are {across}x{down}")
            self.per_strip = down
            self.per_plane = -(-self.width // across) * -(-self.height // down)
        else:
            rows = self.one(278, self.height)
            self.per_strip = min(rows, self.height) if rows > 0 else self.height
            self.per_plane = -(-self.height // self.per_strip)
        n = self.n = self.per_plane * planes
        self.tables = (324, 325) if self.tiled else (273, 279)
        # libtiff computes the size of the one strip of an uncompressed page
        no_sizes = self.tables[1] not in self.entries and n == 1 and compression == 1 and not self.tiled
        if self.tables[0] not in self.entries or (self.tables[1] not in self.entries and not no_sizes):
            return "no table of strips"
        self.sizes_given = not no_sizes
        more = 0
        for code in self.tables[:1 + self.sizes_given]:
            typ, count, _field = self.entries[code]
            if typ not in (3, 4, 13, 16, 18):
                raise TiffRawError(f"tag {code} cannot be read (type {typ})")
            if count < n:
                raise _Unfit(f"it has {count} {'tiles' if self.tiled else 'strips'} for {n}")
            more = max(more, count)
            self.take_table(count * TYPE_SIZES[typ])
        if more > n:
            self.extra_strips(more)
        self.forgiving = compression == 1 and not self.tiled
        stored = 0
        for _at, count, _size, _whole in self.strips():
            stored += count
        self.room.strips -= stored
        self.shared = self.room.strips < 0
        if self.tiled:
            return "tiles"
        if self.codec not in (("none", "deflate", "lzw", "packbits") if codecs else ("none", "deflate")):
            return f"compression {compression}"
        if self.codec != "none" and (self.one(266, 1) != 1 or (
                self.codec != "packbits" and predictor not in (1, 2))):
            return f"predictor {predictor}, FillOrder {self.one(266, 1)}"
        if photometric == 6 and self.values(530, 2) != [1, 1]:
            return "subsampled YCbCr"
        if self.shared:
            return "strips that share their bytes"
        if self.codec == "lzw":
            for at, count, _size, _whole in self.strips():
                head = _read_at(self.f, at, min(count, 2), self.file_size)
                if len(head) == 2 and head[0] == 0 and head[1] & 1:
                    return "the old-style LZW"
        return ""

    def extra_strips(self, count):
        """A table with more entries than the page has strips (or tiles): libtiff reads the first ones
        (audit round 59, round 58's m2). The others are nothing where they have no bytes or repeat a strip
        the page has; else they hold what no reader shows, and the page does not fit (_Unfit)."""
        if not self.sizes_given:
            return                  # an offset with no size: nothing
        offsets, sizes = self.tables

        def pairs():
            return zip(self.table(offsets), self.table(sizes))
        extra = {(at, size) for at, size in islice(pairs(), self.n, None) if size}
        for pair in islice(pairs(), self.n) if extra else ():
            extra.discard(pair)
            if not extra:
                break
        if extra:
            raise _Unfit(f"it has {count} {'tiles' if self.tiled else 'strips'} for {self.n}")

    def hides(self, more, size, rows, width):
        """Whether `more` bytes past the `size` bytes of a strip's (or tile's) `rows` rows of `width`
        pixels can be samples a reader that goes by the header does not see: exactly more rows, or more
        samples per pixel, or more than the rows themselves (and than a block of 4 KiB). Fewer than 512
        bytes are a rounding whatever they fit: in strips of a few bytes they fit something by chance."""
        row = -(-width * self.bits * (1 if self.planar else self.samples) // 8)
        channel = -(-width * self.bits // 8) * rows
        return more >= 512 and (more % row == 0 or more % channel == 0 or more >= max(size, 4096))

    def zero_past(self, f, at, count, size, codec="none"):
        """Whether the bytes of a strip (or tile) past its first `size` are all 0: a writer's padding,
        nothing lost when a reader leaves them (audit round 59, round 58's m2: strips padded to 4 KiB)."""
        if codec == "none":
            parts = _stored(f, at + size, count - size, _SCAN_BLOCK, self.idx)
        else:
            parts = _decoded(codec, f, at, count, _SCAN_BLOCK, self.idx)
        seen = 0
        try:
            for data in parts:
                self.going_on()
                start, seen = seen, seen + len(data)
                if codec != "none":
                    if seen <= size:
                        continue
                    data = data[max(0, size - start):]
                if data.count(0) != len(data):
                    return False
        except TiffDamaged:
            if codec == "none" or seen < size:
                raise                   # an LZW strip read up to a code libtiff cannot read: judged so far
        return True

    def strips(self, plane=None):
        """(where it starts, the bytes to read, the bytes of its rows, the bytes of a whole strip) of
        every strip (of one `plane`), checked: each lies in the file.

        The sizes of uncompressed strips, as libtiff takes them (audit round 56, m2): the one strip of
        a page has the size of its rows, whatever the table says, when that is 0, too small, missing or
        past the end of the file; and of a strip that is longer than its rows -- a writer that rounds
        it up -- only the rows are read. But where what is too much is exactly more rows, or more
        samples per pixel, or is more than the rows themselves (and than a block of 4 KiB), the page
        does not fit its samples (_Unfit, hides()) -- unless all of it is 0 (audit round 59: a writer's
        padding, zero_past()). Only the strips the page has: a longer table's others are extra_strips()'s."""
        offsets = self.table(self.tables[0])
        counts = self.table(self.tables[1]) if self.sizes_given else iter((0,))
        for i, (at, count) in enumerate(islice(zip(offsets, counts), self.n)):
            rows = min(self.per_strip, self.height - i % self.per_plane * self.per_strip)
            size, whole = self.row * rows, self.row * self.per_strip
            if self.forgiving:
                alone = self.per_plane == 1 and not self.planar and at >= 8
                if alone and (count < size or at + count > self.file_size):
                    count = size
                if count > size and at + count <= self.file_size:
                    if self.wide_row and count in (self.wide_row * rows, self.wide_row * self.per_strip):
                        raise _Unfit(self.wide_why)
                    if count != whole and self.hides(count - size, size, rows, self.width) and \
                            not self.zero_past(self.f, at, count, size):
                        raise _Unfit(f"a strip has {count} bytes, and its rows {size}")
                    count = size
            if at + count > self.file_size:
                raise TiffDamaged(f"page {self.idx}: a strip lies outside the file")
            if plane is None or i // self.per_plane == plane:
                yield at, count, size, whole

    def samples_of(self, at, count, size, whole):
        """The bytes of the samples of one strip, whole samples at a time, as the file stores them.
        The last strip of a page holds its `size` bytes, or a `whole` strip, whose other rows are
        no part of the picture. TiffDamaged where it holds anything else -- but an LZW or PackBits strip
        is read as libtiff reads it, its `size` bytes, and what it holds past them is judged as page_fits
        judges it (hides(), all 0): a writer's few bytes more are no samples (audit round 59: WinPhoto
        left 5 and 6 in two of 3,859 strips of a real scan)."""
        total, rest = 0, b""
        decoded, past = self.codec in ("lzw", "packbits"), True
        parts = _decoded(self.codec, self.f, at, count, _SCAN_BLOCK, self.idx)
        if decoded:
            parts = self._up_to_a_bad_code(parts, size)
        for data in parts:
            self.going_on()
            start, total = total, total + len(data)
            if total > whole and not decoded:
                raise TiffDamaged(f"page {self.idx}: a strip has more than its {whole} bytes")
            if total > size:
                extra = data[max(0, size - start):]
                past = past and extra.count(0) == len(extra)
                data = data[:max(0, size - start)]
                if not data:
                    continue
            data = rest + data if rest else data
            cut = len(data) % self.bytes
            rest = data[len(data) - cut:] if cut else b""
            yield data[:len(data) - cut] if cut else data
        if decoded and total > size:
            if total != whole and self.hides(total - size, size, size // self.row, self.width) and not past:
                raise TiffDamaged(f"page {self.idx}: a strip holds {total} bytes once decoded, and its "
                                  f"rows {size}")
        elif total not in (size, whole):
            raise TiffDamaged(f"page {self.idx}: a strip has {total} bytes, expected {size}")

    @staticmethod
    def _up_to_a_bad_code(parts, size):
        """The parts of an LZW strip up to a code libtiff cannot read, when that code comes after the
        strip's `size` bytes: libtiff decodes those and stops, and never meets it (audit round 59's fix
        pass: VueScan's pattern). Inside the rows it is damage."""
        total = 0
        try:
            for data in parts:
                total += len(data)
                yield data
        except TiffDamaged:
            if total < size:
                raise

    def scan(self):
        """(verdict, why) of the page, as PageSamples has them."""
        self.width, self.height = self.one(256, 0), self.one(257, 0)
        bits, formats = set(self.values(258, 1)), set(self.values(339, 1))
        if 16 not in bits or 1 not in formats:
            if bits == {8} and formats == {1}:
                self.fit_eight()
            return "other", f"{max(bits)}-bit" + (
                _FORMAT_WORDS.get(max(formats), " undefined-format") if 1 not in formats else "")
        if len(bits) > 1 or len(formats) > 1:
            return "unread", "samples of several depths or formats"
        why = self.prepare(16)
        if why:
            return "unread", why
        test = _SampleTest(0 if self.bo == "<" else 1, self.predicted)
        for strip in self.strips():
            for data in self.samples_of(*strip):
                if not test.feed(data):
                    return "real", ""
        if test.padded:
            return ("candidate", "the predictor") if test.differences else ("padded", "")
        return "lowzero", ""

    def fit_eight(self):
        """The fit check of an 8-bit page (audit round 57, round 56's m1): the padded conversion rewrites
        it too, through ImageMagick, which goes by the header -- a page that says gray with one sample
        and stores three came out as the first third of its bytes. What it finds is kept here, for
        sample_scan to say when the file has a 16-bit page: `unfit` (why), or damage. Nothing else of
        the page is judged; a page this module does not read stays `other`."""
        try:
            self.prepare(8)
        except _Unfit as e:
            self.misfit = str(e)
        except TiffDamaged as e:
            self.damage = e
        except TiffRawError:
            pass

    def fit(self, decode=False):
        """page_fits of this page: why its header does not fit its samples (prepare's _Unfit, at its
        own depth, then stored()), or "" where it fits or where nothing can be told: no size, samples of
        several depths, subsampled YCbCr (its rows are not counted so), old-style JPEG, and whatever
        prepare cannot read or finds outside the file, or a strip that does not decode -- no answer, as
        fit_eight. `decode`: compressed strips and tiles too (stored())."""
        if 256 not in self.entries or 257 not in self.entries:
            return ""               # no picture to place: nothing to tell
        try:
            self.width, self.height = self.one(256, 0), self.one(257, 0)
            # libtiff reads the first SamplesPerPixel values of a longer BitsPerSample
            bits = set(self.values(258, 1)[:max(1, self.one(277, 1))])
            if len(bits) != 1 or not 1 <= min(bits) <= 64 or self.one(259, 1) == 6:
                return ""
            if self.one(262, 1) == 6 and self.values(530, 2)[:2] != [1, 1]:
                return ""
            self.decoding = decode
            self.prepare(bits.pop())
            self.stored(decode)
        except _Unfit as e:
            return str(e)
        except TiffStopped:
            raise               # no answer: never "it fits" (audit round 60)
        except (TiffRawError, struct.error):
            pass
        return ""

    def stored(self, decode):
        """After prepare(): _Unfit where a tile holds more than its rows (as strips() has it for a
        strip), and with `decode`, where a strip or tile stored with Deflate, LZW or PackBits decodes to
        more (audit round 59, round 58's m1: libtiff decodes what the page says and stops). Not judged:
        what lies in the padding of a tile past the edge of the picture -- a writer may leave anything
        there (ImageMagick leaves rows of the tile before) --, and JPEG."""
        codec = self.codec
        if codec is None or self.shared or (codec == "none" and not self.tiled) or (
                codec != "none" and not decode):
            return
        f = _Turned(self.f) if codec != "none" and self.one(266, 1) == 2 else self.f
        what = "a tile" if self.tiled else "a strip"
        for at, count, size, whole, rows, width in self.pieces():
            self.going_on()
            got, short = (count, "") if codec == "none" else _decoded_length(codec, f, at, count, self.idx,
                                                                            self.stop)
            if short and got < size:
                # libtiff stops inside the rows the page says: it cannot read the page either
                raise TiffDamaged(short)
            if self.wide_row and got > size:
                wide = -(-width * self.bits * self.n_bits // 8)
                if got in (wide * rows, wide * (rows if self.tiled else self.per_strip)):
                    raise _Unfit(self.wide_why)
            if got > size and got != whole and self.hides(got - size, size, rows, width) and \
                    not self.zero_past(f, at, count, size, codec):
                held = f"has {got} bytes" if codec == "none" else \
                    f"holds {got} bytes once decoded ({_CODEC_NAMES[codec]})"
                raise _Unfit(f"{what} {held}, and its rows {size}")

    def pieces(self):
        """(where, the bytes stored, the bytes of its rows, of a whole strip or tile, its rows, its width)
        of every strip or tile, after prepare()."""
        if not self.tiled:
            for i, (at, count, size, whole) in enumerate(self.strips()):
                yield at, count, size, whole, min(self.per_strip, self.height - i % self.per_plane
                                                  * self.per_strip), self.width
            return
        across, down = self.one(322, 0), self.one(323, 0)
        size = -(-across * self.bits * (1 if self.planar else self.samples) // 8) * down
        for at, count in islice(zip(self.table(self.tables[0]), self.table(self.tables[1])), self.n):
            if at + count > self.file_size:
                raise TiffDamaged(f"page {self.idx}: a tile lies outside the file")
            yield at, count, size, size, down, across

    def bands(self, rows):
        """The picture from its top down, `rows` rows at a time, for compare_samples: [the 8-bit values
        of each plane] (one plane where the samples of a pixel lie together). Of a 16-bit page the
        8-bit values its samples are 257 times; None where a sample is no such value. After prepare()."""
        planes = [self.rows_of(p, rows) for p in range(self.samples if self.planar else 1)]
        for band in zip_longest(*planes, fillvalue=b""):     # each to the end of its last strip
            if self.bytes == 2:
                if any(data[0::2] != data[1::2] for data in band):
                    yield None
                    return
                band = [data[0::2] for data in band]
            yield list(band)

    def rows_of(self, plane, rows):
        """The samples of one plane, `rows` whole rows at a time, the predictor undone."""
        size = rows * self.row
        low_first = self.bo == "<"

        def samples(data):
            if self.one(266, 1) == 2:           # uncompressed only: prepare() refuses Deflate
                data = data.translate(_TURNED_BITS)
            if self.predicted:
                data = _undo_predictor(data, self.row, 1 if self.planar else self.samples,
                                       8 * self.bytes, low_first)
            return data
        parts, have = [], 0
        for strip in self.strips(plane):
            for data in self.samples_of(*strip):
                parts.append(data)
                have += len(data)
                while have >= size:
                    data = b"".join(parts)
                    yield samples(data[:size])
                    parts, have = [data[size:]], have - size
        if have:
            yield samples(b"".join(parts))


def _stored(f, at, count, chunk, idx):
    """The bytes of an uncompressed strip, at most `chunk` at a time."""
    end = at + count
    while at < end:
        f.seek(at)
        data = f.read(min(chunk, end - at))
        if not data:
            raise TiffDamaged(f"page {idx}: a strip is cut short")
        at += len(data)
        yield data


class _SampleTest:
    """Which of the two padded forms the samples of a page can still have."""

    def __init__(self, low_at, differences):
        self.low_at, self.differences = low_at, differences
        self.padded = self.lowzero = True

    def feed(self, data):
        """Test a block of whole samples; False once neither form is possible."""
        low, high = data[self.low_at::2], data[1 - self.low_at::2]
        if self.padded:
            self.padded = low == high or (self.differences and _could_be_padded(low, high))
        if self.lowzero:
            # exact with the predictor too: a sum of multiples of 256 is one
            self.lowzero = low.count(0) == len(low)
        return self.padded or self.lowzero


_lane_masks: dict = {}


def _could_be_padded(low, high):
    """False when one of these 16-bit differences (its low and its high bytes) is none a padded row
    can hold. Two samples 257 * a and 257 * b differ by 257 * k, k from -255 to 255, modulo 65536:
    the two bytes are equal (k >= 0), or the low one is one more (k < 0; never high 255, low 0).
    The other way round it proves nothing: a row of such differences can leave the 256 values, so
    True is only "maybe".

    Every second byte is a lane of 16 bits of a long integer, so that no carry meets the next
    sample: 256 + low - high of each must be 256 or 257."""
    if len(low) & 1:
        low, high = low + b"\0", high + b"\0"
    lanes = len(low) // 2
    masks = _lane_masks.get(lanes)
    if masks is None:
        if len(_lane_masks) > 64:
            _lane_masks.clear()
        masks = _lane_masks[lanes] = tuple(int.from_bytes(pair * lanes, "little")
                                           for pair in (b"\xff\0", b"\0\1", b"\1\0"))
    byte, borrow, one = masks
    a, b = int.from_bytes(low, "little"), int.from_bytes(high, "little")
    for shift in (0, 8):
        if (((a >> shift) & byte | borrow) - ((b >> shift) & byte)) | one != borrow | one:
            return False
    return True


# --- the written file against its source, sample by sample (audit round 56) --------------------------

class PageWitness(NamedTuple):
    """What compare_samples says of one page pair: `same` True (every sample compared, and equal),
    False (one differs, or the new page cannot be read here although the original's can), or None: the
    original's page is not read here, or has a colour model whose samples change; `why` says it."""
    same: Optional[bool]
    why: str = ""


#: The bytes of one band of rows of the written file: what is compared at a time (one row at least).
_BAND = 1 << 18
#: The colours whose samples are written as they are: gray, RGB, CMYK. A palette page gets other
#: numbers, and YCbCr and Lab another colour.
_PLAIN_COLOURS = (0, 1, 2, 5)
_TURNED_BITS = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))
_TURNED_VALUES = bytes(range(255, -1, -1))


def compare_samples(src, dst, stop=None):
    """[PageWitness] for every page of `src`: does `dst`, the 8-bit TIFF written from it, hold every
    sample? A 16-bit sample must be 257 times the 8-bit one, an 8-bit sample the same. The second
    witness of the padded conversion: ImageMagick writes the file and is the witness of its
    own compare, and it reads some files wrong the same way on both sides (audit rounds 54 and 55).

    Read here: what sample_scan reads -- strips, uncompressed or Deflate -- and, of the original, LZW
    and PackBits strips too (audit round 59), the predictor undone. Both files are read to the end of
    every strip, the checksums of Deflate included. Gray with 0 =
    white whose copy says 0 = black must have every value turned around. ImageMagick writes Deflate
    strips of 8 bits: a new page stored in any other way is a difference, not a page left out.

    Raises TiffRawError when the two do not have the same pages or cannot be read, TiffDamaged where a
    strip is not whole, TiffStopped."""
    out = []
    try:
        with open(src, "rb") as a, open(dst, "rb") as b:
            pages = []
            for f in (a, b):
                f.seek(0, os.SEEK_END)
                size = f.tell()
                room = _Room(size)
                pages.append([_PageReader(f, bo, big, entries, size, i, room, stop) for i, (bo, big, entries)
                              in enumerate(_page_entries(f, size, _SCAN_TAGS))])
            if len(pages[0]) != len(pages[1]) or not pages[0]:
                raise TiffRawError(f"{len(pages[0])} page(s) and {len(pages[1])}")
            for old, new in zip(*pages):
                out.append(_compare_page(old, new))
            return out
    except OSError as e:
        raise TiffRawError(f"cannot read {src} or {dst}: {e}") from e
    except struct.error as e:
        raise TiffRawError(f"cannot parse {src} or {dst}: {e}") from e


def _compare_page(old, new):
    colours = []
    for page, name, depths, same in ((old, "the original", (8, 16), None), (new, "the new file", (8,), False)):
        page.width, page.height = page.one(256, 0), page.one(257, 0)
        bits = set(page.values(258, 1))
        if len(bits) > 1 or not bits & set(depths) or set(page.values(339, 1)) != {1}:
            return PageWitness(same, f"{name}: {'/'.join(map(str, sorted(bits)))}-bit samples")
        try:
            # the original's LZW and PackBits strips are read too (audit round 59): it was ImageMagick
            # alone for them. The new file is ImageMagick's Deflate
            why = page.prepare(*bits, codecs=page is old)
        except (TiffDamaged, TiffStopped):
            raise
        except TiffRawError as e:
            why = str(e)
        if why:
            return PageWitness(same, f"{name}: {why}")
        colours.append(page.one(262, 1))
    if (old.width, old.height, old.samples) != (new.width, new.height, new.samples):
        return PageWitness(False, "another size or number of channels")
    turned = colours == [0, 1] and old.samples == 1
    if not turned and (colours[0] != colours[1] or colours[0] not in _PLAIN_COLOURS):
        return PageWitness(None, f"another colour model ({colours[0]}, {colours[1]})")
    rows = max(1, _BAND // (old.width * old.samples))
    bands = [page.bands(rows) for page in (old, new)]
    for left, right in zip_longest(*bands, fillvalue=()):       # each to the end of its last strip
        if left is None:
            return PageWitness(False, "the original is not padded")
        if turned:
            left = [plane.translate(_TURNED_VALUES) for plane in left]
        if len(left) != len(right):         # one is planar, the other is not
            n = old.samples
            whole, planes = (left[0], right) if len(left) == 1 else (right[0], left)
            left, right = [whole[i::n] for i in range(n)], planes
        if left != right:
            return PageWitness(False, "a sample differs")
    return PageWitness(True)


def _undo_predictor(data, row, step, bits, low_first):
    """`data` (whole rows of `row` bytes, samples of `bits` bits, the next one of the same channel
    `step` samples on) with the horizontal predictor undone: each sample becomes the sum of all
    before it in its row. The sums are made by doubling, on a whole row at a time: a long integer
    with every other sample in a lane of twice its width, so that no sum runs into the next one."""
    if bits == 16 and not low_first:
        swapped = bytearray(data)
        swapped[0::2], swapped[1::2] = data[1::2], data[0::2]
        data = bytes(swapped)
    lane = 2 * bits
    n = row * 8 // bits
    mask = int.from_bytes((b"\xff\0" if bits == 8 else b"\xff\xff\0\0") * (n // 2 + 1), "little") \
        & ((1 << (row * 8)) - 1)
    out = []
    for at in range(0, len(data), row):
        x = int.from_bytes(data[at:at + row], "little")
        even, odd = x & mask, (x >> bits) & mask
        by = step
        while by < n:
            if by & 1:
                even, odd = (even + (odd << lane * ((by + 1) // 2))) & mask, \
                            (odd + (even << lane * (by // 2))) & mask
            else:
                even = (even + (even << lane * (by // 2))) & mask
                odd = (odd + (odd << lane * (by // 2))) & mask
            by *= 2
        # an odd number of samples: the last lane of `odd` lies past the row
        out.append(((even | odd << bits) & ((1 << (row * 8)) - 1)).to_bytes(row, "little"))
    return b"".join(out)


def append_tags(path, page_index, tags, src_byteorder):
    """Add `tags` ({code: (type, count, value bytes in `src_byteorder`)}) to page
    `page_index` of a CLASSIC TIFF: the values and a new IFD (the old entries + the new
    ones, by code, each new value byte-swapped element by element when the two byte orders
    differ, the old IFD's next pointer) are written at the END of the file, flushed to
    disk, and only then is the one pointer to the page's IFD changed. The strips and the old
    IFD are never touched; until the last write the file reads as before. The file is then
    READ BACK (_verify_appended): unless it says exactly what it said plus the new tags, the
    pointer goes back to the old IFD and TiffRawError is raised -- as is a write that fails.

    Refused (TiffRawError, nothing written): a BigTIFF, a code the page already has, type 13
    (IFD) and the 64-bit types, a pointer tag (POINTER_TAGS), a file that would pass 4 GiB.
    Only for a file this run wrote -- never an original."""
    s = read_structure(path)
    if s.bigtiff:
        raise TiffRawError("BigTIFF: tags are not appended")
    if not 0 <= page_index < len(s.pages):
        raise TiffRawError(f"no page {page_index}")
    page = s.pages[page_index]
    bo = s.byteorder
    new = {}
    for code, (typ, count, value) in tags.items():
        if code in page.tags:
            raise TiffRawError(f"page {page_index} already has tag {code}")
        if code in POINTER_TAGS:
            raise TiffRawError(f"tag {code} is a pointer")
        if typ not in TYPE_SIZES or typ in (13, 16, 17, 18):
            raise TiffRawError(f"tag {code} has type {typ}, which is not appended")
        if value is None or len(value) != count * TYPE_SIZES[typ]:
            raise TiffRawError(f"tag {code}: {0 if value is None else len(value)} bytes for "
                               f"{count} x type {typ}")
        new[code] = (typ, count, value if src_byteorder == bo else _swapped(value, typ))
    if not new:
        return
    base = s.file_size
    blob = bytearray(b"\0" * (base & 1))   # every offset written is even (word boundary)
    placed = {}
    for code in sorted(new):
        typ, count, value = new[code]
        if len(value) > 4:
            placed[code] = base + len(blob)
            blob += value
            if (base + len(blob)) & 1:
                blob += b"\0"
    ifd_at = base + len(blob)
    entries = []
    with open(path, "rb") as f:
        n_old = len(page.tags)
        raw_old = _read_at(f, page.offset + 2, n_old * 12, s.file_size)
    old = {struct.unpack(bo + "H", raw_old[i * 12:i * 12 + 2])[0]: raw_old[i * 12:(i + 1) * 12]
           for i in range(n_old)}
    for code in sorted(set(old) | set(new)):
        if code in old:
            entries.append(old[code])
            continue
        typ, count, value = new[code]
        field = (value + b"\0" * (4 - len(value))) if len(value) <= 4 else \
            struct.pack(bo + "I", placed[code])
        entries.append(struct.pack(bo + "HHI", code, typ, count) + field)
    blob += struct.pack(bo + "H", len(entries)) + b"".join(entries) + \
        struct.pack(bo + "I", page.next_offset)
    if base + len(blob) >= 1 << 32:
        raise TiffRawError("the file would pass 4 GiB")
    try:
        with open(path, "r+b") as f:
            f.seek(s.file_size)
            f.write(bytes(blob))
            f.flush()
            os.fsync(f.fileno())
            f.seek(page.pointer_at)
            f.write(struct.pack(bo + "I", ifd_at))
            f.flush()
            os.fsync(f.fileno())
    except OSError as e:
        raise TiffRawError(f"cannot write {path}: {e}") from e
    # Read back (review of audit round 36): the file must now say exactly what it said plus
    # the new tags. The gates after this one do not see every byte of the new IFD -- libtiff
    # decodes the same pixels through many a damaged structural entry, and nothing compares
    # a tag the source does not have. Anything else: the pointer goes back to the old IFD
    # (the file reads as before, with unused bytes at its end) and the write is refused.
    try:
        _verify_appended(path, s, page_index, new)
    except TiffRawError:
        try:
            with open(path, "r+b") as f:
                f.seek(page.pointer_at)
                f.write(struct.pack(bo + "I", page.offset))
                f.flush()
                os.fsync(f.fileno())
        except OSError:
            pass        # the caller is told all the same: the tags were not appended
        raise


def _verify_appended(path, before, page_index, new):
    """The file at `path` read again after append_tags: the same byte order and pages as
    `before` (its Structure); on page `page_index` every old tag as it was (type, count,
    bytes; where the value lives too when it is not inline), every tag of `new` with the
    type, count and bytes asked, nothing else, and the same next pointer; every other page
    untouched. TiffRawError otherwise."""
    after = read_structure(path)
    if after.byteorder != before.byteorder or after.bigtiff != before.bigtiff \
            or len(after.pages) != len(before.pages):
        raise TiffRawError("read back: the file's pages changed")
    inline = 8 if before.bigtiff else 4

    def same(a, b):
        return (a.type, a.count, a.value, a.size) == (b.type, b.count, b.value, b.size) \
            and (a.size <= inline or a.offset == b.offset)

    for i, (old, now) in enumerate(zip(before.pages, after.pages)):
        want = set(old.tags) | (set(new) if i == page_index else set())
        # the chain: every page where it was but the one rewritten, which the page before it
        # (or the header) now points at; every other next pointer as it was
        nxt = after.pages[page_index].offset if i == page_index - 1 else old.next_offset
        if set(now.tags) != want or now.next_offset != nxt \
                or (i != page_index and now.offset != old.offset):
            raise TiffRawError(f"read back: page {i} is not what was written")
        for code, t in old.tags.items():
            if not same(now.tags[code], t):
                raise TiffRawError(f"read back: tag {code} of page {i} changed")
        if i == page_index:
            for code, (typ, count, value) in new.items():
                t = now.tags[code]
                if (t.type, t.count, t.value) != (typ, count, value):
                    raise TiffRawError(f"read back: tag {code} of page {i} is not what was "
                                       "appended")
