CREATE TABLE IF NOT EXISTS tables (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL,
    table_type TEXT NOT NULL DEFAULT 'table',
    status     TEXT NOT NULL DEFAULT 'available'
);

-- 既存DBへの追加カラムマイグレーション
ALTER TABLE tables ADD COLUMN IF NOT EXISTS table_type TEXT NOT NULL DEFAULT 'table';
-- アーカイブ（ソフト削除）用。売上履歴のあるテーブルは物理削除せず is_active=FALSE で非表示にする
ALTER TABLE tables ADD COLUMN IF NOT EXISTS is_active BOOLEAN NOT NULL DEFAULT TRUE;
-- 店内配置（フロアレイアウト）。layout_x/layout_y が NULL = 未配置。マス目単位（16列×10行）。
-- 手動適用用: deploy/migrations/2026-12-03_table_layout_up.sql（down で4列 DROP・可逆）
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_x INTEGER;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_y INTEGER;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_w INTEGER NOT NULL DEFAULT 3;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_h INTEGER NOT NULL DEFAULT 2;

CREATE TABLE IF NOT EXISTS categories (
    id         SERIAL PRIMARY KEY,
    name       TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS subcategories (
    id          SERIAL PRIMARY KEY,
    category_id INTEGER NOT NULL REFERENCES categories(id) ON DELETE CASCADE,
    name        TEXT NOT NULL,
    sort_order  INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS menu_items (
    id             SERIAL PRIMARY KEY,
    category_id    INTEGER NOT NULL REFERENCES categories(id),
    subcategory_id INTEGER REFERENCES subcategories(id) ON DELETE SET NULL,
    name           TEXT NOT NULL,
    base_price     NUMERIC(10,2) NOT NULL,
    current_price  NUMERIC(10,2) NOT NULL,
    min_price      NUMERIC(10,2) NOT NULL,
    max_price      NUMERIC(10,2) NOT NULL,
    price_step_up   NUMERIC(10,2) NOT NULL DEFAULT 50,
    price_step_down NUMERIC(10,2) NOT NULL DEFAULT 25,
    is_drink       BOOLEAN NOT NULL DEFAULT TRUE,
    is_active      BOOLEAN NOT NULL DEFAULT TRUE
);

-- 既存DBへの追加カラムマイグレーション
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS subcategory_id  INTEGER        REFERENCES subcategories(id) ON DELETE SET NULL;
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS price_step_up   NUMERIC(10,2)  NOT NULL DEFAULT 50;
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS price_step_down NUMERIC(10,2)  NOT NULL DEFAULT 25;

CREATE TABLE IF NOT EXISTS orders (
    id             SERIAL PRIMARY KEY,
    table_id       INTEGER NOT NULL REFERENCES tables(id),
    status         TEXT NOT NULL DEFAULT 'open',
    total_amount   NUMERIC(10,2) NOT NULL DEFAULT 0,
    payment_method TEXT NOT NULL DEFAULT 'cash',
    opened_at      TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    closed_at      TIMESTAMPTZ
);

-- 既存DBへの追加カラムマイグレーション
ALTER TABLE orders ADD COLUMN IF NOT EXISTS payment_method    TEXT          NOT NULL DEFAULT 'cash';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS guest_count       INTEGER       NOT NULL DEFAULT 1;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS discount_amount   NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS tax_rate          NUMERIC(5,4)  NOT NULL DEFAULT 0.10;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS tax_amount        NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS late_night_rate   NUMERIC(5,4)  NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS late_night_amount NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS memo                TEXT;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS gift_cert_amount    NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS gift_cert_no_change BOOLEAN       NOT NULL DEFAULT FALSE;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS charge_per_person   NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS charge_amount       NUMERIC(10,2) NOT NULL DEFAULT 0;

-- 分割会計（複数支払い方法）: 方法ごとの金額。不変条件 cash+card+emoney = total_amount。
-- payment_method は代表値（単一なら方法名、分割なら 'split'）として残す。
-- 2026-12-04 注記: 金券（非現金）を差し引く現在の不変条件は cash+card+emoney = total_amount − gift_cert_amount
-- （上の「= total_amount」は導入時の記述）。釣りありで金券＞総額のときは代表方法の列が負（払い出す釣り）になる。
ALTER TABLE orders ADD COLUMN IF NOT EXISTS cash_amount   NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS card_amount   NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE orders ADD COLUMN IF NOT EXISTS emoney_amount NUMERIC(10,2) NOT NULL DEFAULT 0;

-- 常連客の名前（任意・前後の空白を除いて20文字まで・空なら NULL）。レジ画面で卓を開くとき（人数選択）に入力し、
-- 卓カードと伝票画面のヘッダに出す。名前は伝票ごと（テーブル変更では伝票ごと移り、テーブル合算では「合算先・合算元」とつなぐ）。
-- 会計後も行に残る（画面には出さない）。可逆: deploy/migrations/2026-12-04_order_customer_name_down.sql
ALTER TABLE orders ADD COLUMN IF NOT EXISTS customer_name TEXT;

-- 既存の会計済みオーダーを方法別金額へバックフィル（冪等: 3カラムが全て0のときのみ実行）。
-- バックフィル後は非0になり再実行されない。新規オーダーは payments.js が直接3カラムを埋める。
UPDATE orders
SET cash_amount   = CASE WHEN payment_method = 'cash'   THEN total_amount ELSE 0 END,
    card_amount   = CASE WHEN payment_method = 'card'   THEN total_amount ELSE 0 END,
    emoney_amount = CASE WHEN payment_method = 'emoney' THEN total_amount ELSE 0 END
WHERE status = 'paid' AND total_amount > 0
  -- 2026-12-04（重大②）: 金券で全額払いの会計（金券＝総額）は3カラムとも0が正しい値（金券は非現金。
  -- 不変条件は cash+card+emoney = total_amount − gift_cert_amount）。この文はサーバ起動のたびに流れるので、
  -- 除外しないと起動のたびに総額で上書きされ、方法別の集計とレジクローズの現金在高が金券の分だけずれる
  AND gift_cert_amount < total_amount
  AND cash_amount = 0 AND card_amount = 0 AND emoney_amount = 0;

CREATE TABLE IF NOT EXISTS order_items (
    id           SERIAL PRIMARY KEY,
    order_id     INTEGER NOT NULL REFERENCES orders(id),
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
    quantity     INTEGER NOT NULL DEFAULT 1,
    unit_price   NUMERIC(10,2) NOT NULL,
    item_name    TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'pending',
    created_at   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 既存DBへの追加カラムマイグレーション
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS status TEXT NOT NULL DEFAULT 'pending';
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS created_at TIMESTAMPTZ NOT NULL DEFAULT NOW();

CREATE TABLE IF NOT EXISTS pricing_events (
    id           SERIAL PRIMARY KEY,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
    quantity     INTEGER NOT NULL,
    event_time   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS price_history (
    id           SERIAL PRIMARY KEY,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
    price        NUMERIC(10,2) NOT NULL,
    recorded_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

-- 価格変動イベントの永続ログ（計装フェーズ1-1）。current_price が変わる全経路で記録する。
-- price_history と違い剪定しない。event_type: tick/crash/crash_reset/base_edit（将来 crash_manual）。
-- 掲示価格スナップショット(1-3)も兼ねる: 「時刻Tに客が見た価格」= 商品ごと event_time<=T の最新 price_after。
CREATE TABLE IF NOT EXISTS price_events (
    id           BIGSERIAL PRIMARY KEY,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
    price_before NUMERIC(10,2),
    price_after  NUMERIC(10,2) NOT NULL,
    event_type   TEXT NOT NULL,
    trigger      TEXT,
    event_time   TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_price_events_item_time ON price_events (menu_item_id, event_time);

-- base_price（基準価格）変更履歴（計装フェーズ1-2）。任意過去時点の base を復元でき、A1分析の近似問題を解消する。
-- operator は認証が無いため NULL（将来認証導入時に記録）。
CREATE TABLE IF NOT EXISTS base_price_history (
    id           BIGSERIAL PRIMARY KEY,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id),
    price_before NUMERIC(10,2),
    price_after  NUMERIC(10,2) NOT NULL,
    changed_at   TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    operator     TEXT
);
CREATE INDEX IF NOT EXISTS idx_base_price_history_item_time ON base_price_history (menu_item_id, changed_at);

CREATE TABLE IF NOT EXISTS system_settings (
  key   TEXT PRIMARY KEY,
  value TEXT NOT NULL
);
INSERT INTO system_settings (key, value) VALUES ('tax_rate',          '0.10') ON CONFLICT DO NOTHING;
INSERT INTO system_settings (key, value) VALUES ('late_night_rate',   '0.10') ON CONFLICT DO NOTHING;
INSERT INTO system_settings (key, value) VALUES ('late_night_start',  '22')   ON CONFLICT DO NOTHING;
INSERT INTO system_settings (key, value) VALUES ('late_night_end',    '29')   ON CONFLICT DO NOTHING;

-- 株価暴落機能
ALTER TABLE categories   ADD COLUMN IF NOT EXISTS crash_pct     NUMERIC(5,2)  NOT NULL DEFAULT 0;
ALTER TABLE subcategories ADD COLUMN IF NOT EXISTS crash_pct    NUMERIC(5,2)  NOT NULL DEFAULT 0;
-- 価格競合(株価変動)のスコープ: TRUE でカテゴリ全体（配下の全ドリンクが1グループで競合）、FALSE(既定)はサブカテゴリ内
ALTER TABLE categories   ADD COLUMN IF NOT EXISTS competition_category_wide BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE menu_items   ADD COLUMN IF NOT EXISTS crash_enabled  BOOLEAN       NOT NULL DEFAULT FALSE;
ALTER TABLE menu_items   ADD COLUMN IF NOT EXISTS is_crashed     BOOLEAN       NOT NULL DEFAULT FALSE;

-- 商品画像URL
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS image_url TEXT;

-- 消費税軽減税率対応
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS tax_category TEXT NOT NULL DEFAULT 'standard';
INSERT INTO system_settings (key, value) VALUES ('reduced_tax_rate',     '0.08')     ON CONFLICT DO NOTHING;
INSERT INTO system_settings (key, value) VALUES ('default_tax_category', 'standard') ON CONFLICT DO NOTHING;

-- 従業員専用商品
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS is_staff_only BOOLEAN NOT NULL DEFAULT FALSE;

-- 価格変更可（時価）: 注文時にスタッフが価格・商品名を上書きできる商品フラグ
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS price_editable BOOLEAN NOT NULL DEFAULT FALSE;

-- 従業員専用カテゴリ
ALTER TABLE categories ADD COLUMN IF NOT EXISTS is_staff_only BOOLEAN NOT NULL DEFAULT FALSE;

CREATE INDEX IF NOT EXISTS idx_pricing_events_item_time ON pricing_events(menu_item_id, event_time);
CREATE INDEX IF NOT EXISTS idx_price_history_item_time  ON price_history(menu_item_id, recorded_at);
CREATE INDEX IF NOT EXISTS idx_order_items_order        ON order_items(order_id);
CREATE INDEX IF NOT EXISTS idx_orders_table_status      ON orders(table_id, status);

-- 赤伝票・黒伝票対応
-- receipt_type: 'normal' | 'black_cancelled' | 'void' | 'red'
ALTER TABLE orders ADD COLUMN IF NOT EXISTS receipt_type      TEXT    NOT NULL DEFAULT 'normal';
ALTER TABLE orders ADD COLUMN IF NOT EXISTS original_order_id INTEGER REFERENCES orders(id);
CREATE INDEX IF NOT EXISTS idx_orders_receipt_type      ON orders(receipt_type);
CREATE INDEX IF NOT EXISTS idx_orders_original_order_id ON orders(original_order_id);

DROP TABLE IF EXISTS register_sessions;

-- 原価管理（cost_priceはレシピから自動計算）
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS cost_price NUMERIC(10,2) NOT NULL DEFAULT 0;
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS recipe_notes TEXT;

-- 既存在庫テーブル削除（材料ベースに移行）
DROP TABLE IF EXISTS inventory_logs;
DROP TABLE IF EXISTS inventory;

-- 材料マスター（ウイスキー角、炭酸水など）
CREATE TABLE IF NOT EXISTS ingredients (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL,
    purchase_unit TEXT NOT NULL DEFAULT '本',
    purchase_quantity NUMERIC(10,3) NOT NULL DEFAULT 1,
    quantity_unit TEXT NOT NULL DEFAULT 'ml',
    cost_per_purchase_unit NUMERIC(10,2) NOT NULL DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);

-- レシピ（商品と材料の対応）
CREATE TABLE IF NOT EXISTS recipes (
    id SERIAL PRIMARY KEY,
    menu_item_id INTEGER NOT NULL REFERENCES menu_items(id) ON DELETE CASCADE,
    ingredient_id INTEGER NOT NULL REFERENCES ingredients(id) ON DELETE CASCADE,
    usage_quantity NUMERIC(10,3) NOT NULL,
    UNIQUE(menu_item_id, ingredient_id)
);

-- 材料在庫
CREATE TABLE IF NOT EXISTS ingredient_stock (
    id SERIAL PRIMARY KEY,
    ingredient_id INTEGER NOT NULL REFERENCES ingredients(id) ON DELETE CASCADE,
    quantity_current NUMERIC(10,3) NOT NULL DEFAULT 0,
    last_updated TIMESTAMPTZ DEFAULT NOW(),
    UNIQUE(ingredient_id)
);

-- 材料在庫異動ログ
CREATE TABLE IF NOT EXISTS ingredient_stock_logs (
    id SERIAL PRIMARY KEY,
    ingredient_id INTEGER NOT NULL REFERENCES ingredients(id),
    quantity_before NUMERIC(10,3),
    quantity_after NUMERIC(10,3),
    quantity_change NUMERIC(10,3) NOT NULL,
    reason TEXT NOT NULL,
    related_order_id INTEGER REFERENCES orders(id),
    note TEXT,
    log_date TIMESTAMPTZ DEFAULT NOW()
);

CREATE INDEX IF NOT EXISTS idx_ingredient_stock_logs_ingredient ON ingredient_stock_logs(ingredient_id);
CREATE INDEX IF NOT EXISTS idx_ingredient_stock_logs_log_date ON ingredient_stock_logs(log_date);
CREATE INDEX IF NOT EXISTS idx_recipes_menu_item ON recipes(menu_item_id);
CREATE INDEX IF NOT EXISTS idx_recipes_ingredient ON recipes(ingredient_id);

-- 材料カテゴリ（ベース酒・割材・ジュース等。材料マスターの分類軸／2026-08-17追加）
-- レシピ作成時の材料検索・絞り込み用。category_id はラベルのみで原価/在庫ロジックには非関与。
CREATE TABLE IF NOT EXISTS ingredient_categories (
    id SERIAL PRIMARY KEY,
    name TEXT NOT NULL UNIQUE,
    sort_order INTEGER NOT NULL DEFAULT 0,
    is_active BOOLEAN DEFAULT TRUE,
    created_at TIMESTAMPTZ DEFAULT NOW()
);
ALTER TABLE ingredients ADD COLUMN IF NOT EXISTS category_id INTEGER REFERENCES ingredient_categories(id) ON DELETE SET NULL;
CREATE INDEX IF NOT EXISTS idx_ingredients_category ON ingredients(category_id);
-- 初期カテゴリ7分類（既存があればスキップ）
INSERT INTO ingredient_categories (name, sort_order) VALUES
    ('ベース酒', 1),
    ('ビール', 2),
    ('リキュール・シロップ', 3),
    ('割材', 4),
    ('ジュース', 5),
    ('ガーニッシュ', 6),
    ('フード材料', 7)
ON CONFLICT (name) DO NOTHING;
CREATE INDEX IF NOT EXISTS idx_menu_items_category ON menu_items(category_id);

-- 商品の並び順（カテゴリ／サブカテゴリ内でのドラッグ&ドロップ用）
ALTER TABLE menu_items ADD COLUMN IF NOT EXISTS sort_order INTEGER NOT NULL DEFAULT 0;
CREATE INDEX IF NOT EXISTS idx_menu_items_sort ON menu_items(category_id, subcategory_id, sort_order);

-- 注文時の質問（ソースの種類・割り方など）: question_textが未設定の商品は質問なし
ALTER TABLE menu_items  ADD COLUMN IF NOT EXISTS question_text TEXT;
ALTER TABLE menu_items  ADD COLUMN IF NOT EXISTS question_choices JSONB;
-- 選択肢を複数選べる商品（TRUE で複数選択→1明細に併記・価格差合算）
ALTER TABLE menu_items  ADD COLUMN IF NOT EXISTS question_allow_multiple BOOLEAN NOT NULL DEFAULT FALSE;
-- 同じ選択肢を個数指定できる商品（TRUE で数量指定→1明細に "A×2, B×1" 併記・価格差×個数合算。複数選択より優先）
ALTER TABLE menu_items  ADD COLUMN IF NOT EXISTS question_allow_quantity BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS selected_option TEXT;
-- Phase6-7: 約定時点の base_price スナップ(値引き費用集計用)。列追加以前の注文はNULL→現行base参照で近似
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS base_price_at_order NUMERIC(10,2);
-- Hardening: 冪等キー(タイムアウト自動リトライによる二重会計/二重明細の防止)
ALTER TABLE orders      ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
ALTER TABLE order_items ADD COLUMN IF NOT EXISTS idempotency_key TEXT;
CREATE UNIQUE INDEX IF NOT EXISTS uq_order_items_order_idem
  ON order_items (order_id, idempotency_key) WHERE idempotency_key IS NOT NULL;

-- question_choices を文字列配列からオブジェクト配列 {label, priceDelta} へ移行（選択肢ごとの追加料金対応）
-- 冪等: 既にオブジェクト配列（priceDelta設定済み）の行は jsonb_typeof が'object'になるためスキップされる
UPDATE menu_items
SET question_choices = (
  SELECT jsonb_agg(jsonb_build_object('label', elem, 'priceDelta', 0))
  FROM jsonb_array_elements_text(question_choices) AS elem
)
WHERE question_choices IS NOT NULL
  AND jsonb_typeof(question_choices) = 'array'
  AND jsonb_array_length(question_choices) > 0
  AND jsonb_typeof(question_choices -> 0) = 'string';

-- テーブルごとにオープン注文は1件のみ（二重オープン防止）。
-- 赤伝票は会計書類であって席を使わないため対象外にする（GET /api/orders/open も同条件で除外）。
-- 含めると、会計後に再着席された卓の伝票を訂正できず UNIQUE 制約違反で 500 になる。
-- 注意: 既存データにテーブルごとの複数オープン注文があると本文の適用に失敗する
-- 注意: CREATE UNIQUE INDEX IF NOT EXISTS は同名の索引が既にあると述語が違っても
--       スキップするため、述語を変えるときは DROP してから作り直す必要がある
DROP INDEX IF EXISTS idx_orders_one_open_per_table;
CREATE UNIQUE INDEX IF NOT EXISTS idx_orders_one_open_per_table ON orders(table_id)
  WHERE status = 'open' AND (receipt_type = 'normal' OR receipt_type IS NULL);

-- アーカイブ機能（古い会計済みデータの削除）が外部キー制約で失敗しないよう、
-- 監査証跡テーブルからの参照は削除時にNULLへ（参照先の注文が消えても証跡行自体は残す）
ALTER TABLE ingredient_stock_logs DROP CONSTRAINT IF EXISTS ingredient_stock_logs_related_order_id_fkey;
ALTER TABLE ingredient_stock_logs ADD CONSTRAINT ingredient_stock_logs_related_order_id_fkey
  FOREIGN KEY (related_order_id) REFERENCES orders(id) ON DELETE SET NULL NOT VALID;
ALTER TABLE ingredient_stock_logs VALIDATE CONSTRAINT ingredient_stock_logs_related_order_id_fkey;

ALTER TABLE orders DROP CONSTRAINT IF EXISTS orders_original_order_id_fkey;
ALTER TABLE orders ADD CONSTRAINT orders_original_order_id_fkey
  FOREIGN KEY (original_order_id) REFERENCES orders(id) ON DELETE SET NULL NOT VALID;
ALTER TABLE orders VALIDATE CONSTRAINT orders_original_order_id_fkey;
