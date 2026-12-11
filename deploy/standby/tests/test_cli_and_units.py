"""コマンド・systemd ユニット・sudoers・compose の上書きの文面と、CLI の動き。

ネットワーク・root・本物の ssh/arping/ip/systemctl/restic/docker を使うサブコマンドは動かさない（--help だけ）。
"""
import base64
import hashlib
import hmac
import io
import json
import os
import re
import signal
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from barstandby import failover, pin
from barstandby.__main__ import (SUBCOMMANDS, _notifier, install_sigterm_as_exception, known_hosts_has,
                                 read_attempt)

ROOT = Path(__file__).resolve().parent.parent  # deploy/standby
SYSTEMD = ROOT / 'systemd'
WEBHOOK = 'https://discord.com/api/webhooks/1/SECRETTOKEN'
PING = 'https://hc-ping.com/SECRETPING'


def unit(name: str) -> str:
    return (SYSTEMD / name).read_text(encoding='utf-8')


def unit_section(name: str, section: str) -> list[str]:
    """ユニットの [section] の行（コメントと空行を除く）。"""
    lines, inside = [], False
    for line in unit(name).splitlines():
        if line.startswith('['):
            inside = line == f'[{section}]'
            continue
        if inside and line and not line.startswith(('#', ';')):
            lines.append(line)
    return lines


def cli(*args, conf=None, input=None):
    argv = [sys.executable, '-m', 'barstandby']
    if conf is not None:
        argv += ['--config', str(conf)]
    r = subprocess.run(argv + list(args), cwd=ROOT, capture_output=True, text=True,
                       input=input, timeout=60, start_new_session=True)  # 端末（/dev/tty）から getpass が読まないように
    return r


def write_env(tmp: Path, *, webhook=WEBHOOK, ping=PING, secrets_mode=0o600,
              with_pin=True, known_hosts_text=None, standby_extra='') -> Path:
    """check-config が全部 OK になる一式を tmp に作り、設定ファイルの道を返す。standby_extra は [standby] に足す行。"""
    tmp = Path(tmp)
    ssh = tmp / 'ssh'
    ssh.mkdir()
    (ssh / 'id').write_text('KEY')
    os.chmod(ssh / 'id', 0o600)
    kh = ssh / 'known_hosts'
    kh.write_text(known_hosts_text if known_hosts_text is not None
                  else 'MAIN_IP ssh-ed25519 AAAAFAKE\n')
    os.chmod(kh, 0o644)
    secrets = tmp / 'secrets.conf'
    secrets.write_text(f'[discord]\nwebhook_url = {webhook}\nmention = <@1>\n'
                       f'[healthcheck]\nping_url = {ping}\n')
    os.chmod(secrets, secrets_mode)
    pin_path = tmp / 'pin.json'
    if with_pin:
        pin.set_pin(pin_path, '4321')
    (tmp / 'restic-password').write_text('PW')
    os.chmod(tmp / 'restic-password', 0o600)
    env = tmp / 'offsite.env'
    env.write_text(f'RESTIC_REPOSITORY=/nowhere\nRESTIC_PASSWORD_FILE={tmp / "restic-password"}\n')
    os.chmod(env, 0o600)
    conf = tmp / 'standby.conf'
    conf.write_text(
        '[main]\nip = MAIN_IP\nssh_user = <export-user>\n'
        f'ssh_key = {ssh / "id"}\nknown_hosts = {kh}\n'
        f'[standby]\nip = STANDBY_IP\ndata_dir = {tmp / "data"}\nrun_dir = {tmp / "run"}\n{standby_extra}'
        f'[files]\nsecrets = {secrets}\npin = {pin_path}\noffsite_env = {env}\n')
    return conf


class UnitFilesTest(unittest.TestCase):
    def test_units_call_known_subcommands(self):
        found = 0
        for p in sorted(SYSTEMD.glob('*.service')):
            for line in p.read_text(encoding='utf-8').splitlines():
                if line.startswith('ExecStart='):
                    m = re.fullmatch(r'ExecStart=/usr/local/sbin/bar-pos-standby (\S+)', line)
                    self.assertIsNotNone(m, f'{p.name}: {line}')
                    self.assertIn(m.group(1), SUBCOMMANDS)
                    found += 1
        self.assertEqual(found, 6)

    def test_timer_schedules(self):
        self.assertIn('OnCalendar=*-*-* *:*:00\n', unit('bar-pos-standby-tick.timer'))
        self.assertIn('AccuracySec=1s\n', unit('bar-pos-standby-tick.timer'))
        self.assertIn('OnCalendar=*-*-* *:30:00\n', unit('bar-pos-standby-restorecheck.timer'))
        off = unit('bar-pos-standby-offsite.timer')
        self.assertIn('OnCalendar=*-*-* 07:30:00\n', off)
        self.assertIn('Persistent=true\n', off)
        for t in ('tick', 'restorecheck', 'offsite'):
            body = unit(f'bar-pos-standby-{t}.timer')
            self.assertIn('[Install]\nWantedBy=timers.target', body)

    def test_service_fixed_values(self):
        self.assertIn('TimeoutStartSec=55\n', unit('bar-pos-standby-tick.service'))
        self.assertIn('TimeoutStartSec=900\n', unit('bar-pos-standby-restorecheck.service'))
        self.assertIn('TimeoutStartSec=600\n', unit('bar-pos-standby-failover.service'))
        boot = unit('bar-pos-standby-boot.service')
        self.assertIn('After=network-online.target docker.service\n', boot)
        self.assertIn('Wants=network-online.target\n', boot)
        self.assertIn('WantedBy=multi-user.target', boot)
        for n in ('tick', 'restorecheck', 'offsite', 'failover'):
            self.assertNotIn('[Install]', unit(f'bar-pos-standby-{n}.service'))
        for n in ('tick', 'restorecheck', 'offsite', 'failover', 'boot'):
            self.assertIn('Type=oneshot\n', unit(f'bar-pos-standby-{n}.service'))

    def test_unit_extra_values(self):
        for n in ('tick', 'restorecheck', 'offsite', 'failover', 'boot'):
            self.assertIn('UMask=0077\n', unit(f'bar-pos-standby-{n}.service'), n)
        self.assertNotIn('UMask', unit('bar-pos-standby-web.service'))
        self.assertIn('TimeoutStartSec=7500\n', unit('bar-pos-standby-offsite.service'))
        self.assertIn('TimeoutStopSec=300\n', unit('bar-pos-standby-failover.service'))
        # 起動時の戻しの最悪の見積り（リンク 30＋ARP の試し直し≒155＋ip 20＋compose up 300 ≒ 505 秒）に余裕を見る
        self.assertIn('TimeoutStartSec=600\n', unit('bar-pos-standby-boot.service'))

    def test_tick_is_ordered_after_boot(self):
        # 再起動の直後は、毎分の処理を起動時の戻し（boot）が終わるまで待たせる（誤った「IP を持っていません」を防ぐ）。
        # 順番だけで、boot を引き込んだり、boot の成否に縛られたりはしない
        tick = unit_section('bar-pos-standby-tick.service', 'Unit')
        self.assertIn('After=bar-pos-standby-boot.service', tick)
        for key in ('Wants=', 'Requires=', 'Requisite=', 'BindsTo=', 'PartOf='):
            self.assertEqual([ln for ln in unit('bar-pos-standby-tick.service').splitlines()
                              if ln.startswith(key)], [], key)
        self.assertNotIn('After=bar-pos-standby-boot.service',
                         '\n'.join(unit_section('bar-pos-standby-tick.service', 'Service')))

    def test_web_unit_user_and_no_nonewprivileges(self):
        web = unit('bar-pos-standby-web.service')
        for line in ('User=barstandby\n', 'Group=barstandby\n', 'Restart=always\n', 'RestartSec=2\n',
                     'WantedBy=multi-user.target'):
            self.assertIn(line, web)
        self.assertNotIn('NoNewPrivileges', web)
        self.assertIn('ExecStart=/usr/local/sbin/bar-pos-standby web\n', web)

    def test_sudoers_single_line(self):
        lines = [ln for ln in (ROOT / 'sudoers/bar-pos-standby-web').read_text(encoding='utf-8').splitlines()
                 if ln.strip() and not ln.lstrip().startswith('#')]
        self.assertEqual(lines, [
            'barstandby ALL=(root) NOPASSWD: /usr/local/sbin/bar-pos-standby root-probe, '
            '/usr/local/sbin/bar-pos-standby root-failover'])

    def test_compose_override_paths(self):
        text = (ROOT / 'compose.standby.yml').read_text(encoding='utf-8')
        code = [ln for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith('#')]
        self.assertIn('      - /var/lib/bar-pos-standby/uploads:/app/uploads', code)
        self.assertIn('      - /var/lib/bar-pos-standby/uploads:/usr/share/nginx/html/uploads', code)
        self.assertFalse([ln for ln in code if ':ro' in ln])
        self.assertEqual(len(code), 7, code)  # services/server/volumes/行/client/volumes/行

    def test_bin_wrapper_isolated(self):
        body = (ROOT / 'bin/bar-pos-standby').read_text(encoding='utf-8').splitlines()
        self.assertEqual(body[0], '#!/usr/bin/python3 -I')
        self.assertIn("sys.path.insert(0, '/usr/local/lib/bar-pos-standby')", body)
        self.assertTrue(any('barstandby.__main__.main()' in ln for ln in body))
        self.assertTrue(os.access(ROOT / 'bin/bar-pos-standby', os.X_OK))


class CliTest(unittest.TestCase):
    def test_cli_help_for_every_subcommand(self):
        for sub in SUBCOMMANDS:
            r = cli(sub, '--help')
            self.assertEqual(r.returncode, 0, f'{sub}: {r.stderr}')

    def test_read_attempt_strips_newline(self):
        self.assertEqual(read_attempt(io.StringIO('4321\n')), '4321')
        self.assertEqual(read_attempt(io.StringIO('4321\r\n')), '4321')
        self.assertEqual(read_attempt(io.StringIO('4321\nnext\n')), '4321')
        self.assertEqual(read_attempt(io.StringIO('1' * 100 + '\n')), '1' * 64)
        self.assertEqual(read_attempt(io.StringIO('')), '')

    def test_demote_requires_yes(self):
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d))
            r = cli('demote', conf=conf)
            self.assertEqual(r.returncode, 2)
            self.assertIn('予備機のレジを止め、メイン機のアドレス（MAIN_IP）を外します。メイン機を MAIN_IP に戻す前に、'
                          'README「メイン機へ戻す」の手順③として --yes を付けて実行してください', r.stderr + r.stdout)
            self.assertFalse((Path(d) / 'data').exists())  # 何もしない

    def test_pause_range(self):
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d))
            self.assertEqual(cli('pause', '0', conf=conf).returncode, 2)
            self.assertEqual(cli('pause', '1441', conf=conf).returncode, 2)
            self.assertEqual(cli('pause', 'abc', conf=conf).returncode, 2)
            r = cli('pause', '60', conf=conf)
            self.assertEqual(r.returncode, 0, r.stderr)
            data = json.loads((Path(d) / 'data/state/alerts.json').read_text())
            self.assertTrue(data['paused_until'])
            self.assertEqual(cli('resume', conf=conf).returncode, 0)
            data = json.loads((Path(d) / 'data/state/alerts.json').read_text())
            self.assertIsNone(data['paused_until'])

    def test_sigterm_becomes_exception(self):
        before = signal.getsignal(signal.SIGTERM)
        previous = install_sigterm_as_exception()
        try:
            with self.assertRaises(failover.Terminated) as cm:
                os.kill(os.getpid(), signal.SIGTERM)
                time.sleep(0.05)  # 受け手が動く時間
            self.assertNotIsInstance(cm.exception, Exception)  # 広い except に握られない
            os.kill(os.getpid(), signal.SIGTERM)  # 2回目は無視（ここで例外が出ないこと）
        finally:
            signal.signal(signal.SIGTERM, previous)
        self.assertEqual(signal.getsignal(signal.SIGTERM), before)

    def test_notifier_survives_broken_secrets(self):
        import logging
        from barstandby.config import load_config
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d))
            (Path(d) / 'secrets.conf').write_bytes(b'[discord]\nwebhook_url = \xff\xfe\n')
            os.chmod(Path(d) / 'secrets.conf', 0o600)
            cfg = load_config(conf)
            with self.assertLogs('barstandby.cli', level=logging.WARNING):
                secrets, book = _notifier(cfg)
                self.assertFalse(book.send('x'))
            self.assertIsNone(secrets)
            self.assertEqual(book.mention, '')

    def test_root_failover_hands_the_alert_book_to_the_request(self):
        # 締め出しが始まったときに知らせられるよう、通知の控えを依頼の処理へ渡す。標準出力は JSON だけ
        from unittest import mock
        from barstandby import __main__ as cli
        from barstandby.config import load_config
        with tempfile.TemporaryDirectory() as d:
            cfg = load_config(write_env(Path(d)))
            book = object()
            out = io.StringIO()
            with mock.patch.object(cli, '_notifier', return_value=(None, book)), \
                    mock.patch.object(cli.root_helper, 'request_failover',
                                      return_value={'accepted': False, 'reason': 'bad_pin'}) as req, \
                    mock.patch.object(cli.sys, 'stdin', io.StringIO('1234\n')), \
                    mock.patch.object(cli.sys, 'stdout', out):
                rc = cli.cmd_root_failover(cfg, None)
        self.assertEqual(rc, 0)
        self.assertIs(req.call_args.kwargs.get('alerts'), book)
        self.assertEqual(req.call_args.kwargs['attempt'], '1234')
        self.assertEqual(json.loads(out.getvalue()), {'accepted': False, 'reason': 'bad_pin'})

    def test_known_hosts_plain_and_hashed(self):
        with tempfile.TemporaryDirectory() as d:
            kh = Path(d) / 'known_hosts'
            kh.write_text('# c\nother,MAIN_IP ssh-ed25519 AAAA\n')
            self.assertTrue(known_hosts_has(kh, 'MAIN_IP'))
            self.assertFalse(known_hosts_has(kh, 'STANDBY_IP'))
            kh.write_text('[MAIN_IP]:22 ssh-ed25519 AAAA\n')
            self.assertTrue(known_hosts_has(kh, 'MAIN_IP'))
            salt = b'saltsaltsaltsaltsalt'
            digest = hmac.new(salt, b'MAIN_IP', hashlib.sha1).digest()
            kh.write_text(f'|1|{base64.b64encode(salt).decode()}|{base64.b64encode(digest).decode()}'
                          ' ssh-ed25519 AAAA\n')
            self.assertTrue(known_hosts_has(kh, 'MAIN_IP'))
            self.assertFalse(known_hosts_has(kh, 'STANDBY_IP'))
            self.assertFalse(known_hosts_has(Path(d) / 'none', 'MAIN_IP'))

    def test_check_config_hides_values(self):
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d))
            r = cli('check-config', conf=conf)
            self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
            self.assertNotIn('SECRET', r.stdout + r.stderr)
            self.assertEqual(r.stdout.count(': OK'), 8, r.stdout)
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d), webhook='')
            r = cli('check-config', conf=conf)
            self.assertEqual(r.returncode, 1)
            self.assertIn('Discord: NG', r.stdout)

    def test_check_config_ng_reasons_hide_values(self):
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d), secrets_mode=0o644, known_hosts_text='OTHER ssh-ed25519 AAAA\n')
            r = cli('check-config', conf=conf)
            self.assertEqual(r.returncode, 1)
            out = r.stdout + r.stderr
            self.assertIn('秘密ファイルの権限: NG', out)
            self.assertIn('メイン機のホスト鍵: NG', out)
            for secret in ('SECRETTOKEN', 'SECRETPING', 'MAIN_IP', 'STANDBY_IP', '4321'):
                self.assertNotIn(secret, out)
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d), with_pin=False)
            r = cli('check-config', conf=conf)
            self.assertIn('暗証番号: NG', r.stdout)
        r = cli('check-config', conf=Path(tempfile.gettempdir()) / 'no-such-standby.conf')
        self.assertEqual(r.returncode, 1)
        self.assertEqual(r.stdout.count('\n'), 1)
        self.assertIn('設定ファイル: NG', r.stdout)

    def test_check_config_rejects_production_names_for_check(self):
        cases = [('check_db_name = bardb\n', '確認用の DB 名（check_db_name）が本番の DB 名（db_name）と同じです'),
                 ('check_role = bar\n', '確認用の DB ユーザー（check_role）が本番の DB ユーザーか postgres と同じです'),
                 ('check_role = postgres\n', '確認用の DB ユーザー（check_role）が本番の DB ユーザーか postgres と同じです')]
        for extra, reason in cases:
            with self.subTest(extra=extra), tempfile.TemporaryDirectory() as d:
                conf = write_env(Path(d), standby_extra=extra)
                r = cli('check-config', conf=conf)
                self.assertEqual(r.returncode, 1)
                self.assertEqual(r.stdout, f'設定ファイル: NG（{reason}）\n')

    def test_set_pin_rejects_bad_form_without_echo(self):
        # getpass は端末が無いと標準入力から読む
        with tempfile.TemporaryDirectory() as d:
            conf = write_env(Path(d), with_pin=False)
            r = cli('set-pin', conf=conf, input='12\n12\n')
            self.assertEqual(r.returncode, 1)
            self.assertIn('暗証番号は4〜8桁の数字にしてください', r.stderr + r.stdout)
            self.assertNotIn('12\n', r.stdout)
            r = cli('set-pin', conf=conf, input='1234\n9999\n')
            self.assertEqual(r.returncode, 1)
            r = cli('set-pin', conf=conf, input='5678\n5678\n')
            self.assertEqual(r.returncode, 0, r.stderr)
            self.assertTrue(pin.is_set(Path(d) / 'pin.json'))


class PinIsSetTest(unittest.TestCase):
    def test_pin_is_set(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / 'pin.json'
            self.assertFalse(pin.is_set(p))
            p.write_text('{broken')
            self.assertFalse(pin.is_set(p))
            p.write_text('{}')
            self.assertFalse(pin.is_set(p))
            pin.set_pin(p, '1234')
            self.assertTrue(pin.is_set(p))


if __name__ == '__main__':
    unittest.main()
