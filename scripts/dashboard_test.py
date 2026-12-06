"""Functional tests for fixed-path password-only dashboard access."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


def main():
    with tempfile.TemporaryDirectory(prefix="team-compass-dashboard-") as data_dir:
        os.environ["DATA_DIR"] = data_dir
        os.environ["PLATFORM_DASHBOARD_PASSWORDS"] = "analyst=shared-secret,manager=another-secret"
        from app import create_app
        from app.models import User, db
        from app.time_utils import now_local

        app = create_app()
        app.config.update(TESTING=True)
        with app.app_context():
            user = User(username="regular", display_name="Regular User", email="regular@example.com", email_verified_at=now_local())
            user.set_password("regular-secret")
            db.session.add(user)
            db.session.commit()

        anonymous = app.test_client()
        check(anonymous.get("/dashboard").status_code == 200, "fixed dashboard path shows password form")
        check(anonymous.post("/dashboard", data={"password": "wrong"}).status_code == 401, "wrong dashboard password is rejected")

        first = app.test_client()
        check(first.post("/dashboard", data={"password": "shared-secret"}).status_code == 302, "first configured password opens dashboard")
        body = first.get("/dashboard").get_data(as_text=True)
        check("Дашборд активности платформы" in body, "configured password sees activity dashboard")
        check("Управление доступом" in body and "все пароли равноправны" in body.lower(), "dashboard has one access model")
        first.post("/dashboard/logout")
        check(first.get("/dashboard").status_code == 200, "logout returns to password form")

        second = app.test_client()
        check(second.post("/dashboard", data={"password": "another-secret"}).status_code == 302, "second configured password works equally")
        check(second.get("/dashboard/view").status_code == 200, "fixed dashboard view works after authentication")

        # Removing a credential from env immediately revokes it for subsequent requests.
        app.config["PLATFORM_DASHBOARD_PASSWORDS"] = "manager=another-secret"
        revoked = app.test_client()
        check(revoked.post("/dashboard", data={"password": "shared-secret"}).status_code == 401, "removed password is revoked")
        check(revoked.post("/dashboard", data={"password": "another-secret"}).status_code == 302, "remaining password still works")
        print("ALL DASHBOARD TESTS PASSED")


if __name__ == "__main__":
    main()
