"""画像名の安全確認。メイン機の bar-pos-export の safe_name と同じ規則（メイン機が乗っ取られても使えるよう、予備機側でも確かめる）。"""


def safe_name(name: str) -> bool:
    if not name:
        return False
    try:
        raw = name.encode('utf-8')
    except UnicodeEncodeError:
        return False
    if len(raw) > 255 or name.startswith('.'):
        return False
    return not any(c == '/' or ord(c) < 0x20 or ord(c) == 0x7f for c in name)
