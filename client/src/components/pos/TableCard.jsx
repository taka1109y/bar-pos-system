import { useState, useEffect } from 'react';
import { yen } from '../../utils/format';

// テーブルカード（配置図 TableFloor / 未配置帯 / 配置編集で共用）。
// TableGrid の従来カードと同じ構成（種別バッジ／名前／金額／経過時間／人数／選択リング／営業中の枠色）に
// 縮尺 scale（CSS 変数 --s）と極小モード tiny を加えたもの。
// ※ TableGrid 内の従来カード markup は既存行を残す方針のためそのまま（重複は許容）。

// 60秒ごとに再レンダーして経過時間を更新する
export function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(id);
  }, []);
  return now;
}

// 着席からの経過 hh:mm（サーバ時計との僅差で負値にならないよう 0 でクランプ）
export function elapsed(openedAt, now) {
  const ms = Math.max(0, now - new Date(openedAt).getTime());
  const totalMin = Math.floor(ms / 60_000);
  const hh = String(Math.floor(totalMin / 60)).padStart(2, '0');
  const mm = String(totalMin % 60).padStart(2, '0');
  return `${hh}:${mm}`;
}

// position は呼び出し側が className で与える（配置図: absolute／帯・一覧: relative）。
// ここで relative を固定すると absolute 指定と衝突して配置が効かなくなるため付けない。
// 基準 px × 縮尺。scale=1 のとき TableGrid の従来カードと同じ大きさになる
const sz = (px) => `calc(${px}px * var(--s))`;

export default function TableCard({
  table, order, isSelected = false, onSelect, lateNightAmt = 0, now,
  scale = 1, tiny = false, className = '', style, interactive = true,
}) {
  const isCounter  = table.table_type === 'counter';
  const isOccupied = !!order;
  const amount = order ? `¥${yen(Math.floor(order.total_amount + (order.charge_amount ?? 0) + lateNightAmt))}` : '¥0';

  return (
    <button
      type="button"
      onClick={onSelect ? () => onSelect(table) : undefined}
      style={{ '--s': scale, ...style }}
      className={`
        rounded-xl text-left transition-all duration-150 overflow-hidden flex flex-col
        ${isOccupied ? 'bg-surface border-[1.5px] border-primary-200 shadow-sm' : 'bg-surface border border-line shadow-sm'}
        ${isSelected ? 'ring-2 ring-offset-2 ring-primary-400' : (interactive ? 'hover:shadow-md' : '')}
        ${className}
      `}
    >
      {/* 種別バッジ（極小カードでは省略） */}
      {!tiny && (
        <div
          className={`border-b font-bold tracking-wider uppercase whitespace-nowrap flex-shrink-0 ${
            isOccupied ? 'bg-primary-50 border-primary-100 text-primary-600' : 'bg-surface-sunken border-line text-faint'
          }`}
          style={{ fontSize: sz(10), padding: `${sz(6)} ${sz(12)}` }}
        >
          {/* 常連客の名前がある卓は、帯の「カウンター／テーブル」を名前に置き換える（承認済みの置き換え）。
              名前は帯の文字（10）より少し大きい12、行の高さは帯と同じ15（10×1.5。どれも縮尺 --s 倍）にして帯の高さを変えない。
              長い名前は … で切る。置き換える前の行:
              旧: {isCounter ? 'カウンター' : 'テーブル'} */}
          {order?.customer_name ? (
            <span
              className="block whitespace-nowrap overflow-hidden text-ellipsis normal-case tracking-normal"
              style={{ fontSize: sz(12), lineHeight: sz(15) }}
            >
              {order.customer_name}
            </span>
          ) : (isCounter ? 'カウンター' : 'テーブル')}
        </div>
      )}

      {/* コンテンツ */}
      <div
        className={`flex-1 min-h-0 overflow-hidden ${tiny ? 'flex items-center gap-2' : ''}`}
        style={{ padding: tiny ? `0 ${sz(12)}` : `${sz(12)} ${sz(16)}` }}
      >
        <p
          className={`font-bold whitespace-nowrap overflow-hidden text-ellipsis ${isOccupied ? 'text-heading' : 'text-muted'} ${tiny ? 'min-w-0' : ''}`}
          style={{ fontSize: sz(14) }}
        >
          {table.name}
          {/* 極小カード（高さ1マス）は帯が無いので、卓名の後ろに常連客の名前を続ける（卓名と一緒に … で切る） */}
          {tiny && order?.customer_name && (
            <span className="font-medium text-body" style={{ marginLeft: sz(6) }}>{order.customer_name}</span>
          )}
        </p>

        {tiny ? (
          // 極小: 名前＋金額を 1 行で
          <p className={`font-black text-primary-600 whitespace-nowrap flex-shrink-0 ${isOccupied ? '' : 'invisible'}`} style={{ fontSize: sz(16) }}>
            {amount}
          </p>
        ) : (
          <div className={isOccupied ? '' : 'invisible'} style={{ marginTop: sz(8) }}>
            <p className="font-black text-primary-600 whitespace-nowrap" style={{ fontSize: sz(16) }}>
              {amount}
            </p>
            <div className="flex items-center whitespace-nowrap" style={{ gap: sz(8), marginTop: sz(2) }}>
              <p className="text-faint flex items-center gap-1" style={{ fontSize: sz(12) }}>
                <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
                {order ? elapsed(order.opened_at, now ?? Date.now()) : '00:00'}
              </p>
              {order?.guest_count > 0 && (
                <p className="text-faint flex items-center gap-0.5" style={{ fontSize: sz(12) }}>
                  <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/></svg>
                  {order.guest_count}名
                </p>
              )}
            </div>
          </div>
        )}
      </div>
    </button>
  );
}
