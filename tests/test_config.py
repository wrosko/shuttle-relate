import os

import pytest

from shuttle import cli
from shuttle.config import load_settings, parse_env_file
from shuttle.errors import ConfigError, MissingKeyError

SECRET = "sk-test-not-a-real-key-123"


def _env(tmp_path, **extra):
    return {"HOME": str(tmp_path / "home"), **extra}


def test_defaults_need_no_file(tmp_path):
    s = load_settings(_env(tmp_path), cwd=tmp_path)
    assert (s.decide_backend, s.decide_model) == ("openrouter", "google/gemini-decision-1")
    assert (s.generate_backend, s.generate_model) == ("anthropic", "claude-haiku-5-5")
    assert s.env_file is None and s.ledger_path is None
    assert (s.statement_timeout_s, s.row_cap) == (10, 200)


def test_env_file_is_found_from_a_subdirectory_not_only_cwd(tmp_path):
    (tmp_path / ".env").write_text(f"OPENROUTER_API_KEY={SECRET}\n")
    nested = tmp_path / "a" / "b"
    nested.mkdir(parents=True)
    s = load_settings(_env(tmp_path), cwd=nested)
    assert s.env_file == tmp_path / ".env"
    assert s.key("openrouter") == SECRET


def test_explicit_env_file_wins_and_must_exist(tmp_path):
    (tmp_path / ".env").write_text("SHUTTLE_ROW_CAP=5\n")
    other = tmp_path / "elsewhere" / "keys.env"
    other.parent.mkdir()
    other.write_text("export SHUTTLE_ROW_CAP='7'\n")
    s = load_settings(_env(tmp_path, SHUTTLE_ENV_FILE=str(other)), cwd=tmp_path)
    assert s.env_file == other and s.row_cap == 7
    with pytest.raises(ConfigError, match="does not exist"):
        load_settings(_env(tmp_path, SHUTTLE_ENV_FILE=str(tmp_path / "nope.env")), cwd=tmp_path)
    with pytest.raises(ConfigError, match="does not exist"):
        load_settings(_env(tmp_path, SHUTTLE_ENV_FILE=str(tmp_path)), cwd=tmp_path)


def test_dev_null_as_env_file_means_no_file(tmp_path):
    (tmp_path / ".env").write_text("SHUTTLE_ROW_CAP=5\n")
    s = load_settings(_env(tmp_path, SHUTTLE_ENV_FILE=os.devnull), cwd=tmp_path)
    assert s.row_cap == 200 and not s.has_key("OPENROUTER_API_KEY")


def test_home_fallback_and_environment_overrides_file(tmp_path):
    home = tmp_path / "home" / ".shuttle"
    home.mkdir(parents=True)
    (home / ".env").write_text("SHUTTLE_DECIDE_MODEL=from-file\nSHUTTLE_ROW_CAP=9\n")
    work = tmp_path / "work"
    work.mkdir()
    s = load_settings(_env(tmp_path, SHUTTLE_DECIDE_MODEL="from-env"), cwd=work)
    assert s.env_file == home / ".env"
    assert s.decide_model == "from-env" and s.row_cap == 9


def test_empty_environment_variable_does_not_hide_the_file_value(tmp_path):
    (tmp_path / ".env").write_text(f"ANTHROPIC_API_KEY={SECRET}\n")
    s = load_settings(_env(tmp_path, ANTHROPIC_API_KEY=""), cwd=tmp_path)
    assert s.key("anthropic") == SECRET


def test_missing_key_names_the_variable(tmp_path):
    s = load_settings(_env(tmp_path), cwd=tmp_path)
    with pytest.raises(MissingKeyError) as info:
        s.key("anthropic")
    assert info.value.env_var == "ANTHROPIC_API_KEY"
    assert "ANTHROPIC_API_KEY is not set" in str(info.value)


def test_key_values_never_appear_in_repr_or_describe(tmp_path):
    (tmp_path / ".env").write_text(f"OPENROUTER_API_KEY={SECRET}\nANTHROPIC_API_KEY={SECRET}\n")
    s = load_settings(_env(tmp_path), cwd=tmp_path)
    assert SECRET not in repr(s) and SECRET not in s.describe()
    assert "OPENROUTER_API_KEY set" in s.describe()
    assert "ANTHROPIC_API_KEY set" in s.describe()


@pytest.mark.parametrize(
    "name,value,match",
    [
        ("SHUTTLE_DECIDE_BACKEND", "gpt", "must be one of"),
        ("SHUTTLE_GENERATE_BACKEND", "openrouter", "must be one of"),
        ("SHUTTLE_ROW_CAP", "many", "whole number"),
        ("SHUTTLE_STATEMENT_TIMEOUT_S", "0", "positive"),
        ("SHUTTLE_LEDGER", "ledger.db", r"\.rl"),
    ],
)
def test_bad_values_are_config_errors(tmp_path, name, value, match):
    with pytest.raises(ConfigError, match=match):
        load_settings(_env(tmp_path, **{name: value}), cwd=tmp_path)


def test_parse_env_file_handles_quotes_comments_and_export(tmp_path):
    f = tmp_path / "x.env"
    f.write_text(
        "# comment\n\nA=1\nexport B=\"two words\"\nC='x#y'\nD=val # trailing\nnot a line\n"
    )
    assert parse_env_file(f) == {"A": "1", "B": "two words", "C": "x#y", "D": "val"}


def test_config_show_prints_backends_and_models_but_no_key(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path / "home"))
    for name in ("SHUTTLE_ENV_FILE", "ANTHROPIC_API_KEY", "SHUTTLE_DECIDE_BACKEND"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("OPENROUTER_API_KEY", SECRET)
    monkeypatch.setenv("SHUTTLE_GENERATE_BACKEND", "anthropic")
    monkeypatch.setenv("SHUTTLE_ENV_FILE", str(tmp_path / "empty.env"))
    (tmp_path / "empty.env").write_text("")
    assert cli.main(["config", "show"]) == 0
    out = capsys.readouterr().out
    assert "backend=openrouter  model=google/gemini-decision-1  (OPENROUTER_API_KEY set)" in out
    assert "backend=anthropic  model=claude-haiku-5-5  (ANTHROPIC_API_KEY MISSING)" in out
    assert SECRET not in out


def test_cli_reports_errors_in_one_line_without_a_traceback(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("SHUTTLE_ENV_FILE", str(tmp_path / "missing.env"))
    assert cli.main(["config", "show"]) == 2
    captured = capsys.readouterr()
    assert captured.err.startswith("shuttle: SHUTTLE_ENV_FILE points at a file that does not exist")
    assert "Traceback" not in captured.err and captured.out == ""


def test_order_is_a_setting_and_is_checked(tmp_path):
    base = {"HOME": str(tmp_path)}
    assert load_settings(base, cwd=tmp_path).order == ("registry", "generator")
    custom = load_settings({**base, "SHUTTLE_ORDER": "registry, grammar"}, cwd=tmp_path)
    assert custom.order == ("registry", "grammar")
    assert "registry -> grammar -> refuse" in custom.describe()
    with pytest.raises(ConfigError, match="SHUTTLE_ORDER"):
        load_settings({**base, "SHUTTLE_ORDER": "registry,magic"}, cwd=tmp_path)


def test_writer_pairs_are_presets_and_one_model_needs_a_reworded_second_prompt(tmp_path):
    base = {"HOME": str(tmp_path)}
    default = load_settings(base, cwd=tmp_path)
    assert (default.writer_primary, default.writer_second, default.writer_second_prompt) == (
        "claude-opus-5-5", "claude-haiku-5-5", "same",
    )  # fmt: skip
    cheap = load_settings({**base, "SHUTTLE_WRITERS": "cheap"}, cwd=tmp_path)
    assert (cheap.writer_primary, cheap.writer_second, cheap.writer_second_prompt) == (
        "claude-haiku-5-5", "claude-haiku-5-5", "alternate",
    )  # fmt: skip
    assert "(alternate prompt)" in cheap.describe()
    own = load_settings({**base, "SHUTTLE_WRITERS": "cheap", "SHUTTLE_WRITER_PRIMARY": "m"},
                        cwd=tmp_path)  # fmt: skip
    assert (own.writer_primary, own.writer_second) == ("m", "claude-haiku-5-5")
    with pytest.raises(ConfigError, match="SHUTTLE_WRITERS"):
        load_settings({**base, "SHUTTLE_WRITERS": "fast"}, cwd=tmp_path)
    with pytest.raises(ConfigError, match="SHUTTLE_SECOND_PROMPT=alternate"):
        load_settings({**base, "SHUTTLE_WRITERS": "cheap", "SHUTTLE_SECOND_PROMPT": "same"},
                      cwd=tmp_path)  # fmt: skip
