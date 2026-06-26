import pytest
import os
from app.services.pdf_parser import parse_ata_pdf
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from app.database import Base
from app import models

# Configura banco de dados em memória para o teste
DATABASE_URL = "sqlite:///:memory:"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})
TestingSessionLocal = sessionmaker(autocommit=False, autoflush=False, bind=engine)

@pytest.fixture(scope="module")
def db_session():
    Base.metadata.create_all(bind=engine)
    db = TestingSessionLocal()
    try:
        # Inserir alguns fornecedores de teste que existem nos PDFs para verificar a vinculação
        f1 = models.Fornecedor(
            cnpj="27.595.780/0001-16",
            razao_social="CS BRASIL FROTAS S.A",
            endereco="Av. Saraiva, 400"
        )
        f2 = models.Fornecedor(
            cnpj="24.706.550/0001-99",
            razao_social="ATM SOLUÇÕES EM SERVIÇOS LTDA",
            endereco="Rua Coletora 1"
        )
        f3 = models.Fornecedor(
            cnpj="23.207.454/0001-33",
            razao_social="ART CAR VEÍCULOS LTDA",
            endereco="Rua dos Curiós, 16"
        )
        f4 = models.Fornecedor(
            cnpj="30.587.848/0001-20",
            razao_social="TM VEÍCULOS E SERVIÇOS LTDA",
            endereco="Rua Professor Pedro Gardes"
        )
        db.add_all([f1, f2, f3, f4])
        db.commit()
        yield db
    finally:
        db.close()
        Base.metadata.drop_all(bind=engine)

def test_parse_vehicles_ata(db_session):
    pdf_path = "/code/uploads/test_ata.pdf"
    if not os.path.exists(pdf_path):
        pytest.skip("PDF de teste não encontrado no container")
        
    with open(pdf_path, "rb") as f:
        contents = f.read()
        
    result = parse_ata_pdf(contents, db_session)
    import json
    print("\nPARSED ATA RESULT:")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\nEND PARSED ATA RESULT\n")
    
    # Valida metadados principais
    assert "004/2026" in result["numero_ata"]
    assert "2026/02942" in result["processo_administrativo"]
    assert "003/2026" in result["numero_pregao"]
    assert result["data_assinatura"] == "2026-02-27"
    assert result["vigencia_meses"] == 12
    
    # Valida se os itens foram extraídos e fornecedores vinculados
    assert len(result["items"]) > 0
    # Verifica primeiro item (Hatch 1.0, CS Brasil Frotas, Qtd 13320, Valor 2625.83)
    item1 = result["items"][0]
    assert item1["numero_item"] == "01"
    assert "HATCH" in item1["descricao_especificacao"].upper()
    assert item1["unidade_medida"] == "MENSAL"
    assert item1["quantidade_manual"] == 13320
    assert item1["valor_unitario"] == 2625.83
    assert item1["fornecedor_id"] != "" # Deve ter vinculado com a CS Brasil
    
    # Verifica fornecedor vinculado do item 1
    import uuid
    supplier = db_session.query(models.Fornecedor).filter(models.Fornecedor.id == uuid.UUID(item1["fornecedor_id"])).first()
    assert supplier.razao_social == "CS BRASIL FROTAS S.A"

def test_parse_edital(db_session):
    pdf_path = "/code/uploads/test_edital.pdf"
    if not os.path.exists(pdf_path):
        pytest.skip("PDF de edital de teste não encontrado no container")
        
    with open(pdf_path, "rb") as f:
        contents = f.read()
        
    result = parse_ata_pdf(contents, db_session)
    import json
    print("\nPARSED EDITAL RESULT:")
    print(json.dumps(result, indent=2, ensure_ascii=False))
    print("\nEND PARSED EDITAL RESULT\n")
    
    assert "002/2026" in result["numero_ata"]
    assert "2025/06016" in result["processo_administrativo"]
    assert result["vigencia_meses"] == 24
    assert len(result["items"]) > 0
    
    # Verifica primeiro item (Serviços de motorista cat B, 124 postos, R$ 198.917,04)
    item1 = result["items"][0]
    assert item1["numero_item"] == "01"
    assert "MOTORISTA" in item1["descricao_especificacao"].upper()
    assert item1["unidade_medida"] == "POS"
    assert item1["quantidade_manual"] == 124
    assert item1["valor_unitario"] == 198917.04

