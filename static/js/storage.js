// Almacenamiento: cuánto ocupa cada área y la limpieza en dos fases.
// /api/storage/summary mide; /preview arma la lista exacta (con un token);
// /delete borra exactamente esa lista, menos lo que se destilde aquí.
(function () {
  const PRESETS = {
    week: { title: "Más de 1 semana", body: { areas: ["temp", "competitivo", "edits"],
      include: ["temp", "extras", "discarded", "tmp_runs", "intermediates", "duplicates"], older_than_days: 7 } },
    extras: { title: "Solo clips de _extras (más de 1 semana)", body: { areas: ["competitivo"],
      include: ["extras"], older_than_days: 7 } },
    failed: { title: "Corridas fallidas y descartados", body: { areas: ["competitivo", "edits"],
      include: ["tmp_runs", "discarded"], older_than_days: 0 } },
    dups: { title: "Duplicados", body: { areas: ["competitivo", "edits", "highlights", "recordings"],
      include: ["duplicates"], older_than_days: 0 } },
    recordings: { title: "Grabaciones de Overwolf", body: { areas: ["recordings"], include: ["recordings"] } },
  };
  let kinds = {};
  let plan = null;            // the last preview

  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) =>
    ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  const size = (b) => {
    if (!b) return "0";
    if (b >= 1e9) return `${(b / 1e9).toFixed(b >= 1e11 ? 0 : 1)} GB`;
    if (b >= 1e6) return `${Math.round(b / 1e6)} MB`;
    return `${Math.max(1, Math.round(b / 1e3))} KB`;
  };
  const date = (t) => (t ? new Date(t * 1000).toLocaleDateString("es", { day: "numeric", month: "short" }) : "—");

  function paintDisk(d) {
    const pct = d.total ? (d.used / d.total) * 100 : 0;
    el("st-disk-text").innerHTML = `Disco ${esc(d.path)} <strong>${size(d.free)} libres</strong> de ${size(d.total)}`;
    el("st-disk-bar").style.width = `${pct.toFixed(1)}%`;
    el("st-disk-bar").classList.toggle("st-bar-low", d.free < 80e9);
  }

  function areaCard(a) {
    const b = a.buckets || {};
    const sub = a.exists
      ? `<span class="st-age"><span>más de 30 días</span><b>${size(b.gt30)}</b></span>
         <span class="st-age"><span>7 a 30 días</span><b>${size(b.d7_30)}</b></span>
         <span class="st-age"><span>menos de 7</span><b>${size(b.lt7)}</b></span>`
      : `<span class="mt-stat-sub">la carpeta no existe</span>`;
    return `<div class="card tl-stat${a.id === "competitivo" ? " tl-stat-accent" : ""}">
      <span class="tl-stat-num">${size(a.size)}</span>
      <span class="tl-stat-label">${esc(a.label)}</span>
      ${sub}
      ${a.note ? `<span class="mt-stat-sub st-note">${esc(a.note)}</span>` : ""}
    </div>`;
  }

  function render(data) {
    kinds = data.kinds || {};
    paintDisk(data.disk);
    const areas = Object.fromEntries(data.areas.map((a) => [a.id, a]));
    el("st-areas").innerHTML = data.areas.map(areaCard).join("");
    const k = (g, name) => size((g.kinds || {})[name]);
    el("st-comp").innerHTML = (areas.competitivo.groups || []).map((g) => `<tr>
      <td>${esc(g.day || "—")}</td><td>${esc(g.match || "—")}</td><td>${size(g.size)}</td>
      <td>${k(g, "main_videos")}</td><td>${k(g, "extras")}</td><td>${k(g, "discarded")}</td>
      <td>${k(g, "tmp_runs")}</td><td class="mt-nowrap">${date(g.last_modified)}</td></tr>`).join("")
      || `<tr><td colspan="8" class="hint">Sin resúmenes.</td></tr>`;
    el("st-edits").innerHTML = (areas.edits.groups || []).map((g) => `<tr>
      <td>${esc(g.name || "(sueltos)")}</td><td>${size(g.size)}</td><td>${k(g, "intermediates")}</td>
      <td class="mt-nowrap">${date(g.last_modified)}</td></tr>`).join("")
      || `<tr><td colspan="4" class="hint">Sin edits.</td></tr>`;
    el("st-rec").innerHTML = (areas.recordings.groups || []).map((g) => `<tr>
      <td>${esc(g.name)}</td><td>${esc(g.campeon || "—")}</td><td>${esc(g.kda || "—")}</td>
      <td>${esc(g.resultado || "—")}</td><td>${size(g.size)}</td><td class="mt-nowrap">${date(g.last_modified)}</td></tr>`).join("")
      || `<tr><td colspan="6" class="hint">Sin grabaciones.</td></tr>`;
    el("st-foot").textContent = `Medido en ${(data.ms / 1000).toFixed(1)} s.` +
      (data.retention_days ? ` Retención automática: ${data.retention_days} días.` : " Retención automática apagada.");
  }

  async function load() {
    el("st-loading").classList.remove("hidden");
    try {
      const r = await fetch("/api/storage/summary");
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || r.statusText);
      render(data);
      el("st-body").classList.remove("hidden");
    } catch (e) {
      el("st-disk-text").textContent = `No pude medir: ${e.message}`;
    } finally {
      el("st-loading").classList.add("hidden");
    }
  }

  // --- preview -------------------------------------------------------------------------------

  function groupKey(i) {
    const area = { temp: "Temporales", competitivo: "Competitivo", edits: "Edits",
      highlights: "Highlights", recordings: "Grabaciones" }[i.area] || i.area;
    return [area, i.group, i.sub].filter(Boolean).join(" · ");
  }

  function paintPreview() {
    const groups = new Map();
    plan.items.forEach((it, n) => {
      const key = groupKey(it);
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(n);
    });
    el("st-groups").innerHTML = [...groups.entries()].map(([key, idx], g) => {
      const bytes = idx.reduce((a, n) => a + plan.items[n].size, 0);
      const rows = idx.map((n) => {
        const it = plan.items[n];
        const why = it.meta && it.meta.duplicate_of ? ` <span class="mt-detail">(copia de ${esc(it.meta.duplicate_of)})</span>` : "";
        return `<label class="st-file"><input type="checkbox" data-n="${n}" checked>
          <span class="st-file-name">${esc(it.rel)}${why}</span>
          <span class="st-file-kind">${esc(kinds[it.kind] || it.kind)}</span>
          <span class="st-file-size">${size(it.size)}</span>
          <span class="st-file-date">${date(it.mtime)}</span></label>`;
      }).join("");
      return `<details class="st-group"><summary>
          <input type="checkbox" data-group="${g}" checked>
          <span class="st-group-name">${esc(key)}</span>
          <span class="st-group-meta">${idx.length} archivo${idx.length === 1 ? "" : "s"} · ${size(bytes)}</span>
        </summary><div class="st-files" data-files="${g}">${rows}</div></details>`;
    }).join("") || `<p class="hint">No hay nada que borrar con este filtro.</p>`;
    tally();
  }

  function selected() {
    return plan ? [...el("st-groups").querySelectorAll("input[data-n]")].filter((c) => c.checked)
      .map((c) => plan.items[Number(c.dataset.n)]) : [];
  }

  function tally() {
    const sel = selected();
    const bytes = sel.reduce((a, it) => a + it.size, 0);
    el("st-preview-total").textContent = plan.count
      ? `${sel.length} de ${plan.count} archivos seleccionados · ${size(bytes)} de ${size(plan.bytes)}`
      : "";
    el("st-delete").disabled = sel.length === 0;
    el("st-groups").querySelectorAll("input[data-group]").forEach((box) => {
      const files = [...el("st-groups").querySelectorAll(`[data-files="${box.dataset.group}"] input`)];
      const on = files.filter((f) => f.checked).length;
      box.checked = on === files.length;
      box.indeterminate = on > 0 && on < files.length;
    });
  }

  async function runPreset(name) {
    const p = PRESETS[name];
    const body = { ...p.body };
    let title = p.title;
    if (name === "recordings") {
      body.older_than_days = Math.max(1, Number(el("st-rec-days").value) || 30);
      title += ` de más de ${body.older_than_days} días`;
    }
    el("st-preview").classList.remove("hidden");
    el("st-result").classList.add("hidden");
    el("st-preview-title").textContent = title;
    el("st-preview-total").textContent = "Armando la lista…";
    el("st-groups").innerHTML = "";
    el("st-delete").disabled = true;
    try {
      const r = await fetch("/api/storage/preview", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || r.statusText);
      plan = data;
      el("st-all").checked = true;
      const busy = el("st-preview-busy");
      busy.classList.toggle("hidden", !data.busy.length);
      busy.textContent = data.busy.length
        ? `${data.busy.length} archivo(s) quedaron fuera porque hay un trabajo corriendo que escribe en su carpeta.` : "";
      paintPreview();
    } catch (e) {
      plan = null;
      el("st-preview-total").textContent = `No pude armar la lista: ${e.message}`;
    }
  }

  // --- delete --------------------------------------------------------------------------------

  function askDelete() {
    const sel = selected();
    const bytes = sel.reduce((a, it) => a + it.size, 0);
    el("st-modal-text").textContent =
      `Vas a borrar ${sel.length} archivo${sel.length === 1 ? "" : "s"} (${size(bytes)}) de forma permanente.`;
    el("st-modal").classList.remove("hidden");
    el("st-confirm").focus();
  }

  async function doDelete() {
    el("st-modal").classList.add("hidden");
    const keep = new Set(selected().map((it) => it.path));
    const exclude = plan.items.filter((it) => !keep.has(it.path)).map((it) => it.path);
    el("st-delete").disabled = true;
    const box = el("st-result");
    box.classList.remove("hidden");
    box.innerHTML = `<p class="hint">Borrando…</p>`;
    try {
      const r = await fetch("/api/storage/delete", { method: "POST",
        headers: { "Content-Type": "application/json" }, body: JSON.stringify({ token: plan.token, exclude }) });
      const data = await r.json();
      if (!r.ok) throw new Error(data.error || r.statusText);
      const skipped = data.skipped.length
        ? `<details><summary>${data.skipped.length} no se borraron</summary><ul class="st-skipped">${
          data.skipped.slice(0, 200).map((s) => `<li>${esc(s.path)} — ${esc(s.reason)}</li>`).join("")}</ul></details>` : "";
      box.innerHTML = `<h3>Listo</h3>
        <p>Liberaste <strong>${size(data.bytes)}</strong> (${data.deleted} archivo${data.deleted === 1 ? "" : "s"}${data.removed_dirs
          ? `, ${data.removed_dirs} carpetas vacías` : ""}). Disco ${esc(data.disk.path)} <strong>${size(data.disk.free)} libres</strong>.</p>${skipped}`;
      paintDisk(data.disk);
      plan = null;
      el("st-preview").classList.add("hidden");
      load();
    } catch (e) {
      box.innerHTML = `<p class="mt-bad">No se borró nada: ${esc(e.message)}</p>`;
      el("st-delete").disabled = false;
    }
  }

  // Fixed overlay: it must live in <body>; inside the view an ancestor with a
  // transform would make it scroll away with the page.
  document.body.appendChild(el("st-modal"));
  el("st-reload").addEventListener("click", load);
  document.querySelectorAll("[data-preset]").forEach((b) =>
    b.addEventListener("click", () => runPreset(b.dataset.preset)));
  el("st-groups").addEventListener("change", (ev) => {
    const g = ev.target.dataset.group;
    if (g !== undefined) {
      el("st-groups").querySelectorAll(`[data-files="${g}"] input`).forEach((c) => { c.checked = ev.target.checked; });
    }
    tally();
  });
  el("st-groups").addEventListener("click", (ev) => {        // the group checkbox must not fold the <details>
    if (ev.target.matches("summary input")) ev.stopPropagation();
  });
  el("st-all").addEventListener("change", (ev) => {
    el("st-groups").querySelectorAll("input[type=checkbox]").forEach((c) => { c.checked = ev.target.checked; });
    tally();
  });
  el("st-delete").addEventListener("click", askDelete);
  el("st-confirm").addEventListener("click", doDelete);
  el("st-modal").addEventListener("click", (ev) => {
    if (ev.target.hasAttribute("data-close")) el("st-modal").classList.add("hidden");
  });
  document.addEventListener("keydown", (ev) => {
    if (ev.key === "Escape") el("st-modal").classList.add("hidden");
  });

  document.querySelector('[data-target="view-storage"]').addEventListener("click", () => load());
})();
