# Linux Hotspot Gateway & AAA System

ระบบเปลี่ยนเครื่อง Ubuntu ให้เป็น Router และ Hotspot Gateway แบบ Voucher-based Captive Portal

## Features

- **Captive Portal** - หน้า Login เด้งอัตโนมัติเมื่อเชื่อมต่อ Wi-Fi
- **Voucher System** - สร้างบัญชีชั่วคราว (Username/Password) สำหรับแจกคูปอง
- **MAC Binding** - ผูก 1 บัญชี = 1 อุปกรณ์
- **Data Quota** - ควบคุมโควต้าอินเทอร์เน็ต (GB) ตัดเน็ตเมื่อหมด
- **DNS Logging** - เก็บประวัติการเข้าเว็บไซต์ของผู้ใช้งาน
- **Traffic Flow Logging** - Network Flow ระดับ Kernel (conntrack) สำหรับ Log Compliance
- **Admin Dashboard** - จัดการบัญชี, ดู Logs, Revoke การใช้งาน

## Tech Stack

| Component | Technology |
|-----------|-----------|
| OS | Ubuntu Linux |
| Access Point | hostapd |
| DHCP & DNS | dnsmasq |
| Firewall | iptables |
| Backend | Python 3 + Flask |
| Database | SQLite3 |
| Frontend | HTML5 + Bootstrap 5 (CDN) |
| Flow Logging | conntrack-tools (Linux kernel) |

## Project Structure

```
hotspot_project/
├── config/
│   ├── hostapd.conf          # ตั้งค่า Access Point
│   └── dnsmasq.conf          # ตั้งค่า DHCP + DNS Log
├── scripts/
│   ├── setup_network.sh      # ติดตั้งและตั้งค่าระบบ (รันครั้งแรก)
│   ├── start_hotspot.sh      # เริ่มระบบ Hotspot ทั้งหมด
│   └── stop_hotspot.sh       # หยุดระบบ Hotspot ทั้งหมด
├── app/
│   ├── __init__.py
│   ├── app.py                # Flask Entry Point
│   ├── database.py           # SQLite Schema & Helpers
│   ├── captive_portal.py     # Captive Portal Routes
│   ├── admin.py              # Admin Dashboard Routes
│   └── templates/
│       ├── base.html         # Base Template
│       ├── login.html        # หน้า Login
│       ├── success.html      # หน้าเชื่อมต่อสำเร็จ
│       └── admin/
│           ├── dashboard.html
│           ├── generate.html
│           ├── accounts.html
│           ├── logs.html
│           └── traffic.html
├── daemons/
│   ├── quota_monitor.py      # Daemon 1: ตรวจสอบโควต้า (upload+download)
│   ├── dns_log_collector.py  # Daemon 2: เก็บ DNS Logs
│   └── traffic_flow_collector.py # Daemon 3: Network Flow Logging (conntrack)
├── data/                     # SQLite Database (auto-created)
├── logs/                     # Log Files (auto-created)
├── run/                      # PID Files (auto-created)
├── requirements.txt
└── README.md
```

## Quick Start

### 1. ตรวจสอบ Network Interface

```bash
# ดูชื่อ Interface ทั้งหมด
ip link show

# Wi-Fi interface เช่น wlan0, wlp2s0
# LAN interface เช่น eth0, enp3s0
```

### 2. แก้ไขชื่อ Interface (ถ้าไม่ใช่ wlan0/eth0)

แก้ไขตัวแปรในไฟล์:
- `scripts/setup_network.sh` → `WIFI_INTERFACE` และ `LAN_INTERFACE`
- `scripts/start_hotspot.sh` → `WIFI_INTERFACE` และ `LAN_INTERFACE`
- `scripts/stop_hotspot.sh` → `WIFI_INTERFACE`
- `config/hostapd.conf` → `interface=`
- `config/dnsmasq.conf` → `interface=`

### 3. Install Dependencies

```bash
# Python dependencies
pip install -r requirements.txt

# System dependencies (for Traffic Flow Logging)
sudo apt install conntrack
```

### 4. Setup (รันครั้งแรก)

```bash
sudo bash scripts/setup_network.sh
```

### 5. Start Hotspot

```bash
sudo bash scripts/start_hotspot.sh
```

### 6. Stop Hotspot

```bash
sudo bash scripts/stop_hotspot.sh
```

## Usage

### สำหรับ Admin

1. เปิดเบราว์เซอร์บนเครื่อง Hotspot เอง
2. ไปที่ `http://10.0.0.1/admin`
3. สร้างบัญชี Voucher → พิมพ์แจกผู้ใช้

### สำหรับผู้ใช้

1. เชื่อมต่อ Wi-Fi ชื่อ **CY_Wi-Fi** (ไม่มีรหัสผ่าน)
2. หน้า Login จะเด้งขึ้นอัตโนมัติ
3. กรอก Username/Password จากคูปอง
4. ใช้งานอินเทอร์เน็ตได้ตามโควต้า

## Network Diagram

```
[Internet] ──── [eth0] ──── [Ubuntu Hotspot Server] ──── [wlan0 AP] ──── [Wi-Fi Clients]
                              │
                              ├── hostapd (Access Point)
                              ├── dnsmasq (DHCP + DNS)
                              ├── iptables (Firewall + NAT + Captive Portal)
                              ├── Flask (Web App - Login + Admin)
                              ├── Quota Monitor (Daemon)
                              ├── DNS Log Collector (Daemon)
                              └── Traffic Flow Collector (Daemon)
```

## Database Schema

### accounts
| Column | Type | Description |
|--------|------|------------|
| id | INTEGER PK | Auto-increment ID |
| username | TEXT UNIQUE | ชื่อผู้ใช้ |
| password | TEXT | รหัสผ่าน (Plain text) |
| mac_address | TEXT UNIQUE | MAC ที่ผูก (NULL = ยังไม่ผูก) |
| quota_bytes | INTEGER | โควต้า (Bytes) |
| used_bytes | INTEGER | ใช้ไปแล้ว (Bytes) |
| is_active | INTEGER | 1=Active, 0=Inactive |
| created_at | DATETIME | วันที่สร้าง |

### access_logs
| Column | Type | Description |
|--------|------|------------|
| id | INTEGER PK | Auto-increment ID |
| account_id | INTEGER FK | อ้างอิง accounts.id |
| mac_address | TEXT | MAC ของอุปกรณ์ |
| domain_name | TEXT | โดเมนที่เข้าถึง |
| accessed_at | DATETIME | เวลาที่เข้า |

### traffic_logs
| Column | Type | Description |
|--------|------|------------|
| id | INTEGER PK | Auto-increment ID |
| account_id | INTEGER FK | อ้างอิง accounts.id |
| src_ip | TEXT | IP ต้นทาง (Hotspot client) |
| src_port | INTEGER | พอร์ตต้นทาง |
| nat_ip | TEXT | IP ของขา LAN หลัง NAT |
| nat_port | INTEGER | พอร์ตหลัง NAT |
| dst_ip | TEXT | IP ปลายทาง (เซิร์ฟเวอร์) |
| dst_port | INTEGER | พอร์ตปลายทาง |
| protocol | TEXT | โปรโตคอล (TCP/UDP) |
| timestamp | DATETIME | เวลาที่เชื่อมต่อ |
