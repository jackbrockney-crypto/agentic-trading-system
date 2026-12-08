"""Commit the committed outputs after a scheduled run, only if they pass both privacy checks.

    python -m src.execution.commit --message "Morning run 2026-11-19 (shadow)"

The scheduled scripts call this (not the agent), so the headless agent never needs git
permissions. It refuses to commit if any committed folder contains money-bearing content or the
account number (IPS Section 10: the log is committed daily; owner rules on privacy).
"""

import argparse
import subprocess
import sys

from dotenv import dotenv_values

from src.config import ROOT
from src.execution.privacy import COMMITTED_DIRS, scan_paths

COMMIT_TRAILER = "\n\nCo-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"


def committed_files(root=ROOT):
    return [p for d in COMMITTED_DIRS if (root / d).exists() for p in (root / d).rglob("*") if p.is_file()]


def account_number_leaks(files) -> list[str]:
    v = (dotenv_values(ROOT / ".env").get("ROBINHOOD_ACCOUNT_NUMBER") or "").strip()
    if not v:
        return []
    return [str(p) for p in files if v in p.read_text(encoding="utf-8", errors="ignore")]


def check(root=ROOT) -> list[str]:
    files = committed_files(root)
    problems = [f"{p}: {', '.join(h)}" for p, h in scan_paths(files).items()]
    problems += [f"{p}: account number" for p in account_number_leaks(files)]
    return problems


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="commit")
    ap.add_argument("--message", required=True)
    a = ap.parse_args(argv)
    problems = check()
    if problems:
        print("NOT COMMITTED: privacy check failed:\n" + "\n".join(problems))
        return 3
    git = lambda *x: subprocess.run(["git", *x], cwd=ROOT, capture_output=True, text=True)  # noqa: E731
    git("add", *COMMITTED_DIRS)
    if not git("diff", "--cached", "--name-only").stdout.strip():
        print("nothing to commit")
        return 0
    r = git("commit", "-m", a.message + COMMIT_TRAILER)
    if r.returncode != 0:
        print("commit failed:", r.stderr.strip())
        return 4
    p = git("push", "-q", "origin", "main")
    print("committed" + ("" if p.returncode == 0 else f"; push failed: {p.stderr.strip()}"))
    return 0 if p.returncode == 0 else 5


if __name__ == "__main__":
    sys.exit(main())
