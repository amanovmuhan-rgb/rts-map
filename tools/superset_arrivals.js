// Приёмка на складах ЭК5 по накладным РТС (Superset, датасет 2141) → строки для arrivals_from_lines.py
// Запуск: вкладка https://superset.cdek.ru/api/v1/security/csrf_token/ (лёгкая; вход SSO уже выполнен), выполнить весь файл
// через javascript_tool. Результат — в window.__L (массив строк); забирать частями по ~20 строк:
//   window.__L.slice(0,20).join('\n'), window.__L.slice(20,40).join('\n'), ...
// Только чтение. Время income_datetime в датасете уже по Алматы.
const G=await fetch('https://raw.githubusercontent.com/amanovmuhan-rgb/rts-map/main/registry.json?'+Date.now()).then(r=>r.json());
const ROWS=G.rows.filter(x=>x.hand>=new Date(Date.now()-75*864e5).toISOString().slice(0,10)&&((x.sh||[]).length||(x.orders||[]).length));
const SH=[...new Set(ROWS.flatMap(x=>x.sh||[]))],OD=[...new Set(ROWS.flatMap(x=>x.orders||[]))];
const csrf=(document.querySelector('input[name=csrf_token]')||{}).value||(await fetch('/api/v1/security/csrf_token/').then(r=>r.json())).result; // 16.12: welcome уводит на тяжёлый дашборд без csrf-поля и вешает вкладку — запускать на лёгкой странице /api/v1/security/csrf_token/
const cols=['order_number','office_system_name','city_name','fact_incoming_shipment_number','income_datetime'];
const q=f=>fetch('/api/v1/chart/data',{method:'POST',headers:{'Content-Type':'application/json','X-CSRFToken':csrf},
 body:JSON.stringify({datasource:{id:2141,type:'table'},force:false,queries:[{columns:cols,filters:f,row_limit:50000,orderby:[]}],result_format:'json',result_type:'full'})}).then(r=>r.json());
const a=SH.length?await q([{col:'fact_incoming_shipment_number',op:'IN',val:SH}]):{result:[{data:[]}]};
const b=OD.length?await q([{col:'order_number',op:'IN',val:OD}]):{result:[{data:[]}]};
if(!a.result||!b.result)throw new Error('Superset не ответил: '+JSON.stringify(a.result?b:a).slice(0,300));
const cn=s=>String(s||'').toLowerCase().replace(/ё/g,'е').trim(),iso=t=>new Date(t).toISOString().slice(0,16);
const all=[...a.result[0].data,...b.result[0].data],byO={},byS={};
all.forEach(x=>{(byO[x.order_number]=byO[x.order_number]||[]).push(x);(byS[x.fact_incoming_shipment_number]=byS[x.fact_incoming_shipment_number]||[]).push(x)});
window.__L=[];
ROWS.forEach(x=>{const sh=new Set(x.sh||[]);
 const cand=[...(x.orders||[]).flatMap(o=>byO[o]||[]),...(x.sh||[]).flatMap(s=>byS[s]||[])].filter(y=>cn(y.city_name)===cn(x.to)&&y.income_datetime&&iso(y.income_datetime).slice(0,10)>=x.hand);
 if(!cand.length)return;
 const day={};cand.forEach(y=>{const d=iso(y.income_datetime).slice(0,10);(day[d]=day[d]||new Map()).set(y.order_number,y)});
 const best=Object.entries(day).sort((p,r)=>r[1].size-p[1].size||(p[0]<r[0]?-1:1))[0];
 const ys=[...best[1].values()].sort((p,r)=>p.income_datetime-r.income_datetime);
 window.__L.push([x.awb+'|'+x.hand,iso(ys[0].income_datetime),ys[0].office_system_name,best[1].size,new Set(cand.map(y=>y.order_number)).size,(x.orders||[]).length,ys.some(y=>sh.has(y.fact_incoming_shipment_number))?1:0,Object.keys(day).length].join(';'));});
`строк ${window.__L.length} из ${ROWS.length} накладных с номерами; made ${new Date().toISOString().slice(0,16)}Z`
