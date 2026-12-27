"""Draws Mark I's typeface: JetBrains Mono redrawn on the PC's 8x16 character grid.

    python scripts/gen-dos-font.py      (needs Pillow; run only to change the font)

JetBrains Mono is under the SIL Open Font License, and so is this derivative.
One weight: a DOS screen shows emphasis with brightness, never with a bolder face.
"""
import struct, sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

HERE = Path(__file__).resolve().parent.parent
FONTS = HERE.parent / 'speda-go/designsystem/src/main/res/font'
OUT = [HERE / 'src/renderer/src/theme/mark-one.ttf', FONTS / 'mark_one.ttf']
NAME = 'Mark One'
PX, EM = 64, 1024                    # one pixel, in font units: at 16 px the grid lands on the screen's own
W, BASE, H = 8, 20, 30               # canvas: room above and below the 16-row cell for accents
UP, DOWN = 12, 4                     # the cell's rows above and below the baseline

CHARS = [c for a, b in ((0x20, 0x7E), (0xA0, 0x17F), (0x218, 0x21B), (0x2010, 0x2027), (0x2030, 0x203A), (0x20A0, 0x20BF),
                        (0x2190, 0x2199), (0x2200, 0x2265), (0x2500, 0x259F), (0x25A0, 0x25FF), (0x2713, 0x2717)) for c in range(a, b + 1)]
ZERO = ['.XXXXX.', 'XX...XX', 'XX..XXX', 'XX..XXX', 'XX.XXXX', 'XXXX.XX', 'XXX..XX', 'XXX..XX', 'XX...XX', '.XXXXX.']
WIDE = ['XX...XX'] * 5 + ['XX.X.XX'] * 2 + ['XXXXXXX', '.XX.XX.', '.XX.XX.']
LIRA = ['..XX....', '..XX....', '..XX.XX.', '..XXXX..', '.XXX.XX.', 'X.XXXX..', '.XXX..XX', 'X.XX..XX', '..XX.XX.', '..XXXX..']

face = ImageFont.truetype(str(FONTS / 'jetbrains_mono_variable.ttf'), 13.33)
face.set_variation_by_axes([600])


def pixels(ch):
    im = Image.new('1', (W, H))
    draw = ImageDraw.Draw(im)
    draw.fontmode = '1'
    draw.text((0, BASE), ch, 1, font=face, anchor='ls')
    px = im.load()
    on = {(x, BASE - 1 - y) for y in range(H) for x in range(W) if px[x, y]}
    if ch == '₺':  # the lira sign is newer than the source face's grid: T with two strokes and a hook
        on = {(x, 9 - r) for r, row in enumerate(LIRA) for x, c in enumerate(row) if c == 'X'}
    if ch == 'W':
        on = {(x, 9 - r) for r, row in enumerate(WIDE) for x, c in enumerate(row) if c == 'X'}
    if ch == '0':
        on = {(x, 9 - r) for r, row in enumerate(ZERO) for x, c in enumerate(row) if c == 'X'}
    if 0x2500 <= ord(ch) <= 0x259F:  # frames and blocks tile, so they stop at the cell
        on = {(x, y) for x, y in on if -DOWN <= y < UP}
    return frozenset(on)


def outlines(on):
    """The edge of the lit area as closed loops, so touching pixels leave no seam."""
    nxt = {}
    for x, y in on:
        for a, b, beside in (((x, y), (x, y + 1), (x - 1, y)), ((x, y + 1), (x + 1, y + 1), (x, y + 1)),
                             ((x + 1, y + 1), (x + 1, y), (x + 1, y)), ((x + 1, y), (x, y), (x, y - 1))):
            if beside not in on:
                nxt.setdefault(a, []).append(b)
    loops = []
    while nxt:
        start = at = next(iter(nxt))
        loop, came = [], None
        while True:
            ways = nxt[at]
            if came and len(ways) > 1:  # two corners touch here: keep to the same shape
                ways.sort(key=lambda b: (b[0] - at[0]) * came[1] - (b[1] - at[1]) * came[0], reverse=True)
            to = ways.pop(0)
            if not ways:
                del nxt[at]
            step = (to[0] - at[0], to[1] - at[1])
            if step != came:
                loop.append(at)
            came, at = step, to
            if at == start:
                break
        if len(loop) > 2 and (loop[1][0] - loop[0][0]) * came[1] == (loop[1][1] - loop[0][1]) * came[0]:
            loop.pop(0)
        loops.append(loop)
    return loops


def glyph(on):
    if not on:
        return b'', (0, 0, 0, 0), 0, 0
    loops = [[(x * PX, y * PX) for x, y in l] for l in outlines(on)]
    pts = [p for l in loops for p in l]
    xs, ys = [p[0] for p in pts], [p[1] for p in pts]
    box = (min(xs), min(ys), max(xs), max(ys))
    data = struct.pack('>hhhhh', len(loops), *box)
    end = -1
    for l in loops:
        end += len(l)
        data += struct.pack('>H', end)
    data += struct.pack('>H', 0) + b'\1' * len(pts)
    for axis in (xs, ys):
        data += b''.join(struct.pack('>h', b - a) for a, b in zip([0] + axis, axis))
    return data + b'\0' * (-len(data) % 4), box, len(pts), len(loops)


def cmap(codes):
    runs = []
    for g, c in enumerate(codes, 1):
        if runs and runs[-1][1] == c - 1:
            runs[-1][1] = c
        else:
            runs.append([c, c, g])
    runs.append([0xFFFF, 0xFFFF, 0])
    n = len(runs)
    power = 1
    while power * 2 <= n:
        power *= 2
    shifts = [(g - a) % 65536 if g else 1 for a, _, g in runs]
    sub = struct.pack('>HHHH', n * 2, power * 2, power.bit_length() - 1, (n - power) * 2)
    sub += b''.join(struct.pack('>H', r[1]) for r in runs) + b'\0\0' + b''.join(struct.pack('>H', r[0]) for r in runs)
    sub += b''.join(struct.pack('>H', s) for s in shifts) + b'\0\0' * n
    return struct.pack('>HHHHI', 0, 1, 3, 1, 12) + struct.pack('>HHH', 4, len(sub) + 6, 0) + sub


def names():
    rows = {0: 'Copyright 2020 The JetBrains Mono Project Authors. Redrawn on an 8x16 grid for Speda.', 1: NAME, 2: 'Regular', 3: NAME + ' 1.0',
            4: NAME, 5: 'Version 1.000', 6: 'MarkOne-Regular', 13: 'This Font Software is licensed under the SIL Open Font License, Version 1.1.', 14: 'https://openfontlicense.org'}
    text, recs = b'', b''
    for i, s in rows.items():
        raw = s.encode('utf-16-be')
        recs += struct.pack('>HHHHHH', 3, 1, 0x409, i, len(raw), len(text))
        text += raw
    return struct.pack('>HHH', 0, len(rows), 6 + len(recs)) + recs + text


def checksum(b):
    b += b'\0' * (-len(b) % 4)
    return sum(struct.unpack(f'>{len(b) // 4}I', b)) & 0xFFFFFFFF


missing = pixels('\uFFFE')
drawn = [(c, pixels(chr(c))) for c in CHARS]
drawn = [(c, p) for c, p in drawn if p != missing and (p or c in (0x20, 0xA0))]
shapes = [glyph(missing)] + [glyph(p) for _, p in drawn]
codes = [c for c, _ in drawn]
n, wide, asc, desc = len(shapes), W * PX, 12 * PX, 4 * PX
glyf, loca = b'', [0]
for s in shapes:
    glyf += s[0]
    loca.append(len(glyf))
box = [f(s[1][i] for s in shapes) for i, f in enumerate((min, min, max, max))]
tables = {
    'OS/2': struct.pack('>HhHHHhhhhhhhhhhh10sIIII4sHHHhhhHHIIhhHHH', 4, wide, 400, 5, 0, 512, 512, 0, 64, 512, 512, 0, 320, 64, 256, 0,
                        bytes([2, 0, 5, 9, 0, 0, 0, 0, 0, 0]), 0x7, 0, 0, 0, b'SPDA', 0x40, codes[0], codes[-1], asc, -desc, 0, asc, desc, 1 | 1 << 4, 0,
                        7 * PX, 10 * PX, 0, 32, 0),
    'cmap': cmap(codes),
    'glyf': glyf,
    'head': struct.pack('>IIIIHHQQhhhhHHhhh', 0x10000, 0x10000, 0, 0x5F0F3CF5, 3, EM, 0, 0, *box, 0, 8, 2, 1, 0),
    'hhea': struct.pack('>IhhhHhhhhhhhhhhhH', 0x10000, asc, -desc, 0, wide, 0, 0, box[2], 1, 0, 0, 0, 0, 0, 0, 0, n),
    'hmtx': b''.join(struct.pack('>Hh', wide, s[1][0]) for s in shapes),
    'loca': struct.pack(f'>{n + 1}I', *loca),
    'maxp': struct.pack('>IHHHHHHHHHHHHHH', 0x10000, n, max(s[2] for s in shapes), max(s[3] for s in shapes), 0, 0, 1, 0, 0, 0, 0, 0, 0, 0, 0),
    'name': names(),
    'post': struct.pack('>IIhhIIIII', 0x30000, 0, -2 * PX, PX, 1, 0, 0, 0, 0),
}
count = len(tables)
head = struct.pack('>IHHHH', 0x10000, count, 128, 3, count * 16 - 128)
at, body = 12 + 16 * count, b''
for tag, data in sorted(tables.items()):
    head += tag.encode() + struct.pack('>III', checksum(data), at + len(body), len(data))
    if tag == 'head':
        fix = at + len(body) + 8
    body += data + b'\0' * (-len(data) % 4)
font = bytearray(head + body)
struct.pack_into('>I', font, fix, (0xB1B0AFBA - checksum(bytes(font))) & 0xFFFFFFFF)
for path in OUT:
    path.write_bytes(font)
print(f'{n} glyphs, {len(font) // 1024} KB')
