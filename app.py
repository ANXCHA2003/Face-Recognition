# c:\cv2_html\project_folder\app.py
from functools import wraps
import io
import requests
import csv
import click
from openpyxl.styles import Font, PatternFill, Border, Side, Alignment
from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify, send_file, send_from_directory
from openpyxl import Workbook

# --- New Imports for Performance ---
# By loading these libraries at startup, the face recognition API endpoint
# By loading these libraries at startup, the face recognition API endpoint
# will have a faster and more consistent response time, as it won't need
# to load them on the first request.
import base64
import uuid
import numpy as np
from PIL import Image
import face_recognition
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename
from datetime import datetime, timedelta, date
import secrets
import os
from dotenv import load_dotenv
from flask_socketio import SocketIO, emit
import firebase_admin
from firebase_admin import credentials, firestore, storage
# from firebase_admin.firestore import aggregation

# Load .env file
load_dotenv()

app = Flask(__name__)
app.secret_key = os.environ.get('FLASK_SECRET_KEY', 'a_default_fallback_key_for_local_dev')
app.permanent_session_lifetime = timedelta(days=30)
socketio = SocketIO(app)

# --- Firebase Web SDK Configuration ---
# This config is passed to the frontend for the JS SDK to initialize Firebase
firebase_web_config = {
    "apiKey": os.environ.get("FIREBASE_API_KEY"),
    "authDomain": os.environ.get("FIREBASE_AUTH_DOMAIN"),
    "projectId": os.environ.get("FIREBASE_PROJECT_ID"),
    "storageBucket": os.environ.get("FIREBASE_STORAGE_BUCKET"),
    "messagingSenderId": os.environ.get("FIREBASE_MESSAGING_SENDER_ID"),
    "appId": os.environ.get("FIREBASE_APP_ID"),
    "measurementId": os.environ.get("FIREBASE_MEASUREMENT_ID")
}

# --- Firebase Database Initialization ---
try:
    # This check prevents the "app already exists" error when the Flask reloader is active.
    if not firebase_admin._apps:
        # Check if we should use emulators based on an environment variable
        if os.environ.get('USE_FIREBASE_EMULATORS') == 'true':
            # Connect to local Firebase emulators
            # These environment variables are automatically picked up by initialize_app()
            os.environ['FIRESTORE_EMULATOR_HOST'] = '127.0.0.1:8080'
            os.environ['FIREBASE_AUTH_EMULATOR_HOST'] = '127.0.0.1:9099'
            os.environ['FIREBASE_STORAGE_EMULATOR_HOST'] = '127.0.0.1:9199'
            
            # When using emulators, initialize without credentials.
            # The Admin SDK automatically uses the project ID from the GCLOUD_PROJECT env var
            # if it's set by the emulator environment.
            firebase_admin.initialize_app()
            print("✅ Connected to Firebase EMULATORS.")
        else:
            # Connect to production Firebase using credentials
            cred_path = os.environ.get('FIREBASE_CREDENTIALS_PATH')
            if not cred_path:
                raise ValueError(
                    "The 'FIREBASE_CREDENTIALS_PATH' environment variable is not set. "
                    "Please set it in your .env file or system environment."
                )
            if not os.path.exists(cred_path):
                raise FileNotFoundError(f"Firebase credentials file not found at path: '{cred_path}'")

            cred = credentials.Certificate(cred_path)
            firebase_admin.initialize_app(cred, {
                'storageBucket': os.environ.get("FIREBASE_STORAGE_BUCKET")
            })
            print("✅ Successfully connected to production Firebase.")
except Exception as e:
    print(f"Error: Could not connect to Firebase: {e}")
    raise

def get_db():
    """Returns a Firestore client instance."""
    return firestore.client()

ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'pdf'}

def allowed_file(filename):
    return '.' in filename and \
           filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def log_activity(actor_role, actor_name, action, details=None):
    """Logs an activity to the 'activity_logs' collection in Firestore."""
    try:
        db = get_db()
        log_entry = {
            'timestamp': firestore.SERVER_TIMESTAMP,
            'actor_role': actor_role,
            'actor_name': actor_name,
            'action': action,
            'details': details or {}
        }
        db.collection('activity_logs').add(log_entry)
    except Exception as e:
        # Log to console if Firestore logging fails, to not interrupt the main operation.
        print(f"!!! Failed to log activity: {e}")

def send_line_notification(line_user_id, message):
    """Sends a push message to a user via LINE Messaging API."""
    if not line_user_id:
        return
    
    channel_access_token = os.environ.get('LINE_CHANNEL_ACCESS_TOKEN')
    if not channel_access_token:
        print("Error: LINE_CHANNEL_ACCESS_TOKEN is not set in environment variables.")
        return

    url = 'https://api.line.me/v2/bot/message/push'
    headers = {
        'Content-Type': 'application/json',
        'Authorization': f'Bearer {channel_access_token}'
    }
    data = {
        'to': line_user_id,
        'messages': [{'type': 'text', 'text': message}]
    }
    try:
        response = requests.post(url, headers=headers, json=data, timeout=5)
        response.raise_for_status()
    except requests.exceptions.RequestException as e:
        print(f"Error sending LINE notification: {e}")
# --- Database Helper Functions ---

def get_all_students():
    """Fetches all students from Firestore, ordered by student_id."""
    db = get_db()
    students_query = db.collection('students').order_by('student_id').stream()
    students = []
    for doc in students_query:
        student_data = doc.to_dict()
        student_data['id'] = doc.id
        students.append(student_data)
    return students

def get_all_teachers():
    """Fetches all teachers from Firestore, ordered by username."""
    db = get_db()
    teachers_query = db.collection('teachers').order_by('username').stream()
    teachers = []
    for doc in teachers_query:
        teacher_data = doc.to_dict()
        teacher_data['id'] = doc.id
        teachers.append(teacher_data)
    return teachers

def get_all_courses():
    """Fetches all courses from Firestore, ordered by course_code."""
    db = get_db()
    courses_query = db.collection('courses').order_by('course_code').stream()
    courses = []
    for doc in courses_query:
        course_data = doc.to_dict()
        course_data['id'] = doc.id
        courses.append(course_data)
    return courses

def _get_daily_attendance_records(db, teacher_id, selected_date, selected_course_id=None): # type: ignore
    """
    Helper function to fetch and process daily attendance records efficiently,
    avoiding N+1 query issues by fetching data in bulk.
    """
    # 1. Get all courses for the teacher to build a local map and list of IDs.
    teacher_courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    teacher_courses_map = {doc.id: doc.to_dict() for doc in teacher_courses_query}
    teacher_course_ids = list(teacher_courses_map.keys())

    if not teacher_course_ids:
        return [], teacher_courses_map # Return early if the teacher has no courses.

    # 2. Build the base attendance query based on whether a specific course is selected.
    if selected_course_id:
        if selected_course_id not in teacher_course_ids:
            return [], teacher_courses_map # The selected course doesn't belong to this teacher.
        query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('course_id', '==', selected_course_id), firestore.FieldFilter('attendance_date', '==', selected_date)]))
    else:
        query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('course_id', 'in', teacher_course_ids), firestore.FieldFilter('attendance_date', '==', selected_date)]))
    
    attendance_docs = list(query.stream())
    if not attendance_docs:
        return [], teacher_courses_map

    # 3. Get all unique student public IDs from attendance records and fetch all student data in one query.
    student_public_ids = {rec.to_dict()['student_id'] for rec in attendance_docs}
    students_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', 'in', list(student_public_ids))).stream()
    students_map = {s.to_dict()['student_id']: s.to_dict() for s in students_query}

    # 4. Process records by combining the pre-fetched data in memory.
    processed_records = []
    for record_doc in attendance_docs:
        record = record_doc.to_dict()
        student_info = students_map.get(record['student_id'])
        course_info = teacher_courses_map.get(record['course_id'])

        if student_info and course_info:
            processed_records.append({**record, 'student_name': student_info['name'], **course_info})
    
    return processed_records, teacher_courses_map

# --- Custom Authentication Decorators ---
def login_required(f):
    """General login decorator to check if any user is logged in."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('กรุณาเข้าสู่ระบบเพื่อเข้าถึงหน้านี้', 'warning')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

def admin_required(f):
    """Decorator to check if an admin is logged in."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'role' not in session or session['role'] != 'admin':
            flash('กรุณาเข้าสู่ระบบในฐานะผู้ดูแลระบบเพื่อเข้าถึงหน้านี้', 'danger')
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated_function

def teacher_required(f):
    """Decorator to check if a teacher is logged in."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'user_id' not in session:
            flash('กรุณาเข้าสู่ระบบก่อนเข้าถึงหน้านี้', 'warning')
            return redirect(url_for('login'))
        if 'role' not in session or session['role'] != 'teacher':
            flash('คุณไม่มีสิทธิ์เข้าถึงหน้านี้ กรุณาเข้าสู่ระบบในฐานะอาจารย์', 'danger')
            return redirect(url_for('login'))
        
        # Verify teacher exists in database
        db = get_db()
        teacher_doc = db.collection('teachers').document(session['user_id']).get()
        if not teacher_doc.exists:
            session.clear()
            flash('ไม่พบข้อมูลอาจารย์ กรุณาเข้าสู่ระบบใหม่', 'danger')
            return redirect(url_for('login'))
            
        return f(*args, **kwargs)
    return decorated_function

def student_required(f):
    """Decorator to check if a student is logged in."""
    @wraps(f)
    def decorated_function(*args, **kwargs):
        if 'role' not in session or session['role'] != 'student':
            flash('กรุณาเข้าสู่ระบบในฐานะนักศึกษาเพื่อเข้าถึงหน้านี้', 'danger')
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated_function

# --- Common Routes (Login, Register, Logout, Index) - Grouped for clarity and correct loading ---
@app.route('/')
def index():
    """Renders the main index page, redirects authenticated users to their dashboards."""
    if 'role' in session:
        return redirect(url_for('dashboard'))
    return redirect(url_for('login'))

@app.route('/dashboard')
@login_required
def dashboard():
    """Redirects users to their specific dashboards based on their role."""
    if 'role' not in session:
        return redirect(url_for('login'))

    # Fetch user data based on role for personalized dashboards
    db = get_db()
    user_doc = db.collection(session['role'] + 's').document(session['user_id']).get()
    if not user_doc.exists:
        flash('ไม่พบข้อมูลผู้ใช้', 'danger')
        return redirect(url_for('logout'))  # Log out if user data is missing

    user = user_doc.to_dict()
    name = user.get('name', 'User')  # Provide a default if name is missing

    if session['role'] == 'admin':
        return redirect(url_for('admin_dashboard'))
    elif session['role'] == 'teacher':
        return redirect(url_for('teacher_dashboard'))
    elif session['role'] == 'student':
        return redirect(url_for('student_dashboard'))
    return redirect(url_for('login'))
    
@app.route('/login', methods=['GET', 'POST'])
def login():
    """Handles general user login (student or teacher)."""
    if 'role' in session:
        return redirect(url_for('index'))

    if request.method == 'POST':
        role = request.form['role']
        username = request.form['username']
        password = request.form['password']
        remember_me = request.form.get('remember_me')

        user = None
        collection_name = 'students' if role == 'student' else 'teachers'
        field_name = 'student_id' if role == 'student' else 'username'
        
        db = get_db()
        docs = db.collection(collection_name).where(filter=firestore.FieldFilter(field_name, '==', username)).limit(1).stream()
        user_doc = next(docs, None)
        if user_doc:
            user = user_doc.to_dict()
            user['id'] = user_doc.id

        if user and check_password_hash(user.get('password', ''), password):
            session['user_id'] = user['id']
            session['role'] = role
            session['name'] = user.get('name')

            session.permanent = True if remember_me else False
            log_activity(role, user.get('name'), 'LOGIN_SUCCESS')
            flash(f'เข้าสู่ระบบสำเร็จในฐานะ{"นักศึกษา" if role == "student" else "อาจารย์"}!', 'success')
            return redirect(url_for(f'{role}_dashboard'))
        else:
            flash('ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง', 'danger')
    return render_template('common/login.html')

@app.route('/register', methods=['GET', 'POST'])
def register():
    """Handles new user registration (student or teacher)."""
    if 'role' in session:
        return redirect(url_for('index'))

    if request.method == 'POST':
        role = request.form.get('role')
        username = request.form.get('username', '').strip()
        name = request.form.get('name', '').strip()
        password = request.form.get('password', '').strip()

        if not all([role, username, name, password]):
            flash('กรุณากรอกข้อมูลให้ครบถ้วน', 'danger')
            return redirect(url_for('register'))

        db = get_db()

        try:
            collection_name = ''
            field_to_check = ''
            if role == 'student':
                collection_name = 'students'
                field_to_check = 'student_id'
            elif role == 'teacher':
                collection_name = 'teachers'
                field_to_check = 'username'
            else:
                flash('บทบาทที่เลือกไม่ถูกต้อง', 'danger')
                return redirect(url_for('register'))

            existing_user_query = db.collection(collection_name).where(filter=firestore.FieldFilter(field_to_check, '==', username)).limit(1).stream()
            if len(list(existing_user_query)) > 0:
                if role == 'student':
                    flash('รหัสนักศึกษานี้มีอยู่ในระบบแล้ว', 'danger')
                else:
                    flash('ชื่อผู้ใช้นี้มีอยู่ในระบบแล้ว', 'danger')
                return redirect(url_for('register'))

            hashed_password = generate_password_hash(password)
            new_user_data = {
                'name': name,
                'password': hashed_password,
                'face_descriptors': [], # Use new data model: array of maps
                'phone': '',
                'major': '',
                'year': '',
                'faculty': '',
                'parent_line_user_id': ''
            }
            new_user_data[field_to_check] = username

            db.collection(collection_name).add(new_user_data)
            
            log_activity(role, name, 'REGISTER_SUCCESS', {'username': username})
            flash(f'สมัครสมาชิก{ "นักศึกษา" if role == "student" else "อาจารย์" }สำเร็จ! กรุณาเข้าสู่ระบบ', 'success')
            return redirect(url_for('login'))

        except Exception as e:
            flash(f'เกิดข้อผิดพลาดในการบันทึกข้อมูล: {e}', 'danger')
            return redirect(url_for('register'))

    return render_template('common/register.html')

@app.route('/logout')
def logout():
    """Logs out the current user."""
    session.clear()
    flash('คุณได้ออกจากระบบแล้ว', 'info')
    return redirect(url_for('index'))

# --- SocketIO Event Handlers ---
@socketio.on('connect')
def handle_connect():
    """Handles new WebSocket connections."""
    print('Client connected:', request.sid)
    if 'role' in session and session['role'] == 'admin':
        students_data = get_all_students()
        emit('initial_student_list', students_data)
        print(f"SocketIO: Emitted initial_student_list to {request.sid}")

@socketio.on('disconnect')
def handle_disconnect():
    """Handles WebSocket disconnections."""
    print('Client disconnected:', request.sid)

@socketio.on('update_student_list')
def update_student_list():
    students_data = get_all_students()
    emit('student_list_updated', students_data, broadcast=True)

# --- Student Routes ---
@app.route('/student_dashboard')
@student_required
def student_dashboard():
    student_internal_id = session['user_id']
    db = get_db()

    # --- Fetch dashboard data ---
    try:
        # 1. Get student's public ID
        student_doc = db.collection('students').document(student_internal_id).get()
        if not student_doc.exists:
            flash('ไม่พบข้อมูลนักศึกษา', 'danger')
            return redirect(url_for('logout'))
        student_public_id = student_doc.to_dict().get('student_id')

        # 2. Get enrolled courses (approved only)
        enrollments_query = db.collection('enrollments').where(
            filter=firestore.And([
                firestore.FieldFilter('student_id', '==', student_internal_id),
                firestore.FieldFilter('status', '==', 'approved')
            ])
        ).stream()
        
        enrolled_course_ids = [e.to_dict()['course_id'] for e in enrollments_query]
        enrolled_courses_details = []
        if enrolled_course_ids:
            course_refs = [db.collection('courses').document(cid) for cid in enrolled_course_ids]
            courses_query = db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()
            for doc in courses_query:
                enrolled_courses_details.append(doc.to_dict())

        # 3. Find next upcoming class
        next_class = None
        if enrolled_courses_details:
            day_map = {'จันทร์': 0, 'อังคาร': 1, 'พุธ': 2, 'พฤหัสบดี': 3, 'ศุกร์': 4, 'เสาร์': 5, 'อาทิตย์': 6}
            today_index = datetime.now().weekday()
            now_time_str = datetime.now().strftime('%H:%M')

            # Sort courses by day of week and start time
            sorted_courses = sorted(
                [c for c in enrolled_courses_details if c.get('day_of_week') and c.get('start_time')],
                key=lambda x: (day_map.get(x['day_of_week'], 7), x['start_time'])
            )

            # Find next class today
            for course in sorted_courses:
                if day_map.get(course['day_of_week']) == today_index and course['start_time'] > now_time_str:
                    next_class = course
                    break
            
            # If no more classes today, find first class on a subsequent day this week
            if not next_class:
                for course in sorted_courses:
                    if day_map.get(course['day_of_week'], 7) > today_index:
                        next_class = course
                        break
            
            # If still no class, find the first class next week
            if not next_class and sorted_courses:
                next_class = sorted_courses[0]

        # 4. Get recent attendance (last 3)
        recent_attendance = []
        if student_public_id:
            attendance_query = db.collection('attendance').where(
                filter=firestore.FieldFilter('student_id', '==', student_public_id)
            ).order_by('attendance_date', direction=firestore.Query.DESCENDING).order_by('attendance_time', direction=firestore.Query.DESCENDING).limit(3).stream()
            
            processed_records = _fetch_and_process_attendance_for_report(db, attendance_query)
            recent_attendance = processed_records

        stats = {
            'enrolled_courses_count': len(enrolled_course_ids),
            'next_class': next_class,
            'recent_attendance': recent_attendance
        }

        return render_template('student/dashboard_student.html', name=session['name'], stats=stats)

    except Exception as e:
        print(f"Error fetching student dashboard data: {e}")
        flash('เกิดข้อผิดพลาดในการดึงข้อมูลแดชบอร์ด', 'danger')
        # Render with empty stats to avoid crashing the page
        return render_template('student/dashboard_student.html', name=session['name'], stats={
            'enrolled_courses_count': 0,
            'next_class': None,
            'recent_attendance': []
        })

@app.route('/student/enroll_face')
@student_required
def student_enroll_face():
    student_internal_id = session['user_id']
    db = get_db()
    student_doc = db.collection('students').document(student_internal_id).get()
    if student_doc.exists:
        student = student_doc.to_dict()
        student['id'] = student_doc.id
        return render_template('student/student_enroll_face.html', name=session['name'], student=student)
    flash('ไม่พบข้อมูลนักศึกษาของคุณ', 'danger')
    return redirect(url_for('student_dashboard'))

def _is_face_already_enrolled(db, new_descriptor_np, current_student_internal_id):
    """
    Checks if a face descriptor already exists for any other student in the database.
    This is a heavy operation and should be used sparingly (e.g., only on first enrollment).
    """
    import face_recognition
    import numpy as np

    all_students_query = db.collection('students').stream()
    for student_doc in all_students_query:
        # Skip the current student's own document
        if student_doc.id == current_student_internal_id:
            continue

        student_data = student_doc.to_dict()
        # The data model is an array of maps: [{'descriptor': [0.1, ...]}, ...]
        existing_descriptor_maps = student_data.get('face_descriptors', [])
        if existing_descriptor_maps:
            # Extract just the descriptor arrays for comparison
            existing_descriptors = [item['descriptor'] for item in existing_descriptor_maps if 'descriptor' in item]
            existing_descriptors_np = [np.array(desc) for desc in existing_descriptors]
            
            # Compare the new face with all existing faces for this other student
            matches = face_recognition.compare_faces(existing_descriptors_np, new_descriptor_np, tolerance=0.5)
            if True in matches:
                # Match found with another student, return their name for the error message
                return student_data.get('name', 'another student') 
                
    # No match found across all other students
    return None

@app.route('/api/student_enroll_face', methods=['POST'])
@student_required
def api_student_enroll_face():
    student_internal_id_from_session = session['user_id']
    data = request.get_json()
    face_descriptor = data.get('face_descriptor')

    if not face_descriptor:
        return jsonify({'success': False, 'message': 'ข้อมูลใบหน้าไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        student_ref = db.collection('students').document(student_internal_id_from_session)
        student_doc = student_ref.get()
        if not student_doc.exists:
            return jsonify({'success': False, 'message': 'ไม่พบข้อมูลนักศึกษา'}), 404
        
        student_data = student_doc.to_dict()
        # The data model is an array of maps: [{'descriptor': [0.1, ...]}, ...]
        existing_descriptor_maps = student_data.get('face_descriptors', [])

        if len(existing_descriptor_maps) >= 3:
            return jsonify({'success': False, 'message': 'คุณได้ลงทะเบียนใบหน้าครบ 3 รูปแล้ว'}), 400

        # Convert new descriptor to numpy array for comparison
        new_descriptor_np = np.array(face_descriptor)

        # Check if the new face is too similar to the ones already enrolled by THIS student
        if existing_descriptor_maps:
            import face_recognition
            import numpy as np
            # Extract the raw descriptor arrays for comparison
            existing_descriptors = [item['descriptor'] for item in existing_descriptor_maps if 'descriptor' in item]
            existing_descriptors_np = [np.array(desc) for desc in existing_descriptors]
            matches = face_recognition.compare_faces(existing_descriptors_np, new_descriptor_np, tolerance=0.5)
            if True in matches:
                return jsonify({'success': False, 'message': 'ใบหน้านี้คล้ายกับรูปที่คุณลงทะเบียนไปแล้ว กรุณาเปลี่ยนท่าทางเล็กน้อย'}), 400

        # Only perform the expensive global check for the FIRST face enrollment
        if len(existing_descriptor_maps) == 0:
            conflicting_student_name = _is_face_already_enrolled(db, new_descriptor_np, student_internal_id_from_session)
            if conflicting_student_name:
                return jsonify({'success': False, 'message': f'ใบหน้านี้คล้ายกับใบหน้าที่ลงทะเบียนแล้วโดย {conflicting_student_name}'}), 409

        # WRAP the new descriptor in a map and append it to the list of maps
        new_descriptor_map = {'descriptor': face_descriptor}
        existing_descriptor_maps.append(new_descriptor_map)
        
        student_ref.update({'face_descriptors': existing_descriptor_maps})
        
        new_count = len(existing_descriptor_maps)
        message = f'บันทึกใบหน้าสำเร็จ ({new_count}/3)'
        if new_count == 3:
            message = 'ลงทะเบียนใบหน้าครบ 3 รูปแล้ว!'

        return jsonify({'success': True, 'message': message, 'enrolled_count': new_count})
    except Exception as e:
        print(f"Error saving student face descriptor: {e}")
        return jsonify({'success': False, 'message': f'เกิดข้อผิดพลาดในการบันทึกใบหน้า: {str(e)}'}), 500

@app.route('/student/edit_profile', methods=['GET', 'POST'])
@student_required
def student_edit_profile():
    student_id = session['user_id']
    db = get_db()
    student_ref = db.collection('students').document(student_id)
    student_doc = student_ref.get()

    if not student_doc.exists:
        flash('ไม่พบข้อมูลผู้ใช้', 'danger')
        return redirect(url_for('student_dashboard'))
    student = student_doc.to_dict()

    if request.method == 'POST':
        name = request.form['name'].strip()
        phone = request.form.get('phone', '').strip()
        major = request.form.get('major', '').strip()
        faculty = request.form.get('faculty', '').strip()
        parent_line_user_id = request.form.get('parent_line_user_id', '').strip()
        year = request.form.get('year', '').strip()
        current_password = request.form['current_password'].strip()
        new_password = request.form['new_password'].strip()
        confirm_new_password = request.form['confirm_new_password'].strip()

        if not check_password_hash(student['password'], current_password):
            flash('รหัสผ่านปัจจุบันไม่ถูกต้อง', 'danger')
            return render_template('student/student_edit_profile.html', student=student, name=session['name'])

        update_data = {
            'name': name,
            'phone': phone,
            'major': major,
            'year': year,
            'faculty': faculty,
            'parent_line_user_id': parent_line_user_id
        }

        if new_password:
            if new_password != confirm_new_password:
                flash('รหัสผ่านใหม่ไม่ตรงกัน', 'danger')
                return render_template('student/student_edit_profile.html', student=student, name=session['name'])
            update_data['password'] = generate_password_hash(new_password)

        try:
            student_ref.update(update_data)
            session['name'] = name
            flash('แก้ไขข้อมูลส่วนตัวสำเร็จแล้ว', 'success')
            return redirect(url_for('student_dashboard'))
        except Exception as e:
            flash(f'เกิดข้อผิดพลาดในการบันทึก: {e}', 'danger')

    return render_template('student/student_edit_profile.html', student=student, name=session['name'])

@app.route('/student/enroll_course', methods=['GET', 'POST'])
@student_required
def student_enroll_course():
    student_internal_id = session['user_id']
    db = get_db()

    if request.method == 'POST':
        course_id_to_enroll = request.form.get('course_id')
        if not course_id_to_enroll:
            flash('กรุณาเลือกรหัสวิชาที่ต้องการลงทะเบียน', 'danger')
            return redirect(url_for('student_enroll_course'))
        
        enrollment_query = db.collection('enrollments').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', student_internal_id), firestore.FieldFilter('course_id', '==', course_id_to_enroll)])).limit(1).stream()
        existing_enrollment = next(enrollment_query, None)
        
        if existing_enrollment:
            status = existing_enrollment.to_dict().get('status')
            if status == 'pending':
                flash('คุณได้ส่งคำขอลงทะเบียนวิชานี้ไปแล้วและกำลังรอการอนุมัติ', 'warning')
            elif status == 'approved':
                flash('คุณได้ลงทะเบียนวิชานี้เรียบร้อยแล้ว', 'info')
            elif status == 'rejected':
                flash('คำขอลงทะเบียนวิชานี้ของคุณถูกปฏิเสธไปก่อนหน้านี้', 'danger')
        else:
            try:
                # Get course and student info for the notification
                course_doc = db.collection('courses').document(course_id_to_enroll).get()
                if not course_doc.exists:
                    flash('ไม่พบรายวิชาที่ต้องการลงทะเบียน', 'danger')
                    return redirect(url_for('student_enroll_course'))
                
                course_data = course_doc.to_dict()
                teacher_id = course_data.get('teacher_id')
                course_name = course_data.get('course_name')
                student_name = session.get('name')

                db.collection('enrollments').add({
                    'student_id': student_internal_id,
                    'course_id': course_id_to_enroll,
                    'status': 'pending'
                })
                # Create notification for the teacher
                if teacher_id:
                    notification_message = f"นักศึกษา '{student_name}' ได้ขอลงทะเบียนในรายวิชา '{course_name}'"
                    db.collection('notifications').add({
                        'teacher_id': teacher_id,
                        'message': notification_message,
                        'link': url_for('teacher_enrollment_requests'),
                        'timestamp': firestore.SERVER_TIMESTAMP,
                        'read': False
                    })
                log_activity('student', session.get('name'), 'REQUEST_ENROLLMENT', {'course_id': course_id_to_enroll})
                flash('ส่งคำขอลงทะเบียนวิชาสำเร็จ! กรุณารอการอนุมัติจากอาจารย์', 'success')
            except Exception as e:
                flash(f'เกิดข้อผิดพลาดในการลงทะเบียน: {str(e)}', 'danger')
        return redirect(url_for('student_enroll_course'))

    # GET request: Display available courses
    enrolled_courses_query = db.collection('enrollments').where(filter=firestore.FieldFilter('student_id', '==', student_internal_id)).stream()
    enrolled_course_ids = [doc.to_dict()['course_id'] for doc in enrolled_courses_query]
    
    # --- Performance Optimization: Pre-fetch all teachers to avoid N+1 queries ---
    teachers_query = db.collection('teachers').stream()
    teachers_map = {doc.id: doc.to_dict() for doc in teachers_query}
    # --- End Optimization ---

    all_courses_query = db.collection('courses').order_by('course_code').stream()
    available_courses = []
    
    for doc in all_courses_query:
        course_data = doc.to_dict()
        course_id = doc.id
        if course_id not in enrolled_course_ids:
            course_data['id'] = course_id
            teacher_id = course_data.get('teacher_id')
            teacher_info = teachers_map.get(teacher_id, {})
            course_data['teacher_name'] = teacher_info.get('name', 'N/A')
            available_courses.append(course_data)
            
    return render_template('student/student_enroll_course.html',
                           name=session['name'],
                           available_courses=available_courses)

@app.route('/student/my_attendance')
@student_required
def student_view_my_attendance():
    student_id_from_session = session['user_id']
    db = get_db()

    # Get the public-facing student ID (e.g., "65012345")
    student_doc = db.collection('students').document(student_id_from_session).get()
    actual_student_id = student_doc.to_dict().get('student_id') if student_doc.exists else None

    attendance_records = []
    if actual_student_id:
        attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('student_id', '==', actual_student_id)).stream()
        attendance_docs = list(attendance_query)

        if attendance_docs:
            # --- Performance Optimization: Fetch all courses in one go ---
            course_ids = {rec.to_dict()['course_id'] for rec in attendance_docs}
            course_refs = [db.collection('courses').document(cid) for cid in course_ids]
            courses_ref = db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()
            courses_map = {doc.id: doc.to_dict() for doc in courses_ref}
            # --- End Optimization ---

            for record_doc in attendance_docs:
                record = record_doc.to_dict()
                course_data = courses_map.get(record['course_id'])
                if not course_data:
                    continue

                attendance_records.append({
                    'date': record['attendance_date'],
                    'time': record['attendance_time'],
                    'course_code': course_data.get('course_code'),
                    'course_name': course_data.get('course_name'),
                    'status': record['status']
                })
            attendance_records.sort(key=lambda x: (x['date'], x['time']), reverse=True)
    
    return render_template('student/student_attendance_history.html',
                           name=session['name'],
                           attendance_records=attendance_records)

@app.route('/student/my_schedule')
@student_required
def student_view_my_schedule():
    student_internal_id = session['user_id']
    db = get_db()
    
    enrolled_courses_query = db.collection('enrollments').where(filter=firestore.FieldFilter('student_id', '==', student_internal_id)).stream()
    enrollment_docs = list(enrolled_courses_query)
    enrolled_courses = []

    if enrollment_docs:
        # --- Performance Optimization: Fetch all related courses and teachers in bulk ---
        course_ids = {e.to_dict()['course_id'] for e in enrollment_docs}
        course_refs = [db.collection('courses').document(cid) for cid in course_ids]
        courses_ref = db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()
        courses_map = {doc.id: doc.to_dict() for doc in courses_ref}

        teacher_ids = {c['teacher_id'] for c in courses_map.values() if 'teacher_id' in c}
        teacher_refs = [db.collection('teachers').document(tid) for tid in teacher_ids]
        teachers_ref = db.collection('teachers').where(filter=firestore.FieldFilter('__name__', 'in', teacher_refs)).stream()
        teachers_map = {doc.id: doc.to_dict() for doc in teachers_ref}
        # --- End Optimization ---

        for enrollment in enrollment_docs:
            enrollment_data = enrollment.to_dict()
            course_data = courses_map.get(enrollment_data['course_id'])
            if not course_data:
                continue

            teacher_data = teachers_map.get(course_data.get('teacher_id'))
            teacher_name = teacher_data.get('name') if teacher_data else 'N/A'

            enrolled_courses.append({
                'course_id': enrollment_data['course_id'],
                'course_code': course_data.get('course_code'),
                'course_name': course_data.get('course_name'),
                'teacher_name': teacher_name,
                'day_of_week': course_data.get('day_of_week'),
                'start_time': course_data.get('start_time'),
                'end_time': course_data.get('end_time'),
                'status': enrollment_data.get('status')
            })
    
    day_order = {'จันทร์': 1, 'อังคาร': 2, 'พุธ': 3, 'พฤหัสบดี': 4, 'ศุกร์': 5, 'เสาร์': 6, 'อาทิตย์': 7}
    enrolled_courses.sort(key=lambda x: (day_order.get(x['day_of_week'], 8), x['start_time']))

    return render_template('student/student_schedule.html',
                           name=session['name'],
                           enrolled_courses=enrolled_courses)

@app.route('/student/course/<string:course_id>')
@student_required
def student_view_course_details(course_id):
    student_internal_id = session['user_id']
    db = get_db()

    try:
        # 1. Security Check: Verify the student is approved for this course.
        enrollment_query = db.collection('enrollments').where(filter=firestore.And([
            firestore.FieldFilter('student_id', '==', student_internal_id),
            firestore.FieldFilter('course_id', '==', course_id),
            firestore.FieldFilter('status', '==', 'approved')
        ])).limit(1).stream()

        if not next(enrollment_query, None):
            flash('คุณไม่มีสิทธิ์เข้าถึงรายละเอียดวิชานี้ หรือยังไม่ได้รับการอนุมัติ', 'danger')
            return redirect(url_for('student_view_my_schedule'))

        # 2. Fetch Course Details
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists:
            flash('ไม่พบรายวิชา', 'danger')
            return redirect(url_for('student_view_my_schedule'))
        
        course_data = course_doc.to_dict()
        course_data['id'] = course_doc.id
        
        teacher_doc = db.collection('teachers').document(course_data['teacher_id']).get()
        course_data['teacher_name'] = teacher_doc.to_dict().get('name', 'N/A') if teacher_doc.exists else 'N/A'

        # 3. Fetch Classmates
        classmates = []
        all_enrollments_query = db.collection('enrollments').where(filter=firestore.And([
            firestore.FieldFilter('course_id', '==', course_id),
            firestore.FieldFilter('status', '==', 'approved')
        ])).stream()
        
        classmate_ids = [
            e.to_dict()['student_id'] for e in all_enrollments_query 
            if e.to_dict()['student_id'] != student_internal_id
        ]

        if classmate_ids:
            student_refs = [db.collection('students').document(sid) for sid in classmate_ids]
            classmates_query = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()
            for student_doc in classmates_query:
                s_data = student_doc.to_dict()
                classmates.append({'name': s_data.get('name')})
            classmates.sort(key=lambda x: x['name'])

        return render_template('student/student_course_details.html',
                               name=session['name'],
                               course=course_data,
                               classmates=classmates)

    except Exception as e:
        flash(f'เกิดข้อผิดพลาด: {e}', 'danger')
        return redirect(url_for('student_view_my_schedule'))

@app.route('/student/self_checkin/<string:course_id>')
@student_required
def student_self_checkin_camera(course_id):
    """Renders the student's self check-in camera page."""
    db = get_db()
    course_doc = db.collection('courses').document(course_id).get()
    if not course_doc.exists:
        flash('ไม่พบรายวิชา', 'danger')
        return redirect(url_for('student_dashboard'))
    
    course_data = course_doc.to_dict()
    
    # Security check: Ensure student is enrolled in this course
    enrollment_query = db.collection('enrollments').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', session['user_id']), firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('status', '==', 'approved')])).limit(1).stream()
    if not next(enrollment_query, None):
        flash('คุณยังไม่ได้ลงทะเบียนหรือยังไม่ได้รับการอนุมัติในรายวิชานี้', 'warning')
        return redirect(url_for('student_dashboard'))

    return render_template(
        'live_checkin_camera.html',
        course_id=course_id,
        course_name=f"{course_data.get('course_code')} - {course_data.get('course_name')}",
        firebase_config_json=firebase_web_config
    )

@app.route('/student/course/<string:course_id>/request_leave', methods=['GET', 'POST'])
@student_required
def student_request_leave(course_id):
    student_internal_id = session['user_id']
    db = get_db()

    # --- Security and Data Fetching ---
    enrollment_query = db.collection('enrollments').where(filter=firestore.And([
        firestore.FieldFilter('student_id', '==', student_internal_id),
        firestore.FieldFilter('course_id', '==', course_id),
        firestore.FieldFilter('status', '==', 'approved')
    ])).limit(1).stream()
    enrollment_doc = next(enrollment_query, None)

    if not enrollment_doc:
        flash('คุณไม่ได้ลงทะเบียนในรายวิชานี้ หรือยังไม่ได้รับการอนุมัติ', 'danger')
        return redirect(url_for('student_view_my_schedule'))

    enrollment_data = enrollment_doc.to_dict()
    course_doc = db.collection('courses').document(course_id).get()
    course_data = course_doc.to_dict()

    # --- Handle POST Request (Form Submission) ---
    if request.method == 'POST':
        leave_date = request.form.get('leave_date')
        reason = request.form.get('reason', '').strip()
        file = request.files.get('attachment')

        if not leave_date or not reason:
            flash('กรุณากรอกวันที่และเหตุผลการลาให้ครบถ้วน', 'danger')
            return redirect(request.url)

        # Policy Check: Student cannot request more leaves if they already have 3 or more.
        if enrollment_data.get('excused_count', 0) >= 3:
            flash('คุณใช้สิทธิ์ลาในรายวิชานี้ครบ 3 ครั้งแล้ว', 'danger')
            return redirect(request.url)

        attachment_url = None
        if file and file.filename != '':
            if not allowed_file(file.filename):
                flash('ไฟล์ที่แนบต้องเป็นรูปภาพ (png, jpg, jpeg) หรือ PDF เท่านั้น', 'danger')
                return redirect(request.url)
            
            try:
                filename = secure_filename(file.filename)
                unique_filename = f"{uuid.uuid4()}_{filename}"
                
                bucket = storage.bucket()
                blob = bucket.blob(f"leave_attachments/{course_id}/{unique_filename}")
                
                blob.upload_from_file(file, content_type=file.content_type)
                
                attachment_url = blob.generate_signed_url(version="v4", expiration=timedelta(days=365))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาดในการอัปโหลดไฟล์: {e}', 'danger')
                return redirect(request.url)
        try:
            # Check for existing leave request for the same date
            existing_leave_query = db.collection('leave_requests').where(filter=firestore.And([
                firestore.FieldFilter('student_id', '==', student_internal_id),
                firestore.FieldFilter('course_id', '==', course_id),
                firestore.FieldFilter('leave_date', '==', leave_date)
            ])).limit(1).stream()

            if next(existing_leave_query, None):
                flash(f'คุณได้ส่งคำขอลาสำหรับวันที่ {leave_date} ไปแล้ว', 'warning')
                return redirect(request.url)

            # Add leave request
            leave_data = {
                'student_id': student_internal_id,
                'course_id': course_id,
                'leave_date': leave_date,
                'reason': reason,
                'status': 'pending',
                'request_timestamp': firestore.SERVER_TIMESTAMP
            }
            if attachment_url:
                leave_data['attachment_url'] = attachment_url
            db.collection('leave_requests').add(leave_data)

            # Notify teacher
            teacher_id = course_data.get('teacher_id')
            if teacher_id:
                notification_message = f"นักศึกษา '{session.get('name')}' ขอลาในรายวิชา '{course_data.get('course_name')}'"
                db.collection('notifications').add({
                    'teacher_id': teacher_id,
                    'message': notification_message,
                    'link': url_for('teacher_leave_requests'),
                    'timestamp': firestore.SERVER_TIMESTAMP,
                    'read': False
                })
            
            log_activity('student', session.get('name'), 'REQUEST_LEAVE', {'course_id': course_id, 'leave_date': leave_date})
            flash('ส่งคำขอลาสำเร็จ กรุณารอการอนุมัติจากอาจารย์', 'success')
            return redirect(url_for('student_view_my_schedule'))

        except Exception as e:
            flash(f'เกิดข้อผิดพลาดในการส่งคำขอ: {e}', 'danger')

    # --- Handle GET Request (Display Form) ---
    return render_template('student/student_request_leave.html',
                           name=session['name'],
                           course=course_data,
                           course_id=course_id,
                           enrollment=enrollment_data)

def _update_attendance_summary_and_eligibility(db, student_internal_id, course_id):
    """
    Calculates all attendance stats for a student in a course
    and updates their exam eligibility status in the enrollment document.
    - An 'Excused' leave is limited to 3 per course.
    - Total absences (Excused + Absent) exceeding 3 makes the student ineligible for the exam.
    """
    try:
        # 1. Find the student's public ID
        student_doc = db.collection('students').document(student_internal_id).get()
        if not student_doc.exists:
            print(f"Error updating summary: Student with internal ID {student_internal_id} not found.")
            return
        student_public_id = student_doc.to_dict().get('student_id')
        if not student_public_id:
            print(f"Error updating summary: Student {student_internal_id} has no public student_id.")
            return

        # 2. Find the specific enrollment document
        enrollment_query = db.collection('enrollments').where(filter=firestore.And([
            firestore.FieldFilter('student_id', '==', student_internal_id),
            firestore.FieldFilter('course_id', '==', course_id)
        ])).limit(1).stream()
        enrollment_doc = next(enrollment_query, None)
        if not enrollment_doc:
            print(f"Error updating summary: Enrollment not found for student {student_internal_id} in course {course_id}.")
            return
        enrollment_ref = enrollment_doc.reference

        # 3. Query all relevant attendance records for this student and course
        attendance_query = db.collection('attendance').where(filter=firestore.And([
            firestore.FieldFilter('student_id', '==', student_public_id),
            firestore.FieldFilter('course_id', '==', course_id)
        ])).stream()

        # Initialize counts for all statuses
        stats = {
            'present_count': 0,
            'late_count': 0,
            'absent_count': 0,
            'excused_count': 0
        }

        for record in attendance_query:
            status = record.to_dict().get('status')
            if status == 'Present':
                stats['present_count'] += 1
            elif status == 'Late':
                stats['late_count'] += 1
            elif status == 'Absent':
                stats['absent_count'] += 1
            elif status == 'Excused':
                stats['excused_count'] += 1
        
        # 4. Determine exam eligibility
        total_absences = stats['absent_count'] + stats['excused_count']
        is_eligible = total_absences <= 3

        # 5. Update the enrollment document
        update_data = {
            **stats, # Unpack the stats dictionary
            'exam_eligible': is_eligible
        }
        enrollment_ref.update(update_data)
        
        print(f"Updated attendance for student {student_public_id} in course {course_id}: "
              f"Present: {stats['present_count']}, Late: {stats['late_count']}, "
              f"Absent: {stats['absent_count']}, Excused: {stats['excused_count']}, "
              f"Eligible: {is_eligible}")

    except Exception as e:
        print(f"!!! CRITICAL: Failed to update attendance summary for student {student_internal_id} in course {course_id}. Error: {e}")

# --- Teacher Routes ---
@app.route('/teacher_dashboard')
@teacher_required
def teacher_dashboard():
    teacher_id = session['user_id']
    db = get_db()
    try:
        # 1. Get all courses for this teacher
        courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
        teacher_courses = list(courses_query)
        teacher_course_ids = [c.id for c in teacher_courses]
        
        total_courses = len(teacher_course_ids)
        total_students = 0
        pending_requests = 0
        
        if teacher_course_ids:
            # 2. Get total unique students across all approved enrollments
            enrollments_query = db.collection('enrollments').where(
                filter=firestore.And([
                    firestore.FieldFilter('course_id', 'in', teacher_course_ids),
                    firestore.FieldFilter('status', '==', 'approved')
                ])
            ).stream()
            unique_student_ids = {e.to_dict()['student_id'] for e in enrollments_query}
            total_students = len(unique_student_ids)

            # 3. Get pending requests for this teacher's courses
            pending_query = db.collection('enrollments').where(filter=firestore.And([firestore.FieldFilter('course_id', 'in', teacher_course_ids), firestore.FieldFilter('status', '==', 'pending')])).stream()
            pending_requests = len(list(pending_query))

        stats = {
            'total_courses': total_courses,
            'total_students': total_students,
            'pending_requests': pending_requests
        }
        return render_template('teacher/dashboard_teacher.html', name=session['name'], stats=stats)
    except Exception as e:
        print(f"Error fetching teacher dashboard data: {e}")
        flash('เกิดข้อผิดพลาดในการดึงข้อมูลแดชบอร์ด', 'danger')
        # Provide a default structure to prevent template errors
        empty_stats = {
            'total_courses': 0,
            'total_students': 0,
            'pending_requests': 0,
            'chart_data': {
                'labels': ['Present', 'Late', 'Absent', 'Excused'],
                'data': [0, 0, 0, 0]
            }
        }
        return render_template('teacher/dashboard_teacher.html', name=session['name'], stats=empty_stats)

@app.route('/teacher/edit_profile', methods=['GET', 'POST'])
@teacher_required
def teacher_edit_profile():
    teacher_id = session['user_id']
    db = get_db()
    teacher_ref = db.collection('teachers').document(teacher_id)
    teacher_doc = teacher_ref.get()

    if not teacher_doc.exists:
        flash('ไม่พบข้อมูลผู้ใช้', 'danger')
        return redirect(url_for('teacher_dashboard'))
    teacher = teacher_doc.to_dict()

    if request.method == 'POST':
        name = request.form['name'].strip()
        current_password = request.form['current_password'].strip()
        new_password = request.form['new_password'].strip()
        confirm_new_password = request.form['confirm_new_password'].strip()

        if not check_password_hash(teacher['password'], current_password):
            flash('รหัสผ่านปัจจุบันไม่ถูกต้อง', 'danger')
            return render_template('teacher/teacher_edit_profile.html', teacher=teacher, name=session['name'])

        if new_password:
            if new_password != confirm_new_password:
                flash('รหัสผ่านใหม่ไม่ตรงกัน', 'danger')
                return render_template('teacher/teacher_edit_profile.html', teacher=teacher, name=session['name'])
            hashed_new_password = generate_password_hash(new_password)
        else:
            hashed_new_password = teacher['password']

        try:
            teacher_ref.update({'name': name, 'password': hashed_new_password})
            session['name'] = name
            flash('แก้ไขข้อมูลส่วนตัวสำเร็จแล้ว', 'success')
            return redirect(url_for('teacher_dashboard'))
        except Exception as e:
            flash(f'เกิดข้อผิดพลาดในการบันทึก: {e}', 'danger')

    return render_template('teacher/teacher_edit_profile.html', teacher=teacher, name=session['name'])

@app.route('/teacher/courses/edit/<string:course_id>', methods=['GET', 'POST'])
@teacher_required
def teacher_edit_course(course_id):
    db = get_db()
    course_ref = db.collection('courses').document(course_id)
    course_doc = course_ref.get()

    if not course_doc.exists or course_doc.to_dict().get('teacher_id') != session['user_id']:
        flash('ไม่พบรายวิชาหรือคุณไม่มีสิทธิ์แก้ไข', 'danger')
        return redirect(url_for('teacher_courses'))
    
    course = course_doc.to_dict()
    course['id'] = course_doc.id

    if request.method == 'POST':
        course_code = request.form['course_code'].strip()
        course_name = request.form['course_name'].strip()
        day_of_week = request.form.get('day_of_week') or ""
        start_time = request.form.get('start_time') or ""
        end_time = request.form.get('end_time') or ""
        late_minutes = request.form.get('late_minutes', '30').strip()

        if not all([course_code, course_name]):
            flash('กรุณากรอกข้อมูลให้ครบถ้วน', 'danger')
        else:
            try:
                course_ref.update({
                    'course_code': course_code,
                    'course_name': course_name,
                    'day_of_week': day_of_week,
                    'start_time': start_time,
                    'end_time': end_time,
                    'late_minutes': int(late_minutes) if late_minutes.isdigit() else 30
                })
                log_activity('teacher', session.get('name'), 'EDIT_COURSE', {'course_id': course_id, 'course_name': course_name})
                flash('แก้ไขข้อมูลรายวิชาสำเร็จ', 'success')
                return redirect(url_for('teacher_courses'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return render_template('teacher/teacher_edit_course.html', name=session['name'], course=course)
@app.route('/teacher/courses')
@teacher_required
def teacher_courses():
    teacher_id = session['user_id']
    db = get_db()
    courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    courses = []
    for doc in courses_query:
        course_data = doc.to_dict()
        course_data['id'] = doc.id
        courses.append(course_data)
    return render_template('teacher/teacher_courses.html', name=session['name'], courses=courses)

@app.route('/teacher/add_course', methods=['GET', 'POST'])
@teacher_required
def teacher_add_course():
    teacher_id = session['user_id']
    if request.method == 'POST':
        course_code = request.form['course_code'].strip()
        course_name = request.form['course_name'].strip()
        day_of_week = request.form.get('day_of_week') or ""
        start_time = request.form.get('start_time') or ""
        end_time = request.form.get('end_time') or ""
        late_minutes = request.form.get('late_minutes', '30').strip()
        
        if not all([course_code, course_name]):
            flash('กรุณากรอกรหัสวิชาและชื่อวิชาให้ครบถ้วน', 'danger')
            return render_template('teacher/teacher_add_course.html', name=session['name'])

        db = get_db()
        try:
            existing_course = db.collection('courses').where(
                filter=firestore.FieldFilter('course_code', '==', course_code)
            ).limit(1).stream()
            if len(list(existing_course)) > 0:
                flash("รหัสวิชานี้ถูกใช้งานแล้ว", 'danger')
            else:
                db.collection('courses').add({
                    'course_code': course_code,
                    'course_name': course_name,
                    'teacher_id': teacher_id,
                    'day_of_week': day_of_week,
                    'start_time': start_time,
                    'end_time': end_time,
                    'late_minutes': int(late_minutes) if late_minutes.isdigit() else 30
                })
                log_activity('teacher', session.get('name'), 'ADD_COURSE', {'course_code': course_code, 'course_name': course_name})
                flash('เพิ่มวิชาเรียนสำเร็จแล้ว', 'success')
                return redirect(url_for('teacher_courses'))
        except Exception as e:
            flash(f"เกิดข้อผิดพลาด: {e}", 'danger')
    return render_template('teacher/teacher_add_course.html', name=session['name'])

@app.route('/teacher/delete_course/<string:course_id>', methods=['POST'])
@teacher_required
def teacher_delete_course(course_id):
    teacher_id = session['user_id']
    db = get_db()
    course_ref = db.collection('courses').document(course_id)
    course_doc = course_ref.get()

    if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
        flash('ไม่พบวิชาหรือคุณไม่มีสิทธิ์ลบวิชานี้', 'danger')
        return redirect(url_for('teacher_courses'))

    try:
        # Start a batch for atomic operations
        batch = db.batch()

        # Delete related enrollments
        enrollments_query = db.collection('enrollments').where(filter=firestore.FieldFilter('course_id', '==', course_id)).stream()
        for doc in enrollments_query:
            batch.delete(doc.reference)

        # Delete related attendance records
        attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('course_id', '==', course_id)).stream()
        for doc in attendance_query:
            batch.delete(doc.reference)

        batch.delete(course_ref)
        batch.commit()
        log_activity('teacher', session.get('name'), 'DELETE_COURSE', {'course_id': course_id, 'course_name': course_doc.to_dict().get('course_name')})
        flash('ลบรายวิชาและข้อมูลที่เกี่ยวข้องทั้งหมดสำเร็จแล้ว', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการลบรายวิชา: {e}', 'danger')
    return redirect(url_for('teacher_courses'))

@app.route('/teacher/enrollment_requests')
@teacher_required
def teacher_enrollment_requests():
    teacher_id = session['user_id']
    db = get_db()
    
    teacher_courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    teacher_course_ids = [doc.id for doc in teacher_courses_query]

    # --- Performance Optimization: Fetch all related data in bulk ---
    pending_requests = []
    if teacher_course_ids:
        enrollments_query = db.collection('enrollments').where(filter=firestore.And([firestore.FieldFilter('course_id', 'in', teacher_course_ids), firestore.FieldFilter('status', '==', 'pending')])).stream()
        enrollment_docs = list(enrollments_query)

        if enrollment_docs:
            # --- Performance Optimization: Fetch all related students and courses in bulk ---
            student_ids = {doc.to_dict()['student_id'] for doc in enrollment_docs}
            course_ids_from_reqs = {doc.to_dict()['course_id'] for doc in enrollment_docs}

            student_refs = [db.collection('students').document(sid) for sid in student_ids]
            students_ref = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()
            students_map = {doc.id: doc.to_dict() for doc in students_ref}

            course_refs = [db.collection('courses').document(cid) for cid in course_ids_from_reqs]
            courses_ref = db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()
            courses_map = {doc.id: doc.to_dict() for doc in courses_ref}
            # --- End Optimization ---

            for enrollment_doc in enrollment_docs:
                enrollment_data = enrollment_doc.to_dict()
                student_data = students_map.get(enrollment_data['student_id'])
                course_data = courses_map.get(enrollment_data['course_id'])

                if student_data and course_data:
                    pending_requests.append({
                        'enrollment_id': enrollment_doc.id,
                        'student_id': student_data.get('student_id'),
                        'student_name': student_data.get('name'),
                        'course_code': course_data.get('course_code'),
                        'course_name': course_data.get('course_name')
                    })

    return render_template('teacher/teacher_enrollment_requests.html',
                           name=session['name'],
                           requests=pending_requests)

@app.route('/teacher/manage_enrollment', methods=['POST'])
@teacher_required
def teacher_manage_enrollment():
    teacher_id = session['user_id']
    enrollment_id = request.form.get('enrollment_id')
    action = request.form.get('action')

    if not enrollment_id or action not in ['approve', 'reject']:
        flash('คำขอไม่ถูกต้อง', 'danger')
        return redirect(url_for('teacher_enrollment_requests'))

    db = get_db()
    try:
        enrollment_ref = db.collection('enrollments').document(enrollment_id)
        enrollment_doc = enrollment_ref.get()

        if not enrollment_doc.exists:
            flash('ไม่พบคำขอ', 'danger')
            return redirect(url_for('teacher_enrollment_requests'))
        
        enrollment_data = enrollment_doc.to_dict()
        course_id = enrollment_data.get('course_id')
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
            flash('คุณไม่มีสิทธิ์ดำเนินการกับคำขอนี้', 'danger')
            return redirect(url_for('teacher_enrollment_requests'))

        new_status = 'approved' if action == 'approve' else 'rejected'
        enrollment_ref.update({'status': new_status})
        log_activity('teacher', session.get('name'), f'MANAGE_ENROLLMENT_{action.upper()}', {'enrollment_id': enrollment_id})
        flash(f'ดำเนินการ{"อนุมัติ" if action == "approve" else "ปฏิเสธ"}คำขอเรียบร้อยแล้ว', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return redirect(url_for('teacher_enrollment_requests'))

@app.route('/teacher/edit_student/<string:student_internal_id>', methods=['GET', 'POST'])
@teacher_required
def teacher_edit_student_profile(student_internal_id):
    """Handle teacher editing student profile."""
    teacher_id = session['user_id']
    db = get_db()
    
    # Get student document
    student_doc = db.collection('students').document(student_internal_id).get()
    if not student_doc.exists:
        flash('ไม่พบข้อมูลนักศึกษา', 'danger')
        return redirect(url_for('teacher_my_students'))

    student = student_doc.to_dict()
    student['id'] = student_doc.id

    # Verify student is enrolled in teacher's course
    courses_query = db.collection('courses').where(
        filter=firestore.FieldFilter('teacher_id', '==', teacher_id)
    ).stream()
    teacher_course_ids = [doc.id for doc in courses_query]
    
    if not teacher_course_ids:
        flash('คุณไม่มีรายวิชาที่สอน', 'danger')
        return redirect(url_for('teacher_my_students'))

    enrollments_query = db.collection('enrollments').where(
        filter=firestore.And([
            firestore.FieldFilter('student_id', '==', student_internal_id),
            firestore.FieldFilter('course_id', 'in', teacher_course_ids),
            firestore.FieldFilter('status', '==', 'approved')
        ])
    ).stream()

    if not any(enrollments_query):
        flash('นักศึกษาไม่ได้ลงทะเบียนในรายวิชาของคุณ', 'danger')
        return redirect(url_for('teacher_my_students'))

    if request.method == 'POST':
        name = request.form['name'].strip()
        
        try:
            student_ref = db.collection('students').document(student_internal_id)
            student_ref.update({
                'name': name
            })
            flash('อัปเดตข้อมูลนักศึกษาสำเร็จ', 'success')
            return redirect(url_for('teacher_my_students'))
        except Exception as e:
            flash(f'เกิดข้อผิดพลาดในการอัปเดตข้อมูล: {e}', 'danger')
    
    return render_template(
        'teacher/teacher_edit_student.html',
        name=session['name'],
        student=student
    )

@app.route('/teacher/courses/<string:course_id>/attendance')
@teacher_required
def teacher_view_attendance(course_id):
    teacher_id = session['user_id']
    db = get_db()
    
    course_ref = db.collection('courses').document(course_id)
    course_doc = course_ref.get()

    if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
        flash('ไม่พบวิชาหรือคุณไม่มีสิทธิ์เข้าถึงวิชานี้', 'danger')
        return redirect(url_for('teacher_courses'))

    try:
        course = course_doc.to_dict()
        course['id'] = course_doc.id
        # Allow selecting a date from query params, default to today
        selected_date = request.args.get('date', datetime.now().strftime('%Y-%m-%d'))

        # Query attendance for the selected date
        attendance_query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('attendance_date', '==', selected_date)])).stream()
        attendance_map = {record.to_dict()['student_id']: record.to_dict()['status'] for record in attendance_query}

        approved_enrollments_query = db.collection('enrollments').where(filter=firestore.And([firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('status', '==', 'approved')])).stream()
        enrollment_docs = list(approved_enrollments_query)
        students_with_attendance = []

        if enrollment_docs:
            # --- Performance Optimization: Fetch all enrolled students in one go ---
            student_ids = [e.to_dict().get('student_id') for e in enrollment_docs]
            student_refs = [db.collection('students').document(sid) for sid in student_ids]
            students_ref = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()
            students_map = {doc.id: doc.to_dict() for doc in students_ref}
            # --- End Optimization ---

            for student_internal_id, student_data in students_map.items():
                # The public-facing student ID (e.g., "65012345") is used as the key in the attendance map
                public_student_id = student_data.get('student_id')
                if not public_student_id:
                    continue

                status_for_date = attendance_map.get(public_student_id, 'Pending') # 'Pending' means no record exists
                students_with_attendance.append({
                    'student_internal_id': student_internal_id,
                    'student_id': public_student_id,
                    'name': student_data.get('name'),
                    'status_for_date': status_for_date
                })

        students_with_attendance.sort(key=lambda x: x.get('student_id'))

        now_time = datetime.now().strftime('%H:%M')
        return render_template('teacher/teacher_attendance_view.html',
                               name=session['name'],
                               course=course,
                               students_with_attendance=students_with_attendance,
                               selected_date=selected_date,
                               now_time=now_time)
    except Exception as e:
        flash(f"เกิดข้อผิดพลาดในการดึงข้อมูล: {e}", 'danger')
        return redirect(url_for('teacher_courses'))

@app.route('/teacher/courses/<string:course_id>/attendance/save', methods=['POST'])
@teacher_required
def teacher_save_attendance(course_id):
    teacher_id = session['user_id']
    date = request.form.get('date')
    attendance_time = request.form.get('attendance_time') or datetime.now().strftime('%H:%M:%S')

    if not date:
        flash('ไม่พบวันที่ที่ต้องการบันทึก', 'danger')
        return redirect(url_for('teacher_courses'))

    db = get_db()
    
    course_doc = db.collection('courses').document(course_id).get()
    if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
        flash('คุณไม่มีสิทธิ์สำหรับรายวิชานี้', 'danger')
        return redirect(url_for('teacher_courses'))

    try:
        batch = db.batch()
        student_internal_ids = request.form.getlist('student_internal_id')
        
        if not student_internal_ids:
             flash('ไม่มีข้อมูลนักศึกษาที่จะบันทึก', 'warning')
             return redirect(url_for('teacher_view_attendance', course_id=course_id, date=date))

        student_refs = [db.collection('students').document(sid) for sid in student_internal_ids]
        student_docs = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()
        student_id_map = {doc.id: doc.to_dict().get('student_id') for doc in student_docs}

        updated_students = []

        for student_internal_id in student_internal_ids:
            new_status = request.form.get(f'status_{student_internal_id}')
            if not new_status: continue
            
            updated_students.append(student_internal_id)
            student_public_id = student_id_map.get(student_internal_id)
            if not student_public_id: continue

            attendance_query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', student_public_id), firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('attendance_date', '==', date)])).limit(1).stream()
            existing_record_doc = next(attendance_query, None)
            
            if existing_record_doc:
                if existing_record_doc.to_dict().get('status') != new_status:
                    batch.update(existing_record_doc.reference, {'status': new_status, 'attendance_time': attendance_time})
            else:
                new_record_ref = db.collection('attendance').document()
                batch.set(new_record_ref, {'student_id': student_public_id, 'course_id': course_id, 'attendance_date': date, 'attendance_time': attendance_time, 'status': new_status})
        
        batch.commit()

        for student_internal_id in updated_students:
             _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)

        flash('บันทึกข้อมูลการเข้าเรียนเรียบร้อยแล้ว', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการบันทึกข้อมูล: {e}', 'danger')

    return redirect(url_for('teacher_view_attendance', course_id=course_id, date=date))
@app.route('/api/teacher/mark_absentees', methods=['POST'])
@teacher_required
def api_teacher_mark_absentees():
    teacher_id = session['user_id']
    data = request.get_json()
    course_id = data.get('course_id')
    date = data.get('date')

    if not all([course_id, date]):
        return jsonify({'success': False, 'message': 'ข้อมูลไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        # 1. Security: Verify teacher owns the course
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
            return jsonify({'success': False, 'message': 'คุณไม่มีสิทธิ์สำหรับรายวิชานี้'}), 403

        # 2. Get all students with an attendance record for this class on this date
        attendance_query = db.collection('attendance').where(filter=firestore.And([
            firestore.FieldFilter('course_id', '==', course_id),
            firestore.FieldFilter('attendance_date', '==', date)
        ])).stream()
        checked_in_students_public_ids = {record.to_dict()['student_id'] for record in attendance_query}

        # 3. Get all approved enrolled students for this course
        enrollments_query = db.collection('enrollments').where(filter=firestore.And([
            firestore.FieldFilter('course_id', '==', course_id),
            firestore.FieldFilter('status', '==', 'approved')
        ])).stream()
        
        enrolled_student_internal_ids = [e.to_dict()['student_id'] for e in enrollments_query]
        students_map = {doc.id: doc.to_dict() for doc in db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', [db.collection('students').document(sid) for sid in enrolled_student_internal_ids])).stream()}

        absent_count = 0
        for internal_id, student_data in students_map.items():
            public_id = student_data.get('student_id')
            if public_id and public_id not in checked_in_students_public_ids:
                db.collection('attendance').add({'student_id': public_id, 'course_id': course_id, 'attendance_date': date, 'attendance_time': datetime.now().strftime('%H:%M:%S'), 'status': 'Absent'})
                _update_attendance_summary_and_eligibility(db, internal_id, course_id)
                absent_count += 1
        
        log_activity('teacher', session.get('name'), 'MARK_ABSENTEES', {'course_id': course_id, 'date': date, 'count': absent_count})
        return jsonify({'success': True, 'message': f'บันทึกนักศึกษาที่ขาดเรียนจำนวน {absent_count} คนเรียบร้อยแล้ว'}), 200
    except Exception as e:
        print(f"Error marking absentees: {e}")
        return jsonify({'success': False, 'message': f'เกิดข้อผิดพลาด: {str(e)}'}), 500
@app.route('/api/teacher/manual_attendance_update', methods=['POST'])
@teacher_required
def api_teacher_manual_attendance_update():
    teacher_id = session['user_id']
    data = request.get_json()
    student_id = data.get('student_id')
    course_id = data.get('course_id')
    date = data.get('date')
    status = data.get('status')

    if not all([student_id, course_id, date, status]):
        return jsonify({'success': False, 'message': 'ข้อมูลไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
            return jsonify({'success': False, 'message': 'คุณไม่มีสิทธิ์แก้ไขข้อมูลวิชานี้'}), 403

        attendance_query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', student_id), firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('attendance_date', '==', date)])).limit(1).stream()
        
        existing_record_doc = next(attendance_query, None)
        current_time = datetime.now().strftime('%H:%M:%S')

        if existing_record_doc:
            record_ref = existing_record_doc.reference
            record_ref.update({
                'status': status,
                'attendance_time': current_time
            })
            message = 'อัปเดตสถานะการเข้าเรียนสำเร็จแล้ว'
        else:
            db.collection('attendance').add({
                'student_id': student_id,
                'course_id': course_id,
                'attendance_date': date,
                'attendance_time': current_time,
                'status': status
            })
            message = 'บันทึกสถานะการเข้าเรียนสำเร็จแล้ว'
        
        log_activity('teacher', session.get('name'), 'MANUAL_ATTENDANCE', {'student_id': student_id, 'course_id': course_id, 'status': status})
        
        # After updating, trigger the summary calculation
        student_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
        student_doc = next(student_query, None)
        if student_doc:
            student_internal_id = student_doc.id
            _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)
        else:
            print(f"Warning: Could not find internal ID for student {student_id} to update summary.")

        # Send LINE Notification if status is Present or Late
        if status in ['Present', 'Late']:
            student_doc_for_notif = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
            student_data = next(student_doc_for_notif, None)
            if student_data:
                line_user_id = student_data.to_dict().get('parent_line_user_id')
                if line_user_id:
                    course_doc = db.collection('courses').document(course_id).get()
                    course_name = course_doc.to_dict().get('course_name', 'N/A')
                    notif_message = f"\n✅ เข้าเรียนแล้ว\nนักศึกษา: {student_data.to_dict().get('name')}\nรายวิชา: {course_name}\nสถานะ: {status}"
                    send_line_notification(line_user_id, notif_message)
        return jsonify({'success': True, 'message': message})
    except Exception as e:
        print(f"Error inserting attendance: {e}")
        return jsonify({'success': False, 'message': f'เกิดข้อผิดพลาดในการบันทึก: {str(e)}'}), 500

@app.route('/teacher/live_checkin_select_course')
@teacher_required
def teacher_live_checkin_select_course():
    """Renders the course selection page for live check-in."""
    teacher_id = session.get('user_id')
    
    if not teacher_id:
        flash('กรุณาเข้าสู่ระบบก่อนใช้งาน', 'warning')
        return redirect(url_for('login'))
    
    db = get_db()
    try:
        # Get all courses taught by this teacher
        courses_query = db.collection('courses').where(
            filter=firestore.FieldFilter('teacher_id', '==', teacher_id)
        ).stream()
        
        courses = []
        for doc in courses_query:
            course_data = doc.to_dict()
            course_data['id'] = doc.id
            courses.append(course_data)
        
        print(f"Found {len(courses)} courses for teacher {teacher_id}")  # Debug log
        
        return render_template(
            'teacher/teacher_live_checkin_select_course.html',
            name=session.get('name', 'อาจารย์'),
            courses=courses
        )
    except Exception as e:
        print(f"Error in live_checkin_select_course: {e}")  # Debug log
        flash(f'เกิดข้อผิดพลาดในการดึงข้อมูลรายวิชา: {e}', 'danger')
        return redirect(url_for('teacher_dashboard'))

@app.route('/mark_attendance', methods=['POST'])
@teacher_required
def mark_attendance():
    """
    API endpoint for the teacher's live check-in camera to mark attendance.
    This endpoint receives a student ID pre-identified by the client-side face-api.js
    and verifies it before recording.
    """
    teacher_id = session['user_id']
    data = request.get_json()
    course_id = data.get('course_id')
    # The client sends the public student_id (e.g., '65012345')
    client_identified_student_id = data.get('student_id') 

    if not all([course_id, client_identified_student_id]):
        return jsonify({'success': False, 'message': 'ข้อมูลไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        # 1. Verify the teacher owns the course
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
            return jsonify({'success': False, 'message': 'คุณไม่มีสิทธิ์สำหรับรายวิชานี้'}), 403

        # 2. Verify the student is enrolled and approved in this course
        student_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', client_identified_student_id)).limit(1).stream()
        student_doc = next(student_query, None)
        if not student_doc:
            return jsonify({'success': False, 'message': f'ไม่พบนักศึกษา {client_identified_student_id}'}), 404
        
        # 3. Check if already checked in for today
        today_str = datetime.now().strftime('%Y-%m-%d')
        attendance_query = db.collection('attendance').where(filter=firestore.And([
            firestore.FieldFilter('student_id', '==', client_identified_student_id),
            firestore.FieldFilter('course_id', '==', course_id),
            firestore.FieldFilter('attendance_date', '==', today_str)
        ])).limit(1).stream()

        if next(attendance_query, None):
            return jsonify({
                'status': 'already_checked_in', 
                'message': f'นักศึกษา {client_identified_student_id} ได้เช็คชื่อไปแล้ว',
                'student_id': client_identified_student_id
            }), 409 # 409 Conflict

        # 4. Record the attendance
        current_time = datetime.now().strftime('%H:%M:%S')
        db.collection('attendance').add({'student_id': client_identified_student_id, 'course_id': course_id, 'attendance_date': today_str, 'attendance_time': current_time, 'status': 'Present'})
        log_activity('teacher', session.get('name'), 'LIVE_CHECK_IN', {'student_id': client_identified_student_id, 'course_id': course_id})
        return jsonify({'status': 'success', 'message': f'เช็คชื่อ {client_identified_student_id} สำเร็จ', 'student_id': client_identified_student_id}), 200
    except Exception as e:
        print(f"Error in /mark_attendance: {e}")
        return jsonify({'success': False, 'message': f'เกิดข้อผิดพลาดในเซิร์ฟเวอร์: {str(e)}'}), 500

@app.route('/teacher/live_checkin_camera/<string:course_id>')
@teacher_required
def teacher_live_checkin_camera(course_id):
    """Handles live check-in camera view for a specific course."""
    teacher_id = session['user_id']
    db = get_db()
    
    try:
        # Get course document using string ID
        course_ref = db.collection('courses').document(course_id)
        course_doc = course_ref.get()

        if not course_doc.exists:
            flash('ไม่พบรายวิชา', 'danger')
            return redirect(url_for('teacher_live_checkin_select_course'))

        course = course_doc.to_dict()
        course['id'] = course_doc.id  # เก็บ ID เป็น string

        # Verify course belongs to teacher
        if course.get('teacher_id') != teacher_id:
            flash('คุณไม่มีสิทธิ์เข้าถึงรายวิชานี้', 'danger')
            return redirect(url_for('teacher_live_checkin_select_course'))

        # --- Data Fetching for Roster and Face Matching ---
        enrollments_query = db.collection('enrollments').where(
            filter=firestore.And([
                firestore.FieldFilter('course_id', '==', course_id),
                firestore.FieldFilter('status', '==', 'approved')
            ])
        ).stream()
        enrolled_student_internal_ids = [e.to_dict()['student_id'] for e in enrollments_query]
        
        all_enrolled_students_for_roster = []

        if enrolled_student_internal_ids:
            # --- Performance & Scalability Improvement ---
            # Firestore 'in' queries are limited to 30 items. We must "chunk" the
            # list of student IDs to handle courses with more than 30 students.
            all_student_docs = []
            for i in range(0, len(enrolled_student_internal_ids), 30):
                chunk_ids = enrolled_student_internal_ids[i:i+30]
                if not chunk_ids:
                    continue
                
                # Create DocumentReference objects for the chunk
                student_refs_chunk = [db.collection('students').document(sid) for sid in chunk_ids]
                
                # Query for the chunk of students
                students_chunk_query = db.collection('students').where(
                    filter=firestore.FieldFilter('__name__', 'in', student_refs_chunk)
                ).stream()
                all_student_docs.extend(list(students_chunk_query))

            for student_doc in all_student_docs:
                student_data = student_doc.to_dict()
                
                # Data for the roster on the side
                all_enrolled_students_for_roster.append({
                    'student_id': student_data.get('student_id'),
                    'name': student_data.get('name'),
                })

        # Sort roster for consistent display
        all_enrolled_students_for_roster.sort(key=lambda x: x.get('student_id', ''))

        return render_template(
            'teacher/teacher_live_checkin_camera.html',
            name=session['name'],
            course=course,
            all_enrolled_students=all_enrolled_students_for_roster, # For roster display
            firebase_config=firebase_web_config
        )
    except Exception as e:
        print(f"Error in teacher_live_checkin_camera: {e}")  # Debug log
        flash(f'เกิดข้อผิดพลาดในการดึงข้อมูล: {e}', 'danger')
        return redirect(url_for('teacher_live_checkin_select_course'))

def _identify_student_from_image(image_base64, course_id, db):
    """
    Identifies a student from a base64 encoded image.
    This function contains the core, CPU-intensive logic.
    """
    # 1. Decode the image
    try:
        if ',' in image_base64:
            _header, encoded = image_base64.split(",", 1)
        else:
            encoded = image_base64
        image_data = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(image_data))
        unknown_image = np.array(image.convert('RGB'))
    except Exception as e:
        print(f"Error decoding or processing image: {e}")
        return None

    # 2. Find face encodings in the unknown image
    unknown_encodings = face_recognition.face_encodings(unknown_image)
    if not unknown_encodings:
        return None

    # 3. Fetch known face descriptors from Firestore for the specific course
    enrollments_query = db.collection('enrollments').where(filter=firestore.And([
        firestore.FieldFilter('course_id', '==', course_id),
        firestore.FieldFilter('status', '==', 'approved')
    ])).stream()
    enrolled_student_internal_ids = [e.to_dict()['student_id'] for e in enrollments_query]

    if not enrolled_student_internal_ids:
        return None

    known_face_encodings = []
    known_student_ids = []
    
    # Chunking to handle more than 30 students
    for i in range(0, len(enrolled_student_internal_ids), 30):
        chunk_ids = enrolled_student_internal_ids[i:i+30]
        student_refs = [db.collection('students').document(sid) for sid in chunk_ids]
        students_query = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()
        
        for student_doc in students_query:
            student_data = student_doc.to_dict()
            # Use the new 'face_descriptors' array of maps model
            if student_data.get('face_descriptors') and student_data.get('student_id'):
                # Iterate through the list of descriptor maps
                for descriptor_map in student_data['face_descriptors']:
                    descriptor = descriptor_map.get('descriptor')
                    if descriptor:
                        known_face_encodings.append(np.array(descriptor))
                        # Add the same student ID for each of their descriptors
                        known_student_ids.append(student_data['student_id'])

    if not known_face_encodings:
        return None

    # 4. Compare faces
    identified_ids = set()
    for unknown_encoding in unknown_encodings:
        matches = face_recognition.compare_faces(known_face_encodings, unknown_encoding, tolerance=0.5)
        for i, match in enumerate(matches):
            if match:
                identified_ids.add(known_student_ids[i])
    
    if not identified_ids:
        return []
        
    return list(identified_ids)

@app.route('/teacher/students_list')
@teacher_required
def teacher_students_list():
    db = get_db()
    students = get_all_students()
    
    return render_template('teacher/teacher_students_list.html', name=session['name'], students=students)

def get_teacher_students(teacher_id):
    """Fetches all unique students enrolled in any of a teacher's courses."""
    db = get_db()
    try:
        # 1. Get all courses taught by this teacher
        courses_query = db.collection('courses').where(
            filter=firestore.FieldFilter('teacher_id', '==', teacher_id)
        ).stream()
        course_ids = [doc.id for doc in courses_query]
        
        if not course_ids:
            return []

        # 2. Get all enrollments for these courses
        student_ids = set()
        for course_id in course_ids:
            enrollments_query = db.collection('enrollments').where(
                filter=firestore.And([
                    firestore.FieldFilter('course_id', '==', course_id),
                    firestore.FieldFilter('status', '==', 'approved')
                ])
            ).stream()
            
            for enrollment in enrollments_query:
                student_ids.add(enrollment.to_dict()['student_id'])

        # 3. Get student details
        students = []
        for student_id in student_ids:
            student_doc = db.collection('students').document(student_id).get()
            if student_doc.exists:
                student_data = student_doc.to_dict()
                student_data['id'] = student_doc.id
                students.append(student_data)
                
        return students
        
    except Exception as e:
        print(f"Error in get_teacher_students: {e}")
        return []

@app.route('/teacher/my_students')
@teacher_required
def teacher_my_students():
    teacher_id = session['user_id']
    students = get_teacher_students(teacher_id)
    return render_template('teacher/teacher_my_students.html', name=session['name'], students=students)

@app.route('/teacher/student_details/<string:student_internal_id>')
@teacher_required
def teacher_view_student_details(student_internal_id):
    teacher_id = session['user_id']
    db = get_db()

    # 1. Fetch student data
    student_doc = db.collection('students').document(student_internal_id).get()
    if not student_doc.exists:
        flash('ไม่พบข้อมูลนักศึกษา', 'danger')
        return redirect(url_for('teacher_my_students'))
    
    student = student_doc.to_dict()
    student['id'] = student_doc.id

    # 2. Security Check: Verify this student is in at least one of the teacher's courses
    teacher_courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    teacher_course_ids = [doc.id for doc in teacher_courses_query]

    if not teacher_course_ids:
        flash('คุณยังไม่มีรายวิชาที่สอน', 'danger')
        return redirect(url_for('teacher_my_students'))

    enrollment_query = db.collection('enrollments').where(filter=firestore.And([
        firestore.FieldFilter('student_id', '==', student_internal_id),
        firestore.FieldFilter('course_id', 'in', teacher_course_ids)
    ])).stream()
    
    student_enrollments = list(enrollment_query)
    if not student_enrollments:
        flash('คุณไม่มีสิทธิ์ดูข้อมูลของนักศึกษาคนนี้', 'danger')
        return redirect(url_for('teacher_my_students'))

    # 3. Fetch details of the courses the student is enrolled in (that this teacher teaches)
    enrolled_course_ids = [e.to_dict()['course_id'] for e in student_enrollments]
    enrollments_map = {e.to_dict()['course_id']: e.to_dict() for e in student_enrollments}

    courses_with_stats = []
    if enrolled_course_ids:
        course_refs = [db.collection('courses').document(cid) for cid in enrolled_course_ids]
        courses_docs = db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()
        for doc in courses_docs:
            course_data = doc.to_dict()
            enrollment_data = enrollments_map.get(doc.id, {})
            course_data.update({
                'absent_count': enrollment_data.get('absent_count', 0),
                'excused_count': enrollment_data.get('excused_count', 0),
                'exam_eligible': enrollment_data.get('exam_eligible', True)
            })
            courses_with_stats.append(course_data)

    return render_template('teacher/teacher_student_details.html', 
                           name=session['name'], 
                           student=student,
                           enrolled_courses=courses_with_stats)

@app.route('/teacher/leave_requests')
@teacher_required
def teacher_leave_requests():
    teacher_id = session['user_id']
    db = get_db()

    # Get all courses for this teacher
    teacher_courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    teacher_course_ids = [doc.id for doc in teacher_courses_query]

    pending_requests = []
    if teacher_course_ids:
        # --- MODIFICATION: Avoid composite index by querying per course ---
        # Instead of one large 'in' query, we perform multiple '==' queries.
        # This is often more flexible and avoids needing complex indexes.
        leave_request_docs = []
        for course_id in teacher_course_ids:
            leave_requests_query = db.collection('leave_requests').where(filter=firestore.And([
                firestore.FieldFilter('course_id', '==', course_id),
                firestore.FieldFilter('status', '==', 'pending')
            ])).stream()
            leave_request_docs.extend(list(leave_requests_query))
        
        # Sort the combined results in Python by timestamp
        leave_request_docs.sort(
            key=lambda doc: doc.to_dict().get('request_timestamp', datetime.min), 
            reverse=True
        )
        
        # --- Performance Optimization: Fetch all related data in bulk ---
        if leave_request_docs:
            student_ids = {doc.to_dict()['student_id'] for doc in leave_request_docs}
            course_ids = {doc.to_dict()['course_id'] for doc in leave_request_docs}

            student_refs = [db.collection('students').document(sid) for sid in student_ids]
            students_map = {doc.id: doc.to_dict() for doc in db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()}

            course_refs = [db.collection('courses').document(cid) for cid in course_ids]
            courses_map = {doc.id: doc.to_dict() for doc in db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()}

            for doc in leave_request_docs:
                req_data = doc.to_dict()
                student_data = students_map.get(req_data['student_id'])
                course_data = courses_map.get(req_data['course_id'])
                if student_data and course_data:
                    pending_requests.append({
                        'id': doc.id,
                        'student_name': student_data.get('name'),
                        'course_name': course_data.get('course_name'),
                        'leave_date': req_data.get('leave_date'),
                        'reason': req_data.get('reason')
                    })

    return render_template('teacher/teacher_leave_requests.html', name=session['name'], requests=pending_requests)

@app.route('/teacher/manage_leave_request', methods=['POST'])
@teacher_required
def teacher_manage_leave_request():
    teacher_id = session['user_id']
    request_id = request.form.get('request_id')
    action = request.form.get('action')

    if not request_id or action not in ['approve', 'reject']:
        flash('คำขอไม่ถูกต้อง', 'danger')
        return redirect(url_for('teacher_leave_requests'))

    db = get_db()
    leave_request_ref = db.collection('leave_requests').document(request_id)
    
    try:
        leave_request_doc = leave_request_ref.get()
        if not leave_request_doc.exists:
            flash('ไม่พบคำขอลา', 'danger')
            return redirect(url_for('teacher_leave_requests'))

        req_data = leave_request_doc.to_dict()
        course_id = req_data['course_id']
        student_internal_id = req_data['student_id']

        # Security check
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
            flash('คุณไม่มีสิทธิ์จัดการคำขอนี้', 'danger')
            return redirect(url_for('teacher_leave_requests'))

        if action == 'approve':
            # Create an 'Excused' attendance record
            student_doc = db.collection('students').document(student_internal_id).get()
            student_public_id = student_doc.to_dict().get('student_id')
            
            db.collection('attendance').add({
                'student_id': student_public_id,
                'course_id': course_id,
                'attendance_date': req_data['leave_date'],
                'attendance_time': datetime.now().strftime('%H:%M:%S'),
                'status': 'Excused'
            })
            leave_request_ref.update({'status': 'approved'})
            _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)
            
            # Send LINE Notification for approved leave
            line_user_id = student_doc.to_dict().get('parent_line_user_id')
            if line_user_id:
                course_doc = db.collection('courses').document(course_id).get()
                course_name = course_doc.to_dict().get('course_name', 'N/A')
                notif_message = f"\n📝 การลาได้รับการอนุมัติ\nนักศึกษา: {student_doc.to_dict().get('name')}\nรายวิชา: {course_name}\nวันที่ลา: {req_data['leave_date']}"
                send_line_notification(line_user_id, notif_message)

            flash('อนุมัติการลาเรียบร้อยแล้ว', 'success')
        else: # Reject
            leave_request_ref.update({'status': 'rejected'})
            flash('ปฏิเสธการลาเรียบร้อยแล้ว', 'info')

    except Exception as e:
        flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return redirect(url_for('teacher_leave_requests'))

@app.route('/teacher/attendance/delete/<string:attendance_id>', methods=['POST'])
@teacher_required
def teacher_delete_attendance_record(attendance_id):
    db = get_db()
    attendance_ref = db.collection('attendance').document(attendance_id)
    attendance_doc = attendance_ref.get()

    if not attendance_doc.exists:
        flash('ไม่พบข้อมูลการเข้าเรียนที่จะลบ', 'danger')
        return redirect(url_for('teacher_attendance_reports'))

    record = attendance_doc.to_dict()

    # Security check: Ensure the course belongs to the logged-in teacher
    course_doc = db.collection('courses').document(record['course_id']).get()
    if not course_doc.exists or course_doc.to_dict().get('teacher_id') != session['user_id']:
        flash('คุณไม่มีสิทธิ์ลบข้อมูลนี้', 'danger')
        return redirect(url_for('teacher_attendance_reports'))
    
    # Get student internal ID for summary update
    student_query = db.collection('students').where('student_id', '==', record['student_id']).limit(1).stream()
    student_doc = next(student_query, None)
    student_internal_id = student_doc.id if student_doc else None

    try:
        # Delete the record
        attendance_ref.delete()

        # Update summary
        if student_internal_id:
            _update_attendance_summary_and_eligibility(db, student_internal_id, record['course_id'])
        
        log_activity('teacher', session.get('name'), 'DELETE_ATTENDANCE', {'attendance_id': attendance_id})
        flash('ลบข้อมูลการเข้าเรียนสำเร็จ', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการลบข้อมูล: {e}', 'danger')

    return redirect(url_for('teacher_attendance_reports'))
@app.route('/teacher/attendance/edit/<string:attendance_id>', methods=['GET', 'POST'])
@teacher_required
def teacher_edit_attendance_record(attendance_id):
    db = get_db()
    attendance_ref = db.collection('attendance').document(attendance_id)
    attendance_doc = attendance_ref.get()

    if not attendance_doc.exists:
        flash('ไม่พบข้อมูลการเข้าเรียน', 'danger')
        return redirect(url_for('teacher_attendance_reports'))

    record = attendance_doc.to_dict()
    record['id'] = attendance_doc.id

    # Security check: Ensure the course belongs to the logged-in teacher
    course_doc = db.collection('courses').document(record['course_id']).get()
    if not course_doc.exists or course_doc.to_dict().get('teacher_id') != session['user_id']:
        flash('คุณไม่มีสิทธิ์แก้ไขข้อมูลนี้', 'danger')
        return redirect(url_for('teacher_attendance_reports'))
    
    course_name = course_doc.to_dict().get('course_name')

    # Get student info
    student_query = db.collection('students').where('student_id', '==', record['student_id']).limit(1).stream()
    student_doc = next(student_query, None)
    student_name = student_doc.to_dict().get('name') if student_doc else 'Unknown Student'
    student_internal_id = student_doc.id if student_doc else None

    # --- Fetch enrollment stats for context ---
    enrollment_data = {}
    if student_internal_id:
        enrollment_query = db.collection('enrollments').where(filter=firestore.And([
            firestore.FieldFilter('student_id', '==', student_internal_id),
            firestore.FieldFilter('course_id', '==', record['course_id'])
        ])).limit(1).stream()
        enrollment_doc = next(enrollment_query, None)
        if enrollment_doc:
            enrollment_data = enrollment_doc.to_dict()

    if request.method == 'POST':
        new_status = request.form.get('status')
        new_time = request.form.get('attendance_time')
        if new_status not in ['Present', 'Late', 'Absent', 'Excused']:
            flash('สถานะที่เลือกไม่ถูกต้อง', 'danger')
        else:
            try:
                update_data = {'status': new_status}
                if new_time:
                    update_data['attendance_time'] = new_time

                attendance_ref.update(update_data)
                if student_internal_id:
                    _update_attendance_summary_and_eligibility(db, student_internal_id, record['course_id'])
                
                flash('แก้ไขสถานะการเข้าเรียนสำเร็จ', 'success')
                return redirect(url_for('teacher_attendance_reports'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return render_template('teacher/teacher_attendance_edit.html', name=session['name'], record=record, course_name=course_name, student_name=student_name, enrollment_data=enrollment_data, student_internal_id=student_internal_id)
def _fetch_and_process_attendance_for_report(db, attendance_query):
    """
    Helper to bulk-fetch student and course details for a given attendance query.
    Returns a list of processed records to avoid N+1 queries.
    """
    attendance_docs = list(attendance_query)
    if not attendance_docs:
        return []

    # 1. Collect all unique IDs from the attendance records
    student_public_ids = {rec.to_dict()['student_id'] for rec in attendance_docs}
    course_ids = {rec.to_dict()['course_id'] for rec in attendance_docs}

    # 2. Bulk fetch all related students and courses in one go
    students_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', 'in', list(student_public_ids))).stream()
    students_map = {s.to_dict()['student_id']: s.to_dict() for s in students_query}

    course_refs = [db.collection('courses').document(cid) for cid in course_ids]
    courses_query = db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()
    courses_map = {doc.id: doc.to_dict() for doc in courses_query}

    # 3. Process records in memory by combining data from the maps
    processed_records = []
    for record_doc in attendance_docs:
        record = record_doc.to_dict()
        student_info = students_map.get(record['student_id'])
        course_info = courses_map.get(record['course_id'])

        if student_info and course_info:
            processed_records.append({
                'id': record_doc.id,
                'student_id': student_info['student_id'],
                'student_name': student_info['name'],
                'course_id': record['course_id'],
                'course_code': course_info['course_code'],
                'course_name': course_info['course_name'],
                'status': record['status'],
                'time': record['attendance_time'],
                'date': record['attendance_date'],
            })
    return processed_records
@app.route('/teacher/attendance_reports', methods=['GET'])
@teacher_required
def teacher_attendance_reports():
    teacher_id = session['user_id']
    today = datetime.now()
    start_date = request.args.get('start_date', (today - timedelta(days=6)).strftime('%Y-%m-%d'))
    end_date = request.args.get('end_date', today.strftime('%Y-%m-%d'))
    selected_course_id = request.args.get('course_id')
    search_query = request.args.get('search_query', '').strip()

    db = get_db()
    
    teacher_courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    teacher_courses = [{'id': doc.id, 'course_code': doc.to_dict()['course_code'], 'course_name': doc.to_dict()['course_name']} for doc in teacher_courses_query]
    teacher_course_ids = [c['id'] for c in teacher_courses]

    # Build the query
    base_query = db.collection('attendance')

    if selected_course_id:
        # A specific course is selected
        if selected_course_id in teacher_course_ids:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', selected_course_id))
        else: # Should not happen with a proper UI, but good for security
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', 'invalid-id'))
    else:
        # All courses for the teacher
        if not teacher_course_ids:
            teacher_course_ids = ['dummy-id-to-prevent-error'] # Firestore 'in' query cannot be empty
        base_query = base_query.where(filter=firestore.FieldFilter('course_id', 'in', teacher_course_ids))

    # Add date range filtering
    # NOTE: This requires a composite index on (course_id, attendance_date)
    attendance_query = base_query.where(
        filter=firestore.FieldFilter('attendance_date', '>=', start_date)
    ).where(
        filter=firestore.FieldFilter('attendance_date', '<=', end_date)
    ).stream()
    
    # Use the efficient helper function to get all data
    processed_records = _fetch_and_process_attendance_for_report(db, attendance_query)

    # Filter records by search query if provided
    if search_query:
        search_query_lower = search_query.lower()
        processed_records = [
            record for record in processed_records
            if search_query_lower in record.get('student_name', '').lower() or \
               search_query_lower in record.get('student_id', '').lower()
        ]

    # Group data by date, then by course for display, and calculate summaries
    report_data = {}
    processed_records.sort(key=lambda x: (x['date'], x['course_code'], x['student_id']), reverse=True)

    for record in processed_records:
        date_key = record['date']
        course_key = f"{record['course_code']} - {record['course_name']}"
        
        if date_key not in report_data:
            report_data[date_key] = {
                'courses': {},
                'summary': {'Present': 0, 'Late': 0, 'Absent': 0, 'Excused': 0, 'Total': 0}
            }
        
        if course_key not in report_data[date_key]['courses']:
            report_data[date_key]['courses'][course_key] = {
                'course_id': record['course_id'],
                'students': []
            }
        
        student_report_info = {k: record[k] for k in ('id', 'student_id', 'student_name', 'status', 'time')}
        report_data[date_key]['courses'][course_key]['students'].append(student_report_info)

        # Update daily summary
        status = record.get('status')
        if status in report_data[date_key]['summary']:
            report_data[date_key]['summary'][status] += 1
        report_data[date_key]['summary']['Total'] += 1
    
    return render_template('teacher/teacher_daily_report.html',
                           name=session['name'],
                           report_data=report_data,
                           start_date=start_date,
                           end_date=end_date,
                           selected_course_id=selected_course_id,
                           teacher_courses=teacher_courses,
                           search_query=search_query)

@app.route('/teacher/export_attendance_report', methods=['GET'])
@teacher_required
def export_attendance_report():
    teacher_id = session['user_id']
    start_date = request.args.get('start_date', (datetime.now() - timedelta(days=6)).strftime('%Y-%m-%d'))
    end_date = request.args.get('end_date', datetime.now().strftime('%Y-%m-%d'))
    selected_course_id = request.args.get('course_id')
    search_query = request.args.get('search_query', '').strip()

    db = get_db()
    
    teacher_courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
    teacher_course_ids = [doc.id for doc in teacher_courses_query]
    
    base_query = db.collection('attendance')

    if selected_course_id:
        if selected_course_id in teacher_course_ids:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', selected_course_id))
        else:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', 'invalid-id'))
    else:
        if teacher_course_ids:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', 'in', teacher_course_ids))
        else:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', 'invalid-id'))

    attendance_query = base_query.where(
        filter=firestore.FieldFilter('attendance_date', '>=', start_date)
    ).where(
        filter=firestore.FieldFilter('attendance_date', '<=', end_date)
    ).stream()

    daily_records = _fetch_and_process_attendance_for_report(db, attendance_query)
    
    # Filter records by search query if provided
    if search_query:
        search_query_lower = search_query.lower()
        daily_records = [
            record for record in daily_records
            if search_query_lower in record.get('student_name', '').lower() or \
               search_query_lower in record.get('student_id', '').lower()
        ]
    
    daily_records.sort(key=lambda x: (x['date'], x['course_code'], x['student_id']))

    wb = Workbook()
    ws = wb.active
    ws.title = f"รายงานการเข้าเรียน"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="007bff", end_color="007bff", fill_type="solid")
    thin_border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
    center_aligned_text = Alignment(horizontal="center", vertical="center")

    headers = ["วันที่", "รหัสนักศึกษา", "ชื่อนักศึกษา", "รหัสวิชา", "ชื่อวิชา", "สถานะ", "เวลา"]
    ws.append(headers)
    
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_aligned_text
        cell.border = thin_border

    for record in daily_records:
        ws.append([
            record['date'],
            record['student_id'],
            record['student_name'],
            record['course_code'],
            record['course_name'],
            record['status'],
            record['time']
        ])
        for col_idx in range(1, len(headers) + 1):
            cell = ws.cell(row=ws.max_row, column=col_idx)
            cell.border = thin_border

    for col in ws.columns:
        max_length = 0
        column_letter = col[0].column_letter
        for cell in col:
            try:
                if cell.value is not None and len(str(cell.value)) > max_length:
                    max_length = len(str(cell.value))
            except:
                pass
        adjusted_width = (max_length + 2)
        ws.column_dimensions[column_letter].width = adjusted_width

    excel_file = io.BytesIO()
    wb.save(excel_file)
    excel_file.seek(0)

    filename = f"รายงานการเข้าเรียน_{start_date}_ถึง_{end_date}.xlsx"
    return send_file(excel_file,
                     mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
                     as_attachment=True,
                     download_name=filename)

@app.route('/api/teacher/notifications')
@teacher_required
def get_teacher_notifications():
    teacher_id = session['user_id']
    db = get_db()
    
    try:
        notifications_query = db.collection('notifications').where(
            filter=firestore.FieldFilter('teacher_id', '==', teacher_id)
        ).order_by('timestamp', direction=firestore.Query.DESCENDING).limit(10).stream()
        
        notifications = []
        unread_count = 0
        for doc in notifications_query:
            notif = doc.to_dict()
            notif['id'] = doc.id
            # Format timestamp for display
            if 'timestamp' in notif and notif['timestamp']:
                notif['timestamp_str'] = notif['timestamp'].strftime('%d %b %Y, %H:%M')
            else:
                notif['timestamp_str'] = 'N/A'
            
            if not notif.get('read'):
                unread_count += 1
            
            notifications.append(notif)
        
        return jsonify({'success': True, 'notifications': notifications, 'unread_count': unread_count})
    except Exception as e:
        print(f"Error fetching notifications: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

@app.route('/api/teacher/notifications/mark_read', methods=['POST'])
@teacher_required
def mark_notifications_read():
    teacher_id = session['user_id']
    db = get_db()
    
    try:
        unread_query = db.collection('notifications').where(filter=firestore.And([
            firestore.FieldFilter('teacher_id', '==', teacher_id),
            firestore.FieldFilter('read', '==', False)
        ])).stream()
        
        for doc in unread_query:
            doc.reference.update({'read': True})
        
        return jsonify({'success': True})
    except Exception as e:
        print(f"Error marking notifications as read: {e}")
        return jsonify({'success': False, 'message': str(e)}), 500

# --- Static Content Routes (Privacy, Terms, etc.) ---
@app.route('/privacy')
def privacy_policy():
    """Renders the privacy policy page."""
    return render_template('common/privacy.html')

@app.route('/terms')
def terms_of_service():
    """Renders the terms of service page."""
    return render_template('common/terms.html')

@app.route('/test/camera')
def camera_test_page():
    """Renders a simple camera test page for diagnostics."""
    # This serves the camera_test.html file from the project's root directory.
    return send_from_directory(app.root_path, 'camera_test.html')

# --- Admin Routes ---
@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if 'role' in session:
        return redirect(url_for('index'))

    if request.method == 'POST':
        username = request.form['username'].strip()
        password = request.form['password'].strip()
        remember_me = request.form.get('remember_me')

        try:
            db = get_db()
            admin_query = db.collection('admins').where(filter=firestore.FieldFilter('username', '==', username)).limit(1).stream()
            admin_doc = next(admin_query, None)
            
            admin = None
            if admin_doc:
                admin = admin_doc.to_dict()
                admin['id'] = admin_doc.id
                print(f"Admin found: {admin.get('username')}") # DEBUG
            else:
                print(f"Admin not found for username: {username}") # DEBUG

            if admin and check_password_hash(admin.get('password', ''), password):
                print("Password check successful.") # DEBUG
                session['user_id'] = admin['id']
                session['role'] = 'admin'
                session['name'] = admin['name']
                session.permanent = True if remember_me else False
                log_activity('admin', admin.get('name'), 'ADMIN_LOGIN_SUCCESS')
                flash('เข้าสู่ระบบสำเร็จในฐานะผู้ดูแลระบบ!', 'success')
                return redirect(url_for('admin_dashboard'))
            else:
                print("Password check failed.") # DEBUG
                flash('ชื่อผู้ใช้หรือรหัสผ่านไม่ถูกต้อง', 'danger')
        except Exception as e:
            flash(f'เกิดข้อผิดพลาดในการเชื่อมต่อฐานข้อมูล: {e}', 'danger')
            print(f"Admin login error: {e}") # For server-side logging

    return render_template('admin/admin_login.html')

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    db = get_db()

    # Fetch key system-wide statistics for the dashboard.
    total_students = len(list(db.collection('students').stream()))
    total_teachers = len(list(db.collection('teachers').stream()))
    total_courses = len(list(db.collection('courses').stream()))

    # --- Chart Data: Attendance for the selected date range ---
    today = datetime.now()
    default_start_date = today - timedelta(days=6)
    
    start_date_str = request.args.get('start_date', default_start_date.strftime('%Y-%m-%d'))
    end_date_str = request.args.get('end_date', today.strftime('%Y-%m-%d'))

    try:
        start_date = datetime.strptime(start_date_str, '%Y-%m-%d')
        end_date = datetime.strptime(end_date_str, '%Y-%m-%d')
        if start_date > end_date:
            start_date, end_date = end_date, start_date
            start_date_str, end_date_str = end_date_str, start_date_str
            flash('วันที่เริ่มต้นต้องมาก่อนวันที่สิ้นสุด, ทำการสลับวันที่ให้โดยอัตโนมัติ', 'info')
    except ValueError:
        flash('รูปแบบวันที่ไม่ถูกต้อง, กลับไปใช้ค่าเริ่มต้น', 'warning')
        start_date = default_start_date
        end_date = today
        start_date_str = start_date.strftime('%Y-%m-%d')
        end_date_str = end_date.strftime('%Y-%m-%d')

    chart_data = {
        'labels': [],
        'datasets': {
            'Present': [],
            'Late': [],
            'Absent': [],
            'Excused': []
        }
    }
    
    delta = end_date - start_date
    if delta.days > 90: # Limit range to avoid performance issues
        flash('ช่วงวันที่ยาวเกินไป, จำกัดการแสดงผลที่ 90 วันล่าสุด', 'warning')
        start_date = end_date - timedelta(days=89)
        start_date_str = start_date.strftime('%Y-%m-%d')
        delta = end_date - start_date

    for i in range(delta.days + 1):
        day = start_date + timedelta(days=i)
        day_str = day.strftime('%Y-%m-%d')
        day_label = day.strftime('%d %b') # e.g., '25 Dec'
        chart_data['labels'].append(day_label)

        attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('attendance_date', '==', day_str)).stream()
        
        daily_counts = {'Present': 0, 'Late': 0, 'Absent': 0, 'Excused': 0}
        for record in attendance_query:
            status = record.to_dict().get('status')
            if status in daily_counts:
                daily_counts[status] += 1
                
        chart_data['datasets']['Present'].append(daily_counts['Present'])
        chart_data['datasets']['Late'].append(daily_counts['Late'])
        chart_data['datasets']['Absent'].append(daily_counts['Absent'])
        chart_data['datasets']['Excused'].append(daily_counts['Excused'])

    today_str = datetime.now().strftime('%Y-%m-%d')
    today_attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('attendance_date', '==', today_str)).stream()
    today_attendance = len(list(today_attendance_query))

    # Calculate pending leave requests
    pending_leave_requests_query = db.collection('leave_requests').where(filter=firestore.FieldFilter('status', '==', 'pending')).stream()
    pending_leave_requests = len(list(pending_leave_requests_query))

    # Correctly calculate students with enrolled faces based on the new data model
    students_for_table = get_all_students()
    students_with_face = sum(1 for s in students_for_table if s.get('face_descriptors') and len(s.get('face_descriptors')) > 0)
    face_enrollment_rate = 0
    if total_students > 0:
        face_enrollment_rate = round((students_with_face / total_students) * 100, 1)

    stats = {
        'total_students': total_students,
        'students_with_face': students_with_face,
        'total_teachers': total_teachers,
        'total_courses': total_courses,
        'today_attendance': today_attendance,
        'face_enrollment_rate': face_enrollment_rate,
        'pending_leave_requests': pending_leave_requests
    }
    
    # --- Recent Activity Logs ---
    recent_logs = []
    try:
        logs_query = db.collection('activity_logs').order_by(
            'timestamp', direction=firestore.Query.DESCENDING
        ).limit(5).stream()
        for log in logs_query:
            log_data = log.to_dict()
            if 'timestamp' in log_data and log_data['timestamp']:
                log_data['timestamp_str'] = log_data['timestamp'].strftime('%d %b %Y, %H:%M')
            else:
                log_data['timestamp_str'] = 'N/A'
            recent_logs.append(log_data)
    except Exception as e:
        print(f"Could not fetch recent activity logs for admin dashboard: {e}")

    # The student list for the table is fetched separately
    return render_template('admin/admin_dashboard.html', 
                           students=students_for_table, 
                           name=session['name'], 
                           stats=stats, 
                           chart_data=chart_data, 
                           recent_logs=recent_logs, 
                           start_date=start_date_str, 
                           end_date=end_date_str)

@app.route('/admin/leave_requests')
@admin_required
def admin_leave_requests():
    db = get_db()
    
    # Get all pending leave requests across the system
    leave_requests_query = db.collection('leave_requests').where(
        filter=firestore.FieldFilter('status', '==', 'pending')
    ).stream() # Removed order_by to avoid needing a composite index.
    
    leave_request_docs = list(leave_requests_query)

    # Sort the results in Python instead of in the database query.
    # This is a workaround for the missing index.
    leave_request_docs.sort(
        key=lambda doc: doc.to_dict().get('request_timestamp', datetime.min), 
        reverse=True
    )

    pending_requests = []

    if leave_request_docs:
        # Bulk fetch related data
        student_ids = {doc.to_dict()['student_id'] for doc in leave_request_docs}
        course_ids = {doc.to_dict()['course_id'] for doc in leave_request_docs}

        student_refs = [db.collection('students').document(sid) for sid in student_ids]
        students_map = {doc.id: doc.to_dict() for doc in db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()}

        course_refs = [db.collection('courses').document(cid) for cid in course_ids]
        courses_map = {doc.id: doc.to_dict() for doc in db.collection('courses').where(filter=firestore.FieldFilter('__name__', 'in', course_refs)).stream()}

        for doc in leave_request_docs:
            req_data = doc.to_dict()
            student_data = students_map.get(req_data['student_id'])
            course_data = courses_map.get(req_data['course_id'])
            if student_data and course_data:
                pending_requests.append({'id': doc.id, 'student_name': student_data.get('name'), 'student_public_id': student_data.get('student_id'), 'course_name': course_data.get('course_name'), 'leave_date': req_data.get('leave_date'), 'reason': req_data.get('reason'), 'attachment_url': req_data.get('attachment_url')})

    return render_template('admin/admin_leave_requests.html', name=session['name'], requests=pending_requests)

@app.route('/admin/add_student', methods=['GET', 'POST'])
@admin_required
def add_student():
    if request.method == 'POST':
        student_id = request.form['student_id'].strip()
        name = request.form['name'].strip()
        password = request.form['password'].strip()
        phone = request.form.get('phone', '').strip()
        major = request.form.get('major', '').strip()
        faculty = request.form.get('faculty', '').strip()
        year = request.form.get('year', '').strip()

        if not all([student_id, name, password]):
            flash('กรุณากรอกข้อมูลให้ครบถ้วน', 'danger')
        else:
            db = get_db()
            existing_student_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
            if len(list(existing_student_query)) > 0:
                flash('รหัสนักศึกษานี้มีอยู่ในระบบแล้ว', 'danger')
            else:
                hashed_password = generate_password_hash(password)
                try:
                    db.collection('students').add({
                        'student_id': student_id,
                        'name': name,
                        'password': hashed_password,
                        'face_descriptors': [], # Use new data model
                        'phone': phone,
                        'major': major,
                        'year': year,
                        'faculty': faculty
                    })
                    log_activity('admin', session.get('name'), 'ADMIN_ADD_STUDENT', {'student_id': student_id, 'name': name})
                    flash('เพิ่มนักศึกษาสำเร็จ!', 'success')
                    return redirect(url_for('admin_dashboard'))
                except Exception as e:
                    flash(f'เกิดข้อผิดพลาดในการเพิ่มนักศึกษา: {e}', 'danger')
    return render_template('admin/add_student.html', name=session['name'])

@app.route('/admin/edit_student/<string:student_internal_id>', methods=['GET', 'POST'])
@admin_required
def edit_student(student_internal_id):
    db = get_db()
    student_ref = db.collection('students').document(student_internal_id)
    student_doc = student_ref.get()

    if not student_doc.exists:
        flash('ไม่พบนักศึกษา', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    student = student_doc.to_dict()
    student['id'] = student_doc.id

    if request.method == 'POST':
        new_student_id = request.form['student_id'].strip()
        new_name = request.form['name'].strip()
        new_password = request.form['password'].strip()
        phone = request.form.get('phone', '').strip()
        major = request.form.get('major', '').strip()
        faculty = request.form.get('faculty', '').strip()
        year = request.form.get('year', '').strip()

        if not all([new_student_id, new_name]):
            flash('กรุณากรอกรหัสนักศึกษาและชื่อ', 'danger')
        else:
            if new_student_id != student['student_id']:
                existing_student_with_new_id_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', new_student_id)).limit(1).stream()
                existing_student_with_new_id = next(existing_student_with_new_id_query, None)
                if existing_student_with_new_id and existing_student_with_new_id.id != student_internal_id:
                    flash('รหัสนักศึกษานี้มีอยู่ในระบบแล้ว', 'danger')
                    return render_template('admin/edit_student.html', student=student, name=session['name'])

            try:
                update_data = {
                    'student_id': new_student_id,
                    'name': new_name,
                    'phone': phone,
                    'major': major,
                    'year': year,
                    'faculty': faculty
                }
                if new_password:
                    hashed_password = generate_password_hash(new_password)
                    update_data['password'] = hashed_password
                
                student_ref.update(update_data)
                log_activity('admin', session.get('name'), 'ADMIN_EDIT_STUDENT', {'student_internal_id': student_internal_id, 'new_name': new_name})
                flash('แก้ไขข้อมูลนักศึกษาสำเร็จ!', 'success')
                return redirect(url_for('admin_dashboard'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาดในการแก้ไขข้อมูลนักศึกษา: {e}', 'danger')
    
    return render_template('admin/edit_student.html', student=student, name=session['name'])

@app.route('/link-line/<string:student_internal_id>')
def link_line_start(student_internal_id):
    """
    Initiates the LINE Login process for a specific student.
    This page is visited by the parent.
    """
    # --- Configuration Check ---
    channel_id = os.environ.get('LINE_LOGIN_CHANNEL_ID')
    if not channel_id or channel_id == "YOUR_CHANNEL_ID":
        print("FATAL ERROR: LINE_LOGIN_CHANNEL_ID is not set or is a placeholder in environment variables.")
        return "LINE Login is not configured correctly on the server. Please contact the administrator.", 500

    db = get_db()
    student_doc = db.collection('students').document(student_internal_id).get()
    if not student_doc.exists:
        return "Student not found", 404

    # Store the student ID we are linking in the session
    session['line_link_student_id'] = student_internal_id

    # Generate a secure state token for CSRF protection
    state = secrets.token_urlsafe(16)
    session['line_oauth_state'] = state

    # Construct the LINE Login URL
    line_login_url = "https://access.line.me/oauth2/v2.1/authorize"
    params = {
        'response_type': 'code',
        'client_id': os.environ.get('LINE_LOGIN_CHANNEL_ID'),
        'redirect_uri': url_for('link_line_callback', _external=True),
        'state': state,
        'scope': 'profile openid',
    }
    
    # Redirect the parent's browser to LINE's authorization page
    return redirect(f"{line_login_url}?{requests.compat.urlencode(params)}")

@app.route('/line-callback')
def link_line_callback():
    """
    Handles the callback from LINE after the user authorizes the app.
    """
    # --- Configuration Check ---
    channel_id = os.environ.get('LINE_LOGIN_CHANNEL_ID')
    channel_secret = os.environ.get('LINE_LOGIN_CHANNEL_SECRET')
    if not all([channel_id, channel_secret]) or channel_id == "YOUR_CHANNEL_ID" or channel_secret == "YOUR_CHANNEL_SECRET":
        print("FATAL ERROR: LINE Login environment variables are not set correctly.")
        return render_template('common/line_link_status.html', success=False, message="การตั้งค่า LINE Login บนเซิร์ฟเวอร์ไม่ถูกต้อง กรุณาติดต่อผู้ดูแลระบบ")

    # 1. Verify the state to prevent CSRF attacks
    state = request.args.get('state')
    if not state or state != session.get('line_oauth_state'):
        return render_template('common/line_link_status.html', success=False, message="การยืนยันตัวตนไม่ถูกต้อง (Invalid State). กรุณาลองอีกครั้งจากลิงก์เดิม")

    # 2. Exchange the authorization code for an access token
    code = request.args.get('code')
    token_url = "https://api.line.me/oauth2/v2.1/token"
    token_data = {
        'grant_type': 'authorization_code',
        'code': code,
        'redirect_uri': url_for('link_line_callback', _external=True),
        'client_id': channel_id,
        'client_secret': channel_secret,
    }
    response = requests.post(token_url, data=token_data)
    token_info = response.json()

    if 'error' in token_info:
        return render_template('common/line_link_status.html', success=False, message=f"เกิดข้อผิดพลาดจาก LINE: {token_info.get('error_description')}")

    # 3. Use the ID token to get the user's profile (and their User ID)
    id_token = token_info.get('id_token')
    profile_url = "https://api.line.me/oauth2/v2.1/verify"
    profile_data = {'id_token': id_token, 'client_id': channel_id}
    profile_response = requests.post(profile_url, data=profile_data)
    profile_info = profile_response.json()
    
    line_user_id = profile_info.get('sub') # 'sub' is the standard field for User ID
    line_display_name = profile_info.get('name')

    # 4. Save the User ID to the correct student's document
    student_internal_id = session.get('line_link_student_id')
    if not student_internal_id or not line_user_id:
        return render_template('common/line_link_status.html', success=False, message="ข้อมูลไม่ครบถ้วน ไม่สามารถเชื่อมต่อได้")

    try:
        db = get_db()
        student_ref = db.collection('students').document(student_internal_id)
        student_ref.update({'parent_line_user_id': line_user_id})
        
        # Clean up session
        session.pop('line_link_student_id', None)
        session.pop('line_oauth_state', None)
        
        return render_template('common/line_link_status.html', success=True, message=f"เชื่อมต่อบัญชี LINE '{line_display_name}' สำเร็จ!", student_name=student_ref.get().to_dict().get('name'))
    except Exception as e:
        return render_template('common/line_link_status.html', success=False, message=f"เกิดข้อผิดพลาดในการบันทึกข้อมูล: {e}")

@app.route('/admin/manage_leave_request', methods=['POST'])
@admin_required
def admin_manage_leave_request():
    request_id = request.form.get('request_id')
    action = request.form.get('action')

    if not request_id or action not in ['approve', 'reject']:
        flash('คำขอไม่ถูกต้อง', 'danger')
        return redirect(url_for('admin_leave_requests'))

    db = get_db()
    leave_request_ref = db.collection('leave_requests').document(request_id)
    
    try:
        leave_request_doc = leave_request_ref.get()
        if not leave_request_doc.exists:
            flash('ไม่พบคำขอลา', 'danger')
            return redirect(url_for('admin_leave_requests'))

        req_data = leave_request_doc.to_dict()
        course_id = req_data['course_id']
        student_internal_id = req_data['student_id']

        if action == 'approve':
            student_doc = db.collection('students').document(student_internal_id).get()
            student_public_id = student_doc.to_dict().get('student_id')
            
            db.collection('attendance').add({'student_id': student_public_id, 'course_id': course_id, 'attendance_date': req_data['leave_date'], 'attendance_time': datetime.now().strftime('%H:%M:%S'), 'status': 'Excused'})
            leave_request_ref.update({'status': 'approved'})
            _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)
            flash('อนุมัติการลาเรียบร้อยแล้ว', 'success')
        else: # Reject
            leave_request_ref.update({'status': 'rejected'})
            flash('ปฏิเสธการลาเรียบร้อยแล้ว', 'info')

        log_activity('admin', session.get('name'), f'ADMIN_MANAGE_LEAVE_{action.upper()}', {'request_id': request_id})
    except Exception as e:
        flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return redirect(url_for('admin_leave_requests'))

@app.route('/admin/delete_student/<string:student_internal_id>', methods=['POST'])
@admin_required
def delete_student(student_internal_id):
    db = get_db()
    student_doc = db.collection('students').document(student_internal_id).get()

    if not student_doc.exists:
        flash('ไม่พบนักศึกษา', 'danger')
        return redirect(url_for('admin_dashboard'))

    try:
        batch = db.batch()
        student_ref = student_doc.reference

        # Delete related enrollments
        enrollments_query = db.collection('enrollments').where(filter=firestore.FieldFilter('student_id', '==', student_internal_id)).stream()
        for doc in enrollments_query:
            batch.delete(doc.reference)

        # Delete related attendance records using the public student_id
        actual_student_id = student_doc.to_dict().get('student_id')
        if actual_student_id:
            attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('student_id', '==', actual_student_id)).stream()
            for doc in attendance_query:
                batch.delete(doc.reference)

        batch.delete(student_ref)
        batch.commit()
        log_activity('admin', session.get('name'), 'ADMIN_DELETE_STUDENT', {'student_internal_id': student_internal_id, 'student_id': actual_student_id})
        flash('ลบนักศึกษาและข้อมูลที่เกี่ยวข้องทั้งหมดสำเร็จแล้ว', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการลบนักศึกษา: {e}', 'danger')

    return redirect(url_for('admin_dashboard'))

@app.route('/admin/enroll_student_face/<string:student_internal_id>')
@admin_required
def admin_enroll_student_face(student_internal_id):
    db = get_db()
    student_doc = db.collection('students').document(student_internal_id).get()
    
    if student_doc.exists:
        student = student_doc.to_dict()
        student['id'] = student_doc.id
        return render_template('admin/admin_enroll_student_face.html', name=session['name'], student=student)
    flash('ไม่พบข้อมูลนักศึกษา', 'danger')
    return redirect(url_for('admin_dashboard'))

@app.route('/api/admin_enroll_student_face', methods=['POST'])
@admin_required
def api_admin_enroll_student_face():
    data = request.get_json()
    student_internal_id = data.get('student_internal_id')
    face_descriptor = data.get('face_descriptor')

    if not face_descriptor:
        return jsonify({'success': False, 'message': 'ข้อมูลไม่ครบถ้วน'}), 400
    db = get_db()
    try:
        student_ref = db.collection('students').document(student_internal_id)
        student_doc = student_ref.get()
        if not student_doc.exists:
            return jsonify({'success': False, 'message': 'ไม่พบข้อมูลนักศึกษา'}), 404

        student_data = student_doc.to_dict()
        # The data model is an array of maps: [{'descriptor': [0.1, ...]}, ...]
        existing_descriptor_maps = student_data.get('face_descriptors', [])

        if len(existing_descriptor_maps) >= 3:
            return jsonify({'success': False, 'message': 'นักศึกษานี้ลงทะเบียนใบหน้าครบ 3 รูปแล้ว'}), 400

        # For admin enrollment, we can be less strict about checking duplicates,
        # but we still wrap and append to the array of maps to maintain the data model.
        new_descriptor_map = {'descriptor': face_descriptor}
        existing_descriptor_maps.append(new_descriptor_map)
        student_ref.update({'face_descriptors': existing_descriptor_maps})
        
        new_count = len(existing_descriptor_maps)
        message = f'บันทึกใบหน้าสำเร็จ ({new_count}/3)'

        return jsonify({'success': True, 'message': message, 'enrolled_count': new_count})
    except Exception as e:
        print(f"Error saving face descriptor: {e}")
        return jsonify({'success': False, 'message': f'เกิดข้อผิดพลาดในการบันทึกใบหน้า: {str(e)}'}), 500

@app.route('/admin/teachers_list')
@admin_required
def admin_teachers_list():
    teachers = get_all_teachers()
    return render_template('admin/admin_teachers_list.html', name=session['name'], teachers=teachers)

@app.route('/admin/activity_logs')
@admin_required
def admin_activity_logs():
    db = get_db()
    try:
        # Fetch last 200 logs, ordered by timestamp descending
        logs_query = db.collection('activity_logs').order_by(
            'timestamp', direction=firestore.Query.DESCENDING
        ).limit(200).stream()
        
        logs = []
        for log in logs_query:
            log_data = log.to_dict()
            # Format timestamp for display if it exists
            if 'timestamp' in log_data and log_data['timestamp']:
                # Assuming timestamp is a datetime object from Firestore
                log_data['timestamp_str'] = log_data['timestamp'].strftime('%Y-%m-%d %H:%M:%S')
            else:
                log_data['timestamp_str'] = 'N/A'
            logs.append(log_data)
            
        return render_template('admin/admin_activity_logs.html', name=session['name'], logs=logs)
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการดึงข้อมูลประวัติการใช้งาน: {e}', 'danger')
        return redirect(url_for('admin_dashboard'))

@app.route('/admin/add_teacher', methods=['GET', 'POST'])
@admin_required
def admin_add_teacher():
    if request.method == 'POST':
        username = request.form['username'].strip()
        name = request.form['name'].strip()
        password = request.form['password'].strip()

        if not all([username, name, password]):
            flash('กรุณากรอกข้อมูลให้ครบถ้วน', 'danger')
        else:
            db = get_db()
            existing_teacher_query = db.collection('teachers').where(filter=firestore.FieldFilter('username', '==', username)).limit(1).stream()
            if len(list(existing_teacher_query)) > 0:
                flash('ชื่อผู้ใช้นี้มีอยู่ในระบบแล้ว', 'danger')
            else:
                hashed_password = generate_password_hash(password)
                try:
                    db.collection('teachers').add({
                        'username': username,
                        'name': name,
                        'password': hashed_password
                    })
                    log_activity('admin', session.get('name'), 'ADMIN_ADD_TEACHER', {'username': username, 'name': name})
                    flash('เพิ่มอาจารย์สำเร็จ!', 'success')
                    return redirect(url_for('admin_teachers_list'))
                except Exception as e:
                    flash(f'เกิดข้อผิดพลาดในการเพิ่มอาจารย์: {e}', 'danger')
    return render_template('admin/admin_add_teacher.html', name=session['name'])

@app.route('/admin/edit_teacher/<string:teacher_internal_id>', methods=['GET', 'POST'])
@admin_required
def admin_edit_teacher(teacher_internal_id):
    db = get_db()
    teacher_ref = db.collection('teachers').document(teacher_internal_id)
    teacher_doc = teacher_ref.get()

    if not teacher_doc.exists:
        flash('ไม่พบอาจารย์', 'danger')
        return redirect(url_for('admin_teachers_list'))
    
    teacher = teacher_doc.to_dict()
    teacher['id'] = teacher_doc.id

    if request.method == 'POST':
        new_username = request.form['username'].strip()
        new_name = request.form['name'].strip()
        new_password = request.form['password'].strip()

        if not all([new_username, new_name]):
            flash('กรุณากรอกรชื่อผู้ใช้และชื่อ-นามสกุล', 'danger')
        else:
            if new_username != teacher['username']:
                existing_teacher_query = db.collection('teachers').where(filter=firestore.FieldFilter('username', '==', new_username)).limit(1).stream()
                if next(existing_teacher_query, None):
                    flash('ชื่อผู้ใช้นี้มีอยู่ในระบบแล้ว', 'danger')
                    return render_template('admin/admin_edit_teacher.html', teacher=teacher, name=session['name'])

            try:
                update_data = {
                    'username': new_username,
                    'name': new_name
                }
                if new_password:
                    hashed_password = generate_password_hash(new_password)
                    update_data['password'] = hashed_password
                
                teacher_ref.update(update_data)
                log_activity('admin', session.get('name'), 'ADMIN_EDIT_TEACHER', {'teacher_internal_id': teacher_internal_id, 'new_name': new_name})
                flash('แก้ไขข้อมูลอาจารย์สำเร็จ!', 'success')
                return redirect(url_for('admin_teachers_list'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาดในการแก้ไขข้อมูลอาจารย์: {e}', 'danger')
    
    return render_template('admin/admin_edit_teacher.html', teacher=teacher, name=session['name'])

@app.route('/admin/delete_teacher/<string:teacher_internal_id>', methods=['POST'])
@admin_required
def admin_delete_teacher(teacher_internal_id):
    db = get_db()
    teacher_doc = db.collection('teachers').document(teacher_internal_id).get()

    if not teacher_doc.exists:
        flash('ไม่พบอาจารย์', 'danger')
        return redirect(url_for('admin_teachers_list'))

    try:
        batch = db.batch()
        teacher_ref = teacher_doc.reference

        # Find all courses by this teacher
        courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_internal_id)).stream()
        for course_doc in courses_query:
            course_id = course_doc.id

            # Delete enrollments for each course
            enrollments_query = db.collection('enrollments').where(filter=firestore.FieldFilter('course_id', '==', course_id)).stream()
            for doc in enrollments_query:
                batch.delete(doc.reference)

            # Delete attendance for each course
            attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('course_id', '==', course_id)).stream()
            for doc in attendance_query:
                batch.delete(doc.reference)

            batch.delete(course_doc.reference)

        batch.delete(teacher_ref)
        batch.commit()
        log_activity('admin', session.get('name'), 'ADMIN_DELETE_TEACHER', {'teacher_internal_id': teacher_internal_id})
        flash('ลบอาจารย์และข้อมูลที่เกี่ยวข้องทั้งหมดสำเร็จ!', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการลบอาจารย์: {e}', 'danger')

    return redirect(url_for('admin_teachers_list'))

@app.route('/admin/courses')
@admin_required
def admin_courses_list():
    db = get_db()
    courses_query = db.collection('courses').order_by('course_code').stream()
    
    # --- Performance Optimization: Pre-fetch all teachers ---
    teachers_map = {doc.id: doc.to_dict() for doc in db.collection('teachers').stream()}
    
    courses = []
    for doc in courses_query:
        course_data = doc.to_dict()
        course_data['id'] = doc.id
        teacher_id = course_data.get('teacher_id')
        teacher_info = teachers_map.get(teacher_id, {})
        course_data['teacher_name'] = teacher_info.get('name', 'N/A')
        courses.append(course_data)
        
    return render_template('admin/admin_courses_list.html', name=session['name'], courses=courses)

@app.route('/admin/courses/add', methods=['GET', 'POST'])
@admin_required
def admin_add_course():
    db = get_db()
    if request.method == 'POST':
        course_code = request.form['course_code'].strip()
        course_name = request.form['course_name'].strip()
        teacher_id = request.form.get('teacher_id')
        day_of_week = request.form.get('day_of_week') or ""
        start_time = request.form.get('start_time') or ""
        end_time = request.form.get('end_time') or ""
        late_minutes = request.form.get('late_minutes', '30').strip()
        
        if not all([course_code, course_name, teacher_id]):
            flash('กรุณากรอกรหัสวิชา, ชื่อวิชา, และเลือกอาจารย์ผู้สอน', 'danger')
        else:
            try:
                existing_course = db.collection('courses').where(filter=firestore.FieldFilter('course_code', '==', course_code)).limit(1).stream()
                if len(list(existing_course)) > 0:
                    flash("รหัสวิชานี้ถูกใช้งานแล้ว", 'danger')
                else:
                    db.collection('courses').add({
                        'course_code': course_code,
                        'course_name': course_name,
                        'teacher_id': teacher_id,
                        'day_of_week': day_of_week,
                        'start_time': start_time,
                        'end_time': end_time,
                        'late_minutes': int(late_minutes) if late_minutes.isdigit() else 30
                    })
                    log_activity('admin', session.get('name'), 'ADMIN_ADD_COURSE', {'course_code': course_code, 'course_name': course_name})
                    flash('เพิ่มรายวิชาสำเร็จแล้ว', 'success')
                    return redirect(url_for('admin_courses_list'))
            except Exception as e:
                flash(f"เกิดข้อผิดพลาด: {e}", 'danger')
    
    teachers = get_all_teachers()
    return render_template('admin/admin_add_course.html', name=session['name'], teachers=teachers)

@app.route('/admin/courses/edit/<string:course_id>', methods=['GET', 'POST'])
@admin_required
def admin_edit_course(course_id):
    db = get_db()
    course_ref = db.collection('courses').document(course_id)
    course_doc = course_ref.get()

    if not course_doc.exists:
        flash('ไม่พบรายวิชา', 'danger')
        return redirect(url_for('admin_courses_list'))
    
    course = course_doc.to_dict()
    course['id'] = course_doc.id

    if request.method == 'POST':
        course_code = request.form['course_code'].strip()
        course_name = request.form['course_name'].strip()
        teacher_id = request.form.get('teacher_id')
        day_of_week = request.form.get('day_of_week') or ""
        start_time = request.form.get('start_time') or ""
        end_time = request.form.get('end_time') or ""
        late_minutes = request.form.get('late_minutes', '30').strip()

        if not all([course_code, course_name, teacher_id]):
            flash('กรุณากรอกข้อมูลให้ครบถ้วน', 'danger')
        else:
            try:
                course_ref.update({
                    'course_code': course_code,
                    'course_name': course_name,
                    'teacher_id': teacher_id,
                    'day_of_week': day_of_week,
                    'start_time': start_time,
                    'end_time': end_time,
                    'late_minutes': int(late_minutes) if late_minutes.isdigit() else 30
                })
                log_activity('admin', session.get('name'), 'ADMIN_EDIT_COURSE', {'course_id': course_id, 'course_name': course_name})
                flash('แก้ไขข้อมูลรายวิชาสำเร็จ', 'success')
                return redirect(url_for('admin_courses_list'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    teachers = get_all_teachers()
    return render_template('admin/admin_edit_course.html', name=session['name'], course=course, teachers=teachers)

@app.route('/admin/courses/delete/<string:course_id>', methods=['POST'])
@admin_required
def admin_delete_course(course_id):
    db = get_db()
    course_ref = db.collection('courses').document(course_id)
    course_doc = course_ref.get()

    if not course_doc.exists:
        flash('ไม่พบรายวิชา', 'danger')
        return redirect(url_for('admin_courses_list'))

    try:
        batch = db.batch()

        enrollments_query = db.collection('enrollments').where(filter=firestore.FieldFilter('course_id', '==', course_id)).stream()
        for doc in enrollments_query:
            batch.delete(doc.reference)

        attendance_query = db.collection('attendance').where(filter=firestore.FieldFilter('course_id', '==', course_id)).stream()
        for doc in attendance_query:
            batch.delete(doc.reference)

        batch.delete(course_ref)
        batch.commit()
        log_activity('admin', session.get('name'), 'ADMIN_DELETE_COURSE', {'course_id': course_id, 'course_name': course_doc.to_dict().get('course_name')})
        flash('ลบรายวิชาและข้อมูลที่เกี่ยวข้องทั้งหมดสำเร็จแล้ว', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการลบรายวิชา: {e}', 'danger')
    return redirect(url_for('admin_courses_list'))

@app.route('/admin/enrollments')
@admin_required
def admin_enrollments_list():
    db = get_db()
    
    # Fetch all enrollments
    enrollments_query = db.collection('enrollments').stream()
    
    # --- Performance Optimization: Pre-fetch all related data ---
    students_map = {doc.id: doc.to_dict() for doc in db.collection('students').stream()}
    courses_map = {doc.id: doc.to_dict() for doc in db.collection('courses').stream()}
    
    enrollments = []
    for doc in enrollments_query:
        enrollment_data = doc.to_dict()
        enrollment_data['id'] = doc.id
        
        student_info = students_map.get(enrollment_data.get('student_id'))
        course_info = courses_map.get(enrollment_data.get('course_id'))
        
        if student_info and course_info:
            enrollment_data['student_name'] = student_info.get('name', 'N/A')
            enrollment_data['student_public_id'] = student_info.get('student_id', 'N/A')
            enrollment_data['course_name'] = course_info.get('course_name', 'N/A')
            enrollment_data['course_code'] = course_info.get('course_code', 'N/A')
            enrollments.append(enrollment_data)
            
    return render_template('admin/admin_enrollments_list.html', name=session['name'], enrollments=enrollments)

@app.route('/admin/enrollments/manage', methods=['POST'])
@admin_required
def admin_manage_enrollment():
    enrollment_id = request.form.get('enrollment_id')
    action = request.form.get('action')

    if not enrollment_id or action not in ['approve', 'reject', 'delete']:
        flash('คำขอไม่ถูกต้อง', 'danger')
        return redirect(url_for('admin_enrollments_list'))

    db = get_db()
    enrollment_ref = db.collection('enrollments').document(enrollment_id)
    
    try:
        if action == 'delete':
            enrollment_ref.delete()
            log_activity('admin', session.get('name'), 'ADMIN_DELETE_ENROLLMENT', {'enrollment_id': enrollment_id})
            flash('ลบการลงทะเบียนสำเร็จ', 'success')
        else:
            new_status = 'approved' if action == 'approve' else 'rejected'
            enrollment_ref.update({'status': new_status})
            log_activity('admin', session.get('name'), f'ADMIN_MANAGE_ENROLLMENT_{action.upper()}', {'enrollment_id': enrollment_id})
            flash(f'ดำเนินการ{"อนุมัติ" if action == "approve" else "ปฏิเสธ"}คำขอเรียบร้อยแล้ว', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return redirect(url_for('admin_enrollments_list'))

@app.route('/admin/enrollments/add', methods=['GET', 'POST'])
@admin_required
def admin_add_enrollment():
    db = get_db()
    if request.method == 'POST':
        student_id = request.form.get('student_id')
        course_id = request.form.get('course_id')

        if not student_id or not course_id:
            flash('กรุณาเลือกนักศึกษาและรายวิชา', 'danger')
            return redirect(request.url)

        try:
            existing_enrollment_query = db.collection('enrollments').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', student_id), firestore.FieldFilter('course_id', '==', course_id)])).limit(1).stream()
            if len(list(existing_enrollment_query)) > 0:
                flash('นักศึกษาคนนี้ลงทะเบียนในรายวิชานี้แล้ว', 'warning')
            else:
                db.collection('enrollments').add({'student_id': student_id, 'course_id': course_id, 'status': 'approved'})
                log_activity('admin', session.get('name'), 'ADMIN_ADD_ENROLLMENT', {'student_id': student_id, 'course_id': course_id})
                flash('ลงทะเบียนนักศึกษาในรายวิชาสำเร็จ', 'success')
                return redirect(url_for('admin_enrollments_list'))
        except Exception as e:
            flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    students = get_all_students()
    courses = get_all_courses()
    return render_template('admin/admin_add_enrollment.html', name=session['name'], students=students, courses=courses)

@app.route('/admin/attendance_report', methods=['GET'])
@admin_required
def admin_attendance_report():
    today = datetime.now()
    start_date = request.args.get('start_date', (today - timedelta(days=6)).strftime('%Y-%m-%d'))
    end_date = request.args.get('end_date', today.strftime('%Y-%m-%d'))
    selected_course_id = request.args.get('course_id')
    selected_teacher_id = request.args.get('teacher_id')

    db = get_db()
    
    # --- Build Query ---
    base_query = db.collection('attendance')
    
    # Filter by teacher first, which then filters courses
    if selected_teacher_id:
        courses_by_teacher_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', selected_teacher_id)).stream()
        course_ids_by_teacher = [doc.id for doc in courses_by_teacher_query]
        if not course_ids_by_teacher:
            course_ids_by_teacher = ['dummy-id-to-prevent-error']
        
        if selected_course_id and selected_course_id in course_ids_by_teacher:
             base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', selected_course_id))
        else:
             base_query = base_query.where(filter=firestore.FieldFilter('course_id', 'in', course_ids_by_teacher))
    elif selected_course_id:
        base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', selected_course_id))

    # Add date range filtering
    attendance_query = base_query.where(
        filter=firestore.FieldFilter('attendance_date', '>=', start_date)
    ).where(
        filter=firestore.FieldFilter('attendance_date', '<=', end_date)
    ).stream()
    
    processed_records = _fetch_and_process_attendance_for_report(db, attendance_query)

    # Group data for display and calculate summaries
    report_data = {}
    processed_records.sort(key=lambda x: (x['date'], x['course_code'], x['student_id']), reverse=True)

    for record in processed_records:
        date_key = record['date']
        course_key = f"{record['course_code']} - {record['course_name']}"
        
        if date_key not in report_data:
            report_data[date_key] = {
                'courses': {},
                'summary': {'Present': 0, 'Late': 0, 'Absent': 0, 'Excused': 0, 'Total': 0}
            }
        if course_key not in report_data[date_key]['courses']:
            report_data[date_key]['courses'][course_key] = {'course_id': record['course_id'], 'students': []}
        
        report_data[date_key]['courses'][course_key]['students'].append(record)

        # Update daily summary
        status = record.get('status')
        if status in report_data[date_key]['summary']:
            report_data[date_key]['summary'][status] += 1
        report_data[date_key]['summary']['Total'] += 1

    # Data for filters
    all_courses = get_all_courses()
    all_teachers = get_all_teachers()

    return render_template('admin/admin_attendance_report.html',
                           name=session['name'],
                           report_data=report_data,
                           start_date=start_date,
                           end_date=end_date,
                           selected_course_id=selected_course_id,
                           selected_teacher_id=selected_teacher_id,
                           all_courses=all_courses,
                           all_teachers=all_teachers)

@app.route('/admin/export_attendance_report', methods=['GET'])
@admin_required
def admin_export_attendance_report():
    start_date = request.args.get('start_date', (datetime.now() - timedelta(days=6)).strftime('%Y-%m-%d'))
    end_date = request.args.get('end_date', datetime.now().strftime('%Y-%m-%d'))
    selected_course_id = request.args.get('course_id')
    selected_teacher_id = request.args.get('teacher_id')

    db = get_db()
    base_query = db.collection('attendance')

    if selected_teacher_id:
        courses_by_teacher_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', selected_teacher_id)).stream()
        course_ids_by_teacher = [doc.id for doc in courses_by_teacher_query]
        if not course_ids_by_teacher: course_ids_by_teacher = ['dummy']
        if selected_course_id and selected_course_id in course_ids_by_teacher:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', selected_course_id))
        else:
            base_query = base_query.where(filter=firestore.FieldFilter('course_id', 'in', course_ids_by_teacher))
    elif selected_course_id:
        base_query = base_query.where(filter=firestore.FieldFilter('course_id', '==', selected_course_id))

    attendance_query = base_query.where(filter=firestore.FieldFilter('attendance_date', '>=', start_date)).where(filter=firestore.FieldFilter('attendance_date', '<=', end_date)).stream()
    
    records_to_export = _fetch_and_process_attendance_for_report(db, attendance_query)
    records_to_export.sort(key=lambda x: (x['date'], x['course_code'], x['student_id']))
    
    return export_records_to_excel(records_to_export, start_date, end_date)

@app.route('/admin/attendance/edit/<string:attendance_id>', methods=['GET', 'POST'])
@admin_required
def admin_edit_attendance_record(attendance_id):
    db = get_db()
    attendance_ref = db.collection('attendance').document(attendance_id)
    attendance_doc = attendance_ref.get()

    if not attendance_doc.exists:
        flash('ไม่พบข้อมูลการเข้าเรียน', 'danger')
        return redirect(url_for('admin_attendance_report'))

    record = attendance_doc.to_dict()
    record['id'] = attendance_doc.id

    course_doc = db.collection('courses').document(record['course_id']).get()
    course_name = course_doc.to_dict().get('course_name') if course_doc.exists else 'Unknown Course'

    student_query = db.collection('students').where('student_id', '==', record['student_id']).limit(1).stream()
    student_doc = next(student_query, None)
    student_name = student_doc.to_dict().get('name') if student_doc else 'Unknown Student'
    student_internal_id = student_doc.id if student_doc else None

    # --- Fetch enrollment stats for context ---
    enrollment_data = {}
    if student_internal_id:
        enrollment_query = db.collection('enrollments').where(filter=firestore.And([
            firestore.FieldFilter('student_id', '==', student_internal_id),
            firestore.FieldFilter('course_id', '==', record['course_id'])
        ])).limit(1).stream()
        enrollment_doc = next(enrollment_query, None)
        if enrollment_doc:
            enrollment_data = enrollment_doc.to_dict()

    if request.method == 'POST':
        new_status = request.form.get('status')
        new_time = request.form.get('attendance_time')
        if new_status not in ['Present', 'Late', 'Absent', 'Excused']:
            flash('สถานะที่เลือกไม่ถูกต้อง', 'danger')
        else:
            try:
                update_data = {'status': new_status}
                if new_time:
                    update_data['attendance_time'] = new_time

                attendance_ref.update(update_data)
                if student_internal_id:
                    _update_attendance_summary_and_eligibility(db, student_internal_id, record['course_id'])
                
                flash('แก้ไขสถานะการเข้าเรียนสำเร็จ', 'success')
                return redirect(url_for('admin_attendance_report'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาด: {e}', 'danger')

    return render_template('admin/admin_attendance_edit.html', name=session['name'], record=record, course_name=course_name, student_name=student_name, enrollment_data=enrollment_data, student_internal_id=student_internal_id)

@app.route('/admin/attendance/delete/<string:attendance_id>', methods=['POST'])
@admin_required
def admin_delete_attendance_record(attendance_id):
    db = get_db()
    attendance_ref = db.collection('attendance').document(attendance_id)
    attendance_doc = attendance_ref.get()

    if not attendance_doc.exists:
        flash('ไม่พบข้อมูลการเข้าเรียนที่จะลบ', 'danger')
        return redirect(url_for('admin_attendance_report'))

    record = attendance_doc.to_dict()
    student_query = db.collection('students').where('student_id', '==', record['student_id']).limit(1).stream()
    student_doc = next(student_query, None)
    student_internal_id = student_doc.id if student_doc else None

    try:
        attendance_ref.delete()
        if student_internal_id:
            _update_attendance_summary_and_eligibility(db, student_internal_id, record['course_id'])
        log_activity('admin', session.get('name'), 'ADMIN_DELETE_ATTENDANCE', {'attendance_id': attendance_id})
        flash('ลบข้อมูลการเข้าเรียนสำเร็จ', 'success')
    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการลบข้อมูล: {e}', 'danger')

    return redirect(url_for('admin_attendance_report'))

@app.route('/admin/manage_users')
@admin_required
def admin_manage_users():
    db = get_db()
    
    users = []
    
    # Fetch students
    students_query = db.collection('students').stream()
    for doc in students_query:
        student_data = doc.to_dict()
        student_data['id'] = doc.id
        student_data['role'] = 'student'
        users.append(student_data)
        
    # Fetch teachers
    teachers_query = db.collection('teachers').stream()
    for doc in teachers_query:
        teacher_data = doc.to_dict()
        teacher_data['id'] = doc.id
        teacher_data['role'] = 'teacher'
        users.append(teacher_data)
        
    # Sort users by name for consistent ordering
    users.sort(key=lambda x: x.get('name', '').lower())
    
    return render_template('admin/admin_manage_users.html', name=session['name'], users=users)

@app.route('/api/admin/manual_attendance_update', methods=['POST'])
@admin_required
def api_admin_manual_attendance_update():
    data = request.get_json()
    student_id = data.get('student_id') # This is the public student ID
    course_id = data.get('course_id')
    date = data.get('date')
    status = data.get('status')

    if not all([student_id, course_id, date, status]):
        return jsonify({'success': False, 'message': 'ข้อมูลไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        # Admin does not need course ownership check
        attendance_query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', student_id), firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('attendance_date', '==', date)])).limit(1).stream()
        
        existing_record_doc = next(attendance_query, None)
        current_time = datetime.now().strftime('%H:%M:%S')

        if existing_record_doc:
            record_ref = existing_record_doc.reference
            record_ref.update({'status': status, 'attendance_time': current_time})
            message = 'อัปเดตสถานะการเข้าเรียนสำเร็จแล้ว'
        else:
            db.collection('attendance').add({'student_id': student_id, 'course_id': course_id, 'attendance_date': date, 'attendance_time': current_time, 'status': status})
            message = 'บันทึกสถานะการเข้าเรียนสำเร็จแล้ว'
        
        log_activity('admin', session.get('name'), 'ADMIN_MANUAL_ATTENDANCE', {'student_id': student_id, 'course_id': course_id, 'status': status})
        
        # After updating, trigger the summary calculation
        student_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
        student_doc = next(student_query, None)
        if student_doc:
            student_internal_id = student_doc.id
            _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)
        else:
            print(f"Warning: Could not find internal ID for student {student_id} to update summary for admin edit.")

        # Send LINE Notification if status is Present or Late
        if status in ['Present', 'Late']:
            student_doc_for_notif = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
            student_data = next(student_doc_for_notif, None)
            if student_data:
                line_user_id = student_data.to_dict().get('parent_line_user_id')
                if line_user_id:
                    course_name = db.collection('courses').document(course_id).get().to_dict().get('course_name', 'N/A')
                    notif_message = f"\n✅ เข้าเรียนแล้ว (Admin)\nนักศึกษา: {student_data.to_dict().get('name')}\nรายวิชา: {course_name}\nสถานะ: {status}"
                    send_line_notification(line_user_id, notif_message)
        return jsonify({'success': True, 'message': message})
    except Exception as e:
        print(f"Error in admin attendance update: {e}")
        return jsonify({'success': False, 'message': f'เกิดข้อผิดพลาดในการบันทึก: {str(e)}'}), 500

# NEW ROUTE: Bulk Upload Students
@app.route('/admin/students/bulk_upload', methods=['GET', 'POST'])
@admin_required
def admin_bulk_upload_students():
    if request.method == 'POST':
        if 'file' not in request.files:
            flash('ไม่พบไฟล์ที่อัปโหลด', 'danger')
            return redirect(request.url)
        
        file = request.files['file']
        
        if file.filename == '':
            flash('ไม่ได้เลือกไฟล์', 'danger')
            return redirect(request.url)
        
        if file and file.filename.endswith('.csv'):
            db = get_db()
            batch = db.batch()
            added_count = 0
            skipped_count = 0
            
            try:
                stream = io.StringIO(file.stream.read().decode("UTF8"))
                csv_reader = csv.DictReader(stream)
                
                required_headers = ['student_id', 'name', 'password'] # Optional: 'phone', 'faculty', 'major', 'year'
                if not all(header in csv_reader.fieldnames for header in required_headers):
                    flash(f'ไฟล์ CSV ต้องมีคอลัมน์: {", ".join(required_headers)} (คอลัมน์ phone, faculty, major, year สามารถเว้นว่างได้)', 'danger')
                    return redirect(request.url)
                
                existing_student_ids = {doc.to_dict()['student_id'] for doc in db.collection('students').stream()}

                for row in csv_reader:
                    student_id = row.get('student_id', '').strip()
                    name = row.get('name', '').strip()
                    password = row.get('password', '').strip()
                    phone = row.get('phone', '').strip()
                    major = row.get('major', '').strip()
                    faculty = row.get('faculty', '').strip()
                    year = row.get('year', '').strip()

                    if not all([student_id, name, password]):
                        skipped_count += 1
                        continue

                    if student_id in existing_student_ids:
                        skipped_count += 1
                        continue
                    else:
                        hashed_password = generate_password_hash(password)
                        new_student_ref = db.collection('students').document()
                        batch.set(new_student_ref, {
                            'student_id': student_id,
                            'name': name,
                            'password': hashed_password,
                            'face_descriptors': [], # Use new data model: array of maps
                            'phone': phone,
                            'major': major,
                            'year': year,
                            'faculty': faculty
                        })
                        added_count += 1
                
                batch.commit()
                flash(f'อัปโหลดนักศึกษาสำเร็จ: เพิ่ม {added_count} คน, ข้าม {skipped_count} คน', 'success')
                return redirect(url_for('admin_dashboard'))

            except Exception as e:
                flash(f'เกิดข้อผิดพลาดในการประมวลผลไฟล์ CSV: {e}', 'danger')
        else:
            flash('กรุณาเลือกไฟล์ CSV', 'danger')
    
    return render_template('admin/admin_bulk_upload_students.html', name=session.get('name'))

@app.route('/api/students', methods=['GET'])
def get_students():
    db = get_db()
    students = get_all_students()
    return jsonify(students)

def export_records_to_excel(records, start_date, end_date):
    """Helper function to generate an Excel file from attendance records."""
    wb = Workbook()
    ws = wb.active
    ws.title = "รายงานการเข้าเรียน"

    header_font = Font(bold=True, color="FFFFFF")
    header_fill = PatternFill(start_color="4F46E5", end_color="4F46E5", fill_type="solid")
    thin_border = Border(left=Side(style='thin'), right=Side(style='thin'), top=Side(style='thin'), bottom=Side(style='thin'))
    center_aligned_text = Alignment(horizontal="center", vertical="center")

    headers = ["วันที่", "รหัสนักศึกษา", "ชื่อนักศึกษา", "รหัสวิชา", "ชื่อวิชา", "สถานะ", "เวลา"]
    ws.append(headers)
    
    for col_idx in range(1, len(headers) + 1):
        cell = ws.cell(row=1, column=col_idx)
        cell.font = header_font
        cell.fill = header_fill
        cell.alignment = center_aligned_text
        cell.border = thin_border

    for record in records:
        ws.append([record.get(key) for key in ['date', 'student_id', 'student_name', 'course_code', 'course_name', 'status', 'time']])
        for col_idx in range(1, len(headers) + 1):
            ws.cell(row=ws.max_row, column=col_idx).border = thin_border

    for col in ws.columns:
        max_length = 0
        column_letter = col[0].column_letter
        for cell in col:
            if cell.value is not None and len(str(cell.value)) > max_length:
                max_length = len(str(cell.value))
        adjusted_width = (max_length + 2)
        ws.column_dimensions[column_letter].width = adjusted_width

    excel_file = io.BytesIO()
    wb.save(excel_file)
    excel_file.seek(0)
    filename = f"รายงานการเข้าเรียน_{start_date}_ถึง_{end_date}.xlsx"
    return send_file(excel_file, mimetype='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet', as_attachment=True, download_name=filename)
# --- Database Initialization CLI Command ---
@app.cli.command('create-admin')
@click.argument('username')
@click.argument('password')
@click.argument('name')
def create_admin_command(username, password, name):
    """Creates a new admin user or updates the password if the user exists."""
    db = get_db()

    # Check if admin already exists
    existing_admin_query = db.collection('admins').where(filter=firestore.FieldFilter('username', '==', username)).limit(1).stream()
    admin_doc = next(existing_admin_query, None)

    hashed_password = generate_password_hash(password)

    if admin_doc:
        # Admin exists, update the password
        try:
            admin_ref = admin_doc.reference
            admin_ref.update({'password': hashed_password})
            print(f"✅ Admin user '{username}' password updated successfully.")
        except Exception as e:
            print(f"Error updating admin user password: {e}")
    else:
        # Admin does not exist, create a new one
        try:
            db.collection('admins').add({'username': username, 'name': name, 'password': hashed_password})
            print(f"✅ Admin user '{username}' created successfully.")
        except Exception as e:
            print(f"Error creating admin user: {e}")

@app.route('/api/live_checkin_recognize', methods=['POST'])
@teacher_required
def api_live_checkin_recognize():
    """
    Receives an image, identifies students, and marks their attendance in a single step.
    This is more efficient than the previous two-step process.
    """
    teacher_id = session['user_id']
    data = request.get_json()
    course_id = data.get('course_id')
    image_base64 = data.get('image_base64')

    if not all([course_id, image_base64]):
        return jsonify({'status': 'error', 'message': 'ข้อมูลไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        # 1. Authorization check
        course_doc = db.collection('courses').document(course_id).get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != teacher_id:
            return jsonify({'status': 'error', 'message': 'คุณไม่มีสิทธิ์สำหรับรายวิชานี้'}), 403

        course_data = course_doc.to_dict()

        # 2. Identify all students in the image
        identified_student_ids = _identify_student_from_image(image_base64, course_id, db)

        if not identified_student_ids:
            return jsonify({'status': 'not_found', 'message': 'ไม่พบใบหน้าที่ลงทะเบียนในภาพ'}), 200

        # 3. Determine attendance status based on time
        today_str = datetime.now().strftime('%Y-%m-%d')
        current_time_str = datetime.now().strftime('%H:%M:%S')
        course_start_time_str = course_data.get('start_time')
        
        status = 'Present' # Default status
        if course_start_time_str:
            try:
                # Combine today's date with the course start time to create a datetime object
                late_minutes = int(course_data.get('late_minutes', 30))
                course_start_datetime = datetime.strptime(f"{today_str} {course_start_time_str}", '%Y-%m-%d %H:%M')
                # Define the "late" threshold based on course settings
                late_threshold_datetime = course_start_datetime + timedelta(minutes=late_minutes)
                
                now = datetime.now()
                if now > late_threshold_datetime:
                    status = 'Late'
            except ValueError:
                print(f"Warning: Could not parse start_time '{course_start_time_str}' for course {course_id}. Defaulting to 'Present'.")
                status = 'Present'

        # 4. Process each identified student
        results = []

        for student_id in identified_student_ids:
            # Check if already checked in for today
            attendance_query = db.collection('attendance').where(filter=firestore.And([
                firestore.FieldFilter('student_id', '==', student_id), firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('attendance_date', '==', today_str)
            ])).limit(1).stream()

            if next(attendance_query, None):
                results.append({'student_id': student_id, 'status': 'already_checked_in', 'message': f'นักศึกษา {student_id} ได้เช็คชื่อไปแล้ว'})
            else:
                # Record the attendance with the determined status
                db.collection('attendance').add({'student_id': student_id, 'course_id': course_id, 'attendance_date': today_str, 'attendance_time': current_time_str, 'status': status})
                log_activity('teacher', session.get('name'), 'LIVE_CHECK_IN', {'student_id': student_id, 'course_id': course_id, 'status': status})
                
                # After recording, trigger the summary calculation
                student_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
                student_doc = next(student_query, None)
                if student_doc:
                    student_internal_id = student_doc.id
                    _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)
                    # Send LINE Notification
                    
                    line_user_id = student_doc.to_dict().get('parent_line_user_id')
                    if line_user_id:
                        course_name = course_data.get('course_name', 'N/A')
                        status_th = "มาเรียน" if status == "Present" else "มาสาย"
                        notif_message = f"\n✅ เข้าเรียนแล้ว\nนักศึกษา: {student_doc.to_dict().get('name')}\nรายวิชา: {course_name}\nสถานะ: {status_th}"
                        send_line_notification(line_user_id, notif_message)

                results.append({'student_id': student_id, 'status': 'success', 'message': f'เช็คชื่อ {student_id} สำเร็จ ({status})'})

        return jsonify({
            'status': 'processed',
            'results': results
        }), 200

    except Exception as e:
        print(f"Error in /api/live_checkin_recognize: {e}")
        return jsonify({'status': 'error', 'message': f'เกิดข้อผิดพลาดในเซิร์ฟเวอร์: {str(e)}'}), 500

@app.route('/api/student_self_checkin', methods=['POST'])
@student_required
def api_student_self_checkin():
    """Handles student self check-in, including recognition and security checks."""
    student_internal_id = session['user_id']
    data = request.get_json()
    course_id = data.get('course_id')
    image_base64 = data.get('image_base64')

    if not all([course_id, image_base64]):
        return jsonify({'status': 'error', 'message': 'ข้อมูลไม่ครบถ้วน'}), 400

    db = get_db()
    try:
        # 1. Get the logged-in student's public ID for verification
        student_doc = db.collection('students').document(student_internal_id).get()
        if not student_doc.exists:
            return jsonify({'status': 'error', 'message': 'ไม่พบข้อมูลผู้ใช้ของคุณ'}), 404
        
        logged_in_student_public_id = student_doc.to_dict().get('student_id')
        if not logged_in_student_public_id:
            return jsonify({'status': 'error', 'message': 'ข้อมูลผู้ใช้ของคุณไม่สมบูรณ์ (ไม่มีรหัสนักศึกษา)'}), 400

        # 2. Identify student from the image using the existing helper function
        identified_student_ids = _identify_student_from_image(image_base64, course_id, db)

        if not identified_student_ids:
            return jsonify({'status': 'not_found', 'message': 'ไม่พบใบหน้าที่ลงทะเบียนในภาพ กรุณาลองใหม่อีกครั้ง'}), 200
        
        if len(identified_student_ids) > 1:
            return jsonify({'status': 'multiple_faces', 'message': 'ตรวจพบหลายใบหน้าในภาพ กรุณาจัดตำแหน่งให้เห็นเพียงใบหน้าเดียว'}), 200

        identified_student_public_id = identified_student_ids[0]

        # 3. CRITICAL SECURITY CHECK: Verify the identified face belongs to the logged-in user
        if identified_student_public_id != logged_in_student_public_id:
            return jsonify({'status': 'mismatch', 'message': 'ใบหน้าที่ตรวจพบไม่ตรงกับผู้ใช้ที่เข้าสู่ระบบ'}), 403

        # 4. Determine attendance status based on time
        course_doc = db.collection('courses').document(course_id).get()
        course_data = course_doc.to_dict()
        today_str = datetime.now().strftime('%Y-%m-%d')
        current_time_str = datetime.now().strftime('%H:%M:%S')
        course_start_time_str = course_data.get('start_time')

        status = 'Present' # Default status
        if course_start_time_str:
            try:
                late_minutes = int(course_data.get('late_minutes', 30))
                course_start_datetime = datetime.strptime(f"{today_str} {course_start_time_str}", '%Y-%m-%d %H:%M')
                late_threshold_datetime = course_start_datetime + timedelta(minutes=late_minutes)
                now = datetime.now()
                if now > late_threshold_datetime:
                    status = 'Late'
            except ValueError:
                print(f"Warning: Could not parse start_time '{course_start_time_str}' for course {course_id}. Defaulting to 'Present'.")
                status = 'Present'

        # 5. Check if already checked in for today
        attendance_query = db.collection('attendance').where(filter=firestore.And([firestore.FieldFilter('student_id', '==', identified_student_public_id), firestore.FieldFilter('course_id', '==', course_id), firestore.FieldFilter('attendance_date', '==', today_str)])).limit(1).stream()

        if next(attendance_query, None):
            return jsonify({'status': 'already_checked_in', 'message': f'คุณได้เช็คชื่อสำหรับวิชานี้ไปแล้ว'}), 200

        # 6. Record the attendance
        db.collection('attendance').add({'student_id': identified_student_public_id, 'course_id': course_id, 'attendance_date': today_str, 'attendance_time': current_time_str, 'status': status})
        _update_attendance_summary_and_eligibility(db, student_internal_id, course_id)

        line_user_id = student_doc.to_dict().get('parent_line_user_id')
        if line_user_id:
            course_name = course_data.get('course_name', 'N/A')
            status_th = "มาเรียน" if status == "Present" else "มาสาย"
            notif_message = f"\n✅ เข้าเรียนแล้ว\nนักศึกษา: {student_doc.to_dict().get('name')}\nรายวิชา: {course_name}\nสถานะ: {status_th}"
            send_line_notification(line_user_id, notif_message)

        log_activity('student', session.get('name'), 'SELF_CHECK_IN', {'student_id': identified_student_public_id, 'course_id': course_id, 'status': status})
        status_th_flash = "มาเรียน" if status == "Present" else "มาสาย"
        return jsonify({'status': 'success', 'message': f'เช็คชื่อสำเร็จ! (สถานะ: {status_th_flash})'}), 200

    except Exception as e:
        print(f"Error in /api/student_self_checkin: {e}")
        return jsonify({'status': 'error', 'message': f'เกิดข้อผิดพลาดในเซิร์ฟเวอร์: {str(e)}'}), 500

if __name__ == '__main__':
    print("🚀 Starting Flask-SocketIO server...")
    # By explicitly setting reloader_type to 'stat', we avoid the 'watchdog'
    # reloader which can be overly sensitive to changes in the venv directory,
    # causing the server to restart in a loop.
    socketio.run(app, debug=True, allow_unsafe_werkzeug=True, reloader_type='stat')

@app.route('/teacher/daily_summary')
@teacher_required
def teacher_daily_summary():
    """
    Displays a student-centric daily attendance summary for all of a teacher's courses.
    """
    teacher_id = session['user_id']
    db = get_db()

    selected_date_str = request.args.get('date', datetime.now().strftime('%Y-%m-%d'))
    
    try:
        # 1. Get all courses for the teacher
        courses_query = db.collection('courses').where(filter=firestore.FieldFilter('teacher_id', '==', teacher_id)).stream()
        teacher_courses_map = {doc.id: doc.to_dict() for doc in courses_query}
        teacher_course_ids = list(teacher_courses_map.keys())

        student_attendance = {}

        if not teacher_course_ids:
            # If teacher has no courses, render with empty data
            return render_template('teacher/teacher_daily_summary.html', 
                                   name=session['name'], 
                                   student_attendance={}, 
                                   selected_date=selected_date_str)

        # 2. Get all attendance records for the teacher's courses on the selected date
        attendance_query = db.collection('attendance').where(
            filter=firestore.And([
                firestore.FieldFilter('course_id', 'in', teacher_course_ids),
                firestore.FieldFilter('attendance_date', '==', selected_date_str)
            ])
        ).stream()
        
        attendance_records = list(attendance_query)

        if attendance_records:
            # 3. Bulk fetch student details
            student_public_ids = {rec.to_dict()['student_id'] for rec in attendance_records}
            students_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', 'in', list(student_public_ids))).stream()
            students_map = {s.to_dict()['student_id']: s.to_dict() for s in students_query}

            # 4. Group attendance records by student
            for record_doc in attendance_records:
                record = record_doc.to_dict()
                student_public_id = record['student_id']
                student_info = students_map.get(student_public_id)
                course_info = teacher_courses_map.get(record['course_id'])

                if student_info and course_info:
                    if student_public_id not in student_attendance:
                        student_attendance[student_public_id] = {
                            'name': student_info.get('name', 'N/A'),
                            'records': []
                        }
                    
                    student_attendance[student_public_id]['records'].append({**record, **course_info})

        return render_template('teacher/teacher_daily_summary.html', name=session['name'], student_attendance=student_attendance, selected_date=selected_date_str)

    except Exception as e:
        flash(f'เกิดข้อผิดพลาดในการดึงข้อมูลสรุปรายวัน: {e}', 'danger')
        return redirect(url_for('teacher_dashboard'))

@app.route('/admin/add_student', methods=['GET', 'POST'])
@admin_required
def add_student():
    if request.method == 'POST':
        student_id = request.form['student_id'].strip()
        name = request.form['name'].strip()
        password = request.form['password'].strip()
        phone = request.form.get('phone', '').strip()
        major = request.form.get('major', '').strip()
        faculty = request.form.get('faculty', '').strip()
        year = request.form.get('year', '').strip()
        parent_line_user_id = request.form.get('parent_line_user_id', '').strip()

        if not all([student_id, name, password]):
            flash('กรุณากรอกข้อมูลให้ครบถ้วน', 'danger')
        else:
            db = get_db()
            existing_student_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', student_id)).limit(1).stream()
            if len(list(existing_student_query)) > 0:
                flash('รหัสนักศึกษานี้มีอยู่ในระบบแล้ว', 'danger')
            else:
                hashed_password = generate_password_hash(password)
                try:
                    db.collection('students').add({
                        'student_id': student_id,
                        'name': name,
                        'password': hashed_password,
                        'face_descriptors': [], # Use new data model
                        'phone': phone,
                        'major': major,
                        'year': year,
                        'faculty': faculty,
                        'parent_line_user_id': parent_line_user_id,
                        'parent_line_token': '' # Deprecated, can be removed later
                    })
                    log_activity('admin', session.get('name'), 'ADMIN_ADD_STUDENT', {'student_id': student_id, 'name': name})
                    flash('เพิ่มนักศึกษาสำเร็จ!', 'success')
                    return redirect(url_for('admin_dashboard'))
                except Exception as e:
                    flash(f'เกิดข้อผิดพลาดในการเพิ่มนักศึกษา: {e}', 'danger')
    return render_template('admin/add_student.html', name=session['name'])

@app.route('/admin/edit_student/<string:student_internal_id>', methods=['GET', 'POST'])
@admin_required
def edit_student(student_internal_id):
    db = get_db()
    student_ref = db.collection('students').document(student_internal_id)
    student_doc = student_ref.get()

    if not student_doc.exists:
        flash('ไม่พบนักศึกษา', 'danger')
        return redirect(url_for('admin_dashboard'))
    
    student = student_doc.to_dict()
    student['id'] = student_doc.id

    if request.method == 'POST':
        new_student_id = request.form['student_id'].strip()
        new_name = request.form['name'].strip()
        new_password = request.form['password'].strip()
        phone = request.form.get('phone', '').strip()
        major = request.form.get('major', '').strip()
        faculty = request.form.get('faculty', '').strip()
        year = request.form.get('year', '').strip()
        parent_line_user_id = request.form.get('parent_line_user_id', '').strip()

        if not all([new_student_id, new_name]):
            flash('กรุณากรอกรหัสนักศึกษาและชื่อ', 'danger')
        else:
            if new_student_id != student['student_id']:
                existing_student_with_new_id_query = db.collection('students').where(filter=firestore.FieldFilter('student_id', '==', new_student_id)).limit(1).stream()
                existing_student_with_new_id = next(existing_student_with_new_id_query, None)
                if existing_student_with_new_id and existing_student_with_new_id.id != student_internal_id:
                    flash('รหัสนักศึกษานี้มีอยู่ในระบบแล้ว', 'danger')
                    return render_template('admin/edit_student.html', student=student, name=session['name'])

            try:
                update_data = {
                    'student_id': new_student_id,
                    'name': new_name,
                    'phone': phone,
                    'major': major,
                    'year': year,
                    'faculty': faculty,
                    'parent_line_user_id': parent_line_user_id,
                    'parent_line_token': '' # Deprecated, can be removed later
                }
                if new_password:
                    hashed_password = generate_password_hash(new_password)
                    update_data['password'] = hashed_password
                
                student_ref.update(update_data)
                log_activity('admin', session.get('name'), 'ADMIN_EDIT_STUDENT', {'student_internal_id': student_internal_id, 'new_name': new_name})
                flash('แก้ไขข้อมูลนักศึกษาสำเร็จ!', 'success')
                return redirect(url_for('admin_dashboard'))
            except Exception as e:
                flash(f'เกิดข้อผิดพลาดในการแก้ไขข้อมูลนักศึกษา: {e}', 'danger')
    
    return render_template('admin/edit_student.html', student=student, name=session['name'])