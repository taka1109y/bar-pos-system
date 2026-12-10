import { create } from 'zustand';
// 2026-12-10: 切断が始まった時刻の計算（レジ画面で切断が1分続いたら大きな案内を出すため）
import { nextDisconnectedAt } from '../utils/connStatus';

// Socket 接続状態。切断中は顧客/ボード画面で控えめな「再接続中」バナーを表示する。
export const useConnStore = create((set) => ({
  connected: true,
  setConnected: (connected) => set({ connected }),
  // 2026-12-10: 切断が始まった時刻（つながっている間は null）。レジ画面で切断が1分続いたら大きな案内を出すために使う
  disconnectedAt: null,
  markConnection: (connected, now = Date.now()) =>
    set((s) => ({ disconnectedAt: nextDisconnectedAt(s.disconnectedAt, connected, now) })),
}));
