import psycopg2
import json
from werkzeug.security import generate_password_hash
import os

# Load environment variables from .env file for local development
from dotenv import load_dotenv
load_dotenv()

def connect_db():
    """Connects to the PostgreSQL database."""
    # For local testing, you might set these environment variables manually
    # or use a .env file with a library like python-dotenv.
    # For Google App Engine, these are set in app.yaml.
    db_user = os.environ.get('DB_USER')
    db_pass = os.environ.get('DB_PASS')
    db_name = os.environ.get('DB_NAME')
    db_host = os.environ.get('DB_HOST') # e.g., '/cloudsql/project:region:instance' or 'localhost'

    # The connection string format for Cloud SQL Socket
    conn_string = f"dbname='{db_name}' user='{db_user}' password='{db_pass}' host='{db_host}'"
    
    conn = psycopg2.connect(conn_string)
    return conn

# ------------------ สร้างตาราง ------------------
def create_database():
    with connect_db() as conn:
        cursor = conn.cursor()

        cursor.execute('''
        CREATE TABLE IF NOT EXISTS admins (
            id SERIAL PRIMARY KEY,
            username VARCHAR(255) NOT NULL UNIQUE,
            password TEXT NOT NULL,
            name VARCHAR(255) NOT NULL
        )
    ''')

        cursor.execute('''
        CREATE TABLE IF NOT EXISTS teachers (
            id SERIAL PRIMARY KEY,
            username VARCHAR(255) NOT NULL UNIQUE,
            password TEXT NOT NULL,
            name VARCHAR(255) NOT NULL
        )
    ''')

        cursor.execute('''
        CREATE TABLE IF NOT EXISTS students (
            id SERIAL PRIMARY KEY,
            student_id VARCHAR(50) NOT NULL UNIQUE,
            name VARCHAR(255) NOT NULL,
            password TEXT NOT NULL,
            face_descriptor TEXT
        )
    ''')

        cursor.execute('''
        CREATE TABLE IF NOT EXISTS courses (
            id SERIAL PRIMARY KEY,
            course_code VARCHAR(50) NOT NULL UNIQUE,
            course_name VARCHAR(255) NOT NULL,
            teacher_id INTEGER NOT NULL,
            day_of_week VARCHAR(20),
            start_time VARCHAR(10),
            end_time VARCHAR(10),
            FOREIGN KEY (teacher_id) REFERENCES teachers(id) ON DELETE CASCADE
        )
    ''')

        cursor.execute('''
        CREATE TABLE IF NOT EXISTS enrollments (
            id SERIAL PRIMARY KEY,
            student_id INTEGER NOT NULL,
            course_id INTEGER NOT NULL,
            status VARCHAR(20) NOT NULL DEFAULT 'pending', -- 'pending', 'approved', 'rejected'
            UNIQUE(student_id, course_id),
            FOREIGN KEY (student_id) REFERENCES students(id) ON DELETE CASCADE,
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE
        )
    ''')

        cursor.execute('''
        CREATE TABLE IF NOT EXISTS attendance (
            id SERIAL PRIMARY KEY,
            student_id VARCHAR(50) NOT NULL, -- Refers to students.student_id
            course_id INTEGER NOT NULL,
            attendance_date DATE NOT NULL,
            attendance_time TIME NOT NULL,
            status VARCHAR(50) NOT NULL,
            UNIQUE(student_id, course_id, attendance_date),
            FOREIGN KEY (course_id) REFERENCES courses(id) ON DELETE CASCADE,
            FOREIGN KEY (student_id) REFERENCES students(student_id) ON UPDATE CASCADE ON DELETE CASCADE
        )
    ''')

        print("✅ สร้างตารางทั้งหมดเรียบร้อยแล้ว")


# ------------------ เพิ่มข้อมูล ------------------

def add_admin(username, name, password_plaintext):
    with connect_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM admins WHERE username = %s', (username,))
        if cursor.fetchone():
            print(f"⚠️ ผู้ดูแลระบบ {username} มีอยู่แล้ว")
        else:
            hashed = generate_password_hash(password_plaintext)
            cursor.execute('INSERT INTO admins (username, password, name) VALUES (%s, %s, %s)',
                           (username, hashed, name))
            print(f"✅ เพิ่มผู้ดูแลระบบ {username} สำเร็จแล้ว")


def add_teacher(username, name, password_plaintext):
    with connect_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM teachers WHERE username = %s', (username,))
        if cursor.fetchone():
            print(f"⚠️ อาจารย์ {username} มีอยู่แล้ว")
        else:
            hashed = generate_password_hash(password_plaintext)
            cursor.execute('INSERT INTO teachers (username, password, name) VALUES (%s, %s, %s)',
                           (username, hashed, name))
            print(f"✅ เพิ่มอาจารย์ {username} สำเร็จแล้ว")


def add_student(student_id, name, password_plaintext, face_descriptor=None):
    with connect_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM students WHERE student_id = %s', (student_id,))
        if cursor.fetchone():
            print(f"⚠️ นักศึกษา {student_id} มีอยู่แล้ว")
        else:
            hashed = generate_password_hash(password_plaintext)
            descriptor_json = json.dumps(face_descriptor) if face_descriptor else None
            cursor.execute('''
                INSERT INTO students (student_id, name, password, face_descriptor)
                VALUES (%s, %s, %s, %s)''',
                (student_id, name, hashed, descriptor_json)
            )
            print(f"✅ เพิ่มนักศึกษา {student_id} สำเร็จแล้ว")


def get_teacher_id_by_username(username):
    with connect_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM teachers WHERE username = %s', (username,))
        result = cursor.fetchone()
        return result[0] if result else None


def add_course(course_code, course_name, teacher_username, day_of_week=None, start_time=None, end_time=None):
    teacher_id = get_teacher_id_by_username(teacher_username)
    if not teacher_id:
        print(f"❌ ไม่พบอาจารย์ {teacher_username}")
        return

    with connect_db() as conn:
        cursor = conn.cursor()
        cursor.execute('SELECT id FROM courses WHERE course_code = %s', (course_code,))
        if cursor.fetchone():
            print(f"⚠️ วิชา {course_code} มีอยู่แล้ว")
        else:
            cursor.execute('''
                INSERT INTO courses (course_code, course_name, teacher_id, day_of_week, start_time, end_time)
                VALUES (%s, %s, %s, %s, %s, %s)''',
                (course_code, course_name, teacher_id, day_of_week, start_time, end_time)
            )
            print(f"✅ เพิ่มวิชา {course_code} สำเร็จแล้ว")


def enroll_student(student_id, course_code):
    with connect_db() as conn:
        cursor = conn.cursor()

        cursor.execute('SELECT id FROM students WHERE student_id = %s', (student_id,))
        student = cursor.fetchone()
        if not student:
            print(f"❌ ไม่พบนักศึกษา {student_id}")
            return
        student_internal_id = student[0]

        cursor.execute('SELECT id FROM courses WHERE course_code = %s', (course_code,))
        course = cursor.fetchone()
        if not course:
            print(f"❌ ไม่พบวิชา {course_code}")
            return
        course_id = course[0]

        cursor.execute('''
            SELECT id FROM enrollments
            WHERE student_id = %s AND course_id = %s
        ''', (student_internal_id, course_id))
        if cursor.fetchone():
            print(f"⚠️ นักศึกษา {student_id} ลงทะเบียนในวิชา {course_code} แล้ว")
        else:
            cursor.execute('''
                INSERT INTO enrollments (student_id, course_id)
                VALUES (%s, %s)
            ''', (student_internal_id, course_id))
            print(f"✅ ลงทะเบียน {student_id} ในวิชา {course_code} สำเร็จแล้ว")


# ------------------ เรียกใช้งานทดสอบ ------------------
if __name__ == '__main__':
    create_database()
    print("\n--- กำลังเพิ่มข้อมูลเริ่มต้น ---")
    # เพิ่มอาจารย์
    add_teacher('asadawood.p', 'อาจารย์อัษฎาวุธ เพชรพรรณ', 'teacherpass1')

    # เพิ่มรายวิชาที่สอนโดยอาจารย์คนนี้
    # --- บรรทัดด้านล่างถูกปิดการใช้งานเพื่อไม่ให้สร้างวิชาเริ่มต้น ---
    # add_course('50-407-413-003', 'การจัดการระบบเครือข่าย', 'asadawood.p', day_of_week='พุธ', start_time='13:00', end_time='16:00')

    # เพิ่มนักศึกษาตามรายชื่อที่ให้มา
    default_students = [
        {'student_id': '65522110001-9', 'name': 'นาย ชินกร ขาวทองหลาง'},
        {'student_id': '65522110003-9', 'name': 'นาย จารุพัฒน์ ปัดภี'},
        {'student_id': '65522110005-9', 'name': 'นาย พรหมมินทร์ บุตรทุมพันธ์'},
        {'student_id': '65522110006-9', 'name': 'นาย เดชาบุภาพ บุตรพรม'},
        {'student_id': '65522110007-9', 'name': 'นาย อนุชา อินหากรวด'},
        {'student_id': '65522110008-9', 'name': 'นาย ธิติวุฒิ ประเสริฐศิลป์'},
        {'student_id': '65522110020-5', 'name': 'นาย อคิราห์ ไชยเชษฐ์'},
        {'student_id': '65522110021-5', 'name': 'นางสาว ชรัลดา ศรีกุลวงษ์'},
        {'student_id': '65522110023-5', 'name': 'นาย ภัคสุ มั่งสวัสดิ์'},
        {'student_id': '65522110034-3', 'name': 'นาย อนันตพล เบญจรูญ'},
        {'student_id': '65522110040-1', 'name': 'นาย ณชลช์ นามอุบล'},
        {'student_id': '65522110051-8', 'name': 'นาย กนกพล ทองโคตร'},
        {'student_id': '65522110054-8', 'name': 'นาย จิรายุ เอกอุ่น'},
        {'student_id': '65522110064-6', 'name': 'นาย จักรินทร์ มนสิน'},
        {'student_id': '65522110074-4', 'name': 'นาย จีราวัณณ์ โต๊ะสิงห์'},
        {'student_id': '65522110084-2', 'name': 'นาย ธนทรัพย์ ธีสาร'},
        {'student_id': '65522110089-2', 'name': 'นาย ธนพนษ์ ล้อมฤทธิ์'},
        {'student_id': '65522110090-0', 'name': 'นางสาว อริสา เสนคำ'},
        {'student_id': '65522110095-0', 'name': 'นาย ธนธรณ์ บุตรภูธร'},
        {'student_id': '65522110096-0', 'name': 'นาย ธีระพงษ์ แก้วหยาด'}
    ]

    print("\n--- กำลังเพิ่มนักศึกษาเริ่มต้นและลงทะเบียนเรียน ---")
    for student in default_students:
        # ใช้รหัสนักศึกษาเป็นรหัสผ่านเริ่มต้น
        add_student(student['student_id'], student['name'], student['student_id'])
        # --- บรรทัดด้านล่างถูกปิดการใช้งานเพื่อไม่ให้นักศึกษาลงทะเบียนเรียนอัตโนมัติ ---
        # ลงทะเบียนนักศึกษาในวิชาการจัดการระบบเครือข่าย
        # enroll_student(student['student_id'], '50-407-413-003')

    # หากต้องการเพิ่ม Admin
    add_admin('admin', 'ผู้ดูแลระบบหลัก', 'adminpass')
    print("\n✅ เพิ่มข้อมูลเริ่มต้นทั้งหมดเรียบร้อยแล้ว")
 