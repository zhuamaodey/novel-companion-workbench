"""双终端离线测试。模拟全部工作区文件与进程，不执行 hook 或模型。"""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import dual


class DualTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(r"E:\测试 工作区")
        self.enterContext(patch.object(dual, "WORKSPACE", self.root))
        self.spawn = self.enterContext(patch.object(dual.subprocess, "Popen"))
        self.env = self.enterContext(patch.object(
            dual, "_child_environment", side_effect=lambda key: {"PROVIDER_TEST": key}))
        self.programs = {k: Path(r"C:\Apps With Spaces") / f"{k}.exe" for k in dual.PROVIDERS}
        self.resolve = self.enterContext(patch.object(dual, "_resolve", side_effect=self.programs.get))
        self.which = self.enterContext(patch.object(dual.shutil, "which", return_value=r"C:\node.exe"))
        self.enterContext(patch.object(Path, "is_dir", return_value=True))
        self.files = self.enterContext(patch.object(Path, "is_file", return_value=True))
        self.enterContext(patch.object(Path, "stat", return_value=SimpleNamespace(st_size=100)))
        self.configs = {
            self.root / config: json.dumps({"hooks": {"SessionStart": [{"hooks": [
                {"type": "command", "command": f'node "{self.root / script}"'}
            ]}]}}) for config, script in dual.HOOKS.items()
        }

        def read_only_config(path, **kwargs):
            self.assertIn(path, self.configs, "启动器不应读取正文、记忆内容或执行脚本")
            return self.configs[path]

        self.enterContext(patch.object(Path, "read_text", autospec=True, side_effect=read_only_config))

    def test_check_only(self):
        output = StringIO()
        with redirect_stdout(output):
            self.assertEqual(dual.main(["--check"]), 0)
        self.assertIn("通过", output.getvalue())
        self.env.assert_not_called()
        self.spawn.assert_not_called()

    def test_interactive_console_no_positional_prompt(self):
        before = os.environ.get("PEIXIE_DUAL")
        self.assertEqual(dual.open_terminals(), [])
        self.assertEqual(os.environ.get("PEIXIE_DUAL"), before)
        self.assertEqual(self.spawn.call_count, 2)
        for key, call in zip(("claude", "codex"), self.spawn.call_args_list):
            argv = call.args[0]
            opts = call.kwargs
            self.assertEqual(argv[0], str(self.programs[key]))
            self.assertEqual(opts["cwd"], self.root)
            self.assertEqual(opts["creationflags"], subprocess.CREATE_NEW_CONSOLE)
            self.assertFalse(opts["shell"])
            self.assertEqual(opts["env"], {"PROVIDER_TEST": key, "PEIXIE_DUAL": "1"})
            self.assertTrue({"stdin", "stdout", "stderr"}.isdisjoint(opts))
            # 只允许带开关的启动参数，每个值都必须属于某个开关。
            args = iter(argv[1:])
            for flag in args:
                if flag in {"--strict-mcp-config", "--no-chrome", "--no-daemon"}:
                    continue
                self.assertIn(flag, {"--name", "--append-system-prompt", "--tools",
                                     "--permission-mode", "--prompt-suggestions", "-C",
                                     "--sandbox", "--ask-for-approval", "--disable"})
                value = next(args)
                self.assertFalse(value.startswith("-"))
                self.assertNotEqual(value, "hooks")
            if key == "claude":
                self.assertEqual(argv[argv.index("--tools")+1], "Read,Glob,Grep")
                self.assertIn("读者", argv[argv.index("--append-system-prompt")+1])
                self.assertIn("--strict-mcp-config", argv)
            else:
                self.assertEqual(argv[argv.index("-C")+1], str(self.root))
                self.assertEqual(argv[argv.index("--sandbox")+1], "read-only")
                self.assertEqual(argv[argv.index("--ask-for-approval")+1], "never")

    def test_missing_entry_prevents_partial_launch(self):
        for name in ("AGENTS.md", ".codex/hooks/session-start.js",
                     "novel/.claude/hooks/shared-context.cjs", "novel/记忆/MEMORY.md"):
            with self.subTest(entry=name), patch.object(
                Path, "is_file", new=lambda path: path != self.root / name
            ):
                self.assertIn(name, "\n".join(dual.open_terminals()))
        self.spawn.assert_not_called()

    def test_broken_or_disabled_startup_hook(self):
        for text in ("{", "[]", '{"hooks":{"SessionStart":[{}]}}',
                     '{"disableAllHooks":true}', '{"hooks":{"SessionStart":"not-an-array"}}'):
            with self.subTest(config=text):
                self.configs[self.root / ".codex/hooks.json"] = text
                self.assertIn("SessionStart", " ".join(dual.open_terminals()))
        self.spawn.assert_not_called()

    def test_no_node_or_cli(self):
        self.which.return_value = None
        self.programs.pop("codex")
        errors = "\n".join(dual.open_terminals())
        self.assertIn("node.exe", errors)
        self.assertIn("PEIXIE_CODEX_EXE", errors)
        self.spawn.assert_not_called()

    def test_spawn_error_is_readable_and_redacted(self):
        self.spawn.side_effect = [OSError("private detail"), object()]
        errors = dual.open_terminals()
        self.assertEqual(self.spawn.call_count, 2)
        self.assertEqual(len(errors), 1)
        self.assertIn("Claude", errors[0])
        self.assertNotIn("private detail", errors[0])
