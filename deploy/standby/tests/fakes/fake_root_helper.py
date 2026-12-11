#!/usr/bin/env python3
"""テスト用の偽の root 補助コマンド。呼ばれた引数と標準入力を記録し、決まった JSON を返す。

環境変数: FAKE_ROOT_RECORD（記録先）・FAKE_PROBE_JSON（root-probe の答え。毎回読み直す）・
FAKE_FAILOVER_JSON（root-failover の答え）・FAKE_DELAY（答える前に待つ秒）・FAKE_EXIT（終了コード）。
"""
import json
import os
import sys
import time

argv = sys.argv[1:]
stdin = sys.stdin.read()
record = os.environ.get('FAKE_ROOT_RECORD')
if record:
    with open(record, 'a', encoding='utf-8') as f:
        f.write(json.dumps({'argv': argv, 'stdin': stdin}, ensure_ascii=False) + '\n')
delay = os.environ.get('FAKE_DELAY')
if delay:
    time.sleep(float(delay))
code = int(os.environ.get('FAKE_EXIT', '0'))
if code != 0:
    sys.exit(code)


def _emit(env_name, default):
    path = os.environ.get(env_name)
    if path and os.path.exists(path):
        with open(path, encoding='utf-8') as f:
            sys.stdout.write(f.read())
    else:
        sys.stdout.write(json.dumps(default))


if argv[:1] == ['root-probe']:
    _emit('FAKE_PROBE_JSON', {})
elif argv[:1] == ['root-failover']:
    _emit('FAKE_FAILOVER_JSON', {'accepted': True, 'reason': 'ok'})
else:
    sys.exit(2)
