# models.py - SQLAlchemy models and database setup for the exam platform
from __future__ import annotations
from datetime import datetime
from typing import Optional
from sqlalchemy import create_engine, Column, Integer, String, DateTime, ForeignKey, Float, Text, Boolean, UniqueConstraint
from sqlalchemy.sql import func
from sqlalchemy.orm import declarative_base, relationship, sessionmaker
import os

# SQLite DB file in the backend directory
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
DB_PATH = os.path.join(BASE_DIR, 'database.db')
DATABASE_URL = f"sqlite:///{DB_PATH}"

engine = create_engine(
    DATABASE_URL, connect_args={"check_same_thread": False}
)
SessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)
Base = declarative_base()

# User roles: 'student' or 'admin'
class User(Base):
    __tablename__ = 'users'
    id = Column(Integer, primary_key=True, index=True)
    username = Column(String(100), unique=True, nullable=False, index=True)
    password_hash = Column(String(255), nullable=False)
    role = Column(String(20), default='student')
    created_at = Column(DateTime, default=datetime.utcnow)

    answers = relationship('Answer', back_populates='user')
    results = relationship('Result', back_populates='user')

class Question(Base):
    __tablename__ = 'questions'
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    prompt = Column(Text, nullable=False)
    expected_answer = Column(Text, nullable=False)
    marks = Column(Float, default=1.0)
    created_at = Column(DateTime, default=datetime.utcnow)
    is_active = Column(Boolean, default=True)
    # Question bank metadata
    tags = Column(String(255), default='')  # comma-separated tags
    difficulty = Column(String(32), default='medium')  # easy|medium|hard
    topic = Column(String(120), default='')

    answers = relationship('Answer', back_populates='question')

class Answer(Base):
    __tablename__ = 'answers'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'))
    question_id = Column(Integer, ForeignKey('questions.id'))
    attempt_id = Column(Integer, ForeignKey('attempts.id'), nullable=True)
    response = Column(Text, nullable=False)
    score = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship('User', back_populates='answers')
    question = relationship('Question', back_populates='answers')

class Result(Base):
    __tablename__ = 'results'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'))
    total_score = Column(Float, default=0.0)
    max_score = Column(Float, default=0.0)
    created_at = Column(DateTime, default=datetime.utcnow)

    user = relationship('User', back_populates='results')


def init_db():
    """Create tables if they don't exist."""
    Base.metadata.create_all(bind=engine)


# New: MCQ models
class MCQQuestion(Base):
    __tablename__ = 'mcq_questions'
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    prompt = Column(Text, nullable=False)
    options_json = Column(Text, nullable=False)  # JSON-encoded list of options
    correct_index = Column(Integer, nullable=False)
    marks = Column(Float, default=1.0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # Bank metadata
    tags = Column(String(255), default='')
    difficulty = Column(String(32), default='medium')
    topic = Column(String(120), default='')
    # Scoring
    negative_penalty = Column(Float, default=0.0)  # subtract if answer is wrong
    partial_credit = Column(Float, default=0.0)    # fraction [0..1] of marks if wrong


class MCQAnswer(Base):
    __tablename__ = 'mcq_answers'
    id = Column(Integer, primary_key=True, index=True)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    question_id = Column(Integer, ForeignKey('mcq_questions.id'), nullable=False)
    attempt_id = Column(Integer, ForeignKey('attempts.id'), nullable=True)
    selected_index = Column(Integer, nullable=False)
    is_correct = Column(Boolean, default=False)
    score = Column(Float, default=0.0)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


# New: Hands-on Lab models
class LabTask(Base):
    __tablename__ = 'lab_tasks'
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    instructions = Column(Text, nullable=False)
    resource_filename = Column(String(512))  # stored under uploads/resources
    resource_mime = Column(String(128))
    marks = Column(Float, default=5.0)
    is_active = Column(Boolean, default=True)
    created_at = Column(DateTime(timezone=True), server_default=func.now())
    # Bank metadata
    tags = Column(String(255), default='')
    difficulty = Column(String(32), default='medium')
    topic = Column(String(120), default='')
    # Optional rubric template linkage
    rubric_template_id = Column(Integer, ForeignKey('lab_rubric_templates.id'), nullable=True)


class LabSubmission(Base):
    __tablename__ = 'lab_submissions'
    id = Column(Integer, primary_key=True, index=True)
    task_id = Column(Integer, ForeignKey('lab_tasks.id'), nullable=False)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    upload_filename = Column(String(512), nullable=False)  # stored under uploads/submissions
    upload_mime = Column(String(128), default='')
    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())
    manual_score = Column(Float)  # set by admin
    feedback = Column(Text)
    status = Column(String(32), default='submitted')  # submitted|reviewed
    attempt_id = Column(Integer, ForeignKey('attempts.id'), nullable=True)


# New: Rubric template for labs
class LabRubricTemplate(Base):
    __tablename__ = 'lab_rubric_templates'
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    criteria_json = Column(Text, nullable=False)  # JSON array of {criterion, max}


# New: Exam & Attempt models
class Exam(Base):
    __tablename__ = 'exams'
    id = Column(Integer, primary_key=True, index=True)
    title = Column(String(255), nullable=False)
    description = Column(Text, default='')
    is_active = Column(Boolean, default=True)
    # durations (seconds) per section
    duration_scenario = Column(Integer, default=0)  # 0 = no limit
    duration_mcq = Column(Integer, default=0)
    duration_lab = Column(Integer, default=0)
    # weights per section
    weight_scenario = Column(Float, default=1.0)
    weight_mcq = Column(Float, default=1.0)
    weight_lab = Column(Float, default=1.0)
    max_attempts = Column(Integer, default=1)
    created_at = Column(DateTime(timezone=True), server_default=func.now())


class ExamScenarioMap(Base):
    __tablename__ = 'exam_scenario_map'
    id = Column(Integer, primary_key=True)
    exam_id = Column(Integer, ForeignKey('exams.id'), nullable=False)
    question_id = Column(Integer, ForeignKey('questions.id'), nullable=False)
    __table_args__ = (UniqueConstraint('exam_id', 'question_id', name='uix_exam_scenario'),)


class ExamMCQMap(Base):
    __tablename__ = 'exam_mcq_map'
    id = Column(Integer, primary_key=True)
    exam_id = Column(Integer, ForeignKey('exams.id'), nullable=False)
    question_id = Column(Integer, ForeignKey('mcq_questions.id'), nullable=False)
    __table_args__ = (UniqueConstraint('exam_id', 'question_id', name='uix_exam_mcq'),)


class ExamLabMap(Base):
    __tablename__ = 'exam_lab_map'
    id = Column(Integer, primary_key=True)
    exam_id = Column(Integer, ForeignKey('exams.id'), nullable=False)
    task_id = Column(Integer, ForeignKey('lab_tasks.id'), nullable=False)
    __table_args__ = (UniqueConstraint('exam_id', 'task_id', name='uix_exam_lab'),)


class Attempt(Base):
    __tablename__ = 'attempts'
    id = Column(Integer, primary_key=True, index=True)
    exam_id = Column(Integer, ForeignKey('exams.id'), nullable=False)
    user_id = Column(Integer, ForeignKey('users.id'), nullable=False)
    started_at = Column(DateTime(timezone=True), server_default=func.now())
    ends_at = Column(DateTime(timezone=True), nullable=True)
    status = Column(String(32), default='in_progress')  # in_progress|submitted|expired
    # Per-section totals (raw before weights)
    scenario_score = Column(Float, default=0.0)
    scenario_max = Column(Float, default=0.0)
    mcq_score = Column(Float, default=0.0)
    mcq_max = Column(Float, default=0.0)
    lab_score = Column(Float, default=0.0)
    lab_max = Column(Float, default=0.0)
    # Option order mapping: JSON string mapping mcq question id to array of option indices
    mcq_option_orders = Column(Text, default='')
