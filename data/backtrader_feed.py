# -*- coding: utf-8 -*-
"""
CrayfishQuant — 自定义 Backtrader 实时 DataFeed
==================================================
Backtrader 原生 DataFeed 从 CSV/数据库加载静态历史数据。
自定义本模块以支持从 Akshare 实时数据适配器增量获取行情，
实现"实时模式"下的逐笔策略计算。

工作原理:
  - 初始化阶段：从 Akshare 加载历史K线（预装期）到 Backtrader
  - 实时阶段：每个新 bar 到达时追加到 DataFeed，触发策略 next()
  - Backtrader 的 replay/resample 能力得以保留

pip 依赖:
  pip install backtrader>=1.9.10
  pip install pandas>=2.0.0
"""

from __future__ import annotations

import logging
from datetime import datetime, timedelta
from typing import Optional, Callable

import backtrader as bt
import pandas as pd


class LiveDataFeed(bt.feeds.PandasData):
    """
    实时行情 DataFeed —— 继承自 Backtrader 的 PandasData

    扩展能力:
      - 支持外部实时追加新 bar
      - 保持 Backtrader 原有指标计算逻辑不变
      - 可指定 K 线周期（日线/分钟线）
      - 可设置预加载历史数据的天数

    使用示例:
        feed = LiveDataFeed(
            dataname=history_df,      # 历史K线 DataFrame
            symbol="000001",
            preload_days=60,          # 预装60天历史
        )
        cerebro.adddata(feed)
        # ... 后续实时更新:
        feed.append_bar(new_bar_data)
    """

    # Backtrader 标准 DateTime 列
    params = (
        ("datetime", 0),      # date 列在 DataFrame 中的位置
        ("open", 1),
        ("high", 2),
        ("low", 3),
        ("close", 4),
        ("volume", 5),
        ("openinterest", -1),  # A股无持仓量
    )

    def __init__(self, **kwargs):
        """
        初始化实时 DataFeed。

        入参:
            dataname     : DataFrame  — 预加载的历史K线数据
            symbol       : str        — 标的代码（用于日志）
            preload_days : int        — 预加载天数
            on_new_bar   : callable   — 有新bar时的回调（可选）
        """
        self._symbol = kwargs.pop("symbol", "UNKNOWN")
        self._preload_days = kwargs.pop("preload_days", 60)
        self._on_new_bar = kwargs.pop("on_new_bar", None)
        self._logger = logging.getLogger(f"CrayfishQuant.LiveFeed.{self._symbol}")

        # 转换 DataFrame 为 Backtrader 能识别的格式
        df = kwargs.get("dataname")
        if df is not None and isinstance(df, pd.DataFrame):
            df = self._prepare_dataframe(df)
            kwargs["dataname"] = df

        super().__init__(**kwargs)

        self._bar_count = 0
        self._last_date = None

    # ----------------------------------------------------------
    # 数据预处理
    # ----------------------------------------------------------
    def _prepare_dataframe(self, df: pd.DataFrame) -> pd.DataFrame:
        """
        将外部 DataFrame 转为 Backtrader PandasData 所需格式。

        要求:
          - 索引为 datetime 类型（Backtrader 强制要求）
          - 列顺序: datetime, open, high, low, close, volume, openinterest
          - 数据按时间升序排列
        """
        result = df.copy()

        # 日期列处理
        if "date" in result.columns:
            result["datetime"] = pd.to_datetime(result["date"])
            result.set_index("datetime", inplace=True)
        elif "datetime" not in result.columns and result.index.name != "datetime":
            # 尝试将索引转为 datetime
            try:
                result.index = pd.to_datetime(result.index)
            except Exception:
                self._logger.warning("无法将索引转为 datetime，请检查数据格式")
                result.index = pd.date_range(end=datetime.now(), periods=len(result))

        # 确保所需列存在
        required = ["open", "high", "low", "close", "volume"]
        for col in required:
            if col not in result.columns:
                self._logger.error(f"缺少必需列: {col}")
                result[col] = 0

        # 按 Backtrader 要求的列顺序
        columns = ["open", "high", "low", "close", "volume"]
        result = result[columns]

        # 按时间排序
        result.sort_index(inplace=True)

        self._logger.debug(
            f"DataFeed 准备完成: {self._symbol}, {len(result)} 条数据"
        )
        return result

    # ----------------------------------------------------------
    # 实时数据追加
    # ----------------------------------------------------------
    def append_bar(self, bar_data: dict) -> bool:
        """
        向 DataFeed 追加一个新的 bar。

        入参:
            bar_data: dict  — 新bar数据，支持以下格式:
                {
                    "date": "2026-06-07",       # 必需
                    "open": 12.50, "high": 12.80,
                    "low": 12.30, "close": 12.60,
                    "volume": 50000,
                }
                或使用 datetime 格式:
                {
                    "datetime": datetime(2026,6,7,9,35),
                    ...
                }

        输出:
            bool — 追加成功返回 True

        说明:
            - 确保不追加重复日期的 bar
            - 追加后 Backtrader 下一次 _load 调用时会自动包含
        """
        try:
            # 解析日期
            if "datetime" in bar_data:
                dt = bar_data["datetime"]
                if isinstance(dt, str):
                    dt = pd.to_datetime(dt)
            elif "date" in bar_data:
                dt = pd.to_datetime(bar_data["date"])
            else:
                dt = datetime.now()

            # 去重：相同日期不重复追加
            if self._last_date is not None:
                if isinstance(self._last_date, pd.Timestamp):
                    last = self._last_date
                else:
                    last = pd.Timestamp(self._last_date)

                if isinstance(dt, pd.Timestamp):
                    new_dt = dt
                else:
                    new_dt = pd.Timestamp(dt)

                if new_dt <= last:
                    self._logger.debug(f"跳过重复/旧bar: {dt}")
                    return False

            # 构建新行
            new_row = pd.DataFrame(
                {
                    "open": [float(bar_data.get("open", 0))],
                    "high": [float(bar_data.get("high", 0))],
                    "low": [float(bar_data.get("low", 0))],
                    "close": [float(bar_data.get("close", 0))],
                    "volume": [float(bar_data.get("volume", 0))],
                },
                index=[dt],
            )

            # 追加到内部数据的末尾
            # Backtrader 的 PandasData 底层是 pandas DataFrame
            # 通过修改底层数据指针来追加
            current_data = self.p.dataname
            if current_data is not None and not current_data.empty:
                combined = pd.concat([current_data, new_row])
                self.p.dataname = combined
            else:
                self.p.dataname = new_row

            self._last_date = dt
            self._bar_count += 1

            self._logger.debug(
                f"追加新bar: {self._symbol} {dt} "
                f"O={bar_data.get('open')} C={bar_data.get('close')}"
            )

            # 触发回调
            if self._on_new_bar:
                try:
                    self._on_new_bar(self._symbol, bar_data)
                except Exception as e:
                    self._logger.error(f"on_new_bar 回调异常: {e}")

            return True

        except Exception as e:
            self._logger.error(f"追加bar失败: {e}")
            return False

    def append_bars(self, bars: list[dict]) -> int:
        """
        批量追加多个 bar。

        入参:
            bars: list[dict]  — bar数据列表

        输出:
            int — 成功追加的条数
        """
        count = 0
        for bar in bars:
            if self.append_bar(bar):
                count += 1
        return count

    # ----------------------------------------------------------
    # 状态查询
    # ----------------------------------------------------------
    @property
    def symbol(self) -> str:
        return self._symbol

    @property
    def bar_count(self) -> int:
        return self._bar_count

    def get_latest_bar(self) -> Optional[dict]:
        """获取最新的 bar 数据"""
        data = self.p.dataname
        if data is None or data.empty:
            return None

        try:
            last_idx = data.index[-1]
            last_row = data.iloc[-1]
            return {
                "datetime": last_idx,
                "open": float(last_row["open"]),
                "high": float(last_row["high"]),
                "low": float(last_row["low"]),
                "close": float(last_row["close"]),
                "volume": float(last_row["volume"]),
            }
        except Exception:
            return None


# ============================================================
# DataFeed 工厂函数
# ============================================================
def create_live_datafeed(
    symbol: str,
    history_df: pd.DataFrame,
    preload_days: int = 60,
    on_new_bar: Optional[Callable] = None,
) -> LiveDataFeed:
    """
    便捷工厂函数：创建实时 DataFeed 实例。

    入参:
        symbol       : str        — 标的代码
        history_df   : DataFrame  — 预加载历史K线数据
        preload_days : int        — 预加载天数
        on_new_bar   : callable   — 新bar回调

    输出:
        LiveDataFeed 实例（可直接传入 cerebro.adddata()）
    """
    # 如果历史数据超过预加载天数，只取最近 preload_days 天的数据
    if history_df is not None and not history_df.empty:
        if "date" in history_df.columns:
            date_series = pd.to_datetime(history_df["date"])
            cutoff = date_series.max() - timedelta(days=preload_days)
            history_df = history_df[date_series >= cutoff].copy()

    feed = LiveDataFeed(
        dataname=history_df,
        symbol=symbol,
        preload_days=preload_days,
        on_new_bar=on_new_bar,
    )

    return feed


# ============================================================
# 模块自测
# ============================================================
if __name__ == "__main__":
    print("=== LiveDataFeed 自测 ===\n")

    # 创建模拟历史数据
    dates = pd.date_range("2026-06-01", "2026-06-05", freq="B")
    df = pd.DataFrame({
        "date": [d.strftime("%Y-%m-%d") for d in dates],
        "open": [12.0, 12.2, 12.5, 12.3, 12.6],
        "high": [12.5, 12.8, 12.9, 12.7, 13.0],
        "low": [11.8, 12.0, 12.3, 12.1, 12.4],
        "close": [12.2, 12.5, 12.3, 12.6, 12.9],
        "volume": [50000, 60000, 55000, 62000, 58000],
    })

    feed = create_live_datafeed("TEST", df, preload_days=30)
    print(f"初始化 DataFeed: {feed.symbol}")
    print(f"预装bar数: {feed.bar_count}")

    # 追加新的 bar
    print("\n追加新bar...")
    new_bar = {
        "date": "2026-06-08",
        "open": 13.0,
        "high": 13.3,
        "low": 12.8,
        "close": 13.1,
        "volume": 70000,
    }
    success = feed.append_bar(new_bar)
    print(f"追加结果: {'成功' if success else '失败'}")

    # 查看最新 bar
    latest = feed.get_latest_bar()
    if latest:
        print(f"最新 bar: {latest['datetime']} C={latest['close']}")

    # 测试重复追加（应该被拒绝）
    print("\n重复追加同一天...")
    success2 = feed.append_bar(new_bar)
    print(f"重复追加结果: {'成功' if success2 else '被拒绝(正确)'}")

    print("\n=== 自测完成 ===")
