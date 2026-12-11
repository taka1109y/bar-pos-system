# client/ の詳しい説明

> ルートの `CLAUDE.md` の「Architecture > Client」節と「melta UI - AI向け指示」節を 2026-12-04 に文面そのままで移したもの（client/ のファイルを読んだときだけ読み込まれる）。全体の決まり（Important Constraints・恒久ルール・価格エンジンの凍結パラメータ）はルートの `CLAUDE.md` にある。

### Client (`client/src/`)

**Routing** (`App.jsx`):
- `/start` → `RegisterStartPage` — レジオープン前画面。金種入力モーダル（`CashDenomModal`）で開店準備金を入力し `register_open: true` をPATCH → `/` へリダイレクト。`register_open` が既に true なら `/` へリダイレクト（`RedirectIfOpen` ガード）
- `/` → `POSPage` — staff-facing POS (table grid, menu, order panel, payment)。`register_open` が false なら `/start` へリダイレクト（`RequireRegisterOpen` ガード）
- `/board` → `BoardPage` — price display board with sparklines。`register_open` が false なら「レジオープン前です」画面を表示（`PublicGuard`）
- `/table/:tableId` → `TablePage` — customer-facing order screen; shows WelcomeScreen (guest count selection) on first visit, then menu. Guest count selection immediately creates the order (and charges) in the DB.（`PublicGuard`）
- `/kitchen` → `KitchenPage` — kitchen display（`PublicGuard`）

**ルートガード**:
- `RequireRegisterOpen` — `register_open=false` なら `/start` へ Navigate
- `RedirectIfOpen` — `register_open=true` なら `/` へ Navigate
- `PublicGuard` — `register_open=false` なら `RegisterClosedScreen`（時計表示）を返す、true なら children を表示

**POSPage navigation** (sidebar、折りたたみ可能):
グループ「操作」:
- レジ画面 (id: `pos`) — TableGrid + OrderPanel
- レジクローズ (id: `close`) — RegisterClosePage（日計レポート・金種入力・PDF出力・クローズ確定）

グループ「マスタ管理」:
- テーブル管理 (id: `tables`) — TableManager
- 商品管理 (id: `menu`) — MenuManager
- カテゴリ管理 (id: `categories`) — CategoryManager
- 価格エンジン (id: `pricing`) — PricingSettings

グループ「分析」:
- 売上管理 (id: `reports`) — ReportsPage
- 伝票情報 (id: `receipts`) — ReceiptsPage

グループ「設定」:
- システム管理 (id: `system`) — SystemSettingsPage

フッター（外部リンク）:
- 価格ボード ↗ — opens /board in new tab
- キッチン ↗ — opens /kitchen in new tab

**Data layer**:
- `api.js` — Fetch wrapper, all calls go through `BASE = /api`. 主なAPI: `getStaffMenu()` → `GET /menu?staff=true`; `getAllMenu()` → `GET /menu/all`; `uploadMenuImage(formData)` → `POST /api/uploads/menu-images` (multipart, returns `{ filename }`); `voidAndReissue(orderId)` → `POST /api/receipts/:orderId/void-and-reissue`; `getLogs({from,to,receipt_type,payment_method,limit,offset})` → `GET /api/logs`; `archiveOldData(beforeDays)` → `POST /api/maintenance/archive`; `getSystemSettings()` / `updateSystemSettings(data)` → `GET/PATCH /api/system/settings`; `getAnalytics(start, end)` → `GET /api/reports/analytics`（売上管理ページ）; `getDailyReport(date, since)` → `GET /api/reports/daily`（レジクローズ専用）
- `socket.js` — Single shared Socket.io client instance (auto-reconnect)
- `store/usePriceStore.js` — Zustand store; `initPrices()` on page load, `updatePrices()` on `prices:updated` socket event; tracks `direction` and `flash` for animations
- `utils/livePrice.js` — `livePriceOf(prices, item)`（2026-12-04・重大①）: 即会計（`ImmediateCheckoutPanel`）がカートへ入れる単価＝商品カードの表示価格。価格ストア（usePriceStore）の `current_price` を優先し、ストアに無い商品（フード・裏メニュー等。`/api/prices` の対象外）は商品データへフォールバックする。タップ・選択肢の確定・カートの「＋」の時点の価格を使い、「＋」で単価が変わっていれば同じ単価の行へ加算するか新しい行にする。**`['menu-staff']` の商品データは価格が動いても更新されないので、請求単価には使わない**
- POSPage は socket の `'connect'`（再接続を含む）で `api.getPrices() → initPrices` と `['menu-staff']`・`['system-settings']` の取り直しを行う（2026-12-04）。サーバは接続時に価格を送らないため、切断中の `prices:updated`/`prices:sync` や暴落の開始・解除の通知を取りこぼすと、表示と請求単価が古いままになる
- `components/pos/Sparkline.jsx` — SVG sparkline chart; fetches `GET /api/prices/:id/history?limit=14` via TanStack Query (staleTime: 30s, refetchInterval: 35s); appends live price from usePriceStore as the final point; color: emerald (up) / red (down) / slate (flat); renders polyline + fill area + base_price dashed line + end dot
- `components/pos/MenuGrid.jsx` — Customer screen (`showImage=true`): 3-column grid, `aspect-video` images with `object-contain`. Staff screen (`showImage=false`): 2-column grid. All cards show `<Sparkline>` below price (replaces the former h-1 bar)
- `components/pos/OrderPanel.jsx`・`TableCard.jsx`・`TableGrid.jsx` — 常連客の名前（2026-12-05）: 空席画面の「お名前（任意・20文字まで）」欄（自動でフォーカスしない。Enter はキーボードを閉じるだけで伝票は作らず、日本語変換の確定は無視）に入れて人数を押すと `api.createOrder(tableId, guestCount, customerName)` で名前つきの伝票ができる。入力途中の名前は卓が変わったら捨てる（POSPage の `<OrderPanel>` に key が無く、卓を替えても部品が使い回されるため）。伝票画面のヘッダは卓名の下に名前（無ければ「＋名前」。押すと `CustomerNameModal` で変更・削除＝`api.updateCustomerName`）。名前の1行ぶんヘッダが約16px 高くなる。横幅は卓名の列に収める（`w-0 min-w-full`。列を広げると右のボタンがパネルの外へ押し出され×が押せなくなる）。押せる範囲は上下にだけ広げる（左右に広げると「人数変更」の左端を奪う）。卓カードは帯の「テーブル／カウンター」を名前に置き換える（12px・行の高さは帯と同じ 15px で帯とカードの高さは変わらない。長い名前は …）。極小カード（高さ1マス）は帯が無いので卓名の後ろに続ける

**Real-time pattern**: Components register named socket handlers in `useEffect` and pass the same reference to `socket.off()` on cleanup. Never use `socket.off(event)` without a handler reference — it removes all listeners for that event.

**Data fetching**: TanStack Query v5 for all API calls. Real-time updates from socket use `queryClient.setQueryData()` directly (avoids HTTP re-fetch). Optimistic updates in `addItemMutation` with rollback on error.

> ※ここから下は melta UI（デザインシステム）の指示の写し。ここで参照している `foundations/`・`components/`・`patterns/`・`tokens/`・`metadata/`・`skills/design-review/`・`assets/icons/` はこのリポジトリには無い。このアプリでは同じ色を `client/src/index.css` の `@theme` で独自の名前に定義しており、既存コードの大半はこちらを使っている（`text-heading`＝slate-900、`border-line`＝slate-200、`bg-surface`＝白、`text-faint`＝slate-400、`text-body`＝#3d4b5f）。

# melta UI - AI向け指示

> このDSは Claude Code でのヴァイブコーディングに最適化されている。UI生成時に必ずこのファイルから読み始めること。

**読み込みモード**:

| モード | 読むファイル | 用途 |
|--------|------------|------|
| クイック | CLAUDE.md のみ | 単体UIの生成（ボタン、カード等） |
| 標準 | + foundations/theme.md + 関連 component md | ページ単位の生成 |
| MCP | MCP ツール（`get_token` / `get_component`）| AI ツール統合 |
| フル | 全ファイル（下記の読み順に従う） | 新規プロジェクト構築・DS変更 |

> クイックリファレンスだけで基本的なUIは生成可能。コンポーネント仕様が必要な場合のみ該当 md を追加で読み込む。

**機械可読データ**: `tokens/tokens.json`（~106トークン）+ `metadata/components.json`（28コンポーネント）

**フル読み順**: CLAUDE.md → foundations/design_philosophy.md → foundations/theme.md → foundations/ → components/ → patterns/ → foundations/prohibited.md（プロジェクト側に `foundations/theme.md` がある場合はそちらを優先）

---

## 設計原則（5つ）

1. **Layered** — Background → Surface → Text/Object の3層でUIを構成する
2. **Contrast** — テキストは背景に対してWCAG 2.1準拠（4.5:1以上）
3. **Semantic** — 色は用途で指定する（`bg-surface-primary` ≠ 生の `bg-white`）
4. **Minimal** — 1つのViewに使う色は3色まで（背景・アクセント・テキスト）
5. **Grid** — スペーシングは4の倍数を基本、8の倍数を推奨する

---

## HTMLテンプレート

> Tailwind CDN 使用時は以下を `<head>` に必ず含める。`primary-*` が未定義だとセマンティックカラーが機能しない。

```html
<script src="https://cdn.tailwindcss.com"></script>
<script>
tailwind.config = {
  theme: {
    extend: {
      colors: {
        primary: {
          50:'#f0f5ff',100:'#dde8ff',200:'#c0d4ff',300:'#95b6ff',
          400:'#6492ff',500:'#2b70ef',600:'#2250df',700:'#1a40b5',
          800:'#13318d',900:'#0e266a',950:'#07194e'
        },
        wf: { bg:'#FFFFFF', surface:'#F5F5F5', border:'#E0E0E0', text:'#333333', 'text-sub':'#888888', accent:'#666666' }
      },
      fontFamily: {
        sans: ['Inter','Hiragino Sans','Hiragino Kaku Gothic ProN','Noto Sans JP','sans-serif']
      }
    }
  }
}
</script>
<style>.text-body { color: #3d4b5f; }</style>
```

---

## クイックリファレンス

### レイアウト
```
ページ全体         : bg-gray-50 min-h-screen
ページコンテンツ   : max-w-7xl mx-auto px-8 py-12
サイドバー＋メイン : flex h-screen（ボーダー分離、gap不要）
セクション間隔     : mt-10 〜 mt-14
仕切り線           : border-t border-slate-200
```

### テキスト
```
見出し             : text-3xl font-bold text-slate-900（32px）
本文               : text-base text-body leading-relaxed（18px, line-height 2.0）
フォーム制御ラベル : 包含 <div> に leading-normal（body の lh 2.0 リセット）
空状態メッセージ   : text-base text-slate-500 text-center py-16
フォントスタック     : Inter, Hiragino Sans, Hiragino Kaku Gothic ProN, Noto Sans JP, sans-serif
```

### コンポーネント
```
カード             : bg-white rounded-xl border border-slate-200 p-6 shadow-sm
カードグリッド     : grid grid-cols-2 md:grid-cols-3 gap-6
CTAボタン（M）     : inline-flex items-center justify-center gap-2 h-10 px-4 text-[1rem] font-medium bg-primary-500 text-white rounded-lg hover:bg-primary-700 cursor-pointer
CTAボタン（L）     : inline-flex items-center justify-center gap-2 h-12 px-6 text-[1rem] font-medium bg-primary-500 text-white rounded-lg hover:bg-primary-700 cursor-pointer
CTAボタン（S）     : inline-flex items-center justify-center gap-1.5 h-8 px-3 text-[0.875rem] font-medium bg-primary-500 text-white rounded-lg hover:bg-primary-700 cursor-pointer
サブボタン         : inline-flex items-center justify-center gap-2 h-10 px-4 text-[1rem] font-medium bg-white text-slate-700 border border-slate-200 rounded-lg hover:bg-gray-50 cursor-pointer
Icon+Textボタン    : inline-flex items-center justify-center gap-2 h-10 pl-3 pr-4 text-[1rem] font-medium（アイコン側を狭く）
アイコンボタン（M）: w-10 h-10 inline-flex items-center justify-center cursor-pointer + aria-label（icon w-5 h-5）
アイコンボタン（S）: w-8 h-8 inline-flex items-center justify-center cursor-pointer + aria-label（icon w-4 h-4）
アイコンボタン（L）: w-12 h-12 inline-flex items-center justify-center cursor-pointer + aria-label（icon w-5 h-5）
入力欄             : w-full px-3 py-2 text-base border border-slate-300 rounded-lg focus:ring-2 focus:ring-primary-500/50 caret-primary-500
セレクト           : appearance-none pl-3 pr-10 + relative wrapper + SVG chevron（absolute right-3 top-1/2 -translate-y-1/2 w-4 h-4）← ネイティブ矢印は使用禁止
横並びフォーム     : flex flex-wrap items-end gap-4（外枠）+ 各 div.leading-normal > label + 要素 h-11 leading-normal（py-2 外す）+ ボタン h-11 inline-flex items-center（→ patterns/form.md 必読）
バッジ（デフォルト）: bg-slate-100 text-slate-700 px-3 py-1 rounded-full text-xs font-medium
タグ（削除可能）   : inline-flex items-center gap-1 px-3 py-1 rounded-full text-xs font-medium + ×ボタン
フィルターチップ   : inline-flex items-center gap-1.5 px-3 py-1 rounded-full text-sm border cursor-pointer + aria-selected
Alert（Info）      : flex items-start gap-3 p-4 bg-primary-50 border border-primary-200 text-primary-800 rounded-lg（border-l-4 禁止）
Alert（Success）   : flex items-start gap-3 p-4 bg-emerald-50 border border-emerald-200 text-emerald-800 rounded-lg（border-l-4 禁止）
Alert（Warning）   : flex items-start gap-3 p-4 bg-amber-50 border border-amber-200 text-amber-800 rounded-lg（border-l-4 禁止）
Alert（Error）     : flex items-start gap-3 p-4 bg-red-50 border border-red-200 text-red-800 rounded-lg（border-l-4 禁止）
テーブル外枠         : bg-white rounded-xl border border-slate-200 overflow-hidden
テーブルヘッダ行     : border-b border-slate-200 bg-gray-50
テーブルヘッダセル   : <th scope="col"> text-left py-3 px-4 text-xs font-medium text-slate-500 uppercase tracking-wider
テーブルデータ行     : hover:bg-gray-50 transition-colors
テーブルデータセル   : py-3 px-4 text-sm（主値 text-slate-900 / 副値 text-body）
Accordion トリガー : w-full flex items-center justify-between py-4 text-left text-base font-medium text-slate-900 cursor-pointer
ディバイダー（水平）: border-t border-slate-200（<hr> or role="separator"）
ディバイダー（テキスト付き）: flex items-center gap-4 + 両側 flex-1 border-t border-slate-200 + 中央 text-sm text-slate-500
ディバイダー（垂直）: border-l border-slate-200 self-stretch + role="separator" aria-orientation="vertical"
Stepper Indicator  : w-8 h-8 rounded-full inline-flex items-center justify-center text-sm（Completed: bg-primary-500 text-white / Active: border-2 border-primary-500 / Upcoming: bg-slate-100 text-slate-500）
Stepper Connector  : flex-1 h-0.5 mx-3（完了区間: bg-primary-500 / 未着手: bg-slate-200）
Date Picker Trigger: w-full flex items-center gap-2 rounded-lg border border-slate-300 bg-white px-3 py-2 text-base + Calendar アイコン
Date Picker Popup  : absolute mt-1 w-[320px] bg-white rounded-xl border border-slate-200 shadow-md z-20 p-4
Date Picker Day    : w-10 h-10 inline-flex items-center justify-center text-sm rounded-lg（Selected: bg-primary-500 text-white / Today: font-semibold text-primary-500）
```

### アイコン
```
Charcoal           : w-5 h-5 fill="currentColor" text-body ← assets/icons/{Name}.svg（プライマリ・207個）
Lucide             : w-5 h-5 stroke="currentColor" fill="none" ← assets/icons/lucide/{name}.svg（補完・15個）
小サイズ           : w-4 h-4 ← 同SVGをTailwindで縮小（Charcoal優先、Lucide補完）
アイコンボタン     : w-8/w-10/w-12 h-8/h-10/h-12（S/M/L）inline-flex items-center justify-center cursor-pointer + aria-label 必須
```

### ナビゲーション
```
サイドバー（標準）  : w-64 bg-white border-r border-slate-200 flex-shrink-0 flex flex-col h-screen
サイドバー（コンパクト）: w-16 items-center（アイコンのみ + aria-label + title 必須）
サイドバー構成       : 3ゾーン必須（Header + nav + Footer mt-auto border-t）
サイドバー nav       : <nav aria-label="メインナビゲーション"> 必須
ナビアイコン         : flex-shrink-0 を付与
ナビ（Active）     : flex items-center gap-3 px-4 py-2.5 text-sm font-medium text-primary-500 bg-primary-50 rounded-lg + aria-current="page"
ナビ（Default）    : flex items-center gap-3 px-4 py-2.5 text-sm font-medium text-body hover:bg-gray-50 rounded-lg transition-colors
タブ underline（Active）  : text-sm font-semibold text-primary-500 border-b-2 border-primary-500 cursor-default
タブ underline（Inactive）: text-sm font-medium text-slate-500 border-b-2 border-transparent hover:text-slate-700 cursor-pointer
タブ bar（Active）  : flex-1 relative flex items-center justify-center py-4 text-sm font-semibold text-slate-900 + インジケーターバー（w-56px h-4px bg-primary-500 rounded absolute bottom-0）
タブ bar（Inactive）: flex-1 relative flex items-center justify-center py-4 text-sm font-medium text-slate-400 hover:text-slate-600 hover:bg-slate-100
パンくずリスト     : text-sm + text-slate-500 hover:text-slate-700 / 現在ページ text-slate-900 font-medium
ページネーション   : w-10 h-10 rounded-lg cursor-pointer + Active bg-primary-500 text-white / Inactive bg-white border
```

### データ・フィードバック
```
アバター（M）      : w-10 h-10 rounded-full（イニシャル: bg-primary-50 text-primary-500 font-medium）+ role="img" aria-label="名前"
プログレスバー     : bg-slate-200 rounded-full h-2（フィル: bg-primary-500 rounded-full h-2）+ role="progressbar" aria-valuenow aria-valuemin="0" aria-valuemax="100"
スケルトン         : bg-slate-200 rounded-md skeleton-pulse + aria-busy="true" role="status"
空状態             : text-center py-16 + アイコン(w-16 h-16 bg-slate-100 rounded-full) + 見出し + 説明 + CTAボタン
ツールチップ       : bg-slate-600 text-white text-sm rounded-lg shadow-sm px-3 py-2（width: max-content, max-width: 20rem）
```

### ワイヤーフレーム（低忠実度プロトタイプ用）
```
背景               : bg-wf-bg (#FFFFFF)
サーフェス         : bg-wf-surface (#F5F5F5)
ボーダー           : border-wf-border (#E0E0E0)
テキスト           : text-wf-text (#333333)
サブテキスト       : text-wf-text-sub (#888888)
アクセント         : text-wf-accent / bg-wf-accent (#666666)
CSS変数            : --wf-bg / --wf-surface / --wf-border / --wf-text / --wf-text-sub / --wf-accent
```

---

## 禁止パターン要約

| 禁止 | 代替 |
|------|------|
| `text-black` | `text-slate-900` |
| `bg-gray-300`以上の背景 | `bg-gray-50` 〜 `bg-gray-200` |
| `rounded-none` on cards | `rounded-xl` |
| `shadow-lg` / `shadow-2xl` | `shadow-sm` 〜 `shadow-md`（オーバーレイ: `shadow-xl`） |
| `border-gray-100` | `border-slate-200` |
| `text-gray-400` for body | `text-body` (#3d4b5f) |
| `py-0.5` for buttons | `h-8` 以上（S: `h-8` / M: `h-10` / L: `h-12`） |
| カード/Alert上部・左端のカラーバー（`border-t-4` / `border-l-4` / 色付き `div`） | `border border-*-200 rounded-lg` で全周ボーダー |
| カード直下の `<fieldset>` + `<legend>` | `<div>` + `<h2>` でセクション見出し |
| 日付セレクトの均等幅（`grid-cols-3`） | `flex` + 年 `w-28`、月・日 `w-20` |
| 色だけで情報伝達 | アイコン/テキストを併用 |
| `tracking-tight` | 見出し1%、本文2%を基本 |
| プレースホルダーのみのラベル | 必ず `<label>` を使用 |
| 派手なグラデーション / ネオンカラー / 過剰なアニメーション | セマンティックカラー、150〜300ms フィードバックに限定 |
| フォーム制御ラベル包含divの `leading-normal` 省略 | 包含 `<div>` に `leading-normal` 付与 |
| `bg-indigo-*` / `bg-blue-*` 等のハードコード | `primary-*` を使用（foundations/theme.md で定義） |
| `<th>` の `scope` 省略 | `<th scope="col">` 必須 |
| `<nav>` の `aria-label` 省略 | `aria-label="メインナビゲーション"` 必須 |

> 全禁止パターン（76項目）+ AI生成パターンの排除: `foundations/prohibited.md` 参照

---

## Foundation / コンポーネント一覧

**Foundations (10)**: color, spacing, typography, elevation, radius, motion, z-index, icons, accessibility, emotional-feedback — 各 `foundations/{name}.md`

**Components (28)**: button, card, checkbox, modal, sidebar, textfield, select, dropdown, radio, toggle, toast, list, badge, tag, table, tooltip, tabs, breadcrumb, pagination, avatar, progress, alert, accordion, skeleton, datepicker, divider, stepper, copy-button — 各 `components/{name}.md`

**Skills (1)**: design-review — `skills/design-review/SKILL.md`（DSチェック・違反検出・修正提案）

**Patterns (5)**: layout, form, navigation, interaction-states, responsive — 各 `patterns/{name}.md`

---

## タスクベース読み込みガイド

| タスク | 読み込むファイル（順序） |
|--------|------------------------|
| 単体コンポーネント生成 | CLAUDE.md のみ |
| ページ生成 | + foundations/theme.md → patterns/layout.md → 関連 component md |
| ダークモード対応 | + foundations/theme.md（CSS変数）→ foundations/color.md（Dark列） |
| フォーム画面 | + patterns/form.md → textfield / select / checkbox / button |
| データ一覧 | + table.md → pagination.md → badge.md |
| ダッシュボード | + foundations/theme.md → layout.md → card / table / progress / badge |
| 設定画面 | + tabs.md → toggle / select / radio |
| モーダル / 確認 | + modal.md → button.md |
| Loading / 空状態 | + skeleton.md → interaction-states.md |
| 通知フィードバック | + toast.md → alert.md → interaction-states.md |
| サイドバー付きページ | + sidebar.md → layout.md |
| ナビゲーション | + navigation.md → sidebar.md → tabs / breadcrumb |
| レスポンシブ対応 | + patterns/responsive.md → layout.md |
| アクセシビリティ確認 | + foundations/accessibility.md |
| アイコン選択 | + foundations/icons.md |
| ウィザード / ステップ画面 | + stepper.md → button.md |
| 日付入力フォーム | + datepicker.md → textfield.md → form.md |
| セクション分割 | + divider.md → layout.md |
| テーマカスタマイズ | foundations/theme.md → foundations/color.md（CLAUDE.md 不要） |
| DS変更 / 新コンポーネント | フル読み込み |

---

## テーマ・カラー変数・ダークモード

> テーマ設定・CSS変数定義・ダークモード切替: `foundations/theme.md` を参照。

<!-- ダークモードを有効にするには OFF → ON に変更してください -->
| 設定 | 値 |
|------|-----|
| **ダークモード** | `OFF` |

- `OFF`: ライトモードのみで設計・生成する（デフォルト）
- `ON`: ダークモード対応を含めて設計・生成する（`foundations/theme.md` + `foundations/color.md` Dark列 を参照）

---

## Design Context

> このセクションは `/teach-impeccable` で自動生成される。フォーク後に再実行すると、あなたのプロジェクトに合わせた内容に上書きされる。

### Users
- **対象**: B2B / B2C 両方の汎用デザインシステム
- **エンドユーザー**: 業務SaaSを使うビジネスパーソンから、ECサイト・予約サービスの一般消費者まで
- **利用コンテキスト**: ダッシュボード、管理画面、EC、予約、学習、医療、行政など幅広いドメイン
- **DSの消費者**: 人間の開発者・デザイナー、および Claude Code / Cursor 等の AI コード生成エージェント

### Brand Personality
- **3語で表すと**: 静謐・精緻・温もり（Quiet · Precise · Warm）
- **声のトーン**: 「声を張らずに伝わる」— 主張しすぎない、でも確かに伝わる
- **コアメタファー**: 「機能的な黒子であり、たまに微笑む」
- **感情目標**: 心地よい集中 → 洗練された効率 → 穏やかな親しみ（この順で優先）

### Aesthetic Direction
- **ビジュアルトーン**: ミニマルだが冷たくない。フラットな基盤に Background → Surface → Text の3層で奥行きを出す
- **参考プロダクト**: Linear / Notion（高速でミニマル、プロフェッショナルなSaaS）、Stripe / Vercel（洗練されたデベロッパー向けデザイン）
- **アンチリファレンス**: 派手なグラデーション・ネオンカラーの SaaS 風デザイン、Bootstrap 的な没個性テンプレート
- **テーマ**: 上部「テーマ・カラー変数・ダークモード」セクションの設定値に従う

### Design Principles
1. **Content First** — UIは黒子。コンテンツが主役であり、装飾ではなく構造で伝える
2. **Calm Confidence** — 信頼感を静かに醸成する。過剰な演出より、正確なスペーシングとコントラストで品質を示す
3. **Inclusive by Default** — WCAG 2.1 AA準拠はオプションではなくデフォルト。あらゆるユーザーが迷わず使える
4. **Systematic Warmth** — 4px グリッド・セマンティックカラー・制限されたシャドウで一貫性を保ちつつ、Success 時の微細なアニメーションで人間味を添える
5. **Machine-Readable** — トークン・メタデータ・セマンティック命名により、AIエージェントが正確にUIを生成できる
