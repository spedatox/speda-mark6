"""Charts and interactive tools for Notion notes, drawn by code from a small data block.

An agent writes a fenced ``chart`` or ``explore`` block holding JSON where the visual belongs.
This module validates it and renders an SVG or a self-contained HTML page. The agent never
writes markup or script, and every piece of its text is escaped.
"""
import ast
import json
import math
import operator
import re
import uuid
from dataclasses import dataclass
from html import escape

MAX_VISUALS = 15
# Validated order (adjacent pairs, light surface); never cycled, so four series at most.
SERIES = ("#257de0", "#f47230", "#00b894", "#f2a600")
INK, MUTED, GRID, SURFACE = "#191919", "#666666", "#e6e6e6", "#ffffff"
WIDTH, HEIGHT = 860, 440
_FENCE = re.compile(r"^[ \t]*```(chart|explore)[ \t]*\n(.*?)\n[ \t]*```[ \t]*$", re.S | re.M)


class VisualError(ValueError):
    pass


@dataclass
class Visual:
    token: str
    kind: str      # Notion block type: image or embed
    name: str
    mime: str
    data: bytes
    caption: str


_ANY_FENCE = re.compile(r"(^[ \t]*(`{3,})[^\n]*\n.*?^[ \t]*\2`*[ \t]*$)", re.S | re.M)
_MERMAID_TAG = re.compile(r"^[ \t]*<mermaid>[ \t]*\n?(.*?)\n?[ \t]*</mermaid>[ \t]*$", re.S | re.M)
_INLINE_BLOCK_EQUATION = re.compile(r"^[ \t]*\$\$[ \t]*(\S[^\n]*?)[ \t]*\$\$[ \t]*$", re.M)
# A bracket in the middle of mindmap text starts a node shape, so the diagram does not parse.
_MINDMAP_BRACKETS = re.compile(r"^[ \t]+[^\s\"(\[{][^\"(\[{\n]*[(\[{][^\"\n]*[)\]}][ \t]*[^\s)\]}][^\n]*$", re.M)
_TOGGLE = re.compile(r"<toggle\b[^>]*>((?:(?!<toggle\b).)*?)</toggle>", re.S)


def tidy(body):
    """Write equations and diagrams the one way Notion draws them, and refuse a toggle that hides nothing."""
    body = _MERMAID_TAG.sub(lambda m: f"```mermaid\n{m[1].strip()}\n```", body)
    parts, at = [], 0
    for fence in _ANY_FENCE.finditer(body):
        broken = re.match(r"[ \t]*```mermaid\s+mindmap\b", fence[0]) and _MINDMAP_BRACKETS.search(fence[0])
        if broken:
            raise VisualError(f"The mindmap line '{broken[0].strip()[:60]}' has brackets inside its text, which breaks the "
                              "whole diagram. Reword it without ( ) [ ] { }")
        parts += [_INLINE_BLOCK_EQUATION.sub(lambda m: f"$$\n{m[1]}\n$$", body[at:fence.start()]), fence[0]]
        at = fence.end()
    parts.append(_INLINE_BLOCK_EQUATION.sub(lambda m: f"$$\n{m[1]}\n$$", body[at:]))
    for toggle in _TOGGLE.finditer("".join(part for i, part in enumerate(parts) if i % 2 == 0)):
        title, _, hidden = toggle[1].strip().partition("\n\n")
        if not hidden.strip():
            raise VisualError(f"The toggle '{' '.join(title.split())[:60]}' hides nothing: its first paragraph is the "
                              "visible title. Put the title, a blank line and then the hidden text before </toggle>")
    return "".join(parts)


def extract(body):
    """Replace every visual block in a body with a marker paragraph; returns (body, visuals)."""
    visuals, run = [], uuid.uuid4().hex[:10]

    def swap(match):
        number = len(visuals) + 1
        if number > MAX_VISUALS:
            raise VisualError(f"At most {MAX_VISUALS} visuals fit in one write; append the rest in another call.")
        try:
            spec = json.loads(match[2])
            if not isinstance(spec, dict):
                raise VisualError("the block must hold one JSON object")
            caption = _text(spec, "caption", 300)
            if match[1] == "chart":
                made = ("image", f"chart-{number}.svg", "image/svg+xml", chart_svg(spec))
            else:
                made = ("embed", f"explore-{number}.html", "text/html", explorer_html(spec))
        except (VisualError, json.JSONDecodeError) as error:
            raise VisualError(f"Visual {number} ({match[1]}): {error}") from None
        token = f"VISUAL-{run}-{number}"
        visuals.append(Visual(token, made[0], made[1], made[2], made[3].encode(), caption))
        before, after = body[:match.start()].rstrip(" \t"), body[match.end():].lstrip(" \t")
        # The marker must be a paragraph of its own.
        lead = "" if not before or before.endswith("\n\n") else "\n"
        tail = "" if not after or after.startswith("\n\n") or after.startswith("\n</") else "\n"
        return f"{lead}{token}{tail}"

    return _FENCE.sub(swap, body), visuals


def _text(spec, key, limit, required=True):
    value = spec.get(key)
    if not required and (value is None or value == ""):
        return ""
    if not isinstance(value, str) or not value.strip() or len(value) > limit:
        raise VisualError(f"'{key}' must be text of 1 to {limit} characters")
    return value.strip()


def _number(value, what):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or abs(value) > 1e15:
        raise VisualError(f"{what} must be a plain number")
    return float(value)


# --- charts ------------------------------------------------------------------

def _ticks(low, high):
    span = (high - low) or abs(high) or 1
    raw = span / 5
    power = 10 ** math.floor(math.log10(raw))
    step = next(m * power for m in (1, 2, 2.5, 5, 10) if m * power >= raw)
    first, last = math.floor(low / step + 1e-9), math.ceil(high / step - 1e-9)
    return [i * step for i in range(first, max(last, first + 1) + 1)]


def _show(value):
    text = f"{value:,.2f}" if abs(value - round(value)) > 1e-9 else f"{round(value):,}"
    return text.rstrip("0").rstrip(".") if "." in text else text


def _wide(text, size):
    return len(text) * size * 0.56


def _wrap(text, width, size, lines=3):
    out = [""]
    for word in text.split():
        if out[-1] and _wide(f"{out[-1]} {word}", size) > width:
            out.append(word)
        else:
            out[-1] = f"{out[-1]} {word}".strip()
    return out[:lines]


def _label(x, y, text, size=13, fill=INK, anchor="start", weight=400):
    return (f'<text x="{x:.1f}" y="{y:.1f}" font-size="{size}" fill="{fill}" text-anchor="{anchor}" '
            f'font-weight="{weight}">{escape(text)}</text>')


def _bar(x, y0, y1, width, fill, rounded=True):
    """A column from the baseline y0 to y1, rounded only at its data end."""
    r = min(4, width / 2, abs(y0 - y1)) if rounded else 0
    sign = 1 if y1 < y0 else -1
    return (f'<path fill="{fill}" d="M{x:.1f} {y0:.1f}V{y1 + sign * r:.1f}Q{x:.1f} {y1:.1f} {x + r:.1f} {y1:.1f}'
            f'H{x + width - r:.1f}Q{x + width:.1f} {y1:.1f} {x + width:.1f} {y1 + sign * r:.1f}V{y0:.1f}Z"/>')


def chart_svg(spec):
    kind = spec.get("type")
    if kind not in ("line", "bar", "stacked", "flow"):
        raise VisualError("'type' must be line, bar, stacked or flow")
    title, unit = _text(spec, "title", 90), _text(spec, "y_label", 60, required=False)
    names, series = spec.get("x"), spec.get("series")
    most = 400 if kind == "line" else 24
    if not isinstance(names, list) or not 2 <= len(names) <= most:
        raise VisualError(f"'x' must list 2 to {most} labels")
    names = [str(n)[:40] for n in names]
    if not isinstance(series, list) or not 1 <= len(series) <= (1 if kind == "flow" else len(SERIES)):
        raise VisualError("'series' must list 1 to 4 series (exactly 1 for flow)")
    data = []
    for item in series:
        if not isinstance(item, dict) or not isinstance(item.get("values"), list) or len(item["values"]) != len(names):
            raise VisualError(f"every series needs 'name' and 'values' with one number per x label ({len(names)})")
        data.append((_text(item, "name", 40), [_number(v, "every value") for v in item["values"]]))
    if kind == "stacked" and any(v < 0 for _, values in data for v in values):
        raise VisualError("stacked values cannot be negative; use bar")
    marker = spec.get("reference")
    if marker is not None:
        if not isinstance(marker, dict):
            raise VisualError("'reference' needs label and value")
        marker = (_text(marker, "label", 40), _number(marker.get("value"), "reference value"))

    count = len(names)
    tops = [sum(v[i] for _, v in data) for i in range(count)] if kind == "stacked" else [v for _, vs in data for v in vs]
    low, high = min(tops), max(tops)
    if marker:
        low, high = min(low, marker[1]), max(high, marker[1])
    if kind != "line" or (low >= 0 and low < high * 0.5):
        low, high = min(low, 0), max(high, 0)
    ticks = _ticks(low, high)
    low, high = ticks[0], ticks[-1]
    legend = len(data) > 1
    left = 24 + max(_wide(_show(t), 12) for t in ticks) + 10
    right = WIDTH - (110 if kind == "line" else 28)
    top, bottom = 62 + (20 if unit else 0) + (26 if legend else 0) + (0 if kind == "line" else 12), HEIGHT - 74
    slot = (right - left) / (max(count - 1, 1) if kind == "line" else count)

    def y(value):
        return bottom - (value - low) / (high - low) * (bottom - top)

    out = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {WIDTH} {HEIGHT}" width="{WIDTH}" height="{HEIGHT}" '
           f'font-family="Inter, Segoe UI, Helvetica, Arial, sans-serif" role="img"><title>{escape(title)}</title>',
           f'<rect width="{WIDTH}" height="{HEIGHT}" rx="10" fill="{SURFACE}"/>',
           _label(24, 34, title, 18 if _wide(title, 18) < WIDTH - 48 else 14, weight=600)]
    if unit:
        out.append(_label(24, 54, unit, 12, MUTED))
    if legend:
        x, key = 24, 62 + (20 if unit else 0)
        for (name, _), color in zip(data, SERIES):
            out += [f'<rect x="{x:.1f}" y="{key - 10}" width="12" height="12" rx="3" fill="{color}"/>', _label(x + 18, key, name)]
            x += 40 + _wide(name, 13)
    for tick in ticks:
        out += [f'<line x1="{left:.1f}" x2="{right:.1f}" y1="{y(tick):.1f}" y2="{y(tick):.1f}" stroke="{GRID}"/>',
                _label(left - 10, y(tick) + 4, _show(tick), 12, MUTED, "end")]

    if kind == "line":
        ends = []
        for (name, values), color in zip(data, SERIES):
            points = " ".join(f"{left + i * slot:.1f},{y(v):.1f}" for i, v in enumerate(values))
            out.append(f'<polyline points="{points}" fill="none" stroke="{color}" stroke-width="2.5" '
                       f'stroke-linejoin="round" stroke-linecap="round"/>')
            if count <= 14:
                out += [f'<circle cx="{left + i * slot:.1f}" cy="{y(v):.1f}" r="4" fill="{color}" stroke="{SURFACE}" '
                        f'stroke-width="2"/>' for i, v in enumerate(values)]
            ends.append((y(values[-1]), values[-1]))
        placed = []
        for at, value in ends:
            if all(abs(at - other) >= 16 for other in placed):  # colliding ends: the legend carries them
                placed.append(at)
                out.append(_label(right + 12, at + 4, _show(value), 13, weight=600))
    else:
        group = 1 if kind in ("stacked", "flow") else len(data)
        width = min(44 if group == 1 else 28, (slot * 0.72 - 2 * (group - 1)) / group)
        for i in range(count):
            center = left + slot * (i + 0.5)
            if kind == "stacked":
                base = 0.0
                for index, (_, values) in enumerate(data):
                    if values[i]:
                        gap = 2 if base else 0
                        last = not any(v[i] for _, v in data[index + 1:])
                        if y(base) - gap > y(base + values[i]):
                            out.append(_bar(center - width / 2, y(base) - gap, y(base + values[i]), width, SERIES[index], last))
                    base += values[i]
                shown = [(center, base)]
            else:
                start = center - (group * width + 2 * (group - 1)) / 2
                shown = []
                for index, (_, values) in enumerate(data):
                    x = start + index * (width + 2)
                    color = SERIES[1] if kind == "flow" and values[i] < 0 else SERIES[index]
                    if values[i]:
                        out.append(_bar(x, y(0), y(values[i]), width, color))
                    shown.append((x + width / 2, values[i]))
            room = slot if group == 1 else width + 2
            for x, value in shown:
                if _wide(_show(value), 12) <= room + 6:
                    out.append(_label(x, y(value) + (-7 if value >= 0 else 16), _show(value), 12, anchor="middle", weight=600))
        out.append(f'<line x1="{left:.1f}" x2="{right:.1f}" y1="{y(0):.1f}" y2="{y(0):.1f}" stroke="{MUTED}"/>')
    if marker:
        at = y(marker[1])
        out += [f'<line x1="{left:.1f}" x2="{right:.1f}" y1="{at:.1f}" y2="{at:.1f}" stroke="{MUTED}" stroke-width="1.5" '
                f'stroke-dasharray="6 4"/>',
                f'<text x="{left + 6:.1f}" y="{at - 7:.1f}" font-size="12" fill="{INK}" stroke="{SURFACE}" stroke-width="4" '
                f'paint-order="stroke">{escape(marker[0])}: {_show(marker[1])}</text>']

    longest = max(_wide(n, 12) for n in names)
    every = max(1, math.ceil((min(longest, 90) + 12) / slot)) if kind == "line" else 1
    for i in range(0, count, every):
        x = left + (i * slot if kind == "line" else slot * (i + 0.5))
        size = 12 if kind == "line" or slot >= 48 else 10
        for row, line in enumerate(_wrap(names[i], max(slot * every - 6, 24), size)):
            out.append(_label(x, bottom + 20 + row * 14, line, size, MUTED, "middle"))
    out += [_label(WIDTH - 24, HEIGHT - 12, "U.L.T.R.O.N.", 10, MUTED, "end"), "</svg>"]
    return "".join(out)


# --- interactive tools -------------------------------------------------------

_BINARY = {ast.Add: ("+", operator.add), ast.Sub: ("-", operator.sub), ast.Mult: ("*", operator.mul),
           ast.Div: ("/", operator.truediv), ast.Pow: ("**", operator.pow)}
_COMPARE = {ast.Lt: ("<", operator.lt), ast.LtE: ("<=", operator.le), ast.Gt: (">", operator.gt), ast.GtE: (">=", operator.ge)}
_CALLS = {"min": ("Math.min", min), "max": ("Math.max", max), "abs": ("Math.abs", abs), "sqrt": ("Math.sqrt", math.sqrt),
          "log": ("Math.log", math.log), "exp": ("Math.exp", math.exp), "round": ("rnd", round)}


def _formula(source, known):
    """Compile an arithmetic formula to (JavaScript, Python function) over a whitelist of syntax."""
    try:
        tree = ast.parse(source, mode="eval").body
    except (SyntaxError, ValueError, RecursionError, MemoryError):
        raise VisualError(f"formula '{source}' is not valid arithmetic") from None

    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) in (int, float):
            value = float(node.value)
            return repr(value), lambda v: value
        if isinstance(node, ast.Name) and node.id in known:
            name = node.id
            return f"v.{name}", lambda v: v[name]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            js, run = walk(node.operand)
            return f"(-{js})", lambda v: -run(v)
        if isinstance(node, ast.BinOp) and type(node.op) in _BINARY:
            sign, act = _BINARY[type(node.op)]
            (a, left), (b, right) = walk(node.left), walk(node.right)
            js = f"Math.pow({a},{b})" if sign == "**" else f"({a}{sign}{b})"
            return js, lambda v: act(left(v), right(v))
        if isinstance(node, ast.IfExp) and isinstance(node.test, ast.Compare) and len(node.test.ops) == 1 \
                and type(node.test.ops[0]) in _COMPARE:
            sign, act = _COMPARE[type(node.test.ops[0])]
            (a, left), (b, right) = walk(node.test.left), walk(node.test.comparators[0])
            (yes, then), (no, other) = walk(node.body), walk(node.orelse)
            return f"({a}{sign}{b}?{yes}:{no})", lambda v: then(v) if act(left(v), right(v)) else other(v)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id in _CALLS \
                and not node.keywords and 1 <= len(node.args) <= 4:
            name, act = _CALLS[node.func.id]
            parts = [walk(a) for a in node.args]
            if (node.func.id in ("min", "max")) != (len(parts) > 1):
                raise VisualError(f"{node.func.id} has the wrong number of values")
            return f"{name}({','.join(js for js, _ in parts)})", lambda v: act(*(run(v) for _, run in parts))
        raise VisualError(f"formula '{source}' may use only + - * / **, 'a if x > y else b', "
                          f"{', '.join(_CALLS)} and these names: {', '.join(known)}")

    return walk(tree)


def explorer_html(spec):
    title = _text(spec, "title", 90)
    inputs, outputs = spec.get("inputs"), spec.get("outputs")
    if not isinstance(inputs, list) or not 1 <= len(inputs) <= 5 or not all(isinstance(i, dict) for i in inputs):
        raise VisualError("'inputs' must list 1 to 5 sliders")
    if not isinstance(outputs, list) or not 1 <= len(outputs) <= 6 or not all(isinstance(o, dict) for o in outputs):
        raise VisualError("'outputs' must list 1 to 6 results")
    known, sliders, start = [], [], {}

    def name(item):
        value = item.get("id")
        if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,19}", value) or value in known or value in _CALLS \
                or value in ("if", "else", "and", "or", "not", "in", "is", "for"):
            raise VisualError(f"id '{value}' must be a unique lowercase name")
        return value

    for item in inputs:
        key = name(item)
        low, high, step, value = (_number(item.get(k), f"{key} {k}") for k in ("min", "max", "step", "value"))
        if not (low < high and 0 < step <= high - low and low <= value <= high):
            raise VisualError(f"{key} needs min < max, a step that fits, and a value between them")
        known.append(key)
        start[key] = value
        sliders.append({"id": key, "label": _text(item, "label", 60), "unit": _text(item, "unit", 12, required=False),
                        "min": low, "max": high, "step": step, "value": value})
    results, code, runs = [], [], []
    for item in outputs:
        key = name(item)
        js, run = _formula(_text(item, "formula", 400), known)
        known.append(key)
        runs.append((key, run))
        code.append(f"v.{key}={js};")
        results.append({"id": key, "label": _text(item, "label", 60), "unit": _text(item, "unit", 12, required=False)})

    def compute(values):
        values = dict(values)
        for key, run in runs:
            try:
                values[key] = float(run(values))
            except (ArithmeticError, ValueError, TypeError):
                raise VisualError(f"output {key} cannot be computed at {values}") from None
            if not math.isfinite(values[key]):
                raise VisualError(f"output {key} is not finite")
        return values

    compute(start)
    for item in sliders:
        for edge in ("min", "max"):
            compute({**start, item["id"]: item[edge]})
    plot = spec.get("plot")
    if plot is not None and (not isinstance(plot, dict) or plot.get("input") not in start
                             or plot.get("output") not in {r["id"] for r in results}):
        raise VisualError("'plot' needs an input id and an output id")
    data = json.dumps({"inputs": sliders, "outputs": results,
                       "plot": {"input": plot["input"], "output": plot["output"]} if plot else None}).replace("<", "\\u003c")
    return _PAGE.replace("@TITLE@", escape(title)).replace("@CODE@", "".join(code)).replace("@DATA@", data)


_PAGE = """<!doctype html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>@TITLE@</title><style>
:root{color-scheme:light dark;--bg:#fff;--ink:#191919;--mute:#666;--line:#e6e6e6;--card:#f5f7fa;--hue:#257de0}
@media(prefers-color-scheme:dark){:root{--bg:#191919;--ink:#efefef;--mute:#9c9c9c;--line:#333;--card:#242424;--hue:#338ced}}
*{box-sizing:border-box}body{margin:0;padding:18px;background:var(--bg);color:var(--ink);font:15px/1.4 Inter,"Segoe UI",Arial,sans-serif}
h1{font-size:18px;margin:0 0 14px}label{display:block;margin:0 0 12px}label span{display:flex;justify-content:space-between}
input{width:100%;accent-color:var(--hue)}b{font-variant-numeric:tabular-nums}
#out{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin:6px 0 14px}
#out div{background:var(--card);border-radius:8px;padding:10px 12px}#out small{display:block;color:var(--mute)}#out b{font-size:20px}
svg{width:100%;height:auto;display:block}svg text{fill:var(--mute);font-size:12px}footer{color:var(--mute);font-size:11px;text-align:right}
</style></head><body><h1>@TITLE@</h1><div id="in"></div><div id="out" aria-live="polite"></div><div id="plot"></div><footer>U.L.T.R.O.N.</footer>
<script>
const D=@DATA@,rnd=x=>{const f=Math.floor(x),d=x-f;return d===.5?(f%2?f+1:f):Math.round(x)};
const fmt=x=>Number.isFinite(x)?x.toLocaleString("en-US",{maximumFractionDigits:2}):"–";
const solve=s=>{const v={...s};@CODE@return v},$=(t,p,s)=>{const e=document.createElement(t);if(s!=null)e.textContent=s;p.append(e);return e};
const state={},show=(x,u)=>fmt(x)+(u?(u==="%"?"%":" "+u):"");
for(const i of D.inputs){state[i.id]=i.value;const l=$("label",document.getElementById("in")),s=$("span",l);$("i",s,i.label).style.fontStyle="normal";
const b=$("b",s),r=$("input",l);Object.assign(r,{type:"range",min:i.min,max:i.max,step:i.step});r.value=i.value;
r.oninput=()=>{state[i.id]=+r.value;b.textContent=show(+r.value,i.unit);draw()};b.textContent=show(i.value,i.unit)}
const cells=D.outputs.map(o=>{const c=$("div",document.getElementById("out"));$("small",c,o.label);return $("b",c)});
function draw(){const v=solve(state);D.outputs.forEach((o,n)=>cells[n].textContent=show(v[o.id],o.unit));if(!D.plot)return;
const i=D.inputs.find(x=>x.id===D.plot.input),o=D.outputs.find(x=>x.id===D.plot.output),p=[];
for(let n=0;n<=80;n++){const x=i.min+(i.max-i.min)*n/80,y=solve({...state,[i.id]:x})[o.id];if(Number.isFinite(y))p.push([x,y])}
let lo=Math.min(...p.map(q=>q[1]),v[o.id]),hi=Math.max(...p.map(q=>q[1]),v[o.id]);if(hi===lo){hi+=1;lo-=1}
const raw=(hi-lo)/4,pw=10**Math.floor(Math.log10(raw)),st=[1,2,2.5,5,10].map(m=>m*pw).find(s=>s>=raw*.999);lo=Math.floor(lo/st+1e-9)*st;hi=Math.ceil(hi/st-1e-9)*st;
const X=x=>90+(x-i.min)/(i.max-i.min)*580,Y=y=>210-(y-lo)/(hi-lo)*170,t=(x,y,s,a)=>`<text x="${x}" y="${y}" text-anchor="${a}">${s}</text>`;
let g="";for(let y=lo;y<=hi+st/2;y+=st){g+=`<line x1="90" x2="670" y1="${Y(y)}" y2="${Y(y)}" stroke="var(--line)"/>`+t(82,Y(y)+4,fmt(y),"end")}
document.getElementById("plot").innerHTML=`<svg viewBox="0 0 700 250" role="img">${g}<polyline fill="none" stroke="var(--hue)" stroke-width="2.5" points="${p.map(q=>X(q[0])+","+Y(q[1])).join(" ")}"/><circle cx="${X(state[i.id])}" cy="${Y(v[o.id])}" r="6" fill="var(--hue)" stroke="var(--bg)" stroke-width="2"/>${t(90,232,fmt(i.min),"start")}${t(670,232,fmt(i.max),"end")}<text id="cap" x="380" y="232" text-anchor="middle"></text><text id="cap2" x="90" y="20"></text></svg>`;
document.getElementById("cap").textContent=i.label;document.getElementById("cap2").textContent=o.label}
draw();
</script></body></html>"""
