"""店の外へのバックアップ（restic）の単体テスト。本物の restic は使わない。"""
import logging
import os
import tempfile
import unittest
from pathlib import Path

from barstandby import messages, offsite
from barstandby.alerts import AlertBook
from barstandby.config import ConfigError
from barstandby.runner import Result
from tests.helpers import FakeRunner, at, make_config

# 明らかな偽物の秘密（本物ではない）
FAKE_REPO = 'FAKE-REPO-URL-do-not-leak'
FAKE_KEY = 'FAKE-KEY-do-not-leak'
FAKE_PW = '/etc/FAKE-pw-file-do-not-leak'

NOW = at(2026, 12, 10, 5, 0)


def ok():
    return Result(0, b'', b'')


class OffsiteTest(unittest.TestCase):
    def setUp(self):
        self._td = tempfile.TemporaryDirectory()
        self.addCleanup(self._td.cleanup)
        self.tmp = Path(self._td.name)
        self.env_file = self.tmp / 'offsite.env'
        self.cfg = make_config(self.tmp, offsite_env_file=self.env_file)
        self.cfg.snapshots_dir.mkdir(parents=True)
        self.snap = self.cfg.snapshots_dir / '20261210T045900_0-1000000.dump'
        self.snap.write_bytes(b'x')
        self.sent = []
        self.alerts = AlertBook(self.tmp / 'alerts.json', lambda text, **kw: self.sent.append(text) or True)
        self.write_env(f'RESTIC_REPOSITORY={FAKE_REPO}\nRESTIC_PASSWORD_FILE={FAKE_PW}\n'
                       f'AWS_SECRET_ACCESS_KEY={FAKE_KEY}\n')

    def write_env(self, text, mode=0o600):
        self.env_file.write_text(text)
        os.chmod(self.env_file, mode)

    def runner(self, backup=None, forget=None):
        return FakeRunner([(['restic', 'backup'], backup or ok()),
                           (['restic', 'forget'], forget or ok())])

    def test_commands_and_env(self):
        r = self.runner()
        self.assertEqual(offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW), 'ok')
        self.assertEqual(r.calls[0], ['restic', 'backup', '--tag', 'bar-pos', '--host', 'bar-pos-standby',
                                      str(self.snap), str(self.cfg.uploads_dir)])
        self.assertEqual(r.calls[1], ['restic', 'forget', '--tag', 'bar-pos', '--host', 'bar-pos-standby',
                                      '--group-by', 'host,tags', '--keep-daily', '90', '--prune'])
        for kw in r.kwargs:
            self.assertEqual(kw['timeout'], 3600)
            self.assertTrue(kw['clean_env'])
            self.assertEqual(kw['env'], {
                'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin',
                'HOME': '/root', 'RESTIC_REPOSITORY': FAKE_REPO, 'RESTIC_PASSWORD_FILE': FAKE_PW,
                'AWS_SECRET_ACCESS_KEY': FAKE_KEY})

    def test_success_runs_exactly_two_commands(self):
        r = self.runner()
        offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW)
        self.assertEqual([c[:2] for c in r.calls], [['restic', 'backup'], ['restic', 'forget']])

    def test_env_file_must_be_private(self):
        self.write_env(f'RESTIC_REPOSITORY={FAKE_REPO}\nRESTIC_PASSWORD_FILE={FAKE_PW}\n', 0o644)
        with self.assertRaises(ConfigError):
            offsite.load_env(self.env_file)

    def test_failure_alerts_without_secrets(self):
        leak = Result(1, FAKE_REPO.encode(), f'{FAKE_REPO} {FAKE_KEY}'.encode())
        r = self.runner(backup=leak)
        with self.assertLogs('barstandby.offsite', level='DEBUG') as cm:
            res = offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW)
        self.assertEqual(res, 'failed')
        self.assertEqual(len(r.calls), 1)  # forget へ進まない
        self.assertEqual(self.sent, [messages.offsite_failed(NOW)])
        blob = '\n'.join(cm.output) + '\n'.join(self.sent)
        for secret in (FAKE_REPO, FAKE_KEY, FAKE_PW):
            self.assertNotIn(secret, blob)
        self.assertIn('restic backup exit:1', blob)

    def test_forget_failure_is_failed(self):
        self.alerts.fire('offsite_failed', 'old', at(2026, 12, 9, 5, 0))
        self.sent.clear()
        r = self.runner(forget=Result(1, b'', b''))
        with self.assertLogs('barstandby.offsite', level='DEBUG') as cm:
            res = offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW)
        self.assertEqual(res, 'failed')
        self.assertIn('restic forget exit:1', '\n'.join(cm.output))
        self.assertNotIn(messages.offsite_ok(), self.sent)

    def test_timeout_and_missing_command_are_failed(self):
        for code in (124, 127):
            r = self.runner(backup=Result(code, b'', b''))
            with self.assertLogs('barstandby.offsite', level='DEBUG'):
                self.assertEqual(offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW),
                                 'failed')

    def test_env_file_problem_alerts(self):
        self.env_file.unlink()
        r = self.runner()
        with self.assertLogs('barstandby.offsite', level='DEBUG'):
            res = offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW)
        self.assertEqual(res, 'failed')
        self.assertEqual(r.calls, [])
        self.assertEqual(self.sent, [messages.offsite_failed(NOW)])

    def test_env_file_invalid_utf8_alerts(self):
        self.env_file.write_bytes(b'RESTIC_REPOSITORY=\xff\xfe\n')
        os.chmod(self.env_file, 0o600)
        r = self.runner()
        with self.assertLogs('barstandby.offsite', level='DEBUG') as cm:
            res = offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW)
        self.assertEqual(res, 'failed')
        self.assertEqual(r.calls, [])
        self.assertEqual(self.sent, [messages.offsite_failed(NOW)])
        self.assertIn('UnicodeDecodeError', '\n'.join(cm.output))

    def test_no_snapshot(self):
        self.snap.unlink()
        r = self.runner()
        with self.assertLogs('barstandby.offsite', level='WARNING'):
            res = offsite.run_offsite(self.cfg, runner=r, alerts=self.alerts, now=NOW)
        self.assertEqual(res, 'no_snapshot')
        self.assertEqual(r.calls, [])
        self.assertEqual(self.sent, [])

    def test_success_clears_alert(self):
        self.alerts.fire('offsite_failed', 'old', at(2026, 12, 9, 5, 0))
        self.sent.clear()
        res = offsite.run_offsite(self.cfg, runner=self.runner(), alerts=self.alerts, now=NOW)
        self.assertEqual(res, 'ok')
        self.assertEqual(self.sent, [messages.offsite_ok()])

    def test_load_env_parses_comments_and_quotes(self):
        self.write_env('# コメント\n\n  RESTIC_REPOSITORY = "a b" \n'
                       "RESTIC_PASSWORD_FILE='/p'\nX_1=\"unterminated\nY=it's=ok\n")
        env = offsite.load_env(self.env_file)
        self.assertEqual(env, {'RESTIC_REPOSITORY': 'a b', 'RESTIC_PASSWORD_FILE': '/p',
                               'X_1': '"unterminated', 'Y': "it's=ok"})

    def test_load_env_requires_keys(self):
        for text in ('RESTIC_REPOSITORY=a\n', 'RESTIC_PASSWORD_FILE=a\n',
                     'RESTIC_REPOSITORY=a\nRESTIC_PASSWORD_FILE=\n',
                     'RESTIC_REPOSITORY=a\nRESTIC_PASSWORD_FILE=""\n'):
            self.write_env(text)
            with self.assertRaises(ConfigError, msg=text):
                offsite.load_env(self.env_file)

    def test_load_env_error_hides_values(self):
        for bad in (f'{FAKE_KEY}\n', f'1BAD-KEY={FAKE_KEY}\n', f'BAD KEY={FAKE_KEY}\n'):
            self.write_env('RESTIC_REPOSITORY=a\nRESTIC_PASSWORD_FILE=b\n' + bad)
            with self.assertRaises(ConfigError) as cm:
                offsite.load_env(self.env_file)
            self.assertNotIn(FAKE_KEY, str(cm.exception) + cm.exception.key)
            self.assertIn('3', str(cm.exception))  # 行番号


if __name__ == '__main__':
    unittest.main()
