"""טוקן שירות, מזהה חיצוני למשימה, ומקור ``meeting-agent``

שלושה שינויים שנולדו יחד מבקשה אחת: סוכן הפגישות (פרויקט נפרד, ראה
``SPEC-MEETING-AGENT.md``) צריך לדחוף לכאן משימות בלי אדם מול המסך.

‏1. **``service_tokens``** — הכניסה לדשבורד היא עוגיית סשן מקוד חד-פעמי
   בוואטסאפ, וסוכן רקע אינו יכול לקבל קוד בטלפון. ⚠️ **הטוקן נשמר כ-hash
   ולא כטקסט**, כמו ``auth_sessions.token_hash``. ``revoked_at`` ולא
   מחיקה, כדי שיישאר תיעוד שהטוקן היה.

‏2. **``tasks.external_id``, ייחודי** — זה הלב של הבקשה. סוכן עלול לרוץ
   פעמיים על אותה פגישה: תיקון סיכום, משימה מתוזמנת שנכפלה, ניסיון
   שנפל באמצע. ⚠️ **האינדקס הייחודי הוא מה שמכריע ולא בדיקה בקוד** —
   בדיקה בקוד נחלקת בין שני תהליכים שרצים יחד, ואינדקס לא.

‏3. **``meeting-agent`` נוסף לאילוץ ``task_source``** — אותה תבנית כמו
   ב-0008. זרם נפרד ולא ``claude`` כללי, כדי שאפשר יהיה לדעת מה הסוכן
   יצר, לספור, ולנקות אחריו טעות בלי לגעת במשימות אחרות.

⚠️ **``queries.SCHEMA_DOC`` עודכן יחד עם זה** — הוא טקסט חופשי שהמודל
כותב לפיו שאילתות, הוא אינו נגזר מהמודלים, ו-``tasks`` היא אחת משש
הטבלאות שבו. גם ``LABELS["source"]`` קיבל את הערך החדש בעברית.

Revision ID: 0020
Revises: 0019
"""

import sqlalchemy as sa
from alembic import op

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None

OLD_SOURCES = ("whatsapp", "dashboard", "email", "claude", "screen")
NEW_SOURCES = (*OLD_SOURCES, "meeting-agent")


def _source_constraint(allowed: tuple[str, ...]) -> None:
    values = ", ".join(f"'{v}'" for v in allowed)
    op.drop_constraint("task_source", "tasks", type_="check")
    op.create_check_constraint("task_source", "tasks", f"source IN ({values})")


def upgrade() -> None:
    op.create_table(
        "service_tokens",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("name", sa.String(length=100), nullable=False),
        sa.Column("token_hash", sa.String(length=64), nullable=False),
        sa.Column("task_source", sa.String(length=20), nullable=False, server_default="claude"),
        sa.Column("last_used_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.UniqueConstraint("name", name="service_tokens_name_key"),
        sa.UniqueConstraint("token_hash", name="service_tokens_token_hash_key"),
    )
    op.add_column("tasks", sa.Column("external_id", sa.String(length=100), nullable=True))
    op.create_unique_constraint("tasks_external_id_key", "tasks", ["external_id"])
    _source_constraint(NEW_SOURCES)


def downgrade() -> None:
    # משימות שהסוכן יצר אינן יכולות להישאר עם מקור שהאילוץ הישן אוסר.
    # הן נשארות — זאת עבודה אמיתית — ועוברות ל-``claude``, המקור הכללי
    # שממנו ``meeting-agent`` נפרד מראש
    op.execute("UPDATE tasks SET source = 'claude' WHERE source = 'meeting-agent'")
    _source_constraint(OLD_SOURCES)
    op.drop_constraint("tasks_external_id_key", "tasks", type_="unique")
    op.drop_column("tasks", "external_id")
    op.drop_table("service_tokens")
