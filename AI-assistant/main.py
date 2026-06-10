#!/usr/bin/env python3
"""
🤖 AI 自主信息助手 - 主入口

工作模式：
  - 默认：系统托盘模式（导航栏图标，左键爬取，右键菜单）
  - --once: 单次执行爬取后退出
  - --status: 查看状态
  - --feedback: 提交反馈

启动方式：
  python main.py              # 系统托盘模式（推荐）
  python main.py --once       # 只执行一次
  python main.py --status     # 查看当前状态
  python main.py --feedback like 42
  python main.py --install-startup   # 注册开机自启
"""

import argparse
import asyncio
import io
import json
import logging
import os
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional

# 确保脚本所在目录在 sys.path 中
sys.path.insert(0, str(Path(__file__).parent))

from config import get_config, reload_config, save_config
from crawler import crawl_all, Article
from filter import filter_articles, apply_push_limit, group_similar_articles
from storage import get_storage, Storage
from notifier import get_notifier, set_feedback_callback
from profile import get_profile, UserProfile

# ──────────────────────────────────────────
# 日志配置
# ──────────────────────────────────────────

LOG_FILE = Path(__file__).parent / "assistant.log"


def setup_logging(verbose: bool = False):
    """配置日志"""
    level = logging.DEBUG if verbose else logging.INFO

    # 解决 Windows GBK 终端无法显示 emoji 的问题
    if sys.stdout.encoding and sys.stdout.encoding.upper() != "UTF-8":
        sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding="utf-8")

    formatter = logging.Formatter(
        fmt="%(asctime)s [%(levelname)s] %(message)s",
        datefmt="%H:%M:%S",
    )

    # 文件日志（UTF-8）
    file_handler = logging.FileHandler(LOG_FILE, encoding="utf-8")
    file_handler.setFormatter(formatter)
    file_handler.setLevel(logging.DEBUG)  # 文件记录全部级别

    # 控制台日志
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(formatter)
    console_handler.setLevel(level)

    root_logger = logging.getLogger()
    root_logger.setLevel(logging.DEBUG)
    root_logger.addHandler(file_handler)
    root_logger.addHandler(console_handler)

    # 关闭第三方库的 DEBUG 日志
    logging.getLogger("aiohttp").setLevel(logging.WARNING)
    logging.getLogger("feedparser").setLevel(logging.WARNING)


logger = logging.getLogger(__name__)


# ──────────────────────────────────────────
# 核心工作流
# ──────────────────────────────────────────

async def run_once() -> int:
    """
    执行一次完整流程：爬取 → 筛选 → 分组 → 限流 → 弹窗推送

    Returns:
        推送的文章数量
    """
    # 清理过期记录
    _cleanup_if_needed()

    logger.info("=" * 50)
    logger.info("🚀 开始执行一轮信息采集...")
    logger.info("=" * 50)

    # 1. 爬取
    articles_raw = await crawl_all()
    if not articles_raw:
        logger.info("📭 本轮未获取到新内容")
        return 0

    article_dicts = [a.to_dict() for a in articles_raw]

    # 2. LLM 兴趣筛选（评分 + 摘要）
    interested = await filter_articles(article_dicts)
    if not interested:
        logger.info("📭 本轮没有感兴趣的内容")
        return 0

    # 3. 相似内容合并（同一主题只推一篇，附带多链接）
    grouped = group_similar_articles(interested)

    # 4. 动态限流（篇数越多 → 惩罚越大 → 自然截断）
    config = get_config()
    push_cfg = config.get("push_limit", {})
    if push_cfg.get("enabled", True):
        limited = apply_push_limit(
            grouped,
            penalty_step=push_cfg.get("penalty_step", 0.02),
            threshold=push_cfg.get("base_threshold",
                                   config.get("interest_threshold", 0.5)),
        )
    else:
        limited = grouped
        for a in limited:
            a["effective_score"] = a.get("score", 0)

    # 5. 存储所有感兴趣的文章到数据库
    storage = get_storage()
    new_ids = storage.save_articles(interested)
    if not new_ids:
        logger.info("📭 感兴趣的文章都已推送过")
        return 0

    # 6. 从数据库取出，与限流结果合并（获取 id、匹配 grouped_articles）
    to_push_candidates = storage.get_unpushed_articles(limit=50)
    limited_urls = {a["url"] for a in limited}
    limited_lookup = {a["url"]: a for a in limited}

    to_push = []
    for a in to_push_candidates:
        url = a.get("url", "")
        if url in limited_urls:
            src = limited_lookup[url]
            a["effective_score"] = src.get("effective_score", a.get("score", 0))
            a["grouped_articles"] = src.get("grouped_articles", [])
            to_push.append(a)

    # 按有效分排序
    to_push.sort(key=lambda a: a.get("effective_score", 0), reverse=True)

    if not to_push:
        logger.info("📭 限流后没有需要推送的内容")
        return 0

    # 7. 弹窗推送（Tkinter 右侧大弹窗）
    notifier = get_notifier()
    notifier.show_articles(to_push)

    # 8. 标记已推送（弹窗已显示就算推送完成）
    for article in to_push:
        storage.mark_pushed(article["id"])

    # 9. 展示画像统计
    profile = get_profile()
    logger.info(f"\n{profile.get_stats_summary()}")

    logger.info(f"✅ 本轮完成：推送了 {len(to_push)} 篇文章")
    return len(to_push)


def _cleanup_if_needed():
    """检查并清理过期记录（每天最多执行一次）"""
    storage = get_storage()
    last_cleanup = storage.get_state("last_cleanup", "")
    today = datetime.now().strftime("%Y-%m-%d")
    if last_cleanup != today:
        config = get_config()
        retention = config.get("history_retention_days", 7)
        storage.cleanup_old_records(retention)
        storage.set_state("last_cleanup", today)


# ──────────────────────────────────────────
# 反馈处理
# ──────────────────────────────────────────

def handle_feedback(feedback_type: str, article_id: int):
    """处理命令行反馈"""
    if feedback_type not in ("like", "dislike", "snooze"):
        print(f"❌ 无效的反馈类型: {feedback_type}（可选: like/dislike/snooze）")
        return

    storage = get_storage()
    conn = storage._get_conn()
    try:
        cursor = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,))
        article = cursor.fetchone()
    finally:
        conn.close()

    if not article:
        print(f"❌ 未找到文章 ID: {article_id}")
        return

    article_dict = dict(article)
    article_dict["keywords"] = (
        json.loads(article_dict.get("judge_keywords", "[]"))
        if isinstance(article_dict.get("judge_keywords"), str)
        else article_dict.get("judge_keywords", [])
    )

    storage.save_feedback(article_id, feedback_type)

    profile = get_profile()
    profile.apply_feedback(article_dict, feedback_type)

    emoji = {"like": "👍", "dislike": "👎", "snooze": "⏰"}
    print(f"{emoji.get(feedback_type, '❓')} 已记录反馈: {feedback_type}")
    print(f"   文章: {article_dict['title'][:60]}...")
    print(profile.get_stats_summary())


def handle_popup_feedback(article_id: int, feedback_type: str):
    """处理弹窗中的反馈（Tkinter 线程调用）"""
    if feedback_type not in ("like", "dislike", "snooze"):
        return
    try:
        storage = get_storage()
        conn = storage._get_conn()
        try:
            cursor = conn.execute("SELECT * FROM articles WHERE id = ?", (article_id,))
            article = cursor.fetchone()
        finally:
            conn.close()

        if not article:
            logger.warning(f"弹窗反馈: 未找到文章 #{article_id}")
            return

        article_dict = dict(article)
        article_dict["keywords"] = (
            json.loads(article_dict.get("judge_keywords", "[]"))
            if isinstance(article_dict.get("judge_keywords"), str)
            else article_dict.get("judge_keywords", [])
        )

        storage.save_feedback(article_id, feedback_type)
        profile = get_profile()
        profile.apply_feedback(article_dict, feedback_type)
        logger.info(f"📬 弹窗反馈: {feedback_type} (文章 #{article_id})")
    except Exception as e:
        logger.error(f"弹窗反馈处理失败: {e}")


# ──────────────────────────────────────────
# 状态查询
# ──────────────────────────────────────────

def show_status():
    """显示当前系统状态"""
    config = get_config()
    storage = get_storage()
    profile = get_profile()

    last_crawl = storage.get_state("last_crawl_time", "从未爬取")
    if last_crawl != "从未爬取":
        try:
            dt = datetime.fromisoformat(last_crawl)
            last_crawl = dt.strftime("%Y-%m-%d %H:%M:%S")
        except Exception:
            pass

    print("\n" + "=" * 60)
    print("  AI 信息助手 - 状态报告")
    print("=" * 60)

    print(f"\n 上次爬取: {last_crawl}")
    print(f"  数据源数: {len(config.get('sources', []))}")
    print(f"  兴趣阈值: {config.get('interest_threshold', 0.5)}")
    print(f"  动态限流: {config.get('push_limit', {}).get('penalty_step', 0.02)}/步")
    print(f"  记录保留: {config.get('history_retention_days', 7)} 天")

    stats = storage.get_stats()
    print(f"\n  累计文章: {stats.get('total_articles', 0)} 篇")
    print(f"  已推送: {stats.get('total_pushed', 0)} 篇")
    print(f"  待推送: {stats.get('pending_push', 0)} 篇")
    if stats.get("feedback"):
        fb = stats["feedback"]
        print(f"  反馈: likes={fb.get('like', 0)}, dislikes={fb.get('dislike', 0)}, snooze={fb.get('snooze', 0)}")

    print(f"\n  兴趣关键词: {len(profile.keywords)} 个")
    top5 = sorted(profile.keywords.items(), key=lambda x: -x[1])[:5]
    if top5:
        print(f"  热点: {' | '.join(f'{kw}({w:.1f})' for kw, w in top5)}")

    print(f"\n  推送准确率: {profile.data['stats']['accuracy'] * 100:.1f}%")

    print(f"\n  最近推送:")
    recent = storage.get_recent_pushed(5)
    for a in recent:
        fb_emoji = {"like": "👍", "dislike": "👎", "snooze": "⏰", "": "⏳"}
        emoji = fb_emoji.get(a.get("feedback", ""), "")
        print(f"    {emoji} [{a.get('score', 0):.0%}] {a.get('title', '')[:55]}")

    print("\n" + "=" * 60)


# ──────────────────────────────────────────
# 开机自启管理
# ──────────────────────────────────────────

def install_startup():
    """注册开机自启（Windows 注册表）"""
    import winreg
    script_path = Path(__file__).resolve()
    python_exe = sys.executable

    vbs_content = f'''CreateObject("WScript.Shell").Run "{python_exe} \\"{script_path}\\"", 0, False\r\n'''
    vbs_path = script_path.parent / "start_assistant.vbs"
    vbs_path.write_text(vbs_content, encoding="utf-8")

    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE,
        )
        winreg.SetValueEx(key, "AIAssistant", 0, winreg.REG_SZ, str(vbs_path))
        winreg.CloseKey(key)
        print(f"✅ 开机自启已注册！下次开机将自动运行")
    except Exception as e:
        print(f"❌ 注册失败: {e}")


def uninstall_startup():
    """移除开机自启"""
    import winreg
    try:
        key = winreg.OpenKey(
            winreg.HKEY_CURRENT_USER,
            r"Software\Microsoft\Windows\CurrentVersion\Run",
            0, winreg.KEY_SET_VALUE,
        )
        winreg.DeleteValue(key, "AIAssistant")
        winreg.CloseKey(key)
        print("✅ 已移除开机自启")
    except FileNotFoundError:
        print("ℹ️ 未注册开机自启")
    except Exception as e:
        print(f"❌ 移除失败: {e}")


# ──────────────────────────────────────────
# 系统托盘模式（默认启动方式）
# ──────────────────────────────────────────

async def run_tray_mode():
    """
    系统托盘模式：
      - 启动导航栏图标（右键菜单）
      - 左键单击 → 立即爬取
      - 右键菜单 → 兴趣词 / 推送记录 / 开机自启 / 退出
      - 等待用户操作，后台不做自动爬取
    """
    from tray import TrayManager, is_crawl_requested, acknowledge_crawl, is_exit_requested
    from dialogs import show_keywords_dialog, show_history_dialog

    # 注册弹窗反馈回调
    set_feedback_callback(handle_popup_feedback)

    # 启动系统托盘
    tray = TrayManager(
        on_keywords=show_keywords_dialog,
        on_history=show_history_dialog,
    )
    tray.start()

    # 首次启动检查：从未爬取过 → 自动爬一次
    storage = get_storage()
    last_crawl = storage.get_state("last_crawl_time", "")
    if not last_crawl:
        logger.info("🆕 首次启动，自动执行首次爬取...")
        await run_once()

    # 记录本次启动时间
    storage.set_state("last_crawl_time", datetime.now().isoformat())

    logger.info("🔶 系统就绪 — 点击导航栏图标爬取新内容")
    logger.info("   右击图标 → 设置兴趣词 / 查看推送记录")

    # 主循环：等待用户操作
    while not is_exit_requested():
        if is_crawl_requested():
            acknowledge_crawl()
            await run_once()
            # 更新最后爬取时间
            storage.set_state("last_crawl_time", datetime.now().isoformat())

        await asyncio.sleep(0.5)

    logger.info("👋 正在退出...")


# ──────────────────────────────────────────
# 主入口
# ──────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="AI 信息助手 - 系统托盘模式，左键爬取，右键菜单",
    )
    parser.add_argument("--once", "-1", action="store_true",
                        help="只执行一次（调试用）")
    parser.add_argument("--status", "-s", action="store_true",
                        help="查看当前状态")
    parser.add_argument("--feedback", "-f", nargs=2,
                        metavar=("TYPE", "ARTICLE_ID"),
                        help="提交反馈: like/dislike/snooze <article_id>")
    parser.add_argument("--install-startup", action="store_true",
                        help="注册开机自启")
    parser.add_argument("--uninstall-startup", action="store_true",
                        help="移除开机自启")
    parser.add_argument("--verbose", "-v", action="store_true",
                        help="详细日志")

    args = parser.parse_args()

    # 配置日志
    setup_logging(args.verbose)

    logger.info("AI 信息助手 v2.1 启动")
    logger.info(f"   模型: {get_config().get('model', 'qwen2.5:7b')}")
    logger.info(f"   Ollama: {get_config().get('ollama_url', 'http://localhost:11434')}")

    try:
        if args.status:
            show_status()
            return

        if args.feedback:
            fb_type, aid_str = args.feedback
            try:
                aid = int(aid_str)
            except ValueError:
                print(f"article_id 必须是数字，得到: {aid_str}")
                return
            handle_feedback(fb_type, aid)
            return

        if args.install_startup:
            install_startup()
            return

        if args.uninstall_startup:
            uninstall_startup()
            return

        if args.once:
            set_feedback_callback(handle_popup_feedback)
            asyncio.run(run_once())
            return

        # 默认：系统托盘模式
        asyncio.run(run_tray_mode())

    except KeyboardInterrupt:
        logger.info("\n用户中断，正在退出...")


if __name__ == "__main__":
    main()
