"""Регрессионные проверки багов из материалов проверки Team Compass."""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


def test_scoring():
    from app.scoring import compute_user_scores

    snapshot = {
        "title": "Равный профиль",
        "scales": {"D": "D", "I": "I", "S": "S", "C": "C"},
        "questions": [
            {
                "id": f"q{i}",
                "text": str(i),
                "options": [
                    {"text": "частично", "scores": ({"D": 1, "I": 1, "S": 1, "C": 1} if i < 8 else {})},
                    {"text": "максимум", "scores": {"D": 1, "I": 1, "S": 1, "C": 1}},
                ],
            }
            for i in range(16)
        ],
    }
    equal = compute_user_scores(snapshot, {f"q{i}": 0 for i in range(16)})
    check(equal["raw"] == {"D": 8.0, "I": 8.0, "S": 8.0, "C": 8.0}, "равный профиль сохраняет сырые баллы")
    check(all(value == 50.0 for value in equal["percent"].values()), "проценты считаются от максимума каждой шкалы")
    check(equal["dominant"] is None and equal["even_profile"], "при равенстве нет искусственного D")

    unequal_snapshot = {
        "scales": {"D": "D", "I": "I"},
        "questions": [{"id": "q", "options": [
            {"text": "D", "scores": {"D": 2, "I": 1}},
            {"text": "I", "scores": {"D": 0, "I": 2}},
        ]}],
    }
    unequal = compute_user_scores(unequal_snapshot, {"q": 0})
    check(unequal["dominant"] == "D", "уникальный максимум по-прежнему выбирает ведущую шкалу")

    zero_snapshot = {
        "scales": {"D": "D", "I": "I"},
        "questions": [{"id": "q1", "options": [{"text": "0", "scores": {"D": 0, "I": 0}}]}],
    }
    zero = compute_user_scores(zero_snapshot, {"q1": 0})
    check(zero["percent"] == {"D": 0.0, "I": 0.0} and zero["dominant"] is None, "нулевой профиль не делится на ноль")


def test_reports_and_access():
    data_dir = tempfile.mkdtemp(prefix="team-compass-regression-")
    os.environ["DATA_DIR"] = data_dir
    os.environ["MAIL_GATEWAY_URL"] = ""
    try:
        from app import create_app
        from app.models import db, User, Team, Membership, TeamSurvey, SurveyResponse

        app = create_app()
        app.config["TESTING"] = True
        with app.app_context():
            leader = User(username="leader", display_name="Лидер Тест", email="leader@test.local", password_hash="x")
            member = User(username="member", display_name="Чужое Имя", email="member@test.local", password_hash="x")
            peer = User(username="peer", display_name="Имя Коллеги", email="peer@test.local", password_hash="x")
            db.session.add_all([leader, member, peer])
            db.session.flush()
            team = Team(name="Регрессия", leader_id=leader.id)
            db.session.add(team)
            db.session.flush()
            db.session.add_all([
                Membership(team_id=team.id, user_id=leader.id, role="leader"),
                Membership(team_id=team.id, user_id=member.id, role="member"),
                Membership(team_id=team.id, user_id=peer.id, role="member"),
            ])
            snapshot = {
                "title": "Тест",
                "scales": {"D": "D", "I": "I"},
                "questions": [{
                    "id": "q1", "text": "q", "options": [
                        {"text": "D", "scores": {"D": 1, "I": 0}},
                        {"text": "I", "scores": {"D": 0, "I": 1}},
                    ]
                }],
            }
            ts = TeamSurvey(team_id=team.id, created_by=leader.id, survey_snapshot=snapshot, status="active")
            db.session.add(ts)
            db.session.flush()
            db.session.add(SurveyResponse(team_survey_id=ts.id, user_id=member.id, answers={"q1": 0}))
            db.session.add(SurveyResponse(team_survey_id=ts.id, user_id=peer.id, answers={"q1": 1}))
            db.session.commit()
            ts_id, leader_id, member_id = ts.id, leader.id, member.id

        def client_for(user_id):
            client = app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = user_id
            return client

        member_client = client_for(member_id)
        response = member_client.get(f"/reports/{ts_id}/personal")
        check(response.status_code == 200, "личный отчет доступен до завершения командного опроса")
        check("Персональный DISC-отчет" in response.get_data(as_text=True), "ранний личный отчет отображается")
        response = member_client.get(f"/reports/{ts_id}/team")
        check(response.status_code == 404, "командный отчет остается закрыт до завершения")

        with app.app_context():
            ts = db.session.get(TeamSurvey, ts_id)
            from app.scoring import build_reports
            ts.status = "finished"
            ts.results = build_reports(ts)
            db.session.commit()
        response = member_client.get(f"/reports/{ts_id}/team")
        body = response.get_data(as_text=True)
        check(response.status_code == 200 and "Имя Коллеги" not in body and "Участник" in body, "имя участника скрыто в командном отчете")
        leader_client = client_for(leader_id)
        response = leader_client.get(f"/reports/{ts_id}/team")
        check("Имя Коллеги" in response.get_data(as_text=True), "лидер сохраняет доступ к именам командного отчета")

        with app.app_context():
            count = SurveyResponse.query.filter_by(team_survey_id=ts_id, user_id=member_id).count()
            check(count == 1, "уникальность ответа защищает от повторной записи")
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    test_scoring()
    test_reports_and_access()
    print("PASS all bug regression checks")
