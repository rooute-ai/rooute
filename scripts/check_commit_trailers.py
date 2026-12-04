#!/usr/bin/env python3
"""Fail when commits in BASE..HEAD, or a PR title/body, carry AI or co-author attribution.

Usage: check_commit_trailers.py BASE_SHA HEAD_SHA
       check_commit_trailers.py --pr      (reads PR_TITLE and PR_BODY env vars)

Commit mode scans `git log --no-merges BASE..HEAD`: full messages plus author
and committer names/emails. Exit 0 clean, 1 on any hit, 2 on a usage/git error.
"""

import os
import re
import subprocess
import sys

IDENTITY_RE = re.compile(
    r"claude|anthropic|opencode|deepseek|noreply@anthropic\.com|noreply@opencode\.ai",
    re.IGNORECASE,
)
MESSAGE_RES = [
    re.compile(r"co-authored-by\s*:", re.IGNORECASE),
    re.compile(r"generated with \[?claude", re.IGNORECASE),
    re.compile(r"claude-session\s*:", re.IGNORECASE),
    re.compile(r"noreply@anthropic\.com|noreply@opencode\.ai", re.IGNORECASE),
]
# Hyphenated "Key-Name: value" trailer lines naming a vendor, e.g. "Reviewed-by: Claude".
TRAILER_VENDOR_RE = re.compile(
    r"^[A-Za-z]+(?:-[A-Za-z]+)+\s*:.*\b(claude|anthropic|opencode|deepseek)\b",
    re.IGNORECASE,
)
FIELDS = "%H%x1f%an%x1f%ae%x1f%cn%x1f%ce%x1f%B%x1e"
IDENTITY_LABELS = ("author name", "author email", "committer name", "committer email")

HINT = """
Fix: reword the offending commits, then push (force-push only your own PR branch):
  git rebase -i <base>        mark each bad commit `reword`, delete the attribution lines
  git commit --amend          for the tip commit only
  git push --force-with-lease
The squash-merge message is built from the PR title and body too: keep those clean.
"""


def read_commits(base: str, head: str) -> list[tuple[str, list[str], str]]:
    out = subprocess.run(
        ["git", "log", "--no-merges", f"--format={FIELDS}", f"{base}..{head}"],
        check=True,
        capture_output=True,
        text=True,
    ).stdout
    commits = []
    for record in out.split("\x1e"):
        record = record.strip("\n")
        if not record:
            continue
        sha, an, ae, cn, ce, body = record.split("\x1f", 5)
        commits.append((sha, [an, ae, cn, ce], body))
    return commits


def text_violations(label: str, text: str) -> list[str]:
    return [
        f"{label}: {line.strip()}"
        for line in text.splitlines()
        if any(rx.search(line) for rx in MESSAGE_RES) or TRAILER_VENDOR_RE.search(line)
    ]


def violations(idents: list[str], body: str) -> list[str]:
    found = [f"{label}: {value}" for label, value in zip(IDENTITY_LABELS, idents, strict=True) if IDENTITY_RE.search(value)]
    return found + text_violations("message", body)


def check_pr() -> int:
    failures = text_violations("PR title", os.environ.get("PR_TITLE", "")) + text_violations(
        "PR body", os.environ.get("PR_BODY", "")
    )
    if not failures:
        print("OK: PR title and body are clean.")
        return 0
    for reason in failures:
        print(f"FAIL {reason}")
    print("\nFix: edit the PR title/body and delete the attribution lines; the gate re-runs on edit.")
    return 1


def main(argv: list[str]) -> int:
    if argv[1:] == ["--pr"]:
        return check_pr()
    if len(argv) != 3:
        print(__doc__, file=sys.stderr)
        return 2
    base, head = argv[1], argv[2]
    try:
        commits = read_commits(base, head)
    except subprocess.CalledProcessError as exc:
        print(f"git log failed for {base}..{head}: {exc.stderr}", file=sys.stderr)
        return 2

    failures = [(sha, reason) for sha, idents, body in commits for reason in violations(idents, body)]
    if not failures:
        print(f"OK: {len(commits)} non-merge commit(s) in {base}..{head} are clean.")
        return 0
    for sha, reason in failures:
        print(f"FAIL {sha}: {reason}")
    print(HINT)
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
