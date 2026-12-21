"""Cockpit Telemetry by maxhayim. One range plot contact per reported usage window."""
import math

from token_tv.display import account_label, fit_text, overview_rows, reading, shown_windows

BG, PANEL, EDGE, GRID = '#020d07', '#03140b', '#14522d', '#0f3d22'
INK, DIM, AMBER = '#5dff95', '#2fc062', '#ffb347'
LEVELS = (('#259b55', INK), ('#64b581', '#caffca'), ('#ae651f', AMBER), ('#b13532', '#ff6956'))


def instruments(cv, height, values):
    """The horizon banks with peak usage. Radar range is 0–100%, clockwise in row order."""
    top, bottom = 22, 21 + height
    cy = (top + bottom) // 2
    d = cv.draw
    for x in (5, 122):
        cv.back.rectangle((x, top, x + 112, bottom), fill=PANEL, outline=EDGE)
        for u, dx in [(x, 5), (x + 112, -5)]:
            for v, dy in [(top, 5), (bottom, -5)]:
                d.line([(u + dx, v), (u, v), (u, v + dy)], fill=DIM)

    peak = max((v for v in values if v is not None), default=None)
    tilt = round((peak - 50) * .16) if peak is not None else 0
    for y in range(0, height // 2 - 5, 5):
        w = 6 if y % 10 == 0 else 3
        for v in {cy-y, cy+y}:
            d.line((9, v, 9+w, v), fill=DIM)
            d.line((113-w, v, 113, v), fill=DIM)
    d.line([(35, cy), (50, cy), (56, cy+6), (61, cy), (66, cy+6), (72, cy), (87, cy)], fill=AMBER, width=2)
    d.polygon([(57, top+4), (65, top+4), (61, top+8)], fill=AMBER)
    cx, radius = 178, min(49, height // 2 - 5)
    for r in range(radius, 0, -max(1, radius // 3)):
        d.ellipse((cx-r, cy-r, cx+r, cy+r), outline=DIM if r == radius else EDGE)
    d.line((cx-radius-4, cy, cx+radius+4, cy), fill=EDGE)
    d.line((cx, cy-radius, cx, cy+radius), fill=EDGE)
    for a in range(0, 360, 15):
        x, y = math.cos(math.radians(a)), math.sin(math.radians(a))
        d.line((cx+x*radius, cy+y*radius, cx+x*(radius-3), cy+y*(radius-3)), fill=DIM)

    points = []
    for i, used in enumerate(values):
        if used is None:
            continue
        angle = math.radians(-55 + 360*i/len(values))
        r = radius * used / 100
        points.append((round(cx+r*math.cos(angle)), round(cy+r*math.sin(angle))))
    if len(points) > 1:
        d.line(points, fill=AMBER)
    for x, y in points:
        d.polygon([(x,y-3),(x+3,y),(x,y+3),(x-3,y)], fill=AMBER, outline=BG)
    d.line([(cx-3,cy+2),(cx,cy-2),(cx+3,cy+2)], fill=INK)

    return tilt

def render_cockpit(snapshot, *, animated=False):
    from token_tv.themes import Canvas, bot_sprite, face, gauge, number_text, place_bot
    cv = Canvas(BG)
    rows = overview_rows(snapshot)
    entries = [(row, reading(row, win)) for row in rows
               for win in (shown_windows(row, len(rows)) or [None])]
    n = len(entries)
    height = {1: 114, 2: 98, 3: 79, 4: 60}.get(n, 45)
    font = lambda size: face('manrope.ttf', size, 800)
    cv.spaced((6, 10), 'COCKPIT', face('orbitron.ttf', 12, 800), INK, 1, anchor='lm')
    cv.spaced((87, 10), 'TELEMETRY', font(10), DIM, 1, anchor='lm')
    cv.text((234, 10), f'CH {n:02}', font(10), AMBER, anchor='rm')
    baseline = instruments(cv, height, [item[0] for _, item in entries])
    top = 25 + height
    for i, (row, (used, period, old, reset)) in enumerate(entries):
        y = top + round((239-top)*i/n)
        bottom = top + round((239-top)*(i+1)/n) - 3
        roomy = n <= 3
        mid = (y+bottom)//2 - (9 if roomy else 4)
        cv.back.rectangle((5,y,234,bottom), fill=PANEL, outline=EDGE)
        size = 20 if roomy else 15
        place_bot(cv.ink, bot_sprite(row['provider'], size, size, INK), (10, mid-size//2, size, size))
        x = 15 + size
        label = font(14 if roomy else 11)
        cv.text((x,mid), fit_text(cv.draw, account_label(row), label, 113-x), label, INK, anchor='lm')
        status = 'OLD' if old else period
        cv.text((117,mid), status, font(11 if used is not None else 9), AMBER if old else DIM, anchor='lm')
        if roomy:
            cv.text((10, bottom-9), (period+'  ' if old else '')+'RST  '+reset.upper(), font(10), DIM, anchor='lm')
        elif used is not None:
            timer = (period+' ' if old else '')+reset.replace(' ', '').upper()
            cv.text((145,mid), timer, font(8 if old else 9), DIM, anchor='lm')
        colors = LEVELS[0 if used is None or used < 50 else 1 if used < 80 else 2 if used < 90 else 3]
        number = number_text(used) + ('%' if used is not None else '')
        cv.text((229,mid), number, font({1:32, 2:25, 3:22}.get(n,15)), colors[1] if used is not None else DIM, anchor='rm')
        left = 105 if roomy else 10
        gauge(cv, (left,bottom-(15 if roomy else 8),229,bottom-4), used, colors,
              gap=2, track='#0b3a1f', empty=EDGE, stale=old)
    from PIL import Image, ImageDraw
    from token_tv import gif

    # Draw the sweep behind the fixed grid, aircraft and measured contacts.
    cx, cy, radius = 178, (43 + height) // 2, min(49, height // 2 - 5)
    bounds = (cx-radius, cy-radius, cx+radius, cy+radius)
    ink = cv.ink.crop((bounds[0], bounds[1], bounds[2]+1, bounds[3]+1))
    top, bottom = 22, 21 + height
    overlay = cv.ink.crop((5, top, 118, bottom+1))
    base = cv.finish()

    def sweep(angle):
        frame = base.copy()
        draw = ImageDraw.Draw(frame)
        # Bank around the load angle while the aircraft and bezel stay level.
        tilt = baseline + round(6 * math.sin(math.radians(angle + 90))) if animated else baseline
        draw.rectangle((13, top + 5, 109, bottom - 5), fill='#031a0d')
        draw.polygon([(13, top+5), (109, top+5), (109, cy-tilt), (13, cy+tilt)], fill='#06301a')
        for dy in range(9, height // 2 - 4, 9):
            w = 15 if dy % 18 == 0 else 8
            for offset in (dy, -dy):
                draw.line((61-w, cy+offset+tilt*w/48, 61+w, cy+offset-tilt*w/48), fill=DIM)
        draw.line((13, cy+tilt, 109, cy-tilt), fill=INK)
        frame.paste(overlay, (5, top), overlay)
        for width, color in ((64, '#09442a'), (36, '#116437'), (14, '#229d51')):
            draw.pieslice(bounds, angle-width, angle, fill=color)
        theta = math.radians(angle)
        draw.line((cx, cy, cx+radius*math.cos(theta), cy+radius*math.sin(theta)), fill=INK, width=2)
        frame.paste(ink, bounds[:2], ink)
        return frame

    if not animated:
        return sweep(-32)
    first = sweep(-90)
    palette = first.quantize(colors=120)
    frames = [sweep(-90 + i*9).quantize(palette=palette, dither=Image.Dither.NONE)
                          for i in range(40)]
    return gif.encode(frames, [100] * len(frames))
