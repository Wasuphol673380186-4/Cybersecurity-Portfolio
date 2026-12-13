#!/usr/bin/env python3
# =============================================================
# database.py - จัดการฐานข้อมูล SQLite
# =============================================================
# ไฟล์นี้ทำหน้าที่:
# 1. สร้างตาราง accounts, access_logs และ traffic_logs
# 2. ให้ฟังก์ชัน Helper สำหรับ CRUD operations
# 3. รันตรงๆ ได้เพื่อ Initialize Database
# =============================================================

import sqlite3
import os
import random
import string
from datetime import datetime, timezone, timedelta

TZ_OFFSET = timezone(timedelta(hours=7))  # UTC+7 (Bangkok)


def local_now():
    """คืนเวลาปัจจุบันในรูปแบบ UTC+7 สำหรับบันทึกลง DB"""
    return datetime.now(TZ_OFFSET).strftime("%Y-%m-%d %H:%M:%S")

# --- Path ของ Database ---
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DB_PATH = os.path.join(BASE_DIR, "data", "hotspot.db")


def get_db():
    """สร้าง Connection ไปยัง SQLite Database"""
    os.makedirs(os.path.dirname(DB_PATH), exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row  # ให้ผลลัพธ์เป็น Dict-like Object
    conn.execute("PRAGMA journal_mode=WAL")  # เปิด WAL mode สำหรับ concurrent access
    conn.execute("PRAGMA foreign_keys=ON")  # เปิด Foreign Key constraint
    return conn


def init_db():
    """สร้างตารางในฐานข้อมูล (ถ้ายังไม่มี)"""
    conn = get_db()
    cursor = conn.cursor()

    # --- ตาราง accounts: จัดการบัญชีผู้ใช้, โควต้า, MAC Binding ---
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS accounts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            username TEXT UNIQUE NOT NULL,
            password TEXT NOT NULL,
            mac_address TEXT UNIQUE,
            quota_bytes INTEGER NOT NULL,
            used_bytes INTEGER DEFAULT 0,
            is_active INTEGER DEFAULT 1,
            created_at DATETIME DEFAULT CURRENT_TIMESTAMP
        )
    """)

    # --- ตาราง access_logs: เก็บประวัติการเข้าโดเมน ---
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS access_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER NOT NULL,
            mac_address TEXT NOT NULL,
            domain_name TEXT NOT NULL,
            accessed_at DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        )
    """)

    # --- ตาราง traffic_logs: เก็บ Network Flow (conntrack) ---
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS traffic_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            account_id INTEGER,
            src_ip TEXT NOT NULL,
            src_port INTEGER,
            nat_ip TEXT,
            nat_port INTEGER,
            dst_ip TEXT NOT NULL,
            dst_port INTEGER,
            protocol TEXT,
            timestamp DATETIME DEFAULT CURRENT_TIMESTAMP,
            FOREIGN KEY (account_id) REFERENCES accounts(id)
        )
    """)

    # --- สร้าง Index เพื่อเพิ่มความเร็วในการค้นหา ---
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_accounts_mac ON accounts(mac_address)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_accounts_username ON accounts(username)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_access_logs_account ON access_logs(account_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_access_logs_accessed ON access_logs(accessed_at)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_traffic_logs_account ON traffic_logs(account_id)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_traffic_logs_timestamp ON traffic_logs(timestamp)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_traffic_logs_src_ip ON traffic_logs(src_ip)")
    cursor.execute("CREATE INDEX IF NOT EXISTS idx_traffic_logs_dst_ip ON traffic_logs(dst_ip)")

    conn.commit()
    conn.close()
    print(f"[INFO] Database initialized at: {DB_PATH}")


# =============================================================
# Helper Functions สำหรับ Account Management
# =============================================================

def generate_random_string(length=6):
    """สุ่มสร้างสตริงจากตัวอักษรและตัวเลข (ไม่มีตัวที่สับสน เช่น 0/O, 1/l)"""
    chars = "abcdefghjkmnpqrstuvwxyz23456789"
    return "".join(random.choice(chars) for _ in range(length))


def create_accounts(count, quota_gb):
    """
    สุ่มสร้างบัญชีผู้ใช้งานตามจำนวนที่ระบุ
    
    Args:
        count (int): จำนวนบัญชีที่ต้องการสร้าง
        quota_gb (float): โควต้าอินเทอร์เน็ต (หน่วย GB)
    
    Returns:
        list: รายการบัญชีที่สร้างสำเร็จ [{"username": ..., "password": ...}, ...]
    """
    quota_bytes = int(quota_gb * 1024 * 1024 * 1024)  # แปลง GB -> Bytes
    created = []
    conn = get_db()
    cursor = conn.cursor()

    for _ in range(count):
        # สร้าง Username และ Password แบบสุ่ม (ง่ายต่อการพิมพ์)
        username = "user-" + generate_random_string(5)
        password = generate_random_string(6)

        try:
            cursor.execute(
                "INSERT INTO accounts (username, password, quota_bytes, created_at) VALUES (?, ?, ?, ?)",
                (username, password, quota_bytes, local_now())
            )
            created.append({"username": username, "password": password, "quota_gb": quota_gb})
        except sqlite3.IntegrityError:
            # ถ้า Username ซ้ำ ให้สร้างใหม่
            username = "user-" + generate_random_string(6)
            try:
                cursor.execute(
                    "INSERT INTO accounts (username, password, quota_bytes, created_at) VALUES (?, ?, ?, ?)",
                    (username, password, quota_bytes, local_now())
                )
                created.append({"username": username, "password": password, "quota_gb": quota_gb})
            except sqlite3.IntegrityError:
                continue  # ข้ามถ้ายังซ้ำอีก

    conn.commit()
    conn.close()
    return created


def authenticate_user(username, password, client_mac):
    """
    ตรวจสอบสิทธิ์ผู้ใช้และทำ MAC Binding
    
    Args:
        username (str): ชื่อผู้ใช้
        password (str): รหัสผ่าน
        client_mac (str): MAC Address ของอุปกรณ์ที่ Login
    
    Returns:
        dict: {"success": bool, "message": str, "account": dict or None}
    """
    conn = get_db()
    cursor = conn.cursor()

    # ค้นหาบัญชีจาก Username + Password
    cursor.execute(
        "SELECT * FROM accounts WHERE username = ? AND password = ?",
        (username, password)
    )
    account = cursor.fetchone()

    if not account:
        conn.close()
        return {"success": False, "message": "ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง", "account": None}

    # เช็คสถานะบัญชี
    if not account["is_active"]:
        conn.close()
        return {"success": False, "message": "บัญชีนี้ถูกระงับการใช้งาน", "account": None}

    # เช็คโควต้า
    if account["used_bytes"] >= account["quota_bytes"]:
        conn.close()
        return {"success": False, "message": "โควต้าอินเทอร์เน็ตหมดแล้ว", "account": None}

    # --- MAC Binding Logic ---
    client_mac_lower = client_mac.lower()
    if account["mac_address"] is None:
        # ครั้งแรก: ผูก MAC Address กับบัญชี (เก็บเป็น lowercase เสมอ)
        try:
            cursor.execute(
                "UPDATE accounts SET mac_address = ? WHERE id = ?",
                (client_mac_lower, account["id"])
            )
            conn.commit()
        except sqlite3.IntegrityError:
            conn.close()
            return {"success": False, "message": "MAC Address นี้ถูกผูกกับบัญชีอื่นแล้ว", "account": None}
    elif account["mac_address"].lower() != client_mac_lower:
        # MAC ไม่ตรงกับที่ผูกไว้
        conn.close()
        return {
            "success": False,
            "message": "บัญชีนี้ถูกผูกกับอุปกรณ์อื่นแล้ว (MAC ไม่ตรง)",
            "account": None
        }

    conn.close()
    return {
        "success": True,
        "message": "เข้าสู่ระบบสำเร็จ",
        "account": dict(account)
    }


def get_all_accounts():
    """ดึงข้อมูลบัญชีทั้งหมด"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM accounts ORDER BY created_at DESC")
    accounts = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return accounts


def revoke_account(account_id):
    """
    ระงับบัญชี (เซ็ต is_active=0)
    
    Args:
        account_id (int): ID ของบัญชี
    
    Returns:
        dict: ข้อมูลบัญชีที่ถูกระงับ (รวม mac_address สำหรับลบกฎ iptables)
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
    account = cursor.fetchone()

    if account:
        cursor.execute("UPDATE accounts SET is_active = 0 WHERE id = ?", (account_id,))
        conn.commit()
        result = dict(account)
    else:
        result = None

    conn.close()
    return result


def get_account_by_mac(mac_address):
    """ค้นหาบัญชีจาก MAC Address"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM accounts WHERE mac_address = ?", (mac_address.lower(),))
    account = cursor.fetchone()
    conn.close()
    return dict(account) if account else None


def update_used_bytes(account_id, additional_bytes):
    """อัปเดตปริมาณเน็ตที่ใช้ไป"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE accounts SET used_bytes = used_bytes + ? WHERE id = ?",
        (additional_bytes, account_id)
    )
    # เช็คว่าทะลุโควต้าหรือยัง
    cursor.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
    account = cursor.fetchone()
    if account and account["used_bytes"] >= account["quota_bytes"]:
        cursor.execute("UPDATE accounts SET is_active = 0 WHERE id = ?", (account_id,))

    conn.commit()

    # อ่านข้อมูลล่าสุดหลัง commit (รวมถึง is_active ที่อาจเปลี่ยน)
    cursor.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
    account = cursor.fetchone()
    conn.close()
    return dict(account) if account else None


# =============================================================
# Helper Functions สำหรับ Access Logs
# =============================================================

def insert_access_log(account_id, mac_address, domain_name):
    """บันทึกประวัติการเข้าโดเมน"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "INSERT INTO access_logs (account_id, mac_address, domain_name, accessed_at) VALUES (?, ?, ?, ?)",
        (account_id, mac_address, domain_name, local_now())
    )
    conn.commit()
    conn.close()


def get_access_logs(limit=500, search=None):
    """
    ดึงประวัติการเข้าโดเมน
    
    Args:
        limit (int): จำนวนรายการสูงสุด
        search (str): คำค้นหา (กรอง domain_name หรือ mac_address)
    
    Returns:
        list: รายการ access_logs
    """
    conn = get_db()
    cursor = conn.cursor()

    if search:
        cursor.execute("""
            SELECT al.*, a.username
            FROM access_logs al
            LEFT JOIN accounts a ON al.account_id = a.id
            WHERE al.domain_name LIKE ? OR al.mac_address LIKE ? OR a.username LIKE ?
            ORDER BY al.accessed_at DESC
            LIMIT ?
        """, (f"%{search}%", f"%{search}%", f"%{search}%", limit))
    else:
        cursor.execute("""
            SELECT al.*, a.username
            FROM access_logs al
            LEFT JOIN accounts a ON al.account_id = a.id
            ORDER BY al.accessed_at DESC
            LIMIT ?
        """, (limit,))

    logs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return logs


def reset_used_bytes(account_id):
    """รีเซ็ต used_bytes เป็น 0 และเปิดใช้งานบัญชีใหม่"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "UPDATE accounts SET used_bytes = 0, is_active = 1 WHERE id = ?",
        (account_id,)
    )
    conn.commit()
    cursor.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
    account = cursor.fetchone()
    conn.close()
    return dict(account) if account else None


def delete_account(account_id):
    """
    ลบบัญชีออกจาก DB พร้อม logs ที่เกี่ยวข้อง
    
    Returns:
        dict: ข้อมูลบัญชีก่อนลบ (สำหรับดึง mac_address ไปลบ iptables)
    """
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("SELECT * FROM accounts WHERE id = ?", (account_id,))
    account = cursor.fetchone()
    if account:
        cursor.execute("DELETE FROM access_logs WHERE account_id = ?", (account_id,))
        cursor.execute("DELETE FROM accounts WHERE id = ?", (account_id,))
        conn.commit()
        result = dict(account)
    else:
        result = None
    conn.close()
    return result


def delete_log(log_id):
    """ลบ log รายการเดียว"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM access_logs WHERE id = ?", (log_id,))
    conn.commit()
    conn.close()


def clear_all_logs():
    """ลบ log ทั้งหมด"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM access_logs")
    conn.commit()
    conn.close()


# =============================================================
# Helper Functions สำหรับ Traffic Logs (Network Flow)
# =============================================================

def insert_traffic_log(account_id, src_ip, src_port, nat_ip, nat_port,
                       dst_ip, dst_port, protocol):
    """บันทึก Network Flow จาก conntrack"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        """INSERT INTO traffic_logs
           (account_id, src_ip, src_port, nat_ip, nat_port,
            dst_ip, dst_port, protocol, timestamp)
           VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
        (account_id, src_ip, src_port, nat_ip, nat_port,
         dst_ip, dst_port, protocol, local_now())
    )
    conn.commit()
    conn.close()


def get_traffic_logs(limit=500, search=None):
    """
    ดึง Traffic Flow Logs พร้อม username

    Args:
        limit (int): จำนวนรายการสูงสุด
        search (str): คำค้นหา (กรอง src_ip, dst_ip, protocol หรือ username)
    """
    conn = get_db()
    cursor = conn.cursor()

    if search:
        cursor.execute("""
            SELECT tl.*, a.username
            FROM traffic_logs tl
            LEFT JOIN accounts a ON tl.account_id = a.id
            WHERE tl.src_ip LIKE ? OR tl.dst_ip LIKE ?
                  OR tl.protocol LIKE ? OR a.username LIKE ?
            ORDER BY tl.timestamp DESC
            LIMIT ?
        """, (f"%{search}%", f"%{search}%", f"%{search}%", f"%{search}%", limit))
    else:
        cursor.execute("""
            SELECT tl.*, a.username
            FROM traffic_logs tl
            LEFT JOIN accounts a ON tl.account_id = a.id
            ORDER BY tl.timestamp DESC
            LIMIT ?
        """, (limit,))

    logs = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return logs


def delete_traffic_log(log_id):
    """ลบ traffic log รายการเดียว"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM traffic_logs WHERE id = ?", (log_id,))
    conn.commit()
    conn.close()


def clear_all_traffic_logs():
    """ลบ traffic log ทั้งหมด"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM traffic_logs")
    conn.commit()
    conn.close()


def purge_old_traffic_logs(days=90):
    """
    ลบ traffic logs ที่เก่ากว่า N วัน (Log Rotation)
    Returns:
        int: จำนวนแถวที่ถูกลบ
    """
    from datetime import datetime, timedelta
    cutoff = (datetime.now(TZ_OFFSET) - timedelta(days=days)).strftime("%Y-%m-%d %H:%M:%S")
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute("DELETE FROM traffic_logs WHERE timestamp < ?", (cutoff,))
    deleted = cursor.rowcount
    conn.commit()
    conn.close()
    return deleted


def get_active_accounts_with_mac():
    """ดึงบัญชีที่ Active และมี MAC Address (สำหรับ Quota Monitor)"""
    conn = get_db()
    cursor = conn.cursor()
    cursor.execute(
        "SELECT * FROM accounts WHERE is_active = 1 AND mac_address IS NOT NULL"
    )
    accounts = [dict(row) for row in cursor.fetchall()]
    conn.close()
    return accounts


# =============================================================
# รันไฟล์นี้ตรงๆ เพื่อ Initialize Database
# =============================================================
if __name__ == "__main__":
    init_db()
    print("[INFO] Database schema created successfully.")
