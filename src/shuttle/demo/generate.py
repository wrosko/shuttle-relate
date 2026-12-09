"""Generate the fictional company graph into a Relate store; set up the committed demo."""

from __future__ import annotations

import time
from dataclasses import dataclass
from pathlib import Path

from shuttle.demo import builder
from shuttle.errors import ShuttleError
from shuttle.graph.demo_load import load_graph


@dataclass(frozen=True)
class GenerateResult:
    seed: int
    scale: str
    nodes: dict[str, int]
    rels: dict[str, int]
    build_s: float
    load_s: float = 0.0
    path: Path | None = None
    size_bytes: int = 0


def _remove_family(path: Path) -> None:
    for f in path.parent.glob(f"{path.name}*"):
        f.unlink()


def generate(
    seed: int, scale: str, out: Path, *, force: bool = False, dry_run: bool = False
) -> GenerateResult:
    """Build the graph for (seed, scale) and write it to `out` (.rl). Same inputs, same graph.

    Dry run builds in memory only and writes nothing. An existing store needs `force`.
    """
    if scale not in builder.SCALES:
        raise ShuttleError(f"unknown scale {scale!r}; choose from {', '.join(builder.SCALES)}")
    if out.suffix != ".rl":
        raise ShuttleError(f"a Relate store path must end in .rl: {out}")
    if out.exists() and not dry_run and not force:
        raise ShuttleError(f"{out} exists; pass --force to replace it")
    t0 = time.perf_counter()
    g = builder.build(seed, scale)
    build_s = time.perf_counter() - t0
    nodes, rels = g.counts()
    if dry_run:
        return GenerateResult(seed, scale, nodes, rels, build_s)
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_name(f".{out.stem}.building.rl")
    _remove_family(tmp)
    t1 = time.perf_counter()
    load_graph(g, tmp)
    load_s = time.perf_counter() - t1
    if out.exists():
        _remove_family(out)
    tmp.replace(out)
    _remove_family(tmp)
    return GenerateResult(seed, scale, nodes, rels, build_s, load_s, out, out.stat().st_size)
