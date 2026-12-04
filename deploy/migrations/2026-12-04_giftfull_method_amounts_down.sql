-- 2026-12-04 down: 金券で全額払いの会計の方法別金額を up 実行前の値へ戻し、backup 表を削除する。
-- backup には up 実行直前の cash_amount / card_amount / emoney_amount を退避済み。
-- 注意: 戻した値は「起動時バックフィルで書き換えられた状態」（不変条件が崩れた状態）。
-- 流し方は up と同じ（psql -v ON_ERROR_STOP=1。このファイル自身でも有効にしている）。
\set ON_ERROR_STOP on

UPDATE orders o
SET cash_amount   = b.cash_amount,
    card_amount   = b.card_amount,
    emoney_amount = b.emoney_amount
FROM orders_giftfull_method_backup b
WHERE o.id = b.id;

DROP TABLE IF EXISTS orders_giftfull_method_backup;
