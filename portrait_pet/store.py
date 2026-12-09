import json
import os
import re
import sys
from pathlib import Path
from uuid import uuid4

from .catalog import MOTION_BY_KEY

ID_PATTERN = re.compile(r"[0-9a-f]{32}\Z")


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


class Project:
    def __init__(self, folder):
        self.folder = folder
        self.meta = folder / "project.json"
        self.data = read_json(self.meta)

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
        write_json(self.meta, self.data)

    def assets_for(self, portrait, action):
        if not valid_id(portrait) or action not in MOTION_BY_KEY:
            raise ValueError("动作或立绘版本无效。")
        return self.folder / "motions" / portrait / action

    def motion_versions(self, action):
        if not self.approved:
            return []
        folder = self.assets_for(self.approved, action)
        if not folder.is_dir():
            return []
        versions = [x for x in folder.iterdir() if valid_id(x.name) and (x / "generation.json").is_file()]
        return sorted(versions, key=lambda x: (x / "generation.json").stat().st_mtime_ns, reverse=True)

    def motion_paths(self, action):
        if not self.approved:
            return []
        folder = self.assets_for(self.approved, action)
        active = self.data.get("motion_versions", {}).get(self.approved, {}).get(action)
        if not valid_id(active):
            return []
        paths = [folder / active / f"f{i:02}.png" for i in range(1, MOTION_BY_KEY[action].count + 1)]
        return paths if all(path.is_file() for path in paths) else []

    def select_motion(self, action, version):
        if not self.approved or not valid_id(version):
            raise ValueError("请先选用立绘和动作版本。")
        target = self.assets_for(self.approved, action) / version
        if not (target / "generation.json").is_file():
            raise ValueError("该动作尚未生成完成。")
        self.data.setdefault("motion_versions", {}).setdefault(self.approved, {})[action] = version
        self.save()


class Library:
    def __init__(self, folder):
        self.folder = folder
        self.projects_dir = folder / "projects"
        self.projects_dir.mkdir(parents=True, exist_ok=True)
        self.settings_path = folder / "settings.json"
        self.settings = read_json(self.settings_path)

    def projects(self):
        projects = [Project(x) for x in self.projects_dir.iterdir() if valid_id(x.name) and x.is_dir()]
        return sorted((p for p in projects if p.data), key=lambda p: p.data.get("name", "").casefold())

    def create(self, name):
        project = Project(self.projects_dir / uuid4().hex)
        project.data = {"name": name, "portraits": [], "approved": None}
        project.save()
        return project

    def lookup(self, project_id):
        if valid_id(project_id):
            project = Project(self.projects_dir / project_id)
            if project.data:
                return project
        return None

    def set(self, name, value):
        self.settings[name] = value
        write_json(self.settings_path, self.settings)
