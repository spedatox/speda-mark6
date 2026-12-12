# Browser

The Playwright sidecar. Renders pages the backend's plain HTTP fetch can't, and signs into the owner's saved portals without a password ever becoming text a model produces. Runs in its own container, internal network only.

---

## Contents

- [How a call works](#how-a-call-works)
- [Endpoints](#endpoints)
- [Element refs](#element-refs)
- [What a response carries](#what-a-response-carries)
- [Login](#login)
- [CAPTCHA handling](#captcha-handling)
- [Authentication](#authentication)
- [Container](#container)
- [Local development](#local-development)

---

## How a call works

Stateless. Every call:

1. opens a fresh browser context (no cookies, no stored session);
2. goes to the URL and waits until the page has actually landed: network quiet, and the URL holding still, so a "redirecting…" interstitial is never read as the destination;
3. if a **visible** password field is on the page and the call carried the portal's credentials, signs in, then returns to the requested URL if the portal dropped it somewhere else;
4. runs the steps, if any;
5. reads the page, and closes the context.

Nothing survives the call except captured files (downloads, screenshots), which wait in the artifact directory for Igor to pull them (3-hour TTL). A flow across several pages is one call carrying the whole path; going one step further means sending the same path plus the next step.

---

## Endpoints

| Method & path | Does |
|---|---|
| `GET /health` | Liveness. Unauthenticated. |
| `POST /browse` | The one verb: open, sign in if needed, run steps, read, close. |
| `POST /login` | The Settings "Test" button: open the login URL fresh and sign in. Nothing is kept. |
| `GET /artifact` | Fetch a captured download or screenshot by token. |

---

## Element refs

With `aria: true`, and on every call that has steps, the response carries Playwright's AI-mode ARIA snapshot: `- link "Not Listesi" [ref=f2e7]`. A step can target `f2e7` directly. The sidecar re-takes the snapshot at that point of the replay and resolves the ref, so the model never writes a selector. Replaying the same path from the same URL produces the same refs. Ordinary Playwright selectors still work too.

---

## What a response carries

URL, title, readable text, links and images, read from every frame (WebForms portals put their content one iframe down), plus `login_form` (whether a visible password field is on screen), the `login` outcome, the steps performed, the step that failed, open tabs, console errors, dialogs, and captured downloads.

Images: the page's own share image (`og:image`) first, then content images largest first, above `MIN_IMAGE_PX`. `data:` URIs are skipped.

A URL that answers with a file (a PDF, a transcript) is captured as a download instead of failing with "Download is starting".

---

## Login

Detection is a fact, not a reading of the page: a visible password field after the page has settled. Hidden login forms that some signed-in pages keep in the DOM don't count.

Filling is structural rather than based on names: the username is the last visible text-like input before the password field. Submitting tries, in order: the portal's configured submit selector; a model reading every clickable's label (when a key is set); the password form's own submit button; submitting the form directly; Enter. The verdict is whether a visible password field is still there once the page settles again, plus the portal's optional success selector or URL fragment.

Credentials arrive in the call that needs them and are never logged, echoed, or written to disk. Igor only sends them for a URL on the portal's own host.

---

## CAPTCHA handling

Triggered during login when a captcha image and its input field are both found.

1. **Vision solving** (primary): sends the cropped image to a vision-capable model. Needs `OPENAI_API_KEY`.
2. **Arithmetic OCR** (fallback): local Tesseract, for the simple `N op M` captchas common on smaller portals.

If both fail, the login proceeds and the step log says the captcha was unreadable.

---

## Authentication

A shared token (`X-Browser-Token`) is checked on every endpoint except `/health`.

---

## Container

Built on the official Playwright Python image, pinned to a specific version. Installs Tesseract for OCR. Runs as a non-root user. Exposed only on the internal Docker network, never a published host port, per the CVE-2025-9611 rule that applies to every Playwright surface in this repo. On startup it deletes the `profiles/` cookie jars left by the old stateful design.

---

## Local development

```bash
python server.py
```

Environment: `BROWSER_STATE_DIR` (artifact directory), `BROWSER_TOKEN`, optionally `OPENAI_API_KEY` and `BROWSER_PORT`.
