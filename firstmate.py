"""
firstmate.py — repo + issue number in, a guide out.

    python firstmate.py owner/repo 123
    python firstmate.py owner/repo 123 --dry-run    # no LLM call, shows the prompt

Needs:
    .env with GROQ_API_KEY, GROQ_MODEL, GITHUB_TOKEN
    a clone at repos/<name>  (git clone --depth 1 https://github.com/<owner>/<name> repos/<name>)
    qdrant_data/ built by embedder.py

Design rule: the LLM never retypes a command. Setup/test/lint lines are printed
straight from CONTRIBUTING.md, verbatim, with file:line. The model only writes
prose about code, and every citation it gives is checked before printing.
"""

import os
import sys

import requests
from dotenv import load_dotenv
from pydantic import BaseModel
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

from guidelines import extract
from guide import search, MIN_SCORE

load_dotenv()

API = "https://api.github.com"


# ---------- the answer we accept from the model ----------

class Source(BaseModel):
    file: str
    line: int
    name: str
    why: str


class Answer(BaseModel):
    meaning: str                 # what the issue is about
    sources: list[Source]        # where to look, cited
    reading_order: list[str]     # "path/to/file.py:LINE"
    approach: str                # ADVISORY: how one might start. never presented as fact
    confidence: str              # low | medium | high


# ---------- GitHub ----------

def headers():
    h = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def get_issue(repo, number):
    r = requests.get(f"{API}/repos/{repo}/issues/{number}", headers=headers(), timeout=20)
    r.raise_for_status()
    return r.json()


def repo_card(repo, local_path):
    """Six facts, no guessing. Each one is a real field."""
    info = requests.get(f"{API}/repos/{repo}", headers=headers(), timeout=20).json()
    commits = requests.get(
        f"{API}/repos/{repo}/commits", headers=headers(),
        params={"per_page": 1}, timeout=20,
    ).json()
    last = commits[0]["commit"]["committer"]["date"][:10] if commits else "unknown"
    return {
        "stars": info.get("stargazers_count"),
        "open_issues": info.get("open_issues_count"),
        "license": (info.get("license") or {}).get("spdx_id", "none"),
        "last_commit": last,
        "has_contributing": (local_path / "CONTRIBUTING.md").exists(),
        "has_ci": (local_path / ".github" / "workflows").exists(),
    }


# ---------- the prompt ----------

def build_prompt(issue, hits):
    blocks = []
    for h in hits:
        blocks.append(
            f"### {h['file']}:{h['line']}  ({h['name']})\n"
            f"{h['code'][:1200]}"
        )
    snippets = "\n\n".join(blocks)

    body = (issue.get("body") or "")[:3000]

    system = (
        "You help a beginner make their first contribution to an open-source project.\n"
        "You get one issue report and the code snippets a search found for it.\n"
        "RULES:\n"
        "- Only mention files and line numbers that appear in the snippets.\n"
        "- Never invent a file name, line number, or API.\n"
        "- Do not write setup, install or test commands — they are printed separately.\n"
        "- 'approach' is advice, not fact: describe how someone might start, keep it "
        "short, and do not claim the fix is certain.\n"
        "- If the snippets do not really match the issue, set confidence to 'low'.\n"
        "- 'reading_order' must be \"path/to/file.py:LINE\" strings from the snippet "
        'headers. Example: ["pkg/module.py:108", "pkg/other.py:547"]\n'
        "- Answer with JSON only:\n"
        '{"meaning": str, '
        '"sources": [{"file": str, "line": int, "name": str, "why": str}], '
        '"reading_order": [str], "approach": str, '
        '"confidence": "low"|"medium"|"high"}'
    )

    user = f"ISSUE #{issue['number']}: {issue['title']}\n\n{body}\n\nCODE SNIPPETS:\n{snippets}"
    return system, user


# ---------- printing ----------

def print_card(card):
    print("repo " + "-" * 44)
    print(f"  {card['stars']} stars · {card['open_issues']} open issues · "
          f"last commit {card['last_commit']} · {card['license']}")
    print(f"  CONTRIBUTING.md: {'yes' if card['has_contributing'] else 'no'} · "
          f"CI workflows: {'yes' if card['has_ci'] else 'no'}")


def print_guidelines(hits):
    """Prefer CONTRIBUTING over README, at most 2 lines per label."""
    wanted = ["PR rules", "install", "test", "lint"]
    print("\nhow to work in this repo " + "-" * 31)
    for label in wanted:
        group = [h for h in hits if h["label"] == label]
        group.sort(key=lambda h: 0 if "CONTRIBUTING" in h["file"] else 1)
        for hit in group[:2]:
            print(f"  [{label}] {hit['text']}")
            print(f"      {hit['file']}:{hit['line']}")


# ---------- main ----------

def main():
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    dry_run = "--dry-run" in sys.argv

    if len(args) < 2:
        print("usage: python firstmate.py owner/repo ISSUE_NUMBER [--dry-run]")
        return

    repo, number = args[0].strip().strip("/"), args[1]
    local_path = __import__("pathlib").Path("repos") / repo.split("/")[-1]

    issue = get_issue(repo, number)
    print(f"issue #{issue['number']}: {issue['title']}\n")

    card = repo_card(repo, local_path)
    print_card(card)

    model = SentenceTransformer("all-MiniLM-L6-v2")
    qdrant = QdrantClient(path="qdrant_data")
    hits = search(issue["title"], model, qdrant)

    if not hits or hits[0]["score"] < MIN_SCORE:
        print(f"\nno good code match (best {hits[0]['score']:.3f} < {MIN_SCORE}) — stopping")
        qdrant.close()
        return

    print("\ncode matches " + "-" * 40)
    for h in hits:
        print(f"  {round(h['score'], 3)}  {h['file']}:{h['line']}  {h['name']}")

    print_guidelines(extract(local_path))

    system, user = build_prompt(issue, hits)

    if dry_run:
        print("\n--- DRY RUN: prompt that would be sent " + "-" * 14)
        print(f"[system] {len(system)} chars")
        print(f"[user]   {len(user)} chars")
        print(user[:600] + " ...")
        qdrant.close()
        return

    from groq import Groq

    client = Groq(api_key=os.environ["GROQ_API_KEY"])
    response = client.chat.completions.create(
        model=os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )
    answer = Answer.model_validate_json(response.choices[0].message.content)

    # trust check: drop any citation we did not hand over
    allowed = {(h["file"], h["line"]) for h in hits}
    kept = [s for s in answer.sources if (s.file, s.line) in allowed]
    if len(kept) != len(answer.sources):
        print(f"\n[warning] dropped {len(answer.sources) - len(kept)} invented citation(s)")
    answer.sources = kept

    line_of = {}
    for h in hits:
        line_of.setdefault(h["file"], f"{h['file']}:{h['line']}")
    answer.reading_order = [
        step if ":" in step else line_of.get(step, step)
        for step in answer.reading_order
    ]

    print("\nwhat the issue means " + "-" * 33)
    print(answer.meaning)

    print("\nwhere to look " + "-" * 38)
    for s in answer.sources:
        print(f"  {s.file}:{s.line}  {s.name}")
        print(f"     {s.why}")

    print("\nread in this order " + "-" * 32)
    for i, step in enumerate(answer.reading_order, 1):
        print(f"  {i}. {step}")

    print("\npossible approach " + "-" * 33)
    print("  (advice from a model, not verified — you decide)")
    print("  " + answer.approach.replace("\n", "\n  "))

    print(f"\nconfidence: {answer.confidence}")
    qdrant.close()


if __name__ == "__main__":
    main()
