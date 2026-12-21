/* Entries are [day, SPX, IXIC, DJI, repaired score, archive score, policy, breadth, top]. */
(() => {
  'use strict';
  const el = id => document.getElementById(id), svg = el('overlay');
  const start = el('fromHistory'), stop = el('toHistory');
  const colors = ['', '#77baff', '#52dfbe', '#c1a1ff', '#ffb36a', '#c8cdd8'];
  const on = [false,true,true,true,true,false];
  const ok = Number.isFinite, fmt = n => ok(n) ? n.toFixed(2) : '—';
  const periods = [...el('periods').querySelectorAll('button')];
  let all = [], rows = [], option = '2026-08-03', selection = 0, left, right, top, bottom, primitives, generation = 0;
  function choose(mode) {
    if (!all.length) return;
    option = mode;
    if (mode) {
      start.value = mode === 'recent' ? all[Math.max(0,all.length-63)][0] : mode;
      stop.value = mode === '2026-01-01' ? all.filter(r=>r[0]<='2026-12-31').at(-1)[0] : all.at(-1)[0];
    }
    periods.forEach(btn => btn.setAttribute('aria-pressed', String(mode===btn.dataset.since)));
    rows = all.filter(r => r[0]>=start.value && r[0]<=stop.value);
    if (!rows.length) {
      el('historySummary').textContent = '所选区间没有交易日，请重新选择。';
      svg.replaceChildren(); el('overlayValues').replaceChildren(); return;
    }
    let best = -1;
    rows.forEach((r,i) => {if(ok(r[4]) && (best<0 || r[4]>rows[best][4])) best=i});
    selection = best<0 || mode==='recent' || mode==='2026-08-03' || !ok(rows.at(-1)[4]) ? rows.length-1 : best;
    el('historySummary').textContent = rows[0][0]+' 至 '+rows.at(-1)[0]+'　'+rows.length.toLocaleString()+' 个交易日'
      +(best<0?'　暂无评分':'　区间最高 '+fmt(rows[best][4])+' 分 · '+rows[best][0])
      +(!ok(rows.at(-1)[4])?'　末日评分待补':rows.some(r=>!r.slice(1,5).every(ok))?'　缺数处断线':'');
    draw();
  }
  function draw() {
    if (!rows.length || !svg.clientWidth) return;
    const w=svg.clientWidth,h=svg.clientHeight, small=w<560;
    left=small?29:36; right=w-(small?47:60); top=28;bottom=h-29;
    const base=[null,...[1,2,3].map(i=>rows.find(r=>ok(r[i]))?.[i])];
    const pct=(v,i)=>100*(v/base[i]-1);
    let lo=0, hi=0;
    for(const r of rows) for (const i of [1,2,3]) if(on[i] && ok(r[i])){
      const p=pct(r[i],i);lo=Math.min(lo,p);hi=Math.max(hi,p);
    }
    const step=Math.max(1,Math.ceil((hi-lo)/5)),low=Math.floor(lo/step)*step,high=Math.max(low+step,Math.ceil(hi/step)*step);
    const x=i=>rows.length===1?(left+right)/2:left+(right-left)*i/(rows.length-1);
    const y=(v,i)=>bottom-(bottom-top)*(i<4?(pct(v,i)-low)/(high-low):v/100);
    primitives={x,y};
    const label=(a,b,s,anchor='start',c='#a0b3ca')=>'<text x="'+a+'" y="'+b+'" font-size="11" text-anchor="'+anchor+'" fill="'+c+'">'+s+'</text>';
    let buf=label(left,12,'分数','start',colors[4])+label(right,12,'指数涨跌幅','end');
    for(const n of [0,25,55,75,100]) {
      const q=y(n,4);
      buf+='<path d="M '+left+' '+q+' H '+right+'" stroke="'+(n===55?'#b28e64':'#283950')+'" '+(n===55?'stroke-dasharray="5 4"':'')+'/>'
        +label(left-7,q+4,n,'end',n===55?'#ffb36a':'#afc1d5');
    }
    for(let t=low;t<=high;t+=step) buf+=label(right+6,bottom-(bottom-top)*(t-low)/(high-low)+4,(t>0?'+':'')+t+'%');
    const k=Math.min(rows.length,small?3:7);
    for(let j=0;j<k;j++){
      const i=Math.round((rows.length-1)*j/Math.max(1,k-1)),d=rows[i][0];
      buf+=label(x(i),h-6,rows.length>390?d.slice(0,7):d.slice(5),j===0?'start':j===k-1?'end':'middle');
    }
    for (const i of [3,2,1,4,5]) if (on[i]) {
      let d='', pen=false;
      rows.forEach((r,n)=>{
        if(!ok(r[i])) {pen=false;return}
        const a=x(n).toFixed(2), b=y(r[i],i).toFixed(2);
        if(!pen && !ok(rows[n+1]?.[i])) buf+='<circle cx="'+a+'" cy="'+b+'" r="2" fill="'+colors[i]+'"/>';
        d+=(pen?'L':'M')+a+','+b;pen=true;
      });
      const width=(rows.length>900?.92:1.65)*(i===4?1.42:1);
      buf+='<path d="'+d+'" fill="none" stroke="'+colors[i]+'" stroke-width="'+width+'" stroke-linejoin="round" '+(i===5?'stroke-dasharray="5 4"':'')+' opacity="'+(i===4&&rows.length>900?.74:.96)+'"/>';
    }
    svg.setAttribute('viewBox','0 0 '+w+' '+h);
    svg.setAttribute('aria-valuemax',rows.length-1);
    svg.innerHTML=buf+'<g id="historyCursor"></g>';
    pick(selection);
  }
  function pick(idx) {
    if(!rows.length || !primitives)return;
    const {x,y}=primitives;
    selection=Math.max(0,Math.min(rows.length-1,idx));
    const r=rows[selection], a=x(selection);
    let marks='<path d="M '+a+' '+(top-5)+' V '+bottom+'" stroke="#a5b7ce" stroke-dasharray="3 4"/>';
    for(const i of [1,2,3,4,5]) if(on[i]&&ok(r[i])) {
      marks+='<circle cx="'+a+'" cy="'+y(r[i],i)+'" r="4" fill="'+colors[i]+'" stroke="#101928" stroke-width="1.6"/>';
    }
    el('historyCursor').innerHTML=marks;
    const read=el('overlayValues');read.replaceChildren();
    function part(kind,s,color) {
      const node=document.createElement(kind);node.textContent=s;
      if(color)node.style.color=color;read.append(node);
    }
    part('b',r[0]);part('b',ok(r[4])?fmt(r[4])+' 分':'评分待补',colors[4]);
    part('span','原档 '+fmt(r[5]),colors[5]);
    ['标普','纳综','道指'].forEach((v,k)=>part('span',v+' '+fmt(r[k+1]),colors[k+1]));
    if(!ok(r[4]))part('small','当日指数已收盘，等待完整行情后补算评分。');
    else part('small','政策 '+fmt(r[6])+' × 10%　广度 '+fmt(r[7])+' × 45%　顶部 '+fmt(r[8])+' × 45%　'+(r[0]>'2026-12-18'?'每日记录':'历史重算'));
    svg.setAttribute('aria-valuenow',selection);svg.setAttribute('aria-valuetext',read.innerText);
  }
  function move(e) {
    if(!rows.length)return;
    const x=e.clientX-svg.getBoundingClientRect().left;
    pick(Math.round((x-left)*(rows.length-1)/(right-left)));
  }
  for(const btn of periods) btn.onclick=()=>choose(btn.dataset.since);
  for(const btn of el('lines').querySelectorAll('button'))btn.onclick=()=>{
    const i=Number(btn.dataset.i);on[i]=!on[i];btn.setAttribute('aria-pressed',String(on[i]));draw();
  };
  start.onchange=stop.onchange=()=>choose('');
  for(const type of ['pointerdown','pointermove'])svg.addEventListener(type,move);
  svg.addEventListener('keydown',e=>{
    const keys={Home:0,End:rows.length-1,ArrowRight:selection+1,ArrowLeft:selection-1};
    if(Object.hasOwn(keys,e.key)){e.preventDefault();pick(keys[e.key])}
  });
  window.addEventListener('resize',draw);
  window.refreshMasterTopChart=async(get,current,feed={})=>{
    const n=++generation;
    try {
      const [hist,tail]=await Promise.all([get('master_top_index_history.json'),get('master_top_chart_forward.json')]);
      if(n!==generation)return;
      const list=hist.concat(tail);
      if(hist.length!==6782||list.some((r,i)=>!/^\d{4}-\d{2}-\d{2}$/.test(r[0])||r.length!==9||(i && r[0]<=list[i-1][0])))throw Error('dates');
      // Pending closes are displayed only. They never become a ledger entry or a zero.
      const quotes=feed.pending_prices;
      if(quotes && feed.target_session>current && list.at(-1)[0]===current){
        const values=['^GSPC','^IXIC','^DJI'].map(k=>ok(quotes[k])?quotes[k]:null);
        if(values.some(ok))list.push([feed.target_session,...values,null,null,null,null,null]);
      }
      all=list;
      start.min=stop.min=all[0][0];start.max=stop.max=all.at(-1)[0];
      choose(option);
      el('overlayHelp').textContent=(current>all.at(-1)[0]?'指数更新有延迟。':'')+'左轴为分数，虚线为 55 分。右轴为各指数相对区间首个有效收盘价的变化。滑动或用方向键查看每日分数和指数点位。';
    } catch {
      if(n===generation)el('historySummary').textContent='指数历史更新失败。请刷新重试，评分仍可单独查看。';
    }
  };
})();
