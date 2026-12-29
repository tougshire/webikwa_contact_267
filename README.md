# webikwa_contact_267

A spam-resistant, privacy-conscious contact form for Webikwa / Wagtail sites. It adds a **Contact page** page type you create in the Wagtail admin, and a **Contact messages** list in the admin menu. It is a separate app; nothing in `webikwa_264` or `webikwa_templates_264` needs editing.

Tested on Wagtail 6.2 and 8.1 (Django 5.1 / 6.1).

## How it relates to Webikwa's existing Form page

`webikwa_264` already has a form-builder `FormPage`. Keep it for general forms. Use this one for a public contact form because it adds what that one lacks: timing check, Cloudflare Turnstile, rate limits, hashed IPs, consent checkbox, automatic deletion, and emails that don't contain the message. (Wagtail's built-in form submissions are stored indefinitely with no purge.)

## Spam protection

1. CSRF token (Django default).
2. Honeypot field hidden off-screen; if filled, the bot gets a fake "thanks" and nothing is stored.
3. Signed timestamp: rejects forged or expired (>2h) tokens and instant (<3s) submissions. A fresh token is issued on every render, including after an error.
4. Cloudflare Turnstile: optional, enabled when both keys are set; fails closed.
5. Rate limits: per-IP per hour, plus a global daily cap.
6. Strict validation; visitor input never goes into email headers except a validated `Reply-To`.

## Personal data

- Stores only name, email, subject, message, consent flag, the page it came from, and an HMAC hash of the IP (never the raw IP).
- Not added to Wagtail's search index, so no second copy of the data is made.
- Deleted automatically after settings.WEBIKWA_CONTACT["retention_days"] (default 90) by a cron command.
- Notification emails say "log in to read it" and omit the message by default.
- Admin list is view-only apart from the "handled" checkbox; nobody can add rows. Delete a message from its edit page to honour a deletion request.
- Add a privacy notice page to your site and select it on the Contact page; a link appears beside the consent box.

## Install

1. Copy the `webikwa_contact_267` folder next to `webikwa_264` (same level as `manage.py`).

2. `INSTALLED_APPS` (settings/base.py), add:

```python
"wagtail.contrib.routable_page",
"webikwa_contact_267",
```

3. Settings (put the keys in environment variables or `local.py`, not in git):

```python
import os

TURNSTILE_SITE_KEY = os.environ.get("TURNSTILE_SITE_KEY", "")
TURNSTILE_SECRET_KEY = os.environ.get("TURNSTILE_SECRET_KEY", "")

WEBIKWA_CONTACT = {
    "notify_email": "you@example.com"   # can be overridden per page in the admin
    "email_include_body": True # False if concerned that the body may contain sensitive information not to be trasmitted over email
    "retention_days": 180
    "max_per_ip_per_halfhour": 3 
    "max_total_per_day": 200     
    "trusted_proxy_count: 1  # see the reverse proxy note below
}

4. Migrate

5. In the Wagtail admin: Pages → (parent, e.g. Home) → Add child page → **Contact page**. 

6. If using turnstile:  put the keys in your environment. Without keys the form still works using the other layers.

7. To auto delete messages aftger a set period of time, set a chron job to call purge_contact_messages

```bash
# /etc/cron.d/contact-purge  (adjust paths and user)
17 3 * * * www-data cd /path/to/project && /path/to/venv/bin/python manage.py purge_contact_messages
```
## Reverse proxy and client IP

The app uses the visitor's IP (hashed) for rate limiting. Behind a reverse
proxy, `REMOTE_ADDR` is the proxy's address, so the app reads
`X-Forwarded-For` instead, controlled by `CONTACT_FORM["trusted_proxy_count"]`:

| Value | Setup |
|---|---|
| `0` (default) | No proxy, e.g. local development. The header is ignored. |
| `1` | One proxy (Apache or nginx) in front of the app. |
| `2` | Two proxies, e.g. Cloudflare in front of nginx. |

Entries are counted from the right, because each trusted proxy appends the
address it saw and anything further left may have been forged. If the header
has fewer entries than expected, the app falls back to `REMOTE_ADDR`.

Requirements for a non-zero count:

1. The app server (Gunicorn, uWSGI, etc.) must listen only on `127.0.0.1` or a
   unix socket, so visitors cannot bypass the proxy and send their own header.
2. The proxy must append to `X-Forwarded-For`.
   - **Apache** (`mod_proxy`) does this by default.
   - **nginx** needs, in the location that proxies to the app:
     `proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;`

Also set `SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")` and
have the proxy send `X-Forwarded-Proto` (nginx:
`proxy_set_header X-Forwarded-Proto $scheme;`; Apache:
`RequestHeader set X-Forwarded-Proto "https"`).

## Templates

`templates/webikwa_contact_267/` extends `webikwa_264/base/base.html` and fills `content` (plus `extra_js` for the Turnstile script). Override either template in your project to restyle. Webikwa's sidebars are included automatically via `webikwa_264.models.get_sidebars`.

## Other tips

- Restrict `/admin/` (IP allow-list in Apache or 2FA) since it now exposes visitor messages.
- Don't log request bodies in Apache or Gunicorn.
- Backups contain messages too; keep them access-restricted and on a short rotation consistent with your retention promise.

