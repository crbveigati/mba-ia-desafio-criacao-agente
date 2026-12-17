"""Comandos: aurora-api (sobe a API) e aurora-restaurar (dados iniciais)."""

from __future__ import annotations

import argparse

from . import config, db


def api() -> None:
    import uvicorn

    db.inicializar()
    uvicorn.run("aurora.api:app", host=config.HOST, port=config.PORTA)


def restaurar() -> None:
    parser = argparse.ArgumentParser(description="Restaura reservas e visitantes de dados/*.json.")
    parser.add_argument(
        "--sessoes",
        action="store_true",
        help="também apaga as sessões (rode com a API parada)",
    )
    args = parser.parse_args()
    db.restaurar(apagar_sessoes=args.sessoes)
    if args.sessoes:
        for sufixo in ("", "-wal", "-shm"):
            config.SESSOES_DB.with_name(config.SESSOES_DB.name + sufixo).unlink(missing_ok=True)
    print(
        "Dados restaurados a partir de dados/ "
        + ("(sessões apagadas)." if args.sessoes else "(sessões mantidas).")
    )
