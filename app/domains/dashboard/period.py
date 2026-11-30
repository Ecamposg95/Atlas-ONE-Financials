"""Periodo del resumen de Inicio (HU-10.a).

Las cifras de periodo (ventas, gastos, utilidad, categorías, ventas por
sucursal) dejan de estar fijas en el mes en curso: se piden con un atajo
(`period`) o con un rango (`start`/`end`). Lo que es una foto de hoy (dinero,
pendientes, cortes) no depende del periodo.

Los atajos se resuelven con la fecha de la empresa, no la del navegador ni la
del servidor: «este mes» a las 19:00 de México del día 30 sigue siendo este mes.

Comparación: el periodo anterior de la misma duración, «peras con peras».
- Un periodo que arranca el día 1 se corre los meses que abarca (un trimestre
  que arranca en su primer mes se compara con el trimestre anterior y un año a
  la fecha, con el mismo tramo del año anterior) y conserva su número de días,
  sin pasarse del último día del mes equivalente: 1–10 nov contra 1–10 oct,
  octubre completo contra septiembre completo.
- Un rango libre que no arranca el día 1 se compara con los mismos días
  inmediatamente anteriores.
"""

from __future__ import annotations

import calendar
from dataclasses import dataclass
from datetime import date, timedelta

PRESETS = ("this_month", "last_month", "quarter", "year")
# Un año (bisiesto incluido): más allá, la comparación y las series pierden sentido.
MAX_PERIOD_DAYS = 366


class PeriodError(ValueError):
    """Periodo inválido; el mensaje va tal cual al usuario."""


@dataclass(frozen=True)
class Period:
    preset: str  # uno de PRESETS o "custom"
    start: date
    end: date
    previous_start: date
    previous_end: date
    # Sin parámetros: el mes en curso, como siempre. Inicio conserva entonces
    # sus reglas de siempre (p. ej. sucursales con respaldo histórico).
    is_default: bool

    @property
    def days(self) -> int:
        return (self.end - self.start).days + 1

    def as_dict(self) -> dict:
        return {
            "preset": self.preset,
            "start": self.start,
            "end": self.end,
            "days": self.days,
            "previous_start": self.previous_start,
            "previous_end": self.previous_end,
        }


def shift_months(day: date, months: int) -> date:
    """El día 1 del mes `months` meses antes o después de `day`."""
    index = day.month - 1 + months
    return date(day.year + index // 12, index % 12 + 1, 1)


def month_end(day: date) -> date:
    return day.replace(day=calendar.monthrange(day.year, day.month)[1])


def _months_spanned(start: date, end: date) -> int:
    return (end.year - start.year) * 12 + end.month - start.month + 1


def previous_period(start: date, end: date) -> tuple[date, date]:
    """El periodo contra el que se compara (ver docstring del módulo)."""
    if start.day == 1:
        months = _months_spanned(start, end)
        quarter_start = start.month in (1, 4, 7, 10)
        same_quarter = quarter_start and (end.month - 1) // 3 == (start.month - 1) // 3 and end.year == start.year
        if start.month == 1 and end.year == start.year and months > 3:
            months = 12  # año a la fecha: el mismo tramo del año anterior
        elif same_quarter and months > 1:
            months = 3  # trimestre a la fecha: el trimestre anterior
        previous_start = shift_months(start, -months)
        last_month = shift_months(end.replace(day=1), -months)
        previous_end = min(previous_start + (end - start), month_end(last_month))
        return previous_start, previous_end
    length = end - start
    previous_end = start - timedelta(days=1)
    return previous_end - length, previous_end


def _preset_range(preset: str, today: date) -> tuple[date, date]:
    month_start = today.replace(day=1)
    if preset == "this_month":
        return month_start, today
    if preset == "last_month":
        previous = shift_months(month_start, -1)
        return previous, month_end(previous)
    if preset == "quarter":
        return date(today.year, (today.month - 1) // 3 * 3 + 1, 1), today
    if preset == "year":
        return date(today.year, 1, 1), today
    raise PeriodError("Periodo desconocido: usa este mes, mes pasado, trimestre, año o un rango.")


def resolve_period(today: date, preset: str | None = None, start: date | None = None, end: date | None = None) -> Period:
    """Valida y resuelve el periodo. Un rango explícito gana sobre el atajo."""
    if (start is None) != (end is None):
        raise PeriodError("Para un rango personalizado indica la fecha inicial y la final.")
    if start is not None and end is not None:
        if start > end:
            raise PeriodError("La fecha inicial no puede ser posterior a la final.")
        if (end - start).days + 1 > MAX_PERIOD_DAYS:
            raise PeriodError(f"El rango máximo es de {MAX_PERIOD_DAYS} días: elige un periodo más corto.")
        chosen, is_default = "custom", False
    else:
        chosen = preset or "this_month"
        start, end = _preset_range(chosen, today)
        is_default = preset in (None, "this_month")
    previous_start, previous_end = previous_period(start, end)
    return Period(chosen, start, end, previous_start, previous_end, is_default)
