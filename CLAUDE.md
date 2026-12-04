# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 言語設定
- 常に日本語で会話する
- コメントも日本語で記述する
- エラーメッセージの説明も日本語で行う
- ドキュメントも日本語で生成する

## Commands

### Development (local, without Docker)
```bash
# Start everything concurrently (server + client dev server)
npm run dev

# Server only (port 3001, hot reload via nodemon)
cd server && npm run dev

# Client only (port 5173, Vite)
cd client && npm run dev
```

### Production (Docker)
```bash
# Full build and start
docker compose up -d --build

# Rebuild only the client (after frontend changes)
docker compose up -d --build --no-deps client

# Rebuild only the server (after backend changes)
docker compose up -d --build --no-deps server

# View logs
docker compose logs -f server
docker compose logs -f client
```

### Database
```bash
# Connect to running DB
docker compose exec postgres psql -U bar -d bardb

# Reset DB (drops and re-seeds on next server start)
docker compose exec postgres psql -U bar -d bardb -c "DROP SCHEMA public CASCADE; CREATE SCHEMA public;"
docker compose restart server
```

There are no automated tests. Testing is done manually with curl against `http://localhost` (Docker) or `http://localhost:3001` (local).

## Architecture

### Overview
3-container Docker stack: **PostgreSQL 16** → **Node.js/Express server** (port 3001) → **Nginx** (port 80, serves React SPA + proxies `/api/` and `/socket.io/`).

Docker volumes: `pg_data` (PostgreSQL data), `uploads` (uploaded menu images — shared between server and nginx containers).

No ORM — raw SQL via `pg` pool. No authentication.

### Server (`server/`)

**Entry point**: `index.js` — registers middleware, mounts route modules, sets up Socket.io event handlers, then runs `initDb() → seed() → seedSubcategories() → ensureImmediateTable() → startPricingEngine()`.

**Route modules** (`server/routes/`):
- `tables.js` — CRUD; accepts `table_type` ('table'|'counter'|'immediate'); `GET /immediate` returns the immediate-checkout table; DELETE blocks if open orders exist (409)
- `menu.js` — CRUD with soft delete (`is_active=false`); always returns `::float` casts for numeric fields; supports subcategories; crash/reset endpoints for forced price drops. `GET /` accepts `?staff=true` to include `is_staff_only` items (default: excluded). Fields: `image_url` (filename, not URL), `tax_category` ('standard'|'reduced'), `is_staff_only`
  - 2026-12-04: 作成（`POST /`）・保存（`PATCH /:id`）のあとに `broadcastPricesSync()`（`prices:sync`）で全端末へ最新価格を配信する（ボード・卓・レジの価格ストア＝即会計の請求単価を古くしないため。配信に失敗しても保存は成功扱いでログのみ）
- `orders.js` — Order lifecycle + item add/update/delete; every item mutation runs `recalcTotal()` in a transaction; `GET /open` returns all open orders with charge fields; `POST /` accepts `guest_count`, reads charge settings from `system_settings`, writes `charge_per_person` and `charge_amount` to the order at creation time (`resolveCharge()`/`loadChargeSettings()`). `PATCH /:id/guest-count` updates the guest count and recalculates `charge_amount` (row-locked `FOR UPDATE`, immediate table forced to 0). It keeps the seating-time `charge_per_person` fixed and only recomputes `charge_amount = charge_per_person × new_count` — it does NOT re-resolve the time slot at the current time, so correcting the count after crossing a slot boundary won't change the per-person rate
- `payments.js` — Closes orders (tax-inclusive 内税 calculation); applies late-night surcharge, discount, and gift certificate; resets table status to `available`. Splits items by `tax_category` to calculate standard (10%) and reduced (8%) tax separately; charge/late_night amounts use standard rate; discount applied to standard first then remainder to reduced。**分割会計**: body に任意の `payments`（`[{ method, amount }]`）を渡すと複数支払い方法で登録。各 `amount` の合計は `total` と一致必須（不一致は 400）、金券併用不可（`gift_cert_amount>0` なら 400）。方法別金額を `cash_amount`/`card_amount`/`emoney_amount` に保存し、2方法以上使用時は `payment_method='split'`（1方法のみならその方法名）。単一方法時は選んだ方法のカラム = `total_amount − gift_cert_amount`（**金券は非現金として差し引く**）、他0。不変条件: `cash_amount + card_amount + emoney_amount = total_amount − gift_cert_amount`
- `prices.js` — Returns `current_price` with `pct_change` vs `base_price`; price history
- `reports.js` — 集計系。共通定数 `RECIPE_COST_CTE`（レシピ×材料単価から商品別原価を算出）、`PAID_FILTER`（`void`/`black_cancelled` を除外。`orders o` エイリアス前提）、`RANGE_FILTER`（`$1`=start, `$2`=end, `$3`=TZ）を再利用する
  - `GET /daily?date=YYYY-MM-DD[&since=ISO_TIMESTAMP]`: 日次集計。`since` はレジオープン時刻で、指定時はそれ以降のみ集計。`taxable_standard`/`taxable_reduced`（税率別課税対象額）、`cancel_amount`/`cancel_count`（赤伝票）、`correction_amount`/`correction_count`（黒伝票訂正）を含む。**RegisterClosePage 専用。変更すると閉店処理が壊れる**
  - `GET /analytics?start=&end=`: 売上管理ページ用の期間分析。`summary`（粗利・粗利率・`cost_coverage_pct`・客数・客単価・`avg_stay_minutes`）、`comparison`（`prev_period`＝同日数手前／`prev_week`＝7日手前。単日なら前日・前週同曜日になる。増減率は基準0のとき `null`）、`hourly`、`categories`、`payment_breakdown`、`items` を返す
  - `GET /items?start=&end=`: 商品別の販売数・売上
  - `GET /cost-analysis?start=&end=`: 商品別の原価・粗利・原価率
  - `GET /profit-summary?start=&end=`: 日次の粗利推移
- `receipts.js` — `GET /api/receipts?date=YYYY-MM-DD`: paid orders（およびその日に発行されたstatus='open'の赤伝票）を全item付きで返す。`POST /api/receipts/:orderId/void-and-reissue`: 当日の会計済み伝票を取消し→元オーダーを `black_cancelled` に変更し、`void`証跡レコードと `red`（赤伝票）オーダーを生成する。二重取消し防止チェックあり
- `system.js` — `GET/PATCH /api/system/settings`: tax_rate, late_night_rate, late_night_start, late_night_end, charge_enabled, charge_time_slots (JSON array of `{start, end, amount}` in 32h format), reduced_tax_rate, default_tax_category, register_open (bool), register_open_cash (int), register_opened_at (ISO string, 自動セット)
- `settings.js` — `GET/PATCH /api/settings/pricing`: runtime pricing engine parameters
- `kitchen.js` — Kitchen display: pending order items; PATCH to mark as served
- `uploads.js` — `POST /api/uploads/menu-images`: multer file upload (images only, 5MB limit); resolves filename conflicts by appending `_1`, `_2`, etc.; stores files in `server/uploads/` (Docker: `uploads` volume mounted at `/app/uploads`)
- `maintenance.js` — `POST /api/maintenance/archive`: 指定日数（`before_days`, デフォルト90日）より古い`paid`オーダーのorder_items・ordersをトランザクションで一括削除。削除前件数チェックあり
- `logs.js` — `GET /api/logs`: 会計ログ検索。クエリパラメータ: `from`/`to`(YYYY-MM-DD)、`receipt_type`('normal'|'red'|'void'|'black_cancelled')、`payment_method`('cash'|'card'|'emoney')、`limit`(max 200, デフォルト50)、`offset`。`{ orders, total, limit, offset }` を返す
- `ingredients.js` — 材料マスター CRUD。`GET /api/ingredients`、`POST`、`PATCH /:id`、`DELETE /:id`（在庫・レシピ紐付きの材料は削除不可 409）
- `inventory.js` — 材料在庫管理。`POST /:id/init`（初期在庫設定）、`POST /adjust`（一括調整）、`POST /purchase`（仕入れ登録）、`GET /logs`（在庫異動ログ）
- `recipes.js` — 商品レシピ管理。`GET /api/recipes`（全レシピ）、`GET /menu/:menuItemId`（商品別レシピ）、`PUT /menu/:menuItemId`（レシピ一括保存・コスト自動計算）
  - 2026-12-04: `PUT /menu/:menuItemId` の保存後も `prices:sync` を配信する（原価の変化で下限・現在価格が動き得るため）

**Key services**:
- `services/socketService.js` — Singleton wrapper around Socket.io (`setIo`/`broadcast`/`broadcastToRoom`). Routes import `{ broadcast, broadcastToRoom }` from here, not from `index.js`.
- `services/pricingEngine.js` — Ticks every 30s. Uses per-item `price_step_up`/`price_step_down` (¥ amounts). Subcategory competition logic: within the same subcategory, high-demand items rise while competitor demand pulls price down. Clamps to `[min_price, max_price]`, rounds to nearest ¥25. Broadcasts `prices:updated` only when price actually changes.
- `services/pricingSettings.js` — In-memory runtime config for pricing engine parameters (TICK_INTERVAL_MS, WINDOW_SECONDS, PRICE_STEP_DOWN, HISTORY_KEEP, PRUNE_EVENTS_SECONDS).

**Utility modules** (`server/utils/`):
- `utils/time.js` — `TZ`（`process.env.TZ_REPORT` or `'Asia/Tokyo'`）、`nowInTZ()`、`todayJST()`（`sv-SE` locale でJST今日日付）、`checkLateNight(startH, endH)`（32時間表記対応）。タイムゾーン関連処理はすべてここを使う
- `utils/validate.js` — `assertDateFormat(value, fieldName)`: YYYY-MM-DD 形式チェック（不正なら `{ status, error }` を throw）、`clampInt(value, min, max, defaultVal)`: 整数クランプ

**Database schema** (`db/schema.sql`):
- `tables` — id, name, table_type ('table'|'counter'|'immediate'), status
- `categories` — id, name, sort_order, crash_pct
- `subcategories` — id, category_id, name, sort_order, crash_pct
- `menu_items` — id, category_id, subcategory_id, name, base_price, current_price, min_price, max_price, price_step_up, price_step_down, is_drink, is_active, crash_enabled, is_crashed, image_url (filename only), tax_category ('standard'|'reduced'), is_staff_only
- `orders` — id, table_id, status, total_amount, payment_method ('cash'|'card'|'emoney'|'split'), cash_amount, card_amount, emoney_amount (分割会計の方法別金額。単一方法時は選んだ方法=total_amount。合計=total_amount), opened_at, closed_at, guest_count, discount_amount, tax_rate, tax_amount, late_night_rate, late_night_amount, memo, gift_cert_amount, gift_cert_no_change, charge_per_person, charge_amount, receipt_type ('normal'|'black_cancelled'|'void'|'red', default 'normal'), original_order_id (赤伝票・取消し証跡で使用)
- `order_items` — id, order_id, menu_item_id, quantity, unit_price, item_name, status, created_at
- `pricing_events` — demand tracking, pruned after 10 min
- `price_history` — last 60 records per item (sparkline data)
- `system_settings` — key-value table (tax_rate, late_night_rate, late_night_start, late_night_end, charge_enabled, charge_time_slots, reduced_tax_rate, default_tax_category, register_open, register_open_cash, register_opened_at)

### Client (`client/src/`)

**Routing** (`App.jsx`):
- `/start` → `RegisterStartPage` — レジオープン前画面。金種入力モーダル（`CashDenomModal`）で開店準備金を入力し `register_open: true` をPATCH → `/` へリダイレクト。`register_open` が既に true なら `/` へリダイレクト（`RedirectIfOpen` ガード）
- `/` → `POSPage` — staff-facing POS (table grid, menu, order panel, payment)。`register_open` が false なら `/start` へリダイレクト（`RequireRegisterOpen` ガード）
- `/board` → `BoardPage` — price display board with sparklines。`register_open` が false なら「レジオープン前です」画面を表示（`PublicGuard`）
- `/table/:tableId` → `TablePage` — customer-facing order screen; shows WelcomeScreen (guest count selection) on first visit, then menu. Guest count selection immediately creates the order (and charges) in the DB.（`PublicGuard`）
- `/kitchen` → `KitchenPage` — kitchen display（`PublicGuard`）

**ルートガード**:
- `RequireRegisterOpen` — `register_open=false` なら `/start` へ Navigate
- `RedirectIfOpen` — `register_open=true` なら `/` へ Navigate
- `PublicGuard` — `register_open=false` なら `RegisterClosedScreen`（時計表示）を返す、true なら children を表示

**POSPage navigation** (sidebar、折りたたみ可能):
グループ「操作」:
- レジ画面 (id: `pos`) — TableGrid + OrderPanel
- レジクローズ (id: `close`) — RegisterClosePage（日計レポート・金種入力・PDF出力・クローズ確定）

グループ「マスタ管理」:
- テーブル管理 (id: `tables`) — TableManager
- 商品管理 (id: `menu`) — MenuManager
- カテゴリ管理 (id: `categories`) — CategoryManager
- 価格エンジン (id: `pricing`) — PricingSettings

グループ「分析」:
- 売上管理 (id: `reports`) — ReportsPage
- 伝票情報 (id: `receipts`) — ReceiptsPage

グループ「設定」:
- システム管理 (id: `system`) — SystemSettingsPage

フッター（外部リンク）:
- 価格ボード ↗ — opens /board in new tab
- キッチン ↗ — opens /kitchen in new tab

**Data layer**:
- `api.js` — Fetch wrapper, all calls go through `BASE = /api`. 主なAPI: `getStaffMenu()` → `GET /menu?staff=true`; `getAllMenu()` → `GET /menu/all`; `uploadMenuImage(formData)` → `POST /api/uploads/menu-images` (multipart, returns `{ filename }`); `voidAndReissue(orderId)` → `POST /api/receipts/:orderId/void-and-reissue`; `getLogs({from,to,receipt_type,payment_method,limit,offset})` → `GET /api/logs`; `archiveOldData(beforeDays)` → `POST /api/maintenance/archive`; `getSystemSettings()` / `updateSystemSettings(data)` → `GET/PATCH /api/system/settings`; `getAnalytics(start, end)` → `GET /api/reports/analytics`（売上管理ページ）; `getDailyReport(date, since)` → `GET /api/reports/daily`（レジクローズ専用）
- `socket.js` — Single shared Socket.io client instance (auto-reconnect)
- `store/usePriceStore.js` — Zustand store; `initPrices()` on page load, `updatePrices()` on `prices:updated` socket event; tracks `direction` and `flash` for animations
- `utils/livePrice.js` — `livePriceOf(prices, item)`（2026-12-04・重大①）: 即会計（`ImmediateCheckoutPanel`）がカートへ入れる単価＝商品カードの表示価格。価格ストア（usePriceStore）の `current_price` を優先し、ストアに無い商品（フード・裏メニュー等。`/api/prices` の対象外）は商品データへフォールバックする。タップ・選択肢の確定・カートの「＋」の時点の価格を使い、「＋」で単価が変わっていれば同じ単価の行へ加算するか新しい行にする。**`['menu-staff']` の商品データは価格が動いても更新されないので、請求単価には使わない**
- POSPage は socket の `'connect'`（再接続を含む）で `api.getPrices() → initPrices` と `['menu-staff']`・`['system-settings']` の取り直しを行う（2026-12-04）。サーバは接続時に価格を送らないため、切断中の `prices:updated`/`prices:sync` や暴落の開始・解除の通知を取りこぼすと、表示と請求単価が古いままになる
- `components/pos/Sparkline.jsx` — SVG sparkline chart; fetches `GET /api/prices/:id/history?limit=14` via TanStack Query (staleTime: 30s, refetchInterval: 35s); appends live price from usePriceStore as the final point; color: emerald (up) / red (down) / slate (flat); renders polyline + fill area + base_price dashed line + end dot
- `components/pos/MenuGrid.jsx` — Customer screen (`showImage=true`): 3-column grid, `aspect-video` images with `object-contain`. Staff screen (`showImage=false`): 2-column grid. All cards show `<Sparkline>` below price (replaces the former h-1 bar)

**Real-time pattern**: Components register named socket handlers in `useEffect` and pass the same reference to `socket.off()` on cleanup. Never use `socket.off(event)` without a handler reference — it removes all listeners for that event.

**Data fetching**: TanStack Query v5 for all API calls. Real-time updates from socket use `queryClient.setQueryData()` directly (avoids HTTP re-fetch). Optimistic updates in `addItemMutation` with rollback on error.

### Key Data Flow

**Surge pricing loop**:
1. `POST /api/orders/:id/items` → inserts into `pricing_events`
2. PricingEngine tick (30s) → reads demand per item and per subcategory, computes target price using `price_step_up`/`price_step_down`, updates `menu_items.current_price`, broadcasts `prices:updated`
3. Client `usePriceStore.updatePrices()` → UI re-renders with flash animation

**Payment calculation** (order of operations, all prices are tax-inclusive 内税):
1. Split items into `standard` (tax_category='standard') and `reduced` (tax_category='reduced') groups
2. standardItemsTotal = sum of standard items; reducedItemsTotal = sum of reduced items
3. taxable_standard = standardItemsTotal + charge_amount + late_night_amount − discount_amount (min 0)
4. discountRemainder = max(0, discount − standardItemsTotal − charge − late_night)
5. taxable_reduced = max(0, reducedItemsTotal − discountRemainder)
6. tax_amount = `Math.round(taxable_standard × tax_rate / (1 + tax_rate))` + `Math.round(taxable_reduced × reduced_tax_rate / (1 + reduced_tax_rate))` — for display only
7. total = taxable_standard + taxable_reduced
8. gift_cert_amount reduces the cash amount due (if gift_cert_no_change=true, capped at total)

late_night_amount = `itemsSubtotal × late_night_rate` (applied to items only — charge excluded)

**Table lifecycle**: `available` → (customer selects guest count on TablePage → order created immediately with charge) → `occupied` → (payment) → `available`. Status changes broadcast as `table:status_changed`.

**Table cards** (POSPage TableGrid): Occupied tables show total_amount (items + charge, 税込み) + guest count + elapsed time (hh:mm since opened_at). Empty tables render the same DOM block with `invisible` class to maintain equal card heights. The card updates immediately after order creation (before any items) via `order:updated` socket event invalidating `['orders-open']`.

## Important Constraints

- **Numeric types**: PostgreSQL `NUMERIC` columns return as strings in `pg`. Always use `::float` casts in SQL queries. Never rely on `RETURNING *` for numeric fields — re-fetch with explicit casts or cast inline.
- **Soft delete**: Menu items are never hard-deleted; use `is_active = FALSE`. Orders and order items can be hard-deleted.
- **Transactions**: Any mutation to `order_items` must call `recalcTotal(client, orderId)` within the same transaction using the pool client, not the module-level `query()`.
- **Socket rooms**: Table-specific events use room `table:${tableId}`. Subscribe via `client:subscribe_table` / `client:unsubscribe_table` events.
- **Late-night time format**: 32-hour format (e.g., 29 = 5:00 AM next day). Server-side check uses JST via `toLocaleString('en-US', { timeZone: 'Asia/Tokyo' })`. Client-side check uses `new Date().getHours()` with same 32h math.
- **System settings**: Always read from `system_settings` table at payment time — never cache in application memory.
- **`order:updated` socket payload**: Always include `{ tableId, orderId, items, total, chargeAmount, chargePerPerson, guestCount }`. Missing charge fields cause the client to fall back to stale cached values; include all fields in every broadcast.
- **Charge creation & guest-count change**: `POST /api/orders` reads `charge_enabled` and `charge_time_slots` from `system_settings` at order creation time and stores the resolved `charge_per_person` and `charge_amount` on the order row. Changing the guest count later via `PATCH /api/orders/:id/guest-count` recalculates `charge_amount = charge_per_person × new_count` using the **seating-time `charge_per_person`** (it does not re-resolve the time slot at the current time, so a late correction never changes the per-person rate). Charge is otherwise not recalculated (adding/removing items does not touch charge).
- **Tax-inclusive pricing**: All menu prices are 税込み. Do not add tax on top of `total_amount`. `tax_amount` is back-calculated for display only. Two rates: `tax_rate` (standard, default 10%) and `reduced_tax_rate` (reduced, default 8%), set per-item via `menu_items.tax_category`.
- **粗利計算**: 定義は `粗利 = SUM(orders.total_amount) − SUM(数量 × レシピ原価)`。`/analytics`・`/cost-analysis`・`/profit-summary` の3本すべてこの定義で、数字は一致する。チャージと深夜料金は原価が無いため丸ごと粗利になる。
  - `RECIPE_COST_CTE` は `LEFT JOIN` のため、**レシピ未登録の商品は原価0＝粗利100%として集計され、粗利が実態より上振れする**。`/analytics` はこれを可視化するため `cost_coverage_pct`（原価設定済み商品の売上構成比）を返し、100%未満なら画面に警告を出す。
  - **売上と原価は必ず別クエリ/別CTEで集計する**。`orders` に `order_items` を JOIN して一度に集計すると `total_amount` が明細行数だけ重複加算される。`fetchRangeTotals()` および `/profit-summary` の `daily_revenue`/`daily_cost` がこの分離パターン。
  - 滞在時間の集計は即会計テーブル（`tables.table_type = 'immediate'`）を除外する（開店と同時に会計されるため平均を0分側に引っ張る）。
- **Crash feature**: `menu_items.crash_enabled` / `is_crashed` and `categories.crash_pct` / `subcategories.crash_pct` support forced price drops. Crash/reset endpoints exist in `menu.js`.
- **Image storage**: `menu_items.image_url` stores the **filename** (e.g., `beer.jpg`), NOT a full URL. Client constructs `/uploads/{filename}` to display images. Docker: served by Nginx directly from the `uploads` volume at `/usr/share/nginx/html/uploads/`. Local dev: served by Express static at `/uploads/`, proxied via Vite.
- **Staff-only items**: `menu_items.is_staff_only=TRUE` items are excluded from `GET /api/menu` (customer screen). Use `GET /api/menu?staff=true` (POSPage via `api.getStaffMenu()`) to include them.
- **uploads volume**: Persists across container rebuilds. Never use `docker compose down -v` unless intentionally deleting uploaded images.
- **レジ開閉フロー**: `system_settings.register_open` が `'true'` のときのみ `/` へアクセス可能。`/start` でオープン（金種入力 → `register_open: true` + `register_open_cash` PATCH）、`RegisterClosePage` でクローズ（`register_open: false` PATCH → `/start` リダイレクト）。`register_opened_at` はオープン時に自動セットされ、日計レポートの `since` パラメータとして使用される。
- **赤伝票（void-and-reissue）**: 当日の `paid` オーダーのみ操作可能。元オーダーを `black_cancelled` に変更し、`void`（証跡）と `red`（赤伝票、status='open'）を生成。二重取消し防止（`void` レコードの存在チェック）あり。`reports.js` の集計は `void`/`black_cancelled` を除外する。
- **receipt_type**: `orders.receipt_type` は `'normal'`（通常）、`'black_cancelled'`（取消し済み黒伝票）、`'void'`（取消し証跡）、`'red'`（赤伝票）の4値。新規オーダー作成時は `'normal'`（デフォルト）。
- **分割会計（複数支払い方法）**: 1会計を現金・カード・電子マネーに金額単位で分割できる。方法別金額を `orders.cash_amount`/`card_amount`/`emoney_amount` に保存し、**不変条件 `cash_amount + card_amount + emoney_amount = total_amount − gift_cert_amount`** を常に保つ（単一方法時は選んだ方法のカラム=`total_amount − gift_cert_amount`）。**金券（商品券）は非現金**として方法別カラムから差し引く（レジクローズの「商品券」行と現金在高の二重計上を防ぐ。釣り有りで金券>総額のときは負値＝払い出す釣り現金を表す）。`payment_method` は代表値（単一なら方法名、2方法以上なら `'split'`）。売上集計・レジ精算の方法別金額は必ず `SUM(cash_amount)` 等（**旧: `SUM(total_amount) FILTER (WHERE payment_method=...)` は使わない**）で集計する。これにより `RegisterClosePage` の現金在高（`cashSystem = registerOpenCash + cashPay.revenue`）が分割の現金分のみを正しく反映する。**金券とは併用不可**（金券を使う会計は単一方法）。UI: `PaymentModal`/`ImmediateCheckoutPanel` の「分割」トグルで方法別金額を入力（割当済=会計総額で会計可）。既存データは `schema.sql` のバックフィルで `payment_method` → 方法別カラムへ移行済み。
  - **2026-12-04（重大②）: このバックフィル（`schema.sql`）はサーバ起動のたびに流れるため、金券で全額払いの会計（`gift_cert_amount >= total_amount`。正しい値は、釣りなし＝金券＝総額なら方法別3カラムとも0、釣りありで金券＞総額なら代表方法の列が負＝払い出す釣り）を対象から除外している**。除外が無かったため起動のたびに総額で上書きされ、方法別の集計とレジクローズの現金在高が金券の分だけずれていた。過去分の修復は `deploy/migrations/2026-12-04_giftfull_method_amounts_{up,down}.sql`（必ず修正版のデプロイ後に流す。修正前のコードへ戻すと、起動時に再び書き換わる）。


# melta UI - AI向け指示

> このDSは Claude Code でのヴァイブコーディングに最適化されている。UI生成時に必ずこのファイルから読み始めること。

**読み込みモード**:

| モード | 読むファイル | 用途 |
|--------|------------|------|
| クイック | CLAUDE.md のみ | 単体UIの生成（ボタン、カード等） |
| 標準 | + foundations/theme.md + 関連 component md | ページ単位の生成 |
| MCP | MCP ツール（`get_token` / `get_component`）| AI ツール統合 |
| フル | 全ファイル（下記の読み順に従う） | 新規プロジェクト構築・DS変更 |

> クイックリファレンスだけで基本的なUIは生成可能。コンポーネント仕様が必要な場合のみ該当 md を追加で読み込む。

**機械可読データ**: `tokens/tokens.json`（~106トークン）+ `metadata/components.json`（28コンポーネント）

**フル読み順**: CLAUDE.md → foundations/design_philosophy.md → foundations/theme.md → foundations/ → components/ → patterns/ → foundations/prohibited.md（プロジェクト側に `foundations/theme.md` がある場合はそちらを優先）

---

## 設計原則（5つ）

1. **Layered** — Background → Surface → Text/Object の3層でUIを構成する
2. **Contrast** — テキストは背景に対してWCAG 2.1準拠（4.5:1以上）
3. **Semantic** — 色は用途で指定する（`bg-surface-primary` ≠ 生の `bg-white`）
4. **Minimal** — 1つのViewに使う色は3色まで（背景・アクセント・テキスト）
5. **Grid** — スペーシングは4の倍数を基本、8の倍数を推奨する

---

## HTMLテンプレート

> Tailwind CDN 使用時は以下を `<head>` に必ず含める。`primary-*` が未定義だとセマンティックカラーが機能しない。

```html
<script src="https://cdn.tailwindcss.com"></script>
<script>
tailwind.config = {
  theme: {
    extend: {
      colors: {
        primary: {
          50:'#f0f5ff',100:'#dde8ff',200:'#c0d4ff',300:'#95b6ff',
          400:'#6492ff',500:'#2b70ef',600:'#2250df',700:'#1a40b5',
          800:'#13318d',900:'#0e266a',950:'#07194e'
        },
        wf: { bg:'#FFFFFF', surface:'#F5F5F5', border:'#E0E0E0', text:'#333333', 'text-sub':'#888888', accent:'#666666' }
      },
      fontFamily: {
        sans: ['Inter','Hiragino Sans','Hiragino Kaku Gothic ProN','Noto Sans JP','sans-serif']
      }
    }
  }
}
</script>
<style>.text-body { color: #3d4b5f; }</style>
```

---

## クイックリファレンス

### レイアウト
```
ページ全体         : bg-gray-50 min-h-screen
ページコンテンツ   : max-w-7xl mx-auto px-8 py-12
サイドバー＋メイン : flex h-screen（ボーダー分離、gap不要）
セクション間隔     : mt-10 〜 mt-14
仕切り線           : border-t border-slate-200
```

### テキスト
```
見出し             : text-3xl font-bold text-slate-900（32px）
本文               : text-base text-body leading-relaxed（18px, line-height 2.0）
フォーム制御ラベル : 包含 <div> に leading-normal（body の lh 2.0 リセット）
空状態メッセージ   : text-base text-slate-500 text-center py-16
フォントスタック     : Inter, Hiragino Sans, Hiragino Kaku Gothic ProN, Noto Sans JP, sans-serif
```

### コンポーネント
```
カード             : bg-white rounded-xl border border-slate-200 p-6 shadow-sm
カードグリッド     : grid grid-cols-2 md:grid-cols-3 gap-6
CTAボタン（M）     : inline-flex items-center justify-center gap-2 h-10 px-4 text-[1rem] font-medium bg-primary-500 text-white rounded-lg hover:bg-primary-700 cursor-pointer
CTAボタン（L）     : inline-flex items-center justify-center gap-2 h-12 px-6 text-[1rem] font-medium bg-primary-500 text-white rounded-lg hover:bg-primary-700 cursor-pointer
CTAボタン（S）     : inline-flex items-center justify-center gap-1.5 h-8 px-3 text-[0.875rem] font-medium bg-primary-500 text-white rounded-lg hover:bg-primary-700 cursor-pointer
サブボタン         : inline-flex items-center justify-center gap-2 h-10 px-4 text-[1rem] font-medium bg-white text-slate-700 border border-slate-200 rounded-lg hover:bg-gray-50 cursor-pointer
Icon+Textボタン    : inline-flex items-center justify-center gap-2 h-10 pl-3 pr-4 text-[1rem] font-medium（アイコン側を狭く）
アイコンボタン（M）: w-10 h-10 inline-flex items-center justify-center cursor-pointer + aria-label（icon w-5 h-5）
アイコンボタン（S）: w-8 h-8 inline-flex items-center justify-center cursor-pointer + aria-label（icon w-4 h-4）
アイコンボタン（L）: w-12 h-12 inline-flex items-center justify-center cursor-pointer + aria-label（icon w-5 h-5）
入力欄             : w-full px-3 py-2 text-base border border-slate-300 rounded-lg focus:ring-2 focus:ring-primary-500/50 caret-primary-500
セレクト           : appearance-none pl-3 pr-10 + relative wrapper + SVG chevron（absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4）← ネイティブ矢印は使用禁止
横並びフォーム     : flex flex-wrap items-end gap-4（外枠）+ 各 div.leading-normal > label + 要素 h-11 leading-normal（py-2 外す）+ ボタン h-11 inline-flex items-center（→ patterns/form.md 必読）
バッジ（デフォルト）: bg-slate-100 text-slate-700 px-3 py-1 rounded-full text-xs font-medium
タグ（削除可能）   : inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-medium + ×ボタン
フィルターチップ   : inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-sm border cursor-pointer + aria-selected
Alert（Info）      : flex items-start gap-3 p-4 bg-primary-50 border border-primary-200 text-primary-800 rounded-lg（border-l-4 禁止）
Alert（Success）   : flex items-start gap-3 p-4 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg（border-l-4 禁止）
Alert（Warning）   : flex items-start gap-3 p-4 bg-amber-50 border border-amber-200 text-amber-800 rounded-lg（border-l-4 禁止）
Alert（Error）     : flex items-start gap-3 p-4 bg-red-50 border border-red-200 text-red-800 rounded-lg（border-l-4 禁止）
テーブル外枠         : bg-white rounded-xl border border-slate-200 overflow-hidden
テーブルヘッダ行     : border-b border-slate-200 bg-gray-50
テーブルヘッダセル   : <th scope="col"> text-left py-3 px-4 text-xs font-medium text-slate-500 uppercase tracking-wider
テーブルデータ行     : hover:bg-gray-50 transition-colors
テーブルデータセル   : py-3 px-4 text-sm（主値 text-slate-900 / 副値 text-body）
Accordion トリガー : w-full flex items-center justify-between py-4 text-left text-base font-medium text-slate-900 cursor-pointer
ディバイダー（水平）: border-t border-slate-200（<hr> or role="separator"）
ディバイダー（テキスト付き）: flex items-center gap-4 + 両側 flex-1 border-t border-slate-200 + 中央 text-sm text-slate-500
ディバイダー（垂直）: border-l border-slate-200 self-stretch + role="separator" aria-orientation="vertical"
Stepper Indicator  : w-8 h-8 rounded-full inline-flex items-center justify-center text-sm（Completed: bg-primary-500 text-white / Active: border-2 border-primary-500 / Upcoming: bg-slate-100 text-slate-500）
Stepper Connector  : flex-1 h-0.5 mx-3（完了区間: bg-primary-500 / 未着手: bg-slate-200）
Date Picker Trigger: w-full flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-base + Calendar アイコン
Date Picker Popup  : absolute mt-1 w-[320px] bg-white rounded-xl border border-slate-200 shadow-md z-20 p-4
Date Picker Day    : w-10 h-10 inline-flex items-center justify-center text-sm rounded-lg（Selected: bg-primary-500 text-white / Today: font-semibold text-primary-500）
```

### アイコン
```
Charcoal           : w-5 h-5 fill="currentColor" text-body ← assets/icons/{Name}.svg（プライマリ・207個）
Lucide             : w-5 h-5 stroke="currentColor" fill="none" ← assets/icons/lucide/{name}.svg（補完・15個）
小サイズ           : w-4 h-4 ← 同SVGをTailwindで縮小（Charcoal優先、Lucide補完）
アイコンボタン     : w-8/w-10/w-12 h-8/h-10/h-12（S/M/L）inline-flex items-center justify-center cursor-pointer + aria-label 必須
```

### ナビゲーション
```
サイドバー（標準）  : w-64 bg-white border-r border-slate-200 flex-shrink-0 flex flex-col h-screen
サイドバー（コンパクト）: w-16 items-center（アイコンのみ + aria-label + title 必須）
サイドバー構成       : 3ゾーン必須（Header + nav + Footer mt-auto border-t）
サイドバー nav       : <nav aria-label="メインナビゲーション"> 必須
ナビアイコン         : flex-shrink-0 を付与
ナビ（Active）     : flex items-center gap-3 px-4 py-2.5 text-sm font-medium text-primary-500 bg-primary-50 rounded-lg + aria-current="page"
ナビ（Default）    : flex items-center gap-3 px-4 py-2.5 text-sm font-medium text-body hover:bg-gray-50 rounded-lg transition-colors
タブ underline（Active）  : text-sm font-semibold text-primary-500 border-b-2 border-primary-500 cursor-default
タブ underline（Inactive）: text-sm font-medium text-slate-500 border-b-2 border-transparent hover:text-slate-700 cursor-pointer
タブ bar（Active）  : flex-1 relative flex items-center justify-center py-4 text-sm font-semibold text-slate-900 + インジケーターバー（w-56px h-4px bg-primary-500 rounded absolute bottom-0）
タブ bar（Inactive）: flex-1 relative flex items-center justify-center py-4 text-sm font-medium text-slate-400 hover:text-slate-600 hover:bg-slate-100
パンくずリスト     : text-sm + text-slate-500 hover:text-slate-700 / 現在ページ text-slate-900 font-medium
ページネーション   : w-10 h-10 rounded-lg cursor-pointer + Active bg-primary-500 text-white / Inactive bg-white border
```

### データ・フィードバック
```
アバター（M）      : w-10 h-10 rounded-full（イニシャル: bg-primary-50 text-primary-500 font-medium）+ role="img" aria-label="名前"
プログレスバー     : bg-slate-200 rounded-full h-2（フィル: bg-primary-500 rounded-full h-2）+ role="progressbar" aria-valuenow aria-valuemin="0" aria-valuemax="100"
スケルトン         : bg-slate-200 rounded-md skeleton-pulse + aria-busy="true" role="status"
空状態             : text-center py-16 + アイコン(w-16 h-16 bg-slate-100 rounded-full) + 見出し + 説明 + CTAボタン
ツールチップ       : bg-slate-600 text-white text-sm rounded-lg shadow-sm px-3 py-2（width: max-content, max-width: 20rem）
```

### ワイヤーフレーム（低忠実度プロトタイプ用）
```
背景               : bg-wf-bg (#FFFFFF)
サーフェス         : bg-wf-surface (#F5F5F5)
ボーダー           : border-wf-border (#E0E0E0)
テキスト           : text-wf-text (#333333)
サブテキスト       : text-wf-text-sub (#888888)
アクセント         : text-wf-accent / bg-wf-accent (#666666)
CSS変数            : --wf-bg / --wf-surface / --wf-border / --wf-text / --wf-text-sub / --wf-accent
```

---

## 禁止パターン要約

| 禁止 | 代替 |
|------|------|
| `text-black` | `text-slate-900` |
| `bg-gray-300`以上の背景 | `bg-gray-50` 〜 `bg-gray-200` |
| `rounded-none` on cards | `rounded-xl` |
| `shadow-lg` / `shadow-2xl` | `shadow-sm` 〜 `shadow-md`（オーバーレイ: `shadow-xl`） |
| `border-gray-100` | `border-slate-200` |
| `text-gray-400` for body | `text-body` (#3d4b5f) |
| `py-0.5` for buttons | `h-8` 以上（S: `h-8` / M: `h-10` / L: `h-12`） |
| カード/Alert上部・左端のカラーバー（`border-t-4` / `border-l-4` / 色付き `div`） | `border border-*-200 rounded-lg` で全周ボーダー |
| カード直下の `<fieldset>` + `<legend>` | `<div>` + `<h2>` でセクション見出し |
| 日付セレクトの均等幅（`grid-cols-3`） | `flex` + 年 `w-28`、月・日 `w-20` |
| 色だけで情報伝達 | アイコン/テキストを併用 |
| `tracking-tight` | 見出し1%、本文2%を基本 |
| プレースホルダーのみのラベル | 必ず `<label>` を使用 |
| 派手なグラデーション / ネオンカラー / 過剰なアニメーション | セマンティックカラー、150〜300ms フィードバックに限定 |
| フォーム制御ラベル包含divの `leading-normal` 省略 | 包含 `<div>` に `leading-normal` 付与 |
| `bg-indigo-*` / `bg-blue-*` 等のハードコード | `primary-*` を使用（foundations/theme.md で定義） |
| `<th>` の `scope` 省略 | `<th scope="col">` 必須 |
| `<nav>` の `aria-label` 省略 | `aria-label="メインナビゲーション"` 必須 |

> 全禁止パターン（76項目）+ AI生成パターンの排除: `foundations/prohibited.md` 参照

---

## Foundation / コンポーネント一覧

**Foundations (10)**: color, spacing, typography, elevation, radius, motion, z-index, icons, accessibility, emotional-feedback — 各 `foundations/{name}.md`

**Components (28)**: button, card, checkbox, modal, sidebar, textfield, select, dropdown, radio, toggle, toast, list, badge, tag, table, tooltip, tabs, breadcrumb, pagination, avatar, progress, alert, accordion, skeleton, datepicker, divider, stepper, copy-button — 各 `components/{name}.md`

**Skills (1)**: design-review — `skills/design-review/SKILL.md`（DSチェック・違反検出・修正提案）

**Patterns (5)**: layout, form, navigation, interaction-states, responsive — 各 `patterns/{name}.md`

---

## タスクベース読み込みガイド

| タスク | 読み込むファイル（順序） |
|--------|------------------------|
| 単体コンポーネント生成 | CLAUDE.md のみ |
| ページ生成 | + foundations/theme.md → patterns/layout.md → 関連 component md |
| ダークモード対応 | + foundations/theme.md（CSS変数）→ foundations/color.md（Dark列） |
| フォーム画面 | + patterns/form.md → textfield / select / checkbox / button |
| データ一覧 | + table.md → pagination.md → badge.md |
| ダッシュボード | + foundations/theme.md → layout.md → card / table / progress / badge |
| 設定画面 | + tabs.md → toggle / select / radio |
| モーダル / 確認 | + modal.md → button.md |
| Loading / 空状態 | + skeleton.md → interaction-states.md |
| 通知フィードバック | + toast.md → alert.md → interaction-states.md |
| サイドバー付きページ | + sidebar.md → layout.md |
| ナビゲーション | + navigation.md → sidebar.md → tabs / breadcrumb |
| レスポンシブ対応 | + patterns/responsive.md → layout.md |
| アクセシビリティ確認 | + foundations/accessibility.md |
| アイコン選択 | + foundations/icons.md |
| ウィザード / ステップ画面 | + stepper.md → button.md |
| 日付入力フォーム | + datepicker.md → textfield.md → form.md |
| セクション分割 | + divider.md → layout.md |
| テーマカスタマイズ | foundations/theme.md → foundations/color.md（CLAUDE.md 不要） |
| DS変更 / 新コンポーネント | フル読み込み |

---

## テーマ・カラー変数・ダークモード

> テーマ設定・CSS変数定義・ダークモード切替: `foundations/theme.md` を参照。

<!-- ダークモードを有効にするには OFF → ON に変更してください -->
| 設定 | 値 |
|------|-----|
| **ダークモード** | `OFF` |

- `OFF`: ライトモードのみで設計・生成する（デフォルト）
- `ON`: ダークモード対応を含めて設計・生成する（`foundations/theme.md` + `foundations/color.md` Dark列 を参照）

---

## Design Context

> このセクションは `/teach-impeccable` で自動生成される。フォーク後に再実行すると、あなたのプロジェクトに合わせた内容に上書きされる。

### Users
- **対象**: B2B / B2C 両方の汎用デザインシステム
- **エンドユーザー**: 業務SaaSを使うビジネスパーソンから、ECサイト・予約サービスの一般消費者まで
- **利用コンテキスト**: ダッシュボード、管理画面、EC、予約、学習、医療、行政など幅広いドメイン
- **DSの消費者**: 人間の開発者・デザイナー、および Claude Code / Cursor 等の AI コード生成エージェント

### Brand Personality
- **3語で表すと**: 静謐・精緻・温もり（Quiet · Precise · Warm）
- **声のトーン**: 「声を張らずに伝わる」— 主張しすぎない、でも確かに伝わる
- **コアメタファー**: 「機能的な黒子であり、たまに微笑む」
- **感情目標**: 心地よい集中 → 洗練された効率 → 穏やかな親しみ（この順で優先）

### Aesthetic Direction
- **ビジュアルトーン**: ミニマルだが冷たくない。フラットな基盤に Background → Surface → Text の3層で奥行きを出す
- **参考プロダクト**: Linear / Notion（高速でミニマル、プロフェッショナルなSaaS）、Stripe / Vercel（洗練されたデベロッパー向けデザイン）
- **アンチリファレンス**: 派手なグラデーション・ネオンカラーの SaaS 風デザイン、Bootstrap 的な没個性テンプレート
- **テーマ**: 上部「テーマ・カラー変数・ダークモード」セクションの設定値に従う

### Design Principles
1. **Content First** — UIは黒子。コンテンツが主役であり、装飾ではなく構造で伝える
2. **Calm Confidence** — 信頼感を静かに醸成する。過剰な演出より、正確なスペーシングとコントラストで品質を示す
3. **Inclusive by Default** — WCAG 2.1 AA準拠はオプションではなくデフォルト。あらゆるユーザーが迷わず使える
4. **Systematic Warmth** — 4px グリッド・セマンティックカラー・制限されたシャドウで一貫性を保ちつつ、Success 時の微細なアニメーションで人間味を添える
5. **Machine-Readable** — トークン・メタデータ・セマンティック命名により、AIエージェントが正確にUIを生成できる

---

# POS計装・演出プロジェクト 恒久ルール（pos_work_spec.md より転記・厳守）

以下は `pos_work_spec.md` フェーズ0の指示により恒久ルール化したもの。計装・演出関連の作業では常に厳守する。

## 絶対ルール（厳守）
- 開発中は本番DB・本番環境に触れない。全変更はブランチ上で行う
- 本番デプロイはClaude Codeが実施してよい。ただし下記「デプロイ条件」を全て満たす場合のみ
- 既存コードの行およびコメントを削除しない。変更は追加を基本とし、削除・置換が必要な場合は理由を提示して事前承認を得る
- 各フェーズの実装前に設計案を提示し、ユーザーの承認を得てから書き始める
- マイグレーションは必ず可逆（rollback手順付き）
- 不明な仕様を推測で実装しない。質問する

## デプロイ条件（本番反映時に厳守）
1. 営業時間外にのみ実施する
2. 直前にDB・設定ファイル・アプリの現行バージョンのフルバックアップを取得し、別環境へのリストアが通ることを確認してから反映する。リストア未検証のバックアップはバックアップと見なさない
3. ロールバック手順（マイグレーションdown＋直前バージョンへの復帰コマンド）を事前に提示し、ユーザーの承認を得る
4. デプロイ作業は対話モードでユーザー同席のもと、1コマンドずつ承認を得て実行する。自動承認・権限スキップ系のモードは使用禁止
5. 反映後スモークテスト（注文 → 会計 → 価格tick → 暴落発動 → 各ログの整合確認）を実施し、結果を報告する

# 価格エンジン（Phase7）凍結パラメータ（変更は要承認）

以下は Phase7 で確定した価格モデルの凍結パラメータ。config は `server/services/pricingModel.js`（BASE_MARKUP・MARKUP_UNIT_TABLE・STEP_RATE・STEP_UNIT・GRID_HALF_SPAN・SEESAW_DIST・COST_FLOOR_MULTIPLIER・PERIOD_MINUTES）と `server/services/rng.js`（シード可能PRNG mulberry32）に集約。**※旧 Phase4/Phase6 の格子関数（snapGrid/softFloor/anchorP6/maxP6/gridStepUp/gridStepDown/hardFloor 等）と soft_floor_08 移行は DEPRECATED（コードは rollback 用に残置・参照しないこと）。band_offset 方式は本モデルで置換・不採用。**

- **運用メモ（market_days）**：取引ナイトは**金曜・土曜固定・週2**。**月曜定休**。**寄り付き（価格リセット）はレジオープンでは自動発火せず、スタッフが手動で任意のタイミングに行う**（価格は前セッションから持ち越す。オーナー指定 2026-08-18）。

- **base** ＝ `menu_items.base_price`（現行実売価格＝定価）。エンジンは書き換えない。**base=0 の時価商品（price_editable）はエンジン・暴落とも対象外**。
- **pricing_base（帯の中心＝オーナーの言う「ベースプライス」・旧 anchor を統合）**＝`round_to_unit(base×1.10)`（`base`＝`menu_items.base_price`＝元の商品価格＝定価。列名は base_price のままだが、価格ゲームの基準＝中心はこの pricing_base）。ここから ±20%・上下計20ステップ（21点）。丸め単位は base で決定：`base<1000→10 ／ 1000≤base<3000→50 ／ base≥3000→100`（round half up）。**markup は engine_on 変動ドリンクの帯中心にのみ効く。engine_off/固定/時価は常に定価＝base（markup非適用）**。
- **呼値 step**＝`max(¥10, floor(pricing_base×0.02 / ¥10)×¥10)`（Phase7R2でオーナー承認 ¥5→**¥10**。2%を¥10単位で切り下げ）。全約定・表示価格は**格子 `pricing_base + n×step`（n∈[−10,+10] の21点）上のみ**。切下げにより帯は原則±20%以内だが、**pricing_base<500（最小¥10がpb×2%を上回る低価格銘柄）のみ±20%を超え得る**（可動域比率は移行レポートで管理）。丸め単位テーブル（`unitForBase`＝pricing_base/crash_floor用）は現行維持（変更なし）。移行は `deploy/migrations/2026-08-21_step_unit_10_*`（可逆・backup表方式。既存 current は新¥10格子へ ROUND スナップ＝持ち越し）。
- **表示基準（板・注文画面の色/▲▼）＝「寄り付き価格(pricing_base=中心)比」**（Phase7R3・オーナー承認。旧「定価(base_price)比」から変更）。サーバの価格ペイロード（`/api/prices`・`prices:sync`・`prices:updated`・暴落items）に `pm.displayInfo()` で `pricing_base`・`n`（中心からの段数）・`center_pct`（寄り付き比%）・`variable`（変動対象か）・`is_crashed` を付与。色規則：**`variable && n>0`＝緑▲／`n<0`＝赤▼／`n=0`＝無色**。**engine_off・ノンアル・時価・フード・ロック品（variable=false）は常に無色**、暴落中は `is_crashed` で **CRASH 表示（赤背景＋残り時間）に上書き**。**base_price（定価）と×1.10 の関係は客側UIに一切出さない**（board「基準値」列は base_price ではなく寄り付き価格 pricing_base を表示、変動幅/%も寄り付き比）。寄り付き直後は全 variable 品 n=0＝全無色。シーソー勝者/犠牲は broadcast の `event`(`seesaw_win`/`seesaw_lose`)＋`delta` で数秒ハイライト（勝者=緑点滅＋▲段/犠牲=赤点滅＋▼段、表示層のみ）。判定は `client/src/utils/priceTone.js` の `priceDisplay()` に集約。凡例「▲▼は本日の寄り付き価格との比較」を各表示付近に常設。
- **価格帯**：`ceiling(=max_price)=pricing_base+10step（≒+20%）／ floor=pricing_base−10step（≒−20%）`。**stored `min_price`＝実効floor＝`max(floor, 原価×1.2格子上スナップ)`**：原価が厳しい銘柄は floor が原価×1.2 で持ち上がる（帯下限が原価割れしない）。移行は `deploy/migrations/2026-08-18_pricing_base_grid_*`（可逆・バックアップ表方式。engine_on 変動ドリンクを新格子へ／engine_off 品は定価固定。暴落中・ロック品・時価は除外）。**2026-08-28: `GRID_HALF_SPAN`（=帯の半幅＝片側の段数）をランタイム可変化（オーナー承認）。既定10（±20%）、`system_settings.grid_half_span` に永続化・起動時 `loadPersistedGridHalfSpan()` で反映。管理画面（システム管理＞プライシング＞動く範囲）で ±20/30/40%（half=10/15/20）を選択→ `PATCH /api/system/settings {grid_half_span}` → `pm.setGridHalfSpan()` 後に `pricingEngine.recomputeBands()` が全 engine_on 変動ドリンクの stored min/max を新スパンで再計算（min=`effectiveFloor(base,cost)`＝原価×1.2床を維持＝原価割れゼロ、max=`ceilingPrice(base)`、current は新[min,max]へクランプ＝広げる時は据置・狭める時のみ丸め・暴落中は据置）＋ `prices:sync` 同期。step（1段の値幅）は不変＝段数のみ増減で格子整合は保たれる。可逆（%を戻せば min/max 復元。狭めて丸めた current のみ非可逆）。マイグレーション不要（値の再計算のみ）。`clampN/priceAtN/nForPrice/floorPrice/ceilingPrice/displayInfo` は `pm.getGridHalfSpan()` を参照。**
- **hard_floor（暴落床）**：Phase7 では実効floor（`max(格子下限 n=−10, 原価×1.2格子)`）と統一していた（旧 base×0.5/0.7 廃止）。**Phase7R で分離・深度復元**（オーナー裁定・9/4興行の目玉演出のため）。暴落床＝`pm.crashFloor(base, cost, ratio)`＝`round_to_unit(max(原価×1.2, pricing_base×ratio))` を**発動時に動的算出**。ratio は `crashSettings.js`：`CRASH_FLOOR_RATIO_DEFAULT=0.5`（engine_on 変動ドリンク＝深く）／`CRASH_FLOOR_RATIO_ENGINE_OFF=0.7`（engine_off かつ暴落可＝高額グラス等・浅め）。**通常下限（実効floor＝stored `min_price`）とは別物**（暴落は pricing_base×比率まで深く落ちる＝`current_price < min_price` が暴落中は常態）。原価が厳しい銘柄は `原価×1.2` で床が持ち上がる。原価欠損時は `pricing_base×ratio` のみ＋発動時警告。
- **運動規則（シーソー・カテゴリ内ゼロサム）**：注文で当該銘柄=勝者が **+k段（抽選 k∈{1,2,3}=0.6/0.3/0.1）** 上昇し、その上昇分を**同カテゴリ（top-level `categories`）の他 engine_on 変動ドリンクへ −1段ずつ抽選配分**（段ベースでゼロサム＝カテゴリの n 合計保存＝平均 pricing_base 維持）。**※犠牲は各銘柄独立の抽選ではなく、勝者の上昇分だけを同カテゴリへ −1段配分する「ゼロサム分配」方式（オーナー承認）**。独立抽選（全 engine_on を毎回抽選で下げる）は平均が下限へ沈み実質値下げになるため不採用。勝者は ceiling、犠牲は各自の実効floor で頭打ち（余地が尽きたら勝者上昇を配分可能分へ縮小）。**時間減衰は廃止**（価格は注文イベントのみで動く。期タイマー15分はカウントダウン表示のみ）。**qty>1 は1注文=1シーソー（v1承認。初回2晩のログで再検討＝バックログ）**、冪等再送は不発。抽選は `rng.js` のシード可能PRNG（テストは env `SEESAW_SEED` 固定で再現／本番は register_opened_at＋連番＋時刻で日々変わる）。event_type=`seesaw_win`/`seesaw_lose`（trigger=`order`）。※呼値が銘柄で異なるため段ゼロサムは円合計を厳密保存しない（差はごく僅か・market_openでリセット）。**2026-08-28: 上昇段 k を +3 超へ拡張可能に（オーナー承認）。`setSeesawDist` は元々 steps≥1 の任意段・sum=1 を受け付ける汎用実装で、UI（システム管理＞プライシング＞上がりやすさ）を +1〜+5段の手入力＋プリセット「もっと派手」（+4/+5を厚め）に拡張。k を増やす＝下がる銘柄が増える（distinct優先1段ずつ＝ゼロサム維持）。勝者の上昇は `up0=min(k, pm.getGridHalfSpan()-nW)` で「動く範囲」の段数が上限（範囲を広げれば k も活きる）。犠牲配分・段ゼロサム・rng は不変。**
- **寄り付き（market open）**：`engine_enabled` のドリンクを **pricing_base（n=0＝ベースプライス）** へ戻す。**レジオープンでは自動発火しない（前セッションの価格を持ち越す）**（オーナー指定 2026-08-18）。実行はスタッフが手動で任意のタイミング（システム管理＞価格モデル＞寄り付きリセット、`POST /api/system/market-open`、trigger='manual'）。event_type=`market_open`。**運用裁定（Phase7R）：金土の営業開始時は価格リセット（寄り付き）必須＝開場儀式。平日は持ち越し容認**。実施状況は `system_settings.last_market_open_at`（`doMarketOpen` が変化有無に関わらず無条件記録＝changed=0でも実施済み検知）に記録。GET `/api/system/settings` が `last_market_open_at`／`market_reset_done`（＝last_market_open_at > register_opened_at のセッション基準）／`is_trading_night`（register_opened_at の JST 曜日が金/土）を返し、管理・レジ画面ヘッダに**「本日の価格リセット未実施」赤バッジ**（金土かつ未実施のみ・socket `market:open` で即消去）を表示。**UI文言は非エンジニア向けに「本日の価格リセット」を主・「寄り付き」は括弧書き**（オーナー指定）。
- **暴落**：`crash_eligible` の銘柄を **crash_floor（Phase7R の暴落床＝上記 hard_floor）へ即時**、5分で**暴落前の格子位置**へ復帰（`price_before`＝発動時に crash_manual へ記録した唯一の真実。復帰は新格子へsnap+[floor,ceiling]クランプ＝stored `[min_price,max_price]`。engine_off 固定品は base へ復帰）。event_type=`crash_manual`/`crash_reset`。**約定は crash_floor 価格で通る**（約定経路 orders.js/payments.js に格子スナップ・アサーションは無く、`current_price` をそのまま `unit_price` へ使う＝暴落中の格子適用除外は自動成立・新規コード不要）。ratio は勝者取得SELECTの `engine_enabled` から解決（`menu.js /crash/manual`）。銘柄単位（カテゴリはスコープ指定のみ）。
- **フラグ（menu_items）**：`engine_enabled`（自動変動）／`crash_eligible`（暴落対象）。初期割当：フード・裏メニュー（客側非表示）・時価・ノンアル・ボトル・薄利（藍茜/萌黄）＝off/off ／ 高額グラス（base≥2000：山崎/山崎12年/macallan）＝off/on ／ 通常アルコール＝on/on。**ノンアル品は常に定価**。商品管理（MenuManager）でトグル編集可（保存経路のみ deprecated `crash_enabled` も同値同期）。**2026-08-18: カテゴリ「ショット＆ワイン」全品を off/off（価格変動・暴落の対象外＝常に定価）へ変更（オーナー指定。`deploy/migrations/2026-08-18_shotwine_no_engine_*`・可逆・backup表方式）。**
  - **`engine_enabled` を true→false に切り替えると `current_price` は定価（=`base`）へ固定**される（off銘柄は寄り付き対象外のため切替時に定価へ戻す）。※soft_floor率0.8化により **soft_floor≠base**（soft_floor=base×0.8）。off銘柄は「常に定価」なので **soft_floor ではなく base** を使う（`menu.js` の切替は `pm.snapGrid(base,base)=base`）。暴落中・base再計算時は据え置き。
  - **2026-12-04（重大③）: 上の定価固定が、作成時と保存時に効いていなかったのを修正**。`computeLadder` が `engine_enabled` を見ておらず、変動オフで新規作成した品や、定価を変えずに変動オフへ切り替えた品が、中心（定価×1.1）・帯付きのまま残っていた。現在は `computeLadder(base, cost, { …, engineEnabled })` が false なら min=max=current=base を返し、作成（POST）と保存（PATCH。変動フラグの切替でも再計算）の両方で使う。オフ→オンの切替では「min=max」をロック扱いせず帯を作る。暴落中の切替は帯（min/max/呼値）だけ更新し、現在価格（暴落価格）は触らない（解除時に、オフなら定価、オンなら暴落前の価格の段へ戻る。暴落中にオフ→オンにした品は、暴落前＝定価の段（中心より下）から始まり、次の寄り付きで中心へ戻る）。過去分の修復は `deploy/migrations/2026-12-04_engine_off_fixed_price_{up,down}.sql`（暴落中は中止。実行後は server を再起動して全端末に価格を取り直させる）。本番の影響確認は `deploy/migrations/2026-12-04_critical3_check.sql`（読み取り専用。②③の件数を見る）。
  - **2026-12-04: 商品管理で保存すると現在価格が中心へ戻る問題を修正**。商品管理画面は保存のたびに定価を送るため、PATCH が毎回帯を再計算し、名前や画像だけの変更でも current を中心（n=0）へ戻していた（カテゴリ内の段の合計＝ゼロサムが崩れる）。現在は、価格の前提（定価・変動フラグ・ドリンク区分・時価区分・ロック指定）が変わらない保存では current を中心へ戻さず、今の価格を新しい帯 [min,max] へ収める（`recomputeBands` と同じ扱い）。帯（min/max/呼値）は従来どおり毎回作り直す（レシピ原価の変化を下限へ反映するため）。再表示（無効→有効）の保存は前提の変化として中心へ戻す（寄り付き `doMarketOpen` は有効な品だけが対象なので、品切れで無効にしているあいだに寄り付きを挟んだ品が、前の営業日の段のまま戻らないように。同じ夜に一時的に隠して戻した品も中心から＝修正前と同じ）。
  - **`crash_enabled` は deprecated・読み取り禁止**。6-4以降の暴落対象参照は `crash_eligible` のみ。UI保存時に同値で同期されるだけ（トリガー等はなし）。
  - **`price_locked`（min=max=base の完全固定）は通常運用の概念から除外**（UI非表示）。列とロック判定ロジックは残置し、用途は**障害時の緊急価格固定専用（DB直接操作）**。通常「動かさない」は `engine_enabled=false` を使う。
- **値引き費用（暴落原資）集計**：`Σ max(0, COALESCE(order_items.base_price_at_order, 現行base) − 約定単価) × 数量`（`GET /api/reports/discount-cost`）。約定時 base は `order_items.base_price_at_order` にスナップ（列追加以前は現行base近似）。月次上限＝`system_settings.monthly_discount_cap`（0=無効）、超過で売上管理にアラート。**初期値＝6000円→Phase7R で 25000円へ**（`deploy/migrations/2026-08-16_discount_cap_6000_*`→`2026-08-21_discount_cap_25000_*`・いずれも可逆。深度復元後の9月想定≈8晩×3千円で、6000だと初週で恒常アラート化し計器が死ぬため引上げ）。**Phase7R裁定：値引き基準は旧 `base_price`（約定時スナップ base_price_at_order 優先）で確定・`reports.js` 現行維持**。参考として**純差分 `net_diff = Σ(約定単価 − base) × 数量`（負値可・A1純差分）を同 API（`/discount-cost`）が併記**し、売上管理の値引き費用カードに参考行として表示（値上がりを相殺した実質差）。
- **6-6（同一原酒・提供形態違い＝1指数＋固定差額）はバックログ**（現メニューに該当0）。6-5（フラグの商品管理UI）は当面DB直接変更で代替可。
