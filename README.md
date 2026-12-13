# G07 HQ DMZ Application Server (`G07-HQ-DMZ-SRV`)

## ข้อมูลจำเพาะของเครื่อง (Node Specifications)
* **บทบาท:** DMZ Web Portal Server สำหรับระบบธนาคาร ABK
* **ระบบปฏิบัติการ:** Ubuntu 24.04 LTS (Noble Numbat)
* **ฮาร์ดแวร์เสมือน:** 8 vCPU | RAM 8 GB (8,192 MB) | Disk 30 GB (Thin)
* **VLAN:** VLAN 60 (DMZ Zone)
* **IP Address:** `203.0.113.12/29`
* **Default Gateway (HSRP VIP):** `203.0.113.11`
* **แอปพลิเคชันที่ให้บริการ:** Nginx HTTP Port **8080**
* **การต่อการ์ดเครือข่าย:** เชื่อมกับพอร์ต **`Gi1/0/5`** (Access VLAN 60) บน `G07-HQ-MLS01`

## คำสั่งติดตั้งและรัน Service
```bash
sudo bash setup_dmz_server.sh
```

## คำสั่งตรวจสอบสถานะ Service
```bash
# เช็คสถานะ Nginx
systemctl status nginx

# เช็คพอร์ตที่เปิด Listen
ss -lntup | grep 8080

# ทดสอบดึงหน้าเว็บ
curl -I http://203.0.113.12:8080/
```
