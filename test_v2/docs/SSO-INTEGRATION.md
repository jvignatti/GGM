# SSO Integration Specification — GGM Grant Dashboard

**Audience:** IT / infrastructure engineers implementing authentication
**Status:** Specification only. No authentication code exists in this application.
**Last updated:** 2026-07-29

---

## 1. Purpose and scope

The GGM dashboard is a static, client-side application: one HTML file, a vendored
JavaScript folder, and a JSON data file. It has no backend, no database, no session
store, and no user accounts. It performs no writes of any kind to a server.

This document specifies exactly where and how authentication should be attached,
and what the application guarantees and does not guarantee. It is deliberately
identity-provider agnostic — the integration points are the same whether the
implementation uses Entra ID (Azure AD), SAML, OIDC, or a reverse-proxy auth gate.

**No authentication has been implemented.** Three clearly marked integration points
exist in `index.html`, and nothing else. There is no stub, mock, or placeholder auth
module to remove or reconcile.

---

## 2. THE CRITICAL REQUIREMENT — read this before anything else

> **Authenticating the page does not protect the data.**

The dashboard's entire dataset lives in a static JSON file served from the same
directory as `index.html`:

```
/                          index.html
/data-manifest.json        names the current data file
/grants_data_YYYY-MM-DD.json   ~8 MB — every grant, every dollar figure, every contact
/vendor/                   third-party JavaScript
/docs/                     these documents
```

A JavaScript check inside `index.html` runs **after** the browser has already been
given the files. Any client-side gate can be bypassed by requesting the data file
directly:

```
GET https://<host>/grants_data_2026-07-01.json
```

That request returns the complete dataset with no login, no session, and no
JavaScript executed. It is equally available to search-engine crawlers.

### Required control

Authentication and authorization **must be enforced server-side, on the entire
directory**, before any file is served. Acceptable implementations include:

| Platform | Mechanism |
|---|---|
| IIS | Windows Authentication or an ASP.NET auth module with an `<authorization>` rule denying anonymous users on the whole application path |
| Reverse proxy (nginx / Apache / API gateway) | `auth_request` or equivalent, applied to `location /` — not only to `/index.html` |
| Azure App Service | App Service Authentication ("Easy Auth") with "Require authentication" and unauthenticated action = redirect |
| Static host + CDN | Signed URLs or an edge auth worker covering every path |

### Acceptance test

After implementing SSO, this must be verified explicitly:

1. Open a private/incognito window with no session.
2. Request `https://<host>/grants_data_<date>.json` directly.
3. **Expected: HTTP 401, 403, or a redirect to the identity provider.**
4. If the JSON body is returned, the deployment is not secure and must not go live.

Repeat for `/data-manifest.json` and for `/docs/`.

### Go-live gate

**The site must not be publicly reachable before the control in this section is in
place.** Until then it should be restricted by network controls (internal-only
binding, IP allow-list, or VPN). This dataset is Vermont state financial
information; the underlying grant portal it is derived from requires a login.

---

## 3. Integration point 1 — authentication gate

**Location:** `index.html`, inside the `DOMContentLoaded` handler, marked
`SSO INTEGRATION POINT 1 of 3`.

Today the handler calls `loadData()` immediately. Replace that call with an
authenticated equivalent:

```js
const user = await requireAuth();   // redirects to the IdP if no valid session
renderIdentity(user);               // integration point 2
loadData();
```

### Expected identity object

If an identity is surfaced to the page, this is the shape the dashboard is
documented against. Only `name` is used for display today.

```js
{
  id:    "string",            // stable unique identifier
  email: "user@vermont.gov",
  name:  "Display Name",
  roles: ["shso.viewer"]      // optional; see role notes below
}
```

### Role notes

The dashboard currently has **no role-based behavior** — every authenticated user
sees everything. If role separation is required later, the natural distinction is:

| Role | Intended capability |
|---|---|
| `shso.viewer` | Read the dashboard |
| `shso.editor` | Additionally set the manual SHSO Score (see §6) |

Do not build role plumbing until that requirement is real. The dashboard reads no
`roles` value today, so supplying one is harmless but has no effect.

---

## 4. Integration point 2 — signed-in identity display

**Location:** `index.html`, in the header, marked `SSO INTEGRATION POINT 2 of 3`.

An empty, hidden `<div id="hdr-user">` is reserved in the header. It occupies no
layout space until populated. Render the user's name and a sign-out control there:

```js
function renderIdentity(user) {
  const el = document.getElementById("hdr-user");
  el.textContent = user.name;          // textContent, not innerHTML
  el.style.display = "block";
}
```

Use `textContent` rather than `innerHTML` so that a display name containing markup
cannot inject HTML into the page.

---

## 5. Integration point 3 — expired session

**Location:** `index.html`, inside `fetchJSON()`, marked
`SSO INTEGRATION POINT 3 of 3`.

Once the server enforces authentication, an expired session causes the dashboard's
data requests to return 401/403, or to redirect to the identity provider's login
page. Two consequences must be handled:

1. **A 401/403** currently surfaces to the user as a generic "could not be loaded"
   error. It should instead trigger re-authentication.
2. **An IdP redirect that returns HTML** will cause `res.json()` to throw a parse
   error, producing a misleading message. Detect a non-JSON content type and treat
   it as a session expiry rather than a data error.

```js
if (res.status === 401 || res.status === 403) return signInAgain();
```

---

## 6. Known limitation that SSO changes the meaning of

The manual **SHSO Score** (1–10, entered per organization) is stored in the
browser's `localStorage`, not on a server.

Consequences once multiple people use the site:

- Each user sees only their own scores. Scores are **not shared** across the team.
- Scores are lost when browser storage is cleared, and do not follow a user to
  another device or browser.
- There is no audit trail of who set a score or when.

This was acceptable for a single-user local file. It is very likely wrong for a
shared, authenticated deployment. Resolving it requires server-side persistence
keyed to the authenticated user — which means this application would need a
backend, and that is out of scope for the current work. **This is flagged as a
decision for the project owner, not a defect to be fixed silently.**

---

## 7. Content Security Policy

The dashboard makes **zero external requests at runtime**. Fonts, `html2pdf`, and
`docx` are all served from `/vendor/`. A restrictive CSP is therefore achievable.

### Honest current state

`index.html` uses inline `<script>` and `<style>` blocks, inline `style=`
attributes, and inline `onclick=` handlers. `'unsafe-inline'` is consequently
**required today** for both scripts and styles:

```
Content-Security-Policy:
  default-src 'none';
  script-src  'self' 'unsafe-inline';
  style-src   'self' 'unsafe-inline';
  font-src    'self';
  img-src     'self' data:;
  connect-src 'self';
  form-action 'none';
  frame-ancestors 'none';
  base-uri 'none'
```

`connect-src 'self'` confines `fetch()` to this origin. `default-src 'none'` means
anything not explicitly listed is blocked.

### Removing `'unsafe-inline'`

To reach a CSP without `'unsafe-inline'`, the application would need to move its
inline script and styles into separate files under `/vendor/` or `/assets/`, and
replace inline `onclick=` handlers with `addEventListener` registrations. That is a
substantial refactor of a 3,000-line single-file application and should be
scheduled deliberately, not attempted as part of an SSO rollout.

### Additional headers

| Header | Recommended value | Reason |
|---|---|---|
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains` | Enforce HTTPS |
| `X-Content-Type-Options` | `nosniff` | Prevent MIME confusion |
| `Referrer-Policy` | `same-origin` | Keep internal URLs out of external referers |
| `X-Robots-Tag` | `noindex, nofollow` | Keep the dataset out of search indexes |
| `Cache-Control` (on `data-manifest.json`) | `no-store` | The manifest must never be cached |
| `Cache-Control` (on `grants_data_*.json`) | `private, max-age=3600` | Safe: the filename changes on every refresh |

Also disable directory listing, and confirm no `.git` directory is reachable.

---

## 8. What the dashboard does NOT need from IT

To avoid over-scoping the integration:

- **No token handling in the page.** The dashboard makes only same-origin requests
  for two static files. Cookie-based session auth at the server is sufficient. It
  does not need an access token, and should not be given one.
- **No CORS configuration.** All requests are same-origin.
- **No API keys or secrets.** The application has none and must never be given any —
  anything placed in `index.html` is public to every user.
- **No backend for the dashboard itself.** It is static files.

---

## 9. Implementation checklist

| # | Item | Owner | Blocking for go-live |
|---|---|---|---|
| 1 | Server-side auth enforced on the whole directory (§2) | IT | **Yes** |
| 2 | Acceptance test: direct JSON request returns 401/403 (§2) | IT | **Yes** |
| 3 | Directory listing disabled; `.git` unreachable | IT | **Yes** |
| 4 | HTTPS with HSTS | IT | **Yes** |
| 5 | CSP and security headers applied (§7) | IT | No |
| 6 | Auth gate wired at integration point 1 (§3) | IT | No |
| 7 | Identity rendered at integration point 2 (§4) | IT | No |
| 8 | Session-expiry handling at integration point 3 (§5) | IT | No |
| 9 | Decision on SHSO Score persistence (§6) | Project owner | No |

Items 1–4 are what prevent unauthenticated disclosure of the dataset. Items 5–8
improve the experience and hardening but do not, by themselves, protect the data.
