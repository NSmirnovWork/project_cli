from __future__ import annotations

import json
from datetime import datetime
from datetime import timezone
from pathlib import Path

from conftest import write

from project_cli import frontmatter
from project_cli.okf import Bundle
from project_cli.okf import iter_links
from project_cli.okf import trust_tier


def messages(bundle: Bundle) -> list[str]:
    return [issue.message for issue in bundle.validate(now=datetime(2026, 11, 28, tzinfo=timezone.utc))]


def test_frontmatter_keeps_timestamps_as_strings():
    document = frontmatter.parse("---\ntype: X\ngenerated: { by: a/1, at: 2026-06-30T14:00:00Z }\n---\nBody\n")
    assert document.meta["generated"]["at"] == "2026-06-30T14:00:00Z"
    assert document.body == "Body\n"
    assert document.body_line == 5
    assert "at: 2026-06-30T14:00:00Z" in frontmatter.dump({"at": "2026-06-30T14:00:00Z"}, "")


def test_frontmatter_errors():
    assert frontmatter.parse("No frontmatter\n").meta is None
    for text in ("---\ntype: [x\n---\n", "---\n- a\n---\n", "---\ntype: X\n"):
        try:
            frontmatter.parse(text)
        except frontmatter.FrontmatterError:
            continue
        raise AssertionError(text)


def test_parse_bundle(workspace: Path):
    bundle = Bundle(workspace / "okf", workspace)
    assert sorted(bundle.concepts) == ["architecture/match-lifecycle", "guides/testing"]
    concept = bundle.get("/architecture/match-lifecycle.md")
    assert concept.type == "Architecture"
    assert concept.status == "draft"
    assert bundle.get("guides/testing").status == "stable"
    assert bundle.declared_version == "0.2"
    links = bundle.links(concept)
    assert links.concepts == ["guides/testing"]
    assert links.files == ["src/match.py"]
    assert bundle.backlinks(concept) == ["guides/testing"]


def test_valid_bundle_has_no_issues(workspace: Path):
    assert messages(Bundle(workspace / "okf", workspace)) == []


def test_trust_tiers():
    assert trust_tier({}) == "unverified"
    assert trust_tier({"verified": {"by": "process:ci", "at": "2026-01-01T00:00:00Z"}}) == "machine-confirmed"
    assert trust_tier({"verified": [{"by": "process:ci"}, {"by": "human:ann"}]}) == "human-reviewed"


def test_links_ignore_code():
    body = "See [a](a.md).\n\n```\n[b](b.md)\n```\n\nAnd `[c](c.md)` and ![img](d.png).\n"
    assert [link.target for link in iter_links(body)] == ["a.md", "d.png"]
    assert [link.line for link in iter_links(body, 10)] == [10, 16]


def test_validation_of_metadata(workspace: Path):
    write(
        workspace / "okf" / "domain" / "bad.md",
        "---\ntitle: Bad\nstatus: active\ncustom: 1\ntags: wrong\nstale_after: 2026-01-01\n"
        "generated: { by: someone, at: yesterday }\nverified: { by: human:ann }\n"
        "sources:\n  - id: a\n    resource: ../../src/none.py\n  - id: a\n    title: no resource\n---\n\nText.[^zz]\n",
    )
    found = messages(Bundle(workspace / "okf", workspace))
    expected = [
        "The required field 'type' is missing",
        "The field 'description' is missing",
        "The status 'active' is not valid",
        "The field 'custom' is not defined in OKF",
        "The field 'tags' must be a list",
        "'stale_after' must be an ISO 8601",
        "The actor 'someone'",
        "'generated.at' must be an ISO 8601",
        "'verified[1].at' must be an ISO 8601",
        "The path in 'sources[1].resource' does not exist",
        "The source id 'a' is used more than one time",
        "The source 2 has no 'resource'",
        "The footnote '[^zz]'",
    ]
    for text in expected:
        assert any(text in message for message in found), (text, found)


def test_validation_of_links_and_index(workspace: Path):
    concept = workspace / "okf" / "guides" / "testing.md"
    concept.write_text(
        concept.read_text(encoding="utf-8") + "\nSee [missing](/domain/none.md) and [web](https://x.y).\n",
        encoding="utf-8",
    )
    write(workspace / "okf" / "guides" / "index.md", "---\ntype: X\n---\n# Guides\n")
    found = messages(Bundle(workspace / "okf", workspace))
    assert any("The link target does not exist: /domain/none.md" in m for m in found)
    assert any("below the bundle root must not have frontmatter" in m for m in found)
    assert any("'guides/testing' is not listed" in m for m in found)
    assert not any("https://x.y" in m for m in found)


def test_stale_and_deprecated(workspace: Path):
    path = workspace / "okf" / "guides" / "testing.md"
    text = path.read_text(encoding="utf-8").replace("type: Guide", "type: Guide\nstale_after: 2026-01-01T00:00:00Z")
    path.write_text(text, encoding="utf-8")
    other = workspace / "okf" / "architecture" / "match-lifecycle.md"
    other.write_text(other.read_text(encoding="utf-8").replace("status: draft", "status: deprecated"), encoding="utf-8")
    found = messages(Bundle(workspace / "okf", workspace))
    assert any("stale since 2026-01-01" in m for m in found)
    assert any("links to the deprecated concept 'architecture/match-lifecycle'" in m for m in found)


def test_duplicate_ids_and_titles(workspace: Path):
    write(workspace / "okf" / "guides" / "Testing.md", "---\ntype: Guide\ntitle: Testing\n---\n")
    bundle = Bundle(workspace / "okf", workspace)
    found = messages(bundle)
    if len(bundle.concepts) == 3:  # a case-sensitive file system keeps both files
        assert any("differs only in letter case" in m for m in found)
        assert any("More than one concept has this title" in m for m in found)


def test_missing_frontmatter_and_log(workspace: Path):
    write(workspace / "okf" / "guides" / "plain.md", "No frontmatter.\n")
    write(workspace / "okf" / "log.md", "# Log\n\n## 2026-01-01\n\n## 2026-02-01\n\n## yesterday\n")
    found = messages(Bundle(workspace / "okf", workspace))
    assert any("no YAML frontmatter block" in m for m in found)
    assert any("not in order" in m for m in found)
    assert any("'yesterday' is not a YYYY-MM-DD date" in m for m in found)


def test_knowledge_cli(workspace: Path, cli):
    listing = json.loads(cli("knowledge", "list", "--json").stdout)
    assert [item["id"] for item in listing] == ["architecture/match-lifecycle", "guides/testing"]
    assert (
        json.loads(cli("knowledge", "list", "--status", "draft", "--json").stdout)[0]["id"]
        == "architecture/match-lifecycle"
    )
    shown = json.loads(cli("knowledge", "show", "architecture/match-lifecycle", "--json").stdout)
    assert shown["backlinks"] == ["guides/testing"]
    assert "Trust tier: unverified" in cli("knowledge", "show", "guides/testing").stdout
    assert "does not exist" in cli("knowledge", "show", "domain/none", expect=1).stderr
    result = json.loads(cli("knowledge", "search", "lifecycle states", "--json").stdout)
    assert [item["path"] for item in result["results"]] == ["okf/architecture/match-lifecycle.md"]
    assert "OK" in cli("knowledge", "validate").stdout


def test_knowledge_validate_fails_with_errors(workspace: Path, cli):
    write(workspace / "okf" / "guides" / "bad.md", "---\ntitle: X\n---\n")
    result = cli("knowledge", "validate", expect=1)
    assert "error: okf/guides/bad.md" in result.stdout
    assert "FAILED" in result.stdout


def test_knowledge_index_command(workspace: Path, cli):
    write(workspace / "okf" / "guides" / "new.md", "---\ntype: Guide\ntitle: New guide\ndescription: D.\n---\n")
    assert "wrote okf/guides/index.md" in cli("knowledge", "index").stdout
    assert "[New guide](new.md) - D." in (workspace / "okf" / "guides" / "index.md").read_text(encoding="utf-8")
    assert "All index files are current." in cli("knowledge", "index").stdout


def test_dot_directories_are_skipped(workspace: Path, cli):
    okf = workspace / "okf"
    (okf / ".git" / "objects" / "ab").mkdir(parents=True)
    (okf / ".git" / "refs").mkdir()
    write(okf / ".git" / "description.md", "Not a concept.\n")
    write(okf / ".hidden" / "index.md", "# Hidden\n")
    write(okf / "guides" / ".cache" / "note.md", "No frontmatter.\n")
    cli("knowledge", "index")
    assert not [path for path in (okf / ".git").rglob("index.md")]
    assert not (okf / "guides" / ".cache" / "index.md").exists()
    assert ".git" not in (okf / "index.md").read_text(encoding="utf-8")
    assert ".cache" not in (okf / "guides" / "index.md").read_text(encoding="utf-8")
    found = messages(Bundle(okf, workspace))
    assert not any(".git" in m or ".hidden" in m or ".cache" in m for m in found)
    assert "OK" in cli("knowledge", "validate").stdout
