import os
import logging
import firebase_admin
from firebase_admin import firestore
from flask import Flask, request, jsonify

# Initialize Flask app
app = Flask(__name__)

# Initialize Firebase Admin SDK
# Cloud Run uses the service account associated with the instance by default.
try:
    firebase_admin.initialize_app()
    db = firestore.client()
    logging.info("Firebase App initialized successfully.")
except Exception as e:
    logging.critical(f"Failed to initialize Firebase App: {e}")
    db = None

def _identify_student_from_image(image_base64, course_id):
    """
    Identifies a student from a base64 encoded image.
    This function contains the core, CPU-intensive logic.
    """
    # Lazy import heavy libraries only when the function is called
    import base64
    import io
    import numpy as np
    from PIL import Image
    import face_recognition

    if not db:
        raise ConnectionError("Firestore client is not available.")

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
        logging.error(f"Error decoding or processing image: {e}")
        return None

    # 2. Find face encodings in the unknown image
    unknown_encodings = face_recognition.face_encodings(unknown_image)
    if not unknown_encodings:
        logging.info("No faces found in the provided image.")
        return None

    # 3. Fetch known face descriptors from Firestore
    known_face_encodings = []
    known_student_ids = []
    try:
        enrollments_query = db.collection('enrollments').where(
            filter=firestore.FieldFilter('course_id', '==', course_id)
        ).where(
            filter=firestore.FieldFilter('status', '==', 'approved')
        ).stream()
        
        enrolled_student_internal_ids = [enrollment.to_dict()['student_id'] for enrollment in enrollments_query]

        if not enrolled_student_internal_ids:
            logging.info(f"No approved students found for course {course_id}.")
            return None

        for i in range(0, len(enrolled_student_internal_ids), 30):
            chunk = enrolled_student_internal_ids[i:i+30]
            if not chunk: continue

            # The 'in' query expects a list of document ID strings, not DocumentReference objects.
            # We use firestore.FieldFilter('__name__', 'in', chunk) to query by document ID.
            students_query = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', chunk)).stream()
            for student_doc in students_query:
                student_data = student_doc.to_dict()
                if student_data and student_data.get('face_descriptor') and student_data.get('student_id'):
                    known_face_encodings.append(np.array(student_data['face_descriptor']))
                    known_student_ids.append(student_data['student_id'])
    except Exception as e:
        logging.error(f"Error fetching student data from Firestore: {e}")
        return None

    if not known_face_encodings:
        logging.info(f"No students with face descriptors found for course {course_id}.")
        return None

    # 4. Compare faces
    unknown_encoding = unknown_encodings[0]
    matches = face_recognition.compare_faces(known_face_encodings, unknown_encoding, tolerance=0.5)

    try:
        first_match_index = matches.index(True)
        identified_student_id = known_student_ids[first_match_index]
        logging.info(f"Match found: {identified_student_id}")
        return identified_student_id
    except ValueError:
        logging.info("No match found.")
        return None

@app.route("/", methods=["POST"])
def recognize_face():
    """Main endpoint to handle face recognition requests."""
    data = request.get_json()
    if not data:
        return jsonify({"error": "Invalid JSON"}), 400
    
    image_base64 = data.get("image_base64")
    course_id = data.get("course_id")

    if not all([image_base64, course_id]):
        return jsonify({"error": "Missing 'image_base64' or 'course_id'"}), 400

    student_id = _identify_student_from_image(image_base64, course_id)
    return jsonify({"student_id": student_id}), 200

if __name__ == "__main__":
    app.run(debug=True, host="0.0.0.0", port=int(os.environ.get("PORT", 8080)))
