import hashlib
import importlib.util
import json
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
import threading
import unittest
from html.parser import HTMLParser
from http.server import ThreadingHTTPServer
from unittest import mock
from urllib.error import HTTPError
from urllib.request import urlopen
from token_tv.display import STYLES, has_reading, reading, render_page
from token_tv.live import handler
from token_tv.state import UsageStore
from token_tv.web_assets import ASSETS
sys.path.insert(0, str(Path(__file__).resolve().parent))  # helpers.py, however the tests are run
from helpers import off_season, temp_dir

ROOT = Path(__file__).resolve().parents[1]
NODE = shutil.which('node')


class WebAssetTests(unittest.TestCase):
    def test_assets_are_allowlisted_and_dashboard_is_live(self):
        store = UsageStore([])
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(store))
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        root = f'http://127.0.0.1:{server.server_port}'
        try:
            html = urlopen(root).read().decode()
            self.assertIn('/assets/app.js', html)
            for name, mime in [('app.js', 'text/javascript'), ('style.css', 'text/css'), ('tokens.css', 'text/css')]:
                with urlopen(root + '/assets/' + name) as response:
                    self.assertEqual(response.status, 200)
                    self.assertTrue(response.headers['Content-Type'].startswith(mime))
                    self.assertGreater(len(response.read()), 100)
            for path, (_, mime) in ASSETS.items():
                with urlopen(root + path) as response:
                    self.assertEqual(response.headers['Content-Type'], mime, path)
                    self.assertGreater(len(response.read()), 100, path)
            for path in ['/assets/../.runtime/config.json', '/assets/%2e%2e/.runtime/config.json', '/assets/config.json']:
                with self.assertRaises(HTTPError) as caught:
                    urlopen(root + path)
                self.assertEqual(caught.exception.code, 404)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()


class ThemesEndpointTests(unittest.TestCase):
    def test_themes_endpoint_lists_installed_styles(self):
        import json
        from token_tv.display import STYLES
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(UsageStore([])))
        thread = threading.Thread(target=server.serve_forever)
        thread.start()
        try:
            with urlopen(f'http://127.0.0.1:{server.server_port}/themes') as response:
                data = json.load(response)
            self.assertEqual({t['id'] for t in data['themes'] if t['installed']}, set(STYLES))
            self.assertIn('last_attempt_at', data)
        finally:
            server.shutdown()
            server.server_close()
            thread.join()

    def test_demo_build_writes_themes_without_apply(self):
        off_season(self)
        import importlib.util
        import json
        import tempfile
        from pathlib import Path
        root = Path(__file__).resolve().parents[1]
        spec = importlib.util.spec_from_file_location('build_demo', root / 'scripts' / 'build_demo.py')
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        out = temp_dir(self) / 'site'
        module.build(out, 'https://example.com')
        themes = json.loads((out / 'demo-themes.json').read_text(encoding='utf-8'))
        from token_tv.display import STYLES
        self.assertEqual({t['id'] for t in themes['themes'] if t['installed']}, set(STYLES))  # adding a face needs no test edit
        html = (out / 'index.html').read_text(encoding='utf-8')
        self.assertIn('data-demo', html)
        self.assertIn('<a class="brand" href="./"', html)  # also works under the GitHub Pages /token-tv/ path
        self.assertIn('id="gallery"', html)
        self.assertNotIn('★', html)  # no star request in the demo bar
        self.assertIn('id="demo-state"', html)  # the fresh / OLD / missing selector

        display = json.loads((out / 'demo-display.json').read_text(encoding='utf-8'))
        self.assertEqual(display['states'], ['fresh', 'old', 'missing'])
        from token_tv.display import STYLES
        for style in STYLES:  # every face draws all three states
            self.assertEqual({s for s in display['states'] if style in display['state_frames'][s]}, set(display['states']))
        pixel = [display['state_frames'][state]['pixel'] for state in display['states']]
        self.assertEqual(len({(out / path.lstrip('/')).read_bytes() for path in pixel}), 3)  # three different readings,
        self.assertEqual(display['frames'], display['state_frames']['fresh'])  # and the old field still opens on fresh
        for style, path in display['frames'].items():  # the fresh faces stay where issues #1-#6 link them
            self.assertRegex(path, r'^/frames/[a-z-]+\.(jpg|gif)$')
            self.assertTrue((out / path.lstrip('/')).is_file(), path)


# The built demo page's own app.js in Node, on a stand-in page: no browser, no network, no timers. It opens on the
# built demo's files; then the Sample reading is picked as a visitor picks it, and the preview's picture is read.
# The stand-in has what app.js uses on the demo page; a browser feature it starts to use is added here.
PICKS = r"""
const fs = require('fs'), path = require('path'), vm = require('vm');
const [app, site] = process.argv.slice(-2);
class Element {
  constructor(selector = '') {
    this.selector = selector; this.listeners = {}; this.attributes = {};
    this.dataset = {}; this.options = []; this.value = '';
    this.style = {setProperty() {}, removeProperty() {}};
    this.classList = {add() {}, remove() {}, toggle() {}, contains: () => false};
  }
  append() {} prepend() {} replaceChildren() {} remove() {} focus() {} scrollIntoView() {}
  addEventListener(type, listener) { (this.listeners[type] ??= []).push(listener) }
  appendChild(node) { return node }
  insertBefore(node) { return node }
  setAttribute(name, value) { this.attributes[name] = String(value) }
  getAttribute(name) { return this.attributes[name] ?? null }
  hasAttribute(name) { return name in this.attributes }
  removeAttribute(name) { delete this.attributes[name] }
  toggleAttribute(name, on = !this.hasAttribute(name)) {
    on ? this.setAttribute(name, '') : this.removeAttribute(name); return on;
  }
  get src() { return this.getAttribute('src') ?? '' }  // as in a browser, this and the three below are attributes
  set src(url) { this.setAttribute('src', url) }
  querySelector() { return new Element() }
  querySelectorAll() { return [] }
}
for (const name of ['hidden', 'disabled', 'inert']) Object.defineProperty(Element.prototype, name, {
  get() { return this.hasAttribute(name) }, set(on) { this.toggleAttribute(name, Boolean(on)) }});
const found = {}, errors = [];
const document = {
  documentElement: new Element(), body: new Element(), activeElement: null,
  querySelector: selector => found[selector] ??= new Element(selector), querySelectorAll: () => [],
  getElementById: id => document.querySelector('#' + id),
  createElement: () => new Element(), createElementNS: () => new Element(), createDocumentFragment: () => new Element(),
};
document.documentElement.setAttribute('data-demo', '');
const fetch = async url => {  // the built site, served as a static host serves it
  const file = path.join(site, String(url).split('?')[0]);
  if (!fs.statSync(file, {throwIfNoEntry: false})?.isFile()) return {ok: false, status: 404};
  const body = fs.readFileSync(file, 'utf8');
  return {ok: true, status: 200, json: async () => JSON.parse(body), text: async () => body};
};
const change = element => {  // as a visitor's pick: an input event, then a change event
  if (element.disabled || element.hidden || element.inert) throw Error(element.selector + ' cannot be picked');
  let heard = 0;
  for (const type of ['input', 'change']) {
    for (const listener of [element['on' + type], ...(element.listeners[type] || [])]) {
      if (typeof listener !== 'function') continue;
      heard++; listener.call(element, {type, target: element, currentTarget: element});
    }
  }
  if (!heard) throw Error('nothing listens to ' + element.selector);
};
process.on('unhandledRejection', error => errors.push(String(error)));
vm.runInContext(fs.readFileSync(app, 'utf8'), vm.createContext({document, fetch, navigator: {},
  console: new console.Console(process.stderr),  // the page's own lines stay out of the answer below
  setInterval: () => 0, clearInterval() {}, setTimeout: () => 0, clearTimeout() {}}));
setImmediate(() => {  // the page has read the demo's files by now
  const frame = document.querySelector('#frame'), pick = document.querySelector('#demo-state');
  const shown = {opened: frame.src, picked: []};
  for (const state of ['old', 'missing', 'fresh', 'missing']) {
    pick.value = state; change(pick); shown.picked.push([state, frame.src]);
  }
  const face = document.querySelector('#clock-style');
  face.value = 'pixel';
  try { change(face) } catch (error) { errors.push(String(error)) }
  console.log(JSON.stringify({...shown, face: frame.src, errors}));
});
"""


class DemoPage(HTMLParser):
    """The built demo page as a browser reads it: the scripts it loads, and its Sample reading select: each tag with its
    attributes and text, the readings it offers, the name each goes by, and the one it opens on."""

    def __init__(self, html):
        super().__init__()
        self.scripts, self.switch, self.inside = [], [], False
        self.feed(html)
        options = [(attributes, text.strip()) for tag, attributes, text in self.switch if tag == 'option']
        self.choices = [attributes.get('value', text) for attributes, text in options]
        self.names = [attributes.get('label') or text for attributes, text in options]
        selected = [choice for choice, (attributes, _) in zip(self.choices, options) if 'selected' in attributes]
        self.opens_on = selected[-1:] or self.choices[:1]

    def handle_starttag(self, tag, attrs):
        attributes = dict(attrs)
        if tag == 'script' and 'src' in attributes:
            self.scripts.append(attributes['src'])
        if tag == 'select':
            self.inside = attributes.get('id') == 'demo-state'
        if self.inside and tag in ('select', 'optgroup', 'option'):
            self.switch.append([tag, attributes, ''])

    def handle_data(self, text):
        if self.inside:
            self.switch[-1][2] += text

    def handle_endtag(self, tag):
        if tag == 'select':
            self.inside = False


class DemoStateTests(unittest.TestCase):
    """The demo's Sample reading switch (#15) shows the face in the preview with a fresh reading, the same reading OLD,
    or none. Every face has its own picture of each, and picking one shows it at once."""

    @classmethod
    def setUpClass(cls):
        spec = importlib.util.spec_from_file_location('build_demo', ROOT / 'scripts' / 'build_demo.py')
        cls.demo = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(cls.demo)
        cls.now = time.mktime((2026, 11, 18, 12, 0, 0, 0, 0, -1))  # one instant out of season: only the reading changes
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        cls.addClassCleanup(folder.cleanup)
        cls.site = Path(folder.name) / 'site'
        with mock.patch('time.time', return_value=cls.now):  # Arcade and Space move with the clock
            cls.demo.build(cls.site, 'https://example.com')
            cls.drawn = {state: {style: render_page(rows, style=style) for style in STYLES}
                         for state, rows in cls.demo.demo_payloads(cls.now).items()}  # each reading drawn by itself
        cls.display = json.loads((cls.site / 'demo-display.json').read_text(encoding='utf-8'))
        cls.page = DemoPage((cls.site / 'index.html').read_text(encoding='utf-8'))

    def test_every_face_has_its_own_picture_of_each_reading(self):
        readings = self.demo.demo_payloads(self.now)
        for key, fresh in readings['fresh']['accounts'].items():
            old, missing = readings['old']['accounts'][key], readings['missing']['accounts'][key]
            self.assertTrue(has_reading(fresh) and not reading(fresh)[2], key)  # fresh: a reading, not OLD
            self.assertEqual(old['windows'], fresh['windows'], key)  # OLD keeps every number,
            self.assertTrue(has_reading(old) and all(reading(old, w)[2] for w in old['windows']), key)  # each marked
            self.assertEqual(missing['windows'], [], key)  # and the missing one has none, not even a 0
        page, choices = self.page, self.page.choices
        self.assertEqual([tag for tag, _, _ in page.switch].count('select'), 1, 'one Sample reading select on the page')
        for tag, attributes, _ in page.switch:
            self.assertFalse({'disabled', 'hidden', 'inert'} & set(attributes), f'{tag} {attributes} cannot be picked')
        self.assertEqual(page.opens_on, ['fresh'])  # shown until one is picked, as the preview opens on fresh
        self.assertCountEqual(choices, self.display['states'])  # what the page offers,
        self.assertEqual(set(self.display['state_frames']), set(choices))  # a set of pictures for each,
        said = {'fresh': 'fresh', 'old': 'old|stale', 'missing': 'missing|no data'}
        for state, name in zip(choices, page.names):
            self.assertRegex(name.lower(), said[state])  # and a name that says which it is

        def digest(image):
            return hashlib.sha256(image).hexdigest()[:12]
        for style in STYLES:
            with self.subTest(face=style):
                files = [digest((self.site / self.display['state_frames'][state][style].lstrip('/')).read_bytes())
                         for state in choices]
                self.assertEqual(files, [digest(self.drawn[state][style]) for state in choices])  # each reading's own,
                self.assertEqual(len(set(files)), 3)  # and three different pictures

    @unittest.skipUnless(NODE, 'needs Node')
    def test_picking_a_reading_shows_its_picture_at_once(self):
        script = temp_dir(self) / 'picks.js'
        script.write_text(PICKS, encoding='utf-8')
        app, = self.page.scripts  # the one script the built page loads, from the built site
        done = subprocess.run([NODE, str(script), str(self.site / app.lstrip('/')), str(self.site)],
                              capture_output=True, text=True, timeout=60)
        self.assertEqual(done.returncode, 0, done.stderr)
        shown = json.loads(done.stdout)
        frames, face = self.display['state_frames'], self.display['style']  # the face the demo opens on
        picked, errors = shown['picked'], shown['errors']  # [reading, picture] right after each pick; what the page threw
        self.assertEqual(shown['opened'], frames['fresh'][face], errors)  # it opens on the fresh reading;
        self.assertEqual({state for state, _ in picked}, set(frames), errors)  # every reading picked in turn
        self.assertEqual(picked, [[state, frames[state][face]] for state, _ in picked], errors)  # shows its own,
        self.assertEqual(shown['face'], frames['missing']['pixel'], errors)  # another face keeps the reading picked,
        self.assertEqual(errors, [])  # and the page threw nothing


class GalleryTests(unittest.TestCase):
    def setUp(self):
        from pathlib import Path
        web = Path(__file__).resolve().parents[1] / 'token_tv' / 'web'
        self.html = (web / 'index.html').read_text(encoding='utf-8')
        self.js = (web / 'app.js').read_text(encoding='utf-8')

    def test_dashboard_has_visible_gallery_with_neutral_links(self):
        panel_start = self.html.index('id="clock-panel"')
        panel_end = self.html.index('</aside>', panel_start)
        gallery = self.html.index('id="gallery"')
        self.assertFalse(panel_start < gallery < panel_end)  # visible, not hidden inside the clock panel
        self.assertIn('href="#gallery"', self.html)  # direct entry from the top bar
        self.assertIn('https://github.com/click6067-ship-it/token-tv/blob/main/docs/clock-faces.md', self.html)
        self.assertIn('https://github.com/click6067-ship-it/token-tv/issues/new?template=share_a_face.md', self.html)
        for label in ('Gallery', 'Make a face', 'Share a face'):
            self.assertIn(label, self.html)
        self.assertIn("'theme-thumb'", self.js)  # each card carries a real rendered thumbnail

    def test_no_star_or_fork_request_in_dashboard(self):
        for text in (self.html, self.js):
            self.assertNotIn('Fork it', text)
            self.assertNotRegex(text.lower(), r'\bstar\b|★')
        self.assertIn('docs/setup.md', self.js)
        self.assertNotIn('#quick-start', self.js)
