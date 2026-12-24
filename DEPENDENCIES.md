# Dependencies

Why packages are held back, what has been tried, and what to do next. Start here before upgrading anything, and add to it when you learn something.

The latest automatic results are in the GitHub issue [labelled `compatibility`](https://github.com/jwincek/oilregionindie.com/issues?q=label%3Acompatibility). How to change a package is in [CONTRIBUTING.md](CONTRIBUTING.md#dependencies).

## How it works

- **Lock files** make every build install the same versions. They change only through a pull request.
- **Dependabot** proposes updates weekly.
- **The compatibility check** runs on Wednesdays and tries versions we don't use yet, in two sets:
  - `allowed`: the newest versions our ranges allow.
  - `next`: the same, with the Django and Wagtail caps lifted.

For each set it runs the tests on PostgreSQL, looks for missing migrations, and boots the production stack. It also lists places where our code uses something a later version removes. It never blocks a pull request.

To run it yourself, with Python 3.13:

```bash
python scripts/check_compatibility.py run next
```

That uses a temporary copy and SQLite, and leaves your files and database alone. Add `--docker` to boot the production stack too.

## Caps

| Package | Cap | Why | Lift it when |
|---|---|---|---|
| Django | `<5.3` | Long-term support, with security fixes until April 2028 | Wagtail's next long-term support release supports a newer Django long-term support release |
| Wagtail | `<7.5` | Long-term support, with security fixes until November 2027 | The next long-term support release is out. Plan the move before November 2027 |
| `sentry-sdk` | `<4` | A major version can change what personal data it sends. Version 3 did | Someone has reviewed `data_collection` in `config/settings.py` against the new version, and `apps/core/tests/test_sentry_settings.py` still passes |

**A passing check is not enough to lift a cap.** It can't judge how long a version will be supported, and it doesn't cover the browser, the CMS editing screens, real email, or real payments.

## Attempts

Newest first. Note the date, the versions, what broke, and what fixed it.

### 2026-12-23: Django 6.1.4 with Wagtail 8.1.1

- **Result:** the site does not start on PostgreSQL. Its startup checks fail with `postgres.E005`, because these versions require `django.contrib.postgres` in `INSTALLED_APPS`. On SQLite everything passed, so trust the PostgreSQL result.
- **Fix:** add `"django.contrib.postgres"` to `INSTALLED_APPS`. In a trial copy, the app's tests then passed on PostgreSQL, and no migrations were needed. They also passed with our current versions, so this can be added before the upgrade. The production stack and the site in a browser have not been tried with it.
- **To do before a later Django:** it deprecates `fail_silently` when sending email, and the `EMAIL_BACKEND` setting, in favor of a new `MAILERS` setting. We use `fail_silently` in several places. The new setting isn't in 5.2, so change this as part of the upgrade, not before.
- **Decision:** stay on the long-term support versions.

### 2026-12: `sentry-sdk` 3

- **Result:** version 3 removed `send_default_pii`, so the site would not start with `SENTRY_DSN` set. It also collects more by default and stops reporting logged errors.
- **Fix:** set `data_collection` explicitly, turn logged errors back on, and add a test that sends a request full of personal data and checks that none of it leaves.
- **Lesson:** CI had never run with Sentry on, so the tests passed while production would have failed.
