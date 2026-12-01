"""ניהול טוקני שירות משורת הפקודה, בתוך המכולה.

    docker exec -i whatsapp-assistant-bot-backend-1 \
        python -m app.service_tokens mint meeting-agent --source meeting-agent
    docker exec -i whatsapp-assistant-bot-backend-1 python -m app.service_tokens list
    docker exec -i whatsapp-assistant-bot-backend-1 python -m app.service_tokens revoke meeting-agent

⚠️ **הערך הגלוי מודפס פעם אחת ואין דרך לשחזר אותו.** במסד נשמר hash
בלבד. טוקן שאבד — מבטלים ויוצרים חדש.

⚠️ **אין נתיב HTTP שיוצר טוקנים, ולא במחדל.** נתיב כזה היה אומר שפריצה
לדשבורד מייצרת מפתחות כתיבה; פקודה בתוך המכולה דורשת SSH לשרת.
"""

import argparse
import sys

from sqlalchemy import select

from .auth import create_service_token, revoke_service_token
from .db import SessionLocal
from .models import TASK_SOURCES, ServiceToken


def _mint(name: str, source: str) -> int:
    with SessionLocal() as db:
        if db.scalar(select(ServiceToken).where(ServiceToken.name == name)):
            print(f"טוקן בשם {name!r} כבר קיים. לבטל קודם, או לבחור שם אחר.", file=sys.stderr)
            return 1
        try:
            token = create_service_token(db, name, source)
        except ValueError as err:
            print(f"{err}. המקורות המוכרים: {', '.join(TASK_SOURCES)}", file=sys.stderr)
            return 1
    print(f"נוצר טוקן {name!r}, מקור {source!r}. הערך מופיע כאן פעם אחת:\n")
    print(token)
    print("\nלהעביר למי שצריך ולא לשמור בשום מקום אחר.")
    return 0


def _list() -> int:
    with SessionLocal() as db:
        rows = db.scalars(select(ServiceToken).order_by(ServiceToken.id)).all()
    if not rows:
        print("אין טוקני שירות.")
        return 0
    for row in rows:
        state = "בוטל" if row.revoked_at else "פעיל"
        used = f"{row.last_used_at:%d/%m/%Y %H:%M}" if row.last_used_at else "לא שימש"
        print(f"  {row.id:>3}  {row.name:<20} {row.task_source:<15} {state:<5} {used}")
    return 0


def _revoke(name: str) -> int:
    with SessionLocal() as db:
        if not revoke_service_token(db, name):
            print(f"אין טוקן פעיל בשם {name!r}.", file=sys.stderr)
            return 1
    print(f"הטוקן {name!r} בוטל. בקשה איתו תקבל 401 מהרגע הזה.")
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="ניהול טוקני שירות")
    sub = parser.add_subparsers(dest="command", required=True)

    mint = sub.add_parser("mint", help="יצירת טוקן חדש")
    mint.add_argument("name", help="שם מזהה, למשל meeting-agent")
    mint.add_argument(
        "--source",
        default="claude",
        help="המקור שיוטבע על משימות שהטוקן יוצר (ברירת מחדל: claude)",
    )

    sub.add_parser("list", help="הצגת הטוקנים הקיימים")

    revoke = sub.add_parser("revoke", help="ביטול טוקן")
    revoke.add_argument("name")

    args = parser.parse_args(argv)
    if args.command == "mint":
        return _mint(args.name, args.source)
    if args.command == "list":
        return _list()
    return _revoke(args.name)


if __name__ == "__main__":
    raise SystemExit(main())
