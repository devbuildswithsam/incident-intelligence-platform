# Git workflow

OpsPilot AI follows a small-team workflow, even with one developer:
**every change reaches `main` through a pull request (PR).**
`main` is protected on GitHub, so a direct push to it is rejected.

## 1. Branches

One branch per Jira story, created from an up-to-date `main`.

| Prefix      | Use for                              | Example                            |
|-------------|--------------------------------------|------------------------------------|
| `feature/`  | New functionality                    | `feature/OPS-4-backend-skeleton`   |
| `fix/`      | Bug fixes                            | `fix/OPS-21-timeline-sort-order`   |
| `chore/`    | Setup, tooling, config, dependencies | `chore/OPS-3-git-workflow`         |
| `docs/`     | Documentation only                   | `docs/OPS-12-readme-quick-start`   |

Format: `<prefix>/OPS-<n>-short-name`, lowercase, words joined by hyphens.

## 2. Commit messages

We use [Conventional Commits](https://www.conventionalcommits.org/) with the
Jira key as the *scope*:

```
<type>(OPS-<n>): <what changed, in the imperative>
```

| Type       | Meaning                                   |
|------------|-------------------------------------------|
| `feat`     | New feature                               |
| `fix`      | Bug fix                                   |
| `chore`    | Tooling, config, setup                    |
| `docs`     | Documentation only                        |
| `test`     | Adding or fixing tests                    |
| `refactor` | Code change that doesn't change behaviour |
| `ci`       | CI pipeline changes                       |

Examples:

```
feat(OPS-4): add health endpoint
fix(OPS-21): sort timeline events by timestamp
docs(OPS-3): add git workflow guide
```

Write the subject as if finishing the sentence *"This commit will…"*:
"add health endpoint", not "added health endpoint".

## 3. The flow for every story

Commands are for PowerShell. Git Bash works the same (you can also chain with `&&` there).

**1. Start from the latest `main`**

```powershell
git switch main
git pull
```

**2. Create the story branch**

```powershell
git switch -c feature/OPS-<n>-short-name
```

Move the Jira story to **In Progress**.

**3. Write code and tests**

Commit in small steps:

```powershell
git add <files>
git commit -m "feat(OPS-<n>): <summary>"
```

**4. Test and lint locally.** Both must pass:

```powershell
cd backend;  uv run pytest; uv run ruff check .
cd frontend; npm test; npm run lint
```

(Only for the parts that exist so far.)

**5. Push the branch**

```powershell
git push -u origin feature/OPS-<n>-short-name
```

**6. Open a PR** titled `OPS-<n>: <summary>`, then fill in the template:

```powershell
gh pr create --title "OPS-<n>: <summary>"
```

**7. Turn on auto-merge.** GitHub squash-merges the PR by itself as soon as
every required check (CI) is green:

```powershell
gh pr merge <pr-number> --auto --squash
```

**8. Watch CI.** If a check fails, nothing merges. Fix the problem on the same
branch and push again, and auto-merge stays armed.

```powershell
gh pr checks <pr-number> --watch
```

**9. Review afterwards.** The PR link and summary go to the project owner, who
can read the diff ("Files changed" tab) at any time and revert if needed. To
stop a merge before it happens: `gh pr merge <pr-number> --disable-auto`.

On merge, all the branch's commits become one commit on `main`, titled after
the PR, and the branch is deleted on GitHub automatically.

**10. Clean up locally**

```powershell
git switch main
git pull
git branch -d feature/OPS-<n>-short-name
```

Move the Jira story to **Done** and add the completion comment.

> **Why squash?** A branch often has messy commits ("wip", "fix typo"). Squashing
> turns the whole story into one clean commit on `main`, so `git log` reads
> like a list of finished stories.

> **`git branch -d` says "not fully merged"?** That's normal after a squash
> merge: Git doesn't recognise the squashed commit as your branch's commits.
> Once the PR shows **Merged** on GitHub, use `git branch -D <branch>` instead.

## 4. What protects `main`

These are set on GitHub (Settings → Branches / General):

- **Pull request required.** No direct pushes, admins included. Required
  approvals: 0, because GitHub doesn't let you approve your own PR. The review
  is the self-review in step 8.
- **Linear history.** No merge commits on `main`.
- **No force-pushes, no deletion** of `main`.
- **Conversations resolved.** Every review comment thread on the PR must be
  marked resolved before merging.
- **Squash merge only**, and the branch is deleted automatically after merge.
- **Required status checks `backend`, `frontend` and `compose`:** all CI jobs
  in `.github/workflows/ci.yml` must pass. The branch must also be up to date
  with `main`.
- **Auto-merge enabled:** a PR with auto-merge on merges itself the moment its
  checks pass.

## 4a. CI (GitHub Actions)

`.github/workflows/ci.yml` runs on every PR and every push to `main`:

| Job       | Steps                                                                      |
|-----------|----------------------------------------------------------------------------|
| `backend` | Postgres service container → install uv → `uv sync --locked` → `ruff check` → `ruff format --check` → `alembic upgrade head` → `pytest` (real-DB tests required via `REQUIRE_DB=1`) |
| `frontend` | Node 22 → `npm ci` → `npm run lint` (oxlint) → `npm run format:check` → `npm test` → `npm run build` |
| `compose` | `cp .env.example .env` → `docker compose up --build --wait` → `/api/health` through nginx must be `ok` and the page must load → `docker compose down -v` |

See runs: the **Actions** tab on GitHub, or `gh run list` / `gh run view <id> --log-failed`.

## 5. Fixing common mistakes

| Problem | Fix |
|---|---|
| Committed on `main` by accident (not pushed) | `git switch -c feature/OPS-<n>-name` (the branch keeps the commit), then `git switch main` and `git reset --hard origin/main` |
| `git push` to `main` rejected | Expected: `main` is protected. Move the work to a branch as above. |
| Typo in the last commit message (not pushed) | `git commit --amend -m "new message"` |
| Branch is behind `main` | `git switch main`, `git pull`, `git switch <branch>`, `git merge main` |
| Need to undo a pushed commit on your branch | `git revert <commit>` (adds a new "undo" commit). Avoid force-pushing. |

## 6. Never commit

- `.env` or any real secret. Only `.env.example` (setting names, no values) is tracked.
- Real company, customer or log data. All sample data is synthetic.
