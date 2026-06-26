import os
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, File, HTTPException, UploadFile, status

from app import auth, models

router = APIRouter(prefix="/uploads", tags=["Upload de Arquivos"])

# Pasta base onde as imagens serão salvas dentro do container
UPLOAD_DIR = Path("/code/uploads/items")
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

# Tipos de arquivo de imagem aceitos
ALLOWED_CONTENT_TYPES = {
    "image/jpeg",
    "image/jpg",
    "image/png",
    "image/webp",
    "image/gif",
}

# Extensões correspondentes
CONTENT_TYPE_TO_EXT = {
    "image/jpeg": ".jpg",
    "image/jpg": ".jpg",
    "image/png": ".png",
    "image/webp": ".webp",
    "image/gif": ".gif",
}

# Tamanho máximo: 5MB
MAX_FILE_SIZE = 5 * 1024 * 1024


@router.post(
    "/image",
    summary="Fazer upload de uma imagem de produto",
    status_code=status.HTTP_201_CREATED,
)
async def upload_image(
    file: UploadFile = File(..., description="Arquivo de imagem (JPEG, PNG, WEBP ou GIF, máx 5MB)"),
    current_user: models.Usuario = Depends(auth.get_current_user),
):
    """
    Recebe um arquivo de imagem, valida o tipo e tamanho, salva na pasta
    de uploads do servidor e retorna a URL pública para acesso.

    Papéis permitidos: ADMIN_GERENCIADOR, FORNECEDOR.
    """
    user_role = (
        current_user.papel.value
        if hasattr(current_user.papel, "value")
        else current_user.papel
    )

    if user_role not in ("ADMIN_GERENCIADOR", "FORNECEDOR"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apenas administradores gerenciadores e fornecedores podem fazer upload de imagens.",
        )

    # Validar tipo de conteúdo
    if file.content_type not in ALLOWED_CONTENT_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Tipo de arquivo não suportado: '{file.content_type}'. "
                   f"Use JPEG, PNG, WEBP ou GIF.",
        )

    # Ler o conteúdo e validar tamanho
    contents = await file.read()
    if len(contents) > MAX_FILE_SIZE:
        raise HTTPException(
            status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Arquivo muito grande. O tamanho máximo permitido é 5MB.",
        )

    # Gerar nome único para o arquivo
    extension = CONTENT_TYPE_TO_EXT[file.content_type]
    unique_filename = f"{uuid.uuid4()}{extension}"
    file_path = UPLOAD_DIR / unique_filename

    # Salvar o arquivo no disco
    try:
        with open(file_path, "wb") as f:
            f.write(contents)
    except OSError as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao salvar o arquivo no servidor: {str(e)}",
        )

    # Retornar a URL relativa (o frontend vai montar a URL completa com a base da API)
    return {
        "url": f"/uploads/items/{unique_filename}",
        "filename": unique_filename,
        "content_type": file.content_type,
        "size_bytes": len(contents),
    }


# Adicionar importações necessárias para o parse_pdf
from sqlalchemy.orm import Session
from app.database import get_db
from app.services.pdf_parser import parse_ata_pdf

@router.post(
    "/parse-pdf",
    summary="Analisar PDF de ATA e extrair informações estruturadas",
    status_code=status.HTTP_200_OK,
)
async def parse_pdf(
    file: UploadFile = File(..., description="Arquivo PDF da ATA para análise"),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(auth.get_current_user),
):
    """
    Recebe um arquivo PDF de ATA de Registro de Preços, extrai o texto,
    realiza a análise via expressões regulares para coletar metadados,
    lotes e itens, e tenta associar fornecedores cadastrados na base pelo CNPJ/nome.

    Papéis permitidos: ADMIN_GERENCIADOR.
    """
    user_role = (
        current_user.papel.value
        if hasattr(current_user.papel, "value")
        else current_user.papel
    )

    if user_role != "ADMIN_GERENCIADOR":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Apenas administradores gerenciadores podem analisar PDFs de ATAs.",
        )

    if file.content_type != "application/pdf":
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Tipo de arquivo não suportado: '{file.content_type}'. Use apenas arquivos PDF.",
        )

    try:
        contents = await file.read()
        parsed_data = parse_ata_pdf(contents, db)
        return parsed_data
    except Exception as e:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail=f"Erro ao processar o PDF da ATA: {str(e)}",
        )

