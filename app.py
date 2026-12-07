"""Lab App: RDS MySQL (CRUD) + private S3 (upload/list/download).

Credentials: none in code. boto3 uses the default credential provider chain
(EC2 instance role). Configuration is read from SSM Parameter Store (/labapp/*).
"""
import os
import boto3
import pymysql
from flask import Flask, request, jsonify, Response, send_from_directory
from werkzeug.utils import secure_filename

app = Flask(__name__, static_folder="static")

REGION = os.environ.get("AWS_REGION", "us-east-1")
ssm = boto3.client("ssm", region_name=REGION)
s3 = boto3.client("s3", region_name=REGION)


def param(name, decrypt=False):
    return ssm.get_parameter(Name=f"/labapp/{name}", WithDecryption=decrypt)["Parameter"]["Value"]


CONFIG = {
    "host": param("db_host"),
    "user": param("db_user"),
    "password": param("db_password", decrypt=True),
    "database": param("db_name"),
}
BUCKET = param("bucket")


def db():
    return pymysql.connect(**CONFIG, cursorclass=pymysql.cursors.DictCursor, connect_timeout=5)


@app.get("/")
def home():
    return send_from_directory("static", "index.html")


@app.get("/health")
def health():
    status = {"database": "ok", "storage": "ok"}
    try:
        conn = db()
        conn.close()
    except Exception:
        status["database"] = "error"
    try:
        s3.list_objects_v2(Bucket=BUCKET, Prefix="uploads/", MaxKeys=1)
    except Exception:
        status["storage"] = "error"
    return jsonify(status)


# ---------- RDS CRUD ----------
@app.post("/records")
def create():
    d = request.get_json()
    conn = db()
    with conn.cursor() as c:
        c.execute("INSERT INTO records (name,email,note) VALUES (%s,%s,%s)",
                  (d["name"], d["email"], d.get("note")))
        conn.commit()
        new_id = c.lastrowid
    conn.close()
    return jsonify(id=new_id), 201


@app.get("/records")
def read_all():
    conn = db()
    with conn.cursor() as c:
        c.execute("SELECT * FROM records ORDER BY id")
        rows = c.fetchall()
    conn.close()
    return jsonify(rows)


@app.get("/records/<int:rid>")
def read_one(rid):
    conn = db()
    with conn.cursor() as c:
        c.execute("SELECT * FROM records WHERE id=%s", (rid,))
        row = c.fetchone()
    conn.close()
    return (jsonify(row), 200) if row else (jsonify(error="not found"), 404)


@app.put("/records/<int:rid>")
def update(rid):
    d = request.get_json()
    conn = db()
    with conn.cursor() as c:
        c.execute("UPDATE records SET name=%s, email=%s, note=%s WHERE id=%s",
                  (d["name"], d["email"], d.get("note"), rid))
        conn.commit()
        n = c.rowcount
    conn.close()
    return jsonify(updated=n)


@app.delete("/records/<int:rid>")
def delete(rid):
    conn = db()
    with conn.cursor() as c:
        c.execute("DELETE FROM records WHERE id=%s", (rid,))
        conn.commit()
        n = c.rowcount
    conn.close()
    return jsonify(deleted=n)


# ---------- S3 (objects stay private) ----------
@app.post("/files")
def upload():
    f = request.files["file"]
    key = f"uploads/{secure_filename(f.filename)}"
    s3.upload_fileobj(f, BUCKET, key)
    return jsonify(uploaded=key), 201


@app.get("/files")
def list_files():
    resp = s3.list_objects_v2(Bucket=BUCKET, Prefix="uploads/")
    return jsonify([o["Key"] for o in resp.get("Contents", [])])


@app.get("/files/<name>")
def download(name):
    safe = secure_filename(name)
    obj = s3.get_object(Bucket=BUCKET, Key=f"uploads/{safe}")
    return Response(obj["Body"].read(), mimetype=obj["ContentType"],
                    headers={"Content-Disposition": f'attachment; filename="{safe}"'})


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=5000)
