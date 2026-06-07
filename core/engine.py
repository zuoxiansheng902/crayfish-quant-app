# -*- coding: utf-8 -*-
"""
CrayfishQuant — Backtrader 策略引擎
======================================
管理 Backtrader Cerebro 实例，加载策略，执行实时或回测计算。
"""

import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional, Type
import backtrader as bt
import pandas as pd

from data.akshare_adapter import AkshareAdapter
from data.backtrader_feed import LiveDataFeed, create_live_datafeed
from data.data_cache import get_data_cache
from data.database import get_db
from data.models import Signal as SignalModel


class CrayfishEngine:
    """策略引擎：管理Backtrader Cerebro实例"""

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Engine")
        self._adapter = AkshareAdapter()
        self._cache = get_data_cache()
        self._cerebros: Dict[str, bt.Cerebro] = {}
        self._feeds: Dict[str, LiveDataFeed] = {}
        self._strategies_info: Dict[str, list] = {}
        self._cash: float = 100000.0
        self._running: bool = False
        self._commission_rate: float = 0.00025
        self._signals_buffer: list = []

    # ========== 初始化 ==========
    def initialize(self, symbols: List[str], strategies: List[Dict],
                  initial_cash: float = 100000.0, preload_days: int = 60,
                  commission_rate: float = 0.00025) -> bool:
        """初始化引擎

        strategies: [{"class": StrategyClass, "params": {...}, "enabled": bool}, ...]
        """
        self._cash = initial_cash
        self._commission_rate = commission_rate
        self._signals_buffer = []

        for symbol in symbols:
            if not self._init_for_symbol(symbol, strategies, preload_days):
                self._logger.error(f"初始化 {symbol} 失败")
                return False

        self._logger.info(f"引擎初始化完成: {len(symbols)}个标的, {len(strategies)}个策略")
        return True

    def _init_for_symbol(self, symbol: str, strategies: List[Dict], preload_days: int) -> bool:
        """为单个标的初始化Cerebro"""
        try:
            cerebro = bt.Cerebro()
            cerebro.broker.setcash(self._cash)
            cerebro.broker.setcommission(commission=self._commission_rate)

            # 加载历史K线
            end = datetime.now().strftime("%Y-%m-%d")
            start = (datetime.now() - timedelta(days=preload_days + 30)).strftime("%Y-%m-%d")
            df = self._cache.load_kline(symbol, start, end)

            if df.empty or len(df) < 10:
                # 缓存无数据，从网络拉取
                df = self._adapter.fetch_daily_kline(symbol, start, end)
                if not df.empty:
                    self._cache.save_kline(symbol, df)

            if df.empty:
                self._logger.warning(f"{symbol} 无历史K线数据")
                return False

            # 创建实时DataFeed
            feed = create_live_datafeed(symbol, df, preload_days=preload_days)
            cerebro.adddata(feed)
            self._feeds[symbol] = feed

            # 添加启用的策略
            symbol_strategies = []
            for s in strategies:
                if s.get("enabled", True):
                    cerebro.addstrategy(s["class"], **s.get("params", {}))
                    symbol_strategies.append(s["class"].__name__)

            self._strategies_info[symbol] = symbol_strategies
            self._cerebros[symbol] = cerebro

            self._logger.info(f"{symbol}: 加载{len(df)}条K线, 策略={symbol_strategies}")
            return True
        except Exception as e:
            self._logger.error(f"初始化{ symbol}失败: {e}")
            return False

    # ========== 策略执行周期 ==========
    def run_cycle(self, market_data: Dict[str, Any]) -> List[Dict]:
        """执行一轮策略计算，行情驱动"""
        self._signals_buffer = []

        for symbol, cerebro in self._cerebros.items():
            try:
                # 追加最新行情到DataFeed
                feed = self._feeds.get(symbol)
                if feed:
                    spot = market_data.get("stocks", {})
                    if isinstance(spot, pd.DataFrame) and not spot.empty:
                        row = spot[spot.get("symbol") == symbol]
                        if not row.empty:
                            bar = {
                                "date": datetime.now().strftime("%Y-%m-%d"),
                                "open": float(row.iloc[0].get("open", row.iloc[0].get("price", 0))),
                                "high": float(row.iloc[0].get("high", row.iloc[0].get("price", 0))),
                                "low": float(row.iloc[0].get("low", row.iloc[0].get("price", 0))),
                                "close": float(row.iloc[0].get("price", 0)),
                                "volume": float(row.iloc[0].get("volume", 0)),
                            }
                            feed.append_bar(bar)

                # 运行Cerebro一步
                cerebro.run()

                # 提取信号
                self._extract_signals(symbol, cerebro)

            except Exception as e:
                self._logger.error(f"运行{symbol}策略周期失败: {e}")

        return self._signals_buffer

    def _extract_signals(self, symbol: str, cerebro: bt.Cerebro):
        """从Cerebro中提取策略信号"""
        strategies = cerebro.strats
        if not strategies:
            return
        for i, strat in enumerate(strategies):
            try:
                strat_name = strat.__class__.__name__
                # 从策略的lines中获取最新信号
                lines = strat.lines
                if hasattr(lines, "buy_signal") and lines.buy_signal[0] > 0:
                    self._signals_buffer.append({
                        "symbol": symbol, "direction": "BUY",
                        "signal_type": "OPEN",
                        "price": float(self._feeds[symbol].get_latest_bar()["close"]),
                        "volume": 100,
                        "strategy_name": strat_name,
                        "signal_reason": f"{strat_name} 买入信号",
                        "confidence": 0.7,
                    })
                if hasattr(lines, "sell_signal") and lines.sell_signal[0] > 0:
                    self._signals_buffer.append({
                        "symbol": symbol, "direction": "SELL",
                        "signal_type": "CLOSE",
                        "price": float(self._feeds[symbol].get_latest_bar()["close"]),
                        "volume": 100,
                        "strategy_name": strat_name,
                        "signal_reason": f"{strat_name} 卖出信号",
                        "confidence": 0.7,
                    })
            except Exception as e:
                self._logger.debug(f"提取{strat.__class__.__name__}信号跳过: {e}")

    # ========== 回测模式 ==========
    def run_backtest(self, symbol: str, strategy_class, start: str, end: str,
                    params: dict = None, cash: float = 100000.0) -> Dict:
        """运行单标的回测"""
        cerebro = bt.Cerebro()
        cerebro.broker.setcash(cash)
        cerebro.broker.setcommission(commission=self._commission_rate)

        df = self._cache.load_kline(symbol, start, end)
        if df.empty:
            df = self._adapter.fetch_daily_kline(symbol, start, end)

        if df.empty:
            return {"error": "无数据"}

        df["datetime"] = pd.to_datetime(df["date"])
        df.set_index("datetime", inplace=True)
        data = bt.feeds.PandasData(dataname=df)
        cerebro.adddata(data)

        kwargs = params or {}
        cerebro.addstrategy(strategy_class, **kwargs)
        cerebro.addanalyzer(bt.analyzers.SharpeRatio, _name="sharpe", riskfreerate=0.03)
        cerebro.addanalyzer(bt.analyzers.DrawDown, _name="drawdown")
        cerebro.addanalyzer(bt.analyzers.Returns, _name="returns")

        start_value = cerebro.broker.getvalue()
        results = cerebro.run()
        end_value = cerebro.broker.getvalue()

        strat = results[0]
        sharpe = strat.analyzers.sharpe.get_analysis()
        dd = strat.analyzers.drawdown.get_analysis()
        ret = strat.analyzers.returns.get_analysis()

        return {
            "symbol": symbol,
            "start_value": start_value,
            "end_value": end_value,
            "return_pct": (end_value - start_value) / start_value * 100,
            "sharpe": sharpe.get("sharperatio", 0) or 0,
            "max_drawdown": dd.get("max", {}).get("drawdown", 0) or 0,
            "strategy": strategy_class.__name__,
        }

    # ========== 状态控制 ==========
    @property
    def is_running(self) -> bool:
        return self._running

    def get_feeds(self) -> Dict[str, LiveDataFeed]:
        return self._feeds

    def stop(self):
        self._running = False
        self._logger.info("引擎已停止")
