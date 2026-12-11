// お客様向けの卓選択画面（/table）が、つながり直したときに最新へ戻るかのテスト（node --test client/src/utils/tableSelectReconnect.test.js）
// 2026-12-10: 予備機へ切り替わったあと（つながり直したあと）も卓の空き・使用中が最新に戻るように、
// 読み込み済みの卓のルームを購読し直し、卓一覧と設定（入口のガードの開店状態）を読み直す。
import test from 'node:test';
import assert from 'node:assert/strict';
import { refreshTableSelect } from './tableSelectReconnect.js';

// GET /api/tables の1件と同じ形
const taru = { id: 1, name: '樽テーブル', table_type: 'table', status: 'available', is_active: true, layout_x: null, layout_y: null, layout_w: null, layout_h: null };
const counter1 = { id: 2, name: 'カウンター1', table_type: 'counter', status: 'occupied', is_active: true, layout_x: null, layout_y: null, layout_w: null, layout_h: null };

// 偽の socket と queryClient。送ったもの・読み直したものを記録する。
// getQueryData は ['tables'] のときだけ読み込み済みの卓を返す（ほかのキーは undefined）
function fakes(cachedTables) {
  const emitted = [];
  const invalidated = [];
  const socket = { emit: (event, payload) => { emitted.push([event, payload]); } };
  const queryClient = {
    getQueryData: (key) => (JSON.stringify(key) === JSON.stringify(['tables']) ? cachedTables : undefined),
    invalidateQueries: (filters) => { invalidated.push(filters); return Promise.resolve(); },
  };
  return { socket, queryClient, emitted, invalidated };
}

test('読み込み済みの卓をすべて購読し直す', () => {
  const f = fakes([taru, counter1]);
  refreshTableSelect(f.socket, f.queryClient);
  assert.deepEqual(f.emitted, [['client:subscribe_table', { tableId: 1 }], ['client:subscribe_table', { tableId: 2 }]]);
});

test('卓一覧と設定を読み直す', () => {
  const f = fakes([taru, counter1]);
  refreshTableSelect(f.socket, f.queryClient);
  assert.deepEqual(f.invalidated, [{ queryKey: ['tables'] }, { queryKey: ['system-settings'] }]);
});

test('卓一覧がまだ無くても読み直す（購読はしない）', () => {
  const f = fakes(undefined);
  refreshTableSelect(f.socket, f.queryClient);
  assert.deepEqual(f.emitted, []);
  assert.deepEqual(f.invalidated, [{ queryKey: ['tables'] }, { queryKey: ['system-settings'] }]);
});
