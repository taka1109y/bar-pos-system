// レジ画面の「メイン機とつながりません」の大きな案内を出す判定のテスト（node --test client/src/utils/connStatus.test.js）
// 2026-12-10: 切断が1分続いたら案内を出す。つながり直したら数え直す（Wi-Fi が不安定で切断と再接続を繰り返しても、
// 切れ続けた時間だけで判断する）。一度もつながっていない（connect_error だけ）ときも同じ関数で切断の始まりを記録する。
import test from 'node:test';
import assert from 'node:assert/strict';
import { LONG_DISCONNECT_MS, nextDisconnectedAt, isLongDisconnect } from './connStatus.js';

test('切れたらその時刻を記録する', () => assert.equal(nextDisconnectedAt(null, false, 1000), 1000));
test('切れている間の connect_error では最初の時刻を保つ', () => assert.equal(nextDisconnectedAt(1000, false, 5000), 1000));
test('再接続したら数え直す（null に戻す）', () => assert.equal(nextDisconnectedAt(1000, true, 5000), null));
test('60秒未満は出さない', () => assert.equal(isLongDisconnect(0, 59_999), false));
test('60秒で出す', () => assert.equal(isLongDisconnect(0, 60_000), true));
test('つながっている（null）なら出さない', () => assert.equal(isLongDisconnect(null, 10 ** 12), false));
test('しきい値は60秒', () => assert.equal(LONG_DISCONNECT_MS, 60_000));
