import os
import json
import uuid
from flask import Flask, request, jsonify, render_template, session
from anthropic import Anthropic
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)
app.secret_key = os.getenv("SECRET_KEY", "interview-agent-secret")

client = Anthropic(api_key=os.getenv("ANTHROPIC_API_KEY"))

# ─────────────────────────────────────────────
# Role & skill definitions
# ─────────────────────────────────────────────
ROLES = {
    "Business Analyst (1-3 years)": {
        "skills": ["SQL", "Excel", "Stakeholder Management", "Data Analysis", "Communication", "Requirements Gathering", "Documentation"],
        "description": "Business Analyst focusing on data analysis, requirements gathering, and stakeholder communication"
    },
    "Software Engineer (1-3 years)": {
        "skills": ["Python", "JavaScript", "Data Structures", "System Design", "Problem Solving", "Git", "Testing"],
        "description": "Software Engineer with focus on coding, problem solving, and system design"
    },
    "Data Scientist (1-3 years)": {
        "skills": ["Python", "Machine Learning", "Statistics", "SQL", "Data Visualization", "Feature Engineering", "Communication"],
        "description": "Data Scientist focused on ML, statistics, and data analysis"
    },
    "Product Manager (1-3 years)": {
        "skills": ["Product Strategy", "User Research", "Roadmapping", "Stakeholder Management", "Data Analysis", "Communication", "Agile"],
        "description": "Product Manager focused on strategy, user research, and product execution"
    }
}

MAX_QUESTIONS = 5

# In-memory interview store (keyed by interview_id)
interviews: dict = {}


# ─────────────────────────────────────────────
# Prompt builders
# ─────────────────────────────────────────────

def build_opening_prompt(candidate: dict) -> str:
    skills_str = json.dumps(candidate.get("skills", {}), indent=2)
    return f"""You are a warm, professional interviewer conducting a job interview for a {candidate.get("role", "professional")} position.

Candidate Profile:
- Name: {candidate.get("name", "Candidate")}
- Years of Experience: {candidate.get("experience", "1-3")} years
- Self-Rated Skills (scale 1-5): {skills_str}

Generate a brief, friendly opening message that:
1. Welcomes the candidate by first name
2. Briefly explains the format (voice interview, ~{MAX_QUESTIONS} questions)
3. Asks a warm opening question about their background or a skill they rated highest

Rules:
- Keep it under 80 words total
- Sound human and conversational, not robotic
- Ask exactly ONE question

Return ONLY valid JSON (no markdown, no extra text):
{{
  "next_question": "<your full opening message + first question>"
}}"""


def build_eval_prompt(candidate: dict, chat_history: list, answer: str, questions_left: int) -> str:
    skills_str = json.dumps(candidate.get("skills", {}), indent=2)

    history_lines = []
    for msg in chat_history:
        role_label = "Interviewer" if msg["role"] == "assistant" else "Candidate"
        history_lines.append(f"{role_label}: {msg['content']}")
    history_str = "\n\n".join(history_lines)

    if questions_left > 0:
        next_instruction = f"""3. Generate the NEXT interview question ({MAX_QUESTIONS - questions_left + 1} of {MAX_QUESTIONS} total remaining: {questions_left})

Adaptation rules for next question:
- Skill rated 1-2 → ask foundational/conceptual question
- Skill rated 3   → ask a practical scenario-based question
- Skill rated 4-5 → ask a deep-dive or design/architecture question
- Weak answer     → follow up with a simpler clarifying question on same topic
- Strong answer   → raise difficulty or pivot to an adjacent topic
- Ask exactly ONE question, keep it conversational (under 40 words)"""
    else:
        next_instruction = '3. Set "next_question" to an empty string — no more questions needed'

    return f"""You are an expert technical interviewer for a {candidate.get("role", "professional")} role.

Candidate Profile:
- Name: {candidate.get("name", "Candidate")}
- Experience: {candidate.get("experience", "1-3")} years
- Self-Rated Skills (1-5): {skills_str}

Full Conversation So Far:
{history_str}

Latest Candidate Answer:
\"{answer}\"

Your tasks:
1. Score the latest answer (1–10, be calibrated: 5 = adequate, 7 = good, 9+ = excellent)
2. Identify the key knowledge gap in one sentence (or "None" if the answer was strong)
{next_instruction}

Return ONLY valid JSON (no markdown, no extra text):
{{
  "score": <integer 1-10>,
  "gap": "<gap description or None>",
  "next_question": "<next question text or empty string>"
}}"""


# ─────────────────────────────────────────────
# Scoring
# ─────────────────────────────────────────────

def calculate_final_score(candidate: dict, scores: list) -> dict:
    if not scores:
        return {"final_score": 0, "scores": [], "band": "N/A", "recommendation": "No data"}

    skills = candidate.get("skills", {})
    avg_rating = sum(skills.values()) / len(skills) if skills else 3.0

    # Advanced formula per spec:
    # R_norm = R / 5,  S_norm = S / 10
    # Score_i = (0.7 * S_norm + 0.3 * (1 - |S_norm - R_norm|)) * 100
    r_norm = avg_rating / 5.0
    per_q = []
    for s in scores:
        s_norm = s / 10.0
        advanced = (0.7 * s_norm + 0.3 * (1.0 - abs(s_norm - r_norm))) * 100.0
        per_q.append(round(advanced, 1))

    final_score = round(sum(per_q) / len(per_q), 1)
    simple_avg = round((sum(scores) / len(scores)) * 10, 1)  # scale 1-10 → 1-100

    if final_score >= 80:
        band = "Excellent"
        recommendation = "Strong hire recommendation"
        color = "#22c55e"
    elif final_score >= 65:
        band = "Good"
        recommendation = "Hire recommendation"
        color = "#84cc16"
    elif final_score >= 50:
        band = "Average"
        recommendation = "Consider with reservations"
        color = "#f59e0b"
    else:
        band = "Below Average"
        recommendation = "Not recommended at this time"
        color = "#ef4444"

    return {
        "raw_scores": scores,
        "per_question_scores": per_q,
        "simple_average": simple_avg,
        "final_score": final_score,
        "band": band,
        "recommendation": recommendation,
        "color": color,
    }


# ─────────────────────────────────────────────
# Routes
# ─────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/roles", methods=["GET"])
def get_roles():
    return jsonify({"roles": list(ROLES.keys())})


@app.route("/api/skills", methods=["GET"])
def get_skills():
    role = request.args.get("role", "")
    skills = ROLES.get(role, {}).get("skills", [])
    return jsonify({"skills": skills})


@app.route("/api/start", methods=["POST"])
def start_interview():
    data = request.get_json(force=True)

    candidate = {
        "name": data.get("name", "Candidate").strip(),
        "age": data.get("age", ""),
        "experience": data.get("experience", "1-3"),
        "email": data.get("email", ""),
        "mobile": data.get("mobile", ""),
        "role": data.get("role", ""),
        "skills": data.get("skills", {}),
    }

    # Generate opening question
    prompt = build_opening_prompt(candidate)
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=400,
        messages=[{"role": "user", "content": prompt}],
    )
    result = json.loads(response.content[0].text.strip())
    first_question = result["next_question"]

    interview_id = str(uuid.uuid4())
    interviews[interview_id] = {
        "candidate": candidate,
        "chat_history": [{"role": "assistant", "content": first_question}],
        "scores": [],
        "answers_given": 0,
    }

    return jsonify({
        "interview_id": interview_id,
        "question": first_question,
        "question_number": 1,
        "total_questions": MAX_QUESTIONS,
    })


@app.route("/api/respond", methods=["POST"])
def respond():
    data = request.get_json(force=True)
    interview_id = data.get("interview_id", "")
    answer = data.get("answer", "").strip()

    if interview_id not in interviews:
        return jsonify({"error": "Interview session not found"}), 404

    interview = interviews[interview_id]
    candidate = interview["candidate"]
    chat_history = interview["chat_history"]

    # Append candidate answer to history
    chat_history.append({"role": "user", "content": answer})
    interview["answers_given"] += 1
    answers_given = interview["answers_given"]
    questions_left = MAX_QUESTIONS - answers_given  # how many Q's remain after this one

    # Evaluate + (optionally) ask next question
    prompt = build_eval_prompt(candidate, chat_history, answer, questions_left)
    response = client.messages.create(
        model="claude-opus-4-6",
        max_tokens=500,
        messages=[{"role": "user", "content": prompt}],
    )
    result = json.loads(response.content[0].text.strip())

    score = result.get("score", 5)
    gap = result.get("gap", "")
    next_q = result.get("next_question", "").strip()

    interview["scores"].append(score)

    # Interview finished
    if answers_given >= MAX_QUESTIONS:
        final_data = calculate_final_score(candidate, interview["scores"])
        return jsonify({"done": True, **final_data})

    # More questions remain
    chat_history.append({"role": "assistant", "content": next_q})
    return jsonify({
        "done": False,
        "score": score,
        "gap": gap,
        "question": next_q,
        "question_number": answers_given + 1,
        "total_questions": MAX_QUESTIONS,
    })


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))
    print(f"\n🎤  Interview Agent running → http://localhost:{port}\n")
    app.run(debug=True, port=port)
