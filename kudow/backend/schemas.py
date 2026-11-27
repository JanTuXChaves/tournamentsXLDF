from datetime import date, datetime
from decimal import Decimal
from typing import Literal, Optional
from pydantic import BaseModel, EmailStr, Field, field_validator, model_validator

VALID_USER_ROLES = {"MASTER", "ENTIDADE", "ATLETA", "ARBITRO"}


def validate_password_strength(password: str) -> str:
    if not isinstance(password, str) or len(password) < 8:
        raise ValueError("A senha deve possuir no mínimo 8 caracteres.")
    if len(password.encode("utf-8")) > 72:
        raise ValueError("A senha não pode ultrapassar 72 bytes.")
    return password


def validate_safe_http_url(url: Optional[str]) -> Optional[str]:
    if url is None:
        return None
    cleaned = url.strip()
    if not cleaned:
        return None
    lower = cleaned.lower()
    if not (lower.startswith("https://") or lower.startswith("http://")):
        raise ValueError("URL inválida. Utilize apenas links http:// ou https://.")
    return cleaned


class Token(BaseModel):
    access_token: str
    token_type: str
    refresh_token: Optional[str] = None


class RefreshTokenRequest(BaseModel):
    refresh_token: str


class TokenData(BaseModel):
    email: str | None = None
    tipo_usuario: str | None = None


class UsuarioBase(BaseModel):
    email: EmailStr
    nome: str = Field(min_length=2, max_length=150)
    tipo_usuario: str


class UsuarioCreate(UsuarioBase):
    password: str
    entidade_id: Optional[int] = None
    atleta_id: Optional[int] = None
    colaborador_id: Optional[int] = None

    @field_validator("tipo_usuario")
    @classmethod
    def check_tipo_usuario(cls, v: str) -> str:
        val = v.strip().upper()
        if val not in VALID_USER_ROLES:
            raise ValueError(f"Perfil inválido. Valores permitidos: {', '.join(sorted(VALID_USER_ROLES))}")
        return val

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        return validate_password_strength(v)

    @model_validator(mode='after')
    def check_vinculo(self):
        if self.tipo_usuario == 'MASTER':
            return self
        if not self.entidade_id and not self.atleta_id and not self.colaborador_id:
            raise ValueError('Todo usuário deve obrigatoriamente estar vinculado a uma entidade, a um atleta ou a um colaborador.')
        return self


class PublicRegisterRequest(BaseModel):
    """Schema seguro para auto-cadastro público (cria perfil e login atomicamente)."""
    email: EmailStr
    nome: str = Field(min_length=2, max_length=150)
    password: str
    tipo_usuario: Literal["ATLETA", "ENTIDADE"]
    # Campos para ATLETA
    cpf: Optional[str] = Field(default=None, max_length=14)
    sexo: Optional[str] = "MASCULINO"
    faixa: Optional[str] = Field(default=None, max_length=50)
    peso: Optional[Decimal] = Field(default=None, gt=0, le=400)
    data_nascimento: Optional[date] = None
    estado: Optional[str] = Field(default=None, max_length=2)
    # Campos para ENTIDADE
    telefone: Optional[str] = Field(default=None, max_length=20)
    respon: Optional[str] = Field(default=None, max_length=150)
    ender: Optional[str] = Field(default=None, max_length=255)

    @field_validator("password")
    @classmethod
    def check_password(cls, v: str) -> str:
        return validate_password_strength(v)


class UsuarioUpdate(BaseModel):
    email: Optional[EmailStr] = None
    password: Optional[str] = None
    current_password: Optional[str] = None

    @field_validator("password")
    @classmethod
    def check_password(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        return validate_password_strength(v)


class UsuarioUpdateMaster(BaseModel):
    email: Optional[EmailStr] = None
    nome: Optional[str] = Field(default=None, min_length=2, max_length=150)
    tipo_usuario: Optional[str] = None
    password: Optional[str] = None
    entidade_id: Optional[int] = None
    atleta_id: Optional[int] = None
    colaborador_id: Optional[int] = None

    @field_validator("tipo_usuario")
    @classmethod
    def check_tipo_usuario(cls, v: Optional[str]) -> Optional[str]:
        if v is None:
            return v
        val = v.strip().upper()
        if val not in VALID_USER_ROLES:
            raise ValueError(f"Perfil inválido. Valores permitidos: {', '.join(sorted(VALID_USER_ROLES))}")
        return val

    @field_validator("password")
    @classmethod
    def check_password(cls, v: Optional[str]) -> Optional[str]:
        if v is None or v == "":
            return None
        return validate_password_strength(v)


class UsuarioResponse(UsuarioBase):
    id: int
    entidade_id: Optional[int] = None
    atleta_id: Optional[int] = None
    colaborador_id: Optional[int] = None
    logo_entidade: Optional[str] = None
    access_token: Optional[str] = None

    class Config:
        from_attributes = True


class EventoBase(BaseModel):
    evento: str = Field(min_length=2, max_length=200)
    data_inicio: Optional[date] = None
    data_fim: Optional[date] = None
    data_inicio_inscricao: Optional[date] = None
    data_fim_inscricao: Optional[date] = None
    local: Optional[str] = Field(default=None, max_length=200)
    obs: Optional[str] = None
    premiacao_dinheiro: Optional[Decimal] = Field(default=None, ge=0)
    valor_inscricao: Optional[Decimal] = Field(default=Decimal("80.00"), ge=0)


class EventoCreate(EventoBase):
    pass


class EventoResponse(EventoBase):
    codevent: int
    entidade_responsavel_id: Optional[int] = None

    class Config:
        from_attributes = True


class CategoriaBase(BaseModel):
    descricao: str = Field(min_length=1, max_length=100)
    nome_categoria: Optional[str] = Field(default=None, max_length=100)
    classificacao: Optional[str] = Field(default=None, max_length=100)
    sexo: Optional[str] = Field(default=None, max_length=20)
    idade_minima: Optional[int] = Field(default=None, ge=0, le=120)
    idade_maxima: Optional[int] = Field(default=None, ge=0, le=120)
    peso_minimo: Optional[Decimal] = Field(default=None, ge=0, le=400)
    peso_maximo: Optional[Decimal] = Field(default=None, ge=0, le=400)

    @model_validator(mode='before')
    @classmethod
    def populate_alias_fields(cls, data):
        if isinstance(data, dict):
            if 'idade_min' in data and 'idade_minima' not in data:
                data['idade_minima'] = data['idade_min']
            if 'idade_max' in data and 'idade_maxima' not in data:
                data['idade_maxima'] = data['idade_max']
            if 'peso_min' in data and 'peso_minimo' not in data:
                data['peso_minimo'] = data['peso_min']
            if 'peso_max' in data and 'peso_maximo' not in data:
                data['peso_maximo'] = data['peso_max']
        return data


class CategoriaCreate(CategoriaBase):
    pass


class CategoriaResponse(CategoriaBase):
    codcat: int

    class Config:
        from_attributes = True


class AtletaBase(BaseModel):
    nome: str = Field(min_length=2, max_length=150)
    entidade_id: Optional[int] = None
    sexo: Optional[str] = Field(default=None, max_length=20)
    data_nascimento: Optional[date] = None
    cpf: Optional[str] = Field(default=None, max_length=14)
    altura: Optional[Decimal] = Field(default=None, gt=0, le=3)
    peso: Optional[Decimal] = Field(default=None, gt=0, le=400)
    faixa: Optional[str] = Field(default=None, max_length=50)
    categoria: Optional[int] = None
    descricao_cat: Optional[str] = Field(default=None, max_length=200)
    foto: Optional[str] = Field(default=None, max_length=500)
    telefone: Optional[str] = Field(default=None, max_length=20)
    endereco: Optional[str] = Field(default=None, max_length=255)
    estado: Optional[str] = Field(default=None, max_length=2)


class AtletaCreate(AtletaBase):
    email: Optional[EmailStr] = None


class AtletaUpdate(BaseModel):
    nome: Optional[str] = Field(default=None, min_length=2, max_length=150)
    entidade_id: Optional[int] = None
    sexo: Optional[str] = Field(default=None, max_length=20)
    data_nascimento: Optional[date] = None
    cpf: Optional[str] = Field(default=None, max_length=14)
    altura: Optional[Decimal] = Field(default=None, gt=0, le=3)
    peso: Optional[Decimal] = Field(default=None, gt=0, le=400)
    faixa: Optional[str] = Field(default=None, max_length=50)
    categoria: Optional[int] = None
    descricao_cat: Optional[str] = Field(default=None, max_length=200)
    telefone: Optional[str] = Field(default=None, max_length=20)
    endereco: Optional[str] = Field(default=None, max_length=255)
    estado: Optional[str] = Field(default=None, max_length=2)


class AtletaResponse(AtletaBase):
    codatl: int
    status_bloqueio: bool = False
    motivo_bloqueio: Optional[str] = None
    bloqueado_por_id: Optional[int] = None

    class Config:
        from_attributes = True


class CertificadoBase(BaseModel):
    data_certificado: date
    descricao: str = Field(min_length=1, max_length=200)


class CertificadoCreate(CertificadoBase):
    pass


class CertificadoResponse(CertificadoBase):
    id: int
    atleta_id: int
    arquivo_caminho: str

    class Config:
        from_attributes = True


class EntidadeBase(BaseModel):
    nome: str = Field(min_length=2, max_length=150)
    ender: Optional[str] = Field(default=None, max_length=255)
    respon: Optional[str] = Field(default=None, max_length=150)
    telefone: Optional[str] = Field(default=None, max_length=20)
    anuidade: Optional[str] = Field(default=None, max_length=50)
    status: Optional[str] = Field(default=None, max_length=50)
    tipo_entidade: Optional[str] = Field(default=None, max_length=50)
    estado: Optional[str] = Field(default=None, max_length=2)
    entidade_pai_id: Optional[int] = None
    locais_treino: Optional[str] = None
    logo: Optional[str] = Field(default=None, max_length=500)


class EntidadeCreate(EntidadeBase):
    pass


class EntidadeSelfUpdate(BaseModel):
    """Campos permitidos para auto-edição pela própria entidade (sem escalação de tipo/status/hierarquia)."""
    nome: Optional[str] = Field(default=None, min_length=2, max_length=150)
    ender: Optional[str] = Field(default=None, max_length=255)
    respon: Optional[str] = Field(default=None, max_length=150)
    telefone: Optional[str] = Field(default=None, max_length=20)
    estado: Optional[str] = Field(default=None, max_length=2)
    locais_treino: Optional[str] = None


class EntidadeResponse(EntidadeBase):
    codenti: int

    class Config:
        from_attributes = True


class InscricaoBase(BaseModel):
    atleta_id: int
    categoria_id: int


class InscricaoCreate(InscricaoBase):
    pass


class InscricaoResponse(InscricaoBase):
    codinsc: int
    evento_id: int
    status: str

    class Config:
        from_attributes = True


class PartidaBase(BaseModel):
    evento_id: int
    categoria_id: int
    atleta_1_id: Optional[int] = None
    atleta_2_id: Optional[int] = None
    vencedor_id: Optional[int] = None
    fase: Optional[str] = None
    proxima_partida_id: Optional[int] = None


class PartidaCreate(PartidaBase):
    pass


class PartidaResponse(PartidaBase):
    codpartida: int

    class Config:
        from_attributes = True


class PartidaDetailedResponse(PartidaBase):
    codpartida: int
    atleta_1_nome: Optional[str] = None
    atleta_1_sexo: Optional[str] = None
    atleta_1_peso: Optional[float] = None
    atleta_1_estado: Optional[str] = None
    atleta_1_entidade: Optional[str] = None
    atleta_2_nome: Optional[str] = None
    atleta_2_sexo: Optional[str] = None
    atleta_2_peso: Optional[float] = None
    atleta_2_estado: Optional[str] = None
    atleta_2_entidade: Optional[str] = None
    vencedor_nome: Optional[str] = None
    evento_nome: Optional[str] = None
    evento_entidade_responsavel_id: Optional[int] = None
    categoria_nome: Optional[str] = None
    numero_luta: Optional[int] = None
    observacoes_arbitro: Optional[str] = None
    historico_pontos: Optional[str] = None

    class Config:
        from_attributes = True


class ColaboradorBase(BaseModel):
    nome: str = Field(min_length=2, max_length=150)
    entidade: Optional[str] = Field(default=None, max_length=150)
    entidade_id: Optional[int] = None
    funcao: Optional[str] = Field(default=None, max_length=100)
    categoria_arbitro: Optional[str] = Field(default=None, max_length=150)


class ColaboradorCreate(ColaboradorBase):
    pass


class ColaboradorResponse(ColaboradorBase):
    codcola: int

    class Config:
        from_attributes = True


class ForgotPasswordRequest(BaseModel):
    email: EmailStr


class ResetPasswordRequest(BaseModel):
    email: EmailStr
    code: str = Field(min_length=6, max_length=10)
    new_password: str

    @field_validator("new_password")
    @classmethod
    def check_new_password(cls, v: str) -> str:
        return validate_password_strength(v)


class RankingAtletaResponse(BaseModel):
    id: int
    atleta_id: int
    atleta_nome: Optional[str] = None
    ano: int
    pontos: int
    vitorias: int
    derrotas: int
    ouros: int
    pratas: int
    bronzes: int

    class Config:
        from_attributes = True


class PlacarUpdate(BaseModel):
    pontos_atleta_1: int = Field(default=0, ge=0, le=99)
    pontos_atleta_2: int = Field(default=0, ge=0, le=99)
    punicoes_atleta_1: int = Field(default=0, ge=0, le=3)
    punicoes_atleta_2: int = Field(default=0, ge=0, le=3)
    tempo_restante_segundos: int = Field(default=180, ge=0, le=3600)
    status_partida: Literal["PRONTO", "EM_ANDAMENTO", "PAUSADO", "GOLDEN_SCORE", "TEMPO_ESGOTADO", "FINALIZADA"] = "EM_ANDAMENTO"
    observacoes_arbitro: Optional[str] = Field(default=None, max_length=5000)
    historico_pontos: Optional[str] = Field(default=None, max_length=50000)
