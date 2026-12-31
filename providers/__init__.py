"""新增适配器时在此注册，界面无需区分各家的调用方式。"""
from .base import PendingProvider, Provider, ProviderError
from .cli import Claude, Codex

__all__ = ["Provider", "ProviderError", "registry", "register"]

registry: dict[str, Provider] = {}


def register(provider: Provider) -> None:
    """允许直接替换占位项，避免意外覆盖已启用的适配器。"""
    if provider.id in registry and not isinstance(registry[provider.id], PendingProvider):
        raise ValueError(f"重复注册 AI 接口 {provider.id}")
    registry[provider.id] = provider


register(Claude())
register(Codex())
register(PendingProvider("workbuddy", "WorkBuddy"))
register(PendingProvider("dsh", "dsh"))
