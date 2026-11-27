"""Servicio de Comprobantes (gRPC, puerto 50052).

Emite un número de comprobante correlativo (B001-00000001, ...).
Es idempotente por operation_id: no emite dos comprobantes para el mismo pago.

Ejecutar desde la raíz del proyecto:
    python -m servicio_comprobantes.server
"""
import threading
import time
from concurrent import futures
from datetime import datetime

import grpc

import fallos
import pagos_pb2
import pagos_pb2_grpc

PUERTO = 50052
SERIE = "B001"


class Comprobantes(pagos_pb2_grpc.ServicioComprobantesServicer):
    def __init__(self):
        self._emitidos = {}  # operation_id -> EmitirResponse
        self._correlativo = 0
        self._lock = threading.Lock()

    def Emitir(self, request, context):
        if not request.operation_id:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "operation_id es obligatorio")
        if not request.codigo_autorizacion:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT,
                          "no se puede emitir comprobante sin codigo_autorizacion")

        # ---- Inyección de fallos (demo) ----
        modo, segundos = fallos.leer("comprobantes")
        if modo == "error":
            print(f"[comprobantes] FALLO INYECTADO: error -> UNAVAILABLE ({request.operation_id})")
            context.abort(grpc.StatusCode.UNAVAILABLE, "fallo inyectado: servicio no disponible")
        if modo == "lento":
            print(f"[comprobantes] FALLO INYECTADO: lento, esperando {segundos}s antes de procesar")
            time.sleep(segundos)
            if not context.is_active():
                print(f"[comprobantes] el cliente ya no espera: {request.operation_id} "
                      f"se descarta SIN procesar")
                return pagos_pb2.EmitirResponse()

        # ---- Lógica de negocio + idempotencia ----
        with self._lock:
            respuesta = self._emitidos.get(request.operation_id)
            if respuesta is not None:
                print(f"[comprobantes] operation_id REPETIDO {request.operation_id}: "
                      f"se devuelve {respuesta.numero_comprobante} (NO se emite otro)")
            else:
                self._correlativo += 1
                respuesta = pagos_pb2.EmitirResponse(
                    operation_id=request.operation_id,
                    numero_comprobante=f"{SERIE}-{self._correlativo:08d}",
                    emitido_en=datetime.now().isoformat(timespec="seconds"),
                )
                self._emitidos[request.operation_id] = respuesta
                print(f"[comprobantes] {request.operation_id} -> {respuesta.numero_comprobante}")

        # ---- Respuesta perdida ----
        if modo == "perdida":
            print(f"[comprobantes] FALLO INYECTADO: perdida, ya se emitió {request.operation_id}; "
                  f"demoro {segundos}s la respuesta")
            time.sleep(segundos)

        return respuesta


def servir():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    pagos_pb2_grpc.add_ServicioComprobantesServicer_to_server(Comprobantes(), server)
    server.add_insecure_port(f"[::]:{PUERTO}")
    server.start()
    print(f"[comprobantes] escuchando en el puerto {PUERTO}")
    server.wait_for_termination()


if __name__ == "__main__":
    servir()
