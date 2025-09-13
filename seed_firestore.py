import firebase_admin
from firebase_admin import credentials, firestore
from werkzeug.security import generate_password_hash
import os
import click
from flask.cli import with_appcontext

# This script should be run within the Flask application context to ensure
# environment variables and Firebase app are handled correctly.

def get_db():
    """Returns a Firestore client instance."""
    # Ensure Firebase is initialized (it should be by the app factory)
    if not firebase_admin._apps:
        raise RuntimeError("Firebase has not been initialized. Run this command with 'flask <command>'.")
    return firestore.client()

def add_admin(db, username, name, password_plaintext):
    """Adds or updates an admin user in the 'admins' collection."""
    admin_ref = db.collection('admins')
    query = admin_ref.where('username', '==', username).limit(1).stream()
    existing_doc = next(query, None)

    hashed_password = generate_password_hash(password_plaintext)
    user_data = {
        'username': username,
        'name': name,
        'password': hashed_password
    }

    if existing_doc:
        existing_doc.reference.update(user_data)
        print(f"🔄 อัปเดตผู้ดูแลระบบ {username} สำเร็จแล้ว")
    else:
        admin_ref.add(user_data)
        print(f"✅ เพิ่มผู้ดูแลระบบ {username} สำเร็จแล้ว")

def add_teacher(db, username, name, password_plaintext):
    """Adds or updates a teacher in the 'teachers' collection."""
    teacher_ref = db.collection('teachers')
    query = teacher_ref.where('username', '==', username).limit(1).stream()
    existing_doc = next(query, None)

    hashed_password = generate_password_hash(password_plaintext)
    user_data = {
        'username': username,
        'name': name,
        'password': hashed_password
    }

    if existing_doc:
        existing_doc.reference.update(user_data)
        print(f"🔄 อัปเดตอาจารย์ {username} สำเร็จแล้ว")
        return existing_doc.id
    else:
        doc_ref, _ = teacher_ref.add(user_data)
        print(f"✅ เพิ่มอาจารย์ {username} สำเร็จแล้ว")
        return doc_ref.id

def add_student(db, student_id, name, password_plaintext):
    """Adds or updates a student in the 'students' collection."""
    student_ref = db.collection('students')
    query = student_ref.where('student_id', '==', student_id).limit(1).stream()
    existing_doc = next(query, None)

    hashed_password = generate_password_hash(password_plaintext)
    user_data = {
        'student_id': student_id,
        'name': name,
        'password': hashed_password,
        'face_descriptor': None
    }

    if existing_doc:
        # If student exists, update their data and reset face descriptor.
        existing_doc.reference.update(user_data)
        print(f"🔄 อัปเดตนักศึกษา {student_id} สำเร็จแล้ว")
        return existing_doc.id
    else:
        doc_ref, _ = student_ref.add(user_data)
        print(f"✅ เพิ่มนักศึกษา {student_id} สำเร็จแล้ว")
        return doc_ref.id

def add_course(db, course_code, course_name, teacher_id, day_of_week=None, start_time=None, end_time=None):
    """Adds or updates a course in the 'courses' collection."""
    if not teacher_id:
        print(f"❌ ไม่สามารถเพิ่มวิชา {course_code} ได้เนื่องจากไม่มี Teacher ID")
        return None

    course_ref = db.collection('courses')
    query = course_ref.where('course_code', '==', course_code).limit(1).stream()
    existing_doc = next(query, None)

    course_data = {
        'course_code': course_code,
        'course_name': course_name,
        'teacher_id': teacher_id,
        'day_of_week': day_of_week,
        'start_time': start_time,
        'end_time': end_time
    }

    if existing_doc:
        existing_doc.reference.update(course_data)
        print(f"🔄 อัปเดตวิชา {course_code} สำเร็จแล้ว")
        return existing_doc.id
    else:
        doc_ref, _ = course_ref.add(course_data)
        print(f"✅ เพิ่มวิชา {course_code} สำเร็จแล้ว")
        return doc_ref.id

def enroll_student(db, student_internal_id, course_id):
    """Enrolls a student in a course, ensuring no duplicates."""
    if not student_internal_id or not course_id:
        return

    enrollment_ref = db.collection('enrollments')
    query = enrollment_ref.where('student_id', '==', student_internal_id).where('course_id', '==', course_id).limit(1).stream()
    if len(list(query)) > 0:
        # Already enrolled or pending, skip.
        print(f"  -> นักศึกษาลงทะเบียนวิชานี้แล้ว (ข้าม)")
        return

    enrollment_ref.add({
        'student_id': student_internal_id,
        'course_id': course_id,
        'status': 'approved' # Auto-approve for seeding
    })
    print(f"  -> ลงทะเบียนนักศึกษาในวิชาสำเร็จ")


@click.command('seed-db')
@with_appcontext
def seed_db_command():
    """Seeds the Firestore database with initial data."""
    db = get_db()
    print("\n--- 🚀 กำลังเพิ่มข้อมูลเริ่มต้นลงใน Firestore ---")
    
    # 1. Add Admin
    add_admin(db, 'admin', 'ผู้ดูแลระบบหลัก', 'adminpass')

    # 2. Add Teacher
    teacher_id = add_teacher(db, 'asadawood.p', 'อาจารย์อัษฎาวุธ เพชรพรรณ', 'teacherpass1')

    # 3. Add Course
    course_id = add_course(db, '50-407-413-003', 'การจัดการระบบเครือข่าย', teacher_id, day_of_week='พุธ', start_time='13:00', end_time='16:00')

    # 4. Add Students and Enroll them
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
        # Use student_id as the default password
        student_internal_id = add_student(db, student['student_id'], student['name'], student['student_id'])
        # Enroll the newly created student in the course
        enroll_student(db, student_internal_id, course_id)

    print("\n✅ เพิ่มข้อมูลเริ่มต้นทั้งหมดลงใน Firestore เรียบร้อยแล้ว")

def register_commands(app):
    """Registers CLI commands with the Flask app."""
    app.cli.add_command(seed_db_command)