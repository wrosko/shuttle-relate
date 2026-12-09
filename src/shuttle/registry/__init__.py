"""The template registry: match a question to an approved, parameterised query and fill its
parameters; register new templates from approved answers. Storage is in `shuttle.graph`."""

from shuttle.registry.match import (
    Matched,
    RegistrySettings,
    candidates,
    fill_parameters,
    match_template,
    template_trust,
    verify_result,
)
from shuttle.registry.register import build_template, register_from_answer, register_template

__all__ = [
    "Matched",
    "RegistrySettings",
    "build_template",
    "candidates",
    "fill_parameters",
    "match_template",
    "register_from_answer",
    "register_template",
    "template_trust",
    "verify_result",
]
