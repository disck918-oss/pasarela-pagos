"""Orquestador REST (FastAPI): frontera pública de la pasarela de pagos.

Ejecutar desde la raíz del proyecto:
    uvicorn orquestador.main:app --port 8000

Idempotencia (header Idempotency-Key):
  - Clave nueva ............................ se procesa el pago.
  - Misma clave + mismo body (ya completado) 200 con la respuesta guardada (sin cobrar de nuevo).
  - Misma clave + body distinto ............ 409 Conflict.
  - Misma clave mientras otra petición sigue en curso ... 409.
  - Si el intento falla por 503/504, la clave se libera: el cliente puede reintentar con la
    misma clave. Es seguro porque los servicios gRPC son idempotentes por operation_id.

Fallo parcial: si el pago se autorizó pero falla la emisión del comprobante, el pago queda
PENDIENTE (visible en GET /pagos/{id}); al reintentar con la misma clave, la autorización NO se
repite (la devuelve guardada) y solo se completa el comprobante.
"""
import hashlib
import json
from decimal import Decimal

import grpc
from fastapi import FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

import pagos_pb2

from . import clientes_grpc, db
from .schemas import PagoRequest

app = FastAPI(title="Pasarela de Pagos", version="0.3.0")

# Traducción de errores gRPC -> HTTP (ver docs/contrato_rest.md)
GRPC_A_HTTP = {
    grpc.StatusCode.UNAVAILABLE: (503, "Servicio interno no disponible"),
    grpc.StatusCode.DEADLINE_EXCEEDED: (504, "Timeout al llamar al servicio interno"),
    grpc.StatusCode.INVALID_ARGUMENT: (400, "Solicitud inválida rechazada por el servicio interno"),
}


@app.exception_handler(RequestValidationError)
async def validacion_a_400(request, exc: RequestValidationError):
    """FastAPI responde 422 por defecto; el contrato del proyecto pide 400."""
    errores = [
        {"campo": ".".join(str(p) for p in e["loc"]), "mensaje": e["msg"]}
        for e in exc.errors()
    ]
    return JSONResponse(status_code=400, content={"detalle": errores})


def a_centimos(monto: float) -> int:
    return int((Decimal(str(monto)) * 100).to_integral_value())


def hash_del_body(body: PagoRequest) -> str:
    canonico = json.dumps(body.model_dump(), sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonico.encode("utf-8")).hexdigest()


def error_http(e: grpc.RpcError, extra: str = "") -> HTTPException:
    codigo, mensaje = GRPC_A_HTTP.get(e.code(), (502, "Error inesperado en servicio interno"))
    detalle = f"{mensaje} ({e.code().name})"
    if extra:
        detalle += f". {extra}"
    return HTTPException(status_code=codigo, detail=detalle)


def procesar_pago(operation_id: str, body: PagoRequest):
    """Ejecuta el flujo Autorizar -> Emitir. Devuelve (status_http, contenido)."""
    monto_centimos = a_centimos(body.monto)

    # 1) Autorización
    try:
        aut = clientes_grpc.autorizar(
            pagos_pb2.AutorizarRequest(
                operation_id=operation_id,
                monto_centimos=monto_centimos,
                moneda=body.moneda,
                medio_pago=pagos_pb2.MedioPago.Value(body.medio_pago),
                token_medio_pago=body.token_medio_pago,
            )
        )
    except grpc.RpcError as e:
        raise error_http(e)

    pago = {
        "id": operation_id,
        "estado": pagos_pb2.EstadoPago.Name(aut.estado),
        "monto_centimos": monto_centimos,
        "moneda": body.moneda,
        "cliente_nombre": body.cliente_nombre,
        "codigo_autorizacion": aut.codigo_autorizacion or None,
        "motivo_rechazo": aut.motivo_rechazo or None,
        "numero_comprobante": None,
        "emitido_en": None,
    }

    if aut.estado != pagos_pb2.APROBADO:
        db.guardar(pago)
        return 402, {"id": operation_id, "estado": pago["estado"],
                     "motivo_rechazo": pago["motivo_rechazo"]}

    # 2) Autorizado, pero aún sin comprobante: queda PENDIENTE (cubre el fallo parcial)
    pago["estado"] = "PENDIENTE"
    db.guardar(pago)

    # 3) Comprobante
    try:
        comp = clientes_grpc.emitir(
            pagos_pb2.EmitirRequest(
                operation_id=operation_id,
                codigo_autorizacion=aut.codigo_autorizacion,
                monto_centimos=monto_centimos,
                moneda=body.moneda,
                cliente_nombre=body.cliente_nombre,
            )
        )
    except grpc.RpcError as e:
        raise error_http(
            e,
            extra="El pago fue autorizado pero el comprobante quedó PENDIENTE; "
                  "reintenta con la misma Idempotency-Key",
        )

    pago["estado"] = "APROBADO"
    pago["numero_comprobante"] = comp.numero_comprobante
    pago["emitido_en"] = comp.emitido_en
    db.guardar(pago)
    return 201, pago


@app.post("/pagos", status_code=201)
def crear_pago(
    body: PagoRequest,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    if not idempotency_key or not idempotency_key.strip():
        raise HTTPException(status_code=400, detail="Falta el header Idempotency-Key")

    clave = idempotency_key.strip()
    hash_body = hash_del_body(body)

    situacion, previa = db.iniciar_operacion(clave, hash_body)

    if situacion == "EXISTENTE":
        if previa["hash_body"] != hash_body:
            print(f"[orquestador] {clave}: misma clave con body distinto -> 409")
            raise HTTPException(
                status_code=409,
                detail="La Idempotency-Key ya se usó con un body distinto",
            )
        if previa["estado"] == "EN_PROCESO":
            print(f"[orquestador] {clave}: ya hay una petición en curso -> 409")
            raise HTTPException(
                status_code=409,
                detail="Hay una operación en curso con esta Idempotency-Key; reintenta en unos segundos",
            )
        # COMPLETADA: se devuelve lo guardado, sin tocar los servicios internos
        status = 200 if previa["status_http"] == 201 else previa["status_http"]
        print(f"[orquestador] {clave}: reintento idempotente -> se devuelve el resultado guardado")
        return JSONResponse(
            status_code=status,
            content=json.loads(previa["respuesta"]),
            headers={"Idempotent-Replayed": "true"},
        )

    # Clave NUEVA: se procesa
    try:
        status, contenido = procesar_pago(clave, body)
    except Exception:
        # El intento falló (503/504...): se libera la clave para poder reintentar
        db.liberar_operacion(clave)
        raise

    db.completar_operacion(clave, status, json.dumps(contenido))
    return JSONResponse(status_code=status, content=contenido)


@app.get("/pagos/{pago_id}")
def obtener_pago(pago_id: str):
    pago = db.obtener(pago_id)
    if pago is None:
        raise HTTPException(status_code=404, detail="El pago no existe")
    return pago
