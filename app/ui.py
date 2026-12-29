"""Styles, scripts et icônes de la page de réglages."""

CSS = r"""
:root{
  --bg:#0f1115;--panel:#171a21;--panel2:#1e222b;--line:#2a2f3a;
  --text:#e8eaf0;--muted:#8b93a7;--accent:#5b8cff;--accent2:#3d6be0;
  --ok:#3ccf8e;--warn:#f5b545;--bad:#ff6b6b;--radius:14px;
}
*{box-sizing:border-box}
html,body{margin:0;background:var(--bg);color:var(--text);
  font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif}
a{color:var(--accent)}
button,input,select,textarea{font:inherit;color:inherit}

/* --- structure --- */
.app{display:flex;min-height:100vh}
nav.side{width:230px;background:var(--panel);border-right:1px solid var(--line);
  padding:20px 12px;position:sticky;top:0;height:100vh;flex-shrink:0}
.brand{display:flex;align-items:center;gap:12px;padding:2px 8px 24px}
.brand .logo{width:42px;height:42px;border-radius:12px;display:grid;place-items:center;flex-shrink:0;
  background:linear-gradient(135deg,#5b8cff 0%,#8a6bff 55%,#ff6bb0 100%);box-shadow:0 6px 18px rgba(91,140,255,.35)}
.brand .logo svg{width:22px;height:22px;color:#fff}
.brand .bn{font-weight:800;font-size:19px;letter-spacing:.2px;line-height:1.1}
.brand .bn span{background:linear-gradient(90deg,#5b8cff,#b07bff);-webkit-background-clip:text;background-clip:text;color:transparent}
.brand .bv{color:var(--muted);font-size:12px;margin-top:3px;font-variant-numeric:tabular-nums}
.brand.big .logo{width:52px;height:52px;border-radius:14px}.brand.big .logo svg{width:28px;height:28px}
.brand.big .bn{font-size:24px}.brand.big .bv{font-size:13px}
.brand.mhead{display:none}
nav.side a{display:flex;align-items:center;gap:12px;padding:11px 12px;border-radius:10px;
  color:var(--muted);text-decoration:none;margin-bottom:2px;font-weight:500}
nav.side a:hover{background:var(--panel2);color:var(--text)}
nav.side a.active{background:rgba(91,140,255,.14);color:var(--text)}
nav.side a.active svg{color:var(--accent)}
nav.side a.logout{margin-top:24px}
nav.side a .count{margin-left:auto;background:var(--bad);color:#fff;font-size:12px;
  padding:1px 7px;border-radius:20px}
main{flex:1;padding:28px 32px 100px;max-width:1100px}
h1{font-size:24px;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 22px}
section.tab{display:none}section.tab.show{display:block;animation:fade .2s}
@keyframes fade{from{transform:translateY(6px)}to{transform:none}}

/* --- cartes --- */
.card{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:18px;margin-bottom:16px}
.card h2{font-size:16px;margin:0 0 4px}
.card .hint{color:var(--muted);font-size:13.5px;margin:0 0 14px}
.grid{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));margin-bottom:16px}
.stat{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius);padding:16px}
.stat .k{color:var(--muted);font-size:13px;display:flex;align-items:center;gap:8px}
.stat .v{font-size:28px;font-weight:700;margin-top:6px}
.stat .s{color:var(--muted);font-size:12.5px}
.health{display:flex;align-items:center;gap:16px}
.dot{width:12px;height:12px;border-radius:50%;background:var(--ok);box-shadow:0 0 0 5px rgba(60,207,142,.15)}
.dot.warn{background:var(--warn);box-shadow:0 0 0 5px rgba(245,181,69,.15)}
.dot.bad{background:var(--bad);box-shadow:0 0 0 5px rgba(255,107,107,.15)}
.health .t{font-weight:600;font-size:16px}
.health .m{color:var(--muted);font-size:13.5px}
.bar{height:8px;background:var(--panel2);border-radius:8px;overflow:hidden;margin:10px 0 6px}
.bar i{display:block;height:100%;background:linear-gradient(90deg,var(--accent),#a06bff);border-radius:8px}

/* --- boutons --- */
.btn{display:inline-flex;align-items:center;gap:8px;border:0;border-radius:10px;padding:10px 16px;
  background:var(--accent);color:#fff;font-weight:600;cursor:pointer;text-decoration:none}
.btn:hover{background:var(--accent2)}
.btn.ghost{background:var(--panel2);color:var(--text);border:1px solid var(--line)}
.btn.ghost:hover{border-color:var(--accent)}
.btn.small{padding:6px 11px;font-size:13.5px;border-radius:8px}
.btn.danger{background:transparent;color:var(--bad);border:1px solid rgba(255,107,107,.35)}
.btn:disabled{opacity:.45;cursor:not-allowed}
.actions{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(230px,1fr))}
.action{display:flex;gap:12px;align-items:flex-start;text-align:left;background:var(--panel2);
  border:1px solid var(--line);border-radius:12px;padding:14px;cursor:pointer;width:100%}
.action:hover{border-color:var(--accent)}
.action .ic{width:38px;height:38px;border-radius:10px;display:grid;place-items:center;
  background:rgba(91,140,255,.14);color:var(--accent);flex-shrink:0}
.action b{display:block}.action span{color:var(--muted);font-size:13px}

/* --- champs --- */
input[type=text],input[type=password],input[type=search],input[type=number],select{
  background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:10px 12px;width:100%}
input:focus,select:focus{outline:none;border-color:var(--accent)}
label.f{display:block;font-size:12.5px;color:var(--muted);margin:0 0 5px}
.row{display:flex;gap:10px;align-items:center;flex-wrap:wrap}
.row>*{flex:1}
.row>.badge,.row>.btn,.row>.tag{flex:0 0 auto}
button.mv{background:none;border:0;color:var(--muted);cursor:pointer;padding:4px;border-radius:6px;display:flex}
button.mv:hover{background:var(--line);color:var(--text)}button.mv.del:hover{color:var(--bad)}
input[type=file]{flex:1;color:var(--muted);font-size:13.5px}
input[type=file]::file-selector-button{background:var(--panel2);color:var(--text);border:1px solid var(--line);border-radius:8px;padding:7px 12px;margin-right:10px;cursor:pointer}
.item .badge{flex:0 1 auto;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;max-width:55%}

/* --- listes à ordonner --- */
ul.entries{list-style:none;margin:0;padding:0}
.entry.drag{opacity:.4}.entry.over{box-shadow:inset 0 2px 0 var(--accent)}
.entry.off .what{opacity:.45}
.order .entry{padding:9px 12px}
.pic{width:38px;height:38px;border-radius:9px;background:#fff1;display:grid;place-items:center;overflow:hidden;flex-shrink:0}
.pic img{max-width:32px;max-height:32px;object-fit:contain}
.tog{position:relative;width:42px;height:42px;display:grid;place-items:center;cursor:pointer;flex-shrink:0}
.tog input{position:absolute;inset:0;opacity:0;margin:0;cursor:pointer}
.tog i{width:38px;height:22px;border-radius:22px;background:var(--line);position:relative;transition:background .15s;pointer-events:none}
.tog i::after{content:"";position:absolute;left:3px;top:3px;width:16px;height:16px;border-radius:50%;background:#fff;transition:transform .15s}
.tog input:checked+i{background:var(--accent)}.tog input:checked+i::after{transform:translateX(16px)}
.tog input:focus-visible+i{outline:2px solid var(--text);outline-offset:2px}
.two{display:grid;gap:18px;grid-template-columns:1fr 1fr;align-items:start}
.two h2{font-size:15px;margin:0 0 8px}
.savebar.float{position:sticky;bottom:16px;margin-top:14px;visibility:hidden;z-index:5}
form.dirty .savebar.float{visibility:visible}
.savebar.float .btn{box-shadow:0 8px 24px #000a}
.add{display:flex;gap:8px;margin-bottom:14px}

/* --- profils --- */
.profiles{display:grid;gap:14px;grid-template-columns:repeat(auto-fill,minmax(260px,1fr));margin-bottom:14px}
.profile{background:var(--panel2);border:1px solid var(--line);border-radius:var(--radius);padding:16px;position:relative}
.profile .head{display:flex;align-items:center;gap:12px;margin-bottom:14px}
.avatar{width:44px;height:44px;border-radius:50%;display:grid;place-items:center;font-weight:700;font-size:18px;
  background:linear-gradient(135deg,#ff8a5b,#ff5b9d)}
.profile .badge{margin-left:auto}
.profile .fields{display:grid;gap:10px}
.profile.main .avatar{background:linear-gradient(135deg,var(--accent),#a06bff)}
.profile.new{display:grid;place-items:center;border-style:dashed;cursor:pointer;color:var(--muted);min-height:180px}
.profile.new:hover{border-color:var(--accent);color:var(--text)}
.badge{font-size:12px;font-weight:600;padding:3px 9px;border-radius:20px;background:rgba(91,140,255,.15);color:var(--accent)}
.badge.kid{background:rgba(255,138,91,.15);color:#ff9d6b}
.pw{position:relative}.pw button{position:absolute;right:6px;top:50%;transform:translateY(-50%);
  background:none;border:0;color:var(--muted);cursor:pointer;display:flex}

/* --- fiches --- */
.results{display:grid;gap:12px}
.fiche{display:flex;gap:14px;background:var(--panel2);border:1px solid var(--line);border-radius:12px;padding:12px}
.fiche img,.fiche .noposter{width:70px;height:105px;border-radius:8px;object-fit:cover;background:var(--line);flex-shrink:0;
  display:grid;place-items:center;color:var(--muted);font-size:11px}
.fiche .info{flex:1;min-width:0}
.fiche .prov{color:var(--muted);font-size:12.5px;word-break:break-word}
.fiche .cur{font-weight:600;margin:4px 0 10px}
.fiche form{display:flex;gap:8px;flex-wrap:wrap}
.fiche form input{max-width:150px}

/* --- table pannes --- */
.list{display:grid;gap:8px;grid-template-columns:minmax(0,1fr)}
.item{display:flex;align-items:center;gap:12px;background:var(--panel2);border:1px solid var(--line);border-radius:10px;padding:10px 12px}
.item .name{flex:1;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.tag{font-size:11.5px;color:var(--muted);border:1px solid var(--line);border-radius:6px;padding:1px 7px}
.empty{text-align:center;color:var(--muted);padding:30px}

/* --- paramètres --- */
.subtabs{display:flex;gap:4px;border-bottom:1px solid var(--line);margin-bottom:18px;overflow-x:auto;scrollbar-width:none}
.subtabs::-webkit-scrollbar{display:none}
.subtabs button{background:none;border:0;border-bottom:2px solid transparent;color:var(--muted);font-weight:600;
  padding:11px 14px;cursor:pointer;white-space:nowrap;margin-bottom:-1px}
.subtabs button:hover{color:var(--text)}
.subtabs button.active{color:var(--text);border-bottom-color:var(--accent)}
.subtabs .count{background:var(--bad);color:#fff;font-size:11px;padding:1px 6px;border-radius:20px;margin-left:6px}
.subpanel{display:none}.subpanel.show{display:block}
.acc{display:none}
.panelhead{display:flex;align-items:center;justify-content:space-between;gap:14px;margin-bottom:14px}
.panelhead .hint{color:var(--muted);font-size:13.5px;margin:0}.panelhead .btn{flex-shrink:0}
.entries{background:var(--panel);border:1px solid var(--line);border-radius:var(--radius)}
.entry{display:flex;align-items:center;gap:8px;padding:14px 16px}
.entry+.entry{border-top:1px solid var(--line)}
.entry .what{flex:1;min-width:0}.entry form{margin:0}
.entry .t{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.entry .d{color:var(--muted);font-size:13.5px;margin-top:3px;overflow-wrap:anywhere}
.ico{width:42px;height:42px;border-radius:10px;border:1px solid var(--line);background:var(--panel2);color:var(--muted);
  display:grid;place-items:center;cursor:pointer;flex-shrink:0}
.ico:hover{color:var(--text);border-color:var(--accent)}.ico.del:hover{color:var(--bad);border-color:var(--bad)}
.ico:disabled{opacity:.45;cursor:not-allowed}
.dlg{background:var(--panel);color:var(--text);border:1px solid var(--line);border-radius:var(--radius);padding:20px;
  width:min(460px,calc(100vw - 28px));max-height:calc(100dvh - 28px);overflow:auto}
.dlg::backdrop{background:#000a}
.dlg h2{font-size:18px;margin:0 0 14px}.dlg .fields{display:grid;gap:12px}
.dlg .hint{color:var(--muted);font-size:13.5px;margin:12px 0 0}.dlg .hint:empty{display:none}
.dlgbar{display:flex;gap:8px;justify-content:flex-end;margin-top:18px}

/* --- accueil --- */
.slim{display:flex;align-items:center;gap:10px;border:1px solid var(--line);border-radius:10px;padding:10px 14px;
  color:var(--muted);text-decoration:none;font-size:14px;margin-bottom:24px}
.slim:hover{border-color:var(--accent);color:var(--text)}
.slim svg{width:17px;height:17px}.slim span{flex:1}.slim i{font-style:normal;color:var(--accent)}
.sec{font-size:17px;margin:0 0 2px}.sechint{color:var(--muted);font-size:13.5px;margin:0 0 12px}
.subs{display:grid;gap:14px;grid-template-columns:repeat(auto-fit,minmax(min(100%,340px),1fr));margin-bottom:24px}
.subcard{margin:0}.subcard .t{display:flex;align-items:center;gap:8px;flex-wrap:wrap}
.subcard h2{font-size:18px;margin:0}
.valid{margin:4px 0 16px;color:var(--muted);font-size:14px}.valid.warn{color:var(--warn)}.valid.bad{color:var(--bad)}
.bigs{display:grid;grid-template-columns:repeat(3,1fr);gap:8px}
.big{background:var(--panel2);border-radius:10px;padding:10px 12px;min-width:0}
.big .v{font-size:21px;font-weight:700;font-variant-numeric:tabular-nums}.big .k{font-size:13px}.big .s{color:var(--muted);font-size:12px}
.subcard dl{margin:14px 0 0}.subcard dl div{display:flex;justify-content:space-between;gap:12px;padding:7px 0;border-top:1px solid var(--line);font-size:14px}
.subcard dt{color:var(--muted)}.subcard dd{margin:0;font-variant-numeric:tabular-nums}
.badge.ok{background:rgba(60,207,142,.15);color:var(--ok)}

/* --- divers --- */
.toast{position:fixed;right:20px;bottom:20px;background:var(--panel2);border:1px solid var(--line);
  border-left:4px solid var(--ok);border-radius:10px;padding:12px 16px;box-shadow:0 10px 30px #0006;
  animation:fade .25s;z-index:20;max-width:360px}
.banner{background:rgba(245,181,69,.12);border:1px solid rgba(245,181,69,.35);color:#ffd58a;
  border-radius:12px;padding:12px 14px;margin-bottom:16px}
.savebar{display:flex;justify-content:flex-end;gap:10px}
.banner.ok{background:rgba(60,207,142,.1);border-color:rgba(60,207,142,.35);color:#9be8c4}
.badge.bad{background:rgba(255,107,107,.15);color:var(--bad)}
details summary{cursor:pointer;list-style:none}details summary::-webkit-details-marker{display:none}
details summary h2::after{content:" ▾";color:var(--muted)}details[open] summary h2::after{content:" ▴"}
.clog{margin-bottom:12px}.clog b{font-size:13px;color:var(--muted)}.clog ul{margin:4px 0 0;padding-left:18px}.clog li{margin:2px 0}
.dot.warn+div .t{color:#ffd58a}.dot.bad+div .t{color:#ffb3b3}
svg{width:20px;height:20px;flex-shrink:0}
.mobile-only{display:none!important}

/* --- mobile --- */
@media (max-width:820px){
  nav.side{position:fixed;bottom:0;top:auto;left:0;right:0;width:auto;height:auto;padding:6px;
    display:flex;justify-content:space-around;border-right:0;border-top:1px solid var(--line);z-index:10}
  nav.side .brand{display:none}
  .brand.mhead{display:flex;padding:0 0 18px}
  nav.side a.logout{display:none}
  .mobile-only{display:inline-flex!important}
  nav.side a{flex-direction:column;gap:3px;font-size:10.5px;padding:7px 4px;margin:0;flex:1;text-align:center}
  nav.side a.logout{margin-top:24px}
nav.side a .count{position:absolute;margin:0 0 0 18px;font-size:10px;padding:0 5px}
  main{padding:18px 14px 110px;min-width:0}
  .subtabs{display:none}
  .two{grid-template-columns:minmax(0,1fr)}
  .savebar.float{bottom:84px}.savebar.float .btn{width:100%;justify-content:center}
  .order .entry{gap:6px;padding:8px}.order .ico{width:38px;height:38px}
  .acc{display:flex;align-items:center;gap:12px;width:100%;text-align:left;background:var(--panel);border:1px solid var(--line);
    border-radius:var(--radius);padding:15px 16px;margin-bottom:10px;font-weight:600;cursor:pointer;scroll-margin-top:12px}
  .acc svg:first-child{color:var(--accent)}
  .acc span:not(.count){flex:1}
  .acc .count{background:var(--bad);color:#fff;font-size:12px;padding:1px 7px;border-radius:20px}
  .acc svg:last-child{color:var(--muted);transition:transform .2s}
  .acc.open{border-color:var(--accent)}.acc.open svg:last-child{transform:rotate(180deg)}
  .subpanel.show{padding:4px 0 14px;animation:fade .2s}
  .add{flex-wrap:wrap}.add input[type=file]{flex:1 1 100%;min-width:0}
  .panelhead{flex-direction:column-reverse;align-items:stretch}.panelhead .btn{justify-content:center}
  .dlgbar .btn{flex:1;justify-content:center;padding:10px 8px}
  .toast{left:14px;right:14px;bottom:84px}
}
"""

JS = r"""
// --- onglets ---
// Addon Nuvio : liste relue à chaque ouverture (un profil peut changer depuis IPTVNFO)
function loadNuvio(){
  fetch('/reglages/nuvio').then(r=>r.ok&&!r.redirected?r.text():'').then(h=>{if(h)document.getElementById('sub-nuvio').innerHTML=h}).catch(()=>{});
}
document.addEventListener('visibilitychange',()=>{if(!document.hidden&&location.hash==='#parametres/nuvio')loadNuvio()});
document.addEventListener('click',async e=>{
  const b=e.target.closest('[data-copy]');if(!b)return;
  let ok=true;
  try{await navigator.clipboard.writeText(b.dataset.copy)}
  catch(_){  // adresse locale en http : ancienne méthode
    const t=document.createElement('textarea');t.value=b.dataset.copy;t.style.position='fixed';t.style.opacity=0;
    document.body.appendChild(t);t.select();ok=document.execCommand('copy');t.remove()}
  b.textContent=ok?'Copié ✓':'Échec';setTimeout(()=>b.textContent='Copier',2000);
});
const phone=matchMedia('(max-width:820px)');
function show(hash){
  const old={fournisseur:'parametres',pannes:'parametres/pannes'};  // anciennes adresses
  let [tab,sub]=(old[hash]||hash).split('/');
  if(!document.getElementById('tab-'+tab))tab='accueil';
  document.querySelectorAll('section.tab').forEach(s=>s.classList.toggle('show',s.id==='tab-'+tab));
  document.querySelectorAll('nav.side a').forEach(a=>a.classList.toggle('active',a.dataset.tab===tab));
  const sec=document.getElementById('tab-'+tab),first=sec.querySelector('.subpanel');
  if(first){
    if(!sec.querySelector('#sub-'+(sub||'x')))sub=phone.matches?'':first.id.slice(4);  // téléphone : tout est enroulé au départ
    document.querySelectorAll('.acc').forEach(b=>{const on=b.dataset.acc===sub;b.classList.toggle('open',on);b.setAttribute('aria-expanded',on)});
    document.querySelectorAll('.subpanel').forEach(p=>p.classList.toggle('show',p.id==='sub-'+sub));
    document.querySelectorAll('.subtabs button').forEach(b=>{const on=b.dataset.sub===sub;b.classList.toggle('active',on);b.setAttribute('aria-selected',on)});
    if(sub==='nuvio')loadNuvio();
    if(sub)tab+='/'+sub;
  }
  history.replaceState(null,'','#'+tab);
  const open=phone.matches&&document.querySelector('section.show .acc.open');
  if(open)open.scrollIntoView();else window.scrollTo(0,0);
}
document.querySelectorAll('nav.side a[data-tab]').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();show(a.dataset.tab)}));
document.querySelectorAll('[data-go]').forEach(a=>a.addEventListener('click',e=>{e.preventDefault();show(a.getAttribute('href').slice(1))}));
document.querySelectorAll('.subtabs button').forEach(b=>b.addEventListener('click',()=>show(b.closest('section.tab').id.slice(4)+'/'+b.dataset.sub)));
document.querySelectorAll('.acc').forEach(b=>b.addEventListener('click',()=>{const t=b.closest('section.tab').id.slice(4);show(b.classList.contains('open')?t:t+'/'+b.dataset.acc)}));
phone.addEventListener('change',()=>show(location.hash.slice(1)));
show((location.hash||'#accueil').slice(1));

// --- paramètres : fenêtres « Ajouter / Modifier » ---
document.querySelectorAll('form[data-confirm]').forEach(f=>f.addEventListener('submit',e=>{if(!confirm(f.dataset.confirm))e.preventDefault()}));
function wireDialog(d,url){
  const f=d.querySelector('form'),out=d.querySelector('.out');
  d.querySelector('[data-close]').onclick=()=>d.close();
  d.querySelector('[data-test]').onclick=async()=>{
    out.style.color='';out.textContent='Test en cours…';
    try{const r=await (await fetch(url,{method:'POST',body:new FormData(f)})).json();
      out.style.color=r.ok?'var(--ok)':'var(--bad)';out.textContent=r.message;
    }catch(_){out.style.color='var(--bad)';out.textContent='Le test a échoué.'}};
  return title=>{f.reset();out.textContent='';out.style.color='';
    f.querySelectorAll('.pw input').forEach(i=>i.type='password');
    d.querySelector('h2').textContent=title;d.showModal();return f};
}
const subdlg=document.getElementById('subdlg');
if(subdlg){
  const open=wireDialog(subdlg,'/reglages/fournisseur/test');
  document.getElementById('subadd').onclick=()=>{const f=open('Ajouter un abonnement');
    f.action='/reglages/abonnements/ajouter';f.elements.n.value='';
    f.elements.mot_de_passe.required=true;f.elements.mot_de_passe.placeholder=''};
  document.querySelectorAll('[data-edit-sub]').forEach(b=>b.onclick=()=>{const f=open('Modifier « '+b.dataset.nom+' »'),e=f.elements;
    f.action='/reglages/abonnements/modifier';e.n.value=b.dataset.n;e.nom.value=b.dataset.nom;
    e.url.value=b.dataset.url;e.identifiant.value=b.dataset.identifiant;
    e.mot_de_passe.required=false;e.mot_de_passe.placeholder='Laisser vide pour ne pas le changer'});
  document.getElementById('s-lien').addEventListener('input',ev=>{
    try{const u=new URL(ev.target.value.trim()),e=subdlg.querySelector('form').elements;e.url.value=u.origin;
      if(u.searchParams.get('username'))e.identifiant.value=u.searchParams.get('username');
      if(u.searchParams.get('password'))e.mot_de_passe.value=u.searchParams.get('password');
    }catch(_){}});
}
const keydlg=document.getElementById('keydlg');
if(keydlg){
  const open=wireDialog(keydlg,'/reglages/cles/test');
  document.querySelectorAll('[data-edit-key]').forEach(b=>b.onclick=()=>{const f=open(b.dataset.nom),e=f.elements;
    e.service.value=b.dataset.service;f.querySelector('label').textContent=b.dataset.ph.startsWith('http')?'Adresse':b.dataset.ph;
    e.valeur.required=b.dataset.on!=='1';
    e.valeur.placeholder=b.dataset.on==='1'?'Laisser vide pour ne pas changer':b.dataset.ph;
    f.querySelector('a').href=b.dataset.lien});
}

// --- message ---
const toast=document.querySelector('.toast');
if(toast){setTimeout(()=>toast.remove(),4500);
  const u=new URL(location);u.searchParams.delete('msg');history.replaceState(null,'',u.pathname+location.hash);}

// --- listes à ordonner : flèches, glisser-déposer (ordinateur), interrupteurs ---
const dirty=el=>{const f=el.closest('form[data-dirty]');if(f)f.classList.add('dirty')};
document.querySelectorAll('ul.order').forEach(ul=>{
  let dragged=null;
  ul.querySelectorAll('li').forEach(li=>{
    const up=li.querySelector('.up'),down=li.querySelector('.down'),box=li.querySelector('.tog input');
    if(box){const off=()=>li.classList.toggle('off',!box.checked);off();box.addEventListener('change',()=>{off();dirty(li)})}
    if(!up||up.disabled)return;
    up.onclick=()=>{if(li.previousElementSibling){ul.insertBefore(li,li.previousElementSibling);dirty(li);up.focus()}};
    down.onclick=()=>{if(li.nextElementSibling){ul.insertBefore(li.nextElementSibling,li);dirty(li);down.focus()}};
    li.draggable=matchMedia('(hover:hover)').matches;
    li.addEventListener('dragstart',()=>{dragged=li;li.classList.add('drag')});
    li.addEventListener('dragend',()=>{li.classList.remove('drag');ul.querySelectorAll('.over').forEach(x=>x.classList.remove('over'));dragged=null});
    li.addEventListener('dragover',e=>{if(dragged){e.preventDefault();li.classList.add('over')}});
    li.addEventListener('dragleave',()=>li.classList.remove('over'));
    li.addEventListener('drop',e=>{e.preventDefault();li.classList.remove('over');
      if(dragged&&dragged!==li){ul.insertBefore(dragged,li);dirty(li)}});
  });
});

// --- noms (chaînes TNT, thématiques, radios) : fenêtre « Ajouter / Modifier », enregistrée tout de suite ---
const namedlg=document.getElementById('namedlg');
if(namedlg){
  const nom=document.getElementById('n-nom'),logo=document.getElementById('n-logo');let done=null;
  const ask=(title,line,isRadio,cb)=>{const [a,b='']=line.split('|');
    namedlg.querySelector('h2').textContent=title;nom.value=a.trim();logo.value=b.trim();
    namedlg.querySelector('.logo').style.display=isRadio?'':'none';done=cb;namedlg.showModal()};
  namedlg.querySelector('[data-close]').onclick=()=>namedlg.close();
  namedlg.querySelector('form').addEventListener('submit',e=>{e.preventDefault();
    const n=nom.value.replace(/[|\n]/g,' ').trim(),l=logo.value.trim();if(!n)return;
    namedlg.close();done(l?n+' | '+l:n)});
  document.querySelectorAll('form[data-names]').forEach(f=>{
    const kind=f.dataset.names,lines=()=>[...f.querySelectorAll('li')].map(li=>li.dataset.line);
    const send=list=>{f.elements.texte.value=list.join('\n');f.submit()};
    f.addEventListener('submit',()=>{f.elements.texte.value=lines().join('\n')});
    const add=f.querySelector('[data-add]');
    add.onclick=()=>ask(add.textContent.trim(),'',kind==='radios',v=>send([...lines(),kind==='mots'?v.toLowerCase():v]));
    f.querySelectorAll('li').forEach(li=>{const name=li.dataset.line.split('|')[0].trim();
      li.querySelector('[data-edit]').onclick=()=>ask('Modifier « '+name+' »',li.dataset.line,kind==='radios',v=>{li.dataset.line=v;send(lines())});
      li.querySelector('[data-del]').onclick=()=>{if(confirm('Supprimer « '+name+' » de la liste ?')){li.remove();send(lines())}}});
  });
}

// --- profils ---
const pgrid=document.querySelector('.profiles');
if(pgrid){
  const newCard=pgrid.querySelector('.profile.new');
  newCard.onclick=()=>{const c=document.getElementById('tpl-profile').content.firstElementChild.cloneNode(true);
    pgrid.insertBefore(c,newCard);wireProfile(c);c.querySelector('input').focus()};
  function wireProfile(c){
    const name=c.querySelector('[name=nom]'),av=c.querySelector('.avatar'),age=c.querySelector('[name=age_max]'),badge=c.querySelector('.badge'),emo=c.querySelector('[name=avatar]');
    const upd=()=>{av.textContent=(emo&&emo.value.trim())||(name.value||'?').trim().charAt(0).toUpperCase();
      badge.textContent=age.value?('-'+age.value+' ans'):'Adulte';badge.classList.toggle('kid',!!age.value)};
    name.oninput=upd;age.onchange=upd;if(emo)emo.oninput=upd;upd();
    const del=c.querySelector('.remove');if(del)del.onclick=()=>{if(confirm('Supprimer ce profil ?')){c.remove()}};
  }
  pgrid.querySelectorAll('.profile:not(.new):not(.main)').forEach(wireProfile);
}
document.querySelectorAll('.pw button').forEach(b=>b.onclick=()=>{const i=b.previousElementSibling;i.type=i.type==='password'?'text':'password'});

// --- confirmation des actions longues ---
// (désactivés juste après l'envoi : un bouton désactivé n'est pas transmis avec le formulaire)
document.querySelectorAll('form[data-busy]').forEach(f=>f.addEventListener('submit',()=>{
  setTimeout(()=>f.querySelectorAll('button').forEach(b=>b.disabled=true),0)}));
"""

_P = 'fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"'


def _svg(path: str) -> str:
    return f'<svg viewBox="0 0 24 24" {_P}>{path}</svg>'


ICONS = {
    "gear": _svg('<path d="M4 6h9M17 6h3M4 12h3M11 12h9M4 18h9M17 18h3"/><circle cx="15" cy="6" r="2"/><circle cx="9" cy="12" r="2"/><circle cx="15" cy="18" r="2"/>'),
    "pencil": _svg('<path d="M12 20h9"/><path d="M16.5 3.5a2.1 2.1 0 013 3L7 19l-4 1 1-4z"/>'),
    "trash": _svg('<path d="M3 6h18M8 6V4a1 1 0 011-1h6a1 1 0 011 1v2M19 6l-1 14a1 1 0 01-1 1H7a1 1 0 01-1-1L5 6M10 11v6M14 11v6"/>'),
    "home": _svg('<path d="M3 11l9-8 9 8"/><path d="M5 10v10h14V10"/>'),
    "tv": _svg('<rect x="2" y="7" width="20" height="13" rx="2"/><path d="M17 2l-5 5-5-5"/>'),
    "radio": _svg('<circle cx="12" cy="12" r="2"/><path d="M16.2 7.8a6 6 0 010 8.4M7.8 16.2a6 6 0 010-8.4M19.1 4.9a10 10 0 010 14.2M4.9 19.1a10 10 0 010-14.2"/>'),
    "users": _svg('<circle cx="9" cy="8" r="4"/><path d="M2 21v-1a6 6 0 0112 0v1"/><path d="M16 4a4 4 0 010 8M22 21v-1a6 6 0 00-4-5.6"/>'),
    "film": _svg('<rect x="2" y="3" width="20" height="18" rx="2"/><path d="M7 3v18M17 3v18M2 8h5M17 8h5M2 16h5M17 16h5"/>'),
    "alert": _svg('<path d="M12 3l10 18H2z"/><path d="M12 10v4M12 18h.01"/>'),
    "tag": _svg('<path d="M20 12l-8 8-9-9V3h8z"/><circle cx="7.5" cy="7.5" r="1.5"/>'),
    "sync": _svg('<path d="M21 12a9 9 0 01-15.5 6.3L3 16M3 12a9 9 0 0115.5-6.3L21 8"/><path d="M21 3v5h-5M3 21v-5h5"/>'),
    "check": _svg('<path d="M20 6L9 17l-5-5"/>'),
    "star": _svg('<path d="M12 2l3 7 7 .6-5.3 4.7 1.6 7.2L12 17.8 5.7 21.5l1.6-7.2L2 9.6 9 9z"/>'),
    "guide": _svg('<rect x="3" y="4" width="18" height="17" rx="2"/><path d="M3 9h18M8 2v4M16 2v4"/>'),
    "up": _svg('<path d="M18 15l-6-6-6 6"/>'),
    "down": _svg('<path d="M6 9l6 6 6-6"/>'),
    "x": _svg('<path d="M18 6L6 18M6 6l12 12"/>'),
    "grip": _svg('<circle cx="9" cy="6" r="1"/><circle cx="15" cy="6" r="1"/><circle cx="9" cy="12" r="1"/><circle cx="15" cy="12" r="1"/><circle cx="9" cy="18" r="1"/><circle cx="15" cy="18" r="1"/>'),
    "eye": _svg('<path d="M2 12s4-7 10-7 10 7 10 7-4 7-10 7S2 12 2 12z"/><circle cx="12" cy="12" r="3"/>'),
    "plus": _svg('<path d="M12 5v14M5 12h14"/>'),
    "search": _svg('<circle cx="11" cy="11" r="7"/><path d="M21 21l-4.3-4.3"/>'),
    "server": _svg('<rect x="3" y="4" width="18" height="7" rx="2"/><rect x="3" y="13" width="18" height="7" rx="2"/><path d="M7 7.5h.01M7 16.5h.01"/>'),
    "bell": _svg('<path d="M6 8a6 6 0 0112 0c0 7 3 9 3 9H3s3-2 3-9"/><path d="M10.3 21a1.94 1.94 0 003.4 0"/>'),
    "logout": _svg('<path d="M9 21H5a2 2 0 01-2-2V5a2 2 0 012-2h4M16 17l5-5-5-5M21 12H9"/>'),
    "logo": _svg('<rect x="2" y="7" width="20" height="13" rx="2"/><path d="M10 11l5 2.5-5 2.5z" fill="currentColor"/>'),
}
