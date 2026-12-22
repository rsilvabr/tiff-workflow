r"""Move the files of every OLD_PADDED or OLD_TIFFs folder to a backup drive, keeping the tree.

The two backup folders this toolkit writes: OLD_PADDED (originals of the padded 16-bit ->
8-bit conversion) and OLD_TIFFs (originals kept by compress_tiff_zip modes 0/9).

    python move_old_backups.py --folder OLD_PADDED        # dry run: lists what would move
    python move_old_backups.py --folder OLD_PADDED --go   # copy, verify (SHA-256), delete the source
    python move_old_backups.py --folder OLD_TIFFs --roots 2010-2026 --go

G:\\2019\\Shoot\\NORITSU\\OLD_PADDED\\a.tif -> H:\\OLD_PADDED_BKP\\2019\\Shoot\\NORITSU\\OLD_PADDED\\a.tif
(--dest defaults to DEFAULT_DESTS[--folder]). Called move_old_padded.py until round 25.
The defaults of --source, --roots and --dest are the drives of ONE computer: give your own.

A source is deleted only after its copy on the backup drive reads back byte-identical.
An existing destination with different content is never overwritten: the file is skipped
and reported; one that cannot be looked at (its rights, a drive that dropped) is FAILED, and
the source stays (audit round 63). A --source that is not there is an error, exit 1; a folder
of --roots that is not there is passed over. Long paths, Japanese names and brackets are handled (\\\\?\\ paths).

Audit round 41: a --dest that is the source, is inside it or contains it (read through
junctions and `subst` letters) is refused with exit 2 before anything is touched, and before
every delete the destination is compared with the source as a FILE (os.path.samefile: a share
onto the same disk, a hard link): a backup is never "already on the backup" as itself. A
read-only backup is moved too, and its copy on the backup drive keeps the attribute.
--dest must be a drive of this computer: on a network one, also by its mapped letter, every file
is FAILED and stays where it was (round 41's m3).

A backup whose ORIGINAL PLACE IS EMPTY is never moved (audit round 25): it is not a spare
copy but the only one. compress_tiff_zip modes 0/9 move every original of a folder to
OLD_TIFFs before writing its compressed copy; a run killed in between left 365 originals
there with nothing in their place, and on 2026-10-17 this script moved them to H:\ as if
they were leftovers. "Its place" is the parent folder of OLD_*: the same name, the other
TIFF extension (.tif/.tiff), and the base name of a renamed backup (name_v2.tif from the
padded conversion, name_20260803_081300.tif from compress). Put an OLD_TIFFs one back with
`python convert_tiff.py compress --mode 9 --input-dir <folder> --restore-stranded` (it moves
them back, then compresses the folder as mode 9 does; add --dry-run to see first) or with the
wizard's Restore OLD_TIFFs; an OLD_PADDED one by hand -- move it back into the folder above
OLD_PADDED (neither knows OLD_PADDED).

Audit round 28: a name counts as RENAMED only in the folder whose writer makes that rename
(_vN in OLD_PADDED, the date stamp in OLD_TIFFs) and only when the backup it collided with,
<base>.tif/.tiff, is in the same folder -- the only case in which either writer renames.
Otherwise the suffix is part of the photo's own name: OLD_TIFFs\portrait_v2.tif, or
IMG_20190815_143000.tif from a phone, with nothing in its place but an unrelated
portrait.tif / IMG.tif next to it, was moved off the disk as a spare copy.

Audit round 34: that rule is the toolkit's own (tiff_workflow/common.py: STAMPED_BACKUP_RE,
PADDED_RENAMED_RE, backup_base_stem, backup_counterparts), imported from the installation --
the folder of this script (the owner's _LOCAL keeps it next to tiff_workflow/), else the folder
above it (the repo's tools/). A sidecar (not a TIFF) has only its own name. And a base backup
goes only with its renamed siblings: the renamed ones move first, and a base is moved only
when no renamed sibling of it is left in its folder (a sibling skipped or failed keeps its base:
without the base next to it, the renamed one would read as a photo of its own name, stranded).
"""
import argparse
import hashlib
import io
import os
import sys
import time
from pathlib import Path
from typing import Any


def _find_installation():
    """The folder that holds tiff_workflow/common.py: this script's own, then the one above."""
    here = Path(__file__).resolve().parent
    for folder in (here, here.parent):
        if (folder / "tiff_workflow" / "common.py").is_file():
            return folder
    return None


_INSTALL = _find_installation()
tw: Any = None          # tiff_workflow.common, or None: main() then says so and exits 2
if _INSTALL is not None:
    if str(_INSTALL) not in sys.path:
        sys.path.insert(0, str(_INSTALL))
    from tiff_workflow import common as tw

DEFAULT_SOURCE = "G:\\"
DEFAULT_ROOTS = [f"{y}" for y in range(2015, 2024)]   # folders below the source drive
# Backup folder name -> default destination on the backup drive
DEFAULT_DESTS = {
    "OLD_PADDED": "H:\\OLD_PADDED_BKP",
    "OLD_TIFFs": "H:\\OLD_TIFFS_BCK",
}
TIFF_EXTS = (".tif", ".tiff")


def _renamed_re(backup: Path):
    """The rename the writer of this backup's folder makes (the module docstring), or None:
    name_v2 in OLD_PADDED (padded conversion), name_20260803_081300[_1] in OLD_TIFFs (compress
    modes 0/9)."""
    return {"OLD_PADDED": tw.PADDED_RENAMED_RE,
            "OLD_TIFFS": tw.STAMPED_BACKUP_RE}.get(backup.parent.name.upper())


def _renamed_base(backup: Path):
    """The base name a renamed backup was made from, or None (see the module docstring:
    the folder's own rename, and only next to the backup it collided with)."""
    rx = _renamed_re(backup)
    if rx is None or backup.suffix.lower() not in TIFF_EXTS:
        return None
    return tw.backup_base_stem(str(backup.parent), backup.stem, rx)


def renamed_sibling(backup: Path):
    """A renamed backup of `backup`'s stem still in its folder (read on the disk now), or None:
    while one is there, `backup` is its base and stays (audit round 34)."""
    rx = _renamed_re(backup)
    if rx is None or backup.suffix.lower() not in TIFF_EXTS:
        return None
    try:
        names = sorted(os.listdir(_long(backup.parent)), key=str.lower)
    except OSError:
        return None
    for name in names:
        stem, ext = os.path.splitext(name)
        m = rx.match(stem)
        if m and ext.lower() in TIFF_EXTS and m.group("base").lower() == backup.stem.lower() \
                and os.path.isfile(_long(backup.parent / name)):
            return name
    return None


def _long(p: Path) -> str:
    s = str(p.resolve()) if not str(p).startswith("\\\\?\\") else str(p)
    return s if s.startswith("\\\\?\\") else "\\\\?\\" + s


def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(_long(path), "rb") as f:
        for chunk in iter(lambda: f.read(8 * 2**20), b""):
            h.update(chunk)
    return h.hexdigest()


def _fmt(seconds: float) -> str:
    s = int(seconds)
    return f"{s}s" if s < 60 else (f"{s // 60}m" if s < 3600 else f"{s // 3600}h{(s % 3600) // 60:02d}m")


def counterparts(backup: Path):
    """Where the file this backup was made from lives (or lived): the folder above OLD_*
    (tw.backup_counterparts; a sidecar: its own name only)."""
    rx = _renamed_re(backup)
    if rx is None or backup.suffix.lower() not in TIFF_EXTS:
        return [backup.parent.parent / backup.name]
    return [Path(c) for c in tw.backup_counterparts(str(backup), rx)]


def place_is_empty(backup: Path) -> bool:
    """True when no FILE is where the backup came from: a folder of the photo's name is not the
    photo (it used to count as "in place", and the backup -- the only copy -- went to the archive
    disk; review of v3.1), the module common's rule too."""
    return not any(os.path.isfile(_long(c)) for c in counterparts(backup))


def _plain(path: str) -> str:
    """`path` without the `\\\\?\\` prefix: with it, the comparison below took the same drive for
    another one (audit round 53, round 41's m2)."""
    if path[:8].upper() == "\\\\?\\UNC\\":
        return "\\\\" + path[8:]
    return path[4:] if path.startswith("\\\\?\\") else path


#: What each overlap of --dest and --source would do (round 41's m4: the first text was said of all).
_OVERLAP_WHY = {
    "is": "the backups would be compared with themselves and deleted",
    "is inside": "the next run would find its own copies as backups",
    "contains": "the copies and the photos would share one tree",
}


def _dest_overlaps_source(source: Path, dest: Path):
    """How --dest overlaps --source, read through junctions, links and `subst` letters
    (os.path.realpath): "is", "is inside", "contains" -- or None when they are apart (audit
    round 41, B-1). A share mapped onto the same disk is not seen here: the per-file
    os.path.samefile before every delete is what catches it."""
    s, d = (os.path.normcase(_plain(os.path.realpath(_plain(str(p))))) for p in (source, dest))
    try:
        common = os.path.commonpath([s, d])
    except ValueError:          # another drive
        return None
    if s == d:
        return "is"
    if common == s:
        return "is inside"
    if common == d:
        return "contains"
    return None


def _same_file(src: Path, dst: Path) -> bool:
    """True when `dst` IS `src` under another name (a junction, a `subst` letter, a hard link,
    a share onto the same disk): its "copy" on the backup is the backup itself. A check that
    fails counts as the same file -- the source is kept (audit round 41, B-1)."""
    try:
        return os.path.samefile(_long(src), _long(dst))
    except OSError:
        return True


def is_the_photo(backup: Path) -> bool:
    """True when the "backup" is the photo in its original place under another name: OLD_TIFFs (or
    OLD_PADDED) is a junction to the photo's own folder, or the two are hard links. Its copy on
    the backup drive verifies, and removing it removed the photo from the library (audit round
    51, B4's class). A check that fails counts as the photo: it is kept."""
    return any(_same_file(backup, c) for c in counterparts(backup) if os.path.lexists(_long(c)))


def _remove_source(src: Path) -> None:
    """Delete a backup whose copy on the backup drive was verified: a read-only one too (a scan
    copied from a CD; audit round 41, B-6) -- its attribute is cleared right before the delete
    and set back when the delete fails."""
    path = _long(src)
    try:
        os.remove(path)
    except PermissionError:
        if not tw.is_read_only(path):
            raise
        os.chmod(path, 0o666)
        try:
            os.remove(path)
        except OSError:
            tw.set_read_only(path)
            raise


def find(source: Path, roots, folder: str):
    jobs = []
    for r in roots:
        root = source / r
        if not root.is_dir():
            continue
        for dirpath, _dirnames, filenames in os.walk(root):
            if Path(dirpath).name.upper() != folder.upper():
                continue
            for name in filenames:
                jobs.append(Path(dirpath) / name)
    return sorted(jobs)


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):
        if isinstance(stream, io.TextIOWrapper):
            stream.reconfigure(encoding="utf-8", errors="replace")
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--source", default=DEFAULT_SOURCE)
    ap.add_argument("--roots", default=";".join(DEFAULT_ROOTS),
                    help="';'-separated folders below --source to scan")
    ap.add_argument("--folder", required=True, choices=sorted(DEFAULT_DESTS),
                    help="which backup folders to move")
    ap.add_argument("--dest", default=None,
                    help="backup root (default: DEFAULT_DESTS for --folder)")
    ap.add_argument("--go", action="store_true", help="really move (default: dry run)")
    a = ap.parse_args(argv)
    if tw is None:
        print("ERROR: tiff_workflow/common.py not found next to this script or in the folder "
              "above it: keep this script in the toolkit's installation (or its tools/ folder).")
        return 2
    source = Path(a.source)
    dest = Path(a.dest if a.dest else DEFAULT_DESTS[a.folder])
    overlap = _dest_overlaps_source(source, dest)
    if overlap:
        # audit round 41 (B-1): every backup was "already on the backup (identical)" -- it was
        # itself -- and removed, exit 0.
        print(f"ERROR: --dest {dest} {overlap} --source {source}: {_OVERLAP_WHY[overlap]}. "
              f"Give a folder on the backup drive.")
        return 2
    if tw.presence(str(source)) != "other":
        # "Found 0 file(s)", exit 0, was said of a drive that is not connected (audit round 63)
        print(f"ERROR: --source {source} is not a folder that is there")
        return 1
    roots = []
    for r in (x for x in a.roots.split(";") if x):
        if "-" in r and all(part.isdigit() for part in r.split("-", 1)):
            lo, hi = map(int, r.split("-", 1))
            roots += [str(y) for y in range(lo, hi + 1)]
        else:
            roots.append(r)
    folder = a.folder

    print(f"Searching {folder} folders under {source} ({', '.join(roots)}) ...", flush=True)
    found = find(source, roots, folder)
    only_copies = [j for j in found if place_is_empty(j)]
    photos = [j for j in found if is_the_photo(j)]
    kept = set(only_copies) | set(photos)
    # Renamed copies first: each is re-checked right before its move, and its base backup
    # (moved in the same run) is what makes it a renamed copy.
    jobs = sorted((j for j in found if j not in kept),
                  key=lambda j: (_renamed_base(j) is None, str(j)))
    total_bytes = sum(os.path.getsize(_long(j)) for j in jobs)
    print(f"Found {len(found)} file(s) in {len({j.parent for j in found})} {folder} folder(s); "
          f"{len(jobs)} to move, {total_bytes / 2**30:.1f} GB", flush=True)
    if only_copies:
        print(f"\nKEPT: {len(only_copies)} backup(s) have NOTHING in their original place -- "
              f"each is the only copy of that image and is never moved:")
        for j in only_copies[:40]:
            print(f"  {j}")
        if len(only_copies) > 40:
            print(f"  ... and {len(only_copies) - 40} more")
        if folder.upper() == "OLD_PADDED":
            # --restore-stranded and the wizard's Restore only know OLD_TIFFs (audit round 28).
            print("Put them back first: move each one by hand into the folder above OLD_PADDED.\n")
        else:
            print("Put them back first (python convert_tiff.py compress --mode 9 --input-dir "
                  "<folder> --restore-stranded, the wizard's Restore OLD_TIFFs, or by hand).\n")
    if photos:
        print(f"\nKEPT: {len(photos)} file(s) are the photo itself, not a backup of it -- the "
              f"{folder} folder leads back to the photo's own folder, or the two names are one "
              f"file:")
        for j in photos[:40]:
            print(f"  {j}")
        if len(photos) > 40:
            print(f"  ... and {len(photos) - 40} more")
        print()
    if not a.go:
        for j in jobs[:15]:
            print(f"  {j}  ->  {dest / j.relative_to(source)}")
        if len(jobs) > 15:
            print(f"  ... and {len(jobs) - 15} more")
        print("Dry run: nothing moved. Add --go to move.")
        return 1 if only_copies or photos else 0

    moved = skipped = failed = 0
    done_bytes = 0
    t0 = time.time()
    for i, src in enumerate(jobs, 1):
        rel = src.relative_to(source)
        dst = dest / rel
        size = os.path.getsize(_long(src))
        try:
            # Checked again right before the move: the original may have gone meanwhile.
            sibling = renamed_sibling(src)
            if place_is_empty(src):
                skipped += 1
                status = "KEPT: nothing in its original place any more -- the only copy"
            elif is_the_photo(src):
                skipped += 1
                status = "KEPT: this is the photo itself, not a backup of it"
            elif sibling:
                skipped += 1
                what = "timestamped" if src.parent.name.upper() == "OLD_TIFFS" else "renamed"
                status = f"KEPT (its {what} sibling {sibling} is still here)"
            else:
                # os.path.exists said False of a photo whose attributes may not be read, and the copy
                # replaced it (audit round 63, R3): "cannot be read" is not "nothing there"
                there = tw.presence(_long(dst))
                if there == "unknown":
                    failed += 1
                    status = "FAILED: the place on the backup cannot be looked at -- source kept"
                elif there != "absent":
                    if _same_file(src, dst):
                        skipped += 1
                        status = "SKIPPED: the destination IS this file -- source kept"
                    elif _sha256(dst) == _sha256(src):
                        _remove_source(src)
                        moved += 1
                        status = "already on the backup (identical) -- source removed"
                    else:
                        skipped += 1
                        status = "SKIPPED: a DIFFERENT file with this name is already on the backup"
                else:
                    os.makedirs(_long(dst.parent), exist_ok=True)
                    tmp = dst.with_name(dst.name + ".copying")
                    with open(_long(src), "rb") as fi, open(_long(tmp), "wb") as fo:
                        for chunk in iter(lambda: fi.read(8 * 2**20), b""):
                            fo.write(chunk)
                        fo.flush()
                        os.fsync(fo.fileno())   # on the disk before it is read back
                    st = os.stat(_long(src))
                    os.utime(_long(tmp), ns=(st.st_atime_ns, st.st_mtime_ns))
                    if _sha256(tmp) != _sha256(src):
                        os.remove(_long(tmp))
                        failed += 1
                        status = "FAILED: the copy did not verify -- source kept"
                    else:
                        try:
                            tw.move_file_to_empty(_long(tmp), _long(dst))   # never replaces
                        except OSError:
                            os.remove(_long(tmp))
                            raise
                        if tw.is_read_only(_long(src)):
                            tw.set_read_only(_long(dst))    # the backup as it was
                        if _same_file(src, dst):
                            skipped += 1
                            status = "SKIPPED: the destination IS this file -- source kept"
                        else:
                            _remove_source(src)
                            moved += 1
                            status = "moved"
        except OSError as e:
            failed += 1
            status = f"FAILED: {e} -- source kept"
        done_bytes += size
        spent = time.time() - t0
        left = spent / done_bytes * (total_bytes - done_bytes) if done_bytes else 0
        print(f"  [{i}/{len(jobs)}] {status}  {rel}", flush=True)
        if i % 25 == 0 and i < len(jobs):
            print(f"  {i}/{len(jobs)} -- {done_bytes / 2**30:.1f}/{total_bytes / 2**30:.1f} GB in "
                  f"{_fmt(spent)} -- about {_fmt(left)} left", flush=True)

    # Remove the backup folders that are now empty (only those).
    removed_dirs = 0
    for d in sorted({j.parent for j in jobs}, key=lambda p: len(str(p)), reverse=True):
        try:
            if not os.listdir(_long(d)):
                os.rmdir(_long(d))
                removed_dirs += 1
        except OSError:
            pass
    print(f"\nDone: {moved} moved, {skipped} skipped, {failed} failed, "
          f"{len(only_copies)} kept (only copy) | "
          + (f"{len(photos)} kept (the photo itself) | " if photos else "") +
          f"{removed_dirs} empty {folder} folder(s) removed | {_fmt(time.time() - t0)}")
    return 1 if (skipped or failed or only_copies or photos) else 0


if __name__ == "__main__":
    sys.exit(main())
