"""用独立进程调用本机 CLI。稿件只走 stdin，不作为命令行参数或错误信息。"""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile
from threading import Event, Thread
import time

import psutil

from .base import ProviderError


def _windows_local_proxy() -> str | None:
    """仅读取当前用户已启用的简单回环代理，不处理 PAC、远程地址或账号。"""
    if os.name != "nt":
        return None
    import winreg
    try:
        key = r"Software\Microsoft\Windows\CurrentVersion\Internet Settings"
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as settings:
            if not winreg.QueryValueEx(settings, "ProxyEnable")[0]:
                return None
            server = winreg.QueryValueEx(settings, "ProxyServer")[0]
    except OSError:
        return None
    m = re.fullmatch(r"(127\.0\.0\.1|localhost):([0-9]{1,5})", server, re.I)
    if m and 0 < int(m[2]) < 65536:
        return "http://" + server
    return None


def _child_environment(provider_id: str) -> dict[str, str]:
    env = os.environ.copy()
    if (provider_id == "codex" and env.get("PEIXIE_SYSTEM_PROXY", "1") != "0"
            and not any(env.get(k) for k in ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY"))):
        proxy = _windows_local_proxy()
        if proxy:
            env.update(HTTPS_PROXY=proxy, HTTP_PROXY=proxy)
            env.setdefault("NO_PROXY", "localhost,127.0.0.1,::1")
    return env


def _packaged_codex():
    """桌面版只注入自己的 PATH。通过 Windows 包注册表找到实际的 CLI。"""
    if os.name != "nt":
        return
    import winreg

    key = (r"Software\Classes\Local Settings\Software\Microsoft\Windows"
           r"\CurrentVersion\AppModel\Repository\Packages")
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as packages:
            names = [winreg.EnumKey(packages, i) for i in range(winreg.QueryInfoKey(packages)[0])]
            for name in sorted(names, reverse=True):
                if not name.startswith("OpenAI.Codex_"):
                    continue
                try:
                    with winreg.OpenKey(packages, name) as package:
                        root = winreg.QueryValueEx(package, "PackageRootFolder")[0]
                        yield Path(root) / "app" / "resources" / "codex.exe"
                except OSError:
                    continue
    except OSError:
        return


def _candidates(provider_id: str):
    filename = provider_id + (".exe" if os.name == "nt" else "")
    for directory in os.get_exec_path():
        folder = Path(directory.strip('"'))
        if not folder.is_absolute():
            continue
        yield folder / filename
        # npm 的 .cmd 包装脚本依赖 cmd.exe。直接运行其指向的原生程序。
        if provider_id == "claude":
            yield folder / "node_modules" / "@anthropic-ai" / "claude-code" / "bin" / "claude.exe"
    yield Path.home() / ".local" / "bin" / filename
    if provider_id == "codex":
        yield from _packaged_codex()


def _resolve(provider_id: str) -> Path | None:
    override = os.getenv(f"PEIXIE_{provider_id.upper()}_EXE")
    candidates = [Path(override)] if override else _candidates(provider_id)
    for path in candidates:
        if not path.is_absolute() or (os.name == "nt" and path.suffix.lower() != ".exe"):
            continue
        if path.is_file() and os.access(path, os.X_OK):
            return path
    return None


def _terminate(process: subprocess.Popen) -> None:
    if process.poll() is not None:
        return
    try:
        children = psutil.Process(process.pid).children(recursive=True)
    except psutil.Error:
        children = []
    for child in reversed(children):
        try:
            child.kill()
        except psutil.Error:
            pass
    try:
        process.kill()
        process.wait(timeout=2)
    except (OSError, subprocess.TimeoutExpired):
        pass


def _exchange(process: subprocess.Popen, data: bytes, cancel: Event, timeout: float):
    # Windows 上长文写入管道也可能阻塞。在独立线程中写入并同时抽干两个输出流。
    result = []
    done = Event()

    def communicate():
        try:
            result.append(process.communicate(data))
        except OSError:
            pass
        finally:
            done.set()

    until = time.monotonic() + timeout
    worker = Thread(target=communicate, daemon=True)
    try:
        worker.start()
        while not done.is_set():
            if cancel.is_set():
                raise ProviderError("已取消本次审稿。")
            remaining = until - time.monotonic()
            if remaining <= 0:
                raise ProviderError("审稿超时，请检查网络或缩短选段后重试。")
            done.wait(min(remaining, 0.1))
        if cancel.is_set():
            raise ProviderError("已取消本次审稿。")
        if not result:
            raise ProviderError("无法与 AI 命令行程序通信，请稍后重试。")
        return result[0]
    finally:
        if process.poll() is None:
            _terminate(process)
        if worker.is_alive():
            worker.join(timeout=1)


def _failure(name: str, output: str, code: int) -> ProviderError:
    # CLI 错误流可能包含提示词、用户目录、代理地址或凭据，绝不直接回显。
    text = output.lower()
    reasons = (
        (("usage limit", "rate limit", "quota", "429", "credit balance", "billing"),
         "额度不足或请求过于频繁，请检查账户用量。"),
        (("unauthorized", "not logged", "sign in", "login", "api key", "authentication", "401", "403"),
         "授权不可用，请先在终端确认登录状态或 API 配置。"),
        (("unexpected argument", "unknown option", "unknown feature", "unrecognized option"),
         "命令行版本不兼容，请更新 CLI 并检查路径。"),
        (("network", "connect", "timed out", "timeout", "dns", "certificate", "fetch failed", "stream disconnected"),
         "连接失败，请检查网络、代理或服务状态。"),
    )
    for words, message in reasons:
        if any(word in text for word in words):
            return ProviderError(f"{name} {message}")
    return ProviderError(f"{name} 未完成审稿（退出码 {code}），请在终端检查 CLI 是否可用。")


class CommandProvider:
    id: str
    name: str
    args: tuple[str, ...]

    def available(self) -> tuple[bool, str]:
        if _resolve(self.id):
            return True, "已找到本机 CLI，发送时检查授权"
        return False, f"未找到 {self.name} CLI，请设置 PEIXIE_{self.id.upper()}_EXE"

    def review(self, prompt: str, cancel: Event, timeout: float = 150) -> str:
        if cancel.is_set():
            raise ProviderError("已取消本次审稿。")
        if not prompt.strip():
            raise ProviderError("请选择有正文的稿件。")
        try:
            data = prompt.encode("utf-8")
        except UnicodeEncodeError:
            raise ProviderError("选段含有无法识别的字符，请重新选择。") from None
        executable = _resolve(self.id)
        if not executable:
            raise ProviderError(self.available()[1])
        try:
            with tempfile.TemporaryDirectory(prefix="peixie-", ignore_cleanup_errors=True) as cwd:
                process = subprocess.Popen(
                    [str(executable), *self.args], shell=False, cwd=cwd,
                    env=_child_environment(self.id),
                    stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                out, err = _exchange(process, data, cancel, timeout)
        except OSError:
            raise ProviderError(f"无法启动 {self.name}，请检查程序路径和系统权限。") from None
        text = out.decode("utf-8-sig", errors="replace").strip()
        if process.returncode:
            raise _failure(self.name, text + "\n" + err.decode("utf-8", "replace"), process.returncode)
        answer = self._answer(text)
        if not answer:
            raise ProviderError(f"{self.name} 没有返回建议，请稍后重试。")
        return answer

    def _answer(self, text: str) -> str:
        return text


class Claude(CommandProvider):
    id = "claude"
    name = "Claude"
    args = (
        "--print", "--output-format", "json", "--safe-mode", "--no-session-persistence",
        "--strict-mcp-config", "--disable-slash-commands", "--no-chrome",
        "--permission-mode", "dontAsk", "--tools", "",
    )

    def _answer(self, text: str) -> str:
        try:
            result = json.loads(text)
        except json.JSONDecodeError:
            raise ProviderError("Claude 返回格式异常，请检查 Claude Code 版本。") from None
        if not isinstance(result, dict) or result.get("is_error"):
            raise _failure(self.name, text, 0)
        value = result.get("result")
        return value.strip() if isinstance(value, str) else ""


class Codex(CommandProvider):
    id = "codex"
    name = "Codex"
    args = (
        "--no-daemon", "--ask-for-approval", "never", "exec",
        "--skip-git-repo-check", "--ephemeral", "--sandbox", "read-only",
        "--ignore-user-config", "--web-search", "disabled", "--no-read-memories",
        "--no-subagents", "--disable", "shell_tool", "--disable", "unified_exec",
        "--disable", "hooks", "--disable", "apps", "--disable", "remote_plugin",
        "--color", "never", "-",
    )
