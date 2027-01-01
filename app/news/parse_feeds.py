# SPDX-FileCopyrightText: 2026 Ahmet Erol Bayrak
# SPDX-License-Identifier: AGPL-3.0-or-later

"""
Feed parsing, run as its own process by the collector.

Parsing a poll's feeds is many seconds of pure-Python work on the production host. In
threads it holds the interpreter lock against the event loop, and every request to SPEDA
waits for seconds. Reads base64 feed bodies as a JSON list on stdin and writes one entry
per feed: null when it is not a feed, otherwise its newest entries.

Imports nothing from the app, so it starts quickly and needs no configuration.
"""

import base64
import json
import os
import sys
from time import mktime

import feedparser


def parse(body: bytes, limit: int) -> list[dict] | None:
    parsed = feedparser.parse(body)
    if not parsed.version:
        return None
    entries = []
    for entry in parsed.entries[:limit]:
        link = (getattr(entry, "link", "") or "").strip()
        title = (getattr(entry, "title", "") or "").strip()
        if not link or not title:
            continue
        published = None
        tstruct = getattr(entry, "published_parsed", None) or getattr(entry, "updated_parsed", None)
        if tstruct:
            try:
                published = mktime(tstruct)
            except (ValueError, OverflowError):
                published = None
        entries.append({"link": link, "title": title, "published": published,
                        "summary": (getattr(entry, "summary", "") or "").strip()[:2000]})
    return entries


if __name__ == "__main__":
    if hasattr(os, "nice"):
        os.nice(10)   # requests come first when the host is busy
    bodies = json.load(sys.stdin.buffer)
    json.dump([parse(base64.b64decode(body), int(sys.argv[1])) for body in bodies], sys.stdout)
