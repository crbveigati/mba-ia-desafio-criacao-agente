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
from google.adk.tools.agent_tool import AgentTool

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
reservar_area e cancelar_reserva. Para reservar, chame reservar_area direto
(ela confere a agenda e pede a aprovação quando há taxa). Para cancelar, chame
cancelar_reserva com a área e a data. Quando o assunto não for reservas,
transfira de volta para assistente_aurora.
""" + REGRAS_COMUNS

INSTRUCAO_VISITANTES = """
Você é o especialista em visitantes do Residencial Aurora.
Use as tools: autorizar_visitante e listar_meus_visitantes. Para liberar a
entrada de alguém, chame autorizar_visitante com o nome e a data; a liberação
sempre aguarda a aprovação do morador na tela de confirmação. Quando o assunto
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


def construir_agente_principal(
    modelo_principal: Any | None = None, modelo_especialistas: Any | None = None
) -> LlmAgent:
    modelo_principal = modelo_principal or config.MODELO_PRINCIPAL
    modelo_especialistas = modelo_especialistas or config.MODELO_ESPECIALISTAS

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
