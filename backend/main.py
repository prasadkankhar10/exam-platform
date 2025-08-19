# main.py - FastAPI entry point and routes for the exam platform
from __future__ import annotations
from fastapi import FastAPI, Depends, HTTPException, status, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel
from typing import List, Optional, Dict, Any
from sqlalchemy.orm import Session
from sqlalchemy import func

from .models import (
    init_db, SessionLocal, User, Question, Answer, Result,
    MCQQuestion, MCQAnswer, LabTask, LabSubmission,
    Exam, ExamScenarioMap, ExamMCQMap, ExamLabMap, Attempt,
)
from .auth import router as auth_router, get_current_user, require_admin
from .ai_checker import rubric_score
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse, StreamingResponse
from pathlib import Path
from datetime import datetime, timedelta
import json, uuid, random, io, zipfile

app = FastAPI(title="AI Exam Platform", version="1.0.0")

# CORS: adjust allowed origins as needed; use * for LAN dev
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Initialize database
init_db()

# File storage for hands-on labs
BASE_DIR = Path(__file__).parent
UPLOAD_DIR = BASE_DIR / "uploads"
RESOURCES_DIR = UPLOAD_DIR / "resources"      # admin-uploaded starter files
SUBMISSIONS_DIR = UPLOAD_DIR / "submissions"  # student uploads
RESOURCES_DIR.mkdir(parents=True, exist_ok=True)
SUBMISSIONS_DIR.mkdir(parents=True, exist_ok=True)

# Expose resources for download
app.mount("/static/resources", StaticFiles(directory=str(RESOURCES_DIR)), name="static-resources")

# Include auth routes
app.include_router(auth_router)


# Schemas
class QuestionIn(BaseModel):
    title: str
    prompt: str
    expected_answer: str
    marks: float = 1.0
    is_active: bool = True
    tags: Optional[str] = ''
    difficulty: Optional[str] = 'medium'
    topic: Optional[str] = ''

class QuestionOut(BaseModel):
    id: int
    title: str
    prompt: str
    marks: float
    is_active: bool
    tags: Optional[str] = ''
    difficulty: Optional[str] = 'medium'
    topic: Optional[str] = ''

    class Config:
        from_attributes = True

class AnswerIn(BaseModel):
    question_id: int
    response: str

class SubmitPayload(BaseModel):
    attempt_id: Optional[int] = None
    answers: List[AnswerIn]

class ResultOut(BaseModel):
    total_score: float
    max_score: float
    breakdown: List[dict]


# Dependency

def get_db():
    db = SessionLocal()
    try:
        yield db
    finally:
        db.close()


# Admin: create question
@app.post("/questions", response_model=QuestionOut)
def create_question(payload: QuestionIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    q = Question(
        title=payload.title,
        prompt=payload.prompt,
        expected_answer=payload.expected_answer,
        marks=payload.marks,
    is_active=payload.is_active,
    tags=payload.tags or '',
    difficulty=payload.difficulty or 'medium',
    topic=payload.topic or '',
    )
    db.add(q)
    db.commit()
    db.refresh(q)
    return q


# Admin: edit question
@app.put("/questions/{qid}", response_model=QuestionOut)
def update_question(qid: int, payload: QuestionIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    q = db.query(Question).filter(Question.id == qid).first()
    if not q:
        raise HTTPException(404, detail="Question not found")
    q.title = payload.title
    q.prompt = payload.prompt
    q.expected_answer = payload.expected_answer
    q.marks = payload.marks
    q.is_active = payload.is_active
    q.tags = payload.tags or ''
    q.difficulty = payload.difficulty or 'medium'
    q.topic = payload.topic or ''
    db.commit()
    db.refresh(q)
    return q


# Anyone logged in: list active questions
@app.get("/questions", response_model=List[QuestionOut])
def list_questions(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    qs = db.query(Question).filter(Question.is_active == True).order_by(Question.id.asc()).all()
    return qs


# Student: submit answers, AI scoring
@app.post("/submit", response_model=ResultOut)
def submit_answers(payload: SubmitPayload, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in ("student", "admin"):
        raise HTTPException(403, detail="Invalid role")

    attempt = None
    if payload.attempt_id:
        attempt = db.query(Attempt).filter(Attempt.id == payload.attempt_id, Attempt.user_id == user.id).first()
        if not attempt:
            raise HTTPException(400, detail="Invalid attempt")

    total = 0.0
    max_total = 0.0
    breakdown = []

    for a in payload.answers:
        q = db.query(Question).filter(Question.id == a.question_id, Question.is_active == True).first()
        if not q:
            raise HTTPException(400, detail=f"Question {a.question_id} not found or inactive")
        # If tied to an attempt, ensure this question belongs to the exam
        if attempt:
            exists = (
                db.query(ExamScenarioMap)
                .filter(ExamScenarioMap.exam_id == attempt.exam_id, ExamScenarioMap.question_id == q.id)
                .first()
            )
            if not exists:
                raise HTTPException(400, detail=f"Question {q.id} not part of this exam")
        # Skip blank answers (do not count toward threshold or scores)
        if (a.response or '').strip():
            score = rubric_score(a.response, q.expected_answer, q.marks)
            ans = Answer(
                user_id=user.id,
                question_id=q.id,
                response=a.response,
                score=score,
                attempt_id=(attempt.id if attempt else None),
            )
            db.add(ans)
            total += score
            max_total += q.marks
            breakdown.append({
                "question_id": q.id,
                "title": q.title,
                "marks": q.marks,
                "score": score,
            })

    res = Result(user_id=user.id, total_score=total, max_score=max_total)
    db.add(res)
    db.commit()
    if attempt:
        attempt.scenario_score = (attempt.scenario_score or 0.0) + total
        attempt.scenario_max = (attempt.scenario_max or 0.0) + max_total
        db.commit()

    return ResultOut(total_score=total, max_score=max_total, breakdown=breakdown)


# Admin: view results
class StudentResult(BaseModel):
    username: str
    total_score: float
    max_score: float
    created_at: str


@app.get("/admin/results", response_model=List[StudentResult])
def get_results(db: Session = Depends(get_db), user: User = Depends(require_admin), skip: int = 0, limit: int = 100, q: Optional[str] = None):
    query = (
        db.query(User.username, Result.total_score, Result.max_score, Result.created_at)
        .join(Result, Result.user_id == User.id)
        .order_by(Result.created_at.desc())
    )
    if q:
        query = query.filter(User.username.ilike(f"%{q}%"))
    rows = query.offset(max(0, skip)).limit(max(1, min(limit, 1000))).all()
    return [
        StudentResult(
            username=r[0], total_score=r[1], max_score=r[2], created_at=r[3].isoformat()
        )
        for r in rows
    ]


# -----------------------
# Admin: export CSV (already added below)
# -----------------------
# Admin: export CSV
import csv
from io import StringIO

@app.get("/admin/results.csv")
def export_csv(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(["username", "total_score", "max_score", "created_at"])
    rows = (
        db.query(User.username, Result.total_score, Result.max_score, Result.created_at)
        .join(Result, Result.user_id == User.id)
        .order_by(Result.created_at.desc())
        .all()
    )
    for r in rows:
        writer.writerow([r[0], r[1], r[2], r[3].isoformat()])
    output.seek(0)
    return StreamingResponse(output, media_type="text/csv", headers={
        "Content-Disposition": "attachment; filename=results.csv"
    })


class AdminAnswerRow(BaseModel):
    username: str
    question_id: int
    title: str
    response: str
    score: float
    marks: float
    created_at: str


@app.get("/admin/answers", response_model=List[AdminAnswerRow])
def admin_answers(db: Session = Depends(get_db), user: User = Depends(require_admin), skip: int = 0, limit: int = 100, q: Optional[str] = None):
    query = (
        db.query(User.username, Question.id, Question.title, Answer.response, Answer.score, Question.marks, Answer.created_at)
        .join(Answer, Answer.user_id == User.id)
        .join(Question, Question.id == Answer.question_id)
        .order_by(Answer.created_at.desc())
    )
    if q:
        query = query.filter((User.username.ilike(f"%{q}%")) | (Question.title.ilike(f"%{q}%")))
    rows = query.offset(max(0, skip)).limit(max(1, min(limit, 1000))).all()
    return [
        AdminAnswerRow(
            username=r[0], question_id=r[1], title=r[2], response=r[3], score=r[4], marks=r[5], created_at=r[6].isoformat()
        )
        for r in rows
    ]

@app.get("/admin/answers/{username}", response_model=List[AdminAnswerRow])
def admin_answers_by_user(username: str, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    rows = (
        db.query(User.username, Question.id, Question.title, Answer.response, Answer.score, Question.marks, Answer.created_at)
        .join(Answer, Answer.user_id == User.id)
        .join(Question, Question.id == Answer.question_id)
        .filter(User.username == username)
        .order_by(Answer.created_at.desc())
        .all()
    )
    return [
        AdminAnswerRow(username=r[0], question_id=r[1], title=r[2], response=r[3], score=r[4], marks=r[5], created_at=r[6].isoformat())
        for r in rows
    ]


# -----------------------
# MCQ: Multiple-choice questions
# -----------------------
class MCQQuestionIn(BaseModel):
    title: str
    prompt: str
    options: List[str]
    correct_index: int
    marks: float = 1.0
    is_active: bool = True
    tags: Optional[str] = ''
    difficulty: Optional[str] = 'medium'
    topic: Optional[str] = ''
    negative_penalty: float = 0.0
    partial_credit: float = 0.0

class MCQQuestionOut(BaseModel):
    id: int
    title: str
    prompt: str
    options: List[str]
    marks: float
    is_active: bool
    class Config:
        from_attributes = True

class MCQQuestionAdminOut(MCQQuestionOut):
    correct_index: int

class MCQAnswerIn(BaseModel):
    question_id: int
    selected_index: int

class MCQSubmitPayload(BaseModel):
    attempt_id: Optional[int] = None
    answers: List[MCQAnswerIn]

# Admin: MCQ answers listing for profiles
class AdminMCQAnswerRow(BaseModel):
    username: str
    question_id: int
    title: str
    selected_index: int
    correct_index: int
    score: float
    marks: float
    created_at: str

@app.get("/admin/mcq/answers", response_model=List[AdminMCQAnswerRow])
def admin_mcq_answers(db: Session = Depends(get_db), user: User = Depends(require_admin), skip: int = 0, limit: int = 200, q: Optional[str] = None):
    query = (
        db.query(User.username, MCQQuestion.id, MCQQuestion.title, MCQAnswer.selected_index, MCQQuestion.correct_index, MCQAnswer.score, MCQQuestion.marks, MCQAnswer.created_at)
        .join(MCQAnswer, MCQAnswer.user_id == User.id)
        .join(MCQQuestion, MCQQuestion.id == MCQAnswer.question_id)
        .order_by(MCQAnswer.created_at.desc())
    )
    if q:
        query = query.filter(User.username.ilike(f"%{q}%"))
    rows = query.offset(max(0, skip)).limit(max(1, min(limit, 1000))).all()
    return [
        AdminMCQAnswerRow(
            username=r[0], question_id=r[1], title=r[2], selected_index=r[3], correct_index=r[4], score=r[5], marks=r[6], created_at=r[7].isoformat()
        ) for r in rows
    ]

@app.get("/admin/mcq/answers/{username}", response_model=List[AdminMCQAnswerRow])
def admin_mcq_answers_by_user(username: str, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    rows = (
        db.query(User.username, MCQQuestion.id, MCQQuestion.title, MCQAnswer.selected_index, MCQQuestion.correct_index, MCQAnswer.score, MCQQuestion.marks, MCQAnswer.created_at)
        .join(MCQAnswer, MCQAnswer.user_id == User.id)
        .join(MCQQuestion, MCQQuestion.id == MCQAnswer.question_id)
        .filter(User.username == username)
        .order_by(MCQAnswer.created_at.desc())
        .all()
    )
    return [
        AdminMCQAnswerRow(username=r[0], question_id=r[1], title=r[2], selected_index=r[3], correct_index=r[4], score=r[5], marks=r[6], created_at=r[7].isoformat())
        for r in rows
    ]

class MCQResultOut(BaseModel):
    total_score: float
    max_score: float
    breakdown: List[dict]

@app.post("/mcq/questions", response_model=MCQQuestionAdminOut)
def mcq_create(payload: MCQQuestionIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    if payload.correct_index < 0 or payload.correct_index >= len(payload.options):
        raise HTTPException(400, detail="correct_index out of range")
    q = MCQQuestion(
        title=payload.title,
        prompt=payload.prompt,
        options_json=json.dumps(payload.options, ensure_ascii=False),
        correct_index=payload.correct_index,
        marks=payload.marks,
        is_active=payload.is_active,
        tags=payload.tags or '',
        difficulty=payload.difficulty or 'medium',
        topic=payload.topic or '',
        negative_penalty=payload.negative_penalty or 0.0,
        partial_credit=payload.partial_credit or 0.0,
    )
    db.add(q)
    db.commit()
    db.refresh(q)
    return MCQQuestionAdminOut(
        id=q.id, title=q.title, prompt=q.prompt,
        options=json.loads(q.options_json), marks=q.marks, is_active=q.is_active,
        correct_index=q.correct_index
    )

@app.put("/mcq/questions/{qid}", response_model=MCQQuestionAdminOut)
def mcq_update(qid: int, payload: MCQQuestionIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    q = db.query(MCQQuestion).filter(MCQQuestion.id == qid).first()
    if not q:
        raise HTTPException(404, detail="MCQ Question not found")
    if payload.correct_index < 0 or payload.correct_index >= len(payload.options):
        raise HTTPException(400, detail="correct_index out of range")
    q.title = payload.title
    q.prompt = payload.prompt
    q.options_json = json.dumps(payload.options, ensure_ascii=False)
    q.correct_index = payload.correct_index
    q.marks = payload.marks
    q.is_active = payload.is_active
    q.tags = payload.tags or ''
    q.difficulty = payload.difficulty or 'medium'
    q.topic = payload.topic or ''
    q.negative_penalty = payload.negative_penalty or 0.0
    q.partial_credit = payload.partial_credit or 0.0
    db.commit()
    db.refresh(q)
    return MCQQuestionAdminOut(
        id=q.id, title=q.title, prompt=q.prompt,
        options=json.loads(q.options_json), marks=q.marks, is_active=q.is_active,
        correct_index=q.correct_index
    )

@app.get("/mcq/questions", response_model=List[MCQQuestionOut])
def mcq_list(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    qs = db.query(MCQQuestion).filter(MCQQuestion.is_active == True).order_by(MCQQuestion.id.asc()).all()
    return [
        MCQQuestionOut(
            id=q.id, title=q.title, prompt=q.prompt,
            options=json.loads(q.options_json), marks=q.marks, is_active=q.is_active
        ) for q in qs
    ]

@app.post("/mcq/submit", response_model=MCQResultOut)
def mcq_submit(payload: MCQSubmitPayload, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    if user.role not in ("student", "admin"):
        raise HTTPException(403, detail="Invalid role")
    attempt = None
    option_orders: Dict[str, List[int]] = {}
    if payload.attempt_id:
        attempt = db.query(Attempt).filter(Attempt.id == payload.attempt_id, Attempt.user_id == user.id).first()
        if not attempt:
            raise HTTPException(400, detail="Invalid attempt")
        try:
            option_orders = json.loads(attempt.mcq_option_orders or '{}') if attempt.mcq_option_orders else {}
        except Exception:
            option_orders = {}
    total = 0.0
    max_total = 0.0
    breakdown = []
    for a in payload.answers:
        q = db.query(MCQQuestion).filter(MCQQuestion.id == a.question_id, MCQQuestion.is_active == True).first()
        if not q:
            raise HTTPException(400, detail=f"MCQ {a.question_id} not found or inactive")
        # If tied to an attempt, ensure this question belongs to the exam
        if attempt:
            exists = (
                db.query(ExamMCQMap)
                .filter(ExamMCQMap.exam_id == attempt.exam_id, ExamMCQMap.question_id == q.id)
                .first()
            )
            if not exists:
                raise HTTPException(400, detail=f"MCQ {q.id} not part of this exam")
        options = json.loads(q.options_json)
        if a.selected_index < 0 or a.selected_index >= len(options):
            raise HTTPException(400, detail=f"Selected index out of range for question {q.id}")
        # Map displayed index back to original index if attempt with shuffled options
        submitted_index = a.selected_index
        orig_index = submitted_index
        if attempt:
            order = option_orders.get(str(q.id)) or option_orders.get(int(q.id))
            if order and 0 <= submitted_index < len(order):
                orig_index = order[submitted_index]
        is_corr = (orig_index == q.correct_index)
        if is_corr:
            score = q.marks
        else:
            score = max(0.0, (q.marks * (q.partial_credit or 0.0)) - (q.negative_penalty or 0.0))
        ans = MCQAnswer(
            user_id=user.id,
            question_id=q.id,
            selected_index=orig_index,
            is_correct=is_corr,
            score=score,
            attempt_id=(attempt.id if attempt else None),
        )
        db.add(ans)
        total += score
        max_total += q.marks
        breakdown.append({
            "question_id": q.id, "title": q.title,
            "selected_index": submitted_index, "is_correct": is_corr,
            "marks": q.marks, "score": score
        })
    db.add(Result(user_id=user.id, total_score=total, max_score=max_total))
    db.commit()
    if attempt:
        attempt.mcq_score = (attempt.mcq_score or 0.0) + total
        attempt.mcq_max = (attempt.mcq_max or 0.0) + max_total
        db.commit()
    return MCQResultOut(total_score=total, max_score=max_total, breakdown=breakdown)


# -----------------------
# LAB: Hands-on tasks with manual scoring
# -----------------------
class LabTaskOut(BaseModel):
    id: int
    title: str
    instructions: str
    resource_url: Optional[str] = None
    marks: float
    is_active: bool
    class Config:
        from_attributes = True

class LabSubmissionOut(BaseModel):
    id: int
    task_id: int
    username: str
    task_title: str
    upload_filename: str
    uploaded_at: str
    manual_score: Optional[float] = None
    feedback: Optional[str] = None
    status: str

@app.post("/lab/tasks", response_model=LabTaskOut)
def lab_create(
    title: str = Form(...),
    instructions: str = Form(...),
    marks: float = Form(5.0),
    is_active: bool = Form(True),
    resource: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    saved_name = None
    mime = None
    if resource:
        ext = Path(resource.filename).suffix
        saved_name = f"{uuid.uuid4().hex}{ext}"
        dest = RESOURCES_DIR / saved_name
        with dest.open("wb") as f:
            f.write(resource.file.read())
        mime = resource.content_type
    t = LabTask(
        title=title,
        instructions=instructions,
        marks=marks,
        is_active=is_active,
        resource_filename=saved_name,
        resource_mime=mime,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return LabTaskOut(
        id=t.id, title=t.title, instructions=t.instructions,
        resource_url=(f"/lab/tasks/{t.id}/resource" if t.resource_filename else None),
        marks=t.marks, is_active=t.is_active,
    )

@app.put("/lab/tasks/{task_id}", response_model=LabTaskOut)
def lab_update(
    task_id: int,
    title: str = Form(...),
    instructions: str = Form(...),
    marks: float = Form(5.0),
    is_active: bool = Form(True),
    resource: Optional[UploadFile] = File(None),
    db: Session = Depends(get_db),
    user: User = Depends(require_admin),
):
    t = db.query(LabTask).filter(LabTask.id == task_id).first()
    if not t:
        raise HTTPException(404, detail="Lab task not found")
    t.title = title
    t.instructions = instructions
    t.marks = marks
    t.is_active = is_active
    if resource:
        ext = Path(resource.filename).suffix
        saved_name = f"{uuid.uuid4().hex}{ext}"
        dest = RESOURCES_DIR / saved_name
        with dest.open("wb") as f:
            f.write(resource.file.read())
        t.resource_filename = saved_name
        t.resource_mime = resource.content_type
    db.commit()
    db.refresh(t)
    return LabTaskOut(
        id=t.id, title=t.title, instructions=t.instructions,
        resource_url=(f"/lab/tasks/{t.id}/resource" if t.resource_filename else None),
        marks=t.marks, is_active=t.is_active,
    )

@app.get("/lab/tasks", response_model=List[LabTaskOut])
def lab_list(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(LabTask).filter(LabTask.is_active == True).order_by(LabTask.id.asc()).all()
    return [
        LabTaskOut(
            id=t.id, title=t.title, instructions=t.instructions,
            resource_url=(f"/lab/tasks/{t.id}/resource" if t.resource_filename else None),
            marks=t.marks, is_active=t.is_active
        ) for t in rows
    ]

@app.get("/lab/tasks/{task_id}/resource")
def lab_resource(task_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    t = db.query(LabTask).filter(LabTask.id == task_id, LabTask.is_active == True).first()
    if not t or not t.resource_filename:
        raise HTTPException(404, detail="Resource not found")
    path = RESOURCES_DIR / t.resource_filename
    if not path.exists():
        raise HTTPException(404, detail="File not found on server")
    # Suggest a readable filename using the task title
    safe_title = "".join(c for c in t.title if c.isalnum() or c in (" ", "-", "_")) or f"task-{t.id}"
    ext = path.suffix or ""
    return FileResponse(str(path), filename=f"{safe_title}{ext}")

@app.post("/lab/tasks/{task_id}/submit")
def lab_submit(task_id: int, file: UploadFile = File(...), attempt_id: Optional[int] = Form(None), db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    t = db.query(LabTask).filter(LabTask.id == task_id, LabTask.is_active == True).first()
    if not t:
        raise HTTPException(404, detail="Lab task not found or inactive")
    attempt = None
    if attempt_id:
        attempt = db.query(Attempt).filter(Attempt.id == attempt_id, Attempt.user_id == user.id).first()
        if not attempt:
            raise HTTPException(400, detail="Invalid attempt")
        # Ensure task belongs to the exam
        exists = (
            db.query(ExamLabMap)
            .filter(ExamLabMap.exam_id == attempt.exam_id, ExamLabMap.task_id == t.id)
            .first()
        )
        if not exists:
            raise HTTPException(400, detail=f"Lab task {t.id} not part of this exam")
    ext = Path(file.filename).suffix
    saved_name = f"{task_id}_{user.id}_{uuid.uuid4().hex}{ext}"
    dest = SUBMISSIONS_DIR / saved_name
    with dest.open("wb") as f:
        f.write(file.file.read())
    sub = LabSubmission(
        task_id=task_id,
        user_id=user.id,
        upload_filename=saved_name,
        upload_mime=file.content_type or "",
        status="submitted",
        attempt_id=(attempt.id if attempt else None),
    )
    db.add(sub)
    db.commit()
    if attempt:
        # Increase only the max (score given after manual review)
        attempt.lab_max = (attempt.lab_max or 0.0) + (t.marks or 0.0)
        db.commit()
    return {"status": "ok", "submission_id": sub.id}

@app.get("/lab/submissions", response_model=List[LabSubmissionOut])
def lab_submissions(db: Session = Depends(get_db), user: User = Depends(require_admin), skip: int = 0, limit: int = 100, q: Optional[str] = None, status: Optional[str] = None):
    query = (
        db.query(LabSubmission, User.username, LabTask.title)
        .join(User, User.id == LabSubmission.user_id)
        .join(LabTask, LabTask.id == LabSubmission.task_id)
        .order_by(LabSubmission.uploaded_at.desc())
    )
    if q:
        query = query.filter(User.username.ilike(f"%{q}%"))
    if status:
        query = query.filter(LabSubmission.status == status)
    rows = query.offset(max(0, skip)).limit(max(1, min(limit, 1000))).all()
    out = []
    for sub, username, task_title in rows:
        out.append(
            LabSubmissionOut(
                id=sub.id, task_id=sub.task_id, username=username, task_title=task_title,
                upload_filename=sub.upload_filename,
                uploaded_at=(sub.uploaded_at.isoformat() if sub.uploaded_at else ""),
                manual_score=sub.manual_score, feedback=sub.feedback, status=sub.status
            )
        )
    return out

@app.get("/lab/submissions/{submission_id}/file")
def lab_download(submission_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    sub = db.query(LabSubmission).filter(LabSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(404, detail="Submission not found")
    path = SUBMISSIONS_DIR / sub.upload_filename
    if not path.exists():
        raise HTTPException(404, detail="File not found on server")
    # Build a friendlier filename: StudentName_Task{index or id}_OriginalExt
    u = db.query(User).filter(User.id == sub.user_id).first()
    t = db.query(LabTask).filter(LabTask.id == sub.task_id).first()
    # Try to compute a 1-based question number by ordering tasks by id
    qnum = None
    if t is not None:
        task_ids = [tid for (tid,) in db.query(LabTask.id).order_by(LabTask.id.asc()).all()]
        if t.id in task_ids:
            qnum = task_ids.index(t.id) + 1
    safe_user = (u.username if u else 'student').replace(' ', '_')
    ext = path.suffix or ''
    base = f"Q{qnum}" if qnum is not None else f"task-{sub.task_id}"
    nice_name = f"{base}_{safe_user}{ext}"
    return FileResponse(str(path), filename=nice_name)

class LabScoreIn(BaseModel):
    manual_score: float
    feedback: Optional[str] = None

@app.post("/lab/submissions/{submission_id}/score")
def lab_score(submission_id: int, body: LabScoreIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    sub = db.query(LabSubmission).filter(LabSubmission.id == submission_id).first()
    if not sub:
        raise HTTPException(404, detail="Submission not found")
    task = db.query(LabTask).filter(LabTask.id == sub.task_id).first()
    max_marks = task.marks if task else 100.0
    sub.manual_score = max(0.0, min(body.manual_score, max_marks))
    sub.feedback = body.feedback
    sub.status = "reviewed"
    db.commit()
    # Optional: update attempt lab_score aggregate by recomputing from reviewed submissions
    if sub.attempt_id:
        totals = (
            db.query(func.coalesce(func.sum(LabSubmission.manual_score), 0.0))
            .filter(LabSubmission.attempt_id == sub.attempt_id, LabSubmission.status == "reviewed")
            .scalar()
        )
        att = db.query(Attempt).filter(Attempt.id == sub.attempt_id).first()
        if att is not None:
            att.lab_score = float(totals or 0.0)
            db.commit()
    return {"status": "ok"}

# -----------------------
# Users (admin only)
# -----------------------
class UserOut(BaseModel):
    id: int
    username: str
    role: str
    class Config:
        from_attributes = True

@app.get("/users", response_model=List[UserOut])
def list_users(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    return db.query(User).order_by(User.username.asc()).all()


# -----------------------
# Exams & Attempts
# -----------------------
class ExamIn(BaseModel):
    title: str
    description: Optional[str] = ""
    is_active: bool = True
    duration_scenario: int = 0
    duration_mcq: int = 0
    duration_lab: int = 0
    weight_scenario: float = 1.0
    weight_mcq: float = 1.0
    weight_lab: float = 1.0
    max_attempts: int = 1
    scenario_ids: List[int] = []
    mcq_ids: List[int] = []
    lab_ids: List[int] = []

class ExamOut(BaseModel):
    id: int
    title: str
    description: Optional[str] = ""
    is_active: bool
    duration_scenario: int
    duration_mcq: int
    duration_lab: int
    weight_scenario: float
    weight_mcq: float
    weight_lab: float
    max_attempts: int
    class Config:
        from_attributes = True

class ExamStartOut(BaseModel):
    attempt_id: int
    exam: ExamOut
    scenario_questions: List[QuestionOut]
    mcq_questions: List[MCQQuestionOut]
    lab_tasks: List[LabTaskOut]
    ends_at: Optional[str] = None

@app.post("/exams", response_model=ExamOut)
def create_exam(payload: ExamIn, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    ex = Exam(
        title=payload.title,
        description=payload.description or "",
        is_active=payload.is_active,
        duration_scenario=payload.duration_scenario or 0,
        duration_mcq=payload.duration_mcq or 0,
        duration_lab=payload.duration_lab or 0,
        weight_scenario=payload.weight_scenario or 1.0,
        weight_mcq=payload.weight_mcq or 1.0,
        weight_lab=payload.weight_lab or 1.0,
        max_attempts=max(1, payload.max_attempts or 1),
    )
    db.add(ex)
    db.commit()
    db.refresh(ex)
    # mappings
    for qid in (payload.scenario_ids or []):
        db.add(ExamScenarioMap(exam_id=ex.id, question_id=qid))
    for qid in (payload.mcq_ids or []):
        db.add(ExamMCQMap(exam_id=ex.id, question_id=qid))
    for tid in (payload.lab_ids or []):
        db.add(ExamLabMap(exam_id=ex.id, task_id=tid))
    db.commit()
    return ex

@app.get("/exams", response_model=List[ExamOut])
def list_exams(db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    rows = db.query(Exam).filter(Exam.is_active == True).order_by(Exam.created_at.desc()).all()
    return rows

@app.post("/exams/{exam_id}/start", response_model=ExamStartOut)
def start_exam(exam_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    ex = db.query(Exam).filter(Exam.id == exam_id, Exam.is_active == True).first()
    if not ex:
        raise HTTPException(404, detail="Exam not found or inactive")
    # Check attempts
    att_count = db.query(func.count(Attempt.id)).filter(Attempt.exam_id == exam_id, Attempt.user_id == user.id).scalar() or 0
    if att_count >= (ex.max_attempts or 1):
        raise HTTPException(400, detail="Max attempts reached")
    # Build shuffled option orders for MCQs
    mcq_maps = db.query(ExamMCQMap).filter(ExamMCQMap.exam_id == exam_id).all()
    option_orders: Dict[int, List[int]] = {}
    for m in mcq_maps:
        mq = db.query(MCQQuestion).filter(MCQQuestion.id == m.question_id, MCQQuestion.is_active == True).first()
        if not mq:
            continue
        opts = json.loads(mq.options_json)
        order = list(range(len(opts)))
        random.shuffle(order)
        option_orders[mq.id] = order
    att = Attempt(exam_id=exam_id, user_id=user.id)
    # Set ends_at based on max of section durations (if any)
    durations = [d for d in [ex.duration_scenario or 0, ex.duration_mcq or 0, ex.duration_lab or 0] if d and d > 0]
    if durations:
        att.ends_at = datetime.utcnow() + timedelta(seconds=max(durations))
    att.mcq_option_orders = json.dumps({str(k): v for k, v in option_orders.items()})
    db.add(att)
    db.commit()
    db.refresh(att)
    # Prepare payloads
    scen_ids = [m.question_id for m in db.query(ExamScenarioMap).filter(ExamScenarioMap.exam_id == exam_id).all()]
    scens = db.query(Question).filter(Question.id.in_(scen_ids), Question.is_active == True).all() if scen_ids else []
    mcq_ids = [m.question_id for m in mcq_maps]
    mcqs = db.query(MCQQuestion).filter(MCQQuestion.id.in_(mcq_ids), MCQQuestion.is_active == True).all() if mcq_ids else []
    labs_ids = [m.task_id for m in db.query(ExamLabMap).filter(ExamLabMap.exam_id == exam_id).all()]
    labs = db.query(LabTask).filter(LabTask.id.in_(labs_ids), LabTask.is_active == True).all() if labs_ids else []

    scenario_out = [
        QuestionOut(id=q.id, title=q.title, prompt=q.prompt, marks=q.marks, is_active=q.is_active, tags=q.tags or '', difficulty=q.difficulty or 'medium', topic=q.topic or '')
        for q in scens
    ]
    mcq_out = []
    for q in mcqs:
        opts = json.loads(q.options_json)
        order = option_orders.get(q.id, list(range(len(opts))))
        shuffled_opts = [opts[i] for i in order]
        mcq_out.append(MCQQuestionOut(id=q.id, title=q.title, prompt=q.prompt, options=shuffled_opts, marks=q.marks, is_active=q.is_active))
    lab_out = [
        LabTaskOut(
            id=t.id, title=t.title, instructions=t.instructions,
            resource_url=(f"/lab/tasks/{t.id}/resource" if t.resource_filename else None),
            marks=t.marks, is_active=t.is_active,
        ) for t in labs
    ]
    return ExamStartOut(
        attempt_id=att.id,
        exam=ExamOut(
            id=ex.id,
            title=ex.title,
            description=ex.description,
            is_active=ex.is_active,
            duration_scenario=ex.duration_scenario,
            duration_mcq=ex.duration_mcq,
            duration_lab=ex.duration_lab,
            weight_scenario=ex.weight_scenario,
            weight_mcq=ex.weight_mcq,
            weight_lab=ex.weight_lab,
            max_attempts=ex.max_attempts,
        ),
        scenario_questions=scenario_out,
        mcq_questions=mcq_out,
        lab_tasks=lab_out,
        ends_at=(att.ends_at.isoformat() if att.ends_at else None),
    )


# -----------------------
# Attempts: summary & validation
# -----------------------
class SectionSummary(BaseModel):
    answered: int = 0
    total: int = 0
    score: float = 0.0
    max_score: float = 0.0

class AttemptSummaryOut(BaseModel):
    attempt_id: int
    exam_id: int
    scenario: SectionSummary
    mcq: SectionSummary
    lab: SectionSummary
    combined_score: float
    combined_max: float

@app.get("/attempts/{attempt_id}/summary", response_model=AttemptSummaryOut)
def attempt_summary(attempt_id: int, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    att = db.query(Attempt).filter(Attempt.id == attempt_id, Attempt.user_id == user.id).first()
    if not att:
        raise HTTPException(404, detail="Attempt not found")
    # scenario
    scen_total = db.query(func.count(ExamScenarioMap.id)).filter(ExamScenarioMap.exam_id == att.exam_id).scalar() or 0
    scen_answered = (
        db.query(func.count(func.distinct(Answer.question_id)))
        .filter(Answer.attempt_id == attempt_id)
        .filter(func.length(func.trim(Answer.response)) > 0)
        .scalar() or 0
    )
    scen = SectionSummary(
        answered=int(scen_answered), total=int(scen_total),
        score=float(att.scenario_score or 0.0), max_score=float(att.scenario_max or 0.0)
    )
    # mcq
    mcq_total = db.query(func.count(ExamMCQMap.id)).filter(ExamMCQMap.exam_id == att.exam_id).scalar() or 0
    mcq_answered = db.query(func.count(func.distinct(MCQAnswer.question_id))).filter(MCQAnswer.attempt_id == attempt_id).scalar() or 0
    mcq = SectionSummary(
        answered=int(mcq_answered), total=int(mcq_total),
        score=float(att.mcq_score or 0.0), max_score=float(att.mcq_max or 0.0)
    )
    # lab
    lab_total = db.query(func.count(ExamLabMap.id)).filter(ExamLabMap.exam_id == att.exam_id).scalar() or 0
    lab_uploaded = db.query(func.count(func.distinct(LabSubmission.task_id))).filter(LabSubmission.attempt_id == attempt_id).scalar() or 0
    # Compute lab max dynamically as sum of mapped task marks
    lab_task_ids = [m.task_id for m in db.query(ExamLabMap).filter(ExamLabMap.exam_id == att.exam_id).all()]
    lab_max = 0.0
    if lab_task_ids:
        lab_max = float(db.query(func.coalesce(func.sum(LabTask.marks), 0.0)).filter(LabTask.id.in_(lab_task_ids)).scalar() or 0.0)
    # lab score from reviewed submissions
    lab_score = float(
        db.query(func.coalesce(func.sum(LabSubmission.manual_score), 0.0))
        .filter(LabSubmission.attempt_id == attempt_id, LabSubmission.status == "reviewed")
        .scalar() or 0.0
    )
    lab = SectionSummary(answered=int(lab_uploaded), total=int(lab_total), score=lab_score, max_score=lab_max)
    combined_score = (scen.score or 0.0) + (mcq.score or 0.0) + (lab.score or 0.0)
    combined_max = (scen.max_score or 0.0) + (mcq.max_score or 0.0) + (lab.max_score or 0.0)
    return AttemptSummaryOut(
        attempt_id=att.id,
        exam_id=att.exam_id,
        scenario=scen,
        mcq=mcq,
        lab=lab,
        combined_score=combined_score,
        combined_max=combined_max,
    )

class SectionValidateIn(BaseModel):
    section: str  # 'scenario' | 'mcq' | 'lab'
    threshold: float = 0.75

@app.post("/attempts/{attempt_id}/validate_section")
def validate_section(attempt_id: int, body: SectionValidateIn, db: Session = Depends(get_db), user: User = Depends(get_current_user)):
    summ = attempt_summary(attempt_id, db=db, user=user)
    sec = body.section.lower()
    if sec == 'scenario':
        answered, total = summ.scenario.answered, summ.scenario.total
    elif sec == 'mcq':
        answered, total = summ.mcq.answered, summ.mcq.total
    elif sec == 'lab':
        answered, total = summ.lab.answered, summ.lab.total
    else:
        raise HTTPException(400, detail="Invalid section")
    total = int(total or 0)
    if total == 0:
        raise HTTPException(400, detail="No items in this section")
    ratio = float(answered) / float(total)
    if ratio + 1e-9 < float(body.threshold):
        raise HTTPException(400, detail=f"At least {int(body.threshold*100)}% required. Progress: {answered}/{total}")
    return {"ok": True, "answered": answered, "total": total, "ratio": ratio}


# -----------------------
# Admin: Reporting (students status, report card PDFs)
# -----------------------
def _user_attempt_or_aggregates(db: Session, user_id: int):
    # Prefer latest attempt, else aggregate from raw answers
    att = db.query(Attempt).filter(Attempt.user_id == user_id).order_by(Attempt.started_at.desc()).first()
    if att:
        # Lab reviewed sum
        lab_score = float(
            db.query(func.coalesce(func.sum(LabSubmission.manual_score), 0.0))
            .filter(LabSubmission.attempt_id == att.id, LabSubmission.status == 'reviewed')
            .scalar() or 0.0
        )
        lab_total = float(att.lab_max or 0.0)
        # Lab submission review status
        submitted = db.query(func.count(LabSubmission.id)).filter(LabSubmission.attempt_id == att.id).scalar() or 0
        reviewed = db.query(func.count(LabSubmission.id)).filter(LabSubmission.attempt_id == att.id, LabSubmission.status == 'reviewed').scalar() or 0
        return {
            'scenario_score': float(att.scenario_score or 0.0),
            'scenario_max': float(att.scenario_max or 0.0),
            'mcq_score': float(att.mcq_score or 0.0),
            'mcq_max': float(att.mcq_max or 0.0),
            'lab_score': lab_score,
            'lab_max': lab_total,
            'lab_submitted': int(submitted),
            'lab_reviewed': int(reviewed),
        }
    # Aggregate
    from .models import Question as QModel
    scen_rows = (
        db.query(func.coalesce(func.sum(Answer.score), 0.0).label('score'), func.coalesce(func.sum(QModel.marks), 0.0).label('max'))
        .join(QModel, QModel.id == Answer.question_id)
        .filter(Answer.user_id == user_id)
        .one()
    )
    mcq_rows = (
        db.query(func.coalesce(func.sum(MCQAnswer.score), 0.0))
        .filter(MCQAnswer.user_id == user_id)
        .one()
    )
    # max for mcq approximate as sum of marks for answered questions
    mcq_max = db.query(func.coalesce(func.sum(MCQQuestion.marks), 0.0)).join(MCQAnswer, MCQAnswer.question_id == MCQQuestion.id).filter(MCQAnswer.user_id == user_id).scalar() or 0.0
    lab_reviewed_sum = db.query(func.coalesce(func.sum(LabSubmission.manual_score), 0.0)).filter(LabSubmission.user_id == user_id, LabSubmission.status == 'reviewed').scalar() or 0.0
    lab_submitted = db.query(func.count(LabSubmission.id)).filter(LabSubmission.user_id == user_id).scalar() or 0
    lab_reviewed = db.query(func.count(LabSubmission.id)).filter(LabSubmission.user_id == user_id, LabSubmission.status == 'reviewed').scalar() or 0
    # lab_max approx: sum marks for tasks that user submitted to
    lab_task_ids = [tid for (tid,) in db.query(LabSubmission.task_id).filter(LabSubmission.user_id == user_id).distinct().all()]
    lab_max = 0.0
    if lab_task_ids:
        lab_max = float(db.query(func.coalesce(func.sum(LabTask.marks), 0.0)).filter(LabTask.id.in_(lab_task_ids)).scalar() or 0.0)
    return {
        'scenario_score': float(scen_rows[0] or 0.0),
        'scenario_max': float(scen_rows[1] or 0.0),
        'mcq_score': float(mcq_rows[0] or 0.0),
        'mcq_max': float(mcq_max or 0.0),
        'lab_score': float(lab_reviewed_sum or 0.0),
        'lab_max': float(lab_max or 0.0),
        'lab_submitted': int(lab_submitted),
        'lab_reviewed': int(lab_reviewed),
    }

class StudentStatus(BaseModel):
    user_id: int
    username: str
    scenario_score: float
    scenario_max: float
    mcq_score: float
    mcq_max: float
    lab_score: float
    lab_max: float
    lab_submitted: int
    lab_reviewed: int
    can_generate_report: bool

@app.get('/admin/reporting/students', response_model=List[StudentStatus])
def admin_students_status(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    students = db.query(User).filter(User.role == 'student').all()
    out: List[StudentStatus] = []
    for s in students:
        stats = _user_attempt_or_aggregates(db, s.id)
        can = (stats['lab_submitted'] > 0) and (stats['lab_submitted'] == stats['lab_reviewed'])
        out.append(StudentStatus(
            user_id=s.id, username=s.username,
            scenario_score=stats['scenario_score'], scenario_max=stats['scenario_max'],
            mcq_score=stats['mcq_score'], mcq_max=stats['mcq_max'],
            lab_score=stats['lab_score'], lab_max=stats['lab_max'],
            lab_submitted=stats['lab_submitted'], lab_reviewed=stats['lab_reviewed'],
            can_generate_report=can,
        ))
    return out

class StudentStatusSingle(StudentStatus):
    total_percent: float

@app.get('/admin/user/{user_id}/status', response_model=StudentStatusSingle)
def admin_user_status(user_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    u = db.query(User).filter(User.id == user_id, User.role == 'student').first()
    if not u:
        raise HTTPException(404, detail='Student not found')
    stats = _user_attempt_or_aggregates(db, user_id)
    can = (stats['lab_submitted'] > 0) and (stats['lab_submitted'] == stats['lab_reviewed'])
    total = (stats['scenario_score'] + stats['mcq_score'] + stats['lab_score'])
    mtotal = max(0.0, (stats['scenario_max'] + stats['mcq_max'] + stats['lab_max']))
    pct = float(round((total / mtotal) * 100.0, 2)) if mtotal > 0 else 0.0
    return StudentStatusSingle(
        user_id=u.id, username=u.username,
        scenario_score=stats['scenario_score'], scenario_max=stats['scenario_max'],
        mcq_score=stats['mcq_score'], mcq_max=stats['mcq_max'],
        lab_score=stats['lab_score'], lab_max=stats['lab_max'],
        lab_submitted=stats['lab_submitted'], lab_reviewed=stats['lab_reviewed'],
        can_generate_report=can, total_percent=pct,
    )

def _render_pdf(username: str, stats: dict) -> bytes:
    try:
        from reportlab.lib.pagesizes import A4
        from reportlab.pdfgen import canvas
    except Exception:
        # Fallback: simple text bytes
        buf = io.StringIO()
        buf.write(f"Report Card for {username}\n")
        buf.write(f"Scenario: {stats['scenario_score']} / {stats['scenario_max']}\n")
        buf.write(f"MCQ: {stats['mcq_score']} / {stats['mcq_max']}\n")
        buf.write(f"Lab: {stats['lab_score']} / {stats['lab_max']}\n")
        total = (stats['scenario_score'] + stats['mcq_score'] + stats['lab_score'])
        mtotal = (stats['scenario_max'] + stats['mcq_max'] + stats['lab_max'])
        buf.write(f"Total: {total} / {mtotal}\n")
        return buf.getvalue().encode('utf-8')
    packet = io.BytesIO()
    c = canvas.Canvas(packet, pagesize=A4)
    y = 800
    c.setFont("Helvetica-Bold", 16)
    c.drawString(72, y, f"Report Card: {username}")
    y -= 30
    c.setFont("Helvetica", 12)
    date_str = datetime.utcnow().strftime('%Y-%m-%d %H:%M UTC')
    c.drawString(72, y, f"Generated: {date_str}")
    y -= 30
    lines = [
        f"Scenario: {stats['scenario_score']} / {stats['scenario_max']}",
        f"MCQ: {stats['mcq_score']} / {stats['mcq_max']}",
        f"Lab: {stats['lab_score']} / {stats['lab_max']}",
    ]
    total = (stats['scenario_score'] + stats['mcq_score'] + stats['lab_score'])
    mtotal = (stats['scenario_max'] + stats['mcq_max'] + stats['lab_max'])
    lines.append(f"Total: {total} / {mtotal}")
    for line in lines:
        c.drawString(72, y, line)
        y -= 22
    c.showPage()
    c.save()
    packet.seek(0)
    return packet.read()

@app.get('/admin/report_card/{user_id}')
def admin_report_card(user_id: int, db: Session = Depends(get_db), user: User = Depends(require_admin)):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(404, detail='User not found')
    stats = _user_attempt_or_aggregates(db, user_id)
    if not (stats['lab_submitted'] > 0 and stats['lab_submitted'] == stats['lab_reviewed']):
        raise HTTPException(400, detail='All lab submissions must be reviewed to generate report card')
    pdf_bytes = _render_pdf(u.username, stats)
    return StreamingResponse(io.BytesIO(pdf_bytes), media_type='application/pdf', headers={'Content-Disposition': f"attachment; filename={u.username}-report.pdf"})

@app.get('/admin/report_cards.zip')
def admin_report_cards_zip(db: Session = Depends(get_db), user: User = Depends(require_admin)):
    students = db.query(User).filter(User.role == 'student').all()
    mem = io.BytesIO()
    with zipfile.ZipFile(mem, mode='w', compression=zipfile.ZIP_DEFLATED) as zf:
        for s in students:
            stats = _user_attempt_or_aggregates(db, s.id)
            if stats['lab_submitted'] > 0 and stats['lab_submitted'] == stats['lab_reviewed']:
                data = _render_pdf(s.username, stats)
                zf.writestr(f"{s.username}-report.pdf", data)
    mem.seek(0)
    return StreamingResponse(mem, media_type='application/zip', headers={'Content-Disposition': 'attachment; filename=report-cards.zip'})
@app.get("/")
def root():
    return {"status": "ok", "service": "AI Exam Platform"}
