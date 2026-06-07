# -*- coding: utf-8 -*-
"""
CrayfishQuant — 个人账户管理模块
==================================
支持：自主设置初始资金、持仓管理、自动清算交割、T+1规则
所有数据仅存本地SQLite，不对接任何外部实盘系统。
"""

import logging
from datetime import datetime, date as dt_date
from typing import Any, Dict, List, Optional, Tuple

from data.database import get_db
from data.models import Account, Position, Order, Trade, NetValueSnapshot
from core.matcher import TradeResult


class AccountManager:
    """个人账户管理器"""

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Account")
        self._db = get_db()

    # ========== 账户CRUD ==========
    def create_account(self, name: str = "默认账户", initial_capital: float = 100000.0,
                      commission_rate: float = 0.00025, stamp_tax_rate: float = 0.001) -> int:
        """创建新账户，返回 account_id"""
        session = self._db.get_session()
        try:
            acc = Account(
                name=name, initial_capital=initial_capital,
                current_cash=initial_capital, total_value=initial_capital,
                commission_rate=commission_rate, stamp_tax_rate=stamp_tax_rate,
            )
            session.add(acc)
            session.commit()
            aid = acc.id
            self._logger.info(f"账户创建成功: id={aid}, 初始资金={initial_capital}")
            return aid
        except Exception as e:
            session.rollback()
            self._logger.error(f"创建账户失败: {e}")
            raise
        finally:
            session.close()

    def get_account(self, account_id: int) -> Optional[Dict]:
        """查询账户信息"""
        session = self._db.get_session()
        try:
            acc = session.get(Account, account_id)
            if acc is None:
                return None
            return {
                "id": acc.id, "name": acc.name,
                "initial_capital": acc.initial_capital,
                "current_cash": acc.current_cash,
                "frozen_cash": acc.frozen_cash,
                "total_value": acc.total_value,
                "realized_pnl": acc.realized_pnl,
                "commission_rate": acc.commission_rate,
                "stamp_tax_rate": acc.stamp_tax_rate,
                "status": acc.status,
            }
        finally:
            session.close()

    def reset_capital(self, account_id: int, new_capital: float) -> bool:
        """重置账户初始资金（会清空持仓和交易记录）"""
        session = self._db.get_session()
        try:
            acc = session.get(Account, account_id)
            if not acc:
                return False
            acc.initial_capital = new_capital
            acc.current_cash = new_capital
            acc.total_value = new_capital
            acc.realized_pnl = 0.0
            acc.frozen_cash = 0.0
            # 清空持仓
            session.query(Position).filter_by(account_id=account_id).delete()
            session.query(Order).filter_by(account_id=account_id).delete()
            session.query(Trade).filter_by(account_id=account_id).delete()
            acc.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            session.commit()
            self._logger.info(f"账户{account_id}资金重置为{new_capital}")
            return True
        except Exception as e:
            session.rollback()
            self._logger.error(f"重置资金失败: {e}")
            return False
        finally:
            session.close()

    # ========== 清算交割（核心） ==========
    def settle_trade(self, account_id: int, trade_result: TradeResult,
                    strategy_name: str = "", signal_reason: str = "") -> bool:
        """执行清算交割：根据成交结果更新账户资金和持仓"""
        session = self._db.get_session()
        try:
            acc = session.get(Account, account_id)
            if not acc:
                return False

            symbol = trade_result.symbol
            direction = trade_result.direction

            # 写入订单
            order = Order(
                account_id=account_id, symbol=symbol,
                symbol_name=trade_result.symbol_name,
                direction=direction, order_type="MARKET",
                price=trade_result.price, volume=trade_result.volume,
                filled_volume=trade_result.volume,
                filled_price=trade_result.price,
                status=trade_result.status,
                strategy_name=strategy_name,
                signal_reason=signal_reason,
                commission=trade_result.commission,
                stamp_tax=trade_result.stamp_tax,
            )
            session.add(order)
            session.flush()

            # 写入成交
            trade = Trade(
                order_id=order.id, account_id=account_id,
                symbol=symbol, symbol_name=trade_result.symbol_name,
                direction=direction, price=trade_result.price,
                volume=trade_result.volume, amount=trade_result.amount,
                commission=trade_result.commission,
                stamp_tax=trade_result.stamp_tax,
                trade_time=trade_result.trade_time,
            )
            session.add(trade)

            # 更新现金
            acc.current_cash += trade_result.net_cash_effect
            acc.frozen_cash = max(0, acc.frozen_cash)
            acc.realized_pnl += (trade_result.net_cash_effect + trade_result.amount) if direction == "SELL" else 0

            # 更新持仓
            pos = session.query(Position).filter_by(account_id=account_id, symbol=symbol).first()
            today = datetime.now().strftime("%Y-%m-%d")

            if direction == "BUY":
                if pos is None:
                    pos = Position(
                        account_id=account_id, symbol=symbol,
                        name=trade_result.symbol_name,
                        market="SH" if symbol.startswith(("6", "5")) else "SZ",
                        volume=trade_result.volume,
                        locked_volume=trade_result.volume,  # T+1锁定
                        available_volume=0,
                        avg_cost=trade_result.price,
                        buy_date=today,
                    )
                    session.add(pos)
                else:
                    total_cost = pos.avg_cost * pos.volume + trade_result.price * trade_result.volume
                    total_vol = pos.volume + trade_result.volume
                    pos.avg_cost = total_cost / total_vol if total_vol > 0 else 0
                    pos.volume += trade_result.volume
                    pos.locked_volume += trade_result.volume
                    pos.buy_date = today
            else:  # SELL
                if pos:
                    pos.available_volume -= trade_result.volume
                    pos.volume -= trade_result.volume
                    if pos.volume <= 0:
                        session.delete(pos)

            # 更新总资产
            self._update_total_value(session, acc)

            now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            acc.updated_at = now
            order.updated_at = now
            session.commit()

            self._logger.info(
                f"清算完成: {symbol} {direction} {trade_result.volume}股"
                f"@{trade_result.price:.2f} 现金变化={trade_result.net_cash_effect:+.2f}"
            )
            return True
        except Exception as e:
            session.rollback()
            self._logger.error(f"清算失败: {e}")
            return False
        finally:
            session.close()

    # ========== 持仓查询 ==========
    def get_positions(self, account_id: int) -> List[Dict]:
        """获取账户全部持仓列表"""
        session = self._db.get_session()
        try:
            positions = session.query(Position).filter_by(account_id=account_id).all()
            return [self._position_to_dict(p) for p in positions if p.volume > 0]
        finally:
            session.close()

    def get_position(self, account_id: int, symbol: str) -> Optional[Dict]:
        """获取单票持仓"""
        session = self._db.get_session()
        try:
            pos = session.query(Position).filter_by(account_id=account_id, symbol=symbol).first()
            return self._position_to_dict(pos) if pos else None
        finally:
            session.close()

    def can_sell(self, account_id: int, symbol: str) -> Tuple[bool, int]:
        """检查T+1可卖数量: (can_sell, available_volume)"""
        pos = self.get_position(account_id, symbol)
        if not pos:
            return False, 0
        return pos["available_volume"] > 0, pos["available_volume"]

    def _position_to_dict(self, pos: Position) -> Dict:
        return {
            "id": pos.id, "account_id": pos.account_id,
            "symbol": pos.symbol, "name": pos.name, "market": pos.market,
            "volume": pos.volume, "available_volume": pos.available_volume,
            "locked_volume": pos.locked_volume,
            "avg_cost": pos.avg_cost, "current_price": pos.current_price,
            "market_value": pos.market_value, "unrealized_pnl": pos.unrealized_pnl,
            "buy_date": pos.buy_date,
        }

    # ========== T+1解锁 ==========
    def unlock_t1_positions(self, account_id: int):
        """收盘后解锁T+1持仓"""
        session = self._db.get_session()
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            positions = session.query(Position).filter_by(account_id=account_id).all()
            for pos in positions:
                if pos.buy_date and pos.buy_date < today:
                    if pos.locked_volume > 0:
                        pos.available_volume += pos.locked_volume
                        pos.locked_volume = 0
                        self._logger.debug(f"T+1解锁: {pos.symbol} {pos.available_volume}股可用")
            session.commit()
        except Exception as e:
            session.rollback()
            self._logger.error(f"T+1解锁失败: {e}")
        finally:
            session.close()

    # ========== 净值快照 ==========
    def snapshot_net_value(self, account_id: int) -> bool:
        """记录当日净值快照"""
        acc = self.get_account(account_id)
        if not acc:
            return False
        session = self._db.get_session()
        try:
            today = datetime.now().strftime("%Y-%m-%d")
            existing = session.query(NetValueSnapshot).filter_by(
                account_id=account_id, date=today
            ).first()
            market_value = sum(p.get("market_value", 0) for p in self.get_positions(account_id))
            daily_ret = (acc["total_value"] - acc["initial_capital"]) / acc["initial_capital"]
            if existing:
                existing.total_value = acc["total_value"]
                existing.cash = acc["current_cash"]
                existing.market_value = market_value
                existing.daily_return = daily_ret
            else:
                snap = NetValueSnapshot(
                    account_id=account_id, date=today,
                    total_value=acc["total_value"], cash=acc["current_cash"],
                    market_value=market_value, daily_return=daily_ret,
                    cumulative_return=daily_ret,
                )
                session.add(snap)
            session.commit()
            return True
        except Exception as e:
            session.rollback()
            self._logger.error(f"净值快照失败: {e}")
            return False
        finally:
            session.close()

    def _update_total_value(self, session, acc: Account):
        """更新账户总资产"""
        positions = session.query(Position).filter_by(account_id=acc.id).all()
        market_value = sum(
            (p.market_value or (p.current_price or p.avg_cost) * p.volume)
            for p in positions
        )
        acc.total_value = acc.current_cash + market_value

    def update_position_prices(self, account_id: int, price_map: Dict[str, float]):
        """更新持仓的当前价格和市值（行情轮询后调用）"""
        session = self._db.get_session()
        try:
            positions = session.query(Position).filter_by(account_id=account_id).all()
            for pos in positions:
                if pos.symbol in price_map:
                    pos.current_price = price_map[pos.symbol]
                    pos.market_value = pos.current_price * pos.volume
                    pos.unrealized_pnl = (pos.current_price - pos.avg_cost) * pos.volume
                    pos.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            acc = session.get(Account, account_id)
            if acc:
                self._update_total_value(session, acc)
            session.commit()
        except Exception as e:
            session.rollback()
            self._logger.error(f"更新持仓价格失败: {e}")
        finally:
            session.close()
