#!/usr/bin/env python3
# =============================================================
# captive_portal.py - Captive Portal Routes (User Login)
# =============================================================
# ไฟล์นี้ทำหน้าที่:
# 1. แสดงหน้า Login สำหรับผู้ใช้ที่เกาะ Wi-Fi
# 2. ตรวจสอบสิทธิ์ (Username/Password + MAC Binding)
# 3. เพิ่มกฎ iptables ปล่อยให้ MAC ออกเน็ตได้
# =============================================================

import subprocess
import re
from flask import Blueprint, render_template, request, redirect, url_for, flash

from app.database import authenticate_user

# สร้าง Blueprint สำหรับ Captive Portal
captive_bp = Blueprint("captive", __name__)

# --- ตัวแปร Network (ต้องตรงกับ start_hotspot.sh) ---
WIFI_INTERFACE = "wlp0s20f3"
LAN_INTERFACE = "enxc8a362d17cb5"


def get_client_mac(client_ip):
    """
    แปลง IP Address ของ Client เป็น MAC Address
    โดยอ่านจาก ARP Table ของระบบ (/proc/net/arp)
    
    Args:
        client_ip (str): IP Address ของ Client
    
    Returns:
        str: MAC Address (lowercase) หรือ None ถ้าหาไม่เจอ
    """
    try:
        with open("/proc/net/arp", "r") as f:
            for line in f.readlines()[1:]:  # ข้ามบรรทัดแรก (Header)
                parts = line.split()
                if len(parts) >= 4 and parts[0] == client_ip:
                    mac = parts[3].lower()
                    # ตรวจสอบรูปแบบ MAC Address
                    if re.match(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac):
                        return mac
    except FileNotFoundError:
        pass
    return None


def get_ip_by_mac(mac_address):
    """
    ค้นหา IP Address จาก ARP Table โดยใช้ MAC Address
    (ตรงข้ามจาก get_client_mac)
    """
    try:
        with open("/proc/net/arp", "r") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[3].lower() == mac_address.lower():
                    return parts[0]
    except FileNotFoundError:
        pass
    return None


def allow_mac_internet(mac_address, client_ip=None):
    """
    เพิ่มกฎ iptables เพื่อปล่อยให้ MAC Address นี้ออกอินเทอร์เน็ตได้

    กฎที่เพิ่ม:
    1. HOTSPOT_FORWARD: อนุญาต Forward traffic จาก MAC นี้ออก LAN (นับ upload)
    2. HOTSPOT_INBOUND: นับ Download bytes ผ่าน destination IP
    3. HOTSPOT_PORTAL: ข้าม Captive Portal Redirect สำหรับ MAC นี้

    Args:
        mac_address (str): MAC Address ที่จะอนุญาต
        client_ip (str): IP Address ของ Client (สำหรับนับ download)
    """
    mac_upper = mac_address.upper()

    # กฎที่ 1: อนุญาตให้ Forward traffic ออกอินเทอร์เน็ต (upload counting)
    # แทรกที่ตำแหน่งแรก (ก่อน DROP rule) ใน HOTSPOT_FORWARD chain
    subprocess.run([
        "iptables", "-I", "HOTSPOT_FORWARD", "1",
        "-m", "mac", "--mac-source", mac_upper,
        "-j", "ACCEPT"
    ], check=True)

    # กฎที่ 2: นับ Download bytes ผ่าน destination IP (download counting)
    # แทรกก่อน ACCEPT เริ่มต้นใน HOTSPOT_INBOUND chain
    if client_ip:
        subprocess.run([
            "iptables", "-I", "HOTSPOT_INBOUND", "1",
            "-d", client_ip,
            "-j", "ACCEPT"
        ], check=False)

    # กฎที่ 3: ข้าม Captive Portal Redirect (RETURN = ไม่ Redirect ไปหน้า Login)
    # แทรกที่ตำแหน่งแรกใน HOTSPOT_PORTAL chain
    subprocess.run([
        "iptables", "-t", "nat", "-I", "HOTSPOT_PORTAL", "1",
        "-m", "mac", "--mac-source", mac_upper,
        "-j", "RETURN"
    ], check=True)


def remove_mac_internet(mac_address):
    """
    ลบกฎ iptables เพื่อตัดอินเทอร์เน็ตของ MAC Address นี้

    Args:
        mac_address (str): MAC Address ที่จะตัดเน็ต
    """
    mac_upper = mac_address.upper()

    # ลบกฎ Forward (upload)
    subprocess.run([
        "iptables", "-D", "HOTSPOT_FORWARD",
        "-m", "mac", "--mac-source", mac_upper,
        "-j", "ACCEPT"
    ], check=False)  # check=False เพราะกฎอาจไม่มีอยู่

    # ลบกฎ Inbound (download) โดยค้น IP จาก ARP table
    client_ip = get_ip_by_mac(mac_address)
    if client_ip:
        subprocess.run([
            "iptables", "-D", "HOTSPOT_INBOUND",
            "-d", client_ip,
            "-j", "ACCEPT"
        ], check=False)

    # ลบกฎ NAT (Captive Portal bypass)
    subprocess.run([
        "iptables", "-t", "nat", "-D", "HOTSPOT_PORTAL",
        "-m", "mac", "--mac-source", mac_upper,
        "-j", "RETURN"
    ], check=False)


# =============================================================
# Routes
# =============================================================

@captive_bp.route("/", methods=["GET"])
def login_page():
    """แสดงหน้า Login ของ Captive Portal"""
    return render_template("login.html")


@captive_bp.route("/login", methods=["POST"])
def login():
    """
    ประมวลผล Login Form
    
    Flow:
    1. รับ username/password จาก form
    2. หา MAC Address จาก IP ของ Client
    3. เรียก authenticate_user() เพื่อเช็ค DB + MAC Binding
    4. ถ้าผ่าน -> เพิ่มกฎ iptables ปล่อยเน็ต -> Redirect ไปหน้า Success
    5. ถ้าไม่ผ่าน -> แสดง Error กลับไปหน้า Login
    """
    username = request.form.get("username", "").strip()
    password = request.form.get("password", "").strip()

    if not username or not password:
        flash("กรุณากรอกชื่อผู้ใช้และรหัสผ่าน", "danger")
        return redirect(url_for("captive.login_page"))

    # หา MAC Address จาก IP ของ Client
    client_ip = request.remote_addr
    client_mac = get_client_mac(client_ip)

    if not client_mac:
        flash("ไม่สามารถระบุ MAC Address ของอุปกรณ์ได้ กรุณาลองใหม่อีกครั้ง", "danger")
        return redirect(url_for("captive.login_page"))

    # ตรวจสอบสิทธิ์
    result = authenticate_user(username, password, client_mac)

    if result["success"]:
        # เพิ่มกฎ iptables ปล่อยให้ MAC นี้ออกเน็ตได้ (ส่ง client_ip สำหรับนับ download)
        try:
            allow_mac_internet(client_mac, client_ip)
        except subprocess.CalledProcessError as e:
            flash(f"เกิดข้อผิดพลาดในการตั้งค่า Firewall: {e}", "danger")
            return redirect(url_for("captive.login_page"))

        # คำนวณโควต้าคงเหลือ
        account = result["account"]
        remaining_bytes = account["quota_bytes"] - account["used_bytes"]
        remaining_gb = remaining_bytes / (1024 * 1024 * 1024)

        return render_template("success.html",
                               username=username,
                               remaining_gb=round(remaining_gb, 2),
                               mac_address=client_mac)
    else:
        flash(result["message"], "danger")
        return redirect(url_for("captive.login_page"))


# --- Captive Portal Detection Endpoints ---
# Android, iOS และ OS อื่นๆ จะเช็ค URL เหล่านี้เพื่อตรวจจับ Captive Portal
# เราจะ Redirect ทั้งหมดไปหน้า Login

@captive_bp.route("/generate_204")
@captive_bp.route("/gen_204")
def android_captive_check():
    """Android Captive Portal Detection"""
    return redirect(url_for("captive.login_page"))


@captive_bp.route("/hotspot-detect.html")
@captive_bp.route("/library/test/success.html")
def apple_captive_check():
    """Apple (iOS/macOS) Captive Portal Detection"""
    return redirect(url_for("captive.login_page"))


@captive_bp.route("/ncsi.txt")
@captive_bp.route("/connecttest.txt")
def windows_captive_check():
    """Windows Captive Portal Detection"""
    return redirect(url_for("captive.login_page"))


@captive_bp.route("/canonical.html")
def firefox_captive_check():
    """Firefox Captive Portal Detection"""
    return redirect(url_for("captive.login_page"))
