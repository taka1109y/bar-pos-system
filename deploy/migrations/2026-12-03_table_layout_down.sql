-- 2026-12-03 down: テーブル配置（フロアレイアウト）用の4列を tables から削除。
-- 注意: 保存済みの配置データは失われる（再適用しても未配置に戻る）。
--       旧バージョンのサーバへ戻す際に実行する。新バージョンのサーバはこの列が無いと
--       GET /api/tables が 500 になるため、down 実行後は必ず旧バージョンへ切り替えること
--       （新バージョンを起動すると schema.sql の冪等 ALTER で列が再作成される）。
ALTER TABLE tables DROP COLUMN IF EXISTS layout_x;
ALTER TABLE tables DROP COLUMN IF EXISTS layout_y;
ALTER TABLE tables DROP COLUMN IF EXISTS layout_w;
ALTER TABLE tables DROP COLUMN IF EXISTS layout_h;
