(() => {
  const rows=window.EAIEF.data.acOwnerOffers;
  if (window.EAIEF.sit) return;
  const filed=window.EAIEF.data.acOwnerRegistered || [];
  if(filed.length) {
    const summary=document.createElement("details");
    const label=document.createElement("summary");
    label.textContent="Accepted items within the internal isolated scope ("+filed.length+")";
    summary.id="ac-registered";summary.append(label);
    for(const item of filed) {
      const record=document.createElement("p"), link=document.createElement("a");
      record.className="owner-sha";
      record.textContent=item.node_id+" · "+item.scope+" · "+item.target_sha256+" ";
      link.textContent="Owner response";link.href="../../"+item.response;
      record.append(link);summary.append(record);
    }
    document.getElementById("ac-signoff").before(summary);
  }
  if (!rows?.length) return;
  const section=document.getElementById("ac-signoff");
  section.hidden=false;
  const choices=new Map();
  const exportButton=document.getElementById("ac-signoff-export");
  const element=(tag,text) => {const item=document.createElement(tag);item.textContent=text;return item;};
  for (const row of rows) {
    const target=row.target;
    const article=element("article","");
    article.className="owner-card";
    const content=element("div","");
    content.append(element("h3",row.title),element("p",target.requirement),element("p","Independent criterion: "+target.oracle));
    if(row.qa) {
      content.append(element("p",row.qa.scope),element("p",row.qa.method));
      const summary=element("details","");
      summary.append(element("summary","Scope tested by independent QA and outstanding items"));
      for(const limit of row.qa.limits) summary.append(element("p",limit));
      const link=element("a","View the independent QA record");
      link.href="../../"+row.qa.path;
      summary.append(link);content.append(summary);
    }
    const refs=element("details","");
    refs.append(element("summary","View the tested version and review receipt for each case"),element("p","Scope: "+target.scope),
      element("p","Test subject: "+target.permit),element("p","Decision subject: "+row.target_sha256));
    for(const [id,ref] of Object.entries(target.evidence)) refs.append(element("p",id+" "+ref.subject_sha256));
    refs.querySelectorAll("p").forEach(p=>p.classList.add("owner-sha"));
    content.append(refs);
    const holder=element("label","Acceptance owner's decision");
    const input=element("select","");
    input.id="ac-owner-"+row.node_id;
    for (const [value,label] of [["","No selection this round"],["APPROVE","Accept the results for this internal isolated scope"],["DEFER","Defer"],["RETURN","Return for correction"]])
      input.add(new Option(label,value));
    input.addEventListener("change",()=>{
      if(input.value) choices.set(row.node_id,{node_id:row.node_id,target_sha256:row.target_sha256,decision:input.value});
      else choices.delete(row.node_id);
      exportButton.disabled=!choices.size;
    });
    holder.append(input);article.append(content,holder);section.insertBefore(article,exportButton);
  }
  exportButton.addEventListener("click",()=>{
    if(!choices.size) return;
    const now=new Date().toISOString();
    const body={schema:"eaief-ac-owner-decisions-v1",exported_at:now,decisions:[...choices.values()]};
    if(window.EAIEF.collectDecision) {window.EAIEF.collectDecision(body);return;}
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([JSON.stringify(body,null,2)+"\n"],{type:"application/json;charset=utf-8"}));
    link.download="EAIEF-acceptance-owner-decisions-"+now.replaceAll(":","-")+".json";
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),2000);
    document.getElementById("ac-signoff-result").textContent="Exported "+choices.size+" items. Return the JSON file to this conversation.";
  });
  document.getElementById("show-f4").click();
})();
