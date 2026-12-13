"""Check paths against the git branches of the workspace repositories.

The workspace holds several git repositories, and some of them have long-lived branches (for example `standalone`)
with files that the other branches do not have. A path that a document or a task names can therefore be missing
from the working tree only because the repository has another branch checked out.

A document or a task says which branch its paths belong to with a tag `branch:<name>`. One OKF source entry can
say it with the field `branch: <name>`. Such a path is valid when it exists in the working tree or on that branch.
A path without a branch is valid when it exists in the working tree. When it exists only on another known branch
(`[git].branches` in project.toml), the validation gives a warning that names the branch.
"""

from __future__ import annotations

import subprocess
from dataclasses import dataclass
from functools import cache
from pathlib import Path

BRANCH_TAG_PREFIX = "branch:"


def branch_tags(tags: list[str]) -> tuple[str, ...]:
    """Return the branch names of the `branch:<name>` tags."""
    return tuple(
        tag[len(BRANCH_TAG_PREFIX) :].strip()
        for tag in tags
        if tag.startswith(BRANCH_TAG_PREFIX) and tag[len(BRANCH_TAG_PREFIX) :].strip()
    )


@dataclass(frozen=True)
class PathCheck:
    """The result of a path check.

    `found` is True when the path is valid. `only_on` names the branches that have the path when it is missing from
    the working tree and no branch was requested. `missing_on` names the requested branches that do not have it.
    `repo` is the repository directory, relative to the workspace root.
    """

    found: bool
    repo: str | None = None
    current: str | None = None
    only_on: tuple[str, ...] = ()
    missing_on: tuple[str, ...] = ()

    def describe(self, value: str) -> str | None:
        """Return the message for a path that is not plainly found, or None."""
        repo = self.repo or "?"
        checkout = f"the checkout is on '{self.current}'" if self.current else "the checkout has no branch"
        if self.found and self.only_on:
            names = ", ".join(f"'{name}'" for name in self.only_on)
            tag = self.only_on[0]
            return (
                f"The path exists only on branch {names} of {repo} ({checkout}): {value}. "
                f"Add the tag 'branch:{tag}' to the document or task, or 'branch: {tag}' to the source entry."
            )
        if not self.found and self.missing_on:
            names = ", ".join(f"'{name}'" for name in self.missing_on)
            return f"The path does not exist in the working tree or on branch {names} of {repo}: {value}"
        return None


class BranchPaths:
    """Look up paths in the working tree and in git branches. Results are cached for one run."""

    def __init__(self, workspace_root: Path, branches: tuple[str, ...] = ()):
        self.workspace_root = workspace_root.resolve()
        self.branches = tuple(branches)

    def check(self, target: Path, branches: tuple[str, ...] = ()) -> PathCheck:
        target = target.resolve()
        repo = self._repo_of(target)
        exists = target.exists()
        if repo is None:
            return PathCheck(found=exists)
        repo_rel = self._rel(repo)
        current = _current_branch(repo)
        if exists:
            return PathCheck(found=True, repo=repo_rel, current=current)
        rel = target.relative_to(repo).as_posix()
        if branches:
            # Requested branches that the repository does not have (e.g. `standalone` in a repository without it)
            # cannot hold the path. The current branch was checked through the working tree.
            if any(name != current and rel in _tree(repo, name) for name in branches):
                return PathCheck(found=True, repo=repo_rel, current=current)
            return PathCheck(found=False, repo=repo_rel, current=current, missing_on=branches)
        others = tuple(name for name in self.branches if name != current and rel in _tree(repo, name))
        return PathCheck(found=bool(others), repo=repo_rel, current=current, only_on=others)

    def _repo_of(self, target: Path) -> Path | None:
        if not target.is_relative_to(self.workspace_root):
            return None
        for directory in (target, *target.parents):
            if directory == self.workspace_root or not directory.is_relative_to(self.workspace_root):
                return None
            if (directory / ".git").exists():
                return directory
        return None

    def _rel(self, path: Path) -> str:
        return path.relative_to(self.workspace_root).as_posix()


def _git(repo: Path, *args: str) -> str | None:
    try:
        result = subprocess.run(
            ["git", "-C", str(repo), *args],
            capture_output=True,
            check=False,
            timeout=30,
        )
    except (OSError, subprocess.SubprocessError):
        return None
    if result.returncode != 0:
        return None
    return result.stdout.decode("utf-8", errors="replace")


@cache
def _current_branch(repo: Path) -> str | None:
    output = _git(repo, "branch", "--show-current")
    if output is None:
        return None
    return output.strip() or None


@cache
def _tree(repo: Path, branch: str) -> frozenset[str]:
    """Return the files and directories of a branch, relative to the repository root. Empty if there is no branch."""
    output = _git(repo, "ls-tree", "-r", "-z", "--name-only", f"refs/heads/{branch}")
    if output is None:
        return frozenset()
    paths: set[str] = set()
    for name in output.split("\0"):
        if not name:
            continue
        paths.add(name)
        parts = name.split("/")
        paths.update("/".join(parts[:index]) for index in range(1, len(parts)))
    return frozenset(paths)


def clear_cache() -> None:
    _current_branch.cache_clear()
    _tree.cache_clear()
