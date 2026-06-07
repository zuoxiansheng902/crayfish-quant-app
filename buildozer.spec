# -*- coding: utf-8 -*-
"""
Buildozer 打包配置
==================
将 CrayfishQuant 打包为 Android APK。
仅用于个人本地安装，不做应用商店上架配置。

使用方式:
    1. 在 Linux/WSL2 环境中安装 buildozer:
       pip install buildozer
    
    2. 运行打包:
       buildozer android debug
    
    3. APK 输出位置:
       ./bin/crayfish_quant-1.0.0-debug.apk
"""

[app]
title = "CrayfishQuant"
package.name = "crayfish_quant"
package.domain = "local.crayfish"
source.dir = .
source.include_exts = py,png,jpg,ttf,wav,kv,json,yaml,html,css,db
version = "1.0.0"

requirements = python3,kivy==2.3.0,pillow,backtrader,akshare,pandas,numpy,sqlalchemy,matplotlib,requests,lxml,beautifulsoup4,python-dateutil,pytz,pyyaml,jinja2

orientation = portrait
fullscreen = 0
log_level = 2

android.permissions = INTERNET,FOREGROUND_SERVICE,WAKE_LOCK,RECEIVE_BOOT_COMPLETED,REQUEST_IGNORE_BATTERY_OPTIMIZATIONS
android.api = 30
android.minapi = 26
android.ndk = 25c
android.sdk = 34
android.arch = arm64-v8a

android.allow_backup = False
android.presplash_color = #1A1A2E
android.add_src =

p4a.branch = develop

# 不配置以下内容（个人本地使用，不上架商店）：
# android.release = False
# android.signature = False
# android.entrypoint = 
