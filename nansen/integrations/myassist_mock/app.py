"""Local synthetic test portal. NOT My assist; never expose to real applicants.

Run locally only: uvicorn nansen.integrations.myassist_mock.app:app --host 127.0.0.1 --port 8010
All data is synthetic, in-memory, and discarded on restart. No network calls.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from html import escape
from secrets import token_urlsafe
from typing import Literal

from fastapi import FastAPI, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse

Scenario = Literal["normal", "ambiguous_courses", "session_expired", "upload_failure", "unknown_question", "lost_confirmation", "existing_document", "recoverable_expiry", "layout_drift", "ambiguous_control"]
SCENARIOS = {"normal", "ambiguous_courses", "session_expired", "upload_failure", "unknown_question", "lost_confirmation", "existing_document", "recoverable_expiry", "layout_drift", "ambiguous_control"}
COOKIE = "nansen_mock_session"
COURSES = [
    {"remote_ref": "MOCK-CS-01", "university": "Example University", "programme": "Computer Science", "degree": "BSc", "semester": "Winter 2027/28"},
    {"remote_ref": "MOCK-CS-02", "university": "Example University", "programme": "Computer Science", "degree": "MSc", "semester": "Winter 2027/28"},
]


@dataclass
class Session:
    course: dict | None = None
    fields: dict = field(default_factory=dict)
    documents: list = field(default_factory=list)
    receipt: str | None = None
    submissions: int = 0
    expired: bool = False


def create_app(scenario: Scenario = "normal") -> FastAPI:
    if scenario not in SCENARIOS:
        raise ValueError("unknown mock scenario")
    app = FastAPI(title="Nansen synthetic mock portal", docs_url=None, redoc_url=None, openapi_url=None)
    sessions: dict[str, Session] = {}
    app.state.mock_sessions = sessions  # synthetic test-only introspection; not an HTTP endpoint

    def get_session(request: Request) -> Session:
        token = request.cookies.get(COOKIE, "")
        if scenario == "session_expired" or token not in sessions or sessions[token].expired:
            raise HTTPException(401, "Mock session expired or not signed in")
        return sessions[token]

    @app.get("/", response_class=HTMLResponse)
    def home(request: Request):
        session = sessions.get(request.cookies.get(COOKIE, ""))
        notice = '<strong>TEST PORTAL ONLY — NOT UNI-ASSIST. Synthetic data only.</strong>'
        if not session or session.expired or scenario == "session_expired":
            return f'''<!doctype html><html><body>{notice}<h1>Mock sign in</h1><p>No credentials required or accepted.</p><form action="/login" method="post"><button>Start synthetic session</button></form></body></html>'''
        course = escape(session.course["remote_ref"]) if session.course else "None"
        docs = ''.join(f'<li>{escape(d["filename"])} — {escape(d["category"])}</li>' for d in session.documents)
        return f'''<!doctype html><html><body>{notice}<h1>Mock applicant dashboard</h1>
        <p>Selected course: {course}</p><p>Application status: {"SUBMITTED" if session.receipt else "DRAFT"}</p>
        <ul>{docs}</ul><nav><a href="/courses">Courses</a> <a href="/form">Application form</a> <a href="/documents">Documents</a> <a href="/checkout">Checkout</a> <a href="/status">Status</a></nav>
        <form action="/logout" method="post"><button>End test session</button></form></body></html>'''

    @app.post("/login")
    def login(request: Request):
        old = sessions.get(request.cookies.get(COOKIE, ""))
        token = token_urlsafe(24)
        initial = [{"document_ref": "MOCK-DOC-1", "filename": "certificate.pdf", "category": "certificate"}] if scenario == "existing_document" else []
        # The test-only synthetic account can reauthenticate after deliberate expiry.
        # A fresh login with no expired cookie always creates an isolated account.
        if old and old.expired and scenario == "recoverable_expiry":
            sessions.pop(request.cookies.get(COOKIE, ""), None)
            old.expired = False
            sessions[token] = old
        else:
            sessions[token] = Session(documents=initial)
        r = RedirectResponse("/", status_code=303)
        r.set_cookie(COOKIE, token, httponly=True, samesite="strict")
        return r

    @app.post("/logout")
    def logout(request: Request):
        sessions.pop(request.cookies.get(COOKIE, ""), None)
        r = RedirectResponse("/", status_code=303)
        r.delete_cookie(COOKIE)
        return r

    @app.post("/test/expire")
    def expire(request: Request):
        if scenario != "recoverable_expiry":
            raise HTTPException(404, "Not available in this scenario")
        session = get_session(request)
        session.expired = True
        return JSONResponse({"mock_expired": True})

    @app.get("/courses", response_class=HTMLResponse)
    def courses(request: Request):
        get_session(request)
        if scenario == "layout_drift":
            return '<!doctype html><html><body><h1>Unexpected mock redesign</h1></body></html>'
        visible = COURSES if scenario == "ambiguous_courses" else COURSES[:1]
        items = ''.join(f'''<li>{escape(c['university'])} — {escape(c['programme'])} — {escape(c['degree'])} — {escape(c['semester'])}<form method="post" action="/courses/select"><input type="hidden" name="remote_ref" value="{escape(c['remote_ref'])}"><button>Select {escape(c['remote_ref'])}</button></form></li>''' for c in visible)
        if scenario == "ambiguous_control":
            items += items
        return f'<!doctype html><html><body><h1>Mock course search</h1><ul>{items}</ul><a href="/">Dashboard</a></body></html>'

    @app.post("/courses/select")
    def select_course(request: Request, remote_ref: str = Form(...)):
        s = get_session(request)
        if s.receipt:
            raise HTTPException(409, "Application already submitted")
        allowed = COURSES if scenario == "ambiguous_courses" else COURSES[:1]
        course = next((c for c in allowed if c["remote_ref"] == remote_ref), None)
        if not course:
            raise HTTPException(404, "Unknown synthetic course")
        s.course = course.copy()
        return RedirectResponse("/", status_code=303)

    @app.get("/form", response_class=HTMLResponse)
    def form(request: Request):
        s = get_session(request)
        unknown = '<label>New unknown question <input name="unknown_question"></label>' if scenario == "unknown_question" else ''
        return f'''<!doctype html><html><body><h1>Mock application form</h1><form action="/form" method="post"><label>Full name <input name="full_name" value="{escape(s.fields.get('full_name', ''), quote=True)}" required></label>{unknown}<button>Save draft</button></form><a href="/">Dashboard</a></body></html>'''

    @app.post("/form")
    def save_form(request: Request, full_name: str = Form(...)):
        s = get_session(request)
        if s.receipt:
            raise HTTPException(409, "Application already submitted")
        s.fields["full_name"] = full_name[:120]
        return RedirectResponse("/form", status_code=303)

    @app.get("/documents", response_class=HTMLResponse)
    def documents(request: Request):
        s = get_session(request)
        items = ''.join(f'<li>{escape(d["filename"])} — {escape(d["category"])}</li>' for d in s.documents)
        return f'''<!doctype html><html><body><h1>Mock shared documents</h1><ul>{items}</ul><form action="/documents" method="post" enctype="multipart/form-data"><label>Category <input name="category" required></label><label>PDF document <input type="file" name="file" accept=".pdf" required></label><button>Upload</button></form><a href="/">Dashboard</a></body></html>'''

    @app.post("/documents")
    async def upload(request: Request, category: str = Form(...), file: UploadFile = File(...)):
        s = get_session(request)
        if scenario == "upload_failure":
            raise HTTPException(503, "Synthetic upload failure")
        name = (file.filename or "").replace('\\', '/').rsplit('/', 1)[-1]
        if not name.lower().endswith('.pdf') or not category.strip() or len(name) > 120 or len(category) > 80:
            raise HTTPException(400, "Synthetic PDF and category required")
        # Do not store bytes. This is NOT a real upload validation or malware scan.
        await file.close()
        if any(d["filename"] == name and d["category"] == category for d in s.documents):
            raise HTTPException(409, "Synthetic document already exists")
        s.documents.append({"document_ref": f"MOCK-DOC-{len(s.documents)+1}", "filename": name, "category": category})
        return RedirectResponse("/documents", status_code=303)

    @app.get("/checkout", response_class=HTMLResponse)
    def checkout(request: Request):
        s = get_session(request)
        if not s.course:
            raise HTTPException(409, "Select a synthetic course first")
        course = s.course
        return f'''<!doctype html><html><body><h1>Mock checkout — no real payment</h1><p>{escape(course['university'])} — {escape(course['programme'])} — {escape(course['degree'])} — {escape(course['semester'])}</p><p>Test fee: EUR 75.00</p><p>Test payment and submission occur together.</p><form method="post" action="/checkout/submit"><button>Simulate student finalisation</button></form><a href="/">Dashboard</a></body></html>'''

    @app.post("/checkout/submit")
    def submit(request: Request):
        s = get_session(request)
        if s.receipt:
            raise HTTPException(409, "Already submitted; inspect status instead of retrying")
        if not s.course or not s.fields.get("full_name") or not s.documents:
            raise HTTPException(409, "Mock course, name and document required")
        s.submissions += 1
        s.receipt = "MOCK-RECEIPT-0001"
        if scenario == "lost_confirmation":
            return JSONResponse({"detail": "Synthetic lost confirmation: reconcile status; do not retry"}, status_code=503)
        return RedirectResponse("/status", status_code=303)

    @app.get("/status", response_class=HTMLResponse)
    def status(request: Request):
        s = get_session(request)
        if not s.receipt:
            return '<!doctype html><html><body><h1>Mock status</h1><p>DRAFT</p></body></html>'
        c = s.course
        return f'''<!doctype html><html><body><h1>Mock submission confirmation</h1><p>SUBMITTED</p><p>Receipt: {s.receipt}</p><p>{escape(c['remote_ref'])} — {escape(c['programme'])} — {escape(c['semester'])}</p><p>Simulated submissions: {s.submissions}</p><a href="/">Dashboard</a></body></html>'''

    return app


app = create_app()
