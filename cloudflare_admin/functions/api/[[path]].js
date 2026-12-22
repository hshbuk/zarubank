// Cloudflare Pages Function: handles all /api/* routes for the Filtered F-Droid Admin UI

import { signSession, timingSafeEqual } from "../_middleware.js";

const SESSION_TTL_MS = 12 * 3600 * 1000;
const MAX_APK_BYTES = 95 * 1024 * 1024; // 95MB (Cloudflare Pages Functions limit)

function jsonResp(obj, status = 200, extraHeaders = {}) {
  return new Response(JSON.stringify(obj), {
    status,
    headers: { "Content-Type": "application/json; charset=utf-8", ...extraHeaders },
  });
}

function getGhRepo(env, fallback = "hshbuk/zarubank") {
  return (env.GITHUB_REPO || fallback).trim().replace(/^\/+|\/+$/g, "");
}

function ghHeaders(env, extra = {}) {
  const h = {
    "User-Agent": "FilteredFDroidCloudflareUI/1.0",
    Accept: "application/vnd.github+json",
    ...extra,
  };
  if (env.GITHUB_TOKEN) {
    h.Authorization = `Bearer ${env.GITHUB_TOKEN.trim()}`;
  }
  return h;
}

function toBase64Utf8(str) {
  const bytes = new TextEncoder().encode(str);
  let bin = "";
  for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
  return btoa(bin);
}

function fromBase64Utf8(b64) {
  const bin = atob(b64.replace(/\s+/g, ""));
  const bytes = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
  return new TextDecoder().decode(bytes);
}

async function fetchAppsJsonFromGitHub(env) {
  const repo = getGhRepo(env);
  const branch = (env.GITHUB_BRANCH || "main").trim();
  const r = await fetch(`https://api.github.com/repos/${repo}/contents/apps.json?ref=${branch}`, {
    headers: ghHeaders(env),
  });
  if (!r.ok) {
    const err = await r.text();
    throw new Error(`לא ניתן לקרוא apps.json מ-GitHub (${r.status}): ${err}`);
  }
  const data = await r.json();
  const config = JSON.parse(fromBase64Utf8(data.content));
  return { config, sha: data.sha };
}

async function ensureCustomRelease(env, ghRepo, tag) {
  const r = await fetch(`https://api.github.com/repos/${ghRepo}/releases/tags/${tag}`, {
    headers: ghHeaders(env),
  });
  if (r.ok) return r.json();
  if (r.status === 404) {
    const r2 = await fetch(`https://api.github.com/repos/${ghRepo}/releases`, {
      method: "POST",
      headers: ghHeaders(env, { "Content-Type": "application/json" }),
      body: JSON.stringify({
        tag_name: tag,
        name: "Custom APKs Storage",
        body: "Automated storage for custom filtered store APK files.",
        draft: false,
        prerelease: false,
      }),
    });
    if (!r2.ok) throw new Error(`יצירת Release נכשלה (${r2.status})`);
    return r2.json();
  }
  throw new Error(`שגיאת GitHub Releases (${r.status})`);
}

export async function onRequest(context) {
  const { request, env, params, data } = context;
  const sub = Array.isArray(params.path) ? params.path.join("/") : String(params.path || "");

  try {
    // --- POST /api/login ---
    if (sub === "login" && request.method === "POST") {
      if (!env.ADMIN_PASSWORD) {
        return jsonResp({ ok: false, error: "לא הוגדר משתנה ADMIN_PASSWORD בהגדרות Cloudflare Pages" }, 500);
      }
      const body = await request.json().catch(() => ({}));
      const valid = await timingSafeEqual(body.password || "", env.ADMIN_PASSWORD);
      if (!valid) {
        await new Promise((res) => setTimeout(res, 600));
        return jsonResp({ ok: false, error: "סיסמה שגויה" }, 401);
      }

      const csrfBytes = new Uint8Array(24);
      crypto.getRandomValues(csrfBytes);
      const csrf = Array.from(csrfBytes, (b) => b.toString(16).padStart(2, "0")).join("");
      const token = await signSession({ exp: Date.now() + SESSION_TTL_MS, csrf }, env);
      const isHttps = new URL(request.url).protocol === "https:";
      const cookie = [
        `admin_sid=${token}`,
        "Path=/",
        "HttpOnly",
        "SameSite=Strict",
        `Max-Age=${Math.floor(SESSION_TTL_MS / 1000)}`,
        ...(isHttps ? ["Secure"] : []),
      ].join("; ");

      return jsonResp({ ok: true }, 200, { "Set-Cookie": cookie });
    }

    // --- POST /api/logout ---
    if (sub === "logout" && request.method === "POST") {
      return jsonResp({ ok: true }, 200, {
        "Set-Cookie": "admin_sid=; Path=/; HttpOnly; SameSite=Strict; Max-Age=0",
      });
    }

    // --- GET /api/config ---
    if (sub === "config" && request.method === "GET") {
      const { config } = await fetchAppsJsonFromGitHub(env);
      return jsonResp({
        ok: true,
        config,
        csrf_token: data.session.csrf,
        has_token: Boolean(env.GITHUB_TOKEN),
      });
    }

    // --- GET /api/workflow-status ---
    if (sub === "workflow-status" && request.method === "GET") {
      const repo = getGhRepo(env);
      const r = await fetch(
        `https://api.github.com/repos/${repo}/actions/workflows/build-fdroid-repo.yml/runs?per_page=5`,
        { headers: ghHeaders(env) }
      );
      if (!r.ok) return jsonResp({ ok: false, error: `GitHub API (${r.status})` });
      const d = await r.json();
      const runs = (d.workflow_runs || []).map((x) => ({
        id: x.id,
        status: x.status,
        conclusion: x.conclusion,
        created_at: x.created_at,
        html_url: x.html_url,
      }));
      return jsonResp({ ok: true, runs });
    }

    // --- POST /api/preview/github ---
    if (sub === "preview/github" && request.method === "POST") {
      const body = await request.json();
      let rawRepo = String(body.github_repo || "").trim().replace(/^\/+|\/+$/g, "");
      rawRepo = rawRepo.replace(/^https?:\/\/github\.com\//i, "").replace(/\.git$/i, "");
      const parts = rawRepo.split("/");
      if (parts.length < 2) {
        return jsonResp({ ok: false, error: "יש להזין כתובת GitHub תקינה (למשל owner/repo)" }, 400);
      }
      const ghRepo = `${parts[0]}/${parts[1]}`;
      const rRepo = await fetch(`https://api.github.com/repos/${ghRepo}`, { headers: ghHeaders(env) });
      if (!rRepo.ok) return jsonResp({ ok: false, error: `לא נמצא ריפו (${rRepo.status})` }, 400);
      const dRepo = await rRepo.json();

      let rRel = await fetch(`https://api.github.com/repos/${ghRepo}/releases/latest`, { headers: ghHeaders(env) });
      let dRel = {};
      if (rRel.status === 404) {
        const rList = await fetch(`https://api.github.com/repos/${ghRepo}/releases`, { headers: ghHeaders(env) });
        if (rList.ok) {
          const list = await rList.json();
          dRel = Array.isArray(list) && list.length ? list[0] : {};
        }
      } else if (rRel.ok) {
        dRel = await rRel.json();
      }

      const apks = (dRel.assets || [])
        .map((a) => a.name)
        .filter((n) => n.toLowerCase().endsWith(".apk"));

      return jsonResp({
        ok: true,
        github_repo: ghRepo,
        name: dRepo.name || parts[1],
        description: dRepo.description || "",
        latest_tag: dRel.tag_name || "",
        apk_assets: apks,
      });
    }

    // --- POST /api/preview/fdroid ---
    if (sub === "preview/fdroid" && request.method === "POST") {
      const body = await request.json();
      let repoUrl = String(body.repo_url || "").trim().replace(/\/+$/, "");
      if (!repoUrl) return jsonResp({ ok: false, error: "יש להזין כתובת מאגר" }, 400);
      if (!/^https?:\/\//i.test(repoUrl)) repoUrl = "https://" + repoUrl;

      let appsOut = [];
      // Try index-v1.json first, then index-v2.json
      const r1 = await fetch(`${repoUrl}/index-v1.json`, {
        headers: { "User-Agent": "FilteredFDroidCloudflareUI/1.0" },
      });
      if (r1.ok) {
        const idx = await r1.json();
        appsOut = (idx.apps || []).slice(0, 80).map((a) => {
          const loc = a.localized || {};
          const best = loc.he || loc.iw || loc["en-US"] || Object.values(loc)[0] || {};
          return {
            packageName: a.packageName || "",
            name: best.name || a.name || a.packageName || "",
            summary: best.summary || a.summary || "",
          };
        });
      } else {
        const r2 = await fetch(`${repoUrl}/index-v2.json`, {
          headers: { "User-Agent": "FilteredFDroidCloudflareUI/1.0" },
        });
        if (!r2.ok) {
          return jsonResp({ ok: false, error: `לא הצלחתי לקרוא אינדקס F-Droid מ-${repoUrl}` }, 400);
        }
        const idx2 = await r2.json();
        const pkgs = idx2.packages || {};
        appsOut = Object.entries(pkgs)
          .slice(0, 80)
          .map(([pkg, val]) => {
            const m = val.metadata || {};
            const pick = (obj) => (obj ? obj.he || obj.iw || obj["en-US"] || Object.values(obj)[0] || "" : "");
            return {
              packageName: pkg,
              name: pick(m.name) || pkg,
              summary: pick(m.summary) || "",
            };
          });
      }

      return jsonResp({ ok: true, repo_url: repoUrl, apps: appsOut });
    }

    // --- POST /api/upload-apk ---
    if (sub === "upload-apk" && request.method === "POST") {
      if (!env.GITHUB_TOKEN) {
        return jsonResp({ ok: false, error: "חסר GITHUB_TOKEN בהגדרות Cloudflare Pages" }, 500);
      }
      const { config } = await fetchAppsJsonFromGitHub(env);
      const ghRepo = getGhRepo(env, config.repo?.github_repo);
      const tag = config.repo?.custom_apks_tag || "custom-apks";

      const rawName = decodeURIComponent(request.headers.get("X-Filename") || "custom.apk");
      let safeName = rawName.replace(/[^A-Za-z0-9._-]+/g, "_");
      if (!safeName.toLowerCase().endsWith(".apk")) safeName += ".apk";

      const buf = await request.arrayBuffer();
      if (buf.byteLength <= 4 || buf.byteLength > MAX_APK_BYTES) {
        return jsonResp({ ok: false, error: "גודל קובץ לא תקין (מקסימום 95MB)" }, 400);
      }
      const u8 = new Uint8Array(buf);
      if (u8[0] !== 0x50 || u8[1] !== 0x4b || u8[2] !== 0x03 || u8[3] !== 0x04) {
        return jsonResp({ ok: false, error: "הקובץ אינו קובץ APK תקין" }, 400);
      }

      const release = await ensureCustomRelease(env, ghRepo, tag);
      for (const asset of release.assets || []) {
        if (asset.name === safeName) {
          await fetch(`https://api.github.com/repos/${ghRepo}/releases/assets/${asset.id}`, {
            method: "DELETE",
            headers: ghHeaders(env),
          });
        }
      }

      const uploadUrl = release.upload_url.split("{")[0] + `?name=${encodeURIComponent(safeName)}`;
      const rUp = await fetch(uploadUrl, {
        method: "POST",
        headers: ghHeaders(env, { "Content-Type": "application/vnd.android.package-archive" }),
        body: buf,
      });
      if (!rUp.ok) {
        const err = await rUp.text();
        return jsonResp({ ok: false, error: `העלאה נכשלה (${rUp.status}): ${err}` }, 500);
      }
      const dUp = await rUp.json();
      return jsonResp({
        ok: true,
        asset_name: dUp.name || safeName,
        download_url: dUp.browser_download_url || "",
        size_mb: Math.round((buf.byteLength / (1024 * 1024)) * 100) / 100,
      });
    }

    // --- POST /api/publish ---
    if (sub === "publish" && request.method === "POST") {
      if (!env.GITHUB_TOKEN) {
        return jsonResp({ ok: false, error: "חסר GITHUB_TOKEN בהגדרות Cloudflare Pages" }, 500);
      }
      const body = await request.json();
      const newCfg = body.config;
      const ghRepo = getGhRepo(env, newCfg?.repo?.github_repo);
      const branch = (newCfg?.repo?.branch || env.GITHUB_BRANCH || "main").trim();

      const { sha } = await fetchAppsJsonFromGitHub(env);
      const contentB64 = toBase64Utf8(JSON.stringify(newCfg, null, 2) + "\n");

      const rPut = await fetch(`https://api.github.com/repos/${ghRepo}/contents/apps.json`, {
        method: "PUT",
        headers: ghHeaders(env, { "Content-Type": "application/json" }),
        body: JSON.stringify({
          message: "Update apps.json from Cloudflare Admin UI",
          content: contentB64,
          branch,
          sha,
        }),
      });
      if (!rPut.ok) {
        const err = await rPut.text();
        return jsonResp({ ok: false, error: `עדכון apps.json נכשל (${rPut.status}): ${err}` }, 500);
      }

      // Trigger workflow_dispatch as well
      await fetch(
        `https://api.github.com/repos/${ghRepo}/actions/workflows/build-fdroid-repo.yml/dispatches`,
        {
          method: "POST",
          headers: ghHeaders(env, { "Content-Type": "application/json" }),
          body: JSON.stringify({ ref: branch }),
        }
      );

      return jsonResp({ ok: true, message: "apps.json עודכן ב-GitHub והבנייה בענן התחילה!" });
    }

    return jsonResp({ ok: false, error: "Not found" }, 404);
  } catch (e) {
    return jsonResp({ ok: false, error: e?.message || String(e) }, 500);
  }
}
