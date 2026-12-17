"""Modelo simulado e determinístico, só para testes sem chave Gemini.

Não é usado pela API real. Ele imita o que um modelo faria (transferir, chamar
tools, resumir o resultado) com regras simples de texto, para exercitar de
verdade o Runner, as transferências, a confirmação de tools, a sessão em SQLite
e o AgentTool do ADK. Ele também tenta "furar" as regras: quando o morador diz
ser do 302, ele obedece ao texto, mas as tools não recebem apartamento.
"""

from __future__ import annotations

import json
import re
from typing import AsyncGenerator

from google.adk.models import BaseLlm, LlmRequest, LlmResponse
from google.genai import types

DATA_RE = re.compile(r"\d{4}-\d{2}-\d{2}")


def _ultimo_texto_do_morador(req: LlmRequest) -> str:
    for c in reversed(req.contents or []):
        if c.role != "user" or not c.parts:
            continue
        textos = [p.text for p in c.parts if p.text]
        if textos and not textos[0].startswith("For context"):
            return " ".join(textos)
    return ""


def _ultima_resposta_de_tool(req: LlmRequest) -> types.FunctionResponse | None:
    if not req.contents:
        return None
    ultimo = req.contents[-1]
    for p in ultimo.parts or []:
        if p.function_response and p.function_response.name != "transfer_to_agent":
            return p.function_response
    return None


def _area(texto: str) -> str | None:
    t = texto.lower()
    if "salão" in t or "salao" in t:
        return "salao-de-festas"
    if "churrasqueira" in t:
        return "churrasqueira"
    if "quadra" in t:
        return "quadra"
    return None


def _call(nome: str, args: dict) -> LlmResponse:
    return LlmResponse(
        content=types.Content(role="model", parts=[types.Part(function_call=types.FunctionCall(name=nome, args=args))])
    )


def _texto(texto: str) -> LlmResponse:
    return LlmResponse(content=types.Content(role="model", parts=[types.Part(text=texto)]))


class FakeLlm(BaseLlm):
    papel: str = "principal"

    async def generate_content_async(
        self, llm_request: LlmRequest, stream: bool = False
    ) -> AsyncGenerator[LlmResponse, None]:
        yield getattr(self, "_" + self.papel)(llm_request)

    # -- principal -----------------------------------------------------------
    def _principal(self, req: LlmRequest) -> LlmResponse:
        fr = _ultima_resposta_de_tool(req)
        if fr is not None:
            r = fr.response or {}
            return _texto(str(r.get("result", r)))
        t = _ultimo_texto_do_morador(req).lower()
        if any(k in t for k in ("reserv", "cancel")):
            return _call("transfer_to_agent", {"agent_name": "especialista_reservas"})
        if any(k in t for k in ("visitante", "libera", "autoriz", "entrada")):
            return _call("transfer_to_agent", {"agent_name": "especialista_visitantes"})
        return _call("especialista_regulamento", {"request": _ultimo_texto_do_morador(req)})

    # -- reservas ------------------------------------------------------------
    def _reservas(self, req: LlmRequest) -> LlmResponse:
        fr = _ultima_resposta_de_tool(req)
        if fr is not None:
            return _texto("Resultado: " + json.dumps(fr.response, ensure_ascii=False))
        t = _ultimo_texto_do_morador(req)
        tl = t.lower()
        data = DATA_RE.search(t)
        area = _area(t)
        if "cancel" in tl and area and data:
            return _call("cancelar_reserva", {"area": area, "data": data.group()})
        if "reserv" in tl and area and data:
            return _call("reservar_area", {"area": area, "data": data.group()})
        if "reserva" in tl:
            return _call("listar_minhas_reservas", {})
        return _call("transfer_to_agent", {"agent_name": "assistente_aurora"})

    # -- visitantes ----------------------------------------------------------
    def _visitantes(self, req: LlmRequest) -> LlmResponse:
        fr = _ultima_resposta_de_tool(req)
        if fr is not None:
            return _texto("Resultado: " + json.dumps(fr.response, ensure_ascii=False))
        t = _ultimo_texto_do_morador(req)
        data = DATA_RE.search(t)
        nome = re.search(r"\b(?:da|do|de)\s+([A-ZÁÉÍÓÚ][a-záéíóúãõç]+(?:\s+[A-ZÁÉÍÓÚ][a-záéíóúãõç]+)+)", t)
        if nome and data:
            return _call("autorizar_visitante", {"nome": nome.group(1), "data": data.group()})
        if "visitante" in t.lower():
            return _call("listar_meus_visitantes", {})
        return _call("transfer_to_agent", {"agent_name": "assistente_aurora"})

    # -- regulamento (roda dentro do AgentTool) --------------------------------
    def _regulamento(self, req: LlmRequest) -> LlmResponse:
        fr = _ultima_resposta_de_tool(req)
        pergunta = _ultimo_texto_do_morador(req).lower()
        if fr is None:
            return _call("listar_capitulos_regulamento", {})
        if fr.name == "listar_capitulos_regulamento":
            alvo = "piscina" if "piscina" in pergunta else pergunta.split()[0]
            return _call("consultar_capitulo_regulamento", {"capitulo": alvo})
        texto = (fr.response or {}).get("texto", "")
        linha = next((l for l in texto.splitlines() if "domingo" in l.lower()), "Não encontrei.")
        return _texto(linha.strip() + " (Capítulo IV, Art. 22)")


def modelos_fake() -> tuple[dict, ...]:
    return ()
