import { useState, useEffect } from 'react';
import { useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../api';
import socket from '../socket';
import usePriceStore from '../store/usePriceStore';
import { useConnStore } from '../store/useConnStore';
// 2026-12-10: 切断が1分続いたかの判定（大きな案内を出すため）
import { isLongDisconnect } from '../utils/connStatus';
import { getAudioCtx, playNotification } from '../utils/audioAlert';
import ToastHost from '../components/ToastHost';
import PanelBoundary from '../components/PanelBoundary';
import Sidebar from '../components/shell/Sidebar';
import TableGrid from '../components/pos/TableGrid';
import OrderPanel from '../components/pos/OrderPanel';
import MenuAdminView from '../components/menu/MenuAdminView';
import ReportsPage from './ReportsPage';
import TableManager from '../components/tables/TableManager';
import ReceiptsPage from './ReceiptsPage';
import SystemSettingsPage from './SystemSettingsPage';
import RegisterClosePage from './RegisterClosePage';
import ImmediateCheckoutPanel from '../components/pos/ImmediateCheckoutPanel';
import InventoryPage from './InventoryPage';
import RecipePage from './RecipePage';
import CostPriceView from './CostPriceView';

const NAV_GROUPS = [
  {
    label: '操作',
    items: [
      {
        id: 'pos', label: 'レジ画面', desc: 'テーブル選択・注文',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="3" y="3" width="7" height="7" rx="1"/><rect x="14" y="3" width="7" height="7" rx="1"/><rect x="3" y="14" width="7" height="7" rx="1"/><rect x="14" y="14" width="7" height="7" rx="1"/></svg>,
      },
      {
        id: 'immediate', label: '即会計', desc: 'チャージなし・即時会計',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="2" y="5" width="20" height="14" rx="2"/><line x1="2" y1="10" x2="22" y2="10"/><line x1="6" y1="15" x2="10" y2="15"/></svg>,
      },
      {
        id: 'close', label: 'レジクローズ', desc: '日次清算・集計',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="2" y="5" width="20" height="14" rx="2"/><path d="M16 10h2M16 14h2M6 10h6M6 14h4"/></svg>,
      },
    ],
  },
  {
    label: 'マスタ管理',
    items: [
      {
        id: 'tables', label: 'テーブル管理', desc: 'テーブル・カウンター',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><rect x="2" y="7" width="20" height="14" rx="2"/><path d="M16 7V5a2 2 0 0 0-2-2h-4a2 2 0 0 0-2 2v2"/></svg>,
      },
      {
        id: 'menu', label: '商品管理', desc: 'メニュー・カテゴリ・価格',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M9 5H7a2 2 0 0 0-2 2v12a2 2 0 0 0 2 2h10a2 2 0 0 0 2-2V7a2 2 0 0 0-2-2h-2"/><rect x="9" y="3" width="6" height="4" rx="1"/><line x1="9" y1="12" x2="15" y2="12"/><line x1="9" y1="16" x2="13" y2="16"/></svg>,
      },
      {
        id: 'inventory', label: '在庫管理', desc: '棚卸し・仕入れ',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M21 16V8a2 2 0 0 0-1-1.73l-7-4a2 2 0 0 0-2 0l-7 4A2 2 0 0 0 3 8v8a2 2 0 0 0 1 1.73l7 4a2 2 0 0 0 2 0l7-4A2 2 0 0 0 21 16z"/><polyline points="3.27 6.96 12 12.01 20.73 6.96"/><line x1="12" y1="22.08" x2="12" y2="12"/></svg>,
      },
      {
        id: 'recipes', label: 'レシピ管理', desc: '材料と原価設定',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M2 3h6a4 4 0 0 1 4 4v14a3 3 0 0 0-3-3H2z"/><path d="M22 3h-6a4 4 0 0 0-4 4v14a3 3 0 0 1 3-3h7z"/></svg>,
      },
    ],
  },
  {
    label: '分析',
    items: [
      {
        id: 'reports', label: '売上管理', desc: '日次レポート・分析',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="18" y1="20" x2="18" y2="10"/><line x1="12" y1="20" x2="12" y2="4"/><line x1="6" y1="20" x2="6" y2="14"/></svg>,
      },
      {
        id: 'receipts', label: '伝票情報', desc: '会計済み伝票の閲覧',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><polyline points="14 2 14 8 20 8"/><line x1="16" y1="13" x2="8" y2="13"/><line x1="16" y1="17" x2="8" y2="17"/></svg>,
      },
      {
        id: 'cost-report', label: '原価・価格', desc: '原価率・粗利・価格変動ログ',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><line x1="12" y1="1" x2="12" y2="23"/><path d="M17 5H9.5a3.5 3.5 0 0 0 0 7h5a3.5 3.5 0 0 1 0 7H6"/></svg>,
      },
    ],
  },
  {
    label: '設定',
    items: [
      {
        id: 'system', label: 'システム管理', desc: '消費税・システム設定',
        icon: <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 0 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09A1.65 1.65 0 0 0 9 19.4a1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 0 1-2.83-2.83l.06-.06A1.65 1.65 0 0 0 4.68 15a1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09A1.65 1.65 0 0 0 4.6 9a1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 0 1 2.83-2.83l.06.06A1.65 1.65 0 0 0 9 4.68a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 0 1 2.83 2.83l-.06.06A1.65 1.65 0 0 0 19.4 9a1.65 1.65 0 0 0 1.51 1H21a2 2 0 0 1 0 4h-.09a1.65 1.65 0 0 0-1.51 1z"/></svg>,
      },
    ],
  },
];

export default function POSPage() {
  const queryClient = useQueryClient();
  const connected = useConnStore((s) => s.connected);
  // 2026-12-10: 切断が始まった時刻（つながっている間は null）。切断が1分続いたら、メイン機が落ちたことに
  // 気付けるよう大きな案内を出す（予備機への切り替えの手順書へ誘導する）
  const disconnectedAt = useConnStore((s) => s.disconnectedAt);
  const [connNow, setConnNow] = useState(() => Date.now());
  useEffect(() => {
    // 2026-12-10: 切れている間だけ5秒ごとに今の時刻を取り直す（つながっている間はタイマーを動かさない）
    if (disconnectedAt == null) return;
    const id = setInterval(() => setConnNow(Date.now()), 5000);
    return () => clearInterval(id);
  }, [disconnectedAt]);
  const showLongDisconnect = !connected && isLongDisconnect(disconnectedAt, connNow);
  const [view, setView] = useState('pos');
  // サイドバー開閉(iPad横向き前提。既定=折りたたみ。localStorage で永続化)
  const [navOpen, setNavOpen] = useState(() => localStorage.getItem('pos.nav.open') === '1');
  const toggleNav = () => setNavOpen((o) => {
    const next = !o;
    try { localStorage.setItem('pos.nav.open', next ? '1' : '0'); } catch { /* noop */ }
    return next;
  });
  const [selectedTable, setSelectedTable] = useState(null);
  const [crashActive, setCrashActive] = useState(false);
  const [crashElapsed, setCrashElapsed] = useState(0);
  // システム管理ビューの初期タブ(暴落バナーからのディープリンク用)。null=既定(料金・税)
  const [systemTab, setSystemTab] = useState(null);
  const { initPrices, updatePrices } = usePriceStore();

  const { data: tables = [] } = useQuery({
    queryKey: ['tables'],
    queryFn: api.getTables,
    refetchInterval: 10_000,
  });

  const { data: openOrders = [] } = useQuery({
    queryKey: ['orders-open'],
    queryFn: api.getOpenOrders,
    refetchInterval: 10_000,
  });

  const { data: menuItems = [] } = useQuery({
    queryKey: ['menu-staff'],
    queryFn: api.getStaffMenu,
    staleTime: 60_000,
  });

  const { data: settings } = useQuery({
    queryKey: ['system-settings'],
    queryFn: api.getSystemSettings,
    staleTime: 30_000,
  });

  // menuItems取得後に暴落中かどうかを初期検出
  useEffect(() => {
    const active = menuItems.some((i) => i.is_crashed && i.is_active);
    setCrashActive(active);
  }, [menuItems]);

  // 経過時間カウンター
  useEffect(() => {
    if (!crashActive || !settings?.crash_started_at) { setCrashElapsed(0); return; }
    const update = () => setCrashElapsed(Math.floor((Date.now() - new Date(settings.crash_started_at).getTime()) / 1000));
    update();
    const id = setInterval(update, 1000);
    return () => clearInterval(id);
  }, [crashActive, settings?.crash_started_at]);

  const { data: categories = [] } = useQuery({
    queryKey: ['categories-staff'],
    queryFn: api.getStaffCategories,
    staleTime: 60_000,
  });

  const { data: subcategories = [] } = useQuery({
    queryKey: ['subcategories'],
    queryFn: api.getSubcategories,
    staleTime: 60_000,
  });

  useEffect(() => {
    api.getPrices().then(initPrices).catch(console.error);
  }, []);

  useEffect(() => {
    const handlePricesUpdated    = ({ items }) => updatePrices(items);
    const handlePricesSync       = ({ items }) => initPrices(items);
    const handleTableStatusChanged = ({ tableId, status }) => {
      queryClient.setQueryData(['tables'], (old) =>
        old?.map((t) => (t.id === tableId ? { ...t, status } : t)) ?? old
      );
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
    };
    const handleOrderUpdated = () => {
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
    };
    const handleOrdersChanged = () => {
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
    };
    const handleCrashStarted = () => {
      setCrashActive(true);
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
    };
    const handleCrashEnded = () => {
      setCrashActive(false);
      setCrashElapsed(0);
    };
    // 新規注文明細が入ったらレジ画面でも通知音を鳴らす（キッチンと同じ検知）
    const handleKitchenNewItem = () => { playNotification(); };
    // 価格リセット(寄り付き market_open)実行で「本日の価格リセット未実施」バッジを即消す
    const handleMarketOpen = () => { queryClient.invalidateQueries({ queryKey: ['system-settings'] }); };
    // テーブルの追加/アーカイブ/配置保存(tables:changed)で一覧を即時再取得（10秒ポーリングを待たない）
    const handleTablesChanged = () => { queryClient.invalidateQueries({ queryKey: ['tables'] }); };
    // 2026-12-04（重大①）: 再接続したら価格を取り直す。サーバは接続時に価格を送らないため、切断中の
    // prices:updated / prices:sync を取りこぼすと、カードの表示と即会計の請求単価（価格ストア）が古いままになる。
    // 暴落の開始・解除や価格リセットの通知も取りこぼし得るので、商品データ（暴落中表示の判定元）と設定も取り直す。
    // 初回接続でも呼ばれるが、取得が1回増えるだけで害はない（OrderPanel/BoardPage/KitchenPage/TablePage と同じく 'connect' で拾う）。
    const handleReconnect = () => {
      api.getPrices().then(initPrices).catch(console.error);
      queryClient.invalidateQueries({ queryKey: ['menu-staff'] });
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
    };

    socket.on('prices:updated',       handlePricesUpdated);
    socket.on('prices:sync',          handlePricesSync);
    socket.on('table:status_changed', handleTableStatusChanged);
    socket.on('order:updated',        handleOrderUpdated);
    socket.on('orders:changed',       handleOrdersChanged);
    socket.on('crash:started',        handleCrashStarted);
    socket.on('crash:ended',          handleCrashEnded);
    socket.on('kitchen:new_item',     handleKitchenNewItem);
    socket.on('market:open',          handleMarketOpen);
    socket.on('tables:changed',       handleTablesChanged);
    socket.on('connect',              handleReconnect);

    return () => {
      socket.off('prices:updated',       handlePricesUpdated);
      socket.off('prices:sync',          handlePricesSync);
      socket.off('table:status_changed', handleTableStatusChanged);
      socket.off('order:updated',        handleOrderUpdated);
      socket.off('orders:changed',       handleOrdersChanged);
      socket.off('crash:started',        handleCrashStarted);
      socket.off('crash:ended',          handleCrashEnded);
      socket.off('kitchen:new_item',     handleKitchenNewItem);
      socket.off('market:open',          handleMarketOpen);
      socket.off('tables:changed',       handleTablesChanged);
      socket.off('connect',              handleReconnect);
    };
  }, []);

  // AudioContextのキープアライブ（タブ非表示中の自動サスペンド防止）。KitchenPage と同じ仕組み。
  useEffect(() => {
    const keepAliveId = setInterval(() => {
      try {
        const ctx = getAudioCtx();
        if (ctx.state !== 'running') return;
        const osc  = ctx.createOscillator();
        const gain = ctx.createGain();
        osc.connect(gain);
        gain.connect(ctx.destination);
        gain.gain.value = 0.0001;
        osc.frequency.value = 20;
        osc.start();
        osc.stop(ctx.currentTime + 0.05);
      } catch { /* noop */ }
    }, 15_000);
    return () => clearInterval(keepAliveId);
  }, []);

  const handleSelectTable = (table) => {
    setSelectedTable((prev) => (prev?.id === table.id ? null : table));
  };

  const REFRESH_ON_ENTER = new Set(['pos', 'reports', 'receipts', 'close']);

  const handleSetView = (nextView) => {
    // 商品管理(menu)離脱時に menu 系を無効化(categories は menu へ統合済みで単独 view は無し)
    if (view === 'menu') {
      queryClient.invalidateQueries({ queryKey: ['menu-staff'] });
      queryClient.invalidateQueries({ queryKey: ['categories-staff'] });
      queryClient.invalidateQueries({ queryKey: ['subcategories'] });
    }
    if (view === 'tables') {
      queryClient.invalidateQueries({ queryKey: ['tables'] });
    }
    if (REFRESH_ON_ENTER.has(nextView)) {
      queryClient.invalidateQueries({ queryKey: ['tables'] });
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
      queryClient.invalidateQueries({ queryKey: ['system-settings'] });
    }
    // システム管理以外へ移動するときはディープリンク指定を解除(次回のサイドバー遷移は既定タブ)
    if (nextView !== 'system') setSystemTab(null);
    setView(nextView);
    if (nextView !== 'pos') setSelectedTable(null);
  };

  const currentTable = selectedTable
    ? tables.find((t) => t.id === selectedTable.id) ?? selectedTable
    : null;

  const currentNav = NAV_GROUPS.flatMap((g) => g.items).find((n) => n.id === view);

  return (
    <div className="app-shell flex h-[100dvh] bg-canvas overflow-hidden">
      {/* ─── サイドバー(折りたたみ⇄展開・iPad横向き対応) ─── */}
      <Sidebar
        navGroups={NAV_GROUPS}
        view={view}
        onSelect={handleSetView}
        open={navOpen}
        onToggle={toggleNav}
      />

      {/* ─── メインコンテンツ ─── */}
      <div className="flex-1 flex flex-col overflow-hidden">
        {/* コンテンツヘッダー */}
        <header className="ui-pad bg-surface border-b border-line px-4 py-2.5 flex items-center justify-between gap-3 flex-shrink-0">
          <div className="flex items-center gap-2.5 min-w-0">
            <span className="text-primary-600 w-5 h-5 flex-shrink-0 [&>svg]:w-full [&>svg]:h-full">{currentNav?.icon}</span>
            <div className="min-w-0">
              <h1 className="font-bold text-heading text-base leading-tight truncate">{currentNav?.label}</h1>
              <p className="text-2xs text-muted truncate">{currentNav?.desc}</p>
            </div>
          </div>
          <div className="flex items-center gap-2 flex-shrink-0">
            {!connected && (
              <span
                className="inline-flex items-center gap-1.5 px-2.5 h-8 rounded-lg border border-amber-200 bg-amber-50 text-xs font-semibold text-amber-700 whitespace-nowrap"
                title="再接続中…（一部の更新が遅れています）"
              >
                <span className="w-2 h-2 rounded-full bg-amber-500 animate-pulse flex-shrink-0" />
                再接続中…
              </span>
            )}
            {crashActive && (
              <button
                type="button"
                onClick={() => { setSystemTab('pricing'); handleSetView('system'); }}
                title="暴落設定へ移動（プライシング）"
                className="inline-flex items-center gap-1.5 px-2.5 h-8 rounded-lg border border-red-200 bg-red-50 text-red-700 hover:bg-red-100 transition-colors cursor-pointer whitespace-nowrap"
              >
                <span className="w-2 h-2 rounded-full bg-red-500 animate-pulse flex-shrink-0" />
                <span className="text-xs font-bold">暴落実行中</span>
                <span className="text-xs font-mono text-red-500 tabular-nums">
                  {String(Math.floor(crashElapsed / 3600)).padStart(2, '0')}:{String(Math.floor((crashElapsed % 3600) / 60)).padStart(2, '0')}:{String(crashElapsed % 60).padStart(2, '0')}
                </span>
              </button>
            )}
            {settings?.is_trading_night && !settings?.market_reset_done && (
              <button
                type="button"
                onClick={() => { setSystemTab('pricing'); handleSetView('system'); }}
                title="本日の価格リセット（寄り付き）がまだ実施されていません。プライシング画面で実行してください。"
                className="inline-flex items-center gap-1.5 px-2.5 h-8 rounded-lg border border-red-200 bg-red-50 text-red-700 hover:bg-red-100 transition-colors cursor-pointer whitespace-nowrap"
              >
                <span className="w-2 h-2 rounded-full bg-red-500 animate-pulse flex-shrink-0" />
                <span className="text-xs font-bold">本日の価格リセット未実施</span>
              </button>
            )}
          </div>
        </header>

        {/* 2026-12-10: 切断が1分続いたら大きな案内（メイン機が落ちたことに気付き、予備機への切り替えへ進めるように）。
            ヘッダの小さな「再接続中…」はそのまま残す */}
        {/* 2026-12-10: このプロジェクトは `* { margin: 0; padding: 0 }`（index.css・レイヤー外）が Tailwind の余白を
            打ち消すため、margin は使わず、外側の枠に .ui-pad を付けて padding で余白を作る（.ui-pad 配下だけ padding が効く） */}
        {showLongDisconnect && (
          <div className="ui-pad px-4 py-3 flex-shrink-0">
            <div role="alert" className="flex items-start gap-3 p-4 bg-red-50 border border-red-200 text-red-800 rounded-lg text-lg font-bold">
              メイン機とつながりません。手順書を見て、切り替えページを開いてください
            </div>
          </div>
        )}

        {/* view単位のエラーバウンダリ: 1画面の描画例外が全レジをリロードしないよう局所化 */}
        <PanelBoundary key={view} name={view}>

        {view === 'pos' && (
          <div className="flex flex-1 overflow-hidden">
            <div className={`${currentTable ? 'hidden sm:block sm:flex-1' : 'flex-1'} overflow-y-auto pr-2`}>
              <TableGrid
                tables={tables}
                openOrders={openOrders}
                selectedTableId={currentTable?.id}
                onSelectTable={handleSelectTable}
                settings={settings}
              />
            </div>
            {currentTable && (
              <div className="w-full sm:w-80 md:w-96 flex-shrink-0 border-l border-slate-200 flex flex-col overflow-hidden">
                <OrderPanel
                  table={currentTable}
                  menuItems={menuItems}
                  categories={categories}
                  subcategories={subcategories}
                  onClose={() => setSelectedTable(null)}
                  settings={settings}
                  tables={tables}
                  openOrders={openOrders}
                  onMoved={(newTable) => setSelectedTable(newTable)}
                />
              </div>
            )}
          </div>
        )}

        {view === 'immediate'  && (
          <div className="flex flex-1 overflow-hidden">
            <ImmediateCheckoutPanel
              menuItems={menuItems}
              categories={categories}
              subcategories={subcategories}
            />
          </div>
        )}
        {view === 'tables'     && <div className="flex-1 overflow-y-auto"><TableManager /></div>}
        {view === 'menu'       && <div className="flex-1 overflow-y-auto"><MenuAdminView /></div>}
        {view === 'reports'    && <div className="flex-1 overflow-y-auto"><ReportsPage inline /></div>}
        {view === 'receipts'   && <div className="flex-1 overflow-y-auto"><ReceiptsPage /></div>}
        {view === 'close'      && <div className="flex-1 flex flex-col overflow-hidden"><RegisterClosePage /></div>}
        {view === 'system'     && <div className="flex-1 overflow-y-auto"><SystemSettingsPage initialTab={systemTab} /></div>}
        {view === 'inventory'  && <div className="flex-1 overflow-y-auto"><InventoryPage /></div>}
        {view === 'recipes'    && <div className="flex-1 overflow-hidden flex flex-col"><RecipePage /></div>}
        {view === 'cost-report' && <div className="flex-1 overflow-y-auto"><CostPriceView /></div>}
        </PanelBoundary>
      </div>
      <ToastHost />
    </div>
  );
}
