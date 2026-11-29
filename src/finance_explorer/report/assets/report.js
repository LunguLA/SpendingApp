
const D = JSON.parse(document.getElementById('data').textContent);
const RULES = JSON.parse(document.getElementById('rules').textContent);
const COLS = Object.fromEntries(D.ledger_cols.map((c,i)=>[c,i]));
const $ = (s,el=document)=>el.querySelector(s);
const esc = s => String(s??'').replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const eur = (x,d=0)=> x==null||isNaN(x)?'–':(x<0?'−':'')+'€'+Math.abs(x).toLocaleString('en-GB',{minimumFractionDigits:d,maximumFractionDigits:d});
const eur2 = x => eur(x,2);
const ron = x => x==null?'–':Math.round(x).toLocaleString('en-GB')+' RON';
const num = (x,d=0)=> x==null?'–':Number(x).toLocaleString('en-GB',{minimumFractionDigits:d,maximumFractionDigits:d});
const SER = i => `var(--s${i+1})`;
const MON = m => {const [y,mo]=m.split('-');return ['Jan','Feb','Mar','Apr','May','Jun','Jul','Aug','Sep','Oct','Nov','Dec'][+mo-1]+' '+y.slice(2)};
const FLOW = {expense:'Spending',refund:'Refund',income:'Income',exchange:'Currency exchange',housing_contribution:'Flatmate contribution',
  reimbursement_matched:'Reimbursement (netted)',settlement:'Settlement with friend',own_topup:'Own top-up',investment:'Crypto',
  unidentified_in:'From unidentified user'};

// ------------------------------------------------------------------ edits (kept in this browser, exported as rules.json)
const KEY='spending-report-edits-v1';
let E={overrides:{},merchants:{},people:{},trip_names:{}};
try{const s=localStorage.getItem(KEY); if(s) E=Object.assign(E,JSON.parse(s));}catch(e){}
function saveE(){try{localStorage.setItem(KEY,JSON.stringify(E));}catch(e){} refreshBanner();}
function nEdits(){return Object.keys(E.overrides).length+Object.keys(E.merchants).length+Object.keys(E.people).length+Object.keys(E.trip_names).length}
function refreshBanner(){const n=nEdits();const b=$('#banner');b.classList.toggle('on',n>0);$('#nedits').textContent=n;}
function effCat(r){const o=E.overrides[r[0]];if(o&&o.category)return o.category;const m=E.merchants[r[COLS.merchant]];if(m&&m.category)return m.category;return r[COLS.category]}
function effPerson(r){const o=E.overrides[r[0]];return (o&&o.person)||r[COLS.person]}
function isEdited(r){return !!(E.overrides[r[0]]||E.merchants[r[COLS.merchant]])}
function downloadRules(){
  const out=JSON.parse(JSON.stringify(RULES));
  out.overrides=Object.assign(out.overrides||{},E.overrides);
  out.merchants=out.merchants||{};
  for(const [k,v] of Object.entries(E.merchants)){out.merchants[k]=Object.assign(out.merchants[k]||{},v); delete out.merchants[k].suggestion;}
  out.people=Object.assign(out.people||{},E.people);
  out.trip_names=Object.assign(out.trip_names||{},E.trip_names);
  const blob=new Blob([JSON.stringify(out,null,1)],{type:'application/json'});
  const a=document.createElement('a');a.href=URL.createObjectURL(blob);a.download='rules.json';a.click();
}
function clearEdits(){if(confirm('Discard all edits made in this report?')){E={overrides:{},merchants:{},people:{},trip_names:{}};saveE();renderAll();}}
const CAT_OPTS = c => D.categories.map(x=>`<option${x===c?' selected':''}>${esc(x)}</option>`).join('');

// ------------------------------------------------------------------ mini chart library (SVG)
function niceTicks(min,max,n=5){
  if(max===min){max=min+1}
  const span=max-min, step0=span/n, mag=Math.pow(10,Math.floor(Math.log10(step0)));
  const step=[1,2,2.5,5,10].map(s=>s*mag).find(s=>span/s<=n)||10*mag;
  const lo=Math.floor(min/step)*step, hi=Math.ceil(max/step)*step, t=[];
  for(let v=lo;v<=hi+1e-9;v+=step)t.push(+v.toFixed(10));
  return t;
}
function tipHTML(title,rows){return `<b>${esc(title)}</b>`+rows.map(r=>`<div class="r"><span>${r.c?`<span class="sw" style="background:${r.c}"></span>`:''}${esc(r.k)}</span><span>${r.v}</span></div>`).join('')}
function legend(series){return series.length<2?'':`<div class="legend">${series.map((s,i)=>`<span><span class="sw" style="background:${s.color||SER(i)}"></span>${esc(s.name)}</span>`).join('')}</div>`}
/* spec: {labels:[], series:[{name, values, color}], type:'bar'|'line', stacked, height, fmt, xfmt, yfmt, dots, zero, xEvery, tipTitle, totalRow} */
function chart(el, spec){
  const H=spec.height||240, padL=56, padR=12, padT=10, padB=28;
  el.innerHTML=legend(spec.series)+'<div class="chart"><svg></svg><div class="tip"></div></div>';
  const wrap=$('.chart',el), svg=$('svg',wrap), tip=$('.tip',wrap);
  const draw=()=>{
    const W=Math.max(wrap.clientWidth,320), iw=W-padL-padR, ih=H-padT-padB, n=spec.labels.length;
    const fmt=spec.fmt||eur, yfmt=spec.yfmt||fmt;
    let vals=[];
    if(spec.stacked){for(let i=0;i<n;i++){let p=0,m=0;spec.series.forEach(s=>{const v=s.values[i]||0;v>=0?p+=v:m+=v});vals.push(p,m)}}
    else spec.series.forEach(s=>s.values.forEach(v=>v!=null&&vals.push(v)));
    let lo=Math.min(0,...vals), hi=Math.max(0,...vals);
    if(spec.zero===false&&vals.length){lo=Math.min(...vals);hi=Math.max(...vals);const pd=(hi-lo)*.08||1;lo-=pd;hi+=pd}
    const ticks=niceTicks(lo,hi,spec.ticks||5); lo=ticks[0]; hi=ticks[ticks.length-1];
    const y=v=>padT+ih-(v-lo)/(hi-lo)*ih, bw=iw/n, x=i=>padL+bw*i+bw/2;
    let g=`<g>`;
    ticks.forEach(t=>{g+=`<line x1="${padL}" x2="${W-padR}" y1="${y(t)}" y2="${y(t)}" stroke="var(--grid)" stroke-width="1"/>`+
      `<text x="${padL-8}" y="${y(t)+4}" text-anchor="end" font-size="11" fill="var(--muted)">${esc(yfmt(t))}</text>`});
    g+=`<line x1="${padL}" x2="${W-padR}" y1="${y(0)}" y2="${y(0)}" stroke="var(--axis)"/>`;
    const every=spec.xEvery||Math.max(1,Math.ceil(n/(iw/64)));
    spec.labels.forEach((l,i)=>{if(i%every===0)g+=`<text x="${x(i)}" y="${H-8}" text-anchor="middle" font-size="11" fill="var(--muted)">${esc((spec.xfmt||(z=>z))(l))}</text>`});
    if(spec.type==='bar'){
      const k=spec.stacked?1:spec.series.length, gap=Math.min(2,bw*.1), inner=Math.max(1,bw*.78), w=Math.max(1,(inner-(k-1)*gap)/k);
      for(let i=0;i<n;i++){
        let pos=0,neg=0;
        spec.series.forEach((s,j)=>{const v=s.values[i]||0;if(!v)return;
          let x0,y0,y1;
          if(spec.stacked){x0=x(i)-inner/2; if(v>=0){y0=y(pos+v);y1=y(pos);pos+=v}else{y0=y(neg);y1=y(neg+v);neg+=v}}
          else{x0=x(i)-inner/2+j*(w+gap); y0=v>=0?y(v):y(0); y1=v>=0?y(0):y(v)}
          const h=Math.max(.5,y1-y0-(spec.stacked?1:0));
          g+=`<rect x="${x0}" y="${y0}" width="${spec.stacked?inner:w}" height="${h}" rx="${Math.min(3,w/3)}" fill="${s.color||SER(j)}"/>`;
        });
      }
    } else {
      spec.series.forEach((s,j)=>{
        const pts=s.values.map((v,i)=>v==null?null:[x(i),y(v)]);
        let d='',on=false;pts.forEach(p=>{if(!p){on=false;return}d+=(on?'L':'M')+p[0].toFixed(1)+','+p[1].toFixed(1);on=true});
        g+=`<path d="${d}" fill="none" stroke="${s.color||SER(j)}" stroke-width="2" stroke-linejoin="round"/>`;
        if(spec.dots)pts.forEach(p=>{if(p)g+=`<circle cx="${p[0]}" cy="${p[1]}" r="3.5" fill="${s.color||SER(j)}" stroke="var(--card)" stroke-width="1.5"/>`});
      });
    }
    g+=`<line class="xh" x1="0" x2="0" y1="${padT}" y2="${padT+ih}" stroke="var(--axis)" stroke-dasharray="3 3" style="display:none"/>`;
    g+=`<rect class="hit" x="${padL}" y="${padT}" width="${iw}" height="${ih}" fill="transparent"/></g>`;
    svg.setAttribute('viewBox',`0 0 ${W} ${H}`); svg.setAttribute('height',H); svg.innerHTML=g;
    const hit=$('.hit',svg), xh=$('.xh',svg);
    hit.onmousemove=ev=>{
      const r=svg.getBoundingClientRect(); const px=(ev.clientX-r.left)*(W/r.width); const i=Math.max(0,Math.min(n-1,Math.floor((px-padL)/bw)));
      xh.setAttribute('x1',x(i));xh.setAttribute('x2',x(i));xh.style.display='';
      const rows=spec.series.map((s,j)=>({k:s.name,v:fmt(s.values[i]),c:s.color||SER(j),raw:s.values[i]})).filter(z=>z.raw!=null&&(z.raw!==0||spec.series.length<4));
      if(spec.totalRow&&spec.series.length>1)rows.push({k:'Total',v:fmt(spec.series.reduce((a,s)=>a+(s.values[i]||0),0))});
      if(spec.extraTip)rows.push(...spec.extraTip(i));
      tip.innerHTML=tipHTML((spec.tipTitle||spec.xfmt||(z=>z))(spec.labels[i],i),rows.length?rows:[{k:'',v:'no data'}]);
      tip.style.display='block';
      const tx=(x(i)/W)*r.width; tip.style.left=Math.min(r.width-tip.offsetWidth-4,Math.max(0,tx+12))+'px'; tip.style.top='8px';
    };
    hit.onmouseleave=()=>{tip.style.display='none';xh.style.display='none'};
  };
  draw(); new ResizeObserver(()=>draw()).observe(wrap);
}
function hbars(el, items, opt={}){
  const max=Math.max(...items.map(i=>Math.abs(i.v)),1);
  el.innerHTML=`<div class="hb">`+items.map(i=>`<div class="lab" title="${esc(i.k)}">${esc(i.k)}</div><div><div class="bar" style="width:${Math.abs(i.v)/max*100}%;background:${i.c||'var(--s1)'}" title="${esc(i.k)}: ${(opt.fmt||eur)(i.v)}"></div></div><div class="val">${(opt.fmt||eur)(i.v)}${i.s?`<div class="tag">${esc(i.s)}</div>`:''}</div>`).join('')+`</div>`;
}
function table(el, cols, rows, opt={}){
  el.innerHTML=`<div class="tw" style="${opt.maxh?`max-height:${opt.maxh}px`:''}"><table><thead><tr>${cols.map(c=>`<th class="${c.n?'n':''}">${esc(c.h)}</th>`).join('')}</tr></thead><tbody>`+
    rows.map(r=>`<tr${opt.rowAttr?opt.rowAttr(r):''}>${cols.map(c=>`<td class="${c.n?'n':''}">${c.f?c.f(r):esc(r[c.k])}</td>`).join('')}</tr>`).join('')+`</tbody></table></div>`;
}
const tile=(v,l,d='')=>`<div class="card tile"><div class="v">${v}</div><div class="l">${esc(l)}</div>${d?`<div class="d">${d}</div>`:''}</div>`;

// ------------------------------------------------------------------ sections
function rOverview(){
  const o=D.overview;
  $('#ov-tiles').innerHTML=[
    tile(eur(o.family_eur),'Received from family',`${ron(o.family_ron)} since ${D.range[0]}`),
    tile(eur(o.other_income_eur),'Other income','Scholarships, CAF aid, compensation'),
    tile(eur(o.spending_eur),'Total spending, all time (net)',`Includes ${eur(o.one_off_eur)} ${D.one_off_categories.join(', ').toLowerCase()}. After refunds, reimbursements and __FLATMATE__\'s share; excludes deposits & crypto`),
    tile(eur(o.avg_month_eur),'Day-to-day spending per month',`${o.months} months · excludes ${D.one_off_categories.join(', ').toLowerCase()}`),
    tile(String(o.trips),'Trips detected','Rename them in Life periods & trips'),
    tile(eur2(o.fx_fees_eur),'Currency conversion fees','RON→EUR exchanges'),
  ].join('');
  const fam=D.months.map((m,i)=>Object.values(D.family.monthly_eur).reduce((a,s)=>a+(s[i]||0),0));
  chart($('#ov-chart'),{type:'line',labels:D.months,xfmt:MON,height:260,series:[
    {name:'Family support received',values:fam,color:'var(--s1)'},{name:'Day-to-day net spending',values:D.spend_month,color:'var(--s2)'}],
    extraTip:i=>[{k:'Difference',v:eur(fam[i]-D.spend_month[i])}]});
  const c=D.checks;
  const ex=Object.entries(c.exclusions).map(([k,v])=>`<li>${esc(k)}: <b>${v}</b></li>`).join('');
  const bal=c.balances.map(b=>`<li>${b.currency}: recomputed ${num(b.recomputed,2)} vs reported ${num(b.reported,2)} on ${b.as_of} — <span class="${b.ok?'ok':'bad'}">${b.ok?'matches':'MISMATCH'}</span></li>`).join('');
  $('#ov-checks').innerHTML=`<h3>Data checks</h3><p class="sub">Every number in this report can be traced back to these rows.</p>
   <ul class="small"><li>Rows in file: <b>${c.input_rows}</b> (${Object.entries(c.input_by_currency_product).map(([k,v])=>k+' '+v).join(', ')})</li>
   <li>Rows analysed: <b>${c.kept_rows}</b></li>${ex}
   <li>RON↔EUR exchanges paired: <b>${c.exchange_pairs}</b>; unpaired legs: ${c.exchange_unpaired.length} ${c.exchange_unpaired.map(u=>`<span class="chip">${u.date} ${u.currency} ${u.amount}</span>`).join(' ')}</li>
   <li>Balance reconciliation (all Current rows, full file):<ul>${bal}</ul></li></ul>`;
}
function rIncome(){
  const F=D.family, ORD=['Mom','Dad','Parents (unspecified)'], P=[...F.by_parent].sort((a,b)=>ORD.indexOf(a.parent)-ORD.indexOf(b.parent));
  $('#inc-tiles').innerHTML=P.map(p=>tile(eur(p.eur),`From ${p.parent}`,p.ron?`${ron(p.ron)} · ${p.count} transfers · median ${ron(p.median_ron)} · every ~${num(p.median_gap_days)} days`:`${p.count} transfers in EUR (${p.first} → ${p.last})`)).join('')+
    tile(F.wait_days_median==null?'–':num(F.wait_days_median,1)+' days','Median time money sits in RON','Between arrival and the next RON→EUR exchange');
  const parents=ORD.filter(p=>p in F.monthly_eur);
  chart($('#inc-month'),{type:'bar',stacked:true,labels:D.months,xfmt:MON,height:260,totalRow:true,
    series:parents.map((p,i)=>({name:p,values:F.monthly_eur[p],color:SER(i)}))});
  const yr=F.yearly;
  table($('#inc-year'),[{h:'Year',k:'year'},...parents.flatMap(p=>(P.find(x=>x.parent===p).ron?[{h:p+' RON',n:1,f:r=>num(r.ron[p])}]:[]).concat([{h:p.replace(' (unspecified)','')+' EUR',n:1,f:r=>eur(r[p])}])),
    {h:'Total (EUR)',n:1,f:r=>eur(parents.reduce((a,p)=>a+(r[p]||0),0))}],
    [...yr,{year:'All time',ron:Object.fromEntries(parents.map(p=>[p,yr.reduce((a,r)=>a+(r.ron[p]||0),0)])),...Object.fromEntries(parents.map(p=>[p,yr.reduce((a,r)=>a+(r[p]||0),0)]))}]);
  const days=[...Array(31)].map((_,i)=>String(i+1));
  chart($('#inc-dom'),{type:'bar',labels:days,height:200,fmt:v=>num(v)+' transfers',yfmt:v=>num(v),xEvery:2,tipTitle:l=>'Day '+l+' of the month',
    series:parents.map((p,i)=>({name:p,values:F.day_of_month[p],color:SER(i)}))});
  hbars($('#inc-wait'),F.wait_labels.map((l,i)=>({k:l,v:F.wait_hist[i]})),{fmt:v=>num(v)+'×'});
  const other=D.income_rows.filter(r=>!r.type.startsWith('Family'));
  table($('#inc-other'),[{h:'Date',k:'date'},{h:'Type',k:'type'},{h:'From',k:'from'},{h:'Amount',n:1,f:r=>r.currency==='RON'?ron(r.amount):eur2(r.amount)},{h:'EUR',n:1,f:r=>eur2(r.eur)}],other);
  const oi=D.other_inflows;
  $('#inc-oth-note').innerHTML=`Not counted as income: refunds ${eur(oi.refunds_eur)} (netted against spending), own top-ups ${eur(oi.own_topups_eur)}, unmatched money from friends ${eur(oi.settlements_eur)}.`;
}
function rFx(){
  const F=D.fx; if(!F.series){$('#fx').innerHTML+='<p>No exchanges.</p>';return}
  $('#fx-tiles').innerHTML=[tile(num(F.avg_rate,3),'Average rate you got','RON per €1, weighted by amount'),
    tile(num(F.first_rate,3)+' → '+num(F.last_rate,3),'First → latest rate',`${F.count} RON→EUR exchanges`),
    tile(eur(F.total_gain),F.total_gain<0?'Lost to the weaker RON':'Gained vs first rate',`Compared with converting everything at ${num(F.first_rate,3)}`),
    tile(eur2(F.fees_total),'Conversion fees',`${F.fees_count} exchanges had a fee`)].join('');
  const L=F.series.map(s=>s.date);
  chart($('#fx-rate'),{type:'line',dots:true,zero:false,labels:L,xfmt:d=>d.slice(0,7),height:240,fmt:v=>num(v,4),yfmt:v=>num(v,2),
    series:[{name:'RON per €1',values:F.series.map(s=>s.rate)}],
    extraTip:i=>[{k:'Exchanged',v:ron(F.series[i].ron)+' → '+eur2(F.series[i].eur)},{k:'€ per 1,000 RON',v:eur2(F.series[i].per1000)}]});
  chart($('#fx-gain'),{type:'line',labels:L,xfmt:d=>d.slice(0,7),height:240,
    series:[{name:'Cumulative € gained (+) or lost (−) vs first rate',values:F.cum_gain,color:'var(--s7)'}],
    extraTip:i=>[{k:'This exchange',v:eur2(F.series[i].gain)}]});
  const bw=[...F.best.map(b=>({...b,k:'Best'})),...F.worst.map(b=>({...b,k:'Worst'}))];
  table($('#fx-bw'),[{h:'',k:'k'},{h:'Date',k:'date'},{h:'Rate',n:1,f:r=>num(r.rate,4)},{h:'RON',n:1,f:r=>num(r.ron)},{h:'EUR',n:1,f:r=>eur2(r.eur)}],bw);
}
let catChartPeriod='all';
function rSpending(){
  const tot=D.category_totals, dly=tot.filter(t=>t.daily), top=dly.slice(0,7).map(t=>t.category);
  const other=D.months.map((m,i)=>dly.slice(7).reduce((a,t)=>a+(D.category_month[t.category][i]||0),0));
  const series=top.map((c,i)=>({name:c,values:D.category_month[c],color:SER(i)})).concat([{name:'Other categories',values:other,color:'var(--other)'}]);
  chart($('#sp-month'),{type:'bar',stacked:true,labels:D.months,xfmt:MON,height:300,totalRow:true,series});
  const sum=tot.reduce((a,t)=>a+t.net,0);
  table($('#sp-cats'),[{h:'Category',f:r=>`${esc(r.category)}`},{h:'Payments',n:1,f:r=>num(r.count)},{h:'Paid',n:1,f:r=>eur(r.gross)},
    {h:'Reimbursed / __FLATMATE__',n:1,f:r=>r.reimbursed?'−'+eur(r.reimbursed).replace('−',''):'–'},{h:'Net',n:1,f:r=>`<b>${eur(r.net)}</b>`},
    {h:'Share',n:1,f:r=>num(100*r.net/sum,1)+'%'},{h:'Per month',n:1,f:r=>r.daily?eur(r.net/D.months.length):'<span class="chip">one-off · all-time only</span>'}],tot);
  const cr=D.crypto;
  const bm=Object.entries(cr.before_move||{}).map(([c,v])=>`${c==='RON'?ron(v.put_in):eur2(v.put_in)} put in and ${c==='RON'?ron(v.taken_out):eur2(v.taken_out)} taken out`).join('; ');
  $('#sp-crypto').innerHTML=`<h3>Investments – Crypto</h3><p class="sub">Kept out of spending. Since the move the crypto account shows the figures below. Most of the activity — and the loss — happened before the move (${bm}), which is outside this report's range.</p>
    <div class="grid tiles">${tile(eur2(cr.put_in),'Put in')}${tile(eur2(cr.taken_out),'Taken out')}${tile(eur2(cr.net),'Net result',cr.rows+' transfers since the move')}</div>`;
}
function rHousing(){
  const H=D.housing;
  $('#ho-tiles').innerHTML=[tile(eur(H.rent_total),'Rent paid (all landlords)'),tile('−'+eur(H.contrib_total),`Paid by ${H.flatmate}`,'Shown line by line below'),
    tile(eur(H.share_total),'Your share of rent','= rent paid − flatmate contributions'),tile(eur(H.utilities_total),'Utilities & taxes (net)')].join('');
  table($('#ho-rent'),[{h:'Date',k:'date'},{h:'Landlord',k:'landlord'},{h:'Rent paid',n:1,f:r=>eur2(r.rent)},
    {h:`${H.flatmate} paid`,n:1,f:r=>r.contributions.length?r.contributions.map(c=>`<div>−${eur2(c.eur).replace('−','')} <span class="tag">${c.date}</span></div>`).join(''):'<span class="muted">–</span>'},
    {h:'Your share',n:1,f:r=>`<b>${eur2(r.share)}</b>`},{h:'Period',f:r=>`<span class="tag">${esc(r.period)}</span>`}],[...H.rows].reverse(),{maxh:460});
  $('#ho-rule').textContent=H.rule;
  hbars($('#ho-util'),H.utilities.sort((a,b)=>b.net-a.net).map(u=>({k:u.merchant,v:u.net,s:u.category})));
  table($('#ho-dep'),[{h:'Date',k:'date'},{h:'Who',k:'who'},{h:'What',k:'description'},{h:'Paid',n:1,f:r=>r.paid?eur2(r.paid):''},{h:'Returned',n:1,f:r=>r.returned?`<span class="pos">+${eur2(r.returned)}</span>`:''}],D.deposits);
}
function rPeriods(){
  const P=D.periods;
  hbars($('#pe-bars'),P.map((p,i)=>({k:p.name,v:p.per_month,s:`${eur(p.per_month_ex_rent)} excl. rent`,c:p.home?'var(--s1)':'var(--s4)'})));
  $('#pe-cards').innerHTML=P.map(p=>{const cats=Object.entries(p.categories).slice(0,6);return `<div class="card"><h3>${esc(p.name)}</h3>
    <p class="sub">${p.start} → ${p.end} · ${p.home?esc(p.home):'travelling / between homes'} · ${esc(p.note||'')}</p>
    <div class="tile"><div class="v">${eur(p.per_month)}</div><div class="l">per month · ${eur(p.per_month_ex_rent)} excluding rent · total ${eur(p.total)}</div>${p.one_off?`<div class="d">+ ${eur(p.one_off)} ${D.one_off_categories.join(', ').toLowerCase()} (one-off, not in the monthly figure)</div>`:''}</div>
    <div class="hbx" style="margin-top:10px">${cats.map(([c,v])=>`<div class="small" style="display:flex;justify-content:space-between"><span>${esc(c)}</span><span>${eur(v)}/mo</span></div>`).join('')}</div></div>`}).join('');
  renderTrips();
}
function renderTrips(){
  const T=[...D.trips].reverse();
  $('#tr-count').textContent=T.length;
  table($('#tr-table'),[{h:'Trip',f:t=>`<input value="${esc(E.trip_names[t.id]||t.name)}" data-trip="${t.id}" style="width:100%;min-width:300px">`},
    {h:'Dates',f:t=>`${t.start}${t.days>1?' → '+t.end:''}`},{h:'Days',n:1,k:'days'},{h:'Payments',n:1,k:'n'},{h:'Total',n:1,f:t=>`<b>${eur(t.total)}</b>`},
    {h:'Per day',n:1,f:t=>eur(t.per_day)},{h:'Biggest categories',f:t=>Object.entries(t.categories).slice(0,3).map(([c,v])=>`<span class="chip">${esc(c)} ${eur(v)}</span>`).join(' ')},
    {h:'',f:t=>`<button class="link" data-showtrip="${t.id}">payments</button>`}],T,{maxh:560});
  document.querySelectorAll('[data-trip]').forEach(i=>i.onchange=()=>{const t=D.trips.find(x=>x.id===i.dataset.trip);
    if(i.value&&i.value!==t.name){E.trip_names[t.id]=i.value}else delete E.trip_names[t.id];saveE()});
  document.querySelectorAll('[data-showtrip]').forEach(b=>b.onclick=()=>{const t=D.trips.find(x=>x.id===b.dataset.showtrip);
    L.q='';L.trip=t.name;L.page=0;$('#lg-q').value='';renderLedger();location.hash='#ledger'});
}
function rBehaviour(){
  const B=D.behaviour;
  const hrs=[...Array(24)].map((_,i)=>String(i).padStart(2,'0')+':00');
  chart($('#be-hour'),{type:'bar',labels:hrs,height:220,xEvery:3,tipTitle:l=>l+'–'+l.slice(0,2)+':59',
    series:[{name:'Spending',values:B.hour_sum.map((v,i)=>i<5?null:v),color:'var(--s1)'},{name:'Night (00–05)',values:B.hour_sum.map((v,i)=>i<5?v:null),color:'var(--s7)'}],
    extraTip:i=>[{k:'Card payments',v:num(B.hour_count[i])}]});
  const top=Object.entries(B.night.top).map(([k,v])=>`${esc(k)} ${eur(v)}`).join(', ');
  $('#be-night').innerHTML=`Between midnight and 5 a.m. you spent <b>${eur(B.night.eur)}</b> (${num(B.night.share,1)}% of discretionary card spending, ${B.night.count} payments). Mostly: ${top}.`;
  chart($('#be-week'),{type:'bar',labels:B.weekday_labels,height:200,series:[{name:'Average discretionary spending per day',values:B.weekday_avg}],fmt:eur});
  const A=B.after_money;
  $('#be-after').innerHTML=[tile(eur(A.avg_7days_after),'Per day, first 7 days after family money arrives',`${A.arrivals} arrivals`),
    tile(eur(A.avg_other_days),'Per day, the rest of the time'),
    tile((A.lift_pct>0?'+':'')+num(A.lift_pct,0)+'%','Difference','Discretionary spending only (no rent, bills, subscriptions)')].join('');
  const R=B.runway.filter(r=>r.days!=null);
  chart($('#be-runway'),{type:'bar',stacked:true,labels:R.map(r=>r.date),xfmt:d=>d.slice(2,7),height:220,fmt:v=>num(v)+' days',yfmt:v=>num(v),
    series:[{name:'Lasted until the next top-up',values:R.map(r=>r.ran_low?null:r.days),color:'var(--s3)'},
            {name:'Ran below €50 before the next top-up',values:R.map(r=>r.ran_low?r.days:null),color:'var(--s2)'}],
    extraTip:i=>[{k:'Top-up',v:eur(R[i].eur)}].concat(R[i].ran_low?[{k:'Below €50 after',v:num(R[i].days_to_low)+' days'}]:[])});
  $('#be-runway-note').textContent=`A RON→EUR top-up (≥ €100) typically lasts ${num(B.runway_median)} days until the next one. In ${num(B.ran_low_share)}% of cases the EUR balance dropped below €50 first — typically after ${num(B.days_to_low_median)} days.`;
  const hab=Object.keys(B.habits);
  chart($('#be-habits'),{type:'line',labels:D.months,xfmt:MON,height:240,series:hab.map((h,i)=>({name:h,values:B.habits[h],color:SER([3,4,6][i]||i)}))});
  $('#be-habit-tot').innerHTML=hab.map(h=>`<span class="chip">${esc(h)}: ${eur(B.habit_totals[h])} total · ${eur(B.habit_totals[h]/D.months.length)}/month</span>`).join(' ');
}
function rRecurring(){
  table($('#re-table'),[{h:'Merchant',k:'merchant'},{h:'Category',k:'category'},{h:'Status',f:r=>r.active?'<span class="chip" style="color:var(--good)">active</span>':'<span class="chip">ended</span>'},
    {h:'Typical',n:1,f:r=>eur2(r.typical_eur)},{h:'Payments',n:1,k:'count'},{h:'From',k:'first'},{h:'Last',k:'last'},{h:'Paid from',k:'currencies'},{h:'Total',n:1,f:r=>eur(r.total_eur)}],D.recurring,{maxh:520});
  const act=D.recurring.filter(r=>r.active);
  $('#re-note').innerHTML=`Active now: ${act.length} recurring payments ≈ <b>${eur(act.reduce((a,r)=>a+r.typical_eur,0))}/month</b>. Budget Mobiel / Budget Thuis is a Dutch phone plan still paid while living abroad.`;
}
function rFriends(){
  table($('#fr-table'),[{h:'Person',k:'person'},{h:'Role',f:r=>`<span class="chip">${esc(r.role)}</span>`},{h:'You sent',n:1,f:r=>eur(r.sent)},{h:'You received',n:1,f:r=>eur(r.received)},
    {h:'…netted vs expenses',n:1,f:r=>eur(r.matched)},{h:'…housing',n:1,f:r=>r.housing?eur(r.housing):'–'},{h:'…unmatched',n:1,f:r=>eur(r.settlement)},{h:'Transfers',n:1,k:'n'}],D.friends,{maxh:420});
  const byId=Object.fromEntries(D.ledger.map(r=>[r[0],r]));
  const m=D.ledger.filter(r=>r[COLS.flow]==='reimbursement_matched'||r[COLS.flow]==='settlement');
  table($('#fr-matches'),[{h:'Date',f:r=>r[COLS.when].slice(0,10)},{h:'From',f:r=>esc(r[COLS.person])},{h:'Amount',n:1,f:r=>eur2(r[COLS.net_eur])},
    {h:'Netted against',f:r=>{const t=byId[r[COLS.matched_to]];const ov=E.overrides[r[0]];
      if(ov&&'match_to' in ov)return `<span class="chip">changed → ${ov.match_to?esc(ov.match_to):'unmatched'} (re-run)</span>`;
      return t?`${esc(t[COLS.merchant])} <span class="tag">paid ${t[COLS.when].slice(0,10)} · ${eur2(-t[COLS.net_eur])} · ${esc(t[COLS.category])}</span>`:'<span class="muted">nothing — kept as settlement</span>'}},
    {h:'',f:r=>`<button class="link" data-unmatch="${r[0]}">unmatch</button><button class="link" data-rematch="${r[0]}">match to…</button>`}],m,{maxh:440});
  document.querySelectorAll('[data-unmatch]').forEach(b=>b.onclick=()=>{E.overrides[b.dataset.unmatch]=Object.assign(E.overrides[b.dataset.unmatch]||{},{match_to:null});saveE();rFriends()});
  document.querySelectorAll('[data-rematch]').forEach(b=>b.onclick=()=>{const v=prompt('Paste the id of the expense this reimbursement covers (shown when you open a row in the ledger):');
    if(v){E.overrides[b.dataset.rematch]=Object.assign(E.overrides[b.dataset.rematch]||{},{match_to:v.trim()});saveE();rFriends()}});
}
function rOneOffs(){
  table($('#oo-table'),[{h:'Date',k:'date'},{h:'Merchant',k:'merchant'},{h:'What',f:r=>`${esc(r.description)}<div class="tag">${esc(r.context)}</div>`},{h:'Category',k:'category'},{h:'Amount',n:1,f:r=>`<b>${eur2(r.eur)}</b>`}],D.one_offs,{maxh:520});
}
function rLabel(){
  const un={};
  D.ledger.filter(r=>r[COLS.category]==='Unrecognised').forEach(r=>{const k=r[COLS.merchant];(un[k]=un[k]||{m:k,n:0,t:0,s:r[COLS.suggestion],d:r[COLS.description],last:r[COLS.date]});un[k].n++;un[k].t+=(r[COLS.net_cost]||0)});
  const U=Object.values(un).sort((a,b)=>b.t-a.t);
  $('#lb-un-count').textContent=U.length;
  table($('#lb-un'),[{h:'Merchant',f:u=>`${esc(u.m)}<div class="tag">${esc(u.d)}</div>`},{h:'Payments',n:1,k:'n'},{h:'Total',n:1,f:u=>eur2(u.t)},
    {h:'Suggestion',f:u=>u.s?`<button class="link" data-accept="${esc(u.m)}" data-cat="${esc(u.s)}">use “${esc(u.s)}”</button>`:'<span class="muted">–</span>'},
    {h:'Category',f:u=>`<select data-mcat="${esc(u.m)}"><option value="">Unrecognised</option>${CAT_OPTS((E.merchants[u.m]||{}).category)}</select>`}],U,
    {maxh:480,rowAttr:u=>E.merchants[u.m]?' class="edited"':''});
  document.querySelectorAll('[data-mcat]').forEach(s=>s.onchange=()=>{const m=s.dataset.mcat;if(s.value){E.merchants[m]=Object.assign(E.merchants[m]||{},{category:s.value})}else delete E.merchants[m];saveE();rLabel()});
  document.querySelectorAll('[data-accept]').forEach(b=>b.onclick=()=>{E.merchants[b.dataset.accept]=Object.assign(E.merchants[b.dataset.accept]||{},{category:b.dataset.cat});saveE();rLabel()});
  $('#lb-acceptall').onclick=()=>{U.forEach(u=>{if(u.s&&!E.merchants[u.m])E.merchants[u.m]={category:u.s}});saveE();rLabel()};
  const ids=D.ledger.filter(r=>r[COLS.category]==='Unidentified person');
  table($('#lb-id'),[{h:'Date',f:r=>r[COLS.date]},{h:'Direction',f:r=>r[COLS.net_eur]>0?'<span class="pos">received</span>':'sent'},{h:'Amount',n:1,f:r=>eur2(r[COLS.net_eur])},
    {h:'Original text',f:r=>`<span class="tag">${esc(r[COLS.original])}</span>`},
    {h:'Who was it?',f:r=>{const o=E.overrides[r[0]]||{};return `<input placeholder="Name" value="${esc(o.person||'')}" data-pname="${r[0]}" style="width:150px"> <select data-prole="${r[0]}">${['friend','flatmate','family','landlord','other'].map(x=>`<option${(o.role||'friend')===x?' selected':''}>${x}</option>`).join('')}</select>`}}],ids,
    {rowAttr:r=>E.overrides[r[0]]?' class="edited"':''});
  const upd=id=>{const n=$(`[data-pname="${id}"]`).value.trim(),ro=$(`[data-prole="${id}"]`).value;
    if(n){E.overrides[id]=Object.assign(E.overrides[id]||{},{person:n,role:ro});E.people[n.toUpperCase()]={name:n,role:ro}}else{if(E.overrides[id]){delete E.overrides[id].person;delete E.overrides[id].role}}saveE()};
  document.querySelectorAll('[data-pname],[data-prole]').forEach(i=>i.onchange=()=>upd(i.dataset.pname||i.dataset.prole));
}
// ------------------------------------------------------------------ ledger
const L={q:'',cat:'',flow:'',cur:'',trip:'',page:0,size:100,open:null};
function ledgerRows(){
  const q=L.q.toLowerCase();
  return D.ledger.filter(r=>(!L.cat||effCat(r)===L.cat)&&(!L.flow||r[COLS.flow]===L.flow)&&(!L.cur||r[COLS.cur]===L.cur)&&(!L.trip||r[COLS.trip]===L.trip)&&
    (!q||[r[COLS.merchant],r[COLS.description],r[COLS.context],r[COLS.person],r[COLS.original],r[COLS.trip],effCat(r),r[COLS.date]].join(' ').toLowerCase().includes(q)));
}
function renderLedger(){
  const rows=ledgerRows(), pages=Math.max(1,Math.ceil(rows.length/L.size)); L.page=Math.min(L.page,pages-1);
  const slice=rows.slice(L.page*L.size,(L.page+1)*L.size);
  const net=rows.reduce((a,r)=>a+(r[COLS.net_cost]||0),0);
  $('#lg-sum').innerHTML=`${num(rows.length)} rows · net spending in view <b>${eur2(net)}</b>${L.trip?` · trip: <span class="chip">${esc(L.trip)} <button class="link" id="lg-cleartrip">×</button></span>`:''}`;
  if($('#lg-cleartrip'))$('#lg-cleartrip').onclick=()=>{L.trip='';renderLedger()};
  let h=`<div class="tw" style="max-height:none"><table><thead><tr><th>Date</th><th>Merchant / person</th><th>What & context</th><th>Category</th><th class="n">Original</th><th class="n">EUR</th><th class="n">Net cost</th><th></th></tr></thead><tbody>`;
  slice.forEach(r=>{
    const c=effCat(r), cur=r[COLS.cur], amt=r[COLS.amount];
    h+=`<tr class="${isEdited(r)?'edited':''}"><td class="small">${r[COLS.date]}<div class="tag">${esc(r[COLS.when].slice(11))}</div></td>
     <td>${esc(effPerson(r)||r[COLS.merchant])}${r[COLS.person]&&r[COLS.person]!==r[COLS.merchant]?'':''}<div class="tag">${esc(FLOW[r[COLS.flow]]||r[COLS.flow])}</div></td>
     <td class="small">${esc(r[COLS.description])}${r[COLS.context]?`<div class="tag">${esc(r[COLS.context])}</div>`:''}</td>
     <td><span class="chip">${esc(c)}</span></td>
     <td class="n small">${cur==='RON'?num(amt,2)+' RON':eur2(amt)}${r[COLS.fee]?`<div class="tag">fee ${num(r[COLS.fee],2)}</div>`:''}</td>
     <td class="n">${eur2(r[COLS.net_eur])}</td>
     <td class="n">${r[COLS.net_cost]==null?'<span class="muted">–</span>':eur2(r[COLS.net_cost])}${r[COLS.reimbursed]?`<div class="tag">−${eur2(r[COLS.reimbursed])} back</div>`:''}</td>
     <td><button class="link" data-open="${r[0]}">edit</button></td></tr>`;
    if(L.open===r[0]){const o=E.overrides[r[0]]||{};
      h+=`<tr><td colspan="8"><div class="editor"><span class="tag">id ${r[0]} · ${esc(r[COLS.type])} · “${esc(r[COLS.original])}”</span>
       <label>Category <select id="ed-cat">${CAT_OPTS(c)}</select></label>
       <label><input type="radio" name="ed-scope" value="row" checked> this payment</label>
       <label><input type="radio" name="ed-scope" value="merchant"> every payment to “${esc(r[COLS.merchant])}”</label>
       <label>Description <input id="ed-desc" value="${esc(o.description||(E.merchants[r[COLS.merchant]]||{}).description||'')}" placeholder="${esc(r[COLS.description])}" style="width:260px"></label>
       <button class="primary" id="ed-save">Save</button><button id="ed-reset">Reset</button></div></td></tr>`}
  });
  $('#lg-table').innerHTML=h+'</tbody></table></div>';
  $('#lg-pager').innerHTML=`<button ${L.page?'':'disabled'} id="pg-prev">← Newer</button> page ${L.page+1} of ${pages} <button ${L.page<pages-1?'':'disabled'} id="pg-next">Older →</button>`;
  $('#pg-prev').onclick=()=>{L.page--;renderLedger()};$('#pg-next').onclick=()=>{L.page++;renderLedger()};
  document.querySelectorAll('[data-open]').forEach(b=>b.onclick=()=>{L.open=L.open===b.dataset.open?null:b.dataset.open;renderLedger()});
  if($('#ed-save')){const r=D.ledger.find(x=>x[0]===L.open);
    $('#ed-save').onclick=()=>{const cat=$('#ed-cat').value,desc=$('#ed-desc').value.trim(),scope=document.querySelector('[name=ed-scope]:checked').value;
      if(scope==='merchant'){E.merchants[r[COLS.merchant]]=Object.assign(E.merchants[r[COLS.merchant]]||{},{category:cat},desc?{description:desc}:{})}
      else{E.overrides[r[0]]=Object.assign(E.overrides[r[0]]||{},{category:cat},desc?{description:desc}:{})}
      L.open=null;saveE();renderLedger()};
    $('#ed-reset').onclick=()=>{delete E.overrides[r[0]];delete E.merchants[r[COLS.merchant]];L.open=null;saveE();renderLedger()};}
}
function initLedger(){
  $('#lg-cat').innerHTML='<option value="">All categories</option>'+[...new Set([...D.categories,...D.ledger.map(r=>r[COLS.category])])].map(c=>`<option>${esc(c)}</option>`).join('');
  $('#lg-flow').innerHTML='<option value="">All kinds</option>'+Object.entries(FLOW).map(([k,v])=>`<option value="${k}">${esc(v)}</option>`).join('');
  $('#lg-q').oninput=e=>{L.q=e.target.value;L.page=0;renderLedger()};
  $('#lg-cat').onchange=e=>{L.cat=e.target.value;L.page=0;renderLedger()};
  $('#lg-flow').onchange=e=>{L.flow=e.target.value;L.page=0;renderLedger()};
  $('#lg-cur').onchange=e=>{L.cur=e.target.value;L.page=0;renderLedger()};
}
function renderAll(){rOverview();rIncome();rFx();rSpending();rHousing();rPeriods();rBehaviour();rRecurring();rFriends();rOneOffs();rLabel();renderLedger();refreshBanner()}
$('#dl').onclick=downloadRules; $('#dl2').onclick=downloadRules; $('#clr').onclick=clearEdits;
initLedger(); renderAll();
