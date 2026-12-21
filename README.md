# 🛡️ חנות אפליקציות מסוננת (F-Droid בענן — ללא Docker)

מערכת קלת משקל לניהול חנות אפליקציות F-Droid סגורה ומסוננת:
- **ללא Docker** וללא עומס על המחשב (תופס פחות מ-1MB בדיסק).
- **ללא שמירת קבצי APK על המחשב** — הכל נבנה, נחתם ומתפרסם אוטומטית בענן של **GitHub Actions + GitHub Pages**.
- **תומך ב-3 מקורות בחנות אחת:**
  1. **קישורי GitHub** (מתעדכנים אוטומטית כל לילה מה-Releases).
  2. **אפליקציות מ-F-Droid / IzzyOnDroid** (נמשכות אוטומטית לחנות המסוננת שלך).
  3. **קבצי APK ייחודיים** (מועלים ישירות ל-GitHub Releases דרך הממשק, ואח"כ אפשר למחוק אותם מהמחשב).

---

## התקנה חד-פעמית (5 דקות)

### 1. הפעלת ממשק הניהול המקומי
לחץ פעמיים על [`start_ui.bat`](start_ui.bat) (או הרץ `python admin_ui/server.py`).
הדפדפן ייפתח אוטומטית בכתובת `http://127.0.0.1:8765`.

### 2. דחיפת הקוד לענף `main` של `hshbuk/zarubank`
בתיקיית הפרויקט הרץ פעם אחת:
```powershell
git init
git checkout -b main
git add .
git commit -m "Setup cloud-built filtered F-Droid repo"
git remote add origin https://github.com/hshbuk/zarubank.git
git push -u origin main --force
```
*(שים לב: ענף `master` הישן שלך לא יימחק).*

### 3. הפעלת GitHub Pages
ב-GitHub, כנס לריפו `hshbuk/zarubank`:
1. **Settings → Pages**
2. תחת **Build and deployment → Source** בחר **GitHub Actions**.

### 4. יצירת מפתח חתימה חדש והוספה ל-GitHub Secrets
1. בממשק הניהול (`http://127.0.0.1:8765`) עבור ללשונית **⚙️ הגדרות ומפתח חתימה**.
2. לחץ **✨ צור מפתח חתימה חדש**.
3. העתק את 4 הערכים שיופיעו והוסף אותם ב-GitHub תחת:
   **Settings → Secrets and variables → Actions → New repository secret**:
   - `FDROID_KEYSTORE_B64`
   - `FDROID_KEYSTORE_PASS`
   - `FDROID_KEY_PASS`
   - `FDROID_KEY_ALIAS`

### 5. חיבור Token לממשק הניהול (להעלאת APK ופרסום בלחיצה)
1. ב-GitHub: **Settings (של החשבון) → Developer settings → Personal access tokens → Fine-grained tokens → Generate new token**.
2. בחר רק את הריפו `zarubank`, ותן הרשאות **Read and write** ל:
   - **Contents**
   - **Actions**
3. הדבק את ה-Token בלשונית **⚙️ הגדרות** בממשק הניהול ולחץ **שמור Token**.

---

## שימוש יומיומי
1. פתח את `start_ui.bat`.
2. הוסף קישור GitHub / חבילת F-Droid / העלה קובץ APK ייחודי.
3. לחץ **🚀 שמור ופרסם לחנות**.
4. תוך 2-3 דקות החנות מתעדכנת אוטומטית בכתובת:
   `https://hshbuk.github.io/zarubank/` (וכתובת ה-F-Droid: `https://hshbuk.github.io/zarubank/fdroid/repo`).
