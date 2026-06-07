# -*- coding: utf-8 -*-
"""
CrayfishQuant — K 线本地缓存管理
===================================
将 Akshare 拉取的历史 K 线缓存到本地 SQLite 文件，
减少重复网络请求，加速策略回测与实时计算。

缓存策略:
  - 首次拉取某标的 → 写入 SQLite 缓存
  - 后续拉取 → 先查缓存，仅从网络补拉缺口数据
  - 缓存有效期：可配置（默认永久保存，手动清理）

注意:
  本模块所有数据仅写入本地 SQLite 文件（daily_kline 表），
  不对接任何远程数据库或云端存储。

pip 依赖:
  pip install pandas>=2.0.0
  (sqlite3 为 Python 内置，无需额外安装)
"""

from __future__ import annotations

import logging
import os
import sqlite3
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import List, Optional, Tuple

import pandas as pd


# ============================================================
# 模块常量
# ============================================================
# 数据库默认路径（Android 本地 / PC 开发环境）
_ANDROID_CACHE_DIR = "/data/data/local.crayfish/crayfish_quant/data"
_DESKTOP_CACHE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "cache")

# 日K线缓存表建表 SQL
_CREATE_KLINE_TABLE = """
CREATE TABLE IF NOT EXISTS daily_kline (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    symbol      TEXT    NOT NULL,
    date        TEXT    NOT NULL,
    open        REAL    NOT NULL,
    high        REAL    NOT NULL,
    low         REAL    NOT NULL,
    close       REAL    NOT NULL,
    volume      REAL    NOT NULL,
    amount      REAL,
    turnover    REAL,
    created_at  TEXT    NOT NULL DEFAULT (datetime('now', 'localtime')),
    UNIQUE(symbol, date)
);
"""

# 批量插入 SQL
_INSERT_KLINE = """
INSERT OR REPLACE INTO daily_kline
    (symbol, date, open, high, low, close, volume, amount, turnover)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
"""

# 查询缓存 SQL
_QUERY_KLINE = """
SELECT date, open, high, low, close, volume, amount, turnover
FROM daily_kline
WHERE symbol = ? AND date >= ? AND date <= ?
ORDER BY date ASC;
"""


# ============================================================
# 缓存管理器
# ============================================================
class DataCache:
    """
    K 线本地缓存管理器（基于 SQLite）

    职责:
      - 管理 daily_kline 表的读写
      - 判断缓存命中/缺失范围
      - 批量写入新数据
      - 缓存清理与维护

    使用示例:
        cache = DataCache()
        cache.initialize()
        df = cache.load_kline("000001", "2026-05-01", "2026-06-07")
        cache.save_kline("000001", new_df)
        cache.get_missing_ranges("000001", "2026-01-01", "2026-06-07")
    """

    def __init__(self, db_path: Optional[str] = None):
        """
        初始化缓存管理器。

        入参:
            db_path: str | None  — SQLite文件路径，None则使用默认路径
        """
        self._logger = logging.getLogger("CrayfishQuant.DataCache")

        if db_path is None:
            # 自动选择路径：Android 或 PC
            import sys
            if hasattr(sys, "getandroidapilevel"):
                os.makedirs(_ANDROID_CACHE_DIR, exist_ok=True)
                db_path = os.path.join(_ANDROID_CACHE_DIR, "kline_cache.db")
            else:
                os.makedirs(_DESKTOP_CACHE_DIR, exist_ok=True)
                db_path = os.path.join(_DESKTOP_CACHE_DIR, "kline_cache.db")

        self._db_path = db_path
        self._conn: Optional[sqlite3.Connection] = None

    # ----------------------------------------------------------
    # 初始化
    # ----------------------------------------------------------
    def initialize(self) -> bool:
        """
        初始化缓存数据库：建表 + 索引。

        输出:
            bool — 成功返回 True
        """
        try:
            self._conn = sqlite3.connect(self._db_path)
            self._conn.execute("PRAGMA journal_mode=WAL")
            self._conn.execute("PRAGMA synchronous=NORMAL")
            self._conn.execute(_CREATE_KLINE_TABLE)

            # 为 symbol+date 查询创建索引（加速范围查询）
            self._conn.execute(
                "CREATE INDEX IF NOT EXISTS idx_kline_symbol_date "
                "ON daily_kline(symbol, date);"
            )
            self._conn.commit()

            self._logger.info(f"K线缓存初始化完成: {self._db_path}")
            return True
        except Exception as e:
            self._logger.error(f"初始化缓存失败: {e}")
            return False

    def _ensure_conn(self):
        """确保数据库连接存在"""
        if self._conn is None:
            self.initialize()

    # ----------------------------------------------------------
    # 查询缓存
    # ----------------------------------------------------------
    def load_kline(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> pd.DataFrame:
        """
        从缓存中加载指定标的的日K线数据。

        入参:
            symbol     : str  — 股票/ETF代码
            start_date : str  — 开始日期 "YYYY-MM-DD"
            end_date   : str  — 结束日期 "YYYY-MM-DD"

        输出:
            DataFrame 包含字段: date, open, high, low, close, volume, amount, turnover
            缓存中没有数据则返回空 DataFrame
        """
        self._ensure_conn()

        try:
            df = pd.read_sql_query(
                _QUERY_KLINE,
                self._conn,
                params=(symbol, start_date, end_date),
            )
            self._logger.debug(
                f"缓存查询 {symbol} [{start_date}~{end_date}]: "
                f"命中 {len(df)} 条"
            )
            return df
        except Exception as e:
            self._logger.error(f"缓存查询失败: {e}")
            return pd.DataFrame()

    def get_cache_date_range(self, symbol: str) -> Tuple[Optional[str], Optional[str]]:
        """
        获取某标的在缓存中的日期范围。

        输出:
            (最早日期, 最晚日期) — 无缓存时返回 (None, None)
        """
        self._ensure_conn()

        try:
            cursor = self._conn.execute(
                "SELECT MIN(date), MAX(date) FROM daily_kline WHERE symbol = ?",
                (symbol,),
            )
            row = cursor.fetchone()
            if row and row[0]:
                return (row[0], row[1])
            return (None, None)
        except Exception as e:
            self._logger.error(f"查询缓存日期范围失败: {e}")
            return (None, None)

    def get_missing_ranges(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> List[Tuple[str, str]]:
        """
        计算缓存缺失的日期区间。

        入参:
            symbol     : str  — 标的代码
            start_date : str  — 需求开始日期
            end_date   : str  — 需求结束日期

        输出:
            list[(start, end)] — 缺失的日期范围列表
            缓存完整覆盖时返回空列表

        说明:
            用于增量更新：只从网络拉取缓存中缺失的部分，
            避免全量拉取。
        """
        cached = self.load_kline(symbol, start_date, end_date)

        if cached.empty:
            # 缓存完全缺失
            return [(start_date, end_date)]

        # 解析已有日期
        cached_dates = set(cached["date"].tolist())

        # 生成需要的所有日期
        start = datetime.strptime(start_date, "%Y-%m-%d")
        end = datetime.strptime(end_date, "%Y-%m-%d")
        all_dates = []
        current = start
        while current <= end:
            all_dates.append(current.strftime("%Y-%m-%d"))
            current += timedelta(days=1)

        # 找出缺失日期（排除周末）
        missing = [d for d in all_dates if d not in cached_dates]

        if not missing:
            return []

        # 将连续缺失合并为区间
        ranges = []
        range_start = missing[0]
        prev = missing[0]
        for d in missing[1:]:
            prev_dt = datetime.strptime(prev, "%Y-%m-%d")
            curr_dt = datetime.strptime(d, "%Y-%m-%d")
            if (curr_dt - prev_dt).days > 1:
                ranges.append((range_start, prev))
                range_start = d
            prev = d
        ranges.append((range_start, missing[-1]))

        self._logger.debug(
            f"{symbol} 缓存缺失区间: {ranges}"
        )
        return ranges

    # ----------------------------------------------------------
    # 写入缓存
    # ----------------------------------------------------------
    def save_kline(self, symbol: str, df: pd.DataFrame) -> int:
        """
        将日K线数据写入缓存。

        入参:
            symbol : str        — 标的代码
            df     : DataFrame  — 日K线数据，需包含:
                    date, open, high, low, close, volume
                    可选: amount, turnover

        输出:
            int — 写入的条数

        说明:
            - 使用 INSERT OR REPLACE，重复记录自动更新
            - 仅写入本地 SQLite，不上传任何数据
        """
        self._ensure_conn()

        if df.empty:
            return 0

        required_cols = ["date", "open", "high", "low", "close", "volume"]
        for col in required_cols:
            if col not in df.columns:
                self._logger.warning(f"缺少必需列: {col}，跳过写入")
                return 0

        try:
            records = []
            for _, row in df.iterrows():
                records.append((
                    symbol,
                    str(row["date"])[:10],
                    float(row.get("open", 0)),
                    float(row.get("high", 0)),
                    float(row.get("low", 0)),
                    float(row.get("close", 0)),
                    float(row.get("volume", 0)),
                    float(row.get("amount", 0)) if pd.notna(row.get("amount")) else 0.0,
                    float(row.get("turnover", 0)) if pd.notna(row.get("turnover")) else 0.0,
                ))

            self._conn.executemany(_INSERT_KLINE, records)
            self._conn.commit()

            self._logger.info(
                f"缓存写入 {symbol}: {len(records)} 条"
            )
            return len(records)
        except Exception as e:
            self._logger.error(f"缓存写入失败: {e}")
            self._conn.rollback()
            return 0

    # ----------------------------------------------------------
    # 缓存维护
    # ----------------------------------------------------------
    def delete_kline(self, symbol: str, before_date: Optional[str] = None) -> int:
        """
        删除缓存数据。

        入参:
            symbol      : str        — 标的代码
            before_date : str | None — 删除此日期之前的数据，None 删除全部

        输出:
            int — 删除条数
        """
        self._ensure_conn()

        try:
            if before_date:
                cursor = self._conn.execute(
                    "DELETE FROM daily_kline WHERE symbol = ? AND date < ?",
                    (symbol, before_date),
                )
            else:
                cursor = self._conn.execute(
                    "DELETE FROM daily_kline WHERE symbol = ?",
                    (symbol,),
                )
            self._conn.commit()
            count = cursor.rowcount
            self._logger.info(f"删除 {symbol} 缓存 {count} 条")
            return count
        except Exception as e:
            self._logger.error(f"删除缓存失败: {e}")
            return 0

    def get_cache_stats(self) -> Dict[str, Any]:
        """
        获取缓存统计信息。

        输出:
            {
                "total_records": int,       # 总记录数
                "total_symbols": int,       # 标的数量
                "db_size_mb": float,        # 数据库文件大小 (MB)
                "symbols": list[str],       # 已缓存的标的代码列表
            }
        """
        self._ensure_conn()

        stats = {
            "total_records": 0,
            "total_symbols": 0,
            "db_size_mb": 0,
            "symbols": [],
        }

        try:
            cursor = self._conn.execute("SELECT COUNT(*) FROM daily_kline")
            stats["total_records"] = cursor.fetchone()[0]

            cursor = self._conn.execute(
                "SELECT COUNT(DISTINCT symbol) FROM daily_kline"
            )
            stats["total_symbols"] = cursor.fetchone()[0]

            cursor = self._conn.execute(
                "SELECT DISTINCT symbol FROM daily_kline ORDER BY symbol"
            )
            stats["symbols"] = [row[0] for row in cursor.fetchall()]

            if os.path.exists(self._db_path):
                stats["db_size_mb"] = round(
                    os.path.getsize(self._db_path) / (1024 * 1024), 2
                )
        except Exception as e:
            self._logger.error(f"获取缓存统计失败: {e}")

        return stats

    def optimize(self):
        """压缩数据库文件（VACUUM），释放已删除记录的空间"""
        self._ensure_conn()
        try:
            self._conn.execute("VACUUM")
            self._logger.info("缓存优化完成 (VACUUM)")
        except Exception as e:
            self._logger.error(f"缓存优化失败: {e}")

    def close(self):
        """关闭数据库连接"""
        if self._conn:
            self._conn.close()
            self._conn = None
            self._logger.debug("缓存数据库连接已关闭")


# ============================================================
# 全局单例
# ============================================================
_cache_instance: Optional[DataCache] = None


def get_data_cache(db_path: Optional[str] = None) -> DataCache:
    """
    获取全局缓存管理器单例。

    首次调用时自动初始化，后续复用同一实例。
    """
    global _cache_instance
    if _cache_instance is None:
        _cache_instance = DataCache(db_path)
        _cache_instance.initialize()
    return _cache_instance


# ============================================================
# 模块自测
# ============================================================
if __name__ == "__main__":
    print("=== DataCache 自测 ===\n")

    cache = DataCache()
    cache.initialize()

    # 测试统计
    stats = cache.get_cache_stats()
    print(f"当前缓存状态:")
    print(f"  记录总数: {stats['total_records']}")
    print(f"  标的数量: {stats['total_symbols']}")
    print(f"  数据库大小: {stats['db_size_mb']} MB")
    print(f"  已缓存标的: {stats['symbols'][:10]}")

    # 测试写入（模拟数据）
    print("\n写入模拟数据...")
    import numpy as np
    dates = pd.date_range("2026-06-01", "2026-06-05", freq="B")
    mock_data = pd.DataFrame({
        "date": [d.strftime("%Y-%m-%d") for d in dates],
        "open": np.random.uniform(10, 15, len(dates)),
        "high": np.random.uniform(11, 16, len(dates)),
        "low": np.random.uniform(9, 14, len(dates)),
        "close": np.random.uniform(10, 15, len(dates)),
        "volume": np.random.randint(10000, 100000, len(dates)),
        "amount": np.random.uniform(100000, 1000000, len(dates)),
        "turnover": np.random.uniform(0.5, 5, len(dates)),
    })
    count = cache.save_kline("TEST001", mock_data)
    print(f"写入 {count} 条")

    # 测试读取
    print("\n读取缓存数据...")
    df = cache.load_kline("TEST001", "2026-06-01", "2026-06-07")
    if not df.empty:
        print(df.to_string(index=False))
    else:
        print("(无数据)")

    # 测试缺失区间
    print("\n计算缺失区间...")
    missing = cache.get_missing_ranges("TEST001", "2026-05-25", "2026-06-07")
    print(f"缺失区间: {missing}")

    # 清理测试数据
    cache.delete_kline("TEST001")
    print("\n测试数据已清理")

    cache.close()
    print("\n=== 自测完成 ===")
