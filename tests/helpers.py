"""Test helpers: temporary folders that go away with their test, no Arcade season on the computer's own date, and
instants that do not hang on the computer's clock or its time zone."""
import datetime
import os
import tempfile
import time
from pathlib import Path
from unittest import mock

from token_tv import seasons

# Arcade dresses for the season of the date it draws (token_tv/seasons.py), and a season's props move: snow or bats
# cross a still stage, and a loop of a few held pictures becomes one of up to sixty. A test drawing at the computer's
# own time would draw one way on some days and another way on others. So once this module is loaded, a date within a
# day of the computer's own is in no season (a test on the clock can draw a little before or after it), and any other
# date keeps its own, as in TokenTV: a test that pins its instant (noon on 2026-10-28, say) draws in that instant's
# season unless it runs within a day of it. test_seasons.py goes by the date again (SEASON_ON); a test that wants a
# season puts it on (seasons.season_at).
SEASON_ON = seasons.season_on
CLOCK = time.time  # the computer's clock itself, whatever a test patches time.time with


def season_on(day):
    """None within a day of the computer's own date; the season of any other `day` (a datetime.date) as ever."""
    return None if abs((day - datetime.date.fromtimestamp(CLOCK())).days) <= 1 else SEASON_ON(day)


seasons.season_on = season_on


def quiet_noon():
    """An instant for a test that needs one but no particular one: noon on 2027-06-02 (a Wednesday, in no season) on
    this computer's clock, in the zone it is in now. The computer's own time can be anywhere: a minute after its clocks
    went back across midnight (a minute earlier, a later date), or, never set, in 1970's first second (int() of it, 0).
    No zone in tzdata (2026f) changes its clocks within a day of this noon."""
    return time.mktime((2027, 6, 2, 12, 0, 0, 0, 0, -1))


def day_start(day):
    """The second where this computer's date turns to `day` (a datetime.date): the first local time that exists on
    that date, 00:00 as a rule. mktime asked for 00:00 can miss it: where the clocks go back to midnight (the Azores,
    2026-10-25) 00:00 comes twice and mktime can give the second, an hour into the date; where they go forward across
    midnight 00:00 never comes. A date that begins twice (the clocks going back across midnight, as St. John's did each
    fall to 2010; no zone in tzdata 2026f in 2026 or 2027) gives one of its two beginnings."""
    lo = int(time.mktime(day.timetuple()[:3] + (12, 0, 0, 0, 0, -1)))
    lo, hi = lo - 2 * 86400, lo  # two days before noon that day, and its noon
    while hi - lo > 1:
        mid = (lo + hi) // 2
        lo, hi = (lo, mid) if time.localtime(mid)[:3] >= day.timetuple()[:3] else (mid, hi)
    return hi


def temp_dir(test):
    """A new folder for `test`, removed when it ends, pass or fail."""
    folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)  # Windows: a lock still open is no failure
    test.addCleanup(folder.cleanup)
    return Path(folder.name)


def own_tmp(test):
    """The system's temporary folder, for this test and the programs it starts, is a new one removed after it: for
    code that keeps files there by design (the clock locks)."""
    folder = temp_dir(test)
    test.addCleanup(setattr, tempfile, 'tempdir', tempfile.tempdir)
    tempfile.tempdir = str(folder)
    env = mock.patch.dict(os.environ, {'TMPDIR': str(folder), 'TEMP': str(folder), 'TMP': str(folder)})
    env.start()
    test.addCleanup(env.stop)
    return folder


def stepped_over(path, step):
    """Lines of a scene file whose effect the clock never shows when it sees only every `step`-th scene frame: a
    parity test of f (it freezes) or a window of a frame or two (a blink or a glint it steps over). Only the forms
    written in f itself: a timeline derived from f (a beat, a job's own counter) needs its own test."""
    import re
    whole = re.compile(r'\bf\s*%\s*(\d+)\s*(?:in\s*\(([^)]*)\)|==\s*(\d+))')
    turn = re.compile(r'\(?\bf\s*//\s*(\d+)\)?\s*%\s*(\d+)')
    found = []
    for number, line in enumerate(Path(path).read_text(encoding='utf-8').splitlines(), 1):
        code = line.split('#')[0]
        for m in whole.finditer(code):
            period, hits = int(m.group(1)), {int(v) for v in re.findall(r'\d+', m.group(2) or m.group(3))}
            if not any(step * k % period in hits for k in range(period)):
                found.append((number, line.strip()))
        for m in turn.finditer(code):
            every, kinds = int(m.group(1)), int(m.group(2))
            if len({step * k // every % kinds for k in range(4 * every * kinds)}) < 2:
                found.append((number, line.strip()))
        for m in re.finditer(r'\bf\s*%\s*(\d+)', code):
            if int(m.group(1)) > 1 and step % int(m.group(1)) == 0:  # f % 2 or f % 4: the same every picture
                found.append((number, line.strip()))
    return found
