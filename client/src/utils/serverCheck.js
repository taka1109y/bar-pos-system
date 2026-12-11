// 2026-12-10: エラー画面からの自動の再読み込みを、サーバが応答してから行うための確認処理。
// サーバが落ちている間に再読み込みすると、ホーム画面のアイコンから開いた iPad はブラウザのエラー画面で止まり、
// 自動では戻らない（更新ボタンも無い）。予備機へ切り替わるまでの間もそうならないよう、応答を確かめてから再読み込みする。
// テスト: node --test client/src/utils/serverCheck.test.js

// 2026-12-10: 確かめる先。nginx → server → DB まで通る既存の API（サーバに /api/health は足さない）
export const SERVER_CHECK_URL = '/api/tables';
// 2026-12-10: 応答が無い間、確かめ直す間隔
export const SERVER_CHECK_INTERVAL_MS = 5000;
// 2026-12-10: 1回の確かめの時間切れ（応答が返らないまま固まっても次へ進む）
export const SERVER_CHECK_TIMEOUT_MS = 4000;

// 2026-12-10: サーバが応答するか。200 番台なら true、500（DB が落ちている等）・つながらない・時間切れは false。
// 既定の fetchFn は、ブラウザの fetch を window から切り離さずに呼ぶ（切り離すと呼べない環境があるため）
export async function isServerUp({
  fetchFn = (...args) => globalThis.fetch(...args),
  url = SERVER_CHECK_URL,
  timeoutMs = SERVER_CHECK_TIMEOUT_MS,
} = {}) {
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), timeoutMs);
  try {
    const res = await fetchFn(url, { cache: 'no-store', signal: controller.signal });
    return Boolean(res?.ok);
  } catch {
    return false;
  } finally {
    clearTimeout(timer);
  }
}

// 2026-12-10: check() が true になるまで、intervalMs ずつ待って確かめ直し、true を返す。
// 最初に応答が無かったときだけ onWaiting() を1回呼ぶ（画面を「待っています」に変えるため）。
// isCancelled() が true になったら（画面が閉じられた等）false を返して終わる
export async function waitForServer({
  check,
  sleep,
  intervalMs = SERVER_CHECK_INTERVAL_MS,
  onWaiting = () => {},
  isCancelled = () => false,
}) {
  let notified = false;
  for (;;) {
    if (isCancelled()) return false;
    if (await check()) return true;
    if (!notified) {
      notified = true;
      onWaiting();
    }
    await sleep(intervalMs);
  }
}
