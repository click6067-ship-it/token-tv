"""Programs TokenTV starts by itself open no window on Windows (#20). The background copy runs under pythonw.exe, which
has no console, so a console program it starts without CREATE_NO_WINDOW gets one of its own: a terminal flashed up once
a poll. The poll and the clock search run here as on Windows, on any computer, with no network and nothing really
started: each start is only written down."""
import json
import os
import socket
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock
from urllib.error import HTTPError

from token_tv import device, sources
from token_tv.state import UsageStore
sys.path.insert(0, str(Path(__file__).resolve().parent))  # helpers.py, however the tests are run
from helpers import temp_dir  # noqa: E402

NO_WINDOW = getattr(subprocess, 'CREATE_NO_WINDOW', 0x08000000)  # Windows' flag; Linux and macOS have none


def as_on_windows(test):
    """subprocess has Windows' flag until `test` ends, and sources has it as it would have taken it on import. Off
    Windows the flag is 0, which starts a program the same as no flag at all."""
    for patcher in (mock.patch.object(subprocess, 'CREATE_NO_WINDOW', NO_WINDOW, create=True),
                    mock.patch.object(sources, 'NO_WINDOW', NO_WINDOW)):
        patcher.start()
        test.addCleanup(patcher.stop)


class NoWindowTests(unittest.TestCase):
    def test_a_poll_starts_codex_grok_claude_and_codexbar_without_a_window(self):
        flag = getattr(subprocess, 'CREATE_NO_WINDOW', 0)  # as this computer has it: 0 off Windows
        self.assertEqual(sources.NO_WINDOW & flag, flag)
        as_on_windows(self)
        home = temp_dir(self)
        for name, login in (('codex', {}), ('grok', {'email': 'user@example.com'})):  # a stand-in sign-in, no token
            (home / name).mkdir()
            (home / name / 'auth.json').write_text(json.dumps(login), encoding='utf-8')
        accounts = [
            {'key': 'codex_a', 'alias': 'CODEX A', 'provider': 'codex', 'email': 'user@example.com',
             'source_home': str(home / 'codex')},  # codex app-server, read over RPC
            {'key': 'grok_a', 'alias': 'GROK A', 'provider': 'grok', 'email': 'user@example.com',
             'source_home': str(home / 'grok')},  # grok agent, the same RPC
            {'key': 'claude_a', 'alias': 'CLAUDE A', 'provider': 'claude', 'email': 'user@example.com',
             'source_home': str(home / 'claude'), 'refresh_with_cli': True},  # claude -p, for a token refused below
            {'key': 'copilot_a', 'alias': 'COPILOT A', 'provider': 'copilot', 'email': 'user@example.com',
             'codexbar_command': 'codexbar'},  # codexbar usage
        ]
        refused = HTTPError('https://api.anthropic.com/api/oauth/profile', 401, 'Unauthorized', None, None)
        with mock.patch.dict(os.environ, {'TOKEN_TV_GROK_BIN': 'grok'}), \
                mock.patch.object(sources, 'claude_token', return_value='synthetic'), \
                mock.patch.object(sources, 'json_get', side_effect=refused), \
                mock.patch.object(subprocess, 'Popen', side_effect=FileNotFoundError) as popen, \
                mock.patch.object(subprocess, 'run', side_effect=FileNotFoundError) as run:
            UsageStore(accounts).refresh()
        calls = popen.call_args_list + run.call_args_list  # each start, answered as for a program not installed
        started = [(Path(call.args[0][0]).stem, call.args[0][1]) for call in calls]
        expected = {('codex', 'app-server'), ('grok', 'agent'), ('claude', '-p'), ('codexbar', 'usage')}
        self.assertLessEqual(expected, set(started))
        for program, call in zip(started, calls):
            with self.subTest(program=' '.join(program)):
                self.assertTrue(call.kwargs.get('creationflags', 0) & NO_WINDOW, 'started without CREATE_NO_WINDOW')

    def test_the_clock_search_reads_this_computers_addresses_without_a_window(self):
        as_on_windows(self)
        shown = subprocess.CompletedProcess(['ipconfig'], 0, stdout=b'   IPv4 Address. . . . . . . . . . . : 192.168.77.23\r\n')
        no_route = mock.Mock(**{'connect.side_effect': OSError('no route')})  # the default-route probe finds nothing
        with mock.patch.object(sys, 'platform', 'win32'), mock.patch.object(socket, 'socket', return_value=no_route), \
                mock.patch.object(subprocess, 'run', return_value=shown) as run:
            self.assertEqual(device.local_prefixes(), ['192.168.77'])  # what ipconfig printed is where a clock is looked for
        self.assertEqual(run.call_args_list[0].args[0], ['ipconfig'])
        for call in run.call_args_list:  # under WSL, Windows' ipconfig.exe too
            with self.subTest(tool=call.args[0][0]):
                self.assertTrue(call.kwargs.get('creationflags', 0) & NO_WINDOW, 'started without CREATE_NO_WINDOW')


if __name__ == '__main__':
    unittest.main()
