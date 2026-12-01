(() => {
  if(window.EAIEF.sit) return;
  const get=id=>document.getElementById(id);
  const buttons=[get("f4-repair-export"),get("f4-decisions-export"),get("ac-signoff-export")];
  const total=get("decision-bundle"),feedback=get("decision-bundle-feedback");
  const types=Number(!get("f4-repairs").hidden)+Number(!get("ac-signoff").hidden)+
    Number(window.EAIEF.data.f4Preparation?.items.some(r=>r.permit_offer?.eligible &&
      r.permit_offer.target_sha256!==r.registered_permit?.target_sha256));
  if(types<2) return;
  total.hidden=false;
  const update=()=>{total.disabled=buttons.every(b=>b.disabled);};
  const observer=new MutationObserver(update);
  buttons.forEach(b=>observer.observe(b,{attributes:true,attributeFilter:["disabled"]}));
  update();
  total.addEventListener("click",()=>{
    const forms=[], selected=buttons.filter(b=>!b.disabled);
    window.EAIEF.collectDecision=doc=>forms.push(JSON.stringify(doc,null,2)+"\n");
    try { for(const button of selected) button.click(); }
    finally { delete window.EAIEF.collectDecision; }
    if(!forms.length || forms.length!==selected.length) {
      feedback.textContent="Complete the selected decisions first. Enter a valid time window for any isolated test approval, then export again.";
      return;
    }
    const now=new Date().toISOString();
    const doc={schema:"eaief-combined-development-decisions-v1",exported_at:now,forms};
    const link=document.createElement("a");
    link.href=URL.createObjectURL(new Blob([JSON.stringify(doc,null,2)+"\n"],{type:"application/json;charset=utf-8"}));
    link.download="EAIEF-combined-decisions-"+now.replaceAll(":","-")+".json";
    document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(link.href),2000);
    feedback.textContent="Exported the combined decisions for "+forms.length+" selected categories. Return this JSON file to the conversation.";
  });
})();
