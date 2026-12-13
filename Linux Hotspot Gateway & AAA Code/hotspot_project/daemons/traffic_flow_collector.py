#!/usr/bin/env python3
# =============================================================
# traffic_flow_collector.py - Daemon 3: Network Flow Logging
# =============================================================
# Daemon นี้ทำหน้าที่:
# 1. ใช้ conntrack -E -e NEW ดักจับ Connection ใหม่แบบเรียลไทม์
# 2. สกัด Source IP/Port, Dest IP/Port, NAT IP/Port, Protocol ด้วย Regex
# 3. แปลง Source IP -> MAC -> account_id ผ่าน ARP/dnsmasq leases
# 4. บันทึกลงตาราง traffic_logs
# 5. ลบ Logs เก่าเกิน 90 วัน (Log Rotation) อัตโนมัติ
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
    get_account_by_mac,
    insert_traffic_log,
    purge_old_traffic_logs
)

# --- ตัวแปรตั้งค่า ---
HOTSPOT_SUBNET = "10.0.0."          # กรองเฉพาะ traffic จาก Hotspot clients
DNSMASQ_LEASES = "/var/lib/misc/dnsmasq.leases"
PURGE_INTERVAL = 3600               # ล้าง logs เก่าทุก 1 ชั่วโมง
RETENTION_DAYS = 90                 # เก็บ logs ไว้ 90 วัน
RUNNING = True


def signal_handler(signum, frame):
    """จัดการ Signal เพื่อหยุด Daemon อย่างสุภาพ"""
    global RUNNING
    print(f"[Traffic Flow] Received signal {signum}, shutting down...")
    RUNNING = False


def get_ip_to_mac_mapping():
    """
    สร้าง Mapping ระหว่าง IP Address -> MAC Address
    อ่านจาก dnsmasq leases (แม่นยำ) + ARP table (เสริม)

    Returns:
        dict: {ip_address: mac_address, ...}
    """
    ip_mac = {}

    # อ่านจาก dnsmasq lease file
    try:
        with open(DNSMASQ_LEASES, "r") as f:
            for line in f:
                parts = line.strip().split()
                if len(parts) >= 3:
                    mac = parts[1].lower()
                    ip = parts[2]
                    ip_mac[ip] = mac
    except FileNotFoundError:
        pass

    # เสริมจาก ARP table
    try:
        with open("/proc/net/arp", "r") as f:
            for line in f.readlines()[1:]:
                parts = line.split()
                if len(parts) >= 4:
                    ip = parts[0]
                    mac = parts[3].lower()
                    if mac != "00:00:00:00:00:00" and ip not in ip_mac:
                        ip_mac[ip] = mac
    except FileNotFoundError:
        pass

    return ip_mac


def parse_conntrack_line(line):
    """
    สกัดข้อมูลจาก Output ของ conntrack -E -e NEW

    ตัวอย่าง Output:
        [NEW] tcp      6 120 SYN_SENT src=10.0.0.15 dst=142.250.204.106 sport=54321 dport=443
              src=142.250.204.106 dst=172.16.100.114 sport=443 dport=54321 [UNREPLIED]

    Returns:
        dict: {protocol, src_ip, src_port, dst_ip, dst_port, nat_ip, nat_port}
              หรือ None ถ้าไม่ตรงรูปแบบ หรือไม่ใช่ traffic จาก Hotspot subnet
    """
    if "[NEW]" not in line:
        return None

    # สกัด Protocol
    proto_match = re.search(r"\[NEW\]\s+(\w+)", line)
    protocol = proto_match.group(1).upper() if proto_match else "UNKNOWN"

    # สกัด Original direction (ส่วนแรก): src=IP dst=IP sport=PORT dport=PORT
    # และ Reply direction (ส่วนหลัง): src=IP dst=NAT_IP sport=PORT dport=NAT_PORT
    # conntrack output มี 2 ชุด src/dst — ชุดแรกคือ original, ชุดสองคือ reply
    src_ips = re.findall(r"src=(\d+\.\d+\.\d+\.\d+)", line)
    dst_ips = re.findall(r"dst=(\d+\.\d+\.\d+\.\d+)", line)
    sports = re.findall(r"sport=(\d+)", line)
    dports = re.findall(r"dport=(\d+)", line)

    if len(src_ips) < 1 or len(dst_ips) < 1:
        return None

    # Original direction (ชุดแรก)
    src_ip = src_ips[0]
    dst_ip = dst_ips[0]
    src_port = int(sports[0]) if len(sports) >= 1 else None
    dst_port = int(dports[0]) if len(dports) >= 1 else None

    # กรองเฉพาะ Traffic จาก Hotspot subnet เท่านั้น
    if not src_ip.startswith(HOTSPOT_SUBNET):
        return None

    # Reply direction (ชุดที่สอง) -> ใช้หา NAT IP/Port
    # ในชุด reply: dst = NAT IP ของ gateway, dport = NAT port
    nat_ip = None
    nat_port = None
    if len(dst_ips) >= 2:
        nat_ip = dst_ips[1]
    if len(dports) >= 2:
        nat_port = int(dports[1])

    return {
        "protocol": protocol,
        "src_ip": src_ip,
        "src_port": src_port,
        "dst_ip": dst_ip,
        "dst_port": dst_port,
        "nat_ip": nat_ip,
        "nat_port": nat_port,
    }


def main():
    """Main Loop ของ Traffic Flow Collector Daemon"""
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    print("[Traffic Flow] Started — listening for new connections via conntrack")

    # Cache IP->MAC เพื่อลดการอ่าน ARP table ทุกบรรทัด
    ip_mac_cache = {}
    cache_refresh_time = 0
    CACHE_TTL = 30  # refresh ทุก 30 วินาที

    last_purge_time = time.time()

    # เริ่ม conntrack -E -e NEW
    try:
        proc = subprocess.Popen(
            ["conntrack", "-E", "-e", "NEW"],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1  # line-buffered
        )
    except FileNotFoundError:
        print("[Traffic Flow] ERROR: conntrack not found! Install with: sudo apt install conntrack")
        return
    except Exception as e:
        print(f"[Traffic Flow] ERROR starting conntrack: {e}")
        return

    print(f"[Traffic Flow] conntrack process started (PID: {proc.pid})")

    try:
        while RUNNING:
            # อ่านบรรทัดจาก conntrack (blocking read)
            line = proc.stdout.readline()
            if not line:
                # Process หยุด
                if proc.poll() is not None:
                    print("[Traffic Flow] conntrack process exited, restarting in 5s...")
                    time.sleep(5)
                    if not RUNNING:
                        break
                    proc = subprocess.Popen(
                        ["conntrack", "-E", "-e", "NEW"],
                        stdout=subprocess.PIPE,
                        stderr=subprocess.PIPE,
                        text=True,
                        bufsize=1
                    )
                    continue
                continue

            # Parse บรรทัด conntrack
            flow = parse_conntrack_line(line.strip())
            if not flow:
                continue

            # Refresh IP->MAC cache ถ้าหมดอายุ
            now = time.time()
            if now - cache_refresh_time > CACHE_TTL:
                ip_mac_cache = get_ip_to_mac_mapping()
                cache_refresh_time = now

            # หา MAC จาก Source IP
            mac = ip_mac_cache.get(flow["src_ip"])
            if not mac:
                # ลอง refresh cache ถ้าหา MAC ไม่เจอ
                ip_mac_cache = get_ip_to_mac_mapping()
                cache_refresh_time = now
                mac = ip_mac_cache.get(flow["src_ip"])
                if not mac:
                    continue

            # หา account_id จาก MAC
            account = get_account_by_mac(mac)
            account_id = account["id"] if account else None

            # บันทึกลง DB
            try:
                insert_traffic_log(
                    account_id=account_id,
                    src_ip=flow["src_ip"],
                    src_port=flow["src_port"],
                    nat_ip=flow["nat_ip"],
                    nat_port=flow["nat_port"],
                    dst_ip=flow["dst_ip"],
                    dst_port=flow["dst_port"],
                    protocol=flow["protocol"]
                )
            except Exception as e:
                print(f"[Traffic Flow] Error inserting log: {e}")

            # --- Log Rotation: ลบ logs เก่าเกิน 90 วัน ---
            if now - last_purge_time > PURGE_INTERVAL:
                try:
                    deleted = purge_old_traffic_logs(days=RETENTION_DAYS)
                    if deleted > 0:
                        print(f"[Traffic Flow] Purged {deleted} logs older than {RETENTION_DAYS} days")
                    last_purge_time = now
                except Exception as e:
                    print(f"[Traffic Flow] Error purging old logs: {e}")
                    last_purge_time = now

    finally:
        # Cleanup: หยุด conntrack process
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                proc.kill()
        print("[Traffic Flow] Stopped.")


if __name__ == "__main__":
    main()
