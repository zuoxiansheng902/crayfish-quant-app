# -*- coding: utf-8 -*-
"""
CrayfishQuant — Akshare 行情数据适配器
========================================
封装所有 Akshare 公开行情接口，统一数据格式，
为策略引擎和 UI 层提供标准化的行情数据。

功能覆盖:
  - A 股个股实时行情（含五档买卖盘口）
  - A 股个股历史日 K 线
  - A 股分时数据（分钟级）
  - 指数实时行情 & 历史日线
  - ETF 基金实时行情 & 历史数据
  - 基本面财务数据（PE/PB/ROE）

安全约束:
  ✅ 仅从公开数据源拉取行情数据（只读）
  ❌ 不上传任何用户数据至远程服务器
  ❌ 不调用任何需要登录/授权的接口
  ❌ 不发送设备标识、用户信息等隐私数据

pip 依赖:
  pip install akshare>=1.14.0
  pip install pandas>=2.0.0
  pip install requests>=2.31.0

注意: Akshare 数据源来自东方财富、新浪财经等公开网站，
接口可能因网站改版而变动。本适配器会做异常降级处理。
"""

from __future__ import annotations

import functools
import logging
import time
from datetime import date, datetime, timedelta
from typing import Any, Dict, List, Optional, Tuple

import pandas as pd

# ============================================================
# 模块常量
# ============================================================
# 最大重试次数
_MAX_RETRIES = 3
# 重试间隔（秒）
_RETRY_DELAY = 2.0
# 行情数据缓存时间（秒），避免同一秒内重复请求
_CACHE_TTL = 5.0

# ============================================================
# 字段标准化映射
# ============================================================
# Akshare 各接口返回的列名不一致，统一映射为标准字段名
_COLUMN_MAP_REALTIME = {
    "代码": "symbol",
    "名称": "name",
    "最新价": "price",
    "涨跌幅": "change_pct",
    "涨跌额": "change_amount",
    "成交量": "volume",
    "成交额": "amount",
    "振幅": "amplitude",
    "最高": "high",
    "最低": "low",
    "今开": "open",
    "昨收": "pre_close",
    "量比": "volume_ratio",
    "换手率": "turnover",
    "市盈率-动态": "pe",
    "市净率": "pb",
    "总市值": "total_mv",
    "流通市值": "float_mv",
    "60日涨跌幅": "change_60d",
    "年初至今涨跌幅": "change_ytd",
}

_COLUMN_MAP_KLINE = {
    "日期": "date",
    "开盘": "open",
    "收盘": "close",
    "最高": "high",
    "最低": "low",
    "成交量": "volume",
    "成交额": "amount",
    "振幅": "amplitude",
    "涨跌幅": "change_pct",
    "涨跌额": "change_amount",
    "换手率": "turnover",
}


# ============================================================
# 工具函数
# ============================================================
def _retry_on_failure(max_retries: int = _MAX_RETRIES, delay: float = _RETRY_DELAY):
    """
    装饰器：网络请求失败自动重试。

    重试策略:
      - 最多重试 max_retries 次
      - 每次重试间隔 delay 秒
      - 全部失败后返回空 DataFrame 而非抛异常
    """
    def decorator(func):
        @functools.wraps(func)
        def wrapper(*args, **kwargs):
            last_error = None
            for attempt in range(1, max_retries + 1):
                try:
                    return func(*args, **kwargs)
                except Exception as e:
                    last_error = e
                    if attempt < max_retries:
                        logger = logging.getLogger("CrayfishQuant.Akshare")
                        logger.warning(
                            f"{func.__name__} 第{attempt}次尝试失败: {e}，"
                            f"{delay}秒后重试..."
                        )
                        time.sleep(delay)
                    else:
                        logger = logging.getLogger("CrayfishQuant.Akshare")
                        logger.error(
                            f"{func.__name__} 全部{max_retries}次尝试均失败: {e}"
                        )
            # 全部重试失败，返回空 DataFrame
            return pd.DataFrame()
        return wrapper
    return decorator


def _standardize_dataframe(
    df: pd.DataFrame,
    column_map: Dict[str, str],
    drop_extra: bool = True,
) -> pd.DataFrame:
    """
    将 Akshare 返回的 DataFrame 列名标准化为统一字段名。

    入参:
        df         : 原始 DataFrame
        column_map : 原始列名 → 标准列名 映射表
        drop_extra : 是否丢弃映射表中不存在的列

    输出:
        列名已标准化的 DataFrame（副本）
    """
    if df.empty:
        return df

    result = df.copy()

    # 只重命名存在的列
    rename_dict = {
        old: new
        for old, new in column_map.items()
        if old in result.columns
    }
    result.rename(columns=rename_dict, inplace=True)

    # 丢弃多余列
    if drop_extra:
        keep_cols = list(rename_dict.values())
        actual_keep = [c for c in keep_cols if c in result.columns]
        result = result[actual_keep]

    return result


# ============================================================
# Akshare 适配器主类
# ============================================================
class AkshareAdapter:
    """
    Akshare 行情数据适配器

    职责:
      - 封装所有 Akshare 接口调用
      - 统一返回 Pandas DataFrame 格式
      - 内置重试和异常降级
      - 数据仅从公开接口拉取，不上传任何用户信息

    使用示例:
        adapter = AkshareAdapter()
        df = adapter.fetch_realtime_spot(["000001", "000002"])
        kline = adapter.fetch_daily_kline("000001", "2026-01-01", "2026-06-07")
    """

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Akshare")
        # 简单内存缓存：key → (timestamp, data)
        self._cache: Dict[str, Tuple[float, Any]] = {}

    # ----------------------------------------------------------
    # 实时行情
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_realtime_spot(
        self,
        symbols: Optional[List[str]] = None,
    ) -> pd.DataFrame:
        """
        获取 A 股沪深两市实时行情。

        入参:
            symbols: list[str] | None  — 股票代码列表，None 则拉全市场
                    如 ["000001", "000002", "600036"]

        输出:
            DataFrame 包含字段:
              symbol, name, price, change_pct, change_amount,
              volume, amount, high, low, open, pre_close,
              turnover, pe, pb, total_mv, float_mv

        Akshare 接口:
            ak.stock_zh_a_spot_em()  → 东方财富实时行情
            仅读取公开数据，不传任何用户信息
        """
        import akshare as ak

        self._logger.debug(f"拉取A股实时行情...")

        # 调用 Akshare（纯公开数据接口，无用户信息传递）
        df = ak.stock_zh_a_spot_em()

        # 标准化列名
        df = _standardize_dataframe(df, _COLUMN_MAP_REALTIME)

        # 过滤指定标的
        if symbols:
            df = df[df["symbol"].isin(symbols)]

        # 数值类型转换
        numeric_cols = [
            "price", "change_pct", "change_amount", "volume", "amount",
            "high", "low", "open", "pre_close", "turnover",
            "pe", "pb", "total_mv", "float_mv",
        ]
        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        self._logger.debug(f"获取到 {len(df)} 条实时行情")
        return df

    @_retry_on_failure()
    def fetch_single_stock_spot(self, symbol: str) -> Dict[str, Any]:
        """
        获取单只股票的实时行情快照。

        入参:
            symbol: str  — 股票代码，如 "000001"

        输出:
            dict 包含实时行情字段，数据获取失败返回空字典
        """
        df = self.fetch_realtime_spot([symbol])
        if df.empty:
            return {}
        return df.iloc[0].to_dict()

    # ----------------------------------------------------------
    # 历史日K线
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_daily_kline(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
        adjust: str = "qfq",
    ) -> pd.DataFrame:
        """
        获取 A 股个股历史日 K 线数据。

        入参:
            symbol     : str  — 股票代码（纯数字，如 "000001"）
            start_date : str  — 开始日期 "YYYYMMDD" 或 "YYYY-MM-DD"
            end_date   : str  — 结束日期 "YYYYMMDD" 或 "YYYY-MM-DD"
            adjust     : str  — 复权方式
                         "qfq" = 前复权（默认）
                         "hfq" = 后复权
                         ""    = 不复权

        输出:
            DataFrame 包含字段:
              date, open, close, high, low, volume, amount,
              amplitude, change_pct, change_amount, turnover

        Akshare 接口:
            ak.stock_zh_a_hist()  → 东方财富历史日K线
        """
        import akshare as ak

        # 日期格式统一为 YYYYMMDD
        start = start_date.replace("-", "")
        end = end_date.replace("-", "")

        self._logger.debug(f"拉取 {symbol} 日K线: {start} ~ {end} (复权: {adjust})")

        df = ak.stock_zh_a_hist(
            symbol=symbol,
            period="daily",
            start_date=start,
            end_date=end,
            adjust=adjust,
        )

        # 标准化列名
        df = _standardize_dataframe(df, _COLUMN_MAP_KLINE)

        # 日期格式化
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")

        # 数值类型转换
        numeric_cols = [
            "open", "close", "high", "low", "volume",
            "amount", "amplitude", "change_pct", "change_amount", "turnover",
        ]
        for col in numeric_cols:
            if col in df.columns:
                df[col] = pd.to_numeric(df[col], errors="coerce")

        self._logger.debug(f"获取到 {symbol} 共 {len(df)} 条日K线")
        return df

    # ----------------------------------------------------------
    # 分时数据
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_minute_kline(
        self,
        symbol: str,
        period: str = "1",
    ) -> pd.DataFrame:
        """
        获取 A 股个股当日分时数据（分钟级 K 线）。

        入参:
            symbol : str  — 股票代码
            period : str  — 周期 "1"/"5"/"15"/"30"/"60" 分钟

        输出:
            DataFrame 包含分钟级 OHLCV

        Akshare 接口:
            ak.stock_zh_a_minute()  → 当日分钟数据
        """
        import akshare as ak

        self._logger.debug(f"拉取 {symbol} {period}分钟K线")

        df = ak.stock_zh_a_minute(
            symbol=symbol,
            period=period,
        )

        if df.empty:
            return df

        # 标准化列名（分钟数据列名略有不同）
        col_map_minute = {
            "时间": "time",
            "开盘": "open",
            "收盘": "close",
            "最高": "high",
            "最低": "low",
            "成交量": "volume",
            "成交额": "amount",
        }
        df = _standardize_dataframe(df, col_map_minute)

        return df

    # ----------------------------------------------------------
    # 指数行情
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_index_spot(self, index_code: str = "000001") -> pd.DataFrame:
        """
        获取指数实时行情。

        入参:
            index_code: str  — 指数代码
                      "000001" = 上证指数
                      "399001" = 深证成指
                      "399006" = 创业板指
                      "000688" = 科创50

        输出:
            DataFrame 指数实时行情

        Akshare 接口:
            ak.stock_zh_index_spot_em()  → 指数实时行情
        """
        import akshare as ak

        self._logger.debug(f"拉取指数 {index_code} 实时行情")

        df = ak.stock_zh_index_spot_em()

        if df.empty:
            return df

        # 筛选指定指数
        if "代码" in df.columns:
            df = df[df["代码"] == index_code]

        index_col_map = {
            "代码": "symbol",
            "名称": "name",
            "最新价": "price",
            "涨跌幅": "change_pct",
            "涨跌额": "change_amount",
            "成交量": "volume",
            "成交额": "amount",
            "昨收": "pre_close",
            "今开": "open",
            "最高": "high",
            "最低": "low",
        }
        df = _standardize_dataframe(df, index_col_map)

        return df

    @_retry_on_failure()
    def fetch_index_daily(
        self,
        index_code: str,
        start_date: str,
        end_date: str,
    ) -> pd.DataFrame:
        """
        获取指数历史日 K 线。

        入参:
            index_code : str  — 指数代码
            start_date : str  — 开始日期
            end_date   : str  — 结束日期

        输出:
            DataFrame 指数日线数据

        Akshare 接口:
            ak.stock_zh_index_daily()  → 指数日K线
        """
        import akshare as ak

        start = start_date.replace("-", "")
        end = end_date.replace("-", "")

        self._logger.debug(f"拉取指数 {index_code} 日线: {start}~{end}")

        df = ak.stock_zh_index_daily(symbol=index_code)

        if df.empty:
            return df

        # 日期筛选
        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"])
            df = df[
                (df["date"] >= start_date.replace("-", ""))
                & (df["date"] <= end_date)
            ]

        return df

    # ----------------------------------------------------------
    # ETF 基金
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_etf_spot(self) -> pd.DataFrame:
        """
        获取全市场 ETF 基金实时行情。

        输出:
            DataFrame 包含 ETF 代码、名称、最新价、涨跌幅、成交量等

        Akshare 接口:
            ak.fund_etf_spot_em()  → 东方财富ETF实时行情
        """
        import akshare as ak

        self._logger.debug("拉取全市场ETF实时行情")

        df = ak.fund_etf_spot_em()

        etf_col_map = {
            "代码": "symbol",
            "名称": "name",
            "最新价": "price",
            "涨跌幅": "change_pct",
            "涨跌额": "change_amount",
            "成交量": "volume",
            "成交额": "amount",
            "最高": "high",
            "最低": "low",
            "今开": "open",
            "昨收": "pre_close",
        }
        df = _standardize_dataframe(df, etf_col_map)

        return df

    @_retry_on_failure()
    def fetch_etf_daily(
        self,
        symbol: str,
        start_date: str,
        end_date: str,
    ) -> pd.DataFrame:
        """
        获取 ETF 基金历史日 K 线。

        入参:
            symbol     : str  — ETF代码
            start_date : str  — 开始日期
            end_date   : str  — 结束日期

        输出:
            DataFrame ETF日K线数据

        Akshare 接口:
            ak.fund_etf_hist_em()  → ETF历史数据
        """
        import akshare as ak

        start = start_date.replace("-", "")
        end = end_date.replace("-", "")

        self._logger.debug(f"拉取ETF {symbol} 历史数据: {start}~{end}")

        df = ak.fund_etf_hist_em(
            symbol=symbol,
            period="daily",
            start_date=start,
            end_date=end,
            adjust="qfq",
        )

        df = _standardize_dataframe(df, _COLUMN_MAP_KLINE)

        if "date" in df.columns:
            df["date"] = pd.to_datetime(df["date"]).dt.strftime("%Y-%m-%d")

        return df

    # ----------------------------------------------------------
    # 基本面数据
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_financial_indicator(self, symbol: str) -> pd.DataFrame:
        """
        获取个股核心财务指标（PE/PB/ROE/营收增速等）。

        入参:
            symbol: str  — 股票代码

        输出:
            DataFrame 包含多期财务指标序列

        Akshare 接口:
            ak.stock_financial_abstract()  → 财务指标
        """
        import akshare as ak

        self._logger.debug(f"拉取 {symbol} 财务指标")

        df = ak.stock_financial_abstract(symbol=symbol)

        return df

    # ----------------------------------------------------------
    # 股票代码工具
    # ----------------------------------------------------------
    @_retry_on_failure()
    def fetch_stock_list(self) -> pd.DataFrame:
        """
        获取全市场 A 股列表（代码 + 名称 + 行业）。

        输出:
            DataFrame 包含所有A股基本信息
        """
        import akshare as ak

        self._logger.debug("拉取全市场A股列表")

        df = ak.stock_info_a_code_name()

        if df.empty:
            return df

        col_map = {
            "code": "symbol",
            "name": "name",
        }
        df = _standardize_dataframe(df, col_map, drop_extra=False)

        return df

    @_retry_on_failure()
    def fetch_industry_list(self) -> pd.DataFrame:
        """
        获取申万行业分类。

        输出:
            DataFrame 包含 symbol, industry
        """
        import akshare as ak

        self._logger.debug("拉取行业分类")

        df = ak.stock_board_industry_name_em()

        return df

    # ----------------------------------------------------------
    # 综合行情快照（供调度器快速调用）
    # ----------------------------------------------------------
    def fetch_market_snapshot(
        self,
        symbols: List[str],
        include_index: bool = True,
    ) -> Dict[str, Any]:
        """
        获取指定标的的综合行情快照。

        入参:
            symbols       : list[str]  — 标的代码列表
            include_index : bool       — 是否包含指数数据

        输出:
            {
                "timestamp": "2026-06-07 09:35:00",
                "stocks": DataFrame,          # 个股行情
                "index": DataFrame | None,    # 指数行情
            }
        """
        result = {
            "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "stocks": pd.DataFrame(),
            "index": None,
        }

        # 分离股票和ETF代码（ETF以5开头，或以510/159等开头）
        stock_symbols = [s for s in symbols if not s.startswith(("5", "15", "16"))]
        etf_symbols = [s for s in symbols if s not in stock_symbols]

        # 拉取个股行情
        if stock_symbols:
            result["stocks"] = self.fetch_realtime_spot(stock_symbols)

        # 拉取指数
        if include_index:
            try:
                result["index"] = self.fetch_index_spot("000001")  # 上证指数
            except Exception as e:
                self._logger.warning(f"拉取指数失败: {e}")

        return result


# ============================================================
# 模块自测
# ============================================================
if __name__ == "__main__":
    print("=== AkshareAdapter 自测 ===\n")

    adapter = AkshareAdapter()

    # 测试1：实时行情
    print("1. 拉取实时行情（000001 平安银行）...")
    try:
        df = adapter.fetch_realtime_spot(["000001"])
        if not df.empty:
            row = df.iloc[0]
            print(f"   代码: {row.get('symbol')}, "
                  f"名称: {row.get('name')}, "
                  f"现价: {row.get('price')}, "
                  f"涨跌幅: {row.get('change_pct')}%")
        else:
            print("   (无数据)")
    except Exception as e:
        print(f"   失败: {e}")

    # 测试2：历史日K线
    print("\n2. 拉取历史日K线（000001 近5日）...")
    try:
        from datetime import date, timedelta
        end = date.today().strftime("%Y-%m-%d")
        start = (date.today() - timedelta(days=30)).strftime("%Y-%m-%d")
        df = adapter.fetch_daily_kline("000001", start, end)
        if not df.empty:
            print(f"   获取到 {len(df)} 条日K线")
            print(f"   最近5日:")
            for _, row in df.tail(5).iterrows():
                print(f"     {row.get('date')}  O={row.get('open')}  "
                      f"C={row.get('close')}  H={row.get('high')}  "
                      f"L={row.get('low')}  V={row.get('volume')}")
        else:
            print("   (无数据)")
    except Exception as e:
        print(f"   失败: {e}")

    # 测试3：指数行情
    print("\n3. 拉取上证指数...")
    try:
        df = adapter.fetch_index_spot("000001")
        if not df.empty:
            row = df.iloc[0]
            print(f"   上证指数: {row.get('price')}, 涨跌幅: {row.get('change_pct')}%")
        else:
            print("   (无数据)")
    except Exception as e:
        print(f"   失败: {e}")

    # 测试4：ETF行情
    print("\n4. 拉取ETF行情（前5只）...")
    try:
        df = adapter.fetch_etf_spot()
        if not df.empty:
            print(f"   共 {len(df)} 只ETF，前5只:")
            for _, row in df.head(5).iterrows():
                print(f"     {row.get('symbol')} {row.get('name')} "
                      f"价格={row.get('price')} 涨跌={row.get('change_pct')}%")
        else:
            print("   (无数据)")
    except Exception as e:
        print(f"   失败: {e}")

    print("\n=== 自测完成 ===")
