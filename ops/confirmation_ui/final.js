(() => {
  "use strict";
  const {model, offer, filed, direction, limits} = JSON.parse(document.getElementById("final-model").textContent);
  const credential = new RegExp(limits.credential, "i");
  const byId = id => document.getElementById(id);
  const covered = new Set(direction?.material_ids || []);
  if (direction) {
    const day = new Intl.DateTimeFormat("en-US", {timeZone: "Asia/Shanghai", dateStyle: "long"})
      .format(new Date(direction.received_at));
    byId("workbench-guidance").textContent = day + ", the owner authorized " + (covered.size + 1)
      + " listed items within their existing scopes. Development, testing and remediation use local isolation and synthetic data. The recorded decision covers SIGN-AC12.";
  } else if (offer) {
    byId("workbench-guidance").textContent = "Decide SIGN-AC12, then provide materials for the seven cases and gates F2–F5. Enter shared site information once.";
  } else {
    byId("workbench-guidance").textContent = (filed ? "The recorded decision accepts SIGN-AC12 within the isolated scope." : "")
      + "You may submit additional case and stage-gate materials as they become available.";
  }
  if (!offer) byId("final-export").textContent = "Export supplemental materials as JSON";
  function node(tag, text, className) {
    const el = document.createElement(tag);
    if (text !== undefined) el.textContent = text;
    if (className) el.className = className;
    return el;
  }
  function sourceLink(title, path) {
    const link = node("a", title);
    link.href = "../../" + path.split("/").map(encodeURIComponent).join("/");
    link.target = "_blank";
    link.rel = "noopener";
    return link;
  }
  function more(parent, label) {
    const el = node("details");
    el.append(node("summary", label));
    parent.append(el);
    return el;
  }
  function showEvidence(panel, id) {
    const outcome = direction?.followup?.items[id];
    if (!outcome) return;
    const section = node("section", undefined, "scoped-evidence");
    section.append(node("h3", "Results for this isolated run"), node("p", outcome.local_result));
    if (outcome.remaining) section.append(node("h3", "Still required for formal acceptance"), node("p", outcome.remaining));
    const links = node("div", undefined, "shared");
    const independent = outcome.materials.find(ref => ref.path.endsWith("/review.json"));
    const evidence = [outcome.materials[0], independent || outcome.materials[1]].filter(Boolean);
    for (const ref of new Set(evidence)) {
      const file = ref.path.split("/").pop();
      links.append(sourceLink(ref === independent ? "Independent review record" : "View " + file, ref.path));
    }
    links.append(sourceLink("All evidence (" + outcome.materials.length + ")", direction.followup.index));
    section.append(links);
    panel.append(section);
  }
  function selectField(parent, id, label, options) {
    const caption = node("label", label, "field");
    const control = node("select");
    control.id = id;
    caption.htmlFor = id;
    options.forEach(([value, text]) => control.add(new Option(text, value)));
    parent.append(caption, control);
    return control;
  }
  const statuses = [
    ["", "Unanswered this round"], ["PROVIDED", "Submit the listed materials for verification"], ["PENDING", "Materials outstanding"],
    ["DEFER", "Defer processing"], ["UNAVAILABLE", "Currently unavailable"]
  ];
  const decisions = [["", "Select an option"], ["APPROVE", "Accept the results for this internal isolated scope"], ["DEFER", "Defer the decision"], ["RETURN", "Return for correction"]];
  const names = new Map();
  const controls = new Map();
  const order = [];
  const groups = new Map(model.groups.map(item => [item.id, item.title]));
  const draftKey = "eaief-final:" + model.catalog_sha256 + ":" + (offer?.target_sha256 || "no-offer");
  let draft = {};
  try {
    const previous = filed && "eaief-final:" + model.catalog_sha256 + ":" + filed.target_sha256;
    const saved = localStorage.getItem(draftKey) || (previous && localStorage.getItem(previous));
    draft = JSON.parse(saved || "{}") || {};
  } catch {
    byId("draft-note").textContent = "The local draft could not be restored.";
  }
  let sign;
  let active;
  function addPanel(id, category, title, navigationTitle) {
    const panel = node("section");
    panel.id = "panel-" + id;
    panel.hidden = true;
    const heading = node("h2", title);
    heading.id = "title-" + id;
    panel.setAttribute("aria-labelledby", heading.id);
    panel.append(node("p", category === "Materials received" || category === "Owner decision" ? category : category + " · " + id, "category"), heading);
    byId("panels").append(panel);
    const nav = node("button", undefined, "nav-row");
    nav.type = "button";
    nav.id = "nav-" + id;
    nav.setAttribute("aria-controls", panel.id);
    const status = node("span", "", "nav-state");
    nav.append(node("span", navigationTitle || id), status);
    nav.addEventListener("click", () => show(id, true));
    byId("index").append(nav);
    names.set(id, {panel, nav, status});
    order.push(id);
    return panel;
  }
  function show(id, focus) {
    if (!names.has(id)) return;
    active = id;
    for (const [key, {panel, nav}] of names) {
      panel.hidden = key !== id;
      nav.setAttribute("aria-current", String(key === id));
    }
    byId("previous").disabled = id === order[0];
    byId("next").disabled = id === order[order.length - 1];
    if (focus) byId("current").focus();
  }
  function collect() {
    const values = {};
    for (const [id, {status, inputs}] of controls) {
      const edits = {};
      for (const {field, input} of inputs) {
        if (input.value !== field.value && !credential.test(input.value)) edits[field.id] = input.value;
      }
      if (status.value || Object.keys(edits).length) values[id] = {status: status.value, edits};
    }
    return {sign: sign?.value || "", values};
  }
  function progress() {
    let answered = 0;
    for (const [id, {status}] of controls) {
      names.get(id).status.textContent = status.value ? "Answered" : "";
      if (status.value) answered++;
    }
    if (sign?.value) answered++;
    names.get("SIGN-AC12").status.textContent = filed ? "Accepted" : sign?.value ? "Selected" : "";
    const total = controls.size + Number(Boolean(sign));
    byId("response-count").textContent = offer ? "Responses this round: " + answered + " / " + total : "Supplemental material entries: " + answered + " items";
    byId("remaining-count").textContent = offer ? "Complete all items or export a partial response" : "Submit new materials separately when available";
    byId("progress-track").hidden = !offer;
    byId("progress-track").firstElementChild.style.width = (total ? answered / total * 100 : 0) + "%";
    byId("final-export").disabled = !answered && !Object.keys(collect().values).length;
  }
  function changed(event) {
    event.target.setCustomValidity("");
    byId("notice").textContent = "";
    try {
      localStorage.setItem(draftKey, JSON.stringify(collect()));
      byId("draft-note").textContent = "Draft saved in this browser";
    } catch {
      byId("draft-note").textContent = "This browser cannot save the draft. Export it before closing.";
    }
    progress();
  }
  function addHeading(text) { byId("index").append(node("h2", text)); }
  addHeading("Owner decision");
  const ac = addPanel("SIGN-AC12", "Owner decision", "SIGN-AC12 · Business action approval", "SIGN-AC12 · Individual acceptance");
  if (offer) {
    ac.append(node("p", offer.qa.scope, "description"), node("h3", "Verified by independent QA"), node("p", offer.qa.method));
    const evidence = more(ac, "View the acceptance criteria, tested version and independent opinion");
    evidence.append(node("p", offer.target.requirement), node("p", "Independent criterion: " + offer.target.oracle),
      node("p", "Decision subject SHA-256: " + offer.target_sha256),
      sourceLink("Open the original independent QA record", offer.qa.path));
    for (const [key, record] of Object.entries(offer.target.evidence)) {
      const p = node("p");
      p.append(sourceLink(key + " review receipt", "evidence/admission/project-development/dispatch/" + record.review.path),
        node("span", " " + record.subject_sha256));
      evidence.append(p);
    }
    offer.qa.limits.forEach(text => evidence.append(node("p", text)));
    sign = selectField(ac, "final-sign", "Your decision on this isolated result", decisions);
    if (decisions.some(([value]) => value === draft.sign)) sign.value = draft.sign;
    sign.addEventListener("change", changed);
    ac.append(node("p", "This decision covers AC-12 for the build identified above. It will be exported with the combined response.", "hint"));
  } else if (filed) {
    ac.append(node("p", "The recorded decision accepts AC-12 for this internal isolated build."),
      node("p", "Registered subject SHA-256: " + filed.target_sha256, "hint"));
    if (direction) {
      const links = node("div", undefined, "shared");
      links.append(sourceLink("View the owner's original statement", direction.chat_source), sourceLink("View this round's scope registration", direction.record));
      ac.append(links);
    } else {
      ac.append(sourceLink("View the owner's response", filed.response));
    }
    showEvidence(ac, "SIGN-AC12");
  } else {
    ac.append(node("p", "The scheduler has not dispatched this acceptance item."));
  }
  function materialItem(item, category) {
    const title = item.title === item.id ? item.id : item.id + " · " + item.title;
    const panel = addPanel(item.id, category, title, category === "Shared site information" ? item.title : title);
    if (covered.has(item.id)) {
      panel.append(node("p", "This item is authorized for isolated work with synthetic data within its registered scope.", "category"));
      const outstanding = category === "Stage gate" ? "Formal review awaits the applicable artifacts and independent sign-off."
        : (item.group === "SECURITY" || item.id === "SECURITY") ? "The independent security evaluation and corresponding audit record await verification."
        : "The site records and independent readback evidence await verification.";
      if (!direction.followup) panel.append(node("p", outstanding, "hint"));
    }
    showEvidence(panel, item.id);
    panel.append(node("p", item.description, "description"));
    const shared = item.groups || (item.group ? [item.group] : []);
    if (shared.length) {
      const links = node("div", "Reuse site information", "shared");
      for (const id of shared) {
        const button = node("button", groups.get(id) || id);
        button.type = "button";
        button.addEventListener("click", () => show(id, true));
        links.append(button);
      }
      panel.append(links);
    }
    const status = selectField(panel, "status-" + item.id, offer ? "Response for this material item" : "Additional materials (optional)", statuses);
    status.dataset.itemId = item.id;
    const saved = draft.values?.[item.id];
    if (saved && statuses.some(([value]) => value === saved.status)) status.value = saved.status;
    const hint = category === "Stage gate" ? "Enter the review arrangements, supporting evidence or outstanding prerequisites. Apply the registered stage-gate process for sign-off." : "Review and correct the prefilled values. Use controlled record references for evidence and authorization.";
    panel.append(node("small", hint, "hint"));
    const inputs = [];
    let questions;
    for (const field of item.fields) {
      let parent = panel;
      if (item.id === "F2" && /^Q\d{2}$/.test(field.id)) {
        if (!questions) questions = more(panel, "Review existing responses and outstanding items for Q01–Q12");
        parent = questions;
      }
      const label = node("label", field.label, "field");
      if (field.value) label.append(node("span", "Prefilled", "prefill"));
      const input = node("textarea");
      input.id = "field-" + item.id + "-" + field.id;
      input.dataset.fieldId = field.id;
      input.maxLength = limits.text;
      label.htmlFor = input.id;
      input.value = typeof saved?.edits?.[field.id] === "string" ? saved.edits[field.id] : field.value;
      input.rows = Math.min(5, Math.max(2, Math.ceil(input.value.length / 65)));
      parent.append(label);
      if (field.hint) {
        const help = node("small", field.hint, "hint");
        help.id = input.id + "-hint";
        input.setAttribute("aria-describedby", help.id);
        parent.append(help);
      }
      parent.append(input);
      inputs.push({field, input});
      input.addEventListener("input", changed);
    }
    controls.set(item.id, {status, inputs});
    status.addEventListener("change", changed);
  }
  for (const [category, items] of [["Shared site information", model.groups], ["Remaining cases", model.cases], ["Stage gate", model.gates]]) {
    addHeading(category);
    items.forEach(item => materialItem(item, category));
  }
  addHeading("Materials received");
  const src = addPanel("sources", "Materials received", "Preparation materials and original evidence", "Received materials and their sources");
  src.append(node("p", "Registered " + model.materials.length + " preparation items. Expand an item to view its previous submission.", "description"));
  for (const item of model.materials) {
    const detail = more(src, item.id + " · " + item.title);
    detail.append(node("p", item.summary));
  }
  src.append(node("h3", "Controlled source"));
  const sourceList = node("ul", undefined, "sources-list");
  for (const {title, path} of model.sources) {
    const li = node("li"); li.append(sourceLink(title, path)); sourceList.append(li);
  }
  src.append(sourceList);
  byId("previous").addEventListener("click", () => show(order[order.indexOf(active) - 1], true));
  byId("next").addEventListener("click", () => show(order[order.indexOf(active) + 1], true));
  function warn(id, control, message) {
    show(id, true);
    byId("notice").textContent = message;
    const enclosed = control.closest("details");
    if (enclosed) enclosed.open = true;
    control.focus();
    control.setCustomValidity(message);
    control.reportValidity();
  }
  byId("final-export").addEventListener("click", () => {
    const now = new Date().toISOString();
    const items = [];
    for (const [id, {status, inputs}] of controls) {
      if (!status.value) {
        if (inputs.some(({input, field}) => input.value !== field.value)) {
          warn(id, status, id + " was changed. Select a material response for this item before exporting.");
          return;
        }
        continue;
      }
      const fields = {};
      for (const {field, input} of inputs) {
        if (credential.test(input.value)) {
          warn(id, input, "Replace credentials with controlled record references.");
          return;
        }
        if (input.value.trim()) fields[field.id] = input.value.trim();
      }
      if (status.value === "PROVIDED" && !Object.keys(fields).length) {
        warn(id, inputs[0].input, id + " Enter the material or select Outstanding, Defer or Currently unavailable.");
        return;
      }
      items.push({id, status: status.value, fields});
    }
    const forms = [];
    if (sign?.value) forms.push({schema: "eaief-ac-owner-decisions-v1", exported_at: now,
      decisions: [{node_id: offer.node_id, target_sha256: offer.target_sha256, decision: sign.value}]});
    if (items.length) forms.push({schema: "eaief-final-confirmation-materials-v1", exported_at: now,
      catalog_sha256: model.catalog_sha256, items});
    if (!forms.length) return;
    const body = {schema: "eaief-combined-development-decisions-v1", exported_at: now,
      forms: forms.map(form => JSON.stringify(form, null, 2) + "\n")};
    const blob = new Blob([JSON.stringify(body, null, 2) + "\n"], {type: "application/json;charset=utf-8"});
    if (blob.size > limits.bytes) {
      byId("notice").textContent = "The response exceeds 8 MiB. Reference long documents by their controlled locations, then export again.";
      return;
    }
    const link = node("a");
    link.download = "EAIEF-consolidated-confirmation-response-" + now.replaceAll(":", "-") + ".json";
    const url = URL.createObjectURL(blob);
    link.href = url;
    document.body.append(link); link.click(); link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    byId("notice").textContent = "Exported " + (sign?.value ? "1 owner decision and " : "") + items.length + " material responses. Return this JSON file to the conversation.";
  });
  show("SIGN-AC12", false);
  progress();
})();
