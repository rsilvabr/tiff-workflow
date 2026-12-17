"""A TIFF writer and reader made of struct and zlib, for what neither ImageMagick nor tifffile may
judge (audit round 55): the file is written from planes of known numbers, and the written file is
read back into numbers, every channel apart. Samples of 1 to 32 bits, strips, chunky or planar; on
request (audit round 55b) tiles, the predictor, LZW, PackBits, FillOrder 2 and BigTIFF."""

import struct
import zlib

import numpy as np

_FORMATS = {1: "B", 2: "s", 3: "H", 4: "I", 5: "II", 6: "b", 7: "B", 8: "h", 9: "i", 10: "ii", 11: "f",
            12: "d", 13: "I"}


def _pack(rows, bits, end):
    """(height, width, channels) numbers as the bytes of their rows, each row from a new byte.
    Whole bytes are in the file's byte order, as libtiff has them, the 3 of a 24-bit sample too."""
    h = rows.shape[0]
    if bits in (8, 16, 24, 32):
        ones = np.ascontiguousarray(rows.astype(end + "u4")).view(np.uint8).reshape(*rows.shape, 4)
        return (ones[..., :bits // 8] if end == "<" else ones[..., 4 - bits // 8:]).tobytes()
    flat = rows.reshape(h, -1).astype(np.int64)
    ones = ((flat[:, :, None] >> np.arange(bits - 1, -1, -1)) & 1).astype(np.uint8)
    return np.packbits(ones.reshape(h, -1), axis=1).tobytes()


def _unpack(data, h, w, c, bits, end):
    if bits in (8, 16, 24, 32):
        n = bits // 8
        ones = np.frombuffer(data, np.uint8, count=h * w * c * n).reshape(h, w, c, n).astype(np.int64)
        return (ones << (8 * np.arange(n)[:: 1 if end == "<" else -1])).sum(-1)
    row = -(-w * c * bits // 8)
    ones = np.unpackbits(np.frombuffer(data, np.uint8, count=h * row).reshape(h, row), axis=1)
    ones = ones[:, :w * c * bits].reshape(h, w * c, bits).astype(np.int64)
    return (ones << np.arange(bits - 1, -1, -1)).sum(-1).reshape(h, w, c)


def _lzw(data):
    """TIFF's LZW, every code of 9 bits: a Clear before each 250 bytes."""
    codes = []
    for i in range(0, len(data), 250):
        codes += [256, *data[i:i + 250]]
    ones = "".join(f"{code:09b}" for code in [*(codes or [256]), 257])
    return int(ones.ljust(-(-len(ones) // 8) * 8, "0"), 2).to_bytes(-(-len(ones) // 8), "big")


def lzw(data, clear_every=None, bad_end=False, past_full=False):
    """TIFF's LZW as libtiff writes it (tif_lzw.c, LZWEncode): codes of 9 to 12 bits, each code adds
    its entry to the table, the code widens one entry later than the table needs it (the decoder's
    "early change"), and a full table Clears. `clear_every`: a Clear after so many codes too, as
    libtiff's ratio check does (audit round 59). `bad_end`: a code not in the table yet instead of
    the End, as VueScan wrote one (its widest at that width: the table never has it yet). `past_full`:
    no Clear at the full table: codes of 12 bits go on, making entries no code names, as libtiff 4.7
    reads them up to its 5,119 places (a Clear just before)."""
    out, bits, width = [], 0, 0

    def put(code, w):
        nonlocal bits, width
        bits, width = (bits << w) | code, width + w
    table = {bytes((i,)): i for i in range(256)}
    free, w, codes, seg = 258, 9, 0, 0
    put(256, w)
    cur = b""
    for byte in data:
        nxt = cur + bytes((byte,))
        if nxt in table:
            cur = nxt
            continue
        put(table[cur], w)
        codes, seg = codes + 1, seg + 1
        if free < 4096 or not past_full:
            table[nxt] = free
            free += 1
        if (free == 4094 and not past_full) or (past_full and seg == 5119 - 257) or (
                clear_every and codes % clear_every == 0 and free <= (1 << w) - 1):
            put(256, w)
            table = {bytes((i,)): i for i in range(256)}
            free, w, seg = 258, 9, 0
        elif free > (1 << w) - 1 and w < 12:
            w += 1
        cur = bytes((byte,))
    if cur:
        put(table[cur], w)
        free += 1
        if free > (1 << w) - 1 and w < 12:
            w += 1
    put((1 << w) - 1 if bad_end else 257, w)
    pad = -width % 8
    return (bits << pad).to_bytes((width + pad) // 8, "big")


def _packbits(data):
    return b"".join(bytes([len(data[i:i + 128]) - 1]) + data[i:i + 128]
                    for i in range(0, len(data), 128))


_ENCODE = {1: lambda d: d, 5: _lzw, 8: lambda d: zlib.compress(d, 1), 32946: lambda d: zlib.compress(d, 1),
           32773: _packbits}
_TURNED = bytes(int(f"{i:08b}"[::-1], 2) for i in range(256))


def _stored(block, p, end):
    """(height, width, channels) numbers as the bytes of one strip or tile of page `p`."""
    if p["predictor"] == 2:
        block = np.concatenate([block[:, :1], np.diff(block.astype(np.int64), axis=1)], axis=1) \
            % (1 << p["bits"])
    rows = [block]
    if p["compression"] == 32773:           # row by row, as the specification has it
        rows = [block[y:y + 1] for y in range(len(block))]
    encode = _ENCODE[p["compression"]]
    if p["compression"] == 5 and p.get("lzw") in ("libtiff", "past full"):
        def encode(d):
            return lzw(d, past_full=p["lzw"] == "past full")
    data = b"".join(encode(_pack(r, p["bits"], end)) for r in rows)
    return data.translate(_TURNED) if p["fill"] == 2 else data


def page(planes, photometric, bits=8, extras=(), planar=1, rows=7, deflate=False, tags=(), predictor=1,
         compression=None, tile=None, fill=1, lzw=None):
    """One page for `write`: `planes` (channels, height, width) of plain numbers; `extras` the
    ExtraSamples values; `tags` more entries, [(code, type, [values])], which replace the page's own
    of the same code. Two of them may share a code, and a type nobody knows takes its 4 bytes as
    they are: files other readers refuse. `tile`: (height, width); `fill`: the FillOrder. `lzw`:
    "libtiff" writes LZW as libtiff does (lzw()), every code width, "past full" with no Clear at the
    full table (lzw(past_full=True)); else codes of 9 bits."""
    compression = compression or (8 if deflate else 1)
    return {"predictor": predictor, "compression": compression, "tile": tile, "fill": fill, "lzw": lzw,
            "planes": np.asarray(planes), "photometric": photometric, "bits": bits,
            "extras": list(extras), "planar": planar, "rows": rows, "deflate": deflate,
            "tags": list(tags)}


def write(path, *pages, end="<", big=False):
    """`pages` as a TIFF, classic or BigTIFF, II (`end` "<") or MM (">")."""
    word, inline = ("Q", 8) if big else ("I", 4)        # an offset, and the bytes of a value field
    out = bytearray((b"II" if end == "<" else b"MM")
                    + (struct.pack(end + "HHHQ", 43, 8, 0, 0) if big else struct.pack(end + "HI", 42, 0)))
    pointer = 8 if big else 4
    for p in pages:
        a, bits = p["planes"], p["bits"]
        c, h, w = a.shape
        offsets, counts = [], []
        for group in ([a[i:i + 1] for i in range(c)] if p["planar"] == 2 else [a]):
            rows = np.moveaxis(group, 0, -1)
            if p.get("tile"):
                th, tw = p["tile"]
                rows = np.pad(rows, ((0, -h % th), (0, -w % tw), (0, 0)))
                blocks = [rows[y:y + th, x:x + tw] for y in range(0, h, th) for x in range(0, w, tw)]
            else:
                blocks = [rows[y:y + p["rows"]] for y in range(0, h, p["rows"])]
            for block in blocks:
                data = _stored(block, p, end)
                out += b"\0" * (len(out) % 2)
                offsets.append(len(out))
                counts.append(len(data))
                out += data
        entries = [(256, 4, [w]), (257, 4, [h]), (258, 3, [bits] * c),
                   (259, 3, [p["compression"]]), (262, 3, [p["photometric"]]), (277, 3, [c]),
                   *([(322, 4, [p["tile"][1]]), (323, 4, [p["tile"][0]]), (324, 4, offsets),
                      (325, 4, counts)] if p["tile"] else
                     [(273, 4, offsets), (278, 4, [p["rows"]]), (279, 4, counts)]),
                   (282, 5, [300, 1]), (283, 5, [300, 1]), (284, 3, [p["planar"]]), (296, 3, [2])]
        if p["extras"]:
            entries.append((338, 3, p["extras"]))
        if p["predictor"] != 1:
            entries.append((317, 3, [p["predictor"]]))
        if p["fill"] != 1:
            entries.append((266, 3, [p["fill"]]))
        own = {e[0] for e in p["tags"]}
        entries = [e for e in entries if e[0] not in own]
        raw = []
        for code, kind, values in sorted(entries + p["tags"], key=lambda e: e[0]):
            if kind not in _FORMATS:
                raw.append(struct.pack(end + "HH" + word, code, kind, len(values))
                           + values.ljust(inline, b"\0"))
                continue
            values = b"".join(values) if kind == 2 else values
            count = len(values) // (2 if kind == 5 else 1)
            data = values if kind == 2 else struct.pack(
                end + {5: "I"}.get(kind, _FORMATS[kind]) * len(values), *values)
            if len(data) > inline:
                out += b"\0" * (len(out) % 2)
                at = len(out)
                out += data
                data = struct.pack(end + word, at)
            raw.append(struct.pack(end + "HH" + word, code, kind, count) + data.ljust(inline, b"\0"))
        out += b"\0" * (len(out) % 2)
        struct.pack_into(end + word, out, pointer, len(out))
        out += struct.pack(end + ("Q" if big else "H"), len(raw)) + b"".join(raw)
        pointer = len(out)
        out += struct.pack(end + word, 0)
    with open(path, "wb") as f:
        f.write(out)


def read(path):
    """[(planes (channels, height, width), {code: values})] of a classic TIFF whose strips are
    uncompressed or Deflate, with or without the horizontal predictor."""
    with open(path, "rb") as f:
        b = f.read()
    end = "<" if b[:2] == b"II" else ">"
    at = struct.unpack(end + "I", b[4:8])[0]
    pages = []
    while at:
        n = struct.unpack_from(end + "H", b, at)[0]
        tags = {}
        for i in range(n):
            code, kind, count = struct.unpack_from(end + "HHI", b, at + 2 + 12 * i)
            if kind not in _FORMATS or kind == 2:
                continue
            where = at + 10 + 12 * i
            if struct.calcsize("=" + _FORMATS[kind]) * count > 4:
                where = struct.unpack_from(end + "I", b, where)[0]
            tags[code] = struct.unpack_from(end + _FORMATS[kind] * count, b, where)
        at = struct.unpack_from(end + "I", b, at + 2 + 12 * n)[0]
        w, h, c = tags[256][0], tags[257][0], tags.get(277, (1,))[0]
        bits, rows = tags.get(258, (1,))[0], min(tags.get(278, (h,))[0], h)
        planar = tags.get(284, (1,))[0] == 2
        a = np.zeros((c, h, w), np.int64)
        strips = iter(zip(tags[273], tags[279]))
        for group in range(c if planar else 1):
            for y in range(0, h, rows):
                o, size = next(strips)
                data = b[o:o + size]
                if tags[259][0] in (8, 32946):
                    data = zlib.decompress(data)
                assert tags[259][0] in (1, 8, 32946), f"compression {tags[259]}"
                k = min(rows, h - y)
                x = _unpack(data, k, w, 1 if planar else c, bits, end)
                if tags.get(317, (1,))[0] == 2:
                    x = np.cumsum(x, axis=1) % (1 << bits)
                a[slice(group, group + 1) if planar else slice(None), y:y + k] = np.moveaxis(x, -1, 0)
        pages.append((a, tags))
    return pages


def same_picture(before, after):
    """"" when page `after` (read's) holds every sample of page `before` with its meaning -- 0 =
    white written as 0 = black with every value turned around is the same picture --, else what
    is wrong."""
    (a, s), (b, d) = before, after
    if a.shape != b.shape or s[258] != d[258]:
        return f"shape {a.shape} {s[258]} -> {b.shape} {d[258]}"
    want, (old,), (new,) = a, s[262], d[262]
    if (old, new) == (0, 1):
        want = a.copy()
        want[0] = (1 << s[258][0]) - 1 - want[0]
    elif old != new:
        return f"photometric {old} -> {new}"
    lost = [i for i in range(len(a)) if not np.array_equal(want[i], b[i])]
    if lost == [0] and (old, new) == (0, 1) and np.array_equal(a[0], b[0]):
        return "a negative"
    return f"channels {lost} changed" if lost else ""
