# """
# app.py — the web version of FirstMate.

# Run:
#     uv add fastapi uvicorn
#     python app.py
#     open http://127.0.0.1:8000

# What it does: paste a GitHub repo URL, it clones it, indexes it, shows the
# issues worth trying, and writes the guide for whichever one you pick.

# Everything grounded (repo facts, setup commands, code matches) is produced by
# code. Only the prose comes from the model, and its citations are checked.

# The file is four sections, in the order you would read it:
#     helpers     paths, slugs, GitHub headers
#     indexing    clone -> chunker -> embed -> qdrant
#     guide       issue + index -> matches -> guidelines -> answer
#     routes      the four things the browser calls:
#                 POST /api/load                  start, or reuse an index
#                 GET  /api/progress/{slug}       what indexing is doing
#                 GET  /api/issues/{owner}/{name} five issues worth trying
#                 GET  /api/guide/{owner}/{name}/{number} the guide itself
# """

# import os
# import re
# import subprocess
# import threading
# import time
# from pathlib import Path

# import requests
# from dotenv import load_dotenv
# from fastapi import FastAPI, HTTPException
# from fastapi.responses import HTMLResponse
# from pydantic import BaseModel
# from qdrant_client import QdrantClient
# from qdrant_client.models import Distance, PointStruct, VectorParams
# from sentence_transformers import SentenceTransformer

# from chunker import get_chunks
# from guidelines import extract
# from guide import MIN_SCORE, search
# from issues import get_issues, keep_or_drop

# load_dotenv()
# app = FastAPI(title="FirstMate")

# API = "https://api.github.com"
# MAX_FILES = 2000          # refuse huge repos
# MAX_MB = 60
# JOBS = {}                 # slug -> {"step": str, "done": int, "total": int, "error": str|None}
# FACTS = {}                # repo -> {stars, open_issues, license, last_commit, branch}
# SLUGS = re.compile(r"[^a-zA-Z0-9_.-]+")


# # ---------------------------------------------------------------- helpers

# def headers():
#     h = {"Accept": "application/vnd.github+json"}
#     token = os.environ.get("GITHUB_TOKEN")
#     if token:
#         h["Authorization"] = f"Bearer {token}"
#     return h


# def normalize_repo(text):
#     """Turn whatever was pasted into "owner/name".

#     People paste the address bar URL, the clone URL with .git, an SSH remote, or
#     the plain "owner/name". All of those mean the same repository, so accept them
#     all instead of failing with "not found".
#     """
#     s = (text or "").strip()
#     s = s.removeprefix("git@github.com:")
#     s = re.sub(r"^[a-zA-Z]+://", "", s)        # drop https:// or http://
#     s = re.sub(r"^www\.", "", s)
#     s = re.sub(r"^github\.com/", "", s)
#     s = s.split("?")[0].split("#")[0]
#     parts = [part for part in s.strip("/").split("/") if part]
#     if len(parts) < 2:
#         raise HTTPException(400, "paste a repository like owner/name")
#     repo = f"{parts[0]}/{parts[1]}"
#     return repo[:-4] if repo.endswith(".git") else repo


# def slug_for(repo):
#     return SLUGS.sub("__", repo).lower()


# def clone_path(slug):
#     return Path("repos") / slug


# def index_path(slug):
#     return Path("qdrant_data") / slug


# def repo_relative(file_path, slug):
#     """Cut the clone folder off a path, so citations point inside the repo.

#     The chunker may hand back "pkg/x.py", "repos/owner__name/pkg/x.py" or an
#     absolute path. Whatever it gives us is stored in the index and printed as a
#     github.com/<repo>/blob/<branch>/<file>#L<line> link, so normalise it here.
#     """
#     p = Path(file_path).as_posix()
#     marker = f"repos/{slug}/"
#     if marker in p:
#         p = p.split(marker, 1)[1]
#     return p.lstrip("/")


# TEST_DIRS = {"tests", "test", "testing"}


# def is_test_path(file_path):
#     """True for test code. Tests are never the answer to "where is this bug"."""
#     parts = Path(file_path).parts
#     if not parts:
#         return False
#     if any(part in TEST_DIRS for part in parts):
#         return True
#     return parts[-1].startswith("test_") or parts[-1].endswith("_test.py")


# def already_indexed(slug):
#     """True if a built index exists on disk. Survives restarts, unlike JOBS."""
#     return (index_path(slug) / "collection").exists()


# _model = None


# def model():
#     """Load MiniLM once, not per request."""
#     global _model
#     if _model is None:
#         _model = SentenceTransformer("all-MiniLM-L6-v2")
#     return _model


# def set_job(slug, step, done=0, total=0, error=None, recent=None):
#     prev = JOBS.get(slug, {})
#     JOBS[slug] = {
#         "step": step,
#         "done": done,
#         "total": total,
#         "error": error,
#         "recent": recent if recent is not None else prev.get("recent", []),
#         "started": prev.get("started") or time.time(),
#     }


# # ---------------------------------------------------------------- indexing

# def check_repo(repo):
#     info = requests.get(f"{API}/repos/{repo}", headers=headers(), timeout=20)
#     if info.status_code == 404:
#         raise HTTPException(404, f"repo '{repo}' not found (or private)")
#     if info.status_code in (403, 429):
#         # the real cause is almost always the 60/hour anonymous limit
#         raise HTTPException(
#             429,
#             "GitHub rate limit reached (60/hour without a token). "
#             "Add GITHUB_TOKEN to .env and restart, or wait an hour.",
#         )
#     if info.status_code != 200:
#         raise HTTPException(info.status_code, f"GitHub said {info.status_code}")
#     data = info.json()
#     size_mb = data.get("size", 0) / 1024
#     if size_mb > MAX_MB:
#         raise HTTPException(400, f"repo is {size_mb:.0f} MB, over the {MAX_MB} MB limit")

#     commits = requests.get(
#         f"{API}/repos/{repo}/commits", headers=headers(),
#         params={"per_page": 1}, timeout=20,
#     ).json()
#     FACTS[repo] = {
#         "stars": data.get("stargazers_count"),
#         "open_issues": data.get("open_issues_count"),
#         "license": (data.get("license") or {}).get("spdx_id") or "none",
#         "last_commit": (commits[0]["commit"]["committer"]["date"][:10]
#                         if isinstance(commits, list) and commits else "unknown"),
#         "branch": data.get("default_branch") or "main",
#     }
#     return data


# def run_index(repo, slug):
#     try:
#         target = clone_path(slug)
#         if not target.exists():
#             set_job(slug, "cloning repository…")
#             subprocess.run(
#                 ["git", "clone", "--depth", "1", f"https://github.com/{repo}.git", str(target)],
#                 check=True, capture_output=True, timeout=300,
#             )

#         set_job(slug, "reading files…")
#         chunks = []
#         for c in get_chunks(target):
#             c["file"] = repo_relative(c["file"], slug)
#             if is_test_path(c["file"]):
#                 continue
#             chunks.append(c)

#         if len(chunks) > MAX_FILES * 20:
#             raise RuntimeError("too many chunks to index, pick a smaller repo")

#         BATCH = 32
#         client = QdrantClient(path=str(index_path(slug)))
#         if client.collection_exists("code"):
#             client.delete_collection("code")
#         client.create_collection(
#             "code", vectors_config=VectorParams(size=384, distance=Distance.COSINE),
#         )

#         for start in range(0, len(chunks), BATCH):
#             batch = chunks[start:start + BATCH]
#             vectors = model().encode([c["code"] for c in batch])
#             client.upsert("code", points=[
#                 PointStruct(id=start + i, vector=v.tolist(), payload=c)
#                 for i, (c, v) in enumerate(zip(batch, vectors))
#             ])
#             fresh = [f"{Path(c['file']).name} · {c['name']}" for c in batch]
#             feed = (fresh + JOBS.get(slug, {}).get("recent", []))[:9]
#             set_job(slug, "indexing code", min(start + BATCH, len(chunks)),
#                     len(chunks), recent=feed)

#         client.close()
#         set_job(slug, "ready", len(chunks), len(chunks))
#     except Exception as exc:                       # noqa: BLE001 - report to the page
#         set_job(slug, "failed", error=str(exc))


# # ---------------------------------------------------------------- guide

# class Answer(BaseModel):
#     meaning: str
#     sources: list[dict]
#     reading_order: list[str]
#     approach: str
#     confidence: str


# def build_guide(repo, number):
#     slug = slug_for(repo)
#     issue = requests.get(
#         f"{API}/repos/{repo}/issues/{number}", headers=headers(), timeout=20,
#     ).json()

#     client = QdrantClient(path=str(index_path(slug)))
#     hits = search(issue["title"], model(), client, limit=5)

#     result = {
#         "repo": repo,
#         "branch": FACTS.get(repo, {}).get("branch", "main"),
#         "issue": {"number": issue["number"], "title": issue["title"],
#                   "labels": [l["name"] for l in issue["labels"]],
#                   "comments": issue["comments"]},
#         "matches": [{"score": round(h["score"], 3), "file": h["file"],
#                      "line": h["line"], "name": h["name"]} for h in hits],
#         "guidelines": [
#             {"label": h["label"], "text": h["text"], "file": h["file"], "line": h["line"]}
#             for h in extract(clone_path(slug))
#             if h["label"] in {"PR rules", "install", "test", "lint"}
#         ][:8],
#         "answer": None,
#         "note": None,
#     }

#     if not hits or hits[0]["score"] < MIN_SCORE:
#         result["note"] = "no code in this repo matches that issue closely enough"
#         client.close()
#         return result

#     if not os.environ.get("GROQ_API_KEY"):
#         result["note"] = "no GROQ_API_KEY set — showing the grounded sections only"
#         client.close()
#         return result

#     from groq import Groq

#     blocks = [f"### {h['file']}:{h['line']}  ({h['name']})\n{h['code'][:1200]}" for h in hits]
#     system = (
#         "You help a beginner make their first contribution to an open-source project.\n"
#         "Only mention files and line numbers that appear in the snippets.\n"
#         "Never invent a file, line, or API. Do not write setup or test commands.\n"
#         "'approach' is advice, not fact — keep it short and do not claim certainty.\n"
#         "'reading_order' must be \"path/to/file.py:LINE\" strings from the headers.\n"
#         "Answer with JSON only:\n"
#         '{"meaning": str, "sources": [{"file": str, "line": int, "name": str, '
#         '"why": str}], "reading_order": [str], "approach": str, '
#         '"confidence": "low"|"medium"|"high"}'
#     )
#     user = (f"ISSUE #{issue['number']}: {issue['title']}\n\n"
#             f"{(issue.get('body') or '')[:3000]}\n\nCODE SNIPPETS:\n" + "\n\n".join(blocks))

#     chat = Groq(api_key=os.environ["GROQ_API_KEY"])
#     reply = chat.chat.completions.create(
#         model=os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
#         messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
#         response_format={"type": "json_object"},
#         temperature=0,
#     )
#     answer = Answer.model_validate_json(reply.choices[0].message.content)

#     allowed = {(h["file"], h["line"]) for h in hits}
#     answer.sources = [s for s in answer.sources if (s["file"], s["line"]) in allowed]
#     line_of = {h["file"]: f"{h['file']}:{h['line']}" for h in reversed(hits)}
#     answer.reading_order = [
#         s if ":" in s else line_of.get(s, s) for s in answer.reading_order
#     ]
#     result["answer"] = answer.model_dump()
#     client.close()
#     return result


# def build_issue_list(repo):
#     slug = slug_for(repo)
#     raw = get_issues(repo)
#     kept = [i for i in raw if keep_or_drop(i)[0]]

#     client = QdrantClient(path=str(index_path(slug)))
#     scored = []
#     for issue in kept:
#         hits = search(issue["title"], model(), client, limit=3)
#         if hits and hits[0]["score"] >= MIN_SCORE:
#             scored.append({
#                 "number": issue["number"],
#                 "title": issue["title"],
#                 "labels": [l["name"] for l in issue["labels"]],
#                 "comments": issue["comments"],
#                 "score": round(hits[0]["score"], 3),
#                 "match": f"{hits[0]['file']}:{hits[0]['line']}  {hits[0]['name']}",
#             })
#     client.close()

#     scored.sort(key=lambda i: -i["score"])
#     local = clone_path(slug)
#     return {
#         "repo": repo,
#         "facts": {
#             **FACTS.get(repo, {}),
#             "has_contributing": (local / "CONTRIBUTING.md").exists(),
#             "has_ci": (local / ".github" / "workflows").exists(),
#         },
#         "total_fetched": len(raw), "kept": len(kept),
#         "answerable": len(scored), "issues": scored[:5],
#     }


# # ---------------------------------------------------------------- routes

# class LoadRequest(BaseModel):
#     repo: str


# @app.post("/api/load")
# def load(request: LoadRequest):
#     """Start cloning + indexing in the background."""
#     repo = request.repo.strip().rstrip("/")
#     repo = normalize_repo(repo)
#     slug = slug_for(repo)

#     # check the disk first: a cached repo needs no GitHub call and no re-indexing
#     if already_indexed(slug):
#         set_job(slug, "ready")
#         # A cached repo skips check_repo, but the page still needs the facts
#         # (stars, branch, licence). Best effort: if GitHub is rate-limited the
#         # cached index still opens, just with empty facts.
#         if repo not in FACTS:
#             try:
#                 check_repo(repo)
#             except HTTPException:
#                 pass
#         return {"slug": slug, "repo": repo, "cached": True}

#     check_repo(repo)
#     set_job(slug, "starting…")
#     threading.Thread(target=run_index, args=(repo, slug), daemon=True).start()
#     return {"slug": slug, "repo": repo, "cached": False}


# @app.get("/api/progress/{slug}")
# def progress(slug: str):
#     job = JOBS.get(slug)
#     if job is None:
#         raise HTTPException(404, "unknown job")
#     return {**job,
#             "elapsed": round(time.time() - job.get("started", time.time())),
#             "indexed": already_indexed(slug)}


# @app.get("/api/issues/{owner}/{name}")
# def issues_route(owner: str, name: str):
#     try:
#         return build_issue_list(f"{owner}/{name}")
#     except RuntimeError as exc:
#         raise HTTPException(404, str(exc)) from exc
#     except requests.HTTPError as exc:
#         # 403 from GitHub is nearly always the anonymous 60/hour limit
#         raise HTTPException(
#             429,
#             "GitHub rate limit reached (60/hour without a token). "
#             "Add GITHUB_TOKEN to .env and restart, or wait an hour.",
#         ) from exc


# @app.get("/api/guide/{owner}/{name}/{number}")
# def guide_route(owner: str, name: str, number: int):
#     return build_guide(f"{owner}/{name}", number)


# @app.get("/", response_class=HTMLResponse)
# def home():
#     return Path("index.html").read_text(encoding="utf-8")


# if __name__ == "__main__":
#     import uvicorn

#     uvicorn.run(app, host="0.0.0.0", port=8000)


































"""
app.py — the web version of FirstMate.

Run:
    uv add fastapi uvicorn
    python app.py
    open http://127.0.0.1:8000

What it does: paste a GitHub repo URL, it clones it, indexes it, shows the
issues worth trying, and writes the guide for whichever one you pick.

Everything grounded (repo facts, setup commands, code matches) is produced by
code. Only the prose comes from the model, and its citations are checked.

The file is four sections, in the order you would read it:
    helpers     paths, slugs, GitHub headers
    indexing    clone -> chunker -> embed -> qdrant
    guide       issue + index -> matches -> guidelines -> answer
    routes      the four things the browser calls:
                POST /api/load                  start, or reuse an index
                GET  /api/progress/{slug}       what indexing is doing
                GET  /api/issues/{owner}/{name} five issues worth trying
                GET  /api/guide/{owner}/{name}/{number} the guide itself
"""

import os
import re
import subprocess
import threading
import time
from pathlib import Path

import requests
from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from qdrant_client import QdrantClient
from qdrant_client.models import Distance, PointStruct, VectorParams
from sentence_transformers import SentenceTransformer

from chunker import get_chunks
from guidelines import extract
from guide import MIN_SCORE, search
from issues import get_issues, keep_or_drop

load_dotenv()
app = FastAPI(title="FirstMate")

API = "https://api.github.com"
MAX_FILES = 2000          # refuse huge repos
MAX_MB = 60
JOBS = {}                 # slug -> {"step": str, "done": int, "total": int, "error": str|None}
FACTS = {}                # repo -> {stars, open_issues, license, last_commit, branch}
SLUGS = re.compile(r"[^a-zA-Z0-9_.-]+")


# ---------------------------------------------------------------- helpers

def headers():
    h = {"Accept": "application/vnd.github+json"}
    token = os.environ.get("GITHUB_TOKEN")
    if token:
        h["Authorization"] = f"Bearer {token}"
    return h


def normalize_repo(text):
    """Turn whatever was pasted into "owner/name".

    People paste the address bar URL, the clone URL with .git, an SSH remote, or
    the plain "owner/name". All of those mean the same repository, so accept them
    all instead of failing with "not found".
    """
    s = (text or "").strip()
    s = s.removeprefix("git@github.com:")
    s = re.sub(r"^[a-zA-Z]+://", "", s)        # drop https:// or http://
    s = re.sub(r"^www\.", "", s)
    s = re.sub(r"^github\.com/", "", s)
    s = s.split("?")[0].split("#")[0]
    parts = [part for part in s.strip("/").split("/") if part]
    if len(parts) < 2:
        raise HTTPException(400, "paste a repository like owner/name")
    repo = f"{parts[0]}/{parts[1]}"
    return repo[:-4] if repo.endswith(".git") else repo


def slug_for(repo):
    return SLUGS.sub("__", repo).lower()


def clone_path(slug):
    return Path("repos") / slug


def index_path(slug):
    return Path("qdrant_data") / slug


def repo_relative(file_path, slug):
    """Cut the clone folder off a path, so citations point inside the repo.

    The chunker may hand back "pkg/x.py", "repos/owner__name/pkg/x.py" or an
    absolute path. Whatever it gives us is stored in the index and printed as a
    github.com/<repo>/blob/<branch>/<file>#L<line> link, so normalise it here.
    """
    p = Path(file_path).as_posix()
    marker = f"repos/{slug}/"
    if marker in p:
        p = p.split(marker, 1)[1]
    return p.lstrip("/")


TEST_DIRS = {"tests", "test", "testing"}


def is_test_path(file_path):
    """True for test code. Tests are never the answer to "where is this bug"."""
    parts = Path(file_path).parts
    if not parts:
        return False
    if any(part in TEST_DIRS for part in parts):
        return True
    return parts[-1].startswith("test_") or parts[-1].endswith("_test.py")


def already_indexed(slug):
    """True if a built index exists on disk. Survives restarts, unlike JOBS."""
    return (index_path(slug) / "collection").exists()


_model = None


def model():
    """Load MiniLM once, not per request."""
    global _model
    if _model is None:
        _model = SentenceTransformer("all-MiniLM-L6-v2")
    return _model


def set_job(slug, step, done=0, total=0, error=None, recent=None):
    prev = JOBS.get(slug, {})
    JOBS[slug] = {
        "step": step,
        "done": done,
        "total": total,
        "error": error,
        "recent": recent if recent is not None else prev.get("recent", []),
        "started": prev.get("started") or time.time(),
    }


# ---------------------------------------------------------------- indexing

def check_repo(repo):
    info = requests.get(f"{API}/repos/{repo}", headers=headers(), timeout=20)
    if info.status_code == 404:
        raise HTTPException(404, f"repo '{repo}' not found (or private)")
    if info.status_code in (403, 429):
        # the real cause is almost always the 60/hour anonymous limit
        raise HTTPException(
            429,
            "GitHub rate limit reached (60/hour without a token). "
            "Add GITHUB_TOKEN to .env and restart, or wait an hour.",
        )
    if info.status_code != 200:
        raise HTTPException(info.status_code, f"GitHub said {info.status_code}")
    data = info.json()
    size_mb = data.get("size", 0) / 1024
    if size_mb > MAX_MB:
        raise HTTPException(400, f"repo is {size_mb:.0f} MB, over the {MAX_MB} MB limit")

    commits = requests.get(
        f"{API}/repos/{repo}/commits", headers=headers(),
        params={"per_page": 1}, timeout=20,
    ).json()
    FACTS[repo] = {
        "stars": data.get("stargazers_count"),
        "open_issues": data.get("open_issues_count"),
        "license": (data.get("license") or {}).get("spdx_id") or "none",
        "last_commit": (commits[0]["commit"]["committer"]["date"][:10]
                        if isinstance(commits, list) and commits else "unknown"),
        "branch": data.get("default_branch") or "main",
    }
    return data


def run_index(repo, slug):
    try:
        target = clone_path(slug)
        if not target.exists():
            set_job(slug, "cloning repository…")
            subprocess.run(
                ["git", "clone", "--depth", "1", f"https://github.com/{repo}.git", str(target)],
                check=True, capture_output=True, timeout=300,
            )

        set_job(slug, "reading files…")
        chunks = []
        for c in get_chunks(target):
            c["file"] = repo_relative(c["file"], slug)
            if is_test_path(c["file"]):
                continue
            chunks.append(c)

        if len(chunks) > MAX_FILES * 20:
            raise RuntimeError("too many chunks to index, pick a smaller repo")

        BATCH = 32
        client = QdrantClient(path=str(index_path(slug)))
        if client.collection_exists("code"):
            client.delete_collection("code")
        client.create_collection(
            "code", vectors_config=VectorParams(size=384, distance=Distance.COSINE),
        )

        for start in range(0, len(chunks), BATCH):
            batch = chunks[start:start + BATCH]
            vectors = model().encode([c["code"] for c in batch])
            client.upsert("code", points=[
                PointStruct(id=start + i, vector=v.tolist(), payload=c)
                for i, (c, v) in enumerate(zip(batch, vectors))
            ])
            fresh = [f"{Path(c['file']).name} · {c['name']}" for c in batch]
            feed = (fresh + JOBS.get(slug, {}).get("recent", []))[:9]
            set_job(slug, "indexing code", min(start + BATCH, len(chunks)),
                    len(chunks), recent=feed)

        client.close()
        set_job(slug, "ready", len(chunks), len(chunks))
    except Exception as exc:                       # noqa: BLE001 - report to the page
        set_job(slug, "failed", error=str(exc))


# ---------------------------------------------------------------- guide

class Answer(BaseModel):
    meaning: str
    sources: list[dict]
    reading_order: list[str]
    approach: str
    confidence: str


def build_guide(repo, number):
    slug = slug_for(repo)
    issue = requests.get(
        f"{API}/repos/{repo}/issues/{number}", headers=headers(), timeout=20,
    ).json()

    client = QdrantClient(path=str(index_path(slug)))
    hits = search(issue["title"], model(), client, limit=5)

    result = {
        "repo": repo,
        "branch": FACTS.get(repo, {}).get("branch", "main"),
        "issue": {"number": issue["number"], "title": issue["title"],
                  "labels": [l["name"] for l in issue["labels"]],
                  "comments": issue["comments"]},
        "matches": [{"score": round(h["score"], 3), "file": h["file"],
                     "line": h["line"], "name": h["name"]} for h in hits],
        "guidelines": [
            # same normalisation as the code matches: a quoted line from
            # CONTRIBUTING.md must link to CONTRIBUTING.md, not to the clone folder
            {"label": h["label"], "text": h["text"],
             "file": repo_relative(h["file"], slug), "line": h["line"]}
            for h in extract(clone_path(slug))
            if h["label"] in {"PR rules", "install", "test", "lint"}
        ][:8],
        "answer": None,
        "note": None,
    }

    if not hits or hits[0]["score"] < MIN_SCORE:
        result["note"] = "no code in this repo matches that issue closely enough"
        client.close()
        return result

    if not os.environ.get("GROQ_API_KEY"):
        result["note"] = "no GROQ_API_KEY set — showing the grounded sections only"
        client.close()
        return result

    from groq import Groq

    blocks = [f"### {h['file']}:{h['line']}  ({h['name']})\n{h['code'][:1200]}" for h in hits]
    system = (
        "You help a beginner make their first contribution to an open-source project.\n"
        "Only mention files and line numbers that appear in the snippets.\n"
        "Never invent a file, line, or API. Do not write setup or test commands.\n"
        "'approach' is advice, not fact — keep it short and do not claim certainty.\n"
        "'reading_order' must be \"path/to/file.py:LINE\" strings from the headers.\n"
        "Answer with JSON only:\n"
        '{"meaning": str, "sources": [{"file": str, "line": int, "name": str, '
        '"why": str}], "reading_order": [str], "approach": str, '
        '"confidence": "low"|"medium"|"high"}'
    )
    user = (f"ISSUE #{issue['number']}: {issue['title']}\n\n"
            f"{(issue.get('body') or '')[:3000]}\n\nCODE SNIPPETS:\n" + "\n\n".join(blocks))

    chat = Groq(api_key=os.environ["GROQ_API_KEY"])
    reply = chat.chat.completions.create(
        model=os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
        messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
        response_format={"type": "json_object"},
        temperature=0,
    )
    answer = Answer.model_validate_json(reply.choices[0].message.content)

    allowed = {(h["file"], h["line"]) for h in hits}
    answer.sources = [s for s in answer.sources if (s["file"], s["line"]) in allowed]
    line_of = {h["file"]: f"{h['file']}:{h['line']}" for h in reversed(hits)}
    answer.reading_order = [
        s if ":" in s else line_of.get(s, s) for s in answer.reading_order
    ]
    result["answer"] = answer.model_dump()
    client.close()
    return result


def build_issue_list(repo):
    slug = slug_for(repo)
    raw = get_issues(repo)
    kept = [i for i in raw if keep_or_drop(i)[0]]

    client = QdrantClient(path=str(index_path(slug)))
    scored = []
    for issue in kept:
        hits = search(issue["title"], model(), client, limit=3)
        if hits and hits[0]["score"] >= MIN_SCORE:
            scored.append({
                "number": issue["number"],
                "title": issue["title"],
                "labels": [l["name"] for l in issue["labels"]],
                "comments": issue["comments"],
                "score": round(hits[0]["score"], 3),
                "match": f"{hits[0]['file']}:{hits[0]['line']}  {hits[0]['name']}",
            })
    client.close()

    scored.sort(key=lambda i: -i["score"])
    local = clone_path(slug)
    return {
        "repo": repo,
        "facts": {
            **FACTS.get(repo, {}),
            "has_contributing": (local / "CONTRIBUTING.md").exists(),
            "has_ci": (local / ".github" / "workflows").exists(),
        },
        "total_fetched": len(raw), "kept": len(kept),
        "answerable": len(scored), "issues": scored[:5],
    }


# ---------------------------------------------------------------- routes

class LoadRequest(BaseModel):
    repo: str


@app.post("/api/load")
def load(request: LoadRequest):
    """Start cloning + indexing in the background."""
    repo = request.repo.strip().rstrip("/")
    repo = normalize_repo(repo)
    slug = slug_for(repo)

    # check the disk first: a cached repo needs no GitHub call and no re-indexing
    if already_indexed(slug):
        set_job(slug, "ready")
        # A cached repo skips check_repo, but the page still needs the facts
        # (stars, branch, licence). Best effort: if GitHub is rate-limited the
        # cached index still opens, just with empty facts.
        if repo not in FACTS:
            try:
                check_repo(repo)
            except HTTPException:
                pass
        return {"slug": slug, "repo": repo, "cached": True}

    check_repo(repo)
    set_job(slug, "starting…")
    threading.Thread(target=run_index, args=(repo, slug), daemon=True).start()
    return {"slug": slug, "repo": repo, "cached": False}


@app.get("/api/progress/{slug}")
def progress(slug: str):
    job = JOBS.get(slug)
    if job is None:
        raise HTTPException(404, "unknown job")
    return {**job,
            "elapsed": round(time.time() - job.get("started", time.time())),
            "indexed": already_indexed(slug)}


@app.get("/api/issues/{owner}/{name}")
def issues_route(owner: str, name: str):
    try:
        return build_issue_list(f"{owner}/{name}")
    except RuntimeError as exc:
        raise HTTPException(404, str(exc)) from exc
    except requests.HTTPError as exc:
        # 403 from GitHub is nearly always the anonymous 60/hour limit
        raise HTTPException(
            429,
            "GitHub rate limit reached (60/hour without a token). "
            "Add GITHUB_TOKEN to .env and restart, or wait an hour.",
        ) from exc


@app.get("/api/guide/{owner}/{name}/{number}")
def guide_route(owner: str, name: str, number: int):
    return build_guide(f"{owner}/{name}", number)


@app.get("/", response_class=HTMLResponse)
def home():
    return Path("index.html").read_text(encoding="utf-8")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="0.0.0.0", port=8000)
