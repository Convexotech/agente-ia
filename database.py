import sqlite3
from datetime import datetime
from typing import List, Dict

DB_NAME = "memoria_agente_vendas.db"

def init_db() -> None:
    """Inicializa o banco de dados SQLite3 e cria as tabelas de memória."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS sessoes_analise (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome_arquivo TEXT NOT NULL,
            resumo_estatistico TEXT NOT NULL,
            data_criacao TEXT NOT NULL
        )
    """)
    
    cursor.execute("""
        CREATE TABLE IF NOT EXISTS mensagens_memoria (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sessao_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            timestamp TEXT NOT NULL,
            FOREIGN KEY (sessao_id) REFERENCES sessoes_analise (id)
        )
    """)
    
    conn.commit()
    conn.close()

def criar_sessao(nome_arquivo: str, resumo_estatistico: str) -> int:
    """Registra um novo upload de CSV e retorna o ID da sessão."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    cursor.execute(
        "INSERT INTO sessoes_analise (nome_arquivo, resumo_estatistico, data_criacao) VALUES (?, ?, ?)",
        (nome_arquivo, resumo_estatistico, agora)
    )
    sessao_id = cursor.lastrowid
    conn.commit()
    conn.close()
    return sessao_id

def salvar_mensagem(sessao_id: int, role: str, content: str) -> None:
    """Salva uma interação (user ou assistant) na memória persistente."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    agora = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    
    cursor.execute(
        "INSERT INTO mensagens_memoria (sessao_id, role, content, timestamp) VALUES (?, ?, ?, ?)",
        (sessao_id, role, content, agora)
    )
    conn.commit()
    conn.close()

def carregar_mensagens(sessao_id: int) -> List[Dict[str, str]]:
    """Recupera o histórico de mensagens de uma sessão específica."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    cursor.execute(
        "SELECT role, content FROM mensagens_memoria WHERE sessao_id = ? ORDER BY id ASC",
        (sessao_id,)
    )
    rows = cursor.fetchall()
    conn.close()
    
    return [{"role": row[0], "content": row[1]} for row in rows]

def listar_sessoes() -> List[tuple]:
    """Lista todas as análises salvas para consulta posterior da gestão."""
    conn = sqlite3.connect(DB_NAME)
    cursor = conn.cursor()
    
    cursor.execute(
        "SELECT id, nome_arquivo, data_criacao, resumo_estatistico FROM sessoes_analise ORDER BY id DESC"
    )
    rows = cursor.fetchall()
    conn.close()
    return rows