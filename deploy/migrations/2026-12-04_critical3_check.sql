-- 2026-12-04 本番の影響確認（読み取り専用・何も変更しない。up/down ではないので順番に流す対象ではない）。
-- 使い方（Pi 上）: docker compose exec -T postgres psql -U bar -d bardb -f - < deploy/migrations/2026-12-04_critical3_check.sql
-- ここで件数が0なら、対応する修復マイグレーション（*_up.sql）は流さなくてよい。
BEGIN READ ONLY;

-- ② 金券で全額払いなのに方法別金額が書き換えられた会計（→ 2026-12-04_giftfull_method_amounts_up.sql の対象）
SELECT '② 書き換えられた金券全額払いの会計' AS check_name, count(*) AS rows,
       COALESCE(sum(total_amount), 0)::int AS total_yen,
       min(closed_at) AS first_closed_at, max(closed_at) AS last_closed_at
  FROM orders
 WHERE status = 'paid' AND total_amount > 0 AND gift_cert_amount = total_amount
   AND cash_amount + card_amount + emoney_amount = total_amount;

-- ② 参考: それ以外で不変条件（cash+card+emoney = total − gift）が崩れている会計（あれば別原因として調べる）
SELECT '② 参考: その他の不変条件くずれ' AS check_name, count(*) AS rows
  FROM orders
 WHERE status = 'paid'
   AND cash_amount + card_amount + emoney_amount <> total_amount - gift_cert_amount
   AND NOT (gift_cert_amount = total_amount AND cash_amount + card_amount + emoney_amount = total_amount);

-- ③ 変動オフなのに定価で固定されていないドリンク（→ 2026-12-04_engine_off_fixed_price_up.sql の対象。
--    ただし is_crashed の行は up の対象外。暴落を片付けたあと（非表示なら再表示→暴落解除）、商品管理でその品を
--    保存し直すと定価で固定される。backup 表が残るので、up を流し直してもその品は拾わない）
SELECT '③ 変動オフで定価固定でない' AS check_name, id, name, is_active, is_crashed,
       base_price::int, current_price::int, min_price::int, max_price::int
  FROM menu_items
 WHERE engine_enabled = FALSE AND is_drink = TRUE AND price_editable = FALSE AND base_price > 0
   AND (min_price <> base_price OR max_price <> base_price OR current_price <> base_price)
 ORDER BY id;

-- ③ 参考: 暴落中のまま残っている商品。有効な品があれば暴落の最中＝③の修復マイグレーションは中止される。
--    非表示で残っている品は解除処理（有効な品のみ）の対象外なので、残っていれば別途調べる
SELECT '③ 参考: 暴落中の商品' AS check_name, id, name, is_active, engine_enabled,
       base_price::int, current_price::int, min_price::int, max_price::int
  FROM menu_items
 WHERE is_crashed
 ORDER BY id;

-- ③ 変動オンなのに下限＝上限（帯が無い）ドリンク。緊急の価格固定（DB 直接操作）と見分けられないので、
--    一覧を見て判断する（修復マイグレーションは作らない。必要なら商品管理でオフ→オンし直す）
SELECT '③ 変動オンで帯なし' AS check_name, id, name, is_active,
       base_price::int, current_price::int, min_price::int, max_price::int
  FROM menu_items
 WHERE engine_enabled = TRUE AND is_drink = TRUE AND price_editable = FALSE AND base_price > 0
   AND min_price = max_price
 ORDER BY id;

-- ③ 参考: 変動オフのドリンクが定価以外で売れた明細（影響額の目安。約定時の定価スナップがある明細のみ）
SELECT '③ 参考: 変動オフ品の定価以外での販売' AS check_name, count(*) AS lines,
       COALESCE(sum((oi.unit_price - oi.base_price_at_order) * oi.quantity), 0)::int AS diff_yen
  FROM order_items oi
  JOIN orders o ON o.id = oi.order_id
  JOIN menu_items m ON m.id = oi.menu_item_id
 WHERE o.status = 'paid' AND o.receipt_type NOT IN ('void', 'black_cancelled')
   AND m.engine_enabled = FALSE AND m.is_drink = TRUE AND m.price_editable = FALSE
   AND oi.base_price_at_order IS NOT NULL AND oi.unit_price > oi.base_price_at_order;

ROLLBACK;
