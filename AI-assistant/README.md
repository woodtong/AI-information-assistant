# 🤖 AI 自主信息助手

自动从互联网爬取技术简报和论文 → 用你本地的 qwen2.5:7b 判断兴趣 → Windows 弹窗推送 → 根据你的反馈自进化

## 系统架构

```
定时爬取 → LLM 兴趣筛选 → SQLite 存储 → 弹窗通知 → 你的反馈 → 画像自进化
```

## 🚀 快速开始

### 1. 确保环境就绪

```bash
# 确认 Ollama 在运行（终端执行）
ollama serve

# 确认模型已下载
ollama list
# 应该显示 qwen2.5:7b

# 确认 API 可访问
curl http://localhost:11434/api/generate -d "{\"model\":\"qwen2.5:7b\",\"prompt\":\"你好\",\"stream\":false}"
```

### 2. 安装 Python 依赖

```bash
cd AI-assistant
pip install -r requirements.txt
```

### 3. 运行测试（单次执行）

```bash
python main.py --once
```

第一次运行会爬取 arXiv + RSS → 用 qwen2.5:7b 判断兴趣 → 打印结果到控制台。

### 4. 启动定时循环

```bash
python main.py
```

默认每 120 分钟检查一次新内容，发现感兴趣的就弹窗通知。

### 5. 注册开机自启

```bash
python main.py --install-startup
```

之后每次开机自动在后台运行。

## 🎮 命令大全

| 命令 | 说明 |
|------|------|
| `python main.py` | 定时循环模式（默认） |
| `python main.py --once` | 只执行一次（测试用） |
| `python main.py --status` | 查看当前状态统计 |
| `python main.py --feedback like 42` | 对文章 #42 点 👍 |
| `python main.py --feedback dislike 42` | 对文章 #42 点 👎 |
| `python main.py --feedback snooze 42` | 稍后看 #42 |
| `python main.py --install-startup` | 注册开机自启 |
| `python main.py --uninstall-startup` | 移除开机自启 |
| `python main.py -v` | 详细日志模式 |

## 🧠 自进化机制

### 系统级自进化（不碰模型参数）

```
你点 👍 喜欢
  → 文章匹配到的关键词权重 +0.15
  → 从文章标题/摘要中自动提取新关键词加入画像
  → 下次推送这类内容更积极

你点 👎 不喜欢
  → 匹配到的关键词权重 -0.20
  → 低于 0 的关键词自动移除
  → 下次少推类似内容

关键词长期不使用
  → 每周自动衰减 0.02
  → 真正重要的关键词会被你的 👍 反复强化
```

### 查看进化效果

```bash
python main.py --status
```

输出示例：
```
🧠 用户画像:
  兴趣关键词: 24 个
  已推送: 36 次
  点赞: 22 次
  推送准确率: 61.1%
  热点关键词: LLM(1.3), 推理优化(1.15), AI Agent(1.05), ...
```

## ⚙️ 自定义配置

编辑 `config.json`：

```json
{
  "model": "qwen2.5:7b",
  "ollama_url": "http://localhost:11434",
  "check_interval_minutes": 120,
  "interest_threshold": 0.5,
  "sources": [...],
  "interests": {
    "keywords": {"LLM": 1.0, ...},
    "exclude_words": ["区块链", ...],
    "auto_discover": true
  }
}
```

| 配置项 | 说明 | 默认值 |
|--------|------|--------|
| `check_interval_minutes` | 检查间隔（分钟） | 120 |
| `interest_threshold` | 兴趣阈值(0~1)，越高越严格 | 0.5 |
| `auto_discover` | 是否自动发现新关键词 | true |

## 🔧 常见问题

### Q: 没有弹出 Windows 通知？
A: 检查 `win10toast` 是否安装，或在终端中查看输出日志。

### Q: 如何完全卸载？
```bash
python main.py --uninstall-startup
# 然后删除整个 AI-assistant 文件夹
```

### Q: 想清空数据库重新开始？
```bash
del data.db profile.json
```

### Q: 如何添加自己的数据源？
编辑 `config.json` 的 `sources` 数组，支持：
- `arxiv`: arXiv 论文（指定 category）
- `rss`: 任意 RSS/Atom 订阅源

## 📁 文件结构

```
AI-assistant/
├── main.py               # 主入口
├── config.py              # 配置管理
├── config.json            # 用户配置文件 ← 你可以编辑
├── profile.py             # 自进化用户画像
├── profile.json           # 画像数据（自动生成）
├── crawler.py             # 爬虫（arXiv/RSS）
├── filter.py              # LLM 兴趣筛选
├── storage.py             # SQLite 存储
├── data.db                # 数据库（自动生成）
├── notifier.py            # Windows 通知
├── start_assistant.vbs    # 后台启动脚本
├── install_startup.ps1    # 开机自启安装脚本
├── assistant.log          # 运行日志
└── README.md              # 本文件
```
