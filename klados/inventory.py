"""Read Git's worktree registry, including linked checkouts outside the scan root."""

import os
import re
import subprocess
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path


class GitError(RuntimeError):
    pass


def git(path, *args, optional=False):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update(
        GIT_OPTIONAL_LOCKS="0",
        GIT_TERMINAL_PROMPT="0",
        GIT_NO_LAZY_FETCH="1",
        GIT_NO_REPLACE_OBJECTS="1",
        LC_ALL="C",
    )
    try:
        proc = subprocess.run(
            [
                "git",
                "--no-pager",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "-c",
                "core.hooksPath=" + os.devnull,
                "-C",
                str(path),
                *args,
            ],
            env=env,
            stdin=subprocess.DEVNULL,
            capture_output=True,
            timeout=60,
            check=False,
        )
    except FileNotFoundError:
        raise GitError("Git is missing. Install Git and check PATH.") from None
    except subprocess.TimeoutExpired:
        raise GitError(f"Git timed out in {path}") from None
    if proc.returncode:
        if optional and proc.returncode in {1, 128}:
            return None
        raise GitError(f"git {args[0]} failed in {path} (exit {proc.returncode})")
    return os.fsdecode(proc.stdout.removesuffix(b"\n"))


def common(path):
    value = git(path, "rev-parse", "--path-format=absolute", "--git-common-dir")
    return Path(value).resolve(strict=True)


def is_bare_repo(path):
    return (
        (path / "HEAD").is_file()
        and (path / "objects").is_dir()
        and ((path / "refs").is_dir() or (path / "worktrees").is_dir())
    )


def is_repo_dir(path):
    return (path / ".git").exists() or is_bare_repo(path)


def discover(root, depth=1):
    if depth < 1:
        raise GitError("Depth must be at least 1.")
    if not root.is_dir():
        raise GitError(f"Directory not found: {root}")
    if is_repo_dir(root) or git(root, "rev-parse", "--git-dir", optional=True):
        return [root]

    def walk(folder, remaining):
        found = []
        for entry in sorted(folder.iterdir()):
            if entry.is_symlink() or not entry.is_dir() or entry.name == ".git":
                continue
            if is_repo_dir(entry):
                found.append(entry)
            elif remaining > 1:
                found.extend(walk(entry, remaining - 1))
        return found

    return walk(root, depth)


def records(value):
    for entry in value.rstrip("\0").split("\0\0"):
        fields = {}
        for line in entry.split("\0"):
            key, _, data = line.partition(" ")
            fields[key] = data
        if not fields.get("worktree"):
            raise GitError("Invalid Git worktree record")
        yield fields


def remote_branch_name(root, ref):
    if not ref.startswith("refs/remotes/"):
        return None
    remotes = (git(root, "remote", optional=True) or "").splitlines()
    for name in sorted((r for r in remotes if r), key=len, reverse=True):
        prefix = f"refs/remotes/{name}/"
        if ref.startswith(prefix):
            return ref.removeprefix(prefix)
    return ref.removeprefix("refs/remotes/").partition("/")[2] or None


def base_ref(root, requested):
    if requested:
        choices = (
            [requested]
            if requested.startswith("refs/")
            else ["refs/heads/" + requested, "refs/remotes/" + requested]
        )
    else:
        remote = git(
            root, "symbolic-ref", "-q", "refs/remotes/origin/HEAD", optional=True
        )
        choices = [remote] if remote else ["refs/heads/main", "refs/heads/master"]
    found = []
    for ref in choices:
        if (
            not ref.startswith(("refs/heads/", "refs/remotes/"))
            or git(root, "check-ref-format", ref, optional=True) is None
        ):
            continue
        sha = git(
            root, "rev-parse", "--verify", "--quiet", ref + "^{commit}", optional=True
        )
        if sha:
            found.append((ref, sha))
    if len(found) == 1:
        ref, sha = found[0]
        return ref, sha, remote_branch_name(root, ref), None
    return None, None, None, "ambiguous base" if len(found) > 1 else "no base"


@dataclass
class Tree:
    repo: str
    path: str
    branch: str
    head: str
    base: str | None
    base_sha: str | None
    created: int | None = None
    last: int | None = None
    ahead: int | None = None
    behind: int | None = None
    staged: int = 0
    modified: int = 0
    untracked: int = 0
    ignored: int = 0
    blockers: list[str] = field(default_factory=list)
    merged: bool | None = None
    candidate: bool = False
    primary: bool = False

    upstream: str | None = None
    upstream_gone: bool | None = None
    upstream_ahead: int | None = None
    upstream_behind: int | None = None
    lock_reason: str | None = None
    prunable_reason: str | None = None


def local_upstreams(trees):
    """Fill tracking fields separately from cleanup inspection; never fetch."""
    by_repo = {}
    for tree in trees:
        if "detached" not in tree.blockers and tree.head.strip("0"):
            by_repo.setdefault(tree.repo, {})[
                (f"refs/heads/{tree.branch}", tree.head)
            ] = tree
    for repo, wanted in by_repo.items():
        try:
            output = git(
                repo,
                "for-each-ref",
                "--format=%(refname)%00%(objectname)%00%(upstream:short)%00%(upstream:track)",
                "refs/heads/",
            )
        except GitError:
            # Optional display data is not evidence about cleanup eligibility.
            continue
        for row in output.split("\n"):
            fields = row.split("\0")
            if len(fields) != 4:
                continue
            branch, head, upstream, track = fields
            tree = wanted.get((branch, head))
            if tree is None or not upstream:
                continue
            match = re.fullmatch(
                r"\[(?:ahead (\d+)(?:, behind (\d+))?|behind (\d+))\]", track
            )
            if track not in ("", "[gone]") and not match:
                continue
            tree.upstream = upstream
            tree.upstream_gone = track == "[gone]"
            if not tree.upstream_gone:
                ahead, behind_after_ahead, behind_only = (
                    match.groups() if match else (None, None, None)
                )
                tree.upstream_ahead = int(ahead or 0)
                tree.upstream_behind = int(behind_after_ahead or behind_only or 0)


def head_times(metadata):
    # The oldest retained HEAD log entry is an estimate, never a branch commit date.
    log = metadata / "logs" / "HEAD"
    if not log.is_file():
        return None, None

    def stamp(line):
        match = re.search(rb" (\d+) [+-]\d{4}$", line.partition(b"\t")[0])
        return int(match[1]) if match else None

    with log.open("rb") as f:
        first = f.readline()
        end = os.fstat(f.fileno()).st_size
        size = 8192
        # A tail without a preceding newline may start in the middle of an entry.
        while True:
            start = max(0, end - size)
            f.seek(start)
            _, separator, last = f.read(size).rstrip(b" \t\r\n").rpartition(b"\n")
            if separator or start == 0:
                return stamp(first), stamp(last)
            size *= 2


def inspect(root, registry, base, record, primary):
    path = Path(record["worktree"])
    ref = record.get("branch", "")
    base_name, base_sha, base_branch, base_blocker = base
    tree = Tree(
        str(root),
        str(path),
        ref.removeprefix("refs/heads/") or "(detached)",
        record.get("HEAD", ""),
        base_name,
        base_sha,
        primary=primary,
        lock_reason=record.get("locked") or None,
        prunable_reason=record.get("prunable") or None,
    )
    reasons = tree.blockers
    if primary:
        reasons.append("primary")
    for flag in ("bare", "locked", "prunable"):
        if flag in record:
            reasons.append(flag)
    if not ref:
        reasons.append("detached")
    if base_blocker:
        reasons.append(base_blocker)
    elif ref == tree.base or (ref and base_branch and tree.branch == base_branch):
        reasons.append("base")
    if "bare" in record:
        return tree
    if not path.is_dir():
        reasons.append("missing")
        return tree
    try:
        metadata = Path(git(path, "rev-parse", "--absolute-git-dir"))
        if (
            path.is_symlink()
            or not (path / ".git").exists()
            or common(path) != registry
            or (
                not primary
                and (
                    metadata.resolve().parent != registry / "worktrees"
                    or (
                        metadata
                        / os.fsdecode(
                            (metadata / "gitdir").read_bytes().removesuffix(b"\n")
                        )
                    ).resolve()
                    != (path / ".git").resolve()
                )
            )
        ):
            reasons.append("mismatched checkout")
            return tree
        tree.created, tree.last = head_times(metadata)
        if tree.created is None:
            birth = getattr(metadata.stat(), "st_birthtime", None)
            if birth:
                tree.created = int(birth)
        if tree.head and tree.head.strip("0"):
            if tree.last is None:
                tree.last = max(
                    tree.created or 0,
                    int(git(path, "show", "-s", "--format=%ct", tree.head)),
                )
            if tree.base_sha:
                counts = git(
                    root,
                    "rev-list",
                    "--left-right",
                    "--count",
                    tree.base_sha + "..." + tree.head,
                    "--",
                )
                tree.behind, tree.ahead = map(int, counts.split())
                tree.merged = tree.ahead == 0
                if not tree.merged:
                    reasons.append("unmerged")
        else:
            reasons.append("unborn")
        if any(
            (metadata / name).exists()
            for name in (
                "MERGE_HEAD",
                "CHERRY_PICK_HEAD",
                "REVERT_HEAD",
                "rebase-merge",
                "rebase-apply",
                "sequencer",
                "BISECT_START",
                "index.lock",
            )
        ):
            reasons.append("operation")
        status = git(
            path,
            "status",
            "--porcelain=v1",
            "-z",
            "--no-renames",
            "--untracked-files=all",
            "--ignored=matching",
            "--ignore-submodules=none",
        )
        for item in status.split("\0"):
            if not item:
                continue
            if item.startswith("??"):
                tree.untracked += 1
            elif item.startswith("!!"):
                tree.ignored += 1
            else:
                tree.staged += item[0] != " "
                tree.modified += item[1] != " "
        if tree.staged or tree.modified:
            reasons.append("changes")
        if tree.untracked:
            reasons.append("untracked")
        if tree.ignored:
            reasons.append("ignored")
        if not reasons:
            if (metadata / "logs" / "refs").exists() or (
                metadata / "refs" / "worktree"
            ).exists():
                reasons.append("local refs")
            if (metadata / "config.worktree").exists():
                reasons.append("local config")
            if (registry / "info" / "grafts").exists():
                reasons.append("grafts")
            files = git(path, "ls-files", "-v", "--stage", "-z")
            if any(
                line
                and (
                    not line.startswith("H ")
                    or line.startswith(("H 160000 ", "H 120000 "))
                )
                for line in files.split("\0")
            ):
                reasons.append("special index")
            if os.path.ismount(path):
                reasons.append("mount")
            cwd = Path.cwd().resolve()
            if path.resolve() in (cwd, *cwd.parents):
                reasons.append("in use here")
    except (OSError, GitError, ValueError):
        reasons.append("inspection failed")
    tree.candidate = tree.merged is True and not reasons
    return tree


def scan(root, requested=None, linked=False, depth=1):
    return scan_many([root], requested, linked, depth)


def scan_many(roots, requested=None, linked=False, depth=1):
    errors = []
    jobs = []
    seen = set()
    for directory in (
        directory for root in roots for directory in discover(root, depth)
    ):
        try:
            registry = common(directory)
            if registry in seen:
                continue
            entries = list(
                records(git(directory, "worktree", "list", "--porcelain", "-z"))
            )
            main = Path(entries[0]["worktree"])
            base = base_ref(directory, requested)
            seen.add(registry)
            jobs.extend(
                (main, registry, base, entry, i == 0)
                for i, entry in enumerate(entries)
                if i or not linked
            )
        except (OSError, GitError) as exc:
            errors.append(str(exc))
    with ThreadPoolExecutor(max_workers=6) as pool:
        trees = list(pool.map(lambda job: inspect(*job), jobs))
    for t in trees:
        if "inspection failed" in t.blockers or "mismatched checkout" in t.blockers:
            errors.append(f"Incomplete inspection of {t.path}")
    return trees, errors
