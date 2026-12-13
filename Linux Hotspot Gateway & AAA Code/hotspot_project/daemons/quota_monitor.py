#!/usr/bin/env python3
# =============================================================
# quota_monitor.py - Daemon 1: ตรวจสอบโควต้าอินเทอร์เน็ต
# =============================================================
# Daemon นี้ทำหน้าที่:
# 1. วนลูปทุก N วินาที
# 2. ใช้คำสั่ง iptables -v -n -L HOTSPOT_FORWARD เพื่อนับ Bytes
#    ของแต่ละ MAC Address ที่ได้รับอนุญาตให้ออกเน็ต
# 3. นำ Bytes ที่นับได้ไปบวกใน used_bytes ของบัญชีใน DB
# 4. หากทะลุโควต้า -> ลบกฎ iptables ตัดเน็ตทันที
# 5. รีเซ็ต Counter ของ iptables หลังอ่านค่าเสร็จ
# =============================================================

import subprocess
import re
import time
import sys
import os
import signal

# เพิ่ม Project Root เข้า Python Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import (
    get_active_accounts_with_mac,
    update_used_bytes,
    get_account_by_mac
)
from app.captive_portal import remove_mac_internet

# --- ตัวแปรตั้งค่า ---
CHECK_INTERVAL = 30  # ตรวจสอบทุก 30 วินาที
RUNNING = True       # Flag สำหรับหยุด Daemon


def signal_handler(signum, frame):
    """จัดการ Signal เพื่อหยุด Daemon อย่างสุภาพ"""
    global RUNNING
    print(f"[Quota Monitor] Received signal {signum}, shutting down...")
    RUNNING = False


def get_mac_by_ip(client_ip):
    """ค้น MAC Address จาก ARP table โดยใช้ IP"""
    try:
        with open("/proc/net/arp", "r") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4 and parts[0] == client_ip:
                    return parts[3].lower()
    except FileNotFoundError:
        pass
    return None


def get_iptables_byte_counters():
    """
    อ่าน Byte Counter จาก iptables HOTSPOT_FORWARD chain (upload)
    และ HOTSPOT_INBOUND chain (download) แล้วรวมต่อ MAC

    Returns:
        dict: {mac_address: total_bytes, ...}
    """
    mac_bytes = {}

    # --- Upload: อ่านจาก HOTSPOT_FORWARD (จับด้วย MAC source) ---
    try:
        result = subprocess.run(
            ["iptables", "-v", "-n", "-L", "HOTSPOT_FORWARD", "-x"],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0:
            for line in result.stdout.strip().split("\n"):
                mac_match = re.search(r"MAC\s+([0-9A-Fa-f:]{17})", line)
                if mac_match and "ACCEPT" in line:
                    mac = mac_match.group(1).lower()
                    parts = line.split()
                    if len(parts) >= 2:
                        try:
                            mac_bytes[mac] = mac_bytes.get(mac, 0) + int(parts[1])
                        except ValueError:
                            continue
        else:
            print(f"[Quota Monitor] HOTSPOT_FORWARD error: {result.stderr}")
    except Exception as e:
        print(f"[Quota Monitor] Error reading HOTSPOT_FORWARD: {e}")

    # --- Download: อ่านจาก HOTSPOT_INBOUND (จับด้วย destination IP แล้วระบุ MAC ผ่าน ARP) ---
    try:
        result = subprocess.run(
            ["iptables", "-v", "-n", "-L", "HOTSPOT_INBOUND", "-x"],
            capture_output=True, text=True, timeout=10
        )
        if result.returncode == 0:
            for line in result.stdout.strip().split("\n"):
                if "ACCEPT" not in line:
                    continue
                parts = line.split()
                # format: pkts bytes target prot opt in out source destination
                if len(parts) < 9:
                    continue
                dest_ip = parts[8]
                # ข้าม catch-all rule (0.0.0.0/0)
                if not re.match(r"^\d+\.\d+\.\d+\.\d+$", dest_ip):
                    continue
                try:
                    dl_bytes = int(parts[1])
                    if dl_bytes <= 0:
                        continue
                    mac = get_mac_by_ip(dest_ip)
                    if mac:
                        mac_bytes[mac] = mac_bytes.get(mac, 0) + dl_bytes
                except ValueError:
                    continue
        else:
            print(f"[Quota Monitor] HOTSPOT_INBOUND error: {result.stderr}")
    except Exception as e:
        print(f"[Quota Monitor] Error reading HOTSPOT_INBOUND: {e}")

    return mac_bytes


def reset_iptables_counters():
    """
    รีเซ็ต Byte Counter ของ HOTSPOT_FORWARD และ HOTSPOT_INBOUND chains
    เพื่อให้รอบถัดไปนับ Bytes ใหม่ตั้งแต่ 0
    """
    for chain in ["HOTSPOT_FORWARD", "HOTSPOT_INBOUND"]:
        try:
            subprocess.run(
                ["iptables", "-Z", chain],
                capture_output=True, timeout=10
            )
        except Exception as e:
            print(f"[Quota Monitor] Error resetting {chain} counters: {e}")


def check_and_enforce_quotas():
    """
    ตรวจสอบโควต้าของทุกบัญชีที่กำลังใช้งาน
    
    Flow:
    1. อ่าน Byte Counter จาก iptables
    2. สำหรับแต่ละ MAC ที่มี Traffic -> อัปเดต used_bytes ใน DB
    3. ถ้าทะลุโควต้า -> ลบกฎ iptables ตัดเน็ตทันที
    4. รีเซ็ต Counter
    """
    mac_bytes = get_iptables_byte_counters()

    if not mac_bytes:
        return  # ไม่มี Traffic ใหม่

    for mac, bytes_used in mac_bytes.items():
        if bytes_used <= 0:
            continue  # ไม่มี Traffic

        # หาบัญชีจาก MAC Address
        account = get_account_by_mac(mac)
        if not account:
            continue

        # อัปเดต used_bytes
        updated = update_used_bytes(account["id"], bytes_used)

        if updated:
            remaining = updated["quota_bytes"] - updated["used_bytes"]
            remaining_mb = remaining / (1024 * 1024)

            # ถ้าทะลุโควต้า -> ตัดเน็ต
            if remaining <= 0:
                print(f"[Quota Monitor] QUOTA EXCEEDED for {account['username']} "
                      f"(MAC: {mac}) - Cutting internet!")
                try:
                    remove_mac_internet(mac)
                except Exception as e:
                    print(f"[Quota Monitor] Error removing MAC {mac}: {e}")
            elif remaining_mb < 100:
                # แจ้งเตือนเมื่อเหลือน้อยกว่า 100 MB
                print(f"[Quota Monitor] LOW QUOTA: {account['username']} "
                      f"has {remaining_mb:.1f} MB remaining")

    # รีเซ็ต Counter หลังอ่านค่าเสร็จ
    reset_iptables_counters()


def main():
    """Main Loop ของ Quota Monitor Daemon"""
    # ลงทะเบียน Signal Handler
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    print(f"[Quota Monitor] Started (check every {CHECK_INTERVAL}s)")

    while RUNNING:
        try:
            check_and_enforce_quotas()
        except Exception as e:
            print(f"[Quota Monitor] Unexpected error: {e}")

        # Sleep แบบแบ่งเป็นช่วงสั้นๆ เพื่อให้หยุดได้เร็ว
        for _ in range(CHECK_INTERVAL):
            if not RUNNING:
                break
            time.sleep(1)

    print("[Quota Monitor] Stopped.")


if __name__ == "__main__":
    main()
