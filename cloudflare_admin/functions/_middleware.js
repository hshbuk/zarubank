// Global security & authentication middleware for Cloudflare Pages Admin UI

const enc = new TextEncoder();
const dec = new TextDecoder();

function b64urlEncode(bytes) {
  let s = "";
  const arr = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  for (let i = 0; i < arr.length; i++) s += String.fromCharCode(arr[i]);
  return btoa(s).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/, "");
}

function b64urlDecode(str) {
  const pad = "=".repeat((4 - (str.length % 4)) % 4);
  const bin = atob(str.replace(/-/g, "+").replace(/_/g, "/") + pad);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) out[i] = bin.charCodeAt(i);
  return out;
}

export async function getSigningKey(env) {
  const seed = env.SESSION_SECRET || `${env.ADMIN_PASSWORD || ""}::${env.GITHUB_TOKEN || ""}::fdroid-admin-v1`;
  const hash = await crypto.subtle.digest("SHA-256", enc.encode(seed));
  return crypto.subtle.importKey("raw", hash, { name: "HMAC", hash: "SHA-256" }, false, ["sign", "verify"]);
}

export async function signSession(payload, env) {
  const key = await getSigningKey(env);
  const payloadB64 = b64urlEncode(enc.encode(JSON.stringify(payload)));
  const sig = await crypto.subtle.sign("HMAC", key, enc.encode(payloadB64));
  return `${payloadB64}.${b64urlEncode(sig)}`;
}

export async function verifySession(token, env) {
  if (!token || !token.includes(".")) return null;
  const [payloadB64, sigB64] = token.split(".", 2);
  try {
    const key = await getSigningKey(env);
    const sig = b64urlDecode(sigB64);
    const ok = await crypto.subtle.verify("HMAC", key, sig, enc.encode(payloadB64));
    if (!ok) return null;
    const payload = JSON.parse(dec.decode(b64urlDecode(payloadB64)));
    if (!payload.exp || Date.now() > payload.exp) return null;
    return payload;
  } catch {
    return null;
  }
}

export async function timingSafeEqual(a, b) {
  const key = await crypto.subtle.importKey(
    "raw",
    enc.encode("const-time-cmp"),
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const [ha, hb] = await Promise.all([
    crypto.subtle.sign("HMAC", key, enc.encode(String(a || ""))),
    crypto.subtle.sign("HMAC", key, enc.encode(String(b || ""))),
  ]);
  const ua = new Uint8Array(ha);
  const ub = new Uint8Array(hb);
  let diff = 0;
  for (let i = 0; i < ua.length; i++) diff |= ua[i] ^ ub[i];
  return diff === 0;
}

function parseCookie(header, name) {
  if (!header) return null;
  for (const part of header.split(";")) {
    const [k, ...rest] = part.trim().split("=");
    if (k === name) return rest.join("=");
  }
  return null;
}

function withSecurityHeaders(resp) {
  const r = new Response(resp.body, resp);
  r.headers.set("X-Content-Type-Options", "nosniff");
  r.headers.set("X-Frame-Options", "DENY");
  r.headers.set("Referrer-Policy", "no-referrer");
  r.headers.set("Cache-Control", "no-store");
  r.headers.set(
    "Content-Security-Policy",
    "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
  );
  return r;
}

export async function onRequest(context) {
  const { request, env, next } = context;
  const url = new URL(request.url);
  const path = url.pathname;

  // Allow login page & login API without session
  if (path === "/login" || path === "/login.html" || path === "/api/login") {
    const resp = await next();
    return withSecurityHeaders(resp);
  }

  const cookieTok = parseCookie(request.headers.get("Cookie"), "admin_sid");
  const session = await verifySession(cookieTok, env);

  if (!session) {
    if (path.startsWith("/api/")) {
      return withSecurityHeaders(
        new Response(JSON.stringify({ ok: false, error: "נדרשת התחברות" }), {
          status: 401,
          headers: { "Content-Type": "application/json; charset=utf-8" },
        })
      );
    }
    return withSecurityHeaders(Response.redirect(new URL("/login.html", url), 302));
  }

  // Enforce CSRF token on all mutating API requests
  if (path.startsWith("/api/") && request.method !== "GET" && request.method !== "HEAD") {
    const csrf = request.headers.get("X-CSRF-Token") || "";
    const validCsrf = await timingSafeEqual(csrf, session.csrf);
    if (!validCsrf) {
      return withSecurityHeaders(
        new Response(JSON.stringify({ ok: false, error: "שגיאת אבטחה (CSRF). רענן את הדף." }), {
          status: 403,
          headers: { "Content-Type": "application/json; charset=utf-8" },
        })
      );
    }
  }

  context.data.session = session;
  const resp = await next();
  return withSecurityHeaders(resp);
}
