"""生成可安装的 Claude Code 插件目录 dist/claude-plugin/（docs/CLAUDE_CODE_DESIGN.md 10.1）。

复制插件骨架，把引擎和适配层复制进 lib/，logo 原样取 Codex 版那一张，按 --parts 生成 hooks/hooks.json，最后自检。
插件必须自包含：Claude Code 从市场安装时把插件目录整个复制进缓存，插件目录之外的文件带不过去。
用法：python3 scripts/build_claude_plugin.py [--out DIR] [--parts 12] [--trial-home DIR]
"""
import argparse
from pathlib import Path
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile

HOOK_PYTHON = ("py -3 -X utf8" if shutil.which("py") else "python -X utf8") if os.name == "nt" else "python3"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")
LOGO = os.path.join(ROOT, "hosts", "codex", "plugin", "assets", "miaomory.png")
SKILLS = ("names", "open", "me", "model", "status")
MARK = "[Miaomory 快捷指令]"
NET = ("import socket", "import urllib", "from urllib", "import http.client", "from http", "import requests", "import ssl")
DESCRIPTION = ("Miaomory 长期记忆。① 开会话时带上你的长期记忆（内容较长，分成 {n} 片各带一段）；② 你每发一句话，先找出相关记忆，"
               "再把这句话记下来；③ 每一轮结束，把回复记下来。都只读写本机的 ~/.miaomory，不调模型、不联网；"
               "记忆的整理在后台用你自己登录的 Claude Code 做。")


def hooks_json(parts: int, trial_home=None) -> dict:
    pre = f"MIAOMORY_HOME={shlex.quote(trial_home)} " if trial_home else ""

    def cmd(script, extra=""):
        return f'{pre}{HOOK_PYTHON} "${{CLAUDE_PLUGIN_ROOT}}/hooks/{script}"{extra}'
    ss = [{"type": "command", "command": cmd("session_start_load_memory.py", f" --part {k} --of {parts}"), "timeout": 15,
           "statusMessage": "Miaomory：带上你的长期记忆"} for k in range(1, parts + 1)]
    return {"description": DESCRIPTION.format(n=parts), "hooks": {
        "SessionStart": [{"matcher": "startup|resume|clear|compact|fork", "hooks": ss}],
        "UserPromptSubmit": [{"hooks": [{"type": "command", "command": cmd("user_prompt_save_and_recall.py"), "timeout": 10,
                                         "statusMessage": "Miaomory：找出相关记忆，并记下这句话"}]}],
        "Stop": [{"hooks": [{"type": "command", "command": cmd("stop_save_reply.py"), "timeout": 10,
                             "statusMessage": "Miaomory：记下这一轮的回复"}]}]}}


def build(out=None, parts=12, trial_home=None, check=True) -> str:
    out = os.path.abspath(out or os.path.join(ROOT, "dist", "claude-plugin"))
    if os.path.exists(out):
        marker = Path(out, ".claude-plugin", "plugin.json")
        if os.path.islink(out) or (os.listdir(out) and
                (not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("name") != "miaomory")):
            raise ValueError(f"Output directory is not a Miaomory plugin: {out}")
        shutil.rmtree(out)
    shutil.copytree(os.path.join(ROOT, "hosts", "claude", "plugin"), out, ignore=IGNORE)
    lib = os.path.join(out, "lib")
    os.makedirs(lib)
    shutil.copytree(os.path.join(ROOT, "src", "miaomory"), os.path.join(lib, "miaomory"), ignore=IGNORE)
    shutil.copytree(os.path.join(ROOT, "hosts", "claude", "miaomory_claude"), os.path.join(lib, "miaomory_claude"), ignore=IGNORE)
    os.makedirs(os.path.join(out, "assets"), exist_ok=True)
    shutil.copyfile(LOGO, os.path.join(out, "assets", "miaomory.png"))
    if trial_home:
        trial_home = os.path.abspath(os.path.expanduser(trial_home))
    with open(os.path.join(out, "hooks", "hooks.json"), "w", encoding="utf-8") as f:
        json.dump(hooks_json(parts, trial_home), f, ensure_ascii=False, indent=2)
    if trial_home:
        p = os.path.join(out, ".mcp.json")
        with open(p, encoding="utf-8") as f:
            cfg = json.load(f)
        cfg["mcpServers"]["miaomory"]["env"] = {"MIAOMORY_HOME": trial_home}
        with open(p, "w", encoding="utf-8") as f:
            json.dump(cfg, f, ensure_ascii=False, indent=2)
    if os.name == "nt":
        path = Path(out, ".mcp.json")
        cfg = json.loads(path.read_text(encoding="utf-8"))
        server = cfg["mcpServers"]["miaomory"]
        server["command"] = sys.executable
        server["args"][:0] = ["-X", "utf8"]
        path.write_bytes(json.dumps(cfg, ensure_ascii=False, indent=2).encode())
    if check:
        selfcheck(out, parts)
    return out


def _sha(p):
    with open(p, "rb") as f:
        return hashlib.sha256(f.read()).hexdigest()


def frontmatter(text: str):
    """(头部的键值, 正文)。只认最简单的 YAML：key: value 一行一个。"""
    m = re.match(r"^---\n(.*?)\n---\n(.*)$", text, re.S)
    if not m:
        return None, text
    head = {}
    for line in m.group(1).split("\n"):
        if ":" in line:
            k, v = line.split(":", 1)
            head[k.strip()] = v.strip().strip('"')
    return head, m.group(2)


def selfcheck(out, parts=12):
    """打包后自检：任何一项不过就报错，坏版本到不了安装那一步。"""
    errs = []
    lib = os.path.join(out, "lib")
    code = ("import miaomory, miaomory_claude, miaomory_claude.hooks, miaomory_claude.mcp_server, miaomory_claude.worker, "
            "miaomory_claude.parts, miaomory_claude.print_model, miaomory_claude.cli; print(miaomory_claude.PLUGIN_VERSION)")
    r = subprocess.run([sys.executable, "-B", "-c", code], env={**os.environ, "PYTHONPATH": lib}, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise SystemExit("自检失败，插件代码加载不了：\n" + r.stderr[-800:])
    ver = r.stdout.strip()
    with open(os.path.join(out, ".claude-plugin", "plugin.json"), encoding="utf-8") as f:
        man = json.load(f)
    if man.get("version") != ver:
        errs.append(f"插件清单的版本 {man.get('version')} 和代码里的版本 {ver} 不一致")
    if man.get("name") != "miaomory":
        errs.append("插件名字不是 miaomory")
    # 钩子
    with open(os.path.join(out, "hooks", "hooks.json"), encoding="utf-8") as f:
        hj = json.load(f)
    ss = [h for it in hj["hooks"].get("SessionStart", []) for h in it["hooks"]]
    nums = []
    for h in ss:
        m = re.search(r"--part (\d+) --of (\d+)$", h["command"])
        if not m or int(m.group(2)) != parts:
            errs.append(f"SessionStart 命令格式不对：{h['command']}")
        else:
            nums.append(int(m.group(1)))
    if sorted(nums) != list(range(1, parts + 1)):
        errs.append(f"SessionStart 应该正好 {parts} 条、编号 1 到 {parts}，实际是 {sorted(nums)}")
    for ev, items in hj["hooks"].items():
        for it in items:
            for h in it["hooks"]:
                c = h["command"]
                m = re.search(r'"\$\{CLAUDE_PLUGIN_ROOT\}/([^"]+)"', c)
                if not m:
                    errs.append(f"{ev} 的命令没有把 ${{CLAUDE_PLUGIN_ROOT}} 放在双引号里：{c}")
                elif not os.path.exists(os.path.join(out, m.group(1))):
                    errs.append(f"{ev} 的脚本不存在：{m.group(1)}")
                if not str(h.get("statusMessage", "")).startswith("Miaomory："):
                    errs.append(f"{ev} 没有写说明")
    # MCP
    with open(os.path.join(out, ".mcp.json"), encoding="utf-8") as f:
        mj = json.load(f)
    args = mj["mcpServers"]["miaomory"]["args"]
    if not args or not args[-1].startswith("${CLAUDE_PLUGIN_ROOT}/") or not os.path.exists(os.path.join(out, args[-1].split("/", 1)[1])):
        errs.append(f".mcp.json 的入口不对：{args}")
    # logo 只有一个来源
    lp = os.path.join(out, "assets", "miaomory.png")
    if not os.path.exists(lp) or _sha(lp) != _sha(LOGO):
        errs.append("assets/miaomory.png 和 Codex 版的 logo 不一样")
    if man.get("icon") != "./assets/miaomory.png":
        errs.append("清单里的 icon 不对")
    # 快捷指令
    for s in SKILLS:
        p = os.path.join(out, "skills", s, "SKILL.md")
        if not os.path.exists(p):
            errs.append(f"缺快捷指令 {s}")
            continue
        with open(p, encoding="utf-8") as f:
            head, body = frontmatter(f.read())
        if not head or not head.get("description"):
            errs.append(f"{s} 的文件头解析不了")
        elif head.get("disable-model-invocation") != "true":
            errs.append(f"{s} 没有设 disable-model-invocation: true")
        if body.split("\n", 1)[0].strip() != MARK:
            errs.append(f"{s} 的正文第一行不是 {MARK}")
    # 不该有的东西
    if os.path.exists(os.path.join(out, "bin")):
        errs.append("插件根下不能有 bin/")
    if os.path.exists(os.path.join(out, "CLAUDE.md")):
        errs.append("插件根下不能有 CLAUDE.md")
    for base in ("miaomory", "miaomory_claude"):
        for dp, _, fs in os.walk(os.path.join(lib, base)):
            for fn in fs:
                if fn.endswith(".py"):
                    with open(os.path.join(dp, fn), encoding="utf-8") as f:
                        txt = f.read()
                    for b in NET:
                        if b in txt:
                            errs.append(f"{base}/{fn} 里有网络库的导入：{b}")
    if os.environ.get("MIAOMORY_RUN_CLAUDE_VALIDATE") == "1":
        cfgdir = tempfile.mkdtemp(prefix="miaomory-validate-")
        try:
            r = subprocess.run([shutil.which("claude") or "claude", "plugin", "validate", out], env={**os.environ, "CLAUDE_CONFIG_DIR": cfgdir},
                               capture_output=True, text=True, timeout=120)
            if r.returncode != 0:
                errs.append("claude plugin validate 没通过：" + (r.stdout + r.stderr)[-800:])
        finally:
            shutil.rmtree(cfgdir, ignore_errors=True)
    if errs:
        raise SystemExit("自检失败：\n- " + "\n- ".join(errs))


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--parts", type=int, default=12)
    ap.add_argument("--trial-home")
    a = ap.parse_args()
    print(build(a.out, a.parts, a.trial_home))
