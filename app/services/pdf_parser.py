import io
import re
import uuid
import pypdf
from datetime import datetime
from sqlalchemy.orm import Session
from app import models

# Mapeamento de meses em português para números
MESES = {
    "janeiro": 1, "fevereiro": 2, "março": 3, "abril": 4, "maio": 5, "junho": 6,
    "julho": 7, "agosto": 8, "setembro": 9, "outubro": 10, "novembro": 11, "dezembro": 12
}

def parse_date(date_str: str) -> str:
    # Caso 1: dd/mm/aaaa
    m1 = re.search(r"(\d{2})/(\d{2})/(\d{4})", date_str)
    if m1:
        return f"{m1.group(3)}-{m1.group(2)}-{m1.group(1)}"
    
    # Caso 2: dd de [mês] de aaaa
    m2 = re.search(r"(\d{1,2})\s+de\s+([a-zA-ZçÇãÃõÕ]+)\s+de\s+(\d{4})", date_str, re.IGNORECASE)
    if m2:
        day = int(m2.group(1))
        month_name = m2.group(2).lower()
        year = int(m2.group(3))
        month = MESES.get(month_name, 1)
        return f"{year:04d}-{month:02d}-{day:02d}"
    
    return ""

def clean_cnpj(cnpj_str: str) -> str:
    return re.sub(r"\D", "", cnpj_str)

def clean_company_name(name: str) -> str:
    name = name.lower()
    suffixes = ["ltda", "s.a", "sa", "eireli", "epp", "me", "epp.", "me.", "eireli.", "s/a", "ltd"]
    for suf in suffixes:
        name = re.sub(rf"\b{suf}\b", "", name)
    name = re.sub(r"[^\w\s]", "", name)
    return " ".join(name.split())

def parse_ata_pdf(file_contents: bytes, db: Session) -> dict:
    reader = pypdf.PdfReader(io.BytesIO(file_contents))
    
    # 0. Detect document type (ATA vs EDITAL) based on keywords in the first 2 pages
    first_pages_text = ""
    for page in reader.pages[:2]:
        page_text = page.extract_text()
        if page_text:
            first_pages_text += page_text + "\n"
            
    first_pages_upper = first_pages_text.upper()
    is_edital = False
    if "EDITAL DO PREGÃO" in first_pages_upper or "EDITAL DE LICITAÇÃO" in first_pages_upper or "EDITAL PE" in first_pages_upper or "EDITAL n" in first_pages_upper:
        idx_edital = first_pages_upper.find("EDITAL")
        idx_ata = first_pages_upper.find("ATA DE REGISTRO DE PREÇOS")
        if idx_ata == -1 or (idx_edital != -1 and idx_edital < idx_ata):
            is_edital = True
            
    full_text = ""
    for page in reader.pages:
        page_text = page.extract_text()
        if page_text:
            full_text += page_text + "\n"
            
    # 1. Auto-registro de Fornecedores contidos no cabeçalho do PDF
    supplier_blocks = re.split(r"(?=EMPRESA:\s*)", full_text)
    if len(supplier_blocks) > 1:
        for block in supplier_blocks[1:]:
            cnpj_match = re.search(r"CNPJ:\s*(\d{2}\.\d{3}\.\d{3}/\d{4}-\d{2})", block)
            if not cnpj_match:
                continue
                
            cnpj = cnpj_match.group(1).strip()
            
            razao_match = re.search(r"EMPRESA:\s*(.+)", block)
            razao_social = razao_match.group(1).strip() if razao_match else ""
            if "\n" in razao_social:
                razao_social = razao_social.split("\n")[0].strip()
                
            endereco = ""
            endereco_match = re.search(r"ENDEREÇO:\s*(.+?)(?=\n[A-Z\s]+:|\nREPRESENTANTE:|\nCONTATO:|\nE-MAIL:|$)", block, re.DOTALL)
            if endereco_match:
                endereco = re.sub(r"\s+", " ", endereco_match.group(1)).strip()
                
            nome_rep = ""
            cpf_rep = ""
            rep_match = re.search(r"REPRESENTANTE:\s*NOME:\s*(.+?)(?=\n|CPF:|$)", block, re.IGNORECASE)
            if rep_match:
                nome_rep = rep_match.group(1).strip()
                
            cpf_match = re.search(r"CPF:\s*([^\s\n]+)", block)
            if cpf_match:
                cpf_rep = cpf_match.group(1).strip()
                
            telefone = ""
            contato_match = re.search(r"CONTATO:\s*([^\n]+)", block)
            if contato_match:
                telefone = contato_match.group(1).strip()
                
            email = ""
            email_match = re.search(r"E-MAIL:\s*([^\s\n]+)", block, re.IGNORECASE)
            if email_match:
                email = email_match.group(1).strip()
                
            if cnpj and razao_social:
                db_supplier = db.query(models.Fornecedor).filter(models.Fornecedor.cnpj == cnpj).first()
                if not db_supplier:
                    db_supplier = models.Fornecedor(
                        cnpj=cnpj,
                        razao_social=razao_social,
                        endereco=endereco or None,
                        nome_representante=nome_rep or None,
                        cpf_representante=cpf_rep or None,
                        telefone=telefone or None,
                        email=email or None
                    )
                    db.add(db_supplier)
                    try:
                        db.commit()
                    except Exception:
                        db.rollback()
                        
    # 2. Extração dos Metadados Principais
    numero_ata = ""
    processo_adm = ""
    numero_pregao = ""
    data_assinatura = ""
    vigencia_meses = 12  # default
    
    # Número da Ata (ou Edital)
    if is_edital:
        edital_match = re.search(r"EDITAL\s+(?:DO\s+)?PREGÃO\s+(?:ELETRÔNICO)?\s*(?:n\.?[ºo°aª\.]+\s*)?([0-9\./\w]+)", first_pages_text, re.IGNORECASE)
        if edital_match:
            numero_ata = edital_match.group(1).strip()
        else:
            edital_match2 = re.search(r"Edital\s+PE\s*(?:n\.?[ºo°aª\.]+\s*)?([0-9\./\w]+)", first_pages_text, re.IGNORECASE)
            if edital_match2:
                numero_ata = edital_match2.group(1).strip()
    else:
        ata_match = re.search(r"(?:ATA DE REGISTRO DE PREÇOS|Ata de registro de preços)\s*(?:n[ºo°aª\.]+\s*)?([0-9\./\w]+)", first_pages_text, re.IGNORECASE)
        if ata_match:
            numero_ata = ata_match.group(1).strip()
        
    # Processo Administrativo
    proc_matches = re.findall(r"PROCESSO\s*(?:ADMINISTRATIVO)?\s*(?:n[ºo°aª\.]+\s*)?([A-Z0-9\-/\.]+)", first_pages_text, re.IGNORECASE)
    valid_procs = [p.strip() for p in proc_matches if len(p.strip()) > 3 and any(c.isdigit() for c in p) and not p.strip().lower().startswith("n")]
    if valid_procs:
        processo_adm = valid_procs[0]
    else:
        proc_match = re.search(r"Processo\s*(?:n[ºo°aª\.]+\s*)?([A-Z0-9\-/\.]+)", first_pages_text, re.IGNORECASE)
        if proc_match and len(proc_match.group(1).strip()) > 3:
            processo_adm = proc_match.group(1).strip()
        
    # Número do Pregão
    pregao_matches = re.findall(r"Pregão\s*(?:Eletrônico)?\s*(?:n[ºo°aª\.]+\s*)?([0-9\./\w]+)", first_pages_text, re.IGNORECASE)
    valid_pregaos = [p.strip() for p in pregao_matches if len(p.strip()) > 2 and any(c.isdigit() for c in p)]
    if valid_pregaos:
        numero_pregao = valid_pregaos[0]
        
    # Data de Assinatura
    assinado_match = re.search(r"Assinado\s+por:.*?\s+em\s+(\d{2}/\d{2}/\d{4})", full_text, re.IGNORECASE)
    if assinado_match:
        data_assinatura = parse_date(assinado_match.group(1))
    else:
        # Tentar data estilo "Cuiabá-MT, 27 de fevereiro de 2026"
        cuiaba_match = re.search(r"Cuiabá\s*[\-–—]\s*MT,?\s*(\d{1,2}\s+de\s+[a-zA-ZçÇãÃõÕ]+\s+de\s+\d{4})", full_text, re.IGNORECASE)
        if cuiaba_match:
            data_assinatura = parse_date(cuiaba_match.group(1))
            
    # Vigência
    vigencia_match = re.search(r"vigência\s+(?:desta\s+contratação|desta\s+Ata|deste\s+contrato|deste\s+instrumento|de)?\s*(?:será\s+de\s*)?(\d+)\s*\((?:[^)]+)\)\s*(meses|mes|ano|anos)", full_text, re.IGNORECASE)
    if vigencia_match:
        qty = int(vigencia_match.group(1))
        unit = vigencia_match.group(2).lower()
        if "ano" in unit:
            vigencia_meses = qty * 12
        else:
            vigencia_meses = qty
            
    # 3. Obter Fornecedores do Banco para cruzamento
    all_suppliers = db.query(models.Fornecedor).all()
    
    parsed_items = []
    groups_set = set()
    
    # 4. Extração dos Grupos e Itens (Diferenciando ATA vs EDITAL)
    if is_edital:
        # Lógica de Parsing para Edital
        anexo_index = full_text.upper().find("ANEXO I")
        if anexo_index != -1:
            anexo_text = full_text[anexo_index:]
            
            # Vamos splittar por GRUPO \d+
            group_segments = re.split(r"(?:GRUPO)\s+(\d+)\b", anexo_text, flags=re.IGNORECASE)
            if len(group_segments) > 1:
                for j in range(1, len(group_segments), 2):
                    g_num = group_segments[j]
                    g_text = group_segments[j+1]
                    
                    # Trunca no próximo ANEXO
                    next_anexo = re.search(r"ANEXO\s+[II|V|X]", g_text, re.IGNORECASE)
                    if next_anexo:
                        g_text = g_text[:next_anexo.start()]
                        
                    grupo_numero = f"G-{int(g_num):02d}"
                    groups_set.add(grupo_numero)
                    
                    # Linhas de itens dentro do grupo
                    item_rows = re.finditer(
                        r"(?:\n|^)\s*(\d+)\s+([\s\S]+?)\s+(POS|DI|UN|MENSAL)\s+([0-9\.,]+)\s+R\$\s*([0-9\.,]+)",
                        g_text,
                        re.IGNORECASE
                    )
                    
                    for row in item_rows:
                        num_item = f"{int(row.group(1)):02d}"
                        desc = re.sub(r"\s+", " ", row.group(2)).strip()
                        unidade = row.group(3).upper()
                        
                        qty_str = row.group(4).replace(".", "").replace(",", ".")
                        try:
                            qty = int(float(qty_str))
                        except ValueError:
                            qty = 1
                            
                        val_str = row.group(5).replace(".", "").replace(",", ".")
                        try:
                            val = float(val_str)
                        except ValueError:
                            val = 0.0
                            
                        if desc and val > 0:
                            parsed_items.append({
                                "numero_item": num_item,
                                "grupo_numero": grupo_numero,
                                "fornecedor_id": "",  # Editais não possuem fornecedores ainda
                                "descricao_especificacao": desc,
                                "unidade_medida": unidade,
                                "marca_modelo": "",
                                "valor_unitario": val,
                                "quantidade_manual": qty,
                                "participantes": []
                            })
    else:
        # Lógica de Parsing para ATA
        # Splitta por ITEM, mas com negative lookbehind para evitar casar "VALOR TOTAL DO ITEM"
        segments = re.split(r"(?<!VALOR TOTAL DO\s)(?<!VALOR TOTAL\s)\b(?:ITEM|LOTE)\s+(\d+)\b", full_text, flags=re.IGNORECASE)
        
        # O split retorna: [texto_antes, "01", texto_item_01, "02", texto_item_02, ...]
        if len(segments) > 1:
            for i in range(1, len(segments), 2):
                item_num = segments[i]
                item_text = segments[i+1]
                
                # Pula se o segmento de texto parecer ser apenas o texto de valor total
                if len(item_text.strip()) < 150 and "valor total" in item_text.lower():
                    continue
                    
                try:
                    num_int = int(item_num)
                    item_num_formatted = f"{num_int:02d}"
                except ValueError:
                    item_num_formatted = item_num
                    
                # Determinar grupo
                grupo_numero = "G-01"
                grupo_match = re.search(r"(?:GRUPO|LOTE)\s*(\d+)", item_text, re.IGNORECASE)
                if grupo_match:
                    grupo_numero = f"G-{int(grupo_match.group(1)):02d}"
                groups_set.add(grupo_numero)
                
                # Identificar fornecedor para este item no bloco de texto
                fornecedor_id = ""
                cleaned_item_text = clean_company_name(item_text)
                
                for supplier in all_suppliers:
                    cleaned_cnpj_sup = clean_cnpj(supplier.cnpj)
                    # 1. Cruzamento por CNPJ no texto bruto
                    if cleaned_cnpj_sup and (cleaned_cnpj_sup in clean_cnpj(item_text)):
                        fornecedor_id = str(supplier.id)
                        break
                
                # 2. Cruzamento por Razão Social (limpa)
                if not fornecedor_id:
                    for supplier in all_suppliers:
                        cleaned_sup_name = clean_company_name(supplier.razao_social)
                        cleaned_sup_name_alt = cleaned_sup_name.replace(" s a", "").strip()
                        if (cleaned_sup_name and cleaned_sup_name in cleaned_item_text) or (cleaned_sup_name_alt and cleaned_sup_name_alt in cleaned_item_text):
                            fornecedor_id = str(supplier.id)
                            break
                
                # 3. Fallback adicional por palavras chave da razão social
                if not fornecedor_id:
                    for supplier in all_suppliers:
                        name_words = supplier.razao_social.lower().split()
                        # Se as 2 primeiras palavras significativas da razão social estiverem no texto do item
                        sig_words = [w for w in name_words if len(w) > 3 and w not in ["frotas", "soluções", "serviços"]][:2]
                        if sig_words and all(w in item_text.lower() for w in sig_words):
                            fornecedor_id = str(supplier.id)
                            break
                
                # Extrair Unidade, Quantidade, Marca/Modelo e Preço
                pattern = r"(MENSAL|UN|POSTO|POS|DI|DIÁRIA)\s+([0-9\.,]+)\s+([\s\S]*?)\s+R\$\s*([0-9\.,]+)"
                match = re.search(pattern, item_text, re.IGNORECASE)
                
                unidade_medida = "UN"
                quantidade_manual = 1
                marca_modelo = ""
                valor_unitario = 0.0
                
                if match:
                    unidade_medida = match.group(1).upper()
                    
                    qty_str = match.group(2).replace(".", "").replace(",", ".")
                    try:
                        quantidade_manual = int(float(qty_str))
                    except ValueError:
                        quantidade_manual = 1
                        
                    # Marca/Modelo
                    if match.group(3):
                        marca_modelo = match.group(3).strip()
                        # Normalizar espaços e quebras de linha
                        marca_modelo = re.sub(r"\s+", " ", marca_modelo)
                        if len(marca_modelo) > 100:
                            marca_modelo = marca_modelo[:100] + "..."
                            
                    # Valor unitário
                    val_str = match.group(4).replace(".", "").replace(",", ".")
                    try:
                        valor_unitario = float(val_str)
                    except ValueError:
                        valor_unitario = 0.0
                else:
                    # Tentar fallback apenas para o valor unitário se não casar o padrão inteiro
                    val_fallback = re.search(r"R\$\s*([0-9\.,]+)", item_text)
                    if val_fallback:
                        val_str = val_fallback.group(1).replace(".", "").replace(",", ".")
                        try:
                            valor_unitario = float(val_str)
                        except ValueError:
                            pass
                
                # Tentar extrair a descrição do item
                desc_text = item_text
                if match:
                    idx_match = item_text.find(match.group(0))
                    if idx_match != -1:
                        desc_text = item_text[:idx_match]
                
                lines = desc_text.strip().split("\n")
                cleaned_lines = []
                HEADER_KEYWORDS = ["ITEM", "DESCRIÇÃO", "UND", "QDT", "MARCA", "MODELO", "VALOR", "UNITÁRIO", "QUANTIDADE", "ESPECIFICAÇÃO"]
                for line in lines:
                    stripped_line = line.strip()
                    if not stripped_line:
                        continue
                        
                    # 1. Skip table header (if contains >= 2 header keywords)
                    if sum(kw in stripped_line.upper() for kw in HEADER_KEYWORDS) >= 2:
                        continue
                        
                    # 2. Skip single-word header keywords (like "MODELO", "VALOR", "UNITÁRIO")
                    clean_kw_line = re.sub(r"[^\w\s]", "", stripped_line).strip().upper()
                    if clean_kw_line in HEADER_KEYWORDS or clean_kw_line in ["VALOR UNITÁRIO", "MARCA MODELO", "MARCA / MODELO"]:
                        continue
                        
                    # 3. Skip line if it's just the item number or a single digit
                    try:
                        line_int = int(stripped_line)
                        if line_int == int(item_num) or line_int < 100:
                            continue
                    except ValueError:
                        pass
                        
                    # 4. Skip line if it matches any supplier name or CNPJ in DB (checks in-memory for speed and reliability)
                    is_supplier_line = False
                    for supplier in all_suppliers:
                        cleaned_line = clean_company_name(stripped_line)
                        cleaned_sup = clean_company_name(supplier.razao_social)
                        cleaned_line_alt = cleaned_line.replace(" s a", "").strip()
                        cleaned_sup_alt = cleaned_sup.replace(" s a", "").strip()
                        
                        cleaned_line_base = cleaned_line.replace("eireli", "").replace("ltda", "").strip()
                        cleaned_sup_base = cleaned_sup.replace("eireli", "").replace("ltda", "").strip()
                        
                        if (cleaned_sup_base and cleaned_sup_base in cleaned_line_base) or (cleaned_sup_alt and cleaned_sup_alt in cleaned_line_alt) or (clean_cnpj(supplier.cnpj) in clean_cnpj(stripped_line)):
                            is_supplier_line = True
                            break
                            
                    if is_supplier_line:
                        continue
                        
                    cleaned_lines.append(line)
                
                descricao = " ".join(cleaned_lines).strip()
                descricao = re.sub(r"\s+", " ", descricao)
                if len(descricao) > 1000:
                    descricao = descricao[:1000] + "..."
                    
                # Só adiciona o item se tiver descrição e valor unitário maior que 0
                if descricao and valor_unitario > 0 and len(descricao) > 10:
                    parsed_items.append({
                        "numero_item": item_num_formatted,
                        "grupo_numero": grupo_numero,
                        "fornecedor_id": fornecedor_id,
                        "descricao_especificacao": descricao,
                        "unidade_medida": unidade_medida,
                        "marca_modelo": marca_modelo,
                        "valor_unitario": valor_unitario,
                        "quantidade_manual": quantidade_manual,
                        "participantes": []
                    })
                
    # Gerar a lista de grupos para a resposta
    parsed_groups = []
    for g_num in sorted(list(groups_set)):
        parsed_groups.append({
            "numero_grupo": g_num,
            "descricao": f"Grupo Lote {g_num}"
        })
        
    # Se não achou nenhum grupo/item, garantir pelo menos um padrão
    if not parsed_groups:
        parsed_groups = [{"numero_grupo": "G-01", "descricao": "Lote Único"}]
        
    return {
        "numero_ata": numero_ata,
        "processo_administrativo": processo_adm,
        "numero_pregao": numero_pregao,
        "data_assinatura": data_assinatura,
        "data_publicacao": data_assinatura,  # assume a mesma data por padrão
        "vigencia_meses": vigencia_meses,
        "grupos": parsed_groups,
        "items": parsed_items
    }
