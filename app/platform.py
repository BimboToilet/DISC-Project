import secrets
from collections import Counter
from datetime import timedelta
from functools import wraps

from flask import Blueprint, flash, redirect, render_template, request, session, url_for

from .models import (
    Membership,
    Message,
    Notification,
    SurveyResponse,
    Team,
    TeamSurvey,
    User,
    db,
)
from .time_utils import now_local

platform_bp = Blueprint("platform", __name__, url_prefix="/dashboard")


def _configured_passwords():
    """Parse LABEL=PASSWORD entries from PLATFORM_DASHBOARD_PASSWORDS."""
    result = []
    from flask import current_app
    raw = current_app.config.get("PLATFORM_DASHBOARD_PASSWORDS", "")
    for item in raw.split(","):
        item = item.strip()
        if not item:
            continue
        if "=" in item:
            label, password = item.split("=", 1)
        else:
            label, password = f"access-{len(result) + 1}", item
        label, password = label.strip(), password.strip()
        if label and password:
            result.append((label, password))
    return result


def _authenticate(password):
    for label, configured in _configured_passwords():
        if secrets.compare_digest(password, configured):
            return {"label": label}
    return None


def dashboard_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("platform_dashboard_access"):
            return redirect(url_for("platform.dashboard"))
        return view(*args, **kwargs)
    return wrapped


def _activity_item(when, kind, text):
    return {"when": when, "kind": kind, "text": text}


def _dashboard_data():
    now = now_local()
    since_30 = now - timedelta(days=30)
    users = User.query.order_by(User.created_at.desc()).all()
    teams = Team.query.order_by(Team.created_at.desc()).all()
    active_surveys = TeamSurvey.query.filter_by(status="active").count()
    finished_surveys = TeamSurvey.query.filter_by(status="finished").count()
    verified_users = User.query.filter(User.email_verified_at.isnot(None)).count()

    events = []
    for user in users[:30]:
        events.append(_activity_item(user.created_at, "user", f"Зарегистрирован пользователь {user.display_name}"))
    for team in teams[:30]:
        events.append(_activity_item(team.created_at, "team", f"Создана команда {team.name}"))
    for survey in TeamSurvey.query.order_by(TeamSurvey.created_at.desc()).limit(30).all():
        title = (survey.survey_snapshot or {}).get("title", "DISC-опрос")
        events.append(_activity_item(survey.created_at, "survey", f"Назначен опрос {title}"))
    for message in Message.query.order_by(Message.created_at.desc()).limit(30).all():
        events.append(_activity_item(message.created_at, "chat", "Новое сообщение в командном чате"))
    events.sort(key=lambda item: item["when"] or now, reverse=True)

    day_counts = Counter()
    for user in users:
        if user.created_at and user.created_at >= now - timedelta(days=14):
            day_counts[user.created_at.date()] += 1
    registration_series = []
    for offset in range(13, -1, -1):
        day = (now - timedelta(days=offset)).date()
        registration_series.append({"label": day.strftime("%d.%m"), "value": day_counts[day]})
    max_registrations = max((row["value"] for row in registration_series), default=0)

    return {
        "stats": {
            "users": len(users),
            "verified_users": verified_users,
            "new_users_30": sum(1 for user in users if user.created_at and user.created_at >= since_30),
            "teams": len(teams),
            "memberships": Membership.query.count(),
            "active_surveys": active_surveys,
            "finished_surveys": finished_surveys,
            "responses": SurveyResponse.query.count(),
            "notifications": Notification.query.count(),
        },
        "registration_series": registration_series,
        "max_registrations": max_registrations,
        "recent_activity": events[:15],
    }


@platform_bp.route("", methods=["GET", "POST"])
def dashboard():
    if request.method == "POST":
        password = request.form.get("password") or ""
        access = _authenticate(password)
        if access is None:
            flash("Неверный пароль доступа к дашборду.", "error")
            return render_template("platform/login.html"), 401
        session["platform_dashboard_access"] = access
        return redirect(url_for("platform.dashboard"))
    if not session.get("platform_dashboard_access"):
        return render_template("platform/login.html")
    return _render_dashboard()


@platform_bp.route("/logout", methods=["POST"])
def logout():
    session.pop("platform_dashboard_access", None)
    flash("Доступ к дашборду закрыт.", "success")
    return redirect(url_for("platform.dashboard"))


@platform_bp.route("/view")
@dashboard_required
def view_dashboard():
    return _render_dashboard()


def _render_dashboard():
    access = session.get("platform_dashboard_access") or {}
    return render_template(
        "platform/dashboard.html",
        access=access,
        **_dashboard_data(),
    )
