"""Typed errors. The CLI turns any ShuttleError into one clear line, never a stack trace."""

from __future__ import annotations


class ShuttleError(Exception):
    """Base class for every error shuttle raises on purpose."""


class ConfigError(ShuttleError):
    pass


class MissingKeyError(ShuttleError):
    """A backend needs an API key that is not set. Names the variable, never a value."""

    def __init__(self, env_var: str, backend: str):
        self.env_var = env_var
        self.backend = backend
        super().__init__(
            f"{env_var} is not set (needed by the {backend} backend). Put it in a .env file "
            "(see .env.example), point SHUTTLE_ENV_FILE at one, or run in replay mode "
            "(SHUTTLE_DECIDE_BACKEND=replay SHUTTLE_GENERATE_BACKEND=replay), which needs no key."
        )


class ProviderError(ShuttleError):
    """A model backend failed or was asked for a verb it does not support."""


class QuotaError(ProviderError):
    """A provider will take no more calls for now: the account's usage limit or credit is
    exhausted, or a local spend cap is reached. Retrying does not help and it says nothing
    about the question, so it is raised to the caller, never turned into a refusal."""

    def __init__(self, provider: str, detail: str = ""):
        self.provider = provider
        text = f"{provider} is not accepting calls: usage limit or credit exhausted"
        super().__init__(f"{text} ({detail})" if detail else text)


class NotRecordedError(QuotaError):
    """A recorded run was asked for a model call its recording does not hold. Like a quota
    error it says nothing about the question, so it is raised to the caller, never turned
    into a refusal."""

    def __init__(self, what: str):
        self.what = what
        super().__init__("the recording", f"it holds no {what}")
        self.args = (f"not recorded: the recording holds no {what}",)


class ReplayMissError(ProviderError):
    """Replay mode was asked for a judgment the ledger does not hold."""

    def __init__(self, what: str, key: str):
        self.key = key
        super().__init__(
            f"replay miss: no recorded {what} (key {key}). Replay mode makes no model calls; "
            "run this question once in live mode to record it."
        )


class StoreError(ShuttleError):
    """A Relate store could not be opened or a statement failed."""


class NotReadOnlyError(StoreError):
    """A query that is not provably read-only was about to run."""


class QueryTimeoutError(StoreError):
    pass


class UnsupportedTargetError(StoreError):
    pass


class LedgerError(StoreError):
    pass


class GrammarError(ShuttleError):
    """A query plan names something the schema does not have."""


class RegistryError(ShuttleError):
    """A template could not be registered or read."""
