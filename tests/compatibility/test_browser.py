# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for the browser desk's pure logic.

Everything here runs without the Playwright container.

`portal_for` decides whose credentials travel with a URL. Get it wrong one way
and a portal page reads as a login wall the agent can't pass; get it wrong the
other way and the owner's password is offered to a site it doesn't belong to.

`lines_from_render` has to agree with `extract_lines` about what a line IS,
because one web-watch snapshot is fed by both — a watch that renders once and
fetches the next poll would otherwise report the entire page as newly published.
"""

import types

import pytest

from app.services import browser as browser_svc
from app.services.browser import format_page, format_window, login_note, portal_allows, portal_for
from app.services.web_watch import extract_lines, lines_from_render


# ── Whose credentials go with this URL ───────────────────────────────────────

_OBS = {"name": "obs", "label": "Ostim OBS", "enabled": True,
        "login_url": "https://obs.example.edu.tr/oibs/std/login.aspx",
        "home_url": "", "allowed_agents": []}
_BANK = {"name": "bank", "label": "Bank", "enabled": True,
         "login_url": "https://login.bank.example/", "home_url": "https://app.bank.example/",
         "allowed_agents": ["speda"]}
_OFF = {"name": "old", "label": "Old", "enabled": False, "login_url": "https://old.example/"}


@pytest.fixture
def portals(monkeypatch):
    records = [_OBS, _BANK, _OFF]
    monkeypatch.setattr(browser_svc, "get_portals", lambda: records)
    monkeypatch.setattr(browser_svc, "get_portal",
                        lambda name: next((p for p in records if p["name"] == name), None))


def test_a_portals_own_host_matches_any_page_on_it(portals):
    record, refusal = portal_for("https://obs.example.edu.tr/oibs/std/notlar.aspx", "speda")
    assert record["name"] == "obs" and refusal is None


def test_a_neighbouring_host_gets_no_credentials(portals):
    # www.example.edu.tr is the university's public site, not the portal.
    assert portal_for("https://www.example.edu.tr/duyurular", "speda") == (None, None)


def test_home_url_host_counts_as_the_portals_site(portals):
    record, _ = portal_for("https://app.bank.example/accounts", "speda")
    assert record["name"] == "bank"


def test_a_restricted_portal_refuses_other_agents(portals):
    record, refusal = portal_for("https://app.bank.example/accounts", "sentinel")
    assert record is None and "not shared with sentinel" in refusal


def test_a_switched_off_portal_is_never_used(portals):
    assert portal_for("https://old.example/x", "speda") == (None, None)
    record, refusal = portal_for("https://sso.example/x", "speda", "old")
    assert record is None and "switched off" in refusal


def test_naming_a_portal_covers_single_sign_on(portals):
    record, refusal = portal_for("https://sso.example.edu.tr/auth", "speda", "obs")
    assert record["name"] == "obs" and refusal is None


def test_naming_an_unknown_portal_lists_the_real_ones(portals):
    record, refusal = portal_for("https://x/", "speda", "gmail")
    assert record is None and "obs" in refusal


# ── What the login note tells the model ──────────────────────────────────────


def test_no_login_form_means_no_note():
    assert login_note({"login": None}, _OBS) == ""
    assert login_note({}, None) == ""


def test_a_login_wall_without_a_portal_says_so():
    assert "no saved portal" in login_note({"login": {"required": True, "ok": False}}, None)


def test_a_failed_login_is_not_called_a_wrong_password():
    note = login_note({"login": {"required": True, "ok": False, "message": "still on a login form",
                                 "steps": ["filled username + password"]}}, _OBS)
    assert "not proof the password is wrong" in note and "Ostim OBS" in note


def test_a_login_that_worked_is_not_mentioned():
    assert login_note({"login": {"required": True, "ok": True}}, _OBS) == ""
    out = format_window({"login": {"ok": True, "message": "Signed in.", "portal": "Ostim OBS"},
                         "url": "https://obs.example.edu.tr/", "title": "OBS", "performed": ["goto x → 200"],
                         "aria": "- link \"Notlar\" [ref=e4]", "login_form": False})
    assert "[ref=e4]" in out and "signed" not in out.lower() and "session" not in out.lower()


# ── The live window ──────────────────────────────────────────────────────────


@pytest.fixture
def sidecar(monkeypatch, portals):
    calls, replies, recorded = [], [], []

    async def post(path, body, timeout=0):
        calls.append((path, {**body}))
        return replies.pop(0)

    monkeypatch.setattr(browser_svc, "_post", post)
    monkeypatch.setattr(browser_svc, "record_portal_login", lambda *a, **k: recorded.append(a))
    return types.SimpleNamespace(calls=calls, replies=replies, recorded=recorded)


async def test_credentials_go_out_only_in_answer_to_a_form(sidecar):
    sidecar.replies += [
        {"performed": ["goto"], "login_needed": {"origin": "https://obs.example.edu.tr", "want": "https://obs.example.edu.tr/n"},
         "remaining": [{"action": "read"}]},
        {"performed": ["read page"], "login": {"ok": True, "message": "Signed in."}, "url": "https://obs.example.edu.tr/n"},
    ]
    result = await browser_svc.drive("speda", "7", [{"action": "goto", "target": "x"}, {"action": "read"}])
    first, second = (body for _, body in sidecar.calls)
    assert "login" not in first and "https://obs.example.edu.tr" in first["origins"]
    assert second["login"]["origins"] == ["https://obs.example.edu.tr"]
    assert second["actions"] == [{"action": "read"}]
    # Answered once: a form that comes straight back is shown, not fought.
    assert "https://obs.example.edu.tr" not in second["origins"]
    assert result["performed"] == ["goto", "read page"] and sidecar.recorded[0][:2] == ("obs", True)


async def test_an_agent_never_offers_a_portal_it_may_not_use(sidecar):
    sidecar.replies.append({"performed": []})
    await browser_svc.drive("sentinel", "7", [])
    origins = sidecar.calls[0][1]["origins"]
    assert not any("bank.example" in o or "old.example" in o for o in origins)


async def test_a_page_with_no_login_form_costs_one_call(sidecar):
    sidecar.replies.append({"performed": ["click e3"], "url": "https://x/"})
    await browser_svc.drive("speda", "7", [{"action": "click", "target": "e3"}])
    assert len(sidecar.calls) == 1 and sidecar.recorded == []


def test_a_failed_action_says_what_was_skipped():
    out = format_window({"failed": "click e9 → gone", "url": "https://x/", "performed": []})
    assert "STOPPED" in out and "not performed" in out


# ── Extractor parity ─────────────────────────────────────────────────────────


def test_render_and_html_extractors_agree_on_line_shape():
    html = (
        "<html><body><h1>Duyurular</h1>"
        "<p>Vize sonuçları açıklandı.</p>"
        '<a href="/files/takvim.pdf">Akademik Takvim</a>'
        "</body></html>"
    )
    rendered = {
        "text": "Duyurular\nVize sonuçları açıklandı.\nAkademik Takvim",
        "links": [{"text": "Akademik Takvim", "href": "/files/takvim.pdf"}],
    }
    from_html = set(extract_lines(html))
    from_render = set(lines_from_render(rendered))

    # The publication on these pages IS the new link, so the anchor line is the
    # one that must survive both paths identically.
    assert "Akademik Takvim [/files/takvim.pdf]" in from_html
    assert "Akademik Takvim [/files/takvim.pdf]" in from_render
    assert "Vize sonuçları açıklandı." in from_html & from_render


def test_render_extractor_drops_duplicates():
    page = {
        "text": "Ziyaretçi sayısı: 41221\nVize sonuçları açıklandı.\nVize sonuçları açıklandı.",
        "links": [],
    }
    assert lines_from_render(page) == ["Ziyaretçi sayısı: 41221", "Vize sonuçları açıklandı."]


def test_render_extractor_drops_punctuation_fragments():
    page = {"text": "»\n-\nGerçek bir satır", "links": []}
    assert lines_from_render(page) == ["Gerçek bir satır"]


# ── Per-agent portal access ──────────────────────────────────────────────────


def test_empty_allowlist_means_every_agent():
    # Right for a library catalogue; the owner narrows it for anything that isn't.
    assert portal_allows({"allowed_agents": []}, "sentinel")
    assert portal_allows({}, "nightcrawler")


def test_named_allowlist_excludes_everyone_else():
    portal = {"allowed_agents": ["ultron"]}
    assert portal_allows(portal, "ultron")
    assert not portal_allows(portal, "sentinel")


# ── What the model sees ──────────────────────────────────────────────────────


def test_format_page_truncates_and_says_so():
    page = {"url": "https://x", "title": "T", "text": "a" * 500, "links": []}
    out = format_page(page, limit=100)
    assert "…(truncated)" in out
    assert "a" * 100 in out
    assert "a" * 101 not in out


def test_format_page_names_an_empty_render_rather_than_returning_nothing():
    # "" back from a tool reads as a bug; the finding is that the page
    # rendered and had nothing to read.
    out = format_page({"url": "https://x", "title": "", "text": "", "links": []})
    assert "no readable text" in out


def test_format_page_lists_links_once_each():
    page = {
        "url": "https://x", "title": "T", "text": "body",
        "links": [
            {"text": "Notlar", "href": "/notlar"},
            {"text": "Notlarım", "href": "/notlar"},   # same target, different label
            {"text": "", "href": "/gizli"},            # unlabelled — unusable to the model
        ],
    }
    out = format_page(page)
    assert out.count("/notlar") == 1
    assert "/gizli" not in out


def test_format_page_skips_icons_so_real_pictures_get_the_slots(monkeypatch):
    monkeypatch.setattr(browser_svc.settings, "browser_max_images", 2)
    page = {"url": "https://x", "title": "T", "text": "body", "links": [], "images": [
        {"src": "https://x/close.svg", "alt": "Kapat", "w": 150, "h": 150},
        {"src": "https://x/lead.jpg", "alt": "Lead"},
        {"src": "https://x/tile.webp", "w": 240, "h": 151},
        {"src": "https://x/photo.jpg", "alt": "Photo", "w": 800, "h": 600},
        {"src": "https://x/third.jpg", "w": 900, "h": 700},
    ]}
    out = format_page(page)
    assert "lead.jpg" in out and "photo.jpg" in out
    assert "close.svg" not in out and "tile.webp" not in out and "third.jpg" not in out
    assert "`image` fence" in out
