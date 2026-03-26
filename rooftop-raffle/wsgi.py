from app import app, init_db
import os

init_db()
os.makedirs('static/uploads', exist_ok=True)

if __name__ == '__main__':
    app.run()
