(() => {
  "use strict";
  const data = JSON.parse(document.getElementById("eaief-data").textContent);
  const items = new Map(data.groups.flatMap(group => group.items.map(item => [item.id, item])));
  const fields = new Map([...items].map(([id, item]) => [id, new Map(item.fields.map(field => [field.key, field]))]));
  const local = new Map();
  const sit = new URLSearchParams(location.search).get("materials") === "sit" ? data.sitPreparation : null;
  const prefix = (sit ? "eaief-sit-drafts-v1/" : "eaief-human-responses-v1/") + data.packetSha256 + "/";
  if (data.sitPreparation) {
    const link = document.getElementById("sit-preparation");
    link.hidden = false;
    if (sit) {
      link.href = location.pathname;
      link.textContent = "Return to the main workbench";
    }
  }
  const maxLength = 20000;
  const maxFile = 8 * 1024 * 1024;
  const schema = "eaief-human-responses-v1";
  const timezone = "Asia/Shanghai";
  let storage;
  let durable = true;

  function text(value) {
    return typeof value === "string" ? value.trim() : "";
  }
  function get(id) {
    return { ...(local.get(id) || {}) };
  }
  function checkKey(id, key, value) {
    const item = items.get(id);
    if (!item || (key !== "decision" && !fields.get(id).has(key))) throw Error("The item or field does not match the current confirmation form.");
    if (typeof value !== "string" || value.length > maxLength) throw Error("Each field accepts up to 20,000 characters.");
    if (/[\uD800-\uDFFF]/u.test(value)) throw Error("The field contains an invalid Unicode character.");
    const options = key === "decision" ? item.decisions : fields.get(id).get(key).options;
    if (options && text(value) && !options.includes(value)) throw Error(id + " has an option that does not match this form.");
  }
  function storeValue(id, key, value) {
    checkKey(id, key, value);
    const response = local.get(id) || Object.create(null);
    if (value) response[key] = value;
    else delete response[key];
    if (Object.keys(response).length) local.set(id, response);
    else local.delete(id);
  }
  function set(id, key, value) {
    storeValue(id, key, value);
    const name = prefix + id + "/" + key;
    try {
      if (value || sit?.answers[id]?.[key]) storage.setItem(name, value);
      else storage.removeItem(name);
    } catch {
      durable = false;
    }
  }
  function isValidDate(value) {
    if (!/^\d{4}-\d{2}-\d{2}$/.test(value)) return false;
    const parts = value.split("-").map(Number);
    const date = new Date(value + "T00:00:00Z");
    return parts[0] >= 1 && !Number.isNaN(date.valueOf()) && date.getUTCFullYear() === parts[0] &&
      date.getUTCMonth() + 1 === parts[1] && date.getUTCDate() === parts[2];
  }
  function fieldIssue(item, row) {
    for (const field of item.fields) {
      const value = text(row[field.key]);
      if (!value) continue;
      if (field.format === "sha256" && !/^[0-9a-f]{64}$/i.test(value)) return field.label + " requires a 64-character hexadecimal digest.";
      if (field.type === "date" && !isValidDate(value)) return "Check the value in “" + field.label + "” (date).";
      if (field.type === "datetime-local" && (!/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d$/.test(value) ||
          !isValidDate(value.slice(0, 10)))) return "Check the value in “" + field.label + "” (date and time).";
    }
    for (const [start, end] of [["window_start", "window_end"], ["valid_from", "expires_at"], ["exported_at", "valid_until"]]) {
      if (text(row[start]) && text(row[end]) && text(row[start]) >= text(row[end])) {
        return fields.get(item.id).get(end).label + " must be later than " + fields.get(item.id).get(start).label + ".";
      }
    }
    if (text(row.window_end) && text(row.expires_at) && text(row.window_end) > text(row.expires_at))
      return "The test window ends after the approval expires.";
    if (text(row.window_start) && text(row.valid_from) && text(row.window_start) < text(row.valid_from))
      return "The test window starts before the approval takes effect.";
    if (text(row.producer_id) && text(row.producer_id) === text(row.reviewer_id)) return "The implementer and the independent reviewer must have different identities.";
    if (item.subjectSha256 && text(row.subject_sha256) && text(row.subject_sha256).toLowerCase() !== item.subjectSha256)
      return "The implementation digest does not match this candidate.";
    return "";
  }
  function classify(item, row) {
    if (!Object.values(row).some(text)) return "empty";
    if (!text(row.decision) || fieldIssue(item, row)) return "draft";
    const missing = item.fields.some(f => (f.required || f.requiredFor?.includes(row.decision)) && !text(row[f.key]));
    return missing ? "draft" : "complete";
  }
  function status(id) {
    return classify(items.get(id), get(id));
  }
  function counts() {
    const tally = { total: items.size, empty: 0, complete: 0, draft: 0 };
    for (const id of items.keys()) tally[status(id)]++;
    return tally;
  }
  function storageStatus() {
    return !durable ? "unavailable" : local.size ? "saved" : "empty";
  }
  function responseDocument() {
    const answers = [];
    for (const [id, item] of items) {
      const row = get(id);
      const state = classify(item, row);
      if (state === "empty") continue;
      const error = fieldIssue(item, row);
      if (error) throw Error(id + " · " + error);
      const responseFields = Object.fromEntries(item.fields.filter(f => text(row[f.key])).map(f => [f.key, text(row[f.key])]));
      answers.push({ item_id: id, subject_sha256: item.subjectSha256 || null, decision: text(row.decision),
        fields: responseFields, completion: state });
    }
    if (!answers.length) throw Error("Enter at least one response first.");
    return { schema, packet_sha256: data.packetSha256, dag_sha256: data.dagSha256,
      exported_at: new Date().toISOString(), timezone, answers };
  }
  function exportAnswers() {
    const result = responseDocument();
    const blob = new Blob([JSON.stringify(result, null, 2) + "\n"], { type: "application/json;charset=utf-8" });
    if (blob.size > maxFile) throw Error("The response exceeds 8 MiB. Shorten long entries and reference controlled evidence files by location.");
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = "EAIEF-response-" + result.exported_at.slice(0, 19).replace(/[-:T]/g, "") + "Z.json";
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 15000);
    const complete = result.answers.filter(r => r.completion === "complete").length;
    return { answered: result.answers.length, complete, draft: result.answers.length - complete };
  }
  // JSON.parse retains the last duplicate member. Reject ambiguity before merging a returned document.
  function parseUnique(source) {
    const obj = JSON.parse(source);
    const tokens = source.match(/"(?:\\.|[^"\\])*"|[{}\[\]:,]/g) || [];
    const stack = [];
    for (let i = 0; i < tokens.length; i++) {
      const token = tokens[i];
      if (token === "{") stack.push(new Set());
      else if (token === "[") stack.push(null);
      else if (token === "}" || token === "]") stack.pop();
      else if (token.startsWith('"') && tokens[i + 1] === ":") {
        const key = JSON.parse(token);
        const scope = stack[stack.length - 1];
        if (scope.has(key)) throw Error("The response contains duplicate fields. Resolve the duplicates before importing it.");
        scope.add(key);
      }
    }
    return obj;
  }
  function isRecord(value) {
    return value !== null && typeof value === "object" && !Array.isArray(value);
  }
  function hasKeys(value, expected) {
    return isRecord(value) && Object.keys(value).length === expected.length && expected.every(k => Object.hasOwn(value, k));
  }
  async function importAnswers(file) {
    if (!file || file.size > maxFile) throw Error("Select an EAIEF response JSON file no larger than 8 MiB.");
    let result;
    try {
      result = parseUnique((await file.text()).replace(/^\uFEFF/, ""));
    } catch (error) {
      throw Error(error instanceof SyntaxError ? "Invalid JSON. Select a response exported from this page." : error.message);
    }
    if (!hasKeys(result, ["schema","packet_sha256","dag_sha256","exported_at","timezone","answers"]) ||
        result.schema !== schema || result.packet_sha256 !== data.packetSha256 || result.dag_sha256 !== data.dagSha256)
      throw Error("The response does not match the current confirmation package or task graph version.");
    if (result.timezone !== timezone || typeof result.exported_at !== "string" ||
        !/^\d{4}-\d{2}-\d{2}T(?:[01]\d|2[0-3]):[0-5]\d:[0-5]\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)$/.test(result.exported_at) ||
        !isValidDate(result.exported_at.slice(0,10)) || !Array.isArray(result.answers) ||
        !result.answers.length || result.answers.length > items.size) throw Error("The response metadata or item count is invalid.");
    const visited = new Set();
    const changes = [];
    for (const answer of result.answers) {
      if (!hasKeys(answer, ["item_id","subject_sha256","decision","fields","completion"])) throw Error("The response entry has an invalid format.");
      const id = answer.item_id;
      const item = items.get(id);
      if (!item || visited.has(id) || answer.subject_sha256 !== (item.subjectSha256 || null))
        throw Error("The file contains a duplicate item, an unknown item or an artifact digest mismatch.");
      visited.add(id);
      if (!isRecord(answer.fields) || Object.keys(answer.fields).some(k => !fields.get(id).has(k))) throw Error(id + " contains an unknown field.");
      const incoming = { ...answer.fields, decision: answer.decision };
      for (const [key, value] of Object.entries(incoming)) checkKey(id, key, value);
      const issue = fieldIssue(item, incoming);
      if (issue || !["draft","complete"].includes(answer.completion) || classify(item, incoming) !== answer.completion)
        throw Error(id + " has an invalid completion status or field value." + issue);
      const existing = get(id);
      const merged = { ...existing };
      for (const [key, value] of Object.entries(incoming)) {
        if (!text(value)) continue;
        if (text(existing[key]) && text(existing[key]) !== text(value)) {
          const label = key === "decision" ? "Response" : fields.get(id).get(key).label;
          throw Error(id + " field “" + label + "” differs from the current draft. Export a backup, review and clear the conflicting field, then retry.");
        }
        merged[key] = value;
        changes.push([id, key, value]);
      }
      const mergedIssue = fieldIssue(item, merged);
      if (mergedIssue) throw Error(id + " · " + mergedIssue);
    }
    for (const change of changes) set(...change);
    return { imported: visited.size };
  }

  for (const [id, values] of Object.entries(sit?.answers || {})) {
    for (const [field, value] of Object.entries(values)) storeValue(id, field, value);
  }
  try {
    storage = window.localStorage;
    const probe = prefix + "available";
    storage.setItem(probe, "1");
    storage.removeItem(probe);
    for (let i = 0; i < storage.length; i++) {
      const key = storage.key(i);
      if (key?.startsWith(prefix)) {
        const [id, field] = key.slice(prefix.length).split("/");
        storeValue(id, field, storage.getItem(key));
      }
    }
  } catch {
    durable = false;
  }
  window.addEventListener("storage", event => {
    if (!event.key?.startsWith(prefix) || event.key === prefix + "available") return;
    const [id, key] = event.key.slice(prefix.length).split("/");
    try {
      storeValue(id, key, event.newValue || "");
      window.dispatchEvent(new CustomEvent("eaief-draft-updated", { detail: { id, key } }));
    } catch {
      durable = false;
    }
  });
  window.EAIEF = { data, sit, get, set, status, counts, exportAnswers, importAnswers, storageStatus };
})();
