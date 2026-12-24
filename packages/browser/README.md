# Browser

The Playwright sidecar: a real Chrome for each agent, and a throwaway one for public pages plain HTTP can't read. It fills in the owner's saved portal logins without a password ever becoming text a model produces. Runs in its own container, internal network only.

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

**`POST /window` is the agent's own browser.** Each agent has a Chrome profile on disk; each conversation has a window in it. Tabs stay open between calls, so a call acts on the page exactly as the last one left it. A link that opens a new tab moves the window there. The response is the page as it now is.

**`POST /browse` reads one page.** Open, read, close. A portal's page opens in the agent's profile; any other page gets a context with no cookies.

There is no signed-in state to check, report or manage. After each action the service looks for a **visible** password field. If one is there, on an origin the caller holds a login for, the call stops with `login_needed` and the actions it had left; the caller answers with the credentials and those actions, and the work continues. Anything else just carries on.

Waiting matters as much: a page counts as landed when the network is quiet and the URL has held still, so a "redirecting…" interstitial is never read as the destination.

Limits: 3 profiles running at once, 6 windows each, windows closed after 45 idle minutes. A closed window reopens at the address it was on. Captured files wait 3 hours.

---

## Endpoints

| Method & path | Does |
|---|---|
| `GET /health` | Liveness. Unauthenticated. |
| `POST /window` | Act in a conversation's window and return the page. |
| `POST /browse` | Read one page in a tab of its own. |
| `POST /login` | The Settings "Test" button: try a login in a throwaway browser. |
| `POST /forget` | Clear origins from every profile: cookies, storage, open tabs. |
| `GET /artifact` | Fetch a captured download or screenshot by token. |

---

## Element refs

Pages come back as Playwright's AI-mode ARIA snapshot: `- link "Not Listesi" [ref=f2e7]`. An action targets `f2e7` directly, resolved against the tree the model was shown. A ref that has left the page is refused rather than matched to whatever took its number. Ordinary Playwright selectors work too.

---

## What a response carries

URL, title, readable text, links and images, read from every frame (WebForms portals put their content one iframe down), plus `login_form` (whether a visible password field is on screen), the `login` outcome, the steps performed, the step that failed, open tabs, console errors, dialogs, and captured downloads.

Images: the page's own share image (`og:image`) first, then content images largest first, above `MIN_IMAGE_PX`. `data:` URIs are skipped.

A URL that answers with a file (a PDF, a transcript) is captured as a download instead of failing with "Download is starting".

---

## Login

Detection is a fact, not a reading of the page: a visible password field after the page has settled. Hidden login forms that some signed-in pages keep in the DOM don't count.

Filling is structural rather than based on names: the username is the last visible text-like input before the password field. Submitting tries, in order: the portal's configured submit selector; a model reading every clickable's label (when a key is set); the password form's own submit button; submitting the form directly; Enter. The verdict is whether a visible password field is still there once the page settles again, plus the portal's optional success selector or URL fragment.

Credentials arrive in the call that answers a form, are never logged, echoed, or written to disk, and are typed only if the document holding the form is on one of the portal's own origins (its login page's or home page's). After a failure the password field is cleared and that portal is left alone for 10 minutes, so a wrong password can't lock the account.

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

Built on the official Playwright Python image, pinned to a specific version. Installs Tesseract for OCR. Runs as a non-root user. Exposed only on the internal Docker network, never a published host port, per the CVE-2025-9611 rule that applies to every Playwright surface in this repo. Its state volume holds the agents' Chrome profiles, so cookies live there: treat it as sensitive.

---

## Local development

```bash
python server.py
```

Environment: `BROWSER_STATE_DIR` (artifact directory), `BROWSER_TOKEN`, optionally `OPENAI_API_KEY` and `BROWSER_PORT`.
