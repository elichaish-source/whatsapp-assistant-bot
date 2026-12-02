"""הקמת לקוחות הפגישות של יעדים, פעם אחת, תחת משפחת "יעדים".

    docker exec -i whatsapp-assistant-bot-backend-1 python -m app.seed_yeadim_clients --dry-run
    docker exec -i whatsapp-assistant-bot-backend-1 python -m app.seed_yeadim_clients

⚠️ **השמות חייבים להישאר זהים תו-בתו** ל-``clients.json`` של סוכן הפגישות,
כי ההתאמה שם היא לפי שם. שינוי שם כאן שובר את החיבור בשקט — הסוכן יעצור
בשגיאה "הלקוח לא קיים" ולא ייצור לקוח חדש, וזה מכוון.

⚠️ **ריצה חוזרת אינה יוצרת כפילויות.** לקוח קיים מזוהה גם בהשוואה
מקלה — בלי ``בע״מ``, בלי תווי כיווניות, רווח אחד — כדי ש"מירזה נאור
אהרון בע״מ" שכבר במערכת לא ייווצר שוב בשם קצת אחר.

⚠️ **נפתלי פומברג אינו לקוח פגישות של יעדים** והוא לא ברשימה, גם אם הוא
קיים במערכת מהקשר אחר.
"""

import argparse
import re
import sys

from sqlalchemy import select
from sqlalchemy.orm import Session

from .db import SessionLocal
from .models import Client, ClientFamily

FAMILY = "יעדים"

# ‏(שם, הערה מזהה). ההערה היא מה שמבדיל בין לקוחות עם שמות דומים
CLIENTS: tuple[tuple[str, str | None], ...] = (
    ("שלמה כהן", 'עסק "הדייג", ירושלים'),
    ("אלי חיון", None),
    ("נתנאל אברהם עמר", "הפגישות מתקיימות מול איתן"),
    ("דן אלנקווה", "פגישה חודשית"),
    ("דודי לנציצקי", "מזג פתרונות חימום"),
    ("בנימין טייב ויניב כהן", "ביודנט, מרפאת שיניים"),
    ("שלמה ופייגא פריד", None),
    ("גיא לוי", None),
    ("פייגי ויסבוים", "טיפטופ"),
    ("יוסף שלמה", None),
    ("אהרון סירקין", None),
    ("מוקד עבודה עברית", "איש קשר: אוריאל דויטש"),
)

_MARKS = re.compile(r"[‎‏‪-‮]")
_CORP = re.compile(r"בע[\"'׳״‘’“”]?מ")


def loose(name: str) -> str:
    """נרמול להשוואה בלבד. חייב להתנהג כמו ``loose`` שבסוכן הפגישות."""
    return re.sub(r"\s+", " ", _CORP.sub("", _MARKS.sub("", name))).strip()


def _family(db: Session) -> ClientFamily:
    family = db.scalar(select(ClientFamily).where(ClientFamily.name == FAMILY))
    if family is None:
        raise SystemExit(
            f'משפחת הלקוחות "{FAMILY}" לא קיימת. ליצור אותה בדשבורד קודם, '
            "כדי שסדר התצוגה והשם יהיו כפי שאליחי רוצה."
        )
    return family


def seed(db: Session, dry_run: bool) -> tuple[int, int]:
    family = _family(db)
    existing = db.scalars(select(Client)).all()
    by_loose = {loose(c.name): c for c in existing}

    created = linked = 0
    for name, note in CLIENTS:
        client = by_loose.get(loose(name))
        is_new = client is None
        if is_new:
            print(f"  + {name}")
            created += 1
            if not dry_run:
                client = Client(name=name, notes=note, is_active=True)
                db.add(client)
                db.flush()
        elif client.name != name:
            # קיים בשם קצת אחר. לא נוגעים בשם — אולי זה השם הנכון — אבל
            # אומרים, כי זה בדיוק מה שישבור את ההתאמה בסוכן
            print(f"  ! {name}  ←  קיים כבר בשם {client.name!r} (id {client.id}). לא נוצר, לא שונה.")
        else:
            print(f"  = {name}  (id {client.id})")

        # לקוח חדש ייקשר תמיד; קיים — רק אם אינו מקושר כבר.
        # ⚠️ בהרצה יבשה אין אובייקט ללקוח חדש, ולכן הבדיקה הקודמת
        # (``client is not None``) דילגה עליו — והסיכום דיווח "0 קישורים"
        # דווקא בפעם שבה כל 12 היו נקשרים. ``is_new`` נגזר לפני היצירה.
        if is_new or family not in client.families:
            linked += 1
            if not dry_run:
                client.families.append(family)
            print(f"      ↳ מקושר למשפחת {FAMILY}")

    if dry_run:
        db.rollback()
    else:
        db.commit()
    return created, linked


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="הקמת לקוחות הפגישות של יעדים")
    parser.add_argument("--dry-run", action="store_true", help="להציג מה היה נעשה, בלי לשמור")
    args = parser.parse_args(argv)

    with SessionLocal() as db:
        created, linked = seed(db, args.dry_run)

    verb = "היו נוצרים" if args.dry_run else "נוצרו"
    print(f"\n{verb} {created} לקוחות, {linked} קישורים למשפחת {FAMILY}.", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
