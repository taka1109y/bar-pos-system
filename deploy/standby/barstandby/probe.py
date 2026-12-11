"""外から確かめる道具（HTTP・ARP・予備機が持つ IP・予備機のアプリの版）。判断は呼び出し側で行う。"""
import re
import urllib.error
import urllib.request

from . import notify

_SHA = re.compile(r'^(?:[0-9a-f]{40}|[0-9a-f]{64})$')


def http_ok(url: str, timeout: float = 5) -> bool:
    """200 のときだけ True。つながらない・遅い・200 以外は何でも False。"""
    try:
        req = urllib.request.Request(url, headers={'User-Agent': notify.USER_AGENT}, method='GET')
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status == 200
    except urllib.error.HTTPError as e:
        e.close()  # HTTPError は応答を抱えているので閉じる
        return False
    except Exception:  # noqa: BLE001 見張りは落ちずに「止まっている」と数える
        return False


def arp_present(runner, cfg, ip):
    """iputils の arping -D: 0＝重複なし（いない）・1＝重複あり（いる）・ほか＝わからない（None）。"""
    res = runner.run(['arping', '-D', '-q', '-c', '2', '-w', '3', '-I', cfg.interface, ip], timeout=15)
    if res.returncode == 0:
        return False
    if res.returncode == 1:
        return True
    return None


def holds_ip(runner, cfg, ip, *, interface_only=False):
    """予備機自身がこの IP を持っているか。interface_only なら cfg.interface だけ、既定はどのインターフェースでも。
    ip コマンドが失敗したら None（わからない）。"""
    argv = ['ip', '-o', '-4', 'addr', 'show']
    if interface_only:
        argv += ['dev', cfg.interface]
    res = runner.run(argv, timeout=10)
    if res.returncode != 0:
        return None
    # 末尾の / まで見るので、前方が同じだけの別のアドレス（…1 と …10 など）は数えない
    return f'inet {ip}/' in res.stdout.decode('utf-8', 'replace')


def announce_ip(runner, cfg, ip) -> None:
    """IP を引き継いだことを LAN に知らせる（-U は要求形・-A は応答形。機器によって効くほうが違う）。"""
    runner.run(['arping', '-U', '-c', '3', '-I', cfg.interface, ip], timeout=15)
    runner.run(['arping', '-A', '-c', '3', '-I', cfg.interface, ip], timeout=15)


def standby_commit(runner, cfg):
    res = runner.run(['git', '-c', f'safe.directory={cfg.repo_dir}', '-C', str(cfg.repo_dir),
                      'rev-parse', 'HEAD'], timeout=10)
    if res.returncode != 0:
        return None
    text = res.stdout.decode('utf-8', 'replace').strip()
    return text if _SHA.match(text) else None
