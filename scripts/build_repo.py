#!/usr/bin/env python3
"""
Cloud F-Droid Repo Builder for GitHub Actions.
Reads apps.json, downloads APKs from GitHub Releases, F-Droid/IzzyOnDroid repos,
and custom APKs from GitHub Releases, then builds and signs a standard F-Droid
repository into ./public/fdroid/repo plus a Hebrew RTL landing page at ./public/index.html.
"""

import base64
import datetime
import html
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from urllib.parse import quote

import requests
import yaml

ROOT = Path(__file__).resolve().parent.parent
APPS_JSON = ROOT / "apps.json"
WORK_DIR = ROOT / ".fdroid_work"
PUBLIC_DIR = ROOT / "public"

GITHUB_TOKEN = os.environ.get("GITHUB_TOKEN", "").strip()
SESSION = requests.Session()
SESSION.headers.update({"User-Agent": "FilteredFDroidBuilder/1.0"})

FDROID_INDEX_CACHE: dict[str, dict] = {}


def gh_headers() -> dict:
    h = {"Accept": "application/vnd.github+json"}
    if GITHUB_TOKEN:
        h["Authorization"] = f"Bearer {GITHUB_TOKEN}"
    return h


def download_file(url: str, dest: Path, headers: dict | None = None) -> Path:
    print(f"  -> Downloading {url}")
    resp = SESSION.get(url, headers=headers or {}, stream=True, timeout=180, allow_redirects=True)
    resp.raise_for_status()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        for chunk in resp.iter_content(chunk_size=1024 * 256):
            if chunk:
                f.write(chunk)
    return dest


def sanitize_filename(name: str) -> str:
    safe = re.sub(r"[^A-Za-z0-9._-]+", "_", name)
    if not safe.lower().endswith(".apk"):
        safe += ".apk"
    return safe


def fetch_github_apk(app: dict, repo_dir: Path) -> tuple[str | None, dict]:
    gh_repo = app["github_repo"].strip().strip("/")
    gh_repo = re.sub(r"^https?://github\.com/", "", gh_repo)
    gh_repo = re.sub(r"\.git$", "", gh_repo)
    regex = re.compile(app.get("asset_regex") or r".*\.apk$", re.IGNORECASE)

    url = f"https://api.github.com/repos/{gh_repo}/releases/latest"
    r = SESSION.get(url, headers=gh_headers(), timeout=60)
    if r.status_code == 404:
        r = SESSION.get(f"https://api.github.com/repos/{gh_repo}/releases", headers=gh_headers(), timeout=60)
        r.raise_for_status()
        releases = r.json()
        if not releases:
            raise RuntimeError(f"No releases found for {gh_repo}")
        release = releases[0]
    else:
        r.raise_for_status()
        release = r.json()

    assets = [a for a in release.get("assets", []) if a["name"].lower().endswith(".apk")]
    matched = [a for a in assets if regex.search(a["name"])]
    if not matched:
        matched = assets
    if not matched:
        raise RuntimeError(f"No APK asset found in release {release.get('tag_name')} of {gh_repo}")

    # Prefer universal or arm64-v8a if multiple APKs matched
    def score(asset: dict) -> int:
        n = asset["name"].lower()
        if "universal" in n:
            return 0
        if "arm64" in n or "aarch64" in n:
            return 1
        if "armeabi" in n:
            return 2
        if "x86" in n:
            return 4
        return 3

    matched.sort(key=score)
    chosen = matched[0]
    fname = sanitize_filename(f"gh_{gh_repo.replace('/', '_')}_{chosen['name']}")
    dest = repo_dir / fname
    download_file(chosen["browser_download_url"], dest)

    # Fetch repo metadata for fallback description/website
    meta_info = {
        "source_code": f"https://github.com/{gh_repo}",
        "web_site": f"https://github.com/{gh_repo}",
    }
    try:
        rr = SESSION.get(f"https://api.github.com/repos/{gh_repo}", headers=gh_headers(), timeout=30)
        if rr.ok:
            rdata = rr.json()
            if rdata.get("description"):
                meta_info["fallback_summary"] = rdata["description"][:80]
                meta_info["fallback_description"] = rdata["description"]
            if rdata.get("homepage"):
                meta_info["web_site"] = rdata["homepage"]
    except Exception:
        pass

    return fname, meta_info


def load_fdroid_index(repo_url: str) -> dict:
    base = repo_url.rstrip("/")
    if base in FDROID_INDEX_CACHE:
        return FDROID_INDEX_CACHE[base]

    print(f"Fetching F-Droid index from {base}...")
    # Try index-v1.json first, then index-v1.jar
    try:
        r = SESSION.get(f"{base}/index-v1.json", timeout=120)
        if r.ok:
            data = r.json()
            FDROID_INDEX_CACHE[base] = data
            return data
    except Exception:
        pass

    jar_path = WORK_DIR / "_tmp_index_v1.jar"
    download_file(f"{base}/index-v1.jar", jar_path)
    with zipfile.ZipFile(jar_path, "r") as zf:
        data = json.loads(zf.read("index-v1.json").decode("utf-8"))
    jar_path.unlink(missing_ok=True)
    FDROID_INDEX_CACHE[base] = data
    return data


def fetch_fdroid_apk(app: dict, repo_dir: Path) -> tuple[str | None, dict]:
    pkg = app["package_name"].strip()
    base = (app.get("fdroid_repo_url") or "https://f-droid.org/repo").rstrip("/")
    idx = load_fdroid_index(base)

    packages = idx.get("packages", {}).get(pkg, [])
    if not packages:
        raise RuntimeError(f"Package {pkg} not found in {base}")

    # Prefer universal or arm64-v8a (modern Android phones) over x86/x86_64, then highest versionCode
    def abi_rank(p: dict) -> int:
        abis = p.get("nativecode") or []
        if not abis:
            return 0
        if "arm64-v8a" in abis:
            return 1
        if "armeabi-v7a" in abis:
            return 2
        return 3

    packages_sorted = sorted(packages, key=lambda p: (abi_rank(p), -p.get("versionCode", 0)))
    latest = packages_sorted[0]
    apk_name = latest["apkName"]
    fname = sanitize_filename(apk_name)
    download_file(f"{base}/{quote(apk_name)}", repo_dir / fname)

    meta_info = {}
    for a in idx.get("apps", []):
        if a.get("packageName") == pkg:
            loc = a.get("localized", {})
            en = loc.get("he") or loc.get("iw") or loc.get("en-US") or next(iter(loc.values()), {})
            meta_info["fallback_name"] = en.get("name") or a.get("name") or pkg
            meta_info["fallback_summary"] = en.get("summary") or a.get("summary") or ""
            meta_info["fallback_description"] = en.get("description") or a.get("description") or ""
            if a.get("sourceCode"):
                meta_info["source_code"] = a["sourceCode"]
            if a.get("webSite"):
                meta_info["web_site"] = a["webSite"]
            if a.get("categories"):
                meta_info["fallback_categories"] = a["categories"]
            break

    return fname, meta_info


def fetch_custom_apk(app: dict, repo_cfg: dict, repo_dir: Path) -> tuple[str | None, dict]:
    if app.get("apk_url"):
        fname = sanitize_filename(app.get("asset_name") or Path(app["apk_url"]).name)
        download_file(app["apk_url"], repo_dir / fname, headers=gh_headers())
        return fname, {}

    gh_repo = repo_cfg["github_repo"].strip().strip("/")
    tag = app.get("release_tag") or repo_cfg.get("custom_apks_tag") or "custom-apks"
    asset_name = app["asset_name"].strip()

    r = SESSION.get(
        f"https://api.github.com/repos/{gh_repo}/releases/tags/{tag}",
        headers=gh_headers(),
        timeout=60,
    )
    r.raise_for_status()
    release = r.json()

    chosen = None
    for a in release.get("assets", []):
        if a["name"] == asset_name:
            chosen = a
            break
    if not chosen:
        raise RuntimeError(f"Custom APK asset '{asset_name}' not found in release '{tag}' of {gh_repo}")

    fname = sanitize_filename(f"custom_{asset_name}")
    # Use API asset URL with octet-stream so it works for both public and private repos
    headers = gh_headers()
    headers["Accept"] = "application/octet-stream"
    download_file(chosen["url"], repo_dir / fname, headers=headers)
    return fname, {}


def setup_keystore(work_dir: Path) -> tuple[Path, str, str, str]:
    ks_b64 = os.environ.get("FDROID_KEYSTORE_B64", "").strip()
    ks_pass = os.environ.get("FDROID_KEYSTORE_PASS", "").strip()
    key_pass = os.environ.get("FDROID_KEY_PASS", "").strip() or ks_pass
    key_alias = os.environ.get("FDROID_KEY_ALIAS", "repokey").strip() or "repokey"
    ks_path = work_dir / "keystore.p12"

    if not ks_b64 or not ks_pass:
        raise RuntimeError(
            "Missing FDROID_KEYSTORE_B64 or FDROID_KEYSTORE_PASS secrets! "
            "Generate a keystore using the Admin UI or scripts/generate_keystore.py and add the secrets in GitHub."
        )

    ks_path.write_bytes(base64.b64decode(ks_b64))
    os.chmod(ks_path, 0o600)
    return ks_path, ks_pass, key_pass, key_alias


def get_cert_fingerprint(ks_path: Path, ks_pass: str, key_alias: str) -> str:
    try:
        out = subprocess.check_output(
            [
                "keytool", "-list", "-v",
                "-keystore", str(ks_path),
                "-storepass", ks_pass,
                "-alias", key_alias,
            ],
            text=True,
            stderr=subprocess.STDOUT,
        )
        m = re.search(r"SHA256:\s*([0-9A-Fa-f:]+)", out)
        if m:
            return m.group(1).replace(":", "").upper()
    except Exception as e:
        print(f"Warning: could not extract fingerprint: {e}")
    return ""


def run_fdroid(args: list[str], cwd: Path):
    cmd = ["fdroid"] + args
    print(f"Running: {' '.join(cmd)}")
    subprocess.run(cmd, cwd=str(cwd), check=True)


def write_landing_page(public_dir: Path, repo_cfg: dict, fingerprint: str, index_v1: dict, total_mb: float, errors: list[str]):
    repo_url = (os.environ.get("REPO_URL_OVERRIDE") or repo_cfg["repo_url"]).rstrip("/")
    repo_name = repo_cfg.get("name") or "חנות אפליקציות מסוננת"
    repo_desc = repo_cfg.get("description") or ""
    fdroid_link = f"fdroidrepo://{repo_url.replace('https://', '').replace('http://', '')}"
    if fingerprint:
        fdroid_link += f"?fingerprint={fingerprint}"

    apps_list = index_v1.get("apps", [])
    pkgs_map = index_v1.get("packages", {})

    # Locate Droid-ify APK if present for 1-click onboarding
    droidify_apk = ""
    if "com.looker.droidify" in pkgs_map and pkgs_map["com.looker.droidify"]:
        droidify_apk = pkgs_map["com.looker.droidify"][0].get("apkName", "")

    all_cats: list[str] = []
    seen_cats: set[str] = set()
    apps_cards = []

    for app in sorted(apps_list, key=lambda x: (x.get("name") or x.get("packageName") or "").lower()):
        pkg = app.get("packageName", "")
        name = app.get("name") or pkg
        summary = app.get("summary") or ""
        icon = app.get("icon") or ""
        cats = app.get("categories") or ["כללי"]
        for c in cats:
            if c not in seen_cats:
                seen_cats.add(c)
                all_cats.append(c)

        pkgs = pkgs_map.get(pkg, [])
        ver = pkgs[0].get("versionName", "") if pkgs else ""
        apk_file = pkgs[0].get("apkName", "") if pkgs else ""
        size_mb = round((pkgs[0].get("size", 0) or 0) / (1024 * 1024), 1) if pkgs else 0

        icon_html = (
            f'<img src="fdroid/repo/icons/{html.escape(icon)}" alt="" class="app-icon" loading="lazy" onerror="this.style.display=\'none\'">'
            if icon else '<div class="app-icon placeholder">📱</div>'
        )
        dl_btn = (
            f'<a class="dl-btn" href="fdroid/repo/{html.escape(apk_file)}">⬇️ הורד APK ({size_mb} MB)</a>'
            if apk_file else ""
        )
        cat_badges = "".join(f'<span class="cat-tag">{html.escape(c)}</span>' for c in cats[:3])
        cats_attr = html.escape("|".join(cats))
        search_attr = html.escape(f"{name} {summary} {pkg} {' '.join(cats)}".lower())

        apps_cards.append(
            f"""
            <div class="card" data-cats="{cats_attr}" data-search="{search_attr}">
              <div class="card-head">
                {icon_html}
                <div style="min-width:0;">
                  <div class="app-name">{html.escape(name)}</div>
                  <div class="app-meta">{html.escape(pkg)} {f'· v{html.escape(ver)}' if ver else ''}</div>
                </div>
              </div>
              <div class="cat-row">{cat_badges}</div>
              <p class="app-summary">{html.escape(summary)}</p>
              {dl_btn}
            </div>
            """
        )

    # Order categories nicely (recommended & kodesh first)
    preferred_order = ["מומלץ", "קודש ותורה", "תפילה וזמנים", "בסיס ומערכת", "תקשורת ואינטרנט", "ניווט ותחבורה", "מדיה", "כלים ומסמכים", "אבטחה"]
    ordered_cats = [c for c in preferred_order if c in seen_cats] + [c for c in all_cats if c not in preferred_order]
    cat_pills = '<button class="pill active" onclick="filterCat(\'\', this)">הכל (' + str(len(apps_list)) + ')</button>' + "".join(
        f'<button class="pill" onclick="filterCat(\'{html.escape(c)}\', this)">{html.escape(c)}</button>'
        for c in ordered_cats
    )

    qr_img = '<img src="fdroid/repo/index.png" alt="QR Code" class="qr" onerror="this.style.display=\'none\'">'
    gh_repo = repo_cfg.get("github_repo", "hshbuk/zarubank").strip().strip("/")
    locked_apk_url = f"https://github.com/{gh_repo}/releases/download/store-app-latest/FilteredStore.apk"
    droidify_step = (
        f'<a class="step-link" href="{html.escape(locked_apk_url)}">⬇️ הורד את אפליקציית החנות הסגורה (APK)</a>'
    )
    built_at = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    page = f"""<!DOCTYPE html>
<html lang="he" dir="rtl">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1.0">
  <title>{html.escape(repo_name)}</title>
  <style>
    :root {{ --bg:#0b1120; --panel:#111827; --card:#1e293b; --border:#334155; --text:#f8fafc; --muted:#94a3b8; --accent:#38bdf8; --ok:#22c55e; }}
    * {{ box-sizing: border-box; }}
    body {{ margin:0; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; background:var(--bg); color:var(--text); line-height:1.6; }}
    .wrap {{ max-width: 1060px; margin: 0 auto; padding: 28px 18px 60px; }}
    .hero {{ background: linear-gradient(135deg, #1e293b, #0f172a); border:1px solid var(--border); border-radius:18px; padding:26px; display:flex; gap:24px; align-items:center; justify-content:space-between; flex-wrap:wrap; }}
    h1 {{ margin:0 0 8px; font-size:28px; }}
    .desc {{ color:var(--muted); margin:0 0 16px; }}
    .actions {{ display:flex; gap:10px; flex-wrap:wrap; }}
    .btn {{ display:inline-block; background:var(--accent); color:#0b1120; font-weight:700; text-decoration:none; padding:11px 18px; border-radius:10px; font-size:14px; }}
    .btn-ok {{ background:var(--ok); color:#052e16; }}
    .repo-url {{ margin-top:14px; font-family:monospace; font-size:12px; background:#020617; padding:10px 12px; border-radius:8px; word-break:break-all; color:#cbd5e1; direction:ltr; text-align:left; }}
    .qr {{ width:165px; height:165px; background:#fff; padding:8px; border-radius:12px; }}
    .steps {{ display:grid; grid-template-columns: repeat(auto-fit, minmax(220px, 1fr)); gap:12px; margin-top:18px; }}
    .step {{ background:var(--panel); border:1px solid var(--border); border-radius:12px; padding:14px 16px; font-size:14px; }}
    .step strong {{ color:var(--accent); display:block; margin-bottom:4px; }}
    .step-link {{ color:var(--ok); font-weight:700; text-decoration:none; }}
    .toolbar {{ margin-top:26px; display:flex; flex-direction:column; gap:12px; }}
    .search {{ width:100%; background:#020617; color:var(--text); border:1px solid var(--border); border-radius:10px; padding:11px 14px; font-size:15px; }}
    .pills {{ display:flex; gap:8px; flex-wrap:wrap; }}
    .pill {{ background:var(--panel); color:var(--muted); border:1px solid var(--border); padding:6px 13px; border-radius:999px; cursor:pointer; font-size:13px; font-weight:600; }}
    .pill.active {{ background:var(--accent); color:#0b1120; border-color:var(--accent); }}
    .grid {{ display:grid; grid-template-columns: repeat(auto-fill, minmax(275px, 1fr)); gap:14px; margin-top:18px; }}
    .card {{ background:var(--card); border:1px solid var(--border); border-radius:14px; padding:16px; display:flex; flex-direction:column; gap:8px; }}
    .card.hidden {{ display:none; }}
    .card-head {{ display:flex; align-items:center; gap:12px; }}
    .app-icon {{ width:46px; height:46px; border-radius:12px; object-fit:contain; background:#0f172a; flex-shrink:0; }}
    .app-icon.placeholder {{ display:flex; align-items:center; justify-content:center; font-size:22px; }}
    .app-name {{ font-weight:700; font-size:15px; }}
    .app-meta {{ font-size:11px; color:var(--muted); direction:ltr; text-align:right; overflow:hidden; text-overflow:ellipsis; white-space:nowrap; }}
    .cat-row {{ display:flex; gap:5px; flex-wrap:wrap; }}
    .cat-tag {{ font-size:11px; background:#0f172a; color:#94a3b8; border:1px solid #334155; padding:1px 7px; border-radius:999px; }}
    .app-summary {{ margin:0; font-size:13px; color:#cbd5e1; flex:1; }}
    .dl-btn {{ align-self:flex-start; font-size:12px; color:var(--accent); text-decoration:none; border:1px solid var(--border); padding:6px 11px; border-radius:8px; }}
    footer {{ margin-top:40px; text-align:center; color:var(--muted); font-size:12px; }}
  </style>
</head>
<body>
  <div class="wrap">
    <div class="hero">
      <div style="flex:1; min-width:260px;">
        <h1>🛡️ {html.escape(repo_name)}</h1>
        <p class="desc">{html.escape(repo_desc)}</p>
        <div class="actions">
          <a class="btn btn-ok" href="{html.escape(locked_apk_url)}">🛡️ הורד אפליקציית חנות סגורה (APK)</a>
          <a class="btn" href="{html.escape(fdroid_link)}">➕ הוסף ל-F-Droid / Droid-ify</a>
        </div>
        <div class="repo-url">
          <div><strong>Repo URL:</strong> {html.escape(repo_url)}</div>
          {f'<div style="margin-top:4px;"><strong>Fingerprint:</strong> {html.escape(fingerprint)}</div>' if fingerprint else ''}
        </div>
      </div>
      {qr_img}
    </div>

    <div class="steps">
      <div class="step"><strong>שלב 1 — מתקינים את החנות</strong>{droidify_step}</div>
      <div class="step"><strong>שלב 2 — מוסיפים את המאגר</strong>לוחצים למעלה על "הוסף את החנות" או סורקים את קוד ה-QR</div>
      <div class="step"><strong>שלב 3 — מתקינים ומתעדכנים</strong>בוחרים אפליקציות מהחנות והן מתעדכנות אוטומטית</div>
    </div>

    <div class="toolbar">
      <input id="searchBox" class="search" type="search" placeholder="🔍 חפש אפליקציה (למשל: סידור, אוצריא, מקלדת, מפות)..." oninput="applyFilters()">
      <div class="pills">{cat_pills}</div>
    </div>

    <div class="grid" id="appsGrid">
      {''.join(apps_cards) or '<p style="color:var(--muted);">אין עדיין אפליקציות במאגר.</p>'}
    </div>

    <footer>
      {len(apps_list)} אפליקציות · נפח מאגר: {total_mb:.1f} MB · עודכן לאחרונה: {built_at}
    </footer>
  </div>
  <script>
    let activeCat = '';
    function filterCat(cat, btn) {{
      activeCat = cat;
      document.querySelectorAll('.pill').forEach(p => p.classList.remove('active'));
      btn.classList.add('active');
      applyFilters();
    }}
    function applyFilters() {{
      const q = (document.getElementById('searchBox').value || '').trim().toLowerCase();
      document.querySelectorAll('#appsGrid .card').forEach(card => {{
        const cats = (card.dataset.cats || '').split('|');
        const txt = card.dataset.search || '';
        const matchCat = !activeCat || cats.includes(activeCat);
        const matchQ = !q || txt.includes(q);
        card.classList.toggle('hidden', !(matchCat && matchQ));
      }});
    }}
  </script>
</body>
</html>
"""
    (public_dir / "index.html").write_text(page, encoding="utf-8")

    # Write stats.json for the Admin UI storage meter & health checks
    stats = {
        "app_count": len(apps_list),
        "total_mb": round(total_mb, 1),
        "built_at": built_at,
        "repo_url": repo_url,
        "errors": errors,
    }
    (public_dir / "stats.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf-8")


def main():
    config = json.loads(APPS_JSON.read_text(encoding="utf-8"))
    repo_cfg = config["repo"]
    apps = [a for a in config.get("apps", []) if a.get("enabled", True)]

    if WORK_DIR.exists():
        shutil.rmtree(WORK_DIR)
    WORK_DIR.mkdir(parents=True)
    repo_dir = WORK_DIR / "repo"
    meta_dir = WORK_DIR / "metadata"
    repo_dir.mkdir()
    meta_dir.mkdir()

    ks_path, ks_pass, key_pass, key_alias = setup_keystore(WORK_DIR)
    fingerprint = get_cert_fingerprint(ks_path, ks_pass, key_alias)

    effective_repo_url = (os.environ.get("REPO_URL_OVERRIDE") or repo_cfg["repo_url"]).rstrip("/")
    fdroid_cfg = {
        "repo_url": effective_repo_url,
        "repo_name": repo_cfg.get("name") or "Filtered App Store",
        "repo_description": repo_cfg.get("description") or "Filtered F-Droid Repository",
        "keystore": str(ks_path.name),
        "keystorepass": ks_pass,
        "keypass": key_pass,
        "repo_keyalias": key_alias,
        "archive_older": 0,
    }
    (WORK_DIR / "config.yml").write_text(yaml.safe_dump(fdroid_cfg, allow_unicode=True), encoding="utf-8")
    os.chmod(WORK_DIR / "config.yml", 0o600)

    # Track downloaded APK filename -> app entry + fetched fallback info
    downloaded: dict[str, tuple[dict, dict]] = {}
    errors: list[str] = []

    for app in apps:
        src = app.get("source")
        label = app.get("name") or app.get("id") or src
        print(f"\nProcessing [{src}] {label}...")
        try:
            if src == "github":
                fname, info = fetch_github_apk(app, repo_dir)
            elif src == "fdroid":
                fname, info = fetch_fdroid_apk(app, repo_dir)
            elif src == "custom":
                fname, info = fetch_custom_apk(app, repo_cfg, repo_dir)
            else:
                print(f"  Unknown source '{src}', skipping.")
                continue
            if fname:
                downloaded[fname] = (app, info)
        except Exception as e:
            msg = f"Failed to fetch {label}: {e}"
            print(f"  ERROR: {msg}")
            errors.append(msg)

    if not downloaded:
        print("Warning: No APKs were downloaded!")

    # Pass 1: let fdroid inspect APKs and create skeleton metadata + index-v1.json
    run_fdroid(["update", "--create-metadata", "--use-date-from-apk"], WORK_DIR)

    # Map apkName -> packageName from index-v1.json
    idx_v1_path = repo_dir / "index-v1.json"
    idx_v1 = json.loads(idx_v1_path.read_text(encoding="utf-8")) if idx_v1_path.exists() else {}
    apk_to_pkg: dict[str, str] = {}
    for pkg, pkg_entries in idx_v1.get("packages", {}).items():
        for entry in pkg_entries:
            if entry.get("apkName"):
                apk_to_pkg[entry["apkName"]] = pkg

    # Overlay custom Hebrew/English metadata onto metadata/<pkg>.yml
    for fname, (app, info) in downloaded.items():
        pkg = apk_to_pkg.get(fname)
        if not pkg:
            continue
        yml_path = meta_dir / f"{pkg}.yml"
        existing = {}
        if yml_path.exists():
            existing = yaml.safe_load(yml_path.read_text(encoding="utf-8")) or {}

        name = (app.get("name") or "").strip() or info.get("fallback_name") or existing.get("AutoName") or pkg
        summary = (app.get("summary") or "").strip() or info.get("fallback_summary") or ""
        description = (app.get("description") or "").strip() or info.get("fallback_description") or summary
        cats = app.get("categories") or info.get("fallback_categories") or ["כללי"]

        existing["Name"] = name
        if summary:
            existing["Summary"] = summary[:80]
        if description:
            existing["Description"] = description
        existing["Categories"] = cats
        if info.get("source_code"):
            existing["SourceCode"] = info["source_code"]
        if info.get("web_site"):
            existing["WebSite"] = info["web_site"]

        yml_path.write_text(yaml.safe_dump(existing, allow_unicode=True, sort_keys=False), encoding="utf-8")

    # Pass 2: rebuild final signed repo with overlaid metadata
    run_fdroid(["update", "--use-date-from-apk"], WORK_DIR)

    final_idx = json.loads(idx_v1_path.read_text(encoding="utf-8")) if idx_v1_path.exists() else {}

    # Assemble public/ directory for GitHub Pages
    if PUBLIC_DIR.exists():
        shutil.rmtree(PUBLIC_DIR)
    (PUBLIC_DIR / "fdroid").mkdir(parents=True)
    shutil.copytree(repo_dir, PUBLIC_DIR / "fdroid" / "repo")
    # Also create .nojekyll so GitHub Pages serves everything raw
    (PUBLIC_DIR / ".nojekyll").write_text("", encoding="utf-8")
    total_bytes = sum(p.stat().st_size for p in (PUBLIC_DIR / "fdroid" / "repo").rglob("*") if p.is_file())
    total_mb = total_bytes / (1024 * 1024)
    write_landing_page(PUBLIC_DIR, repo_cfg, fingerprint, final_idx, total_mb, errors)

    print(f"\nDone! Built F-Droid repo with {len(final_idx.get('apps', []))} apps ({total_mb:.1f} MB) into {PUBLIC_DIR}")
    if errors:
        print("\nWarnings/Errors during fetch:")
        for err in errors:
            print(f" - {err}")


if __name__ == "__main__":
    main()
