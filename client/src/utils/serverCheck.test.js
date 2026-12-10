// エラー画面からの自動の再読み込みを、サーバが応答してから行うための確認処理のテスト（node --test client/src/utils/serverCheck.test.js）
// 2026-12-10: サーバが落ちている間に再読み込みすると、ホーム画面のアイコンから開いた iPad はブラウザのエラー画面で止まり、
// 自動では戻らない。/api/tables（nginx → server → DB まで通る）が応答するまで待ってから再読み込みする。
import test from 'node:test';
import assert from 'node:assert/strict';
import { isServerUp, waitForServer } from './serverCheck.js';

test('200 なら応答あり', async () => {
  assert.equal(await isServerUp({ fetchFn: async () => ({ ok: true, status: 200 }) }), true);
});

test('500 なら応答なし（DB が落ちている）', async () => {
  assert.equal(await isServerUp({ fetchFn: async () => ({ ok: false, status: 500 }) }), false);
});

test('つながらない（例外）なら応答なし', async () => {
  assert.equal(await isServerUp({ fetchFn: async () => { throw new TypeError('Failed to fetch'); } }), false);
});

test('時間切れなら応答なし', async () => {
  // 応答が返らないまま固まる fetch（中断されたときだけ失敗する）
  const fetchFn = (_url, { signal }) => new Promise((_, reject) => {
    signal.addEventListener('abort', () => reject(new Error('aborted')));
  });
  assert.equal(await isServerUp({ fetchFn, timeoutMs: 10 }), false);
});

test('キャッシュを使わずに /api/tables を確かめる', async () => {
  const calls = [];
  const fetchFn = async (url, options) => { calls.push([url, options]); return { ok: true, status: 200 }; };
  await isServerUp({ fetchFn });
  assert.equal(calls.length, 1);
  assert.equal(calls[0][0], '/api/tables');
  assert.equal(calls[0][1].cache, 'no-store');
});

test('応答するまで待ってから true を返す', async () => {
  const results = [false, false, true];
  const slept = [];
  let waiting = 0;
  const ok = await waitForServer({
    check: async () => results.shift(),
    sleep: async (ms) => { slept.push(ms); },
    onWaiting: () => { waiting += 1; },
  });
  assert.equal(ok, true);
  assert.deepEqual(slept, [5000, 5000]);
  assert.equal(waiting, 1);
});

test('最初から応答があれば待たない', async () => {
  const slept = [];
  let waiting = 0;
  const ok = await waitForServer({
    check: async () => true,
    sleep: async (ms) => { slept.push(ms); },
    onWaiting: () => { waiting += 1; },
  });
  assert.equal(ok, true);
  assert.deepEqual(slept, []);
  assert.equal(waiting, 0);
});

test('取り消されたら false で終わる', async () => {
  let slept = 0;
  let checks = 0;
  const ok = await waitForServer({
    check: async () => { checks += 1; return false; },
    sleep: async () => { slept += 1; },
    isCancelled: () => slept >= 1,
  });
  assert.equal(ok, false);
  assert.equal(checks, 1); // 取り消されたあとは確かめない
});
