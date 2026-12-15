"""Проверки различий и ожидаемого содержимого трех типов отчетов."""
import os
import shutil
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))


def check(condition, message):
    if not condition:
        raise AssertionError(message)
    print("PASS", message)


def main():
    data_dir = tempfile.mkdtemp(prefix="team-compass-report-test-")
    os.environ["DATA_DIR"] = data_dir
    os.environ["MAIL_GATEWAY_URL"] = ""
    try:
        from app import create_app
        from app.models import (
            db,
            Membership,
            SurveyResponse,
            Team,
            TeamSurvey,
            User,
        )
        from app.scoring import build_reports

        app = create_app()
        app.config["TESTING"] = True
        with app.app_context():
            leader = User(
                username="report_leader",
                display_name="Лидер отчетов",
                email="report-leader@example.local",
                password_hash="x",
            )
            member = User(
                username="report_member",
                display_name="Участник отчетов",
                email="report-member@example.local",
                password_hash="x",
            )
            missing = User(
                username="report_missing",
                display_name="Не ответил",
                email="report-missing@example.local",
                password_hash="x",
            )
            db.session.add_all([leader, member, missing])
            db.session.flush()

            team = Team(name="Отчетная команда", leader_id=leader.id)
            db.session.add(team)
            db.session.flush()
            db.session.add_all([
                Membership(team_id=team.id, user_id=leader.id, role="leader"),
                Membership(team_id=team.id, user_id=member.id, role="member"),
                Membership(team_id=team.id, user_id=missing.id, role="member"),
            ])
            snapshot = {
                "title": "Проверка типов отчетов",
                "scales": {"D": "Доминирование", "I": "Влияние"},
                "questions": [{
                    "id": "q1",
                    "text": "Вопрос",
                    "options": [
                        {"text": "D", "scores": {"D": 2, "I": 0}},
                        {"text": "I", "scores": {"D": 0, "I": 2}},
                    ],
                }],
            }
            ts = TeamSurvey(
                team_id=team.id,
                created_by=leader.id,
                survey_snapshot=snapshot,
                status="finished",
                finished_reason="completed",
            )
            db.session.add(ts)
            db.session.flush()
            db.session.add_all([
                SurveyResponse(team_survey_id=ts.id, user_id=leader.id, answers={"q1": 0}),
                SurveyResponse(team_survey_id=ts.id, user_id=member.id, answers={"q1": 1}),
            ])
            db.session.flush()
            ts.results = build_reports(ts)
            db.session.commit()
            ts_id = ts.id
            leader_id = leader.id
            member_id = member.id

            results = ts.results
            personal = results["personal"][str(member_id)]
            team_report = results["team"]
            management = results["management"]

            check(set(personal) >= {"display_name", "scores", "style", "secondary_style", "submitted_at"},
                  "личный отчет содержит только персональный профиль участника")
            check(set(team_report) >= {"participants_count", "avg_percent", "dominant_distribution", "members"},
                  "командный отчет содержит агрегаты и обезличенный командный просмотр")
            check(set(management) >= {"participants_count", "avg_percent", "members", "insights", "non_participants"},
                  "управленческий отчет содержит аналитику и контроль участия")
            check("raw" in management["members"][0] and "vs_avg" in management["members"][0],
                  "управленческий отчет содержит сырые баллы и отклонение от среднего")
            check("raw" not in team_report["members"][0] and "vs_avg" not in team_report["members"][0],
                  "командный отчет не раскрывает управленские детали")
            check("Не ответил" in management["non_participants"],
                  "управленческий отчет показывает не прошедших опрос")

        def client_for(user_id):
            client = app.test_client()
            with client.session_transaction() as session:
                session["user_id"] = user_id
            return client

        member_client = client_for(member_id)
        personal_html = member_client.get(f"/reports/{ts_id}/personal")
        check(personal_html.status_code == 200, "личный отчет доступен участнику")
        check("Персональный DISC-отчет" in personal_html.get_data(as_text=True),
              "HTML личного отчета содержит персональный заголовок")

        team_html = member_client.get(f"/reports/{ts_id}/team")
        team_body = team_html.get_data(as_text=True)
        check(team_html.status_code == 200, "командный отчет доступен участнику")
        check("Распределение доминирующих стилей" in team_body and "Участники и их профили" in team_body,
              "HTML командного отчета содержит командные разделы")
        check("Аналитика и рекомендации" not in team_body and "ΔD" not in team_body,
              "HTML командного отчета не содержит управленческие разделы")
        check("Лидер отчетов" not in team_body and "Не ответил" not in team_body,
              "обычному участнику не раскрываются имена коллег и список неучастников")

        management_html = client_for(leader_id).get(f"/reports/{ts_id}/management")
        management_body = management_html.get_data(as_text=True)
        check(management_html.status_code == 200, "управленческий отчет доступен лидеру")
        check("Аналитика и рекомендации" in management_body and "Детальный разбор по участникам" in management_body,
              "HTML управленческого отчета содержит управленческие разделы")
        check("ΔD" in management_body and "Не прошли опрос: Не ответил" in management_body,
              "HTML управленческого отчета содержит отклонения и контроль участия")

        forbidden = member_client.get(f"/reports/{ts_id}/management")
        check(forbidden.status_code == 403, "управленческий отчет закрыт для обычного участника")
        print("PASS all report checks")
    finally:
        shutil.rmtree(data_dir, ignore_errors=True)


if __name__ == "__main__":
    main()
