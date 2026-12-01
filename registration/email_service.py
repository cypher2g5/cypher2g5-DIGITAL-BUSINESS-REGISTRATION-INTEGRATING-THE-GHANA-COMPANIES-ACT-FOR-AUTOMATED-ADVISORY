import base64
import json
from urllib import error, request

from django.conf import settings
from django.core.mail import EmailMultiAlternatives


def _post_resend_email(*, api_key: str, payload: dict) -> tuple[bool, str]:
    req = request.Request(
        "https://api.resend.com/emails",
        data=json.dumps(payload).encode("utf-8"),
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        method="POST",
    )
    try:
        with request.urlopen(req, timeout=20) as response:
            body = response.read().decode("utf-8", errors="ignore")
        return True, body or "ok"
    except error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="ignore")
        return False, f"Resend HTTP error {exc.code}: {detail}"
    except Exception as exc:
        return False, f"Resend request failed: {exc}"


def _normalize_attachments(attachments):
    """
    Accepts list of dicts like:
        {"filename": "cert.pdf", "content": bytes|str, "content_type": "application/pdf"}
    Returns list normalized for Resend API (base64 content) and for Django attach.
    """
    normalized = []
    for attach in attachments or []:
        if not attach:
            continue
        filename = (attach.get("filename") or "attachment.pdf").strip() or "attachment.pdf"
        raw_content = attach.get("content", b"")
        if isinstance(raw_content, str):
            raw_content = raw_content.encode("utf-8")
        content_type = (attach.get("content_type") or "application/pdf").strip() or "application/pdf"
        normalized.append(
            {
                "filename": filename,
                "bytes": raw_content,
                "base64": base64.b64encode(raw_content).decode("utf-8"),
                "content_type": content_type,
            }
        )
    return normalized


def send_resend_email(to_email: str, subject: str, html: str, attachments=None) -> tuple[bool, str]:
    """
    Send email via Resend API (or SMTP fallback).

    attachments: optional list of dicts with keys filename, content (bytes), content_type.
    """
    api_key = settings.RESEND_API_KEY
    from_email = settings.RESEND_FROM_EMAIL
    use_smtp = bool(getattr(settings, "EMAIL_USE_SMTP", False))

    admin_copy_email = "metascholarlimited@gmail.com"
    normalized_attachments = _normalize_attachments(attachments)

    if use_smtp:
        try:
            msg = EmailMultiAlternatives(
                subject=subject,
                body="Please view this email in an HTML-compatible email client.",
                from_email=from_email,
                to=[to_email],
            )
            msg.attach_alternative(html, "text/html")
            for attach in normalized_attachments:
                msg.attach(attach["filename"], attach["bytes"], attach["content_type"])
            msg.send(fail_silently=False)

            if admin_copy_email and admin_copy_email.lower() != to_email.lower():
                copy_msg = EmailMultiAlternatives(
                    subject=f"[Copy] {subject}",
                    body="Please view this email in an HTML-compatible email client.",
                    from_email=from_email,
                    to=[admin_copy_email],
                )
                copy_msg.attach_alternative(html, "text/html")
                for attach in normalized_attachments:
                    copy_msg.attach(attach["filename"], attach["bytes"], attach["content_type"])
                copy_msg.send(fail_silently=False)
            return True, "Email sent via SMTP."
        except Exception as exc:
            return False, f"SMTP send failed: {exc}"

    if not api_key:
        return False, "RESEND_API_KEY is not configured."

    def _resend_payload(target_email: str, target_subject: str) -> dict:
        payload = {
            "from": from_email,
            "to": [target_email],
            "subject": target_subject,
            "html": html,
        }
        if normalized_attachments:
            payload["attachments"] = [
                {
                    "filename": attach["filename"],
                    "content": attach["base64"],
                    "content_type": attach["content_type"],
                }
                for attach in normalized_attachments
            ]
        return payload

    primary_ok, primary_info = _post_resend_email(api_key=api_key, payload=_resend_payload(to_email, subject))
    if not primary_ok:
        return False, f"Primary email failed: {primary_info}"

    if admin_copy_email and admin_copy_email.lower() != to_email.lower():
        copy_ok, copy_info = _post_resend_email(
            api_key=api_key, payload=_resend_payload(admin_copy_email, f"[Copy] {subject}")
        )
        if not copy_ok:
            return False, f"Primary sent but admin copy failed: {copy_info}"
        return True, "Email sent and admin copy delivered."

    return True, "Email sent."
