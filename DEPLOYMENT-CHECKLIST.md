# Deployment Checklist

Work through this for a first deploy. [DEPLOYMENT.md](DEPLOYMENT.md) explains each step in more detail. Replace `DOMAIN` with your site's address.

1. [Before you start](#1-before-you-start)
2. Install: [plain server](#2a-plain-server) or [Coolify](#2b-coolify)
3. [Check it works](#3-check-it-works)
4. [After a stable week](#4-after-a-stable-week)
5. [Every later update](#5-every-later-update)

## 1. Before you start

**Accounts and server**

- [ ] Two-factor sign-in is on for your Git host, domain registrar, and hosting provider.
- [ ] SSH accepts keys only, not passwords. Keep a second session open while you change this. Turn off root login too, unless you use Coolify, which may connect as root: check its docs first.
- [ ] The firewall allows only SSH, 80, and 443. Use your hosting provider's firewall if it has one, because Docker's published ports can bypass `ufw`.
- [ ] Automatic security updates are on (`unattended-upgrades` on Debian and Ubuntu). Some need a reboot.
- [ ] The server can make outgoing HTTPS requests to `geocoding.geo.census.gov` and `nominatim.openstreetmap.org`, which place addresses on the map.

**Domain and email**

- [ ] `DOMAIN` points at the server. If the domain already has a website, this replaces it, so consider a subdomain. Leave the mail records alone.
- [ ] If you use Cloudflare for DNS, the record is set to "DNS only". Otherwise the sign-in lockout may see Cloudflare's address instead of the visitor's.
- [ ] The sending mailboxes exist, and SPF, DKIM, and reverse DNS pass. Nobody can sign up without the verification email.

**Settings**

- [ ] You have filled in the settings in [DEPLOYMENT.md §2](DEPLOYMENT.md#2-configure-environment).

## 2a. Plain server

- [ ] Install Docker, Docker Compose, and [Caddy](https://caddyserver.com/docs/install).
- [ ] Get the code and create `.env` with your settings:

  ```bash
  git clone https://github.com/jwincek/oilregionindie.com.git
  cd oilregionindie.com
  nano .env
  chmod 600 .env
  ```

- [ ] Put this in `/etc/caddy/Caddyfile`, then run `sudo systemctl reload caddy`:

  ```
  DOMAIN {
      reverse_proxy 127.0.0.1:8080
  }
  ```

- [ ] For private testing, [add a shared password](DEPLOYMENT.md#a-shared-password-for-private-testing) to that file. Without one, anyone who finds the address can sign up.
- [ ] Start the site, and check that all five services are running:

  ```bash
  docker compose -f docker-compose.prod.yml -f docker-compose.server.yml up -d --build
  docker compose -f docker-compose.prod.yml ps
  ```

- [ ] Run the first-time setup, in this order:

  ```bash
  docker compose -f docker-compose.prod.yml exec web python manage.py createsuperuser
  docker compose -f docker-compose.prod.yml exec web python manage.py seed_data --pages
  docker compose -f docker-compose.prod.yml exec web python manage.py set_wagtail_site
  docker compose -f docker-compose.prod.yml exec web python manage.py setup_schedules
  docker compose -f docker-compose.prod.yml exec web python manage.py update_index
  ```

- [ ] Add the nightly backup job from [DEPLOYMENT.md §8](DEPLOYMENT.md#backups).

## 2b. Coolify

- [ ] Coolify's own dashboard uses HTTPS and two-factor sign-in, and its setup port is closed to the public. Anyone who gets in controls the whole server.
- [ ] Create an **application from the Git repository** with the **Docker Compose** build pack. Don't paste the compose file in: that has no link to Git.
- [ ] Branch: `main`. Docker Compose location: `/docker-compose.prod.yml`.
- [ ] Turn on **Preserve Repository During Deployment**, so nginx can find its config file.
- [ ] Add your settings as environment variables.
- [ ] Set the domain `https://DOMAIN` on the **nginx** service only. Leave **Connect To Predefined Network** off.
- [ ] Deploy, and check that all five services are running. If nginx fails, see [Troubleshooting](DEPLOYMENT.md#troubleshooting).
- [ ] In the **web** container's terminal, run the first-time setup, in this order:

  ```bash
  python manage.py createsuperuser
  python manage.py seed_data --pages
  python manage.py set_wagtail_site
  python manage.py setup_schedules
  python manage.py update_index
  ```

- [ ] Set up nightly backups on the server itself. Coolify's backup screen doesn't cover this database. See [DEPLOYMENT.md §8](DEPLOYMENT.md#backups).

## 3. Check it works

- [ ] In the `web` container, make two test files, one public and one that must be blocked:

  ```bash
  mkdir -p media/commerce/downloads
  echo test | tee media/check-site.txt > media/commerce/downloads/check-site.txt
  ```

- [ ] From your own computer, in a copy of this repository, run the check. It needs only Python 3.9 or later:

  ```bash
  python3 scripts/check_site.py DOMAIN
  ```

  With a shared password, add `--login testers`. It tests HTTPS, the main pages, icons and scripts, debug mode, the public address, paid-file blocking, and open ports. Nothing should say `FAIL`, and `SKIP` means it couldn't tell. After changing a setting, run the start command again, or redeploy: restarting alone doesn't pick it up.
- [ ] Delete both test files: `rm media/check-site.txt media/commerce/downloads/check-site.txt`
- [ ] You can sign in at `/cms/`.
- [ ] The Terms and Privacy Policy describe **your** hub. Fill in every `[FILL IN` at `/cms/`, change the state if you aren't in Pennsylvania, and have a lawyer read both before you open to the public. The check above warns about blanks that are left.
- [ ] If members can post music or images, register a copyright agent at [copyright.gov](https://www.copyright.gov/dmca-directory/), and put the agent's details in the Terms.
- [ ] Send a test request with **Remove Content** in the footer. The email reaches everyone in `DJANGO_ADMINS`, and you know [what to do with one](DEPLOYMENT.md#removal-requests).
- [ ] Sign up with a real address. The email arrives, isn't in spam, and its link works.
- [ ] Upload an image. It displays.
- [ ] Send a test message with the **Give feedback** button. It appears in Django admin under **Core → Feedback**.
- [ ] Once there are venues, `python manage.py geocode_addresses` puts them on the map.
- [ ] `bash docker/restore.sh --check <file>` loads last night's backup and shows the numbers you expect, and copies are stored off the server, encrypted.
- [ ] A service that runs somewhere else alerts you when the site is down or the disk is nearly full.

## 4. After a stable week

Open up in steps. Keep the shop off (`FEATURE_COMMERCE=False`) until you know what sales tax you must collect.

- [ ] **Quiet public test:** email, backups and the main tasks work, and the policies are filled in and reviewed. Remove the shared password, and keep `HIDE_FROM_SEARCH=True`. Try the calendar subscription and **Get the App**, which may not work behind a password.
- [ ] **Launch:** set `HIDE_FROM_SEARCH=False` so that search engines can list the site.
- [ ] Set `SECURE_HSTS_SECONDS=31536000`. Browsers will then refuse plain HTTP for `DOMAIN` **and all its subdomains** for a year, so check that every subdomain has HTTPS first.
- [ ] Set `SOFT_LAUNCH=False` when you're ready to remove the preview banner and feedback button.

## 5. Every later update

- [ ] Back up the database and uploads: `bash docker/backup.sh /backups`.
- [ ] Deploy:

  ```bash
  git pull
  docker compose -f docker-compose.prod.yml -f docker-compose.server.yml up -d --build
  ```

  On Coolify, press Deploy.
- [ ] Restart nginx, which otherwise keeps its old config: `docker compose -f docker-compose.prod.yml restart nginx`, or restart the service in Coolify.
- [ ] In the `web` container, run `python manage.py setup_schedules` and `python manage.py update_index`. Both are safe to repeat.
- [ ] Run `python3 scripts/check_site.py DOMAIN` from your own computer, and check the `web` log for new warnings.
