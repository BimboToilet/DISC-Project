"""Optional outbound-only Telegram notifications.
This module never receives updates from Telegram. Users bind a private chat by
entering its numeric chat_id in the application settings; the bot only calls
sendMessage for configured recipients.
"""

import json
import logging
import os
import urllib.parse
import urllib.request

from flask import current_app, has_request_context, request, url_for

logger = logging.getLogger(__name__)


def is_configured() -> bool:
    return bool(current_app.config.get("TELEGRAM_BOT_TOKEN"))


def _base_url() -> str:
    configured = (current_app.config.get("PUBLIC_BASE_URL") or "").strip()
    if configured:
        return configured.rstrip("/")
    if has_request_context():
        return request.url_root.rstrip("/")
    return ""


def app_url(endpoint: str, **values) -> str:
    if has_request_context():
        path = url_for(endpoint, **values)
    else:
        path = current_app.url_map.bind("").build(endpoint, values=values)
    base = _base_url()
    return f"{base}{path}" if base else path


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


def send_message(chat_id: str, text: str) -> bool:
    token = current_app.config.get("TELEGRAM_BOT_TOKEN")
    if not token or not chat_id:
        return False

    endpoint = current_app.config.get("TELEGRAM_API_URL", "https://api.telegram.org")
    url = f"{endpoint.rstrip('/')}/bot{token}/sendMessage"
    data = urllib.parse.urlencode(
        {"chat_id": str(chat_id), "text": text[:4096], "disable_web_page_preview": "false"}
    ).encode("utf-8")
    request_obj = urllib.request.Request(
        url,
        data=data,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(
            request_obj, timeout=current_app.config.get("TELEGRAM_TIMEOUT", 5)
        ) as response:
            result = json.loads(response.read().decode("utf-8"))
        if not result.get("ok"):
            logger.warning("Telegram API rejected sendMessage: %s", result)
            return False
        return True
    except Exception:
        logger.exception("Telegram notification delivery failed")
        return False


def send_notification(user, type_: str, title: str, body: str = "", payload=None) -> bool:
    if not user or not getattr(user, "telegram_notifications_enabled", False):
        return False
    chat_id = (getattr(user, "telegram_chat_id", None) or "").strip()
    if not chat_id or not is_configured():
        return False

    link = notification_link(type_, payload)
    parts = [title]
    if body:
        parts.append(body)
    if link:
        parts.extend(["", f"Открыть в Team Compass: {link}"])
    return send_message(chat_id, "\n".join(parts))
