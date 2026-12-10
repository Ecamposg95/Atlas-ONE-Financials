"""Lectura de un CFDI recibido (factura de un proveedor), versiones 3.3 y 4.0.

Punto 4 de La Fe: el folio, el UUID y el XML de la factura dentro del gasto.
Sólo lee: no valida el sello ni consulta al SAT. El parser no resuelve
entidades externas ni sale a la red, y rechaza un DOCTYPE (un CFDI no lo trae
nunca; un XML con DOCTYPE es sospechoso).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal, InvalidOperation

from lxml import etree

NS_CFDI = {
    "4.0": "http://www.sat.gob.mx/cfd/4",
    "3.3": "http://www.sat.gob.mx/cfd/3",
}
NS_TFD = "http://www.sat.gob.mx/TimbreFiscalDigital"

# Impuesto del SAT (c_Impuesto): 001 ISR, 002 IVA, 003 IEPS.
ISR, IVA = "001", "002"

_PARSER = etree.XMLParser(
    no_network=True, resolve_entities=False, load_dtd=False, dtd_validation=False, huge_tree=False
)


class CfdiReadError(ValueError):
    """El archivo no es un CFDI que se pueda leer; el mensaje es para el usuario."""


@dataclass
class CfdiConcept:
    description: str
    quantity: Decimal
    amount: Decimal  # importe antes de descuento e impuestos
    discount: Decimal
    vat: Decimal  # IVA trasladado del concepto
    vat_rate: Decimal | None  # 0.16, 0.08, 0; None si exento o sin IVA
    vat_exempt: bool
    product_key: str | None

    @property
    def total(self) -> Decimal:
        """Lo que el concepto suma al total, sin retenciones."""
        return self.amount - self.discount + self.vat


@dataclass
class CfdiReceived:
    version: str
    uuid: str | None
    issuer_rfc: str
    issuer_name: str | None
    receiver_rfc: str
    receiver_name: str | None
    series: str | None
    folio: str | None
    date: datetime
    subtotal: Decimal
    discount: Decimal
    total: Decimal
    currency: str
    voucher_type: str  # I ingreso, E egreso, P pago...
    vat_transferred: Decimal
    retention_isr: Decimal
    retention_iva: Decimal
    concepts: list[CfdiConcept] = field(default_factory=list)

    @property
    def vat_rates(self) -> set[Decimal]:
        return {c.vat_rate for c in self.concepts if c.vat_rate is not None and c.vat_rate > 0}


def _dec(value: str | None) -> Decimal:
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(value)
    except InvalidOperation as error:
        raise CfdiReadError(f"Un importe del XML no es un número: {value!r}.") from error


def _rate(value: str | None) -> Decimal | None:
    if value in (None, ""):
        return None
    return _dec(value).quantize(Decimal("0.0001"))


def parse(data: bytes) -> CfdiReceived:
    """Lee el XML de un CFDI. Lanza CfdiReadError si no lo es."""
    if not data:
        raise CfdiReadError("El archivo está vacío.")
    if b"<!DOCTYPE" in data[:2048].upper() or b"<!ENTITY" in data[:4096].upper():
        raise CfdiReadError("El XML trae una declaración DOCTYPE o ENTITY: un CFDI no la lleva.")
    try:
        root = etree.fromstring(data, _PARSER)
    except etree.XMLSyntaxError as error:
        raise CfdiReadError("El archivo no es un XML válido.") from error
    if root.getroottree().docinfo.doctype:
        raise CfdiReadError("El XML trae una declaración DOCTYPE: un CFDI no la lleva.")

    version = root.get("Version") or root.get("version") or ""
    ns = NS_CFDI.get(version)
    if ns is None or etree.QName(root).localname != "Comprobante" or etree.QName(root).namespace != ns:
        raise CfdiReadError("El XML no es un CFDI 3.3 o 4.0 (falta el nodo Comprobante del SAT).")

    def node(parent, name):
        return parent.find(f"{{{ns}}}{name}")

    issuer = node(root, "Emisor")
    receiver = node(root, "Receptor")
    if issuer is None or receiver is None:
        raise CfdiReadError("Al CFDI le falta el emisor o el receptor.")

    try:
        issued = datetime.fromisoformat(root.get("Fecha") or "")
    except ValueError as error:
        raise CfdiReadError("La fecha del CFDI no es válida.") from error

    stamp = root.find(f"{{{ns}}}Complemento/{{{NS_TFD}}}TimbreFiscalDigital")
    uuid = stamp.get("UUID").strip().upper() if stamp is not None and stamp.get("UUID") else None

    concepts: list[CfdiConcept] = []
    concepts_node = node(root, "Conceptos")
    for item in concepts_node if concepts_node is not None else []:
        if etree.QName(item).localname != "Concepto":
            continue
        vat = Decimal("0")
        vat_rate: Decimal | None = None
        exempt = False
        for transfer in item.iterfind(f"{{{ns}}}Impuestos/{{{ns}}}Traslados/{{{ns}}}Traslado"):
            if transfer.get("Impuesto") != IVA:
                continue
            if transfer.get("TipoFactor") == "Exento":
                exempt = True
                continue
            vat += _dec(transfer.get("Importe"))
            vat_rate = _rate(transfer.get("TasaOCuota"))
        concepts.append(
            CfdiConcept(
                description=(item.get("Descripcion") or "").strip()[:500],
                quantity=_dec(item.get("Cantidad") or "1"),
                amount=_dec(item.get("Importe")),
                discount=_dec(item.get("Descuento")),
                vat=vat,
                vat_rate=vat_rate,
                vat_exempt=exempt,
                product_key=item.get("ClaveProdServ"),
            )
        )

    vat_transferred = Decimal("0")
    retention_isr = Decimal("0")
    retention_iva = Decimal("0")
    taxes = node(root, "Impuestos")
    if taxes is not None:
        for transfer in taxes.iterfind(f"{{{ns}}}Traslados/{{{ns}}}Traslado"):
            if transfer.get("Impuesto") == IVA and transfer.get("TipoFactor") != "Exento":
                vat_transferred += _dec(transfer.get("Importe"))
        for retention in taxes.iterfind(f"{{{ns}}}Retenciones/{{{ns}}}Retencion"):
            if retention.get("Impuesto") == ISR:
                retention_isr += _dec(retention.get("Importe"))
            elif retention.get("Impuesto") == IVA:
                retention_iva += _dec(retention.get("Importe"))

    return CfdiReceived(
        version=version,
        uuid=uuid,
        issuer_rfc=(issuer.get("Rfc") or "").strip().upper(),
        issuer_name=(issuer.get("Nombre") or "").strip() or None,
        receiver_rfc=(receiver.get("Rfc") or "").strip().upper(),
        receiver_name=(receiver.get("Nombre") or "").strip() or None,
        series=root.get("Serie") or None,
        folio=root.get("Folio") or None,
        date=issued,
        subtotal=_dec(root.get("SubTotal")),
        discount=_dec(root.get("Descuento")),
        total=_dec(root.get("Total")),
        currency=root.get("Moneda") or "MXN",
        voucher_type=root.get("TipoDeComprobante") or "",
        vat_transferred=vat_transferred,
        retention_isr=retention_isr,
        retention_iva=retention_iva,
        concepts=concepts,
    )
