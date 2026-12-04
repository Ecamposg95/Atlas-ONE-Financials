"""Depreciación automática mensual (R3-15): el job del cron pone al día a todas las empresas."""

from datetime import date
from decimal import Decimal

from app.jobs import monthly_depreciation as job
from app.models.accounting import JournalEntry, JournalEntryLine
from app.models.fixed_asset import FixedAsset
from tests.helpers import auth_headers, register


def _months_back(n: int) -> tuple[int, int]:
    today = date.today()
    index = today.year * 12 + (today.month - 1) - n
    return index // 12, index % 12 + 1


def _key(month: tuple[int, int]) -> str:
    return f"{month[0]:04d}-{month[1]:02d}"


def _company_with_asset(client, email: str):
    """Empresa con una laptop de 36,000 a 36 meses comprada hace tres meses:
    le faltan dos meses por depreciar (el de compra no cuenta)."""
    body = register(client, email=email, initial_cash="500000")
    headers = auth_headers(body)
    account = client.get("/api/accounts", headers=headers).json()[0]
    year, month = _months_back(3)
    response = client.post(
        "/api/fixed-assets",
        headers=headers,
        json={
            "name": "Laptop",
            "category": "EQUIPO_COMPUTO",
            "acquisition_date": date(year, month, 15).isoformat(),
            "cost": "36000",
            "useful_life_months": 36,
            "financial_account_id": account["id"],
        },
    )
    assert response.status_code == 201, response.text
    return body["organization"]["id"], headers, response.json()["id"]


def _depreciation_entries(db, org_id):
    return (
        db.query(JournalEntry)
        .filter(JournalEntry.organization_id == org_id, JournalEntry.source_type == "depreciation")
        .all()
    )


def test_catches_up_two_months_without_touching_the_current_one(client, db):
    org_id, _headers, asset_id = _company_with_asset(client, "a@example.com")

    results = job.run(db)

    assert [r.organization_id for r in results] == [org_id]
    result = results[0]
    assert result.ok
    assert result.months == [_key(_months_back(2)), _key(_months_back(1))]
    assert result.total == Decimal("2000")

    periods = sorted(e.source_id.rsplit(":", 1)[1] for e in _depreciation_entries(db, org_id))
    assert periods == [_key(_months_back(2)), _key(_months_back(1))]
    # Ninguna póliza en el mes en curso ni con fecha futura.
    first_of_month = date.today().replace(day=1)
    assert all(e.date < first_of_month for e in _depreciation_entries(db, org_id))
    asset = db.get(FixedAsset, asset_id)
    db.refresh(asset)
    assert Decimal(asset.accumulated_depreciation) == Decimal("2000")


def test_running_twice_changes_nothing(client, db):
    org_id, _headers, asset_id = _company_with_asset(client, "a@example.com")
    job.run(db)
    before = len(_depreciation_entries(db, org_id))

    second = job.run(db)

    assert all(r.ok and r.months == [] for r in second)
    assert len(_depreciation_entries(db, org_id)) == before
    asset = db.get(FixedAsset, asset_id)
    db.refresh(asset)
    assert Decimal(asset.accumulated_depreciation) == Decimal("2000")


def test_entries_balance(client, db):
    org_id, _headers, _asset_id = _company_with_asset(client, "a@example.com")
    job.run(db)

    entries = _depreciation_entries(db, org_id)
    assert entries
    for entry in entries:
        lines = db.query(JournalEntryLine).filter(JournalEntryLine.journal_entry_id == entry.id).all()
        debit = sum((Decimal(line.debit) for line in lines), Decimal("0"))
        credit = sum((Decimal(line.credit) for line in lines), Decimal("0"))
        assert debit == credit == Decimal("1000")
        assert entry.created_by is None  # corrida del sistema


def test_dry_run_writes_nothing(client, db):
    org_id, _headers, asset_id = _company_with_asset(client, "a@example.com")

    results = job.run(db, dry_run=True)

    assert results[0].ok and len(results[0].months) == 2  # dice qué haría
    assert _depreciation_entries(db, org_id) == []
    asset = db.get(FixedAsset, asset_id)
    db.refresh(asset)
    assert Decimal(asset.accumulated_depreciation) == Decimal("0")


def test_until_limits_the_catch_up(client, db):
    org_id, _headers, _asset_id = _company_with_asset(client, "a@example.com")

    results = job.run(db, until=_months_back(2))

    assert results[0].months == [_key(_months_back(2))]


def test_a_closed_month_does_not_stop_the_others(client, db):
    closed_org, closed_headers, _ = _company_with_asset(client, "cerrada@example.com")
    open_org, _headers, _ = _company_with_asset(client, "abierta@example.com")
    year, month = _months_back(1)
    response = client.post(
        "/api/periods/close", headers=closed_headers, json={"year": year, "month": month}
    )
    assert response.status_code in (200, 201), response.text

    results = {r.organization_id: r for r in job.run(db)}

    assert not results[closed_org].ok
    assert "cerrado" in results[closed_org].error
    # La empresa que falló se revierte completa, también el mes que sí estaba abierto.
    assert _depreciation_entries(db, closed_org) == []
    assert results[open_org].ok
    assert len(_depreciation_entries(db, open_org)) == 2


def test_cli_summary(client, db, monkeypatch, capsys):
    org_id, _headers, _ = _company_with_asset(client, "a@example.com")
    monkeypatch.setattr("app.database.SessionLocal", lambda: db)
    monkeypatch.setattr(db, "close", lambda: None)

    code = job.main(["--dry-run", "--org", org_id])

    assert code == 0
    out = capsys.readouterr().out
    assert "[simulación]" in out and org_id in out
    assert _depreciation_entries(db, org_id) == []
