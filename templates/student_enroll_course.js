document.addEventListener('DOMContentLoaded', () => {
    const videoElement = document.getElementById('video');
    const canvasElement = document.getElementById('canvas');
    const captureButton = document.getElementById('capture-button');
    const statusElement = document.getElementById('status');

    const auth = firebase.auth();
    let currentUser = null;

    // 1. Check for logged-in user
    auth.onAuthStateChanged(user => {
        if (user) {
            currentUser = user;
            setupCamera();
        } else {
            window.location.href = '/login';
        }
    });

    // 2. Initialize camera
    async function setupCamera() {
        try {
            const stream = await navigator.mediaDevices.getUserMedia({ video: true });
            videoElement.srcObject = stream;
            statusElement.textContent = 'กรุณามองตรงและกดปุ่มเพื่อถ่ายภาพ';
        } catch (err) {
            statusElement.textContent = '❌ ไม่สามารถเข้าถึงกล้องได้';
            statusElement.style.color = 'red';
            captureButton.disabled = true;
        }
    }

    // 3. Handle capture button click
    captureButton.addEventListener('click', async () => {
        if (!currentUser) {
            statusElement.textContent = 'กรุณาล็อกอินก่อน';
            return;
        }

        statusElement.textContent = 'กำลังประมวลผล...';
        captureButton.disabled = true;

        const context = canvasElement.getContext('2d');
        canvasElement.width = videoElement.videoWidth;
        canvasElement.height = videoElement.videoHeight;
        context.drawImage(videoElement, 0, 0, canvasElement.width, canvasElement.height);

        const imageBase64 = canvasElement.toDataURL('image/jpeg').split(',')[1];

        try {
            const idToken = await currentUser.getIdToken();
            const response = await fetch('/api/student_enroll_face', {
                method: 'POST',
                headers: {
                    'Content-Type': 'application/json',
                    'Authorization': `Bearer ${idToken}`
                },
                body: JSON.stringify({ image_data: imageBase64 })
            });

            const result = await response.json();
            if (!response.ok) {
                throw new Error(result.message || 'เกิดข้อผิดพลาดบนเซิร์ฟเวอร์');
            }

            statusElement.textContent = `✅ ${result.message}`;
            statusElement.style.color = 'green';

        } catch (error) {
            statusElement.textContent = `❌ ${error.message}`;
            statusElement.style.color = 'red';
        } finally {
            captureButton.disabled = false;
        }
    });
});
