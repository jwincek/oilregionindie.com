# Deployment Guide

**Deploying for the first time?** Follow [DEPLOYMENT-CHECKLIST.md](DEPLOYMENT-CHECKLIST.md) and use this guide for the details.

This guide covers deploying the Oil Region Creative Hub to production using Docker Compose — either behind [Coolify](https://coolify.io) (§3b) or on a plain server.

Production always uses **`docker-compose.prod.yml`**. The bare `docker-compose.yml` is the development file — it bind-mounts source, runs gunicorn with `--reload`, and publishes Postgres/Redis to the host — and must never run on a server.

## Prerequisites

- A server with Docker and Docker Compose installed (or a Coolify instance)
- A domain name pointing to the server (e.g., `oilregionindie.com`)
- SSL certificate (automatic with Coolify, and with Caddy on a plain server)
- A Modoboa mail server (or other SMTP provider) for transactional email
- A Stripe account with Connect enabled for commerce features
- (Optional) Cloudflare account for Turnstile bot protection

## 1. Prepare the Server

Clone the repository:

```bash
git clone https://github.com/jwincek/oilregionindie.com.git
cd oilregionindie.com
```

## 2. Configure Environment

Create `.env` in the repository with these settings. On Coolify, enter them as environment variables instead (§3b).

```bash
DJANGO_SECRET_KEY=<run: openssl rand -hex 32>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=oilregionindie.com,www.oilregionindie.com
WAGTAILADMIN_BASE_URL=https://oilregionindie.com
SOFT_LAUNCH=True
HIDE_FROM_SEARCH=True

POSTGRES_PASSWORD=<run: openssl rand -hex 24>
DATABASE_URL=postgres://oilregion:<the same password>@db:5432/oilregion
REDIS_URL=redis://redis:6379/0

EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=mail.oilregionindie.com
EMAIL_PORT=587
EMAIL_HOST_USER=noreply@oilregionindie.com
EMAIL_HOST_PASSWORD=<mailbox password>
EMAIL_USE_TLS=True
DEFAULT_FROM_EMAIL=noreply@oilregionindie.com
SERVER_EMAIL=errors@oilregionindie.com
DJANGO_ADMINS=<Name>:<address>

FEATURE_COMMERCE=False
FEATURE_COMMUNITY=True
```

Turn `FEATURE_COMMERCE` on once all three Stripe values are set.

Avoid `$` in any value: Docker Compose treats it as the start of a variable name and silently changes the value.

`manage.py setup`, the interactive wizard, is for development. The production stack can't start without a complete `.env`, so the wizard can't create one there.

The rest of this section explains the settings, including the optional ones.

### Required Settings

```bash
DJANGO_SECRET_KEY=<run: openssl rand -hex 32>
DJANGO_DEBUG=False
DJANGO_ALLOWED_HOSTS=oilregionindie.com,www.oilregionindie.com
SOFT_LAUNCH=True  # Set to False when ready to remove demo badges/banner
HIDE_FROM_SEARCH=True  # Set to False at launch, or search engines won't list the site

# Feature toggles — disable optional surfaces if you don't need them.
# Apps stay installed (migrations preserved); these only gate URL routing
# and template rendering.
FEATURE_COMMERCE=True
FEATURE_COMMUNITY=True
```

### Database

The compose stack includes PostgreSQL. Set a strong password in `.env` — both variables, with matching passwords (`POSTGRES_PASSWORD` is what the compose file feeds the db container; `DATABASE_URL` is what Django connects with):

```bash
POSTGRES_PASSWORD=<strong-password>
DATABASE_URL=postgres://oilregion:<strong-password>@db:5432/oilregion
```

### Redis

```bash
REDIS_URL=redis://redis:6379/0
```

### Email (Modoboa)

Create these mailboxes in your Modoboa admin:
- `noreply@oilregionindie.com` — transactional emails (verification, notifications, digests)
- `errors@oilregionindie.com` — server error notifications
- `feedback@oilregionindie.com` — user feedback (referenced in help and feedback pages)

```bash
EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend
EMAIL_HOST=mail.oilregionindie.com
EMAIL_PORT=587
EMAIL_HOST_USER=noreply@oilregionindie.com
EMAIL_HOST_PASSWORD=<modoboa-password>
EMAIL_USE_TLS=True
DEFAULT_FROM_EMAIL=noreply@oilregionindie.com
SERVER_EMAIL=errors@oilregionindie.com
```

### Admin Notifications

```bash
DJANGO_ADMINS=Jerome:jerome@oilregionindie.com
```

This receives profile submission notifications, report alerts, and Django error emails.

### Stripe Connect

Create a **separate** Stripe account for the platform (not your personal account):

1. Sign up at [stripe.com](https://stripe.com) using `stripe@oilregionindie.com`
2. Register as a sole proprietorship under your name
3. Enable Connect at [dashboard.stripe.com/connect/overview](https://dashboard.stripe.com/connect/overview)
4. Get your API keys from [dashboard.stripe.com/apikeys](https://dashboard.stripe.com/apikeys)

```bash
STRIPE_PUBLIC_KEY=pk_live_...
STRIPE_SECRET_KEY=sk_live_...
STRIPE_WEBHOOK_SECRET=whsec_...
STRIPE_PLATFORM_FEE_PERCENT=0  # Set your platform fee (e.g., 5 for 5%)
```

Set up the webhook at `https://oilregionindie.com/shop/webhooks/stripe/` for events:
- `checkout.session.completed`
- `checkout.session.async_payment_succeeded`
- `checkout.session.async_payment_failed`
- `payment_intent.payment_failed`
- `charge.refunded` — marks the order refunded, revokes digital download access, and tells the seller
- `charge.dispute.created` — tells the admins and the seller that a buyer went to their bank
- `charge.dispute.closed` — treats a lost dispute as a refund, and tells the seller how it ended

**Stripe's processing fees come out of your balance**, not the seller's share. With `STRIPE_PLATFORM_FEE_PERCENT=0`, each sale costs you that fee. The platform fee is a whole-number percentage of the product price, without shipping, so check that it covers Stripe's fee on small sales too.

**You issue the refunds, not the sellers.** Your Stripe account takes each payment and passes it on, so sellers can't refund it themselves. When you refund a payment in the Stripe dashboard, choose to reverse the transfer too. Otherwise the seller keeps the money and the refund comes out of your balance.

**Disputes also come out of your balance**, including Stripe's fee. Only you can answer one, so watch for Stripe's emails. If you lose, or accept the dispute, reverse the transfer to get the seller's share back.

### Cloudflare Turnstile

1. Create a Turnstile widget at [dash.cloudflare.com/turnstile](https://dash.cloudflare.com/turnstile)
2. Choose "Managed" mode

```bash
TURNSTILE_SITE_KEY=0x4AAAAAAA...
TURNSTILE_SECRET_KEY=0x4AAAAAAA...
```

Leave blank to disable (signup works without it, just unprotected from bots).

### Wagtail

```bash
WAGTAIL_SITE_NAME=Oil Region Creative Hub
WAGTAILADMIN_BASE_URL=https://oilregionindie.com
```

`WAGTAILADMIN_BASE_URL` is the site's public address. Links in emails are built from it, so include `https://`.

## 3. TLS / Reverse Proxy

Production uses `docker/nginx.prod.conf`, which serves static/media and passes the upstream proxy's `X-Forwarded-Proto` / `X-Forwarded-For` headers through to Django (falling back to its own values when reached directly). Django trusts that header for HTTPS detection (`SECURE_PROXY_SSL_HEADER` in settings), so whatever terminates TLS must set it.

- **Behind Coolify** (or any TLS-terminating proxy): nothing to configure here — skip to §3b.
- **Plain server**: run [Caddy](https://caddyserver.com/docs/install) on the same machine. It gets and renews certificates by itself and sets both headers. Put this in `/etc/caddy/Caddyfile`:

  ```
  oilregionindie.com, www.oilregionindie.com {
      reverse_proxy 127.0.0.1:8080
  }
  ```

  Start the stack with `docker-compose.server.yml` as well (§4). It publishes nginx on `127.0.0.1:8080`, where only Caddy can reach it. Set `HUB_PORT` in `.env` to use another port, and change the Caddyfile to match.

If you use Cloudflare for DNS, set the record to "DNS only". With its proxy on, the sign-in lockout may see Cloudflare's address instead of the visitor's.

### A Shared Password for Private Testing

`SOFT_LAUNCH` only adds a banner. To let in only the people you invite, have Caddy ask for one shared password before anyone reaches the site. This needs Caddy 2.8 or later.

1. Make a long password, then run `caddy hash-password` and type it in. It prints a hash.
2. Add the hash to `/etc/caddy/Caddyfile`, and run `sudo systemctl reload caddy`:

   ```
   oilregionindie.com, www.oilregionindie.com {
       basic_auth {
           testers <the hash>
       }
       reverse_proxy 127.0.0.1:8080
   }
   ```

3. Send testers the name `testers` and the password. They still sign up for their own accounts.
4. Check it from your own computer: `python3 scripts/check_site.py DOMAIN --login testers`

While it's on, calendar subscriptions, link previews and **Get the App** may not work, Stripe can't report payments, and an outside uptime monitor needs the password. Links in emails ask for it again in a new browser.

To open the site, remove the `basic_auth` block and reload Caddy. This isn't covered for Coolify: check its docs for a way to put a password in front of a Docker Compose application.

### Search Engines

`HIDE_FROM_SEARCH=True` asks search engines not to list any page. Use it while anyone with the link may visit. It isn't protection: visitors can still get in, badly behaved bots ignore it, and it doesn't cover uploaded image files opened directly. **Set it to `False` at launch.** Pages can then take days or weeks to appear in searches.

## 3b. Deploying with Coolify

`docker-compose.prod.yml` works as a Coolify Docker Compose application:

1. Create an application from this Git repository with the **Docker Compose** build pack, and set the compose location to `/docker-compose.prod.yml`. Turn on **Preserve Repository During Deployment**: nginx reads its config from a file in the repository, which may otherwise be missing on the server.
2. Set the domain on the **nginx** service (port 80). Coolify's proxy terminates TLS and forwards the `X-Forwarded-*` headers. Don't add `docker-compose.server.yml` here.
3. Define environment variables in the Coolify UI (it writes them to the `.env` the compose file references). The container filesystem is ephemeral, so an `.env` written inside a container is lost on redeploy.
4. `POSTGRES_PASSWORD` must match the password inside `DATABASE_URL` (see §2).
5. Coolify's scheduled-backup UI covers databases it manages as standalone resources — **not** the Postgres inside this compose stack. Keep the nightly job from the Backups section, or split the database out into a Coolify-managed Postgres and point `DATABASE_URL` at it.

Deploys trigger on git push (webhook) or the Deploy button. Every deploy re-runs the startup gate described in §4.

## 4. Build and Start

On a plain server:

```bash
docker compose -f docker-compose.prod.yml -f docker-compose.server.yml up -d --build
```

Use both files every time you run `up`. Without the second one, nginx is recreated with no published port and the site goes offline. On Coolify, press Deploy.

On every start the web container runs `check --deploy` → `migrate --noinput` → `collectstatic --noinput` before gunicorn. A misconfigured `.env` aborts the boot with a named check error (§5b) instead of starting a broken site.

This starts:
- **web** — Gunicorn app server (3 workers)
- **db** — PostgreSQL 16
- **redis** — Redis 7
- **worker** — Django Q2 task queue
- **nginx** — Reverse proxy serving static/media

## 5. Initialize the Database

Migrations and collectstatic run automatically at every container start. Run the rest once, in this order. On Coolify, use the `web` container's terminal and start each command at `python`.

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
docker compose -f docker-compose.prod.yml exec web python manage.py seed_data --pages    # taxonomy + CMS pages, no sample profiles
docker compose -f docker-compose.prod.yml exec web python manage.py setup_schedules      # recurring jobs (§8)

# Tell Wagtail the site's address (reads WAGTAILADMIN_BASE_URL; starts as localhost)
docker compose -f docker-compose.prod.yml exec web python manage.py set_wagtail_site

# Build the search index
docker compose -f docker-compose.prod.yml exec web python manage.py update_index
```

## 5b. Pre-Deploy Checklist

The deploy-time invariant checks run automatically at every container start and abort the boot on errors. To run them by hand:

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py check --deploy
```

| ID | Error |
|----|-------|
| `oilregion.E001` | `DJANGO_SECRET_KEY` is unset or the example placeholder |
| `oilregion.E002` | `DJANGO_ALLOWED_HOSTS` is still the dev default |
| `oilregion.E003` | `EMAIL_BACKEND` is the file-based dev backend |
| `oilregion.E004` | `FEATURE_COMMERCE=True` but Stripe keys are blank |
| `oilregion.E009` | Stripe API keys are set but `STRIPE_WEBHOOK_SECRET` is not — checkouts would succeed at Stripe while orders never get marked paid |
| `oilregion.E010` | The database is SQLite — `DATABASE_URL` is unset or misspelled; in Docker that data is wiped on every redeploy |
| `oilregion.W005` / `W006` | Stripe keys are in test mode (`sk_test_*` / `pk_test_*`) — intentional during soft launch |
| `oilregion.W007` | Cloudflare Turnstile not configured — signups unprotected from bots |
| `oilregion.W008` | `SENTRY_DSN` not set — errors only surface in logs |
| `oilregion.W011` | `WAGTAILADMIN_BASE_URL` is still localhost or has no `https://` — links in emails, including buyers' download links, won't work |

Errors block startup; warnings are advisory. Fix the setting named in the error, then start the stack again.

## 6. Geocode Addresses

After venues start registering with addresses:

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py geocode_addresses
```

This uses OpenStreetMap's Nominatim API (free, rate-limited to 1 request/second).

## 7. Verify

From your own computer, run `python3 scripts/check_site.py oilregionindie.com`. It checks a deployed site from the outside and changes nothing. Then check by hand:

- Visit `https://oilregionindie.com` — you should see the home page
- Visit `https://oilregionindie.com/cms/` — Wagtail admin
- Visit `https://oilregionindie.com/dashboard/` — admin dashboard
- Test signup flow — check that verification email arrives via Modoboa
- Test the Stripe webhook — use Stripe CLI: `stripe listen --forward-to localhost:8000/shop/webhooks/stripe/`

## 8. Ongoing Operations

### Security defaults already in place

- **Brute-force lockout** via django-axes. 5 failed logins from a `(username, ip)` pair trigger a 30-minute cooloff. Override with `AXES_FAILURE_LIMIT` / `AXES_COOLOFF_TIME` in `config/settings.py` if 5/30 doesn't suit you. Cleared on successful login. Successful sign-ins aren't recorded. It covers the admin login too; to unlock someone early, run `python manage.py axes_reset_username <username>` with the username in lowercase.
- **Audit trails** via django-simple-history on UserProfile, Report, CreatorProfile, VenueProfile, BookingRequest. Every save records who-changed-what; admins can browse history and revert via the "History" button on each admin change form.

### Branding and theming

Site name, tagline, footer copy, contact email, source-repo URL, logo, OG image, and the active theme all live on the `SiteBranding` Wagtail snippet. Edit at `/cms/` → Settings → Site branding. Theme switches take effect on the next request — no restart.

To ship a custom theme: add `themes/<your-theme>/theme.json` (metadata) and `themes/<your-theme>/theme.css` (CSS variable overrides). Optional `themes/<your-theme>/templates/` overrides specific Django templates. See [themes/midnight/theme.css](themes/midnight/theme.css) for the minimum CSS variable list.

### Backups

Back up the database and uploads together. This is safe while the site is running:

```bash
bash docker/backup.sh /backups
```

Run it every night. Add this with `crontab -e`; `KEEP_DAYS` deletes this script's own files once they are older than that:

```cron
0 3 * * * cd /path/to/oilregionindie.com && KEEP_DAYS=30 bash docker/backup.sh /backups
```

**Check that a backup works** before you rely on it, and now and then after that. This loads it into a spare database, shows what it contains, and deletes the spare. The site isn't touched:

```bash
bash docker/restore.sh --check /backups/hub-db-20270104-030000.sql.gz
```

**To restore,** the site must be running, so on a new server follow the deployment steps first. Then:

```bash
bash docker/restore.sh /backups/hub-db-20270104-030000.sql.gz /backups/hub-media-20270104-030000.tar.gz
```

It asks before replacing anything, and refuses a damaged backup. The site is down for under a minute while it restarts. The database it replaced is kept as `oilregion_before_restore` until the next restore. A backup from an older version is migrated automatically; don't restore one from a newer version.

Don't load a backup with `psql` straight into a running site's database. Its tables already exist, so most of the backup is skipped, yet the command reports success.

The scripts find the containers by their Compose project name, which is the folder name unless you chose another. On Coolify, or with more than one hub, set it: `docker compose ls` shows the names.

```bash
COMPOSE_PROJECT_NAME=<name> bash docker/backup.sh /backups
```

Keep encrypted copies off the server: they contain people's personal data. Back up `.env` separately, because it isn't included.

### Updates

```bash
git pull
docker compose -f docker-compose.prod.yml -f docker-compose.server.yml up -d --build
docker compose -f docker-compose.prod.yml restart nginx    # it keeps its old config otherwise
docker compose -f docker-compose.prod.yml exec web python manage.py setup_schedules
docker compose -f docker-compose.prod.yml exec web python manage.py update_index
```

`check --deploy`, `migrate`, and `collectstatic` all run automatically during startup — an upgrade that introduces a new invariant your `.env` doesn't satisfy aborts the boot with a named check error rather than starting half-configured.

### Releases

Each [release](https://github.com/jwincek/oilregionindie.com/releases) has a version number, notes, and a ready-made image, so your server doesn't have to build one. **Read "Before you upgrade" in the notes first,** and back up.

On a plain server, with Docker Compose 2.24 or later, set the version in `.env` without the `v`:

```bash
HUB_VERSION=0.1.0
```

Then check out the matching tag, which has the compose and nginx files for that version, and start it:

```bash
git fetch --tags
git checkout v0.1.0
docker compose -f docker-compose.prod.yml -f docker-compose.server.yml -f docker-compose.release.yml up -d
docker compose -f docker-compose.prod.yml restart nginx
```

Finish with `setup_schedules` and `update_index` as in [Updates](#updates). From then on, include all three files every time you run `up`.

To go back to an earlier version, use its tag and number instead. If the newer version changed the database, restore the backup you took before upgrading too: database changes aren't undone automatically.

On Coolify, which uses a single compose file, deploy the release's commit and let it build. The locked dependencies make that build match the release.

If you changed the code or added a theme, keep building your own image. Publishing a release in a fork publishes an image under the fork's name: set `HUB_IMAGE` to use it.

### Monitoring

- Check logs: `docker compose -f docker-compose.prod.yml logs -f web`
- Check worker: `docker compose -f docker-compose.prod.yml logs -f worker`
- Each service keeps at most 50 MB of logs (five 10 MB files), set in `docker-compose.prod.yml`. Older lines are dropped.
- Dashboard: `https://oilregionindie.com/dashboard/` (pending reviews, reports, metrics)

### Scheduled Tasks

The Django Q worker handles:
- **Weekly email digests** — Monday, summarizing activity from followed profiles
- **Daily booking expiration** — expires pending requests older than 30 days
- **Daily verification reminders** — reminds users who haven't verified after 24 hours
- **Daily geocoding** — places new addresses on the map
- **Daily data retention** — removes old change history, notifications, closed reports, and failed sign-ins

Verify tasks are running:

```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from django_q.models import Schedule; print(Schedule.objects.values_list('name', 'next_run'))"
```

### Feedback from Testers

While `SOFT_LAUNCH` is on, every page has a **Give feedback** button. It records the page, browser, window size, and `HUB_VERSION` along with the message. Set `FEEDBACK_BUTTON=False` to hide it, or `FEEDBACK_BUTTON=True` to keep it after soft launch.

- **Read and sort it** in Django admin under **Core → Feedback**. You can filter by status, kind, tag, and version. New messages also appear on `/dashboard/` and go to `DJANGO_ADMINS` by email.
- **Change the tags** under **Core → Feedback tags**. Turn off "Show on form" for tags only admins should use.
- **Set `HUB_VERSION` on Coolify too**, so you can tell which release each message is about.

Feedback can contain personal details, so leave those out if you copy it to a public issue. Closed feedback is deleted after `RESOLVED_REPORT_RETENTION_DAYS` (365 by default).

### Removal Requests

Anyone can ask for something to be removed at `/removal/`, without an account. Requests appear in Django admin under **Core → Reports** as "Removal request", and `DJANGO_ADMINS` get an email that links to them. This is general information, not legal advice.

**Intimate images are urgent.** The US Take It Down Act gives covered sites 48 hours from a valid request, so more than one person should get these emails.

1. Open the request and find the content. Signed-in members can also report these with the ordinary Report button, so read those promptly too.
2. Copy the image's address, then delete the image or post in Django admin. **Hiding it or suspending the account isn't enough:** the file still opens at its own address.
3. Open the address you copied in a private window. It should no longer work. If it does, something else uses the same file, such as a duplicated event: remove it there too. Also look for identical copies that were uploaded separately. If you have a CDN in front of the site, clear its copy.
4. Reply to the person, write down what you did in the report's notes, and mark it **Action taken**.

**If the content may be a crime,** such as sexual content involving anyone who may be under 18, don't delete it. Follow the next section instead.

**Copyright:** after a valid notice, remove the material, tell the member who posted it, and keep count: the Terms say repeat infringers lose their accounts.

### Illegal Content and Police Requests

This is general information about US law, not legal advice. Find a lawyer you can call before you need one.

**If someone is in danger now, call 911 first.**

#### Apparent child sexual exploitation

This means sexual content involving anyone who may be under 18, trafficking of a child, or an adult trying to get a child to do something sexual. Once you know about it, [federal law](https://uscode.house.gov/us/usc/t18/s2258A/) requires a report as soon as reasonably possible, and the evidence must be kept for a year after that.

1. **Don't download, screenshot, or forward it,** even to another admin. Look no more than you have to.
2. **Put the account on hold:** in Django admin, **Core → Legal holds → Add**. This hides what they posted, and stops them signing in or deleting anything. In the reason, don't describe the content.
3. **Report it** to [NCMEC's CyberTipline](https://report.cybertip.org/). Include the page and file addresses, the username, and the email address. Add the report number to the hold.
4. **Take each file off the public site** without deleting it. Hiding a page isn't enough: a file still opens at its own address. This moves it to private storage, and you don't need to open it:
   ```bash
   docker compose -f docker-compose.prod.yml exec web python manage.py secure_file <the file's address>
   ```
5. **Check that the address no longer works.** If you have a CDN in front of the site, clear its copy.
6. **Keep the evidence secure.** Let as few people as possible use the server and its backups. Backups made before step 4 still contain the file, so ask your lawyer what to do with them.
7. **Don't tell the member why,** and don't investigate by yourself.

#### Other serious crimes

Put the account on hold if what's in it could be evidence. Then take the content down, and report it to the police if someone could be hurt. For threats, scams, and stolen goods, the [FBI's IC3](https://www.ic3.gov/) also takes reports.

#### When the police or a lawyer contact you

1. **Check that they're real.** Find the agency's phone number yourself and call it. Fake police requests are common.
2. **Keep the data.** A request to preserve it is binding even before there's a court order, [for 90 days at a time](https://uscode.house.gov/us/usc/t18/s2703/). If you've been asked not to alert the member, don't use a legal hold, because they will notice that they can't sign in. Make a backup and store it somewhere safe instead (see [Backups](#backups)).
3. **Call your lawyer before you hand anything over.** [Federal law](https://uscode.house.gov/us/usc/t18/s2702/) limits sharing people's private messages without a warrant or other legal process. There's an exception for emergencies where someone could be killed or seriously hurt.
4. **Give only what was asked for,** and write down what you gave, to whom, and when.

#### What a hold does

- The account is suspended, and can't be restored or deleted until the hold is released. Managers can't edit its pages.
- The daily clean-up of old edit history, notifications, feedback, and reports stops for the whole site.
- It doesn't undo earlier changes, or stop other people deleting things of their own, such as a booking they sent. An admin can still delete single items, so don't. For a full copy from that moment, make a backup too.
- From the review date (a year ahead unless you change it), the admins get a weekly email. To release the hold, delete it. The account stays suspended until you lift that as well.
- Files moved by `secure_file` stay under `commerce/downloads/legal-hold/`, in the paid files storage, until someone deletes them there. **Core → Moderation events** lists them, with a fingerprint (SHA-256) that shows they haven't changed.

### Turning Off Soft Launch

When you're ready to remove the demo banner and badges:

1. Set `SOFT_LAUNCH=False` and `HIDE_FROM_SEARCH=False` in `.env`
2. Apply it: `docker compose -f docker-compose.prod.yml -f docker-compose.server.yml up -d` (on Coolify: redeploy)
3. Optionally delete seed data profiles from Django admin (real profiles will have replaced them)

## 9. Running More Than One Hub

Each hub is a complete, separate copy of this site: its own domain, database, uploads, accounts, and admin. Hubs don't share users or content.

There are two ways to run several on one server:

- **A separate stack per hub (recommended).** Each hub gets its own Postgres and Redis containers from `docker-compose.prod.yml`, so nothing can collide.
- **Shared Postgres and Redis servers.** Uses less memory, but you have to keep the hubs apart yourself. See [Sharing Postgres and Redis](#sharing-postgres-and-redis).

### Settings every hub needs of its own

| Setting | Why |
|---|---|
| `DJANGO_SECRET_KEY` | Signs logins, download links, and background tasks. Never copy it from another hub. |
| `DJANGO_ALLOWED_HOSTS`, `WAGTAILADMIN_BASE_URL` | The hub's own domain. Links in emails use the second one. |
| `POSTGRES_PASSWORD`, `DATABASE_URL` | The hub's own database. Two hubs must never use the same one. |
| `Q_CLUSTER_NAME` | Names the hub's background task queue. Use a short name, such as `riverhub`. |
| `STRIPE_WEBHOOK_SECRET` | Each hub needs its own webhook endpoint in Stripe, and each endpoint has its own secret. |
| `AWS_STORAGE_BUCKET_NAME`, `AWS_PRIVATE_BUCKET_NAME` | Its own buckets, if you use object storage. |
| `DEFAULT_FROM_EMAIL`, `SERVER_EMAIL`, `DJANGO_ADMINS` | Who its email comes from, and who gets its alerts. |
| `TIME_ZONE` | Defaults to `America/New_York`. |
| `TURNSTILE_SITE_KEY`, `TURNSTILE_SECRET_KEY` | Its own widget, or add the new domain to an existing one. |
| `SENTRY_DSN` | A separate project keeps each hub's errors apart. |

### A separate stack per hub

**On Coolify,** create a new Docker Compose resource for each hub, as in §3b, with its own domain and environment variables. Leave **Connect To Predefined Network** off: every hub has services called `web`, `db`, and `redis`, and on a shared network those names could reach the wrong hub.

**On a plain server:**

1. Clone the repository into a new directory for the second hub.
2. Give the new hub a project name in its `.env`. Compose uses it to name containers and volumes, and defaults to the directory name, so two clones in directories with the same name would share one database volume:

   ```bash
   COMPOSE_PROJECT_NAME=riverhub
   ```

   Don't add or change this on a hub that is already running. It would start with new, empty volumes. The old data would still exist under the old name.
3. Only one container can use port 80. Give each hub its own `HUB_PORT` in `.env`, such as `8081`, and add a block to the Caddyfile that sends its domain to that port (see §3).

### Setting up the new hub

Follow §2 to §7 as for the first hub. These steps give it its own identity:

```bash
# Tell Wagtail the hub's address (reads WAGTAILADMIN_BASE_URL)
docker compose -f docker-compose.prod.yml exec web python manage.py set_wagtail_site

# Create its scheduled jobs. They are stored in each hub's own database.
docker compose -f docker-compose.prod.yml exec web python manage.py setup_schedules
```

Then set its name, tagline, contact email, logo, and theme in `/cms/` → Settings → Site branding.

Back up each hub's database and uploads separately (§8).

### Sharing Postgres and Redis

**Postgres:** one server is fine, with a separate database and user for each hub:

```sql
CREATE ROLE riverhub LOGIN PASSWORD '<strong-password>';
CREATE DATABASE riverhub OWNER riverhub;
REVOKE CONNECT ON DATABASE riverhub FROM PUBLIC;
```

```bash
DATABASE_URL=postgres://riverhub:<strong-password>@<postgres-host>:5432/riverhub
```

**Redis:** give each hub its own database number, the digit at the end of the URL, **and** its own `Q_CLUSTER_NAME`:

```bash
# First hub
REDIS_URL=redis://<redis-host>:6379/0
Q_CLUSTER_NAME=oilregion

# Second hub
REDIS_URL=redis://<redis-host>:6379/1
Q_CLUSTER_NAME=riverhub
```

If two hubs use the same number:

- **With the same `Q_CLUSTER_NAME`,** each hub's worker takes the other's background tasks. It can't read them, because the secret keys differ, so they are lost.
- **Even with different names,** they share a cache. Wagtail keeps each site's address there, so one hub can produce links to the other. Clearing the cache also signs everyone out of both hubs.

Redis has 16 numbers (0 to 15) by default.

`docker-compose.prod.yml` still starts its own `db` and `redis` containers, and still needs `POSTGRES_PASSWORD`, even when the URLs point elsewhere. They sit unused.

## Troubleshooting

**nginx won't start on Coolify:** If its log says the config is a directory, the file was missing when the container was created and Docker made an empty directory in its place. Turn on **Preserve Repository During Deployment**, delete that directory on the server, and redeploy.

**Emails not sending:** Check Modoboa logs and verify EMAIL_HOST_PASSWORD is correct. Test with:
```bash
docker compose -f docker-compose.prod.yml exec web python manage.py shell -c "from django.core.mail import send_mail; send_mail('Test', 'Body', None, ['your@email.com'])"
```

**Stripe webhook errors:** Verify STRIPE_WEBHOOK_SECRET matches the webhook endpoint in your Stripe dashboard. Check logs for signature verification failures.

**Search not returning results:** Rebuild the index: `docker compose -f docker-compose.prod.yml exec web python manage.py update_index`. Full-text search with relevance ranking requires PostgreSQL — SQLite uses basic fallback.

**Static files not loading:** Run `docker compose -f docker-compose.prod.yml exec web python manage.py collectstatic --noinput` and verify nginx is serving from `/app/staticfiles/`.

**Worker not processing tasks:** Check `docker compose -f docker-compose.prod.yml logs worker`. Ensure Redis is running: `docker compose -f docker-compose.prod.yml exec redis redis-cli ping`.
