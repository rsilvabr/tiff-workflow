"""EXIF blocks written with struct alone, for the tests of copy-exif (audit round 63): any tag, type and
value in any directory, either byte order -- what exiftool would tidy on its way in (an empty text, a 0/0, a
tag given twice, an IFD1 with camera tags) stays as it was asked for. The block goes into a JPEG, a RAF or a
TIFF of 4x4 pixels."""

import struct
from pathlib import Path

#: type name -> (TIFF type, struct code)
_KINDS = {"B": (1, "B"), "S": (3, "H"), "L": (4, "I"), "R": (5, "I"), "s": (8, "h"), "l": (9, "i"),
          "r": (10, "i"), "F": (11, "f"), "D": (12, "d")}
SUBS = (("exif", 34665), ("gps", 34853))
#: 4x4 grey, one baseline JPEG: the picture nobody looks at
JPEG_TAIL = bytes.fromhex(
    "ffdb004300" + "10" * 64 + "ffc0000b080004000401011100"
    "ffc4001f0000010501010101010100000000000000000102030405060708090a0b"
    "ffc400b5100002010303020403050504040000017d01020300041105122131410613516107227114328191a1082342b1c1"
    "1552d1f02433627282090a161718191a25262728292a3435363738393a434445464748494a535455565758595a636465666768"
    "696a737475767778797a838485868788898a92939495969798999aa2a3a4a5a6a7a8a9aab2b3b4b5b6b7b8b9bac2c3c4c5c6c7"
    "c8c9cad2d3d4d5d6d7d8d9dae1e2e3e4e5e6e7e8e9eaf1f2f3f4f5f6f7f8f9fa"
    "ffda0008010100003f00") + b"\x28\xa0\x0f\xff\xd9"


def value(bo, kind, data):
    """(type, count, bytes) of one value: "A" a text (a NUL is added), "U" undefined bytes, "RAW" a
    (type, count, bytes) as given, else numbers (R and r: pairs)."""
    if kind == "RAW":
        return data
    if kind == "A":
        raw = (data if isinstance(data, bytes) else data.encode("utf-8")) + b"\0"
        return 2, len(raw), raw
    if kind == "U":
        return 7, len(data), bytes(data)
    typ, code = _KINDS[kind]
    nums = data if isinstance(data, (list, tuple)) else (data,)
    if kind in "Rr" and nums and isinstance(nums[0], (list, tuple)):
        nums = [n for pair in nums for n in pair]
    return typ, len(nums) // (2 if kind in "Rr" else 1), struct.pack(f"{bo}{len(nums)}{code}", *nums)


def block(ifd0=(), exif=None, gps=None, interop=None, ifd1=None, bo="<", image=()):
    """The bytes of an EXIF block from the TIFF header on. Each directory is a list of (code, kind, value);
    None = the directory is not there. A code may stand twice. `image`: entries of page 0 already as
    (code, type, count, bytes or a list of blobs whose offsets are the value)."""
    out = bytearray((b"II" if bo == "<" else b"MM") + struct.pack(bo + "HI", 42, 8))

    def directory(entries, following=0):
        """Write one directory at the end; returns (offset, where its next pointer is)."""
        if len(out) % 2:
            out.append(0)
        at = len(out)
        entries = sorted(entries, key=lambda e: e[0])
        out.extend(struct.pack(bo + "H", len(entries)) + bytes(12 * len(entries))
                   + struct.pack(bo + "I", following))
        for i, (code, typ, count, raw) in enumerate(entries):
            if len(raw) > 4:
                if len(out) % 2:
                    out.append(0)
                field = struct.pack(bo + "I", len(out))
                out.extend(raw)
            else:
                field = raw.ljust(4, b"\0")
            out[at + 2 + 12 * i:at + 14 + 12 * i] = struct.pack(bo + "HHI", code, typ, count) + field
        return at, at + 2 + 12 * len(entries)

    def ready(entries):
        return [(code, *value(bo, kind, v)) for code, kind, v in entries]
    # page 0 is written first with its pointers empty, then they are filled in
    pointers = [c for given, c in ((exif, 34665), (gps, 34853)) if given is not None]
    main = ready(ifd0) + list(image) + [(c, 4, 1, bytes(4)) for c in pointers]
    at0, next0 = directory(main)
    order = [e[0] for e in sorted(main, key=lambda e: e[0])]

    def point(at, codes, code, target):
        spot = at + 2 + 12 * codes.index(code) + 8
        out[spot:spot + 4] = struct.pack(bo + "I", target)
    if exif is not None:
        mine = ready(exif) + ([(40965, 4, 1, bytes(4))] if interop is not None else [])
        at, _ = directory(mine)
        point(at0, order, 34665, at)
        if interop is not None:
            inner, _ = directory(ready(interop))
            point(at, [e[0] for e in sorted(mine, key=lambda e: e[0])], 40965, inner)
    if gps is not None:
        at, _ = directory(ready(gps))
        point(at0, order, 34853, at)
    if ifd1 is not None:
        at, _ = directory(ready(ifd1))
        out[next0:next0 + 4] = struct.pack(bo + "I", at)
    return bytes(out)


def segment(marker, data):
    return b"\xff" + bytes((marker,)) + struct.pack(">H", len(data) + 2) + data


def jpeg_bytes(exif_block, before=b"", after=b""):
    app1 = b"" if exif_block is None else segment(0xE1, b"Exif\0\0" + exif_block)
    return b"\xff\xd8" + before + app1 + after + JPEG_TAIL


def jpeg(path, before=b"", after=b"", **dirs):
    """A JPEG with the EXIF block of `dirs` (block()), or none without any."""
    Path(path).write_bytes(jpeg_bytes(block(**dirs) if dirs else None, before, after))
    return Path(path)


def raf(path, **dirs):
    """A file with the head of a Fuji RAF and the JPEG inside it: enough for a reader and for exiftool's
    EXIF, no picture."""
    inner = jpeg_bytes(block(**dirs) if dirs else None)
    head = (b"FUJIFILMCCD-RAW 0201FF389999FinePix S5Pro".ljust(84, b"\0")
            + struct.pack(">II", 160, len(inner))).ljust(160, b"\0")
    Path(path).write_bytes(head + inner)
    return Path(path)


def tiff(path, ifd0=(), bo="<", **dirs):
    """A TIFF of 4x4 RGB pixels of 8 bits, 300 dpi unless `ifd0` gives a resolution, with these tags."""
    pixels = bytes(range(48))
    given = {e[0] for e in ifd0}
    short = lambda *v: (3, len(v), struct.pack(f"{bo}{len(v)}H", *v))        # noqa: E731
    image = [(256, *short(4)), (257, *short(4)), (258, *short(8, 8, 8)), (259, *short(1)), (262, *short(2)),
             (277, *short(3)), (278, *short(4)), (279, 4, 1, struct.pack(bo + "I", len(pixels))),
             (284, *short(1)), (273, 4, 1, bytes(4))]
    if None not in given:
        for code in (282, 283):
            if code not in given:
                image.append((code, 5, 1, struct.pack(bo + "II", 300, 1)))
        if 296 not in given:
            image.append((296, *short(2)))
    data = bytearray(block(ifd0=[e for e in ifd0 if e[0] is not None], bo=bo, image=image, **dirs))
    if len(data) % 2:
        data.append(0)
    n = struct.unpack(bo + "H", data[8:10])[0]
    for i in range(n):
        at = 10 + 12 * i
        if struct.unpack(bo + "H", data[at:at + 2])[0] == 273:
            data[at + 8:at + 12] = struct.pack(bo + "I", len(data))
    Path(path).write_bytes(bytes(data) + pixels)
    return Path(path)
