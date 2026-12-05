-- 2026-12-04 down: 常連客の名前の列 customer_name を orders から削除。
-- 注意: 入力済みの名前は失われる（再適用しても名前なしに戻る）。
--       旧バージョンのサーバへ戻す際に、先にコードを戻してから実行する。新バージョンのサーバはこの列が無いと
--       伝票の取得・作成が 500 になるため、down 実行後は必ず旧バージョンへ切り替えること
--       （新バージョンを起動すると schema.sql の冪等 ALTER で列が再作成される）。
ALTER TABLE orders DROP COLUMN IF EXISTS customer_name;
