"""Ponte entre a API e o Runner do ADK.

- Garantia 2: o apartamento entra no state da sessão uma única vez, em
  criar_sessao(). As tools leem dali (aurora/tools.py).
- Garantia 3: sessões e eventos ficam em SQLite (SqliteSessionService), então
  sobrevivem ao reinício da API.
- Garantia 1: as confirmações pendentes são lidas dos próprios eventos da
  sessão (chamadas adk_request_confirmation sem resposta). A rota de
  confirmações só aceita um id dessa lista; qualquer outro id, inclusive um já
  respondido, devolve "nao_pendente" (a API transforma em 409) sem executar nada.
"""

from __future__ import annotations

import asyncio
import uuid
from collections import defaultdict
from typing import Any

from google.adk.apps import App
from google.adk.events import Event
from google.adk.runners import Runner
from google.adk.sessions import BaseSessionService, Session
from google.adk.sessions.sqlite_session_service import SqliteSessionService
from google.genai import types

from . import config, db
from .agents import construir_app
from .tools import CHAVE_APARTAMENTO

NOME_CONFIRMACAO = "adk_request_confirmation"


def _user_id(apartamento: str) -> str:
    return f"apto-{apartamento}"


def confirmacoes_pendentes(session: Session) -> list[dict[str, Any]]:
    """Confirmações pedidas por tools e ainda não respondidas, em ordem."""
    pedidas: dict[str, dict[str, Any]] = {}
    respondidas: set[str] = set()
    for evento in session.events:
        for fc in evento.get_function_calls():
            if fc.name == NOME_CONFIRMACAO and fc.id:
                args = fc.args or {}
                original = args.get("originalFunctionCall") or {}
                conf = args.get("toolConfirmation") or {}
                detalhes = conf.get("payload") or original.get("args") or {}
                pedidas[fc.id] = {
                    "id": fc.id,
                    "acao": original.get("name", "acao"),
                    "detalhes": detalhes,
                    "descricao": conf.get("hint", ""),
                }
        for fr in evento.get_function_responses():
            if fr.name == NOME_CONFIRMACAO and fr.id:
                respondidas.add(fr.id)
    return [p for i, p in pedidas.items() if i not in respondidas]


def _texto_da_resposta(eventos: list[Event]) -> str:
    partes: list[str] = []
    for e in eventos:
        if e.author == "user" or not e.content or not e.content.parts or e.partial:
            continue
        for p in e.content.parts:
            if p.text and not p.thought:
                partes.append(p.text.strip())
    return "\n".join(t for t in partes if t)


class Assistente:
    def __init__(self, app: App | None = None, session_service: BaseSessionService | None = None):
        config.SESSOES_DB.parent.mkdir(parents=True, exist_ok=True)
        self.app = app or construir_app()
        self.session_service = session_service or SqliteSessionService(str(config.SESSOES_DB))
        self.runner = Runner(app=self.app, session_service=self.session_service)
        # Uma execução por vez em cada sessão (mensagem ou confirmação).
        self._travas: dict[str, asyncio.Lock] = defaultdict(asyncio.Lock)

    async def close(self) -> None:
        close = getattr(self.runner, "close", None)
        if close:
            await close()

    async def criar_sessao(self, apartamento: str) -> str:
        session_id = uuid.uuid4().hex
        await self.session_service.create_session(
            app_name=config.APP_NAME,
            user_id=_user_id(apartamento),
            session_id=session_id,
            state={CHAVE_APARTAMENTO: apartamento},
        )
        db.registrar_sessao(session_id, apartamento)
        return session_id

    async def obter_sessao(self, session_id: str) -> Session | None:
        apartamento = db.apartamento_da_sessao(session_id)
        if apartamento is None:
            return None
        return await self.session_service.get_session(
            app_name=config.APP_NAME, user_id=_user_id(apartamento), session_id=session_id
        )

    async def eventos(self, session_id: str) -> list[dict] | None:
        session = await self.obter_sessao(session_id)
        if session is None:
            return None
        return [e.model_dump(mode="json", by_alias=True, exclude_none=True) for e in session.events]

    async def _rodar(self, session: Session, mensagem: types.Content) -> dict[str, Any]:
        eventos: list[Event] = []
        async for evento in self.runner.run_async(
            user_id=session.user_id, session_id=session.id, new_message=mensagem
        ):
            eventos.append(evento)
        atualizada = await self.obter_sessao(session.id)
        pendentes = confirmacoes_pendentes(atualizada) if atualizada else []
        resposta = _texto_da_resposta(eventos)
        if not resposta and pendentes:
            # A execução parou esperando a aprovação: o modelo ainda não falou.
            # Devolve ao morador a descrição da pendência, em português.
            resposta = "\n".join(
                p["descricao"] or "A ação aguarda a sua aprovação na tela de confirmação." for p in pendentes
            )
        return {
            "resposta": resposta,
            "confirmacoes_pendentes": pendentes,
        }

    async def enviar_mensagem(self, session_id: str, texto: str) -> dict[str, Any] | None:
        async with self._travas[session_id]:
            session = await self.obter_sessao(session_id)
            if session is None:
                return None
            msg = types.Content(role="user", parts=[types.Part(text=texto)])
            return await self._rodar(session, msg)

    async def responder_confirmacao(
        self, session_id: str, confirmacao_id: str, confirmado: bool
    ) -> dict[str, Any] | str:
        """Devolve o resultado, ou 'sessao_inexistente' / 'nao_pendente'."""
        async with self._travas[session_id]:
            session = await self.obter_sessao(session_id)
            if session is None:
                return "sessao_inexistente"
            pendentes = {p["id"] for p in confirmacoes_pendentes(session)}
            if confirmacao_id not in pendentes:
                return "nao_pendente"
            # Formato que o ADK espera para retomar uma tool que pediu
            # confirmação: FunctionResponse com o id da chamada
            # adk_request_confirmation e {"confirmed": bool}.
            resposta = types.Content(
                role="user",
                parts=[
                    types.Part(
                        function_response=types.FunctionResponse(
                            id=confirmacao_id,
                            name=NOME_CONFIRMACAO,
                            response={"confirmed": bool(confirmado)},
                        )
                    )
                ],
            )
            return await self._rodar(session, resposta)
