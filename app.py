import random
import string
import sqlite3
import threading
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for
from flask_socketio import SocketIO, join_room, emit

app = Flask(__name__)
app.secret_key = "changeme-in-production"
socketio = SocketIO(app, async_mode="threading")

DB_PATH = "rooms.db"
MAX_MESSAGES = 200  # messages stored per room

# In-memory: only tracks live WebSocket connections (lost on restart is fine)
active = {}  # { room_code: set(sid) }
db_lock = threading.Lock()


# ── Database ──────────────────────────────────────────────────────────────────

def get_db():
    conn = sqlite3.connect(DB_PATH, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")  # safe for concurrent access
    return conn


def init_db():
    with db_lock:
        conn = get_db()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS rooms (
                code TEXT PRIMARY KEY,
                created_at TEXT NOT NULL
            )
        """)
        conn.execute("""
            CREATE TABLE IF NOT EXISTS messages (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                room_code TEXT NOT NULL,
                nickname  TEXT NOT NULL,
                text      TEXT NOT NULL,
                time      TEXT NOT NULL
            )
        """)
        conn.commit()
        conn.close()


def room_exists(code):
    with db_lock:
        conn = get_db()
        row = conn.execute("SELECT 1 FROM rooms WHERE code = ?", (code,)).fetchone()
        conn.close()
        return row is not None


def create_room(code):
    with db_lock:
        conn = get_db()
        conn.execute("INSERT INTO rooms (code, created_at) VALUES (?, ?)",
                     (code, datetime.now().isoformat()))
        conn.commit()
        conn.close()


def get_messages(code):
    with db_lock:
        conn = get_db()
        rows = conn.execute(
            """SELECT nickname, text, time FROM messages
               WHERE room_code = ?
               ORDER BY id DESC LIMIT ?""",
            (code, MAX_MESSAGES)
        ).fetchall()
        conn.close()
        return [dict(r) for r in reversed(rows)]


def save_message(code, nickname, text, time):
    with db_lock:
        conn = get_db()
        conn.execute(
            "INSERT INTO messages (room_code, nickname, text, time) VALUES (?, ?, ?, ?)",
            (code, nickname, text, time)
        )
        # Trim old messages beyond MAX_MESSAGES
        conn.execute(
            """DELETE FROM messages WHERE room_code = ? AND id NOT IN (
                SELECT id FROM messages WHERE room_code = ? ORDER BY id DESC LIMIT ?
            )""",
            (code, code, MAX_MESSAGES)
        )
        conn.commit()
        conn.close()


def generate_code(length=6):
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))


def new_room_code():
    code = generate_code()
    while room_exists(code):
        code = generate_code()
    return code


# ── HTTP routes ───────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/create", methods=["POST"])
def create():
    nickname = request.form.get("nickname", "").strip()
    if not nickname:
        return redirect(url_for("index"))
    code = new_room_code()
    create_room(code)
    active[code] = set()
    return redirect(url_for("room", code=code, nickname=nickname))


@app.route("/join", methods=["POST"])
def join():
    nickname = request.form.get("nickname", "").strip()
    code = request.form.get("code", "").strip().upper()
    if not nickname or not code:
        return redirect(url_for("index"))
    if not room_exists(code):
        return render_template("index.html", error=f'Room "{code}" does not exist.')
    return redirect(url_for("room", code=code, nickname=nickname))


@app.route("/room/<code>")
def room(code):
    code = code.upper()
    nickname = request.args.get("nickname", "").strip()
    if not nickname or not room_exists(code):
        return redirect(url_for("index"))
    history = get_messages(code)
    return render_template("room.html", code=code, nickname=nickname, history=history)


# ── SocketIO events ───────────────────────────────────────────────────────────

@socketio.on("join")
def on_join(data):
    code = data.get("code", "").upper()
    nickname = data.get("nickname", "Anonymous")
    if not room_exists(code):
        return
    join_room(code)
    active.setdefault(code, set()).add(request.sid)
    emit("system", {"msg": f"{nickname} joined the room.",
                    "count": len(active[code])}, to=code)


@socketio.on("message")
def on_message(data):
    code = data.get("code", "").upper()
    nickname = data.get("nickname", "Anonymous")
    text = data.get("text", "").strip()
    if not text or not room_exists(code):
        return

    time = datetime.now().strftime("%H:%M")
    save_message(code, nickname, text, time)
    emit("message", {"nickname": nickname, "text": text, "time": time}, to=code)


@socketio.on("disconnect")
def on_disconnect():
    for code, sids in active.items():
        if request.sid in sids:
            sids.discard(request.sid)
            emit("system", {"msg": "Someone left the room.",
                            "count": len(sids)}, to=code)
            break


# ── Run ───────────────────────────────────────────────────────────────────────

init_db()

if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000, debug=True)
