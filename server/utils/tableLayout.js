// テーブル配置（フロアレイアウト）の範囲・重なり判定。
// ※ client/src/utils/tableLayout.js と同一ロジック。変更時は両方を更新すること。
// 配置はマス目単位（GRID_COLS × GRID_ROWS）。layout_x/layout_y が NULL = 未配置。

const GRID_COLS = 16;
const GRID_ROWS = 10;
const MIN_W = 2;
const MAX_W = 16;
const MIN_H = 1;
const MAX_H = 10;
const DEFAULT_W = 3;
const DEFAULT_H = 2;

const isInt = (v) => Number.isInteger(v);

// 配置済みか（x, y が共に整数）
function isPlaced(item) {
  return isInt(item.layout_x) && isInt(item.layout_y);
}

// 1件の範囲チェック。問題なければ null、あればエラー文言
function validateLayoutItem(item) {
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
function findOverlap(items) {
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
function validateLayout(items) {
  for (const item of items) {
    const err = validateLayoutItem(item);
    if (err) return { ok: false, error: `「${item.id}」: ${err}` };
  }
  const overlap = findOverlap(items);
  if (overlap) return { ok: false, error: `「${overlap[0]}」と「${overlap[1]}」が重なっています` };
  return { ok: true };
}

module.exports = {
  GRID_COLS, GRID_ROWS, MIN_W, MAX_W, MIN_H, MAX_H, DEFAULT_W, DEFAULT_H,
  isPlaced, validateLayoutItem, findOverlap, validateLayout,
};
