from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session, joinedload
from typing import List, Optional

import models, schemas
from database import get_db
from dependencies import get_current_user

router = APIRouter(
    prefix="/ranking",
    tags=["Ranking"]
)


@router.get("/", response_model=List[schemas.RankingAtletaResponse])
def listar_ranking(
    ano: Optional[int] = 2026,
    skip: int = Query(0, ge=0),
    limit: int = Query(200, ge=1, le=500),
    db: Session = Depends(get_db)
):
    rankings = (
        db.query(models.RankingAtleta)
        .options(joinedload(models.RankingAtleta.rel_atleta))
        .filter(models.RankingAtleta.ano == ano)
        .order_by(models.RankingAtleta.pontos.desc())
        .offset(skip)
        .limit(limit)
        .all()
    )

    result = []
    for r in rankings:
        atleta_nome = r.rel_atleta.nome if r.rel_atleta else f"Atleta {r.atleta_id}"
        result.append(schemas.RankingAtletaResponse(
            id=r.id,
            atleta_id=r.atleta_id,
            atleta_nome=atleta_nome,
            ano=r.ano,
            pontos=r.pontos,
            vitorias=r.vitorias,
            derrotas=r.derrotas,
            ouros=r.ouros,
            pratas=r.pratas,
            bronzes=r.bronzes
        ))
    return result


def recalcular_ranking_db(db: Session, ano: int = 2026) -> int:
    partidas = (
        db.query(models.Partida)
        .options(joinedload(models.Partida.rel_evento))
        .all()
    )

    partidas_do_ano = []
    for p in partidas:
        ev = p.rel_evento
        ev_ano = ev.data_inicio.year if (ev and ev.data_inicio) else ano
        if ev_ano == ano:
            partidas_do_ano.append(p)

    categorias_com_terceiro = set()
    for p in partidas_do_ano:
        if p.fase == "Disputa de 3º Lugar":
            categorias_com_terceiro.add((p.evento_id, p.categoria_id))

    stats = {}

    for p in partidas_do_ano:
        if not p.vencedor_id:
            continue

        vencedor_id = p.vencedor_id
        perdedor_id = p.atleta_2_id if p.atleta_1_id == vencedor_id else p.atleta_1_id

        if vencedor_id not in stats:
            stats[vencedor_id] = {"vitorias": 0, "derrotas": 0, "ouros": 0, "pratas": 0, "bronzes": 0, "pontos": 0}

        if perdedor_id is not None:
            stats[vencedor_id]["vitorias"] += 1
            stats[vencedor_id]["pontos"] += 3

            if perdedor_id not in stats:
                stats[perdedor_id] = {"vitorias": 0, "derrotas": 0, "ouros": 0, "pratas": 0, "bronzes": 0, "pontos": 0}
            stats[perdedor_id]["derrotas"] += 1

        if p.fase == "Final":
            stats[vencedor_id]["ouros"] += 1
            stats[vencedor_id]["pontos"] += 10
            if perdedor_id:
                stats[perdedor_id]["pratas"] += 1
                stats[perdedor_id]["pontos"] += 5
        elif p.fase == "Disputa de 3º Lugar":
            stats[vencedor_id]["bronzes"] += 1
            stats[vencedor_id]["pontos"] += 2
        elif p.fase == "Semifinal" and perdedor_id and (p.evento_id, p.categoria_id) not in categorias_com_terceiro:
            stats[perdedor_id]["bronzes"] += 1
            stats[perdedor_id]["pontos"] += 2

    atletas_processados = 0
    for atleta_id, s in stats.items():
        ranking = db.query(models.RankingAtleta).filter(
            models.RankingAtleta.atleta_id == atleta_id,
            models.RankingAtleta.ano == ano
        ).first()

        if not ranking:
            ranking = models.RankingAtleta(atleta_id=atleta_id, ano=ano)
            db.add(ranking)

        ranking.pontos = s["pontos"]
        ranking.vitorias = s["vitorias"]
        ranking.derrotas = s["derrotas"]
        ranking.ouros = s["ouros"]
        ranking.pratas = s["pratas"]
        ranking.bronzes = s["bronzes"]
        atletas_processados += 1

    ativos_ids = set(stats.keys())
    existentes_ano = db.query(models.RankingAtleta).filter(models.RankingAtleta.ano == ano).all()
    for r in existentes_ano:
        if r.atleta_id not in ativos_ids:
            r.pontos = 0
            r.vitorias = 0
            r.derrotas = 0
            r.ouros = 0
            r.pratas = 0
            r.bronzes = 0

    db.commit()
    return atletas_processados


@router.post("/recalcular")
def recalcular_ranking(
    ano: Optional[int] = 2026,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario != 'MASTER':
        raise HTTPException(status_code=403, detail="Apenas a administração Master pode recalcular o ranking global.")

    atletas_processados = recalcular_ranking_db(db, ano or 2026)
    return {"mensagem": f"Ranking do ano {ano} recalculado com sucesso.", "atletas_processados": atletas_processados}
