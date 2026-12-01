(() => {
  "use strict";
  const {ownerCandidates: candidates, ownerRegistered: registered, packetSha256, dagSha256, incremental} = window.EAIEF.data;
  const byId = id => document.getElementById(id);
  const labels = {APPROVE: "Approve", RETURN: "Return for correction", DEFER: "Defer"};
  const choices = new Map();
  function element(tag, text, className) {
    const e = document.createElement(tag);
    if (text) e.textContent = text;
    if (className) e.className = className;
    return e;
  }
  function switchView(name) {
    for (const [view, action] of [["scope", "scope-export"], ["owner", "owner-export"], ["legacy", "legacy-actions"], ["f4", "f4-export"]]) {
      byId(view + "-view").hidden = name !== view;
      byId(action).hidden = name !== view;
      byId("show-" + view).setAttribute("aria-pressed", String(name === view));
    }
    byId("workbench-skip").href = name === "legacy" ? "#review-title" : "#" + name + "-title";
  }
  for (const name of ["scope", "owner", "legacy", "f4"]) {
    byId("show-" + name).addEventListener("click", () => switchView(name));
  }
  const approved = Object.values(registered).filter(value => value === "APPROVE").length;
  byId("owner-registered").textContent = "Registered development approvals: " + approved + " of " + candidates.length + " candidates. Registered decisions require no further entry.";
  const batches = new Map();
  for (const candidate of candidates) {
    const {node_id: node, batch} = candidate;
    if (!batches.has(batch)) {
      const section = element("section", "", "owner-batch");
      section.append(element("h2", batch + " batch"));
      byId("owner-candidates").append(section);
      batches.set(batch, section);
    }
    const card = element("article", "", "owner-card");
    const text = element("div");
    const heading = element("div", "", "owner-heading");
    heading.append(element("span", node, "item-id"), element("h3", candidate.title));
    const state = registered[node];
    heading.append(element("span", state ? "Registered · " + labels[state] : "Decision pending", "owner-registered-tag"));
    text.append(heading, element("p", candidate.operation, "owner-operation"));
    const details = element("details");
    details.append(element("summary", "View digest and scope"), element("p", "Subscope: " + candidate.scope_id),
      element("p", "Candidate SHA-256: " + candidate.subject_sha256, "owner-sha"), element("p", "Outside scope: " + candidate.exclusions));
    text.append(details);
    const field = element("div", "", "owner-field");
    const label = element("label", "Current decision");
    const select = element("select");
    select.id = "owner-decision-" + node;
    label.htmlFor = select.id;
    select.setAttribute("aria-label", node + " current decision");
    select.add(new Option("Skip this round", ""));
    for (const [key, value] of Object.entries(labels)) select.add(new Option(value, key));
    select.addEventListener("change", () => {
      if (Object.hasOwn(labels, select.value)) choices.set(node, select.value);
      else choices.delete(node);
      byId("owner-count").textContent = "Selected this round: " + choices.size + " items";
      byId("owner-export").disabled = !choices.size;
      byId("owner-feedback").hidden = true;
    });
    field.append(label, select);
    card.append(text, field);
    batches.get(batch).append(card);
  }
  byId("owner-export").addEventListener("click", () => {
    if (!choices.size) return;
    const decisions = candidates.filter(c => choices.has(c.node_id)).map(c => ({
      node_id:c.node_id, scope_id:c.scope_id, batch:c.batch, subject_sha256:c.subject_sha256,
      operation:c.operation, decision:choices.get(c.node_id)
    }));
    const now = new Date().toISOString();
    const payload = {schema:"eaief-owner-development-decisions-v1", packet_sha256:packetSha256,
      dag_sha256:dagSha256, exported_at:now, decisions};
    downloadResponse(payload, "EAIEF-project-owner-development-decisions", "owner-feedback");
  });
  function downloadResponse(payload, name, feedbackId) {
    const url = URL.createObjectURL(new Blob([JSON.stringify(payload, null, 2) + "\n"], {type:"application/json;charset=utf-8"}));
    const download = document.createElement("a");
    download.href = url;
    download.download = name + "-" + payload.exported_at.replaceAll(":", "-") + ".json";
    document.body.append(download);
    download.click();
    download.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
    const feedback = byId(feedbackId);
    feedback.textContent = "Exported " + payload.decisions.length + " decisions. Return the JSON file to this conversation.";
    feedback.hidden = false;
  }

  const filed = window.EAIEF.data.registeredScopes;
  if (filed?.length) {
    const archive = element("details", "", "owner-batch");
    archive.id = "registered-incremental";
    archive.append(element("summary", "Registered: " + filed.length + " approvals of additional scopes"));
    for (const item of filed) {
      const row = element("article", "", "owner-card");
      const details = element("details");
      details.append(element("summary", "View tested scope and receipts"), element("p", item.tested),
        element("p", item.limitations), element("p", "Candidate SHA-256: " + item.subject, "owner-sha"),
        element("p", "Approval receipt SHA-256: " + item.receipt, "owner-sha"));
      const body = element("div");
      body.append(element("span", item.node, "item-id"), element("h3", item.operation), details);
      row.append(body, element("span", "Registered · Approved", "owner-registered-tag"));
      archive.append(row);
    }
    byId("owner-candidates").before(archive);
  }
  if (!incremental || !incremental.items.length) return;
  const selectedScopes = new Map();
  const scopeLabels = {...labels, REJECT: "Decline adoption"};
  const draftKey = "eaief-scope-draft-" + incremental.candidate_packet.sha256 + "-" +
    (incremental.evidence_supplement?.sha256 || "");
  let draft = {};
  try {
    const saved = JSON.parse(localStorage.getItem(draftKey));
    if (saved && typeof saved === "object" && !Array.isArray(saved)) draft = saved;
  } catch { /* The form remains usable when storage is unavailable. */ }
  function updateScopeDraft(persist) {
    byId("scope-count").textContent = "Selected this round: " + selectedScopes.size + " items";
    byId("scope-export").disabled = !selectedScopes.size;
    byId("scope-feedback").hidden = true;
    if (persist) {
      try { localStorage.setItem(draftKey, JSON.stringify(Object.fromEntries(selectedScopes))); }
      catch {
        byId("scope-feedback").textContent = "This browser cannot save the draft. Export the selected decisions before closing it.";
        byId("scope-feedback").hidden = false;
      }
    }
  }
  byId("show-scope").hidden = false;
  byId("scope-total").textContent = "There are " + incremental.items.length + " items with completed experiments and independent reviews awaiting a decision from the project owner.";
  const target = incremental.binding;
  byId("scope-binding").textContent = [target.case_id, target.target_id, target.target_version].join(" · ");
  if (incremental.evidence_supplement) {
    const ref = incremental.evidence_supplement;
    byId("scope-binding").after(element("p", "Original supplemental package index: " + ref.path + " · SHA-256 " + ref.sha256, "owner-sha"));
  }
  const scopeGroups = new Map();
  function display(value) {
    return typeof value === "string" ? value : JSON.stringify(value, null, 2);
  }
  for (const candidate of incremental.items) {
    const node = candidate.node_id;
    const batch = candidate.scope_id.split("-")[1];
    if (!scopeGroups.has(batch)) {
      const group = element("section", "", "owner-batch");
      group.append(element("h2", batch + " work package"));
      byId("scope-candidates").append(group);
      scopeGroups.set(batch, group);
    }
    const card = element("article", "", "owner-card");
    const body = element("div");
    body.append(element("span", node, "item-id"), element("h3", candidate.operation, "owner-operation"),
      element("p", "Test conditions: " + display(candidate.tested)),
      element("p", "Outstanding items: " + display(candidate.limitations)));
    const detail = element("details");
    detail.append(element("summary", "View the candidate, review and two upstream receipts"),
      element("p", candidate.subject_path + " · SHA-256 " + candidate.subject_sha256, "owner-sha"),
      element("p", candidate.review_path + " · SHA-256 " + candidate.review_sha256, "owner-sha"),
      element("p", "Experiment receipt: " + candidate.x_receipt, "owner-sha"),
      element("p", "Review receipt: " + candidate.r_receipt, "owner-sha"));
    const note = window.EAIEF.data.incrementalNotes[node];
    if (note) {
      body.append(element("p", note.observations), element("p", note.limits));
      detail.append(element("p", "Observation coverage record: " + note.source + " · SHA-256 " + note.sha256, "owner-sha"));
    }
    body.append(detail);
    const field = element("div", "", "owner-field");
    const label = element("label", "Current decision");
    const select = element("select");
    select.id = "scope-decision-" + node;
    label.htmlFor = select.id;
    select.setAttribute("aria-label", node + " scope decision for this round");
    select.add(new Option("Skip this round", ""));
    for (const [key, value] of Object.entries(scopeLabels)) select.add(new Option(value, key));
    if (Object.hasOwn(scopeLabels, draft[node])) {
      select.value = draft[node];
      selectedScopes.set(node, select.value);
    }
    select.addEventListener("change", () => {
      if (Object.hasOwn(scopeLabels, select.value)) selectedScopes.set(node, select.value);
      else selectedScopes.delete(node);
      updateScopeDraft(true);
    });
    field.append(label, select);
    card.append(body, field);
    scopeGroups.get(batch).append(card);
  }
  const actions = element("div", "", "file-actions");
  for (const [label, decision] of [["Set unselected scopes to Approve", "APPROVE"], ["Clear current selections", ""]]) {
    const button = element("button", label, "button button-alt");
    button.type = "button";
    button.addEventListener("click", () => {
      for (const {node_id} of incremental.items) {
        if (decision && selectedScopes.has(node_id)) continue;
        byId("scope-decision-" + node_id).value = decision;
        if (decision) selectedScopes.set(node_id, decision);
        else selectedScopes.delete(node_id);
      }
      updateScopeDraft(true);
    });
    actions.append(button);
  }
  byId("scope-candidates").before(actions);
  updateScopeDraft(false);
  byId("scope-export").addEventListener("click", () => {
    if (!selectedScopes.size) return;
    const {items, ...bound} = incremental;
    const decisions = items.filter(c => selectedScopes.has(c.node_id)).map(c => ({...c, decision:selectedScopes.get(c.node_id)}));
    downloadResponse({...bound, schema:"eaief-owner-incremental-decisions-v1", exported_at:new Date().toISOString(), decisions},
      "EAIEF-additional-scope-development-decisions", "scope-feedback");
  });
  switchView("scope");
})();
