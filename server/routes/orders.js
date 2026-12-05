const express = require('express');
const router = express.Router();
const { pool, query } = require('../db/database');
const { broadcastToRoom, broadcast } = require('../services/socketService');
const { triggerTick, runSeesaw } = require('../services/pricingEngine');
const { parsePayParams, settleOrderTx } = require('../services/paymentCore');
const { nowInTZ, isHourInRange } = require('../utils/time');
const { clampInt } = require('../utils/validate');
const { normalizeCustomerName, mergeCustomerNames } = require('../utils/customerName');
const logger = require('../utils/logger');

// 1テーブルあたりの人数上限。charge_amount = 単価 × 人数 が
// orders.charge_amount の NUMERIC(10,2) を溢れて500になるのを防ぐ
const MAX_GUEST_COUNT = 99;

async function getOrderWithItems(orderId) {
  const { rows: orderRows } = await query(
    `SELECT id, table_id, status, payment_method, opened_at, closed_at,
       total_amount::float, discount_amount::float, tax_rate::float, tax_amount::float,
       late_night_rate::float, late_night_amount::float,
       guest_count, charge_per_person::float, charge_amount::float,
       customer_name,
       receipt_type, original_order_id
     FROM orders WHERE id = $1`,
    [orderId]
  );
  const order = orderRows[0];
  if (!order) return null;

  const { rows: items } = await query(
    `SELECT oi.id, oi.order_id, oi.menu_item_id, oi.quantity,
       oi.unit_price::float, oi.item_name, oi.status, oi.selected_option
     FROM order_items oi
     WHERE oi.order_id = $1`,
    [orderId]
  );

  return { ...order, items };
}

async function recalcTotal(client, orderId) {
  const { rows } = await client.query(
    `SELECT COALESCE(SUM(quantity * unit_price), 0)::float AS total
     FROM order_items WHERE order_id = $1`,
    [orderId]
  );
  const total = rows[0].total;
  await client.query('UPDATE orders SET total_amount = $1 WHERE id = $2', [total, orderId]);
  return total;
}

// GET /api/orders/open — 通常オープン注文のみ（赤伝票は除外）
router.get('/open', async (_req, res, next) => {
  try {
    const { rows } = await query(
      `SELECT id, table_id, total_amount::float, opened_at, guest_count,
              customer_name,
              charge_per_person::float, charge_amount::float
       FROM orders
       WHERE status = 'open'
         AND (receipt_type = 'normal' OR receipt_type IS NULL)
       ORDER BY table_id`
    );
    res.json(rows);
  } catch (err) {
    next(err);
  }
});

// GET /api/orders/table/:tableId
router.get('/table/:tableId', async (req, res, next) => {
  try {
    const { rows } = await query(
      `SELECT id, table_id, status, payment_method, opened_at, closed_at,
              total_amount::float, discount_amount::float,
              tax_rate::float, tax_amount::float,
              late_night_rate::float, late_night_amount::float,
              guest_count, charge_per_person::float, charge_amount::float,
              customer_name,
              receipt_type, original_order_id
       FROM orders
       WHERE table_id = $1 AND status = 'open'
         AND (receipt_type = 'normal' OR receipt_type IS NULL)
       ORDER BY id DESC LIMIT 1`,
      [req.params.tableId]
    );
    if (!rows[0]) return res.json(null);

    const order = rows[0];
    const { rows: items } = await query(
      `SELECT oi.id, oi.order_id, oi.menu_item_id, oi.quantity,
         oi.unit_price::float, oi.item_name, oi.status, oi.selected_option
       FROM order_items oi
       WHERE oi.order_id = $1`,
      [order.id]
    );

    res.json({ ...order, items });
  } catch (err) {
    next(err);
  }
});

async function loadChargeSettings() {
  const { rows } = await query(
    `SELECT key, value FROM system_settings WHERE key IN ('charge_enabled', 'charge_time_slots')`
  );
  const s = rows.reduce((acc, r) => { acc[r.key] = r.value; return acc; }, {});
  return {
    chargeEnabled: s.charge_enabled !== 'false',
    slots: (() => { try { return JSON.parse(s.charge_time_slots ?? '[]'); } catch { return []; } })(),
  };
}

function resolveCharge(slots, guestCount) {
  const h = nowInTZ().getHours();
  const slot = slots.find((s) => isHourInRange(h, s.start, s.end));
  const perPerson = slot ? (parseInt(slot.amount) || 0) : 0;
  return { charge_per_person: perPerson, charge_amount: perPerson * guestCount };
}

// POST /api/orders — 新しい注文を開く
router.post('/', async (req, res, next) => {
  try {
    const { table_id, guest_count = 1 } = req.body;
    // 常連客の名前（任意・20文字まで）。不正なら 400 を返し、伝票は作らない
    let customerName;
    try { customerName = normalizeCustomerName(req.body.customer_name); }
    catch (e) { if (e && e.status) return res.status(e.status).json({ error: e.error }); throw e; }
    if (!table_id) return res.status(400).json({ error: 'table_id is required' });

    // 赤伝票は席を使わない会計書類なので卓の占有判定から除外する
    // （idx_orders_one_open_per_table と GET /open も同条件）
    const { rows: existing } = await query(
      `SELECT id FROM orders
       WHERE table_id = $1 AND status = 'open'
         AND (receipt_type = 'normal' OR receipt_type IS NULL)`,
      [table_id]
    );
    if (existing[0]) {
      return res.status(409).json({ error: 'Table already has an open order', orderId: existing[0].id });
    }

    // 即会計テーブルかどうか確認（即会計はチャージ不要）
    const { rows: tableRows } = await query(
      `SELECT table_type FROM tables WHERE id = $1`, [table_id]
    );
    const isImmediate = tableRows[0]?.table_type === 'immediate';

    // チャージ設定を読み取り
    const { chargeEnabled, slots } = await loadChargeSettings();
    const guestCountNum = clampInt(guest_count, 0, MAX_GUEST_COUNT, 1); // 下限0(飲み直し等でチャージ0)〜上限クランプ(桁溢れ防止)
    const { charge_per_person, charge_amount } = (!isImmediate && chargeEnabled)
      ? resolveCharge(slots, guestCountNum)
      : { charge_per_person: 0, charge_amount: 0 };

    const { rows } = await query(
      // 常連客の名前（customer_name）も保存する（承認済みの置き換え）。置き換える前の3行:
      // 旧: `INSERT INTO orders (table_id, guest_count, charge_per_person, charge_amount)
      // 旧:  VALUES ($1, $2, $3, $4) RETURNING id`,
      // 旧: [table_id, guestCountNum, charge_per_person, charge_amount]
      `INSERT INTO orders (table_id, guest_count, charge_per_person, charge_amount, customer_name)
       VALUES ($1, $2, $3, $4, $5) RETURNING id`,
      [table_id, guestCountNum, charge_per_person, charge_amount, customerName]
    );
    await query(`UPDATE tables SET status = 'occupied' WHERE id = $1`, [table_id]);
    broadcast('table:status_changed', { tableId: Number(table_id), status: 'occupied' });

    const order = await getOrderWithItems(rows[0].id);
    res.status(201).json(order);
  } catch (err) {
    // FK違反 (table_id が存在しない) → 400
    if (err.code === '23503') {
      return res.status(400).json({ error: 'table_id does not exist' });
    }
    // 二重オープン競合 (idx_orders_one_open_per_table) → 409
    if (err.code === '23505') {
      const { rows: existing } = await query(
        `SELECT id FROM orders
         WHERE table_id = $1 AND status = 'open'
           AND (receipt_type = 'normal' OR receipt_type IS NULL)`,
        [req.body.table_id]
      );
      return res.status(409).json({ error: 'Table already has an open order', orderId: existing[0]?.id });
    }
    next(err);
  }
});

// POST /api/orders/immediate-checkout — 即会計(record-only)。
// open注文を一切残さず、1トランザクションで「注文作成 → 明細一括記録 → 会計確定(paid)」を行う。
// 明細はクライアントで解決済みの行(単価・商品名・選択肢)をそのまま記録する(表示価格＝請求価格)。
// base_price は約定時点をサーバでスナップ。失敗時は全ロールバックで何も残らない。
router.post('/immediate-checkout', async (req, res, next) => {
  const { items } = req.body;
  if (!Array.isArray(items) || items.length === 0) {
    return res.status(400).json({ error: 'items is required' });
  }
  let params;
  try { params = parsePayParams(req.body); }
  catch (e) { if (e && e.status) return res.status(e.status).json({ error: e.error }); throw e; }

  const client = await pool.connect();
  try {
    await client.query('BEGIN');

    // 即会計テーブル
    const { rows: trows } = await client.query(
      `SELECT id FROM tables WHERE table_type = 'immediate' AND is_active = TRUE ORDER BY id LIMIT 1`
    );
    const table = trows[0];
    if (!table) { await client.query('ROLLBACK'); return res.status(500).json({ error: '即会計テーブルが見つかりません' }); }

    // 冪等: 同一キーで既に会計済みの注文があれば、その結果を再構成して返す(再送の二重会計防止)
    if (params.idempotency_key) {
      const { rows: dup } = await client.query(
        `SELECT id FROM orders WHERE idempotency_key = $1 AND status = 'paid' ORDER BY id DESC LIMIT 1`,
        [params.idempotency_key]
      );
      if (dup[0]) {
        const out = await settleOrderTx(client, dup[0].id, params); // paid+同キー → idempotent 結果
        await client.query('COMMIT');
        return res.json(out.result);
      }
    }

    // 注文作成(即会計・チャージ0・guest 1)。テーブルは occupied にしない(常に available)。
    const { rows: orows } = await client.query(
      `INSERT INTO orders (table_id, guest_count, charge_per_person, charge_amount) VALUES ($1, 1, 0, 0) RETURNING id`,
      [table.id]
    );
    const orderId = orows[0].id;

    // 明細を一括記録(クライアント解決済みの行をそのまま。base_price は現行値をスナップ)
    const ids = [...new Set(items.map((i) => Number(i.menu_item_id)))];
    const { rows: menus } = await client.query(
      `SELECT id, base_price::float AS base_price, is_drink FROM menu_items WHERE id = ANY($1::int[]) AND is_active = TRUE`,
      [ids]
    );
    const menuMap = new Map(menus.map((m) => [m.id, m]));
    const drinkIds = [];
    for (const it of items) {
      const mid = Number(it.menu_item_id);
      const m = menuMap.get(mid);
      if (!m) { await client.query('ROLLBACK'); return res.status(404).json({ error: `商品が見つかりません (id=${it.menu_item_id})` }); }
      const qty = Number(it.quantity);
      if (!Number.isInteger(qty) || qty < 1) { await client.query('ROLLBACK'); return res.status(400).json({ error: 'quantity must be a positive integer' }); }
      const price = Math.round(Number(it.unit_price));
      if (!Number.isFinite(price) || price < 0) { await client.query('ROLLBACK'); return res.status(400).json({ error: 'unit_price must be a non-negative number' }); }
      const name = String(it.item_name ?? '').trim().slice(0, 100) || '商品';
      const sel  = (typeof it.selected_option === 'string' && it.selected_option.trim().length > 0) ? it.selected_option.trim().slice(0, 200) : null;
      await client.query(
        `INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price, item_name, selected_option, base_price_at_order)
         VALUES ($1, $2, $3, $4, $5, $6, $7)`,
        [orderId, mid, qty, price, name, sel, m.base_price]
      );
      if (m.is_drink) {
        await client.query('INSERT INTO pricing_events (menu_item_id, quantity) VALUES ($1, $2)', [mid, qty]);
        drinkIds.push(mid);
      }
    }

    await recalcTotal(client, orderId);

    // 会計確定(paid)。即会計テーブルなのでチャージ/深夜は 0。
    let out;
    try { out = await settleOrderTx(client, orderId, params); }
    catch (e) { if (e && e.status) { await client.query('ROLLBACK'); return res.status(e.status).json({ error: e.error }); } throw e; }

    await client.query('COMMIT');

    // コミット後: ドリンクのシーソー発火(会計時にまとめて価格反映) と キッチン/一覧通知
    for (const id of drinkIds) runSeesaw(id);
    broadcast('orders:changed', { tableId: table.id });

    res.json(out.result);
  } catch (err) {
    await client.query('ROLLBACK').catch(() => {});
    next(err);
  } finally {
    client.release();
  }
});

// POST /api/orders/:id/items — アイテム追加
router.post('/:id/items', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const { menu_item_id, quantity = 1, unit_price, item_name, selected_option, selected_options, selected_option_counts } = req.body;
    if (!menu_item_id) return res.status(400).json({ error: 'menu_item_id is required' });
    const qty = Number(quantity);
    if (!Number.isInteger(qty) || qty < 1) {
      return res.status(400).json({ error: 'quantity must be a positive integer' });
    }

    await client.query('BEGIN');

    // FOR UPDATE で行ロックを取得してから status 確認（会計処理との競合防止）
    const { rows: orderRows } = await client.query(
      `SELECT id, table_id FROM orders WHERE id = $1 AND status = 'open' FOR UPDATE`,
      [req.params.id]
    );
    const order = orderRows[0];
    if (!order) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found or already closed' });
    }

    const { rows: menuRows } = await client.query(
      'SELECT id, name, current_price::float, base_price::float, is_drink, price_editable, question_text, question_choices, question_allow_multiple, question_allow_quantity FROM menu_items WHERE id = $1 AND is_active = TRUE',
      [menu_item_id]
    );
    const menuItem = menuRows[0];
    if (!menuItem) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Menu item not found' });
    }

    // 既定はメニュー登録値。price_editable(時価)商品のみ、スタッフ指定の価格・商品名で上書きする
    let finalPrice = parseFloat(menuItem.current_price);
    let finalName  = menuItem.name;
    if (menuItem.price_editable) {
      if (unit_price !== undefined && unit_price !== null && unit_price !== '') {
        const p = Number(unit_price);
        if (!Number.isFinite(p) || p < 0) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: 'unit_price must be a non-negative number' });
        }
        finalPrice = Math.round(p);
      }
      if (typeof item_name === 'string' && item_name.trim().length > 0) {
        if (item_name.trim().length > 100) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: 'item_name must be 1-100 characters' });
        }
        finalName = item_name.trim();
      }
    }

    // 質問が設定された商品は、選択肢の中から回答必須。選択肢ごとの追加料金(priceDelta)があれば単価に加算する
    let finalSelectedOption = null;
    if (menuItem.question_text) {
      const choices = menuItem.question_choices || [];
      if (menuItem.question_allow_quantity) {
        // 数量指定: selected_option_counts（[{label, count}]）を各照合、priceDelta×count を合算、"A×2, B×1" 併記
        const rawCounts = Array.isArray(selected_option_counts) ? selected_option_counts : [];
        const cleaned = rawCounts
          .map((c) => ({ label: String(c?.label ?? '').trim(), count: parseInt(c?.count, 10) }))
          .filter((c) => c.label.length > 0 && Number.isInteger(c.count) && c.count > 0);
        if (cleaned.length === 0) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: '回答を選択してください' });
        }
        const parts = [];
        for (const { label, count } of cleaned) {
          const matched = choices.find((c) => c.label === label);
          if (!matched) {
            await client.query('ROLLBACK');
            return res.status(400).json({ error: '無効な選択肢です' });
          }
          const cnt = Math.min(99, count); // 個数上限99
          finalPrice += (Number(matched.priceDelta) || 0) * cnt;
          parts.push(`${label}×${cnt}`);
        }
        finalSelectedOption = parts.join(', ');
      } else if (menuItem.question_allow_multiple) {
        // 複数選択: selected_options（ラベル配列）を各照合、priceDeltaを合算、1明細に併記
        const labels = Array.isArray(selected_options)
          ? selected_options.map((s) => String(s).trim()).filter((s) => s.length > 0)
          : [];
        const uniqueLabels = [...new Set(labels)];
        if (uniqueLabels.length === 0) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: '回答を選択してください' });
        }
        for (const lbl of uniqueLabels) {
          const matched = choices.find((c) => c.label === lbl);
          if (!matched) {
            await client.query('ROLLBACK');
            return res.status(400).json({ error: '無効な選択肢です' });
          }
          finalPrice += Number(matched.priceDelta) || 0;
        }
        finalSelectedOption = uniqueLabels.join(', ');
      } else {
        if (typeof selected_option !== 'string' || selected_option.trim().length === 0) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: '回答を選択してください' });
        }
        const trimmed = selected_option.trim();
        const matchedChoice = choices.find((c) => c.label === trimmed);
        if (!matchedChoice) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: '無効な選択肢です' });
        }
        finalSelectedOption = trimmed;
        finalPrice += Number(matchedChoice.priceDelta) || 0;
      }
    }

    // 注文アクションごとに必ず新しい行を追加する（マージしない）
    // Phase6-7: 約定時点の base_price をスナップ保存(値引き費用集計用)
    // Hardening: 冪等キー付きは ON CONFLICT DO NOTHING でタイムアウト再送の二重明細/二重課金を防止。
    const idempotency_key = req.body.idempotency_key || null;
    const ins = await client.query(
      `INSERT INTO order_items (order_id, menu_item_id, quantity, unit_price, item_name, selected_option, base_price_at_order, idempotency_key)
       VALUES ($1, $2, $3, $4, $5, $6, $7, $8)
       ON CONFLICT (order_id, idempotency_key) WHERE idempotency_key IS NOT NULL DO NOTHING
       RETURNING id`,
      [order.id, menu_item_id, qty, finalPrice, finalName, finalSelectedOption, menuItem.base_price, idempotency_key]
    );
    const inserted = ins.rows.length > 0; // false = 冪等キー競合(再送) → 課金/価格上昇を再実行しない

    if (inserted) {
      await recalcTotal(client, order.id);
      // ドリンクのみpricingイベントを記録
      if (menuItem.is_drink) {
        await client.query(
          'INSERT INTO pricing_events (menu_item_id, quantity) VALUES ($1, $2)',
          [menu_item_id, qty]
        );
      }
    }

    await client.query('COMMIT');

    // ドリンク注文時はシーソー発火（Phase7: 勝者↑＋同カテゴリへ上昇分を配分↓・ゼロサム）。再送時は発火しない。
    if (inserted && menuItem.is_drink) {
      runSeesaw(menu_item_id);
    }

    const updated = await getOrderWithItems(order.id);
    broadcastToRoom(`table:${order.table_id}`, 'order:updated', {
      tableId: order.table_id,
      orderId: order.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
    });
    broadcast('orders:changed', { tableId: order.table_id });
    broadcast('kitchen:new_item', { orderId: order.id, tableId: order.table_id });

    res.json(updated);
  } catch (err) {
    await client.query('ROLLBACK').catch((rbErr) => { logger.warn({ err: rbErr }, 'orders ROLLBACK failed'); });
    next(err);
  } finally {
    client.release();
  }
});

// PATCH /api/orders/:id/items/:itemId — 数量変更
router.patch('/:id/items/:itemId', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const { quantity } = req.body;
    const qty = Number(quantity);
    if (quantity == null || !Number.isInteger(qty) || qty < 0) {
      return res.status(400).json({ error: 'quantity must be an integer >= 0' });
    }

    await client.query('BEGIN');

    // FOR UPDATE で行ロックを取得してから status 確認（会計処理との競合防止）
    const { rows: orderRows } = await client.query(
      `SELECT id, table_id FROM orders WHERE id = $1 AND status = 'open' FOR UPDATE`,
      [req.params.id]
    );
    const order = orderRows[0];
    if (!order) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found' });
    }

    const { rows: itemRows } = await client.query(
      'SELECT id FROM order_items WHERE id = $1 AND order_id = $2',
      [req.params.itemId, order.id]
    );
    if (!itemRows[0]) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order item not found' });
    }

    if (qty === 0) {
      await client.query('DELETE FROM order_items WHERE id = $1', [req.params.itemId]);
    } else {
      await client.query('UPDATE order_items SET quantity = $1 WHERE id = $2', [qty, req.params.itemId]);
    }
    await recalcTotal(client, order.id);
    await client.query('COMMIT');

    const updated = await getOrderWithItems(order.id);
    broadcastToRoom(`table:${order.table_id}`, 'order:updated', {
      tableId: order.table_id,
      orderId: order.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
    });
    broadcast('orders:changed', { tableId: order.table_id });

    res.json(updated);
  } catch (err) {
    await client.query('ROLLBACK').catch((rbErr) => { logger.warn({ err: rbErr }, 'orders ROLLBACK failed'); });
    next(err);
  } finally {
    client.release();
  }
});

// DELETE /api/orders/:id/items/:itemId — アイテム削除
router.delete('/:id/items/:itemId', async (req, res, next) => {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');

    // FOR UPDATE で行ロックを取得してから status 確認（会計処理との競合防止）
    const { rows: orderRows } = await client.query(
      `SELECT id, table_id FROM orders WHERE id = $1 AND status = 'open' FOR UPDATE`,
      [req.params.id]
    );
    const order = orderRows[0];
    if (!order) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found' });
    }

    await client.query('DELETE FROM order_items WHERE id = $1 AND order_id = $2', [req.params.itemId, order.id]);
    await recalcTotal(client, order.id);
    await client.query('COMMIT');

    const updated = await getOrderWithItems(order.id);
    broadcastToRoom(`table:${order.table_id}`, 'order:updated', {
      tableId: order.table_id,
      orderId: order.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
    });
    broadcast('orders:changed', { tableId: order.table_id });

    res.json(updated);
  } catch (err) {
    await client.query('ROLLBACK').catch((rbErr) => { logger.warn({ err: rbErr }, 'orders ROLLBACK failed'); });
    next(err);
  } finally {
    client.release();
  }
});

// PATCH /api/orders/:id/guest-count — 人数変更・チャージ再計算
router.patch('/:id/guest-count', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const { guest_count } = req.body;
    const guestCountNum = clampInt(guest_count, 0, MAX_GUEST_COUNT, 1); // 下限0(飲み直し等でチャージ0円)

    await client.query('BEGIN');

    // FOR UPDATE で行ロックを取得してから status 確認（会計処理との競合防止）。
    // ロックを取らないと、会計処理が status='paid' にコミットした後に
    // 会計済みオーダーの人数・チャージを書き換えてしまう
    const { rows: orderRows } = await client.query(
      `SELECT o.id, o.table_id, o.charge_per_person, t.table_type
       FROM orders o JOIN tables t ON o.table_id = t.id
       WHERE o.id = $1 AND o.status = 'open' FOR UPDATE OF o`,
      [req.params.id]
    );
    const order = orderRows[0];
    if (!order) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found or already closed' });
    }

    // 即会計テーブルかどうか確認（即会計はチャージ不要）
    const isImmediate = order.table_type === 'immediate';

    // 着席時に確定した単価(charge_per_person)を保持し、人数分だけ再計算する。
    // 時間帯スロットを現在時刻で再解決すると、時間帯境界（例 22:00 で ¥600→¥900）を
    // またいだ後の人数訂正で単価まで変わってしまうため、保存済みの単価をそのまま使う。
    const perPerson = isImmediate ? 0 : (parseFloat(order.charge_per_person) || 0);
    const charge_per_person = perPerson;
    const charge_amount = perPerson * guestCountNum;

    // status を再確認して、ロック待ちの間に会計されていた場合に上書きしない
    const { rowCount } = await client.query(
      `UPDATE orders SET guest_count = $1, charge_per_person = $2, charge_amount = $3
       WHERE id = $4 AND status = 'open'`,
      [guestCountNum, charge_per_person, charge_amount, order.id]
    );
    if (rowCount === 0) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found or already closed' });
    }

    await client.query('COMMIT');

    const updated = await getOrderWithItems(order.id);
    broadcastToRoom(`table:${order.table_id}`, 'order:updated', {
      tableId: order.table_id,
      orderId: order.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
    });
    broadcast('orders:changed', { tableId: order.table_id });

    res.json(updated);
  } catch (err) {
    await client.query('ROLLBACK').catch(() => {});
    next(err);
  } finally {
    client.release();
  }
});

// PATCH /api/orders/:id/customer-name — 常連客の名前を入れる・直す・消す（null・空文字で消す）
// 対象は開いている通常の伝票だけ。不正な id・存在しない伝票・会計済みや赤伝票は 404
router.patch('/:id/customer-name', async (req, res, next) => {
  try {
    const NOT_FOUND = { error: '開いている伝票が見つかりません' };
    // orders.id は INTEGER。数字以外や範囲外の id を DB へ渡すと 500 になるので、ここで 404 にする
    const id = /^\d+$/.test(req.params.id) ? Number(req.params.id) : NaN;
    if (!Number.isSafeInteger(id) || id < 1 || id > 2147483647) return res.status(404).json(NOT_FOUND);

    let customerName;
    try { customerName = normalizeCustomerName(req.body.customer_name); }
    catch (e) { if (e && e.status) return res.status(e.status).json({ error: e.error }); throw e; }

    // 1文の UPDATE で status を条件にするので、会計と同時に来ても会計済みの伝票は書き換えない
    const { rows } = await query(
      `UPDATE orders SET customer_name = $1
       WHERE id = $2 AND status = 'open'
         AND (receipt_type = 'normal' OR receipt_type IS NULL)
       RETURNING id, table_id`,
      [customerName, id]
    );
    if (!rows[0]) return res.status(404).json(NOT_FOUND);

    const updated = await getOrderWithItems(rows[0].id);
    broadcastToRoom(`table:${rows[0].table_id}`, 'order:updated', {
      tableId: rows[0].table_id,
      orderId: updated.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
      customerName: updated.customer_name,
    });
    broadcast('orders:changed', { tableId: rows[0].table_id });

    res.json(updated);
  } catch (err) {
    next(err);
  }
});

// PATCH /api/orders/:id/table — テーブル移動（開いている注文を別の空きテーブルへ移す）
router.patch('/:id/table', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const newTableId = parseInt(req.body.table_id, 10);
    if (!Number.isInteger(newTableId)) {
      return res.status(400).json({ error: 'table_id is required' });
    }

    await client.query('BEGIN');

    // 対象注文を行ロックして status='open' を確認（会計処理との競合防止）
    const { rows: orderRows } = await client.query(
      `SELECT id, table_id FROM orders WHERE id = $1 AND status = 'open' FOR UPDATE`,
      [req.params.id]
    );
    const order = orderRows[0];
    if (!order) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found or already closed' });
    }
    const oldTableId = order.table_id;
    if (oldTableId === newTableId) {
      await client.query('ROLLBACK');
      return res.status(400).json({ error: 'Same table' });
    }

    // 移動先テーブルの存在・種別確認（即会計テーブルへは移動不可）
    const { rows: tableRows } = await client.query(
      `SELECT id, table_type FROM tables WHERE id = $1`,
      [newTableId]
    );
    const target = tableRows[0];
    if (!target) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Target table not found' });
    }
    if (target.table_type === 'immediate') {
      await client.query('ROLLBACK');
      return res.status(400).json({ error: 'Cannot move to immediate table' });
    }

    // 移動先の空き確認（通常openが既にあれば移動不可）。部分ユニークIndexと同条件
    const { rows: occupied } = await client.query(
      `SELECT id FROM orders
       WHERE table_id = $1 AND status = 'open'
         AND (receipt_type = 'normal' OR receipt_type IS NULL)`,
      [newTableId]
    );
    if (occupied.length > 0) {
      await client.query('ROLLBACK');
      return res.status(409).json({ error: 'Target table already has an open order' });
    }

    // 移動（status を再確認し、ロック待ち中に会計された場合は上書きしない）
    const { rowCount } = await client.query(
      `UPDATE orders SET table_id = $1 WHERE id = $2 AND status = 'open'`,
      [newTableId, order.id]
    );
    if (rowCount === 0) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found or already closed' });
    }

    // テーブル状態: 新席を occupied、旧席は残 open が無ければ available に戻す
    await client.query(`UPDATE tables SET status = 'occupied' WHERE id = $1`, [newTableId]);
    const { rows: remaining } = await client.query(
      `SELECT id FROM orders WHERE table_id = $1 AND status = 'open'`,
      [oldTableId]
    );
    if (remaining.length === 0) {
      await client.query(`UPDATE tables SET status = 'available' WHERE id = $1`, [oldTableId]);
    }

    await client.query('COMMIT');

    const updated = await getOrderWithItems(order.id);
    // 旧席→available / 新席→occupied を全体へ通知
    broadcast('table:status_changed', { tableId: oldTableId, status: 'available' });
    broadcast('table:status_changed', { tableId: newTableId, status: 'occupied' });
    // 新席 room に注文本体を届ける（顧客タブレットが移動後の注文を自動表示する）
    broadcastToRoom(`table:${newTableId}`, 'order:updated', {
      tableId: newTableId,
      orderId: updated.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
    });
    broadcast('orders:changed', { tableId: newTableId });

    res.json(updated);
  } catch (err) {
    await client.query('ROLLBACK').catch(() => {});
    if (err.code === '23505') return res.status(409).json({ error: 'Target table already has an open order' });
    if (err.code === '23503') return res.status(400).json({ error: 'Target table not found' });
    next(err);
  } finally {
    client.release();
  }
});

// POST /api/orders/:id/merge — テーブル合算（統合元Bの注文を統合先Aへまとめ、Bを解放）
router.post('/:id/merge', async (req, res, next) => {
  const client = await pool.connect();
  try {
    const sourceTableId = parseInt(req.body.source_table_id, 10);
    if (!Number.isInteger(sourceTableId)) {
      return res.status(400).json({ error: 'source_table_id is required' });
    }

    await client.query('BEGIN');

    // 統合先A（:id）を行ロックして open 確認
    const { rows: aRows } = await client.query(
      `SELECT id, table_id, guest_count, charge_per_person, charge_amount FROM orders
       WHERE id = $1 AND status = 'open' FOR UPDATE`,
      [req.params.id]
    );
    const target = aRows[0];
    if (!target) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Target order not found or already closed' });
    }
    if (target.table_id === sourceTableId) {
      await client.query('ROLLBACK');
      return res.status(400).json({ error: 'Same table' });
    }

    // 統合元B（source_table_id の通常openオーダー）を行ロックして取得
    const { rows: bRows } = await client.query(
      `SELECT id, table_id, guest_count, charge_amount FROM orders
       WHERE table_id = $1 AND status = 'open'
         AND (receipt_type = 'normal' OR receipt_type IS NULL)
       FOR UPDATE`,
      [sourceTableId]
    );
    const source = bRows[0];
    if (!source) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Source order not found' });
    }

    // Bの明細をAへ移動
    await client.query('UPDATE order_items SET order_id = $1 WHERE order_id = $2', [target.id, source.id]);

    // 人数を合算。チャージは両テーブルの着席時チャージを保全（合算先.charge + 合算元.charge）。
    // これにより合算先が¥0(チャージ無効/時間帯外)でも合算元のチャージが失われない。
    // charge_per_person は合算先の値を維持（以後の人数変更再計算は既存仕様どおり合算先単価×人数）。
    const newGuestCount = clampInt((target.guest_count || 0) + (source.guest_count || 0), 1, MAX_GUEST_COUNT, 1);
    const newChargeAmount = (parseFloat(target.charge_amount) || 0) + (parseFloat(source.charge_amount) || 0);
    await client.query(
      `UPDATE orders SET guest_count = $1, charge_amount = $2 WHERE id = $3`,
      [newGuestCount, newChargeAmount, target.id]
    );

    // 常連客の名前をつなぐ（合算先を基本に、合算先が空なら合算元、両方あれば「合算先・合算元」。20文字まで）。
    // 上の2つの SELECT は置き換えずに、名前だけを読み直す（2行とも上の FOR UPDATE でロック済み）
    const { rows: nameRows } = await client.query(
      'SELECT id, customer_name FROM orders WHERE id = $1 OR id = $2',
      [target.id, source.id]
    );
    const nameOf = (orderId) => nameRows.find((r) => r.id === orderId)?.customer_name ?? null;
    await client.query(
      'UPDATE orders SET customer_name = $1 WHERE id = $2',
      [mergeCustomerNames(nameOf(target.id), nameOf(source.id)), target.id]
    );

    // Bの注文を削除（明細は移動済みで空）
    await client.query('DELETE FROM orders WHERE id = $1', [source.id]);

    // 総額再計算
    await recalcTotal(client, target.id);

    // Bテーブルは残openが無ければ available に戻す
    const { rows: remaining } = await client.query(
      `SELECT id FROM orders WHERE table_id = $1 AND status = 'open'`,
      [sourceTableId]
    );
    if (remaining.length === 0) {
      await client.query(`UPDATE tables SET status = 'available' WHERE id = $1`, [sourceTableId]);
    }

    await client.query('COMMIT');

    const updated = await getOrderWithItems(target.id);
    broadcast('table:status_changed', { tableId: sourceTableId, status: 'available' });
    broadcastToRoom(`table:${target.table_id}`, 'order:updated', {
      tableId: target.table_id,
      orderId: updated.id,
      items: updated.items,
      total: updated.total_amount,
      chargeAmount: updated.charge_amount,
      chargePerPerson: updated.charge_per_person,
      guestCount: updated.guest_count,
      customerName: updated.customer_name, // 合算で名前が変わり得るので含める
    });
    broadcast('orders:changed', { tableId: target.table_id });

    res.json(updated);
  } catch (err) {
    await client.query('ROLLBACK').catch(() => {});
    next(err);
  } finally {
    client.release();
  }
});

// DELETE /api/orders/:id — 空オープンの取消（明細が無い誤オープンのみ。会計せずテーブル解放）
router.delete('/:id', async (req, res, next) => {
  const client = await pool.connect();
  try {
    await client.query('BEGIN');

    const { rows: orderRows } = await client.query(
      `SELECT id, table_id FROM orders WHERE id = $1 AND status = 'open' FOR UPDATE`,
      [req.params.id]
    );
    const order = orderRows[0];
    if (!order) {
      await client.query('ROLLBACK');
      return res.status(404).json({ error: 'Order not found or already closed' });
    }

    // 明細が1件でもあれば取消不可（誤オープンの空注文のみ対象）
    const { rows: itemRows } = await client.query(
      'SELECT id FROM order_items WHERE order_id = $1 LIMIT 1',
      [order.id]
    );
    if (itemRows.length > 0) {
      await client.query('ROLLBACK');
      return res.status(409).json({ error: 'Cannot cancel order with items' });
    }

    await client.query('DELETE FROM orders WHERE id = $1', [order.id]);

    const { rows: remaining } = await client.query(
      `SELECT id FROM orders WHERE table_id = $1 AND status = 'open'`,
      [order.table_id]
    );
    if (remaining.length === 0) {
      await client.query(`UPDATE tables SET status = 'available' WHERE id = $1`, [order.table_id]);
    }

    await client.query('COMMIT');

    broadcast('table:status_changed', { tableId: order.table_id, status: 'available' });
    broadcast('orders:changed', { tableId: order.table_id });
    res.json({ ok: true });
  } catch (err) {
    await client.query('ROLLBACK').catch(() => {});
    next(err);
  } finally {
    client.release();
  }
});

// GET /api/orders/:orderId — 単一オーダー取得（赤伝票会計モーダル用）
router.get('/:orderId', async (req, res, next) => {
  try {
    const order = await getOrderWithItems(req.params.orderId);
    if (!order) return res.status(404).json({ error: 'Order not found' });
    res.json(order);
  } catch (err) {
    next(err);
  }
});

module.exports = router;
