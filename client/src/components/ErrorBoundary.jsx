import { Component } from 'react';
// 2026-12-10: 再読み込みの前にサーバの応答を確かめる（落ちている間に再読み込みすると、自動では戻らないため）
import { isServerUp, waitForServer } from '../utils/serverCheck';

// アプリ全体のエラーバウンダリ。
// レンダリング中の例外を捕捉し、真っ白画面を防ぐ。
// 顧客端末が無人でも復帰できるよう、数秒後に自動リロード（注文状態はサーバー保持のため失われない）。
// ただしクラッシュループを避けるため、短時間に連続して落ちる場合は手動リロード表示に切替える。

const WINDOW_MS = 60_000;    // クラッシュループ判定ウィンドウ
const MAX_RELOADS = 3;       // ウィンドウ内の自動リロード上限
const RELOAD_DELAY_MS = 3000;

function FullScreen({ children }) {
  return (
    <div className="fixed inset-0 z-[9999] flex flex-col items-center justify-center gap-4 bg-white text-slate-500">
      {children}
    </div>
  );
}

export default class ErrorBoundary extends Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, giveUp: false };
    this._timer = null;
    // 2026-12-10: サーバの応答を待っている間（再読み込みの前）は true。画面が閉じられたら待つのをやめる
    this.state = { ...this.state, waitingServer: false };
    this._cancelled = false;
  }

  static getDerivedStateFromError() {
    return { hasError: true };
  }

  componentDidCatch(error, info) {
    console.error('[ErrorBoundary]', error, info);

    let giveUp = false;
    try {
      const now = Date.now();
      const raw = sessionStorage.getItem('eb_reloads');
      const hist = (raw ? JSON.parse(raw) : []).filter((t) => now - t < WINDOW_MS);
      if (hist.length >= MAX_RELOADS) {
        giveUp = true;
      } else {
        hist.push(now);
        sessionStorage.setItem('eb_reloads', JSON.stringify(hist));
      }
    } catch (_) {
      // sessionStorage が使えなくても自動リロードは試みる
    }

    if (giveUp) {
      this.setState({ giveUp: true });
    } else {
      // 旧: this._timer = setTimeout(() => window.location.reload(), RELOAD_DELAY_MS);
      // 2026-12-10: 再読み込みはサーバの応答を確かめてから行う（落ちている間に再読み込みすると、ホーム画面の
      // アイコンから開いた iPad はブラウザのエラー画面で止まり、自動では戻らないため）
      this._timer = setTimeout(() => this.reloadWhenServerUp(), RELOAD_DELAY_MS);
    }
  }

  // 2026-12-10: 開発時の StrictMode は、画面に出した直後に同じ部品で componentWillUnmount → componentDidMount を呼ぶ。
  // ここで戻さないと、開発中はエラー後の再読み込みが一度も走らない（本番は付け外しをしないので影響しない）
  componentDidMount() {
    this._cancelled = false;
  }

  componentWillUnmount() {
    if (this._timer) clearTimeout(this._timer);
    // 2026-12-10: 画面が閉じられたらサーバの応答を待つのをやめる
    this._cancelled = true;
  }

  // 2026-12-10: サーバが応答してから再読み込みする。応答しない間は5秒ごとに確かめ直し、画面は「待っています」に変える
  reloadWhenServerUp = async () => {
    const ok = await waitForServer({
      check: () => isServerUp(),
      sleep: (ms) => new Promise((r) => setTimeout(r, ms)),
      onWaiting: () => { if (!this._cancelled) this.setState({ waitingServer: true }); },
      isCancelled: () => this._cancelled,
    });
    if (ok) window.location.reload();
  };

  handleManualReload = () => {
    try { sessionStorage.removeItem('eb_reloads'); } catch (_) { /* noop */ }
    // 旧: window.location.reload();
    // 2026-12-10: 手で押したときも、サーバが応答してから再読み込みする（理由は上と同じ）
    this.reloadWhenServerUp();
  };

  render() {
    // 2026-12-10: サーバの応答を待っている間の表示（つながり次第、自動で開き直す）。
    // 手で押した再読み込みでもここへ来るので、giveUp の表示より先に見る
    if (this.state.waitingServer) {
      return (
        <FullScreen>
          <div className="w-10 h-10 border-4 border-slate-200 border-t-primary-500 rounded-full animate-spin" />
          <span className="text-sm text-slate-500">サーバとつながるのを待っています…</span>
          <span className="text-xs text-slate-400">つながり次第、自動で開き直します</span>
        </FullScreen>
      );
    }
    if (this.state.giveUp) {
      return (
        <FullScreen>
          <button
            onClick={this.handleManualReload}
            className="flex flex-col items-center gap-2 cursor-pointer"
          >
            <span className="text-lg font-bold text-slate-700">一時的な問題が発生しました</span>
            <span className="text-sm text-slate-400">画面をタップして再読み込み</span>
          </button>
        </FullScreen>
      );
    }
    if (this.state.hasError) {
      return (
        <FullScreen>
          <div className="w-10 h-10 border-4 border-slate-200 border-t-primary-500 rounded-full animate-spin" />
          <span className="text-sm text-slate-400">読み込み中…</span>
        </FullScreen>
      );
    }
    return this.props.children;
  }
}
