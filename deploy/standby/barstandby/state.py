"""状態ファイル（JSON）の読み書き。書き込みは途中で止まっても元の中身を壊さない。"""
import json
import os
import tempfile
from pathlib import Path


def read_json(path: Path, default):
    """無い・壊れている（JSON として読めない・UTF-8 でないバイトがある）ときは default。
    状態の JSON はすべてここを通して読む（壊れた1つのファイルで、毎分の処理・通知・切り替えが止まらないように）。"""
    try:
        with open(path, encoding='utf-8') as f:
            return json.load(f)
    except (FileNotFoundError, ValueError):  # JSONDecodeError も UnicodeDecodeError も ValueError の子
        return default


def write_json(path: Path, obj, mode: int = 0o640) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    # 同じフォルダに書いて rename する（別の場所だと rename が原子的にならない）
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=path.name + '.', suffix='.tmp')
    try:
        with os.fdopen(fd, 'w', encoding='utf-8') as f:
            json.dump(obj, f, ensure_ascii=False)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass
        raise
