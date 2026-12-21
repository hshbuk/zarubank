#!/usr/bin/env python3
"""
Hardened, ultra-lightweight local Hebrew Admin UI for the Filtered F-Droid App Store.
Uses ONLY Python standard library (zero pip dependencies).

Security features:
- PBKDF2-HMAC-SHA256 salted password hashing (stored in .env.local, never in git)
- HttpOnly, SameSite=Strict, Secure (on HTTPS) session cookies with 12h expiry
- Per-session CSRF token validation on all mutating API requests
- Per-IP brute-force rate limiting (5 attempts -> 15 min lockout, CF-Connecting-IP aware)
- Strict security headers (CSP, X-Frame-Options: DENY, nosniff, no-store on APIs)
- Request body size limits + APK ZIP magic-byte validation
"""

import base64
import hashlib
import hmac
import http.cookies
import json
import os
import re
import secrets
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
import zipfile
import io
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_JSON = ROOT / "apps.json"
ENV_LOCAL = ROOT / ".env.local"
INDEX_HTML = Path(__file__).resolve().parent / "index.html"
LOGIN_HTML = Path(__file__).resolve().parent / "login.html"

sys.path.insert(0, str(ROOT / "scripts"))
from generate_keystore import generate_keystore  # noqa: E402

SESSION_TTL_SEC = 12 * 3600
MAX_JSON_BYTES = 1 * 1024 * 1024        # 1 MB
MAX_APK_BYTES = 250 * 1024 * 1024       # 250 MB
MAX_LOGIN_FAILS = 5
LOCKOUT_SEC = 15 * 60
PBKDF2_ITERS = 310_000

_LOCK = threading.Lock()
SESSIONS: dict[str, dict] = {}          # sid -> {"exp": float, "csrf": str, "ip": str}
LOGIN_FAILS: dict[str, list[float]] = {} # ip -> [timestamps]


# ---------- .env.local helpers ----------

def read_env_map() -> dict[str, str]:
    data: dict[str, str] = {}
    if ENV_LOCAL.exists():
        for line in ENV_LOCAL.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            k, v = line.split("=", 1)
            data[k.strip()] = v.strip().strip('"').strip("'")
    return data


def write_env_key(key: str, value: str):
    with _LOCK:
        data = read_env_map()
        data[key] = value
        lines = [f"{k}={v}" for k, v in data.items()]
        ENV_LOCAL.write_text("\n".join(lines) + "\n", encoding="utf-8")


def read_token() -> str:
    return read_env_map().get("GITHUB_TOKEN", "") or os.environ.get("GITHUB_TOKEN", "").strip()


def hash_password(password: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ITERS)
    return f"pbkdf2_sha256${PBKDF2_ITERS}${base64.b64encode(salt).decode()}${base64.b64encode(dk).decode()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        alg, iters_s, salt_b64, dk_b64 = stored.split("$", 3)
        if alg != "pbkdf2_sha256":
            return False
        salt = base64.b64decode(salt_b64)
        expected = base64.b64decode(dk_b64)
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, int(iters_s))
        return hmac.compare_digest(actual, expected)
    except Exception:
        return False


def ensure_admin_password() -> str | None:
    """Ensure ADMIN_PASSWORD_HASH exists in .env.local. Returns generated plaintext password once if newly created."""
    env = read_env_map()
    if env.get("ADMIN_PASSWORD_HASH"):
        return None
    pwd = secrets.token_urlsafe(18)
    write_env_key("ADMIN_PASSWORD_HASH", hash_password(pwd))
    return pwd


# ---------- Config & GitHub helpers ----------

def load_config() -> dict:
    return json.loads(APPS_JSON.read_text(encoding="utf-8"))


def save_config(cfg: dict):
    APPS_JSON.write_text(json.dumps(cfg, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def gh_request(url: str, method: str = "GET", data: bytes | None = None,
               content_type: str = "application/json", token: str | None = None) -> tuple[int, dict | str]:
    tok = token if token is not None else read_token()
    headers = {
        "User-Agent": "FilteredFDroidAdminUI/1.0",
        "Accept": "application/vnd.github+json",
    }
    if tok:
        headers["Authorization"] = f"Bearer {tok}"
    if data is not None:
        headers["Content-Type"] = content_type

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw else {}
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", errors="replace")
        try:
            return e.code, json.loads(raw)
        except json.JSONDecodeError:
            return e.code, {"message": raw or str(e)}


def ensure_custom_release(gh_repo: str, tag: str) -> dict:
    code, data = gh_request(f"https://api.github.com/repos/{gh_repo}/releases/tags/{tag}")
    if code == 200:
        return data
    if code == 404:
        payload = json.dumps({
            "tag_name": tag,
            "name": "Custom APKs Storage",
            "body": "Automated storage for custom filtered store APK files.",
            "draft": False,
            "prerelease": False,
        }).encode("utf-8")
        c2, d2 = gh_request(f"https://api.github.com/repos/{gh_repo}/releases", method="POST", data=payload)
        if c2 in (200, 201):
            return d2
        raise RuntimeError(f"Failed to create release '{tag}': {d2}")
    raise RuntimeError(f"GitHub API error ({code}): {data}")


# ---------- HTTP Handler ----------

class AdminHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"[UI] {self.client_ip()} - {args[0]}")

    def client_ip(self) -> str:
        return (
            self.headers.get("CF-Connecting-IP")
            or self.headers.get("X-Forwarded-For", "").split(",")[0].strip()
            or self.client_address[0]
        )

    def is_https(self) -> bool:
        return self.headers.get("X-Forwarded-Proto", "").lower() == "https"

    def send_security_headers(self, no_store: bool = False):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'",
        )
        if no_store:
            self.send_header("Cache-Control", "no-store")

    def send_json(self, obj: dict, status: int = 200, extra_headers: list[tuple[str, str]] | None = None):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_security_headers(no_store=True)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (extra_headers or []):
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def send_html(self, path: Path, status: int = 200):
        html_bytes = path.read_bytes()
        self.send_response(status)
        self.send_security_headers(no_store=True)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(html_bytes)))
        self.end_headers()
        self.wfile.write(html_bytes)

    def redirect(self, location: str):
        self.send_response(302)
        self.send_security_headers(no_store=True)
        self.send_header("Location", location)
        self.end_headers()

    def get_session(self) -> tuple[str | None, dict | None]:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return None, None
        c = http.cookies.SimpleCookie()
        try:
            c.load(raw_cookie)
        except Exception:
            return None, None
        morsel = c.get("admin_sid")
        if not morsel:
            return None, None
        sid = morsel.value
        now = time.time()
        with _LOCK:
            sess = SESSIONS.get(sid)
            if not sess:
                return None, None
            if sess["exp"] < now:
                SESSIONS.pop(sid, None)
                return None, None
            return sid, sess

    def require_auth(self, check_csrf: bool = False) -> tuple[str | None, dict | None]:
        sid, sess = self.get_session()
        if not sess:
            return None, None
        if check_csrf:
            sent = self.headers.get("X-CSRF-Token", "")
            if not sent or not hmac.compare_digest(sent, sess["csrf"]):
                return sid, None
        return sid, sess

    def is_rate_limited(self, ip: str) -> bool:
        now = time.time()
        with _LOCK:
            fails = [t for t in LOGIN_FAILS.get(ip, []) if now - t < LOCKOUT_SEC]
            LOGIN_FAILS[ip] = fails
            return len(fails) >= MAX_LOGIN_FAILS

    def record_login_fail(self, ip: str):
        now = time.time()
        with _LOCK:
            fails = [t for t in LOGIN_FAILS.get(ip, []) if now - t < LOCKOUT_SEC]
            fails.append(now)
            LOGIN_FAILS[ip] = fails

    def clear_login_fails(self, ip: str):
        with _LOCK:
            LOGIN_FAILS.pop(ip, None)

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        if length > MAX_JSON_BYTES:
            raise ValueError("Request body too large")
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)

        if parsed.path == "/login":
            _, sess = self.get_session()
            if sess:
                self.redirect("/")
            else:
                self.send_html(LOGIN_HTML)
            return

        if parsed.path in ("/", "/index.html"):
            _, sess = self.get_session()
            if not sess:
                self.redirect("/login")
                return
            self.send_html(INDEX_HTML)
            return

        # All other GET endpoints require authentication
        _, sess = self.require_auth(check_csrf=False)
        if not sess:
            self.send_json({"ok": False, "error": "נדרשת התחברות"}, status=401)
            return

        if parsed.path == "/api/config":
            tok = read_token()
            masked = (tok[:6] + "..." + tok[-4:]) if len(tok) > 12 else ("***" if tok else "")
            self.send_json({
                "config": load_config(),
                "has_token": bool(tok),
                "token_preview": masked,
                "csrf_token": sess["csrf"],
            })
            return

        if parsed.path == "/api/workflow-status":
            cfg = load_config()
            gh_repo = cfg["repo"]["github_repo"].strip().strip("/")
            code, data = gh_request(
                f"https://api.github.com/repos/{gh_repo}/actions/workflows/build-fdroid-repo.yml/runs?per_page=5"
            )
            if code == 200 and isinstance(data, dict):
                runs = [
                    {
                        "id": r["id"],
                        "status": r["status"],
                        "conclusion": r.get("conclusion"),
                        "created_at": r["created_at"],
                        "html_url": r["html_url"],
                    }
                    for r in data.get("workflow_runs", [])
                ]
                self.send_json({"ok": True, "runs": runs})
            else:
                self.send_json({"ok": False, "error": data}, status=200)
            return

        self.send_json({"error": "Not found"}, status=404)

    def do_POST(self):
        parsed = urllib.parse.urlparse(self.path)
        try:
            # --- Login (unauthenticated, rate-limited) ---
            if parsed.path == "/api/login":
                ip = self.client_ip()
                if self.is_rate_limited(ip):
                    self.send_json({"ok": False, "error": "יותר מדי ניסיונות כושלים. נסה שוב בעוד 15 דקות."}, status=429)
                    return

                body = self.read_json_body()
                pwd = str(body.get("password", ""))
                stored_hash = read_env_map().get("ADMIN_PASSWORD_HASH", "")
                if not stored_hash or not verify_password(pwd, stored_hash):
                    self.record_login_fail(ip)
                    time.sleep(0.6)
                    self.send_json({"ok": False, "error": "סיסמה שגויה"}, status=401)
                    return

                self.clear_login_fails(ip)
                sid = secrets.token_urlsafe(32)
                csrf = secrets.token_urlsafe(24)
                with _LOCK:
                    SESSIONS[sid] = {"exp": time.time() + SESSION_TTL_SEC, "csrf": csrf, "ip": ip}

                cookie_parts = [f"admin_sid={sid}", "Path=/", "HttpOnly", "SameSite=Strict", f"Max-Age={SESSION_TTL_SEC}"]
                if self.is_https():
                    cookie_parts.append("Secure")
                self.send_json({"ok": True}, extra_headers=[("Set-Cookie", "; ".join(cookie_parts))])
                return

            # --- All other POST endpoints require session + CSRF ---
            sid, sess = self.require_auth(check_csrf=True)
            if not sess:
                self.send_json({"ok": False, "error": "אין הרשאה או שפג תוקף ההתחברות"}, status=401)
                return

            if parsed.path == "/api/logout":
                with _LOCK:
                    SESSIONS.pop(sid, None)
                self.send_json(
                    {"ok": True},
                    extra_headers=[("Set-Cookie", "admin_sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0")],
                )
                return

            if parsed.path == "/api/change-password":
                body = self.read_json_body()
                cur = str(body.get("current_password", ""))
                new_pwd = str(body.get("new_password", ""))
                if len(new_pwd) < 10:
                    self.send_json({"ok": False, "error": "הסיסמה החדשה חייבת להכיל לפחות 10 תווים"}, status=400)
                    return
                stored_hash = read_env_map().get("ADMIN_PASSWORD_HASH", "")
                if not verify_password(cur, stored_hash):
                    self.send_json({"ok": False, "error": "הסיסמה הנוכחית שגויה"}, status=401)
                    return
                write_env_key("ADMIN_PASSWORD_HASH", hash_password(new_pwd))
                # Invalidate all other sessions
                with _LOCK:
                    for k in list(SESSIONS.keys()):
                        if k != sid:
                            SESSIONS.pop(k, None)
                self.send_json({"ok": True, "message": "הסיסמה שונתה בהצלחה!"})
                return

            if parsed.path == "/api/config":
                body = self.read_json_body()
                save_config(body["config"])
                self.send_json({"ok": True})
                return

            if parsed.path == "/api/token":
                body = self.read_json_body()
                write_env_key("GITHUB_TOKEN", str(body.get("token", "")).strip())
                self.send_json({"ok": True})
                return

            if parsed.path == "/api/preview/fdroid":
                body = self.read_json_body()
                repo_url = body.get("repo_url", "").strip().rstrip("/")
                if not repo_url:
                    self.send_json({"ok": False, "error": "יש להזין כתובת מאגר"}, status=400)
                    return
                if not re.match(r"^https?://", repo_url, re.I):
                    repo_url = "https://" + repo_url

                idx = None
                req_headers = {"User-Agent": "FilteredFDroidAdminUI/1.0"}
                for suffix in ("/index-v1.json", "/index-v1.jar"):
                    try:
                        req = urllib.request.Request(repo_url + suffix, headers=req_headers)
                        with urllib.request.urlopen(req, timeout=45) as resp:
                            raw = resp.read()
                            if suffix.endswith(".json"):
                                idx = json.loads(raw.decode("utf-8"))
                            else:
                                with zipfile.ZipFile(io.BytesIO(raw)) as zf:
                                    idx = json.loads(zf.read("index-v1.json").decode("utf-8"))
                            break
                    except Exception:
                        continue

                if not idx:
                    self.send_json({"ok": False, "error": f"לא הצלחתי לקרוא אינדקס F-Droid מ-{repo_url}"}, status=400)
                    return

                apps_out = []
                for a in idx.get("apps", [])[:60]:
                    pkg = a.get("packageName", "")
                    loc = a.get("localized", {})
                    best = loc.get("he") or loc.get("iw") or loc.get("en-US") or next(iter(loc.values()), {})
                    apps_out.append({
                        "packageName": pkg,
                        "name": best.get("name") or a.get("name") or pkg,
                        "summary": best.get("summary") or a.get("summary") or "",
                    })
                self.send_json({"ok": True, "repo_url": repo_url, "apps": apps_out})
                return

            if parsed.path == "/api/preview/github":
                body = self.read_json_body()
                raw_repo = body.get("github_repo", "").strip().strip("/")
                raw_repo = re.sub(r"^https?://github\.com/", "", raw_repo)
                raw_repo = re.sub(r"\.git$", "", raw_repo)
                parts = raw_repo.split("/")
                if len(parts) < 2:
                    self.send_json({"ok": False, "error": "יש להזין כתובת GitHub תקינה (למשל owner/repo)"}, status=400)
                    return
                gh_repo = f"{parts[0]}/{parts[1]}"

                c_repo, d_repo = gh_request(f"https://api.github.com/repos/{gh_repo}")
                if c_repo != 200:
                    self.send_json({"ok": False, "error": f"לא נמצא ריפו ({c_repo}): {d_repo}"}, status=400)
                    return

                c_rel, d_rel = gh_request(f"https://api.github.com/repos/{gh_repo}/releases/latest")
                if c_rel == 404:
                    c_rel, d_list = gh_request(f"https://api.github.com/repos/{gh_repo}/releases")
                    d_rel = d_list[0] if (c_rel == 200 and isinstance(d_list, list) and d_list) else {}

                apks = [
                    a["name"]
                    for a in (d_rel.get("assets", []) if isinstance(d_rel, dict) else [])
                    if a["name"].lower().endswith(".apk")
                ]
                self.send_json({
                    "ok": True,
                    "github_repo": gh_repo,
                    "name": d_repo.get("name", parts[1]),
                    "description": d_repo.get("description") or "",
                    "latest_tag": d_rel.get("tag_name", "") if isinstance(d_rel, dict) else "",
                    "apk_assets": apks,
                })
                return

            if parsed.path == "/api/upload-apk":
                tok = read_token()
                if not tok:
                    self.send_json({"ok": False, "error": "יש להגדיר קודם GitHub Token בלשונית ההגדרות"}, status=400)
                    return

                cfg = load_config()
                gh_repo = cfg["repo"]["github_repo"].strip().strip("/")
                tag = cfg["repo"].get("custom_apks_tag") or "custom-apks"
                raw_name = urllib.parse.unquote(self.headers.get("X-Filename", "custom.apk"))
                safe_name = re.sub(r"[^A-Za-z0-9._-]+", "_", raw_name)
                if not safe_name.lower().endswith(".apk"):
                    safe_name += ".apk"

                length = int(self.headers.get("Content-Length", "0"))
                if length <= 0 or length > MAX_APK_BYTES:
                    self.send_json({"ok": False, "error": "גודל קובץ לא תקין (מקסימום 250MB)"}, status=400)
                    return
                apk_bytes = self.rfile.read(length)
                if not apk_bytes.startswith(b"PK\x03\x04"):
                    self.send_json({"ok": False, "error": "הקובץ אינו קובץ APK תקין"}, status=400)
                    return

                release = ensure_custom_release(gh_repo, tag)
                for asset in release.get("assets", []):
                    if asset["name"] == safe_name:
                        gh_request(
                            f"https://api.github.com/repos/{gh_repo}/releases/assets/{asset['id']}",
                            method="DELETE",
                        )

                upload_url = release["upload_url"].split("{", 1)[0] + f"?name={urllib.parse.quote(safe_name)}"
                c_up, d_up = gh_request(
                    upload_url,
                    method="POST",
                    data=apk_bytes,
                    content_type="application/vnd.android.package-archive",
                )
                if c_up not in (200, 201):
                    self.send_json({"ok": False, "error": f"העלאה נכשלה ({c_up}): {d_up}"}, status=500)
                    return

                self.send_json({
                    "ok": True,
                    "asset_name": d_up.get("name", safe_name),
                    "download_url": d_up.get("browser_download_url", ""),
                    "size_mb": round(len(apk_bytes) / (1024 * 1024), 2),
                })
                return

            if parsed.path == "/api/publish":
                tok = read_token()
                if not tok:
                    self.send_json({"ok": False, "error": "יש להגדיר קודם GitHub Token בלשונית ההגדרות"}, status=400)
                    return

                body = self.read_json_body()
                if "config" in body:
                    save_config(body["config"])
                cfg = load_config()
                gh_repo = cfg["repo"]["github_repo"].strip().strip("/")
                branch = cfg["repo"].get("branch") or "main"

                c_get, d_get = gh_request(
                    f"https://api.github.com/repos/{gh_repo}/contents/apps.json?ref={branch}"
                )
                sha = d_get.get("sha") if (c_get == 200 and isinstance(d_get, dict)) else None

                content_b64 = base64.b64encode(APPS_JSON.read_bytes()).decode("ascii")
                payload = {
                    "message": "Update apps.json from Admin UI",
                    "content": content_b64,
                    "branch": branch,
                }
                if sha:
                    payload["sha"] = sha

                c_put, d_put = gh_request(
                    f"https://api.github.com/repos/{gh_repo}/contents/apps.json",
                    method="PUT",
                    data=json.dumps(payload).encode("utf-8"),
                )
                if c_put not in (200, 201):
                    self.send_json({"ok": False, "error": f"עדכון apps.json נכשל ({c_put}): {d_put}"}, status=500)
                    return

                gh_request(
                    f"https://api.github.com/repos/{gh_repo}/actions/workflows/build-fdroid-repo.yml/dispatches",
                    method="POST",
                    data=json.dumps({"ref": branch}).encode("utf-8"),
                )

                self.send_json({
                    "ok": True,
                    "message": "apps.json עודכן ב-GitHub והבנייה בענן התחילה!",
                })
                return

            if parsed.path == "/api/generate-keystore":
                body = self.read_json_body()
                cn = body.get("cn") or "FilteredAppStore"
                res = generate_keystore(cn=cn)
                self.send_json({"ok": True, "secrets": res})
                return

            self.send_json({"error": "Not found"}, status=404)
        except Exception as e:
            self.send_json({"ok": False, "error": str(e)}, status=500)


def main():
    new_pwd = ensure_admin_password()
    if new_pwd:
        print("=" * 60)
        print("GENERATED INITIAL ADMIN PASSWORD (SAVE IT NOW!):")
        print(f"  {new_pwd}")
        print("=" * 60)

    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), AdminHandler)
    url = f"http://127.0.0.1:{port}"
    print(f"Hardened Filtered F-Droid Admin UI running at {url}")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server.")


if __name__ == "__main__":
    main()
