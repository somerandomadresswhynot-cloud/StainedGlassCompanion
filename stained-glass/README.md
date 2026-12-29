# Stained glass companion · proposed starter repository

A Windows 11 design tool for reusing real glass cuts across collections. Draw in stock Inkscape 1.5 alpha. Keep the compact companion beside it for finding parts, selecting glass, checking changes and seeing the effect on production. The current folder contains a development brief and working examples. The application is the output of the first Codex task.

## Review before starting

1. Read [the first task](TASK.md), especially the scope, fallback and completion rules. The proposed first release covers one usable collection end to end.
2. Review [workflow and rules](docs/product.md), [integration risks](docs/inkscape.md) and [the acceptance checks](docs/acceptance.md). Future plans are separated in [roadmap](docs/roadmap.md).
3. Open a **copy** of [one butterfly](fixtures/single.svg) or [two](fixtures/pair.svg) to see the physical test shapes. These are synthetic fixtures. No glass brand, price, process allowance or manufacturing tolerance is implied.
4. Approve the scope before sending a coding task. The archive itself does not run an installer or connect to a repository.

## Start after approval

Use a fresh local folder on a native Windows drive. Extract the archive. Open the folder that contains AGENTS.md and TASK.md. Install Git for Windows and Python 3.12 if needed. Have a stock 1.5 alpha executable available to test, separate from your normal installation. If the editor is absent, the file workflow and automated tests can still be built.

Optional local baseline in PowerShell, from this folder, once Git author information is set:

```powershell
py -3.12 tools/check_examples.py
git init -b main
git add -- .
git commit -m "Add design brief and reference examples"
git switch -c prototype
```

If you already initialized a new repository, skip git init. A private GitHub remote is optional. Keep actual artwork, user databases and settings out of Git. Open the folder as a local project in the Windows desktop app or run Codex CLI from this directory in native PowerShell. A cloud-only run cannot establish what happens in the installed desktop editor.

## First message to paste

> Implement the complete first prototype described in TASK.md in this project. Read AGENTS.md and the referenced documents first. Make a short plan, then work through all milestones in this one task, testing after each. Use the included fixtures. Continue with the working file-based route if the Windows bridge cannot be tested. Distinguish implemented, verified, unverified and blocked behaviour in the final report. Do not publish, push or operate on my original designs.

The detailed prompt is TASK.md. If the client cannot read this folder, give it project access first. You do not need to paste the research conversation.

## How to review the result

Ask for the verified start command, then run the walkthrough in docs/acceptance.md on copies. Review the changed files and probe report. Keep the baseline commit until you have tested recovery and Undo. Follow-up work can use one new task per coherent change, preserving AGENTS.md and the agreed contracts.

[Getting started](https://developers.openai.com/codex/quickstart/) · [Windows](https://developers.openai.com/codex/app/windows/) · [Project instructions](https://developers.openai.com/codex/guides/agents-md/) · [Prompting and review](https://developers.openai.com/codex/learn/best-practices/)
