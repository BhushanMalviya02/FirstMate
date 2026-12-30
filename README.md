FirstMate
Paste a GitHub repository. Get five issues worth trying, and a reading guide to the code behind whichever one you pick.

Five issues worth trying

It exists for one moment: you want to contribute to open source, you open a project's issue list, and you cannot tell which issue is a two-hour job and which is a two-week one. FirstMate does that triage, then shows you the exact functions involved.

text

repository  →  five issues  →  pick one  →  cited guide  →  you start
What it does
Finds the issues worth trying. Pulls the open issues, drops the ones nobody should start with (pull requests, already assigned, long arguments), then keeps only the ones it can find matching code for.
Indexes the code. Clones the repo and splits every Python file into one chunk per function and class — not fixed-size text windows, so a chunk is always a whole function with its name and line number attached.
Matches issues to code. Embeds both, uses cosine similarity to find the chunks closest to the issue text.
Writes the guide. A model explains the issue in plain words and says what to read first — using only the chunks that were retrieved.
Never guesses a location. Every file and line number in the guide is checked against what retrieval returned. Anything the model invents is deleted before you see it.
The guide

What is generated and what is not
This split is the whole design, so it is worth being blunt about it.

Shown on screen	Where it comes from
Repo facts (stars, licence, last commit)	GitHub API
Issue list and the filter counts	GitHub API + hard rules in 
issues.py
Code matches, file paths, line numbers	your Qdrant index
Setup and test commands	copied out of the repo's own CONTRIBUTING.md / 
README.md
 by regex
"What this issue means", reading order, "a possible way to start"	the model, marked as advice
If the best code match scores below 0.40, it says "no code in this repo matches that issue closely enough" and stops, instead of writing a confident-sounding guide with nothing behind it.

Running it
Needs uv and Python 3.11+.

Bash

git clone https://github.com/BhushanMalviya02/FirstMate
cd FirstMate
uv sync
Create a file named .env in the project folder with one line:

text

GROQ_API_KEY=your_key_here
A free key takes a minute at console.groq.com. Then:

Bash

uv run python app.py
Open http://127.0.0.1:8000 and paste any owner/repo. A full URL or a clone URL works too.

On Windows: create .env with Set-Content .env "GROQ_API_KEY=your_key_here". PowerShell's echo ... > writes UTF-16 and the file will not parse.

GITHUB_TOKEN in .env is optional. GitHub allows 60 unauthenticated requests an hour; a token raises that to 5,000. Without one you may hit the limit while browsing a repo's issues, and the app will say so plainly.

Start with a small Python project — the first look at a repo takes about a minute per 1,000 functions, then it is cached on disk.

What a run looks like
Two real runs, different codebases, no changes between them:

a small library	a simulation framework
Functions and classes indexed	733	1,617
Time to index	87 s	~170 s
Open issues	86	139
Survived the rules	67	63
Had matching code	54	47
Shown to the user	5	5
Best match score	0.723	0.712
The shape is the point: most issues are thrown away before anything is generated, so you see five, not a hundred and thirty-nine.

Files
File	What it does

app.py
FastAPI backend: clone, index, issues, guide. Serves 
index.html
.

index.html
The whole frontend — one file, no build step, no framework.

chunker.py
Python file → one chunk per function and class, with paths kept repo-relative so citations resolve.

issues.py
The issue filter and the retrieval gate that decides what is worth showing.

guide.py
Retrieval and the grounded prompt.

guidelines.py
Pulls setup, test and lint instructions out of a repo's own docs.
embedder.py	Builds a standalone index from the terminal. Not used by the app.

firstmate.py
The original command-line version the app grew out of. Kept for its history.

search.py
Ask a question against an existing index, from the terminal.
Limits, honestly
Python only. The chunker is built on Python's ast. Other languages need a different chunker, not a config change.
It does not write the fix. It gets you to the right function and explains the issue. The change is yours.
It does not judge maintainers. Two similar issues are ranked by how concretely they name code, not by whether anyone will reply to you.
The prose can be wrong. The citations cannot be invented, but the explanation around them is a model's reading — which is why section 05 is labelled as a suggestion.
Repos with vague issue lists return nothing. If everything open is "improve the docs", you get "nothing answerable". True, but it reads as a failure.
Local and single-user by design. No queue, no auth, no rate limiting — one person running it on their own machine.
Size caps: ~60 MB and 2,000 files per repo.
Author
Bhushan Malviya — GitHub · LinkedIn · bhushanmalviya02@gmail.com
