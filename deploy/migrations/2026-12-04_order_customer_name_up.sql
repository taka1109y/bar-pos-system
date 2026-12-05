-- 2026-12-04 up: 常連客の名前の列 customer_name を orders に追加。
-- 目的: レジ画面で卓を開くとき（人数選択）に常連客の名前を入力し、卓カードと伝票画面のヘッダに出すため。
--       名前は伝票ごと（任意・前後の空白を除いて20文字まで・空なら NULL）。会計後も行に残る（画面には出さない）。
-- 影響: 既存の伝票はすべて名前なし（NULL）のまま＝適用直後のレジ画面は変化なし。
-- 可逆: 2026-12-04_order_customer_name_down.sql で列を DROP。冪等（ADD COLUMN IF NOT EXISTS）。
--       server/db/schema.sql にも同じ ALTER があり、サーバ起動時にも自動適用される。
ALTER TABLE orders ADD COLUMN IF NOT EXISTS customer_name TEXT;
