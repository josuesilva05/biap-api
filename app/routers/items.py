from decimal import Decimal
from typing import Optional
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload

from app import auth, models, schemas
from app.database import get_db

router = APIRouter(prefix="/items", tags=["Catálogo / Marketplace"])


@router.get(
    "/search",
    response_model=schemas.ItemSearchPageResponse,
    summary="Buscar e filtrar itens do catálogo",
)
def search_items(
    q: Optional[str] = Query(
        None, description="Busca por palavra-chave na descrição do item"
    ),
    min_price: Optional[Decimal] = Query(None, description="Preço unitário mínimo"),
    max_price: Optional[Decimal] = Query(None, description="Preço unitário máximo"),
    marca: Optional[str] = Query(None, description="Filtrar por marca/modelo"),
    fornecedor_id: Optional[UUID] = Query(
        None, description="Filtrar por ID do fornecedor"
    ),
    numero_ata: Optional[str] = Query(
        None, description="Filtrar por número da ATA original"
    ),
    sort: Optional[str] = Query(
        "price_asc",
        description="Ordenação: 'price_asc' (menor preço) ou 'price_desc' (maior preço)",
    ),
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100, description="Itens por página"),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user),
):
    """
    Busca e filtra itens no catálogo da vitrine (Marketplace B2G).

    Retorna uma resposta paginada no formato Spring Page.
    """
    # Build base query for counting
    count_query = db.query(models.ItemAta)

    # Apply filters to count_query
    if q:
        count_query = count_query.filter(
            models.ItemAta.descricao_especificacao.ilike(f"%{q}%")
        )
    if min_price is not None:
        count_query = count_query.filter(models.ItemAta.valor_unitario >= min_price)
    if max_price is not None:
        count_query = count_query.filter(models.ItemAta.valor_unitario <= max_price)
    if marca:
        count_query = count_query.filter(
            models.ItemAta.marca_modelo.ilike(f"%{marca}%")
        )
    if fornecedor_id:
        count_query = count_query.filter(models.ItemAta.fornecedor_id == fornecedor_id)
    if numero_ata:
        count_query = count_query.join(
            models.Ata, models.Ata.id == models.ItemAta.ata_id
        ).filter(models.Ata.numero_ata.ilike(f"%{numero_ata}%"))

    total_elements = count_query.count()

    # Build data query with joins
    query = (
        db.query(models.ItemAta, models.VwSaldoItemAta.quantidade_saldo_disponivel)
        .join(models.VwSaldoItemAta, models.VwSaldoItemAta.id == models.ItemAta.id)
        .options(
            joinedload(models.ItemAta.fornecedor),
            joinedload(models.ItemAta.ata).joinedload(models.Ata.regras_carona),
            joinedload(models.ItemAta.grupo),
            joinedload(models.ItemAta.participantes),
        )
    )

    # Apply filters to data query
    if q:
        query = query.filter(models.ItemAta.descricao_especificacao.ilike(f"%{q}%"))
    if min_price is not None:
        query = query.filter(models.ItemAta.valor_unitario >= min_price)
    if max_price is not None:
        query = query.filter(models.ItemAta.valor_unitario <= max_price)
    if marca:
        query = query.filter(models.ItemAta.marca_modelo.ilike(f"%{marca}%"))
    if fornecedor_id:
        query = query.filter(models.ItemAta.fornecedor_id == fornecedor_id)
    if numero_ata:
        query = query.join(models.Ata, models.Ata.id == models.ItemAta.ata_id).filter(
            models.Ata.numero_ata.ilike(f"%{numero_ata}%")
        )

    # Determine sort direction
    is_sorted = sort in ("price_asc", "price_desc")
    if sort == "price_desc":
        query = query.order_by(models.ItemAta.valor_unitario.desc())
    else:
        query = query.order_by(models.ItemAta.valor_unitario.asc())

    results = query.offset(skip).limit(limit).all()

    # Map results
    response_items = []
    for item, saldo_disp in results:
        item.quantidade_saldo_disponivel = saldo_disp
        response_items.append(item)

    page_number = skip // limit if limit > 0 else 0
    total_pages = (total_elements + limit - 1) // limit if limit > 0 else 0
    number_of_elements = len(response_items)
    is_first = page_number == 0
    is_last = page_number >= total_pages - 1 or total_pages == 0
    is_empty = number_of_elements == 0

    return schemas.ItemSearchPageResponse(
        content=response_items,
        empty=is_empty,
        first=is_first,
        last=is_last,
        number=page_number,
        numberOfElements=number_of_elements,
        pageable=schemas.PageableResponse(
            offset=skip,
            pageNumber=page_number,
            pageSize=limit,
            paged=True,
            sort=schemas.SortResponse(
                empty=not is_sorted,
                sorted=is_sorted,
                unsorted=not is_sorted,
            ),
            unpaged=False,
        ),
        size=limit,
        sort=schemas.SortResponse(
            empty=not is_sorted,
            sorted=is_sorted,
            unsorted=not is_sorted,
        ),
        totalElements=total_elements,
        totalPages=total_pages,
    )


@router.put(
    "/{item_ata_id}",
    response_model=schemas.ItemAtaResponse,
    summary="Atualizar um item da ATA",
)
def update_item_ata(
    item_ata_id: UUID,
    item_update: schemas.ItemAtaUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user),
):
    """
    Atualiza as informações de um item de ATA (ItemAta) por ID.

    Regras de autorização e validação (Modelo 1):
    - Se o usuário for ADMIN_GERENCIADOR e gerencia a ATA (ou seja, o orgao_gerenciador_id da ATA associada ao item é igual ao orgao_id do usuário atual):
      - Permite atualizar qualquer um dos campos fornecidos: descricao_especificacao, unidade_medida, marca_modelo, valor_unitario, quantidade_total_ofertada.
    - Se o usuário for FORNECEDOR e é o fornecedor do item (ou seja, o fornecedor_id do item é igual ao fornecedor_id do usuário atual):
      - Permite atualizar APENAS o campo marca_modelo.
      - Se o usuário tentar enviar qualquer outro campo para atualização, retorna erro 403 Forbidden.
    - Em qualquer outro caso (usuário não tem permissão), retorna erro 403 Forbidden.
    """
    # 1. Buscar o item com sua ATA associada
    item = (
        db.query(models.ItemAta)
        .options(joinedload(models.ItemAta.ata))
        .filter(models.ItemAta.id == item_ata_id)
        .first()
    )
    if not item:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Item da ATA não encontrado."
        )

    user_role = (
        current_user.papel.value
        if hasattr(current_user.papel, "value")
        else current_user.papel
    )

    # 2. Verificar permissões com base no papel
    is_admin_gerenciador = (
        user_role == "ADMIN_GERENCIADOR"
        and item.ata.orgao_gerenciador_id == current_user.orgao_id
    )
    is_fornecedor_dono = (
        user_role == "FORNECEDOR" and item.fornecedor_id == current_user.fornecedor_id
    )

    if not is_admin_gerenciador and not is_fornecedor_dono:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso negado: você não tem permissão para editar este item.",
        )

    # 3. Extrair dados enviados no corpo da requisição
    update_data = item_update.model_dump(exclude_unset=True)

    # Se for FORNECEDOR, validar que apenas marca_modelo e url_imagem estão sendo atualizados
    if is_fornecedor_dono:
        other_fields = [
            k for k in update_data.keys() if k not in ["marca_modelo", "url_imagem"]
        ]
        if other_fields:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Acesso negado: fornecedores só têm permissão para atualizar os campos 'marca_modelo' e 'url_imagem'.",
            )

    # 4. Aplicar as alterações
    for field, value in update_data.items():
        setattr(item, field, value)

    try:
        db.commit()
        db.refresh(item)
        return item
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao atualizar o item da ATA: {str(e)}",
        )
