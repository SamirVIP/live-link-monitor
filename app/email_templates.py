"""HTML + plain-text email templates (working alert, verification, test).

Design: dark liquid-glass-inspired, but built the email-safe way — nested
tables and inline CSS only, no backdrop-filter, no external images, no
JavaScript, and no emoji. The big checkmark is a text glyph inside a styled
glowing circle so it renders in every mail client. Every template returns
(subject, plain_text, html) so clients that block HTML still get the full
message.
"""
from __future__ import annotations

import html as html_lib

BG = "#050606"
CARD = "#121212"
CARD_EDGE = "#2e2e2e"
TEXT = "#f4f4f4"
MUTED = "#ababab"
GREEN = "#22ff88"
GREEN_DEEP = "#0fc95f"


def _esc(value: object) -> str:
    return html_lib.escape(str(value if value is not None else ""), quote=True)


def _shell(preheader: str, inner: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="dark">
<title>Live Link Monitor</title></head>
<body style="margin:0;padding:0;background-color:{BG};">
<div style="display:none;max-height:0;overflow:hidden;mso-hide:all;">{_esc(preheader)}</div>
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
       style="background-color:{BG};background-image:radial-gradient(120% 90% at 50% 0%, #141414 0%, {BG} 60%);">
<tr><td align="center" style="padding:36px 16px 44px 16px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0"
       style="width:100%;max-width:600px;">
{inner}
<tr><td align="center" style="padding:26px 10px 0 10px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:12px;line-height:18px;color:#7d7d7d;">
Live Link Monitor &middot; All times are Bangladesh time (Asia/Dhaka, UTC+6)
</td></tr>
</table>
</td></tr></table>
</body></html>"""


def _header(kicker: str) -> str:
    return f"""
<tr><td align="center" style="padding:0 0 8px 0;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
<div style="font-size:12px;font-weight:700;letter-spacing:3px;color:#d9d9d9;text-transform:uppercase;">{_esc(kicker)}</div>
<div style="font-size:15px;font-weight:600;color:{MUTED};padding-top:6px;">Live Link Monitor</div>
</td></tr>"""


def _card_open() -> str:
    return f"""
<tr><td style="background-color:{CARD};background-image:linear-gradient(150deg,#1e1e1e 0%,#121212 55%,#0a0a0a 100%);
border:1px solid {CARD_EDGE};border-radius:28px;padding:40px 36px;
box-shadow:0 24px 60px rgba(0,0,0,0.55);">"""


def _detail_row(label: str, value_html: str, last: bool = False) -> str:
    border = "" if last else f"border-bottom:1px solid #262626;"
    return f"""
<tr>
<td style="padding:13px 4px;{border}font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:12px;font-weight:700;letter-spacing:1.5px;color:{MUTED};text-transform:uppercase;white-space:nowrap;vertical-align:top;">{_esc(label)}</td>
<td align="right" style="padding:13px 4px;{border}font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px;font-weight:600;color:{TEXT};word-break:break-all;">{value_html}</td>
</tr>"""


def _button(href: str, label: str, primary: bool = True) -> str:
    if primary:
        style = ("background-color:#e8e8e8;background-image:linear-gradient(180deg,#f4f4f4,#c9c9c9);"
                 "color:#0a0a0a;border:1px solid #ffffff;box-shadow:0 8px 22px rgba(0,0,0,0.4);")
    else:
        style = ("background-color:#222222;color:#f4f4f4;border:1px solid #4a4a4a;")
    return f"""<a href="{_esc(href)}" target="_blank"
style="display:inline-block;padding:14px 30px;border-radius:999px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px;font-weight:800;text-decoration:none;{style}">{_esc(label)}</a>"""


def working_email(title: str, url: str, http_status, response_ms,
                  first_detected_bdt: str, dashboard_url: str = ""):
    """The big WORKING alert. Returns (subject, text, html)."""
    subject = "Your Link Is Now Working!"
    status_text = "WORKING"
    http_text = str(http_status) if http_status is not None else "—"
    response_text = f"{response_ms} ms" if response_ms is not None else "—"

    text_lines = [
        "Good news! One of your monitored links is now working.",
        "",
        f"Link Name: {title}",
        f"URL: {url}",
        f"Status: {status_text}",
        f"HTTP Status: {http_text}",
        f"Response Time: {response_text}",
        f"First Detected: {first_detected_bdt}",
        "",
        "Your link has successfully responded.",
        "It will not be checked again until you reset it in the dashboard.",
    ]
    if dashboard_url:
        text_lines += ["", f"Open dashboard: {dashboard_url}"]
    text = "\n".join(text_lines) + "\n"

    buttons = _button(url, "Open link")
    if dashboard_url:
        buttons += "&nbsp;&nbsp;" + _button(dashboard_url, "Open dashboard", primary=False)

    inner = _header("Link status alert") + _card_open() + f"""
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
<tr><td align="center">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td align="center" valign="middle" width="92" height="92"
style="width:92px;height:92px;border-radius:50%;background-color:#e8e8e8;background-image:linear-gradient(160deg,#f4f4f4,#bdbdbd);border:2px solid #ffffff;box-shadow:0 14px 34px rgba(0,0,0,0.5);font-family:Arial,sans-serif;font-size:52px;font-weight:700;line-height:92px;color:#0a0a0a;">&#10003;</td>
</tr></table>
</td></tr>
<tr><td align="center" style="padding:26px 0 0 0;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;">
<span style="display:inline-block;padding:10px 34px;border-radius:999px;background-color:{GREEN_DEEP};background-image:linear-gradient(180deg,#63ffb2,#17e87c);border:1px solid #a0ffd2;box-shadow:0 0 30px rgba(34,255,136,0.55);font-size:26px;font-weight:900;letter-spacing:4px;color:#04150b;">WORKING</span>
</td></tr>
<tr><td align="center" style="padding:22px 6px 0 6px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:22px;font-weight:800;line-height:30px;color:{TEXT};word-break:break-word;">{_esc(title)}</td></tr>
<tr><td align="center" style="padding:8px 6px 0 6px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:14px;line-height:20px;word-break:break-all;">
<a href="{_esc(url)}" target="_blank" style="color:#e8e8e8;text-decoration:underline;">{_esc(url)}</a>
</td></tr>
<tr><td style="padding:28px 0 0 0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
style="background-color:rgba(255,255,255,0.04);border:1px solid #2e2e2e;border-radius:20px;">
<tr><td style="padding:6px 20px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
{_detail_row("Status", f'<span style="color:{GREEN};">WORKING</span>')}
{_detail_row("HTTP status", _esc(http_text))}
{_detail_row("Response time", _esc(response_text))}
{_detail_row("First detected", _esc(first_detected_bdt), last=True)}
</table>
</td></tr></table>
</td></tr>
<tr><td align="center" style="padding:30px 0 4px 0;">{buttons}</td></tr>
<tr><td align="center" style="padding:20px 14px 0 14px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:13px;line-height:20px;color:{MUTED};">
Your link has successfully responded. It will not be checked again
until you reset it in the dashboard.
</td></tr>
</table>
</td></tr>"""
    html = _shell(f"{title} is now WORKING — first detected {first_detected_bdt}", inner)
    return subject, text, html


def verification_email(code: str, verify_url: str):
    subject = "Verify your Live Link Monitor email"
    text = (
        "Verify this email address for Live Link Monitor notifications.\n\n"
        f"Verification code: {code}\n\n"
        f"Or open this link (valid 30 minutes):\n{verify_url}\n\n"
        "If you did not request this, ignore this email.\n"
    )
    inner = _header("Email verification") + _card_open() + f"""
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
<tr><td align="center" style="font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:24px;font-weight:800;color:{TEXT};">Verify your email</td></tr>
<tr><td align="center" style="padding:12px 10px 0 10px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px;line-height:23px;color:{MUTED};">
Enter this code in Settings to confirm this address for
working-link notifications. It expires in 30 minutes.
</td></tr>
<tr><td align="center" style="padding:28px 0 0 0;">
<span style="display:inline-block;padding:18px 38px;border-radius:20px;background-color:#0a0c0b;border:1px solid #3d3d3d;font-family:'SF Mono',Consolas,Menlo,monospace;font-size:40px;font-weight:800;letter-spacing:10px;color:#f4f4f4;">{_esc(code)}</span>
</td></tr>
<tr><td align="center" style="padding:30px 0 4px 0;">{_button(verify_url, "Verify email")}</td></tr>
<tr><td align="center" style="padding:20px 14px 0 14px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:13px;line-height:20px;color:{MUTED};">
If you did not request this, ignore this email — nothing changes.
</td></tr>
</table>
</td></tr>"""
    return subject, text, _shell("Your Live Link Monitor verification code", inner)


def test_email(provider_label: str, sent_bdt: str, dashboard_url: str = ""):
    subject = "Live Link Monitor test email"
    text_lines = [
        "This is a test email from Live Link Monitor.",
        "",
        f"Email provider: {provider_label}",
        f"Sent: {sent_bdt}",
        "",
        "If you received this, email notifications are set up correctly.",
        "You will get an email like the WORKING alert when a monitored",
        "link becomes working.",
    ]
    if dashboard_url:
        text_lines += ["", f"Open dashboard: {dashboard_url}"]
    text = "\n".join(text_lines) + "\n"

    buttons = _button(dashboard_url, "Open dashboard") if dashboard_url else ""
    inner = _header("Test message") + _card_open() + f"""
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
<tr><td align="center">
<table role="presentation" cellpadding="0" cellspacing="0" border="0"><tr>
<td align="center" valign="middle" width="76" height="76"
style="width:76px;height:76px;border-radius:50%;background-color:#e8e8e8;background-image:linear-gradient(160deg,#f4f4f4,#bdbdbd);border:2px solid #ffffff;box-shadow:0 12px 30px rgba(0,0,0,0.5);font-family:Arial,sans-serif;font-size:42px;font-weight:700;line-height:76px;color:#0a0a0a;">&#10003;</td>
</tr></table>
</td></tr>
<tr><td align="center" style="padding:22px 6px 0 6px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:24px;font-weight:800;color:{TEXT};">Email is working</td></tr>
<tr><td align="center" style="padding:12px 10px 0 10px;font-family:-apple-system,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;font-size:15px;line-height:23px;color:{MUTED};">
This test confirms your notification setup. When a monitored link
becomes <strong style="color:#f4f4f4;">WORKING</strong>, the alert
email will arrive at this address.
</td></tr>
<tr><td style="padding:26px 0 0 0;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0"
style="background-color:rgba(255,255,255,0.04);border:1px solid #2e2e2e;border-radius:20px;">
<tr><td style="padding:6px 20px;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
{_detail_row("Provider", _esc(provider_label))}
{_detail_row("Sent", _esc(sent_bdt), last=True)}
</table>
</td></tr></table>
</td></tr>
<tr><td align="center" style="padding:28px 0 4px 0;">{buttons}</td></tr>
</table>
</td></tr>"""
    return subject, text, _shell("Live Link Monitor test email — setup confirmed", inner)
