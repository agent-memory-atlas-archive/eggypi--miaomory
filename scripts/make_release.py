"""做 GitHub Release 的附件：

  dist/release/miaomory-src.zip   整个源码（解压后是 miaomory/ 目录），两个客户端都在用户机器上现打包
  dist/release/install.sh         和源码里的同一份，方便 curl 直接下载
  dist/release/SHA256SUMS

用法：python3 scripts/make_release.py [--out dist/release]
"""
import argparse
import hashlib
import os
from pathlib import Path
import shutil
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SKIP_DIRS = {"dist", "__pycache__", "Win适配", "archive", ".git", "trial"}
SKIP_FILES = {".DS_Store"}


def keep(rel: Path) -> bool:
    parts = rel.parts
    if any(p in SKIP_DIRS for p in parts):
        return False
    if parts[0] == "evals" and len(parts) > 1 and (parts[1].startswith("out_") or parts[1].endswith(".log")):
        return False
    if parts[:2] == ("docs", "article") or parts[:3] == ("docs", "assets", "article"):  # 文章草稿和配图，不随代码发布
        return False
    return rel.name not in SKIP_FILES and not rel.name.endswith(".pyc")


def sha256(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, default=ROOT / "dist" / "release")
    out = ap.parse_args().out
    shutil.rmtree(out, ignore_errors=True)
    out.mkdir(parents=True)
    z = out / "miaomory-src.zip"
    with zipfile.ZipFile(z, "w", zipfile.ZIP_DEFLATED) as zf:
        for p in sorted(ROOT.rglob("*")):
            rel = p.relative_to(ROOT)
            if p.is_file() and keep(rel):
                info = zipfile.ZipInfo(str(Path("miaomory") / rel).replace(os.sep, "/"), date_time=(2026, 1, 1, 0, 0, 0))
                info.external_attr = (0o755 if os.access(p, os.X_OK) else 0o644) << 16
                info.compress_type = zipfile.ZIP_DEFLATED
                zf.writestr(info, p.read_bytes())
    shutil.copy2(ROOT / "install.sh", out / "install.sh")
    lines = [f"{sha256(out / n)}  {n}" for n in ("miaomory-src.zip", "install.sh")]
    (out / "SHA256SUMS").write_text("\n".join(lines) + "\n", encoding="utf-8")
    with zipfile.ZipFile(z) as zf:
        n = len(zf.namelist())
    print(f"{z} ({z.stat().st_size // 1024} KB, {n} files)")
    print((out / "SHA256SUMS").read_text(encoding="utf-8"), end="")


if __name__ == "__main__":
    main()
