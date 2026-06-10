"""
Tkinter 交互对话框

提供：
  1. 兴趣词编辑器（查看/添加/删除关键词）
  2. 推送记录查看器（最近推送历史）
"""

import json
import logging
import tkinter as tk
from tkinter import ttk, messagebox, simpledialog
from datetime import datetime
from typing import List, Optional

from config import get_config, save_config
from storage import get_storage
from profile import get_profile, reset_profile

logger = logging.getLogger(__name__)

# 配色
C = {
    "bg": "#F0F2F5",
    "card": "#FFFFFF",
    "title": "#050505",
    "text": "#1C1E21",
    "muted": "#65676B",
    "accent": "#1877F2",
    "success": "#2E7D32",
    "warning": "#E65100",
    "error": "#C62828",
}


# ══════════════════════════════════════════════
# 兴趣词编辑器
# ══════════════════════════════════════════════

def show_keywords_dialog():
    """
    打开兴趣词编辑弹窗
    用户可查看、添加、删除兴趣关键词
    """
    root = tk.Tk()
    root.title("✏️ 设置兴趣词")
    root.configure(bg=C["bg"])
    root.geometry("520x450")
    root.resizable(True, True)
    root.minsize(400, 300)

    # 置顶
    root.attributes("-topmost", True)

    # 标题
    header = tk.Frame(root, bg=C["accent"], height=40)
    header.pack(fill=tk.X)
    header.pack_propagate(False)
    tk.Label(header, text="✏️ 兴趣关键词管理", bg=C["accent"], fg="white",
             font=("Segoe UI", 12, "bold")).pack(side=tk.LEFT, padx=14, pady=8)

    # 主内容
    main = tk.Frame(root, bg=C["bg"])
    main.pack(fill=tk.BOTH, expand=True, padx=12, pady=10)

    # 关键词列表
    list_frame = tk.Frame(main, bg=C["card"])
    list_frame.pack(fill=tk.BOTH, expand=True)

    columns = ("keyword", "weight")
    tree = ttk.Treeview(list_frame, columns=columns, show="headings",
                        selectmode="browse", height=12)
    tree.heading("keyword", text="关键词")
    tree.heading("weight", text="权重")
    tree.column("keyword", width=280, anchor="w")
    tree.column("weight", width=80, anchor="center")

    scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=tree.yview)
    tree.configure(yscrollcommand=scrollbar.set)

    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    # 底部操作按钮
    btn_frame = tk.Frame(main, bg=C["bg"])
    btn_frame.pack(fill=tk.X, pady=(10, 0))

    def refresh_list():
        """从 profile 加载关键词到列表"""
        tree.delete(*tree.get_children())
        profile = get_profile()
        for kw, w in sorted(profile.keywords.items(), key=lambda x: -x[1]):
            tree.insert("", tk.END, values=(kw, f"{w:.2f}"))

    def add_keyword():
        """添加新关键词"""
        kw = simpledialog.askstring("添加关键词", "输入新兴趣词：", parent=root)
        if not kw:
            return
        kw = kw.strip()
        if not kw:
            return

        try:
            weight_str = simpledialog.askstring(
                "设置权重", f"「{kw}」的初始权重（0.1-2.0）：",
                parent=root, initialvalue="0.5"
            )
            weight = float(weight_str) if weight_str else 0.5
            weight = max(0.1, min(2.0, weight))
        except (ValueError, TypeError):
            weight = 0.5

        profile = get_profile()
        if kw in profile.keywords:
            messagebox.showinfo("已存在", f"「{kw}」已存在，当前权重 {profile.keywords[kw]:.2f}")
            return

        profile.add_keyword(kw, weight)
        profile.save()

        # 同步到 config.json
        sync_to_config()

        refresh_list()
        logger.info(f"➕ 添加兴趣词: {kw} (权重={weight})")

    def delete_keyword():
        """删除选中的关键词"""
        selected = tree.selection()
        if not selected:
            messagebox.showwarning("未选择", "请先选择一个关键词")
            return
        kw = tree.item(selected[0], "values")[0]
        if not messagebox.askyesno("确认删除", f"确定移除「{kw}」？"):
            return

        profile = get_profile()
        profile.remove_keyword(kw)
        profile.save()

        # 同步到 config.json
        sync_to_config()

        refresh_list()
        logger.info(f"➖ 移除兴趣词: {kw}")

    def sync_to_config():
        """将 profile 的关键词同步回 config.json"""
        try:
            config = get_config()
            profile = get_profile()
            config["interests"]["keywords"] = dict(profile.keywords)
            save_config(config)
        except Exception as e:
            logger.warning(f"同步关键词到配置失败: {e}")

    def import_from_config():
        """从 config.json 重置关键词列表"""
        if not messagebox.askyesno("确认导入", "将从 config.json 重新加载关键词（会覆盖当前修改）？"):
            return
        reset_profile()
        refresh_list()
        logger.info("📥 已从配置重新加载关键词")

    # 按钮
    tk.Button(btn_frame, text="➕ 添加", command=add_keyword,
              bg=C["accent"], fg="white", relief="flat",
              font=("Segoe UI", 9), padx=12).pack(side=tk.LEFT, padx=(0, 6))

    tk.Button(btn_frame, text="➖ 删除", command=delete_keyword,
              bg=C["error"], fg="white", relief="flat",
              font=("Segoe UI", 9), padx=12).pack(side=tk.LEFT, padx=6)

    tk.Button(btn_frame, text="📥 从配置重载", command=import_from_config,
              bg=C["muted"], fg="white", relief="flat",
              font=("Segoe UI", 9), padx=12).pack(side=tk.LEFT, padx=6)

    tk.Button(btn_frame, text="✅ 完成", command=root.destroy,
              bg=C["success"], fg="white", relief="flat",
              font=("Segoe UI", 9), padx=20).pack(side=tk.RIGHT)

    # 加载数据
    refresh_list()

    root.mainloop()


# ══════════════════════════════════════════════
# 推送记录查看器
# ══════════════════════════════════════════════

def show_history_dialog():
    """
    打开推送记录弹窗
    显示最近推送的文章，支持按天数筛选
    """
    root = tk.Tk()
    root.title("📋 推送记录")
    root.configure(bg=C["bg"])
    root.geometry("700x500")
    root.resizable(True, True)
    root.minsize(500, 300)

    root.attributes("-topmost", True)

    # 标题
    header = tk.Frame(root, bg=C["accent"], height=40)
    header.pack(fill=tk.X)
    header.pack_propagate(False)
    tk.Label(header, text="📋 推送历史记录", bg=C["accent"], fg="white",
             font=("Segoe UI", 12, "bold")).pack(side=tk.LEFT, padx=14, pady=8)

    # 筛选栏
    config = get_config()
    default_days = config.get("history_retention_days", 7)

    filter_frame = tk.Frame(root, bg=C["bg"])
    filter_frame.pack(fill=tk.X, padx=12, pady=(10, 0))

    tk.Label(filter_frame, text="显示最近", bg=C["bg"],
             font=("Segoe UI", 10)).pack(side=tk.LEFT)

    days_var = tk.StringVar(value=str(default_days))
    days_spin = tk.Spinbox(filter_frame, from_=1, to=90, width=4,
                           textvariable=days_var, font=("Segoe UI", 10))
    days_spin.pack(side=tk.LEFT, padx=4)

    tk.Label(filter_frame, text="天的记录", bg=C["bg"],
             font=("Segoe UI", 10)).pack(side=tk.LEFT)

    # 记录数统计
    count_label = tk.Label(filter_frame, text="", bg=C["bg"],
                           fg=C["muted"], font=("Segoe UI", 10))
    count_label.pack(side=tk.RIGHT, padx=12)

    # 主列表
    list_frame = tk.Frame(root, bg=C["card"])
    list_frame.pack(fill=tk.BOTH, expand=True, padx=12, pady=(8, 12))

    columns = ("time", "score", "title", "source", "feedback")
    tree = ttk.Treeview(list_frame, columns=columns, show="headings",
                        selectmode="browse", height=15)
    tree.heading("time", text="推送时间")
    tree.heading("score", text="匹配度")
    tree.heading("title", text="标题")
    tree.heading("source", text="来源")
    tree.heading("feedback", text="反馈")

    tree.column("time", width=130, anchor="center")
    tree.column("score", width=70, anchor="center")
    tree.column("title", width=320, anchor="w")
    tree.column("source", width=100, anchor="w")
    tree.column("feedback", width=60, anchor="center")

    scrollbar = ttk.Scrollbar(list_frame, orient=tk.VERTICAL, command=tree.yview)
    tree.configure(yscrollcommand=scrollbar.set)

    tree.pack(side=tk.LEFT, fill=tk.BOTH, expand=True)
    scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

    # 双击打开链接
    def on_double_click(event):
        selected = tree.selection()
        if not selected:
            return
        item = tree.item(selected[0], "values")
        # Find article by title (approximate)
        title = item[2]
        storage = get_storage()
        recent = storage.get_push_history_since(int(days_var.get()))
        for a in recent:
            if a.get("title", "") == title and a.get("url"):
                import webbrowser
                webbrowser.open(a["url"])
                break

    tree.bind("<Double-1>", on_double_click)

    def refresh():
        """刷新列表数据"""
        tree.delete(*tree.get_children())
        try:
            days = int(days_var.get())
        except ValueError:
            days = 7

        storage = get_storage()
        articles = storage.get_push_history_since(days)

        fb_emoji = {"like": "👍", "dislike": "👎", "snooze": "⏰"}

        for a in articles:
            push_time = a.get("push_time", "")
            if push_time:
                try:
                    push_time = datetime.fromisoformat(push_time).strftime("%m-%d %H:%M")
                except Exception:
                    pass

            score = a.get("score", 0)
            score_str = f"{score:.0%}"
            title = (a.get("title", "") or "")[:60]
            source = a.get("source", "")
            fb = a.get("last_feedback", "") or a.get("feedback", "")
            fb_str = fb_emoji.get(fb, "")

            tree.insert("", tk.END, values=(push_time, score_str, title, source, fb_str))

        count_label.config(text=f"共 {len(articles)} 条")

    # 刷新按钮
    tk.Button(filter_frame, text="🔄 刷新", command=refresh,
              bg=C["accent"], fg="white", relief="flat",
              font=("Segoe UI", 9)).pack(side=tk.LEFT, padx=(12, 0))

    # 关闭按钮
    tk.Button(filter_frame, text="✅ 关闭", command=root.destroy,
              bg=C["success"], fg="white", relief="flat",
              font=("Segoe UI", 9)).pack(side=tk.RIGHT)

    # 加载数据
    refresh()

    root.mainloop()
