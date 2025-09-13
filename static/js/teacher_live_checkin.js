document.addEventListener('DOMContentLoaded', () => {
    // --- Element References ---
    const video = document.getElementById('video');
    const overlay = document.getElementById('overlay');
    const loader = document.getElementById('loader');
    const videoContainer = document.getElementById('video-container');
    const eventLog = document.getElementById('event-log');
    const rosterCounter = document.getElementById('roster-counter');
    const container = document.getElementById('live-checkin-container');
    const startCameraBtn = document.getElementById('start-camera-btn');
    const stopCameraBtn = document.getElementById('stop-camera-btn');

    // --- Data from Flask (via data-* attributes) ---
    const studentRoster = JSON.parse(container.dataset.studentRoster);
    const totalStudents = parseInt(container.dataset.totalStudents, 10);
    const courseId = container.dataset.courseId;
    const firebaseConfig = JSON.parse(container.dataset.firebaseConfig);

    // --- Client-side State ---
    const studentNameMap = new Map(studentRoster.map(s => [s.student_id, s.name]));
    const checkedInStudents = new Set();
    const processingStudentIds = new Set(); // Tracks students being manually checked in to prevent duplicate clicks.
    let isProcessing = false; // Flag to prevent multiple simultaneous recognition requests
    let videoStream = null;
    let detectionInterval = null;
    const todayString = new Date().toISOString().split('T')[0];
    // Initialize Firebase
    if (!firebase.apps.length) {
        firebase.initializeApp(firebaseConfig);
    }
    const db = firebase.firestore();

    // --- Main Application Flow ---
    function initialize() {
        if (totalStudents === 0) {
            handleNoEnrolledFaces();
            return;
        }
        startVideoAndDetection(); // Automatically start the camera and detection process on page load.
    }
    function handleNoEnrolledFaces() {
        loader.innerHTML = `
            <div class="text-center text-warning p-3">
                <i class="fas fa-exclamation-triangle fa-3x mb-3"></i>
                <p class="h5">ไม่สามารถเริ่มการเช็คชื่อได้</p>
                <p>ไม่มีนักศึกษาที่ลงทะเบียนใบหน้าในรายวิชานี้</p>
            </div>
        `;
    }

    async function startVideoAndDetection() {
        startCameraBtn.disabled = true;

        // --- Pre-flight checks for browser compatibility and security ---
        if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
            console.error("getUserMedia is not supported by this browser.");
            loader.innerHTML = `
                <div class="text-center text-danger p-3">
                    <i class="fas fa-exclamation-circle fa-3x mb-3"></i>
                    <p class="h5">เบราว์เซอร์ไม่รองรับ</p>
                    <p>ฟังก์ชันกล้องไม่สามารถใช้งานได้ในเบราว์เซอร์นี้ กรุณาลองใช้ Chrome หรือ Firefox เวอร์ชันล่าสุด</p>
                </div>
            `;
            return;
        }

        if (window.location.protocol !== 'https:' && window.location.hostname !== 'localhost' && window.location.hostname !== '127.0.0.1') {
            console.error("Camera access requires a secure context (HTTPS).");
            loader.innerHTML = `
                 <div class="text-center text-danger p-3">
                     <i class="fas fa-lock fa-3x mb-3"></i>
                     <p class="h5">การเชื่อมต่อไม่ปลอดภัย</p>
                     <p>การเข้าถึงกล้องต้องการการเชื่อมต่อแบบ HTTPS กรุณาตรวจสอบ URL ของคุณ</p>
                 </div>
             `;
            return;
        }

        try {
            videoStream = await navigator.mediaDevices.getUserMedia({ video: { facingMode: 'user' } });
            video.srcObject = videoStream;
            await video.play();
        } catch (err) {
            console.error("Error accessing webcam or playing video:", err);
            let messageHTML;
            if (err.name === "NotAllowedError" || err.name === "PermissionDeniedError") {
                messageHTML = `
                 <div class="text-center text-warning p-3">
                     <i class="fas fa-hand-paper fa-3x mb-3"></i>
                     <p class="h5">คุณปฏิเสธการเข้าถึงกล้อง</p>
                     <p>หากต้องการใช้งาน กรุณารีเฟรชหน้าและกด "Allow" หรือ "อนุญาต" หรือตรวจสอบการตั้งค่าของเบราว์เซอร์</p>
                 </div>
                 `;
            } else if (err.name === 'NotFoundError' || err.name === 'DevicesNotFoundError') {
                messageHTML = `
                 <div class="text-center text-danger p-3">
                     <i class="fas fa-camera-retro fa-3x mb-3"></i>
                     <p class="h5">ไม่พบกล้อง</p>
                     <p>ไม่พบอุปกรณ์กล้องในเครื่องของคุณ หรืออาจมีโปรแกรมอื่นใช้งานอยู่</p>
                 </div>
                 `;
            } else {
                messageHTML = `
                 <div class="text-center text-danger p-3">
                     <i class="fas fa-video-slash fa-3x mb-3"></i>
                     <p class="h5">ไม่สามารถเข้าถึงกล้องได้</p>
                     <p>กรุณาตรวจสอบว่ามีโปรแกรมอื่นใช้กล้องอยู่หรือไม่ และลองรีสตาร์ทเบราว์เซอร์</p>
                     <small class="text-muted">Error: ${err.name}</small>
                 </div>
                 `;
            }
            loader.innerHTML = messageHTML;
            // Reset button state on failure
            startCameraBtn.disabled = false;
            stopCameraBtn.style.display = 'none';
            startCameraBtn.style.display = 'inline-block';
            return;
        }

        loader.style.display = 'none';
        videoContainer.style.display = 'block';
        startCameraBtn.style.display = 'none';
        stopCameraBtn.style.display = 'inline-block';

        if (detectionInterval) clearInterval(detectionInterval); // Clear any previous interval
        // New logic: Send frames to the backend for processing
        detectionInterval = setInterval(captureAndRecognize, 2000); // Check every 2 seconds
    }

    function stopVideo() {
        if (detectionInterval) {
            clearInterval(detectionInterval);
            detectionInterval = null;
        }
        if (videoStream) {
            videoStream.getTracks().forEach(track => track.stop());
            videoStream = null;
        }
        video.srcObject = null;

        // Reset UI
        videoContainer.style.display = 'none';
        loader.innerHTML = `
            <div class="text-center p-3">
                <i class="fas fa-video-slash fa-3x mb-3"></i>
                <p class="h5">กล้องหยุดทำงาน</p>
                <p>กด "เริ่มกล้อง" เพื่อเช็คชื่ออีกครั้ง</p>
            </div>
        `;
        loader.style.display = 'flex';
        startCameraBtn.style.display = 'inline-block';
        stopCameraBtn.style.display = 'none';
        startCameraBtn.disabled = false;
        overlay.getContext('2d').clearRect(0, 0, overlay.width, overlay.height);
        logEvent('กล้องหยุดทำงาน', 'info');
    }

    function logEvent(message, type = 'info') {
        const li = document.createElement('li');
        const iconMap = {
            success: 'fa-check-circle text-success',
            info: 'fa-info-circle text-info',
            warning: 'fa-exclamation-triangle text-warning',
            danger: 'fa-times-circle text-danger',
            primary: 'fa-spinner fa-spin'
        };
        li.className = 'mb-1';
        li.innerHTML = `<i class="fas ${iconMap[type]} me-2"></i> ${message}`;
        eventLog.prepend(li);
        if (eventLog.children.length > 5) {
            eventLog.lastChild.remove();
        }
    }

    function updateRoster(studentId, status, studentName, timestamp) {
        if (checkedInStudents.has(studentId)) return;

        checkedInStudents.add(studentId);
        rosterCounter.textContent = `${checkedInStudents.size} / ${totalStudents}`;

        const rosterItem = document.getElementById(`roster-item-${studentId}`);
        const manualBtn = document.getElementById(`manual-btn-${studentId}`);
        const statusBadge = document.getElementById(`status-badge-${studentId}`);
        const timeElement = document.getElementById(`time-${studentId}`);

        if (rosterItem && statusBadge && timeElement && manualBtn) {
            const timeString = timestamp || new Date().toLocaleTimeString('th-TH', { hour: '2-digit', minute: '2-digit', second: '2-digit' });
            timeElement.textContent = `เช็คชื่อเมื่อ: ${timeString}`;

            rosterItem.classList.remove('status-pending');
            statusBadge.classList.remove('bg-secondary');
            manualBtn.style.display = 'none';

            if (status === 'success' || status === 'Present') {
                rosterItem.classList.add('status-present', 'just-checked-in');
                statusBadge.classList.add('bg-success');
                statusBadge.textContent = 'เช็คชื่อแล้ว';
                logEvent(`<strong>${studentName}</strong> เช็คชื่อสำเร็จ!`, 'success');
            } else if (status === 'already_checked_in') {
                rosterItem.classList.add('status-already_checked_in');
                statusBadge.classList.add('bg-info', 'text-dark');
                statusBadge.textContent = 'เช็คชื่อแล้ว';
                logEvent(`<strong>${studentName}</strong> ได้รับการเช็คชื่อไปแล้ว`, 'info');
            }
            // Remove animation class after it finishes
            setTimeout(() => rosterItem.classList.remove('just-checked-in'), 1000);
        }
    }

    function setupFirestoreListener() {
        db.collection("attendance")
            .where("course_id", "==", courseId)
            .where("attendance_date", "==", todayString)
            .onSnapshot(snapshot => {
                snapshot.docChanges().forEach(change => {
                    if (change.type === "added") {
                        const data = change.doc.data();
                        const studentName = studentNameMap.get(data.student_id) || data.student_id;
                        updateRoster(data.student_id, data.status, studentName, data.attendance_time);
                    }
                });
            });
    }

    async function handleCheckIn(studentId) {
        // Prevent manual check-in if student is already checked in, being processed manually, or if an auto-checkin is in progress.
        if (checkedInStudents.has(studentId) || processingStudentIds.has(studentId)) {
            return;
        }
        processingStudentIds.add(studentId);
        logEvent(`กำลังยืนยันตัวตนสำหรับ <strong>${studentNameMap.get(studentId)}</strong>...`, 'primary');

        try {
            const response = await fetch("/mark_attendance", {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ course_id: courseId, student_id: studentId })
            });
            const data = await response.json();
            if (!response.ok && response.status !== 409) {
                logEvent(data.message || 'เกิดข้อผิดพลาดที่ไม่รู้จัก', 'danger');
            }
        } catch (error) {
            console.error('Error marking attendance:', error);
            logEvent('เกิดข้อผิดพลาดในการเชื่อมต่อกับเซิร์ฟเวอร์', 'danger');
        } finally {
            processingStudentIds.delete(studentId);
        }
    }

    // New function for server-side recognition
    async function captureAndRecognize() {
        if (isProcessing || !videoStream || video.paused) {
            return;
        }
        isProcessing = true;

        const tempCanvas = document.createElement('canvas');
        tempCanvas.width = video.videoWidth;
        tempCanvas.height = video.videoHeight;
        const context = tempCanvas.getContext('2d');
        // Flip the canvas context horizontally to match the mirrored video preview
        context.scale(-1, 1);
        // Draw the video image, adjusting the x-coordinate to account for the flip
        context.drawImage(video, -tempCanvas.width, 0, tempCanvas.width, tempCanvas.height);
        const imageBase64 = tempCanvas.toDataURL('image/jpeg', 0.8).split(',')[1];

        try {
            const response = await fetch("/api/live_checkin_recognize", {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                    course_id: courseId,
                    image_base64: imageBase64
                })
            });
            const data = await response.json();

            if (data.status === 'processed' && data.results) {
                data.results.forEach(result => {
                    // The backend now handles the check-in logic, so we just update the UI
                    // based on the status it returns.
                    const studentName = studentNameMap.get(result.student_id) || result.student_id;
                    updateRoster(result.student_id, result.status, studentName);
                });
            } else if (data.status === 'not_found') {
                // This is a normal case, no need to log anything to the user.
            } else if (response.status !== 200) {
                logEvent(data.message || 'เกิดข้อผิดพลาดในการประมวลผลภาพ', 'danger');
            }
        } catch (error) {
            console.error('Error recognizing face:', error);
            logEvent('เกิดข้อผิดพลาดในการเชื่อมต่อกับเซิร์ฟเวอร์', 'danger');
        } finally {
            isProcessing = false;
        }
    }

    // --- Event Listeners ---
    startCameraBtn.addEventListener('click', startVideoAndDetection);
    stopCameraBtn.addEventListener('click', stopVideo);

    document.querySelectorAll('.manual-checkin-btn').forEach(button => {
        button.addEventListener('click', (e) => {
            const rosterItem = e.target.closest('.list-group-item');
            const studentId = rosterItem.dataset.studentid;
            handleCheckIn(studentId);
        });
    });

    // --- Initialize the app ---
    setupFirestoreListener(); // Set up the real-time listener once.
    initialize(); // Prepare the page.
});