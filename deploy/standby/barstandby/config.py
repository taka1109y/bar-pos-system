"""設定（INI）と秘密の読み込み。例外の文面・key に設定の値（URL・トークン等）を入れない。"""
import configparser
from dataclasses import dataclass
from pathlib import Path


class ConfigError(Exception):
    def __init__(self, message: str, key: str = ''):
        super().__init__(message)
        self.key = key


@dataclass(frozen=True)
class Config:
    main_ip: str
    ssh_user: str
    standby_ip: str
    ssh_key: Path = Path('/etc/bar-pos-standby/ssh/id_ed25519')
    known_hosts: Path = Path('/etc/bar-pos-standby/ssh/known_hosts')
    interface: str = 'eth0'
    prefix_len: int = 24
    repo_dir: Path = Path('/opt/bar-pos-system')
    compose_project: str = 'bar-pos-system'
    data_dir: Path = Path('/var/lib/bar-pos-standby')
    run_dir: Path = Path('/run/bar-pos-standby')
    db_container: str = 'bar-pos-postgres'
    db_user: str = 'bar'
    db_name: str = 'bardb'
    check_db_name: str = 'bardb_check'
    check_role: str = 'barstandby_check'
    export_script: Path = Path('/usr/local/sbin/bar-pos-export')
    web_port: int = 8080
    root_helper: Path = Path('/usr/local/sbin/bar-pos-standby')
    web_use_sudo: bool = True
    secrets_file: Path = Path('/etc/bar-pos-standby/secrets.conf')
    pin_file: Path = Path('/etc/bar-pos-standby/pin.json')
    offsite_env_file: Path = Path('/etc/bar-pos-standby/offsite.env')
    keep_all_hours: int = 2
    keep_hourly_hours: int = 48
    keep_daily_days: int = 30
    day_boundary_hour: int = 9
    main_down_after: int = 3
    remind_minutes: int = 60
    pull_stale_minutes: int = 5
    disk_free_min_pct: int = 15
    image_sync_minutes: int = 10
    pin_max_failures: int = 5
    pin_lock_minutes: int = 5

    @property
    def snapshots_dir(self) -> Path:
        return self.data_dir / 'snapshots'

    @property
    def incoming_dir(self) -> Path:
        return self.data_dir / 'incoming'

    @property
    def uploads_dir(self) -> Path:
        return self.data_dir / 'uploads'

    @property
    def state_dir(self) -> Path:
        return self.data_dir / 'state'

    @property
    def active_file(self) -> Path:
        return self.state_dir / 'active.json'

    @property
    def main_health_url(self) -> str:
        return f'http://{self.main_ip}/api/tables'

    @property
    def compose_argv(self) -> list:
        return ['docker', 'compose', '-p', self.compose_project,
                '--project-directory', str(self.repo_dir),
                '-f', str(self.repo_dir / 'docker-compose.yml'),
                '-f', str(self.repo_dir / 'deploy/standby/compose.standby.yml')]


def _parse(path: Path) -> configparser.ConfigParser:
    cp = configparser.ConfigParser(interpolation=None)
    try:
        with open(path, encoding='utf-8') as f:
            cp.read_file(f)
    except OSError:
        raise ConfigError('設定ファイルを読めません', key=str(path)) from None
    except configparser.Error:
        raise ConfigError('設定ファイルの書式が正しくありません', key=str(path)) from None
    return cp


def _bool(s: str) -> bool:
    return s.strip().lower() in ('1', 'true', 'yes', 'on')


# (INI の節.名, フィールド名, 型, 必須か)。既定値は Config 側が持つ
_KEYS = [
    ('main.ip', 'main_ip', str, True),
    ('main.ssh_user', 'ssh_user', str, True),
    ('main.ssh_key', 'ssh_key', Path, False),
    ('main.known_hosts', 'known_hosts', Path, False),
    ('standby.ip', 'standby_ip', str, True),
    ('standby.interface', 'interface', str, False),
    ('standby.prefix_len', 'prefix_len', int, False),
    ('standby.repo_dir', 'repo_dir', Path, False),
    ('standby.compose_project', 'compose_project', str, False),
    ('standby.data_dir', 'data_dir', Path, False),
    ('standby.run_dir', 'run_dir', Path, False),
    ('standby.db_container', 'db_container', str, False),
    ('standby.db_user', 'db_user', str, False),
    ('standby.db_name', 'db_name', str, False),
    ('standby.check_db_name', 'check_db_name', str, False),
    ('standby.check_role', 'check_role', str, False),
    ('standby.export_script', 'export_script', Path, False),
    ('web.port', 'web_port', int, False),
    ('web.root_helper', 'root_helper', Path, False),
    ('web.use_sudo', 'web_use_sudo', _bool, False),
    ('files.secrets', 'secrets_file', Path, False),
    ('files.pin', 'pin_file', Path, False),
    ('files.offsite_env', 'offsite_env_file', Path, False),
    ('keep.all_hours', 'keep_all_hours', int, False),
    ('keep.hourly_hours', 'keep_hourly_hours', int, False),
    ('keep.daily_days', 'keep_daily_days', int, False),
    ('keep.day_boundary_hour', 'day_boundary_hour', int, False),
    ('alerts.main_down_after', 'main_down_after', int, False),
    ('alerts.remind_minutes', 'remind_minutes', int, False),
    ('alerts.pull_stale_minutes', 'pull_stale_minutes', int, False),
    ('alerts.disk_free_min_pct', 'disk_free_min_pct', int, False),
    ('intervals.image_sync_minutes', 'image_sync_minutes', int, False),
    ('pin.max_failures', 'pin_max_failures', int, False),
    ('pin.lock_minutes', 'pin_lock_minutes', int, False),
]


def load_config(path: Path) -> Config:
    cp = _parse(Path(path))
    values = {}
    for key, field, typ, required in _KEYS:
        section, name = key.split('.', 1)
        raw = cp.get(section, name, fallback='').strip()
        if not raw:
            if required:
                raise ConfigError(f'必須の設定がありません: {key}', key=key)
            continue
        try:
            values[field] = typ(raw)
        except ValueError:
            # 値そのものは文面に入れない
            raise ConfigError(f'設定の値の形が正しくありません: {key}', key=key) from None
    cfg = Config(**values)
    check_safe_names(cfg)
    return cfg


def check_safe_names(cfg) -> None:
    """毎時の確認は check_db_name を強制的に消して作り直し、check_role の権限を絞る。
    本番の DB 名・DB ユーザー・postgres と同じ名前だと、営業中の DB を消す・ただ1人の管理者の権限を外すので受け付けない。
    文には値を入れない。"""
    if cfg.check_db_name == cfg.db_name:
        raise ConfigError('確認用の DB 名（check_db_name）が本番の DB 名（db_name）と同じです',
                          key='standby.check_db_name')
    if cfg.check_role in (cfg.db_user, 'postgres'):
        raise ConfigError('確認用の DB ユーザー（check_role）が本番の DB ユーザーか postgres と同じです',
                          key='standby.check_role')


@dataclass(frozen=True)
class Secrets:
    discord_webhook_url: str | None
    discord_mention: str
    healthcheck_ping_url: str | None


def check_private(path: Path) -> None:
    """自分以外が読める・書ける秘密のファイルは受け付けない。"""
    try:
        mode = Path(path).stat().st_mode
    except OSError:
        raise ConfigError('秘密のファイルを読めません', key=str(path)) from None
    if mode & 0o077:
        raise ConfigError('秘密のファイルの権限が広すぎます（0600 にしてください）', key=str(path))


def load_secrets(path: Path) -> Secrets:
    check_private(path)
    cp = _parse(Path(path))
    hook = cp.get('discord', 'webhook_url', fallback='').strip() or None
    mention = cp.get('discord', 'mention', fallback='').strip()
    ping = cp.get('healthcheck', 'ping_url', fallback='').strip() or None
    if hook and not hook.startswith(('https://discord.com/api/webhooks/',
                                     'https://discordapp.com/api/webhooks/')):
        raise ConfigError('Discord の Webhook URL の形が正しくありません', key='discord.webhook_url')
    if ping and not ping.startswith('https://hc-ping.com/'):
        raise ConfigError('見張りサービスの URL の形が正しくありません', key='healthcheck.ping_url')
    return Secrets(hook, mention, ping)
