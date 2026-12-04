-- 2026-12-04 up: 変動オフ（engine_enabled=false）のドリンクを定価で固定し直す（重大③の後始末）。
-- 経緯: server/routes/menu.js の computeLadder が engine_enabled を見ておらず、変動オフで新規作成した品や、
--       商品管理で変動オフへ切り替えた品が、中心価格（定価×1.1）・帯付きのまま残ることがあった（2026-12-04 修正）。
--       仕様は「engine_off・固定・時価は常に定価（min=max=current=base、markup 非適用）」。
-- 対象: engine_enabled=FALSE AND is_drink=TRUE AND price_editable=FALSE AND base_price > 0 AND is_crashed=FALSE
--       AND 下限・上限・現在のどれかが定価と違う（min_price <> base_price OR max_price <> base_price OR current_price <> base_price）。
--       is_active は問わない（非表示の品も、再表示したときに正しい定価で出るように）。
-- 暴落中（有効な品に is_crashed がある）は実行しない（下の DO ブロックで中止する。解除後に流す）。
--       非表示のまま is_crashed が残った品（解除処理の対象外）は、暴落価格を退避・上書きしないよう対象から外す
--       （critical3_check.sql の「暴落中の商品」で一覧できる）。そうした品は、暴落を片付けたあと（再表示→暴落解除）に
--       商品管理で保存し直すと定価で固定される（変動オフの品は保存で定価固定。backup 表が残るので up の流し直しでは拾わない）。
-- 修復値: min_price = max_price = current_price = base_price（price_step_up/down は変えない）。
-- 可逆: 変更前の min/max/current を backup 表へ退避。冪等（CREATE ... IF NOT EXISTS で初回退避を保持。UPDATE も冪等）。
-- 流し方: 本番手順どおり psql -v ON_ERROR_STOP=1 で流す。このファイル自身でも ON_ERROR_STOP を有効にしている
--         （無効だと DO ブロックで中止しても後ろの文が実行されてしまうため）。
-- 実行後: 開いている端末の価格表示（即会計の請求単価）は次の価格配信まで古いままなので、server を再起動する
--         （全端末が再接続して価格を取り直す）か、各端末を再読み込みする。
-- 事前確認（読み取りのみ）:
--   SELECT id, name, is_active, is_crashed, base_price, current_price, min_price, max_price
--     FROM menu_items
--    WHERE engine_enabled = FALSE AND is_drink = TRUE AND price_editable = FALSE AND base_price > 0
--      AND (min_price <> base_price OR max_price <> base_price OR current_price <> base_price)
--    ORDER BY id;
\set ON_ERROR_STOP on

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM menu_items WHERE is_crashed AND is_active) THEN
    RAISE EXCEPTION '暴落中の商品があるため中止します。暴落の解除後に実行してください';
  END IF;
END $$;

CREATE TABLE IF NOT EXISTS menu_items_engine_off_fixed_backup AS
  SELECT id, min_price, max_price, current_price
  FROM menu_items
  WHERE engine_enabled = FALSE AND is_drink = TRUE AND price_editable = FALSE AND base_price > 0
    AND is_crashed = FALSE
    AND (min_price <> base_price OR max_price <> base_price OR current_price <> base_price);

UPDATE menu_items m
SET min_price = m.base_price, max_price = m.base_price, current_price = m.base_price
FROM menu_items_engine_off_fixed_backup b
WHERE m.id = b.id AND m.is_crashed = FALSE;
