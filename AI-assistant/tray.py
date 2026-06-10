"""
系统托盘模块 - Windows 导航栏图标

提供：
  - 左键单击 → 立即爬取（默认操作）
  - 右键菜单 → 兴趣词设置 / 推送记录 / 退出

通信方式：
  通过 threading.Event 与主 async 循环通信
"""

import logging
import os
import threading
from typing import Callable, Optional

logger = logging.getLogger(__name__)

# ── 跨线程信号 ──────────────────────────────
_crawl_requested = threading.Event()
_exit_requested = threading.Event()


def is_crawl_requested() -> bool:
    """主循环轮询：是否有爬取请求"""
    return _crawl_requested.is_set()


def acknowledge_crawl():
    """主循环确认：已处理爬取请求"""
    _crawl_requested.clear()


def is_exit_requested() -> bool:
    """主循环轮询：是否请求退出"""
    return _exit_requested.is_set()


# ── 系统托盘 ────────────────────────────────


class TrayManager:
    """系统托盘图标管理器"""

    def __init__(self, on_keywords: Optional[Callable] = None,
                 on_history: Optional[Callable] = None):
        self.on_keywords = on_keywords
        self.on_history = on_history
        self.icon: Optional["pystray.Icon"] = None
        self._thread: Optional[threading.Thread] = None

    def start(self):
        """启动托盘图标（后台线程）"""
        if self._thread and self._thread.is_alive():
            return
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._thread.start()
        logger.info("🔶 系统托盘已启动（右键菜单查看选项）")

    def stop(self):
        """停止托盘图标"""
        if self.icon:
            self.icon.stop()
            self.icon = None

    def _run(self):
        import pystray
        from PIL import Image, ImageDraw

        icon_img = self._create_icon()

        menu = pystray.Menu(
            pystray.MenuItem(
                "🔄 立即爬取",
                self._request_crawl,
                default=True,  # 左键触发
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("✏️ 设置兴趣词", self._on_keywords),
            pystray.MenuItem("📋 推送记录", self._on_history),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                "🖥️ 开机自启", self._toggle_startup,
                checked=lambda _: self._is_startup_registered(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("🚪 退出", self._exit),
        )

        self.icon = pystray.Icon("ai_assistant", icon_img, "AI 信息助手", menu)
        self.icon.run()

    def _request_crawl(self):
        """请求爬取（设置信号）"""
        _crawl_requested.set()
        logger.info("🔶 爬取请求已提交")

    def _on_keywords(self):
        """打开兴趣词设置（在 dialogs 线程中执行）"""
        if self.on_keywords:
            threading.Thread(target=self.on_keywords, daemon=True).start()

    def _on_history(self):
        """打开推送记录（在 dialogs 线程中执行）"""
        if self.on_history:
            threading.Thread(target=self.on_history, daemon=True).start()

    def _is_startup_registered(self) -> bool:
        """检查是否已注册开机自启"""
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_READ,
            )
            try:
                winreg.QueryValueEx(key, "AIAssistant")
                return True
            except FileNotFoundError:
                return False
            finally:
                winreg.CloseKey(key)
        except Exception:
            return False

    def _toggle_startup(self):
        """切换开机自启状态"""
        try:
            import winreg
            key = winreg.OpenKey(
                winreg.HKEY_CURRENT_USER,
                r"Software\Microsoft\Windows\CurrentVersion\Run",
                0, winreg.KEY_SET_VALUE,
            )
            if self._is_startup_registered():
                winreg.DeleteValue(key, "AIAssistant")
                logger.info("✅ 已移除开机自启")
            else:
                script_path = __import__('sys').argv[0]
                # Try to find main.py
                import pathlib
                base = pathlib.Path(__file__).parent
                main_py = base / "main.py"
                python_exe = __import__('sys').executable
                vbs_content = f'''CreateObject("WScript.Shell").Run "{python_exe} \\"{main_py}\\"", 0, False\r\n'''
                vbs_path = base / "start_assistant.vbs"
                vbs_path.write_text(vbs_content, encoding="utf-8")
                winreg.SetValueEx(key, "AIAssistant", 0, winreg.REG_SZ, str(vbs_path))
                logger.info(f"✅ 已注册开机自启: {vbs_path}")
            winreg.CloseKey(key)
        except Exception as e:
            logger.error(f"切换开机自启失败: {e}")

    def _exit(self):
        """退出程序"""
        _exit_requested.set()
        self.stop()
        # Force exit after a timeout (in case main loop is stuck)
        threading.Timer(3.0, lambda: os._exit(0)).start()

    @staticmethod
    def _create_icon():
        """生成托盘图标（64x64 蓝色方块 + AI 文字）"""
        from PIL import Image, ImageDraw
        img = Image.new("RGBA", (64, 64), (24, 119, 242, 255))
        draw = ImageDraw.Draw(img)
        # 圆角效果（画 4 个角遮罩）
        for x, y in [(0, 0), (0, 56), (56, 0), (56, 56)]:
            draw.pieslice([x, y, x + 8, y + 8], 0, 360, fill=(24, 119, 242, 255))
        # "AI" 文字
        draw.text((12, 14), "AI", fill=(255, 255, 255, 255))
        return img
