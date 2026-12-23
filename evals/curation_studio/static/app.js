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
    editing: false,
  },
  outputs: {
    runs: [],
    run: "",
    deckId: "d01",
    filterMode: "all",
    items: [],
    counts: null,
    selectedIndex: 0,
    tier: "T3",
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

const VALID_TABS = new Set(["spotcheck", "outputs", "builder"]);
const VALID_SPOTCHECK_MODES = new Set(["sample", "all", "unreviewed", "needs_edits"]);
const VALID_OUTPUT_FILTERS = new Set(["all", "matched", "low_score", "unmatched", "omitted", "excluded"]);

function parseInitialUrlParams() {
  const qs = new URLSearchParams(window.location.search);
  const rawTab = (qs.get("tab") || "").trim().toLowerCase();
  const run = (qs.get("run") || "").trim() || null;
  const rawTier = (qs.get("tier") || "").trim().toUpperCase();
  const tier = rawTier || null;
  const deck = (qs.get("deck") || "").trim() || null;
  const rawMode = (qs.get("mode") || "").trim().toLowerCase();
  const mode = VALID_SPOTCHECK_MODES.has(rawMode) ? rawMode : null;
  const rawFilter = (qs.get("filter") || "").trim().toLowerCase();
  const filter = VALID_OUTPUT_FILTERS.has(rawFilter) ? rawFilter : null;
  const item = (qs.get("item") || "").trim() || null;
  const session = (qs.get("session") || "").trim() || null;

  let tab = "spotcheck";
  if (VALID_TABS.has(rawTab)) {
    tab = rawTab;
  } else if (run || filter) {
    tab = "outputs";
  } else if (session) {
    tab = "builder";
  }
  return { tab, run, tier, deck, mode, filter, item, session };
}

function syncUrlFromState() {
  const params = new URLSearchParams();
  params.set("tab", state.tab);
  if (state.tab === "outputs") {
    if (state.outputs.run) params.set("run", state.outputs.run);
    if (state.outputs.deckId) params.set("deck", state.outputs.deckId);
    if (state.outputs.filterMode) params.set("filter", state.outputs.filterMode);
    const cur = state.outputs.items[state.outputs.selectedIndex];
    if (cur && cur.item_key) params.set("item", cur.item_key);
  } else if (state.tab === "spotcheck") {
    if (state.spotcheck.tier) params.set("tier", state.spotcheck.tier);
    if (state.spotcheck.deckId) params.set("deck", state.spotcheck.deckId);
    if (state.spotcheck.mode) params.set("mode", state.spotcheck.mode);
    const cur = state.spotcheck.items[state.spotcheck.selectedIndex];
    if (cur && cur.recipe_id) params.set("item", cur.recipe_id);
  } else if (state.tab === "builder") {
    if (state.builder.draft && state.builder.draft.session_id) {
      params.set("session", state.builder.draft.session_id);
    }
  }
  try {
    const query = params.toString();
    const target = query ? `${window.location.pathname}?${query}` : window.location.pathname;
    window.history.replaceState(null, "", target);
  } catch {
    // Ignore history API errors under constrained origins
  }
}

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
function switchTab(tabName, { loadDefault = true, syncUrl = true } = {}) {
  state.tab = tabName;
  const tabs = [
    ["spotcheck", "tab-spotcheck", "panel-spotcheck"],
    ["outputs", "tab-outputs", "panel-outputs"],
    ["builder", "tab-builder", "panel-builder"],
  ];
  for (const [name, btnId, panelId] of tabs) {
    const active = tabName === name;
    const btn = document.getElementById(btnId);
    const panel = document.getElementById(panelId);
    if (btn) {
      btn.classList.toggle("active", active);
      btn.setAttribute("aria-selected", String(active));
    }
    if (panel) panel.hidden = !active;
  }

  let loadingAsync = false;
  if (loadDefault) {
    if (tabName === "builder" && !state.builder.draft) {
      loadingAsync = true;
      loadBuilderSessions();
    } else if (tabName === "outputs" && !state.outputs.runs.length) {
      loadingAsync = true;
      loadOutputRuns();
    }
  }
  if (syncUrl && !loadingAsync) {
    syncUrlFromState();
  }
}

// ---------------------------------------------------------------------------
// Spot-Check Reviewer
// ---------------------------------------------------------------------------
async function loadSpotcheckTiers(opts = {}) {
  try {
    if (opts.mode && VALID_SPOTCHECK_MODES.has(opts.mode)) {
      state.spotcheck.mode = opts.mode;
      const modeSel = document.getElementById("sc-mode");
      if (modeSel) modeSel.value = opts.mode;
    }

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
      const requestedTier = opts.tier ? String(opts.tier).toUpperCase() : null;
      const preferred =
        (requestedTier && state.spotcheck.tiers.find((t) => String(t.tier).toUpperCase() === requestedTier)) ||
        state.spotcheck.tiers.find((t) => t.tier === "T3") ||
        state.spotcheck.tiers[0];
      state.spotcheck.tier = preferred.tier;
      tierSel.value = preferred.tier;
      populateDeckOptions(preferred, opts.deck || null);
      await loadSpotcheckRecipes(opts.item || null);
    } else {
      setStatus("No active vaults found", true);
    }
  } catch (err) {
    setStatus(`Error loading tiers: ${err.message}`, true);
  }
}

function populateDeckOptions(tierEntry, preferredDeckId = null) {
  const deckSel = document.getElementById("sc-deck");
  deckSel.replaceChildren();
  const decks = (tierEntry && tierEntry.decks) || [];
  for (const d of decks) {
    deckSel.appendChild(
      el("option", { value: d.deck_id, textContent: `${d.deck_id} (${d.n_recipes} recipes, ${d.n_images} images)` })
    );
  }
  if (decks.length > 0) {
    const chosenDeck =
      (preferredDeckId && decks.find((d) => d.deck_id === preferredDeckId)) || decks[0];
    state.spotcheck.deckId = chosenDeck.deck_id;
    deckSel.value = chosenDeck.deck_id;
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
      let found = state.spotcheck.items.findIndex((i) => i.recipe_id === keepRecipeId);
      if (found < 0) {
        const lower = String(keepRecipeId).toLowerCase();
        found = state.spotcheck.items.findIndex((i) => String(i.recipe_id || "").toLowerCase() === lower);
      }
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
  if (state.tab === "spotcheck") syncUrlFromState();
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
  closeGtEditor();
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
// Inline Structured GT Editor (Spot-Check Tab)
// ---------------------------------------------------------------------------
function addEditorIngRow(ing = {}) {
  const tbody = document.getElementById("sc-ed-ings-body");
  const rawIn = el("input", { type: "text", value: ing.raw || "", placeholder: "1 cup sugar" });
  const qtyIn = el("input", { type: "text", value: ing.quantity || "", placeholder: "1" });
  const unitIn = el("input", { type: "text", value: ing.unit || "", placeholder: "cup" });
  const itemIn = el("input", { type: "text", value: ing.item || "", placeholder: "sugar" });
  const secIn = el("input", { type: "text", value: ing.section || "", placeholder: "" });
  const noteIn = el("input", { type: "text", value: ing.note || "", placeholder: "optional note" });
  const rmBtn = el("button", { type: "button", className: "btn btn-sm btn-secondary", textContent: "×", "aria-label": "Remove ingredient" });
  const tr = el("tr", {}, [
    el("td", {}, [rawIn]),
    el("td", {}, [qtyIn]),
    el("td", {}, [unitIn]),
    el("td", {}, [itemIn]),
    el("td", {}, [secIn]),
    el("td", {}, [noteIn]),
    el("td", {}, [rmBtn]),
  ]);
  rmBtn.addEventListener("click", () => tr.remove());
  tbody.appendChild(tr);
}

function openGtEditor() {
  const item = state.spotcheck.items[state.spotcheck.selectedIndex];
  if (!item) return;
  const st = item.structured || {};
  state.spotcheck.editing = true;
  document.getElementById("sc-gt-readonly").hidden = true;
  document.getElementById("sc-gt-editor").hidden = false;
  document.getElementById("sc-edit-gt-btn").textContent = "Editing GT...";

  document.getElementById("sc-ed-title").value = st.title || "";
  document.getElementById("sc-ed-yield").value = st.yield || "";
  document.getElementById("sc-ed-source").value = st.source_note || "";
  const statusSel = document.getElementById("sc-ed-status");
  statusSel.value = item.structured_status === "needs_edits" ? "verified" : (item.structured_status === "pending_draft" ? "verified" : (item.structured_status || "verified"));
  if (!["verified", "drafted_unreviewed", "needs_edits"].includes(statusSel.value)) {
    statusSel.value = "verified";
  }

  const tbody = document.getElementById("sc-ed-ings-body");
  tbody.replaceChildren();
  const ings = st.ingredients || [];
  if (ings.length) {
    ings.forEach((ing) => addEditorIngRow(ing));
  } else {
    addEditorIngRow({});
  }
  document.getElementById("sc-ed-dirs").value = (st.directions || []).join("\n");
  document.getElementById("sc-ed-notes").value = (st.notes || []).join("\n");
}

function closeGtEditor() {
  state.spotcheck.editing = false;
  const ro = document.getElementById("sc-gt-readonly");
  const ed = document.getElementById("sc-gt-editor");
  const btn = document.getElementById("sc-edit-gt-btn");
  if (ro) ro.hidden = false;
  if (ed) ed.hidden = true;
  if (btn) btn.textContent = "Edit Structured GT";
}

async function submitGtEditor() {
  const item = state.spotcheck.items[state.spotcheck.selectedIndex];
  if (!item) return;
  const { tier, deckId } = state.spotcheck;

  const ingRows = [];
  for (const tr of document.querySelectorAll("#sc-ed-ings-body tr")) {
    const inputs = tr.querySelectorAll("input");
    if (inputs.length < 6) continue;
    const raw = inputs[0].value.trim();
    const quantity = inputs[1].value.trim() || null;
    const unit = inputs[2].value.trim() || null;
    const itemName = inputs[3].value.trim();
    const section = inputs[4].value.trim() || null;
    const note = inputs[5].value.trim() || null;
    if (!raw && !itemName) continue;
    ingRows.push({ raw: raw || itemName, quantity, unit, item: itemName || raw, section, note });
  }

  const dirs = document.getElementById("sc-ed-dirs").value.split("\n").map((s) => s.trim()).filter(Boolean);
  const notes = document.getElementById("sc-ed-notes").value.split("\n").map((s) => s.trim()).filter(Boolean);
  const statusVal = document.getElementById("sc-ed-status").value;

  const payload = {
    tier,
    deck_id: deckId,
    recipe_id: item.recipe_id,
    structured_status: statusVal,
    structured: {
      title: document.getElementById("sc-ed-title").value.trim(),
      yield: document.getElementById("sc-ed-yield").value.trim() || null,
      source_note: document.getElementById("sc-ed-source").value.trim() || null,
      ingredients: ingRows,
      directions: dirs,
      notes,
    },
  };

  try {
    const res = await apiJson("/api/spotcheck/update-structured", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    item.structured = res.structured;
    item.structured_status = res.structured_status;
    closeGtEditor();
    renderSpotcheck();
    setStatus(`Updated structured GT for ${item.recipe_id} in ${res.vault_file}`);
  } catch (err) {
    setStatus(`GT save failed: ${err.message}`, true);
  }
}

// ---------------------------------------------------------------------------
// Final Output Review (Pipeline vs. GT Tab)
// ---------------------------------------------------------------------------
async function loadOutputRuns(opts = {}) {
  try {
    if (opts.filter && VALID_OUTPUT_FILTERS.has(opts.filter)) {
      state.outputs.filterMode = opts.filter;
      const filterSel = document.getElementById("out-filter");
      if (filterSel) filterSel.value = opts.filter;
    }

    const data = await apiJson("/api/outputs/runs");
    state.outputs.runs = data.runs || [];
    const runSel = document.getElementById("out-run");
    runSel.replaceChildren();
    if (!state.outputs.runs.length) {
      document.getElementById("out-empty-state").hidden = false;
      document.getElementById("out-detail-pane").hidden = true;
      return;
    }
    for (const r of state.outputs.runs) {
      runSel.appendChild(
        el("option", {
          value: r.run,
          textContent: `${r.run} (${r.tier}, ${r.decks.length} deck)`,
        })
      );
    }
    const requestedRun = opts.run ? state.outputs.runs.find((r) => r.run === opts.run) : null;
    const chosen = requestedRun || state.outputs.runs[0];
    if (opts.run && !requestedRun) {
      setStatus(`Run '${opts.run}' not found; showing ${chosen.run}`, true);
    }
    state.outputs.run = chosen.run;
    state.outputs.tier = chosen.tier;
    runSel.value = chosen.run;
    populateOutputDeckOptions(chosen, opts.deck || null);
    await loadOutputCompare(opts.item || null);
  } catch (err) {
    setStatus(`Error loading eval runs: ${err.message}`, true);
  }
}

function populateOutputDeckOptions(runEntry, preferredDeckId = null) {
  const deckSel = document.getElementById("out-deck");
  deckSel.replaceChildren();
  const decks = (runEntry && runEntry.decks) || [];
  for (const d of decks) {
    deckSel.appendChild(
      el("option", { value: d.deck_id, textContent: `${d.deck_id} (${d.n_recipes} predicted)` })
    );
  }
  if (decks.length > 0) {
    const chosenDeck =
      (preferredDeckId && decks.find((d) => d.deck_id === preferredDeckId)) || decks[0];
    state.outputs.deckId = chosenDeck.deck_id;
    deckSel.value = chosenDeck.deck_id;
  }
}

async function loadOutputCompare(keepKey = null) {
  if (!state.outputs.run) return;
  try {
    const params = new URLSearchParams({
      run: state.outputs.run,
      deck_id: state.outputs.deckId,
      filter_mode: state.outputs.filterMode,
    });
    const data = await apiJson(`/api/outputs/compare?${params.toString()}`);
    state.outputs.tier = data.tier;
    state.outputs.items = data.items || [];
    state.outputs.counts = data.counts || null;

    let nextIdx = 0;
    if (keepKey) {
      const found = state.outputs.items.findIndex(
        (i) =>
          i.item_key === keepKey ||
          (i.gold && i.gold.recipe_id === keepKey) ||
          (i.pred && i.pred.pred_id === keepKey)
      );
      if (found >= 0) nextIdx = found;
    }
    state.outputs.selectedIndex = Math.min(nextIdx, Math.max(0, state.outputs.items.length - 1));
    renderOutputs();
  } catch (err) {
    setStatus(`Compare failed: ${err.message}`, true);
  }
}

function renderOutputs() {
  if (state.tab === "outputs") syncUrlFromState();
  const c = state.outputs.counts;
  const countsEl = document.getElementById("out-counts-text");
  if (c) {
    countsEl.textContent =
      `Matched: ${c.matched} (Low F1: ${c.low_score}) | Unmatched: ${c.unmatched} | Omitted: ${c.omitted} | Excluded: ${c.excluded || 0} | Noted: ${c.reviewed}`;
  }

  const listEl = document.getElementById("out-list");
  listEl.replaceChildren();
  const items = state.outputs.items;
  const emptyEl = document.getElementById("out-empty-state");
  const detailEl = document.getElementById("out-detail-pane");
  if (!items.length) {
    emptyEl.hidden = false;
    detailEl.hidden = true;
    return;
  }
  emptyEl.hidden = true;
  detailEl.hidden = false;

  items.forEach((item, idx) => {
    const st = item.match_status;
    let statusLabel = st === "matched"
      ? "Match"
      : st === "unmatched_pred"
      ? "Unmatched"
      : st === "omitted_gold"
      ? "Omitted"
      : st === "excluded_gold"
      ? "Excluded"
      : "Pred";
    let pillCls = st === "matched"
      ? (item.ece_correct ? "pill pill-ok" : "pill pill-warn")
      : st === "excluded_gold"
      ? "pill pill-muted"
      : "pill pill-err";
    const predTitle = item.pred && item.pred.recipe && item.pred.recipe.title;
    const goldTitle = item.gold && item.gold.structured && item.gold.structured.title;
    const title = predTitle || goldTitle || "(untitled)";
    const f1Str = item.metrics && item.metrics.ingredient_f1 !== undefined && item.metrics.ingredient_f1 !== null
      ? `F1:${item.metrics.ingredient_f1.toFixed(2)}`
      : statusLabel;
    const confStr = item.pred && item.pred.confidence !== null && item.pred.confidence !== undefined
      ? ` | p=${item.pred.confidence.toFixed(2)}`
      : "";

    const btn = el(
      "button",
      {
        type: "button",
        className: `recipe-item-btn${idx === state.outputs.selectedIndex ? " selected" : ""}`,
      },
      [
        el("div", { className: "group-head" }, [
          el("strong", { textContent: (item.gold && item.gold.recipe_id) || (item.pred && item.pred.pred_id) || `Item ${idx + 1}` }),
          el("span", { className: pillCls, textContent: `${f1Str}${confStr}` }),
        ]),
        el("span", { textContent: title }),
      ]
    );
    btn.addEventListener("click", () => {
      state.outputs.selectedIndex = idx;
      renderOutputs();
    });
    listEl.appendChild(el("li", {}, [btn]));
  });

  renderSelectedOutputItem(items[state.outputs.selectedIndex]);
}

function renderSelectedOutputItem(item) {
  const { tier, deckId } = state.outputs;
  const pred = item.pred;
  const gold = item.gold;
  const prec = (pred && pred.recipe) || null;
  const gstruct = (gold && gold.structured) || null;
  const title = (prec && prec.title) || (gstruct && gstruct.title) || "(untitled)";

  document.getElementById("out-heading").textContent = `${title}`;
  document.getElementById("out-index-label").textContent =
    `${state.outputs.selectedIndex + 1} / ${state.outputs.items.length}`;

  const badges = document.getElementById("out-badges");
  badges.replaceChildren();
  badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Status: ${item.match_status}` }));
  if (pred && pred.confidence !== null && pred.confidence !== undefined) {
    badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Conf: ${pred.confidence.toFixed(3)}` }));
  }
  const m = item.metrics || {};
  if (item.content_similarity !== null && item.content_similarity !== undefined) {
    badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Sim: ${item.content_similarity.toFixed(2)}` }));
  }
  if (m.ingredient_f1 !== undefined && m.ingredient_f1 !== null) {
    badges.appendChild(el("span", { className: m.ingredient_f1 >= 0.7 ? "pill pill-ok" : "pill pill-warn", textContent: `Ing F1: ${m.ingredient_f1.toFixed(2)}` }));
  }
  if (m.qty_unit_match !== undefined && m.qty_unit_match !== null) {
    badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Qty/Unit: ${m.qty_unit_match.toFixed(2)}` }));
  }
  if (m.direction_f1 !== undefined && m.direction_f1 !== null) {
    badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Dir F1: ${m.direction_f1.toFixed(2)}` }));
  }
  if (m.title_cer !== undefined && m.title_cer !== null) {
    badges.appendChild(el("span", { className: "pill pill-muted", textContent: `Title CER: ${m.title_cer.toFixed(2)}` }));
  }
  if (item.match_status === "matched") {
    badges.appendChild(el("span", {
      className: item.ece_correct ? "pill pill-ok" : "pill pill-err",
      textContent: item.ece_correct ? "ECE Bar: PASS" : "ECE Bar: FAIL",
    }));
    if (item.face_mismatch) {
      badges.appendChild(el("span", { className: "pill pill-warn", textContent: "Face Mismatch" }));
    }
  }

  const warnRow = document.getElementById("out-warnings");
  warnRow.replaceChildren();
  const warnings = (prec && prec.warnings) || [];
  warnings.forEach((w) => {
    warnRow.appendChild(el("span", { className: "pill pill-warn", textContent: w.code || "WARNING", title: w.message || "" }));
  });

  // Card face thumbnails
  const imgsRow = document.getElementById("out-images");
  imgsRow.replaceChildren();
  const predFaces = (pred && pred.image_ids) || [];
  const goldFaces = (gold && gold.faces) || [];
  const uniqueFaces = Array.from(new Set([...predFaces, ...goldFaces]));
  if (item.face_mismatch) {
    imgsRow.appendChild(
      el("div", {
        className: "face-summary-banner",
        style: "grid-column: 1 / -1; margin-bottom: 0.25rem; font-size: 0.85rem;",
      }, [
        el("strong", { textContent: "Pred faces: " }),
        el("span", { textContent: predFaces.length ? predFaces.join(", ") : "(none)" }),
        el("span", { textContent: "  |  " }),
        el("strong", { textContent: "GT faces: " }),
        el("span", { textContent: goldFaces.length ? goldFaces.join(", ") : "(none)" }),
      ])
    );
  }
  uniqueFaces.forEach((faceId) => {
    const inPred = predFaces.includes(faceId);
    const inGold = goldFaces.includes(faceId);
    const roleTag = inPred && inGold ? "Pred + GT" : inPred ? "Pred ONLY" : "GT ONLY (missed)";
    const roleCls = inPred && inGold ? "pill pill-ok" : inPred ? "pill pill-warn" : "pill pill-err";
    const src = `/api/spotcheck/image/${encodeURIComponent(tier)}/${encodeURIComponent(deckId)}/${encodeURIComponent(faceId)}`;
    const scanBtn = el("button", { type: "button", className: "card-scan-btn" }, [
      el("img", { src, alt: faceId, className: "card-scan-img" }),
    ]);
    scanBtn.addEventListener("click", () => openLightbox(src, `${faceId} (${roleTag})`));
    imgsRow.appendChild(el("div", { className: "face-card" }, [
      el("div", { className: "face-label", style: "display: flex; align-items: center; gap: 0.4rem; flex-wrap: wrap;" }, [
        el("span", { textContent: faceId }),
        el("span", { className: roleCls, textContent: roleTag }),
      ]),
      scanBtn,
    ]));
  });

  // Left panel: Pipeline Final Output
  const predMeta = document.getElementById("out-pred-meta");
  const predIngBody = document.getElementById("out-pred-ing-body");
  const predDirList = document.getElementById("out-pred-dir-list");
  const predNotesUl = document.getElementById("out-pred-notes");
  if (!prec) {
    predMeta.replaceChildren(el("dt", { textContent: "Prediction" }), el("dd", { textContent: "[Omitted — no matching prediction]" }));
    document.getElementById("out-pred-ing-count").textContent = "0";
    document.getElementById("out-pred-dir-count").textContent = "0";
    predIngBody.replaceChildren();
    predDirList.replaceChildren();
    predNotesUl.replaceChildren();
  } else {
    const yStr = (prec.yield_value && (prec.yield_value.original_text || prec.yield_value.normalized_servings)) || "[None]";
    predMeta.replaceChildren(
      el("dt", { textContent: "Title" }),
      el("dd", { textContent: `${prec.title || ""}${prec.title_is_inferred ? " (inferred)" : ""}` }),
      el("dt", { textContent: "Yield" }),
      el("dd", { textContent: String(yStr) }),
      el("dt", { textContent: "Source Notes" }),
      el("dd", { textContent: prec.source_notes || "[None]" })
    );
    const flatIngs = [];
    const flatSteps = [];
    for (const sec of (prec.sections || [])) {
      for (const ing of (sec.ingredients || [])) flatIngs.push({ ...ing, _sec: sec.name });
      for (const st of (sec.steps || [])) flatSteps.push(st);
    }
    document.getElementById("out-pred-ing-count").textContent = String(flatIngs.length);
    predIngBody.replaceChildren();
    flatIngs.forEach((ing, idx) => {
      const qPair = `${ing.quantity || "—"} → ${ing.normalized_quantity !== null && ing.normalized_quantity !== undefined ? ing.normalized_quantity : "—"}`;
      const uPair = `${ing.unit || "—"} → ${ing.normalized_unit || "—"}`;
      predIngBody.appendChild(el("tr", {}, [
        el("td", { textContent: String(idx + 1) }),
        el("td", {}, [el("code", { textContent: ing.original_text || "" })]),
        el("td", { textContent: ing.normalized_text || ing.original_text || "" }),
        el("td", { textContent: qPair }),
        el("td", { textContent: uPair }),
        el("td", {}, [el("strong", { textContent: ing.item || "" })]),
        el("td", { textContent: ing.preparation || "" }),
        el("td", { textContent: ing.note || "" }),
      ]));
    });
    document.getElementById("out-pred-dir-count").textContent = String(flatSteps.length);
    predDirList.replaceChildren();
    flatSteps.forEach((st) => {
      predDirList.appendChild(el("li", { textContent: st.normalized_text || st.text || st.original_text || "" }));
    });
    predNotesUl.replaceChildren();
    const pNotes = prec.notes || [];
    if (pNotes.length) {
      pNotes.forEach((n) => predNotesUl.appendChild(el("li", { textContent: n.text || String(n) })));
    } else {
      predNotesUl.appendChild(el("li", { textContent: "[None]" }));
    }
  }

  // Right panel: GT comparison
  const gtMeta = document.getElementById("out-gt-meta");
  const gtIngBody = document.getElementById("out-gt-ing-body");
  const gtDirList = document.getElementById("out-gt-dir-list");
  if (!gstruct || !gold) {
    gtMeta.replaceChildren(el("dt", { textContent: "Ground Truth" }), el("dd", { textContent: "[No matching GT — unmatched/extra prediction]" }));
    document.getElementById("out-gt-ing-count").textContent = "0";
    document.getElementById("out-gt-dir-count").textContent = "0";
    gtIngBody.replaceChildren();
    gtDirList.replaceChildren();
  } else {
    gtMeta.replaceChildren(
      el("dt", { textContent: "GT ID / Status" }),
      el("dd", { textContent: `${gold.recipe_id} (${gold.structured_status})` }),
      el("dt", { textContent: "Title" }),
      el("dd", { textContent: gstruct.title || "[None]" }),
      el("dt", { textContent: "Yield" }),
      el("dd", { textContent: gstruct.yield || "[None]" })
    );
    const gIngs = gstruct.ingredients || [];
    document.getElementById("out-gt-ing-count").textContent = String(gIngs.length);
    gtIngBody.replaceChildren();
    gIngs.forEach((ing, idx) => {
      gtIngBody.appendChild(el("tr", {}, [
        el("td", { textContent: String(idx + 1) }),
        el("td", {}, [el("code", { textContent: ing.raw || "" })]),
        el("td", { textContent: ing.quantity || "null" }),
        el("td", { textContent: ing.unit || "null" }),
        el("td", {}, [el("strong", { textContent: ing.item || "" })]),
      ]));
    });
    const gDirs = gstruct.directions || [];
    document.getElementById("out-gt-dir-count").textContent = String(gDirs.length);
    gtDirList.replaceChildren();
    gDirs.forEach((d) => gtDirList.appendChild(el("li", { textContent: d })));
  }

  // Hydrate Output Review form
  const rev = item.review || null;
  const rForm = document.getElementById("out-review-form");
  const verdict = (rev && rev.verdict) || "Approved";
  const vRadio = rForm.querySelector(`input[name="out_verdict"][value="${verdict}"]`);
  if (vRadio) vRadio.checked = true;
  const tagSet = new Set((rev && rev.tags) || []);
  for (const cb of rForm.querySelectorAll('input[name="out_tag"]')) {
    cb.checked = tagSet.has(cb.value);
  }
  document.getElementById("out-review-notes").value = (rev && rev.notes) || "";
}

async function submitOutputReview({ advance = false } = {}) {
  const item = state.outputs.items[state.outputs.selectedIndex];
  if (!item) return;
  const rForm = document.getElementById("out-review-form");
  const vEl = rForm.querySelector('input[name="out_verdict"]:checked');
  const tags = Array.from(rForm.querySelectorAll('input[name="out_tag"]:checked')).map((c) => c.value);
  const payload = {
    run: state.outputs.run,
    tier: state.outputs.tier,
    deck_id: state.outputs.deckId,
    item_key: item.item_key,
    verdict: vEl ? vEl.value : "Approved",
    tags,
    notes: document.getElementById("out-review-notes").value || "",
  };
  try {
    const res = await apiJson("/api/outputs/review", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(payload),
    });
    item.review = res.review;
    if (state.outputs.counts) state.outputs.counts.reviewed = res.reviewed_count;
    if (advance && state.outputs.selectedIndex + 1 < state.outputs.items.length) {
      state.outputs.selectedIndex += 1;
    }
    renderOutputs();
    setStatus(`Saved output note for ${item.item_key}`);
  } catch (err) {
    setStatus(`Output note save failed: ${err.message}`, true);
  }
}

async function copyOutputReviewsMarkdown() {
  if (!state.outputs.run) return;
  try {
    const params = new URLSearchParams({
      run: state.outputs.run,
      tier: state.outputs.tier,
      deck_id: state.outputs.deckId,
    });
    const resp = await fetch(`/api/outputs/export?${params.toString()}`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const md = await resp.text();
    await navigator.clipboard.writeText(md);
    setStatus("Copied output review notes Markdown to clipboard");
  } catch (err) {
    setStatus(`Clipboard copy failed: ${err.message}`, true);
  }
}

// ---------------------------------------------------------------------------
// Eval Set Builder
// ---------------------------------------------------------------------------
const TILE_MODALITY_OPTIONS = [
  ["HANDWRITTEN", "Handwritten (cursive or print)"],
  ["TYPEWRITTEN", "Typed (typewriter)"],
  ["PRINTED", "Printed (book or clipping)"],
  ["MIXED", "Mixed"],
];

const GROUP_MODALITY_OPTIONS = [
  ["HANDWRITTEN", "Handwritten (cursive or print)"],
  ["TYPEWRITTEN", "Typed (typewriter)"],
  ["PRINTED", "Printed (book or clipping)"],
  ["mixed", "Mixed"],
];

const START_REGION_OPTIONS = [
  ["", "Full page / single recipe"],
  ["top", "Top (1st page)"],
  ["middle", "Middle (1st page)"],
  ["bottom", "Bottom (1st page)"],
  ["left", "Left column (1st page)"],
  ["right", "Right column (1st page)"],
];

let lastHighlightedFace = { stagedName: null, at: 0 };

function scrollBuilderGridToFace(stagedName) {
  if (!stagedName) return;
  const now = Date.now();
  if (lastHighlightedFace.stagedName === stagedName && now - lastHighlightedFace.at < 120) {
    return;
  }
  lastHighlightedFace = { stagedName, at: now };

  const grid = document.getElementById("b-image-grid");
  if (!grid) return;
  const tile = Array.from(grid.querySelectorAll(".img-tile")).find(
    (node) => node.dataset.stagedName === stagedName
  );
  if (!tile) return;

  const prefersReduced =
    typeof window.matchMedia === "function" &&
    window.matchMedia("(prefers-reduced-motion: reduce)").matches;
  const gridRect = grid.getBoundingClientRect();
  const tileRect = tile.getBoundingClientRect();
  const tileTopInGrid = tileRect.top - gridRect.top + grid.scrollTop;
  const targetScrollTop = Math.max(
    0,
    tileTopInGrid - Math.max(0, (grid.clientHeight - tile.offsetHeight) / 2)
  );
  grid.scrollTo({ top: targetScrollTop, behavior: prefersReduced ? "auto" : "smooth" });

  for (const prev of grid.querySelectorAll(".img-tile.tile-focus-highlight")) {
    prev.classList.remove("tile-focus-highlight");
    if (prev._highlightTimer) {
      window.clearTimeout(prev._highlightTimer);
      prev._highlightTimer = null;
    }
  }
  void tile.offsetWidth;
  tile.classList.add("tile-focus-highlight");
  tile._highlightTimer = window.setTimeout(() => {
    tile.classList.remove("tile-focus-highlight");
    tile._highlightTimer = null;
  }, 1800);
}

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
    const hasPreferred =
      preferredSessionId && state.builder.sessions.some((s) => s.session_id === preferredSessionId);
    const sid = hasPreferred ? preferredSessionId : state.builder.sessions[0].session_id;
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
  renderBuilder({ preserveScroll: false });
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
    if (state.builder.draft === d && saved && typeof saved === "object") {
      if (saved.updated_at !== undefined) d.updated_at = saved.updated_at;
    }
    renderBuilderValidation();
    if (!silent) setStatus(`Saved draft ${d.session_id}`);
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

function renderBuilder({ preserveScroll = true, scrollGroupsToBottom = false } = {}) {
  const d = state.builder.draft;
  if (!d) return;
  if (state.tab === "builder") syncUrlFromState();

  const grid = document.getElementById("b-image-grid");
  const groupsEl = document.getElementById("b-groups-list");
  const prevGridScroll = preserveScroll && grid ? grid.scrollTop : 0;
  const prevGroupsScroll = preserveScroll && groupsEl ? groupsEl.scrollTop : 0;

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

    const modSelect = el(
      "select",
      { "aria-label": `Modality for ${img.original_name}` },
      TILE_MODALITY_OPTIONS.map(([val, label]) => el("option", { value: val, textContent: label }))
    );
    modSelect.value = img.modality === "mixed" ? "MIXED" : (img.modality || "HANDWRITTEN");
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
        {
          className: `img-tile${isSel ? " selected" : ""}${isDist ? " distractor" : ""}`,
          "data-staged-name": img.staged_name,
        },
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
      const originalName = nameByStaged.get(sname) || sname;
      const faceSrc = `/api/builder/sessions/${encodeURIComponent(d.session_id)}/image/${encodeURIComponent(sname)}`;
      const faceBtn = el("button", {
        type: "button",
        className: "group-face-link",
        title: "Click to zoom / inspect image",
        "aria-label": `Zoom image ${fIdx + 1}: ${originalName}`,
        textContent: `${fIdx + 1}. ${originalName}`,
      });
      faceBtn.addEventListener("click", () => openLightbox(faceSrc, originalName));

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
          faceBtn,
          el("div", { className: "inline-btns" }, [upBtn, rmBtn]),
        ])
      );
    });

    const focusFirstFace = () => {
      if (grp.faces && grp.faces.length) {
        scrollBuilderGridToFace(grp.faces[0]);
      }
    };

    const regionId = `b-region-${gIdx}`;
    const startRegionSel = el(
      "select",
      { id: regionId, "aria-label": `Recipe ${grp.recipe_id} start region (1st page)` },
      START_REGION_OPTIONS.map(([val, label]) => el("option", { value: val, textContent: label }))
    );
    const normalizedRegion = (grp.start_region || "").trim().toLowerCase();
    const validRegion = START_REGION_OPTIONS.some(([val]) => val === normalizedRegion);
    startRegionSel.value = validRegion ? normalizedRegion : "";
    startRegionSel.addEventListener("change", () => {
      grp.start_region = startRegionSel.value;
    });
    startRegionSel.addEventListener("focus", focusFirstFace);
    startRegionSel.addEventListener("click", focusFirstFace);

    const hintId = `b-hint-${gIdx}`;
    const hintIn = el("input", {
      id: hintId,
      type: "text",
      value: grp.draft_hint || "",
      placeholder: "Optional title / disambiguation hint (e.g. Lemon Bars)",
    });
    hintIn.addEventListener("input", () => {
      grp.draft_hint = hintIn.value;
    });
    hintIn.addEventListener("focus", focusFirstFace);
    hintIn.addEventListener("click", focusFirstFace);

    const modSel = el(
      "select",
      { "aria-label": `Recipe ${grp.recipe_id} modality` },
      GROUP_MODALITY_OPTIONS.map(([val, label]) => el("option", { value: val, textContent: label }))
    );
    modSel.value = grp.modality === "MIXED" ? "mixed" : (grp.modality || "HANDWRITTEN");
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
        el("div", { className: "group-hint-row" }, [
          el("div", { className: "field-block" }, [
            el("label", { for: regionId, textContent: "Start Region (1st page)" }),
            startRegionSel,
          ]),
          el("div", { className: "field-block" }, [
            el("label", { for: hintId, textContent: "Optional Title / Disambiguation Hint" }),
            hintIn,
          ]),
        ]),
        el("div", { className: "group-meta-grid" }, [modSel, legSel, eraIn, polSel]),
        el("div", { className: "group-flags-row" }, [
          el("label", {}, [inferredCb, " Pairing inferred"]),
          el("label", {}, [famousCb, " Famous / memorization risk"]),
        ]),
      ])
    );
  });

  if (preserveScroll) {
    if (grid) grid.scrollTop = prevGridScroll;
    if (groupsEl) {
      groupsEl.scrollTop = scrollGroupsToBottom ? groupsEl.scrollHeight : prevGroupsScroll;
    }
  } else {
    if (grid) grid.scrollTop = 0;
    if (groupsEl) groupsEl.scrollTop = 0;
  }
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
  const initialModality =
    firstImg && firstImg.modality === "MIXED"
      ? "mixed"
      : (firstImg && firstImg.modality) || "HANDWRITTEN";
  d.recipes.push({
    recipe_id: rid,
    faces: [...state.builder.selectedFaces],
    draft_hint: "",
    start_region: "",
    modality: initialModality,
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
  renderBuilder({ preserveScroll: true, scrollGroupsToBottom: true });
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
  scrollBuilderGridToFace(nextImg.staged_name);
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
  document.getElementById("tab-outputs").addEventListener("click", () => switchTab("outputs"));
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

  // Inline GT editor controls
  document.getElementById("sc-edit-gt-btn").addEventListener("click", () => {
    if (state.spotcheck.editing) closeGtEditor();
    else openGtEditor();
  });
  document.getElementById("sc-ed-add-ing-btn").addEventListener("click", () => addEditorIngRow({}));
  document.getElementById("sc-ed-cancel-btn").addEventListener("click", closeGtEditor);
  document.getElementById("sc-gt-editor").addEventListener("submit", (e) => {
    e.preventDefault();
    submitGtEditor();
  });

  // Final Output Review controls
  document.getElementById("out-run").addEventListener("change", (e) => {
    const chosen = state.outputs.runs.find((r) => r.run === e.target.value);
    state.outputs.run = e.target.value;
    if (chosen) {
      state.outputs.tier = chosen.tier;
      populateOutputDeckOptions(chosen);
    }
    loadOutputCompare();
  });
  document.getElementById("out-deck").addEventListener("change", (e) => {
    state.outputs.deckId = e.target.value;
    loadOutputCompare();
  });
  document.getElementById("out-filter").addEventListener("change", (e) => {
    state.outputs.filterMode = e.target.value;
    loadOutputCompare();
  });
  document.getElementById("out-prev-btn").addEventListener("click", () => {
    if (state.outputs.selectedIndex > 0) {
      state.outputs.selectedIndex -= 1;
      renderOutputs();
    }
  });
  document.getElementById("out-next-btn").addEventListener("click", () => {
    if (state.outputs.selectedIndex + 1 < state.outputs.items.length) {
      state.outputs.selectedIndex += 1;
      renderOutputs();
    }
  });
  document.getElementById("out-review-form").addEventListener("submit", (e) => {
    e.preventDefault();
    submitOutputReview({ advance: false });
  });
  document.getElementById("out-save-next-btn").addEventListener("click", () =>
    submitOutputReview({ advance: true })
  );
  document.getElementById("out-copy-md-btn").addEventListener("click", copyOutputReviewsMarkdown);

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

  // Keyboard navigation in Spot-Check & Outputs when not typing in an input
  document.addEventListener("keydown", (e) => {
    const tag = (e.target && e.target.tagName) || "";
    if (["INPUT", "TEXTAREA", "SELECT"].includes(tag) || (e.target && e.target.isContentEditable)) return;
    if (state.tab === "spotcheck" && !state.spotcheck.editing) {
      if (e.key === "ArrowRight" && state.spotcheck.selectedIndex + 1 < state.spotcheck.items.length) {
        state.spotcheck.selectedIndex += 1;
        renderSpotcheck();
      } else if (e.key === "ArrowLeft" && state.spotcheck.selectedIndex > 0) {
        state.spotcheck.selectedIndex -= 1;
        renderSpotcheck();
      }
    } else if (state.tab === "outputs") {
      if (e.key === "ArrowRight" && state.outputs.selectedIndex + 1 < state.outputs.items.length) {
        state.outputs.selectedIndex += 1;
        renderOutputs();
      } else if (e.key === "ArrowLeft" && state.outputs.selectedIndex > 0) {
        state.outputs.selectedIndex -= 1;
        renderOutputs();
      }
    }
  });

  const initial = parseInitialUrlParams();
  if (initial.tab === "outputs") {
    switchTab("outputs", { loadDefault: false, syncUrl: false });
    loadOutputRuns({ run: initial.run, deck: initial.deck, filter: initial.filter, item: initial.item });
    loadSpotcheckTiers();
  } else if (initial.tab === "builder") {
    switchTab("builder", { loadDefault: false, syncUrl: false });
    loadBuilderSessions(initial.session);
    loadSpotcheckTiers();
  } else {
    loadSpotcheckTiers({ tier: initial.tier, deck: initial.deck, mode: initial.mode, item: initial.item });
  }
});
