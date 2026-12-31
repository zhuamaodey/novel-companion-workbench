"""手工联通测试，会使用 CLI 额度。只发送下方写死的虚构短句。"""
from pathlib import Path
import sys
import tempfile

from .test_panel import Sidebar, add_draft, create_app, wait_for


def smoke(keys):
    if not keys or not set(keys) <= {"claude", "codex"}:
        raise ValueError("请选择 claude 或 codex。")
    app = create_app()
    app.setQuitOnLastWindowClosed(False)
    with tempfile.TemporaryDirectory(dir=Path(__file__).parent, prefix="smoke") as tmp:
        root = Path(tmp)
        sample = "小鹿沿着河河岸奔跑。"
        add_draft(root, sample)
        panel = Sidebar(root, follow=False)
        try:
            wait_for(lambda: panel.preview.toPlainText() == sample)
            for key, item in panel.ai_buttons.items():
                item.setChecked(key in keys)
            if set(panel._selected()) != set(keys):
                print("CLI 不可用，请检查路径。")
                return False
            panel.modes.button(1).click()
            panel.note.setPlainText("只需要指出重复字并给出改后的完整句子，限三十字。")
            panel.send.click()
            wait_for(lambda: panel.review and not panel._busy(), timeout=170)
            passed = True
            for key in keys:
                panel.author.setCurrentIndex(panel.author.findData(key))
                text = panel.answer.toPlainText()
                print(key, text[:150], flush=True)
                passed &= key in panel.review.replies and "小鹿沿着河岸奔跑" in text
            return passed
        finally:
            panel.close()


if __name__ == "__main__":
    sys.exit(0 if smoke(sys.argv[1:] or ("claude", "codex")) else 1)
