#!/bin/bash
# =============================================================
# start_hotspot.sh - เริ่มต้นระบบ Hotspot Gateway ทั้งหมด
# =============================================================
# สคริปต์นี้ทำหน้าที่:
# 1. ตั้งค่า Network Interface
# 2. ตั้งกฎ iptables (NAT, Captive Portal Redirect, Default Block)
# 3. เริ่ม hostapd (Access Point)
# 4. เริ่ม dnsmasq (DHCP + DNS)
# 5. เริ่ม Flask Web App (Captive Portal + Admin)
# 6. เริ่ม Background Daemons (Quota Monitor, DNS Log Collector, Traffic Flow Collector)
# =============================================================

# ไม่ใช้ set -e เพราะต้อง handle error ของ hostapd/dnsmasq เอง

# --- ตัวแปรตั้งค่า ---
PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
WIFI_INTERFACE="wlp0s20f3"
LAN_INTERFACE="enxc8a362d17cb5"
HOTSPOT_IP="10.0.0.1"
HOTSPOT_SUBNET="10.0.0.0/24"
FLASK_PORT=80
PID_DIR="${PROJECT_DIR}/run"

# --- สี สำหรับแสดงผล ---
RED='\033[0;31m'
GREEN='\033[0;32m'
YELLOW='\033[1;33m'
NC='\033[0m'

info()  { echo -e "${GREEN}[INFO]${NC} $1"; }
warn()  { echo -e "${YELLOW}[WARN]${NC} $1"; }
error() { echo -e "${RED}[ERROR]${NC} $1"; exit 1; }

# --- ตรวจสอบสิทธิ์ root ---
if [ "$EUID" -ne 0 ]; then
    error "กรุณารันสคริปต์ด้วย sudo: sudo bash $0"
fi

# --- ตรวจสอบว่าระบบกำลังทำงานอยู่หรือไม่ ---
if [ -f "${PID_DIR}/flask.pid" ]; then
    warn "ระบบอาจกำลังทำงานอยู่แล้ว กรุณารัน stop_hotspot.sh ก่อน"
    warn "หรือจะดำเนินการต่อ (จะหยุดระบบเดิมก่อน)..."
    bash "${PROJECT_DIR}/scripts/stop_hotspot.sh" 2>/dev/null || true
    sleep 2
fi

info "============================================="
info "  Linux Hotspot Gateway - Starting..."
info "============================================="

# สร้าง PID Directory สำหรับเก็บ Process ID
mkdir -p "${PID_DIR}"

# =============================================================
# ขั้นตอนที่ 1: ตั้งค่า Network Interface
# =============================================================
info "[1/7] กำลังตั้งค่า Network Interface..."

# ปิด NetworkManager สำหรับ Wi-Fi Interface
if command -v nmcli &> /dev/null; then
    nmcli device set "${WIFI_INTERFACE}" managed no 2>/dev/null || true
fi

# กำหนด IP ให้ Wi-Fi Interface
ip addr flush dev "${WIFI_INTERFACE}" 2>/dev/null || true
ip addr add "${HOTSPOT_IP}/24" dev "${WIFI_INTERFACE}" 2>/dev/null || true
ip link set "${WIFI_INTERFACE}" up

# เปิด IP Forwarding
sysctl -w net.ipv4.ip_forward=1 > /dev/null

info "Network Interface พร้อม"

# =============================================================
# ขั้นตอนที่ 2: ตั้งกฎ iptables
# =============================================================
info "[2/7] กำลังตั้งกฎ iptables..."

# --- ล้างกฎเดิมทั้งหมด ---
iptables -t nat -F
iptables -t mangle -F
iptables -F FORWARD
iptables -F INPUT
# สร้าง Chain สำหรับจัดการ Hotspot โดยเฉพาะ (ถ้ามีอยู่แล้วให้ล้าง)
iptables -t nat -N HOTSPOT_PORTAL 2>/dev/null || iptables -t nat -F HOTSPOT_PORTAL
iptables -N HOTSPOT_FORWARD 2>/dev/null || iptables -F HOTSPOT_FORWARD
iptables -N HOTSPOT_INBOUND 2>/dev/null || iptables -F HOTSPOT_INBOUND

# --- NAT: Masquerade ให้อุปกรณ์ใน Hotspot ออกอินเทอร์เน็ตผ่าน LAN ---
iptables -t nat -A POSTROUTING -o "${LAN_INTERFACE}" -j MASQUERADE

# --- Captive Portal Redirect ---
# ดักจับ HTTP (port 80) จากอุปกรณ์ที่ยังไม่ได้ Login -> Redirect ไปหน้า Login
# กฎนี้จะถูกข้าม (RETURN) สำหรับ MAC ที่ได้รับอนุญาตแล้ว
iptables -t nat -A PREROUTING -i "${WIFI_INTERFACE}" -p tcp --dport 80 -j HOTSPOT_PORTAL

# Default Rule: ถ้าไม่มีกฎ RETURN สำหรับ MAC นี้ -> Redirect ไปหน้า Login
iptables -t nat -A HOTSPOT_PORTAL -p tcp --dport 80 -j DNAT --to-destination "${HOTSPOT_IP}:${FLASK_PORT}"

# --- Forward Chain: ควบคุมการเข้าถึงอินเทอร์เน็ต ---
iptables -A FORWARD -i "${WIFI_INTERFACE}" -o "${LAN_INTERFACE}" -j HOTSPOT_FORWARD
# Return traffic ผ่าน HOTSPOT_INBOUND เพื่อนับ Download bytes ต่อ IP
iptables -A FORWARD -i "${LAN_INTERFACE}" -o "${WIFI_INTERFACE}" -m state --state RELATED,ESTABLISHED -j HOTSPOT_INBOUND
# Default: ACCEPT return traffic (MAC ที่ Login แล้วมี per-IP rule นำไปก่อน)
iptables -A HOTSPOT_INBOUND -j ACCEPT

# อนุญาต Traffic จาก Hotspot ไปหา Hotspot Server เอง (DNS, DHCP, HTTP)
iptables -A INPUT -i "${WIFI_INTERFACE}" -p udp --dport 53 -j ACCEPT
iptables -A INPUT -i "${WIFI_INTERFACE}" -p udp --dport 67 -j ACCEPT
iptables -A INPUT -i "${WIFI_INTERFACE}" -p tcp --dport ${FLASK_PORT} -j ACCEPT

# Default Forward Rule: BLOCK ทุกคนที่ยังไม่ Login
# (MAC ที่ Login แล้วจะมีกฎ ACCEPT อยู่ก่อนหน้านี้ใน HOTSPOT_FORWARD chain)
iptables -A HOTSPOT_FORWARD -j DROP


info "iptables ตั้งค่าเรียบร้อย (Default: BLOCK all, Captive Portal: Active)"

# =============================================================
# ขั้นตอนที่ 3: เริ่ม hostapd (Access Point)
# =============================================================
info "[3/7] กำลังเริ่ม hostapd..."

# หยุด hostapd เดิม (ถ้ามี)
killall hostapd 2>/dev/null || true
sleep 1

# เริ่ม hostapd ในโหมด Background
if hostapd -B /etc/hostapd/hostapd.conf -P "${PID_DIR}/hostapd.pid"; then
    info "hostapd เริ่มทำงาน (PID: $(cat ${PID_DIR}/hostapd.pid 2>/dev/null))"
else
    error "hostapd เริ่มทำงานไม่สำเร็จ! ตรวจสอบ: hostapd -d /etc/hostapd/hostapd.conf"
fi

# =============================================================
# ขั้นตอนที่ 4: เริ่ม dnsmasq (DHCP + DNS Log)
# =============================================================
info "[4/7] กำลังเริ่ม dnsmasq..."

# หยุด dnsmasq เดิม (ถ้ามี)
killall dnsmasq 2>/dev/null || true

# หยุด systemd-resolved เพราะมันจับ port 53 ไว้ ทำให้ dnsmasq เริ่มไม่ได้
systemctl stop systemd-resolved 2>/dev/null || true
sleep 1

# เริ่ม dnsmasq
if dnsmasq --conf-file=/etc/dnsmasq.conf --pid-file="${PID_DIR}/dnsmasq.pid"; then
    info "dnsmasq เริ่มทำงาน (PID: $(cat ${PID_DIR}/dnsmasq.pid 2>/dev/null))"
else
    error "dnsmasq เริ่มทำงานไม่สำเร็จ!"
fi

# =============================================================
# ขั้นตอนที่ 5: เริ่ม Flask Web App
# =============================================================
info "[5/7] กำลังเริ่ม Flask Web Application..."

source "${PROJECT_DIR}/venv/bin/activate"

# สร้าง logs directory ก่อนเริ่ม Flask
mkdir -p "${PROJECT_DIR}/logs"

# เริ่ม Flask App ในโหมด Background
cd "${PROJECT_DIR}"
python3 -m app.app \
    --host "${HOTSPOT_IP}" \
    --port "${FLASK_PORT}" \
    > "${PROJECT_DIR}/logs/flask.log" 2>&1 &
FLASK_PID=$!
echo "${FLASK_PID}" > "${PID_DIR}/flask.pid"

info "Flask Web App เริ่มทำงาน (PID: ${FLASK_PID}, Port: ${FLASK_PORT})"

# =============================================================
# ขั้นตอนที่ 6: เริ่ม Background Daemons
# =============================================================
info "[6/7] กำลังเริ่ม Background Daemons..."

# Daemon 1: Quota Monitor
python3 "${PROJECT_DIR}/daemons/quota_monitor.py" \
    > "${PROJECT_DIR}/logs/quota_monitor.log" 2>&1 &
echo $! > "${PID_DIR}/quota_monitor.pid"
info "Quota Monitor เริ่มทำงาน (PID: $(cat ${PID_DIR}/quota_monitor.pid))"

# Daemon 2: DNS Log Collector
python3 "${PROJECT_DIR}/daemons/dns_log_collector.py" \
    > "${PROJECT_DIR}/logs/dns_collector.log" 2>&1 &
echo $! > "${PID_DIR}/dns_collector.pid"
info "DNS Log Collector เริ่มทำงาน (PID: $(cat ${PID_DIR}/dns_collector.pid))"

# =============================================================
# ขั้นตอนที่ 7: เริ่ม Traffic Flow Collector (conntrack)
# =============================================================
info "[7/7] กำลังเริ่ม Traffic Flow Collector..."

# ตรวจสอบว่ามี conntrack-tools
if command -v conntrack &> /dev/null; then
    python3 "${PROJECT_DIR}/daemons/traffic_flow_collector.py" \
        > "${PROJECT_DIR}/logs/traffic_flow.log" 2>&1 &
    echo $! > "${PID_DIR}/traffic_flow.pid"
    info "Traffic Flow Collector เริ่มทำงาน (PID: $(cat ${PID_DIR}/traffic_flow.pid))"
else
    warn "conntrack ไม่พบ! ติดตั้ง: sudo apt install conntrack"
    warn "Traffic Flow Collector จะไม่ทำงานจนกว่าจะติดตั้ง conntrack-tools"
fi

deactivate

# =============================================================
# แสดงผลสรุป
# =============================================================
echo ""
info "============================================="
info "  ระบบ Hotspot Gateway เริ่มทำงานแล้ว!"
info "============================================="
info "  SSID:           CY_Wi-Fi"
info "  Hotspot IP:     ${HOTSPOT_IP}"
info "  Captive Portal: http://${HOTSPOT_IP}"
info "  Admin Panel:    http://${HOTSPOT_IP}/admin"
info ""
info "  Log Files:"
info "    Flask:         ${PROJECT_DIR}/logs/flask.log"
info "    Quota Monitor: ${PROJECT_DIR}/logs/quota_monitor.log"
info "    DNS Collector: ${PROJECT_DIR}/logs/dns_collector.log"
info "    Traffic Flow:  ${PROJECT_DIR}/logs/traffic_flow.log"
info "    dnsmasq:       /var/log/dnsmasq.log"
info ""
info "  หยุดระบบ: sudo bash ${PROJECT_DIR}/scripts/stop_hotspot.sh"
info "============================================="
