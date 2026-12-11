"""予備機のコマンド（bar-pos-standby）。systemd・sudo・オーナーが呼ぶ入口をここに集める。

ログは標準エラー（journald が受けて時刻を付ける）。標準出力に出すのは JSON と check-config の結果だけ。
秘密（Webhook の URL・暗証番号・鍵）はログにも出力にも出さない。
"""
import argparse
import base64
import getpass
import hashlib
import hmac
import json
import logging
import signal
import sys
from datetime import timedelta
from pathlib import Path

from barstandby import (alerts as alerts_mod, clock, failover, messages, notify, offsite, pin, probe,
                        restorecheck, root_helper, tick)
from barstandby.config import ConfigError, check_private, load_config, load_secrets
from barstandby.runner import Runner
from barstandby.transport import LocalTransport, SshTransport

DEFAULT_CONFIG = '/etc/bar-pos-standby/standby.conf'
SUBCOMMANDS = ['tick', 'restore-check', 'offsite', 'failover-run', 'boot', 'demote', 'web',
               'root-probe', 'root-failover', 'set-pin', 'pause', 'resume', 'status', 'check-config']

log = logging.getLogger('barstandby.cli')


# --- 共通の道具 ---

def read_attempt(stream) -> str:
    """標準入力の1行を暗証番号の試行として読む。長さは64文字まで・末尾の改行は外す。"""
    return stream.readline(64).rstrip('\r\n')


def install_sigterm_as_exception():
    """1回目の SIGTERM は failover.Terminated にし、2回目からは無視する。元の受け手を返す。

    切り替えの途中で時間切れ（TimeoutStartSec）になっても、run_failover の巻き戻しと
    失敗の通知・印の削除を走らせるため。巻き戻しの最中に再び例外で割り込まれないよう2回目は無視する。
    """
    fired = []

    def handler(signum, frame):
        if fired:
            return
        fired.append(True)
        raise failover.Terminated('SIGTERM')

    return signal.signal(signal.SIGTERM, handler)


def known_hosts_has(path: Path, ip: str) -> bool:
    """known_hosts に ip（または [ip]:22）の行があるか。平文もハッシュ（|1|salt|hash）も読む。ssh-keygen は使わない。"""
    wanted = [ip, f'[{ip}]:22']
    try:
        text = Path(path).read_text(encoding='utf-8')
    except (OSError, UnicodeError):
        return False
    for line in text.splitlines():
        parts = line.split()
        # コメント・空行・@revoked などの印付きの行は数えない
        if len(parts) < 2 or parts[0].startswith(('#', '@')):
            continue
        field = parts[0]
        if field.startswith('|1|'):
            try:
                _, _, salt_b64, hash_b64 = field.split('|', 3)
                salt = base64.b64decode(salt_b64)
                want_hash = base64.b64decode(hash_b64)
            except ValueError:
                continue
            for host in wanted:
                if hmac.compare_digest(hmac.new(salt, host.encode(), hashlib.sha1).digest(), want_hash):
                    return True
        elif any(h in wanted for h in field.split(',')):
            return True
    return False


def _load_secrets_quietly(cfg):
    """秘密を読む。読めなくても通知なしで続ける（切り替えは通知が無くても止めない）。理由だけ出し、値は出さない。"""
    try:
        return load_secrets(cfg.secrets_file)
    except ConfigError as e:
        log.warning('秘密のファイルを使えません（%s）。通知なしで続けます', e)
    except Exception as e:  # noqa: BLE001 文字コードの誤りなども含め、値を出さず型名だけ。通知なしで続ける
        log.warning('秘密のファイルを読めません（%s）。通知なしで続けます', type(e).__name__)
    return None


def _notifier(cfg):
    """(secrets, AlertBook) を返す。Webhook が無ければ送らず False（警告は1回だけ）。"""
    secrets = _load_secrets_quietly(cfg)
    url = secrets.discord_webhook_url if secrets else None
    warned = []

    def send(message: str) -> bool:
        if url:
            return notify.send_discord(url, message)
        if not warned:
            warned.append(True)
            log.warning('通知先が未設定です')
        return False

    mention = secrets.discord_mention if secrets else ''
    return secrets, alerts_mod.AlertBook(cfg.state_dir / 'alerts.json', send, mention=mention)


# --- サブコマンド ---

def cmd_tick(cfg, args) -> int:
    secrets, book = _notifier(cfg)
    runner = Runner()

    def transport_for(active):
        # 本番中は自分の DB から、待機中はメイン機から写す
        return LocalTransport(cfg, runner) if active else SshTransport(cfg, runner)

    try:
        tick.run_tick(cfg, secrets, runner=runner, http_get=probe.http_ok,
                      transport_for=transport_for, alerts=book, now=clock.now())
    except Exception as e:  # noqa: BLE001 例外の文面は出さない（型名だけ）
        log.error('毎分の処理で想定外の例外（%s）', type(e).__name__)
        return 1
    return 0


def cmd_restore_check(cfg, args) -> int:
    _, book = _notifier(cfg)
    outcome = restorecheck.run_restore_check(cfg, Runner(), book, clock.now())
    log.info('戻せるかの確認: %s', outcome.kind)
    return 1 if outcome.kind == 'failed' else 0


def cmd_offsite(cfg, args) -> int:
    _, book = _notifier(cfg)
    result = offsite.run_offsite(cfg, runner=Runner(), alerts=book, now=clock.now())
    log.info('店の外へのバックアップ: %s', result)
    return 1 if result == 'failed' else 0


def cmd_failover_run(cfg, args) -> int:
    install_sigterm_as_exception()
    _, book = _notifier(cfg)
    try:
        result = failover.run_failover(cfg, runner=Runner(), http_get=probe.http_ok, alerts=book,
                                       now_fn=clock.now)
    except failover.Terminated:
        # 手順の外で止められた（traceback は出さない）
        log.error('切り替えが systemd に止められました')
        return 1
    if 'error' in result:
        log.error('切り替えを始められませんでした（%s）', result['error'])
        return 1
    log.info('切り替え: %s', result.get('state'))
    return 1 if result.get('state') == 'failed' else 0


def boot_and_notify(cfg, *, runner, alerts, now, **boot_kw) -> int:
    """起動時の復帰。例外で止まったら型名だけログに出し、メンション付きで1回知らせて 1 を返す。
    'standby'・'restored'・'conflict'・'unknown' は 0（conflict の知らせは run_boot が出す。unknown は毎分の見張りが出す）。
    boot_kw は run_boot へそのまま渡す（テストで待ちと読み取りを差し替える）。"""
    try:
        result = failover.run_boot(cfg, runner=runner, alerts=alerts, now=now, **boot_kw)
    except Exception as e:  # noqa: BLE001 例外の文面は出さない（型名だけ）
        log.error('起動時の復帰に失敗しました（%s）', type(e).__name__)
        try:
            # 一時停止中でも送る（IP は名乗れたのにレジが上がらないと、毎分の見張りでは気付けない）
            alerts.send_now(messages.boot_failed(), mention=True)
        except Exception as e2:  # noqa: BLE001
            log.warning('復帰の失敗の通知を送れませんでした（%s）', type(e2).__name__)
        return 1
    log.info('起動時の復帰: %s', result)
    return 0


def cmd_boot(cfg, args) -> int:
    _, book = _notifier(cfg)
    return boot_and_notify(cfg, runner=Runner(), alerts=book, now=clock.now())


def cmd_demote(cfg, args) -> int:
    _, book = _notifier(cfg)
    try:
        failover.run_demote(cfg, runner=Runner(), alerts=book, now=clock.now())
    except RuntimeError as e:
        print(f'待機へ戻せませんでした: {e}', file=sys.stderr)
        return 1
    print('予備機を待機に戻しました。')
    return 0


def cmd_web(cfg, args) -> int:
    from barstandby import web  # 画面だけ使うときに読み込めばよい
    # 店の LAN のノート PC から開くので全部のインターフェースで待つ
    web.make_server(cfg, '0.0.0.0', cfg.web_port).serve_forever()
    return 0


def cmd_root_probe(cfg, args) -> int:
    out = root_helper.probe(cfg, runner=Runner(), http_get=probe.http_ok, now=clock.now())
    print(json.dumps(out, ensure_ascii=False, default=str))
    return 0


def cmd_root_failover(cfg, args) -> int:
    attempt = read_attempt(sys.stdin)
    _, alerts = _notifier(cfg)  # 締め出しが始まったときの知らせ用（送れなくても依頼の処理は続ける）
    out = root_helper.request_failover(cfg, runner=Runner(), http_get=probe.http_ok,
                                       attempt=attempt, now=clock.now(), alerts=alerts)
    print(json.dumps(out, ensure_ascii=False))
    return 0


def cmd_set_pin(cfg, args) -> int:
    first = getpass.getpass('新しい暗証番号（4〜8桁の数字）: ')
    second = getpass.getpass('もう一度: ')
    if first != second:
        print('2回の入力が一致しません', file=sys.stderr)
        return 1
    try:
        pin.set_pin(cfg.pin_file, first)
    except ValueError:
        print('暗証番号は4〜8桁の数字にしてください', file=sys.stderr)
        return 1
    print('暗証番号を保存しました。')
    return 0


def cmd_pause(cfg, args) -> int:
    until = clock.now() + timedelta(minutes=args.minutes)
    alerts_mod.AlertBook(cfg.state_dir / 'alerts.json', lambda m: False).pause(until)
    print(f'通知を {args.minutes} 分止めました（{clock.md_hm(until)} まで）')
    return 0


def cmd_resume(cfg, args) -> int:
    alerts_mod.AlertBook(cfg.state_dir / 'alerts.json', lambda m: False).resume()
    print('通知を再開しました。')
    return 0


def cmd_status(cfg, args) -> int:
    out = root_helper.probe(cfg, runner=Runner(), http_get=probe.http_ok, now=clock.now())
    print(json.dumps(out, ensure_ascii=False, indent=2, default=str))
    return 0


def _check_items(cfg):
    """check-config の項目。(名前, 検査) の並びで、検査は通れば何も返さず、だめなら例外を投げる。
    理由は決まった文か ConfigError の文か例外の型名だけにし、値は出さない。"""
    box = {}

    def secrets_private():
        check_private(cfg.secrets_file)
        box['secrets'] = load_secrets(cfg.secrets_file)

    def discord():
        s = box.get('secrets')
        if s is None:
            raise ConfigError('秘密のファイルを使えません')
        if not s.discord_webhook_url:
            raise ConfigError('Webhook が入っていません')

    def healthcheck():
        s = box.get('secrets')
        if s is None:
            raise ConfigError('秘密のファイルを使えません')
        if not s.healthcheck_ping_url:
            raise ConfigError('ping の URL が入っていません')

    def pin_item():
        if not pin.is_set(cfg.pin_file):
            raise ConfigError('暗証番号が未設定です')
        check_private(cfg.pin_file)

    def offsite_item():
        env = offsite.load_env(cfg.offsite_env_file)
        check_private(Path(env['RESTIC_PASSWORD_FILE']))

    def ssh_key():
        check_private(cfg.ssh_key)

    def host_key():
        try:
            mode = Path(cfg.known_hosts).stat().st_mode
        except OSError:
            raise ConfigError('known_hosts を読めません') from None
        if mode & 0o022:
            raise ConfigError('known_hosts にグループや他人が書き込めます')
        if not known_hosts_has(cfg.known_hosts, cfg.main_ip):
            raise ConfigError('メイン機のホスト鍵が known_hosts にありません')

    return [('秘密ファイルの権限', secrets_private), ('Discord', discord), ('見張りサービス', healthcheck),
            ('暗証番号', pin_item), ('店の外のバックアップの設定', offsite_item),
            ('SSH の鍵', ssh_key), ('メイン機のホスト鍵', host_key)]


def cmd_check_config(config_path: str) -> int:
    try:
        cfg = load_config(Path(config_path))
    except ConfigError as e:
        print(f'設定ファイル: NG（{e}）')
        return 1
    print('設定ファイル: OK')
    bad = 0
    for name, fn in _check_items(cfg):
        try:
            fn()
        except ConfigError as e:
            print(f'{name}: NG（{e}）')
            bad += 1
        except Exception as e:  # noqa: BLE001 値が入りうるので型名だけ
            print(f'{name}: NG（{type(e).__name__}）')
            bad += 1
        else:
            print(f'{name}: OK')
    return 1 if bad else 0


_COMMANDS = {
    'tick': cmd_tick, 'restore-check': cmd_restore_check, 'offsite': cmd_offsite,
    'failover-run': cmd_failover_run, 'boot': cmd_boot, 'demote': cmd_demote, 'web': cmd_web,
    'root-probe': cmd_root_probe, 'root-failover': cmd_root_failover, 'set-pin': cmd_set_pin,
    'pause': cmd_pause, 'resume': cmd_resume, 'status': cmd_status,
}


def _minutes(s: str) -> int:
    try:
        n = int(s)
    except ValueError:
        raise argparse.ArgumentTypeError('分は整数で指定してください') from None
    if not 1 <= n <= 1440:
        raise argparse.ArgumentTypeError('分は 1〜1440 で指定してください')
    return n


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog='bar-pos-standby', description='予備機のコマンド')
    p.add_argument('--config', default=DEFAULT_CONFIG, help='設定ファイル（既定: %(default)s）')
    sub = p.add_subparsers(dest='sub', required=True, metavar='<サブコマンド>')
    helps = {
        'tick': '毎分の見張りと写し取り', 'restore-check': '最新の写しを戻せるか確かめる',
        'offsite': '店の外へバックアップを送る', 'failover-run': '予備機へ切り替える（systemd から）',
        'boot': '再起動後の復帰', 'demote': '予備機を待機へ戻す（レジを止め MAIN_IP を外す。メイン機を MAIN_IP に戻す前に行う）',
        'web': '切り替えページを出す', 'root-probe': '（内部）状態を JSON で返す',
        'root-failover': '（内部）標準入力の暗証番号で切り替えを依頼する',
        'set-pin': '暗証番号を決める', 'pause': '通知を一時停止する', 'resume': '通知を再開する',
        'status': '状態を見る', 'check-config': '設定がそろっているか確かめる',
    }
    for name in SUBCOMMANDS:
        sp = sub.add_parser(name, help=helps[name], description=helps[name])
        if name == 'demote':
            sp.add_argument('--yes', action='store_true', help='README「メイン機へ戻す」の手順③で、メイン機を MAIN_IP に戻す前に付ける')
        if name == 'pause':
            sp.add_argument('minutes', type=_minutes, metavar='分', help='1〜1440')
    return p


def main(argv=None) -> int:
    logging.basicConfig(level=logging.INFO, format='%(levelname)s %(name)s: %(message)s', stream=sys.stderr)
    args = build_parser().parse_args(argv)
    if args.sub == 'check-config':
        return cmd_check_config(args.config)
    if args.sub == 'demote' and not args.yes:
        print('予備機のレジを止め、メイン機のアドレス（MAIN_IP）を外します。メイン機を MAIN_IP に戻す前に、'
              'README「メイン機へ戻す」の手順③として --yes を付けて実行してください', file=sys.stderr)
        return 2
    try:
        cfg = load_config(Path(args.config))
    except ConfigError as e:
        # 値は出さない（ConfigError の文は値を含まない）
        print(f'設定を読めません: {e}', file=sys.stderr)
        return 1
    return _COMMANDS[args.sub](cfg, args)


if __name__ == '__main__':
    sys.exit(main())
