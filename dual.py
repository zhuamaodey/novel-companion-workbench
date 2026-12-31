"""由作者主动打开两个交互终端。这里只传角色和启动选项，不读取或发送稿件。"""
import argparse
import json
from pathlib import Path
import shutil
import subprocess

from providers.cli import _child_environment, _resolve

WORKSPACE = Path(r"E:\avocation")
PROVIDERS = {"claude": "Claude Code", "codex": "Codex"}
HOOKS = {
    ".codex/hooks.json": ".codex/hooks/session-start.js",
    ".claude/settings.json": "novel/.claude/hooks/session-start.js",
}
ENTRIES = (
    *HOOKS.values(), "novel/.claude/hooks/shared-context.cjs",
    "novel/CLAUDE.md", "novel/记忆/MEMORY.md", "novel/记忆/HANDOFF-待办与交接.md", "AGENTS.md",
)
READER = (
    "你只担任小说读者。等待作者指定版本和正文。若启动时未收到档案，审稿前依次只读 "
    "novel/CLAUDE.md、novel/记忆/MEMORY.md、novel/世界档/ 下最新的非下划线开头世界卡、"
    "novel/记忆/HANDOFF-待办与交接.md。缺卡就说明，禁止自行翻旧稿和备份。"
    "只对本轮提供的文字提问，关注阅读感受、人物动机、情绪和节奏。"
    "每次最多提三个有原文依据的问题，不代写、不改稿、不给替换句，不修改任何文件。"
)


def _configured(path: Path, script: str) -> bool:
    """核对声明，不执行脚本，也不请求目录或 hook 信任。"""
    try:
        data = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return False
    if not isinstance(data, dict) or data.get("disableAllHooks"):
        return False
    hooks = data.get("hooks")
    groups = hooks.get("SessionStart") if isinstance(hooks, dict) else None
    if not isinstance(groups, list):
        return False
    for group in groups:
        commands = group.get("hooks") if isinstance(group, dict) else None
        if not isinstance(commands, list):
            continue
        for item in commands:
            if not isinstance(item, dict) or item.get("type") != "command":
                continue
            command = item.get("commandWindows") or item.get("command")
            if isinstance(command, str) and script in command.replace("\\", "/"):
                return True
    return False


def _preflight() -> tuple[dict[str, Path], list[str]]:
    errors = []
    if not WORKSPACE.is_dir():
        errors.append(f"找不到小说工作区 {WORKSPACE}。")
    else:
        for entry in ENTRIES:
            path = WORKSPACE / entry
            try:
                present = path.is_file() and path.stat().st_size > 0
            except OSError:
                present = False
            if not present:
                errors.append(f"缺少、无法访问或为空的读档入口 {entry}")
        for config, script in HOOKS.items():
            if not _configured(WORKSPACE / config, script):
                errors.append(f"请核对 {config} 的 SessionStart 配置，应指向 {script}。")
    if not shutil.which("node.exe"):
        errors.append("未找到 node.exe，请检查 Node.js 和 PATH。")
    programs = {}
    for key, name in PROVIDERS.items():
        try:
            path = _resolve(key)
        except (OSError, ValueError):
            path = None
        if path is None:
            errors.append(f"未找到 {name}，请设置 PEIXIE_{key.upper()}_EXE 为原生程序的绝对路径。")
        else:
            programs[key] = path
    return programs, errors


def _command(key: str, exe: Path) -> list[str]:
    # 不用位置参数、管道或模拟粘贴，首条消息由作者在终端里发送。
    if key == "claude":
        return [
            str(exe), "--name", "陪写 · 读者", "--append-system-prompt", READER,
            "--tools", "Read,Glob,Grep", "--permission-mode", "dontAsk",
            "--strict-mcp-config", "--no-chrome", "--prompt-suggestions", "false",
        ]
    return [
        str(exe), "--no-daemon", "-C", str(WORKSPACE), "--sandbox", "read-only",
        "--ask-for-approval", "never", "--disable", "memories",
        "--disable", "apps", "--disable", "remote_plugin",
    ]


def open_terminals() -> list[str]:
    """两家入口都齐全才启动。已经打开的交互窗口由作者自行管理。"""
    programs, errors = _preflight()
    if errors:
        return errors
    for key, exe in programs.items():
        try:
            env = _child_environment(key)
            env["PEIXIE_DUAL"] = "1"
            subprocess.Popen(
                _command(key, exe), cwd=WORKSPACE, env=env, shell=False,
                creationflags=subprocess.CREATE_NEW_CONSOLE,
            )
        except (OSError, ValueError, subprocess.SubprocessError):
            errors.append(f"{PROVIDERS[key]} 终端启动失败，请检查程序路径和系统权限。")
    return errors


def main(argv=None):
    parser = argparse.ArgumentParser(description="打开 Claude Code 和 Codex 陪写终端")
    parser.add_argument("--check", action="store_true", help="只检查本地入口，不打开终端或调用 AI")
    args = parser.parse_args(argv)
    if args.check:
        programs, errors = _preflight()
        print("小说工作区", WORKSPACE)
        for key, path in programs.items():
            print(PROVIDERS[key], path)
        if not errors:
            print("双终端与读档入口检查通过。未执行 hook，未检查授权、信任或联网。")
    else:
        errors = open_terminals()
    for error in errors:
        print(error)
    return 1 if errors else 0


if __name__ == "__main__":
    raise SystemExit(main())
