#!/usr/bin/env python3
"""
Ultra-lightweight local Hebrew Admin UI for the Filtered F-Droid App Store.
Uses ONLY Python standard library (zero pip dependencies, <200KB footprint).
"""

import base64
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_JSON = ROOT / "apps.json"
ENV_LOCAL = ROOT / ".env.local"
INDEX_HTML = Path(__file__).resolve().parent / "index.html"

sys.path.insert(0, str(ROOT / "scripts"))
from generate_keystore import generate_keystore  # noqa: E402


def read_token() -> str:
    if ENV_LOCAL.exists():
        for line in ENV_LOCAL.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line.startswith("GITHUB_TOKEN="):
                return line.split("=", 1)[1].strip().strip('"').strip("'")
    return os.environ.get("GITHUB_TOKEN", "").strip()


def save_token(token: str):
    ENV_LOCAL.write_text(f"GITHUB_TOKEN={token.strip()}\n", encoding="utf-8")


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


class AdminHandler(BaseHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"[UI] {args[0]}")

    def send_json(self, obj: dict, status: int = 200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def read_json_body(self) -> dict:
        length = int(self.headers.get("Content-Length", "0"))
        raw = self.rfile.read(length) if length > 0 else b"{}"
        return json.loads(raw.decode("utf-8"))

    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            html_bytes = INDEX_HTML.read_bytes()
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(html_bytes)))
            self.end_headers()
            self.wfile.write(html_bytes)
            return

        if parsed.path == "/api/config":
            tok = read_token()
            masked = (tok[:6] + "..." + tok[-4:]) if len(tok) > 12 else ("***" if tok else "")
            self.send_json({
                "config": load_config(),
                "has_token": bool(tok),
                "token_preview": masked,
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
            if parsed.path == "/api/config":
                body = self.read_json_body()
                save_config(body["config"])
                self.send_json({"ok": True})
                return

            if parsed.path == "/api/token":
                body = self.read_json_body()
                save_token(body.get("token", ""))
                self.send_json({"ok": True})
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
                if length <= 0:
                    self.send_json({"ok": False, "error": "קובץ ריק"}, status=400)
                    return
                apk_bytes = self.rfile.read(length)

                release = ensure_custom_release(gh_repo, tag)
                # Delete existing asset with same name if present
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

                # Get current SHA of apps.json on GitHub (if it exists)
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

                # Also trigger workflow_dispatch in case content was unchanged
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
    port = int(os.environ.get("PORT", "8765"))
    server = ThreadingHTTPServer(("127.0.0.1", port), AdminHandler)
    url = f"http://127.0.0.1:{port}"
    print(f"Filtered F-Droid Admin UI running at {url}")
    if "--no-browser" not in sys.argv:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopping server.")


if __name__ == "__main__":
    main()
