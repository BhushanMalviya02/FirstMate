import re
import sys
from pathlib import Path

DOC_FILES = ("CONTRIBUTING.md", "README.md", "docs/development/standards.md",
             "docs/development/index.md", ".github/pull_request_template.md")

COMMAND_PATTERNS = [
    ("install", r"pip install|uv sync|uv add|pip install -e|conda install"),
    ("test",    r"pytest|python -m pytest|tox|nox"),
    ("lint",    r"pre-commit|ruff|black|mypy|flake8"),
    ("fork/branch", r"git checkout -b|git switch -c|fork"),
    ("build",   r"python -m build|sphinx-build|mkdocs build"),
]

RULE_PATTERNS = [
    ("PR rules", r"one open PR at a time|\bPR\b.{0,40}(limit|at a time)"),
    ("tests required", r"every behaviour change comes with tests|coverage didn.t go down"),
    ("style", r"PEP 8|Google-style docstrings|docstring"),
    ("deprecation", r"deprecat"),
]


def find_doc_files(folder):
    folder = Path(folder)
    found = []
    for name in DOC_FILES:
        path = folder / name
        if path.exists():
            found.append(path)
    if not found:                     
        found = sorted(folder.glob("*.md"))[:3]
    return found


def extract(folder):
    """Return [{kind, label, file, line, text}] — every hit cites its source."""
    hits = []

    for path in find_doc_files(folder):
        lines = path.read_text(encoding="utf-8", errors="ignore").splitlines()
        in_code_block = False

        for number, line in enumerate(lines, 1):
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code_block = not in_code_block
                continue
            if not stripped:
                continue
            if stripped.startswith("[") and "]:" in stripped:   
                continue

            for label, pattern in COMMAND_PATTERNS:
                if re.search(pattern, stripped, re.IGNORECASE):
                    hits.append({
                        "kind": "command", "label": label,
                        "file": path.as_posix(), "line": number,
                        "text": stripped[:160],
                    })
                    break

            for label, pattern in RULE_PATTERNS:
                if re.search(pattern, stripped, re.IGNORECASE):
                    hits.append({
                        "kind": "rule", "label": label,
                        "file": path.as_posix(), "line": number,
                        "text": stripped[:160],
                    })
                    break

    seen, unique = set(), []
    for hit in hits:
        key = (hit["label"], hit["text"])
        if key not in seen:
            seen.add(key)
            unique.append(hit)
    return unique


def main():
    if len(sys.argv) < 2:
        print("usage: python guidelines.py repos/mesa")
        return

    folder = sys.argv[1]
    hits = extract(folder)

    if not hits:
        print("no contribution docs found in", folder)
        return

    print(f"{len(hits)} findings from {folder}\n")

    by_label = {}
    for hit in hits:
        by_label.setdefault(hit["label"], []).append(hit)

    for label, group in by_label.items():
        print(f"--- {label} " + "-" * max(0, 50 - len(label)))
        for hit in group[:4]:
            print(f"  {hit['file']}:{hit['line']}")
            print(f"    {hit['text']}")
        print()


if __name__ == "__main__":
    main()
