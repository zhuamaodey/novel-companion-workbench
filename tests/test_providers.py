"""仅启动模拟 CLI 和 Python 子进程，不使用任何账号或网络。"""
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import Mock, patch

from providers import ProviderError, register, registry
from providers.cli import Claude, Codex, _child_environment, _resolve


class ProviderTests(unittest.TestCase):
    def setUp(self):
        self.cancel = threading.Event()
        env = {"PEIXIE_CLAUDE_EXE": sys.executable, "PEIXIE_CODEX_EXE": sys.executable}
        self.enterContext(patch.dict(os.environ, env))

    @patch("providers.cli._windows_local_proxy", return_value="http://localhost:8888")
    def test_system_proxy_scoped_to_codex(self, read_proxy):
        with patch.dict(os.environ, {}, clear=True):
            env = _child_environment("codex")
            self.assertEqual(env["HTTPS_PROXY"], "http://localhost:8888")
            self.assertIn("127.0.0.1", env["NO_PROXY"])
            self.assertNotIn("HTTPS_PROXY", os.environ)
            self.assertNotIn("HTTPS_PROXY", _child_environment("claude"))
            os.environ["PEIXIE_SYSTEM_PROXY"] = "0"
            self.assertNotIn("HTTPS_PROXY", _child_environment("codex"))
            read_proxy.assert_called_once()

    def test_explicit_proxy_takes_priority(self):
        with patch.dict(os.environ, {"HTTPS_PROXY": "http://localhost:1234"}, clear=True), \
                patch("providers.cli._windows_local_proxy") as read_proxy:
            self.assertEqual(_child_environment("codex")["HTTPS_PROXY"], "http://localhost:1234")
            read_proxy.assert_not_called()

    def test_registry_and_reserved_ids(self):
        self.assertEqual(list(registry)[:4], ["claude", "codex", "workbuddy", "dsh"])
        for key in ("workbuddy", "dsh"):
            self.assertFalse(registry[key].available()[0])
            with self.assertRaises(ProviderError):
                registry[key].review("模拟稿", self.cancel)
        with patch.dict(registry):
            adapter = Codex()
            adapter.id = "dsh"
            register(adapter)
            self.assertIs(registry["dsh"], adapter)
            with self.assertRaises(ValueError):
                register(adapter)

    def test_invalid_override_never_runs_path_fallback(self):
        for exe in ("relative.exe", "a.bat", str(Path(sys.executable).with_suffix(".cmd"))):
            with patch.dict(os.environ, PEIXIE_CLAUDE_EXE=exe):
                self.assertIsNone(_resolve("claude"))
                self.assertFalse(Claude().available()[0])
                with self.assertRaises(ProviderError):
                    Claude().review("模拟稿", self.cancel)

    def test_path_fallback_without_desktop_path_injection(self):
        with patch.dict(os.environ, PEIXIE_CODEX_EXE="", PATH=""), \
                patch("providers.cli._packaged_codex", return_value=[Path(sys.executable)]), \
                patch("providers.cli.Path.home", return_value=Path(sys.executable).parent):
            self.assertEqual(_resolve("codex"), Path(sys.executable))

    def test_empty_and_precancelled_prompts_do_not_launch(self):
        with patch("providers.cli.subprocess.Popen") as run:
            with self.assertRaises(ProviderError):
                Codex().review(" \n", self.cancel)
            with self.assertRaises(ProviderError):
                Claude().review("测试\ud800", self.cancel)
            self.cancel.set()
            with self.assertRaisesRegex(ProviderError, "取消"):
                Claude().review("未发送", self.cancel)
            run.assert_not_called()

    def test_prompt_only_goes_to_stdin(self):
        prompt = "第 1 章\n窗前 &$() \u2014 \"hello\"。\n"
        for provider, response in ((Claude(), json.dumps({"result": "建议"})), (Codex(), "建议\n")):
            with self.subTest(provider=provider.id), patch("providers.cli.subprocess.Popen") as run:
                child = run.return_value
                child.returncode = 0
                child.poll.return_value = 0
                child.communicate.return_value = (response.encode(), b"not a suggestion")
                self.assertEqual(provider.review(prompt, self.cancel), "建议")
                argv = run.call_args.args[0]
                options = run.call_args.kwargs
                self.assertNotIn(prompt, " ".join(argv))
                child.communicate.assert_called_once_with(prompt.encode("utf-8"))
                self.assertFalse(options["shell"])
                self.assertEqual(options["stdin"], subprocess.PIPE)
                self.assertFalse(Path(options["cwd"]).exists())
                if provider.id == "claude":
                    self.assertEqual(argv[argv.index("--tools") + 1], "")
                    self.assertIn("--strict-mcp-config", argv)
                    self.assertIn("--no-session-persistence", argv)
                else:
                    self.assertEqual(argv[-1], "-")
                    self.assertEqual(argv[argv.index("--sandbox") + 1], "read-only")
                    self.assertIn("--ephemeral", argv)
                    self.assertIn("shell_tool", argv)

    def test_stdin_long_chinese_echo_from_temporary_directory(self):
        prompt = "虚构对话，“明天见。”\n" * 8000
        fake = Codex()
        fake.args = (
            "-I", "-B", "-c",
            "import os,sys;assert os.listdir()==[];sys.stdout.buffer.write(sys.stdin.buffer.read())",
        )
        self.assertEqual(fake.review(prompt, self.cancel, timeout=8), prompt.strip())

    def test_output_errors_are_safe(self):
        secret = "不该出现的原文"
        fake = Claude()
        for code, out, err, message in [
            (0, '{"is_error":true,"result":"Not logged in"}', "", "授权"),
            (0, "garbage", "", "格式"),
            (0, '{"result":""}', "", "没有返回"),
            (1, "", "rate limit", "额度"),
            (2, "", "stream disconnected", "连接"),
            (2, "", "unexpected argument", "版本"),
            (1, "", "unknown failure", "退出码"),
        ]:
            with self.subTest(err=err, out=out), patch("providers.cli.subprocess.Popen") as run:
                child = run.return_value
                child.returncode = child.poll.return_value = code
                child.communicate.return_value = (out.encode(), (err + secret).encode())
                with self.assertRaisesRegex(ProviderError, message) as caught:
                    fake.review(secret, self.cancel)
                self.assertNotIn(secret, str(caught.exception))

    def test_cancel_ends_child_process_tree(self):
        with patch("providers.cli.subprocess.Popen") as run, patch("providers.cli.psutil.Process") as proc:
            child = run.return_value
            child.poll.return_value = None
            descendant = Mock()
            proc.return_value.children.return_value = [descendant]

            def cancelled(data):
                self.cancel.set()
                return b"", b""

            child.communicate.side_effect = cancelled
            with self.assertRaisesRegex(ProviderError, "取消"):
                Codex().review("短文", self.cancel)
            proc.return_value.children.assert_called_once_with(recursive=True)
            descendant.kill.assert_called_once()
            child.kill.assert_called_once()

    def test_termination_even_if_child_is_not_reading_stdin(self):
        fake = Codex()
        fake.args = ("-I", "-B", "-c", "import time;time.sleep(30)")
        for timeout, message in ((0.2, "超时"), (10, "取消")):
            with self.subTest(message=message):
                timer = threading.Timer(0.25, self.cancel.set)
                if message == "取消":
                    timer.start()
                started = time.monotonic()
                try:
                    with self.assertRaisesRegex(ProviderError, message):
                        fake.review("模拟稿" * 30000, self.cancel, timeout=timeout)
                    self.assertLess(time.monotonic() - started, 5)
                finally:
                    timer.cancel()
