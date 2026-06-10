"""
自进化用户画像模块

核心机制：
1. 用户对推送内容点👍（like）→ 命中关键词权重+，并从中提取新关键词
2. 用户点👎（dislike）→ 命中关键词权重-，避免类似内容
3. 用户点稍后（snooze）→ 小幅降权
4. 长时间无反馈的关键词 → 渐冻（decay）
5. auto_discover 开启时，从 liked 文章中自动提取新关键词

这样模型参数不动，但每次给 LLM 的上下文越来越准，实现"系统级自进化"。
"""

import json
import re
from pathlib import Path
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Set

PROFILE_FILE = Path(__file__).parent / "profile.json"

# 进化参数
LIKE_BOOST = 0.15          # 点赞后关键词权重增加值
DISLIKE_PENALTY = 0.20     # 点踩后关键词权重减少值
SNOOZE_PENALTY = 0.05      # 稍后看的小幅减少
DECAY_RATE = 0.02          # 每月衰减
NEW_KEYWORD_INITIAL = 0.4  # 新发现关键词的初始权重
MAX_KEYWORD_WEIGHT = 2.0   # 关键词权重上限
MIN_KEYWORD_WEIGHT = 0.0   # 关键词权重下限（低于此值自动移除）


class UserProfile:
    """用户画像 - 自进化核心"""

    def __init__(self):
        self.profile_file = PROFILE_FILE
        self.data = self._load()
        self._ensure_structure()
        self._seed_from_config()

    # ──────────────────────────────────────────
    # 数据加载/保存
    # ──────────────────────────────────────────

    def _load(self) -> dict:
        if self.profile_file.exists():
            try:
                return json.loads(self.profile_file.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                pass  # 文件损坏，重建
        return self._default_profile()

    def _default_profile(self) -> dict:
        return {
            "version": 2,
            "keywords": {},
            "keyword_history": [],        # 记录关键词的增删改历史
            "feedback_log": [],           # 反馈历史
            "stats": {
                "total_pushed": 0,
                "total_liked": 0,
                "total_disliked": 0,
                "accuracy": 0.0,          # liked / pushed
            },
            "last_decay": datetime.now().isoformat(),
            "created_at": datetime.now().isoformat(),
        }

    def _seed_from_config(self):
        """
        首次创建时，从 config.json 的 interests.keywords 加载初始兴趣关键词
        只填充一次：profile.json 中原本没有关键词时才做
        """
        if self.keywords:
            return  # 已有关键词，不覆盖
        try:
            from config import get_config
            config = get_config()
            init_keywords = config.get("interests", {}).get("keywords", {})
            if init_keywords:
                self.data["keywords"] = dict(init_keywords)
                self.data["keyword_history"].append({
                    "action": "seed_from_config",
                    "count": len(init_keywords),
                    "time": datetime.now().isoformat(),
                })
        except Exception:
            pass  # 配置加载失败就算了，后面慢慢积累

    def _ensure_structure(self):
        """确保数据结构完整（兼容升级）"""
        defaults = self._default_profile()
        for key, value in defaults.items():
            if key not in self.data:
                self.data[key] = value
        for key in ["total_pushed", "total_liked", "total_disliked", "accuracy"]:
            if key not in self.data.get("stats", {}):
                self.data.setdefault("stats", {})[key] = 0
        if "last_decay" not in self.data:
            self.data["last_decay"] = datetime.now().isoformat()

    def save(self):
        """保存画像到文件"""
        self.data["last_updated"] = datetime.now().isoformat()
        self.profile_file.write_text(
            json.dumps(self.data, ensure_ascii=False, indent=2),
            encoding="utf-8"
        )

    # ──────────────────────────────────────────
    # 关键词管理
    # ──────────────────────────────────────────

    @property
    def keywords(self) -> Dict[str, float]:
        return self.data["keywords"]

    def get_keywords_text(self) -> str:
        """
        将关键词列表格式化为 LLM 友好的文本
        输出: "大语言模型(权重1.0), LLM(权重1.0), AI Agent(权重0.9)..."
        """
        if not self.keywords:
            return "暂无兴趣关键词"
        sorted_kw = sorted(self.keywords.items(), key=lambda x: -x[1])
        return ", ".join(f"{kw}(权重{w:.1f})" for kw, w in sorted_kw)

    def get_high_interest_keywords(self, min_weight: float = 0.5) -> List[str]:
        """获取高兴趣关键词（用于精确匹配）"""
        return [kw for kw, w in self.keywords.items() if w >= min_weight]

    def add_keyword(self, keyword: str, weight: Optional[float] = None):
        """新增关键词"""
        keyword = keyword.strip()
        if not keyword or len(keyword) < 2:
            return
        if weight is None:
            weight = NEW_KEYWORD_INITIAL
        if keyword in self.keywords:
            return  # 已存在，不重复添加
        self.keywords[keyword] = weight
        self.data["keyword_history"].append({
            "action": "add",
            "keyword": keyword,
            "weight": weight,
            "time": datetime.now().isoformat(),
        })

    def remove_keyword(self, keyword: str):
        """移除关键词"""
        if keyword in self.keywords:
            del self.keywords[keyword]
            self.data["keyword_history"].append({
                "action": "remove",
                "keyword": keyword,
                "time": datetime.now().isoformat(),
            })

    # ──────────────────────────────────────────
    # 自进化核心逻辑
    # ──────────────────────────────────────────

    def apply_feedback(self, article: dict, feedback_type: str):
        """
        应用用户反馈 → 画像自进化

        Parameters:
            article: 文章信息 (title, summary, keywords 等)
            feedback_type: 'like' | 'dislike' | 'snooze'
        """
        title = article.get("title", "")
        summary = article.get("summary", "")
        article_keywords = article.get("keywords", [])
        source = article.get("source", "unknown")

        # 记录反馈
        self.data["feedback_log"].append({
            "type": feedback_type,
            "title": title,
            "source": source,
            "time": datetime.now().isoformat(),
        })

        # 更新统计
        stats = self.data["stats"]
        if feedback_type == "like":
            stats["total_liked"] += 1
            self._evolve_from_like(title, summary, article_keywords)
        elif feedback_type == "dislike":
            stats["total_disliked"] += 1
            self._evolve_from_dislike(title, summary, article_keywords)
        elif feedback_type == "snooze":
            self._evolve_from_snooze(title, summary, article_keywords)

        # 自动发现新关键词（仅 like 时）
        if feedback_type == "like" and self.data.get("auto_discover", True):
            self._auto_discover_keywords(title, summary)

        # 定期执行权重衰减
        self._apply_decay_if_needed()

        # 清理低权重关键词
        self._cleanup_low_weight()

        # 更新准确率
        stats["total_pushed"] = max(stats["total_pushed"], stats["total_liked"] + stats["total_disliked"])
        if stats["total_pushed"] > 0:
            stats["accuracy"] = round(stats["total_liked"] / stats["total_pushed"], 3)

        self.save()

    def _evolve_from_like(self, title: str, summary: str, article_keywords: List[str]):
        """
        用户点了喜欢 → 提升相关关键词权重
        """
        text = f"{title} {summary}".lower()
        for keyword in list(self.keywords.keys()):
            if keyword.lower() in text:
                self.keywords[keyword] = min(
                    self.keywords[keyword] + LIKE_BOOST,
                    MAX_KEYWORD_WEIGHT
                )
                self.data["keyword_history"].append({
                    "action": "boost",
                    "keyword": keyword,
                    "new_weight": self.keywords[keyword],
                    "time": datetime.now().isoformat(),
                })

    def _evolve_from_dislike(self, title: str, summary: str, article_keywords: List[str]):
        """
        用户点了不喜欢 → 降低相关关键词权重
        """
        text = f"{title} {summary}".lower()
        for keyword in list(self.keywords.keys()):
            if keyword.lower() in text:
                self.keywords[keyword] = max(
                    self.keywords[keyword] - DISLIKE_PENALTY,
                    MIN_KEYWORD_WEIGHT
                )
                self.data["keyword_history"].append({
                    "action": "penalty",
                    "keyword": keyword,
                    "new_weight": self.keywords[keyword],
                    "time": datetime.now().isoformat(),
                })

    def _evolve_from_snooze(self, title: str, summary: str, article_keywords: List[str]):
        """稍后看 → 小幅降权"""
        text = f"{title} {summary}".lower()
        for keyword in list(self.keywords.keys()):
            if keyword.lower() in text:
                self.keywords[keyword] = max(
                    self.keywords[keyword] - SNOOZE_PENALTY,
                    MIN_KEYWORD_WEIGHT
                )

    def _auto_discover_keywords(self, title: str, summary: str):
        """
        从用户喜欢的文章中自动发现新关键词
        提取文章中的 名词短语/技术术语 作为候选关键词
        """
        text = f"{title} {summary}"

        # 常见技术模式：大写字母组合、特定后缀
        patterns = [
            r'\b[A-Z][a-z]*(?:Net|Former|Model|Former|GPT|BERT|T5|LLaMA|LoRA|QLoRA)\b',
            r'\b[A-Z]{2,}(?:-[A-Z0-9]+)*\b',        # CNN, RNN, NLP
            r'\b[A-Z][a-z]+[A-Z][a-zA-Z]*\b',         # CamelCase: Transformer, StableDiffusion
            r'\b(?:推理|部署|压缩|量化|蒸馏|微调|对齐|增强|检索|生成|理解|分类|训练|优化)[\w]{0,8}\b',
        ]

        candidates: Set[str] = set()
        for pattern in patterns:
            matches = re.findall(pattern, text)
            for m in matches:
                m = m.strip()
                if len(m) >= 3 and m.lower() not in [k.lower() for k in self.keywords]:
                    candidates.add(m)

        # 排除通用词
        stop_words = {"This", "That", "What", "How", "Are", "Will", "Can", "For", "The", "And", "With", "From"}
        for candidate in candidates:
            if candidate not in stop_words and candidate.lower() not in [k.lower() for k in self.keywords]:
                self.add_keyword(candidate)

    def _apply_decay_if_needed(self):
        """每周执行一次权重衰减，避免关键词权重固化"""
        last_decay = datetime.fromisoformat(self.data["last_decay"])
        now = datetime.now()
        days_since = (now - last_decay).days
        if days_since < 7:
            return

        weeks = days_since // 7
        for keyword in list(self.keywords.keys()):
            self.keywords[keyword] = max(
                self.keywords[keyword] - DECAY_RATE * weeks,
                MIN_KEYWORD_WEIGHT
            )

        self.data["last_decay"] = now.isoformat()

    def _cleanup_low_weight(self):
        """移除权重过低的关键词"""
        to_remove = [kw for kw, w in self.keywords.items() if w <= MIN_KEYWORD_WEIGHT]
        for kw in to_remove:
            self.remove_keyword(kw)

    # ──────────────────────────────────────────
    # 反馈统计
    # ──────────────────────────────────────────

    def get_stats_summary(self) -> str:
        """获取画像统计摘要"""
        stats = self.data["stats"]
        total_kw = len(self.keywords)
        top_kw = sorted(self.keywords.items(), key=lambda x: -x[1])[:5]

        lines = [
            f"📊 用户画像统计",
            f"  兴趣关键词: {total_kw} 个",
            f"  已推送: {stats['total_pushed']} 次",
            f"  点赞: {stats['total_liked']} 次",
            f"  点踩: {stats['total_disliked']} 次",
            f"  推送准确率: {stats['accuracy'] * 100:.1f}%",
            f"  热点关键词: {', '.join(f'{kw}({w:.1f})' for kw, w in top_kw)}",
        ]
        return "\n".join(lines)

    def get_feedback_recent(self, n: int = 10) -> List[dict]:
        """获取最近 N 条反馈"""
        return self.data["feedback_log"][-n:]


# 全局单例
_profile_cache = None


def get_profile() -> UserProfile:
    global _profile_cache
    if _profile_cache is None:
        _profile_cache = UserProfile()
    return _profile_cache


def reset_profile():
    """重置画像（调试用）"""
    global _profile_cache
    _profile_cache = None
    if PROFILE_FILE.exists():
        PROFILE_FILE.unlink()
