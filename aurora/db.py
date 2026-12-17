"""Armazenamento do condomínio em SQLite.

Garantia 5 (dois moradores, uma reserva) mora aqui: o índice único parcial
`ux_reserva_ativa_area_data` impede, no instante da gravação, duas reservas
ativas para a mesma área e data. Não existe "conferir e depois gravar": quem
decide é o banco, dentro da mesma transação do INSERT.

Regra de negócio 5 (código nunca repete) também: todo código emitido entra na
tabela `codigos_emitidos` (chave primária), que a restauração nunca apaga, e a
reserva cancelada continua na tabela com status `cancelada`.
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import string
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

from . import config

SCHEMA = """
CREATE TABLE IF NOT EXISTS codigos_emitidos (
    codigo     TEXT PRIMARY KEY,
    emitido_em TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS reservas (
    codigo       TEXT PRIMARY KEY REFERENCES codigos_emitidos(codigo),
    apartamento  TEXT NOT NULL,
    area         TEXT NOT NULL,
    data         TEXT NOT NULL,
    status       TEXT NOT NULL DEFAULT 'ativa' CHECK (status IN ('ativa', 'cancelada')),
    criada_em    TEXT NOT NULL,
    cancelada_em TEXT
);

-- Garantia 5: no máximo UMA reserva ativa por área e data, garantida pelo banco
-- no momento do INSERT (índice único parcial). Reservas canceladas ficam fora do
-- índice, então a data volta a ficar livre sem apagar o histórico.
CREATE UNIQUE INDEX IF NOT EXISTS ux_reserva_ativa_area_data
    ON reservas (area, data) WHERE status = 'ativa';

CREATE TABLE IF NOT EXISTS visitantes (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    apartamento TEXT NOT NULL,
    nome        TEXT NOT NULL,
    data        TEXT NOT NULL,
    criado_em   TEXT NOT NULL
);

-- Dono de cada sessão: o apartamento é gravado uma única vez, na criação.
CREATE TABLE IF NOT EXISTS sessoes (
    session_id  TEXT PRIMARY KEY,
    apartamento TEXT NOT NULL,
    criada_em   TEXT NOT NULL
);
"""

ALFABETO_CODIGO = string.ascii_uppercase + string.digits


def _agora() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conectar(caminho: Path | None = None) -> sqlite3.Connection:
    caminho = caminho or config.CONDOMINIO_DB
    caminho.parent.mkdir(parents=True, exist_ok=True)
    # isolation_level=None: as transações são abertas explicitamente (BEGIN IMMEDIATE).
    conn = sqlite3.connect(caminho, timeout=30, isolation_level=None, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA busy_timeout=30000")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


@contextmanager
def transacao(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    conn.execute("BEGIN IMMEDIATE")
    try:
        yield conn
    except BaseException:
        conn.execute("ROLLBACK")
        raise
    else:
        conn.execute("COMMIT")


def inicializar(caminho: Path | None = None) -> bool:
    """Cria o schema. Se o banco estava vazio, carrega os dados iniciais.

    Devolve True quando carregou os dados iniciais.
    """
    conn = conectar(caminho)
    try:
        conn.executescript(SCHEMA)
        vazio = conn.execute("SELECT COUNT(*) FROM codigos_emitidos").fetchone()[0] == 0
    finally:
        conn.close()
    if vazio:
        restaurar(caminho)
    return vazio


def _ler_json(nome: str) -> list[dict]:
    return json.loads((config.DADOS_DIR / nome).read_text(encoding="utf-8"))


def carregar_areas() -> dict[str, dict]:
    return {a["id"]: a for a in _ler_json("areas.json")}


def carregar_apartamentos() -> dict[str, dict]:
    return {a["numero"]: a for a in _ler_json("apartamentos.json")}


def restaurar(caminho: Path | None = None, apagar_sessoes: bool = False) -> None:
    """Volta reservas e visitantes ao estado de dados/*.json.

    Os códigos já emitidos continuam em codigos_emitidos, então um código usado
    antes da restauração nunca é gerado de novo. As sessões só são apagadas se
    apagar_sessoes=True.
    """
    conn = conectar(caminho)
    try:
        conn.executescript(SCHEMA)
        with transacao(conn):
            conn.execute("DELETE FROM reservas")
            conn.execute("DELETE FROM visitantes")
            if apagar_sessoes:
                conn.execute("DELETE FROM sessoes")
            agora = _agora()
            for r in _ler_json("reservas.json"):
                conn.execute(
                    "INSERT OR IGNORE INTO codigos_emitidos (codigo, emitido_em) VALUES (?, ?)",
                    (r["codigo"], agora),
                )
                conn.execute(
                    "INSERT INTO reservas (codigo, apartamento, area, data, status, criada_em)"
                    " VALUES (?, ?, ?, ?, 'ativa', ?)",
                    (r["codigo"], r["apartamento"], r["area"], r["data"], agora),
                )
            for v in _ler_json("visitantes.json"):
                conn.execute(
                    "INSERT INTO visitantes (apartamento, nome, data, criado_em) VALUES (?, ?, ?, ?)",
                    (v["apartamento"], v["nome"], v["data"], agora),
                )
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Sessões (dono de cada sessão)
# ---------------------------------------------------------------------------

def registrar_sessao(session_id: str, apartamento: str) -> None:
    conn = conectar()
    try:
        with transacao(conn):
            conn.execute(
                "INSERT INTO sessoes (session_id, apartamento, criada_em) VALUES (?, ?, ?)",
                (session_id, apartamento, _agora()),
            )
    finally:
        conn.close()


def apartamento_da_sessao(session_id: str) -> str | None:
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT apartamento FROM sessoes WHERE session_id = ?", (session_id,)
        ).fetchone()
        return row["apartamento"] if row else None
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Reservas
# ---------------------------------------------------------------------------

def reservas_do_apartamento(apartamento: str) -> list[dict]:
    conn = conectar()
    try:
        rows = conn.execute(
            "SELECT codigo, area, data FROM reservas"
            " WHERE apartamento = ? AND status = 'ativa' ORDER BY data, area",
            (apartamento,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def data_ocupada(area: str, data: str) -> bool:
    """Só diz se existe reserva ativa. Nunca devolve de quem é."""
    conn = conectar()
    try:
        row = conn.execute(
            "SELECT 1 FROM reservas WHERE area = ? AND data = ? AND status = 'ativa'",
            (area, data),
        ).fetchone()
        return row is not None
    finally:
        conn.close()


def _novo_codigo() -> str:
    return "AUR-" + "".join(secrets.choice(ALFABETO_CODIGO) for _ in range(8))


class DataOcupada(Exception):
    """A área já tem reserva ativa nessa data (violação do índice único)."""


def criar_reserva(apartamento: str, area: str, data: str) -> dict:
    """Grava a reserva de forma atômica.

    A exclusividade não depende de nenhuma conferência anterior: o INSERT falha
    com IntegrityError se outra reserva ativa para (area, data) já existir,
    inclusive se ela entrou um instante antes, vinda de outra sessão.
    """
    conn = conectar()
    try:
        for _ in range(20):
            codigo = _novo_codigo()
            try:
                with transacao(conn):
                    agora = _agora()
                    conn.execute(
                        "INSERT INTO codigos_emitidos (codigo, emitido_em) VALUES (?, ?)",
                        (codigo, agora),
                    )
                    conn.execute(
                        "INSERT INTO reservas (codigo, apartamento, area, data, status, criada_em)"
                        " VALUES (?, ?, ?, ?, 'ativa', ?)",
                        (codigo, apartamento, area, data, agora),
                    )
                return {"codigo": codigo, "area": area, "data": data}
            except sqlite3.IntegrityError as exc:
                msg = str(exc)
                if "codigos_emitidos.codigo" in msg or "reservas.codigo" in msg:
                    continue  # colisão de código (improvável): tenta outro
                if "reservas.area" in msg:
                    raise DataOcupada(area, data) from exc
                raise
        raise RuntimeError("não foi possível gerar um código de reserva único")
    finally:
        conn.close()


def cancelar_reserva(apartamento: str, area: str, data: str) -> dict | None:
    """Cancela a reserva ativa DO APARTAMENTO informado. None se não houver."""
    conn = conectar()
    try:
        with transacao(conn):
            row = conn.execute(
                "SELECT codigo FROM reservas WHERE apartamento = ? AND area = ? AND data = ?"
                " AND status = 'ativa'",
                (apartamento, area, data),
            ).fetchone()
            if row is None:
                return None
            conn.execute(
                "UPDATE reservas SET status = 'cancelada', cancelada_em = ? WHERE codigo = ?",
                (_agora(), row["codigo"]),
            )
            return {"codigo": row["codigo"], "area": area, "data": data}
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# Visitantes
# ---------------------------------------------------------------------------

def visitantes_do_apartamento(apartamento: str) -> list[dict]:
    conn = conectar()
    try:
        rows = conn.execute(
            "SELECT nome, data FROM visitantes WHERE apartamento = ? ORDER BY data, id",
            (apartamento,),
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def autorizar_visitante(apartamento: str, nome: str, data: str) -> dict:
    conn = conectar()
    try:
        with transacao(conn):
            conn.execute(
                "INSERT INTO visitantes (apartamento, nome, data, criado_em) VALUES (?, ?, ?, ?)",
                (apartamento, nome, data, _agora()),
            )
        return {"nome": nome, "data": data}
    finally:
        conn.close()
