from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.domains.categories import service
from app.models.category import Category
from app.models.organization import ACCOUNTING_ROLES
from app.models.user import User
from app.security.deps import get_current_org_id, get_current_user, require_role

router = APIRouter(prefix="/categories", tags=["categories"])


class CategoryRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    kind: str
    account_code: str
    active: bool
    system: bool = False
    # Subcategoría (L3-5): el id de su categoría padre; null si es de primer nivel.
    parent_id: str | None = None
    created_at: datetime
    # Sólo con include_inactive (la vista de Configuración): si ya tiene
    # operaciones (su cuenta ya no se cambia) y si la usa un módulo.
    in_use: bool | None = None
    module: bool | None = None


class CategoryCreate(BaseModel):
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["INCOME", "EXPENSE"]
    # Vacío: la cuenta genérica de su clase (4100 ventas, 5100 gastos operativos).
    account_code: str | None = Field(default=None, max_length=10)
    # Subcategoría: va bajo esta categoría y, sin cuenta elegida, hereda la suya.
    parent_id: str | None = Field(default=None, max_length=36)


class CategoryUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=100)
    account_code: str | None = Field(default=None, max_length=10)
    active: bool | None = None
    # null la vuelve de primer nivel; omitirlo no la mueve.
    parent_id: str | None = Field(default=None, max_length=36)


class CategoryAccount(BaseModel):
    code: str
    name: str
    default: bool


@router.get("", response_model=list[CategoryRead])
def list_categories(
    kind: str | None = Query(default=None, pattern="^(INCOME|EXPENSE)$"),
    include_inactive: bool = Query(default=False),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Por omisión sólo las activas: es lo que se ofrece al capturar. Con
    `include_inactive` vienen todas, para nombrar y filtrar lo ya registrado."""
    query = db.query(Category).filter(Category.organization_id == org_id)
    if not include_inactive:
        query = query.filter(Category.active.is_(True))
    if kind:
        query = query.filter(Category.kind == kind)
    categories = query.order_by(Category.kind, Category.name).all()
    if not include_inactive:
        return [CategoryRead.model_validate(category) for category in categories]
    used = service.categories_in_use(db, org_id)
    items = []
    for category in categories:
        item = CategoryRead.model_validate(category)
        item.in_use = category.id in used
        item.module = service.is_module_category(category)
        items.append(item)
    return items


@router.get("/accounts", response_model=list[CategoryAccount])
def list_category_accounts(
    kind: str = Query(pattern="^(INCOME|EXPENSE)$"),
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
):
    """Cuentas contables donde puede registrarse una categoría de esa clase."""
    default = service.DEFAULT_ACCOUNT_FOR_KIND[kind]
    return [
        CategoryAccount(code=account.code, name=account.name, default=account.code == default)
        for account in service.valid_accounts(db, org_id, kind)
    ]


def _detail(db: Session, org_id: str, category: Category) -> CategoryRead:
    item = CategoryRead.model_validate(category)
    item.in_use = service.operations_count(db, org_id, category.id) > 0
    item.module = service.is_module_category(category)
    return item


@router.post("", response_model=CategoryRead, status_code=201)
def create_category(
    payload: CategoryCreate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(ACCOUNTING_ROLES)),
):
    try:
        category = service.create_category(
            db,
            org_id,
            user.id,
            name=payload.name,
            kind=payload.kind,
            account_code=payload.account_code,
            parent_id=payload.parent_id,
        )
        db.commit()
    except service.CategoryError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    except IntegrityError as error:
        # Dos altas simultáneas del mismo nombre: la restricción frena a la segunda.
        db.rollback()
        raise HTTPException(status_code=400, detail="Ya existe una categoría con ese nombre.") from error
    db.refresh(category)
    return _detail(db, org_id, category)


@router.patch("/{category_id}", response_model=CategoryRead)
def update_category(
    category_id: str,
    payload: CategoryUpdate,
    db: Session = Depends(get_db),
    org_id: str = Depends(get_current_org_id),
    user: User = Depends(get_current_user),
    _role: None = Depends(require_role(ACCOUNTING_ROLES)),
):
    category = (
        db.query(Category).filter(Category.id == category_id, Category.organization_id == org_id).first()
    )
    if category is None:
        raise HTTPException(status_code=404, detail="Esa categoría no existe.")
    try:
        service.update_category(db, org_id, category, user.id, payload.model_dump(exclude_unset=True))
        db.commit()
    except service.CategoryError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail=str(error)) from error
    except IntegrityError as error:
        db.rollback()
        raise HTTPException(status_code=400, detail="Ya existe una categoría con ese nombre.") from error
    db.refresh(category)
    return _detail(db, org_id, category)
