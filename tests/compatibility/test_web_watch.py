# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Unit tests for the web watch's pure extraction/diff logic.

This decides whether a page publication reaches the owner and whether an
agentic turn is spent, so both failure directions are tested: a real
announcement must survive extraction (with its link), and a rotating clock must
not be able to fake one.
"""

import json

from app.services.web_watch import (
    _relevant,
    extract_lines,
    page_title,
)


class _Judge:
    """A stand-in model that keeps the given line indices and records what it was asked."""

    def __init__(self, reply):
        self.reply, self.asked = reply, []

    async def create_message(self, **kwargs):
        self.asked.append(json.loads(kwargs["messages"][0]["content"]))
        block = type("Block", (), {"type": "text", "text": self.reply})()
        return type("Message", (), {"content": [block]})()

CALENDAR_HTML = """
<html><head><title>Akademik Takvim</title>
<style>.x{color:red}</style><script>var t=Date.now();</script></head>
<body>
  <nav><a href="/">Ana Sayfa</a><a href="/iletisim">İletişim</a></nav>
  <div id="clock">Son güncelleme: 28.07.2026 14:33</div>
  <ul>
    <li><a href="/files/takvim-2025.pdf">2025-2026 Akademik Takvim</a></li>
  </ul>
  <footer>&copy; Üniversite &nbsp; 2026</footer>
</body></html>
"""


def test_anchor_keeps_href_so_a_published_pdf_is_reachable():
    lines = extract_lines(CALENDAR_HTML)
    assert any("2025-2026 Akademik Takvim [/files/takvim-2025.pdf]" in l for l in lines)


def test_script_and_style_are_not_treated_as_text():
    lines = extract_lines(CALENDAR_HTML)
    joined = " ".join(lines)
    assert "Date.now" not in joined
    assert "color:red" not in joined


def test_entities_are_unescaped():
    assert any("© Üniversite" in l for l in extract_lines(CALENDAR_HTML))


def test_rotating_clock_changes_the_raw_lines_so_meaning_must_decide():
    later = CALENDAR_HTML.replace("28.07.2026 14:33", "28.07.2026 15:03")
    before = set(extract_lines(CALENDAR_HTML))
    added = [l for l in extract_lines(later) if l not in before]
    assert added == ["Son güncelleme: 28.07.2026 15:03"]


def test_new_announcement_shows_up_as_an_added_line():
    published = CALENDAR_HTML.replace(
        "</ul>",
        '<li><a href="/files/vize-sonuc.pdf">Vize sınav sonuçları açıklandı</a></li></ul>',
    )
    before = set(extract_lines(CALENDAR_HTML))
    added = [l for l in extract_lines(published) if l not in before]
    assert added == ["Vize sınav sonuçları açıklandı [/files/vize-sonuc.pdf]"]


async def test_the_model_keeps_what_the_watch_is_for_and_drops_noise():
    added = ["Son güncelleme: 28.07.2026 15:03", "Final notları açıklandı [/files/final.pdf]"]
    judge = _Judge('{"keep": [1]}')
    kept = await _relevant(judge, "obs", ["sınav sonuçları"], "clocks", added)
    assert kept == ["Final notları açıklandı [/files/final.pdf]"]
    assert judge.asked[0]["look_for"] == ["sınav sonuçları"]
    assert [row["line"] for row in judge.asked[0]["added_lines"]] == added


async def test_a_watch_without_a_purpose_reports_every_added_line_without_a_model_call():
    judge = _Judge('{"keep": []}')
    assert await _relevant(judge, "page", [], "", ["a new line"]) == ["a new line"]
    assert judge.asked == []


async def test_no_answer_means_judge_again_next_poll_not_send_unfiltered():
    assert await _relevant(_Judge("not json"), "obs", ["vize"], "", ["anything"]) is None
    assert await _relevant(None, "obs", ["vize"], "", ["anything"]) is None


def test_page_title():
    assert page_title(CALENDAR_HTML) == "Akademik Takvim"
    assert page_title("<html><body>no title</body></html>") == ""


def test_javascript_rendered_page_yields_nothing_rather_than_garbage():
    spa = '<html><head><title>App</title></head><body><div id="root"></div><script>x()</script></body></html>'
    assert extract_lines(spa) == []
