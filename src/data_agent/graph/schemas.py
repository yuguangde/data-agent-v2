"""Structured-output schemas used by the planner / replanner child LLM calls.

Kept small and flat for reliability under OpenAI ``json_schema`` mode.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field


class Step(BaseModel):
    """One ordered unit of work in a plan."""

    id: int = Field(description="1-based ordinal of the step.")
    description: str = Field(description="What the executor should do for this step.")
    needs_skills: list[str] = Field(
        default_factory=list,
        description="Skill names (from the catalog) to activate for this step.",
    )
    expected_output: str = Field(default="", description="What a successful result looks like.")


class Plan(BaseModel):
    """An ordered plan of 1-12 steps."""

    rationale: str = Field(default="", description="Brief reasoning for the chosen plan.")
    steps: list[Step] = Field(
        default_factory=list,
        description="Ordered steps (1 to 12).",
    )


class StepResult(BaseModel):
    """The condensed outcome of executing one step."""

    step_id: int
    description: str
    output: str
    ok: bool = True
    tools_used: list[str] = Field(default_factory=list)


class ReplanDecision(BaseModel):
    """The replanner's verdict after each executed step."""

    action: Literal["continue", "finish"] = Field(
        description="'continue' to run more steps, 'finish' when the task is answered."
    )
    updated_steps: list[Step] = Field(
        default_factory=list,
        description="If continuing, optional replacement for the remaining steps.",
    )
    reason: str = Field(default="", description="Why this decision was made.")


class SkillSelection(BaseModel):
    """Routing decision for a request: complexity + optional clarification.

    Which skills to use is decided later, per step, by the executor via
    ``use_skill`` — not here.
    """

    complexity: Literal["simple", "complex"] = Field(
        default="complex",
        description="'simple' when the request can be answered directly (optionally with a "
        "few tool calls, no multi-step reasoning); 'complex' when it needs a multi-step plan.",
    )
    needs_clarification: bool = Field(
        default=False,
        description="True ONLY when an essential detail cannot be inferred from the "
        "conversation or sensible defaults and would materially change the result; "
        "otherwise false (infer, or proceed with a sensible default).",
    )
    clarifying_question: str = Field(
        default="",
        description="A single concise question to ask the user when needs_clarification "
        "is true; empty otherwise.",
    )
    clarifying_options: list[str] = Field(
        default_factory=list,
        description="When the clarification is a finite choice, 2-6 short concrete "
        "options the user can pick from (e.g. time ranges, metrics, dimensions). "
        "Leave empty when the question needs a free-form answer. Never invent options "
        "the request/context does not support.",
    )
    clarifying_multi: bool = Field(
        default=False,
        description="True when the user may select more than one of clarifying_options "
        "(multi-select); false for single-select.",
    )
    rewritten_task: str = Field(
        default="",
        description="If the request is an elliptical follow-up that depends on the "
        "conversation (references like 'that', 'then', 'what about X', or a bare "
        "metric with no subject), rewrite it into a fully self-contained request here. "
        "If it is already self-contained, return it unchanged. Never invent details "
        "the conversation does not support.",
    )
    reason: str = Field(default="", description="Why these skills / complexity were chosen.")
