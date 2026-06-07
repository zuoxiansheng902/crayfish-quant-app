# -*- coding: utf-8 -*-
"""
CrayfishQuant — 内置策略库
============================
所有策略继承 Backtrader.Strategy，在 next() 中产生买卖信号。
"""

import backtrader as bt


class BaseStrategy(bt.Strategy):
    """策略基类：统一日志、信号输出"""
    def log(self, txt, dt=None):
        dt = dt or self.datas[0].datetime.date(0)
        print(f"[{dt.isoformat()}] {txt}")

    def notify_order(self, order):
        if order.status in [order.Completed]:
            if order.isbuy():
                self.log(f"买入成交: {order.executed.price:.2f}")
            else:
                self.log(f"卖出成交: {order.executed.price:.2f}")
        elif order.status in [order.Canceled, order.Margin, order.Rejected]:
            self.log(f"订单失败: {order.getstatusname()}")


class SMACrossStrategy(BaseStrategy):
    """
    双均线交叉策略
    快线上穿慢线 → 买入信号
    快线下穿慢线 → 卖出信号
    """
    params = (
        ("fast_period", 5),
        ("slow_period", 20),
    )

    def __init__(self):
        self.sma_fast = bt.indicators.SMA(self.data.close, period=self.p.fast_period)
        self.sma_slow = bt.indicators.SMA(self.data.close, period=self.p.slow_period)
        self.crossover = bt.indicators.CrossOver(self.sma_fast, self.sma_slow)
        self.order = None

    def next(self):
        if self.order:
            return
        if not self.position:
            if self.crossover > 0:
                self.order = self.buy(size=100)
                self.log(f"双均线金叉买入信号 fast={self.p.fast_period} slow={self.p.slow_period}")
        else:
            if self.crossover < 0:
                self.order = self.sell(size=self.position.size)
                self.log(f"双均线死叉卖出信号")


class MACDStrategy(BaseStrategy):
    """
    MACD 金叉死叉策略
    DIF上穿DEA → 买入
    DIF下穿DEA → 卖出
    """
    params = (
        ("fast_period", 12),
        ("slow_period", 26),
        ("signal_period", 9),
    )

    def __init__(self):
        self.macd = bt.indicators.MACD(
            self.data.close,
            period_me1=self.p.fast_period,
            period_me2=self.p.slow_period,
            period_signal=self.p.signal_period,
        )
        self.crossover = bt.indicators.CrossOver(self.macd.macd, self.macd.signal)
        self.order = None

    def next(self):
        if self.order:
            return
        if not self.position:
            if self.crossover > 0:
                self.order = self.buy(size=100)
                self.log(f"MACD金叉买入信号")
        else:
            if self.crossover < 0:
                self.order = self.sell(size=self.position.size)
                self.log(f"MACD死叉卖出信号")


class BollingerStrategy(BaseStrategy):
    """
    布林带策略
    价格跌破下轨 → 买入
    价格突破上轨 → (若持仓)卖出
    """
    params = (
        ("period", 20),
        ("devfactor", 2.0),
    )

    def __init__(self):
        self.boll = bt.indicators.BollingerBands(
            self.data.close,
            period=self.p.period,
            devfactor=self.p.devfactor,
        )
        self.order = None

    def next(self):
        if self.order:
            return
        if not self.position:
            if self.data.close[0] < self.boll.lines.bot[0]:
                self.order = self.buy(size=100)
                self.log(f"布林带下轨买入信号 close={self.data.close[0]:.2f}")
        else:
            if self.data.close[0] > self.boll.lines.top[0]:
                self.order = self.sell(size=self.position.size)
                self.log(f"布林带上轨卖出信号 close={self.data.close[0]:.2f}")


class VolumeBreakStrategy(BaseStrategy):
    """
    放量突破策略
    成交量放大N倍 + 价格突破M日最高价 → 买入
    价格跌破M日最低价 → 卖出
    """
    params = (
        ("breakout_period", 20),
        ("volume_factor", 1.5),
    )

    def __init__(self):
        self.highest = bt.indicators.Highest(self.data.high, period=self.p.breakout_period)
        self.lowest = bt.indicators.Lowest(self.data.low, period=self.p.breakout_period)
        self.avg_vol = bt.indicators.SMA(self.data.volume, period=20)
        self.order = None

    def next(self):
        if self.order:
            return
        vol_ratio = self.data.volume[0] / self.avg_vol[0] if self.avg_vol[0] > 0 else 0
        if not self.position:
            if self.data.close[0] > self.highest[-1] and vol_ratio > self.p.volume_factor:
                self.order = self.buy(size=100)
                self.log(f"放量突破买入: vol_ratio={vol_ratio:.1f}")
        else:
            if self.data.close[0] < self.lowest[-1]:
                self.order = self.sell(size=self.position.size)
                self.log(f"跌破支撑卖出")


class GridIndexStrategy(BaseStrategy):
    """
    指数基金网格交易策略
    在基准价上下各设N档网格，跌到档位买入，涨到档位卖出。
    适合ETF指数基金。
    """
    params = (
        ("base_price", None),     # 基准价（会自动取初始价格）
        ("grid_count", 5),
        ("grid_step_pct", 0.02),  # 每档2%
        ("shares_per_grid", 100),
    )

    def __init__(self):
        self.base_price = self.p.base_price or self.data.close[0]
        self.levels = []
        for i in range(-self.p.grid_count, self.p.grid_count + 1):
            if i == 0:
                continue
            price = self.base_price * (1 + i * self.p.grid_step_pct)
            action = "BUY" if i < 0 else "SELL"
            self.levels.append({"price": price, "action": action, "filled": False})
        self.order = None
        self._last_action = None

    def next(self):
        if self.order:
            return
        current = self.data.close[0]
        for level in self.levels:
            if level["filled"]:
                continue
            if level["action"] == "BUY" and current <= level["price"]:
                self.order = self.buy(size=self.p.shares_per_grid)
                level["filled"] = True
                self.log(f"网格买入 {current:.2f} <= {level['price']:.2f}")
                break
            elif level["action"] == "SELL" and current >= level["price"] and self.position:
                sell_size = min(self.p.shares_per_grid, self.position.size)
                if sell_size > 0:
                    self.order = self.sell(size=sell_size)
                    level["filled"] = True
                    self.log(f"网格卖出 {current:.2f} >= {level['price']:.2f}")
                    break
