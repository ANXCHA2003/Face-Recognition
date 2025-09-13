document.addEventListener('DOMContentLoaded', () => {

    // --- 1. Setup and Element References ---
    const videoElement = document.getElementById('video');
    const canvasElement = document.getElementById('canvas');
    const statusOverlay = document.getElementById('status-overlay');
    const courseTitleElement = document.getElementById('course-title');

    // Initialize Firebase Services
    const auth = firebase.auth();
    const functions = firebase.functions();
    const db = firebase.firestore();

    let courseId = null;
    let isProcessing = false; // A flag to prevent sending multiple requests at once

    // --- 2. Get Course ID from URL and Fetch Course Details ---
    function getCourseDetails() {
        const pathParts = window.location.pathname.split('/');
        // Assumes URL is like /teacher/live_checkin/COURSE_ID
        courseId = pathParts[pathParts.length - 1];

        if (!courseId) {
            statusOverlay.textContent = '❌ Error: Course ID not found in URL!';
            statusOverlay.style.backgroundColor = 'red';
            return;
        }

        // Fetch the course name to display it in the title
        db.collection('courses').doc(courseId).get().then(doc => {
            if (doc.exists) {
                courseTitleElement.textContent = `Live Check-in: ${doc.data().course_code} - ${doc.data().name}`;
            } else {
                courseTitleElement.textContent = 'Course Not Found';
            }
        });
    }

    // --- 3. Initialize the Camera ---
    async function setupCamera() {
        try {
            const stream = await navigator.mediaDevices.getUserMedia({
                video: { width: 640, height: 480 },
                audio: false
            });
            videoElement.srcObject = stream;
            videoElement.onloadedmetadata = () => {
                statusOverlay.textContent = 'System ready for check-in';
                // Start the automatic check-in process after the camera is ready
                setInterval(checkFaceAndMarkAttendance, 3000); // Check every 3 seconds
            };
        } catch (err) {
            console.error("Error accessing camera: ", err);
            statusOverlay.textContent = '❌ Camera access denied or unavailable.';
            statusOverlay.style.backgroundColor = 'red';
        }
    }

    // --- 4. The Core Check-in Function (หัวใจของหน้า) ---
    async function checkFaceAndMarkAttendance() {
        // Don't run if the course ID isn't set or if a request is already in progress
        if (!courseId || isProcessing) {
            return;
        }

        isProcessing = true;
        statusOverlay.textContent = 'กำลังประมวลผล...';

        // Set canvas dimensions to match the video
        canvasElement.width = videoElement.videoWidth;
        canvasElement.height = videoElement.videoHeight;

        // Draw the current video frame onto the hidden canvas
        const context = canvasElement.getContext('2d');
        context.drawImage(videoElement, 0, 0, canvasElement.width, canvasElement.height);

        // Convert the canvas image to a Base64 string
        const imageBase64 = canvasElement.toDataURL('image/jpeg').split(',')[1];

        try {
            // **จุดสำคัญ:** เรียกใช้ Firebase Function ชื่อ 'mark_attendance_by_face'
            const markAttendance = functions.httpsCallable('mark_attendance_by_face');
            const result = await markAttendance({
                course_id: courseId,      // <-- CRITICAL: Sending the course_id
                image_base64: imageBase64 // <-- Sending the image
            });

            // Display a success message from the backend
            statusOverlay.textContent = `✅ ${result.data.message}`;
            statusOverlay.style.backgroundColor = '#28a745';

        } catch (error) {
            // Provide more specific feedback to the teacher based on the error code
            let userMessage = error.message;
            if (error.code === 'functions/not-found') {
                userMessage = "ไม่พบนักศึกษาที่ลงทะเบียนใบหน้าไว้ในภาพ";
            } else if (error.code === 'functions/failed-precondition') {
                userMessage = "นักศึกษาที่ตรวจพบยังไม่ได้ลงทะเบียนเรียนในวิชานี้";
            }
            statusOverlay.textContent = `❌ ${userMessage}`;
            statusOverlay.style.backgroundColor = '#dc3545';
            console.error('Function call failed:', error);
        } finally {
            // After a short delay, reset the status and allow the next check
            setTimeout(() => {
                isProcessing = false;
                statusOverlay.textContent = 'ระบบพร้อมเช็คชื่อ';
                statusOverlay.style.backgroundColor = 'rgba(0, 0, 0, 0.7)';
            }, 2000);
        }
    }

    // --- 5. Start the Application ---
    auth.onAuthStateChanged(user => {
        if (user) {
            getCourseDetails();
            setupCamera();
        } else {
            window.location.href = '/login'; // Redirect if not logged in
        }
    });
});