# -*- coding: utf-8 -*-
"""
CrayfishQuant — 虚拟撮合清算引擎
===================================
模拟A股成交规则：限价/市价委托撮合、T+1检查、费用计算。
全本地运行，不对接任何实盘交易接口。
"""

import logging
from datetime import datetime
from decimal import Decimal, ROUND_HALF_UP
from typing import Any, Dict, List, Optional, Tuple


class OrderRequest:
    """委托请求"""
    def __init__(self, symbol: str, symbol_name: str, direction: str,
                 order_type: str = "LIMIT", price: float = 0.0,
                 volume: int = 0, strategy_name: str = "", reason: str = ""):
        self.symbol = symbol
        self.symbol_name = symbol_name
        self.direction = direction.upper()
        self.order_type = order_type.upper()
        self.price = float(price)
        self.volume = int(volume)
        self.strategy_name = strategy_name
        self.signal_reason = reason


class TradeResult:
    """成交结果"""
    def __init__(self):
        self.order_id: int = 0
        self.symbol: str = ""
        self.symbol_name: str = ""
        self.direction: str = ""
        self.price: float = 0.0
        self.volume: int = 0
        self.amount: float = 0.0
        self.commission: float = 0.0
        self.stamp_tax: float = 0.0
        self.trade_time: str = ""
        self.status: str = "FILLED"       # FILLED/REJECTED/PENDING
        self.reject_reason: str = ""
        self.net_cash_effect: float = 0.0  # 对现金的净影响


class VirtualMatcher:
    """虚拟撮合引擎

    撮合规则（A股简化模型）：
    - 限价买入：委托价 >= 卖一价 → 按卖一价成交
    - 限价卖出：委托价 <= 买一价 → 按买一价成交
    - 市价买入：按卖一价立即成交
    - 市价卖出：按买一价立即成交
    - T+1：当日买入的股票当日不可卖出
    - 涨跌停不可交易
    - 手续费万2.5（最低5元），印花税千1（仅卖出）
    """

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Matcher")

    # ----------------------------------------------------------
    # 主撮合逻辑
    # ----------------------------------------------------------
    def match(self, order: OrderRequest, market_data: Dict[str, Any],
             account_info: Dict[str, Any], positions: Dict[str, Any]) -> TradeResult:
        """撮合一个委托订单，返回成交结果"""
        result = TradeResult()
        result.symbol = order.symbol
        result.symbol_name = order.symbol_name
        result.direction = order.direction
        result.trade_time = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        # ---- 1. 涨跌停检查 ----
        if not self._check_price_limit(order, market_data, result):
            return result

        # ---- 2. T+1卖出检查 ----
        if order.direction == "SELL":
            if not self._check_t1_sell(order, positions, result):
                return result

        # ---- 3. 资金检查 ----
        if order.direction == "BUY":
            if not self._check_funds(order, account_info, market_data, result):
                return result

        # ---- 4. 持仓检查 ----
        if order.direction == "SELL":
            if not self._check_holdings(order, positions, result):
                return result

        # ---- 5. 确定成交价 ----
        fill_price = self._determine_price(order, market_data)
        if fill_price <= 0:
            result.status = "PENDING"
            result.reject_reason = "无法确定成交价（盘口无数据），挂单等待"
            return result

        result.price = fill_price
        result.volume = order.volume
        result.amount = fill_price * order.volume

        # ---- 6. 计算费用 ----
        result.commission = self._calc_commission(result.amount)
        result.stamp_tax = self._calc_stamp_tax(result.amount, order.direction)

        # ---- 7. 净现金影响 ----
        if order.direction == "BUY":
            result.net_cash_effect = -(result.amount + result.commission)
        else:
            result.net_cash_effect = result.amount - result.commission - result.stamp_tax

        self._logger.info(
            f"撮合成交: {order.symbol} {order.direction} "
            f"{result.volume}股@{result.price:.2f} "
            f"金额={result.amount:.2f} "
            f"手续费={result.commission:.2f} 印花税={result.stamp_tax:.2f}"
        )
        return result

    # ----------------------------------------------------------
    # 规则检查子方法
    # ----------------------------------------------------------
    def _check_price_limit(self, order: OrderRequest, market: Dict, result: TradeResult) -> bool:
        """涨跌停检查"""
        change_pct = market.get("change_pct", 0) or 0
        if order.direction == "BUY" and change_pct >= 9.9:
            result.status = "REJECTED"
            result.reject_reason = f"涨停({change_pct}%)，无法买入"
            self._logger.warning(result.reject_reason)
            return False
        if order.direction == "SELL" and change_pct <= -9.9:
            result.status = "REJECTED"
            result.reject_reason = f"跌停({change_pct}%)，无法卖出"
            self._logger.warning(result.reject_reason)
            return False
        return True

    def _check_t1_sell(self, order: OrderRequest, positions: Dict, result: TradeResult) -> bool:
        """T+1检查：今日买入的股票不可卖出"""
        pos = positions.get(order.symbol)
        if not pos:
            result.status = "REJECTED"
            result.reject_reason = f"无{order.symbol}持仓"
            return False
        avail = pos.get("available_volume", 0) if isinstance(pos, dict) else getattr(pos, "available_volume", 0)
        if order.volume > avail:
            locked = pos.get("locked_volume", 0) if isinstance(pos, dict) else getattr(pos, "locked_volume", 0)
            result.status = "REJECTED"
            result.reject_reason = f"可卖{avail}股，今日买入锁定{locked}股(T+1)，委托{order.volume}股"
            self._logger.warning(result.reject_reason)
            return False
        return True

    def _check_funds(self, order: OrderRequest, account: Dict, market: Dict, result: TradeResult) -> bool:
        """资金充足性检查"""
        cash = account.get("current_cash", account.get("cash", 0)) if isinstance(account, dict) else getattr(account, "current_cash", 0)
        est_price = order.price if order.price > 0 else market.get("price", market.get("close", 0)) * 1.05
        est_cost = est_price * order.volume * 1.001
        if est_cost > cash:
            result.status = "REJECTED"
            result.reject_reason = f"资金不足: 需要约{est_cost:.2f}, 可用{cash:.2f}"
            self._logger.warning(result.reject_reason)
            return False
        return True

    def _check_holdings(self, order: OrderRequest, positions: Dict, result: TradeResult) -> bool:
        """持仓数量检查"""
        pos = positions.get(order.symbol)
        if not pos:
            result.status = "REJECTED"
            result.reject_reason = f"无{order.symbol}持仓"
            return False
        total = pos.get("volume", 0) if isinstance(pos, dict) else getattr(pos, "volume", 0)
        if order.volume > total:
            result.status = "REJECTED"
            result.reject_reason = f"持仓不足: 持有{total}股, 委托{order.volume}股"
            return False
        return True

    # ----------------------------------------------------------
    # 撮合价格确定
    # ----------------------------------------------------------
    def _determine_price(self, order: OrderRequest, market: Dict) -> float:
        """确定成交价格"""
        if order.order_type == "MARKET" or order.price <= 0:
            if order.direction == "BUY":
                ask = market.get("ask1") or market.get("ask1_price") or market.get("price")
                return float(ask) if ask else 0
            else:
                bid = market.get("bid1") or market.get("bid1_price") or market.get("price")
                return float(bid) if bid else 0

        if order.direction == "BUY":
            ask = market.get("ask1") or market.get("ask1_price") or market.get("price") or 99999
            if order.price >= float(ask):
                return float(ask)
            return 0  # 未成交，挂单

        else:
            bid = market.get("bid1") or market.get("bid1_price") or market.get("price") or 0
            if order.price <= float(bid):
                return float(bid)
            return 0  # 未成交，挂单

    # ----------------------------------------------------------
    # 费用计算
    # ----------------------------------------------------------
    def _calc_commission(self, amount: float, rate: float = 0.00025, minimum: float = 5.0) -> float:
        """计算手续费：万2.5，最低5元"""
        fee = amount * rate
        return max(fee, minimum)

    def _calc_stamp_tax(self, amount: float, direction: str, rate: float = 0.001) -> float:
        """计算印花税：千1，仅卖出收取"""
        if direction.upper() == "SELL":
            return amount * rate
        return 0.0
