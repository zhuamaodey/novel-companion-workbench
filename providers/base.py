"""AI 适配器只接收已经过用户确认的文本，不依赖 Qt 或历史目录。"""
from threading import Event
from typing import Protocol


class ProviderError(Exception):
    """适合直接展示到界面的错误。不要附上原文、命令输出或凭据。"""


class Provider(Protocol):
    id: str
    name: str

    def available(self) -> tuple[bool, str]: ...

    def review(self, prompt: str, cancel: Event, timeout: float = 150) -> str: ...


class PendingProvider:
    def __init__(self, provider_id: str, name: str):
        self.id = provider_id
        self.name = name

    def available(self) -> tuple[bool, str]:
        return False, "预留接口，暂未接入"

    def review(self, prompt: str, cancel: Event, timeout: float = 150) -> str:
        raise ProviderError(f"{self.name} 暂未接入，请选择其他 AI。")
