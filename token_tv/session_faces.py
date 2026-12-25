"""The session screens: one 240x240 picture per Claude Code session at work, in the List or the Mascot style.

A screen says, from across a desk, whether a session is moving, done or stuck: its name, how many of its tasks are
done, what it is doing and what is left. A stopped one (tasks left, nothing happening) gets a red band. Durations
move in ten-minute steps (sessions.elapsed_label), so time passing alone changes no picture sooner.
"""
import functools
import io
import os

from PIL import Image, ImageDraw, ImageFont

from token_tv import gif
from token_tv.device import LIMITS
from token_tv.display import BRAND
from token_tv.sessions import elapsed_label
from token_tv.themes import WEB, Canvas, bot_sprite, face, place_bot

SESSION_STYLES = ('list', 'mascot')

BACKGROUND = '#07080c'
INK = '#e8e6e3'
DIM = '#7d8590'
ACCENT = BRAND['claude'][0]
CURRENT = '#ffb38f'
ALERT = '#e5484d'
TRACK = '#262a31'
BAND = 20  # height of the STOPPED band
FOOT = 216  # top of the footer's line
# Sizes chosen on the real clock: about 3 cm across, read from across a desk. Smaller text could not be read there.


def _text(size):
    return face('vt323.woff2', size)


def _pixel(size):
    return face('press-start-2p.ttf', size)


@functools.lru_cache(maxsize=4096)
def _glyph(font, char):
    """How `char` draws in `font`: its pixels, which match the 'no such glyph' mark when the font has none."""
    image = Image.new('L', (64, 64))
    ImageDraw.Draw(image).text((8, 8), char, font=font, fill=255)
    return image.tobytes()


BUNDLED_FALLBACK = 'manrope.ttf'  # Cyrillic, Greek and more, shipped with TokenTV
_WINDOWS_FONTS = os.path.join(os.environ.get('WINDIR', 'C:\\Windows'), 'Fonts')
SYSTEM_FONTS = tuple(os.path.join(_WINDOWS_FONTS, name) for name in (
    'malgun.ttf', 'YuGothM.ttc', 'msyh.ttc', 'msjh.ttc', 'meiryo.ttc', 'segoeui.ttf', 'Nirmala.ttf')) + (
    '/System/Library/Fonts/AppleSDGothicNeo.ttc', '/System/Library/Fonts/Hiragino Sans GB.ttc',
    '/System/Library/Fonts/Supplemental/Arial Unicode.ttf', '/Library/Fonts/Arial Unicode.ttf',
    '/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc', '/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc',
    '/usr/share/fonts/google-noto-cjk/NotoSansCJK-Regular.ttc', '/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf',
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf')  # the fonts other scripts are drawn in, where the computer has them


def _has(font, char):
    return char.isspace() or ord(char) < 128 or _glyph(font, char) != _glyph(font, '\U0010ffff')


@functools.lru_cache(maxsize=64)
def _fallbacks(size, bundled, system):
    """The fonts to draw other scripts in at `size`: the bundled one, then those of the computer, as they load."""
    fonts = []
    for path in (str(WEB / bundled),) + tuple(system):
        try:
            fonts.append(ImageFont.truetype(path, max(8, round(size * 0.8))))  # (fuller letters than the pixel font)
        except OSError:  # not on this computer
            continue
    return tuple(fonts)


PLAIN = str.maketrans({'→': '->', '←': '<-', '⇒': '=>', '—': '-', '–': '-', '…': '...', '✓': 'v', '✔': 'v', '✗': 'x',
                       '“': '"', '”': '"', '‘': "'", '’': "'", '•': '·'})  # symbols the pixel font lacks, in its letters


def _say(text, font):
    """(text, font) to draw `text` in: `font` when it has every letter, else the fallback that has the most of the
    letters it lacks (the first such), with only those none of them has as '?' (Korean and an emoji: the Korean in a
    Korean font, the emoji '?'). With no fallback for any, a text with no letter `font` has is left out (''): a row
    of '????' says nothing, while the count and the bar still do."""
    text = ' '.join(str(text).translate(PLAIN).split())
    missing = [c for c in text if not _has(font, c)]
    if not missing:
        return text, font
    best, covered = font, 0
    for other in _fallbacks(getattr(font, 'size', 20), BUNDLED_FALLBACK, SYSTEM_FONTS):
        has = sum(_has(other, c) for c in missing)
        if has > covered:
            best, covered = other, has
        if has == len(missing):
            break
    if not covered and len(missing) == len(text.replace(' ', '')):
        return '', font
    return ''.join(c if _has(best, c) else '?' for c in text), best


def _fit(draw, text, font, width):
    """(text, font): `text` cut with '..' to fit `width` px, in the font it draws in (_say)."""
    text, font = _say(text, font)
    if draw.textlength(text, font=font) <= width:
        return text, font
    while text and draw.textlength(text.rstrip() + '..', font=font) > width:
        text = text[:-1]
    return text.rstrip() + '..', font


def _wrap(draw, text, font, width, lines):
    """(lines, font): `text` over at most `lines` lines of `width` px, the last one cut with '..'."""
    text, font = _say(text, font)
    if not text:
        return [], font
    words, out = text.split(' '), []
    while words and len(out) < lines - 1:
        line = words.pop(0)
        while words and draw.textlength(line + ' ' + words[0], font=font) <= width:
            line += ' ' + words.pop(0)
        if draw.textlength(line, font=font) > width:  # one word wider than the line
            words.insert(0, line)
            break
        out.append(line)
    if words:
        out.append(_fit(draw, ' '.join(words), font, width)[0])
    return out, font


def _counts(session):
    done = sum(t.status == 'completed' for t in session.tasks)
    return done, len(session.tasks)


def _current(session):
    """Index of the task in progress, else of the first one left, else None (all done)."""
    for status in ('in_progress', 'pending'):
        for n, task in enumerate(session.tasks):
            if task.status == status:
                return n
    return None


def _top(cv, session, now):
    """The red STOPPED band for a stopped session; the y where the rest of the screen starts."""
    if session.state != 'stopped':
        return 0
    cv.draw.rectangle((0, 0, 239, BAND - 1), fill=ALERT)
    why = 'ERROR' if getattr(session, 'error', None) else 'WAITING' if getattr(session, 'waiting', False) else 'STOPPED'
    cv.text((120, 5), f'{why} {elapsed_label(now - session.last_activity)}', _pixel(10), '#ffffff', anchor='ma')
    return BAND


def _footer(cv, session, position, total, now, accent=None):
    """How long ago (or that Codex asked you while it works on), and the screen's place among the session screens."""
    asked = session.state == 'working' and getattr(session, 'waiting', False)  # Codex asked, and works on meanwhile
    cv.text((8, FOOT), 'asked you' if asked else elapsed_label(now - session.last_activity) + ' ago', _text(22),
            (accent or ACCENT) if asked else DIM)
    cv.text((232, FOOT), f'{position}/{total}', _text(22), DIM, anchor='ra')


def _cells(cv, box, done, total, accent=ACCENT):
    """Ten cells, filled for the share of tasks done."""
    x0, y0, x1, y1 = box
    filled = round(10 * done / total) if total else 0
    width = (x1 - x0 - 9 * 2) / 10
    for n in range(10):
        left = round(x0 + n * (width + 2))
        cv.draw.rectangle((left, y0, round(left + width) - 1, y1), fill=accent if n < filled else TRACK)


def _icon(draw, x, y, status, accent=ACCENT):
    """A 12x12 status mark at (x, y): a tick when done, a play mark in progress, an empty box when left."""
    if status == 'completed':
        draw.line((x, y + 6, x + 4, y + 11, x + 12, y + 1), fill=DIM, width=3)
    elif status == 'in_progress':
        draw.polygon(((x, y), (x + 11, y + 6), (x, y + 12)), fill=accent)
    else:
        draw.rectangle((x, y, x + 11, y + 11), outline=INK, width=2)


def _window(count, current, rows):
    """(start, end, hidden after) of the tasks shown in `rows` rows: the last one done before the current one, the
    current one and those after it; a row goes to '+N' when some after do not fit."""
    if count <= rows:
        return 0, count, 0
    current = count - 1 if current is None else current
    start = max(0, current - 1)
    end = min(count, start + rows)
    start = max(0, end - rows)
    if end < count:
        end -= 1
    return start, end, count - end


def _palette(session):
    """(accent, current-task ink, header fill, header line, mascot) of a checklist screen: Claude's or Codex's."""
    if getattr(session, 'kind', 'claude') == 'codex':
        return CODEX, CODEX_NOW, '#15162b', '#3b3f7a', 'codex'
    return ACCENT, CURRENT, '#1f1512', '#5c3a2e', 'claude'


def _render_list(session, position, total, now):
    cv = Canvas(BACKGROUND)
    accent, current_ink, fill, line_ink, _ = _palette(session)
    y = _top(cv, session, now)
    done, count = _counts(session)
    cv.draw.rectangle((0, y, 239, y + 31), fill=fill)
    cv.draw.line((0, y + 31, 239, y + 31), fill=line_ink)
    corner = 'DONE' if session.state == 'done' else f'{done}/{count}'
    corner_w = cv.draw.textlength(corner, font=_pixel(13))
    cv.text((233, y + 9), corner, _pixel(13), accent, anchor='ra')
    cv.text((7, y + 2), *_fit(cv.draw, session.title, _text(28), 226 - corner_w - 8), INK)
    _cells(cv, (7, y + 37, 232, y + 43), done, count, accent)
    top, pitch = y + 49, 33
    rows = max(1, (FOOT - top) // pitch)
    start, end, hidden = _window(count, _current(session), rows)
    for row, task in enumerate(session.tasks[start:end]):
        line = top + row * pitch
        _icon(cv.draw, 8, line + 9, task.status, accent)
        colour = DIM if task.status == 'completed' else current_ink if task.status == 'in_progress' else INK
        cv.text((27, line), *_fit(cv.draw, task.title, _text(30), 207), colour)
    if hidden:
        cv.text((27, top + (end - start) * pitch), f'+{hidden} more', _text(30), DIM)
    _footer(cv, session, position, total, now, accent)
    return cv.finish()


def _dots(draw, x, y, tasks, width, accent=ACCENT):
    """A dot per task: full when done, half in progress, empty when left; a count when they would not fit."""
    if len(tasks) * 15 > width:
        return False
    for n, task in enumerate(tasks):
        box = (x + n * 15, y, x + n * 15 + 11, y + 11)
        if task.status == 'completed':
            draw.ellipse(box, fill=accent)
        else:
            draw.ellipse(box, outline=accent, width=1)
            if task.status == 'in_progress':
                draw.pieslice(box, 90, 270, fill=accent)
    return True


def _render_mascot(session, position, total, now):
    cv = Canvas(BACKGROUND)
    accent, current_ink, _, _, mascot = _palette(session)
    y = _top(cv, session, now)
    done, count = _counts(session)
    place_bot(cv.ink, bot_sprite(mascot, 56, 44), (6, y + 6, 56, 44))
    title, font = _wrap(cv.draw, session.title, _text(24), 166, 2)
    for n, line in enumerate(title):
        cv.text((68, y + 2 + n * 20), line, font, INK)
    if not _dots(cv.draw, 68, y + 50, session.tasks, 166, accent):
        cv.text((68, y + 45), f'{done}/{count} done', _text(24), accent)
    box_top = y + 68
    current = _current(session)
    said = next((text for kind, text in reversed(session.actions) if kind == 'message'), None)
    if session.state == 'stopped' and getattr(session, 'error', None):  # why Codex stopped, in place of its task
        label, text = 'ERROR', session.error
    elif session.state == 'stopped' and getattr(session, 'waiting', False):
        label, text = 'WAITING FOR YOU', said or 'Codex asked you something'
    elif current is None:
        label = 'DONE' if session.state == 'done' else 'TASKS'  # (stopped with every task checked: not done)
        text = f'All {count} tasks done' if session.state == 'done' else f'All {count} checked'
    else:
        label = 'DOING' if session.tasks[current].status == 'in_progress' else 'NEXT'
        text = session.tasks[current].title
    lines, font = _wrap(cv.draw, text, _text(30), 216, 2)
    box_bottom = box_top + 24 + 25 * len(lines)
    cv.draw.rounded_rectangle((5, box_top, 234, box_bottom), radius=5, fill='#15161b', outline='#33363d')
    cv.text((13, box_top + 7), label, _pixel(10), accent)
    for n, line in enumerate(lines):
        cv.text((13, box_top + 19 + n * 25), line, font, current_ink)
    left = [t for n, t in enumerate(session.tasks) if t.status != 'completed' and n != current]
    if left:
        top = box_bottom + 7
        cv.text((8, top), 'LEFT', _pixel(10), DIM)
        rows = max(0, (FOOT - (top + 13)) // 24)
        shown = left if len(left) <= rows else left[:max(1, rows - 1)][:rows]
        for n, task in enumerate(shown):
            cv.text((8, top + 12 + n * 24), *_fit(cv.draw, '· ' + task.title, _text(26), 224), '#b3bcc7')
        if len(shown) < len(left) and rows >= 2:
            cv.text((8, top + 12 + len(shown) * 24), f'+{len(left) - len(shown)} more', _text(26), DIM)
    _footer(cv, session, position, total, now, accent)
    return cv.finish()


CODEX = BRAND['codex'][1]  # the light Codex lavender, for ink on a dark screen
CODEX_NOW = '#cdd0ff'


def _action_icon(draw, x, y, kind):
    """A 12x12 mark for an action: $ for a command, a page for a file, a dot in a ring for a tool, a bubble for a
    message (drawn as shapes: no glyph needed)."""
    if kind == 'command':
        draw.line((x, y + 1, x + 6, y + 6, x, y + 11), fill=CODEX, width=2)
        draw.line((x + 7, y + 11, x + 12, y + 11), fill=CODEX, width=2)
    elif kind == 'file':
        draw.polygon(((x + 1, y), (x + 8, y), (x + 11, y + 3), (x + 11, y + 12), (x + 1, y + 12)), outline=CODEX, width=1)
        draw.line((x + 3, y + 6, x + 9, y + 6), fill=CODEX)
        draw.line((x + 3, y + 9, x + 9, y + 9), fill=CODEX)
    elif kind == 'tool':
        draw.ellipse((x, y, x + 11, y + 11), outline=CODEX, width=2)
        draw.ellipse((x + 4, y + 4, x + 7, y + 7), fill=CODEX)
    else:
        draw.rounded_rectangle((x, y, x + 12, y + 8), radius=3, outline=CODEX, width=1)
        draw.polygon(((x + 3, y + 8), (x + 3, y + 12), (x + 7, y + 8)), fill=CODEX)


def _codex_headline(session):
    """(label, text, kind, the actions left for the lines below, newest first): what Codex is doing now, waits for,
    died on, or did last; the action used for the main line is not repeated below it."""
    actions = [action for action in session.actions if action[0] == 'message']  # what Codex says, never its commands
    used = len(actions) - 1 if actions else None
    if session.state == 'stopped' and session.error:
        label, text, kind, used = 'ERROR', session.error, 'message', None
    elif session.state == 'stopped' and session.waiting:
        used = next((n for n in range(len(actions) - 1, -1, -1) if actions[n][0] == 'message'), None)
        label, kind = 'WAITING FOR YOU', 'message'
        text = actions[used][1] if used is not None else 'Codex asked you something'
    else:
        label = {'done': 'DONE', 'stopped': 'NO NEWS'}.get(session.state, 'NOW')
        kind, text = actions[used] if used is not None else ('message', 'Working on it')
    rest = [action for n, action in enumerate(actions) if n != used][::-1]
    return label, text, kind, rest


def _codex_counts(session):
    files = session.turn_files
    return f"{files} file{'' if files == 1 else 's'} changed"


def _render_codex_list(session, position, total, now):
    cv = Canvas(BACKGROUND)
    y = _top(cv, session, now)
    cv.draw.rectangle((0, y, 239, y + 31), fill='#15162b')
    cv.draw.line((0, y + 31, 239, y + 31), fill='#3b3f7a')
    asked = session.state == 'working' and session.waiting
    tag_w = cv.draw.textlength('ASKED YOU', font=_pixel(8)) + 6 if asked else 0
    if asked:
        cv.text((233, y + 12), 'ASKED YOU', _pixel(8), CODEX, anchor='ra')
    cv.text((7, y + 2), *_fit(cv.draw, session.title, _text(28), 226 - tag_w), INK)
    counts = _codex_counts(session)
    counts_w = cv.draw.textlength(counts, font=_text(20))
    cv.text((233, y + 35), counts, _text(20), DIM, anchor='ra')
    cv.text((7, y + 35), *_fit(cv.draw, session.project, _text(20), 220 - counts_w), DIM)
    label, text, kind, earlier = _codex_headline(session)
    cv.text((7, y + 60), label, _pixel(10), CODEX)
    _action_icon(cv.draw, 8, y + 82, kind)
    lines, font = _wrap(cv.draw, text, _text(30), 206, 4 if not earlier else 2)  # what Codex says gets the room
    for n, line in enumerate(lines):
        cv.text((27, y + 73 + n * 25), line, font, CODEX_NOW)
    top = y + 75 + 25 * len(lines)
    rows = max(0, (FOOT - top) // 24)
    for n, (what, said) in enumerate(earlier[:rows]):
        _action_icon(cv.draw, 8, top + n * 24 + 7, what)
        cv.text((27, top + n * 24), *_fit(cv.draw, said, _text(24), 207), '#9aa4b1')
    _footer(cv, session, position, total, now, CODEX)
    return cv.finish()


def _render_codex_mascot(session, position, total, now):
    cv = Canvas(BACKGROUND)
    y = _top(cv, session, now)
    place_bot(cv.ink, bot_sprite('codex', 56, 44), (6, y + 6, 56, 44))
    title, font = _wrap(cv.draw, session.title, _text(24), 166, 2)
    for n, line in enumerate(title):
        cv.text((68, y + 2 + n * 20), line, font, INK)
    cv.text((68, y + 44), *_fit(cv.draw, f'{session.project} · {_codex_counts(session)}', _text(20), 166), DIM)
    label, text, kind, earlier = _codex_headline(session)
    if session.state == 'working' and session.waiting:
        label = 'NOW · ASKED YOU'
    box_top = y + 68
    lines, font = _wrap(cv.draw, text, _text(30), 216, 3 if not earlier else 2)
    box_bottom = box_top + 24 + 25 * len(lines)
    cv.draw.rounded_rectangle((5, box_top, 234, box_bottom), radius=5, fill='#15162b', outline='#3b3f7a')
    cv.text((13, box_top + 7), label, _pixel(10), CODEX)
    for n, line in enumerate(lines):
        cv.text((13, box_top + 19 + n * 25), line, font, CODEX_NOW)
    top = box_bottom + 7
    rows = max(0, (FOOT - top) // 24)
    for n, (what, said) in enumerate(earlier[:rows]):
        _action_icon(cv.draw, 8, top + n * 24 + 7, what)
        cv.text((27, top + n * 24), *_fit(cv.draw, said, _text(24), 207), '#9aa4b1')
    _footer(cv, session, position, total, now, CODEX)
    return cv.finish()


RENDERERS = {'list': _render_list, 'mascot': _render_mascot}
CODEX_RENDERERS = {'list': _render_codex_list, 'mascot': _render_codex_mascot}


def render_session(session, style, position, total, now):
    """The 240x240 RGB screen of `session` in `style`, as screen `position` of `total` in the loop."""
    if style not in RENDERERS:
        raise ValueError('Unknown session screen style')
    codex_activity = getattr(session, 'kind', 'claude') == 'codex' and not session.tasks  # a checklist: its screen
    drawers = CODEX_RENDERERS if codex_activity else RENDERERS
    return drawers[style](session, position, total, now)


FACE_STILL_MS = 6000  # a still face's turn in the loop
SESSION_MS = 6000
STOPPED_MS = 10000  # a stopped session stays longer: it is the one to notice
LONGEST_FRAME_MS = 500  # the SmallTV-Ultra answers the network only between two frames: one of 10 s made every request
# wait for it, so uploads timed out and the clock stayed on an old picture
GIF_LIMIT = LIMITS['tokentv.gif'][0]


def _face_frames(face):
    """The usual face as (RGB frame, ms) pairs: a still picture once for FACE_STILL_MS, a GIF frame by frame."""
    with Image.open(io.BytesIO(face)) as image:
        if face[:4] != b'GIF8':
            return [(image.convert('RGB'), FACE_STILL_MS)]
        frames = []
        for n in range(getattr(image, 'n_frames', 1)):
            image.seek(n)
            frames.append((image.convert('RGB'), image.info.get('duration', 0)))
        return frames


def _one_palette(frames):
    """The frames on one palette: their own colours when there are 256 or fewer, else 256 picked from all of them."""
    try:
        return gif.indexed(frames, 'Session loop')
    except ValueError:
        sheet = Image.new('RGB', (frames[0].width, frames[0].height * len(frames)))
        for n, frame in enumerate(frames):
            sheet.paste(frame, (0, n * frame.height))
        palette = sheet.quantize(colors=256, method=Image.Quantize.MEDIANCUT)
        return [frame.quantize(palette=palette, dither=Image.Dither.NONE) for frame in frames]


def _encode(face_frames, sessions, style, now, longest=None):
    screens = [(render_session(s, style, n, len(sessions), now), STOPPED_MS if s.state == 'stopped' else SESSION_MS)
               for n, s in enumerate(sessions, 1)]
    pairs = face_frames + screens
    return gif.encode(_one_palette([frame for frame, _ in pairs]), [ms for _, ms in pairs], longest)


def session_loop(face, sessions, style, now, drawn=None, longest=None):
    """One GIF with the usual face (`face`, the bytes the clock would get) and then a screen per session, in the order
    given; `face` itself when there are none. When it would be over GIF_LIMIT, sessions leave from the end, the
    stopped ones last; when none fits, `face` again. `drawn`, a list, gets the sessions that made it in.
    `longest`: no frame over that many ms (LONGEST_FRAME_MS, for an Ultra; an SD_PRO adds its own pace to each)."""
    sessions = list(sessions)
    if drawn is not None:
        drawn.clear()
    if not sessions:
        return face
    face_frames = _face_frames(face)
    while sessions:
        loop = _encode(face_frames, sessions, style, now, longest)
        if len(loop) <= GIF_LIMIT:
            if drawn is not None:
                drawn.extend(sessions)
            return loop
        drop = next((n for n in range(len(sessions) - 1, -1, -1) if sessions[n].state != 'stopped'), len(sessions) - 1)
        del sessions[drop]
    return face
