# Contributing

Thanks for your interest. Code, design, documentation, tests, and feedback are all welcome.

For setup, see [GETTING-STARTED.md](GETTING-STARTED.md). The short version: `python manage.py setup` walks you through the whole bootstrap in a few minutes. Using a coding agent? Point it at [AGENTS.md](AGENTS.md), and read [Using AI Tools](#using-ai-tools).

Found a security problem? Report it privately: see [SECURITY.md](SECURITY.md).

## Where Help Is Needed

### Features

- **Distance-based filtering** — the Address model has lat/lng fields and geocoding works. A "within X miles" filter on the directories would compose with the existing map and the new faceted-counts pattern.
- **Saved/bookmarked profiles and events** — let fans bookmark things they're interested in.
- **Social share links** — simple URL-based share buttons on profiles, events, and products.
- **Image lightbox** — click-to-enlarge for media items and product images.
- **REST API** — Django REST Framework or Django Ninja endpoints for potential mobile/desktop clients.
- **Pagination prefetch on hover** — HTMX's `preload` extension or `hx-trigger="mouseenter once"`. Only worth it if pagination feels slow.

### Design & Frontend

- **Template refinement** — Tailwind templates are functional but could use design polish.
- **Responsive testing** — mobile layouts, touch interactions.
- **Accessibility** — skip navigation links, keyboard navigation, more `aria-live` regions beyond the directory result counts already wired up.
- **More themes in `themes/`** — `default` and `midnight` ship; a high-contrast theme, a print stylesheet, or community-contributed palettes are all welcome additions.

### Testing

- **Pages app tests** — the blog, `SiteBranding`, and Wagtail page rendering; only the `set_wagtail_site` command has its own tests today.
- **Integration tests** — signup-to-published-profile flow, booking request lifecycle, notification delivery.

### Infrastructure

- **Lightweight analytics** — Plausible or Umami integration for privacy-friendly traffic insights.
- **Automated backups** — a management command to replace the manual `pg_dump` cron job described in [DEPLOYMENT.md](DEPLOYMENT.md).
- **Deployment guides for other platforms** — current [DEPLOYMENT.md](DEPLOYMENT.md) covers Docker Compose and Coolify; Railway, Fly.io, and DigitalOcean App Platform recipes would help.

## Submitting Changes

`main` is protected, so every change lands through a pull request.

1. For anything beyond a small fix, open an issue first so the reasoning is recorded.
2. Create a branch and make your change, with tests.
3. Run `lint-imports` and `python manage.py test --parallel auto`. If you touched models, also run `python manage.py makemigrations --check --dry-run`.
4. Open a pull request, with `Fixes #N` if it closes an issue. The test suite (on PostgreSQL) and the production image build must both pass before it can merge.

Keep each pull request to one change. One person reviews them all, and small ones get reviewed sooner.

Some changes get a closer review, so explain them well and keep them separate from other work: sign-in and permissions, payments, uploads, personal data, dependencies, and anything in `.github/` or `docker/`.

## Using AI Tools

AI tools are welcome here, and parts of this project were written with them. The same rules apply to every change, however it was written:

- **A person is responsible for it.** Read all of it before you open the pull request. Be ready to explain it and to answer review questions yourself.
- **Say so.** If an AI tool did much of the work, note it in the pull request. It won't count against you.
- **Say what you tested.** Report what you ran or tried yourself, and what you didn't. An AI tool's claim that something works isn't a test.
- **Talk first about big ideas.** Open an issue before generating a large change. Large pull requests that nobody discussed may be closed without a full review.
- **Check what it brings in.** Don't submit code that you don't have the right to share under this project's license. Make sure that any new package exists, is maintained, and is needed.
- **Protect private information.** Don't paste personal data or secrets from a live hub into an AI tool.

Issues and comments are held to the same standard: please don't post AI output that you haven't checked.

## Dependencies

`requirements.txt` and `requirements-dev.txt` are lock files: they list the exact version and checksum of every package, so each build installs the same thing. Don't edit them by hand.

To add a dependency or change its range, edit `requirements.in` (needed in production) or `requirements-dev.in` (development and tests), then rebuild both files, in this order:

```bash
pip install pip-tools
pip-compile --generate-hashes --strip-extras --allow-unsafe requirements.in
pip-compile --generate-hashes --strip-extras --allow-unsafe requirements-dev.in
```

Other packages keep their locked versions. To update one, add `--upgrade-package <name>` to both commands. Use Python 3.13, the version production runs. A test fails if the files get out of step.

Dependabot proposes updates weekly, and a separate check tries versions we don't use yet. Before raising a cap or a major version, read [DEPENDENCIES.md](DEPENDENCIES.md), and record what you find there.

## Releases

For maintainers. Publishing a GitHub release runs the full test suite and boots the production stack from that tag. If both pass, it publishes an image for x86-64 and ARM servers to the GitHub Container Registry.

1. Make sure `main` passes CI and has been deployed somewhere for a real check.
2. Draft a release on GitHub with a new tag on `main`, such as `v0.2.0`. Before 1.0, raise the middle number for anything that needs action when upgrading, and the last number for fixes.
3. Generate the notes, then write **Before you upgrade** at the top: new or changed settings, commands to run, moved templates, and migrations that are slow or can't be undone. Write "Nothing to do" if that's the case.
4. Publish it, and check that the Release workflow finishes.

For a trial run, use a tag such as `v0.2.0-rc.1` and mark it as a pre-release. It doesn't become `latest`.

After the first release, check that the package is public, or other people can't download it: open it from the repository's Packages list, then Package settings.

## Project Conventions

These aren't obvious from reading the code and save you from style-nit feedback in code review.

- **Apps live in `apps/`.** Each Django app is a subdirectory.
- **Shared models in `apps/core/`** — `PublishableProfile` (abstract base for creator/venue profiles), Notification, Report, BlockedWord, ProfileView, Address.
- **`core` does not import feature apps.** `lint-imports` checks this in CI. The two exceptions in [.importlinter](.importlinter) are deliberate; please don't add more. Code that combines several apps, like the map or sitemap, goes in `apps/hub`.
- **The latest long-term support release of Django and Wagtail**, not the newest release. Please don't use features that need a later version. [DEPENDENCIES.md](DEPENDENCIES.md) says when we move.
- **Function-based views**, not class-based. Match what's there.
- **HTMX partials are prefixed with `_`** (e.g., `_creator_list.html`). Views check `request.htmx` to decide which template to render.
- **Reusable template includes live in `templates/includes/`** — `_follow_button.html`, `_report_button.html`, `_searchable_select.html`, `_multi_select.html`, `_availability_list.html`, `_unpublished_reminder.html`.
- **Notifications** — create in-app ones with `apps.core.models.Notification`. Functions that send them, with any email, live in the `notifications.py` of the app they concern: `apps.events` for bookings and events, `apps.core` for profile review.
- **Image optimization** — `apps.core.image_utils.optimize_image()` auto-resizes uploads in model `save()` methods.
- **Prices in cents** — stored as integers, exposed as dollars via form proxy fields (`price_dollars`, `shipping_dollars`, `bundle_price_dollars`).
- **Seed data is idempotent** — `seed_data` uses `get_or_create` for taxonomy.
- **Tests alongside apps** — each app has a `tests/` directory. The creators, venues, events, and commerce apps have a `helpers.py` of `make_*` factory functions; use those rather than building objects by hand.
- **No JavaScript build step.** HTMX, Alpine.js, and Leaflet are served from `static/vendor/`. To update a vendored library, add the new version's files and licence in a new folder, change the templates that use it, and delete the old folder. Dependabot doesn't watch these. The only custom JS is `static/js/searchable-select.js`.
- **Tailwind is built, and the result is committed.** If you use a class the site didn't use before, it does nothing until you run `python scripts/build_css.py` and commit `static/css/site.css`. While designing, add `--watch` to rebuild on every save. It needs no Node: the first run downloads Tailwind's standalone program. If `site.css` has a merge conflict, run the script again instead of resolving it by hand. Colours and fonts are set in `tailwind/tailwind.config.js`.
- **Default to `--parallel auto`** when running tests. The suite is parallel-safe (1,000+ tests, usually in under a minute).
- **Measure coverage when adding tests.** Project ships a [.coveragerc](.coveragerc) tuned for parallel runs. Workflow: `coverage run manage.py test --parallel auto && coverage combine && coverage report`. Generate browsable HTML with `coverage html` (output goes to `htmlcov/`, gitignored).
- **No debounced search inputs.** `keyup` triggers with a delay misbehave on iOS/Safari. Text search submits explicitly; auto-submit on a `<select>` `change` is fine.
- **Faceted filter helpers** — when adding a new directory-style view, use `apps.core.facets.facet_counts()` and `decorate_options()` to render per-option result counts. See [creators/views.py](apps/creators/views.py) for the canonical pattern.
- **Hardcoded branding is a bug.** Anything user-facing that says "Oil Region" should be a `SiteBranding` field. Wire it through `apps.pages.context_processors`.
- **Audit-trail-friendly model design.** If you add a model where state transitions could be disputed, attach `HistoricalRecords()` and register it with `SimpleHistoryAdmin`.

## License

By contributing, you agree that your contributions will be licensed under the [AGPL-3.0 License](LICENSE).
