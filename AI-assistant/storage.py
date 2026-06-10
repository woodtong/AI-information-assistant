"""
存储模块 - SQLite 持久化

存储内容：
- articles: 文章库（已推送/待推送）
- push_log: 推送历史
- feedback: 用户反馈记录
"""

import json
import logging
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional

logger = logging.getLogger(__name__)

DB_FILE = Path(__file__).parent / "data.db"

# SQL 建表语句
SCHEMA = """
CREATE TABLE IF NOT EXISTS articles (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    url         TEXT UNIQUE NOT NULL,
    title       TEXT NOT NULL,
    summary     TEXT DEFAULT '',
    source      TEXT DEFAULT '',
    score       REAL DEFAULT 0.0,
    judge_reason TEXT DEFAULT '',
    judge_keywords TEXT DEFAULT '[]',
    summary_generated TEXT DEFAULT '',
    published   TEXT DEFAULT '',
    fetched_at  TEXT DEFAULT (datetime('now', 'localtime')),
    pushed      INTEGER DEFAULT 0,
    push_time   TEXT,
    feedback    TEXT DEFAULT ''   -- 'like', 'dislike', 'snooze', ''
);

CREATE TABLE IF NOT EXISTS push_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id  INTEGER NOT NULL,
    pushed_at   TEXT DEFAULT (datetime('now', 'localtime')),
    method      TEXT DEFAULT 'popup',
    FOREIGN KEY (article_id) REFERENCES articles(id)
);

CREATE TABLE IF NOT EXISTS feedback_log (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id  INTEGER NOT NULL,
    feedback    TEXT NOT NULL,       -- 'like', 'dislike', 'snooze'
    created_at  TEXT DEFAULT (datetime('now', 'localtime')),
    FOREIGN KEY (article_id) REFERENCES articles(id)
);

CREATE TABLE IF NOT EXISTS app_state (
    key         TEXT PRIMARY KEY,
    value       TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_articles_url ON articles(url);
CREATE INDEX IF NOT EXISTS idx_articles_pushed ON articles(pushed);
CREATE INDEX IF NOT EXISTS idx_articles_score ON articles(score DESC);
CREATE INDEX IF NOT EXISTS idx_push_log_time ON push_log(pushed_at);
"""


class Storage:
    """数据库存储管理"""

    def __init__(self, db_path: Optional[Path] = None):
        self.db_path = db_path or DB_FILE
        self._init_db()

    def _init_db(self):
        """初始化数据库表结构"""
        conn = sqlite3.connect(str(self.db_path))
        try:
            conn.executescript(SCHEMA)
            conn.commit()
            logger.info(f"📦 数据库就绪: {self.db_path}")
        except sqlite3.Error as e:
            logger.error(f"数据库初始化失败: {e}")
            raise
        finally:
            conn.close()

    def _get_conn(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.db_path))
        conn.row_factory = sqlite3.Row
        return conn

    # ──────────────────────────────────────────
    # 文章操作
    # ──────────────────────────────────────────

    def article_exists(self, url: str) -> bool:
        """检查文章是否已存在"""
        conn = self._get_conn()
        try:
            cursor = conn.execute("SELECT 1 FROM articles WHERE url = ?", (url,))
            return cursor.fetchone() is not None
        finally:
            conn.close()

    def save_article(self, article: dict) -> Optional[int]:
        """
        保存文章，返回 article_id，已存在则返回 None
        """
        if self.article_exists(article.get("url", "")):
            return None

        conn = self._get_conn()
        try:
            cursor = conn.execute("""
                INSERT INTO articles
                    (url, title, summary, source, score, judge_reason,
                     judge_keywords, summary_generated, published)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (
                article.get("url", ""),
                article.get("title", ""),
                article.get("summary", ""),
                article.get("source", ""),
                article.get("score", 0.0),
                article.get("judge_reason", ""),
                json.dumps(article.get("judge_keywords", []), ensure_ascii=False),
                article.get("summary_generated", ""),
                article.get("published", ""),
            ))
            conn.commit()
            article_id = cursor.lastrowid
            logger.debug(f"💾 保存文章 [{article.get('title', '')[:40]}...] (id={article_id})")
            return article_id
        except sqlite3.Error as e:
            logger.error(f"保存文章失败: {e}")
            return None
        finally:
            conn.close()

    def save_articles(self, articles: List[dict]) -> List[int]:
        """
        批量保存新文章，返回新插入的 id 列表
        """
        new_ids = []
        for article in articles:
            article_id = self.save_article(article)
            if article_id is not None:
                new_ids.append(article_id)
        logger.info(f"💾 保存了 {len(new_ids)} 篇新文章（{len(articles) - len(new_ids)} 篇已存在跳过）")
        return new_ids

    def get_unpushed_articles(self, limit: int = 10) -> List[dict]:
        """获取未推送的高分文章"""
        conn = self._get_conn()
        try:
            cursor = conn.execute("""
                SELECT * FROM articles
                WHERE pushed = 0 AND score >= 0.3
                ORDER BY score DESC, fetched_at DESC
                LIMIT ?
            """, (limit,))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def mark_pushed(self, article_id: int):
        """标记文章已推送"""
        conn = self._get_conn()
        try:
            conn.execute("""
                UPDATE articles
                SET pushed = 1, push_time = datetime('now', 'localtime')
                WHERE id = ?
            """, (article_id,))
            conn.execute("""
                INSERT INTO push_log (article_id) VALUES (?)
            """, (article_id,))
            conn.commit()
        except sqlite3.Error as e:
            logger.error(f"标记推送失败: {e}")
        finally:
            conn.close()

    # ──────────────────────────────────────────
    # 反馈操作
    # ──────────────────────────────────────────

    def save_feedback(self, article_id: int, feedback: str):
        """
        保存用户反馈
        feedback: 'like' | 'dislike' | 'snooze'
        """
        conn = self._get_conn()
        try:
            conn.execute("""
                UPDATE articles SET feedback = ? WHERE id = ?
            """, (feedback, article_id))
            conn.execute("""
                INSERT INTO feedback_log (article_id, feedback) VALUES (?, ?)
            """, (article_id, feedback))
            conn.commit()
        except sqlite3.Error as e:
            logger.error(f"保存反馈失败: {e}")
        finally:
            conn.close()

    # ──────────────────────────────────────────
    # 统计查询
    # ──────────────────────────────────────────

    def get_stats(self) -> dict:
        """获取存储统计"""
        conn = self._get_conn()
        try:
            stats = {}
            cursor = conn.execute("SELECT COUNT(*) FROM articles")
            stats["total_articles"] = cursor.fetchone()[0]

            cursor = conn.execute("SELECT COUNT(*) FROM articles WHERE pushed = 1")
            stats["total_pushed"] = cursor.fetchone()[0]

            cursor = conn.execute("""
                SELECT feedback, COUNT(*) FROM articles
                WHERE feedback != '' GROUP BY feedback
            """)
            stats["feedback"] = {row[0]: row[1] for row in cursor.fetchall()}

            cursor = conn.execute("""
                SELECT COUNT(*) FROM articles
                WHERE pushed = 0 AND score >= 0.5
            """)
            stats["pending_push"] = cursor.fetchone()[0]

            return stats
        finally:
            conn.close()

    def get_recent_pushed(self, limit: int = 20) -> List[dict]:
        """获取最近推送的文章"""
        conn = self._get_conn()
        try:
            cursor = conn.execute("""
                SELECT * FROM articles
                WHERE pushed = 1
                ORDER BY push_time DESC
                LIMIT ?
            """, (limit,))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def get_push_history_since(self, days: int = 7) -> List[dict]:
        """
        获取指定天数内的推送历史

        Args:
            days: 回溯天数（默认 7 天）

        Returns:
            文章列表（含 feedback 状态）
        """
        conn = self._get_conn()
        try:
            cursor = conn.execute("""
                SELECT a.*, f.feedback as last_feedback
                FROM articles a
                LEFT JOIN (
                    SELECT article_id, feedback, MAX(created_at) as max_t
                    FROM feedback_log GROUP BY article_id
                ) f ON a.id = f.article_id
                WHERE a.pushed = 1
                  AND a.push_time >= datetime('now', 'localtime', ?)
                ORDER BY a.push_time DESC
            """, (f'-{days} days',))
            return [dict(row) for row in cursor.fetchall()]
        finally:
            conn.close()

    def cleanup_old_records(self, days: int = 7):
        """
        清理超过指定天数的推送记录

        只清理 push_log 和 feedback_log（保留 articles 数据）
        """
        conn = self._get_conn()
        try:
            # 清理推送日志
            deleted_pushes = conn.execute("""
                DELETE FROM push_log
                WHERE pushed_at < datetime('now', 'localtime', ?)
            """, (f'-{days} days',)).rowcount

            # 清理反馈日志
            deleted_feedback = conn.execute("""
                DELETE FROM feedback_log
                WHERE created_at < datetime('now', 'localtime', ?)
            """, (f'-{days} days',)).rowcount

            conn.commit()
            if deleted_pushes or deleted_feedback:
                logger.info(f"🧹 清理了 {deleted_pushes} 条推送记录 + {deleted_feedback} 条反馈记录（>{days}天）")
        except Exception as e:
            logger.error(f"清理历史记录失败: {e}")
        finally:
            conn.close()

    # ──────────────────────────────────────────
    # 运行时状态（key-value 持久化）
    # ──────────────────────────────────────────

    def get_state(self, key: str, default: str = "") -> str:
        """获取运行时状态"""
        conn = self._get_conn()
        try:
            cursor = conn.execute("SELECT value FROM app_state WHERE key = ?", (key,))
            row = cursor.fetchone()
            return row[0] if row else default
        finally:
            conn.close()

    def set_state(self, key: str, value: str):
        """设置运行时状态"""
        conn = self._get_conn()
        try:
            conn.execute("""
                INSERT INTO app_state (key, value) VALUES (?, ?)
                ON CONFLICT(key) DO UPDATE SET value = excluded.value
            """, (key, value))
            conn.commit()
        except Exception as e:
            logger.error(f"保存状态失败 ({key}): {e}")
        finally:
            conn.close()


# 全局单例
_storage_cache = None


def get_storage() -> Storage:
    global _storage_cache
    if _storage_cache is None:
        _storage_cache = Storage()
    return _storage_cache
