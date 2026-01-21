from flask import Flask, render_template, request, session, redirect, url_for, flash, jsonify
import json
import random
from datetime import datetime
import sqlite3
import os
import google.generativeai as genai
from dotenv import load_dotenv
from werkzeug.security import generate_password_hash, check_password_hash
from functools import wraps
import pdfkit  # pip install pdfkit

# --- AI Setup (Gemini) ---
load_dotenv()
genai.configure(api_key=os.getenv("GEMINI_API_KEY"))
gemini_model = genai.GenerativeModel("gemini-2.0-flash")

app = Flask(__name__)
app.secret_key = "testprep2026_ultra_secure_2025"

# --- PDF Configuration (for Windows) ---
try:
    pdfkit_config = pdfkit.configuration(wkhtmltopdf='C:/Program Files/wkhtmltopdf/bin/wkhtmltopdf.exe')
except:
    pdfkit_config = None


# --- Custom filter for displaying current date/time in templates ---
@app.context_processor
def utility_processor():
    def strftime(format_str):
        return datetime.now().strftime(format_str)
    return dict(strftime=strftime)


# ----------------------------
# Database Setup
# ----------------------------
def init_db():
    conn = sqlite3.connect('users.db')
    c = conn.cursor()
    c.execute('''CREATE TABLE IF NOT EXISTS users 
                 (id INTEGER PRIMARY KEY, name TEXT, email TEXT UNIQUE, password TEXT)''')
    c.execute('''CREATE TABLE IF NOT EXISTS progress 
                 (id INTEGER PRIMARY KEY, user_id INTEGER, date TEXT, subject TEXT, correct INTEGER, total INTEGER)''')
    conn.commit()
    conn.close()


# ----------------------------
# Load Questions from JSON
# ----------------------------
SUBJECTS = ['math', 'physics', 'english', 'uzbek']
QUESTIONS = {}
for subj in SUBJECTS:
    path = f'data/{subj}.json'
    if os.path.exists(path):
        with open(path, 'r', encoding='utf-8') as f:
            QUESTIONS[subj] = json.load(f)
    else:
        QUESTIONS[subj] = []


# ----------------------------
# Login Required Decorator
# ----------------------------
def login_required(f):
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            flash("Please log in first.", "warning")
            return redirect(url_for('login'))
        return f(*args, **kwargs)
    return decorated


# ----------------------------
# Home → Dashboard Redirect
# ----------------------------
@app.route('/')
@login_required
def index():
    return redirect(url_for('dashboard'))


# ----------------------------
# Dashboard
# ----------------------------
@app.route('/dashboard')
@login_required
def dashboard():
    conn = sqlite3.connect('users.db')
    c = conn.cursor()
    c.execute("SELECT date, correct, total FROM progress WHERE user_id = ? ORDER BY date DESC LIMIT 10", (session['user_id'],))
    data = c.fetchall()
    conn.close()

    dates = [row[0] for row in data]
    scores = [round(row[1]/row[2]*100, 1) if row[2] else 0 for row in data]

    stats = {
        'total_tests': len(data),
        'avg_score': round(sum(scores)/len(scores), 1) if scores else 0,
        'best_score': max(scores) if scores else 0
    }

    return render_template('dashboard.html',
                           username=session['username'],
                           stats=stats,
                           dates=json.dumps(dates),
                           scores=json.dumps(scores))


# ----------------------------
# Register
# ----------------------------
@app.route('/register', methods=['GET', 'POST'])
def register():
    if request.method == 'POST':
        name = request.form['name'].strip()
        email = request.form['email'].lower().strip()
        password = request.form['password']

        if len(password) < 6:
            flash("Password must be at least 6 characters long.", "danger")
            return redirect(url_for('register'))

        conn = sqlite3.connect('users.db')
        c = conn.cursor()
        try:
            c.execute("INSERT INTO users (name, email, password) VALUES (?, ?, ?)",
                      (name, email, generate_password_hash(password)))
            conn.commit()
            flash("Account created successfully!", "success")
            return redirect(url_for('login'))
        except sqlite3.IntegrityError:
            flash("That email is already registered!", "danger")
        finally:
            conn.close()
    return render_template('register.html')


# ----------------------------
# Login
# ----------------------------
@app.route('/login', methods=['GET', 'POST'])
def login():
    if request.method == 'POST':
        email = request.form['email'].lower().strip()
        password = request.form['password']
        conn = sqlite3.connect('users.db')
        c = conn.cursor()
        c.execute("SELECT id, name, password FROM users WHERE email = ?", (email,))
        user = c.fetchone()
        conn.close()

        if user and check_password_hash(user[2], password):
            session['user_id'] = user[0]
            session['username'] = user[1]
            flash(f"Welcome, {user[1]}!", "success")
            return redirect(url_for('dashboard'))
        flash("Incorrect email or password!", "danger")
    return render_template('login.html')


# ----------------------------
# Logout
# ----------------------------
@app.route('/logout')
def logout():
    session.clear()
    flash("You have successfully logged out.", "info")
    return redirect(url_for('login'))


# ----------------------------
# Subjects Page
# ----------------------------
@app.route('/subjects')
@login_required
def subjects():
    return render_template('subjects.html', username=session['username'])


# ----------------------------
# AI-Generated Custom Quiz (Gemini)
# ----------------------------
@app.route('/ai_quiz', methods=['GET', 'POST'])
@login_required
def ai_quiz():
    if request.method == 'POST':
        subject = request.form['subject']
        count = int(request.form['count'])
        difficulty = request.form['difficulty']

        # Prompt: faqat matn variantlar bilan va correct ham matn
        prompt = f"""
        Create {count} multiple-choice questions in {subject} at {difficulty} level.
        Each question must include:
        - Question text
        - 4 options (text, not letters)
        - Correct answer (exact text from options)
        - Short explanation
        Return JSON with key 'questions', format example:
        {{
          "questions": [
            {{
              "question": "Which number is greater?",
              "options": ["12", "15", "10", "20"],
              "correct": "15",
              "explanation": "15 is greater than 12."
            }}
          ]
        }}
        """

        try:
            response = gemini_model.generate_content(prompt)
            raw = response.text.strip()

            if raw.startswith("```json"):
                raw = raw.replace("```json", "").replace("```", "").strip()

            data = json.loads(raw)
            ai_questions = data.get('questions', [])

            if not ai_questions:
                flash("AI could not create any questions.", "danger")
                return redirect(url_for('subjects'))

            formatted = []
            for i, q in enumerate(ai_questions[:count]):
                options = q.get('options', [])
                formatted.append({
                    'index': i,
                    'q': q.get('question', ''),
                    'options': options,
                    'answer': q.get('correct', options[0] if options else ''),
                    'explanation': q.get('explanation', 'No explanation provided.')
                })

            session['quiz'] = formatted
            session['subject'] = f"{subject} (AI)"
            session['answers'] = {}

            return render_template('quiz.html',
                                   questions=formatted,
                                   subject=session['subject'],
                                   username=session['username'])

        except Exception as e:
            flash(f"Gemini service error: {e}", "danger")
            return redirect(url_for('subjects'))

    return render_template('ai_quiz.html', username=session['username'])

# ----------------------------
# Regular Quiz (from local JSON)
# ----------------------------
@app.route('/quiz/ready')
@login_required
def quiz_ready():
    subject = request.args.get('subject', 'all').lower()

    if subject == 'all':
        all_q = [q for s in SUBJECTS for q in QUESTIONS.get(s, [])]
        if not all_q:
            flash("No questions found.", "warning")
            return redirect(url_for('subjects'))
        selected = random.sample(all_q, min(5, len(all_q)))
        subject_name = "Mixed"
    else:
        if subject not in QUESTIONS or not QUESTIONS[subject]:
            flash(f"No questions found for {subject.title()}.", "warning")
            return redirect(url_for('subjects'))
        selected = random.sample(QUESTIONS[subject], min(5, len(QUESTIONS[subject])))
        subject_name = subject.title()

    for i, q in enumerate(selected):
        q['index'] = i

    session['quiz'] = selected
    session['subject'] = subject_name
    session['answers'] = {}

    return render_template('quiz.html', questions=selected, subject=subject_name, username=session['username'])


# ----------------------------
# Submit Answers + AI Feedback + PDF Save (Gemini)
# ----------------------------
@app.route('/submit', methods=['POST'])
@login_required
def submit():
    quiz = session.get('quiz', [])
    if not quiz:
        flash("Test session was lost. Please restart.", "danger")
        return redirect(url_for('subjects'))

    answers = request.form.to_dict()
    correct = 0
    details = []

    for q in quiz:
        idx = str(q['index'])
        user_ans = answers.get(f'q{idx}')
        is_correct = user_ans == q['answer']
        if is_correct:
            correct += 1
        details.append({
            'question': q['q'],
            'user': user_ans or "No answer given",
            'correct': q['answer'],
            'explanation': q.get('explanation', 'No explanation.'),
            'is_correct': is_correct
        })

    # Save progress in DB
    conn = sqlite3.connect('users.db')
    c = conn.cursor()
    c.execute("INSERT INTO progress (user_id, date, subject, correct, total) VALUES (?, ?, ?, ?, ?)",
              (session['user_id'], datetime.now().strftime('%Y-%m-%d'), session['subject'], correct, len(quiz)))
    conn.commit()
    conn.close()

    score = correct / len(quiz)
    if score < 0.5:
        plan = "Weak performance. You should study at least 2 hours daily."
    elif score < 0.8:
        plan = "Good! Try to increase your pace."
    else:
        plan = "Excellent! Move on to full tests."

    # --- Gemini Feedback ---
    feedback_prompt = f"""
    The student completed the {session['subject']} test.
    Total questions: {len(quiz)}, Correct answers: {correct} ({score:.1%})
    Weak questions:
    {json.dumps([d['question'] for d in details if not d['is_correct']], ensure_ascii=False, indent=2)}
    Give 3-5 sentences of personalized study advice.
    """

    try:
        response = gemini_model.generate_content(
            f"You are a helpful study assistant. Be positive and clear.\n\n{feedback_prompt}"
        )
        ai_feedback = response.text.strip()
    except Exception:
        ai_feedback = "Gemini feedback service is temporarily unavailable."

    session['last_result'] = {
        'correct': correct, 'total': len(quiz), 'details': details,
        'plan': plan, 'subject': session['subject'],
        'ai_feedback': ai_feedback, 'username': session['username']
    }

    return render_template('result.html',
                           correct=correct, total=len(quiz), details=details,
                           plan=plan, subject=session['subject'],
                           ai_feedback=ai_feedback, username=session['username'])


# ----------------------------
# Export PDF
# ----------------------------
@app.route('/export-pdf')
@login_required
def export_pdf():
    if not pdfkit_config:
        flash("PDF service is not available.", "danger")
        return redirect(url_for('subjects'))

    result = session.get('last_result', {})
    if not result:
        flash("No result found for PDF export.", "danger")
        return redirect(url_for('subjects'))

    html = render_template('result_pdf.html', **result)
    pdf = pdfkit.from_string(html, False, configuration=pdfkit_config)
    response = app.response_class(pdf, mimetype='application/pdf')
    response.headers['Content-Disposition'] = 'attachment; filename=test_result.pdf'
    return response


# ----------------------------
# Run App
# ----------------------------
if __name__ == '__main__':
    os.makedirs('data', exist_ok=True)
    init_db()
    app.run(debug=False, host='0.0.0.0', port=5000)
