# -*- coding: utf-8 -*-
"""
CrayfishQuant — 移动端主入口
==============================
纯本地量化交易APP入口。启动即开始全自动交易。
pip install kivy>=2.3.0 kivymd>=2.0.0
"""

import os
import sys
import threading

# Kivy 配置：必须在导入 kivy 之前设置
os.environ["KIVY_NO_CONSOLELOG"] = "1"

from kivy.config import Config
Config.set("kivy", "log_level", "warning")
Config.set("graphics", "width", "400")
Config.set("graphics", "height", "720")
Config.set("graphics", "resizable", False)

from kivy.app import App
from kivy.clock import Clock, mainthread
from kivy.uix.screenmanager import ScreenManager, Screen
from kivy.uix.boxlayout import BoxLayout
from kivy.uix.label import Label
from kivy.uix.button import Button
from kivy.uix.scrollview import ScrollView
from kivy.uix.gridlayout import GridLayout
from kivy.uix.popup import Popup
from kivy.metrics import dp
from kivy.graphics import Color, Rectangle
from kivy.core.window import Window

from core.config import get_config
from core.scheduler import get_scheduler
from core.account import AccountManager
from core.reporter import Reporter
from core.signal_manager import SignalManager
from data.akshare_adapter import AkshareAdapter
from data.database import get_db
from strategies.strategies import (
    SMACrossStrategy, MACDStrategy, BollingerStrategy,
    VolumeBreakStrategy, GridIndexStrategy,
)
from utils.logger import get_default_logger

# ============================================================
# 全局对象
# ============================================================
_logger = get_default_logger()
_account = AccountManager()
_reporter = Reporter()
_signals = SignalManager()
_adapter = AkshareAdapter()
_scheduler = get_scheduler()

# ============================================================
# 通用组件
# ============================================================
class StatCard(BoxLayout):
    """数据指标卡片"""
    def __init__(self, title="", value="", color=(0.2, 0.6, 1, 1), **kwargs):
        super().__init__(orientation="vertical", size_hint_y=None, height=dp(80), **kwargs)
        self.bg_color = color
        with self.canvas.before:
            Color(*color[:3], 0.15)
            self.rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._update_rect, size=self._update_rect)
        self.add_widget(Label(text=title, color=(0.5, 0.5, 0.5, 1), font_size=dp(12),
                             size_hint_y=0.4, halign="center"))
        self.add_widget(Label(text=str(value), bold=True, font_size=dp(22),
                             size_hint_y=0.6, halign="center"))

    def update_value(self, value):
        if len(self.children) >= 1:
            self.children[0].text = str(value)

    def _update_rect(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size


class StatusBar(BoxLayout):
    """顶部状态栏"""
    def __init__(self, **kwargs):
        super().__init__(orientation="horizontal", size_hint_y=None, height=dp(36), **kwargs)
        with self.canvas.before:
            Color(0.1, 0.1, 0.2, 1)
            self.rect = Rectangle(pos=self.pos, size=self.size)
        self.bind(pos=self._update, size=self._update)
        self.status_label = Label(text="🟢 交易中", color=(0, 1, 0.5, 1), font_size=dp(13))
        self.add_widget(self.status_label)

    def set_status(self, text, color=(0, 1, 0.5, 1)):
        self.status_label.text = text
        self.status_label.color = color

    def _update(self, *args):
        self.rect.pos = self.pos
        self.rect.size = self.size


# ============================================================
# 仪表盘页
# ============================================================
class DashboardScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        self.layout = ScrollView()
        self.content = GridLayout(cols=1, spacing=dp(8), padding=dp(12), size_hint_y=None)
        self.content.bind(minimum_height=self.content.setter("height"))

        self.status_bar = StatusBar()
        self.content.add_widget(self.status_bar)

        self.cards_layout = GridLayout(cols=2, spacing=dp(8), size_hint_y=None, height=dp(180))
        self.card_total = StatCard("总资产", "100,000", (0.2, 0.6, 1))
        self.card_return = StatCard("累计收益", "0.00%", (0, 0.8, 0.4))
        self.card_cash = StatCard("可用资金", "100,000", (1, 0.6, 0.2))
        self.card_trades = StatCard("今日成交", "0笔", (0.8, 0.3, 0.8))
        self.cards_layout.add_widget(self.card_total)
        self.cards_layout.add_widget(self.card_return)
        self.cards_layout.add_widget(self.card_cash)
        self.cards_layout.add_widget(self.card_trades)
        self.content.add_widget(self.cards_layout)

        self.content.add_widget(Label(text="📊 持仓列表", font_size=dp(16), bold=True,
                                      size_hint_y=None, height=dp(30), halign="left"))
        self.positions_layout = GridLayout(cols=1, spacing=dp(4), size_hint_y=None)
        self.positions_layout.bind(minimum_height=self.positions_layout.setter("height"))
        self.content.add_widget(self.positions_layout)

        self.layout.add_widget(self.content)
        self.add_widget(self.layout)

        # 定时刷新
        Clock.schedule_interval(self.refresh, 5)

    def refresh(self, dt=None):
        try:
            acc = _account.get_account(1)
            if acc:
                self.card_total.update_value(f"{acc['total_value']:,.0f}")
                if acc["initial_capital"] > 0:
                    ret = (acc["total_value"] - acc["initial_capital"]) / acc["initial_capital"] * 100
                    self.card_return.update_value(f"{ret:+.2f}%")
                self.card_cash.update_value(f"{acc['current_cash']:,.0f}")
            # 更新持仓
            positions = _account.get_positions(1)
            self.positions_layout.clear_widgets()
            for pos in positions:
                pnl_color = (0, 1, 0.4, 1) if (pos.get("unrealized_pnl", 0) or 0) >= 0 else (1, 0.3, 0.3, 1)
                self.positions_layout.add_widget(Label(
                    text=f"{pos['symbol']} {pos['name']}\n"
                         f"持仓:{pos['volume']}股 成本:{pos['avg_cost']:.2f} "
                         f"现价:{pos.get('current_price', 0):.2f} "
                         f"盈亏:{pos.get('unrealized_pnl', 0):+.0f}",
                    font_size=dp(12), color=pnl_color,
                    size_hint_y=None, height=dp(48), halign="left",
                ))
            # 状态
            status = _scheduler.get_status()
            market_status = status.get("market_status", ("CLOSED", "未知"))
            status_text = market_status[1] if isinstance(market_status, tuple) else str(market_status)
            self.status_bar.set_status(f"🟢 {status_text}" if "交易" in status_text else
                                       f"🟡 {status_text}" if "竞价" in status_text else f"⚫ {status_text}")
        except Exception as e:
            _logger.debug(f"仪表盘刷新异常: {e}")


# ============================================================
# 策略管理页
# ============================================================
class StrategyScreen(Screen):
    STRATEGIES = [
        ("双均线交叉", SMACrossStrategy, {"fast_period": 5, "slow_period": 20}),
        ("MACD金叉死叉", MACDStrategy, {"fast_period": 12, "slow_period": 26, "signal_period": 9}),
        ("布林带", BollingerStrategy, {"period": 20, "devfactor": 2.0}),
        ("放量突破", VolumeBreakStrategy, {"breakout_period": 20, "volume_factor": 1.5}),
        ("网格定投", GridIndexStrategy, {"grid_count": 5, "grid_step_pct": 0.02, "shares_per_grid": 100}),
    ]

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        layout = ScrollView()
        self.content = GridLayout(cols=1, spacing=dp(8), padding=dp(12), size_hint_y=None)
        self.content.bind(minimum_height=self.content.setter("height"))

        self.content.add_widget(Label(text="📈 策略管理", font_size=dp(20), bold=True,
                                      size_hint_y=None, height=dp(40)))
        self.content.add_widget(Label(text="⚠ 所有策略仅供参考，不构成投资建议",
                                      font_size=dp(11), color=(1, 0.8, 0.3, 1),
                                      size_hint_y=None, height=dp(24)))

        self.switches = []
        for name, cls, params in self.STRATEGIES:
            row = GridLayout(cols=2, size_hint_y=None, height=dp(50))
            row.add_widget(Label(text=f"{name}\n参数: {params}", font_size=dp(12),
                                size_hint_y=None, height=dp(50), halign="left"))
            btn = Button(text="启用", size_hint=(None, None), size=(dp(80), dp(36)),
                        pos_hint={"center_y": 0.5})
            btn.strategy_info = (name, cls, params)
            self.switches.append(btn)
            row.add_widget(btn)
            self.content.add_widget(row)

        self.start_btn = Button(text="🚀 启动全自动交易", size_hint_y=None, height=dp(48),
                               background_color=(0, 0.7, 0.3, 1))
        self.start_btn.bind(on_press=self.start_trading)
        self.content.add_widget(self.start_btn)

        layout.add_widget(self.content)
        self.add_widget(layout)

    def start_trading(self, instance):
        """启动全自动交易"""
        symbols = get_config().get("strategy.symbols", ["000001", "510050"])
        strategies = [{"class": info[1], "params": info[2], "enabled": True}
                     for info in [b.strategy_info for b in self.switches]]

        def ui_callback(event):
            Clock.schedule_once(lambda dt: self._handle_event(event), 0)

        success = _scheduler.start(account_id=1, symbols=symbols, strategies=strategies,
                                  on_ui_update=ui_callback)
        popup = Popup(title="启动结果",
                     content=Label(text="✅ 全自动交易已启动" if success else "❌ 启动失败"),
                     size_hint=(0.7, 0.3))
        popup.open()

    def _handle_event(self, event):
        pass  # 事件处理由调度器驱动


# ============================================================
# 交易记录页
# ============================================================
class TradeScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        layout = ScrollView()
        self.content = GridLayout(cols=1, spacing=dp(6), padding=dp(12), size_hint_y=None)
        self.content.bind(minimum_height=self.content.setter("height"))

        self.content.add_widget(Label(text="📋 交易记录", font_size=dp(20), bold=True,
                                      size_hint_y=None, height=dp(40)))

        self.trades_list = GridLayout(cols=1, spacing=dp(4), size_hint_y=None)
        self.trades_list.bind(minimum_height=self.trades_list.setter("height"))
        self.content.add_widget(self.trades_list)

        layout.add_widget(self.content)
        self.add_widget(layout)
        Clock.schedule_interval(self.refresh, 10)

    def refresh(self, dt=None):
        try:
            from data.database import get_db
            from data.models import Trade
            db = get_db()
            session = db.get_session()
            trades = session.query(Trade).order_by(Trade.created_at.desc()).limit(30).all()
            session.close()

            self.trades_list.clear_widgets()
            for t in trades:
                color = (0, 1, 0.4, 1) if t.direction == "BUY" else (1, 0.3, 0.3, 1)
                self.trades_list.add_widget(Label(
                    text=f"{'🟢买入' if t.direction=='BUY' else '🔴卖出'} "
                         f"{t.symbol} {t.symbol_name}\n"
                         f"{t.volume}股 @ {t.price:.2f}  金额:{t.amount:.2f}  "
                         f"费用:{t.commission:.2f}",
                    font_size=dp(11), color=color,
                    size_hint_y=None, height=dp(44), halign="left",
                ))
        except Exception:
            pass


# ============================================================
# 报表页
# ============================================================
class ReportScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        layout = ScrollView()
        self.content = GridLayout(cols=1, spacing=dp(10), padding=dp(12), size_hint_y=None)
        self.content.bind(minimum_height=self.content.setter("height"))

        self.content.add_widget(Label(text="📊 报表", font_size=dp(20), bold=True,
                                      size_hint_y=None, height=dp(40)))

        btn_daily = Button(text="生成本日日報", size_hint_y=None, height=dp(44))
        btn_daily.bind(on_press=lambda x: self.generate("daily"))
        self.content.add_widget(btn_daily)

        btn_monthly = Button(text="生成本月月報", size_hint_y=None, height=dp(44))
        btn_monthly.bind(on_press=lambda x: self.generate("monthly"))
        self.content.add_widget(btn_monthly)

        btn_yearly = Button(text="生成本年年報", size_hint_y=None, height=dp(44))
        btn_yearly.bind(on_press=lambda x: self.generate("yearly"))
        self.content.add_widget(btn_yearly)

        self.result_label = Label(text="", font_size=dp(12), size_hint_y=None, height=dp(60))
        self.content.add_widget(self.result_label)

        layout.add_widget(self.content)
        self.add_widget(layout)

    def generate(self, rtype):
        try:
            if rtype == "daily":
                path = _reporter.generate_daily_report(1)
            elif rtype == "monthly":
                path = _reporter.generate_monthly_report(1)
            else:
                path = _reporter.generate_yearly_report(1)
            self.result_label.text = f"✅ 报表已生成\n📁 {path}" if path else "❌ 生成失败"
        except Exception as e:
            self.result_label.text = f"❌ 异常: {e}"


# ============================================================
# 设置页
# ============================================================
class SettingsScreen(Screen):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        layout = ScrollView()
        self.content = GridLayout(cols=1, spacing=dp(10), padding=dp(12), size_hint_y=None)
        self.content.bind(minimum_height=self.content.setter("height"))

        self.content.add_widget(Label(text="⚙ 系统设置", font_size=dp(20), bold=True,
                                      size_hint_y=None, height=dp(40)))

        # 初始资金
        self.content.add_widget(Label(text="初始资金:", font_size=dp(14), size_hint_y=None, height=dp(24)))
        self.cash_btn = Button(text="设置 100,000 元", size_hint_y=None, height=dp(40))
        self.cash_btn.bind(on_press=self.set_capital)
        self.content.add_widget(self.cash_btn)

        # 交易标的
        self.content.add_widget(Label(text="交易标的:", font_size=dp(14), size_hint_y=None, height=dp(24)))
        self.symbols_label = Label(text="000001, 000002, 510050", font_size=dp(12),
                                   size_hint_y=None, height=dp(30))
        self.content.add_widget(self.symbols_label)

        # 止损参数
        self.content.add_widget(Label(text="风控参数:", font_size=dp(14), size_hint_y=None, height=dp(24)))
        self.risk_label = Label(text="止损:-5%  止盈:+15%  仓位上限:30%",
                                font_size=dp(12), size_hint_y=None, height=dp(30))
        self.content.add_widget(self.risk_label)

        # 免责声明
        self.content.add_widget(Label(
            text="\n⚠ 免责声明\n\n"
                 "本APP所有买卖信号及策略输出\n"
                 "仅为数据计算参考，\n"
                 "不构成任何投资建议。\n"
                 "股市有风险，投资需谨慎。\n"
                 "本APP不对接任何实盘交易通道。\n",
            font_size=dp(11), color=(1, 0.7, 0.3, 1),
            size_hint_y=None, height=dp(160),
        ))

        layout.add_widget(self.content)
        self.add_widget(layout)

    def set_capital(self, instance):
        _account.reset_capital(1, 100000.0)
        popup = Popup(title="资金设置", content=Label(text="✅ 初始资金已设为 100,000 元"),
                     size_hint=(0.7, 0.3))
        popup.open()


# ============================================================
# 屏幕管理器
# ============================================================
class CrayfishScreenManager(ScreenManager):
    pass


# ============================================================
# Kivy App 主类
# ============================================================
class CrayfishQuantApp(App):
    """🦞 CrayfishQuant 移动端主应用"""

    title = "🦞 CrayfishQuant"

    def build(self):
        # 设置窗口背景色
        Window.clearcolor = (0.06, 0.06, 0.12, 1)

        # 初始化数据库
        db = get_db()
        db.init_database()

        # 确保存在默认账户
        acc = _account.get_account(1)
        if acc is None:
            _account.create_account(initial_capital=get_config().get("account.initial_capital", 100000.0))

        # 创建屏幕管理器
        sm = CrayfishScreenManager()

        sm.add_widget(DashboardScreen(name="dashboard"))
        sm.add_widget(StrategyScreen(name="strategy"))
        sm.add_widget(TradeScreen(name="trades"))
        sm.add_widget(ReportScreen(name="reports"))
        sm.add_widget(SettingsScreen(name="settings"))

        return sm

    def on_start(self):
        _logger.info("🦞 CrayfishQuant APP 启动")

    def on_stop(self):
        _logger.info("APP 关闭")
        if _scheduler.state != "STOPPED":
            _scheduler.stop()


# ============================================================
# 入口
# ============================================================
if __name__ == "__main__":
    CrayfishQuantApp().run()
