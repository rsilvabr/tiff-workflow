"""Audit round 63b, step 3: the XMP and the IPTC of the source (tw.XMP_COPY, tw.block_copy_plan). From a JPEG
edited in a catalogue program come captions, keywords, rating, place and rights; the TIFF's own stay, named."""

import json
import shutil
import struct

import pytest

import exifgen as g
from test_audit_round63_table import FUJI, HYPER, SHOT, Pair, also
from tiff_workflow import common as tw
from tiff_workflow import copy_exif_to_tiff as cx
from tiff_workflow import tiffraw as tr

pytestmark = pytest.mark.skipif(shutil.which("exiftool") is None, reason="exiftool missing")
OK = "OK | _DSF1.tif <= _DSF1.jpg"
NS = {"dc": "http://purl.org/dc/elements/1.1/", "crs": "http://ns.adobe.com/camera-raw-settings/1.0/",
      "xmp": "http://ns.adobe.com/xap/1.0/", "photoshop": "http://ns.adobe.com/photoshop/1.0/",
      "lr": "http://ns.adobe.com/lightroom/1.0/", "tiff": "http://ns.adobe.com/tiff/1.0/", "exif": "http://ns.adobe.com/exif/1.0/",
      "aux": "http://ns.adobe.com/exif/1.0/aux/", "xmpMM": "http://ns.adobe.com/xap/1.0/mm/", "my": "http://example.org/my/1.0/",
      "Iptc4xmpExt": "http://iptc.org/std/Iptc4xmpExt/2008-02-29/", "Iptc4xmpCore": "http://iptc.org/std/Iptc4xmpCore/1.0/xmlns/",
      "MicrosoftPhoto": "http://ns.microsoft.com/photo/1.0/"}


def bag(name, *items, kind="Bag"):
    return f"<{name}><rdf:{kind}>" + "".join(f"<rdf:li>{i}</rdf:li>" for i in items) + f"</rdf:{kind}></{name}>"


def alt(name, **texts):
    return f"<{name}><rdf:Alt>" + "".join(
        f'<rdf:li xml:lang="{k.replace("_", "-")}">{v}</rdf:li>' for k, v in texts.items()) + f"</rdf:Alt></{name}>"


def xmp(attributes="", inside=""):
    spaces = " ".join(f'xmlns:{k}="{v}"' for k, v in NS.items())
    return ('<?xpacket begin="\ufeff" id="W5M0MpCehiHzreSzNTczkc9d"?><x:xmpmeta xmlns:x="adobe:ns:meta/"><rdf:RDF '
            f'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#"><rdf:Description rdf:about="" {spaces} {attributes}>'
            f'{inside}</rdf:Description></rdf:RDF></x:xmpmeta><?xpacket end="w"?>').encode()


#: a JPEG that went through Lightroom
LIGHTROOM = xmp(
    'crs:Saturation="+12" crs:HasCrop="True" crs:CropTop="0.1" xmp:Rating="4" xmp:Label="Red" xmp:CreatorTool="Lightroom" '
    'xmp:CreateDate="2020-01-01T00:00:00" tiff:Orientation="8" exif:ColorSpace="1" photoshop:City="伊豆沼" '
    'photoshop:ICCProfile="sRGB" photoshop:DateCreated="2020-01-01" xmpMM:DocumentID="xmp.did:1" aux:Lens="17-55" my:Film="Tri-X"',
    bag("dc:subject", "leica", "東京駅") + alt("dc:title", x_default="駅", pt_BR="estação") + bag("dc:creator", "A", "B", kind="Seq")
    + alt("dc:rights", x_default="(c) A") + bag("lr:hierarchicalSubject", "place|東京") + bag("dc:relation", "jxlphoto-depth:16")
    + "<dc:format>image/jpeg</dc:format>"
    '<Iptc4xmpExt:LocationShown><rdf:Bag><rdf:li rdf:parseType="Resource"><Iptc4xmpExt:City>Tokyo</Iptc4xmpExt:City>'
    "</rdf:li></rdf:Bag></Iptc4xmpExt:LocationShown>").replace(b"x_default", b"x-default")
COMES = {"XMP-dc:Subject": ["leica", "東京駅"], "XMP-dc:Title": "駅", "XMP-dc:Title-pt-BR": "estação", "XMP-dc:Creator": ["A", "B"],
         "XMP-dc:Rights": "(c) A", "XMP-lr:HierarchicalSubject": ["place|東京"], "XMP-xmp:Rating": 4, "XMP-xmp:Label": "Red",
         "XMP-photoshop:City": "伊豆沼", "XMP-iptcExt:LocationShown": [{"City": "Tokyo"}]}


def iptc(*datasets, utf8=False, times=()):
    """An IPTC block: (record 2 dataset, text) pairs; UTF-8 with its mark, or Latin."""
    out = b"\x1c\x01\x5a\x00\x03\x1b%G" if utf8 else b""
    for number, text in [*datasets, *times]:
        raw = text.encode("utf-8" if utf8 else "latin-1")
        out += b"\x1c\x02" + struct.pack(">BH", number, len(raw)) + raw
    return out


def irb(*resources):
    return b"".join(b"8BIM" + struct.pack(">HHI", rid, 0, len(d)) + d + b"\0" * (len(d) % 2) for rid, d in resources)


KEYWORD, CITY, CAPTION, COPYRIGHT, BYLINE, DAY, CLOCK, HEADLINE = 25, 90, 120, 116, 80, 55, 60, 105


def pair(tmp_path, its_xmp=None, its_iptc=None, own_xmp=None, own_iptc=None, own_irb=None, source=FUJI, ifd0=HYPER, **more):
    after = b"" if its_xmp is None else g.segment(0xE1, b"http://ns.adobe.com/xap/1.0/\0" + its_xmp)
    after += b"" if its_iptc is None else g.segment(0xED, b"Photoshop 3.0\0" + irb((0x0404, its_iptc)))
    blocks = [(c, "RAW", (t, len(v), v)) for c, t, v in ((700, 1, own_xmp), (33723, 7, own_iptc), (34377, 1, own_irb)) if v]
    p = Pair(tmp_path, ifd0=list(ifd0) + blocks, **more)
    p.source.write_bytes(g.jpeg_bytes(g.block(**source) if source else None, after=after))
    return p


def says(p):
    out = json.loads(tw.exiftool(["-j", "-n", "-struct", "-G1", "-a", "-XMP:all", "-IPTC:all", str(p.tiff)]))[0]
    return {k: v for k, v in out.items() if k not in ("SourceFile", "XMP-x:XMPToolkit") and "RecordVersion" not in k}


def block(p, code):
    tag = tr.read_structure(str(p.tiff)).pages[0].tags.get(code)
    return tag and tag.value


# --- a source without XMP, or with one that brings nothing ------------------------------------------------------

OWN = xmp('crs:Saturation="-7" crs:HealVersion="2" xmp:Rating="5" xmp:Label="own"', bag("dc:subject", "own"))


@pytest.mark.parametrize("packet", [
    None, xmp('xmp:Rating="0" xmp:CreatorTool="NIKON Z 8 Ver.03.10" xmp:CreateDate="2026-06-21T17:18:16.20"'),
    xmp('xmp:Rating="0" xmp:Label="" photoshop:City="  "', bag("dc:subject"))])
def test_a_cameras_packet_brings_nothing(tmp_path, monkeypatch, capsys, packet):
    """Point 1 of the second opinion: a Nikon's own XMP says rating 0, and it replaced the owner's 4 stars. The TIFF's
    blocks stay byte for byte, a TIFF without XMP gets none, and the line is a plain OK. The TIFF's are not even read."""
    dates = [(36867, "A", SHOT), (36868, "A", SHOT)]        # (a date that changes is looked up in the TIFF's XMP)
    p = pair(tmp_path, packet, own_xmp=OWN, own_iptc=iptc((CITY, "Izu\xe9")), exif=dates)
    reads = []
    real = tw.block_reading
    monkeypatch.setattr(tw, "block_reading", lambda path, packet=b"": reads.append(str(path)) or real(path, packet))
    monkeypatch.chdir(tmp_path)
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode"]) == 0
    assert f"] {OK}\n" in capsys.readouterr().out
    assert (block(p, 700), block(p, 33723)) == (OWN, iptc((CITY, "Izu\xe9")))
    assert reads == ([] if packet is None else [str(p.source)])
    q = pair(tmp_path, packet, folder="bare")
    assert q.run() == OK and block(q, 700) is None and block(q, 33723) is None


@pytest.mark.parametrize("folder", ["plain", "50%off 伊豆沼 [x]"])
def test_what_comes_of_a_lightroom_jpeg(tmp_path, folder):
    """The owner's decision 2. v3.4.0 brought crop and develop settings too, `Saturation` even into another group."""
    p = pair(tmp_path, LIGHTROOM, folder=folder)
    note = "[XMP left out: aux, crs, exif, my, tiff, xmpMM]"
    dry = p.run("--dry-run")
    assert dry == f"DRY (EXIF) | _DSF1.tif <= _DSF1.jpg {note}"
    assert p.run() == f"{OK} {note}"
    assert says(p) == COMES
    first = p.tiff.read_bytes()
    assert p.run() == OK, "an equal second run says nothing"
    assert p.tiff.read_bytes() == first


def test_the_tiffs_other_xmp_stays_beside_it(tmp_path):
    p = pair(tmp_path, LIGHTROOM, own_xmp=xmp('crs:Saturation="-7" my:Film="Portra" xmpMM:DocumentID="mine"',
                                              alt("dc:description", x_default="mine")))
    p.run()
    assert says(p) == {**COMES, "XMP-crs:Saturation": -7, "XMP-my:Film": "Portra", "XMP-xmpMM:DocumentID": "mine",
                       "XMP-dc:Description": "mine"}


# --- both have it ----------------------------------------------------------------------------------------------

@pytest.mark.parametrize("mine,its,wanted,kept", [
    ('photoshop:City="Izu"', 'photoshop:City="Tokyo"', {"XMP-photoshop:City": "Izu"}, "place names"),
    ('photoshop:Credit="Izu"', 'photoshop:Credit="Tokyo"', {"XMP-photoshop:Credit": "Izu"}, "XMP-photoshop:Credit"),
    ('photoshop:City="Izu"', 'photoshop:City="Izu"', {"XMP-photoshop:City": "Izu"}, None),
    ('photoshop:City=" "', 'photoshop:City="Tokyo"', {"XMP-photoshop:City": "Tokyo"}, None),
    ('xmp:Rating="5"', 'xmp:Rating="3"', {"XMP-xmp:Rating": 5}, "Rating"),
    ('xmp:Rating="0"', 'xmp:Rating="3"', {"XMP-xmp:Rating": 3}, None),
    ('xmp:Rating="5"', 'xmp:Rating="0"', {"XMP-xmp:Rating": 5}, None),
    ('xmp:Rating="4"', 'xmp:Rating="5" MicrosoftPhoto:Rating="99"', {"XMP-xmp:Rating": 4}, "Rating"),
    ('xmp:Rating="4"', 'xmp:Rating="4" MicrosoftPhoto:Rating="75"', {"XMP-xmp:Rating": 4, "XMP-microsoft:RatingPercent": 75}, None),
    ('xmp:Label="own"', 'xmp:Label="Red"', {"XMP-xmp:Label": "own"}, "XMP-xmp:Label")])
def test_a_property_of_the_tiff_stays_and_is_named(tmp_path, mine, its, wanted, kept):
    p = pair(tmp_path, xmp(its), own_xmp=xmp(mine))
    line = f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [kept the TIFF's own {kept}]" if kept else OK
    for _turn in range(2):
        assert p.run() == line
        assert says(p) == wanted
    assert p.run("--dry-run") == line.replace("EXIF copied", "dry run: EXIF").replace("OK |", "DRY (EXIF) |")


@pytest.mark.parametrize("mine,its,wanted", [
    (("own", "leica"), ("leica", "東京駅"), ["own", "leica", "東京駅"]), (("a", "b", "c"), ("c", "a"), ["a", "b", "c"]),
    (("own",), ("own",), ["own"]), ((), ("a", "b"), ["a", "b"]), (("a", "b"), ("c",), ["a", "b", "c"])])
@pytest.mark.parametrize("folder", ["plain", "50%off"])
def test_keywords_are_joined(tmp_path, mine, its, wanted, folder):
    """The TIFF's, in their order, then those it lacks; the keyword `own` went in the planner's own measurement."""
    p = pair(tmp_path, xmp("", bag("dc:subject", *its)), iptc(*((KEYWORD, k) for k in its), utf8=True), folder=folder,
             own_xmp=xmp("", bag("dc:subject", *mine)) if mine else None,
             own_iptc=iptc(*((KEYWORD, k) for k in mine)) if mine else None)
    for _turn in range(2):
        assert p.run() == OK
        got = says(p)
        assert tw._as_list(got["XMP-dc:Subject"]) == wanted and tw._as_list(got["IPTC:Keywords"]) == wanted


def test_a_text_in_another_language_does_not_come_beside_the_tiffs(tmp_path):
    p = pair(tmp_path, xmp("", alt("dc:title", x_default="station", pt_BR="estação")),
             own_xmp=xmp("", alt("dc:title", x_default="駅")))
    assert "[kept the TIFF's own XMP-dc:Title, XMP-dc:Title-pt-BR]" in p.run()
    assert says(p) == {"XMP-dc:Title": "駅"}


# --- Copyright, Artist, ImageDescription: once for the three places (decision 8) ------------------------------------

STATEMENTS = [("Copyright", 33432, "XMP-dc:Rights", lambda t: alt("dc:rights", x_default=t), COPYRIGHT, "IPTC:CopyrightNotice"),
              ("Artist", 315, "XMP-dc:Creator", lambda t: bag("dc:creator", t, kind="Seq"), BYLINE, "IPTC:By-line"),
              ("ImageDescription", 270, "XMP-dc:Description", lambda t: alt("dc:description", x_default=t), CAPTION,
               "IPTC:Caption-Abstract")]


@pytest.mark.parametrize("name,code,key,packet,dataset,ikey", STATEMENTS)
@pytest.mark.parametrize("where", ["EXIF", "XMP", "IPTC", "nowhere"])
@pytest.mark.parametrize("its", ["mine", "another"])
def test_a_statement_is_one_in_three_places(tmp_path, name, code, key, packet, dataset, ikey, where, its):
    """A TIFF that says "(c) A" in one of them never gets "(c) B" in another; the same text fills the other two."""
    source = also(FUJI, ifd0=[(code, "A", its)])
    base = [e for e in HYPER if e[0] != code]
    p = pair(tmp_path, xmp("", packet(its)), iptc((dataset, its)), source=source,
             ifd0=base + ([(code, "A", "mine")] if where == "EXIF" else []),
             own_xmp=xmp('crs:Saturation="1"', packet("mine") if where == "XMP" else ""),
             own_iptc=iptc((dataset, "mine")) if where == "IPTC" else None)
    line, got = p.run(), says(p)
    texts = {"EXIF": p.value("IFD0", code) or None, "XMP": got.get(key), "IPTC": got.get(ikey)}
    texts["XMP"] = texts["XMP"][0] if isinstance(texts["XMP"], list) else texts["XMP"]
    if where == "nowhere" or its == "mine":
        assert line == OK and set(texts.values()) == {its}, (line, texts)
    else:
        assert line == f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [kept the TIFF's own {name}]"
        assert {k: v for k, v in texts.items() if v} == {where: "mine"}
    assert p.run() == line and says(p) == got


def test_a_nikons_copyright_beside_the_one_in_the_tiffs_xmp(tmp_path):
    """The camera writes the owner's name into the EXIF alone; the TIFF has another one in its XMP alone."""
    p = pair(tmp_path, source=also(FUJI, ifd0=[(33432, "A", "from the camera"), (18246, "S", 3)]),
             own_xmp=xmp('xmp:Rating="5"', alt("dc:rights", x_default="(c) me")))
    assert p.run() == "WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [kept the TIFF's own Copyright, Rating]"
    assert p.value("IFD0", 33432) == "" and p.value("IFD0", 18246) is None


# --- IPTC -------------------------------------------------------------------------------------------------------------

def test_iptc_comes_by_name_and_the_tiffs_own_stays(tmp_path):
    p = pair(tmp_path, None, iptc((CITY, "伊豆沼"), (HEADLINE, "another"), (KEYWORD, "東京駅"), utf8=True),
             own_iptc=iptc((HEADLINE, "Caf\xe9"), (KEYWORD, "Izu\xe9"), (CLOCK, "101112")))
    assert p.run() == "WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [kept the TIFF's own IPTC:Headline]"
    got = says(p)
    assert got == {"IPTC:CodedCharacterSet": "\x1b%G", "IPTC:City": "伊豆沼", "IPTC:Headline": "Café",
                   "IPTC:Keywords": ["Izué", "東京駅"], "IPTC:TimeCreated": "10:11:12"}


def test_a_long_value_of_the_tiffs_own_iptc_is_never_cut(tmp_path):
    """Documented until 3.4.0: exiftool cuts it when it writes the block anew, exit 0. Now the JPEG's IPTC stays out, its
    XMP and its EXIF come."""
    own = iptc((KEYWORD, "k" * 80), (HEADLINE, "x"))
    p = pair(tmp_path, xmp('xmp:Label="Red"'), iptc((CITY, "Tokyo")), own_iptc=own)
    for _turn in range(2):
        assert p.run() == ("WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [IPTC not copied: exiftool would change the TIFF's own "
                           "IPTC:Keywords]")
        assert block(p, 33723) == own and p.value("ExifIFD", 34855) == 100
        assert says(p)["XMP-xmp:Label"] == "Red" and "IPTC:City" not in says(p)
    q = pair(tmp_path, own_iptc=iptc((KEYWORD, "k" * 80)), folder="a camera's JPEG")
    assert q.run() == OK and block(q, 33723) == iptc((KEYWORD, "k" * 80))


@pytest.mark.parametrize("mine,its", [(None, "BR"), ("BR", None), ("BR", "BR"), ("BRA", "BRA")])
def test_a_country_code_of_two_letters(tmp_path, mine, its):
    """A real JPEG has `BR`; exiftool writes `BR ` (three letters), in the TIFF's own block too: the same code."""
    p = pair(tmp_path, None, iptc((HEADLINE, "Izu"), *([(100, its)] if its else [])), own_iptc=iptc((100, mine)) if mine else None)
    assert p.run() == p.run() == OK
    assert says(p)["IPTC:Country-PrimaryLocationCode"].strip() == (mine or its) and says(p)["IPTC:Headline"] == "Izu"


def test_an_iptc_time_without_a_zone_is_not_given_one(tmp_path):
    """exiftool would write the zone of this computer into it: named, in the dry run too."""
    p = pair(tmp_path, None, iptc((DAY, "20250309"), (CLOCK, "101207"), (CITY, "Izu")))
    said = "[not copied as it is in the JPEG: IPTC:TimeCreated]"
    assert p.run("--dry-run") == f"WARN (dry run: EXIF) | _DSF1.tif <= _DSF1.jpg {said}"
    assert p.run() == f"WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg {said}"
    assert says(p) == {"IPTC:DateCreated": "2025:03:09", "IPTC:City": "Izu"}
    q = pair(tmp_path, None, iptc((DAY, "20250309"), (CLOCK, "101207+0900")), folder="zone")
    assert q.run() == OK and says(q) == {"IPTC:DateCreated": "2025:03:09", "IPTC:TimeCreated": "10:12:07+09:00"}


def test_an_iptc_date_and_its_time_are_one_moment(tmp_path):
    p = pair(tmp_path, None, iptc((DAY, "20250309"), (CLOCK, "101207+0900")), own_iptc=iptc((CLOCK, "235959")))
    assert "[kept the TIFF's own IPTC:DateCreated" in p.run()
    assert says(p) == {"IPTC:TimeCreated": "23:59:59"}


def test_the_photoshop_block_keeps_its_other_resources(tmp_path):
    """exiftool writes the IPTC inside it and its digest anew; everything else is the same bytes."""
    own = irb((0x03ED, b"\0\1\2\3" * 4), (0x040F, b"the profile"), (0x0425, b"d" * 16))
    p = pair(tmp_path, None, iptc((CITY, "Izu")), own_iptc=iptc((HEADLINE, "x")), own_irb=own)
    assert p.run() == OK
    kept = [r for r in tr.photoshop_resources(block(p, 34377)) if r[0] != 0x0425]
    assert kept == [r for r in tr.photoshop_resources(own) if r[0] != 0x0425]
    assert says(p) == {"IPTC:City": "Izu", "IPTC:Headline": "x"}
    assert tw.same_photoshop_block(own, own) and not tw.same_photoshop_block(own, None)
    assert not tw.same_photoshop_block(own, irb((0x03ED, b"\0\1\2\4" * 4), (0x040F, b"the profile")))
    assert not tw.same_photoshop_block(own, b"no such block")


# --- blocks that are not sound, or cannot be read ----------------------------------------------------------------------

@pytest.mark.parametrize("damage", ["no XMP", "twice"])
def test_nothing_is_written_into_an_xmp_that_is_not_sound(tmp_path, damage):
    """exiftool reads a part of it, or "no tags", exit 0 (ET-07), and writes a new packet over it; with a property
    twice it writes nothing. The EXIF comes, the TIFF's packet stays, and the line says why."""
    own = {"no XMP": b"the owner's own notes", "twice": xmp("", "<xmp:Rating>3</xmp:Rating><xmp:Rating>4</xmp:Rating>")}[damage]
    p = pair(tmp_path, LIGHTROOM, own_xmp=own)
    dry = p.run("--dry-run")
    line = p.run()
    assert line.startswith("WARN (EXIF copied) |") and "[XMP not copied, the TIFF's is not sound: " in line, line
    assert dry.split(" [", 1)[1] == line.split(" [", 1)[1]
    assert block(p, 700) == own and p.value("ExifIFD", 34855) == 100


def test_an_xmp_without_a_property_is_sound(tmp_path):
    p = pair(tmp_path, xmp('xmp:Rating="3"'), own_xmp=xmp())
    assert p.run() == OK and says(p) == {"XMP-xmp:Rating": 3}


def test_a_damaged_xmp_of_the_source_is_not_copied(tmp_path):
    p = pair(tmp_path, LIGHTROOM[:-90])
    line = p.run()
    assert "[XMP not copied, the source's is not sound: XMP format error" in line and line.startswith("WARN")
    assert block(p, 700) is None and p.value("ExifIFD", 34855) == 100


def test_a_property_the_source_holds_twice(tmp_path):
    """Two real JPEGs have one, one of them among the camera data nobody copies: only a property of the list is named,
    and the others come."""
    p = pair(tmp_path, xmp('xmp:Label="Red"', "<exif:Make>a</exif:Make><exif:Make>b</exif:Make>"))
    assert p.run() == f"{OK} [XMP left out: exif]" and says(p) == {"XMP-xmp:Label": "Red"}
    q = pair(tmp_path, xmp('xmp:Label="Red"', "<xmp:Rating>3</xmp:Rating><xmp:Rating>4</xmp:Rating>"), folder="listed")
    assert q.run() == "WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [not copied as it is in the JPEG: XMP-xmp:Rating]"
    assert says(q) == {"XMP-xmp:Label": "Red"}


@pytest.mark.parametrize("which", ["source", "tiff"])
def test_blocks_that_cannot_be_read_are_not_none(tmp_path, monkeypatch, capsys, which):
    """exiftool refuses one of the two and says so: nothing of the XMP comes, and no Copyright beside what nobody could
    read. (One that ends without a word is an ERROR: test_blocks_whose_reading_was_cut_off_are_not_left_out.)"""
    p = pair(tmp_path, xmp('xmp:Label="Red"'), own_xmp=OWN, source=also(FUJI, ifd0=[(33432, "A", "from the camera")]))
    real = tw.block_reading

    def fails(path, packet=b""):
        if str(path) == str(p.source if which == "source" else p.tiff):
            raise tw.ToolError("exiftool exit 1", "Error: Bad format", 1)
        return real(path, packet)
    monkeypatch.setattr(tw, "block_reading", fails)
    monkeypatch.chdir(tmp_path)
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode"]) == 0
    out = capsys.readouterr().out
    name = "_DSF1.jpg" if which == "source" else "_DSF1.tif"
    assert f"[the XMP and IPTC of {name} cannot be read, none is copied]" in out and "] WARN (EXIF copied) |" in out, out
    assert block(p, 700) == OWN
    after = tr.exif_directories(p.tiff)
    assert tw._exif_text(after.entries["IFD0", 33432]) == ("" if which == "tiff" else "from the camera")
    assert ("kept the TIFF's own Copyright" in out) == (which == "tiff")


def test_a_written_file_whose_blocks_cannot_be_read_back_does_not_land(tmp_path, monkeypatch, capsys):
    """Another one does, without them."""
    p = pair(tmp_path, LIGHTROOM)
    real = tw.block_reading

    def fails(path, packet=b""):
        if tw.is_leftover_name(str(path).rsplit("\\", 1)[-1]):
            raise ValueError("no answer")
        return real(path, packet)
    monkeypatch.setattr(tw, "block_reading", fails)
    monkeypatch.chdir(tmp_path)
    assert cx.main(["--input-dir", str(p.dir), "--no-safe-mode"]) == 0
    assert "] WARN (EXIF copied) | _DSF1.tif <= _DSF1.jpg [XMP not copied: its XMP and IPTC cannot be read back" in capsys.readouterr().out
    assert block(p, 700) is None and tr.exif_directories(p.tiff).entries["ExifIFD", 34855].value == b"\x64\x00"
    assert sorted(x.name for x in p.dir.iterdir()) == ["_DSF1.jpg", "_DSF1.tif"]


def test_a_second_exif_block_and_an_xmp(tmp_path):
    """The EXIF comes from the first block alone, the XMP from the JPEG itself, by a `%` in the path too."""
    for folder in ("plain", "50%off"):
        p = pair(tmp_path, xmp('xmp:Label="Red"'), folder=folder)
        data = p.source.read_bytes()
        n = struct.unpack(">H", data[4:6])[0]
        other = g.segment(0xE1, b"Exif\0\0" + g.block(exif=[(34855, "S", 6400)]))
        p.source.write_bytes(data[:4 + n] + other + data[4 + n:])
        assert "[not read in the JPEG, not copied: a second EXIF block that differs]" in p.run()
        assert p.value("ExifIFD", 34855) == 100 and says(p) == {"XMP-xmp:Label": "Red"}
        assert sorted(x.name for x in p.dir.iterdir()) == ["_DSF1.jpg", "_DSF1.tif"]


# --- one change for each thing block_copy_diff claims to see -------------------------------------------------------------

def reading(**values):
    return tw.BlockReading({k.replace("__", ":").replace("_", "-"): v for k, v in values.items()})


@pytest.mark.parametrize("change,want", [
    ({}, ([], [], [])),
    ({"XMP-dc:Title": "other"}, (["XMP-dc:Title"], [], [])), ({"XMP-dc:Title": None}, (["XMP-dc:Title"], [], [])),
    ({"XMP-dc:Subject": ["own", "a"]}, (["XMP-dc:Subject"], [], [])),
    ({"XMP-dc:Subject": ["a", "b"]}, (["XMP-dc:Subject"], ["XMP-dc:Subject"], [])),
    ({"XMP-crs:Saturation": 1}, ([], ["XMP-crs:Saturation"], [])), ({"XMP-crs:Saturation": None}, ([], ["XMP-crs:Saturation"], [])),
    ({"XMP-my:List": ["x"]}, ([], ["XMP-my:List"], [])), ({"XMP-my:Struct": {"A": 1}}, ([], ["XMP-my:Struct"], [])),
    ({"XMP-my:Empty": None}, ([], [], [])), ({"IPTC:Headline": "cut"}, ([], ["IPTC:Headline"], [])),
    ({"IPTC:Headline": "whole "}, ([], [], [])), ({"XMP-my:Struct": {"A": 1, "B": 3}}, ([], ["XMP-my:Struct"], [])),
    ({"IPTC:TimeCreated": "10:11:12+09:00"}, ([], ["IPTC:TimeCreated"], [])), ({"IPTC2:City": None}, ([], ["IPTC2:City"], [])),
    ({"Photoshop:XResolution": 72}, ([], ["Photoshop:XResolution"], [])),
    ({"XMP-exif:Flash": {}}, ([], [], ["XMP-exif:Flash"])), ({"IPTC:Urgency": 5}, ([], [], ["IPTC:Urgency"])),
    ({"XMP-x:XMPToolkit": "exiftool", "IPTC:ApplicationRecordVersion": 4, "Photoshop:IPTCDigest": "x"}, ([], [], []))])
def test_one_change_of_the_blocks_is_seen(change, want):
    own = {"XMP-crs:Saturation": -7, "XMP-dc:Subject": ["own"], "XMP-my:List": ["x", "y"], "XMP-my:Struct": {"A": 1, "B": 2},
           "XMP-my:Empty": [], "IPTC:Headline": "whole", "IPTC:TimeCreated": "10:11:12", "IPTC2:City": "Izu", "Photoshop:XResolution": 300}
    source = tw.BlockReading({"XMP-dc:Title": "t", "XMP-dc:Subject": ["a", "b"]})
    plan = tw.block_copy_plan(source, tw.BlockReading(own), {})
    good = {**own, "XMP-dc:Title": "t", "XMP-dc:Subject": ["own", "a", "b"]}
    after = {k: v for k, v in {**good, **change}.items() if v is not None}
    assert tw.block_copy_diff(plan, tw.BlockReading(own), tw.BlockReading(after)) == want
    if not change:
        broken = tw.block_copy_diff(plan, tw.BlockReading(own), tw.BlockReading(after, "XMP format error"))
        assert broken == ([], ["XMP (XMP format error)"], [])


def test_exiftool_knows_every_group_and_name_of_the_list():
    for group, names in tw.XMP_COPY.items():
        listed = set(tw.exiftool(["-list", f"-XMP-{group}:All"]).split())
        assert len(listed) > 5, group
        assert names <= listed, (group, names - listed)
    for key in tw.COPY_KEYWORDS | {k for keys in tw.COPY_STATEMENTS.values() for k in keys[1:]}:
        group, tag = key.split(":")
        assert tag in tw.exiftool(["-list", f"-{group}:All"]).split(), key


def test_with_output_dir_and_the_zip(tmp_path):
    """The other routes carry the same."""
    if shutil.which("magick") is None:
        pytest.skip("magick missing")
    p = pair(tmp_path, LIGHTROOM, own_xmp=xmp('my:Film="Portra"'))
    out = tmp_path / "out"
    p.run("--output-dir", out, "--compress-zip")
    assert p.tiff.read_bytes() == p.bytes_before
    p.tiff = out / "_DSF1.tif"
    assert says(p) == {**COMES, "XMP-my:Film": "Portra"}
    p.after = tr.exif_directories(p.tiff)
    assert p.value("ExifIFD", 36867) == SHOT and p.value("IFD0", 259) == 8
