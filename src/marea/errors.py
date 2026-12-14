"""Excepciones del protocolo de evaluación."""

from __future__ import annotations


class ProtocolError(Exception):
    """Violación de una regla del protocolo."""


class VaultLocked(ProtocolError):
    """Se ha pedido un dato de la caja fuerte fuera de una apertura autorizada."""


class NaiveTimestampError(ProtocolError, ValueError):
    """Instante sin zona horaria: ambiguo, no se acepta."""


class ZonesLockMismatch(ProtocolError):
    """El archivo de zonas no coincide con su hash bloqueado."""


class ChainBroken(ProtocolError):
    """La cadena de hashes del registro no es válida."""


class VaultBudgetExhausted(ProtocolError):
    """El presupuesto de aperturas de la caja está agotado."""


class BancoLockMismatch(ProtocolError):
    """El banco congelado no coincide con su hash bloqueado."""
