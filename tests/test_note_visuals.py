import json
import math
import shutil
import subprocess
import xml.etree.ElementTree as ET

import pytest

from app.services.note_visuals import VisualError, _formula, chart_svg, explorer_html, extract


def chart(**changes):
    return {"type": "bar", "title": "T", "caption": "C", "x": ["a", "b"],
            "series": [{"name": "s", "values": [1, 2]}], **changes}


@pytest.mark.parametrize("kind,values", [
    ("line", [[1, 2], [2, 1]]), ("bar", [[-5, 5]]), ("bar", [[0, 0]]), ("stacked", [[1, 0], [0, 0], [3, 4]]),
    ("flow", [[96149, -104500]]), ("line", [[7, 7]]), ("line", [[-3, -1]])])
def test_every_chart_form_is_valid_svg_inside_its_canvas(kind, values):
    svg = chart_svg(chart(type=kind, series=[{"name": f"s{i}", "values": v} for i, v in enumerate(values)],
                          reference={"label": "Limit", "value": 1}))
    root = ET.fromstring(svg)
    for item in root.iter("{http://www.w3.org/2000/svg}text"):
        assert 0 <= float(item.get("x")) <= 860 and 0 <= float(item.get("y")) <= 440


def test_text_is_escaped_everywhere():
    evil = "<script>alert(1)</script>"
    svg = chart_svg(chart(title=evil, x=[evil, "b"], series=[{"name": evil, "values": [1, 2]}, {"name": "b", "values": [1, 2]}]))
    ET.fromstring(svg)
    assert "<script" not in svg
    page = explorer_html({"title": evil, "inputs": [{"id": "a", "label": evil, "min": 0, "max": 2, "step": 1, "value": 1}],
                          "outputs": [{"id": "b", "label": evil, "formula": "a+1"}]})
    assert page.count("<script>") == 1 and "alert(1)</script>" not in page


@pytest.mark.parametrize("change", [
    {"type": "pie"}, {"x": ["a"]}, {"series": []}, {"series": [{"name": "s", "values": [1]}]}, {"title": ""},
    {"series": [{"name": "s", "values": [1, float("nan")]}]}, {"series": [{"name": "s", "values": [1, "2"]}]},
    {"type": "stacked", "series": [{"name": "s", "values": [1, -2]}]}])
def test_bad_charts_are_refused(change):
    with pytest.raises(VisualError):
        chart_svg(chart(**change))


@pytest.mark.parametrize("formula", ["__import__('os')", "a.real", "a[0]", "lambda: 1", "b", "'x'", "a and 1", "min(a)", "a if a else 1", "("])
def test_formulas_outside_the_whitelist_are_refused(formula):
    with pytest.raises(VisualError):
        _formula(formula, ["a"])


def test_an_explorer_that_breaks_at_a_slider_end_is_refused():
    spec = {"title": "t", "inputs": [{"id": "a", "label": "a", "min": 0, "max": 2, "step": 1, "value": 1}],
            "outputs": [{"id": "b", "label": "b", "formula": "1/a"}]}
    with pytest.raises(VisualError, match="cannot be computed"):
        explorer_html(spec)


@pytest.mark.skipif(not shutil.which("node"), reason="node is not installed")
def test_browser_and_python_formulas_agree():
    cases = ["-a**2+3*a", "round(a/3)", "round(2.5)", "max(a,4,b)", "a if a >= b else b", "sqrt(a)+log(b)-exp(0)", "4500*(1-(1+b/200)**-10)/(b/200)"]
    values = {"a": 7.5, "b": 10}
    made = [_formula(c, ["a", "b"]) for c in cases]
    page = explorer_html({"title": "t", "inputs": [{"id": "a", "label": "a", "min": 0, "max": 2, "step": 1, "value": 1}],
                          "outputs": [{"id": "b", "label": "b", "formula": "a"}]})
    rounding = page[page.index("rnd=") + 4:page.index(";\nconst fmt")]
    script = f"const rnd={rounding},v={json.dumps(values)};console.log(JSON.stringify([{','.join(js for js, _ in made)}]))"
    browser = json.loads(subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True).stdout)
    assert all(math.isclose(x, run(values), rel_tol=1e-12) for x, (_, run) in zip(browser, made))


def test_markers_stand_alone_and_other_fences_are_untouched():
    block = "```chart\n" + json.dumps(chart()) + "\n```"
    body, visuals = extract(f"Text\n{block}\nMore\n\n```mermaid\ngraph TD\n```")
    assert body == f"Text\n\n{visuals[0].token}\n\nMore\n\n```mermaid\ngraph TD\n```"


def test_equations_and_diagrams_are_rewritten_the_way_notion_draws_them():
    from app.services.note_visuals import tidy
    assert tidy("a\n\n$$z = 1$$\n\nb") == "a\n\n$$\nz = 1\n$$\n\nb"
    assert tidy("$$\nz = 1\n$$") == "$$\nz = 1\n$$"
    assert tidy("<mermaid>\ngraph TD\nA --> B\n</mermaid>") == "```mermaid\ngraph TD\nA --> B\n```"
    assert tidy("```text\n$$x$$\n```") == "```text\n$$x$$\n```"


def test_a_toggle_that_hides_nothing_is_refused():
    from app.services.note_visuals import tidy
    for body in ("<toggle heading=\"h3\">\nAnswer 1\n</toggle>\n\nz = 1.80", "<toggle>\nz = 1.33\n</toggle>"):
        with pytest.raises(VisualError, match="hides nothing"):
            tidy(body)
    good = "<toggle>\nAnswer 1\n\nz = 1.80\n</toggle>"
    nested = "<toggle>\nAll\n\n<toggle>\nOne\n\nx\n</toggle>\n</toggle>"
    assert tidy(good) == good and tidy(nested) == nested


def test_slide_text_says_what_it_leaves_out():
    from app.skills.read_chat_attachment import read_document_text
    text = "## Slide 1\n[picture]\nHello"
    assert "slides=true" in read_document_text(text, len(text), None, 0)["not_in_this_text"]
    assert "not_in_this_text" not in read_document_text("Hello", 5, None, 0)


def test_a_mindmap_that_would_not_parse_is_refused():
    from app.services.note_visuals import tidy
    for line in ("Dependent (paired) samples", "df = (r-1)(c-1)"):
        with pytest.raises(VisualError, match="brackets"):
            tidy(f"```mermaid\nmindmap\n  root((Topic))\n    {line}\n```")
    good = '```mermaid\nmindmap\n  root((Topic))\n    Paired samples\n    a["Text (with) brackets"]\n```'
    assert tidy(good) == good
