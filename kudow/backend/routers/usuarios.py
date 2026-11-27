from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func
from sqlalchemy.orm import Session
import models
import schemas
from database import get_db
from dependencies import get_current_user, get_current_user_allow_password_change
from security import get_password_hash, verify_password

router = APIRouter(
    prefix="/usuarios",
    tags=["Usuários"],
)


def _validate_vinculos(db: Session, entidade_id: int | None, atleta_id: int | None, colaborador_id: int | None):
    if entidade_id is not None:
        if not db.query(models.Entidade).filter(models.Entidade.codenti == entidade_id).first():
            raise HTTPException(status_code=404, detail="Entidade vinculada não encontrada.")
    if atleta_id is not None:
        if not db.query(models.Atleta).filter(models.Atleta.codatl == atleta_id).first():
            raise HTTPException(status_code=404, detail="Atleta vinculado não encontrado.")
    if colaborador_id is not None:
        if not db.query(models.Colaborador).filter(models.Colaborador.codcola == colaborador_id).first():
            raise HTTPException(status_code=404, detail="Colaborador vinculado não encontrado.")


@router.get("/me", response_model=schemas.UsuarioResponse)
def read_users_me(
    current_user: models.Usuario = Depends(get_current_user_allow_password_change),
    db: Session = Depends(get_db)
):
    if current_user.entidade_id:
        entidade = db.query(models.Entidade).filter(models.Entidade.codenti == current_user.entidade_id).first()
        if entidade:
            current_user.logo_entidade = entidade.logo
    return current_user


@router.put("/me", response_model=schemas.UsuarioResponse)
def update_users_me(
    usuario_update: schemas.UsuarioUpdate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user_allow_password_change)
):
    is_forced_change = bool(getattr(current_user, "deve_mudar_senha", False))
    if is_forced_change and usuario_update.email is not None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Conclua a alteração obrigatória de senha antes de alterar seu e-mail."
        )

    alterando_credenciais = bool(usuario_update.email or usuario_update.password)
    if not is_forced_change and alterando_credenciais:
        if not usuario_update.current_password or not verify_password(usuario_update.current_password, current_user.hashed_password):
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Senha atual obrigatória ou incorreta para atualizar seus dados de acesso."
            )

    revoke_tokens = False
    if usuario_update.email:
        email_norm = usuario_update.email.strip().lower()
        db_user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
        if db_user and db_user.id != current_user.id:
            raise HTTPException(status_code=400, detail="Este e-mail já está sendo usado por outro usuário.")
        if current_user.email != email_norm:
            revoke_tokens = True
        current_user.email = email_norm

    if usuario_update.password:
        current_user.hashed_password = get_password_hash(usuario_update.password)
        current_user.deve_mudar_senha = False
        revoke_tokens = True

    if revoke_tokens:
        current_user.token_version = int(getattr(current_user, "token_version", 0) or 0) + 1
        current_user.refresh_jti = None

    db.commit()
    db.refresh(current_user)
    return current_user


@router.get("/", response_model=list[schemas.UsuarioResponse])
def list_usuarios(
    skip: int = Query(0, ge=0),
    limit: int = Query(100, ge=1, le=500),
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario != "MASTER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso permitido apenas para administradores master."
        )
    return db.query(models.Usuario).offset(skip).limit(limit).all()


@router.post("/", response_model=schemas.UsuarioResponse, status_code=status.HTTP_201_CREATED)
def create_usuario(
    usuario: schemas.UsuarioCreate,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario != "MASTER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso permitido apenas para administradores master."
        )

    email_norm = usuario.email.strip().lower()
    db_user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
    if db_user:
        raise HTTPException(status_code=400, detail="Este e-mail já está cadastrado.")

    _validate_vinculos(db, usuario.entidade_id, usuario.atleta_id, usuario.colaborador_id)

    hashed_password = get_password_hash(usuario.password)
    novo_usuario = models.Usuario(
        email=email_norm,
        nome=usuario.nome.strip(),
        hashed_password=hashed_password,
        tipo_usuario=usuario.tipo_usuario,
        entidade_id=usuario.entidade_id,
        atleta_id=usuario.atleta_id,
        colaborador_id=usuario.colaborador_id,
        deve_mudar_senha=False,
        token_version=0,
    )
    db.add(novo_usuario)
    db.commit()
    db.refresh(novo_usuario)
    return novo_usuario


@router.put("/{usuario_id}", response_model=schemas.UsuarioResponse)
def update_usuario(
    usuario_id: int,
    usuario_update: schemas.UsuarioUpdateMaster,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario != "MASTER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso permitido apenas para administradores master."
        )

    db_user = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    revoke_tokens = False

    if usuario_update.email:
        email_norm = usuario_update.email.strip().lower()
        email_check = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
        if email_check and email_check.id != usuario_id:
            raise HTTPException(status_code=400, detail="Este e-mail já está sendo usado por outro usuário.")
        if db_user.email != email_norm:
            revoke_tokens = True
        db_user.email = email_norm

    if usuario_update.nome is not None:
        db_user.nome = usuario_update.nome.strip()

    if usuario_update.tipo_usuario is not None and usuario_update.tipo_usuario != db_user.tipo_usuario:
        db_user.tipo_usuario = usuario_update.tipo_usuario
        revoke_tokens = True

    if usuario_update.password:
        db_user.hashed_password = get_password_hash(usuario_update.password)
        revoke_tokens = True

    update_data = usuario_update.model_dump(exclude_unset=True)
    _validate_vinculos(
        db,
        update_data.get("entidade_id"),
        update_data.get("atleta_id"),
        update_data.get("colaborador_id"),
    )

    if "entidade_id" in update_data:
        db_user.entidade_id = update_data["entidade_id"]
        revoke_tokens = True
    if "atleta_id" in update_data:
        db_user.atleta_id = update_data["atleta_id"]
        revoke_tokens = True
    if "colaborador_id" in update_data:
        db_user.colaborador_id = update_data["colaborador_id"]
        revoke_tokens = True

    if revoke_tokens:
        db_user.token_version = int(getattr(db_user, "token_version", 0) or 0) + 1
        db_user.refresh_jti = None

    try:
        db.commit()
    except Exception:
        db.rollback()
        raise HTTPException(
            status_code=400,
            detail="Erro ao atualizar usuário. Certifique-se de que as restrições de vínculos ou e-mail único estão corretas."
        )

    db.refresh(db_user)
    return db_user


@router.delete("/{usuario_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_usuario(
    usuario_id: int,
    db: Session = Depends(get_db),
    current_user: models.Usuario = Depends(get_current_user)
):
    if current_user.tipo_usuario != "MASTER":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acesso permitido apenas para administradores master."
        )

    if current_user.id == usuario_id:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Um administrador master não pode excluir a si mesmo."
        )

    db_user = db.query(models.Usuario).filter(models.Usuario.id == usuario_id).first()
    if not db_user:
        raise HTTPException(status_code=404, detail="Usuário não encontrado.")

    db.delete(db_user)
    db.commit()
    return None
