# main.py
import logging
from datetime import datetime, timezone, timedelta
from flask import Flask, request, jsonify
from google.api_core import exceptions as google_exceptions

import firebase_admin
from firebase_admin import auth, firestore

# Lazily import the face recognition service inside the route handler
# to avoid long cold start times
def get_face_recognition_service():
    """
    Lazily imports the face recognition service module.
    This is a CRITICAL optimization for serverless environments.
    """
    import face_recognition_service
    return face_recognition_service

# Initialize Flask app
app = Flask(__name__)

# Initialize Firebase Admin SDK
# Check if the app is already initialized to avoid re-initialization in test environments
if not firebase_admin._apps:
    try:
        firebase_admin.initialize_app()
    except ValueError as e:
        logging.error(f"Firebase initialization failed: {e}")

db = firestore.client()

@app.route('/mark_attendance', methods=['POST'])
def mark_attendance():
    """
    Receives an image and course_id, identifies a student via a recognition service,
    and marks their attendance in the specified course.
    """
    # 1. --- AUTHENTICATION & AUTHORIZATION ---
    id_token = request.headers.get('Authorization', '').split('Bearer ')[-1]
    if not id_token:
        return jsonify({"error": "Unauthorized: Missing Firebase ID Token"}), 401

    try:
        decoded_token = auth.verify_id_token(id_token)
        caller_uid = decoded_token['uid']
        logging.info(f"Request from authenticated user: {caller_uid}")
    except (auth.InvalidIdTokenError, ValueError) as e:
        logging.error(f"Invalid ID Token: {e}")
        return jsonify({"error": "Unauthorized: Invalid Firebase ID Token"}), 401

    try:
        # Get data from JSON body
        request_data = request.json
        if not request_data:
            return jsonify({"error": "Invalid request: Missing JSON body"}), 400

        course_id = request_data.get("course_id")
        image_base64 = request_data.get("image_base64")

        if not all([course_id, image_base64]):
            return jsonify({"error": "Incomplete request: The Course ID or image data is missing."}), 400

        # --- Authorization Check: Verify the caller is the teacher for the course ---
        course_ref = db.collection('courses').document(course_id)
        course_doc = course_ref.get()
        if not course_doc.exists or course_doc.to_dict().get('teacher_id') != caller_uid:
            logging.warning(f"Authorization failed: User {caller_uid} tried to access course {course_id}.")
            return jsonify({"error": "Forbidden: You are not the teacher for this course."}), 403

        # 2. --- FACE RECOGNITION LOGIC ---
        face_recognition_service = get_face_recognition_service()
        
        try:
            identified_student_public_id = face_recognition_service.identify_student_from_image(
                image_base64,
                course_id,
                db
            )
        except Exception as e:
            logging.critical(f"An unexpected error occurred in face_recognition_service: {e}", exc_info=True)
            return jsonify({
                "error": "เกิดข้อผิดพลาดร้ายแรงในระบบจดจำใบหน้า กรุณาติดต่อผู้ดูแลระบบเพื่อตรวจสอบ Log"
            }), 500

        if not identified_student_public_id:
            logging.error("Face recognition failed to identify a student from the provided image.")
            return jsonify({"error": "ไม่พบใบหน้าที่รู้จักในรูปภาพ"}), 404

        logging.info(f"Face recognized. Public ID: {identified_student_public_id}")

        # --- Find student details from their public ID ---
        students_query = db.collection("students").where(filter=firestore.FieldFilter("student_id", "==", identified_student_public_id)).limit(1).stream()
        student_doc = next(students_query, None)

        if not student_doc or not student_doc.exists:
            logging.error(f"Could not find a student document in 'students' collection with student_id == {identified_student_public_id}")
            return jsonify({
                "error": f"ข้อมูลไม่สอดคล้องกัน: ระบบจดจำใบหน้าของนักศึกษา ({identified_student_public_id}) ได้ แต่ไม่พบข้อมูลในฐานข้อมูล"
            }), 404
        
        student_data = student_doc.to_dict()
        student_name = student_data.get("name", identified_student_public_id)
        
        # 3. Create attendance data in Firestore (Atomically)
        th_timezone = timezone(timedelta(hours=7))
        now_in_thailand = datetime.now(th_timezone)
        today_str = now_in_thailand.strftime('%Y-%m-%d')
        attendance_time_str = now_in_thailand.strftime('%H:%M:%S')

        attendance_doc_id = f"{course_id}_{identified_student_public_id}_{today_str}"
        attendance_ref = db.collection("attendance").document(attendance_doc_id)

        attendance_data = {
            "course_id": course_id,
            "student_id": identified_student_public_id,
            "student_name": student_name,
            "attendance_date": today_str,
            "attendance_time": attendance_time_str,
            "timestamp": firestore.SERVER_TIMESTAMP,
            "status": "present"
        }

        # Use .create() for an atomic "create if not exists" operation
        try:
            attendance_ref.create(attendance_data)
            logging.info(f"Successfully marked attendance for student '{student_name}' ({identified_student_public_id}).")
            return jsonify({
                "status": "success", 
                "message": f"เช็คชื่อนักศึกษา {student_name} ({identified_student_public_id}) สำเร็จ",
                "student_id": identified_student_public_id
            }), 200
        except google_exceptions.Conflict:
            logging.warning(f"Attendance for student '{student_name}' ({identified_student_public_id}) on {today_str} already exists.")
            return jsonify({
                "status": "already_checked_in", 
                "message": f"นักศึกษา {student_name} ({identified_student_public_id}) ได้เช็คชื่อไปแล้ว",
                "student_id": identified_student_public_id
            }), 409

    except Exception as e:
        logging.error(f"An unexpected error occurred: {e}", exc_info=True)
        return jsonify({"error": f"Internal Server Error: {e}"}), 500

if __name__ == '__main__':
    # This block is for local development only
    app.run(host='127.0.0.1', port=5000)
