import { useState, useEffect, useRef, useMemo } from 'react';
import { useQuery, useMutation, useQueryClient } from '@tanstack/react-query';
import { api } from '../../api';
import { Button, Alert } from '../ui';
import TableCard from '../pos/TableCard';
import {
  GRID_COLS, GRID_ROWS, MIN_W, MAX_W, MIN_H, MAX_H, DEFAULT_W, DEFAULT_H,
  isPlaced, findOverlap, fitScale, isTiny, classifyDrop,
} from '../../utils/tableLayout';

// 店内配置の編集（テーブル管理 › 配置）。
// - キャンバス（16列×10行のマス目）上でカードをドラッグ移動、右下ハンドルで幅・高さ変更（マス目に吸着）
// - 未配置トレイ ⇄ キャンバスをドラッグで行き来（キャンバス外で離すと未配置に戻る）
// - 重なる位置には置けない（元に戻してエラー表示）
// - 「保存」まではサーバへ送らない。「元に戻す」で保存前の状態へ
// - pointer events で iPad のタッチと PC のマウス両対応（touch-action: none）

const MIN_CELL = 36;
const MAX_CELL = 72;
const CARD_GAP = 6;
const STAFF_BAND = 28; // 下端「カウンター（スタッフ側）」帯の高さ px

// tables → 編集用 draft（配置4列のみ）
const toDraft = (tables) => tables.map((t) => ({
  id: t.id,
  layout_x: t.layout_x ?? null,
  layout_y: t.layout_y ?? null,
  layout_w: t.layout_w ?? DEFAULT_W,
  layout_h: t.layout_h ?? DEFAULT_H,
}));

const clamp = (v, lo, hi) => Math.max(lo, Math.min(hi, v));

export default function TableLayoutEditor({ tables }) {
  const queryClient = useQueryClient();
  const [draft, setDraft] = useState(() => toDraft(tables));
  const [dirty, setDirty] = useState(false);
  // draft を作った時点のサーバ値のスナップショット。保存時の差分はこれと比較する
  // （最新の tables と比較すると、編集中に別端末が保存した変更まで「自分の変更」として送ってしまう）
  const baseRef = useRef(toDraft(tables));
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  // ドラッグ中の状態（null = 非ドラッグ）。ghost は画面座標 px、candidate はマス座標（null = 未配置へ）
  // 連続イベント(pointermove)の state 更新は pointerup までに反映されないことがあるため、
  // 判定は ref（同期）で行い、state は描画専用にする
  const [drag, setDragState] = useState(null);
  const dragRef = useRef(null);
  const setDrag = (v) => { dragRef.current = v; setDragState(v); };
  const areaRef = useRef(null);
  const canvasRef = useRef(null);
  const trayRef = useRef(null);
  const [cell, setCell] = useState(MIN_CELL);

  // 未編集の間はサーバ側の変更（別端末の保存など）に追従する
  useEffect(() => { if (!dirty) { baseRef.current = toDraft(tables); setDraft(toDraft(tables)); } }, [tables, dirty]);

  // 領域幅から 1 マスの px
  useEffect(() => {
    const el = areaRef.current;
    if (!el) return;
    const update = () => setCell(clamp(Math.floor(el.clientWidth / GRID_COLS), MIN_CELL, MAX_CELL));
    update();
    const ro = new ResizeObserver(update);
    ro.observe(el);
    return () => ro.disconnect();
  }, []);

  const tableById = useMemo(() => new Map(tables.map((t) => [t.id, t])), [tables]);
  const placed   = draft.filter(isPlaced);
  const unplaced = draft.filter((d) => !isPlaced(d));

  // 営業中（register_open）なら保存時に確認する
  const { data: settings } = useQuery({ queryKey: ['system-settings'], queryFn: api.getSystemSettings, staleTime: 30_000 });
  const registerOpen = settings?.register_open === true || settings?.register_open === 'true';

  // 保存はサーバ値から変わった行だけ送る（全件送ると別端末が先に保存した配置を黙って上書きしてしまう。
  // 差分送信ならサーバ側が DB 現在値と重ねて検証するため、衝突は 400 で知らせてもらえる）
  const changedRows = () => {
    const base = new Map(baseRef.current.map((d) => [d.id, d]));
    return draft.filter((d) => {
      const b = base.get(d.id);
      return !b || b.layout_x !== d.layout_x || b.layout_y !== d.layout_y || b.layout_w !== d.layout_w || b.layout_h !== d.layout_h;
    });
  };

  const saveMutation = useMutation({
    mutationFn: () => api.saveTableLayout(changedRows()),
    onSuccess: () => {
      setDirty(false); setError(''); setNotice('配置を保存しました');
      queryClient.invalidateQueries({ queryKey: ['tables'] });
    },
    onError: (e) => setError(e.message),
  });

  const handleSave = () => {
    if (registerOpen && !confirm('営業中です。保存すると全端末のレジ画面に即反映されます。保存しますか？')) return;
    saveMutation.mutate();
  };
  const handleReset = () => { baseRef.current = toDraft(tables); setDraft(toDraft(tables)); setDirty(false); setError(''); setNotice(''); };

  // draft の 1 件を差し替え、重なりが無ければ確定。重なれば false
  const commit = (next) => {
    const merged = draft.map((d) => (d.id === next.id ? next : d));
    const overlap = findOverlap(merged);
    if (overlap) {
      const other = overlap.find((id) => id !== next.id) ?? overlap[0];
      setError(`「${tableById.get(other)?.name ?? other}」と重なるため置けません`);
      return false;
    }
    setDraft(merged); setDirty(true); setError(''); setNotice('');
    return true;
  };

  // ---- pointer events ----
  const onPointerDown = (e) => {
    if (dragRef.current) return;
    const wrap = e.target.closest('[data-id]');
    if (!wrap) return;
    const id = Number(wrap.dataset.id);
    const item = draft.find((d) => d.id === id);
    if (!item) return;
    const isResize = !!e.target.closest('[data-handle]');
    const r = wrap.getBoundingClientRect();
    wrap.setPointerCapture?.(e.pointerId);
    e.preventDefault();
    setDrag({
      id, mode: isResize ? 'resize' : 'move', item,
      startX: e.clientX, startY: e.clientY,
      // 掴んだ位置のカード内オフセット（トレイのカードはキャンバス上でのサイズ基準に中央寄せ）
      offX: isPlaced(item) ? e.clientX - r.left : (item.layout_w * cell) / 2,
      offY: isPlaced(item) ? e.clientY - r.top  : (item.layout_h * cell) / 2,
      ghost: { x: r.left, y: r.top, w: isPlaced(item) ? r.width : item.layout_w * cell - CARD_GAP, h: isPlaced(item) ? r.height : item.layout_h * cell - CARD_GAP },
      candidate: isPlaced(item) ? { x: item.layout_x, y: item.layout_y, w: item.layout_w, h: item.layout_h } : null,
    });
  };

  const onPointerMove = (e) => {
    const drag = dragRef.current;
    if (!drag) return;
    const c = canvasRef.current.getBoundingClientRect();
    if (drag.mode === 'resize') {
      const dx = e.clientX - drag.startX, dy = e.clientY - drag.startY;
      const w = clamp(Math.round((drag.item.layout_w * cell + dx) / cell), MIN_W, Math.min(MAX_W, GRID_COLS - drag.item.layout_x));
      const h = clamp(Math.round((drag.item.layout_h * cell + dy) / cell), MIN_H, Math.min(MAX_H, GRID_ROWS - drag.item.layout_y));
      setDrag({ ...drag, candidate: { x: drag.item.layout_x, y: drag.item.layout_y, w, h } });
      return;
    }
    const gx = e.clientX - drag.offX, gy = e.clientY - drag.offY;
    // ドロップ先: キャンバス上（マス目へ吸着）／トレイ上（未配置へ）／どちらでもない（元に戻す）
    const canvasArea = { left: c.left, top: c.top, right: c.right, bottom: c.top + cell * GRID_ROWS };
    const zone = classifyDrop(e.clientX, e.clientY, canvasArea, trayRef.current?.getBoundingClientRect());
    let candidate = null;
    if (zone === 'canvas') {
      const x = clamp(Math.round((gx - c.left) / cell), 0, GRID_COLS - drag.item.layout_w);
      const y = clamp(Math.round((gy - c.top) / cell), 0, GRID_ROWS - drag.item.layout_h);
      candidate = { x, y, w: drag.item.layout_w, h: drag.item.layout_h };
    }
    setDrag({ ...drag, ghost: { ...drag.ghost, x: gx, y: gy }, candidate, zone });
  };

  const endDrag = (cancel = false) => {
    const d = dragRef.current;
    if (!d) return;
    setDrag(null);
    if (cancel) return;
    // ドロップ判定は candidate（マス座標）のみで行う
    if (d.mode === 'resize') {
      if (!d.candidate) return;
      commit({ ...d.item, layout_w: d.candidate.w, layout_h: d.candidate.h });
      return;
    }
    if (!d.candidate) {
      // トレイの上で離した → 未配置へ（元々未配置なら何もしない）。
      // トレイのカードは大きさが見えないため、既定の 3×2 に戻して次に置くとき驚かないようにする。
      // トレイでもキャンバスでもない場所（キャンバスの端を数px はみ出した等）で離したら何もしない＝元の位置のまま
      if (d.zone === 'tray' && isPlaced(d.item)) commit({ ...d.item, layout_x: null, layout_y: null, layout_w: DEFAULT_W, layout_h: DEFAULT_H });
      return;
    }
    if (isPlaced(d.item) && d.candidate.x === d.item.layout_x && d.candidate.y === d.item.layout_y) return;
    commit({ ...d.item, layout_x: d.candidate.x, layout_y: d.candidate.y });
  };

  // ---- render ----
  const gridBg = {
    backgroundImage: 'linear-gradient(to right, var(--color-line) 1px, transparent 1px), linear-gradient(to bottom, var(--color-line) 1px, transparent 1px)',
    backgroundSize: `${cell}px ${cell}px`,
  };

  const renderCard = (d, extra = {}) => {
    const t = tableById.get(d.id);
    if (!t) return null;
    const dragging = drag?.id === d.id;
    return (
      <div
        key={d.id}
        data-id={d.id}
        className={`absolute touch-none select-none cursor-grab ${dragging ? 'opacity-40' : ''}`}
        style={extra.style}
      >
        <TableCard table={t} scale={extra.scale ?? 1} tiny={extra.tiny ?? false} interactive={false} className="relative w-full h-full" />
        {isPlaced(d) && (
          <div
            data-handle
            aria-label="大きさを変更"
            className="absolute right-0.5 bottom-0.5 w-5 h-5 rounded bg-primary-500 cursor-nwse-resize touch-none"
            style={{ clipPath: 'polygon(100% 0, 100% 100%, 0 100%)' }}
          />
        )}
      </div>
    );
  };

  return (
    <div
      className="space-y-4"
      onPointerDown={onPointerDown}
      onPointerMove={onPointerMove}
      onPointerUp={() => endDrag(false)}
      onPointerCancel={() => endDrag(true)}
    >
      <div className="flex flex-wrap items-center gap-3">
        <Button onClick={handleSave} loading={saveMutation.isPending} disabled={!dirty}>保存</Button>
        <Button variant="secondary" onClick={handleReset} disabled={!dirty}>元に戻す</Button>
        <p className="text-xs text-muted">ドラッグで移動／右下の角で大きさ変更／未配置の帯へ戻すと配置から外れます。画面の下がカウンター（スタッフ側）です。</p>
      </div>

      {error && <Alert tone="danger">{error}</Alert>}
      {notice && <Alert tone="success">{notice}</Alert>}

      {/* 未配置トレイ */}
      <div>
        <p className="text-[11px] font-bold text-faint tracking-wider mb-1.5">未配置（{unplaced.length}件）</p>
        <div
          ref={trayRef}
          data-tray
          className={`relative flex flex-wrap gap-3 min-h-28 border border-dashed rounded-xl p-3 bg-surface-sunken transition-colors ${drag?.zone === 'tray' ? 'border-primary-400 bg-primary-50' : 'border-line'}`}
        >
          {unplaced.length === 0 && <p className="text-sm text-faint self-center">すべて配置済みです。カードをここへドラッグすると配置から外せます。</p>}
          {unplaced.map((d) => renderCard(d, { style: { position: 'relative', width: 176, height: 96 } }))}
        </div>
      </div>

      {/* キャンバス */}
      <div ref={areaRef}>
        <div
          ref={canvasRef}
          data-canvas
          className="relative mx-auto rounded-xl border border-line bg-surface overflow-hidden touch-none"
          style={{ width: cell * GRID_COLS, height: cell * GRID_ROWS + STAFF_BAND, ...gridBg }}
        >
          {placed.map((d) => {
            const wPx = d.layout_w * cell, hPx = d.layout_h * cell;
            return renderCard(d, {
              scale: fitScale(wPx, hPx), tiny: isTiny(d.layout_h),
              style: { left: d.layout_x * cell, top: d.layout_y * cell, width: wPx - CARD_GAP, height: hPx - CARD_GAP },
            });
          })}

          {/* ドロップ先プレビュー（マス吸着） */}
          {drag?.candidate && (
            <div
              className="absolute rounded-xl border-2 border-dashed border-primary-400 bg-primary-50/60 pointer-events-none"
              style={{ left: drag.candidate.x * cell, top: drag.candidate.y * cell, width: drag.candidate.w * cell - CARD_GAP, height: drag.candidate.h * cell - CARD_GAP }}
            />
          )}

          <div
            className="absolute left-0 right-0 bottom-0 flex items-center justify-center text-[11px] font-bold tracking-widest text-white bg-heading/85 pointer-events-none"
            style={{ height: STAFF_BAND }}
          >
            カウンター（スタッフ側）
          </div>
        </div>
      </div>

      {/* ドラッグ中のゴースト（移動時のみ。画面座標に固定） */}
      {drag && drag.mode === 'move' && (
        <div className="fixed z-50 pointer-events-none opacity-90" style={{ left: drag.ghost.x, top: drag.ghost.y, width: drag.ghost.w, height: drag.ghost.h }}>
          <TableCard table={tableById.get(drag.id)} scale={fitScale(drag.ghost.w, drag.ghost.h)} tiny={isTiny(drag.item.layout_h)} interactive={false} className="relative w-full h-full shadow-lg" />
        </div>
      )}
    </div>
  );
}
