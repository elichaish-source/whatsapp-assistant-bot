#!/bin/bash
# מריץ את בדיקות ה-backend במכולה חד-פעמית, מול בסיס נתונים נפרד.
# לא נוגע בשירותים שרצים ולא בבסיס הנתונים של המערכת.
# שימוש: bash run-tests.sh [שם ענף]   (ברירת מחדל: main)
set -u
REPO=/root/whatsapp-assistant-bot
BRANCH=${1:-main}

# ⚠️⚠️ **נתיב ובסיס נתונים ייחודיים לכל הרצה.** עד 24.11.2026 הם היו
# קבועים (/root/test-run ו-assistant_test), ושני סשנים שהריצו בדיקות
# במקביל מחקו זה לזה את תיקיית העבודה באמצע הריצה. זה נראה כשגיאה
# מבלבלת לגמרי מתוך הקונטיינר — ‏FileNotFoundError על os.getcwd() —
# ולא כהתנגשות. השרת אחד, והסשנים מקבילים, ולכן הבידוד הוא תנאי.
# ‏$$ הוא מזהה התהליך, ו-$2 מאפשר תג קריא כשרוצים.
# ⚠️ והתג מסונן: כל תו שאינו אות, ספרה או קו תחתון הופך לקו תחתון,
# כי שם בסיס נתונים עם מקף אינו חוקי ב-SQL בלי מרכאות.
RAW_TAG=${2:-$$}
TAG=$(printf '%s' "$RAW_TAG" | tr -c 'A-Za-z0-9_' '_')
[ "$TAG" = "$RAW_TAG" ] || echo "TAG: $RAW_TAG ← סונן ל-$TAG"
SRC=/root/test-run-$TAG
DB=assistant_test_$TAG

PASS=$(grep ^POSTGRES_PASSWORD= $REPO/.env | cut -d= -f2)
NET=$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}' whatsapp-assistant-bot-db-1)
echo "BRANCH=$BRANCH  NETWORK=$NET"
echo "SRC=$SRC  DB=$DB"

rm -rf $SRC
git clone -q --branch "$BRANCH" --depth 1 https://github.com/elichaish-source/whatsapp-assistant-bot.git $SRC || exit 1
echo "CLONED $(cd $SRC && git log --oneline -1)"

db_sql() {
  docker exec -i whatsapp-assistant-bot-db-1 \
    psql -U assistant -d assistant -v ON_ERROR_STOP=1 -c "$1"
}

# ⚠️⚠️ **שם הבסיס עטוף במרכאות, וקוד היציאה נבדק.** ב-2.12.2026 תג
# עם מקף הפיל את שתי הפקודות (syntax error at or near "-") ו"TEST DB
# READY" הודפס בכל זאת. ⚠️ **ועם תג שחוזר זה גרוע מכישלון רועש:**
# ‏DROP ו-CREATE שנכשלים משאירים את הבסיס של ההרצה הקודמת, והבדיקות
# רצות על מסד שלא נוקה — כלומר תוצאה שגויה בשקט.
db_sql "DROP DATABASE IF EXISTS \"$DB\"" > /dev/null || { echo "DROP נכשל — אי אפשר להכין בסיס נתונים נקי"; exit 1; }
db_sql "CREATE DATABASE \"$DB\"" > /dev/null || { echo "CREATE נכשל — אין בסיס נתונים לבדיקות"; exit 1; }
echo "TEST DB READY ($DB)"

docker run --rm --network "$NET" -v $SRC/backend:/app -w /app \
  -e TEST_DATABASE_URL="postgresql+psycopg://assistant:$PASS@db:5432/$DB" \
  -e PYTHONDONTWRITEBYTECODE=1 \
  python:3.12-slim \
  bash -c 'set -o pipefail; pip install -q -r requirements.txt -r requirements-dev.txt && python -m pytest -q 2>&1 | tail -40'
CODE=$?

# ניקוי: הבסיס הזמני והקוד שהורד
db_sql "DROP DATABASE IF EXISTS \"$DB\"" > /dev/null || echo "⚠️ הבסיס הזמני $DB לא נמחק — למחוק ביד"
rm -rf $SRC
echo "CLEANED"
echo "EXIT=$CODE"
exit $CODE
