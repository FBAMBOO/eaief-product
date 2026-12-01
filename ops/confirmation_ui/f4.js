(() => {
  "use strict";
  const catalog = window.EAIEF.data.f4Preparation;
  if (!catalog) return;
  const el = id => document.getElementById(id);
  const make = (tag, text, cls) => {
    const element = document.createElement(tag);
    if (text) element.textContent = text;
    if (cls) element.className = cls;
    return element;
  };
  const rows = catalog.items;
  const replacement = row => row.permit_offer?.target.integration_build && row.registered_permit &&
    row.registered_permit.target_sha256 !== row.permit_offer.target_sha256;
  const awaitingDecision = row => row.permit_offer?.eligible && (!row.registered_permit || replacement(row));
  const sit = window.EAIEF.sit;
  const materials = new Map(Object.entries(sit?.tests || {}));
  const decisions = new Map();
  const classes = new Set(rows.map(row => row.category));
  const statuses = {AWAIT_AUTHORITY:"Materials can be prepared", BLOCKED:"Waiting for prerequisites", ACCEPTED:"Registered", OUT_OF_SCOPE:"Outside this scope"};
  const options = {
    status:{PARTIAL:"Partial materials on file", REFERENCES_AVAILABLE:"Supporting evidence available for review", PENDING:"Materials required"},
    target_mode:{ISOLATED:"Named isolated test candidate", ENTERPRISE:"Uses actual enterprise data, accounts or hosts"}
  };
  const fields = [
    ["status","Material status"],["target_mode","Test subject"],["environment","Named environment or isolated deployment"],
    ["tenant","Tenant identifier"],["site","Site or host identifier"],["source","Dataset, test sample or source index"],
    ["account_ref","Test principal or account identifier (reference only)"],["adapter","Adapter and interface"],["version","Candidate version or build number"],
    ["subject_sha256","Candidate artifact SHA-256 (64 lowercase hexadecimal characters)"],["oracle_ref","Reference to frozen expectations, an independent answer key or a verification protocol"],
    ["operation","Specific operations and limits covered by this permit"],["authority_role","Responsible person and authorizing role"],
    ["authority_ref","Controlled reference to the grant or authorization record"],["window_start","Window start (Shanghai time)"],
    ["window_end","Window end (Shanghai time)"],["evidence_ref","Controlled reference to original records or evidence awaiting review"],
    ["needed","Outstanding materials, responsible parties or prerequisites"]
  ];
  const dateKeys = new Set(["window_start","window_end"]);
  let selected = rows.find(awaitingDecision)?.node_id || rows.find(row => row.status === "AWAIT_AUTHORITY")?.node_id || rows[0]?.node_id;
  if (sit) selected = materials.keys().next().value;
  const ready = rows.filter(awaitingDecision);
  const retests = ready.filter(replacement);
  if (!sit && retests.length) el("f4-eligible").checked = true;
  el("show-f4").hidden = false;
  el("f4-total").textContent = "The frozen graph defines " + rows.length + " permit subjects. Registered: " + rows.filter(r=>r.registered_permit).length + ". Versions eligible for a decision: " + ready.length + ", including new builds submitted after remediation: " + retests.length + ".";
  for (const name of classes) el("f4-category").add(new Option(name, name));

  const repairs = window.EAIEF.data.f4Repairs;
  const repairItems = sit ? [] : (repairs?.items || []).filter(item=>item.pending);
  const received = window.EAIEF.data.materialReturns;
  if(!sit && received && Object.keys(received.tests).length) {
    el("f4-total").append(document.createTextNode(" Received: "+Object.keys(received.tests).length+" sets of test materials and "+
      Object.keys(received.human).length+" sets of site and gate materials."));
  }
  const choices = new Map();
  if(repairItems.length) {
    el("f4-repairs").hidden = false;
    for(const item of repairItems) {
      const box=make("article"), choose=make("select"), label=make("label",item.node_id+" decision");
      choose.id="repair-"+item.node_id;
      label.htmlFor=choose.id;
      for(const [value,caption] of [["","Select an option"],["APPROVE","Approve the operations listed above"],["DEFER","Defer"],["RETURN","Return for correction"]])
        choose.add(new Option(caption,value));
      choose.addEventListener("input",()=>{
        if(choose.value) choices.set(item.node_id,choose.value);
        else choices.delete(item.node_id);
        el("f4-repair-export").disabled=choices.size===0;
      });
      const details=make("details");
      details.append(make("summary","Candidate artifact, independent opinion and version"),make("p",item.target_sha256,"owner-sha"));
      for(const f of item.files)details.append(make("p",f.path+" "+f.sha256,"owner-sha"));
      box.className="owner-card";
      const body=make("div"), field=make("div","","owner-field");
      body.append(make("h3",item.node_id+" · "+item.title),make("p",item.finding),make("p",item.operation),make("p",item.limits),details);
      field.append(label,choose);
      box.append(body,field);
      el("f4-repair-items").append(box);
    }
    el("f4-repair-export").addEventListener("click",()=>{
      const now=new Date().toISOString();
      const decisions=repairItems.filter(i=>choices.has(i.node_id)).map(i=>({node_id:i.node_id,target_sha256:i.target_sha256,decision:choices.get(i.node_id)}));
      if(!decisions.length)return;
      const doc={schema:"eaief-isolated-remediation-decisions-v1",packet_sha256:repairs.packet_sha256,dag_sha256:repairs.dag_sha256,exported_at:now,decisions};
      if(window.EAIEF.collectDecision) {window.EAIEF.collectDecision(doc);return;}
      const a=make("a");
      a.href=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)+"\n"],{type:"application/json;charset=utf-8"}));
      a.download="EAIEF-isolated-remediation-decisions-"+now.replaceAll(":","-")+".json";
      document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(a.href),2000);
      el("f4-repair-result").textContent="Exported "+decisions.length+" remediation decisions. Return the file to this conversation.";
    });
  }

  function sites(id = null) {
    el("show-legacy").click();
    document.dispatchEvent(new CustomEvent("eaief:site-materials", {detail:id}));
  }
  el("f4-sites").addEventListener("click", () => sites());

  function errorFor(material) {
    if (material.subject_sha256 && !/^[a-f0-9]{64}$/.test(material.subject_sha256)) return "The candidate digest must contain 64 lowercase hexadecimal characters.";
    if (material.window_start && material.window_end && material.window_end <= material.window_start) return "The end time must be later than the start time.";
    if (Object.values(material).some(value => /-----BEGIN [A-Z ]*PRIVATE KEY-----|(?:password|access_token|client_secret|sharedaccesssignature)\s*=\s*\S|\bBearer\s+[^\s]{12,}/i.test(value))) return "Remove passwords, tokens, keys and connection strings. Enter controlled record references only.";
    return "";
  }
  function update() {
    el("f4-count").textContent = "Completed this round: " + materials.size + " items";
    el("f4-export").disabled = !materials.size;
  }
  function updateDecisionCount() {
    const total=Array.from(decisions.values()).filter(v=>v.decision).length;
    el("f4-decisions-export").disabled=!total;
    el("f4-decisions-export").textContent="Export test permit decisions ("+total+")";
  }
  function validWindow(state) {
    const start=Date.parse(state.start+"+08:00"),end=Date.parse(state.end+"+08:00");
    return Number.isFinite(start) && Number.isFinite(end) && end>start && end>Date.now();
  }
  function heading(row) {
    return row.card_id + " · " + row.title + (decisions.get(row.node_id)?.decision ? " · Decision selected" : materials.has(row.node_id) ? " · Completed" : "");
  }
  function permit(box,row) {
    const offer=row.permit_offer;
    if(!offer) return;
    if(row.registered_permit) {
      const grant=row.registered_permit;
      const date=value=>new Intl.DateTimeFormat("en-US",{timeZone:"Asia/Shanghai",dateStyle:"medium",timeStyle:"short"}).format(new Date(value));
      box.append(make("h3",replacement(row)?"Previous version's permit and test results":"Registered isolated test permit"), make("p","Beijing time: "+date(grant.window_start)+" to "+date(grant.window_end)),
        make("p","Approved subject: "+grant.target_sha256,"owner-sha"),make("p","Receipt digest: "+grant.receipt,"owner-sha"));
      const tested=row.test_state;
      if(tested) {
        const names={READY:"Ready for dispatch",ACCEPTED:"Isolated technical verification passed",REWORK:"Remediation required",INCONCLUSIVE:"Inconclusive",BLOCKED:"Waiting for prerequisite tasks"};
        box.append(make("p","Task "+row.card_id+" "+(names[tested.status] || tested.status)));
        if(tested.waiting_on.length)box.append(make("p",tested.waiting_on.join(",")));
        if(["REWORK","INCONCLUSIVE"].includes(tested.status))box.append(make("p",tested.reason));
      }
      if(!replacement(row)) return;
    }
    const integrated=offer.target.integration_build;
    if(integrated) {
      box.append(make("h3","Candidate for retesting after remediation"),make("p","Build manifest: "+integrated.manifest.sha256,"owner-sha"),
        make("p","Artifact: "+integrated.bundle.sha256,"owner-sha"),make("p","Independent review: "+integrated.review.sha256,"owner-sha"));
      if(integrated.retest_protocol) box.append(make("p","Retest protocol: "+integrated.retest_protocol.protocol.sha256,"owner-sha"));
      if(row.card_id==="W12-T08") box.append(make("p","Compare budgets, capacity and counterevidence across U01–U05. For each step of the same task, record whether the M04 sufficiency report, M05 context version and model input were actually produced."));
      if(row.card_id==="W12-T09") box.append(make("p","Verify the adopted execution contract, source transaction and independent readback after recovery. Record each step and all four negative branches of the frozen scenario."));
      if(row.retest_limits?.length) {
        const limits=make("details");
        limits.append(make("summary","View the observation boundary in the original protocol"));
        for(const text of row.retest_limits) limits.append(make("p",text));
        box.append(limits);
      }
    }
    const binding=offer.target.manifest;
    box.append(make("h3",offer.eligible?"Decide whether to permit isolated testing for this version":"Materials bound to this isolated test"),
      make("p","Data: "+offer.source),make("p","Frozen expectations: "+[].concat(offer.oracle_summary).join(" · ")),
      make("p","Environment: "+binding.environment+" / "+binding.site),make("p","Execution principal: "+binding.account));
    const evidence=make("details");
    evidence.append(make("summary","View the test version, observer and permitted operations"),make("p","Observer: "+binding.independent_observer),
      make("p",binding.limits),make("p","Candidate digest: "+offer.target_sha256,"owner-sha"),
      make("p","Expected-result digest: "+binding.oracle_sha256,"owner-sha"));
    for(const [node,sha] of Object.entries(offer.target.product_subjects))
      evidence.append(make("p",node+" "+sha,"owner-sha"));
    box.append(evidence);
    if(!offer.eligible) {
      if(offer.conditions.length) box.append(make("p",offer.conditions.join(";")));
      return;
    }
    const state=decisions.get(row.node_id)||{};
    const form=make("div","","fields");
    const choice=make("select");
    for(const [val,label] of [["","No selection this round"],["APPROVE","Approve the scoped test"],["DEFER","Defer"],["RETURN","Return for correction"]])
      choice.add(new Option(label,val));
    const start=make("input"),end=make("input");
    start.type=end.type="datetime-local";
    for(const [control,k,label] of [[choice,"decision","Decision for this item"],[start,"start","Permit start (Shanghai time)"],[end,"end","Permit expiry (Shanghai time)"]]) {
      const field=make("div","","field"),name=make("label",label);
      control.id="f4-permit-"+k;
      name.htmlFor=control.id;
      control.value=state[k]||"";
      field.append(name,control);
      form.append(field);
      control.addEventListener("input",()=>{
        decisions.set(row.node_id,{decision:choice.value,start:start.value,end:end.value});
        updateDecisionCount();
        const displayed=el("f4-list").querySelector('[aria-current="true"] strong');
        if(displayed) displayed.textContent=heading(row);
      });
    }
    box.append(form,make("p","Approval requires a validity period. You can export decisions in batches and return them to this conversation."));
    if(el("f4-eligible").checked) {
      const visible=new Set(Array.from(el("f4-list").querySelectorAll("[data-node]"),btn=>btn.dataset.node));
      const pending=rows.filter(r=>visible.has(r.node_id) && r.node_id!==row.node_id &&
        awaitingDecision(r) && !decisions.get(r.node_id)?.decision);
      if(pending.length) {
        const batch=make("details"),button=make("button","Apply this decision and validity period to these "+pending.length+" items","button");
        button.type="button";
        button.id="f4-apply-filtered";
        batch.id="f4-batch";
        batch.append(make("summary","Apply to the other "+pending.length+" pending subjects in this filter"),
          make("p",pending.map(r=>r.card_id+" "+r.title).join(",")),button);
        button.addEventListener("click",()=>{
          const source=decisions.get(row.node_id);
          if(!source?.decision || (source.decision==="APPROVE" && !validWindow(source))) {
            el("f4-feedback").textContent="Select a decision first. For approval, enter a valid start and end time.";
            return;
          }
          for(const r of pending)decisions.set(r.node_id,{...source});
          updateDecisionCount();list();
          el("f4-feedback").textContent="Completed: "+pending.length+" listed subjects. Review each item before export.";
        });
        box.append(batch);
      }
    }
  }
  function targetNote(card) {
    if (card === "W12-A10" && window.EAIEF.data.sitPreparation?.tests?.["S-SCOPE-W12-A10"]) return "The SIT submission contains the report, code version, CI reference, comparison target and coordination window. Bind the deployed report, parameters and independent readback to this test subject.";
    if (card === "W12-T04") return "Provide the isolated test matrix, version and independent read-only account reference. For an enterprise holdout, record the authorized data scope, independent custody of the answer key and authority to unseal it.";
    if (card === "W12-T11") return "Provide item-level verification of the local product. Full product review also requires P14 deployment evidence and the corresponding named site permit.";
    if (card === "W12-F22") return "Describe tools, model budgets and data permissions separately for the isolated simulation, measured benchmark and enterprise holdout.";
    if (card === "W12-F20") return "The isolated product can run these six scenario types. Supply execution records for every stage. Design examples serve only as inputs.";
    if (card.startsWith("W12-B")) return "Run this benchmark partition with the approved model, capabilities and budget. Identify the candidate, account reference and frozen expectations. Verify the applicable qualification when using an enterprise host or account.";
    if (/^W12-T(?:0[5-9]|10)$/.test(card)) return "This scenario specifies synthetic inputs and an independent answer key. Prepare an isolated test permit for its candidate. Qualify enterprise resources separately if they are introduced.";
    return "Provide the named isolated candidate, version and frozen expectations. Identify the site permit for any claim that depends on enterprise resources.";
  }
  function detail(row) {
    const box = el("f4-detail");
    box.replaceChildren();
    if (!row) {
      box.append(make("p", "Adjust the search filters to find a test subject."));
      return;
    }
    box.append(make("span", row.node_id, "item-id"), make("h2", row.title), make("p", row.operation, "detail-summary"),
      make("p", "Required roles: " + row.required_role), make("p", "Independent check: " + row.independent_role));
    const bounds = make("details");
    bounds.append(make("summary", "View the frozen basis, test expectations and permission conditions"), make("p", "Task card: " + row.reference),
      make("p", "Independent observation: " + row.independent_check), make("p", "Evidence requirements: " + row.evidence_required),
      make("p", "Frozen inputs: " + row.inputs.join(",")), make("p", "Permit conditions: " + row.predicates.join(" · ")),
      make("p", "Prerequisite nodes: " + row.dependencies.join(",")), make("p", "Definition SHA-256: " + row.definition_sha256, "owner-sha"));
    box.append(bounds);
    if (!sit) permit(box,row);
    const prior=received?.tests?.[row.node_id];
    if(prior) {
      const known=make("details");
      known.append(make("summary","View registered materials and items awaiting verification"));
      if(prior.verified_local) known.append(make("p",prior.verified_local));
      for(const [key,label] of fields) if(prior.material[key]) known.append(make("p",label+" "+prior.material[key]));
      known.append(make("p","Awaiting verification: "+prior.needed));
      box.append(known);
    }
    if (row.enterprise_dependencies.length) {
      box.append(make("p", "This subject requires a named enterprise qualification. Add the supporting materials to the relevant site window."));
      for (const key of row.enterprise_dependencies) {
        const link = make("button", "Open " + key, "site-link");
        link.type = "button";
        link.addEventListener("click", () => sites(key));
        box.append(link, document.createTextNode(" "));
      }
    } else {
      box.append(make("p", targetNote(row.card_id)));
    }
    if (!sit?.tests[row.node_id] && row.status !== "AWAIT_AUTHORITY" && !["REWORK","INCONCLUSIVE"].includes(row.test_state?.status)) {
      box.append(make("p", (statuses[row.status] || row.status) + (row.waiting_on.length ? " " + row.waiting_on.join(",") : "")));
      return;
    }
    box.append(make("h3", "Preparation materials"), make("p", "Enter the information available or list outstanding materials. Entries stay on this page. Export them before closing it."));
    const form = make("div", "", "fields");
    const current = materials.get(row.node_id) || {};
    for (const [key, labelText] of fields) {
      const wrapper = make("div", "", "field");
      const label = make("label", labelText);
      const input = make(options[key] ? "select" : key === "needed" || key === "operation" ? "textarea" : "input");
      label.htmlFor = input.id = "f4-" + key;
      if (options[key]) {
        input.add(new Option("No entries yet", ""));
        for (const [code, title] of Object.entries(options[key])) input.add(new Option(title, code));
      } else {
        if (dateKeys.has(key)) input.type = "datetime-local";
        input.maxLength = 20000;
        input.autocomplete = "off";
      }
      input.value = current[key] || "";
      const change = () => {
        const data = {...(materials.get(row.node_id) || {})};
        const value = input.value.trim();
        if (value) data[key] = value;
        else delete data[key];
        if (Object.keys(data).length) materials.set(row.node_id, data);
        else materials.delete(row.node_id);
        update();
        const button = el("f4-list").querySelector('[aria-current="true"] strong');
        if (button) button.textContent = heading(row);
        el("f4-feedback").textContent = errorFor(data);
      };
      input.addEventListener(options[key] ? "change" : "input", change);
      wrapper.append(label, input);
      form.append(wrapper);
    }
    box.append(form);
  }
  function list() {
    const needle = el("f4-search").value.trim().toLocaleLowerCase();
    const category = el("f4-category").value;
    const matches = rows.filter(row => (!sit || sit.tests[row.node_id]) && (!el("f4-eligible").checked || awaitingDecision(row)) && (!category || row.category === category) && (!needle ||
      [row.node_id,row.title,row.operation,row.required_role,row.independent_role,row.independent_check,
        ...row.dependencies,...row.inputs].join(" ").toLocaleLowerCase().includes(needle)));
    if (!matches.some(row => row.node_id === selected)) selected = matches[0]?.node_id;
    const body = el("f4-list");
    body.replaceChildren();
    for (const row of matches) {
      const button = make("button", "", "item-button");
      button.type = "button";
      button.dataset.node = row.node_id;
      button.setAttribute("aria-current", String(row.node_id === selected));
      button.append(make("span", replacement(row) ? "New build awaiting a permit" : statuses[row.status] || row.status, "item-id"), make("strong", heading(row)));
      button.addEventListener("click", () => { selected = row.node_id; list(); });
      body.append(button);
    }
    el("f4-results").textContent = "Showing " + matches.length + " / " + rows.length + " subjects";
    detail(matches.find(row => row.node_id === selected));
  }
  el("f4-category").addEventListener("change", list);
  el("f4-eligible").addEventListener("change",list);
  el("f4-decisions-export").addEventListener("click",()=>{
    const entries=[];
    for(const row of rows) {
      const state=decisions.get(row.node_id);
      if(!state?.decision) continue;
      const positive=state.decision==="APPROVE";
      const date=value=>value?new Date(value+"+08:00"):null;
      const a=date(state.start),b=date(state.end);
      if(positive && (!a || !b || !Number.isFinite(+a) || !Number.isFinite(+b) || +a>=+b || +b<=Date.now())) {
        el("f4-category").value=""; el("f4-search").value=""; selected=row.node_id; list();
        el("f4-feedback").textContent=row.node_id+" Enter a valid start and end time for the approved test. The end must be later than both the current time and the start time.";
        el("f4-permit-end")?.focus(); return;
      }
      entries.push({node_id:row.node_id,scope_id:row.scope_id,definition_sha256:row.definition_sha256,
        target_sha256:row.permit_offer.target_sha256,target:row.permit_offer.target,decision:state.decision,
        window_start:positive?a.toISOString():null,window_end:positive?b.toISOString():null});
    }
    if(!entries.length) return;
    const now=new Date().toISOString();
    const doc={schema:"eaief-f4-isolated-permit-decisions-v1",packet_sha256:catalog.packet_sha256,
      dag_sha256:catalog.dag_sha256,exported_at:now,decisions:entries};
    if(window.EAIEF.collectDecision) {window.EAIEF.collectDecision(doc);return;}
    const a=make("a");
    a.href=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)+"\n"],{type:"application/json;charset=utf-8"}));
    a.download="EAIEF-F4-isolated-test-decisions-"+now.replaceAll(":","-")+".json";
    document.body.append(a); a.click(); a.remove(); setTimeout(()=>URL.revokeObjectURL(a.href),2000);
    el("f4-feedback").textContent="Exported "+entries.length+" test decisions. Return the file to this conversation for verification and registration.";
  });
  el("f4-search").addEventListener("input", list);
  el("f4-export").addEventListener("click", () => {
    if (!materials.size) return;
    const entries = [];
    for (const row of rows) {
      const material = materials.get(row.node_id);
      if (!material) continue;
      const problem = errorFor(material);
      if (problem) {
        el("f4-search").value = "";
        el("f4-category").value = "";
        selected = row.node_id;
        list();
        el("f4-feedback").textContent = row.node_id + " " + problem;
        el("f4-feedback").scrollIntoView({block:"center"});
        return;
      }
      entries.push({node_id:row.node_id,scope_id:row.scope_id,definition_sha256:row.definition_sha256,material});
    }
    const now = new Date().toISOString();
    const doc = {schema:"eaief-test-permit-preparation-v1",dag_sha256:catalog.dag_sha256,packet_sha256:catalog.packet_sha256,
      exported_at:now,effectiveness:"MATERIALS_ONLY",entries};
    const url = URL.createObjectURL(new Blob([JSON.stringify(doc,null,2) + "\n"],{type:"application/json;charset=utf-8"}));
    const a = make("a");
    a.href = url;
    a.download = "EAIEF-F4-test-admission-materials-" + now.replaceAll(":", "-") + ".json";
    document.body.append(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(url),2000);
    el("f4-feedback").textContent = "Exported " + entries.length + " subjects. Return the preparation materials to this conversation.";
  });
  if (sit) {
    el("f4-title").textContent = "SIT preparation materials entered";
    el("f4-total").textContent = "The following test subjects use these site materials. Open “Formal materials and previous responses” to view the site application and gate drafts.";
    el("f4-decisions-export").parentElement.hidden = true;
    update();
  }
  list();
  if(sit || repairItems.length || retests.length) el("show-f4").click();
})();
