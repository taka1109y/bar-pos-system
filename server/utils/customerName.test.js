// 常連客の名前の整え方・合算のつなぎ方のテスト（node --test server/utils/customerName.test.js）
const test = require('node:test');
const assert = require('node:assert/strict');
const N = require('./customerName');

test('空・未指定は null', () => {
  for (const v of [undefined, null, '', '   ', '　']) assert.equal(N.normalizeCustomerName(v), null);
});

test('前後の空白を除く（全角の空白も）', () => {
  assert.equal(N.normalizeCustomerName('  田中さん '), '田中さん');
  assert.equal(N.normalizeCustomerName('　田中　'), '田中');
});

test('20文字まで（コードポイント数）', () => {
  assert.equal(N.normalizeCustomerName('あ'.repeat(20)), 'あ'.repeat(20));
  assert.equal(N.normalizeCustomerName('😀'.repeat(20)), '😀'.repeat(20));
  // 文字数は前後の空白を除いてから数える
  assert.equal(N.normalizeCustomerName(' ' + 'あ'.repeat(20) + ' '), 'あ'.repeat(20));
  assert.throws(() => N.normalizeCustomerName('あ'.repeat(21)), (e) => e.status === 400 && /20文字/.test(e.error));
});

test('文字列以外は 400', () => {
  for (const v of [5, {}, [], true]) assert.throws(() => N.normalizeCustomerName(v), (e) => e.status === 400);
});

test('合算: 片方だけ・同名・両方', () => {
  assert.equal(N.mergeCustomerNames(null, null), null);
  assert.equal(N.mergeCustomerNames('田中', null), '田中');
  assert.equal(N.mergeCustomerNames(null, '佐藤'), '佐藤');
  assert.equal(N.mergeCustomerNames('', '佐藤'), '佐藤');
  assert.equal(N.mergeCustomerNames('田中', '田中'), '田中');
  assert.equal(N.mergeCustomerNames('田中', '佐藤'), '田中・佐藤');
});

test('合算: 20文字で切り、末尾の「・」は残さない', () => {
  assert.equal(N.mergeCustomerNames('あ'.repeat(10), 'い'.repeat(15)), 'あ'.repeat(10) + '・' + 'い'.repeat(9));
  assert.equal(N.mergeCustomerNames('あ'.repeat(19), 'い'), 'あ'.repeat(19));
  // 絵文字（サロゲートペア）を途中で切らない
  assert.equal(N.mergeCustomerNames('😀'.repeat(10), '😃'.repeat(15)), '😀'.repeat(10) + '・' + '😃'.repeat(9));
});
