from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload
from typing import List
from uuid import UUID
from app.database import get_db
from app import models, schemas, auth

router = APIRouter(prefix="/suppliers", tags=["Fornecedores"])

@router.get("", response_model=List[schemas.FornecedorResponse], summary="Listar fornecedores")
def list_suppliers(
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Lista todos os fornecedores cadastrados."""
    suppliers = db.query(models.Fornecedor).offset(skip).limit(limit).all()
    return suppliers

@router.post("", response_model=schemas.FornecedorResponse, status_code=status.HTTP_201_CREATED, summary="Criar fornecedor")
def create_supplier(
    supplier: schemas.FornecedorCreate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.RoleChecker(["ADMIN_GERENCIADOR"]))
):
    """Cadastra um novo fornecedor. Retorna erro se o CNPJ já estiver cadastrado."""
    # Check if CNPJ already exists
    db_supplier = db.query(models.Fornecedor).filter(models.Fornecedor.cnpj == supplier.cnpj).first()
    if db_supplier:
        raise HTTPException(
            status_code=400,
            detail="Um fornecedor com este CNPJ já existe."
        )
    
    new_supplier = models.Fornecedor(**supplier.model_dump())
    db.add(new_supplier)
    db.commit()
    db.refresh(new_supplier)
    return new_supplier

@router.get("/{supplier_id}", response_model=schemas.FornecedorResponse, summary="Obter detalhe do fornecedor")
def get_supplier(
    supplier_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Recupera os dados cadastrais de um fornecedor específico por ID."""
    supplier = db.query(models.Fornecedor).filter(models.Fornecedor.id == supplier_id).first()
    if not supplier:
        raise HTTPException(
            status_code=404,
            detail="Fornecedor não encontrado."
        )
    return supplier

@router.get("/{supplier_id}/items", response_model=schemas.SupplierItemPageResponse, summary="Listar itens ganhos pelo fornecedor")
def get_supplier_items(
    supplier_id: UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Lista os itens ganhos por um fornecedor específico, incluindo o saldo físico disponível, com paginação no formato Spring Page."""
    user_role = current_user.papel.value if hasattr(current_user.papel, "value") else current_user.papel
    if user_role == "FORNECEDOR" and current_user.fornecedor_id != supplier_id:
        raise HTTPException(
            status_code=403,
            detail="Acesso negado: você só pode consultar os itens da sua própria empresa."
        )
    supplier_exists = db.query(models.Fornecedor.id).filter(models.Fornecedor.id == supplier_id).first()
    if not supplier_exists:
        raise HTTPException(
            status_code=404,
            detail="Fornecedor não encontrado."
        )
    
    total_elements = db.query(models.ItemAta).filter(models.ItemAta.fornecedor_id == supplier_id).count()
    
    results = (
        db.query(models.ItemAta, models.VwSaldoItemAta.quantidade_saldo_disponivel)
        .join(models.VwSaldoItemAta, models.VwSaldoItemAta.id == models.ItemAta.id)
        .options(
            joinedload(models.ItemAta.fornecedor),
            joinedload(models.ItemAta.ata),
            joinedload(models.ItemAta.grupo)
        )
        .filter(models.ItemAta.fornecedor_id == supplier_id)
        .offset(skip)
        .limit(limit)
        .all()
    )
    
    response_items = []
    for item, saldo_disp in results:
        item.quantidade_saldo_disponivel = saldo_disp
        response_items.append(item)
    
    return schemas.SupplierItemPageResponse.build(
        content=response_items,
        total_elements=total_elements,
        skip=skip,
        limit=limit,
    )

@router.get("/{supplier_id}/orders", response_model=schemas.SupplierOrderPageResponse, summary="Listar pedidos do fornecedor (Central de Notificações)")
def get_supplier_orders(
    supplier_id: UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Central de Notificações do Fornecedor: Lista os pedidos que contêm itens deste fornecedor, com paginação no formato Spring Page."""
    user_role = current_user.papel.value if hasattr(current_user.papel, "value") else current_user.papel
    if user_role == "FORNECEDOR" and current_user.fornecedor_id != supplier_id:
        raise HTTPException(
            status_code=403,
            detail="Acesso negado: você só pode consultar pedidos direcionados à sua própria empresa."
        )
    supplier_exists = db.query(models.Fornecedor.id).filter(models.Fornecedor.id == supplier_id).first()
    if not supplier_exists:
        raise HTTPException(
            status_code=404,
            detail="Fornecedor não encontrado."
        )
    
    base_join = (
        db.query(models.Pedido.id)
        .join(models.ItemPedido, models.ItemPedido.pedido_id == models.Pedido.id)
        .join(models.ItemAta, models.ItemAta.id == models.ItemPedido.item_ata_id)
        .filter(models.ItemAta.fornecedor_id == supplier_id)
    )
    total_elements = base_join.distinct().count()
    
    orders = (
        db.query(models.Pedido)
        .options(
            joinedload(models.Pedido.orgao_comprador),
            joinedload(models.Pedido.itens).joinedload(models.ItemPedido.item_ata)
        )
        .join(models.ItemPedido, models.ItemPedido.pedido_id == models.Pedido.id)
        .join(models.ItemAta, models.ItemAta.id == models.ItemPedido.item_ata_id)
        .filter(models.ItemAta.fornecedor_id == supplier_id)
        .order_by(models.Pedido.data_pedido.desc())
        .distinct()
        .offset(skip)
        .limit(limit)
        .all()
    )
    
    return schemas.SupplierOrderPageResponse.build(
        content=orders,
        total_elements=total_elements,
        skip=skip,
        limit=limit,
    )


@router.put("/{supplier_id}", response_model=schemas.FornecedorResponse, summary="Atualizar fornecedor")
def update_supplier(
    supplier_id: UUID,
    supplier_data: schemas.FornecedorUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.RoleChecker(["ADMIN_GERENCIADOR"]))
):
    """Atualiza dados cadastrais de um fornecedor."""
    db_supplier = db.query(models.Fornecedor).filter(models.Fornecedor.id == supplier_id).first()
    if not db_supplier:
        raise HTTPException(status_code=404, detail="Fornecedor não encontrado.")
    
    # Check CNPJ conflict if CNPJ is updated
    if supplier_data.cnpj and supplier_data.cnpj != db_supplier.cnpj:
        conflict = db.query(models.Fornecedor).filter(models.Fornecedor.cnpj == supplier_data.cnpj).first()
        if conflict:
            raise HTTPException(status_code=400, detail="Um fornecedor com este CNPJ já existe.")

    update_dict = supplier_data.model_dump(exclude_unset=True)
    for key, value in update_dict.items():
        setattr(db_supplier, key, value)

    db.commit()
    db.refresh(db_supplier)
    return db_supplier


@router.delete("/{supplier_id}", status_code=status.HTTP_204_NO_CONTENT, summary="Deletar fornecedor")
def delete_supplier(
    supplier_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.RoleChecker(["ADMIN_GERENCIADOR"]))
):
    """Exclui um fornecedor se ele não tiver vínculos ativos."""
    db_supplier = db.query(models.Fornecedor).filter(models.Fornecedor.id == supplier_id).first()
    if not db_supplier:
        raise HTTPException(status_code=404, detail="Fornecedor não encontrado.")
    
    # Check relationships
    if db_supplier.items or db_supplier.users:
        raise HTTPException(
            status_code=400,
            detail="Este fornecedor possui itens de ata ou usuários vinculados e não pode ser excluído."
        )

    db.delete(db_supplier)
    db.commit()
    return

