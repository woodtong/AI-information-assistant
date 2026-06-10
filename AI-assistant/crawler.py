"""
爬虫模块 - 从多个来源获取最新技术内容

支持的数据源类型：
  - arxiv: 通过 arXiv API 获取最新论文
  - rss: 通过 RSS/Atom 订阅获取（也兼容 YouTube 频道 RSS）
  - 可扩展: 添加新的 source 类型只需实现对应函数

📺 YouTube 频道 RSS 格式：
  频道 ID → https://www.youtube.com/feeds/videos.xml?channel_id=CHANNEL_ID
  如何获取频道 ID：
    1. 打开 YouTube 频道页，URL 中 /channel/ 后面就是
    2. 或使用 https://commentpicker.com/youtube-channel-id.php
  示例: Two Minute Papers → UCbfYPyITQ-7l4upoX8nvctg
"""

import asyncio
import logging
from datetime import datetime, timedelta, timezone
from typing import Dict, List, Optional
from xml.etree import ElementTree

import aiohttp
import feedparser

from config import get_config

logger = logging.getLogger(__name__)

# 用户代理
USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) "
    "Chrome/120.0.0.0 Safari/537.36"
)


def _to_naive_local(dt: Optional[datetime]) -> datetime:
    """
    将所有 datetime 统一为 naīve local time（避免比较时 mixed-type 报错）

    - Aware datetime → 转本地时区 → 去掉 tzinfo
    - Naive datetime → 原样返回
    - None → 返回当前时间
    """
    if dt is None:
        return datetime.now()
    if dt.tzinfo is not None:
        dt = dt.astimezone()  # 转本地时区
        dt = dt.replace(tzinfo=None)
    return dt


class Article:
    """统一文章数据模型"""

    def __init__(
        self,
        title: str,
        url: str,
        summary: str = "",
        source: str = "unknown",
        published: Optional[datetime] = None,
        authors: Optional[List[str]] = None,
        categories: Optional[List[str]] = None,
    ):
        self.title = (title or "").strip()
        self.url = (url or "").strip()
        self.summary = (summary or "").strip()
        self.source = source
        self.published = _to_naive_local(published) if published else datetime.now()
        self.authors = authors or []
        self.categories = categories or []

    def to_dict(self) -> dict:
        return {
            "title": self.title,
            "url": self.url,
            "summary": self.summary,
            "source": self.source,
            "published": self.published.isoformat(),
            "authors": self.authors,
            "categories": self.categories,
        }

    def __repr__(self) -> str:
        return f"<Article: {self.title[:50]}... | {self.source}>"


# ──────────────────────────────────────────
# arXiv 爬虫
# ──────────────────────────────────────────

ARXIV_API_BASE = "http://export.arxiv.org/api/query"


async def fetch_arxiv(category: str, max_results: int = 20) -> List[Article]:
    """
    从 arXiv API 获取最新论文
    API 文档: https://info.arxiv.org/help/api/index.html
    """
    params = f"search_query=cat:{category}&sortBy=submittedDate&sortOrder=descending&max_results={max_results}"
    url = f"{ARXIV_API_BASE}?{params}"

    headers = {"User-Agent": USER_AGENT}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(url, headers=headers, timeout=30) as resp:
                if resp.status != 200:
                    logger.warning(f"arXiv API 返回状态 {resp.status}")
                    return []
                xml_text = await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.error(f"arXiv 请求失败: {e}")
        return []

    return _parse_arxiv_response(xml_text, category)


def _parse_arxiv_response(xml_text: str, category: str) -> List[Article]:
    """解析 arXiv API 返回的 XML"""
    articles = []
    try:
        root = ElementTree.fromstring(xml_text)
    except ElementTree.ParseError as e:
        logger.error(f"arXiv XML 解析失败: {e}")
        return []

    ns = {"atom": "http://www.w3.org/2005/Atom", "arxiv": "http://arxiv.org/schemas/atom"}

    for entry in root.findall("atom:entry", ns):
        try:
            title_el = entry.find("atom:title", ns)
            title = "".join(title_el.itertext()) if title_el is not None else ""

            summary_el = entry.find("atom:summary", ns)
            summary = "".join(summary_el.itertext()) if summary_el is not None else ""

            # 清理多余空白
            title = " ".join(title.split())
            summary = " ".join(summary.split())[:500]  # 截断过长摘要

            # 链接
            link_els = entry.findall("atom:link", ns)
            url = ""
            for link in link_els:
                if link.get("rel", "") == "alternate" or link.get("title", "") == "abstract":
                    url = link.get("href", "")
                    break
            if not url and link_els:
                url = link_els[0].get("href", "")

            # 发布时间
            published_el = entry.find("atom:published", ns)
            published = datetime.now()
            if published_el is not None and published_el.text:
                try:
                    published = datetime.fromisoformat(published_el.text.replace("Z", "+00:00"))
                except ValueError:
                    pass
            published = _to_naive_local(published)

            # 作者
            authors = []
            for author_el in entry.findall("atom:author", ns):
                name_el = author_el.find("atom:name", ns)
                if name_el is not None and name_el.text:
                    authors.append(name_el.text.strip())

            # 分类标签
            categories = []
            for cat_el in entry.findall("atom:category", ns):
                term = cat_el.get("term", "")
                if term:
                    categories.append(term)

            if title and url:
                articles.append(Article(
                    title=title,
                    url=url,
                    summary=summary,
                    source=f"arXiv/{category}",
                    published=published,
                    authors=authors,
                    categories=categories,
                ))
        except Exception as e:
            logger.warning(f"解析单条 arXiv 条目失败: {e}")
            continue

    return articles


# ──────────────────────────────────────────
# RSS 爬虫
# ──────────────────────────────────────────

async def fetch_rss(feed_url: str) -> List[Article]:
    """
    从 RSS/Atom 订阅获取最新内容
    使用 feedparser 解析，支持 RSS 2.0 / Atom
    """
    headers = {"User-Agent": USER_AGENT}

    try:
        async with aiohttp.ClientSession() as session:
            async with session.get(feed_url, headers=headers, timeout=30) as resp:
                if resp.status != 200:
                    logger.warning(f"RSS {feed_url} 返回状态 {resp.status}")
                    return []
                content = await resp.text()
    except (aiohttp.ClientError, asyncio.TimeoutError) as e:
        logger.error(f"RSS 请求失败 {feed_url}: {e}")
        return []

    return _parse_rss_response(content, feed_url)


def _parse_rss_response(content: str, feed_url: str) -> List[Article]:
    """解析 RSS/Atom XML"""
    feed = feedparser.parse(content)

    if feed.bozo and not feed.entries:
        logger.warning(f"RSS 解析失败: {feed_url}")
        return []

    articles = []
    for entry in feed.entries[:30]:  # 最多取 30 条
        try:
            title = entry.get("title", "").strip()
            if not title:
                continue

            # 链接 - 优先取 link，没有就取 links[0]
            url = ""
            link = entry.get("link", "")
            if link:
                url = link
            elif entry.get("links"):
                for l in entry.links:
                    if l.get("rel", "") == "alternate" or l.get("type", "").startswith("text/html"):
                        url = l.get("href", "")
                        break
                if not url:
                    url = entry.links[0].get("href", "")

            if not url:
                continue

            # 摘要
            summary = entry.get("summary", "") or entry.get("description", "") or ""
            summary = " ".join(summary.split())[:500]

            # 发布时间
            published = datetime.now()
            pub_time = entry.get("published_parsed") or entry.get("updated_parsed")
            if pub_time:
                try:
                    published = datetime(*pub_time[:6])
                except (TypeError, ValueError):
                    pass
            published = _to_naive_local(published)

            # 作者
            authors = []
            if entry.get("authors"):
                authors = [a.get("name", "") for a in entry.authors if a.get("name")]
            elif entry.get("author"):
                authors = [entry.author]

            # 标签/分类
            categories = []
            if hasattr(entry, "tags"):
                for tag in entry.tags:
                    term = tag.get("term", "") or tag.get("label", "")
                    if term:
                        categories.append(term)

            articles.append(Article(
                title=title,
                url=url,
                summary=summary,
                source=feed.feed.get("title", feed_url) if hasattr(feed, "feed") else feed_url,
                published=published,
                authors=authors,
                categories=categories,
            ))
        except Exception as e:
            logger.warning(f"解析 RSS 条目失败: {e}")
            continue

    return articles


# ──────────────────────────────────────────
# 统一爬取入口
# ──────────────────────────────────────────

async def crawl_source(source_config: dict) -> List[Article]:
    """
    根据 source 配置爬取内容

    source_config:
        {"name": "...", "type": "arxiv", "params": {"category": "cs.AI"}}
        或 {"name": "...", "type": "rss", "params": {"url": "..."}}
    """
    source_type = source_config.get("type", "").lower()
    params = source_config.get("params", {})

    try:
        if source_type == "arxiv":
            category = params.get("category", "cs.AI")
            max_results = params.get("max_results", 20)
            articles = await fetch_arxiv(category, max_results)

        elif source_type == "rss":
            url = params.get("url", "")
            if not url:
                logger.warning(f"RSS 源缺少 URL: {source_config.get('name')}")
                return []
            articles = await fetch_rss(url)

        else:
            logger.warning(f"未知的源类型: {source_type}")
            return []

        logger.info(f"📥 从 [{source_config['name']}] 获取到 {len(articles)} 篇文章")
        return articles

    except Exception as e:
        logger.error(f"爬取 [{source_config.get('name')}] 失败: {e}")
        return []


async def crawl_all() -> List[Article]:
    """
    爬取所有配置的源，返回去重后的文章列表
    """
    config = get_config()
    sources = config.get("sources", [])
    max_articles = config.get("max_articles_per_check", 30)

    if not sources:
        logger.warning("❌ 没有配置任何数据源")
        return []

    logger.info(f"开始爬取 {len(sources)} 个数据源...")

    # 并发爬取所有源
    tasks = [crawl_source(source) for source in sources]
    results = await asyncio.gather(*tasks)

    # 合并所有结果
    all_articles = []
    seen_urls = set()
    for batch in results:
        for article in batch:
            if article.url not in seen_urls:
                seen_urls.add(article.url)
                all_articles.append(article)

    # 按发布时间排序（最新的在前面）
    all_articles.sort(key=lambda a: a.published, reverse=True)

    # 限制总数量
    all_articles = all_articles[:max_articles]

    logger.info(f"✅ 共获取 {len(all_articles)} 篇去重文章")
    return all_articles


# ──────────────────────────────────────────
# 便捷测试
# ──────────────────────────────────────────

if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    async def test():
        articles = await crawl_all()
        for a in articles[:5]:
            print(f"\n📄 {a.title}")
            print(f"  来源: {a.source}")
            print(f"  链接: {a.url}")
            print(f"  摘要: {a.summary[:100]}...")

    asyncio.run(test())
