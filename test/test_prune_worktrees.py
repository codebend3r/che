"""End-to-end tests for ``bin/git/prune-worktrees.py``."""

from __future__ import annotations

import subprocess
from collections.abc import Callable
from pathlib import Path
from typing import NamedTuple

import pytest
from conftest import commit, git, summary

PRUNE = "git/prune-worktrees.py"


class Repo(NamedTuple):
    work: Path
    linked: Path
    hook_log: Path


def merge(work: Path, branch: str) -> None:
    """Squash-merge ``branch`` into origin's main, as GitHub's button would."""
    git(work, "checkout", "--quiet", "--detach", "origin/main")
    git(work, "merge", "--quiet", "--squash", branch)
    git(work, "commit", "--quiet", "-m", f"{branch} (#1)")
    git(work, "push", "--quiet", "origin", "HEAD:main")
    git(work, "checkout", "--quiet", "feature")


def add_worktree(repo: Repo, name: str, path: Path | None = None) -> Path:
    """A linked worktree on a new branch ``name`` holding one unmerged commit."""
    path = path or repo.linked.parent / f"wt-{name}"
    git(repo.work, "worktree", "add", "--quiet", "--no-track", "-b", name, str(path), "origin/main")
    commit(path, f"{name}.txt")
    return path


@pytest.fixture
def repo(git_repo: Callable[[str], Path], tmp_path: Path) -> Repo:
    """A main clone left on ``feature``, one linked worktree whose branch was
    squash-merged, and a post-checkout hook that logs when it fires."""
    work = git_repo("work")
    git(work, "checkout", "--quiet", "-b", "feature")
    linked = tmp_path / "wt-linked"
    git(work, "worktree", "add", "--quiet", "-b", "linked", str(linked), "main")
    commit(linked, "linked.txt")
    merge(work, "linked")

    hook_log = tmp_path / "hooks.log"
    hook = work / ".git" / "hooks" / "post-checkout"
    hook.write_text(f'#!/bin/sh\necho post-checkout >> "{hook_log}"\n')
    hook.chmod(0o755)
    return Repo(work=work, linked=linked, hook_log=hook_log)


def test_removes_linked_worktrees_and_leaves_the_main_one_on_its_branch(repo: Repo, run_script):
    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()
    assert git(repo.work, "symbolic-ref", "--short", "HEAD") == "feature"


def test_pruning_runs_no_hooks(repo: Repo, run_script):
    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.hook_log.exists()


def test_run_from_the_linked_worktree_removes_it(repo: Repo, run_script):
    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.linked)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()
    assert git(repo.work, "symbolic-ref", "--short", "HEAD") == "feature"


def test_dry_run_is_the_default_and_changes_nothing(repo: Repo, run_script):
    result = run_script(PRUNE, cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert summary(result.stdout)["Would remove"] == [str(repo.linked)]
    assert repo.linked.is_dir()
    assert git(repo.work, "symbolic-ref", "--short", "HEAD") == "feature"


def test_uncommitted_changes_in_the_main_worktree_do_not_stop_it(repo: Repo, run_script):
    (repo.work / "README.md").write_text("in progress\n")

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()
    assert (repo.work / "README.md").read_text() == "in progress\n"


def test_a_locked_worktree_is_unlocked_and_removed(repo: Repo, run_script):
    git(repo.work, "worktree", "lock", "--reason", "supacode", str(repo.linked))

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()


def test_a_dirty_locked_worktree_is_removed_and_its_work_stashed(repo: Repo, run_script):
    other = add_worktree(repo, "other")
    merge(repo.work, "other")
    git(repo.work, "worktree", "lock", str(repo.linked))
    (repo.linked / "scratch.txt").write_text("unsaved\n")
    (repo.linked / "README.md").write_text("edited\n")

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not other.exists()
    assert not repo.linked.exists()
    rows = summary(result.stdout)
    assert rows["Removed"] == [str(other)]
    [stashed] = rows["Removed, work stashed"]
    assert stashed.startswith(f"{repo.linked}: ")
    assert "che prune-worktrees: linked" in git(repo.work, "stash", "list")
    assert git(repo.work, "show", "stash@{0}:README.md") == "edited"
    assert git(repo.work, "show", "stash@{0}^3:scratch.txt") == "unsaved"


def test_a_worktree_mid_rebase_is_aborted_and_removed(repo: Repo, run_script):
    before = git(repo.linked, "rev-parse", "HEAD")
    git(repo.work, "checkout", "--quiet", "-b", "clash", "main")
    (repo.work / "linked.txt").write_text("clash side\n")
    git(repo.work, "add", "linked.txt")
    git(repo.work, "commit", "--quiet", "-m", "clash side")
    rebase = subprocess.run(["git", "rebase", "clash"], cwd=repo.linked, capture_output=True)
    assert rebase.returncode != 0

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()
    assert git(repo.work, "rev-parse", "linked") == before


def test_force_discards_a_dirty_locked_worktree_without_stashing(repo: Repo, run_script):
    git(repo.work, "worktree", "lock", str(repo.linked))
    (repo.linked / "scratch.txt").write_text("unsaved\n")

    result = run_script(PRUNE, ["--dry-run=false", "--force"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()
    assert git(repo.work, "stash", "list") == ""


@pytest.mark.parametrize("flags", [[], ["--force"]])
def test_an_unmerged_worktree_is_kept_with_its_work_and_lock(repo: Repo, run_script, flags):
    other = add_worktree(repo, "other")
    git(repo.work, "worktree", "lock", str(other))
    (other / "scratch.txt").write_text("unsaved\n")

    result = run_script(PRUNE, ["--dry-run=false", *flags], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert not repo.linked.exists()
    assert (other / "scratch.txt").read_text() == "unsaved\n"
    assert "locked" in git(repo.work, "worktree", "list", "--porcelain")
    assert summary(result.stdout)["Not merged, kept"] == [f"{other}: other is not proven merged"]


def test_a_merged_worktree_with_a_newer_commit_is_kept(repo: Repo, run_script):
    commit(repo.linked, "later.txt")

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert repo.linked.is_dir()


@pytest.mark.parametrize("track", ["--track", "--no-track"])
def test_a_new_worktree_without_commits_is_kept_once_main_moves(repo: Repo, run_script, track):
    fresh = repo.linked.parent / "wt-fresh"
    git(repo.work, "worktree", "add", "--quiet", track, "-b", "fresh", str(fresh), "origin/main")
    add_worktree(repo, "other")
    merge(repo.work, "other")

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert fresh.is_dir()


def test_a_detached_worktree_is_kept(repo: Repo, run_script):
    git(repo.linked, "checkout", "--quiet", "--detach")

    result = run_script(PRUNE, ["--dry-run=false"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert repo.linked.is_dir()


@pytest.mark.parametrize("dry_run", ["true", "false"])
def test_a_merged_worktree_holding_an_unmerged_one_is_kept(repo: Repo, run_script, dry_run):
    inner = add_worktree(repo, "inner", repo.linked / "nested" / "inner")

    result = run_script(PRUNE, [f"--dry-run={dry_run}"], cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert (inner / "inner.txt").is_file()
    assert summary(result.stdout)["Not merged, kept"] == [
        f"{inner}: inner is not proven merged",
        f"{repo.linked}: merged, but holds the kept worktree {inner}",
    ]


@pytest.mark.parametrize(("base", "counts"), [("main", True), ("parent", False)])
def test_the_preview_counts_a_pull_request_only_when_it_merged_into_a_base(
    repo: Repo, run_script, fake_bin, base: str, counts: bool
):
    other = add_worktree(repo, "other")
    tip = git(other, "rev-parse", "HEAD")
    fake_bin(
        "gh",
        f"""[ "$6" = other ] || {{ echo '[]'; exit 0; }}
echo '[{{"number": 7, "headRefOid": "{tip}", "mergedAt": "2000-01-01T00:00:00Z",
"baseRefName": "{base}"}}]'
""",
    )
    # GitHub is only asked when origin's URL names it, so reach the bare repo by such a path.
    github = repo.linked.parent / "github.com"
    github.symlink_to(git(repo.work, "remote", "get-url", "origin"))
    git(repo.work, "remote", "set-url", "origin", str(github))

    result = run_script(PRUNE, cwd=repo.work)

    assert result.returncode == 0, result.stdout + result.stderr
    assert other.is_dir()
    assert (str(other) in summary(result.stdout)["Would remove"]) is counts
