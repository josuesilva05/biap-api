-- ============================================================================
-- BIAP — Migration 003: Status da ATA + Log de Auditoria
-- ============================================================================

-- 1. Adicionar coluna status na tabela ata (ATIVA por padrão)
ALTER TABLE "public".ata
    ADD COLUMN IF NOT EXISTS status VARCHAR(20) NOT NULL DEFAULT 'ATIVA'
        CHECK (status IN ('ATIVA', 'INATIVA', 'CANCELADA'));

-- 2. Criar tabela de log de auditoria das ATAs
CREATE TABLE IF NOT EXISTS "public".ata_audit_log (
    id              UUID DEFAULT gen_random_uuid() NOT NULL,
    ata_id          UUID NOT NULL,
    usuario_id      UUID,
    acao            VARCHAR(50) NOT NULL,   -- ex: EDICAO_METADADOS, INATIVACAO, CANCELAMENTO, REATIVACAO
    campo_alterado  VARCHAR(100),           -- campo que foi editado (nullable p/ ações de status)
    valor_anterior  TEXT,
    valor_novo      TEXT,
    justificativa   TEXT,
    criado_em       TIMESTAMP WITH TIME ZONE DEFAULT NOW() NOT NULL,

    CONSTRAINT ata_audit_log_pkey PRIMARY KEY (id),
    CONSTRAINT ata_audit_log_ata_id_fkey FOREIGN KEY (ata_id)
        REFERENCES "public".ata (id) ON DELETE CASCADE,
    CONSTRAINT ata_audit_log_usuario_id_fkey FOREIGN KEY (usuario_id)
        REFERENCES "public".usuario (id) ON DELETE SET NULL
);

-- Índices para busca eficiente por ATA e por data
CREATE INDEX IF NOT EXISTS idx_ata_audit_log_ata_id ON "public".ata_audit_log USING BTREE (ata_id);
CREATE INDEX IF NOT EXISTS idx_ata_audit_log_criado_em ON "public".ata_audit_log USING BTREE (criado_em DESC);

-- 3. Registrar migration como aplicada
INSERT INTO applied_migrations (filename) VALUES ('06-migration-003.sql') ON CONFLICT DO NOTHING;
