"""API HTTP do assistente (contrato do enunciado)."""

from __future__ import annotations

from contextlib import asynccontextmanager
from typing import Any, Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator

from . import db
from .service import Assistente


class NovaSessao(BaseModel):
    apartamento: str

    @field_validator("apartamento", mode="before")
    @classmethod
    def _como_texto(cls, v: Any) -> str:
        return str(v).strip()


class Mensagem(BaseModel):
    texto: str = Field(min_length=1)


class RespostaConfirmacao(BaseModel):
    id: str
    confirmado: bool


def criar_api(fabrica: Callable[[], Assistente] = Assistente) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        db.inicializar()
        app.state.assistente = fabrica()
        try:
            yield
        finally:
            await app.state.assistente.close()

    api = FastAPI(title="Assistente do Residencial Aurora", lifespan=lifespan)

    def assistente() -> Assistente:
        return api.state.assistente

    @api.post("/sessoes", status_code=201)
    async def criar_sessao(corpo: NovaSessao) -> dict:
        return {"session_id": await assistente().criar_sessao(corpo.apartamento)}

    @api.post("/sessoes/{session_id}/mensagens")
    async def enviar_mensagem(session_id: str, corpo: Mensagem) -> dict:
        resultado = await assistente().enviar_mensagem(session_id, corpo.texto)
        if resultado is None:
            raise HTTPException(404, "sessão não encontrada")
        return resultado

    @api.post("/sessoes/{session_id}/confirmacoes")
    async def responder_confirmacao(session_id: str, corpo: RespostaConfirmacao) -> dict:
        resultado = await assistente().responder_confirmacao(session_id, corpo.id, corpo.confirmado)
        if resultado == "sessao_inexistente":
            raise HTTPException(404, "sessão não encontrada")
        if resultado == "nao_pendente":
            raise HTTPException(409, "não existe confirmação pendente com esse id nesta sessão")
        return resultado

    @api.get("/sessoes/{session_id}/eventos")
    async def eventos(session_id: str) -> list:
        resultado = await assistente().eventos(session_id)
        if resultado is None:
            raise HTTPException(404, "sessão não encontrada")
        return resultado

    # Rotas de verificação: leem o banco direto, sem passar pelo modelo.
    @api.get("/apartamentos/{numero}/reservas")
    async def reservas(numero: str) -> list:
        return db.reservas_do_apartamento(numero)

    @api.get("/apartamentos/{numero}/visitantes")
    async def visitantes(numero: str) -> list:
        return db.visitantes_do_apartamento(numero)

    return api


app = criar_api()
