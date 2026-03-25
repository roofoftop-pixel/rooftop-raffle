from flask import Flask, render_template, request, redirect, url_for, session, flash, jsonify
from datetime import datetime, timezone
import sqlite3, random, os, hashlib

app = Flask(__name__)
app.secret_key = os.environ.get('SECRET_KEY', 'rooftop-raffle-secret-2024')

DB = 'raffle.db'

def get_db():
    conn = sqlite3.connect(DB)
    conn.row_factory = sqlite3.Row
    return conn

def init_db():
    conn = get_db()
    c = conn.cursor()

    c.execute('''CREATE TABLE IF NOT EXISTS users (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        telegram_username TEXT UNIQUE NOT NULL,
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

    # Default admin
    pw = hashlib.sha256('admin123'.encode()).hexdigest()
    c.execute('INSERT OR IGNORE INTO admins (username, password_hash) VALUES (?, ?)', ('admin', pw))

    conn.commit()
    conn.close()

# ─── HELPERS ───────────────────────────────────────────────────────────────────

def get_active_raffle():
    conn = get_db()
    raffle = conn.execute("SELECT * FROM raffles WHERE status='active' ORDER BY id DESC LIMIT 1").fetchone()
    conn.close()
    return raffle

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

# ─── USER ROUTES ───────────────────────────────────────────────────────────────

@app.route('/')
def index():
    if 'user_id' in session:
        return redirect(url_for('dashboard'))
    return render_template('login.html')

@app.route('/login', methods=['POST'])
def login():
    username = request.form.get('username', '').strip().lstrip('@').lower()
    if not username:
        flash('Enter your Telegram username', 'error')
        return redirect(url_for('index'))

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE telegram_username=?", (username,)).fetchone()
    if not user:
        conn.execute("INSERT INTO users (telegram_username) VALUES (?)", (username,))
        conn.commit()
        user = conn.execute("SELECT * FROM users WHERE telegram_username=?", (username,)).fetchone()
    conn.close()

    session['user_id'] = user['id']
    session['username'] = user['telegram_username']
    return redirect(url_for('dashboard'))

@app.route('/logout')
def logout():
    session.clear()
    return redirect(url_for('index'))

@app.route('/dashboard')
def dashboard():
    if 'user_id' not in session:
        return redirect(url_for('index'))

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (session['user_id'],)).fetchone()
    raffle = get_active_raffle()
    user_tickets = 0
    total_tickets = 0

    if raffle:
        user_tickets = get_user_tickets(user['id'], raffle['id'])
        total_tickets = get_total_tickets(raffle['id'])

    logs = conn.execute("SELECT * FROM point_logs WHERE user_id=? ORDER BY created_at DESC LIMIT 10", (user['id'],)).fetchall()
    past_raffles = conn.execute("""
        SELECT r.*, u.telegram_username as winner_name 
        FROM raffles r LEFT JOIN users u ON r.winner_id = u.id
        WHERE r.status='completed' ORDER BY r.draw_date DESC LIMIT 5
    """).fetchall()
    conn.close()

    return render_template('dashboard.html', user=user, raffle=raffle,
                           user_tickets=user_tickets, total_tickets=total_tickets,
                           logs=logs, past_raffles=past_raffles)

@app.route('/buy_tickets', methods=['POST'])
def buy_tickets():
    if 'user_id' not in session:
        return jsonify({'error': 'Not logged in'}), 401

    quantity = int(request.form.get('quantity', 1))
    raffle_id = int(request.form.get('raffle_id'))

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE id=?", (session['user_id'],)).fetchone()
    raffle = conn.execute("SELECT * FROM raffles WHERE id=? AND status='active'", (raffle_id,)).fetchone()

    if not raffle:
        flash('No active raffle found', 'error')
        conn.close()
        return redirect(url_for('dashboard'))

    cost = raffle['ticket_price'] * quantity
    if user['points'] < cost:
        flash(f'Not enough points. You need {cost} points but have {user["points"]}', 'error')
        conn.close()
        return redirect(url_for('dashboard'))

    conn.execute("UPDATE users SET points = points - ? WHERE id=?", (cost, user['id']))
    conn.execute("INSERT INTO tickets (user_id, raffle_id, quantity) VALUES (?, ?, ?)", (user['id'], raffle_id, quantity))
    conn.execute("INSERT INTO point_logs (user_id, points, reason) VALUES (?, ?, ?)",
                 (user['id'], -cost, f'Bought {quantity} ticket(s) for raffle #{raffle_id}'))
    conn.commit()
    conn.close()

    flash(f'Successfully bought {quantity} ticket(s)! 🎟️', 'success')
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
def admin_dashboard():
    if 'admin' not in session:
        return redirect(url_for('admin_login'))

    conn = get_db()
    raffle = get_active_raffle()
    users = conn.execute("SELECT * FROM users ORDER BY points DESC").fetchall()
    past_raffles = conn.execute("""
        SELECT r.*, u.telegram_username as winner_name 
        FROM raffles r LEFT JOIN users u ON r.winner_id = u.id
        WHERE r.status='completed' ORDER BY r.draw_date DESC
    """).fetchall()

    participants = []
    total_tickets = 0
    if raffle:
        participants = conn.execute("""
            SELECT u.telegram_username, SUM(t.quantity) as tickets
            FROM tickets t JOIN users u ON t.user_id = u.id
            WHERE t.raffle_id=? GROUP BY u.id ORDER BY tickets DESC
        """, (raffle['id'],)).fetchall()
        total_tickets = get_total_tickets(raffle['id'])

    conn.close()
    return render_template('admin_dashboard.html', raffle=raffle, users=users,
                           past_raffles=past_raffles, participants=participants,
                           total_tickets=total_tickets)

@app.route('/admin/create_raffle', methods=['POST'])
def create_raffle():
    if 'admin' not in session:
        return redirect(url_for('admin_login'))

    title = request.form.get('title')
    prize_pool = request.form.get('prize_pool')
    ticket_price = int(request.form.get('ticket_price'))
    draw_date = request.form.get('draw_date')

    conn = get_db()
    # Close any existing active raffle
    conn.execute("UPDATE raffles SET status='closed' WHERE status='active'")
    conn.execute("INSERT INTO raffles (title, prize_pool, ticket_price, draw_date) VALUES (?, ?, ?, ?)",
                 (title, prize_pool, ticket_price, draw_date))
    conn.commit()
    conn.close()

    flash('Raffle created successfully! 🎉', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/draw/<int:raffle_id>', methods=['POST'])
def draw_raffle(raffle_id):
    if 'admin' not in session:
        return redirect(url_for('admin_login'))

    conn = get_db()
    # Get all tickets weighted by quantity
    tickets = conn.execute("""
        SELECT t.user_id, SUM(t.quantity) as total
        FROM tickets t WHERE t.raffle_id=? GROUP BY t.user_id
    """, (raffle_id,)).fetchall()

    if not tickets:
        flash('No participants yet', 'error')
        conn.close()
        return redirect(url_for('admin_dashboard'))

    # Weighted random selection
    pool = []
    for t in tickets:
        pool.extend([t['user_id']] * t['total'])

    winner_id = random.choice(pool)
    winner = conn.execute("SELECT * FROM users WHERE id=?", (winner_id,)).fetchone()

    conn.execute("UPDATE raffles SET status='completed', winner_id=? WHERE id=?", (winner_id, raffle_id))
    conn.commit()
    conn.close()

    flash(f'🎉 Winner: @{winner["telegram_username"]}!', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/add_points', methods=['POST'])
def add_points():
    if 'admin' not in session:
        return redirect(url_for('admin_login'))

    username = request.form.get('username', '').strip().lstrip('@').lower()
    points = int(request.form.get('points', 0))
    reason = request.form.get('reason', 'Admin reward')

    conn = get_db()
    user = conn.execute("SELECT * FROM users WHERE telegram_username=?", (username,)).fetchone()

    if not user:
        flash(f'User @{username} not found', 'error')
        conn.close()
        return redirect(url_for('admin_dashboard'))

    conn.execute("UPDATE users SET points = points + ? WHERE id=?", (points, user['id']))
    conn.execute("INSERT INTO point_logs (user_id, points, reason) VALUES (?, ?, ?)", (user['id'], points, reason))
    conn.commit()
    conn.close()

    flash(f'Added {points} points to @{username}', 'success')
    return redirect(url_for('admin_dashboard'))

@app.route('/admin/change_password', methods=['POST'])
def change_password():
    if 'admin' not in session:
        return redirect(url_for('admin_login'))
    new_pw = request.form.get('new_password')
    pw_hash = hashlib.sha256(new_pw.encode()).hexdigest()
    conn = get_db()
    conn.execute("UPDATE admins SET password_hash=? WHERE username=?", (pw_hash, session['admin']))
    conn.commit()
    conn.close()
    flash('Password updated', 'success')
    return redirect(url_for('admin_dashboard'))

if __name__ == '__main__':
    init_db()
    app.run(debug=True)
