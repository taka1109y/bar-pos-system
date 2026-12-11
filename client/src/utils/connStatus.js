// 2026-12-10: レジ画面の「メイン機とつながりません」の大きな案内を出す判定（予備機への切り替えに気付くため）。
// 切断が LONG_DISCONNECT_MS 続いたら案内を出す。つながり直したら数え直す。
// テスト: node --test client/src/utils/connStatus.test.js

// 2026-12-10: 切断がこの時間続いたら案内を出す（spec §8「再接続中…が1分続いたら」）
export const LONG_DISCONNECT_MS = 60_000;

// 2026-12-10: 切断が始まった時刻を返す。つながっていれば null（数え直す）。
// 切れたままの間は最初の時刻を保つ（connect_error が何度来ても数え直さない。
// 一度もつながっていない画面も、最初の connect_error から数える）
export function nextDisconnectedAt(prev, connected, now) {
  if (connected) return null;
  return prev ?? now;
}

// 2026-12-10: 切断が thresholdMs 以上続いているか（つながっている＝null なら false）
export function isLongDisconnect(disconnectedAt, now, thresholdMs = LONG_DISCONNECT_MS) {
  if (disconnectedAt == null) return false;
  return now - disconnectedAt >= thresholdMs;
}
