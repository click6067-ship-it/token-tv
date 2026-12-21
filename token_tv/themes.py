"""Four LCD themes that match the web appearances; every reading stays live text.

Each 240×240 frame shows one account per provider in three rows. Fonts are the
bundled web fonts, gauges keep ten 10% cells, and each used-quota band is drawn as
a two-tone gradient from its start colour to its tip (tokens.css lvl-*-2 → lvl-*).
"""
from contextlib import contextmanager
from contextvars import ContextVar
import functools
import math
import os
import random
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

from token_tv.display import (
    PROVIDER_INK, account_label, fit_text, mascot, overview_rows, quota_period, reading, row_shift, shown_windows,
    slots, time_left,
)

WEB = Path(__file__).with_name('web')
ASSET_DIR = Path(__file__).with_name('assets')
SIZE = 240
ROWS = (3, 82, 161)
ROW_H = 76

# (start, tip) per used-quota band: below 50, 50–79, 80–89, 90–100.
BANDS = {
    'digital': (('#13b884', '#3dfcb0'), ('#6fd13a', '#c3f562'), ('#ff6a2b', '#ff9d45'), ('#e8243f', '#ff5a6a')),
    'neon': (('#00b894', '#2cf5b0'), ('#1f7bff', '#38d6ff'), ('#ff8a1f', '#ffc23d'), ('#ff2a4a', '#ff3d81')),
    'retro': (('#2aa84a', '#5ee06a'), ('#8fc93a', '#d3e84a'), ('#ff7a1f', '#ffab3d'), ('#d62b3c', '#ff5a5f')),
    'hud': (('#14a874', '#35e0a0'), ('#1a7dff', '#3cc4ff'), ('#ff7a1a', '#ffb23f'), ('#e01e3c', '#ff4d6a')),
}
ACCENT = {
    'neon': {'claude': ('#ff8a2b', '#ffd23f'), 'codex': ('#7a9dff', '#b1a7ff'), 'grok': ('#e8eaf0', '#ffffff'),
             'copilot': ('#22c7e0', '#5fe8cf'), 'antigravity': ('#78b6ee', '#e77345')},
    'retro': {'claude': ('#ff9f43', '#ffcf6b'), 'codex': ('#3ee68b', '#9bffc8'), 'grok': ('#b388ff', '#e0d0ff'),
              'copilot': ('#2fd0c0', '#8ff0e4'), 'antigravity': ('#78b6ee', '#94c45f')},
    'hud': {'claude': ('#ff8a3d', '#ffb47a'), 'codex': ('#7a9dff', '#b1a7ff'), 'grok': ('#dfe3ea', '#ffffff'),
            'copilot': ('#2fb8e8', '#7fe3f0'), 'antigravity': ('#78b6ee', '#e89646')},
}


@functools.lru_cache(maxsize=None)
def face(name, size, weight=None):
    try:
        loaded = ImageFont.truetype(str(WEB / name), size)
    except OSError:
        return ImageFont.load_default()
    if weight is not None:
        try:
            loaded.set_variation_by_axes([weight])
        except (OSError, ValueError, AttributeError):
            pass
    return loaded


def rgb(color):
    return tuple(int(color[i:i + 2], 16) for i in (1, 3, 5)) if isinstance(color, str) else tuple(color[:3])


def mix(a, b, t):
    a, b = rgb(a), rgb(b)
    t = max(0.0, min(1.0, t))
    return tuple(round(a[i] + (b[i] - a[i]) * t) for i in range(3))


def band(theme, used):
    return BANDS[theme][0 if used < 50 else 1 if used < 80 else 2 if used < 90 else 3]


def ghost(text):
    """Unlit seven-segment cells: every lit glyph cell becomes 8."""
    return ''.join(c if c in ' :' else '8' for c in text)


class Canvas:
    """Background, a blurred bloom layer and a crisp ink layer, composited once."""

    def __init__(self, background):
        self.base = Image.new('RGBA', (SIZE, SIZE), background)
        self.ink = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
        self.bloom = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
        self.back = ImageDraw.Draw(self.base)
        self.draw = ImageDraw.Draw(self.ink)
        self.glow = ImageDraw.Draw(self.bloom)

    def text(self, xy, text, font, fill, glow=None, anchor='la', **options):
        try:
            self.draw.text(xy, text, font=font, fill=fill, anchor=anchor, **options)
            if glow:
                self.glow.text(xy, text, font=font, fill=glow, anchor=anchor, **options)
        except (KeyError, ValueError):
            # Font features need libraqm; fall back to the default glyph forms.
            options.pop('features', None)
            self.draw.text(xy, text, font=font, fill=fill, anchor=anchor, **options)
            if glow:
                self.glow.text(xy, text, font=font, fill=glow, anchor=anchor, **options)

    def spaced(self, xy, text, font, fill, tracking, anchor='la'):
        x, y = xy
        width = sum(self.draw.textlength(c, font=font) for c in text) + tracking * (len(text) - 1)
        if anchor[0] == 'r':
            x -= width
        for c in text:
            self.draw.text((x, y), c, font=font, fill=fill, anchor='l' + anchor[1])
            x += self.draw.textlength(c, font=font) + tracking

    def finish(self, blur=3):
        out = self.base.copy()
        if self.bloom.getbbox():
            out.alpha_composite(self.bloom.filter(ImageFilter.GaussianBlur(blur)))
            out.alpha_composite(self.bloom.filter(ImageFilter.GaussianBlur(blur * 2.5)))
        out.alpha_composite(self.ink)
        return out.convert('RGB')


@functools.lru_cache(maxsize=None)
def glyph(provider, size, color, stroke=None):
    """Provider marks drawn at 4× and reduced for clean edges (burst, cube, ringed slash)."""
    s = size * 4
    image = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    width = round((stroke or max(1.6, size / 10)) * 4)
    c = s / 2
    if provider == 'claude':
        reach = (0.49, 0.38, 0.46, 0.36, 0.48, 0.39, 0.47, 0.36, 0.49, 0.38, 0.46, 0.37)
        for i, r in enumerate(reach):
            a = math.radians(i * 30 + (4 if i % 2 else 0) - 90)
            draw.line((c + math.cos(a) * s * 0.13, c + math.sin(a) * s * 0.13,
                       c + math.cos(a) * s * r, c + math.sin(a) * s * r), fill=color, width=width)
    elif provider == 'codex':
        k = s / 48
        hexagon = [(24, 5), (40.5, 14.5), (40.5, 33.5), (24, 43), (7.5, 33.5), (7.5, 14.5), (24, 5)]
        draw.line([(x * k, y * k) for x, y in hexagon], fill=color, width=width, joint='curve')
        for end in ((7.5, 14.5), (40.5, 14.5), (24, 43)):
            draw.line((24 * k, 24 * k, end[0] * k, end[1] * k), fill=color, width=width)
    elif provider == 'copilot':  # its goggles
        r = s * 0.2
        for cx in (c - s * 0.22, c + s * 0.22):
            draw.ellipse((cx - r, c - r, cx + r, c + r), outline=color, width=width)
    elif provider == 'antigravity':  # its arch
        draw.arc((s * .14, s * .18, s * .86, s * 1.5), 180, 360, fill=color, width=round(width * 1.6))
        for side in (s * .14, s * .86 - width * 1.6):
            draw.rectangle((side, s * .84, side + width * 1.6, s * .9), fill=color)
    else:
        r = s * 0.27
        draw.ellipse((c - r, c - r, c + r, c + r), outline=color, width=width)
        draw.polygon([(s * 0.1, s * 0.9), (s * 0.86, s * 0.12), (s * 0.9, s * 0.1), (s * 0.16, s * 0.9)], fill=color)
    return image.resize((size, size), Image.Resampling.LANCZOS)


@functools.lru_cache(maxsize=None)
def bot_sprite(provider, box_w, box_h, tint=None, detail=(4, 7, 10)):
    """The provider's bundled pixel bot, trimmed and scaled with hard edges to fit a box.

    With `tint`, the body becomes that one colour and the details (eyes, prompt) a dark ink, so the
    bot keeps its face in single-colour styles such as Neon and HUD.
    """
    with Image.open(ASSET_DIR / f'{provider}-pixel.png') as source:
        sprite = source.convert('RGBA')
    sprite = sprite.crop(sprite.getbbox())
    if tint is not None:
        lum = [sum(p[:3]) / 3 for p in sprite.getdata() if p[3] > 128]
        body = sorted(lum)[len(lum) // 2]
        ink, mark = rgb(tint), rgb(detail)
        sprite.putdata([(0, 0, 0, 0) if p[3] <= 128 else
                        (mark if abs(sum(p[:3]) / 3 - body) > 60 else ink) + (255,) for p in sprite.getdata()])
    scale = min(box_w / sprite.width, box_h / sprite.height)
    size = (max(1, round(sprite.width * scale)), max(1, round(sprite.height * scale)))
    return sprite.resize(size, Image.Resampling.NEAREST)


def scanlined(sprite, keep=150):
    """Dim every other row of a sprite, like a projected hologram."""
    out = sprite.copy()
    alpha = out.getchannel('A')
    draw = ImageDraw.Draw(alpha)
    for yy in range(1, out.height, 2):
        row = [alpha.getpixel((xx, yy)) for xx in range(out.width)]
        for xx, v in enumerate(row):
            if v:
                draw.point((xx, yy), fill=keep)
    out.putalpha(alpha)
    return out

def place_bot(layer, sprite, box):
    """Centre a sprite inside an (x, y, w, h) box."""
    x, y, w, h = box
    layer.alpha_composite(sprite, (x + (w - sprite.width) // 2, y + (h - sprite.height) // 2))


@functools.lru_cache(maxsize=None)
def spark_mark(size, color):
    """Our own drawing of a spark (twelve tapered rays of uneven length); not an official logo file."""
    s = size * 4
    c = s / 2
    image = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    reach = (.50, .40, .47, .36, .50, .41, .46, .37, .49, .39, .47, .38)
    for i, r in enumerate(reach):
        a = math.radians(i * 30 + (5 if i % 2 else -3) - 90)
        tip = (c + math.cos(a) * s * r, c + math.sin(a) * s * r)
        side, w = a + math.pi / 2, s * .075
        draw.polygon([(c + math.cos(side) * w, c + math.sin(side) * w), tip,
                      (c - math.cos(side) * w, c - math.sin(side) * w)], fill=color)
        draw.ellipse((tip[0] - s * .03, tip[1] - s * .03, tip[0] + s * .03, tip[1] + s * .03), fill=color)
    draw.ellipse((c - s * .12, c - s * .12, c + s * .12, c + s * .12), fill=color)
    return image.resize((size, size), Image.Resampling.LANCZOS)


@functools.lru_cache(maxsize=None)
def prompt_cloud_mark(size, color):
    """Our own drawing of a rounded cloud with a '>_' prompt cut out; not an official logo file."""
    s = size * 4
    image = Image.new('RGBA', (s, s), (0, 0, 0, 0))
    draw = ImageDraw.Draw(image)
    for box in ((s * .02, s * .30, s * .56, s * .92), (s * .20, s * .06, s * .82, s * .66), (s * .44, s * .30, s * .98, s * .92)):
        draw.ellipse(box, fill=color)
    box = tuple(round(s * v) for v in (.14, .50, .86, .92))
    draw.rounded_rectangle(box, radius=min(round(s * .2), (box[3] - box[1]) // 2), fill=color)
    cut = Image.new('L', (s, s), 0)
    cd = ImageDraw.Draw(cut)
    w, cx, cy = round(s * .09), s * .27, s * .52
    cd.line((cx, cy - s * .13, cx + s * .14, cy, cx, cy + s * .13), fill=255, width=w, joint='curve')
    cd.line((cx + s * .24, cy + s * .15, cx + s * .48, cy + s * .15), fill=255, width=w)
    image.putalpha(Image.composite(Image.new('L', (s, s), 0), image.getchannel('A'), cut))
    return image.resize((size, size), Image.Resampling.LANCZOS)


def clock_mark(cv, center, r, color, width=1):
    x, y = center
    cv.draw.ellipse((x - r, y - r, x + r, y + r), outline=color, width=width)
    cv.draw.line((x, y - r * 0.55, x, y, x + r * 0.45, y + r * 0.25), fill=color, width=width)


def gauge(cv, box, used, colors, *, gap=3, shape='rect', radius=2, skew=0, track=(255, 255, 255, 30),
          empty=(255, 255, 255, 70), stale=False, split=None, glow=False, shade=False, stepped=False):
    """Ten 10% cells; the filled length samples one start→tip gradient of the band."""
    x0, y0, x1, y1 = box
    width, height = x1 - x0 + 1, y1 - y0 + 1
    cell = (width - skew - 9 * gap) / 10
    area = (width, height)
    track_mask, fill_mask = Image.new('L', area, 0), Image.new('L', area, 0)
    tm, fm = ImageDraw.Draw(track_mask), ImageDraw.Draw(fill_mask)

    def outline(draw, i, fraction, fill, hollow=False):
        a = i * (cell + gap)
        b = a + cell * fraction
        if shape == 'skew':
            points = [(a + skew, 0), (b + skew, 0), (b, height - 1), (a, height - 1)]
            draw.polygon(points, fill=None if hollow else fill, outline=fill if hollow else None)
        elif shape == 'round':
            draw.rounded_rectangle((a, 0, max(a + 1, b - 1), height - 1), radius=radius,
                                   fill=None if hollow else fill, outline=fill if hollow else None)
        else:
            draw.rectangle((a, 0, max(a, b - 1), height - 1), fill=None if hollow else fill,
                           outline=fill if hollow else None)

    for i in range(10):
        outline(tm, i, 1, 255, hollow=used is None)
        if used is not None and used / 10 - i > 0:
            outline(fm, i, min(1.0, used / 10 - i), 255)
    if used is None:
        dots = Image.new('L', area, 0)
        ImageDraw.Draw(dots).point([(x, y) for x in range(width) for y in range(height) if (x + y) % 3 == 0], fill=255)
        track_mask = Image.composite(track_mask, Image.new('L', area, 0), dots)
        cv.ink.paste(Image.new('RGBA', area, empty), (x0, y0), track_mask)
        return
    cv.ink.paste(Image.new('RGBA', area, track), (x0, y0), track_mask)
    if not used:
        return
    full = math.floor(used / 10)
    end = full * (cell + gap) + (used / 10 - full) * cell if used < 100 else width - skew
    start, tip = colors
    strip = Image.new('RGBA', area)
    sd = ImageDraw.Draw(strip)
    for x in range(width):
        position = x if not stepped else (math.floor(x / (cell + gap)) + 0.5) * (cell + gap)
        sd.line((x, 0, x, height), fill=mix(start, tip, position / max(1, end)) + (255,))
    if stale:
        for k in range(-height, width, 5):
            fm.line((k, height, k + height, 0), fill=0, width=2)
    if glow:
        cv.bloom.paste(strip, (x0, y0), fill_mask)
    cv.ink.paste(strip, (x0, y0), fill_mask)
    if shade:
        light = Image.new('RGBA', area, (255, 255, 255, 0))
        ImageDraw.Draw(light).rectangle((0, 0, width, 1), fill=(255, 255, 255, 110))
        ImageDraw.Draw(light).rectangle((0, height - 2, width, height), fill=(0, 0, 0, 80))
        layer = Image.new('RGBA', (SIZE, SIZE), (0, 0, 0, 0))
        layer.paste(light, (x0, y0), fill_mask)
        cv.ink.alpha_composite(layer)
    if split:
        for i in range(10):
            mid = x0 + i * (cell + gap) + cell / 2
            cv.draw.rectangle((round(mid) - 1, y0, round(mid), y1), fill=split)


def segment_time(reset):
    """Seven segments cannot draw 'm': show under-a-day resets as a clock (18:11)."""
    parts = reset.split()
    if len(parts) == 2 and parts[0].endswith('h') and parts[1].endswith('m'):
        return parts[0][:-1] + ':' + parts[1][:-1].zfill(2)
    return reset


def number_text(used):
    return '--' if used is None else str(round(used))


def window_lines(cv, row, wins, box, skin):
    """Both windows (5H above WEEK) in a roomy row: each a name, a number, its reset and a gauge."""
    x0, y0, x1, y1 = box
    line = (y1 - y0) / len(wins)
    for i, value in enumerate(wins):
        used, period, old, reset = reading(row, value)
        top = y0 + i * line
        gh = max(4, round(line * .11))
        band_h = line - gh - 6
        nsize = max(12, min(skin['num_max'], round(band_h * .78)))
        lsize = max(7, round(nsize * .45))
        mid = top + band_h / 2 + 1
        label_font, num_font = skin['label'](lsize), skin['num'](nsize)
        cv.text((x0, round(mid - lsize / 2)), period + (' OLD' if old else ''), label_font,
                skin['old'] if old else skin['dim'], **skin.get('label_args', {}))
        nx = x0 + cv.draw.textlength(period + (' OLD' if old else ''), font=label_font) + max(4, lsize // 2)
        number = number_text(used)
        cv.text((round(nx), round(mid - nsize / 2)), number, num_font, skin['ink'], **skin.get('num_args', {}))
        if used is not None:
            px = nx + cv.draw.textlength(number, font=num_font) + 2
            cv.text((round(px), round(mid + nsize / 2 - lsize)), '%', skin['label'](lsize), skin['ink'])
        shown = skin.get('reset_fmt', lambda r: r)(reset)
        cv.text((x1, round(mid - skin.get('reset_size', lsize) / 2)), shown, skin.get('reset_font', skin['label'])(skin.get('reset_size', lsize)),
                skin.get('reset_ink', skin['ink']), anchor='ra', **skin.get('reset_args', {}))
        gy = round(top + line - gh - 3)
        style = dict(skin['gauge'](used, old))
        gauge(cv, (x0, gy, x1, gy + gh), used, style.pop('colors'), **style)


def render_digital(snapshot):
    mint, dim, line, amber, unlit = '#7dffd0', '#4dbb92', '#22694f', '#ffcf5a', '#0d3326'
    cv = Canvas('#020906')
    for y in range(0, SIZE, 3):
        cv.back.line((0, y, SIZE, y), fill='#04130d')
    vt, seg = (lambda s: face('vt323.woff2', s)), (lambda s: face('dseg7-classic-bold.woff2', s))
    rows = overview_rows(snapshot)
    for sl, row in zip(slots(len(rows)), rows):
        y, at, hero = sl.y, sl.at, sl.count == 1
        wins = shown_windows(row, sl.count)
        used, period, old, reset = reading(row, wins[0] if wins else None)
        cv.back.rectangle((4, y, 235, y + sl.h - 1), fill='#03100b', outline=line)
        bw, bh = round(24 * sl.icon), round(17 * sl.icon)
        head = y + bh + 8 if hero else at(25)
        cv.back.line((5, head, 234, head), fill='#0f3a2c')
        # LCD: the bot lit in the same mint phosphor as the text, dark eyes, soft glow; no brand colours.
        bot = (9, y + 4 if hero else at(4), bw, bh)
        place_bot(cv.ink, bot_sprite(row['provider'], bw, bh, mint, '#03100b'), bot)
        place_bot(cv.bloom, bot_sprite(row['provider'], bw, bh, (61, 252, 176), '#03100b'), bot)
        note = '' if len(wins) == 2 else ('OLD' if old else '') if sl.count == 4 else period + (' OLD' if old else '')
        room = 229 - (bw + 14) - (cv.draw.textlength(note, font=vt(sl.txt(20))) + 10 if note else 0)
        name = fit_text(cv.draw, account_label(row), vt(sl.txt(22)), room - cv.draw.textlength(' >', font=vt(sl.txt(22))))
        cv.text((bw + 14, bot[1] - 1), name + ' >', vt(sl.txt(22)), mint, glow=(61, 252, 176, 90))
        if len(wins) == 2:  # room for both windows: 5H above WEEK
            window_lines(cv, row, wins, (11, head + 4, 229, y + sl.h - 4), {
                'label': vt, 'num': seg, 'num_max': 40, 'ink': mint, 'dim': dim, 'old': amber,
                'num_args': {'glow': (61, 252, 176, 120)}, 'reset_font': seg, 'reset_fmt': segment_time,
                'reset_ink': amber, 'reset_args': {'glow': (255, 190, 70, 120)},
                'gauge': lambda u, o: {'colors': band('digital', u or 0), 'gap': 3, 'track': '#0b2a1f',
                                       'empty': '#2a6b52', 'stale': o, 'split': '#03100b', 'glow': True}})
            continue
        cv.text((229, bot[1]), note, vt(sl.txt(20)), amber if old else dim, anchor='ra')
        top = head + 12 if hero else at(32)
        if used is None:
            cv.text((11, top - 1), '-- NO DATA', vt(sl.num(26)), dim)
        else:
            number = number_text(used)
            cv.text((11, top), ghost(number), seg(sl.num(25)), unlit)
            cv.text((11, top), number, seg(sl.num(25)), mint, glow=(61, 252, 176, 120))
            x = 11 + cv.draw.textlength(number, font=seg(sl.num(25))) + 3
            cv.text((x, top + round(6 * sl.big)), '%', vt(sl.num(24)), mint)
        if reset != '--':
            clock = segment_time(reset)
            ry = top + sl.num(25) + 16 if hero else at(28)
            if sl.count < 4:
                cv.text((229, ry), 'RESETS IN', vt(sl.txt(16)), dim, anchor='ra')
                cy = ry + sl.txt(15)
            else:  # four rows: just the time, clear of the gauge
                cy = at(30)
            cv.text((229, cy), ghost(clock), seg(sl.txt(14)), '#2a2108', anchor='ra')
            cv.text((229, cy), clock, seg(sl.txt(14)), amber, glow=(255, 190, 70, 120), anchor='ra')
        gy = y + sl.h - 15 if hero else at(61)
        gauge(cv, (11, gy, 229, gy + max(6, round(9 * min(sl.k, 1.3)))), used, band('digital', used or 0), gap=3,
              track='#0b2a1f', empty='#2a6b52', stale=old, split='#03100b', glow=True)
    return cv.finish(blur=2)


def render_neon(snapshot):
    """Neon tubes: a bright core line over a wide halo; the number glows in the provider colour."""
    cv = Canvas('#04030a')
    for y in range(4, SIZE, 8):
        for x in range(4, SIZE, 8):
            cv.back.point((x, y), fill='#0e0b1c')
    orb, ox = (lambda s, w=700: face('orbitron.ttf', s, w)), (lambda s, w=800: face('oxanium.woff2', s, w))
    rows = overview_rows(snapshot)
    for sl, row in zip(slots(len(rows)), rows):
        y, at, hero = sl.y, sl.at, sl.count == 1
        a, a2 = ACCENT['neon'][row['provider']]
        wins = shown_windows(row, sl.count)
        used, period, old, reset = reading(row, wins[0] if wins else None)
        box = (5, y + 1, 234, y + sl.h - 2)
        cv.back.rounded_rectangle(box, radius=12, fill=mix('#06050e', a, .05))
        cv.glow.rounded_rectangle(box, radius=12, outline=rgb(a) + (255,), width=3)
        cv.draw.rounded_rectangle(box, radius=12, outline=mix(a, '#ffffff', .45), width=1)
        # Neon: each row is already lit in its provider colour, so the bot takes that same colour with a halo.
        bs = round(26 * sl.icon)
        bot = (12, y + 10 if hero else at(9), bs, bs)
        place_bot(cv.ink, bot_sprite(row['provider'], bs, bs, mix(a, '#ffffff', .35)), bot)
        place_bot(cv.bloom, bot_sprite(row['provider'], bs, bs, a), bot)
        note = '' if len(wins) == 2 else ('OLD' if old else '') if sl.count == 4 else period + (' OLD' if old else '')
        room = 228 - (bs + 20) - (cv.draw.textlength(note, font=orb(sl.txt(10))) + 8 if note else 0)
        cv.text((bs + 20, bot[1]), fit_text(cv.draw, account_label(row), orb(sl.txt(11)), room), orb(sl.txt(11)), '#ffffff')
        if len(wins) == 2:  # room for both windows: 5H above WEEK
            body = (16, bot[1] + bs + 4, 226, y + sl.h - 6) if hero else (bs + 20, bot[1] + sl.txt(11) + 6, 226, y + sl.h - 6)
            window_lines(cv, row, wins, body, {
                'label': lambda z: orb(z, 700), 'num': ox, 'num_max': 44, 'ink': '#ffffff',
                'dim': mix(a, '#ffffff', .2), 'old': '#ff5d8f', 'num_args': {'glow': rgb(a) + (150,)},
                'reset_font': lambda z: ox(z, 700), 'reset_args': {'glow': rgb(a) + (170,)},
                'gauge': lambda u, o: {'colors': band('neon', u or 0), 'gap': 3, 'shape': 'round', 'radius': 3,
                                       'track': '#15122a', 'empty': '#4a4170', 'stale': o, 'glow': True}})
            continue
        cv.text((228, bot[1]), note, orb(sl.txt(10)), '#ff5d8f' if old else mix(a, '#ffffff', .2),
                glow=rgb(a) + (160,), anchor='ra')
        number = number_text(used)
        nx, ny = (16, bot[1] + bs + 10) if hero else (bs + 19, at(22))
        cv.text((nx, ny), number, ox(sl.num(33)), '#ffffff')
        cv.glow.text((nx, ny), number, font=ox(sl.num(33)), fill=rgb(a) + (255,), stroke_width=2, stroke_fill=rgb(a) + (255,))
        if used is not None:
            x = nx + cv.draw.textlength(number, font=ox(sl.num(33))) + 2
            cv.text((x, ny + round(14 * sl.big)), '%', ox(sl.num(16), 700), mix(a, '#ffffff', .6))
        ry = ny + sl.num(33) + 14 if hero else at(31)
        cv.text((228, ry), reset, ox(sl.txt(17), 700), '#ffffff', glow=rgb(a) + (170,), anchor='ra')
        ring = 228 - cv.draw.textlength(reset, font=ox(sl.txt(17), 700)) - round(12 * sl.small)
        cr, cy = round(7 * sl.small), ry + round(9 * sl.small)
        clock_mark(cv, (ring, cy), cr, mix(a, '#ffffff', .3), 1)
        cv.glow.ellipse((ring - cr - 1, cy - cr - 1, ring + cr + 1, cy + cr + 1), outline=rgb(a) + (220,), width=2)
        gy = y + sl.h - 17 if hero else at(59)
        gauge(cv, (14, gy, 226, gy + max(5, round(7 * min(sl.k, 1.4)))), used, band('neon', used or 0), gap=3,
              shape='round', radius=3, track='#15122a', empty='#4a4170', stale=old, glow=True)
    return cv.finish(blur=3)


def pixel_scene(cv, provider, top, height=ROW_H):
    """A 2-px pixel landscape behind each Pixel Retro row (sunset / forest city / space).

    Sky things keep to the top and the ground to the bottom, so the scene fits any row height.
    """
    rnd = random.Random({'claude': 11, 'codex': 23, 'grok': 37, 'copilot': 41, 'antigravity': 53}[provider])
    sky = {'claude': ('#2a1330', '#3a1834', '#4d1f36', '#652836', '#7f3335', '#9a4133'),
           'codex': ('#06171d', '#082027', '#0b2a2e', '#0e3434', '#113f39', '#15493e'),
           'grok': ('#0d0a28', '#120d33', '#170f3e', '#1c1349', '#211654', '#271a5f'),
           'copilot': ('#062033', '#072a40', '#08344d', '#0a3f5b', '#0c4a68', '#0f5676'),
           'antigravity': ('#020208', '#03030c', '#040410', '#050514', '#060618', '#07071c')}[provider]
    d = cv.back
    band = (height - 4) / 6
    for i, color in enumerate(sky):
        d.rectangle((6, top + 2 + round(i * band), 233, top + 2 + round((i + 1) * band)), fill=color)
    drop = (height - ROW_H) // 2  # ground rows move with the bottom edge

    def px(x, y, color, w=1, h=1, ground=False):
        y0 = top + (y + (drop if ground else 0)) * 2
        y1 = min(top + height - 3, y0 + h * 2 - 1)
        if y0 < top + 2 or y0 > y1:
            return
        d.rectangle((x * 2, y0, x * 2 + w * 2 - 1, y1), fill=color)

    def disc(cx, cy, r, color):
        for dy in range(-r, r + 1):
            w = round(math.sqrt(r * r - dy * dy))
            px(cx - w, cy + dy, color, 2 * w + 1)

    if provider == 'claude':
        disc(66, 12, 6, '#ff9e4f'); disc(66, 12, 4, '#ffc067')
        for yy in (14, 16):
            px(59, yy, sky[2], 15)
        heights = [30 - round(5 * max(0, math.sin((x - 20) / 9)) + 2 * math.sin(x / 3)) for x in range(3, 117)]
        for x, h in zip(range(3, 117), heights):
            px(x, h, '#5a2236', 1, 37 - h + max(0, -drop), True)
        for x in range(3, 117):
            px(x, 33 - round(math.sin(x / 4)), '#371428', 1, 5, True)
    elif provider == 'codex':
        for _ in range(14):
            px(rnd.randrange(20, 116), rnd.randrange(1, 12), '#9bffd2')
        disc(66, 7, 3, '#d9ffe9'); disc(67, 6, 2, sky[0])
        x = 40
        while x < 116:
            w, h = rnd.randrange(3, 6), rnd.randrange(6, 13)
            px(x, 32 - h, '#0b3530', w, h + 5, True)
            for wy in range(33 - h, 31, 2):
                if rnd.random() > .5:
                    px(x + 1, wy, '#7dffb9', ground=True)
            x += w + 1
        for p in range(3, 117, 3):
            px(p, 33, '#05201a', 2, 5, True)
    elif provider == 'copilot':  # a teal-to-blue sky over a floor of clouds
        for _ in range(12):
            px(rnd.randrange(20, 116), rnd.randrange(1, 10), '#9fe8ff')
        for cx, cy, r in ((72, 9, 3), (76, 8, 4), (81, 9, 3)):
            disc(cx, cy, r, '#bfefff')
        for x in range(3, 117):
            px(x, 31 - round(1.5 * abs(math.sin(x / 5))), '#2b86b8', 1, 7, True)
            px(x, 33 - round(abs(math.sin(x / 3))), '#1b5f88', 1, 5, True)
    elif provider == 'antigravity':  # a dark maze: two walls, a row of dots between them, a power pellet
        for x in range(40, 117):
            px(x, 3, '#2121de')
            px(x, 30, '#2121de', 1, 1, True)
        for x in range(44, 114, 4):
            px(x, 16, '#ffb8ae')
        disc(52, 9, 2, '#ffb8ae')
    else:
        for _ in range(40):
            px(rnd.randrange(3, 116), round(rnd.randrange(1, 30) * (height - 16) / (ROW_H - 16)), rnd.choice(('#efe6ff', '#b9a6ff')))
        disc(66, 10, 5, '#8f6cf2'); disc(65, 9, 3, '#a98bff')
        for i in range(-9, 10):
            px(66 + i, 11 - round(i * .28), '#e2d6ff' if abs(i) < 5 else '#bca8ff')
        for x in range(3, 117):
            px(x, 33 - round(2 * abs(math.sin(x / 7))), '#120c33', 1, 6, True)


def render_retro(snapshot):
    outline_ink, cream = '#0a0d26', '#fff3d6'
    cv = Canvas('#0a0f2c')
    rnd = random.Random(5)
    for _ in range(70):
        x, y = rnd.randrange(0, SIZE), rnd.randrange(0, SIZE)
        cv.back.point((x, y), fill=rnd.choice(('#ffffff', '#b9c8ff', '#ffe9a8')))
    title = lambda s: face('press-start-2p.ttf', s)
    rows = overview_rows(snapshot)
    for sl, row in zip(slots(len(rows)), rows):
        y, at, hero, h = sl.y, sl.at, sl.count == 1, sl.h
        a, a2 = ACCENT['retro'][row['provider']]
        wins = shown_windows(row, sl.count)
        used, period, old, reset = reading(row, wins[0] if wins else None)
        pixel_scene(cv, row['provider'], y, h)
        cv.back.rectangle((4, y, 235, y + h - 1), outline=outline_ink, width=2)
        cv.back.rectangle((6, y + 2, 233, y + h - 3), outline=a, width=2)
        for cx, cy in ((4, y), (234, y), (4, y + h - 2), (234, y + h - 2)):
            cv.back.rectangle((cx, cy, cx + 1, cy + 1), fill='#0a0f2c')
        tile = round(40 * sl.icon)
        tx, ty = 11, (y + 8 if hero else at(8))
        cv.draw.rectangle((tx, ty, tx + tile - 1, ty + tile - 1), fill=outline_ink, outline=a, width=2)
        inner = tile - 10
        if row['provider'] == 'grok':  # white on the dark tile
            art = bot_sprite('grok', inner // 2, inner // 2, '#f2f4f8')
            place_bot(cv.ink, art.resize((art.width * 2, art.height * 2), Image.Resampling.NEAREST),
                      (tx + 5, ty + 5, inner, inner))
        else:
            mascot(cv.ink, row["provider"], (tx - 4, ty - 4), pixel=True,
                   size=round(32 * sl.icon), box=tile + 8)
        lx = tx + tile + 6
        room = (225 - lx) if hero or len(wins) == 2 else (147 - lx)  # clear of the reset box
        cv.text((lx, ty + 1), fit_text(cv.draw, account_label(row), title(sl.txt(8)), room), title(sl.txt(8)), cream,
                stroke_width=1, stroke_fill=outline_ink)
        if len(wins) == 2:  # room for both windows: 5H above WEEK, on a dark plate over the scene
            body = (14, ty + tile + 8, 225, y + h - 8) if hero else (lx, ty + sl.txt(8) + 8, 225, y + h - 8)
            cv.draw.rectangle((body[0] - 4, body[1] - 3, body[2] + 4, body[3] + 3), fill=outline_ink, outline=a, width=2)
            window_lines(cv, row, wins, body, {
                'label': title, 'num': title, 'num_max': 22, 'ink': cream, 'dim': '#b9d2ff', 'old': '#ff9a9a',
                'gauge': lambda u, o: {'colors': band('retro', u or 0), 'gap': 2, 'track': '#19235f', 'empty': '#3a4ea8',
                                       'stale': o, 'shade': True, 'stepped': True}})
            continue
        text = number_text(used) + ('%' if used is not None else '')
        nx, ny = (14, ty + tile + 10) if hero else (lx, at(22))
        cv.text((nx, ny), text, title(sl.num(16)), cream, stroke_width=2, stroke_fill=outline_ink)
        py = ty + sl.txt(8) + 12 if hero else at(41)
        cv.text((lx, py), period + (' OLD' if old else ''), title(sl.txt(8)), '#ff9a9a' if old else '#b9d2ff',
                stroke_width=1, stroke_fill=outline_ink)
        end = nx + cv.draw.textlength(text, font=title(sl.num(16))) + 8
        bx0 = max(153, round(end)) if not hero else 128
        by0, by1 = (ny, ny + 31) if hero else (at(9), at(40))
        if hero and end > 120:  # a long number pushes the reset box under it
            by0, by1 = ny + sl.num(16) + 10, ny + sl.num(16) + 41
        cv.draw.rectangle((bx0, by0, 228, by1), fill=outline_ink, outline=a, width=2)
        if sl.count == 4:  # a short row: just the time, centred in its box
            cv.text((bx0 + 6, (by0 + by1) // 2 - 4), reset.upper(), title(8), cream)
        else:
            cv.text((bx0 + 6, by0 + 5), 'RESET IN', title(sl.txt(8) if bx0 < 160 else 8), '#a9bdf0')
            cv.text((bx0 + 6, by0 + 18), reset.upper(), title(sl.txt(8) if bx0 < 160 else 8), cream)
        gy = y + h - 25 if hero else at(51)
        gh = max(12, round(15 * min(sl.k, 1.3)))
        cv.draw.rectangle((10, gy, 229, gy + gh), fill=outline_ink)
        cv.draw.rectangle((12, gy + 2, 227, gy + gh - 2), outline='#3a4fb0')
        gauge(cv, (14, gy + 4, 225, gy + gh - 4), used, band('retro', used or 0), gap=2, track='#19235f',
              empty='#3a4ea8', stale=old, shade=True, stepped=True)
    return cv.finish()


def retro_dual_windows(row):
    """The 5-hour and the weekly window, None where missing. A window of another length (Codex `WINDOW`,
    a Grok budget) fills whichever is empty, so a reported value is never dropped."""
    by_label = {w['label']: w for w in row['windows']}
    rest = iter([w for w in row['windows'] if w['label'] not in ('5H', 'WEEK')])
    return by_label.get('5H') or next(rest, None), by_label.get('WEEK') or next(rest, None)


def render_retro_dual(snapshot):
    """Pixel Retro cards with both the 5-hour and the weekly window per account, not just the more used one."""
    outline_ink, cream, dim, old_ink = '#0a0d26', '#fff3d6', '#b9d2ff', '#ff9a9a'
    ground = {'claude': '#371428', 'codex': '#05201a', 'grok': '#120c33', 'copilot': '#0a3f5b', 'antigravity': '#050514'}
    cv = Canvas('#0a0f2c')
    rnd = random.Random(5)
    for _ in range(70):
        cv.back.point((rnd.randrange(0, SIZE), rnd.randrange(0, SIZE)), fill=rnd.choice(('#ffffff', '#b9c8ff', '#ffe9a8')))
    title = lambda s: face('press-start-2p.ttf', s)
    rows = overview_rows(snapshot)
    # One or two services get tall cards with the mascot; three get compact cards without it.
    #       card height, label (x, dy), first line dy, line pitch, bar dy, bar height
    full = 116, (57, 12), 50, 31, 18, 11
    compact = 76, (12, 6), 16, 28, 17, 8
    with_mascot = len(rows) < 3
    card_h, (label_x, label_dy), first, pitch, bar_dy, bar_h = full if with_mascot else compact
    gap = 4
    top = (SIZE - len(rows) * card_h - (len(rows) - 1) * gap) // 2
    for index, row in enumerate(rows):
        y = top + index * (card_h + gap)
        a, _ = ACCENT['retro'][row['provider']]
        cv.back.rectangle((6, y + 2, 233, y + card_h - 3), fill=ground[row['provider']])
        pixel_scene(cv, row['provider'], y)
        cv.back.rectangle((4, y, 235, y + card_h - 1), outline=outline_ink, width=2)
        cv.back.rectangle((6, y + 2, 233, y + card_h - 3), outline=a, width=2)
        for cx, cy in ((4, y), (234, y), (4, y + card_h - 2), (234, y + card_h - 2)):
            cv.back.rectangle((cx, cy, cx + 1, cy + 1), fill='#0a0f2c')
        if with_mascot:
            cv.draw.rectangle((11, y + 8, 50, y + 47), fill=outline_ink, outline=a, width=2)
            if row['provider'] == 'grok':
                cv.draw.rectangle((16, y + 13, 45, y + 42), fill='#d9ccff')
            mascot(cv.ink, row['provider'], (7, y + 4), pixel=True, size=32)
        cv.text((label_x, y + label_dy), account_label(row), title(8), cream, stroke_width=1, stroke_fill=outline_ink)
        if not row['windows']:  # LOGIN, WAIT, NO DATA ...: say why both lines are empty
            cv.text((229, y + label_dy), reading(row)[1], title(8), old_ink, anchor='ra', stroke_width=1, stroke_fill=outline_ink)
        old = row['status'] != 'ok'
        for k, (default_name, w) in enumerate(zip(('5H', 'WK'), retro_dual_windows(row))):
            # A window nobody reported: a dash, no reset time and an empty bar.
            name, used, number, right, right_ink, stale = default_name, None, '--', '', cream, False
            if w:
                used = max(0, min(100, w['used_percent']))
                name, number, right = quota_period(w), number_text(used) + '%', time_left(w.get('resets_at')).upper()
                if old:
                    right, right_ink, stale = 'OLD ' + right, old_ink, True
            by = y + first + k * pitch
            cv.text((12, by + 5), name, title(8), dim, stroke_width=1, stroke_fill=outline_ink)
            number_x = max(38, 12 + round(cv.draw.textlength(name, font=title(8))) + 10)  # clear of a long name
            cv.text((number_x, by), number, title(16), cream, stroke_width=2, stroke_fill=outline_ink)
            cv.text((229, by + 5), right, title(8), right_ink, anchor='ra', stroke_width=1, stroke_fill=outline_ink)
            bar_top = by + bar_dy
            cv.draw.rectangle((10, bar_top, 229, bar_top + bar_h), fill=outline_ink)
            cv.draw.rectangle((11, bar_top + 1, 228, bar_top + bar_h - 1), outline='#3a4fb0')
            gauge(cv, (14, bar_top + 3, 225, bar_top + bar_h - 3), used, band('retro', used or 0), gap=2, track='#19235f',
                  empty='#3a4ea8', stale=stale, shade=True, stepped=True)
    return cv.finish()


def render_hud(snapshot):
    cv = Canvas('#03080e')
    for g in range(0, SIZE, 12):
        color = '#0b1a28' if g % 48 == 0 else '#06111b'
        cv.back.line((g, 0, g, SIZE), fill=color)
        cv.back.line((0, g, SIZE, g), fill=color)
    chakra = lambda s, bold=True: face('chakra-petch-700.woff2' if bold else 'chakra-petch-500.woff2', s)
    rows = overview_rows(snapshot)
    for sl, row in zip(slots(len(rows)), rows):
        y, at, hero, h = sl.y, sl.at, sl.count == 1, sl.h
        a, a2 = ACCENT['hud'][row['provider']]
        wins = shown_windows(row, sl.count)
        used, period, old, reset = reading(row, wins[0] if wins else None)
        cut = 10
        frame = [(4, y), (235 - cut, y), (235, y + cut), (235, y + h - 1), (4 + cut, y + h - 1), (4, y + h - 1 - cut)]
        cv.back.polygon(frame, fill=mix('#06101a', a, .05))
        cv.draw.polygon(frame, outline=mix(a, '#1b3b58', .45))
        cv.glow.line(frame + [frame[0]], fill=rgb(a) + (150,), width=2)
        cv.draw.line((8, y + 4, 8, y + 12), fill=a, width=2)
        cv.draw.line((8, y + 4, 16, y + 4), fill=a, width=2)
        cv.draw.line((231, y + h - 5, 231, y + h - 13), fill=a, width=2)
        cv.draw.line((231, y + h - 5, 223, y + h - 5), fill=a, width=2)
        # HUD: the row's accent colour as a hologram: solid bot with every other line dimmed.
        bw, bh = round(21 * sl.icon), round(19 * sl.icon)
        bot = (11, y + 10 if hero else at(8), bw, bh)
        place_bot(cv.ink, scanlined(bot_sprite(row['provider'], bw, bh, a)), bot)
        place_bot(cv.bloom, bot_sprite(row['provider'], bw, bh, a), bot)
        note = '' if len(wins) == 2 else ('OLD' if old else '') if sl.count == 4 else period + (' OLD' if old else '')
        room = 228 - (bw + 17) - (cv.draw.textlength(note, font=chakra(sl.txt(10), False)) + 8 if note else 0)
        cv.text((bw + 17, bot[1]), fit_text(cv.draw, account_label(row), chakra(sl.txt(14)), room), chakra(sl.txt(14)), '#ffffff')
        if len(wins) == 2:  # room for both windows: 5H above WEEK
            body = (12, bot[1] + bh + 4, 228, y + h - 8) if hero else (bw + 17, bot[1] + sl.txt(14) + 6, 228, y + h - 8)
            window_lines(cv, row, wins, body, {
                'label': lambda z: chakra(z, False), 'num': chakra, 'num_max': 42, 'ink': '#ffffff', 'dim': '#8fadc6',
                'old': '#ff4d6a', 'num_args': {'glow': rgb(a) + (110,)},
                'gauge': lambda u, o: {'colors': band('hud', u or 0), 'gap': 3, 'shape': 'skew', 'skew': 4,
                                       'track': '#0c1c2b', 'empty': '#22476a', 'stale': o, 'glow': True}})
            continue
        cv.text((228, bot[1] + 1), note, chakra(sl.txt(10), False), '#ff4d6a' if old else '#8fadc6', anchor='ra')
        number = number_text(used)
        ny = bot[1] + bh + 14 if hero else at(25)
        cv.text((12, ny), number, chakra(sl.num(30)), '#ffffff', glow=rgb(a) + (110,))
        if used is not None:
            x = 12 + cv.draw.textlength(number, font=chakra(sl.num(30))) + 2
            cv.text((x, ny + round(12 * sl.big)), '%', chakra(sl.num(16)), a, glow=rgb(a) + (200,))
        mid = ny + round(5 * sl.big)
        cv.draw.line((150, mid, 150, mid + round(22 * sl.big)), fill='#22476a')
        if sl.count < 4:
            cv.spaced((228, mid), 'RESETS IN', chakra(sl.txt(7), False), '#6c8aa5', 1.4, anchor='ra')
            cv.text((228, mid + sl.txt(10)), reset, chakra(sl.txt(17)), '#ffffff', anchor='ra')
        else:  # four rows: just the time, clear of the gauge
            cv.text((228, mid - 2), reset, chakra(sl.txt(17)), '#ffffff', anchor='ra')
        gy = y + h - 20 if hero else at(60)
        gauge(cv, (12, gy, 228, gy + max(6, round(8 * min(sl.k, 1.4)))), used, band('hud', used or 0), gap=3,
              shape='skew', skew=4, track='#0c1c2b', empty='#22476a', stale=old, glow=True)
    return cv.finish(blur=2)


GB_DARKEST, GB_DARK, GB_LIGHT, GB_LIGHTEST = '#0f380f', '#306230', '#8bac0f', '#9bbc0f'
GB_PALETTE = [GB_DARKEST, GB_DARK, GB_LIGHT, GB_LIGHTEST]


def to_four_shades(image):
    """Snap every pixel to the nearest of the four LCD shades (the real Game Boy had only four)."""
    palette = Image.new('P', (1, 1))
    flat = [int(c[i:i + 2], 16) for c in GB_PALETTE for i in (1, 3, 5)]
    palette.putpalette(flat + [0] * (768 - len(flat)))
    return image.convert('RGB').quantize(palette=palette, dither=Image.Dither.NONE).convert('RGB')


def render_gameboy(data):
    cv = Canvas(GB_LIGHTEST)
    pixel = lambda size: face('press-start-2p.ttf', size)
    rows = overview_rows(data)
    for sl, row in zip(slots(len(rows), top=3, pitch=79, height=75), rows):
        y, at, hero, h = sl.y, sl.at, sl.count == 1, sl.h
        wins = shown_windows(row, sl.count)
        used, period, old, reset = reading(row, wins[0] if wins else None)  # used is None when nothing was reported
        cv.draw.rectangle((4, y, 235, y + h - 1), outline=GB_DARKEST, width=2)
        cv.draw.rectangle((7, y + 3, 232, y + h - 4), outline=GB_DARK, width=1)
        bw, bh = round(22 * sl.icon), round(18 * sl.icon)
        bot = (11, y + 8 if hero else at(7), bw, bh)
        place_bot(cv.ink, bot_sprite(row['provider'], bw, bh, GB_DARKEST, GB_LIGHTEST), bot)
        note = '' if len(wins) == 2 else ('OLD' if old else '') if sl.count == 4 else ('OLD ' if old else '') + period
        room = 229 - (bw + 16) - (cv.draw.textlength(note, font=pixel(sl.txt(8))) + 8 if note else 0)
        cv.text((bw + 16, bot[1] + 4), fit_text(cv.draw, account_label(row), pixel(sl.txt(8)), room), pixel(sl.txt(8)), GB_DARKEST)
        if len(wins) == 2:  # room for both windows: 5H above WEEK
            body = (12, bot[1] + bh + 6, 227, y + h - 7) if hero else (bw + 16, bot[1] + sl.txt(8) + 10, 227, y + h - 7)
            window_lines(cv, row, wins, body, {
                'label': pixel, 'num': pixel, 'num_max': 24, 'ink': GB_DARKEST, 'dim': GB_DARK, 'old': GB_DARK,
                'gauge': lambda u, o: {'colors': (GB_DARKEST, GB_DARK), 'gap': 2, 'track': GB_LIGHT, 'empty': GB_DARK,
                                       'stale': o}})
            continue
        cv.text((229, bot[1] + 4), note, pixel(sl.txt(8)), GB_DARK, anchor='ra')
        ny = bot[1] + bh + 16 if hero else at(31)
        cv.text((12, ny), number_text(used), pixel(sl.num(20)), GB_DARKEST)  # a dash, never a fake 0
        if used is not None:
            cv.text((12 + cv.draw.textlength(number_text(used), font=pixel(sl.num(20))) + 2, ny + round(8 * sl.big)), '%',
                    pixel(sl.num(10)), GB_DARKEST)
        ry = ny + sl.num(20) + 12 if hero else at(34)
        cv.text((229, ry), 'RESET', pixel(sl.txt(7)), GB_DARK, anchor='ra')
        cv.text((229, ry + sl.txt(11)), reset, pixel(sl.txt(8)), GB_DARKEST, anchor='ra')
        gy = y + h - 17 if hero else at(58)
        gauge(cv, (12, gy, 227, gy + max(6, round(8 * min(sl.k, 1.4)))), used, (GB_DARKEST, GB_DARK), gap=2,
              track=GB_LIGHT, empty=GB_DARK, stale=old)
    return to_four_shades(cv.finish())


SYS_BLACK, SYS_WHITE = (0, 0, 0), (255, 255, 255)
SYS_MENUS = ((30, 'FILE'), (72, 'EDIT'), (114, 'VIEW'), (156, 'SPECIAL'))  # where each menu's title starts
SYS_EMBLEM = ('..#.....#..', '...#...#...', '....#.#....', '.....#.....', '###########', '###########',
              '##......#.#', '##......###', '##......#.#', '##......###', '###########', '###########')


# Original proportional menu lettering. Each integer is one scanline, most significant ink bit at left.
SYS_MENU_FONT = {
    'F': (63, 48, 48, 48, 62, 48, 48, 48, 48),
    'E': (63, 48, 48, 48, 62, 48, 48, 48, 63),
    'V': (99, 99, 99, 99, 54, 54, 54, 28, 8),
    'S': (30, 51, 48, 48, 30, 3, 3, 51, 30),
    'G': (30, 51, 48, 48, 55, 51, 51, 51, 30),
    'a': (14, 3, 15, 27, 27, 15),
    'c': (15, 24, 24, 24, 24, 15),
    'd': (3, 3, 3, 15, 27, 27, 27, 27, 15),
    'e': (14, 27, 31, 24, 24, 15),
    'i': (3, 3, 0, 3, 3, 3, 3, 3, 3),
    'l': (3,) * 9,
    'n': (30, 27, 27, 27, 27, 27),
    'o': (14, 27, 27, 27, 27, 14),
    'p': (30, 27, 27, 27, 27, 30, 24, 24),
    's': (15, 24, 14, 3, 3, 30),
    't': (12, 12, 31, 12, 12, 12, 12, 7),
    'w': (99, 99, 107, 107, 62, 54),
    'y': (27, 27, 27, 27, 27, 15, 3, 14),
}


@functools.lru_cache(maxsize=None)
def sys_menu_title(name):
    lines = [''] * 11
    for letter in name.title():
        glyph = SYS_MENU_FONT[letter]
        width = max(glyph).bit_length()
        top = 3 if letter in 'py' else 9 - len(glyph)
        for y in range(len(lines)):
            bits = glyph[y - top] if top <= y < top + len(glyph) else 0
            lines[y] += format(bits, f'0{width}b').replace('1', '#') + '.'
    return tuple(lines)


def sys_menu_bar(draw, menus):
    sys_put(draw, 10, 1, sys_art('menu-emblem', SYS_EMBLEM), opaque=False)
    for start, name in menus:
        sys_bitmap(draw, start, 2, sys_menu_title(name))


def sys_pattern(level, x, y):
    """1-bit fill patterns, lighter to darker: 25%, 50%, 75%, solid (the usage level shows as density)."""
    if level == 0:
        return x % 2 == 0 and y % 2 == 0
    if level == 1:
        return (x + y) % 2 == 0
    if level == 2:
        return not (x % 2 == 0 and y % 2 == 1)
    return True


def sys_fill(draw, box, level):
    x0, y0, x1, y1 = box
    draw.point([(x, y) for x in range(x0, x1 + 1) for y in range(y0, y1 + 1) if sys_pattern(level, x, y)], fill=SYS_BLACK)


def sys_gauge(draw, box, used, old):
    """Ten 10% cells, each a black outline; filled with the level's pattern, hatched when old, dotted when unknown."""
    x0, y0, x1, y1 = box
    gap = 2
    cell = (x1 - x0 + 1 - 9 * gap) / 10
    level = None if used is None else 0 if used < 50 else 1 if used < 80 else 2 if used < 90 else 3
    for i in range(10):
        a, b = round(x0 + i * (cell + gap)), round(x0 + i * (cell + gap) + cell) - 1
        if used is None:
            draw.point([(x, y) for x in range(a, b + 1) for y in (y0, y1) if x % 2 == 0] +
                       [(x, y) for x in (a, b) for y in range(y0, y1 + 1) if y % 2 == 0], fill=SYS_BLACK)
            continue
        draw.rectangle((a, y0, b, y1), outline=SYS_BLACK, fill=SYS_WHITE)
        part = max(0.0, min(1.0, used / 10 - i))
        if part > 0:
            end = a + 1 + round((b - a - 2) * part) - 1
            if end >= a + 1:
                sys_fill(draw, (a + 1, y0 + 1, end, y1 - 1), level)
                if old:  # an old reading: white diagonal gaps through the fill
                    draw.point([(x, y) for x in range(a + 1, end + 1) for y in range(y0 + 1, y1) if (x + y) % 4 == 0],
                               fill=SYS_WHITE)


def sys_arrow(draw, box, direction):
    """A scroll arrow box: a small outlined triangle pointing up, down, left or right."""
    x0, y0, x1, y1 = box
    draw.rectangle(box, outline=SYS_BLACK, fill=SYS_WHITE)
    cx, cy = (x0 + x1) // 2, (y0 + y1) // 2
    points = {'up': [(cx, cy - 3), (cx + 3, cy + 2), (cx - 3, cy + 2)],
              'down': [(cx, cy + 3), (cx + 3, cy - 2), (cx - 3, cy - 2)],
              'left': [(cx - 3, cy), (cx + 2, cy - 3), (cx + 2, cy + 3)],
              'right': [(cx + 3, cy), (cx - 2, cy - 3), (cx - 2, cy + 3)]}[direction]
    draw.polygon(points, outline=SYS_BLACK)


def sys_window(draw, box, title, info=None, hscroll=False):
    """A window: drop shadow, black frame, a striped title bar with a close box and the title on a white plate,
    an optional info bar (three fields, like a disk window's item count and space), a vertical scroll bar and,
    with `hscroll`, a horizontal one with the size box. Returns the content box."""
    from token_tv.display import pixel_text
    x0, y0, x1, y1 = box
    draw.rectangle((x0 + 2, y0 + 2, x1 + 2, y1 + 2), fill=SYS_BLACK)
    draw.rectangle(box, fill=SYS_WHITE, outline=SYS_BLACK)
    bar = y0 + 18
    for y in range(y0 + 4, bar - 2, 2):
        draw.line((x0 + 3, y, x1 - 3, y), fill=SYS_BLACK)
    draw.line((x0, bar, x1, bar), fill=SYS_BLACK)
    draw.rectangle((x0 + 8, y0 + 4, x0 + 20, y0 + 14), fill=SYS_WHITE)
    draw.rectangle((x0 + 10, y0 + 5, x0 + 18, y0 + 13), outline=SYS_BLACK, fill=SYS_WHITE)
    width = len(title) * 12 - 2
    cx = (x0 + x1) // 2
    draw.rectangle((cx - width // 2 - 6, y0 + 3, cx + width // 2 + 6, bar - 2), fill=SYS_WHITE)
    pixel_text(draw, (cx, y0 + 3), title, scale=2, color=SYS_BLACK, align='center')
    top = bar + 1
    if info:
        left, middle, right = info
        # Keep the centre field clear of both neighbours, even with OLD or long resets.
        if (len(left) + len(middle) + len(right) + 2) * 6 > x1 - x0 - 10:
            right = ''
        middle_x = max(x0 + 6 + 6 * len(left) + 5, cx - len(middle) * 3)
        middle_x = min(middle_x, x1 - 6 - 6 * (len(right) + len(middle)) - 5)
        pixel_text(draw, (x0 + 6, top + 3), left, color=SYS_BLACK)
        pixel_text(draw, (middle_x, top + 3), middle, color=SYS_BLACK)
        pixel_text(draw, (x1 - 6, top + 3), right, color=SYS_BLACK, align='right')
        draw.line((x0, top + 12, x1, top + 12), fill=SYS_BLACK)
        draw.line((x0, top + 14, x1, top + 14), fill=SYS_BLACK)
        top += 15
    sb = 11
    low = y1 - sb if hscroll else y1
    draw.rectangle((x1 - sb, top - 1, x1, low), outline=SYS_BLACK, fill=SYS_WHITE)
    sys_arrow(draw, (x1 - sb, top - 1, x1, top - 1 + sb), 'up')
    sys_arrow(draw, (x1 - sb, low - sb, x1, low), 'down')
    if hscroll:
        draw.rectangle((x0, y1 - sb, x1 - sb, y1), outline=SYS_BLACK, fill=SYS_WHITE)
        sys_arrow(draw, (x0, y1 - sb, x0 + sb, y1), 'left')
        sys_arrow(draw, (x1 - 2 * sb, y1 - sb, x1 - sb, y1), 'right')
        draw.rectangle((x1 - sb, y1 - sb, x1, y1), outline=SYS_BLACK, fill=SYS_WHITE)  # the size box
        draw.rectangle((x1 - sb + 2, y1 - sb + 2, x1 - 4, y1 - 4), outline=SYS_BLACK)
        draw.rectangle((x1 - sb + 4, y1 - sb + 4, x1 - 2, y1 - 2), outline=SYS_BLACK, fill=SYS_WHITE)
    return x0 + 6, top + 3, x1 - sb - 5, low - 4


def sys_bot(image, provider, box, ink=SYS_BLACK, detail=SYS_WHITE):
    x, y, w, h = box
    sprite = bot_sprite(provider, w, h, ink, detail)
    image.paste(sprite, (x + (w - sprite.width) // 2, y + (h - sprite.height) // 2), sprite)


def sys_icon_label(draw, cx, y, text, selected=False):
    """A desktop icon's name on its own plate: white, or black with white letters when selected."""
    from token_tv.display import pixel_text
    width = len(text) * 6 - 1
    draw.rectangle((cx - width // 2 - 2, y - 1, cx + width // 2 + 2, y + 8), fill=SYS_BLACK if selected else SYS_WHITE)
    pixel_text(draw, (cx, y), text, color=SYS_WHITE if selected else SYS_BLACK, align='center')


def sys_desktop(image, draw, provider):
    """The right edge of the desk: the service's bot as a selected volume, a hard drive and the trash."""
    from token_tv.display import SHORT_NAME
    cx = 213
    draw.rectangle((197, 23, 229, 49), fill=SYS_WHITE)
    sys_bot(image, provider, (199, 25, 28, 22))
    sys_icon_label(draw, cx, 53, SHORT_NAME.get(provider, provider.upper())[:6], selected=True)
    sys_desk_icon(draw, sys_art('hard-drive', SYS_DRIVE), 122)
    sys_icon_label(draw, cx, 126, 'DISK')
    sys_desk_icon(draw, sys_art('trash-empty', SYS_TRASH), 202)
    sys_icon_label(draw, cx, 206, 'TRASH')


def sys_info(row, wins):
    """The info bar's three fields, like a disk window's 'items · in disk · available'."""
    if not wins:
        return reading(row, None)[1], '', '0 WINDOWS'
    fields = []
    for value in wins:
        used, period, old, reset = reading(row, value)
        fields.append(f"{period} {number_text(used)}{'%' if used is not None else ''}{' OLD' if old else ''}")
    if len(wins) == 1:
        reset = reading(row, wins[0])[3]
        fields.append('RESET ' + reset.replace(' ', '') if reset != '--' else '')
    total = len(row['windows'])
    return fields[0], fields[1], f"{total} WINDOW{'S' if total != 1 else ''}"


def render_system2(snapshot):
    """A 1-bit desktop: a dithered grey desk, a menu bar, and a window per account with a striped title bar."""
    from token_tv.display import fit_pixel, pixel_text
    image = Image.new('RGB', (SIZE, SIZE), SYS_WHITE)
    draw = ImageDraw.Draw(image)
    sys_fill(draw, (0, 0, SIZE - 1, SIZE - 1), 1)
    draw.rectangle((0, 0, SIZE - 1, 13), fill=SYS_WHITE)
    draw.line((0, 14, SIZE, 14), fill=SYS_BLACK)
    sys_menu_bar(draw, SYS_MENUS)
    rows = overview_rows(snapshot)
    for sl, row in zip(slots(len(rows), top=20, pitch=74, height=70), rows):
        y, h, count = sl.y, sl.h, sl.count
        wins = shown_windows(row, count)
        if count == 1:  # one account: a big window, and the desk's icons beside it
            sys_desktop(image, draw, row['provider'])
            box = (5, 20, 184, 235)
        else:
            box = (5, y, 232, y + h - 3)
        title = fit_pixel(account_label(row), 2, box[2] - box[0] - 60)
        cx0, cy0, cx1, cy1 = sys_window(draw, box, title, info=sys_info(row, wins) if count <= 2 else None,
                                         hscroll=count <= 2)
        icon = round(26 * sl.icon) if count in (2, 3) else 0
        if icon:
            sys_bot(image, row['provider'], (cx0, cy0 + 2, icon, round(icon * .85)))
        x0 = cx0 + icon + 8 if icon else cx0
        if len(wins) == 2:  # room for both windows: 5H above WEEK
            line = (cy1 - cy0) / 2
            big = count == 1
            scale, gh = (3, 8) if big else (2, 5)
            block = 7 * scale + 4 + gh
            for i, value in enumerate(wins):
                used, period, old, reset = reading(row, value)
                ly = round(cy0 + i * line + (line - block) / 2)
                label = period + (' OLD' if old else '')
                number = number_text(used) + ('%' if used is not None else '')
                reset = reset.replace(' ', '')
                small = 2 if big and (len(label) + len(reset)) * 12 + len(number) * 18 + 8 <= cx1 - x0 else 1
                pixel_text(draw, (x0, ly + 7 * (scale - small)), label, scale=small, color=SYS_BLACK)
                nx = x0 + (len(label) * 6 + 2) * small + 4
                pixel_text(draw, (nx, ly), number, scale=scale, color=SYS_BLACK)
                pixel_text(draw, (cx1, ly + 7 * (scale - small)), reset, scale=small, color=SYS_BLACK,
                           align='right')
                gy = ly + 7 * scale + 4
                sys_gauge(draw, (x0, gy, cx1, gy + gh), used, old)
            continue
        used, period, old, reset = reading(row, wins[0] if wins else None)
        number = number_text(used) + ('%' if used is not None else '')
        if count == 1:  # one window, room to spare: the number, the gauge, then when it resets
            pixel_text(draw, (cx0, cy0 + 8), number, scale=5, color=SYS_BLACK)
            label = period + (' OLD' if old else '')
            pixel_text(draw, (cx1, cy0 + 46), label, scale=1, color=SYS_BLACK, align='right')
            gy = cy0 + 8 + 35 + 14
            sys_gauge(draw, (cx0, gy, cx1, gy + 12), used, old)
            if used is not None and reset != '--':
                pixel_text(draw, (cx0, gy + 28), 'RESETS IN', scale=2, color=SYS_BLACK)
                pixel_text(draw, (cx0, gy + 48), reset.replace(' ', ''), scale=3, color=SYS_BLACK)
            continue
        scale, small = (3, 2) if count < 4 else (2, 1)
        pixel_text(draw, (x0, cy0 + 2), number, scale=scale, color=SYS_BLACK)
        side = period + (' OLD' if old else '') + (' ' + reset.replace(' ', '') if used is not None and reset != '--' else '')
        if x0 + (len(number) * 6 - 1) * scale + 8 > cx1 - (len(side) * 6 - 1) * small:
            small = 1  # a long side note steps down a size rather than run into the number
        pixel_text(draw, (cx1, cy0 + 2 + 7 * (scale - small)), side, scale=small, color=SYS_BLACK, align='right')
        gh = 7 if count < 4 else 5
        sys_gauge(draw, (cx0, cy1 - gh, cx1, cy1), used, old)
    sys_moments(image, draw, snapshot, rows)
    return image


# --- System 2's moments: Claude Code's, as classic desktop moments ------------------------------------------------

SYS_WINDOW_LENGTH = {'5H': 5 * 3600, 'WEEK': 7 * 86400}
SYS_FRESH = 3 * 60  # a window that began this recently has just come back: the happy computer


def sys_claude_moment(rows):
    """(the moment on Claude's rows or None, Claude Code's thinking word or None)."""
    for row in rows:
        if row.get('provider') == 'claude' and (row.get('moment') or row.get('word')):
            return row.get('moment'), row.get('word')
    return None, None


def sys_fresh_window(snapshot, rows):
    """The row whose limit has just come back (a 5-hour or weekly window whose reset is nearly its whole length
    away), or None."""
    import time
    now = snapshot.get('pace_at') or time.time()
    for row in rows:
        if row.get('status') != 'ok':
            continue
        for value in row.get('windows', []):
            length, at = SYS_WINDOW_LENGTH.get(value.get('label')), value.get('resets_at')
            if length and at and at - now >= length - SYS_FRESH:
                return row
    return None


def sys_dialog(draw, box):
    """An alert box: white, a black frame, a drop shadow and an inner frame three pixels in."""
    x0, y0, x1, y1 = box
    draw.rectangle((x0 + 2, y0 + 2, x1 + 2, y1 + 2), fill=SYS_BLACK)
    draw.rectangle(box, fill=SYS_WHITE, outline=SYS_BLACK)
    draw.rectangle((x0 + 3, y0 + 3, x1 - 3, y1 - 3), outline=SYS_BLACK, width=2)


def sys_button(draw, box, text, default=False):
    """A rounded push button; the default one wears a heavy ring around it."""
    from token_tv.display import pixel_text
    x0, y0, x1, y1 = box
    if default:
        draw.rounded_rectangle((x0 - 3, y0 - 3, x1 + 3, y1 + 3), radius=7, outline=SYS_BLACK, width=2)
    draw.rounded_rectangle(box, radius=5, outline=SYS_BLACK, fill=SYS_WHITE)
    pixel_text(draw, ((x0 + x1) // 2, (y0 + y1) // 2 - 3), text, color=SYS_BLACK, align='center')


def sys_icon(draw, x, y, rows):
    """An icon on the desk: its ink in black over its mask in white (everything the outline closes in), so the desk's
    grey never shows through it, as the classic desktop draws them."""
    h, w = len(rows), len(rows[0])
    outside, stack = set(), [(c, r) for c in range(w) for r in (0, h - 1)] + [(c, r) for r in range(h) for c in (0, w - 1)]
    while stack:  # what the outside reaches without crossing ink
        c, r = stack.pop()
        if (c, r) in outside or not (0 <= c < w and 0 <= r < h) or rows[r][c] == '#':
            continue
        outside.add((c, r))
        stack += [(c + 1, r), (c - 1, r), (c, r + 1), (c, r - 1)]
    draw.point([(x + c, y + r) for r in range(h) for c in range(w) if rows[r][c] != '#' and (c, r) not in outside],
               fill=SYS_WHITE)
    sys_bitmap(draw, x, y, rows)


def sys_bitmap(draw, x, y, rows, scale=1):
    for yy, line in enumerate(rows):
        for xx, bit in enumerate(line):
            if bit == '#':
                draw.rectangle((x + xx * scale, y + yy * scale, x + xx * scale + scale - 1, y + yy * scale + scale - 1),
                               fill=SYS_BLACK)


SYS_CAUTION = ('.....##.....', '....#..#....', '....#..#....', '...#.##.#...', '...#.##.#...', '..#..##..#..',
               '..#..##..#..', '.#...##...#.', '.#........#.', '#....##....#', '#....##....#', '############')


# The desk's 1-bit icons and alerts' pictures, original drawings in the spirit of mid-80s desktops (drawn from shapes,
# not traced): a drive, a wire basket, a cartoon bomb, an hourglass.
SYS_DRIVE = ('................................', '................................', '................................',
             '................................', '................................', '................................',
             '....#########################...', '...#.........................#..', '...#..........................#.',
             '..#...........................#.', '.###############################', '.#.............................#',
             '.#.............................#', '.#.............................#', '.#...##################..###...#',
             '.#...##################..###...#', '.#...##################..###...#', '.#.............................#',
             '.#.............................#', '.#.............................#', '.#.............................#',
             '.#...#..#..#..#..#..#..#..#....#', '.#...#..#..#..#..#..#..#..#....#', '.#...#..#..#..#..#..#..#..#....#',
             '.#...#..#..#..#..#..#..#..#....#', '.#...#..#..#..#..#..#..#..#....#', '.#.............................#',
             '.#.............................#', '.###############################', '..#############################.',
             '................................', '................................') + ('#...#......................#...#',) * 16 + ('.##############################.',)
SYS_BOMB = ('..........................#.#.#', '...........................###.', '........................####.##',
            '.........................#.###.', '......................#..##.#.#', '.....................####...#..',
            '....................#####...#..', '..................########.....', '.................##########....',
            '...........###############.....', '........#################......', '.......#################.......',
            '......#################........', '.....#####..############.......', '....#####...#############......',
            '...#####..################.....', '...####..#################.....', '..####..###################....',
            '..####..###################....', '..#########################....', '..#########################....',
            '..#########################....', '..#########################....', '..#########################....',
            '...#######################.....', '...#######################.....', '....#####################......',
            '.....###################.......', '......#################........', '.......###############.........',
            '........#############..........', '...........#######.............')
SYS_HOURGLASS = ('###########', '.#########.', '..#######..', '...#####...', '....###....', '.....#.....',
                 '.....#.....', '....#.#....', '...#...#...', '..#.....#..', '.#.......#.', '###########')
SYS_HOURGLASS_STEPS = (  # its sand running from the top bulb to the bottom, for the thinking animation
    ('###########', '.#########.', '..#######..', '...#####...', '....###....', '.....#.....', '.....#.....', '....#.#....', '...#...#...', '..#.....#..', '.#.......#.', '###########'),
    ('###########', '.#########.', '..#######..', '...#####...', '....###....', '.....#.....', '.....#.....', '....###....', '...#...#...', '..#.....#..', '.#.......#.', '###########'),
    ('###########', '.#.......#.', '..#######..', '...#####...', '....###....', '.....#.....', '.....#.....', '....#.#....', '...#.#.#...', '..#.....#..', '.#########.', '###########'),
    ('###########', '.#.......#.', '..#.....#..', '...#####...', '....###....', '.....#.....', '.....#.....', '....#.#....', '...#...#...', '..#######..', '.#########.', '###########'),
    ('###########', '.#.......#.', '..#.....#..', '...#####...', '....###....', '.....#.....', '.....#.....', '....###....', '...#...#...', '..#######..', '.#########.', '###########'),
    ('###########', '.#.......#.', '..#.....#..', '...#####...', '....###....', '.....#.....', '.....#.....', '....#.#....', '...#.#.#...', '..#######..', '.#########.', '###########'),
    ('###########', '.#.......#.', '..#.....#..', '...#...#...', '....###....', '.....#.....', '.....#.....', '....#.#....', '...#####...', '..#######..', '.#########.', '###########'),
    ('###########', '.#.......#.', '..#.....#..', '...#...#...', '....#.#....', '.....#.....', '.....#.....', '....###....', '...#####...', '..#######..', '.#########.', '###########'))
SYS_TRASH = ('........................', '........................', '########################',
             '#......................#', '########################', '.#.#....#....#....#...#.',
             '.##.#..#.#..#.#..#.#..#.', '.#...##...##...##...###.', '.#...##...##...##...###.',
             '.##.#..#.#..#.#..#.#..#.', '..##....#....#....#..#..', '..#.#..#.#..#.#..#.#.#..',
             '..#..##...##...##...##..', '..#..##...##...##...##..', '..#.#..#.#..#.#..#.#.#..',
             '..##....#....#....#..#..', '..#.#..#.#..#.#..#.#.#..', '..#..##...##...##...##..',
             '..#..##...##...##...##..', '...##..#.#..#.#..#.##...', '...#....#....#....#.#...',
             '...##..#.#..#.#..#.##...', '...#.##...##...##...#...', '...#.##...##...##...#...',
             '...##..#.#..#.#..#.##...', '...#....#....#....#.#...', '...##..#.#..#.#..#.##...',
             '....###...##...##..#....', '....###...##...##..#....', '....#..#.#..#.#..#.#....',
             '....#...#....#....##....', '....################....')
SYS_TRASH_FULL = (  # the basket with crumpled paper rising out of it
    '..............###.......', '....#####...##...##.....', '...#.....#..#.....#.....',
    '..#.......##..##...#....', '.#.........#.#....###...', '.#...##...###...##...##.',
    '.#.##...##...##.#.....#.', '.#.....##.....##..##...#', '.#.....#..##...#.#.....#',
    '..#....#.#.....#....#..#', '...#...#....#..##.....#.', '########################',
    '#......................#', '########################', '.#.#....#....#....#...#.',
    '.##.#..#.#..#.#..#.#..#.', '.#...##...##...##...###.', '.#...##...##...##...###.',
    '.##.#..#.#..#.#..#.#..#.', '..##....#....#....#..#..', '..#.#..#.#..#.#..#.#.#..',
    '..#..##...##...##...##..', '..#..##...##...##...##..', '..#.#..#.#..#.#..#.#.#..',
    '..##....#....#....#..#..', '..#.#..#.#..#.#..#.#.#..', '..#..##...##...##...##..',
    '..#..##...##...##...##..', '...##..#.#..#.#..#.##...', '...#....#....#....#.#...',
    '...##..#.#..#.#..#.##...', '...#.##...##...##...#...', '...#.##...##...##...#...',
    '...##..#.#..#.#..#.##...', '...#....#....#....#.#...', '...##..#.#..#.#..#.##...',
    '....###...##...##..#....', '....###...##...##..#....', '....#..#.#..#.#..#.#....',
    '....#...#....#....##....', '....################....')


def sys_alert_needs(draw, level):
    """Claude Code is waiting on you: a caution alert with OK and Cancel; longer waits say so louder."""
    from token_tv.display import pixel_text
    sys_dialog(draw, (22, 70, 217, 168))
    sys_bitmap(draw, 34, 84, SYS_CAUTION, 2)
    lines = {2: ('STILL WAITING...', 'CLAUDE IS PAUSED.'), 3: ('HEY!', 'CLAUDE NEEDS AN ANSWER.')}.get(
        level, ('CLAWD NEEDS YOU.', 'ALLOW THIS ACTION?'))
    pixel_text(draw, (66, 88), lines[0], scale=1 if len(lines[0]) > 12 else 2, color=SYS_BLACK)
    pixel_text(draw, (66, 108), lines[1], color=SYS_BLACK)
    sys_button(draw, (66, 138, 126, 156), 'CANCEL')
    sys_button(draw, (144, 138, 204, 156), 'OK', default=True)


def sys_alert_bomb(draw):
    """A tool call failed: the system error alert, bomb and all."""
    from token_tv.display import pixel_text
    sys_dialog(draw, (18, 76, 221, 164))
    sys_put(draw, 27, 88, sys_art('bomb', SYS_BOMB), opaque=False)
    pixel_text(draw, (64, 92), 'SORRY, A SYSTEM ERROR', color=SYS_BLACK)
    pixel_text(draw, (64, 104), 'OCCURRED.', color=SYS_BLACK)
    pixel_text(draw, (64, 120), 'ID = 02', color=SYS_BLACK)
    sys_button(draw, (140, 138, 204, 154), 'RESTART', default=True)


# 'hello' in an original looping script (one pen stroke along points chosen for it, then a full stop): 180x76, each
# row as hex, its first SYS_HELLO_W bits the pixels left to right.
SYS_HELLO_W = 180
SYS_HELLO = (
    '0000007f8000000000000001f8001f800000000000000',
    '000001ffe000000000000007fe007fe00000000000000',
    '000003fff00000000000000fff00fff00000000000000',
    '000007fff80000000000001fff81fff80000000000000',
    '00000ffffc0000000000003fffc3fffc0000000000000',
    '00001ffffc0000000000007fffe7fffe0000000000000',
    '00001ffffe0000000000007fffe7fffe0000000000000',
    '00003ff1fe000000000000ffdfeffdfe0000000000000',
    '00003fc1fe000000000000ff0feff0fe0000000000000',
    '00007fc0ff000000000000ff0ffff0ff0000000000000',
    '00007f80ff000000000001fe0fffe0ff0000000000000',
    '00007f80ff000000000001fe0fffe0ff0000000000000',
    '00007f007f000000000001fc0fffc0ff0000000000000',
    '0000ff00ff000000000001fc0fffc0ff0000000000000',
    '0000ff00ff000000000001fc0fffc0fe0000000000000',
    '0000fe00ff000000000003fc0fffc0fe0000000000000',
    '0000fe00fe000000000003fc0fffc0fe0000000000000',
    '0001fe01fe000000000003f81fff81fe0000000000000',
    '0001fe01fe000000000003f81fff81fe0000000000000',
    '0001fe03fc000000000003f81fff81fc0000000000000',
    '0001fc03fc000000000003f81fff81fc0000000000000',
    '0001fc07f8000000000003f83fff83fc0000000000000',
    '0001fc07f8000000000007f83fff83fc0000000000000',
    '0003fc0ff8000000000007f83fff83f80000000000000',
    '0003fc0ff0000000000007f03fff07f80000000000000',
    '0003f81ff0000000000007f07fff07f80000000000000',
    '0003f81fe0000000000007f07fff07f80000000000000',
    '0003f83fe0000000000007f07f7f07f00000000000000',
    '0003f83fc0000000000007f0ff7f0ff00000000000000',
    '0003f87fc0000000000007f0ff7f0ff00000000000000',
    '0003f87f80000000000007f1fe7f1fe00000000000000',
    '0003f8ff8000000000000ff1feff1fe00000000000000',
    '0007f8ff000000007e000ff1fcff1fc00000000000000',
    '0007f9ff00000001ff800ff3fcff3fc00000000000000',
    '0007f3fe00000003ffc00fe3fcfe3fc00003800000000',
    '0007f3fc00000007ffe00fe3fcfe3fc0001ff00000000',
    '0007f7f80000000ffff00fe7f8fe7f80007ffc0000000',
    '0007f7fff000001ffff80feff8fe7f8000ffff80fc000',
    '0007fffff800003ffff80feff0feff0001fffffffe000',
    '0007fffffc00003ffffc0feff0feff0007ffffffff000',
    '0007fffffe00007fc3fc0fffe0fefe000fffffffff000',
    '0007ffffff00007f83fc0fffe0fffe001fffffffff000',
    '000fffffff8000ff03fc0fffc0fffe003ffffffffe000',
    '000fffffffc000ff03fc0fffc0fffc007ffffffffc000',
    '000ffffc7fc001fe07f80fff80fffc007ffe0fffc0000',
    '000ffff01fe001fe07f80fff80fff800fff80ffc00000',
    '000fffe01fe001fc0ff80fff80fff801ffe007f800000',
    '000fffe00ff003fc1ff00fff00fff001ffc003fc00000',
    '000fffc00ff003fc1ff00ffe00fff003ff8003fc00000',
    '000fffc007f003fc3fe00ffe00ffe003ff0001fc00000',
    '000fff8007f003f87fc00ffc00ffe003ff0001fc00000',
    '001fff0007f003fdffc00ffc00ffc003ff0001fc00000',
    '001fff0007f003ffff800ffc00ffc007fe0001fc00000',
    '003fff0007f003ffff000ff800ffc007fe0001fc00000',
    '007ffe0007f001fffc000ff000ff8007fe0001fc00000',
    '01fffe000ff001fff8001ff000ff800ffe0003fc00000',
    '03fffe000ff001fff0001fe000ff000ffe0003fc00000',
    '07fffc000ff001ffe0003ff001ff001ffe0003fc00000',
    '0ffffc000fe001ffc0007ff001ff001ffe0003f800000',
    '3ffffc000fe007ff8000fff003ff003fff0007f800000',
    '7ffffc000fe00fff0000fff807ff807fff0007f8001e0',
    'fffff8000ff01fff8001fff807ff80ffff800ff0003f0',
    'ffdff8000ff07fffc007fffc0fffc1ffffe01ff0007f8',
    'ff9ff80007f8fffffc1ffffe3fffe3ff3ff07ff000ffc',
    'ff1ff80007fffffffffffffffffffffe1fffffe000ffc',
    'fc1ff00007ffffdffffff9ffffdffffc0fffffc000ffc',
    'f81ff00003ffff0ffffff0ffffcffff807ffff8000ffc',
    '701ff00001fffe07ffffe07fff87fff003ffff00007f8',
    '001fe00000fff803ffff803fff03ffe001fffe00003f0',
    '000fe000007ff000ffff001ffc01ffc000fff800001e0',
    '0007c000003fc0001ffc000ff800ff00003ff00000000',
    '000380000007000000000001c0001c000007800000000',
    '000000000000000000000000000000000000000000000',
    '000000000000000000000000000000000000000000000',
    '000000000000000000000000000000000000000000000',
    '000000000000000000000000000000000000000000000',
)


SYS_HELLO_ROWS = tuple(bin(int(row, 16))[2:].zfill(len(row) * 4)[:SYS_HELLO_W].replace('0', '.').replace('1', '#')
                       for row in SYS_HELLO)


# A limit came back: the whole screen becomes a paint program's window with hello written on its canvas, as on
# the paint programs of mid-80s desks.
SYS_PAINT_MENUS = ((26, 'FILE'), (62, 'EDIT'), (98, 'GOODIES'), (152, 'FONT'), (188, 'STYLE'))
SYS_PATTERNS = (  # the pattern palette: each a test on (x, y) over an 8x8 tile
    lambda x, y: True, lambda x, y: (x + y) % 2 == 0, lambda x, y: x % 2 == 0 and y % 2 == 0,
    lambda x, y: not (x % 2 == 0 and y % 2 == 1), lambda x, y: y % 2 == 0, lambda x, y: x % 2 == 0,
    lambda x, y: (x + y) % 4 == 0, lambda x, y: (x - y) % 4 == 0, lambda x, y: y % 4 == 0 or (x + (y // 4) * 4) % 8 == 0,
    lambda x, y: x % 4 == 0 and y % 4 == 0, lambda x, y: (x % 4 == 0) != (y % 4 == 0), lambda x, y: (x * y) % 5 == 1,
    lambda x, y: (x + y) % 3 == 0, lambda x, y: x % 3 == 0 or y % 3 == 0, lambda x, y: (x // 2 + y // 2) % 2 == 0,
    lambda x, y: y % 3 == 0, lambda x, y: (x % 8 < 4) == (y % 8 < 4), lambda x, y: False,
)


def sys_tool(draw, box, tool, selected=False):
    """One tool of the palette, drawn small: its cell, and the cell inverted when it is the one in hand."""
    x0, y0, x1, y1 = box
    ink, paper = (SYS_WHITE, SYS_BLACK) if selected else (SYS_BLACK, SYS_WHITE)
    draw.rectangle(box, fill=paper, outline=SYS_BLACK)
    a, b, c, d = x0 + 3, y0 + 3, x1 - 3, y1 - 3
    if tool == 'marquee':
        draw.point([(x, y) for x in range(a, c + 1) for y in (b, d) if x % 2 == 0] +
                   [(x, y) for x in (a, c) for y in range(b, d + 1) if y % 2 == 0], fill=ink)
    elif tool == 'lasso':
        draw.ellipse((a, b, c, d - 3), outline=ink)
        draw.line((a + 2, d - 3, a + 1, d), fill=ink)
    elif tool == 'hand':
        draw.rectangle((a + 1, b + 3, c - 1, d), outline=ink)
        for x in range(a + 1, c, 2):
            draw.line((x, b, x, b + 3), fill=ink)
    elif tool == 'text':
        from token_tv.display import pixel_text
        pixel_text(draw, ((a + c) // 2, b), 'A', color=ink, align='center')
    elif tool == 'bucket':
        draw.polygon([(a + 3, b), (c, b + 3), (a + 3, d), (a, b + 3)], outline=ink)
        draw.line((c, b + 4, c, d), fill=ink)
    elif tool == 'spray':
        draw.rectangle((a + 3, b + 3, c, d), outline=ink)
        draw.point([(a, b), (a + 2, b + 1), (a, b + 2), (a + 1, b + 4)], fill=ink)
    elif tool == 'brush':
        draw.line((a, d, c, b), fill=ink, width=2)
    elif tool == 'pencil':
        draw.line((a, d, c - 1, b + 1), fill=ink)
        draw.line((a + 2, d, c, b + 2), fill=ink)
    elif tool == 'line':
        draw.line((a, d, c, b), fill=ink)
    elif tool == 'eraser':
        draw.polygon([(a, b + 3), (a + 3, b), (c, b), (c - 3, b + 3)], outline=ink)
        draw.rectangle((a, b + 3, c - 3, d), outline=ink)
    elif tool in ('rect', 'rect-fill'):
        draw.rectangle((a, b + 1, c, d - 1), outline=ink, fill=ink if tool == 'rect-fill' else None)
    elif tool in ('round', 'round-fill'):
        draw.rounded_rectangle((a, b + 1, c, d - 1), radius=2, outline=ink, fill=ink if tool == 'round-fill' else None)
    elif tool in ('oval', 'oval-fill'):
        draw.ellipse((a, b + 1, c, d - 1), outline=ink, fill=ink if tool == 'oval-fill' else None)
    elif tool == 'curve':
        draw.arc((a, b, c + 4, d + 4), 180, 270, fill=ink)
        draw.arc((a - 4, b, c, d), 0, 90, fill=ink)
    elif tool == 'polygon':
        draw.polygon([(a, d), (a + 2, b), (c, b + 3), (c - 2, d)], outline=ink)


SYS_TOOLS = ('marquee', 'lasso', 'hand', 'text', 'bucket', 'spray', 'brush', 'pencil', 'line', 'eraser',
             'rect', 'rect-fill', 'round', 'round-fill', 'oval', 'oval-fill', 'curve', 'polygon')


def sys_paint_hello(image, draw, back=None):
    """The paint program's screen: its menus, a window named for TokenTV with the tools, line widths and patterns
    round a canvas, and on the canvas hello, then which service can be used again."""
    from token_tv.display import pixel_text
    draw.rectangle((0, 0, SIZE - 1, SIZE - 1), fill=SYS_WHITE)
    draw.line((0, 14, SIZE, 14), fill=SYS_BLACK)
    sys_menu_bar(draw, SYS_PAINT_MENUS)
    # The window: striped title bar, close box, 'UNTITLED' on its plate.
    x0, y0, x1, y1 = 1, 17, 238, 238
    draw.rectangle((x0, y0, x1, y1), outline=SYS_BLACK, fill=SYS_WHITE)
    bar = y0 + 12
    for y in range(y0 + 3, bar - 1, 2):
        draw.line((x0 + 2, y, x1 - 2, y), fill=SYS_BLACK)
    draw.line((x0, bar, x1, bar), fill=SYS_BLACK)
    draw.rectangle((x0 + 6, y0 + 2, x0 + 16, y0 + 10), fill=SYS_WHITE)
    draw.rectangle((x0 + 7, y0 + 2, x0 + 15, y0 + 10), outline=SYS_BLACK)
    draw.rectangle((95, y0 + 1, 144, bar - 1), fill=SYS_WHITE)
    pixel_text(draw, (120, y0 + 3), 'TOKENTV', color=SYS_BLACK, align='center')
    # The tool palette, two small columns down the left; the brush is in hand.
    for i, tool in enumerate(SYS_TOOLS):
        col, row = i % 2, i // 2
        sys_tool(draw, (3 + col * 12, bar + 3 + row * 12, 14 + col * 12, bar + 14 + row * 12), tool, tool == 'brush')
    # The line widths under it, the second one ticked.
    ly = bar + 3 + 9 * 12 + 8
    for i, width in enumerate((1, 2, 3, 4, 5)):
        y = ly + i * 6
        if i == 1:
            draw.line((3, y, 5, y + 2, 8, y - 1), fill=SYS_BLACK)
        draw.rectangle((11, y - width // 2, 26, y - width // 2 + width - 1), fill=SYS_BLACK)
    # The canvas, framed and roomy, with hello in the middle of it and who is back under it.
    cx0, cy0, cx1, cy1 = 30, bar + 3, 236, 215
    draw.rectangle((cx0, cy0, cx1, cy1), outline=SYS_BLACK, fill=SYS_WHITE)
    mid = (cx0 + cx1) // 2
    hello = sys_art('hello', SYS_HELLO_ROWS)
    hello_w, hello_h = sys_art_size(hello)
    sys_put(draw, mid - hello_w // 2, cy0 + 30, hello, opaque=False)
    if back is not None:
        from token_tv.display import SHORT_NAME
        name = SHORT_NAME.get(back['provider'], back['provider'].upper())
        pixel_text(draw, (mid, cy0 + 30 + hello_h + 14), 'YOU CAN USE ' + name + ' AGAIN', color=SYS_BLACK,
                   align='center')
    # The pattern palette along the bottom, small: the pattern in use, then two rows of the rest.
    py = 219
    draw.rectangle((3, py, 26, 237), outline=SYS_BLACK, fill=SYS_WHITE)
    draw.rectangle((6, py + 3, 23, 234), outline=SYS_BLACK, fill=SYS_WHITE)
    for k, pattern in enumerate(SYS_PATTERNS):
        col, row = k % 9, k // 9
        box = (30 + col * 23, py + row * 10, 50 + col * 23, py + 8 + row * 10)
        draw.rectangle(box, outline=SYS_BLACK, fill=SYS_WHITE)
        draw.point([(x, y) for x in range(box[0] + 1, box[2]) for y in range(box[1] + 1, box[3]) if pattern(x % 8, y % 8)],
                   fill=SYS_BLACK)


def sys_menu_extras(draw, deleted, word):
    """The menu bar's right end: the hourglass with Claude Code's thinking word, and a full trash after a deletion."""
    from token_tv.display import pixel_text
    right = 236
    if deleted:  # a small full trash: the lid lifted off a bulging can
        draw.line((right - 11, 3, right - 2, 1), fill=SYS_BLACK, width=2)
        draw.ellipse((right - 11, 4, right - 1, 12), outline=SYS_BLACK, fill=SYS_WHITE)
        for rib in (right - 8, right - 6, right - 4):
            draw.line((rib, 6, rib, 10), fill=SYS_BLACK)
        right -= 16
    if word:
        text = str(word).upper()[:14]
        glass = sys_art('hourglass', SYS_HOURGLASS)
        glass_x = right - len(text) * 6 - 2 - sys_art_size(glass)[0]
        left = glass_x - 2
        for start, name in SYS_MENUS:  # a menu the word would cut through steps aside whole
            if start + len(sys_menu_title(name)[0]) >= left - 6:
                left = min(left, start - 2)
        draw.rectangle((left, 0, right + 1, 13), fill=SYS_WHITE)
        pixel_text(draw, (right, 4), text, color=SYS_BLACK, align='right')
        sys_put(draw, glass_x, 1, glass, opaque=False)


def sys_full_trash(draw):
    """The desk's trash after a deletion: the basket with crumpled paper rising out of it."""
    draw.rectangle((196, 158, 230, 203), fill=SYS_WHITE)
    sys_fill(draw, (196, 158, 230, 203), 1)  # the empty trash's spot back to the desk's grey
    sys_desk_icon(draw, sys_art('trash-full', SYS_TRASH_FULL), 202)


# Upright CRT with a recessed screen, speaker grille, disk slot and inset foot.
SYS_CRT_TOP = (
    '..####################..',
    '.#....................#.',
    '#......................#',
    '#...################...#',
    '#..##################..#',
    '#.###..............##..#',
    '#.##................#..#',
)
SYS_CRT_BASE = (
    '#.##................#..#',
    '#..##..............#...#',
    '#...###############....#',
    '#......................#',
    '#......................#',
    '#..#.#.#....#########..#',
    '#..#.#.#...............#',
    '#..#.#.#............#..#',
    '#......................#',
    '#......................#',
    '.######################.',
    '..#..................#..',
    '..####################..',
)
SYS_HAPPY = SYS_CRT_TOP + (
    '#.##................#..#',
    '#.##................#..#',
    '#.##...##......##...#..#',
    '#.##...##......##...#..#',
    '#.##...##......##...#..#',
    '#.##................#..#',
    '#.##................#..#',
    '#.##...#........#...#..#',
    '#.##....#......#....#..#',
    '#.##.....######.....#..#',
    '#.##................#..#',
    '#.##................#..#',
) + SYS_CRT_BASE
SYS_SAD = SYS_CRT_TOP + (
    '#.##................#..#',
    '#.##..#..#....#..#..#..#',
    '#.##...##......##...#..#',
    '#.##...##......##...#..#',
    '#.##..#..#....#..#..#..#',
    '#.##................#..#',
    '#.##................#..#',
    '#.##.....######.....#..#',
    '#.##....#......#....#..#',
    '#.##...#........#...#..#',
    '#.##................#..#',
    '#.##................#..#',
) + SYS_CRT_BASE


def sys_big(rows, scale):
    """An icon `scale` times its size, pixel for pixel."""
    return tuple(''.join(c * scale for c in line) for line in rows for _ in range(scale))


def sys_done_alert(draw, back):
    """A turn is done: a small alert with the happy computer, 'DONE.' and an OK."""
    from token_tv.display import SHORT_NAME, pixel_text
    name = SHORT_NAME.get(back['provider'], back['provider'].upper())
    sys_dialog(draw, (26, 72, 213, 168))
    art = sys_art('happy-computer', SYS_HAPPY)
    w, h = sys_art_size(art)
    sys_put(draw, 50 - w // 2, 86 + (32 - h) // 2, art)
    pixel_text(draw, (76, 88), 'DONE.', scale=2, color=SYS_BLACK)
    pixel_text(draw, (76, 108), name + ' FINISHED', color=SYS_BLACK)
    pixel_text(draw, (76, 118), 'ITS TURN.', color=SYS_BLACK)
    sys_button(draw, (140, 140, 200, 156), 'OK', default=True)


def sys_sad_screen(draw):
    """A rude prompt: the screen goes black and the sad computer comes up with its codes, as long as Claude sulks."""
    from token_tv.display import pixel_text
    draw.rectangle((0, 0, SIZE - 1, SIZE - 1), fill=SYS_BLACK)
    art = sys_art('sad-computer-large', sys_big(SYS_SAD, 2))
    sys_put(draw, 120 - sys_art_size(art)[0] // 2, 52, art)
    pixel_text(draw, (120, 132), '0000000F', scale=2, color=SYS_WHITE, align='center')
    pixel_text(draw, (120, 150), '0000000D', scale=2, color=SYS_WHITE, align='center')
    pixel_text(draw, (120, 178), 'CLAUDE IS SULKING', color=SYS_WHITE, align='center')


def sys_forgiven_screen(draw):
    """A calm prompt after a rude one: the grey start-up screen with the happy computer, all forgiven."""
    from token_tv.display import pixel_text
    draw.rectangle((0, 0, SIZE - 1, SIZE - 1), fill=SYS_WHITE)
    sys_fill(draw, (0, 0, SIZE - 1, SIZE - 1), 1)
    art = sys_art('happy-computer-large', sys_big(SYS_HAPPY, 2))
    sys_put(draw, 120 - sys_art_size(art)[0] // 2, 52, art)
    text = 'ALL IS FORGIVEN.'
    width = len(text) * 6 - 1
    draw.rectangle((120 - width // 2 - 6, 140, 120 + width // 2 + 6, 156), fill=SYS_WHITE, outline=SYS_BLACK)
    pixel_text(draw, (120, 145), text, color=SYS_BLACK, align='center')


def sys_moments(image, draw, snapshot, rows):
    """The agents' moments on top of the desk: a failed tool's bomb, a wait's caution alert, the sad computer while
    Claude sulks and the happy one when it is forgiven, a done turn's alert, the paint program's hello for a limit
    just back, and in the menu bar the hourglass with the thinking word and a full trash."""
    moment, word = sys_claude_moment(rows)
    kind = (moment or {}).get('kind')
    if kind == 'rude':  # the whole screen, as long as the sulk lasts
        sys_sad_screen(draw)
        return
    if kind == 'calm':
        sys_forgiven_screen(draw)
        return
    deleted = kind == 'deleted' or bool((moment or {}).get('ghost'))
    if deleted and len(rows) == 1:
        sys_full_trash(draw)
    sys_menu_extras(draw, deleted, word)
    done = next((row for row in rows if (row.get('moment') or {}).get('kind') == 'done'), None)
    if kind == 'failed':
        sys_alert_bomb(draw)
    elif kind == 'needs':
        sys_alert_needs(draw, moment.get('level'))
    elif done is not None:
        sys_done_alert(draw, done)
    elif sys_fresh_window(snapshot, rows):
        sys_paint_hello(image, draw, sys_fresh_window(snapshot, rows))


# The start-up box's picture: a big smiling TV, an original drawing.
SYS_BOOT_TV = ('...................#.........................###................', '..................###.......................###.................',
               '...................###.....................###..................', '....................###....................##...................',
               '.....................##...................###...................', '.....................###.................###....................',
               '......................###...............###.....................', '.......................###.............###......................',
               '........................###...........###.......................', '.........................###.........###........................',
               '..........................###........##.........................', '...........................##..###..###.........................',
               '...........................###########..........................', '............................#########...........................',
               '............................#########...........................', '............................#########...........................',
               '....########################################################....', '...##########################################################...',
               '..##...........................###..........................##..', '.##..........................................................##.',
               '##............................................................##', '##.......####################################.................##',
               '##......######################################................##', '##.....###..................................###...............##',
               '##....###....................................###.......###....##', '##....##......................................##......#...#...##',
               '##....##......................................##.....#.....#..##', '##....##......................................##.....#.....#..##',
               '##....##......................................##.....#.....#..##', '##....##.........####............####.........##......#...#...##',
               '##....##.........####............####.........##.......###....##', '##....##.........####............####.........##..............##',
               '##....##.........####............####.........##..............##', '##....##.........####............####.........##..............##',
               '##....##......................................##.......###....##', '##....##......................................##......#...#...##',
               '##....##......................................##.....#.....#..##', '##....##......................................##.....#.....#..##',
               '##....##......................................##.....#.....#..##', '##....##.........##................#..........##......#...#...##',
               '##....##.........##................##.........##.......###....##', '##....##..........###............###..........##..............##',
               '##....##...........####........####...........##..............##', '##....##.............############.............##..............##',
               '##....##...............########...............##....#########.##', '##....##......................................##..............##',
               '##....##......................................##..............##', '##....###....................................###....#########.##',
               '##.....###..................................###...............##', '##......######################################................##',
               '##.......####################################.................##', '##............................................................##',
               '.##..........................................................##.', '..##........................................................##..',
               '...##########################################################...', '....########################################################....')
# --- System 2's start-up: played once when TokenTV starts on this face --------------------------------------------

def sys_hexmap(draw, x, y, rows, width, ink=SYS_BLACK):
    """A bitmap kept as hex rows (its first `width` bits the pixels, left to right)."""
    for r, row in enumerate(rows):
        bits = bin(int(row, 16))[2:].zfill(len(row) * 4)[:width]
        draw.point([(x + c, y + r) for c, bit in enumerate(bits) if bit == '1'], fill=ink)


def sys_boot_happy():
    """The first picture: the grey screen and the happy computer."""
    image = Image.new('RGB', (SIZE, SIZE), SYS_WHITE)
    draw = ImageDraw.Draw(image)
    sys_fill(draw, (0, 0, SIZE - 1, SIZE - 1), 1)
    art = sys_art('happy-computer-large', sys_big(SYS_HAPPY, 2))
    w, h = sys_art_size(art)
    sys_put(draw, 120 - w // 2, 120 - h // 2, art)
    return image


def sys_boot_box(progress):
    """The start-up box: the TV and TokenTV's name in their frame, 'Starting up...', and the bar `progress` (0 to 1) of the way."""
    image = Image.new('RGB', (SIZE, SIZE), SYS_WHITE)
    draw = ImageDraw.Draw(image)
    sys_fill(draw, (0, 0, SIZE - 1, SIZE - 1), 1)
    draw.rectangle((16, 20, 223, 222), fill=SYS_WHITE, outline=SYS_BLACK)
    draw.rectangle((40, 30, 199, 172), outline=SYS_BLACK)
    from token_tv.display import pixel_text
    branding = sys_asset('startup-branding')
    if branding:  # a supplied picture for the box's frame, in place of the built-in TV and name
        sys_put(draw, 120 - sys_art_size(branding)[0] // 2, 40, branding, opaque=False)
    else:
        sys_bitmap(draw, 120 - len(SYS_BOOT_TV[0]) // 2, 42, SYS_BOOT_TV)
        pixel_text(draw, (120, 112), 'TOKENTV', scale=3, color=SYS_BLACK, align='center')
        pixel_text(draw, (120, 142), 'SYSTEM 2', color=SYS_BLACK, align='center')
    caption = sys_asset('startup-caption')
    if caption:
        sys_put(draw, 120 - sys_art_size(caption)[0] // 2, 182, caption, opaque=False)
    else:
        pixel_text(draw, (120, 184), 'STARTING UP...', color=SYS_BLACK, align='center')
    draw.rectangle((40, 202, 199, 213), outline=SYS_BLACK, fill=SYS_WHITE)
    end = 41 + round(157 * max(0.0, min(1.0, progress)))
    if end > 41:
        draw.rectangle((41, 203, end - 1, 212), fill=SYS_BLACK)
    return image


SYS_BOOT_STEPS = (0.0, .1, .22, .35, .5, .62, .78, .9, 1.0)  # the bar's stops, as it fills in uneven jumps


def render_system2_boot(snapshot):
    """TokenTV starting on System 2: the happy computer, the start-up box filling its bar, then the desk. A GIF that
    plays once (no loop) and rests on the desk; bytes, like the other animated faces."""
    from token_tv.gif import encode, indexed
    frames = [sys_boot_happy()] + [sys_boot_box(p) for p in SYS_BOOT_STEPS] + [render_system2(snapshot)]
    durations = [1500] + [400] * (len(SYS_BOOT_STEPS) - 1) + [700] + [10000]
    data = encode(indexed(frames, 'system2'), durations)
    return data.replace(b'\x21\xff\x0bNETSCAPE2.0\x03\x01\x00\x00\x00', b'', 1)  # once, not on a loop


# --- System 2's moments in motion: each a short loop (about Arcade's 4 s, so the next picture is never held long) --

SYS_TICK = 150  # ms: no picture shorter than the clock's ~142 ms tick


def sys_plain(snapshot):
    """`snapshot` with every moment and thinking word taken off its rows: the desk as it is between moments."""
    accounts = {key: {k: v for k, v in row.items() if k not in ('moment', 'word')}
                for key, row in snapshot.get('accounts', {}).items()}
    return dict(snapshot, accounts=accounts)


def sys_press(image, box, text):
    """`image` with a push button held down: black, its letters white."""
    from token_tv.display import pixel_text
    image = image.copy()
    draw = ImageDraw.Draw(image)
    x0, y0, x1, y1 = box
    draw.rounded_rectangle(box, radius=5, outline=SYS_BLACK, fill=SYS_BLACK)
    pixel_text(draw, ((x0 + x1) // 2, (y0 + y1) // 2 - 3), text, color=SYS_WHITE, align='center')
    return image


def sys_blank(colour):
    """A screen all one colour."""
    return Image.new('RGB', (SIZE, SIZE), colour)


def sys_ticking(final, word, deleted):
    """The hourglass's sand running down, in the menu bar beside the thinking word."""
    right = 236 - (16 if deleted else 0)
    custom = sys_asset('hourglass')
    if custom:
        width, height = sys_art_size(custom)
        steps = [sys_asset(f'hourglass-{i}') for i in range(8)]
        if any(not step or sys_art_size(step) != (width, height) for step in steps):
            return [final, final], [2000, 2000]
    else:
        width, height = len(SYS_HOURGLASS[0]), len(SYS_HOURGLASS)
        steps = [(rows, None) for rows in SYS_HOURGLASS_STEPS]
    x, y = right - len(str(word).upper()[:14]) * 6 - 2 - width, 1
    frames = []
    for step in steps:
        image = final.copy()
        draw = ImageDraw.Draw(image)
        draw.rectangle((x, y, x + width - 1, y + height - 1), fill=SYS_WHITE)
        sys_put(draw, x, y, step, opaque=False)
        frames.append(image)
    return frames, [500] * len(frames)


def sys_dragging(desk, final, two_windows=True):
    """Drag a document from the folder through the gap between readings and into the trash."""
    page = sys_asset('document')
    source = desk.copy()
    cx, cy = (83, 135) if two_windows else (146, 163)
    folder = sys_asset('folder')
    if folder:
        sys_desk_icon(ImageDraw.Draw(source), folder, cy + sys_art_size(folder)[1] // 2, cx=cx)
    else:
        # Keep a visible drag source in the standalone patch without optional PNGs.
        draw = ImageDraw.Draw(source)
        draw.rectangle((cx - 13, cy - 10, cx - 3, cy - 6), fill=SYS_WHITE, outline=SYS_BLACK)
        draw.rectangle((cx - 13, cy - 7, cx + 13, cy + 10), fill=SYS_WHITE, outline=SYS_BLACK)
        draw.line((cx - 12, cy - 4, cx + 12, cy - 4), fill=SYS_BLACK)
    width, height = sys_art_size(page) if page else (16, 22)
    start, end = (cx - width // 2, cy - height // 2), (213 - width // 2, 185 - height // 2)
    frames = [source]
    for k in range(1, 7):
        image = source.copy()
        draw = ImageDraw.Draw(image)
        x = round(start[0] + (end[0] - start[0]) * k / 6)
        y = round(start[1] + (end[1] - start[1]) * max(0, k - 4) / 2)
        if page:
            sys_put(draw, x, y, page)
            frames.append(image)
            continue
        for px in range(x, x + 16, 2):
            draw.point([(px, y), (px + 1, y + 21)], fill=SYS_BLACK)
        for py in range(y, y + 22, 2):
            draw.point([(x, py), (x + 15, py + 1)], fill=SYS_BLACK)
        frames.append(image)
    return frames + [final], [600] + [SYS_TICK] * 6 + [2400]


def sys_writing(final):
    """The paint program's brush writing hello across the canvas, then who is back appearing under it."""
    w, h = sys_art_size(sys_art('hello', SYS_HELLO_ROWS))
    left, bottom = 133 - w // 2, 62 + h + 4  # where sys_paint_hello puts it: the canvas's middle, 30 below its top
    blank = final.copy()
    ImageDraw.Draw(blank).rectangle((31, 33, 235, 214), fill=SYS_WHITE)
    frames = [blank]
    for k in range(1, 11):
        image = blank.copy()
        edge = left + round((w + 1) * k / 10)
        image.paste(final.crop((31, 33, edge, bottom)), (31, 33))
        if k < 10:
            ImageDraw.Draw(image).rectangle((edge, 96, edge + 2, 98), fill=SYS_BLACK)
        frames.append(image)
    return frames + [final], [500] + [SYS_TICK] * 10 + [2000]


def render_system2_motion(snapshot):
    """(frames, durations) for the moment the face shows now, moving; None when there is none (the still desk)."""
    rows = overview_rows(snapshot)
    moment, word = sys_claude_moment(rows)
    kind = (moment or {}).get('kind')
    final = render_system2(snapshot)
    if kind == 'rude':
        sad_only, codes = final.copy(), final.copy()
        ImageDraw.Draw(sad_only).rectangle((0, 126, SIZE - 1, SIZE - 1), fill=SYS_BLACK)
        ImageDraw.Draw(codes).rectangle((0, 170, SIZE - 1, SIZE - 1), fill=SYS_BLACK)
        return [sys_blank(SYS_BLACK), sad_only, codes, final], [300, 700, 600, 2400]
    if kind == 'calm':
        plain = sys_plain(snapshot)
        sad = render_system2(dict(plain, accounts={key: dict(row, moment={'kind': 'rude'}) if row.get('provider') == 'claude'
                                                   else row for key, row in plain['accounts'].items()}))
        grey = sys_blank(SYS_WHITE)
        sys_fill(ImageDraw.Draw(grey), (0, 0, SIZE - 1, SIZE - 1), 1)
        happy = grey.copy()
        happy.paste(final.crop((0, 40, SIZE, 136)), (0, 40))
        return [sad, grey, happy, final], [800, 300, 700, 2400]
    desk = render_system2(sys_plain(snapshot))
    if kind == 'failed':
        return [desk, final, sys_press(final, (140, 138, 204, 154), 'RESTART'), sys_blank(SYS_BLACK)], [600, 2200, 300, 600]
    if kind == 'needs':  # the alert stays up while Claude waits: its OK blinks
        ok = sys_press(final, (144, 138, 204, 156), 'OK')
        return [final, ok, final, ok], [2400, 300, 300, 300]
    if any((row.get('moment') or {}).get('kind') == 'done' for row in rows):  # the alert, OK pressed, the desk
        return [desk, final, sys_press(final, (140, 140, 200, 156), 'OK'), desk], [600, 2400, 300, 600]
    if sys_fresh_window(snapshot, rows):
        return sys_writing(final)
    deleted = kind == 'deleted' or bool((moment or {}).get('ghost'))
    if deleted and len(rows) == 1:
        return sys_dragging(desk, final, len(shown_windows(rows[0], 1)) == 2)
    if word:
        return sys_ticking(final, word, deleted)
    return None


def render_system2_moving(snapshot):
    """System 2 for the clock: a short looping GIF while a moment plays (bytes), else None for the still desk."""
    motion = render_system2_motion(snapshot)
    if motion is None:
        return None
    from token_tv.gif import encode, indexed
    frames, durations = motion
    return encode(indexed(frames, 'system2'), durations)


# --- System 2's pictures as replaceable files ----------------------------------------------------------------------
# Each picture has a name. If token_tv/assets/system2/ (or the folder in TOKENTV_SYSTEM2_ASSETS, looked at first)
# holds bitmaps/<name>.png, a 1-bit picture (black is ink), that picture is drawn, over masks/<name>.png if there is
# one (white is opaque: drawn white under the ink). Otherwise the face draws its own built-in picture. Pictures are
# placed by their own size, never resampled except by whole-number nearest-neighbour scaling.
SYS_ASSET_DIR = Path(__file__).parent / 'assets' / 'system2'


# Preview requests and device uploads can render different versions concurrently.
_SYS_ROOT = ContextVar('system2_artwork')


@contextmanager
def system2_artwork(root):
    token = _SYS_ROOT.set(root)
    try:
        yield
    finally:
        _SYS_ROOT.reset(token)


def sys_asset(name):
    """Look up the override first. Only pair a bitmap with a mask from the same directory."""
    override = _SYS_ROOT.get(os.environ.get('TOKENTV_SYSTEM2_ASSETS'))
    if override:
        art = sys_load_art(Path(override), name)
        if art:
            return art
    return sys_load_art(SYS_ASSET_DIR, name)


@functools.lru_cache(maxsize=64)
def sys_load_art(base, name):
    def read(folder, ink):
        try:
            with Image.open(base / folder / f'{name}.png') as image:
                if image.width > SIZE or image.height > SIZE:
                    return None
                pixels = image.convert('1')
        except (OSError, Image.DecompressionBombError):
            return None
        return tuple(''.join('#' if pixels.getpixel((x, y)) == ink else '.' for x in range(pixels.width))
                     for y in range(pixels.height))

    rows = read('bitmaps', 0)
    if not rows:
        return None
    mask = read('masks', 255)
    if mask and (len(mask) != len(rows) or len(mask[0]) != len(rows[0])):
        mask = None
    return rows, mask


def sys_art(name, default):
    """The picture `name`: (ink, mask) from its file if one is supplied, else (`default` rows, None)."""
    return sys_asset(name) or (default, None)


def sys_art_size(art):
    return len(art[0][0]), len(art[0])


def sys_put(draw, x, y, art, opaque=True):
    """Draw a picture at (x, y): its mask (or, without one, everything its outline closes in) white, its ink black."""
    ink, mask = art
    if mask:
        draw.point([(x + c, y + r) for r, line in enumerate(mask) for c, bit in enumerate(line) if bit == '#'],
                   fill=SYS_WHITE)
        sys_bitmap(draw, x, y, ink)
    elif opaque:
        sys_icon(draw, x, y, ink)
    else:
        sys_bitmap(draw, x, y, ink)


def sys_desk_icon(draw, art, bottom, cx=213):
    """A desk icon centred on the desk's column, standing on `bottom`."""
    w, h = sys_art_size(art)
    sys_put(draw, cx - w // 2, bottom - h, art)


def render_survival(snapshot):
    """The Survival face (token_tv/survival.py: hearts, hunger and today's use, a row per account), imported as it is
    first drawn, since it draws Arcade's pets."""
    from token_tv.survival import render_survival as render
    return render(snapshot)


RENDERERS = {'digital': render_digital, 'neon': render_neon, 'retro': render_retro, 'hud': render_hud, 'gameboy': render_gameboy,
             'retro-dual': render_retro_dual, 'survival': render_survival, 'system2': render_system2}
