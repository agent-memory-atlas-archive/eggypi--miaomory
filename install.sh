#!/usr/bin/env bash
# Miaomory 安装（Mac / Linux；Windows 用 install.ps1）。在这台机器上从源码现打包，再只调用各客户端自己的插件命令，
# 不直接编辑任何配置文件。两个客户端共用一份记忆 ~/.miaomory，谁先拉起谁整理。
#
#   ./install.sh [auto|claude|codex|all] [--dry-run] [--uninstall]
#     auto       （默认）这台电脑上有哪个装哪个
#     claude     Claude Code（终端和 Claude 桌面版的 Code 页共用）
#     codex      Codex
#     all        两个都装（缺哪个就跳过哪个）；both 同 all
#
# 后台整理用的模型（装完顺手写进 ~/.miaomory/config.json；不写就用默认：Claude Code 用 haiku，Codex 用最新的 luna）：
#   --claude-model <名字>   haiku、sonnet，或用户自己模型网关里的模型名（例如 GLM-5.3-Flash）。
#                           不是 Claude 的模型名时，自动改成走用户在 Claude Code 里配的网关（--claude-gateway）。
#   --claude-gateway        后台整理走用户在 Claude Code 里配的模型网关、开源模型或 API Key（默认遇到这种配置先暂停整理）
#   --codex-model <名字>    luna、sol，或用户自定义模型提供方里的模型名；用户配了自定义 model_provider 时自动改成走它
#
# 不在源码目录里运行时（例如 curl … | bash），先从 GitHub Release 下载源码包，校验后解压到
# ~/Library/Application Support/Miaomory/src/，再从那里装。
set -euo pipefail

REPO="${MIAOMORY_REPO:-eggypi/miaomory}"
DOWNLOAD_BASE="${MIAOMORY_DOWNLOAD_BASE:-https://github.com/$REPO/releases/latest/download}"
HERE="$(cd "$(dirname "${BASH_SOURCE[0]:-$0}")" 2>/dev/null && pwd || pwd)"
DRY=0; UNINSTALL=0; TARGET="auto"; PASS=(); CLAUDE_MODEL=""; CLAUDE_GATEWAY=0; CODEX_MODEL=""

usage() { sed -n 2,20p "${BASH_SOURCE[0]:-$0}" 2>/dev/null || true; }

while [ $# -gt 0 ]; do
  case "$1" in
    auto|claude|codex|all|both) TARGET="$1" ;;
    --dry-run) DRY=1; PASS+=("$1") ;;
    --uninstall) UNINSTALL=1; PASS+=("$1") ;;
    --claude-model) shift; CLAUDE_MODEL="${1:?--claude-model 后面要跟模型名}"; PASS+=(--claude-model "$1") ;;
    --claude-gateway) CLAUDE_GATEWAY=1; PASS+=("--claude-gateway") ;;
    --codex-model) shift; CODEX_MODEL="${1:?--codex-model 后面要跟模型名}"; PASS+=(--codex-model "$1") ;;
    -h|--help) usage; exit 0 ;;
    *) echo "不认识的参数：$1" >&2; usage; exit 2 ;;
  esac
  shift
done

run() { echo "+ $*"; if [ "$DRY" -eq 0 ]; then "$@"; fi; }
have() { command -v "$1" >/dev/null 2>&1; }
APPDATA_DIR="$HOME/Library/Application Support/Miaomory"
[ "$(uname -s)" = "Darwin" ] || APPDATA_DIR="${XDG_DATA_HOME:-$HOME/.local/share}/miaomory"

# ---------------------------------------------------------------- 没有源码：先下载 Release 源码包再从那里装
if [ ! -f "$HERE/scripts/build_plugin.py" ]; then
  have curl || { echo "需要 curl。" >&2; exit 1; }
  TMP="$(mktemp -d)"; trap 'rm -rf "$TMP"' EXIT
  echo "下载 Miaomory 源码包：$DOWNLOAD_BASE/miaomory-src.zip"
  curl -fsSL "$DOWNLOAD_BASE/miaomory-src.zip" -o "$TMP/miaomory-src.zip"
  curl -fsSL "$DOWNLOAD_BASE/SHA256SUMS" -o "$TMP/SHA256SUMS"
  want="$(grep ' miaomory-src.zip$' "$TMP/SHA256SUMS" | awk '{print $1}')"
  got="$(shasum -a 256 "$TMP/miaomory-src.zip" | awk '{print $1}')"
  [ -n "$want" ] && [ "$want" = "$got" ] || { echo "源码包的校验值对不上，停止安装。" >&2; exit 1; }
  mkdir -p "$APPDATA_DIR/src"
  rm -rf "$APPDATA_DIR/src/miaomory"
  (cd "$APPDATA_DIR/src" && unzip -q "$TMP/miaomory-src.zip")
  exec bash "$APPDATA_DIR/src/miaomory/install.sh" "$TARGET" ${PASS[@]+"${PASS[@]}"}
fi

# ---------------------------------------------------------------- 从源码装
PY=""
for p in python3 /opt/homebrew/bin/python3 /usr/local/bin/python3 /usr/bin/python3; do
  if have "$p" && "$p" -c 'import sys, sqlite3; sys.exit(sys.version_info < (3, 9))' >/dev/null 2>&1; then PY="$(command -v "$p")"; break; fi
done
MARKET="$APPDATA_DIR/marketplace"

build_market() {  # build_market claude|codex
  local name="$1" script manifest
  if [ "$name" = codex ]; then script=build_plugin.py; manifest=.agents/plugins/marketplace.json
  else script=build_claude_plugin.py; manifest=.claude-plugin/marketplace.json; fi
  [ -n "$PY" ] || { echo "需要 Python 3.9 或更高版本的 python3。" >&2; return 1; }
  run rm -rf "$MARKET/dist/$name-plugin" || return 1
  run mkdir -p "$MARKET/$(dirname "$manifest")" || return 1
  run cp "$HERE/$manifest" "$MARKET/$manifest" || return 1
  run "$PY" "$HERE/scripts/$script" --out "$MARKET/dist/$name-plugin" || return 1
}

do_claude() {
  have claude || { echo "找不到 claude 命令，跳过 Claude Code。先安装 Claude Code：https://code.claude.com" >&2; return 1; }
  if [ "$UNINSTALL" -eq 1 ]; then
    run claude plugin uninstall miaomory@miaomory || true
    echo "已从 Claude Code 卸载。记忆还在 ~/.miaomory。"; return 0
  fi
  build_market claude
  if [ "$DRY" -eq 0 ] && claude plugin marketplace list 2>/dev/null | grep -q "miaomory"; then
    run claude plugin marketplace remove miaomory || true
  fi
  run claude plugin marketplace add "$MARKET" || return 1
  run claude plugin install miaomory@miaomory || return 1
  cfg_claude() { run env PYTHONPATH="$MARKET/dist/claude-plugin/lib" "$PY" -m miaomory_claude config "$@"; }
  if [ -n "$CLAUDE_MODEL" ]; then
    case "$(printf %s "$CLAUDE_MODEL" | tr '[:upper:]' '[:lower:]')" in haiku|sonnet|opus|fable|claude-*) ;; *) CLAUDE_GATEWAY=1 ;; esac
  fi
  if [ "$CLAUDE_GATEWAY" -eq 1 ]; then
    cfg_claude claude.load_user_settings true || return 1
    cfg_claude claude.auth_env inherit || return 1
    cfg_claude claude.fallback '[]' || return 1
  fi
  if [ -n "$CLAUDE_MODEL" ]; then cfg_claude claude.model "$CLAUDE_MODEL" || return 1; fi
  cat <<'EOF'
Claude Code 装好了：新开一个会话（或输入 /reload-plugins）即可。第一次用记忆工具时选「以后都允许」。
/miaomory:status 看记忆状态；后台整理默认用 haiku、推理强度 low，用的是你在 Claude Code 里登录的账号。
EOF
}

do_codex() {
  have codex || { echo "找不到 codex 命令，跳过 Codex。" >&2; return 1; }
  if [ "$UNINSTALL" -eq 1 ]; then
    run codex plugin remove miaomory@miaomory-local || true
    echo "已从 Codex 卸载。记忆还在 ~/.miaomory。"; return 0
  fi
  build_market codex
  if [ "$DRY" -eq 0 ] && codex plugin marketplace list 2>/dev/null | grep -q "miaomory-local"; then
    run codex plugin marketplace remove miaomory-local || true
  fi
  run codex plugin marketplace add "$MARKET" || return 1
  run codex plugin add miaomory@miaomory-local || return 1
  if [ -n "$CODEX_MODEL" ]; then
    cfg_codex() { run env PYTHONPATH="$MARKET/dist/codex-plugin/lib" "$PY" -m miaomory_codex config "$@"; }
    if grep -Eq '^[[:space:]]*model_provider[[:space:]]*=' "${CODEX_HOME:-$HOME/.codex}/config.toml" 2>/dev/null \
       && ! grep -Eq '^[[:space:]]*model_provider[[:space:]]*=[[:space:]]*"?openai' "${CODEX_HOME:-$HOME/.codex}/config.toml"; then
      cfg_codex codex.ignore_user_config false || return 1  # 用户配了自定义模型提供方：后台整理也走它
    fi
    cfg_codex model.name "$CODEX_MODEL" || return 1
  fi
  echo "Codex 装好了：在 Codex 里输入 /hooks，信任 Miaomory 的三个钩子（开会话带上记忆、记下你的话、记下回复），然后开新对话。"
}

ok=0; tried=0
attempt() { tried=$((tried + 1)); if "$@"; then ok=$((ok + 1)); fi; echo; }
case "$TARGET" in
  claude) attempt do_claude ;;
  codex) attempt do_codex ;;
  all|both) attempt do_claude; attempt do_codex ;;
  auto)
    have claude && attempt do_claude
    have codex && attempt do_codex
    [ "$tried" -gt 0 ] || { echo "这台电脑上没找到 Claude Code 或 Codex，什么都没装。" >&2; exit 1; }
    ;;
esac
if [ "$ok" -eq 0 ]; then echo "Miaomory：没有装成功任何一个客户端。" >&2; exit 1; fi
echo "Miaomory：完成 $ok/$tried 个客户端。它们共用同一份记忆 ~/.miaomory，谁先拉起后台整理就用谁的模型。"
