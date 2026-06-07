# -*- coding: utf-8 -*-
"""
CrayfishQuant — 报表引擎
===========================
日/月/年报表自动生成，JSON/CSV/HTML三种格式。
报表文件仅存储于本地目录。
pip 依赖: pip install jinja2>=3.1.0
"""

import json
import csv
import os
import sys
import logging
from datetime import datetime, timedelta
from typing import Any, Dict, List, Optional

from data.database import get_db
from data.models import Trade, Position, Order, Account, NetValueSnapshot, Report as ReportModel


_ANDROID_REPORT_DIR = "/data/data/local.crayfish/crayfish_quant/data/reports"
_DESKTOP_REPORT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data", "reports")


class Reporter:
    """报表引擎"""

    def __init__(self):
        self._logger = logging.getLogger("CrayfishQuant.Reporter")
        self._db = get_db()
        import sys
        if hasattr(sys, "getandroidapilevel"):
            self._base_dir = _ANDROID_REPORT_DIR
        else:
            self._base_dir = os.path.abspath(_DESKTOP_REPORT_DIR)

    # ========== 日报表 ==========
    def generate_daily_report(self, account_id: int, report_date: str = None) -> Optional[str]:
        """生成日报表，返回文件路径"""
        if report_date is None:
            report_date = datetime.now().strftime("%Y-%m-%d")

        session = self._db.get_session()
        try:
            # 当日成交
            trades = session.query(Trade).filter(
                Trade.account_id == account_id,
                Trade.created_at >= f"{report_date} 00:00:00",
                Trade.created_at <= f"{report_date} 23:59:59",
            ).all()

            # 账户
            acc = session.get(Account, account_id)
            positions = session.query(Position).filter_by(account_id=account_id).all()

            report = {
                "report_type": "daily",
                "report_date": report_date,
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "account": {
                    "initial_capital": acc.initial_capital if acc else 0,
                    "total_value": acc.total_value if acc else 0,
                    "current_cash": acc.current_cash if acc else 0,
                },
                "trades": [self._trade_to_dict(t) for t in trades],
                "positions": [self._pos_to_dict(p) for p in positions],
                "summary": {
                    "trade_count": len(trades),
                    "buy_count": sum(1 for t in trades if t.direction == "BUY"),
                    "sell_count": sum(1 for t in trades if t.direction == "SELL"),
                    "total_commission": sum(t.commission or 0 for t in trades),
                    "total_stamp_tax": sum(t.stamp_tax or 0 for t in trades),
                },
            }

            total_return = (acc.total_value - acc.initial_capital) / acc.initial_capital * 100 if acc and acc.initial_capital > 0 else 0
            report["summary"]["total_return_pct"] = round(total_return, 2)

            return self._save_report(account_id, "daily", report_date, report)
        finally:
            session.close()

    # ========== 月报表 ==========
    def generate_monthly_report(self, account_id: int, year: int = None, month: int = None) -> Optional[str]:
        """生成月报表"""
        now = datetime.now()
        if year is None:
            year = now.year
        if month is None:
            month = now.month
        report_date = f"{year}-{month:02d}"

        session = self._db.get_session()
        try:
            start = f"{year}-{month:02d}-01"
            if month == 12:
                end = f"{year+1}-01-01"
            else:
                end = f"{year}-{month+1:02d}-01"

            trades = session.query(Trade).filter(
                Trade.account_id == account_id,
                Trade.created_at >= f"{start} 00:00:00",
                Trade.created_at < f"{end} 00:00:00",
            ).all()
            acc = session.get(Account, account_id)

            buy_amount = sum(t.amount for t in trades if t.direction == "BUY")
            sell_amount = sum(t.amount for t in trades if t.direction == "SELL")
            total_commission = sum(t.commission or 0 for t in trades)
            total_stamp_tax = sum(t.stamp_tax or 0 for t in trades)

            report = {
                "report_type": "monthly",
                "report_date": report_date,
                "generated_at": now.strftime("%Y-%m-%d %H:%M:%S"),
                "account": {"initial_capital": acc.initial_capital if acc else 0,
                           "total_value": acc.total_value if acc else 0},
                "summary": {
                    "trade_count": len(trades),
                    "buy_count": sum(1 for t in trades if t.direction == "BUY"),
                    "sell_count": sum(1 for t in trades if t.direction == "SELL"),
                    "buy_amount": round(buy_amount, 2),
                    "sell_amount": round(sell_amount, 2),
                    "total_commission": round(total_commission, 2),
                    "total_stamp_tax": round(total_stamp_tax, 2),
                },
                "trades": [self._trade_to_dict(t) for t in trades],
            }
            if acc and acc.initial_capital > 0:
                report["summary"]["total_return_pct"] = round(
                    (acc.total_value - acc.initial_capital) / acc.initial_capital * 100, 2
                )
            return self._save_report(account_id, "monthly", report_date, report)
        finally:
            session.close()

    # ========== 年报表 ==========
    def generate_yearly_report(self, account_id: int, year: int = None) -> Optional[str]:
        """生成年报表"""
        if year is None:
            year = datetime.now().year
        report_date = f"{year}"

        session = self._db.get_session()
        try:
            trades = session.query(Trade).filter(
                Trade.account_id == account_id,
                Trade.created_at >= f"{year}-01-01 00:00:00",
                Trade.created_at < f"{year+1}-01-01 00:00:00",
            ).all()
            acc = session.get(Account, account_id)

            buy_count = sum(1 for t in trades if t.direction == "BUY")
            sell_count = sum(1 for t in trades if t.direction == "SELL")
            total_buy = sum(t.amount for t in trades if t.direction == "BUY")
            total_sell = sum(t.amount for t in trades if t.direction == "SELL")
            total_commission = sum(t.commission or 0 for t in trades)
            total_stamp_tax = sum(t.stamp_tax or 0 for t in trades)

            # 计算胜率
            sell_trades = [t for t in trades if t.direction == "SELL"]
            win_count = 0
            for st in sell_trades:
                buy = next((t for t in trades
                          if t.symbol == st.symbol and t.direction == "BUY"
                          and t.created_at <= st.created_at), None)
                if buy and st.amount > buy.amount:
                    win_count += 1

            report = {
                "report_type": "yearly",
                "report_date": report_date,
                "generated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
                "account": {"initial_capital": acc.initial_capital if acc else 0,
                           "total_value": acc.total_value if acc else 0},
                "summary": {
                    "trade_count": len(trades),
                    "buy_count": buy_count, "sell_count": sell_count,
                    "total_buy_amount": round(total_buy, 2),
                    "total_sell_amount": round(total_sell, 2),
                    "total_commission": round(total_commission, 2),
                    "total_stamp_tax": round(total_stamp_tax, 2),
                    "win_rate": round(win_count / sell_count * 100, 1) if sell_count > 0 else 0,
                },
            }
            if acc and acc.initial_capital > 0:
                report["summary"]["total_return_pct"] = round(
                    (acc.total_value - acc.initial_capital) / acc.initial_capital * 100, 2
                )
            return self._save_report(account_id, "yearly", report_date, report)
        finally:
            session.close()

    # ========== 自动收盘生成 ==========
    def auto_generate_on_close(self, account_id: int) -> Dict[str, str]:
        """收盘后自动生成日报，月底/年底自动汇总"""
        today = datetime.now().strftime("%Y-%m-%d")
        files = {}

        # 生成日报
        path = self.generate_daily_report(account_id, today)
        if path:
            files["daily"] = path

        # 月底自动生成月报
        if datetime.now().day >= 28:
            # 检查是否是当月最后一个交易日
            path_m = self.generate_monthly_report(account_id)
            if path_m:
                files["monthly"] = path_m

        # 年末自动生成年报
        if datetime.now().month == 12 and datetime.now().day >= 28:
            path_y = self.generate_yearly_report(account_id)
            if path_y:
                files["yearly"] = path_y

        return files

    # ========== 导出方法 ==========
    def export_json(self, account_id: int, report_type: str, report_date: str) -> Optional[str]:
        """导出JSON格式报表"""
        return self._generate_and_save(account_id, report_type, report_date, "json")

    def export_html(self, account_id: int, report_type: str, report_date: str) -> Optional[str]:
        """导出HTML格式报表"""
        return self._generate_and_save(account_id, report_type, report_date, "html")

    def list_reports(self, account_id: int, report_type: str = None) -> List[Dict]:
        """列出历史报表"""
        session = self._db.get_session()
        try:
            q = session.query(ReportModel).filter_by(account_id=account_id)
            if report_type:
                q = q.filter_by(report_type=report_type)
            return [{"id": r.id, "type": r.report_type, "date": r.report_date,
                    "path": r.file_path, "created": r.created_at}
                   for r in q.order_by(ReportModel.created_at.desc()).all()]
        finally:
            session.close()

    # ========== 内部方法 ==========
    def _save_report(self, account_id: int, report_type: str,
                    report_date: str, data: dict) -> Optional[str]:
        """保存报表到文件系统并记录到数据库"""
        dir_path = os.path.join(self._base_dir, report_type)
        os.makedirs(dir_path, exist_ok=True)

        # JSON文件
        filename = f"{report_date}.json"
        file_path = os.path.join(dir_path, filename)
        with open(file_path, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2, default=str)

        # CSV文件
        csv_path = os.path.join(dir_path, f"{report_date}.csv")
        if data.get("trades"):
            with open(csv_path, "w", encoding="utf-8-sig", newline="") as f:
                writer = csv.DictWriter(f, fieldnames=data["trades"][0].keys())
                writer.writeheader()
                writer.writerows(data["trades"])

        self._logger.info(f"报表已生成: {file_path}")

        # 记录到数据库
        try:
            session = self._db.get_session()
            report = ReportModel(
                account_id=account_id, report_type=report_type,
                report_date=report_date, file_path=file_path,
            )
            session.add(report)
            session.commit()
            session.close()
        except Exception as e:
            self._logger.warning(f"报表记录写入失败: {e}")

        return file_path

    def _generate_and_save(self, account_id: int, report_type: str,
                          report_date: str, fmt: str) -> Optional[str]:
        """生成指定格式报表"""
        if report_type == "daily":
            self.generate_daily_report(account_id, report_date)
        elif report_type == "monthly":
            parts = report_date.split("-")
            self.generate_monthly_report(account_id, int(parts[0]), int(parts[1]))
        elif report_type == "yearly":
            self.generate_yearly_report(account_id, int(report_date))

        dir_path = os.path.join(self._base_dir, report_type)
        file_path = os.path.join(dir_path, f"{report_date}.{fmt}")
        return file_path if os.path.exists(file_path) else None

    @staticmethod
    def _trade_to_dict(t: Trade) -> dict:
        return {
            "id": t.id, "symbol": t.symbol, "symbol_name": t.symbol_name,
            "direction": t.direction, "price": t.price, "volume": t.volume,
            "amount": t.amount, "commission": t.commission,
            "stamp_tax": t.stamp_tax, "trade_time": t.trade_time,
        }

    @staticmethod
    def _pos_to_dict(p: Position) -> dict:
        return {
            "symbol": p.symbol, "name": p.name, "volume": p.volume,
            "avg_cost": p.avg_cost, "current_price": p.current_price,
            "market_value": p.market_value, "unrealized_pnl": p.unrealized_pnl,
        }
