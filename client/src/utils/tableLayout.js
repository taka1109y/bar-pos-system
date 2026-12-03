// テーブル配置（フロアレイアウト）の範囲・重なり判定 + 表示用の縮尺計算。
// ※ server/utils/tableLayout.js と同一ロジック（isPlaced / validateLayoutItem / findOverlap / validateLayout）。
//   変更時は両方を更新すること。fitScale / isTiny はクライアント専用。
// 配置はマス目単位（GRID_COLS × GRID_ROWS）。layout_x/layout_y が NULL = 未配置。

export const GRID_COLS = 16;
export const GRID_ROWS = 10;
export const MIN_W = 2;
export const MAX_W = 16;
export const MIN_H = 1;
export const MAX_H = 10;
export const DEFAULT_W = 3;
export const DEFAULT_H = 2;

const isInt = (v) => Number.isInteger(v);

// 配置済みか（x, y が共に整数）
export function isPlaced(item) {
  return isInt(item.layout_x) && isInt(item.layout_y);
}

// 1件の範囲チェック。問題なければ null、あればエラー文言
export function validateLayoutItem(item) {
  const { layout_x: x, layout_y: y, layout_w: w, layout_h: h } = item;
  const xNull = x === null || x === undefined;
  const yNull = y === null || y === undefined;
  if (xNull !== yNull) return 'layout_x と layout_y は両方指定するか両方 null にしてください';
  if (!isInt(w) || w < MIN_W || w > MAX_W) return `layout_w は ${MIN_W}〜${MAX_W} の整数にしてください`;
  if (!isInt(h) || h < MIN_H || h > MAX_H) return `layout_h は ${MIN_H}〜${MAX_H} の整数にしてください`;
  if (xNull) return null; // 未配置はサイズのみ検証
  if (!isInt(x) || x < 0 || !isInt(y) || y < 0) return 'layout_x / layout_y は 0 以上の整数にしてください';
  if (x + w > GRID_COLS) return `右端がグリッド（${GRID_COLS}列）をはみ出しています`;
  if (y + h > GRID_ROWS) return `下端がグリッド（${GRID_ROWS}行）をはみ出しています`;
  return null;
}

// 配置済み同士の矩形交差。最初に見つかった組 [idA, idB] を返す。無ければ null
export function findOverlap(items) {
  const placed = items.filter(isPlaced);
  for (let i = 0; i < placed.length; i++) {
    for (let j = i + 1; j < placed.length; j++) {
      const a = placed[i], b = placed[j];
      const hit = a.layout_x < b.layout_x + b.layout_w && b.layout_x < a.layout_x + a.layout_w
               && a.layout_y < b.layout_y + b.layout_h && b.layout_y < a.layout_y + a.layout_h;
      if (hit) return [a.id, b.id];
    }
  }
  return null;
}

// 全体検証: 各件の範囲 → 重なり
export function validateLayout(items) {
  for (const item of items) {
    const err = validateLayoutItem(item);
    if (err) return { ok: false, error: `「${item.id}」: ${err}` };
  }
  const overlap = findOverlap(items);
  if (overlap) return { ok: false, error: `「${overlap[0]}」と「${overlap[1]}」が重なっています` };
  return { ok: true };
}

// カードの px サイズから文字縮尺を求める（基準 180×120px で等倍、下限 0.55、小数2桁）
export function fitScale(wPx, hPx) {
  const s = Math.min(1, Math.min(wPx / 180, hPx / 120));
  return Math.round(Math.max(0.55, s) * 100) / 100;
}

// 極小カード判定（高さ 1 マス）: バッジ・経過時間を省き、名前＋金額を 1 行で表示する
export function isTiny(layoutH) {
  return layoutH === 1;
}

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

// 描画用: 範囲外の座標・サイズ（DB 直接操作などで入った値）をキャンバス内に収める。
// API 経路はすべて 400 で弾くので通常は恒等変換。レジ画面からテーブルが消えないための保険
export function clampPlacement(item) {
  const w = clamp(item.layout_w, 1, GRID_COLS);
  const h = clamp(item.layout_h, 1, GRID_ROWS);
  return {
    x: clamp(item.layout_x, 0, GRID_COLS - w),
    y: clamp(item.layout_y, 0, GRID_ROWS - h),
    w, h,
  };
}

// 配置編集のドロップ先判定: 'canvas'（キャンバス上）/ 'tray'（未配置トレイ上）/ 'none'（どちらでもない＝元に戻す）
// rect は { left, top, right, bottom }（getBoundingClientRect 互換）。トレイを先に判定する
export function classifyDrop(px, py, canvasRect, trayRect) {
  const within = (r) => r && px >= r.left && px <= r.right && py >= r.top && py <= r.bottom;
  if (within(trayRect)) return 'tray';
  if (within(canvasRect)) return 'canvas';
  return 'none';
}
