# Klados

[![CI](https://github.com/ay-mich/klados/actions/workflows/ci.yml/badge.svg?branch=main)](https://github.com/ay-mich/klados/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/klados.svg)](https://pypi.org/project/klados/)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-3776ab)
[![License MIT](https://img.shields.io/badge/license-MIT-168b83)](https://github.com/ay-mich/klados/blob/v0.1.0/LICENSE)

**Klados** *(Greek κλάδος, "branch" or "offshoot")* — named for the Git worktrees branching off your repositories, helping you see which ones to keep and which to prune.

**Which Git worktrees can you retire?** Run `klados ~/code` to see what merged, what still has local changes and which checkouts deserve a closer look.

![Klados compares ten fictional Git worktrees and highlights three cleanup candidates alongside locked, modified and unmerged branches](https://raw.githubusercontent.com/ay-mich/klados/v0.1.0/docs/demo/dashboard.png)

- **Find worktrees left by coding agents.** Scan a project directory once, including linked checkouts stored elsewhere by your IDE or agent.
- **See why a checkout stays.** Compare commits ahead and behind, local file changes, locks and activity dates. A merged branch can still have work worth keeping.
- **Preview first.** `klados --clean` only lists candidates. Removal requires one explicit path and interactive confirmation. Your branch stays in Git.

[Install](#install) · [Commands](#commands) · [Reading the dashboard](#reading-the-dashboard) · [Cleanup](#cleanup)

## CLI walkthrough

Scan a workspace, find quiet linked checkouts, compare projects and preview removal candidates. The walkthrough uses fictional repositories.

![Klados runs an inventory, filters stale linked trees, groups statistics by repository and previews cleanup](https://raw.githubusercontent.com/ay-mich/klados/v0.1.0/docs/demo/terminal-demo.gif)

## Install

Use Python 3.11 or newer and a recent [Git](https://git-scm.com/downloads) on macOS, Windows or Linux. Install with [uv](https://docs.astral.sh/uv/) or pipx.

```sh
uv tool install klados
klados --help
```

Alternatively, use `pipx install klados` or `python -m pip install klados` inside a virtual environment. To install a tagged checkout directly, run `uv tool install git+https://github.com/ay-mich/klados.git@v0.1.0`.

**Prefer two letters?** If `wt` is free in your Bash or Zsh shell, use `alias wt='klados'`. Klados leaves existing commands alone.

## Commands

Run Klados inside a repository or pass one or more repositories or project directories. From a parent directory it checks immediate children for Git checkouts or bare repositories without following directory symlinks. Use `--depth 2` (or higher) to search nested layouts such as `~/code/<org>/<repo>`. Git's registry supplies the linked paths, so they can live anywhere. A shared worktree registry is counted once across all roots. A missing root reports an error instead of producing an incomplete report.

| Command | What you see |
| --- | --- |
| `klados` | The current repository or the projects in this directory |
| `klados ~/code ~/sandbox` | One inventory across multiple project directories |
| `klados ~/code --depth 2` | Search nested directories such as `org/repo` without following symlinks |
| `klados ~/code --linked` | Extra worktrees only, skipping primary checkouts |
| `klados ~/code --stats` | Counts by project and reasons for keeping worktrees |
| `klados --details` | Paths, commit IDs, bases, upstream tracking, lock/prunable reasons and UTC dates |
| `klados --merged --base origin/main` | Tips reachable from the local copy of origin/main |
| `klados --dirty --unmerged` | Worktrees with uncommitted changes and commits ahead of base |
| `klados --locked` / `--missing` | Locked worktrees or registered checkouts missing on disk |
| `klados ~/code --repo "app-*" --branch "feat/*"` | Filter by project name (or path) and branch glob patterns |
| `klados --stale --days 14` | Worktrees with no recorded HEAD activity for at least two weeks |
| `klados --safe` | Clean, merged linked checkouts that pass the inventory checks |
| `klados ~/code --linked --stale --clean` | Paths of quiet candidates, without removing anything |
| `klados ~/code --paths` | One worktree path per line for shell pipelines (`fzf`, `xargs`) |
| `klados ~/code --csv` | Formula-safe CSV inventory for spreadsheets |
| `klados ~/code --markdown` | GitHub-flavored Markdown table (add `--details` for paths and metadata) |
| `klados ~/code --sort age --reverse` | Reorder by `age`, `ahead`, `behind`, `branch`, `repo`, `files` or `created` |
| `klados ~/code --json` | Stats, worktree records and inspection errors for scripts |

`--details` and `--json` show upstream tracking from local Git refs only.
Klados does not fetch. The JSON fields are `upstream`, `upstream_gone`,
`upstream_ahead` and `upstream_behind`. Counts are null for a missing
upstream ref, and all four fields are null when tracking is not configured
or unavailable. The existing `ahead`/`behind` fields still compare to the
selected base. Upstream state never changes cleanup eligibility.

Combine filters (`--linked`, `--merged`, `--unmerged`, `--dirty`, `--locked`, `--missing`, `--stale`, `--safe`, and repeatable `--repo` and `--branch` globs) to narrow the report. Use `--sort` (`age`, `ahead`, `behind`, `branch`, `repo`, `files`, `created`) and `--reverse` to reorder results while keeping unknown values last. `--json`, `--paths`, `--csv` and `--markdown` are mutually exclusive export formats. Use `--no-color` (or set `NO_COLOR`) for plain text, and `--version` (`-V`) to print the installed version. No GitHub account, sign-in, database or background service is required.

## Reading the dashboard

**Merged** means the worktree's current commit is reachable from the comparison branch. Klados uses the locally recorded `origin/HEAD`, falling back to an unambiguous local `main` or `master` if that symbolic ref is absent. Use `--base` to override it. Klados doesn't run `git fetch`. Refresh your remote-tracking refs yourself when needed. An unknown base blocks cleanup. A squash merge or rebase can leave the original commits unreachable, even if the changes landed.

| Column | Meaning |
| --- | --- |
| Created ≈ | Oldest retained HEAD reflog entry in UTC. Reflog expiry can make a checkout look younger. If the log is empty, Klados uses the Git metadata directory's birth time where available. A dash means unknown. |
| HEAD | Time since the last HEAD reflog entry, falling back to the later of the commit date and estimated creation. Quiet defaults to 30 days. Editing a file need not move HEAD. |
| ↑ / ↓ | Commits unique to the worktree and commits unique to the base. Widen your terminal to see these columns. |
| Files | S staged, M modified or deleted, ? untracked, ! ignored. Git may group ignored directories. A path can be both staged and modified. |
| Review | Why the checkout stays, or a candidate for closer inspection. |

Summary counts overlap. A primary checkout can be merged and modified at once. The changed count includes staged, unstaged and untracked paths. Ignored entries also block cleanup.

## Cleanup

Run these commands from the main repository, substituting a path from your own preview.

```sh
klados --clean
klados --remove "/absolute/path/to/linked-checkout"
```

Klados requires an interactive terminal and asks you to type the full path. Use at most one scan root with `--remove`. It checks the worktree and base again before invoking [git worktree remove](https://git-scm.com/docs/git-worktree) without force. It never deletes the branch or runs a bulk prune.

Primary, detached, locked, missing, unmerged and dirty trees stay protected. Checks also cover ignored content, in-progress Git operations, special index entries and the current working directory. The final filesystem check can reject additional cases such as empty directories and symlinks.

**Stop active agents and review local files first.** Git cannot tell whether another process still needs a checkout, whether an editor has unsaved changes or whether a file will change during removal. Removing a checkout also removes its private HEAD reflog. Preserve any history you need. Only scan trusted repositories. Git can invoke locally configured filters, and JSON output contains local paths and branch names.

[Contributing](https://github.com/ay-mich/klados/blob/v0.1.0/CONTRIBUTING.md) · [Security](https://github.com/ay-mich/klados/blob/v0.1.0/SECURITY.md) · [Changelog](https://github.com/ay-mich/klados/blob/v0.1.0/CHANGELOG.md) · [MIT license](https://github.com/ay-mich/klados/blob/v0.1.0/LICENSE)
