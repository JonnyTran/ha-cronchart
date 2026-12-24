"""Render a chart to PNG without Home Assistant.

.venv/bin/python tools/render.py chart.yaml --data response.json --width 360,1000 -o /tmp/out

--data is the API's response, or the list of rows of statistics; with several
requests, one object {name: response}.
cronchart/preview returns it as `response` with full: true.
The theme and fonts are stand-ins for Home Assistant's.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import sys
import tempfile
import time
import urllib.request
from contextlib import suppress
from pathlib import Path

import aiohttp
from aiohttp import web

ROOT = Path(__file__).parent.parent
sys.path.insert(0, str(ROOT))
from custom_components.cronchart import chart, coordinator, document  # noqa: E402

APEX_URL = "https://github.com/RomRider/apexcharts-card/releases/download/v3.2.0/apexcharts-card.js"
APEX_SHA256 = "9ecb31ae74bc6d91e0e0457574c920c9aacae019d3ad215935e3d4fa8d2c44d9"
APEX = ROOT / ".cache" / "apexcharts-card-3.2.0.js"
CHROMIUM = "chromium_headless_shell-*/*/*headless*shell"
ENTITY = "sensor.cronchart_render"
TIMEOUT = 30
THEMES = {
    "dark": "--primary-text-color:#e1e1e1;--secondary-text-color:#9b9b9b;--card-background-color:#1c1c1c;--divider-color:#e1e1e11f;--page:#111",
    "light": "--primary-text-color:#141414;--secondary-text-color:#5e5e5e;--card-background-color:#fff;--divider-color:#0000001f;--page:#fafafa",
}
PAGE = """<!doctype html><meta charset=utf8><style>
html{%(theme)s;--primary-color:#03a9f4;--accent-color:#ff9800;--error-color:#db4437;--warning-color:#ffa600;--success-color:#43a047}
body{margin:0;background:var(--page);color:var(--primary-text-color);font:14px Roboto,sans-serif}
#root{width:%(width)dpx}cronchart-card{display:block}
</style><div id=root></div><script>
const errors = [];
addEventListener('error', e => errors.push(e.message));
addEventListener('unhandledrejection', e => errors.push(String(e.reason?.message ?? e.reason)));
// apexcharts-card only warns when a data_generator fails, and keeps showing "Loading..."
const warn = console.warn; console.warn = (...a) => { errors.push(...a.filter(x => x instanceof Error).map(e => e.message)); warn(...a); };
const log = console.error; console.error = (...a) => { errors.push(a.map(x => x?.message ?? String(x)).join(' ')); log(...a); };
customElements.define('ha-card', class extends HTMLElement { connectedCallback() { this.style.cssText += ';display:block;position:relative;box-sizing:border-box;background:var(--card-background-color);border:1px solid var(--divider-color);border-radius:12px'; } });
window.loadCardHelpers = async () => ({createCardElement: c => { const e = document.createElement(c.type.replace('custom:', '')); e.setConfig(c); return e; }});
const texts = (n, out = []) => {
  if (n.matches?.('ha-alert, hui-warning, hui-error-card, [role=alert]')) out.push(n.textContent.trim());
  for (const c of [...(n.shadowRoot?.children ?? []), ...(n.children ?? [])]) texts(c, out);
  return out;
};
const find = (n, sel) => {
  for (const c of [...(n.shadowRoot?.children ?? []), ...n.children]) { const hit = c.matches(sel) ? c : find(c, sel); if (hit) return hit; }
};
window.report = () => {
  const card = document.querySelector('cronchart-card'), shown = texts(root);
  return JSON.stringify({drawn: !!(card && find(card, '.apexcharts-svg')), height: card?.getBoundingClientRect().height ?? 0, errors: [...new Set([...errors, ...shown])]});
};
</script><script type=module>
await import('/apexcharts-card.js');
await import('/cronchart-card.js');
const data = await (await fetch('/data.json')).json();
const now = new Date().toISOString();
const card = document.createElement('cronchart-card');
card.setConfig({chart: 'render'});
card.hass = {
  states: {[data.entity]: {entity_id: data.entity, state: now, attributes: {revision: 1}, last_changed: now, last_updated: now}},
  config: {time_zone: 'UTC', unit_system: {}, version: '2026.12.3', components: [], state: 'RUNNING'}, language: 'en',
  locale: {language: 'en', number_format: 'language', time_format: '24', first_weekday: 'monday', time_zone: 'local'},
  themes: {darkMode: %(dark)s, themes: {}}, selectedTheme: {}, user: {name: 'render', is_admin: false}, entities: {}, devices: {}, areas: {}, floors: {},
  localize: k => k, formatEntityState: s => s.state, formatEntityName: s => s.entity_id,
  callWS: async m => m.type === 'cronchart/card' ? {entity: data.entity, revision: 1, card: data.card}
    : m.type === 'cronchart/rows' ? (data.rows[m.series] ?? []).filter(r => r[0] >= m.start && r[0] <= m.end) : [],
  callApi: async () => [],
  connection: {subscribeEvents: async () => () => {}, subscribeMessage: async () => () => {}, addEventListener() {}, removeEventListener() {}},
};
root.append(card);
</script>"""


def browsers() -> list[Path]:
    return sorted((Path.home() / ".cache/ms-playwright").glob(CHROMIUM))


class _Hass:
    async def async_add_executor_job(self, func, *args):
        return func(*args)


async def build(text: str, data) -> dict:
    """What cronchart/card and cronchart/rows would answer for this response."""
    doc = document.parse(text)
    keep = document.check(doc, "http://render.invalid")
    records, series, dropped, variables = await coordinator.async_extract(
        _Hass(), doc, data, int((time.time() - keep) * 1000)
    )
    print(f"{len(records)} records, {sum(map(len, series.values()))} points, {dropped} dropped")
    return {
        "entity": ENTITY,
        "card": chart.build_card(doc["chart"], doc, ENTITY, sorted(series), variables),
        "rows": {
            name: [[ts, *json.loads(points[ts])] for ts in sorted(points)]
            for name, points in series.items()
        },
    }


def apexcharts_card() -> Path:
    if not APEX.exists():
        with urllib.request.urlopen(APEX_URL, timeout=60) as response:
            content = response.read()
        if hashlib.sha256(content).hexdigest() != APEX_SHA256:
            raise SystemExit(f"unexpected content at {APEX_URL}")
        APEX.parent.mkdir(exist_ok=True)
        APEX.write_bytes(content)
    return APEX


async def serve(data: dict) -> tuple[web.AppRunner, str]:
    async def page(request):
        theme = request.query["theme"]
        values = {"theme": THEMES[theme], "dark": str(theme == "dark").lower(), "width": int(request.query["width"])}
        return web.Response(text=PAGE % values, content_type="text/html")

    async def answer(_):
        return web.json_response(data)

    async def file(request):
        own = ROOT / "custom_components" / "cronchart" / "cronchart-card.js"
        return web.FileResponse(own if request.path == "/cronchart-card.js" else APEX)

    app = web.Application()
    app.router.add_get("/", page)
    app.router.add_get("/data.json", answer)
    app.router.add_get("/{name}.js", file)
    runner = web.AppRunner(app)
    await runner.setup()
    site = web.TCPSite(runner, "127.0.0.1", 0)
    await site.start()
    return runner, f"http://127.0.0.1:{runner.addresses[0][1]}"


async def shoot(base: str, args, profile: str) -> bool:
    found = browsers()
    if not found:
        raise SystemExit("no Chromium: run npx playwright install chromium-headless-shell")
    browser = await asyncio.create_subprocess_exec(
        found[-1], "--headless", "--no-sandbox", "--disable-gpu", "--hide-scrollbars",
        f"--user-data-dir={profile}", "--remote-debugging-port=0", "about:blank",
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(TIMEOUT):
            port = Path(profile) / "DevToolsActivePort"
            while not port.exists() or not port.read_text().strip():
                await asyncio.sleep(0.05)
        address = f"http://127.0.0.1:{port.read_text().splitlines()[0]}/json/new"
        # shortcut: one tab per picture, all at once; limit them if someone asks for dozens
        async with aiohttp.ClientSession() as session:
            shots = [
                _shot(session, address, base, args, theme, width)
                for theme in args.theme
                for width in args.width
            ]
            results = await asyncio.gather(*shots)
    finally:
        with suppress(ProcessLookupError):
            browser.terminate()
        await browser.wait()
    for path, size, problems in results:
        print(f"{path}  {size}")
        for problem in problems:
            print(f"  error: {problem}")
    return not any(problems for _, _, problems in results)


async def _shot(session, address: str, base: str, args, theme: str, width: int):
    async with session.put(address) as response:
        target = (await response.json())["webSocketDebuggerUrl"]
    async with session.ws_connect(target, max_msg_size=0) as ws:
        number = 0

        async def call(method, **params):
            nonlocal number
            number += 1
            await ws.send_json({"id": number, "method": method, "params": params})
            while (reply := await ws.receive_json()).get("id") != number:
                pass
            if "error" in reply:
                raise RuntimeError(f"{method}: {reply['error']['message']}")
            return reply["result"]

        async def report():
            result = (await call("Runtime.evaluate", expression="window.report?.()"))["result"]
            return json.loads(result.get("value") or '{"drawn": false, "height": 0, "errors": []}')

        view = {"width": args.viewport or width, "height": 900, "deviceScaleFactor": 2, "mobile": False}
        await call("Emulation.setDeviceMetricsOverride", **view)
        # a tab in the background would not run animation frames
        await call("Emulation.setFocusEmulationEnabled", enabled=True)
        await call("Page.navigate", url=f"{base}/?theme={theme}&width={width}")
        for _ in range(TIMEOUT * 4):
            await asyncio.sleep(0.25)
            seen = await report()
            if seen["drawn"] or seen["errors"]:
                break
        # the entry animation and a redraw after fonts or size settle
        await asyncio.sleep(1.5)
        seen = await report()
        height = max(1, round(seen["height"]))
        clip = {"x": 0, "y": 0, "width": width, "height": height, "scale": 1}
        shot = await call("Page.captureScreenshot", clip=clip, captureBeyondViewport=True)
        path = args.out / f"{args.chart.stem}-{width}-{theme}.png"
        path.write_bytes(base64.b64decode(shot["data"]))
        problems = seen["errors"] or ([] if seen["drawn"] else ["nothing was drawn"])
        return path, f"{width}x{height}", problems


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("chart", type=Path)
    parser.add_argument("--data", type=Path, required=True)
    parser.add_argument("--width", type=lambda s: [int(w) for w in s.split(",")], default=[360, 500, 1000])
    parser.add_argument("--theme", type=lambda s: s.split(","), default=["dark"])
    parser.add_argument("--viewport", type=int, help="browser width, when the card is narrower than the screen")
    parser.add_argument("-o", "--out", type=Path, required=True)
    args = parser.parse_args()
    if unknown := set(args.theme) - set(THEMES):
        parser.error(f"unknown theme: {', '.join(unknown)}")
    args.out.mkdir(parents=True, exist_ok=True)
    try:
        data = await build(args.chart.read_text(), json.loads(args.data.read_text()))
    except Exception as err:  # noqa: BLE001 - any bad chart or response ends here
        print(f"error: {err}")
        return 1
    apexcharts_card()
    runner, base = await serve(data)
    try:
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
            return 0 if await shoot(base, args, profile) else 1
    finally:
        await runner.cleanup()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
