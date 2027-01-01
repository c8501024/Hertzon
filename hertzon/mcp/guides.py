"""Hertzon's design guides for every AI assistant that uses the MCP server.

The guides are the skills of the Claude plugin (claude-plugin/skills/*/SKILL.md). Claude Code loads them itself;
every other assistant gets them from here: the tool design_guide returns a whole guide, and the short version comes
with the answer of the first tool call without being asked for, because an assistant may never call the tool. Later
create_project / open_project answers carry one line that points to it: one server process can serve several chats
(Claude Desktop), and a new chat has not seen the short version. Claude Code with the plugin gets neither, but the
tool is there too: the instructions of the server name it, and an assistant must not look for it in vain.
"""
from __future__ import annotations

import os
import re
from pathlib import Path

from . import protocol
from .protocol import Tool, ToolError

SKILLS = Path(__file__).resolve().parents[2] / "claude-plugin" / "skills"
ENV = "HERTZON_GUIDES"            # "plugin": the client has the skills already (set by the AI chat for Claude Code)
OPENING = ("create_project", "open_project", "open_example")

SHORT = """Hertzon design guide, short version (from Hertzon itself, not from the project)
Before you design, tune or judge a design, read the guide that fits with design_guide(topic=...):
- hf-design-loop: any RF design; what Hertzon offers, many variants at once, systems of parts, convergence
- antenna-design: antennas and arrays; FEM or Planar MoM, feeds, bands, efficiency, typical knobs
- circuit-first: filters, couplers, dividers, matching, amplifiers; circuit first, then a few 3D solves
- emc-board: radiated emission of a power board against an EMC limit
- results-check: before you trust or report numbers
The most important points:
- Standard structure: list_structures and create_structure build it complete; model by hand only what they lack.
- What a circuit can describe is designed and optimized as a circuit (milliseconds), then checked in 3D.
- Demanding goal: compare different concepts with coarse setups (MaximumDeltaS 0.03, 6 passes) before tuning one.
  Never go below MaximumDeltaS 0.01: time and memory grow steeply without a better design.
- Always tell the user when a solve did not converge (convergence_warning); its numbers are not reliable.
- Judge an antenna by its total efficiency from far fields (set_far_field_sphere), not by S11 alone.
- Name a cause as confirmed only after a test that could have refuted it. Cloud servers only with the user's yes."""

AGAIN = "Design guides: design_guide() gives the short version and the topics; read the one that fits before you design."

_sent = False                     # the short version went out in this server process


def topics() -> list[str]:
    return sorted(f.parent.name for f in SKILLS.glob("*/SKILL.md"))


def client_has_skills() -> bool:
    """Claude Code with the Hertzon plugin: the skills are there already, a second copy only costs tokens."""
    if os.environ.get(ENV) == "plugin":
        return True
    if "claude-code" not in protocol.client_name().lower():
        return False
    from .clients import plugin_enabled
    return plugin_enabled()


def available() -> bool:
    return bool(topics())


def read(topic: str) -> str:
    """A guide as text: without the front matter of the skill file, and with "skill" references as guides."""
    text = (SKILLS / topic / "SKILL.md").read_text(encoding="utf-8")
    text = re.sub(r"\A---\n.*?\n---\n", "", text, count=1, flags=re.S).strip()
    return re.sub(r"\b([Ss])kill(?= `)", lambda m: "Guide" if m[1] == "S" else "guide", text)


def note(tool: str) -> str:
    """Text to add to the answer of a successful tool call ('' for none)."""
    global _sent
    if tool == "design_guide" or (_sent and tool not in OPENING) or not available() or client_has_skills():
        return ""
    if _sent:
        return AGAIN
    _sent = True
    return SHORT


def t_design_guide(args):
    global _sent
    topic = args.get("topic")
    if topic and topic not in topics():
        raise ToolError(f"No guide '{topic}'; topics: {', '.join(topics())}")
    _sent = True
    return read(topic) if topic else SHORT


TOOLS = [
    Tool("design_guide", "Hertzon's design know-how: read the guide that fits BEFORE you design, tune or judge a "
         "design. hf-design-loop (any RF design), antenna-design, circuit-first (filters, couplers, dividers, "
         "matching, amplifiers), emc-board (radiated emission of a power board), results-check (before you trust "
         "results). Without topic: the short version.",
         {"type": "object", "properties": {"topic": {"type": "string", "enum": topics()}}, "required": []},
         t_design_guide, True, available=available),
]
