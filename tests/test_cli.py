import csv
import io
import json
import os
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

import klados
from klados import cli

FIXED_NOW = 1_800_000_000

JSON_TOP_KEYS = {"stats", "worktrees", "errors"}
JSON_STATS_KEYS = {
    "repositories",
    "worktrees",
    "merged",
    "unmerged",
    "candidates",
    "changed",
    "stale",
}
JSON_WORKTREE_KEYS = {
    "repo",
    "path",
    "branch",
    "head",
    "base",
    "base_sha",
    "created",
    "last",
    "ahead",
    "behind",
    "staged",
    "modified",
    "untracked",
    "ignored",
    "blockers",
    "merged",
    "candidate",
    "primary",
    "upstream",
    "upstream_gone",
    "upstream_ahead",
    "upstream_behind",
    "lock_reason",
    "prunable_reason",
}


def run_git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


def clean_git_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)


def init_repo(
    path: Path, *, branch: str = "main", commit_date: str = "2027-01-01T00:00:00Z"
) -> None:
    path.mkdir(parents=True, exist_ok=True)
    run_git(path, "init", "-b", branch)
    run_git(path, "config", "user.name", "Tests")
    run_git(path, "config", "user.email", "tests@example.invalid")
    (path / "tracked.txt").write_text("base\n")
    (path / ".gitignore").write_text("ignored/\n")
    run_git(path, "add", ".")
    subprocess.check_call(
        ["git", "-C", str(path), "commit", "-m", "initial"],
        env={
            **os.environ,
            "GIT_AUTHOR_DATE": commit_date,
            "GIT_COMMITTER_DATE": commit_date,
        },
        stdout=subprocess.DEVNULL,
    )


def set_reflog_timestamp(worktree: Path, stamp: int) -> None:
    git_dir = Path(run_git(worktree, "rev-parse", "--absolute-git-dir"))
    log = git_dir / "logs" / "HEAD"
    head = run_git(worktree, "rev-parse", "HEAD")
    entry = f"{'0' * 40} {head} Tests <tests@example.invalid> {stamp} +0000\tcommit: synthetic\n"
    log.write_text(entry, encoding="utf-8")


def assert_json_contract(payload: dict) -> None:
    assert set(payload) == JSON_TOP_KEYS
    assert isinstance(payload["errors"], list)
    assert all(isinstance(err, str) for err in payload["errors"])

    stats = payload["stats"]
    assert set(stats) == JSON_STATS_KEYS
    assert all(
        isinstance(stats[key], int) and not isinstance(stats[key], bool)
        for key in stats
    )

    worktrees = payload["worktrees"]
    assert isinstance(worktrees, list)
    for item in worktrees:
        assert set(item) == JSON_WORKTREE_KEYS
        for str_key in ("repo", "path", "branch", "head"):
            assert isinstance(item[str_key], str)
        for opt_str_key in ("base", "base_sha", "upstream"):
            assert item[opt_str_key] is None or isinstance(item[opt_str_key], str)
        for opt_int_key in (
            "created",
            "last",
            "ahead",
            "behind",
            "upstream_ahead",
            "upstream_behind",
        ):
            val = item[opt_int_key]
            assert val is None or (isinstance(val, int) and not isinstance(val, bool))
        for int_key in ("staged", "modified", "untracked", "ignored"):
            val = item[int_key]
            assert isinstance(val, int) and not isinstance(val, bool)
        for bool_key in ("candidate", "primary"):
            assert isinstance(item[bool_key], bool)
        for opt_bool_key in ("merged", "upstream_gone"):
            assert item[opt_bool_key] is None or isinstance(item[opt_bool_key], bool)
        assert isinstance(item["blockers"], list)
        assert all(isinstance(b, str) for b in item["blockers"])


@pytest.fixture
def cli_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> dict[str, Path]:
    clean_git_env(tmp_path, monkeypatch)
    monkeypatch.setattr(cli.time, "time", lambda: float(FIXED_NOW))

    workspace = tmp_path / "workspace"
    alpha = workspace / "alpha"
    init_repo(alpha, commit_date="2027-01-01T00:00:00Z")
    set_reflog_timestamp(alpha, FIXED_NOW - 2 * 86400)

    candidate = tmp_path / "trees" / "alpha-stale"
    candidate.parent.mkdir(parents=True)
    run_git(alpha, "worktree", "add", "-b", "feat/merged-quiet", str(candidate))
    set_reflog_timestamp(candidate, FIXED_NOW - 10 * 86400)

    active = tmp_path / "trees" / "alpha-active"
    run_git(alpha, "worktree", "add", "-b", "feat/ahead-dirty", str(active))
    (active / "tracked.txt").write_text("edited\n")
    (active / "extra.txt").write_text("untracked\n")
    run_git(active, "add", "tracked.txt")
    run_git(active, "commit", "-m", "ahead commit")
    (active / "tracked.txt").write_text("dirty\n")
    set_reflog_timestamp(active, FIXED_NOW - 1 * 86400)

    run_git(alpha, "remote", "add", "origin", str(tmp_path / "unused-origin.git"))
    run_git(
        alpha,
        "update-ref",
        "refs/remotes/origin/main",
        run_git(alpha, "rev-parse", "main"),
    )
    run_git(candidate, "branch", "--set-upstream-to=origin/main")

    return {
        "workspace": workspace,
        "alpha": alpha,
        "candidate": candidate,
        "active": active,
    }


def test_json_schema_contract_across_states(
    cli_workspace: dict[str, Path], tmp_path: Path
) -> None:
    runner = CliRunner()

    full = runner.invoke(cli.app, [str(cli_workspace["alpha"]), "--json"])
    assert full.exit_code == 0, full.output
    payload = json.loads(full.output)
    assert_json_contract(payload)
    assert payload["errors"] == []
    assert payload["stats"] == {
        "repositories": 1,
        "worktrees": 3,
        "merged": 2,
        "unmerged": 1,
        "candidates": 1,
        "changed": 1,
        "stale": 0,
    }

    by_branch = {row["branch"]: row for row in payload["worktrees"]}
    assert by_branch["main"]["primary"] is True
    assert by_branch["main"]["candidate"] is False
    assert by_branch["feat/merged-quiet"]["candidate"] is True
    assert by_branch["feat/merged-quiet"]["upstream"] == "origin/main"
    assert by_branch["feat/merged-quiet"]["upstream_gone"] is False
    assert by_branch["feat/merged-quiet"]["upstream_ahead"] == 0
    assert by_branch["feat/merged-quiet"]["upstream_behind"] == 0
    assert by_branch["feat/ahead-dirty"]["ahead"] == 1
    assert by_branch["feat/ahead-dirty"]["modified"] == 1
    assert by_branch["feat/ahead-dirty"]["merged"] is False

    empty_dir = tmp_path / "empty-dir"
    empty_dir.mkdir()
    empty = runner.invoke(cli.app, [str(empty_dir), "--json"])
    assert empty.exit_code == 0, empty.output
    empty_payload = json.loads(empty.output)
    assert_json_contract(empty_payload)
    assert empty_payload == {
        "stats": {
            "repositories": 0,
            "worktrees": 0,
            "merged": 0,
            "unmerged": 0,
            "candidates": 0,
            "changed": 0,
            "stale": 0,
        },
        "worktrees": [],
        "errors": [],
    }


@pytest.mark.parametrize(
    "incompatible_flag",
    [
        "--json",
        "--paths",
        "--csv",
        "--markdown",
        "--clean",
        "--stats",
        "--safe",
        "--stale",
        "--merged",
        "--details",
        "--linked",
    ],
)
def test_remove_rejects_incompatible_display_and_filter_flags(
    cli_workspace: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
    incompatible_flag: str,
) -> None:
    def fail_remove(*args, **kwargs):
        pytest.fail("remove() must not run when incompatible flags are supplied")

    monkeypatch.setattr(cli, "remove", fail_remove)
    candidate = cli_workspace["candidate"]
    result = CliRunner().invoke(
        cli.app,
        [str(cli_workspace["alpha"]), "--remove", str(candidate), incompatible_flag],
    )
    assert result.exit_code == 1
    assert "Use --remove separately from display and filter options." in result.stderr
    assert candidate.exists()


@pytest.mark.parametrize("other_flag", ["--clean", "--details"])
def test_stats_rejects_clean_and_details(
    cli_workspace: dict[str, Path], other_flag: str
) -> None:
    result = CliRunner().invoke(
        cli.app, [str(cli_workspace["alpha"]), "--stats", other_flag]
    )
    assert result.exit_code == 1
    assert "Use --stats separately from --clean or --details." in result.stderr


@pytest.mark.parametrize(
    "bad_args",
    [
        ["--days", "0"],
        ["--days", "-3"],
        ["--depth", "0"],
        ["--depth", "-1"],
        ["--unknown-flag"],
    ],
)
def test_invalid_option_values_and_unknown_flags(
    cli_workspace: dict[str, Path], bad_args: list[str]
) -> None:
    result = CliRunner().invoke(cli.app, [str(cli_workspace["alpha"]), *bad_args])
    assert result.exit_code != 0


def test_cli_flag_matrix(cli_workspace: dict[str, Path], tmp_path: Path) -> None:
    runner = CliRunner()
    alpha = cli_workspace["alpha"]
    candidate = cli_workspace["candidate"]

    default = runner.invoke(cli.app, [str(alpha)], env={"COLUMNS": "512"})
    assert default.exit_code == 0, default.output
    assert "worktree inventory" in default.output
    assert "Base ·" in default.output
    assert "Read only  ·  --details for paths  ·  --clean to preview" in default.output
    assert "feat/merged-quiet" in default.output
    assert "feat/ahead-dirty" in default.output

    linked = runner.invoke(cli.app, [str(alpha), "--linked", "--json"])
    assert linked.exit_code == 0, linked.output
    assert {row["branch"] for row in json.loads(linked.output)["worktrees"]} == {
        "feat/merged-quiet",
        "feat/ahead-dirty",
    }

    merged = runner.invoke(cli.app, [str(alpha), "--merged", "--json"])
    assert merged.exit_code == 0, merged.output
    assert {row["branch"] for row in json.loads(merged.output)["worktrees"]} == {
        "main",
        "feat/merged-quiet",
    }

    safe = runner.invoke(cli.app, [str(alpha), "--safe", "--json"])
    assert safe.exit_code == 0, safe.output
    assert [row["branch"] for row in json.loads(safe.output)["worktrees"]] == [
        "feat/merged-quiet"
    ]

    stale_hit = runner.invoke(
        cli.app, [str(alpha), "--stale", "--days", "10", "--json"]
    )
    assert stale_hit.exit_code == 0, stale_hit.output
    stale_payload = json.loads(stale_hit.output)
    assert [row["branch"] for row in stale_payload["worktrees"]] == [
        "feat/merged-quiet"
    ]
    assert stale_payload["stats"]["stale"] == 1

    stale_miss = runner.invoke(
        cli.app, [str(alpha), "--stale", "--days", "11", "--json"]
    )
    assert stale_miss.exit_code == 0, stale_miss.output
    assert json.loads(stale_miss.output)["worktrees"] == []

    clean = runner.invoke(cli.app, [str(alpha), "--clean"], env={"COLUMNS": "512"})
    assert clean.exit_code == 0, clean.output
    assert "cleanup preview" in clean.output
    assert "Preview only · nothing removed" in clean.output
    assert str(candidate.resolve()) in clean.output
    assert "feat/ahead-dirty" not in clean.output

    details = runner.invoke(cli.app, [str(alpha), "--details"], env={"COLUMNS": "512"})
    assert details.exit_code == 0, details.output
    assert str(candidate.resolve()) in details.output
    assert "local upstream origin/main" in details.output

    details_clean = runner.invoke(
        cli.app, [str(alpha), "--details", "--clean"], env={"COLUMNS": "512"}
    )
    assert details_clean.exit_code == 0, details_clean.output
    assert "cleanup preview" in details_clean.output
    assert "Preview only · nothing removed" in details_clean.output
    assert "feat/ahead-dirty" not in details_clean.output

    stats = runner.invoke(cli.app, [str(alpha), "--stats"], env={"COLUMNS": "512"})
    assert stats.exit_code == 0, stats.output
    assert "Reasons to keep" in stats.output
    assert "alpha" in stats.output

    stats_candidates = runner.invoke(
        cli.app, [str(alpha), "--safe", "--stats"], env={"COLUMNS": "512"}
    )
    assert stats_candidates.exit_code == 0, stats_candidates.output
    assert "Reasons to keep" not in stats_candidates.output

    base_missing = runner.invoke(cli.app, [str(alpha), "--base", "missing", "--json"])
    assert base_missing.exit_code == 0, base_missing.output
    assert all(
        row["merged"] is None and "no base" in row["blockers"]
        for row in json.loads(base_missing.output)["worktrees"]
    )

    nested = cli_workspace["workspace"] / "group" / "nested-repo"
    init_repo(nested)
    depth_one = runner.invoke(cli.app, [str(cli_workspace["workspace"]), "--json"])
    depth_two = runner.invoke(
        cli.app, [str(cli_workspace["workspace"]), "--depth", "2", "--json"]
    )
    assert depth_one.exit_code == 0 and depth_two.exit_code == 0
    assert {
        Path(row["repo"]).resolve() for row in json.loads(depth_one.output)["worktrees"]
    } == {alpha.resolve()}
    assert {
        Path(row["repo"]).resolve() for row in json.loads(depth_two.output)["worktrees"]
    } == {alpha.resolve(), nested.resolve()}

    for flag in ("--version", "-V"):
        ver = runner.invoke(cli.app, [flag])
        assert ver.exit_code == 0
        assert ver.output.strip() == f"klados {klados.__version__}"

    help_res = runner.invoke(cli.app, ["--help"])
    assert help_res.exit_code == 0
    assert "Review Git worktrees" in help_res.output


def test_narrow_and_wide_terminal_rendering(cli_workspace: dict[str, Path]) -> None:
    runner = CliRunner()
    alpha = cli_workspace["alpha"]

    wide = runner.invoke(
        cli.app,
        [str(alpha), "--details", "--no-color"],
        env={"COLUMNS": "120"},
    )
    assert wide.exit_code == 0, wide.output
    assert "Created ≈" in wide.output
    assert "HEAD" in wide.output
    assert "↑ / ↓" in wide.output
    assert "1 ahead  ·  0 behind" not in wide.output

    narrow = runner.invoke(
        cli.app,
        [str(alpha), "--details", "--no-color"],
        env={"COLUMNS": "85"},
    )
    assert narrow.exit_code == 0, narrow.output
    assert "Created ≈" not in narrow.output
    assert "↑ / ↓" not in narrow.output
    assert "1 ahead  ·  0 behind" in narrow.output


@pytest.mark.parametrize(
    ("env", "flags", "expect_ansi"),
    [
        ({"FORCE_COLOR": "1", "TERM": "xterm-256color", "COLUMNS": "100"}, [], True),
        (
            {
                "FORCE_COLOR": "1",
                "TERM": "xterm-256color",
                "NO_COLOR": "",
                "COLUMNS": "100",
            },
            [],
            True,
        ),
        (
            {
                "FORCE_COLOR": "1",
                "TERM": "xterm-256color",
                "NO_COLOR": "1",
                "COLUMNS": "100",
            },
            [],
            False,
        ),
        (
            {"FORCE_COLOR": "1", "TERM": "xterm-256color", "COLUMNS": "100"},
            ["--no-color"],
            False,
        ),
    ],
)
def test_no_color_controls_ansi_sequences(
    cli_workspace: dict[str, Path],
    env: dict[str, str],
    flags: list[str],
    expect_ansi: bool,
) -> None:
    result = CliRunner().invoke(
        cli.app,
        [str(cli_workspace["alpha"]), *flags],
        env=env,
        color=True,
    )
    assert result.exit_code == 0, result.output
    assert ("\x1b[" in result.output) is expect_ansi


def test_partial_repo_scan_error_exits_one_and_blocks_removal(
    cli_workspace: dict[str, Path],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace = cli_workspace["workspace"]
    broken = workspace / "broken"
    (broken / ".git").mkdir(parents=True)

    runner = CliRunner()

    text_run = runner.invoke(cli.app, [str(workspace)], env={"COLUMNS": "512"})
    assert text_run.exit_code == 1
    assert "alpha" in text_run.stdout
    assert "failed in" in text_run.stderr

    json_run = runner.invoke(cli.app, [str(workspace), "--json"])
    assert json_run.exit_code == 1
    payload = json.loads(json_run.output)
    assert_json_contract(payload)
    assert len(payload["errors"]) == 1
    assert payload["stats"]["repositories"] == 1
    assert payload["stats"]["candidates"] == 1

    def fail_remove(*args, **kwargs):
        pytest.fail("remove() must stay blocked when any repository fails inspection")

    monkeypatch.setattr(cli, "remove", fail_remove)
    remove_run = runner.invoke(
        cli.app, [str(workspace), "--remove", str(cli_workspace["candidate"])]
    )
    assert remove_run.exit_code == 1
    assert "Incomplete inventory" in remove_run.stderr
    assert cli_workspace["candidate"].exists()


def test_partial_worktree_inspection_failure_exits_one_and_blocks_removal(
    cli_workspace: dict[str, Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    alpha = cli_workspace["alpha"]
    damaged = tmp_path / "trees" / "alpha-damaged"
    run_git(alpha, "worktree", "add", "-b", "feat/damaged", str(damaged))
    (damaged / ".git").unlink()

    runner = CliRunner()
    json_run = runner.invoke(cli.app, [str(alpha), "--json"])
    assert json_run.exit_code == 1
    payload = json.loads(json_run.output)
    assert_json_contract(payload)
    assert any("Incomplete inspection" in err for err in payload["errors"])
    damaged_row = next(
        row
        for row in payload["worktrees"]
        if Path(row["path"]).resolve() == damaged.resolve()
    )
    assert damaged_row["candidate"] is False
    assert "inspection failed" in damaged_row["blockers"]

    def fail_remove(*args, **kwargs):
        pytest.fail("remove() must stay blocked when any worktree fails inspection")

    monkeypatch.setattr(cli, "remove", fail_remove)
    remove_run = runner.invoke(
        cli.app, [str(alpha), "--remove", str(cli_workspace["candidate"])]
    )
    assert remove_run.exit_code == 1
    assert "Incomplete inventory" in remove_run.stderr
    assert cli_workspace["candidate"].exists()


@pytest.mark.parametrize(
    ("flag_a", "flag_b"),
    [
        ("--json", "--paths"),
        ("--json", "--csv"),
        ("--json", "--markdown"),
        ("--paths", "--csv"),
        ("--paths", "--markdown"),
        ("--csv", "--markdown"),
    ],
)
def test_export_flags_are_mutually_exclusive(
    cli_workspace: dict[str, Path], flag_a: str, flag_b: str
) -> None:
    result = CliRunner().invoke(cli.app, [str(cli_workspace["alpha"]), flag_a, flag_b])
    assert result.exit_code == 1
    assert "Use only one of --json, --paths, --csv, or --markdown." in result.stderr


def test_paths_export(cli_workspace: dict[str, Path], tmp_path: Path) -> None:
    runner = CliRunner()
    alpha = cli_workspace["alpha"]
    candidate = cli_workspace["candidate"]
    active = cli_workspace["active"]

    all_paths = runner.invoke(cli.app, [str(alpha), "--paths"])
    assert all_paths.exit_code == 0, all_paths.output
    lines = all_paths.stdout.splitlines()
    assert len(lines) == 3
    assert {Path(line).resolve() for line in lines} == {
        alpha.resolve(),
        candidate.resolve(),
        active.resolve(),
    }

    safe_paths = runner.invoke(cli.app, [str(alpha), "--safe", "--paths"])
    assert safe_paths.exit_code == 0, safe_paths.output
    assert [Path(line).resolve() for line in safe_paths.stdout.splitlines()] == [
        candidate.resolve()
    ]

    empty_dir = tmp_path / "empty-paths"
    empty_dir.mkdir()
    empty = runner.invoke(cli.app, [str(empty_dir), "--paths"])
    assert empty.exit_code == 0, empty.output
    assert empty.stdout == ""


def test_csv_export_and_formula_safety(
    cli_workspace: dict[str, Path], tmp_path: Path
) -> None:
    runner = CliRunner()
    alpha = cli_workspace["alpha"]

    res = runner.invoke(cli.app, [str(alpha), "--csv"])
    assert res.exit_code == 0, res.output
    rows = list(csv.DictReader(io.StringIO(res.stdout)))
    assert len(rows) == 3
    by_branch = {row["branch"]: row for row in rows}
    assert by_branch["feat/merged-quiet"]["candidate"] == "true"
    assert by_branch["feat/merged-quiet"]["upstream"] == "origin/main"
    assert by_branch["feat/ahead-dirty"]["ahead"] == "1"
    assert by_branch["feat/ahead-dirty"]["modified"] == "1"

    # Empty directory emits header only
    empty_dir = tmp_path / "empty-csv"
    empty_dir.mkdir()
    empty = runner.invoke(cli.app, [str(empty_dir), "--csv"])
    assert empty.exit_code == 0, empty.output
    assert list(csv.DictReader(io.StringIO(empty.stdout))) == []
    assert empty.stdout.strip().startswith("repo,path,branch,")

    # End-to-end dangerous branch & lock reason in a disposable repo
    danger_wt = tmp_path / "trees" / "alpha-danger"
    run_git(alpha, "worktree", "add", "-b", "=HYPERLINK(1)", str(danger_wt))
    run_git(
        alpha,
        "worktree",
        "lock",
        "--reason",
        "\t-cmd|check\x1b[31m\nnext",
        str(danger_wt),
    )
    danger_res = runner.invoke(cli.app, [str(alpha), "--csv"])
    assert danger_res.exit_code == 0, danger_res.output
    danger_rows = list(csv.DictReader(io.StringIO(danger_res.stdout)))
    danger_row = next(r for r in danger_rows if "HYPERLINK" in r["branch"])
    assert danger_row["branch"] == "'=HYPERLINK(1)"
    assert danger_row["lock_reason"] == "'-cmd|check[31mnext"

    # Direct cell sanitization coverage for all formula prefixes and control chars
    assert cli._csv_cell("=1+1") == "'=1+1"
    assert cli._csv_cell("+cmd") == "'+cmd"
    assert cli._csv_cell("-2+3") == "'-2+3"
    assert cli._csv_cell("@SUM(A1)") == "'@SUM(A1)"
    assert cli._csv_cell(" \t\r\n=1+1") == "' =1+1"
    assert cli._csv_cell("safe\x00\x1b[0m\nvalue") == "safe[0mvalue"
    assert cli._csv_cell(None) == ""


def test_markdown_export_and_escaping(
    cli_workspace: dict[str, Path], tmp_path: Path
) -> None:
    runner = CliRunner()
    alpha = cli_workspace["alpha"]
    candidate = cli_workspace["candidate"]

    # Add a branch/lock containing pipe, backslash, and control chars
    tricky = tmp_path / "trees" / "alpha-tricky"
    run_git(alpha, "worktree", "add", "-b", "feat/a|b", str(tricky))
    run_git(
        alpha,
        "worktree",
        "lock",
        "--reason",
        "keep|a\\b\nline2",
        str(tricky),
    )

    md_res = runner.invoke(cli.app, [str(alpha), "--markdown"])
    assert md_res.exit_code == 0, md_res.output
    lines = md_res.stdout.strip().splitlines()
    assert len(lines) == 6  # header + separator + 4 rows
    assert lines[0].startswith("| Project | Branch |")
    assert lines[1].startswith("| --- | --- |")
    assert all(line.startswith("| ") and line.endswith(" |") for line in lines)
    # Every unescaped pipe count must match header (8 columns -> 9 unescaped pipes)
    for line in lines:
        unescaped_pipes = len(line.replace("\\|", "")) - len(
            line.replace("\\|", "").replace("|", "")
        )
        assert unescaped_pipes == 9
    assert "feat/a\\|b" in md_res.stdout
    assert str(candidate.resolve()) not in md_res.stdout

    md_details = runner.invoke(cli.app, [str(alpha), "--markdown", "--details"])
    assert md_details.exit_code == 0, md_details.output
    assert "| Path | Commit | Base | Upstream | Lock | Prunable |" in md_details.stdout
    assert str(candidate.resolve()) in md_details.stdout
    assert "keep\\|a\\\\bline2" in md_details.stdout

    empty_dir = tmp_path / "empty-md"
    empty_dir.mkdir()
    empty = runner.invoke(cli.app, [str(empty_dir), "--markdown"])
    assert empty.exit_code == 0, empty.output
    assert len(empty.stdout.strip().splitlines()) == 2


@pytest.mark.parametrize("flag", ["--paths", "--csv", "--markdown"])
def test_export_modes_preserve_partial_error_exit_code(
    cli_workspace: dict[str, Path], flag: str
) -> None:
    workspace = cli_workspace["workspace"]
    broken = workspace / "broken"
    (broken / ".git").mkdir(parents=True)

    res = CliRunner().invoke(cli.app, [str(workspace), flag])
    assert res.exit_code == 1
    assert "failed in" in res.stderr
    assert "feat/merged-quiet" in res.stdout or "alpha-stale" in res.stdout
