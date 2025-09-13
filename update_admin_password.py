import os
import firebase_admin
from firebase_admin import credentials, firestore
from werkzeug.security import generate_password_hash
from dotenv import load_dotenv

# --- การตั้งค่า ---
ADMIN_USERNAME = "admin"
NEW_PASSWORD = "Admin@P4ssw0rd!" # รหัสผ่านใหม่ที่ต้องการตั้ง (แนะนำให้ใช้รหัสที่ปลอดภัย)
# --- สิ้นสุดการตั้งค่า ---

def initialize_firebase():
    """เชื่อมต่อกับ Firebase Admin SDK"""
    try:
        if not firebase_admin._apps:
            load_dotenv()
            cred_path = os.environ.get('FIREBASE_CREDENTIALS_PATH')
            if not cred_path:
                raise ValueError("กรุณาตั้งค่า FIREBASE_CREDENTIALS_PATH ในไฟล์ .env")
            if not os.path.exists(cred_path):
                raise FileNotFoundError(f"ไม่พบไฟล์ credentials ของ Firebase ที่: '{cred_path}'")

            cred = credentials.Certificate(cred_path)
            firebase_admin.initialize_app(cred)
            print("✅ เชื่อมต่อ Firebase สำเร็จ")
        return firestore.client()
    except Exception as e:
        print(f"❌ เกิดข้อผิดพลาดในการเชื่อมต่อ Firebase: {e}")
        return None

def update_admin_password(db, username, new_password):
    """ค้นหาผู้ดูแลระบบและอัปเดตรหัสผ่านให้เป็นแบบเข้ารหัส"""
    try:
        # 1. ค้นหาผู้ดูแลระบบ
        admins_ref = db.collection('admins')
        query = admins_ref.where('username', '==', username).limit(1).stream()

        admin_doc = next(query, None)

        if not admin_doc:
            print(f"❌ เกิดข้อผิดพลาด: ไม่พบผู้ดูแลระบบชื่อ '{username}'")
            print("   กรุณาสร้างผู้ดูแลระบบก่อนโดยใช้คำสั่ง:")
            print(f'   python -m flask create-admin {username} "{new_password}" "ผู้ดูแลระบบ"')
            return

        admin_id = admin_doc.id
        print(f"ℹ️ พบผู้ดูแลระบบ '{username}' (ID: {admin_id})")

        # 2. สร้าง hash สำหรับรหัสผ่านใหม่
        hashed_password = generate_password_hash(new_password)
        print(f"   กำลังสร้างรหัสผ่านที่เข้ารหัสแล้ว...")

        # 3. อัปเดตรหัสผ่านใน Firestore
        admin_ref = admins_ref.document(admin_id)
        admin_ref.update({'password': hashed_password})

        print(f"✅ อัปเดตรหัสผ่านสำหรับ '{username}' เรียบร้อยแล้ว")
        print("   ตอนนี้คุณสามารถเข้าสู่ระบบด้วย:")
        print(f"   Username: {username}")
        print(f"   Password: {new_password}")

    except Exception as e:
        print(f"❌ เกิดข้อผิดพลาด: {e}")

if __name__ == "__main__":
    db = initialize_firebase()
    if db:
        print("\n--- เริ่มสคริปต์อัปเดตรหัสผ่านผู้ดูแลระบบ ---")
        update_admin_password(db, ADMIN_USERNAME, NEW_PASSWORD)
        print("-------------------------------------------\n")
