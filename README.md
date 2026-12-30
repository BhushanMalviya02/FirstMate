# FirstMate

Paste a GitHub repository. Get five issues worth trying, and a reading guide to the code behind whichever one you pick.

It exists for one moment: you want to contribute to open source, you open a project's issue list, and you cannot tell which issue is a two-hour job and which is a two-week one. FirstMate does that triage, then shows you the exact functions involved.

repository → five issues → pick one → cited guide → you start


<img width="1916" height="1031" alt="image" src="https://github.com/user-attachments/assets/3cf1f643-7285-4fc9-a89c-c197bba5dce1" />
<img width="1897" height="1027" alt="image" src="https://github.com/user-attachments/assets/a6084122-d5a8-47cf-87f7-0d2790c8879b" />
<img width="1897" height="1032" alt="image" src="https://github.com/user-attachments/assets/47099487-1e75-4e38-998a-54b439d4b597" />


## What it does

1. **Finds the issues worth trying.** Pulls the open issues, drops the ones nobody should start with (pull requests, already assigned, long arguments), then keeps only the ones it can find matching code for.

2. **Indexes the code.** Clones the repo and splits every Python file into one chunk per function and class — not fixed-size text windows, so a chunk is always a whole function with its name and line number attached.

3. **Matches issues to code.** Embeds both, uses cosine similarity to find the chunks closest to the issue text.

4. **Writes the guide.** A model explains the issue in plain words and says what to read first — using only the chunks that were retrieved.

5. **Never guesses a location.** Every file and line number in the guide is checked against what retrieval returned. Anything the model invents is deleted before you see it.

## What is generated and what is not

This split is the whole design, so it is worth being blunt about it.

- **Repo facts** (stars, licence, last commit) come from the GitHub API.
- **The issue list and the filter counts** come from the GitHub API plus hard rules in `issues.py`.
- **Code matches, file paths, line numbers** come from your Qdrant index.
- **Setup and test commands** are copied out of the repo's own `CONTRIBUTING.md` and `README.md` by regex.
- **"What this issue means", the reading order, "a possible way to start"** come from the model, and are marked as advice.

If the best code match scores below **0.40**, it says "no code in this repo matches that issue closely enough" and stops, instead of writing a confident-sounding guide with nothing behind it.

## Running it

Needs uv and Python 3.14 or newer.

```
git clone https://github.com/BhushanMalviya02/FirstMate
cd FirstMate
uv sync
```

Create a file named `.env` in the project folder with one line:

```
GROQ_API_KEY=your_key_here
```

A free key takes a minute at console.groq.com. Then:

```
uv run python app.py
```

Open http://127.0.0.1:8000 and paste any `owner/repo`. A full URL or a clone URL works too.

**On Windows:** create `.env` with `Set-Content .env "GROQ_API_KEY=your_key_here"`. PowerShell's `echo ... >` writes UTF-16 and the file will not parse.

`GITHUB_TOKEN` in `.env` is optional. GitHub allows 60 unauthenticated requests an hour; a token raises that to 5,000. Without one you may hit the limit while browsing a repo's issues, and the app will say so plainly.

Start with a small Python project. The first look at a repo takes roughly a minute per 1,000 functions, and after that it is cached on disk.

## What a run looks like

Two real runs, two different codebases, no changes between them.

**A small library:** 733 functions and classes indexed in 87 seconds. Of 86 open issues, 67 survived the rules, 54 had matching code, and 5 were shown. Best match 0.723.

**A simulation framework:** 1,617 functions and classes indexed in about 170 seconds. Of 139 open issues, 63 survived, 47 had matching code, and 5 were shown. Best match 0.712.

The shape is the point: most issues are thrown away before anything is generated, so you see five, not a hundred and thirty-nine.


## Files

- `app.py` — FastAPI backend: clone, index, issues, guide. Serves `index.html`.
- `index.html` — the whole frontend. One file, no build step, no framework.
- `chunker.py` — Python file to one chunk per function and class, with paths kept repo-relative so citations resolve.
- `issues.py` — the issue filter and the retrieval gate that decides what is worth showing.
- `guide.py` — retrieval and the grounded prompt.
- `guidelines.py` — pulls setup, test and lint instructions out of a repo's own docs.
- `embedder.py` — builds a standalone index from the terminal. Not used by the app.
- `firstmate.py` — the original command-line version the app grew out of. Kept for its history.
- `search.py` — ask a question against an existing index, from the terminal.

## Limits, honestly

- **Python only.** The chunker is built on Python's `ast`. Other languages need a different chunker, not a config change.
- **It does not write the fix.** It gets you to the right function and explains the issue. The change is yours.
- **It does not judge maintainers.** Two similar issues are ranked by how concretely they name code, not by whether anyone will reply to you.
- **The prose can be wrong.** The citations cannot be invented, but the explanation around them is a model's reading, which is why the last section of the guide is labelled as a suggestion.
- **Repos with vague issue lists return nothing.** If everything open is "improve the docs", you get "nothing answerable". True, but it reads as a failure.
- **Local and single-user by design.** No queue, no auth, no rate limiting. One person running it on their own machine.
- **Size caps:** about 60 MB and 2,000 files per repo.

## Author

Bhushan Malviya — [GitHub](https://github.com/BhushanMalviya02) · [LinkedIn](https://www.linkedin.com/in/bhushanmalviya1705) · bhushanmalviya02@gmail.com
