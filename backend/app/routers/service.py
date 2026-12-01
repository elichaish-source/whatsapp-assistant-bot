"""נתיבים לטוקן שירות: תוכנה שכותבת לכאן בלי אדם מול המסך.

⚠️⚠️ **הראוטר הזה הוא גבול ההרשאות, והוא נפרד בכוונה.**

הדרך הקלה הייתה לתת לטוקן להיכנס דרך ``/api/tasks`` הקיים, ולחסום שם את
מה שאסור. זה היה אומר שכל נתיב קיים — מחיקה, עריכה, מיילים, זיכרון —
נשמר על ידי תנאי בתוך הפונקציה, ושטעות קטנה באותו תנאי פותחת אותם.

כאן אין מה לחסום: הראוטר מכיל ארבעה נתיבים ואין בו שום דבר אחר. אין
מחיקה, אין עדכון, אין גישה למיילים, לכספים או לכספת — לא כי מישהו אסר
אותם, אלא כי הם לא נכתבו כאן. אם הטוקן דולף, הנזק המקסימלי הוא משימות
מיותרות.

הכותב הראשון הוא סוכן הפגישות (פרויקט נפרד), ראה ``SPEC-MEETING-AGENT.md``.
"""

from fastapi import APIRouter, Depends, HTTPException, Response, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .. import memory, timeframe
from ..auth import require_service_token
from ..db import get_db
from ..models import Client, Domain, ServiceToken, Task, TaskType
from ..schemas import ServiceClientOut, ServiceLookupOut, ServiceTaskIn, TaskOut
from .tasks import resolve_task_fields

router = APIRouter(
    prefix="/api/service",
    tags=["service"],
    dependencies=[Depends(require_service_token)],
)


@router.get("/clients", response_model=list[ServiceClientOut])
def list_clients(db: Session = Depends(get_db)):
    """כל הלקוחות, כדי שהסוכן יתרגם שם ל-``client_id``.

    גם לא פעילים: לקוח שהוקפא אחרי פגישה עדיין צריך לקבל את המשימות
    שנאמרו בה, והסוכן יראה את ``is_active`` ויחליט.
    """
    return db.scalars(select(Client).order_by(Client.name)).all()


@router.get("/domains", response_model=list[ServiceLookupOut])
def list_domains(db: Session = Depends(get_db)):
    return db.scalars(select(Domain).order_by(Domain.sort_order, Domain.id)).all()


@router.get("/task-types", response_model=list[ServiceLookupOut])
def list_task_types(db: Session = Depends(get_db)):
    return db.scalars(select(TaskType).order_by(TaskType.sort_order, TaskType.id)).all()


def _by_external_id(db: Session, external_id: str) -> Task | None:
    return db.scalar(select(Task).where(Task.external_id == external_id))


@router.post("/tasks", response_model=TaskOut, status_code=status.HTTP_201_CREATED)
def create_task(
    body: ServiceTaskIn,
    response: Response,
    token: ServiceToken = Depends(require_service_token),
    db: Session = Depends(get_db),
):
    """יוצר משימה, או מחזיר את הקיימת אם ``external_id`` כבר נכתב.

    ⚠️ **כפילות מחזירה 200 ולא 409.** הסוכן שרץ פעמיים על אותה פגישה לא
    עשה שום דבר שגוי — הוא פשוט רץ שוב — ושגיאה כאן הייתה מחייבת אותו
    להבדיל בין "כבר קיים" ל"נפל", וזאת בדיוק ההבחנה שנשכחת בקוד.

    ⚠️ **המקור נגזר מהטוקן** ולא ממה שנשלח בגוף, כמו ש-``email`` נגזר
    מנוכחות מזהה המייל. מקור שהלקוח מצהיר עליו הוא מקור שאי אפשר לסמוך
    עליו כשסופרים או מנקים.
    """
    existing = _by_external_id(db, body.external_id)
    if existing:
        response.status_code = status.HTTP_200_OK
        return existing

    data = resolve_task_fields(db, body)
    data.pop("status")  # משימה מסוכן נפתחת תמיד פתוחה
    data["email_message_id"] = None  # ראה ServiceTaskIn
    task = Task(**data, status="open", source=token.task_source)
    timeframe.set_priority(task, task.priority)
    db.add(task)
    try:
        db.commit()
    except IntegrityError:
        # שתי בקשות במקביל על אותו מזהה. האינדקס הייחודי הוא מה שמכריע,
        # ולא בדיקה בקוד שיכולה להיחלק בין שני תהליכים
        db.rollback()
        existing = _by_external_id(db, body.external_id)
        if existing:
            response.status_code = status.HTTP_200_OK
            return existing
        raise HTTPException(status.HTTP_409_CONFLICT, "המשימה לא נשמרה") from None
    db.refresh(task)
    memory.observe(
        "task_created",
        token.name,
        task_id=task.id,
        client_id=task.client_id,
        detail=task.title,
    )
    return task
