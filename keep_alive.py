
from flask import Flask
from threading import Thread
from werkzeug.serving import make_server
import os

app = Flask(__name__)

@app.route('/')
def home():
    return "I am alive and running!", 200

@app.route('/health')
def health():
    return {"status": "ok"}, 200

def run():
    port = int(os.environ.get("PORT", 8080))
    server = make_server("0.0.0.0", port, app)
    server.serve_forever()

def keep_alive():
    thread = Thread(target=run, daemon=True)
    thread.start()
