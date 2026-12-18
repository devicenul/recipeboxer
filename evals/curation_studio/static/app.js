// Eval Curation Studio frontend (vanilla ES module; zero inline handlers or untrusted HTML).

const state = {
  tab: "spotcheck",
  spotcheck: {
    tiers: [],
    tier: "T3",
    deckId: "d01",
    mode: "sample",
    items: [],
    counts: null,
    selectedIndex: 0,
  },
  builder: {
    sessions: [],
    draft: null,
    selectedFaces: [],
    activeGroupIndex: 0,
  },
  lightbox: {
    rotation: 0,
    zoomed: false,
  },
};

const PROBLEM_TAG_VALUES = [
  "wrong_pairing",
  "missed_recipe_split",
  "ocr_misread",
  "omitted_line",
  "hallucination",
  "bad_qty_unit",
  "unreadable_card",
];

function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === "className") {
      node.className = v;
    } else if (k === "textContent") {
      node.textContent = v;
    } else if (v !== null && v !== undefined) {
      node.setAttribute(k, String(v));
    }
  }
  for (const ch of children) {
    if (typeof ch === "string") {
      node.appendChild(document.createTextNode(ch));
    } else if (ch) {
      node.appendChild(ch);
    }
  }
  return node;
}

function setStatus(message, isError = false) {
  const box = document.getElementById("live-status");
  box.textContent = message;
  box.style.color = isError ? "var(--err)" : "var(--ok)";
}

async function apiJson(url, options = {}) {
  const resp = await fetch(url, options);
  const text = await resp.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!resp.ok) {
    const msg = (data && data.detail) || `HTTP ${resp.status}`;
    throw new Error(msg);
  }
  return data;
}

// Safari fallback for <dialog closedby="any">
function installClosedByFallback() {
  if ("closedBy" in HTMLDialogElement.prototype) return;
  const outside = (e, dialog) => {
    const r = dialog.getBoundingClientRect();
    return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
  };
  for (const dialog of document.querySelectorAll('dialog[closedby="any"]')) {
    let pressedOutside = false;
    dialog.addEventListener("pointerdown", (e) => {
      pressedOutside = outside(e, dialog);
    });
    dialog.addEventListener("pointerup", (e) => {
      if (pressedOutside && outside(e, dialog)) dialog.close();
    });
  }
}

function openLightbox(src, title) {
  const dialog = document.getElementById("lightbox");
  const img = document.getElementById("lightbox-img");
  document.getElementById("lightbox-title").textContent = title || "Card Image Preview";
  state.lightbox.rotation = 0;
  state.lightbox.zoomed = false;
  img.src = src;
  img.alt = title || "Card scan preview";
  img.classList.remove("zoomed");
  img.style.transform = "";
  dialog.showModal();
}

function confirmAction(title, description) {
  const dialog = document.getElementById("confirm-dialog");
  document.getElementById("confirm-title").textContent = title;
  document.getElementById("confirm-desc").textContent = description;
  dialog.returnValue = "";
  return new Promise((resolve) => {
    const onClose = () => {
      dialog.removeEventListener("close", onClose);
      const result = dialog.returnValue === "confirm";
      dialog.returnValue = "";
      resolve(result);
    };
    dialog.addEventListener("close", onClose);
    dialog.showModal();
  });
}

// ---------------------------------------------------------------------------
// Tab Switching
// ---------------------------------------------------------------------------
function switchTab(tabName) {
  state.tab = tabName;
  const scBtn = document.getElementById("tab-spotcheck");
  const bBtn = document.getElementById("tab-builder");
  const scPanel = document.getElementById("panel-spotcheck");
  const bPanel = document.getElementById("panel-builder");

  const isSc = tabName === "spotcheck";
  scBtn.classList.toggle("active", isSc);
  bBtn.classList.toggle("active", !isSc);
  scBtn.setAttribute("aria-selected", String(isSc));
  bBtn.setAttribute("aria-selected", String(!isSc));
  scPanel.hidden = !isSc;
  bPanel.hidden = isSc;

  if (!isSc && !state.builder.draft) {
    loadBuilderSessions();
  }
}

// ---------------------------------------------------------------------------
// Spot-Check Reviewer
// ---------------------------------------------------------------------------
async function loadSpotcheckTiers() {
  try {
    const data = await apiJson("/api/spotcheck/tiers");
    state.spotcheck.tiers = data.tiers || [];
    if (data.feedback_dir) {
      document.getElementById("feedback-dir-badge").textContent = `Saved outside repo: ${data.feedback_dir}`;
    }

    const tierSel = document.getElementById("sc-tier");
    tierSel.replaceChildren();
    for (const t of state.spotcheck.tiers) {
      tierSel.appendChild(el("option", { value: t.tier, textContent: `${t.tier} (${t.decks.length} deck)` }));
    }
    if (state.spotcheck.tiers.length > 0) {
      const preferred = state.spotcheck.tiers.find((t) => t.tier === "T3") || state.spotcheck.tiers[0];
      state.spotcheck.tier = preferred.tier;
      tierSel.value = preferred.tier;
      populateDeckOptions(preferred);
      await loadSpotcheckRecipes();
    } else {
      setStatus("No active vaults found", true);
    }
  } catch (err) {
    setStatus(`Error loading tiers: ${err.message}`, true);
  }
}

function populateDeckOptions(tierEntry) {
  const deckSel = document.getElementById("sc-deck");
  deckSel.replaceChildren();
  const decks = (tierEntry && tierEntry.decks) || [];
  for (const d of decks) {
    deckSel.appendChild(
      el("option", { value: d.deck_id, textContent: `${d.deck_id} (${d.n_recipes} recipes, ${d.n_images} images)` })
    );
  }
  if (decks.length > 0) {
    state.spotcheck.deckId = decks[0].deck_id;
    deckSel.value = decks[0].deck_id;
  }
}

async function loadSpotcheckRecipes(keepRecipeId = null) {
  const { tier, deckId, mode } = state.spotcheck;
  try {
    const params = new URLSearchParams({ tier, deck_id: deckId, mode, sample_rate: "0.2", seed: "42" });
    const data = await apiJson(`/api/spotcheck/recipes?${params.toString()}`);
    state.spotcheck.items = data.items || [];
    state.spotcheck.counts = data.counts || null;

    let nextIdx = 0;
    if (keepRecipeId) {
      const found = state.spotcheck.items.findIndex((i) => i.recipe_id === keepRecipeId);
      if (found >= 0) nextIdx = found;
    }
    state.spotcheck.selectedIndex = Math.min(nextIdx, Math.max(0, state.spotcheck.items.length - 1));
    renderSpotcheck();
  } catch (err) {
    setStatus(`Failed loading recipes: ${err.message}`, true);
  }
}

function updateProgressLabel() {
  const c = state.spotcheck.counts;
  const label = document.getElementById("sc-progress-text");
  if (!c) {
    label.textContent = "0 / 0 reviewed";
    return;
  }
  label.textContent =
    `Sample: ${c.reviewed_in_sample}/${c.sampled} | Total reviewed: ${c.reviewed_total}/${c.total} ` +
    `(Approved: ${c.approved}, Edits: ${c.needs_edits}, Excluded: ${c.excluded})`;
}

function renderSpotcheck() {
  updateProgressLabel();
  const listEl = document.getElementById("sc-recipe-list");
  listEl.replaceChildren();

  const items = state.spotcheck.items;
  const emptyEl = document.getElementById("sc-empty-state");
  const detailEl = document.getElementById("sc-detail-pane");

  if (!items.length) {
    emptyEl.hidden = false;
    detailEl.hidden = true;
    return;
  }
  emptyEl.hidden = true;
  detailEl.hidden = false;

  items.forEach((item, idx) => {
    const rev = item.review;
    let statusText = "Pending";
    let statusClass = "pill pill-muted";
    if (rev) {
      if (rev.overall === "Approved") {
        statusText = "Approved";
        statusClass = "pill pill-ok";
      } else if (rev.overall === "Needs_Edits") {
        statusText = "Needs Edits";
        statusClass = "pill pill-warn";
      } else {
        statusText = "Exclude";
        statusClass = "pill pill-err";
      }
    }
    const title = (item.structured && item.structured.title) || item.draft_hint || "Untitled Recipe";
    const btn = el(
      "button",
      {
        type: "button",
        className: `recipe-item-btn${idx === state.spotcheck.selectedIndex ? " selected" : ""}`,
      },
      [
        el("div", { className: "group-head" }, [
          el("strong", { textContent: item.recipe_id }),
          el("span", { className: statusClass, textContent: statusText }),
        ]),
        el("span", { textContent: title }),
      ]
    );
    btn.addEventListener("click", () => {
      state.spotcheck.selectedIndex = idx;
      renderSpotcheck();
    });
    listEl.appendChild(el("li", {}, [btn]));
  });

  renderSelectedSpotcheckItem(items[state.spotcheck.selectedIndex]);
}

function renderSelectedSpotcheckItem(item) {
  const { tier, deckId } = state.spotcheck;
  const st = item.structured || {};
  const title = st.title || item.draft_hint || "Untitled Recipe";
  document.getElementById("sc-recipe-heading").textContent = `${item.recipe_id}: ${title}`;
  document.getElementById("sc-index-label").textContent =
    `${state.spotcheck.selectedIndex + 1} / ${state.spotcheck.items.length}`;

  // Badges
  const badges = document.getElementById("sc-meta-badges");
  badges.replaceChildren();
  badges.appendChild(el("span", { className: "pill pill-muted", textContent: `${item.faces.length} face(s)` }));
  if (item.modality) badges.appendChild(el("span", { className: "pill pill-muted", textContent: item.modality }));
  badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Status: ${item.structured_status}` }));
  if (item.pairing_inferred) {
    badges.appendChild(el("span", { className: "pill pill-warn", textContent: "Inferred Pairing" }));
  }
  if (item.memorization_score !== null && item.memorization_score !== undefined) {
    const cls = item.memorization_score >= 0.65 ? "pill pill-err" : "pill pill-ok";
    badges.appendChild(el("span", { className: cls, textContent: `Mem: ${item.memorization_score}` }));
  }
  if (item.excluded_reason) {
    badges.appendChild(el("span", { className: "pill pill-err", textContent: `Excluded: ${item.excluded_reason}` }));
  }

  // Images
  const imgsEl = document.getElementById("sc-images");
  imgsEl.replaceChildren();
  item.faces.forEach((faceId, fIdx) => {
    const src = `/api/spotcheck/image/${encodeURIComponent(tier)}/${encodeURIComponent(deckId)}/${encodeURIComponent(faceId)}`;
    const imgEl = el("img", { src, alt: `${item.recipe_id} face ${fIdx + 1}`, className: "card-scan-img" });
    const scanBtn = el("button", { type: "button", className: "card-scan-btn", "aria-label": `Zoom face ${fIdx + 1}` }, [imgEl]);
    scanBtn.addEventListener("click", () => openLightbox(src, `${item.recipe_id} - Face ${fIdx + 1} (${faceId})`));
    imgsEl.appendChild(
      el("div", { className: "face-card" }, [
        el("div", { className: "face-label", textContent: `Face ${fIdx + 1}: ${faceId}` }),
        scanBtn,
      ])
    );
  });

  // Verbatim
  const verbEl = document.getElementById("sc-verbatim");
  verbEl.replaceChildren();
  const verbatims = item.verbatim || [];
  if (!verbatims.length) {
    verbEl.appendChild(el("p", { className: "hint", textContent: "[Verbatim pending draft]" }));
  } else {
    verbatims.forEach((text, fIdx) => {
      verbEl.appendChild(el("div", { className: "face-label", textContent: `Face ${fIdx + 1} Verbatim` }));
      verbEl.appendChild(el("div", { className: "verbatim-box", textContent: text || "[Empty]" }));
    });
  }

  // Structured GT
  const metaDl = document.getElementById("sc-structured-meta");
  metaDl.replaceChildren(
    el("dt", { textContent: "Title" }),
    el("dd", { textContent: st.title || "[None]" }),
    el("dt", { textContent: "Yield" }),
    el("dd", { textContent: st.yield || "[None]" }),
    el("dt", { textContent: "Source Note" }),
    el("dd", { textContent: st.source_note || "[None]" })
  );

  const ings = st.ingredients || [];
  document.getElementById("sc-ing-count").textContent = String(ings.length);
  const ingBody = document.getElementById("sc-ing-body");
  ingBody.replaceChildren();
  ings.forEach((ing, idx) => {
    ingBody.appendChild(
      el("tr", {}, [
        el("td", { textContent: String(idx + 1) }),
        el("td", {}, [el("code", { textContent: ing.raw || "" })]),
        el("td", { textContent: ing.quantity || "null" }),
        el("td", { textContent: ing.unit || "null" }),
        el("td", {}, [el("strong", { textContent: ing.item || "" })]),
        el("td", { textContent: ing.section || "null" }),
      ])
    );
  });

  const dirs = st.directions || [];
  document.getElementById("sc-dir-count").textContent = String(dirs.length);
  const dirList = document.getElementById("sc-dir-list");
  dirList.replaceChildren();
  dirs.forEach((step) => dirList.appendChild(el("li", { textContent: step })));

  const notesList = document.getElementById("sc-gt-notes");
  notesList.replaceChildren();
  const gtNotes = st.notes || [];
  if (gtNotes.length) {
    gtNotes.forEach((n) => notesList.appendChild(el("li", { textContent: n })));
  } else {
    notesList.appendChild(el("li", { textContent: "[None]" }));
  }

  // Hydrate review form
  const form = document.getElementById("sc-review-form");
  const rev = item.review || null;
  const overall = (rev && rev.overall) || "Approved";
  const overallRadio = form.querySelector(`input[name="overall"][value="${overall}"]`);
  if (overallRadio) overallRadio.checked = true;

  const fv = (rev && rev.field_verdicts) || {};
  for (const field of ["grouping", "title", "verbatim", "ingredients", "directions", "metadata"]) {
    const val = fv[field] || "OK";
    const r = form.querySelector(`input[name="fv_${field}"][value="${val}"]`);
    if (r) r.checked = true;
  }

  const tagsSet = new Set((rev && rev.problem_tags) || []);
  for (const cb of form.querySelectorAll('input[name="problem_tag"]')) {
    cb.checked = tagsSet.has(cb.value);
  }
  document.getElementById("sc-review-notes").value = (rev && rev.notes) || "";
}

function collectReviewPayload() {
  const item = state.spotcheck.items[state.spotcheck.selectedIndex];
  const form = document.getElementById("sc-review-form");
  const getRadio = (name) => {
    const checked = form.querySelector(`input[name="${name}"]:checked`);
    return checked ? checked.value : "OK";
  };
  const tags = Array.from(form.querySelectorAll('input[name="problem_tag"]:checked')).map((c) => c.value);
  return {
    tier: state.spotcheck.tier,
    deck_id: state.spotcheck.deckId,
    recipe_id: item.recipe_id,
    field_verdicts: {
      grouping: getRadio("fv_grouping"),
      title: getRadio("fv_title"),
      verbatim: getRadio("fv_verbatim"),
      ingredients: getRadio("fv_ingredients"),
      directions: getRadio("fv_directions"),
      metadata: getRadio("fv_metadata"),
    },
    problem_tags: tags,
    overall: getRadio("overall"),
    notes: document.getElementById("sc-review-notes").value || "",
  };
}

async function submitReview({ approveAll = false, advance = false } = {}) {
  if (!state.spotcheck.items.length) return;
  const form = document.getElementById("sc-review-form");
  if (approveAll) {
    form.querySelector('input[name="overall"][value="Approved"]').checked = true;
    for (const f of ["grouping", "title", "verbatim", "ingredients", "directions", "metadata"]) {
      form.querySelector(`input[name="fv_${f}"][value="OK"]`).checked = true;
    }
    for (const cb of form.querySelectorAll('input[name="problem_tag"]')) {
      cb.checked = false;
    }
  }
  const payload = collectReviewPayload();
  try {
    const res = await apiJson("/api/spotcheck/review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    const currentItem = state.spotcheck.items[state.spotcheck.selectedIndex];
    currentItem.review = res.review;
    state.spotcheck.counts = res.counts;

    if (advance && state.spotcheck.selectedIndex + 1 < state.spotcheck.items.length) {
      state.spotcheck.selectedIndex += 1;
    }
    renderSpotcheck();
    setStatus(`Saved ${payload.recipe_id} (${payload.overall})`);
  } catch (err) {
    setStatus(`Save failed: ${err.message}`, true);
  }
}

async function copyFeedbackMarkdown() {
  try {
    const params = new URLSearchParams({
      tier: state.spotcheck.tier,
      deck_id: state.spotcheck.deckId,
      format: "markdown",
    });
    const resp = await fetch(`/api/spotcheck/export?${params.toString()}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const md = await resp.text();
    await navigator.clipboard.writeText(md);
    setStatus("Copied Markdown feedback summary to clipboard");
  } catch (err) {
    setStatus(`Clipboard copy failed: ${err.message}`, true);
  }
}

function downloadFeedbackMarkdown() {
  const params = new URLSearchParams({
    tier: state.spotcheck.tier,
    deck_id: state.spotcheck.deckId,
    format: "markdown",
  });
  const a = el("a", {
    href: `/api/spotcheck/export?${params.toString()}`,
    download: `${state.spotcheck.tier}_${state.spotcheck.deckId}_spotcheck_feedback.md`,
  });
  document.body.appendChild(a);
  a.click();
  a.remove();
}

async function applyVerdictsToVault() {
  const { tier, deckId } = state.spotcheck;
  const ok = await confirmAction(
    `Apply Spot-Check Verdicts to ${tier} (${deckId})?`,
    `This re-encrypts evals/vault/${tier.toLowerCase()}.gt.enc in memory, marking Approved items as verified, Needs_Edits items as needs_edits, and Excluded items as excluded from scoring.`
  );
  if (!ok) return;
  try {
    const res = await apiJson("/api/spotcheck/apply-status", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tier, deck_id: deckId }),
    });
    setStatus(`Updated ${res.updated} recipe(s) in ${res.vault_file}`);
    await loadSpotcheckRecipes(
      state.spotcheck.items[state.spotcheck.selectedIndex]?.recipe_id || null
    );
  } catch (err) {
    setStatus(`Vault update failed: ${err.message}`, true);
  }
}

// ---------------------------------------------------------------------------
// Eval Set Builder
// ---------------------------------------------------------------------------
async function loadBuilderSessions(preferredSessionId = null) {
  try {
    const data = await apiJson("/api/builder/sessions");
    state.builder.sessions = data.sessions || [];
    if (!state.builder.sessions.length) {
      await createBuilderSession();
      return;
    }
    const sel = document.getElementById("b-session-select");
    sel.replaceChildren();
    for (const s of state.builder.sessions) {
      sel.appendChild(
        el("option", {
          value: s.session_id,
          textContent: `${s.session_id} (${s.tier}/${s.deck_id} — ${s.n_images} imgs, ${s.n_recipes} groups)`,
        })
      );
    }
    const sid = preferredSessionId || state.builder.sessions[0].session_id;
    sel.value = sid;
    await openBuilderSession(sid);
  } catch (err) {
    setStatus(`Failed loading builder sessions: ${err.message}`, true);
  }
}

async function createBuilderSession() {
  try {
    const draft = await apiJson("/api/builder/sessions", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tier: "T4", deck_id: "d01", deck_type: "real_user" }),
    });
    state.builder.draft = draft;
    state.builder.selectedFaces = [];
    state.builder.activeGroupIndex = 0;
    await loadBuilderSessions(draft.session_id);
    setStatus(`Created draft ${draft.session_id}`);
  } catch (err) {
    setStatus(`Create session failed: ${err.message}`, true);
  }
}

async function openBuilderSession(sessionId) {
  const draft = await apiJson(`/api/builder/sessions/${encodeURIComponent(sessionId)}`);
  state.builder.draft = draft;
  state.builder.selectedFaces = [];
  state.builder.activeGroupIndex = 0;
  renderBuilder();
}

async function saveBuilderDraft(silent = false) {
  const d = state.builder.draft;
  if (!d) return;
  d.tier = document.getElementById("b-tier").value;
  d.deck_id = document.getElementById("b-deck-id").value.trim() || "d01";
  d.deck_type = document.getElementById("b-deck-type").value.trim() || "real_user";
  d.allow_shared_images = document.getElementById("b-allow-shared").checked;
  try {
    const saved = await apiJson(`/api/builder/sessions/${encodeURIComponent(d.session_id)}`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(d),
    });
    state.builder.draft = saved;
    renderBuilderValidation();
    if (!silent) setStatus(`Saved draft ${saved.session_id}`);
  } catch (err) {
    setStatus(`Save draft failed: ${err.message}`, true);
  }
}

async function uploadFilesToSession(files) {
  if (!files || !files.length || !state.builder.draft) return;
  const fd = new FormData();
  for (const f of files) {
    fd.append("files", f);
  }
  try {
    const res = await apiJson(
      `/api/builder/sessions/${encodeURIComponent(state.builder.draft.session_id)}/upload`,
      { method: "POST", body: fd }
    );
    state.builder.draft = res.draft;
    renderBuilder();
    setStatus(`Uploaded ${res.added.length} image(s)`);
  } catch (err) {
    setStatus(`Upload failed: ${err.message}`, true);
  }
}

async function importFolderToSession(folderPath) {
  if (!folderPath || !state.builder.draft) return;
  try {
    const res = await apiJson(
      `/api/builder/sessions/${encodeURIComponent(state.builder.draft.session_id)}/import-folder`,
      {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ folder_path: folderPath }),
      }
    );
    state.builder.draft = res.draft;
    renderBuilder();
    setStatus(`Imported ${res.added.length} image(s) from folder`);
  } catch (err) {
    setStatus(`Folder import failed: ${err.message}`, true);
  }
}

function assignedFaceSet(draft) {
  const used = new Set();
  for (const g of draft.recipes || []) {
    for (const f of g.faces || []) used.add(f);
  }
  return used;
}

function renderBuilderValidation() {
  const d = state.builder.draft;
  const badge = document.getElementById("b-validation-badge");
  if (!d || !d.images.length) {
    badge.className = "pill pill-muted";
    badge.textContent = "No images staged";
    return;
  }
  const used = assignedFaceSet(d);
  const unassigned = d.images.filter((i) => i.role !== "distractor" && !used.has(i.staged_name));
  if (unassigned.length > 0) {
    badge.className = "pill pill-warn";
    badge.textContent = `${unassigned.length} unassigned recipe image(s)`;
  } else {
    badge.className = "pill pill-ok";
    badge.textContent = `Ready (${d.recipes.length} group(s), ${d.images.length} image(s))`;
  }
}

function renderBuilder() {
  const d = state.builder.draft;
  if (!d) return;

  document.getElementById("b-tier").value = d.tier || "T4";
  document.getElementById("b-deck-id").value = d.deck_id || "d01";
  document.getElementById("b-deck-type").value = d.deck_type || "real_user";
  document.getElementById("b-allow-shared").checked = d.allow_shared_images !== false;
  document.getElementById("b-img-count").textContent = String(d.images.length);
  document.getElementById("b-group-count").textContent = String(d.recipes.length);
  renderBuilderValidation();

  // Selection buttons
  const selCount = state.builder.selectedFaces.length;
  document.getElementById("b-selection-summary").textContent =
    selCount > 0 ? `${selCount} selected (${state.builder.selectedFaces.length} faces in order)` : "0 selected";
  document.getElementById("b-create-group-btn").disabled = selCount === 0;
  document.getElementById("b-add-to-active-btn").disabled = selCount === 0 || !d.recipes.length;

  // Image Grid
  const used = assignedFaceSet(d);
  const grid = document.getElementById("b-image-grid");
  grid.replaceChildren();
  for (const img of d.images) {
    const selPos = state.builder.selectedFaces.indexOf(img.staged_name);
    const isSel = selPos >= 0;
    const isDist = img.role === "distractor";
    const isAssigned = used.has(img.staged_name);
    const src = `/api/builder/sessions/${encodeURIComponent(d.session_id)}/image/${encodeURIComponent(img.staged_name)}`;

    const thumbBtn = el(
      "button",
      { type: "button", className: "tile-thumb-btn", "aria-label": `Select ${img.original_name}` },
      [
        el("img", { src, alt: img.original_name, className: "tile-thumb", loading: "lazy" }),
        isSel ? el("span", { className: "order-badge", textContent: `#${selPos + 1}` }) : null,
      ]
    );
    thumbBtn.addEventListener("click", () => {
      if (isDist) return;
      const idx = state.builder.selectedFaces.indexOf(img.staged_name);
      if (idx >= 0) {
        state.builder.selectedFaces.splice(idx, 1);
      } else {
        if (!d.allow_shared_images && isAssigned) {
          setStatus("Enable 'Allow same image in multiple recipes' to reuse assigned faces", true);
          return;
        }
        state.builder.selectedFaces.push(img.staged_name);
      }
      renderBuilder();
    });
    thumbBtn.addEventListener("dblclick", () => openLightbox(src, img.original_name));

    const modSelect = el("select", { "aria-label": `Modality for ${img.original_name}` }, [
      el("option", { value: "HANDWRITTEN", textContent: "HANDWRITTEN" }),
      el("option", { value: "PRINTED", textContent: "PRINTED" }),
      el("option", { value: "TYPEWRITTEN", textContent: "TYPEWRITTEN" }),
      el("option", { value: "MIXED", textContent: "MIXED" }),
    ]);
    modSelect.value = img.modality || "HANDWRITTEN";
    modSelect.addEventListener("change", () => {
      img.modality = modSelect.value;
    });

    const distCb = el("input", { type: "checkbox" });
    distCb.checked = isDist;
    distCb.addEventListener("change", () => {
      img.role = distCb.checked ? "distractor" : "recipe";
      if (distCb.checked) {
        state.builder.selectedFaces = state.builder.selectedFaces.filter((s) => s !== img.staged_name);
        for (const g of d.recipes) {
          g.faces = g.faces.filter((s) => s !== img.staged_name);
        }
        d.recipes = d.recipes.filter((g) => g.faces.length > 0);
      }
      renderBuilder();
    });

    const statusBadge = isDist
      ? el("span", { className: "pill pill-err", textContent: "Distractor" })
      : isAssigned
      ? el("span", { className: "pill pill-ok", textContent: "Grouped" })
      : el("span", { className: "pill pill-warn", textContent: "Unassigned" });

    grid.appendChild(
      el(
        "div",
        { className: `img-tile${isSel ? " selected" : ""}${isDist ? " distractor" : ""}` },
        [
          thumbBtn,
          el("div", { className: "tile-name", textContent: img.original_name }),
          el("div", { className: "group-head" }, [
            statusBadge,
            el("span", { className: "hint", textContent: img.date_time_original ? "EXIF OK" : "" }),
          ]),
          el("div", { className: "tile-controls" }, [
            modSelect,
            el("label", {}, [distCb, " Distractor (non-recipe)"]),
          ]),
        ]
      )
    );
  }

  // Recipe Groups List
  const groupsEl = document.getElementById("b-groups-list");
  groupsEl.replaceChildren();
  const nameByStaged = new Map(d.images.map((i) => [i.staged_name, i.original_name]));

  d.recipes.forEach((grp, gIdx) => {
    const isActive = gIdx === state.builder.activeGroupIndex;
    const activeBtn = el("button", {
      type: "button",
      className: `btn btn-sm ${isActive ? "btn-primary" : "btn-secondary"}`,
      textContent: isActive ? "Active Group" : "Set Active",
    });
    activeBtn.addEventListener("click", () => {
      state.builder.activeGroupIndex = gIdx;
      renderBuilder();
    });

    const delBtn = el("button", { type: "button", className: "btn btn-sm btn-danger", textContent: "Delete" });
    delBtn.addEventListener("click", () => {
      d.recipes.splice(gIdx, 1);
      if (state.builder.activeGroupIndex >= d.recipes.length) {
        state.builder.activeGroupIndex = Math.max(0, d.recipes.length - 1);
      }
      renderBuilder();
    });

    const facesUl = el("ul", { className: "group-faces-list" });
    grp.faces.forEach((sname, fIdx) => {
      const upBtn = el("button", { type: "button", className: "btn btn-sm btn-secondary", textContent: "↑", disabled: fIdx === 0 ? "disabled" : null });
      upBtn.addEventListener("click", () => {
        [grp.faces[fIdx - 1], grp.faces[fIdx]] = [grp.faces[fIdx], grp.faces[fIdx - 1]];
        renderBuilder();
      });
      const rmBtn = el("button", { type: "button", className: "btn btn-sm btn-secondary", textContent: "×" });
      rmBtn.addEventListener("click", () => {
        grp.faces.splice(fIdx, 1);
        if (!grp.faces.length) d.recipes.splice(gIdx, 1);
        renderBuilder();
      });
      facesUl.appendChild(
        el("li", { className: "group-face-row" }, [
          el("span", { textContent: `${fIdx + 1}. ${nameByStaged.get(sname) || sname}` }),
          el("div", { className: "inline-btns" }, [upBtn, rmBtn]),
        ])
      );
    });

    const hintId = `b-hint-${gIdx}`;
    const hintIn = el("input", { id: hintId, type: "text", value: grp.draft_hint || "", placeholder: "Optional title / page region hint (not a transcript)" });
    hintIn.addEventListener("input", () => {
      grp.draft_hint = hintIn.value;
    });

    const modSel = el("select", { "aria-label": `Recipe ${grp.recipe_id} modality` }, [
      el("option", { value: "HANDWRITTEN", textContent: "HANDWRITTEN" }),
      el("option", { value: "PRINTED", textContent: "PRINTED" }),
      el("option", { value: "TYPEWRITTEN", textContent: "TYPEWRITTEN" }),
      el("option", { value: "mixed", textContent: "mixed" }),
    ]);
    modSel.value = grp.modality || "HANDWRITTEN";
    modSel.addEventListener("change", () => {
      grp.modality = modSel.value;
    });

    const legSel = el("select", { "aria-label": `Recipe ${grp.recipe_id} legibility` }, [
      el("option", { value: "good", textContent: "Legibility: good" }),
      el("option", { value: "fair", textContent: "Legibility: fair" }),
      el("option", { value: "poor", textContent: "Legibility: poor" }),
      el("option", { value: "unrated", textContent: "Legibility: unrated" }),
    ]);
    legSel.value = grp.legibility || "good";
    legSel.addEventListener("change", () => {
      grp.legibility = legSel.value;
    });

    const eraIn = el("input", { type: "text", "aria-label": `Recipe ${grp.recipe_id} era`, value: grp.era || "undated", placeholder: "e.g. 1950s or undated" });
    eraIn.addEventListener("input", () => {
      grp.era = eraIn.value;
    });

    const polSel = el("select", { "aria-label": `Recipe ${grp.recipe_id} score policy` }, [
      el("option", { value: "score", textContent: "Policy: score" }),
      el("option", { value: "exclude", textContent: "Policy: exclude" }),
    ]);
    polSel.value = grp.score_policy || "score";
    polSel.addEventListener("change", () => {
      grp.score_policy = polSel.value;
    });

    const inferredCb = el("input", { type: "checkbox" });
    inferredCb.checked = !!grp.pairing_inferred;
    inferredCb.addEventListener("change", () => {
      grp.pairing_inferred = inferredCb.checked;
    });

    const famousCb = el("input", { type: "checkbox" });
    famousCb.checked = !!grp.famous;
    famousCb.addEventListener("change", () => {
      grp.famous = famousCb.checked;
      grp.memorization_risk = famousCb.checked;
    });

    groupsEl.appendChild(
      el("div", { className: `group-card${isActive ? " active-group" : ""}` }, [
        el("div", { className: "group-head" }, [
          el("strong", { textContent: `${grp.recipe_id} (${grp.faces.length} face(s))` }),
          el("div", { className: "inline-btns" }, [activeBtn, delBtn]),
        ]),
        facesUl,
        el("div", { className: "field-block" }, [
          el("label", { for: hintId, textContent: "Optional Title / Region Draft Hint" }),
          hintIn,
        ]),
        el("div", { className: "group-meta-grid" }, [modSel, legSel, eraIn, polSel]),
        el("div", { className: "group-flags-row" }, [
          el("label", {}, [inferredCb, " Pairing inferred"]),
          el("label", {}, [famousCb, " Famous / memorization risk"]),
        ]),
      ])
    );
  });
}

function createGroupFromSelection() {
  const d = state.builder.draft;
  if (!d || !state.builder.selectedFaces.length) return;
  const nextNum = d.recipes.reduce((max, r) => {
    const m = /^r(\d+)$/.exec(r.recipe_id || "");
    return m ? Math.max(max, Number(m[1])) : max;
  }, 0) + 1;
  const rid = `r${String(nextNum).padStart(3, "0")}`;
  const firstImg = d.images.find((i) => i.staged_name === state.builder.selectedFaces[0]);
  d.recipes.push({
    recipe_id: rid,
    faces: [...state.builder.selectedFaces],
    draft_hint: "",
    modality: (firstImg && firstImg.modality) || "HANDWRITTEN",
    legibility: "good",
    era: "undated",
    pairing_inferred: false,
    famous: false,
    memorization_risk: false,
    score_policy: "score",
    excluded_reason: null,
  });
  state.builder.selectedFaces = [];
  state.builder.activeGroupIndex = d.recipes.length - 1;
  renderBuilder();
  saveBuilderDraft(true);
}

function addSelectionToActiveGroup() {
  const d = state.builder.draft;
  if (!d || !d.recipes.length || !state.builder.selectedFaces.length) return;
  const grp = d.recipes[state.builder.activeGroupIndex];
  for (const f of state.builder.selectedFaces) {
    if (!grp.faces.includes(f)) grp.faces.push(f);
  }
  state.builder.selectedFaces = [];
  renderBuilder();
  saveBuilderDraft(true);
}

function selectNextUnassigned() {
  const d = state.builder.draft;
  if (!d) return;
  const used = assignedFaceSet(d);
  const nextImg = d.images.find((i) => i.role !== "distractor" && !used.has(i.staged_name) && !state.builder.selectedFaces.includes(i.staged_name));
  if (!nextImg) {
    setStatus("All non-distractor images are already grouped or selected");
    return;
  }
  state.builder.selectedFaces.push(nextImg.staged_name);
  renderBuilder();
}

async function commitEvalSet() {
  const d = state.builder.draft;
  if (!d) return;
  await saveBuilderDraft(true);
  const ok = await confirmAction(
    `Commit & Encrypt ${d.tier} / ${d.deck_id}?`,
    `Writes ${d.images.length} sanitized opaque images to evals/corpora/${d.tier.toLowerCase()}/${d.deck_id}/, updates DECKS.json, and encrypts ${d.recipes.length} grouping-ready recipe(s) into evals/vault/${d.tier.toLowerCase()}.gt.enc.`
  );
  if (!ok) return;
  try {
    const res = await apiJson(`/api/builder/sessions/${encodeURIComponent(d.session_id)}/commit`, {
      method: "POST",
    });
    const box = document.getElementById("b-commit-result");
    box.hidden = false;
    box.replaceChildren(
      el("h3", { textContent: `Committed ${res.tier}/${res.deck_id} (${res.recipes_count} recipes, ${res.images_count} images)` }),
      el("p", { textContent: `Encrypted vault: ${res.vault_file}` }),
      el("p", { textContent: "Run grouping evaluation (zero text GT required):" }),
      el("pre", { textContent: res.suggested_commands.eval_grouping }),
      el("p", { textContent: "Score grouping evaluation:" }),
      el("pre", { textContent: res.suggested_commands.score }),
      el("p", { textContent: "Optional later: draft text GT with Gemini:" }),
      el("pre", { textContent: res.suggested_commands.draft_text_gt })
    );
    setStatus(`Committed ${res.tier}/${res.deck_id} to encrypted vault`);
    await loadSpotcheckTiers();
  } catch (err) {
    setStatus(`Commit failed: ${err.message}`, true);
  }
}

// ---------------------------------------------------------------------------
// Wire Event Listeners
// ---------------------------------------------------------------------------
document.addEventListener("DOMContentLoaded", () => {
  installClosedByFallback();

  document.getElementById("tab-spotcheck").addEventListener("click", () => switchTab("spotcheck"));
  document.getElementById("tab-builder").addEventListener("click", () => switchTab("builder"));

  // Spot-check controls
  document.getElementById("sc-tier").addEventListener("change", (e) => {
    const chosen = state.spotcheck.tiers.find((t) => t.tier === e.target.value);
    state.spotcheck.tier = e.target.value;
    populateDeckOptions(chosen);
    loadSpotcheckRecipes();
  });
  document.getElementById("sc-deck").addEventListener("change", (e) => {
    state.spotcheck.deckId = e.target.value;
    loadSpotcheckRecipes();
  });
  document.getElementById("sc-mode").addEventListener("change", (e) => {
    state.spotcheck.mode = e.target.value;
    loadSpotcheckRecipes();
  });

  document.getElementById("sc-prev-btn").addEventListener("click", () => {
    if (state.spotcheck.selectedIndex > 0) {
      state.spotcheck.selectedIndex -= 1;
      renderSpotcheck();
    }
  });
  document.getElementById("sc-next-btn").addEventListener("click", () => {
    if (state.spotcheck.selectedIndex + 1 < state.spotcheck.items.length) {
      state.spotcheck.selectedIndex += 1;
      renderSpotcheck();
    }
  });

  document.getElementById("sc-review-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitReview({ approveAll: false, advance: false });
  });
  document.getElementById("sc-approve-next-btn").addEventListener("click", () =>
    submitReview({ approveAll: true, advance: true })
  );
  document.getElementById("sc-save-next-btn").addEventListener("click", () =>
    submitReview({ approveAll: false, advance: true })
  );
  document.getElementById("sc-copy-md-btn").addEventListener("click", copyFeedbackMarkdown);
  document.getElementById("sc-download-md-btn").addEventListener("click", downloadFeedbackMarkdown);
  document.getElementById("sc-apply-vault-btn").addEventListener("click", applyVerdictsToVault);

  // Lightbox controls
  document.getElementById("lb-rotate-btn").addEventListener("click", () => {
    state.lightbox.rotation = (state.lightbox.rotation + 90) % 360;
    document.getElementById("lightbox-img").style.transform = `rotate(${state.lightbox.rotation}deg)`;
  });
  document.getElementById("lb-zoom-btn").addEventListener("click", () => {
    state.lightbox.zoomed = !state.lightbox.zoomed;
    document.getElementById("lightbox-img").classList.toggle("zoomed", state.lightbox.zoomed);
  });

  // Builder controls
  document.getElementById("b-session-select").addEventListener("change", (e) => openBuilderSession(e.target.value));
  document.getElementById("b-new-session-btn").addEventListener("click", createBuilderSession);
  document.getElementById("b-save-draft-btn").addEventListener("click", () => saveBuilderDraft(false));
  document.getElementById("b-commit-btn").addEventListener("click", commitEvalSet);

  document.getElementById("b-file-input").addEventListener("change", (e) => {
    uploadFilesToSession(e.target.files);
    e.target.value = "";
  });
  const uploadBox = document.querySelector(".upload-box");
  if (uploadBox) {
    uploadBox.addEventListener("dragover", (e) => {
      e.preventDefault();
    });
    uploadBox.addEventListener("drop", (e) => {
      e.preventDefault();
      if (e.dataTransfer && e.dataTransfer.files && e.dataTransfer.files.length) {
        uploadFilesToSession(e.dataTransfer.files);
      }
    });
  }
  document.getElementById("b-folder-form").addEventListener("submit", (e) => {
    e.preventDefault();
    importFolderToSession(document.getElementById("b-folder-path").value.trim());
  });
  document.getElementById("b-allow-shared").addEventListener("change", () => {
    if (state.builder.draft) {
      state.builder.draft.allow_shared_images = document.getElementById("b-allow-shared").checked;
    }
  });
  document.getElementById("b-create-group-btn").addEventListener("click", createGroupFromSelection);
  document.getElementById("b-add-to-active-btn").addEventListener("click", addSelectionToActiveGroup);
  document.getElementById("b-select-unassigned-btn").addEventListener("click", selectNextUnassigned);
  document.getElementById("b-clear-sel-btn").addEventListener("click", () => {
    state.builder.selectedFaces = [];
    renderBuilder();
  });

  // Keyboard navigation in Spot-Check when not typing in an input
  document.addEventListener("keydown", (e) => {
    if (state.tab !== "spotcheck") return;
    const tag = (e.target && e.target.tagName) || "";
    if (["INPUT", "TEXTAREA", "SELECT"].includes(tag) || (e.target && e.target.isContentEditable)) return;
    if (e.key === "ArrowRight" && state.spotcheck.selectedIndex + 1 < state.spotcheck.items.length) {
      state.spotcheck.selectedIndex += 1;
      renderSpotcheck();
    } else if (e.key === "ArrowLeft" && state.spotcheck.selectedIndex > 0) {
      state.spotcheck.selectedIndex -= 1;
      renderSpotcheck();
    }
  });

  loadSpotcheckTiers();
});
