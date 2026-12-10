"""Discord への通知と、見張りサービスへの ping。

Webhook や見張りサービスの URL は URL そのものが鍵なので、どの失敗でもログに出さない。
出すのは例外の型名と HTTP の状態コードだけ（例外の文面や traceback には URL が入ることがある）。
"""
import json
import logging
import urllib.error
import urllib.request

logger = logging.getLogger('barstandby.notify')

# Discord は urllib の既定の User-Agent を拒むことがあるため、必ず付ける
USER_AGENT = 'bar-pos-standby/1.0'


def _perform(req: urllib.request.Request, timeout: float) -> bool:
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= resp.status < 300
    except urllib.error.HTTPError as e:
        # HTTPError は応答を抱えているので閉じる
        try:
            logger.warning('通知の送信に失敗しました（%s・状態コード %s）', type(e).__name__, e.code)
        finally:
            e.close()
        return False
    except Exception as e:  # noqa: BLE001 通知は呼び出し側を止めない（例外の文面は URL を含みうるので出さない）
        logger.warning('通知の送信に失敗しました（%s）', type(e).__name__)
        return False


def send_discord(url: str, content: str, timeout: float = 10) -> bool:
    try:
        req = urllib.request.Request(
            url,
            data=json.dumps({'content': content}, ensure_ascii=False).encode('utf-8'),
            headers={'Content-Type': 'application/json', 'User-Agent': USER_AGENT},
            method='POST')
    except Exception as e:  # noqa: BLE001 URL の形が悪いときもここ
        logger.warning('通知の送信に失敗しました（%s）', type(e).__name__)
        return False
    return _perform(req, timeout)


def ping(url: str, timeout: float = 10) -> bool:
    try:
        req = urllib.request.Request(url, headers={'User-Agent': USER_AGENT}, method='GET')
    except Exception as e:  # noqa: BLE001
        logger.warning('見張りサービスへの ping に失敗しました（%s）', type(e).__name__)
        return False
    return _perform(req, timeout)
