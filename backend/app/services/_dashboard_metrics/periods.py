from typing import Any

from sqlalchemy import DateTime, Integer, case, cast, func
from sqlalchemy.ext.asyncio import AsyncSession


def _dialect_name(db: AsyncSession) -> str | None:
    bind = getattr(db, "bind", None)
    if bind is None:
        get_bind = getattr(db, "get_bind", None)
        if callable(get_bind):
            try:
                bind = get_bind()
            except Exception:
                bind = None
    return getattr(getattr(bind, "dialect", None), "name", None)


def _postgres_utc_expr(column: Any) -> Any:
    col_type = getattr(column, "type", None)
    if isinstance(col_type, DateTime) and getattr(col_type, "timezone", False):
        return column.op("AT TIME ZONE")("UTC")
    return column


def month_period_expr(db: AsyncSession, column: Any) -> Any:
    if _dialect_name(db) == "sqlite":
        return func.strftime("%Y-%m", column)
    return func.to_char(_postgres_utc_expr(column), "YYYY-MM")


def year_period_expr(db: AsyncSession, column: Any) -> Any:
    if _dialect_name(db) == "sqlite":
        return func.extract("year", func.substr(column, 1, 10))
    return func.extract("year", _postgres_utc_expr(column))


def week_period_expr(db: AsyncSession, column: Any) -> Any:
    if _dialect_name(db) == "sqlite":
        iso_thursday = func.date(func.substr(column, 1, 10), "-3 days", "weekday 4")
        iso_year = func.strftime("%Y", iso_thursday)
        iso_week = (cast(func.strftime("%j", iso_thursday), Integer) - 1) / 7 + 1
        return case(
            (column.is_not(None), func.printf("%s-W%02d", iso_year, iso_week)),
            else_=None,
        )
    return func.to_char(_postgres_utc_expr(column), 'IYYY-"W"IW')
