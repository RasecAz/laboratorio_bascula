"""Servicio independiente de consulta de órdenes para Microsoft Forms.

Puerto: 8765
La báscula permanece en bascula_app.py (puerto 8766).
No iniciar aquí un segundo servidor de báscula.
"""

import os
from datetime import datetime
from pathlib import Path
from urllib.parse import quote

import requests
from dotenv import load_dotenv
from flask import Flask, jsonify

load_dotenv(Path(__file__).with_name(".env"))

app = Flask(__name__)

SUPABASE_URL = (os.getenv("SUPABASE_URL") or "").rstrip("/")
SUPABASE_KEY = os.getenv("SUPABASE_KEY") or ""
BASCULA_URL = "http://127.0.0.1:8766"
TIMEOUT = 10


@app.after_request
def agregar_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    return resp


def _headers_supabase():
    return {
        "apikey": SUPABASE_KEY,
        "Authorization": f"Bearer {SUPABASE_KEY}",
        "Accept": "application/json",
    }


def _consultar_tabla(tabla, filtros):
    """Consulta una tabla de Supabase usando PostgREST."""
    url = f"{SUPABASE_URL}/rest/v1/{quote(tabla, safe='')}"
    params = {"select": "*", **filtros}
    respuesta = requests.get(
        url,
        headers=_headers_supabase(),
        params=params,
        timeout=TIMEOUT,
    )
    respuesta.raise_for_status()
    datos = respuesta.json()
    return datos if isinstance(datos, list) else []


def detectar_tipo_envio(texto):
    texto = str(texto or "").upper()
    for tipo in ("DEDICADO", "PAQUETEO", "TCC", "COORDINADORA"):
        if tipo in texto:
            return tipo
    return "PAQUETEO"


def extraer_factura(seguimiento, tranid):
    texto = str(seguimiento or "").strip()
    if texto:
        factura = texto.split("|", 1)[0].strip()
        if factura:
            return factura
    return str(tranid or "").strip()


def obtener_peso_bruto_actual():
    """Lee el peso bruto del servicio de báscula sin modificar su estado."""
    try:
        respuesta = requests.get(f"{BASCULA_URL}/lectura", timeout=2)
        respuesta.raise_for_status()
        estado = respuesta.json()
        return estado.get("peso_bruto", 0)
    except (requests.RequestException, ValueError, TypeError):
        return 0


@app.get("/health")
def health():
    return jsonify({
        "ok": True,
        "servicio": "ordenes",
        "puerto": 8765,
        "bascula": BASCULA_URL,
    })


@app.get("/orden/<codigo>")
def consultar_orden(codigo):
    codigo = (codigo or "").strip().upper()
    if not codigo:
        return jsonify({"error": "Codigo vacio"}), 400

    if not SUPABASE_URL or not SUPABASE_KEY:
        return jsonify({
            "error": "Configuracion de Supabase incompleta. Verifica SUPABASE_URL y SUPABASE_KEY en .env"
        }), 500

    try:
        ordenes = _consultar_tabla("sales_order", {"tranid": f"eq.{codigo}"})
        if not ordenes:
            return jsonify({"error": f"Orden {codigo} no encontrada"}), 404

        orden = ordenes[0]
        entity = orden.get("entity")

        fulfillments = _consultar_tabla(
            "item_fulfillment",
            {"createdfrom": f"eq.{codigo}"},
        )
        fulfillment = fulfillments[0] if fulfillments else {}

        fulfillment_id = fulfillment.get("id")
        if fulfillment_id:
            filtro_lineas = {
                "or": f"(fulfillment_id.eq.{fulfillment_id},fulfillment_id.eq.{codigo})"
            }
        else:
            filtro_lineas = {"fulfillment_id": f"eq.{codigo}"}

        lineas = _consultar_tabla("item_fulfillment_line", filtro_lineas)

        clientes = []
        if entity not in (None, ""):
            clientes = _consultar_tabla(
                "customer",
                {"companyname": f"eq.{entity}"},
            )
        cliente_data = clientes[0] if clientes else {}

        seguimiento = orden.get("custbody_seguimiento", "")
        texto_envio = " ".join(
            str(valor or "")
            for valor in (
                seguimiento,
                fulfillment.get("shipmethod"),
                fulfillment.get("memo"),
                orden.get("shipmethod"),
                orden.get("memo"),
            )
        )

        fecha_escaneo = datetime.now().strftime("%-d/%-m/%Y")
        respuesta = {
            "orden": codigo,
            "factura": extraer_factura(seguimiento, orden.get("tranid")),
            "fecha": fecha_escaneo,
            "tipoEnvio": detectar_tipo_envio(texto_envio),
            "totalCajas": (
                fulfillment.get("custbody_total_cajas")
                or orden.get("total_cajas")
                or 0
            ),
            "pesoEsperado": fulfillment.get("custbody_peso_esperado"),
            "pesoReal": (
                fulfillment.get("custbody_peso_real")
                or obtener_peso_bruto_actual()
            ),
            "cliente": cliente_data.get("companyname") or entity or "",
            "lineas": lineas,
        }
        return jsonify(respuesta)

    except requests.RequestException as exc:
        # No se registran ni devuelven encabezados o credenciales.
        return jsonify({"error": f"Error consultando Supabase: {exc}"}), 502
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify({"error": f"Respuesta de datos no valida: {exc}"}), 502


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=False)
