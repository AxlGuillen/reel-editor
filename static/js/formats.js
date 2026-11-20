// Formatos fijos: elegir la configuración de un video, validarla, renderizarla,
// seguir el progreso, leer el manifest y abrir el video. Lo mismo que el CLI
// (python -m modules.formats render <config.json>).
(function () {
  const API = "/api/formats";
  let jobId = null;
  let timer = null;

  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const secs = (v) => (v == null ? "—" : `${Math.floor(v / 60)}:${String(Math.round(v % 60)).padStart(2, "0")}`);

  async function post(path, body) {
    const r = await fetch(API + path, { method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body || {}) });
    const data = await r.json().catch(() => ({}));
    if (!r.ok) throw Object.assign(new Error(data.error || r.statusText), { data });
    return data;
  }

  function problems(text) {
    const box = el("fx-problems");
    box.classList.toggle("hidden", !text);
    box.textContent = text || "";
  }

  async function loadCatalog() {
    try {
      const [cat, recent] = await Promise.all([fetch(API + "/recipes").then((r) => r.json()),
        fetch(API + "/configs").then((r) => r.json())]);
      el("fx-recipes").innerHTML = cat.recetas.map((r) => `<tr><td><code>${esc(r.id)}</code></td>
        <td>${esc(r.version)}</td><td>${esc(r.motor)}</td><td>${esc(r.descripcion || r.nombre)}</td></tr>`).join("");
      el("fx-catalog").textContent = `Marcas: ${cat.marcas.map((m) => m.id).join(", ")} · Fuentes: ${
        cat.fuentes.map((f) => f.id).join(", ")}. Están en assets/formats.`;
      el("fx-recent").innerHTML = recent.configs.map((c) =>
        `<option value="${esc(c.path)}">${esc(c.titulo || c.receta)}</option>`).join("");
      if (!el("fx-config").value && recent.configs.length) el("fx-config").value = recent.configs[0].path;
    } catch (e) {
      el("fx-catalog").textContent = `No pude leer las recetas: ${e.message}`;
    }
  }

  async function validate() {
    problems("");
    const info = el("fx-info");
    info.classList.add("hidden");
    try {
      const d = await post("/validate", { config: el("fx-config").value });
      const extra = d.motor === "diario"
        ? `${secs(d.duracion)} · ${d.laminas} láminas · ${d.tramos} tramos abajo`
        : `${d.jugadas} jugadas`;
      info.innerHTML = `<strong>Válida.</strong> ${esc(d.titulo || "")} · receta <code>${esc(d.receta)}</code>
        v${esc(d.version)} · marca <code>${esc(d.marca)}</code> · ${extra}<br>
        <span class="hint">Sale en ${esc(d.salida)}</span>`;
      info.classList.remove("hidden");
      return true;
    } catch (e) {
      problems(e.message);
      return false;
    }
  }

  async function render() {
    problems("");
    el("fx-result").classList.add("hidden");
    try {
      const d = await post("/render", { config: el("fx-config").value });
      jobId = d.job_id;
      el("fx-progress-card").classList.remove("hidden");
      el("fx-render").disabled = true;
      poll();
    } catch (e) {
      problems(e.message);
    }
  }

  async function poll() {
    clearTimeout(timer);
    try {
      const r = await fetch(`${API}/status/${jobId}`);
      const s = await r.json();
      if (!r.ok) throw new Error(s.error || r.statusText);
      el("fx-progress").style.width = `${s.progress || 0}%`;
      el("fx-stage").textContent = `${s.progress || 0}% · ${s.stage || ""}`;
      if (s.status === "done") return done(s.result);
      if (s.status === "error") throw new Error(s.error);
      timer = setTimeout(poll, 1000);
    } catch (e) {
      el("fx-render").disabled = false;
      problems(e.message);
    }
  }

  async function done(res) {
    el("fx-render").disabled = false;
    el("fx-progress").style.width = "100%";
    el("fx-result").classList.remove("hidden");
    el("fx-summary").innerHTML = `${secs(res.duracion)} · ${res.lufs ?? "—"} LUFS<br>
      <span class="hint">${esc(res.video)}</span>`;
    el("fx-video").src = `${API}/video/${jobId}?t=${Date.now()}`;
    try {
      const m = await fetch(`${API}/manifest/${jobId}`).then((r) => r.json());
      el("fx-manifest").textContent = JSON.stringify(m, null, 1);
    } catch (e) {
      el("fx-manifest").textContent = `No pude leer el manifest: ${e.message}`;
    }
  }

  async function open(que) {
    try {
      await post(`/open/${jobId}`, { que });
    } catch (e) {
      problems(e.message);
    }
  }

  el("fx-validate").addEventListener("click", validate);
  el("fx-render").addEventListener("click", render);
  el("fx-open-video").addEventListener("click", () => open("video"));
  el("fx-open-folder").addEventListener("click", () => open("carpeta"));
  document.querySelector('[data-target="view-formats"]').addEventListener("click", loadCatalog);
})();
