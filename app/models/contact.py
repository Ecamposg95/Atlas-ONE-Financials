from sqlalchemy import JSON, Column, Index, String

from app.database import Base
from app.models.mixins import AuditMixin, SoftDeleteMixin, TenantMixin, UUIDPKMixin


class _ContactColumns:
    name = Column(String(255), nullable=False)
    legal_name = Column(String(255), nullable=True)
    tax_id = Column(String(20), nullable=True)
    email = Column(String(255), nullable=True)
    phone = Column(String(30), nullable=True)
    notes = Column(String(1000), nullable=True)
    status = Column(String(20), nullable=False, default="ACTIVE")


class _ReceptorColumns:
    """Receptor de CFDI: razón social = legal_name y RFC = tax_id; el resto, claves del SAT."""

    fiscal_regime = Column(String(3), nullable=True)  # c_RegimenFiscal
    fiscal_postal_code = Column(String(5), nullable=True)  # c_CodigoPostal (domicilio fiscal)
    default_cfdi_use = Column(String(4), nullable=True)  # c_UsoCFDI


# R2·HU-18: "Particular" es persona física; "Empresa", persona moral. Nulo = sin
# definir (clientes viejos sin RFC que diga cuál son).
CUSTOMER_PERSON_TYPES = ("INDIVIDUAL", "COMPANY")


class Customer(Base, UUIDPKMixin, TenantMixin, AuditMixin, SoftDeleteMixin, _ContactColumns, _ReceptorColumns):
    __tablename__ = "customers"

    person_type = Column(String(12), nullable=True)


class Vendor(Base, UUIDPKMixin, TenantMixin, AuditMixin, SoftDeleteMixin, _ContactColumns):
    __tablename__ = "vendors"
    __table_args__ = (Index("ix_vendors_org_group", "organization_id", "group_name"),)

    # R2·HU-08.b: grupo del proveedor ("Laboratorios de referencia"). Una
    # etiqueta libre por empresa: no cambia cuentas ni pólizas, sólo agrupa.
    group_name = Column(String(80), nullable=True)
    # R3-06: otros nombres con que aparece en los archivos ("VNSA", "Vnsa Móvil").
    # El importador los compara normalizados (`normalize_alias`).
    aliases = Column(JSON, nullable=False, default=list, server_default="[]")
