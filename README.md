# College Attendance System

Flask + SQLite app for marking and tracking student attendance.

## Run
```
pip install -r requirements.txt
python app.py
```
Open http://127.0.0.1:5000

## Logins
- Admin/Teacher: `admin` / `admin123` (change it after first login)
- Students: roll number / roll number (added by admin)

## Features
- Admin: add/delete students and courses, mark attendance by course and date
  (re-saving a date updates it), per-course reports with % and CSV export
- Students: see per-course attendance %, shortage warning below 75%, recent records
- Change password; hashed passwords

Change `MIN_PERCENT` and `app.secret_key` in `app.py` as needed.
