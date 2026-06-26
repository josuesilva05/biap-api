from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.orm import Session, joinedload
from typing import List
from uuid import UUID
from app.database import get_db
from app import models, schemas, auth

router = APIRouter(prefix="/atas", tags=["ATAs"])

@router.get("", response_model=List[schemas.AtaResponse], summary="Listar ATAs")
def list_atas(
    skip: int = 0,
    limit: int = 100,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Lista todas as Atas de Registro de Preços cadastradas."""
    atas = db.query(models.Ata).offset(skip).limit(limit).all()
    return atas

@router.get("/monitoring", response_model=schemas.AtaMonitorPageResponse, summary="Obter dados para monitoramento das ATAs")
def get_ata_monitoring(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Retorna dados consolidados de consumo das ATAs para fins de monitoramento geral, com paginação no formato Spring Page."""
    from sqlalchemy import func
    
    total_elements = db.query(models.Ata).count()
    
    atas = (
        db.query(models.Ata)
        .options(joinedload(models.Ata.orgao_gerenciador))
        .offset(skip)
        .limit(limit)
        .all()
    )
    
    result = []
    for ata in atas:
        # Get items for the ATA
        items = (
            db.query(models.ItemAta)
            .options(joinedload(models.ItemAta.fornecedor))
            .filter(models.ItemAta.ata_id == ata.id)
            .all()
        )
        
        monitor_items = []
        for item in items:
            # Get balance for item from VwSaldoItemAta
            balance = (
                db.query(models.VwSaldoItemAta)
                .filter(models.VwSaldoItemAta.id == item.id)
                .first()
            )
            
            qty_consumida = balance.quantidade_consumida if balance else 0
            qty_saldo = balance.quantidade_saldo_disponivel if balance else item.quantidade_total_ofertada
            qty_consumida_part = balance.quantidade_consumida_participantes if balance else 0
            qty_consumida_car = balance.quantidade_consumida_caronas if balance else 0
            
            # Get participants of this item
            participants = (
                db.query(models.ItemAtaParticipante)
                .options(joinedload(models.ItemAtaParticipante.orgao))
                .filter(models.ItemAtaParticipante.item_ata_id == item.id)
                .all()
            )
            
            monitor_participants = []
            for p in participants:
                # Sum direct consumption by this organ for this item
                total_ja_pedido_direta = (
                    db.query(func.coalesce(func.sum(models.ItemPedido.quantidade_solicitada), 0))
                    .join(models.Pedido, models.Pedido.id == models.ItemPedido.pedido_id)
                    .filter(
                        models.ItemPedido.item_ata_id == item.id,
                        models.Pedido.orgao_comprador_id == p.orgao_id,
                        models.Pedido.tipo_adesao == "DIRETA",
                        models.Pedido.status.in_(["AUTORIZADO", "EMITIDO"])
                    )
                    .scalar()
                )
                
                monitor_participants.append(
                    schemas.ItemAtaParticipanteMonitorResponse(
                        orgao_id=p.orgao_id,
                        nome_orgao=p.orgao.nome,
                        cnpj_orgao=p.orgao.cnpj,
                        quantidade_planejada=p.quantidade_planejada,
                        quantidade_consumida=total_ja_pedido_direta
                    )
                )
                
            monitor_items.append(
                schemas.ItemAtaMonitorResponse(
                    id=item.id,
                    numero_item=item.numero_item,
                    descricao_especificacao=item.descricao_especificacao,
                    unidade_medida=item.unidade_medida,
                    marca_modelo=item.marca_modelo,
                    valor_unitario=item.valor_unitario,
                    fornecedor_razao_social=item.fornecedor.razao_social,
                    quantidade_total_ofertada=item.quantidade_total_ofertada,
                    quantidade_consumida=qty_consumida,
                    quantidade_saldo_disponivel=qty_saldo,
                    quantidade_consumida_participantes=qty_consumida_part,
                    quantidade_consumida_caronas=qty_consumida_car,
                    participantes=monitor_participants
                )
            )
            
        result.append(
            schemas.AtaMonitorResponse(
                id=ata.id,
                numero_ata=ata.numero_ata,
                processo_administrativo=ata.processo_administrativo,
                numero_pregao=ata.numero_pregao,
                data_assinatura=ata.data_assinatura,
                data_publicacao=ata.data_publicacao,
                vigencia_meses=ata.vigencia_meses,
                valor_total_global=ata.valor_total_global,
                orgao_gerenciador_nome=ata.orgao_gerenciador.nome,
                orgao_gerenciador_cnpj=ata.orgao_gerenciador.cnpj,
                items=monitor_items
            )
        )
        
    return schemas.AtaMonitorPageResponse.build(
        content=result,
        total_elements=total_elements,
        skip=skip,
        limit=limit,
    )


@router.patch("/{ata_id}", response_model=schemas.AtaResponse, summary="Editar metadados da ATA")
def update_ata(
    ata_id: UUID,
    payload: schemas.AtaUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.RoleChecker(["ADMIN_GERENCIADOR"]))
):
    """Atualiza os campos do cabeçalho de uma ATA. Cada campo alterado gera uma entrada no log de auditoria."""
    ata = db.query(models.Ata).filter(models.Ata.id == ata_id).first()
    if not ata:
        raise HTTPException(status_code=404, detail="ATA não encontrada.")

    # Mapeia campos do payload → atributos do model
    EDITAVEIS = {
        "numero_ata": "Número ATA",
        "processo_administrativo": "Processo Administrativo",
        "numero_pregao": "Número do Pregão",
        "data_assinatura": "Data de Assinatura",
        "data_publicacao": "Data de Publicação",
        "vigencia_meses": "Vigência (meses)",
        "valor_total_global": "Valor Total Global",
    }

    mudancas = []
    for campo, label in EDITAVEIS.items():
        novo = getattr(payload, campo)
        if novo is None:
            continue
        anterior = getattr(ata, campo)
        if str(anterior) != str(novo):
            mudancas.append((campo, label, str(anterior) if anterior is not None else None, str(novo)))
            setattr(ata, campo, novo)

    if not mudancas:
        return ata  # nada mudou, retorna sem gravar log

    # Verifica conflito de numero_ata
    if payload.numero_ata and payload.numero_ata != ata.numero_ata:
        existe = db.query(models.Ata).filter(
            models.Ata.numero_ata == payload.numero_ata,
            models.Ata.id != ata_id
        ).first()
        if existe:
            raise HTTPException(status_code=400, detail=f"Já existe uma ATA com o número {payload.numero_ata}.")

    for campo, label, anterior, novo in mudancas:
        log = models.AtaAuditLog(
            ata_id=ata.id,
            usuario_id=current_user.id,
            acao="EDICAO_METADADOS",
            campo_alterado=label,
            valor_anterior=anterior,
            valor_novo=novo,
        )
        db.add(log)

    db.commit()
    db.refresh(ata)
    return ata


@router.patch("/{ata_id}/status", response_model=schemas.AtaResponse, summary="Alterar status da ATA")
def update_ata_status(
    ata_id: UUID,
    payload: schemas.AtaStatusUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.RoleChecker(["ADMIN_GERENCIADOR"]))
):
    """Inativa, cancela ou reativa uma ATA. Justificativa é obrigatória. Gera log de auditoria."""
    STATUS_VALIDOS = {"ATIVA", "INATIVA", "CANCELADA"}
    if payload.status not in STATUS_VALIDOS:
        raise HTTPException(status_code=400, detail=f"Status inválido. Use: {', '.join(STATUS_VALIDOS)}")

    if not payload.justificativa or not payload.justificativa.strip():
        raise HTTPException(status_code=422, detail="Justificativa é obrigatória para alterar o status da ATA.")

    ata = db.query(models.Ata).filter(models.Ata.id == ata_id).first()
    if not ata:
        raise HTTPException(status_code=404, detail="ATA não encontrada.")

    if ata.status == payload.status:
        raise HTTPException(status_code=400, detail=f"A ATA já está com status '{payload.status}'.")

    ACAO_MAP = {
        "INATIVA": "INATIVACAO",
        "CANCELADA": "CANCELAMENTO",
        "ATIVA": "REATIVACAO",
    }

    status_anterior = ata.status
    ata.status = payload.status

    log = models.AtaAuditLog(
        ata_id=ata.id,
        usuario_id=current_user.id,
        acao=ACAO_MAP.get(payload.status, "ALTERACAO_STATUS"),
        campo_alterado="Status",
        valor_anterior=status_anterior,
        valor_novo=payload.status,
        justificativa=payload.justificativa.strip(),
    )
    db.add(log)
    db.commit()
    db.refresh(ata)
    return ata


@router.get("/{ata_id}/audit-log", response_model=list[schemas.AtaAuditLogResponse], summary="Histórico de auditoria da ATA")
def get_ata_audit_log(
    ata_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Retorna o histórico completo de alterações de uma ATA, do mais recente ao mais antigo."""
    ata_exists = db.query(models.Ata.id).filter(models.Ata.id == ata_id).first()
    if not ata_exists:
        raise HTTPException(status_code=404, detail="ATA não encontrada.")

    logs = (
        db.query(models.AtaAuditLog)
        .filter(models.AtaAuditLog.ata_id == ata_id)
        .order_by(models.AtaAuditLog.criado_em.desc())
        .all()
    )

    result = []
    for entry in logs:
        usuario_email = None
        if entry.usuario_id:
            u = db.query(models.Usuario).filter(models.Usuario.id == entry.usuario_id).first()
            usuario_email = u.email if u else None
        result.append(schemas.AtaAuditLogResponse(
            id=entry.id,
            ata_id=entry.ata_id,
            usuario_id=entry.usuario_id,
            usuario_email=usuario_email,
            acao=entry.acao,
            campo_alterado=entry.campo_alterado,
            valor_anterior=entry.valor_anterior,
            valor_novo=entry.valor_novo,
            justificativa=entry.justificativa,
            criado_em=entry.criado_em,
        ))
    return result

@router.get("/{ata_id}", response_model=schemas.AtaDetailResponse, summary="Obter detalhe da ATA")
def get_ata(
    ata_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Recupera os detalhes completos de uma ATA específica, incluindo seus lotes/grupos, itens e regras de carona."""
    ata = (
        db.query(models.Ata)
        .options(
            joinedload(models.Ata.orgao_gerenciador),
            joinedload(models.Ata.grupos),
            joinedload(models.Ata.items).joinedload(models.ItemAta.participantes).joinedload(models.ItemAtaParticipante.orgao),
            joinedload(models.Ata.regras_carona)
        )
        .filter(models.Ata.id == ata_id)
        .first()
    )
    if not ata:
        raise HTTPException(
            status_code=404,
            detail="Ata não encontrada."
        )
    return ata

@router.get("/{ata_id}/balances", response_model=schemas.AtaBalancePageResponse, summary="Listar saldos dos itens da ATA")
def get_ata_balances(
    ata_id: UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Consulta os saldos físicos disponíveis dos itens de uma determinada ATA, com paginação no formato Spring Page."""
    ata_exists = db.query(models.Ata.id).filter(models.Ata.id == ata_id).first()
    if not ata_exists:
        raise HTTPException(
            status_code=404,
            detail="Ata não encontrada."
        )
    
    total_elements = db.query(models.VwSaldoItemAta).filter(models.VwSaldoItemAta.ata_id == ata_id).count()
    
    balances = (
        db.query(models.VwSaldoItemAta)
        .filter(models.VwSaldoItemAta.ata_id == ata_id)
        .offset(skip)
        .limit(limit)
        .all()
    )
    
    return schemas.AtaBalancePageResponse.build(
        content=balances,
        total_elements=total_elements,
        skip=skip,
        limit=limit,
    )

@router.get("/balances/item/{item_ata_id}", response_model=schemas.VwSaldoItemAtaResponse, summary="Obter saldo do item da ATA")
def get_item_balance(
    item_ata_id: UUID,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user)
):
    """Consulta o saldo físico disponível de um único item específico de ATA."""
    balance = db.query(models.VwSaldoItemAta).filter(models.VwSaldoItemAta.id == item_ata_id).first()
    if not balance:
        raise HTTPException(
            status_code=404,
            detail="Saldo do item ou item não encontrado."
        )
    return balance

@router.post("", response_model=schemas.AtaResponse, status_code=status.HTTP_201_CREATED, summary="Criar ATA de forma aninhada")
def create_ata(
    ata_in: schemas.AtaCreateNested,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.RoleChecker(["ADMIN_GERENCIADOR"]))
):
    """Carga de Dados e Upload de ATA: Cadastra uma nova ATA contendo grupos, itens e regras de carona de forma aninhada."""
    # Check if number already exists
    db_ata = db.query(models.Ata).filter(models.Ata.numero_ata == ata_in.numero_ata).first()
    if db_ata:
        raise HTTPException(
            status_code=400,
            detail=f"Ata com número {ata_in.numero_ata} já existe."
        )

    # Validate managing organ
    organ = db.query(models.Orgao).filter(models.Orgao.id == ata_in.orgao_gerenciador_id).first()
    if not organ:
        raise HTTPException(
            status_code=400,
            detail=f"Órgão Gerenciador com ID {ata_in.orgao_gerenciador_id} não encontrado."
        )

    # Validate that current user belongs to the managing organ
    if current_user.orgao_id != ata_in.orgao_gerenciador_id:
        raise HTTPException(
            status_code=403,
            detail="Acesso negado: você só pode cadastrar uma ATA vinculada ao seu próprio órgão gerenciador."
        )

    # Create ATA
    new_ata = models.Ata(
        numero_ata=ata_in.numero_ata,
        processo_administrativo=ata_in.processo_administrativo,
        numero_pregao=ata_in.numero_pregao,
        orgao_gerenciador_id=ata_in.orgao_gerenciador_id,
        data_assinatura=ata_in.data_assinatura,
        data_publicacao=ata_in.data_publicacao,
        vigencia_meses=ata_in.vigencia_meses,
        valor_total_global=ata_in.valor_total_global
    )
    db.add(new_ata)
    db.flush()  # Popula new_ata.id

    # Create groups
    group_map = {}
    for group_in in ata_in.grupos:
        new_group = models.GrupoLote(
            ata_id=new_ata.id,
            numero_grupo=group_in.numero_grupo,
            descricao=group_in.descricao
        )
        db.add(new_group)
        db.flush()
        group_map[group_in.numero_grupo] = new_group

    # Create carona rules
    for rule_in in ata_in.regras_carona:
        new_rule = models.RegraLimiteCarona(
            ata_id=new_ata.id,
            percentual_maximo_do_saldo=rule_in.percentual_maximo_do_saldo,
            descricao=rule_in.descricao
        )
        db.add(new_rule)

    # Create items
    for item_in in ata_in.items:
        # Resolve group
        grupo = None
        if item_in.grupo_numero and item_in.grupo_numero in group_map:
            grupo = group_map[item_in.grupo_numero]
        grupo_id = grupo.id if grupo else None

        # Validate supplier
        supplier = db.query(models.Fornecedor).filter(models.Fornecedor.id == item_in.fornecedor_id).first()
        if not supplier:
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail=f"Fornecedor com ID {item_in.fornecedor_id} não encontrado."
            )

        # quantidade_total_ofertada: derivada da soma de cotas dos participantes ou informada manualmente
        if item_in.participantes:
            quantidade_total = sum(p.quantidade_planejada for p in item_in.participantes)
        elif item_in.quantidade_total_ofertada and item_in.quantidade_total_ofertada > 0:
            quantidade_total = item_in.quantidade_total_ofertada
        else:
            db.rollback()
            raise HTTPException(
                status_code=400,
                detail=(
                    f"Item {item_in.numero_item}: informe 'quantidade_total_ofertada' "
                    f"ou adicione participantes com cotas planejadas."
                )
            )

        new_item = models.ItemAta(
            ata_id=new_ata.id,
            grupo_id=grupo_id,
            fornecedor_id=item_in.fornecedor_id,
            numero_item=item_in.numero_item,
            descricao_especificacao=item_in.descricao_especificacao,
            unidade_medida=item_in.unidade_medida,
            marca_modelo=item_in.marca_modelo,
            url_imagem=item_in.url_imagem,
            valor_unitario=item_in.valor_unitario,
            quantidade_total_ofertada=quantidade_total
        )
        db.add(new_item)
        db.flush()

        # Adicionar órgãos participantes
        for part_in in item_in.participantes:
            # Validar se o órgão participante existe
            part_organ = db.query(models.Orgao).filter(models.Orgao.id == part_in.orgao_id).first()
            if not part_organ:
                db.rollback()
                raise HTTPException(
                    status_code=400,
                    detail=f"Órgão participante com ID {part_in.orgao_id} não encontrado para o item {item_in.numero_item}."
                )
            
            new_part = models.ItemAtaParticipante(
                item_ata_id=new_item.id,
                orgao_id=part_in.orgao_id,
                quantidade_planejada=part_in.quantidade_planejada
            )
            db.add(new_part)

    try:
        db.commit()
        db.refresh(new_ata)
        return new_ata
    except Exception as e:
        db.rollback()
        raise HTTPException(
            status_code=500,
            detail=f"Não foi possível criar a Ata de Registro de Preços: {str(e)}"
        )

