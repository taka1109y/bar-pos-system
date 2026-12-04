// computeLadder（商品の帯＝下限・上限・現在価格の計算）のテスト（node --test server/routes/menu.ladder.test.js）
// 期待値は手計算（動く範囲＝既定の±10段）:
//   定価680  → 中心 round(680×1.1=748, 10円)=750、1段 max(10, floor(750×0.02/10)×10)=10円 → 650〜850
//   定価2500 → 中心 round(2500×1.1=2750, 50円)=2750、1段 floor(2750×0.02/10)×10=50円 → 2250〜3250
const test = require('node:test');
const assert = require('node:assert/strict');
const { computeLadder } = require('./menu');

const drink = { locked: false, isDrink: true, priceEditable: false };

test('変動オフのドリンクは定価で固定する（下限=上限=現在=定価。×1.1 しない）', () => {
  const L = computeLadder(680, 0, { ...drink, engineEnabled: false });
  assert.deepEqual([L.min, L.max, L.current], [680, 680, 680]);
});

test('変動オフの高額グラスも定価で固定する', () => {
  const L = computeLadder(2500, 0, { ...drink, engineEnabled: false });
  assert.deepEqual([L.min, L.max, L.current], [2500, 2500, 2500]);
});

test('変動オンのドリンクは中心（定価×1.1）から±10段の帯（従来どおり）', () => {
  const L = computeLadder(680, 0, { ...drink, engineEnabled: true });
  assert.deepEqual([L.min, L.max, L.current, L.step], [650, 850, 750, 10]);
});

test('変動フラグを渡さない呼び出しは変動オン扱い（従来の呼び出しと同じ結果）', () => {
  const L = computeLadder(2500, 0, drink);
  assert.deepEqual([L.min, L.max, L.current, L.step], [2250, 3250, 2750, 50]);
});
