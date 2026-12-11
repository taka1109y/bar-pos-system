"""店の外（クラウド）への毎日の暗号化バックアップ（restic）。
保存先の URL・鍵・パスワードは秘密。ログ・通知・例外の文面に絶対に出さない
（restic の出力にも入りうるので、出力そのものを記録しない）。"""
import logging
import re
from pathlib import Path

from barstandby import messages, snapshots
from barstandby.config import ConfigError, check_private

log = logging.getLogger('barstandby.offsite')

_KEY = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
_REQUIRED = ('RESTIC_REPOSITORY', 'RESTIC_PASSWORD_FILE')
# root の処理なので呼び出し元の PATH は使わず固定する
_BASE_ENV = {'PATH': '/usr/local/sbin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin', 'HOME': '/root'}
_TIMEOUT = 3600


def load_env(path: Path) -> dict[str, str]:
    """KEY=VALUE の行を読む。誤りの文面には行番号と鍵の名前だけを入れ、値は入れない。"""
    check_private(path)
    out: dict[str, str] = {}
    for no, raw in enumerate(Path(path).read_text(encoding='utf-8').splitlines(), 1):
        line = raw.strip()
        if not line or line.startswith('#'):
            continue
        key, sep, value = line.partition('=')
        if not sep:
            raise ConfigError(f'{no} 行目に = がありません')
        key = key.strip()
        if not _KEY.match(key):
            raise ConfigError(f'{no} 行目の鍵の形が正しくありません')
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in '\'"':
            value = value[1:-1]
        out[key] = value
    for k in _REQUIRED:
        if not out.get(k):
            raise ConfigError(f'{k} が設定されていません', key=k)
    return out


def run_offsite(cfg, *, runner, alerts, now) -> str:
    """最新の写しと画像を restic で店の外へ送る。'ok' | 'failed' | 'no_snapshot'。"""
    latest = snapshots.latest(cfg)
    if latest is None:
        log.warning('送る写しがありません')
        return 'no_snapshot'

    def fail() -> str:
        alerts.fire('offsite_failed', messages.offsite_failed(now), now)
        return 'failed'

    try:
        env = load_env(cfg.offsite_env_file)
    except (ConfigError, OSError, UnicodeError) as e:
        log.error('offsite の env ファイルを読めません: %s', type(e).__name__)
        return fail()
    full_env = {**_BASE_ENV, **env}
    steps = (
        ('backup', ['restic', 'backup', '--tag', 'bar-pos', '--host', 'bar-pos-standby',
                    str(latest.path), str(cfg.uploads_dir)]),
        # 写しのファイル名は毎日変わる。restic の forget は既定で host,paths ごとに数えるため、
        # --group-by host,tags が無いと毎回別の組になり --keep-daily 90 が効かず何も消えない
        ('forget', ['restic', 'forget', '--tag', 'bar-pos', '--host', 'bar-pos-standby',
                    '--group-by', 'host,tags', '--keep-daily', '90', '--prune']),
    )
    for name, argv in steps:
        res = runner.run(argv, timeout=_TIMEOUT, env=full_env, clean_env=True)
        if res.returncode != 0:
            # restic の出力は保存先や鍵を含みうるので出さない
            log.error('restic %s exit:%d', name, res.returncode)
            return fail()
    alerts.clear('offsite_failed', now, messages.offsite_ok())
    return 'ok'
