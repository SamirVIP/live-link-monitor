"""Email (Resend API preferred, SMTP fallback) and Web Push delivery.

The Resend API key comes from the RESEND_API_KEY server environment variable
or from the website Settings (saved by the user in the dashboard, stored
server-side in the database — see app.main). SMTP credentials come only from
environment variables. Nothing here is ever sent to the frontend except the
VAPID *public* key (public by design), which email provider is active, and
the masked last 4 characters of the Resend key — never the key itself.
"""
from __future__ import annotations

import base64
import json
import os
import smtplib
import ssl
from email.message import EmailMessage


class EmailNotConfigured(RuntimeError):
    pass


class PushNotAvailable(RuntimeError):
    pass


def smtp_config() -> dict | None:
    host = os.environ.get("SMTP_HOST", "").strip()
    username = os.environ.get("SMTP_USERNAME", "").strip()
    password = os.environ.get("SMTP_PASSWORD", "")
    if not host or not username or not password:
        return None
    return {
        "host": host,
        "port": int(os.environ.get("SMTP_PORT", "587")),
        "username": username,
        "password": password,
        "from": os.environ.get("SMTP_FROM", "").strip() or username,
        "use_ssl": os.environ.get("SMTP_USE_SSL", "").strip().lower() in ("1", "true", "yes"),
    }


DEFAULT_RESEND_FROM = "Live Link Monitor <onboarding@resend.dev>"


def resend_api_url() -> str:
    # Override exists ONLY so tests can point at a local stub server.
    return os.environ.get("RESEND_API_URL", "").strip().rstrip("/") \
        or "https://api.resend.com"


def resend_env_key() -> str:
    return os.environ.get("RESEND_API_KEY", "").strip()


def resend_env_from() -> str:
    return os.environ.get("RESEND_FROM", "").strip()


def make_resend_config(api_key: str, from_address: str = "",
                       source: str = "settings") -> dict:
    return {
        "api_key": api_key,
        "from": from_address.strip() or DEFAULT_RESEND_FROM,
        "api_url": resend_api_url(),
        "source": source,
    }


def resend_config() -> dict | None:
    """Resend config from the server environment only (no DB settings)."""
    api_key = resend_env_key()
    if not api_key:
        return None
    return make_resend_config(api_key, resend_env_from(), source="env")


def _resolve_resend_cfg(resend_cfg) -> dict | None:
    """'auto' (default) = environment only; a dict = use it as-is;
    None = Resend explicitly not configured (fall back to SMTP).

    app.main passes the *effective* config (env key wins over the key saved
    in website Settings) so a key added in Settings works immediately,
    without a restart.
    """
    if isinstance(resend_cfg, dict):
        return resend_cfg
    if resend_cfg is None:
        return None
    return resend_config()


def email_provider(resend_cfg="auto") -> str | None:
    """Active provider: 'resend' wins over 'smtp'; None = not configured."""
    if _resolve_resend_cfg(resend_cfg) is not None:
        return "resend"
    if smtp_config() is not None:
        return "smtp"
    return None


def email_provider_label(resend_cfg="auto") -> str:
    return {"resend": "Resend", "smtp": "SMTP (Gmail)"}.get(
        email_provider(resend_cfg), "Not configured")


def verify_resend_key(api_key: str) -> tuple[str, str]:
    """Lightweight live check of a Resend API key via GET /domains.

    Returns (state, message):
      "ok"          Resend accepted the key.
      "restricted"  Key is valid but sending-only (Resend refuses other
                    endpoints) — perfectly fine for this app.
      "invalid"     Resend rejected the key (401/403) — do not save it.
      "unreachable" Network/unknown error — caller may save unverified.
    The key itself is never included in the message.
    """
    import httpx

    try:
        response = httpx.get(
            f"{resend_api_url()}/domains",
            headers={"Authorization": f"Bearer {api_key}"},
            timeout=10,
            trust_env=False,
        )
    except httpx.HTTPError:
        return "unreachable", "Could not reach Resend to verify the key."
    if response.status_code == 200:
        return "ok", "Resend accepted the key."
    name = message = ""
    try:
        data = response.json()
        name = str(data.get("name") or "")
        message = str(data.get("message") or "")
    except Exception:
        pass
    if name == "restricted_api_key" or "restricted" in message.lower():
        return "restricted", "Key is valid (sending-only permission)."
    if response.status_code in (401, 403):
        return "invalid", ("Resend rejected this API key. Copy the full key "
                           "from resend.com -> API Keys and try again.")
    return "unreachable", f"Resend returned HTTP {response.status_code} during verification."


def send_email(to_address: str, subject: str, body: str, html: str | None = None,
               resend_cfg="auto") -> None:
    """Send one email via the active provider (Resend preferred, SMTP fallback).

    Raises EmailNotConfigured if neither is set. Provider errors surface
    with the provider's own message so the UI can show what went wrong.
    """
    cfg = _resolve_resend_cfg(resend_cfg)
    if cfg is not None:
        _send_via_resend(cfg, to_address, subject, body, html)
        return
    if smtp_config() is None:
        raise EmailNotConfigured(
            "Email sending is not configured yet. Open Settings and add your "
            "Resend API key (recommended), or set RESEND_API_KEY / the SMTP_* "
            "variables in the server environment (see README)."
        )
    _send_via_smtp(to_address, subject, body, html)


def _send_via_resend(cfg: dict, to_address: str, subject: str, body: str,
                     html: str | None) -> None:
    import httpx

    payload = {"from": cfg["from"], "to": [to_address], "subject": subject, "text": body}
    if html:
        payload["html"] = html
    try:
        response = httpx.post(
            f"{cfg['api_url']}/emails",
            json=payload,
            headers={"Authorization": f"Bearer {cfg['api_key']}",
                     "Content-Type": "application/json"},
            timeout=20,
            trust_env=False,
        )
    except httpx.HTTPError as exc:
        raise RuntimeError(f"Could not reach Resend: {exc.__class__.__name__}") from exc
    if response.status_code >= 400:
        message = ""
        try:
            data = response.json()
            message = data.get("message") or data.get("name") or ""
        except Exception:
            message = response.text[:200]
        hint = ""
        lowered = message.lower()
        if "onboarding@resend.dev" in lowered or "testing emails" in lowered \
                or "verify a domain" in lowered or "own email" in lowered:
            # Resend's shared sender can only mail the account owner.
            hint = (" Hint: the default onboarding@resend.dev sender can only "
                    "send to the email address of your own Resend account. "
                    "Use that same Gmail here, or verify your own domain in "
                    "Resend and set the sender address in Settings to an "
                    "address on it.")
        raise RuntimeError(
            f"Resend rejected the email (HTTP {response.status_code})"
            + (f": {message}" if message else "") + hint)


def _send_via_smtp(to_address: str, subject: str, body: str, html: str | None) -> None:
    cfg = smtp_config()
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = cfg["from"]
    msg["To"] = to_address
    msg.set_content(body)
    if html:
        msg.add_alternative(html, subtype="html")
    if cfg["use_ssl"]:
        with smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=30,
                              context=ssl.create_default_context()) as server:
            server.login(cfg["username"], cfg["password"])
            server.send_message(msg)
    else:
        with smtplib.SMTP(cfg["host"], cfg["port"], timeout=30) as server:
            server.ehlo()
            # Local test sinks may not offer STARTTLS; only upgrade if offered.
            # Real providers (Gmail) always offer it, so mail stays encrypted.
            if server.has_extn("starttls"):
                server.starttls(context=ssl.create_default_context())
                server.ehlo()
            server.login(cfg["username"], cfg["password"])
            server.send_message(msg)


def working_email_body(title: str, url: str, first_detected_bdt: str) -> str:
    """Plain-text working alert (kept for compatibility; see email_templates)."""
    from .email_templates import working_email

    return working_email(title, url, None, None, first_detected_bdt)[1]


# ---------------------------------------------------------------- VAPID / Push

class InvalidVapidKey(PushNotAvailable):
    """Stored VAPID private key cannot be loaded — permanent, never retry."""


def _public_b64(vapid) -> str:
    from cryptography.hazmat.primitives import serialization

    raw_public = vapid.public_key.public_bytes(
        serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint
    )
    return base64.urlsafe_b64encode(raw_public).decode().rstrip("=")


def load_vapid(private_key: str):
    """Load a stored VAPID private key into a py_vapid Vapid instance.

    Accepts every format we may have stored or the user may set via env:
    PEM (what generate_vapid_pair stores), base64url DER, and base64url
    raw 32-byte scalar. This normalization is the actual bug fix:
    pywebpush's string path calls Vapid.from_string(), which expects
    raw/DER base64url and mangles PEM text into an ASN.1 parse error
    ("Could not deserialize key data... invalid length") — so every live
    push failed while mocked tests passed. Loading PEM via from_pem()
    makes the already-stored live keypair work as-is, no rotation and
    existing subscriptions stay valid.
    """
    from py_vapid import Vapid

    text = (private_key or "").strip()
    if not text:
        raise InvalidVapidKey("VAPID private key is empty.")
    try:
        if "BEGIN" in text:
            return Vapid.from_pem(text.encode())
        return Vapid.from_string(private_key=text)
    except Exception as exc:
        raise InvalidVapidKey(
            f"Stored VAPID private key cannot be loaded ({exc.__class__.__name__})."
        ) from exc


def vapid_pair_usable(public_key: str, private_key: str) -> bool:
    """True only if the private key loads AND matches the public key
    browsers subscribed against."""
    try:
        vapid = load_vapid(private_key)
    except InvalidVapidKey:
        return False
    return _public_b64(vapid) == (public_key or "").strip().rstrip("=")


def generate_vapid_pair() -> tuple[str, str]:
    """Return (public_key_b64url, private_key_pem), verified loadable."""
    from py_vapid import Vapid

    vapid = Vapid()
    vapid.generate_keys()
    public_b64 = _public_b64(vapid)
    private_pem = vapid.private_pem().decode()
    # Never persist a pair we cannot load back and sign with.
    if not vapid_pair_usable(public_b64, private_pem):  # pragma: no cover
        raise InvalidVapidKey("Generated VAPID keypair failed verification.")
    return public_b64, private_pem


def send_push(subscription: dict, payload: dict, vapid_private_key: str,
              vapid_subject: str) -> None:
    """Send one Web Push message. Raises WebPushException on push-service errors
    (caller deletes the subscription on 404/410), InvalidVapidKey if the
    stored key cannot be loaded (permanent — caller must not retry)."""
    try:
        from pywebpush import webpush
    except ImportError as exc:  # pragma: no cover
        raise PushNotAvailable("pywebpush is not installed on the server.") from exc
    # Pass a loaded Vapid instance, never the raw stored string (see
    # load_vapid for why the string path breaks on PEM).
    vapid = load_vapid(vapid_private_key)
    # Urgency=high asks the push service (FCM/APNs) to wake the device
    # immediately instead of batching for battery; TTL keeps the alert
    # deliverable for an hour if the phone is briefly offline; Topic
    # collapses repeats per link. Without urgency, Android may defer
    # delivery — a real cause of "notification came late".
    link_id = payload.get("link_id")
    topic = f"link-{link_id}"[:32] if link_id else "live-link-monitor"
    webpush(
        subscription_info=subscription,
        data=json.dumps(payload),
        vapid_private_key=vapid,
        vapid_claims={"sub": vapid_subject},
        timeout=20,
        ttl=3600,
        headers={"Urgency": "high", "Topic": topic},
    )
