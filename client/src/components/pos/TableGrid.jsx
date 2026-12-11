import { useState, useEffect } from 'react';
import { yen } from '../../utils/format';
import { isLateNightNow } from '../../utils/lateNight';
import { isPlaced } from '../../utils/tableLayout';
import TableFloor from './TableFloor';

function useNow() {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const id = setInterval(() => setNow(Date.now()), 60_000);
    return () => clearInterval(id);
  }, []);
  return now;
}

function elapsed(openedAt, now) {
  // サーバ opened_at(NOW()) とクライアント時計の僅差で負値になり "-1:-1" 表示になるのを防ぐ
  const ms = Math.max(0, now - new Date(openedAt).getTime());
  const totalMin = Math.floor(ms / 60_000);
  const hh = String(Math.floor(totalMin / 60)).padStart(2, '0');
  const mm = String(totalMin % 60).padStart(2, '0');
  return `${hh}:${mm}`;
}

export default function TableGrid({ tables, openOrders = [], selectedTableId, onSelectTable, settings }) {
  const now = useNow();

  const orderByTable = openOrders.reduce((acc, o) => { acc[o.table_id] = o; return acc; }, {});

  // 深夜料金判定（会計画面 PaymentModal と同一ロジック）。useNow の60秒再レンダーで深夜境界も自動追従
  const lnRate    = settings?.late_night_rate  ?? 0.10;
  const lnStart   = settings?.late_night_start ?? 22;
  const lnEnd     = settings?.late_night_end   ?? 29;
  const lateNight = isLateNightNow(lnStart, lnEnd);

  if (tables.length === 0) {
    return (
      <div className="flex items-center justify-center h-64 text-faint text-sm">
        テーブルがありません
      </div>
    );
  }

  // 配置済み(layout_x/y が非NULL)が1つでもあれば店内配置図モード。無ければ従来グリッド(以下の既存コード)
  if (tables.some(isPlaced)) {
    return (
      <TableFloor
        tables={tables}
        openOrders={openOrders}
        selectedTableId={selectedTableId}
        onSelectTable={onSelectTable}
        settings={settings}
      />
    );
  }

  return (
    <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 gap-6 p-10">
      {tables.map((table) => {
        const isCounter  = table.table_type === 'counter';
        const order      = orderByTable[table.id];
        const isOccupied = !!order;
        const isSelected = selectedTableId === table.id;
        // 深夜料金（items小計 = order.total_amount のみ×率、即会計テーブルは除外）
        const lateNightAmt = (order && lateNight && table.table_type !== 'immediate')
          ? Math.round(order.total_amount * lnRate) : 0;

        return (
          <button
            key={table.id}
            onClick={() => onSelectTable(table)}
            className={`
              relative rounded-xl text-left transition-all duration-150 overflow-hidden
              ${isOccupied
                ? 'bg-surface border-[1.5px] border-primary-200 shadow-sm'
                : 'bg-surface border border-line shadow-sm'
              }
              ${isSelected
                ? 'ring-2 ring-offset-2 ring-primary-400'
                : 'hover:shadow-md hover:-translate-y-0.5'
              }
            `}
          >
            {/* 種別バッジ */}
            <div className={`px-3 py-1.5 border-b text-[10px] font-bold tracking-wider uppercase ${
              isOccupied
                ? 'bg-primary-50 border-primary-100 text-primary-600'
                : 'bg-surface-sunken border-line text-faint'
            }`}>
              {/* 常連客の名前がある卓は、帯の「カウンター／テーブル」を名前に置き換える（承認済みの置き換え）。
                  名前は帯の文字（10px）より少し大きい12px、行の高さは帯と同じ15px（10px×1.5）にして帯の高さを変えない。
                  長い名前は … で切る。置き換える前の行:
                  旧: {isCounter ? 'カウンター' : 'テーブル'} */}
              {order?.customer_name ? (
                <span className="block whitespace-nowrap overflow-hidden text-ellipsis normal-case tracking-normal text-[12px] leading-[15px]">
                  {order.customer_name}
                </span>
              ) : (isCounter ? 'カウンター' : 'テーブル')}
            </div>

            {/* コンテンツ */}
            <div className="px-4 py-3">
              <p className={`font-bold text-sm ${isOccupied ? 'text-heading' : 'text-muted'}`}>
                {table.name}
              </p>

              <div className={`mt-2 space-y-0.5 ${isOccupied ? '' : 'invisible'}`}>
                <p className="text-base font-black text-primary-600">
                  {order ? `¥${yen(Math.floor(order.total_amount + (order.charge_amount ?? 0) + lateNightAmt))}` : '¥0'}
                </p>
                <div className="flex items-center gap-2 mt-0.5">
                  <p className="text-xs text-faint flex items-center gap-1">
                    <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><circle cx="12" cy="12" r="10"/><polyline points="12 6 12 12 16 14"/></svg>
                    {order ? elapsed(order.opened_at, now) : '00:00'}
                  </p>
                  {order?.guest_count > 0 && (
                    <p className="text-xs text-faint flex items-center gap-0.5">
                      <svg width="10" height="10" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/></svg>
                      {order.guest_count}名
                    </p>
                  )}
                </div>
              </div>
            </div>

          </button>
        );
      })}
    </div>
  );
}
