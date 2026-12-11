// 2026-12-10: ErrorBoundary（画面のエラー時の再読み込み）のテスト。
// 開発時の StrictMode は、画面に出した直後に同じ部品で componentWillUnmount → componentDidMount を呼ぶ。
// そのあとでも、サーバが応答したら再読み込みすることを確かめる（本当に閉じられたときは待つのをやめる）。
// ErrorBoundary.jsx は JSX なので、client の devDependencies の vite の transformWithOxc で変換してから読み込む。
import test from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { registerHooks } from 'node:module';
import { fileURLToPath } from 'node:url';
import { transformWithOxc } from 'vite';

const EB_URL = new URL('./ErrorBoundary.jsx', import.meta.url);
const { code } = await transformWithOxc(
  readFileSync(EB_URL, 'utf8'),
  fileURLToPath(EB_URL),
  { jsx: { runtime: 'automatic' } },
);

registerHooks({
  // Vite の書き方（拡張子なしの相対 import）は Node では読めないので .js を補う
  resolve(specifier, context, nextResolve) {
    try {
      return nextResolve(specifier, context);
    } catch (err) {
      if (specifier.startsWith('.') && !/\.[cm]?jsx?$/.test(specifier)) {
        return nextResolve(`${specifier}.js`, context);
      }
      throw err;
    }
  },
  load(url, context, nextLoad) {
    if (url === EB_URL.href) return { format: 'module', source: code, shortCircuit: true };
    return nextLoad(url, context);
  },
});

const { default: ErrorBoundary } = await import(EB_URL.href);

// ブラウザの代わり: サーバの確認（fetch）はいつも応答あり。再読み込みは回数だけ数える
function fakeBrowser(t) {
  const calls = { reload: 0, fetch: 0 };
  const realFetch = globalThis.fetch;
  globalThis.window = { location: { reload: () => { calls.reload += 1; } } };
  globalThis.fetch = async () => {
    calls.fetch += 1;
    return { ok: true, status: 200 };
  };
  t.after(() => {
    delete globalThis.window;
    globalThis.fetch = realFetch;
  });
  return calls;
}

test('開発時の StrictMode の付け外し（外す→付け直す）のあとでも、サーバが応答したら再読み込みする', async (t) => {
  const calls = fakeBrowser(t);
  const eb = new ErrorBoundary({ children: null });
  // React 19 の開発時の StrictMode が、画面に出した直後に呼ぶ順番
  eb.componentDidMount?.();
  eb.componentWillUnmount();
  eb.componentDidMount?.();

  await eb.reloadWhenServerUp();

  assert.equal(calls.reload, 1);
  assert.equal(calls.fetch, 1);
});

test('本当に閉じられた（外したまま）ときは、サーバが応答しても再読み込みしない', async (t) => {
  const calls = fakeBrowser(t);
  const eb = new ErrorBoundary({ children: null });
  eb.componentDidMount?.();
  eb.componentWillUnmount();

  await eb.reloadWhenServerUp();

  assert.equal(calls.reload, 0);
});
