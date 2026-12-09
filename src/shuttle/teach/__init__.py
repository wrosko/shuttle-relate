"""Teach mode: on a miss the calling agent writes the query, and memory keeps what it worked
out. See `shuttle.teach.flow`."""

from shuttle.teach.brief import build_brief
from shuttle.teach.flow import ask, ask_settings, prepare, related, remember, run
from shuttle.teach.model import Brief, Example, JoinPath, Miss, Remembered, RunError, TeachSettings
from shuttle.teach.present import ask_dict, brief_dict, miss_dict, remembered_dict, run_dict

__all__ = [
    "Brief",
    "Example",
    "JoinPath",
    "Miss",
    "Remembered",
    "RunError",
    "TeachSettings",
    "ask",
    "ask_dict",
    "ask_settings",
    "brief_dict",
    "build_brief",
    "miss_dict",
    "prepare",
    "related",
    "remember",
    "remembered_dict",
    "run",
    "run_dict",
]
