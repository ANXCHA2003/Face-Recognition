import java.util.ArrayList;
import java.util.List;
import java.util.Optional;

public class School {
    private final List<Student> students;
    private final List<Faculty> faculties;
    private final List<Major> majors;

    public School() {
        this.students = new ArrayList<>();
        this.faculties = new ArrayList<>();
        this.majors = new ArrayList<>();
    }

    // --- เมธอดสำหรับจัดการข้อมูล ---

    public void addFaculty(Faculty faculty) {
        this.faculties.add(faculty);
    }

    public void addMajor(Major major) {
        this.majors.add(major);
    }

    public void addStudent(Student student) {
        this.students.add(student);
    }

    // --- ฟังก์ชันที่เพิ่มเข้ามา ---

    /**
     * ฟังก์ชันสำหรับแสดงรายชื่อนักศึกษาทั้งหมดในระบบ
     */
    public void displayAllStudents() {
        System.out.println("===== รายชื่อนักศึกษาทั้งหมด =====");
        if (students.isEmpty()) {
            System.out.println("ยังไม่มีข้อมูลนักศึกษาในระบบ");
            return;
        }
        for (Student student : students) {
            System.out.println(student.toString());
        }
        System.out.println("==============================");
    }

    /**
     * ฟังก์ชันสำหรับค้นหานักศึกษาจากรหัสนักศึกษา
     * @return Optional<Student> เพื่อจัดการกรณีที่อาจไม่พบนักศึกษา
     */
    public Optional<Student> findStudentById(String studentId) {
        return students.stream()
                .filter(student -> student.getStudentId().equals(studentId))
                .findFirst();
    }
}