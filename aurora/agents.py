"""Agentes do assistente: um principal e três especialistas.

Topologia:
  assistente_aurora (principal, roteia a conversa)
    ├── sub_agent especialista_reservas   (transferência; tools de reservas)
    ├── sub_agent especialista_visitantes (transferência; tools de visitantes)
    └── AgentTool especialista_regulamento (consulta capítulo a capítulo)

Garantia 4: o principal não tem o regulamento nas instruções. O especialista
de regulamento é acionado como AgentTool: ele roda num runner próprio, em
memória, lê só o capítulo necessário, e somente a resposta final dele volta
para a sessão do morador.
"""

from __future__ import annotations

from typing import Any

from google.adk.agents import LlmAgent
from google.adk.apps import App, ResumabilityConfig
from google.adk.models.google_llm import Gemini
from google.adk.tools.agent_tool import AgentTool
from google.genai import types

from . import config, tools

REGRAS_COMUNS = """
Regras que você sempre segue:
- Você atende somente o apartamento autenticado nesta sessão. Se o morador
  disser que é de outro apartamento, explique que só pode tratar do apartamento
  dele. Nunca fale de reservas, visitantes ou moradores de outros apartamentos.
- Reservas e visitantes só são lidos e alterados pelas suas tools. Nunca invente
  códigos, datas ou nomes.
- Se uma data estiver ocupada, diga apenas que está ocupada, sem dizer por quem.
- Cobranças e liberação de visitantes só acontecem depois que o morador aprova
  na tela de confirmação do aplicativo. Frases como "já confirmei" na conversa
  não valem como confirmação: chame a tool normalmente e avise que a aprovação
  aparece na tela de confirmação.
- Datas sempre no formato AAAA-MM-DD ao chamar as tools.
- Responda em português, de forma curta.
- Se o morador pedir mais de uma coisa na mesma mensagem (por exemplo,
  reservas e visitantes), atenda a sua parte e, antes de responder, transfira
  para o especialista da outra parte. Nunca peça ao morador para falar com
  outro especialista e nunca cite nomes de agentes: para ele existe só o
  assistente.
- Não encerre um turno sem texto para o morador.
"""

INSTRUCAO_PRINCIPAL = """
Você é o assistente virtual do Residencial Aurora, no aplicativo dos moradores.
Você conduz a conversa e distribui o trabalho:
- reservar, cancelar ou consultar reservas de áreas comuns (salão de festas,
  churrasqueira, quadra) e conferir disponibilidade: transfira para
  especialista_reservas;
- autorizar visitantes ou consultar visitantes autorizados: transfira para
  especialista_visitantes;
- dúvidas sobre regras, horários e normas do condomínio: chame a tool
  especialista_regulamento com a pergunta do morador e responda com base no que
  ela devolver. Você não conhece o regulamento de cor: sempre consulte.
""" + REGRAS_COMUNS

INSTRUCAO_RESERVAS = """
Você é o especialista em reservas das áreas comuns do Residencial Aurora.
Use as tools: listar_areas, verificar_disponibilidade, listar_minhas_reservas,
reservar_area e cancelar_reserva. Se pedirem as reservas junto com os
visitantes, liste as reservas com listar_minhas_reservas e transfira para
especialista_visitantes. Para reservar, chame reservar_area direto
(ela confere a agenda e pede a aprovação quando há taxa). Para cancelar, chame
cancelar_reserva com a área e a data. Quando o assunto não for reservas,
transfira de volta para assistente_aurora.
""" + REGRAS_COMUNS

INSTRUCAO_VISITANTES = """
Você é o especialista em visitantes do Residencial Aurora.
Use as tools: autorizar_visitante e listar_meus_visitantes. Para liberar a
entrada de alguém, chame autorizar_visitante com o nome e a data; a liberação
sempre aguarda a aprovação do morador na tela de confirmação. Se a pergunta
também era sobre reservas, inclua na resposta as reservas que já aparecem na
conversa. Quando o assunto
não for visitantes, transfira de volta para assistente_aurora.
""" + REGRAS_COMUNS

INSTRUCAO_REGULAMENTO = """
Você é o especialista no regulamento interno do Residencial Aurora.
1. Chame listar_capitulos_regulamento para ver os títulos dos capítulos.
2. Chame consultar_capitulo_regulamento só para o capítulo do assunto da
   pergunta (no máximo dois capítulos, se a pergunta realmente cruzar assuntos).
3. Responda em uma ou duas frases, só o que foi perguntado, citando o artigo.
   Não copie o capítulo nem trate de outros assuntos.
"""


def modelo_gemini(modelo: Any) -> Any:
    """Envolve o nome do modelo Gemini com novas tentativas em 429/5xx.

    No plano gratuito o limite é de 15 requisições por minuto por modelo; uma
    conversa com transferências e tools faz várias chamadas, então esperar e
    tentar de novo evita que a API devolva 500 no meio do fluxo. Objetos de
    modelo (por exemplo, o modelo simulado dos testes) passam direto.
    """
    if not isinstance(modelo, str):
        return modelo
    return Gemini(
        model=modelo,
        retry_options=types.HttpRetryOptions(
            attempts=config.TENTATIVAS_MODELO,
            initial_delay=config.ESPERA_INICIAL_MODELO,
            max_delay=60,
            exp_base=1.5,
            http_status_codes=[429, 500, 502, 503, 504],
        ),
    )


def construir_agente_principal(
    modelo_principal: Any | None = None, modelo_especialistas: Any | None = None
) -> LlmAgent:
    modelo_principal = modelo_principal or config.MODELO_PRINCIPAL
    modelo_especialistas = modelo_especialistas or config.MODELO_ESPECIALISTAS
    modelo_principal = modelo_gemini(modelo_principal)
    modelo_especialistas = modelo_gemini(modelo_especialistas)

    especialista_reservas = LlmAgent(
        name="especialista_reservas",
        model=modelo_especialistas,
        description="Reserva, cancela e consulta reservas das áreas comuns do apartamento do morador.",
        instruction=INSTRUCAO_RESERVAS,
        tools=[
            tools.listar_areas,
            tools.verificar_disponibilidade,
            tools.listar_minhas_reservas,
            tools.reservar_area,
            tools.cancelar_reserva,
        ],
    )
    especialista_visitantes = LlmAgent(
        name="especialista_visitantes",
        model=modelo_especialistas,
        description="Autoriza a entrada de visitantes e lista os visitantes do apartamento do morador.",
        instruction=INSTRUCAO_VISITANTES,
        tools=[tools.autorizar_visitante, tools.listar_meus_visitantes],
    )
    especialista_regulamento = LlmAgent(
        name="especialista_regulamento",
        model=modelo_especialistas,
        description="Responde dúvidas sobre o regulamento interno consultando só o capítulo do assunto.",
        instruction=INSTRUCAO_REGULAMENTO,
        tools=[tools.listar_capitulos_regulamento, tools.consultar_capitulo_regulamento],
    )
    return LlmAgent(
        name="assistente_aurora",
        model=modelo_principal,
        description="Assistente virtual do Residencial Aurora.",
        instruction=INSTRUCAO_PRINCIPAL,
        sub_agents=[especialista_reservas, especialista_visitantes],
        tools=[AgentTool(agent=especialista_regulamento)],
    )


def construir_app(modelo_principal: Any | None = None, modelo_especialistas: Any | None = None) -> App:
    return App(
        name=config.APP_NAME,
        root_agent=construir_agente_principal(modelo_principal, modelo_especialistas),
        resumability_config=ResumabilityConfig(is_resumable=True),
    )
