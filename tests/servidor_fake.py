"""Sobe a API real com o modelo simulado no lugar do Gemini (só para testes).

    uv run python tests/servidor_fake.py

Tudo é igual à API de produção (rotas, Runner, App, SqliteSessionService,
tools, banco), exceto o modelo de cada agente.
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

import uvicorn  # noqa: E402
from fake_llm import FakeLlm  # noqa: E402

from aurora import agents, config  # noqa: E402
from aurora.api import criar_api  # noqa: E402
from aurora.service import Assistente  # noqa: E402

_original = agents.construir_agente_principal


def _app_fake():
    raiz = _original(FakeLlm(model="fake", papel="principal"), FakeLlm(model="fake", papel="reservas"))
    for sub in raiz.sub_agents:
        sub.model = FakeLlm(model="fake", papel=sub.name.removeprefix("especialista_"))
    for t in raiz.tools:
        t.agent.model = FakeLlm(model="fake", papel="regulamento")
    from google.adk.apps import App, ResumabilityConfig

    return App(name=config.APP_NAME, root_agent=raiz, resumability_config=ResumabilityConfig(is_resumable=True))


if __name__ == "__main__":
    api = criar_api(lambda: Assistente(app=_app_fake()))
    uvicorn.run(api, host="127.0.0.1", port=config.PORTA)
