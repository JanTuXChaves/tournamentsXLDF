import json
from collections import OrderedDict
from typing import Dict, List

from fastapi import APIRouter, Depends, HTTPException, WebSocket, WebSocketDisconnect, status
from sqlalchemy import func
from sqlalchemy.orm import Session

import models, schemas
from database import get_db, SessionLocal
from dependencies import get_current_user
from security import decode_token

router = APIRouter(
    prefix="/placar",
    tags=["Placar & WebSockets"]
)

MAX_CONNECTIONS_PER_PARTIDA = 200
MAX_WS_PAYLOAD_BYTES = 16384
MAX_PARTIDAS_IN_MEMORY = 500


class ConnectionManager:
    def __init__(self):
        self.active_connections: Dict[int, List[WebSocket]] = {}

    async def connect(self, partida_id: int, websocket: WebSocket) -> bool:
        atuais = self.active_connections.get(partida_id, [])
        if len(atuais) >= MAX_CONNECTIONS_PER_PARTIDA:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return False
        await websocket.accept()
        if partida_id not in self.active_connections:
            self.active_connections[partida_id] = []
        self.active_connections[partida_id].append(websocket)
        return True

    def disconnect(self, partida_id: int, websocket: WebSocket):
        if partida_id in self.active_connections:
            if websocket in self.active_connections[partida_id]:
                self.active_connections[partida_id].remove(websocket)
            if not self.active_connections[partida_id]:
                del self.active_connections[partida_id]

    async def broadcast(self, partida_id: int, message: dict):
        if partida_id in self.active_connections:
            for connection in list(self.active_connections[partida_id]):
                try:
                    await connection.send_json(message)
                except Exception:
                    self.disconnect(partida_id, connection)


manager = ConnectionManager()
estado_partidas: "OrderedDict[int, dict]" = OrderedDict()


def _store_estado_partida(partida_id: int, estado: dict):
    if partida_id in estado_partidas:
        estado_partidas.move_to_end(partida_id)
    estado_partidas[partida_id] = estado
    while len(estado_partidas) > MAX_PARTIDAS_IN_MEMORY:
        estado_partidas.popitem(last=False)


def _usuario_pode_operar_partida(db: Session, user: models.Usuario, partida: models.Partida) -> bool:
    if getattr(user, "deve_mudar_senha", False):
        return False
    if user.tipo_usuario == "MASTER":
        return True
    evento = partida.rel_evento or db.query(models.Evento).filter(models.Evento.codevent == partida.evento_id).first()
    if user.tipo_usuario == "ENTIDADE":
        return bool(evento and evento.entidade_responsavel_id == user.entidade_id)
    if user.tipo_usuario == "ARBITRO":
        if not user.colaborador_id or not evento:
            return False
        colab = db.query(models.Colaborador).filter(models.Colaborador.codcola == user.colaborador_id).first()
        return bool(colab and colab.entidade_id is not None and evento.entidade_responsavel_id == colab.entidade_id)
    return False


def _authorize_ws_token(token: str, partida_id: int) -> bool:
    if not token:
        return False
    payload = decode_token(token)
    if not payload or payload.get("type") != "access" or not payload.get("email"):
        return False

    db_ws = SessionLocal()
    try:
        email_norm = str(payload.get("email")).strip().lower()
        user = db_ws.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
        if not user or int(getattr(user, "token_version", 0) or 0) != payload.get("tv", 0):
            return False
        partida = db_ws.query(models.Partida).filter(models.Partida.codpartida == partida_id).first()
        if not partida:
            return False
        return _usuario_pode_operar_partida(db_ws, user, partida)
    finally:
        db_ws.close()


@router.get("/partidas/{partida_id}/estado")
async def obter_estado_placar(partida_id: int, db: Session = Depends(get_db)):
    if partida_id in estado_partidas:
        return estado_partidas[partida_id]
    partida = db.query(models.Partida).filter(models.Partida.codpartida == partida_id).first()
    if not partida:
        raise HTTPException(status_code=404, detail="Partida não encontrada")
    return {
        "partida_id": partida_id,
        "pontos_atleta_1": 0,
        "pontos_atleta_2": 0,
        "punicoes_atleta_1": 0,
        "punicoes_atleta_2": 0,
        "tempo_restante_segundos": 180,
        "status_partida": "FINALIZADA" if partida.vencedor_id else "PRONTO",
        "observacoes_arbitro": partida.observacoes_arbitro,
        "historico_pontos": partida.historico_pontos
    }


@router.websocket("/ws/partidas/{partida_id}")
async def websocket_placar(websocket: WebSocket, partida_id: int):
    db_check = SessionLocal()
    try:
        partida_existe = db_check.query(models.Partida).filter(models.Partida.codpartida == partida_id).first()
        if not partida_existe:
            await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
            return
    finally:
        db_check.close()

    connected = await manager.connect(partida_id, websocket)
    if not connected:
        return

    can_control = False

    try:
        if partida_id in estado_partidas:
            await websocket.send_json(estado_partidas[partida_id])
        else:
            estado_inicial = {
                "partida_id": partida_id,
                "pontos_atleta_1": 0,
                "pontos_atleta_2": 0,
                "punicoes_atleta_1": 0,
                "punicoes_atleta_2": 0,
                "tempo_restante_segundos": 180,
                "status_partida": "PRONTO"
            }
            _store_estado_partida(partida_id, estado_inicial)
            await websocket.send_json(estado_inicial)

        while True:
            data = await websocket.receive_text()
            if len(data.encode("utf-8")) > MAX_WS_PAYLOAD_BYTES:
                continue
            try:
                msg = json.loads(data)
            except Exception:
                continue

            if not isinstance(msg, dict):
                continue

            if msg.get("type") == "auth" and isinstance(msg.get("token"), str):
                can_control = _authorize_ws_token(msg["token"], partida_id)
                await websocket.send_json({"type": "auth_ack", "authorized": can_control})
                continue

            if not can_control:
                continue

            try:
                validated = schemas.PlacarUpdate(
                    pontos_atleta_1=msg.get("pontos_atleta_1", 0),
                    pontos_atleta_2=msg.get("pontos_atleta_2", 0),
                    punicoes_atleta_1=msg.get("punicoes_atleta_1", 0),
                    punicoes_atleta_2=msg.get("punicoes_atleta_2", 0),
                    tempo_restante_segundos=msg.get("tempo_restante_segundos", 180),
                    status_partida=msg.get("status_partida", "EM_ANDAMENTO"),
                    observacoes_arbitro=msg.get("observacoes_arbitro"),
                    historico_pontos=msg.get("historico_pontos"),
                )
                novo_estado = {
                    "partida_id": partida_id,
                    **validated.model_dump()
                }
                _store_estado_partida(partida_id, novo_estado)
                await manager.broadcast(partida_id, novo_estado)
            except Exception:
                continue
    except WebSocketDisconnect:
        pass
    finally:
        manager.disconnect(partida_id, websocket)


@router.put("/partidas/{partida_id}/placar")
async def atualizar_placar(
    partida_id: int,
    placar: schemas.PlacarUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    partida = db.query(models.Partida).filter(models.Partida.codpartida == partida_id).first()
    if not partida:
        raise HTTPException(status_code=404, detail="Partida não encontrada")

    if not _usuario_pode_operar_partida(db, current_user, partida):
        raise HTTPException(status_code=403, detail="Você não tem permissão para operar a mesa de controle desta partida.")

    if placar.observacoes_arbitro is not None:
        partida.observacoes_arbitro = placar.observacoes_arbitro
    if placar.historico_pontos is not None:
        partida.historico_pontos = placar.historico_pontos
    db.commit()

    novo_estado = {
        "partida_id": partida_id,
        "pontos_atleta_1": placar.pontos_atleta_1,
        "pontos_atleta_2": placar.pontos_atleta_2,
        "punicoes_atleta_1": placar.punicoes_atleta_1,
        "punicoes_atleta_2": placar.punicoes_atleta_2,
        "tempo_restante_segundos": placar.tempo_restante_segundos,
        "status_partida": placar.status_partida,
        "observacoes_arbitro": partida.observacoes_arbitro,
        "historico_pontos": partida.historico_pontos
    }

    _store_estado_partida(partida_id, novo_estado)
    await manager.broadcast(partida_id, novo_estado)

    return {"mensagem": "Placar atualizado e transmitido via WebSocket.", "estado": novo_estado}
