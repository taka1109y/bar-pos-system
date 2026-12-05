# 常連客の名前を卓カードに表示する 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** レジ画面で卓を開くとき（人数選択）に常連客の名前を入力でき、卓カードと伝票画面に表示されるようにする。

**Architecture:** 伝票（`orders`）に `customer_name` 列を足し、作成 API で受け取り、名前だけを直す API を新設する。名前の整え方と合算のつなぎ方はサーバの純関数（`server/utils/customerName.js`）に集約して単体テストで固める。画面は `OrderPanel`（入力・編集）と `TableCard`/`TableGrid`（帯の文言を名前に置換）に追加する。

**Tech Stack:** Node.js/Express＋pg（生 SQL）、React 18＋TanStack Query v5、Socket.io、node:test、Playwright（ヘッドレス Chromium）

**Spec:** `docs/superpowers/specs/2026-12-04-customer-name-design.md`

## Global Constraints
- コメント・新規エラーメッセージは日本語
- 既存の行・コメントは削除しない。置き換えてよいのは承認済みの行だけ（下記）で、元の行は直前に `// 旧: ...`（JSX は `{/* 旧: ... */}`）として残す
  - `server/routes/orders.js` 伝票作成（POST /）の INSERT 文（SQL 2行＋値の並び1行）
  - `client/src/api.js:66` `createOrder`
  - `client/src/components/pos/OrderPanel.jsx:232` `openOrderMutation` の `mutationFn`
  - `client/src/components/pos/TableCard.jsx:61`・`client/src/components/pos/TableGrid.jsx:90` 帯の文言
- 名前: 最大 **20文字（コードポイント数）**、前後の空白を除く、空なら `NULL`、文字列以外・21文字以上は 400
- `order:updated` の配信には既存の必須項目 `tableId, orderId, items, total, chargeAmount, chargePerPerson, guestCount` を必ず含める（名前が変わる配信には `customerName` も足す）
- NUMERIC 列の `::float` キャストを崩さない
- 本番環境・本番 DB に触れない。**本番適用・push・main へのマージはユーザーの指示があるまで行わない**
- 確認はローカルの既存コンテナ（compose プロジェクト jawfish、http://localhost）で行い、コンテナ・DB を増やさない。サーバ／画面の変更後は `docker compose up -d --build --force-recreate server client` で作り直す
- 確認用スクリプトは scratchpad（`/private/tmp/claude-501/s/341798846869/scratchpad/customer-name/`）に置き、リポジトリに入れない

## Review Focus
1. 伝票画面は卓を切り替えても同じ部品が使い回される（`POSPage` の `<OrderPanel>` に key が無い）。卓 A で入力途中の名前が、卓 B を開いたときに付かないこと → Task 3 の確認 U4
2. 日本語入力の確定キー（Enter）で伝票が作られず、キーボードが閉じるだけであること → Task 3 の確認 U3
3. 20文字の名前でも帯が折り返さず、帯とカードの高さが名前なしの卓と同じであること（一覧・配置図とも）→ Task 4 の確認 C2・C4
4. ほかの端末で名前を消したとき（`customerName: null`）、開いている伝票画面が古い名前に戻らず「＋名前」になること → Task 4 の確認 C6
5. 不正な id（`abc`）や会計済みの伝票への名前変更が 500 ではなく 404 になること → Task 2 の確認 A9

---

### Task 1: 名前の整え方と合算のつなぎ方（サーバの純関数）

**Files:**
- Create: `server/utils/customerName.js`
- Test: `server/utils/customerName.test.js`

**Interfaces:**
- Produces:
  - `CUSTOMER_NAME_MAX = 20`
  - `normalizeCustomerName(value: unknown): string | null` — `undefined`/`null`/空白のみ → `null`。不正なら `{ status: 400, error: string }` を throw（`utils/validate.js` の `assertDateFormat` と同じ形）
  - `mergeCustomerNames(targetName: string | null, sourceName: string | null): string | null`

- [ ] **Step 1: 失敗するテストを書く**（`node:test`＋`node:assert/strict`、CommonJS。`server/utils/tableLayout.test.js` と同じ書き方）

```js
test('空・未指定は null', () => {
  for (const v of [undefined, null, '', '   ']) assert.equal(N.normalizeCustomerName(v), null);
});
test('前後の空白を除く', () => assert.equal(N.normalizeCustomerName('  田中さん '), '田中さん'));
test('20文字まで（コードポイント数）', () => {
  assert.equal(N.normalizeCustomerName('あ'.repeat(20)), 'あ'.repeat(20));
  assert.equal(N.normalizeCustomerName('😀'.repeat(20)), '😀'.repeat(20));
  assert.throws(() => N.normalizeCustomerName('あ'.repeat(21)), (e) => e.status === 400 && /20文字/.test(e.error));
});
test('文字列以外は 400', () => {
  for (const v of [5, {}, [], true]) assert.throws(() => N.normalizeCustomerName(v), (e) => e.status === 400);
});
test('合算: 片方だけ・同名・両方', () => {
  assert.equal(N.mergeCustomerNames(null, null), null);
  assert.equal(N.mergeCustomerNames('田中', null), '田中');
  assert.equal(N.mergeCustomerNames(null, '佐藤'), '佐藤');
  assert.equal(N.mergeCustomerNames('田中', '田中'), '田中');
  assert.equal(N.mergeCustomerNames('田中', '佐藤'), '田中・佐藤');
});
test('合算: 20文字で切り、末尾の「・」は残さない', () => {
  assert.equal(N.mergeCustomerNames('あ'.repeat(10), 'い'.repeat(15)), 'あ'.repeat(10) + '・' + 'い'.repeat(9));
  assert.equal(N.mergeCustomerNames('あ'.repeat(19), 'い'), 'あ'.repeat(19));
});
```

- [ ] **Step 2: 失敗を確認** — `node --test server/utils/customerName.test.js` → `Cannot find module './customerName'` で FAIL
- [ ] **Step 3: 実装** — `server/utils/customerName.js` に上記3つ（`module.exports`）。文字数は `[...s].length`、切り詰めは `[...s].slice(0, 20).join('')`
- [ ] **Step 4: 通ることを確認** — 同コマンドで全件 PASS。既存の単体テスト（`node --test server/utils/tableLayout.test.js server/routes/menu.ladder.test.js client/src/utils/livePrice.test.js client/src/utils/tableLayout.test.js`、現在 24 件）も PASS
- [ ] **Step 5: コミット** — `feat(orders): 常連客の名前の整え方と合算のつなぎ方`

### Task 2: 伝票の名前の列と API（作成・取得・名前の変更・合算）

**Files:**
- Modify: `server/db/schema.sql`（82行目の `emoney_amount` の後に `ALTER TABLE orders ADD COLUMN IF NOT EXISTS customer_name TEXT;` とコメント）
- Create: `deploy/migrations/2026-12-04_order_customer_name_up.sql`・`_down.sql`（書式は `2026-12-03_table_layout_{up,down}.sql` に合わせる。down は `DROP COLUMN IF EXISTS`＝名前は消える・コードを戻してから流す旨を注記）
- Modify: `server/routes/orders.js`
  - `getOrderWithItems` の SELECT、`GET /open`、`GET /table/:tableId` に `customer_name` を足す（行の追加）
  - `POST /`: 分割代入の次の行で `normalizeCustomerName(req.body.customer_name)`（throw なら `res.status(e.status).json({ error: e.error })`）。INSERT（承認済みの置換）に `customer_name` を足す
  - 新設 `PATCH /:id/customer-name`（`/:id/guest-count` の直後）: `id` が正の整数でなければ 404。`UPDATE orders SET customer_name=$1 WHERE id=$2 AND status='open' AND (receipt_type='normal' OR receipt_type IS NULL) RETURNING id, table_id` が0件なら 404（`{ error: '開いている伝票が見つかりません' }`）。成功時は `getOrderWithItems` の結果を返し、`order:updated`（必須項目＋`customerName`）と `orders:changed` を配信
  - `POST /:id/merge`: 統合先・統合元の SELECT に `customer_name` を足し、`mergeCustomerNames(target.customer_name, source.customer_name)` を統合先へ `UPDATE`（行の追加）。配信に `customerName` を足す
- Test: `scratchpad/customer-name/api_check.mjs`（Node の fetch で `http://localhost/api` を叩く。空いている通常の卓を `GET /tables` と `GET /orders/open` から選ぶ。最後に作った空伝票は `DELETE /orders/:id` で消す）

**Interfaces:**
- Consumes: Task 1 の `normalizeCustomerName`・`mergeCustomerNames`
- Produces: `POST /api/orders` の body `customer_name?: string`／`PATCH /api/orders/:id/customer-name` body `{ customer_name: string | null }` → 200 で伝票（`customer_name` 付き）／伝票を返す全 API の `customer_name: string | null`／`order:updated` の `customerName`

- [ ] **Step 1: 確認スクリプトを書く**（各項目は PASS/FAIL を出力し、最後に件数）
  - A1 `POST /orders {table_id:T, guest_count:2, customer_name:'  田中さん '}` → 201・`customer_name === '田中さん'`
  - A2 `GET /orders/open` の T の行・A3 `GET /orders/table/T` の `customer_name === '田中さん'`
  - A4 `PATCH .../customer-name {customer_name:'佐藤'}` → 200・`'佐藤'`／`{customer_name:''}` → 200・`null`
  - A5 21文字 → 400／`{customer_name:5}` → 400（名前は変わらない）
  - A6 `customer_name` なしの `POST /orders`（卓上タブレットと同じ形）→ 201・`null`
  - A7 21文字で `POST /orders` → 400、その卓に伝票ができず `GET /orders/table/T2` が `null`
  - A8 合算: 統合先 '田中'＋統合元 '佐藤' → '田中・佐藤'／統合先 名前なし＋統合元 '佐藤' → '佐藤'
  - A9 `PATCH /orders/abc/customer-name` → 404／存在しない id → 404／会計済みの伝票 → 404
  - A10 テーブル変更（`PATCH /orders/:id/table`）後も名前が残る
  - A11 名前つき伝票を `POST /payments/:id`（現金・全額）で会計できる。会計後も DB の行に名前が残る（`docker exec bar-pos-postgres psql` で確認）
- [ ] **Step 2: 失敗を確認** — 今のコンテナに対して実行し、A1〜A4・A8・A9 などが FAIL になること
- [ ] **Step 3: 実装**（上記 Files のとおり）
- [ ] **Step 4: 作り直して確認** — `docker compose up -d --build --force-recreate server` → スクリプトが全件 PASS。サーバログに起動時エラーが無いこと。マイグレーションは `BEGIN; up; (列がある); down; (列が無い); ROLLBACK;` をローカル DB で流して確認（psql `-v ON_ERROR_STOP=1`、終了コード 0）
- [ ] **Step 5: コミット** — `feat(orders): 伝票に常連客の名前を保存する（作成・変更・合算）`

### Task 3: 人数選択で名前を入れる・伝票画面で直す

**Files:**
- Modify: `client/src/api.js` — 66行目を承認済みの置換で `createOrder: (tableId, guestCount = 1, customerName) => ...`（`customer_name: customerName || undefined` を body に足す）。`updateCustomerName: (orderId, customerName) => PATCH /orders/:id/customer-name` を追加
- Modify: `client/src/components/pos/OrderPanel.jsx`
  - state `customerName`（`''`）。`table.id` が変わったら `''` に戻す（Review Focus 1）。伝票の作成に成功したら `''`
  - 空席画面: 「何名様ですか？」と人数ボタンの間に `<label>お名前（任意・20文字まで）</label>`＋`<input type="text" maxLength={20}>`（自動フォーカスしない。見た目は `GuestCountPicker` の入力欄に合わせる）。Enter は `e.nativeEvent.isComposing` または `keyCode === 229` のときは無視し、それ以外は `blur()` するだけ
  - `openOrderMutation` の `mutationFn` を承認済みの置換で `api.createOrder(table.id, guestCount ?? 1, customerName)` に
  - ヘッダ: `<h2>{table.name}</h2>` の下に名前のボタン（名前があれば名前、無ければ「＋名前」、`text-xs`）。ヘッダの高さを変えないため卓名の「横」ではなく「下」に置く（右側のボタン列のほうが高いので高さは変わらない）
  - 新しい部品 `CustomerNameModal({ currentName, onSave, onClose, isPending })`（`GuestCountModal` と同じ見た目。入力欄は自動フォーカス、保存・「名前を消す」（名前があるときだけ）・閉じる）と `updateCustomerNameMutation`（成功で `orderKey` を取り直してモーダルを閉じる）
  - `handleOrderUpdated`: `'customerName' in data` のときだけ `customer_name: data.customerName` を反映（行の追加）
- Test: `scratchpad/customer-name/ui_check.cjs`（Playwright。起動部分は `scratchpad/fix-verify/immediate_ui.cjs` を流用。レジが閉じていれば `PATCH /api/system/settings {register_open:true, register_open_cash:30000}`）

**Interfaces:**
- Consumes: Task 2 の API
- Produces: `api.createOrder(tableId, guestCount, customerName?)`、`api.updateCustomerName(orderId, customerName)`

- [ ] **Step 1: 確認スクリプトを書く**
  - U1 空いている卓を開く → 名前欄に「田中さん」→「2名」→ API で `customer_name === '田中さん'`、ヘッダに「田中さん」
  - U2 ヘッダの名前を押す → 「佐藤」で保存 → ヘッダが「佐藤」／「名前を消す」→ ヘッダが「＋名前」・API で `null`
  - U3 名前欄で Enter を押しても伝票ができない（`GET /orders/table/T` が `null` のまま）
  - U4 卓 A で名前を入力 → 人数を押さずに卓 B を開く → 卓 B を「1名」で開く → 卓 B の `customer_name` が `null`
  - U5 名前欄を空のまま「1名」→ 今までどおり開ける（`null`）
- [ ] **Step 2: 失敗を確認** — 今の画面に対して U1・U2 が FAIL（名前欄が無い）
- [ ] **Step 3: 実装**（上記 Files のとおり）
- [ ] **Step 4: 作り直して確認** — `docker compose up -d --build --force-recreate client` → U1〜U5 PASS。スクリーンショット（空席画面・ヘッダ・編集画面）を目で確認
- [ ] **Step 5: コミット** — `feat(pos): 人数選択で常連客の名前を入力し、伝票画面で直せるようにする`

### Task 4: 卓カードに名前を出す

**Files:**
- Modify: `client/src/components/pos/TableCard.jsx:61`（承認済みの置換）— `order?.customer_name` があれば帯に名前（`block whitespace-nowrap overflow-hidden text-ellipsis normal-case tracking-normal`）、無ければ従来の「カウンター／テーブル」。名前の文字は帯の文字より少し大きくしてよいが、帯の高さは変えない
- Modify: `client/src/components/pos/TableCard.jsx:74` の後（行の追加）— `tiny` のときだけ卓名の後ろに名前を続ける
- Modify: `client/src/components/pos/TableGrid.jsx:90`（承認済みの置換）— 一覧のカードも同じ表示
- Test: `scratchpad/customer-name/ui_check.cjs` に追記（配置図の確認は `GET /tables` で今の配置を控え、`PUT /api/tables/layout` で卓を置いて確かめ、最後に元の配置へ戻す）

**Interfaces:**
- Consumes: `GET /api/orders/open` の `customer_name`（Task 2）

- [ ] **Step 1: 確認を書く**
  - C1 一覧: 名前つきの卓のカードの帯に名前、名前なしの卓は「テーブル」／「カウンター」のまま
  - C2 一覧: 20文字の名前で帯が1行（`scrollWidth > clientWidth`）、帯の高さ・カードの高さが名前なしの卓と同じ
  - C3 配置図（3×2 で配置）: 帯に名前、下の行（経過時間・人数）がカードの内側に収まる（下端がカードの下端以下）
  - C4 配置図: 20文字の名前でも帯の高さが名前なしの卓と同じ
  - C5 極小カード（高さ1マス）: 卓名の後ろに名前、金額が見えている
  - C6 2つ目の画面（別のブラウザコンテキスト）で同じ卓の伝票画面を開いておき、1つ目で名前を変更・削除 → 2つ目のカードとヘッダが数秒以内に追従（削除後は「＋名前」）
- [ ] **Step 2: 失敗を確認** — C1・C3・C5 が FAIL
- [ ] **Step 3: 実装**（上記 Files のとおり）
- [ ] **Step 4: 作り直して確認** — `docker compose up -d --build --force-recreate client` → C1〜C6 PASS、配置が元に戻っていること、スクリーンショット（一覧・配置図・極小）を目で確認
- [ ] **Step 5: コミット** — `feat(pos): 卓カードの帯に常連客の名前を表示する`

### Task 5: 仕上げ（説明の追記・全体確認・レビュー）

**Files:**（2026-12-05: ルートの CLAUDE.md の分割（0962e17a）に合わせて追記先を変更。どれも行の追加のみ）
- Modify: `server/CLAUDE.md` — `orders.js` の項に `customer_name`（作成時に受け取る・`PATCH /:id/customer-name`・合算のつなぎ方・会計後も伝票に残る）、Database schema の `orders` に `customer_name`
- Modify: `CLAUDE.md`（ルート）— Important Constraints の `order:updated` の項に注記（名前が変わる配信だけ `customerName` を含み、画面はキーがあるときだけ反映）
- Modify: `client/CLAUDE.md` — `OrderPanel`/`TableCard`/`TableGrid` の表示

- [ ] **Step 1:** 単体テスト全件（既存 24＋Task 1）PASS、`api_check.mjs`・`ui_check.cjs` を最後にもう一度全件 PASS
- [ ] **Step 2:** ESLint の件数が変更前（2026-12-05 計測: client/src 全体でエラー38・警告10、変更するファイルの合計でエラー5・警告1）から増えていない
- [ ] **Step 3:** 新しいレビュー担当（サブエージェント）にブランチ全体（`origin/main..HEAD`）を見てもらい、指摘を確かめてから直す
- [ ] **Step 4:** コミット — `docs: 常連客の名前の表示を CLAUDE.md に追記`
- [ ] **Step 5:** 記憶（`customer_name_feature.md`）に状態を残す。main へのマージ・push・本番適用は行わず、ユーザーに報告して指示を待つ
