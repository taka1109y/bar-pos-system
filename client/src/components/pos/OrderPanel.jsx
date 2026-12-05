import { useState, useEffect, useRef } from 'react';
import { yen } from '../../utils/format';
import { isLateNightNow } from '../../utils/lateNight';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import { newIdempotencyKey } from '../../utils/uuid';
import { useToastStore } from '../../store/useToastStore';
import socket from '../../socket';

// mutation 失敗の共通トースト(サイレント失敗防止)
const toastErr = (e) => useToastStore.getState().error(e?.message || '通信に失敗しました。もう一度お試しください。');
import MenuGrid from './MenuGrid';
import PaymentModal from './PaymentModal';
import CustomPriceModal from './CustomPriceModal';
import GuestCountPicker from './GuestCountPicker';
import ChoiceModal from './ChoiceModal';

// ── 確認モーダル ──────────────────────────────────────────
function ConfirmModal({ title, description, confirmLabel, confirmClass, onConfirm, onClose }) {
  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center z-50 fade-in">
      <div className="bg-surface rounded-xl p-6 w-80 shadow-xl pop-in border border-line">
        <h3 className="text-sm font-bold text-heading mb-2">{title}</h3>
        {description && <p className="text-xs text-muted leading-relaxed">{description}</p>}
        <div className="flex gap-2.5 mt-5">
          <button
            onClick={onClose}
            className="flex-1 py-2.5 bg-surface-sunken hover:bg-surface-hover text-body text-sm font-medium rounded-lg transition-colors"
          >
            キャンセル
          </button>
          <button
            onClick={onConfirm}
            className={`flex-1 py-2.5 text-white text-sm font-bold rounded-xl transition-colors ${confirmClass}`}
          >
            {confirmLabel}
          </button>
        </div>
      </div>
    </div>
  );
}

// ── 人数変更モーダル ──────────────────────────────────────
function GuestCountModal({ currentCount, onSelect, onClose, isPending }) {
  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center z-50 fade-in">
      <div className="bg-surface rounded-xl p-5 w-72 shadow-xl border border-line">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-bold text-heading">人数を変更</h3>
          <button onClick={onClose}
            className="w-7 h-7 flex items-center justify-center rounded-lg text-faint hover:bg-surface-sunken transition-colors">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
        <GuestCountPicker currentCount={currentCount} onSelect={onSelect} disabled={isPending} />
        {isPending && <p className="text-xs text-faint text-center mt-3">更新中...</p>}
      </div>
    </div>
  );
}

// ── 常連客の名前の編集モーダル ────────────────────────────
// 保存（空で保存すると名前を消すのと同じ）・名前を消す（名前があるときだけ）・閉じる
function CustomerNameModal({ currentName, onSave, onClose, isPending }) {
  const [value, setValue] = useState(currentName ?? '');
  // 確定キーで保存する。日本語変換の確定（isComposing・keyCode 229）では保存しない
  const handleKeyDown = (e) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    if (!isPending) onSave(value);
  };
  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center z-50 fade-in">
      <div className="bg-surface rounded-xl p-5 w-72 shadow-xl border border-line">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-bold text-heading">お名前</h3>
          <button onClick={onClose} aria-label="閉じる"
            className="w-7 h-7 flex items-center justify-center rounded-lg text-faint hover:bg-surface-sunken transition-colors">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
        <label className="block leading-normal">
          <span className="block text-xs font-bold text-muted mb-1">お名前（20文字まで）</span>
          <input
            type="text" maxLength={20} autoFocus autoComplete="off"
            value={value}
            onChange={(e) => setValue(e.target.value)}
            onKeyDown={handleKeyDown}
            placeholder="常連さんの名前"
            className="w-full bg-surface border border-line-strong rounded-lg px-3 py-2 text-heading text-base focus:outline-none focus:ring-2 focus:ring-primary-500/50 focus:border-primary-500 caret-primary-500"
          />
        </label>
        <div className="flex gap-2 mt-4">
          {currentName && (
            <button onClick={() => onSave('')} disabled={isPending}
              className="flex-1 py-2.5 bg-surface-sunken hover:bg-surface-hover text-body text-sm font-medium rounded-lg transition-colors disabled:opacity-50">
              名前を消す
            </button>
          )}
          <button onClick={() => onSave(value)} disabled={isPending}
            className="flex-1 py-2.5 bg-primary-500 hover:bg-primary-700 text-white text-sm font-bold rounded-lg transition-colors disabled:opacity-50">
            保存
          </button>
        </div>
        {isPending && <p className="text-xs text-faint text-center mt-3">更新中...</p>}
      </div>
    </div>
  );
}

function TableMoveModal({ currentTableId, tables, openOrders, onSelect, onClose, isPending }) {
  const occupiedIds = new Set(openOrders.map((o) => o.table_id));
  const available = tables.filter((t) => t.id !== currentTableId && !occupiedIds.has(t.id));
  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center z-50 fade-in">
      <div className="bg-surface rounded-xl p-5 w-96 shadow-xl border border-line">
        <div className="flex items-center justify-between mb-4">
          <h3 className="text-sm font-bold text-heading">テーブル変更（移動先を選択）</h3>
          <button onClick={onClose}
            className="w-7 h-7 flex items-center justify-center rounded-lg text-faint hover:bg-surface-sunken transition-colors">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
        {available.length === 0 ? (
          <p className="text-sm text-muted text-center py-8">空きテーブルがありません</p>
        ) : (
          <div className="grid grid-cols-3 gap-2 max-h-72 overflow-y-auto">
            {available.map((t) => (
              <button
                key={t.id}
                onClick={() => onSelect(t.id)}
                disabled={isPending}
                className="flex flex-col items-center justify-center gap-1 px-2 py-3 rounded-xl border border-line bg-surface-sunken hover:bg-primary-50 hover:border-primary-300 transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
              >
                <span className="text-[10px] font-bold uppercase tracking-wider text-faint">
                  {t.table_type === 'counter' ? 'カウンター' : 'テーブル'}
                </span>
                <span className="text-sm font-bold text-heading text-center leading-tight">{t.name}</span>
              </button>
            ))}
          </div>
        )}
        {isPending && <p className="text-xs text-faint text-center mt-3">移動中...</p>}
      </div>
    </div>
  );
}

// ── テーブル合算モーダル（統合元＝別の使用中テーブルを選ぶ） ──────
function TableMergeModal({ currentTableId, tables, openOrders, onSelect, onClose, isPending }) {
  // 自テーブル以外の使用中（openあり・即会計以外）テーブルを統合元候補として列挙
  const sources = openOrders
    .filter((o) => o.table_id !== currentTableId)
    .map((o) => tables.find((t) => t.id === o.table_id))
    .filter((t) => t && t.table_type !== 'immediate');
  return (
    <div className="fixed inset-0 bg-slate-900/40 flex items-center justify-center z-50 fade-in">
      <div className="bg-surface rounded-xl p-5 w-96 shadow-xl border border-line">
        <div className="flex items-center justify-between mb-2">
          <h3 className="text-sm font-bold text-heading">テーブル合算（統合するテーブルを選択）</h3>
          <button onClick={onClose}
            className="w-7 h-7 flex items-center justify-center rounded-lg text-faint hover:bg-surface-sunken transition-colors">
            <svg width="14" height="14" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
        <p className="text-xs text-muted mb-4">選んだテーブルの注文をこのテーブルにまとめ、選んだ側は空席に戻ります。</p>
        {sources.length === 0 ? (
          <p className="text-sm text-muted text-center py-8">合算できる使用中テーブルがありません</p>
        ) : (
          <div className="grid grid-cols-3 gap-2 max-h-72 overflow-y-auto">
            {sources.map((t) => (
              <button
                key={t.id}
                onClick={() => onSelect(t.id)}
                disabled={isPending}
                className="flex flex-col items-center justify-center gap-1 px-2 py-3 rounded-xl border border-line bg-surface-sunken hover:bg-primary-50 hover:border-primary-300 transition-all active:scale-95 disabled:opacity-50 cursor-pointer"
              >
                <span className="text-[10px] font-bold uppercase tracking-wider text-faint">
                  {t.table_type === 'counter' ? 'カウンター' : 'テーブル'}
                </span>
                <span className="text-sm font-bold text-heading text-center leading-tight">{t.name}</span>
              </button>
            ))}
          </div>
        )}
        {isPending && <p className="text-xs text-faint text-center mt-3">合算中...</p>}
      </div>
    </div>
  );
}

// ── 価格・商品名編集モーダル（時価商品用） ──────────────────
// ── メインコンポーネント ──────────────────────────────────
export default function OrderPanel({ table, menuItems, categories, subcategories = [], onClose, settings, tables = [], openOrders = [], onMoved }) {
  const queryClient = useQueryClient();
  const [showPayment,    setShowPayment]    = useState(false);
  const [pendingAction,  setPendingAction]  = useState(null);
  const [showGuestModal, setShowGuestModal] = useState(false);
  const [showTableModal, setShowTableModal] = useState(false);
  const [showMergeModal, setShowMergeModal] = useState(false);
  const [priceEditItem,  setPriceEditItem]  = useState(null);
  const [choiceItem,     setChoiceItem]     = useState(null);
  // 常連客の名前: 空席画面で入力途中の名前（卓ごと。下で卓の切り替え・伝票の作成のときに捨てる）と、名前の編集画面の表示
  const [nameDraft,      setNameDraft]      = useState({ tableId: table.id, value: '' });
  const [showNameModal,  setShowNameModal]  = useState(false);

  // 深夜境界（例22:00）をまたいでも合計金額を追従させるための1分ごとの再レンダー
  const [, setMinuteTick] = useState(0);
  useEffect(() => {
    const id = setInterval(() => setMinuteTick((n) => n + 1), 60_000);
    return () => clearInterval(id);
  }, []);

  const orderKey = ['order', table.id];

  const { data: order, isLoading } = useQuery({
    queryKey: orderKey,
    queryFn: () => api.getOrderByTable(table.id),
    refetchInterval: 10_000, // socket 取りこぼし時の保険(切断中も定期同期)
  });
  // 暴落中カードの残り時間表示用(crash_ends_at)
  const { data: sysSettings } = useQuery({ queryKey: ['system-settings'], queryFn: api.getSystemSettings, staleTime: 60_000 });

  // 入力途中の名前は、卓が変わったとき・この卓に伝票ができたときに捨てる。
  // 伝票画面は卓を切り替えても同じ部品が使い回される（POSPage の OrderPanel に key が無い）ので、
  // 前の卓や前のお客の名前が次の伝票に付かないようにする（描画中に前回と比べて直す、React の推奨パターン）
  if (nameDraft.tableId !== table.id || (order && nameDraft.value !== '')) {
    if (nameDraft.tableId !== table.id) setShowNameModal(false);
    setNameDraft({ tableId: table.id, value: '' });
  }
  const customerName = nameDraft.tableId === table.id && !order ? nameDraft.value : '';
  const setCustomerName = (value) => setNameDraft({ tableId: table.id, value });
  // 名前欄の確定キー: 日本語変換の確定（isComposing・keyCode 229）は無視し、それ以外はキーボードを閉じるだけ（伝票は作らない）
  const handleNameKeyDown = (e) => {
    if (e.key !== 'Enter' || e.nativeEvent.isComposing || e.keyCode === 229) return;
    e.preventDefault();
    e.currentTarget.blur();
  };

  // 会計モーダル表示中フラグ(自端末の会計時に「他端末で会計済み」を誤表示しないため)
  const showPaymentRef = useRef(false);

  useEffect(() => {
    socket.emit('client:subscribe_table', { tableId: table.id });
    const handleOrderUpdated = (data) => {
      if (data.tableId === table.id) {
        queryClient.setQueryData(orderKey, (old) => ({
          ...(old ?? {}),
          id: data.orderId,
          table_id: table.id,
          items: data.items,
          total_amount: data.total,
          charge_amount: data.chargeAmount ?? old?.charge_amount,
          charge_per_person: data.chargePerPerson ?? old?.charge_per_person,
          guest_count: data.guestCount ?? old?.guest_count,
          // 常連客の名前は、名前が変わる配信（名前の変更・合算）にだけ入っている。キーが無い配信では手元の値を保つ
          // （null は「名前を消した」なので、?? で古い名前に戻さない）
          ...('customerName' in data ? { customer_name: data.customerName } : {}),
        }));
      }
    };
    // 他端末でこの伝票が会計/取消されたら、開いているパネルを閉じて通知(閉じた伝票への操作＝失敗を防止)
    const handleTableStatus = (data) => {
      if (data.tableId === table.id && data.status === 'available' && !showPaymentRef.current) {
        useToastStore.getState().push('この伝票は他の端末で会計/取消されました', 'info', 4000);
        onClose();
      }
    };
    const handleReconnect = () => {
      socket.emit('client:subscribe_table', { tableId: table.id });
      queryClient.invalidateQueries({ queryKey: orderKey });
    };
    socket.on('order:updated',        handleOrderUpdated);
    socket.on('table:status_changed', handleTableStatus);
    socket.on('connect',              handleReconnect);
    return () => {
      socket.emit('client:unsubscribe_table', { tableId: table.id });
      socket.off('order:updated',        handleOrderUpdated);
      socket.off('table:status_changed', handleTableStatus);
      socket.off('connect',              handleReconnect);
    };
  }, [table.id]);

  useEffect(() => { showPaymentRef.current = showPayment; }, [showPayment]);

  // 会計が完了するとサーバのopen注文が無くなり order は null になる。
  // 「会計完了」画面(PaymentResultModal)は PaymentModal の内部に描画されるため、
  // order を条件に描画していると会計直後の再取得(refetchInterval 10秒/フォーカス復帰)で
  // モーダルごと消えてしまう(=会計金額の画面がすぐ消える)。
  // 会計モーダルを開いている間は直前の伝票スナップショットを使い、
  // スタッフが閉じる操作をするまで表示を保持する。
  const lastOrderRef = useRef(null);
  useEffect(() => { if (order) lastOrderRef.current = order; }, [order]);

  const openOrderMutation = useMutation({
    // 常連客の名前（任意）も一緒に送る（承認済みの置き換え）。置き換える前の行:
    // 旧: mutationFn: (guestCount) => api.createOrder(table.id, guestCount ?? 1),
    mutationFn: (guestCount) => api.createOrder(table.id, guestCount ?? 1, customerName),
    onError: toastErr,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: orderKey }),
  });

  const addItemMutation = useMutation({
    mutationFn: ({ orderId, menu_item_id, unit_price, item_name, selected_option, selected_options, selected_option_counts, idempotency_key }) =>
      api.addOrderItem(orderId, { menu_item_id, quantity: 1, unit_price, item_name, selected_option, selected_options, selected_option_counts, idempotency_key }),
    // 冪等キーを操作単位で付与(自動リトライでも同一キー→サーバで二重明細防止)
    onMutate: (vars) => { if (vars && !vars.idempotency_key) vars.idempotency_key = newIdempotencyKey(); },
    onError: toastErr,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: orderKey }),
  });

  const updateItemMutation = useMutation({
    mutationFn: ({ orderId, itemId, quantity }) =>
      api.updateOrderItem(orderId, itemId, { quantity }),
    onError: toastErr,
    onSuccess: () => queryClient.invalidateQueries({ queryKey: orderKey }),
  });

  const updateGuestCountMutation = useMutation({
    mutationFn: (guestCount) => api.updateGuestCount(order.id, guestCount),
    onError: toastErr,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: orderKey });
      setShowGuestModal(false);
    },
  });

  // 常連客の名前を入れる・直す・消す（ヘッダの名前から）。失敗したら通知を出し、編集画面は開いたままにする
  const updateCustomerNameMutation = useMutation({
    mutationFn: (name) => api.updateCustomerName(order.id, name),
    onError: toastErr,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: orderKey });
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
      setShowNameModal(false);
    },
  });

  const updateTableMutation = useMutation({
    mutationFn: (tableId) => api.updateOrderTable(order.id, tableId),
    onError: toastErr,
    onSuccess: (updated) => {
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
      queryClient.invalidateQueries({ queryKey: orderKey });
      setShowTableModal(false);
      const newTable = tables.find((t) => t.id === updated.table_id);
      if (newTable && onMoved) onMoved(newTable);
    },
  });

  // テーブル合算（統合元テーブルの注文をこのテーブルへまとめ、統合元を解放）
  const mergeMutation = useMutation({
    mutationFn: (sourceTableId) => api.mergeOrders(order.id, sourceTableId),
    onError: toastErr,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
      queryClient.invalidateQueries({ queryKey: orderKey });
      setShowMergeModal(false);
    },
  });

  // 空オープンの取消（明細が無い誤オープンを会計せず解放）
  const cancelOrderMutation = useMutation({
    mutationFn: () => api.cancelEmptyOrder(order.id),
    onError: toastErr,
    onSuccess: () => {
      queryClient.invalidateQueries({ queryKey: ['orders-open'] });
      queryClient.removeQueries({ queryKey: orderKey });
      onClose();
    },
  });

  const handleSelectGuests = (count) => {
    openOrderMutation.mutate(count);
  };

  // ── 確認付きアクション ────────────────────────────────
  const handleAddItem = (menuItem) => {
    // 時価商品はタップ時に価格・商品名を入力させる
    if (menuItem.price_editable) {
      setPriceEditItem({
        menu_item_id: menuItem.id,
        defaultName:  menuItem.name,
        defaultPrice: Math.round(menuItem.current_price ?? menuItem.base_price ?? 0),
      });
      return;
    }
    // 質問が設定された商品はタップ時に選択肢を選ばせる
    if (menuItem.question_text) {
      setChoiceItem({
        menu_item_id: menuItem.id,
        title:        menuItem.question_text,
        choices:      menuItem.question_choices || [],
        allowMultiple: !!menuItem.question_allow_multiple,
        allowQuantity: !!menuItem.question_allow_quantity,
      });
      return;
    }
    setPendingAction({
      label:        '追加する',
      confirmClass: 'bg-primary-500 hover:bg-primary-700',
      title:        `「${menuItem.name}」を追加しますか？`,
      description:  `${table.name} の注文に追加します。`,
      onConfirm: () => {
        addItemMutation.mutate({ orderId: order.id, menu_item_id: menuItem.id });
      },
    });
  };

  const handleQtyIncrease = (item) => {
    // 時価商品はもう1品追加するときも価格・商品名を入力させる
    const menuItem = menuItems.find((m) => m.id === item.menu_item_id);
    if (menuItem?.price_editable) {
      setPriceEditItem({
        menu_item_id: item.menu_item_id,
        defaultName:  item.item_name,
        defaultPrice: Math.round(item.unit_price),
      });
      return;
    }
    // 質問が設定された商品はもう1品追加するときも選び直させる
    if (menuItem?.question_text) {
      setChoiceItem({
        menu_item_id: item.menu_item_id,
        title:        menuItem.question_text,
        choices:      menuItem.question_choices || [],
        allowMultiple: !!menuItem.question_allow_multiple,
        allowQuantity: !!menuItem.question_allow_quantity,
      });
      return;
    }
    // 現在価格で新規追加（価格が変わっていれば別行、同じなら既存行に積む）
    setPendingAction({
      label:        '追加する',
      confirmClass: 'bg-primary-500 hover:bg-primary-700',
      title:        `「${item.item_name}」をもう1杯追加しますか？`,
      description:  '注文時の現在価格で追加されます。',
      onConfirm: () => {
        addItemMutation.mutate({ orderId: order.id, menu_item_id: item.menu_item_id });
      },
    });
  };

  const handleQtyDecrease = (item) => {
    const isDelete = item.quantity === 1;
    setPendingAction({
      label:        isDelete ? '削除する' : '減らす',
      confirmClass: isDelete ? 'bg-red-600 hover:bg-red-700' : 'bg-primary-500 hover:bg-primary-700',
      title:        isDelete ? `「${item.item_name}」を削除しますか？` : `「${item.item_name}」を減らしますか？`,
      description:  isDelete ? '注文明細から取り除きます。' : `${item.quantity} → ${item.quantity - 1} に変更します。`,
      onConfirm: () => {
        updateItemMutation.mutate({ orderId: order.id, itemId: item.id, quantity: item.quantity - 1 });
      },
    });
  };

  const handleConfirm = () => {
    pendingAction?.onConfirm();
    setPendingAction(null);
  };

  const chargeAmt = parseFloat(order?.charge_amount) || 0;
  const itemsSubtotal = order?.items?.reduce((s, i) => s + i.quantity * i.unit_price, 0) ?? 0;
  // 深夜料金は会計画面(PaymentModal)と同じ式: items小計のみ×深夜率、チャージ除外、即会計テーブルは対象外
  const lnRate  = settings?.late_night_rate  ?? 0.10;
  const lnStart = settings?.late_night_start ?? 22;
  const lnEnd   = settings?.late_night_end   ?? 29;
  const lateNightAmt = (table.table_type !== 'immediate' && isLateNightNow(lnStart, lnEnd))
    ? Math.round(itemsSubtotal * lnRate) : 0;
  const total = itemsSubtotal + chargeAmt + lateNightAmt;

  // 会計モーダル(会計完了画面を含む)。会計後に order が null になっても
  // 直前のスナップショットで描画を維持し、閉じる操作まで消えないようにする。
  // ※描画「位置」も固定が必要: React は key の無い子要素を親内の位置(index)で照合するため、
  //   order=null で人数選択画面の分岐に切り替わった際に PaymentModal の位置が変わると
  //   アンマウント→再マウントされ、内部 state(会計完了画面 payResult)が消えてしまう。
  //   そのため両分岐とも Fragment の先頭(index 0)に {paymentModalEl} を置く。
  const paymentOrder   = order ?? lastOrderRef.current;
  const paymentModalEl = showPayment && paymentOrder ? (
    <PaymentModal
      order={paymentOrder}
      table={table}
      onClose={() => setShowPayment(false)}
      onPaid={() => {
        setShowPayment(false);
        onClose();
      }}
    />
  ) : null;

  // 注文なし（ローディング完了後）は人数選択画面を表示
  // ※会計直後もここに来るため、会計モーダルは必ず一緒に描画する(消えないように)
  if (!isLoading && !order) {
    return (
      <>
      {/* 会計モーダルは通常分岐と同じ位置(Fragment 先頭)に置き、分岐切替で再マウントされないようにする */}
      {paymentModalEl}
      <div className="flex flex-col flex-1 bg-surface overflow-hidden">
        {/* ヘッダー */}
        <div className="flex items-center justify-between px-5 py-4 border-b border-line bg-surface-sunken flex-shrink-0">
          <div>
            <h2 className="font-bold text-heading">{table.name}</h2>
          </div>
          <button
            onClick={onClose}
            className="w-11 h-11 flex items-center justify-center rounded-lg text-faint hover:text-body hover:bg-surface-sunken transition-colors"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>

        {/* 人数選択 */}
        <div className="flex-1 flex flex-col items-center justify-center p-6 gap-6">
          <div className="text-center">
            <p className="text-base font-bold text-heading mb-1">何名様ですか？</p>
            <p className="text-xs text-faint">人数に応じたチャージが設定されます</p>
          </div>

          {/* 常連客の名前（任意）。自動でフォーカスしない（タブレットのキーボードが人数ボタンを隠すため） */}
          <label className="block w-full leading-normal">
            <span className="block text-xs font-bold text-muted mb-1">お名前（任意・20文字まで）</span>
            <input
              type="text"
              maxLength={20}
              value={customerName}
              onChange={(e) => setCustomerName(e.target.value)}
              onKeyDown={handleNameKeyDown}
              placeholder="常連さんの名前"
              autoComplete="off"
              disabled={openOrderMutation.isPending}
              className="w-full bg-surface border border-line-strong rounded-lg px-3 py-2 text-heading text-base focus:outline-none focus:ring-2 focus:ring-primary-500/50 focus:border-primary-500 caret-primary-500 disabled:opacity-50"
            />
          </label>

          <div className="w-full">
            <GuestCountPicker onSelect={handleSelectGuests} disabled={openOrderMutation.isPending} />
          </div>

          {openOrderMutation.isPending && (
            <p className="text-xs text-faint">オーダーを作成中...</p>
          )}
        </div>
      </div>
      </>
    );
  }

  return (
    <>
    {/* 会計モーダルは人数選択分岐と同じ位置(Fragment 先頭)に置き、分岐切替で再マウントされないようにする */}
    {paymentModalEl}
    <div className="flex flex-col flex-1 bg-surface overflow-hidden">
      {/* ヘッダー */}
      <div className="flex items-center justify-between px-5 py-4 border-b border-line bg-surface-sunken flex-shrink-0">
        <div>
          <h2 className="font-bold text-heading">{table.name}</h2>
          {/* 常連客の名前（卓名の下）。押すと名前の編集画面。
              横幅は卓名の列に合わせる（w-0 min-w-full: 名前が長くても列を広げない。広げると右のボタンがパネルの外へ押し出され、×が押せなくなる）。
              長い名前は内側の span で … に切る（全体は編集画面と卓カードで見られる）。
              この画面は padding が効かず卓名が2行に折り返すことが多いので、名前の1行ぶん（約16px）ヘッダが高くなる。
              文字が小さいので押せる範囲は after 疑似要素で上下にだけ広げる（左右に広げると隣の「人数変更」の左端を奪う） */}
          {order && (
            <button
              type="button"
              onClick={() => setShowNameModal(true)}
              aria-label={order.customer_name ? `お名前を変更（${order.customer_name}）` : 'お名前を入れる'}
              className={`relative block w-0 min-w-full text-left text-xs cursor-pointer hover:underline after:absolute after:inset-x-0 after:-inset-y-1.5 after:content-[''] ${
                order.customer_name ? 'font-semibold text-body' : 'text-faint'
              }`}
            >
              <span className="block truncate">{order.customer_name || '＋名前'}</span>
            </button>
          )}
        </div>
        <div className="flex items-center gap-2">
          {order && (
            <button
              onClick={() => setShowGuestModal(true)}
              className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-primary-50 border border-primary-200 hover:bg-primary-100 transition-colors text-sm font-semibold text-primary-700 cursor-pointer"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/>
                <path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/>
              </svg>
              人数変更
              <span className="px-1.5 py-0.5 rounded bg-surface text-primary-700 text-xs font-bold">{order.guest_count}名</span>
            </button>
          )}
          {order && (
            <button
              onClick={() => setShowTableModal(true)}
              className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-primary-50 border border-primary-200 hover:bg-primary-100 transition-colors text-sm font-semibold text-primary-700 cursor-pointer"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <polyline points="17 1 21 5 17 9"/><path d="M3 11V9a4 4 0 0 1 4-4h14"/>
                <polyline points="7 23 3 19 7 15"/><path d="M21 13v2a4 4 0 0 1-4 4H3"/>
              </svg>
              テーブル変更
            </button>
          )}
          {order && (
            <button
              onClick={() => setShowMergeModal(true)}
              className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-primary-50 border border-primary-200 hover:bg-primary-100 transition-colors text-sm font-semibold text-primary-700 cursor-pointer"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <path d="M8 3H5a2 2 0 0 0-2 2v3"/><path d="M16 3h3a2 2 0 0 1 2 2v3"/>
                <path d="M12 8v8"/><polyline points="9 13 12 16 15 13"/>
              </svg>
              テーブル合算
            </button>
          )}
          {order && (order.items?.length ?? 0) === 0 && (
            <button
              onClick={() => setPendingAction({
                label: '取消する',
                confirmClass: 'bg-red-600 hover:bg-red-700',
                title: 'このテーブルのオープンを取消しますか？',
                description: '明細が無いオープンを取消して空席に戻します。',
                onConfirm: () => cancelOrderMutation.mutate(),
              })}
              className="flex items-center gap-2 px-4 py-2.5 rounded-lg bg-red-50 border border-red-200 hover:bg-red-100 transition-colors text-sm font-semibold text-red-600 cursor-pointer"
            >
              <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
                <polyline points="3 6 5 6 21 6"/><path d="M19 6l-1 14a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2L5 6"/>
              </svg>
              オープン取消
            </button>
          )}
          <button
            onClick={onClose}
            className="w-11 h-11 flex items-center justify-center rounded-lg text-faint hover:text-body hover:bg-surface-sunken transition-colors"
          >
            <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
      </div>

      {/* 常連客の名前の編集モーダル */}
      {showNameModal && order && (
        <CustomerNameModal
          currentName={order.customer_name}
          onSave={(name) => updateCustomerNameMutation.mutate(name)}
          onClose={() => setShowNameModal(false)}
          isPending={updateCustomerNameMutation.isPending}
        />
      )}

      {/* 人数変更モーダル */}
      {showGuestModal && (
        <GuestCountModal
          currentCount={order.guest_count}
          onSelect={(n) => updateGuestCountMutation.mutate(n)}
          onClose={() => setShowGuestModal(false)}
          isPending={updateGuestCountMutation.isPending}
        />
      )}

      {showTableModal && (
        <TableMoveModal
          currentTableId={table.id}
          tables={tables}
          openOrders={openOrders}
          onSelect={(tid) => updateTableMutation.mutate(tid)}
          onClose={() => setShowTableModal(false)}
          isPending={updateTableMutation.isPending}
        />
      )}

      {showMergeModal && (
        <TableMergeModal
          currentTableId={table.id}
          tables={tables}
          openOrders={openOrders}
          onSelect={(sid) => mergeMutation.mutate(sid)}
          onClose={() => setShowMergeModal(false)}
          isPending={mergeMutation.isPending}
        />
      )}

      {/* スクロールエリア */}
      <div className="flex-1 overflow-y-auto p-5 space-y-6 min-h-0">
        {/* メニューグリッド */}
        <div>
          <p className="text-[11px] font-bold text-faint uppercase tracking-widest mb-3">
            メニューから追加
          </p>
          <MenuGrid
            menuItems={menuItems}
            categories={categories}
            subcategories={subcategories}
            onAddItem={handleAddItem}
            crashEndsAt={sysSettings?.crash_ends_at}
          />
        </div>

        {/* 注文明細 */}
        {(order?.items?.length > 0 || chargeAmt > 0) && (
          <div>
            <p className="text-[11px] font-bold text-faint uppercase tracking-widest mb-3">
              注文明細
            </p>
            <div className="space-y-2">
              {/* チャージ行 */}
              {chargeAmt > 0 && (
                <div className="flex items-center gap-3 bg-amber-50 border border-amber-100 rounded-xl px-4 py-3">
                  <div className="flex-1 min-w-0">
                    <span className="text-sm text-body font-medium block">チャージ</span>
                    <span className="text-[11px] text-faint mt-0.5 block">
                      {order.guest_count}名 × ¥{yen(Math.floor(order.charge_per_person))}
                    </span>
                  </div>
                  <span className="text-sm font-bold text-amber-600 w-16 text-right flex-shrink-0">
                    ¥{yen(Math.floor(chargeAmt))}
                  </span>
                </div>
              )}
              {order.items.map((item) => {
                const sameNameItems = order.items.filter((i) => i.item_name === item.item_name);
                const hasPriceVariants = sameNameItems.length > 1;
                return (
                  <div
                    key={item.id}
                    className="flex items-center gap-3 bg-surface-sunken border border-line rounded-xl px-4 py-3"
                  >
                    <div className="flex-1 min-w-0">
                      <span className="text-sm text-body font-medium block truncate">
                        {item.item_name}
                      </span>
                      {item.selected_option && (
                        <span className="text-[11px] text-primary-600 font-medium mt-0.5 block">
                          → {item.selected_option}
                        </span>
                      )}
                      {hasPriceVariants && (
                        <span className="text-[11px] text-faint mt-0.5 block">
                          注文時 ¥{yen(item.unit_price)}
                        </span>
                      )}
                    </div>
                    {!hasPriceVariants && (
                      <span className="text-xs text-faint flex-shrink-0">
                        ¥{yen(item.unit_price)}
                      </span>
                    )}
                    <div className="flex items-center gap-1.5 flex-shrink-0">
                      <button
                        onClick={() => handleQtyDecrease(item)}
                        className="w-7 h-7 rounded-lg bg-slate-200 hover:bg-slate-300 text-body text-base font-bold flex items-center justify-center transition-colors"
                      >
                        −
                      </button>
                      <span className="w-7 text-center text-sm font-bold text-heading">
                        {item.quantity}
                      </span>
                      <button
                        onClick={() => handleQtyIncrease(item)}
                        className="w-7 h-7 rounded-lg bg-primary-500 hover:bg-primary-700 text-white text-base font-bold flex items-center justify-center transition-colors"
                      >
                        +
                      </button>
                    </div>
                    <span className="text-sm font-bold text-primary-600 w-16 text-right flex-shrink-0">
                      ¥{yen((item.quantity * item.unit_price))}
                    </span>
                  </div>
                );
              })}
            </div>
          </div>
        )}
      </div>

      {/* フッター */}
      <div className="px-5 pt-5 pb-20 border-t border-line bg-surface-sunken space-y-3 flex-shrink-0">
        <div className="flex justify-between items-center">
          <span className="text-sm text-muted font-medium">合計金額</span>
          <span className="text-2xl font-black text-heading">¥{yen(total)}</span>
        </div>

        <button
          onClick={() => setShowPayment(true)}
          className="w-full py-6 bg-emerald-600 hover:bg-emerald-700 active:bg-emerald-800 text-white font-black rounded-xl transition-colors shadow-sm text-lg"
        >
          会計する
        </button>
      </div>

      {pendingAction && (
        <ConfirmModal
          title={pendingAction.title}
          description={pendingAction.description}
          confirmLabel={pendingAction.label}
          confirmClass={pendingAction.confirmClass}
          onConfirm={handleConfirm}
          onClose={() => setPendingAction(null)}
        />
      )}

      {priceEditItem && (
        <CustomPriceModal
          defaultName={priceEditItem.defaultName}
          defaultPrice={priceEditItem.defaultPrice}
          isPending={addItemMutation.isPending}
          onConfirm={(name, price) => {
            addItemMutation.mutate({
              orderId: order.id,
              menu_item_id: priceEditItem.menu_item_id,
              unit_price: price,
              item_name: name,
            });
            setPriceEditItem(null);
          }}
          onClose={() => setPriceEditItem(null)}
        />
      )}

      {choiceItem && (
        <ChoiceModal
          title={choiceItem.title}
          choices={choiceItem.choices}
          allowMultiple={choiceItem.allowMultiple}
          allowQuantity={choiceItem.allowQuantity}
          onConfirm={(chosen) => {
            const payload = choiceItem.allowQuantity
              ? { selected_option_counts: chosen.map((c) => ({ label: c.label, count: c.count })) }
              : choiceItem.allowMultiple
                ? { selected_options: chosen.map((c) => c.label) }
                : { selected_option: chosen[0].label };
            addItemMutation.mutate({
              orderId: order.id,
              menu_item_id: choiceItem.menu_item_id,
              ...payload,
            });
            setChoiceItem(null);
          }}
          onClose={() => setChoiceItem(null)}
        />
      )}

      {/* ※{paymentModalEl} は Fragment 先頭へ移動(二重描画防止のためここでは描画しない) */}
    </div>
    </>
  );
}
