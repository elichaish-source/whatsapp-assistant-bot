"""שליחת תזכורות בזמן שנקבע למשימה, ויצירת המשימות של התחייבויות חוזרות.

לולאה אחת שרצה בתוך תהליך ה-backend ובודקת כל כמה שניות אם הגיע זמנה של
תזכורת. אין כאן תלות ברכיב חיצוני, והשרת מריץ תהליך uvicorn אחד, כך שאין
סיכון שתי לולאות ישלחו את אותה תזכורת.
"""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from .. import gauth, gmail, memory, notify, recurring, timeframe, waha
from ..auth import aware, now
from ..config import get_settings
from ..db import SessionLocal
from ..models import EmailAlert, Task
from . import briefs, outbox
from .actions import describe, now_local, to_local

log = logging.getLogger(__name__)

# תזכורת שזמנה עבר מזמן (למשל השרת היה כבוי) לא נשלחת, רק מסומנת כטופלה,
# כדי שהפעלה מחדש לא תציף את המשתמש בהודעות מהעבר
STALE_AFTER = timedelta(hours=12)

# פותח את הודעת הוואטסאפ, וגם הכותרת של התראת הפוש. קבוע ולא מחרוזת
# כתובה פעמיים, כי הפוש גוזר אותו מהטקסט כדי לא לומר "תזכורת" פעמיים
PREFIX = "תזכורת"


def due_reminders(db: Session, moment: datetime) -> list[Task]:
    return list(
        db.scalars(
            select(Task)
            .where(
                Task.status == "open",
                Task.reminder_at.is_not(None),
                Task.reminder_at <= moment,
                Task.reminder_sent_at.is_(None),
            )
            .order_by(Task.reminder_at)
        ).all()
    )


def reminder_text(db: Session, task: Task, moment: datetime | None = None) -> str:
    detail = describe(db, task)
    text = f"{PREFIX}: {task.title}"
    if task.recurrence_id and task.due_date and task.due_date < to_local(moment or now()).date():
        # בנדנוד אותה הודעה חוזרת כל יום. בלי הסימון הזה היא לא מסבירה למה
        text += " — עבר התאריך"
    return f"{text}\n{detail}" if detail else text


def ring(text: str) -> None:
    """הפעמון, אחרי שהודעת הוואטסאפ עצמה כבר יצאה.

    ‏⚠️ הכשל נבלע כאן בכוונה. אם הוא היה עולה למעלה, הסבב הבא היה שולח
    את אותה תזכורת שוב בוואטסאפ — וכפילות גרועה יותר מהתראה שלא הגיעה.
    """
    try:
        notify.send(text.removeprefix(f"{PREFIX}: "), title=PREFIX)
    except notify.NotifyError:
        log.exception("שליחת התראת פוש נכשלה")


def nags_again(task: Task, moment: datetime) -> bool:
    """האם לשלוח תזכורת נוספת מחר.

    רק להתחייבות חוזרת, וכל עוד לא עברו שבעה ימים מהתאריך. תזכורת אחת
    שנבלעה בין הודעות היא בדיוק איך מפספסים דוח שעולה כסף.
    """
    if task.recurrence_id is None or task.due_date is None:
        return False
    return to_local(moment).date() < task.due_date + timedelta(days=recurring.NAG_DAYS)


def send_due_reminders(db: Session, moment: datetime | None = None) -> int:
    """שולח את כל התזכורות שהגיע זמנן ומחזיר כמה נשלחו."""
    moment = moment or now()
    phone = get_settings().owner_phone
    sent = 0

    for task in due_reminders(db, moment):
        # תזכורת של התחייבות חוזרת לא מתיישנת: חידוש ביטוח רלוונטי גם אם
        # השרת היה כבוי אתמול, בעוד "תזכיר לי בעוד עשר דקות" לא
        stale = task.recurrence_id is None and aware(task.reminder_at) < moment - STALE_AFTER
        if not stale and phone:
            text = reminder_text(db, task, moment)
            try:
                # ⚠️ המפתח כולל את הרגע, כי הנדנוד שולח על אותה משימה
                # שוב מחר — ושתי התזכורות הן שתי הודעות ביומן
                outbox.send(
                    phone, text, outbox.REMINDER, f"task-{task.id}-{moment:%Y%m%d%H%M}"
                )
                sent += 1
                # מתי יצאה תזכורת, כדי שאפשר יהיה ללמוד מתי היא עובדת
                memory.observe(
                    "reminder_sent",
                    "bot",
                    task_id=task.id,
                    client_id=task.client_id,
                    detail=task.title,
                )
                # אחרי הספירה והיומן: הפוש לא משנה אם התזכורת נשלחה
                ring(text)
            except waha.WahaError:
                # לא מסמנים כנשלח, כדי שהסבב הבא ינסה שוב
                log.exception("שליחת תזכורת למשימה %s נכשלה", task.id)
                continue
        task.reminder_sent_at = moment
        if not stale and nags_again(task, moment):
            # הנדנוד: עוד תזכורת מחר, עד שתסמן בוצע או עד שייגמר החלון
            task.reminder_at = moment + timedelta(days=1)
            task.reminder_sent_at = None
        db.commit()

    return sent


async def reminder_loop() -> None:
    interval = get_settings().reminder_poll_seconds
    while True:
        try:
            await asyncio.to_thread(_tick)
        except Exception:  # noqa: BLE001 - הלולאה חייבת לשרוד כל תקלה
            log.exception("סבב תזכורות נכשל")
        await asyncio.sleep(interval)


def _tick() -> None:
    db = SessionLocal()
    try:
        try:
            # "מחר" שנקבע ביום קודם הוא "היום" מעכשיו. לפני התזכורות, כדי
            # שהמשימה תופיע בתיוג הנכון באותו סבב
            timeframe.roll_tomorrow(db, now_local().date())
            # ואחריו לפי תאריך היעד: מה שהתקרב עולה מסגרת
            timeframe.roll_due(db, now_local().date())
        except Exception:  # noqa: BLE001 - תקלה בהתגלגלות לא עוצרת תזכורות
            log.exception("התגלגלות מסגרת הזמן נכשלה")
            db.rollback()
        try:
            recurring.materialize(db, now_local())
        except Exception:  # noqa: BLE001 - תקלה בחוזרות לא עוצרת תזכורות
            log.exception("יצירת משימות מהתחייבויות חוזרות נכשלה")
            db.rollback()
        send_due_reminders(db)
        try:
            watch_google(db)
        except Exception:  # noqa: BLE001 - תקלה בבדיקת גוגל לא עוצרת כלום
            log.exception("בדיקת החיבור לגוגל נכשלה")
            db.rollback()
        try:
            # ⚠️ שליפה אחת מגוגל לשניהם: החימום מחזיר את השורות
            # המסווגות, וההכנה רוכבת עליהן. בלי זה ההכנה הייתה שולפת
            # את התיבה בכל טיק, כלומר פעמיים בדקה
            triaged = warm_mail_screen(db)
            if triaged:
                prepare_drafts(db, triaged)
        except Exception:  # noqa: BLE001 - חימום והכנה הם נוחות, לא תלות
            log.exception("חימום המסך או הכנת הטיוטות נכשלו")
            db.rollback()
        try:
            send_mail_digest(db)
        except Exception:  # noqa: BLE001 - הסיכום הוא נוחות, לא תלות
            log.exception("סיכום המיילים נכשל")
            db.rollback()
        try:
            brief_before_meetings(db)
        except Exception:  # noqa: BLE001 - התדריך הוא נוחות, לא תלות
            log.exception("התדריך לפני פגישה נכשל")
            db.rollback()
    finally:
        db.close()


# --- חימום מסך המיילים ---

# כל כמה זמן מסווגים את התיבה מראש. ⚠️ **קצר מ-``gmail.TRIAGE_TTL``
# (חצי שעה) בכוונה**, אחרת היה נפתח חלון שבו המטמון פג והחימום עוד לא
# רץ — בדיוק המצב שהחימום נועד למנוע.
WARM_EVERY = timedelta(minutes=20)
# איזה חלון זמן מחממים: זה שהמסך נפתח עליו כברירת מחדל. "היום" מוכל בו
# ונהנה מאותו מטמון, ו"החודש" נשאר קר — הוא גם נפתח לעתים רחוקות
WARM_SCOPE = "week"

_warmed_at: datetime | None = None


def warm_mail_screen(db: Session, moment: datetime | None = None) -> list | None:
    """מסווג מראש את הדואר הנכנס, כדי שהמסך ייפתח מהר.

    ‏**למה זה נחוץ:** נמדד מול התיבה האמיתית ב-24.11.2026 — הסיווג הוא
    ‏9 מתוך 10 שניות הטעינה, וההמתנה היא זמן תגובה קבוע של המודל שחלוקה
    למנות מקבילות אינה מקצרת. עם מטמון חם המסך נטען ב-1.5 שניות.

    ⚠️ **זו נוחות ולא תלות.** כל כשל נבלע: המסך פשוט ייטען קר, בדיוק
    כמו קודם. בפרט, כישלון כאן לעולם אינו נוגע בתזכורות.

    ⚠️ **המטמון חי בזיכרון התהליך**, והלולאה הזאת רצה באותו תהליך של
    ה-API (‏uvicorn אחד, בלי ``--workers``). אם מישהו יוסיף תהליכי עבודה,
    החימום יחמם מטמון של תהליך אחד בלבד והמסך יישאר איטי.

    ⚠️ **מחזיר את השורות המסווגות, ולא רק True.** הלולאה מעבירה אותן
    ל-``prepare_drafts``, כדי שהשליפה מגוגל והסיווג יקרו **פעם אחת**
    ויגישו לשניהם. ‏None פירושו "לא רץ הפעם".
    """
    global _warmed_at
    moment = moment or now()
    if _warmed_at is not None and moment - _warmed_at < WARM_EVERY:
        return None

    cred = gauth.get_credential(db)
    if cred is None or cred.status != "connected":
        return None

    # מסומן לפני העבודה ולא אחריה: אם הסיווג ייכשל, אין טעם לנסות שוב
    # בעוד שלושים שניות ולשרוף קריאות
    _warmed_at = moment
    found = gmail.list_screen(db, WARM_SCOPE)
    if not found:
        return []
    triaged = gmail.triage(found, gmail.client_addresses(db))
    log.info("מסך המיילים חומם: %d שורות", len(found))
    return triaged


def reset_warm_clock() -> None:
    """לבדיקות: מאפס את השעון כדי שהחימום הבא ירוץ."""
    global _warmed_at
    _warmed_at = None


def watch_google(db: Session, moment: datetime | None = None) -> bool:
    """הבדיקה התקופתית של החיבור לגוגל. מחזיר True אם יצאה הודעת ניתוק.

    יושב בלולאה הזאת ולא בלולאה משלו כי היא כבר רצה, והבדיקה עצמה היא
    קריאת רשת אחת ביממה. ‏``gauth.check`` מחליט לבד אם הגיע הזמן.
    """
    cred = gauth.check(db, moment or now())
    return bool(cred) and gauth.announce_disconnect(db, cred)


# --- הכנת טיוטות מראש (הוכרע 24.11.2026) ---


def _prepare_hours() -> set[int]:
    """השעות שבהן מוכנות טיוטות מענה, מתוך ההגדרות."""
    found = set()
    for part in get_settings().reply_prepare_hours.split(","):
        part = part.strip()
        if part.isdigit() and 0 <= int(part) <= 23:
            found.add(int(part))
    return found


# כמה מיילים מקבלים עבודה בסבב אחד. ⚠️ **תקרה ולא "הכול"** — אותו
# שיקול של ``ALERT_PER_RUN``: סבב אחד לא ייצר עשרות קריאות, והשאר
# נתפסים בסבב הבא. הלולאה חוזרת כל 20 דקות, ולכן זה משהה ולא מוותר
PREPARE_PER_RUN = 5


def rubric(db: Session, triaged: list) -> list:
    """המיילים שברובריקה «דורש מענה»: חשובים שההודעה האחרונה אינה ממני.

    ⚠️⚠️ **עובדה ולא מודל** (הוכרע 26.11.2026). הסיווג שרץ על כותרת
    ו-snippet סימן ``needs_reply`` על מייל אחד מתוך 23 מול התיבה
    האמיתית, ורובריקה שנבנית עליו ריקה כמעט לגמרי.
    """
    important = [item.email for item in triaged if item.relevant]
    pending = gmail.pending_on_you(db, important)
    return [item for item in important if item.id in pending]


def prepare_drafts(
    db: Session, triaged: list | None = None, moment: datetime | None = None
) -> tuple[int, int]:
    """מכין מראש טיוטת משימה, פסק דין «דורש מענה», וניסוחי מענה.

    ⚠️⚠️ **"טיוטה אחת לכל מייל, אי פעם" — זה מה שמגביל את העלות, והוא
    נאכף עכשיו בשורה במסד ולא בחותמת זמן.** עד 26.11.2026 המטמון היה
    בזיכרון התהליך והחותמת במסד: כל פריסה מחקה את מה שהוכן, והחותמת
    — ששרדה — דאגה שזה לא יוכן שוב לנצח. מול התיבה האמיתית נמדדה
    **טיוטת מענה אחת ב-24 שעות**. השורה ב-``email_drafts`` היא גם מה
    שמוכן וגם ההוכחה ששולם עליו, ולכן אין צורך בחותמת ואין נזק מפריסה.

    ⚠️ **המענה יקר בהרבה** (‏Opus עם גוף המייל מול Haiku, פי חמישים),
    ולכן הוא מוכן רק בשעות שנקבעו ורק למי שפסק הדין מהגוף אישר.

    ⚠️ **זו נוחות ולא תלות:** כשאין ניסוח מוכן, הלחיצה מכינה אותו בזמן
    אמת בדיוק כמו קודם.

    מחזיר (טיוטות משימה שהוכנו, טיוטות מענה שהוכנו).
    """
    moment = moment or now()
    cred = gauth.get_credential(db)
    if cred is None or cred.status != "connected":
        return 0, 0

    # ⚠️ השורות מגיעות מהחימום ולא נשלפות שוב. בגרסה הראשונה ההכנה
    # שלפה מגוגל בעצמה, ומכיוון שהיא רצה בכל טיק (כל 30 שניות) זו
    # הייתה שליפה מלאה מהתיבה פעמיים בדקה
    if triaged is None:
        rows = gmail.list_screen(db, WARM_SCOPE)
        if not rows:
            return 0, 0
        triaged = gmail.triage(rows, gmail.client_addresses(db))
    if not triaged:
        return 0, 0

    tasks_made = 0
    for item in [one.email for one in triaged if one.relevant]:
        if tasks_made >= PREPARE_PER_RUN:
            break
        ready = gmail.prepared_for(db, item.id)
        if ready and ready.task:
            continue
        try:
            mail = gmail.fetch_full(db, item.id)
            gmail.remember_prepared(
                db,
                item.id,
                moment,
                task=gmail.task_draft(mail),
                thread_id=item.thread_id,
            )
            tasks_made += 1
        except Exception:  # noqa: BLE001 - הכנה היא נוחות
            log.warning("הכנת טיוטת משימה ל-%s נכשלה", item.id)

    # פסק הדין מהגוף, לרובריקה בלבד. ⚠️ **זה מה שחוסם את המודל היקר**
    waiting = rubric(db, triaged)
    checked = 0
    verdicts_made = 0
    for item in waiting:
        if checked >= PREPARE_PER_RUN:
            break
        ready = gmail.prepared_for(db, item.id)
        if ready and ready.needs_reply is not None:
            continue
        # ⚠️ **התקרה סופרת ניסיונות ולא הצלחות.** אחרת תקלה מתמשכת
        # הייתה מייצרת שליפה וקריאה למודל לכל מייל ברובריקה, בכל סבב
        checked += 1
        try:
            mail = gmail.fetch_full(db, item.id)
            verdict = gmail.needs_reply_verdict(mail)
            if verdict is None:
                # ⚠️⚠️ **כשל אינו נשמר, ולכן הסבב הבא בודק שוב.** עד
                # 26.11.2026 הוא נשמר כ"נבדק ויצא שלא", וחיתוך חולף
                # **פסל את המייל לנצח** — הכלל הוא "פעם אחת לכל מייל
                # אי פעם", והשורה במסד היא מה שאוכף אותו
                continue
            gmail.remember_verdict(db, item.id, item.thread_id, verdict, moment)
            verdicts_made += 1
        except Exception:  # noqa: BLE001 - הכנה היא נוחות
            log.warning("פסק הדין ל-%s נכשל", item.id)

    replies_made = 0
    if moment.astimezone(gmail.local_tz()).hour in _prepare_hours():
        block = memory.build_block(db)
        for item in waiting:
            if replies_made >= PREPARE_PER_RUN:
                break
            ready = gmail.prepared_for(db, item.id)
            if ready is None or not ready.needs_reply or ready.replies:
                continue
            try:
                mail = gmail.fetch_full(db, item.id)
                options = gmail.reply_suggestions(mail, block)
                if options:
                    gmail.remember_prepared(
                        db, item.id, moment, replies=options, thread_id=item.thread_id
                    )
                    replies_made += 1
            except Exception:  # noqa: BLE001 - הכנה היא נוחות
                log.warning("הכנת טיוטת מענה ל-%s נכשלה", item.id)

    # ⚠️ מה ששמור בשרת מוגבל בגיל, וזה חלק מההכרעה לשמור במסד
    gmail.purge_drafts(db, moment)
    if tasks_made or checked or replies_made:
        # ⚠️ **הניסיונות והפסקי דין בנפרד:** שורה שאומרת "5 פסקי דין"
        # בזמן שכולם נפלו היא בדיוק מה שהסתיר את החיתוך מול התיבה
        log.info(
            "הוכנו מראש: %d משימות, %d פסקי דין מתוך %d ניסיונות, %d מענים",
            tasks_made,
            verdicts_made,
            checked,
            replies_made,
        )
    return tasks_made, replies_made


# --- סיכום והתראות מיילים (שלב 4-6) ---
#
# ⚠️⚠️ **הבוט מצטמצם.** הוכרע 23.11.2026: הטריאז' עבר למסך, ומה שנשאר
# לבוט הוא התראות, סיכומי מספרים, ותשובות לשאלות שנשאלו. לכן הסיכום
# כאן הוא **מספרים בלבד, בלי נושא ובלי שולח** — מי שרוצה פירוט פותח
# את המסך.
#
# ⚠️ **ההודעות האלה יוזמות, ולכן מגיעות בלי צליל** עד שהבוט יעבור
# למספר וואטסאפ משלו: וואטסאפ אינה מתריעה על הודעה שאדם שולח לעצמו.
# המשתמש בחר במודע לבנות בכל זאת (24.11.2026).


def _digest_hour() -> int:
    """השעה שבה יוצא הסיכום היומי."""
    raw = str(get_settings().digest_hour).strip()
    return int(raw) if raw.isdigit() and 0 <= int(raw) <= 23 else 7


def digest_text(counts, waiting: list, silent: list) -> str:
    """הסיכום כטקסט. ⚠️ **מספרים בלבד** — בלי נושא ובלי שולח."""
    lines = [
        "סיכום מיילים",
        f"השבוע נכנסו {counts.week}",
        f"היום {counts.today}, מהם {counts.important_today} שלא נקראו",
    ]
    if waiting:
        lines.append(f"{len(waiting)} מחכים לתשובה ממך")
    if silent:
        lines.append(f"{len(silent)} לא ענו לך")
    lines.append("הפירוט במסך המיילים.")
    return "\n".join(lines)


def alert_text(item, kind: str) -> str:
    """התראה על שרשור אחד. ⚠️ שם וימים — בלי נושא ובלי תוכן."""
    # מול התיבה האמיתית היה שרשור אחד שבו לא נמצאה כתובת לצד השני
    who = item.who or "מישהו"
    if kind == "waiting":
        return f"{who} מחכה לתשובה ממך כבר {item.days} ימים."
    return f"{who} לא ענה לך כבר {item.days} ימים."


def _already_alerted(db: Session, thread_id: str, kind: str) -> bool:
    return db.scalars(
        select(EmailAlert.id).where(
            EmailAlert.thread_id == thread_id, EmailAlert.kind == kind
        )
    ).first() is not None


def send_mail_digest(db: Session, moment: datetime | None = None) -> int:
    """הסיכום היומי וההתראות. מחזיר כמה הודעות יצאו.

    ⚠️⚠️ **כל התראה יוצאת פעם אחת לכל שרשור**, לפי ``email_alerts``.
    בלי זה הבוט היה מתריע על אותו שרשור כל יום לנצח — והתראה שחוזרת
    היא רעש שמפסיקים לקרוא.

    ⚠️ **זו נוחות ולא תלות:** כל כשל נבלע ואינו נוגע בתזכורות.
    """
    moment = moment or now()
    cred = gauth.get_credential(db)
    if cred is None or cred.status != "connected" or not cred.email:
        return 0
    if moment.astimezone(gmail.local_tz()).hour != _digest_hour():
        return 0
    # ⚠️ פעם ביום: החותמת מתקדמת מיד, כך שהסבב הבא באותה שעה מדלג
    if cred.last_digest_on == moment.astimezone(gmail.local_tz()).date():
        return 0
    cred.last_digest_on = moment.astimezone(gmail.local_tz()).date()
    db.commit()

    phone = get_settings().owner_phone
    if not phone:
        return 0

    me = cred.email
    waiting = gmail.waiting_for_you(db, me)
    silent = gmail.awaiting_reply(db, me)

    sent = 0
    text = gmail.inbox_counts(db)
    try:
        body = digest_text(text, waiting, silent)
        outbox.send(phone, body, outbox.MAIL_DIGEST, f"{moment.date()}")
        ring(body)
        sent += 1
    except waha.WahaError:
        log.exception("שליחת סיכום המיילים נכשלה")

    # ⚠️⚠️ ההתראות אחרי הסיכום, כל אחת פעם אחת, ועד תקרה לסבב.
    # מול התיבה האמיתית נמצאו 22 שרשורים שאיש לא ענה בהם — וכולם היו
    # יוצאים ברצף. מי שמקבל 22 הודעות קורא אפס מהן
    budget = gmail.ALERT_PER_RUN
    for kind, items in (("waiting", waiting), ("silent", silent)):
        for item in items:
            if budget <= 0:
                break
            if _already_alerted(db, item.thread_id, kind):
                continue
            try:
                body = alert_text(item, kind)
                outbox.send(phone, body, outbox.MAIL_ALERT, f"{kind}-{item.thread_id}")
                ring(body)
                sent += 1
            except waha.WahaError:
                log.exception("שליחת התראה על %s נכשלה", item.thread_id)
                continue
            budget -= 1
            db.add(EmailAlert(thread_id=item.thread_id, kind=kind, alerted_at=moment))
            db.commit()

    log.info("סיכום המיילים נשלח: %d הודעות", sent)
    return sent


# --- התדריך לפני פגישה (שלב 4ב-3) ---

# ⚠️⚠️ **השעון של התדריך.** הלולאה רצה כל 30 שניות, וכל מה שנתלה עליה
# יורש את הקצב הזה — זה הלקח שנרשם ב-24.11, אחרי שהכנת הטיוטות שלפה את
# כל התיבה מגוגל פעמיים בדקה. סריקת היומן כל חמש דקות מספיקה: החלון הוא
# 45 דקות, ולכן פגישה נתפסת בוודאות, והתדריך יוצא 40–45 דקות לפניה.
BRIEF_EVERY = timedelta(minutes=5)

_briefed_at: datetime | None = None


def brief_before_meetings(db: Session, moment: datetime | None = None) -> int:
    """סורק את היומן ושולח תדריכים. מחזיר כמה יצאו.

    ⚠️ **זו נוחות ולא תלות:** כל כשל נבלע ואינו נוגע בתזכורות.

    ⚠️ **השעון מסומן לפני העבודה ולא אחריה.** אם השליפה מגוגל נכשלה,
    אין טעם לנסות שוב בעוד שלושים שניות ולשרוף קריאות — אותו שיקול של
    ``warm_mail_screen``.
    """
    global _briefed_at
    moment = moment or now()
    if _briefed_at is not None and moment - _briefed_at < BRIEF_EVERY:
        return 0

    cred = gauth.get_credential(db)
    if cred is None or cred.status != "connected":
        return 0

    _briefed_at = moment
    return briefs.send_briefs(db, moment, ring=ring)


def reset_brief_clock() -> None:
    """לבדיקות: מאפס את השעון כדי שהסריקה הבאה תרוץ."""
    global _briefed_at
    _briefed_at = None
