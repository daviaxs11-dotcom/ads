#!/usr/bin/env python3
"""
Diagnóstico de publicações do Fashion Ads Manager.
Execute na pasta raiz do projeto:
    source venv/bin/activate   # ou source .venv/bin/activate
    python diagnosticar_publicacoes.py
Não publica, não altera status e não exibe tokens/senhas.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from datetime import datetime, timedelta

BASE = Path(__file__).resolve().parent
DB = BASE / "data" / "fashion_ads.db"
LIMIT = 40

def line():
    print("-" * 105)

def main():
    print("\nDIAGNÓSTICO DE PUBLICAÇÕES — FASHION ADS MANAGER")
    print(f"Projeto: {BASE}")
    print(f"Banco:   {DB}")
    line()

    if not DB.exists():
        print("ERRO: banco de dados não encontrado.")
        print("Confirme se este arquivo está na pasta principal do projeto.")
        return

    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True, timeout=10)
    con.row_factory = sqlite3.Row
    try:
        tables = {r["name"] for r in con.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        )}
        if "publications" not in tables:
            print("ERRO: tabela 'publications' não existe neste banco.")
            return

        cols = {r["name"] for r in con.execute("PRAGMA table_info(publications)")}
        required = {"id", "product_id", "channel", "status", "created_at"}
        missing = required - cols
        if missing:
            print("ERRO: estrutura inesperada; faltam colunas:", ", ".join(sorted(missing)))
            return

        select = [
            "p.id", "p.product_id", "p.channel", "p.status", "p.created_at",
            "p.scheduled_at" if "scheduled_at" in cols else "NULL AS scheduled_at",
            "p.published_at" if "published_at" in cols else "NULL AS published_at",
            "p.external_id" if "external_id" in cols else "NULL AS external_id",
            "p.error" if "error" in cols else "NULL AS error",
            "p.claimed_at" if "claimed_at" in cols else "NULL AS claimed_at",
            "p.approval_sent_at" if "approval_sent_at" in cols else "NULL AS approval_sent_at",
            "pr.title AS product_title" if "products" in tables else "NULL AS product_title",
        ]
        join = " LEFT JOIN products pr ON pr.id=p.product_id" if "products" in tables else ""
        rows = con.execute(
            f"SELECT {', '.join(select)} FROM publications p{join} "
            "ORDER BY p.id DESC LIMIT ?", (LIMIT,)
        ).fetchall()

        print(f"Últimas {len(rows)} publicações encontradas.")
        counts = con.execute(
            "SELECT status, COUNT(*) total FROM publications GROUP BY status ORDER BY total DESC"
        ).fetchall()
        print("\nRESUMO POR STATUS")
        for r in counts:
            print(f"  {str(r['status'] or 'Sem status'):<25} {r['total']}")

        dest_table = "destination_publications" in tables
        if dest_table:
            print("\nTabela de destinos: encontrada.")
        else:
            print("\nATENÇÃO: tabela destination_publications ainda não existe.")
            print("O detalhamento por conta/destino não foi gravado neste banco.")

        now = datetime.now()
        print("\nÚLTIMAS PUBLICAÇÕES E POSSÍVEIS CAUSAS")
        line()
        for r in reversed(rows):
            title = (r["product_title"] or f"Produto #{r['product_id'] or '?'}").replace("\n", " ")
            error = (r["error"] or "").strip()
            status = (r["status"] or "Sem status").strip()
            findings = []

            if status == "Aguardando aprovação":
                findings.append("AGUARDANDO APROVAÇÃO; o envio ainda não foi liberado.")
            elif status == "Rascunho":
                findings.append("RASCUNHO; não entrou no fluxo de publicação.")
            elif status == "Agendado":
                try:
                    dt = datetime.fromisoformat(r["scheduled_at"]) if r["scheduled_at"] else None
                    if dt and dt > now:
                        findings.append(f"AGENDAMENTO FUTURO até {dt:%d/%m/%Y %H:%M}.")
                    else:
                        findings.append("AGENDADO, mas horário já venceu; verificar worker/agendador.")
                except ValueError:
                    findings.append("Data de agendamento inválida; conferir scheduled_at.")
            elif status == "Aprovado":
                findings.append("APROVADO, mas ainda não consta como publicado.")
            elif status == "Publicando":
                try:
                    claimed = datetime.fromisoformat(r["claimed_at"]) if r["claimed_at"] else None
                    if not claimed or claimed < now - timedelta(minutes=15):
                        findings.append("ENVIO PRESO ou worker interrompido (reserva antiga).")
                    else:
                        findings.append("ENVIO em andamento.")
                except ValueError:
                    findings.append("Reserva de envio com data inválida.")
            elif status == "Falha":
                findings.append("FALHA registrada; analisar mensagem de erro.")
            elif status == "Publicado":
                if not r["external_id"]:
                    findings.append("STATUS publicado sem ID externo; conferir confirmação na plataforma.")
                else:
                    findings.append("Publicado com identificador externo registrado.")

            if error:
                findings.append("ERRO: " + error[:500])

            print(f"#{r['id']} | {status} | {r['channel']} | {r['created_at']}")
            print(f"  Produto: {title[:90]}")
            if r["scheduled_at"]:
                print(f"  Agendado: {r['scheduled_at']}")
            if r["published_at"]:
                print(f"  Publicado: {r['published_at']}")
            if r["external_id"]:
                print(f"  ID externo: {r['external_id']}")
            for item in findings:
                print("  >> " + item)

            if dest_table and r["channel"] in ("Facebook", "Página do Facebook", "Instagram", "YouTube"):
                dests = con.execute(
                    "SELECT kind, slot, account_id, status, external_id, error, attempts, updated_at "
                    "FROM destination_publications WHERE publication_id=? ORDER BY kind, slot",
                    (r["id"],)
                ).fetchall()
                if dests:
                    for d in dests:
                        print(f"  Destino {d['kind']} {d['slot']} | {d['status']} | "
                              f"tentativas={d['attempts']} | conta={d['account_id'] or '-'}")
                        if d["external_id"]:
                            print(f"    ID plataforma: {d['external_id']}")
                        if d["error"]:
                            print(f"    Motivo: {d['error'][:400]}")
                elif status in ("Aprovado", "Publicando", "Falha"):
                    print("  >> Sem registro de tentativa por destino.")

            print()

        line()
        print("VERIFICAÇÕES IMPORTANTES")
        print("1. Aguardando aprovação/Rascunho: aprove a publicação antes de esperar o envio.")
        print("2. Aprovado ou Agendado vencido: confirme se run_scheduler.py/worker está ativo.")
        print("3. Falha: a mensagem acima costuma indicar token, permissão, mídia ou validação.")
        print("4. Pausado em destination_publications: pode ser limite temporário da Meta.")
        print("5. Fluxos de Grupos/Marketplace podem ser assistidos; não confunda com publicação via API.")
        print("\nNenhuma publicação foi enviada, alterada, aprovada ou excluída por este diagnóstico.")

    finally:
        con.close()

if __name__ == "__main__":
    main()
