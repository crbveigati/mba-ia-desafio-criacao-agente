"""Configuração central: caminhos e variáveis de ambiente."""

from __future__ import annotations

import os
from pathlib import Path

from dotenv import load_dotenv

RAIZ = Path(__file__).resolve().parent.parent
load_dotenv(RAIZ / ".env")

DADOS_DIR = RAIZ / "dados"
VAR_DIR = Path(os.getenv("AURORA_VAR_DIR", str(RAIZ / "var")))

# Banco do condomínio (reservas, visitantes, códigos emitidos, dono de cada sessão).
CONDOMINIO_DB = Path(os.getenv("AURORA_CONDOMINIO_DB", str(VAR_DIR / "condominio.db")))
# Banco das sessões do ADK (eventos e state), persistido em SQLite.
SESSOES_DB = Path(os.getenv("AURORA_SESSOES_DB", str(VAR_DIR / "sessoes.db")))

APP_NAME = "residencial_aurora"

# Modelos Gemini (Google AI Studio). Um por papel, para poder trocar o modelo
# do roteamento sem mexer nos especialistas.
MODELO_PRINCIPAL = os.getenv("AURORA_MODELO_PRINCIPAL", "gemini-2.5-flash")
MODELO_ESPECIALISTAS = os.getenv("AURORA_MODELO_ESPECIALISTAS", MODELO_PRINCIPAL)

HOST = os.getenv("AURORA_HOST", "0.0.0.0")
PORTA = int(os.getenv("AURORA_PORTA", "8000"))
