import glob
import re
import threading
from flask import Flask, jsonify, request

app = Flask(__name__)

TARAS = {
    "F1": 17.0,
    "F2": 18.0,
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
    "tecla_tara": "F1",
    "tara_kg": 17.0,
    "peso_neto": 0.0,
    "identificada": False,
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
    tecla = (request.args.get("tecla") or "").strip().upper()
    with _lock:
        if tecla in TARAS:
            estado["tecla_tara"] = tecla
            estado["tara_kg"] = TARAS[tecla]
            recalcular_sin_lock()
        data = dict(estado)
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
        estado["tecla_tara"] = tecla
        estado["tara_kg"] = TARAS[tecla]
        recalcular_sin_lock()
        return jsonify(dict(estado))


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
      width: 350px;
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
    .fila-taras {
      margin-top: 8px;
      display: flex;
      gap: 4px;
      justify-content: space-between;
    }
    .fila-taras button {
      flex: 1;
      padding: 5px 2px;
      font-size: 11px;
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
    button { background: #e5e7eb; color: #111827; cursor: pointer; }
    button:hover { background: #ffffff; }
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
    }
  </style>
</head>
<body>
  <div id="flotante" class="flotante">0 - 17 = 0 kg</div>

  <div class="carcasa" tabindex="-1">
    <div class="marca">
      <span>WEIGHING INDICATOR 7553</span>
      <span id="txtModo">SIM</span>
    </div>

    <div class="display" id="displayBruto">0.00<span>kg</span></div>

    <div class="guia">F1:17kg | F2:18kg | F3:20kg | F4:27kg | F5:29kg (o 1..5 / Alt+1..5)</div>

    <div class="fila-taras">
      <button type="button" onclick="ejecutarTara('F1')">F1 (-17)</button>
      <button type="button" onclick="ejecutarTara('F2')">F2 (-18)</button>
      <button type="button" onclick="ejecutarTara('F3')">F3 (-20)</button>
      <button type="button" onclick="ejecutarTara('F4')">F4 (-27)</button>
      <button type="button" onclick="ejecutarTara('F5')">F5 (-29)</button>
    </div>

    <div class="lab-bar">
      <input id="inpBruto" type="number" step="0.01" value="0" />
      <button type="button" onclick="simularEstiba()">Subir estiba</button>
      <select id="selPuerto" onchange="cambiarPuerto()">
        <option value="">Simulador</option>
      </select>
    </div>
  </div>

  <script>
    const TARAS = { F1: 17, F2: 18, F3: 20, F4: 27, F5: 29 };
    const MAPA_TECLAS = {
      F1: "F1", F2: "F2", F3: "F3", F4: "F4", F5: "F5",
      "1": "F1", "2": "F2", "3": "F3", "4": "F4", "5": "F5"
    };
    let brutoActual = 0.0;
    let timerFlotante = null;

    function mostrarFlotante(tecla, bruto, tara, neto) {
      const box = document.getElementById('flotante');
      box.textContent = `${Math.round(bruto)} - ${Math.round(tara)} = ${Math.round(neto)} kg (${tecla})`;
      box.style.display = 'block';
      clearTimeout(timerFlotante);
      timerFlotante = setTimeout(() => { box.style.display = 'none'; }, 3500);
    }

    async function ejecutarTara(tecla) {
      const tara = TARAS[tecla];
      if (tara === undefined) return;

      const inpVal = parseFloat(document.getElementById('inpBruto').value);
      const brutoBase = brutoActual > 0 ? brutoActual : (Number.isNaN(inpVal) ? 0 : inpVal);
      const netoLocal = Math.max(0, brutoBase - tara);

      console.log("[VISOR] Tara aplicada:", tecla, brutoBase, "-", tara, "=", netoLocal);
      mostrarFlotante(tecla, brutoBase, tara, netoLocal);

      try {
        const r = await fetch('/tara', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ tecla })
        });
        if (r.ok) {
          const d = await r.json();
          const bSrv = Number(d.peso_bruto ?? brutoBase);
          const tSrv = Number(d.tara_kg ?? tara);
          const nSrv = Number(d.peso_neto ?? netoLocal);
          mostrarFlotante(tecla, bSrv, tSrv, nSrv);
        }
      } catch (err) {
        console.warn("[VISOR] Sin respuesta del servidor en /tara:", err);
      }
    }

    async function refrescar() {
      try {
        const r = await fetch('/lectura');
        if (!r.ok) return;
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
      } catch (_) {}
    }

    async function simularEstiba() {
      const inp = document.getElementById('inpBruto');
      const val = parseFloat(inp.value);
      if (Number.isNaN(val)) return;
      brutoActual = val;
      document.getElementById('displayBruto').innerHTML = `${brutoActual.toFixed(2)}<span>kg</span>`;
      try {
        await fetch('/peso', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ peso: val })
        });
      } catch (_) {}
      inp.blur();
      await refrescar();
    }

    async function cambiarPuerto() {
      const puerto = document.getElementById('selPuerto').value;
      try {
        await fetch('/conectar', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ modo: puerto ? 'serial' : 'simulador', puerto })
        });
      } catch (_) {}
      setTimeout(refrescar, 250);
    }

    window.addEventListener('keydown', (e) => {
      const activo = document.activeElement;
      const escribiendoNumero = activo && activo.tagName === 'INPUT' && !e.key.startsWith('F') && !e.altKey;
      if (escribiendoNumero) return;

      const tecla = MAPA_TECLAS[e.key] || MAPA_TECLAS[e.code];
      if (!tecla) return;

      e.preventDefault();
      e.stopPropagation();
      ejecutarTara(tecla);
    }, true);

    refrescar();
    setInterval(refrescar, 800);
  </script>
</body>
</html>"""


if __name__ == "__main__":
    app.run(host="127.0.0.1", port=8766, debug=False)