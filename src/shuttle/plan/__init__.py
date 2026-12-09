"""Compound questions as plan graphs: decompose, answer each sub-question through the
pipeline, record the plan in the ledger store, and return every sub-answer to the caller."""

from shuttle.plan.decompose import DecomposeSettings, decompose
from shuttle.plan.model import CompoundAnswer, Decomposition, Dependency, PlannedStep, StepAnswer
from shuttle.plan.run import (
    CompoundSettings,
    PlanReplayItem,
    PlanReplayReport,
    ask_compound,
    replay_plans,
)

__all__ = [
    "CompoundAnswer",
    "CompoundSettings",
    "DecomposeSettings",
    "Decomposition",
    "Dependency",
    "PlanReplayItem",
    "PlanReplayReport",
    "PlannedStep",
    "StepAnswer",
    "ask_compound",
    "decompose",
    "replay_plans",
]
