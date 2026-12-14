import csv
import io
import sqlite3
from datetime import date
from functools import wraps

from flask import (Flask, Response, flash, g, redirect, render_template,
                   request, session, url_for)
from werkzeug.security import check_password_hash, generate_password_hash

app = Flask(__name__)
app.secret_key = "change-this-secret-key"
DATABASE = "attendance.db"
MIN_PERCENT = 75  # minimum attendance required


# ---------- database ----------
def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
        g.db.execute("PRAGMA foreign_keys = ON")
    return g.db


@app.teardown_appcontext
def close_db(_):
    db = g.pop("db", None)
    if db:
        db.close()


def init_db():
    db = sqlite3.connect(DATABASE)
    db.executescript("""
    CREATE TABLE IF NOT EXISTS users(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL,
        role TEXT NOT NULL CHECK(role IN ('admin','student')),
        name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS students(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER UNIQUE REFERENCES users(id) ON DELETE CASCADE,
        roll_no TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL,
        department TEXT,
        year INTEGER);
    CREATE TABLE IF NOT EXISTS courses(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        code TEXT UNIQUE NOT NULL,
        name TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS attendance(
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        student_id INTEGER NOT NULL REFERENCES students(id) ON DELETE CASCADE,
        course_id INTEGER NOT NULL REFERENCES courses(id) ON DELETE CASCADE,
        date TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status IN ('P','A')),
        UNIQUE(student_id, course_id, date));
    """)
    if not db.execute("SELECT 1 FROM users WHERE role='admin'").fetchone():
        db.execute("INSERT INTO users(username,password_hash,role,name) VALUES(?,?,?,?)",
                   ("admin", generate_password_hash("admin123"), "admin", "Administrator"))
    db.commit()
    db.close()


# ---------- auth ----------
def login_required(role=None):
    def deco(f):
        @wraps(f)
        def wrapper(*a, **kw):
            if "user_id" not in session:
                return redirect(url_for("login"))
            if role and session.get("role") != role:
                flash("Access denied.", "error")
                return redirect(url_for("home"))
            return f(*a, **kw)
        return wrapper
    return deco


@app.route("/")
def home():
    if "user_id" not in session:
        return redirect(url_for("login"))
    return redirect(url_for("admin_dashboard" if session["role"] == "admin" else "my_attendance"))


@app.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        user = get_db().execute("SELECT * FROM users WHERE username=?",
                                (request.form["username"].strip(),)).fetchone()
        if user and check_password_hash(user["password_hash"], request.form["password"]):
            session.update(user_id=user["id"], role=user["role"], name=user["name"])
            return redirect(url_for("home"))
        flash("Invalid username or password.", "error")
    return render_template("login.html")


@app.route("/logout")
def logout():
    session.clear()
    return redirect(url_for("login"))


# ---------- admin ----------
@app.route("/admin")
@login_required("admin")
def admin_dashboard():
    db = get_db()
    stats = {
        "students": db.execute("SELECT COUNT(*) FROM students").fetchone()[0],
        "courses": db.execute("SELECT COUNT(*) FROM courses").fetchone()[0],
        "today": db.execute("SELECT COUNT(*) FROM attendance WHERE date=? AND status='P'",
                            (date.today().isoformat(),)).fetchone()[0],
    }
    return render_template("dashboard.html", stats=stats)


@app.route("/students", methods=["GET", "POST"])
@login_required("admin")
def students():
    db = get_db()
    if request.method == "POST":
        roll = request.form["roll_no"].strip()
        name = request.form["name"].strip()
        dept = request.form["department"].strip()
        year = request.form.get("year") or None
        try:
            cur = db.execute("INSERT INTO users(username,password_hash,role,name) VALUES(?,?,?,?)",
                             (roll, generate_password_hash(roll), "student", name))
            db.execute("INSERT INTO students(user_id,roll_no,name,department,year) VALUES(?,?,?,?,?)",
                       (cur.lastrowid, roll, name, dept, year))
            db.commit()
            flash(f"Added {name}. Login: {roll} / password: {roll}", "success")
        except sqlite3.IntegrityError:
            db.rollback()
            flash("Roll number already exists.", "error")
        return redirect(url_for("students"))
    rows = db.execute("SELECT * FROM students ORDER BY roll_no").fetchall()
    return render_template("students.html", students=rows)


@app.route("/students/<int:sid>/delete", methods=["POST"])
@login_required("admin")
def delete_student(sid):
    db = get_db()
    row = db.execute("SELECT user_id FROM students WHERE id=?", (sid,)).fetchone()
    if row:
        db.execute("DELETE FROM users WHERE id=?", (row["user_id"],))  # cascades
        db.commit()
        flash("Student deleted.", "success")
    return redirect(url_for("students"))


@app.route("/courses", methods=["GET", "POST"])
@login_required("admin")
def courses():
    db = get_db()
    if request.method == "POST":
        try:
            db.execute("INSERT INTO courses(code,name) VALUES(?,?)",
                       (request.form["code"].strip().upper(), request.form["name"].strip()))
            db.commit()
            flash("Course added.", "success")
        except sqlite3.IntegrityError:
            flash("Course code already exists.", "error")
        return redirect(url_for("courses"))
    return render_template("courses.html",
                           courses=db.execute("SELECT * FROM courses ORDER BY code").fetchall())


@app.route("/courses/<int:cid>/delete", methods=["POST"])
@login_required("admin")
def delete_course(cid):
    get_db().execute("DELETE FROM courses WHERE id=?", (cid,))
    get_db().commit()
    flash("Course deleted.", "success")
    return redirect(url_for("courses"))


@app.route("/mark", methods=["GET", "POST"])
@login_required("admin")
def mark():
    db = get_db()
    courses_ = db.execute("SELECT * FROM courses ORDER BY code").fetchall()
    course_id = request.values.get("course_id", type=int)
    day = request.values.get("date") or date.today().isoformat()
    studs, existing = [], {}

    if course_id:
        studs = db.execute("SELECT * FROM students ORDER BY roll_no").fetchall()
        if request.method == "POST" and "save" in request.form:
            for s in studs:
                status = "P" if request.form.get(f"present_{s['id']}") else "A"
                db.execute("""INSERT INTO attendance(student_id,course_id,date,status)
                              VALUES(?,?,?,?)
                              ON CONFLICT(student_id,course_id,date)
                              DO UPDATE SET status=excluded.status""",
                           (s["id"], course_id, day, status))
            db.commit()
            flash(f"Attendance saved for {day}.", "success")
        existing = {r["student_id"]: r["status"] for r in db.execute(
            "SELECT student_id,status FROM attendance WHERE course_id=? AND date=?",
            (course_id, day))}
    return render_template("mark.html", courses=courses_, students=studs,
                           course_id=course_id, day=day, existing=existing)


def build_report(course_id):
    rows = get_db().execute("""
        SELECT s.roll_no, s.name, s.department,
               COUNT(a.id) AS total,
               COALESCE(SUM(a.status='P'),0) AS present
        FROM students s
        LEFT JOIN attendance a ON a.student_id=s.id AND a.course_id=?
        GROUP BY s.id ORDER BY s.roll_no""", (course_id,)).fetchall()
    out = []
    for r in rows:
        pct = round(r["present"] * 100 / r["total"], 1) if r["total"] else 0.0
        out.append({**dict(r), "percent": pct, "low": r["total"] > 0 and pct < MIN_PERCENT})
    return out


@app.route("/report")
@login_required("admin")
def report():
    db = get_db()
    courses_ = db.execute("SELECT * FROM courses ORDER BY code").fetchall()
    course_id = request.args.get("course_id", type=int)
    data = build_report(course_id) if course_id else []
    return render_template("report.html", courses=courses_, course_id=course_id,
                           data=data, min_percent=MIN_PERCENT)


@app.route("/report.csv")
@login_required("admin")
def report_csv():
    course_id = request.args.get("course_id", type=int)
    buf = io.StringIO()
    w = csv.writer(buf)
    w.writerow(["Roll No", "Name", "Department", "Classes Held", "Present", "Percentage"])
    for r in build_report(course_id):
        w.writerow([r["roll_no"], r["name"], r["department"], r["total"], r["present"], r["percent"]])
    return Response(buf.getvalue(), mimetype="text/csv",
                    headers={"Content-Disposition": "attachment; filename=attendance_report.csv"})


# ---------- student ----------
@app.route("/my")
@login_required("student")
def my_attendance():
    db = get_db()
    stu = db.execute("SELECT * FROM students WHERE user_id=?", (session["user_id"],)).fetchone()
    rows = db.execute("""
        SELECT c.code, c.name, COUNT(a.id) AS total,
               COALESCE(SUM(a.status='P'),0) AS present
        FROM courses c
        LEFT JOIN attendance a ON a.course_id=c.id AND a.student_id=?
        GROUP BY c.id ORDER BY c.code""", (stu["id"],)).fetchall()
    data = []
    for r in rows:
        pct = round(r["present"] * 100 / r["total"], 1) if r["total"] else 0.0
        data.append({**dict(r), "percent": pct, "low": r["total"] > 0 and pct < MIN_PERCENT})
    recent = db.execute("""
        SELECT a.date, c.code, a.status FROM attendance a
        JOIN courses c ON c.id=a.course_id
        WHERE a.student_id=? ORDER BY a.date DESC LIMIT 15""", (stu["id"],)).fetchall()
    return render_template("my.html", student=stu, data=data, recent=recent, min_percent=MIN_PERCENT)


@app.route("/change-password", methods=["GET", "POST"])
@login_required()
def change_password():
    if request.method == "POST":
        db = get_db()
        user = db.execute("SELECT * FROM users WHERE id=?", (session["user_id"],)).fetchone()
        if not check_password_hash(user["password_hash"], request.form["old"]):
            flash("Current password is incorrect.", "error")
        elif len(request.form["new"]) < 6:
            flash("New password must be at least 6 characters.", "error")
        else:
            db.execute("UPDATE users SET password_hash=? WHERE id=?",
                       (generate_password_hash(request.form["new"]), user["id"]))
            db.commit()
            flash("Password updated.", "success")
            return redirect(url_for("home"))
    return render_template("password.html")


if __name__ == "__main__":
    init_db()
    app.run(debug=True)
