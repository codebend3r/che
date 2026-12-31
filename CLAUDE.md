# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Repository purpose

A personal collection of Python helper scripts shared across the user's
machines, invoked by name through shell function wrappers. Each script under
`bin/<category>/` is a standalone executable.

`bin/commands.py` is the canonical source of the command surface. The wrappers
under `shell/` are **generated** from it by `bin/shellgen.py`, and `che install`
writes a small block into the user's rc files that sources them. Nothing is
hand-maintained in a `.zshrc` any more; the repo's `.zshrc` is a one-line shim
kept so older setups that source it keep working.

The scripts were bash until August 2026. Nothing in `bin/` is shell any more.

## Architecture

- `bin/che.py` — the dispatcher. `che` with no arguments opens the full-screen
  menu and runs what it picks; `che <name> [args]` `exec`s the script with the
  same environment its wrapper would have used; `che install|update|doctor|
  uninstall|list|completions` manage the install itself. Each built-in is a
  `*_main(argv)` beside its implementation, dispatched through `BUILTIN_MAIN`.
- `bin/menu.py` — the menu's model, keys, fuzzy filter and drawing. It never
  runs anything; `che.py` owns that loop.
- `bin/commands.py` — the command manifest, and the single source of truth for
  wrappers, completions, the menu and the doctor report. One `Command(...)` per
  user-facing name: script, sound, `dry_run` style (`"env"` for `DRY_RUN=`,
  `"flag"` for `--dry-run`), required binaries, every flag the script's
  `--help` lists (one that takes a value is spelled `--name=`), and the curated
  questions the menu asks. A `dry_run` value also generates the `-dr` twin;
  `Resolved(command, dry)` models the pair and `variants()` expands it.
- `bin/shellgen.py` — renders `shell/che.{zsh,bash,fish}`,
  `shell/completions/*`, the rc block (PATH line included) and the README
  islands from the manifest, through one `Dialect` per shell family.
  `sync_generated(dry_run=)` writes or checks them, and `bun run generate`
  (`python3 bin/shellgen.py`) rewrites them. Generated files are committed and
  must stay machine-independent; `bun run ci` fails when they are stale.
- `bin/install.py` — installer, first-run wizard, self-`update`, `uninstall`.
  Edits rc files only between its `# >>> che shell functions >>>` markers and
  records what it did in `~/.config/che/config.json`. `--replace-legacy`
  removes the hand-written wrappers from before it existed.
- `bin/rcfile.py` — rc-file edits as pure text transforms (`with_block`,
  `without_block`, `without_legacy`, `find_shadowing`), plus `commit_rc`, the
  one write path: back the file up to `~/.config/che/backups/`, then write it
  atomically.
- `bin/machine.py` — facts about the machine: shells (`SHELLS`/`ShellSpec`) and
  their rc files, paths, python discovery, the install record
  (`InstallRecord`, `load_record`/`save_record`), whether this copy is a git
  checkout, missing tools.
- `bin/doctor.py` — `che doctor`: every check on the install.
- `bin/skills.py` — `che skills`: symlinks each `skills/<name>/` into
  `~/.claude/skills/` (or `$CLAUDE_CONFIG_DIR/skills`), so `che update` keeps
  them current. A real directory already there is moved to
  `~/.config/che/backups/skills/`; `--remove` deletes only links into this repo.
- `skills/<name>/SKILL.md` — Claude Code skills that drive che's scripts
  (`sync-all-branches`, `sync-all-repos`). They hold no logic of their own:
  they run `che <name>`, so a behaviour change goes in the script and its
  skill is updated to describe it. Shipped in the npm tarball.
- `bin/tui.py` — terminal primitives for the menu and the wizard: alternate
  screen and raw mode with guaranteed teardown, key decoding, a flicker-free
  frame buffer, width-aware truncation (emoji are two columns), and readline
  prompts.
- `bin/report.py`: status output for scripts that walk many items, readable
  at one item or thousands. A `Reporter` (one per run) prints one aligned
  `event()` line per item that changed or needs attention and owns the
  transient `[n/total]` `progress()` line, drawn on stderr only on a terminal.
  `summary()` closes with a table of counts; each `Row`'s `Listing` is `COUNT`,
  `LIST` (capped, with an "… and N more" line) or `ALL`.
  Every script that walks items defines each result once as a subclass of
  `report.Outcome` (tone, live verb, summary label, listing) and reports
  through a `Tally`, whose `record()` prints the line and counts the item in
  one call, and whose `attempt()` runs an OS action (unlink, rmdir, mkdir)
  and records it as done or failed with the OS reason; `tally.summary("Summary" | "Preview", facts=, notes=)` closes the
  run. `sync-all-branches` does the same through `branchsync.Outcome` and
  the `report.Tally` it keeps as `BranchSync.tally`. New scripts follow this pattern rather than printing
  their own per-item lines or summary blocks.
- `bin/art.py`: the block-letter wordmark, Che's face as 32x18 text,
  `banner()`, which lays them side by side (falling back to the wordmark alone
  on a narrow terminal), and `print_logo()`. The install and doctor screens,
  the menu header and the README's `che:banner` island all draw from it.
- `bin/<category>/*.py` — scripts grouped by purpose. Categories: `git/`,
  `video/`, `files/`, `drives/`, `system/`. Each script parses its own CLI flags.
- `bin/utils.py` — shared library at the `bin/` root, imported by every script
  via:
  ```python
  sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

  from utils import build_parser, info, iter_files, run_cli, scan_root, warning
  ```
  It provides color logging (`log`, `warning`, `info`, `note`, `success`,
  `paint`), the fixed banners (`heading`, `note_settings`, `footer_rule`,
  `dry_run_complete`), `format_bytes`, `parse_size`, the arg-parsing helpers
  (`build_parser`, `add_bool_flag`, `env_bool`, `parse_count`), subprocess
  wrappers (`run`, `run_output`, `run_cli`, `require_binary`), file walking
  (`iter_files`, `scan_root`, `normalize_extensions`, `report_walk_error`) and
  `atomic_write_text`. The
  validators (`scan_root`, `parse_count`, `env_bool`, `require_binary`) report
  and exit 1 themselves. Its module docstring is the authoritative statement
  of the CLI conventions.
- Domain libraries beside it, imported the same way by the scripts that need
  them:
  - `bin/gitutils.py` — `skip_git_hooks`, `fetch_remotes`, `current_branch`,
    `for_each_ref`, `local_branches`, `has_tracked_changes`, `has_changes`,
    `stash_everything` (one exact-ID stash, optionally limited by pathspecs),
    `worktrees`/`Worktree`, `worktree_branch_map`, `worktree_is_clean`,
    `find_main_branch`, `park_main_worktree`.
  - `bin/branchsync.py`: `BranchSync`, sync's non-destructive per-branch update,
    exact WIP stash/restore, conflict recovery and worktree routing. Temporary
    worktrees let unoccupied branches update without switching the caller.
  - `bin/media.py` — `probe_media()`, one ffprobe JSON call per file read
    through `MediaProbe`'s accessors, and the shared video extension lists.
  - `bin/nas.py` — the NAS drive table (`NasDrive`, whose share is named after it
    and whose `url()` is its share URL) and SMB helpers: `select_drives`
    (`--only`), `warn_unknown_drive`, `is_mounted`, `mount_smb`.
- `shell/` — GENERATED. Never edit by hand: change `bin/commands.py` and run
  `bun run generate`. Each wrapper invokes its script through `$CHE_PYTHON`,
  then calls `che_notify <sound> $?`, which plays `playsound-N` when that
  exists (it is defined outside this repo) and returns the script's own exit
  status.
- `install.sh` — bootstrap for a bare machine: finds or clones the repo, finds
  a python3 >= 3.12, then hands over to `bin/install.py`.
- `.zshrc` — a generated shim that sources `shell/che.zsh`, kept only so an
  existing `source .../shell-functions/.zshrc` keeps working.

## Worktrees

A branch checked out in a linked worktree cannot be checked out, deleted or
reset from the main clone — git refuses with `already used by worktree`. That
is a mechanical limit, not a conflict, so anything in `bin/git/` that touches
branches asks `worktree_branch_map()` which ones are pinned and where, then
works around the pin rather than counting it as a failure:

- `clean-stale-branches` reports pinned stale branches and deletes the rest.
- `update-local-branches` rebases a pinned branch in place with `git -C <wt>`.
- `hard-reset-all-branches` checks out each branch that has an
  `origin/<branch>` and `reset --hard`s it there; a pinned branch is reset in
  its own worktree. Uncommitted tracked changes (here, or in a pinned
  worktree) are only discarded with `--force`; untracked files never are.
- `sync-all-branches` fetches once, then uses `BranchSync` to update all local
  branches against their upstream (or `origin/<branch>` if unconfigured).
  Occupied branches rebase inside their existing worktree, even when locked.
  Dirty tracked and untracked files are stashed with an exact object ID and
  restored with `--index`; drop only that matching stash after a successful
  restore. Exclude nested registered worktrees from parent stashes, and leave
  dirty submodules and pre-existing Git operations untouched. A rebase/bisect
  may detach HEAD while still reserving its original branch; inspect operation
  metadata before assuming the branch is unoccupied. Use disposable worktrees
  for unoccupied branches without switching the caller's checkout. Never
  recursively delete their directory on failure; remove only through Git,
  without force, after checking no operation is in progress. Existing
  directories, locks, checkouts and local changes survive. Never push. Move or
  delete a branch only on a content check, never on a missing ref: `adds_nothing`
  (`git merge-tree --write-tree` leaves the target's tree unchanged) lets a
  diverged branch whose changes are all upstream be `reset --keep` to it rather
  than rebased, since replaying stale pre-squash commits conflicts for nothing.
  A gone upstream is not proof of a merge: the branch is deleted, with its clean
  worktree (a lock is dropped first), only once `BranchSync.merged_reason`
  proves it merged into origin's main/master/dev/develop (ancestry,
  `adds_nothing`, a patch-ID squash probe, or a merged GitHub PR). An unproven
  one is reported as `Upstream gone` and kept, not counted as a failure. A
  merged branch whose worktree is dirty, mid-operation or the caller's checkout
  is kept (`Merged, kept`). A branch whose upstream still exists is never
  pruned.
  Continue independent branches after recoverable failures and return nonzero
  for any blockers; failure to abort our own rebase stops the run immediately.
  Track new origin branches without switching HEAD. Dry-run uses cached refs
  and does not even fetch. `--no-push` and `--keep-locked` remain accepted and
  ignored for compatibility, since chip passes `--no-push`.
- `sync-all-repos` runs `sync-all-branches` in every repo under its roots
  (default `~/Developer/git`), a few at a time, and caches each successful
  result in `~/.cache/che/sync-all-repos/` against a fingerprint of the repo's
  refs, HEAD, worktrees (and whether each is dirty or mid-operation), the
  remote's tips from one `ls-remote`, the sync code and the passthrough flags.
  A matching fingerprint is reported from cache and nothing runs. Dirty repos
  are synced (sync-all-branches stashes their work), not skipped. It calls no
  git command that changes a repo itself, so it needs no `skip_git_hooks()`.
- `prune-worktrees` removes only linked worktrees whose branch
  `BranchSync.proven_merged` proves merged, and keeps the branch. Unmerged and
  detached ones are kept and reported (`Not merged, kept`), which is not a
  failure. Its preview fetches and asks GitHub, so it matches the real run.
- Every script in `bin/git/` that touches branches (these five plus
  `prune-worktrees`) calls `skip_git_hooks()` first, so no repo hook
  (lefthook, husky) runs on their checkouts and rebases. A new script in
  `bin/git/` that checks out, rebases or commits should call it too.

## Conventions for scripts in `bin/<category>/`

- **Shebang**: `#!/usr/bin/env python3`. The libraries at the `bin/` root
  (every module there except `che.py` and `install.py`) have no shebang and
  are not executable. `bun run ci` enforces the pairing in both directions: a
  file with a shebang must be executable, an executable file must have a
  shebang.
- **Standard library only.** These run from a bare `python3` on every machine
  the repo is cloned to; a third-party import would mean a venv at call time.
  The sole exception is `detect-green-magenta-videos.py`, which needs OpenCV
  and re-execs itself under `$DETECT_GM_PYTHON`. It still imports `utils`, which
  loads under that venv too.
- **Import utils** via the `sys.path.insert` pattern above so the script works
  regardless of CWD.
- **CLI flag style**: long flags with `=` for values (`--path=/foo`,
  `--recursive`, `--dry-run`, `--ignore-words=A,B`). Build the parser with
  `build_parser` and booleans with `add_bool_flag`, which gives both `--flag`
  and `--flag=value` without letting a bare flag swallow the next argument.
  Use `allow_value=False` for inverted flags like `--no-force`.
- **Dry-run default**: destructive scripts default `DRY_RUN=true` via
  `env_bool("DRY_RUN", True)`. The generated wrapper flips it to `false` and
  exposes a separate `-dr` wrapper for the preview. Match this for new
  destructive scripts.
- **Version marker**: scripts carry a `__version__` (`"X.Y.Z"`). Bump it when
  meaningfully changing behaviour.
- **Logging**: use the helpers from `utils.py` rather than bare `print` for
  status output, so colors stay consistent and `NO_COLOR` is honoured.
- **Exit handling**: end with `run_cli(main)` so exit codes, `CalledProcessError`
  reporting and Ctrl-C are identical across the repo.
- **File iteration**: use `iter_files()`. It streams like `find` (constant
  memory, output as it goes), reproduces `-iname '*.ext'` including glob
  patterns and dot-only names, skips symlinks and `._*` sidecars, and raises on
  a missing root. Validate a user-supplied root with `scan_root()`, which also
  refuses a symlinked start point.

## Documenting divergence

Every place the Python intentionally behaves differently from the bash it
replaced carries a comment at that line saying so and why. Keep that up: a
divergence without a comment is indistinguishable from a porting bug, and the
review pass that produced this migration found several of each.

## External tool dependencies

Video scripts rely on `ffprobe`/`ffmpeg`; `validate-video-files` needs `mpv`,
`remove-metadata` needs `exiftool`, `all-actions` needs `gh`. Use
`require_binary()` for any external binary, with an install hint.

`zip`, `bc`, `jq`, `perl`, `awk` and `sort` were dropped in the migration —
`zipfile`, integer maths, `json`, `re`, and `sorted()` cover them.

## When adding or modifying a script

1. Create the script under the appropriate `bin/<category>/` and `chmod +x` it.
2. Add a `Command(...)` to `bin/commands.py`: category, summary (under 78
   characters, no trailing period), script path, `playsound-N` number,
   `dry_run` style if it can preview, `needs` for external binaries, the
   `flags` tuple (matching the script's `--help` exactly, value flags spelled
   `--name=`), and two or three `Prompt`s for the menu. A yes/no prompt's flag
   must be a bare switch in `flags` and any other prompt's must appear with
   its `=`; tests enforce both, and that every `flags` entry is a real flag.
3. `bun run generate` to rewrite `shell/`, and commit the result.
4. Keep flag parsing and dry-run semantics consistent with neighbouring scripts.
5. Add or extend a `test/test_*.py` suite for anything with real logic.
6. Run `bun run ci` before committing.

## Releasing

The repo is published to npm as `@codebend3r/che`; the `bin` entry points
straight at `bin/che.py`, so `npm install -g` puts a `che` on PATH that runs
the dispatcher under whatever `python3` comes first (the dispatcher tolerates
an old one and hands the scripts a new enough interpreter itself).

`package.json` holds the version. `bin/commands.py` reads `VERSION` and
`PACKAGE_NAME` from it, so a release is:

1. `gh workflow run release.yml -f bump=<major|minor|patch>` (or run
   🔖 Release from the Actions tab). It runs `npm version` on `main`, whose
   `version` hook runs `bun run generate` and stages `shell/`, `.zshrc` and the
   README islands into the version commit, so the generated headers never lag
   the package. It refuses to push a version commit that touches anything
   else, then pushes the commit and tag with the `VERSION_DEPLOY_KEY` deploy
   key.
2. The `v*` tag triggers `.github/workflows/publish.yml`, which checks the
   tag matches `package.json` while `checks.yml` runs the full CI matrix, then
   runs `npm publish --ignore-scripts` (the matrix already did what
   `prepublishOnly` would). It authenticates through npm trusted publishing
   (OIDC, the `che release` environment), so there is no token secret and no
   manual `npm publish`.

`main` is protected by the `main` ruleset: no deletion, no force push, and
every change through a pull request whose `✅ Checks passed` status is green.
Nobody bypasses it, admins included, except deploy keys, and the only deploy
key with write access is `VERSION_DEPLOY_KEY`, a secret of the `che version`
environment that only `main` may deploy to. So a local `npm version` plus
`git push` is rejected; release through the workflow.

The tarball is `bin/` and `shell/` plus the README and LICENSE;
`npm pack --dry-run` lists it. `che update` refuses to run in a copy without
`.git` and prints the npm command instead.

`hooks/pre-push` runs `bun run ci` before every push once enabled with
`git config core.hooksPath hooks`.

## Git commit messages

- Short and concise.
- Favour bullet points over prose.
- Easy to read at a glance.
- Do **not** add a `Co-Authored-By: Claude Opus` (or any Claude) trailer.
