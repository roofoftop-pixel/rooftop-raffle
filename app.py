from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from datetime import datetime
import sqlite3, random, os, hashlib, hmac, json, requests
from werkzeug.utils import secure_filename

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'rooftop-secret-2026')

DB = 'raffle.db'
BOT_TOKEN = os.environ.get('BOT_TOKEN', '8206230102:AAEZJtqRo0bzwYdlb-HB4AnMOR-aZa50kI0')
BOT_USERNAME = 'RoTArmybot'
UPLOAD_FOLDER = 'static/uploads'
ALLOWED_EXTENSIONS = {'png', 'jpg', 'jpeg', 'gif', 'webp'}

app.config['UPLOAD_FOLDER'] = UPLOAD_FOLDER
app.config['MAX_CONTENT_LENGTH'] = 10 * 1024 * 1024  # 10MB max

def allowed_file(filename):
    return '.' in filename and filename.rsplit('.', 1)[1].lower() in ALLOWED_EXTENSIONS

def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_id TEXT UNIQUE NOT NULL,
        telegram_username TEXT,
        telegram_first_name TEXT,
        telegram_photo TEXT,
        twitter_username TEXT,
        twitter_verified INTEGER DEFAULT 0,
        points INTEGER DEFAULT 0,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS raffles (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        prize_pool TEXT NOT NULL,
        ticket_price INTEGER NOT NULL,
        draw_date TIMESTAMP NOT NULL,
        status TEXT DEFAULT 'active',
        winner_id INTEGER,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (winner_id) REFERENCES users(id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS tickets (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        raffle_id INTEGER NOT NULL,
        quantity INTEGER DEFAULT 1,
        purchased_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (raffle_id) REFERENCES raffles(id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS events (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title TEXT NOT NULL,
        description TEXT,
        status TEXT DEFAULT 'active',
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS tasks (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        event_id INTEGER NOT NULL,
        title TEXT NOT NULL,
        description TEXT,
        tweet_url TEXT,
        points_reward INTEGER DEFAULT 100,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (event_id) REFERENCES events(id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS submissions (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        task_id INTEGER NOT NULL,
        screenshot_path TEXT,
        status TEXT DEFAULT 'pending',
        reviewed_at TIMESTAMP,
        reviewer_note TEXT,
        submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id),
        FOREIGN KEY (task_id) REFERENCES tasks(id),
        UNIQUE(user_id, task_id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS point_logs (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        user_id INTEGER NOT NULL,
        points INTEGER NOT NULL,
        reason TEXT,
        created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
        FOREIGN KEY (user_id) REFERENCES users(id)
    )''')

    c.execute('''CREATE TABLE IF NOT EXISTS admins (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        username TEXT UNIQUE NOT NULL,
        password_hash TEXT NOT NULL
    )''')

    pw = hashlib.sha256('admin123'.encode()).hexdigest()
    c.execute('INSERT OR IGNORE INTO admins (username, password_hash) VALUES (?, ?)', ('admin', pw))
    conn.commit()
    conn.close()

# ─── TELEGRAM LOGIN VERIFICATION ──────────────────────────────────────────────

def verify_telegram_login(data):
    check_hash = data.pop('hash', None)
    if not check_hash:
        return False
    data_check_arr = sorted([f"{k}={v}" for k, v in data.items()])
    data_check_string = '\n'.join(data_check_arr)
    secret_key = hashlib.sha256(BOT_TOKEN.encode()).digest()
    computed_hash = hmac.new(secret_key, data_check_string.encode(), hashlib.sha256).hexdigest()
    return computed_hash == check_hash

# ─── HELPERS ──────────────────────────────────────────────────────────────────

def get_active_raffle():
    conn = get_db()
    r = conn.execute("SELECT * FROM raffles WHERE status='active' ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return r

def get_user_tickets(user_id, raffle_id):
    conn = get_db()
    row = conn.execute("SELECT SUM(quantity) as total FROM tickets WHERE user_id=? AND raffle_id=?", (user_id, raffle_id)).fetchone()
    conn.close()
    return row['total'] or 0

def get_total_tickets(raffle_id):
    conn = get_db()
    row = conn.execute("SELECT SUM(quantity) as total FROM tickets WHERE raffle_id=?", (raffle_id,)).fetchone()
    conn.close()
    return row['total'] or 0

def login_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'user_id' not in session:
            return redirect(url_for('index'))
        return f(*args, **kwargs)
    return decorated

def admin_required(f):
    from functools import wraps
    @wraps(f)
    def decorated(*args, **kwargs):
        if 'admin' not in session:
            return redirect(url_for('admin_login'))
        return f(*args, **kwargs)
    return decorated

# ─── USER ROUTES ──────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('login.html', bot_username=BOT_USERNAME)

@app.route('/telegram-callback')
def telegram_callback():
    data = dict(request.args)
    if not verify_telegram_login(dict(data)):
        flash('Telegram verification failed. Try again.', 'error')
        return redirect(url_for('index'))

    tg_id = str(request.args.get('id'))
    username = request.args.get('username', '')
    first_name = request.args.get('first_name', '')
    photo = request.args.get('photo_url', '')

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE telegram_id=?", (tg_id,)).fetchone()
    if not user:
        conn.execute("INSERT INTO users (telegram_id, telegram_username, telegram_first_name, telegram_photo) VALUES (?,?,?,?)",
                     (tg_id, username, first_name, photo))
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE telegram_id=?", (tg_id,)).fetchone()
    else:
        conn.execute("UPDATE users SET telegram_username=?, telegram_first_name=?, telegram_photo=? WHERE telegram_id=?",
                     (username, first_name, photo, tg_id))
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE telegram_id=?", (tg_id,)).fetchone()
    conn.close()

    session['user_id'] = user['id']
    session['username'] = username or first_name
    return redirect(url_for('dashboard'))

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

@app.route('/dashboard')
@login_required
def dashboard():
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (session['user_id'],)).fetchone()
    raffle = get_active_raffle()
    user_tickets = 0
    total_tickets = 0
    if raffle:
        user_tickets = get_user_tickets(user['id'], raffle['id'])
        total_tickets = get_total_tickets(raffle['id'])

    events = conn.execute("SELECT * FROM events WHERE status='active' ORDER BY created_at DESC").fetchall()
    events_with_tasks = []
    for event in events:
        tasks = conn.execute("SELECT * FROM tasks WHERE event_id=?", (event['id'],)).fetchall()
        tasks_with_status = []
        for task in tasks:
            sub = conn.execute("SELECT * FROM submissions WHERE user_id=? AND task_id=?",
                               (user['id'], task['id'])).fetchone()
            tasks_with_status.append({'task': task, 'submission': sub})
        events_with_tasks.append({'event': event, 'tasks': tasks_with_status})

    logs = conn.execute("SELECT * FROM point_logs WHERE user_id=? ORDER BY created_at DESC LIMIT 10", (user['id'],)).fetchall()
    past_raffles = conn.execute("""
        SELECT r.*, u.telegram_username as winner_name
        FROM raffles r LEFT JOIN users u ON r.winner_id = u.id
        WHERE r.status='completed' ORDER BY r.draw_date DESC LIMIT 5
    """).fetchall()
    conn.close()

    return render_template('dashboard.html', user=user, raffle=raffle,
                           user_tickets=user_tickets, total_tickets=total_tickets,
                           events_with_tasks=events_with_tasks, logs=logs,
                           past_raffles=past_raffles)

@app.route('/connect-twitter', methods=['POST'])
@login_required
def connect_twitter():
    twitter_username = request.form.get('twitter_username', '').strip().lstrip('@')
    if not twitter_username:
        flash('Enter your Twitter username', 'error')
        return redirect(url_for('dashboard'))
    conn = get_db()
    conn.execute("UPDATE users SET twitter_username=?, twitter_verified=1 WHERE id=?",
                 (twitter_username, session['user_id']))
    conn.commit()
    conn.close()
    flash(f'Twitter @{twitter_username} linked successfully!', 'success')
    return redirect(url_for('dashboard'))

@app.route('/submit-task/<int:task_id>', methods=['POST'])
@login_required
def submit_task(task_id):
    conn = get_db()
    existing = conn.execute("SELECT * FROM submissions WHERE user_id=? AND task_id=?",
                            (session['user_id'], task_id)).fetchone()
    if existing:
        flash('You already submitted this task', 'error')
        conn.close()
        return redirect(url_for('dashboard'))

    file = request.files.get('screenshot')
    if not file or not allowed_file(file.filename):
        flash('Please upload a valid image (PNG, JPG, GIF, WEBP)', 'error')
        conn.close()
        return redirect(url_for('dashboard'))

    filename = secure_filename(f"{session['user_id']}_{task_id}_{file.filename}")
    os.makedirs(app.config['UPLOAD_FOLDER'], exist_ok=True)
    file.save(os.path.join(app.config['UPLOAD_FOLDER'], filename))

    conn.execute("INSERT INTO submissions (user_id, task_id, screenshot_path) VALUES (?,?,?)",
                 (session['user_id'], task_id, filename))
    conn.commit()
    conn.close()
    flash('Task submitted! Waiting for admin review.', 'success')
    return redirect(url_for('dashboard'))

@app.route('/buy-tickets', methods=['POST'])
@login_required
def buy_tickets():
    quantity = int(request.form.get('quantity', 1))
    raffle_id = int(request.form.get('raffle_id'))
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (session['user_id'],)).fetchone()
    raffle = conn.execute("SELECT * FROM raffles WHERE id=? AND status='active'", (raffle_id,)).fetchone()
    if not raffle:
        flash('No active raffle', 'error')
        conn.close()
        return redirect(url_for('dashboard'))
    cost = raffle['ticket_price'] * quantity
    if user['points'] < cost:
        flash(f'Not enough points. Need {cost}, have {user["points"]}', 'error')
        conn.close()
        return redirect(url_for('dashboard'))
    conn.execute("UPDATE users SET points=points-? WHERE id=?", (cost, user['id']))
    conn.execute("INSERT INTO tickets (user_id, raffle_id, quantity) VALUES (?,?,?)", (user['id'], raffle_id, quantity))
    conn.execute("INSERT INTO point_logs (user_id, points, reason) VALUES (?,?,?)",
                 (user['id'], -cost, f'Bought {quantity} ticket(s)'))
    conn.commit()
    conn.close()
    flash(f'Bought {quantity} ticket(s)! 🎟️', 'success')
    return redirect(url_for('dashboard'))

# ─── ADMIN ROUTES ──────────────────────────────────────────────────────────────

@app.route('/admin')
def admin_index():
    if 'admin' not in session:
        return redirect(url_for('admin_login'))
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/login', methods=['GET', 'POST'])
def admin_login():
    if request.method == 'POST':
        username = request.form.get('username')
        password = request.form.get('password')
        pw_hash = hashlib.sha256(password.encode()).hexdigest()
        conn = get_db()
        admin = conn.execute("SELECT * FROM admins WHERE username=? AND password_hash=?", (username, pw_hash)).fetchone()
        conn.close()
        if admin:
            session['admin'] = username
            return redirect(url_for('admin_dashboard'))
        flash('Invalid credentials', 'error')
    return render_template('admin_login.html')

@app.route('/admin/logout')
def admin_logout():
    session.pop('admin', None)
    return redirect(url_for('admin_login'))

@app.route('/admin/dashboard')
@admin_required
def admin_dashboard():
    conn = get_db()
    raffle = get_active_raffle()
    users = conn.execute("SELECT * FROM users ORDER BY points DESC").fetchall()
    events = conn.execute("SELECT * FROM events ORDER BY created_at DESC").fetchall()
    events_with_tasks = []
    for event in events:
        tasks = conn.execute("SELECT * FROM tasks WHERE event_id=?", (event['id'],)).fetchall()
        events_with_tasks.append({'event': event, 'tasks': tasks})

    pending_subs = conn.execute("""
        SELECT s.*, u.telegram_username, u.telegram_first_name, u.twitter_username,
               t.title as task_title, t.points_reward, e.title as event_title
        FROM submissions s
        JOIN users u ON s.user_id = u.id
        JOIN tasks t ON s.task_id = t.id
        JOIN events e ON t.event_id = e.id
        WHERE s.status='pending' ORDER BY s.submitted_at DESC
    """).fetchall()

    past_raffles = conn.execute("""
        SELECT r.*, u.telegram_username as winner_name
        FROM raffles r LEFT JOIN users u ON r.winner_id = u.id
        WHERE r.status='completed' ORDER BY r.draw_date DESC
    """).fetchall()

    total_tickets = get_total_tickets(raffle['id']) if raffle else 0
    participants = []
    if raffle:
        participants = conn.execute("""
            SELECT u.telegram_username, u.telegram_first_name, SUM(t.quantity) as tickets
            FROM tickets t JOIN users u ON t.user_id = u.id
            WHERE t.raffle_id=? GROUP BY u.id ORDER BY tickets DESC
        """, (raffle['id'],)).fetchall()
    conn.close()

    return render_template('admin_dashboard.html', raffle=raffle, users=users,
                           events_with_tasks=events_with_tasks, pending_subs=pending_subs,
                           past_raffles=past_raffles, total_tickets=total_tickets,
                           participants=participants)

@app.route('/admin/create-event', methods=['POST'])
@admin_required
def create_event():
    title = request.form.get('title')
    description = request.form.get('description', '')
    conn = get_db()
    conn.execute("INSERT INTO events (title, description) VALUES (?,?)", (title, description))
    conn.commit()
    conn.close()
    flash(f'Event "{title}" created!', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/create-task', methods=['POST'])
@admin_required
def create_task():
    event_id = request.form.get('event_id')
    title = request.form.get('title')
    description = request.form.get('description', '')
    tweet_url = request.form.get('tweet_url', '')
    points_reward = int(request.form.get('points_reward', 100))
    conn = get_db()
    conn.execute("INSERT INTO tasks (event_id, title, description, tweet_url, points_reward) VALUES (?,?,?,?,?)",
                 (event_id, title, description, tweet_url, points_reward))
    conn.commit()
    conn.close()
    flash('Task added!', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/review/<int:sub_id>/<action>', methods=['POST'])
@admin_required
def review_submission(sub_id, action):
    note = request.form.get('note', '')
    conn = get_db()
    sub = conn.execute("""
        SELECT s.*, t.points_reward FROM submissions s
        JOIN tasks t ON s.task_id = t.id WHERE s.id=?
    """, (sub_id,)).fetchone()

    if not sub:
        flash('Submission not found', 'error')
        conn.close()
        return redirect(url_for('admin_dashboard'))

    if action == 'approve':
        conn.execute("UPDATE submissions SET status='approved', reviewed_at=CURRENT_TIMESTAMP, reviewer_note=? WHERE id=?",
                     (note, sub_id))
        conn.execute("UPDATE users SET points=points+? WHERE id=?", (sub['points_reward'], sub['user_id']))
        conn.execute("INSERT INTO point_logs (user_id, points, reason) VALUES (?,?,?)",
                     (sub['user_id'], sub['points_reward'], f'Task approved'))
        flash(f'Approved! +{sub["points_reward"]} points added.', 'success')
    elif action == 'reject':
        conn.execute("UPDATE submissions SET status='rejected', reviewed_at=CURRENT_TIMESTAMP, reviewer_note=? WHERE id=?",
                     (note, sub_id))
        flash('Submission rejected.', 'success')

    conn.commit()
    conn.close()
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/create-raffle', methods=['POST'])
@admin_required
def create_raffle():
    title = request.form.get('title')
    prize_pool = request.form.get('prize_pool')
    ticket_price = int(request.form.get('ticket_price'))
    draw_date = request.form.get('draw_date')
    conn = get_db()
    conn.execute("UPDATE raffles SET status='closed' WHERE status='active'")
    conn.execute("INSERT INTO raffles (title, prize_pool, ticket_price, draw_date) VALUES (?,?,?,?)",
                 (title, prize_pool, ticket_price, draw_date))
    conn.commit()
    conn.close()
    flash('Raffle created!', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/draw/<int:raffle_id>', methods=['POST'])
@admin_required
def draw_raffle(raffle_id):
    conn = get_db()
    tickets = conn.execute("""
        SELECT t.user_id, SUM(t.quantity) as total
        FROM tickets t WHERE t.raffle_id=? GROUP BY t.user_id
    """, (raffle_id,)).fetchall()
    if not tickets:
        flash('No participants', 'error')
        conn.close()
        return redirect(url_for('admin_dashboard'))
    pool = []
    for t in tickets:
        pool.extend([t['user_id']] * t['total'])
    winner_id = random.choice(pool)
    winner = conn.execute("SELECT * FROM users WHERE id=?", (winner_id,)).fetchone()
    conn.execute("UPDATE raffles SET status='completed', winner_id=? WHERE id=?", (winner_id, raffle_id))
    conn.commit()
    conn.close()
    flash(f'🎉 Winner: @{winner["telegram_username"] or winner["telegram_first_name"]}!', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/add-points', methods=['POST'])
@admin_required
def add_points():
    telegram_username = request.form.get('username', '').strip().lstrip('@')
    points = int(request.form.get('points', 0))
    reason = request.form.get('reason', 'Manual reward')
    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE telegram_username=?", (telegram_username,)).fetchone()
    if not user:
        flash(f'User @{telegram_username} not found', 'error')
        conn.close()
        return redirect(url_for('admin_dashboard'))
    conn.execute("UPDATE users SET points=points+? WHERE id=?", (points, user['id']))
    conn.execute("INSERT INTO point_logs (user_id, points, reason) VALUES (?,?,?)", (user['id'], points, reason))
    conn.commit()
    conn.close()
    flash(f'Added {points} points to @{telegram_username}', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/change-password', methods=['POST'])
@admin_required
def change_password():
    new_pw = request.form.get('new_password')
    pw_hash = hashlib.sha256(new_pw.encode()).hexdigest()
    conn = get_db()
    conn.execute("UPDATE admins SET password_hash=? WHERE username=?", (pw_hash, session['admin']))
    conn.commit()
    conn.close()
    flash('Password updated', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/close-event/<int:event_id>', methods=['POST'])
@admin_required
def close_event(event_id):
    conn = get_db()
    conn.execute("UPDATE events SET status='closed' WHERE id=?", (event_id,))
    conn.commit()
    conn.close()
    flash('Event closed', 'success')
    return redirect(url_for('admin_dashboard'))

if __name__ == '__main__':
    init_db()
    os.makedirs(UPLOAD_FOLDER, exist_ok=True)
    app.run(debug=True)
