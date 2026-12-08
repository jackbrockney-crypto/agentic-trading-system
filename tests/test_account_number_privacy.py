"""The Robinhood account number must never appear in any log, plan, memo, report, or commit
(owner rule, 2026-11-18). It lives only in .env, which is gitignored.

The value is never printed: failures name only file paths or commit hashes, and the value is
kept out of every assert expression so pytest's failure output can't echo it.
"""

import subprocess
from pathlib import Path

import pytest
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[1]
SCAN_DIRS = ["logs", "plans", "reports", "docs", "preregistration", "config", "src", "tests", "ips", "scripts"]
TEXT_SUFFIXES = {".md", ".txt", ".json", ".jsonl", ".csv", ".yaml", ".yml", ".py", ".ps1", ".html", ".svg", ".log", ""}


def _value() -> str | None:
    v = (dotenv_values(ROOT / ".env").get("ROBINHOOD_ACCOUNT_NUMBER") or "").strip()
    return v or None


VALUE = _value()
needs_value = pytest.mark.skipif(VALUE is None, reason="ROBINHOOD_ACCOUNT_NUMBER not set in .env")


def _git(*args) -> str:
    return subprocess.run(["git", *args], cwd=ROOT, capture_output=True, text=True, errors="replace").stdout


def _files_containing(paths) -> list[str]:
    hits = []
    for p in paths:
        if p.is_file() and p.suffix.lower() in TEXT_SUFFIXES and p.name != ".env":
            try:
                if VALUE in p.read_text(encoding="utf-8", errors="ignore"):
                    hits.append(str(p.relative_to(ROOT)) if p.is_relative_to(ROOT) else p.name)
            except OSError:
                pass
    return hits


def test_env_is_gitignored_and_untracked():
    assert ".env" not in _git("ls-files").split()
    assert _git("check-ignore", ".env").strip() == ".env"


@needs_value
def test_not_in_any_tracked_file():
    hits = _files_containing(ROOT / f for f in _git("ls-files").splitlines())
    assert not hits, f"account number found in tracked files: {hits}"


@needs_value
def test_not_in_logs_plans_memos_reports_even_private():
    # includes gitignored logs/private/ and anything not yet committed
    paths = [p for d in SCAN_DIRS if (ROOT / d).exists() for p in (ROOT / d).rglob("*")]
    hits = _files_containing(paths)
    assert not hits, f"account number found in: {hits}"


@needs_value
def test_not_in_any_commit_content_or_message():
    added = _git("log", "--all", f"-S{VALUE}", "--format=%h").split()      # commits that add or remove it
    in_messages = [line.split(" ", 1)[0] for line in _git("log", "--all", "--format=%h %B").splitlines()
                   if VALUE in line]
    assert not added, f"account number in the content of commits: {added}"
    assert not in_messages, f"account number in commit messages: {in_messages}"


def test_helper_reads_only_from_env_file(tmp_path, monkeypatch):
    import src.config as config
    monkeypatch.setenv("ROBINHOOD_ACCOUNT_NUMBER", "000000000")             # environment is ignored
    monkeypatch.setattr(config, "ROOT", tmp_path)
    (tmp_path / ".env").write_text("OTHER=1\n", encoding="utf-8")
    with pytest.raises(RuntimeError, match="not set in .env"):
        config.account_number()
    (tmp_path / ".env").write_text("ROBINHOOD_ACCOUNT_NUMBER=123\n", encoding="utf-8")
    assert config.account_number() == "123"


def test_scanner_catches_a_planted_value(tmp_path, monkeypatch):
    # Teeth: a DUMMY value (never the real one) planted in a file must be found.
    import tests.test_account_number_privacy as mod
    monkeypatch.setattr(mod, "VALUE", "DUMMY-7731-NOT-REAL")
    f = tmp_path / "plan.json"
    f.write_text('{"note": "DUMMY-7731-NOT-REAL"}', encoding="utf-8")
    (tmp_path / "clean.md").write_text("nothing here", encoding="utf-8")
    assert mod._files_containing([f, tmp_path / "clean.md"]) == ["plan.json"]
