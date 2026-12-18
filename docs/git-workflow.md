# Git workflow

Reference note for this repository: branch conventions and everyday
commands.

## Branches

```
main                     stable releases (tested on the pedal)
 └─ develop              integration
     ├─ feature/fw-analysis    analysis of the official firmware
     ├─ feature/whammy-steps   (later) semitone-stepped Whammy
     └─ feature/...            one branch per task
```

- Work branches start from `develop` and are merged into `develop`.
- `develop` goes into `main` only when there is a tested release.
- The remote is `origin` (github.com/ZakVander/ampero-one-custom-effects),
  through the SSH alias `github-zak`.

## Listing what has been done

```bash
git log --oneline --graph --all --decorate   # everything, with branches
git log --oneline <branch>                    # a single branch
git log --oneline develop..feature/fw-analysis  # what is not yet in develop
git log --stat -3                             # last 3 commits with files
git show <hash>                               # contents of a commit
git status                                    # working tree status
git branch -vv                                # local branches and upstreams
```

## Daily work on a feature

```bash
git switch feature/fw-analysis        # switch to the branch
# ...edit files...
git add <files>                       # or: git add -p  (hunk by hunk)
git commit -m "type: description"
```

Suggested commit prefixes: `docs:`, `feat:`, `fix:`, `refactor:`,
`tools:`, `chore:`.

## Creating a new feature

```bash
git switch develop
git switch -c feature/<name> develop
```

## Merging a feature into develop

Before the merge, bring the feature up to date with develop:

```bash
git switch feature/<name>
git merge develop            # resolve conflicts if any
```

Then merge it:

```bash
git switch develop
git merge --no-ff feature/<name>   # --no-ff keeps the merge commit
```

## Publishing to the remote

The push is done by the user (see below). Commands:

```bash
git push -u origin feature/<name>   # first time (sets upstream)
git push                            # later pushes
git push origin develop main        # push several branches
```

## Project rules

- **Only the user modifies the remote.** Claude may make local commits and
  merges, but never `push`, `push --force`, delete remote branches or open
  PRs, unless the user explicitly asks for it.
- Hotone binaries (`firmware/original/`, `*.zip`, `*.bin`, `*.dxe`) and
  temporary files (`work/`) are in `.gitignore` and are not versioned.
- Attribution in commit messages: whatever the environment specifies at
  the time.
