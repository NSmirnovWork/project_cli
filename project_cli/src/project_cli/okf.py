"""Read and validate an Open Knowledge Format (OKF) v0.2 bundle.

Specification: https://github.com/GoogleCloudPlatform/knowledge-catalog/blob/main/okf/SPEC.md
"""

from __future__ import annotations

import re
import urllib.parse
from collections.abc import Iterator
from dataclasses import dataclass
from datetime import datetime
from datetime import timezone
from pathlib import Path

from . import frontmatter
from .branches import BranchPaths
from .branches import branch_tags
from .config import ProjectError
from .issues import ERROR
from .issues import WARNING
from .issues import Issue

OKF_VERSION = "0.2"
INDEX_FILE = "index.md"
LOG_FILE = "log.md"
RESERVED_FILES = (INDEX_FILE, LOG_FILE)
LIFECYCLE_STATUSES = ("draft", "stable", "deprecated")
DEFAULT_STATUS = "stable"
TRUST_TIERS = ("unverified", "machine-confirmed", "human-reviewed")

# The frontmatter keys that OKF v0.2 defines (sections 4.1, 5 and 10).
OKF_KEYS = frozenset(
    {
        "type",
        "title",
        "description",
        "resource",
        "tags",
        "sources",
        "usage_window",
        "generated",
        "verified",
        "status",
        "stale_after",
        "runtime",
        "parameters",
        "computation",
        "executor",
        "attester",
    }
)
SOURCE_KEYS = frozenset({"id", "resource", "title", "author", "usage_count", "last_modified", "usage_window"})
# Source keys that this project adds to OKF. `branch` names the git branch that holds the resource.
PROJECT_SOURCE_KEYS = frozenset({"branch"})
# This project requires these keys in addition to the OKF `type` key.
PROJECT_REQUIRED_KEYS = ("title", "description", "generated")

LINK_RE = re.compile(r"!?\[(?P<text>[^\]]*)\]\((?P<target><[^>]*>|[^)\s]+)(?:\s+(?:\"[^\"]*\"|'[^']*'))?\)")
FOOTNOTE_RE = re.compile(r"\[\^(?P<label>[^\]\s]+)\]")
FENCE_RE = re.compile(r"^\s{0,3}(`{3,}|~{3,})")
INLINE_CODE_RE = re.compile(r"(`+)(?:(?!\1).)*?\1")
SCHEME_RE = re.compile(r"^[a-zA-Z][a-zA-Z0-9+.-]*:")
LOG_DATE_RE = re.compile(r"^##\s+(?P<date>\S.*?)\s*$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


@dataclass(frozen=True)
class Link:
    line: int
    text: str
    target: str


def iter_links(body: str, first_line: int = 1) -> Iterator[Link]:
    """Yield the inline Markdown links of a body. Ignore links in fenced code blocks and in code spans."""
    fence: str | None = None
    for offset, line in enumerate(body.split("\n")):
        match = FENCE_RE.match(line)
        if match:
            marker = match.group(1)
            if fence is None:
                fence = marker[0] * 3
            elif marker.startswith(fence):
                fence = None
            continue
        if fence:
            continue
        clean = INLINE_CODE_RE.sub(lambda m: " " * len(m.group(0)), line)
        for link in LINK_RE.finditer(clean):
            yield Link(first_line + offset, link.group("text"), link.group("target").strip("<>"))


def iter_footnotes(body: str) -> Iterator[str]:
    for match in FOOTNOTE_RE.finditer(body):
        yield match.group("label")


def is_external(target: str) -> bool:
    return bool(SCHEME_RE.match(target))


def resolve_target(target: str, document: Path, bundle_root: Path) -> Path | None:
    """Return the local path of a link target, or None for external URLs and in-page anchors.

    A target that starts with "/" is relative to the bundle root (OKF section 6.1). Other targets are relative
    to the directory of the document.
    """
    if not target or target.startswith("#") or is_external(target):
        return None
    path_part = urllib.parse.unquote(target.split("#", 1)[0].split("?", 1)[0])
    if not path_part:
        return None
    if path_part.startswith("/"):
        return (bundle_root / path_part.lstrip("/")).resolve()
    return (document.parent / path_part).resolve()


def is_path_value(value: str) -> bool:
    """A path-valued field may also hold a scope descriptor (OKF section 5.1). A descriptor has spaces."""
    return bool(value) and not is_external(value) and not any(char.isspace() for char in value)


def is_hidden(path: Path, root: Path) -> bool:
    """Return True when a path below root is in or is a dot directory or dot file (e.g. .git)."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return False
    return any(part.startswith(".") for part in parts)


def trust_tier(meta: dict) -> str:
    """Derive the trust tier from the `verified` field (OKF section 5.3)."""
    verified = meta.get("verified")
    if not verified:
        return "unverified"
    events = [verified] if isinstance(verified, dict) else verified if isinstance(verified, list) else []
    actors = [str(event.get("by", "")) for event in events if isinstance(event, dict)]
    if any(actor.startswith("human:") for actor in actors):
        return "human-reviewed"
    return "machine-confirmed" if actors else "unverified"


@dataclass
class Concept:
    id: str
    path: Path
    meta: dict
    body: str
    body_line: int

    @property
    def type(self) -> str:
        value = self.meta.get("type")
        return value.strip() if isinstance(value, str) else ""

    @property
    def title(self) -> str:
        value = self.meta.get("title")
        if isinstance(value, str) and value.strip():
            return value.strip()
        return self.id.rsplit("/", 1)[-1].replace("-", " ").replace("_", " ").capitalize()

    @property
    def description(self) -> str:
        value = self.meta.get("description")
        return value.strip() if isinstance(value, str) else ""

    @property
    def tags(self) -> list[str]:
        value = self.meta.get("tags")
        return [str(tag) for tag in value] if isinstance(value, list) else []

    @property
    def status(self) -> str:
        value = self.meta.get("status")
        return str(value) if value is not None else DEFAULT_STATUS

    @property
    def category(self) -> str:
        return self.id.split("/", 1)[0] if "/" in self.id else ""

    @property
    def trust_tier(self) -> str:
        return trust_tier(self.meta)

    def summary(self, rel: str) -> dict:
        return {
            "id": self.id,
            "path": rel,
            "type": self.type,
            "title": self.title,
            "description": self.description,
            "status": self.status,
            "tags": self.tags,
            "trust_tier": self.trust_tier,
        }


@dataclass
class ConceptLinks:
    concepts: list[str]
    files: list[str]
    external: list[str]


class Bundle:
    """An OKF bundle: a directory tree of Markdown concept files."""

    def __init__(self, root: Path, workspace_root: Path, branches: tuple[str, ...] = ()):
        self.root = root.resolve()
        self.workspace_root = workspace_root.resolve()
        self.paths = BranchPaths(self.workspace_root, branches)
        self.concepts: dict[str, Concept] = {}
        self.reserved: dict[Path, frontmatter.Document | None] = {}
        self.load_issues: list[Issue] = []
        self.declared_version: str | None = None
        if self.root.is_dir():
            self._load()

    @property
    def exists(self) -> bool:
        return self.root.is_dir()

    def rel(self, path: Path) -> str:
        try:
            return path.resolve().relative_to(self.workspace_root).as_posix()
        except ValueError:
            return path.as_posix()

    def concept_id(self, path: Path) -> str:
        return path.resolve().relative_to(self.root).with_suffix("").as_posix()

    def _markdown_files(self) -> list[Path]:
        return sorted(path for path in self.root.rglob("*.md") if path.is_file() and not is_hidden(path, self.root))

    def _load(self) -> None:
        for path in self._markdown_files():
            try:
                document = frontmatter.read(path)
            except (frontmatter.FrontmatterError, UnicodeDecodeError) as exc:
                self.load_issues.append(Issue(ERROR, self.rel(path), f"Cannot read the frontmatter: {exc}."))
                if path.name in RESERVED_FILES:
                    self.reserved[path] = None
                continue
            if path.name in RESERVED_FILES:
                self.reserved[path] = document
                if path.parent == self.root and path.name == INDEX_FILE and document.meta:
                    version = document.meta.get("okf_version")
                    self.declared_version = str(version) if version is not None else None
                continue
            if document.meta is None:
                self.load_issues.append(
                    Issue(ERROR, self.rel(path), "The concept has no YAML frontmatter block (OKF section 11).")
                )
                continue
            concept = Concept(self.concept_id(path), path.resolve(), document.meta, document.body, document.body_line)
            self.concepts[concept.id] = concept

    def get(self, reference: str) -> Concept:
        concept_id = reference.strip().replace("\\", "/").lstrip("/")
        bundle_prefix = self.root.name + "/"
        if concept_id.startswith(bundle_prefix) and concept_id not in self.concepts:
            concept_id = concept_id[len(bundle_prefix) :]
        if concept_id.endswith(".md"):
            concept_id = concept_id[:-3]
        concept = self.concepts.get(concept_id)
        if concept is None:
            raise ProjectError(f"The knowledge concept '{reference}' does not exist. Run `project knowledge list`.")
        return concept

    def select(
        self,
        *,
        types: tuple[str, ...] = (),
        statuses: tuple[str, ...] = (),
        tags: tuple[str, ...] = (),
        categories: tuple[str, ...] = (),
    ) -> list[Concept]:
        types_lower = {value.lower() for value in types}
        result = []
        for concept in self.concepts.values():
            if types_lower and concept.type.lower() not in types_lower:
                continue
            if statuses and concept.status not in statuses:
                continue
            if tags and not set(tags).issubset(concept.tags):
                continue
            if categories and concept.category not in categories:
                continue
            result.append(concept)
        return sorted(result, key=lambda concept: concept.id)

    def links(self, concept: Concept) -> ConceptLinks:
        concepts: list[str] = []
        files: list[str] = []
        external: list[str] = []
        for link in iter_links(concept.body, concept.body_line):
            if is_external(link.target):
                external.append(link.target)
                continue
            target = resolve_target(link.target, concept.path, self.root)
            if target is None:
                continue
            if target.suffix == ".md" and target.is_relative_to(self.root) and target.name not in RESERVED_FILES:
                concepts.append(self.concept_id(target))
            else:
                files.append(self.rel(target))
        return ConceptLinks(_unique(concepts), _unique(files), _unique(external))

    def backlinks(self, concept: Concept) -> list[str]:
        return sorted(other.id for other in self.concepts.values() if concept.id in self.links(other).concepts)

    # Validation

    def validate(self, now: datetime | None = None) -> list[Issue]:
        now = now or datetime.now(timezone.utc)
        if not self.exists:
            return [Issue(ERROR, self.rel(self.root), "The knowledge directory does not exist.")]
        issues = list(self.load_issues)
        for concept in self.concepts.values():
            issues.extend(self._validate_concept(concept, now))
        issues.extend(self._validate_identifiers())
        for path, document in sorted(self.reserved.items()):
            if document is None:
                continue
            if path.name == INDEX_FILE:
                issues.extend(self._validate_index(path, document))
            else:
                issues.extend(self._validate_log(path, document))
        if (self.root / INDEX_FILE).is_file() is False:
            issues.append(Issue(WARNING, self.rel(self.root), f"The bundle has no root {INDEX_FILE} file."))
        return issues

    def _validate_concept(self, concept: Concept, now: datetime) -> list[Issue]:
        rel = self.rel(concept.path)
        meta = concept.meta
        issues: list[Issue] = []

        def error(message: str, line: int | None = None) -> None:
            issues.append(Issue(ERROR, rel, message, line))

        def warning(message: str, line: int | None = None) -> None:
            issues.append(Issue(WARNING, rel, message, line))

        value = meta.get("type")
        if not isinstance(value, str) or not value.strip():
            error("The required field 'type' is missing or empty (OKF section 4.1).")
        for key in PROJECT_REQUIRED_KEYS:
            if key not in meta or meta.get(key) in (None, "", [], {}):
                error(f"The field '{key}' is missing. This project requires it.")
        for key in ("title", "description", "resource"):
            if key in meta and not isinstance(meta[key], str):
                error(f"The field '{key}' must be a string.")
        for key in sorted(set(meta) - OKF_KEYS):
            warning(
                f"The field '{key}' is not defined in OKF v{OKF_VERSION}. Remove it, or record why it is necessary."
            )

        if "tags" in meta and (
            not isinstance(meta["tags"], list) or not all(isinstance(tag, str) and tag for tag in meta["tags"])
        ):
            error("The field 'tags' must be a list of strings.")
        if "status" in meta and meta["status"] not in LIFECYCLE_STATUSES:
            error(f"The status '{meta['status']}' is not valid. Use one of: {', '.join(LIFECYCLE_STATUSES)}.")
        if "stale_after" in meta:
            stale_after = meta["stale_after"]
            if not frontmatter.is_timestamp(stale_after):
                error("The field 'stale_after' must be an ISO 8601 datetime with a UTC offset (OKF section 5).")
            elif datetime.fromisoformat(str(stale_after).replace("Z", "+00:00")) <= now:
                warning(f"The concept is stale since {stale_after}. Check it against the source, then update it.")

        issues.extend(self._validate_generated(rel, meta))
        issues.extend(self._validate_verified(rel, meta))
        source_ids = self._validate_sources(concept, rel, issues)
        for label in sorted(set(iter_footnotes(concept.body))):
            if label not in source_ids:
                warning(f"The footnote '[^{label}]' has no matching 'sources' entry with that id (OKF section 5.1).")

        branches = branch_tags(concept.tags)
        for key in ("resource", "computation"):
            if isinstance(meta.get(key), str):
                issues.extend(self._check_path_value(concept.path, rel, key, meta[key], branches))
        for key in ("executor", "attester"):
            block = meta.get(key)
            if isinstance(block, dict) and isinstance(block.get("resource"), str):
                issues.extend(self._check_path_value(concept.path, rel, f"{key}.resource", block["resource"], branches))

        issues.extend(self._check_links(concept.path, rel, concept.body, concept.body_line, branches))
        if concept.status != "deprecated":
            for target in self.links(concept).concepts:
                other = self.concepts.get(target)
                if other is not None and other.status == "deprecated":
                    warning(f"The concept links to the deprecated concept '{target}'.")
        return issues

    @staticmethod
    def _check_actor(rel: str, field: str, actor: object) -> list[Issue]:
        if not isinstance(actor, str) or not actor.strip():
            return [Issue(ERROR, rel, f"The field '{field}' must be an actor string (OKF section 7).")]
        if not (actor.startswith(("human:", "process:")) or "/" in actor):
            return [
                Issue(
                    WARNING,
                    rel,
                    f"The actor '{actor}' in '{field}' does not use the form "
                    "'<producer>/<version>', 'human:<id>', or 'process:<id>' (OKF section 7).",
                )
            ]
        return []

    def _validate_generated(self, rel: str, meta: dict) -> list[Issue]:
        if "generated" not in meta or meta["generated"] in (None, {}):
            return []
        generated = meta["generated"]
        if not isinstance(generated, dict):
            return [Issue(ERROR, rel, "The field 'generated' must be a mapping with 'by' and 'at' (OKF section 5.2).")]
        issues = self._check_actor(rel, "generated.by", generated.get("by"))
        if "at" in generated and not frontmatter.is_timestamp(generated["at"]):
            issues.append(Issue(ERROR, rel, "The field 'generated.at' must be an ISO 8601 datetime with a UTC offset."))
        return issues

    def _validate_verified(self, rel: str, meta: dict) -> list[Issue]:
        if "verified" not in meta:
            return []
        verified = meta["verified"]
        events = [verified] if isinstance(verified, dict) else verified
        if not isinstance(events, list):
            return [
                Issue(ERROR, rel, "The field 'verified' must be a mapping or a list of mappings (OKF section 5.2).")
            ]
        issues: list[Issue] = []
        for number, event in enumerate(events, start=1):
            if not isinstance(event, dict):
                issues.append(
                    Issue(ERROR, rel, f"The verification event {number} must be a mapping with 'by' and 'at'.")
                )
                continue
            issues.extend(self._check_actor(rel, f"verified[{number}].by", event.get("by")))
            if not frontmatter.is_timestamp(event.get("at")):
                issues.append(
                    Issue(
                        ERROR, rel, f"The field 'verified[{number}].at' must be an ISO 8601 datetime with a UTC offset."
                    )
                )
        return issues

    def _validate_sources(self, concept: Concept, rel: str, issues: list[Issue]) -> set[str]:
        sources = concept.meta.get("sources")
        if sources is None:
            return set()
        if not isinstance(sources, list):
            issues.append(Issue(ERROR, rel, "The field 'sources' must be a list of mappings (OKF section 5.1)."))
            return set()
        ids: set[str] = set()
        document_branches = branch_tags(concept.tags)
        for number, source in enumerate(sources, start=1):
            if not isinstance(source, dict):
                issues.append(Issue(ERROR, rel, f"The source {number} must be a mapping."))
                continue
            branch = source.get("branch")
            if branch is not None and (not isinstance(branch, str) or not branch.strip()):
                issues.append(Issue(ERROR, rel, f"The field 'sources[{number}].branch' must be a branch name."))
                branch = None
            branches = (*document_branches, branch.strip()) if branch else document_branches
            resource = source.get("resource")
            if not isinstance(resource, str) or not resource.strip():
                issues.append(Issue(ERROR, rel, f"The source {number} has no 'resource' (OKF section 5.1)."))
            else:
                issues.extend(
                    self._check_path_value(concept.path, rel, f"sources[{number}].resource", resource, branches)
                )
            source_id = source.get("id")
            if source_id is not None:
                if str(source_id) in ids:
                    issues.append(Issue(ERROR, rel, f"The source id '{source_id}' is used more than one time."))
                ids.add(str(source_id))
            for key in sorted(set(source) - SOURCE_KEYS - PROJECT_SOURCE_KEYS):
                issues.append(Issue(WARNING, rel, f"The source field '{key}' is not defined in OKF v{OKF_VERSION}."))
            if "last_modified" in source and not frontmatter.is_timestamp(source["last_modified"]):
                issues.append(
                    Issue(ERROR, rel, f"The field 'sources[{number}].last_modified' must be an ISO 8601 datetime.")
                )
        return ids

    def _check_path_value(
        self, document: Path, rel: str, field: str, value: str, branches: tuple[str, ...] = ()
    ) -> list[Issue]:
        if not is_path_value(value):
            return []
        target = resolve_target(value, document, self.root)
        if target is None:
            return []
        check = self.paths.check(target, branches)
        if not check.found:
            return [Issue(ERROR, rel, f"The path in '{field}' does not exist: {value}")]
        if note := check.describe(value):
            return [Issue(WARNING, rel, f"'{field}': {note}")]
        if not target.is_relative_to(self.workspace_root):
            return [Issue(WARNING, rel, f"The path in '{field}' is outside the workspace: {value}")]
        return []

    def _check_links(
        self, document: Path, rel: str, body: str, first_line: int, branches: tuple[str, ...] = ()
    ) -> list[Issue]:
        issues = []
        for link in iter_links(body, first_line):
            target = resolve_target(link.target, document, self.root)
            if target is None:
                continue
            check = self.paths.check(target, branches)
            if not check.found:
                issues.append(Issue(ERROR, rel, f"The link target does not exist: {link.target}", link.line))
            elif note := check.describe(link.target):
                issues.append(Issue(WARNING, rel, f"Link: {note}", link.line))
            elif not target.is_relative_to(self.workspace_root):
                issues.append(
                    Issue(WARNING, rel, f"The link target is outside the workspace: {link.target}", link.line)
                )
        return issues

    def _validate_identifiers(self) -> list[Issue]:
        issues = []
        by_lower: dict[str, list[Concept]] = {}
        by_title: dict[str, list[Concept]] = {}
        for concept in self.concepts.values():
            by_lower.setdefault(concept.id.lower(), []).append(concept)
            by_title.setdefault(concept.title.strip().lower(), []).append(concept)
        for group in by_lower.values():
            if len(group) > 1:
                names = ", ".join(sorted(concept.id for concept in group))
                for concept in group:
                    issues.append(
                        Issue(ERROR, self.rel(concept.path), f"The concept ID differs only in letter case: {names}.")
                    )
        for group in by_title.values():
            if len(group) > 1:
                names = ", ".join(sorted(concept.id for concept in group))
                for concept in group:
                    issues.append(
                        Issue(WARNING, self.rel(concept.path), f"More than one concept has this title: {names}.")
                    )
        return issues

    def _validate_index(self, path: Path, document: frontmatter.Document) -> list[Issue]:
        rel = self.rel(path)
        issues: list[Issue] = []
        is_root = path.parent == self.root
        if document.meta is not None:
            extra = set(document.meta) - {"okf_version"}
            if not is_root:
                issues.append(
                    Issue(ERROR, rel, "An index.md file below the bundle root must not have frontmatter (OKF 8).")
                )
            elif extra:
                issues.append(
                    Issue(
                        ERROR,
                        rel,
                        f"The root index.md may have only 'okf_version' in its frontmatter: {sorted(extra)}.",
                    )
                )
        if is_root:
            if self.declared_version is None:
                issues.append(Issue(WARNING, rel, f'Declare the OKF version: okf_version: "{OKF_VERSION}" (OKF 12).'))
            elif self.declared_version != OKF_VERSION:
                issues.append(
                    Issue(
                        WARNING,
                        rel,
                        f"The bundle declares OKF {self.declared_version}. This tool checks {OKF_VERSION}.",
                    )
                )
        issues.extend(self._check_links(path, rel, document.body, document.body_line))
        listed = {
            target
            for link in iter_links(document.body)
            if (target := resolve_target(link.target, path, self.root)) is not None
        }
        directory = path.parent.resolve()
        for concept in self.concepts.values():
            if concept.path.parent == directory and concept.path not in listed:
                issues.append(Issue(WARNING, rel, f"The concept '{concept.id}' is not listed in this index."))
        for child in sorted(directory.iterdir()):
            if child.is_dir() and not child.name.startswith(".") and (child / INDEX_FILE).is_file():
                if child.resolve() not in listed and (child / INDEX_FILE).resolve() not in listed:
                    issues.append(Issue(WARNING, rel, f"The directory '{child.name}/' is not listed in this index."))
        return issues

    def _validate_log(self, path: Path, document: frontmatter.Document) -> list[Issue]:
        rel = self.rel(path)
        issues: list[Issue] = []
        if document.meta is not None:
            issues.append(Issue(ERROR, rel, "A log.md file must not have frontmatter (OKF section 9)."))
        dates: list[str] = []
        for offset, line in enumerate(document.body.split("\n")):
            match = LOG_DATE_RE.match(line)
            if not match:
                continue
            value = match.group("date")
            if not DATE_RE.match(value):
                issues.append(
                    Issue(
                        ERROR, rel, f"The log heading '{value}' is not a YYYY-MM-DD date.", document.body_line + offset
                    )
                )
            else:
                dates.append(value)
        if dates != sorted(dates, reverse=True):
            issues.append(Issue(WARNING, rel, "The log dates are not in order, newest first (OKF section 9)."))
        issues.extend(self._check_links(path, rel, document.body, document.body_line))
        return issues

    # Index generation

    def render_index(self, directory: Path) -> str:
        """Render the index.md file of a directory below the bundle root (OKF section 8)."""
        directory = directory.resolve()
        heading = directory.name.replace("-", " ").replace("_", " ").title()
        lines = [f"# {heading}", ""]
        concepts = sorted(
            (concept for concept in self.concepts.values() if concept.path.parent == directory),
            key=lambda concept: concept.title.lower(),
        )
        for concept in concepts:
            entry = f"* [{concept.title}]({concept.path.name})"
            if concept.description:
                entry += f" - {concept.description}"
            if concept.status != DEFAULT_STATUS:
                entry += f" ({concept.status})"
            lines.append(entry)
        children = sorted(child for child in directory.iterdir() if child.is_dir() and not child.name.startswith("."))
        if children:
            lines += ["", "# Subdirectories", ""]
            for child in children:
                lines.append(f"* [{child.name}]({child.name}/)")
        if not concepts and not children:
            lines.append("No concepts yet.")
        return "\n".join(lines) + "\n"

    def write_indexes(self) -> list[Path]:
        """Write index.md in every directory below the bundle root. Return the changed files."""
        changed = []
        directories = (path for path in self.root.rglob("*") if path.is_dir() and not is_hidden(path, self.root))
        for directory in sorted(directories):
            path = directory / INDEX_FILE
            text = self.render_index(directory)
            if not path.is_file() or path.read_text(encoding="utf-8") != text:
                frontmatter.write_text(path, text)
                changed.append(path)
        return changed


def _unique(values: list[str]) -> list[str]:
    return list(dict.fromkeys(values))
