# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""Markdown → typed blocks for the document generators.

markdown-it-py (CommonMark plus tables and strikethrough) does the parsing,
so nested lists, code blocks, block quotes, links and inline emphasis come
out as structure instead of literal asterisks. Raw HTML is never interpreted.

Block shapes:
  heading    {"type", "level", "runs"}
  paragraph  {"type", "runs"}
  item       {"type", "ordered", "level", "number", "runs", "continued"}
  quote      {"type", "runs"}
  code       {"type", "text", "language"}
  table      {"type", "header": [runs], "rows": [[runs]], "align": [str|None]}
  hr         {"type"}

A run is {"text", "bold", "italic", "code", "strike", "link"}.
"""

from __future__ import annotations

from markdown_it import MarkdownIt


def parser() -> MarkdownIt:
    return MarkdownIt("commonmark", {"html": False, "linkify": False}).enable(["table", "strikethrough"])


def _runs(inline) -> list[dict]:
    runs: list[dict] = []
    state = {"bold": 0, "italic": 0, "strike": 0, "link": []}

    def add(text: str, code: bool = False):
        if not text:
            return
        run = {"text": text, "bold": state["bold"] > 0, "italic": state["italic"] > 0, "code": code,
               "strike": state["strike"] > 0, "link": state["link"][-1] if state["link"] else None}
        if runs and all(runs[-1][k] == run[k] for k in ("bold", "italic", "code", "strike", "link")):
            runs[-1]["text"] += text
        else:
            runs.append(run)

    for child in inline.children or []:
        kind = child.type
        if kind == "text":
            add(child.content)
        elif kind == "code_inline":
            add(child.content, code=True)
        elif kind == "softbreak":
            add(" ")
        elif kind == "hardbreak":
            add("\n")
        elif kind == "strong_open":
            state["bold"] += 1
        elif kind == "strong_close":
            state["bold"] -= 1
        elif kind == "em_open":
            state["italic"] += 1
        elif kind == "em_close":
            state["italic"] -= 1
        elif kind == "s_open":
            state["strike"] += 1
        elif kind == "s_close":
            state["strike"] -= 1
        elif kind == "link_open":
            state["link"].append(child.attrGet("href"))
        elif kind == "link_close":
            if state["link"]:
                state["link"].pop()
        elif kind == "image":
            add(f"[{child.content or 'image'}]")
        elif kind in ("html_inline",):
            add(child.content)
    return runs


def plain(runs: list[dict]) -> str:
    return "".join(r["text"] for r in runs)


def parse(markdown: str) -> list[dict]:
    tokens = parser().parse(markdown)
    blocks: list[dict] = []
    lists: list[dict] = []           # {"ordered", "number"}
    item_started: list[bool] = []    # per open list item: has its first paragraph been emitted
    quote = 0
    heading = None
    table = None
    cell_runs = None
    row = None
    in_head = False

    for token in tokens:
        kind = token.type
        if kind in ("bullet_list_open", "ordered_list_open"):
            start = token.attrGet("start")
            lists.append({"ordered": kind == "ordered_list_open", "number": int(start) - 1 if start else 0})
        elif kind in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif kind == "list_item_open":
            lists[-1]["number"] += 1
            item_started.append(False)
        elif kind == "list_item_close":
            item_started.pop()
        elif kind == "blockquote_open":
            quote += 1
        elif kind == "blockquote_close":
            quote -= 1
        elif kind == "heading_open":
            heading = int(token.tag[1])
        elif kind == "heading_close":
            heading = None
        elif kind == "hr":
            blocks.append({"type": "hr"})
        elif kind in ("fence", "code_block"):
            blocks.append({"type": "code", "text": token.content.rstrip("\n"), "language": (token.info or "").strip()})
        elif kind == "html_block":
            blocks.append({"type": "paragraph", "runs": [{"text": token.content.strip(), "bold": False, "italic": False,
                                                          "code": False, "strike": False, "link": None}]})
        elif kind == "table_open":
            table = {"type": "table", "header": [], "rows": [], "align": []}
        elif kind == "table_close":
            width = max([len(table["header"])] + [len(r) for r in table["rows"]])
            table["header"] += [[]] * (width - len(table["header"]))
            table["rows"] = [r + [[]] * (width - len(r)) for r in table["rows"]]
            blocks.append(table)
            table = None
        elif kind == "thead_open":
            in_head = True
        elif kind == "thead_close":
            in_head = False
        elif kind == "tr_open":
            row = []
        elif kind == "tr_close":
            if in_head:
                table["header"] = row
            else:
                table["rows"].append(row)
            row = None
        elif kind in ("th_open", "td_open"):
            cell_runs = []
            if in_head:
                style = token.attrGet("style") or ""
                table["align"].append(style.replace("text-align:", "").strip() or None)
        elif kind in ("th_close", "td_close"):
            row.append(cell_runs)
            cell_runs = None
        elif kind == "inline":
            runs = _runs(token)
            if cell_runs is not None:
                cell_runs.extend(runs)
            elif heading is not None:
                blocks.append({"type": "heading", "level": heading, "runs": runs})
            elif lists and item_started:
                blocks.append({"type": "item", "ordered": lists[-1]["ordered"], "level": len(lists) - 1,
                               "number": lists[-1]["number"], "runs": runs, "continued": item_started[-1]})
                item_started[-1] = True
            elif quote:
                blocks.append({"type": "quote", "runs": runs})
            else:
                blocks.append({"type": "paragraph", "runs": runs})
    return blocks


def drop_repeated_title(blocks: list[dict], title: str) -> list[dict]:
    """Drop a leading H1 that only repeats the document title (the cover already shows it)."""
    for index, block in enumerate(blocks):
        if block["type"] == "hr":
            continue
        if block["type"] == "heading" and block["level"] == 1 and \
                plain(block["runs"]).strip().casefold() == title.strip().casefold():
            return blocks[:index] + blocks[index + 1:]
        break
    return blocks


def to_html(markdown: str, title: str) -> str:
    """HTML body for the PDF generator: the same parse, rendered by markdown-it, raw HTML escaped."""
    md = parser()
    tokens = md.parse(markdown)
    for index, token in enumerate(tokens):
        if token.type == "hr":
            continue
        if token.type == "heading_open" and token.tag == "h1" and index + 2 < len(tokens) and \
                tokens[index + 1].content.strip().casefold() == title.strip().casefold():
            del tokens[index:index + 3]
        break
    return md.renderer.render(tokens, md.options, {})
