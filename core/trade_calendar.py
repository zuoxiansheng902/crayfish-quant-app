# -*- coding: utf-8 -*-
"""
CrayfishQuant — 交易日历工具模块
==================================
判断 A 股市场的交易日/非交易日，识别盘中交易时段。
用于调度模块决定是否执行策略计算。

数据来源:
  1. akshare.tool_trade_date_hist_sina() — 新浪财经交易日历（主力）
  2. 内置假日硬编码表 — akshare 不可用时的降级方案

pip 依赖:
  pip install akshare

注意:
  本模块仅从公开数据源拉取交易日历，不上传任何数据。
"""

from datetime import date, datetime, time, timedelta
from typing import Optional, Tuple
import logging

# ============================================================
# 模块常量
# ============================================================
# A 股交易时段（北京时间）
_MORNING_OPEN  = time(9, 30)   # 上午连续竞价开始
_MORNING_CLOSE = time(11, 30)  # 上午收盘
_AFTER_OPEN    = time(13, 0)   # 下午开盘
_AFTER_CLOSE   = time(15, 0)   # 下午收盘

# 集合竞价时段（仅监控，不做交易判断）
_AUCTION_OPEN  = time(9, 15)
_AUCTION_CLOSE = time(9, 25)

# ============================================================
# 内置交易日历降级数据
# ============================================================
# 2025-2026 年 A 股法定节假日（非交易日）
# 当 akshare 不可用时，使用此硬编码表兜底
_HARDCODED_HOLIDAYS: set[str] = set()

def _init_hardcoded_holidays():
    """初始化内置节假日列表（硬编码降级方案）"""
    holidays = [
        # ==== 2025 年 ====
        # 元旦
        "2025-01-01",
        # 春节
        "2025-01-28", "2025-01-29", "2025-01-30", "2025-01-31",
        "2025-02-03", "2025-02-04",
        # 清明节
        "2025-04-04", "2025-04-07",
        # 劳动节
        "2025-05-01", "2025-05-02", "2025-05-05",
        # 端午节
        "2025-06-02",
        # 中秋节+国庆节
        "2025-10-01", "2025-10-02", "2025-10-03",
        "2025-10-06", "2025-10-07", "2025-10-08",

        # ==== 2026 年（预估，待官方公布后更新）====
        # 元旦
        "2026-01-01", "2026-01-02",
        # 春节（预估：2026-02-17 除夕）
        "2026-02-16", "2026-02-17", "2026-02-18", "2026-02-19",
        "2026-02-20", "2026-02-23",
        # 清明节
        "2026-04-06",
        # 劳动节
        "2026-05-01", "2026-05-04", "2026-05-05",
        # 端午节
        "2026-05-25",
        # 国庆节
        "2026-10-01", "2026-10-02", "2026-10-05", "2026-10-06", "2026-10-07",
    ]
    _HARDCODED_HOLIDAYS.update(holidays)


# 模块加载时初始化
_init_hardcoded_holidays()


# ============================================================
# 交易日历类
# ============================================================
class TradeCalendar:
    """
    A 股交易日历管理器

    功能:
      - 判断指定日期是否为交易日
      - 判断当前时间是否在交易时段
      - 判断集合竞价/连续竞价时段

    使用示例:
        cal = TradeCalendar()
        cal.initialize()          # 加载交易日历
        cal.is_trading_day()      # 今天是否交易日
        cal.is_trading_hours()    # 现在是否交易时段
    """

    def __init__(self):
        self._trading_days: set[str] = set()     # 交易日集合 {"YYYY-MM-DD"}
        self._initialized: bool = False
        self._data_source: str = "unknown"       # "akshare" | "hardcoded"
        self._logger = logging.getLogger("CrayfishQuant.TradeCalendar")

    # ----------------------------------------------------------
    # 初始化
    # ----------------------------------------------------------
    def initialize(self, year: Optional[int] = None) -> bool:
        """
        加载交易日历数据。

        入参:
            year: int | None  — 加载指定年份的交易日，不传则加载当前±1年范围

        输出:
            bool — 加载成功返回 True，失败返回 False
        """
        # --- 尝试从 akshare 获取 ---
        try:
            self._load_from_akshare(year)
            self._data_source = "akshare"
            self._initialized = True
            self._logger.info(
                f"交易日历加载成功 (来源: akshare, {len(self._trading_days)} 个交易日)"
            )
            return True
        except Exception as e:
            self._logger.warning(f"从 akshare 加载交易日历失败: {e}，回退到内置数据")

        # --- 降级：使用硬编码节假日 + 周末判断 ---
        self._data_source = "hardcoded"
        self._initialized = True
        self._logger.info(f"交易日历加载成功 (来源: 硬编码降级)")
        return True

    def _load_from_akshare(self, year: Optional[int] = None):
        """
        从 akshare 获取交易日历。

        akshare.tool_trade_date_hist_sina() 返回全量历史交易日列表。
        我们提取所需年份范围内的数据。
        """
        try:
            import akshare as ak
        except ImportError:
            raise ImportError("请安装 akshare: pip install akshare")

        df = ak.tool_trade_date_hist_sina()

        # akshare 返回列名可能是 'trade_date'，统一处理
        date_col = None
        for col in ["trade_date", "TradeDate", "日期"]:
            if col in df.columns:
                date_col = col
                break

        if date_col is None:
            self._logger.warning("akshare 交易日历返回格式异常，回退到硬编码")
            raise ValueError("无法解析交易日历列名")

        # 转换成字符串集合
        for _, row in df.iterrows():
            d = row[date_col]
            if hasattr(d, "strftime"):
                date_str = d.strftime("%Y-%m-%d")
            else:
                date_str = str(d)[:10]
            self._trading_days.add(date_str)

        self._logger.debug(
            f"akshare 返回 {len(self._trading_days)} 个交易日"
        )

    # ----------------------------------------------------------
    # 交易日判断
    # ----------------------------------------------------------
    def is_trading_day(self, check_date: Optional[date] = None) -> bool:
        """
        判断指定日期是否为 A 股交易日。

        入参:
            check_date: date | None  — 要检查的日期，None 则为今天

        输出:
            bool — True 表示交易日
        """
        if check_date is None:
            check_date = date.today()

        date_str = check_date.strftime("%Y-%m-%d")

        # 策略1：如果 akshare 数据可用，直接查表
        if self._initialized and self._data_source == "akshare":
            return date_str in self._trading_days

        # 策略2：硬编码节假日 + 周末排除
        # 周六、周日不是交易日
        if check_date.weekday() >= 5:  # 5=周六, 6=周日
            return False

        # 排除硬编码假日
        if date_str in _HARDCODED_HOLIDAYS:
            return False

        return True

    # ----------------------------------------------------------
    # 交易时段判断
    # ----------------------------------------------------------
    def is_trading_hours(self, check_time: Optional[datetime] = None) -> bool:
        """
        判断当前时间是否在 A 股连续竞价时段（9:30-11:30, 13:00-15:00）。

        入参:
            check_time: datetime | None  — 要检查的时间，None 则为当前时间

        输出:
            bool — True 表示交易时段
        """
        if check_time is None:
            check_time = datetime.now()

        t = check_time.time()

        # 上午连续竞价：09:30 - 11:30
        if _MORNING_OPEN <= t <= _MORNING_CLOSE:
            return True

        # 下午连续竞价：13:00 - 15:00
        if _AFTER_OPEN <= t <= _AFTER_CLOSE:
            return True

        return False

    def is_auction_time(self, check_time: Optional[datetime] = None) -> bool:
        """
        判断当前是否在集合竞价时段（9:15-9:25）。

        注：集合竞价期间仅监控行情，不做交易判断。
        """
        if check_time is None:
            check_time = datetime.now()

        t = check_time.time()
        return _AUCTION_OPEN <= t <= _AUCTION_CLOSE

    def is_market_open_today(self) -> bool:
        """判断今天是否开盘（是交易日且尚在交易时段或之前）"""
        if not self.is_trading_day():
            return False
        now = datetime.now()
        return now.time() <= _AFTER_CLOSE

    # ----------------------------------------------------------
    # 辅助方法
    # ----------------------------------------------------------
    def get_trading_status(self) -> Tuple[str, str]:
        """
        获取当前交易状态摘要。

        输出:
            (status_code, status_text)
            status_code: "TRADING" | "AUCTION" | "CLOSED_TODAY" | "HOLIDAY"
        """
        now = datetime.now()

        if not self.is_trading_day():
            return ("HOLIDAY", "今日休市")

        if self.is_trading_hours(now):
            return ("TRADING", "交易中")

        if self.is_auction_time(now):
            return ("AUCTION", "集合竞价")

        return ("CLOSED_TODAY", "今日已收盘")

    def get_previous_trading_day(self, from_date: Optional[date] = None) -> date:
        """获取最近一个交易日"""
        if from_date is None:
            from_date = date.today()

        # 最多往前回溯 10 天
        for i in range(1, 11):
            check = from_date - timedelta(days=i)
            if self.is_trading_day(check):
                return check

        # 极端情况：回退到上周五
        return from_date - timedelta(days=3)

    def get_next_trading_day(self, from_date: Optional[date] = None) -> date:
        """获取下一个交易日"""
        if from_date is None:
            from_date = date.today()

        for i in range(1, 11):
            check = from_date + timedelta(days=i)
            if self.is_trading_day(check):
                return check

        return from_date + timedelta(days=3)

    @property
    def is_initialized(self) -> bool:
        return self._initialized

    @property
    def data_source(self) -> str:
        return self._data_source

    @property
    def trading_day_count(self) -> int:
        return len(self._trading_days)


# ============================================================
# 全局单例
# ============================================================
_calendar_instance: Optional[TradeCalendar] = None


def get_trade_calendar() -> TradeCalendar:
    """获取全局交易日历单例（懒加载，首次调用时自动初始化）"""
    global _calendar_instance
    if _calendar_instance is None:
        _calendar_instance = TradeCalendar()
        _calendar_instance.initialize()
    return _calendar_instance


# ============================================================
# 模块自测
# ============================================================
if __name__ == "__main__":
    cal = TradeCalendar()
    cal.initialize()

    today = date.today()
    now = datetime.now()

    print(f"=== 交易日历自测 ===")
    print(f"数据来源: {cal.data_source}")
    print(f"交易日数量: {cal.trading_day_count}")
    print(f"今天 ({today}): {'交易日' if cal.is_trading_day() else '非交易日'}")
    print(f"当前 ({now.time()}): {'交易时段' if cal.is_trading_hours() else '非交易时段'}")
    print(f"交易状态: {cal.get_trading_status()}")
    print(f"上一交易日: {cal.get_previous_trading_day()}")
    print(f"下一交易日: {cal.get_next_trading_day()}")
