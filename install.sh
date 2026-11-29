#!/usr/bin/env bash
# seu-lecture-notes 一键安装
set -e
cd "$(dirname "$0")"

echo "==> 检查 Python"
PY=$(command -v python3 || true)
[ -z "$PY" ] && { echo "没找到 python3，先装 Python 3.9+"; exit 1; }
"$PY" -c 'import sys; sys.exit(0 if sys.version_info>=(3,9) else 1)' || {
  echo "Python 版本太低（需要 3.9+）：$("$PY" -V)"; exit 1; }

echo "==> 安装 Python 依赖"
"$PY" -m pip install --upgrade pip >/dev/null 2>&1 || true
"$PY" -m pip install -r requirements.txt

echo "==> 检查可选工具"
command -v pandoc >/dev/null || echo "  ⚠️  没装 pandoc（转 docx/pdf 要用）：brew install pandoc"
command -v ffmpeg >/dev/null || echo "  ℹ️  系统没 ffmpeg，但 imageio-ffmpeg 已自带，不用管"

echo "==> 建数据目录"
mkdir -p "$HOME/SEU课堂"

echo
echo "装完了。下一步："
echo "  python3 seu.py doctor"
echo "  python3 seu.py login"
