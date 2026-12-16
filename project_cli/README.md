# project CLI

A small CLI for the project knowledge (`okf/`, OKF v0.2) and the task files (`.tasks/`). It reads and writes the files directly. It has no database and no server. It does not depend on Claude Code.

## Run

```sh
uv tool install --editable scripts/project_cli   # puts `project` on the PATH
project --help
```

Without an installation: `scripts/project <command>` (sh) or `scripts\project.cmd <command>` (Windows). Both need `uv`.

The CLI finds the workspace root from `project.toml` in the current directory or a parent directory. Set `PROJECT_ROOT` to use another root.

## Commands

| Command | Action |
|---|---|
| `project context` | Show the structure, the source directories, the knowledge entry points, the task statistics, and the instruction files. |
| `project search QUERY [--in all\|code\|knowledge\|tasks]` | Full-text search. Filters: `--status`, `--tag`, `--type`, `--area`, `--priority`, `--path`, `--regex`, `--include-archive`. |
| `project validate [--strict]` | Validate the knowledge and the tasks. |
| `project knowledge list\|search\|show\|validate\|index` | Read and validate the OKF bundle. `index` writes the category `index.md` files. |
| `project task list\|search\|ready\|show\|create\|update\|complete\|reopen\|archive\|board\|graph\|validate\|index` | Read and change task files. `board` shows a kanban board in the terminal; `graph` prints the dependency graph as Mermaid. |
| `project epic list\|create\|update` | Read and create epics. `update EPIC-001 --status completed` changes the status; `completed` and `cancelled` are refused while the epic has open tasks. |

Most commands have `--json`. Exit codes: 0 = success, 1 = the operation failed or the validation found errors, 2 = incorrect usage.

Search uses ripgrep (`rg`) when it is on the PATH. Set `PROJECT_NO_RG=1` to use the Python fallback. The fallback does not read `.gitignore` files; it uses only `[code].exclude`.

## Kanban board

`project task board` shows the tasks as a read-only kanban board in the terminal (Rich): **Blocked**, **Pending** (waits for a dependency), **Ready** (can start now), **In progress**, and **Done** (the latest closed tasks, archive included). A card shows the ID, priority, title, area, epic, checked criteria (`criteria 2/4`), the unmet dependencies (`waits: ...`) and, for a blocked task, its last note.

Options: `--epic`, `--area`, `--done N` (closed tasks to show, default 5, `0` hides the column), `--watch N` (full-screen, redraws every N seconds until Ctrl+C, so it follows changes made in another terminal).

## Dependency graph

`project task graph` prints the open tasks and their dependencies as a Mermaid flowchart (`flowchart LR`). An arrow goes from a dependency to the task that waits for it; tasks are grouped by epic in subgraphs (`--no-epics` turns that off). Archived dependencies of the shown tasks are drawn as dashed context nodes, and a dependency ID that does not exist as an orange `missing` node. Each node shows its state as text (`ready`, `pending`, `in_progress`, `blocked`, `completed`, `cancelled`) and as a color.

Filters: `--epic`, `--status`, `--area`, `--all` (archived tasks too). Output: plain Mermaid (default), `--markdown` (a ```mermaid block), or `--output FILE` (a Markdown file with the block, for a preview in VS Code or GitHub).

## Archive

Closed tasks are history and live in `.tasks/archive/`:

- `task complete` moves the task to the archive after its checks pass (dependencies completed, all acceptance criteria checked, implementation notes present). `--keep` leaves it in `.tasks/tasks/`.
- `task update --status cancelled` moves the task to the archive. `--keep` leaves it in `.tasks/tasks/`.
- `task reopen TASK-001 [--note ...]` moves a closed task back to `.tasks/tasks/` with the status `pending`.
- `task archive` moves every closed task that is still in `.tasks/tasks/` (for example after `--keep`).

The archive is skipped by `task list`, `task search`, `project search` and the task index (which only counts it). Give `--all` (`task list`, `task search`) or `--include-archive` (`project search`) to include it. `task show` and dependencies still find archived tasks, and the next task ID counts them. `validate` checks only the ID and the closed status of an archived task, because its source paths, concepts, area or epic may no longer exist; it warns about a closed task that is not archived.

## Paths on other branches

The workspace repositories have long-lived branches (`[git].branches` in `project.toml`, e.g. `master` and `standalone`), and a path can be missing from the working tree only because its repository has another branch checked out. Mark which branch a path belongs to:

- Tag a task or an OKF concept `branch:<name>`: its paths are valid when they exist in the working tree or on that branch.
- In an OKF `sources` entry, add `branch: <name>` (a project extension of OKF) for one path.

Without a mark, a path that exists only on another configured branch gives a warning that names the branch; a path that exists nowhere is an error. `task create` / `task update --source` refuse an unmarked path that exists only on another branch. The lookup uses `git ls-tree` on the local branch (`refs/heads/<name>`) of the repository that contains the path.

## Task descriptions

`task create` needs `--description-file <path>` (or `--description`) with the parts `### Context`, `### What to do`, `### Out of scope` and `### How to verify`, each with text, so that a junior developer can do the task. `##` headings are refused. `task update --description-file` replaces the description. `task validate` warns about an open task without the parts; the CLI checks only that they are there, not how good the text is.

## Task file format

```markdown
---
id: TASK-001
title: Add the match timer reset
status: pending          # pending | in_progress | blocked | completed | cancelled
priority: medium         # critical | high | medium | low
type: feature            # feature | bug | refactoring | research | infrastructure | documentation
area: app                # [tasks].areas in project.toml
tags: []
epic: EPIC-001           # optional
depends_on: []           # task IDs
knowledge: []            # OKF concept IDs
sources: []              # paths relative to the workspace root
created: 2026-11-28T08:00:00Z
updated: 2026-11-28T08:00:00Z
---

## Description

## Acceptance criteria

- [ ] A criterion.

## Implementation notes

_None._
```

## Tests

```sh
cd scripts/project_cli
uv run --extra test pytest
```
