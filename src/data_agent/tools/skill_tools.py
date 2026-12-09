"""The ``use_skill`` meta-tool: activate a skill on demand inside a ReAct loop."""

from __future__ import annotations

from langchain_core.tools import BaseTool, tool

from ..skills.registry import SkillRegistry


def build_use_skill_tool(registry: SkillRegistry, max_chars: int = 6000) -> BaseTool:
    """Build the tool the executor calls to pick a skill mid-step.

    Calling it injects the skill's instruction body as the tool result and makes
    the skill's bundled tools bindable on the next loop turn — ``execute`` and
    ``direct`` derive the chosen skills from ``step_messages`` and re-bind tools
    on re-entry, so progressive disclosure is preserved (only request-time skills
    load their tools/instructions).
    """
    available = registry.names()
    available_text = ", ".join(available) if available else "(none)"
    description = (
        "Load a skill's instructions so its tools become available on your next turn. "
        "Call this when the current step needs a specialized capability. "
        f"Use the exact skill name. Available skills: {available_text}."
    )

    @tool("use_skill", description=description)
    def use_skill(name: str) -> str:
        if not registry.has(name):
            return f"Unknown skill '{name}'. Available: {available_text}"
        text, _ = registry.render_active_skill_context([name], max_chars)
        tool_names = [t.name for t in registry.tools_for([name])]
        suffix = (
            f"\n\nTools now available for '{name}': {', '.join(tool_names)}" if tool_names else ""
        )
        return (text or f"Skill '{name}' has no instructions.") + suffix

    return use_skill
