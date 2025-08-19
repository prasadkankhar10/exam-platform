"""
Script to initialize the database with sample data.
Adds admin/student users, 10 scenario questions, 10 MCQs, and 5 lab tasks (no resource files).
Run as module from project root:
    python -m backend.init_sample_data
"""
import os
from .models import (
    init_db, SessionLocal, User, Question,
    MCQQuestion, LabTask, Base, engine, DB_PATH,
)
from .auth import get_password_hash

def main():
    # Reset database
    try:
        if os.path.exists(DB_PATH):
            os.remove(DB_PATH)
            print("Deleted existing database file.")
    except Exception as e:
        print(f"Could not delete DB file ({e}); attempting drop_all().")
        try:
            Base.metadata.drop_all(bind=engine)
        except Exception as e2:
            print(f"drop_all() failed: {e2}")
    # Recreate tables
    init_db()
    db = SessionLocal()
    # Add admin user
    if not db.query(User).filter_by(username="admin").first():
        admin = User(username="admin", password_hash=get_password_hash("admin123"), role="admin")
        db.add(admin)
        print("Created admin user: admin / admin123")
    # Add student user
    if not db.query(User).filter_by(username="student").first():
        student = User(username="student", password_hash=get_password_hash("student123"), role="student")
        db.add(student)
        print("Created student user: student / student123")
    # Add 10 sample scenario questions
    if db.query(Question).count() == 0:
        questions = []
        for i in range(1, 11):
            questions.append(Question(
                title=f"Scenario Q{i}",
                prompt=f"Write a short answer for scenario question {i}.",
                expected_answer=f"Sample expected answer for scenario question {i}.",
                marks=2.0,
                tags="sample,scenario",
                difficulty="medium",
                topic="General",
            ))
        db.add_all(questions)
        print("Added 10 scenario questions.")

    # Add 10 sample MCQs
    if db.query(MCQQuestion).count() == 0:
        mcqs = []
        for i in range(1, 11):
            options = [f"Option A{i}", f"Option B{i}", f"Option C{i}", f"Option D{i}"]
            mcqs.append(MCQQuestion(
                title=f"MCQ Q{i}",
                prompt=f"Pick the correct option for MCQ question {i}.",
                options_json=str(options).replace("'", '"'),
                correct_index=(i % 4),
                marks=1.0,
                tags="sample,mcq",
                difficulty="medium",
                topic="General",
                negative_penalty=0.0,
                partial_credit=0.0,
            ))
        db.add_all(mcqs)
        print("Added 10 MCQs.")

    # Add 5 lab tasks without resource files
    if db.query(LabTask).count() == 0:
        labs = []
        for i in range(1, 6):
            labs.append(LabTask(
                title=f"Lab Task {i}",
                instructions=f"Complete the steps for lab task {i} and upload your output.",
                marks=5.0,
                tags="sample,lab",
                difficulty="medium",
                topic="General",
            ))
        db.add_all(labs)
        print("Added 5 lab tasks (no resources).")

    db.commit()
    db.close()
    print("Sample data initialization complete.")

if __name__ == "__main__":
    main()
