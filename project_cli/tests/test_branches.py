from __future__ import annotations

import shutil
import subprocess
from datetime import datetime
from datetime import timezone
from pathlib import Path

import pytest
from conftest import CONCEPT
from conftest import describe
from conftest import write

from project_cli import branches as branches_module
from project_cli.branches import BranchPaths
from project_cli.branches import branch_tags
from project_cli.okf import Bundle
from project_cli.tasks import TaskStore

pytestmark = pytest.mark.skipif(shutil.which("git") is None, reason="git is not installed")


def git(repo: Path, *args: str) -> None:
    subprocess.run(
        ["git", "-C", str(repo), "-c", "user.name=t", "-c", "user.email=t@example.com", *args],
        check=True,
        capture_output=True,
    )


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A workspace with a repository `app`: `master` is checked out, `standalone` has app/standalone.py."""
    branches_module.clear_cache()
    app = tmp_path / "app"
    write(app / "common.py", "x = 1\n")
    git(app, "init", "-q", "-b", "master")
    git(app, "add", ".")
    git(app, "commit", "-q", "-m", "common")
    git(app, "checkout", "-q", "-b", "standalone")
    write(app / "standalone" / "main.py", "y = 2\n")
    git(app, "add", ".")
    git(app, "commit", "-q", "-m", "standalone")
    git(app, "checkout", "-q", "master")
    yield tmp_path
    branches_module.clear_cache()


def test_branch_tags():
    assert branch_tags(["standalone", "branch:standalone", "branch:", "branch: x "]) == ("standalone", "x")


def test_path_in_the_working_tree(repo: Path):
    check = BranchPaths(repo, ("master", "standalone")).check(repo / "app" / "common.py")
    assert check.found and check.describe("p") is None


def test_path_only_on_another_branch_warns(repo: Path):
    check = BranchPaths(repo, ("master", "standalone")).check(repo / "app" / "standalone" / "main.py")
    assert check.found and check.only_on == ("standalone",)
    message = check.describe("app/standalone/main.py")
    assert "only on branch 'standalone' of app" in message and "'master'" in message
    # A directory of the branch is found too.
    assert BranchPaths(repo, ("standalone",)).check(repo / "app" / "standalone").found


def test_path_on_the_requested_branch(repo: Path):
    paths = BranchPaths(repo, ("master", "standalone"))
    check = paths.check(repo / "app" / "standalone" / "main.py", ("standalone",))
    assert check.found and check.describe("p") is None
    missing = paths.check(repo / "app" / "nothing.py", ("standalone",))
    assert not missing.found and "branch 'standalone'" in missing.describe("p")


def test_path_missing_everywhere_and_unknown_branches(repo: Path):
    assert not BranchPaths(repo, ("master", "standalone")).check(repo / "app" / "nothing.py").found
    # Branches that are not configured are not searched without a request.
    assert not BranchPaths(repo, ("master",)).check(repo / "app" / "standalone" / "main.py").found
    # A requested branch that the repository does not have cannot hold the path.
    assert not BranchPaths(repo).check(repo / "app" / "standalone" / "main.py", ("release",)).found


def test_paths_outside_a_repository(repo: Path):
    write(repo / "notes.md", "n\n")
    paths = BranchPaths(repo, ("standalone",))
    assert paths.check(repo / "notes.md").found
    assert not paths.check(repo / "missing.md", ("standalone",)).found


def concept(sources: str, tags: str = "[match]") -> str:
    return (
        CONCEPT.format(title="Match", description="Match.")
        .replace("tags: [match]", f"tags: {tags}")
        .replace("  - id: code\n    resource: ../../src/match.py\n", sources)
    )


def bundle_messages(workspace: Path) -> list[str]:
    bundle = Bundle(workspace / "okf", workspace, ("master", "standalone"))
    return [
        f"{issue.level}: {issue.message}" for issue in bundle.validate(now=datetime(2026, 11, 28, tzinfo=timezone.utc))
    ]


def test_bundle_branch_tag_and_source_branch(workspace: Path):
    branches_module.clear_cache()
    app = workspace / "app"
    write(app / "common.py", "x = 1\n")
    git(app, "init", "-q", "-b", "master")
    git(app, "add", ".")
    git(app, "commit", "-q", "-m", "common")
    git(app, "checkout", "-q", "-b", "standalone")
    write(app / "only.py", "y = 2\n")
    git(app, "add", ".")
    git(app, "commit", "-q", "-m", "only")
    git(app, "checkout", "-q", "master")
    target = workspace / "okf" / "architecture" / "match-lifecycle.md"
    plain = "  - id: code\n    resource: ../../app/only.py\n"

    write(target, concept(plain))
    found = bundle_messages(workspace)
    assert any(m.startswith("warning:") and "only on branch 'standalone'" in m for m in found)
    assert not any(m.startswith("error:") and "only.py" in m for m in found)

    write(target, concept(plain, '[match, "branch:standalone"]'))
    assert not any("only.py" in m for m in bundle_messages(workspace))

    write(target, concept(plain + "    branch: standalone\n"))
    found = bundle_messages(workspace)
    assert not any("only.py" in m or "'branch'" in m for m in found)

    write(target, concept("  - id: code\n    resource: ../../app/gone.py\n    branch: standalone\n"))
    assert any(m.startswith("error:") and "gone.py" in m for m in bundle_messages(workspace))
    branches_module.clear_cache()


def test_task_sources_use_the_branch_tag(repo: Path):
    store = TaskStore(repo / ".tasks", repo, areas=("app",), branches=("master", "standalone"))
    task = store.create(
        title="Standalone work",
        task_type="feature",
        area="app",
        description=describe("Do it."),
        criteria=["Done."],
        tags=["branch:standalone"],
        sources=["app/standalone/main.py"],
    )
    assert not [issue for issue in store.validate() if "main.py" in issue.message]
    with pytest.raises(Exception, match="exists only on branch standalone of app"):
        store.create(
            title="Untagged",
            task_type="feature",
            area="app",
            description=describe("Do it."),
            criteria=["Done."],
            sources=["app/standalone/main.py"],
        )
    store.update(task.id, remove_tags=["branch:standalone"])
    store = TaskStore(repo / ".tasks", repo, areas=("app",), branches=("master", "standalone"))
    issues = [issue for issue in store.validate() if "main.py" in issue.message]
    assert [issue.level for issue in issues] == ["warning"]
