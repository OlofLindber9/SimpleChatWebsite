import random
import string
from datetime import datetime
from flask import Flask, render_template, request, redirect, url_for, abort
from flask_socketio import SocketIO, join_room, leave_room, emit

app = Flask(__name__)
app.secret_key = "changeme-in-production"
socketio = SocketIO(app, async_mode="threading")

# { room_code: { "messages": [...], "members": set() } }
rooms = {}

MAX_MESSAGES = 100  # Keep last N messages in memory


def generate_code(length=6):
    return "".join(random.choices(string.ascii_uppercase + string.digits, k=length))


def make_room():
    code = generate_code()
    while code in rooms:
        code = generate_code()
    rooms[code] = {"messages": [], "members": set()}
    return code


# ── HTTP routes ──────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template("index.html")


@app.route("/create", methods=["POST"])
def create():
    nickname = request.form.get("nickname", "").strip()
    if not nickname:
        return redirect(url_for("index"))
    code = make_room()
    return redirect(url_for("room", code=code, nickname=nickname))


@app.route("/join", methods=["POST"])
def join():
    nickname = request.form.get("nickname", "").strip()
    code = request.form.get("code", "").strip().upper()
    if not nickname or not code:
        return redirect(url_for("index"))
    if code not in rooms:
        return render_template("index.html", error=f'Room "{code}" does not exist.')
    return redirect(url_for("room", code=code, nickname=nickname))


@app.route("/room/<code>")
def room(code):
    code = code.upper()
    nickname = request.args.get("nickname", "").strip()
    if not nickname or code not in rooms:
        return redirect(url_for("index"))
    return render_template("room.html", code=code, nickname=nickname,
                           history=rooms[code]["messages"])


# ── SocketIO events ──────────────────────────────────────────────────────────

@socketio.on("join")
def on_join(data):
    code = data.get("code", "").upper()
    nickname = data.get("nickname", "Anonymous")
    if code not in rooms:
        return
    join_room(code)
    rooms[code]["members"].add(request.sid)
    emit("system", {"msg": f"{nickname} joined the room.", "count": len(rooms[code]["members"])},
         to=code)


@socketio.on("message")
def on_message(data):
    code = data.get("code", "").upper()
    nickname = data.get("nickname", "Anonymous")
    text = data.get("text", "").strip()
    if not text or code not in rooms:
        return

    entry = {
        "nickname": nickname,
        "text": text,
        "time": datetime.now().strftime("%H:%M"),
    }
    rooms[code]["messages"].append(entry)
    if len(rooms[code]["messages"]) > MAX_MESSAGES:
        rooms[code]["messages"].pop(0)

    emit("message", entry, to=code)


@socketio.on("disconnect")
def on_disconnect():
    for code, data in rooms.items():
        if request.sid in data["members"]:
            data["members"].discard(request.sid)
            emit("system", {"msg": "Someone left the room.", "count": len(data["members"])},
                 to=code)
            break


if __name__ == "__main__":
    socketio.run(app, host="0.0.0.0", port=5000, debug=True)
