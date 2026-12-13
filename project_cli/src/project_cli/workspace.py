"""Join the configuration, the knowledge bundle, and the task store."""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass
from pathlib import Path

from . import search as search_module
from .config import Config
from .config import ProjectError
from .config import load_config
from .issues import Issue
from .issues import sort_issues
from .okf import INDEX_FILE
from .okf import Bundle
from .tasks import TASK_STATUSES
from .tasks import TaskStore

HEADING_RE = re.compile(r"^##\s+(.+?)\s*$")


@dataclass
class SearchFilters:
    statuses: tuple[str, ...] = ()
    tags: tuple[str, ...] = ()
    types: tuple[str, ...] = ()
    areas: tuple[str, ...] = ()
    priorities: tuple[str, ...] = ()
    # Archived tasks are history: searches skip them unless this is set. Not a metadata filter.
    include_archive: bool = False

    @property
    def any(self) -> bool:
        return bool(self.statuses or self.tags or self.types or self.areas or self.priorities)

    @property
    def task_only(self) -> bool:
        return bool(self.areas or self.priorities)


class Workspace:
    def __init__(self, config: Config):
        self.config = config
        self.bundle = Bundle(config.knowledge_dir, config.root, config.branches)
        self.tasks = TaskStore(
            config.tasks_dir,
            config.root,
            areas=config.areas,
            concept_ids=set(self.bundle.concepts),
            branches=config.branches,
        )

    @classmethod
    def load(cls, start: Path | None = None) -> Workspace:
        return cls(load_config(start))

    # Search

    def search(
        self,
        query: str,
        scope: str = "all",
        filters: SearchFilters | None = None,
        *,
        regex: bool = False,
        path_glob: str | None = None,
    ) -> list[search_module.FileMatch]:
        if scope not in search_module.SCOPES:
            raise ProjectError(f"The scope '{scope}' is not valid. Use one of: {', '.join(search_module.SCOPES)}.")
        filters = filters or SearchFilters()
        terms = search_module.parse_query(query, regex)
        results: list[search_module.FileMatch] = []
        # Metadata filters apply to knowledge and task files. Code files have no metadata.
        if scope == "code" or (scope == "all" and not filters.any):
            results += self.search_code(terms, regex=regex, path_glob=path_glob)
        if scope in ("all", "knowledge") and not filters.task_only:
            results += self.search_knowledge(terms, filters, regex=regex, path_glob=path_glob)
        if scope in ("all", "tasks"):
            results += self.search_tasks(terms, filters, regex=regex, path_glob=path_glob)
        order = {"knowledge": 0, "tasks": 1, "code": 2}
        return sorted(search_module.rank(results), key=lambda item: order[item.kind])

    def search_code(
        self, terms: list[str], *, regex: bool = False, path_glob: str | None = None
    ) -> list[search_module.FileMatch]:
        found = search_module.search_files(
            self.config.root,
            list(self.config.code_paths),
            terms,
            regex=regex,
            exclude=self.config.exclude,
            path_glob=path_glob,
        )
        return search_module.rank([search_module.FileMatch("code", path, "", lines) for path, lines in found.items()])

    def _search_documents(
        self,
        kind: str,
        documents: dict[str, tuple[str, str]],
        terms: list[str],
        regex: bool,
        path_glob: str | None,
    ) -> list[search_module.FileMatch]:
        """`documents` maps a workspace-relative path to (label, metadata text)."""
        if not documents:
            return []
        found = search_module.search_files(self.config.root, sorted(documents), terms, regex=regex, path_glob=path_glob)
        patterns = search_module._compile(terms, regex)
        matches = []
        for path, lines in found.items():
            label, metadata = documents[path]
            hit = any(pattern.search(metadata) for pattern in patterns)
            matches.append(search_module.FileMatch(kind, path, label, lines, hit))
        return search_module.rank(matches)

    def search_knowledge(
        self,
        terms: list[str],
        filters: SearchFilters | None = None,
        *,
        regex: bool = False,
        path_glob: str | None = None,
    ) -> list[search_module.FileMatch]:
        filters = filters or SearchFilters()
        concepts = self.bundle.select(types=filters.types, statuses=filters.statuses, tags=filters.tags)
        documents = {
            self.config.rel(concept.path): (f"{concept.id}: {concept.title}", f"{concept.title} {concept.description}")
            for concept in concepts
        }
        return self._search_documents("knowledge", documents, terms, regex, path_glob)

    def search_tasks(
        self,
        terms: list[str],
        filters: SearchFilters | None = None,
        *,
        regex: bool = False,
        path_glob: str | None = None,
    ) -> list[search_module.FileMatch]:
        filters = filters or SearchFilters()
        tasks = self.tasks.select(
            statuses=filters.statuses,
            types=filters.types,
            priorities=filters.priorities,
            areas=filters.areas,
            tags=filters.tags,
            include_archive=filters.include_archive,
        )
        documents = {}
        for task in tasks:
            suffix = " [archived]" if task.archived else ""
            documents[self.config.rel(task.path)] = (f"{task.id} {task.status}: {task.title}{suffix}", task.title)
        return self._search_documents("tasks", documents, terms, regex, path_glob)

    # Validation

    def validate_knowledge(self) -> list[Issue]:
        return sort_issues(self.bundle.validate())

    def validate_tasks(self) -> list[Issue]:
        return sort_issues(self.tasks.validate())

    def validate(self) -> list[Issue]:
        return sort_issues(self.bundle.validate() + self.tasks.validate())

    # Context

    def context(self) -> dict:
        cfg = self.config
        structure = [
            {"path": path, "description": description, "exists": (cfg.root / path).exists()}
            for path, description in cfg.structure.items()
        ]
        concepts = list(self.bundle.concepts.values())
        categories = Counter(concept.category or "(root)" for concept in concepts)
        statuses = Counter(task.status for task in self.tasks.tasks)
        open_tasks = [task for task in self.tasks.tasks if not task.archived]

        def brief(task) -> dict:
            return {"id": task.id, "title": task.title, "priority": task.priority, "status": task.status}

        instructions = []
        for path in cfg.instructions:
            file = cfg.root / path
            headings = []
            if file.is_file():
                headings = [
                    m.group(1)
                    for line in file.read_text(encoding="utf-8").splitlines()
                    if (m := HEADING_RE.match(line))
                ]
            instructions.append({"path": path, "exists": file.is_file(), "headings": headings})
        index = cfg.knowledge_dir / INDEX_FILE
        return {
            "name": cfg.name,
            "root": str(cfg.root),
            "structure": structure,
            "source_directories": [path for path in cfg.code_paths if (cfg.root / path).exists()],
            "knowledge": {
                "directory": cfg.rel(cfg.knowledge_dir),
                "entry_point": cfg.rel(index) if index.is_file() else None,
                "okf_version": self.bundle.declared_version,
                "concepts": len(concepts),
                "by_category": dict(sorted(categories.items())),
                "category_indexes": [
                    cfg.rel(path)
                    for path in sorted(cfg.knowledge_dir.glob(f"*/{INDEX_FILE}"))
                    if path.is_file() and not path.parent.name.startswith(".")
                ],
            },
            "tasks": {
                "directory": cfg.rel(cfg.tasks_dir),
                "index": cfg.rel(self.tasks.index_path) if self.tasks.index_path.is_file() else None,
                "by_status": {status: statuses.get(status, 0) for status in TASK_STATUSES},
                "archived": sum(1 for task in self.tasks.tasks if task.archived),
                "epics": len(self.tasks.epics),
                "in_progress": [brief(task) for task in open_tasks if task.status == "in_progress"],
                "blocked": [brief(task) for task in open_tasks if task.status == "blocked"],
                "ready": [brief(task) for task in self.tasks.ready()],
            },
            "instructions": instructions,
        }


def render_context(context: dict) -> str:
    lines = [f"# {context['name']}", "", f"Root: {context['root']}", "", "## Structure"]
    for item in context["structure"]:
        mark = "" if item["exists"] else "  (missing)"
        lines.append(f"- {item['path']}: {item['description']}{mark}")
    lines += ["", "## Source directories (searched by `project search --in code`)"]
    lines += [f"- {path}" for path in context["source_directories"]]
    knowledge = context["knowledge"]
    lines += ["", "## Knowledge (OKF)"]
    lines.append(f"- Entry point: {knowledge['entry_point'] or '(no index.md)'}")
    lines.append(f"- OKF version: {knowledge['okf_version'] or '(not declared)'}")
    categories = ", ".join(f"{name} {count}" for name, count in knowledge["by_category"].items()) or "none"
    lines.append(f"- Concepts: {knowledge['concepts']} ({categories})")
    lines += [f"- {path}" for path in knowledge["category_indexes"]]
    tasks = context["tasks"]
    lines += ["", "## Tasks"]
    lines.append(f"- Index: {tasks['index'] or '(no index.md)'}")
    counts = ", ".join(f"{status} {count}" for status, count in tasks["by_status"].items())
    lines.append(f"- By status: {counts}; archived {tasks['archived']}; epics {tasks['epics']}")
    for key, title in (("in_progress", "In progress"), ("blocked", "Blocked"), ("ready", "Ready to start")):
        items = tasks[key]
        lines.append(f"- {title}: {len(items)}")
        lines += [f"  - {item['id']} [{item['priority']}] {item['title']}" for item in items[:10]]
    lines += ["", "## Development instructions"]
    for item in context["instructions"]:
        if not item["exists"]:
            lines.append(f"- {item['path']} (missing)")
            continue
        lines.append(f"- {item['path']}: " + ("; ".join(item["headings"]) or "(no ## headings)"))
    lines += ["", "Run `project --help` for the commands."]
    return "\n".join(lines)
