"""Reset a user's password from the application host.

Usage:
    python3 scripts/reset_user_password.py <username-or-email>
    python3 scripts/reset_user_password.py <username-or-email> --password 'new-secret'

The command is intentionally not an application role or HTTP endpoint. Access to it
is controlled by Linux permissions on the host/container.
"""
import argparse
import getpass
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def main():
    parser = argparse.ArgumentParser(description="Принудительно изменить пароль пользователя Team Compass")
    parser.add_argument("identifier", help="логин или почтовый адрес пользователя")
    parser.add_argument("--password", help="новый пароль (лучше не указывать, чтобы ввести его скрыто)")
    args = parser.parse_args()
    password = args.password or getpass.getpass("Новый пароль: ")
    if len(password) < 6:
        parser.error("пароль должен быть не короче 6 символов")

    from app import create_app
    from app.models import User, db

    app = create_app()
    with app.app_context():
        identifier = args.identifier.strip().lower()
        user = User.query.filter(
            (User.username == identifier) | (User.email == identifier)
        ).first()
        if user is None:
            print("Пользователь не найден.", file=sys.stderr)
            return 1
        user.set_password(password)
        db.session.commit()
        print(f"Пароль пользователя {user.username} изменен.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
