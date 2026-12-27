"""Turns the Markdown agents write into Telegram's own formatting.

Telegram shows Markdown sent as plain text literally, so **bold** arrives with its stars. Message
entities carry the same meaning as offsets beside clean text: nothing needs escaping, and text with a
stray star or underscore can never make Telegram refuse the message.
"""

import re

_BLOCK = re.compile(r"```[^\n`]*\n(.*?)\n?```", re.S)
_INLINE = re.compile(r"`([^`\n]+)`|\*\*(?=\S)(.+?)(?<=\S)\*\*|\[([^\]\n]+)\]\((https?://[^\s)]+)\)")
_HEADING = re.compile(r"#{1,6}[ \t]+(.+?)[ \t]*#*")
_BULLET = re.compile(r"([ \t]*)[-*][ \t]+(.*)")


def units(text: str) -> int:
    """Telegram counts UTF-16 units."""
    return len(text.encode("utf-16-le")) // 2


class _Message:
    def __init__(self):
        self.text, self.at, self.entities = "", 0, []

    def add(self, text):
        self.text += text
        self.at += units(text)

    def mark(self, kind, start, **more):
        if self.at > start:
            self.entities.append({"type": kind, "offset": start, "length": self.at - start, **more})

    def inline(self, text):
        position = 0
        for match in _INLINE.finditer(text):
            self.add(text[position:match.start()])
            position, start = match.end(), self.at
            code, bold, label, url = match.groups()
            if code is not None:
                self.add(code)
                self.mark("code", start)
            elif bold is not None:
                self.inline(bold)
                self.mark("bold", start)
            else:
                self.add(label)
                self.mark("text_link", start, url=url)
        self.add(text[position:])

    def lines(self, text):
        for index, line in enumerate(text.split("\n")):
            if index:
                self.add("\n")
            if heading := _HEADING.fullmatch(line):
                start = self.at
                self.inline(heading[1].replace("**", ""))
                self.mark("bold", start)
            elif bullet := _BULLET.fullmatch(line):
                self.add(bullet[1] + "• ")
                self.inline(bullet[2])
            else:
                self.inline(line)


def telegram_message(text: str) -> dict:
    """`text` and, when there is any formatting, `entities` for sendMessage."""
    message, position = _Message(), 0
    for block in _BLOCK.finditer(text):
        message.lines(text[position:block.start()])
        start = message.at
        message.add(block[1])
        message.mark("pre", start)
        position = block.end()
    message.lines(text[position:])
    if not message.text.strip():
        return {"text": text}
    # Telegram accepts at most 100 entities.
    return {"text": message.text, **({"entities": message.entities[:100]} if message.entities else {})}


def chunks(text: str, limit: int = 3800) -> list[str]:
    """Pieces within Telegram's length limit, cut between paragraphs, lines or words where possible."""
    result, chunk, size = [], "", 0
    for character in text:
        width = 2 if ord(character) > 0xffff else 1
        if size + width > limit:
            half = len(chunk) // 2
            cut = next((at + len(mark) for mark in ("\n\n", "\n", " ") if (at := chunk.rfind(mark, half)) >= 0), len(chunk))
            result.append(chunk[:cut])
            chunk = chunk[cut:]
            size = units(chunk)
        chunk += character
        size += width
    if chunk:
        result.append(chunk)
    return result
