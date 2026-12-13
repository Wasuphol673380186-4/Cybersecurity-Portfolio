#!/bin/bash
# =============================================================
# setup_network.sh - ติดตั้งและตั้งค่าระบบ Hotspot Gateway
# =============================================================
# สคริปต์นี้ทำหน้าที่:
# 1. ติดตั้ง Package ที่จำเป็น (hostapd, dnsmasq, iptables, python3, etc.)
# 2. คัดลอกไฟล์ Config ไปยังตำแหน่งที่ถูกต้อง
# 3. ตั้งค่า Network Interface (IP Address สำหรับ Wi-Fi AP)
# 4. เปิด IP Forwarding
# 5. สร้างฐานข้อมูล SQLite
# =============================================================

set -e  # หยุดทำงานทันทีหากมีคำสั่งใดผิดพลาด

# --- ตัวแปรตั้งค่า (แก้ไขตามสภาพแวดล้อมจริง) ---
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WIFI_INTERFACE="wlp0s20f3"      # ชื่อ Interface Wi-Fi (ดูจาก: ip link show)
LAN_INTERFACE="enxc8a362d17cb5" # ชื่อ Interface LAN ที่รับอินเทอร์เน็ต
HOTSPOT_IP="10.0.0.1"           # IP ของเครื่อง Hotspot บน Wi-Fi Interface
HOTSPOT_NETMASK="255.255.255.0"
HOTSPOT_SUBNET="10.0.0.0/24"

# --- สี สำหรับแสดงผล ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m' # No Color

# --- ฟังก์ชันแสดงข้อความ ---
info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }

# --- ตรวจสอบสิทธิ์ root ---
if [ "$EUID" -ne 0 ]; then
    error "กรุณารันสคริปต์ด้วย sudo: sudo bash $0"
fi

info "============================================="
info "  Linux Hotspot Gateway - Setup Script"
info "============================================="
info "Project Directory: ${PROJECT_DIR}"
info "Wi-Fi Interface:   ${WIFI_INTERFACE}"
info "LAN Interface:     ${LAN_INTERFACE}"
info "Hotspot IP:        ${HOTSPOT_IP}"
echo ""

# =============================================================
# ขั้นตอนที่ 1: ติดตั้ง Package ที่จำเป็น
# =============================================================
info "[1/6] กำลังติดตั้ง Package ที่จำเป็น..."
apt-get update -qq
apt-get install -y -qq \
    hostapd \
    dnsmasq \
    iptables \
    iptables-persistent \
    python3 \
    python3-pip \
    python3-venv \
    net-tools \
    iw \
    wireless-tools \
    procps \
    > /dev/null 2>&1

info "ติดตั้ง Package สำเร็จ"

# =============================================================
# ขั้นตอนที่ 2: สร้าง Python Virtual Environment และติดตั้ง Dependencies
# =============================================================
info "[2/6] กำลังสร้าง Python Virtual Environment..."
if [ ! -d "${PROJECT_DIR}/venv" ]; then
    python3 -m venv "${PROJECT_DIR}/venv"
fi
source "${PROJECT_DIR}/venv/bin/activate"
pip install -q -r "${PROJECT_DIR}/requirements.txt"
deactivate
info "Python Environment พร้อมใช้งาน"

# =============================================================
# ขั้นตอนที่ 3: หยุด Service เดิมก่อน แล้วคัดลอก Config ใหม่
# =============================================================
info "[3/6] กำลังตั้งค่า hostapd และ dnsmasq..."

# หยุด Service เดิม (ถ้ากำลังทำงานอยู่)
systemctl stop hostapd 2>/dev/null || true
systemctl stop dnsmasq 2>/dev/null || true

# ปิด Service ไม่ให้ Auto-start (เราจะสั่ง Start เองผ่านสคริปต์)
systemctl unmask hostapd 2>/dev/null || true
systemctl disable hostapd 2>/dev/null || true
systemctl disable dnsmasq 2>/dev/null || true

# สำรอง Config เดิม (ถ้ามี)
[ -f /etc/hostapd/hostapd.conf ] && cp /etc/hostapd/hostapd.conf /etc/hostapd/hostapd.conf.bak
[ -f /etc/dnsmasq.conf ] && cp /etc/dnsmasq.conf /etc/dnsmasq.conf.bak

# คัดลอก Config ของโปรเจกต์ไปแทนที่
mkdir -p /etc/hostapd
cp "${PROJECT_DIR}/config/hostapd.conf" /etc/hostapd/hostapd.conf
cp "${PROJECT_DIR}/config/dnsmasq.conf" /etc/dnsmasq.conf

# อัปเดต Interface ใน Config ให้ตรงกับตัวแปร
sed -i "s/^interface=.*/interface=${WIFI_INTERFACE}/" /etc/hostapd/hostapd.conf
sed -i "s/^interface=.*/interface=${WIFI_INTERFACE}/" /etc/dnsmasq.conf

# ระบุไฟล์ Config ให้ hostapd daemon รู้จัก
echo "DAEMON_CONF=\"/etc/hostapd/hostapd.conf\"" > /etc/default/hostapd

info "Config hostapd/dnsmasq ตั้งค่าเรียบร้อย"

# =============================================================
# ขั้นตอนที่ 4: ตั้งค่า Network Interface
# =============================================================
info "[4/6] กำลังตั้งค่า Network Interface..."

# ปิด NetworkManager สำหรับ Wi-Fi Interface (ป้องกันชนกัน)
if command -v nmcli &> /dev/null; then
    nmcli device set "${WIFI_INTERFACE}" managed no 2>/dev/null || true
    warn "ปิด NetworkManager สำหรับ ${WIFI_INTERFACE}"
fi

# กำหนด IP Address ให้ Wi-Fi Interface
ip addr flush dev "${WIFI_INTERFACE}" 2>/dev/null || true
ip addr add "${HOTSPOT_IP}/24" dev "${WIFI_INTERFACE}" 2>/dev/null || true
ip link set "${WIFI_INTERFACE}" up

info "ตั้งค่า ${WIFI_INTERFACE} = ${HOTSPOT_IP} เรียบร้อย"

# =============================================================
# ขั้นตอนที่ 5: เปิด IP Forwarding (ให้ Linux ทำหน้าที่ Router)
# =============================================================
info "[5/6] กำลังเปิด IP Forwarding..."

# เปิดชั่วคราว (ใช้งานทันที)
sysctl -w net.ipv4.ip_forward=1 > /dev/null

# เปิดถาวร (คงอยู่หลัง Reboot)
if ! grep -q "^net.ipv4.ip_forward=1" /etc/sysctl.conf; then
    echo "net.ipv4.ip_forward=1" >> /etc/sysctl.conf
fi

info "IP Forwarding เปิดใช้งานแล้ว"

# =============================================================
# ขั้นตอนที่ 6: สร้าง Log Directory และ Database
# =============================================================
info "[6/6] กำลังเตรียม Log Directory และ Database..."

# สร้างไฟล์ Log สำหรับ dnsmasq
touch /var/log/dnsmasq.log
chmod 644 /var/log/dnsmasq.log

# สร้าง Directory สำหรับ Database
mkdir -p "${PROJECT_DIR}/data"

# สร้างฐานข้อมูล SQLite ผ่าน Python Script
source "${PROJECT_DIR}/venv/bin/activate"
python3 "${PROJECT_DIR}/app/database.py"
deactivate

info "Database สร้างเรียบร้อย"

# =============================================================
# แสดงผลสรุป
# =============================================================
echo ""
info "============================================="
info "  Setup เสร็จสมบูรณ์!"
info "============================================="
info "สิ่งที่ต้องตรวจสอบ:"
info "  1. ตรวจชื่อ Wi-Fi Interface: ip link show"
info "  2. แก้ไข WIFI_INTERFACE ในสคริปต์ (ถ้าไม่ใช่ wlan0)"
info "  3. แก้ไข LAN_INTERFACE ในสคริปต์ (ถ้าไม่ใช่ eth0)"
info ""
info "คำสั่งถัดไป:"
info "  sudo bash ${PROJECT_DIR}/scripts/start_hotspot.sh"
info "============================================="
