"""Inyección de fallos para la demo (Hito 3).

Cada servicio lee, en CADA petición, el archivo control_fallos/<servicio>.txt.
Así se cambia el comportamiento en vivo, sin reiniciar nada ni tocar el .proto.

Modos (contenido del archivo):
    ninguno          funcionamiento normal (también si el archivo no existe)
    lento:5          espera 5 s ANTES de procesar. Si el cliente ya se rindió
                     (timeout), la petición se descarta sin procesar.
    perdida:5        PROCESA y guarda el resultado, pero espera 5 s antes de
                     responder: el cliente vence por timeout sin saber que se procesó.
    error            responde UNAVAILABLE (simula un servicio caído).

Ejemplos:
    echo "perdida:4" > control_fallos/autorizacion.txt
    echo "error"     > control_fallos/comprobantes.txt
    echo "ninguno"   > control_fallos/autorizacion.txt
"""
import os

DIRECTORIO = os.getenv("CONTROL_FALLOS_DIR", "control_fallos")
MODOS_VALIDOS = {"ninguno", "lento", "perdida", "error"}


def leer(servicio: str):
    """Devuelve (modo, segundos) para el servicio indicado."""
    ruta = os.path.join(DIRECTORIO, f"{servicio}.txt")
    try:
        with open(ruta, encoding="utf-8") as f:
            texto = f.read().strip().lower()
    except FileNotFoundError:
        return "ninguno", 0.0

    modo, _, valor = texto.partition(":")
    if modo not in MODOS_VALIDOS:
        return "ninguno", 0.0
    try:
        segundos = float(valor) if valor else 0.0
    except ValueError:
        segundos = 0.0
    return modo, segundos
