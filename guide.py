import json
import os
import sys

from dotenv import load_dotenv
from groq import Groq
from pydantic import BaseModel
from qdrant_client import QdrantClient
from sentence_transformers import SentenceTransformer

load_dotenv()

MIN_SCORE = 0.40

MAX_CHARS_PER_CHUNK = 1200


# define schemas

class Source(BaseModel):
    file : str
    line : int
    name : str
    why : str


class Guide(BaseModel):
    meaning : str
    sources : list[Source]
    reading_order : list[str]
    confidence : str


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


# llm call

def build_prompt(query,hits):
    blocks = []
    for h in hits:
        blocks.append(
            f"### {h['file']}:{h['line']}  ({h['name']})\n"
            f"{h['code'][:MAX_CHARS_PER_CHUNK]}"
        )

    code_text  = "\n\n".join(blocks)

    system = (
        "You are helping a beginner understand an open-source codebase.\n"
        "You will get an issue report and a few code snippets that a search found.\n"
        "Explain what the issue means and which snippets matter, and why.\n"
        "RULES:\n"
        "- Only use files and line numbers that appear in the snippets you were given.\n"
        "- Never invent a file name or line number.\n"
        "- If the snippets do not actually address the issue, say so in 'meaning' "
        "and set confidence to 'low'.\n"
        "- 'reading_order' must be a list of \"path/to/file.py:LINE\" strings copied from "
        "the snippet headers, most useful first. "
        'Example: ["mesa/agent.py:108", "mesa/model.py:547"]\n'
        "- Answer with JSON only, matching this schema:\n"
        '{"meaning": str, '
        '"sources": [{"file": str, "line": int, "name": str, "why": str}], '
        '"reading_order": [str], '
        '"confidence": "low"|"medium"|"high"}'
    )

    user = f"ISSUE:\n{query}\n\nCODE SNIPPETS:\n{code_text}"
    return system ,user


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


    if not hits or hits[0]["score"] < MIN_SCORE:
        print(f"\nNo good match (best score {hits[0]['score']:.3f} < {MIN_SCORE}).")
        print("The answer is probably not in this index.")
        return

    system, user = build_prompt(query, hits)

    groq = Groq(api_key=os.environ["GROQ_API_KEY"])
    response = groq.chat.completions.create(
        model="openai/gpt-oss-120b",
        messages=[
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
        response_format={"type": "json_object"},
        temperature=0,
    )

    raw = response.choices[0].message.content
    guide = Guide.model_validate_json(raw)



    allowed = {(h["file"], h["line"]) for h in hits}
    kept = [s for s in guide.sources if (s.file, s.line) in allowed]
    if len(kept) != len(guide.sources):
        print(f"\n[warning] dropped {len(guide.sources) - len(kept)} invented citation(s)")
    guide.sources = kept

    
    line_of = {}
    for h in hits:
        line_of.setdefault(h["file"], f"{h['file']}:{h['line']}")
    guide.reading_order = [
        step if ":" in step else line_of.get(step, step)
        for step in guide.reading_order
    ]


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
