---
name: ship
description: Take a finished code change through the flow this repo requires, from branch to full test suite to pull request to CI. Use whenever a change is ready to commit (main is protected, so you cannot push to it directly). A person reviews and merges.
---

`main` is protected: it takes pull requests only, and two CI checks must pass
(`Test suite (Postgres)` and `Production image builds`). Run the full suite
locally first. It takes about a minute, and saves a failed CI run.

**Stop at an open pull request. Don't merge it or turn on auto-merge:** a person
must read the change first. Commit and push only when the person you work for
has asked for it.

## Steps

`python` means your virtualenv's Python.

```bash
# 1. Branch. Without write access, fork the repo and push to your fork.
git checkout -b <short-kebab-branch>

# 2. Run the full suite, and the other checks CI runs.
python manage.py test --parallel auto
python manage.py makemigrations --check --dry-run
lint-imports
python scripts/build_css.py --check

# 3. Commit. If your tool adds a co-author line, name the tool that was used.
git add <paths> && git commit

# 4. Push, and open the pull request with the template filled in.
git push -u origin <branch>
gh pr create

# 5. Watch CI, then report the result.
gh pr checks <N> --watch
```

If you filter the test output through a pipe, check the exit code of the test
command and not the filter, or a failed run can look like a pass.

After a person has merged it:

```bash
git checkout main && git pull --ff-only && git branch -d <branch>
```

## Conventions

- **Open an issue first** for anything with a story worth keeping: a bug's root
  cause, a design decision, deferred work. Put `Fixes #N` in the pull request.
- **Fill in every section of the template,** including what wasn't tested and
  how AI was used. Leave the "I understand this change" box for the person.
