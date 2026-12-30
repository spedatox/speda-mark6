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
