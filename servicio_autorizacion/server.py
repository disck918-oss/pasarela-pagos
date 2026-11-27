"""Servicio de Autorización (gRPC, puerto 50051).

Reglas simples de negocio:
  - Rechaza si el token del medio de pago está en la lista de bloqueados.
  - Rechaza si el monto supera el límite.
  - Aprueba en cualquier otro caso.

Es idempotente por operation_id: repetir la misma operación devuelve el mismo
resultado y NO vuelve a cobrar.

Ejecutar desde la raíz del proyecto:
    python -m servicio_autorizacion.server
"""
import threading
import time
import uuid
from concurrent import futures

import grpc

import fallos
import pagos_pb2
import pagos_pb2_grpc

PUERTO = 50051
LIMITE_CENTIMOS = 500_000  # 5,000.00
TOKENS_BLOQUEADOS = {"tok_bloqueada", "tok_robada"}


class Autorizacion(pagos_pb2_grpc.ServicioAutorizacionServicer):
    def __init__(self):
        self._resultados = {}  # operation_id -> AutorizarResponse
        self._lock = threading.Lock()

    def Autorizar(self, request, context):
        if not request.operation_id:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "operation_id es obligatorio")
        if request.monto_centimos <= 0:
            context.abort(grpc.StatusCode.INVALID_ARGUMENT, "monto_centimos debe ser > 0")

        # ---- Inyección de fallos (demo) ----
        modo, segundos = fallos.leer("autorizacion")
        if modo == "error":
            print(f"[autorizacion] FALLO INYECTADO: error -> UNAVAILABLE ({request.operation_id})")
            context.abort(grpc.StatusCode.UNAVAILABLE, "fallo inyectado: servicio no disponible")
        if modo == "lento":
            print(f"[autorizacion] FALLO INYECTADO: lento, esperando {segundos}s antes de procesar")
            time.sleep(segundos)
            if not context.is_active():
                print(f"[autorizacion] el cliente ya no espera: {request.operation_id} "
                      f"se descarta SIN procesar")
                return pagos_pb2.AutorizarResponse()

        # ---- Lógica de negocio + idempotencia ----
        with self._lock:
            respuesta = self._resultados.get(request.operation_id)
            if respuesta is not None:
                print(f"[autorizacion] operation_id REPETIDO {request.operation_id}: "
                      f"se devuelve el resultado guardado (NO se cobra de nuevo)")
            else:
                if request.token_medio_pago in TOKENS_BLOQUEADOS:
                    respuesta = pagos_pb2.AutorizarResponse(
                        operation_id=request.operation_id,
                        estado=pagos_pb2.RECHAZADO,
                        motivo_rechazo="MEDIO_DE_PAGO_BLOQUEADO",
                    )
                elif request.monto_centimos > LIMITE_CENTIMOS:
                    respuesta = pagos_pb2.AutorizarResponse(
                        operation_id=request.operation_id,
                        estado=pagos_pb2.RECHAZADO,
                        motivo_rechazo="MONTO_EXCEDE_LIMITE",
                    )
                else:
                    respuesta = pagos_pb2.AutorizarResponse(
                        operation_id=request.operation_id,
                        estado=pagos_pb2.APROBADO,
                        codigo_autorizacion="AUT-" + uuid.uuid4().hex[:8].upper(),
                    )
                self._resultados[request.operation_id] = respuesta
                print(f"[autorizacion] {request.operation_id} -> "
                      f"{pagos_pb2.EstadoPago.Name(respuesta.estado)} (cobro registrado)")

        # ---- Respuesta perdida: ya se procesó, pero el cliente no se entera ----
        if modo == "perdida":
            print(f"[autorizacion] FALLO INYECTADO: perdida, ya se procesó {request.operation_id}; "
                  f"demoro {segundos}s la respuesta")
            time.sleep(segundos)

        return respuesta


def servir():
    server = grpc.server(futures.ThreadPoolExecutor(max_workers=10))
    pagos_pb2_grpc.add_ServicioAutorizacionServicer_to_server(Autorizacion(), server)
    server.add_insecure_port(f"[::]:{PUERTO}")
    server.start()
    print(f"[autorizacion] escuchando en el puerto {PUERTO}")
    server.wait_for_termination()


if __name__ == "__main__":
    servir()
