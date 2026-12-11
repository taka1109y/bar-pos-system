"""予備機の PostgreSQL コンテナの操作。切り替え（本番の DB 名へ戻す）と、毎時の戻し確認が同じ部品を使う。"""
import json
import re
import time
from pathlib import Path

from barstandby.runner import Result

DB_NAME_RE = r'^[a-z_][a-z0-9_]*$'

_COUNT_KEYS = ('tables', 'menu_items', 'orders', 'order_items', 'system_settings')

_COUNTS_SQL = (
    "SELECT json_build_object("
    "'tables', (SELECT count(*) FROM tables), "
    "'menu_items', (SELECT count(*) FROM menu_items), "
    "'orders', (SELECT count(*) FROM orders), "
    "'order_items', (SELECT count(*) FROM order_items), "
    "'system_settings', (SELECT count(*) FROM system_settings))")

# 赤伝票（receipt_type='red'・再発行待ち）は status='open' のまま元の卓に残るので、
# レジの卓一覧（server/routes/orders.js）と同じく 'normal' か NULL だけを数える
_OPEN_TABLES_SQL = """SELECT COALESCE(json_agg(row_to_json(x) ORDER BY x.id), '[]'::json) FROM (
  SELECT t.id, t.name, o.guest_count, o.total_amount::float AS total,
         to_char(max(oi.created_at) AT TIME ZONE 'Asia/Tokyo', 'HH24:MI') AS last_order
  FROM orders o JOIN tables t ON t.id = o.table_id
  LEFT JOIN order_items oi ON oi.order_id = o.id
  WHERE o.status = 'open'
    AND (o.receipt_type = 'normal' OR o.receipt_type IS NULL)
  GROUP BY t.id, t.name, o.id, o.guest_count, o.total_amount
) x"""


class DbError(Exception):
    pass


def _exec(cfg, *args) -> list[str]:
    return ['docker', 'exec', '-i', cfg.db_container, *args]


def psql(runner, cfg, dbname, sql, timeout=60, *, user=None) -> Result:
    return runner.run(
        _exec(cfg, 'psql', '-U', user or cfg.db_user, '-d', dbname, '-v', 'ON_ERROR_STOP=1', '-At', '-c', sql),
        timeout=timeout)


def wait_ready(runner, cfg, timeout_s=60, sleep=time.sleep) -> bool:
    start = time.monotonic()
    # 偽の sleep（待たない）を渡されても終わるよう、回数でも止める
    for _ in range(timeout_s // 2 + 1):
        res = runner.run(['docker', 'exec', cfg.db_container, 'pg_isready', '-U', cfg.db_user], timeout=10)
        if res.returncode == 0:
            return True
        if time.monotonic() - start >= timeout_s:
            break
        sleep(2)
    return False


def ensure_role(runner, cfg, role) -> None:
    """権限を絞った DB ユーザーを（無ければ）作り、毎回その絞り込みを掛け直す。

    写しは乗っ取られたメイン機から来うるので、確認用の復元は管理者では行わない。
    パスワードは付けない（コンテナ内のソケット接続でだけ入る）。
    """
    # re.match と $ だと末尾の改行（'name\n'）が通るので、名前全体で確かめる
    if not re.fullmatch(DB_NAME_RE, role):
        raise ValueError('ユーザー名に使えない文字があります')
    create = (f"DO $$ BEGIN IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{role}') "
              f"THEN CREATE ROLE {role} LOGIN; END IF; END $$")
    # 誰かが権限を足していても戻す
    alter = f'ALTER ROLE {role} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS'
    for sql in (create, alter):
        res = psql(runner, cfg, 'postgres', sql)
        if res.returncode != 0:
            raise DbError(f'DB ユーザーの用意に失敗しました（終了コード {res.returncode}）')


def recreate_database(runner, cfg, dbname, *, owner=None) -> None:
    owner = owner or cfg.db_user
    # 名前とユーザー名は SQL に埋め込むので、コマンドを呼ぶ前に形を確かめる
    for value in (dbname, owner):
        if not re.fullmatch(DB_NAME_RE, value):
            raise ValueError('DB 名・ユーザー名に使えない文字があります')
    for sql in (f'DROP DATABASE IF EXISTS {dbname} WITH (FORCE)',
                f'CREATE DATABASE {dbname} OWNER {owner}'):
        res = psql(runner, cfg, 'postgres', sql)
        if res.returncode != 0:
            raise DbError(f'DB の作り直しに失敗しました（終了コード {res.returncode}）')


def restore_dump(runner, cfg, dump: Path, dbname, *, user=None) -> Result:
    if user is None:
        argv = _exec(cfg, 'pg_restore', '-U', cfg.db_user, '-d', dbname, '--exit-on-error')
    else:
        # --role（SET ROLE）は写しの中の RESET ROLE で破れるので使わず、必ずそのユーザーで接続する
        argv = _exec(cfg, 'pg_restore', '-U', user, '-d', dbname,
                     '--no-owner', '--no-privileges', '--exit-on-error')
    return runner.run(argv, timeout=600, stdin_path=dump)


def _json_query(runner, cfg, dbname, sql, user=None):
    res = psql(runner, cfg, dbname, sql, user=user)
    if res.returncode != 0:
        raise DbError(f'問い合わせに失敗しました（終了コード {res.returncode}）')
    try:
        return json.loads(res.stdout.decode('utf-8', 'replace'))
    except ValueError:
        raise DbError('問い合わせの結果を読めません')


def table_counts(runner, cfg, dbname, *, user=None) -> dict[str, int]:
    data = _json_query(runner, cfg, dbname, _COUNTS_SQL, user)
    if not isinstance(data, dict):
        raise DbError('件数の形が違います')
    out = {}
    for k in _COUNT_KEYS:
        v = data.get(k)
        if not isinstance(v, int) or isinstance(v, bool):
            raise DbError('件数の形が違います')
        out[k] = v
    return out


def open_tables(runner, cfg, dbname, *, user=None) -> list[dict]:
    data = _json_query(runner, cfg, dbname, _OPEN_TABLES_SQL, user)
    if not isinstance(data, list):
        raise DbError('開いている卓の形が違います')
    return data


def server_version_num(runner, cfg) -> int | None:
    res = psql(runner, cfg, 'postgres', 'SHOW server_version_num')
    if res.returncode != 0:
        return None
    text = res.stdout.decode('utf-8', 'replace').strip()
    return int(text) if text.isdigit() else None
