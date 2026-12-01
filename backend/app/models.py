from datetime import date, datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Date,
    DateTime,
    ForeignKey,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    false,
    func,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from .db import Base

# המקורות שמשימה יכולה לבוא מהם. ``meeting-agent`` הוא סוכן הפגישות
# (פרויקט נפרד) שדוחף לכאן את המשימות שאליחי קיבל על עצמו בפגישת לקוח.
# זרם נפרד ולא ``claude`` כללי, כדי שאפשר יהיה לדעת מה הסוכן יצר, לספור,
# ולנקות אחריו טעות בלי לפגוע במשימות אחרות
TASK_SOURCES = ("whatsapp", "screen", "dashboard", "email", "claude", "meeting-agent")

client_family_links = Table(
    "client_family_links",
    Base.metadata,
    Column("client_id", ForeignKey("clients.id", ondelete="CASCADE"), primary_key=True),
    Column("family_id", ForeignKey("client_families.id", ondelete="RESTRICT"), primary_key=True),
)


class TimestampMixin:
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), onupdate=func.now(), nullable=False
    )


# --- רשימות שניתנות לעריכה מהדשבורד ---


class ClientFamily(Base):
    """משפחת לקוחות: יעדים, עסק פרטי, נדל"ן..."""

    __tablename__ = "client_families"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


class Domain(Base):
    """תחום של משימה או פרויקט: לקוחות, כספים, שיווק ומכירות..."""

    __tablename__ = "domains"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # משימה בתחום הזה חייבת להיות משויכת ללקוח
    requires_client: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class TaskType(Base):
    """סוג משימה: טלפון, פגישה, מחשב..."""

    __tablename__ = "task_types"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    sort_order: Mapped[int] = mapped_column(Integer, default=0, nullable=False)


# --- ישויות ---


class Client(TimestampMixin, Base):
    __tablename__ = "clients"

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    phone: Mapped[str | None] = mapped_column(String(30))
    email: Mapped[str | None] = mapped_column(String(200))
    # ת"ז של עוסק פטור או מורשה, או ח"פ של חברה ועמותה
    tax_id: Mapped[str | None] = mapped_column(String(20))
    # כתובת מלאה בשדה חופשי אחד: רחוב, יישוב ומיקוד
    address: Mapped[str | None] = mapped_column(String(300))
    notes: Mapped[str | None] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    families: Mapped[list[ClientFamily]] = relationship(
        secondary=client_family_links, order_by=ClientFamily.sort_order, lazy="selectin"
    )


class Project(TimestampMixin, Base):
    __tablename__ = "projects"
    __table_args__ = (CheckConstraint("status IN ('active', 'done')", name="project_status"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    name: Mapped[str] = mapped_column(String(200), nullable=False)
    domain_id: Mapped[int] = mapped_column(ForeignKey("domains.id", ondelete="RESTRICT"), nullable=False)
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"))
    description: Mapped[str | None] = mapped_column(Text)
    due_date: Mapped[date | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="active", nullable=False)


class Task(TimestampMixin, Base):
    __tablename__ = "tasks"
    __table_args__ = (
        CheckConstraint("status IN ('open', 'done')", name="task_status"),
        CheckConstraint("priority IN ('today', 'tomorrow', 'week', 'later')", name="task_priority"),
        # ⚠️ ``screen`` הוא הצ'אט שבמסך הוואטסאפ, ולא הדשבורד: המשימה
        # נוצרה מתוך שיחה עם הבוט, רק לא מהטלפון. ``dashboard`` נשאר
        # מה שנוצר בטופס
        CheckConstraint(
            "source IN (" + ", ".join(f"'{s}'" for s in TASK_SOURCES) + ")", name="task_source"
        ),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="open", nullable=False)
    done_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # רשות. הבוט שומר מיד את מה שהבין, ומשימה בלי תחום מופיעה בדשבורד
    # כ"ללא תחום" ומחכה לשיוך. עדיף מלעצור את המשתמש באמצע
    domain_id: Mapped[int | None] = mapped_column(ForeignKey("domains.id", ondelete="RESTRICT"))
    task_type_id: Mapped[int | None] = mapped_column(ForeignKey("task_types.id", ondelete="RESTRICT"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    due_date: Mapped[date | None] = mapped_column(Date)
    reminder_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # מתי התזכורת נשלחה בוואטסאפ. מונע שליחה כפולה
    reminder_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    priority: Mapped[str] = mapped_column(String(10), default="week", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    # מאיפה המשימה הגיעה. מחרוזת ולא בוליאני, כדי שמקור נוסף — מייל,
    # קלוד — יהיה ערך נוסף ולא שינוי מבני
    source: Mapped[str] = mapped_column(String(20), default="dashboard", nullable=False)
    # היום שבו נקבעה מסגרת הזמן. לפיו הלולאה מעבירה "מחר" ל"היום" ביום שאחרי
    priority_set_on: Mapped[date | None] = mapped_column(Date)
    # ההתחייבות החוזרת שיצרה את המשימה. ריק במשימה רגילה
    recurrence_id: Mapped[int | None] = mapped_column(
        ForeignKey("recurrences.id", ondelete="SET NULL")
    )
    # המייל שממנו נוצרה המשימה (שלב 4-5). ⚠️ **מזהה בלבד ולא תוכן** —
    # ממנו נבנה הקישור חזרה לג'ימייל, והמייל עצמו נקרא מגוגל בכל פעם
    email_message_id: Mapped[str | None] = mapped_column(String(100))
    # מזהה חיצוני יציב של מי שיצר את המשימה, למשל
    # ``meeting:שלמה-כהן:2026-12-01`` מסוכן הפגישות. ⚠️ **ייחודי** — זה מה
    # שהופך כתיבה חוזרת לבלתי מזיקה: ריצה שנייה על אותה פגישה מקבלת את
    # המשימה הקיימת ולא יוצרת שנייה. ריק בכל משימה שנוצרה כאן
    external_id: Mapped[str | None] = mapped_column(String(100), unique=True)


# --- כניסה לדשבורד ---


class LoginCode(Base):
    __tablename__ = "login_codes"

    id: Mapped[int] = mapped_column(primary_key=True)
    phone: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    code_hash: Mapped[str] = mapped_column(String(64), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    attempts: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class BotMessage(Base):
    """יומן ההודעות שהבוט טיפל בהן.

    שתי תפקידים: מונע טיפול כפול באותה הודעה (WAHA שולח את ה-webhook שוב
    כשהוא לא מקבל 200), ושומר את צריכת הטוקנים כדי שאפשר יהיה לראות עלות אמיתית.
    """

    __tablename__ = "bot_messages"
    __table_args__ = (
        CheckConstraint("channel IN ('whatsapp', 'screen')", name="bot_message_channel"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # מזהה ההודעה של וואטסאפ, כפי שהוא מגיע ב-payload.id. להודעה שנכתבה
    # במסך אין מזהה כזה, ולכן נכתב מזהה מלאכותי עם תחילית — העמודה
    # נשארת ייחודית, וזה מה שמונע טיפול כפול באותה הודעה
    wa_message_id: Mapped[str] = mapped_column(String(200), unique=True, nullable=False)
    # ‏whatsapp או screen. ⚠️⚠️ **המספור והאישור נפתרים מול ההודעה
    # הקודמת של אותו ערוץ בלבד.** בלי זה הודעה שנכתבה במסך הופכת
    # ל"הקודמת", ו"סיימתי 2" שהוקלד בוואטסאפ סוגר את המשימה הלא נכונה
    channel: Mapped[str] = mapped_column(
        String(20), nullable=False, server_default="whatsapp", default="whatsapp"
    )
    # הודעה שהמערכת יזמה: תזכורת, סיכום, התראה או תדריך. ⚠️ כל פותר
    # שמחפש את "ההודעה הקודמת" מדלג עליה — תזכורת שנחתה בין "למחוק?"
    # לבין "כן" הייתה מבטלת את האישור
    initiated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false(), default=False
    )
    # מתי המשתמש סימן שההתראה טופלה. ⚠️ סימון מפורש שלו, לא ניחוש של
    # המערכת: בלעדיו "התראות שלא טופלו" אינה יכולה להבדיל בין נשלח לפתוח
    handled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    body: Mapped[str | None] = mapped_column(Text)
    intent: Mapped[str | None] = mapped_column(String(40))
    reply: Mapped[str | None] = mapped_column(Text)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    # המשימות שהוצגו בתשובה, לפי הסדר, מופרדות בפסיק. כך "סיימתי 3" יודע למה הכוונה
    listed_task_ids: Mapped[str | None] = mapped_column(Text)
    # המיילים שהוצגו, לפי הסדר, מופרדים בפסיק. כך "תראה לי את 2" יודע למה
    # הכוונה. ⚠️ עמודה נפרדת ולא שימוש חוזר בזו שמעליה: מזהה מייל של גוגל
    # הוא מחרוזת ולא מספר שלם. ⚠️ **רק המזהה** — שום תוכן מייל אינו נשמר
    listed_email_ids: Mapped[str | None] = mapped_column(Text)
    # העובדה שנרשמה לזיכרון בעקבות ההודעה, כדי ש"בטל" ידע למחוק אותה
    fact_id: Mapped[int | None] = mapped_column(ForeignKey("memory_facts.id", ondelete="SET NULL"))
    # ההתחייבות החוזרת שנרשמה בעקבות ההודעה, כדי ש"בטל" ידע לבטל אותה
    recurrence_id: Mapped[int | None] = mapped_column(
        ForeignKey("recurrences.id", ondelete="SET NULL")
    )
    # השאילתה שהמודל כתב, כפי שנכתבה. נשמרת תמיד — גם כשנדחתה וגם
    # כשנכשלה — כי זאת הדרך היחידה לראות אחר כך מה הבוט באמת ביקש לדעת
    query_sql: Mapped[str | None] = mapped_column(Text)
    # מצב המשימה לפני שהבוט שינה אותה, כ-JSON. כך "בטל" מחזיר שינוי במשימה
    # קיימת, ולא רק מוחק משימה חדשה
    undo_json: Mapped[str | None] = mapped_column(Text)
    # פעולה שהבוט שאל עליה ומחכה ל"כן", כ-JSON. ⚠️ האישור נאכף כאן ולא
    # במודל: "כן" מבצע רק את מה שרשום בהודעה הקודמת
    pending_json: Mapped[str | None] = mapped_column(Text)
    input_tokens: Mapped[int | None] = mapped_column(Integer)
    output_tokens: Mapped[int | None] = mapped_column(Integer)
    cached_tokens: Mapped[int | None] = mapped_column(Integer)
    error: Mapped[str | None] = mapped_column(Text)
    # בלוק הזיכרון המדויק שהוזרק לפרומפט. חובה לניפוי באגים: בלי זה
    # "למה הבוט החליט את זה?" הופך לשאלה בלי תשובה
    memory_used: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class ServiceToken(Base):
    """טוקן של תוכנה שכותבת לכאן בלי אדם מול המסך.

    הכניסה לדשבורד היא עוגיית סשן מקוד חד-פעמי בוואטסאפ, וזה בכוונה —
    אבל סוכן חיצוני רץ כתהליך רקע בלי דפדפן ובלי טלפון, ולכן הוא צריך
    דרך משלו. הטוקן מצומצם מאוד: ראה ``routers/service.py``.

    ⚠️ **נשמר כ-hash ולא כטקסט.** הערך עצמו נראה פעם אחת, כשהוא נוצר.
    """

    __tablename__ = "service_tokens"

    id: Mapped[int] = mapped_column(primary_key=True)
    # למי הטוקן, כדי שיהיה אפשר לדעת מי כתב ולבטל נקודתית
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    # המקור שיוטבע על משימות שהטוקן הזה יוצר. ⚠️ **נגזר מהטוקן ולא
    # מהגוף של הבקשה**, מאותו טעם שבגללו ``email`` נגזר ממזהה המייל:
    # המקור צריך לשקף את מה שבאמת קרה ולא את מה שהוצהר
    task_source: Mapped[str] = mapped_column(String(20), default="claude", nullable=False)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ביטול ולא מחיקה, כדי שיישאר תיעוד שהטוקן היה ומי ביטל אותו
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(primary_key=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    phone: Mapped[str] = mapped_column(String(30), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# --- זיכרון ארוך-טווח ---


class MemoryFact(TimestampMixin, Base):
    """עובדה אחת שהבוט יודע, במשפט אחד.

    בשלב 2ב עובדה נכנסת רק משתי דרכים ודאיות: הוראה ישירה בוואטסאפ
    ("תזכור ש…") או הקלדה בדשבורד. אין הסקה אוטומטית — היא נדחתה לשלב 6ב,
    כדי שהבוט לא ילמד שגיאות בשקט.

    שלושה שדות שמופיעים במפרט אינם כאן בכוונה: ``scope`` נגזר מ-client_id
    ומ-project_id ולכן היה כפול, ו-``confidence`` ו-``superseded_by`` משרתים
    רק הסקה. מחיקה מהדשבורד היא מחיקה אמיתית, ולא סטטוס — מה שנמחק נרשם
    ב-observations, אז שום אות ללמידה לא נאבד.
    """

    __tablename__ = "memory_facts"
    __table_args__ = (
        CheckConstraint("dimension BETWEEN 1 AND 9", name="memory_fact_dimension"),
        CheckConstraint("source IN ('bot', 'dashboard')", name="memory_fact_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # ‏1–9 לפי טבלת הממדים ב-SPEC-ASSISTANT.md, סעיף 2
    dimension: Mapped[int] = mapped_column(Integer, nullable=False)
    # כששניהם ריקים העובדה היא עליך עצמך
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="CASCADE"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="CASCADE"))
    content: Mapped[str] = mapped_column(Text, nullable=False)
    source: Mapped[str] = mapped_column(String(20), nullable=False)


class Observation(Base):
    """יומן אירועים גולמי, לכתיבה בלבד.

    ‏⚠️ אף אחד לא קורא את הטבלה הזאת בשלב 2ב, וזה לא פספוס. היא נכתבת מהיום
    כדי שכששלב 6ב יגיע יהיה ממה להסיק דפוסים — "אתה דוחה משימות מחשב ארבע
    פעמים בממוצע" — על חודשים של היסטוריה אמיתית. בוט שרץ חצי שנה בלי לתעד
    זרק חצי שנה של למידה, ואת הזמן הזה אי אפשר לקנות בחזרה.
    """

    __tablename__ = "observations"

    id: Mapped[int] = mapped_column(primary_key=True)
    # task_created, task_done, task_postponed, task_reclassified, fact_added...
    kind: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    # bot, dashboard, או system — פעולה שהמערכת עשתה לבד, בלי שאף אחד ביקש
    source: Mapped[str] = mapped_column(String(20), nullable=False)
    task_id: Mapped[int | None] = mapped_column(ForeignKey("tasks.id", ondelete="SET NULL"))
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="SET NULL"))
    detail: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now(), nullable=False
    )


# --- התחייבויות חוזרות ---


class Recurrence(TimestampMixin, Base):
    """התחייבות שחוזרת מעצמה: דוח מע"מ כל חודשיים, ביטוח כל שנה.

    נרשמת פעם אחת, ומייצרת **משימה אמיתית** בכל מחזור במקום להזיז תאריך
    באותה שורה. ככה נשמרת היסטוריה — אפשר לראות שהדוח אכן הוגש בכל מחזור,
    ושלב 6ב יוכל ללמוד איזו התחייבות אתה כל הזמן דוחה.

    התאריך הבא אינו שדה, בכוונה. הוא מחושב מ-``start_date`` ומ-``cycle``,
    ולכן אין נדידה: ‏31.1 בתוספת חודש הוא 28.2, אבל בתוספת שני חודשים הוא
    ‏31.3 ולא 28.3. שדה מתגלגל היה מאבד את ה-31 לנצח, אחרי פברואר אחד.
    """

    __tablename__ = "recurrences"
    __table_args__ = (
        CheckConstraint("interval_unit IN ('week', 'month', 'year')", name="recurrence_unit"),
        CheckConstraint("interval_count BETWEEN 1 AND 60", name="recurrence_count"),
        CheckConstraint("lead_days BETWEEN 0 AND 365", name="recurrence_lead"),
        CheckConstraint("priority IN ('today', 'tomorrow', 'week', 'later')", name="recurrence_priority"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    title: Mapped[str] = mapped_column(String(500), nullable=False)
    interval_unit: Mapped[str] = mapped_column(String(10), nullable=False)
    interval_count: Mapped[int] = mapped_column(Integer, default=1, nullable=False)
    # המחזור הראשון, והעוגן לכל החישובים הבאים
    start_date: Mapped[date] = mapped_column(Date, nullable=False)
    # כמה מחזורים כבר הפכו למשימה
    cycle: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # כמה ימים לפני התאריך להזכיר. בחידוש ביטוח זה כל העניין: ביום החידוש
    # עצמו אין יותר מה לעשות
    lead_days: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    # הסיווג עובר כמו שהוא לכל משימה שתיווצר
    domain_id: Mapped[int | None] = mapped_column(ForeignKey("domains.id", ondelete="RESTRICT"))
    task_type_id: Mapped[int | None] = mapped_column(
        ForeignKey("task_types.id", ondelete="RESTRICT")
    )
    client_id: Mapped[int | None] = mapped_column(ForeignKey("clients.id", ondelete="RESTRICT"))
    project_id: Mapped[int | None] = mapped_column(ForeignKey("projects.id", ondelete="RESTRICT"))
    priority: Mapped[str] = mapped_column(String(10), default="week", nullable=False)
    notes: Mapped[str | None] = mapped_column(Text)
    # כיבוי במקום מחיקה: ההתחייבות נגמרה, אבל המשימות שהיא יצרה נשארות
    active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    from_bot: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)


class GoogleCredential(TimestampMixin, Base):
    """החיבור לחשבון הגוגל. שורה אחת לכל היותר, או אפס כשאין חיבור.

    ‏⚠️ שני הטוקנים מוצפנים (``app/crypto.py``) ואינם קריאים במסד ולא
    בגיבוי. טוקן הרענון הוא הערך היקר: הוא לא פג מעצמו, ומי שמחזיק בו
    יכול להנפיק טוקני גישה עד שהחיבור יבוטל מצד גוגל.

    אין כאן ``user_id``: המערכת משרתת אדם אחד, בדיוק כמו ``owner_phone``.

    ``status`` הוא ``connected`` או ``disconnected``. ניתוק אינו מוחק את
    השורה בכוונה — ``last_error`` ו-``disconnected_notified_at`` הם מה
    שמאפשר להראות במסך *למה* נותק, ולשלוח על כך הודעה אחת בלבד.
    """

    __tablename__ = "google_credentials"
    __table_args__ = (
        CheckConstraint("status IN ('connected', 'disconnected')", name="google_status"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    # כתובת התיבה שחוברה. מוצגת במסך כדי שיהיה ברור איזה חשבון מחובר
    email: Mapped[str] = mapped_column(String(320), default="", nullable=False)
    refresh_token_enc: Mapped[str] = mapped_column(Text, nullable=False)
    access_token_enc: Mapped[str] = mapped_column(Text, default="", nullable=False)
    access_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ההרשאות שגוגל באמת נתנה, מופרדות ברווח. לא מה שביקשנו — המשתמש
    # יכול להוריד סימון במסך האישור, ואז פעולה עתידית תיכשל בלי הסבר
    scopes: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(20), default="connected", nullable=False)
    last_error: Mapped[str] = mapped_column(Text, default="", nullable=False)
    last_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ⚠️⚠️ **שתי החותמות האלה אינן נקראות יותר** (26.11.2026). הן מנעו
    # הכנה כפולה בזמן שהטיוטות חיו בזיכרון התהליך — ובדיוק הן גם מה
    # שמנע הכנה **מחדש** אחרי פריסה, לנצח. מאז ``email_drafts``
    # (מיגרציה 0019) השורה עצמה היא הזיכרון, והיא שורדת פריסה.
    # ⚠️ העמודות נשארות כדי לא למחוק נתון במיגרציה בלי צורך
    last_prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_reply_prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # ⚠️ באיזה יום כבר יצא הסיכום. בלעדיו הוא היה יוצא בכל סבב של
    # הלולאה באותה שעה, כלומר פעמיים בדקה במשך שעה
    last_digest_on: Mapped[date | None] = mapped_column(Date)
    # מתי יצאה ההודעה על הניתוק. קיים כדי שלא תצא שוב בכל סבב של הלולאה
    disconnected_notified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmailAlert(Base):
    """על מה הבוט כבר התריע (שלב 4-6).

    ⚠️⚠️ **בלי זה הבוט היה מתריע על אותו שרשור כל יום, לנצח.** התראה
    שחוזרת היא רעש, והמשתמש מפסיק לקרוא אותה.

    ⚠️ **מזהים בלבד ולא תוכן** — כמו ``listed_email_ids``.
    """

    __tablename__ = "email_alerts"
    __table_args__ = (
        CheckConstraint("kind IN ('waiting', 'silent')", name="email_alert_kind"),
        UniqueConstraint("thread_id", "kind", name="email_alert_once"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(100), nullable=False)
    # ‏waiting = מישהו מחכה לתשובה ממך; silent = מישהו לא ענה לך
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    alerted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EventBrief(Base):
    """על איזו פגישה הבוט כבר תדרך (שלב 4ב-3).

    ⚠️⚠️ **בלי זה התדריך היה יוצא בכל סבב** באותן 45 דקות שלפני
    הפגישה — תשע הודעות על פגישה אחת. אותו שיקול של ``EmailAlert``.

    ⚠️ **מזהה אירוע בלבד ולא תוכן** — תוכן היומן אינו משוקף למסד.
    """

    __tablename__ = "event_briefs"
    __table_args__ = (UniqueConstraint("event_id", name="event_brief_once"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    event_id: Mapped[str] = mapped_column(String(200), nullable=False)
    briefed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class EmailDraft(Base):
    """מה שהוכן מראש למייל אחד: פסק דין «דורש מענה», וטיוטות (שלב 4-7).

    ⚠️⚠️ **זו הטבלה היחידה בפרויקט ששומרת תוכן שנגזר ממייל.** עד
    26.11.2026 ההבטחה הייתה גורפת — «תוכן המיילים אינו נשמר בשרת» —
    והמשתמש הכריע במפורש להחליף אותה, אחרי שהוצגו לו החלופה (הכנה
    מחדש אחרי כל פריסה, בכמה סנטים) והמחיר: הניסוחים נכנסים גם
    לגיבוי היומי, שאינו מוצפן. ⚠️ **שני דפי המדיניות עודכנו בהתאם**,
    ו-``purge_drafts`` מוחק לפי גיל.

    ⚠️ **הטבלה אינה בהרשאות הקריאה של הבוט** (``assistant_ro``,
    מיגרציה 0009) ואינה ב-``SCHEMA_DOC``: מה שבמסד נמצא במרחק שורה
    אחת מהמודל, וטיוטה היא טקסט שאדם חיצוני השפיע עליו.

    ⚠️⚠️ **והיא גם הזיכרון שמונע הכנה כפולה.** עד כה המטמון היה
    בזיכרון התהליך וחותמת במסד מנעה הכנה מחדש — ולכן **פריסה מחקה את
    הטיוטות ושום דבר לא הכין אותן שוב, לנצח.** השורה כאן היא גם מה
    שמוכן וגם ההוכחה שכבר שולם עליו.
    """

    __tablename__ = "email_drafts"
    __table_args__ = (UniqueConstraint("message_id", name="email_draft_once"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    message_id: Mapped[str] = mapped_column(String(200), nullable=False)
    thread_id: Mapped[str] = mapped_column(String(200), nullable=False)
    # פסק הדין מהגוף: האם המייל מחכה לתשובה בכתב. ⚠️ **זה מה שחוסם את
    # המודל היקר** — בלעדיו היינו מנסחים תשובה גם לחשבונית
    needs_reply: Mapped[bool] = mapped_column(
        Boolean, nullable=False, server_default=false()
    )
    checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # שלוש ההצעות, כ-JSON. ⚠️ תוכן שנגזר מהמייל
    replies_json: Mapped[str | None] = mapped_column(Text)
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # טיוטת המשימה (כותרת, תאריך, תקציר). ⚠️ גם היא תוכן שנגזר מהמייל
    task_json: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
