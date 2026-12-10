from datetime import date as date_type
from datetime import timedelta

from fastapi import APIRouter, Depends, HTTPException, Query, Response
from sqlalchemy.orm import Session

from app.core.company_date import organization_today
from app.database import get_db
from app.domains.dashboard.service import snapshot_comparison, tracking_start
from app.domains.reports import service
from app.domains.reports.export import XLSX_MEDIA_TYPE, to_csv, to_xlsx
from app.security.deps import get_current_org_id
from app.services.dimensions import excluded_project_ids

router = APIRouter(prefix="/reports", tags=["reports"])


def _default_month_range(db: Session, org_id: str) -> tuple[date_type, date_type]:
    today = organization_today(db, org_id)
    return today.replace(day=1), today


def dimension_params(
    business_unit_id: str | None = Query(default=None),
    fiscal_entity_id: str | None = Query(default=None),
) -> dict:
    """Filtros opcionales por unidad y contribuyente. Sin ellos, el reporte es el de siempre."""
    return {"business_unit_id": business_unit_id, "fiscal_entity_id": fiscal_entity_id}


def project_exclusion(
    exclude_project_ids: list[str] | None = Query(default=None),
    include_excluded: bool = Query(default=False),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
) -> list[str]:
    """R3-12: proyectos fuera de los ingresos. Por omisión los marcados con
    «No cuenta como ingreso»; `include_excluded` los devuelve y
    `exclude_project_ids` agrega otros. Ids de otra empresa se ignoran."""
    return excluded_project_ids(db, org_id, exclude_project_ids, include_flagged=not include_excluded)


def income_exclusion(include_excluded: bool = Query(default=False)) -> bool:
    """L4-12: los ingresos sueltos marcados «Excluido de ventas» salen de los
    ingresos, salvo que se pida verlo todo (`include_excluded`, el mismo
    parámetro que devuelve los proyectos)."""
    return not include_excluded


@router.get("/profit-loss")
def profit_loss(
    start: date_type | None = Query(default=None),
    end: date_type | None = Query(default=None),
    dims: dict = Depends(dimension_params),
    excluded: list[str] = Depends(project_exclusion),
    flagged_incomes: bool = Depends(income_exclusion),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    default_start, default_end = _default_month_range(db, org_id)
    report = service.profit_loss(
        db,
        org_id,
        start or default_start,
        end or default_end,
        exclude_project_ids=excluded,
        exclude_flagged_incomes=flagged_incomes,
        **dims,
    )
    # Desde cuándo la empresa lleva sus números aquí: la UI no compara contra
    # un periodo anterior a esa fecha (sólo diría que antes no se registraba).
    return {**report, "tracking_start": tracking_start(db, org_id)}


@router.get("/balance-sheet")
def balance_sheet(
    as_of: date_type | None = Query(default=None),
    dims: dict = Depends(dimension_params),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return service.balance_sheet(db, org_id, as_of or organization_today(db, org_id), **dims)


@router.get("/cash-flow")
def cash_flow(
    start: date_type | None = Query(default=None),
    end: date_type | None = Query(default=None),
    dims: dict = Depends(dimension_params),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    default_start, default_end = _default_month_range(db, org_id)
    return service.cash_flow(db, org_id, start or default_start, end or default_end, **dims)


@router.get("/iva")
def vat(
    start: date_type | None = Query(default=None),
    end: date_type | None = Query(default=None),
    dims: dict = Depends(dimension_params),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    default_start, default_end = _default_month_range(db, org_id)
    return service.vat_report(db, org_id, start or default_start, end or default_end, **dims)


@router.get("/cash-projection")
def cash_projection(
    days: int = Query(default=90, ge=7, le=365),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    return service.cash_projection(db, org_id, days)


@router.get("/aging")
def aging(
    kind: str = Query(default="receivable", pattern="^(receivable|payable)$"),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    report = service.aging_report(db, org_id, kind)
    # «vs hace un mes» sólo si hace un mes la empresa ya llevaba aquí su cartera.
    base = report["as_of"] - timedelta(days=30)
    return {**report, "comparison": snapshot_comparison(base, tracking_start(db, org_id))}


@router.get("/net-worth")
def net_worth(
    months: int = Query(default=12, ge=2, le=36),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    report = service.net_worth(db, org_id, months)
    # El cambio «desde el mes pasado» se mide contra el cierre del mes anterior:
    # si entonces la empresa aún no empezaba aquí, sería todo su patrimonio.
    base = report["as_of"].replace(day=1) - timedelta(days=1)
    return {**report, "comparison": snapshot_comparison(base, tracking_start(db, org_id))}


def _export_table(
    db: Session,
    org_id: str,
    report: str,
    start: date_type,
    end: date_type,
    dims: dict,
    excluded: list[str] | None = None,
    flagged_incomes: bool = False,
) -> tuple[list[str], list[list], str, str, set[int]]:
    """Arma la tabla exportable de un reporte: (encabezados, filas, nombre de
    archivo, título de hoja, columnas de dinero). La usan el CSV y el XLSX, así
    las dos descargas dicen exactamente lo mismo."""
    if report == "profit-loss":
        data = service.profit_loss(
            db, org_id, start, end, exclude_project_ids=excluded, exclude_flagged_incomes=flagged_incomes, **dims
        )
        rows = [["INGRESOS", "", ""]]
        rows += [[line["code"], line["name"], line["amount"]] for line in data["revenue"]]
        rows.append(["", "Total de ingresos", data["total_revenue"]])
        if data["total_excluded"]:
            # Para que el contador cuadre contra la balanza.
            rows.append(["", "Excluido (proyectos e ingresos fuera de ventas)", data["total_excluded"]])
        rows.append(["GASTOS", "", ""])
        rows += [[line["code"], line["name"], line["amount"]] for line in data["expenses"]]
        rows.append(["", "Total de gastos", data["total_expenses"]])
        rows.append(["", "Resultado del periodo", data["net_profit"]])
        return (
            ["Cuenta", "Concepto", "Importe"],
            rows,
            f"estado-de-resultados-{start}-a-{end}",
            "Estado de resultados",
            {2},
        )

    if report == "balance-sheet":
        data = service.balance_sheet(db, org_id, end, **dims)
        rows = [["ACTIVO", "", ""]]
        rows += [[line["code"], line["name"], line["amount"]] for line in data["assets"]]
        rows.append(["", "Total de activo", data["total_assets"]])
        rows.append(["PASIVO", "", ""])
        rows += [[line["code"], line["name"], line["amount"]] for line in data["liabilities"]]
        rows.append(["", "Total de pasivo", data["total_liabilities"]])
        rows.append(["CAPITAL", "", ""])
        rows += [[line["code"], line["name"], line["amount"]] for line in data["equity"]]
        rows.append(["", "Total de capital", data["total_equity"]])
        return ["Cuenta", "Concepto", "Importe"], rows, f"balance-general-{end}", "Balance general", {2}

    if report == "aging":
        data = service.aging_report(db, org_id, "receivable")
        headers = ["Cliente", *data["buckets"], "Total"]
        rows = [
            [c["name"], *[c.get(bucket, 0) for bucket in data["buckets"]], c["total"]]
            for c in data["contacts"]
        ]
        rows.append(["Total", *[data["totals"][b] for b in data["buckets"]], data["total"]])
        money = set(range(1, len(headers)))
        return headers, rows, f"antiguedad-cartera-{end}", "Cartera", money

    if report == "trial-balance":
        from app.services.accounting.engine import trial_balance

        rows = [
            [row["code"], row["name"], row["debit"], row["credit"]]
            for row in trial_balance(db, org_id, end, **dims)
        ]
        headers = ["Cuenta", "Concepto", "Cargos", "Abonos"]
        return headers, rows, f"balanza-de-comprobacion-{end}", "Balanza", {2, 3}

    if report == "iva":
        return _vat_table(service.vat_report(db, org_id, start, end, **dims), start, end)

    if report == "sales-by-method":
        from app.domains.reports.sales_by_method import sales_by_unit_and_method

        data = sales_by_unit_and_method(
            db, org_id, start, end, exclude_project_ids=excluded, exclude_flagged_incomes=flagged_incomes, **dims
        )
        keys = [column["key"] for column in data["columns"]]
        headers = ["Unidad", *[column["label"] for column in data["columns"]], "Total"]
        from decimal import Decimal

        rows = [[unit["name"], *[Decimal(unit[key]) for key in keys], Decimal(unit["total"])] for unit in data["units"]]
        rows.append(["Total", *[Decimal(data["totals"][key]) for key in keys], Decimal(data["totals"]["total"])])
        money = set(range(1, len(headers)))
        return headers, rows, f"ventas-por-forma-de-cobro-{start}-a-{end}", "Ventas por forma", money

    raise HTTPException(status_code=404, detail="Ese reporte no se puede exportar.")


def _vat_table(data: dict, start: date_type, end: date_type) -> tuple[list[str], list[list], str, str, set[int]]:
    """R2·HU-05.d: el reporte de IVA como lo ve la pantalla. Resumen,
    retenciones y la base de lo pagado y cobrado por tratamiento."""
    from decimal import Decimal

    from app.services.taxes import treatment_label

    def blank(label: str = "") -> list:
        return [label, "", None, None, None]

    def amount(label: str, value) -> list:
        return [label, "", None, None, value]

    rows = [blank("RESUMEN")]
    rows.append(amount("IVA que cobraste a tus clientes (trasladado)", data["vat_charged"]))
    rows.append(amount("IVA que pagaste a proveedores (acreditable)", data["vat_creditable"]))
    rows.append(amount("IVA neto del periodo (trasladado − acreditable)", data["difference"]))
    rows.append(amount("IVA a pagar", data["to_pay"]))
    rows.append(amount("IVA a favor", data["in_favor"]))
    rows.append(amount("IVA por cobrar (todavía no se declara)", data["vat_pending_collection"]))
    rows.append(amount("IVA por pagar (todavía no se declara)", data["vat_pending_payment"]))
    rows.append(blank())
    rows.append(blank("RETENCIONES A PROVEEDORES"))
    rows.append(amount("ISR retenido", data["isr_withheld"]))
    rows.append(amount("IVA retenido", data["vat_withheld"]))

    for key, title in (("expenses", "GASTOS PAGADOS, POR IVA"), ("income", "INGRESOS COBRADOS, POR IVA")):
        rows.append(blank())
        rows.append(blank(title))
        lines = data["by_treatment"][key]
        for line in lines:
            rate = f"{Decimal(line['rate']) * 100:.0f}%" if line["treatment"] == "TAXED" else ""
            rows.append([treatment_label(line["treatment"]), rate, line["operations"], line["base"], line["tax"]])
        rows.append(
            [
                "Total",
                "",
                sum(line["operations"] for line in lines),
                sum((Decimal(line["base"]) for line in lines), Decimal("0")),
                sum((Decimal(line["tax"]) for line in lines), Decimal("0")),
            ]
        )

    rows.append(blank())
    rows.append(["Operaciones sin IVA sin clasificar", "", data["unclassified_count"], None, None])
    headers = ["Concepto", "Tasa", "Operaciones", "Base", "IVA"]
    return headers, rows, f"reporte-iva-{start}-a-{end}", "IVA", {3, 4}


@router.get("/{report}/{file_format}")
def export_report(
    report: str,
    file_format: str,
    start: date_type | None = Query(default=None),
    end: date_type | None = Query(default=None),
    dims: dict = Depends(dimension_params),
    excluded: list[str] = Depends(project_exclusion),
    flagged_incomes: bool = Depends(income_exclusion),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Descarga del reporte en Excel (xlsx, con cifras numéricas) o CSV: lo que
    se le manda al contador."""
    if file_format not in ("csv", "xlsx"):
        raise HTTPException(status_code=404, detail="Ese formato no se puede descargar.")
    default_start, default_end = _default_month_range(db, org_id)
    start = start or default_start
    end = end or default_end
    headers, rows, name, sheet_title, money = _export_table(
        db, org_id, report, start, end, dims, excluded, flagged_incomes
    )

    if file_format == "xlsx":
        return Response(
            content=to_xlsx(headers, rows, sheet_title=sheet_title, money_columns=money),
            media_type=XLSX_MEDIA_TYPE,
            headers={"Content-Disposition": f'attachment; filename="{name}.xlsx"'},
        )
    return Response(
        content=to_csv(headers, rows),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{name}.csv"'},
    )


@router.get("/sales-by-method")
def sales_by_method(
    start: date_type | None = Query(default=None),
    end: date_type | None = Query(default=None),
    dims: dict = Depends(dimension_params),
    excluded: list[str] = Depends(project_exclusion),
    flagged_incomes: bool = Depends(income_exclusion),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """L4-9: ventas cobradas por unidad y forma de cobro (débito, crédito, efectivo…)."""
    from app.domains.reports.sales_by_method import sales_by_unit_and_method

    default_start, default_end = _default_month_range(db, org_id)
    return sales_by_unit_and_method(
        db,
        org_id,
        start or default_start,
        end or default_end,
        exclude_project_ids=excluded,
        exclude_flagged_incomes=flagged_incomes,
        **dims,
    )


@router.get("/cash-series")
def cash_series(
    days: int = Query(default=90, ge=7, le=366),
    business_unit_id: str | None = Query(default=None),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    series = service.cash_series(db, org_id, days, business_unit_id=business_unit_id)
    # El cambio del rango (y el de cada cuenta) parte del saldo del primer día:
    # si es de antes de empezar en Atlas, ese saldo es cero o de muestra.
    return {**series, "comparison": snapshot_comparison(series["start"], tracking_start(db, org_id))}


@router.get("/category-series")
def category_series(
    months: int = Query(default=6, ge=2, le=24),
    parent_id: str | None = Query(default=None, max_length=36),
    dims: dict = Depends(dimension_params),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Gasto por categoría; las subcategorías suman en su padre. Con
    `parent_id`, el desglose de ese padre en sus subcategorías."""
    return service.category_series(db, org_id, months, parent_id=parent_id, **dims)
