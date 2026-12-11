"""通知の文面。文言は計画書の表と、最後の確認の決めのとおり（1文字も変えない）。時刻は JST に直してから入れる。"""
from datetime import datetime

from . import clock


def _hm(dt: datetime) -> str:
    # md_hm は渡された時刻の月日時をそのまま使うので、先に JST へ直す
    return clock.md_hm(dt.astimezone(clock.JST))


def _hms(dt: datetime) -> str:
    return clock.md_hms(dt.astimezone(clock.JST))


def main_down(since: datetime) -> str:
    return f'メイン機のレジが止まっています（{_hm(since)} から）。店では手順書を見て、切り替えページを開いてください。'


def main_down_remind(since: datetime) -> str:
    return f'メイン機のレジはまだ止まっています（{_hm(since)} から）。'


def main_up(now: datetime) -> str:
    return f'メイン機のレジが戻りました（{_hm(now)}）。'


def pull_failing(since: datetime) -> str:
    return f'予備機への写し取りが {_hm(since)} から失敗しています。'


def pull_ok() -> str:
    return '予備機への写し取りが戻りました。'


def restore_check_failed(now: datetime) -> str:
    return f'予備機の写しを戻す確認に失敗しました（{_hm(now)}）。'


def restore_check_ok() -> str:
    return '予備機の写しを戻す確認が通りました。'


def offsite_failed(now: datetime) -> str:
    return f'店の外へのバックアップに失敗しました（{_hm(now)}）。'


def offsite_ok() -> str:
    return '店の外へのバックアップが戻りました。'


def disk_low(machine: str, pct) -> str:
    return f'{machine}のディスクの空きが少なくなっています（残り {pct}%）。'


def disk_ok(machine: str) -> str:
    return f'{machine}のディスクの空きが戻りました。'


def storage_error(now: datetime) -> str:
    return f'予備機の SD カードに異常が出ています（{_hm(now)}）。予備機の交換を検討してください。'


def ip_conflict(which: str) -> str:
    return f'店内で IP アドレスがぶつかっています（{which}）。オーナーに連絡してください。'


def ip_conflict_ok() -> str:
    return 'IP アドレスのぶつかりが解消しました。'


def version_mismatch() -> str:
    return '予備機のアプリの版がメイン機と違います。デプロイの手順に沿って予備機も更新してください。'


def version_ok() -> str:
    return '予備機のアプリの版がメイン機と同じに戻りました。'


def pg_too_old() -> str:
    return '予備機の PostgreSQL がメイン機より古いため、写しを戻せない可能性があります。'


def pg_ok() -> str:
    return '予備機の PostgreSQL の版の問題が解消しました。'


def failover_done(snapshot_at: datetime) -> str:
    return f'予備機に切り替えました（写しの時刻 {_hms(snapshot_at)}）。抜いたメイン機は、つながずにそのまま置いておいてください。'


def failover_failed(step_label: str) -> str:
    return f'予備機への切り替えに失敗しました（{step_label}）。オーナーに連絡してください。'


def active_remind(since: datetime) -> str:
    return f'予備機で営業中です（{_hm(since)} に切り替え）。メイン機を戻す作業が残っています。'


def demoted() -> str:
    return '予備機を待機に戻しました。'


# 以下は計画の表に無く、最後の確認の決め（予備機がメイン機の IP を持っているかの見張り・起動時の復帰の失敗）で足した文面


def active_ip_missing() -> str:
    return ('予備機で営業中ですが、予備機がメイン機の IP を持っていません（店の端末がレジにつながりません）。'
            'メイン機が LAN から外れていることを確かめてから、予備機の電源を抜いて挿し直してください。')


def active_ip_ok() -> str:
    return '予備機がメイン機の IP を持ちました（店の端末がレジにつながります）。'


def standby_holds_ip() -> str:
    # 「切り替えが失敗したとき」は README の節の見出し（手で IP を外す手順がある）
    return ('予備機は待機中ですが、メイン機の IP を持ったままです（メイン機とぶつかります）。'
            'オーナーは手順書の「切り替えが失敗したとき」を見て外してください。')


def standby_ip_released() -> str:
    return '予備機がメイン機の IP を外しました。'


def boot_failed() -> str:
    return '予備機を再起動しましたが、レジを戻せませんでした。オーナーに連絡してください。'


def pin_lockout(until: datetime) -> str:
    return (f'切り替えページで暗証番号のまちがいが続いたため、{_hm(until)} まで切り替えを受け付けません。'
            '店の人が入れたものでなければ、店の LAN に知らない端末がつながっていないか確かめてください。')
