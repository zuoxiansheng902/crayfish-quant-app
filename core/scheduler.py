# -*- coding: utf-8 -*-
"""
CrayfishQuant — 全自动调度模块
=================================
APP启动后自动运行，按行情触发策略→下单→撮合→清算全流程。
全程无需人工手动干预确认。
"""

import logging
import threading
import time
from datetime import datetime, date as dt_date
from typing import Any, Dict, List, Optional

from core.trade_calendar import get_trade_calendar
from core.config import get_config
from core.matcher import VirtualMatcher, OrderRequest, TradeResult
from core.account import AccountManager
from core.risk import RiskManager, RiskCheckResult
from core.engine import CrayfishEngine
from core.reporter import Reporter
from data.akshare_adapter import AkshareAdapter
from data.database import get_db
from data.models import Signal as SignalModel


class Scheduler:
    """全自动交易调度器——APP启动即开始运行"""

    STATE_STOPPED = "STOPPED"
    STATE_RUNNING = "RUNNING"
    STATE_PAUSED = "PAUSED"

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Scheduler")
        self._calendar = get_trade_calendar()
        self._config = get_config()
        self._adapter = AkshareAdapter()
        self._matcher = VirtualMatcher()
        self._account = AccountManager()
        self._risk = RiskManager()
        self._engine = CrayfishEngine()
        self._reporter = Reporter()

        self._state: str = self.STATE_STOPPED
        self._thread: Optional[threading.Thread] = None
        self._account_id: int = 1
        self._symbols: List[str] = []
        self._polling_interval: int = 60
        self._on_ui_update: Optional[callable] = None  # UI回调

        # 当日统计
        self._daily_trades: List[Dict] = []
        self._last_error: str = ""

    # ========== 启动/停止 ==========
    def start(self, account_id: int = 1, symbols: List[str] = None,
             strategies: List[Dict] = None,
             on_ui_update: callable = None) -> bool:
        """启动调度器"""
        if self._state == self.STATE_RUNNING:
            self._logger.warning("调度器已在运行中")
            return False

        self._account_id = account_id
        self._symbols = symbols or self._config.get("strategy.symbols", ["000001"])
        self._polling_interval = self._config.get("schedule.polling_interval", 60)
        self._on_ui_update = on_ui_update

        # 风控参数
        risk_params = self._config.get("risk", {})
        self._risk.set_params(risk_params)

        # 初始化账户（确保存在）
        acc = self._account.get_account(account_id)
        if acc is None:
            self._account.create_account(initial_capital=self._config.get("account.initial_capital", 100000.0))

        # 初始化交易日历
        if not self._calendar.is_initialized:
            self._calendar.initialize()

        # 初始化策略引擎
        if strategies:
            preload_days = self._config.get("schedule.preload_days", 60)
            cash = self._config.get("account.initial_capital", 100000.0)
            commission = self._config.get("account.commission_rate", 0.00025)
            if not self._engine.initialize(self._symbols, strategies, cash, preload_days, commission):
                self._logger.error("引擎初始化失败")
                return False

        self._state = self.STATE_RUNNING
        self._thread = threading.Thread(target=self._run_loop, daemon=True, name="Scheduler")
        self._thread.start()

        self._logger.info(f"调度器启动: account={account_id}, symbols={self._symbols}")
        self._notify_ui({"type": "status", "status": "running"})
        return True

    def stop(self):
        """停止调度器"""
        self._state = self.STATE_STOPPED
        self._engine.stop()
        self._logger.info("调度器已停止")
        self._notify_ui({"type": "status", "status": "stopped"})

    def pause(self):
        self._state = self.STATE_PAUSED
        self._notify_ui({"type": "status", "status": "paused"})

    def resume(self):
        self._state = self.STATE_RUNNING
        self._notify_ui({"type": "status", "status": "running"})

    # ========== 主循环 ==========
    def _run_loop(self):
        """调度主循环——后台线程运行"""
        self._logger.info("调度主循环开始")
        close_done = False  # 当日收盘处理是否已完成

        while self._state != self.STATE_STOPPED:
            try:
                if self._state == self.STATE_PAUSED:
                    time.sleep(5)
                    continue

                # ---- 判断交易日 ----
                if not self._calendar.is_trading_day():
                    self._notify_ui({"type": "market_status", "status": "holiday", "text": "今日休市"})
                    time.sleep(300)  # 非交易日每5分钟检查
                    close_done = False
                    continue

                # ---- 判断交易时段 ----
                if not self._calendar.is_trading_hours():
                    self._notify_ui({"type": "market_status", "status": "closed", "text": "非交易时段"})

                    # 收盘后处理（仅执行一次）
                    if not close_done and datetime.now().time() >= self._calendar._AFTER_CLOSE:
                        self._on_market_close()
                        close_done = True

                    time.sleep(60)
                    continue

                # ---- 交易时段处理 ----
                close_done = False
                self._notify_ui({"type": "market_status", "status": "trading", "text": "交易中"})
                self._trading_cycle()

                # 等待下一轮
                time.sleep(self._polling_interval)

            except Exception as e:
                self._logger.error(f"调度循环异常: {e}")
                self._last_error = str(e)
                time.sleep(30)

    def _trading_cycle(self):
        """一次完整的交易轮询周期"""
        self._logger.debug("--- 交易周期开始 ---")

        # 1. 拉取行情
        snapshot = self._adapter.fetch_market_snapshot(self._symbols)
        self._notify_ui({"type": "market_update", "data": snapshot})

        # 2. 更新持仓价格
        stocks = snapshot.get("stocks")
        if stocks is not None and not stocks.empty:
            price_map = {}
            for _, row in stocks.iterrows():
                sym = row.get("symbol", "")
                price = row.get("price", 0)
                if sym and price:
                    price_map[sym] = float(price)
            if price_map:
                self._account.update_position_prices(self._account_id, price_map)

        # 3. 策略计算 → 信号
        signals = self._engine.run_cycle(snapshot)
        if signals:
            self._logger.info(f"策略产生 {len(signals)} 个信号")
            for sig in signals:
                self._save_signal(sig)
            self._notify_ui({"type": "signals", "signals": signals})

        # 4. 止损止盈监控
        positions = self._account.get_positions(self._account_id)
        risk_alerts = self._risk.monitor_positions(positions)
        for alert in risk_alerts:
            # 止损止盈自动生成卖出信号
            signals.append({
                "symbol": alert["symbol"],
                "direction": "SELL",
                "signal_type": "CLOSE",
                "price": 0,
                "volume": next((p["volume"] for p in positions if p["symbol"] == alert["symbol"]), 0),
                "strategy_name": "RiskManager",
                "signal_reason": alert["reason"],
                "confidence": 1.0,
            })

        # 5. 信号→订单→撮合→清算
        acc_info = self._account.get_account(self._account_id) or {}
        pos_map = {p["symbol"]: p for p in positions}

        for sig in signals:
            self._execute_signal(sig, acc_info, pos_map)

    # ========== 信号执行 ==========
    def _execute_signal(self, signal: Dict, acc_info: Dict, pos_map: Dict):
        """执行单个交易信号：风控→下单→撮合→清算"""
        sym = signal["symbol"]
        direction = signal["direction"]
        volume = signal.get("volume", 100)

        # 1. 风控检查
        check = self._risk.pre_order_check(signal, acc_info, list(pos_map.values()))
        if not check.passed:
            self._logger.warning(f"风控拦截: {check.block_reason}")
            self._notify_ui({"type": "risk_blocked", "reason": check.block_reason, "signal": signal})
            return

        # 2. 获取行情
        spot = self._adapter.fetch_single_stock_spot(sym)
        if not spot:
            return

        # 3. 构建委托
        order = OrderRequest(
            symbol=sym,
            symbol_name=spot.get("name", sym),
            direction=direction,
            order_type="MARKET",
            price=0,
            volume=volume,
            strategy_name=signal.get("strategy_name", ""),
            reason=signal.get("signal_reason", ""),
        )

        # 4. 撮合
        pos = pos_map.get(sym, {})
        result = self._matcher.match(order, spot, acc_info, pos)

        if result.status == "REJECTED":
            self._logger.warning(f"撮合失败: {result.reject_reason}")
            self._notify_ui({"type": "order_rejected", "reason": result.reject_reason, "symbol": sym})
            return

        if result.status == "PENDING":
            self._logger.info(f"挂单等待: {sym}")
            return

        # 5. 清算交割
        success = self._account.settle_trade(
            self._account_id, result,
            strategy_name=signal.get("strategy_name", ""),
            signal_reason=signal.get("signal_reason", ""),
        )

        if success:
            self._daily_trades.append({
                "symbol": sym, "direction": direction,
                "price": result.price, "volume": result.volume,
                "amount": result.amount,
                "commission": result.commission,
                "stamp_tax": result.stamp_tax,
                "time": result.trade_time,
                "strategy": signal.get("strategy_name", ""),
            })
            self._notify_ui({"type": "trade_executed", "trade": result, "signal": signal})
            self._logger.info(f"✅ 交易完成: {sym} {direction} {result.volume}股@{result.price:.2f}")

            # 刷新持仓
            new_positions = self._account.get_positions(self._account_id)
            pos_map = {p["symbol"]: p for p in new_positions}

    # ========== 收盘处理 ==========
    def _on_market_close(self):
        """收盘后自动处理"""
        self._logger.info("收盘处理...")

        # 1. T+1解锁
        self._account.unlock_t1_positions(self._account_id)

        # 2. 净值快照
        self._account.snapshot_net_value(self._account_id)

        # 3. 生成日报
        files = self._reporter.auto_generate_on_close(self._account_id)

        # 4. 通知UI
        self._notify_ui({
            "type": "daily_close",
            "trades": self._daily_trades,
            "reports": files,
        })

        self._daily_trades = []
        self._logger.info("收盘处理完成")

    # ========== 辅助 ==========
    def _save_signal(self, sig: Dict):
        """保存信号到数据库"""
        try:
            db = get_db()
            session = db.get_session()
            s = SignalModel(
                symbol=sig["symbol"],
                symbol_name=sig.get("symbol_name", sig["symbol"]),
                direction=sig["direction"],
                signal_type=sig.get("signal_type", "OPEN"),
                price=sig.get("price", 0),
                volume=sig.get("volume", 100),
                strategy_name=sig.get("strategy_name", ""),
                signal_reason=sig.get("signal_reason", ""),
                confidence=sig.get("confidence", 0.0),
            )
            session.add(s)
            session.commit()
            session.close()
        except Exception as e:
            self._logger.debug(f"保存信号失败: {e}")

    def _notify_ui(self, event: Dict):
        """通知UI层更新"""
        if self._on_ui_update:
            try:
                self._on_ui_update(event)
            except Exception:
                pass

    # ========== 状态查询 ==========
    @property
    def state(self) -> str:
        return self._state

    @property
    def is_trading(self) -> bool:
        return self._calendar.is_trading_day() and self._calendar.is_trading_hours()

    def get_status(self) -> Dict:
        """获取调度器综合状态"""
        cal = self._calendar
        return {
            "scheduler_state": self._state,
            "market_status": cal.get_trading_status(),
            "is_trading_day": cal.is_trading_day(),
            "is_trading_hours": cal.is_trading_hours(),
            "last_error": self._last_error,
            "daily_trade_count": len(self._daily_trades),
            "next_trading_day": str(cal.get_next_trading_day()),
        }

def get_scheduler() -> Scheduler:
    """全局调度器单例"""
    global _scheduler
    if "_scheduler" not in globals() or _scheduler is None:
        _scheduler = Scheduler()
    return _scheduler

_scheduler: Optional[Scheduler] = None
