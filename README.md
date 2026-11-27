# Pasarela de Pagos y Cobros

Proyecto integrador de **Sistemas Distribuidos** (Opción C). Prototipo distribuido local:
una API REST pública (FastAPI) que orquesta dos servicios internos mediante gRPC, con
timeouts, reintentos, idempotencia y manejo de fallos parciales.

**Integrantes:** _(completar)_

## Arquitectura

```
Cliente (Postman / curl / navegador)
        │  REST + JSON            puerto 8000
        ▼
Orquestador (FastAPI) ── gRPC ──► ServicioAutorizacion   puerto 50051
        │                         (aprueba o rechaza el pago)
        └────────────── gRPC ──► ServicioComprobantes    puerto 50052
                                  (emite B001-0000000N)
```

- **Frontera pública (REST/JSON):** legible, fácil de consumir y depurar con curl o Postman, con validación de esquema y códigos HTTP (200, 201, 400, 402, 404, 409, 503, 504).
- **Frontera interna (gRPC/HTTP2):** contrato estricto en Protocol Buffers (`proto/pagos.proto`), tipado y compacto.

## Estructura

```
pasarela-pagos/
├── proto/pagos.proto              # contrato gRPC
├── pagos_pb2.py, pagos_pb2_grpc.py  # stubs generados (ver "Generar los stubs")
├── fallos.py                      # inyección de fallos para la demo
├── demo_hito3.py                  # demo guiada de fallos e idempotencia
├── orquestador/                   # API REST (FastAPI)
│   ├── main.py                    # endpoints e idempotencia
│   ├── schemas.py                 # validación del body (Pydantic)
│   ├── clientes_grpc.py           # llamadas gRPC con timeout y reintentos
│   └── db.py                      # SQLite: pagos + claves de idempotencia
├── servicio_autorizacion/server.py
├── servicio_comprobantes/server.py
├── docs/
│   ├── contrato_rest.md           # endpoints y códigos HTTP
│   ├── secuencia.md               # diagramas de secuencia (Mermaid)
│   └── pasarela_pagos.postman_collection.json
├── control_fallos/                # se crea solo al usar la demo
├── requirements.txt
└── README.md
```

## Instalación

Requiere Python 3.10 o superior. Desde la raíz del proyecto:

```bash
python3 -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
python -m pip install -r requirements.txt
```

> En Debian/Ubuntu, si `pip` da `externally-managed-environment`, es porque falta el entorno virtual: usa los comandos de arriba. Si se renombra o mueve la carpeta, borra `.venv` y créalo de nuevo.

## Generar los stubs de gRPC

Solo hace falta si se cambia `proto/pagos.proto`:

```bash
python -m grpc_tools.protoc -I proto --python_out=. --grpc_python_out=. proto/pagos.proto
```

## Ejecución

Abre **tres terminales**, todas en la raíz del proyecto y con el entorno activo (`source .venv/bin/activate`). Ejecuta un comando por terminal:

```bash
# Terminal 1
python -m servicio_autorizacion.server      # "escuchando en el puerto 50051"

# Terminal 2
python -m servicio_comprobantes.server      # "escuchando en el puerto 50052"

# Terminal 3
uvicorn orquestador.main:app --port 8000    # "Uvicorn running on http://127.0.0.1:8000"
```

Hay que ejecutarlos desde la raíz para que los módulos encuentren `pagos_pb2.py`.

## Cómo probar

**1. Documentación interactiva:** abrir <http://127.0.0.1:8000/docs>.

**2. curl:**

```bash
curl -i -X POST http://localhost:8000/pagos \
  -H "Content-Type: application/json" \
  -H "Idempotency-Key: pago-001" \
  -d '{"monto": 150.50, "moneda": "PEN", "medio_pago": "TARJETA", "token_medio_pago": "tok_abc", "cliente_nombre": "Juan Perez"}'
```

**3. Postman:** importar `docs/pasarela_pagos.postman_collection.json`.
- Carpeta 1 (flujo normal y validaciones): se puede correr completa con el Collection Runner.
- Carpeta 2 (fallos): activar el fallo a mano antes de cada petición (instrucciones en la descripción de cada una).

**4. Demo guiada de fallos e idempotencia** (cuarta terminal, entorno activo):

```bash
python demo_hito3.py          # con pausa (Enter) entre escenarios
python demo_hito3.py --auto   # sin pausas
```

Recorre seis escenarios: pago normal, reintento idempotente, conflicto por body distinto, respuesta perdida con reintento, servicio caído con recuperación y fallo parcial (pago PENDIENTE).

## API REST

### `POST /pagos`
Header obligatorio: `Idempotency-Key`.

```json
{
  "monto": 150.50,
  "moneda": "PEN",
  "medio_pago": "TARJETA",
  "token_medio_pago": "tok_abc",
  "cliente_nombre": "Juan Perez"
}
```

`moneda`: `PEN` o `USD`. `medio_pago`: `TARJETA` o `BILLETERA_DIGITAL`.

| Código | Cuándo |
|--------|--------|
| 201 | Pago aprobado y comprobante emitido |
| 200 | Reintento con la misma clave y el mismo body: devuelve lo guardado (header `Idempotent-Replayed: true`) |
| 400 | Body inválido o falta `Idempotency-Key` |
| 402 | Pago rechazado (`MEDIO_DE_PAGO_BLOQUEADO`, `MONTO_EXCEDE_LIMITE`) |
| 409 | Misma clave con body distinto, o hay una operación en curso con esa clave |
| 503 | Servicio interno no disponible (gRPC `UNAVAILABLE`) |
| 504 | Timeout al llamar al servicio interno (gRPC `DEADLINE_EXCEEDED`) |

### `GET /pagos/{id}`
200 con el estado del pago (`APROBADO`, `RECHAZADO` o `PENDIENTE`) o 404 si no existe.

## Decisiones de diseño

**REST afuera, gRPC adentro.** El cliente externo necesita un contrato simple y depurable (JSON sobre HTTP). Entre servicios internos conviene un contrato estricto y tipado (Protocol Buffers sobre HTTP/2): menos errores de integración y menor costo de serialización. Es la evolución natural de RPC/RMI/CORBA: mismo modelo de invocación remota, pero con contratos multiplataforma y HTTP/2.

**Timeouts.** Cada llamada gRPC lleva un deadline (2 s por defecto). No se asume que la red es infalible.

**Idempotencia en dos niveles.**
1. *Orquestador:* tabla `idempotencia` en SQLite con la clave, el hash SHA-256 del body y la respuesta original. Misma clave y mismo body devuelve lo guardado; body distinto da 409.
2. *Servicios internos:* ambos guardan el resultado por `operation_id` (la misma clave propagada). Repetir una llamada no cobra ni emite dos veces.

**Reintentos con backoff exponencial.** Solo ante `UNAVAILABLE` y `DEADLINE_EXCEEDED` (fallos transitorios): 0.2 s, 0.4 s... con jitter. Son seguros gracias a la idempotencia de los servicios. Si un intento falla con 503 o 504, la clave se libera para que el cliente pueda reintentar con la misma.

**Fallo parcial.** Si el pago se autoriza pero falla la emisión del comprobante, el pago queda `PENDIENTE` (visible en `GET /pagos/{id}`). Al reintentar con la misma clave, la autorización no se repite y solo se completa el comprobante.

**Respuesta perdida.** El cobro se procesó pero el cliente vence por timeout: no sabe si se cobró. Reintentar con la misma clave devuelve el resultado guardado sin volver a cobrar.

## Inyección de fallos (para la demo)

Los servicios leen en cada petición el archivo `control_fallos/<servicio>.txt`, así que el fallo se activa y desactiva en vivo, sin reiniciar nada:

```bash
mkdir -p control_fallos
echo "perdida:4" > control_fallos/autorizacion.txt   # procesa, pero responde 4 s tarde
echo "error"     > control_fallos/comprobantes.txt   # responde UNAVAILABLE
echo "ninguno"   > control_fallos/autorizacion.txt   # funcionamiento normal
```

| Modo | Efecto |
|------|--------|
| `ninguno` | Funcionamiento normal (también si el archivo no existe) |
| `lento:N` | Espera N segundos antes de procesar; si el cliente ya se rindió, descarta la petición |
| `perdida:N` | Procesa y guarda el resultado, pero espera N segundos antes de responder |
| `error` | Responde `UNAVAILABLE` (servicio caído) |

Servicios: `autorizacion` y `comprobantes`.

## Configuración (variables de entorno)

| Variable | Por defecto | Uso |
|----------|-------------|-----|
| `GRPC_TIMEOUT` | `2` | Timeout de cada llamada gRPC, en segundos |
| `GRPC_REINTENTOS` | `2` | Reintentos adicionales ante fallos transitorios |
| `GRPC_BACKOFF` | `0.2` | Base del backoff exponencial, en segundos |
| `AUTORIZACION_ADDR` | `localhost:50051` | Dirección del servicio de Autorización |
| `COMPROBANTES_ADDR` | `localhost:50052` | Dirección del servicio de Comprobantes |
| `CONTROL_FALLOS_DIR` | `control_fallos` | Carpeta de los archivos de inyección de fallos |
| `API_URL` | `http://localhost:8000` | URL base que usa `demo_hito3.py` |

Ejemplo: `GRPC_REINTENTOS=1 uvicorn orquestador.main:app --port 8000`.

## Limitaciones y mejoras posibles

- Los servicios de Autorización y Comprobantes guardan su estado **en memoria**: al reiniciarlos se pierde la idempotencia interna. En producción usarían una base de datos propia.
- Las operaciones del orquestador se guardan en SQLite local; con varias instancias haría falta una base compartida.
- Faltan autenticación entre servicios (canales gRPC con TLS) y un circuit breaker.
- Si el orquestador muere entre la autorización y la emisión, el pago queda `PENDIENTE`; un proceso de conciliación en segundo plano podría completarlo.

## Hitos

- [x] Hito 1: diseño de contratos (`.proto`, contrato REST, diagramas)
- [x] Hito 2: implementación base REST + gRPC
- [x] Hito 3: fallos, timeouts e idempotencia
- [ ] Hito 4: documentación, PPTX y video
