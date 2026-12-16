"""出典をインターネットから取得する。このキットで外部と通信するのはこのファイルだけ。

`check_evidence.py --online` を人が指定したときだけ使う。送るのは台帳にある出典URLへの
GET だけで、台帳や作業の内容は送らない。通信を許さない環境では、このファイルを置かない。
"""
import html
import shutil
import subprocess
import tempfile
import urllib.request
from pathlib import Path


def pdf_text(data, Unknown):
    """pdftotext があれば PDF を文字にする。なければ「不明」。"""
    exe = shutil.which("pdftotext")
    if not exe:
        raise Unknown("PDF です。pdftotext がないため判定できません")
    with tempfile.TemporaryDirectory() as d:
        src, dst = Path(d) / "a.pdf", Path(d) / "a.txt"
        src.write_bytes(data)
        done = subprocess.run([exe, "-enc", "UTF-8", str(src), str(dst)], capture_output=True, timeout=60)
        if done.returncode or not dst.is_file():
            raise Unknown("PDF を文字に変換できません")
        return html.escape(dst.read_text(encoding="utf-8", errors="replace"))


def default_fetch(url, Unknown):
    if not url.startswith(("http://", "https://")):
        raise Unknown("http(s) ではありません")
    req = urllib.request.Request(url, headers={"User-Agent": "check-evidence"})
    with urllib.request.urlopen(req, timeout=20) as r:
        data = r.read(30_000_000)
        ctype = r.headers.get("Content-Type", "")
        if "pdf" in ctype.lower() or data.startswith(b"%PDF"):
            return pdf_text(data, Unknown)
        return data.decode(r.headers.get_content_charset() or "utf-8", errors="replace")
