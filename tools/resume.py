"""標準配置で指定した顧客の入口だけを調べる。本文の表示・コマンドの実行はしない。"""
import argparse
import os
from pathlib import Path
import posixpath
import re
import stat
import sys


def valid(part):
    return (bool(part) and not part.startswith(".") and not part.endswith((" ", "."))
            and not re.search(r'[:/\\?*"<>|\x00-\x1f\x7f]', part)
            and not re.fullmatch(r"(con|prn|aux|nul|com[0-9¹²³]|lpt[0-9¹²³])(\..*)?", part, re.I))


def kind(path):
    try:
        info = path.lstat()
    except FileNotFoundError:
        return "missing"
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        return "skip"
    if stat.S_ISDIR(info.st_mode):
        return "dir"
    return "file" if stat.S_ISREG(info.st_mode) and info.st_nlink == 1 else "skip"


def resume(root, customer, show=print):
    if not valid(customer) or customer.casefold() in {"human", "_common"} or "~" in customer:
        raise ValueError("顧客名は標準配置のフォルダ名を1つ指定してください。")
    root = Path(os.path.abspath(root))
    if kind(root) != "dir":
        raise ValueError("通常のプロジェクトフォルダを指定してください。")
    work, memo, records = (f"{name}/{customer}" for name in ("work", "memo", "records"))
    missing = 0

    def inspect(name):
        parts = name.split("/")
        if (parts[0] not in {"work", "memo", "records"} or parts[1:2] != [customer]
                or not all(valid(p) for p in parts)):
            return "skip"
        path = root
        for i, part in enumerate(parts):
            path = path / part
            what = kind(path)
            if what != "dir" and i < len(parts) - 1:
                return "skip" if what == "skip" else "missing"
        return what

    def entries(name, target):
        if inspect(name) != "dir":
            return []
        return sorted(p.name for p in (root / name).iterdir()
                      if valid(p.name) and inspect(f"{name}/{p.name}") == target)

    def document(name):
        nonlocal missing
        if inspect(name) != "file":
            return "", []
        with (root / name).open("rb") as stream:
            data = stream.read(256 * 1024 + 1)
        if len(data) > 256 * 1024:
            show("大きな文書の本文検査を省略  " + name)
            return "", []
        body = data.decode("utf-8-sig")
        prose = re.sub(r"^[ \t]*(?:\x60{3}|~~~)[^\n]*\n.*?^[ \t]*(?:\x60{3}|~~~)[^\n]*",
                       "", body, flags=re.M | re.S)
        prose = re.sub(r"\x60[^\x60\n]*\x60", "", prose)
        files, seen = [], set()
        for raw in re.findall(r"\[[^\]\n]*\]\(([^()\s]+)\)", prose):
            # ローカルパスの空白や日本語をUTF-8に戻す。通信モジュールには依存しない。
            try:
                rel = re.sub(r"(?:%[0-9a-fA-F]{2})+",
                             lambda m: bytes.fromhex(m[0].replace("%", "")).decode("utf-8"),
                             re.split(r"[?#]", raw)[0])
            except UnicodeDecodeError:
                continue
            if not rel or rel.startswith("/") or re.search(r"[:\\\x00-\x1f\x7f]", rel):
                continue
            dest = posixpath.normpath(posixpath.join(posixpath.dirname(name), rel))
            if dest in seen:
                continue
            seen.add(dest)
            what = inspect(dest)
            if what == "missing":
                show(f"リンク切れ  {name} → {dest}")
                missing += 1
            elif what == "file":
                files.append(dest)
        return prose, files

    if not any(inspect(name) == "dir" for name in (work, memo, records)):
        raise ValueError("指定した顧客の標準配置を確認できません。")
    show("再開の入口（読み取り専用）")
    guide = work + "/README.md"
    if inspect(guide) == "file":
        show("案内  " + guide)
    _, targets = document(guide)
    main = [t for t in targets if t.startswith(work + "/") and t != guide]
    if main:
        show("入口  " + "  ".join(main[:2]))
    for task in entries(work, "dir"):
        folder = f"{work}/{task}/"
        note = f"{memo}/{task}.md"
        prose, targets = document(note)
        state = re.search(r"^状態[ \t　]+(未着手|試作中|作業中|検証中|停止中|保留|完了)(?=[。 \t　\r\n]|$)", prose, re.M)
        label = note if inspect(note) == "file" else "同名メモなし"
        show(f"作業  {folder} ↔ {label}" + (f"  [{state[1]}]" if state else ""))
        local = [t for t in targets if t.startswith(folder)]
        if local:
            show("作業先  " + "  ".join(local[:2]))
    index = records + "/index.md"
    if inspect(index) == "file":
        show("索引  " + index)
        document(index)
    for category, label in [("requirements", "要求"), ("evaluations", "評価")]:
        folder = f"{records}/{category}"
        for file in entries(folder, "file"):
            if file.endswith(".md"):
                name = folder + "/" + file
                show(label + "  " + name)
                document(name)
    show(f"対象内のリンク切れ {missing} 件。内容と完了は別途確認。")
    return int(bool(missing))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, help="導入先のルート")
    parser.add_argument("customer", help="顧客のフォルダ名")
    args = parser.parse_args()
    try:
        return resume(args.root, args.customer)
    except (OSError, ValueError):
        print("指定した顧客の標準配置、読み取り権限、UTF-8を確認してください。", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.stderr.reconfigure(encoding="utf-8")
    sys.exit(main())
