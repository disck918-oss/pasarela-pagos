"""Modelos de entrada de la API REST (validación de esquema con Pydantic)."""
from typing import Literal

from pydantic import BaseModel, Field


class PagoRequest(BaseModel):
    monto: float = Field(gt=0, description="Monto a cobrar, mayor que 0")
    moneda: Literal["PEN", "USD"]
    medio_pago: Literal["TARJETA", "BILLETERA_DIGITAL"]
    token_medio_pago: str = Field(min_length=1)
    cliente_nombre: str = Field(min_length=1, max_length=120)
