"""
兴趣筛选模块 - 对接 Ollama API (qwen2.5:7b)

核心功能：
1. 判断文章是否与用户兴趣匹配 → 目标分数 0.0~1.0
2. 生成简短摘要（2-3 句中文）
3. 提取文章关键词

每次请求都携带最新的用户画像，实现"上下文级自进化"。
"""

import asyncio
import json
import logging
import re
from typing import Dict, List, Optional, Tuple

import aiohttp

from config import get_config
from profile import get_profile

logger = logging.getLogger(__name__)

# Ollama 默认连接参数
OLLAMA_TIMEOUT = 60  # 单次请求超时（秒）


async def call_ollama(
    prompt: str,
    system_prompt: str = "",
    model: Optional[str] = None,
    ollama_url: Optional[str] = None,
) -> Optional[str]:
    """
    调用 Ollama API 生成文本

    Args:
        prompt: 用户提示
        system_prompt: 系统提示（角色设定）
        model: 模型名，默认用 config.json 中的配置
        ollama_url: Ollama API 地址，默认 http://localhost:11434

    Returns:
        模型返回文本，失败返回 None
    """
    config = get_config()
    model = model or config.get("model", "qwen2.5:7b")
    ollama_url = ollama_url or config.get("ollama_url", "http://localhost:11434")

    # 构建请求体
    payload = {
        "model": model,
        "prompt": prompt,
        "stream": False,
        "options": {
            "temperature": 0.3,       # 低温度让判断更稳定
            "num_predict": 512,        # 最大生成长度
        }
    }

    if system_prompt:
        payload["system"] = system_prompt

    url = f"{ollama_url.rstrip('/')}/api/generate"

    try:
        async with aiohttp.ClientSession() as session:
            async with session.post(
                url,
                json=payload,
                timeout=OLLAMA_TIMEOUT,
            ) as resp:
                if resp.status != 200:
                    error_text = await resp.text()
                    logger.error(f"Ollama API 错误 [{resp.status}]: {error_text}")
                    return None
                result = await resp.json()
                return result.get("response", "").strip()
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.error(f"Ollama 请求失败: {e}")
        return None


# ──────────────────────────────────────────
# 兴趣判断 Prompt
# ──────────────────────────────────────────

def build_judge_prompt(
    article: dict,
    keywords_text: str,
) -> Tuple[str, str]:
    """
    构建兴趣判断的双层 prompt

    Returns:
        (system_prompt, user_prompt)
    """
    system_prompt = """你是一个技术内容筛选助手。你的任务是判断一篇技术文章是否符合用户的兴趣。

判断标准：
1. 如果文章主题与用户的兴趣关键词高度相关，给出高分（0.7-1.0）
2. 如果部分相关，给出中等分（0.4-0.7）
3. 如果不太相关，给出低分（0.0-0.4）
4. 如果包含用户不感兴趣的关键词，直接给 0.0

输出格式（严格按以下 JSON 格式，不要多余内容）：
{"score": 0.0~1.0, "reason": "简短的理由（一句话中文）", "keywords": ["关键词1", "关键词2"]}"""

    user_prompt = f"""【用户兴趣画像】
{keywords_text}

【文章信息】
标题: {article.get('title', '')}
摘要: {article.get('summary', '')[:300]}

请判断这篇文章是否符合用户的兴趣，输出 JSON。"""

    return system_prompt, user_prompt


def parse_judge_result(response: str) -> Dict:
    """
    解析 LLM 返回的 JSON 结果
    兼容模型可能输出多余文本的情况
    """
    # 尝试从文本中提取 JSON
    json_match = re.search(r'\{[^{}]*\}', response, re.DOTALL)
    if json_match:
        try:
            result = json.loads(json_match.group())
            return {
                "score": float(result.get("score", 0.0)),
                "reason": str(result.get("reason", "")),
                "keywords": result.get("keywords", []),
            }
        except (json.JSONDecodeError, ValueError, TypeError):
            pass

    # 备用：解析失败，返回默认
    logger.warning(f"无法解析 LLM 返回: {response[:100]}")
    return {"score": 0.0, "reason": "解析失败", "keywords": []}


async def judge_article(article: dict) -> Dict:
    """
    判断单篇文章是否匹配用户兴趣

    Returns:
        {"score": float, "reason": str, "keywords": list}
    """
    profile = get_profile()
    keywords_text = profile.get_keywords_text()
    exclude_words = get_config().get("interests", {}).get("exclude_words", [])

    system_prompt, user_prompt = build_judge_prompt(article, keywords_text)

    # 第一轮：兴趣判断
    response = await call_ollama(user_prompt, system_prompt)
    if not response:
        return {"score": 0.5, "reason": "模型调用失败", "keywords": []}

    result = parse_judge_result(response)

    # 排除关键词检查
    title_summary = f"{article.get('title', '')} {article.get('summary', '')}".lower()
    for exclude_word in exclude_words:
        if exclude_word.lower() in title_summary:
            result["score"] = 0.0
            result["reason"] = f"包含排除关键词: {exclude_word}"
            break

    return result


# ──────────────────────────────────────────
# 摘要生成
# ──────────────────────────────────────────

async def generate_summary(article: dict) -> str:
    """
    为文章生成简短中文摘要（2-3 句）
    """
    prompt = f"""请用 2-3 句中文简洁总结以下技术文章的核心内容。

标题: {article.get('title', '')}
摘要: {article.get('summary', '')[:500]}

总结（2-3 句中文）:"""

    response = await call_ollama(prompt)
    if not response:
        # 备用：直接截取原文摘要
        raw = article.get("summary", "")
        return raw[:150] + "..." if len(raw) > 150 else raw

    return response.strip()


# ──────────────────────────────────────────
# 批量处理
# ──────────────────────────────────────────

async def filter_articles(articles: List[dict]) -> List[dict]:
    """
    批量筛选文章：判断兴趣 + 生成摘要

    Args:
        articles: 文章字典列表

    Returns:
        筛选后的文章列表（每篇增加了 score, reason, summary 字段）
    """
    if not articles:
        return []

    threshold = get_config().get("interest_threshold", 0.5)
    logger.info(f"🔍 正在评估 {len(articles)} 篇文章的兴趣匹配度（阈值: {threshold}）...")

    # 并发评估所有文章
    tasks = [judge_article(article) for article in articles]
    judge_results = await asyncio.gather(*tasks)

    # 合并结果
    enriched = []
    for article, judge in zip(articles, judge_results):
        article["score"] = judge["score"]
        article["judge_reason"] = judge["reason"]
        article["judge_keywords"] = judge["keywords"]
        enriched.append(article)

    # 按分数排序
    enriched.sort(key=lambda a: a.get("score", 0), reverse=True)

    # 筛选出感兴趣的文章 & 生成摘要
    interested = [a for a in enriched if a.get("score", 0) >= threshold]

    if interested:
        logger.info(f"✅ 发现 {len(interested)} 篇感兴趣的文章，正在生成摘要...")
        summary_tasks = [generate_summary(article) for article in interested]
        summaries = await asyncio.gather(*summary_tasks)
        for article, summary in zip(interested, summaries):
            article["summary_generated"] = summary
    else:
        logger.info(f"📭 本轮没有发现感兴趣的文章（最高分: {enriched[0].get('score', 0):.2f} 如有文章）")

    return interested


# ──────────────────────────────────────────
# 便捷测试
# ──────────────────────────────────────────

# ──────────────────────────────────────────
# 动态限流：篇数越多，门槛越高
# ──────────────────────────────────────────


def apply_push_limit(articles: List[dict],
                     penalty_step: float = 0.02,
                     threshold: float = 0.50) -> List[dict]:
    """
    动态限流 —— 随着推送篇数增加，每篇文章的有效分逐渐降低。

    机制：
      有效分 = 原始分 - penalty_step * 排序位置

    当有效分跌至 threshold 以下时停止，自然实现"避免过度推送"。
    篇数越多，最后一个被推送的文章分越低，直到无人达标。

    Args:
        articles: 已评分文章列表（需有 "score" 字段）
        penalty_step: 每多一篇的惩罚步长（线性）
        threshold: 有效分低于此值则不再推送

    Returns:
        通过限流的文章列表（每篇增加了 "effective_score" 字段）
    """
    if not articles:
        return []

    sorted_articles = sorted(articles, key=lambda a: a.get("score", 0), reverse=True)

    passed = []
    for i, article in enumerate(sorted_articles):
        effective = max(0.0, article.get("score", 0) - penalty_step * i)
        article["effective_score"] = round(effective, 4)

        if effective >= threshold:
            passed.append(article)
        else:
            remaining = len(sorted_articles) - i
            logger.info(
                f"📊 动态限流: 第 {i + 1}/{len(sorted_articles)} 篇有效分 "
                f"{effective:.2f} < {threshold}，截断 {remaining} 篇"
            )
            break

    logger.info(
        f"📊 动态限流: {len(sorted_articles)} 篇 → 推送 {len(passed)} 篇 "
        f"(惩罚步长={penalty_step}, 阈值={threshold})"
    )
    return passed


# ──────────────────────────────────────────
# 相似内容合并（Grouping）
# ──────────────────────────────────────────


def _jaccard(a: set, b: set) -> float:
    """Jaccard 相似度"""
    if not a or not b:
        return 0.0
    return len(a & b) / len(a | b)


def group_similar_articles(articles: List[dict],
                           keyword_threshold: float = 0.25,
                           title_threshold: float = 0.45) -> List[dict]:
    """
    合并相似文章 —— 基于 LLM 判定的关键词重叠 + 标题词重叠。

    输出列表中的每篇"主文章"会携带 grouped_articles 字段，
    内含同类文章列表，用于弹窗中展示多个 URL 和发布时间。

    Args:
        articles: 文章列表（需有 judge_keywords 和 title）
        keyword_threshold: Jaccard 关键词相似度阈值
        title_threshold: 标题词重叠比例阈值（关键词不够时用）

    Returns:
        合并后的文章列表（主文章为首篇，另附 grouped_articles）
    """
    if not articles:
        return []
    if len(articles) == 1:
        articles[0]["grouped_articles"] = []
        return articles

    groups = []
    assigned: set = set()

    for i, a in enumerate(articles):
        if i in assigned:
            continue

        members = [a]
        assigned.add(i)
        a_kws = set(a.get("judge_keywords", []) or [])
        a_words = set(a.get("title", "").lower().split())

        for j, b in enumerate(articles):
            if j in assigned:
                continue
            b_kws = set(b.get("judge_keywords", []) or [])
            b_words = set(b.get("title", "").lower().split())

            # 关键词重叠
            if _jaccard(a_kws, b_kws) >= keyword_threshold:
                members.append(b)
                assigned.add(j)
                continue

            # 标题词重叠（备选）
            if _jaccard(a_words, b_words) >= title_threshold:
                members.append(b)
                assigned.add(j)

        # 组内按分数降序
        members.sort(key=lambda x: x.get("score", 0), reverse=True)

        # 主文章为首篇，附带 grouped_articles
        primary = members[0]
        primary["grouped_articles"] = members[1:]
        groups.append(primary)

    return groups


# ══════════════════════════════════════════════
# 便捷测试
# ══════════════════════════════════════════════

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    async def test():
        article = {
            "title": "LoRA: Low-Rank Adaptation of Large Language Models",
            "summary": "We propose Low-Rank Adaptation (LoRA) which freezes the pre-trained model weights and injects trainable rank decomposition matrices into each layer of the Transformer architecture, greatly reducing the number of trainable parameters for downstream tasks.",
            "source": "arXiv/cs.AI",
        }
        result = await judge_article(article)
        print(f"判断结果: {result}")

        if result.get("score", 0) >= 0.5:
            summary = await generate_summary(article)
            print(f"生成摘要: {summary}")

    asyncio.run(test())
