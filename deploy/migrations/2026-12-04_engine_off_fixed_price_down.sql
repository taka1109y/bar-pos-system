-- 2026-12-04 down: 変動オフのドリンクの下限・上限・現在価格を up 実行前の値へ戻し、backup 表を削除する。
-- backup には up 実行直前の min_price / max_price / current_price を退避済み（暴落中の品は退避していない）。
-- 暴落中（有効な品に is_crashed がある）は実行しない（暴落価格を上書きしないため。解除後に流す）。
-- 流し方は up と同じ（psql -v ON_ERROR_STOP=1。このファイル自身でも有効にしている）。
-- 実行後は up と同じく、server を再起動して全端末に価格を取り直させる。
\set ON_ERROR_STOP on

DO $$
BEGIN
  IF EXISTS (SELECT 1 FROM menu_items WHERE is_crashed AND is_active) THEN
    RAISE EXCEPTION '暴落中の商品があるため中止します。暴落の解除後に実行してください';
  END IF;
END $$;

UPDATE menu_items m
SET min_price     = b.min_price,
    max_price     = b.max_price,
    current_price = b.current_price
FROM menu_items_engine_off_fixed_backup b
WHERE m.id = b.id;

DROP TABLE IF EXISTS menu_items_engine_off_fixed_backup;
