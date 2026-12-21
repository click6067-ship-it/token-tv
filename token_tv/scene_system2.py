"""A desktop movie window using original window controls and a moving playhead."""
from PIL import Image, ImageDraw, ImageOps

from token_tv.display import fit_pixel, pixel_text
from token_tv.themes import sys_fill, sys_gauge, sys_window


def layout(style, label, tier, value, status, used, old, reset):
    classic = style == 'system2-classic'
    base = Image.new('RGB', (240, 240), 'white')
    d = ImageDraw.Draw(base)
    sys_fill(d, (0, 20, 239, 239), 1)
    pixel_text(d, (7, 3), 'File  Edit  Play' if classic else 'File  View  Play', 2, 'black')
    d.line((0, 19, 239, 19), fill='black')
    sys_window(d, (4, 28, 232, 166), fit_pixel(tier, 2, 160))
    d.rectangle((7, 174, 234, 235), fill='black')
    d.rectangle((5, 172, 232, 233), fill='white', outline='black')
    pixel_text(d, (11, 179), fit_pixel(label, 2, 156), 2, 'black')
    pixel_text(d, (226, 179), value, 2, 'black', align='right')
    sys_gauge(d, (12, 199, 225, 213), used, old)
    pixel_text(d, (12, 220), status, 1, 'black')
    pixel_text(d, (225, 220), 'RESET '+reset.upper(), 1, 'black', align='right')
    d.polygon([(12, 152), (12, 162), (20, 157)], fill='black')
    d.rectangle((26, 155, 209, 159), outline='black')

    def compose(stage, phase):
        frame = base.copy()
        draw = ImageDraw.Draw(frame)
        feed = ImageOps.invert(stage.convert('L')).point(lambda p: max(0, min(255, (p-43)*1.4)))
        feed = feed.resize((172, 102), Image.Resampling.NEAREST)
        if classic:
            feed = feed.convert('1')
        else:
            feed = ImageOps.posterize(feed, 3)
        frame.paste(feed, (25, 48))
        x = 29 + round(177*phase)
        draw.rectangle((x-3, 152, x+3, 162), fill='white', outline='black')
        draw.line((x, 154, x, 160), fill='black')
        return frame
    return compose
