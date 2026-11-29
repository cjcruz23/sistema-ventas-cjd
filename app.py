import os
import json
import socket
import tempfile
import urllib.parse
from datetime import datetime, timedelta
import requests
import pandas as pd
import plotly.express as px
from PIL import Image
from fpdf import FPDF
import streamlit as st
from supabase import create_client, Client
from streamlit_drawable_canvas import st_canvas
from streamlit_option_menu import option_menu

# 1. CONFIGURACIÓN DE PÁGINA (SIEMPRE DEBE SER LA PRIMERA LLAMADA DE STREAMLIT)
st.set_page_config(page_title="Sistema CJ&D - Charles", layout="wide")

# 2. CONEXIÓN SEGURA A SUPABASE MEDIANTE SECRETS
SUPABASE_URL = st.secrets["SUPABASE_URL"]
SUPABASE_KEY = st.secrets["SUPABASE_KEY"]

@st.cache_resource
def init_connection() -> Client:
    return create_client(SUPABASE_URL, SUPABASE_KEY)

supabase = init_connection()

def registrar_log(accion, modulo, detalle):
    """Registra eventos de auditoría sin interrumpir la operación principal."""
    try:
        perfil = st.session_state.get("user_perfil", {})
        usuario_correo = perfil.get("correo") or perfil.get("email") or perfil.get("nombre", "Anónimo")
        rol_usuario = perfil.get("rol") or perfil.get("tipo_usuario", "Asesor")
        sede_id = perfil.get("sede_id") or st.session_state.get("mi_sede_id", None)
        try:
            ip_origen = socket.gethostbyname(socket.gethostname())
        except Exception:
            ip_origen = "127.0.0.1"

        supabase.table("logs_auditoria").insert({
            "usuario_correo": usuario_correo,
            "rol_usuario": rol_usuario,
            "sede_id": sede_id,
            "accion": accion,
            "modulo": modulo,
            "detalle": detalle,
            "ip_origen": ip_origen
        }).execute()
    except Exception as e_log:
        print(f"Error crítico registrando auditoría: {str(e_log)}")

# --- CONTROL DE ESTADO (NOMBRES ORIGINALES PRESERVADOS) ---
if 'venta_finalizada' not in st.session_state:
    st.session_state.venta_finalizada = False
if 'pdf_path' not in st.session_state:
    st.session_state.pdf_path = None
if 'recaudo_finalizado' not in st.session_state:
    st.session_state.recaudo_finalizado = False
if 'pdf_recaudo_path' not in st.session_state:
    st.session_state.pdf_recaudo_path = None
if 'garantia_generada' not in st.session_state:
    st.session_state.garantia_generada = None

def emitir_garantia_api(dat_c: dict, producto: str, fecha_venta: str, modalidad: str, dias_garantia: int = 365, observaciones: str = "") -> dict:
    try:
        url = st.secrets.get("CERTIGARANTIA_API_URL", "")
        api_key = st.secrets.get("CERTIGARANTIA_API_KEY", "")
        if not url or not api_key:
            return {"ok": False, "error": "Faltan credenciales CERTIGARANTIA_API_URL o CERTIGARANTIA_API_KEY en secrets."}

        tel_raw = "".join(c for c in str(dat_c.get("telefono", "")) if c.isdigit())
        if tel_raw and not tel_raw.startswith("57"):
            tel_raw = f"57{tel_raw}"

        payload = {
            "cliente": {
                "nombre_completo": dat_c.get("nombre", "").strip(),
                "documento": str(dat_c.get("cedula", "")).strip(),
                "telefono_whatsapp": tel_raw
            },
            "ticket": {
                "producto_servicio": producto.strip(),
                "modalidad_pago": modalidad,
                "fecha_compra": fecha_venta,
                "dias_garantia": dias_garantia,
                "observaciones_entrega": observaciones
            }
        }
        headers = {"x-api-key": api_key, "Content-Type": "application/json"}
        resp = requests.post(url, json=payload, headers=headers, timeout=12)
        return resp.json()
    except Exception as e_api:
        return {"ok": False, "error": str(e_api)}

# Inicializar estados de sesión nativos
if "user_auth" not in st.session_state:
    st.session_state.user_auth = None
if "user_perfil" not in st.session_state:
    st.session_state.user_perfil = None

# ============================================================
# --- CAPA DE PERSISTENCIA SEGURA POR JWT (SOLUCIÓN AL F5) ---
# ============================================================
if st.session_state.user_auth is None and "jwt" in st.query_params:
    jwt_url = st.query_params["jwt"]
    try:
        user_resp = supabase.auth.get_user(jwt_url)
        if user_resp and user_resp.user:
            uid = user_resp.user.id
            perfil_recuperado = supabase.table("perfiles").select("*, sedes(nombre)").eq("id", uid).single().execute()
            if perfil_recuperado.data:
                st.session_state.user_auth = {"id": uid, "email": user_resp.user.email}
                st.session_state.user_perfil = perfil_recuperado.data
        else:
            st.query_params.clear()
    except Exception:
        st.query_params.clear()

# --- LÓGICA DE LOGIN ---
def login_user(email, password):
    try:
        response = supabase.auth.sign_in_with_password({"email": email.strip(), "password": password})
        return response
    except Exception as e:
        st.error(f"Error de autenticación: {e}")
        return None

# --- PANTALLA DE LOGIN ---
if st.session_state.user_auth is None:
    st.title("🔐 Acceso CJ&D Suministros")
    with st.form("login_form"):
        email = st.text_input("Correo electrónico")
        password = st.text_input("Contraseña", type="password")
        submit = st.form_submit_button("Entrar")
        
        if submit:
            res = login_user(email, password)
            if res and res.user and res.session:
                try:
                    perfil = supabase.table("perfiles").select("*, sedes(nombre)").eq("id", res.user.id).single().execute()
                    if perfil.data:
                        st.session_state.user_auth = {"id": res.user.id, "email": res.user.email}
                        st.session_state.user_perfil = perfil.data
                        st.query_params["jwt"] = res.session.access_token
                        st.success(f"Bienvenido, {perfil.data.get('nombre_vendedor', 'Usuario')}")
                        st.rerun()
                    else:
                        st.error("Perfil no encontrado en la base de datos de administración.")
                        st.session_state.user_auth = None
                except Exception as e:
                    st.error(f"Error al recuperar perfil: {e}")
                    st.session_state.user_auth = None
    st.stop() 

# --- VARIABLES GLOBALES DE SESIÓN (POST-LOGIN) ---
user_data = st.session_state.user_perfil

# Ajuste de nombres de variables para los bloques de negocio inferiores
es_admin = user_data.get('rol') == 'admin'
mi_sede_id = user_data.get('sede_id')
nombre_sede = user_data['sedes']['nombre'] if user_data.get('sedes') else "Sede General"

# --- INTERFAZ DE USUARIO ---
st.sidebar.markdown(f"### Perfil: {user_data.get('nombre_vendedor', 'Sin nombre')}")
st.sidebar.info(f"📍 **Sede:** {nombre_sede}")
st.sidebar.write(f"Rol: {'Administrador' if es_admin else 'Vendedor'}")

if st.sidebar.button("🚪 Cerrar Sesión"):
    try:
        supabase.auth.sign_out()
    except Exception:
        pass
    # Limpiamos los parámetros de la URL de forma definitiva
    st.query_params.clear()

    # Limpiar estado del servidor
    st.session_state.user_auth = None
    st.session_state.user_perfil = None
    st.rerun()

st.divider()
    
# --- FUNCIONES DE APOYO ---
def generar_pdf_contrato(datos_venta, plan_pagos, cliente, id_venta, ruta_firma_cliente=None, metadatos=None):
    # --- PROCESAMIENTO AVANZADO: FILTRO DE COLOR PARA ELIMINAR FONDO GRIS ---
    ruta_limpia_cliente = None
    if ruta_firma_cliente:
        img_original = Image.open(ruta_firma_cliente).convert("RGBA")
        fondo_blanco = Image.new("RGBA", img_original.size, (255, 255, 255, 255))
        img_fusión = Image.alpha_composite(fondo_blanco, img_original).convert("L") 
        img_limpia = img_fusión.point(lambda p: 255 if p > 200 else p)
        img_final = img_limpia.convert("RGB")
        temp_limpia = tempfile.NamedTemporaryFile(delete=False, suffix=".png")
        img_final.save(temp_limpia.name, "PNG")
        ruta_limpia_cliente = temp_limpia.name

    pdf = FPDF()
    pdf.set_auto_page_break(auto=True, margin=15)
    num_pagare = 1000 + id_venta 
    fecha_hoy = datetime.now()
    meses = ["Enero", "Febrero", "Marzo", "Abril", "Mayo", "Junio", "Julio", "Agosto", "Septiembre", "Octubre", "Noviembre", "Diciembre"]
    fecha_texto = f"{fecha_hoy.day} días del mes de {meses[fecha_hoy.month - 1]} de {fecha_hoy.year}"

    # --- SUB-FUNCIÓN ACTUALIZADA: EVIDENCIA DEBAJO DE LA FIRMA ---
    def estampar_evidencia_digital():
        if metadatos:
            pdf.ln(2)
            pdf.set_font("Arial", 'I', 7)
            texto_evidencia = f"Evidencia Digital: IP {metadatos['ip']} | Timestamp: {metadatos['timestamp']} | ID Venta: {id_venta} | CJ&D Suministros"
            pdf.cell(0, 5, texto_evidencia, 0, 1, 'L')

    def agregar_encabezado():
        if os.path.exists("logo.png"):
            pdf.image("logo.png", x=10, y=8, w=30)
        pdf.set_font("Arial", 'B', 8)
        pdf.cell(0, 5, "SISTEMA DE GESTIÓN ADMINISTRATIVA - CJ&D", ln=True, align='R')
        pdf.ln(12)

    # --- PÁGINA 1: CONTRATO ---
    pdf.add_page()
    agregar_encabezado()
    pdf.set_font("Arial", 'B', 14)
    pdf.cell(0, 10, "CONTRATO DE COMPRAVENTA CON RESERVA DE DOMINIO", ln=True, align='C')
    pdf.ln(5)
    pdf.set_font("Arial", size=10)
    pdf.write(5, "VENDEDOR: ")
    pdf.set_font("Arial", 'B', 10)
    pdf.write(5, "CJ&D SUMINISTROS Y SERVICIOS")
    pdf.set_font("Arial", size=10)
    pdf.write(5, f" identificada con NIT. No. 1129571083-1. COMPRADOR: {cliente['nombre'].upper()}, identificado con C.C. No. {cliente['cedula']}.\n")
    pdf.ln(5)
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(0, 5, "PRIMERA. OBJETO:", ln=True)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, f"El VENDEDOR vende al COMPRADOR, y este adquiere, el siguiente artículo: {datos_venta['producto'].upper()}.")
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(0, 5, "SEGUNDA. PRECIO:", ln=True)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, f"El precio de venta acordado es de ${int(datos_venta['monto_total']):,} M/CTE.")
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(0, 5, "TERCERA. FORMA DE PAGO:", ln=True)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, f"El COMPRADOR pagará una cuota inicial de ${int(datos_venta['cuota_inicial']):,}, cancelada a la firma de este contrato. El saldo se cancelará según el plan de pagos adjunto.")
    pdf.ln(2)
    
    pdf.set_font("Arial", 'B', 9)
    pdf.set_x(45) 
    pdf.cell(30, 7, "Cuota", 1, 0, 'C')
    pdf.cell(50, 7, "Fecha de Pago", 1, 0, 'C')
    pdf.cell(40, 7, "Valor Cuota", 1, 1, 'C')
    pdf.set_font("Arial", size=9)
    for _, fila in plan_pagos.iterrows():
        pdf.set_x(45)
        pdf.cell(30, 7, f"{fila['Cuota']}a", 1, 0, 'C')
        pdf.cell(50, 7, str(fila['Fecha Vencimiento']), 1, 0, 'C')
        pdf.cell(40, 7, f"$ {int(fila['Monto']):,}", 1, 1, 'R')
    pdf.ln(5)
    
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(0, 5, "CUARTA. RESERVA DE DOMINIO:", ln=True)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, "El VENDEDOR se reserva la propiedad y el dominio del artículo descrito en la cláusula primera hasta tanto el COMPRADOR haya cancelado la totalidad del precio pactado, de conformidad con el Artículo 952 del Código de Comercio.")
    pdf.ln(2)
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(0, 5, "QUINTA. UBICACIÓN Y RIESGOS:", ln=True)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, f"El artículo deberá permanecer en la dirección: {cliente['direccion'].upper()}.")
    pdf.ln(2)
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(0, 5, "SEXTA. CLÁUSULA ACELERATORIA:", ln=True)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, "El incumplimiento dará derecho al VENDEDOR a exigir el pago total o la restitución.")
    pdf.ln(10)
    pdf.set_font("Arial", 'I', 10)
    pdf.cell(0, 10, f"Para constancia se firma a los {fecha_texto}", ln=True, align='L')
    pdf.ln(25) 
    curr_y_firma = pdf.get_y()
    if os.path.exists("firma.png"):
        pdf.image("firma.png", x=20, y=curr_y_firma - 18, w=30)
    if ruta_limpia_cliente:
        pdf.image(ruta_limpia_cliente, x=115, y=curr_y_firma - 18, w=45) 
    pdf.cell(90, 10, "__________________________", 0, 0)
    pdf.cell(90, 10, "__________________________", 0, 1)
    pdf.set_font("Arial", 'B', 10)
    pdf.cell(90, 5, "EL VENDEDOR", 0, 0)
    pdf.cell(90, 5, "EL COMPRADOR", 0, 1)
    
    estampar_evidencia_digital() # Evidencia debajo de firmas en Hoja 1

    # --- PÁGINA 2: PAGARÉ ---
    pdf.add_page()
    agregar_encabezado()
    pdf.set_font("Arial", 'B', 14)
    pdf.cell(0, 10, f"PAGARÉ No. {num_pagare}", ln=True, align='L')
    pdf.ln(10)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 5, f"YO, {cliente['nombre'].upper()}, identificado con C.C. No. {cliente['cedula']}, DEBO Y PAGARÉ de manera incondicional a la orden de CJ&D SUMINISTROS Y SERVICIOS la suma pactada.")
    pdf.ln(30)
    curr_y_p = pdf.get_y()
    if ruta_limpia_cliente:
        pdf.image(ruta_limpia_cliente, x=20, y=curr_y_p - 18, w=45)
    pdf.cell(100, 10, "FIRMA: __________________________", 0, 0)
    pdf.rect(120, curr_y_p - 15, 25, 30) 
    pdf.set_xy(120, curr_y_p + 16)
    pdf.cell(25, 5, "HUELLA", 0, 1, 'C')
    
    pdf.set_x(10) # Reset x para alinear evidencia al margen
    estampar_evidencia_digital() # Evidencia debajo de firma/huella en Hoja 2

    # --- PÁGINA 3: CARTA DE INSTRUCCIONES ---
    pdf.add_page()
    agregar_encabezado()
    pdf.set_font("Arial", 'B', 12)
    pdf.cell(0, 10, "CARTA DE INSTRUCCIONES", ln=True, align='C')
    pdf.ln(10)
    pdf.set_font("Arial", size=10)
    pdf.multi_cell(0, 6, f"Yo, {cliente['nombre'].upper()}, autorizo a CJ&D SUMINISTROS Y SERVICIOS para diligenciar los espacios del PAGARÉ No. {num_pagare}.")
    pdf.ln(30)
    curr_y_c = pdf.get_y()
    if ruta_limpia_cliente:
        pdf.image(ruta_limpia_cliente, x=20, y=curr_y_c - 18, w=45)
    pdf.cell(100, 10, "FIRMA: __________________________", 0, 0)
    pdf.rect(120, curr_y_c - 15, 25, 30) 
    pdf.set_xy(120, curr_y_c + 16)
    pdf.cell(25, 5, "HUELLA", 0, 1, 'C')
    
    pdf.set_x(10) # Reset x para alinear evidencia al margen
    estampar_evidencia_digital() # Evidencia debajo de firma/huella en Hoja 3

    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        pdf.output(tmp.name)
        return tmp.name
 
def generar_recibo_caja(cliente, monto, metodo, producto):
    recibo = FPDF()
    recibo.add_page()
    if os.path.exists("logo.png"):
        recibo.image("logo.png", x=160, y=10, w=35)
    recibo.set_font("Arial", 'B', 20)
    recibo.cell(0, 10, "RECIBO DE CAJA", ln=True, align='L')
    recibo.set_font("Arial", size=10)
    recibo.cell(0, 5, "CJ&D SUMINISTROS Y SERVICIOS", ln=True, align='L')
    recibo.ln(10)
    recibo.line(10, recibo.get_y(), 200, recibo.get_y())
    recibo.ln(10)
    datos = [
        ("FECHA:", datetime.now().strftime('%Y-%m-%d')),
        ("CLIENTE:", cliente['nombre'].upper()),
        ("IDENTIFICACIÓN:", cliente['cedula']),
        ("VALOR:", f"${int(monto):,}"),
        ("MÉTODO:", metodo),
        ("CONCEPTO:", f"Abono a: {producto.upper()}")
    ]
    for label, value in datos:
        recibo.set_font("Arial", 'B', 12)
        recibo.cell(40, 10, label, 0)
        recibo.set_font("Arial", size=12)
        recibo.cell(0, 10, value, ln=True)
    
    recibo.ln(25) 
    y_pos_inicial = recibo.get_y()
    # Ajuste tamaño firma vendedor en recibo (w=35)
    if os.path.exists("firma.png"):
        recibo.image("firma.png", x=10, y=y_pos_inicial, w=35)
    recibo.line(10, y_pos_inicial + 35, 80, y_pos_inicial + 35)
    recibo.set_font("Arial", 'B', 10)
    recibo.text(10, y_pos_inicial + 40, "Firma Autorizada - CJ&D")
 
    with tempfile.NamedTemporaryFile(delete=False, suffix=".pdf") as tmp:
        recibo.output(tmp.name)
        return tmp.name

from streamlit_option_menu import option_menu

# -------------------------------------------------------------------------
# BARRA LATERAL: DISEÑO EJECUTIVO PREMIUM (CLARO / CORPORATIVO)
# -------------------------------------------------------------------------
with st.sidebar:
    st.markdown(f"### 🏢 Administración CJ&D")
    st.write("---")
    
    # Renderizado del menú con la nueva paleta de colores "Executive Light"
    choice = option_menu(
        menu_title=None, # Eliminamos el título interno para mayor limpieza
        options=[
            "📊 Tablero de Control", 
            "Registrar Cliente", 
            "Nueva Venta", 
            "Control de Cartera", 
            "Historial de Ventas", 
            "Gestión de Cobranza", 
            "Configuración y Datos", 
            "🕵️ Auditoría de Transacciones"
        ],
        icons=[
            "graph-up",       # Tablero
            "person-add",     # Cliente
            "cart-check",     # Venta
            "safe2",          # Cartera
            "clock-history",  # Historial
            "cash-stack",     # Cobranza
            "sliders",        # Config
            "fingerprint"     # Auditoría
        ],
        menu_icon="cast", 
        default_index=0,
        styles={
            "container": {
                "padding": "0!important", 
                "background-color": "#f8fafc", # Slate 50 (Blanco azulado muy sutil)
                "border-radius": "0px"
            },
            "icon": {
                "color": "#0284c7", # Blue 700 (Azul Corporativo)
                "font-size": "18px"
            }, 
            "nav-link": {
                "font-size": "14px", 
                "text-align": "left", 
                "margin": "5px", 
                "color": "#1e293b", # Slate 800 (Texto casi negro profesional)
                "--hover-color": "#f1f5f9" # Slate 100
            },
            "nav-link-selected": {
                "background-color": "#0284c7", # Resaltado en Azul Corporativo
                "color": "#ffffff", # Texto blanco en la selección
                "font-weight": "600"
            },
        }
    )
    
    st.write("---")

# -------------------------------------------------------------------------
# FUNCIONES AUXILIARES: COMPROBANTES DE VENTA (ESTILO TICKET POS)
# -------------------------------------------------------------------------

def generar_ticket_html(datos_venta, datos_cliente, plan_cuotas):
    """
    Genera la estructura HTML/CSS con paleta premium clara para el ticket POS.
    """
    def f_moneda(v): return f"$ {v:,.0f}".replace(",", ".")
    
    # Construcción dinámica de las filas de amortización (cuotas)
    filas_cuotas_html = ""
    for idx, cuota in enumerate(plan_cuotas):
        filas_cuotas_html += f"""
        <tr style="border-bottom: 1px dashed #e2e8f0; font-size: 12px;">
            <td style="padding: 4px 0; color: #475569;">Cuota {idx+1}</td>
            <td style="padding: 4px 0; color: #475569; text-align: center;">{cuota['fecha']}</td>
            <td style="padding: 4px 0; color: #1e293b; text-align: right; font-weight: 500;">{f_moneda(cuota['monto'])}</td>
        </tr>
        """

    ticket_html = f"""
    <div style="max-width: 360px; background-color: #ffffff; padding: 15px; border: 1px solid #e2e8f0; border-radius: 6px; font-family: Arial, sans-serif; color: #1e293b; margin: 0 auto;">
        <!-- Encabezado -->
        <div style="text-align: center; margin-bottom: 12px;">
            <h3 style="margin: 0; font-size: 18px; color: #0284c7; font-weight: 700;">CJ&D SUMINISTROS</h3>
            <p style="margin: 2px 0; font-size: 11px; color: #64748b;">Sede: {datos_venta.get('nombre_sede', 'General')}</p>
        </div>
        
        <div style="border-top: 2px dashed #cbd5e1; margin: 8px 0;"></div>
        
        <!-- Info de Transacción -->
        <div style="margin-bottom: 12px; font-size: 12px; line-height: 1.4;">
            <table style="width: 100%;">
                <tr>
                    <td style="color: #64748b;"><strong>COMPROBANTE:</strong></td>
                    <td style="text-align: right; color: #0284c7; font-weight: bold;">TS-#00{datos_venta.get('venta_id')}</td>
                </tr>
                <tr>
                    <td style="color: #64748b;"><strong>CLIENTE:</strong></td>
                    <td style="text-align: right; font-weight: 500;">{datos_cliente.get('nombre')}</td>
                </tr>
                <tr>
                    <td style="color: #64748b;"><strong>CÉDULA/NIT:</strong></td>
                    <td style="text-align: right; color: #475569;">{datos_cliente.get('cedula')}</td>
                </tr>
            </table>
        </div>
        
        <div style="border-top: 1px solid #e2e8f0; margin: 8px 0;"></div>
        
        <!-- Detalle de Producto -->
        <div style="margin-bottom: 12px;">
            <table style="width: 100%; font-size: 12px;">
                <tr style="font-weight: 600; color: #334155; border-bottom: 1px solid #cbd5e1;">
                    <td style="padding-bottom: 4px;">Descripción</td>
                    <td style="text-align: right; padding-bottom: 4px;">Total</td>
                </tr>
                <tr>
                    <td style="padding: 6px 0; color: #1e293b;">{datos_venta.get('producto')}</td>
                    <td style="text-align: right; padding: 6px 0; font-weight: 600;">{f_moneda(datos_venta.get('monto_total'))}</td>
                </tr>
            </table>
        </div>
        
        <div style="border-top: 1px solid #e2e8f0; margin: 8px 0;"></div>
        
        <!-- Resumen -->
        <div style="background-color: #f8fafc; padding: 8px; border-radius: 4px; margin-bottom: 12px; font-size: 12px;">
            <table style="width: 100%;">
                <tr>
                    <td style="color: #475569;">Cuota Inicial:</td>
                    <td style="text-align: right; color: #475569;">{f_moneda(datos_venta.get('cuota_inicial'))}</td>
                </tr>
                <tr style="font-weight: 700; color: #0284c7;">
                    <td style="padding-top: 4px;">Saldo Financiar:</td>
                    <td style="text-align: right; padding-top: 4px;">{f_moneda(datos_venta.get('monto_total') - datos_venta.get('cuota_inicial'))}</td>
                </tr>
            </table>
        </div>
        
        <!-- Cronograma -->
        <div style="margin-bottom: 12px;">
            <p style="margin: 0 0 4px 0; font-size: 11px; color: #64748b; font-weight: bold; text-transform: uppercase;">Cronograma de Pagos</p>
            <table style="width: 100%; border-collapse: collapse;">
                <tbody>
                    {filas_cuotas_html}
                </tbody>
            </table>
        </div>
        
        <div style="text-align: center; margin-top: 15px; font-size: 9px; color: #94a3b8; line-height: 1.3;">
            <p style="margin: 0; font-weight: 500; color: #64748b;">Soporte de Venta Interna</p>
        </div>
    </div>
    """
    return ticket_html


@st.dialog("📄 Comprobante de Venta - CJ&D")
def mostrar_modal_ticket(venta_row, cliente_row, plan_cuotas):
    """
    Despliega el modal emergente con aislamiento de iframe para la impresión física.
    """
    html_content = generar_ticket_html(venta_row, cliente_row, plan_cuotas)
    
    # Contenedor visual del ticket
    st.html(html_content)
    st.write("")
    
    c_mod1, c_mod2 = st.columns(2)
    with c_mod1:
        # Script JS inyectado localmente para forzar al navegador a imprimir únicamente la vista del ticket
        js_print = """
        <script>
            function imprimirTicket() {
                var iframe = document.getElementsByTagName('iframe')[0];
                if (iframe) {
                    var contenido = iframe.contentWindow;
                    contenido.focus();
                    contenido.print();
                } else {
                    window.print();
                }
            }
        </script>
        <button onclick="imprimirTicket()" style="width:100%; padding:9px; background-color:#0284c7; color:white; border:none; border-radius:4px; font-weight:bold; cursor:pointer; font-size:14px;">
            🖨️ Imprimir Ticket
        </button>
        """
        st.components.v1.html(js_print, height=45)
        
    with c_mod2:
        if st.button("❌ Cerrar Ventana", use_container_width=True):
            st.rerun()    

if choice != "Nueva Venta":
    st.session_state.venta_finalizada = False
    st.session_state.pdf_path = None
if choice != "Control de Cartera":
    st.session_state.recaudo_finalizado = False
    st.session_state.pdf_recaudo_path = None

if choice == "📊 Tablero de Control":
    st.header("Análisis Financiero y Auditoría de Mora")
    
    # --- AJUSTE DE SEGURIDAD EN CONSULTAS ---
    # Si es administrador, descarga todo. Si es operativo, filtra por su sede_id.
    if es_admin:
        v_res = supabase.table("ventas").select("*, sedes(nombre)").execute()
        # Se descarga la información relacionada para la auditoría de mora detallada
        p_res = supabase.table("plan_pagos").select("*, ventas!inner(sede_id, producto, cliente_id, clientes(*))").execute()
    else:
        v_res = supabase.table("ventas").select("*, sedes(nombre)").eq("sede_id", mi_sede_id).execute()
        p_res = supabase.table("plan_pagos").select("*, ventas!inner(sede_id, producto, cliente_id, clientes(*))").eq("ventas.sede_id", mi_sede_id).execute()
        
    if v_res.data and p_res.data:
        df_v = pd.DataFrame(v_res.data)
        df_p = pd.DataFrame(p_res.data)
        
        # --- CÁLCULOS ORIGINALES PRESERVADOS ---
        total_v = df_v['monto_total'].sum()
        total_costos_op = (df_v['costo_compra'].sum() + 
                           df_v['gasto_transporte'].sum() + 
                           df_v['gasto_papeleria'].sum() + 
                           df_v['gasto_otros'].sum())
        utilidad = total_v - total_costos_op
        
        # --- DESGLOSE DE RECAUDO: INICIALES + CUOTAS PACTADAS ---
        recaudo_iniciales = float(pd.to_numeric(df_v['cuota_inicial'], errors='coerce').fillna(0).sum())
        recaudo_pactadas = float(pd.to_numeric(df_p['pagado'], errors='coerce').fillna(0).sum())
        recaudado = recaudo_iniciales + recaudo_pactadas
        pendiente_recaudar = total_v - recaudado
        
        # --- CÁLCULO DE CARTERA VENCIDA (FILTRANDO RESIDUOS < $1) ---
        fecha_actual_str = datetime.now().strftime("%Y-%m-%d")
        
        df_p['saldo_pendiente_cuota'] = pd.to_numeric(df_p['monto'], errors='coerce').fillna(0) - pd.to_numeric(df_p['pagado'], errors='coerce').fillna(0)
        df_mora = df_p[(df_p['saldo_pendiente_cuota'] >= 1) & (df_p['fecha_vencimiento'] < fecha_actual_str)]
        cartera_vencida = df_mora['saldo_pendiente_cuota'].sum()
        
        datos_mora_detallada = []
        for _, fila in df_mora.iterrows():
            saldo_entero = int(round(fila['saldo_pendiente_cuota']))
            if saldo_entero <= 0:
                continue
            venta_info = fila.get("ventas") or {}
            cliente_info = venta_info.get("clientes") or {}
            
            datos_mora_detallada.append({
                "Cliente": cliente_info.get("nombre", "N/A"),
                "Cédula/NIT": cliente_info.get("cedula", "N/A"),
                "Producto/Venta": venta_info.get("producto", f"Venta #{fila.get('venta_id')}"),
                "N° Cuota": fila.get("numero_cuota", 1),
                "Valor Cuota Pending": f"${saldo_entero:,}",
                "Fecha Vencimiento": fila.get("fecha_vencimiento", "N/A")
            })
        
        # --- FILA 1 DE MÉTRICAS (5 COLUMNAS) ---
        c1, c2, c3, c4, c5 = st.columns(5)
        c1.metric("Ventas Totales", f"${int(total_v):,}")
        c2.metric("Costos Totales", f"${int(total_costos_op):,}")
        c3.metric("Recaudo Cuotas Iniciales", f"${int(recaudo_iniciales):,}")
        c4.metric("Recaudo Cuotas Pactadas", f"${int(recaudo_pactadas):,}")
        c5.metric("Total Recaudado", f"${int(recaudado):,}")
        
        st.divider()
        
        # --- FILA 2 DE MÉTRICAS (4 COLUMNAS EN EL ORDEN SOLICITADO) ---
        disponible_banco = recaudado - total_costos_op
        col_u1, col_u2, col_u3, col_u4 = st.columns(4)
        col_u1.metric("Pendiente Por Recaudar", f"${int(pendiente_recaudar):,}", delta_color="inverse")
        col_u2.metric("⚠️ Cartera Vencida", f"${int(round(cartera_vencida)):,}", delta=f"-${int(round(cartera_vencida)):,}" if cartera_vencida >= 1 else None, delta_color="inverse")
        col_u3.metric("Utilidad Proyectada", f"${int(utilidad):,}")
        col_u4.metric("Disponible En Banco", f"${int(disponible_banco):,}")
        
        # -------------------------------------------------------------------------
        # NUEVA SECCIÓN: DETALLE DE CUENTAS EN MORA (REQUERIDO)
        # -------------------------------------------------------------------------
        st.subheader("📋 Auditoría Detallada de Cartera Vencida")
        if datos_mora_detallada:
            with st.expander(f"🔍 Ver desglose de cuentas en mora ({len(datos_mora_detallada)} cuotas vencidas)", expanded=False):
                df_mora_final = pd.DataFrame(datos_mora_detallada)
                df_mora_final = df_mora_final.sort_values(by="Fecha Vencimiento", ascending=True)
                st.dataframe(df_mora_final, use_container_width=True, hide_index=True)
                
                # Exportación ágil para operaciones de cobranza externa
                csv = df_mora_final.to_csv(index=False).encode('utf-8')
                st.download_button(
                    label="📥 Exportar Reporte de Mora (CSV)",
                    data=csv,
                    file_name=f"Reporte_Cartera_Vencida_{fecha_actual_str}.csv",
                    mime="text/csv",
                    key="btn_descarga_mora"
                )
        else:
            st.success("✅ Control Interno: No se registran cuotas vencidas en esta sede.")
            
        st.divider()
        
        # --- NUEVA SECCIÓN: CONSOLIDADO DISCRIMINADO POR SEDES (SOLO PARA ADMIN) ---
        if es_admin:
            st.subheader("🏢 Consolidado y Distribución por Sedes")
            
            # Extraemos el nombre de la sede desde la relación del JSON
            df_v['Sede'] = df_v['sedes'].apply(lambda x: x['nombre'] if isinstance(x, dict) else "Sede General")
            
            # Agrupamos y discriminamos con Pandas conservando tus fórmulas exactas por fila
            df_sedes = df_v.groupby('Sede').agg(
                Ventas_Totales=('monto_total', 'sum'),
                Costo_Compra=('costo_compra', 'sum'),
                Transporte=('gasto_transporte', 'sum'),
                Papeleria=('gasto_papeleria', 'sum'),
                Otros=('gasto_otros', 'sum'),
                Iniciales=('cuota_inicial', 'sum')
            ).reset_index()
            
            # Replicamos tus ecuaciones operativas a nivel de fila agrupada
            df_sedes['Costos_Totales'] = df_sedes['Costo_Compra'] + df_sedes['Transporte'] + df_sedes['Papeleria'] + df_sedes['Otros']
            df_sedes['Utilidad_Proyectada'] = df_sedes['Ventas_Totales'] - df_sedes['Costos_Totales']
            
            # Formateo visual impecable para la auditoría del Administrador
            df_sedes_visual = df_sedes[['Sede', 'Ventas_Totales', 'Costos_Totales', 'Utilidad_Proyectada']].copy()
            for col in ['Ventas_Totales', 'Costos_Totales', 'Utilidad_Proyectada']:
                df_sedes_visual[col] = df_sedes_visual[col].apply(lambda x: f"${int(x):,}")
                
            st.dataframe(df_sedes_visual, use_container_width=True, hide_index=True)
            st.write("---")
            
        # --- GRÁFICA DE RENDIMIENTO ORIGINAL PRESERVADA ---
        st.subheader("📈 Rendimiento de Ventas Mensuales")
        df_v['fecha_venta'] = pd.to_datetime(df_v['fecha_venta'])
        df_v_trend = df_v.set_index('fecha_venta').resample('ME')['monto_total'].sum().reset_index()
        df_v_trend['Mes'] = df_v_trend['fecha_venta'].dt.strftime('%B %Y')
        fig = px.line(df_v_trend, x='Mes', y='monto_total', markers=True)
        st.plotly_chart(fig, use_container_width=True)
    else:
        st.info("Inicie operaciones para visualizar estadísticas.")

elif choice == "Registrar Cliente":
    st.header("Registro de Nuevos Clientes")
    with st.form("cli_form"):
        c1, c2 = st.columns(2)
        with c1: n = st.text_input("Nombre Completo"); c_cc = st.text_input("Cédula")
        with c2: d = st.text_input("Dirección de Residencia"); t = st.text_input("Teléfono")
        if st.form_submit_button("Guardar Cliente"):
            if n and c_cc:
                
                # -------------------------------------------------------------------------
                # INYECCIÓN SOLICITADA: Extraer el ID del vendedor logueado desde el perfil
                # -------------------------------------------------------------------------
                id_del_vendedor_actual = st.session_state.user_perfil.get('id')
                
                # Se agrega 'vendedor_id' al diccionario de inserción nativo
                # Al retirar la validación previa, se permite la duplicidad int8 por vendedor
                supabase.table("clientes").insert({
                    "nombre": n, 
                    "cedula": c_cc, 
                    "direccion": d, 
                    "telefono": t,
                    "vendedor_id": id_del_vendedor_actual  # 👈 Amarre físico del cliente con el vendedor
                }).execute()
                
                # -------------------------------------------------------------------------
                # AUDITORÍA MÁSTER: Captura del evento de creación
                # -------------------------------------------------------------------------
                registrar_log(
                    accion="CREACIÓN",
                    modulo="Clientes",
                    detalle=f"Se registró un nuevo cliente de forma exitosa. Nombre: {n} | Cédula/NIT: {c_cc}"
                )
                
                st.success("Cliente guardado exitosamente.")

elif choice == "🕵️ Auditoría de Transacciones":
    if not es_admin:
        st.error("🔒 Acceso Restringido. Este módulo requiere privilegios de Administrador del Sistema.")
    else:
        st.header("🕵️ Auditoría Máster y Log de Transacciones")
        st.info("Monitoreo en tiempo real de movimientos, alteraciones de registros y accesos a la plataforma.")
        
        # --- FILTROS DE AUDITORÍA EN TIEMPO REAL ---
        c_l1, c_l2, c_l3 = st.columns(3)
        with c_l1:
            filtro_modulo = st.selectbox("Filtrar por Módulo", ["Todos", "Ventas", "Soportes", "Firma Contrato", "Usuarios"])
        with c_l2:
            filtro_accion = st.selectbox("Filtrar por Acción", ["Todas", "CREACIÓN", "MODIFICACIÓN", "ELIMINACIÓN"])
        with c_l3:
            busqueda_usuario = st.text_input("🔍 Buscar por Correo de Asesor")
            
        # --- CONSTRUCCIÓN DE LA CONSULTA ---
        query_logs = supabase.table("logs_auditoria").select("*, sedes(nombre)")
        
        if filtro_modulo != "Todos":
            query_logs = query_logs.eq("modulo", filtro_modulo)
        if filtro_accion != "Todas":
            query_logs = query_logs.eq("accion", filtro_accion)
            
        res_logs = query_logs.order("fecha_registro", desc=True).limit(500).execute()
        
        if res_logs.data:
            # Procesamiento de la información con Pandas
            df_logs = pd.DataFrame(res_logs.data)
            
            # Extraer el nombre de la sede de forma limpia
            df_logs['Sede Suministros'] = df_logs['sedes'].apply(lambda x: x['nombre'] if isinstance(x, dict) else "Sede General")
            
            # Formatear la fecha para facilitar la lectura del auditor
            df_logs['Fecha/Hora'] = pd.to_datetime(df_logs['fecha_registro']).dt.strftime('%Y-%m-%d %H:%M:%S')
            
            # Estructurar las columnas del reporte definitivo
            df_logs_visual = df_logs[[
                'Fecha/Hora', 'usuario_correo', 'rol_usuario', 
                'Sede Suministros', 'accion', 'modulo', 'detalle', 'ip_origen'
            ]].rename(columns={
                'usuario_correo': 'Usuario Ejecutor',
                'rol_usuario': 'Rol',
                'accion': 'Operación',
                'modulo': 'Módulo',
                'detalle': 'Detalle del Movimiento',
                'ip_origen': 'Dirección IP'
            })
            
            # Aplicar filtro de texto por usuario si se digita algo en el input
            if busqueda_usuario:
                df_logs_visual = df_logs_visual[df_logs_visual['Usuario Ejecutor'].str.contains(busqueda_usuario, case=False)]
                
            # --- DESPLIEGUE DATAFRAME ---
            st.dataframe(df_logs_visual, use_container_width=True, hide_index=True)
            
            # --- EXPORTACIÓN DE EVIDENCIA ---
            csv_logs = df_logs_visual.to_csv(index=False).encode('utf-8')
            st.download_button(
                label="📥 Descargar Historial de Auditoría (CSV)",
                data=csv_logs,
                file_name=f"Log_Transacciones_Auditoría_{datetime.now().strftime('%Y%m%d')}.csv",
                mime="text/csv",
                key="btn_descarga_logs"
            )
        else:
            st.warning("No se encontraron registros de auditoría bajo los parámetros seleccionados.")

elif choice == "Nueva Venta":
    st.header("Generar Venta y Registro de Costos")
    # Mostrar la sede en la que se está operando
    st.info(f"Registrando venta para la sede: **{nombre_sede}**")
    
    if st.session_state.get('venta_finalizada'):
        st.success("✅ Venta registrada correctamente.")
        
        gar = st.session_state.get('garantia_generada')
        if gar and gar.get("ok"):
            with st.container(border=True):
                st.info(f"🛡️ **Certificado de Garantía Digital Emitido:** `{gar['codigo_ticket']}` (Vence: {gar['fecha_vencimiento']})")
                cg1, cg2 = st.columns(2)
                cg1.link_button("📲 Enviar Garantía por WhatsApp", gar["whatsapp_link"], type="primary", use_container_width=True)
                cg2.link_button("👁️ Ver Certificado y QR", gar["url_certificado"], use_container_width=True)
        elif gar and not gar.get("ok"):
            st.warning(f"⚠️ La venta se guardó, pero no se pudo emitir la garantía automática: {gar.get('error')}")

        with open(st.session_state.pdf_path, "rb") as f:
            st.download_button("📥 DESCARGAR CONTRATO (3 PÁGINAS)", f, file_name="Contrato_Legal_CJD.pdf", type="primary")
        if st.button("Registrar Nueva Venta"):
            st.session_state.venta_finalizada = False
            st.session_state.pdf_path = None
            st.session_state.garantia_generada = None
            st.rerun()
    else:
        # -------------------------------------------------------------------------
        # CONTROL DE AUDITORÍA: El Admin ve todo, el Vendedor solo lo suyo
        # -------------------------------------------------------------------------
        if es_admin:
            res_c = supabase.table("clientes").select("*").execute()
        else:
            id_del_vendedor_actual = st.session_state.user_perfil.get('id')
            res_c = supabase.table("clientes").select("*").eq("vendedor_id", id_del_vendedor_actual).execute()
            
        if res_c.data:
            dict_c = {f"{cli['nombre']} ({cli['cedula']})": cli for cli in res_c.data}
            
            # Buscador de cliente (Filtrado dinámico en caliente)
            busqueda = st.text_input("🔍 Buscar Cliente (Escriba Nombre o Cédula):").lower()
            
            opciones_filtradas = [
                opcion for opcion in dict_c.keys() 
                if busqueda in opcion.lower()
            ]
            
            if not opciones_filtradas:
                opciones_filtradas = list(dict_c.keys())
                
            sel_c_input = st.selectbox("Seleccione Cliente", opciones_filtradas)
            dat_c = dict_c[sel_c_input]
            
            # -------------------------------------------------------------------------
            # FUNCIONES AUXILIARES INTERNAS: Formateo y Limpieza de Moneda
            # -------------------------------------------------------------------------
            def parsear_moneda(texto):
                """Remueve signos, puntos y comas para extraer el entero puro."""
                if not texto:
                    return 0
                limpio = "".join(c for c in str(texto) if c.isdigit())
                return int(limpio) if limpio else 0

            def formatear_moneda(valor):
                """Convierte un entero a formato moneda legible."""
                return f"$ {valor:,.0f}".replace(",", ".")

            v1, v2, v3 = st.columns(3)
            with v1:
                art = st.text_input("Artículo/Producto")
                
                precio_raw = st.text_input("Precio Venta Total", value="$ 0")
                precio = parsear_moneda(precio_raw)
                if precio_raw and precio_raw != formatear_moneda(precio):
                    st.caption(f"Valor interpretado: {formatear_moneda(precio)}")
                    
            with v2:
                inic_raw = st.text_input("Cuota Inicial", value="$ 0")
                inic = parsear_moneda(inic_raw)
                if inic_raw and inic_raw != formatear_moneda(inic):
                    st.caption(f"Valor interpretado: {formatear_moneda(inic)}")
                    
                n_cuo = st.number_input("Número de Cuotas", min_value=1, value=5, format="%d")
            with v3:
                fecha_v = st.date_input("Fecha Real de la Venta", value=datetime.now().date())
            
            st.subheader("Costos y Gastos Operativos")
            co1, co2, co3, co4 = st.columns(4)
            
            # -------------------------------------------------------------------------
            # AJUSTE VISUAL: Adición de st.caption para todos los Costos y Gastos
            # -------------------------------------------------------------------------
            c_comp_raw = co1.text_input("Costo Compra", value="$ 0")
            c_comp = parsear_moneda(c_comp_raw)
            if c_comp_raw and c_comp_raw != formatear_moneda(c_comp):
                co1.caption(f"Valor: {formatear_moneda(c_comp)}")
            
            c_tran_raw = co2.text_input("Transporte", value="$ 0")
            c_tran = parsear_moneda(c_tran_raw)
            if c_tran_raw and c_tran_raw != formatear_moneda(c_tran):
                co2.caption(f"Valor: {formatear_moneda(c_tran)}")
            
            c_pape_raw = co3.text_input("Papelería", value="$ 0")
            c_pape = parsear_moneda(c_pape_raw)
            if c_pape_raw and c_pape_raw != formatear_moneda(c_pape):
                co3.caption(f"Valor: {formatear_moneda(c_pape)}")
            
            c_otro_raw = co4.text_input("Otros Gastos", value="$ 0")
            c_otro = parsear_moneda(c_otro_raw)
            if c_otro_raw and c_otro_raw != formatear_moneda(c_otro):
                co4.caption(f"Valor: {formatear_moneda(c_otro)}")
            # -------------------------------------------------------------------------
            
            sal = precio - inic
            df_cuo = pd.DataFrame([{"Cuota": i+1, "Fecha Vencimiento": (fecha_v + timedelta(days=(i+1)*15)), "Monto": sal/n_cuo} for i in range(n_cuo)])
            
            # Renderizar la tabla de cuotas en formato moneda
            st.dataframe(
                df_cuo, 
                use_container_width=True, 
                hide_index=True,
                column_config={
                    "Monto": st.column_config.NumberColumn(
                        "Monto",
                        format="$ %,.0f"
                    )
                }
            )
            
            if st.button("Finalizar y Registrar Venta", type="primary"):
                if precio > 0 and art:
                    
                    id_del_vendedor_actual = st.session_state.user_perfil.get('id')
                    
                    # Se ejecuta el insert conservando el tipo de dato numérico entero
                    v_ins = supabase.table("ventas").insert({
                        "cliente_id": dat_c['id'], 
                        "producto": art, 
                        "monto_total": precio, 
                        "cuota_inicial": inic, 
                        "fecha_venta": str(fecha_v), 
                        "costo_compra": c_comp, 
                        "gasto_transporte": c_tran, 
                        "gasto_papeleria": c_pape, 
                        "gasto_otros": c_otro,
                        "vendedor_id": id_del_vendedor_actual,
                        "sede_id": mi_sede_id  # Inyección de la sede del usuario actual
                    }).execute()
                    
                    v_id = v_ins.data[0]['id']
                    
                    for _, fila in df_cuo.iterrows():
                        # Se agrega 'sede_id' al insert del plan de pagos para reportes directos
                        supabase.table("plan_pagos").insert({
                            "venta_id": v_id, 
                            "numero_cuota": fila['Cuota'], 
                            "fecha_vencimiento": str(fila['Fecha Vencimiento']), 
                            "monto": fila['Monto'],
                            "sede_id": mi_sede_id  # Inyección de la sede
                        }).execute()
                        
                        # -------------------------------------------------------------------------
                    # AUDITORÍA MÁSTER: Captura atómica de la transacción comercial
                    # -------------------------------------------------------------------------
                    detalle_auditoria = (
                        f"Nueva operación registrada. Venta ID: #{v_id} | "
                        f"Cliente: {dat_c['nombre']} ({dat_c['cedula']}) | "
                        f"Art: {art} | Total: {formatear_moneda(precio)} | "
                        f"Inicial: {formatear_moneda(inic)} | Cuotas: {n_cuo}"
                    )
                    registrar_log(
                        accion="CREACIÓN",
                        modulo="Ventas",
                        detalle=detalle_auditoria
                    )
                    # -------------------------------------------------------------------------
                    
                    modalidad_venta = "Contado" if inic >= precio else "Crédito"
                    st.session_state.garantia_generada = emitir_garantia_api(
                        dat_c=dat_c,
                        producto=art,
                        fecha_venta=str(fecha_v),
                        modalidad=modalidad_venta,
                        dias_garantia=365,
                        observaciones=f"Venta #{v_id} registrada en CJ&D Suministros ({nombre_sede})"
                    )
                    st.session_state.pdf_path = generar_pdf_contrato({"producto": art, "monto_total": precio, "cuota_inicial": inic}, df_cuo, dat_c, v_id)
                    st.session_state.venta_finalizada = True
                    st.rerun()

elif choice == "Control de Cartera":
    st.header("Gestión de Recaudo y Auditoría de Utilidad")
    st.info(f"Operando en sede: **{nombre_sede}**")
    
    if st.session_state.get('recaudo_finalizado'):
        st.success("✅ Recaudo procesado.")
        with open(st.session_state.pdf_recaudo_path, "rb") as f:
            st.download_button("📥 DESCARGAR RECIBO", f, file_name="Recibo_Caja_CJD.pdf", type="primary")
        if st.button("Otro Recaudo"):
            st.session_state.recaudo_finalizado = False
            st.session_state.pdf_recaudo_path = None
            st.rerun()
    else:
        # --- FILTRO POR SEDE EN LA CONSULTA (CON ABONOS PARA CALCULAR SALDO PENDIENTE) ---
        query_v = supabase.table("ventas").select("*, clientes(*), plan_pagos(pagado)").neq("estado", "Anulado")
        
        # Si no es admin, solo ve las ventas de su sede asignada
        if not es_admin:
            query_v = query_v.eq("sede_id", mi_sede_id)
            
        res = query_v.execute()
        
        if res.data:
            # 1. Filtrar únicamente ventas con saldo pendiente (> 0)
            ventas_pendientes = []
            for v in res.data:
                pagado_cuotas = sum(float(c.get('pagado') or 0) for c in (v.get('plan_pagos') or []))
                saldo_calc = float(v['monto_total']) - float(v.get('cuota_inicial') or 0) - pagado_cuotas
                if saldo_calc > 0:
                    ventas_pendientes.append(v)

            if not ventas_pendientes:
                st.success("✅ No hay ventas con saldo pendiente por recaudar en esta sede.")
                st.stop()

            # 2. Ordenar alfabéticamente por nombre de cliente (A -> Z) y producto
            ventas_ordenadas = sorted(
                ventas_pendientes,
                key=lambda x: (
                    x['clientes']['nombre'].strip().upper(),
                    x['producto'].strip().upper()
                )
            )

            # --- BUSCADOR RESTAURADO ---
            opciones = {f"{v['clientes']['nombre']} - {v['producto']} (ID: {v['id']})": v for v in ventas_ordenadas}
            busqueda = st.text_input("🔍 Buscar Cliente o Producto")
            filtered_options = [opt for opt in opciones.keys() if busqueda.lower() in opt.lower()]
            
            if not filtered_options:
                st.warning("No se encontraron coincidencias.")
                st.stop()
                
            seleccion = st.selectbox("Seleccione la Venta para Recaudo", filtered_options)
            v_sel = opciones[seleccion]
 
            # --- CÁLCULOS DETALLADOS ---
            egresos = (v_sel.get('costo_compra', 0) + v_sel.get('gasto_transporte', 0) + 
                       v_sel.get('gasto_papeleria', 0) + v_sel.get('gasto_otros', 0))
            
            cuotas_res = supabase.table("plan_pagos").select("*").eq("venta_id", v_sel['id']).execute()
            
            # --- CORRECCIÓN DE INTEGRIDAD PARA EVITAR EL KEYERROR ---
            if cuotas_res.data:
                df_recaudo = pd.DataFrame(cuotas_res.data)
                total_parciales = float(pd.to_numeric(df_recaudo['pagado'], errors='coerce').fillna(0).sum())
            else:
                # Si la consulta viene vacía, creamos un DataFrame con las columnas esperadas
                df_recaudo = pd.DataFrame(columns=["id", "numero_cuota", "fecha_vencimiento", "monto", "pagado", "estado"])
                total_parciales = 0
                
            cuota_inicial = float(v_sel.get('cuota_inicial') or 0)
            total_recaudado = cuota_inicial + total_parciales
            
            saldo_pendiente = v_sel['monto_total'] - total_recaudado
            utilidad_real = v_sel['monto_total'] - egresos
            margen = (utilidad_real / v_sel['monto_total'] * 100) if v_sel['monto_total'] > 0 else 0
            utilidad_socio = utilidad_real * 0.50
 
            # --- INTERFAZ DE MÉTRICAS ---
            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Total Venta", f"${int(v_sel['monto_total']):,}")
            m2.metric("Costo Operativo", f"${int(egresos):,}")
            m3.metric("Recaudado Total", f"${int(total_recaudTotal):,}" if 'total_recaudTotal' in locals() else f"${int(total_recaudado):,}")
            m4.metric("Saldo Pendiente", f"${int(saldo_pendiente):,}", delta_color="inverse")
 
            st.write("---")
            
            u1, u2, u3, u4 = st.columns(4)
            u1.info(f"Recaudo Cuota Inicial: ${int(cuota_inicial):,}")
            u2.info(f"Recaudo Cuotas Parciales: ${int(total_parciales):,}")
            u3.success(f"Utilidad Real: ${int(utilidad_real):,}")
            u4.warning(f"Socio Op. (50%): ${int(utilidad_socio):,}")
            
            st.caption(f"**Margen de Venta:** {round(margen, 2)}%")
 
            # --- TABLA DE CUOTAS PROTEGIDA ---
            st.subheader("Plan de Pagos")
            if not df_recaudo.empty:
                df_visual = df_recaudo[["numero_cuota", "fecha_vencimiento", "monto", "pagado", "estado"]].sort_values("numero_cuota").copy()
                df_visual['monto'] = df_visual['monto'].apply(lambda x: f"${int(x):,}" if pd.notna(x) else "$0")
                df_visual['pagado'] = df_visual['pagado'].apply(lambda x: f"${int(x):,}" if pd.notna(x) else "$0")
                
                def sombrear_canceladas(row):
                    if row['estado'] == 'Cancelada':
                        return ['background-color: #dcfce7; color: #166534; font-weight: 500;'] * len(row)
                    return [''] * len(row)

                st.dataframe(df_visual.style.apply(sombrear_canceladas, axis=1), use_container_width=True, hide_index=True)
            else:
                st.warning("⚠️ No se encontraron cuotas generadas para esta venta en la base de datos.")
            
            c_r1, c_r2 = st.columns(2)
            with c_r1:
                monto_abono = st.number_input("Valor Abono", min_value=0)
            with c_r2:
                metodo = st.selectbox("Método", ["Efectivo", "Nequi", "Daviplata", "Transferencia"])
            
            if st.button("Procesar Recibo", type="primary"):
                if monto_abono > 0:
                    # Se inserta el pago asignando la sede actual del operador y estado Aprobado
                    supabase.table("pagos").insert({
                        "venta_id": v_sel['id'], 
                        "monto": monto_abono, 
                        "metodo_pago": metodo, 
                        "fecha_pago": str(datetime.now().date()),
                        "estado": "Aprobado",
                        "sede_id": mi_sede_id
                    }).execute()
                    
                    r = monto_abono
                    if not df_recaudo.empty:
                        for _, c in df_recaudo.sort_values("numero_cuota").iterrows():
                            if r <= 0: break
                            falta = c['monto'] - (c.get('pagado') or 0)
                            if falta > 0:
                                apli = min(r, falta)
                                nuevo = (c.get('pagado') or 0) + apli
                                supabase.table("plan_pagos").update({
                                    "pagado": nuevo, 
                                    "estado": 'Cancelada' if nuevo >= c['monto'] else 'Abonada'
                                }).eq("id", c['id']).execute()
                                r -= apli
                     
                    st.session_state.pdf_recaudo_path = generar_recibo_caja(v_sel['clientes'], monto_abono, metodo, v_sel['producto'])
                    st.session_state.recaudo_finalizado = True
                    st.rerun()

elif choice == "Historial de Ventas":
   st.header("Auditoría de Ventas y Firma de Contratos")
   st.info(f"Visualizando registros de la sede: **{nombre_sede}**")
   
   # --- CONSULTA CON FILTRO MULTI-SEDE ---
   query_h = supabase.table("ventas").select("*, clientes(*)")
   
   # Si el perfil no es Administrador, solo recupera ventas de su propia sede
   if not es_admin:
       query_h = query_h.eq("sede_id", mi_sede_id)
       
   hist = query_h.order("fecha_venta", desc=True).limit(40).execute()
   
   if hist.data:
       # --- BUSCADOR INTEGRADO ---
       opciones_hist = {f"{r['fecha_venta']} | {r['clientes']['nombre']} - {r['producto']} (ID: {r['id']})": r for r in hist.data}
       busqueda_hist = st.text_input("🔍 Buscar en Historial (Nombre, Producto o Fecha)")
       
       filtered_hist = [opt for opt in opciones_hist.keys() if busqueda_hist.lower() in opt.lower()]
       
       if not filtered_hist:
           st.warning("No se encontraron registros que coincidan con la búsqueda.")
       else:
           for seleccion in filtered_hist:
               r = opciones_hist[seleccion]
               with st.expander(seleccion):
                   c_h1, c_h2 = st.columns([1, 1])
                   with c_h1:
                       st.write(f"**Venta:** ${int(r['monto_total']):,} | **Costo:** ${int(r['costo_compra']):,}")
                       
                       # --- SECCIÓN DE CARGA DE DOCUMENTOS SOPORTE ---
                       st.divider()
                       st.subheader("📁 Documentos Soporte")
                       
                       # Visualización del Contrato Firmado (Trazabilidad)
                       if r.get('url_contrato'):
                           st.success("✅ Contrato Digitalizado en Nube")
                           st.link_button("📄 Ver Contrato Oficial", r['url_contrato'], use_container_width=True)
                           st.divider()
 
                       up_doc, up_fac = st.columns(2)
                       
                       with up_doc:
                           file_doc = st.file_uploader(f"Cédula Cliente (ID {r['id']})", type=['pdf', 'jpg', 'png'], key=f"doc_{r['id']}")
                           if file_doc and st.button("Subir Cédula", key=f"btn_doc_{r['id']}"):
                                path_doc = f"cedulas/c_{r['id']}_{file_doc.name}"
                                supabase.storage.from_("soportes").upload(
                                    path=path_doc, 
                                    file=file_doc.getvalue(),
                                    file_options={"content-type": file_doc.type, "upsert": "true"}
                                )
                                supabase.table("ventas").update({"doc_cliente_path": path_doc}).eq("id", r['id']).execute()
                                st.success("Cédula cargada.")
                                st.rerun() 
                           
                           if r.get('doc_cliente_path'):
                                res_url_doc = supabase.storage.from_("soportes").get_public_url(r['doc_cliente_path'])
                                url_doc = res_url_doc if isinstance(res_url_doc, str) else res_url_doc.public_url
                                st.link_button("👁️ Ver Cédula", url_doc)
 
                       with up_fac:
                           file_fac = st.file_uploader(f"Factura Compra (ID {r['id']})", type=['pdf', 'jpg', 'png'], key=f"fac_{r['id']}")
                           if file_fac and st.button("Subir Factura", key=f"btn_fac_{r['id']}"):
                               path_fac = f"facturas/f_{r['id']}_{file_fac.name}"
                               supabase.storage.from_("soportes").upload(
                                   path=path_fac, 
                                   file=file_fac.getvalue(),
                                   file_options={"content-type": file_fac.type, "upsert": "true"}
                               )
                               supabase.table("ventas").update({"fac_compra_path": path_fac}).eq("id", r['id']).execute()
                               st.success("Factura cargada.")
                               st.rerun() 
                           
                           if r.get('fac_compra_path'):
                                res_url_fac = supabase.storage.from_("soportes").get_public_url(r['fac_compra_path'])
                                url_fac = res_url_fac if isinstance(res_url_fac, str) else res_url_fac.public_url
                                st.link_button("👁️ Ver Factura", url_fac)
                          
                       st.divider()
                       if st.button(f"🔗 Enlace Firma Remota #{r['id']}", key=f"rem_{r['id']}"):
                           link_remoto = f"https://cjd-firma-digital.streamlit.app/?id={r['id']}"
                           st.success("Enlace listo:")
                           st.code(link_remoto)
                       
                       if st.button(f"Reimprimir Contrato Sin Firma #{r['id']}", key=f"re_{r['id']}"):
                           p_p = supabase.table("plan_pagos").select("*").eq("venta_id", r['id']).order("numero_cuota").execute()
                           df_p_p = pd.DataFrame(p_p.data).rename(columns={"numero_cuota": "Cuota", "fecha_vencimiento": "Fecha Vencimiento", "monto": "Monto"})
                           path_dup = generar_pdf_contrato(r, df_p_p, r['clientes'], r['id'], metadatos=None)
                           with open(path_dup, "rb") as f_dup:
                               st.download_button("Descargar PDF", f_dup, file_name=f"Contrato_CJD_{r['id']}.pdf")

                       # --- ADICIÓN CORRECTA: Botón e integración directa del Ticket POS ---
                       if st.button(f"📄 Generar Ticket POS #{r['id']}", key=f"tkt_{r['id']}", use_container_width=True):
                           p_p_tkt = supabase.table("plan_pagos").select("*").eq("venta_id", r['id']).order("numero_cuota").execute()
                           datos_venta = {
                               "venta_id": r['id'],
                               "nombre_sede": nombre_sede,
                               "producto": r['producto'],
                               "monto_total": int(r['monto_total']),
                               "cuota_inicial": int(r['cuota_inicial'])
                           }
                           datos_cliente = {
                               "nombre": r['clientes']['nombre'],
                               "cedula": r['clientes']['cedula']
                           }
                           plan_cuotas = [
                               {"fecha": c['fecha_vencimiento'], "monto": int(c['monto'])} 
                               for c in p_p_tkt.data
                           ]
                           mostrar_modal_ticket(datos_venta, datos_cliente, plan_cuotas)
                           
                   with c_h2:
                       st.subheader("🖋️ Firma Presencial")
                       canvas_id = f"canvas_v7_{r['id']}_{r['fecha_venta'].replace('-', '')}"
                       canvas_result = st_canvas(fill_color="rgba(255, 255, 255, 0)", stroke_width=3, stroke_color="#000000", background_color="#eeeeee", height=150, width=400, drawing_mode="freedraw", key=canvas_id, update_streamlit=True)
                       
                       if st.button(f"Generar Contrato Firmado #{r['id']}", key=f"f_btn_{r['id']}"):
                           if canvas_result.image_data is not None:
                               img = Image.fromarray(canvas_result.image_data.astype('uint8'), 'RGBA')
                               
                               metadatos_audit = {
                                   "ip": socket.gethostbyname(socket.gethostname()), 
                                   "timestamp": datetime.now().strftime("%Y-%m-%d %H:%M:%S")
                               }
                               
                               with tempfile.NamedTemporaryFile(delete=False, suffix=".png") as tmp_firma:
                                   img.save(tmp_firma.name)
                                   p_p = supabase.table("plan_pagos").select("*").eq("venta_id", r['id']).order("numero_cuota").execute()
                                   df_p_p = pd.DataFrame(p_p.data).rename(columns={"numero_cuota": "Cuota", "fecha_vencimiento": "Fecha Vencimiento", "monto": "Monto"})
                                   
                                   path_firmado = generar_pdf_contrato(r, df_p_p, r['clientes'], r['id'], ruta_firma_cliente=tmp_firma.name, metadatos=metadatos_audit)
                                   
                                   nombre_nube = f"contrato_firmado_{r['id']}_{int(datetime.now().timestamp())}.pdf"
                                   with open(path_firmado, "rb") as f_upload:
                                       supabase.storage.from_("contratos").upload(
                                           path=nombre_nube,
                                           file=f_upload,
                                           file_options={"content-type": "application/pdf", "upsert": "true"}
                                       )
                                   
                                   res_url_nube = supabase.storage.from_("contratos").get_public_url(nombre_nube)
                                   url_final = res_url_nube if isinstance(res_url_nube, str) else res_url_nube.public_url
                                   supabase.table("ventas").update({"url_contrato": url_final}).eq("id", r['id']).execute()
                                   
                                   st.success("✅ Contrato firmado y guardado con evidencia en todas las hojas.")
                                   st.rerun() 
                           else:
                               st.warning("Capture la firma antes de generar.")
   else:
       st.info(f"No hay ventas registradas en la sede {nombre_sede}.")

elif choice == "Gestión de Cobranza":
    st.header("📋 Gestión de Cobranza y Cartera")
    st.info(f"Vencimientos programados para la sede: **{nombre_sede}**")

    # =========================================================================
    # BANDEJA DE VALIDACIÓN: PAGOS REPORTADOS DESDE EL PORTAL DE CLIENTES
    # =========================================================================
    query_pend = supabase.table("pagos").select(
        "*, ventas!inner(id, producto, cliente_id, sede_id, clientes(nombre, cedula))"
    ).eq("estado", "Pendiente")

    if not es_admin:
        query_pend = query_pend.eq("sede_id", mi_sede_id)

    res_pendientes = query_pend.order("fecha_pago", desc=True).execute()

    if res_pendientes.data:
        st.warning(f"🔔 **Atención:** Tienes **{len(res_pendientes.data)} pago(s) reportado(s)** por clientes pendientes de verificación bancaria.")
        
        with st.expander("📥 Revisar y Aprobar Comprobantes Reportados", expanded=True):
            for p in res_pendientes.data:
                venta_info = p.get("ventas") or {}
                cliente_info = venta_info.get("clientes") or {}
                
                with st.container(border=True):
                    c_p1, c_p2, c_p3 = st.columns([2, 1.3, 1.4])
                    
                    with c_p1:
                        st.markdown(f"**Cliente:** {cliente_info.get('nombre', 'N/A')} *(C.C. {cliente_info.get('cedula', 'N/A')})*")
                        st.markdown(f"**Producto:** {venta_info.get('producto', 'N/A')} *(Venta #{p['venta_id']})*")
                        st.write(f"**Detalle:** {p.get('metodo_pago')} | **Fecha Reporte:** {p.get('fecha_pago')}")
                        st.markdown(f"#### Valor Transferido: **${int(p['monto']):,}**")
                    
                    with c_p2:
                        st.write("**Soporte Adjunto:**")
                        if p.get("comprobante"):
                            st.link_button("👁️ Ver Comprobante", p["comprobante"], use_container_width=True)
                        else:
                            st.caption("Sin archivo adjunto")
                    
                    with c_p3:
                        st.write("**Validación:**")
                        # --- BOTÓN APROBAR ---
                        if st.button("✅ Aprobar Pago", key=f"apr_pago_{p['id']}", type="primary", use_container_width=True):
                            # 1. Consultar cuotas pendientes de la venta ordenadas cronológicamente
                            cuotas_v = supabase.table("plan_pagos").select("*").eq("venta_id", p['venta_id']).neq("estado", "Cancelada").order("numero_cuota").execute()
                            
                            if cuotas_v.data:
                                monto_disponible = float(p['monto'])
                                
                                for c_pend in cuotas_v.data:
                                    if monto_disponible <= 0:
                                        break
                                    saldo_c = float(c_pend['monto']) - float(c_pend.get('pagado') or 0)
                                    if saldo_c > 0:
                                        abono_c = min(monto_disponible, saldo_c)
                                        nuevo_pagado = float(c_pend.get('pagado') or 0) + abono_c
                                        nuevo_estado = "Cancelada" if nuevo_pagado >= float(c_pend['monto']) else "Abonada"
                                        
                                        supabase.table("plan_pagos").update({
                                            "pagado": nuevo_pagado,
                                            "estado": nuevo_estado
                                        }).eq("id", c_pend['id']).execute()
                                        
                                        monto_disponible -= abono_c
                            
                            # 2. Actualizar el estado del pago a 'Aprobado'
                            supabase.table("pagos").update({"estado": "Aprobado"}).eq("id", p['id']).execute()
                            
                            # 3. Registrar trazabilidad en auditoría
                            registrar_log(
                                accion="MODIFICACIÓN",
                                modulo="Cobranza",
                                detalle=f"Aprobado pago portal #{p['id']} por ${int(p['monto']):,} para Venta #{p['venta_id']} ({cliente_info.get('nombre', '')})"
                            )
                            
                            st.success("✅ Pago aprobado y descargado del plan de pagos.")
                            st.rerun()
                        
                        # --- BOTÓN RECHAZAR ---
                        if st.button("❌ Rechazar", key=f"rec_pago_{p['id']}", use_container_width=True):
                            supabase.table("pagos").update({"estado": "Rechazado"}).eq("id", p['id']).execute()
                            registrar_log(
                                accion="ELIMINACIÓN",
                                modulo="Cobranza",
                                detalle=f"Rechazado pago portal #{p['id']} por ${int(p['monto']):,} para Venta #{p['venta_id']}"
                            )
                            st.error("Comprobante marcado como Rechazado.")
                            st.rerun()
        st.divider()
    # =========================================================================
 
    col_f1, col_f2 = st.columns(2)
    with col_f1:
        dias_futuros = st.slider("Ver vencimientos en los próximos (días):", 1, 60, 7)
    
    hoy = datetime.now().date()
    fecha_limite = hoy + timedelta(days=dias_futuros)
 
    # --- CONSULTA CON FILTRO DE SEDE INTEGRADO ---
    # Traemos los datos necesarios haciendo el join con ventas
    query_cob = supabase.table("plan_pagos").select(
        "id, numero_cuota, fecha_vencimiento, monto, ventas!inner(id, producto, estado, sede_id, clientes(nombre, telefono))"
    ).eq("estado", "Pendiente").gte("fecha_vencimiento", str(hoy)).lte("fecha_vencimiento", str(fecha_limite))

    # Filtro de seguridad: Si no es admin, solo ve su sede
    if not es_admin:
        query_cob = query_cob.eq("ventas.sede_id", mi_sede_id)

    res = query_cob.execute()
 
    if res.data:
        datos_cobranza = []
        for p in res.data:
            # FILTRO DE AUDITORÍA: Solo si la venta no está anulada
            estado_v = p['ventas'].get('estado', 'Activa')
            
            if estado_v != "Anulado":
                datos_cobranza.append({
                    "ID Cuota": p['id'], 
                    "Cliente": p['ventas']['clientes']['nombre'],
                    "Teléfono": p['ventas']['clientes']['telefono'],
                    "Producto": p['ventas']['producto'],
                    "Cuota No.": p['numero_cuota'],
                    "Vencimiento": p['fecha_vencimiento'],
                    "Monto": p['monto']
                })
        
        if datos_cobranza:
            df_cobranza = pd.DataFrame(datos_cobranza)
            
            # --- AJUSTES DE VISUALIZACIÓN ---
            df_mostrar = df_cobranza.copy()
            df_mostrar["Monto"] = df_mostrar["Monto"].apply(lambda x: f"${int(x):,}")
            
            st.dataframe(
                df_mostrar.drop(columns=["ID Cuota"]), 
                use_container_width=True, 
                hide_index=True
            )
 
            st.subheader("🚀 Generador de Recordatorios")
            nombres_clientes = sorted(df_cobranza['Cliente'].unique().tolist())
            cliente_sel = st.selectbox("1. Seleccione un cliente:", nombres_clientes)
 
            if cliente_sel:
                cuotas_cliente = df_cobranza[df_cobranza['Cliente'] == cliente_sel]
                
                if len(cuotas_cliente) > 1:
                    opciones_cuota = cuotas_cliente.apply(
                        lambda r: f"Cuota {r['Cuota No.']} - {r['Producto']} (${int(r['Monto']):,})", axis=1
                    ).tolist()
                    
                    seleccion_indice = st.selectbox(
                        "2. El cliente tiene varias obligaciones. Seleccione cuál recordar:", 
                        range(len(opciones_cuota)), 
                        format_func=lambda x: opciones_cuota[x]
                    )
                    fila = cuotas_cliente.iloc[seleccion_indice]
                else:
                    fila = cuotas_cliente.iloc[0]
 
                monto_f = f"{int(fila['Monto']):,}"
                
                # Mensaje Profesional
                mensaje_tipo = (
                    f"*RECORDATORIO DE PAGO - CJ&D SUMINISTROS Y SERVICIOS*\n\n"
                    f"Cordial saludo, *{fila['Cliente']}*.\n\n"
                    f"Es un gusto saludarle. Nos permitimos recordarle que, de acuerdo con su plan de pagos, "
                    f"su cuota No. *{fila['Cuota No.']}* por concepto de compra de: *{fila['Producto']}*, "
                    f"presenta vencimiento el día: *{fila['Vencimiento']}*.\n\n"
                    f"• *Valor a cancelar:* ${monto_f} M/CTE.\n\n"
                    f"Para su comodidad, puede realizar su pago a través de los siguientes medios:\n"
                    f"*[-] Transferencia Bancaria:* A la llave: *@CJCRUZ*\n"
                    f"*[-] Efectivo:* Al cobrador autorizado.\n\n"
                    f"Una vez realizada la transacción, le agradecemos enviar el comprobante por este medio "
                    f"para formalizar su respectivo recibo de caja.\n\n"
                    f"*CJ&D SUMINISTROS* - Calidad y cumplimiento en cada servicio.\n"
                    f"_Si ya realizó su pago, por favor haga caso omiso a este mensaje._"
                )
 
                st.text_area("Mensaje profesional para enviar:", mensaje_tipo, height=350)
                
                tel_formateado = str(fila['Teléfono']).strip()
                mensaje_codificado = urllib.parse.quote(mensaje_tipo)
                link_wa = f"https://wa.me/57{tel_formateado}?text={mensaje_codificado}"
                
                st.link_button("🚀 Abrir WhatsApp del Cliente", link_wa)
        else:
            st.success(f"No hay cuotas pendientes por vencer en la sede {nombre_sede} para los próximos {dias_futuros} días.")
    else:
        st.success(f"No hay cuotas pendientes por vencer en los próximos {dias_futuros} días.")

elif choice == "Configuración y Datos":
    st.header("⚙️ Gestión de Datos y Configuraciones")
    
    # --- AJUSTE: INICIALIZACIÓN DINÁMICA DE PESTAÑAS SEGÚN ROL ---
    titulos_tabs = ["👤 Maestro de Clientes"]
    if es_admin:
        titulos_tabs.append("📦 Auditoría de Ventas")
        
    tabs = st.tabs(titulos_tabs)
 
    # --- TAB 1: MAESTRO DE CLIENTES (Accesible para todos) ---
    with tabs[0]:
        st.subheader("Edición de Perfiles de Clientes")
        
        # -------------------------------------------------------------------------
        # AJUSTE DE FILTRADO: El Administrador ve todo, el Vendedor solo lo suyo
        # -------------------------------------------------------------------------
        if es_admin:
            res_cli = supabase.table("clientes").select("*").execute()
        else:
            id_del_vendedor_actual = st.session_state.user_perfil.get('id')
            res_cli = supabase.table("clientes").select("*").eq("vendedor_id", id_del_vendedor_actual).execute()
        
        if res_cli.data:
            df_cli = pd.DataFrame(res_cli.data)
            nombres_clientes = sorted(df_cli['nombre'].tolist())
            cliente_a_editar = st.selectbox("Busque el cliente para modificar:", nombres_clientes)
            
            if cliente_a_editar:
                u = df_cli[df_cli['nombre'] == cliente_a_editar].iloc[0]
                with st.form("form_full_cliente"):
                    col1, col2 = st.columns(2)
                    with col1:
                        nuevo_nombre = st.text_input("Nombre Completo:", value=u.get('nombre', ''))
                        nueva_cedula = st.text_input("Identificación / NIT:", value=u.get('cedula', ''))
                    with col2:
                        nuevo_telefono = st.text_input("Teléfono:", value=u.get('telefono', ''))
                        nueva_direccion = st.text_input("Dirección:", value=u.get('direccion', ''))
                    
                    if st.form_submit_button("💾 Guardar Cambios"):
                        supabase.table("clientes").update({
                            "nombre": nuevo_nombre, 
                            "cedula": nueva_cedula,
                            "telefono": nuevo_telefono, 
                            "direccion": nueva_direccion
                        }).eq("id", u['id']).execute()
                        st.success("Datos actualizados.")
                        st.rerun()
 
    # --- TAB 2: AUDITORÍA DE VENTAS (Protegida estrictamente para el Administrador) ---
    if es_admin:
        with tabs[1]:
            st.subheader("Anulación de Registros por Error")
            search_term = st.text_input("🔍 Buscar venta a anular:")
            
            # Filtramos para no mostrar las que ya están anuladas si desea limpiar la vista
            res_v = supabase.table("ventas").select("*, clientes(nombre)").neq("estado", "Anulado").execute()
            
            if res_v.data:
                ventas_list = []
                for v in res_v.data:
                    cliente_n = v['clientes']['nombre'] if v.get('clientes') else "N/A"
                    producto_n = v.get('producto', 'N/A')
                    valor_raw = v.get('valor') or v.get('monto') or v.get('monto_total') or 0
                    
                    if search_term.lower() in cliente_n.lower() or search_term.lower() in producto_n.lower():
                        ventas_list.append({
                            "id": v['id'],
                            "Info": f"ID: {v['id']} | {cliente_n} | {producto_n} | (${int(valor_raw):,})"
                        })
                
                if ventas_list:
                    df_v = pd.DataFrame(ventas_list)
                    venta_sel_info = st.selectbox("Seleccione la venta para ANULAR:", df_v['Info'].tolist())
                    id_venta_sel = df_v[df_v['Info'] == venta_sel_info]['id'].values[0]
     
                    st.divider()
                    motivo = st.text_area("Indique el motivo de la anulación (Auditoría):")
                    
                    if st.button("🚫 Confirmar Anulación de Venta", type="primary"):
                        if motivo:
                            try:
                                # 1. Anular la Venta
                                supabase.table("ventas").update({"estado": "Anulado", "observaciones": motivo}).eq("id", id_venta_sel).execute()
                                
                                # 2. Anular el Plan de Pagos asociado
                                supabase.table("plan_pagos").update({"estado": "Anulado"}).eq("venta_id", id_venta_sel).execute()
                                 
                                # 3. Anular Pagos/Abonos registrados (si existen)
                                supabase.table("pagos").update({"estado": "Anulado"}).eq("venta_id", id_venta_sel).execute()
                                
                                st.warning(f"La venta ID {id_venta_sel} ha sido marcada como ANULADA.")
                                st.rerun()
                            except Exception as e:
                                st.error(f"Error en auditoría: {e}")
                        else:
                            st.error("Por favor, escriba un motivo para la anulación.")
                else:
                    st.info("No se encontraron coincidencias para la búsqueda.")
            else:
                st.info("No se encontraron ventas activas.")
st.sidebar.caption(f"Ing. Charles | Auditoría CJ&D © {datetime.now().year}")