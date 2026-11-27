"""Persistencia en SQLite: pagos + claves de idempotencia.

Tabla idempotencia:
    clave        la Idempotency-Key enviada por el cliente
    hash_body    SHA-256 del body (detecta la misma clave con un body distinto -> 409)
    estado       EN_PROCESO | COMPLETADA
    status_http  código HTTP de la respuesta original (se reproduce en los reintentos)
    respuesta    JSON de la respuesta original
"""
import sqlite3
import threading
import time

DB_PATH = "pagos.db"
EN_PROCESO_TTL_S = 30  # una operación EN_PROCESO más vieja que esto se considera abandonada

_lock = threading.Lock()
_conn = sqlite3.connect(DB_PATH, check_same_thread=False)
_conn.row_factory = sqlite3.Row

_conn.execute(
    """
    CREATE TABLE IF NOT EXISTS pagos (
        id TEXT PRIMARY KEY,
        estado TEXT NOT NULL,
        monto_centimos INTEGER NOT NULL,
        moneda TEXT NOT NULL,
        cliente_nombre TEXT NOT NULL,
        codigo_autorizacion TEXT,
        motivo_rechazo TEXT,
        numero_comprobante TEXT,
        emitido_en TEXT
    )
    """
)
_conn.execute(
    """
    CREATE TABLE IF NOT EXISTS idempotencia (
        clave TEXT PRIMARY KEY,
        hash_body TEXT NOT NULL,
        estado TEXT NOT NULL,
        status_http INTEGER,
        respuesta TEXT,
        creado_en REAL NOT NULL
    )
    """
)
_conn.commit()


# ---------------- pagos ----------------

def guardar(pago: dict) -> None:
    with _lock:
        _conn.execute(
            """
            INSERT OR REPLACE INTO pagos
            (id, estado, monto_centimos, moneda, cliente_nombre,
             codigo_autorizacion, motivo_rechazo, numero_comprobante, emitido_en)
            VALUES (:id, :estado, :monto_centimos, :moneda, :cliente_nombre,
                    :codigo_autorizacion, :motivo_rechazo, :numero_comprobante, :emitido_en)
            """,
            pago,
        )
        _conn.commit()


def obtener(pago_id: str):
    with _lock:
        fila = _conn.execute("SELECT * FROM pagos WHERE id = ?", (pago_id,)).fetchone()
    return dict(fila) if fila else None


# ---------------- idempotencia ----------------

def iniciar_operacion(clave: str, hash_body: str):
    """Reserva la clave de forma atómica.

    Devuelve ("NUEVA", None) si el llamador debe procesar el pago, o
    ("EXISTENTE", fila) si la clave ya estaba registrada.
    """
    ahora = time.time()
    with _lock:
        fila = _conn.execute(
            "SELECT * FROM idempotencia WHERE clave = ?", (clave,)
        ).fetchone()

        if fila is None:
            _conn.execute(
                "INSERT INTO idempotencia (clave, hash_body, estado, creado_en) "
                "VALUES (?, ?, 'EN_PROCESO', ?)",
                (clave, hash_body, ahora),
            )
            _conn.commit()
            return "NUEVA", None

        fila = dict(fila)
        abandonada = (
            fila["estado"] == "EN_PROCESO"
            and fila["hash_body"] == hash_body
            and ahora - fila["creado_en"] > EN_PROCESO_TTL_S
        )
        if abandonada:  # el proceso anterior murió a mitad: se permite reintentar
            _conn.execute(
                "UPDATE idempotencia SET creado_en = ? WHERE clave = ?", (ahora, clave)
            )
            _conn.commit()
            return "NUEVA", None

        return "EXISTENTE", fila


def completar_operacion(clave: str, status_http: int, respuesta_json: str) -> None:
    with _lock:
        _conn.execute(
            "UPDATE idempotencia SET estado = 'COMPLETADA', status_http = ?, respuesta = ? "
            "WHERE clave = ?",
            (status_http, respuesta_json, clave),
        )
        _conn.commit()


def liberar_operacion(clave: str) -> None:
    """Libera la clave cuando el intento falló (503/504) para permitir reintentarlo."""
    with _lock:
        _conn.execute("DELETE FROM idempotencia WHERE clave = ?", (clave,))
        _conn.commit()
