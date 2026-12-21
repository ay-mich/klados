import os
import shutil
import subprocess
from pathlib import Path

import pytest

from klados.inventory import head_times, records, scan


def run(root, *args):
    return subprocess.check_output(["git", "-C", str(root), *args], text=True).strip()


@pytest.fixture
def repo(tmp_path, monkeypatch):
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")
    root = tmp_path / "projects" / "api"
    root.mkdir(parents=True)
    run(root, "init", "-b", "main")
    run(root, "config", "user.name", "Tests")
    run(root, "config", "user.email", "tests@example.invalid")
    (root / "file").write_text("first")
    (root / ".gitignore").write_text("cache/\n")
    run(root, "add", ".")
    run(root, "commit", "-m", "initial")
    linked = tmp_path / "outside tree"
    run(root, "worktree", "add", "-b", "codex/topic", str(linked))
    return root, linked


def test_discover(repo):
    root, linked = repo
    for folder in [root, linked, root.parent]:
        trees, errors = scan(folder)
        assert not errors
        main, tree = trees
        assert main.primary and not main.candidate
        assert tree.candidate and tree.merged and tree.created and tree.last
        assert Path(tree.path).samefile(linked)
    assert scan(root, "missing")[0][1].merged is None


def test_commits(repo):
    root, linked = repo
    run(linked, "commit", "--allow-empty", "-m", "more")
    tree = scan(root)[0][1]
    assert tree.ahead == 1 and not tree.merged and not tree.candidate
    run(root, "merge", "--ff-only", "codex/topic")
    assert scan(root)[0][1].candidate


@pytest.mark.parametrize(
    "case",
    [
        "untracked",
        "ignored",
        "staged",
        "modified",
        "detached",
        "locked",
        "missing",
        "skip",
        "assume",
        "operation",
        "current",
    ],
)
def test_protection(repo, case, monkeypatch):
    root, linked = repo
    if case == "untracked":
        (linked / "new").write_text("keep")
    if case == "ignored":
        (linked / "cache").mkdir()
        (linked / "cache" / "data").touch()
    if case in ("staged", "modified"):
        (linked / "file").write_text("keep")
        if case == "staged":
            run(linked, "add", "file")
    if case == "detached":
        run(linked, "switch", "--detach")
    if case == "locked":
        run(root, "worktree", "lock", str(linked))
    if case == "missing":
        shutil.rmtree(linked)
    if case in ("skip", "assume"):
        run(
            linked,
            "update-index",
            "--skip-worktree" if case == "skip" else "--assume-unchanged",
            "file",
        )
    if case == "operation":
        (Path(run(linked, "rev-parse", "--absolute-git-dir")) / "MERGE_HEAD").touch()
    if case == "current":
        monkeypatch.chdir(linked)
    t = scan(root)[0][1]
    assert not t.candidate
    if case in ("staged", "modified", "ignored", "untracked"):
        assert getattr(t, case) == 1


@pytest.mark.parametrize(
    ("message", "ending"),
    [
        (b"recent", b"\n"),
        (b"recent", b"\n\r\n\n"),
        (b"x" * 8192, b"\n"),
        (b"x" * 16384, b""),
        (b"x" * 257, b"\n" * 8193),
    ],
    ids=["ordinary", "blank-lines", "long", "long-no-newline", "long-blank-tail"],
)
def test_head_times_reads_the_last_complete_entry(tmp_path, message, ending):
    log = tmp_path / "logs" / "HEAD"
    log.parent.mkdir()
    actor = b"0" * 40 + b" " + b"1" * 40 + b" Tests <tests@example.invalid> "
    log.write_bytes(
        actor
        + b"1700000000 +0000\tfirst\n"
        + actor
        + b"1700000100 -0530\t"
        + message
        + ending
    )

    assert head_times(tmp_path) == (1700000000, 1700000100)


@pytest.mark.parametrize("ending", [b"", b"\n"])
def test_scan_reports_actual_reflog_time_for_a_long_subject(repo, ending):
    root, linked = repo
    log = Path(run(linked, "rev-parse", "--absolute-git-dir")) / "logs" / "HEAD"
    with log.open("ab") as recorded:
        prefix = b"0" * 40 + b" " + b"1" * 40 + b" Tests <tests@example.invalid> "
        recorded.write(
            prefix + b"1800000000 +0000\t" + b"commit: " + b"x" * 8192 + b"\n" + ending
        )

    tree = next(tree for tree in scan(root)[0] if Path(tree.path) == linked)
    assert tree.last == 1800000000
    assert tree.candidate


def test_null_records():
    assert list(records("worktree /tmp/a b\nrepo\0locked hold\0\0")) == [
        {"worktree": "/tmp/a b\nrepo", "locked": "hold"}
    ]


def test_portfolio(repo):
    import json

    from typer.testing import CliRunner

    from klados.cli import app

    root, linked = repo
    result = CliRunner().invoke(app, [str(root.parent), "--safe", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert data["stats"]["candidates"] == 1
    assert data["worktrees"][0]["branch"] == "codex/topic"
    for flags in (
        ["--clean"],
        ["--stats"],
        ["--details"],
        ["--merged"],
        ["--stale", "--days", "5"],
    ):
        result = CliRunner().invoke(app, [str(root), *flags])
        assert result.exit_code == 0, result.output
    assert CliRunner().invoke(app, [str(root), "--remove", str(linked)]).exit_code != 0
    assert linked.exists()


@pytest.mark.parametrize("action", ["cancel", "changed", "empty", "remove"])
def test_remove(repo, action, monkeypatch):
    from klados import cli
    from klados.inventory import GitError

    root, linked = repo
    trees, _ = scan(root)
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)

    def reply(message):
        if action == "changed":
            (linked / "new").touch()
        if action == "empty":
            (linked / "extra").mkdir()
        return str(linked) if action != "cancel" else "no"

    monkeypatch.setattr("builtins.input", reply)
    with pytest.raises(GitError):
        cli.remove(root, trees, None)
    if action == "remove":
        cli.remove(linked, trees, None)
        assert not linked.exists()
        assert run(root, "rev-parse", "codex/topic")
    else:
        with pytest.raises(GitError):
            cli.remove(linked, trees, None)
        assert linked.exists()


def test_linked_and_remote_base(repo):
    root, linked = repo
    run(root, "update-ref", "refs/remotes/origin/trunk", "HEAD")
    run(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
    trees, errors = scan(root, linked=True)
    assert len(trees) == 1 and not errors
    assert trees[0].base == "refs/remotes/origin/trunk"
    assert scan(root, "main", True)[0][0].base == "refs/heads/main"
    assert scan(root, "--all", True)[0][0].base is None


def test_nested(repo):
    root, linked = repo
    nested = root / "nested"
    nested.mkdir()
    assert len(scan(nested)[0]) == 2


def test_no_repo(tmp_path):
    assert scan(tmp_path) == ([], [])


def test_duplicate_checkout(repo):
    root, linked = repo
    run(root, "worktree", "add", "-b", "codex/next", str(root.parent / "next"))
    assert len(scan(root.parent)[0]) == 3


def test_expired_reflog(repo):
    root, linked = repo
    metadata = Path(run(linked, "rev-parse", "--absolute-git-dir"))
    run(linked, "reflog", "expire", "--expire=all", "HEAD")
    tree = scan(root, linked=True)[0][0]
    birth = getattr(metadata.stat(), "st_birthtime", None)
    assert tree.created == (int(birth) if birth else None)
    assert tree.last >= int(run(linked, "show", "-s", "--format=%ct", "HEAD"))


def test_multiple_roots_dedupe_worktrees_but_not_independent_clones(repo, tmp_path):
    import json
    from itertools import permutations

    from typer.testing import CliRunner

    from klados.cli import app

    root, linked = repo
    other = tmp_path / "secondary" / root.name
    other.parent.mkdir()
    run(tmp_path, "clone", "--quiet", str(root), str(other))
    origin = "https://example.invalid/shared.git"
    run(root, "remote", "add", "origin", origin)
    run(other, "remote", "set-url", "origin", origin)
    assert run(root, "rev-parse", "HEAD") == run(other, "rev-parse", "HEAD")

    runner = CliRunner()
    for paths in permutations((root.parent, linked, other.parent, root)):
        for flags, expected in (
            ([], {root, linked, other}),
            (["--linked"], {linked}),
        ):
            result = runner.invoke(app, [*(str(p) for p in paths), "--json", *flags])
            assert result.exit_code == 0, result.output
            data = json.loads(result.output)
            assert not data["errors"]
            rows = [Path(tree["path"]).resolve() for tree in data["worktrees"]]
            assert len(rows) == len(expected)
            assert set(rows) == {p.resolve() for p in expected}


def test_no_positional_path_still_scans_current_directory(repo, monkeypatch):
    import json

    from typer.testing import CliRunner

    from klados.cli import app

    root, _ = repo
    monkeypatch.chdir(root)
    runner = CliRunner()
    default = runner.invoke(app, ["--json"])
    explicit = runner.invoke(app, [".", "--json"])
    assert default.exit_code == explicit.exit_code == 0
    assert json.loads(default.output) == json.loads(explicit.output)


def test_invalid_root_does_not_look_like_an_empty_inventory(repo, tmp_path):
    from typer.testing import CliRunner

    from klados.cli import app

    root, _ = repo
    absent = tmp_path / "absent"
    result = CliRunner().invoke(app, [str(root), str(absent), "--json"])
    assert result.exit_code == 1
    assert "Directory not found" in result.stderr
    assert not result.stdout


def test_remove_requires_a_single_scan_root(repo, monkeypatch):
    from typer.testing import CliRunner

    from klados import cli

    root, linked = repo

    def unexpected_removal(*args, **kwargs):
        pytest.fail("multiple roots must not enable removal")

    monkeypatch.setattr(cli, "remove", unexpected_removal)
    result = CliRunner().invoke(
        cli.app, [str(root), str(linked), "--remove", str(linked)]
    )
    assert result.exit_code == 1
    assert "one scan root" in result.stderr
    assert linked.exists()


def test_in_use_here_protects_symlinked_parent_cwd(repo, tmp_path, monkeypatch):
    from klados import inventory

    root, linked = repo
    nested = linked / "sub"
    nested.mkdir()
    link_parent = tmp_path / "linked-parent"
    link_parent.symlink_to(linked.parent)
    unresolved_cwd = link_parent / linked.name / "sub"
    monkeypatch.setattr(inventory.Path, "cwd", classmethod(lambda cls: unresolved_cwd))

    tree = next(t for t in scan(root)[0] if Path(t.path).resolve() == linked.resolve())
    assert not tree.candidate
    assert "in use here" in tree.blockers


def test_remove_resolves_symlinked_parent_and_rejects_symlink_target(
    repo, tmp_path, monkeypatch
):
    from klados import cli
    from klados.inventory import GitError

    root, linked = repo
    trees, _ = scan(root)
    link_parent = tmp_path / "linked-parent"
    link_parent.symlink_to(linked.parent)
    symlink_target = tmp_path / "symlink-tree"
    symlink_target.symlink_to(linked)

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda message: str(linked.resolve()))

    for bad_target in (symlink_target, link_parent / symlink_target.name):
        with pytest.raises(GitError):
            cli.remove(bad_target, trees, None)
        assert linked.exists()

    monkeypatch.chdir(tmp_path)
    cli.remove(Path(link_parent.name) / linked.name, trees, None)
    assert not linked.exists()
    assert run(root, "rev-parse", "codex/topic")


def test_remove_via_absolute_symlinked_parent(repo, tmp_path, monkeypatch):
    from klados import cli

    root, linked = repo
    trees, _ = scan(root)
    link_parent = tmp_path / "linked-parent"
    link_parent.symlink_to(linked.parent)

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda message: str(linked.resolve()))

    cli.remove(link_parent / linked.name, trees, None)
    assert not linked.exists()
    assert run(root, "rev-parse", "codex/topic")


@pytest.mark.parametrize(
    ("case", "ahead", "behind", "state"),
    [
        ("equal", 0, 0, "tracked"),
        ("ahead", 1, 0, "tracked"),
        ("behind", 0, 1, "tracked"),
        ("diverged", 1, 1, "tracked"),
        ("gone", None, None, "gone"),
        ("untracked", None, None, None),
    ],
)
def test_local_upstream_in_cli_json(repo, case, ahead, behind, state):
    import json

    from typer.testing import CliRunner

    from klados.cli import app

    root, linked = repo
    start = run(root, "rev-parse", "HEAD")
    run(root, "remote", "add", "team", str(root.parent / "not-contacted"))
    run(root, "update-ref", "refs/remotes/team/topic", start)
    if state:
        run(linked, "branch", "--set-upstream-to=team/topic")
    if case in {"ahead", "diverged"}:
        run(linked, "commit", "--allow-empty", "-m", "local change")
    if case in {"behind", "diverged"}:
        run(root, "commit", "--allow-empty", "-m", "remote change")
        run(
            root,
            "update-ref",
            "refs/remotes/team/topic",
            run(root, "rev-parse", "HEAD"),
        )
    if case == "gone":
        run(root, "update-ref", "-d", "refs/remotes/team/topic")

    before, errors = scan(root)
    assert not errors
    result = CliRunner().invoke(app, [str(root), "--json"])
    assert result.exit_code == 0, result.output
    tree = next(
        t
        for t in json.loads(result.output)["worktrees"]
        if t["branch"] == "codex/topic"
    )
    assert tree["upstream"] == ("team/topic" if state else None)
    assert tree["upstream_gone"] == (state == "gone" if state else None)
    assert (tree["upstream_ahead"], tree["upstream_behind"]) == (ahead, behind)
    for field in ("ahead", "behind", "merged", "candidate", "blockers"):
        assert tree[field] == getattr(before[1], field)

    result = CliRunner().invoke(app, [str(root), "--details"], terminal_width=120)
    assert result.exit_code == 0, result.output
    if state:
        assert "team/topic" in result.output
        assert (
            "[gone]" if state == "gone" else f"{ahead} ahead / {behind} behind"
        ) in result.output
    else:
        assert "team/topic" not in result.output


def test_upstream_lookup_does_not_attach_to_stale_worktree(repo):
    from klados.inventory import local_upstreams

    root, linked = repo
    run(linked, "branch", "--set-upstream-to=main")
    trees, errors = scan(root)
    assert not errors
    local_upstreams(trees)
    assert trees[1].upstream == "main"
    trees, errors = scan(root)
    assert not errors
    run(linked, "commit", "--allow-empty", "-m", "changed after scan")
    local_upstreams(trees)
    assert trees[1].upstream is None


def test_upstream_lookup_failure_does_not_change_inventory(repo, monkeypatch):
    import json

    from typer.testing import CliRunner

    from klados import inventory
    from klados.cli import app

    root, linked = repo
    original = inventory.git

    def git(path, *args, **kwargs):
        if args[0] == "for-each-ref":
            raise inventory.GitError("tracking unavailable")
        return original(path, *args, **kwargs)

    monkeypatch.setattr(inventory, "git", git)
    result = CliRunner().invoke(app, [str(root), "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    tree = next(t for t in payload["worktrees"] if t["path"] == str(linked))
    assert tree["upstream"] is None
    assert tree["candidate"] and tree["merged"]
    assert not payload["errors"]


def test_remove_rejects_missing_parent_before_confirmation(repo, monkeypatch):
    from klados import cli
    from klados.inventory import GitError

    root, linked = repo
    trees, _ = scan(root)
    target = linked.parent / "missing" / ".." / linked.name
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected prompt"))
    with pytest.raises(GitError):
        cli.remove(target, trees, None)
    assert linked.exists()


def test_non_origin_remote_base_protects_linked_branch(repo, tmp_path):
    import json

    from typer.testing import CliRunner

    from klados.cli import app

    root, linked = repo
    run(root, "switch", "--detach")
    linked_main = tmp_path / "linked-main"
    run(root, "worktree", "add", str(linked_main), "main")
    run(root, "remote", "add", "upstream", str(tmp_path / "upstream.git"))
    run(
        root, "update-ref", "refs/remotes/upstream/main", run(root, "rev-parse", "HEAD")
    )

    result = CliRunner().invoke(app, [str(root), "--base", "upstream/main", "--json"])
    assert result.exit_code == 0, result.output
    trees = {
        Path(item["path"]).resolve(): item
        for item in json.loads(result.output)["worktrees"]
    }
    main_tree = trees[linked_main.resolve()]
    topic_tree = trees[linked.resolve()]
    assert main_tree["base"] == "refs/remotes/upstream/main"
    assert "base" in main_tree["blockers"]
    assert not main_tree["candidate"]
    assert topic_tree["candidate"]

    removal = CliRunner().invoke(
        app, [str(root), "--base", "upstream/main", "--remove", str(linked_main)]
    )
    assert removal.exit_code != 0
    assert linked_main.exists()


def test_non_origin_remote_with_slash_protects_linked_branch(repo, tmp_path):
    root, linked = repo
    run(root, "switch", "--detach")
    linked_main = tmp_path / "linked-main"
    run(root, "worktree", "add", str(linked_main), "main")
    run(root, "remote", "add", "org/upstream", str(tmp_path / "upstream.git"))
    run(
        root,
        "update-ref",
        "refs/remotes/org/upstream/main",
        run(root, "rev-parse", "HEAD"),
    )

    trees, errors = scan(root, "org/upstream/main")
    assert not errors
    main_tree = next(
        t for t in trees if Path(t.path).resolve() == linked_main.resolve()
    )
    topic_tree = next(t for t in trees if Path(t.path).resolve() == linked.resolve())
    assert main_tree.base == "refs/remotes/org/upstream/main"
    assert "base" in main_tree.blockers
    assert not main_tree.candidate
    assert topic_tree.candidate


def test_ambiguous_base_blocks_cleanup_and_differs_from_missing_base(repo):
    import json

    from typer.testing import CliRunner

    from klados.cli import app

    root, linked = repo
    run(root, "branch", "master")

    result = CliRunner().invoke(app, [str(root), "--json"])
    assert result.exit_code == 0, result.output
    payload = json.loads(result.output)
    assert not payload["errors"]
    for item in payload["worktrees"]:
        assert item["base"] is None
        assert item["base_sha"] is None
        assert item["merged"] is None
        assert not item["candidate"]
        assert "ambiguous base" in item["blockers"]
        assert "no base" not in item["blockers"]

    removal = CliRunner().invoke(app, [str(root), "--remove", str(linked)])
    assert removal.exit_code != 0
    assert linked.exists()

    explicit = scan(root, "main", linked=True)[0][0]
    assert explicit.base == "refs/heads/main"
    assert explicit.candidate

    missing = scan(root, "does-not-exist", linked=True)[0][0]
    assert "no base" in missing.blockers
    assert "ambiguous base" not in missing.blockers
    assert not missing.candidate

    run(root, "update-ref", "refs/remotes/origin/main", run(root, "rev-parse", "HEAD"))
    run(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")
    disambiguated = scan(root, linked=True)[0][0]
    assert disambiguated.base == "refs/remotes/origin/main"
    assert disambiguated.candidate


def _init_bare_with_worktrees(workspace, name, monkeypatch, tmp_path, wt_parent=None):
    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    bare = workspace / f"{name}.git"
    subprocess.check_call(["git", "init", "--bare", "-b", "main", str(bare)])
    run(bare, "config", "user.name", "Tests")
    run(bare, "config", "user.email", "tests@example.invalid")

    parent = wt_parent or workspace
    wt_main = parent / f"{name}-main"
    run(bare, "worktree", "add", "--orphan", "-b", "main", str(wt_main))
    (wt_main / "file").write_text("first")
    run(wt_main, "add", ".")
    run(wt_main, "commit", "-m", "initial")

    wt_topic = parent / f"{name}-topic"
    run(bare, "worktree", "add", "-b", "codex/bare-topic", str(wt_topic))
    return bare, wt_main, wt_topic


def test_bare_repository_discovery_direct_and_workspace(tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from klados import cli

    workspace = tmp_path / "workspace"
    workspace.mkdir()
    bare, wt_main, wt_topic = _init_bare_with_worktrees(
        workspace, "core", monkeypatch, tmp_path
    )
    outside = tmp_path / "outside-bare"
    outside.mkdir()
    outside_bare, _, outside_topic = _init_bare_with_worktrees(
        outside, "other", monkeypatch, tmp_path
    )
    (workspace / "linked-bare.git").symlink_to(outside_bare)

    for target in (bare, bare / "worktrees", bare / "objects", workspace):
        trees, errors = scan(target)
        assert not errors
        by_path = {Path(t.path).resolve(): t for t in trees}
        assert set(by_path) == {
            bare.resolve(),
            wt_main.resolve(),
            wt_topic.resolve(),
        }
        assert outside_topic.resolve() not in by_path
        assert "bare" in by_path[bare.resolve()].blockers
        assert not by_path[bare.resolve()].candidate
        assert "base" in by_path[wt_main.resolve()].blockers
        assert not by_path[wt_main.resolve()].candidate
        assert by_path[wt_topic.resolve()].candidate

    result = CliRunner().invoke(cli.app, [str(workspace), "--linked", "--json"])
    assert result.exit_code == 0, result.output
    data = json.loads(result.output)
    assert not data["errors"]
    paths = {Path(row["path"]).resolve() for row in data["worktrees"]}
    assert paths == {wt_main.resolve(), wt_topic.resolve()}

    trees, errors = scan(workspace)
    assert not errors
    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: str(wt_topic.resolve()))
    cli.remove(wt_topic, trees, None)
    assert not wt_topic.exists()
    assert bare.exists()
    assert run(bare, "rev-parse", "codex/bare-topic")


def test_scan_depth_discovers_nested_and_bare_without_following_symlinks(
    tmp_path, monkeypatch
):
    import json

    from typer.testing import CliRunner

    from klados.cli import app
    from klados.inventory import GitError, discover

    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    def make_repo(path):
        path.mkdir(parents=True, exist_ok=True)
        run(path, "init", "-b", "main")
        run(path, "config", "user.name", "Tests")
        run(path, "config", "user.email", "tests@example.invalid")
        (path / "file").write_text("hello")
        run(path, "add", ".")
        run(path, "commit", "-m", "initial")

    workspace = tmp_path / "code"
    top_repo = workspace / "top"
    make_repo(top_repo)
    make_repo(top_repo / "nested-inside-repo")

    org_repo = workspace / "org" / "app"
    make_repo(org_repo)
    org_bare_parent = workspace / "org"
    wt_parent = tmp_path / "bare-worktrees"
    wt_parent.mkdir()
    org_bare, _, org_bare_topic = _init_bare_with_worktrees(
        org_bare_parent, "service", monkeypatch, tmp_path, wt_parent=wt_parent
    )

    deep_repo = workspace / "org" / "team" / "too-deep"
    make_repo(deep_repo)

    external = tmp_path / "external"
    make_repo(external / "from-symlinked-org")
    make_repo(external / "symlinked-repo")
    (workspace / "symlink-org").symlink_to(external)
    (workspace / "org" / "symlink-repo").symlink_to(external / "symlinked-repo")

    assert discover(workspace, depth=1) == [top_repo]
    assert discover(workspace, depth=2) == sorted([org_repo, org_bare, top_repo])

    with pytest.raises(GitError):
        scan(workspace, depth=0)

    bad = CliRunner().invoke(app, [str(workspace), "--depth", "0", "--json"])
    assert bad.exit_code != 0

    depth_one = CliRunner().invoke(app, [str(workspace), "--json"])
    assert depth_one.exit_code == 0, depth_one.output
    assert {
        Path(t["path"]).resolve() for t in json.loads(depth_one.output)["worktrees"]
    } == {top_repo.resolve()}

    depth_two = CliRunner().invoke(app, [str(workspace), "--depth", "2", "--json"])
    assert depth_two.exit_code == 0, depth_two.output
    payload = json.loads(depth_two.output)
    assert not payload["errors"]
    discovered_paths = {Path(t["path"]).resolve() for t in payload["worktrees"]}
    assert {
        top_repo.resolve(),
        org_repo.resolve(),
        org_bare.resolve(),
        org_bare_topic.resolve(),
    }.issubset(discovered_paths)
    assert deep_repo.resolve() not in discovered_paths
    assert (top_repo / "nested-inside-repo").resolve() not in discovered_paths
    assert (external / "from-symlinked-org").resolve() not in discovered_paths
    assert (external / "symlinked-repo").resolve() not in discovered_paths


def test_version_flag_and_package_metadata_fallback(tmp_path, monkeypatch):
    import importlib
    import importlib.metadata

    from typer.testing import CliRunner

    import klados
    from klados import cli, inventory

    assert klados.__version__ == importlib.metadata.version("klados")

    def fail_git(*args, **kwargs):
        pytest.fail("version flag must not invoke git")

    monkeypatch.setattr(inventory, "git", fail_git)
    monkeypatch.setattr(cli, "git", fail_git)

    runner = CliRunner()
    for flag in ("--version", "-V"):
        result = runner.invoke(cli.app, [str(tmp_path / "missing"), flag])
        assert result.exit_code == 0, result.output
        assert result.output.strip() == f"klados {klados.__version__}"

    def missing_package(name):
        raise importlib.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(importlib.metadata, "version", missing_package)
    reloaded = importlib.reload(klados)
    try:
        assert reloaded.__version__ == "0.0.0"
    finally:
        monkeypatch.undo()
        importlib.reload(klados)


@pytest.mark.parametrize(
    ("env_overrides", "args", "expect_ansi"),
    [
        ({"FORCE_COLOR": "1", "TERM": "xterm-256color"}, [], True),
        (
            {"FORCE_COLOR": "1", "TERM": "xterm-256color", "NO_COLOR": ""},
            [],
            True,
        ),
        (
            {"FORCE_COLOR": "1", "TERM": "xterm-256color", "NO_COLOR": "1"},
            [],
            False,
        ),
        (
            {"FORCE_COLOR": "1", "TERM": "xterm-256color", "NO_COLOR": "0"},
            [],
            False,
        ),
        (
            {"FORCE_COLOR": "1", "TERM": "xterm-256color"},
            ["--no-color"],
            False,
        ),
    ],
)
def test_no_color_env_and_flag_disable_ansi_codes(
    repo, monkeypatch, env_overrides, args, expect_ansi
):
    from typer.testing import CliRunner

    from klados.cli import app

    root, _ = repo
    monkeypatch.delenv("NO_COLOR", raising=False)
    monkeypatch.delenv("FORCE_COLOR", raising=False)
    result = CliRunner().invoke(
        app,
        [str(root), "--stats", *args],
        env=env_overrides,
        color=True,
    )
    assert result.exit_code == 0, result.output
    assert ("\x1b[" in result.output) is expect_ansi


def test_stats_omits_reasons_to_keep_when_no_blockers(repo, monkeypatch):
    from typer.testing import CliRunner

    from klados.cli import app

    root, _ = repo
    monkeypatch.delenv("NO_COLOR", raising=False)
    runner = CliRunner()

    with_blockers = runner.invoke(app, [str(root), "--stats"])
    assert with_blockers.exit_code == 0, with_blockers.output
    assert "Reasons to keep" in with_blockers.output

    without_blockers = runner.invoke(app, [str(root), "--linked", "--stats"])
    assert without_blockers.exit_code == 0, without_blockers.output
    assert "api" in without_blockers.output
    assert "No matching worktrees." not in without_blockers.output
    assert "Reasons to keep" not in without_blockers.output


def test_empty_commit_worktree_is_candidate_and_removable(tmp_path, monkeypatch):
    from klados import cli
    from klados.inventory import GitError, git

    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    root = tmp_path / "empty-repo"
    root.mkdir()
    run(root, "init", "-b", "main")
    run(root, "config", "user.name", "Tests")
    run(root, "config", "user.email", "tests@example.invalid")
    run(root, "commit", "--allow-empty", "-m", "empty root")

    linked = tmp_path / "empty-linked"
    run(root, "worktree", "add", "-b", "topic/empty", str(linked))
    assert git(linked, "ls-files", "-z") == ""

    extra = linked / "stray"
    extra.write_text("keep")
    with pytest.raises(GitError, match="Extra files found"):
        cli.check_contents(linked)
    extra.unlink()

    cli.check_contents(linked)
    trees, errors = scan(root)
    assert not errors
    linked_tree = next(t for t in trees if Path(t.path).resolve() == linked.resolve())
    assert linked_tree.candidate

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: str(linked.resolve()))
    cli.remove(linked, trees, None)
    assert not linked.exists()
    assert run(root, "rev-parse", "topic/empty")


def test_unborn_worktree_blocks_cleanup_and_removal(repo, tmp_path, monkeypatch):
    from klados import cli
    from klados.inventory import GitError

    root, _ = repo
    unborn = tmp_path / "unborn-tree"
    run(root, "worktree", "add", "--orphan", "-b", "topic/unborn", str(unborn))

    trees, errors = scan(root)
    assert not errors
    tree = next(t for t in trees if Path(t.path).resolve() == unborn.resolve())
    assert "unborn" in tree.blockers
    assert tree.merged is None
    assert not tree.candidate

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected prompt"))
    with pytest.raises(GitError):
        cli.remove(unborn, trees, None)
    assert unborn.exists()


@pytest.mark.parametrize(
    ("case", "expected_blocker"),
    [
        ("local-refs", "local refs"),
        ("local-config", "local config"),
        ("grafts", "grafts"),
        ("tracked-symlink", "special index"),
        ("submodule", "special index"),
        ("mount", "mount"),
    ],
)
def test_fail_closed_inventory_blockers_prevent_removal(
    repo, tmp_path, monkeypatch, case, expected_blocker
):
    from klados import cli, inventory
    from klados.inventory import GitError

    root, linked = repo
    metadata = Path(run(linked, "rev-parse", "--absolute-git-dir"))

    if case == "local-refs":
        run(linked, "update-ref", "refs/worktree/pinned", "HEAD")
    elif case == "local-config":
        (metadata / "config.worktree").write_text("[core]\n")
    elif case == "grafts":
        info_dir = root / ".git" / "info"
        info_dir.mkdir(exist_ok=True)
        (info_dir / "grafts").write_text("")
    elif case == "tracked-symlink":
        (linked / "sym").symlink_to("file")
        run(linked, "add", "sym")
        run(linked, "commit", "-m", "add symlink")
        run(root, "merge", "--ff-only", "codex/topic")
    elif case == "submodule":
        sub = tmp_path / "sub-origin"
        sub.mkdir()
        run(sub, "init", "-b", "main")
        run(sub, "config", "user.name", "Tests")
        run(sub, "config", "user.email", "tests@example.invalid")
        (sub / "mod.txt").write_text("sub")
        run(sub, "add", ".")
        run(sub, "commit", "-m", "sub init")
        sub_sha = run(sub, "rev-parse", "HEAD")
        run(linked, "update-index", "--add", "--cacheinfo", f"160000,{sub_sha},vendor")
        (linked / "vendor").mkdir()
        run(linked, "commit", "-m", "add gitlink")
        run(root, "merge", "--ff-only", "codex/topic")
    elif case == "mount":
        real_ismount = inventory.os.path.ismount
        monkeypatch.setattr(
            inventory.os.path,
            "ismount",
            lambda p: Path(p).resolve() == linked.resolve() or real_ismount(p),
        )

    trees, errors = scan(root)
    assert not errors
    tree = next(t for t in trees if Path(t.path).resolve() == linked.resolve())
    assert expected_blocker in tree.blockers
    assert not tree.candidate

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected prompt"))
    with pytest.raises(GitError):
        cli.remove(linked, trees, None)
    assert linked.exists()


@pytest.mark.parametrize(
    "case",
    [
        "nested-empty-dir",
        "symlink-file",
        "symlink-dir",
        "tracked-symlink",
        "submodule-dir",
        "nested-extra-file",
        "mount-point",
    ],
)
def test_check_contents_rejects_unsafe_entries(repo, tmp_path, monkeypatch, case):
    from klados import cli
    from klados.inventory import GitError

    root, linked = repo
    if case == "nested-empty-dir":
        (linked / "a" / "b" / "c").mkdir(parents=True)
        expected = "empty directories"
    elif case == "symlink-file":
        (linked / "link").symlink_to(linked / "file")
        expected = "symlinks or mount points"
    elif case == "symlink-dir":
        outside = tmp_path / "outside-dir"
        outside.mkdir()
        (linked / "dir-link").symlink_to(outside)
        expected = "symlinks or mount points"
    elif case == "tracked-symlink":
        (linked / "tracked-link").symlink_to("file")
        run(linked, "add", "tracked-link")
        run(linked, "commit", "-m", "tracked symlink")
        expected = "symlinks or mount points"
    elif case == "submodule-dir":
        sub_dir = linked / "vendor"
        sub_dir.mkdir()
        (sub_dir / ".git").write_text("gitdir: ../.git/modules/vendor\n")
        expected = "Extra files found"
    elif case == "nested-extra-file":
        (linked / "cache").mkdir()
        (linked / "cache" / "ignored.log").write_text("log")
        expected = "Extra files found"
    elif case == "mount-point":
        target = linked / "file"
        real_ismount = cli.os.path.ismount
        monkeypatch.setattr(
            cli.os.path,
            "ismount",
            lambda p: Path(p) == target or real_ismount(p),
        )
        expected = "symlinks or mount points"

    with pytest.raises(GitError, match=expected):
        cli.check_contents(linked)


def test_check_contents_rejects_unreadable_directory(repo, monkeypatch):
    from klados import cli

    _, linked = repo
    real_scandir = os.scandir

    def deny_access(path):
        if Path(path) == linked:
            raise PermissionError("denied")
        return real_scandir(path)

    monkeypatch.setattr(os, "scandir", deny_access)
    with pytest.raises(PermissionError):
        cli.check_contents(linked)


@pytest.mark.skipif(os.name == "nt", reason="Windows forbids tabs in filenames")
def test_remove_rejects_control_characters_in_path_before_confirmation(
    tmp_path, monkeypatch
):
    from klados import cli
    from klados.inventory import GitError

    for key in list(os.environ):
        if key.startswith("GIT_"):
            monkeypatch.delenv(key)
    monkeypatch.setenv("GIT_CONFIG_GLOBAL", str(tmp_path / "empty"))
    monkeypatch.setenv("GIT_CONFIG_NOSYSTEM", "1")

    root = tmp_path / "repo"
    root.mkdir()
    run(root, "init", "-b", "main")
    run(root, "config", "user.name", "Tests")
    run(root, "config", "user.email", "tests@example.invalid")
    (root / "file").write_text("first")
    run(root, "add", ".")
    run(root, "commit", "-m", "initial")

    weird = tmp_path / "wt\tcontrol"
    run(root, "worktree", "add", "-b", "topic/control", str(weird))

    trees, errors = scan(root)
    assert not errors
    tree = next(t for t in trees if Path(t.path).resolve() == weird.resolve())
    assert tree.candidate

    monkeypatch.setattr(cli.sys.stdin, "isatty", lambda: True)
    monkeypatch.setattr(cli.sys.stdout, "isatty", lambda: True)
    monkeypatch.setattr("builtins.input", lambda _: pytest.fail("unexpected prompt"))
    with pytest.raises(GitError, match="control characters"):
        cli.remove(weird, trees, None)
    assert weird.exists()


def test_lock_and_prunable_reasons_in_details_and_json(repo, tmp_path, monkeypatch):
    import json

    from typer.testing import CliRunner

    from klados.cli import app
    from klados.inventory import inspect

    root, linked = repo
    locked_with_reason = tmp_path / "locked-reason"
    locked_plain = tmp_path / "locked-plain"
    prunable = tmp_path / "prunable-tree"
    run(root, "worktree", "add", "-b", "topic/locked-reason", str(locked_with_reason))
    run(root, "worktree", "add", "-b", "topic/locked-plain", str(locked_plain))
    run(root, "worktree", "add", "-b", "topic/prunable", str(prunable))

    run(
        root,
        "worktree",
        "lock",
        "--reason",
        "hold\x1b[31m for backup",
        str(locked_with_reason),
    )
    run(root, "worktree", "lock", str(locked_plain))
    shutil.rmtree(prunable)

    trees, errors = scan(root)
    assert not errors
    by_branch = {t.branch: t for t in trees}

    assert by_branch["codex/topic"].lock_reason is None
    assert by_branch["codex/topic"].prunable_reason is None
    assert by_branch["topic/locked-reason"].lock_reason == "hold\x1b[31m for backup"
    assert by_branch["topic/locked-reason"].prunable_reason is None
    assert not by_branch["topic/locked-reason"].candidate
    assert by_branch["topic/locked-plain"].lock_reason is None
    assert "locked" in by_branch["topic/locked-plain"].blockers
    assert by_branch["topic/prunable"].prunable_reason
    assert "prunable" in by_branch["topic/prunable"].blockers
    assert not by_branch["topic/prunable"].candidate

    monkeypatch.delenv("NO_COLOR", raising=False)
    runner = CliRunner()
    json_result = runner.invoke(app, [str(root), "--json"])
    assert json_result.exit_code == 0, json_result.output
    json_by_branch = {
        row["branch"]: row for row in json.loads(json_result.output)["worktrees"]
    }
    assert json_by_branch["codex/topic"]["lock_reason"] is None
    assert json_by_branch["codex/topic"]["prunable_reason"] is None
    assert (
        json_by_branch["topic/locked-reason"]["lock_reason"]
        == "hold\x1b[31m for backup"
    )
    assert json_by_branch["topic/locked-plain"]["lock_reason"] is None
    assert (
        json_by_branch["topic/prunable"]["prunable_reason"]
        == by_branch["topic/prunable"].prunable_reason
    )

    details_result = runner.invoke(
        app, [str(root), "--details", "--no-color"], terminal_width=140
    )
    assert details_result.exit_code == 0, details_result.output
    assert "locked  ·  hold?[31m for backup" in details_result.output
    assert "\x1b" not in details_result.output
    assert (
        f"prunable  ·  {by_branch['topic/prunable'].prunable_reason}"
        in details_result.output
    )

    synthetic = inspect(
        root,
        root / ".git",
        (None, None, None, "no base"),
        {"worktree": str(prunable), "prunable": "missing\ndir"},
        primary=False,
    )
    assert synthetic.prunable_reason == "missing\ndir"
    assert synthetic.lock_reason is None
