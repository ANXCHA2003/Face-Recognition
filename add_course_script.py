import os
import firebase_admin
from firebase_admin import credentials, firestore
from dotenv import load_dotenv

# --- ตั้งค่าข้อมูล ---
TEACHER_NAME = "อัษฎาวุธ เพชรพรรณ"
COURSE_DATA = {
    'course_code': '50-407-413-003',
    'course_name': 'การจัดการระบบเครือข่าย (กลุ่ม CPE65) (ทฤษฎี)',
    'day_of_week': 'TBA',  # To Be Announced - กรุณาแก้ไขภายหลัง
    'start_time': 'TBA',   # To Be Announced - กรุณาแก้ไขภายหลัง
    'end_time': 'TBA'      # To Be Announced - กรุณาแก้ไขภายหลัง
}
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

def add_course_for_teacher(db, teacher_name, course_data):
    """ค้นหาอาจารย์ตามชื่อและเพิ่มรายวิชาใหม่"""
    try:
        # 1. ค้นหาอาจารย์ตามชื่อ
        teachers_ref = db.collection('teachers')
        query = teachers_ref.where('name', '==', teacher_name).limit(1).stream()

        teacher_doc = next(query, None)

        if not teacher_doc:
            print(f"❌ เกิดข้อผิดพลาด: ไม่พบอาจารย์ชื่อ '{teacher_name}'")
            return

        teacher_id = teacher_doc.id
        print(f"ℹ️ พบอาจารย์ '{teacher_name}' (ID: {teacher_id})")

        # 2. ตรวจสอบว่ารายวิชานี้มีอยู่แล้วหรือไม่
        courses_ref = db.collection('courses')
        existing_course_query = courses_ref.where('course_code', '==', course_data['course_code']).limit(1).stream()
        if next(existing_course_query, None):
            print(f"❌ เกิดข้อผิดพลาด: มีรายวิชา '{course_data['course_code']}' อยู่ในระบบแล้ว")
            return

        # 3. เพิ่ม teacher_id เข้าไปในข้อมูลวิชา แล้วสร้างเอกสารใหม่
        course_data_with_teacher = {**course_data, 'teacher_id': teacher_id}

        update_time, course_ref = courses_ref.add(course_data_with_teacher)

        print(f"✅ เพิ่มรายวิชา '{course_data['course_name']}' (ID: {course_ref.id}) สำเร็จ")
        print(f"   สำหรับอาจารย์: {teacher_name}")

    except Exception as e:
        print(f"❌ เกิดข้อผิดพลาด: {e}")

if __name__ == "__main__":
    db = initialize_firebase()
    if db:
        print("\n--- เริ่มการเพิ่มรายวิชา ---")
        add_course_for_teacher(db, TEACHER_NAME, COURSE_DATA)
        print("--------------------------\n")
        print("ℹ️ หมายเหตุ: วันและเวลาเรียนถูกตั้งเป็น 'TBA' กรุณาแก้ไขใน Firebase Console หรือผ่านหน้าเว็บของแอปพลิเคชัน")

