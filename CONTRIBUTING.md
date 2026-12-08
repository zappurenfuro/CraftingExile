# Contributing

**Outside pull requests are not accepted for now.** Bug reports and ideas are welcome as [issues](https://github.com/zappurenfuro/CraftingExile/issues).

## Run from source

Requires Windows and Python 3.13.

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-workflow.txt
.\.venv\Scripts\python.exe onboarding_dev.py
```

Run the tests before every commit:

```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests
```

Build a portable folder (use a new version number; the script refuses to overwrite an existing build):

```powershell
.\.venv\Scripts\python.exe -m pip install pyinstaller
.\build-onboarding-dev.ps1 -BuildName CraftingExileWorkflow-1.5.0-dev
```

The build runs the packaged offline checks, which send no game input.

## Commit messages

Use [Conventional Commits](https://www.conventionalcommits.org/en/v1.0.0/):

```text
<type>(<scope>): <summary>

<why, if the summary is not enough>
```

- Types: `feat`, `fix`, `docs`, `test`, `refactor`, `perf`, `build`, `chore`, `revert`.
- Scopes, when useful: `workflow`, `craft`, `ledger`, `monitor`, `ui`.
- Summary: imperative ("add", not "added"), 72 characters or fewer, no final period.
- Mark a breaking change with `!`, for example `feat(workflow)!: change the journal format`.
- One logical change per commit.

## Releases

- Tag as `vX.Y.Z`.
- Write notes for players: what changed in the app, then the downloads with their SHA-256 hashes.
- Ship the `licenses/` folder inside every package.
- Say what was tested. Do not claim live-game testing that did not happen.

## Ground rules

- Never commit accounts, session cookies, screen captures of your own game, saved coordinates, logs or personal recipes.
- Only add code, data, images and fonts that you wrote or that have a license allowing it, and keep their notices.
- Do not rewrite published history or force-push `main`.
