import hashlib
import hmac
import json
import logging
import urllib.parse
import urllib.request
from django.conf import settings
from django.core.exceptions import ImproperlyConfigured

logger = logging.getLogger(__name__)

TURNSTILE_VERIFY_URL = "https://challenges.cloudflare.com/turnstile/v0/siteverify"

SETTINGS_NAME = "WEBIKWA_CONTACT"

# Every option the app understands, with its default.

DEFAULTS = {
    "notify_email": None,
    "email_include_body": True,    # put the visitor's message in the email (False if you're  concerned about emailing sensative information)
    "retention_days": 360,          # purge_contact_messages deletes older ones
    "max_per_ip_per_halfhour": 3,
    "max_total_per_day": 200,
    "trusted_proxy_count": 0,      # see client_ip()
}


def get_setting(name):
    """ Read one option from the WEBIKWA_CONTACT dict, falling back to DEFAULTS.
    Returns a key error for a key not in the DEFAULTS dict
    Returns a config error if WEBIKWA_CONTACT in settings contains an unkown key
    """

    unknown = sorted(set(getattr(settings, SETTINGS_NAME, None) or {}) - set(DEFAULTS))
    if unknown:
        raise ImproperlyConfigured(
            f"Unknown key(s) in {SETTINGS_NAME}: {unknown}. "
            f"Valid keys: {sorted(DEFAULTS)}"
        )
    return (getattr(settings, SETTINGS_NAME, None) or {}).get(name, DEFAULTS[name])

def client_ip(request):
    """Best-effort client IP.
#
#    WEBIKWA_CONTACT["trusted_proxy_count"] says how many reverse proxies sit in
#    front of the app and append to X-Forwarded-For:
#
#      0  no proxy (local development): use REMOTE_ADDR
#      1  one proxy (Apache or nginx alone): the last X-Forwarded-For entry
#      2  two proxies (e.g. Cloudflare in front of nginx): second from last
#
#    Entries are counted from the right because each trusted proxy appends the
#    address it saw; anything to the left may have been forged by the visitor.
#    If the header has fewer entries than expected, fall back to REMOTE_ADDR.
#    Only use a non-zero count if the app server is reachable solely via the
#    proxy, and the proxy sets or appends X-Forwarded-For.
#    """
    remote = request.META.get("REMOTE_ADDR", "")
    hops = get_setting("trusted_proxy_count")
    if hops:
        parts = [
            p.strip()
            for p in request.META.get("HTTP_X_FORWARDED_FOR", "").split(",")
            if p.strip()
        ]
        if len(parts) >= hops:
            return parts[-hops]
    return remote

def hash_ip(ip):
    """Keyed hash so stored values can't be reversed by brute-forcing IPv4."""
    return hmac.new(
        settings.SECRET_KEY.encode(), ip.encode(), hashlib.sha256
    ).hexdigest()


def turnstile_enabled():
    return bool(
        getattr(settings, "TURNSTILE_SITE_KEY", "")
        and getattr(settings, "TURNSTILE_SECRET_KEY", "")
    )


def verify_turnstile(token, ip):
    """Server-side Cloudflare Turnstile check. Fails closed."""
    if not token:
        return False
    data = urllib.parse.urlencode(
        {
            "secret": settings.TURNSTILE_SECRET_KEY,
            "response": token,
            "remoteip": ip,
        }
    ).encode()
    try:
        with urllib.request.urlopen(
            urllib.request.Request(TURNSTILE_VERIFY_URL, data=data), timeout=5
        ) as resp:
            return bool(json.load(resp).get("success"))
    except Exception:
        logger.exception("Turnstile verification failed")
        return False

