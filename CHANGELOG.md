# Changelog

## Unreleased

- Add `--paths` plain-path output, formula-safe `--csv`, and escaped `--markdown` table exports.
- Add `--sort` (`age`, `ahead`, `behind`, `branch`, `repo`, `files`, `created`) and `--reverse` ordering options with deterministic tie-breaking and `None`-last placement.
- Add `--dirty`, `--unmerged`, `--locked`, and `--missing` status filters plus repeatable `--repo` and `--branch` glob filters across table, `--stats`, `--clean`, and `--json` outputs.
- Add JSON output schema contract, CLI flag validation, terminal width, and partial-error exit code regression tests.
- Harden `check_contents` empty `ls-files -z` handling and expand fail-closed blocker and removal regression tests.
- Surface optional `lock_reason` and `prunable_reason` metadata from Git worktrees in `--details` and `--json`.
- Honor the `NO_COLOR` environment variable, add `--version` (`-V`), and omit the empty `Reasons to keep` heading in `--stats` when there are no blockers.
- Discover bare Git repositories with linked worktrees and add `--depth` for scanning nested workspace directories without following directory symlinks.
- Protect local branches matching non-`origin` remote `--base` names and report `ambiguous base` instead of `no base` when multiple default base refs exist.
- Show local upstream tracking separately from base-relative counts in details and JSON.

- Scan multiple roots in one inventory without repeating a shared Git worktree registry.
- Resolve symlinked parent directories for `in use here` protection and `--remove` path matching while still refusing symlinked targets.

## 0.1.0 — 2026-12-12

- Inspect Git worktrees across a repository or a directory of projects.
- Compare commit ancestry, staged and unstaged paths, ignored content and HEAD activity.
- Filter linked, merged, quiet and candidate checkouts and export JSON.
- Preview cleanup and interactively remove one reviewed linked worktree while retaining its branch.
