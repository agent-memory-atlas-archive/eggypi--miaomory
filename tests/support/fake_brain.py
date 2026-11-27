"""测试用的「模型」：从收到的材料算出一个合理的 JSON 回答。确定性的，不随机。

单元测试（FakeModel）、对照测试（参考侧和新引擎侧用同一个）、冒烟测试（fake_codex）都用它。
只要两边拼出的材料相同，拿到的回答就相同。
"""
import json
import re

MSG = re.compile(r"^\[(m\d+)\] (\S+ \S+) (user|assistant)：(.*)$")


def task_of(system: str) -> str:
    s = system.strip()
    if s.startswith("你是一位私人助理的「记忆整理员」"):
        return "book"
    if s.startswith("你是「记忆整理员」。一条旧的记忆条目刚被新条目取代"):
        return "reconcile"
    if s.startswith("你是「记忆整理员」。长期索引卡 MEMORY.md 快超过字数上限了"):
        return "tidy"
    if s.startswith("你为用户生活和工作中的人、群体、组织和项目各维护一页档案"):
        return "relationships"
    if s.startswith("你为一位助理写今晚的复盘"):
        return "nightly"
    if s.startswith("用户要求助理忘掉一件事"):
        return "forget"
    if "PROBE" in s or "探路" in s:
        return "probe"
    return "other"


def _block(user: str, title: str) -> str:
    i = user.find(title)
    if i < 0:
        return ""
    rest = user[i + len(title):]
    j = rest.find("\n\n")
    return rest if j < 0 else rest[:j]


def _messages(user: str):
    i = user.find("新消息（[编号] 时间 角色：内容）：\n")
    if i < 0:
        return []
    out = []
    for line in user[i:].split("\n")[1:]:
        m = MSG.match(line)
        if m:
            out.append({"id": m.group(1), "when": m.group(2), "role": m.group(3), "text": m.group(4)})
    return out


def book(user: str) -> dict:
    msgs = _messages(user)
    users = [m for m in msgs if m["role"] == "user"]
    lines = []
    for m in users:
        lines.append({"t": f"{m['when'][11:]} 用户说：{m['text'][:20]}", "src": [m["id"]]})
        k = m["text"].find("密码是")
        if k >= 0:  # 故意照抄带密码的半句，验证代码会把它拦下
            lines.append({"t": "用户提到" + m["text"][k:k + 12], "src": [m["id"]]})
    res = {"note": {"title": "对话", "lines": lines}}
    if users:
        first = users[0]
        quote = first["text"][:30]
        en = bool(re.match(r"^[\x00-\x7f]+$", quote))
        res["claims"] = [{"kind": "fact", "salience": "medium", "speaker": "user",
                          "claim_text": ("User mentioned: " if en else "用户提到：") + quote, "quote": quote,
                          "sources": [first["id"]], "keywords": ["topic", "提到"]}]
    if users and re.search(r"改成|actually", users[0]["text"]) and re.search(r"^c1 \[", user, re.M):
        res["claims"][0]["supersedes"] = "c1"  # 改口：取代相关已有条目里的第一条
    reqs = _block(user, "主 Agent 交来的、要求记住的内容，必须写进 MEMORY.md 合适的一节：\n")
    mem = [{"op": "add", "section": "Facts", "text": l[2:].strip()} for l in reqs.split("\n") if l.startswith("- ")]
    for m in users:  # 用户在对话里直接说「记住：」，也给一行索引卡
        k = re.match(r"^(?:记住：|Remember: )(.+)$", m["text"])
        if k:
            mem.append({"op": "add", "section": "Preferences" if "喜欢" in k.group(1) or "prefer" in k.group(1) else "Facts",
                        "text": k.group(1)[:150] + f" ({m['when'][:10]})"})
    if mem:
        res["memory"] = mem
    ents = []
    for m in users:
        for name in re.findall(r"我同事(\w{2})", m["text"]) + re.findall(r"my colleague ([A-Z][a-z]+)", m["text"]):
            ents.append({"type": "people", "name": name, "aliases": [], "fact": m["text"][:40], "sources": [m["id"]]})
    if ents:
        res["entities"] = ents
    return res


def relationships(user: str) -> dict:
    facts = _block(user, "新事实：\n")
    day = re.search(r"今天是 (\d{4}-\d{2}-\d{2})", user)
    pages = []
    for l in facts.split("\n"):
        m = re.match(r"^- \[(\w+)\] ([^（：]+)(?:（别名：[^）]*）)?：(.*)（(\d{4}-\d{2}-\d{2})）$", l)
        if m:
            t, name, fact = m.group(1), m.group(2).strip(), m.group(3)
            pages.append({"type": t, "slug": name, "content": f"# {name}\n\n- 别名：—\n- 关系：{fact[:60]}\n- 状态：进行中\n- 最近更新：{day.group(1) if day else m.group(4)}\n"})
    return {"pages": pages}


def nightly(user: str) -> dict:
    dream = "这位用户做事很直接，喜欢先听结论。今天的话题都已经有了结果。明天第一步是跟进还没做完的事。"
    return {"dream": dream, "synthesis": {"strengthen": {"text": "先给结论，再补细节。", "basis": "这位用户做事很直接，喜欢先听结论。"}},
            "user_context": "用户是一位经常出差的上班族。", "rupture_turns": 0, "repaired": []}


def reconcile(user: str) -> dict:
    m = re.search(r"候选行：\n\s*(\d+)\| - (.+)", user)
    return {"edits": [{"line": int(m.group(1)), "text": m.group(2) + "（原说法已作废）"}]} if m else {"edits": []}


def forget(user: str) -> dict:
    topic = re.search(r"要忘掉的事：(.+)", user).group(1).strip()
    keys = [topic] + [topic[i:i + 2] for i in range(len(topic) - 1)]
    hit = lambda s: topic in s or sum(k in s for k in keys[1:]) >= max(2, len(keys[1:]) // 2)
    claims = [m.group(1) for m in re.finditer(r"^([0-9a-f]{32}) (.+)$", _block(user, "已核实的记忆条目：\n"), re.M) if hit(m.group(2))]
    lines = [m.group(1) for m in re.finditer(r"^(\S+#L\d+) (.+)$", _block(user, "文件里的行：\n"), re.M) if hit(m.group(2))]
    return {"claims": claims, "lines": lines, "pages": []}


def brain(task: str, system: str, user: str):
    task = task if task and task != "other" else task_of(system)
    if task == "book":
        return book(user)
    if task == "relationships":
        return relationships(user)
    if task == "nightly":
        return nightly(user)
    if task == "reconcile":
        return reconcile(user)
    if task == "tidy":
        return {"actions": []}
    if task == "forget":
        return forget(user)
    if task == "probe":
        return {"ok": True}
    return {}


def brain_text(task: str, system: str, user: str) -> str:
    return json.dumps(brain(task, system, user), ensure_ascii=False)
