"""
issues.py — the issue finder: fetch open issues, drop the useless ones,
then keep only the ones our code index can actually answer.

Setup:
  .env needs
      GITHUB_TOKEN=github_pat_...

Run:
  python issues.py owner/repo
"""

import os
import sys

import requests
from dotenv import load_dotenv
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

from guide import search          # reuse the retriever we already built

load_dotenv()

API = "https://api.github.com"

# ---- filters: what we refuse to show ----
SKIP_LABELS = {
    "needs design", "design", "discussion", "rfc", "epic",
    "blocked", "question", "wontfix", "duplicate",
}
SKIP_TITLE_STARTS = (
    "proposal", "question", "rfc", "decide", "discussion",
    "tracking issue", "idea",
)
MAX_COMMENTS = 10
MIN_BODY_CHARS = 100

# ---- the gate: an issue with no retrievable code is a dead end ----
GATE_SCORE = 0.40
HOW_MANY = 5


def get_issues(repo, max_issues=200):
    """Fetch open issues for 'owner/name', newest first."""
    headers = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        headers["Authorization"] = f"Bearer {token}"

    issues, page = [], 1
    while len(issues) < max_issues:
        response = requests.get(
            f"{API}/repos/{repo}/issues",
            headers=headers,
            params={
                "state": "open",
                "per_page": 100,
                "page": page,
                "sort": "created",
                "direction": "desc",
            },
            timeout=20,
        )
        if response.status_code == 401:
            raise RuntimeError("GitHub rejected GITHUB_TOKEN - check .env")
        if response.status_code == 404:
            raise RuntimeError(f"repo '{repo}' not found (or private)")
        response.raise_for_status()

        batch = response.json()
        if not batch:
            break
        issues.extend(batch)
        page += 1

        if len(batch) < 100:
            break

    return issues[:max_issues]


def keep_or_drop(issue):
    """Return (True, "") to keep, or (False, reason) to drop."""
    if "pull_request" in issue:
        return False, "is a pull request, not an issue"

    if issue.get("assignee"):
        return False, "already assigned"

    labels = {label["name"].lower() for label in issue["labels"]}
    blocked = labels & SKIP_LABELS
    if blocked:
        return False, f"label: {', '.join(sorted(blocked))}"

    title = issue["title"].strip().lower()
    if title.startswith(SKIP_TITLE_STARTS):
        return False, "sounds like a discussion, not a task"

    if issue["comments"] > MAX_COMMENTS:
        return False, f"too many comments (> {MAX_COMMENTS})"

    if len(issue.get("body") or "") < MIN_BODY_CHARS:
        return False, "body too short to act on"

    return True, ""


def gate(issues, model, client):
    """Keep only issues whose title finds real code. Returns them scored."""
    passed, failed = [], 0
    for issue in issues:
        hits = search(issue["title"], model, client, limit=3)
        if not hits or hits[0]["score"] < GATE_SCORE:
            failed += 1
            continue
        issue["best_score"] = hits[0]["score"]
        issue["best_match"] = f"{hits[0]['file']}:{hits[0]['line']}  {hits[0]['name']}"
        passed.append(issue)

    passed.sort(key=lambda i: -i["best_score"])
    return passed, failed


def main():
    if len(sys.argv) < 2:
        print("usage: python issues.py owner/repo")
        return

    repo = sys.argv[1].strip().strip("/")
    issues = get_issues(repo)
    print(f"fetched {len(issues)} open issues from {repo}\n")

    kept, dropped = [], {}
    for issue in issues:
        ok, reason = keep_or_drop(issue)
        if ok:
            kept.append(issue)
        else:
            dropped[reason] = dropped.get(reason, 0) + 1

    print(f"dropped {len(issues) - len(kept)}:")
    for reason, count in sorted(dropped.items(), key=lambda x: -x[1]):
        print(f"  {count:3}  {reason}")

    print(f"\nchecking {len(kept)} remaining against the code index...")
    model = SentenceTransformer("all-MiniLM-L6-v2")
    qdrant = QdrantClient(path="qdrant_data")
    passed, failed = gate(kept, model, qdrant)
    qdrant.close()

    print(f"no code found for {failed} of them (dropped)\n")

    if not passed:
        print("Nothing here is answerable with the current index.")
        return

    print(f"top {min(HOW_MANY, len(passed))}:\n")
    for issue in passed[:HOW_MANY]:
        labels = ", ".join(label["name"] for label in issue["labels"]) or "-"
        print(f"  #{issue['number']}  {issue['title']}")
        print(f"        {labels}  |  {issue['comments']} comments")
        print(f"        best match {round(issue['best_score'], 3)}: {issue['best_match']}")
        print()


if __name__ == "__main__":
    main()
