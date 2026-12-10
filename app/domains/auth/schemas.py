from __future__ import annotations

from decimal import Decimal

from pydantic import BaseModel, ConfigDict, EmailStr, Field, computed_field

from app.domains.fiscal_mx.schemas import FiscalReadiness


class RegisterRequest(BaseModel):
    email: EmailStr
    password: str = Field(min_length=8, max_length=128)
    name: str = Field(min_length=1, max_length=255)
    business_name: str = Field(min_length=1, max_length=255)
    business_type: str | None = Field(default=None, max_length=50)
    initial_cash: Decimal | None = Field(default=None, ge=0, allow_inf_nan=False)


class LoginRequest(BaseModel):
    email: EmailStr
    password: str


class RefreshRequest(BaseModel):
    refresh_token: str


class UserRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    email: str
    name: str
    status: str


class OrganizationRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    legal_name: str | None
    tax_id: str | None
    currency: str
    country: str
    timezone: str
    business_type: str | None
    default_tax_rate: Decimal
    ai_budget_usd: Decimal | None = None
    ai_enabled: bool = True
    # Marca propia de la empresa (acento y logotipo en el front); null = Atlas Financials.
    brand: str | None = None
    # Si la empresa definió unidades o contribuyentes, el front muestra selectores
    # y filtros; si no, nada cambia. Lo llena GET /organizations/current.
    has_business_units: bool = False
    has_fiscal_entities: bool = False
    # Emisor de CFDI: claves del SAT (c_RegimenFiscal, c_CodigoPostal).
    fiscal_regime: str | None = None
    fiscal_postal_code: str | None = None

    @computed_field
    @property
    def fiscal_readiness(self) -> FiscalReadiness:
        """Qué le falta a la empresa para emitir facturas (lo calcula el backend)."""
        from app.domains.fiscal_mx.service import emisor_readiness

        return FiscalReadiness(
            **emisor_readiness(self.tax_id, self.legal_name, self.fiscal_regime, self.fiscal_postal_code)
        )


class MembershipRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    organization_id: str
    role: str
    # Facultad efectiva (el dueño siempre): el front decide qué avisos enseñar.
    can_authorize: bool = False
    # Facultad efectiva de reabrir periodos (punto 8): el front oculta «Reabrir».
    can_reopen_periods: bool = False


class AuthResponse(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    user: UserRead
    organization: OrganizationRead | None = None


class MeResponse(BaseModel):
    user: UserRead
    memberships: list[MembershipRead]
    organizations: list[OrganizationRead]
