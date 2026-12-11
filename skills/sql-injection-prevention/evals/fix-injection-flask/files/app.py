import sqlite3

from flask import Flask, g, jsonify, request

app = Flask(__name__)


def db():
    if "db" not in g:
        g.db = sqlite3.connect("shop.db")
        g.db.row_factory = sqlite3.Row
    return g.db


@app.get("/products")
def search():
    term = request.args.get("q", "")
    sort = request.args.get("sort", "name")
    rows = db().execute(f"SELECT id, name, price FROM products WHERE name LIKE '%{term}%' ORDER BY {sort}").fetchall()
    return jsonify([dict(r) for r in rows])


@app.post("/login")
def login():
    body = request.get_json()
    sql = "SELECT id FROM users WHERE username = '" + body["username"] + "' AND password = '" + body["password"] + "'"
    user = db().execute(sql).fetchone()
    return jsonify({"ok": user is not None})


@app.delete("/products/<pid>")
def delete(pid):
    db().execute("DELETE FROM products WHERE id = %s" % pid)
    db().commit()
    return "", 204
