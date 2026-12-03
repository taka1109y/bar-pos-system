# テーブル配置（フロアレイアウト） 実装計画

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** レジ画面のテーブル一覧を、テーブル管理で編集・保存した店内配置（16×10 マス目、位置＋大きさ）どおりに描画する。

**Architecture:** `tables` に配置4列を追加し、`PUT /api/tables/layout` で一括保存（サーバ側で範囲・重なり検証）。クライアントは配置済みテーブルが1つでもあれば新設の読み取り専用 `TableFloor` を描き、無ければ従来の `TableGrid` グリッドをそのまま使う。編集は TableManager 内の新設 `TableLayoutEditor`（pointer events によるドラッグ／リサイズ、保存まで送信しない）。範囲・重なり判定は純粋関数モジュールをサーバ（CJS）とクライアント（ESM）に同一内容で置き、`node --test` で両方テストする。

**Tech Stack:** React 19 / Vite / Tailwind v4 / TanStack Query v5 / Socket.io / Express / pg（生SQL）/ Node 24 標準 `node --test`

**Spec:** `docs/superpowers/specs/2026-12-03-table-layout-design.md`

## Global Constraints

- 作業ブランチ `feature/table-layout`。本番 DB・本番環境には触れない
- 既存コードの行・コメントを削除しない。追加を基本とし、置換が必要な箇所はこの計画に理由を明記した箇所のみ
- マイグレーションは可逆（`deploy/migrations/2026-12-03_table_layout_up.sql` / `_down.sql`）
- グリッド定数: 16 列 × 10 行。サイズ制約: 幅 2〜16、高さ 1〜10、既定 3×2。`layout_x/layout_y` NULL = 未配置
- 重なり禁止（配置済み同士のみ判定）。サーバは DB 現在値に body を重ねた全体像で検証し、失敗時は 400 で何も更新しない
- 文字縮尺 `s = clamp(min(w/180, h/120), 0.55, 1)`、高さ 1 マスは極小カード（バッジ・経過時間なし、名前＋金額を 1 行）
- 注文パネルが開いたら配置図は残り幅に縮小して全体表示。POSPage の既存レイアウトは変えない
- 営業中（`register_open=true`）の保存は確認ダイアログのみ。サーバガードなし
- アーカイブ（`is_active=false`）時にサーバが `layout_x/layout_y` を NULL に戻す
- 即会計テーブル（`table_type='immediate'`）とアーカイブ済みは配置対象外
- コミット末尾に `Co-Authored-By: Claude Fable 5.1 <noreply@anthropic.com>` と `Claude-Session: https://claude.ai/code/session_01MXoWKAcdvMEbibQz21DpPa` を付ける
- Bash は 1 レスポンス 1 回・単独で呼ぶ（auto mode の rtk フック制約）

## Review Focus

1. **DB に直接入った範囲外の値**（例: `layout_x=15, layout_w=3`）: 保存 API と PATCH は 400 で拒否し、GET で返ってきてしまった場合も配置図は落ちずにキャンバス内で切り詰めて描く → Task 1 の `validateLayoutItem` テスト、Task 2 の PATCH curl
2. **別端末が先に保存した配置との重なり**: body に含まれないテーブルも含めて判定する → Task 3 の curl（事前に PATCH で A を置き、B だけを同じ位置で PUT → 400）
3. **アーカイブ→復元したテーブル**: 配置図に現れず未配置帯に出る → Task 2 の curl（DELETE でアーカイブ後 GET で `layout_x` が null）
4. **未配置テーブルに注文が入っている**: 未配置帯のカードにも金額・経過時間が出て選択できる → Task 6 のブラウザ確認
5. **新規追加したテーブル**: `layout_w=3, layout_h=2, layout_x=null` で返り、未配置帯に出る → Task 2 の curl（POST 後の GET）

---

### Task 0: ブランチ作成と設計書コミット

**Files:**
- Commit: `docs/superpowers/specs/2026-12-03-table-layout-design.md`, `docs/superpowers/plans/2026-12-03-table-layout.md`

- [ ] **Step 1: ブランチを切る**

Run: `git checkout -b feature/table-layout`
Expected: `Switched to a new branch 'feature/table-layout'`

- [ ] **Step 2: 設計書と計画をコミット**

```bash
git add docs/superpowers/specs/2026-12-03-table-layout-design.md docs/superpowers/plans/2026-12-03-table-layout.md
git commit -m "docs: テーブル配置機能の設計書と実装計画を追加"
```

---

### Task 1: 配置の純粋ロジック（サーバ版・クライアント版）

**Files:**
- Create: `server/utils/tableLayout.js`（CommonJS）
- Create: `server/utils/tableLayout.test.js`
- Create: `client/src/utils/tableLayout.js`（ESM。サーバ版と同一ロジック。先頭コメントで「`server/utils/tableLayout.js` と同一。変更時は両方を更新」と明記）
- Create: `client/src/utils/tableLayout.test.js`

**Interfaces:**
- Produces（両ファイル共通）:
  - 定数 `GRID_COLS = 16`, `GRID_ROWS = 10`, `MIN_W = 2`, `MAX_W = 16`, `MIN_H = 1`, `MAX_H = 10`, `DEFAULT_W = 3`, `DEFAULT_H = 2`
  - `isPlaced(item) → boolean`（`layout_x` と `layout_y` が共に整数）
  - `validateLayoutItem(item) → string | null`（エラー文言 or null。`item = { id, layout_x, layout_y, layout_w, layout_h }`。x/y は両方 null か両方整数、w/h は整数で範囲内、配置済みなら `x + w <= 16`, `y + h <= 10`, `x >= 0`, `y >= 0`）
  - `findOverlap(items) → [idA, idB] | null`（配置済み同士の矩形交差。最初に見つかった組）
  - `validateLayout(items) → { ok: true } | { ok: false, error: string }`（各 item の `validateLayoutItem` → `findOverlap`。重なり時の error は `「${idA}」と「${idB}」が重なっています` の形で id を埋める）
  - クライアント版のみ追加: `fitScale(wPx, hPx) → number`（`clamp(min(wPx/180, hPx/120), 0.55, 1)` を小数2桁）、`isTiny(layout_h) → boolean`（`layout_h === 1`）

- [ ] **Step 1: サーバ版の失敗するテストを書く** `server/utils/tableLayout.test.js`

```js
const test = require('node:test');
const assert = require('node:assert/strict');
const L = require('./tableLayout');

test('未配置(x,y null)は valid', () => {
  assert.equal(L.validateLayoutItem({ id: 1, layout_x: null, layout_y: null, layout_w: 3, layout_h: 2 }), null);
  assert.equal(L.isPlaced({ layout_x: null, layout_y: null }), false);
});
test('x だけ null は invalid', () => {
  assert.match(L.validateLayoutItem({ id: 1, layout_x: null, layout_y: 0, layout_w: 3, layout_h: 2 }), /layout_x/);
});
test('幅1・高さ0・幅17 は invalid', () => {
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 0, layout_y: 0, layout_w: 1, layout_h: 2 }), null);
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 0, layout_y: 0, layout_w: 3, layout_h: 0 }), null);
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 0, layout_y: 0, layout_w: 17, layout_h: 2 }), null);
});
test('x=15,w=3 は右端をはみ出すので invalid、x=13,w=3 は valid', () => {
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 15, layout_y: 0, layout_w: 3, layout_h: 2 }), null);
  assert.equal(L.validateLayoutItem({ id: 1, layout_x: 13, layout_y: 8, layout_w: 3, layout_h: 2 }), null);
});
test('重なり検出: 隣接は OK、1マスでも交差は NG、未配置は無視', () => {
  const a = { id: 1, layout_x: 0, layout_y: 0, layout_w: 3, layout_h: 2 };
  const b = { id: 2, layout_x: 3, layout_y: 0, layout_w: 3, layout_h: 2 };
  const c = { id: 3, layout_x: 2, layout_y: 1, layout_w: 2, layout_h: 2 };
  const u = { id: 4, layout_x: null, layout_y: null, layout_w: 3, layout_h: 2 };
  assert.equal(L.findOverlap([a, b, u]), null);
  assert.deepEqual(L.findOverlap([a, b, c]), [1, 3]);
  assert.deepEqual(L.validateLayout([a, c]), { ok: false, error: '「1」と「3」が重なっています' });
  assert.deepEqual(L.validateLayout([a, b, u]), { ok: true });
});
```

- [ ] **Step 2: 失敗を確認**

Run: `node --test server/utils/tableLayout.test.js`
Expected: `Cannot find module './tableLayout'` で fail

- [ ] **Step 3: `server/utils/tableLayout.js` を実装**（Interfaces のとおり。`module.exports` で全て公開）

- [ ] **Step 4: 通過を確認**

Run: `node --test server/utils/tableLayout.test.js`
Expected: `# pass 5` / `# fail 0`

- [ ] **Step 5: クライアント版のテストを書く** `client/src/utils/tableLayout.test.js`（上記と同じケースを `import * as L from './tableLayout.js'` で書き、加えて）

```js
test('fitScale: 180x120 以上は 1、小さいと比例、下限 0.55', () => {
  assert.equal(L.fitScale(180, 120), 1);
  assert.equal(L.fitScale(360, 240), 1);
  assert.equal(L.fitScale(120, 120), 0.67);
  assert.equal(L.fitScale(40, 30), 0.55);
});
test('isTiny は高さ1マスのみ', () => {
  assert.equal(L.isTiny(1), true);
  assert.equal(L.isTiny(2), false);
});
```

- [ ] **Step 6: 失敗を確認 → `client/src/utils/tableLayout.js` を実装 → 通過を確認**

Run: `node --test client/src/utils/tableLayout.test.js`
Expected: `# pass 7` / `# fail 0`（client/package.json は `"type": "module"` なので ESM のまま実行できる）

- [ ] **Step 7: Commit**

```bash
git add server/utils/tableLayout.js server/utils/tableLayout.test.js client/src/utils/tableLayout.js client/src/utils/tableLayout.test.js
git commit -m "feat(layout): テーブル配置の範囲・重なり判定ロジックを追加(サーバ/クライアント同一)"
```

---

### Task 2: DB 列追加・マイグレーション・既存 API の対応

**Files:**
- Modify: `server/db/schema.sql:11`（`is_active` の ALTER の直後に追記）
- Create: `deploy/migrations/2026-12-03_table_layout_up.sql`, `deploy/migrations/2026-12-03_table_layout_down.sql`
- Modify: `server/routes/tables.js:16`（GET の SELECT 列）, `:48-51`（POST の RETURNING）, `:59-104`（PATCH）, `:131`（DELETE のアーカイブ UPDATE）

**Interfaces:**
- Consumes: Task 1 `validateLayoutItem`, `DEFAULT_W`, `DEFAULT_H`
- Produces: `GET /api/tables` の各行に `layout_x, layout_y, layout_w, layout_h`（整数 or null）。`PATCH /api/tables/:id` が同4フィールドを受け付ける（部分更新可。送られたフィールドを DB 現在値にマージして `validateLayoutItem` → NG なら 400）。アーカイブ時に `layout_x = NULL, layout_y = NULL`

- [ ] **Step 1: schema.sql に 4 列を追記**（既存 ALTER と同じ `ADD COLUMN IF NOT EXISTS` 方式、コメント付き）

```sql
-- 店内配置（フロアレイアウト）。layout_x/layout_y が NULL = 未配置。マス目単位（16列×10行）
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_x INTEGER;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_y INTEGER;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_w INTEGER NOT NULL DEFAULT 3;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_h INTEGER NOT NULL DEFAULT 2;
```

- [ ] **Step 2: マイグレーション up/down を作成**。up は Step 1 と同じ 4 行（手動適用用・冪等）。down は `ALTER TABLE tables DROP COLUMN IF EXISTS layout_x;` 他 3 列。両方とも先頭に日付・目的・可逆性のコメント（既存ファイルの書式に合わせる）

- [ ] **Step 3: GET / POST / PATCH / DELETE を対応**
  - GET: SELECT に `layout_x, layout_y, layout_w, layout_h` を追加
  - POST: RETURNING に同 4 列を追加
  - PATCH: `req.body` から 4 フィールドを読み、1 つでも `undefined` でなければ `SELECT layout_x, layout_y, layout_w, layout_h FROM tables WHERE id=$1` の現在値にマージし `validateLayoutItem` → エラー文言で 400。OK なら `updates` に追加。RETURNING に 4 列追加。配置フィールド更新時も `tables:changed` を broadcast
  - DELETE（アーカイブ分岐 L131）: `UPDATE tables SET is_active = FALSE, layout_x = NULL, layout_y = NULL WHERE id = $1`（**置換理由**: 同一 UPDATE 文に列を足す必要があり、行を増やす形では書けない。既存行をコメントで残し、新行を追加）

- [ ] **Step 4: ローカル検証環境で確認**（メモリ `local_verify_env.md` の手順。DB 起動 → `deploy/migrations/*_up.sql` を昇順で適用（新規 up を含む）→ `env -u DATABASE_URL npm run dev`）

```bash
curl -s localhost:3001/api/tables | head -c 300           # 各行に layout_x:null, layout_w:3, layout_h:2
curl -s -X POST localhost:3001/api/tables -H 'content-type: application/json' -d '{"name":"検証T"}'   # layout_w:3 layout_h:2 layout_x:null
curl -s -X PATCH localhost:3001/api/tables/1 -H 'content-type: application/json' -d '{"layout_x":0,"layout_y":0}'           # 200, layout_x:0
curl -s -X PATCH localhost:3001/api/tables/1 -H 'content-type: application/json' -d '{"layout_x":15}'                       # 400 (x+w>16)
curl -s -X PATCH localhost:3001/api/tables/1 -H 'content-type: application/json' -d '{"layout_w":1}'                        # 400
```
Expected: コメントのとおり。さらに「売上履歴のあるテーブル」を 1 件作って（注文→会計）DELETE すると `{"ok":true,"archived":true}` で、`GET /api/tables?include_archived=true` のその行は `layout_x:null`

- [ ] **Step 5: Commit**

```bash
git add server/db/schema.sql deploy/migrations/2026-12-03_table_layout_up.sql deploy/migrations/2026-12-03_table_layout_down.sql server/routes/tables.js
git commit -m "feat(layout): tables に配置4列を追加し GET/POST/PATCH/DELETE を対応(可逆マイグレーション付き)"
```

---

### Task 3: 一括保存 API `PUT /api/tables/layout`

**Files:**
- Modify: `server/routes/tables.js`（`/immediate` の直後、`/:id` 系より前に追加）

**Interfaces:**
- Consumes: Task 1 `validateLayout`, `isPlaced`; `pool` from `../db/database`
- Produces: `PUT /api/tables/layout` body `[{ id, layout_x, layout_y, layout_w, layout_h }]` → 200 `{ ok: true, updated: n }` / 400 `{ error }`。成功時 `broadcast('tables:changed', {})`

- [ ] **Step 1: ハンドラを実装**
  1. body が配列でなければ 400。各要素の `id` は整数必須
  2. `SELECT id, layout_x, layout_y, layout_w, layout_h FROM tables WHERE is_active = TRUE AND table_type != 'immediate'` で現状を取得
  3. body の id が現状に無ければ 400（`unknown table id: N`）
  4. 現状に body を上書きマージ（body に無い行は現状のまま）→ `validateLayout(merged)` → NG なら 400 `{ error }`
  5. `pool.connect()` → `BEGIN` → body の各行を `UPDATE tables SET layout_x=$1, layout_y=$2, layout_w=$3, layout_h=$4 WHERE id=$5` → `COMMIT`（例外時 `ROLLBACK`、finally `release()`）
  6. `broadcast('tables:changed', {})` → `res.json({ ok: true, updated: body.length })`

- [ ] **Step 2: curl で確認**（Task 2 の環境。事前に `PATCH /api/tables/1 {"layout_x":0,"layout_y":0}` 済み）

```bash
curl -s -X PUT localhost:3001/api/tables/layout -H 'content-type: application/json' -d '[{"id":2,"layout_x":0,"layout_y":0,"layout_w":3,"layout_h":2}]'
# → 400 「1」と「2」が重なっています（body 外の 1 を含めて判定）
curl -s -X PUT localhost:3001/api/tables/layout -H 'content-type: application/json' -d '[{"id":2,"layout_x":3,"layout_y":0,"layout_w":8,"layout_h":2},{"id":3,"layout_x":0,"layout_y":9,"layout_w":2,"layout_h":1}]'
# → {"ok":true,"updated":2}
curl -s -X PUT localhost:3001/api/tables/layout -H 'content-type: application/json' -d '[{"id":2,"layout_x":null,"layout_y":null,"layout_w":3,"layout_h":2}]'
# → 200（未配置に戻す）
curl -s -X PUT localhost:3001/api/tables/layout -H 'content-type: application/json' -d '[{"id":9999,"layout_x":0,"layout_y":0,"layout_w":3,"layout_h":2}]'
# → 400 unknown table id
```

- [ ] **Step 3: Commit**

```bash
git add server/routes/tables.js
git commit -m "feat(layout): PUT /api/tables/layout 一括保存API(範囲・重なり検証・トランザクション)"
```

---

### Task 4: クライアント API と socket 連携

**Files:**
- Modify: `client/src/api.js:39`（`deleteTable` の下に追加）
- Modify: `client/src/pages/POSPage.jsx:163-213`（socket useEffect）

**Interfaces:**
- Produces: `api.saveTableLayout(items) → Promise`（`PUT /tables/layout`）。POSPage が `tables:changed` で `['tables']` を invalidate

- [ ] **Step 1: `api.js` に追加**

```js
saveTableLayout: (items) => req('/tables/layout', { method: 'PUT', body: JSON.stringify(items) }),
```

- [ ] **Step 2: POSPage の socket useEffect に `handleTablesChanged = () => queryClient.invalidateQueries({ queryKey: ['tables'] })` を定義し、`socket.on('tables:changed', handleTablesChanged)` と対応する `socket.off(...)` を既存の on/off 群に 1 行ずつ追加**（同一参照を渡す）

- [ ] **Step 3: 動作確認**: dev サーバでレジ画面を開き、別ターミナルから Task 3 の PUT を実行 → ブラウザの Network で `/api/tables` が即時再取得されること（10 秒ポーリングを待たずに）

- [ ] **Step 4: Commit**

```bash
git add client/src/api.js client/src/pages/POSPage.jsx
git commit -m "feat(layout): saveTableLayout API と tables:changed 受信を追加"
```

---

### Task 5: 読み取り専用の配置図 `TableFloor` と縮尺対応カード `TableCard`

**Files:**
- Create: `client/src/components/pos/TableCard.jsx`
- Create: `client/src/components/pos/TableFloor.jsx`
- Modify: `client/src/components/pos/TableGrid.jsx:23-42`（分岐追加。既存グリッドの行は残す）

**Interfaces:**
- Consumes: Task 1 クライアント版 `GRID_COLS, GRID_ROWS, isPlaced, fitScale, isTiny`; 既存 `yen`, `isLateNightNow`
- Produces:
  - `TableCard({ table, order, isSelected, onSelect, lateNightAmt, now, scale = 1, tiny = false, className, style })`。見た目は TableGrid の既存カード（種別バッジ／名前／金額／経過時間／人数／選択リング／営業中枠色）と同一構成。`scale` を CSS 変数 `--s` として `style` に載せ、バッジ・名前・金額・メタの `fontSize`/`padding` をインラインで `calc(基準px * var(--s))`。全テキスト `whitespace-nowrap`、名前は `overflow-hidden text-ellipsis`。`tiny` ならバッジと経過時間行を描かず、名前と金額を `flex items-center gap-2` で 1 行。`elapsed()` と `useNow` は TableGrid からは import できない（export されていない）ので `TableCard.jsx` に同内容を定義して `export { elapsed, useNow }` し、TableFloor が使う
  - `TableFloor({ tables, openOrders, selectedTableId, onSelectTable, settings })`。ロジック: `placed = tables.filter(isPlaced)`, `unplaced = それ以外`。ルートは `flex flex-col h-full p-4 gap-3`。未配置が 1 件以上なら上部に `flex gap-3 overflow-x-auto flex-shrink-0` の帯（各 `TableCard` を `w-44 flex-shrink-0`、scale 1）。キャンバス包み `flex-1 min-h-0 relative` に `ResizeObserver` を張り、`cell = Math.floor(min(width / 16, height / 10))` を state に持つ（最小 24px）。キャンバス本体 `relative overflow-hidden mx-auto` で `width: cell*16, height: cell*10`。各配置済みカードを `absolute` で `left: x*cell, top: y*cell, width: w*cell - 6, height: h*cell - 6` に置き、`scale = fitScale(w*cell, h*cell)`, `tiny = isTiny(h)` を渡す。深夜料金の計算は TableGrid と同じ式を使う

- [ ] **Step 1: `TableCard.jsx` を実装**（上記 Interfaces）

- [ ] **Step 2: `TableFloor.jsx` を実装**（上記 Interfaces）

- [ ] **Step 3: `TableGrid.jsx` に分岐を追加**。`tables.length === 0` の early return の**後**、既存 `return (<div className="grid ...">` の**前**に:

```jsx
  // 配置済み(layout_x/y が非NULL)が1つでもあれば配置図モード。無ければ従来グリッド(以下の既存コード)
  if (tables.some(isPlaced)) {
    return <TableFloor tables={tables} openOrders={openOrders} selectedTableId={selectedTableId} onSelectTable={onSelectTable} settings={settings} />;
  }
```
import を追加。既存グリッドのカード markup は残す（TableCard への統合は既存行の削除になるため今回は行わない。重複は許容）

- [ ] **Step 4: ブラウザで確認**（Task 3 の PUT で id 2 を 3,0 / 8×2、id 3 を 0,9 / 2×1 に配置した状態）
  - レジ画面が配置図になり、id 2 は横長、id 3 は極小（名前＋金額 1 行）、他は未配置帯に並ぶ
  - 未配置テーブルに注文を入れる（客側 `/table/:id` で人数選択）→ 帯のカードに金額・経過時間が出て、タップで注文パネルが開く
  - 注文パネルを開くと配置図が縮小して全体が見える（横スクロール無し）。`javascript_tool` で iframe 1180×700 を差し込み、同じく収まることを確認
  - `PUT` で全件 null に戻す → 従来グリッドに戻る

- [ ] **Step 5: Commit**

```bash
git add client/src/components/pos/TableCard.jsx client/src/components/pos/TableFloor.jsx client/src/components/pos/TableGrid.jsx
git commit -m "feat(layout): レジ画面に配置図モード(TableFloor/TableCard)を追加"
```

---

### Task 6: 配置編集 `TableLayoutEditor`（テーブル管理）

**Files:**
- Create: `client/src/components/tables/TableLayoutEditor.jsx`
- Modify: `client/src/components/tables/TableManager.jsx:155-214`（Toolbar の下に `Tabs` で「一覧」「配置」を切替。既存の一覧 JSX は `tab === 'list' &&` で包む形にせず、**`{tab === 'list' && (...)}` を追加して既存ブロックをその中へ移す**。これは既存行の移動（削除ではない）だが差分上は置換に見えるため、コミットメッセージに理由を書く）

**Interfaces:**
- Consumes: Task 1 クライアント版（定数, `validateLayout`, `isPlaced`, `fitScale`, `isTiny`）, Task 4 `api.saveTableLayout`, Task 5 `TableCard`, 既存 `api.getSystemSettings`, UI `Button`, `Alert`, `Tabs`
- Produces: `TableLayoutEditor({ tables })`（`tables` は `is_active !== false` のみ。即会計は GET が返さない）

- [ ] **Step 1: `TableLayoutEditor.jsx` を実装**
  - state: `draft`（`[{ id, layout_x, layout_y, layout_w, layout_h }]`、props から初期化。props 変更時は未編集なら追従）, `dirty`, `error`, `notice`
  - レイアウト: 上に操作列（「保存」primary・「元に戻す」secondary・凡例「ドラッグで移動／右下の角で大きさ変更／帯へ戻すと未配置」）、未配置トレイ（`flex gap-3 overflow-x-auto min-h-28 border border-dashed border-line rounded-xl p-3`、各 `TableCard` scale 1・`order` なし）、キャンバス（Task 5 と同じ cell 算出。`bg-[linear-gradient(...)]` のマス目、下端に `カウンター（スタッフ側）` の帯 `h-7 bg-heading text-white text-xs`）
  - ドラッグ: キャンバスとトレイを包む要素に `onPointerDown/Move/Up/Cancel`。`setPointerCapture`。`touch-action: none`。移動は `round(px / cell)` でマス吸着、範囲内にクランプ。ドロップ時に `findOverlap` で重なれば元の位置に戻し `error` に「重なるため置けません」。トレイ上で離すと `layout_x/y = null`。トレイからキャンバスへは同じ pointer 処理（開始位置がトレイのカード）
  - リサイズ: カード右下の `w-5 h-5` ハンドル（`cursor-nwse-resize`）。`w = clamp(round((startW + dx) / cell), MIN_W, min(MAX_W, 16 - x))`、`h` も同様。重なれば元に戻す
  - 保存: `api.getSystemSettings()` を `useQuery(['system-settings'])` で参照し `register_open === true` なら `confirm('営業中です。保存すると全端末のレジ画面に即反映されます。保存しますか？')`。`api.saveTableLayout(draft)` → 成功で `notice='配置を保存しました'`, `dirty=false`, `invalidateQueries(['tables'])`。失敗は `error=e.message`
  - 元に戻す: `draft` を props から再初期化

- [ ] **Step 2: `TableManager.jsx` に Tabs を追加**。`const [tab, setTab] = useState('list')`。Toolbar の直下に `<Tabs tabs={[{ id: 'list', label: '一覧' }, { id: 'layout', label: '配置' }]} activeId={tab} onChange={setTab} />`。`tab === 'layout'` で `<TableLayoutEditor tables={activeTables} />`。追加ボタン・モーダルはタブに関係なく動く

- [ ] **Step 3: ブラウザで確認**
  - 配置タブで未配置トレイからカードをキャンバスへドラッグ → マス目に吸着
  - 別カードに重ねて離す → 元に戻り、エラー表示
  - 右下ハンドルで 8×2 に広げる → 文字が改行しない。1 マス高さまで縮める → 極小表示
  - カードをトレイへ戻す → 未配置に戻る
  - 「保存」→ レジ画面タブが socket 経由で即時に新配置になる。レジオープン中は確認ダイアログが出る
  - 「元に戻す」→ 保存前の状態に戻る
  - 同じ配置を別ブラウザで先に保存した状態で保存 → 400 のエラー文言が表示される

- [ ] **Step 4: Commit**

```bash
git add client/src/components/tables/TableLayoutEditor.jsx client/src/components/tables/TableManager.jsx
git commit -m "feat(layout): テーブル管理に配置編集タブ(ドラッグ・リサイズ・一括保存)を追加

既存の一覧 JSX は削除せず {tab === 'list' && (...)} の中へ移動(タブ切替のため)"
```

---

### Task 7: ビルド確認・通し検証・ブランチ仕上げ

**Files:** なし（検証のみ）

- [ ] **Step 1: 全テストとビルド**

Run: `node --test server/utils/tableLayout.test.js client/src/utils/tableLayout.test.js && cd client && npx vite build`
Expected: `# fail 0` が 2 回、`✓ built in` で終了

- [ ] **Step 2: 通し検証**（ローカル環境）: 配置編集 → 保存 → レジ画面で配置済みテーブルをタップ → 注文追加 → 会計 → 会計完了画面が残る（前回修正の回帰無し）→ 空席に戻る。未配置に戻してから従来グリッドでも同じ流れが動く

- [ ] **Step 3: down マイグレーションの可逆確認**: `psql -f deploy/migrations/2026-12-03_table_layout_down.sql` → `GET /api/tables` が 500 になることを確認（列が無い）→ `_up.sql` を再適用 → 200 に戻る（schema.sql の冪等 ALTER でも復元される）

- [ ] **Step 4: 仕上げ**: `superpowers:finishing-a-development-branch` に従い、main へ `--no-ff` マージ（ユーザー確認後）。本番反映は別途デプロイ条件（営業時間外・バックアップ・同席）で実施
