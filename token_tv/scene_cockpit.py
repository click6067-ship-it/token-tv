"""Cockpit event playback on a flight display with a scanning runway and a live navigation scope."""
import math

from PIL import Image, ImageDraw, ImageOps

from token_tv.cockpit import BG, PANEL, EDGE, DIM, INK, AMBER
from token_tv.display import fit_pixel, pixel_text


def layout(style, label, tier, value, status, used, old, reset):
    base = Image.new('RGB', (240, 240), BG)
    d = ImageDraw.Draw(base)
    pixel_text(d, (6, 7), 'FLIGHT', 2, INK)
    pixel_text(d, (234, 7), fit_pixel(tier, 2, 144), 2, AMBER, align='right')
    d.rectangle((4, 28, 235, 169), fill=PANEL, outline=EDGE)
    d.rectangle((4, 174, 166, 235), fill=PANEL, outline=EDGE)
    pixel_text(d, (10, 181), fit_pixel(label, 2, 150), 2, INK)
    pixel_text(d, (10, 203), value, 2, AMBER)
    pixel_text(d, (158, 205), status, 1, DIM, align='right')
    pixel_text(d, (10, 222), 'RST ' + reset.upper(), 1, DIM)
    for r in (10, 20, 30):
        d.ellipse((202-r, 205-r, 202+r, 205+r), outline=EDGE)
    for x in (14, 226):
        d.line((120, 129, x, 167), fill=DIM)
    for y in range(41, 141, 10):
        w = 10 if y % 20 == 1 else 5
        d.line((9, y, 9+w, y), fill=DIM)
        d.line((230-w, y, 230, y), fill=DIM)

    def compose(stage, phase):
        frame = base.copy()
        draw = ImageDraw.Draw(frame)
        feed = ImageOps.colorize(stage.convert('L'), BG, INK, blackpoint=20, whitepoint=210)
        frame.paste(feed.resize((192, 114), Image.Resampling.NEAREST), (24, 31))
        for i in range(4):
            t = ((i+phase*2) % 4) / 4
            y = 145 + round(22*t*t)
            w = 42 + round(60*t*t)
            draw.line((120-w, y, 120+w, y), fill=EDGE)
            draw.line((117, y, 123, y), fill=AMBER)
        angle = round(phase*360)-90
        draw.pieslice((173, 176, 231, 234), angle-42, angle, fill='#106432')
        a = math.radians(angle)
        draw.line((202, 205, 202+29*math.cos(a), 205+29*math.sin(a)), fill=INK)
        if used is not None:
            r = round(used*.19)
            draw.rectangle((200+r, 203-r, 204+r, 207-r), fill=AMBER)
        return frame
    return compose
