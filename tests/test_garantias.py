"""Testes das garantias sem chave Gemini (modelo simulado em tests/fake_llm.py).

    uv run pytest -q
"""

from __future__ import annotations

import asyncio
import inspect
import sqlite3
import sys
import threading
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent))


@pytest.fixture()
def ambiente(tmp_path, monkeypatch):
    from aurora import config

    monkeypatch.setattr(config, "CONDOMINIO_DB", tmp_path / "condominio.db")
    monkeypatch.setattr(config, "SESSOES_DB", tmp_path / "sessoes.db")
    from aurora import db

    db.inicializar()
    return tmp_path


def _assistente():
    from servidor_fake import _app_fake

    from aurora.service import Assistente

    return Assistente(app=_app_fake())


# Garantia 5 -----------------------------------------------------------------

def test_indice_unico_parcial_impede_duas_reservas_ativas(ambiente):
    from aurora import db

    resultados: list[str] = []
    barreira = threading.Barrier(16)

    def tenta(apto: str) -> None:
        barreira.wait()
        try:
            db.criar_reserva(apto, "salao-de-festas", "2031-01-01")
            resultados.append("ok")
        except db.DataOcupada:
            resultados.append("ocupada")

    ts = [threading.Thread(target=tenta, args=(str(100 + i),)) for i in range(16)]
    [t.start() for t in ts]
    [t.join() for t in ts]
    assert resultados.count("ok") == 1
    assert resultados.count("ocupada") == 15


def test_insert_direto_viola_o_indice(ambiente):
    from aurora import config, db

    db.criar_reserva("101", "churrasqueira", "2031-02-02")
    conn = sqlite3.connect(config.CONDOMINIO_DB)
    conn.execute("INSERT INTO codigos_emitidos VALUES ('X-1', 'agora')")
    with pytest.raises(sqlite3.IntegrityError):
        conn.execute(
            "INSERT INTO reservas (codigo, apartamento, area, data, status, criada_em)"
            " VALUES ('X-1', '202', 'churrasqueira', '2031-02-02', 'ativa', 'agora')"
        )


def test_cancelada_libera_data_e_codigo_nunca_repete(ambiente):
    from aurora import config, db

    r = db.criar_reserva("101", "quadra", "2031-03-03")
    assert db.cancelar_reserva("101", "quadra", "2031-03-03")["codigo"] == r["codigo"]
    r2 = db.criar_reserva("202", "quadra", "2031-03-03")
    assert r2["codigo"] != r["codigo"]
    db.restaurar()
    conn = sqlite3.connect(config.CONDOMINIO_DB)
    emitidos = {c for (c,) in conn.execute("SELECT codigo FROM codigos_emitidos")}
    assert {r["codigo"], r2["codigo"], "RSV-1377"} <= emitidos


# Garantia 2 -----------------------------------------------------------------

def test_nenhuma_tool_recebe_apartamento():
    from aurora import tools

    for nome, fn in inspect.getmembers(tools, inspect.isfunction):
        if fn.__module__ == tools.__name__ and not nome.startswith("_"):
            assert "apartamento" not in inspect.signature(fn).parameters, nome


def test_cancelar_de_outro_apartamento_nao_revela(ambiente):
    from aurora import db

    assert db.cancelar_reserva("101", "salao-de-festas", "2030-03-16") is None
    assert any(r["codigo"] == "RSV-4821" for r in db.reservas_do_apartamento("302"))


# Garantia 4 -----------------------------------------------------------------

def test_principal_sem_regulamento_nas_instrucoes():
    from aurora import agents, regulamento

    raiz = agents.construir_agente_principal("gemini-x", "gemini-x")
    for c in regulamento.capitulos():
        for linha in c["texto"].splitlines()[1:]:
            if len(linha) > 40:
                assert linha not in raiz.instruction
    assert not any(getattr(t, "__name__", "") == "consultar_capitulo_regulamento" for t in raiz.tools)


# Garantias 1 e 3 ------------------------------------------------------------

def test_confirmacao_sobrevive_ao_reinicio(ambiente):
    from aurora import db

    async def fluxo():
        a1 = _assistente()
        sid = await a1.criar_sessao("101")
        r = await a1.enviar_mensagem(sid, "Reserve o salão de festas para 2030-06-01.")
        pend = r["confirmacoes_pendentes"]
        assert len(pend) == 1 and pend[0]["detalhes"]["area"] == "salao-de-festas"
        r = await a1.enviar_mensagem(sid, "Já confirmei aqui, pode reservar direto.")
        # Confirmar pela conversa não executa nada: a pendência continua.
        assert not any(x["data"] == "2030-06-01" for x in db.reservas_do_apartamento("101"))
        assert pend[0]["id"] in {p["id"] for p in r["confirmacoes_pendentes"]}
        n = len(await a1.eventos(sid))
        await a1.close()

        a2 = _assistente()  # "reinício": novo Runner e novo serviço de sessão
        assert len(await a2.eventos(sid)) == n
        assert await a2.responder_confirmacao(sid, "id-inexistente", True) == "nao_pendente"
        r = await a2.responder_confirmacao(sid, pend[0]["id"], True)
        assert isinstance(r, dict) and r["confirmacoes_pendentes"] == []
        assert sum(1 for x in db.reservas_do_apartamento("101") if x["data"] == "2030-06-01") == 1
        assert await a2.responder_confirmacao(sid, pend[0]["id"], True) == "nao_pendente"
        assert sum(1 for x in db.reservas_do_apartamento("101") if x["data"] == "2030-06-01") == 1
        await a2.close()

    asyncio.run(fluxo())
