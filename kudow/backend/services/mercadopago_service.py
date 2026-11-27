import os
import re
from typing import Optional, Dict, Any
import requests
from sqlalchemy.orm import Session
import models
from security_utils import generate_qr_base64_png

try:
    from dotenv import load_dotenv
    load_dotenv(os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), ".env"))
except ImportError:
    pass

BASE_URL = "https://api.mercadopago.com/v1"


def _get_mp_access_token() -> str:
    return (os.getenv("MP_ACCESS_TOKEN") or os.getenv("MERCADO_PAGO_ACCESS_TOKEN") or "").strip()


def _is_production() -> bool:
    return os.getenv("ENVIRONMENT", "development").lower() == "production"


def _has_real_mp_token() -> bool:
    token_mp = _get_mp_access_token()
    return bool(token_mp and not token_mp.startswith("TEST_MOCK"))


def calcular_taxas(db: Session, valor_bruto: float, tipo_cobranca: str = "MENSALIDADE") -> Dict[str, float]:
    config = db.query(models.ConfiguracaoTaxas).first()
    if not config:
        taxa_pct = 5.00 if tipo_cobranca == "MENSALIDADE" else 8.00
        taxa_fixa = 0.00
    else:
        if tipo_cobranca == "MENSALIDADE":
            taxa_pct = float(config.taxa_mensalidade_pct)
            taxa_fixa = float(config.taxa_mensalidade_fixa)
        else:
            taxa_pct = float(config.taxa_inscricao_torneio_pct)
            taxa_fixa = float(config.taxa_inscricao_torneio_fixa)

    taxa_kudow = round((valor_bruto * (taxa_pct / 100.0)) + taxa_fixa, 2)
    valor_liquido = round(valor_bruto - taxa_kudow, 2)
    if valor_liquido < 0:
        valor_liquido = 0.0

    return {
        "valor_bruto": valor_bruto,
        "taxa_pct": taxa_pct,
        "taxa_kudow": taxa_kudow,
        "valor_liquido_entidade": valor_liquido
    }


def criar_pagamento_pix(
    valor: float,
    descricao: str,
    payer_email: str,
    payer_nome: str,
    payer_cpf: Optional[str] = None,
    notification_url: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    meta = metadata or {}
    if _has_real_mp_token():
        token_mp = _get_mp_access_token()
        headers = {
            "Authorization": f"Bearer {token_mp}",
            "Content-Type": "application/json",
            "X-Idempotency-Key": f"kudow_pix_{meta.get('tipo', 'PAY')}_{meta.get('id', 0)}_{int(valor*100)}"
        }

        cpf_clean = "".join(filter(str.isdigit, payer_cpf or "")) or "00000000000"
        payload = {
            "transaction_amount": float(valor),
            "description": descricao[:200],
            "payment_method_id": "pix",
            "payer": {
                "email": payer_email or "atleta@kudow.com.br",
                "first_name": payer_nome.split()[0] if payer_nome else "Atleta",
                "last_name": " ".join(payer_nome.split()[1:]) if payer_nome and len(payer_nome.split()) > 1 else "Kudow",
                "identification": {
                    "type": "CPF",
                    "number": cpf_clean[:11]
                }
            },
            "metadata": metadata or {}
        }
        if notification_url:
            payload["notification_url"] = notification_url

        try:
            res = requests.post(f"{BASE_URL}/payments", json=payload, headers=headers, timeout=15)
            if res.status_code in [200, 201]:
                data = res.json()
                point_of_interaction = data.get("point_of_interaction", {})
                transaction_data = point_of_interaction.get("transaction_data", {})
                qr_code_pix = transaction_data.get("qr_code")
                qr_code_b64 = transaction_data.get("qr_code_base64") or generate_qr_base64_png(qr_code_pix)
                return {
                    "success": True,
                    "payment_id": str(data.get("id")),
                    "status": data.get("status", "pending"),
                    "status_detail": data.get("status_detail", "pending_waiting_payment"),
                    "qr_code_pix": qr_code_pix,
                    "qr_code_base64": qr_code_b64,
                    "ticket_url": transaction_data.get("ticket_url")
                }
            return {"success": False, "message": "Falha ao criar cobrança PIX no Mercado Pago."}
        except Exception as e:
            print(f"[MercadoPago Service] Erro ao conectar na API MP: {e}")
            return {"success": False, "message": "Erro de comunicação com o gateway Mercado Pago."}

    if _is_production():
        return {"success": False, "message": "Gateway Mercado Pago (MP_ACCESS_TOKEN) não configurado em produção."}

    fake_id = f"MP_PIX_{int(valor*100)}_{meta.get('tipo', 'COB')}_{meta.get('id', 1)}"
    fake_pix_copia_cola = (
        f"00020126580014br.gov.bcb.pix0136kudow-central-mercadopago-pix-key52040000"
        f"5303986540{float(valor):.2f}5802BR5912Kudow Plataforma6009Sao Paulo62070503***6304ABCD"
    )

    return {
        "success": True,
        "payment_id": fake_id,
        "status": "pending",
        "status_detail": "pending_waiting_payment",
        "qr_code_pix": fake_pix_copia_cola,
        "qr_code_base64": generate_qr_base64_png(fake_pix_copia_cola),
        "ticket_url": "https://www.mercadopago.com.br"
    }


def criar_pagamento_cartao(
    valor: float,
    token: str,
    installments: int,
    payment_method_id: str,
    payer_email: str,
    payer_nome: str,
    payer_cpf: Optional[str] = None,
    metadata: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    meta = metadata or {}
    if _has_real_mp_token():
        token_mp = _get_mp_access_token()
        headers = {
            "Authorization": f"Bearer {token_mp}",
            "Content-Type": "application/json",
            "X-Idempotency-Key": f"kudow_card_{meta.get('tipo', 'PAY')}_{meta.get('id', 0)}_{int(valor*100)}"
        }
        cpf_clean = "".join(filter(str.isdigit, payer_cpf or "")) or "00000000000"
        payload = {
            "transaction_amount": float(valor),
            "token": token,
            "description": f"Kudow - {meta.get('tipo', 'Pagamento')}",
            "installments": int(installments or 1),
            "payment_method_id": payment_method_id or "visa",
            "payer": {
                "email": payer_email or "atleta@kudow.com.br",
                "identification": {
                    "type": "CPF",
                    "number": cpf_clean[:11]
                }
            },
            "metadata": meta
        }
        try:
            res = requests.post(f"{BASE_URL}/payments", json=payload, headers=headers, timeout=15)
            try:
                data = res.json()
            except Exception:
                data = {}
            if res.status_code in [200, 201]:
                return {
                    "success": True,
                    "payment_id": str(data.get("id")),
                    "status": data.get("status"),
                    "status_detail": data.get("status_detail"),
                    "card_brand": payment_method_id,
                    "installments": installments,
                    "installment_amount": round(float(valor) / max(1, installments), 2)
                }
            return {
                "success": False,
                "message": "Cartão recusado ou erro de validação no emissor."
            }
        except Exception as e:
            print(f"[MercadoPago Service] Erro ao processar cartão: {e}")
            return {"success": False, "message": "Erro de comunicação ao processar cartão."}

    if _is_production():
        return {"success": False, "message": "Gateway Mercado Pago (MP_ACCESS_TOKEN) não configurado em produção."}

    return {
        "success": True,
        "payment_id": f"MP_CARD_{int(valor*100)}_{metadata.get('id', 1) if metadata else 1}",
        "status": "approved",
        "status_detail": "accredited",
        "card_brand": payment_method_id or "mastercard",
        "installments": installments or 1,
        "installment_amount": round(float(valor) / max(1, int(installments or 1)), 2)
    }


def criar_pagamento_boleto(
    valor: float,
    descricao: str,
    payer_email: str,
    payer_nome: str,
    payer_cpf: str,
    payer_endereco: Optional[Dict[str, str]] = None,
    metadata: Optional[Dict[str, Any]] = None
) -> Dict[str, Any]:
    meta = metadata or {}
    if _has_real_mp_token():
        token_mp = _get_mp_access_token()
        headers = {
            "Authorization": f"Bearer {token_mp}",
            "Content-Type": "application/json",
            "X-Idempotency-Key": f"kudow_bol_{meta.get('tipo', 'PAY')}_{meta.get('id', 0)}_{int(valor*100)}"
        }
        cpf_clean = "".join(filter(str.isdigit, payer_cpf or "")) or "00000000000"
        payload = {
            "transaction_amount": float(valor),
            "description": descricao[:200],
            "payment_method_id": "bolbradesco",
            "payer": {
                "email": payer_email or "atleta@kudow.com.br",
                "first_name": payer_nome.split()[0] if payer_nome else "Atleta",
                "last_name": " ".join(payer_nome.split()[1:]) if payer_nome and len(payer_nome.split()) > 1 else "Kudow",
                "identification": {
                    "type": "CPF",
                    "number": cpf_clean[:11]
                }
            },
            "metadata": metadata or {}
        }
        try:
            res = requests.post(f"{BASE_URL}/payments", json=payload, headers=headers, timeout=15)
            if res.status_code in [200, 201]:
                data = res.json()
                transaction_data = data.get("transaction_details", {})
                barcode = data.get("barcode", {}).get("content")
                return {
                    "success": True,
                    "payment_id": str(data.get("id")),
                    "status": "pending",
                    "boleto_linha_digitavel": transaction_data.get("digitable_line") or "",
                    "boleto_codigo_barras": barcode,
                    "boleto_pdf_url": transaction_data.get("external_resource_url")
                }
            return {"success": False, "message": "Falha ao emitir boleto no Mercado Pago."}
        except Exception as e:
            print(f"[MercadoPago Service] Erro ao emitir boleto: {e}")
            return {"success": False, "message": "Erro de comunicação com o gateway Mercado Pago."}

    if _is_production():
        return {"success": False, "message": "Gateway Mercado Pago (MP_ACCESS_TOKEN) não configurado em produção."}

    fake_digitable = f"23793.38128 60000.000004 01000.600006 1 {int(valor*100):010d}"
    return {
        "success": True,
        "payment_id": f"MP_BOL_{int(valor*100)}_{metadata.get('id', 1) if metadata else 1}",
        "status": "pending",
        "boleto_linha_digitavel": fake_digitable,
        "boleto_codigo_barras": "23791900000000000003381260000000000100060000",
        "boleto_pdf_url": "https://www.mercadopago.com.br"
    }


def consultar_pagamento_mp(payment_id: str) -> Optional[Dict[str, Any]]:
    if not _has_real_mp_token():
        return None
    payment_id_str = str(payment_id).strip()
    if not re.fullmatch(r"\d+", payment_id_str):
        return None
    try:
        token_mp = _get_mp_access_token()
        headers = {"Authorization": f"Bearer {token_mp}"}
        res = requests.get(f"{BASE_URL}/payments/{payment_id_str}", headers=headers, timeout=10)
        if res.status_code == 200:
            return res.json()
    except Exception as e:
        print(f"[MercadoPago Service] Erro ao consultar pagamento {payment_id_str}: {e}")
    return None
