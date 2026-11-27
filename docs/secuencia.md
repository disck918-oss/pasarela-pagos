# Diagramas de secuencia

Pega cada bloque en https://mermaid.live para exportarlo como imagen para el PPTX.

## 1. Flujo feliz

```mermaid
sequenceDiagram
    participant C as Cliente (Postman)
    participant API as Orquestador REST (FastAPI)
    participant DB as Store idempotencia
    participant A as ServicioAutorizacion (gRPC)
    participant K as ServicioComprobantes (gRPC)

    C->>API: POST /pagos (Idempotency-Key: K1)
    API->>DB: ¿existe K1?
    DB-->>API: no
    API->>A: Autorizar(operation_id=K1) [timeout 2s]
    A-->>API: APROBADO + codigo_autorizacion
    API->>K: Emitir(operation_id=K1) [timeout 2s]
    K-->>API: numero_comprobante
    API->>DB: guardar K1 -> resultado
    API-->>C: 201 Created + comprobante
```

## 2. Fallo de red y reintento (sin doble cobro)

```mermaid
sequenceDiagram
    participant C as Cliente (Postman)
    participant API as Orquestador REST (FastAPI)
    participant DB as Store idempotencia
    participant A as ServicioAutorizacion (gRPC)

    C->>API: POST /pagos (Idempotency-Key: K1)
    API->>DB: guardar K1 = EN_PROCESO
    API->>A: Autorizar(operation_id=K1)
    A->>A: procesa el cobro y guarda K1 -> APROBADO
    A--xAPI: respuesta perdida (DEADLINE_EXCEEDED)
    API-->>C: 504 Gateway Timeout
    Note over C: No sabe si se cobró
    C->>API: POST /pagos (misma Idempotency-Key: K1)
    API->>DB: ¿existe K1?
    DB-->>API: EN_PROCESO
    API->>A: Autorizar(operation_id=K1) (reintento)
    A-->>API: APROBADO (resultado guardado, NO cobra de nuevo)
    API-->>C: 201 Created (un solo cobro)
```

## 3. Misma Idempotency-Key con body distinto

```mermaid
sequenceDiagram
    participant C as Cliente
    participant API as Orquestador REST
    participant DB as Store idempotencia

    C->>API: POST /pagos (K1, monto=100)
    API-->>C: 201 Created
    C->>API: POST /pagos (K1, monto=999)
    API->>DB: K1 existe, hash del body distinto
    API-->>C: 409 Conflict
```
