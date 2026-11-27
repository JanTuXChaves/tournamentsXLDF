import hmac
import os
import re
import secrets
from collections import defaultdict
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Request, status
from fastapi.security import OAuth2PasswordRequestForm
from sqlalchemy import func
from sqlalchemy.orm import Session

import models
import schemas
from database import get_db
from security import (
    ACCESS_TOKEN_EXPIRE_MINUTES,
    create_access_token,
    create_refresh_token,
    decode_token,
    get_password_hash,
    hash_reset_code,
    verify_password,
)

router = APIRouter(
    prefix="/auth",
    tags=["Autenticação"],
)

_login_failed_attempts: dict[str, list[datetime]] = defaultdict(list)
_login_ip_attempts: dict[str, list[datetime]] = defaultdict(list)
_reset_failed_attempts: dict[str, list[datetime]] = defaultdict(list)
_forgot_requests: dict[str, list[datetime]] = defaultdict(list)
_register_ip_attempts: dict[str, list[datetime]] = defaultdict(list)
_refresh_ip_attempts: dict[str, list[datetime]] = defaultdict(list)

MAX_LOGIN_ATTEMPTS = 10
MAX_LOGIN_ATTEMPTS_PER_IP = 40
LOGIN_WINDOW_MINUTES = 5
MAX_RESET_ATTEMPTS = 5
RESET_WINDOW_MINUTES = 15
MAX_FORGOT_PER_WINDOW = 5
MAX_REGISTER_PER_IP = 10
MAX_REFRESH_PER_IP = 30
MAX_TRACKED_KEYS = 5000


def _client_ip(request: Request) -> str:
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


def _prune_attempts(store: dict[str, list[datetime]], key: str, cutoff: datetime) -> list[datetime]:
    if len(store) > MAX_TRACKED_KEYS:
        for k in list(store.keys()):
            store[k] = [t for t in store[k] if t > cutoff]
            if not store[k]:
                store.pop(k, None)
    entries = [t for t in store.get(key, []) if t > cutoff]
    if entries:
        store[key] = entries
    else:
        store.pop(key, None)
    return entries


def _build_user_claims(user: models.Usuario, db: Session) -> dict:
    logo_entidade = None
    if getattr(user, "entidade_id", None) is not None:
        entidade = db.query(models.Entidade).filter(models.Entidade.codenti == user.entidade_id).first()
        if entidade:
            logo_entidade = entidade.logo

    return {
        "email": user.email,
        "tipo_usuario": user.tipo_usuario,
        "atleta_id": getattr(user, "atleta_id", None),
        "entidade_id": getattr(user, "entidade_id", None),
        "colaborador_id": getattr(user, "colaborador_id", None),
        "deve_mudar_senha": bool(getattr(user, "deve_mudar_senha", False)),
        "logo_entidade": logo_entidade,
        "tv": int(getattr(user, "token_version", 0) or 0),
    }


@router.post("/register", response_model=schemas.UsuarioResponse, status_code=status.HTTP_201_CREATED)
def register_user(http_request: Request, user: schemas.PublicRegisterRequest, db: Session = Depends(get_db)):
    client_ip = _client_ip(http_request)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=RESET_WINDOW_MINUTES)
    reg_attempts = _prune_attempts(_register_ip_attempts, client_ip, cutoff)
    if len(reg_attempts) >= MAX_REGISTER_PER_IP:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Muitas tentativas de cadastro a partir deste IP. Aguarde alguns minutos."
        )
    _register_ip_attempts[client_ip].append(now)

    email_norm = user.email.strip().lower()

    db_user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
    if db_user:
        raise HTTPException(status_code=400, detail="E-mail já cadastrado.")

    atleta_id_vinculo = None
    entidade_id_vinculo = None

    if user.tipo_usuario == "ATLETA":
        cpf_digits = re.sub(r"\D", "", user.cpf or "")
        if len(cpf_digits) != 11:
            raise HTTPException(status_code=400, detail="CPF válido com 11 dígitos é obrigatório para auto-cadastro de atleta.")
        cpf_fmt = f"{cpf_digits[:3]}.{cpf_digits[3:6]}.{cpf_digits[6:9]}-{cpf_digits[9:]}"

        atleta_existente = db.query(models.Atleta).filter(
            (models.Atleta.cpf == cpf_fmt) | (models.Atleta.cpf == cpf_digits)
        ).first()
        if atleta_existente:
            raise HTTPException(
                status_code=400,
                detail="CPF já cadastrado. Solicite o vínculo ou acesso diretamente à sua entidade/administração."
            )

        novo_atleta = models.Atleta(
            nome=user.nome.strip(),
            cpf=cpf_fmt,
            sexo=(user.sexo or "MASCULINO").strip().upper(),
            faixa=user.faixa.strip() if user.faixa else None,
            peso=user.peso,
            data_nascimento=user.data_nascimento,
            telefone=user.telefone,
            estado=user.estado.strip().upper() if user.estado else None,
            entidade_id=None,
        )
        db.add(novo_atleta)
        db.flush()
        atleta_id_vinculo = novo_atleta.codatl

    elif user.tipo_usuario == "ENTIDADE":
        nova_entidade = models.Entidade(
            nome=user.nome.strip(),
            telefone=user.telefone,
            respon=user.respon,
            ender=user.ender,
            estado=user.estado.strip().upper() if user.estado else None,
            tipo_entidade="ASSOCIACAO",
            status="PENDENTE_APROVACAO",
        )
        db.add(nova_entidade)
        db.flush()
        entidade_id_vinculo = nova_entidade.codenti

    hashed_password = get_password_hash(user.password)

    new_user = models.Usuario(
        email=email_norm,
        nome=user.nome.strip(),
        hashed_password=hashed_password,
        tipo_usuario=user.tipo_usuario,
        entidade_id=entidade_id_vinculo,
        atleta_id=atleta_id_vinculo,
        colaborador_id=None,
        deve_mudar_senha=False,
        token_version=0,
    )

    db.add(new_user)
    db.commit()
    db.refresh(new_user)

    access_token = create_access_token(data=_build_user_claims(new_user, db))

    return schemas.UsuarioResponse(
        id=new_user.id,
        email=new_user.email,
        nome=new_user.nome,
        tipo_usuario=new_user.tipo_usuario,
        entidade_id=new_user.entidade_id,
        atleta_id=new_user.atleta_id,
        colaborador_id=new_user.colaborador_id,
        logo_entidade=None,
        access_token=access_token,
    )


@router.post("/login", response_model=schemas.Token)
def login_for_access_token(
    request: Request,
    db: Session = Depends(get_db),
    form_data: OAuth2PasswordRequestForm = Depends()
):
    client_ip = _client_ip(request)
    email_key = form_data.username.strip().lower()
    combo_key = f"{client_ip}:{email_key}"

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=LOGIN_WINDOW_MINUTES)

    ip_attempts = _prune_attempts(_login_ip_attempts, client_ip, cutoff)
    combo_attempts = _prune_attempts(_login_failed_attempts, combo_key, cutoff)

    if len(ip_attempts) >= MAX_LOGIN_ATTEMPTS_PER_IP or len(combo_attempts) >= MAX_LOGIN_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Muitas tentativas de login falharam. Aguarde 5 minutos antes de tentar novamente."
        )

    user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_key).first()

    if not user or not verify_password(form_data.password, user.hashed_password):
        _login_ip_attempts[client_ip].append(now)
        _login_failed_attempts[combo_key].append(now)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Email ou senha incorretos",
            headers={"WWW-Authenticate": "Bearer"},
        )

    _login_failed_attempts.pop(combo_key, None)

    refresh_jti = secrets.token_hex(16)
    user.refresh_jti = refresh_jti
    db.commit()

    user_payload = _build_user_claims(user, db)
    access_token_expires = timedelta(minutes=ACCESS_TOKEN_EXPIRE_MINUTES)
    access_token = create_access_token(data=user_payload, expires_delta=access_token_expires)
    refresh_token = create_refresh_token(
        data={
            "email": user.email,
            "tipo_usuario": user.tipo_usuario,
            "tv": int(getattr(user, "token_version", 0) or 0),
        },
        jti=refresh_jti,
    )

    return {
        "access_token": access_token,
        "token_type": "bearer",
        "refresh_token": refresh_token
    }


@router.post("/refresh", response_model=schemas.Token)
def refresh_access_token(
    http_request: Request,
    request: schemas.RefreshTokenRequest,
    db: Session = Depends(get_db)
):
    client_ip = _client_ip(http_request)
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=LOGIN_WINDOW_MINUTES)
    ref_attempts = _prune_attempts(_refresh_ip_attempts, client_ip, cutoff)
    if len(ref_attempts) >= MAX_REFRESH_PER_IP:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Muitas solicitações de renovação de sessão. Aguarde alguns minutos."
        )
    _refresh_ip_attempts[client_ip].append(now)

    payload = decode_token(request.refresh_token)
    if not payload or payload.get("type") != "refresh":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token inválido ou expirado",
            headers={"WWW-Authenticate": "Bearer"},
        )

    email = str(payload.get("email") or "").strip().lower()
    user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Usuário associado ao token não existe mais"
        )

    if int(getattr(user, "token_version", 0) or 0) != payload.get("tv", 0):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sessão revogada. Faça login novamente."
        )

    stored_jti = getattr(user, "refresh_jti", None)
    token_jti = payload.get("jti")
    if not stored_jti or not isinstance(token_jti, str) or not hmac.compare_digest(stored_jti, token_jti):
        # Possível reutilização de refresh token antigo: revoga toda a sessão do usuário
        user.refresh_jti = None
        user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Refresh token já utilizado ou revogado. Faça login novamente."
        )

    new_refresh_jti = secrets.token_hex(16)
    user.refresh_jti = new_refresh_jti
    db.commit()

    user_payload = _build_user_claims(user, db)
    new_access_token = create_access_token(data=user_payload)
    new_refresh_token = create_refresh_token(
        data={
            "email": user.email,
            "tipo_usuario": user.tipo_usuario,
            "tv": int(getattr(user, "token_version", 0) or 0),
        },
        jti=new_refresh_jti,
    )

    return {
        "access_token": new_access_token,
        "token_type": "bearer",
        "refresh_token": new_refresh_token
    }


@router.post("/forgot-password")
def forgot_password(
    http_request: Request,
    request: schemas.ForgotPasswordRequest,
    db: Session = Depends(get_db)
):
    client_ip = _client_ip(http_request)
    email = request.email.strip().lower()
    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=RESET_WINDOW_MINUTES)

    ip_reqs = _prune_attempts(_forgot_requests, client_ip, cutoff)
    email_reqs = _prune_attempts(_forgot_requests, f"email:{email}", cutoff)
    if len(ip_reqs) >= MAX_FORGOT_PER_WINDOW * 3 or len(email_reqs) >= MAX_FORGOT_PER_WINDOW:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Muitas solicitações de recuperação. Aguarde alguns minutos."
        )
    _forgot_requests[client_ip].append(now)
    _forgot_requests[f"email:{email}"].append(now)

    user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email).first()
    if user:
        db.query(models.PasswordResetToken).filter(
            models.PasswordResetToken.email == email,
            models.PasswordResetToken.used == False
        ).update({"used": True})

        code = f"{secrets.randbelow(900000) + 100000}"
        expires_at = now + timedelta(minutes=15)

        reset_record = models.PasswordResetToken(
            email=email,
            code="*",
            code_hash=hash_reset_code(code),
            attempts=0,
            expires_at=expires_at,
            used=False
        )
        db.add(reset_record)
        db.commit()

        if os.getenv("ENVIRONMENT", "development").lower() != "production":
            print("\n" + "=" * 50)
            print(f"[DEV] CÓDIGO DE RECUPERAÇÃO PARA {email}: {code} (Válido por 15 min)")
            print("=" * 50 + "\n")

    return {
        "message": "Se o e-mail estiver cadastrado, um código de recuperação foi gerado."
    }


@router.post("/reset-password")
def reset_password(
    http_request: Request,
    request: schemas.ResetPasswordRequest,
    db: Session = Depends(get_db)
):
    client_ip = _client_ip(http_request)
    email = request.email.strip().lower()
    code = request.code.strip()
    new_password = request.new_password

    now = datetime.now(timezone.utc)
    cutoff = now - timedelta(minutes=RESET_WINDOW_MINUTES)
    combo_key = f"{client_ip}:{email}"
    failed = _prune_attempts(_reset_failed_attempts, combo_key, cutoff)

    if len(failed) >= MAX_RESET_ATTEMPTS:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Número máximo de tentativas excedido. Aguarde antes de tentar novamente."
        )

    token_record = db.query(models.PasswordResetToken).filter(
        models.PasswordResetToken.email == email,
        models.PasswordResetToken.used == False
    ).order_by(models.PasswordResetToken.id.desc()).first()

    if not token_record:
        _reset_failed_attempts[combo_key].append(now)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código de recuperação inválido ou inexistente."
        )

    exp = token_record.expires_at
    if exp.tzinfo is None:
        exp = exp.replace(tzinfo=timezone.utc)

    if exp < now:
        token_record.used = True
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código de recuperação expirou."
        )

    provided_hash = hash_reset_code(code)
    stored_hash = getattr(token_record, "code_hash", None)
    if stored_hash:
        code_matches = hmac.compare_digest(stored_hash, provided_hash)
    else:
        code_matches = bool(token_record.code and hmac.compare_digest(token_record.code, code))

    if not code_matches:
        _reset_failed_attempts[combo_key].append(now)
        token_record.attempts = int(getattr(token_record, "attempts", 0) or 0) + 1
        if token_record.attempts >= MAX_RESET_ATTEMPTS or len(_reset_failed_attempts[combo_key]) >= MAX_RESET_ATTEMPTS:
            token_record.used = True
            db.commit()
            raise HTTPException(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                detail="Número máximo de tentativas excedido. Solicite um novo código de recuperação."
            )
        db.commit()
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Código de recuperação inválido ou inexistente."
        )

    _reset_failed_attempts.pop(combo_key, None)

    user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email).first()
    if not user:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Usuário não encontrado"
        )

    user.hashed_password = get_password_hash(new_password)
    user.deve_mudar_senha = False
    user.token_version = int(getattr(user, "token_version", 0) or 0) + 1
    user.refresh_jti = None
    token_record.used = True
    db.commit()

    return {"message": "Senha redefinida com sucesso."}
