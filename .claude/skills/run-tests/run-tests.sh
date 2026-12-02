#!/bin/bash
# מריץ את בדיקות ה-backend במכולה חד-פעמית, מול בסיס נתונים נפרד.
# לא נוגע בשירותים שרצים ולא בבסיס הנתונים של המערכת.
# שימוש: bash run-tests.sh [שם ענף] [תג] [תקרת זמן בשניות]   (ברירת מחדל: main)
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

# ⚠️⚠️ **תקרת זמן, כי תקיעה היא הכשל היחיד שאינו מגיע לא ל-EXIT=
# ולא לשורת "N passed".** ב-2.12.2026 Session שנשאר פתוח בבדיקה החזיק
# נעילת קריאה על email_drafts, ה-TRUNCATE של conftest חיכה לה לנצח,
# והמכולה החזיקה את השרת שעה שלמה בעומס 0.02 — כלומר שום דבר בפלט
# לא אמר שמשהו לא בסדר, כי לא היה פלט.
# ⚠️ **התקרה אינה מספר שמתאים לריצה הנוכחית אלא פי כמה ממנה:**
# הרצה מלאה היא כ-3 דקות (pip ועוד 938 בדיקות), והתקרה 15 דקות —
# היא נועדה לזהות תקיעה ולא איטיות, ואפשר לשנותה בפרמטר שלישי.
LIMIT=${3:-900}
CNAME=assistant-tests-$TAG
MARK=/tmp/test-timeout-$TAG
rm -f "$MARK"

PASS=$(grep ^POSTGRES_PASSWORD= $REPO/.env | cut -d= -f2)
NET=$(docker inspect -f '{{range $k, $v := .NetworkSettings.Networks}}{{$k}}{{end}}' whatsapp-assistant-bot-db-1)
echo "BRANCH=$BRANCH  NETWORK=$NET"
echo "SRC=$SRC  DB=$DB  LIMIT=${LIMIT}s"

rm -rf $SRC
git clone -q --branch "$BRANCH" --depth 1 https://github.com/elichaish-source/whatsapp-assistant-bot.git $SRC || exit 1
echo "CLONED $(cd $SRC && git log --oneline -1)"

db_sql() {
  docker exec -i whatsapp-assistant-bot-db-1 \
    psql -U assistant -d assistant -v ON_ERROR_STOP=1 -c "$1"
}

# ⚠️⚠️ **האבחון נשאל מתוך בסיס הבדיקות ולא מ-assistant.** עמודת
# relname באה מ-pg_class, שהוא לכל בסיס נתונים בנפרד, ולכן אותה
# שאילתה בדיוק מחזירה מ-assistant שורה עם שם טבלה **ריק** — כלומר
# מחסירה בדיוק את הרמז. נמדד ב-2.12.2026 מול חסימה אמיתית.
test_sql() {
  docker exec -i whatsapp-assistant-bot-db-1 \
    psql -U assistant -d "$DB" -v ON_ERROR_STOP=1 -c "$1"
}

# ⚠️⚠️ **שם הבסיס עטוף במרכאות, וקוד היציאה נבדק.** ב-2.12.2026 תג
# עם מקף הפיל את שתי הפקודות (syntax error at or near "-") ו"TEST DB
# READY" הודפס בכל זאת. ⚠️ **ועם תג שחוזר זה גרוע מכישלון רועש:**
# ‏DROP ו-CREATE שנכשלים משאירים את הבסיס של ההרצה הקודמת, והבדיקות
# רצות על מסד שלא נוקה — כלומר תוצאה שגויה בשקט.
db_sql "DROP DATABASE IF EXISTS \"$DB\"" > /dev/null || { echo "DROP נכשל — אי אפשר להכין בסיס נתונים נקי"; exit 1; }
db_sql "CREATE DATABASE \"$DB\"" > /dev/null || { echo "CREATE נכשל — אין בסיס נתונים לבדיקות"; exit 1; }
echo "TEST DB READY ($DB)"

# ⚠️⚠️ **השומר מדפיס לפני שהוא הורג.** אחרי ההריגה החיבורים נסגרים
# ו-pg_stat_activity ריק, כלומר התקרה הייתה מדווחת על תקיעה ומוחקת
# בדיוק את הראיה שמסבירה אותה. מה שאיתר את התקיעה ב-2.12 הוא שתי
# השאילתות האלה: מי יושב idle in transaction, ומי מחכה לנעילה.
# ⚠️ **ו-`timeout` על `docker run` לא היה מועיל** — הוא הורג את
# הלקוח ומשאיר את המכולה רצה, כלומר התקרה הייתה מדווחת והתקיעה
# הייתה ממשיכה להחזיק את השרת. לכן --name ואחריו docker kill.
docker rm -f "$CNAME" > /dev/null 2>&1

watchdog() {
  sleep "$LIMIT"
  docker inspect "$CNAME" > /dev/null 2>&1 || exit 0
  touch "$MARK"
  echo
  echo "TIMEOUT: חלפו $LIMIT שניות. מה שרץ במסד ברגע הזה:"
  test_sql "SELECT pid, state, wait_event_type, wait_event, left(query, 120) AS query
          FROM pg_stat_activity WHERE datname = '$DB' ORDER BY pid" 2>&1
  echo "TIMEOUT: נעילות שהתבקשו ולא ניתנו:"
  test_sql "SELECT l.pid, l.locktype, l.mode, c.relname, d.datname
          FROM pg_locks l
          LEFT JOIN pg_class c ON c.oid = l.relation
          LEFT JOIN pg_database d ON d.oid = l.database
          WHERE NOT l.granted ORDER BY l.pid" 2>&1
  echo "TIMEOUT: שורות אחרונות מהמכולה:"
  docker logs --tail 10 "$CNAME" 2>&1
  docker kill "$CNAME" > /dev/null 2>&1
  echo "TIMEOUT: המכולה נהרגה."
}

watchdog &
WD=$!

docker run --rm --name "$CNAME" --network "$NET" -v $SRC/backend:/app -w /app \
  -e TEST_DATABASE_URL="postgresql+psycopg://assistant:$PASS@db:5432/$DB" \
  -e PYTHONDONTWRITEBYTECODE=1 \
  python:3.12-slim \
  bash -c 'set -o pipefail; pip install -q -r requirements.txt -r requirements-dev.txt && python -m pytest -q 2>&1 | tail -40'
CODE=$?

kill "$WD" > /dev/null 2>&1
wait "$WD" > /dev/null 2>&1

# ⚠️ **התקרה נספרת רק כשההרצה לא הצליחה.** אחרת הרצה שהסתיימה בדיוק
# ברגע שהשומר התעורר הייתה מדווחת "TIMEOUT" על בדיקות שעברו.
# ⚠️ **וקוד היציאה הוא 124 ולא 137** — ‏137 הוא "נהרגה", ובלי הבחנה
# תקיעה הייתה נראית כמו כל כישלון אחר, וזה בדיוק מה שהיה חסר.
if [ "$CODE" -ne 0 ] && [ -f "$MARK" ]; then
  rm -f "$MARK"
  echo "TIMEOUT: הבדיקות לא הסתיימו מעצמן בתוך $LIMIT שניות. זו תקיעה ולא כישלון בדיקה."
  db_sql "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = '$DB'" > /dev/null 2>&1
  CODE=124
fi
rm -f "$MARK"

# ניקוי: הבסיס הזמני והקוד שהורד
db_sql "DROP DATABASE IF EXISTS \"$DB\"" > /dev/null || echo "⚠️ הבסיס הזמני $DB לא נמחק — למחוק ביד"
rm -rf $SRC
echo "CLEANED"
echo "EXIT=$CODE"
exit $CODE
