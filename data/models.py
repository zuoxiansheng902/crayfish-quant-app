# -*- coding: utf-8 -*-
"""
CrayfishQuant — SQLAlchemy 数据模型定义
==========================================
定义全部 11 张数据库表的 ORM 模型。

pip 依赖: pip install sqlalchemy>=2.0.0
"""

from datetime import datetime
from sqlalchemy import (
    Column, Integer, String, Float, Text,
    UniqueConstraint, ForeignKey, create_engine, Index,
)
from sqlalchemy.orm import DeclarativeBase, relationship, Session, sessionmaker

class Base(DeclarativeBase):
    pass

# ============================================================
# 1. 账户表
# ============================================================
class Account(Base):
    __tablename__ = "accounts"
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    initial_capital = Column(Float, nullable=False, default=100000.0)
    current_cash = Column(Float, nullable=False, default=100000.0)
    frozen_cash = Column(Float, nullable=False, default=0.0)
    total_value = Column(Float, nullable=False, default=100000.0)
    realized_pnl = Column(Float, nullable=False, default=0.0)
    commission_rate = Column(Float, nullable=False, default=0.00025)
    stamp_tax_rate = Column(Float, nullable=False, default=0.001)
    status = Column(String(20), nullable=False, default="ACTIVE")
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    positions = relationship("Position", back_populates="account", cascade="all, delete-orphan")

# ============================================================
# 2. 持仓表
# ============================================================
class Position(Base):
    __tablename__ = "positions"
    __table_args__ = (UniqueConstraint("account_id", "symbol"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    symbol = Column(String(20), nullable=False)
    name = Column(String(100), nullable=False)
    market = Column(String(10), nullable=False, default="SZ")
    volume = Column(Integer, nullable=False, default=0)
    available_volume = Column(Integer, nullable=False, default=0)
    locked_volume = Column(Integer, nullable=False, default=0)
    avg_cost = Column(Float, nullable=False, default=0.0)
    current_price = Column(Float, default=0.0)
    market_value = Column(Float, default=0.0)
    unrealized_pnl = Column(Float, default=0.0)
    buy_date = Column(String(20))
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    account = relationship("Account", back_populates="positions")

# ============================================================
# 3. 订单表
# ============================================================
class Order(Base):
    __tablename__ = "orders"
    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    symbol = Column(String(20), nullable=False)
    symbol_name = Column(String(100))
    direction = Column(String(10), nullable=False)  # BUY / SELL
    order_type = Column(String(20), nullable=False)  # MARKET / LIMIT
    price = Column(Float, default=0.0)
    volume = Column(Integer, nullable=False)
    filled_volume = Column(Integer, default=0)
    filled_price = Column(Float, default=0.0)
    status = Column(String(20), nullable=False, default="PENDING")  # PENDING/FILLED/CANCELLED/REJECTED
    strategy_name = Column(String(100))
    signal_reason = Column(String(200))
    commission = Column(Float, default=0.0)
    stamp_tax = Column(Float, default=0.0)
    reject_reason = Column(String(200))
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 4. 成交表
# ============================================================
class Trade(Base):
    __tablename__ = "trades"
    id = Column(Integer, primary_key=True, autoincrement=True)
    order_id = Column(Integer, ForeignKey("orders.id"), nullable=False)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    symbol = Column(String(20), nullable=False)
    symbol_name = Column(String(100))
    direction = Column(String(10), nullable=False)
    price = Column(Float, nullable=False, default=0.0)
    volume = Column(Integer, nullable=False)
    amount = Column(Float, nullable=False, default=0.0)
    commission = Column(Float, default=0.0)
    stamp_tax = Column(Float, default=0.0)
    trade_time = Column(String(30))
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 5. K线缓存表
# ============================================================
class KlineCache(Base):
    __tablename__ = "daily_kline"
    __table_args__ = (UniqueConstraint("symbol", "date"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(20), nullable=False)
    date = Column(String(20), nullable=False)
    open = Column(Float, nullable=False)
    high = Column(Float, nullable=False)
    low = Column(Float, nullable=False)
    close = Column(Float, nullable=False)
    volume = Column(Float, nullable=False)
    amount = Column(Float, default=0.0)
    turnover = Column(Float, default=0.0)
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    __table_args__ = (
        UniqueConstraint("symbol", "date"),
        Index("idx_kline_sym_date", "symbol", "date"),
    )

# ============================================================
# 6. 交易信号表
# ============================================================
class Signal(Base):
    __tablename__ = "signals"
    id = Column(Integer, primary_key=True, autoincrement=True)
    symbol = Column(String(20), nullable=False)
    symbol_name = Column(String(100))
    direction = Column(String(10), nullable=False)  # BUY/SELL
    signal_type = Column(String(20), nullable=False)  # OPEN/CLOSE
    price = Column(Float, default=0.0)
    volume = Column(Integer, default=0)
    strategy_name = Column(String(100))
    signal_reason = Column(String(200))
    confidence = Column(Float, default=0.0)
    kline_index = Column(Integer, default=0)
    is_executed = Column(Integer, default=0)  # 0=未执行 1=已执行
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 7. 净值快照表
# ============================================================
class NetValueSnapshot(Base):
    __tablename__ = "net_value_snapshots"
    __table_args__ = (UniqueConstraint("account_id", "date"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    date = Column(String(20), nullable=False)
    total_value = Column(Float, nullable=False)
    cash = Column(Float, nullable=False)
    market_value = Column(Float, nullable=False)
    daily_return = Column(Float, default=0.0)
    cumulative_return = Column(Float, default=0.0)
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 8. 策略参数表
# ============================================================
class StrategyParam(Base):
    __tablename__ = "strategy_params"
    __table_args__ = (UniqueConstraint("name"),)
    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String(100), nullable=False)
    params_json = Column(Text, nullable=False, default="{}")
    enabled = Column(Integer, default=0)
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 9. 风控事件表
# ============================================================
class RiskEvent(Base):
    __tablename__ = "risk_events"
    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    event_type = Column(String(50), nullable=False)
    event_level = Column(String(20), nullable=False, default="INFO")
    description = Column(String(500), nullable=False)
    related_order_id = Column(Integer, default=0)
    related_symbol = Column(String(20))
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 10. 报表记录表
# ============================================================
class Report(Base):
    __tablename__ = "reports"
    id = Column(Integer, primary_key=True, autoincrement=True)
    account_id = Column(Integer, ForeignKey("accounts.id"), nullable=False)
    report_type = Column(String(20), nullable=False)  # daily/monthly/yearly
    report_date = Column(String(20), nullable=False)
    file_path = Column(String(500), nullable=False)
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))

# ============================================================
# 11. 预警配置表
# ============================================================
class AlertConfig(Base):
    __tablename__ = "alerts_config"
    id = Column(Integer, primary_key=True, autoincrement=True)
    alert_type = Column(String(20), nullable=False)  # price/change/strategy
    symbol = Column(String(20))
    params_json = Column(Text, nullable=False, default="{}")
    enabled = Column(Integer, default=1)
    created_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
    updated_at = Column(String(30), default=lambda: datetime.now().strftime("%Y-%m-%d %H:%M:%S"))
