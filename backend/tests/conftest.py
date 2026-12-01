import os

import pytest

TEST_DB = os.environ.get("TEST_DATABASE_URL")
if not TEST_DB:
    pytest.skip("TEST_DATABASE_URL לא מוגדר", allow_module_level=True)

os.environ["DATABASE_URL"] = TEST_DB
os.environ["OWNER_PHONE"] = "972501234567"
os.environ["OWNER_LID"] = "111222333444555"
os.environ["COOKIE_SECURE"] = "false"
os.environ["WAHA_WEBHOOK_HMAC_KEY"] = "test-hmac-key"
# ללא מפתח Claude, כך שאף בדיקה לא תקרא ל-API בתשלום
os.environ["ANTHROPIC_API_KEY"] = ""
# חיבור גוגל מוגדר בבדיקות. אף בדיקה לא פונה לגוגל באמת — הקריאות
# מוחלפות ב-monkeypatch — אבל בלי הערכים האלה הנתיבים מחזירים 503
os.environ["DOMAIN"] = "test.example.com"
os.environ["GOOGLE_CLIENT_ID"] = "test-client-id"
os.environ["GOOGLE_CLIENT_SECRET"] = "test-client-secret"
os.environ["GOOGLE_TOKEN_KEY"] = "test-token-key"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import text  # noqa: E402

from app import notify, waha  # noqa: E402
from app.db import Base, SessionLocal, engine  # noqa: E402

# ⚠️ הייבוא נחוץ כדי ש-``Base.metadata`` יכיר את כל הטבלאות לפני
# שהניקוי נגזר ממנו
from app import models  # noqa: E402,F401
from app.main import app  # noqa: E402

OWNER = "972501234567"


@pytest.fixture(scope="session", autouse=True)
def migrated():
    cfg = Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(os.path.dirname(__file__), "..", "alembic"))
    command.downgrade(cfg, "base")
    command.upgrade(cfg, "head")


# ⚠️⚠️ **רשימות הייחוס שהמיגרציה זורעת, ושחייבות לשרוד את הניקוי.**
# המשפחות, התחומים וסוגי המשימה נזרעים פעם אחת במיגרציה, ובדיקות
# שלמות מסתמכות עליהם (``test_data.py::test_seeded_lists``).
SEEDED = {"alembic_version", "client_families", "domains", "task_types"}


@pytest.fixture(autouse=True)
def clean_db():
    """⚠️⚠️ **מה שמתנקה נגזר מהמודלים, ומה שנשאר כתוב במפורש.**

    עד 26.11.2026 הכיוון היה הפוך — רשימת הטבלאות לניקוי נכתבה ביד —
    ו-``email_drafts``, טבלה חדשה שהקוד שלה **מבצע commit**, לא נוקתה
    בין בדיקות. שתים-עשרה בדיקות נפלו, ו⚠️ **השגיאות לא רמזו על זה
    כלל:** הן נראו כאילו ההכנה רצה פעמיים, כי שורה מבדיקה קודמת
    הייתה עדיין שם. בכיוון הזה טבלה חדשה מתנקה מעצמה, ומה שצריך
    לשרוד נאמר בשמו.
    """
    tables = ", ".join(
        f'"{table.name}"'
        for table in Base.metadata.sorted_tables
        if table.name not in SEEDED
    )
    with engine.begin() as conn:
        conn.execute(text(f"TRUNCATE {tables} RESTART IDENTITY CASCADE"))


@pytest.fixture(autouse=True)
def clear_triage_cache():
    """⚠️ מטמון הסיווג חי בזיכרון המודול ועובר בין בדיקות אם לא מאפסים.

    בלי זה בדיקה שמחזירה "סונן" על מזהה מסוים הייתה מזהמת כל בדיקה
    אחרת שמשתמשת באותו מזהה.
    """
    from app import gmail

    gmail.clear_triage_cache()
    yield
    gmail.clear_triage_cache()


@pytest.fixture
def sent(monkeypatch):
    messages = []
    monkeypatch.setattr(waha, "send_text", lambda phone, body: messages.append((phone, body)))
    return messages


@pytest.fixture
def pushed(monkeypatch):
    """תופס את התראות הפוש. לא autouse: בלי נושא מוגדר אין פוש בכלל."""
    calls = []
    monkeypatch.setattr(
        notify,
        "send",
        lambda message, title, click=None: calls.append((title, message)),
    )
    return calls


@pytest.fixture
def db():
    session = SessionLocal()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def anon():
    return TestClient(app)


@pytest.fixture
def client(sent):
    c = TestClient(app)
    c.post("/api/auth/request-code", json={"phone": OWNER})
    code = sent[-1][1].split(": ")[1][:6]
    assert c.post("/api/auth/verify", json={"phone": OWNER, "code": code}).status_code == 200
    return c
