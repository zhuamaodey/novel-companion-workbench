"""临时目录模拟两家 SessionStart。仅复制脚本，档案全为虚构数据。"""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(r"E:\avocation")
CLAUDE = "novel/.claude/hooks/session-start.js"
CODEX = ".codex/hooks/session-start.js"
SHARED = "novel/.claude/hooks/shared-context.cjs"


@unittest.skipUnless(shutil.which("node") and (ROOT / SHARED).is_file(), "需要已部署的小说 hook 和 Node.js")
class MemoryHooks(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="档案 ", dir=Path(__file__).parent)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        for script in (CLAUDE, CODEX, SHARED):
            path = self.root / script
            path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / script, path)
        for rel, text in {
            "CLAUDE.md": "小说约定样例",
            "记忆/MEMORY.md": "虚构索引",
            "记忆/HANDOFF-待办与交接.md": "测试交接",
            "记忆/未列出的记忆.md": "记忆哨兵",
            "世界档/01_试验.md": "城门在黄昏关闭。",
            "世界档/_模板.md": "模板哨兵",
            "稿/第一章.md": "稿件哨兵",
        }.items():
            dest = self.root / "novel" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_text(text, encoding="utf-8")
        self.card = self.root / "novel/世界档/01_试验.md"

    def invoke(self, which, cwd=None, source="startup", event="SessionStart", realcwd=None):
        data = {"cwd": str(cwd or self.root), "source": source, "hook_event_name": event}
        proc = subprocess.run(
            [shutil.which("node"), str(self.root / which)], cwd=realcwd or self.root,
            env={**os.environ, "PEIXIE_DUAL": "1", "NODE_OPTIONS": ""},
            input=json.dumps(data).encode("utf-8"), capture_output=True, check=True,
            timeout=6, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        self.assertEqual(proc.stderr, b"")
        if not proc.stdout:
            return ""
        output = json.loads(proc.stdout)["hookSpecificOutput"]
        self.assertEqual(output["hookEventName"], "SessionStart")
        return output["additionalContext"]

    def test_same_archive_separate_roles_new_revision(self):
        first = self.invoke(CLAUDE)
        second = self.invoke(CODEX)
        self.assertIn("Claude 负责读者", first)
        self.assertIn("Codex 负责连续性", second)
        self.assertEqual(first.split("\n", 1)[1], second.split("\n", 1)[1])
        for wanted in ("小说约定样例", "虚构索引", "城门在黄昏关闭", "测试交接"):
            self.assertIn(wanted, first)
        self.assertNotIn("哨兵", first)
        previous = re.search(r"档案版 ([0-9a-f]{12})", first)[1]
        self.card.write_text("城门在正午关闭。", encoding="utf-8")
        self.assertNotIn(previous, self.invoke(CODEX, source="resume"))

    def test_unknown_directory_event_or_source(self):
        self.assertFalse(self.invoke(CODEX, cwd=self.root.parent))
        self.assertFalse(self.invoke(CLAUDE, event="Stop"))
        self.assertFalse(self.invoke(CODEX, source="other"))
        self.assertFalse(self.invoke(CODEX, realcwd=self.root.parent))
        self.assertIn("档案版", self.invoke(CLAUDE, cwd=self.root / "novel", source="clear"))

    def test_missing_primary_no_partial_archive(self):
        self.card.unlink()
        self.assertIn("暂停审稿", self.invoke(CODEX))
        self.card.write_text("本卡存在", encoding="utf-8")
        (self.root / "novel/记忆/MEMORY.md").unlink()
        result = self.invoke(CLAUDE)
        self.assertIn("缺档", result)
        self.assertNotIn("小说约定样例", result)

    def test_long_document_is_referenced_without_partial_copy(self):
        self.card.write_text("长档案哨兵" * 8000, encoding="utf-8")
        reply = self.invoke(CODEX)
        self.assertIn("只读工具补读", reply)
        self.assertNotIn("哨兵", reply)

    def test_select_latest_eligible_card(self):
        os.utime(self.card, (1000000, 1000000))
        self.card.with_name("02_新卡.md").write_text("候选世界", encoding="utf-8")
        result = self.invoke(CODEX, source="compact")
        self.assertIn("候选世界", result)
        self.assertNotIn("城门在黄昏", result)
