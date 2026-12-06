import hashlib
import re
import secrets
from flask import Blueprint, flash, g, redirect, render_template, request, session, url_for

from .helpers import get_current_user
from .mail import TOKEN_TTL, confirmation_email, is_configured, password_reset_email, token_expired
from .models import EmailVerificationToken, User, db
from .time_utils import now_local

auth_bp = Blueprint("auth", __name__, url_prefix="/auth")
EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def _normalize_email(value):
    return (value or "").strip().lower()


def _token_hash(raw):
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _new_verification_token(user, purpose, target_email):
    raw = secrets.token_urlsafe(32)
    db.session.add(EmailVerificationToken(
        user_id=user.id,
        token_hash=_token_hash(raw),
        purpose=purpose,
        target_email=target_email,
        expires_at=now_local() + TOKEN_TTL,
    ))
    return raw


def _email_is_available(email, user_id=None):
    query = User.query.filter((User.email == email) | (User.pending_email == email))
    if user_id is not None:
        query = query.filter(User.id != user_id)
    return query.first() is None


@auth_bp.before_app_request
def _load_user():
    g.user_id = session.get("user_id")


@auth_bp.route("/register", methods=["GET", "POST"])
def register():
    if get_current_user():
        return redirect(url_for("teams.dashboard"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        display_name = (request.form.get("display_name") or "").strip()
        email = _normalize_email(request.form.get("email"))
        password = request.form.get("password") or ""
        password2 = request.form.get("password2") or ""

        errors = []
        if not is_configured():
            errors.append("Регистрация временно недоступна: не настроен почтовый шлюз.")
        if not username or len(username) < 3:
            errors.append("Логин должен быть не короче 3 символов.")
        if not username.replace("_", "").replace(".", "").isalnum():
            errors.append("Логин может содержать только буквы, цифры, «_» и «.».")
        if not display_name:
            errors.append("Укажите имя (оно будет отображаться другим пользователям).")
        if not EMAIL_RE.match(email):
            errors.append("Укажите корректный адрес электронной почты.")
        if len(password) < 6:
            errors.append("Пароль должен быть не короче 6 символов.")
        if password != password2:
            errors.append("Пароли не совпадают.")
        if not errors and User.query.filter_by(username=username).first():
            errors.append("Пользователь с таким логином уже существует.")
        if not errors and not _email_is_available(email):
            errors.append("Пользователь с таким почтовым адресом уже существует.")
        if errors:
            for error in errors:
                flash(error, "error")
            return render_template("auth/register.html", username=username, display_name=display_name, email=email)

        user = User(username=username, display_name=display_name, email=email)
        user.set_password(password)
        db.session.add(user)
        db.session.flush()
        raw_token = _new_verification_token(user, "registration", email)
        db.session.commit()
        if confirmation_email(user, raw_token, email, "registration"):
            flash("Письмо отправлено. Подтвердите почтовый адрес, чтобы завершить регистрацию.", "success")
        else:
            flash("Не удалось отправить письмо подтверждения. Запросите его повторно.", "error")
        return redirect(url_for("auth.login"))
    return render_template("auth/register.html")


@auth_bp.route("/confirm-email/<token>")
def confirm_email(token):
    verification = EmailVerificationToken.query.filter_by(token_hash=_token_hash(token)).first()
    if verification is None or token_expired(verification):
        flash("Ссылка подтверждения недействительна или истекла.", "error")
        return redirect(url_for("auth.login"))
    user = db.session.get(User, verification.user_id)
    if user is None or verification.target_email not in {user.email, user.pending_email}:
        flash("Ссылка подтверждения недействительна.", "error")
        return redirect(url_for("auth.login"))
    verification.used_at = now_local()
    if verification.purpose == "registration":
        user.email_verified_at = now_local()
        db.session.commit()
        session["user_id"] = user.id
        flash("Регистрация завершена.", "success")
        return redirect(url_for("teams.dashboard"))
    if verification.purpose == "email_change" and user.pending_email == verification.target_email:
        user.email = user.pending_email
        user.pending_email = None
        user.email_verified_at = now_local()
        db.session.commit()
        flash("Новый почтовый адрес подтвержден и сохранен.", "success")
        return redirect(url_for("auth.notification_settings"))
    flash("Ссылка подтверждения больше не актуальна.", "error")
    return redirect(url_for("auth.notification_settings"))


@auth_bp.route("/resend-confirmation", methods=["GET", "POST"])
def resend_confirmation():
    email = _normalize_email(request.form.get("email") if request.method == "POST" else request.args.get("email"))
    if request.method == "POST" and is_configured() and EMAIL_RE.match(email):
        user = User.query.filter_by(email=email).first()
        if user and user.email_verified_at is None:
            raw_token = _new_verification_token(user, "registration", user.email)
            db.session.commit()
            confirmation_email(user, raw_token, user.email, "registration")
    if request.method == "POST":
        flash("Если аккаунт с таким почтовым адресом существует и еще не подтвержден, письмо отправлено.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/resend_confirmation.html", email=email)


@auth_bp.route("/forgot-password", methods=["GET", "POST"])
def forgot_password():
    if request.method == "POST":
        email = _normalize_email(request.form.get("email"))
        if is_configured() and EMAIL_RE.match(email):
            user = User.query.filter_by(email=email).first()
            if user and user.email_verified_at is not None:
                EmailVerificationToken.query.filter_by(
                    user_id=user.id, purpose="password_reset", used_at=None
                ).update({"used_at": now_local()}, synchronize_session=False)
                raw_token = _new_verification_token(user, "password_reset", user.email)
                db.session.commit()
                password_reset_email(user, raw_token)
        # Do not reveal whether an account exists or whether delivery succeeded.
        flash("Если подтвержденная учетная запись с таким почтовым адресом существует, письмо отправлено.", "success")
        return redirect(url_for("auth.login"))
    return render_template("auth/forgot_password.html")


@auth_bp.route("/reset-password/<token>", methods=["GET", "POST"])
def reset_password(token):
    verification = EmailVerificationToken.query.filter_by(
        token_hash=_token_hash(token), purpose="password_reset"
    ).first()
    user = db.session.get(User, verification.user_id) if verification else None
    valid = (
        verification is not None
        and not token_expired(verification)
        and user is not None
        and user.email_verified_at is not None
        and verification.target_email == user.email
    )
    if not valid:
        flash("Ссылка восстановления недействительна или истекла.", "error")
        return redirect(url_for("auth.login"))
    if request.method == "POST":
        password = request.form.get("password") or ""
        password2 = request.form.get("password2") or ""
        if len(password) < 6:
            flash("Пароль должен быть не короче 6 символов.", "error")
        elif password != password2:
            flash("Пароли не совпадают.", "error")
        else:
            user.set_password(password)
            verification.used_at = now_local()
            db.session.commit()
            session.clear()
            flash("Пароль изменен. Теперь можно войти с новым паролем.", "success")
            return redirect(url_for("auth.login"))
    return render_template("auth/reset_password.html")


@auth_bp.route("/login", methods=["GET", "POST"])
def login():
    if get_current_user():
        return redirect(url_for("teams.dashboard"))
    if request.method == "POST":
        username = (request.form.get("username") or "").strip().lower()
        password = request.form.get("password") or ""
        user = User.query.filter_by(username=username).first()
        if user is None or not user.check_password(password):
            flash("Неверный логин или пароль.", "error")
            return render_template("auth/login.html", username=username)
        if user.email_verified_at is None:
            flash("Сначала подтвердите почтовый адрес. При необходимости запросите письмо повторно.", "error")
            return render_template("auth/login.html", username=username)
        session["user_id"] = user.id
        session.permanent = True
        next_url = request.args.get("next")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect(url_for("teams.dashboard"))
    return render_template("auth/login.html")


@auth_bp.route("/logout", methods=["POST"])
def logout():
    session.clear()
    flash("Вы вышли из системы.", "success")
    return redirect(url_for("auth.login"))


@auth_bp.route("/settings/notifications", methods=["GET", "POST"])
def notification_settings():
    user = get_current_user()
    if user is None:
        return redirect(url_for("auth.login", next=request.path))

    if request.method == "POST":
        new_email = _normalize_email(request.form.get("email"))
        chat_id = (request.form.get("telegram_chat_id") or "").strip()
        telegram_enabled = request.form.get("telegram_notifications_enabled") == "on"
        email_enabled = request.form.get("email_notifications_enabled") == "on"
        errors = []
        if not EMAIL_RE.match(new_email):
            errors.append("Укажите корректный адрес электронной почты.")
        if chat_id and (len(chat_id) > 64 or not chat_id.lstrip("-").isdigit()):
            errors.append("Telegram chat_id должен быть числом.")
        if new_email != user.email and not _email_is_available(new_email, user.id):
            errors.append("Этот почтовый адрес уже используется другим пользователем.")
        if errors:
            for error in errors:
                flash(error, "error")
            return render_template("auth/notification_settings.html", user=user)
        user.telegram_chat_id = chat_id or None
        user.telegram_notifications_enabled = bool(chat_id) and telegram_enabled
        user.email_notifications_enabled = email_enabled
        if new_email != user.email:
            if not is_configured():
                flash("Почтовый адрес не изменен: не настроен почтовый шлюз.", "error")
                db.session.commit()
                return render_template("auth/notification_settings.html", user=user)
            user.pending_email = new_email
            raw_token = _new_verification_token(user, "email_change", new_email)
            db.session.commit()
            if confirmation_email(user, raw_token, new_email, "email_change"):
                flash("Письмо подтверждения отправлено. Новый почтовый адрес будет сохранен после подтверждения.", "success")
            else:
                flash("Не удалось отправить письмо. Текущий почтовый адрес оставлен без изменений.", "error")
        else:
            db.session.commit()
            flash("Настройки уведомлений сохранены.", "success")
        return redirect(url_for("auth.notification_settings"))
    return render_template("auth/notification_settings.html", user=user)
