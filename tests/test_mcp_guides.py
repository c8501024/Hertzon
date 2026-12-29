"""The design guides (the skills of the Claude plugin) reach every MCP client, and Claude Code with the plugin does
not get them twice."""
import json
import re

import pytest

from hertzon.mcp import guides, protocol, tools
from hertzon.mcp.protocol import Server


@pytest.fixture
def client(monkeypatch, tmp_path):
    """A server as python -m hertzon.mcp builds it; client(name) sets the name of the MCP client."""
    monkeypatch.setenv("HERTZON_MCP_MODE", "file")
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(tmp_path / "claude"))
    monkeypatch.delenv(guides.ENV, raising=False)
    monkeypatch.setattr(guides, "_sent", False)
    srv = Server("hertzon", "test", tools.INSTRUCTIONS, tools.TOOLS, guides.note)
    monkeypatch.setattr(protocol, "_SERVER", srv)

    def connect(name):
        srv.dispatch("initialize", {"clientInfo": {"name": name}})
        return srv
    return connect


def _call(srv, name, **args):
    r = srv.dispatch("tools/call", {"name": name, "arguments": args})
    return [c.get("text", "") for c in r["content"]], r["isError"]


def _names(srv):
    return {t["name"] for t in srv.dispatch("tools/list", {})["tools"]}


def _install_plugin(tmp_path, on=True):
    d = tmp_path / "claude"
    d.mkdir(exist_ok=True)
    (d / "settings.json").write_text(json.dumps({"enabledPlugins": {"hertzon@hertzon": on}}), encoding="utf-8")


def test_every_guide_is_offered_and_complete(client):
    srv = client("codex-mcp-client")
    assert "design_guide" in _names(srv)
    assert guides.topics() == sorted(p.parent.name for p in guides.SKILLS.glob("*/SKILL.md")) != []
    for topic in guides.topics():
        (text,), err = _call(srv, "design_guide", topic=topic)
        assert not err and text.startswith("# ")                  # without the front matter
        assert not re.search(r"\bskill `", text, re.I)            # other guides are named as guides
        source = (guides.SKILLS / topic / "SKILL.md").read_text(encoding="utf-8")
        assert text.splitlines()[-1] == source.rstrip().splitlines()[-1]
        assert topic in guides.SHORT and topic in tools.INSTRUCTIONS
    assert _call(srv, "design_guide", topic="nope")[1]


def test_short_version_comes_once_without_asking(client, tmp_path):
    srv = client("codex-mcp-client")
    texts, _ = _call(srv, "create_project", path=str(tmp_path / "a.hzn"))
    assert json.loads(texts[0])["design"] == "Design1"            # the answer of the tool itself is unchanged
    assert texts[1:] == [guides.SHORT]
    assert len(_call(srv, "get_project")[0]) == 1
    # another chat on the same server process sees at least where the guides are
    assert _call(srv, "open_project", path=str(tmp_path / "a.hzn"))[0][1:] == [guides.AGAIN]


def test_project_already_open(client):
    """The assistant works in an open window and never opens a project: the first call of any kind carries it."""
    assert _call(client("claude-ai"), "get_context")[0][1:] == [guides.SHORT]


def test_failed_call_does_not_use_it_up(client, tmp_path):
    srv = client("codex-mcp-client")
    texts, err = _call(srv, "open_project", path=str(tmp_path / "missing.hzn"))
    assert err and len(texts) == 1
    assert _call(srv, "get_context")[0][1:] == [guides.SHORT]


def test_not_twice_for_claude_code_with_the_plugin(client, tmp_path):
    srv = client("claude-code")
    assert "design_guide" in _names(srv)                          # no plugin installed
    _install_plugin(tmp_path, on=False)
    assert "design_guide" in _names(srv)
    _install_plugin(tmp_path)
    assert "design_guide" in _names(srv)                          # named in the instructions: never missing
    assert len(_call(srv, "create_project", path=str(tmp_path / "a.hzn"))[0]) == 1
    # another client on the same computer still gets the guides
    assert "design_guide" in _names(client("codex-mcp-client"))


def test_ai_chat_tells_the_server_that_claude_has_the_skills(client, monkeypatch):
    monkeypatch.setenv(guides.ENV, "plugin")
    srv = client("claude-code")
    assert "design_guide" in _names(srv)
    assert len(_call(srv, "get_context")[0]) == 1


def test_wizard_and_guides_stand_at_the_top_of_the_instructions():
    """Claude Code cuts the instructions of a server after 4096 characters and shows only the names of the tools until
    it searches for them: a small model then built a patch by hand, because the wizard came after the cut."""
    top = tools.INSTRUCTIONS[:tools.INSTRUCTIONS.index("\nWorkflow")]
    assert len(top) < 1500
    for word in ("list_structures", "create_structure", "patch antenna", "design_guide", "antenna-design"):
        assert word in top


def test_a_broken_note_does_not_cost_the_answer():
    def broken(tool):
        raise RuntimeError("x")
    srv = Server("hertzon", "test", "", [protocol.Tool("t", "", {}, lambda a: "ok")], broken)
    assert _call(srv, "t") == (["ok"], False)


def test_tools_named_in_the_short_version_exist():
    names = {t.name for t in tools.TOOLS}
    assert {"design_guide", "list_structures", "create_structure", "set_far_field_sphere"} <= names
    assert len(guides.SHORT) < 2200                               # goes out unasked: keep it short
