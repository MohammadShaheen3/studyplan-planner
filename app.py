"""StudyPlan Builder - backend (Flask).
Flow: upload syllabus -> extract text -> Claude extracts topics + questions (JSON)
      -> Python builds the weekly schedule -> JSON sent to the frontend."""
import json, math, os
from datetime import date, datetime, timedelta

import anthropic
from dotenv import load_dotenv
from flask import Flask, jsonify, request, send_from_directory
from pypdf import PdfReader

load_dotenv()
app = Flask(__name__, static_folder="static")
HAS_KEY = bool(os.getenv("ANTHROPIC_API_KEY", "").strip().startswith("sk-"))
client = anthropic.Anthropic() if HAS_KEY else None  # AI mode only if a key exists
MODEL = "claude-sonnet-4-5"

PROMPT = """You are a study coach. From the course outline below, return ONLY valid JSON
(no markdown fences) in this exact shape:
{"course": "name",
 "topics": [{"name": "short topic title", "difficulty": 1-3,
             "questions": ["practice question 1", "practice question 2", "practice question 3"]}]}
Rules: 6-14 topics in syllabus order; difficulty 3 = hardest; questions must be specific
to the topic and test understanding, not memorisation.

COURSE OUTLINE:
"""

def read_syllabus(file):
    if file.filename.lower().endswith(".pdf"):
        return "\n".join((p.extract_text() or "") for p in PdfReader(file).pages)
    return file.read().decode("utf-8", errors="ignore")

import re

def extract_topics_offline(text):
    """FREE mode (no AI): treat syllabus lines as topics, add template questions."""
    topics, seen = [], set()
    for line in text.splitlines():
        t = re.sub(r"^\s*(week|lecture|chapter|topic|unit)?\s*\d*\s*[:.)\-–]*\s*", "", line.strip(), flags=re.I)
        t = re.sub(r"^[\u2022*\-–\d.)\s]+", "", t).strip(" :-")
        if 4 <= len(t) <= 80 and len(t.split()) <= 12 and t.lower() not in seen:
            seen.add(t.lower())
            topics.append({"name": t, "difficulty": 2, "questions": [
                f"Explain '{t}' in your own words, as if teaching a friend.",
                f"Give one real-world example that uses '{t}'.",
                f"What are the key terms and common mistakes in '{t}'?"]})
    if len(topics) < 3:
        raise ValueError("Couldn't find enough topics. Put one topic per line.")
    return {"course": "Your course", "topics": topics[:14]}

def extract_topics(text):
    if not HAS_KEY:
        return extract_topics_offline(text)
    msg = client.messages.create(
        model=MODEL, max_tokens=4000,
        messages=[{"role": "user", "content": PROMPT + text[:20000]}])
    raw = msg.content[0].text.strip().strip("`")
    if raw.startswith("json"):
        raw = raw[4:]
    return json.loads(raw)

def build_schedule(topics, test_date, hours_per_week, start=None):
    """Spread topics over the weeks before the test; harder topics get more time.
    Last week is reserved for revision + mock test."""
    start = start or date.today()
    days_left = (test_date - start).days
    if days_left < 7:
        raise ValueError("Test date must be at least 7 days away.")
    weeks = max(2, math.ceil(days_left / 7))
    study_weeks = weeks - 1
    total_w = sum(t["difficulty"] for t in topics) or 1
    plan = [{"week": w + 1, "start": (start + timedelta(weeks=w)).isoformat(),
             "topics": [], "questions": [], "hours": hours_per_week} for w in range(study_weeks)]
    cum = 0.0
    for t in topics:
        mid = cum + t["difficulty"] / 2          # midpoint of this topic on the "effort" line
        week_i = min(int(mid / total_w * study_weeks), study_weeks - 1)
        plan[week_i]["topics"].append(t["name"])
        plan[week_i]["questions"] += [{"topic": t["name"], "q": q} for q in t["questions"]]
        cum += t["difficulty"]
    plan.append({"week": weeks, "start": (start + timedelta(weeks=weeks - 1)).isoformat(),
                 "topics": ["Revision + mock test"], "hours": hours_per_week,
                 "questions": [{"topic": "Revision", "q": "Do one timed past paper and review every mistake."}]})
    return plan

@app.get("/")
def index():
    return send_from_directory("static", "index.html")

@app.post("/api/plan")
def make_plan():
    try:
        f = request.files.get("syllabus")
        text = read_syllabus(f) if f else request.form.get("text", "")
        if len(text.strip()) < 50:
            return jsonify(error="Please upload a syllabus or paste its text."), 400
        test_date = datetime.strptime(request.form["test_date"], "%Y-%m-%d").date()
        hours = int(request.form.get("hours", 8))
        data = extract_topics(text)
        plan = build_schedule(data["topics"], test_date, hours)
        return jsonify(course=data.get("course", "Your course"),
                       test_date=test_date.isoformat(), plan=plan)
    except ValueError as e:
        return jsonify(error=str(e)), 400
    except Exception as e:
        return jsonify(error=f"Something went wrong: {e}"), 500

if __name__ == "__main__":
    app.run(debug=True, port=5000)
