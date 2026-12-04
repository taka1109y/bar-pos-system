-- 2026-12-04 down: 変動オフのドリンクの下限・上限・現在価格を up 実行前の値へ戻し、backup 表を削除する。
-- backup には up 実行直前の min_price / max_price / current_price を退避済み。
-- 実行後は up と同じく、server を再起動して全端末に価格を取り直させる。
UPDATE menu_items m
SET min_price     = b.min_price,
    max_price     = b.max_price,
    current_price = b.current_price
FROM menu_items_engine_off_fixed_backup b
WHERE m.id = b.id;

DROP TABLE IF EXISTS menu_items_engine_off_fixed_backup;
