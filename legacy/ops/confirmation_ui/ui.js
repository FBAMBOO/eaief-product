(() => {
  "use strict";
  const api = window.EAIEF;
  const groups = api.data.groups;
  const intake = api.data.intake;
  const items = groups.flatMap(group => group.items.map(item => ({ group, item })));
  const labels = { all: "All", empty: "Unanswered this round", draft: "Draft", complete: "Complete" };
  const byId = new Map(items.map(entry => [entry.item.id, entry]));
  const findText = new Map(items.map(({ group, item }) => [item.id, [
    group.label, item.id, item.title, item.summary, ...(item.context || []).flatMap(row => [row.label, row.text])
  ].join(" ").toLocaleLowerCase()]));
  const el = id => document.getElementById(id);
  const mobile = window.matchMedia("(max-width:700px)");
  let groupId = null;
  let filter = "all";
  let query = "";
  let currentId = null;
  let visible = [];
  let noticeTimer = null;
  let fieldLinks = [];

  function element(tag, cls, text) {
    const node = document.createElement(tag);
    if (cls) node.className = cls;
    if (text != null) node.textContent = String(text);
    return node;
  }

  function button(cls, text, action) {
    const b = element("button", cls, text);
    b.type = "button";
    b.addEventListener("click", action);
    return b;
  }

  function notify(text, error = false) {
    clearTimeout(noticeTimer);
    const n = el("notice");
    n.hidden = false;
    n.dataset.level = error ? "error" : "info";
    n.textContent = text;
    if (error) n.focus();
    else noticeTimer = window.setTimeout(() => { n.hidden = true; }, 7500);
  }

  function badge(status) {
    const wrapper = element("span", "badge " + status);
    wrapper.append(element("i", "dot " + status), document.createTextNode(labels[status] || status));
    return wrapper;
  }

  function receiptDate(value) {
    return new Intl.DateTimeFormat("en-US", {
      timeZone:"Asia/Shanghai", year:"numeric", month:"2-digit", day:"2-digit",
      hour:"2-digit", minute:"2-digit", second:"2-digit", hourCycle:"h23"
    }).format(new Date(value)) + " (Shanghai time)";
  }

  function showIntake() {
    if (!intake) return;
    el("receipt-overview").hidden = false;
    el("receipt-total").textContent = "Received " + intake.count + " responses covering " +
      Object.keys(intake.items).length + " / " + items.length + " items. Latest export: " +
      receiptDate(intake.latestExportedAt) + ".";
    el("receipt-effect").textContent = "This intake granted zero new formal releases. Dispositions: " +
      intake.latestCounts.map(row => row.label + " " + row.count + " items").join(",") + ".";
    el("progress-caption").textContent = "Local draft progress";
    el("known-basis").textContent = "Earlier responses are on file. Continue your local draft or import your last response and update only the items that have changed.";
  }

  function updateOverview() {
    const counts = api.counts();
    const percent = counts.total ? Math.round(100 * counts.complete / counts.total) : 0;
    el("progress-dial").style.setProperty("--fill", percent + "%");
    el("percent").textContent = percent + "%";
    el("total-count").textContent = "Total: " + counts.total + " items";
    for (const name of ["complete", "draft", "empty"]) el(name + "-count").textContent = counts[name];
    const store = api.storageStatus();
    el("storage-warning").hidden = store !== "unavailable";
    document.body.classList.toggle("storage-unavailable", store === "unavailable");
    const msg = store === "unavailable" ? "Export to retain your responses" : store === "saved" ? "Draft saved on this device" : "Complete on this device";
    el("storage-state").textContent = msg;
    const localStatus = el("local-save");
    if (localStatus) localStatus.textContent = msg;
    for (const node of el("group-nav").querySelectorAll("button")) {
      const group = groups.find(g => g.id === node.dataset.group);
      const subset = group ? group.items.map(i => i.id) : items.map(i => i.item.id);
      const filled = subset.filter(id => api.status(id) === "complete").length;
      const small = node.querySelector("small");
      small.textContent = filled + "/" + subset.length;
      node.title = node.querySelector(".nav-label").textContent + "; complete: " + filled + " items out of " + subset.length + " items";
    }
  }

  function matches({ group, item }) {
    return (groupId === null || group.id === groupId)
      && (filter === "all" || api.status(item.id) === filter)
      && (!query || findText.get(item.id).includes(query));
  }

  function updateStepButtons() {
    const index = visible.findIndex(entry => entry.item.id === currentId);
    const prev = el("prev-item");
    const next = el("next-item");
    if (prev) prev.disabled = index < 1;
    if (next) next.disabled = index < 0 ? visible.length === 0 : index + 1 >= visible.length;
  }

  function renderList() {
    const list = el("item-list");
    const top = list.scrollTop;
    visible = items.filter(matches);
    const fragment = document.createDocumentFragment();
    visible.forEach(({ item }) => {
      const b = button("item-button", null, () => openItem(item.id, true));
      b.setAttribute("aria-current", String(item.id === currentId));
      const meta = element("span", "queue-row-meta");
      meta.append(element("span", "item-id", item.id), badge(api.status(item.id)));
      b.append(meta, element("strong", null, item.title));
      const received = intake?.items[item.id];
      if (received) b.append(element("span", "queue-receipt", "Received · " + received.label));
      fragment.append(b);
    });
    if (!visible.length) {
      const empty = element("div", "empty-message", "No matching items.");
      empty.append(button("empty-action", "Show all items in this group", () => {
        query = ""; el("search").value = ""; setFilter("all");
      }));
      fragment.append(empty);
    }
    list.replaceChildren(fragment);
    list.scrollTop = top;
    el("visible-count").textContent = visible.length + " items";
    updateStepButtons();
  }

  function chooseVisible() {
    visible = items.filter(matches);
    if (!visible.some(entry => entry.item.id === currentId)) currentId = visible[0]?.item.id ?? null;
    renderList();
    renderDetail();
    updateOverview();
  }

  function setGroup(id) {
    groupId = id;
    for (const b of el("group-nav").querySelectorAll("button")) {
      b.setAttribute("aria-current", String((b.dataset.group || null) === id));
    }
    el("group-select").value = id || "";
    el("item-list").scrollTop = 0;
    chooseVisible();
  }

  function setFilter(value) {
    filter = value;
    for (const b of el("filters").querySelectorAll("button")) {
      b.setAttribute("aria-pressed", String(b.dataset.filter === value));
    }
    el("item-list").scrollTop = 0;
    chooseVisible();
  }

  function openItem(id, userInitiated) {
    if (!byId.has(id)) return;
    currentId = id;
    renderList();
    renderDetail();
    updateOverview();
    if (userInitiated) {
      document.body.classList.add("reading");
      if (mobile.matches) el("detail").scrollIntoView({ block: "start" });
      el("detail-title")?.focus({ preventScroll: true });
    }
  }

  function writeField(item, key, value) {
    const before = api.status(item.id);
    try {
      api.set(item.id, key, value);
      const after = api.status(item.id);
      if (after !== before) {
        renderList();
        el("detail-status").replaceChildren(badge(after));
      }
      refreshRequired(item);
      if (key === "decision") updateMaterials(item);
      updateOverview();
    } catch (err) {
      notify("This response could not be saved." + (err.message || String(err)), true);
    }
  }

  function refreshRequired(item) {
    const decision = api.get(item.id).decision || "";
    fieldLinks.forEach(({ field, input, indicator }) => {
      const required = field.required === true || (field.requiredFor || []).includes(decision);
      indicator.hidden = !required;
      input.setAttribute("aria-required", String(required));
    });
  }

  function updateMaterials(item) {
    const extra = el("materials");
    if (!extra) return;
    const response = api.get(item.id);
    const positive = (item.positive || []).includes(response.decision);
    const hasMaterials = item.fields.some(f => f.key !== "remarks" && String(response[f.key] || "").trim());
    extra.open = positive || hasMaterials;
    extra.querySelector("summary").textContent = positive ? "Supporting materials for this decision" : "Supporting materials (optional)";
  }

  function makeField(item, field, index, response) {
    const isDecision = field.key === "decision";
    const wide = isDecision || field.type === "textarea" || (field.options || []).some(s => s.length > 18);
    const box = element("div", "field" + (wide ? " wide" : ""));
    const header = element("div", "label-row");
    const inputId = "answer-field-" + index;
    const label = element("label", null, field.label);
    label.htmlFor = inputId;
    const required = element("span", "required-note", isDecision ? "Required for a complete response" : "Required");
    header.append(label, required);
    let input;
    if (field.type === "select") {
      input = element("select");
      const blank = element("option", null, isDecision ? "Select a response for this item" : "Select an option");
      blank.value = "";
      input.append(blank);
      (field.options || []).filter(value => value !== "").forEach(value => {
        const option = element("option", null, isDecision ? (item.decisionLabels?.[value] || value) : value);
        option.value = value;
        input.append(option);
      });
    } else if (field.type === "textarea") {
      input = element("textarea");
      input.rows = 2;
    } else {
      input = element("input");
      input.type = ["text","date","datetime-local"].includes(field.type) ? field.type : "text";
    }
    if (field.type === "text" || field.type === "textarea") input.maxLength = 20000;
    input.id = inputId;
    input.name = field.key;
    if (field.placeholder) input.placeholder = field.placeholder;
    input.value = response[field.key] ?? "";
    if (field.type === "select" || field.type === "date" || field.type === "datetime-local") {
      input.addEventListener("change", () => writeField(item, field.key, input.value));
    } else {
      input.addEventListener("input", ev => { if (!ev.isComposing) writeField(item, field.key, input.value); });
      input.addEventListener("compositionend", () => writeField(item, field.key, input.value));
    }
    fieldLinks.push({ field, input, indicator:required });
    box.append(header, input);
    return box;
  }

  async function copyHash(code, btn) {
    try {
      if (!navigator.clipboard?.writeText) throw new Error();
      await navigator.clipboard.writeText(code.textContent);
      btn.textContent = "Copied";
    } catch {
      const range = document.createRange();
      range.selectNodeContents(code);
      const selection = window.getSelection();
      selection.removeAllRanges();
      selection.addRange(range);
      notify("Digest selected. Use your system's Copy command.");
    }
  }

  function renderContext(item, group) {
    const details = element("details", "context");
    const heading = element("summary", null, "View the basis and scope");
    const dl = element("dl");
    (item.context || []).forEach(entry => {
      if (entry.text != null && String(entry.text).trim()) dl.append(element("dt", null, entry.label), element("dd", null, entry.text));
    });
    if (item.subjectSha256) {
      const code = element("code", "hash", item.subjectSha256);
      const copy = button("copy-button", "Copy digest", () => copyHash(code, copy));
      const dd = element("dd");
      dd.append(code, copy);
      dl.append(element("dt", null, "Candidate SHA-256"), dd);
    }
    if (group.description) dl.append(element("dt", null, group.label), element("dd", null, group.description));
    details.append(heading, dl);
    return dl.children.length ? details : null;
  }

  function renderDetail() {
    const block = el("detail");
    fieldLinks = [];
    if (!currentId) {
      const msg = element("p", "empty-message", "Select an item to enter a response.");
      block.replaceChildren(msg);
      return;
    }
    const { item, group } = byId.get(currentId);
    const response = api.get(item.id);
    const back = button("back-list", "← Back to the item list", () => {
      document.body.classList.remove("reading");
      el("review-title").focus();
    });
    const meta = element("div", "detail-meta");
    const status = element("span");
    status.id = "detail-status";
    status.style.marginLeft = "auto";
    status.append(badge(api.status(item.id)));
    meta.append(element("span","item-id",item.id),element("span",null,group.short || group.label),status);
    const title = element("h2", null, item.title);
    title.id = "detail-title";
    title.tabIndex = -1;
    const summary = element("p", "detail-summary", item.summary || "");
    const context = renderContext(item, group);
    const form = element("section","form-area");
    form.setAttribute("aria-label","Response for this item");
    const heading = element("h3",null,"Response for this item");
    const fields = element("div","fields");
    const decision = { key:"decision", label:"Decision", required:true, type:"select", options:item.decisions };
    fields.append(makeField(item,decision,0,response));
    const notes = item.fields.find(f => f.key === "remarks");
    if (notes) fields.append(makeField(item,notes,1,response));
    const guidance = element("p","decision-guidance","Enter a decision or the information you have, then export a draft. The records custodian registers it after checking the original evidence.");
    form.append(heading,guidance,fields);
    const receivedFields = api.data.materialReturns?.human?.[item.id]?.fields;
    if (!api.sit && receivedFields && Object.keys(receivedFields).some(key => !response[key])) {
      form.append(button("button","Use the materials already registered for this item",() => {
        for (const [key,value] of Object.entries(receivedFields)) {
          if(key !== "decision" && !api.get(item.id)[key]) api.set(item.id,key,value);
        }
        openItem(item.id,false);
      }));
    }
    const remaining = item.fields.filter(f => f.key !== "decision" && f.key !== "remarks");
    if (remaining.length) {
      const more = element("details","materials");
      more.id = "materials";
      const body = element("div","fields");
      remaining.forEach((field,i) => body.append(makeField(item,field,i+2,response)));
      more.append(element("summary",null,"Supporting materials (optional)"),body);
      form.append(more);
    }
    const footer = element("div","detail-footer");
    const save = element("span","saved-text");
    save.id = "local-save";
    const steps = element("div","step-buttons");
    const step = delta => {
      const i = visible.findIndex(row => row.item.id === item.id);
      const target = i < 0 && delta > 0 ? 0 : i + delta;
      if (visible[target]) openItem(visible[target].item.id, true);
    };
    const prev = button("button","Previous item",() => step(-1));
    const next = button("button","Next item",() => step(1));
    prev.id = "prev-item"; next.id = "next-item";
    steps.append(prev,next); footer.append(save,steps);
    block.replaceChildren(back,meta,title);
    if (summary.textContent) block.append(summary);
    const received = intake?.items[item.id];
    if (received) {
      const receipt = element("section","item-receipt");
      receipt.setAttribute("aria-label","Latest intake result for this item");
      receipt.append(element("h3",null,"Latest intake · " + received.label),
        element("p",null,received.detail));
      if (received.nodes.length) receipt.append(element("p","receipt-meta","Related node " + received.nodes.join(",")));
      receipt.append(element("p","receipt-meta","Response exported at " + receiptDate(received.exportedAt)));
      block.append(receipt);
    }
    if (context) block.append(context);
    block.append(form,footer);
    refreshRequired(item);
    updateMaterials(item);
    updateStepButtons();
  }

  const allGroups = [{ id:"", label:"All items" }, ...groups];
  allGroups.forEach(g => {
    const b = button("nav-row", null, () => setGroup(g.id || null));
    b.dataset.group = g.id;
    b.append(element("span","nav-label",g.label),element("small"));
    el("group-nav").append(b);
    const option = element("option",null,g.label);
    option.value = g.id;
    el("group-select").append(option);
  });
  el("group-select").addEventListener("change", ev => setGroup(ev.target.value || null));
  Object.entries(labels).forEach(([id,label]) => {
    const b = button("filter",label,() => setFilter(id));
    b.dataset.filter = id;
    b.setAttribute("aria-pressed",String(id === filter));
    el("filters").append(b);
  });
  el("search").addEventListener("input", ev => {
    if (ev.isComposing) return;
    query = ev.target.value.trim().toLocaleLowerCase();
    chooseVisible();
  });
  el("search").addEventListener("compositionend", ev => {
    query = ev.target.value.trim().toLocaleLowerCase(); chooseVisible();
  });
  el("export-button").addEventListener("click", () => {
    try {
      const result = api.exportAnswers();
      notify("Exported " + result.answered + " responses: " + result.complete + " complete and " + result.draft + " drafts.");
    } catch (err) {
      notify("No responses were exported." + (err.message || String(err)), true);
    }
  });
  el("import-button").addEventListener("click", () => el("import-file").click());
  el("import-file").addEventListener("change", async ev => {
    const input = ev.target;
    const file = input.files[0];
    if (!file) return;
    try {
      const result = await api.importAnswers(file);
      chooseVisible();
      notify("Imported " + result.imported + " responses.");
    } catch (err) {
      notify("No responses were imported." + (err.message || String(err)), true);
    } finally {
      input.value = "";
    }
  });
  window.addEventListener("eaief-draft-updated", event => {
    const { id, key } = event.detail || {};
    if (id === currentId && byId.has(id)) {
      const link = fieldLinks.find(row => row.field.key === key);
      if (link) {
        const value = api.get(id)[key] || "";
        if (value !== link.input.value) {
          const input = link.input;
          const start = input.selectionStart;
          const end = input.selectionEnd;
          input.value = value;
          if (document.activeElement === input && typeof start === "number" && typeof end === "number") {
            input.setSelectionRange(Math.min(start,value.length),Math.min(end,value.length));
          }
        }
      }
      el("detail-status").replaceChildren(badge(api.status(id)));
      refreshRequired(byId.get(id).item);
      if (key === "decision" || key !== "remarks" && api.get(id)[key]) updateMaterials(byId.get(id).item);
    }
    renderList(); updateOverview();
  });
  showIntake();
  document.addEventListener("eaief:site-materials", ev => {
    query = "";
    el("search").value = "";
    setFilter("all");
    setGroup("site");
    if (typeof ev.detail === "string" && byId.get(ev.detail)?.group.id === "site") openItem(ev.detail, true);
  });
  setGroup(null);
  if (api.sit) setFilter("draft");
})();
