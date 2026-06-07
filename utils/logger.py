# -*- coding: utf-8 -*-
"""
CrayfishQuant — 日志工具模块
================================
提供统一的日志配置与输出接口。
所有日志仅写入手机本地文件，禁止上传至任何远程服务器。

pip 依赖: 无（纯Python标准库）
"""

import logging
import os
import sys
from datetime import datetime
from logging.handlers import RotatingFileHandler
from pathlib import Path

# ============================================================
# 日志目录：手机本地存储 / 开发环境 fallback
# ============================================================
# Android 设备上的日志存储路径
# 注意：此处为移动端运行时路径，PC开发时自动回退到当前目录
_ANDROID_LOG_DIR = "/data/data/local.crayfish/crayfish_quant/logs"
_DESKTOP_LOG_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "logs")

def _get_log_dir() -> str:
    """获取日志目录路径：Android 优先，否则使用开发环境路径"""
    # 检测是否在 Android 环境运行
    if hasattr(sys, "getandroidapilevel"):
        log_dir = _ANDROID_LOG_DIR
    else:
        log_dir = os.path.abspath(_DESKTOP_LOG_DIR)

    os.makedirs(log_dir, exist_ok=True)
    return log_dir


# ============================================================
# 日志格式化器
# ============================================================
_LOG_FORMAT = logging.Formatter(
    fmt="[%(asctime)s] [%(levelname)-8s] [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)

# 控制台输出使用更简洁的格式
_CONSOLE_FORMAT = logging.Formatter(
    fmt="[%(levelname)-5s] %(name)s: %(message)s",
    datefmt="%H:%M:%S",
)


def get_logger(name: str, level: int = logging.DEBUG) -> logging.Logger:
    """
    创建或获取一个命名的 logger 实例。

    入参:
        name  : str   — logger 名称（通常传 __name__）
        level : int   — 日志级别，默认 DEBUG

    输出:
        logging.Logger — 配置完成的 logger 对象

    特性:
        - 每个 logger 自动拥有两个 handler：
          ① RotatingFileHandler → 按日期写入本地文件，单文件最大 5MB，保留 10 个历史
          ② StreamHandler       → 控制台实时输出
        - 所有日志仅写入本地，不作任何网络传输
    """
    logger = logging.getLogger(name)
    logger.setLevel(level)

    # 避免重复添加 handler
    if logger.handlers:
        return logger

    # ---- 文件处理器：滚动日志，单文件最大 5MB，保留 10 个备份 ----
    log_dir = _get_log_dir()
    today = datetime.now().strftime("%Y-%m-%d")
    log_file = os.path.join(log_dir, f"crayfish_{today}.log")

    file_handler = RotatingFileHandler(
        log_file,
        maxBytes=5 * 1024 * 1024,  # 5 MB
        backupCount=10,
        encoding="utf-8",
    )
    file_handler.setLevel(logging.DEBUG)
    file_handler.setFormatter(_LOG_FORMAT)

    # ---- 控制台处理器 ----
    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setLevel(logging.INFO)
    console_handler.setFormatter(_CONSOLE_FORMAT)

    # ---- 注册 handler ----
    logger.addHandler(file_handler)
    logger.addHandler(console_handler)

    # 禁止日志向上传播到 root logger，避免重复输出
    logger.propagate = False

    return logger


# ============================================================
# 模块级 logger（供快速使用）
# ============================================================
_default_logger = None

def get_default_logger() -> logging.Logger:
    """获取默认的应用级 logger（懒加载单例）"""
    global _default_logger
    if _default_logger is None:
        _default_logger = get_logger("CrayfishQuant")
    return _default_logger


# ============================================================
# 便捷函数
# ============================================================
def info(msg: str) -> None:
    """记录 INFO 级别日志"""
    get_default_logger().info(msg)

def debug(msg: str) -> None:
    """记录 DEBUG 级别日志"""
    get_default_logger().debug(msg)

def warning(msg: str) -> None:
    """记录 WARNING 级别日志"""
    get_default_logger().warning(msg)

def error(msg: str) -> None:
    """记录 ERROR 级别日志"""
    get_default_logger().error(msg)

def critical(msg: str) -> None:
    """记录 CRITICAL 级别日志"""
    get_default_logger().critical(msg)


# ============================================================
# 安全审计：确保日志不上传
# ============================================================
# 以下方法故意不实现，确保日志仅本地存储：
# ❌ 不做 syslog 远程转发
# ❌ 不做 HTTP/REST 日志上传
# ❌ 不做第三方日志服务集成（如 Sentry、Logstash）
# ✅ 仅本地文件 + 控制台输出
