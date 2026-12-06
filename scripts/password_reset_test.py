"""Functional tests for email and host-side password recovery."""
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
from datetime import timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

CAPTURED = []


class Gateway(BaseHTTPRequestHandler):
    def do_POST(self):
        length = int(self.headers.get("Content-Length", "0"))
        CAPTURED.append(json.loads(self.rfile.read(length)))
        self.send_response(202)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":true}')

    def log_message(self, *_args):
        pass


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


def reset_path(payload):
    match = re.search(r"/auth/reset-password/([A-Za-z0-9_-]+)", payload["text"])
    check(match is not None, "reset email contains one-time reset URL")
    return "/auth/reset-password/" + match.group(1)


def main():
    server = ThreadingHTTPServer(("127.0.0.1", 0), Gateway)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    with tempfile.TemporaryDirectory(prefix="team-compass-reset-") as data_dir:
        os.environ["DATA_DIR"] = data_dir
        os.environ["MAIL_GATEWAY_URL"] = f"http://127.0.0.1:{server.server_port}/mail"
        os.environ["MAIL_GATEWAY_TOKEN"] = "reset-test-token"
        os.environ["PUBLIC_BASE_URL"] = "http://compass.example.local"
        from app import create_app
        from app.models import EmailVerificationToken, User, db
        from app.time_utils import now_local

        app = create_app()
        app.config.update(TESTING=True)
        with app.app_context():
            user = User(username="forgotten", display_name="Forgotten", email="forgotten@example.com", email_verified_at=now_local())
            user.set_password("old-secret")
            db.session.add(user)
            db.session.commit()
            user_id = user.id

        client = app.test_client()
        response = client.post("/auth/forgot-password", data={"email": "forgotten@example.com"})
        check(response.status_code == 302 and len(CAPTURED) == 1, "forgot-password sends a reset email")
        payload = CAPTURED[-1]
        check(set(payload) == {"to", "subject", "text", "html"}, "reset email uses the four-field gateway contract")
        check(payload["to"] == "forgotten@example.com", "reset email is sent to the account email")
        path = reset_path(payload)
        check(client.get(path).status_code == 200, "valid reset URL opens the new-password form")
        check(client.post(path, data={"password": "new-secret", "password2": "different"}).status_code == 200, "mismatched replacement password is rejected")
        check(client.post(path, data={"password": "new-secret", "password2": "new-secret"}).status_code == 302, "valid replacement password is saved")
        check(client.post("/auth/login", data={"username": "forgotten", "password": "old-secret"}).status_code == 200, "old password no longer works")
        check(client.post("/auth/login", data={"username": "forgotten", "password": "new-secret"}).status_code == 302, "new password works")
        check(client.get(path).status_code == 302, "reset URL is one-time")

        with app.app_context():
            user = db.session.get(User, user_id)
            user.set_password("old-secret")
            db.session.commit()
        client.post("/auth/forgot-password", data={"email": "forgotten@example.com"})
        expired_path = reset_path(CAPTURED[-1])
        with app.app_context():
            token = EmailVerificationToken.query.filter_by(purpose="password_reset").order_by(EmailVerificationToken.id.desc()).first()
            token.expires_at = now_local() - timedelta(seconds=1)
            db.session.commit()
        check(client.get(expired_path).status_code == 302, "expired reset URL is rejected")

        cli_env = os.environ.copy()
        cli_env["MAIL_GATEWAY_URL"] = ""
        result = subprocess.run(
            [sys.executable, "scripts/reset_user_password.py", "forgotten", "--password", "host-secret"],
            cwd=os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            env=cli_env, capture_output=True, text=True,
        )
        check(result.returncode == 0 and "изменен" in result.stdout, "host CLI resets a user's password")
        host_client = app.test_client()
        check(host_client.post("/auth/login", data={"username": "forgotten", "password": "host-secret"}).status_code == 302, "host-reset password works")

        CAPTURED.clear()
        app.config["MAIL_GATEWAY_URL"] = ""
        response = client.post("/auth/forgot-password", data={"email": "forgotten@example.com"})
        check(response.status_code == 302 and not CAPTURED, "missing gateway does not make an HTTP email call")
    server.shutdown()
    print("ALL PASSWORD RESET TESTS PASSED")


if __name__ == "__main__":
    main()
