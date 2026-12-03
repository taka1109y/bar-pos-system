// テーブル配置ロジック(クライアント版)のテスト（node --test client/src/utils/tableLayout.test.js）
import test from 'node:test';
import assert from 'node:assert/strict';
import * as L from './tableLayout.js';

test('未配置(x,y null)は valid', () => {
  assert.equal(L.validateLayoutItem({ id: 1, layout_x: null, layout_y: null, layout_w: 3, layout_h: 2 }), null);
  assert.equal(L.isPlaced({ layout_x: null, layout_y: null }), false);
});

test('x だけ null は invalid', () => {
  assert.match(L.validateLayoutItem({ id: 1, layout_x: null, layout_y: 0, layout_w: 3, layout_h: 2 }), /layout_x/);
});

test('幅1・高さ0・幅17 は invalid', () => {
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 0, layout_y: 0, layout_w: 1, layout_h: 2 }), null);
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 0, layout_y: 0, layout_w: 3, layout_h: 0 }), null);
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 0, layout_y: 0, layout_w: 17, layout_h: 2 }), null);
});

test('x=15,w=3 は右端をはみ出すので invalid、x=13,w=3 は valid', () => {
  assert.notEqual(L.validateLayoutItem({ id: 1, layout_x: 15, layout_y: 0, layout_w: 3, layout_h: 2 }), null);
  assert.equal(L.validateLayoutItem({ id: 1, layout_x: 13, layout_y: 8, layout_w: 3, layout_h: 2 }), null);
});

test('重なり検出: 隣接は OK、1マスでも交差は NG、未配置は無視', () => {
  const a = { id: 1, layout_x: 0, layout_y: 0, layout_w: 3, layout_h: 2 };
  const b = { id: 2, layout_x: 3, layout_y: 0, layout_w: 3, layout_h: 2 };
  const c = { id: 3, layout_x: 2, layout_y: 1, layout_w: 2, layout_h: 2 };
  const u = { id: 4, layout_x: null, layout_y: null, layout_w: 3, layout_h: 2 };
  assert.equal(L.findOverlap([a, b, u]), null);
  assert.deepEqual(L.findOverlap([a, b, c]), [1, 3]);
  assert.deepEqual(L.validateLayout([a, c]), { ok: false, error: '「1」と「3」が重なっています' });
  assert.deepEqual(L.validateLayout([a, b, u]), { ok: true });
});

test('fitScale: 180x120 以上は 1、小さいと比例、下限 0.55', () => {
  assert.equal(L.fitScale(180, 120), 1);
  assert.equal(L.fitScale(360, 240), 1);
  assert.equal(L.fitScale(120, 120), 0.67);
  assert.equal(L.fitScale(40, 30), 0.55);
});

test('isTiny は高さ1マスのみ', () => {
  assert.equal(L.isTiny(1), true);
  assert.equal(L.isTiny(2), false);
});

test('clampPlacement: 範囲外座標はキャンバス内に収める（DB 直接操作で入った値の描画用）', () => {
  assert.deepEqual(L.clampPlacement({ layout_x: 15, layout_y: 0, layout_w: 3, layout_h: 2 }), { x: 13, y: 0, w: 3, h: 2 });
  assert.deepEqual(L.clampPlacement({ layout_x: 20, layout_y: 12, layout_w: 3, layout_h: 2 }), { x: 13, y: 8, w: 3, h: 2 });
  assert.deepEqual(L.clampPlacement({ layout_x: -2, layout_y: 0, layout_w: 30, layout_h: 2 }), { x: 0, y: 0, w: 16, h: 2 });
  assert.deepEqual(L.clampPlacement({ layout_x: 4, layout_y: 0, layout_w: 3, layout_h: 2 }), { x: 4, y: 0, w: 3, h: 2 });
});

test('classifyDrop: トレイ上なら tray、キャンバス上なら canvas、どちらでもなければ none', () => {
  const canvas = { left: 100, top: 300, right: 900, bottom: 800 };
  const tray   = { left: 100, top: 100, right: 900, bottom: 250 };
  assert.equal(L.classifyDrop(500, 500, canvas, tray), 'canvas');
  assert.equal(L.classifyDrop(500, 150, canvas, tray), 'tray');
  assert.equal(L.classifyDrop(905, 500, canvas, tray), 'none');   // キャンバス右端を数px はみ出した
  assert.equal(L.classifyDrop(500, 270, canvas, tray), 'none');   // トレイとキャンバスの隙間
});
