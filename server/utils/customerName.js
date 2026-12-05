// 常連客の名前（orders.customer_name）の整え方と、テーブル合算のときの名前のつなぎ方
// 名前は「席にいる間の目印」。前後の空白を除き、空なら NULL、20文字（コードポイント数）まで

const CUSTOMER_NAME_MAX = 20;
const MERGE_SEPARATOR = '・';

// 文字数はコードポイントで数える（絵文字1つ＝1文字。UTF-16 の length だと2文字になる）
const codePoints = (s) => [...s];

// API で受け取った名前を整える。undefined・null・空白だけ → null
// 不正なら { status: 400, error } を throw する（utils/validate.js の assertDateFormat と同じ形。呼び出し元で即 400 を返す）
function normalizeCustomerName(value) {
  if (value === undefined || value === null) return null;
  if (typeof value !== 'string') {
    throw { status: 400, error: '名前は文字列で指定してください' };
  }
  const trimmed = value.trim(); // 全角の空白（U+3000）も除かれる
  if (trimmed === '') return null;
  if (codePoints(trimmed).length > CUSTOMER_NAME_MAX) {
    throw { status: 400, error: `名前は${CUSTOMER_NAME_MAX}文字までです` };
  }
  return trimmed;
}

// テーブル合算: 合算先の名前を基本に、合算先が空なら合算元の名前、両方あれば「合算先・合算元」（同じ名前なら1つ）
// 20文字で切る。合算元の名前を1文字も足せない（「・」だけが残る）ときは合算先の名前だけにする
function mergeCustomerNames(targetName, sourceName) {
  const target = targetName || null;
  const source = sourceName || null;
  if (!target) return source;
  if (!source || source === target) return target;
  const t = codePoints(target);
  if (t.length + 1 >= CUSTOMER_NAME_MAX) return t.slice(0, CUSTOMER_NAME_MAX).join('');
  return [...t, MERGE_SEPARATOR, ...codePoints(source)].slice(0, CUSTOMER_NAME_MAX).join('');
}

module.exports = { CUSTOMER_NAME_MAX, normalizeCustomerName, mergeCustomerNames };
