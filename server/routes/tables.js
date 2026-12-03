const express = require('express');
const router = express.Router();
const { query, pool } = require('../db/database');
const { broadcast } = require('../services/socketService');
// 店内配置（フロアレイアウト）の範囲・重なり判定
const { validateLayoutItem, validateLayout } = require('../utils/tableLayout');

const VALID_TYPES = ['table', 'counter'];
// 配置4列（GET / POST / PATCH の返却列に共通で付ける）
const LAYOUT_COLS = 'layout_x, layout_y, layout_w, layout_h';

// GET /api/tables
// 既定では is_active=TRUE のみ返す（レジ・お客さん画面用）。
// 管理画面は ?include_archived=true でアーカイブ済み（is_active=FALSE）も含めて取得する。
router.get('/', async (req, res, next) => {
  try {
    const includeArchived = req.query.include_archived === 'true';
    const activeFilter = includeArchived ? '' : 'AND is_active = TRUE';
    const { rows } = await query(
      `SELECT id, name, table_type, status, is_active, ${LAYOUT_COLS} FROM tables WHERE table_type != 'immediate' ${activeFilter} ORDER BY id`
    );
    res.json(rows);
  } catch (err) {
    next(err);
  }
});

// GET /api/tables/immediate — 即会計専用テーブルを返す（/:id の前に配置）
router.get('/immediate', async (_req, res, next) => {
  try {
    const { rows } = await query(`SELECT id, name, table_type, status FROM tables WHERE table_type = 'immediate' LIMIT 1`);
    if (!rows[0]) return res.status(404).json({ error: 'Immediate table not found' });
    res.json(rows[0]);
  } catch (err) {
    next(err);
  }
});

// PUT /api/tables/layout — 店内配置の一括保存（/:id 系より前に配置）
// body: [{ id, layout_x, layout_y, layout_w, layout_h }]（クライアントは変更行のみ送る。全件でも差分でも安全）
// DB の現在値に body を重ねた「保存後の全体像」で範囲・重なりを検証し、NG なら 400 で何も更新しない。
router.put('/layout', async (req, res, next) => {
  try {
    const body = req.body;
    if (!Array.isArray(body)) return res.status(400).json({ error: 'body must be an array' });
    for (const item of body) {
      if (!item || !Number.isInteger(item.id)) return res.status(400).json({ error: 'each item needs an integer id' });
    }

    // 検証と更新を同一トランザクションで行い、対象行を FOR UPDATE でロックする
    // （別端末の同時保存が双方とも旧状態で検証を通過して重なりが入るのを防ぐ）
    const client = await pool.connect();
    try {
      await client.query('BEGIN');
      // 配置対象（有効かつ即会計以外）の現在値
      const { rows: current } = await client.query(
        `SELECT id, name, layout_x, layout_y, layout_w, layout_h FROM tables WHERE is_active = TRUE AND table_type != 'immediate' FOR UPDATE`
      );
      const nameOf = new Map(current.map((r) => [r.id, r.name]));
      const byId = new Map(current.map((r) => [r.id, { ...r }]));
      for (const item of body) {
        if (!byId.has(item.id)) {
          await client.query('ROLLBACK');
          return res.status(400).json({ error: `unknown table id: ${item.id}` });
        }
        const cur = byId.get(item.id);
        byId.set(item.id, {
          id: item.id,
          layout_x: item.layout_x === undefined ? cur.layout_x : item.layout_x,
          layout_y: item.layout_y === undefined ? cur.layout_y : item.layout_y,
          layout_w: item.layout_w === undefined ? cur.layout_w : item.layout_w,
          layout_h: item.layout_h === undefined ? cur.layout_h : item.layout_h,
        });
      }
      const result = validateLayout([...byId.values()]);
      if (!result.ok) {
        await client.query('ROLLBACK');
        // エラー文言の「id」をテーブル名に置き換える（画面にそのまま出すため）
        const msg = result.error.replace(/「(\d+)」/g, (m, id) => `「${nameOf.get(Number(id)) ?? id}」`);
        return res.status(400).json({ error: msg });
      }

      for (const item of body) {
        const m = byId.get(item.id);
        await client.query(
          'UPDATE tables SET layout_x = $1, layout_y = $2, layout_w = $3, layout_h = $4 WHERE id = $5',
          [m.layout_x, m.layout_y, m.layout_w, m.layout_h, item.id]
        );
      }
      await client.query('COMMIT');
    } catch (err) {
      await client.query('ROLLBACK');
      throw err;
    } finally {
      client.release();
    }

    broadcast('tables:changed', {});
    res.json({ ok: true, updated: body.length });
  } catch (err) {
    next(err);
  }
});

// POST /api/tables
router.post('/', async (req, res, next) => {
  try {
    const { name, table_type = 'table' } = req.body;
    if (!name || typeof name !== 'string' || name.trim().length === 0) {
      return res.status(400).json({ error: 'name is required' });
    }
    if (name.length > 100) {
      return res.status(400).json({ error: 'name must be 100 characters or fewer' });
    }
    if (!VALID_TYPES.includes(table_type)) {
      return res.status(400).json({ error: 'table_type must be table or counter' });
    }
    const { rows } = await query(
      `INSERT INTO tables (name, table_type) VALUES ($1, $2) RETURNING id, name, table_type, status, ${LAYOUT_COLS}`,
      [name.trim(), table_type]
    );
    res.status(201).json(rows[0]);
  } catch (err) {
    next(err);
  }
});

// PATCH /api/tables/:id
router.patch('/:id', async (req, res, next) => {
  try {
    const { name, table_type, status, is_active } = req.body;
    const { rows: existing } = await query(`SELECT id, ${LAYOUT_COLS} FROM tables WHERE id = $1`, [req.params.id]);
    if (!existing[0]) return res.status(404).json({ error: 'Table not found' });

    // 配置4列（互換・デバッグ用の個別更新）。送られた分だけ DB 現在値にマージして範囲検証する
    const layoutKeys = ['layout_x', 'layout_y', 'layout_w', 'layout_h'];
    const layoutPatch = {};
    for (const k of layoutKeys) if (req.body[k] !== undefined) layoutPatch[k] = req.body[k];
    const hasLayout = Object.keys(layoutPatch).length > 0;
    if (hasLayout) {
      const merged = { id: existing[0].id, ...existing[0], ...layoutPatch };
      const layoutErr = validateLayoutItem(merged);
      if (layoutErr) return res.status(400).json({ error: layoutErr });
    }

    if (is_active !== undefined && typeof is_active !== 'boolean') {
      return res.status(400).json({ error: 'is_active must be a boolean' });
    }

    if (name !== undefined) {
      if (typeof name !== 'string' || name.trim().length === 0) {
        return res.status(400).json({ error: 'name must not be empty' });
      }
      if (name.length > 100) {
        return res.status(400).json({ error: 'name must be 100 characters or fewer' });
      }
    }
    if (table_type !== undefined && !VALID_TYPES.includes(table_type)) {
      return res.status(400).json({ error: 'table_type must be table or counter' });
    }

    const updates = [];
    const values = [];
    let idx = 1;
    if (name !== undefined)       { updates.push(`name = $${idx++}`);       values.push(name.trim()); }
    if (table_type !== undefined) { updates.push(`table_type = $${idx++}`); values.push(table_type); }
    if (status !== undefined)     { updates.push(`status = $${idx++}`);     values.push(status); }
    if (is_active !== undefined)  { updates.push(`is_active = $${idx++}`);  values.push(is_active); }
    for (const k of Object.keys(layoutPatch)) { updates.push(`${k} = $${idx++}`); values.push(layoutPatch[k]); }

    if (updates.length === 0) return res.status(400).json({ error: 'No fields to update' });

    values.push(req.params.id);
    const { rows } = await query(
      `UPDATE tables SET ${updates.join(', ')} WHERE id = $${idx} RETURNING id, name, table_type, status, is_active, ${LAYOUT_COLS}`,
      values
    );

    if (status !== undefined) {
      broadcast('table:status_changed', { tableId: rows[0].id, status: rows[0].status });
    }
    if (is_active !== undefined) {
      broadcast('tables:changed', {});
    }
    // 配置が変わったらレジ画面に再取得させる（is_active と同時指定でも二重送信は無害）
    if (hasLayout && is_active === undefined) {
      broadcast('tables:changed', {});
    }

    res.json(rows[0]);
  } catch (err) {
    next(err);
  }
});

// DELETE /api/tables/:id
router.delete('/:id', async (req, res, next) => {
  try {
    const { rows } = await query('SELECT id FROM tables WHERE id = $1', [req.params.id]);
    if (!rows[0]) return res.status(404).json({ error: 'Table not found' });

    const { rows: openOrders } = await query(
      `SELECT id FROM orders WHERE table_id = $1 AND status = 'open'`,
      [req.params.id]
    );
    if (openOrders.length > 0) {
      return res.status(409).json({ error: 'Cannot delete table with open orders' });
    }

    // 売上履歴があるテーブルは物理削除すると帳簿(orders.table_id)が壊れるため、
    // ハード削除せず is_active=FALSE でアーカイブ（非表示）する。履歴が無ければ従来どおり物理削除。
    const { rows: allOrders } = await query(
      'SELECT id FROM orders WHERE table_id = $1 LIMIT 1',
      [req.params.id]
    );
    if (allOrders.length > 0) {
      // 旧: await query('UPDATE tables SET is_active = FALSE WHERE id = $1', [req.params.id]);
      // アーカイブ時は配置も未設定に戻す（復元後に他テーブルと重ならないよう、置き直してもらう）
      await query('UPDATE tables SET is_active = FALSE, layout_x = NULL, layout_y = NULL WHERE id = $1', [req.params.id]);
      broadcast('tables:changed', {});
      return res.json({ ok: true, archived: true });
    }

    await query('DELETE FROM tables WHERE id = $1', [req.params.id]);
    broadcast('tables:changed', {});
    res.json({ ok: true, deleted: true });
  } catch (err) {
    next(err);
  }
});

module.exports = router;
