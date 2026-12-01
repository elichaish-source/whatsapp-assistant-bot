"""כניסה לדשבורד עם קוד חד-פעמי שנשלח ל"הודעה לעצמי" בוואטסאפ."""

import hashlib
import hmac
import re
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import Cookie, Depends, Header, HTTPException, status
from sqlalchemy import delete, func, select
from sqlalchemy.orm import Session

from .config import get_settings
from .db import get_db
from .models import TASK_SOURCES, AuthSession, LoginCode, ServiceToken

SESSION_COOKIE = "session"
CODE_RESEND_SECONDS = 60
CODES_PER_HOUR = 5


def now() -> datetime:
    return datetime.now(timezone.utc)


def aware(dt: datetime) -> datetime:
    # SQLite (בבדיקות) מחזיר זמנים בלי אזור זמן
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if digits.startswith("0"):
        digits = "972" + digits[1:]
    return digits


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def is_owner(phone: str) -> bool:
    owner = normalize_phone(get_settings().owner_phone)
    return bool(owner) and hmac.compare_digest(phone, owner)


def create_login_code(db: Session, phone: str) -> str | None:
    """יוצר קוד חדש. מחזיר None אם נשלחו יותר מדי קודים לאחרונה."""
    settings = get_settings()
    last = db.scalar(
        select(LoginCode).where(LoginCode.phone == phone).order_by(LoginCode.created_at.desc()).limit(1)
    )
    if last and now() - aware(last.created_at) < timedelta(seconds=CODE_RESEND_SECONDS):
        return None
    recent = db.scalar(
        select(func.count())
        .select_from(LoginCode)
        .where(LoginCode.phone == phone, LoginCode.created_at > now() - timedelta(hours=1))
    )
    if recent >= CODES_PER_HOUR:
        return None

    code = f"{secrets.randbelow(1_000_000):06d}"
    db.add(
        LoginCode(
            phone=phone,
            code_hash=_hash(f"{phone}:{code}"),
            expires_at=now() + timedelta(minutes=settings.login_code_minutes),
            created_at=now(),
        )
    )
    db.commit()
    return code


def verify_login_code(db: Session, phone: str, code: str) -> bool:
    settings = get_settings()
    entry = db.scalar(
        select(LoginCode)
        .where(LoginCode.phone == phone, LoginCode.used_at.is_(None))
        .order_by(LoginCode.created_at.desc())
        .limit(1)
    )
    if not entry or aware(entry.expires_at) < now() or entry.attempts >= settings.login_code_max_attempts:
        return False
    entry.attempts += 1
    ok = hmac.compare_digest(entry.code_hash, _hash(f"{phone}:{code.strip()}"))
    if ok:
        entry.used_at = now()
    db.commit()
    return ok


def create_session(db: Session, phone: str) -> str:
    token = secrets.token_urlsafe(32)
    db.execute(delete(AuthSession).where(AuthSession.expires_at < now()))
    db.add(
        AuthSession(
            token_hash=_hash(token),
            phone=phone,
            expires_at=now() + timedelta(days=get_settings().session_days),
        )
    )
    db.commit()
    return token


def delete_session(db: Session, token: str) -> None:
    db.execute(delete(AuthSession).where(AuthSession.token_hash == _hash(token)))
    db.commit()


def session_phone(db: Session, token: str | None) -> str | None:
    """המספר שמאחורי עוגיית החיבור, או None אם אין חיבור תקף.

    נפרד מ-``require_user`` כי חזרה מ-OAuth חייבת לבדוק כניסה בלי לזרוק
    ‏401: שם שגיאה כזאת הייתה מגיעה למשתמש כ-JSON ערום באמצע ניווט.
    """
    if not token:
        return None
    entry = db.scalar(select(AuthSession).where(AuthSession.token_hash == _hash(token)))
    if entry and aware(entry.expires_at) > now() and is_owner(entry.phone):
        return entry.phone
    return None


def require_user(
    session: str | None = Cookie(default=None, alias=SESSION_COOKIE),
    db: Session = Depends(get_db),
) -> str:
    phone = session_phone(db, session)
    if phone is None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "נדרשת כניסה")
    return phone


# --- טוקן שירות: תוכנה שכותבת לכאן בלי אדם מול המסך ---

SERVICE_TOKEN_BYTES = 32


def create_service_token(db: Session, name: str, task_source: str = "claude") -> str:
    """יוצר טוקן חדש ומחזיר את הערך הגלוי, **פעם אחת בלבד**.

    הקורא אחראי להציג אותו למי שצריך ולא לשמור אותו בשום מקום אחר.
    """
    if task_source not in TASK_SOURCES:
        raise ValueError(f"מקור לא מוכר: {task_source}")
    token = secrets.token_urlsafe(SERVICE_TOKEN_BYTES)
    db.add(
        ServiceToken(
            name=name,
            token_hash=_hash(token),
            task_source=task_source,
            created_at=now(),
        )
    )
    db.commit()
    return token


def revoke_service_token(db: Session, name: str) -> bool:
    entry = db.scalar(select(ServiceToken).where(ServiceToken.name == name))
    if not entry or entry.revoked_at is not None:
        return False
    entry.revoked_at = now()
    db.commit()
    return True


def _bearer(header: str | None) -> str | None:
    """מחלץ את הטוקן מכותרת Authorization. מחזיר None אם אין או לא Bearer."""
    if not header:
        return None
    scheme, _, value = header.partition(" ")
    if scheme.lower() != "bearer" or not value.strip():
        return None
    return value.strip()


def require_service_token(
    authorization: str | None = Header(default=None),
    db: Session = Depends(get_db),
) -> ServiceToken:
    """מאמת טוקן שירות. **אינו מקבל עוגיית סשן, ולהפך.**

    ההפרדה מכוונת: אדם מול המסך וסוכן רקע הם שני מסלולים עם הרשאות
    שונות, ודלת אחת שמקבלת את שניהם הופכת כל טעות קטנה בה להרחבת
    הרשאות של שניהם בבת אחת.
    """
    token = _bearer(authorization)
    unauthorized = HTTPException(status.HTTP_401_UNAUTHORIZED, "טוקן שירות חסר או שגוי")
    if not token:
        raise unauthorized
    digest = _hash(token)
    entry = db.scalar(select(ServiceToken).where(ServiceToken.token_hash == digest))
    # ההשוואה בזמן קבוע גם אחרי השליפה לפי hash: השליפה עצמה אינה חושפת
    # את הטוקן, וההשוואה המפורשת היא מה שמונע הסקה מזמן התשובה
    if not entry or not hmac.compare_digest(entry.token_hash, digest):
        raise unauthorized
    if entry.revoked_at is not None:
        raise HTTPException(status.HTTP_401_UNAUTHORIZED, "הטוקן בוטל")
    entry.last_used_at = now()
    db.commit()
    return entry
