"""טבלת ``email_drafts``: מה שהוכן מראש למייל, ושורד פריסה (שלב 4-7)

⚠️⚠️ **זה היפוך מכוון של ההבטחה «תוכן המיילים אינו נשמר בשרת».**
המשתמש הכריע במפורש ב-26.11.2026, אחרי שהוצגה לו החלופה (להכין מחדש
אחרי כל פריסה, בכמה סנטים לפריסה) והמחיר: ניסוחים שנגזרו ממיילים של
לקוחות יושבים בשרת, וגם בגיבוי היומי שאינו מוצפן. ⚠️ שני דפי
המדיניות עודכנו באותו שינוי, ויש מחיקה לפי גיל.

⚠️⚠️ **והטבלה היא התיקון עצמו ולא נוחות.** עד כה הטיוטות היו
במטמון שבזיכרון התהליך, וחותמת במסד מנעה הכנה מחדש — ולכן **כל פריסה
מחקה את מה שהוכן, והחותמת דאגה שזה לא יוכן שוב, לנצח.** מול התיבה
האמיתית זה נמדד: בלוג של 24 שעות הוכנה טיוטת מענה **אחת**, והמשתמש
חיכה שבע שניות בכל לחיצה.

⚠️ **הטבלה אינה נכנסת להרשאות הקריאה של הבוט** (``assistant_ro``,
מיגרציה 0009, שש טבלאות) ואינה ב-``SCHEMA_DOC``: טיוטה היא טקסט
שאדם חיצוני השפיע עליו, ומה שבמסד נמצא במרחק שורה אחת מהמודל.

Revision ID: 0019
Revises: 0018
"""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "email_drafts",
        sa.Column("id", sa.Integer(), primary_key=True),
        sa.Column("message_id", sa.String(length=200), nullable=False),
        sa.Column("thread_id", sa.String(length=200), nullable=False),
        sa.Column(
            "needs_reply", sa.Boolean(), nullable=False, server_default=sa.false()
        ),
        sa.Column("checked_at", sa.DateTime(timezone=True)),
        sa.Column("replies_json", sa.Text()),
        sa.Column("prepared_at", sa.DateTime(timezone=True)),
        sa.Column("task_json", sa.Text()),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        # ⚠️ **אחד לכל מייל, ברמת המסד ולא רק בקוד.** זה מה שהופך את
        # השורה ל"כבר שולם על זה" ולא רק ל"מוכן"
        sa.UniqueConstraint("message_id", name="email_draft_once"),
    )


def downgrade() -> None:
    op.drop_table("email_drafts")
