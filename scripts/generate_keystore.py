#!/usr/bin/env python3
"""
Generate a fresh F-Droid signing keystore (PKCS12) using Java's keytool,
and output the exact GitHub Secrets needed for GitHub Actions.
"""

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path


def find_keytool() -> str:
    kt = shutil.which("keytool")
    if kt:
        return kt
    # Common Windows JDK paths
    for base in [Path("C:/Program Files/Eclipse Adoptium"), Path("C:/Program Files/Java")]:
        if base.exists():
            for p in base.rglob("keytool.exe"):
                return str(p)
    raise FileNotFoundError("keytool not found in PATH. Please install Java JDK.")


def generate_keystore(cn: str = "FilteredAppStore", alias: str = "repokey") -> dict:
    keytool = find_keytool()
    password = secrets.token_urlsafe(24)

    with tempfile.TemporaryDirectory() as tmpdir:
        ks_path = Path(tmpdir) / "keystore.p12"
        cmd = [
            keytool,
            "-J-Duser.language=en",
            "-genkeypair",
            "-v",
            "-keystore", str(ks_path),
            "-storetype", "PKCS12",
            "-alias", alias,
            "-keyalg", "RSA",
            "-keysize", "4096",
            "-validity", "10000",
            "-storepass", password,
            "-keypass", password,
            "-dname", f"CN={cn}, OU=FDroid, O=FilteredStore, C=IL",
        ]
        subprocess.run(cmd, check=True, capture_output=True)

        list_raw = subprocess.check_output(
            [
                keytool, "-J-Duser.language=en", "-list", "-v",
                "-keystore", str(ks_path),
                "-storepass", password,
                "-alias", alias,
            ],
            stderr=subprocess.STDOUT,
        )
        list_out = list_raw.decode("utf-8", errors="replace")
        m = re.search(r"SHA256:\s*([0-9A-Fa-f:]+)", list_out)
        fingerprint = m.group(1).replace(":", "").upper() if m else ""
        b64 = base64.b64encode(ks_path.read_bytes()).decode("ascii")

    return {
        "FDROID_KEYSTORE_B64": b64,
        "FDROID_KEYSTORE_PASS": password,
        "FDROID_KEY_PASS": password,
        "FDROID_KEY_ALIAS": alias,
        "fingerprint": fingerprint,
    }


if __name__ == "__main__":
    result = generate_keystore()
    if "--json" in sys.argv:
        print(json.dumps(result, ensure_ascii=False))
    else:
        print("=== F-Droid Keystore Generated ===")
        print(f"SHA-256 Fingerprint: {result['fingerprint']}\n")
        print("Add these 4 Secrets in GitHub -> Repo Settings -> Secrets and variables -> Actions:")
        for k in ["FDROID_KEYSTORE_B64", "FDROID_KEYSTORE_PASS", "FDROID_KEY_PASS", "FDROID_KEY_ALIAS"]:
            print(f"\n{k}=\n{result[k]}")
