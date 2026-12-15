import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime

import pandas as pd
import streamlit as st
from dotenv import load_dotenv
from groq import Groq

load_dotenv()

DB_PATH = os.getenv("SQLITE_DB_PATH", "vendas_memoria.db")
DEFAULT_MODEL = os.getenv("GROQ_MODEL", "openai/gpt-oss-120b")
DEFAULT_ADMIN_USER = os.getenv("ADMIN_USER", "gestao")
DEFAULT_ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "admin123")

SYSTEM_PROMPT = """Você é um analista de dados de vendas especializado em apoio à gestão interna.
Regras estritas:
1. Você APENAS analisa dados fornecidos, realiza levantamentos quantitativos/qualitativos e sugere ações práticas para a gestão.
2. Você NÃO executa ações externas, NÃO altera arquivos, NÃO envia mensagens e NÃO responde fora do escopo de análise de vendas e ações gerenciais.
3. Baseie-se estritamente no resumo estatístico e no histórico relevante fornecidos. Se algum dado não constar no CSV, informe claramente a limitação.
4. Mantenha comunicação direta, objetiva e polida. Estruture a resposta com:
   - Levantamento dos Dados
   - Pontos de Atenção / Oportunidades
   - Ações Sugeridas para a Gestão"""


def gerar_hash_senha(senha: str, salt: str | None = None) -> str:
    salt_hex = salt or secrets.token_hex(16)
    chave = hashlib.pbkdf2_hmac(
        "sha256",
        senha.encode("utf-8"),
        bytes.fromhex(salt_hex),
        100_000,
    )
    return f"{salt_hex}${chave.hex()}"


def verificar_senha(senha: str, hash_armazenado: str) -> bool:
    try:
        salt_hex, chave_hex = hash_armazenado.split("$", 1)
    except ValueError:
        return False
    novo_hash = gerar_hash_senha(senha, salt_hex).split("$", 1)[1]
    return hmac.compare_digest(novo_hash, chave_hex)


def init_db(db_path: str = DB_PATH) -> None:
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS usuarios (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario TEXT UNIQUE NOT NULL,
                nome_exibicao TEXT NOT NULL,
                senha_hash TEXT NOT NULL,
                criado_em TEXT NOT NULL
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS sessoes_analise (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                usuario_id INTEGER,
                nome_arquivo TEXT NOT NULL,
                resumo_json TEXT NOT NULL,
                criado_em TEXT NOT NULL,
                FOREIGN KEY (usuario_id) REFERENCES usuarios (id)
            )
            """
        )
        conn.execute(
            """
            CREATE TABLE IF NOT EXISTS memoria_conversas (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sessao_id INTEGER,
                papel TEXT NOT NULL,
                conteudo TEXT NOT NULL,
                criado_em TEXT NOT NULL,
                FOREIGN KEY (sessao_id) REFERENCES sessoes_analise (id)
            )
            """
        )

        # Garante compatibilidade caso o banco já exista sem a coluna usuario_id
        colunas_sessao = [
            row[1]
            for row in conn.execute("PRAGMA table_info(sessoes_analise)").fetchall()
        ]
        if "usuario_id" not in colunas_sessao:
            conn.execute("ALTER TABLE sessoes_analise ADD COLUMN usuario_id INTEGER")

        total_usuarios = conn.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0]
        if total_usuarios == 0:
            agora = datetime.now().isoformat(timespec="seconds")
            conn.execute(
                """
                INSERT INTO usuarios (usuario, nome_exibicao, senha_hash, criado_em)
                VALUES (?, ?, ?, ?)
                """,
                (
                    DEFAULT_ADMIN_USER.lower().strip(),
                    "Gestão Interna",
                    gerar_hash_senha(DEFAULT_ADMIN_PASSWORD),
                    agora,
                ),
            )
        conn.commit()


def autenticar_usuario(
    usuario: str, senha: str, db_path: str = DB_PATH
) -> dict | None:
    usuario_limpo = usuario.lower().strip()
    if not usuario_limpo or not senha:
        return None

    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            """
            SELECT id, usuario, nome_exibicao, senha_hash
            FROM usuarios
            WHERE usuario = ?
            """,
            (usuario_limpo,),
        ).fetchone()

    if row and verificar_senha(senha, row[3]):
        return {
            "id": int(row[0]),
            "usuario": row[1],
            "nome_exibicao": row[2],
        }
    return None


def criar_sessao(
    usuario_id: int, nome_arquivo: str, resumo_dict: dict, db_path: str = DB_PATH
) -> int:
    agora = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as conn:
        cursor = conn.execute(
            """
            INSERT INTO sessoes_analise (usuario_id, nome_arquivo, resumo_json, criado_em)
            VALUES (?, ?, ?, ?)
            """,
            (usuario_id, nome_arquivo, json.dumps(resumo_dict, ensure_ascii=False), agora),
        )
        conn.commit()
        return int(cursor.lastrowid)


def salvar_mensagem(
    sessao_id: int | None, papel: str, conteudo: str, db_path: str = DB_PATH
) -> None:
    agora = datetime.now().isoformat(timespec="seconds")
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            """
            INSERT INTO memoria_conversas (sessao_id, papel, conteudo, criado_em)
            VALUES (?, ?, ?, ?)
            """,
            (sessao_id, papel, conteudo, agora),
        )
        conn.commit()


def buscar_historico(
    sessao_id: int | None, limite: int = 8, db_path: str = DB_PATH
) -> list[dict]:
    with sqlite3.connect(db_path) as conn:
        if sessao_id is not None:
            rows = conn.execute(
                """
                SELECT papel, conteudo FROM memoria_conversas
                WHERE sessao_id = ?
                ORDER BY id DESC LIMIT ?
                """,
                (sessao_id, limite),
            ).fetchall()
        else:
            rows = conn.execute(
                """
                SELECT papel, conteudo FROM memoria_conversas
                ORDER BY id DESC LIMIT ?
                """,
                (limite,),
            ).fetchall()
    return [{"role": r[0], "content": r[1]} for r in reversed(rows)]


def resumir_csv_vendas(df: pd.DataFrame) -> dict:
    resumo: dict = {
        "total_linhas": int(len(df)),
        "total_colunas": int(len(df.columns)),
        "colunas": list(df.columns),
        "nulos_por_coluna": {k: int(v) for k, v in df.isna().sum().items() if v > 0},
        "metricas_numericas": {},
        "dimensoes_categoricas": {},
        "amostra_primeiras_linhas": df.head(5).fillna("").to_dict(orient="records"),
    }

    colunas_numericas = df.select_dtypes(include="number").columns.tolist()
    for col in colunas_numericas:
        serie = df[col].dropna()
        if not serie.empty:
            resumo["metricas_numericas"][col] = {
                "soma": round(float(serie.sum()), 2),
                "media": round(float(serie.mean()), 2),
                "mediana": round(float(serie.median()), 2),
                "minimo": round(float(serie.min()), 2),
                "maximo": round(float(serie.max()), 2),
            }

    colunas_categoricas = df.select_dtypes(
        include=["object", "string", "category"]
    ).columns.tolist()
    for col in colunas_categoricas[:6]:
        top_vals = df[col].fillna("Nao informado").value_counts().head(5)
        resumo["dimensoes_categoricas"][col] = {
            str(k): int(v) for k, v in top_vals.items()
        }

    return resumo


def consultar_groq(
    api_key: str,
    modelo: str,
    resumo_csv: dict,
    historico: list[dict],
    pergunta_usuario: str,
) -> str:
    cliente = Groq(api_key=api_key)

    contexto_dados = (
        "Resumo estruturado do CSV de vendas atual:\n"
        f"{json.dumps(resumo_csv, ensure_ascii=False, indent=2)}"
    )

    mensagens = [
        {"role": "system", "content": SYSTEM_PROMPT},
        {"role": "system", "content": contexto_dados},
    ]
    mensagens.extend(historico)
    mensagens.append({"role": "user", "content": pergunta_usuario})

    resposta = cliente.chat.completions.create(
        model=modelo,
        messages=mensagens,
        temperature=0.2,
        max_tokens=1400,
    )
    return resposta.choices[0].message.content or "Nao foi possivel gerar a analise."


def renderizar_pagina_login() -> None:
    col_esq, col_centro, col_dir = st.columns([1, 1.2, 1])
    with col_centro:
        st.title("Acesso Restrito | Gestão")
        st.caption("Autentique-se para acessar o Agente de Análise de Vendas.")

        with st.form("form_login", clear_on_submit=False):
            usuario = st.text_input("Usuário", placeholder="Ex.: gestao")
            senha = st.text_input("Senha", type="password", placeholder="••••••••")
            entrar = st.form_submit_button("Entrar", use_container_width=True)

        if entrar:
            dados_usuario = autenticar_usuario(usuario, senha)
            if dados_usuario:
                st.session_state["usuario_autenticado"] = dados_usuario
                st.rerun()
            else:
                st.error("Usuário ou senha inválidos.")

        st.info(
            f"Acesso inicial padrão para teste local — Usuário: `{DEFAULT_ADMIN_USER}` | Senha: `{DEFAULT_ADMIN_PASSWORD}`"
        )


def encerrar_sessao() -> None:
    for chave in [
        "usuario_autenticado",
        "assinatura_csv",
        "resumo_csv",
        "sessao_id",
        "analise_inicial_gerada",
    ]:
        st.session_state.pop(chave, None)
    st.rerun()


def main() -> None:
    st.set_page_config(
        page_title="Agente de Análise de Vendas | Groq",
        page_icon="📊",
        layout="wide",
    )
    init_db()

    usuario_atual = st.session_state.get("usuario_autenticado")
    if not usuario_atual:
        renderizar_pagina_login()
        return

    st.title("Agente de Análise de Vendas")
    st.caption(
        "Levantamento de dados de vendas e sugestão de ações para gestão interna (Groq + SQLite3)."
    )

    api_key = os.getenv("GROQ_API_KEY", "").strip()

    with st.sidebar:
        st.markdown(f"**Usuário:** {usuario_atual['nome_exibicao']}")
        if st.button("Sair", use_container_width=True):
            encerrar_sessao()

        st.divider()
        st.header("Configuração")
        if not api_key:
            api_key = st.text_input("GROQ_API_KEY", type="password").strip()
        modelo = st.selectbox(
            "Modelo Groq",
            options=[
                "openai/gpt-oss-120b",
                "openai/gpt-oss-120b",
            ],
            index=0 if DEFAULT_MODEL == "openai/gpt-oss-120b" else 1,
        )
        st.divider()
        st.markdown(
            "**Escopo do agente:** analisa o CSV carregado, apresenta o levantamento e sugere ações."
        )

    arquivo_csv = st.file_uploader("Insira o CSV de vendas", type=["csv"])

    if arquivo_csv is not None:
        try:
            df = pd.read_csv(arquivo_csv)
        except UnicodeDecodeError:
            arquivo_csv.seek(0)
            df = pd.read_csv(arquivo_csv, encoding="latin1")
        except Exception as exc:
            st.error(f"Erro ao ler o arquivo CSV: {exc}")
            return

        if df.empty:
            st.warning("O arquivo CSV está vazio.")
            return

        assinatura_atual = (
            f"{usuario_atual['id']}_{arquivo_csv.name}_{len(df)}_{len(df.columns)}"
        )
        if st.session_state.get("assinatura_csv") != assinatura_atual:
            resumo_csv = resumir_csv_vendas(df)
            sessao_id = criar_sessao(usuario_atual["id"], arquivo_csv.name, resumo_csv)
            st.session_state["assinatura_csv"] = assinatura_atual
            st.session_state["resumo_csv"] = resumo_csv
            st.session_state["sessao_id"] = sessao_id
            st.session_state["analise_inicial_gerada"] = False

        resumo_csv = st.session_state["resumo_csv"]
        sessao_id = st.session_state["sessao_id"]

        col1, col2, col3 = st.columns(3)
        col1.metric("Registros (linhas)", resumo_csv["total_linhas"])
        col2.metric("Colunas", resumo_csv["total_colunas"])
        col3.metric(
            "Colunas com nulos", len(resumo_csv.get("nulos_por_coluna", {}))
        )

        with st.expander("Prévia dos dados carregados", expanded=False):
            st.dataframe(df.head(20), use_container_width=True)

        if not api_key:
            st.info(
                "Informe a variável de ambiente ou chave `GROQ_API_KEY` na barra lateral para gerar a análise."
            )
            return

        if not st.session_state.get("analise_inicial_gerada"):
            prompt_inicial = (
                "Realize o levantamento inicial completo deste CSV de vendas e sugira ações objetivas para a gestão interna."
            )
            with st.spinner("Analisando dados de vendas..."):
                historico_previo = buscar_historico(sessao_id, limite=6)
                resposta_inicial = consultar_groq(
                    api_key=api_key,
                    modelo=modelo,
                    resumo_csv=resumo_csv,
                    historico=historico_previo,
                    pergunta_usuario=prompt_inicial,
                )
                salvar_mensagem(sessao_id, "user", prompt_inicial)
                salvar_mensagem(sessao_id, "assistant", resposta_inicial)
                st.session_state["analise_inicial_gerada"] = True

        st.subheader("Histórico da Análise")
        historico_exibicao = buscar_historico(sessao_id, limite=20)
        for msg in historico_exibicao:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

        pergunta = st.chat_input(
            "Faça uma pergunta sobre os dados ou peça sugestões de ação para a gestão..."
        )
        if pergunta:
            with st.chat_message("user"):
                st.markdown(pergunta)

            historico_contexto = buscar_historico(sessao_id, limite=8)
            with st.spinner("Processando levantamento..."):
                resposta = consultar_groq(
                    api_key=api_key,
                    modelo=modelo,
                    resumo_csv=resumo_csv,
                    historico=historico_contexto,
                    pergunta_usuario=pergunta,
                )

            salvar_mensagem(sessao_id, "user", pergunta)
            salvar_mensagem(sessao_id, "assistant", resposta)

            with st.chat_message("assistant"):
                st.markdown(resposta)
    else:
        st.info("Envie um arquivo `.csv` de vendas para iniciar o levantamento.")


if __name__ == "__main__":
    main()