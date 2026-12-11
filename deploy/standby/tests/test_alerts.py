"""通知を送りすぎない仕組み（AlertBook）のテスト。send は送った文を記録する偽物。"""
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from barstandby.alerts import AlertBook
from tests.helpers import at

T0 = at(2026, 12, 10, 21, 0)


class AlertBookTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name) / 'sub' / 'alerts.json'
        self.sent = []
        self.result = True
        self.book = self.make()

    def _send(self, text):
        self.sent.append(text)
        return self.result

    def make(self, mention=''):
        return AlertBook(self.path, self._send, mention=mention)

    def test_fire_sends_once(self):
        self.assertTrue(self.book.fire('k', '起きた', T0))
        self.assertFalse(self.book.fire('k', '起きた', T0 + timedelta(minutes=1)))
        self.assertEqual(self.sent, ['起きた'])
        self.assertTrue(self.book.is_active('k'))

    def test_remind_after_interval(self):
        every = timedelta(minutes=60)
        self.book.fire('k', '起きた', T0, remind_every=every, remind_message='まだ')
        self.book.fire('k', '起きた', T0 + timedelta(minutes=59), remind_every=every, remind_message='まだ')
        self.assertEqual(self.sent, ['起きた'])
        self.assertTrue(self.book.fire('k', '起きた', T0 + timedelta(minutes=60), remind_every=every, remind_message='まだ'))
        self.assertEqual(self.sent, ['起きた', 'まだ'])

    def test_remind_uses_message_when_no_remind_message(self):
        every = timedelta(minutes=60)
        self.book.fire('k', '同じ文', T0, remind_every=every)
        self.book.fire('k', '同じ文', T0 + every, remind_every=every)
        self.assertEqual(self.sent, ['同じ文', '同じ文'])

    def test_clear_sends_recovery_once(self):
        self.book.fire('k', '起きた', T0)
        self.assertTrue(self.book.clear('k', T0, '戻った'))
        self.assertFalse(self.book.clear('k', T0, '戻った'))
        self.assertEqual(self.sent, ['起きた', '戻った'])
        self.assertFalse(self.book.is_active('k'))

    def test_clear_when_not_active_does_nothing(self):
        self.assertFalse(self.book.clear('k', T0, '戻った'))
        self.assertEqual(self.sent, [])

    def test_clear_without_message_clears_silently(self):
        self.book.fire('k', '起きた', T0)
        self.assertFalse(self.book.clear('k', T0))
        self.assertFalse(self.book.is_active('k'))
        self.assertEqual(self.sent, ['起きた'])

    def test_mention_prefix(self):
        book = self.make(mention='<@1>')
        every = timedelta(minutes=60)
        book.fire('k', '起きた', T0, mention=True, remind_every=every)
        book.fire('k', '起きた', T0 + every, mention=True, remind_every=every, remind_message='まだ')
        self.assertEqual(self.sent, ['<@1> 起きた', '<@1> まだ'])

    def test_mention_empty_adds_nothing(self):
        self.book.fire('k', '起きた', T0, mention=True)
        self.assertEqual(self.sent, ['起きた'])

    def test_silent_first(self):
        every = timedelta(minutes=60)
        self.assertFalse(self.book.fire('k', 'a', T0, remind_every=every, silent_first=True))
        self.assertEqual(self.sent, [])
        self.assertTrue(self.book.is_active('k'))
        self.assertTrue(self.book.fire('k', 'a', T0 + every, remind_every=every, silent_first=True))
        self.assertEqual(self.sent, ['a'])

    def test_pause_then_send_after(self):
        self.book.pause(T0 + timedelta(minutes=30))
        self.assertTrue(self.book.paused(T0))
        self.assertFalse(self.book.fire('k', '起きた', T0))
        self.assertEqual(self.sent, [])
        self.assertTrue(self.book.fire('k', '起きた', T0 + timedelta(minutes=31)))
        self.assertEqual(self.sent, ['起きた'])
        self.assertFalse(self.book.paused(T0 + timedelta(minutes=31)))

    def test_pause_does_not_remind_and_clear_is_silent(self):
        every = timedelta(minutes=60)
        self.book.fire('k', '起きた', T0, remind_every=every)
        self.book.pause(T0 + timedelta(hours=3))
        self.assertFalse(self.book.fire('k', '起きた', T0 + every, remind_every=every))
        self.assertFalse(self.book.clear('k', T0 + every, '戻った'))
        self.assertFalse(self.book.is_active('k'))
        self.assertEqual(self.sent, ['起きた'])

    def test_clear_before_start_message_delivered_is_silent(self):
        self.book.pause(T0 + timedelta(minutes=30))
        self.book.fire('k', '起きた', T0)
        self.book.resume()
        self.assertFalse(self.book.clear('k', T0 + timedelta(minutes=1), '戻った'))
        self.assertEqual(self.sent, [])
        self.assertFalse(self.book.is_active('k'))

    def test_failed_send_is_retried(self):
        self.result = False
        self.assertFalse(self.book.fire('k', '起きた', T0))
        self.result = True
        self.assertTrue(self.book.fire('k', '起きた', T0 + timedelta(minutes=1)))
        self.assertFalse(self.book.fire('k', '起きた', T0 + timedelta(minutes=2)))
        self.assertEqual(self.sent, ['起きた', '起きた'])

    def test_failed_clear_stays_and_retries(self):
        self.book.fire('k', '起きた', T0)
        self.result = False
        self.assertFalse(self.book.clear('k', T0, '戻った'))
        self.assertTrue(self.book.is_active('k'))
        self.result = True
        self.assertTrue(self.book.clear('k', T0, '戻った'))
        self.assertFalse(self.book.is_active('k'))
        self.assertEqual(self.sent, ['起きた', '戻った', '戻った'])

    def test_since_is_kept(self):
        every = timedelta(minutes=60)
        self.book.fire('k', 'a', T0, remind_every=every)
        self.book.fire('k', 'a', T0 + every, remind_every=every)
        import json
        data = json.loads(self.path.read_text(encoding='utf-8'))
        self.assertEqual(data['alerts']['k']['since'], '2026-12-10T21:00:00+09:00')
        self.assertEqual(data['alerts']['k']['last_sent_at'], '2026-12-10T22:00:00+09:00')

    def test_send_now_ignores_pause_and_writes_nothing(self):
        self.book.pause(T0 + timedelta(hours=1))
        before = self.path.read_text(encoding='utf-8')
        self.assertTrue(self.book.send_now('切り替えた'))
        self.assertEqual(self.sent, ['切り替えた'])
        self.assertEqual(self.path.read_text(encoding='utf-8'), before)
        book = self.make(mention='<@1>')
        book.send_now('失敗', mention=True)
        self.assertEqual(self.sent[-1], '<@1> 失敗')

    def test_pause_by_other_book_is_seen(self):
        other = self.make()
        other.pause(T0 + timedelta(minutes=30))
        self.assertFalse(self.book.fire('k', '起きた', T0))
        self.assertEqual(self.sent, [])
        self.assertTrue(self.book.paused(T0))
        other.resume()
        self.assertTrue(self.book.fire('k', '起きた', T0 + timedelta(minutes=1)))

    def test_broken_bytes_file_still_sends(self):
        self.book.fire('k', '起きた', T0)
        self.path.write_bytes(b'{"alerts": {"k": "\xff\xfe"}}')
        self.assertTrue(self.make().fire('k', '起きた', T0 + timedelta(minutes=1)))
        self.assertEqual(self.sent, ['起きた', '起きた'])
        self.assertTrue(self.make().is_active('k'))  # 書き直したファイルは読める

    def test_state_survives_restart_and_broken_file(self):
        self.book.fire('k', '起きた', T0)
        self.assertTrue(self.make().is_active('k'))
        self.path.write_text('{壊れた', encoding='utf-8')
        self.assertFalse(self.make().is_active('k'))
        self.assertTrue(self.make().fire('k', '起きた', T0))


if __name__ == '__main__':
    unittest.main()
