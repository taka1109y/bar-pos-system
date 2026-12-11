"""予備機自身の健康を見る小さな関数（空き・読み取り専用化・SD カードの異常）。"""
import os
from pathlib import Path


def disk_free_pct(path: Path) -> int:
    st = os.statvfs(path)
    if st.f_blocks == 0:
        return 0
    # f_bavail（一般ユーザーが使える分）で見る。root 予約分を空きに数えない
    return st.f_bavail * 100 // st.f_blocks


def root_readonly(mounts_text: str) -> bool:
    """/ の行が複数あれば最後のもの（後から重ねたマウントが有効）で見る。"""
    opts = None
    for line in mounts_text.splitlines():
        cols = line.split()
        if len(cols) >= 4 and cols[1] == '/':
            opts = cols[3]
    return opts is not None and 'ro' in opts.split(',')


_MARKERS = ('mmc', 'I/O error', 'EXT4-fs error')


def storage_errors(kernel_text: str) -> list[str]:
    return [ln for ln in kernel_text.splitlines() if any(m in ln for m in _MARKERS)]
