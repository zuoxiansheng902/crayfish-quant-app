# -*- coding: utf-8 -*-
"""
CrayfishQuant — 交易信号管理模块
===================================
信号标准化、持久化存储、图表标注数据生成。
"""

import logging
from datetime import datetime
from typing import Any, Dict, List, Optional
from data.database import get_db
from data.models import Signal as SignalModel, AlertConfig


class SignalManager:
    """交易信号管理器"""

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Signal")
        self._db = get_db()

    # ========== 信号持久化 ==========
    def save_signal(self, signal: Dict) -> bool:
        """保存交易信号到数据库"""
        try:
            session = self._db.get_session()
            s = SignalModel(
                symbol=signal["symbol"],
                symbol_name=signal.get("symbol_name", signal["symbol"]),
                direction=signal["direction"],
                signal_type=signal.get("signal_type", "OPEN"),
                price=signal.get("price", 0),
                volume=signal.get("volume", 100),
                strategy_name=signal.get("strategy_name", ""),
                signal_reason=signal.get("signal_reason", ""),
                confidence=signal.get("confidence", 0.0),
            )
            session.add(s)
            session.commit()
            session.close()
            return True
        except Exception as e:
            self._logger.error(f"保存信号失败: {e}")
            return False

    def get_signals(self, symbol: str = None, limit: int = 50,
                   include_executed: bool = True) -> List[Dict]:
        """查询历史信号"""
        session = self._db.get_session()
        try:
            q = session.query(SignalModel)
            if symbol:
                q = q.filter_by(symbol=symbol)
            if not include_executed:
                q = q.filter_by(is_executed=0)
            results = q.order_by(SignalModel.created_at.desc()).limit(limit).all()
            return [self._signal_to_dict(s) for s in results]
        finally:
            session.close()

    def mark_executed(self, signal_id: int):
        """标记信号已执行"""
        session = self._db.get_session()
        try:
            s = session.get(SignalModel, signal_id)
            if s:
                s.is_executed = 1
                session.commit()
        finally:
            session.close()

    # ========== 图表标注数据生成 ==========
    def generate_chart_markers(self, symbol: str, kline_data: List[Dict],
                              signals: List[Dict] = None) -> List[Dict]:
        """
        生成K线图上的买卖标注点。

        返回格式:
        [
            {
                "index": int,       # K线序号
                "type": "BUY" | "SELL",
                "price": float,
                "label": str,       # 简短标注
                "detail": str,      # 详细说明（含免责声明）
            },
            ...
        ]
        """
        if signals is None:
            signals = self.get_signals(symbol, limit=30)

        markers = []
        kline_map = {}
        for i, bar in enumerate(kline_data):
            date = bar.get("date", "")
            if date:
                kline_map[date] = i

        for sig in signals:
            if sig.get("is_executed"):
                continue
            created = sig.get("created_at", "")
            k_date = created[:10] if created else ""

            idx = -1
            # 尝试匹配K线日期
            if k_date in kline_map:
                idx = kline_map[k_date]
            elif kline_data:
                idx = len(kline_data) - 1  # 默认最后一条

            markers.append({
                "index": idx,
                "type": sig["direction"],
                "price": sig.get("price", 0),
                "label": f"{'买' if sig['direction'] == 'BUY' else '卖'}",
                "detail": (
                    f"策略: {sig.get('strategy_name', '')}\n"
                    f"原因: {sig.get('signal_reason', '')}\n"
                    f"⚠仅供参考，不构成投资建议"
                ),
            })

        return markers

    # ========== 预警配置 ==========
    def set_alert(self, alert_type: str, symbol: str, params: Dict) -> bool:
        """设置价格/涨跌幅预警"""
        try:
            session = self._db.get_session()
            existing = session.query(AlertConfig).filter_by(
                alert_type=alert_type, symbol=symbol
            ).first()
            if existing:
                existing.params_json = str(params)
                existing.enabled = 1
                existing.updated_at = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
            else:
                alert = AlertConfig(
                    alert_type=alert_type, symbol=symbol,
                    params_json=str(params), enabled=1,
                )
                session.add(alert)
            session.commit()
            session.close()
            return True
        except Exception as e:
            self._logger.error(f"设置预警失败: {e}")
            return False

    def get_alerts(self, enabled_only: bool = True) -> List[Dict]:
        """获取预警配置列表"""
        session = self._db.get_session()
        try:
            q = session.query(AlertConfig)
            if enabled_only:
                q = q.filter_by(enabled=1)
            results = q.all()
            alerts = []
            for a in results:
                try:
                    params = eval(a.params_json) if a.params_json else {}
                except Exception:
                    params = {}
                alerts.append({
                    "id": a.id, "type": a.alert_type,
                    "symbol": a.symbol, "params": params,
                    "enabled": bool(a.enabled),
                })
            return alerts
        finally:
            session.close()

    # ========== 预警检查 ==========
    def check_alerts(self, market_data: Dict[str, Any]) -> List[Dict]:
        """检查当前行情是否触发预警"""
        triggered = []
        alerts = self.get_alerts(enabled_only=True)

        for alert in alerts:
            symbol = alert["symbol"]
            spot = market_data.get("stocks", {})
            if hasattr(spot, "empty") and spot.empty:
                continue

            price_data = None
            if isinstance(spot, dict):
                price_data = spot.get(symbol, {})
            elif hasattr(spot, "iloc"):
                rows = spot[spot.get("symbol") == symbol] if "symbol" in spot else None
                if rows is not None and not rows.empty:
                    price_data = rows.iloc[0].to_dict()

            if not price_data:
                continue

            current_price = float(price_data.get("price", 0) or 0)
            change_pct = float(price_data.get("change_pct", 0) or 0)

            params = alert.get("params", {})
            if alert["type"] == "price":
                target = float(params.get("target_price", 0))
                direction = params.get("direction", "above")
                if (direction == "above" and current_price >= target) or \
                   (direction == "below" and current_price <= target):
                    triggered.append({
                        "alert_id": alert["id"],
                        "type": "price",
                        "symbol": symbol,
                        "message": f"价格预警: {symbol} 现价{current_price} ({direction})",
                    })
            elif alert["type"] == "change":
                threshold = float(params.get("change_pct", 5))
                direction = params.get("direction", "up")
                if (direction == "up" and change_pct >= threshold) or \
                   (direction == "down" and change_pct <= -threshold):
                    triggered.append({
                        "alert_id": alert["id"],
                        "type": "change",
                        "symbol": symbol,
                        "message": f"涨跌幅预警: {symbol} {change_pct:+.2f}%",
                    })

        return triggered

    @staticmethod
    def _signal_to_dict(s: SignalModel) -> dict:
        return {
            "id": s.id, "symbol": s.symbol, "symbol_name": s.symbol_name,
            "direction": s.direction, "signal_type": s.signal_type,
            "price": s.price, "volume": s.volume,
            "strategy_name": s.strategy_name, "signal_reason": s.signal_reason,
            "confidence": s.confidence, "is_executed": bool(s.is_executed),
            "created_at": s.created_at,
        }
