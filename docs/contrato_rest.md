# Contrato REST (frontera pública)

## POST /pagos
Header obligatorio: `Idempotency-Key: <uuid>`

Body:
```json
{
  "monto": 150.50,
  "moneda": "PEN",
  "medio_pago": "TARJETA",
  "token_medio_pago": "tok_abc123",
  "cliente_nombre": "Juan Pérez"
}
```

| Código | Cuándo |
|--------|--------|
| 201 | Pago aprobado y comprobante emitido |
| 200 | Reintento con la misma clave y mismo body: devuelve el resultado guardado |
| 400 | Body inválido o falta `Idempotency-Key` |
| 402 | Pago rechazado por el servicio de autorización |
| 409 | Misma clave con body distinto, o pago aún en proceso |
| 503 | Servicio interno no disponible (gRPC `UNAVAILABLE`) |
| 504 | Timeout interno (gRPC `DEADLINE_EXCEEDED`) |

## GET /pagos/{id}
| Código | Cuándo |
|--------|--------|
| 200 | Devuelve estado y comprobante |
| 404 | El pago no existe |

## Traducción de errores gRPC a HTTP
| gRPC | HTTP |
|------|------|
| OK + APROBADO | 201 |
| OK + RECHAZADO | 402 |
| UNAVAILABLE | 503 |
| DEADLINE_EXCEEDED | 504 |
| INVALID_ARGUMENT | 400 |
