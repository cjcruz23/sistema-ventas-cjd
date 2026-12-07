import os
import requests
from datetime import datetime, timedelta
import pytz
from supabase import create_client, Client

# Configuración desde GitHub Secrets
SUPABASE_URL = os.environ.get("SUPABASE_URL")
SUPABASE_KEY = os.environ.get("SUPABASE_KEY")
META_WA_TOKEN = os.environ.get("META_WA_TOKEN")
META_PHONE_ID = os.environ.get("META_PHONE_ID")
URL_PORTAL = "https://portal-clientes-cjd.streamlit.app"

supabase: Client = create_client(SUPABASE_URL, SUPABASE_KEY)

def formatear_telefono_co(telefono: str) -> str:
    limpio = "".join(filter(str.isdigit, str(telefono)))
    if limpio.startswith("57") and len(limpio) == 12:
        return limpio
    if len(limpio) == 10:
        return f"57{limpio}"
    return limpio

def enviar_plantilla_whatsapp(telefono_destino: str, nombre: str, fecha_vence: str, num_cuota: str, producto: str, valor_cuota: str) -> bool:
    url = f"https://graph.facebook.com/v21.0/{META_PHONE_ID}/messages"
    headers = {
        "Authorization": f"Bearer {META_WA_TOKEN}",
        "Content-Type": "application/json"
    }
    payload = {
        "messaging_product": "whatsapp",
        "to": telefono_destino,
        "type": "template",
        "template": {
            "name": "recordatorio_cuota_3dias",
            "language": {"code": "es"},
            "components": [
                {
                    "type": "body",
                    "parameters": [
                        {"type": "text", "text": nombre},
                        {"type": "text", "text": fecha_vence},
                        {"type": "text", "text": str(num_cuota)},
                        {"type": "text", "text": producto},
                        {"type": "text", "text": valor_cuota},
                        {"type": "text", "text": URL_PORTAL}
                    ]
                }
            ]
        }
    }
    resp = requests.post(url, headers=headers, json=payload, timeout=15)
    if resp.status_code in (200, 201):
        print(f"[OK] Recordatorio enviado a {nombre} ({telefono_destino})")
        return True
    else:
        print(f"[ERROR] Falló envío a {nombre} ({telefono_destino}): {resp.status_code} - {resp.text}")
        return False

def ejecutar_notificaciones():
    zona_co = pytz.timezone("America/Bogota")
    hoy = datetime.now(zona_co).date()
    fecha_objetivo = (hoy + timedelta(days=3)).strftime("%Y-%m-%d")
    print(f"Buscando cuotas activas que vencen en 3 días ({fecha_objetivo})...")

    # Incluye 'Pendiente' y 'Abonada' según la lógica de recaudo en app.py
    respuesta = (
        supabase.table("plan_pagos")
        .select("id, numero_cuota, monto, pagado, fecha_vencimiento, estado, recordatorio_3d_enviado, ventas(producto, estado, clientes(nombre, telefono))")
        .eq("fecha_vencimiento", fecha_objetivo)
        .in_("estado", ["Pendiente", "Abonada"])
        .eq("recordatorio_3d_enviado", False)
        .execute()
    )

    cuotas = respuesta.data or []
    print(f"Cuotas encontradas para evaluar: {len(cuotas)}")

    for cuota in cuotas:
        venta = cuota.get("ventas") or {}

        # Ignorar cuotas de ventas marcadas como Anulado
        if venta.get("estado") == "Anulado":
            print(f"[OMITIDO] Cuota ID {cuota['id']} pertenece a venta anulada.")
            continue

        monto_total = float(cuota.get("monto") or 0)
        monto_pagado = float(cuota.get("pagado") or 0)
        saldo_pendiente = monto_total - monto_pagado

        if saldo_pendiente < 1:
            print(f"[OMITIDO] Cuota ID {cuota['id']} sin saldo pendiente.")
            continue

        cliente = venta.get("clientes") or {}
        nombre = cliente.get("nombre", "Cliente")
        telefono_raw = cliente.get("telefono", "")
        producto = venta.get("producto", "Producto")

        if not telefono_raw:
            print(f"[OMITIDO] Cuota ID {cuota['id']} sin teléfono registrado.")
            continue

        telefono_wsp = formatear_telefono_co(telefono_raw)
        valor_formateado = f"$ {int(round(saldo_pendiente)):,}".replace(",", ".")

        enviado = enviar_plantilla_whatsapp(
            telefono_destino=telefono_wsp,
            nombre=nombre,
            fecha_vence=cuota["fecha_vencimiento"],
            num_cuota=cuota["numero_cuota"],
            producto=producto,
            valor_cuota=valor_formateado
        )

        if enviado:
            supabase.table("plan_pagos").update({"recordatorio_3d_enviado": True}).eq("id", cuota["id"]).execute()

if __name__ == "__main__":
    ejecutar_notificaciones()
