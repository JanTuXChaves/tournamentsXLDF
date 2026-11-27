import csv
import io
import os
import re
import secrets
import uuid
from datetime import date, datetime
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile, status
from fastapi.responses import FileResponse
from pydantic import BaseModel
from sqlalchemy import func
from sqlalchemy.orm import Session

import models, schemas
from database import get_db
from dependencies import get_current_user, get_optional_current_user
from security import get_password_hash
from security_utils import (
    MAX_CSV_BYTES,
    MAX_CSV_ROWS,
    MAX_UPLOAD_BYTES,
    normalize_cpf,
    sanitize_csv_cell,
    validate_and_reencode_image,
    validate_pdf_bytes,
)

router = APIRouter(
    prefix="/atletas",
    tags=["Atletas"]
)

BACKEND_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
MEDIA_DIR = os.path.join(BACKEND_DIR, "media", "atletas")
PRIVATE_MEDIA_DIR = os.path.join(BACKEND_DIR, "private_media")
DOCS_DIR = os.path.join(PRIVATE_MEDIA_DIR, "documentos")
CERTIFICADOS_DIR = os.path.join(PRIVATE_MEDIA_DIR, "certificados")
LEGACY_CERTIFICADOS_DIR = os.path.join(BACKEND_DIR, "media", "certificados")
os.makedirs(MEDIA_DIR, exist_ok=True)
os.makedirs(DOCS_DIR, exist_ok=True)
os.makedirs(CERTIFICADOS_DIR, exist_ok=True)


def _verificar_permissao_escrita_atleta(
    atleta: models.Atleta,
    current_user: models.Usuario,
    permitir_atleta: bool = True
) -> None:
    if current_user.tipo_usuario == 'MASTER':
        return
    if current_user.tipo_usuario == 'ENTIDADE' and atleta.entidade_id == current_user.entidade_id:
        return
    if permitir_atleta and current_user.tipo_usuario == 'ATLETA' and atleta.codatl == current_user.atleta_id:
        return
    raise HTTPException(
        status_code=403,
        detail="Você não tem permissão para modificar os dados ou anexos deste atleta."
    )


@router.post("/", response_model=schemas.AtletaResponse, status_code=status.HTTP_201_CREATED)
def criar_atleta(
    atleta: schemas.AtletaCreate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario not in ['MASTER', 'ENTIDADE']:
        raise HTTPException(status_code=403, detail="Apenas administradores ou entidades podem cadastrar atletas.")

    try:
        atleta_data = atleta.model_dump(exclude={'email'})
        if atleta.cpf:
            cpf_norm = normalize_cpf(atleta.cpf)
            cpf_digits = re.sub(r"\D", "", cpf_norm or "")
            atleta_existente = db.query(models.Atleta).filter(
                (models.Atleta.cpf == cpf_norm) | (models.Atleta.cpf == cpf_digits)
            ).first()
            if atleta_existente:
                raise HTTPException(status_code=400, detail="CPF já cadastrado")
            atleta_data["cpf"] = cpf_norm

        if current_user.tipo_usuario == 'ENTIDADE':
            atleta_data["entidade_id"] = current_user.entidade_id

        novo_atleta = models.Atleta(**atleta_data)
        db.add(novo_atleta)
        db.flush()

        if atleta.email:
            email_norm = atleta.email.strip().lower()
            usuario_existente = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
            if usuario_existente:
                db.rollback()
                raise HTTPException(status_code=400, detail="E-mail já cadastrado por outro usuário.")

            senha_temporaria = secrets.token_urlsafe(12)
            hashed_password = get_password_hash(senha_temporaria)
            novo_usuario = models.Usuario(
                email=email_norm,
                nome=atleta.nome.strip(),
                hashed_password=hashed_password,
                tipo_usuario='ATLETA',
                atleta_id=novo_atleta.codatl,
                deve_mudar_senha=True,
                token_version=0,
            )
            db.add(novo_usuario)

        db.commit()
        db.refresh(novo_atleta)
        return novo_atleta
    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Erro interno ao cadastrar atleta.")


@router.post("/importar-csv")
async def importar_csv_atletas(
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario not in ['MASTER', 'ENTIDADE']:
        raise HTTPException(status_code=403, detail="Apenas entidades ou administradores podem importar atletas em massa.")
    if current_user.tipo_usuario == 'ENTIDADE' and not current_user.entidade_id:
        raise HTTPException(status_code=400, detail="Usuário não possui uma entidade vinculada corretamente.")

    if not file.filename or not file.filename.lower().endswith('.csv'):
        raise HTTPException(status_code=400, detail="Formato de arquivo inválido. Por favor, envie um arquivo .csv")

    contents = await file.read(MAX_CSV_BYTES + 1)
    if len(contents) > MAX_CSV_BYTES:
        raise HTTPException(status_code=413, detail="A planilha CSV excede o limite máximo de 2 MB.")

    try:
        decoded_content = contents.decode('utf-8-sig')
        rows = list(csv.DictReader(io.StringIO(decoded_content)))
        if len(rows) > MAX_CSV_ROWS:
            raise HTTPException(
                status_code=400,
                detail=f"O arquivo CSV excede o limite máximo de {MAX_CSV_ROWS} linhas por importação."
            )

        sucessos = 0
        erros = 0

        for row in rows:
            try:
                nome = sanitize_csv_cell(row.get('Nome') or row.get('nome'))
                email = (row.get('Email') or row.get('email') or '').strip().lower()
                cpf = normalize_cpf(sanitize_csv_cell(row.get('CPF') or row.get('cpf')))
                data_nascimento = (row.get('Data de Nascimento') or row.get('data_nascimento') or '').strip()

                if not nome:
                    erros += 1
                    continue

                if cpf:
                    cpf_digits = re.sub(r"\D", "", cpf)
                    existente = db.query(models.Atleta).filter(
                        (models.Atleta.cpf == cpf) | (models.Atleta.cpf == cpf_digits)
                    ).first()
                    if existente:
                        erros += 1
                        continue

                novo_atleta = models.Atleta(
                    nome=nome,
                    cpf=cpf,
                    entidade_id=current_user.entidade_id
                )

                if data_nascimento:
                    for fmt in ("%d/%m/%Y", "%Y-%m-%d"):
                        try:
                            novo_atleta.data_nascimento = datetime.strptime(data_nascimento, fmt).date()
                            break
                        except ValueError:
                            continue

                novo_atleta.faixa = sanitize_csv_cell(row.get('Faixa') or row.get('faixa'))

                peso = row.get('Peso') or row.get('peso')
                if peso:
                    try:
                        val_p = float(str(peso).replace(',', '.'))
                        if 0 < val_p <= 400:
                            novo_atleta.peso = val_p
                    except Exception:
                        pass

                altura = row.get('Altura') or row.get('altura')
                if altura:
                    try:
                        val_a = float(str(altura).replace(',', '.'))
                        if 0 < val_a <= 3:
                            novo_atleta.altura = val_a
                    except Exception:
                        pass

                novo_atleta.sexo = sanitize_csv_cell(row.get('Sexo') or row.get('sexo'))

                db.add(novo_atleta)
                db.flush()

                if email:
                    usuario_existente = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email).first()
                    if not usuario_existente:
                        senha_csv = (row.get('Senha') or row.get('senha') or '').strip()
                        senha_padrao = senha_csv if len(senha_csv) >= 8 and len(senha_csv.encode('utf-8')) <= 72 else secrets.token_urlsafe(12)
                        hashed_password = get_password_hash(senha_padrao)

                        novo_usuario = models.Usuario(
                            email=email,
                            nome=nome,
                            hashed_password=hashed_password,
                            tipo_usuario="ATLETA",
                            atleta_id=novo_atleta.codatl,
                            deve_mudar_senha=True,
                            token_version=0,
                        )
                        db.add(novo_usuario)

                sucessos += 1

            except Exception:
                erros += 1
                continue

        db.commit()
        return {"sucessos": sucessos, "erros": erros}

    except HTTPException:
        db.rollback()
        raise
    except Exception:
        db.rollback()
        raise HTTPException(status_code=500, detail="Erro ao processar arquivo CSV.")


def _mascarar_dados_sensiveis_atleta(db: Session, atleta: models.Atleta, current_user: Optional[models.Usuario]):
    pode_ver_completo = False
    if current_user:
        if current_user.tipo_usuario == "MASTER":
            pode_ver_completo = True
        elif current_user.tipo_usuario == "ENTIDADE" and current_user.entidade_id == atleta.entidade_id:
            pode_ver_completo = True
        elif current_user.tipo_usuario == "ATLETA" and current_user.atleta_id == atleta.codatl:
            pode_ver_completo = True
    if not pode_ver_completo:
        db.expunge(atleta)
        if atleta.cpf:
            atleta.cpf = "***.***.***-**"
        atleta.telefone = None
        atleta.endereco = None
        atleta.data_nascimento = None
        atleta.motivo_bloqueio = None
    return atleta


@router.get("/", response_model=list[schemas.AtletaResponse])
def listar_atletas(
    entidade_id: Optional[int] = None,
    q: Optional[str] = None,
    sexo: Optional[str] = None,
    faixa: Optional[str] = None,
    db: Session = Depends(get_db),
    current_user: Optional[models.Usuario] = Depends(get_optional_current_user),
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500)
):
    query = db.query(models.Atleta)
    if entidade_id is not None:
        query = query.filter(models.Atleta.entidade_id == entidade_id)
    if sexo:
        query = query.filter(models.Atleta.sexo.ilike(f"%{sexo}%"))
    if faixa:
        query = query.filter(models.Atleta.faixa.ilike(f"%{faixa}%"))
    if q:
        search = f"%{q.strip()}%"
        pode_buscar_cpf = bool(
            current_user and (
                current_user.tipo_usuario == "MASTER" or
                (current_user.tipo_usuario == "ENTIDADE" and entidade_id == current_user.entidade_id)
            )
        )
        if pode_buscar_cpf:
            query = query.filter(
                (models.Atleta.nome.ilike(search)) |
                (models.Atleta.cpf.ilike(search))
            )
        else:
            query = query.filter(models.Atleta.nome.ilike(search))
    atletas = query.offset(skip).limit(limit).all()
    return [_mascarar_dados_sensiveis_atleta(db, a, current_user) for a in atletas]


@router.get("/{atleta_id}", response_model=schemas.AtletaResponse)
def obter_atleta(
    atleta_id: int,
    db: Session = Depends(get_db),
    current_user: Optional[models.Usuario] = Depends(get_optional_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")
    return _mascarar_dados_sensiveis_atleta(db, atleta, current_user)


@router.get("/{atleta_id}/historico")
def obter_historico_atleta(atleta_id: int, db: Session = Depends(get_db)):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    inscricoes = db.query(models.Inscricao).filter(models.Inscricao.atleta_id == atleta_id).all()

    historico = []
    for insc in inscricoes:
        evento = db.query(models.Evento).filter(models.Evento.codevent == insc.evento_id).first()
        categoria = db.query(models.Categoria).filter(models.Categoria.codcat == insc.categoria_id).first()

        lutas = db.query(models.Partida).filter(
            models.Partida.evento_id == insc.evento_id,
            (models.Partida.atleta_1_id == atleta_id) | (models.Partida.atleta_2_id == atleta_id)
        ).all()

        vitorias = sum(1 for l in lutas if l.vencedor_id == atleta_id)
        derrotas = sum(1 for l in lutas if l.vencedor_id is not None and l.vencedor_id != atleta_id)

        historico.append({
            "evento_id": evento.codevent if evento else None,
            "evento_nome": evento.evento if evento else "Desconhecido",
            "evento_data": evento.data_inicio if evento else None,
            "evento_local": evento.local if evento else None,
            "categoria_nome": categoria.nome_categoria or categoria.descricao if categoria else "Desconhecida",
            "status_inscricao": insc.status,
            "desempenho": {
                "total_lutas": len(lutas),
                "vitorias": vitorias,
                "derrotas": derrotas
            }
        })

    return historico


@router.get("/{atleta_id}/lutas")
def obter_lutas_atleta(atleta_id: int, db: Session = Depends(get_db)):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    partidas = db.query(models.Partida).filter(
        (models.Partida.atleta_1_id == atleta_id) | (models.Partida.atleta_2_id == atleta_id)
    ).order_by(models.Partida.codpartida.desc()).all()

    resultado_lutas = []
    total_vitorias = 0
    total_derrotas = 0
    vitorias_ippon = 0

    import json
    for p in partidas:
        evento = db.query(models.Evento).filter(models.Evento.codevent == p.evento_id).first()
        categoria = db.query(models.Categoria).filter(models.Categoria.codcat == p.categoria_id).first()

        is_atleta_1 = (p.atleta_1_id == atleta_id)
        oponente_id = p.atleta_2_id if is_atleta_1 else p.atleta_1_id
        oponente = db.query(models.Atleta).filter(models.Atleta.codatl == oponente_id).first() if oponente_id else None
        oponente_entidade = db.query(models.Entidade).filter(models.Entidade.codenti == oponente.entidade_id).first() if (oponente and oponente.entidade_id) else None

        canto = "VERMELHO (AKA)" if is_atleta_1 else "BRANCO (SHIRO)"

        status_luta = "EM_ABERTO"
        if p.vencedor_id:
            if p.vencedor_id == atleta_id:
                status_luta = "VITORIA"
                total_vitorias += 1
                if p.observacoes_arbitro and ("IPPON" in p.observacoes_arbitro.upper()):
                    vitorias_ippon += 1
            else:
                status_luta = "DERROTA"
                total_derrotas += 1

        historico_minutos = []
        if p.historico_pontos:
            try:
                historico_minutos = json.loads(p.historico_pontos)
            except Exception:
                pass

        resultado_lutas.append({
            "partida_id": p.codpartida,
            "numero_luta": p.codpartida,
            "evento_id": p.evento_id,
            "evento_nome": evento.evento if evento else "Torneio Kudow",
            "evento_data": evento.data_inicio if evento else None,
            "evento_local": evento.local if evento else None,
            "categoria_id": p.categoria_id,
            "categoria_nome": categoria.nome_categoria or categoria.descricao if categoria else "Geral",
            "fase": p.fase or "Confronto Eliminatório",
            "status_luta": status_luta,
            "canto": canto,
            "vencedor_id": p.vencedor_id,
            "oponente": {
                "id": oponente.codatl if oponente else None,
                "nome": oponente.nome if oponente else "Aguardando Oponente / Bye",
                "faixa": oponente.faixa if oponente else "Geral",
                "estado": oponente.estado if oponente else "SP",
                "entidade": oponente_entidade.nome if oponente_entidade else "Federação"
            },
            "observacoes_arbitro": p.observacoes_arbitro,
            "historico_pontos": historico_minutos
        })

    total_lutas = total_vitorias + total_derrotas
    taxa_vitoria = round((total_vitorias / total_lutas * 100), 1) if total_lutas > 0 else 0.0

    return {
        "estatisticas": {
            "total_lutas": len(partidas),
            "lutas_finalizadas": total_lutas,
            "vitorias": total_vitorias,
            "derrotas": total_derrotas,
            "vitorias_ippon": vitorias_ippon,
            "taxa_vitoria": taxa_vitoria
        },
        "lutas": resultado_lutas
    }


@router.put("/{atleta_id}", response_model=schemas.AtletaResponse)
def atualizar_atleta(
    atleta_id: int,
    atleta_atualizado: schemas.AtletaUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    update_fields = atleta_atualizado.model_dump(exclude_unset=True)

    if current_user.tipo_usuario == 'ATLETA':
        update_fields.pop("entidade_id", None)
        if atleta.cpf:
            update_fields.pop("cpf", None)
    elif current_user.tipo_usuario == 'ENTIDADE':
        if "entidade_id" in update_fields and update_fields["entidade_id"] != current_user.entidade_id:
            raise HTTPException(status_code=403, detail="Sua entidade não pode transferir o atleta para outra entidade.")

    if "cpf" in update_fields and update_fields["cpf"]:
        cpf_norm = normalize_cpf(update_fields["cpf"])
        cpf_digits = re.sub(r"\D", "", cpf_norm or "")
        update_fields["cpf"] = cpf_norm
        if cpf_norm != atleta.cpf:
            atleta_existente = db.query(models.Atleta).filter(
                models.Atleta.codatl != atleta_id,
                (models.Atleta.cpf == cpf_norm) | (models.Atleta.cpf == cpf_digits)
            ).first()
            if atleta_existente:
                raise HTTPException(status_code=400, detail="CPF já cadastrado para outro atleta")

    for key, value in update_fields.items():
        setattr(atleta, key, value)

    db.commit()
    db.refresh(atleta)
    return atleta


@router.delete("/{atleta_id}", status_code=status.HTTP_204_NO_CONTENT)
def deletar_atleta(
    atleta_id: int,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=False)

    db.delete(atleta)
    db.commit()
    return None


class BloqueioRequest(BaseModel):
    motivo_bloqueio: str
    bloqueado_por_id: int


@router.post("/{atleta_id}/bloquear", response_model=schemas.AtletaResponse)
def bloquear_atleta(
    atleta_id: int,
    request: BloqueioRequest,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario not in ['MASTER', 'ENTIDADE']:
        raise HTTPException(status_code=403, detail="Apenas entidades ou administradores podem bloquear atletas.")

    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    if current_user.tipo_usuario == 'ENTIDADE':
        entidade_atleta = db.query(models.Entidade).filter(models.Entidade.codenti == atleta.entidade_id).first() if atleta.entidade_id else None
        is_propria_ou_filiada = (
            atleta.entidade_id == current_user.entidade_id or
            (entidade_atleta and entidade_atleta.entidade_pai_id == current_user.entidade_id)
        )
        if not is_propria_ou_filiada:
            raise HTTPException(status_code=403, detail="Sua entidade só pode bloquear atletas filiados diretamente a ela ou às suas academias subordinadas.")
        bloqueador_id = current_user.entidade_id
    else:
        bloqueador_id = request.bloqueado_por_id

    entidade_bloqueadora = db.query(models.Entidade).filter(models.Entidade.codenti == bloqueador_id).first()
    if not entidade_bloqueadora:
        raise HTTPException(status_code=404, detail="Entidade bloqueadora informada não existe")

    atleta.status_bloqueio = True
    atleta.motivo_bloqueio = request.motivo_bloqueio
    atleta.bloqueado_por_id = bloqueador_id

    db.commit()
    db.refresh(atleta)
    return atleta


@router.post("/{atleta_id}/desbloquear", response_model=schemas.AtletaResponse)
def desbloquear_atleta(
    atleta_id: int,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario not in ['MASTER', 'ENTIDADE']:
        raise HTTPException(status_code=403, detail="Apenas entidades ou administradores podem desbloquear atletas.")

    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    if current_user.tipo_usuario == 'ENTIDADE':
        bloqueado_por_outra = atleta.bloqueado_por_id is not None and atleta.bloqueado_por_id != current_user.entidade_id
        if bloqueado_por_outra or (atleta.bloqueado_por_id is None and atleta.entidade_id != current_user.entidade_id):
            raise HTTPException(status_code=403, detail="Sua entidade não possui permissão para remover este bloqueio.")

    atleta.status_bloqueio = False
    atleta.motivo_bloqueio = None
    atleta.bloqueado_por_id = None

    db.commit()
    db.refresh(atleta)
    return atleta


@router.post("/{atleta_id}/documento")
def upload_documento(
    atleta_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    ALLOWED_DOC_EXT = ['.pdf', '.png', '.jpg', '.jpeg', '.webp']
    ext = os.path.splitext(os.path.basename(file.filename or ""))[1].lower()
    if ext not in ALLOWED_DOC_EXT:
        raise HTTPException(status_code=400, detail="Formato de documento não permitido. Envie PDF, PNG, JPG ou WEBP.")

    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="O arquivo excede o tamanho máximo permitido de 5 MB.")

    if ext == '.pdf':
        validate_pdf_bytes(content)
        sanitized_bytes = content
    else:
        sanitized_bytes = validate_and_reencode_image(content, ext)

    os.makedirs(DOCS_DIR, exist_ok=True)
    safe_name = f"doc_{atleta_id}_{uuid.uuid4().hex[:8]}{ext}"
    file_path = os.path.join(DOCS_DIR, safe_name)
    rel_path = f"/atletas/{atleta_id}/documento/{safe_name}"
    with open(file_path, "wb") as buffer:
        buffer.write(sanitized_bytes)

    return {"filename": safe_name, "path": rel_path, "mensagem": "Documento enviado com sucesso"}


@router.get("/{atleta_id}/documento/{filename}")
def download_documento(
    atleta_id: int,
    filename: str,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")
    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    if not re.fullmatch(rf"doc_{atleta_id}_[0-9a-f]{{8}}\.(pdf|png|jpg|jpeg|webp)", filename):
        raise HTTPException(status_code=404, detail="Documento não encontrado")

    base_dir = os.path.abspath(DOCS_DIR)
    full_path = os.path.abspath(os.path.join(base_dir, filename))
    try:
        in_dir = os.path.commonpath([base_dir, full_path]) == base_dir
    except ValueError:
        in_dir = False
    if not in_dir or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Documento não encontrado")
    return FileResponse(full_path)


@router.post("/{atleta_id}/foto", response_model=schemas.AtletaResponse)
def upload_foto(
    atleta_id: int,
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    ALLOWED_EXTENSIONS = ['.png', '.jpg', '.jpeg', '.webp']
    file_extension = os.path.splitext(os.path.basename(file.filename or ""))[1].lower()
    if file_extension not in ALLOWED_EXTENSIONS:
        raise HTTPException(
            status_code=400,
            detail=f"Formato de imagem inválido ({file_extension}). Formatos permitidos: PNG, JPG, JPEG, WEBP."
        )

    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="A imagem excede o tamanho máximo permitido de 5 MB.")

    sanitized_bytes = validate_and_reencode_image(content, file_extension)

    for old_ext in ALLOWED_EXTENSIONS:
        old_file = os.path.join(MEDIA_DIR, f"foto_{atleta_id}{old_ext}")
        if old_ext != file_extension and os.path.exists(old_file):
            try:
                os.remove(old_file)
            except Exception:
                pass

    file_path = os.path.join(MEDIA_DIR, f"foto_{atleta_id}{file_extension}")
    rel_path = f"media/atletas/foto_{atleta_id}{file_extension}"
    with open(file_path, "wb") as buffer:
        buffer.write(sanitized_bytes)

    atleta.foto = rel_path
    db.commit()
    db.refresh(atleta)
    return atleta


@router.get("/{atleta_id}/certificados", response_model=list[schemas.CertificadoResponse])
def listar_certificados(
    atleta_id: int,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)
    return db.query(models.CertificadoAtleta).filter(models.CertificadoAtleta.atleta_id == atleta_id).all()


@router.get("/{atleta_id}/certificados/{cert_id}/arquivo")
def download_certificado(
    atleta_id: int,
    cert_id: int,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")
    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    certificado = db.query(models.CertificadoAtleta).filter(
        models.CertificadoAtleta.id == cert_id,
        models.CertificadoAtleta.atleta_id == atleta_id
    ).first()
    if not certificado:
        raise HTTPException(status_code=404, detail="Certificado não encontrado")

    rel = (certificado.arquivo_caminho or "").lstrip("/")
    full_path = os.path.abspath(os.path.join(BACKEND_DIR, rel))
    allowed_dirs = [os.path.abspath(CERTIFICADOS_DIR), os.path.abspath(LEGACY_CERTIFICADOS_DIR)]
    in_allowed = False
    for d in allowed_dirs:
        try:
            if os.path.commonpath([d, full_path]) == d:
                in_allowed = True
                break
        except ValueError:
            continue
    if not in_allowed or not os.path.isfile(full_path):
        raise HTTPException(status_code=404, detail="Arquivo do certificado não encontrado")
    return FileResponse(full_path, media_type="application/pdf")


@router.post("/{atleta_id}/certificados", response_model=schemas.CertificadoResponse, status_code=status.HTTP_201_CREATED)
def upload_certificado(
    atleta_id: int,
    data_certificado: date = Form(...),
    descricao: str = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    ext = os.path.splitext(os.path.basename(file.filename or ""))[1].lower()
    if ext != '.pdf':
        raise HTTPException(status_code=400, detail="Apenas arquivos PDF são permitidos para certificados.")

    content = file.file.read(MAX_UPLOAD_BYTES + 1)
    if len(content) > MAX_UPLOAD_BYTES:
        raise HTTPException(status_code=413, detail="O certificado PDF excede o tamanho máximo permitido de 5 MB.")

    validate_pdf_bytes(content)

    os.makedirs(CERTIFICADOS_DIR, exist_ok=True)
    safe_filename = f"cert_{atleta_id}_{uuid.uuid4().hex[:8]}.pdf"
    file_path = os.path.join(CERTIFICADOS_DIR, safe_filename)
    rel_path = f"private_media/certificados/{safe_filename}"

    with open(file_path, "wb") as buffer:
        buffer.write(content)

    novo_certificado = models.CertificadoAtleta(
        atleta_id=atleta_id,
        data_certificado=data_certificado,
        descricao=descricao[:200],
        arquivo_caminho=rel_path
    )

    db.add(novo_certificado)
    db.commit()
    db.refresh(novo_certificado)

    return novo_certificado


@router.delete("/{atleta_id}/certificados/{cert_id}", status_code=status.HTTP_204_NO_CONTENT)
def deletar_certificado(
    atleta_id: int,
    cert_id: int,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    atleta = db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first()
    if not atleta:
        raise HTTPException(status_code=404, detail="Atleta não encontrado")

    _verificar_permissao_escrita_atleta(atleta, current_user, permitir_atleta=True)

    certificado = db.query(models.CertificadoAtleta).filter(
        models.CertificadoAtleta.id == cert_id,
        models.CertificadoAtleta.atleta_id == atleta_id
    ).first()

    if not certificado:
        raise HTTPException(status_code=404, detail="Certificado não encontrado")

    try:
        full_cert_path = os.path.abspath(os.path.join(BACKEND_DIR, certificado.arquivo_caminho.lstrip("/")))
        allowed_dirs = [os.path.abspath(CERTIFICADOS_DIR), os.path.abspath(LEGACY_CERTIFICADOS_DIR)]
        if any(os.path.commonpath([d, full_cert_path]) == d for d in allowed_dirs) and os.path.exists(full_cert_path):
            os.remove(full_cert_path)
    except Exception as e:
        print(f"Erro ao deletar arquivo {certificado.arquivo_caminho}: {e}")

    db.delete(certificado)
    db.commit()
    return None
