#!/usr/bin/env python3
"""
Bosch eBike live dashboard.

Subscribes to the bridge's MQTT topics and serves a real-time web UI at
http://e-bike-bridge.local:8080  (or the Pi's IP on port 8080).

Updates are pushed to the browser via Server-Sent Events (SSE) — no polling,
no page reloads. Works in any modern browser, including phones.
"""
from __future__ import annotations

import base64
import hmac
import json
import os
import queue
import sys
import threading
import time
from urllib.parse import urlsplit
import yaml
from flask import Flask, Response, render_template_string, send_file, abort, request
import paho.mqtt.client as mqtt

# Logo lives next to this script (and is copied there by install.sh).
LOGO_FILENAME = "BOSCH-EBIKE-SYSTEMS.png"
LOGO_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), LOGO_FILENAME)

# ── HTML template ─────────────────────────────────────────────────────────────

HTML = """<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>eBike Dashboard</title>
  <style>
    *, *::before, *::after { box-sizing: border-box; margin: 0; padding: 0; }

    :root {
      --accent: #00a8b5;          /* Bosch eBike turquoise */
      --accent-glow: #00cdd6;
      --bg: #0a0f14;
      --bg2: #0e151c;
      --card: #121a22;
      --card2: #0c1218;
      --line: #1e2a35;
      --text: #eef3f6;
      --muted: #7d8d99;
    }

    body {
      background:
        radial-gradient(1200px 600px at 50% -10%, #10303a 0%, rgba(16,48,58,0) 60%),
        var(--bg);
      color: var(--text);
      font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", sans-serif;
      min-height: 100vh;
      padding: 24px 16px;
    }

    header {
      text-align: center;
      margin-bottom: 32px;
    }
    /* The Bosch logo is designed for a white background, so present it on a
       small white rounded panel rather than letting its white show as a hard
       edge on the dark UI. */
    header .logo {
      width: 220px; max-width: 70%; height: auto;
      background: #fff;
      padding: 10px 16px;
      border-radius: 12px;
      margin-bottom: 16px;
      box-shadow: 0 2px 8px rgba(0,0,0,0.4);
    }
    header h1 { font-size: 1.6rem; font-weight: 700; letter-spacing: -0.5px; }
    header p  { color: var(--muted); font-size: 0.85rem; margin-top: 4px; }

    .bridge-status {
      display: inline-flex;
      align-items: center;
      gap: 6px;
      margin-top: 12px;
      font-size: 0.75rem;
      color: var(--muted);
      background: var(--card);
      border: 1px solid var(--line);
      border-radius: 20px;
      padding: 4px 12px;
    }
    .bridge-status .status-dot { width: 8px; height: 8px; }

    #bikes {
      display: flex;
      gap: 20px;
      flex-wrap: wrap;
      justify-content: center;
      max-width: 900px;
      margin: 0 auto;
    }

    .bike-card {
      background: linear-gradient(160deg, var(--card) 0%, var(--card2) 100%);
      border: 1px solid var(--line);
      border-radius: 18px;
      padding: 24px;
      flex: 1;
      min-width: 280px;
      max-width: 420px;
      box-shadow: 0 6px 24px rgba(0,0,0,0.35);
      transition: opacity 0.4s;
    }
    .bike-card.offline { opacity: 0.55; }

    .last-seen {
      font-size: 0.72rem;
      color: var(--muted);
      text-align: center;
      margin-top: 14px;
      font-style: italic;
    }

    .bike-header {
      display: flex;
      align-items: center;
      gap: 10px;
      margin-bottom: 20px;
    }
    .status-dot {
      width: 10px; height: 10px;
      border-radius: 50%;
      background: #f85149;
      flex-shrink: 0;
    }
    .status-dot.online { background: var(--accent-glow); box-shadow: 0 0 8px var(--accent-glow); }
    .bike-name { font-size: 1.1rem; font-weight: 600; }
    .bike-status { font-size: 0.75rem; color: var(--muted); margin-left: auto; text-transform: uppercase; letter-spacing: 0.5px; }

    .speed-block {
      text-align: center;
      padding: 16px 0 20px;
    }
    .speed-value {
      font-size: 5.2rem;
      font-weight: 800;
      line-height: 1;
      color: var(--accent-glow);
      text-shadow: 0 0 24px rgba(0,205,214,0.35);
      font-variant-numeric: tabular-nums;
    }
    .speed-unit { font-size: 1.1rem; color: var(--muted); margin-top: 4px; text-transform: uppercase; letter-spacing: 1px; }

    .battery-section { margin-bottom: 20px; }
    .battery-label {
      display: flex;
      justify-content: space-between;
      font-size: 0.8rem;
      color: var(--muted);
      margin-bottom: 6px;
    }
    .battery-track {
      background: var(--card2);
      border: 1px solid var(--line);
      border-radius: 6px;
      height: 14px;
      overflow: hidden;
    }
    .battery-fill {
      height: 100%;
      border-radius: 6px;
      transition: width 0.6s ease, background 0.4s ease;
    }

    .metrics {
      display: grid;
      grid-template-columns: 1fr 1fr;
      gap: 10px;
      margin-bottom: 20px;
    }
    .metric {
      background: var(--card2);
      border: 1px solid var(--line);
      border-radius: 12px;
      padding: 12px;
      text-align: center;
    }
    .metric-value {
      font-size: 1.6rem;
      font-weight: 700;
      font-variant-numeric: tabular-nums;
    }
    .metric-label { font-size: 0.7rem; color: var(--muted); margin-top: 2px; text-transform: uppercase; letter-spacing: 0.5px; }

    .sensors {
      display: flex;
      flex-wrap: wrap;
      gap: 8px;
    }
    .sensor {
      display: flex;
      align-items: center;
      gap: 5px;
      background: var(--card2);
      border: 1px solid var(--line);
      border-radius: 20px;
      padding: 5px 12px;
      font-size: 0.78rem;
      color: var(--muted);
      transition: background 0.3s, color 0.3s;
    }
    .sensor.on  { background: rgba(0,168,181,0.18); color: var(--accent-glow); border: 1px solid rgba(0,205,214,0.4); }
    .sensor.warn { background: #d2992233; color: #d29922; border: 1px solid #d2992255; }

    .waiting {
      text-align: center;
      color: var(--muted);
      padding: 80px 0;
      width: 100%;
    }
    .waiting .icon { font-size: 3rem; margin-bottom: 16px; }
    .waiting p { font-size: 0.9rem; }

    .pair-row { margin-top: 12px; display: flex; align-items: center; justify-content: center; gap: 10px; }
    .pair-btn {
      background: var(--card);
      color: var(--accent-glow);
      border: 1px solid rgba(0,205,214,0.4);
      border-radius: 20px;
      padding: 6px 16px;
      font-size: 0.8rem;
      font-family: inherit;
      cursor: pointer;
      transition: background 0.2s, opacity 0.2s;
    }
    .pair-btn:hover { background: rgba(0,168,181,0.18); }
    .pair-btn:disabled { opacity: 0.5; cursor: default; }
    .pair-btn.active { background: rgba(0,168,181,0.25); border-color: var(--accent-glow); }
    .pair-hint { font-size: 0.72rem; color: var(--muted); }
  </style>
</head>
<body>
  <header>
    <img src="/logo.png" alt="Bosch eBike Systems" class="logo"
         onerror="this.style.display='none'">
    <p>Live data via Bluetooth · updates in real time</p>
    <div id="bridge-status" class="bridge-status">
      <span class="status-dot"></span><span class="bridge-label">Bridge</span>
    </div>
    <div class="pair-row">
      <button id="pair-btn" class="pair-btn" onclick="startPairing()">
        🔗 Start pairing
      </button>
      <span id="pair-hint" class="pair-hint"></span>
    </div>
  </header>
  <div id="bikes">
    <div class="waiting">
      <div class="icon">📡</div>
      <p>Waiting for bikes to connect…</p>
    </div>
  </div>

  <script>
    const state = {};

    const src = new EventSource("/stream");
    src.onmessage = (e) => {
      const d = JSON.parse(e.data);
      if (d.slug === "_pairing") { updatePairing(d.active); return; }
      state[d.slug] = d;
      render();
    };
    src.onerror = () => {
      document.querySelector("header p").textContent = "⚠ Connection to Pi lost — retrying…";
    };

    function updatePairing(active) {
      const btn = document.getElementById("pair-btn");
      const hint = document.getElementById("pair-hint");
      btn.classList.toggle("active", !!active);
      hint.textContent = active ? "Pairing window open — add the bike in the Flow app" : "";
    }

    async function startPairing() {
      const btn = document.getElementById("pair-btn");
      btn.disabled = true;
      try {
        await fetch("/pair", { method: "POST" });
        document.getElementById("pair-hint").textContent = "Pairing window opening…";
      } catch (e) {
        document.getElementById("pair-hint").textContent = "Failed to reach the bridge";
      }
      setTimeout(() => { btn.disabled = false; }, 2000);
    }

    function batteryColor(pct) {
      if (pct >= 50) return "#3fb950";
      if (pct >= 20) return "#d29922";
      return "#f85149";
    }

    function fmt(val, decimals = 0) {
      if (val == null) return "–";
      return decimals > 0 ? val.toFixed(decimals) : Math.round(val).toString();
    }

    function chip(icon, label, state, warnWhenOn = false) {
      const cls = state ? (warnWhenOn ? "warn" : "on") : "";
      return `<div class="sensor ${cls}">${icon} ${label}</div>`;
    }

    function timeAgo(ts) {
      if (!ts) return null;
      const secs = Math.floor(Date.now() / 1000 - ts);
      if (secs < 60)  return `${secs}s ago`;
      if (secs < 3600) return `${Math.floor(secs / 60)}m ago`;
      return `${Math.floor(secs / 3600)}h ago`;
    }

    // Update "last seen" labels every 10 seconds without a full re-render
    setInterval(() => {
      document.querySelectorAll("[data-last-seen]").forEach(el => {
        const ts = parseFloat(el.dataset.lastSeen);
        el.textContent = `Last seen ${timeAgo(ts)}`;
      });
    }, 10000);

    function render() {
      // The bridge's own connectivity is shown as a small header indicator,
      // not a bike card.
      const bridge = state["bridge"];
      if (bridge) {
        const bs = document.getElementById("bridge-status");
        const dot = bs.querySelector(".status-dot");
        const lbl = bs.querySelector(".bridge-label");
        dot.classList.toggle("online", !!bridge.available);
        lbl.textContent = bridge.available ? "Bridge online" : "Bridge offline";
      }

      const slugs = Object.keys(state).filter(s => s !== "bridge");
      const el = document.getElementById("bikes");
      if (slugs.length === 0) return;

      el.innerHTML = slugs.map(slug => {
        const b = state[slug];
        const d = b.data || {};
        const online = b.available;
        const hasData = Object.keys(d).length > 0;
        const soc = d.battery_soc ?? 0;
        const color = batteryColor(soc);

        return `
        <div class="bike-card ${online ? '' : 'offline'}">
          <div class="bike-header">
            <div class="status-dot ${online ? 'online' : ''}"></div>
            <div class="bike-name">${b.name || slug}</div>
            <div class="bike-status">${online ? 'Connected' : 'Offline'}</div>
          </div>

          <div class="speed-block">
            <div class="speed-value">${fmt(d.speed_kmh, 1)}</div>
            <div class="speed-unit">km/h</div>
          </div>

          <div class="battery-section">
            <div class="battery-label">
              <span>Battery</span>
              <span style="color:${color};font-weight:600">${soc}%</span>
            </div>
            <div class="battery-track">
              <div class="battery-fill" style="width:${soc}%;background:${color}"></div>
            </div>
          </div>

          <div class="metrics">
            <div class="metric">
              <div class="metric-value">${fmt(d.cadence)}</div>
              <div class="metric-label">Cadence rpm</div>
            </div>
            <div class="metric">
              <div class="metric-value">${fmt(d.rider_power)}</div>
              <div class="metric-label">Power W</div>
            </div>
            <div class="metric">
              <div class="metric-value">${fmt(d.odometer_km, 1)}</div>
              <div class="metric-label">Odometer km</div>
            </div>
            <div class="metric">
              <div class="metric-value">${fmt(d.ambient_lux, 0)}</div>
              <div class="metric-label">Brightness lx</div>
            </div>
          </div>

          <div class="sensors">
            ${chip('💡', 'Light on',       d.bike_light)}
            ${chip('🏃', 'In motion',      d.in_motion)}
            ${chip('🔌', 'Charging',       d.charger_connected)}
            ${chip('🔒', 'Locked',         d.system_locked)}
            ${chip('🔋', 'Light reserve',  d.light_reserve,       true)}
            ${chip('🔧', 'Diagnosis',      d.diagnosis_active,    true)}
          </div>

          ${!online && hasData && b.last_seen ? `
            <div class="last-seen" data-last-seen="${b.last_seen}">
              Last seen ${timeAgo(b.last_seen)}
            </div>` : ''}
          ${!online && !hasData ? `
            <div class="last-seen">No data received yet</div>` : ''}
        </div>`;
      }).join("");
    }
  </script>
</body>
</html>
"""

# ── App & state ───────────────────────────────────────────────────────────────

app = Flask(__name__)

_MUTATING_METHODS = {"POST", "PUT", "DELETE", "PATCH"}

_state: dict[str, dict] = {}   # slug → {name, available, data}
_lock = threading.Lock()
_subscribers: list[queue.Queue] = []

# Set by _start_mqtt so the /pair route can publish the pairing command.
_mqtt_client = None
_base_topic = "bosch_ebike"
_pairing_active = False        # last-seen pairing-window state


def configure_security(
    flask_app: Flask,
    *,
    username: str | None = None,
    password: str | None = None,
    api_token: str | None = None,
) -> None:
    """Configure optional Basic / Bearer authentication on the Flask app."""
    eff_password = (
        os.environ.get("EBIKE_DASHBOARD_PASSWORD", "") if password is None else password
    ).strip()
    eff_username = (
        os.environ.get("EBIKE_DASHBOARD_USERNAME", "") if username is None else username
    ).strip() or "admin"
    eff_token = (
        os.environ.get("EBIKE_DASHBOARD_API_TOKEN", "") if api_token is None else api_token
    ).strip()

    flask_app.config["DASHBOARD_AUTH_USERNAME"] = eff_username
    flask_app.config["DASHBOARD_AUTH_PASSWORD"] = eff_password
    flask_app.config["DASHBOARD_AUTH_TOKEN"] = eff_token


def _is_same_origin(origin: str, host: str) -> bool:
    parsed = urlsplit(origin.strip())
    if parsed.scheme.lower() not in {"http", "https"} or not parsed.netloc:
        return False
    return parsed.netloc.lower() == (host or "").lower()


def _is_authenticated() -> bool:
    username = app.config.get("DASHBOARD_AUTH_USERNAME", "admin")
    password = app.config.get("DASHBOARD_AUTH_PASSWORD", "")
    api_token = app.config.get("DASHBOARD_AUTH_TOKEN", "")

    if not password and not api_token:
        return True

    auth_header = request.headers.get("Authorization", "")

    if api_token:
        api_key = request.headers.get("X-API-Key", "")
        if api_key and hmac.compare_digest(api_key, api_token):
            return True
        if auth_header.lower().startswith("bearer "):
            token = auth_header[7:].strip()
            if token and hmac.compare_digest(token, api_token):
                return True

    if password and auth_header.lower().startswith("basic "):
        encoded = auth_header[6:].strip()
        try:
            decoded = base64.b64decode(encoded, validate=True).decode("utf-8")
        except Exception:
            return False
        user, sep, pwd = decoded.partition(":")
        if sep == ":" and hmac.compare_digest(user, username) and hmac.compare_digest(pwd, password):
            return True

    return False


@app.before_request
def _enforce_request_security():
    if not _is_authenticated():
        headers = {"Content-Type": "application/json"}
        if app.config.get("DASHBOARD_AUTH_PASSWORD"):
            headers["WWW-Authenticate"] = 'Basic realm="Bosch eBike Dashboard"'
        return (
            json.dumps({"status": "error", "message": "Authentication required"}),
            401,
            headers,
        )

    if request.method in _MUTATING_METHODS:
        origin = request.headers.get("Origin")
        if origin is not None and not _is_same_origin(origin, request.host):
            return (
                json.dumps({"status": "error", "message": "Cross-origin request blocked"}),
                403,
                {"Content-Type": "application/json"},
            )
        sec_fetch_site = request.headers.get("Sec-Fetch-Site", "").lower()
        if sec_fetch_site == "cross-site":
            return (
                json.dumps({"status": "error", "message": "Cross-site request blocked"}),
                403,
                {"Content-Type": "application/json"},
            )
    return None


@app.after_request
def _add_security_headers(response: Response) -> Response:
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "DENY")
    response.headers.setdefault("Referrer-Policy", "no-referrer")
    return response


configure_security(app)


def _push(payload: str) -> None:
    """Push a JSON string to all connected SSE clients."""
    dead = []
    for q in _subscribers:
        try:
            q.put_nowait(payload)
        except queue.Full:
            dead.append(q)
    for q in dead:
        try:
            _subscribers.remove(q)
        except ValueError:
            pass


# ── MQTT ──────────────────────────────────────────────────────────────────────

def _start_mqtt(config: dict, name_map: dict[str, str]) -> None:
    """Subscribe to MQTT and populate _state."""
    mqtt_cfg = config["mqtt"]
    base     = mqtt_cfg.get("base_topic", "bosch_ebike").rstrip("/")

    if hasattr(mqtt, "CallbackAPIVersion"):
        client = mqtt.Client(
            mqtt.CallbackAPIVersion.VERSION1,
            client_id="bosch-ebike-dashboard",
            clean_session=False,
        )
    else:
        client = mqtt.Client(client_id="bosch-ebike-dashboard", clean_session=False)
    if mqtt_cfg.get("username"):
        client.username_pw_set(mqtt_cfg["username"], mqtt_cfg.get("password"))

    pairing_state_topic = f"{base}/bridge/pairing/state"

    def on_connect(c, *_):
        c.subscribe(f"{base}/+/state")
        c.subscribe(f"{base}/+/availability")
        c.subscribe(pairing_state_topic)

    def on_message(c, userdata, msg):
        global _pairing_active
        # Pairing-window state → push to clients so the button reflects it.
        if msg.topic == pairing_state_topic:
            _pairing_active = (msg.payload.decode() == "on")
            _push(json.dumps({"slug": "_pairing", "active": _pairing_active}))
            return

        parts = msg.topic.split("/")
        if len(parts) < 3:
            return
        slug = parts[-2]
        kind = parts[-1]

        with _lock:
            if slug not in _state:
                _state[slug] = {
                    "slug":      slug,
                    "name":      name_map.get(slug, slug.replace("_", ":")),
                    "available": False,
                    "data":      {},
                }
            if kind == "availability":
                _state[slug]["available"] = (msg.payload.decode() == "online")
            elif kind == "state":
                try:
                    _state[slug]["data"] = json.loads(msg.payload)
                    _state[slug]["last_seen"] = time.time()  # timestamp of last live data
                except (json.JSONDecodeError, ValueError):
                    pass
            snap = dict(_state[slug])

        _push(json.dumps(snap))

    client.on_connect = on_connect
    client.on_message = on_message
    client.connect_async(mqtt_cfg["broker"], int(mqtt_cfg.get("port", 1883)))
    client.loop_start()

    global _mqtt_client, _base_topic
    _mqtt_client = client
    _base_topic = base


# ── Routes ────────────────────────────────────────────────────────────────────

@app.route("/")
def index():
    return render_template_string(HTML)


@app.route("/pair", methods=["POST"])
def pair():
    """Open the bridge's pairing window by publishing the pairing command.

    This is the same command topic the Home Assistant 'Start pairing' button
    uses, so the dashboard button and the HA button do exactly the same thing.
    """
    if _mqtt_client is None:
        return ("MQTT not ready", 503)
    _mqtt_client.publish(f"{_base_topic}/bridge/pairing/set", "PRESS")
    return ("", 204)


@app.route("/logo.png")
def logo():
    """Serve the Bosch eBike Systems logo shown in the dashboard header."""
    if not os.path.isfile(LOGO_PATH):
        abort(404)
    return send_file(LOGO_PATH, mimetype="image/png")


@app.route("/stream")
def stream():
    """SSE endpoint — keeps connection open and pushes state updates."""
    def generate():
        q: queue.Queue = queue.Queue(maxsize=50)
        _subscribers.append(q)

        # Send current state of all known bikes immediately on connect
        with _lock:
            for bike in _state.values():
                yield f"data: {json.dumps(bike)}\n\n"
        # And the current pairing-window state, so the button reflects reality.
        yield f"data: {json.dumps({'slug': '_pairing', 'active': _pairing_active})}\n\n"

        try:
            while True:
                try:
                    payload = q.get(timeout=25)
                    yield f"data: {payload}\n\n"
                except queue.Empty:
                    yield ": keepalive\n\n"   # prevent proxy timeouts
        finally:
            try:
                _subscribers.remove(q)
            except ValueError:
                pass

    return Response(
        generate(),
        mimetype="text/event-stream",
        headers={
            "Cache-Control":  "no-cache",
            "X-Accel-Buffering": "no",   # disable nginx buffering if present
        },
    )


@app.route("/api/state")
def api_state():
    """JSON snapshot of all bike states — useful for debugging."""
    with _lock:
        return json.dumps(list(_state.values())), 200, {"Content-Type": "application/json"}


# ── Entry point ───────────────────────────────────────────────────────────────

def main() -> None:
    config_path = "/etc/bosch-ebike-bridge/config.yaml"
    if len(sys.argv) > 1:
        config_path = sys.argv[1]

    with open(config_path) as fh:
        config = yaml.safe_load(fh)

    # Build slug → friendly name map from config bikes list
    def _slug(addr: str) -> str:
        return addr.replace(":", "_").lower()

    name_map = {
        _slug(b["address"]): b.get("name", b["address"])
        for b in config.get("bikes", [])
    }

    configure_security(
        app,
        username=os.environ.get("EBIKE_DASHBOARD_USERNAME") or config.get("dashboard_username") or "",
        password=os.environ.get("EBIKE_DASHBOARD_PASSWORD") or config.get("dashboard_password") or "",
        api_token=os.environ.get("EBIKE_DASHBOARD_API_TOKEN") or config.get("dashboard_api_token") or "",
    )

    _start_mqtt(config, name_map)

    host = os.environ.get("EBIKE_DASHBOARD_HOST") or config.get("dashboard_host", "0.0.0.0")
    port = int(os.environ.get("EBIKE_DASHBOARD_PORT") or config.get("dashboard_port", 8080))
    print(f"Dashboard running at http://e-bike-bridge.local:{port} (bound to {host}:{port})")
    app.run(host=host, port=port, threaded=True)


if __name__ == "__main__":
    main()
