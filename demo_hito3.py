"""Demo guiada del Hito 3: idempotencia, timeouts, reintentos y fallos parciales.

Requisitos: los 3 procesos corriendo (Autorización, Comprobantes, orquestador).
Ejecutar desde la raíz del proyecto, con el entorno virtual activo:

    python demo_hito3.py           # hace una pausa (Enter) entre escenarios: ideal para el video
    python demo_hito3.py --auto    # sin pausas

El script activa/desactiva los fallos escribiendo en control_fallos/*.txt
(ver fallos.py). Mira las terminales de los servicios mientras corre: ahí se ve
la comunicación gRPC, los reintentos y los "operation_id REPETIDO".
"""
import json
import os
import sys
import time

import httpx

BASE = os.getenv("API_URL", "http://localhost:8000")
CONTROL = os.getenv("CONTROL_FALLOS_DIR", "control_fallos")
AUTO = "--auto" in sys.argv
SUFIJO = hex(int(time.time()))[2:]  # claves únicas por corrida

PAGO = {
    "monto": 150.50,
    "moneda": "PEN",
    "medio_pago": "TARJETA",
    "token_medio_pago": "tok_abc",
    "cliente_nombre": "Juan Perez",
}


def titulo(texto):
    print("\n" + "=" * 70)
    print(texto)
    print("=" * 70)
    if not AUTO:
        input("(Enter para ejecutar) ")


def fallo(servicio, modo):
    os.makedirs(CONTROL, exist_ok=True)
    with open(os.path.join(CONTROL, f"{servicio}.txt"), "w", encoding="utf-8") as f:
        f.write(modo)
    print(f"  [fallo] {servicio} = {modo}")


def pedir(clave, body=None, esperado=None):
    inicio = time.time()
    r = httpx.post(
        f"{BASE}/pagos",
        json=body or PAGO,
        headers={"Idempotency-Key": clave},
        timeout=60,
    )
    seg = time.time() - inicio
    try:
        cuerpo = r.json()
    except ValueError:
        cuerpo = r.text
    replay = r.headers.get("Idempotent-Replayed")
    marca = ""
    if esperado is not None:
        marca = "  OK" if r.status_code == esperado else f"  <-- ESPERABA {esperado}"
    print(f"  POST /pagos [{clave}] -> {r.status_code} ({seg:.1f}s)"
          f"{'  (Idempotent-Replayed)' if replay else ''}{marca}")
    print("   ", json.dumps(cuerpo, ensure_ascii=False))
    return r


def consultar(clave):
    r = httpx.get(f"{BASE}/pagos/{clave}", timeout=10)
    print(f"  GET /pagos/{clave} -> {r.status_code}")
    print("   ", json.dumps(r.json(), ensure_ascii=False))
    return r


def main():
    fallo("autorizacion", "ninguno")
    fallo("comprobantes", "ninguno")

    titulo("1) Pago normal: REST -> gRPC Autorizar -> gRPC Emitir")
    k1 = f"demo-{SUFIJO}-1"
    pedir(k1, esperado=201)

    titulo("2) Reintento con la MISMA clave y el MISMO body: no se cobra de nuevo")
    pedir(k1, esperado=200)
    print("  -> mismo comprobante, y los servicios internos ni se enteraron.")

    titulo("3) MISMA clave con body DISTINTO (monto 999): conflicto")
    pedir(k1, body={**PAGO, "monto": 999}, esperado=409)

    titulo("4) Respuesta perdida: el cobro SÍ se procesó, pero el cliente vence por timeout")
    k4 = f"demo-{SUFIJO}-4"
    fallo("autorizacion", "perdida:4")
    pedir(k4, esperado=504)
    print("  -> el cliente NO sabe si se cobró. Quita el fallo y reintenta con la misma clave:")
    fallo("autorizacion", "ninguno")
    pedir(k4, esperado=201)
    print("  -> en la terminal de Autorización debe verse 'operation_id REPETIDO ... NO se cobra de nuevo'.")

    titulo("5) Servicio de Autorización caído (UNAVAILABLE) y recuperación")
    k5 = f"demo-{SUFIJO}-5"
    fallo("autorizacion", "error")
    pedir(k5, esperado=503)
    fallo("autorizacion", "ninguno")
    print("  -> el servicio vuelve:")
    pedir(k5, esperado=201)

    titulo("6) Fallo parcial: se autoriza el pago pero falla el comprobante")
    k6 = f"demo-{SUFIJO}-6"
    fallo("comprobantes", "error")
    pedir(k6, esperado=503)
    print("  -> el pago quedó autorizado pero PENDIENTE (sin comprobante):")
    consultar(k6)
    fallo("comprobantes", "ninguno")
    print("  -> el servicio vuelve; se reintenta con la misma clave:")
    pedir(k6, esperado=201)
    print("  -> la autorización NO se repite (se ve 'REPETIDO' en su terminal); solo se emite el comprobante:")
    consultar(k6)

    fallo("autorizacion", "ninguno")
    fallo("comprobantes", "ninguno")
    print("\nDemo terminada. Fallos desactivados.")


if __name__ == "__main__":
    try:
        main()
    except httpx.ConnectError:
        print(f"\nNo se pudo conectar con {BASE}. ¿Están corriendo los 3 procesos?")
        sys.exit(1)
