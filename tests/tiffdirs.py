"""Small TIFFs with their directories where the audit round 62 looks: EXIF, GPS and Interoperability
directories on any page or in a SubIFD, SubIFDs inside SubIFDs, many SubIFD offsets, an offset outside the
file, IPTC and Photoshop blocks -- classic or BigTIFF, II or MM, the strips raw or Deflate. Written with
struct and zlib (tifffile and ImageMagick write none of these shapes); every page is a 4x4 RGB of 8 bits
that ImageMagick and exiftool read, with a resolution (every real TIFF has one; without
any tag exiftool copies, a '%' name fails compress's metadata container on its own).

`SHAPES` holds the state table's fixture shapes S01-S22 (the round-62 planner's pb.SHAPES, S22 added)."""

import struct
import zlib
from pathlib import Path

# ---------------------------------------------------------------- IPTC / XMP / Photoshop blocks


def ds(rec, num, data):
    """One IPTC-IIM dataset."""
    if isinstance(data, str):
        data = data.encode("utf-8")
    return bytes([0x1C, rec, num]) + struct.pack(">H", len(data)) + data


def irb(*resources, rtype=b"8BIM"):
    """A Photoshop block from (id, data) or (type, id, data) resources."""
    out = b""
    for r in resources:
        t, rid, data = (rtype, *r) if len(r) == 2 else r
        out += t + struct.pack(">H", rid) + b"\x00\x00" + struct.pack(">I", len(data)) + data
        if len(data) % 2:
            out += b"\x00"
    return out


def xmp_packet(body):
    return ("<?xpacket begin='﻿' id='W5M0MpCehiHzreSzNTczkc9d'?><x:xmpmeta xmlns:x='adobe:ns:meta/'>"
            "<rdf:RDF xmlns:rdf='http://www.w3.org/1999/02/22-rdf-syntax-ns#'><rdf:Description rdf:about='' "
            f"xmlns:dc='http://purl.org/dc/elements/1.1/'>{body}</rdf:Description></rdf:RDF></x:xmpmeta>"
            "<?xpacket end='w'?>").encode("utf-8")


# ---------------------------------------------------------------- the writer

_TYPES = {"B": 1, "A": 2, "S": 3, "L": 4, "U": 7}


class _Writer:
    def __init__(self, bo, big):
        self.bo, self.big = bo, big
        self.out = bytearray((b"II" if bo == "<" else b"MM")
                             + (struct.pack(bo + "HHHQ", 43, 8, 0, 0) if big else struct.pack(bo + "HI", 42, 0)))
        self.first_at = 8 if big else 4

    def off(self, value):
        return struct.pack(self.bo + ("Q" if self.big else "I"), value)

    def blob(self, data):
        if len(self.out) % 2:
            self.out.extend(b"\0")
        at = len(self.out)
        self.out.extend(data)
        return at

    def entry(self, tag, kind, value):
        """(tag, type, count, bytes in the file's byte order) of a planner-style (tag, kind, value)."""
        bo = self.bo
        if kind == "A":
            raw = value.encode("utf-8") + b"\0"
            return (tag, 2, len(raw), raw)
        if kind == "S":
            return (tag, 3, 1, struct.pack(bo + "H", value))
        if kind == "L":
            return (tag, 4, 1, struct.pack(bo + "I", value))
        if kind in ("U", "B"):
            return (tag, _TYPES[kind], len(value), bytes(value))
        raise ValueError(kind)

    def offsets(self, tag, values, typ=None):
        """An entry of IFD offsets: LONG in a classic file, LONG8 in a BigTIFF (or `typ`)."""
        typ = typ or (16 if self.big else 4)
        code = "Q" if typ in (16, 18) else "I"
        return (tag, typ, len(values), b"".join(struct.pack(self.bo + code, v) for v in values))

    def ifd(self, entries):
        """Write one IFD; (its offset, the offset of its next pointer)."""
        inline = 8 if self.big else 4
        resolved = []
        for tag, typ, count, raw in sorted(entries, key=lambda e: e[0]):
            field = self.off(self.blob(raw)) if len(raw) > inline else raw.ljust(inline, b"\0")
            resolved.append((tag, typ, count, field))
        if len(self.out) % 2:
            self.out.extend(b"\0")
        at = len(self.out)
        self.out.extend(struct.pack(self.bo + ("Q" if self.big else "H"), len(resolved)))
        for tag, typ, count, field in resolved:
            self.out.extend(struct.pack(self.bo + ("HHQ" if self.big else "HHI"), tag, typ, count) + field)
        nxt = len(self.out)
        self.out.extend(self.off(0))
        return at, nxt

    def link(self, pointer_at, value):
        self.out[pointer_at:pointer_at + (8 if self.big else 4)] = self.off(value)

    def image(self, seed, subfile, deflate):
        bo = self.bo
        pix = bytes((seed * 31 + i * 7) % 256 for i in range(48))
        data = zlib.compress(pix) if deflate else pix
        strip = self.blob(data)
        bps = struct.pack(bo + "HHH", 8, 8, 8)
        return [(254, 4, 1, struct.pack(bo + "I", subfile)), (256, 3, 1, struct.pack(bo + "H", 4)),
                (257, 3, 1, struct.pack(bo + "H", 4)), (258, 3, 3, bps),
                (259, 3, 1, struct.pack(bo + "H", 8 if deflate else 1)), (262, 3, 1, struct.pack(bo + "H", 2)),
                self.offsets(273, [strip], 16 if self.big else 4), (277, 3, 1, struct.pack(bo + "H", 3)),
                (278, 3, 1, struct.pack(bo + "H", 4)),
                (279, 16 if self.big else 4, 1, struct.pack(bo + ("Q" if self.big else "I"), len(data))),
                (282, 5, 1, struct.pack(bo + "II", 72, 1)), (283, 5, 1, struct.pack(bo + "II", 72, 1)),
                (284, 3, 1, struct.pack(bo + "H", 1)), (296, 3, 1, struct.pack(bo + "H", 2))]

    def directory(self, spec, seed, subfile, deflate):
        """The entries of a page (or a SubIFD) from its dict, its own directories written first."""
        ents = self.image(seed, spec.get("subfile", subfile), deflate)
        ents += [self.entry(*e) for e in spec.get("ifd", [])]
        if spec.get("xmp"):
            ents.append((700, 1, len(spec["xmp"]), spec["xmp"]))
        if spec.get("iptc"):
            ents.append((33723, 7, len(spec["iptc"]), spec["iptc"]))
        if spec.get("photoshop"):
            ents.append((34377, 1, len(spec["photoshop"]), spec["photoshop"]))
        for key, code in (("exif", 34665), ("gps", 34853), ("interop", 40965)):
            if spec.get(key):
                at, _ = self.ifd([self.entry(*e) for e in spec[key]])
                ents.append(self.offsets(code, [at], 4 if not self.big else 18))
        subs = list(spec.get("subifds", []))
        if spec.get("subifd_exif"):
            subs.append({"exif": spec["subifd_exif"]})
        if subs or spec.get("subifd_offsets") is not None:
            offs = []
            for k, sub in enumerate(subs):
                at, nxt = self.ifd(self.directory(sub, 90 + seed + k, 1, deflate))
                offs.append(at)
                then = sub.get("then")          # the next IFD of the SubIFD's own chain
                while then:
                    then_at, then_nxt = self.ifd(self.directory(then, 120 + seed + k, 1, deflate))
                    self.link(nxt, then_at)
                    nxt, then = then_nxt, then.get("then")
                if sub.get("loop"):             # the chain comes back to its first IFD
                    self.link(nxt, at)
            if spec.get("subifd_offsets") is not None:     # raw offsets: outside the file, 0 ...
                offs = list(spec["subifd_offsets"]) + offs
            ents.append(self.offsets(330, offs, spec.get("subifd_type")))
        return ents


def build(path, pages, bo="<", big=False, deflate=False):
    """Write `pages` (a list of dicts) to `path`. A page's keys: ifd=[(tag, kind, value)] with kind A ascii,
    S short, L long, U undefined, B byte; exif=, gps=, interop= the entries of that directory on the page;
    xmp=, iptc=, photoshop= bytes; subfile= its NewSubfileType (page 0: 0, the others: 1); subifds=[dict]
    SubIFDs of the same keys (a SubIFD with subifds= is a SubIFD inside a SubIFD; then= the next IFD of its
    chain; loop=True a chain that comes back to it); subifd_exif= a SubIFD
    holding that EXIF; subifd_offsets= raw offsets put first in the tag 330; subifd_type= its type."""
    w = _Writer(bo, big)
    pointer = w.first_at
    for n, spec in enumerate(pages):
        ents = w.directory(spec, n + 1, 0 if n == 0 else 1, deflate)
        at, nxt = w.ifd(ents)
        w.link(pointer, at)
        pointer = nxt
    Path(path).write_bytes(bytes(w.out))
    return Path(path)


# ---------------------------------------------------------------- the state table's shapes

E = lambda d: [(36867, "A", d)]                                       # noqa: E731
GPS = lambda ref: [(0, "B", b"\x02\x03\x00\x00"), (1, "A", ref)]      # noqa: E731
INTEROP = [(1, "A", "R98"), (2, "U", b"0100")]
X = lambda word: xmp_packet(f"<dc:subject><rdf:Bag><rdf:li>{word}</rdf:li></rdf:Bag></dc:subject>")  # noqa: E731
IPTC_BASE = ds(1, 90, b"\x1b%G") + ds(2, 0, b"\x00\x04")


def K(word):
    return IPTC_BASE + ds(2, 25, word)


SHAPES = {
    # B-1: a directory exiftool reads as page 0's
    "S01_exif_p0_and_p1full": [dict(exif=E("2001:01:01 00:00:00")), dict(exif=E("2001:01:02 00:00:00"), subfile=0)],
    "S02_exif_p0_and_p1reduced": [dict(exif=E("2001:01:01 00:00:00")), dict(exif=E("2001:01:02 00:00:00"))],
    "S03_exif_p1_only": [dict(), dict(exif=E("2001:01:02 00:00:00"))],
    "S04_exif_p2_only_3pages": [dict(exif=E("2001:01:01 00:00:00")), dict(), dict(exif=E("2001:01:03 00:00:00"))],
    "S05_gps_p0_and_p1": [dict(gps=GPS("N")), dict(gps=GPS("S"))],
    "S06_exif_subifd_only": [dict(subifd_exif=E("2001:01:01 00:00:00"))],
    "S07_exif_ifd0_and_subifd": [dict(exif=E("2001:01:01 00:00:00"), subifd_exif=E("2001:01:03 00:00:00"))],
    "S08_xmp_p0_and_p1": [dict(xmp=X("p0")), dict(xmp=X("p1"))],
    "S09_xmp_p1_only": [dict(), dict(xmp=X("p1"))],
    "S10_iptc_p1_only": [dict(), dict(iptc=K("p1"))],
    # Photoshop-block shapes (B-3, B-4 X1)
    "S11_xmp_only_in_irb": [dict(photoshop=irb((0x0424, X("irbxmp"))))],
    "S12_xmp_700_and_irb": [dict(xmp=X("tag700"), photoshop=irb((0x0424, X("irbxmp"))))],
    "S13_mesa_after_iptc": [dict(iptc=K("own"), photoshop=irb((0x0404, K("own")),
                                                              (b"MeSa", 0x0404, ds(2, 90, "Sendai"))))],
    "S14_iptc_ifd0_ne_irb": [dict(iptc=K("ifd0"), photoshop=irb((0x0404, K("irb"))))],
    "S15_two_8bim_0404": [dict(iptc=K("own"), photoshop=irb((0x0404, K("own")),
                                                            (0x0404, IPTC_BASE + ds(2, 90, "Sendai"))))],
    # B-2: the TIFF's own IPTC near / over the IIM limits (Keywords 64, City 32, ObjectName 64 bytes)
    "S16_iptc_over_limit": [dict(iptc=IPTC_BASE + ds(2, 5, "O" * 70) + ds(2, 25, "K" * 80) + ds(2, 25, "short")
                                 + ds(2, 90, "C" * 40))],
    "S17_iptc_at_limit": [dict(iptc=IPTC_BASE + ds(2, 5, "O" * 64) + ds(2, 25, "K" * 64) + ds(2, 90, "C" * 32))],
    "S18_iptc_one_over": [dict(iptc=IPTC_BASE + ds(2, 25, "K" * 65))],
    "S19_iptc_japanese_at_limit": [dict(iptc=IPTC_BASE + ds(2, 90, "伊豆沼" * 3 + "仙AB")
                                        + ds(2, 25, "伊豆沼" * 7 + "A"))],          # 32 and 64 bytes
    "S20_iptc_japanese_over": [dict(iptc=IPTC_BASE + ds(2, 90, "伊豆沼" * 3 + "仙台")
                                    + ds(2, 25, "伊豆沼" * 7 + "仙"))],             # 33 and 66: a cut splits one
    # a normal small TIFF with IPTC + XMP + EXIF on page 0 (a Capture One / Lightroom export)
    "S21_normal_iptc_xmp": [dict(ifd=[(305, "A", "Capture One")], exif=E("2020:02:02 00:00:00"),
                                 iptc=K("normal"), xmp=X("normal"))],
    # a SubIFD without an EXIF directory (a private LONG instead): decision 46's lost 330, no rule-A verdict
    "S22_subifd_without_exif": [dict(subifds=[dict(ifd=[(65000, "L", 7)])])],
}

#: what tw.folded_directory says of S01-S07 (S08-S22: "")
FOLDED = {
    "S01_exif_p0_and_p1full": "page 1 has its own EXIF directory (tag 34665)",
    "S02_exif_p0_and_p1reduced": "page 1 has its own EXIF directory (tag 34665)",
    "S03_exif_p1_only": "page 1 has its own EXIF directory (tag 34665)",
    "S04_exif_p2_only_3pages": "page 2 has its own EXIF directory (tag 34665)",
    "S05_gps_p0_and_p1": "page 1 has its own GPS directory (tag 34853)",
    "S06_exif_subifd_only": "page 0 has a SubIFD with its own EXIF directory (tag 34665)",
    "S07_exif_ifd0_and_subifd": "page 0 has a SubIFD with its own EXIF directory (tag 34665)",
}
