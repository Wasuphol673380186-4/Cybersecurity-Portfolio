#!/usr/bin/env python3
# =============================================================
# admin.py - Admin Dashboard Routes
# =============================================================
# ไฟล์นี้ทำหน้าที่:
# 1. Generate Accounts: สุ่มสร้างบัญชี Voucher
# 2. Manage Accounts: ดูรายการบัญชี, Revoke (ตัดเน็ต)
# 3. Log Viewer: ดูประวัติ DNS Logs
# 4. Traffic Flow Viewer: ดู Network Flow Logs (conntrack)
# =============================================================

from flask import Blueprint, render_template, request, redirect, url_for, flash, abort

from app.database import (
    create_accounts,
    get_all_accounts,
    revoke_account,
    delete_account,
    reset_used_bytes,
    get_access_logs,
    delete_log,
    clear_all_logs,
    get_traffic_logs,
    delete_traffic_log,
    clear_all_traffic_logs
)
from app.captive_portal import remove_mac_internet

# สร้าง Blueprint สำหรับ Admin
admin_bp = Blueprint("admin", __name__, url_prefix="/admin")


@admin_bp.before_request
def restrict_to_local():
    """
    จำกัดให้เข้า Admin Dashboard ได้เฉพาะจาก Local Machine เท่านั้น
    (127.0.0.1, 10.0.0.1 หรือ IP ของเครื่อง Hotspot)
    """
    allowed_ips = ["127.0.0.1", "::1", "10.0.0.1"]
    if request.remote_addr not in allowed_ips:
        abort(403)  # Forbidden


# =============================================================
# Dashboard หน้าหลัก
# =============================================================

@admin_bp.route("/")
def dashboard():
    """หน้า Admin Dashboard หลัก"""
    accounts = get_all_accounts()

    # สรุปสถิติ
    total_accounts = len(accounts)
    active_accounts = sum(1 for a in accounts if a["is_active"])
    bound_accounts = sum(1 for a in accounts if a["mac_address"])

    return render_template("admin/dashboard.html",
                           total_accounts=total_accounts,
                           active_accounts=active_accounts,
                           bound_accounts=bound_accounts)


# =============================================================
# Generate Accounts - สร้างบัญชี Voucher
# =============================================================

@admin_bp.route("/generate", methods=["GET", "POST"])
def generate():
    """
    หน้าสร้างบัญชี Voucher
    
    GET:  แสดงฟอร์มกรอกจำนวนบัญชีและโควต้า
    POST: สุ่มสร้างบัญชีตามที่ระบุ แล้วแสดงผลลัพธ์
    """
    created_accounts = []

    if request.method == "POST":
        try:
            count = int(request.form.get("count", 1))
            quota_gb = float(request.form.get("quota_gb", 1))

            # ตรวจสอบค่าที่ใส่
            if count < 1 or count > 100:
                flash("จำนวนบัญชีต้องอยู่ระหว่าง 1-100", "danger")
                return redirect(url_for("admin.generate"))

            if quota_gb < 0.1 or quota_gb > 100:
                flash("โควต้าต้องอยู่ระหว่าง 0.1-100 GB", "danger")
                return redirect(url_for("admin.generate"))

            created_accounts = create_accounts(count, quota_gb)
            flash(f"สร้างบัญชีสำเร็จ {len(created_accounts)} บัญชี", "success")

        except (ValueError, TypeError):
            flash("ข้อมูลไม่ถูกต้อง กรุณาตรวจสอบ", "danger")
            return redirect(url_for("admin.generate"))

    return render_template("admin/generate.html", created_accounts=created_accounts)


# =============================================================
# Manage Accounts - จัดการบัญชี
# =============================================================

@admin_bp.route("/accounts")
def accounts():
    """แสดงรายการบัญชีทั้งหมดพร้อมข้อมูลโควต้าและสถานะ"""
    all_accounts = get_all_accounts()

    # เพิ่มข้อมูลคำนวณให้แต่ละบัญชี
    for acc in all_accounts:
        acc["quota_gb"] = round(acc["quota_bytes"] / (1024**3), 2)
        acc["used_gb"] = round(acc["used_bytes"] / (1024**3), 2)
        remaining = acc["quota_bytes"] - acc["used_bytes"]
        acc["remaining_gb"] = round(max(0, remaining) / (1024**3), 2)
        # คำนวณเปอร์เซ็นต์การใช้งาน
        if acc["quota_bytes"] > 0:
            acc["usage_percent"] = min(100, round(acc["used_bytes"] / acc["quota_bytes"] * 100, 1))
        else:
            acc["usage_percent"] = 0

    return render_template("admin/accounts.html", accounts=all_accounts)


@admin_bp.route("/revoke/<int:account_id>", methods=["POST"])
def revoke(account_id):
    """
    ระงับบัญชีและตัดอินเทอร์เน็ต
    
    Flow:
    1. เซ็ต is_active=0 ใน DB
    2. ลบกฎ iptables ของ MAC Address นั้น (ตัดเน็ตทันที)
    """
    account = revoke_account(account_id)

    if account and account.get("mac_address"):
        # ลบกฎ iptables เพื่อตัดอินเทอร์เน็ตทันที
        try:
            remove_mac_internet(account["mac_address"])
            flash(f"ระงับบัญชี {account['username']} และตัดอินเทอร์เน็ตเรียบร้อย", "success")
        except Exception as e:
            flash(f"ระงับบัญชีแล้ว แต่เกิดข้อผิดพลาดในการลบกฎ Firewall: {e}", "warning")
    elif account:
        flash(f"ระงับบัญชี {account['username']} เรียบร้อย (ไม่มี MAC ผูกอยู่)", "success")
    else:
        flash("ไม่พบบัญชีที่ระบุ", "danger")

    return redirect(url_for("admin.accounts"))


@admin_bp.route("/reset_usage/<int:account_id>", methods=["POST"])
def reset_usage(account_id):
    """รีเซ็ต used_bytes เป็น 0 และเปิดใช้บัญชีใหม่"""
    account = reset_used_bytes(account_id)
    if account:
        flash(f"รีเซ็ตการใช้งาน {account['username']} เรียบร้อยแล้ว", "success")
    else:
        flash("ไม่พบบัญชีที่ระบุ", "danger")
    return redirect(url_for("admin.accounts"))


@admin_bp.route("/delete_account/<int:account_id>", methods=["POST"])
def delete_account_route(account_id):
    """
    ลบบัญชีออกจากระบบทั้งหมด (ทั้ง DB และ iptables)
    """
    account = delete_account(account_id)

    if account and account.get("mac_address") and account.get("is_active"):
        try:
            remove_mac_internet(account["mac_address"])
        except Exception:
            pass

    if account:
        flash(f"ลบบัญชี {account['username']} เรียบร้อยแล้ว", "success")
    else:
        flash("ไม่พบบัญชีที่ระบุ", "danger")

    return redirect(url_for("admin.accounts"))


# =============================================================
# Log Viewer - ดูประวัติ DNS Logs
# =============================================================

@admin_bp.route("/logs")
def logs():
    """
    แสดงประวัติการเข้าโดเมน (DNS Logs)
    รองรับการค้นหาด้วย parameter ?search=...
    """
    search = request.args.get("search", "").strip()
    access_logs = get_access_logs(limit=500, search=search if search else None)
    return render_template("admin/logs.html", logs=access_logs, search=search)


@admin_bp.route("/delete_log/<int:log_id>", methods=["POST"])
def delete_log_route(log_id):
    """ลบ log รายการเดียว"""
    delete_log(log_id)
    flash("ลบ log เรียบร้อยแล้ว", "success")
    return redirect(url_for("admin.logs"))


@admin_bp.route("/clear_logs", methods=["POST"])
def clear_logs_route():
    """ลบ log ทั้งหมด"""
    clear_all_logs()
    flash("ล้าง DNS Logs ทั้งหมดเรียบร้อยแล้ว", "success")
    return redirect(url_for("admin.logs"))


# =============================================================
# Traffic Flow Viewer - ดู Network Flow Logs
# =============================================================

# Port -> Service Name mapping
PORT_SERVICE_MAP = {
    20: "FTP-Data", 21: "FTP", 22: "SSH", 23: "Telnet",
    25: "SMTP", 53: "DNS", 67: "DHCP", 68: "DHCP",
    80: "HTTP", 110: "POP3", 123: "NTP", 143: "IMAP",
    443: "HTTPS", 445: "SMB", 465: "SMTPS", 587: "SMTP",
    993: "IMAPS", 995: "POP3S", 1080: "SOCKS",
    1194: "OpenVPN", 1433: "MSSQL", 1723: "PPTP",
    3306: "MySQL", 3389: "RDP", 5432: "PostgreSQL",
    5900: "VNC", 6379: "Redis", 8080: "HTTP-Alt",
    8443: "HTTPS-Alt", 8888: "HTTP-Alt", 27017: "MongoDB",
}


@admin_bp.route("/traffic")
def traffic():
    """
    แสดง Network Flow Logs (conntrack)
    รองรับการค้นหาด้วย ?search=...
    """
    search = request.args.get("search", "").strip()
    traffic_logs = get_traffic_logs(limit=500, search=search if search else None)

    # Map dst_port -> service name
    for log in traffic_logs:
        port = log.get("dst_port")
        log["service"] = PORT_SERVICE_MAP.get(port, str(port) if port else "N/A")

    return render_template("admin/traffic.html",
                           logs=traffic_logs,
                           search=search)


@admin_bp.route("/delete_traffic_log/<int:log_id>", methods=["POST"])
def delete_traffic_log_route(log_id):
    """ลบ traffic log รายการเดียว"""
    delete_traffic_log(log_id)
    flash("ลบ traffic log เรียบร้อยแล้ว", "success")
    return redirect(url_for("admin.traffic"))


@admin_bp.route("/clear_traffic_logs", methods=["POST"])
def clear_traffic_logs_route():
    """ลบ traffic log ทั้งหมด"""
    clear_all_traffic_logs()
    flash("ล้าง Traffic Logs ทั้งหมดเรียบร้อยแล้ว", "success")
    return redirect(url_for("admin.traffic"))
