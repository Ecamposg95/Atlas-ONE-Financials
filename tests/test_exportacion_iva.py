"""R2·HU-05.c y R2·HU-05.d: el IVA explícito también llega al Excel."""

import io
from datetime import date

from openpyxl import load_workbook

from tests.helpers import auth_headers, register


def _setup(client):
    body = register(client, initial_cash="100000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    expense_categories = {c["name"]: c for c in client.get("/api/categories?kind=EXPENSE", headers=headers).json()}
    ventas = next(
        c for c in client.get("/api/categories?kind=INCOME", headers=headers).json() if c["name"] == "Ventas"
    )
    return headers, account, expense_categories, ventas


def _post(client, headers, path, payload):
    response = client.post(path, headers=headers, json=payload)
    assert response.status_code == 201, response.text
    return response.json()


def _exempt_fees(client, headers, account, categories):
    """Honorarios exentos de 10,000 con 1,000 de ISR y 500 de IVA retenidos."""
    return _post(
        client,
        headers,
        "/api/expenses",
        {
            "date": date.today().isoformat(),
            "description": "Honorarios médicos",
            "amount": "10000",
            "tax_rate": "0",
            "tax_treatment": "EXEMPT",
            "retention_isr": "1000",
            "retention_iva": "500",
            "category_id": categories["Honorarios"]["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )


def _sheet(response):
    assert response.status_code == 200, response.text
    workbook = load_workbook(io.BytesIO(response.content))
    return list(workbook.active.iter_rows(values_only=True))


def test_expense_export_carries_treatment_and_retentions(client):
    headers, account, categories, _ventas = _setup(client)
    _exempt_fees(client, headers, account, categories)

    rows = _sheet(client.get("/api/expenses/export", headers=headers))
    header, row, total = rows[0], rows[1], rows[-1]
    columns = {name: index for index, name in enumerate(header)}
    assert header[9:15] == ("Tratamiento IVA", "Subtotal", "IVA", "Retención ISR", "Retención IVA", "Total")
    assert row[columns["Tratamiento IVA"]] == "Exento"
    assert row[columns["Subtotal"]] == 10000
    assert row[columns["IVA"]] == 0
    assert row[columns["Retención ISR"]] == 1000
    assert row[columns["Retención IVA"]] == 500
    assert row[columns["Total"]] == 10000
    assert total[columns["Retención ISR"]] == 1000
    assert total[columns["Retención IVA"]] == 500

    csv = client.get("/api/expenses/export", headers=headers, params={"format": "csv"}).text
    assert "Tratamiento IVA,Subtotal,IVA,Retención ISR,Retención IVA,Total" in csv.splitlines()[0]
    assert "Exento,10000.00,0.00,1000.00,500.00,10000.00" in csv


def test_income_and_movements_keep_the_columns_aligned(client):
    headers, account, categories, ventas = _setup(client)
    _exempt_fees(client, headers, account, categories)
    _post(
        client,
        headers,
        "/api/income",
        {
            "date": date.today().isoformat(),
            "description": "Consulta",
            "amount": "11600",
            "tax_rate": "0.16",
            "category_id": ventas["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )

    income = _sheet(client.get("/api/income/export", headers=headers))
    columns = {name: index for index, name in enumerate(income[0])}
    sale = income[1]
    assert sale[columns["Tratamiento IVA"]] == "Gravado"
    assert sale[columns["IVA"]] == 1600
    # Los ingresos no llevan retenciones: celdas vacías, no ceros inventados.
    assert sale[columns["Retención ISR"]] is None
    assert sale[columns["Retención IVA"]] is None
    assert sale[columns["Total"]] == 11600

    movements = _sheet(client.get("/api/transactions/export", headers=headers))
    columns = {name: index for index, name in enumerate(movements[0])}
    assert movements[0][2] == "Tipo"
    fees = next(row for row in movements[1:-1] if row[1] == "Honorarios médicos")
    # Del banco salió 10,000 − 1,500 retenido; el desglose cuadra con eso.
    assert fees[columns["Tratamiento IVA"]] == "Exento"
    assert fees[columns["Subtotal"]] == -10000
    assert fees[columns["Retención ISR"]] == 1000
    assert fees[columns["Retención IVA"]] == 500
    assert fees[columns["Total"]] == -8500


def test_vat_report_downloads_as_xlsx(client):
    headers, account, categories, ventas = _setup(client)
    _exempt_fees(client, headers, account, categories)
    _post(
        client,
        headers,
        "/api/income",
        {
            "date": date.today().isoformat(),
            "description": "Venta sin clasificar",
            "amount": "500",
            "tax_rate": "0",
            "category_id": ventas["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )
    _post(
        client,
        headers,
        "/api/income",
        {
            "date": date.today().isoformat(),
            "description": "Venta gravada",
            "amount": "11600",
            "tax_rate": "0.16",
            "category_id": ventas["id"],
            "financial_account_id": account["id"],
            "status": "PAID",
        },
    )

    response = client.get("/api/reports/iva/xlsx", headers=headers)
    assert response.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    )
    assert "reporte-iva-" in response.headers["content-disposition"]
    rows = _sheet(response)
    assert rows[0] == ("Concepto", "Tasa", "Operaciones", "Base", "IVA")
    by_label = {}
    for row in rows[1:]:
        by_label.setdefault(row[0], row)
    assert by_label["IVA que cobraste a tus clientes (trasladado)"][4] == 1600
    assert by_label["IVA que pagaste a proveedores (acreditable)"][4] == 0
    assert by_label["IVA a pagar"][4] == 1600
    assert by_label["ISR retenido"][4] == 1000
    assert by_label["IVA retenido"][4] == 500
    assert by_label["Operaciones sin IVA sin clasificar"][2] == 1

    titles = [row[0] for row in rows]
    expenses = rows[titles.index("GASTOS PAGADOS, POR IVA") + 1]
    assert expenses[0] == "Exento" and expenses[2] == 1 and expenses[3] == 10000
    income_start = titles.index("INGRESOS COBRADOS, POR IVA")
    taxed, unclassified, income_total = rows[income_start + 1 : income_start + 4]
    assert (taxed[0], taxed[1], taxed[3], taxed[4]) == ("Gravado", "16%", 10000, 1600)
    assert (unclassified[0], unclassified[3]) == ("Sin clasificar", 500)
    assert (income_total[0], income_total[2], income_total[3], income_total[4]) == ("Total", 2, 10500, 1600)

    csv = client.get("/api/reports/iva/csv", headers=headers)
    assert csv.status_code == 200
    assert "ISR retenido,,,,1000.00" in csv.text
