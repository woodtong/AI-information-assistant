"""
配置管理模块
读取 config.json 并提供全局配置对象
"""

import json
from pathlib import Path
from typing import Dict, Any

CONFIG_FILE = Path(__file__).parent / "config.json"


def load_config() -> Dict[str, Any]:
    """加载配置文件"""
    if not CONFIG_FILE.exists():
        raise FileNotFoundError(
            f"配置文件不存在: {CONFIG_FILE}\n"
            f"请确保 config.json 在 {Path(__file__).parent} 目录下"
        )
    with open(CONFIG_FILE, "r", encoding="utf-8") as f:
        return json.load(f)


def save_config(config: Dict[str, Any]) -> None:
    """保存配置文件"""
    with open(CONFIG_FILE, "w", encoding="utf-8", newline="\n") as f:
        json.dump(config, f, ensure_ascii=False, indent=2)


# 全局单例配置
_config_cache = None


def get_config() -> Dict[str, Any]:
    """获取配置（带缓存）"""
    global _config_cache
    if _config_cache is None:
        _config_cache = load_config()
    return _config_cache


def reload_config() -> Dict[str, Any]:
    """重新加载配置（清除缓存）"""
    global _config_cache
    _config_cache = None
    return get_config()
