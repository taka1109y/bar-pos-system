# server/ の詳しい説明

> ルートの `CLAUDE.md` の「Architecture > Server」節を 2026-12-04 に文面そのままで移したもの（server/ のファイルを読んだときだけ読み込まれる）。全体の決まり（Important Constraints・恒久ルール・価格エンジンの凍結パラメータ）はルートの `CLAUDE.md` にある。

### Server (`server/`)

**Entry point**: `index.js` — registers middleware, mounts route modules, sets up Socket.io event handlers, then runs `initDb() → seed() → seedSubcategories() → ensureImmediateTable() → startPricingEngine()`.

**Route modules** (`server/routes/`):
- `tables.js` — CRUD; accepts `table_type` ('table'|'counter'|'immediate'); `GET /immediate` returns the immediate-checkout table; DELETE blocks if open orders exist (409)
- `menu.js` — CRUD with soft delete (`is_active=false`); always returns `::float` casts for numeric fields; supports subcategories; crash/reset endpoints for forced price drops. `GET /` accepts `?staff=true` to include `is_staff_only` items (default: excluded). Fields: `image_url` (filename, not URL), `tax_category` ('standard'|'reduced'), `is_staff_only`
  - 2026-12-04: 作成（`POST /`）・保存（`PATCH /:id`）のあとに `broadcastPricesSync()`（`prices:sync`）で全端末へ最新価格を配信する（ボード・卓・レジの価格ストア＝即会計の請求単価を古くしないため。配信に失敗しても保存は成功扱いでログのみ）
- `orders.js` — Order lifecycle + item add/update/delete; every item mutation runs `recalcTotal()` in a transaction; `GET /open` returns all open orders with charge fields; `POST /` accepts `guest_count`, reads charge settings from `system_settings`, writes `charge_per_person` and `charge_amount` to the order at creation time (`resolveCharge()`/`loadChargeSettings()`). `PATCH /:id/guest-count` updates the guest count and recalculates `charge_amount` (row-locked `FOR UPDATE`, immediate table forced to 0). It keeps the seating-time `charge_per_person` fixed and only recomputes `charge_amount = charge_per_person × new_count` — it does NOT re-resolve the time slot at the current time, so correcting the count after crossing a slot boundary won't change the per-person rate
  - 常連客の名前（2026-12-05）: `POST /` は任意の `customer_name` を受け取る（前後の空白〔全角も〕を除いて20文字まで・空なら NULL・21文字以上や文字列以外は 400。整え方は `utils/customerName.js` の `normalizeCustomerName`）。`PATCH /:id/customer-name`（body `{ customer_name }`。null・空文字で消す）は開いている通常の伝票だけを直す（会計済み・取消し・数字でない id・INTEGER の範囲外は 404）。合算（`POST /:id/merge`）は `mergeCustomerNames`: 合算先の名前を基本に、空なら合算元、両方あれば「合算先・合算元」（同じなら1つ・20文字で切る）。テーブル変更は伝票ごと移るので変更なし。会計後も伝票の行に残る（画面には出さない）。`order:updated` に `customerName` を入れるのは名前が変わる配信（名前の変更・合算）だけ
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
  - `orders.customer_name` — 常連客の名前（TEXT・NULL 可。2026-12-05 追加。`schema.sql` の冪等 `ADD COLUMN IF NOT EXISTS` と `deploy/migrations/2026-12-04_order_customer_name_{up,down}.sql`。down は列を消すので名前は失われる）
- `order_items` — id, order_id, menu_item_id, quantity, unit_price, item_name, status, created_at
- `pricing_events` — demand tracking, pruned after 10 min
- `price_history` — last 60 records per item (sparkline data)
- `system_settings` — key-value table (tax_rate, late_night_rate, late_night_start, late_night_end, charge_enabled, charge_time_slots, reduced_tax_rate, default_tax_category, register_open, register_open_cash, register_opened_at)
