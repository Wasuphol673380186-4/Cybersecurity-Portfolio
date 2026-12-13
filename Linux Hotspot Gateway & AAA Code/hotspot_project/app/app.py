#!/usr/bin/env python3
# =============================================================
# app.py - Flask Application Entry Point
# =============================================================
# ไฟล์นี้ทำหน้าที่:
# 1. สร้าง Flask Application Instance
# 2. ลงทะเบียน Blueprints (Captive Portal + Admin)
# 3. Initialize Database
# 4. รันเป็น Web Server
# =============================================================

import argparse
import os
import secrets

from flask import Flask

from app.database import init_db
from app.captive_portal import captive_bp
from app.admin import admin_bp


def create_app():
    """สร้างและตั้งค่า Flask Application"""
    app = Flask(
        __name__,
        template_folder=os.path.join(os.path.dirname(__file__), "templates"),
        static_folder=os.path.join(os.path.dirname(__file__), "static")
    )

    # Secret Key สำหรับ Flash Messages (Session)
    app.secret_key = secrets.token_hex(32)

    # ลงทะเบียน Blueprints
    app.register_blueprint(captive_bp)   # Routes: /, /login, /generate_204, etc.
    app.register_blueprint(admin_bp)     # Routes: /admin, /admin/generate, etc.

    # Initialize Database
    init_db()

    return app


# =============================================================
# Entry Point - รันเป็น Web Server
# =============================================================
if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Hotspot Gateway - Flask Web Server")
    parser.add_argument("--host", default="10.0.0.1", help="IP Address to bind (default: 10.0.0.1)")
    parser.add_argument("--port", type=int, default=80, help="Port to listen on (default: 80)")
    args = parser.parse_args()

    app = create_app()

    print(f"[INFO] Starting Flask on {args.host}:{args.port}")
    print(f"[INFO] Captive Portal: http://{args.host}/")
    print(f"[INFO] Admin Panel:    http://{args.host}/admin")

    # threaded=True เพื่อรองรับหลาย Client พร้อมกัน
    app.run(host=args.host, port=args.port, debug=False, threaded=True)
