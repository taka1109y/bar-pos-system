// 即会計でカートへ入れる単価（livePriceOf）のテスト（node --test client/src/utils/livePrice.test.js）
// 単価＝商品カードに表示している価格（MenuGrid の StaffMenuItem と同じ取り方）であること。
import test from 'node:test';
import assert from 'node:assert/strict';
import { livePriceOf } from './livePrice.js';

// 商品データ（レジ画面を開いたときに読み込んだ値。価格が動いても更新されない）
const beer = { id: 7, name: 'ビール', current_price: 750, base_price: 680 };

test('価格ストアに最新価格があれば、商品データの古い価格ではなくそれを使う（暴落・シーソーの後）', () => {
  assert.equal(livePriceOf({ 7: { id: 7, current_price: 380 } }, beer), 380);
});

test('価格ストアに無い商品（フード・裏メニュー）は商品データの現在価格を使う', () => {
  assert.equal(livePriceOf({ 8: { id: 8, current_price: 999 } }, beer), 750);
  assert.equal(livePriceOf({}, beer), 750);
});

test('ストアに行はあっても価格が無ければ商品データの現在価格を使う', () => {
  assert.equal(livePriceOf({ 7: { id: 7, current_price: null } }, beer), 750);
});

test('現在価格が無ければ定価、どちらも無ければ0（従来と同じ）', () => {
  assert.equal(livePriceOf({}, { id: 9, base_price: 500 }), 500);
  assert.equal(livePriceOf({}, { id: 9 }), 0);
});

test('端数は四捨五入して整数の円にする', () => {
  assert.equal(livePriceOf({ 7: { id: 7, current_price: 612.5 } }, beer), 613);
});

test('商品が見つからない・ストアが空でも落ちずに0', () => {
  assert.equal(livePriceOf({ 7: { id: 7, current_price: 380 } }, undefined), 0);
  assert.equal(livePriceOf(undefined, undefined), 0);
});
