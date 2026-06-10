"""
增强通知模块 - Tkinter 右侧弹窗

完全替代 notify-py，用独立大窗口展示推送内容：
- 贴靠屏幕右侧，高度占满
- 无字数限制，展示完整内容
- 每篇文章独立卡片（匹配度、来源、时间、摘要）
- 👍/👎 按钮直接反馈
- 相似内容自动合并，同时展示多个 URL 和时间
- 滚动浏览 + 置顶显示
"""

import logging
import threading
import queue
import webbrowser
import tkinter as tk
from tkinter import font as tkfont
from datetime import datetime
from typing import Callable, List, Optional

logger = logging.getLogger(__name__)

# === 配色方案 ===
C = {
    "bg": "#F0F2F5",
    "card": "#FFFFFF",
    "border": "#E4E6EB",
    "title": "#050505",
    "text": "#1C1E21",
    "muted": "#65676B",
    "accent": "#1877F2",
    "accent_hover": "#166FE5",
    "success": "#2E7D32",
    "warning": "#E65100",
    "like_bg": "#E8F5E9",
    "like_fg": "#2E7D32",
    "dislike_bg": "#FFEBEE",
    "dislike_fg": "#C62828",
    "link": "#1565C0",
}


class NotificationPopup:
    """
    Tkinter 弹窗，贴靠屏幕右侧，展示推送文章列表。
    独立线程运行，不阻塞主 async 循环。
    """

    def __init__(self, feedback_callback: Optional[Callable] = None):
        self._article_queue: queue.Queue = queue.Queue()
        self._thread: Optional[threading.Thread] = None
        self._root: Optional[tk.Tk] = None
        self._feedback_callback = feedback_callback
        self._articles_frame: Optional[tk.Frame] = None
        self._canvas: Optional[tk.Canvas] = None
        self._count_label: Optional[tk.Label] = None

    # ── 公开方法（线程安全）──────────────────────────

    def show_articles(self, articles: List[dict]):
        """向弹窗推送一批文章（可在任意线程调用）"""
        self._article_queue.put(articles)
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._run, daemon=True)
            self._thread.start()

    def close(self):
        """关闭弹窗"""
        if self._root:
            self._root.after(0, self._hide)

    # ── Tkinter 线程 ──────────────────────────────

    def _run(self):
        self._root = tk.Tk()
        self._root.title("AI 信息助手")
        self._root.configure(bg=C["bg"])

        # 窗口样式
        self._root.attributes("-toolwindow", True)   # 无任务栏入口
        self._root.attributes("-topmost", True)       # 置顶

        # 尺寸 & 位置（右侧贴边）
        W = 460
        sw = self._root.winfo_screenwidth()
        sh = self._root.winfo_screenheight()
        self._root.geometry(f"{W}x{sh}+{sw - W}+0")
        self._root.minsize(380, 400)

        # 整体布局
        self._root.grid_rowconfigure(0, weight=0)   # 标题栏
        self._root.grid_rowconfigure(1, weight=1)   # 内容区
        self._root.grid_rowconfigure(2, weight=0)   # 底部栏
        self._root.grid_columnconfigure(0, weight=1)

        self._build_header()
        self._build_scrollable()
        self._build_footer()

        # 轮询队列
        self._poll_queue()

        self._root.protocol("WM_DELETE_WINDOW", self._hide)
        self._root.mainloop()

    # ── UI 构建 ──────────────────────────────────

    def _build_header(self):
        header = tk.Frame(self._root, bg=C["accent"], height=52)
        header.grid(row=0, column=0, sticky="ew")
        header.grid_propagate(False)

        icon = tk.Label(header, text="🤖", bg=C["accent"], fg="white",
                        font=("Segoe UI", 16))
        icon.pack(side=tk.LEFT, padx=(14, 6), pady=10)

        title = tk.Label(header, text="AI 信息助手 · 今日推送",
                         bg=C["accent"], fg="white",
                         font=("Segoe UI", 13, "bold"))
        title.pack(side=tk.LEFT, pady=10)

        self._count_label = tk.Label(header, text="", bg=C["accent"], fg="#B3D4FC",
                                     font=("Segoe UI", 12))
        self._count_label.pack(side=tk.LEFT, padx=(6, 0), pady=10)

        close_btn = tk.Label(header, text="✕", bg=C["accent"], fg="white",
                             font=("Segoe UI", 16), cursor="hand2")
        close_btn.pack(side=tk.RIGHT, padx=14, pady=10)
        close_btn.bind("<Button-1>", lambda e: self._hide())

    def _build_scrollable(self):
        container = tk.Frame(self._root, bg=C["bg"])
        container.grid(row=1, column=0, sticky="nsew")
        container.grid_rowconfigure(0, weight=1)
        container.grid_columnconfigure(0, weight=1)

        self._canvas = tk.Canvas(container, bg=C["bg"], highlightthickness=0)
        scrollbar = tk.Scrollbar(container, orient="vertical", command=self._canvas.yview)
        self._canvas.configure(yscrollcommand=scrollbar.set)

        scrollbar.grid(row=0, column=1, sticky="ns")
        self._canvas.grid(row=0, column=0, sticky="nsew")

        self._articles_frame = tk.Frame(self._canvas, bg=C["bg"])
        self._canvas_win = self._canvas.create_window(
            (0, 0), window=self._articles_frame, anchor="nw"
        )

        self._articles_frame.bind("<Configure>", self._on_frame_cfg)
        self._canvas.bind("<Configure>", self._on_canvas_cfg)

        # 滚轮
        self._canvas.bind("<Enter>", lambda e: self._root.bind_all(
            "<MouseWheel>", self._on_wheel))
        self._canvas.bind("<Leave>", lambda e: self._root.unbind_all("<MouseWheel>"))

    def _build_footer(self):
        footer = tk.Frame(self._root, bg=C["bg"], height=44)
        footer.grid(row=2, column=0, sticky="ew")
        footer.grid_propagate(False)

        btn = tk.Button(footer, text="全部关闭", bg=C["accent"], fg="white",
                        font=("Segoe UI", 10), relief="flat", cursor="hand2",
                        activebackground=C["accent_hover"], activeforeground="white",
                        command=self._hide)
        btn.pack(side=tk.RIGHT, padx=14, pady=6)

    # ── 事件处理 ──────────────────────────────────

    def _on_frame_cfg(self, event):
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))

    def _on_canvas_cfg(self, event):
        self._canvas.itemconfig(self._canvas_win, width=event.width - 4)

    def _on_wheel(self, event):
        self._canvas.yview_scroll(int(-1 * (event.delta / 120)), "units")

    def _hide(self):
        if self._root:
            self._root.withdraw()

    # ── 队列轮询 ─────────────────────────────────

    def _poll_queue(self):
        try:
            articles = self._article_queue.get_nowait()
            self._render_articles(articles)
        except queue.Empty:
            pass
        if self._root:
            self._root.after(300, self._poll_queue)

    # ── 渲染文章 ─────────────────────────────────

    def _render_articles(self, articles: List[dict]):
        """清空并重新渲染所有文章卡片"""
        for w in self._articles_frame.winfo_children():
            w.destroy()

        if not articles:
            lbl = tk.Label(self._articles_frame, text="📭 暂无新的推送",
                           bg=C["bg"], fg=C["muted"], font=("Segoe UI", 12), pady=60)
            lbl.pack()
            self._update_count(0)
            return

        self._update_count(len(articles))

        for i, article in enumerate(articles):
            card = _ArticleCard(self._articles_frame, article, i + 1,
                                self._feedback_callback)
            card.pack(fill=tk.X, padx=12, pady=(0 if i == 0 else 0, 0))
            if i < len(articles) - 1:
                # 分割线
                sep = tk.Frame(self._articles_frame, bg=C["border"], height=1)
                sep.pack(fill=tk.X, padx=16)

        # 底部留白
        tk.Label(self._articles_frame, bg=C["bg"], height=1).pack()

        self._articles_frame.update_idletasks()
        self._canvas.configure(scrollregion=self._canvas.bbox("all"))
        self._canvas.yview_moveto(0)

        # 显示窗口
        self._root.deiconify()
        self._root.lift()

    def _update_count(self, n: int):
        if self._count_label:
            self._count_label.configure(text=f"({n} 篇)" if n else "")


class _ArticleCard(tk.Frame):
    """单篇文章卡片"""

    def __init__(self, parent, article: dict, index: int,
                 feedback_callback: Optional[Callable] = None):
        super().__init__(parent, bg=C["card"])
        self.article = article
        self.index = index
        self.feedback_callback = feedback_callback
        self._build()

    def _build(self):
        # ── 标题 ──
        title = self.article.get("title", "")
        title_lbl = tk.Label(self, text=title,
                             bg=C["card"], fg=C["title"],
                             font=("Segoe UI", 12, "bold"),
                             wraplength=420, justify=tk.LEFT, anchor="w",
                             cursor="hand2")
        title_lbl.pack(fill=tk.X, padx=16, pady=(14, 2))
        title_lbl.bind("<Button-1>", lambda e: self._open_url())

        # ── 匹配度进度条 ──
        score = self.article.get("effective_score",
                                 self.article.get("score", 0))
        raw_score = self.article.get("score", 0)
        bar_frame = tk.Frame(self, bg=C["card"])
        bar_frame.pack(fill=tk.X, padx=16, pady=(4, 2))

        BW = 180
        fill_w = max(0, min(BW, int(BW * score)))
        color = C["success"] if score >= 0.7 else (C["warning"] if score >= 0.45 else "#D32F2F")
        bar = tk.Canvas(bar_frame, width=BW, height=10, bg=C["border"],
                        highlightthickness=0)
        bar.create_rectangle(2, 1, fill_w - 2, 9, fill=color, outline="")
        bar.pack(side=tk.LEFT)

        score_txt = f"{score:.0%}"
        if score != raw_score:
            score_txt = f"{score:.0%} (原始 {raw_score:.0%})"
        tk.Label(bar_frame, text=score_txt, bg=C["card"], fg=C["muted"],
                 font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(6, 0))

        # ── 元数据（来源 · 时间 · 原因） ──
        meta_parts = []
        src = self.article.get("source", "")
        if src:
            meta_parts.append(f"📌 {src}")
        pub = self.article.get("published", "")
        if pub:
            try:
                if isinstance(pub, str):
                    dt = datetime.fromisoformat(pub)
                else:
                    dt = pub
                meta_parts.append(f"🕐 {dt.strftime('%m-%d %H:%M')}")
            except Exception:
                pass
        reason = self.article.get("judge_reason", "")
        if reason:
            meta_parts.append(f"💡 {reason[:60]}")

        if meta_parts:
            tk.Label(self, text="  ".join(meta_parts),
                     bg=C["card"], fg=C["muted"],
                     font=("Segoe UI", 9), anchor="w", wraplength=420,
                     justify=tk.LEFT).pack(fill=tk.X, padx=16, pady=(0, 4))

        # ── 合并内容（多个相似文章） ──
        grouped = self.article.get("grouped_articles", [])
        if grouped:
            extra = grouped[1:]  # 第一篇是当前这篇
            g_frame = tk.Frame(self, bg="#F0F7FF")
            g_frame.pack(fill=tk.X, padx=16, pady=(0, 4))

            tk.Label(g_frame, text=f"📎 另有 {len(extra)} 篇相关内容",
                     bg="#F0F7FF", fg=C["accent"],
                     font=("Segoe UI", 9, "bold")).pack(anchor="w", padx=10, pady=(6, 2))

            for ea in extra[:5]:  # 最多显示 5 条合并
                url = ea.get("url", "")
                t = ea.get("title", "")[:70]
                epub = ea.get("published", "")
                etime = ""
                if epub:
                    try:
                        if isinstance(epub, str):
                            etime = datetime.fromisoformat(epub).strftime("%m-%d %H:%M")
                        else:
                            etime = epub.strftime("%m-%d %H:%M")
                    except Exception:
                        pass
                parts = [t]
                if etime:
                    parts.append(f"({etime})")
                link_lbl = tk.Label(g_frame, text="  •  " + " ".join(parts),
                                    bg="#F0F7FF", fg=C["link"],
                                    font=("Segoe UI", 9),
                                    anchor="w", cursor="hand2", wraplength=390,
                                    justify=tk.LEFT)
                link_lbl.pack(fill=tk.X, padx=10, pady=(0, 1))
                link_lbl.bind("<Button-1>", lambda e, u=url: webbrowser.open(u))

            if len(extra) > 5:
                tk.Label(g_frame, text=f"  ... 及另外 {len(extra) - 5} 篇",
                         bg="#F0F7FF", fg=C["muted"],
                         font=("Segoe UI", 8, "italic")).pack(anchor="w", padx=10, pady=(0, 6))

        # ── 摘要 ──
        summary = (self.article.get("summary_generated", "")
                   or self.article.get("summary", ""))
        if summary:
            tk.Label(self, text=summary, bg=C["card"], fg=C["text"],
                     font=("Segoe UI", 10),
                     wraplength=420, justify=tk.LEFT, anchor="w",
                     padx=16, pady=(4, 6)).pack(fill=tk.X)

        # ── 反馈 & 链接按钮 ──
        bottom = tk.Frame(self, bg=C["card"])
        bottom.pack(fill=tk.X, padx=16, pady=(0, 12))

        like_btn = tk.Label(bottom, text="👍 感兴趣",
                            bg=C["like_bg"], fg=C["like_fg"],
                            font=("Segoe UI", 9), cursor="hand2",
                            padx=10, pady=3)
        like_btn.pack(side=tk.LEFT, padx=(0, 8))
        like_btn.bind("<Button-1>", lambda e: self._feedback("like"))

        dislike_btn = tk.Label(bottom, text="👎 不感兴趣",
                               bg=C["dislike_bg"], fg=C["dislike_fg"],
                               font=("Segoe UI", 9), cursor="hand2",
                               padx=10, pady=3)
        dislike_btn.pack(side=tk.LEFT)
        dislike_btn.bind("<Button-1>", lambda e: self._feedback("dislike"))

        url = self.article.get("url", "")
        if url:
            open_btn = tk.Label(bottom, text="🔗 打开链接",
                                bg=C["card"], fg=C["link"],
                                font=("Segoe UI", 9), cursor="hand2",
                                padx=10, pady=3)
            open_btn.pack(side=tk.RIGHT)
            open_btn.bind("<Button-1>", lambda e: self._open_url())

    def _open_url(self):
        url = self.article.get("url", "")
        if url:
            webbrowser.open(url)

    def _feedback(self, fb_type: str):
        aid = self.article.get("id")
        if aid and self.feedback_callback:
            try:
                self.feedback_callback(aid, fb_type)
                logger.info(f"📬 反馈已记录: {fb_type} (文章 #{aid})")
            except Exception as e:
                logger.error(f"反馈处理失败: {e}")


# ══════════════════════════════════════════════
# 全局访问
# ══════════════════════════════════════════════

_notifier: Optional[NotificationPopup] = None


def get_notifier(feedback_callback: Optional[Callable] = None) -> NotificationPopup:
    """获取全局通知器单例"""
    global _notifier
    if _notifier is None:
        _notifier = NotificationPopup(feedback_callback)
    return _notifier


def set_feedback_callback(cb: Callable):
    """设置反馈回调（在 main.py 初始化时调用）"""
    n = get_notifier()
    n._feedback_callback = cb
