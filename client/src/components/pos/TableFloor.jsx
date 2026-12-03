import { useState, useEffect, useRef } from 'react';
import { isLateNightNow } from '../../utils/lateNight';
import { GRID_COLS, GRID_ROWS, isPlaced, fitScale, isTiny, clampPlacement } from '../../utils/tableLayout';
import TableCard, { useNow } from './TableCard';

// 店内配置図（読み取り専用）。レジ画面で配置済みテーブルが 1 つでもあるとき TableGrid から使われる。
// 16列×10行のマス目を利用可能領域に収まる最大サイズで描き、スクロール無しで全体が見える。
// 注文パネルが開いて幅が減ったときも、形を保ったまま縮小して全体を表示する（ユーザー決定）。
// 未配置（layout_x/y が NULL）のテーブルは上部の 1 行の帯に従来サイズで並べる（0 件なら帯なし）。

const MIN_CELL = 24; // 1マスの最小 px（これ未満には縮めない）
const CARD_GAP = 6;  // カード間の隙間 px（マス境界から内側に取る）

// 領域サイズから 1 マスの px を求める
function useCellSize(ref) {
  const [cell, setCell] = useState(MIN_CELL);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const update = () => {
      const w = el.clientWidth, h = el.clientHeight;
      setCell(Math.max(MIN_CELL, Math.floor(Math.min(w / GRID_COLS, h / GRID_ROWS))));
    };
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, [ref]);
  return cell;
}

export default function TableFloor({ tables, openOrders = [], selectedTableId, onSelectTable, settings }) {
  const now = useNow();
  const areaRef = useRef(null);
  const cell = useCellSize(areaRef);

  const orderByTable = openOrders.reduce((acc, o) => { acc[o.table_id] = o; return acc; }, {});

  // 深夜料金判定（TableGrid / PaymentModal と同一ロジック）
  const lnRate    = settings?.late_night_rate  ?? 0.10;
  const lnStart   = settings?.late_night_start ?? 22;
  const lnEnd     = settings?.late_night_end   ?? 29;
  const lateNight = isLateNightNow(lnStart, lnEnd);
  const lateNightAmtOf = (table, order) =>
    (order && lateNight && table.table_type !== 'immediate') ? Math.round(order.total_amount * lnRate) : 0;

  const placed   = tables.filter(isPlaced);
  const unplaced = tables.filter((t) => !isPlaced(t));

  return (
    <div className="flex flex-col h-full p-4 gap-3">
      {/* 未配置の帯（取りこぼし防止。移行期・新規追加直後の一時状態） */}
      {unplaced.length > 0 && (
        <div className="flex-shrink-0">
          <p className="text-[11px] font-bold text-faint tracking-wider mb-1.5">未配置（テーブル管理 › 配置 で置けます）</p>
          <div className="flex gap-3 overflow-x-auto pb-1">
            {unplaced.map((table) => {
              const order = orderByTable[table.id];
              return (
                <TableCard
                  key={table.id}
                  table={table}
                  order={order}
                  isSelected={selectedTableId === table.id}
                  onSelect={onSelectTable}
                  lateNightAmt={lateNightAmtOf(table, order)}
                  now={now}
                  className="relative w-44 flex-shrink-0"
                />
              );
            })}
          </div>
        </div>
      )}

      {/* 配置図: 領域に収まる最大の 16:10 キャンバス */}
      <div ref={areaRef} className="flex-1 min-h-0 relative">
        <div
          className="relative overflow-hidden mx-auto"
          style={{ width: cell * GRID_COLS, height: cell * GRID_ROWS }}
        >
          {placed.map((table) => {
            const order = orderByTable[table.id];
            // 範囲外の値が DB に入っていてもキャンバス内に切り詰めて描く（テーブルが画面から消えない）
            const p = clampPlacement(table);
            const wPx = p.w * cell, hPx = p.h * cell;
            return (
              <TableCard
                key={table.id}
                table={table}
                order={order}
                isSelected={selectedTableId === table.id}
                onSelect={onSelectTable}
                lateNightAmt={lateNightAmtOf(table, order)}
                now={now}
                scale={fitScale(wPx, hPx)}
                tiny={isTiny(p.h)}
                className="absolute"
                style={{
                  left: p.x * cell,
                  top: p.y * cell,
                  width: wPx - CARD_GAP,
                  height: hPx - CARD_GAP,
                }}
              />
            );
          })}
        </div>
      </div>
    </div>
  );
}
