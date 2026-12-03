-- 2026-12-03 up: テーブル配置（フロアレイアウト）用の4列を tables に追加。
-- 目的: レジ画面のテーブル一覧を、カウンターから見た実際の店内配置どおりに描くため。
--       layout_x/layout_y = 左上のマス（0始まり・NULL=未配置）、layout_w/layout_h = マス数（既定 3×2）。
--       グリッドは 16列×10行。配置はテーブル管理画面から PUT /api/tables/layout で一括保存する。
-- 影響: 既存行はすべて未配置（layout_x/y NULL）のまま＝適用直後のレジ画面は従来グリッドで変化なし。
-- 可逆: 2026-12-03_table_layout_down.sql で4列を DROP。冪等（ADD COLUMN IF NOT EXISTS）。
--       server/db/schema.sql にも同じ ALTER があり、サーバ起動時にも自動適用される。
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_x INTEGER;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_y INTEGER;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_w INTEGER NOT NULL DEFAULT 3;
ALTER TABLE tables ADD COLUMN IF NOT EXISTS layout_h INTEGER NOT NULL DEFAULT 2;
