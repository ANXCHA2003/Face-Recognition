# This file only contains functions and should not have global imports
# of heavy libraries to ensure fast deployment analysis.
from firebase_admin import firestore

def identify_student_from_image(image_base64: str, course_id: str, db: firestore.Client):
    """
    Identifies a student from a base64 encoded image.
    This function uses lazy loading for all heavy libraries to prevent
    deployment timeouts.
    """
    # --- Lazy Loading of heavy libraries ---
    # This is the most critical part to solve the timeout issue.
    import base64
    import io
    import numpy as np
    from PIL import Image
    import face_recognition
    # --- End of Lazy Loading ---

    # 1. Decode the image and prepare it for face_recognition
    try:
        if ',' in image_base64:
            _header, encoded = image_base64.split(",", 1)
        else:
            encoded = image_base64
            
        image_data = base64.b64decode(encoded)
        image = Image.open(io.BytesIO(image_data))
        # Convert to RGB, which is what face_recognition expects
        unknown_image = np.array(image.convert('RGB'))
    except Exception as e:
        # Log the error but don't crash the function
        print(f"Error decoding or processing image: {e}")
        return None

    # 2. Find all faces in the uploaded image and create encodings
    unknown_encodings = face_recognition.face_encodings(unknown_image)

    if not unknown_encodings:
        return None

    # 3. Fetch face descriptors of approved, enrolled students for this course
    known_face_encodings = []
    known_student_ids = []

    try:
        # Get internal student IDs from the 'enrollments' collection
        enrollments_query = db.collection('enrollments').where(
            filter=firestore.FieldFilter('course_id', '==', course_id)
        ).where(
            filter=firestore.FieldFilter('status', '==', 'approved')
        ).stream()
        
        enrolled_student_internal_ids = [enrollment.to_dict()['student_id'] for enrollment in enrollments_query]

        if not enrolled_student_internal_ids:
            return None

        # Fetch student details in chunks to handle Firestore's 'in' query limit (30)
        for i in range(0, len(enrolled_student_internal_ids), 30):
            chunk = enrolled_student_internal_ids[i:i+30]
            if not chunk:
                continue
            
            student_refs = [db.collection('students').document(sid) for sid in chunk]
            students_query = db.collection('students').where(filter=firestore.FieldFilter('__name__', 'in', student_refs)).stream()

            for student_doc in students_query:
                student_data = student_doc.to_dict()
                if student_data and student_data.get('face_descriptor') and student_data.get('student_id'):
                    known_face_encodings.append(np.array(student_data['face_descriptor']))
                    known_student_ids.append(student_data['student_id'])
    except Exception as e:
        print(f"Error fetching student data from Firestore: {e}")
        return None

    if not known_face_encodings:
        return None

    # 4. Compare the found face with the known faces
    unknown_encoding = unknown_encodings[0]
    matches = face_recognition.compare_faces(known_face_encodings, unknown_encoding, tolerance=0.5)

    try:
        first_match_index = matches.index(True)
        return known_student_ids[first_match_index]
    except ValueError:
        return None