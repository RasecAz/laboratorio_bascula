import glob
import re
import threading
from flask import Flask, jsonify, request

app = Flask(__name__)

TARAS = {
    "F0": 0.0,
    "F1": 18.0,
    "F2": 17.0,
    "F3": 20.0,
    "F4": 27.0,
    "F5": 29.0,
}

_lock = threading.Lock()
_hilo_activo = False

estado = {
    "modo": "simulador",
    "puerto": "",
    "baudrate": 9600,
    "peso_bruto": 0.0,
    "tecla_tara": "F0",
    "tara_kg": 0.0,
    "peso_neto": 0.0,
    "identificada": False,
    "taras_pendientes": [],
    "bruto_operacion": None,
    "confirmacion_id": 0,
    "ultima_confirmacion": None,
}


def detectar_puertos():
    puertos = []
    try:
        from serial.tools import list_ports  # type: ignore
        for p in list_ports.comports():
            puertos.append(p.device)
    except Exception:
        pass
    for patron in ("/dev/ttyUSB*", "/dev/ttyACM*"):
        for ruta in sorted(glob.glob(patron)):
            if ruta not in puertos:
                puertos.append(ruta)
    return puertos


def recalcular_sin_lock():
    bruto = float(estado["peso_bruto"])
    tara = float(estado["tara_kg"])
    estado["peso_neto"] = round(max(0.0, bruto - tara), 2)


def extraer_numero(linea: str):
    match = re.search(r"[-+]?\d+(?:\.\d+)?", (linea or "").replace(",", "."))
    return float(match.group(0)) if match else None


def _bucle_serial():
    global _hilo_activo
    try:
        import serial  # type: ignore
    except ImportError:
        with _lock:
            estado["modo"] = "simulador"
            estado["identificada"] = False
            _hilo_activo = False
        return

    while True:
        with _lock:
            modo = estado["modo"]
            puerto = estado["puerto"]
            baud = int(estado["baudrate"])
        if modo != "serial" or not puerto:
            break
        try:
            with serial.Serial(puerto, baudrate=baud, timeout=1) as ser:
                with _lock:
                    estado["identificada"] = True
                while True:
                    with _lock:
                        if estado["modo"] != "serial" or estado["puerto"] != puerto:
                            break
                    raw = ser.readline().decode("utf-8", errors="ignore").strip()
                    val = extraer_numero(raw)
                    if val is not None:
                        with _lock:
                            estado["peso_bruto"] = round(val, 2)
                            recalcular_sin_lock()
        except Exception:
            with _lock:
                estado["identificada"] = False
                estado["modo"] = "simulador"
            break

    with _lock:
        _hilo_activo = False


def lanzar_hilo_serial():
    global _hilo_activo
    with _lock:
        if _hilo_activo:
            return
        _hilo_activo = True
    threading.Thread(target=_bucle_serial, daemon=True).start()


@app.after_request
def cors(resp):
    resp.headers["Access-Control-Allow-Origin"] = "*"
    resp.headers["Access-Control-Allow-Headers"] = "Content-Type"
    resp.headers["Access-Control-Allow-Methods"] = "GET, POST, OPTIONS"
    return resp


@app.get("/lectura")
def lectura():
    with _lock:
        data = dict(estado)
        data["taras_pendientes"] = list(estado["taras_pendientes"])
        data["puertos"] = detectar_puertos()
    return jsonify(data)


@app.post("/peso")
def poner_peso():
    body = request.get_json(silent=True) or {}
    try:
        val = float(body["peso"])
    except (KeyError, TypeError, ValueError):
        return jsonify({"error": "Peso inválido"}), 400
    with _lock:
        estado["modo"] = "simulador"
        estado["identificada"] = False
        estado["peso_bruto"] = round(val, 2)
        recalcular_sin_lock()
        return jsonify(dict(estado))


@app.post("/tara")
def aplicar_tara():
    body = request.get_json(silent=True) or {}
    tecla = (body.get("tecla") or "").strip().upper()
    if tecla not in TARAS:
        return jsonify({"error": "Tecla inválida"}), 400
    with _lock:
        if estado["bruto_operacion"] is None:
            estado["bruto_operacion"] = float(estado["peso_bruto"])
            estado["taras_pendientes"] = []
        if tecla == "F0":
            estado["taras_pendientes"] = [{"tecla": "F0", "tara_kg": 0.0}]
        else:
            estado["taras_pendientes"] = [
                x for x in estado["taras_pendientes"] if x["tecla"] != "F0"
            ]
            estado["taras_pendientes"].append({"tecla": tecla, "tara_kg": TARAS[tecla]})
        estado["tecla_tara"] = tecla
        estado["tara_kg"] = round(sum(x["tara_kg"] for x in estado["taras_pendientes"]), 2)
        bruto = float(estado["bruto_operacion"])
        neto = round(max(0.0, bruto - estado["tara_kg"]), 2)
        return jsonify({**dict(estado), "peso_bruto": bruto, "peso_neto": neto})


@app.post("/cancelar")
def cancelar_operacion():
    with _lock:
        estado["taras_pendientes"] = []
        estado["bruto_operacion"] = None
        estado["tecla_tara"] = "F0"
        estado["tara_kg"] = 0.0
        recalcular_sin_lock()
        return jsonify({"ok": True})


@app.post("/confirmar")
def confirmar_operacion():
    with _lock:
        if not estado["taras_pendientes"] or estado["bruto_operacion"] is None:
            return jsonify({"error": "No hay taras seleccionadas"}), 400
        bruto = float(estado["bruto_operacion"])
        detalle = list(estado["taras_pendientes"])
        tara_total = round(sum(x["tara_kg"] for x in detalle), 2)
        neto = round(max(0.0, bruto - tara_total), 2)
        estado["confirmacion_id"] += 1
        confirmacion = {
            "id": estado["confirmacion_id"],
            "peso_bruto": bruto,
            "taras": detalle,
            "tara_total": tara_total,
            "peso_neto": neto,
        }
        estado["ultima_confirmacion"] = confirmacion
        estado["peso_neto"] = neto
        estado["tecla_tara"] = "F0"
        estado["tara_kg"] = 0.0
        estado["taras_pendientes"] = []
        estado["bruto_operacion"] = None
        recalcular_sin_lock()
        return jsonify(confirmacion)


@app.post("/conectar")
def conectar():
    body = request.get_json(silent=True) or {}
    modo = (body.get("modo") or "simulador").strip().lower()
    puerto = (body.get("puerto") or "").strip()
    with _lock:
        estado["puerto"] = puerto
        if modo == "serial" and puerto:
            estado["modo"] = "serial"
        else:
            estado["modo"] = "simulador"
            estado["identificada"] = False
    if modo == "serial" and puerto:
        lanzar_hilo_serial()
    with _lock:
        return jsonify(dict(estado))


@app.get("/")
def visor_industrial():
    return """<!doctype html>
<html lang="es">
<head>
  <meta charset="utf-8" />
  <title>Indicador 7553</title>
  <style>
    body {
      margin: 0;
      padding: 20px;
      background: #d1d5db;
      font-family: monospace;
      display: flex;
      justify-content: center;
    }
    .carcasa {
      width: 340px;
      background: #374151;
      border: 4px solid #1f2937;
      border-radius: 8px;
      padding: 16px;
      color: #f9fafb;
      position: relative;
    }
    .marca {
      font-size: 12px;
      color: #9ca3af;
      display: flex;
      justify-content: space-between;
      margin-bottom: 8px;
    }
    .display {
      background: #0a140d;
      border: 3px inset #111827;
      border-radius: 4px;
      padding: 18px 14px;
      text-align: right;
      color: #4ade80;
      font-size: 44px;
      font-weight: bold;
      letter-spacing: 2px;
    }
    .display span {
      font-size: 18px;
      margin-left: 6px;
    }
    .guia {
      margin-top: 10px;
      font-size: 12px;
      color: #d1d5db;
      text-align: center;
    }
    .lab-bar {
      margin-top: 12px;
      padding-top: 10px;
      border-top: 1px solid #4b5563;
      display: flex;
      gap: 6px;
      justify-content: space-between;
      align-items: center;
    }
    input, select, button {
      font-family: monospace;
      font-size: 12px;
      padding: 4px 6px;
      border-radius: 4px;
      border: 1px solid #6b7280;
    }
    input { width: 85px; }
    button { background: #e5e7eb; cursor: pointer; }
    .flotante {
      display: none;
      position: fixed;
      top: 24px;
      left: 50%;
      transform: translateX(-50%);
      background: #111827;
      color: #86efac;
      border: 2px solid #22c55e;
      border-radius: 6px;
      padding: 12px 18px;
      font-size: 20px;
      font-weight: bold;
      box-shadow: 0 8px 20px rgba(0,0,0,0.4);
      z-index: 9999;
      min-width: 320px;
      text-align: center;
      line-height: 1.5;
    }
    .flotante .detalle { font-size: 14px; color: #e5e7eb; font-weight: normal; }
    .flotante .acciones { font-size: 12px; color: #d1d5db; font-weight: normal; margin-top: 8px; }
  </style>
</head>
<body>
  <div id="flotante" class="flotante" role="dialog" aria-live="polite"></div>

  <div class="carcasa" tabindex="-1">
    <div class="marca">
      <span>WEIGHING INDICATOR 7553</span>
      <span id="txtModo">SIM</span>
    </div>

    <div class="display" id="displayBruto">0.00<span>kg</span></div>

    <div class="guia">0/F0: sin estiba | F1:18kg | F2:17kg | F3:20kg | F4:27kg | F5:29kg (Alt+0..5)</div>

    <div class="lab-bar">
      <input id="inpBruto" type="number" step="0.01" value="0" />
      <button type="button" onclick="simularEstiba()">Subir estiba</button>
      <select id="selPuerto" onchange="cambiarPuerto()">
        <option value="">Simulador</option>
      </select>
    </div>
  </div>

  <script>
    const TARAS = { F0: 0, F1: 18, F2: 17, F3: 20, F4: 27, F5: 29 };
    const ALT_MAP = { "0": "F0", "1": "F1", "2": "F2", "3": "F3", "4": "F4", "5": "F5" };
    let brutoActual = 0.0;
    let operacionPendiente = false;

    function mostrarFlotante(data) {
      const box = document.getElementById("flotante");
      const taras = data.taras_pendientes || [];
      const bruto = Number(data.bruto_operacion ?? data.peso_bruto ?? 0);
      const total = taras.reduce((s, x) => s + Number(x.tara_kg), 0);
      const neto = Math.max(0, bruto - total);
      const cantidades = {};
      taras.forEach(x => {
        cantidades[x.tecla] = (cantidades[x.tecla] || 0) + 1;
      });
      const detalle = Object.entries(cantidades).map(([tecla, cantidad]) => {
        if (tecla === "F0") return "Sin estiba (tara 0 kg)";
        const peso = taras.filter(x => x.tecla === tecla).reduce((s, x) => s + Number(x.tara_kg), 0);
        return `${tecla} × ${cantidad} (${peso.toFixed(2)} kg)`;
      }).join(" + ");
      box.innerHTML = `<div>${bruto.toFixed(2)} − ${total.toFixed(2)} = ${neto.toFixed(2)} kg</div><div class="detalle">${detalle}</div><div class="acciones">ENTER: confirmar y enviar · ESC: cancelar</div>`;
      box.style.display = taras.length ? "block" : "none";
      operacionPendiente = taras.length > 0;
    }

    async function enviarAccion(url, body = {}) {
      const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const d = await r.json();
      if (!r.ok) throw new Error(d.error || "No se pudo completar la operación");
      return d;
    }

    async function refrescar() {
      const r = await fetch('/lectura');
      const d = await r.json();
      brutoActual = Number(d.peso_bruto || 0);
      document.getElementById('displayBruto').innerHTML = `${brutoActual.toFixed(2)}<span>kg</span>`;
      document.getElementById('txtModo').textContent = d.identificada ? d.puerto : 'SIM';

      const sel = document.getElementById('selPuerto');
      const existentes = Array.from(sel.options).map(o => o.value);
      (d.puertos || []).forEach(p => {
        if (!existentes.includes(p)) {
          const opt = document.createElement('option');
          opt.value = p;
          opt.textContent = p;
          sel.appendChild(opt);
        }
      });
    }

    async function simularEstiba() {
      const inp = document.getElementById('inpBruto');
      const val = parseFloat(inp.value);
      if (Number.isNaN(val)) return;
      await fetch('/peso', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ peso: val })
      });
      inp.blur();
      await refrescar();
    }

    async function cambiarPuerto() {
      const puerto = document.getElementById('selPuerto').value;
      await fetch('/conectar', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ modo: puerto ? 'serial' : 'simulador', puerto })
      });
      setTimeout(refrescar, 250);
    }

    window.addEventListener("keydown", async (e) => {
      const tecla = (e.key === "0" || e.key === "F0")
        ? "F0"
        : (TARAS[e.key] !== undefined
          ? e.key
          : (e.altKey && !e.ctrlKey && !e.metaKey ? ALT_MAP[e.key] : null));
      if (tecla) {
        e.preventDefault(); e.stopPropagation();
        try { const d = await enviarAccion("/tara", { tecla }); mostrarFlotante(d); }
        catch (err) { console.error("Error agregando tara:", err); }
        return;
      }
      if (e.key === "Enter" && operacionPendiente) {
        e.preventDefault(); e.stopPropagation();
        try {
          const d = await enviarAccion("/confirmar");
          const box = document.getElementById("flotante");
          box.innerHTML = `<div>CONFIRMADO</div><div>${d.peso_bruto.toFixed(2)} − ${d.tara_total.toFixed(2)} = ${d.peso_neto.toFixed(2)} kg</div><div class="acciones">Peso enviado al formulario</div>`;
          operacionPendiente = false;
          setTimeout(() => { box.style.display = "none"; }, 2200);
        } catch (err) { console.error("Error confirmando:", err); }
        return;
      }
      if (e.key === "Escape" && operacionPendiente) {
        e.preventDefault(); e.stopPropagation();
        try { await enviarAccion("/cancelar"); document.getElementById("flotante").style.display = "none"; operacionPendiente = false; }
        catch (err) { console.error("Error cancelando:", err); }
      }
    }, true);

    refrescar();
    setInterval(refrescar, 800);
  </script>
</body>
</html>"""


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8766, debug=False)