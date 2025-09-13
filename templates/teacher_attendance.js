document.addEventListener('DOMContentLoaded', () => {

    // --- 1. การตั้งค่าและอ้างอิง Element ---
    const courseTitleElement = document.getElementById('course-title');
    const datePicker = document.getElementById('date-picker');
    const tableBody = document.getElementById('attendance-table-body');
    const loadingIndicator = document.getElementById('loading-indicator');

    // Initialize Firebase Services
    const auth = firebase.auth();
    const db = firebase.firestore();

    let courseId = null;
    let enrolledStudents = {}; // Object to cache student data { studentId: { name, ... } }

    // --- 2. ดึง Course ID จาก URL ---
    function getCourseIdFromUrl() {
        const pathParts = window.location.pathname.split('/');
        // สมมติว่า URL คือ /teacher/courses/COURSE_ID/attendance
        // ดังนั้น courseId จะอยู่ที่ตำแหน่งที่ 3 นับจากท้าย
        return pathParts[pathParts.length - 2];
    }

    // --- 3. ดึงข้อมูลนักศึกษาทั้งหมดที่ลงทะเบียนในวิชานี้ ---
    async function fetchEnrolledStudents(currentCourseId) {
        loadingIndicator.textContent = 'กำลังโหลดรายชื่อนักศึกษา...';
        loadingIndicator.style.display = 'block';

        // ดึงข้อมูลการลงทะเบียนทั้งหมดในวิชานี้
        const enrollmentSnapshot = await db.collection('enrollments')
            .where('course_id', '==', currentCourseId)
            .where('status', '==', 'approved') // ดึงเฉพาะคนที่อนุมัติแล้ว
            .get();

        if (enrollmentSnapshot.empty) {
            return; // ไม่มีนักศึกษาในวิชานี้
        }

        const studentIds = enrollmentSnapshot.docs.map(doc => doc.data().student_id);

        // ดึงข้อมูลโปรไฟล์ของนักศึกษาทั้งหมดในครั้งเดียวด้วย 'in' query
        const studentProfilesSnapshot = await db.collection('users').where(firebase.firestore.FieldPath.documentId(), 'in', studentIds).get();

        studentProfilesSnapshot.forEach(doc => {
            enrolledStudents[doc.id] = {
                student_code: doc.data().student_code,
                name: `${doc.data().first_name} ${doc.data().last_name}`
            };
        });
    }

    // --- 4. ดึงข้อมูลการเช็คชื่อและแสดงผล ---
    async function fetchAndDisplayAttendance(selectedDate) {
        if (!courseId || !selectedDate) return;

        tableBody.innerHTML = ''; // เคลียร์ตารางเก่า
        loadingIndicator.textContent = 'กำลังโหลดข้อมูลการเข้าเรียน...';
        loadingIndicator.style.display = 'block';

        try {
            // ดึงข้อมูลการเข้าเรียนของวันที่เลือก
            const attendanceSnapshot = await db.collection('attendance')
                .where('course_id', '==', courseId)
                .where('attendance_date', '==', selectedDate)
                .get();

            const presentStudentIds = new Set();
            attendanceSnapshot.forEach(doc => {
                presentStudentIds.add(doc.data().student_id);
            });

            // ถ้าไม่มีนักศึกษาลงทะเบียนอยู่เลย ให้แสดงข้อความ
            if (Object.keys(enrolledStudents).length === 0) {
                loadingIndicator.textContent = 'ยังไม่มีนักศึกษาลงทะเบียนในรายวิชานี้';
                return;
            }

            // สร้างแถวในตารางสำหรับนักศึกษาทุกคน
            for (const studentId in enrolledStudents) {
                const student = enrolledStudents[studentId];
                const isPresent = presentStudentIds.has(studentId);

                const row = tableBody.insertRow();
                row.innerHTML = `
                    <td>${student.student_code || 'N/A'}</td>
                    <td>${student.name}</td>
                    <td>
                        <span class="status-${isPresent ? 'present' : 'absent'}">
                            ${isPresent ? 'มาเรียน' : 'ขาดเรียน'}
                        </span>
                    </td>
                `;
            }

            loadingIndicator.style.display = 'none'; // ซ่อน loading

        } catch (error) {
            console.error("Error fetching attendance data: ", error);
            loadingIndicator.textContent = '❌ เกิดข้อผิดพลาดในการโหลดข้อมูล';
        }
    }

    // --- 5. เริ่มต้นการทำงานทั้งหมด ---
    auth.onAuthStateChanged(async user => {
        if (user) {
            courseId = getCourseIdFromUrl();
            if (!courseId) {
                courseTitleElement.textContent = "ไม่พบรหัสวิชา";
                return;
            }

            // ตั้งค่าวันที่เริ่มต้นเป็นวันนี้
            datePicker.value = new Date().toISOString().split('T')[0];

            // ดึงข้อมูลวิชา
            const courseDoc = await db.collection('courses').doc(courseId).get();
            if (courseDoc.exists) {
                courseTitleElement.textContent = `รายวิชา: ${courseDoc.data().course_code} - ${courseDoc.data().name}`;
            }

            // ดึงรายชื่อนักศึกษาทั้งหมด (ทำครั้งเดียวตอนโหลดหน้า)
            await fetchEnrolledStudents(courseId);

            // ดึงข้อมูลการเข้าเรียนของวันปัจจุบัน
            await fetchAndDisplayAttendance(datePicker.value);

            // เพิ่ม Event Listener ให้กับ Date Picker
            datePicker.addEventListener('change', (e) => {
                fetchAndDisplayAttendance(e.target.value);
            });

        } else {
            console.log("User is not signed in.");
            window.location.href = '/login';
        }
    });
});
