from fastapi import Depends, HTTPException, status
from fastapi.security import OAuth2PasswordBearer
from sqlalchemy import func
from sqlalchemy.orm import Session
import models
from database import get_db
from security import decode_token

oauth2_scheme = OAuth2PasswordBearer(tokenUrl="auth/login")
oauth2_scheme_optional = OAuth2PasswordBearer(tokenUrl="auth/login", auto_error=False)


def _resolve_user_from_access_token(token: str, db: Session) -> models.Usuario | None:
    payload = decode_token(token)
    if not payload or payload.get("type") != "access" or not payload.get("email"):
        return None

    email_norm = str(payload.get("email")).strip().lower()
    user = db.query(models.Usuario).filter(func.lower(models.Usuario.email) == email_norm).first()
    if user is None:
        return None

    token_tv = payload.get("tv", 0)
    if getattr(user, "token_version", 0) != token_tv:
        return None
    return user


def get_current_user_allow_password_change(
    token: str = Depends(oauth2_scheme),
    db: Session = Depends(get_db)
) -> models.Usuario:
    user = _resolve_user_from_access_token(token, db)
    if user is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Não foi possível validar as credenciais",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def get_current_user(
    user: models.Usuario = Depends(get_current_user_allow_password_change)
) -> models.Usuario:
    if getattr(user, "deve_mudar_senha", False):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Troca obrigatória de senha pendente. Atualize sua senha em PUT /usuarios/me antes de continuar."
        )
    return user


def get_optional_current_user(
    token: str = Depends(oauth2_scheme_optional),
    db: Session = Depends(get_db)
) -> models.Usuario | None:
    if not token:
        return None
    user = _resolve_user_from_access_token(token, db)
    if user is None or getattr(user, "deve_mudar_senha", False):
        return None
    return user
