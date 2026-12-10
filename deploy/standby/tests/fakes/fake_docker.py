#!/usr/bin/env python3
"""テスト用の偽の docker。bar-pos-export が呼ぶ形（psql・pg_dump・inspect）だけを真似る。"""
import os
import sys

a = sys.argv[1:]
if a[:1] == ['inspect']:
    sys.stdout.write(os.environ.get('FAKE_UPLOADS', '') + '\n')
elif a[:1] == ['exec'] and 'psql' in a:
    sql = a[-1]
    if sql == 'SELECT pg_current_wal_lsn()':
        print('0/16B3748')
    elif sql == 'SHOW server_version_num':
        print('160014')
    else:
        sys.exit(3)
elif a[:1] == ['exec'] and 'pg_dump' in a:
    data = os.environ.get('FAKE_DUMP', 'PGDMP-fake').encode()
    if os.environ.get('FAKE_FAIL') == 'pg_dump':
        # 途中まで出して失敗する
        sys.stdout.buffer.write(data[:4])
        sys.stdout.buffer.flush()
        sys.stderr.write('pg_dump: 偽の失敗\n')
        sys.exit(1)
    sys.stdout.buffer.write(data)
else:
    sys.exit(3)
