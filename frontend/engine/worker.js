// Worker de módulo (ES): o Pyodide atual é distribuído como módulo (pyodide.mjs).
// Motor da versão web: Python (Pyodide) num Web Worker, rodando backend/webcore.py com o mesmo ezdxf da versão local.
// O arquivo do usuário fica na memória deste worker; nada é enviado a servidor.
// Arquivos gerados pelo build (tools/build_web.py): config.json, py.json (fontes Python) e wheels/ (ezdxf).

let ready = null, wc = null, py = null;

async function boot() {
  const cfg = await (await fetch(new URL("config.json", import.meta.url), { cache: "no-cache" })).json();
  const { loadPyodide } = await import(`https://cdn.jsdelivr.net/pyodide/v${cfg.pyodide}/full/pyodide.mjs`);
  py = await loadPyodide();
  await py.loadPackage("micropip");
  const micropip = py.pyimport("micropip");
  await micropip.install(new URL(`wheels/${cfg.wheel}`, import.meta.url).href); // numpy, fonttools… vêm do Pyodide
  const src = await (await fetch(new URL(`py.json?v=${cfg.build}`, import.meta.url))).json();
  py.FS.mkdirTree("/home/pyodide/backend");
  for (const [name, text] of Object.entries(src)) py.FS.writeFile(`/home/pyodide/backend/${name}`, text);
  py.runPython("import sys\nif '/home/pyodide' not in sys.path: sys.path.insert(0, '/home/pyodide')");
  wc = py.pyimport("backend.webcore");
  return JSON.parse(wc.status());
}

let plotReady = null;
function plotSetup() { // só na primeira plotagem: Pillow (addon de desenho) e a fonte do texto
  return (plotReady ||= (async () => {
    await py.loadPackage("pillow");
    const ttf = new Uint8Array(await (await fetch(new URL("fonts/DejaVuSans.ttf", import.meta.url))).arrayBuffer());
    py.FS.mkdirTree("/home/pyodide/fonts");
    py.FS.writeFile("/home/pyodide/fonts/DejaVuSans.ttf", ttf);
    wc.use_fonts("/home/pyodide/fonts");
  })().catch((e) => { plotReady = null; throw e; }));
}

function pyMessage(err) { // última linha do traceback, sem o nome da exceção (o texto completo vai para o console)
  console.error(err);
  const lines = String(err && err.message || err).trim().split("\n").filter(Boolean);
  return (lines[lines.length - 1] || "erro").replace(/^[\w.]*(Error|Exception):\s*/, "");
}

const FN = {
  status: () => ready,
  open: async (name, buf) => { const data = py.toPy(new Uint8Array(buf)); try { return wc.open_bytes(name, data); } finally { data.destroy(); } },
  save: async (json) => wc.save(json),
  import: async (name, buf, fmt) => { const data = py.toPy(new Uint8Array(buf)); try { return wc.import_model(name, data, fmt); } finally { data.destroy(); } },
  plot: async (layout, mono) => { await plotSetup(); return wc.plot_svg(layout, mono); },
  extract: async (kind) => wc.extract(kind),
  sheets: async () => wc.sheet_names(),
  close: async () => { wc.close(); return null; },
};

self.onmessage = async (ev) => {
  const { id, fn, args } = ev.data;
  try {
    if (!ready) ready = boot();
    const st = await ready;
    const result = fn === "status" ? st : await FN[fn](...(args || []));
    self.postMessage({ id, ok: true, result });
  } catch (err) {
    if (fn === "status") ready = null; // permite tentar de novo
    self.postMessage({ id, ok: false, error: pyMessage(err) });
  }
};
