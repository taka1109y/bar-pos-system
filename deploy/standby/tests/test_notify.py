"""通知（Discord・見張りサービス）のテスト。127.0.0.1 の http.server だけに送る。"""
import json
import socket
import threading
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from barstandby import messages, notify
from tests.helpers import at


def start_server(testcase, status=200):
    """受けた内容を記録して、決めた状態コードを返す小さなサーバを立てる。"""
    seen = []

    class Handler(BaseHTTPRequestHandler):
        def _handle(self):
            length = int(self.headers.get('Content-Length') or 0)
            body = self.rfile.read(length) if length else b''
            seen.append({'method': self.command, 'headers': self.headers, 'body': body, 'path': self.path})
            self.send_response(status)
            self.send_header('Content-Length', '0')
            self.end_headers()

        do_GET = _handle
        do_POST = _handle

        def log_message(self, *args):
            pass

    server = HTTPServer(('127.0.0.1', 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    def stop():
        server.shutdown()
        server.server_close()
        thread.join()

    testcase.addCleanup(stop)
    return server, seen


def closed_port() -> int:
    s = socket.socket()
    s.bind(('127.0.0.1', 0))
    port = s.getsockname()[1]
    s.close()
    return port


class NotifyTest(unittest.TestCase):
    def test_discord_posts_json_with_user_agent(self):
        server, seen = start_server(self, 204)
        url = f'http://127.0.0.1:{server.server_port}/api/webhooks/1/x'
        self.assertTrue(notify.send_discord(url, 'テスト'))
        self.assertEqual(len(seen), 1)
        r = seen[0]
        self.assertEqual(r['method'], 'POST')
        self.assertEqual(json.loads(r['body'].decode('utf-8')), {'content': 'テスト'})
        self.assertEqual(r['headers']['Content-Type'], 'application/json')
        self.assertEqual(r['headers']['User-Agent'], 'bar-pos-standby/1.0')
        self.assertEqual(notify.USER_AGENT, 'bar-pos-standby/1.0')

    def test_ping_gets(self):
        server, seen = start_server(self, 200)
        self.assertTrue(notify.ping(f'http://127.0.0.1:{server.server_port}/ping'))
        self.assertEqual(seen[0]['method'], 'GET')
        self.assertEqual(seen[0]['headers']['User-Agent'], 'bar-pos-standby/1.0')

    def test_failure_returns_false(self):
        server, seen = start_server(self, 500)
        url = f'http://127.0.0.1:{server.server_port}/x'
        with self.assertLogs('barstandby.notify', level='WARNING') as cm:
            self.assertFalse(notify.send_discord(url, 'x'))
        self.assertIn('500', '\n'.join(cm.output))
        with self.assertLogs('barstandby.notify', level='WARNING'):
            self.assertFalse(notify.ping(url))

    def test_failure_log_has_no_url(self):
        url = f'http://127.0.0.1:{closed_port()}/api/webhooks/SECRETTOKEN'
        with self.assertLogs('barstandby.notify', level='WARNING') as cm:
            self.assertFalse(notify.send_discord(url, 'x'))
        self.assertNotIn('SECRETTOKEN', '\n'.join(cm.output))
        with self.assertLogs('barstandby.notify', level='WARNING') as cm:
            self.assertFalse(notify.ping(url))
        self.assertNotIn('SECRETTOKEN', '\n'.join(cm.output))

    def test_http_error_log_has_no_url(self):
        server, _ = start_server(self, 404)
        url = f'http://127.0.0.1:{server.server_port}/api/webhooks/SECRETTOKEN'
        with self.assertLogs('barstandby.notify', level='WARNING') as cm:
            self.assertFalse(notify.send_discord(url, 'x'))
        self.assertNotIn('SECRETTOKEN', '\n'.join(cm.output))

    def test_bad_url_returns_false(self):
        with self.assertLogs('barstandby.notify', level='WARNING') as cm:
            self.assertFalse(notify.send_discord('not a url SECRETTOKEN', 'x'))
        self.assertNotIn('SECRETTOKEN', '\n'.join(cm.output))


class MessagesTest(unittest.TestCase):
    def test_message_copy(self):
        self.assertEqual(
            messages.main_down(at(2026, 12, 10, 21, 6)),
            'メイン機のレジが止まっています（12/10 21:06 から）。店では手順書を見て、切り替えページを開いてください。')
        self.assertEqual(
            messages.failover_done(at(2026, 12, 10, 21, 5, 42)),
            '予備機に切り替えました（写しの時刻 12/10 21:05:42）。抜いたメイン機は、つながずにそのまま置いておいてください。')

    def test_other_copy(self):
        t = at(2026, 12, 10, 21, 6)
        self.assertEqual(messages.main_down_remind(t), 'メイン機のレジはまだ止まっています（12/10 21:06 から）。')
        self.assertEqual(messages.main_up(t), 'メイン機のレジが戻りました（12/10 21:06）。')
        self.assertEqual(messages.pull_failing(t), '予備機への写し取りが 12/10 21:06 から失敗しています。')
        self.assertEqual(messages.pull_ok(), '予備機への写し取りが戻りました。')
        self.assertEqual(messages.restore_check_failed(t), '予備機の写しを戻す確認に失敗しました（12/10 21:06）。')
        self.assertEqual(messages.restore_check_ok(), '予備機の写しを戻す確認が通りました。')
        self.assertEqual(messages.offsite_failed(t), '店の外へのバックアップに失敗しました（12/10 21:06）。')
        self.assertEqual(messages.offsite_ok(), '店の外へのバックアップが戻りました。')
        self.assertEqual(messages.disk_low('メイン機', 7), 'メイン機のディスクの空きが少なくなっています（残り 7%）。')
        self.assertEqual(messages.disk_ok('予備機'), '予備機のディスクの空きが戻りました。')
        self.assertEqual(messages.storage_error(t), '予備機の SD カードに異常が出ています（12/10 21:06）。予備機の交換を検討してください。')
        self.assertEqual(messages.ip_conflict('予備機の IP'), '店内で IP アドレスがぶつかっています（予備機の IP）。オーナーに連絡してください。')
        self.assertEqual(messages.ip_conflict_ok(), 'IP アドレスのぶつかりが解消しました。')
        self.assertEqual(messages.version_mismatch(), '予備機のアプリの版がメイン機と違います。デプロイの手順に沿って予備機も更新してください。')
        self.assertEqual(messages.version_ok(), '予備機のアプリの版がメイン機と同じに戻りました。')
        self.assertEqual(messages.pg_too_old(), '予備機の PostgreSQL がメイン機より古いため、写しを戻せない可能性があります。')
        self.assertEqual(messages.pg_ok(), '予備機の PostgreSQL の版の問題が解消しました。')
        self.assertEqual(messages.failover_failed('写しを戻す'), '予備機への切り替えに失敗しました（写しを戻す）。オーナーに連絡してください。')
        self.assertEqual(messages.active_remind(t), '予備機で営業中です（12/10 21:06 に切り替え）。メイン機を戻す作業が残っています。')
        self.assertEqual(messages.demoted(), '予備機を待機に戻しました。')

    def test_ip_hold_and_boot_copy(self):
        # 計画の表に無く、最後の確認の決め（final-findings.md の A1・A2・A4）で足した文面
        self.assertEqual(messages.active_ip_missing(),
                         '予備機で営業中ですが、予備機がメイン機の IP を持っていません（店の端末がレジにつながりません）。'
                         'メイン機が LAN から外れていることを確かめてから、予備機の電源を抜いて挿し直してください。')
        self.assertEqual(messages.active_ip_ok(), '予備機がメイン機の IP を持ちました（店の端末がレジにつながります）。')
        self.assertEqual(messages.standby_holds_ip(),
                         '予備機は待機中ですが、メイン機の IP を持ったままです（メイン機とぶつかります）。'
                         'オーナーは手順書の「切り替えが失敗したとき」を見て外してください。')
        self.assertEqual(messages.standby_ip_released(), '予備機がメイン機の IP を外しました。')
        self.assertEqual(messages.boot_failed(), '予備機を再起動しましたが、レジを戻せませんでした。オーナーに連絡してください。')

    def test_pin_lockout_text(self):
        self.assertEqual(
            messages.pin_lockout(at(2026, 12, 10, 21, 13)),
            '切り替えページで暗証番号のまちがいが続いたため、12/10 21:13 まで切り替えを受け付けません。'
            '店の人が入れたものでなければ、店の LAN に知らない端末がつながっていないか確かめてください。')

    def test_standby_holds_ip_points_to_a_real_readme_heading(self):
        readme = (Path(__file__).resolve().parent.parent / 'README.md').read_text(encoding='utf-8')
        self.assertIn('### 切り替えが失敗したとき\n', readme)

    def test_utc_input_is_shown_in_jst(self):
        from datetime import timezone
        utc = at(2026, 12, 10, 21, 6).astimezone(timezone.utc)
        self.assertEqual(messages.main_up(utc), 'メイン機のレジが戻りました（12/10 21:06）。')


if __name__ == '__main__':
    unittest.main()
