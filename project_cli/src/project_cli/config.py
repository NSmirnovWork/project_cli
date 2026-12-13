"""Find the workspace root and read the configuration file (project.toml)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass
from dataclasses import field
from pathlib import Path

CONFIG_NAME = "project.toml"
ROOT_ENV = "PROJECT_ROOT"


class ProjectError(Exception):
    """An error that stops a command. The CLI shows the message and exits with code 1."""


@dataclass(frozen=True)
class Config:
    root: Path
    name: str
    knowledge_dir: Path
    tasks_dir: Path
    code_paths: tuple[str, ...]
    exclude: tuple[str, ...]
    instructions: tuple[str, ...]
    areas: tuple[str, ...]
    branches: tuple[str, ...] = ()
    structure: dict[str, str] = field(default_factory=dict)

    def rel(self, path: Path) -> str:
        """Return the path relative to the workspace root, with forward slashes."""
        try:
            return path.resolve().relative_to(self.root).as_posix()
        except ValueError:
            return path.as_posix()


def find_root(start: Path | None = None) -> Path:
    """Find the directory that contains project.toml.

    The PROJECT_ROOT environment variable has priority. Else the search starts at `start` (or the current
    directory) and goes up to the parent directories.
    """
    env = os.environ.get(ROOT_ENV)
    if env:
        root = Path(env).resolve()
        if not (root / CONFIG_NAME).is_file():
            raise ProjectError(f"{ROOT_ENV} is set to {root}, but that directory has no {CONFIG_NAME} file.")
        return root
    current = (start or Path.cwd()).resolve()
    for candidate in (current, *current.parents):
        if (candidate / CONFIG_NAME).is_file():
            return candidate
    raise ProjectError(
        f"Cannot find {CONFIG_NAME} in {current} or in a parent directory. "
        f"Run the command in the workspace, or set {ROOT_ENV}."
    )


def _strings(value: object, key: str) -> tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(item, str) for item in value):
        raise ProjectError(f"{CONFIG_NAME}: '{key}' must be a list of strings.")
    return tuple(value)


def load_config(start: Path | None = None) -> Config:
    root = find_root(start)
    try:
        data = tomllib.loads((root / CONFIG_NAME).read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise ProjectError(f"{CONFIG_NAME} is not valid TOML: {exc}") from exc
    project = data.get("project", {})
    paths = data.get("paths", {})
    code = data.get("code", {})
    tasks = data.get("tasks", {})
    structure = data.get("structure", {})
    git = data.get("git", {})
    if not isinstance(structure, dict):
        raise ProjectError(f"{CONFIG_NAME}: [structure] must be a table of path = description.")
    return Config(
        root=root,
        name=str(project.get("name", root.name)),
        knowledge_dir=root / str(paths.get("knowledge", "okf")),
        tasks_dir=root / str(paths.get("tasks", ".tasks")),
        code_paths=_strings(code.get("paths", ["."]), "code.paths"),
        exclude=_strings(code.get("exclude"), "code.exclude"),
        instructions=_strings(paths.get("instructions", ["CLAUDE.md"]), "paths.instructions"),
        areas=_strings(tasks.get("areas"), "tasks.areas"),
        branches=_strings(git.get("branches"), "git.branches"),
        structure={str(key): str(value) for key, value in structure.items()},
    )
