import csv
import io
import json
import os
import random
import sqlite3
from datetime import datetime, timedelta

import anthropic
from dotenv import load_dotenv
from flask import Flask, g, jsonify, render_template, request

load_dotenv()

app = Flask(__name__)
DATABASE = os.path.join(os.path.dirname(__file__), "vocab.db")


def get_db():
    if "db" not in g:
        g.db = sqlite3.connect(DATABASE)
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close_db(exc):
    db = g.pop("db", None)
    if db is not None:
        db.close()


def init_db():
    db = sqlite3.connect(DATABASE)
    db.executescript("""
        CREATE TABLE IF NOT EXISTS words (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lang_pair TEXT NOT NULL,
            term TEXT NOT NULL,
            translation TEXT NOT NULL,
            example1 TEXT,
            example2 TEXT,
            correct_count INTEGER DEFAULT 0,
            incorrect_count INTEGER DEFAULT 0,
            created_at TEXT NOT NULL
        );
        CREATE TABLE IF NOT EXISTS quiz_log (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            word_id INTEGER NOT NULL REFERENCES words(id),
            was_correct INTEGER NOT NULL,
            direction TEXT NOT NULL,
            quizzed_at TEXT NOT NULL
        );
    """)
    db.close()


# --- Routes ---


@app.route("/")
def index():
    return render_template("index.html")


@app.route("/api/words", methods=["GET"])
def get_words():
    db = get_db()
    lang_pair = request.args.get("lang_pair")
    if lang_pair:
        rows = db.execute(
            "SELECT * FROM words WHERE lang_pair = ? ORDER BY created_at DESC",
            (lang_pair,),
        ).fetchall()
    else:
        rows = db.execute(
            "SELECT * FROM words ORDER BY created_at DESC"
        ).fetchall()
    return jsonify([dict(r) for r in rows])


@app.route("/api/words", methods=["POST"])
def add_word():
    data = request.json
    db = get_db()
    cur = db.execute(
        "INSERT INTO words (lang_pair, term, translation, created_at) VALUES (?, ?, ?, ?)",
        (data["lang_pair"], data["term"].strip(), data["translation"].strip(),
         datetime.utcnow().isoformat()),
    )
    db.commit()
    word = db.execute("SELECT * FROM words WHERE id = ?", (cur.lastrowid,)).fetchone()
    return jsonify(dict(word)), 201


@app.route("/api/words/upload", methods=["POST"])
def upload_words():
    file = request.files.get("file")
    lang_pair = request.form.get("lang_pair")
    if not file or not lang_pair:
        return jsonify({"error": "Missing file or lang_pair"}), 400

    text = file.read().decode("utf-8-sig")
    reader = csv.reader(io.StringIO(text), delimiter=";")
    db = get_db()
    now = datetime.utcnow().isoformat()
    added = 0
    skipped = 0
    for row in reader:
        if len(row) < 2:
            skipped += 1
            continue
        term, translation = row[0].strip(), row[1].strip()
        if not term or not translation:
            skipped += 1
            continue
        db.execute(
            "INSERT INTO words (lang_pair, term, translation, created_at) VALUES (?, ?, ?, ?)",
            (lang_pair, term, translation, now),
        )
        added += 1
    db.commit()
    return jsonify({"added": added, "skipped": skipped})


@app.route("/api/words/<int:word_id>", methods=["DELETE"])
def delete_word(word_id):
    db = get_db()
    db.execute("DELETE FROM quiz_log WHERE word_id = ?", (word_id,))
    db.execute("DELETE FROM words WHERE id = ?", (word_id,))
    db.commit()
    return jsonify({"deleted": word_id})


# --- Quiz ---


def calc_weight(word):
    total = word["correct_count"] + word["incorrect_count"]
    if total == 0:
        return 5.0
    error_rate = word["incorrect_count"] / total
    w = 1.0 + 9.0 * error_rate
    if total < 5:
        w *= 1.5
    return w


@app.route("/api/quiz/next", methods=["GET"])
def quiz_next():
    db = get_db()
    lang_pair = request.args.get("lang_pair")
    if lang_pair:
        words = db.execute(
            "SELECT * FROM words WHERE lang_pair = ?", (lang_pair,)
        ).fetchall()
    else:
        words = db.execute("SELECT * FROM words").fetchall()

    if not words:
        return jsonify({"error": "No words available"}), 404

    words = [dict(w) for w in words]
    weights = [calc_weight(w) for w in words]
    chosen = random.choices(words, weights=weights, k=1)[0]
    # en-de: always ask English→German (forward only)
    if chosen["lang_pair"] == "en-de":
        direction = "forward"
    else:
        direction = random.choice(["forward", "reverse"])

    if direction == "forward":
        prompt = chosen["term"]
        answer = chosen["translation"]
    else:
        prompt = chosen["translation"]
        answer = chosen["term"]

    return jsonify({
        "word_id": chosen["id"],
        "lang_pair": chosen["lang_pair"],
        "direction": direction,
        "prompt": prompt,
        "answer": answer,
        "example1": chosen["example1"],
        "example2": chosen["example2"],
        "correct_count": chosen["correct_count"],
        "incorrect_count": chosen["incorrect_count"],
    })


@app.route("/api/quiz/answer", methods=["POST"])
def quiz_answer():
    data = request.json
    db = get_db()
    word_id = data["word_id"]
    was_correct = 1 if data["was_correct"] else 0

    if was_correct:
        db.execute("UPDATE words SET correct_count = correct_count + 1 WHERE id = ?", (word_id,))
    else:
        db.execute("UPDATE words SET incorrect_count = incorrect_count + 1 WHERE id = ?", (word_id,))

    db.execute(
        "INSERT INTO quiz_log (word_id, was_correct, direction, quizzed_at) VALUES (?, ?, ?, ?)",
        (word_id, was_correct, data["direction"], datetime.utcnow().isoformat()),
    )
    db.commit()
    return jsonify({"ok": True})


# --- Stats ---


@app.route("/api/stats", methods=["GET"])
def stats():
    db = get_db()
    since = (datetime.utcnow() - timedelta(days=7)).isoformat()
    rows = db.execute("""
        SELECT w.lang_pair,
               COUNT(*) as total,
               SUM(ql.was_correct) as correct,
               COUNT(*) - SUM(ql.was_correct) as incorrect
        FROM quiz_log ql
        JOIN words w ON w.id = ql.word_id
        WHERE ql.quizzed_at >= ?
        GROUP BY w.lang_pair
    """, (since,)).fetchall()

    result = {}
    for r in rows:
        result[r["lang_pair"]] = {
            "total": r["total"],
            "correct": r["correct"],
            "incorrect": r["incorrect"],
            "accuracy": round(r["correct"] / r["total"] * 100, 1) if r["total"] > 0 else 0,
        }
    return jsonify(result)


# --- LLM Example Generation ---


@app.route("/api/generate-examples", methods=["POST"])
def generate_examples():
    db = get_db()
    words = db.execute(
        "SELECT * FROM words WHERE example1 IS NULL"
    ).fetchall()
    words = [dict(w) for w in words]

    if not words:
        return jsonify({"updated": 0, "failed": 0, "already_have": 0, "message": "All words already have examples"})

    # Group by lang_pair
    by_lang = {}
    for w in words:
        by_lang.setdefault(w["lang_pair"], []).append(w)

    client = anthropic.Anthropic()
    updated = 0
    failed = 0

    for lang_pair, word_list in by_lang.items():
        lang_label = "Spanish-English" if lang_pair == "es-en" else "English-German"

        # Batch in groups of 30
        for i in range(0, len(word_list), 30):
            batch = word_list[i:i + 30]
            word_lines = "\n".join(
                f'{j+1}. {w["term"]} -> {w["translation"]}' for j, w in enumerate(batch)
            )

            source_lang = "English" if lang_pair == "en-de" else "Spanish"
            prompt = f"""You are a language learning assistant. For each word pair below, generate exactly 2 short example sentences that use the word naturally. Each sentence should be in {source_lang} only (no translations).

Language pair: {lang_label}
Words:
{word_lines}

Respond in this exact JSON format (no other text):
[
  {{
    "term": "...",
    "example1": "Sentence in {source_lang}.",
    "example2": "Another sentence in {source_lang}."
  }}
]

Rules:
- Sentences should be simple (A1-B1 level)
- Each sentence must use the given word
- Write sentences in {source_lang} only, no translations
- Return valid JSON only, no markdown fences"""

            try:
                response = client.messages.create(
                    model="claude-sonnet-4-20250514",
                    max_tokens=4096,
                    messages=[{"role": "user", "content": prompt}],
                )
                text = response.content[0].text.strip()
                # Strip markdown fences if present
                if text.startswith("```"):
                    text = text.split("\n", 1)[1]
                    text = text.rsplit("```", 1)[0]
                examples = json.loads(text)

                # Map by term for lookup
                ex_map = {e["term"]: e for e in examples}
                for w in batch:
                    ex = ex_map.get(w["term"])
                    if ex:
                        db.execute(
                            "UPDATE words SET example1 = ?, example2 = ? WHERE id = ?",
                            (ex.get("example1"), ex.get("example2"), w["id"]),
                        )
                        updated += 1
                    else:
                        failed += 1
            except Exception as e:
                print(f"Example generation error: {e}")
                import traceback
                traceback.print_exc()
                failed += len(batch)

    db.commit()
    total_with_examples = db.execute("SELECT COUNT(*) FROM words WHERE example1 IS NOT NULL").fetchone()[0]
    return jsonify({
        "updated": updated,
        "failed": failed,
        "total_with_examples": total_with_examples,
    })


if __name__ == "__main__":
    init_db()
    app.run(debug=True, port=5001)
