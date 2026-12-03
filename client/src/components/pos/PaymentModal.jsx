import { useState, useRef } from 'react';
import { yen } from '../../utils/format';
import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import { isLateNightNow } from '../../utils/lateNight';
import { newIdempotencyKey } from '../../utils/uuid';

const PAYMENT_METHODS = [
  { id: 'cash',   label: '現金' },
  { id: 'card',   label: 'カード' },
  { id: 'emoney', label: '電子マネー' },
];

// ── テンキー ──────────────────────────────────────────────
function Numpad({ value, onChange, onConfirm, exactAmount }) {
  const handleKey = (key) => {
    if (key === 'C')    { onChange(''); return; }
    if (key === '残額') { onChange(String(exactAmount)); return; }
    if (key === '決定') { onConfirm(); return; }
    const next = (value + key).replace(/^0+/, '') || '0';
    if (next.length > 8) return;
    onChange(next);
  };

  // キー高は可変(44〜56px)。画面が低い端末(iPad横向き等)では段が縮み、
  // 5段すべてが会計ボタンに隠れず表示される。余裕がある画面では従来どおり 56px。
  // 親(縦flex)の余り高さに合わせて伸縮するため、ルートは flex(基準高 19rem=従来サイズ) + min/max 高で挟む
  // (min = 5段×44px + 隙間4×6px = 244px / max = 5段×56px + 24px = 304px)。
  // ※基準高(flex-basis)を 19rem にしているのは、親の高さが内容依存(即会計パネル)でも
  //   余裕がある限り従来の 56px キーで描画されるようにするため(flex-1 だと 44px に縮んでしまう)。
  const digitBtn = (label) => (
    <button
      key={label}
      type="button"
      onClick={() => handleKey(label)}
      className="h-full min-h-11 max-h-14 rounded-xl text-base font-bold bg-surface border border-line hover:bg-surface-sunken hover:border-line-strong text-heading shadow-sm transition-all active:scale-95"
    >
      {label}
    </button>
  );

  return (
    <div className="flex flex-col gap-1.5 flex-[1_1_19rem] min-h-[15.25rem] max-h-[19rem]">
      <div className="grid grid-cols-3 gap-1.5 flex-1 min-h-0">
        <button type="button" onClick={() => handleKey('C')}
          className="h-full min-h-11 max-h-14 rounded-xl text-base font-bold bg-surface-sunken hover:bg-surface-hover text-body transition-all active:scale-95">
          C
        </button>
        <button type="button" onClick={() => handleKey('残額')}
          className="col-span-2 h-full min-h-11 max-h-14 rounded-xl text-base font-bold bg-amber-50 hover:bg-amber-100 text-amber-700 border border-amber-200 transition-all active:scale-95">
          残額
        </button>
      </div>
      <div className="grid grid-cols-3 gap-1.5 flex-1 min-h-0">{['7','8','9'].map(digitBtn)}</div>
      <div className="grid grid-cols-3 gap-1.5 flex-1 min-h-0">{['4','5','6'].map(digitBtn)}</div>
      <div className="grid grid-cols-3 gap-1.5 flex-1 min-h-0">{['1','2','3'].map(digitBtn)}</div>
      <div className="grid grid-cols-3 gap-1.5 flex-1 min-h-0">
        {['0','00'].map(digitBtn)}
        <button type="button" onClick={() => handleKey('決定')}
          className="h-full min-h-11 max-h-14 rounded-xl text-base font-bold bg-primary-600 hover:bg-primary-700 text-white transition-all active:scale-95 shadow-sm">
          決定
        </button>
      </div>
    </div>
  );
}

// ── 割引登録サブモーダル ──────────────────────────────────
export function DiscountModal({ subtotal, discountType, discountInput, onTypeChange, onInputChange, onApply, onClose }) {
  const tempNum = parseFloat(discountInput) || 0;
  const preview = discountType === 'amount'
    ? Math.min(tempNum, subtotal)
    : Math.round(subtotal * Math.min(tempNum, 100) / 100);

  return (
    <div className="absolute inset-0 bg-slate-900/40 flex items-center justify-center z-10 rounded-xl">
      <div className="bg-surface rounded-xl w-80 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-line">
          <h3 className="text-sm font-bold text-heading">割引登録</h3>
          <button onClick={onClose}
            className="w-10 h-10 flex items-center justify-center rounded-lg text-faint hover:bg-surface-sunken transition-colors">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
        <div className="p-5 space-y-4">
          {/* タイプ */}
          <div className="flex rounded-lg border border-line overflow-hidden text-sm font-semibold">
            <button
              onClick={() => { onTypeChange('amount'); onInputChange(''); }}
              className={`flex-1 py-4 transition-colors ${discountType === 'amount' ? 'bg-primary-600 text-white' : 'bg-surface text-muted hover:bg-surface-sunken'}`}
            >値引額</button>
            <button
              onClick={() => { onTypeChange('rate'); onInputChange(''); }}
              className={`flex-1 py-4 transition-colors ${discountType === 'rate' ? 'bg-primary-600 text-white' : 'bg-surface text-muted hover:bg-surface-sunken'}`}
            >割引率</button>
          </div>
          {/* 入力 */}
          <div className="flex items-center border border-line rounded-lg overflow-hidden bg-surface-sunken focus-within:ring-2 focus-within:ring-primary-400">
            <span className="pl-4 text-faint text-sm">{discountType === 'amount' ? '¥' : ''}</span>
            <input
              type="number" min="0"
              max={discountType === 'rate' ? 100 : subtotal}
              value={discountInput}
              onChange={(e) => onInputChange(e.target.value)}
              placeholder="0"
              autoFocus
              className="flex-1 px-3 py-3 bg-transparent outline-none text-heading text-right text-lg font-bold"
            />
            <span className="pr-4 text-faint text-sm">{discountType === 'rate' ? '%' : ''}</span>
          </div>
          {/* プレビュー */}
          <div className="flex justify-between items-center px-1">
            <span className="text-sm text-muted">割引額プレビュー</span>
            <span className="text-xl font-black text-red-500">
              {preview > 0 ? `−¥${yen(preview)}` : '¥0'}
            </span>
          </div>
          {/* ボタン */}
          <div className="flex gap-2 pt-1">
            <button
              onClick={() => { onTypeChange('amount'); onInputChange(''); }}
              className="flex-1 py-4 text-sm font-medium bg-surface-sunken hover:bg-surface-hover text-body rounded-xl transition-colors"
            >クリア</button>
            <button
              onClick={onApply}
              className="flex-1 py-4 text-sm font-bold bg-primary-600 hover:bg-primary-700 text-white rounded-xl transition-colors"
            >適用</button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ── 金券サブモーダル ──────────────────────────────────────
export function GiftCertModal({ finalTotal, giftCertTotal, onAddCert, onClear, giftCertNoChange, onToggleNoChange, onApply, onClose }) {
  const effectiveGiftCert = giftCertNoChange
    ? Math.min(giftCertTotal, finalTotal)
    : giftCertTotal;
  const remaining  = Math.max(finalTotal - effectiveGiftCert, 0);
  const giftChange = !giftCertNoChange ? Math.max(giftCertTotal - finalTotal, 0) : 0;

  return (
    <div className="absolute inset-0 bg-slate-900/40 flex items-center justify-center z-10 rounded-xl">
      <div className="bg-surface rounded-xl w-80 shadow-2xl overflow-hidden">
        <div className="flex items-center justify-between px-5 py-4 border-b border-line">
          <h3 className="text-sm font-bold text-heading">金券</h3>
          <button onClick={onClose}
            className="w-10 h-10 flex items-center justify-center rounded-lg text-faint hover:bg-surface-sunken transition-colors">
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>
        <div className="p-5 space-y-4">
          {/* 金券追加 */}
          <div>
            <p className="text-[11px] font-semibold text-faint uppercase tracking-widest mb-2.5">金券を追加</p>
            <div className="flex gap-2">
              <button
                onClick={() => onAddCert(500)}
                className="flex-1 py-5 text-base font-bold bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 rounded-xl transition-all active:scale-95"
              >+ ¥500券</button>
              <button
                onClick={() => onAddCert(1000)}
                className="flex-1 py-5 text-base font-bold bg-emerald-50 hover:bg-emerald-100 text-emerald-700 border border-emerald-200 rounded-xl transition-all active:scale-95"
              >+ ¥1,000券</button>
            </div>
          </div>

          {/* 合計 */}
          <div className="bg-surface-sunken rounded-xl px-4 py-3 flex justify-between items-center">
            <span className="text-sm text-muted">金券合計</span>
            <span className="text-2xl font-black text-heading">¥{yen(giftCertTotal)}</span>
          </div>

          {/* 釣り有り / 無し */}
          <div>
            <p className="text-[11px] font-semibold text-faint uppercase tracking-widest mb-2.5">お釣り</p>
            <div className="flex rounded-lg border border-line overflow-hidden text-sm font-semibold">
              <button
                onClick={() => onToggleNoChange(false)}
                className={`flex-1 py-4 transition-colors ${!giftCertNoChange ? 'bg-primary-600 text-white' : 'bg-surface text-muted hover:bg-surface-sunken'}`}
              >釣り有り</button>
              <button
                onClick={() => onToggleNoChange(true)}
                className={`flex-1 py-4 transition-colors ${giftCertNoChange ? 'bg-primary-600 text-white' : 'bg-surface text-muted hover:bg-surface-sunken'}`}
              >釣り無し</button>
            </div>
          </div>

          {/* 計算結果 */}
          {giftCertTotal > 0 && (
            <div className="border border-line rounded-xl px-4 py-3 space-y-1.5">
              <div className="flex justify-between text-sm">
                <span className="text-muted">金券後残額</span>
                <span className={`font-semibold ${remaining > 0 ? 'text-heading' : 'text-emerald-600'}`}>
                  ¥{yen(remaining)}
                </span>
              </div>
              {giftChange > 0 && (
                <div className="flex justify-between text-sm">
                  <span className="text-muted">金券おつり</span>
                  <span className="font-semibold text-emerald-600">¥{yen(giftChange)}</span>
                </div>
              )}
            </div>
          )}

          {/* ボタン */}
          <div className="flex gap-2 pt-1">
            <button
              onClick={onClear}
              className="flex-1 py-4 text-sm font-medium bg-surface-sunken hover:bg-surface-hover text-body rounded-xl transition-colors"
            >クリア</button>
            <button
              onClick={onApply}
              className="flex-1 py-4 text-sm font-bold bg-primary-600 hover:bg-primary-700 text-white rounded-xl transition-colors"
            >適用</button>
          </div>
        </div>
      </div>
    </div>
  );
}

// ── 会計結果モーダル ──────────────────────────────────────
export function PaymentResultModal({ result, onClose }) {
  const methodLabel = { cash: '現金', card: 'カード', emoney: '電子マネー' };
  return (
    <div className="fixed inset-0 bg-slate-900/60 flex items-center justify-center z-[60] p-4">
      <div className="bg-surface rounded-2xl w-full max-w-sm shadow-2xl overflow-hidden">
        <div className="bg-emerald-500 px-6 py-5 text-center">
          <div className="w-12 h-12 bg-surface/20 rounded-full flex items-center justify-center mx-auto mb-2">
            <svg width="24" height="24" viewBox="0 0 24 24" fill="none" stroke="white" strokeWidth="2.5">
              <path d="M20 6L9 17l-5-5"/>
            </svg>
          </div>
          <p className="text-white font-bold text-lg">会計完了</p>
          <p className="text-emerald-100 text-sm mt-0.5">{result.tableName}</p>
        </div>

        <div className="px-6 py-4 space-y-3">
          <div className="flex justify-between text-sm">
            <span className="text-muted">滞在時間</span>
            <span className="font-semibold text-heading">{result.elapsedTime}</span>
          </div>

          <div className="border-t border-line" />

          <div className="space-y-1.5">
            <div className="flex justify-between text-sm">
              <span className="text-muted">商品合計</span>
              <span className="text-heading">¥{yen(result.itemsSubtotal)}</span>
            </div>
            {result.chargeAmount > 0 && (
              <div className="flex justify-between text-sm">
                <span className="text-muted">チャージ</span>
                <span className="text-heading">¥{yen(result.chargeAmount)}</span>
              </div>
            )}
            {result.lateNightAmount > 0 && (
              <div className="flex justify-between text-sm">
                <span className="text-amber-600">深夜料金</span>
                <span className="text-amber-600">+¥{yen(result.lateNightAmount)}</span>
              </div>
            )}
            {result.discountAmount > 0 && (
              <div className="flex justify-between text-sm">
                <span className="text-red-500">割引</span>
                <span className="text-red-500">−¥{yen(result.discountAmount)}</span>
              </div>
            )}
            {result.giftCertAmount > 0 && (
              <div className="flex justify-between text-sm">
                <span className="text-emerald-600">金券</span>
                <span className="text-emerald-600">−¥{yen(result.giftCertAmount)}</span>
              </div>
            )}
          </div>

          <div className="border-t border-line" />

          <div className="flex justify-between items-center">
            <span className="text-sm font-semibold text-body">お支払い金額</span>
            <span className="text-2xl font-black text-heading">¥{yen(result.finalTotal)}</span>
          </div>

          <div className="flex justify-between text-sm">
            <span className="text-muted">支払方法</span>
            <span className="font-semibold text-heading">
              {result.payments ? '分割' : (methodLabel[result.paymentMethod] ?? result.paymentMethod)}
            </span>
          </div>

          {/* 分割内訳 */}
          {result.payments && (
            <div className="border border-line rounded-lg px-4 py-2.5 space-y-1.5">
              {['cash', 'card', 'emoney'].filter((k) => result.payments[k] > 0).map((k) => (
                <div key={k} className="flex justify-between text-sm">
                  <span className="text-muted">{methodLabel[k]}</span>
                  <span className="font-semibold text-heading">¥{yen(result.payments[k])}</span>
                </div>
              ))}
            </div>
          )}

          {/* 分割で現金お預かりが超過した場合のおつり */}
          {result.payments && result.change > 0 && (
            <>
              <div className="flex justify-between text-sm">
                <span className="text-muted">お預かり（現金）</span>
                <span className="font-semibold text-heading">¥{yen(result.received)}</span>
              </div>
              <div className="flex justify-between text-sm">
                <span className="text-muted">おつり</span>
                <span className="font-bold text-heading">¥{yen(result.change)}</span>
              </div>
            </>
          )}

          {!result.payments && result.paymentMethod === 'cash' && (
            <>
              <div className="flex justify-between text-sm">
                <span className="text-muted">お預かり金額</span>
                <span className="font-semibold text-heading">¥{yen(result.received)}</span>
              </div>
              <div className="flex justify-between text-sm">
                <span className="text-muted">お釣り</span>
                <span className="font-bold text-heading">¥{yen(result.change)}</span>
              </div>
            </>
          )}
        </div>

        <div className="px-6 pb-5">
          <button
            onClick={onClose}
            className="w-full py-3 bg-slate-900 hover:bg-slate-800 text-white font-bold rounded-xl transition-colors"
          >
            閉じる
          </button>
        </div>
      </div>
    </div>
  );
}

// ── メインコンポーネント ─────────────────────────────────────
export default function PaymentModal({ order, table, onClose, onPaid }) {
  const queryClient = useQueryClient();

  // 支払い
  const [paymentMethod,    setPaymentMethod]    = useState('cash');
  const [showOtherPayment, setShowOtherPayment] = useState(false);
  const [receivedInput,    setReceivedInput]    = useState('');
  // 分割会計（複数支払い方法）
  const [splitMode,    setSplitMode]    = useState(false);
  const [splitAmounts, setSplitAmounts] = useState({ cash: 0, card: 0, emoney: 0 }); // 確定済み金額
  const [splitActive,  setSplitActive]  = useState('cash'); // テンキー入力対象の方法
  const [splitInput,   setSplitInput]   = useState('');     // 入力中バッファ（決定で確定）
  // メモ
  const [memo, setMemo] = useState('');
  // 割引 (modal用 temp state)
  const [discountType,  setDiscountType]  = useState('amount');
  const [discountInput, setDiscountInput] = useState('');
  const [showDiscountModal, setShowDiscountModal] = useState(false);
  const [savedDiscountType,  setSavedDiscountType]  = useState('amount');
  const [savedDiscountInput, setSavedDiscountInput] = useState('');
  // 金券 (modal用 temp state)
  const [giftCertTotal,    setGiftCertTotal]    = useState(0);
  const [giftCertNoChange, setGiftCertNoChange] = useState(false);
  const [showGiftCertModal,    setShowGiftCertModal]    = useState(false);
  const [tempGiftCertTotal,    setTempGiftCertTotal]    = useState(0);
  const [tempGiftCertNoChange, setTempGiftCertNoChange] = useState(false);
  // 会計結果
  const [payResult, setPayResult] = useState(null);

  // システム設定
  const { data: sysSettings } = useQuery({
    queryKey: ['system-settings'],
    queryFn: api.getSystemSettings,
    staleTime: 60_000,
  });
  const taxRate = sysSettings?.tax_rate        ?? 0.10;
  const lnRate  = sysSettings?.late_night_rate  ?? 0.10;
  const lnStart = sysSettings?.late_night_start ?? 22;
  const lnEnd   = sysSettings?.late_night_end   ?? 29;

  const isLateNight = isLateNightNow(lnStart, lnEnd);

  // ── 金額計算（全て税込み価格） ──
  const itemsSubtotal   = order.items.reduce((s, i) => s + i.quantity * i.unit_price, 0);
  const chargeAmount    = parseFloat(order.charge_amount) || 0;
  const subtotal        = itemsSubtotal + chargeAmount;
  // 深夜料金はアイテム小計のみに適用
  const lateNightAmount = isLateNight ? Math.round(itemsSubtotal * lnRate) : 0;
  const discountNum     = Math.max(0, parseFloat(savedDiscountInput) || 0); // 負値禁止(手入力の-値で総額が増えるのを防ぐ)
  const discountAmount  = savedDiscountType === 'amount'
    ? Math.min(discountNum, subtotal)
    : Math.round(subtotal * Math.min(discountNum, 100) / 100);
  const taxableBase = subtotal + lateNightAmount - discountAmount;
  // 内税計算（表示用のみ、合計には加算しない）
  const taxAmount   = Math.round(taxableBase * taxRate / (1 + taxRate));
  const finalTotal  = taxableBase;

  // 金券
  const effectiveGiftCert  = giftCertNoChange
    ? Math.min(giftCertTotal, finalTotal)
    : giftCertTotal;
  const remainingAfterGift = Math.max(finalTotal - effectiveGiftCert, 0);

  // 現金
  const isCash    = paymentMethod === 'cash';
  const received  = parseInt(receivedInput, 10) || 0;
  const totalPaid = received + effectiveGiftCert;
  const balance   = Math.max(finalTotal - totalPaid, 0);
  const change    = Math.max(totalPaid - finalTotal, 0);

  // 分割会計の計算（確定済み splitAmounts を集計。splitInput は入力中バッファ）
  const cashlessSum    = splitAmounts.card + splitAmounts.emoney;   // カード＋電子マネー（超過不可）
  const enteredSum     = splitAmounts.cash + cashlessSum;           // 入力済み合計（お預かり相当）
  const splitRemaining = Math.max(finalTotal - enteredSum, 0);      // 差額（未入力分）
  const splitChange    = Math.max(enteredSum - finalTotal, 0);      // おつり（現金の超過分）
  // 残額キー: active 方法に「残り全部」を充当（active の確定分を除いた残り）
  const splitFillValue = Math.max(finalTotal - (enteredSum - splitAmounts[splitActive]), 0);
  // 会計時の配分: 現金＝会計額−キャッシュレス、カード/電子マネーは入力額ちょうど
  const cashAlloc      = Math.max(finalTotal - cashlessSum, 0);

  // 経過時間
  const elapsedTime = (() => {
    if (!order.opened_at) return '--:--';
    // サーバ opened_at とクライアント時計の僅差による負値(-1:-1)を防ぐ
    const diff = Math.max(0, Date.now() - new Date(order.opened_at).getTime());
    const h = Math.floor(diff / 3_600_000);
    const m = Math.floor((diff % 3_600_000) / 60_000);
    return `${String(h).padStart(2, '0')}:${String(m).padStart(2, '0')}`;
  })();

  // 分割: 会計額ちょうどに配分（現金=cashAlloc）した金額>0の方法だけをAPIへ送る
  const splitAlloc = { cash: cashAlloc, card: splitAmounts.card, emoney: splitAmounts.emoney };
  const splitPayments = PAYMENT_METHODS
    .filter((m) => splitAlloc[m.id] > 0)
    .map((m) => ({ method: m.id, amount: splitAlloc[m.id] }));

  // 冪等キー: このモーダル1回分の会計で固定(自動リトライ・再タップでも同一キー→サーバで二重会計防止)
  const idemKeyRef = useRef(null);
  if (idemKeyRef.current === null) idemKeyRef.current = newIdempotencyKey();
  const [payError, setPayError] = useState('');

  const payMutation = useMutation({
    mutationFn: () => api.pay(order.id, splitMode
      ? { payments: splitPayments, discountAmount, memo: memo || null, idempotencyKey: idemKeyRef.current }
      : {
          paymentMethod,
          discountAmount,
          memo: memo || null,
          giftCertAmount:   effectiveGiftCert,
          giftCertNoChange,
          idempotencyKey:   idemKeyRef.current,
        }),
    onError: (e) => setPayError(e?.message || '会計に失敗しました。通信状態を確認してください。'),
    onSuccess: () => {
      setPayError('');
      queryClient.invalidateQueries({ queryKey: ['tables'] });
      setPayResult({
        tableName:       table.name,
        elapsedTime,
        itemsSubtotal,
        chargeAmount,
        lateNightAmount,
        discountAmount,
        giftCertAmount:  splitMode ? 0 : effectiveGiftCert,
        finalTotal,
        paymentMethod:   splitMode ? 'split' : paymentMethod,
        payments:        splitMode ? { ...splitAlloc } : null,
        received:        splitMode ? splitAmounts.cash : received,
        change:          splitMode ? splitChange : change,
      });
    },
  });

  const canPay = !payMutation.isPending && (
    splitMode
      ? (finalTotal > 0 && enteredSum >= finalTotal && cashlessSum <= finalTotal)
      : (isCash ? totalPaid >= finalTotal : true)
  );

  const handleConfirm = () => {
    if (canPay) { setPayError(''); payMutation.mutate(); }
  };

  // ── 分割会計操作 ──
  const switchSplitMode = (on) => {
    setSplitMode(on);
    setReceivedInput('');
    if (on) {
      setSplitAmounts({ cash: 0, card: 0, emoney: 0 });
      setSplitActive('cash');
      setSplitInput('');
      // 分割と金券は併用不可 → クリア
      setGiftCertTotal(0);
      setGiftCertNoChange(false);
    }
  };
  // 方法を選択 → 入力バッファを空にして上書き入力させる
  const selectSplitMethod = (m) => {
    setSplitActive(m);
    setSplitInput('');
  };
  const onSplitInput = (v) => setSplitInput(v);
  // 決定: 入力中の金額を選択中の方法に確定（空なら no-op）
  const commitSplit = () => {
    if (splitInput === '') return;
    setSplitAmounts((p) => ({ ...p, [splitActive]: parseInt(splitInput, 10) || 0 }));
    setSplitInput('');
  };
  // 分割の全方法をリセット
  const clearSplit = () => {
    setSplitAmounts({ cash: 0, card: 0, emoney: 0 });
    setSplitInput('');
  };

  // ── 割引モーダル操作 ──
  const openDiscountModal = () => {
    setDiscountType(savedDiscountType);
    setDiscountInput(savedDiscountInput);
    setShowDiscountModal(true);
  };
  const applyDiscount = () => {
    setSavedDiscountType(discountType);
    setSavedDiscountInput(discountInput);
    setShowDiscountModal(false);
  };
  const closeDiscountModal = () => {
    // 変更を破棄して閉じる
    setDiscountType(savedDiscountType);
    setDiscountInput(savedDiscountInput);
    setShowDiscountModal(false);
  };

  // ── 金券モーダル操作 ──
  const openGiftCertModal = () => {
    setTempGiftCertTotal(giftCertTotal);
    setTempGiftCertNoChange(giftCertNoChange);
    setShowGiftCertModal(true);
  };
  const applyGiftCert = () => {
    setGiftCertTotal(tempGiftCertTotal);
    setGiftCertNoChange(tempGiftCertNoChange);
    setShowGiftCertModal(false);
  };
  const closeGiftCertModal = () => {
    setShowGiftCertModal(false);
  };

  return (
    <>
    {payResult && <PaymentResultModal result={payResult} onClose={onPaid} />}
    <div className="fixed inset-0 bg-slate-900/50 flex items-center justify-center z-50 p-3">
      {/* 低い画面(iPad横向き等)では 88vh だと10キーが収まらないため、最低 640px(または画面いっぱい)まで使う */}
      <div className="relative bg-surface-sunken rounded-xl w-full max-w-5xl shadow-2xl border border-line flex flex-col h-[88vh] min-h-[min(640px,calc(100dvh_-_1.5rem))] overflow-hidden">

        {/* ── サブモーダル ── */}
        {showDiscountModal && (
          <DiscountModal
            subtotal={subtotal}
            discountType={discountType}
            discountInput={discountInput}
            onTypeChange={setDiscountType}
            onInputChange={setDiscountInput}
            discountAmount={discountAmount}
            onApply={applyDiscount}
            onClose={closeDiscountModal}
          />
        )}
        {showGiftCertModal && (
          <GiftCertModal
            finalTotal={finalTotal}
            giftCertTotal={tempGiftCertTotal}
            onAddCert={(amt) => setTempGiftCertTotal((p) => p + amt)}
            onClear={() => setTempGiftCertTotal(0)}
            giftCertNoChange={tempGiftCertNoChange}
            onToggleNoChange={setTempGiftCertNoChange}
            onApply={applyGiftCert}
            onClose={closeGiftCertModal}
          />
        )}

        {/* ── トップバー ── */}
        <div className="bg-surface px-4 py-2.5 border-b border-line flex items-center justify-between flex-shrink-0">
          <div className="flex items-center gap-1.5 text-sm text-faint">
            <span className="font-semibold text-body">{table.name}</span>
            <svg width="12" height="12" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2">
              <path d="M9 18l6-6-6-6"/>
            </svg>
            <span>レジ会計</span>
          </div>
          <button
            onClick={onClose}
            className="w-10 h-10 flex items-center justify-center rounded-lg text-faint hover:text-body hover:bg-surface-sunken transition-colors"
          >
            <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5">
              <line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/>
            </svg>
          </button>
        </div>

        {/* ── 3カラムレイアウト ── */}
        <div className="flex flex-1 min-h-0">

          {/* ─── 左パネル: 注文明細 ─── */}
          <div className="w-52 bg-surface border-r border-line flex flex-col flex-shrink-0">
            {/* テーブル情報 */}
            <div className="px-3 py-2.5 border-b border-line bg-surface-sunken flex-shrink-0">
              <div className="flex items-center justify-between">
                <span className="text-sm font-bold text-heading">{table.name}</span>
              </div>
              <div className="flex items-center mt-1">
                <span className="text-[11px] text-faint">
                  時間 <span className="text-body font-medium">{elapsedTime}</span>
                </span>
              </div>
            </div>

            {/* 商品リスト */}
            <div className="flex-1 overflow-y-auto">
              {order.items.map((item) => (
                <div key={item.id} className="flex items-center justify-between px-3 py-3 border-b border-line text-sm">
                  <div className="flex-1 min-w-0">
                    <p className="font-medium text-body truncate leading-tight">{item.item_name}</p>
                    <p className="text-faint mt-0.5">×{item.quantity}</p>
                  </div>
                  <span className="text-body font-semibold ml-2 flex-shrink-0">
                    ¥{yen((item.quantity * item.unit_price))}
                  </span>
                </div>
              ))}
            </div>

            {/* フッターボタン */}
            <div className="border-t border-line p-2 flex-shrink-0">
              {/* 注文: モーダルを閉じて注文画面に戻る */}
              <button
                onClick={onClose}
                className="w-full py-3 text-sm font-medium bg-surface border border-line rounded-lg text-body hover:bg-surface-sunken transition-colors"
              >
                注文
              </button>
            </div>
          </div>

          {/* ─── 中央パネル: レジ会計 ─── */}
          <div className="flex-1 flex flex-col bg-surface-sunken border-r border-line">
            {/* 中央ヘッダー */}
            <div className="flex items-center justify-center px-3 py-2 bg-surface border-b border-line flex-shrink-0">
              <span className="text-sm font-bold text-body">レジ会計</span>
            </div>

            <div className="flex-1 overflow-y-auto p-5 space-y-5">

              {/* 小計内訳 */}
              <div className="bg-surface rounded-xl border border-line overflow-hidden">
                <div className="px-4 py-2 bg-surface-sunken border-b border-line">
                  <span className="text-xs font-semibold text-faint uppercase tracking-widest">内訳</span>
                </div>
                <div className="divide-y divide-line">
                  <div className="flex justify-between items-center px-5 py-4 text-base">
                    <span className="text-body flex items-center gap-1.5">
                      <svg width="11" height="11" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.5" className="text-emerald-500 flex-shrink-0">
                        <path d="M20 6L9 17l-5-5"/>
                      </svg>
                      商品合計（税込み）
                    </span>
                    <span className="font-semibold text-heading">¥{yen(itemsSubtotal)}</span>
                  </div>
                  <div className="flex justify-between items-center px-5 py-4 text-base">
                    <span className="text-body">
                      チャージ（{order.guest_count ?? 1}名 × ¥{yen((order.charge_per_person ?? 0))}）
                    </span>
                    <span className="font-semibold text-heading">¥{yen(chargeAmount)}</span>
                  </div>
                  <div className="flex justify-between items-center px-5 py-4 text-base">
                    <span className={isLateNight ? 'text-amber-600' : 'text-faint'}>
                      深夜料金（{Math.round(lnRate * 100)}%）
                    </span>
                    <span className={`font-semibold ${isLateNight ? 'text-amber-600' : 'text-faint'}`}>
                      {isLateNight ? `+¥${yen(lateNightAmount)}` : '¥0'}
                    </span>
                  </div>
                  {discountAmount > 0 && (
                    <div className="flex justify-between items-center px-5 py-4 text-base">
                      <span className="text-red-500">値引合計</span>
                      <span className="font-semibold text-red-500">
                        −¥{yen(discountAmount)}
                      </span>
                    </div>
                  )}
                </div>
              </div>

              {/* お支払い金額 */}
              <div className="bg-surface rounded-xl border border-line px-5 py-4">
                <div className="flex justify-between items-center">
                  <div>
                    <p className="text-sm font-semibold text-muted">お支払い総額（税込み）</p>
                    <p className="text-xs text-faint mt-0.5">
                      内税（{Math.round(taxRate * 100)}%）: ¥{yen(taxAmount)}
                    </p>
                  </div>
                  <span className="text-2xl font-black text-heading">¥{yen(finalTotal)}</span>
                </div>
              </div>

              {/* メモ */}
              <div className="bg-surface rounded-xl border border-line px-5 py-4">
                <p className="text-xs font-semibold text-faint uppercase tracking-widest mb-2">メモ</p>
                <textarea
                  value={memo}
                  onChange={(e) => setMemo(e.target.value)}
                  placeholder="メモを入力..."
                  rows={2}
                  className="w-full text-sm text-body bg-transparent outline-none resize-none placeholder-slate-300 leading-relaxed"
                />
              </div>


            </div>

          </div>

          {/* ─── 右パネル: 支払い方法 ─── */}
          <div className="w-80 bg-surface flex flex-col flex-shrink-0">

            {/* 割引登録 / 金券 */}
            <div className="px-4 pt-4 pb-4 flex gap-4 border-b border-line flex-shrink-0">
              {/* 割引登録 */}
              <button
                onClick={openDiscountModal}
                className={`flex-1 py-5 text-sm font-semibold rounded-lg border transition-colors relative ${
                  discountAmount > 0
                    ? 'bg-red-50 border-red-200 text-red-700 hover:bg-red-100'
                    : 'bg-surface-sunken border-line text-body hover:bg-surface-sunken'
                }`}
              >
                割引登録
                {discountAmount > 0 && (
                  <span className="absolute -top-1.5 -right-1.5 bg-red-500 text-white text-[9px] font-bold px-1.5 py-0.5 rounded-full leading-none">
                    適用中
                  </span>
                )}
              </button>
              {/* 金券（分割中は併用不可） */}
              <button
                onClick={openGiftCertModal}
                disabled={splitMode}
                className={`flex-1 py-5 text-sm font-semibold rounded-lg border transition-colors relative ${
                  splitMode
                    ? 'bg-surface-sunken border-line text-faint cursor-not-allowed'
                    : effectiveGiftCert > 0
                      ? 'bg-emerald-50 border-emerald-200 text-emerald-700 hover:bg-emerald-100'
                      : 'bg-surface-sunken border-line text-body hover:bg-surface-sunken'
                }`}
              >
                金券
                {effectiveGiftCert > 0 && !splitMode && (
                  <span className="absolute -top-1.5 -right-1.5 bg-emerald-500 text-white text-[9px] font-bold px-1.5 py-0.5 rounded-full leading-none">
                    適用中
                  </span>
                )}
              </button>
            </div>

            {/* overflow-hidden だと10キー下段が切り捨てられ会計ボタンに隠れて見えるため、
                10キーを可変高で縮めても収まらない場合はスクロールで必ず操作可能にする */}
            <div className="flex-1 flex flex-col p-4 gap-4 overflow-y-auto min-h-0">

              {/* 通常 / 分割 切替 */}
              <div className="flex rounded-lg border border-line overflow-hidden text-sm font-semibold flex-shrink-0">
                <button
                  onClick={() => switchSplitMode(false)}
                  className={`flex-1 py-2.5 transition-colors ${!splitMode ? 'bg-primary-600 text-white' : 'bg-surface text-muted hover:bg-surface-sunken'}`}
                >
                  通常
                </button>
                <button
                  onClick={() => switchSplitMode(true)}
                  className={`flex-1 py-2.5 transition-colors ${splitMode ? 'bg-primary-600 text-white' : 'bg-surface text-muted hover:bg-surface-sunken'}`}
                >
                  分割
                </button>
              </div>

              {!splitMode ? (
                <>
              {/* 現金ボタン */}
              <button
                onClick={() => { setPaymentMethod('cash'); setShowOtherPayment(false); setReceivedInput(''); }}
                className={`w-full py-6 rounded-xl text-xl font-bold transition-all ${
                  paymentMethod === 'cash'
                    ? 'bg-primary-600 text-white shadow-md'
                    : 'bg-surface-sunken text-body hover:bg-surface-hover'
                }`}
              >
                現金
              </button>

              {/* その他支払ボタン */}
              <button
                onClick={() => {
                  const next = !showOtherPayment;
                  setShowOtherPayment(next);
                  setReceivedInput('');
                  if (next && paymentMethod === 'cash') setPaymentMethod('card');
                  if (!next) setPaymentMethod('cash');
                }}
                className={`w-full py-5 rounded-xl text-sm font-medium transition-all border ${
                  paymentMethod !== 'cash'
                    ? 'border-primary-500 bg-primary-50 text-primary-700'
                    : 'border-line bg-surface text-body hover:bg-surface-sunken'
                }`}
              >
                その他支払
              </button>

              {/* カード / 電子マネー サブ選択 */}
              {showOtherPayment && (
                <div className="flex gap-2">
                  {PAYMENT_METHODS.filter((m) => m.id !== 'cash').map((m) => (
                    <button
                      key={m.id}
                      onClick={() => setPaymentMethod(m.id)}
                      className={`flex-1 py-3.5 rounded-xl text-sm font-semibold border transition-all ${
                        paymentMethod === m.id
                          ? 'border-primary-500 bg-primary-50 text-primary-700'
                          : 'border-line bg-surface text-body hover:bg-surface-sunken'
                      }`}
                    >
                      {m.label}
                    </button>
                  ))}
                </div>
              )}

              {/* 受取金額ディスプレイ + 残高・おつり */}
              <div className="bg-surface border border-line rounded-xl flex-shrink-0 overflow-hidden">
                <div className="px-4 py-3 text-right">
                  <p className="text-[10px] text-faint mb-0.5">
                    {isCash ? 'お預かり（現金）' : PAYMENT_METHODS.find(m => m.id === paymentMethod)?.label ?? 'その他'}
                  </p>
                  <p className="text-xl font-black text-heading tracking-wider">
                    ¥{receivedInput ? yen(parseInt(receivedInput, 10)) : '0'}
                  </p>
                  {isCash && remainingAfterGift > 0 && effectiveGiftCert > 0 && (
                    <p className="text-xs text-faint mt-0.5">
                      金券後残額 ¥{yen(remainingAfterGift)}
                    </p>
                  )}
                </div>
                <div className="border-t border-line px-4 py-2.5 space-y-1.5">
                  <div className="flex justify-between text-sm">
                    <span className="text-muted">残高</span>
                    <span className={`font-semibold ${balance > 0 ? 'text-red-500' : 'text-emerald-600'}`}>
                      ¥{yen(balance)}
                    </span>
                  </div>
                  <div className="flex justify-between text-sm">
                    <span className="text-muted">おつり</span>
                    <span className="font-bold text-heading">¥{yen(change)}</span>
                  </div>
                </div>
              </div>

              {/* テンキー(Numpad の min/max 高で 44〜56px に伸縮。包みの min-h は Numpad の最小高と同じにし、
                  それ以上縮んで justify-end で上方向にはみ出す(上の要素に重なる)のを防ぐ。足りない分は親がスクロール) */}
              <div className="flex-1 min-h-[15.25rem] flex flex-col justify-end">
                <Numpad
                  value={receivedInput}
                  onChange={setReceivedInput}
                  onConfirm={handleConfirm}
                  exactAmount={remainingAfterGift}
                />
              </div>
                </>
              ) : (
                <>
                  {/* 分割: 方法行（タップで選択、テンキー入力→決定で確定） */}
                  <div className="space-y-2 flex-shrink-0">
                    {PAYMENT_METHODS.map((m) => {
                      const isActive = splitActive === m.id;
                      const shown = isActive && splitInput !== '' ? (parseInt(splitInput, 10) || 0) : splitAmounts[m.id];
                      return (
                        <button
                          key={m.id}
                          onClick={() => selectSplitMethod(m.id)}
                          className={`w-full flex items-center justify-between px-4 py-2.5 rounded-xl border transition-all ${
                            isActive
                              ? 'border-primary-500 bg-primary-50 ring-1 ring-primary-300'
                              : 'border-line bg-surface hover:bg-surface-sunken'
                          }`}
                        >
                          <span className={`text-sm font-semibold ${isActive ? 'text-primary-700' : 'text-body'}`}>
                            {m.label}
                          </span>
                          <span className={`text-lg font-black ${isActive && splitInput !== '' ? 'text-primary-600' : 'text-heading'}`}>
                            ¥{yen(shown)}
                          </span>
                        </button>
                      );
                    })}
                  </div>

                  {/* 分割サマリ（差額 / おつり） */}
                  <div className="bg-surface border border-line rounded-xl px-4 py-2.5 space-y-1 flex-shrink-0">
                    <div className="flex justify-between text-sm">
                      <span className="text-muted">会計総額</span>
                      <span className="font-semibold text-heading">¥{yen(finalTotal)}</span>
                    </div>
                    <div className="flex justify-between text-sm">
                      <span className="text-muted">入力済</span>
                      <span className="font-semibold text-heading">¥{yen(enteredSum)}</span>
                    </div>
                    {splitChange > 0 ? (
                      <div className="flex justify-between text-sm">
                        <span className="text-emerald-600">おつり</span>
                        <span className="font-bold text-emerald-600">¥{yen(splitChange)}</span>
                      </div>
                    ) : (
                      <div className="flex justify-between text-sm">
                        <span className="text-muted">差額</span>
                        <span className={`font-bold ${splitRemaining === 0 ? 'text-emerald-600' : 'text-red-500'}`}>
                          ¥{yen(splitRemaining)}
                        </span>
                      </div>
                    )}
                    {cashlessSum > finalTotal && (
                      <p className="text-xs text-red-500 pt-0.5">カード・電子マネーが会計総額を超えています</p>
                    )}
                  </div>

                  {/* 分割クリア */}
                  <button
                    onClick={clearSplit}
                    className="w-full py-2.5 text-sm font-medium bg-surface-sunken hover:bg-surface-hover text-body rounded-lg transition-colors flex-shrink-0"
                  >
                    分割クリア
                  </button>

                  {/* テンキー（決定で選択中の方法を確定）(包みの min-h は Numpad の最小高と同じ。上方向はみ出し防止) */}
                  <div className="flex-1 min-h-[15.25rem] flex flex-col justify-end">
                    <Numpad
                      value={splitInput}
                      onChange={onSplitInput}
                      onConfirm={commitSplit}
                      exactAmount={splitFillValue}
                    />
                  </div>
                </>
              )}

            </div>

            {/* 会計ボタン */}
            <div className="px-4 py-5 border-t border-line flex-shrink-0">
              {payError && (
                <div className="flex items-start gap-2 p-3 mb-3 bg-red-50 border border-red-200 text-red-700 rounded-lg text-sm">
                  ⚠ {payError}（伝票情報で会計状況を確認してから再操作してください）
                </div>
              )}
              <button
                onClick={handleConfirm}
                disabled={!canPay || payMutation.isPending}
                className="w-full py-6 bg-emerald-600 hover:bg-emerald-700 disabled:opacity-40 text-white rounded-xl font-black transition-colors text-xl shadow-sm"
              >
                {payMutation.isPending ? '処理中...' : '会計'}
              </button>
            </div>
          </div>


        </div>
      </div>
    </div>
    </>
  );
}
