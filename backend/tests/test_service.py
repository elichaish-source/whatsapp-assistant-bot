"""נתיבי טוקן השירות — הגבול שבו סוכן חיצוני כותב לכאן.

הבדיקות כאן שומרות על שני דברים שונים: שהכתיבה עובדת, ו**שהטוקן אינו
פותח שום דבר מלבדה**. השנייה חשובה יותר — כתיבה שבורה מתגלה בניסיון
הראשון, והרשאה רחבה מדי לא מתגלה לעולם.
"""

import pytest
from sqlalchemy import select

from app.auth import create_service_token, revoke_service_token
from app.models import Client, ServiceToken, Task

PATHS = ("/api/service/clients", "/api/service/domains", "/api/service/task-types")


@pytest.fixture
def token(db):
    return create_service_token(db, "meeting-agent", "meeting-agent")


@pytest.fixture
def agent(anon, token):
    anon.headers["authorization"] = f"Bearer {token}"
    return anon


def _ids(client, path):
    return {item["name"]: item["id"] for item in client.get(path).json()}


def _client_id(agent, name="שלמה כהן"):
    """לקוח נוצר ישירות במסד: הטוקן בכוונה אינו יכול ליצור לקוחות.

    ‏get-or-create, כדי ששתי קריאות באותה בדיקה לא ייצרו שני לקוחות באותו שם.
    """
    from app.db import SessionLocal

    with SessionLocal() as db:
        entry = db.scalar(select(Client).where(Client.name == name))
        if entry is None:
            entry = Client(name=name)
            db.add(entry)
            db.commit()
        return entry.id


# --- מי נכנס ומי לא ---


def test_without_a_token_nothing_opens(anon):
    for path in PATHS:
        assert anon.get(path).status_code == 401, path
    assert anon.post("/api/service/tasks", json={"title": "x", "external_id": "y"}).status_code == 401


@pytest.mark.parametrize("header", ["Bearer not-a-real-token", "Basic abc", "abc", "Bearer ", ""])
def test_a_wrong_header_is_rejected(anon, header):
    anon.headers["authorization"] = header
    assert anon.get("/api/service/clients").status_code == 401


def test_a_revoked_token_stops_working(agent, db):
    assert agent.get("/api/service/clients").status_code == 200
    assert revoke_service_token(db, "meeting-agent") is True
    assert agent.get("/api/service/clients").status_code == 401
    # ביטול שני אומר שלא היה מה לבטל, ואינו יוצר טוקן חדש בטעות
    assert revoke_service_token(db, "meeting-agent") is False


def test_a_dashboard_session_is_not_a_service_token(client):
    """⚠️ עוגיית סשן אינה נכנסת בדלת הזאת, וזאת הפרדה מכוונת."""
    for path in PATHS:
        assert client.get(path).status_code == 401, path


def test_a_service_token_does_not_open_the_rest_of_the_api(anon, token):
    """⚠️ הבדיקה החשובה כאן: הטוקן אינו מפתח כללי."""
    anon.headers["authorization"] = f"Bearer {token}"
    assert anon.get("/api/tasks").status_code == 401
    assert anon.get("/api/clients").status_code == 401
    assert anon.get("/api/emails").status_code == 401
    assert anon.get("/api/memory/facts").status_code == 401
    assert anon.delete("/api/tasks/1").status_code == 401


def test_the_service_router_has_no_way_to_delete_or_edit(agent):
    """אין נתיב כזה — לא חסום בתנאי, אלא לא קיים."""
    assert agent.delete("/api/service/tasks/1").status_code in (404, 405)
    assert agent.put("/api/service/tasks/1", json={"title": "x"}).status_code in (404, 405)
    assert agent.post("/api/service/clients", json={"name": "חדש"}).status_code in (404, 405)


def test_using_the_token_records_when(agent, db):
    entry = db.scalar(select(ServiceToken).where(ServiceToken.name == "meeting-agent"))
    assert entry.last_used_at is None
    agent.get("/api/service/clients")
    db.expire_all()
    entry = db.scalar(select(ServiceToken).where(ServiceToken.name == "meeting-agent"))
    assert entry.last_used_at is not None


def test_a_token_source_must_be_a_known_source(db):
    with pytest.raises(ValueError):
        create_service_token(db, "אחר", "מקור-שלא-קיים")


# --- מה הטוקן רואה ---


def test_the_client_list_gives_a_name_and_an_id_and_nothing_else(agent):
    _client_id(agent)
    rows = agent.get("/api/service/clients").json()
    assert [row["name"] for row in rows] == ["שלמה כהן"]
    # ⚠️ טלפון, מייל, ח"פ וכתובת אינם יוצאים מכאן
    assert set(rows[0]) == {"id", "name", "is_active"}


def test_lookups_are_readable(agent):
    assert "לקוחות" in _ids(agent, "/api/service/domains")
    assert "פגישה" in _ids(agent, "/api/service/task-types")


# --- כתיבת משימה ---


def _payload(agent, **over):
    body = {
        "title": "שלמה כהן — משימות מפגישת 01/12",
        "notes": "1. לשלוח דף הנחיות כתיבה שיווקית",
        "domain_id": _ids(agent, "/api/service/domains")["לקוחות"],
        "client_id": _client_id(agent),
        "priority": "week",
        "due_date": "2026-12-08",
        "external_id": "meeting:שלמה-כהן:2026-12-01",
    }
    body.update(over)
    return body


def test_a_task_is_created_with_the_source_of_the_token(agent):
    r = agent.post("/api/service/tasks", json=_payload(agent))
    assert r.status_code == 201, r.text
    body = r.json()
    assert body["source"] == "meeting-agent"
    assert body["status"] == "open"
    assert body["priority"] == "week"
    assert body["notes"].startswith("1. לשלוח")


def test_the_same_external_id_returns_the_existing_task_and_does_not_add_one(agent, db):
    first = agent.post("/api/service/tasks", json=_payload(agent))
    assert first.status_code == 201
    again = agent.post("/api/service/tasks", json=_payload(agent, title="כותרת אחרת"))
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    # ⚠️ הקיימת מוחזרת כפי שהיא ואינה נדרסת: אולי אליחי כבר ערך אותה
    assert again.json()["title"] == first.json()["title"]
    assert len(db.scalars(select(Task)).all()) == 1


def test_a_different_meeting_is_a_different_task(agent, db):
    agent.post("/api/service/tasks", json=_payload(agent))
    r = agent.post("/api/service/tasks", json=_payload(agent, external_id="meeting:שלמה-כהן:2026-12-08"))
    assert r.status_code == 201
    assert len(db.scalars(select(Task)).all()) == 2


def test_a_task_without_an_external_id_is_refused(agent):
    body = _payload(agent)
    del body["external_id"]
    assert agent.post("/api/service/tasks", json=body).status_code == 422
    assert agent.post("/api/service/tasks", json=_payload(agent, external_id="")).status_code == 422


def test_the_declared_source_in_the_body_is_ignored(agent):
    """⚠️ המקור נגזר מהטוקן. שדה בגוף אינו משנה אותו."""
    r = agent.post("/api/service/tasks", json=_payload(agent, source="dashboard"))
    assert r.status_code == 201
    assert r.json()["source"] == "meeting-agent"


def test_an_email_id_from_a_service_token_is_dropped(agent):
    """``email_message_id`` אומר "נוצרה מהמייל הזה", וסוכן חיצוני אינו יודע על מיילים."""
    r = agent.post("/api/service/tasks", json=_payload(agent, email_message_id="19a3f2c"))
    assert r.status_code == 201
    assert r.json()["email_message_id"] is None
    assert r.json()["source"] == "meeting-agent"


def test_a_missing_client_is_refused_and_not_created(agent, db):
    r = agent.post("/api/service/tasks", json=_payload(agent, client_id=9999))
    assert r.status_code == 422
    assert "לקוח" in r.text
    assert db.scalars(select(Task)).all() == []


def test_the_clients_domain_still_requires_a_client(agent):
    body = _payload(agent)
    body["client_id"] = None
    assert agent.post("/api/service/tasks", json=body).status_code == 422


def test_a_task_from_the_agent_is_visible_in_the_dashboard(agent, client):
    """הנתיבים נפרדים, הנתונים לא: המשימה שהסוכן יצר היא משימה רגילה."""
    created = agent.post("/api/service/tasks", json=_payload(agent)).json()
    rows = client.get("/api/tasks").json()
    assert [row["id"] for row in rows] == [created["id"]]
    assert rows[0]["source"] == "meeting-agent"
    # ואליחי יכול לערוך ולסגור אותה כמו כל משימה
    assert client.patch(f"/api/tasks/{created['id']}/status", json={"status": "done"}).status_code == 200


# --- הקמת הלקוחות ---


def test_seeding_the_yeadim_clients_is_repeatable(db):
    from app import seed_yeadim_clients as seed

    created, linked = seed.seed(db, dry_run=False)
    assert (created, linked) == (len(seed.CLIENTS), len(seed.CLIENTS))
    names = {c.name for c in db.scalars(select(Client)).all()}
    assert "שלמה כהן" in names and "מוקד עבודה עברית" in names

    # ריצה שנייה אינה יוצרת כלום ואינה מקשרת שוב
    db.expire_all()
    assert seed.seed(db, dry_run=False) == (0, 0)
    assert len(db.scalars(select(Client)).all()) == len(seed.CLIENTS)


def test_seeding_does_not_duplicate_a_client_that_exists_under_a_fuller_name(db):
    """⚠️ המקרה האמיתי: "מירזה" אצל הסוכן מול "מירזה נאור אהרון בע״מ" כאן."""
    from app import seed_yeadim_clients as seed

    db.add(Client(name='שלמה כהן בע"מ'))
    db.commit()
    created, _ = seed.seed(db, dry_run=False)
    assert created == len(seed.CLIENTS) - 1
    names = [c.name for c in db.scalars(select(Client)).all()]
    assert 'שלמה כהן בע"מ' in names
    assert names.count("שלמה כהן") == 0


def test_a_dry_run_changes_nothing(db):
    from app import seed_yeadim_clients as seed

    seed.seed(db, dry_run=True)
    assert db.scalars(select(Client)).all() == []


def test_a_dry_run_reports_the_same_counts_as_the_real_run(db):
    """⚠️ ההרצה היבשה דיווחה "0 קישורים" דווקא כשכל 12 היו נקשרים.

    הסיבה: ללקוח חדש אין אובייקט בהרצה יבשה, ולכן ספירת הקישורים דילגה
    עליו. **סיכום שמדווח מספר שגוי גרוע מסיכום שלא קיים** — על פיו מחליטים
    אם להריץ באמת. זו אותה מלכודת של ``resultSizeEstimate``.
    """
    from app import seed_yeadim_clients as seed

    assert seed.seed(db, dry_run=True) == (len(seed.CLIENTS), len(seed.CLIENTS))
    db.expire_all()
    assert seed.seed(db, dry_run=False) == (len(seed.CLIENTS), len(seed.CLIENTS))


def test_the_seed_names_match_the_agent_exactly():
    """⚠️ שומר על מה שאי אפשר לבדוק מכאן: שהרשימה לא השתנתה בלי כוונה.

    השמות האלה הם המפתח שסוכן הפגישות מתאים לפיו. שינוי של אחד מהם
    מנתק את הלקוח הזה בשקט, והבדיקה הזאת מכריחה לעשות את זה במפורש.
    """
    from app import seed_yeadim_clients as seed

    assert [name for name, _ in seed.CLIENTS] == [
        "שלמה כהן",
        "אלי חיון",
        "נתנאל אברהם עמר",
        "דן אלנקווה",
        "דודי לנציצקי",
        "בנימין טייב ויניב כהן",
        "שלמה ופייגא פריד",
        "גיא לוי",
        "פייגי ויסבוים",
        "יוסף שלמה",
        "אהרון סירקין",
        "מוקד עבודה עברית",
    ]
