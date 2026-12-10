# 予備機への切り替え：画面の手当て 実装計画（計画①）

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** メイン機から予備機へ切り替わったあと、各端末の画面が触らずに元へ戻り、レジ画面ではメイン機が落ちたことに気付けるようにする。

**Architecture:** 画面（React）に小さな変更を3つ足す。判定は `client/src/utils/` の小さな関数に置いて `node --test` で確かめ、画面側はそれを呼ぶだけにする。サーバは変えない（応答の確認には既存の `GET /api/tables` を使う。spec「本番機への変更」の `/api/health` は足さない）。

**Tech Stack:** React 19・Zustand 5・TanStack Query 5・socket.io-client 4・node:test

**Spec:** `docs/superpowers/specs/2026-12-10-standby-failover-design.md`（§7・§8）

**計画の分け方:** 計画①＝画面の手当て（この文書）、計画②＝予備機の仕組み（`2026-12-10-standby-toolkit.md`）、計画③＝店での導入（店で分かる事実がそろってから書く。この計画の本番への反映も③で、デプロイ条件に従う）

## Global Constraints

- 既存の行・コメントは消さない。置き換えてよいのは次の2行だけ（計画の承認で承認を受ける）で、元の行は直前に `// 旧: ...` として残す（`2026-12-04-customer-name.md` と同じ書き方）
  - `client/src/components/ErrorBoundary.jsx:52` `this._timer = setTimeout(() => window.location.reload(), RELOAD_DELAY_MS);`（理由: サーバが落ちている間にこの再読み込みが走ると、ホーム画面のアイコンから開いた iPad はエラー画面で止まり、自動では戻らない）
  - `client/src/components/ErrorBoundary.jsx:62` `window.location.reload();`（`handleManualReload` の中。理由: 同じ）
- 足したコードには `// 2026-12-10:` で始まる理由のコメントを付ける。コメント・文言は日本語
- 大きな案内の文面（spec §8 のまま）: `メイン機とつながりません。手順書を見て、切り替えページを開いてください`
- 大きな案内はレジ画面（POSPage）だけに出す。お客様向けの画面・価格ボード・キッチンには出さない
- 形は melta UI の Alert（Error）（`client/CLAUDE.md`）: `flex items-start gap-3 p-4 bg-red-50 border border-red-200 text-red-800 rounded-lg`。左端の色帯（`border-l-4`）は使わない
- サーバ・DB の定義・本番には触れない。push しない
- テストは `node --test <ファイル>`（npm の `test` スクリプトは無い）。lint は `cd client && npx eslint <ファイル>`、ビルドは `cd client && npx vite build`
- 画面の確認は、既存の開発用コンテナと、この作業フォルダの Vite と Chrome 拡張で行う（下の「画面の確認の準備と後片付け」）。新しいコンテナは作らない

## Review Focus

1. Wi-Fi が不安定で、切断と再接続が短い間隔で繰り返す → 大きな案内は「切れ続けて60秒」で出し、つながったら消え、次に切れたら数え直す（Task 1 のテスト「再接続したら数え直す」）
2. 画面を開いた時点からつながらない（一度もつながっていない）→ `connect_error` だけでも切断の始まりとして数える（Task 1 のテスト「切れたらその時刻を記録する」は `connect_error` の経路でも同じ関数を通る）
3. サーバの確認に応答が返らないまま固まる → 時間切れで「まだ」と判断し、再読み込みせずに待ち続ける（Task 3 のテスト「時間切れなら応答なし」）
4. 卓一覧がまだ読み込めていない（空）ままつながり直す → 購読はしないが、読み直しは必ず行う（Task 2 のテスト「卓一覧がまだ無くても読み直す」）
5. nginx は応答するが DB が落ちていて `/api/tables` が 500 → 「まだ」と判断し、再読み込みしない（Task 3 のテスト「500 なら応答なし」）

## 再接続時の動きの洗い出し（spec §7「ほかの画面も…洗い出す」。計画を書く時点でコードを読んで済ませた）

| 画面 | つながり直したとき（今のコード） | 対応 |
|---|---|---|
| `/` レジ（POSPage・OrderPanel） | 価格・メニュー・設定を読み直す。卓と伝票は10秒ごとに再取得 | 不要 |
| `/board` 価格ボード・`/kitchen` キッチン | 読み直す | 不要 |
| `/table/:id` お客様の注文 | 卓の購読し直しと読み直し | 不要 |
| `/table` お客様向けの卓選択 | **何もしない** | Task 2 |
| `/start` レジオープン | 開店時に一度使うだけ | 不要 |
| 入口のガード（`App.jsx` の `useRegisterOpen`） | 取得に失敗している間は3秒ごとに再取得 | 不要 |
| 画面のエラー時（ErrorBoundary） | **サーバの状態を見ずに3秒後に再読み込み** | Task 3 |

## 画面の確認の準備と後片付け（Task 1・2 が使う）

準備:
1. 開発用コンテナの DB とサーバだけを起動する: `cd ~/Desktop/bar-pos-system && docker compose start postgres server`（client コンテナは使わない。3001番は git 管理外の override で公開済み）
2. レジの開店状態を控える: `docker exec bar-pos-postgres psql -U bar -d bardb -At -c "SELECT key, value FROM system_settings WHERE key IN ('register_open','register_opened_at','register_open_cash') ORDER BY key"`。`register_open` が `true` でなければ `UPDATE system_settings SET value='true' WHERE key='register_open'` で開ける
3. この作業フォルダで Vite を起動する: `cd client && npm run dev`（`http://localhost:5173`。`/api` と `/socket.io` は 3001 へ転送される）
4. Chrome 拡張で新しいタブを開いて確かめる

後片付け（確認が終わったら必ず）:
1. Vite を止める
2. 準備2で控えた3つの値へ `UPDATE system_settings SET value=... WHERE key=...` で戻す（変えていなければ不要）
3. `cd ~/Desktop/bar-pos-system && docker compose stop`（作業前と同じく止めた状態に戻す）

---

### Task 1: レジ画面で、切断が1分続いたら大きな案内を出す

**Files:**
- Create: `client/src/utils/connStatus.js`
- Test: `client/src/utils/connStatus.test.js`
- Modify: `client/src/store/useConnStore.js`（足すだけ）
- Modify: `client/src/socket.js`（足すだけ。既存の `setConnected` の3行は触らない）
- Modify: `client/src/pages/POSPage.jsx`（足すだけ）

**Interfaces:**
- Produces: `LONG_DISCONNECT_MS = 60_000`、`nextDisconnectedAt(prev: number|null, connected: boolean, now: number): number|null`、`isLongDisconnect(disconnectedAt: number|null, now: number, thresholdMs = LONG_DISCONNECT_MS): boolean`
- Produces: `useConnStore` に `disconnectedAt: null`（つながっている間は null）と `markConnection(connected: boolean, now = Date.now())`

- [ ] **Step 1: テストを書く**（`client/src/utils/connStatus.test.js`。冒頭に何のテストかと実行方法のコメント）

```js
test('切れたらその時刻を記録する', () => assert.equal(nextDisconnectedAt(null, false, 1000), 1000));
test('切れている間の connect_error では最初の時刻を保つ', () => assert.equal(nextDisconnectedAt(1000, false, 5000), 1000));
test('再接続したら数え直す（null に戻す）', () => assert.equal(nextDisconnectedAt(1000, true, 5000), null));
test('60秒未満は出さない', () => assert.equal(isLongDisconnect(0, 59_999), false));
test('60秒で出す', () => assert.equal(isLongDisconnect(0, 60_000), true));
test('つながっている（null）なら出さない', () => assert.equal(isLongDisconnect(null, 10 ** 12), false));
test('しきい値は60秒', () => assert.equal(LONG_DISCONNECT_MS, 60_000));
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test client/src/utils/connStatus.test.js` / Expected: FAIL（`connStatus.js` が無い）

- [ ] **Step 3: 実装する**
  - `connStatus.js` に上の3つを書く
  - store: `markConnection: (connected, now = Date.now()) => set((s) => ({ disconnectedAt: nextDisconnectedAt(s.disconnectedAt, connected, now) }))`
  - `socket.js`: 既存の3行の下に、`connect`→`markConnection(true)`、`disconnect`・`connect_error`→`markConnection(false)` を、既存の `setConnected` と同じく try/catch で包んで足す
  - POSPage: store から `disconnectedAt` を読む。`disconnectedAt` が null でない間だけ5秒ごとに現在時刻を更新する state を足す（`useEffect` + `setInterval(5000)`、cleanup で止める）。`!connected && isLongDisconnect(disconnectedAt, now)` のとき、`</header>` の直後に次を出す。ヘッダの小さな「再接続中…」はそのまま残す

```jsx
<div role="alert" className="mx-4 mt-3 flex items-start gap-3 p-4 bg-red-50 border border-red-200 text-red-800 rounded-lg text-lg font-bold flex-shrink-0">
  メイン機とつながりません。手順書を見て、切り替えページを開いてください
</div>
```

- [ ] **Step 4: 通ることを確かめる**
  - Run: `node --test client/src/utils/connStatus.test.js` / Expected: 7件 PASS
  - Run: `cd client && npx eslint src/utils/connStatus.js src/store/useConnStore.js src/socket.js src/pages/POSPage.jsx` / Expected: エラー0
  - Run: `cd client && npx vite build` / Expected: 成功

- [ ] **Step 5: 画面で確かめる**（準備を済ませてから）
  - `http://localhost:5173/` を開き、案内が出ていないことをスクリーンショットで残す
  - `cd ~/Desktop/bar-pos-system && docker compose stop server` → すぐ「再接続中…」、60秒を過ぎたら赤い大きな案内（スクリーンショット）
  - `docker compose start server` → 数秒で両方とも消える（スクリーンショット）。`/board` と `/table` を開いても大きな案内が出ないことも確かめる

- [ ] **Step 6: Commit** — `git add client/src/utils/connStatus.js client/src/utils/connStatus.test.js client/src/store/useConnStore.js client/src/socket.js client/src/pages/POSPage.jsx` / `git commit -m "feat(pos): 切断が1分続いたらレジ画面に大きな案内を出す"`

### Task 2: お客様向けの卓選択画面（/table）が、つながり直したら読み直す

**Files:**
- Create: `client/src/utils/tableSelectReconnect.js`
- Test: `client/src/utils/tableSelectReconnect.test.js`
- Modify: `client/src/pages/TableSelectPage.jsx`（新しい `useEffect` を足すだけ。既存の `useEffect` は触らない）

**Interfaces:**
- Produces: `refreshTableSelect(socket: { emit(event, payload) }, queryClient: { getQueryData(key), invalidateQueries(filters) }): void` — 読み込み済みの卓（`getQueryData(['tables']) ?? []`）を `client:subscribe_table` で購読し直し、`['tables']` と `['system-settings']` を読み直す

- [ ] **Step 1: テストを書く**（偽の socket と queryClient で、送ったものを記録する）

```js
test('読み込み済みの卓をすべて購読し直す', () => {
  // getQueryData(['tables']) → [{ id: 1 }, { id: 2 }]
  assert.deepEqual(emitted, [['client:subscribe_table', { tableId: 1 }], ['client:subscribe_table', { tableId: 2 }]]);
});
test('卓一覧と設定を読み直す', () => {
  assert.deepEqual(invalidated, [{ queryKey: ['tables'] }, { queryKey: ['system-settings'] }]);
});
test('卓一覧がまだ無くても読み直す（購読はしない）', () => {
  // getQueryData → undefined
  assert.deepEqual(emitted, []);
  assert.deepEqual(invalidated, [{ queryKey: ['tables'] }, { queryKey: ['system-settings'] }]);
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test client/src/utils/tableSelectReconnect.test.js` / Expected: FAIL（ファイルが無い）

- [ ] **Step 3: 実装する** — `refreshTableSelect` を書き、TableSelectPage に新しい `useEffect` を足す（`tables` が空でも登録されるよう、既存の `useEffect` とは別にする）

```js
// 2026-12-10: つながり直したら卓一覧を読み直し、卓のルームも購読し直す（予備機へ切り替わったあとも最新に戻すため）
useEffect(() => {
  const handleReconnect = () => refreshTableSelect(socket, queryClient);
  socket.on('connect', handleReconnect);
  return () => socket.off('connect', handleReconnect);
}, [queryClient]);
```

- [ ] **Step 4: 通ることを確かめる**
  - Run: `node --test client/src/utils/tableSelectReconnect.test.js` / Expected: 3件 PASS
  - Run: `cd client && npx eslint src/utils/tableSelectReconnect.js src/pages/TableSelectPage.jsx` / Expected: エラー0
  - Run: `cd client && npx vite build` / Expected: 成功

- [ ] **Step 5: 画面で確かめる**（準備を済ませてから）
  - 確かめる卓を決める: `docker exec bar-pos-postgres psql -U bar -d bardb -At -c "SELECT id, name, status FROM tables WHERE table_type='table' AND is_active ORDER BY id LIMIT 1"`（以下、この id を `<id>`）
  - `http://localhost:5173/table` を開き、その卓の表示（空席／使用中）を控える
  - `docker compose stop server` → `docker exec bar-pos-postgres psql -U bar -d bardb -c "UPDATE tables SET status = CASE WHEN status='available' THEN 'occupied' ELSE 'available' END WHERE id=<id>"` → `docker compose start server`
  - 再読み込みせずに、15秒以内にその卓の表示が入れ替わる（前後のスクリーンショット）
  - 同じ UPDATE をもう一度流して元に戻す

- [ ] **Step 6: Commit** — `git add client/src/utils/tableSelectReconnect.js client/src/utils/tableSelectReconnect.test.js client/src/pages/TableSelectPage.jsx` / `git commit -m "fix(table): 卓選択画面がつながり直したときに卓一覧を読み直す"`

### Task 3: エラー時の自動の再読み込みを、サーバが応答してから行う

**Files:**
- Create: `client/src/utils/serverCheck.js`
- Test: `client/src/utils/serverCheck.test.js`
- Modify: `client/src/components/ErrorBoundary.jsx`（承認済みの置き換え2行と、足すだけ）

**Interfaces:**
- Produces: `SERVER_CHECK_URL = '/api/tables'`、`SERVER_CHECK_INTERVAL_MS = 5000`、`SERVER_CHECK_TIMEOUT_MS = 4000`
- Produces: `isServerUp({ fetchFn = globalThis.fetch, url = SERVER_CHECK_URL, timeoutMs = SERVER_CHECK_TIMEOUT_MS } = {}): Promise<boolean>` — `fetchFn(url, { cache: 'no-store', signal })` の `res.ok`。例外と時間切れ（`AbortController`）は false
- Produces: `waitForServer({ check, sleep, intervalMs = SERVER_CHECK_INTERVAL_MS, onWaiting = () => {}, isCancelled = () => false }): Promise<boolean>` — `check()` が true になるまで `sleep(intervalMs)` を挟んで繰り返し true を返す。最初に false だったとき `onWaiting()` を1回だけ呼ぶ。`isCancelled()` が true になったら false を返して終わる

- [ ] **Step 1: テストを書く**

```js
test('200 なら応答あり', async () => assert.equal(await isServerUp({ fetchFn: async () => ({ ok: true }) }), true));
test('500 なら応答なし（DB が落ちている）', async () => assert.equal(await isServerUp({ fetchFn: async () => ({ ok: false }) }), false));
test('つながらない（例外）なら応答なし', async () => assert.equal(await isServerUp({ fetchFn: async () => { throw new TypeError('Failed to fetch'); } }), false));
test('時間切れなら応答なし', async () => {
  const fetchFn = (_url, { signal }) => new Promise((_, reject) => signal.addEventListener('abort', () => reject(new Error('aborted'))));
  assert.equal(await isServerUp({ fetchFn, timeoutMs: 10 }), false);
});
test('キャッシュを使わずに /api/tables を確かめる', async () => {
  // 記録した url === '/api/tables' かつ options.cache === 'no-store'
});
test('応答するまで待ってから true を返す', async () => {
  // check の結果 [false, false, true] → 戻り値 true、sleep の記録 [5000, 5000]、onWaiting は1回
});
test('最初から応答があれば待たない', async () => {
  // check → true → 戻り値 true、sleep の記録 []、onWaiting は0回
});
test('取り消されたら false で終わる', async () => {
  // check → 常に false、isCancelled は1回目の sleep の後から true → 戻り値 false
});
```

- [ ] **Step 2: 失敗を確かめる** — Run: `node --test client/src/utils/serverCheck.test.js` / Expected: FAIL（ファイルが無い）

- [ ] **Step 3: `serverCheck.js` を実装し、ErrorBoundary を変える**
  - state に `waitingServer: false`、インスタンスに `this._cancelled = false` を足す
  - 足す: `reloadWhenServerUp = async () => { const ok = await waitForServer({ check: () => isServerUp(), sleep: (ms) => new Promise((r) => setTimeout(r, ms)), onWaiting: () => this.setState({ waitingServer: true }), isCancelled: () => this._cancelled }); if (ok) window.location.reload(); };`
  - 置き換え（52行目）: `this._timer = setTimeout(() => this.reloadWhenServerUp(), RELOAD_DELAY_MS);`（直前に `// 旧: ...` で元の行）
  - 置き換え（62行目）: `this.reloadWhenServerUp();`（直前に `// 旧: window.location.reload();`）
  - `componentWillUnmount` に `this._cancelled = true;` を足す
  - `render` の `giveUp` の分岐より前に足す: `waitingServer` のとき `FullScreen` に既存と同じ回転表示と、`サーバとつながるのを待っています…`（`text-sm text-slate-500`）・`つながり次第、自動で開き直します`（`text-xs text-slate-400`）

- [ ] **Step 4: 通ることを確かめる**
  - Run: `node --test client/src/utils/serverCheck.test.js client/src/utils/connStatus.test.js client/src/utils/tableSelectReconnect.test.js client/src/utils/livePrice.test.js client/src/utils/tableLayout.test.js` / Expected: すべて PASS
  - Run: `cd client && npx eslint src/utils/serverCheck.js src/components/ErrorBoundary.jsx` / Expected: エラー0
  - Run: `cd client && npx vite build` / Expected: 成功
  - 画面でのエラーはコードを変えずには起こせないため、画面での確認はしない（最後の確認担当がつなぎ方を読む）

- [ ] **Step 5: Commit** — `git add client/src/utils/serverCheck.js client/src/utils/serverCheck.test.js client/src/components/ErrorBoundary.jsx` / `git commit -m "fix(client): エラー時の再読み込みはサーバの応答を確かめてから行う"`
