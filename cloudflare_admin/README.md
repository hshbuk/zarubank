# ☁️ פריסת ממשק הניהול ב-Cloudflare Pages (24/7, כתובת קבועה בחינם)

התיקייה הזו מאפשרת להריץ את ממשק הניהול בענן של **Cloudflare Pages** בכתובת קבועה עם שם משלך (למשל `https://yeshiva-store.pages.dev`) — **גם כשהמחשב שלך כבוי לגמרי**, ובלי שום עומס על המחשב.

---

## הקמה חד-פעמית (3 דקות)

1. כנס ל-https://dash.cloudflare.com → בתפריט הצד בחר **Workers & Pages → Create → Pages → Connect to Git**.
2. חבר את GitHub ובחר את הריפו **`hshbuk/zarubank`**.
3. במסך **Set up builds and deployments**:
   - **Project name:** בחר את השם שתרצה בכתובת (למשל `yeshiva-store` → הכתובת תהיה `https://yeshiva-store.pages.dev`).
   - **Production branch:** `main`
   - **Build command:** השאר ריק!
   - **Build output directory:** `public`
   - **Root directory (Advanced):** `cloudflare_admin`
4. תחת **Environment variables (Advanced)** הוסף 3 משתנים (סמן **Encrypt** על שניהם הראשונים!):
   - `ADMIN_PASSWORD` — סיסמת כניסה חזקה שתבחר לממשק הניהול.
   - `GITHUB_TOKEN` — אותו Fine-grained GitHub Token עם הרשאות `Contents` ו-`Actions` לריפו `zarubank`.
   - `GITHUB_REPO` — `hshbuk/zarubank`
5. לחץ **Save and Deploy**!

תוך דקה הממשק שלך באוויר 24/7 בכתובת הקבועה `https://<project-name>.pages.dev` 🔒

---

### בונוס אבטחה (אופציונלי, חינמי)
אפשר להוסיף שכבת הגנה נוספת ב-Cloudflare:
**Zero Trust → Access → Applications → Add an application → Self-hosted**, להזין את `*.pages.dev` שלך ולהגביל גישה רק לכתובת האימייל שלך (קוד חד-פעמי למייל לפני שרואים בכלל את מסך הכניסה).
