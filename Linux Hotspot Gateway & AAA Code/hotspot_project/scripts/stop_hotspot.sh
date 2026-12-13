#!/bin/bash
# =============================================================
# stop_hotspot.sh - หยุดระบบ Hotspot Gateway ทั้งหมด
# =============================================================
# สคริปต์นี้ทำหน้าที่:
# 1. หยุด Background Daemons (Quota Monitor, DNS Log Collector)
# 2. หยุด Flask Web App
# 3. หยุด dnsmasq
# 4. หยุด hostapd
# 5. ล้างกฎ iptables
# 6. คืนค่า Network Interface
# =============================================================

# --- ตัวแปรตั้งค่า ---
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WIFI_INTERFACE="wlp0s20f3"
PID_DIR="${PROJECT_DIR}/run"

# --- สี สำหรับแสดงผล ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; }

# --- ตรวจสอบสิทธิ์ root ---
if [ "$EUID" -ne 0 ]; then
    error "กรุณารันสคริปต์ด้วย sudo: sudo bash $0"
    exit 1
fi

info "============================================="
info "  Linux Hotspot Gateway - Stopping..."
info "============================================="

# --- ฟังก์ชันหยุด Process จาก PID File ---
stop_process() {
    local name="$1"
    local pid_file="$2"
    
    if [ -f "${pid_file}" ]; then
        local pid=$(cat "${pid_file}")
        if kill -0 "${pid}" 2>/dev/null; then
            kill "${pid}" 2>/dev/null
            sleep 1
            # ถ้ายังไม่หยุด ใช้ SIGKILL
            if kill -0 "${pid}" 2>/dev/null; then
                kill -9 "${pid}" 2>/dev/null
            fi
            info "หยุด ${name} (PID: ${pid}) สำเร็จ"
        else
            warn "${name} ไม่ได้ทำงานอยู่ (PID: ${pid})"
        fi
        rm -f "${pid_file}"
    else
        warn "ไม่พบ PID File ของ ${name}"
    fi
}

# =============================================================
# ขั้นตอนที่ 1: หยุด Background Daemons
# =============================================================
info "[1/5] กำลังหยุด Background Daemons..."
stop_process "Traffic Flow Collector" "${PID_DIR}/traffic_flow.pid"
stop_process "DNS Log Collector" "${PID_DIR}/dns_collector.pid"
stop_process "Quota Monitor" "${PID_DIR}/quota_monitor.pid"

# =============================================================
# ขั้นตอนที่ 2: หยุด Flask Web App
# =============================================================
info "[2/5] กำลังหยุด Flask Web App..."
stop_process "Flask App" "${PID_DIR}/flask.pid"

# ฆ่า Process Flask ที่อาจค้างอยู่
pkill -f "python3 -m app.app" 2>/dev/null || true

# =============================================================
# ขั้นตอนที่ 3: หยุด dnsmasq
# =============================================================
info "[3/5] กำลังหยุด dnsmasq..."
stop_process "dnsmasq" "${PID_DIR}/dnsmasq.pid"
killall dnsmasq 2>/dev/null || true

# คืน systemd-resolved (DNS ปกติของระบบ) และรอให้พร้อม
systemctl start systemd-resolved 2>/dev/null || true
# รอให้ systemd-resolved bind port 53 ก่อน (ป้องกัน DNS ขาด)
for i in 1 2 3 4 5; do
    systemctl is-active systemd-resolved >/dev/null 2>&1 && break
    sleep 1
done

# =============================================================
# ขั้นตอนที่ 4: หยุด hostapd
# =============================================================
info "[4/5] กำลังหยุด hostapd..."
stop_process "hostapd" "${PID_DIR}/hostapd.pid"
killall hostapd 2>/dev/null || true

# =============================================================
# ขั้นตอนที่ 5: ล้างกฎ iptables และคืนค่า Network
# =============================================================
info "[5/5] กำลังล้างกฎ iptables..."

# ล้าง Custom Chains
iptables -t nat -F HOTSPOT_PORTAL 2>/dev/null || true
iptables -t nat -X HOTSPOT_PORTAL 2>/dev/null || true
iptables -F HOTSPOT_FORWARD 2>/dev/null || true
iptables -X HOTSPOT_FORWARD 2>/dev/null || true
iptables -F HOTSPOT_INBOUND 2>/dev/null || true
iptables -X HOTSPOT_INBOUND 2>/dev/null || true

# ล้าง NAT Rules
iptables -t nat -F PREROUTING 2>/dev/null || true
iptables -t nat -F POSTROUTING 2>/dev/null || true

# ล้าง Forward Rules ที่เกี่ยวข้อง
iptables -F FORWARD 2>/dev/null || true
iptables -F INPUT 2>/dev/null || true

# คืนค่า Default Policy
iptables -P FORWARD ACCEPT
iptables -P INPUT ACCEPT

info "ล้างกฎ iptables เรียบร้อย"

# ล้าง IP และปิด Wi-Fi Interface ก่อนคืนให้ NetworkManager
# (สำคัญ: ถ้าไม่ flush IP, NM อาจ inject route ผ่าน wlp0s20f3 ทับ default route ของ LAN)
ip addr flush dev "${WIFI_INTERFACE}" 2>/dev/null || true
ip link set "${WIFI_INTERFACE}" down 2>/dev/null || true

# คืน NetworkManager ให้จัดการ Wi-Fi Interface
if command -v nmcli &> /dev/null; then
    nmcli device set "${WIFI_INTERFACE}" managed yes 2>/dev/null || true
    info "คืน NetworkManager ให้จัดการ ${WIFI_INTERFACE}"
fi

# ล้าง PID directory
rm -rf "${PID_DIR}"

# =============================================================
# แสดงผลสรุป
# =============================================================
echo ""
info "============================================="
info "  ระบบ Hotspot Gateway หยุดทำงานแล้ว"
info "============================================="
