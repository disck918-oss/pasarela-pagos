"""Clientes gRPC del orquestador: timeouts + reintentos controlados.

- Cada llamada lleva un timeout (deadline): nunca se asume que la red es infalible.
- Solo se reintenta ante UNAVAILABLE y DEADLINE_EXCEEDED (fallos transitorios).
- Los reintentos son SEGUROS porque ambos servicios son idempotentes por operation_id:
  repetir la llamada no cobra ni emite dos veces.
- Backoff exponencial con algo de jitter: 0.2s, 0.4s, 0.8s...
"""
import os
import random
import time

import grpc

import pagos_pb2_grpc

AUTORIZACION_ADDR = os.getenv("AUTORIZACION_ADDR", "localhost:50051")
COMPROBANTES_ADDR = os.getenv("COMPROBANTES_ADDR", "localhost:50052")
TIMEOUT_S = float(os.getenv("GRPC_TIMEOUT", "2"))
MAX_REINTENTOS = int(os.getenv("GRPC_REINTENTOS", "2"))
BACKOFF_BASE_S = float(os.getenv("GRPC_BACKOFF", "0.2"))

REINTENTABLES = {grpc.StatusCode.UNAVAILABLE, grpc.StatusCode.DEADLINE_EXCEEDED}

_stub_autorizacion = pagos_pb2_grpc.ServicioAutorizacionStub(
    grpc.insecure_channel(AUTORIZACION_ADDR)
)
_stub_comprobantes = pagos_pb2_grpc.ServicioComprobantesStub(
    grpc.insecure_channel(COMPROBANTES_ADDR)
)


def _llamar(nombre: str, metodo, request):
    intento = 0
    while True:
        try:
            return metodo(request, timeout=TIMEOUT_S)
        except grpc.RpcError as e:
            if e.code() not in REINTENTABLES or intento >= MAX_REINTENTOS:
                print(f"[orquestador] {nombre}: {e.code().name}, sin más reintentos")
                raise
            espera = BACKOFF_BASE_S * (2 ** intento) + random.uniform(0, 0.1)
            intento += 1
            print(f"[orquestador] {nombre}: {e.code().name}; "
                  f"reintento {intento}/{MAX_REINTENTOS} en {espera:.2f}s")
            time.sleep(espera)


def autorizar(request):
    return _llamar("Autorizar", _stub_autorizacion.Autorizar, request)


def emitir(request):
    return _llamar("Emitir", _stub_comprobantes.Emitir, request)
