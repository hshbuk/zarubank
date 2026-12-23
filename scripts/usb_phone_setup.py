#!/usr/bin/env python3
"""
One-Click USB Phone Setup Tool (ADB).
Downloads the recommended/base APKs from the live Filtered F-Droid Store into a
temporary folder (zero permanent disk usage on PC!), installs them onto a connected
Android phone via ADB, and opens the F-Droid repo onboarding link on the device.
"""

import json
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
APPS_JSON = ROOT / "apps.json"


def check_adb() -> str:
    adb = shutil.which("adb")
    if not adb:
        print("שגיאה: adb לא נמצא במחשב. התקן Android Platform-Tools והוסף ל-PATH.")
        sys.exit(1)
    out = subprocess.check_output([adb, "devices"], text=True)
    devices = [line for line in out.splitlines()[1:] if "\tdevice" in line]
    if not devices:
        print("לא זוהה טלפון מחובר ב-USB עם USB Debugging פעיל.")
        print("הפעל 'ניפוי באגים ב-USB' (USB Debugging) בהגדרות מפתחים בטלפון ונסה שוב.")
        sys.exit(1)
    print(f"זוהה מכשיר: {devices[0].split()[0]}")
    return adb


def main():
    cfg = json.loads(APPS_JSON.read_text(encoding="utf-8"))
    repo_url = cfg["repo"]["repo_url"].rstrip("/")
    print(f"מושך רשימת אפליקציות מהחנות: {repo_url}")

    adb = check_adb()
    idx_url = f"{repo_url}/index-v1.json"
    req = urllib.request.Request(idx_url, headers={"User-Agent": "USBPhoneSetup/1.0"})
    idx = json.loads(urllib.request.urlopen(req, timeout=60).read().decode("utf-8"))

    apps = idx.get("apps", [])
    pkgs = idx.get("packages", {})

    print("\nבחר חבילת התקנה:")
    print("  1) חבילת חובה מומלצת (קטגוריית 'מומלץ' — הכי מהיר)")
    print("  2) כל אפליקציות הבסיס והקודש ('בסיס ומערכת' + 'קודש ותורה' + 'מומלץ')")
    print("  3) הכל — כל האפליקציות שבחנות")
    choice = input("בחירה (1/2/3) [ברירת מחדל: 1]: ").strip() or "1"

    selected = []
    for a in apps:
        cats = set(a.get("categories") or [])
        if choice == "1" and "מומלץ" in cats:
            selected.append(a)
        elif choice == "2" and ({"מומלץ", "בסיס ומערכת", "קודש ותורה"} & cats):
            selected.append(a)
        elif choice == "3":
            selected.append(a)

    print(f"\nנבחרו {len(selected)} אפליקציות להתקנה על המכשיר...")
    with tempfile.TemporaryDirectory() as tmpdir:
        tmp = Path(tmpdir)
        for i, a in enumerate(selected, 1):
            pkg = a["packageName"]
            name = a.get("name") or pkg
            entries = pkgs.get(pkg, [])
            if not entries:
                continue
            apk_name = entries[0]["apkName"]
            apk_path = tmp / apk_name
            print(f"[{i}/{len(selected)}] מוריד ומתקין: {name}...")
            try:
                urllib.request.urlretrieve(f"{repo_url}/{apk_name}", apk_path)
                res = subprocess.run([adb, "install", "-r", str(apk_path)], capture_output=True, text=True)
                if res.returncode == 0:
                    print("   ✅ הותקן בהצלחה")
                else:
                    print(f"   ⚠️ שגיאת התקנה: {(res.stderr or res.stdout).strip()}")
            except Exception as e:
                print(f"   ❌ שגיאה: {e}")
            finally:
                apk_path.unlink(missing_ok=True)

    # Open fdroidrepo:// link on phone so Droid-ify/F-Droid adds the repo immediately
    fdroid_uri = f"fdroidrepo://{repo_url.replace('https://', '').replace('http://', '')}"
    subprocess.run([adb, "shell", "am", "start", "-a", "android.intent.action.VIEW", "-d", fdroid_uri], capture_output=True)
    print("\n🎉 הסטאפ הסתיים! כל הקבצים הזמניים נמחקו מהמחשב.")


if __name__ == "__main__":
    main()
