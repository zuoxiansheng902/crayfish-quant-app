# -*- coding: utf-8 -*-
"""
CrayfishQuant — 风控管理模块
===============================
订单前置风控检查 + 持仓止损监控 + 风控事件日志。
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional, Tuple


class RiskCheckResult:
    """风控检查结果"""
    def __init__(self):
        self.passed: bool = True
        self.block_reason: str = ""
        self.alerts: List[Dict] = []


class RiskManager:
    """风控管理器"""

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Risk")
        self._params: Dict[str, Any] = {}

    def set_params(self, params: Dict[str, Any]):
        """设置风控参数"""
        self._params = {
            "max_position_pct": params.get("max_position_pct", 0.30),
            "max_total_position_pct": params.get("max_total_position_pct", 0.80),
            "max_daily_loss": params.get("max_daily_loss", 5000.0),
            "stop_loss_pct": params.get("stop_loss_pct", 0.05),
            "stop_profit_pct": params.get("stop_profit_pct", 0.15),
            "max_consecutive_losses": params.get("max_consecutive_losses", 5),
            "blacklist_keywords": params.get("blacklist_keywords", ["ST", "*ST"]),
        }

    # ========== 订单前置风控 ==========
    def pre_order_check(self, order: Any, account: Dict,
                        positions: List[Dict]) -> RiskCheckResult:
        """
        下单前风控检查。
        order可传dict或OrderRequest对象
        """
        result = RiskCheckResult()

        symbol = order.get("symbol", "") if isinstance(order, dict) else getattr(order, "symbol", "")
        name = order.get("symbol_name", symbol) if isinstance(order, dict) else getattr(order, "symbol_name", symbol)
        direction = order.get("direction", "") if isinstance(order, dict) else getattr(order, "direction", "")
        volume = order.get("volume", 0) if isinstance(order, dict) else getattr(order, "volume", 0)
        price = order.get("price", 0) if isinstance(order, dict) else getattr(order, "price", 0)
        est_amount = price * volume if price > 0 else 0

        total_value = account.get("total_value", 0)
        cash = account.get("current_cash", 0)

        # 1. ST股黑名单
        keywords = self._params.get("blacklist_keywords", [])
        for kw in keywords:
            if kw in name:
                result.passed = False
                result.block_reason = f"黑名单过滤: {name}(含{kw})"
                self._log_event("BLACKLIST", "WARNING", result.block_reason, symbol=symbol)
                return result

        # 2. 可用资金检查（买入方向）
        if direction.upper() == "BUY":
            if est_amount > 0 and est_amount * 1.01 > cash:
                result.passed = False
                result.block_reason = f"资金不足: 需要约{est_amount:.2f}, 可用{cash:.2f}"
                return result

        # 3. 单票仓位上限
        pos_pct_limit = self._params.get("max_position_pct", 0.30)
        for pos in positions:
            if pos.get("symbol") == symbol:
                mv = pos.get("market_value", 0) or 0
                current_pct = mv / total_value if total_value > 0 else 0
                new_pct = (mv + est_amount) / total_value if total_value > 0 else 0
                if direction.upper() == "BUY" and new_pct > pos_pct_limit:
                    result.passed = False
                    result.block_reason = f"单票仓位超限: {new_pct*100:.1f}% > {pos_pct_limit*100:.0f}%"
                    self._log_event("POSITION_LIMIT", "WARNING", result.block_reason, symbol=symbol)
                    return result

        # 4. 总仓位上限
        total_limit = self._params.get("max_total_position_pct", 0.80)
        pos_mv = sum(p.get("market_value", 0) or 0 for p in positions)
        total_pct = (pos_mv + est_amount) / total_value if total_value > 0 else 0
        if direction.upper() == "BUY" and total_pct > total_limit:
            result.passed = False
            result.block_reason = f"总仓位超限: {total_pct*100:.1f}% > {total_limit*100:.0f}%"
            self._log_event("TOTAL_LIMIT", "WARNING", result.block_reason)
            return result

        return result

    # ========== 持仓止损监控 ==========
    def monitor_positions(self, positions: List[Dict]) -> List[Dict]:
        """监控持仓，返回触发止损/止盈的列表"""
        alerts = []
        stop_loss = self._params.get("stop_loss_pct", 0.05)
        stop_profit = self._params.get("stop_profit_pct", 0.15)

        for pos in positions:
            if pos.get("volume", 0) <= 0:
                continue
            cost = pos.get("avg_cost", 0)
            price = pos.get("current_price", cost)
            if cost <= 0:
                continue

            pnl_pct = (price - cost) / cost

            if pnl_pct <= -stop_loss:
                alerts.append({
                    "symbol": pos["symbol"],
                    "name": pos.get("name", ""),
                    "type": "STOP_LOSS",
                    "pnl_pct": round(pnl_pct * 100, 2),
                    "reason": f"止损触发: 亏损{abs(pnl_pct)*100:.1f}% >= {stop_loss*100:.0f}%",
                    "action": "SELL",
                })
                self._log_event("STOP_LOSS", "CRITICAL",
                    f"{pos['symbol']} 止损触发: {pnl_pct*100:.1f}%", symbol=pos["symbol"])

            elif pnl_pct >= stop_profit:
                alerts.append({
                    "symbol": pos["symbol"],
                    "name": pos.get("name", ""),
                    "type": "STOP_PROFIT",
                    "pnl_pct": round(pnl_pct * 100, 2),
                    "reason": f"止盈触发: 盈利{pnl_pct*100:.1f}% >= {stop_profit*100:.0f}%",
                    "action": "SELL",
                })
                self._log_event("STOP_PROFIT", "INFO",
                    f"{pos['symbol']} 止盈触发: +{pnl_pct*100:.1f}%", symbol=pos["symbol"])

        return alerts

    def _log_event(self, event_type: str, level: str, description: str, symbol: str = ""):
        """记录风控事件到数据库"""
        try:
            from data.database import get_db
            from data.models import RiskEvent
            db = get_db()
            session = db.get_session()
            event = RiskEvent(
                account_id=1, event_type=event_type, event_level=level,
                description=description, related_symbol=symbol,
            )
            session.add(event)
            session.commit()
            session.close()
        except Exception:
            pass

        if level == "CRITICAL":
            self._logger.critical(description)
        elif level == "WARNING":
            self._logger.warning(description)
        else:
            self._logger.info(description)
