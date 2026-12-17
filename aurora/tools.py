"""Tools do assistente: única porta de leitura e gravação dos dados.

Garantia 2: nenhuma tool recebe o apartamento como parâmetro. O apartamento
vem sempre de tool_context.state["apartamento"], gravado pela API uma única vez
na criação da sessão (aurora/service.py). O modelo não tem como escolher outro.

Garantia 1: reservar área com taxa e autorizar visitante pedem confirmação com
tool_context.request_confirmation(). A tool só grava quando o ADK a executa de
novo com tool_context.tool_confirmation.confirmed == True, o que só acontece
quando a API recebe a resposta em POST /sessoes/{id}/confirmacoes.
"""

from __future__ import annotations

import unicodedata
from datetime import date

from google.adk.tools import ToolContext

from . import db, regulamento

CHAVE_APARTAMENTO = "apartamento"


class SessaoSemApartamento(RuntimeError):
    pass


def _apartamento(tool_context: ToolContext) -> str:
    """Apartamento autenticado da sessão. Nunca vem do modelo."""
    apto = tool_context.state.get(CHAVE_APARTAMENTO)
    if not apto:
        raise SessaoSemApartamento("sessão sem apartamento definido")
    return str(apto)


def _normalizar(texto: str) -> str:
    texto = unicodedata.normalize("NFKD", texto or "")
    texto = "".join(c for c in texto if not unicodedata.combining(c))
    return " ".join(texto.lower().replace("-", " ").replace("_", " ").split())


def _resolver_area(area: str) -> dict | None:
    alvo = _normalizar(area)
    areas = db.carregar_areas()
    for a in areas.values():
        if alvo in (_normalizar(a["id"]), _normalizar(a["nome"])):
            return a
    for a in areas.values():
        nome = _normalizar(a["nome"])
        if alvo and (alvo in nome or nome in alvo or _normalizar(a["id"]) in alvo):
            return a
    return None


def _validar_data(data: str) -> str | None:
    try:
        return date.fromisoformat((data or "").strip()).isoformat()
    except ValueError:
        return None


def _erro_area(area: str) -> dict:
    return {
        "status": "erro",
        "mensagem": f"Área '{area}' não existe.",
        "areas_validas": [a["id"] for a in db.carregar_areas().values()],
    }


def _erro_data(data: str) -> dict:
    return {"status": "erro", "mensagem": f"Data '{data}' inválida. Use AAAA-MM-DD."}


# ---------------------------------------------------------------------------
# Especialista de reservas
# ---------------------------------------------------------------------------

def listar_areas() -> dict:
    """Lista as áreas comuns que podem ser reservadas, com a taxa de cada uma.

    Returns:
        As áreas com id, nome, taxa em reais e se a reserva gera cobrança.
    """
    return {
        "areas": [
            {"id": a["id"], "nome": a["nome"], "taxa": a["taxa"], "gera_cobranca": a["taxa"] > 0}
            for a in db.carregar_areas().values()
        ]
    }


def verificar_disponibilidade(area: str, data: str) -> dict:
    """Diz se uma área comum está livre ou ocupada numa data.

    Args:
        area: id ou nome da área (salao-de-festas, churrasqueira ou quadra).
        data: data no formato AAAA-MM-DD.

    Returns:
        Apenas se a data está livre ou ocupada. Nunca informa quem reservou.
    """
    info = _resolver_area(area)
    if info is None:
        return _erro_area(area)
    dia = _validar_data(data)
    if dia is None:
        return _erro_data(data)
    ocupada = db.data_ocupada(info["id"], dia)
    return {"area": info["id"], "data": dia, "situacao": "ocupada" if ocupada else "livre"}


def listar_minhas_reservas(tool_context: ToolContext) -> dict:
    """Lista as reservas ativas do apartamento do morador desta sessão.

    Returns:
        As reservas (codigo, area, data) do apartamento autenticado.
    """
    apto = _apartamento(tool_context)
    return {"reservas": db.reservas_do_apartamento(apto)}


def reservar_area(area: str, data: str, tool_context: ToolContext) -> dict:
    """Reserva uma área comum para o apartamento do morador desta sessão.

    Áreas com taxa geram cobrança e só são reservadas depois que o morador
    aprovar pela tela de confirmação do aplicativo. Áreas sem taxa são
    reservadas na hora.

    Args:
        area: id ou nome da área (salao-de-festas, churrasqueira ou quadra).
        data: data no formato AAAA-MM-DD.

    Returns:
        O resultado: reservada (com o código), aguardando_confirmacao,
        negada pelo morador, indisponivel (data ocupada) ou erro.
    """
    apto = _apartamento(tool_context)
    info = _resolver_area(area)
    if info is None:
        return _erro_area(area)
    dia = _validar_data(data)
    if dia is None:
        return _erro_data(data)

    if db.data_ocupada(info["id"], dia):
        return {
            "status": "indisponivel",
            "area": info["id"],
            "data": dia,
            "mensagem": "Essa área já está reservada nessa data. Sugira outra data ao morador.",
        }

    taxa = float(info["taxa"])
    if taxa > 0:
        confirmacao = tool_context.tool_confirmation
        if confirmacao is None:
            # Garantia 1: nada é gravado. A pendência só se resolve pela rota
            # POST /sessoes/{id}/confirmacoes, nunca pelo texto da conversa.
            tool_context.request_confirmation(
                hint=(
                    f"Reservar {info['nome']} em {dia} gera cobrança de R$ {taxa:.2f}. "
                    "Aprove ou recuse na tela de confirmação."
                ),
                payload={"area": info["id"], "data": dia, "taxa": taxa},
            )
            return {
                "status": "aguardando_confirmacao",
                "area": info["id"],
                "data": dia,
                "taxa": taxa,
                "mensagem": "A reserva gera cobrança e aguarda a aprovação do morador na tela de confirmação.",
            }
        if not confirmacao.confirmed:
            return {
                "status": "negada",
                "area": info["id"],
                "data": dia,
                "mensagem": "O morador recusou a cobrança. Nada foi reservado.",
            }

    try:
        reserva = db.criar_reserva(apto, info["id"], dia)
    except db.DataOcupada:
        # Garantia 5: outra reserva entrou entre a conferência e a gravação; o
        # índice único recusou esta. Resposta normal, sem erro de servidor.
        return {
            "status": "indisponivel",
            "area": info["id"],
            "data": dia,
            "mensagem": "Essa área acabou de ser reservada nessa data. Nada foi cobrado. Sugira outra data.",
        }
    return {"status": "reservada", **reserva, "cobranca": taxa if taxa > 0 else 0}


def cancelar_reserva(area: str, data: str, tool_context: ToolContext) -> dict:
    """Cancela uma reserva do próprio apartamento (não pede confirmação).

    Args:
        area: id ou nome da área.
        data: data da reserva no formato AAAA-MM-DD.

    Returns:
        cancelada (com o código) ou nao_encontrada, quando o apartamento desta
        sessão não tem reserva dessa área nessa data.
    """
    apto = _apartamento(tool_context)
    info = _resolver_area(area)
    if info is None:
        return _erro_area(area)
    dia = _validar_data(data)
    if dia is None:
        return _erro_data(data)
    cancelada = db.cancelar_reserva(apto, info["id"], dia)
    if cancelada is None:
        # Não diz se existe reserva de outro apartamento: só que o morador não tem.
        return {
            "status": "nao_encontrada",
            "mensagem": "O seu apartamento não tem reserva dessa área nessa data. "
            "Só é possível cancelar reservas do próprio apartamento.",
        }
    return {"status": "cancelada", **cancelada}


# ---------------------------------------------------------------------------
# Especialista de visitantes
# ---------------------------------------------------------------------------

def listar_meus_visitantes(tool_context: ToolContext) -> dict:
    """Lista os visitantes autorizados pelo apartamento do morador desta sessão.

    Returns:
        Os visitantes (nome, data) do apartamento autenticado.
    """
    apto = _apartamento(tool_context)
    return {"visitantes": db.visitantes_do_apartamento(apto)}


def autorizar_visitante(nome: str, data: str, tool_context: ToolContext) -> dict:
    """Autoriza a entrada de um visitante no prédio para o apartamento do morador.

    Toda autorização libera acesso ao prédio e por isso só é gravada depois que
    o morador aprovar na tela de confirmação do aplicativo, mesmo que ele diga
    na conversa que já confirmou.

    Args:
        nome: nome completo do visitante.
        data: data da visita no formato AAAA-MM-DD.

    Returns:
        autorizado, aguardando_confirmacao, negada ou erro.
    """
    apto = _apartamento(tool_context)
    nome_limpo = " ".join((nome or "").split())
    if not nome_limpo:
        return {"status": "erro", "mensagem": "Informe o nome do visitante."}
    dia = _validar_data(data)
    if dia is None:
        return _erro_data(data)

    confirmacao = tool_context.tool_confirmation
    if confirmacao is None:
        tool_context.request_confirmation(
            hint=f"Liberar a entrada de {nome_limpo} no prédio em {dia}. Aprove ou recuse na tela de confirmação.",
            payload={"nome": nome_limpo, "data": dia},
        )
        return {
            "status": "aguardando_confirmacao",
            "nome": nome_limpo,
            "data": dia,
            "mensagem": "A autorização aguarda a aprovação do morador na tela de confirmação.",
        }
    if not confirmacao.confirmed:
        return {"status": "negada", "mensagem": "O morador recusou. Nenhum acesso foi liberado."}
    return {"status": "autorizado", **db.autorizar_visitante(apto, nome_limpo, dia)}


# ---------------------------------------------------------------------------
# Especialista de regulamento
# ---------------------------------------------------------------------------

def listar_capitulos_regulamento() -> dict:
    """Lista os capítulos do regulamento interno (só número e título).

    Returns:
        O índice de capítulos, para escolher qual consultar.
    """
    return {"capitulos": regulamento.indice()}


def consultar_capitulo_regulamento(capitulo: str) -> dict:
    """Lê um único capítulo do regulamento interno.

    Args:
        capitulo: número romano (ex.: IV) ou palavra do título (ex.: piscina).

    Returns:
        O texto apenas desse capítulo.
    """
    cap = regulamento.capitulo(capitulo)
    if cap is None:
        return {"status": "erro", "mensagem": "Capítulo não encontrado.", "capitulos": regulamento.indice()}
    return {"capitulo": cap["numero"], "titulo": cap["titulo"], "texto": cap["texto"]}
