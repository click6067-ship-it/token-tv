"""Meter's event card with a moving bank of rounded level bars."""
import math

from PIL import Image, ImageDraw, ImageOps

from token_tv.display import fit_text
from token_tv.themes import (Canvas, METER_BG, METER_CARD, METER_EDGE, METER_INK, METER_DIM,
                             METER_OLD, meter_font, meter_gauge, meter_pill, band)


def layout(style, label, tier, value, status, used, old, reset):
    cv = Canvas(METER_BG)
    left = meter_pill(cv, 231, 4, tier, 11)
    font = meter_font(15, 800)
    cv.text((10, 14), fit_text(cv.draw, label, font, left-17), font, METER_INK, anchor='lm')
    for y, end in ((28, 169), (174, 236)):
        cv.back.rounded_rectangle((5, y, 234, end), radius=13, fill=METER_CARD, outline=METER_EDGE)
    cv.text((14, 198), value, meter_font(31, 800), METER_INK, anchor='lm')
    meter_pill(cv, 224, 179, status, 10, METER_OLD if old else METER_DIM)
    cv.text((224, 207), 'Resets in '+reset, meter_font(11), METER_DIM, anchor='rm')
    meter_gauge(cv, (15, 221, 224, 228), used, old)
    base = cv.finish()
    accent = band('meter', used or 0)[1] if used is not None else METER_DIM

    def compose(stage, phase):
        frame = base.copy()
        draw = ImageDraw.Draw(frame)
        feed = ImageOps.colorize(stage.convert('L'), METER_CARD, METER_INK, mid=accent,
                                 blackpoint=24, whitepoint=226, midpoint=140)
        frame.paste(feed.resize((188, 112), Image.Resampling.NEAREST), (26, 32))
        for i in range(26):
            height = 3 + round(12 * (.5 + .5*math.sin(phase*math.tau*2-i*.58))**2)
            x = 17 + i*8
            draw.rounded_rectangle((x, 163-height, x+5, 163), radius=2, fill=accent if height>6 else METER_DIM)
        return frame
    return compose
