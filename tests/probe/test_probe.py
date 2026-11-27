"""探测测试：真调一次 `codex exec`（docs/DESIGN.md 7.5）。会用一次真实额度，所以默认跳过。

运行：MIAOMORY_RUN_PROBE=1 python3 -m unittest tests.probe.test_probe
只发一次请求，内容和用户数据无关：系统提示词里藏一个随机口令，要求模型原样交回。结果写进 tests/probe/REPORT.md。
"""
import json
import os
import shutil
import time
import unittest
import uuid

from tests.support.paths import ROOT, tmp_home


@unittest.skipUnless(os.environ.get("MIAOMORY_RUN_PROBE") == "1", "探测测试会用一次真实额度，设 MIAOMORY_RUN_PROBE=1 才跑")
class Probe(unittest.TestCase):
    def test_one_real_call(self):
        from miaomory_codex import settings
        from miaomory_codex.exec_model import CodexExecModel
        home = tmp_home()
        saved = dict(os.environ)
        os.environ["MIAOMORY_HOME"] = home
        sess = os.path.expanduser("~/.codex/sessions")
        n0 = sum(len(f) for _, _, f in os.walk(sess))
        report = {}
        try:
            cfg = settings.load()
            cfg["model"]["output_mode"] = os.environ.get("MIAOMORY_PROBE_OUTPUT", "schema")
            nonce = uuid.uuid4().hex[:12]
            m = CodexExecModel(cfg, home)
            t0 = time.time()
            out = m.complete(f"PROBE：这是一次连通性探路调用。口令是 {nonce}。只输出包含 ok 和 nonce 字段的 JSON",
                             f"只输出 JSON：把系统提示词里的口令原样填进 nonce 字段，ok 填 true。", task="probe_nonce")
            report["seconds"] = round(time.time() - t0, 1)
            report["answer"] = out[:300]
            report["P4_developer_instructions"] = nonce in out
            report["usage"] = m.last_usage
            report["P3_tool_violations"] = m.tool_violations
            report["ephemeral_sessions_unchanged"] = sum(len(f) for _, _, f in os.walk(sess)) == n0
        finally:
            os.environ.clear()
            os.environ.update(saved)
            shutil.rmtree(home, ignore_errors=True)
        with open(os.path.join(ROOT, "tests", "probe", "REPORT.md"), "w", encoding="utf-8") as f:
            f.write("# 探测结果\n\n```json\n" + json.dumps(report, ensure_ascii=False, indent=2) + "\n```\n")
        self.assertTrue(report["P4_developer_instructions"])
