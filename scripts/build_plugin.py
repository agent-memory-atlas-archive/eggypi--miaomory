"""生成可安装的插件目录 dist/codex-plugin/：复制插件骨架，再把引擎和适配层复制进 lib/。

插件必须自包含：Codex 安装插件时是把插件目录整个复制进缓存，不能引用项目里别处的文件。
用法：python3 scripts/build_plugin.py [--out DIR] [--mcp-path portable|relative]
"""
import argparse
from pathlib import Path
import json
import os
import shutil
import sys

HOOK_PYTHON = ("py -3 -X utf8" if shutil.which("py") else "python -X utf8") if os.name == "nt" else "python3"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IGNORE = shutil.ignore_patterns("__pycache__", "*.pyc", ".DS_Store")


def build(out=None, mcp_path="relative") -> str:
    out = out or os.path.join(ROOT, "dist", "codex-plugin")
    if os.path.exists(out):
        marker = Path(out, ".codex-plugin", "plugin.json")
        if os.path.islink(out) or (os.listdir(out) and
                (not marker.is_file() or json.loads(marker.read_text(encoding="utf-8")).get("name") != "miaomory")):
            raise ValueError(f"Output directory is not a Miaomory plugin: {out}")
        shutil.rmtree(out)
    shutil.copytree(os.path.join(ROOT, "hosts", "codex", "plugin"), out, ignore=IGNORE)
    lib = os.path.join(out, "lib")
    os.makedirs(lib)
    shutil.copytree(os.path.join(ROOT, "src", "miaomory"), os.path.join(lib, "miaomory"), ignore=IGNORE)
    shutil.copytree(os.path.join(ROOT, "hosts", "codex", "miaomory_codex"), os.path.join(lib, "miaomory_codex"), ignore=IGNORE)
    if mcp_path == "portable":  # 官方可移植写法；哪种在 0.162.0 下能用要装进去探测（P12）
        p = os.path.join(out, ".mcp.json")
        cfg = json.load(open(p, encoding="utf-8"))
        s = cfg["mcpServers"]["miaomory"]
        s["args"] = ["${PLUGIN_ROOT}/mcp/server.py"]
        s.pop("cwd", None)
        json.dump(cfg, open(p, "w", encoding="utf-8"), ensure_ascii=False, indent=2)
    if os.name == "nt":
        hooks = Path(out, "hooks", "hooks.json")
        data = json.loads(hooks.read_text(encoding="utf-8"))
        for groups in data["hooks"].values():
            for group in groups:
                for hook in group["hooks"]:
                    script = hook["command"].split("/hooks/", 1)[1].rstrip('"')
                    code = ("import os,runpy; "
                            f"runpy.run_path(os.path.join(os.environ['PLUGIN_ROOT'],'hooks',{script!r}),run_name='__main__')")
                    hook["commandWindows"] = f'{HOOK_PYTHON} -c "{code}"'
        hooks.write_bytes(json.dumps(data, ensure_ascii=False, indent=2).encode())
        path = Path(out, ".mcp.json")
        cfg = json.loads(path.read_text(encoding="utf-8"))
        server = cfg["mcpServers"]["miaomory"]
        server["command"] = sys.executable
        server["args"][:0] = ["-X", "utf8"]
        server["env_vars"].extend(["SYSTEMROOT", "USERPROFILE", "LOCALAPPDATA", "APPDATA", "TEMP", "TMP", "PATHEXT", "COMSPEC"])
        path.write_bytes(json.dumps(cfg, ensure_ascii=False, indent=2).encode())
    selfcheck(out)
    return out


def selfcheck(out):
    """打包后自检：插件里的代码必须能正常加载，钩子入口和 MCP 入口都要能跑；不行就报错，坏版本到不了安装那一步。"""
    import subprocess
    import sys
    lib = os.path.join(out, "lib")
    code = ("import miaomory, miaomory_codex.hooks, miaomory_codex.mcp_server, miaomory_codex.worker, miaomory_codex.prompt_clean; "
            "assert miaomory.NAME and miaomory.VERSION")
    r = subprocess.run([sys.executable, "-B", "-c", code], env={**os.environ, "PYTHONPATH": lib}, capture_output=True, text=True, timeout=60)
    if r.returncode != 0:
        raise SystemExit("自检失败，插件代码加载不了：\n" + r.stderr[-800:])
    man = json.load(open(os.path.join(out, ".codex-plugin", "plugin.json"), encoding="utf-8"))
    ver = subprocess.run([sys.executable, "-B", "-c", "import miaomory; print(miaomory.VERSION)"], env={**os.environ, "PYTHONPATH": lib},
                         capture_output=True, text=True, timeout=60).stdout.strip()
    if man.get("version") != ver:
        raise SystemExit(f"自检失败：插件清单的版本 {man.get('version')} 和代码里的版本 {ver} 不一致")


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--out")
    ap.add_argument("--mcp-path", choices=["relative", "portable"], default="relative")
    a = ap.parse_args()
    print(build(a.out, a.mcp_path))
