"""暗証番号の保存（ハッシュだけ）と照合（続けて間違えたら受け付けない）のテスト。"""
import json
import os
import stat
import tempfile
import unittest
from datetime import timedelta
from pathlib import Path

from barstandby import pin
from tests.helpers import at

NOW = at(2026, 12, 10, 12, 0)
KW = dict(max_failures=5, lock_minutes=5)


class PinTest(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        d = Path(self._tmp.name)
        self.pin_path = d / 'pin.json'
        self.lock_path = d / 'state' / 'pin-lock.json'

    def check(self, attempt, now=NOW):
        return pin.check_pin(self.pin_path, self.lock_path, attempt, now, **KW)

    def test_set_pin_stores_hash_only(self):
        pin.set_pin(self.pin_path, '4321')
        text = self.pin_path.read_text()
        self.assertNotIn('4321', text)
        self.assertEqual(stat.S_IMODE(os.stat(self.pin_path).st_mode), 0o600)
        data = json.loads(text)
        self.assertEqual(data['algo'], 'pbkdf2_sha256')
        self.assertEqual(data['iterations'], 200000)
        self.assertEqual(len(bytes.fromhex(data['salt'])), 16)

    def test_rejects_bad_format(self):
        for bad in ('123', '123456789', 'abcd', '1234\n', ''):
            with self.assertRaises(ValueError):
                pin.set_pin(self.pin_path, bad)
        self.assertFalse(self.pin_path.exists())

    def test_ok(self):
        pin.set_pin(self.pin_path, '4321')
        self.assertEqual(self.check('4321'), 'ok')

    def test_bad(self):
        pin.set_pin(self.pin_path, '4321')
        self.assertEqual(self.check('1111'), 'bad')

    def test_five_failures_lock_for_five_minutes(self):
        pin.set_pin(self.pin_path, '4321')
        for _ in range(4):
            self.assertEqual(self.check('0000'), 'bad')
        # 5回目は「この試しで締め出しを始めた」（知らせに使う）。照合は失敗のまま
        self.assertEqual(self.check('0000'), 'lockout')
        self.assertEqual(self.check('4321'), 'locked')
        self.assertEqual(pin.locked_until(self.lock_path, NOW), NOW + timedelta(minutes=5))
        self.assertEqual(self.check('4321', NOW + timedelta(minutes=5)), 'ok')

    def test_success_resets_failures(self):
        pin.set_pin(self.pin_path, '4321')
        for _ in range(4):
            self.assertEqual(self.check('0000'), 'bad')
        self.assertEqual(self.check('4321'), 'ok')
        for _ in range(4):
            self.assertEqual(self.check('0000'), 'bad')
        self.assertEqual(self.check('4321'), 'ok')

    def test_malformed_attempts_count(self):
        pin.set_pin(self.pin_path, '4321')
        for _ in range(4):
            self.assertEqual(self.check('abcd'), 'bad')
        self.assertEqual(self.check('abcd'), 'lockout')
        self.assertEqual(self.check('4321'), 'locked')

    def test_locked_does_not_count(self):
        pin.set_pin(self.pin_path, '4321')
        for _ in range(5):
            self.check('0000')
        for _ in range(10):
            self.assertEqual(self.check('0000', NOW + timedelta(minutes=1)), 'locked')
        self.assertEqual(self.check('4321', NOW + timedelta(minutes=5)), 'ok')

    def test_not_set(self):
        self.assertEqual(self.check('4321'), 'not_set')
        self.pin_path.write_text('{broken')
        self.assertEqual(self.check('4321'), 'not_set')
        self.pin_path.write_text(json.dumps({'algo': 'md5', 'iterations': 1, 'salt': '00', 'hash': '00'}))
        self.assertEqual(self.check('4321'), 'not_set')
        self.assertFalse(self.lock_path.exists())

    def test_locked_until_expired_is_none(self):
        pin.set_pin(self.pin_path, '4321')
        for _ in range(5):
            self.check('0000')
        self.assertIsNone(pin.locked_until(self.lock_path, NOW + timedelta(minutes=5)))
        self.assertIsNone(pin.locked_until(self.lock_path.parent / 'none.json', NOW))

    def test_lock_file_is_0600(self):
        pin.set_pin(self.pin_path, '4321')
        self.check('0000')
        self.assertEqual(stat.S_IMODE(os.stat(self.lock_path).st_mode), 0o600)


if __name__ == '__main__':
    unittest.main()
