"""Self-contained tests for the optional outbound Telegram integration.
The test never contacts Telegram: enabled delivery is verified against a local
HTTP mock server.
"""

import json
import os
import sqlite3
import sys
import tempfile
import threading
import urllib.parse
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))


class MockTelegramHandler(BaseHTTPRequestHandler):
    requests = []

    def do_POST(self):
        length = int(self.headers.get("Content-Length", 0))
        self.__class__.requests.append((self.path, self.rfile.read(length)))
        body = json.dumps({"ok": True, "result": {"message_id": 1}}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *args):
        pass


def fresh_app(data_dir, token="", api_url="", public_base_url=""):
    os.environ["DATA_DIR"] = data_dir
    for key, value in {
        "TELEGRAM_BOT_TOKEN": token,
        "TELEGRAM_API_URL": api_url,
        "PUBLIC_BASE_URL": public_base_url,
    }.items():
        if value:
            os.environ[key] = value
        else:
            os.environ.pop(key, None)
    from app import create_app

    return create_app()


def make_user(app, chat_id=None, enabled=False):
    from app.models import User, db

    with app.app_context():
        user = User(
            username="telegram_test_user",
            display_name="Telegram Test",
            email="telegram-test@example.local",
            email_verified_at=datetime.now(timezone.utc),
            telegram_chat_id=chat_id,
            telegram_notifications_enabled=enabled,
        )
        user.set_password("secret")
        db.session.add(user)
        db.session.commit()
        return user.id


def main():
    from app.helpers import notify
    from app.models import db

    with tempfile.TemporaryDirectory() as td:
        app = fresh_app(td)
        user_id = make_user(app)
        with app.app_context():
            notify(user_id, "info", "Без Telegram", "Остается внутри приложения.")
            db.session.commit()
        assert not MockTelegramHandler.requests
        print("PASS disabled without Telegram environment")

    server = HTTPServer(("127.0.0.1", 0), MockTelegramHandler)
    MockTelegramHandler.requests = []
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        with tempfile.TemporaryDirectory() as td:
            app = fresh_app(
                td,
                token="test-token",
                api_url=f"http://127.0.0.1:{server.server_port}",
                public_base_url="http://office.example.local",
            )
            user_id = make_user(app, chat_id="123456789", enabled=True)
            with app.app_context():
                notify(
                    user_id,
                    "survey_assigned",
                    "Новый опрос",
                    "Пройдите опрос.",
                    {"team_survey_id": 42},
                )
                db.session.commit()

            assert len(MockTelegramHandler.requests) == 1
            path, raw = MockTelegramHandler.requests[0]
            values = urllib.parse.parse_qs(raw.decode("utf-8"))
            assert path == "/bottest-token/sendMessage"
            assert values["chat_id"] == ["123456789"]
            assert "office.example.local/surveys/take/42" in values["text"][0]
            print("PASS Telegram sendMessage and LAN/VPN link")

            client = app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = user_id
            assert client.get("/auth/settings/notifications").status_code == 200
            invalid = client.post(
                "/auth/settings/notifications",
                data={"telegram_chat_id": "not-a-chat-id", "telegram_notifications_enabled": "on"},
            )
            assert invalid.status_code == 200
            assert "chat_id" in invalid.get_data(as_text=True)
            print("PASS Telegram settings page and validation")
    finally:
        server.shutdown()

    with tempfile.TemporaryDirectory() as td:
        app = fresh_app(td)
        with app.app_context():
            from app.models import User
            columns = {column.name for column in User.__table__.columns}
        assert {"email", "email_verified_at", "telegram_chat_id", "telegram_notifications_enabled"} <= columns
        print("PASS fresh database schema includes email and Telegram fields")

    print("All Telegram tests passed")


if __name__ == "__main__":
    main()
