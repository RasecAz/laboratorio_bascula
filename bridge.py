"""Servicio independiente de consulta de órdenes para Microsoft Forms.

Puerto: 8765
La báscula permanece en bascula_app.py (puerto 8766).
Este servicio no inicia ni modifica el servicio de báscula.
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

SUPABASE_URL = (
    os.getenv("SUPABASE_URL", "")
    .strip()
    .rstrip("/")
    .removesuffix("/rest/v1")
)
SUPABASE_KEY = os.getenv("SUPABASE_KEY", "").strip()
BASCULA_URL = "http://127.0.0.1:8766"
TIMEOUT = 10

HEADERS = {
    "apikey": SUPABASE_KEY,
    "Authorization": f"Bearer {SUPABASE_KEY}",
    "Content-Type": "application/json",
}


@app.after_request
def agregar_cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, OPTIONS"
    return resp


def consultar_tabla(tabla, filtros):
    """Consulta una tabla de Supabase usando PostgREST."""
    url = f"{SUPABASE_URL}/rest/v1/{quote(tabla, safe='')}"
    respuesta = requests.get(
        url,
        headers=HEADERS,
        params={"select": "*", **filtros},
        timeout=TIMEOUT,
    )
    respuesta.raise_for_status()
    return respuesta.json()


def detectar_tipo_envio(texto_seguimiento: str) -> str:
    """Conserva la regla histórica: solo evalúa custbody_seguimiento."""
    upper = (texto_seguimiento or "").upper()
    for opcion in ("DEDICADO", "PAQUETEO", "TCC", "COORDINADORA"):
        if opcion in upper:
            return opcion
    return "PAQUETEO"


def extraer_factura(texto_seguimiento: str, fallback_orden: str) -> str:
    """Extrae la factura del texto anterior al primer separador |."""
    if not texto_seguimiento:
        return fallback_orden
    parte = texto_seguimiento.split("|")[0].strip()
    return parte or fallback_orden


def obtener_peso_bruto_actual():
    """Lee el peso bruto del servicio independiente de báscula (puerto 8766)."""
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
    """Consulta Supabase y devuelve los datos históricos esperados por el formulario."""
    if not SUPABASE_URL or not SUPABASE_KEY:
        return jsonify({
            "error": "Falta configurar SUPABASE_URL o SUPABASE_KEY en el entorno"
        }), 500

    codigo_limpio = (codigo or "").strip().upper()
    if not codigo_limpio:
        return jsonify({"error": "Codigo vacio"}), 400

    try:
        ordenes = consultar_tabla(
            "sales_order",
            {"tranid": f"eq.{codigo_limpio}"},
        )
        if not ordenes:
            return jsonify({"error": f"Orden {codigo_limpio} no encontrada"}), 404

        orden = ordenes[0]

        fulfillments = consultar_tabla(
            "item_fulfillment",
            {"createdfrom": f"eq.{codigo_limpio}"},
        )
        fulfillment = fulfillments[0] if fulfillments else {}

        fulfillment_id_val = fulfillment.get("id")
        if fulfillment_id_val is not None:
            filtro_lineas = {
                "or": (
                    f"(fulfillment_id.eq.{fulfillment_id_val},"
                    f"fulfillment_id.eq.{codigo_limpio})"
                )
            }
        else:
            filtro_lineas = {"fulfillment_id": f"eq.{codigo_limpio}"}

        lineas = consultar_tabla("item_fulfillment_line", filtro_lineas)

        cliente_info = {}
        if orden.get("entity"):
            clientes = consultar_tabla(
                "customer",
                {"companyname": f"eq.{orden['entity']}"},
            )
            if clientes:
                cliente_info = clientes[0]

        hoy = datetime.now()
        fecha_hoy = f"{hoy.day}/{hoy.month}/{hoy.year}"

        # En la implementación original, seguimiento se leía del fulfillment,
        # no de sales_order.
        seguimiento = fulfillment.get("custbody_seguimiento") or ""

        # El peso guardado en el fulfillment tiene prioridad. Si no existe,
        # se toma el peso bruto actual del servicio 8766, igual que el snapshot
        # histórico con tara_kg=0.0.
        peso_real = (
            fulfillment.get("custbody_peso_real")
            or obtener_peso_bruto_actual()
        )

        return jsonify({
            "orden": orden["tranid"],
            "factura": extraer_factura(seguimiento, orden["tranid"]),
            "fecha": fecha_hoy,
            "tipoEnvio": detectar_tipo_envio(seguimiento),
            "totalCajas": (
                fulfillment.get("custbody_total_cajas")
                or orden.get("total_cajas")
                or 0
            ),
            "pesoEsperado": fulfillment.get("custbody_peso_esperado"),
            "pesoReal": peso_real,
            "cliente": (
                cliente_info.get("companyname")
                or orden.get("entity")
                or ""
            ),
            "lineas": lineas,
        })

    except requests.RequestException as exc:
        return jsonify({"error": f"Error consultando Supabase: {exc}"}), 502
    except (ValueError, TypeError, KeyError) as exc:
        return jsonify({"error": f"Respuesta de datos no valida: {exc}"}), 502


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8765, debug=False)
