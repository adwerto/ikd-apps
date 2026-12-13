// IKD 0.3.1 • Lovelace module for the existing 0.2.9 protocol.
// Only the explicit confirmation handler can request an approved CO change.
const phoneOptions={
 propozycje:'Propozycje zmian CO',wynik:'Wynik zmiany IKD',
 lacznosc:'Brak odczytów · 15 min',raport:'Raport poranny · 07:00'
};
const phoneId=k=>'input_boolean.ikd_telefon_'+k;
const dryScript='script.ikd_telefon_test_przyciski',dryState='input_text.ikd_telefon_test_przyciski';
const phoneTest='script.ikd_telefon_test';
const CO='number.pompa_rotenso_temperatura_zadana_ogrzewania', ROOM='sensor.salon_termostat_local_temperature',
 AUX='sensor.salon_temperatura', STATUS='sensor.ikd_status', TOKEN='input_text.ikd_co_decyzja';
const guards=['automation.pompa_rekomendacja_temperatury_zasilania_z_prognozy',
 'automation.pompa_zatwierdzenie_rekomendacji_temperatury_zasilania',
 'binary_sensor.pompa_rotenso_flaga_bledu','binary_sensor.pompa_rotenso_odszranianie'];
const num=x=>x==null||x===''||!Number.isFinite(+x)?null:+x;
const fmt=(x,n=1)=>num(x)==null?'—':Number(x).toFixed(n).replace('.',',');
const temp=(x,n=1)=>num(x)==null?'—':fmt(x,n)+'°C';
const icon=n=>`<ha-icon icon="mdi:${n}"></ha-icon>`;
const fresh=(time,now,ms)=>now>=Date.parse(time)&&now-Date.parse(time)<ms;
const read=e=>e?.attributes?.restored?null:num(e?.state);
function model(states,now=Date.now()){
 const s=states[STATUS]?.attributes||{},d=s.adviser?.decision||{},co=read(states[CO]),room=read(states[ROOM]);
 const live=s.version==='0.2.9'&&fresh(s.updated_at,now,180000)&&!states[STATUS]?.attributes?.restored&&s.websocket_connected===true&&s.time_quality?.status!=='clock_adjustment';
 const pump=live&&s.pump?.available&&s.pump.stable;
 const weather=live&&!s.forecast_errors?.length&&s.adviser?.observations?.weather?.quality==='available'&&fresh(s.forecast_fetched_at,now,7200000);
 const quality=live&&s.temperature_quality?.usable_for_recommendation&&room!=null&&room===s.temperature_C;
 const current=pump&&quality&&co!=null&&co===s.co_C&&d.status==='current'&&Date.parse(d.valid_until)>now&&weather&&
 Object.entries(d.source_bindings||{}).every(([id,val])=>{
  const actual=read(states[id]);
  // Water readings can advance between advisory snapshots. Never relax approval checks.
  const water=['sensor.pompa_rotenso_temperatura_wody_wyjsciowej','sensor.pompa_rotenso_temperatura_wody_wejsciowej'].includes(id);
  return actual!=null&&(actual===val||(d.code==='hold'&&water&&Math.abs(actual-val)<=0.5));
 });
 let p=[];try{p=JSON.parse(states[TOKEN]?.state)}catch{}
 if(!Array.isArray(p)||p.length!==7)p=[];
 const up=d.code==='review_increase',down=d.code==='review_decrease';
 const target=up&&co===32&&room>=18&&room<=22.5?33:down&&co===33&&room>=22.5?32:null;
 const changed=Date.parse(states[CO]?.last_changed);
 let block=!live?'Czekam na aktualizację IKD':!pump?'Brak stabilnego odczytu pompy':!quality?'Czekam na pomiar salonu':!weather?'Czekam na prognozę':!current?'Czekam na nową ocenę':'';
 let title=block?'Brak oceny':({hold:'Zostaw '+temp(co,0),observe_change:'Poczekaj na efekt',wait_cwu:'Poczekaj na CWU',review_evening:'Sprawdź wieczorem',
 review_increase:'Rozważ podniesienie',review_decrease:'Rozważ obniżenie'})[d.code]||'Brak oceny';
 let note=block||`Salon ${temp(room)} · 3 h: ${temp(s.trends?.[3])}`;
 if(current&&(up||down)){
  block=!target?'Poza warunkami pilotażu 32 ↔ 33°C':!(now-changed>=21600000)?'Od zmiany musi minąć 6 godzin':
   !guards.every(id=>states[id]?.state==='off')?'Blokada zmiany w HA':!states[TOKEN]||['unknown','unavailable'].includes(states[TOKEN].state)?'Brak obsługi potwierdzeń':'';
  if(!block)title=(up?'Podnieś do ':'Obniż do ')+temp(target,0);
  note=block||'Krok próbny 1°C · po potwierdzeniu';
 }
 if(['sent','unknown_result'].includes(p[6])){
  block=p[6]==='sent'?'Czekam na odczyt HA':'Wynik niepotwierdzony';
  title='Sprawdź nastawę';note=block;
 }
 const can=!!target&&!block&&current;
 const valid=can&&p[6]==='pending'&&p[1]===co&&p[2]===target&&Date.parse(p[3])===changed&&p[5]===d.code&&
  fresh(p[0],now,121000)&&Number.isFinite(p[4])&&p[4]*1000>now;
 return {s,live,pump,quality,weather,co,room,p,title,note,can,valid,target};
}
function ikdAuxTrend(rows, now){
 const points=rows.map(r=>({t:Date.parse(r.last_changed),v:r.state==null||r.state===''?NaN:Number(r.state)})).filter(r=>Number.isFinite(r.t)).sort((a,b)=>a.t-b.t);
 function mean(start,end){let sum=0,covered=0;
  for(let i=0;i<points.length;i++){const p=points[i];if(!Number.isFinite(p.v))continue;
   const duration=Math.max(0,Math.min(end,p.t+20*60000,points[i+1]?.t??end)-Math.max(start,p.t));sum+=p.v*duration;covered+=duration;}
  return covered>=(end-start)*.8?sum/covered:null;
 }
 const recent=mean(now-30*60000,now),previous=mean(now-90*60000,now-60*60000);
 if(recent===null||previous===null)return null;
 const delta=recent-previous;
 return {delta,recent,previous,direction:delta>=.1?'up':delta<=-.1?'down':'stable',at:now};
}
class Komfort extends HTMLElement{
 constructor(){
  super();this.attachShadow({mode:'open'});this.mode='confirm';
  this.shadowRoot.addEventListener('click',e=>this.clickAction(e.target.closest('button')?.id));
  this.addEventListener('keydown',e=>{if(e.key==='Escape')this.close()});
 }
 setConfig(config){this.config=config;this.render()}
 static getStubConfig(){return {title:'Inteligentny Komfort'}}
 static getConfigElement(){return document.createElement('ikd-co-approval-editor')}
 getCardSize(){return 10}
 connectedCallback(){this.timer=setInterval(()=>this.render(),1000);this.render()}
 disconnectedCallback(){clearInterval(this.timer)}
 set hass(h){
  this.h=h;
  const key='ikd.030.'+(h.user?.id||'local');
  if(key!==this.key){this.key=key;try{this.mode=localStorage.getItem(key)==='advice'?'advice':'confirm'}catch{}}
  if(this.details)this.details.hass=h;
  const refs=[STATUS,TOKEN,CO,ROOM,AUX,phoneTest,dryScript,dryState,...Object.keys(phoneOptions).map(phoneId),...guards,...Object.keys(h.states[STATUS]?.attributes?.adviser?.decision?.source_bindings||{})].map(id=>h.states[id]);
  if(!this.refs||refs.some((r,i)=>r!==this.refs[i]))this.render();
  this.refs=refs;
 }
 close(){this.open=false;this.draft=null;this.render();this.shadowRoot.querySelector('#gear')?.focus()}
 showDetails(tab){
  this.open=false;this.draft=null;
  if(tab==='home'){this.details?.remove();this.details=null;this.render();return}
  if(!customElements.get('ikd-card-v027')){this.message='Moduł historii niedostępny';this.render();return}
  this.details?.remove();
  const el=this.details=document.createElement('ikd-card-v027');
  el.setConfig({type:'custom:ikd-card-v027'});this.render();
  this.shadowRoot.querySelector('#legacy').append(el);
  el.tab=tab==='history'?'archiwum':'komfort';el.hass=this.h;
  if(tab==='history')el.archive();
 }
 async clickAction(id){
  if(!id||this.busy||this.phoneBusy)return;
  if(this.open&&id.startsWith('phone-')){
   const k=id.slice(6),test=k==='test';
   if(k==='dry'){
    if(this.h.states[dryScript]?.state!=='off')return;
    this.phoneBusy=true;this.phoneNote='';this.render();
    try{await this.h.callService('script','turn_on',{entity_id:dryScript})}
    catch{this.phoneNote='Nie udało się uruchomić testu'}
    finally{this.phoneBusy=false;this.render()}
    return;
   }
   if(!test&&!Object.hasOwn(phoneOptions,k))return;
   const entity_id=test?phoneTest:phoneId(k),state=this.h.states[entity_id]?.state;
   if(!['on','off'].includes(state)||test&&state==='on')return;
   if(k==='propozycje'&&state==='off'&&!window.confirm('Włączyć propozycje na telefon? Zatwierdzenie na telefonie może zmienić CO o 1°C, także gdy panel jest w trybie Doradca.'))return;
   this.phoneBusy=true;this.phoneNote='';this.render();
   try{
    if(test)await this.h.callService('script','ikd_telefon_test',{});
    else await this.h.callService('input_boolean',state==='on'?'turn_off':'turn_on',{entity_id});
    this.phoneNote=test?'Zlecono test. Sprawdź telefon.':'';
   }catch{this.phoneNote='Nie udało się wykonać operacji. Sprawdź HA.'}
   finally{this.phoneBusy=false;this.render()}
   return;
  }
  if(['home','history','diag'].includes(id))return this.showDetails(id);
  if(id==='gear'||id==='bell'){this.open=!this.open;this.draft=this.mode;this.phoneNote="";this.message='';this.render();this.shadowRoot.querySelector('#close')?.focus();return}
  if(id==='close')return this.close();
  if(['advice','confirm'].includes(id)){this.draft=id;this.render();return}
  if(id==='save'){
   try{localStorage.setItem(this.key,this.draft);this.mode=this.draft;this.message='';}
   catch{this.message='Nie zapisano ustawień'}
   return this.close();
  }
  if(this.mode!=='confirm'||this.details||this.open)return;
  const m=model(this.h.states),p=m.p;
  let action,data={};
  if(m.can&&!m.valid&&m.target===this.shownTarget&&id===(m.target===33?'plus':'minus'))action='prepare';
  if(m.valid&&p[0]===this.shownToken&&['approve','reject'].includes(id)){
   if(id==='approve'&&!window.confirm(`Zmienić nastawę CO z ${p[1]}°C na ${p[2]}°C?`))return;
   const check=model(this.h.states);
   if(!check.valid||check.p[0]!==p[0]||check.p[2]!==p[2]||this.used===p[0])return this.render();
   this.used=p[0];action=id;data={token:p[0]};
  }
  if(!action)return;
  this.busy=true;this.message='';this.render();
  try{await this.h.callService('script','ikd_co_'+action,data)}
  catch{this.message='Sprawdź wynik w HA. Nie ponawiam.'}
  finally{this.busy=false;this.render()}
 }
 async trend(){
  if(typeof this.h.callApi!=='function'||Date.now()<this.nextTrend)return;
  this.nextTrend=Date.now()+300000;
  const now=Date.now();
  try{
   const data=await this.h.callApi('GET','history/period/'+new Date(now-7200000).toISOString()+'?filter_entity_id='+AUX+'&no_attributes');
   this.delta=ikdAuxTrend(data?.[0]||[],now);
  }catch{this.delta=null}
  if(this.isConnected)this.render();
 }
 drySession(){
  const raw=this.h.states[dryState]?.state||'';
  if(!raw.startsWith('D:'))return;
  try{
   const d=JSON.parse(raw.slice(2));
   if(Array.isArray(d)&&d.length===7&&d[0]==='D1'&&Array.isArray(d[3])&&[d[1],...d.slice(4)].every(Number.isFinite))return d;
  }catch{}
 }
 dryLabel(){
  const d=this.drySession();
  return d&&d[1]*1000>Date.now()&&d[3].length<3?'Ponów powiadomienie':'Test 3 przycisków';
 }
 dryResult(){
  const d=this.drySession();
  if(!d)return 'Dowolna kolejność · 10 minut · bez zmiany CO';
  const labels={YES:'Zatwierdź',NO:'Odrzuć',LATER:'Odłóż'};
  const list=Object.keys(labels).map(k=>(d[3].includes(k)?'✓ ':'○ ')+labels[k]).join(' · ');
  const status=d[3].length===3?(d[6]?'Odebrano 3/3 · sprawdź użytkownika':'Test zaliczony · 3/3'):d[1]*1000<=Date.now()?'Test zakończony':'Odebrano '+d[3].length+'/3';
  return status+'<br>'+list+'<br>Kliknięcia: '+d[4]+' · Inny identyfikator: '+d[5]+' · Bez użytkownika: '+d[6];
 }
 settings(){
  const mode=(id,label)=>`<button id="${id}" aria-pressed="${this.draft===id}">${icon(this.draft===id?'check-circle':'circle-outline')} ${label}</button>`;
  const band=this.h.states[STATUS]?.attributes?.comfort_band_C;
  return `<aside><h3>${icon('cog')} Ustawienia IKD<button aria-label="Zamknij" id="close">×</button></h3>
   <h4>Tryb na tym urządzeniu</h4>${mode('advice','Doradca') }${mode('confirm','Z potwierdzeniem')}
   <button disabled>${icon('lock')} Automatyczny · wkrótce</button>
   <h4>Powiadomienia na telefon</h4>
   <small>Samsung · zmiany od razu dla całego domu</small>
   ${Object.entries(phoneOptions).map(([k,label])=>{
    const v=this.h.states[phoneId(k)]?.state,enabled=v==='on';
    return `<button class="phone" role="switch" aria-checked="${enabled}" id="phone-${k}" ${this.phoneBusy||!['on','off'].includes(v)?'disabled':''}>${label} ${icon(enabled?'toggle-switch':'toggle-switch-off-outline')}</button>`;
   }).join('')}
   <button id="phone-test" ${this.phoneBusy||this.h.states[phoneTest]?.state!=='off'?'disabled':''}>${icon('send-outline')} Wyślij test</button>
   <button id="phone-dry" ${this.phoneBusy||this.h.states[dryScript]?.state!=='off'?'disabled':''}>${icon('gesture-tap')} ${this.dryLabel()}</button>
   <small aria-live="polite">${this.dryResult()}</small>
   <small role="status">${this.phoneNote||''}</small>
   <h4>Komfort w salonie</h4><p>${temp(band?.[0])} – ${temp(band?.[1])} · wg IKD</p>
   <button class="accent" id="save">Zapisz tryb</button></aside>`;
 }
 render(){
  if(!this.h||!this.isConnected)return;
  const root=this.shadowRoot,states=this.h.states;
  if(!root.querySelector('main')){
   root.innerHTML=`<style>${css}</style><main><section><header><strong>${icon('home-outline')} <span></span></strong>
   <button id="home">Komfort</button><button id="history">Historia</button><button id="diag">Diagnostyka</button>
   <button id="bell" aria-label="Powiadomienia">${icon('bell-outline')}</button><button id="gear" aria-label="Ustawienia">${icon('cog-outline')}</button></header>
   <div id="body"></div><div id="legacy"></div></section><div id="panel"></div></main>`;
  }
  root.querySelector('strong span').textContent=this.config?.title||'Inteligentny Komfort';
  const update=(sel,html)=>{
   const el=root.querySelector(sel);
   if(html===el.cache)return;
   const focus=el.contains(root.activeElement)?root.activeElement?.id:null;
   el.innerHTML=html;el.cache=html;
   if(focus)root.getElementById(focus)?.focus({preventScroll:true});
  };
  root.querySelector('main').classList.toggle('open',!!this.open);
  update('#panel',this.open?this.settings():'');
  if(this.details){update('#body','');return}
  this.trend();
  const m=model(states),{s,p,live,co,pump,quality,weather}=m,now=Date.now();
  this.shownTarget=m.target;this.shownToken=p[0];
  const disabled=this.open||this.busy||!m.can;
  const button=(id,label,on)=>`<button id="${id}" ${disabled||!on?'disabled':''}>${label}</button>`;
  const pending=m.valid&&this.used!==p[0];
  const controls=this.mode==='advice'?`<b>CO ${temp(co,0)} · Doradca</b>`:pending?
   `<div class="row">${button('reject','Odrzuć',true)}${button('approve','Zatwierdź '+temp(p[2],0),true)}</div>`:
   `<div class="row">${button('minus','−',!m.valid&&m.target===32)}<b>${temp(co,0)}</b>${button('plus','+',!m.valid&&m.target===33)}</div>`;
  const result=({ha_readback:'Odczyt HA po zmianie: '+temp(p[2],0),rejected:'Ostatnia propozycja odrzucona'})[p[6]];
  const hint=this.busy?'Sprawdzam…':this.message||(this.mode==='confirm'&&pending?null:result)||(this.mode==='advice'?'Tylko podgląd':pending?'Potwierdź lub odrzuć propozycję':m.can?'Zmiana po potwierdzeniu':'± tylko przy zalecanej korekcie');
  const hz=pump?num(s.compressor_Hz):null;
  const run=hz>0,confirmed=s.adviser?.observations?.active_circuit?.value==='co';
  const aux=states[AUX],val=fresh(aux?.last_reported||aux?.last_updated,now,1200000)?read(aux):null;
  const delta=val!=null&&now-this.delta?.at<600000?this.delta.delta:null;
  const card=(i,label,value,sub)=>`<article><h3>${icon(i)} ${label}</h3><b>${value}</b><small>${sub}</small></article>`;
  const hours=[4,8,12],forecast=hours.map(h=>{
   const t=Math.floor(now/3600000)*3600000+h*3600000;
   return weather?s.forecast?.find(f=>Date.parse(f.datetime)===t):null;
  });
  const min=s.weather_summaries?.['12h'];
  update('#body',`<div class="top"><article class="control"><h3>${icon('radiator')} Temperatura wody CO</h3>
   <h2 class="${m.can?'gold':m.title.startsWith('Zostaw')?'green':''}">${m.title}</h2><small>${m.note}</small>
   <hr><small>Nastawa CO</small>${controls}<small role="status">${hint}</small></article>
   <article><h3>${icon('fan')} Pompa ciepła</h3><small>${hz==null?'Brak danych':run?'🟢 Sprężarka pracuje · '+fmt(hz,0)+' Hz':'Sprężarka w postoju'}</small>
   <div class="scheme ${run?'run':''} ${run&&confirmed?'flow':''}">
    <svg viewBox="0 0 124 118" aria-label="Pompa ciepła"><defs><linearGradient id="box" x2="1" y2="1"><stop stop-color="#98a9b5"/><stop offset="1" stop-color="#304257"/></linearGradient></defs>
<path d="M12 109h23m54 0h23" stroke="#91a2ae" stroke-width="6"/><rect x="2" y="6" width="120" height="99" rx="12" fill="url(#box)" stroke="#acb5bf"/>
<circle cx="56" cy="56" r="42" fill="#192735" stroke="#8495a7" stroke-width="2"/>
<g class="rotor" fill="#afc2d0">${[0,90,180,270].map(a=>`<path transform="rotate(${a} 56 56)" d="M56 56Q24 15 57 20Q71 22 60 56Z"/>`).join('')}<circle cx="56" cy="56" r="8" fill="#dae4ed"/></g>
<path d="M106 27v59m6-59v59" stroke="#344559" stroke-width="3"/></svg>
    <div class="pipe">Zasilanie <em>${temp(pump?s.supply_C:null)}</em><i></i><i></i>Powrót <em>${temp(pump?s.return_C:null)}</em></div>
    <svg viewBox="0 0 124 118" aria-label="Instalacja domowa"><path d="M15 49L62 11L109 49V108H15Z" fill="#423e49" stroke="#93a6b6" stroke-width="4"/><path d="M6 53L62 7L118 53" fill="none" stroke="#bac8d1" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>
<path d="M0 50H89Q102 50 96 63H30Q21 63 25 76H94Q103 76 99 89H18" stroke="#f4b075" fill="none" stroke-width="4" stroke-linejoin="round"/><path d="M18 89H0" stroke="#68c7ef" stroke-width="4"/></svg>
   </div><small>${!pump?'Brak odczytu':confirmed?'Obieg CO':s.adviser?.observations?.active_circuit?.value==='cwu'?'Obieg CWU':'Obieg CO/CWU niepotwierdzony'}</small></article></div>
   <div class="tiles">${card('sofa-outline','Salon',temp(quality?m.room:null),'Termostat · '+temp(s.comfort_band_C?.[0])+' – '+temp(s.comfort_band_C?.[1]))}
   ${card('thermometer','Czujnik pomocniczy',temp(val),delta==null?'Trend niedostępny':(delta>=.1?'↗ +':delta<=-.1?'↘ ':'→ ')+temp(Math.abs(delta)<.05?0:delta)+' / h')}
   ${card('cloud-outline','Na zewnątrz',temp(live?s.outside_C:null),weather&&min?.complete?'Min. 12 h: '+temp(min.temperature_min_C):'OpenWeatherMap')}</div>
   <article class="forecast"><h3>${icon('calendar-clock')} Prognoza na 12 godzin</h3>
   <table><thead><tr><th></th><th>Teraz</th>${hours.map(h=>`<th>Za ${h} h</th>`).join('')}</tr></thead>
   <tbody><tr><th>Na zewnątrz</th><td>${temp(live?s.outside_C:null)}</td>${forecast.map(f=>`<td>${temp(f?.temperature)}</td>`).join('')}</tr>
   <tr><th>Odczuwalna</th><td>${temp(weather?s.forecast?.find(f=>Date.parse(f.datetime)===Math.floor(now/3600000)*3600000)?.apparent_temperature:null)}</td>${forecast.map(f=>`<td>${temp(f?.apparent_temperature)}</td>`).join('')}</tr></tbody></table></article>`);
 }
}
const css=`
:host{display:block;color:#fff9f3;font:15px/1.35 var(--primary-font-family,system-ui,sans-serif);container-type:inline-size}
*{box-sizing:border-box}main{background:radial-gradient(ellipse at 20% 5%,#503441,transparent 58%),linear-gradient(115deg,#231d23,#1d1e2b);padding:18px;min-height:70vh}
section,article,.open #panel{min-width:0}header,h3,.row,strong,aside button{display:flex;align-items:center;gap:10px}
header{margin-bottom:16px;flex-wrap:wrap}strong{font-size:clamp(19px,2.1cqw,30px);margin-right:auto}
button{color:inherit;background:#ffffff0c;border:0;border-radius:12px;padding:10px 14px;cursor:pointer;font:inherit;min-height:42px}
button:hover:enabled,button:focus-visible,#home,button[aria-pressed=true]{background:#ffffff20}
button:disabled{opacity:.55;cursor:default}#panel:empty{display:none}
.open,.top,.tiles,#body{display:grid;gap:14px}.open{grid-template-columns:minmax(0,1fr) 315px}.top{grid-template-columns:42fr 58fr}.tiles{grid-template-columns:repeat(3,1fr)}
article,.phone{justify-content:space-between}.phone[aria-checked=true] ha-icon{color:#93f4c5}.phone ha-icon{--mdc-icon-size:30px}
aside{background:linear-gradient(125deg,#ffffff19,#ffffff0b);border:1px solid #ffffff24;border-radius:19px;padding:clamp(14px,1.55cqw,25px)}
aside{background:#39333e}aside button{width:100%;margin:4px 0;text-align:left}aside button:disabled ha-icon:last-child{margin-left:auto}
#close{width:auto;margin:0 0 0 auto;font-size:23px}h3,h4{margin:0 0 10px;font-size:18px}h4,hr{border:0;border-top:1px solid #ffffff25;margin-top:18px;padding-top:14px}hr{padding:0}
h3 ha-icon{padding:6px;border-radius:50%;background:#ffffff15;--mdc-icon-size:21px;display:grid;place-items:center}
h2{font-size:clamp(24px,2.7cqw,42px);line-height:1.15;margin:20px 0 6px}.green,[aria-pressed=true] ha-icon{color:#93f4c5}.gold{color:#ffd39e}
small{display:block;color:#e3dce2;font-size:14px}.row{justify-content:space-between;margin:9px 0}
b{display:block;font-size:clamp(23px,2.45cqw,38px)}#plus,#minus{border-radius:50%;font-size:30px;width:50px;height:50px;padding:0;background:#ffffff25}
#plus:enabled,#minus:enabled,#approve,.accent{color:#271e1d;background:#e8bc93;justify-content:center}
.scheme{display:grid;grid-template-columns:25% 50% 25%;align-items:center;text-align:center;margin:15px 0;min-height:140px}
.scheme svg{width:100%;max-width:152px;justify-self:center}.rotor{transform-origin:56px 56px}
em{display:block;color:#ffaf69;font:bold 21px system-ui}em:last-child{color:#6dd0ff}
i{display:block;height:4px;background:repeating-linear-gradient(90deg,#ffaf69 0 12px,transparent 12px 20px);margin:7px 0 26px}
i+i{background:repeating-linear-gradient(90deg,#6dd0ff 0 12px,transparent 12px 20px);margin:0 0 7px}
@media(prefers-reduced-motion:no-preference){.run .rotor{animation:spin 4s linear infinite}.flow i{animation:move 1s linear infinite}.flow i+i{animation-direction:reverse}}
@keyframes spin{to{transform:rotate(360deg)}}@keyframes move{to{background-position:20px 0}}
table{color:inherit;width:100%;border-collapse:collapse;text-align:center;font-variant-numeric:tabular-nums}td,th{padding:8px 2px;border-bottom:1px solid #ffffff15}th{font-weight:500;color:#e0d8dd}th:first-child{text-align:left}
@container(max-width:1100px){.open{display:block}.open section{display:none}.open aside{max-width:560px;margin:auto}}
@container(max-width:780px){main{padding:9px}.top{grid-template-columns:1fr}strong{width:100%}header{gap:4px}header button{padding:7px;font-size:13px}.tiles{grid-template-columns:1fr}.tiles article{display:grid;grid-template-columns:1fr auto;align-items:center;gap:5px}.tiles small{grid-column:1/-1}.tiles h3{margin:0;font-size:16px}.forecast{padding:10px}table{font-size:clamp(10px,3.3cqw,14px)}.scheme{min-height:110px}.scheme ha-icon{--mdc-icon-size:55px}}
`;
if(!customElements.get('ikd-komfort-v030'))customElements.define('ikd-komfort-v030',Komfort);
window.customCards=window.customCards||[];
window.customCards.push({type:'ikd-komfort-v030',name:'Inteligentny Komfort 0.3.1',description:'Decyzja CO, pompa i pogoda'});
