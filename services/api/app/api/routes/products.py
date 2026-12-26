from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.database import get_db
from app.deps import get_current_workspace, require_workspace_editor
from app.models import Product, Workspace
from app.schemas import ProductCreate, ProductRead

router = APIRouter(prefix="/products", tags=["products"])


@router.post("", response_model=ProductRead, status_code=status.HTTP_201_CREATED)
def create_product(
    payload: ProductCreate,
    workspace: Workspace = Depends(require_workspace_editor),
    db: Session = Depends(get_db),
) -> Product:
    product = Product(workspace_id=workspace.id, name=payload.name.strip(), slug=payload.slug)
    db.add(product)
    try:
        db.commit()
    except IntegrityError as exc:
        db.rollback()
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Product slug already exists") from exc
    db.refresh(product)
    return product


@router.get("", response_model=list[ProductRead])
def list_products(
    workspace: Workspace = Depends(get_current_workspace),
    db: Session = Depends(get_db),
) -> list[Product]:
    return list(
        db.scalars(
            select(Product)
            .where(Product.workspace_id == workspace.id)
            .order_by(Product.created_at.desc(), Product.id)
        ).all()
    )
