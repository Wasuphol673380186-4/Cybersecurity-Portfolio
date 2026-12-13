#!/usr/bin/env python3
# =============================================================
# dns_log_collector.py - Daemon 2: เก็บประวัติ DNS Queries
# =============================================================
# Daemon นี้ทำหน้าที่:
# 1. คอยอ่านไฟล์ /var/log/dnsmasq.log แบบ Tail (อ่านบรรทัดใหม่เรื่อยๆ)
# 2. สกัด IP Address และ Domain Name จาก DNS Query Log
# 3. แปลง IP -> MAC Address (จาก dnsmasq lease file หรือ ARP table)
# 4. หา account_id จาก MAC Address ใน DB
# 5. บันทึกลงตาราง access_logs
# =============================================================

import re
import time
import sys
import os
import signal

# เพิ่ม Project Root เข้า Python Path
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from app.database import get_account_by_mac, insert_access_log

# --- ตัวแปรตั้งค่า ---
DNSMASQ_LOG = "/var/log/dnsmasq.log"
DNSMASQ_LEASES = "/var/lib/misc/dnsmasq.leases"
RUNNING = True

# --- กรองโดเมนที่ไม่ต้องการบันทึก (ลด Noise) ---
IGNORE_DOMAINS = {
    "localhost",
    "local",
    "in-addr.arpa",
    "ip6.arpa",
    "connectivitycheck.gstatic.com",
    "clients3.google.com",
    "captive.apple.com",
    "msftconnecttest.com",
    "msftncsi.com",
    "detectportal.firefox.com",
}


def signal_handler(signum, frame):
    """จัดการ Signal เพื่อหยุด Daemon อย่างสุภาพ"""
    global RUNNING
    print(f"[DNS Collector] Received signal {signum}, shutting down...")
    RUNNING = False


def get_ip_to_mac_mapping():
    """
    สร้าง Mapping ระหว่าง IP Address -> MAC Address
    
    อ่านจาก 2 แหล่ง:
    1. dnsmasq lease file (/var/lib/misc/dnsmasq.leases)
       รูปแบบ: timestamp mac_address ip_address hostname client_id
    2. ARP table (/proc/net/arp)
    
    Returns:
        dict: {ip_address: mac_address, ...}
    """
    ip_mac = {}

    # อ่านจาก dnsmasq lease file (แม่นยำกว่า)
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


def parse_dnsmasq_line(line):
    """
    สกัดข้อมูลจากบรรทัด Log ของ dnsmasq
    
    รูปแบบที่สนใจ:
    - "query[A] example.com from 10.0.0.15"
    - "query[AAAA] example.com from 10.0.0.15"
    
    Args:
        line (str): บรรทัดจาก dnsmasq log
    
    Returns:
        tuple: (client_ip, domain_name) หรือ (None, None) ถ้าไม่ตรงรูปแบบ
    """
    # จับ DNS Query: query[type] domain from ip
    match = re.search(r"query\[A+\]\s+(\S+)\s+from\s+(\d+\.\d+\.\d+\.\d+)", line)
    if match:
        domain = match.group(1).lower()
        client_ip = match.group(2)
        return client_ip, domain

    return None, None


def should_log_domain(domain):
    """
    ตรวจสอบว่าควรบันทึกโดเมนนี้หรือไม่
    กรองโดเมนที่เป็น Noise ออก
    
    Args:
        domain (str): ชื่อโดเมน
    
    Returns:
        bool: True ถ้าควรบันทึก
    """
    if not domain or len(domain) < 3:
        return False

    # เช็คกับรายการที่ต้องกรองออก
    for ignore in IGNORE_DOMAINS:
        if domain.endswith(ignore):
            return False

    return True


def tail_log_file(filepath):
    """
    อ่านไฟล์ Log แบบ Tail (เริ่มจากท้ายไฟล์ อ่านบรรทัดใหม่เรื่อยๆ)
    
    คล้ายกับ `tail -f` ใน Linux
    
    Args:
        filepath (str): Path ของไฟล์ Log
    
    Yields:
        str: บรรทัดใหม่ที่เพิ่มเข้ามาในไฟล์
    """
    # รอจนกว่าไฟล์จะมีอยู่
    while RUNNING and not os.path.exists(filepath):
        print(f"[DNS Collector] Waiting for {filepath} to exist...")
        time.sleep(5)

    # ถ้า Daemon ถูกสั่งหยุดก่อนไฟล์จะมี ให้ออกจาก Generator เลย
    if not RUNNING:
        return

    with open(filepath, "r") as f:
        # ไปที่ท้ายไฟล์ (ไม่อ่านข้อมูลเก่า)
        f.seek(0, 2)

        while RUNNING:
            line = f.readline()
            if line:
                yield line.strip()
            else:
                # ไม่มีบรรทัดใหม่ รอสักครู่
                time.sleep(0.5)

                # ตรวจสอบว่าไฟล์ถูก Rotate หรือไม่
                try:
                    if os.path.exists(filepath):
                        current_pos = f.tell()
                        file_size = os.path.getsize(filepath)
                        if file_size < current_pos:
                            # ไฟล์ถูก Truncate/Rotate -> เริ่มอ่านใหม่จากต้น
                            print("[DNS Collector] Log file rotated, re-reading from start")
                            f.seek(0)
                except Exception:
                    pass


def main():
    """Main Loop ของ DNS Log Collector Daemon"""
    # ลงทะเบียน Signal Handler
    signal.signal(signal.SIGTERM, signal_handler)
    signal.signal(signal.SIGINT, signal_handler)

    print(f"[DNS Collector] Started, tailing {DNSMASQ_LOG}")

    # Cache สำหรับ De-duplicate (ป้องกันบันทึกซ้ำภายใน 60 วินาที)
    recent_entries = {}  # key: (mac, domain), value: timestamp
    DEDUP_INTERVAL = 60  # วินาที

    for line in tail_log_file(DNSMASQ_LOG):
        if not RUNNING:
            break

        # สกัด IP และ Domain จาก Log
        client_ip, domain = parse_dnsmasq_line(line)
        if not client_ip or not domain:
            continue

        # กรองโดเมนที่ไม่ต้องการ
        if not should_log_domain(domain):
            continue

        # แปลง IP -> MAC
        ip_mac_map = get_ip_to_mac_mapping()
        mac = ip_mac_map.get(client_ip)
        if not mac:
            continue

        # De-duplicate: ข้ามถ้าเพิ่งบันทึกคู่ (mac, domain) เดียวกันไปเมื่อกี้
        cache_key = (mac, domain)
        now = time.time()
        if cache_key in recent_entries:
            if now - recent_entries[cache_key] < DEDUP_INTERVAL:
                continue

        # หาบัญชีจาก MAC
        account = get_account_by_mac(mac)
        if not account:
            continue

        # บันทึกลง DB
        try:
            insert_access_log(account["id"], mac, domain)
            recent_entries[cache_key] = now
        except Exception as e:
            print(f"[DNS Collector] Error inserting log: {e}")

        # ล้าง Cache เก่าทุก 1000 entries (ป้องกัน Memory Leak)
        if len(recent_entries) > 1000:
            cutoff = now - DEDUP_INTERVAL
            recent_entries = {
                k: v for k, v in recent_entries.items() if v > cutoff
            }

    print("[DNS Collector] Stopped.")


if __name__ == "__main__":
    main()
