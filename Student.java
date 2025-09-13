public class Student {

    private String studentId;
    private String fullName;
    private int year;       // ชั้นปี
    private Major major;    // เก็บข้อมูลสาขาเป็น Object

    // Constructor
    public Student(String studentId, String fullName, int year, Major major) {
        this.studentId = studentId;
        this.fullName = fullName;
        this.year = year;
        this.major = major;
    }

    // --- Getter Methods ---
    public String getStudentId() {
        return studentId;
    }

    public String getFullName() {
        return fullName;
    }

    public int getYear() {
        return year;
    }

    public Major getMajor() {
        return major;
    }

    // เมธอดสำหรับดึงข้อมูลคณะผ่านสาขาได้โดยตรง
    public Faculty getFaculty() {
        return this.major.getFaculty();
    }

    // --- Setter Methods ---
    public void setStudentId(String studentId) {
        this.studentId = studentId;
    }

    public void setFullName(String fullName) {
        this.fullName = fullName;
    }

    public void setYear(int year) {
        this.year = year;
    }

    public void setMajor(Major major) {
        this.major = major;
    }

    @Override
    public String toString() {
        // ใช้ getMajor().getMajorName() และ getFaculty().getFacultyName() เพื่อดึงชื่อมาแสดงผล
        return "Student Info: " +
                "ID='" + studentId + '\'' +
                ", Name='" + fullName + '\'' +
                ", Year=" + year +
                ", Major='" + getMajor().getMajorName() + '\'' +
                ", Faculty='" + getFaculty().getFacultyName() + '\'';
    }
}