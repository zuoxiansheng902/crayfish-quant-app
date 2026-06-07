# -*- coding: utf-8 -*-
"""
CrayfishQuant — 配置管理器
============================
pip 依赖: pip install pyyaml>=6.0
"""

import os
import json
import sys
import yaml
from typing import Any, Dict

_DEFAULT_CONFIG = {
    "account": {
        "initial_capital": 100000.0,
        "commission_rate": 0.00025,
        "stamp_tax_rate": 0.001,
        "min_commission": 5.0,
    },
    "strategy": {
        "symbols": ["000001", "000002", "510050"],
        "enabled_strategies": ["sma_cross", "macd_strategy", "grid_index"],
    },
    "risk": {
        "max_position_pct": 0.30,
        "max_total_position_pct": 0.80,
        "max_daily_loss": 5000.0,
        "stop_loss_pct": 0.05,
        "stop_profit_pct": 0.15,
        "max_consecutive_losses": 5,
        "blacklist_keywords": ["ST", "*ST"],
    },
    "schedule": {
        "polling_interval": 60,
        "data_refresh_interval": 300,
        "preload_days": 60,
    },
    "data": {
        "cache_days": 365,
    },
}

_CONFIG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "config")
_CONFIG_FILE = os.path.join(_CONFIG_DIR, "config.yaml")

class ConfigManager:
    _instance = None

    def __new__(cls):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._loaded = False
        return cls._instance

    def __init__(self):
        if self._loaded:
            return
        self._loaded = True
        self._data: Dict[str, Any] = dict(_DEFAULT_CONFIG)
        self._load()

    def _load(self):
        os.makedirs(_CONFIG_DIR, exist_ok=True)
        if os.path.exists(_CONFIG_FILE):
            try:
                with open(_CONFIG_FILE, "r", encoding="utf-8") as f:
                    user = yaml.safe_load(f) or {}
                self._merge(self._data, user)
            except Exception:
                pass
        else:
            self.save()

    def _merge(self, base: dict, override: dict):
        for k, v in override.items():
            if k in base and isinstance(base[k], dict) and isinstance(v, dict):
                self._merge(base[k], v)
            else:
                base[k] = v

    def save(self):
        os.makedirs(_CONFIG_DIR, exist_ok=True)
        with open(_CONFIG_FILE, "w", encoding="utf-8") as f:
            yaml.dump(self._data, f, allow_unicode=True, default_flow_style=False)

    def get(self, path: str, default=None):
        """点号路径取值: config.get('risk.stop_loss_pct')"""
        parts = path.split(".")
        node = self._data
        for p in parts:
            if isinstance(node, dict) and p in node:
                node = node[p]
            else:
                return default
        return node

    def set(self, path: str, value):
        parts = path.split(".")
        node = self._data
        for p in parts[:-1]:
            node = node.setdefault(p, {})
        node[parts[-1]] = value
        self.save()

    def get_all(self) -> dict:
        return dict(self._data)

def get_config() -> ConfigManager:
    return ConfigManager()
