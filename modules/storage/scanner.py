"""What each storage area of ReelForge weighs and which files a cleanup would take.

Read-only: it walks folders (never following symlinks or junctions) and reads the
head and tail of same-size files for the duplicate check. It never writes, moves
or deletes anything; routes.py does that, after re-validating every path here.

Areas: the app's temporaries, competitivo, edits, highlights, the Insights Capture
recordings and Claude's scratchpads (measured only, never deletable).
"""
from __future__ import annotations

import fnmatch
import hashlib
import os
import re
import stat
from dataclasses import dataclass, field

DAY = 86400
RECENT_GUARD_S = 15 * 60          # a file touched in the last 15 min is never selected
DUP_MIN_BYTES = 1 << 20           # smaller files are not worth a duplicate check
DUP_CHUNK = 4 << 20               # head and tail hashed for the duplicate check
REPARSE_POINT = 0x400             # FILE_ATTRIBUTE_REPARSE_POINT: junctions and symlinks on Windows

VIDEO_EXT = {".mp4", ".mkv", ".mov", ".webm", ".avi", ".m4v", ".flv"}
TMP_RUN = re.compile(r"\.tmp-", re.I)                     # ".Mapa 1.tmp-<job>", ".transcripcion.tmp-1"
INTERMEDIATE_DIR = re.compile(
    r"^(_render|render_\d+|tramos|_?work|_?tmp|edit_[0-9a-f]{6,}|transcript_[0-9a-f]{6,})$", re.I)
MAIN_VIDEO = re.compile(r"^(mapa \d+|highlights |edit mapa |resumen\.mp4$)", re.I)
CLIP = re.compile(r"^clip_\d+", re.I)
DISCARDED = "_descartados"
EXTRAS = "_extras"

AREAS = ("temp", "competitivo", "edits", "highlights", "recordings", "claude")
AREA_LABELS = {
    "temp": "Temporales de la app",
    "competitivo": "Competitivo",
    "edits": "Edits",
    "highlights": "Highlights",
    "recordings": "Grabaciones de Insights Capture",
    "claude": "Scratchpads de Claude",
}
KIND_LABELS = {
    "temp": "temporales",
    "main_videos": "videos principales",
    "extras": "clips de _extras",
    "meta": "portada, info y transcripción",
    "discarded": "_descartados",
    "tmp_runs": "corridas a medias",
    "intermediates": "renders intermedios",
    "highlights": "highlights",
    "recordings": "grabaciones",
    "other": "otros",
    "claude": "scratchpads",
    "duplicates": "duplicados",
}
# What can be selected per area ("duplicates" works on every area but temp and claude).
DELETABLE = {
    "temp": {"temp"},
    "competitivo": {"main_videos", "extras", "discarded", "tmp_runs"},
    "edits": {"intermediates", "tmp_runs", "discarded"},
    "highlights": {"highlights"},
    "recordings": {"recordings"},
    "claude": set(),
}
DEFAULT_INCLUDE = {
    "temp": ["temp"],
    "competitivo": ["extras", "discarded", "tmp_runs"],
    "edits": ["intermediates", "tmp_runs", "discarded"],
    "highlights": ["highlights"],
    "recordings": ["recordings"],
}
DUP_AREAS = ("competitivo", "edits", "highlights", "recordings")


@dataclass
class Item:
    path: str
    root: str
    area: str
    kind: str
    size: int
    mtime: float
    group: str = ""          # competitivo: day · edits: edit folder · temp: its folder
    sub: str = ""            # competitivo: match
    meta: dict = field(default_factory=dict)

    def public(self) -> dict:
        return {"path": self.path, "rel": os.path.relpath(self.path, self.root), "area": self.area,
                "kind": self.kind, "size": self.size, "mtime": self.mtime, "group": self.group,
                "sub": self.sub, **({"meta": self.meta} if self.meta else {})}


def _norm(path: str) -> str:
    return os.path.normcase(os.path.normpath(path))


def is_link(path: str) -> bool:
    """True for a symlink, a junction or anything that cannot be read (treated as unsafe)."""
    try:
        st = os.lstat(path)
    except OSError:
        return True
    return stat.S_ISLNK(st.st_mode) or bool(getattr(st, "st_file_attributes", 0) & REPARSE_POINT)


def inside(path: str, root: str) -> bool:
    """Whether `path` is strictly inside `root` (both as given, no resolution)."""
    p, r = _norm(path), _norm(root)
    try:
        return p != r and os.path.commonpath([p, r]) == r
    except ValueError:                         # another drive
        return False


class Guard:
    """The protected paths: a part matching STORAGE_PROTECTED or inside a protected root."""

    def __init__(self, patterns: list[str], roots: list[str]):
        self.patterns = [p.lower() for p in patterns]
        self.roots = [_norm(os.path.realpath(r)) for r in roots if r]

    def name(self, part: str) -> bool:
        low = part.lower()
        return any(fnmatch.fnmatchcase(low, p) for p in self.patterns)

    def root(self, path: str) -> bool:
        real = _norm(os.path.realpath(path))
        return any(real == r or inside(real, r) for r in self.roots)

    def protected(self, path: str, base: str) -> bool:
        rel = os.path.relpath(path, base)
        return any(self.name(part) for part in rel.split(os.sep)) or self.root(path)


def walk(root: str, guard: Guard):
    """(path, size, mtime) of every regular file under root, skipping protected
    names and roots, symlinks and junctions (never followed)."""
    if not os.path.isdir(root) or is_link(root) or guard.root(root):
        return
    stack = [root]
    while stack:
        folder = stack.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue
        for e in entries:
            if guard.name(e.name):
                continue
            try:
                if e.is_symlink() or getattr(e, "is_junction", lambda: False)():
                    continue
                if e.is_dir(follow_symlinks=False):
                    if not guard.root(e.path):
                        stack.append(e.path)
                elif e.is_file(follow_symlinks=False):
                    st = e.stat(follow_symlinks=False)
                    if getattr(st, "st_file_attributes", 0) & REPARSE_POINT:
                        continue
                    yield e.path, st.st_size, st.st_mtime
            except OSError:
                continue


def classify(area: str, root: str, path: str, label: str = "") -> tuple[str, str, str]:
    """(kind, group, sub) of a file of an area."""
    parts = os.path.relpath(path, root).split(os.sep)
    name, dirs = parts[-1], parts[:-1]
    video = os.path.splitext(name)[1].lower() in VIDEO_EXT
    tmp = any(TMP_RUN.search(p) for p in dirs) or ".part." in name.lower()
    discarded = any(p.lower() == DISCARDED for p in dirs)
    if area == "temp":
        return "temp", label, ""
    if area == "competitivo":
        group = parts[0] if len(parts) > 1 else ""
        sub = parts[1] if len(parts) > 2 else ""
        if tmp:
            kind = "tmp_runs"
        elif discarded:
            kind = "discarded"
        elif any(p.lower() == EXTRAS for p in dirs):
            kind = "extras" if video else "meta"   # portada, info.json and transcripts stay
        elif video and MAIN_VIDEO.match(name) and len(dirs) <= 2:
            kind = "main_videos"
        elif video and CLIP.match(name):
            kind = "extras"                        # the clips of an old one-folder-per-series summary
        else:
            kind = "other"
        return kind, group, sub
    if area == "edits":
        group = parts[0] if len(parts) > 1 else ""
        if tmp:
            kind = "tmp_runs"
        elif discarded:
            kind = "discarded"
        elif any(INTERMEDIATE_DIR.match(p) for p in dirs):
            kind = "intermediates"
        else:
            kind = "other"
        return kind, group, ""
    if area == "recordings":
        return ("recordings" if video else "other"), "", ""
    if area == "highlights":
        return "highlights", "", ""
    return "claude", "", ""


def scan(roots: dict[str, list[tuple[str, str]]], guard: Guard, areas=None) -> list[Item]:
    """Every file of the given areas. `roots`: area → [(label, folder)]."""
    out = []
    for area in areas or roots:
        for label, folder in roots.get(area, []):
            for path, size, mtime in walk(folder, guard):
                kind, group, sub = classify(area, folder, path, label)
                out.append(Item(path, folder, area, kind, size, mtime, group, sub))
    return out


def head_tail_hash(path: str, size: int) -> str:
    h = hashlib.blake2b(digest_size=16)
    with open(path, "rb") as f:
        h.update(f.read(DUP_CHUNK))
        if size > DUP_CHUNK:
            f.seek(max(DUP_CHUNK, size - DUP_CHUNK))
            h.update(f.read(DUP_CHUNK))
    return h.hexdigest()


def _keeper_rank(it: Item) -> tuple:
    leftover = it.kind in ("discarded", "tmp_runs")
    return (leftover, it.mtime, len(it.path), it.path)


def duplicates(items: list[Item], hasher=head_tail_hash) -> dict[str, str]:
    """{path of a copy to delete: path of the copy that stays}. Same size + same
    head and tail. The one that stays is not in _descartados / .tmp-* if there is
    such a copy; between copies at the same level, the oldest."""
    by_size: dict[int, list[Item]] = {}
    for it in items:
        if it.area in DUP_AREAS and it.size >= DUP_MIN_BYTES:
            by_size.setdefault(it.size, []).append(it)
    out = {}
    for same in by_size.values():
        if len(same) < 2:
            continue
        by_hash: dict[str, list[Item]] = {}
        for it in same:
            try:
                by_hash.setdefault(hasher(it.path, it.size), []).append(it)
            except OSError:
                continue
        for copies in by_hash.values():
            if len(copies) < 2:
                continue
            copies.sort(key=_keeper_rank)
            for it in copies[1:]:
                out[it.path] = copies[0].path
    return out


def _same(a: str, b: str | None) -> bool:
    return b is None or b == "" or a.lower() == b.lower()


def select(items: list[Item], *, areas: list[str], include: list[str], older_than_days: float,
           now: float, group: str | None = None, sub: str | None = None, busy=lambda p: False,
           dups: dict[str, str] | None = None) -> dict:
    """The files a cleanup with these filters would delete (nothing is touched).
    Files modified in the last RECENT_GUARD_S never enter; busy ones (a running job
    writes there) are left out and listed apart."""
    cutoff = now - older_than_days * DAY
    recent = now - RECENT_GUARD_S
    chosen, held = [], []
    for it in items:
        if it.area not in areas:
            continue
        dup_of = (dups or {}).get(it.path) if "duplicates" in include else None
        wanted = it.kind in include and it.kind in DELETABLE.get(it.area, set())
        if not (wanted or dup_of):
            continue
        if it.mtime > cutoff or it.mtime > recent:
            continue
        if not (_same(it.group, group) and _same(it.sub, sub)):
            continue
        if busy(it.path):
            held.append(it)
            continue
        if dup_of and not wanted:
            it.meta = {**it.meta, "duplicate_of": dup_of}
        chosen.append(it)
    chosen.sort(key=lambda i: (i.area, i.group.lower(), i.sub.lower(), i.path.lower()))
    return {"items": chosen, "busy": held, "count": len(chosen), "bytes": sum(i.size for i in chosen)}


def bucket(mtime: float, now: float) -> str:
    age = now - mtime
    return "lt7" if age < 7 * DAY else "d7_30" if age < 30 * DAY else "gt30"


def _acc(box: dict, it: Item, now: float) -> None:
    box["size"] = box.get("size", 0) + it.size
    box["files"] = box.get("files", 0) + 1
    b = box.setdefault("buckets", {"lt7": 0, "d7_30": 0, "gt30": 0})
    b[bucket(it.mtime, now)] += it.size
    k = box.setdefault("kinds", {})
    k[it.kind] = k.get(it.kind, 0) + it.size
    box["last_modified"] = max(box.get("last_modified") or 0, it.mtime)


def summarize(items: list[Item], now: float) -> dict[str, dict]:
    """Per area: size, files, size by age, by kind and last modification, plus its
    groups (competitivo by day and match, edits by folder, temporaries by folder,
    recordings and highlights file by file)."""
    out: dict[str, dict] = {}
    groups: dict[str, dict] = {}
    for it in items:
        _acc(out.setdefault(it.area, {}), it, now)
        if it.area == "competitivo":
            g = groups.setdefault("competitivo", {}).setdefault((it.group, it.sub), {"day": it.group, "match": it.sub})
            _acc(g, it, now)
        elif it.area in ("edits", "temp"):
            g = groups.setdefault(it.area, {}).setdefault(it.group, {"name": it.group})
            _acc(g, it, now)
        elif it.area in ("recordings", "highlights") and it.kind != "other":
            groups.setdefault(it.area, {})[it.path] = {
                "name": os.path.basename(it.path), "path": it.path, "size": it.size,
                "last_modified": it.mtime, **it.meta}
    for area, box in out.items():
        g = list(groups.get(area, {}).values())
        if area == "competitivo":
            g.sort(key=lambda x: (-(x.get("last_modified") or 0), x["day"].lower(), x["match"].lower()))
        else:
            g.sort(key=lambda x: -x["size"])
        box["groups"] = g
    return out
