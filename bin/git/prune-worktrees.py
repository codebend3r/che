#!/usr/bin/env python3
"""🌿 Remove every linked worktree whose branch is merged, then prune records.

Fetch once, then remove each worktree whose branch is proven merged into
origin's main, master, dev or develop: by content, so a squash merge counts, or
by a merged GitHub PR. Every other worktree is kept and reported with the
reason, --force or not. So is the main worktree (the one containing .git).

A merged worktree goes even when locked, dirty or mid-rebase: the lock is
dropped, an operation in progress (rebase, merge, cherry-pick, revert, bisect)
is aborted, and uncommitted tracked and untracked work is stashed so
`git stash list` still has it after the directory is gone. Its branch stays.
One failure never stops the rest.

Usage:
  prune-worktrees.py [--dry-run] [--force]

Options:
  --dry-run    Show what would be removed, change nothing
  --force      Discard a merged worktree's uncommitted changes, don't stash them
  --help       Show help

Env:
  DRY_RUN=true Same as --dry-run (used by the .zshrc -dr wrapper)
"""

from __future__ import annotations

import subprocess
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from branchsync import BranchSync, failure, operation_branch
from gitutils import (
    Worktree,
    abort_operation,
    fetch_remotes,
    in_progress,
    local_branches,
    skip_git_hooks,
    stash_everything,
    worktree_is_clean,
    worktrees,
)
from report import FAIL, OK, PLAN, SAME, Listing, Outcome, Tally, duration, plural
from utils import (
    add_bool_flag,
    build_parser,
    dry_run_complete,
    env_bool,
    heading,
    info,
    log,
    require_binary,
    run,
    run_cli,
    run_output,
    warning,
)

__version__ = "4.0.0"


class Prune(Outcome):
    """Everything a prune can conclude about a linked worktree, in summary order."""

    STASHED = (OK, "removed", "Removed, work stashed", Listing.ALL)
    REMOVED = (OK, "removed", "Removed")
    WOULD_REMOVE = (PLAN, "would remove", "Would remove")
    KEPT = (SAME, "kept", "Not merged, kept", Listing.ALL)
    FAILED = (FAIL, "failed", "Could not remove", Listing.ALL)


def unmerged_reason(sync: BranchSync, worktree: Worktree, upstreams: dict[str, str]) -> str:
    """Why ``worktree`` must stay, or "" when its branch is proven merged."""
    path = Path(worktree.path)
    if not path.is_dir() and not worktree.locked:
        return ""  # only a stale record is left, which `git worktree prune` drops anyway
    branch = worktree.branch or (operation_branch(path) if path.is_dir() else "")
    if not branch:
        return "detached HEAD, so no branch to check"
    upstream, gone = sync.resolve_upstream(branch, upstreams.get(branch, ""))
    if upstream in sync.bases:
        # `git worktree add -b x origin/main` tracks main itself. That says
        # nothing about x, and would make a new branch look merged as soon as
        # main moved on.
        upstream = ""
    if sync.proven_merged(branch, upstream, gone=gone):
        return ""
    return f"{branch} is not proven merged"


def preview(tally: Tally[Prune], worktree: Worktree, force: bool) -> None:
    """Record what removing ``worktree`` would take, changing nothing."""
    path = Path(worktree.path)
    notes = []
    if worktree.locked:
        notes.append("locked; would unlock")
    if path.is_dir():
        if in_progress(path):
            notes.append("operation in progress; would abort")
        if not worktree_is_clean(path):
            notes.append(f"uncommitted changes; would {'discard' if force else 'stash'}")
    tally.record(Prune.WOULD_REMOVE, worktree.path, ", ".join(notes))


def remove(tally: Tally[Prune], worktree: Worktree, main_wt: Path, force: bool) -> None:
    """Remove ``worktree``, unlocking, aborting and stashing first as needed."""
    path = Path(worktree.path)

    def fail(reason: str) -> None:
        tally.flag(Prune.FAILED, str(path), reason)

    done: list[str] = []
    if worktree.locked:
        run(["git", "worktree", "unlock", str(path)], cwd=main_wt, check=False)
        done.append("unlocked")
    stash = ""
    # DELIBERATE DIVERGENCE: a dirty or mid-operation worktree used to be
    # kept unless --force was given. Every merged worktree goes now; the
    # operation is aborted and the work is stashed so nothing is lost.
    if path.is_dir():
        if in_progress(path):
            if not abort_operation(path):
                fail("could not abort the operation in progress")
                return
            done.append("aborted the operation in progress")
        if not force:
            try:
                stash = stash_everything(
                    path, f"che prune-worktrees: {worktree.branch or path.name} ({path})"
                )
            except OSError as exc:
                fail(str(exc))
                return
    removal = run(
        ["git", "worktree", "remove", "--force", str(path)],
        cwd=main_wt,
        check=False,
        capture=True,
    )
    if removal.returncode:
        fail((removal.stderr or "").strip() or "git worktree remove failed")
    elif stash:
        done.append(f"stashed {stash[:7]}")
        tally.record(Prune.STASHED, str(path), ", ".join(done), item=f"{path}: {stash}")
    else:
        tally.record(Prune.REMOVED, str(path), ", ".join(done))


def main(argv: list[str] | None = None) -> int:
    parser = build_parser(
        prog="prune-worktrees",
        description="🌿 Remove linked worktrees whose branch is merged, then prune stale records.",
    )
    add_bool_flag(
        parser,
        "--dry-run",
        default=env_bool("DRY_RUN", True),
        help="Show what would be removed, change nothing",
    )
    add_bool_flag(
        parser,
        "--force",
        help="Discard a merged worktree's uncommitted changes, don't stash them",
    )
    args = parser.parse_args(argv)
    started = time.monotonic()

    require_binary("git")
    # Aborting a rebase or stashing can fire the repo's hooks.
    skip_git_hooks()

    heading("🌿  prune-worktrees", dry_run=args.dry_run)

    if run_output(["git", "rev-parse", "--is-inside-work-tree"], check=False) != "true":
        warning("❌ Not inside a git working tree.")
        return 1

    # DELIBERATE DIVERGENCE: this used to park the main worktree on main first,
    # and refused outright when the main worktree had uncommitted changes.
    # Removing linked worktrees never needs the main one's branch to change,
    # so git runs from the main worktree as it is.
    # Fetched for a preview too: both must judge what origin holds now.
    fetch_remotes()
    info("🔍 Checking which worktrees are merged...")
    main, *linked = worktrees()
    main_wt = Path(main.path)
    # Only its merge proofs are used, and those change nothing. It skips asking
    # GitHub in its own dry run, which would make this preview miss worktrees
    # the real run removes.
    sync = BranchSync(main_wt, dry_run=False)
    upstreams = {branch: upstream for branch, upstream in local_branches("upstream", cwd=main_wt)}
    # Innermost first, so a worktree nested in another is settled before the
    # one around it, whose removal would delete it too.
    linked.sort(key=lambda worktree: len(Path(worktree.path).parts), reverse=True)
    staying: list[Path] = []

    tally = Tally(Prune)
    with tally.progress(len(linked)) as progress:
        for worktree in linked:
            progress.step(worktree.path)
            path = Path(worktree.path)
            try:
                # DELIBERATE DIVERGENCE: every linked worktree used to go. Now
                # only one whose branch is proven merged does.
                reason = unmerged_reason(sync, worktree, upstreams)
            except (subprocess.CalledProcessError, OSError) as exc:
                tally.flag(Prune.FAILED, worktree.path, failure(exc))
                staying.append(path)
                continue
            nested = next((kept for kept in staying if kept.is_relative_to(path)), None)
            if not reason and nested:
                reason = f"merged, but holds the kept worktree {nested}"
            if reason:
                tally.flag(Prune.KEPT, worktree.path, reason)
                staying.append(path)
            elif args.dry_run:
                preview(tally, worktree, args.force)
            else:
                remove(tally, worktree, main_wt, args.force)
                if path.is_dir():
                    staying.append(path)

    # Captured so its lines land under the table instead of between events.
    prune = ["git", "worktree", "prune", "--verbose", *(["--dry-run"] if args.dry_run else [])]
    pruned = run(prune, cwd=main_wt, check=not args.dry_run, capture=True)
    records = [
        line.strip()
        for line in f"{pruned.stdout or ''}\n{pruned.stderr or ''}".splitlines()
        if line.strip()
    ]

    notes = [*records]
    if not args.dry_run and not records:
        notes.append("No stale worktree records to prune.")
    if tally.count(Prune.STASHED):
        notes.append("Stashed work is kept in git stash list.")
    notes.append("The main worktree is never touched.")
    tally.summary(
        "Preview" if args.dry_run else "Summary",
        facts=[plural(len(linked), "linked worktree"), duration(time.monotonic() - started)],
        notes=notes,
    )
    print()
    if count := tally.count(Prune.FAILED):
        warning(
            f"⚠️  {plural(count, 'worktree')} could not be removed. The rest were still handled."
        )
        return 1
    if args.dry_run:
        dry_run_complete("removed")
    else:
        log("🎉 Prune complete.")
    return 0


if __name__ == "__main__":
    run_cli(main)
