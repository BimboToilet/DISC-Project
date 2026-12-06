"""Outbound email delivery through a configurable REST mail gateway.

Contract implemented by the application:

POST {MAIL_GATEWAY_URL}
Content-Type: application/json
Authorization: Bearer {MAIL_GATEWAY_TOKEN}  # optional

{
  "to": "recipient@example.com",
  "subject": "...",
  "text": "plain text body",
  "html": "<p>HTML body</p>"
}

The gateway owns SMTP/OAuth/provider details. The application only knows this
stable four-field contract.
"""

import html
import json
import logging
import urllib.request
from datetime import timedelta

from flask import current_app, has_request_context, request
from werkzeug.exceptions import BadRequest

from .time_utils import now_local

logger = logging.getLogger(__name__)
TOKEN_TTL = timedelta(hours=1)


def is_configured() -> bool:
    return bool((current_app.config.get("MAIL_GATEWAY_URL") or "").strip())


def app_url(endpoint: str, **values) -> str:
    if has_request_context():
        path = current_app.url_map.bind_to_environ(request.environ).build(endpoint, values=values)
        base = request.url_root.rstrip("/")
    else:
        path = current_app.url_map.bind("").build(endpoint, values=values)
        base = (current_app.config.get("PUBLIC_BASE_URL") or "").strip().rstrip("/")
    return f"{base}{path}" if base else path


def _request_json(payload: dict) -> bool:
    url = (current_app.config.get("MAIL_GATEWAY_URL") or "").strip()
    if not url:
        return False
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    headers = {"Content-Type": "application/json", "Accept": "application/json"}
    token = (current_app.config.get("MAIL_GATEWAY_TOKEN") or "").strip()
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request_obj = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(
            request_obj, timeout=current_app.config.get("MAIL_GATEWAY_TIMEOUT", 10)
        ) as response:
            raw = response.read().decode("utf-8")
            if raw:
                result = json.loads(raw)
                if isinstance(result, dict) and result.get("ok") is False:
                    logger.warning("Mail gateway rejected request: %s", result)
                    return False
            return 200 <= response.status < 300
    except Exception:
        logger.exception("Mail gateway delivery failed")
        return False


def send_email(to: str, subject: str, text: str, html_body: str) -> bool:
    if not is_configured():
        return False
    if not to or not subject or not text or not html_body:
        raise BadRequest("Mail payload requires to, subject, text and html")
    return _request_json({"to": to, "subject": subject, "text": text, "html": html_body})


def confirmation_email(user, token: str, target_email: str, purpose: str) -> bool:
    link = app_url("auth.confirm_email", token=token)
    if purpose == "registration":
        subject = "Подтверждение регистрации в Team Compass"
        intro = f"Здравствуйте, {user.display_name}! Подтвердите адрес электронной почты, чтобы завершить регистрацию."
    else:
        subject = "Подтверждение нового адреса электронной почты"
        intro = "Подтвердите новый адрес электронной почты для Team Compass. Старый адрес останется активным до подтверждения."
    text = f"{intro}\n\nСсылка действительна 1 час:\n{link}\n\nЕсли вы не выполняли это действие, проигнорируйте письмо."
    safe_intro = html.escape(intro)
    html_body = (
        f"<p>{safe_intro}</p><p>Ссылка действительна 1 час:</p>"
        f"<p><a href=\"{html.escape(link, quote=True)}\">Подтвердить адрес</a></p>"
        "<p>Если вы не выполняли это действие, проигнорируйте письмо.</p>"
    )
    return send_email(target_email, subject, text, html_body)


def password_reset_email(user, token: str) -> bool:
    link = app_url("auth.reset_password", token=token)
    subject = "Восстановление пароля Team Compass"
    intro = "Мы получили запрос на восстановление пароля вашей учетной записи Team Compass."
    text = (
        f"{intro}\n\nОткройте ссылку в течение 1 часа:\n{link}\n\n"
        "Если вы не запрашивали восстановление, просто проигнорируйте это письмо."
    )
    html_body = (
        f"<p>{html.escape(intro)}</p><p>Ссылка действительна 1 час:</p>"
        f"<p><a href=\"{html.escape(link, quote=True)}\">Восстановить пароль</a></p>"
        "<p>Если вы не запрашивали восстановление, просто проигнорируйте это письмо.</p>"
    )
    return send_email(user.email, subject, text, html_body)


def notification_email(user, title: str, body: str, link: str | None) -> bool:
    if not user or not getattr(user, "email_notifications_enabled", False):
        return False
    text = title + (f"\n\n{body}" if body else "")
    if link:
        text += f"\n\nОткрыть в Team Compass: {link}"
    html_body = f"<h2>{html.escape(title)}</h2>"
    if body:
        html_body += f"<p>{html.escape(body).replace(chr(10), '<br>')}</p>"
    if link:
        html_body += f'<p><a href="{html.escape(link, quote=True)}">Открыть в Team Compass</a></p>'
    return send_email(user.email, title, text, html_body)


def notification_link(type_: str, payload: dict | None) -> str | None:
    payload = payload or {}
    try:
        if type_ == "team_invite":
            return app_url("notifications.list_notifications")
        if type_ == "survey_assigned" and payload.get("team_survey_id"):
            return app_url("surveys.take_survey", ts_id=payload["team_survey_id"])
        if type_ == "personal_report" and payload.get("team_survey_id"):
            return app_url("surveys.report_personal", ts_id=payload["team_survey_id"])
        if type_ == "management_report" and payload.get("team_survey_id"):
            return app_url("surveys.report_management", ts_id=payload["team_survey_id"])
        if payload.get("team_id"):
            return app_url("teams.team_detail", team_id=payload["team_id"])
        return app_url("notifications.list_notifications")
    except (KeyError, RuntimeError, ValueError):
        return None


def token_expired(token) -> bool:
    return token.used_at is not None or token.expires_at <= now_local()
