"""
guide.py — take an issue/query, find the code, let the LLM write the guide.

Setup (once):
  1. Get a free API key at console.groq.com
  2. Create a file called .env in the FirstMate folder with this line:
         GROQ_API_KEY=your_key_here
  3. Put .env in .gitignore

Run:
  python guide.py Borders between Voronoi cells are drawn twice
"""

import json
import os
import sys

from dotenv import load_dotenv
from groq import Groq
from pydantic import BaseModel
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

load_dotenv()

# below this score we refuse to answer instead of guessing
MIN_SCORE = 0.40

# how much of each chunk we send to the LLM (keeps the prompt small)
MAX_CHARS_PER_CHUNK = 1200


# ---------- 1. the shape of the answer ----------

class Source(BaseModel):
    file: str          # must be one of the files we sent
    line: int          # must be one of the lines we sent
    name: str          # function/class name
    why: str           # one sentence: why this matters for the issue


class Guide(BaseModel):
    meaning: str            # what the issue is about, in simple words
    sources: list[Source]   # where to look
    reading_order: list[str]  # e.g. ["pkg/module.py:108", "pkg/other.py:547"]
    confidence: str         # "low" | "medium" | "high"


# ---------- 2. find candidate code ----------

def search(query, model, client, limit=5):
    result = client.query_points(
        collection_name="code",
        query=model.encode(query).tolist(),
        limit=limit,
    )
    hits = []
    for point in result.points:
        hits.append({
            "file": point.payload["file"],
            "line": point.payload["line"],
            "name": point.payload["name"],
            "code": point.payload["code"],
            "score": point.score,
        })
    return hits


# ---------- 3. build the prompt ----------

def build_prompt(query, hits):
    blocks = []
    for h in hits:
        blocks.append(
            f"### {h['file']}:{h['line']}  ({h['name']})\n"
            f"{h['code'][:MAX_CHARS_PER_CHUNK]}"
        )
    code_text = "\n\n".join(blocks)

    system = (
        "You are helping a beginner understand an open-source codebase.\n"
        "You will get an issue report and a few code snippets that a search found.\n"
        "Explain what the issue means and which snippets matter, and why.\n"
        "RULES:\n"
        "- Only use files and line numbers that appear in the snippets you were given.\n"
        "- Never invent a file name or line number.\n"
        "- If the snippets do not actually address the issue, say so in 'meaning' "
        "and set confidence to 'low'.\n"
        "- Answer with JSON only, matching this schema:\n"
        "- 'reading_order' must be a list of \"path/to/file.py:LINE\" strings copied from "
        "the snippet headers, most useful first. "
        'Example: ["pkg/module.py:108", "pkg/other.py:547"]\n'
        '{"meaning": str, "sources": [{"file": str, "line": int, "name": str, "why": str}], '
        '"reading_order": [str], "confidence": "low"|"medium"|"high"}'
    )

    user = f"ISSUE:\n{query}\n\nCODE SNIPPETS:\n{code_text}"
    return system, user


# ---------- 4. main ----------

def main():
    query = " ".join(sys.argv[1:]).strip()
    if not query:
        print("usage: python guide.py <issue title or question>")
        return

    model = SentenceTransformer("all-MiniLM-L6-v2")
    qdrant = QdrantClient(path="qdrant_data")

    hits = search(query, model, qdrant)

    print("query:", query)
    print("retrieved:")
    for h in hits:
        print(f"  {round(h['score'], 3)}  {h['file']}:{h['line']}  {h['name']}")

    # the guard: qdrant always returns something, so decide if it's good enough
    if not hits or hits[0]["score"] < MIN_SCORE:
        print(f"\nNo good match (best score {hits[0]['score']:.3f} < {MIN_SCORE}).")
        print("The answer is probably not in this index.")
        return

    system, user = build_prompt(query, hits)

    groq = Groq(api_key=os.environ["GROQ_API_KEY"])
    response = groq.chat.completions.create(
        model=os.environ.get("GROQ_MODEL", "openai/gpt-oss-120b"),
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )

    raw = response.choices[0].message.content
    guide = Guide.model_validate_json(raw)

    # TRUST CHECK: keep only citations that were really in what we sent.
    # The schema cannot catch a made-up file on its own.
    allowed = {(h["file"], h["line"]) for h in hits}
    kept = [s for s in guide.sources if (s.file, s.line) in allowed]
    if len(kept) != len(guide.sources):
        print(f"\n[warning] dropped {len(guide.sources) - len(kept)} invented citation(s)")
    guide.sources = kept

    # keep a plain log so you can review quality later without an eval harness
    with open("log.jsonl", "a", encoding="utf-8") as f:
        f.write(json.dumps({
            "query": query,
            "top_score": round(hits[0]["score"], 3),
            "retrieved": [f"{h['file']}:{h['line']}" for h in hits],
            "cited": [f"{s.file}:{s.line}" for s in guide.sources],
            "confidence": guide.confidence,
        }) + "\n")

    print("\n--- what the issue means " + "-" * 30)
    print(guide.meaning)

    print("\n--- where to look " + "-" * 37)
    for s in guide.sources:
        print(f"  {s.file}:{s.line}  {s.name}")
        print(f"     {s.why}")

    print("\n--- reading order " + "-" * 35)
    for i, step in enumerate(guide.reading_order, 1):
        print(f"  {i}. {step}")

    print(f"\nconfidence: {guide.confidence}")

    qdrant.close()


if __name__ == "__main__":
    main()
