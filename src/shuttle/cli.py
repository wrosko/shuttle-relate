"""Command line. Thin: parse arguments, call a function, print."""

from __future__ import annotations

import argparse
import sys

from shuttle.config import load_settings
from shuttle.errors import ShuttleError


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="shuttle", description="Graph questions for agents.")
    commands = parser.add_subparsers(dest="command", required=True)
    config = commands.add_parser("config", help="inspect configuration")
    config_commands = config.add_subparsers(dest="config_command", required=True)
    config_commands.add_parser("show", help="print resolved backends and models (never keys)")
    args = parser.parse_args(argv)
    try:
        if args.command == "config" and args.config_command == "show":
            print(load_settings().describe())
        return 0
    except ShuttleError as error:
        print(f"shuttle: {error}", file=sys.stderr)
        return 2
