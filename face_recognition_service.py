import face_recognition
import numpy as np
import base64
from io import BytesIO
from PIL import Image
from firebase_admin import firestore

def identify_student_from_image(image_base64: str, course_id: str, db: firestore.Client) -> str | None:
    """
    Identifies a student from a base64 encoded image by only comparing against
    students enrolled in the specified course.

    Args:
        image_base64: The base64 encoded string of the image.
        course_id: The ID of the course to check against.
        db: An initialized Firestore client instance.

    Returns:
        The student's UID if a match is found, otherwise None.
    """
    # 1. Get IDs of students enrolled in the specified course.
    enrollments_ref = db.collection("enrollments").where("course_id", "==", course_id).where("status", "==", "approved").stream()
    enrolled_student_ids = [enrollment.get("student_id") for enrollment in enrollments_ref]

    if not enrolled_student_ids:
        print(f"No approved students found for course {course_id}.")
        return None

    # 2. Fetch face encodings for only those enrolled students.
    # Note: Firestore 'in' queries are limited to 30 elements per query.
    # For larger classes, this would need to be batched into multiple queries.
    if len(enrolled_student_ids) > 30:
        print(f"Warning: Course {course_id} has more than 30 students. Recognition will be limited to the first 30.")

    known_face_encodings = []
    known_student_ids = []
    users_ref = db.collection('users').where(firestore.FieldPath.document_id(), 'in', enrolled_student_ids[:30]).stream()
    for user in users_ref:
        user_data = user.to_dict()
        face_encoding = user_data.get('face_encoding')
        if face_encoding:
            known_face_encodings.append(np.array(face_encoding))
            known_student_ids.append(user.id)

    if not known_face_encodings:
        print(f"No students in course {course_id} have enrolled face data.")
        return None

    # 3. Decode the incoming image and find faces in it.
    try:
        image_data = base64.b64decode(image_base64)
        image = Image.open(BytesIO(image_data)).convert('RGB')
        unknown_image_np = np.array(image)

        # Use the more efficient 'cnn' model if a GPU is available in the environment,
        # otherwise 'hog' is better for CPU.
        unknown_face_locations = face_recognition.face_locations(unknown_image_np, model="hog")
        if not unknown_face_locations:
            return None  # No faces found in the image

        unknown_face_encodings = face_recognition.face_encodings(unknown_image_np, known_face_locations=unknown_face_locations)

        # 4. Compare the first found face with all known faces for this course.
        # A lower tolerance (e.g., 0.5) is stricter. 0.6 is the default.
        matches = face_recognition.compare_faces(known_face_encodings, unknown_face_encodings[0], tolerance=0.5)

        if True in matches:
            first_match_index = matches.index(True)
            identified_student_id = known_student_ids[first_match_index]
            print(f"Match found: {identified_student_id}")
            return identified_student_id

    except Exception as e:
        print(f"An error occurred during face recognition: {e}")
        return None

    return None  # No match found