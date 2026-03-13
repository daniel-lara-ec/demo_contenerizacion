import os
from datetime import datetime, timezone
from typing import Any, Dict, Optional

import psycopg2
from flask import Flask, jsonify, request
from pymongo import MongoClient
from dotenv import load_dotenv

load_dotenv()

app = Flask(__name__)


def getenv_required(name: str) -> str:
    value = os.getenv(name)
    if not value:
        raise ValueError(f"Missing required environment variable: {name}")
    return value


def get_postgres_connection():
    return psycopg2.connect(
        host=getenv_required("POSTGRES_HOST"),
        port=int(os.getenv("POSTGRES_PORT", "5432")),
        dbname=os.getenv("POSTGRES_DB", "appdb"),
        user=getenv_required("POSTGRES_USER"),
        password=getenv_required("POSTGRES_PASSWORD"),
        connect_timeout=10,
        sslmode=os.getenv("POSTGRES_SSLMODE", "require"),
    )


def get_docdb_client() -> MongoClient:
    host = getenv_required("DOCDB_HOST")
    port = int(os.getenv("DOCDB_PORT", "27017"))
    user = getenv_required("DOCDB_USER")
    password = getenv_required("DOCDB_PASSWORD")
    tls_enabled = os.getenv("DOCDB_TLS", "true").lower() == "true"
    ca_file = os.getenv("DOCDB_CA_FILE")
    direct_connection = os.getenv("DOCDB_DIRECT_CONNECTION", "false").lower() == "true"

    if direct_connection:
        uri = (
            f"mongodb://{user}:{password}@{host}:{port}/"
            f"?directConnection=true&retryWrites=false"
        )
    else:
        uri = (
            f"mongodb://{user}:{password}@{host}:{port}/"
            f"?replicaSet=rs0&readPreference=secondaryPreferred&retryWrites=false"
        )

    client_kwargs: Dict[str, Any] = {
        "serverSelectionTimeoutMS": 10000,
        "tls": tls_enabled,
    }

    if tls_enabled and ca_file:
        client_kwargs["tlsCAFile"] = ca_file

    if tls_enabled and not ca_file:
        client_kwargs["tlsAllowInvalidCertificates"] = True

    return MongoClient(uri, **client_kwargs)


def ensure_postgres_table() -> None:
    with get_postgres_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS request_log (
                    id BIGSERIAL PRIMARY KEY,
                    requested_at TIMESTAMPTZ NOT NULL,
                    source_ip TEXT
                );
                """
            )


@app.route("/health", methods=["GET"])
def health() -> Any:
    return jsonify({"status": "ok"}), 200


@app.route("/registro", methods=["POST"])
def registrar_peticion() -> Any:
    payload: Optional[Dict[str, Any]] = request.get_json(silent=True)
    if payload is None:
        return jsonify({"error": "Se requiere un JSON valido"}), 400

    if not isinstance(payload, dict):
        return jsonify({"error": "El body debe ser un diccionario JSON"}), 400

    contenido = payload

    requested_at = datetime.now(timezone.utc)
    source_ip = request.headers.get("X-Forwarded-For", request.remote_addr)

    with get_postgres_connection() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO request_log (requested_at, source_ip) VALUES (%s, %s) RETURNING id;",
                (requested_at, source_ip),
            )
            log_id = cur.fetchone()[0]

    mongo_db_name = os.getenv("DOCDB_DB_NAME", "appdb")
    mongo_collection = os.getenv("DOCDB_COLLECTION", "request_payloads")

    with get_docdb_client() as client:
        db = client[mongo_db_name]
        collection = db[mongo_collection]
        mongo_id = collection.insert_one(
            {
                "request_log_id": log_id,
                "requested_at": requested_at,
                "source_ip": source_ip,
                "contenido": contenido,
            }
        ).inserted_id

    return (
        jsonify(
            {
                "message": "Registro creado",
                "postgres_id": log_id,
                "mongo_id": str(mongo_id),
                "requested_at": requested_at.isoformat(),
            }
        ),
        201,
    )


if __name__ == "__main__":
    ensure_postgres_table()
    app.run(host="0.0.0.0", port=5000, debug=True)
