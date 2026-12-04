-- 2026-12-04 up: 金券で全額払いの会計の方法別金額を正しい値（3カラムとも0）へ戻す（重大②の後始末）。
-- 経緯: server/db/schema.sql の分割会計バックフィル（サーバ起動のたびに実行）が、金券で全額払いの会計
--       （金券＝総額。方法別3カラムとも0が正しい）に総額を入れていた。不変条件
--       cash+card+emoney = total_amount − gift_cert_amount が崩れ、方法別の集計とレジクローズの現金在高が
--       金券の分だけずれる。schema.sql 側は 2026-12-04 に除外条件（gift_cert_amount < total_amount）を追加済み。
-- 順序: 必ず「修正版のデプロイ（schema.sql 修正込み）→ 本ファイル」の順。逆にするとデプロイ時の再起動で再び書き換わる。
--       修正前のコードへロールバックした場合も、起動のたびに再び書き換わる（down を流さなくても同じ状態になる）。
-- 対象: status='paid' AND total_amount>0 AND gift_cert_amount = total_amount
--       AND cash_amount + card_amount + emoney_amount = total_amount
--       （書き換えの痕跡。正しい会計では金券＝総額なら3カラムとも0なので、合計＝総額にはならない。
--        会計処理は金券を「釣りなし＝総額で頭打ち」で保存し、釣りありで金券>総額のときは方法列が負になる）。
--       void（取消し証跡）・black_cancelled（取消し済みの元伝票）も、元伝票の値を写しているので同じ条件で対象。
-- 修復値: 会計処理（paymentCore）と同じ式＝代表方法のカラム = total − gift = 0、他も0 → 3カラムとも0。
-- 可逆: 変更前の3カラムを backup 表へ退避。冪等（CREATE ... IF NOT EXISTS で初回退避を保持。UPDATE も冪等）。
-- 事前確認（読み取りのみ。closed_at も見て、分割会計導入前の古い会計が混ざっていないか確かめる）:
--   SELECT id, closed_at, receipt_type, payment_method, total_amount, gift_cert_amount,
--          cash_amount, card_amount, emoney_amount
--     FROM orders
--    WHERE status = 'paid' AND total_amount > 0 AND gift_cert_amount = total_amount
--      AND cash_amount + card_amount + emoney_amount = total_amount
--    ORDER BY id;
-- 流し方: 本番手順どおり psql -v ON_ERROR_STOP=1 で流す（このファイル自身でも有効にしている）。
\set ON_ERROR_STOP on

CREATE TABLE IF NOT EXISTS orders_giftfull_method_backup AS
  SELECT id, cash_amount, card_amount, emoney_amount
  FROM orders
  WHERE status = 'paid' AND total_amount > 0 AND gift_cert_amount = total_amount
    AND cash_amount + card_amount + emoney_amount = total_amount;

UPDATE orders o
SET cash_amount = 0, card_amount = 0, emoney_amount = 0
FROM orders_giftfull_method_backup b
WHERE o.id = b.id;
