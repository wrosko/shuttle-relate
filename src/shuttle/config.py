"""Settings from the environment and an optional .env file.

.env discovery never assumes the working directory is the repo root. The first file found wins:

1. `$SHUTTLE_ENV_FILE` (an error if set and missing; `/dev/null` means no file)
2. `.env` in the working directory or any parent
3. `.env` beside the installed source tree's project root (a source checkout)
4. `~/.shuttle/.env`

Real environment variables always override the file. Key values are held privately and are
never included in `repr`, `describe()` or logs.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field
from pathlib import Path

from shuttle.errors import ConfigError, MissingKeyError
from shuttle.misspath.settings import WRITER_PRESETS

DECIDE_BACKENDS = ("openrouter", "fake", "replay")
GENERATE_BACKENDS = ("anthropic", "fake", "replay")
KEY_VARS = {"openrouter": "OPENROUTER_API_KEY", "anthropic": "ANTHROPIC_API_KEY"}

DEFAULTS = {
    "SHUTTLE_DECIDE_BACKEND": "openrouter",
    "SHUTTLE_DECIDE_MODEL": "google/gemini-decision-1",
    "SHUTTLE_GENERATE_BACKEND": "anthropic",
    "SHUTTLE_GENERATE_MODEL": "claude-haiku-5-5",
    "SHUTTLE_LEDGER": "",
    "SHUTTLE_STATEMENT_TIMEOUT_S": "10",
    "SHUTTLE_ROW_CAP": "200",
    "SHUTTLE_ORDER": "registry,generator",
    "SHUTTLE_WRITER_MODE": "agreement",
    "SHUTTLE_WRITERS": "default",  # a writer pair preset: default | cheap (misspath settings)
    "SHUTTLE_WRITER_PRIMARY": "",  # empty: the preset's
    "SHUTTLE_WRITER_SECOND": "",
    "SHUTTLE_SECOND_PROMPT": "",  # same | alternate; empty: the preset's
    "SHUTTLE_ON_DISAGREE": "ambiguous",
    "SHUTTLE_MIN_TRUST": "medium",
    "SHUTTLE_SHORTLIST_ABOVE": "150",  # hybrid template shortlist above this many templates; 0 off
    # two-stage match: the shortlist is asked first and an uncertain choice (or a "none") falls
    # back to: all (every template) | widen (top 40) | check (result check) | off (one stage)
    "SHUTTLE_MATCH_FALLBACK": "all",
    "SHUTTLE_TWO_STAGE_ABOVE": "20",  # with a fallback, the shortlist runs above this many
    # what a miss does on the MCP server: teach (the calling agent writes the query and memory
    # keeps it; no writer model), writers (two LLM writers, approved by agreement) or cheap
    # (writers, the cheap pair). `shuttle ask` is for people: writers unless --miss teach.
    "SHUTTLE_MISS": "teach",
    # the local embedder of the template search: auto (model2vec when the `embed` extra is
    # installed, else hash) | hash | model2vec | embeddinggemma (the `gemma` extra)
    "SHUTTLE_EMBEDDER": "auto",
}
EMBEDDERS = ("auto", "hash", "model2vec", "embeddinggemma")
MISS_MODES = ("teach", "writers", "cheap")
MATCH_FALLBACKS = ("off", "all", "widen", "check")
WRITER_MODES = ("agreement", "single", "off")
ON_DISAGREE = ("ambiguous", "serve_primary")
TRUST_LEVELS = ("low", "medium", "high")
RUNGS = ("registry", "grammar", "generator")


@dataclass(frozen=True)
class Settings:
    decide_backend: str
    decide_model: str
    generate_backend: str
    generate_model: str
    ledger_path: Path | None
    statement_timeout_s: int
    row_cap: int
    env_file: Path | None
    order: tuple[str, ...] = ("registry", "generator")
    writer_mode: str = "agreement"  # agreement | single | off
    writer_primary: str = "claude-opus-5-5"
    writer_second: str = "claude-haiku-5-5"
    writer_second_prompt: str = "same"  # same | alternate (the second writer's wording)
    on_disagree: str = "ambiguous"  # ambiguous | serve_primary
    min_trust: str = "medium"  # the registry serves templates at or above this level
    shortlist_above: int = 150  # the hybrid (full-text + vector + graph) shortlist runs above
    match_fallback: str = "all"  # two-stage match: off | all | widen | check
    two_stage_above: int = 20  # with a fallback and a model embedder, the shortlist runs above
    miss: str = "teach"  # teach | writers ("cheap" resolves to writers with the cheap pair)
    embedder: str = "auto"  # auto | hash | model2vec | embeddinggemma (providers.embedding)
    _secrets: Mapping[str, str] = field(default_factory=dict, repr=False, compare=False)

    def has_key(self, env_var: str) -> bool:
        return bool(self._secrets.get(env_var))

    def missing_keys(self) -> list[str]:
        """The key variables the configured live backends need and do not have."""
        needed = [
            KEY_VARS[b] for b in (self.decide_backend, self.generate_backend) if b in KEY_VARS
        ]
        return [v for v in dict.fromkeys(needed) if not self.has_key(v)]

    def key(self, backend: str) -> str:
        """The API key for a backend, or MissingKeyError naming the variable."""
        env_var = KEY_VARS[backend]
        value = self._secrets.get(env_var)
        if not value:
            raise MissingKeyError(env_var, backend)
        return value

    def describe(self, ledger: str | Path | None = None) -> str:
        """Resolved configuration for `shuttle config show`. Says whether keys are set, never
        what they are."""

        def key_state(backend: str) -> str:
            env_var = KEY_VARS.get(backend)
            if env_var is None:
                return "no key needed"
            return f"{env_var} {'set' if self.has_key(env_var) else 'MISSING'}"

        lines = [
            f"decide    backend={self.decide_backend}  model={self.decide_model}  "
            f"({key_state(self.decide_backend)})",
            f"generate  backend={self.generate_backend}  model={self.generate_model}  "
            f"({key_state(self.generate_backend)})",
            f"ledger    {ledger or self.ledger_path or '(not set: SHUTTLE_LEDGER)'}",
            f"limits    statement_timeout_s={self.statement_timeout_s}  row_cap={self.row_cap}",
            f"order     {' -> '.join(self.order)} -> refuse  (SHUTTLE_ORDER)",
            f"writer    mode={self.writer_mode}  primary={self.writer_primary}  "
            f"second={self.writer_second} ({self.writer_second_prompt} prompt)  "
            f"on_disagree={self.on_disagree}",
            f"registry  serves templates at trust >= {self.min_trust}  (SHUTTLE_MIN_TRUST)",
            f"shortlist hybrid template shortlist (full-text + vector + graph) "
            f"{'off' if self.shortlist_above <= 0 else f'above {self.shortlist_above} templates'}"
            f" with SHUTTLE_MATCH_FALLBACK=off  (SHUTTLE_SHORTLIST_ABOVE; 0 turns both off); "
            "`shuttle templates search` runs it at any size",
            f"two-stage {self._two_stage()}  (SHUTTLE_MATCH_FALLBACK, SHUTTLE_TWO_STAGE_ABOVE)",
            f"miss      {self.miss}  (SHUTTLE_MISS, for `shuttle mcp`: teach = the calling agent "
            "writes the query and memory keeps it; writers = two LLM writers; cheap = the cheap "
            "pair. `shuttle ask` uses the writers unless --miss teach)",
            f"embedder  {self.embedder}: {_embedder_state(self.embedder)}  (SHUTTLE_EMBEDDER; "
            "vectors are used on the ask path only when the shortlist runs)",
            f"env file  {self.env_file or '(none found)'}",
        ]
        return "\n".join(lines)

    def _two_stage(self) -> str:
        if self.match_fallback == "off" or self.shortlist_above <= 0:
            return "off: the shortlist alone, above the shortlist threshold"
        return (
            f"shortlist first above {self.two_stage_above} templates, an uncertain choice falls "
            f"back to {self.match_fallback} (a 'none' too); any embedder"
        )


def _embedder_state(choice: str) -> str:
    """What the choice resolves to, from what is installed (nothing is loaded)."""
    from importlib.util import find_spec

    has_model2vec = find_spec("model2vec") is not None
    has_gemma = find_spec("sentence_transformers") is not None
    if choice == "hash" or (choice == "auto" and not has_model2vec):
        return "hash-bow@256, a hashed bag of words (matches spelling, not meaning)"
    if choice in ("auto", "model2vec"):
        if has_model2vec:
            return "potion-base-8M@256 (model2vec)"
        return "model2vec is not installed (uv sync --extra embed): the hash embedder stands in"
    if has_gemma:
        return "embeddinggemma-2@256 (sentence-transformers)"
    return "sentence-transformers is not installed (uv sync --extra gemma): hash stands in"


def parse_env_file(path: Path) -> dict[str, str]:
    out: dict[str, str] = {}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        name, _, value = line.removeprefix("export ").partition("=")
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        elif " #" in value:
            value = value.split(" #", 1)[0].rstrip()
        out[name.strip()] = value
    return out


def _source_root() -> Path | None:
    """The project root of a source checkout, or None for an installed package."""
    root = Path(__file__).resolve().parents[2]
    return root if (root / "pyproject.toml").is_file() else None


def find_env_file(environ: Mapping[str, str], cwd: Path) -> Path | None:
    explicit = environ.get("SHUTTLE_ENV_FILE")
    if explicit:
        path = Path(explicit).expanduser()
        if path.is_dir() or not path.exists():  # /dev/null is not a regular file, but fine
            raise ConfigError(f"SHUTTLE_ENV_FILE points at a file that does not exist: {path}")
        return path
    candidates = [d / ".env" for d in (cwd, *cwd.parents)]
    source_root = _source_root()
    if source_root is not None:
        candidates.append(source_root / ".env")
    home = environ.get("HOME")
    if home:
        candidates.append(Path(home) / ".shuttle" / ".env")
    return next((c for c in candidates if c.is_file()), None)


def _positive_int(values: Mapping[str, str], name: str) -> int:
    try:
        number = int(values[name])
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {values[name]!r}") from None
    if number <= 0:
        raise ConfigError(f"{name} must be positive, got {number}")
    return number


def _non_negative_int(values: Mapping[str, str], name: str) -> int:
    try:
        number = int(values[name])
    except ValueError:
        raise ConfigError(f"{name} must be a whole number, got {values[name]!r}") from None
    if number < 0:
        raise ConfigError(f"{name} must be 0 (off) or more, got {number}")
    return number


def load_settings(environ: Mapping[str, str] | None = None, cwd: Path | None = None) -> Settings:
    environ = os.environ if environ is None else environ
    env_file = find_env_file(environ, cwd or Path.cwd())
    values = {
        **DEFAULTS,
        **(parse_env_file(env_file) if env_file else {}),
        **{k: v for k, v in environ.items() if v != ""},
    }

    decide_backend = values["SHUTTLE_DECIDE_BACKEND"]
    generate_backend = values["SHUTTLE_GENERATE_BACKEND"]
    if decide_backend not in DECIDE_BACKENDS:
        raise ConfigError(
            f"SHUTTLE_DECIDE_BACKEND must be one of {', '.join(DECIDE_BACKENDS)}; "
            f"got {decide_backend!r}"
        )
    if generate_backend not in GENERATE_BACKENDS:
        raise ConfigError(
            f"SHUTTLE_GENERATE_BACKEND must be one of {', '.join(GENERATE_BACKENDS)}; "
            f"got {generate_backend!r}"
        )
    order = tuple(part.strip() for part in values["SHUTTLE_ORDER"].split(",") if part.strip())
    unknown = [rung for rung in order if rung not in RUNGS]
    if unknown or not order:
        raise ConfigError(
            f"SHUTTLE_ORDER must be a comma-separated list of {', '.join(RUNGS)}; "
            f"got {values['SHUTTLE_ORDER']!r}"
        )
    for name, allowed in (
        ("SHUTTLE_WRITER_MODE", WRITER_MODES),
        ("SHUTTLE_ON_DISAGREE", ON_DISAGREE),
        ("SHUTTLE_MIN_TRUST", TRUST_LEVELS),
        ("SHUTTLE_MATCH_FALLBACK", MATCH_FALLBACKS),
    ):
        if values[name] not in allowed:
            raise ConfigError(f"{name} must be one of {', '.join(allowed)}; got {values[name]!r}")
    if values["SHUTTLE_EMBEDDER"] not in EMBEDDERS:
        raise ConfigError(
            f"SHUTTLE_EMBEDDER must be one of {', '.join(EMBEDDERS)}; "
            f"got {values['SHUTTLE_EMBEDDER']!r}"
        )
    miss = values["SHUTTLE_MISS"]
    if miss not in MISS_MODES:
        raise ConfigError(f"SHUTTLE_MISS must be one of {', '.join(MISS_MODES)}; got {miss!r}")
    preset = values["SHUTTLE_WRITERS"]
    if miss == "cheap":
        miss, preset = "writers", "cheap"
    if preset not in WRITER_PRESETS:
        raise ConfigError(
            f"SHUTTLE_WRITERS must be one of {', '.join(WRITER_PRESETS)}; got {preset!r}"
        )
    primary, second, second_prompt = WRITER_PRESETS[preset]
    primary = values["SHUTTLE_WRITER_PRIMARY"] or primary
    second = values["SHUTTLE_WRITER_SECOND"] or second
    second_prompt = values["SHUTTLE_SECOND_PROMPT"] or second_prompt
    if second_prompt not in ("same", "alternate"):
        raise ConfigError(f"SHUTTLE_SECOND_PROMPT must be same or alternate; got {second_prompt!r}")
    if (
        values["SHUTTLE_WRITER_MODE"] == "agreement"
        and primary == second
        and (second_prompt != "alternate")
    ):
        raise ConfigError(
            "SHUTTLE_WRITER_PRIMARY and SHUTTLE_WRITER_SECOND must differ in agreement mode "
            "unless SHUTTLE_SECOND_PROMPT=alternate (or set SHUTTLE_WRITER_MODE=single)"
        )
    ledger = values["SHUTTLE_LEDGER"]
    if ledger and not ledger.endswith(".rl"):
        raise ConfigError(f"SHUTTLE_LEDGER must be a path ending in .rl, got {ledger!r}")
    return Settings(
        decide_backend=decide_backend,
        decide_model=values["SHUTTLE_DECIDE_MODEL"],
        generate_backend=generate_backend,
        generate_model=values["SHUTTLE_GENERATE_MODEL"],
        ledger_path=Path(ledger).expanduser() if ledger else None,
        statement_timeout_s=_positive_int(values, "SHUTTLE_STATEMENT_TIMEOUT_S"),
        row_cap=_positive_int(values, "SHUTTLE_ROW_CAP"),
        env_file=env_file,
        order=order,
        writer_mode=values["SHUTTLE_WRITER_MODE"],
        writer_primary=primary,
        writer_second=second,
        writer_second_prompt=second_prompt,
        on_disagree=values["SHUTTLE_ON_DISAGREE"],
        min_trust=values["SHUTTLE_MIN_TRUST"],
        shortlist_above=_non_negative_int(values, "SHUTTLE_SHORTLIST_ABOVE"),
        match_fallback=values["SHUTTLE_MATCH_FALLBACK"],
        two_stage_above=_non_negative_int(values, "SHUTTLE_TWO_STAGE_ABOVE"),
        miss=miss,
        embedder=values["SHUTTLE_EMBEDDER"],
        _secrets={v: values[v] for v in KEY_VARS.values() if values.get(v)},
    )
