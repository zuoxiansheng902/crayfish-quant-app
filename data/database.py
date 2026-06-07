# -*- coding: utf-8 -*-
"""
CrayfishQuant — 数据库管理器
===============================
SQLite + SQLAlchemy ORM 封装。
纯本地存储，不对接任何远程数据库。

pip 依赖: pip install sqlalchemy>=2.0.0
"""

import os
import shutil
import sys
from datetime import datetime
from pathlib import Path
from typing import Optional
from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker, Session
from .models import Base

_ANDROID_DB_DIR = "/data/data/local.crayfish/crayfish_quant/data"
_DESKTOP_DB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "data")

class DatabaseManager:
    """SQLite 数据库管理器（单例模式）"""

    _instance: Optional["DatabaseManager"] = None

    def __new__(cls, db_path: str = None):
        if cls._instance is None:
            cls._instance = super().__new__(cls)
            cls._instance._initialized = False
        return cls._instance

    def __init__(self, db_path: str = None):
        if self._initialized:
            return
        self._initialized = True

        if db_path is None:
            if hasattr(sys, "getandroidapilevel"):
                os.makedirs(_ANDROID_DB_DIR, exist_ok=True)
                db_path = os.path.join(_ANDROID_DB_DIR, "crayfish.db")
            else:
                os.makedirs(_DESKTOP_DB_DIR, exist_ok=True)
                db_path = os.path.join(_DESKTOP_DB_DIR, "crayfish.db")

        self._db_path = db_path
        self._engine = create_engine(f"sqlite:///{db_path}", echo=False)
        self._Session = sessionmaker(bind=self._engine)

    def init_database(self) -> bool:
        """建表"""
        try:
            Base.metadata.create_all(self._engine)
            # WAL模式提升并发性能
            with self._engine.connect() as conn:
                conn.execute(text("PRAGMA journal_mode=WAL"))
                conn.execute(text("PRAGMA synchronous=NORMAL"))
                conn.commit()
            return True
        except Exception as e:
            print(f"数据库初始化失败: {e}")
            return False

    def get_session(self) -> Session:
        return self._Session()

    @property
    def db_path(self) -> str:
        return self._db_path

    @property
    def engine(self):
        return self._engine

    def backup(self, target_path: str = None) -> str:
        """备份SQLite数据库文件"""
        if target_path is None:
            backup_dir = os.path.join(os.path.dirname(self._db_path), "backups")
            os.makedirs(backup_dir, exist_ok=True)
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            target_path = os.path.join(backup_dir, f"crayfish_backup_{ts}.db")
        shutil.copy2(self._db_path, target_path)
        return target_path

    def close(self):
        self._engine.dispose()

def get_db(db_path: str = None) -> DatabaseManager:
    """获取全局数据库管理器单例"""
    db = DatabaseManager(db_path)
    db.init_database()
    return db
