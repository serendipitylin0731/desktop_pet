import json
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from threading import RLock
from uuid import uuid4

from .catalog import (INTERVAL_LIMITS, LEGACY_GESTURE_COUNT, LEGACY_POSTURE_INTERVALS,
                      LEGACY_TRANSFORM_INTERVALS, MEAN_INTERVALS, MOTION_BY_KEY,
                      TRANSFORM_COUNT, generation_order, transform_interval)

ID_PATTERN = re.compile(r"[0-9a-f]{32}\Z")
ORIGINAL_OUTFIT = "original"


@dataclass(frozen=True)
class Outfit:
    id: str
    name: str
    sprite: str | None


def data_directory():
    if override := os.environ.get("YINGPET_DATA_DIR"):
        return Path(override)
    if sys.platform == "win32":
        return Path(os.environ["LOCALAPPDATA"]) / "YingPetStudio"
    return Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "YingPetStudio"


def read_json(path):
    try:
        value = json.loads(path.read_text(encoding="utf-8"))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def write_json(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(f".{path.name}.{uuid4().hex}.tmp")
    try:
        temp.write_text(json.dumps(value, indent=2, ensure_ascii=False), encoding="utf-8")
        temp.replace(path)
    finally:
        temp.unlink(missing_ok=True)


def valid_id(value):
    return isinstance(value, str) and ID_PATTERN.fullmatch(value) is not None


def numbered_frames(folder, count=None, *, infer=()):
    try:
        with os.scandir(folder) as entries:
            files = {os.path.normcase(entry.name): entry.name for entry in entries if entry.is_file()}
    except (FileNotFoundError, NotADirectoryError):
        return []
    if count is None:
        # Old clips may omit the count. A partial long clip must not be
        # shortened to the first 16 files just because they all exist.
        count = max((int(name[1:3]) for name in files if re.fullmatch(r"f[0-9]{2}\.png", name)), default=0)
        if count not in infer:
            return []
    names = [f"f{i:02}.png" for i in range(1, count + 1)]
    return [folder / files[name] for name in names] if files.keys() >= set(names) else []


class Project:
    def __init__(self, folder):
        self.folder = folder
        self.meta = folder / "project.json"
        self.data = read_json(self.meta)
        self._write_guard = RLock()

    @property
    def id(self):
        return self.folder.name

    @property
    def name(self):
        return self.data.get("name", "未命名桌宠")

    @property
    def source(self):
        return self.folder / "photo.png"

    @property
    def selection(self):
        return self.folder / "selection.png"

    @property
    def custom_icon(self):
        return self.folder / "tray.png"

    @property
    def approved(self):
        value = self.data.get("approved")
        if valid_id(value) and self.portrait(value).is_file():
            return value
        return None

    def portrait(self, version):
        if not valid_id(version):
            raise ValueError("立绘版本无效。")
        return self.folder / "portraits" / version / "portrait.png"

    def portrait_info(self, version):
        return read_json(self.portrait(version).with_name("generation.json"))

    def portraits(self):
        return [p for p in reversed(self.data.get("portraits", []))
                if valid_id(p) and self.portrait(p).is_file()]

    def save(self):
        with self._write_guard:
            write_json(self.meta, self.data)

    def photo_paths(self, outfit_id):
        if outfit_id == ORIGINAL_OUTFIT:
            return self.source, self.selection
        if not valid_id(outfit_id) or outfit_id not in self.data.get("outfits", {}):
            raise ValueError("请选择有效的服装。")
        folder = self.folder / "outfits" / outfit_id
        return folder / "photo.png", folder / "selection.png"

    def outfit_versions(self, outfit_id):
        if outfit_id == ORIGINAL_OUTFIT:
            return self.portraits()
        entry = self.data.get("outfits", {}).get(outfit_id, {})
        legacy = [v for group in entry.get("variants", {}).values() for v in group]
        versions = dict.fromkeys([*legacy, *entry.get("portraits", [])])
        return [v for v in reversed(versions) if valid_id(v) and self.portrait(v).is_file()]

    def outfit(self, outfit_id):
        if outfit_id == ORIGINAL_OUTFIT:
            return Outfit(ORIGINAL_OUTFIT, self.data.get("original_outfit_name", "原始服装"), self.approved)
        entry = self.data.get("outfits", {}).get(outfit_id)
        if entry is None:
            return None
        versions = self.outfit_versions(outfit_id)
        if "active_version" in entry and entry["active_version"] is None:
            return Outfit(outfit_id, entry["name"], None)
        selected = entry.get("active_version") or entry.get("selected", {}).get(self.approved)
        sprite = selected if selected in versions else next(iter(versions), None)
        return Outfit(outfit_id, entry["name"], sprite)

    def outfits(self):
        return [self.outfit(ORIGINAL_OUTFIT), *(self.outfit(key) for key in self.data.get("outfits", {}))]

    def rename(self, name, *, outfit_id=None):
        name = name.strip()
        limit = 42 if outfit_id is None else 32
        if not 1 <= len(name) <= limit:
            raise ValueError(f"请输入 1 至 {limit} 个字的名称。")
        with self._write_guard:
            if outfit_id is None:
                changes = {"name": name}
            elif outfit_id == ORIGINAL_OUTFIT:
                changes = {"original_outfit_name": name}
            else:
                outfits = dict(self.data.get("outfits", {}))
                if outfit_id not in outfits:
                    raise ValueError("请选择要改名的服装。")
                outfits[outfit_id] = {**outfits[outfit_id], "name": name}
                changes = {"outfits": outfits}
            write_json(self.meta, {**self.data, **changes})
            self.data.update(changes)

    def create_outfit(self, name):
        outfit_id = uuid4().hex
        with self._write_guard:
            self.data.setdefault("outfits", {})[outfit_id] = {"name": name}
            self.save()
        return outfit_id

    def add_portrait_candidate(self, outfit_id, version):
        if not self.portrait(version).is_file():
            raise ValueError("服装立绘尚未生成完成。")
        with self._write_guard:
            if outfit_id == ORIGINAL_OUTFIT:
                changes = {"portraits": [*self.data.get("portraits", []), version]}
            else:
                outfits = dict(self.data["outfits"])
                entry = outfits[outfit_id]
                outfits[outfit_id] = {**entry, "portraits": [*entry.get("portraits", []), version],
                                      "active_version": self.outfit(outfit_id).sprite}
                changes = {"outfits": outfits}
            changes["portrait_previews"] = {**self.data.get("portrait_previews", {}), outfit_id: version}
            write_json(self.meta, {**self.data, **changes})
            self.data.update(changes)

    def select_outfit_version(self, outfit_id, version):
        if version not in self.outfit_versions(outfit_id):
            raise ValueError("这套服装的立绘版本不可用。")
        with self._write_guard:
            if outfit_id == ORIGINAL_OUTFIT:
                changes = {"approved": version}
            else:
                outfits = dict(self.data["outfits"])
                outfits[outfit_id] = {**outfits[outfit_id], "active_version": version}
                changes = {"outfits": outfits}
            changes["portrait_previews"] = {**self.data.get("portrait_previews", {}), outfit_id: version}
            write_json(self.meta, {**self.data, **changes})
            self.data.update(changes)

    def motion_counts(self, sprite):
        return {key: len(paths) for key in self.data.get("motion_versions", {}).get(sprite, {})
                if key in MOTION_BY_KEY and (paths := self.motion_paths(key, sprite))}

    def completed_motions(self, sprite):
        return set(self.motion_counts(sprite))

    def motion_coverage(self):
        return {o.sprite: self.completed_motions(o.sprite) for o in self.outfits() if o.sprite}

    def motion_sync_plan(self, sprite, notes):
        return generation_order(notes, self.completed_motions(sprite), MOTION_BY_KEY, batch=True)

    def motion_sync_status(self, outfit_id, sprite, notes):
        if not sprite:
            return set(), set()
        missing = set(self.motion_sync_plan(sprite, notes))
        previous = self.data.get("motion_versions", {})
        stale = {key for version in self.outfit_versions(outfit_id) if version != sprite
                 for key in previous.get(version, {}) if key in missing}
        return missing, stale

    def motion_notes(self):
        # Recover the shared repertoire and its instructions from older per-outfit libraries.
        notes = {k: v for k, v in self.data.get("motion_notes", {}).items() if k in MOTION_BY_KEY}
        for sprite, clips in self.data.get("motion_versions", {}).items():
            if not valid_id(sprite):
                continue
            for key, version in clips.items():
                if key in MOTION_BY_KEY and key not in notes and valid_id(version):
                    folder = self.assets_for(sprite, key) / version
                    if (folder / "generation.json").is_file():
                        notes[key] = read_json(folder / "generation.json").get("note", "")
        return notes

    def enabled_outfits(self):
        disabled = self.data.get("disabled_outfits", ())
        ready = [o for o in self.outfits() if o.sprite]
        # Keep a usable fallback if an enabled portrait has been removed on disk.
        return [o for o in ready if o.id not in disabled] or ready[:1]

    def set_outfit_enabled(self, outfit_id, enabled):
        with self._write_guard:
            outfit = self.outfit(outfit_id)
            if not outfit or not outfit.sprite:
                raise ValueError("请先选用这套服装的立绘。")
            disabled = set(self.data.get("disabled_outfits", ()))
            if enabled:
                disabled.discard(outfit_id)
            else:
                disabled.add(outfit_id)
            available = [o.id for o in self.outfits() if o.sprite and o.id not in disabled]
            if not available:
                raise ValueError("至少保留一套可部署的服装。")
            current = self.desktop_outfit().id
            changes = {"disabled_outfits": sorted(disabled),
                       "desktop_outfit": current if current in available else available[0]}
            write_json(self.meta, {**self.data, **changes})
            self.data.update(changes)

    def other_outfits(self, outfit_id, sprite):
        return [outfit for outfit in self.enabled_outfits()
                if outfit.id != outfit_id and outfit.sprite != sprite]

    def mean_interval(self, kind):
        default = MEAN_INTERVALS[kind]
        values = self.data.get("mean_intervals")
        value = values.get(kind) if isinstance(values, dict) else None
        return value if type(value) is int and INTERVAL_LIMITS[0] <= value <= INTERVAL_LIMITS[1] else default

    def set_mean_interval(self, kind, seconds):
        if kind not in MEAN_INTERVALS or type(seconds) is not int or not INTERVAL_LIMITS[0] <= seconds <= INTERVAL_LIMITS[1]:
            raise ValueError("平均间隔超出可设置范围。")
        with self._write_guard:
            values = {key: self.mean_interval(key) for key in MEAN_INTERVALS}
            values[kind] = seconds
            write_json(self.meta, {**self.data, "mean_intervals": values})
            self.data["mean_intervals"] = values

    def desktop_outfit(self):
        ready = self.enabled_outfits()
        return next((o for o in ready if o.id == self.data.get("desktop_outfit")),
                    ready[0] if ready else self.outfit(ORIGINAL_OUTFIT))

    def set_desktop_outfit(self, outfit_id):
        with self._write_guard:
            if not any(o.id == outfit_id for o in self.enabled_outfits()):
                raise ValueError("请先为这套服装选用立绘并开启部署。")
            write_json(self.meta, {**self.data, "desktop_outfit": outfit_id})
            self.data["desktop_outfit"] = outfit_id

    def assets_for(self, portrait, action):
        if not valid_id(portrait) or action not in MOTION_BY_KEY:
            raise ValueError("动作或立绘版本无效。")
        return self.folder / "motions" / portrait / action

    def motion_versions(self, action, sprite=None):
        sprite = sprite or self.approved
        if not sprite:
            return []
        folder = self.assets_for(sprite, action)
        if not folder.is_dir():
            return []
        versions = [x for x in folder.iterdir() if valid_id(x.name) and (x / "generation.json").is_file()]
        return sorted(versions, key=lambda x: (x / "generation.json").stat().st_mtime_ns, reverse=True)

    def playback_enabled(self, sprite, key):
        return self.data.get("motion_playback", {}).get(key, key not in self.data.get("muted_motions", {}).get(sprite, ()))

    def set_playback(self, sprite, key, enabled):
        if key not in MOTION_BY_KEY or not valid_id(sprite):
            raise ValueError("请选择有效的服装和动作。")
        with self._write_guard:
            settings = {**self.data.get("motion_playback", {}), key: enabled}
            write_json(self.meta, {**self.data, "motion_playback": settings})
            self.data["motion_playback"] = settings

    def motion_paths(self, action, sprite=None, *, version=None):
        sprite = sprite or self.approved
        if not sprite:
            return []
        folder = self.assets_for(sprite, action)
        if version is None:
            version = self.data.get("motion_versions", {}).get(sprite, {}).get(action)
        if not valid_id(version):
            return []
        motion = MOTION_BY_KEY[action]
        clip = folder / version
        if motion.is_idle:
            return numbered_frames(clip, motion.count)
        legacy = LEGACY_POSTURE_INTERVALS if motion.is_transition else (LEGACY_GESTURE_COUNT,)
        supported = (motion.count, *legacy)
        info = read_json(clip / "generation.json")
        if "count" not in info:
            if "frame_ms" in info:
                supported = tuple(n for n in supported if motion.interval_for(n) == info["frame_ms"])
            return numbered_frames(clip, infer=supported)
        count = info["count"]
        if type(count) is not int or count not in supported:
            return []
        return numbered_frames(clip, count)

    def playback_frames(self, action, sprite, frames, *, idle_frames=None):
        if not frames:
            return []
        if MOTION_BY_KEY[action].is_idle:
            return [*frames[:-1], frames[0]]
        start, end = MOTION_BY_KEY[action].postures
        if idle_frames is None:
            idle_frames = {key: self.motion_paths(key, sprite) for key in {start, end}}

        def anchor(pose, fallback):
            if idle_frames[pose]:
                return idle_frames[pose][0]
            return self.portrait(sprite) if pose == "idle_stand" else fallback

        return [anchor(start, frames[0]), *frames[1:-1], anchor(end, frames[-1])]

    def select_motion(self, action, version, sprite=None):
        sprite = sprite or self.approved
        self.select_motion_versions(action, {sprite: version})

    def select_motion_versions(self, action, selected):
        with self._write_guard:
            versions = dict(self.data.get("motion_versions", {}))
            notes = dict(self.data.get("motion_notes", {}))
            for sprite, version in selected.items():
                if not sprite or not valid_id(version):
                    raise ValueError("请先选用立绘和动作版本。")
                info = self.assets_for(sprite, action) / version / "generation.json"
                if not info.is_file():
                    raise ValueError("该动作尚未生成完成。")
                active = versions.get(sprite, {})
                generation = read_json(info)
                if action == "idle_sit" and active.get(action) not in (None, version) and generation.get("pose_standard") == "side-left":
                    notes.update({k: v for k, v in self.motion_notes().items() if k not in notes})
                    active = {k: v for k, v in active.items() if k not in MOTION_BY_KEY or
                              "idle_sit" not in MOTION_BY_KEY[k].dependencies}
                versions[sprite] = {**active, action: version}
                notes[action] = generation.get("note", "")
            changes = {"motion_versions": versions, "motion_notes": notes}
            write_json(self.meta, {**self.data, **changes})
            self.data.update(changes)

    def transform_dir(self, source, target):
        if not valid_id(source) or not valid_id(target) or source == target:
            raise ValueError("请选择两套不同且已生成的服装。")
        return self.folder / "transforms" / source / target

    def transform_paths(self, source, target, *, allow_reverse=False):
        if not source or not target or source == target:
            return []
        if allow_reverse:
            return self.transform_pair(source, target)[0]
        folder = self.transform_dir(source, target)
        version = read_json(folder / "active.json").get("version")
        if valid_id(version):
            version_dir = folder / version
            info = read_json(version_dir / "generation.json")
            supported = (TRANSFORM_COUNT, *LEGACY_TRANSFORM_INTERVALS)
            count = info.get("count")
            if "count" not in info:
                if "frame_ms" in info:
                    supported = tuple(n for n in supported if transform_interval(n) == info["frame_ms"])
                paths = numbered_frames(version_dir, infer=supported)
            elif type(count) is int and count in supported:
                paths = numbered_frames(version_dir, count)
            else:
                paths = []
            if paths:
                return paths
        return []

    def transform_pair(self, source, target):
        if not source or not target or source == target:
            return [], []
        forward = self.transform_paths(source, target)
        backward = self.transform_paths(target, source)
        if forward and backward:
            # Older projects can have two independent clips. A fresh paired
            # render supersedes both without deleting either version.
            def revision(paths):
                value = read_json(paths[0].parent / "generation.json").get("pair_revision")
                return value if type(value) is int else 0
            a, b = revision(forward), revision(backward)
            if a > b:
                backward = []
            elif b > a:
                forward = []
        return forward or backward[::-1], backward or forward[::-1]


class Library:
    def __init__(self, folder):
        self.folder = folder
        self.projects_dir = folder / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = folder / "settings.json"
        self.settings = read_json(self.settings_path)
        self._projects = {}

    def projects(self):
        projects = [self.lookup(x.name) for x in self.projects_dir.iterdir() if x.is_dir()]
        return sorted((p for p in projects if p is not None), key=lambda p: p.name.casefold())

    def create(self, name):
        project = Project(self.projects_dir / uuid4().hex)
        project.data = {"name": name, "portraits": [], "approved": None}
        project.save()
        self._projects[project.id] = project
        return project

    def lookup(self, project_id):
        if valid_id(project_id):
            if project_id in self._projects:
                return self._projects[project_id]
            project = Project(self.projects_dir / project_id)
            if project.data:
                self._projects[project_id] = project
                return project
        return None

    def set(self, name, value):
        write_json(self.settings_path, {**self.settings, name: value})
        self.settings[name] = value
