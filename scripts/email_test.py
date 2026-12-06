"""Functional tests for the REST mail gateway and email account flows.
Run from the project root: python3 scripts/email_test.py
"""

import html as html_lib
import json
import os
import re
import shutil
import sys
import tempfile
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

TMP = tempfile.mkdtemp(prefix="team-compass-email-")
CAPTURED = []
TOKEN = "test-gateway-token"


class Gateway(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        payload = json.loads(self.rfile.read(length))
        CAPTURED.append((dict(self.headers), payload))
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *_args):
        pass


def assert_true(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


def confirmation_path(payload):
    match = re.search(r"/auth/confirm-email/([A-Za-z0-9_-]+)", payload["text"])
    assert_true(match is not None, "confirmation URL is included")
    return "/auth/confirm-email/" + match.group(1)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    os.environ["DATA_DIR"] = TMP
    os.environ["MAIL_GATEWAY_URL"] = f"http://127.0.0.1:{server.server_port}/mail"
    os.environ["MAIL_GATEWAY_TOKEN"] = TOKEN
    os.environ["PUBLIC_BASE_URL"] = "http://compass.example.local"
    os.environ["TELEGRAM_BOT_TOKEN"] = ""

    try:
        from app import create_app
        from app.helpers import notify
        from app.mail import app_url
        from app.models import User, db

        app = create_app()
        app.config.update(TESTING=True)
        client = app.test_client()

        response = client.post("/auth/register", data={
            "username": "alice", "display_name": "Alice", "email": "alice@example.com",
            "password": "secret123", "password2": "secret123",
        }, follow_redirects=False)
        assert_true(response.status_code == 302, "registration redirects to login")
        assert_true(len(CAPTURED) == 1, "registration sends one confirmation email")
        headers, payload = CAPTURED[-1]
        assert_true(set(payload) == {"to", "subject", "text", "html"}, "gateway JSON has exactly four required fields")
        assert_true(payload["to"] == "alice@example.com" and headers.get("Authorization") == f"Bearer {TOKEN}", "recipient and bearer token are sent")
        confirm_registration = confirmation_path(payload)

        response = client.post("/auth/login", data={"username": "alice", "password": "secret123"})
        assert_true(b"confirm" in response.data.lower() or b"email" in response.data.lower(), "unconfirmed user cannot log in")
        response = client.get(confirm_registration, follow_redirects=False)
        assert_true(response.status_code == 302, "registration confirmation succeeds")
        assert_true(client.post("/auth/login", data={"username": "alice", "password": "secret123"}).status_code == 302, "confirmed user can log in")
        assert_true(client.get(confirm_registration).status_code == 302, "confirmation token is one-time")

        with app.app_context():
            user = User.query.filter_by(username="alice").first()
            assert_true(user.email_verified_at is not None, "registration stores verified timestamp")
            user_id = user.id
            user.email_notifications_enabled = False
            db.session.commit()
        before = len(CAPTURED)
        with app.app_context():
            notify(user_id, "team_invite", "Приглашение", "Вас пригласили", {"team_id": 1})
        assert_true(len(CAPTURED) == before, "ordinary email notifications respect the off switch")

        response = client.post("/auth/settings/notifications", data={
            "email": "alice-new@example.com", "telegram_chat_id": "",
        }, follow_redirects=False)
        assert_true(response.status_code == 302 and len(CAPTURED) == before + 1, "email change confirmation is always sent")
        change_payload = CAPTURED[-1][1]
        change_path = confirmation_path(change_payload)
        with app.app_context():
            user = User.query.filter_by(username="alice").first()
            assert_true(user.email == "alice@example.com" and user.pending_email == "alice-new@example.com", "old email remains active before confirmation")
        client.get(change_path)
        with app.app_context():
            user = User.query.filter_by(username="alice").first()
            assert_true(user.email == "alice-new@example.com" and user.pending_email is None, "new email is saved after confirmation")

        from app.mail import send_email
        app.config["MAIL_GATEWAY_URL"] = ""
        with app.app_context():
            assert_true(send_email("nobody@example.com", "x", "x", "<p>x</p>") is False, "empty gateway disables email delivery")
        assert_true(len(CAPTURED) == before + 1, "empty gateway makes no additional request")
        with app.test_request_context("/"):
            assert_true(app_url("auth.login").startswith("http"), "request-context app URL is absolute")
        with app.app_context():
            assert_true(app_url("auth.login").startswith("http://compass.example.local"), "configured public app URL is used without request")
        print("ALL EMAIL TESTS PASSED")
    finally:
        server.shutdown()
        shutil.rmtree(TMP, ignore_errors=True)


if __name__ == "__main__":
    main()
